"""The pure rules of a graph refresh pass (K9w): which repositories are due, in what order, within what budget, and
the status record a pass leaves for `status` and the dashboard.

It reads no file, clock, environment or repository: the caller hands in the facts (a `Candidate` per repository, the
elapsed time, the environment). The status record is read back from a file any process could have written, so
`parse_status` treats it as untrusted and returns None for anything but a well-formed record.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from agentflow import layers

# Provisional (K9w ships these unmeasured; decision 25 of the proposal stays open): a pass builds at most this many
# repositories, and starts no further build once it has run this long.
MAX_BUILDS_PER_PASS = 2
PASS_BUDGET_S = 30.0

STATUS_BYTES_MAX = 262_144  # a status file larger than this is not read
STATUS_ROWS_MAX = layers.MAX_WORKSPACE_ENTRIES  # one row per repository of the workspace
STATES = ("current", "built", "moved", "busy", "failed", "no_commit", "refused")
CURRENT_STATES = ("current", "built")  # the states in which an index is at its base commit
NOTE_MAX = 200
BUSY_NOTE = "another build is running"

LABEL_MAX = 100  # copied from graph_workspace.LABEL_MAX (that module reads files; this one reads none)
_ID = re.compile(r"[A-Za-z0-9_.@+-]{1,100}")  # copied from graph_links.ID
_COMMIT = re.compile(r"[0-9a-f]{40}")
_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f  ‪-‮⁦-⁩]")  # as graph_links._CONTROL
_RUN_VARS = ("AGENTFLOW_RUN", "AGENTFLOW_GRAPH_SNAPSHOT")
_VERSION = 1


@dataclass(frozen=True)
class Candidate:
    id: str
    label: str
    built_at: float | None  # the store's meta `built_at`; None: never built
    indexed: str | None  # the store's meta `commit`
    base: str | None  # graph_git.base_commit; None: no commit to index
    note: str | None = None  # a placement refusal: never built
    stale: bool = False  # the store was built by another engine version: its readers' facts are not trusted


def moved(c: Candidate) -> bool:
    """The base branch is past what the store indexed, or the store's engine is not this one, and the repository may be
    built."""
    return c.base is not None and (c.base != c.indexed or c.stale) and c.note is None


def due(cands: Sequence[Candidate]) -> list[Candidate]:
    """The moved repositories, never-built first, then the oldest build first, then by id."""
    return sorted(
        (c for c in cands if moved(c)),
        key=lambda c: (c.built_at is not None, c.built_at if c.built_at is not None else 0.0, c.id),
    )


def may_build(built: int, elapsed_s: float) -> bool:
    return built < MAX_BUILDS_PER_PASS and elapsed_s < PASS_BUDGET_S


def refused_here(environ: Mapping[str, str]) -> str | None:
    """Why a pass must not run in this process, or None. A run's agent reads only its pinned snapshot."""
    for name in _RUN_VARS:
        if name in environ:
            return f"inside an agentflow run ({name} is set)"
    return None


def state_of(c: Candidate, built: bool, error: str | None) -> str:
    if built:
        return "built"
    if c.note is not None:
        return "refused"
    if c.base is None:
        return "no_commit"
    if error is not None:
        return "busy" if error == BUSY_NOTE else "failed"
    return "moved" if moved(c) else "current"


@dataclass(frozen=True)
class RepoStatus:
    id: str
    label: str
    commit: str  # the commit the store indexes now; "" when it has none
    built_at: float | None
    behind: int | None  # commits the base is past `commit`; None: not known
    state: str
    dropped: int  # files the extractors cut or dropped, summed over the store
    note: str


@dataclass(frozen=True)
class Status:
    running: bool
    started_at: float
    finished_at: float | None
    repos: tuple[RepoStatus, ...]

    @property
    def current(self) -> int:
        return sum(1 for r in self.repos if r.state in CURRENT_STATES)


def status_json(status: Status) -> dict:
    return {
        "version": _VERSION,
        "running": status.running,
        "started_at": status.started_at,
        "finished_at": status.finished_at,
        "repos": [
            {
                "id": r.id,
                "label": r.label,
                "commit": r.commit,
                "built_at": r.built_at,
                "behind": r.behind,
                "state": r.state,
                "dropped": r.dropped,
                "note": r.note,
            }
            for r in status.repos
        ],
    }


_TOP = ("version", "running", "started_at", "finished_at", "repos")
_ROW = ("id", "label", "commit", "built_at", "behind", "state", "dropped", "note")


def _number(value: object) -> float | None:
    """A finite JSON number as a float, or None (a bool, a string, nan, inf and a digit string too big for a float)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        out = float(value)
    except OverflowError:
        return None
    return out if math.isfinite(out) else None


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _parse_row(raw: object) -> RepoStatus | None:
    if not isinstance(raw, dict) or any(k not in raw for k in _ROW):
        return None
    ident, label, commit, state, note = raw["id"], raw["label"], raw["commit"], raw["state"], raw["note"]
    if not (isinstance(ident, str) and _ID.fullmatch(ident)):
        return None
    if not (isinstance(label, str) and 1 <= len(label) <= LABEL_MAX and label.isprintable()):
        return None
    if not (isinstance(commit, str) and (commit == "" or _COMMIT.fullmatch(commit))):
        return None
    if not (isinstance(state, str) and state in STATES) or not isinstance(note, str):
        return None
    built_at = None if raw["built_at"] is None else _number(raw["built_at"])
    if raw["built_at"] is not None and built_at is None:
        return None
    behind = None if raw["behind"] is None else _count(raw["behind"])
    if raw["behind"] is not None and behind is None:
        return None
    dropped = _count(raw["dropped"])
    if dropped is None:
        return None
    return RepoStatus(
        id=ident,
        label=label,
        commit=commit,
        built_at=built_at,
        behind=behind,
        state=state,
        dropped=dropped,
        note=_CONTROL.sub(" ", note)[:NOTE_MAX],
    )


def parse_status(raw: object) -> Status | None:
    """A well-formed status record, or None. A note is cut and cleaned, never refused; everything else is exact."""
    if not isinstance(raw, dict) or any(k not in raw for k in _TOP):
        return None
    version = raw["version"]
    if isinstance(version, bool) or version != _VERSION or not isinstance(raw["running"], bool):
        return None
    started_at = _number(raw["started_at"])
    finished_at = None if raw["finished_at"] is None else _number(raw["finished_at"])
    if started_at is None or (raw["finished_at"] is not None and finished_at is None):
        return None
    rows = raw["repos"]
    if not isinstance(rows, list) or len(rows) > STATUS_ROWS_MAX:
        return None
    parsed = [_parse_row(r) for r in rows]
    if any(r is None for r in parsed):
        return None
    return Status(
        running=raw["running"],
        started_at=started_at,
        finished_at=finished_at,
        repos=tuple(r for r in parsed if r is not None),
    )
