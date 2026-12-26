"""Whether a vuln run's fix is a major version bump, which path the run takes for it, and the plan key of a vuln run.

Pure: it reads no file, clock, git or `gh`. The only inputs are the run's events (the `facts` and `targets` of
`triage_rendered`, the cleaned `signals.triage` strings `flow_control._render_triage` emits, and the approvals that
apply its skips), the pack's `vuln.major_path` and the lane, module and slug a run already has. A model's triage can add scrutiny (`bump: major`) but never remove it: missing or unreadable facts fail toward the long
path.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from agentflow import vuln_batch

_VERSION = re.compile(r"[0-9]+(?:\.[0-9]+)*", re.ASCII)
_LABELS = ("patch", "minor", "major")
_MAX_VERSION_CHARS = 64
_NOTHING_USABLE = "no usable bump label or versions"
_SHORT_MAJOR = "major bump of a development, transitive package"


@dataclass(frozen=True)
class Assessment:
    major: bool
    reason: str


@dataclass(frozen=True)
class PathVerdict:
    full: bool  # the run needs the plan, its approval and the branch review
    reason: str  # one line


def parse_version(text: str) -> tuple[int, ...] | None:
    """The leading dot-separated decimal components of `text` (`4.0.0-rc.1` -> `(4, 0, 0)`), after surrounding
    whitespace and backticks and one leading `v`/`V` are dropped; None when there is no leading digit or the text is
    longer than 64 characters."""
    text = text.strip().strip("`").strip()
    if text[:1] in ("v", "V"):
        text = text[1:]
    if len(text) > _MAX_VERSION_CHARS:
        return None
    match = _VERSION.match(text)
    return tuple(int(part) for part in match.group(0).split(".")) if match else None


def _quote(value: str) -> str:
    """`repr(value)` cut to 64 characters, so a value can't add a line to a reason or make it long."""
    return repr(value)[:_MAX_VERSION_CHARS]


def _differs_at_first_nonzero(current: tuple[int, ...], target: tuple[int, ...]) -> bool:
    width = max(len(current), len(target))
    current = current + (0,) * (width - len(current))
    target = target + (0,) * (width - len(target))
    index = next((i for i, part in enumerate(current) if part), None)
    return current != target if index is None else current[index] != target[index]


def assess(facts: Mapping[str, object]) -> Assessment:
    """Whether the triage `facts` (`bump`, `current_version`, `target_version`) describe a major bump. Never raises.

    Major when the label is `major`, or both versions parse and differ at the first non-zero component of the current
    version (any difference when it has none), or neither the label nor the versions are usable."""
    label = str(facts.get("bump") or "").strip().lower()
    label = label if label in _LABELS else ""
    raw_current = str(facts.get("current_version") or "")
    raw_target = str(facts.get("target_version") or "")
    current, target = parse_version(raw_current), parse_version(raw_target)
    versions = f"{_quote(raw_current)} -> {_quote(raw_target)}"
    if label == "major":
        return Assessment(True, f"bump label {_quote(label)}")
    if current is not None and target is not None:
        if _differs_at_first_nonzero(current, target):
            return Assessment(True, f"{versions} changes the first non-zero component")
        suffix = f"; bump label {_quote(label)}" if label else ""
        return Assessment(False, f"{versions} keeps the first non-zero component{suffix}")
    if label:
        return Assessment(False, f"bump label {_quote(label)}; versions not usable")
    return Assessment(True, _NOTHING_USABLE)


def _unskipped(rows: list, events: list[dict]) -> list[dict]:
    """The rows of the targets a person has not approved to skip; a row that can't be read is `{}`."""
    skips = vuln_batch.approved_skips(events)
    rows = [row if isinstance(row, dict) else {} for row in rows]
    return [row for row in rows if tuple(str(row.get(part)) for part in ("ecosystem", "package", "manifest"))
            not in skips]


def _of_targets(rows: list, events: list[dict]) -> Assessment:
    """Major when any target a person has not approved to skip is; a row that can't be read is major."""
    found = []
    for row in _unskipped(rows, events):
        facts = row.get("facts")
        found.append(assess(facts if isinstance(facts, dict) else {}))
    if not found:
        return Assessment(False, "every target is skipped")
    return next((a for a in found if a.major), found[0])


def _last_triage(events: list[dict]) -> dict | None:
    return next((e for e in reversed(events) if isinstance(e, dict) and e.get("type") == "triage_rendered"), None)


def from_events(events: list[dict]) -> Assessment | None:
    """The assessment of the last `triage_rendered` event: of its `targets` when it has them, else of its `facts`. None
    when there is no such event, or it has neither targets nor a `facts` dict (an earlier event is not used instead)."""
    event = _last_triage(events)
    if event is None:
        return None
    rows, facts = event.get("targets"), event.get("facts")
    if isinstance(rows, list) and rows:
        return _of_targets(rows, events)
    return assess(facts) if isinstance(facts, dict) else None


def path_of(row: object, major_path: str) -> PathVerdict:
    """Which path one `targets` row needs. Never raises. A major bump is short only under `by_risk`, with both versions
    readable, for an alert GitHub calls a development, transitive dependency. `scope` and `relationship` are read from
    the row (the alert's), never from its `facts` (the model's)."""
    row = row if isinstance(row, dict) else {}
    facts = row.get("facts")
    facts = facts if isinstance(facts, dict) else {}
    bump = assess(facts)
    if not bump.major:
        return PathVerdict(False, bump.reason)
    if major_path != "by_risk":
        return PathVerdict(True, f"major bump, and vuln.major_path is {_quote(major_path)}")
    current, target = (str(facts.get(key) or "") for key in ("current_version", "target_version"))
    if parse_version(current) is None or parse_version(target) is None:
        return PathVerdict(True, f"major bump: versions {_quote(current)} -> {_quote(target)} can't be read")
    scope = vuln_batch.listed(row.get("scope"), vuln_batch.SCOPES)
    relationship = vuln_batch.listed(row.get("relationship"), vuln_batch.RELATIONSHIPS)
    if (scope, relationship) == ("development", "transitive"):
        return PathVerdict(False, _SHORT_MAJOR)
    return PathVerdict(True, f"major bump: scope {_quote(scope)}, relationship {_quote(relationship)}")


def path_of_targets(rows: list, major_path: str) -> PathVerdict:
    """The path of a run over the targets `rows`: full when any of them needs it. A short run is explained by a major
    target when it has one."""
    found = [path_of(row, major_path) for row in rows]
    if not found:
        return PathVerdict(False, "every target is skipped")
    short_major = next((v for v in found if v.reason == _SHORT_MAJOR), found[0])
    return next((v for v in found if v.full), short_major)


def path_from_events(events: list[dict], major_path: str) -> PathVerdict | None:
    """Which path the run takes by the last `triage_rendered` event, or None before triage. Its targets a person
    approved to skip don't count; an event with no `targets` rows is judged by its `facts`, which name no alert
    fields."""
    event = _last_triage(events)
    if event is None:
        return None
    rows, facts = event.get("targets"), event.get("facts")
    if isinstance(rows, list) and rows:
        return path_of_targets(_unskipped(rows, events), major_path)
    return path_of({"facts": facts}, major_path) if isinstance(facts, dict) else None


def path_line(verdict: PathVerdict) -> str:
    """The line `triage.md` shows for `verdict`."""
    return f"Path: {'full' if verdict.full else 'short'} ({verdict.reason})"


def plan_key(lane: str, module: str, slug: str) -> str:
    """The plan key of a vuln run that has no module (`vuln-<slug>`), else `""`."""
    return f"vuln-{slug}" if lane == "vuln" and not module and slug else ""
