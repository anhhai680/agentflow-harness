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
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import BinaryIO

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


def read_commands(streams: Iterable[BinaryIO]) -> Commands:
    """The Bash calls and the last edit of the streams, in one order. `streams` are read in the order given."""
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
                skipping = True
                continue
            line = _json_object(chunk)
            if line is None:
                continue
            for block in _blocks(line, "assistant", "tool_use"):
                order += 1
                name, tool_input = block.get("name"), block.get("input")
                if name in EDIT_TOOLS:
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
