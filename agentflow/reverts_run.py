"""The revert rate's actor: reads the finished runs' logs and git, and turns them into one `Rate` per lane through
`reverts`' rules. It reads only: no fetch, no push, no `gh`, no network. Every git call starts with
`guards.HARDENED` (no hook, no replace object), and a commit's message is read for a PR number and 40-hex shas only (a
revert names a sha or a merge request number).

It never raises: a ref or a read that fails makes the wanted lanes' verdict `unknown` (`UNREADABLE`).
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from agentflow import auto_merge, events, guards, lessons, retro, reverts

if TYPE_CHECKING:
    from agentflow.config import Config

_HEX40 = re.compile(r"[0-9a-f]{40}")
_PATCH_ID = re.compile(r"[0-9a-f]{40,64}")
_EPOCH = re.compile(r"[0-9]{1,12}")
_PUSHES = ("pr_updated", "pr_opened", "ci_round", "base_synced", "auto_merge_synced", "pr_synced",
           "head_adopted")
_GIT_ERRORS = (OSError, subprocess.CalledProcessError, ValueError)
_LOG_FORMAT = "--format=%H%x1f%P%x1f%ct%x1f%s"
_SCAN_FORMAT = "--format=%H%x1f%ct%x1f%B"


@dataclass(frozen=True)
class _Entry:
    pr: reverts.RunPr
    lane: str
    base: str  # the run's `base_sha`, "" when it is not a sha
    last: str  # the last sha the runner pushed


def rates(repo: Path, cfg: Config, now: datetime, lanes: Collection[str] | None = None) -> dict[str, reverts.Rate]:
    """Each wanted lane's `Rate`, keys sorted. `lanes=None` is every lane with a counted run and every lane
    `ci.auto_merge` lists that the pack has; otherwise exactly the named lanes."""
    bar = _bar(cfg)
    entries = _entries(repo, cfg, lanes)
    named = None if lanes is None else set(lanes)
    pack_listed = {lane for lane in (cfg.ci.get("auto_merge") or []) if lane in cfg.lanes}
    wanted = set(named) if named is not None else {e.lane for e in entries} | pack_listed
    failed = False
    try:
        counted, cut = _read(repo, cfg, now.timestamp(), entries)
    except _GIT_ERRORS:
        counted, cut, failed = {}, False, True
    out: dict[str, reverts.Rate] = {}
    for lane in sorted(wanted):
        items = counted.get(lane, [])
        if named is None and not failed and not items and lane not in pack_listed:
            continue  # a lane none of whose runs landed is not counted
        unknown = reverts.UNREADABLE if failed else reverts.CUT if cut and reverts.needs_more(items) else ""
        out[lane] = reverts.rate(lane, items, bar, listed=auto_merge.listed(cfg, lane), unknown=unknown)
    return out


def _bar(cfg: Config) -> float:
    value = cfg.ci.get("max_revert_rate")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
        return reverts.DEFAULT_MAX_REVERT_RATE
    return float(value)


def _entries(repo: Path, cfg: Config, lanes: Collection[str] | None) -> list[_Entry]:
    """The finished runs of the wanted lanes that opened a PR; a run whose log cannot be read counts for nothing."""
    try:
        finished = retro.finished_runs(repo, None)
    except lessons.RUN_ERRORS:
        return []
    out = []
    for run in finished:
        try:
            lane = run.state.get("pipeline")
            if not isinstance(lane, str) or lane not in (cfg.lanes if lanes is None else lanes):
                continue
            entry = _entry(run, lane)
        except lessons.RUN_ERRORS:
            continue
        if entry is not None:
            out.append(entry)
    return out


def _entry(run, lane: str) -> _Entry | None:
    log = run.events.read()
    opened = [e for e in log if e.get("type") == "pr_opened"]
    if not opened:
        return None
    number = reverts.pr_number(opened[-1].get("url"))
    stamp = events.parse_iso(opened[0].get("ts"))
    pushed = [e["sha"] for e in log if e.get("type") in _PUSHES and isinstance(e.get("sha"), str)
              and _HEX40.fullmatch(e["sha"])]
    if number is None or stamp is None or not pushed:
        return None  # a run with no PR number, open time or pushed sha is not counted
    base = run.state.get("base_sha")
    pr = reverts.RunPr(
        run=str(run.id),
        number=number,
        opened_ts=stamp.timestamp(),
        pushed=frozenset(pushed),
        own=(),
        auto=any(e.get("type") == "pr_merged" for e in log),
    )
    return _Entry(pr, lane, base if isinstance(base, str) and _HEX40.fullmatch(base) else "", pushed[-1])


def _read(repo: Path, cfg: Config, now: float, entries: list[_Entry]) -> tuple[dict[str, list[reverts.Counted]], bool]:
    """Each lane's counted runs, and whether the log or the scan stopped at `LOG_MAX`."""
    ref = f"refs/remotes/origin/{cfg.project.fork_from}"
    _git(repo, "rev-parse", "--verify", "--quiet", ref + "^{commit}")
    if not entries:
        return {}, False
    log, cut_log = _log(repo, ref, int(min(e.pr.opened_ts for e in entries)))
    landed = reverts.land([e.pr for e in entries], log, {})
    open_entries = [e for e in entries if e.pr.run not in landed]
    own = _own_commits(repo, open_entries)
    if own:
        claimed = {sha for item in landed.values() for sha in item.shas}
        floor = min(e.pr.opened_ts for e in open_entries if e.pr.run in own)
        wanted = [sha for shas in own.values() for sha in shas]
        wanted += [c.sha for c in log if c.sha not in claimed and len(c.parents) <= 1 and c.ts >= floor]
        try:
            patch_ids = _patch_ids(repo, list(dict.fromkeys(wanted)))
        except _GIT_ERRORS:
            patch_ids = {}  # no rule 3 this time
        landed = reverts.land([replace(e.pr, own=own.get(e.pr.run, ())) for e in entries], log, patch_ids)
    lane_of = {e.pr.run: e.lane for e in entries}
    number_of = {e.pr.run: e.pr.number for e in entries}
    provisional = _counted(landed, lane_of, number_of, ({}, {}), now)
    # a revert can only shorten a horizon (a pending run turns settled), so this read is a superset
    since = min((c.ts for items in provisional.values() for c in reverts.horizon(items)), default=None)
    if since is None:
        return provisional, cut_log
    found, cut_scan = _scan(repo, ref, int(since))
    return _counted(landed, lane_of, number_of, found, now), cut_log or cut_scan


def _counted(landed: dict[str, reverts.Landed], lane_of: dict[str, str], number_of: dict[str, int],
             found: tuple[dict[str, float], dict[int, list[float]]],
             now: float) -> dict[str, list[reverts.Counted]]:
    by_sha, by_number = found
    out: dict[str, list[reverts.Counted]] = {}
    for run, item in landed.items():
        outcome = reverts.outcome(item, by_sha, now, by_number.get(number_of[run], ()))
        out.setdefault(lane_of[run], []).append(reverts.Counted(run, outcome, item.auto, item.merge_ts))
    return out


def _run(repo: Path, *args: str, stdin: bytes | None = None) -> bytes:
    return subprocess.run(["git", *guards.HARDENED, *args], cwd=repo, capture_output=True, check=True,
                          input=stdin).stdout


def _git(repo: Path, *args: str) -> str:
    return _run(repo, *args).decode("utf-8", "replace")


def _log(repo: Path, ref: str, since: int) -> tuple[list[reverts.Commit], bool]:
    """The first-parent commits of `ref` committed since `since`, newest first, at most `LOG_MAX`; True when cut."""
    out = _git(repo, "log", "-z", "--first-parent", "--no-show-signature", f"--since=@{since}",
               f"--max-count={reverts.LOG_MAX + 1}", _LOG_FORMAT, ref)
    commits = []
    for record in out.split("\0"):
        parts = record.strip().split("\x1f", 3)
        if len(parts) < 4:
            continue
        sha, parents, stamp, subject = parts
        if not _HEX40.fullmatch(sha) or not _EPOCH.fullmatch(stamp):
            continue
        shas = tuple(parents.split())
        if all(_HEX40.fullmatch(p) for p in shas):
            commits.append(reverts.Commit(sha, shas, float(stamp), subject))
    return commits[: reverts.LOG_MAX], len(commits) > reverts.LOG_MAX


def _scan(repo: Path, ref: str, since: int) -> tuple[tuple[dict[str, float], dict[int, list[float]]], bool]:
    """The reverts over every commit of `ref` (any parent) since `since`, at most `LOG_MAX`; True when cut. First,
    each sha a revert names mapped to the earliest committer time of a commit that reverts it. Second, each merge
    request number a revert names mapped to every such time: a number is known before the merge, so keeping only the
    earliest would let a commit made before it hide the real revert."""
    out = _git(repo, "log", "-z", "--no-show-signature", f"--since=@{since}",
               f"--max-count={reverts.LOG_MAX + 1}", _SCAN_FORMAT, ref)
    records = [r for r in out.split("\0") if r.strip()]
    found: dict[str, float] = {}
    numbered: dict[int, list[float]] = {}
    for record in records[: reverts.LOG_MAX]:
        parts = record.strip().split("\x1f", 2)
        if len(parts) < 3 or not _EPOCH.fullmatch(parts[1]):
            continue
        stamp = float(parts[1])
        for sha in reverts.revert_shas(parts[2]):
            found[sha] = min(stamp, found.get(sha, stamp))
        for number in reverts.revert_numbers(parts[2]):
            numbered.setdefault(number, []).append(stamp)
    return (found, numbered), len(records) > reverts.LOG_MAX


def _own_commits(repo: Path, entries: list[_Entry]) -> dict[str, tuple[str, ...]]:
    """Each unlanded run's own commits (the ones between its base and its last pushed sha); a read that fails leaves
    that run without any."""
    out = {}
    for entry in entries:
        if not entry.base or not entry.last:
            continue
        try:
            listed = _git(repo, "rev-list", "--first-parent", "--no-merges",
                          f"--max-count={reverts.PATCH_COMMITS_MAX}", f"{entry.base}..{entry.last}")
        except _GIT_ERRORS:
            continue
        shas = tuple(s for s in listed.split() if _HEX40.fullmatch(s))
        if shas:
            out[entry.pr.run] = shas
    return out


def _patch_ids(repo: Path, shas: list[str]) -> dict[str, str]:
    """`git patch-id --stable` of each commit, by sha (a commit with no diff has none)."""
    if not shas:
        return {}
    diff = _run(repo, "log", "--no-walk=unsorted", "--stdin", "-p", "--no-ext-diff", "--no-textconv",
                "--no-show-signature", "--format=commit %H", stdin=("\n".join(shas) + "\n").encode())
    out = _run(repo, "patch-id", "--stable", stdin=diff).decode("utf-8", "replace")
    ids = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and _PATCH_ID.fullmatch(parts[0]) and _HEX40.fullmatch(parts[1]):
            ids[parts[1]] = parts[0]
    return ids
