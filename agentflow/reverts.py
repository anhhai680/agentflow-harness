"""The rules of the revert rate, which tells the `ci.auto_merge` door whether a lane's merged PRs stay merged. Pure:
reads no file, no clock, runs no process and no `git`.

It works on plain records: `RunPr` (what a finished run's log says about its pull request), `Commit` (one commit of the
base branch's log, untrusted text) and a map of `git patch-id --stable` values. `land` finds which commit of the log
landed each run's PR, `outcome` judges one landed PR against the reverts git found, and `rate` turns the outcomes of a
lane into a `Rate` and a verdict. A commit's message is read for a PR number and 40-hex shas only: a revert names a
sha, or the number of the merge request it reverts. `reverts_run` reads git and acts on what these rules decide.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

WINDOW_DAYS = 30  # a revert this soon after a merge counts against the PR
MIN_SETTLED = 20  # settled merged PRs a lane needs before its rate is trusted
HORIZON = 100  # the rate looks at the newest this-many settled PRs of a lane
LOG_MAX = 5000  # commits read from the base branch, for the log and for the revert scan
PATCH_COMMITS_MAX = 50  # a run's own commits compared by patch id (rule 3)
DEFAULT_MAX_REVERT_RATE = 0.05

REVERTED = "reverted"
CLEAN = "clean"
PENDING = "pending"

ELIGIBLE = "eligible"
TOO_FEW = "too_few"
OVER_BAR = "over_bar"
UNKNOWN = "unknown"

UNREADABLE = "unreadable"
CUT = "cut"

REVERT_LINE = re.compile(r"This reverts commit ([0-9a-f]{40})")
# GitLab's Revert button on a commit that landed a merge request names the MR and no sha (this project's `!N` only)
REVERT_MR = re.compile(r"This reverts merge request !([0-9]{1,9})(?![0-9])")

_NUMBER = re.compile(r"[0-9]{1,9}")
_SUBJECT_FORMS = (  # rule 2's four forms, each anchored; the first group is the PR number
    re.compile(r".* \(#([0-9]{1,9})\)\Z"),
    re.compile(r".* \(!([0-9]{1,9})\)\Z"),
    re.compile(r"Merge pull request #([0-9]{1,9}) from "),
    re.compile(r"Merged PR ([0-9]{1,9}):"),
)
_DAY_S = 86400


@dataclass(frozen=True)
class Commit:
    """One commit of the base log, as git printed it (untrusted text)."""

    sha: str  # 40 lowercase hex
    parents: tuple[str, ...]
    ts: float  # committer time, epoch seconds
    subject: str  # first line only; rule 2 reads it, nothing else does


@dataclass(frozen=True)
class RunPr:
    """What a finished run's log says about its pull request."""

    run: str
    number: int  # from the last `pr_opened` url
    opened_ts: float  # the first `pr_opened` event's `ts`
    pushed: frozenset[str]  # every sha the runner pushed to the PR
    own: tuple[str, ...]  # the run's own commits for rule 3, at most PATCH_COMMITS_MAX
    auto: bool  # the log has `pr_merged`


@dataclass(frozen=True)
class Landed:
    run: str
    merge_ts: float
    shas: frozenset[str]
    auto: bool  # the run's log has `pr_merged`


@dataclass(frozen=True)
class Counted:
    run: str
    outcome: str  # REVERTED, CLEAN or PENDING
    auto: bool
    ts: float  # the run's merge time (`Landed.merge_ts`), for the horizon's order


@dataclass(frozen=True)
class Counts:
    merged: int
    settled: int
    reverted: int
    pending: int
    rate: float | None  # reverted / settled, None when settled == 0; never rounded


@dataclass(frozen=True)
class Rate:
    lane: str
    listed: bool  # `ci.auto_merge` lists the lane
    all: Counts
    auto_merged: Counts  # the same counts over the runs whose `auto` is True
    verdict: str  # ELIGIBLE, TOO_FEW, OVER_BAR or UNKNOWN
    unknown: str  # "" unless verdict is UNKNOWN, then UNREADABLE or CUT
    bar: float  # the `ci.max_revert_rate` it was judged against
    minimum: int  # MIN_SETTLED
    horizon: int  # HORIZON


def pr_number(url: str) -> int | None:
    """The url's last path segment when it is 1 to 9 ASCII digits (a GitHub `/pull/N` and an Azure `/pullrequest/N`)."""
    if not isinstance(url, str):
        return None
    last = url.rsplit("/", 1)[-1]
    return int(last) if _NUMBER.fullmatch(last) else None


def subject_number(subject: str) -> int | None:
    """The `N` of rule 2's four forms, or None."""
    if not isinstance(subject, str):
        return None
    for form in _SUBJECT_FORMS:
        found = form.match(subject)
        if found:
            return int(found.group(1))
    return None


def revert_shas(message: str) -> frozenset[str]:
    """Every sha a `This reverts commit <40 hex>` line names (lowercase only)."""
    if not isinstance(message, str):
        return frozenset()
    return frozenset(REVERT_LINE.findall(message))


def revert_numbers(message: str) -> frozenset[int]:
    """Every merge request number a `This reverts merge request !N` line names."""
    if not isinstance(message, str):
        return frozenset()
    return frozenset(int(n) for n in REVERT_MR.findall(message))


def land(runs: Sequence[RunPr], log: Sequence[Commit], patch_ids: Mapping[str, str]) -> dict[str, Landed]:
    """Rules 1 to 3 over the first-parent `log`. A run no rule matched has no key (unmerged)."""
    matched: dict[str, list[Commit]] = {}  # run id -> the commits that landed it
    by_merge: set[str] = set()  # run ids a rule 1 commit landed
    claimed: set[str] = set()  # log shas rules 1 and 2 matched, for any run
    numbers = [subject_number(c.subject) for c in log]
    for run in runs:
        for commit, number in zip(log, numbers):
            if run.pushed and not run.pushed.isdisjoint(commit.parents):
                by_merge.add(run.run)
            elif number != run.number:
                continue
            matched.setdefault(run.run, []).append(commit)
            claimed.add(commit.sha)
    # rule 3 is only for a run rules 1 and 2 left, and only through the patch ids of its own commits
    open_runs = [(r, _own_ids(r, patch_ids)) for r in runs if r.run not in matched]
    for commit in log:
        if commit.sha in claimed or commit.sha not in patch_ids:
            continue
        pid = patch_ids[commit.sha]
        owners = [r for r, ids in open_runs if r.opened_ts <= commit.ts and pid in ids]
        if owners:  # the run whose PR opened most recently before the commit, then the greatest run id
            owner = max(owners, key=lambda r: (r.opened_ts, r.run))
            matched.setdefault(owner.run, []).append(commit)
    return {
        run.run: Landed(
            run.run,
            min(c.ts for c in matched[run.run]),
            frozenset(c.sha for c in matched[run.run]) | (run.pushed if run.run in by_merge else frozenset()),
            run.auto,
        )
        for run in runs
        if run.run in matched
    }


def _own_ids(run: RunPr, patch_ids: Mapping[str, str]) -> frozenset[str]:
    return frozenset(patch_ids[s] for s in run.own if s in patch_ids)


def outcome(landed: Landed, reverts: Mapping[str, float], now: float, by_number: Sequence[float] = ()) -> str:
    """REVERTED, CLEAN or PENDING: `reverts` maps a reverted sha to its revert's committer time, and `by_number` holds
    the committer time of every commit that reverts the run's merge request by its number."""
    window = WINDOW_DAYS * _DAY_S
    times = [reverts[s] for s in landed.shas if s in reverts] + list(by_number)
    if any(0 <= t - landed.merge_ts <= window for t in times):
        return REVERTED
    return CLEAN if now - landed.merge_ts >= window else PENDING


def horizon(counted: Sequence[Counted]) -> tuple[Counted, ...]:
    """The runs from the newest back to the HORIZON-th settled one (pending runs between them included)."""
    newest_first = sorted(counted, key=lambda c: (c.ts, c.run), reverse=True)
    kept: list[Counted] = []
    settled = 0
    for item in newest_first:
        if item.outcome != PENDING:
            settled += 1
        kept.append(item)
        if settled >= HORIZON:
            break
    return tuple(kept)


def needs_more(counted: Sequence[Counted]) -> bool:
    """True when `counted` holds fewer than HORIZON settled runs, so a cut log may have lost some."""
    return sum(1 for c in counted if c.outcome != PENDING) < HORIZON


def _counts(items: Sequence[Counted]) -> Counts:
    reverted = sum(1 for c in items if c.outcome == REVERTED)
    clean = sum(1 for c in items if c.outcome == CLEAN)
    settled = reverted + clean
    return Counts(
        merged=len(items),
        settled=settled,
        reverted=reverted,
        pending=len(items) - settled,
        rate=reverted / settled if settled else None,
    )


def rate(
    lane: str,
    counted: Sequence[Counted],
    bar: float,
    *,
    listed: bool,
    unknown: str = "",
    minimum: int = MIN_SETTLED,
) -> Rate:
    """The lane's counts over the horizon and its verdict: the first of UNKNOWN, TOO_FEW, OVER_BAR, ELIGIBLE."""
    kept = horizon(counted)
    every = _counts(kept)
    auto = _counts([c for c in kept if c.auto])
    if unknown:
        verdict = UNKNOWN
    elif every.settled < minimum:
        verdict = TOO_FEW
    elif every.rate is not None and every.rate > bar:
        verdict = OVER_BAR
    else:
        verdict = ELIGIBLE
    return Rate(lane, listed, every, auto, verdict, unknown, bar, minimum, HORIZON)


def detail(rate: Rate) -> str:
    """The fixed text of a `revert_rate` skip and of the `validate` warning: the lane, integers and the bar only."""
    if rate.verdict == ELIGIBLE:
        return ""
    if rate.verdict == UNKNOWN:
        why = f"git log cut at {LOG_MAX} commits" if rate.unknown == CUT else "git log unreadable"
        return f"{rate.lane}: revert rate unknown ({why})"
    counts = rate.all
    pct = f"{counts.rate:.1%}" if counts.rate is not None else "no rate"
    return (
        f"{rate.lane}: {counts.reverted} of {counts.settled} settled merged PRs reverted ({pct}); "
        f"needs {rate.minimum} settled at most {rate.bar:.1%}"
    )


def _counts_json(counts: Counts) -> dict:
    return {
        "merged": counts.merged,
        "settled": counts.settled,
        "reverted": counts.reverted,
        "pending": counts.pending,
        "rate": round(counts.rate, 6) if counts.rate is not None else None,
    }


def as_json(rate: Rate) -> dict:
    """The one wire shape of a lane's rate. It holds no sha, run id, URL, PR number or commit text."""
    return {
        "lane": rate.lane,
        "listed": rate.listed,
        **_counts_json(rate.all),
        "auto_merged": _counts_json(rate.auto_merged),
        "verdict": rate.verdict,
        "unknown": rate.unknown,
        "bar": rate.bar,
        "minimum": rate.minimum,
        "horizon": rate.horizon,
        "window_days": WINDOW_DAYS,
    }
