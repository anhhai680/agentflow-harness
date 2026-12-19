"""The rules that check verify's claimed commands against what its step ran. Pure: reads no file and no clock, runs no
process; a transcript stream is handed in already open.

A verify step's sessions leave stream-json transcripts. `read_commands` reads the `Bash` calls (and the last edit-tool
call) out of them, in one running order across the streams; `judge_command` says whether a claimed command was run
after the last edit and with the claimed result; `step_sessions` names the sessions of a step to read. A transcript is
untrusted bytes: a line over `LINE_MAX` is skipped whole, a line that is not a JSON object is skipped, and reading
stops past `TRANSCRIPT_MAX` bytes (the result is then `truncated`, and a command it cannot find is unchecked, not
absent). The model's claim is never a source: only the stream is.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import BinaryIO

from agentflow.verification import NUMBER_MAX, Story

BACKED = "backed"
UNPROVEN = "unproven"
UNCHECKED = "unchecked"

LINE_MAX = 1 << 20  # a transcript line longer than this is skipped whole
TRANSCRIPT_MAX = 64 << 20  # bytes read over all of a step's transcripts
CLAUDE_AGENT = "claude"  # the only agent whose stream the runner reads
EDIT_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})

NO_SUCH_COMMAND = "no Bash call in this step ran this command"
EDITED_AFTER = "a file was edited after the command ran"
RESULT_DIFFERS = "the command's result differs from the claim"
TRANSCRIPT_TOO_LARGE = "transcript too large to check"
CMD_TOO_LONG = "command too long to check"
NOT_READ = "the runner does not read this agent's commands"
NO_GATE_OR_CMD = "names no gate or command"
NO_GATE_RESULT = "no result for this gate on the verified tree"
GATE_PASSED = "the gate passed on the verified tree"
GATE_FAILED = "the gate failed on the verified tree"
REASONS = frozenset({NO_SUCH_COMMAND, EDITED_AFTER, RESULT_DIFFERS, TRANSCRIPT_TOO_LARGE, CMD_TOO_LONG, NOT_READ,
                     NO_GATE_OR_CMD, NO_GATE_RESULT, GATE_PASSED, GATE_FAILED})

PASSED = "passed"
FAILED = "failed"
SKIPPED = "skipped"

SPEC_MAX = 1 << 20  # bytes of the spec the lane reads
VERIFY_STEP = "verify/verify"
_CRITERIA_HEADING = re.compile(r"##\s+success criteria\s*", re.IGNORECASE)
_ANY_HEADING = re.compile(r"#{1,2}\s")
_NUMBERED = re.compile(r"[0-9]+\.\s")


@dataclass(frozen=True)
class BashCall:
    order: int
    command: str
    ok: bool | None  # None: no `tool_result` was seen for the call


@dataclass(frozen=True)
class Commands:
    calls: tuple[BashCall, ...]
    last_edit: int  # the order of the last edit-tool call, -1 when there was none
    truncated: bool  # reading stopped at `TRANSCRIPT_MAX`


def normalise(cmd: str) -> str:
    return " ".join(cmd.split())


def _json_object(raw: bytes) -> dict | None:
    try:
        found = json.loads(raw.decode("utf-8", errors="replace"))
    except (ValueError, RecursionError):
        return None
    return found if isinstance(found, dict) else None


def _blocks(line: dict, role: str, kind: str) -> list[dict]:
    if line.get("type") != role:
        return []
    message = line.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return []
    return [b for b in content if isinstance(b, dict) and b.get("type") == kind]


def _runner_owned(tool_input: object, runner_dirs: Sequence[str]) -> bool:
    """True when an edit call's target is an absolute path strictly inside one of `runner_dirs` (the result and progress
    files the runner owns, outside the verified tree). The path is only normalised as text, never resolved."""
    if not runner_dirs or not isinstance(tool_input, dict):
        return False
    path = tool_input.get("file_path", tool_input.get("notebook_path"))
    if not isinstance(path, str) or not os.path.isabs(path):
        return False
    path = os.path.normpath(path)
    return any(path.startswith(os.path.normpath(d).rstrip(os.sep) + os.sep) for d in runner_dirs if os.path.isabs(d))


def read_commands(streams: Iterable[BinaryIO], runner_dirs: Sequence[str] = ()) -> Commands:
    """The Bash calls and the last edit of the streams, in one order. `streams` are read in the order given. An edit
    inside one of `runner_dirs` is not an edit of the verified tree and does not stale a command."""
    order = 0
    last_edit = -1
    calls: list[list] = []  # [order, command, ok]
    by_id: dict[str, list] = {}
    total = 0
    truncated = False
    for stream in streams:
        skipping = False  # inside an oversized line
        while True:
            chunk = stream.readline(LINE_MAX + 1)
            if not chunk:
                break
            total += len(chunk)
            if total > TRANSCRIPT_MAX:
                truncated = True
                break
            if skipping:
                skipping = not chunk.endswith(b"\n")
                continue
            if len(chunk) > LINE_MAX:
                skipping = not chunk.endswith(b"\n")  # a chunk that ends its line leaves nothing to skip
                continue
            line = _json_object(chunk)
            if line is None:
                continue
            for block in _blocks(line, "assistant", "tool_use"):
                order += 1
                name, tool_input = block.get("name"), block.get("input")
                if name in EDIT_TOOLS:
                    if not _runner_owned(tool_input, runner_dirs):
                        last_edit = order
                elif name == "Bash" and isinstance(tool_input, dict) and isinstance(tool_input.get("command"), str):
                    call = [order, tool_input["command"], None]
                    calls.append(call)
                    if isinstance(block.get("id"), str):
                        by_id[block["id"]] = call
            for block in _blocks(line, "user", "tool_result"):
                call = by_id.get(block.get("tool_use_id")) if isinstance(block.get("tool_use_id"), str) else None
                if call is not None:
                    call[2] = block.get("is_error") is not True
        if truncated:
            break
    return Commands(tuple(BashCall(o, c, ok) for o, c, ok in calls), last_edit, truncated)


def judge_command(cmd: str, passed: bool, commands: Commands) -> tuple[str, str]:
    """`(verdict, reason)` for a claimed command and result: backed when a call of it after the last edit ended as
    claimed (`ok is passed`), otherwise unproven with why."""
    wanted = normalise(cmd)
    same = [c for c in commands.calls if normalise(c.command) == wanted]
    if not same:
        return UNPROVEN, TRANSCRIPT_TOO_LARGE if commands.truncated else NO_SUCH_COMMAND
    fresh = [c for c in same if c.order > commands.last_edit]
    if not fresh:
        return UNPROVEN, EDITED_AFTER
    if any(c.ok is passed for c in fresh):
        return BACKED, ""
    return UNPROVEN, RESULT_DIFFERS


def step_sessions(events: Sequence[dict], key: str) -> list[tuple[int, str]]:
    """`(attempt, agent)` of each session of step `key` since its last `step_started`. An attempt is numbered as the
    sessions view numbers it: each non-sizer `agent_started` of the key adds one, over the whole log."""
    attempt = 0
    found: list[tuple[int, str]] = []
    for ev in events:
        kind = ev.get("type")
        if kind == "step_started" and ev.get("key") == key:
            found = []
        elif kind == "agent_started" and ev.get("step") == key and not ev.get("sizer"):
            attempt += 1
            found.append((attempt, str(ev.get("agent") or "")))
    return found


@dataclass(frozen=True)
class Verdict:
    list: str  # "gates" or "criteria"
    index: int  # the claim's place in that list of the story
    verdict: str
    reason: str  # "" for a backed claim, else one of REASONS


@dataclass(frozen=True)
class Proof:
    claims: tuple[Verdict, ...]
    numbered: int  # the spec's numbered success criteria
    missing_numbers: tuple[int, ...]
    touched: tuple[str, ...]
    missing_features: tuple[str, ...]


def verified_tree(events: Sequence[dict], key: str) -> str | None:
    """The tree of the last gate result of step `key` since its last `step_started`: the tree its gates judged."""
    tree: str | None = None
    for ev in events:
        kind = ev.get("type")
        if kind == "step_started" and ev.get("key") == key:
            tree = None
        elif kind in ("gate_result", "gates_reused") and ev.get("key") == key and isinstance(ev.get("tree"), str):
            tree = ev["tree"]
    return tree


def gate_outcomes(events: Sequence[dict], tree: str | None) -> dict[str, str]:
    """Each gate's latest outcome on `tree`, from any step's results and reuses."""
    if tree is None:
        return {}
    found: dict[str, tuple[int, int, str]] = {}  # gate -> (seq, position, outcome)
    for pos, ev in enumerate(events):
        kind = ev.get("type")
        if ev.get("tree") != tree or kind not in ("gate_result", "gates_reused"):
            continue
        seq = ev.get("seq") if isinstance(ev.get("seq"), int) else pos
        if kind == "gate_result":
            names = [ev.get("gate")]
            outcome = SKIPPED if ev.get("skipped") else PASSED if ev.get("passed") else FAILED
        else:
            names = ev.get("gates") if isinstance(ev.get("gates"), list) else []
            outcome = PASSED
        for name in names:
            if isinstance(name, str) and name and (name not in found or (seq, pos) >= found[name][:2]):
                found[name] = (seq, pos, outcome)
    return {name: outcome for name, (_, _, outcome) in found.items()}


def numbered_criteria(spec_text: str) -> int:
    """How many `1.`-style lines the spec's `## Success criteria` section holds, at most `NUMBER_MAX` (the story keeps
    no higher number, and a spec is untrusted). Fenced lines and deeper headings do not count; the section ends at
    the next `#` or `##` heading."""
    inside = False
    fenced = False
    count = 0
    for line in spec_text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            continue
        if inside and _ANY_HEADING.match(line):
            inside = False
        if not inside:
            inside = _CRITERIA_HEADING.fullmatch(line) is not None
        elif _NUMBERED.match(line):
            count += 1
            if count >= NUMBER_MAX:
                break
    return count


def _by_gate(passed: bool, outcome: str | None) -> tuple[str, str]:
    if outcome not in (PASSED, FAILED):
        return UNPROVEN, NO_GATE_RESULT
    if passed:
        return (BACKED, "") if outcome == PASSED else (UNPROVEN, GATE_FAILED)
    return (BACKED, "") if outcome == FAILED else (UNPROVEN, GATE_PASSED)


def _criterion_verdict(c, outcomes: Mapping[str, str], commands: Commands | None) -> tuple[str, str]:
    if c.gate:
        return _by_gate(c.passed, outcomes.get(c.gate))
    if c.cmd or c.cmd_too_long:
        if commands is None:
            return UNCHECKED, NOT_READ
        if c.cmd_too_long:
            return UNPROVEN, CMD_TOO_LONG
        return judge_command(c.cmd, c.passed, commands)
    return UNPROVEN, NO_GATE_OR_CMD


def check(story: Story | None, outcomes: Mapping[str, str], commands: Commands | None, numbered: int,
          touched: Sequence[str]) -> Proof:
    """Judge each claim of the story, and find the spec's numbers and the touched features nothing accounts for.
    `commands` is None when the step ran on an agent whose commands the runner does not read."""
    numbered = max(0, min(numbered, NUMBER_MAX))
    claims: list[Verdict] = []
    numbers: set[int] = set()
    features: set[str] = set()
    if story is not None:
        for i, line in enumerate(story.gates):
            verdict, reason = _by_gate(line.passed, outcomes.get(line.gate))
            claims.append(Verdict("gates", i, verdict, reason))
        for i, c in enumerate(story.criteria):
            if not c.ran:
                continue
            verdict, reason = _criterion_verdict(c, outcomes, commands)
            claims.append(Verdict("criteria", i, verdict, reason))
            if c.passed and verdict in (BACKED, UNCHECKED):
                if c.number is not None:
                    numbers.add(c.number)
                if c.feature:
                    features.add(c.feature)
        for gap in story.not_verified:
            if gap.why.strip():
                if gap.number is not None:
                    numbers.add(gap.number)
                if gap.feature:
                    features.add(gap.feature)
    missing = tuple(n for n in range(1, numbered + 1) if n not in numbers)
    return Proof(tuple(claims), numbered, missing, tuple(touched), tuple(f for f in touched if f not in features))


def unbacked(proof: Proof) -> bool:
    return bool(proof.missing_numbers or proof.missing_features or any(v.verdict == UNPROVEN for v in proof.claims))


def reminder(proof: Proof) -> str:
    """The one reminder turn's text. Only fixed words, the claims' places and feature ids from the pack's own file:
    nothing the model wrote."""
    lines: list[str] = []
    bad = [v for v in proof.claims if v.verdict == UNPROVEN]
    if bad:
        lines.append("The runner checked your verification against this run's gate results and this step's own "
                     "commands, and could not back these claims:")
        lines.extend(f"- {v.list}[{v.index}]: {v.reason}" for v in bad)
    if proof.missing_numbers:
        lines.append("These numbered success criteria of the spec are not accounted for: "
                     + ", ".join(str(n) for n in proof.missing_numbers) + ".")
    if proof.missing_features:
        lines.append("These features the branch touches are not accounted for: "
                     + ", ".join(f"`{f}`" for f in proof.missing_features) + ".")
    lines.append("For each one, run the command now and keep the claim, or move it to `not_verified` with its "
                 "`number` or `feature` and the reason. Then write the result file again.")
    return "\n".join(lines)


def event_fields(proof: Proof, *, tree: str | None, agent: str, reminded: bool) -> dict:
    return {
        "tree": tree,
        "agent": agent,
        "claims": [{"list": v.list, "index": v.index, "verdict": v.verdict, "reason": v.reason}
                   for v in proof.claims],
        "criteria": {"numbered": proof.numbered, "missing": list(proof.missing_numbers)},
        "features": {"touched": list(proof.touched), "missing": list(proof.missing_features)},
        "reminded": reminded,
    }
