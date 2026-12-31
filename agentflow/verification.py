"""The verify step's evidence, as the runner reads it: the `signals.verification` of its result, parsed into a
`Story` and rendered for the pull request body and for a prompt's placeholder.

The result is model text, so nothing here trusts it. A malformed signal or item is dropped, never repaired, every text
is one clean line (`clean_fact`) cut to `MAX_TEXT`, each list is cut to `MAX_ITEMS`, and a backtick that could close
the code span a text sits in is replaced. In the pull request every model text is a code span. Everything is a pure
function except `read_story`."""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

from agentflow.hitl import ResultError, clean_fact, read_result

if TYPE_CHECKING:
    from agentflow.state import Run

VERIFY_KEY = "verify/verify"
REVIEW_FIX_KEY = "review/fix_findings"
NO_EVIDENCE = "verify reported no evidence"
NOT_RUN = "verify did not run"
UNTESTED_LINE = "Changed files with no local tests: "
UNACCOUNTED = "- not accounted for: "
STALE_NOTE = (
    "Note from the runner, not from verify: this account predates review fix {sha}. Judge whether the review fixes "
    "made since verify affect evidence that was not run again. Old evidence is not a finding by itself: flag a "
    "criterion as out of date only when a fix's changes could make its evidence wrong.")
MAX_ITEMS = 40  # items kept of each list
MAX_TEXT = 300  # characters of one text
CMD_MAX = 2000  # characters of a bound command, kept whole or not at all
NUMBER_MAX = 999  # the highest success criterion number kept
FEATURE_ID = re.compile(r"[a-z][a-z0-9-]{1,39}")


@dataclass(frozen=True)
class GateLine:
    gate: str
    cmd: str
    result: str
    passed: bool


@dataclass(frozen=True)
class Criterion:
    criterion: str
    evidence: str
    ran: bool
    passed: bool
    number: int | None = None  # the spec's success criterion this one proves
    feature: str = ""  # a feature id the criterion is about
    gate: str = ""  # the gate whose result proves it (one of `gate` or `cmd`)
    cmd: str = ""  # a command run in the session, the model's string kept whole: never cleaned, shown or emitted
    cmd_too_long: bool = False  # `cmd` was over CMD_MAX and was dropped


@dataclass(frozen=True)
class Gap:
    what: str
    why: str
    number: int | None = None
    feature: str = ""


@dataclass(frozen=True)
class Story:
    gates: tuple[GateLine, ...]
    criteria: tuple[Criterion, ...]
    not_verified: tuple[Gap, ...]
    more: int  # items cut by MAX_ITEMS, over all three lists


def _text(raw: str, code: bool = False) -> str:
    """One model text as one clean line, cut to MAX_TEXT with a trailing `…`. `code` text sits in a code span, so
    its backticks become apostrophes."""
    text = clean_fact(raw)
    if code:
        text = text.replace("`", "'")
    return text[: MAX_TEXT - 1] + "…" if len(raw) > MAX_TEXT else text[:MAX_TEXT]


def _items(raw: object, build) -> tuple[list, int]:
    """The valid items of one list and how many valid ones the cap cut. `build` returns an item or None."""
    if raw is None:
        return [], 0
    if not isinstance(raw, list):
        raise ValueError("not a list")
    items = [item for item in (build(entry) for entry in raw if isinstance(entry, dict)) if item is not None]
    return items[:MAX_ITEMS], max(0, len(items) - MAX_ITEMS)


def _strings(entry: dict, *names: str) -> list[str] | None:
    values = [entry.get(name) for name in names]
    return values if all(isinstance(value, str) for value in values) else None


def _gate(entry: dict) -> GateLine | None:
    texts, passed = _strings(entry, "gate", "cmd", "result"), entry.get("passed")
    if texts is None or not isinstance(passed, bool):
        return None
    gate, cmd, result = _text(texts[0], True), _text(texts[1], True), _text(texts[2])
    return GateLine(gate, cmd, result, passed) if gate else None


def _number(raw: object) -> int | None:
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and 1 <= raw <= NUMBER_MAX else None


def _feature(raw: object) -> str:
    return raw if isinstance(raw, str) and FEATURE_ID.fullmatch(raw) else ""


def _bound(entry: dict, gate_names: Collection[str] | None) -> tuple[str, str, bool]:
    """The `gate`, `cmd` and `cmd_too_long` of a criterion. A field that fails its rule is dropped, never the item; a
    gate and a command together bind nothing."""
    raw_gate, raw_cmd = entry.get("gate"), entry.get("cmd")
    gate = _text(raw_gate, True) if isinstance(raw_gate, str) else ""
    if gate and gate_names is not None and gate not in gate_names:
        gate = ""
    cmd, too_long = "", False
    if isinstance(raw_cmd, str) and raw_cmd.strip():
        cmd, too_long = (raw_cmd, False) if len(raw_cmd) <= CMD_MAX else ("", True)
    return ("", "", False) if gate and (cmd or too_long) else (gate, cmd, too_long)


def _criterion(entry: dict, gate_names: Collection[str] | None = None) -> Criterion | None:
    texts, ran, passed = _strings(entry, "criterion", "evidence"), entry.get("ran"), entry.get("passed")
    if texts is None or not isinstance(ran, bool) or not isinstance(passed, bool):
        return None
    criterion = _text(texts[0])
    if not criterion:
        return None
    gate, cmd, too_long = _bound(entry, gate_names)
    return Criterion(criterion, _text(texts[1], True), ran, passed, _number(entry.get("number")),
                     _feature(entry.get("feature")), gate, cmd, too_long)


def _gap(entry: dict) -> Gap | None:
    texts = _strings(entry, "what", "why")
    if texts is None:
        return None
    what = _text(texts[0])
    return Gap(what, _text(texts[1]), _number(entry.get("number")), _feature(entry.get("feature"))) if what else None


def parse(signals: object, gate_names: Collection[str] | None = None) -> Story | None:
    """The story in a result's `signals`, or None when it holds none: not a mapping, `verification` not a mapping,
    a list that is not a list, or nothing valid left in any of the three. `gate_names` are the run's declared gates:
    a criterion's `gate` outside them is dropped (None keeps any)."""
    if not isinstance(signals, dict) or not isinstance(signals.get("verification"), dict):
        return None
    raw = signals["verification"]
    try:
        gates, cut_gates = _items(raw.get("gates"), _gate)
        criteria, cut_criteria = _items(raw.get("criteria"), partial(_criterion, gate_names=gate_names))
        gaps, cut_gaps = _items(raw.get("not_verified"), _gap)
    except ValueError:
        return None
    if not (gates or criteria or gaps):
        return None
    return Story(tuple(gates), tuple(criteria), tuple(gaps), cut_gates + cut_criteria + cut_gaps)


def stale_sha(events: list[dict]) -> str | None:
    """The short sha of the last review fix commit made after `verify` last finished, or None: that verification
    was of the tree before the fix."""
    finished = [i for i, e in enumerate(events)
                if e.get("type") == "step_finished" and e.get("key") == VERIFY_KEY and e.get("status") == "done"]
    if not finished:
        return None
    fixes = [e for e in events[finished[-1] + 1:]
             if e.get("type") == "step_committed" and e.get("key") == REVIEW_FIX_KEY and e.get("sha")]
    return str(fixes[-1]["sha"])[:12] if fixes else None


def _mark(ran: bool, passed: bool) -> str:
    return ("✓" if passed else "✗") if ran else "– not run"


def _span(text: str) -> str:
    """One parsed text as a code span, so markdown, HTML, mentions and issue keywords in it are shown, never acted on.
    Its backticks become apostrophes; an empty text is `(none)`, never an empty span."""
    return f"`{text.replace('`', "'")}`" if text else "(none)"


def _lines(story: Story, with_gates: bool, suffix: str, show=str, marks: Mapping[int, str] | None = None) -> list[str]:
    """One line per gate (when `with_gates`), criterion and gap. `show` renders each prose text; the gate name and the
    evidence are always a code span. `marks` is a verdict suffix per criterion index."""
    marks = marks or {}
    lines = []
    if with_gates:
        lines += [f"- gate {_span(g.gate)}: {show(g.result)} {_mark(True, g.passed)}" for g in story.gates]
    lines += [f"- {show(c.criterion)}: {_span(c.evidence)} {_mark(c.ran, c.passed)}"
              f"{(suffix + marks.get(i, '')) if c.ran else ''}"
              for i, c in enumerate(story.criteria)]
    lines += [f"- not verified: {show(g.what)}: {show(g.why)}" for g in story.not_verified]
    if story.more:
        lines.append(f"- … and {story.more} more")
    return lines


def _stale_suffix(stale: str | None) -> str:
    """The mark of a criterion that ran before the review fix `stale`; empty without one."""
    return f" (before review fix {stale})" if stale else ""


def render_prompt(found: bool, story: Story | None, stale: str | None = None) -> str:
    """The story for a prompt's placeholder: gates, criteria and gaps, one line each. Empty when verify did not run.
    `stale` is the sha of a review fix made after verify: a fixed runner line then comes first and every criterion
    that ran is marked. Without a usable story there is no line."""
    if not found:
        return ""
    if not story:
        return NO_EVIDENCE
    lines = [STALE_NOTE.format(sha=stale), ""] if stale else []
    return "\n".join(lines + _lines(story, True, _stale_suffix(stale)))


def _claims(proof: Mapping | None) -> list[tuple[str, int, str, str]]:
    """The well-formed claims of a `verify_proof` event: (list, index, verdict, reason). The event is read from the
    log, so anything off (a wrong type, a verdict or reason outside the fixed sets) is dropped."""
    from agentflow.verify_proof import REASONS, UNCHECKED, UNPROVEN

    raw = proof.get("claims") if isinstance(proof, Mapping) else None
    found = []
    for claim in raw if isinstance(raw, list) else []:
        if not isinstance(claim, Mapping):
            continue
        which, index, verdict, reason = (claim.get(k) for k in ("list", "index", "verdict", "reason"))
        if (which in ("gates", "criteria") and isinstance(index, int) and not isinstance(index, bool)
                and verdict in (UNPROVEN, UNCHECKED) and isinstance(reason, str) and reason in REASONS):
            found.append((which, index, verdict, reason))
    return found


def _missing(proof: Mapping | None, section: str, key: str) -> list:
    part = proof.get(section) if isinstance(proof, Mapping) else None
    values = part.get(key) if isinstance(part, Mapping) else None
    return list(values) if isinstance(values, list) else []


def _unaccounted(proof: Mapping | None) -> str | None:
    numbers = [n for n in _missing(proof, "criteria", "missing") if isinstance(n, int) and not isinstance(n, bool)]
    features = [f for f in _missing(proof, "features", "missing") if isinstance(f, str) and f.strip()]
    parts = []
    if numbers:
        parts.append(("criterion " if len(numbers) == 1 else "criteria ") + ", ".join(str(n) for n in numbers))
    if features:
        parts.append(("feature " if len(features) == 1 else "features ") + ", ".join(_span(f) for f in features))
    return UNACCOUNTED + "; ".join(parts) if parts else None


def render_pr(found: bool, story: Story | None, stale: str | None, untested: Sequence[str] = (),
              proof: Mapping | None = None) -> list[str]:
    """The story for the pull request body, without the gates (its own section has them). Every model text is a code
    span, so nothing in it renders or links. `stale` is the sha of a review fix made after verify, which every
    criterion that ran is marked with. `untested` (verify with CI as the evidence) are the changed paths no local
    test covers: one more line names each in a code span. `proof` is the latest `verify_proof` event: a criterion
    the runner could not back or check is marked, a gate line it could not back and the numbers and features nothing
    accounts for get a line each. Only fixed text is shown from it."""
    if not found:
        lines = [NOT_RUN]
    elif story is None:
        lines = [NO_EVIDENCE]
    else:
        claims = _claims(proof)
        marks = {i: f" ({verdict}: {reason})" for which, i, verdict, reason in claims if which == "criteria"}
        lines = _lines(story, False, _stale_suffix(stale), _span, marks)
        lines += [f"- verify's line for gate {_span(story.gates[i].gate)} is unproven: {reason}"
                  for which, i, verdict, reason in claims
                  if which == "gates" and verdict == "unproven" and 0 <= i < len(story.gates)]
        unaccounted = _unaccounted(proof)
        if unaccounted:
            lines.append(unaccounted)
    if untested:
        lines.append(UNTESTED_LINE + ", ".join(_span(p) for p in untested))
    return lines


def read_story(run: Run, gate_names: Collection[str] | None = None) -> tuple[bool, Story | None]:
    """Whether verify left a result and the story in it. `found` is False only when there is no result file.
    `gate_names` are passed on to `parse`."""
    path = run.result_path(VERIFY_KEY)
    if not path.exists():  # `read_result` reports a missing file as a `ResultError`, so it is told apart here
        return False, None
    try:
        result = read_result(path)
    except FileNotFoundError:
        return False, None
    except (ResultError, OSError, ValueError):
        return True, None
    return True, parse(result.signals, gate_names)
