# Merge doors Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Gate `ci.auto_merge` behind two new doors: a per-lane revert rate read from git (`revert_rate`) and a path door (`excluded_path`) built from the CI paths floor plus a new `ci.auto_merge_exclude`. Show the rate in `agentflow scorecard`, `GET /api/scorecard` and the Metrics tab, and warn about it in `validate`.

**Architecture:** A pure rule module `reverts.py` (landing rules, revert lines, outcomes, horizon, verdict, wire shape) is paired with an actor `reverts_run.py`, which reads the finished runs and git once, read-only and hardened, and never raises. `auto_merge.eligibility` stays pure and gains two keyword-only inputs that `ci_lane._auto_merge` computes. `scorecard_view` takes the rates from its caller (the CLI and the dashboard), so it never runs git itself.

**Tech Stack:** Python 3.12 stdlib plus `pyyaml` (engine), git CLI, vanilla JS (dashboard), pytest, node for the JS tests.

**Spec:** `docs/specs/agentflow-merge-doors.md` (approved; Contracts C1–C9 are exact names, and this plan adds only private helpers).

## Global Constraints

- Engine imports stay stdlib + `yaml`. No new dependency (`test_invariants.py`).
- No project-specific string in any engine file (`test_portability.py` DENYLIST). The `feature` warning names no document.
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical (`test_explain_golden.py`).
- `reverts.py` and `auto_merge.py` are pure: no file, no clock, no process. The caller passes `now`.
- Git reads for the rate use `guards.HARDENED`. They never fetch, never write and never call a host (`gh`, Azure).
- Commit messages are untrusted. Only 40-hex lowercase shas (after `This reverts commit `) and PR numbers are read from them. No message text reaches an event, a view, a JSON answer or a prompt.
- Both doors are skips (`auto_merge_skipped`, step `done`, PR ready). Neither is ever a stop.
- Constants (in `reverts.py`): `WINDOW_DAYS = 30`, `MIN_SETTLED = 20`, `HORIZON = 100`, `LOG_MAX = 5000`, `PATCH_COMMITS_MAX = 50`, `DEFAULT_MAX_REVERT_RATE = 0.05`.
- Chain order: `findings_filed`, `conformance`, `security_path`, `excluded_path`, `vuln_code_change`, `human_override`, `revert_rate`.
- Every new config key ships with its `_PROTECTED_KEYS` entry, `validate` check, `test_config_edit.py` case and playbook §14 line, all in the same task.
- `uvx ruff@0.17.4 check .` prints `All checks passed!` after every task. Add no new `# noqa`, `# type: ignore` or `# pragma: no cover`.
- Test command prefix (written `PYTEST` below): `uv run --no-project --with pyyaml --with pytest pytest --import-mode=prepend -q`.

## Review Focus

1. **A subject that names a longer or shorter PR number** (`Fix (#1234)` while the run's PR is `123`, or `Merged PR 12:` against PR `123`): it must not land the run. `subject_number` reads the whole number, and rule 2 compares integers. Pinned in Task 1 (`test_subject_number_reads_the_whole_number`).
2. **Two runs whose own commits have the same patch id** (two runs made the same one-line change and both were rebase-merged): one base commit must not land both runs. Rule 3 gives an unclaimed commit to the matching run whose PR opened most recently before the commit's committer time, with the run id breaking a tie. Pinned in Task 1 (`test_rebase_commit_lands_one_run_only`).
3. **Hostile commit text** (a subject or body full of shas, markup or a fake `Merge pull request #N from`): it must not show up anywhere. `as_json` and `detail` hold only the lane, integers, the bar and fixed words. Pinned in Task 1 (`test_as_json_holds_no_commit_text`) and Task 6 (`test_scorecard_json_carries_only_the_c1_fields`).
4. **A changed-path read that fails** (merge-base missing in a shallow clone, a broken sha): the door fails closed with `["(unreadable)"]` and never merges. Pinned in Task 4 (`test_excluded_changed_is_unreadable_when_git_fails`).
5. **`ci.max_revert_rate: 0`, and a rate exactly at the bar**: with a bar of `0`, a lane with 0 reverts out of 20 is `eligible`. With a bar of `0.05`, 1 of 20 is `eligible` (`<=`). Pinned in Task 1 (`test_rate_verdicts`).

---

## File Structure

There is no `merge_doors` package. The engine is flat modules, and this work follows the engine's pure-rule plus actor pairs (`pr_sync.py`/`pr_sync_run.py`, `worktree_cleanup.py`/`worktree_cleanup_run.py`).

| File | Responsibility | Interface (exact in spec C1–C9) | Imported by |
|---|---|---|---|
| `agentflow/reverts.py` (new, pure) | PR number and revert-line parsing, the landing rules (§A), outcomes (§B), horizon, verdict, `detail`, `as_json` | C1 records, constants and functions | `reverts_run`, `auto_merge` (TYPE_CHECKING + `detail`), `scorecard` |
| `agentflow/reverts_run.py` (new, actor) | finished runs into `RunPr`, the hardened git reads (ref check, first-parent log, revert scan, own commits, patch ids), one `Rate` per wanted lane; never raises | `rates(repo, cfg, now, lanes=None) -> dict[str, Rate]` | `ci_lane`, `flow` (scorecard), `dashboard`, `config` (inside the `auto_merge` check, imported in-function because `retro` imports `config`) |
| `agentflow/auto_merge.py` | two new skip reasons, `exclusions(cfg)`, eligibility's keyword-only doors, `skip_detail` | C3 | `ci_lane` |
| `agentflow/ci_lane.py` | `_excluded_changed(sha)`, `_lane_rate(lane)`, wiring into `_auto_merge` | C4 (private) | — |
| `agentflow/config.py` | two `ci` keys, their errors, the `feature` and revert-rate warnings | C9, §F | — |
| `agentflow/config_edit.py` | `_PROTECTED_KEYS` += both keys | §F | — |
| `agentflow/defaults/config.yaml` | `max_revert_rate: 0.05`, `auto_merge_exclude: []` under `ci:` | §F | — |
| `agentflow/scorecard.py` | `revert_rate` key in the view, "Revert rate" section in the table | C5 | `flow`, `dashboard` |
| `agentflow/flow.py`, `agentflow/dashboard.py` | pass `revert_rate=reverts_run.rates(...)` | C6, C7 | — |
| `agentflow/dashboard_ui/metrics.js` | `renderRevertRate(obj)`, called from `renderScorecard` | C8 | — |

Private helpers this plan adds (not contracts):
- `reverts_run._run_pr(run) -> RunPr | None`
- `reverts_run._git(repo, *args, input=None) -> str` (HARDENED, `check=True`)
- `reverts_run._patch_ids(repo, shas) -> dict[str, str]`
- `ci_lane.CILane._excluded_changed(sha)` and `ci_lane.CILane._lane_rate(lane)`
- a test fixture `eligible_rates` in `agentflow/tests/conftest.py`

---

### Task 1: `reverts.py`, the pure rules

**Depends on:** none

**Files:**
- Create: `agentflow/reverts.py`
- Test: `agentflow/tests/test_reverts.py` (new)

**Interfaces:**
- Consumes: nothing.
- Produces (all exact per spec C1): constants `WINDOW_DAYS`, `MIN_SETTLED`, `HORIZON`, `LOG_MAX`, `PATCH_COMMITS_MAX`, `DEFAULT_MAX_REVERT_RATE`, `REVERTED`, `CLEAN`, `PENDING`, `ELIGIBLE`, `TOO_FEW`, `OVER_BAR`, `UNKNOWN`, `UNREADABLE`, `CUT`, `REVERT_LINE`. Frozen dataclasses `Commit`, `RunPr`, `Landed`, `Counted`, `Counts`, `Rate`, with fields in the order C1 gives. Functions:
  - `pr_number(url) -> int | None`
  - `subject_number(subject) -> int | None`
  - `revert_shas(message) -> frozenset[str]`
  - `land(runs, log, patch_ids) -> dict[str, Landed]`
  - `outcome(landed, reverts, now: float) -> str`
  - `rate(lane, counted, bar, *, listed, unknown="", minimum=MIN_SETTLED) -> Rate`
  - `horizon(counted) -> tuple[Counted, ...]`
  - `needs_more(counted) -> bool`
  - `detail(rate) -> str`
  - `as_json(rate) -> dict`

- [x] **Step 1: Write the failing tests** in `agentflow/tests/test_reverts.py`. Build helpers `C(sha_char, parents=(), ts=0.0, subject="")` (a `Commit` with `sha = c*40`) and `R(run, number, opened=0.0, pushed=(), own=(), auto=False)`. Tests:
  - `test_pr_number`: `pr_number("https://github.com/o/r/pull/42") == 42`; `pr_number("https://dev.azure.com/o/p/_git/r/pullrequest/7") == 7`; `None` for `".../pull/abc"`, `".../pull/"`, `".../pull/1234567890"` (10 digits) and `""`.
  - `test_subject_number_forms`: `"Fix it (#42)"`, `"Fix it (!42)"`, `"Merge pull request #42 from o/b"` and `"Merged PR 42: Fix"` each give `42`. `"Fix (#42) later"` and `"Merge pull request #42"` (no ` from `) give `None`.
  - `test_subject_number_reads_the_whole_number`: `subject_number("x (#1234)") == 1234`. `land([R("r", 123, ...)], [C("a", subject="x (#1234)", ts=10)], {})` is `{}`.
  - `test_land_merge_commit_by_parent`: a log commit whose parents include a pushed sha lands the run. `shas` is the merge commit plus the run's pushed shas, and `merge_ts` is the commit's ts.
  - `test_land_by_subject_each_form`: each of the four forms lands the run. A subject that names another number does not.
  - `test_land_rebase_by_patch_id`: two log commits with patch ids equal to the run's two `own` commits, committed after `opened_ts`, give one `Landed` with both shas and `merge_ts` equal to the earlier ts. A matching commit committed before `opened_ts` does not land. A sha missing from `patch_ids` never matches.
  - `test_rule_two_wins_over_patch_ids`: a run matched by its subject takes no rule-3 commits. A commit rule 1 or 2 claimed for run A is never matched by rule 3 for run B.
  - `test_rebase_commit_lands_one_run_only`: runs `a` (opened 10) and `b` (opened 20) share a patch id, and the log commit is at ts 30. Only `b` lands.
  - `test_unmerged_run_has_no_key`.
  - `test_revert_shas`: reads the shas from a subject, a body and a squashed body holding two `This reverts commit` lines. It does not read an uppercase sha or a 12-hex sha.
  - `test_outcome_window_edges`: with merge at `t`, a revert at `t + 29d` is `REVERTED`, and a revert at `t + 31d` is `CLEAN` when `now >= t + 30d`. A revert at `t - 1` (before the merge) does not count. With no revert, `now = t + 10d` is `PENDING` and `now = t + 30d` is `CLEAN`.
  - `test_rate_verdicts`, with a bar of `0.05` unless stated:
    - 0 settled gives `TOO_FEW` with `all.rate is None`.
    - 19 clean gives `TOO_FEW`.
    - 20 clean gives `ELIGIBLE`.
    - 19 clean and 1 reverted gives `ELIGIBLE` at rate `0.05` (equal to the bar).
    - 18 clean and 2 reverted gives `OVER_BAR` at rate `0.1`.
    - bar `0.0` with 20 clean gives `ELIGIBLE`.
    - `unknown=CUT` gives `UNKNOWN` with the counts still filled.
    - `pending` runs count in `merged` but not in `settled`.
  - `test_rate_auto_merged_figure`: of 20 clean runs with 5 `auto=True`, 1 of them reverted, `auto_merged` is `Counts(merged=5, settled=5, reverted=1, pending=0, rate=0.2)`.
  - `test_horizon` (success criterion 11):
    - 120 settled runs: the 20 oldest reverted and the 100 newest clean. `rate(...)` gives `all.settled == 100`, `all.rate == 0.0` and `ELIGIBLE`.
    - The same 120 runs with the newest 10 reverted instead give `all.rate == 0.1` and `OVER_BAR`.
    - `PENDING` runs newer than the 100th settled run are kept, and older ones are dropped.
    - A tie on `ts` is broken by `run`.
  - `test_needs_more`: `True` with 60 settled runs, `False` with 100.
  - `test_detail_texts`:
    - 2 of 18 gives exactly `"bug: 2 of 18 settled merged PRs reverted (11.1%); needs 20 settled at most 5.0%"`.
    - 0 settled gives `"bug: 0 of 0 settled merged PRs reverted (no rate); needs 20 settled at most 5.0%"`.
    - Unknown gives `"bug: revert rate unknown (git log unreadable)"` and `"bug: revert rate unknown (git log cut at 5000 commits)"`.
    - `ELIGIBLE` gives `""`.
  - `test_as_json_shape`: for a known rate the keys are exactly `{"lane","listed","merged","settled","reverted","pending","rate","auto_merged","verdict","unknown","bar","minimum","horizon","window_days"}`, `auto_merged` has the five count keys, `rate` is `None` with 0 settled, and `window_days == 30`.
  - `test_as_json_holds_no_commit_text`: build runs and a log with hostile subjects (`"<script>"`, `"Merge pull request #1 from evil"`). `json.dumps(as_json(rate(...)))` contains no `<`, no 40-hex string and no run id.

- [x] **Step 2: Run the tests and see them fail**

Run: `PYTEST agentflow/tests/test_reverts.py`
Expected: collection error, `ModuleNotFoundError: agentflow.reverts`.

- [x] **Step 3: Implement `agentflow/reverts.py`**

Follow the spec's §Code style (module docstring, `REVERT_LINE`, and `outcome` exactly as given).
- `subject_number` uses four anchored regexes with `(\d{1,9})`: `r" \(#(\d{1,9})\)$"`, `r" \(!(\d{1,9})\)$"`, `r"^Merge pull request #(\d{1,9}) from "` and `r"^Merged PR (\d{1,9}):"`.
- `land` order:
  1. For each run, rule 1 then rule 2, scanning `log`. Record the claimed commits.
  2. For each run still unmatched, rule 3 over the unclaimed commits whose `ts >= opened_ts` and whose `patch_ids` value is in the run's own patch-id set. A commit that matches several runs goes to the run with the greatest `opened_ts <= commit.ts`, then the greatest run id.
  3. A rule-1 landing adds `run.pushed` to `shas`.
  4. `merge_ts` is the minimum `ts` of the matched log commits.
- `rate` calls `horizon` first, then computes `all` over the result and `auto_merged` over its `auto` runs.

- [x] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_reverts.py`, then `uvx ruff@0.17.4 check agentflow/reverts.py agentflow/tests/test_reverts.py`
Expected: all pass; `All checks passed!`

- [x] **Step 5: Commit** (the runner commits): `Add the pure revert-rate rules`

---

### Task 2: `reverts_run.rates`, the actor

**Depends on:** Task 1

**Files:**
- Create: `agentflow/reverts_run.py`
- Test: `agentflow/tests/test_reverts_run.py` (new)

**Interfaces:**
- Consumes: Task 1's records and functions; `retro.finished_runs(repo, None) -> list[Run]` (each has `id`, `state` with `pipeline` and `base_sha`, and `events.read()`); `events.parse_iso`; `guards.HARDENED`; `auto_merge.listed(cfg, lane)`; `lessons.RUN_ERRORS` (an unreadable log).
- Produces: `rates(repo: Path, cfg: Config, now: datetime, lanes: Collection[str] | None = None) -> dict[str, Rate]` (keys sorted). Later tasks call it as `reverts_run.rates(...)` through the module, so tests can patch `agentflow.reverts_run.rates`.

- [x] **Step 1: Write the failing tests** in `agentflow/tests/test_reverts_run.py`.

  Setup:
  - The `tmp_git` fixture plus a bare `origin`. Build the base history with `run_git`, using `GIT_COMMITTER_DATE` set per commit (through `env=` on `subprocess.run`, or `git commit --date` plus `GIT_COMMITTER_DATE`) so the committer times are exact.
  - Push to `origin` and fetch, so that `refs/remotes/origin/main` exists.
  - Fake finished runs as `SimpleNamespace(id=, state={"pipeline":, "base_sha":}, events=SimpleNamespace(read=lambda: evs))` with `pr_opened` (`url`, `ts` ISO, `sha`), `pr_updated`, and optionally `pr_merged`. Patch `reverts_run.retro.finished_runs` with them.
  - `cfg`: a `SimpleNamespace(ci={"auto_merge": ["bug"], "max_revert_rate": None}, project=SimpleNamespace(fork_from="main"), lanes=["bug","feature"])`.

  Tests:
  - `test_squash_reverted_within_window_counts_reverted`: the squash commit `"Fix (#5)"` is reverted 3 days later by a commit whose body has `This reverts commit <squash sha>`. With `now` 40 days on, `rates(...)["bug"].all.reverted == 1`. Revert 31 days later instead and `clean == 1` (success criterion 1).
  - `test_merge_commit_reverted_with_m1`: a `--no-ff` merge of the run's pushed branch, then `git revert -m 1 <merge>` merged through a revert PR's merge commit (not first-parent), gives `reverted` (criterion 2, and §B "not only first-parent").
  - `test_rebase_landed_commit_reverted`: the run's commits are cherry-picked onto main (as a rebase merge does), and one of them is reverted. The result is `reverted`.
  - `test_unmerged_run_not_counted`: `merged == 0`.
  - `test_pending_not_settled`: a merge 10 days before `now` with no revert gives `pending == 1` and `settled == 0` (criterion 3).
  - `test_missing_ref_is_unreadable`: no `origin/main` gives `verdict == "unknown"` and `unknown == "unreadable"` for `bug`, and no exception.
  - `test_no_runs_reads_no_log`: no finished runs and the ref present give `bug` with zero counts and `too_few`.
  - `test_lanes_none_takes_counted_and_listed`: `lanes=None` returns the listed `bug` (no runs) plus `feature` (one counted run). An explicit `["feature"]` returns only `feature`.
  - `test_cut_log_with_few_settled_is_unknown`: patch `reverts.LOG_MAX` to `3` through `monkeypatch.setattr(reverts_run.reverts, "LOG_MAX", 3)` (the actor must read `reverts.LOG_MAX` at call time) with more first-parent commits than that. With fewer than `HORIZON` settled runs in reach, the result is `unknown == "cut"`. With `HORIZON` patched to `1` and one settled run in reach, the verdict is read normally (criterion 11's cut cases).
  - `test_failed_patch_id_leaves_run_without_rule_3`: patch `_patch_ids` to raise `subprocess.CalledProcessError`. A rebase-only run is not counted, and nothing raises.
  - `test_bar_defaults_when_null`: `max_revert_rate: None` gives `rate.bar == 0.05`. A value of `0.2` gives `0.2`.
  - `test_git_calls_are_hardened_and_never_fetch`: wrap `subprocess.run` to record the argv. Every git argv starts with `["git", *guards.HARDENED]`, and none contains `fetch`, `push` or `pull`.

- [x] **Step 2: Run the tests and see them fail**

Run: `PYTEST agentflow/tests/test_reverts_run.py`
Expected: `ModuleNotFoundError: agentflow.reverts_run`.

- [x] **Step 3: Implement `agentflow/reverts_run.py`**

  The flow, wrapped so that any `OSError`, `subprocess.CalledProcessError` or `ValueError` gives `UNREADABLE` for every wanted lane:
  1. **Runs.** `finished_runs`, keeping runs of a wanted lane (or any lane when `lanes is None`). Turn each into a `RunPr` with `_run_pr`: no `pr_opened`, or `pr_number(...)` is None, gives no `RunPr`. `opened_ts` comes from the first `pr_opened`'s `parse_iso(ts).timestamp()`. `pushed` holds the `sha` of the six event types `ci_lane._pushed_sha` reads. `auto` is whether any `pr_merged` exists. An unreadable log (`lessons.RUN_ERRORS`) is skipped.
  2. **Ref check.** `ref = f"refs/remotes/origin/{cfg.project.fork_from}"`, then `_git(repo, "rev-parse", "--verify", "--quiet", ref + "^{commit}")`. A failure gives `UNREADABLE` for all wanted lanes. With no `RunPr`, return zero-count rates and read nothing more.
  3. **First-parent log.** `_git(repo, "log", "--first-parent", f"--since=@{int(oldest_opened)}", f"--max-count={reverts.LOG_MAX + 1}", "--format=%H%x1f%P%x1f%ct%x1f%s%x1e", ref)`. Parse it into `Commit`s. More than `LOG_MAX` commits means `cut_log = True`, and the list is truncated.
  4. **Own commits.** For each run that rules 1 and 2 left unlanded (call `land(runs, log, {})` first), take its own commits: `rev-list --first-parent --no-merges --max-count=PATCH_COMMITS_MAX <base_sha>..<last pushed sha>`. A failure for one run leaves it without `own`.
  5. **Patch ids.** `_patch_ids(repo, shas)`: `git log --no-walk=unsorted --stdin -p --format=commit %H` with the shas on stdin, its stdout piped as input to `git patch-id --stable`, and each output line parsed `<patchid> <sha>`. It runs over those runs' own commits plus the first-parent log commits left unclaimed. A failure gives `{}` for that call. Then call `land(...)` again with the patch ids.
  6. **Provisional horizon.** Per lane, `Counted` with `outcome(landed, {}, now_ts)`, then `horizon(...)`. Its oldest `ts` over all wanted lanes is `scan_since`. A revert can only shorten a horizon, so this read is a superset.
  7. **Revert scan.** `_git(repo, "log", f"--since=@{int(scan_since)}", f"--max-count={LOG_MAX + 1}", "--format=%H%x1f%ct%x1f%B%x1e", ref)` (all parents). Build `reverts: dict[sha, earliest ts]` from `revert_shas(body)`. More than `LOG_MAX` commits means `cut_scan = True`.
  8. **Rates.** Per lane: the final `Counted` list, then `unknown = CUT if (cut_log or cut_scan) and needs_more(counted) else ""`, then `reverts.rate(lane, counted, bar, listed=auto_merge.listed(cfg, lane), unknown=unknown)`.

  `bar` is `cfg.ci.get("max_revert_rate")` when it is a number and not a bool, else `DEFAULT_MAX_REVERT_RATE`.

- [x] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_reverts_run.py agentflow/tests/test_reverts.py`, then `uvx ruff@0.17.4 check .`
Expected: all pass; `All checks passed!`

- [x] **Step 5: Commit**: `Read each lane's revert rate from git`

---

### Task 3: The two `ci` keys

**Depends on:** none

**Files:**
- Modify: `agentflow/defaults/config.yaml` (under `ci:`, after `keep_mergeable`, ~line 303)
- Modify: `agentflow/config.py:82-87` (`CI_KEYS`, `CI_OPTIONAL`, `CI_LISTS`), `:3774` (the number loop), `:3810` (`auto_merge()` check)
- Modify: `agentflow/config_edit.py:78` (`_PROTECTED_KEYS`)
- Modify: `docs/agentflow-playbook.md` §14 (after the `ci.merge_method` line, ~953)
- Test: `agentflow/tests/test_config_edit.py`, `agentflow/tests/test_config.py`

**Interfaces:**
- Produces: `cfg.ci["max_revert_rate"]` (number or None) and `cfg.ci["auto_merge_exclude"]` (list or None), read by Tasks 2 and 4.

- [x] **Step 1: Write the failing tests**
  - `test_config_edit.py::test_merge_door_keys_are_protected`: for each of `"ci.max_revert_rate"` and `"ci.auto_merge_exclude"`, the key is in `config_edit._PROTECTED_KEYS`, and `form(shipped, (["ci", key], value))` raises, following the pattern of `test_ci_auto_merge_is_protected`.
  - `test_config.py::test_merge_door_keys_default` (with `sparse_repo`): `ci["max_revert_rate"] == 0.05` and `ci["auto_merge_exclude"] == []`.
  - `test_config.py::test_merge_door_keys_validate`:
    - For each of `2`, `-0.1`, `"0.05"`, `True` and `float("nan")`, `issues_for(tmp_cfg, {"ci": {"max_revert_rate": v}})` gives exactly one error, at path `ci.max_revert_rate`, with message `"max_revert_rate must be a number from 0 to 1"`.
    - For each of `"deploy/**"`, `[""]` and `[3]`, `auto_merge_exclude` gives exactly one error, at `ci.auto_merge_exclude`, with message `"auto_merge_exclude must be a list of path globs (non-empty strings)"`.
    - `0`, `1`, `0.05` and `None`, and `[]`, `["deploy/**"]` and `None`, give no `ci.*` issue.
  - `test_config.py::test_ci_block_without_merge_door_keys`: a pack's own `ci:` block that lacks both keys validates with no `ci.*` error, following `test_ci_block_without_auto_merge_keys`.

- [x] **Step 2: Run the tests and see them fail**

Run: `PYTEST agentflow/tests/test_config_edit.py -k merge_door agentflow/tests/test_config.py -k merge_door`
Expected: FAIL (the keys are unknown, and there is no default).

- [x] **Step 3: Implement**
  - `defaults/config.yaml`:
    - `max_revert_rate: 0.05  # a listed lane merges only at or under this revert rate over its newest 100 settled merged PRs, after 20 (protected)`
    - `auto_merge_exclude: []  # path globs whose change a person must merge; the CI paths floor always applies (protected)`
  - `config.py`: append both keys to `CI_KEYS` and `CI_OPTIONAL`, and `auto_merge_exclude` to `CI_LISTS`. The number loop skips `max_revert_rate` (`if key in CI_TEXT or key in CI_LISTS or key == "max_revert_rate": continue`). `auto_merge()` gains the two §F errors (the finiteness test uses `_finite`, and `isinstance(v, bool)` is refused first).
  - `config_edit._PROTECTED_KEYS`: add `"ci.max_revert_rate", "ci.auto_merge_exclude"`.
  - Playbook §14: one line each, giving the default, the range or shape, that a missing or `null` value reads as `0.05` or `[]`, the `validate` error, and `Protected: a hand-edited key.` Point to §8 "Auto-merge".

- [x] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_config_edit.py agentflow/tests/test_config.py agentflow/tests/test_invariants.py` (whole files: a test that snapshots the `ci` defaults or the Settings form must still pass, so update its expected keys if it lists them), then `bin/agentflow config show --effective ci`, then `uvx ruff@0.17.4 check .`
Expected: pass. The `config show` output lists `max_revert_rate: 0.05` and `auto_merge_exclude: []` from the engine layer. `All checks passed!`

- [x] **Step 5: Commit**: `Add the ci.max_revert_rate and ci.auto_merge_exclude keys`

---

### Task 4: The two doors in `eligibility` and the `ci` step

**Depends on:** Task 1, Task 2, Task 3

**Files:**
- Modify: `agentflow/auto_merge.py` (`SKIP_REASONS`, `exclusions`, `eligibility`, `skip_detail`)
- Modify: `agentflow/ci_lane.py:625-636` (`_auto_merge`), plus the new `_excluded_changed` and `_lane_rate` next to `_vuln_changed` (~864)
- Modify: `agentflow/tests/conftest.py` (the `eligible_rates` fixture)
- Modify: `docs/agentflow-playbook.md` §8 "Auto-merge" (the reason table ~line 420, and one paragraph on the rate)
- Test: `agentflow/tests/test_auto_merge.py`, `agentflow/tests/test_azure_merge_run.py`. Add `pytestmark = pytest.mark.usefixtures("eligible_rates")` (merged with any existing `pytestmark`) to the existing merging tests in `test_azure_merge_run.py`, `test_finding_boards_run.py`, `test_claim_runs.py` and `test_ci_evidence_lane.py`, and to the merge-run section of `test_auto_merge.py`.

**Interfaces:**
- Consumes:
  - `reverts.Rate`, `reverts.ELIGIBLE` and `reverts.detail` (Task 1)
  - `reverts_run.rates` (Task 2)
  - `cfg.ci["auto_merge_exclude"]` (Task 3)
  - `ci_evidence.effective_ci_paths` and `ci_paths_changed`
  - `guards.changed_paths`
- Produces (exact per C3):
  - `auto_merge.exclusions(cfg) -> list[str]`
  - `auto_merge.eligibility(cfg, events, lane, security, vuln_paths, *, excluded: Sequence[str], rate: Rate | None) -> str | None`
  - `auto_merge.skip_detail(reason, excluded, rate) -> str`
  - `SKIP_REASONS` ends with `"closed", "excluded_path", "revert_rate"`
- Produces (test fixture): `eligible_rates` patches `agentflow.reverts_run.rates` with a function returning, for each requested lane, `reverts.rate(lane, [Counted(f"r{i}", CLEAN, False, float(i)) for i in range(20)], 0.05, listed=True)`.

- [x] **Step 1: Write the failing tests** in `test_auto_merge.py`. Pure tests use `_cfg(**ci)`, extended with `verify=SimpleNamespace(ci_paths=None)` and `hosts=SimpleNamespace(forge="github")`, plus `OK = reverts.rate("feature", <20 clean>, 0.05, listed=True)`.
  - **Pure:** pass `excluded=[], rate=OK` in every existing `eligibility` call.
  - `test_eligibility_doors_order`:
    - `eligibility(cfg, [CONFORMED], "feature", True, [], excluded=["x"], rate=OK) == "security_path"`
    - `eligibility(cfg, [CONFORMED], "vuln", False, ["src/a.py"], excluded=[".github/workflows/ci.yml"], rate=OK) == "excluded_path"`
    - a `constraint_approved` event together with `excluded=[]` and `rate=OK` gives `"human_override"` (it comes before `revert_rate`)
    - `rate=<TOO_FEW rate>` gives `"revert_rate"`
    - `rate=None` gives `"revert_rate"`
    - unlisted lane with `rate=None` gives `None`
  - `test_eligibility_doors_are_keyword_only_with_no_default`: `pytest.raises(TypeError)` for `eligibility(cfg, [], "feature", False, [])` and for a call passing the two doors positionally.
  - `test_skip_reasons`: replaces `test_skip_reasons_unchanged`. Keep its two asserts, and add `auto_merge.SKIP_REASONS[-3:] == ("closed", "excluded_path", "revert_rate")`.
  - `test_exclusions`: on `github`, `exclusions(cfg)` starts with `ci_evidence.effective_ci_paths(None, "github")` and then the pack's globs, each once (a pack glob equal to a floor glob is not repeated). On `azure_repos` it includes `ci_evidence.AZURE_CI_PATHS_FLOOR`. With `auto_merge_exclude: None` it is the floor alone.
  - `test_skip_detail`:
    - `skip_detail("excluded_path", ["a", "b"], None) == "a, b"`
    - `skip_detail("revert_rate", [], too_few) == reverts.detail(too_few)`
    - `skip_detail("revert_rate", [], None) == "revert rate unknown (git log unreadable)"`. C3's signature has no lane, so the fail-closed fallback has no `<lane>:` prefix (see Self-review notes). It is unreachable from `ci_lane`, because `_lane_rate` returns a `Rate` for every listed lane.
    - `""` for `"conformance"`.
  - **Runs** (use `merging("bug")`, `to_ship`, `go` and `gh.play(PASS)` as in `test_eligible_bug_run_merges`):
    - `test_skip_excluded_path_ci_floor`: patch `ci_lane.CILane._excluded_changed` to return `[".github/workflows/ci.yml"]`. The run is `done`, nothing merges, `[skip] = skips(...)` has `reason == "excluded_path"` and `".github/workflows/ci.yml" in skip["detail"]`, and `pr_marked_ready` is present (criterion 5).
    - `test_excluded_changed_reads_the_pr_diff`: with the `_vuln_executor`-style executor (`test_vuln_changed_names_a_code_path` pattern), commit a change to `.github/workflows/ci.yml` and to `deploy/prod.yaml` on the run branch. With `ci.auto_merge_exclude: ["deploy/**"]`, `_excluded_changed(sha)` gives both paths. With only `src/app.py` changed, it gives `[]` (criterion 6). A path in `verify.ci_paths` is also returned. For an unlisted lane it gives `[]`.
    - `test_excluded_changed_is_unreadable_when_git_fails`: patch `ci_lane.changed_paths` to raise `GitError("x")`, and the result is `["(unreadable)"]`. Then a run with the same patch skips `excluded_path` with detail `(unreadable)`.
    - `test_skip_revert_rate_under_the_sample`: patch `reverts_run.rates` (after the `eligible_rates` fixture) to return 19 clean settled runs. The skip reason is `revert_rate`, the detail is `"bug: 0 of 19 settled merged PRs reverted (0.0%); needs 20 settled at most 5.0%"`, the run is `done`, and the PR is ready (criterion 4).
    - `test_revert_rate_20_settled_1_reverted_merges` and `test_revert_rate_20_settled_2_reverted_skips` (criterion 4).
  - **`test_azure_merge_run.py::test_azure_floor_path_skips_excluded_path`**: patch `ci_lane.changed_paths` to return `["azure-pipelines.yml"]`. The run skips with `excluded_path`, and the detail names it.

- [x] **Step 2: Run the tests and see them fail**

Run: `PYTEST agentflow/tests/test_auto_merge.py`
Expected: FAIL (`TypeError` on the unknown keywords, missing `exclusions` and `skip_detail`).

- [x] **Step 3: Implement**
  - **`auto_merge.py`:**
    - Import `reverts` at runtime only for `ELIGIBLE` and `detail`. `reverts` is pure and imports nothing from the engine, so there is no cycle. `Rate` goes under `TYPE_CHECKING`.
    - Insert the `excluded` check after `security_path`, and the `rate` check after the `human_override` loop, before `return ""`.
    - `exclusions` dedups in order.
    - Update the module docstring's event list.
  - **`ci_lane.py`:**
    - `_excluded_changed(sha) -> list[str]`: return `[]` when `not auto_merge.listed(self.cfg, lane)`. Otherwise: `base = git merge-base refs/remotes/origin/<fork_from> <sha>` (through the hardened `guards` git call that `changed_paths` uses, or `gitops`' existing merge-base helper if one exists, which you can grep for in `gitops.py`), then `changed_paths(self.worktree, f"{base}^{{tree}}", f"{sha}^{{tree}}")`, then `ci_evidence.ci_paths_changed(paths, auto_merge.exclusions(self.cfg))`. `GitError` or `subprocess.CalledProcessError` gives `["(unreadable)"]`.
    - `_lane_rate(lane) -> Rate | None`: `None` when the lane is not listed, else `reverts_run.rates(Path(self.run.repo), self.cfg, datetime.now(UTC), [lane])[lane]`.
    - In `_auto_merge`, compute `excluded` and `rate` after `_evidenced()`, then `reason = auto_merge.eligibility(..., excluded=excluded, rate=rate)` and `return self._merge_skip(key, reason, auto_merge.skip_detail(reason, excluded, rate))`.
  - **`conftest.py`:** add the `eligible_rates` fixture.
  - **Playbook §8:** two table rows.
    - `excluded_path`: "The PR changes a CI configuration path (`.github/workflows/**`, the Azure Pipelines paths on Azure Repos, `verify.ci_paths`) or a `ci.auto_merge_exclude` glob; the detail names the paths".
    - `revert_rate`: "The lane has fewer than 20 settled merged PRs, a revert rate over `ci.max_revert_rate` over its newest 100, or its git log could not be read; see `agentflow scorecard`".
  - Add one paragraph on how a revert is found (git only, `This reverts commit <sha>` within 30 days).

- [x] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_auto_merge.py agentflow/tests/test_azure_merge_run.py agentflow/tests/test_finding_boards_run.py agentflow/tests/test_claim_runs.py agentflow/tests/test_ci_evidence_lane.py agentflow/tests/test_reverts.py`, then `uvx ruff@0.17.4 check .`
Expected: all pass; `All checks passed!`

- [x] **Step 5: Commit**: `Hold the auto-merge behind the revert-rate and excluded-path doors`

---

### Task 5: The `validate` warnings

**Depends on:** Task 2, Task 3, Task 4

(Task 4 adds the `eligible_rates` fixture this task's tests use.)

**Files:**
- Modify: `agentflow/config.py:3810` (`auto_merge()`)
- Test: `agentflow/tests/test_config.py`

**Interfaces:**
- Consumes: `reverts_run.rates(self.repo, self.cfg, datetime.now(UTC), listed_lanes)`, imported inside the method (as `precedent_mode` imports `retro`); `reverts.detail`, `reverts.ELIGIBLE`.
- Produces: warnings at path `ci.auto_merge` (C9).

- [x] **Step 1: Write the failing tests** in `test_config.py`:
  - `test_auto_merge_feature_warning`: `{"ci": {"auto_merge": ["feature"]}}` with `reverts_run.rates` patched to eligible has exactly one `ci.auto_merge` warning, with the message `"feature changes behaviour no person has seen yet: list it only once its revert rate is eligible; its runs merge only when every door passes"`.
  - `test_auto_merge_revert_rate_warning`: `{"ci": {"auto_merge": ["bug"]}}`.
    - With no patch (the `tmp_cfg` repo has no finished runs and no `origin/<fork_from>`), there is one warning whose message equals `reverts.detail(rate) + ": its runs only mark their PRs ready"` for the rate `rates` returns.
    - With rates patched to `too_few`, `over_bar` and `unknown` in turn, there is one warning each.
    - With `eligible`, there is none.
    - A lane listed but not in the pack gets only the existing unknown-lane warning, and `rates` is called with only the pack's lanes.
  - `test_auto_merge_warnings_never_fail_on_git`: patch `reverts_run.rates` to return `unknown` and check that `validate` has no error.
  - Update the existing asserts that list lanes. Their intent stays the same: no error, and no warning besides the new ones.
    - In `test_ci_auto_merge_validate` (`:2292`), run the "good" loop with `eligible_rates` applied and assert that the only `ci.*` issue is the `feature` warning, for the first case.
    - In `:4706-4754`, assert that there is no *error* at `ci.auto_merge`/`ci.keep_mergeable` and that every warning there is the feature or revert-rate one. Use the `eligible_rates` fixture so that only the feature warning remains.

- [x] **Step 2: Run the tests and see them fail**

Run: `PYTEST agentflow/tests/test_config.py -k auto_merge`
Expected: the new tests FAIL (no warning).

- [x] **Step 3: Implement**

In `auto_merge()`, inside the valid-list branch, after the unknown-lane loop:
- When `"feature" in listed`, add the C9 feature warning.
- Let `known = [lane for lane in listed if lane in self.cfg.lanes]`. When it is non-empty, call `rates` once, and for each lane whose verdict is not `ELIGIBLE`, add `f"{reverts.detail(rate)}: its runs only mark their PRs ready"`.

- [x] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_config.py agentflow/tests/test_config_edit.py`, then `bin/agentflow validate`, then `uvx ruff@0.17.4 check .`
Expected: pass. `validate` prints `0 warnings` (this pack lists no lane). `All checks passed!`

- [x] **Step 5: Commit**: `Warn in validate about a listed feature lane and a lane not yet eligible`

---

### Task 6: Scorecard view, table, CLI and `/api/scorecard`

**Depends on:** Task 1, Task 2

**Files:**
- Modify: `agentflow/scorecard.py:143-207` (`scorecard_view`, `scorecard_table`)
- Modify: `agentflow/flow.py:1086` (`cmd_scorecard`)
- Modify: `agentflow/dashboard.py:1322` (`_scorecard`)
- Test: `agentflow/tests/test_scorecard.py`, `agentflow/tests/test_dashboard.py`

**Interfaces:**
- Consumes: `reverts.Rate` and `reverts.as_json` (Task 1); `reverts_run.rates` (Task 2).
- Produces:
  - `scorecard_view(repo, lane, date_from, date_to, now, *, full_suite=(), cfg=None, revert_rate: Mapping[str, Rate] | None = None) -> dict`, whose view gains `"revert_rate": {lane: as_json(rate)}`.
  - `scorecard_table(view)` gains the section. Task 7 reads the same JSON shape.

- [x] **Step 1: Write the failing tests**
  - `test_scorecard.py::test_view_without_revert_rate_is_unchanged`: with and without a baseline, `"revert_rate" not in scorecard_view(...)`, and `scorecard_table` returns exactly what it returned before (`NO_BASELINE`, and the existing lane text).
  - `test_revert_rate_section_with_and_without_baseline`: pass `revert_rate={"bug": r}` where `r` has 25 merged, 21 settled, 1 reverted, 4 pending, and `auto_merged` 0 of 5 settled.
    - Without a baseline, `scorecard_table(view)` starts with `NO_BASELINE` and then contains the header line `"Revert rate (newest 100 settled merged PRs, reverts within 30 days; a listed lane needs 20 settled at most 5.0%)"`, the column line (`lane  listed  merged  settled  reverted  pending  rate  auto-merged  verdict`, left-aligned to width) and a row containing `bug`, `yes`, `25`, `21`, `1`, `4`, `4.8%`, `0 of 5 settled (0.0%)` and `eligible`.
    - With a baseline, the section follows the lanes' rows and the ramp.
    - `view["revert_rate"]["bug"] == reverts.as_json(r)` (criterion 7).
  - `test_revert_rate_section_unknown_and_empty`: an unknown rate prints `unknown (cut)`. A 0-settled rate prints `-` for the rate. An empty mapping prints the header line built from the module constants and `  (no merged PRs)`.
  - `test_revert_rate_lane_filter`: `scorecard_view(..., lane="bug", revert_rate={"bug": a, "feature": b})` keeps only `bug`.
  - `test_cli_scorecard_json` (update): `--json` has a top-level `revert_rate` object. Add `test_cli_scorecard_passes_lane_not_dates`, which patches `reverts_run.rates` to record its `lanes` argument: `--lane bug --from 2026-01-01` calls it with `["bug"]`, no `--lane` calls it with `None`, and `--freeze` never calls it.
  - `test_scorecard_json_carries_only_the_c1_fields`: every value of `view["revert_rate"]` has exactly the `as_json` keys.
  - `test_dashboard.py::test_api_scorecard_has_revert_rate`:
    - `GET /api/scorecard` returns 200 with a `revert_rate` object, and `?lane=bug` has only `bug`.
    - With `reverts_run.rates` given a repo with no `origin/<fork_from>`, the answer is still 200 and `bug`'s verdict is `"unknown"`.
    - `?lane=nope` gives 404, and `from > to` gives 400, as today.
    - There is no `ramp` key.

- [x] **Step 2: Run the tests and see them fail**

Run: `PYTEST agentflow/tests/test_scorecard.py agentflow/tests/test_dashboard.py -k "scorecard or revert"`
Expected: the new tests FAIL.

- [x] **Step 3: Implement**
  - **`scorecard_view`:** build the `revert_rate` dict (sorted, filtered by `lane`) and add it to both returns. The no-baseline return becomes `{"baseline": False, "lanes": {}, "revert_rate": ...}` only when the argument is given.
  - **`scorecard_table`:** compute `section = _revert_rate_lines(view["revert_rate"])` when the key exists.
    - No baseline: return `NO_BASELINE + "\n" + section`.
    - Otherwise: append the section's lines after the ramp, so `out` is non-empty and the "holds no lanes" text is not printed when only the section exists. Keep that fallback when both are empty.
    - The header uses the first row's values, or the `reverts` constants for an empty mapping.
  - **`flow.cmd_scorecard`:** `revert_rate=reverts_run.rates(repo, cfg, now, [args.lane] if args.lane else None)`, in the non-freeze branch only.
  - **`dashboard._scorecard`:** pass `revert_rate=reverts_run.rates(self._ctx.repo, self._ctx.cfg, now, [lane] if lane else None)` with the same `now`. Do not pass `cfg`.

- [x] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_scorecard.py agentflow/tests/test_dashboard.py agentflow/tests/test_approval_ramp.py`, then `bin/agentflow scorecard`, then `uvx ruff@0.17.4 check .`
Expected: pass. The CLI prints a "Revert rate" section. `All checks passed!`

- [x] **Step 5: Commit**: `Show each lane's revert rate in the scorecard and its API`

---

### Task 7: The Metrics tab's Revert rate table

**Depends on:** Task 6

**Files:**
- Modify: `agentflow/dashboard_ui/metrics.js:228-242` (`renderScorecard`, plus a new `renderRevertRate`)
- Test: `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Consumes: the `revert_rate` object of Task 6 (C1's `as_json` shape per lane).
- Produces: `renderRevertRate(revert) -> Node[]` (an array of nodes that `renderScorecard` spreads into `body`).

- [x] **Step 1: Write the failing tests** (`FAKE_EL`, plus a stub `table = (head, rows, numeric) => ({tag: "table", head, c: rows})`, `workLabel = (x) => x`, and `$`, loading `metrics.js` as the other metrics tests do):
  - `test_revert_rate_table_renders_as_text`: `renderRevertRate({bug: {...as_json...}})` gives:
    - an `h3` with text `Revert rate`
    - a muted `p` containing `100`, `30 days`, `20` and `5.0%`
    - a table whose head is `["Lane","Listed","Merged","Settled","Reverted","Pending","Rate","Auto-merged","Verdict"]`
    - a row whose cell texts are `bug`, `yes`, `25`, `21`, `1`, `4`, `4.8%`, `0 of 5 settled (0.0%)` and `eligible`, with the verdict cell's class `st-ok`
  - `test_revert_rate_verdict_classes`: `over_bar` gives `st-bad`, `too_few` gives `muted`, and an `unknown` verdict with `unknown: "cut"` gives `muted` with text `unknown (cut)`.
  - `test_revert_rate_empty`: `renderRevertRate({})` contains a `p` with text `No merged PRs yet.`
  - `test_revert_rate_lane_name_is_text`: a lane named `<img src=x>` comes back as plain text in a cell. The `DOM_STUB` `innerHTML` throws, so load it too.
  - `test_render_scorecard_appends_revert_rate`: `renderScorecard({baseline:false, lanes:{}, revert_rate:{}})` puts the no-baseline note first and then the Revert rate nodes. With no `revert_rate` key there is no Revert rate node.

- [x] **Step 2: Run the tests and see them fail**

Run: `PYTEST agentflow/tests/test_dashboard_js.py -k revert_rate`
Expected: FAIL (`renderRevertRate is not defined`).

- [x] **Step 3: Implement** `renderRevertRate(revert)` in `metrics.js`:
  - Every cell goes through `el(..., {text})`.
  - A percentage is `(x * 100).toFixed(1) + "%"`, or `-` for null.
  - The header numbers come from the first row, or `100`/`30`/`20`/`5.0%` when the object is empty.
  - In `renderScorecard`, `if (view.revert_rate) body.push(...renderRevertRate(view.revert_rate));` before `replaceChildren`.

- [x] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_dashboard_js.py agentflow/tests/test_dashboard.py -k "metrics or revert or scorecard"`, then `uvx ruff@0.17.4 check .`
Expected: pass; `All checks passed!`

- [x] **Step 5: Commit**: `Show the revert rate on the Metrics tab`

---

### Task 8: Docs, changelog and the version bump

**Depends on:** Task 4, Task 5, Task 6, Task 7

**Files:**
- Modify: `docs/feature-map.md:141-145` (the `auto-merge` entry; the id stays the same)
- Modify: `ARCHITECTURES.md` (module map and reference table, §5: `reverts.py`, `reverts_run.py`)
- Modify: `CLAUDE.md` (engine architecture: one bullet after the `ci_evidence.py` sentence, naming `reverts.py`/`reverts_run.py`, the two doors and the chain order)
- Modify: `CHANGELOG.md`, `pyproject.toml:7`, `agentflow/pack.py:27`
- Test: `agentflow/tests/test_feature_map.py`, `agentflow/tests/test_packaging.py`

- [ ] **Step 1: Edit the feature map entry**
  - Add to the description: a listed lane merges only after 20 settled merged PRs at a revert rate of at most `ci.max_revert_rate`, and never when the PR changes a CI path or a `ci.auto_merge_exclude` glob.
  - **See it work:** `bin/agentflow scorecard` prints the "Revert rate" section, and a held run records `auto_merge_skipped` with `excluded_path` or `revert_rate`. Fix the stale claim that this pack lists `bug`: it lists none.
  - **Code:** add [reverts.py](../agentflow/reverts.py) and [reverts_run.py](../agentflow/reverts_run.py).
- [ ] **Step 2: Edit `ARCHITECTURES.md` §5 and `CLAUDE.md`** (find the sections with `grep -n '^## '`).
- [ ] **Step 3: Bump the version.** Check `git show origin/main:agentflow/pack.py | grep ENGINE_VERSION`, and take the next minor past both it and `3.71` (expected `3.72`).
  - Set `pyproject.toml` and `pack.ENGINE_VERSION` to that version.
  - Under `## [Unreleased]`, add a `Changed` line: "`ci.auto_merge` merges a listed lane's PR only after 20 settled merged PRs at a revert rate of at most `ci.max_revert_rate` (0.05), and never one that changes a CI path or a `ci.auto_merge_exclude` glob; `agentflow scorecard` and the Metrics tab show each lane's revert rate".
  - Add an `Added` line for the two keys.
  - Rename `[Unreleased]` to `## [<version>] - 2026-12-12` and open a fresh, empty `## [Unreleased]` above it.
- [ ] **Step 4: Run the checks**

Run: `PYTEST agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_explain_golden.py`, then `uvx ruff@0.17.4 check .`, then `bin/agentflow validate`
Expected: all pass; `All checks passed!`; `0 warnings`.

- [ ] **Step 5: Commit**: `Document the merge doors and bump the engine version`

---

## Self-review notes

- **Spec coverage:**
  - §A/§B/§C/C1: Task 1. C2: Task 2.
  - §F and the §14 lines: Task 3. §D, C3, C4 and the §8 table: Task 4.
  - C9: Task 5. §E, C5, C6 and C7: Task 6. C8: Task 7.
  - Feature map, architecture notes, changelog and version: Task 8.
  - Success criteria: 1–3 in Task 2; 4–6 in Task 4; 7 in Tasks 6–7; 8 in Tasks 3 and 5; 9 in Task 3; 10 in Task 8; 11 in Tasks 1–2.
- **Fixed in place:** `skip_detail(reason, excluded, rate)` has no lane parameter (C3), so the `rate is None` text cannot name a lane. Task 4 pins it as `revert rate unknown (git log unreadable)` with no prefix. C3's own example shows a `<lane>:` prefix, but no call site passes a lane, and a listed lane always has a rate (`_lane_rate` returns one from `rates`, which never raises), so the None branch is a fail-closed fallback only.
