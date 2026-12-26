# Spec: merge doors — a revert-rate door and path exclusions for `ci.auto_merge` — V1

Status: done

**Depends on:** verify-proof

Module 5 of the slop-prevention map (`docs/proposals/agentflow-slop-prevention-proposal.md` §4.4 and §5 Phase 3; the
map is in `docs/specs/agentflow-invariant-checks.md`, "Capability map"). It depends on `verify-proof`
(`docs/specs/agentflow-verify-proof.md`), whose `proven` obligation the `conformance` door already includes.

## Objective

`ci.auto_merge` lists the lanes whose runs merge their own PR inside the `ci` step. Today a listed run merges when
`auto_merge.eligibility` finds none of its five reasons (`findings_filed`, `conformance`, `security_path`,
`vuln_code_change`, `human_override`) and the forge says the PR is mergeable. Measured on `main` (2026-12-12):

1. **Nothing knows whether a merged PR stayed merged.** `auto_merged` counts the runner's merges, and nothing counts
   the ones a person later reverted. The proposal asks to auto-merge a lane "only after `agentflow scorecard` confirms
   low revert rates", and no such figure exists.
2. **A lane merges itself from its first run.** Listing a lane turns the merge on with no track record behind it.
3. **A pack cannot name a one-way door.** The proposal keeps release and publishing workflows, safety logic and pack
   schemas behind a human. The only path doors today are the security overlay's `when_paths` (`security_path`) and
   the vuln lane's dependency files; a pack has no list of paths whose change a person must merge.
4. **A PR that changes its own CI merges on that CI.** A run that edits `.github/workflows/**` is judged by the
   workflows it edited, and `ci.auto_merge` still merges it.
5. **Nothing warns about listing `feature`**, the lane the proposal names as a one-way door.

**What we build:**

- A **revert rate per lane**, read from git only: for each of the newest 100 settled finished runs of the lane whose PR
  landed on `origin/<fork_from>`, whether a later commit there reverted it within 30 days. `agentflow scorecard` and the
  dashboard's Metrics tab show it, with the auto-merged PRs as their own figure.
- A **revert-rate door**: a run of a listed lane whose lane is over `ci.max_revert_rate` (default `0.05`) or has fewer
  than 20 settled merged PRs only marks its PR ready, with the skip reason `revert_rate`.
- A **path door**: a run whose PR changes a path the new `ci.auto_merge_exclude` globs match, or a path of the CI floor
  (`ci_evidence.effective_ci_paths`, which always includes `.github/workflows/**`, the Azure Pipelines paths on Azure
  Repos, and the pack's `verify.ci_paths`), only marks its PR ready, with the skip reason `excluded_path`.
- `validate` **warnings** for a listed `feature` lane and for a listed lane that is over the bar or under the sample.

**Success:** a lane earns auto-merge only after 20 settled merged PRs at a revert rate of at most 5%; a PR touching CI
configuration or an excluded path never merges itself; the operator sees each lane's rate and why a run did not merge.

## Decided (the user's answers to the idea questions, 2026-12-12)

- **q1 — Detecting a revert (A).** Git only: a later commit on `origin/<fork_from>` whose message says
  `This reverts commit <sha>`, naming a commit the run's PR landed (squash, merge or rebase). It works on GitHub and
  Azure Repos alike, with no host call. A fix-forward or a partial hand revert is not counted. Since GitLab L4
  (`agentflow-issue-282.md` D24), GitLab's `This reverts merge request !N` counts too.
- **q2 — The denominator (A).** Every merged PR of the lane's finished runs, whoever merged it (a person or the
  runner). The auto-merged ones are also shown as their own figure. A lane can earn a rate before `ci.auto_merge`
  lists it.
- **q3 — The window (A).** 30 days. A revert later than 30 days after the merge does not count; a PR merged less than
  30 days ago and not reverted is `pending` and not in the rate.
- **q4 — What the rate does (B).** It is reported (scorecard, Metrics tab, a `validate` warning) **and** it is a
  runtime door: a run of a listed lane over the bar or under the minimum sample only marks its PR ready, with the new
  `auto_merge_skipped` reason `revert_rate`. Always on: a pack that lists lanes today stops merging until each lane
  has the sample.
- **q5 — The bar (A).** One protected pack key, `ci.max_revert_rate` (default `0.05`), and a fixed engine minimum of
  20 merged PRs (as K5's 20 observed questions). The proposal's 0.5% needs about 200 merges to tell, so it is not the
  default.
- **q6 — Excluded paths (A).** A new protected key `ci.auto_merge_exclude: [globs]` for every listed lane, matched
  against the PR's own changed files (merge-base to the pushed head). A match only marks the PR ready, with skip
  reason `excluded_path`, and the detail names the paths.
- **q7 — An engine floor (B).** The CI paths floor of `ci_evidence` (`.github/workflows/**`, plus the Azure Pipelines
  paths on Azure Repos) and the pack's `verify.ci_paths` are always excluded; a pack can add paths, never remove
  these. A change to how CI judges the PR never merges itself.
- **q8 — Listing `feature` (A).** A `validate` warning. The pack still loads, and a `feature` run merges subject to
  the other doors.

Settled before the questions (the idea step): the scope is the capability map's row; the rate is per lane because
`ci.auto_merge` is a list of lanes; the existing doors stay as they are, and a new door is one more `SKIP_REASONS`
entry and an `auto_merge_skipped` event, never a stop; this repository's pack lists no `ci.auto_merge` lane and keeps
`[]`; cross-model review is out of scope.

## Behaviour

### A. Which PR a run landed

The input is a **finished run** (`retro.finished_runs`) whose `pipeline` is the lane and whose log has a `pr_opened`
event. From the log the runner takes: the PR number (the last `pr_opened` URL's final path segment, digits only), the
time the PR opened, and every sha the runner pushed to the PR (the events `ci_lane._pushed_sha` reads: `pr_updated`,
`pr_opened`, `ci_round`, `base_synced`, `auto_merge_synced`, `pr_synced`). A run with none of these is not counted.

The base log is `origin/<fork_from>` as the local ref holds it (no fetch of its own; the `ci` step reads it after its
own fetch). The runner reads the first-parent commits committed after the oldest counted run's PR opened, at most
`LOG_MAX` (5000) commits, each as its sha, parents, committer time and subject. A first-parent commit **lands** the
run's PR, first rule that holds:

1. **Merge commit:** one of its parents is a sha the run pushed.
2. **Squash or merge, by message:** its subject ends with ` (#N)` (GitHub's squash, and the runner's own
   `merge_args`), ends with ` (!N)` (the runner's Azure completion, `azure_checks.merge_message`), starts with
   `Merge pull request #N from ` (GitHub's merge commit) or starts with `Merged PR N:` (Azure's default), where `N` is
   the run's PR number.
3. **Rebase:** its `git patch-id --stable` equals the patch id of one of the run's own commits (the commits between
   the run's `base_sha` and its last pushed sha that the runner made, at most `PATCH_COMMITS_MAX` (50) per run), and it
   was committed after the PR opened. Patch ids are computed only for a run no rule 1 or 2 matched, and only for
   first-parent commits that rules 1 and 2 left unclaimed.

A run's **landed set** is every commit a rule matched (a rebase lands several), plus the run's pushed shas for a merge
commit (a revert of a merge commit names the merge commit; one of a branch commit names that commit). Its **merge
time** is the earliest committer time in the landed set on the base. A run whose PR landed nowhere in the log is
`unmerged` and not counted. Commit messages are untrusted text: only the PR number pattern and 40-hex shas are read
from them, and no message text reaches an event, a view or a prompt.

### B. Which PR was reverted

A **revert** is any commit reachable from `origin/<fork_from>` (not only first-parent: a revert PR may be merged with a
merge commit) committed after the oldest merge inside the horizon (§C), whose full message contains
`This reverts commit <40 hex>` (git's own `revert` line, kept by GitHub's Revert button and by a squash of the revert
PR), or `This reverts merge request !N` (GitLab's Revert button on a commit that landed a merge request, which names no
sha; added by `agentflow-issue-282.md` D24, or such a revert would count as clean). Every 40-hex sha after the first
phrase and every number of 1 to 9 digits after the second is read; nothing else is. A number reverts the run whose PR has
it, and every commit naming it is tried against the window, since a number is known before the merge.

Each counted run is then exactly one of:

| Outcome | Rule |
|---|---|
| `reverted` | a revert names a sha in its landed set, committed within `WINDOW_DAYS` (30) of its merge time |
| `clean` | no such revert, and its merge time is 30 days or more before now |
| `pending` | no such revert yet, and it merged less than 30 days ago |

A revert inside the window counts at once, before the window closes. A revert that is itself reverted later still
counts (V1 reads no "Reapply"). A revert later than the window does not count.

### C. The rate

`reverts.rate(lane, counted, bar, *, listed, unknown, minimum) -> Rate` (pure; exact in Contracts C1) gives, per
lane:

- `merged`: counted runs (`reverted` + `clean` + `pending`); `settled`: `reverted` + `clean`; `reverted`; `pending`;
- `rate`: `reverted / settled`, or none when `settled` is 0;
- `auto_merged`: the same four counts for the runs whose log has a `pr_merged` event (the runner's own merge);
- the counts are over the horizon below (the newest 100 settled runs), so `settled` is at most `HORIZON`;
- `verdict`: `eligible` (`settled >= MIN_SETTLED` (20) and `rate <= ci.max_revert_rate`), `too_few`
  (`settled < 20`), `over_bar` (`rate > ci.max_revert_rate`) or `unknown` (git could not be read, or the log or scan hit
  `LOG_MAX` with fewer than `HORIZON` settled runs in reach).

**The horizon.** The rate looks at the newest `HORIZON` (100) settled runs of the lane, ordered by merge time (run id
breaks a tie), and no further back: `reverts.rate` keeps the runs from the newest back to the 100th newest settled one
(`pending` runs between them included) and drops every older run from all the counts. A lane with fewer than 100 settled
runs counts all of them. So a lane that has got worse loses its door within 100 PRs, and an old record cannot carry it.

The log is read back to the oldest run's PR open time, at most `LOG_MAX` commits (§A). A run that landed before the oldest
commit read is not judged and is dropped like an older one. If the log or the revert scan was cut at `LOG_MAX` and the
reached part holds fewer than `HORIZON` settled runs, runs may have been lost to the cut, so the verdict is `unknown`
(cause `CUT`); with 100 settled runs in reach, the cut loses nothing the horizon would keep, and the verdict is read
normally. A lane therefore never stays `unknown` for good once it has 100 settled runs inside the last `LOG_MAX` commits.

### D. The two doors in `eligibility`

`auto_merge.eligibility` stays pure and gains two keyword-only inputs with no default (Contracts C3), computed by
`ci_lane._auto_merge` before it is called (C4): `excluded` (the changed paths the doors' globs match) and
`rate: Rate | None` (the lane's rate, read only when the lane is listed). The chain becomes, first failing reason wins:

`findings_filed`, `conformance`, `security_path`, `excluded_path`, `vuln_code_change`, `human_override`,
`revert_rate`.

- **`excluded_path`**: the PR's changed paths are `guards.changed_paths(worktree, merge-base(origin/<fork_from>,
  sha)^{tree}, sha^{tree})`, matched with `guards.path_matches` against the **effective exclusions**:
  `ci_evidence.effective_ci_paths(verify.ci_paths, forge host)` followed by `ci.auto_merge_exclude`, each pattern once.
  The detail names the matched paths, cut to `EVENT_EXTRA_MAX`. Paths git cannot list are `["(unreadable)"]` and fail
  the door, as `_vuln_changed` does.
- **`revert_rate`**: any verdict but `eligible`. The detail is fixed text built from integers and the bar only, for
  example `bug: 2 of 18 settled merged PRs reverted (11.1%); needs 20 settled at most 5.0%` or
  `bug: revert rate unknown (git log unreadable)`.

A skip is `auto_merge_skipped` with the reason, and the step finishes `done` with the PR ready for review, as for every
other reason. It is never a stop. `SKIP_REASONS` and the playbook §8 table gain the two reasons, and the
`auto_merge_skipped:<reason>` signal counts them with no change to `signals.py`.

### E. Reporting

- **`agentflow scorecard`** prints a "Revert rate" section after the lanes' signal rows: one line per lane that has a
  counted run or that `ci.auto_merge` lists, with `merged`, `settled`, `reverted`, `pending`, the rate, the auto-merged
  figure and the verdict against the bar. The section ignores `--from`/`--to` (it is the door's own figure) and is
  printed with or without a frozen baseline. `--json` gains a top-level `revert_rate` object keyed by lane with the
  fields of §C.
- **The Metrics tab** (`dashboard_ui/metrics.js`) renders the same `revert_rate` object from `GET /api/scorecard`
  as a table under the scorecard, every value set as text through `el()`.
- **`validate`** adds warnings (never errors) when `ci.auto_merge` lists:
  - `feature`: a one-way door warning (exact text in Contracts C9; an engine message names no document of this
    repository);
  - a lane whose verdict is `too_few`, `over_bar` or `unknown`, naming the counts and saying its runs will only mark
    PRs ready. Like the `autonomy.precedent` evidence warning, it reads the finished runs' logs, and an unreadable log
    counts for nothing; it also reads git, read-only, with no fetch.

### F. The config keys

| Key | Default | Type | Protected | `validate` |
|---|---|---|---|---|
| `ci.max_revert_rate` | `0.05` | number, `0 <= x <= 1` | yes (`_PROTECTED_KEYS`) | error when not a number (a bool is not one) or out of range |
| `ci.auto_merge_exclude` | `[]` | list of glob strings (`guards.path_matches` rules) | yes (`_PROTECTED_KEYS`) | error when not a list of non-empty strings |

Both go in `agentflow/defaults/config.yaml` under `ci:` with a comment, in `config.py`'s `CI_KEYS`/`CI_OPTIONAL` (and
`CI_LISTS` for the list), in `config_edit._PROTECTED_KEYS`, in a `test_config_edit.py` case each, and in a playbook §14
line each. `MIN_SETTLED`, `HORIZON`, `WINDOW_DAYS`, `LOG_MAX` and `PATCH_COMMITS_MAX` are engine constants in `reverts.py`, not
keys.

Both keys are in `CI_OPTIONAL`, so a pack that writes its own `ci:` block may leave them out. A missing or `null`
`ci.max_revert_rate` reads as `reverts.DEFAULT_MAX_REVERT_RATE` (`0.05`), never as "no bar"; a missing or `null`
`ci.auto_merge_exclude` reads as `[]` (the floor still applies). The generic `CI_KEYS` number loop skips
`max_revert_rate` (its own check gives the one error for it), so each key has at most one error, at the path
`ci.<key>`:

- `ci.max_revert_rate`: `max_revert_rate must be a number from 0 to 1` for a bool, a non-number, a non-finite number
  or a value outside `0..1`.
- `ci.auto_merge_exclude`: `auto_merge_exclude must be a list of path globs (non-empty strings)` for anything but a
  list of non-empty strings.

## Contracts

This module adds no HTTP route. `GET /api/scorecard` (and its scoped form `/api/repos/<id>/scorecard`) gains one
additive key; no event type is added and no event gains a field. Every name below is exact; the plan may add private
helpers but not change these.

### Contracts this module provides

**C1 — `agentflow/reverts.py` (pure: no file, no clock, no process).** Constants: `WINDOW_DAYS = 30`,
`MIN_SETTLED = 20`, `HORIZON = 100`, `LOG_MAX = 5000`, `PATCH_COMMITS_MAX = 50`, `DEFAULT_MAX_REVERT_RATE = 0.05`; outcomes
`REVERTED`, `CLEAN`, `PENDING` (`"reverted"`, `"clean"`, `"pending"`); verdicts `ELIGIBLE`, `TOO_FEW`, `OVER_BAR`,
`UNKNOWN` (`"eligible"`, `"too_few"`, `"over_bar"`, `"unknown"`); unknown causes `UNREADABLE`, `CUT`
(`"unreadable"`, `"cut"`); `REVERT_LINE` (the §Code style pattern). Records, all `@dataclass(frozen=True)`:

```python
class Commit:          # one commit of the base log, as git printed it (untrusted text)
    sha: str           # 40 lowercase hex
    parents: tuple[str, ...]
    ts: float          # committer time, epoch seconds
    subject: str       # first line only; rule 2 reads it, nothing else does

class RunPr:           # what a finished run's log says about its PR (§A)
    run: str           # the run id
    number: int        # from the last `pr_opened` url
    opened_ts: float   # the first `pr_opened` event's `ts`
    pushed: frozenset[str]   # every sha of the §A event types
    own: tuple[str, ...]     # the run's own commits for rule 3, at most PATCH_COMMITS_MAX
    auto: bool         # the log has `pr_merged`

class Landed:          # as §Code style
    run: str
    merge_ts: float
    shas: frozenset[str]
    auto: bool

class Counted:
    run: str
    outcome: str       # REVERTED, CLEAN or PENDING
    auto: bool
    ts: float          # the run's merge time (`Landed.merge_ts`), for the horizon's order

class Counts:
    merged: int; settled: int; reverted: int; pending: int
    rate: float | None     # reverted / settled, None when settled == 0; never rounded

class Rate:
    lane: str
    listed: bool           # `ci.auto_merge` lists the lane
    all: Counts
    auto_merged: Counts    # the same counts over the runs whose `auto` is True
    verdict: str           # ELIGIBLE, TOO_FEW, OVER_BAR or UNKNOWN
    unknown: str           # "" unless verdict is UNKNOWN, then UNREADABLE or CUT
    bar: float             # the `ci.max_revert_rate` it was judged against
    minimum: int           # MIN_SETTLED
    horizon: int           # HORIZON
```

Functions:

- `pr_number(url: str) -> int | None`: the url's last path segment when it is 1 to 9 digits, else None (a GitHub
  `/pull/N` and an Azure `/pullrequest/N` alike).
- `subject_number(subject: str) -> int | None`: the `N` of rule 2's four forms (` (#N)` or ` (!N)` at the end,
  `Merge pull request #N from ` or `Merged PR N:` at the start), else None.
- `revert_shas(message: str) -> frozenset[str]`: every 40-hex sha `REVERT_LINE` finds (lowercase only; a short or
  uppercase sha is not read).
- `land(runs: Sequence[RunPr], log: Sequence[Commit], patch_ids: Mapping[str, str]) -> dict[str, Landed]`: rules 1 to
  3 of §A over the first-parent `log` (newest first, as git prints it); `patch_ids` maps a sha (a log commit or a
  run's `own` commit) to its `git patch-id --stable`, and a sha it lacks never matches rule 3. A run no rule matched
  has no key (`unmerged`).
- `revert_numbers(message: str) -> frozenset[int]`: every merge request number a `This reverts merge request !N` line
  names (1 to 9 digits).
- `outcome(landed: Landed, reverts: Mapping[str, float], now: float, by_number: Sequence[float] = ()) -> str`: as §Code
  style; `reverts` maps a reverted sha to the earliest committer time of a revert naming it, and `by_number` holds every
  committer time of a revert naming the run's PR number.
- `rate(lane: str, counted: Sequence[Counted], bar: float, *, listed: bool, unknown: str = "",
  minimum: int = MIN_SETTLED) -> Rate`: the §C verdict, first that holds: `UNKNOWN` when `unknown` is set, `TOO_FEW`
  when `settled < minimum`, `OVER_BAR` when `rate > bar`, else `ELIGIBLE`. It first applies `horizon(counted)`, so
  the counts are those of the newest `HORIZON` settled runs, even when the verdict is `UNKNOWN` (they may be partial).
- `horizon(counted: Sequence[Counted]) -> tuple[Counted, ...]`: sorts by `(ts, run)` newest first, and returns the
  runs from the newest back to the `HORIZON`th settled one (`REVERTED` or `CLEAN`), `PENDING` runs between them
  included; with fewer than `HORIZON` settled runs, all of `counted`. An older run is dropped, never reported.
- `needs_more(counted: Sequence[Counted]) -> bool`: True when `counted` holds fewer than `HORIZON` settled runs, which
  is when a cut log or scan makes the verdict `UNKNOWN` (the actor's test, C2).
- `detail(rate: Rate) -> str`: the fixed text of `revert_rate` skips and the `validate` warning, built from the lane
  name, integers and the bar only:
  - `TOO_FEW`/`OVER_BAR`: `<lane>: <reverted> of <settled> settled merged PRs reverted (<pct>); needs <minimum>
    settled at most <bar pct>`, where a percentage is `f"{x:.1%}"` and `<pct>` is `no rate` when `settled` is 0;
  - `UNKNOWN`: `<lane>: revert rate unknown (git log unreadable)` or `<lane>: revert rate unknown (git log cut at
    <LOG_MAX> commits)`;
  - `ELIGIBLE`: `""`.
- `as_json(rate: Rate) -> dict`: the one wire shape of a lane's rate (the CLI's `--json`, `GET /api/scorecard`):

  ```json
  {"lane": "bug", "listed": true, "merged": 25, "settled": 21, "reverted": 1, "pending": 4, "rate": 0.047619,
   "auto_merged": {"merged": 6, "settled": 5, "reverted": 0, "pending": 1, "rate": 0.0},
   "verdict": "eligible", "unknown": "", "bar": 0.05, "minimum": 20, "horizon": 100, "window_days": 30}
  ```

  `rate` is `null` when `settled` is 0. It holds no sha, run id, URL, PR number or commit text: only the lane name,
  integers, the bar and the fixed vocabularies above.

**C2 — `agentflow/reverts_run.py` (the actor).** One function:

`rates(repo: Path, cfg: Config, now: datetime, lanes: Collection[str] | None = None) -> dict[str, Rate]`

- `repo` is the main checkout; `lanes=None` means every lane with a counted run plus every lane `ci.auto_merge` lists
  that the pack has; otherwise exactly the named lanes (a lane with no counted run gets zero counts). Keys are sorted.
- It reads `retro.finished_runs(repo, None)` (a run whose log cannot be read counts for nothing), keeps a run whose
  `pipeline` is a wanted lane and that §A turns into a `RunPr`, and reads git **once** for all wanted lanes through the
  hardened git helper (`guards.HARDENED` options), never fetching, never writing: the first-parent log of
  `refs/remotes/origin/<project.fork_from>` (§A, back to the oldest wanted run's PR open time, at most `LOG_MAX`), the
  revert scan (§B, every commit reachable from that ref committed after the oldest merge inside the horizon, also at
  most `LOG_MAX`; one read for all wanted lanes, from the oldest such merge of any of them), a run's `own` commits as
  `git rev-list --first-parent --no-merges --max-count=PATCH_COMMITS_MAX <base_sha>..<last pushed sha>` (the sync
  merges are first-parent merges, so the base's commits are left out), and `git patch-id --stable` only for rule 3's
  candidates.
- It never raises. A missing ref or a failed log or scan read gives every wanted lane `unknown=UNREADABLE`; a log or
  scan that stopped at `LOG_MAX` gives a lane `unknown=CUT` only when `reverts.needs_more` holds for its runs judged
  inside the reach (fewer than `HORIZON` settled); a lane with `HORIZON` settled runs in reach keeps its verdict, and the
  runs older than the reach are dropped (§C); a failed `rev-list` or `patch-id`
  for one run only leaves that run without rule 3.
- `bar` is `ci.max_revert_rate` (C1's default when missing or `null`); `listed` is `auto_merge.listed(cfg, lane)`.

**C3 — `agentflow/auto_merge.py`.**

- `SKIP_REASONS` gains `"excluded_path"` and `"revert_rate"` (appended after `"closed"`; the tuple's existing order
  does not change). `WAIT_REASONS` does not change.
- `exclusions(cfg: Config) -> list[str]`: `ci_evidence.effective_ci_paths(cfg.verify.ci_paths, cfg.hosts.forge)`
  followed by `ci.auto_merge_exclude`, each pattern once, in order (the project structure's `exclusions(cfg, host)`
  reads the host from `cfg.hosts.forge`).
- `eligibility(cfg, events, lane, security, vuln_paths, *, excluded: Sequence[str], rate: Rate | None) -> str | None`:
  the two new parameters are keyword-only and have no default, so no caller can skip a door by omission. The return
  is unchanged (None: not listed; `""`: eligible; else the first failing reason of §D's chain). `excluded` is non-empty
  means `excluded_path`; `rate is None` or `rate.verdict != ELIGIBLE` means `revert_rate` (a listed lane with no rate
  fails closed).
- `skip_detail(reason: str, excluded: Sequence[str], rate: Rate | None) -> str`: `", ".join(excluded)` for
  `excluded_path`, `reverts.detail(rate)` for `revert_rate` (`<lane>: revert rate unknown (git log unreadable)` when
  `rate` is None), `""` for every other reason. `_merge_skip` cuts it to `EVENT_EXTRA_MAX` as today.

**C4 — `agentflow/ci_lane.py`** (`CILane`, private to the mixin). `_auto_merge` computes, after `_evidenced()` and
before `eligibility`:

- `excluded = self._excluded_changed(sha)`: `[]` when the lane is not listed; else the paths
  `guards.changed_paths(self.worktree, "<merge-base>^{tree}", "<sha>^{tree}")` lists, where `<merge-base>` is
  `git merge-base refs/remotes/origin/<fork_from> <sha>`, that `ci_evidence.ci_paths_changed(paths,
  auto_merge.exclusions(self.cfg))` keeps. A `GitError` or `subprocess.CalledProcessError` from either read gives
  `["(unreadable)"]`, returned as is (it matches no glob, so it is never passed through the matcher).
- `rate = self._lane_rate(lane)`: None when the lane is not listed; else
  `reverts_run.rates(Path(self.run.repo), self.cfg, datetime.now(UTC), [lane])[lane]`.
- A reason from `eligibility` goes to `self._merge_skip(key, reason, auto_merge.skip_detail(reason, excluded, rate))`.
  The event stays `auto_merge_skipped` with `key`, `reason`, `detail`.

**C5 — `agentflow/scorecard.py`.**

- `scorecard_view(repo, lane, date_from, date_to, now, *, full_suite=(), cfg=None, revert_rate: Mapping[str, Rate] |
  None = None) -> dict`: with `revert_rate` given, the view gains `"revert_rate": {lane: reverts.as_json(rate)}`
  (lanes sorted; only `lane` when `lane` is set), in both the baseline and the no-baseline answer; with None the view
  is exactly today's (`approval_ramp`'s call passes none). The caller computes the rates; `scorecard_view` runs no git.
- `scorecard_table(view) -> str`: a view with no `revert_rate` key prints byte for byte what it prints today. With one,
  the section follows the lanes' rows and the ramp (after `NO_BASELINE` when there is no baseline):

  ```
  Revert rate (newest 100 settled merged PRs, reverts within 30 days; a listed lane needs 20 settled at most 5.0%)
    lane  listed  merged  settled  reverted  pending  rate  auto-merged            verdict
    bug   yes     25      21       1         4        4.8%  0 of 5 settled (0.0%)  eligible
  ```

  Columns are left-aligned to the widest cell; `rate` is `f"{x:.1%}"` or `-`; `auto-merged` is
  `<reverted> of <settled> settled (<pct or ->)`; `verdict` is the verdict, or `unknown (unreadable)`/`unknown (cut)`.
  The header's numbers come from the first row's `horizon`, `window_days`, `minimum` and `bar`. An empty mapping prints the
  header and `  (no merged PRs)`.

**C6 — `agentflow scorecard`** (`flow.py`). Without `--freeze`, it passes
`revert_rate=reverts_run.rates(repo, cfg, now, [args.lane] if args.lane else None)`. `--from`/`--to` do not narrow
it; `--lane` does. `--json` prints the view with the `revert_rate` object of C1's shape. `--freeze` is unchanged and
reads no git.

**C7 — `GET /api/scorecard`** (`dashboard._scorecard`). The same query (`lane`, `from`, `to`) and the same errors
(`404` unknown lane, `400` bad date range, through `_error`). It passes `revert_rate=reverts_run.rates(self._ctx.repo,
self._ctx.cfg, now, [lane] if lane else None)`, so the answer always has the `revert_rate` object, and a git failure is
a lane with `verdict: "unknown"`, never a `500`. It does not pass `cfg` (no `ramp` key, as today). The route is only
reachable with the dashboard's token, and the object carries only C1's fields.

**C8 — The Metrics tab** (`dashboard_ui/metrics.js`). `renderScorecard(view)` appends, after the lanes' tables (and
after the no-baseline note), `renderRevertRate(view.revert_rate)` when the key is present: an `h3` "Revert rate", a
muted line with the horizon, the window, the minimum and the bar, and a `table(...)` with the CLI's columns (`Lane`, `Listed`,
`Merged`, `Settled`, `Reverted`, `Pending`, `Rate`, `Auto-merged`, `Verdict`), every cell through `el()`'s `text`;
the verdict cell is `st-ok` for `eligible`, `st-bad` for `over_bar`, `muted` otherwise. An empty object shows
`No merged PRs yet.`

**C9 — `validate`** (`config.py`, the `auto_merge` check). The key errors are those of §F. For a `ci.auto_merge`
that is a valid list, after the existing unknown-lane warning, each a `warning` at path `ci.auto_merge`:

- `feature` listed: `feature changes behaviour no person has seen yet: list it only once its revert rate is
  eligible; its runs merge only when every door passes`.
- each listed lane of the pack, from one `reverts_run.rates(self.repo, self.cfg, now, listed_lanes)` call, whose
  verdict is not `eligible`: `<reverts.detail(rate)>: its runs only mark their PRs ready`.

No warning reads a model, the host or the network; `rates` never raises, so `validate` never fails on git.

### Contracts this module needs

| From | Contract | Used by |
|---|---|---|
| `verify-proof` | the `proven` obligation counted in `conformance_checked` (`passed`), with no change to its event | the `conformance` reason, before both new doors |
| `retro` | `finished_runs(repo, since) -> list[Run]` | C2 |
| `ci_evidence` | `effective_ci_paths(pack_paths, host)`, `ci_paths_changed(paths, patterns)` | C3, C4 |
| `guards` | `changed_paths(worktree, tree_a, tree_b)`, `path_matches(path, pattern)`, `HARDENED` | C2, C4 |
| `events` | `pr_opened` (`url`, `ts`), `pr_merged`, and the pushed-sha events of `ci_lane._pushed_sha`, read as they are | C2 |

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_reverts.py agentflow/tests/test_auto_merge.py agentflow/tests/test_scorecard.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py agentflow/tests/test_azure_merge_run.py agentflow/tests/test_explain_golden.py agentflow/tests/test_feature_map.py agentflow/tests/test_dashboard_js.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q   # the portability gate
uvx ruff@0.17.4 check .                       # must print "All checks passed!"
bin/agentflow validate                        # "0 warnings" on this pack (it lists no ci.auto_merge lane)
bin/agentflow scorecard                       # the "Revert rate" section
bin/agentflow config show --effective ci      # max_revert_rate and auto_merge_exclude with their layers
```

The full suite runs in the `engine_tests` gate and in CI.

## Project structure

```
agentflow/reverts.py              new, pure: PR number and revert-line parsing, the landing rules, outcomes, rate()
agentflow/reverts_run.py          new, the actor: finished runs of a lane, the git reads (log, patch-id), lane_rate()
agentflow/auto_merge.py           SKIP_REASONS, eligibility's two new inputs and reasons, exclusions(cfg), skip_detail()
agentflow/ci_lane.py              _auto_merge computes the changed paths and the lane's rate before eligibility
agentflow/config.py               the two keys, their validate errors, the feature and revert-rate warnings
agentflow/config_edit.py          _PROTECTED_KEYS gains both keys
agentflow/defaults/config.yaml    ci.max_revert_rate: 0.05, ci.auto_merge_exclude: []
agentflow/scorecard.py            scorecard_view's revert_rate object, scorecard_table's section
agentflow/dashboard_ui/metrics.js the Revert rate table
agentflow/tests/test_reverts.py   new; cases in test_auto_merge.py, test_scorecard.py, test_config_edit.py, test_dashboard_js.py
docs/feature-map.md               the auto-merge entry's See it work and Code lines (its id `auto-merge` is unchanged)
docs/agentflow-playbook.md        §8 "Auto-merge": the two reasons and the rate; §14: a line per key
ARCHITECTURES.md, CLAUDE.md       the new modules in the module map and the architecture notes
CHANGELOG.md, pyproject.toml, agentflow/pack.py   the changelog line (`Changed`: listed lanes need the sample) and the version bump
```

`.agentflow/config.yaml` is not edited: this pack lists no `ci.auto_merge` lane.

## Code style

Pure rule modules like `pr_sync.py` and `worktree_cleanup.py`: functions of plain data, frozen dataclasses, fixed
reason strings as module constants, no I/O and no clock (the caller passes `now`).

```python
REVERT_LINE = re.compile(r"This reverts commit ([0-9a-f]{40})")


@dataclass(frozen=True)
class Landed:
    run: str
    merge_ts: float
    shas: frozenset[str]
    auto: bool  # the run's log has `pr_merged`


def outcome(landed: Landed, reverts: Mapping[str, float], now: float) -> str:
    """REVERTED, CLEAN or PENDING: `reverts` maps a reverted sha to its revert's committer time."""
    window = WINDOW_DAYS * 86400
    if any(0 <= reverts[s] - landed.merge_ts <= window for s in landed.shas if s in reverts):
        return REVERTED
    return CLEAN if now - landed.merge_ts >= window else PENDING
```

## Testing strategy

- `test_reverts.py` (pure): the PR number from GitHub and Azure URLs and a malformed one; each landing rule (a merge
  commit by parent, each of the four subject forms, a subject naming another number, a rebase by patch id, a rule-2
  match winning over patch ids); revert lines in a subject, a body, a squashed body, an uppercase or short sha (not
  read); each outcome at the window's edges (29 and 31 days, a revert before the merge); `rate` with no settled run,
  19 and 20 settled, exactly at the bar, over it, and the `auto_merged` figure; `unknown` when the log is cut.
- `reverts_run` on throwaway git repos built in the test (as other tests do): a squash merge reverted within the
  window, a merge commit whose merge commit is reverted, a rebase, an unmerged run, a revert merged through a revert
  PR's merge commit.
- `test_auto_merge.py`: `eligibility` with each new reason and the chain order; a lane run on the `python` fixture
  pack with the fake `gh` where a change to `.github/workflows/ci.yml` skips with `excluded_path`, a pack glob does the
  same, and a lane under the sample skips with `revert_rate`, each finishing `done` with the PR ready. Existing merge
  tests seed 20 clean settled runs (or patch the rate) so they still merge.
- `test_azure_merge_run.py`: the Azure floor paths skip with `excluded_path`.
- `test_scorecard.py`: the section and the `revert_rate` JSON with and without a baseline; `test_dashboard_js.py`:
  the table renders as text.
- `test_config_edit.py`: both keys refused by the Settings page as protected; `validate` cases for both keys' errors,
  the `feature` warning and the revert-rate warning.
- `test_explain_golden.py` passes byte for byte. No test calls a model, `gh` or the network.

## Boundaries

- **Always:** read git only (no host call, no fetch of its own) for the rate; treat commit messages as untrusted and
  read only shas and PR numbers from them; keep both doors skips, never stops; keep `eligibility` and `reverts.py`
  pure; run `uvx ruff@0.17.4 check .` and the portability gate before calling the work done; bump the version as
  CLAUDE.md says.
- **Ask first:** reading revert PRs through `gh` or Azure; making either key editable on the Settings page; letting a
  pack remove a floor path; turning a `validate` warning into an error; adding the rate to `signals.py` as a lesson
  target.
- **Never:** let the runner revert, close or edit a merged PR; merge a PR whose changed paths could not be listed;
  change the explain golden files; add a dependency.

## Success criteria

1. A finished run whose PR was squash-merged (`title (#N)`) and reverted by a commit carrying
   `This reverts commit <the squash sha>` 3 days later is `reverted`; reverted 31 days later it is `clean`.
2. A PR merged with a merge commit and reverted by `git revert -m 1 <merge sha>`, and a PR rebase-merged whose landed
   commit is reverted, are both `reverted`; a run whose PR never landed is not counted.
3. A PR merged 10 days ago with no revert is `pending` and not in `settled` or the rate.
4. A listed lane with 19 settled merged PRs skips the merge with `auto_merge_skipped` reason `revert_rate`; with 20
   settled and 1 reverted (5%) it merges; with 20 settled and 2 reverted (10%) it skips; the step finishes `done` with
   the PR ready in each skip.
5. A listed run whose PR changes `.github/workflows/ci.yml` skips with `excluded_path` and the path in the detail,
   whatever the pack sets; on Azure Repos `azure-pipelines.yml` does the same; a path in `verify.ci_paths` does the
   same.
6. With `ci.auto_merge_exclude: ["deploy/**"]`, a run changing `deploy/prod.yaml` skips with `excluded_path`; one
   changing only `src/app.py` is not held by that door.
7. `agentflow scorecard` prints a Revert rate line per lane with merged, settled, reverted, pending, the rate, the
   auto-merged figure and the verdict, with or without a baseline; `--json` has the `revert_rate` object; the Metrics
   tab shows the table.
8. `validate` errors on `ci.max_revert_rate: 2`, `"0.05"` and `true`, and on `ci.auto_merge_exclude: "deploy/**"` or
   `[""]`; it warns when `ci.auto_merge` lists `feature`, and when a listed lane is `too_few`, `over_bar` or
   `unknown`; it prints `0 warnings` on this pack.
9. The Settings page refuses both keys as protected, playbook §14 has a line for each, and `test_invariants.py`
   passes.
10. `agentflow explain` output for the `python` fixture pack is byte-identical, `ruff` passes, and the portability
    gate passes.
11. A lane with 120 settled merged PRs counts only the newest 100: with its 20 oldest all reverted and the newest 100
    clean, its rate is 0 and its verdict `eligible`; with its newest 10 reverted, its rate is 10% and the verdict
    `over_bar`. With the log cut at `LOG_MAX` and 100 settled runs in reach the verdict is read normally; with the cut
    and 60 settled in reach it is `unknown` (cause `cut`).

## Out of scope (deferred)

- **Revert PRs read from the host** (q1 B): `gh`'s `Reverts owner/repo#N` and Azure's revert PRs.
- **Fix-forwards and partial hand reverts**: a later fix of the same code is not a revert in V1.
- **"Reapply" commits**: a revert of a revert does not take the PR's revert back.
- **A configurable horizon or a time-based one**: the rate's horizon is the fixed engine constant `HORIZON` (100
  settled PRs); a `ci` key for it, or "the last N days", is not built.
- **A per-lane bar or sample** (q5 B), and per-lane exclusions (q6 B).
- **Dependency manifests and lockfiles in the floor** (q7 C).
- **The rate as a `signals.py` signal** that a lesson can target, and a cache of the git reads.
- **Cross-model review** (`cross-model-review`, V2 of the slop-prevention map).

## Open Questions

None.

**Resolved (2026-12-12, grill, q1 differs from the spec's first draft)**

- **Q1 — How far back the rate looks.** B: the newest 100 settled merged PRs of the lane (the fixed engine constant
  `HORIZON`), not every PR since the lane's first run. An all-time rate would start the git log at the lane's first run,
  and once that run is more than `LOG_MAX` (5000) first-parent commits back the verdict would be `unknown` for good; it
  would also let a lane that got worse hide behind its old record. A new lane still reaches the 20-PR minimum as fast
  (§C "The horizon", C1 `HORIZON`/`horizon`/`needs_more`, C2's `CUT` rule, C5/C8 headers, Out of scope).
- **Q2 — How a rebase merge is found.** A: by `git patch-id --stable` of the run's own commits, bounded by
  `PATCH_COMMITS_MAX`, after rules 1 and 2 (§A rule 3; the runner's own `rebase` method is `MERGE_METHODS`, so its own
  merges are counted).
- **Q3 — When a revert inside the window counts.** A: at once, before the window closes (§B). It can only delay a
  lane's auto-merge, never grant it early.
- **Q4 — Where the two new doors sit.** A: `findings_filed`, `conformance`, `security_path`, `excluded_path`,
  `vuln_code_change`, `human_override`, `revert_rate` (§D). Only the recorded reason depends on the order; no order
  merges a PR another order would not.

**Resolved (2026-12-12, API review)**

- Checked every interface §A to §F names against the code it extends (`auto_merge.eligibility`/`SKIP_REASONS`/
  `listed`, `ci_lane._auto_merge`/`_merge_skip`/`_vuln_changed`/`_pushed_sha`, `ci_evidence.effective_ci_paths`/
  `ci_paths_changed`, `guards.changed_paths`/`path_matches`, `retro.finished_runs`, `scorecard.scorecard_view`/
  `scorecard_table`, `flow.py`'s `scorecard`, `dashboard._scorecard`, `metrics.js`' `renderScorecard`, `config.py`'s
  `CI_*` tuples and its `auto_merge` and `precedent_mode` checks). This module adds no route; `GET /api/scorecard`
  gains one additive key. No other spec names a contract it needs from `merge-doors`, `verify-proof` provides only the
  `proven` obligation through `conformance_checked`, and no decision record exists for this area. The new
  "Contracts" section (C1 to C9) states each one; what was made exact, with no new decision for a human:
  - `reverts.rate`'s signature, the `Commit`, `RunPr`, `Landed`, `Counted`, `Counts` and `Rate` records, the verdict
    and cause constants, `detail`'s exact texts and `as_json`'s one wire shape (aggregates only: no sha, run id, URL,
    PR number or commit text), and `reverts_run.rates` as the one actor (git read once, never raises, never fetches).
  - `eligibility`'s two inputs are keyword-only with no default, and a listed lane with no rate fails closed;
    `eligibility` keeps its return type and `auto_merge.skip_detail` gives the detail; `exclusions(cfg)` reads the host
    from `cfg.hosts.forge`; `(unreadable)` is returned as is, never matched.
  - `scorecard_view` takes the rates from its caller (it runs no git, and `approval_ramp`'s call is unchanged), keeps
    today's output byte for byte without them, and adds the section in the no-baseline answer too; `--lane` and
    `?lane=` narrow it, `--from`/`--to` do not; `/api/scorecard` keeps its errors and never answers `500` on git.
  - The two keys are in `CI_OPTIONAL` with a fail-safe reading of `null`, one error each with fixed text; the revert
    scan is bounded by `LOG_MAX` like the first-parent log (a cut is `unknown`, which fails closed).
  - The `feature` warning's text no longer cites this repository's proposal, since an engine message names no
    project document (C9).
