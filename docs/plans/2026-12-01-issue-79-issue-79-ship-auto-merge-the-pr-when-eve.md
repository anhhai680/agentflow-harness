# Ship: auto-merge the PR when every check passes — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** For the lanes `ci.auto_merge` lists, the `ci` step merges a PR that passed CI on the current base and passed every eligibility check, with `gh pr merge --<method> --match-head-commit <sha>`. It then releases the claim, deletes the remote branch, notifies and comments. Every other case leaves the PR ready for review, as today.

**Architecture:** Two pieces, following the engine's rule-module/mixin pairing.
- `agentflow/auto_merge.py` is pure: the constants, `eligibility`, `pre_merge`, `merge_args` and `merged_here`. It reads no file, no clock and no git.
- `CILane._auto_merge` in `agentflow/ci_lane.py` acts on it, inside the existing `ci` step after `_ready`.
- `gitops.py` gains the `gh`/`git` calls.
- `sync_lane.py` factors its conflict-sync-push loop out as `sync_and_push`, so the ci step reuses the finish step's `sync:` sub-step.
- There is no new step, so the golden `explain` files stay byte-identical.

**Tech Stack:** Python 3.12, stdlib plus `pyyaml`, `gh` CLI (argv only), pytest with `fake_agent.py` and the fake `tests/bin/gh`.

**Spec:** `docs/agentflow-issue-79-proposal.md` (Status: approved). Read it by section (`grep -n '^#'`). The sections that matter most are "Decided behaviour", "Eligibility", "Before the merge", "The merge", "After the merge", "`doctor`", "Config keys" and "Testing Strategy".

## Global Constraints

- The engine stays stdlib + `pyyaml>=6`. No project strings in the engine (`test_portability.py`).
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical. Check with `git diff --exit-code agentflow/tests/fixtures/explain/`.
- Defaults:
  - `ci.auto_merge` is a list of lane names, default `[]`. It is a protected key (`_PROTECTED_KEYS`) and is never on the Settings form.
  - `ci.merge_method` is one of `merge`, `squash` or `rebase`, default `squash`. It is an editable Settings enum.
  - The code reads both with `.get`, because a pack's own `ci:` block replaces the default block. A missing `auto_merge` means `[]` and a missing `merge_method` means `squash`.
- Each new key ships with four things: a Settings field or `_PROTECTED_KEYS` entry, `validate` checks, a `test_config_edit.py` case, and a playbook §14 line.
- `SKIP_REASONS = ("conformance", "security_path", "vuln_code_change", "human_override", "base_moving", "blocked", "unstable", "unknown", "head_moved", "closed")`.
- `HUMAN_OVERRIDE_STOPS = ("new_advisory", "dependency_review_failed", "conformance_failed")`.
- The merge call is `gh pr merge <url> --<method> --match-head-commit <_pushed_sha()>`. For `squash` and `merge` only, it adds the subject `"<title> (#<number>)"` and the body `cfg.project.commit_trailer`.
  - **Never `--admin`, `--auto` or `--delete-branch`.**
  - Every `gh` and `git` call is an argv list (no shell) and goes through `gitops._gh` or the hardened git helpers.
- New events:
  - `auto_merge_skipped(key, reason, detail)`
  - `auto_merge_synced(key, sha, round, reason)`, where `reason` is `conflicts` or `base_moved`
  - `auto_merge_refused(key, head)`
  - `pr_merged(key, url, sha, method)`
  - `branch_delete_failed(key, branch, error)`
  - `pr_comment_failed(key, url, error)`
- New stop: `merge_failed`, added to `config.NEVER_RESOLVED`.
- New signals:
  - `auto_merged` (direction `higher`, no parameter)
  - `auto_merge_skipped:<reason>` (direction `lower`, a COUNT family)
- After the merge, in this order and none of them a stop:
  1. `pr_merged`
  2. `claim_sync.release_merged(cfg, repo, fetch=True)`
  3. `delete_remote_branch`
  4. `notify_run("merged <url> at <sha> (<method>)")`
  5. `pr_comment("Merged by agentflow run <id> after CI passed on <sha>")`
  6. `step_finished` with the summary `"merged: <url>"`
- A merged run ends `done`, with no new status.
- Agents never call `gh`. Only the runner merges, and only inside `run_ci`.
- Lint: run `uvx ruff@0.17.4 check .` after every task, including test files. It must print `All checks passed!`.
- Every PR bumps the version: `pyproject.toml` and `pack.ENGINE_VERSION` must match, and `CHANGELOG.md` gets its entry.
- Don't edit `.agentflow/**`. The comment on the ci step in this repository's pack is a person's edit, made outside the run.

### A decision this plan makes that the spec leaves open

The spec says the claim "is released right away through `claim_sync.release_merged(cfg, repo, fetch=True)`" (q2, After the merge step 2). But `release_merged` releases only a run whose status is already `done` (`claim_sync._holds`, `claim_sync.py:371`). Inside the `ci` step the run is still `running`, so that call can't release this run's own claim.

The plan does two things:
- It keeps the spec's call in the step, in the spec's position.
- It makes `pipeline.advance` call `claim_sync.release_merged(cfg, Path(run.repo), fetch=True)` once more in its `finally` block, right after `claim_sync.sync_quietly`, when the run ended this turn `done` and `auto_merge.merged_here(events)` is true. That is either a `pr_merged`, or an `auto_merge_skipped` with reason `closed` and detail `MERGED`.

This is the spec's own call at the first point where it can take effect. It adds no interface, key or event.

## Review Focus

1. **A PR title that looks like a flag or holds shell text** (for example `--admin`, `"; rm -rf ~"`, or a newline). It must reach `gh` as part of one argv element and never become a flag. `merge_args` joins each value to its flag (`--subject=<title> (#<n>)`, `--body=<trailer>`), so no title can be parsed as a flag. Task 1's test `test_merge_args_title_is_one_element` pins this.
2. **A pack whose own `ci:` block predates these keys.** `validate` must report 0 warnings, auto-merge must stay off, and the method must be `squash`. Task 3's `test_ci_block_without_auto_merge_keys` and Task 5's `test_pack_ci_block_without_keys_never_merges` pin this.
3. **A person pauses or cancels the run, or pushes to the branch, while CI is being watched.** There must be no merge call. `run.refresh()` and the head check run right before `pr_merge`. Task 5's `test_paused_before_merge_never_merges` and Task 6's `test_foreign_head_skips_head_moved` pin this.
4. **`gh pr view` returns a partial or odd reply** (no `number`, `title` not a string, an unknown `state`). It must skip with `unknown` and make no merge call. Task 2's `test_pr_merge_state_rejects_partial_reply` and Task 6's `test_unreadable_merge_state_skips_unknown` pin this.
5. **A person approves a `merge_failed` stop after the base moved.** The re-entry must wait for CI, re-check `base_contained` and sync again before merging. It must never merge the old head. Task 7's `test_merge_failed_approve_rechecks_base` pins this.

---

## File Structure

| File | Change | Responsibility |
|---|---|---|
| `agentflow/auto_merge.py` | new | Pure rules: constants, `Action`, `eligibility`, `pre_merge`, `merge_args`, `merged_here`. |
| `agentflow/gitops.py` | modify | `MergeState`, `pr_merge_state`, `pr_mergeable` delegating to it, `pr_merge`, `pr_comment`, `delete_remote_branch`, `base_contained`. Reword the `mark_pr_ready` docstring. |
| `agentflow/sync_lane.py` | modify | Factor `sync_and_push` out of `confirm_mergeable`, with no behaviour change. |
| `agentflow/ci_lane.py` | modify | `_auto_merge`, the re-entry rule, `_ready` emitting `pr_marked_ready` once, `_pushed_sha`/`_stale_head` reading `auto_merge_synced`, `_finish_step`. Reword the docstring's "Never merge". |
| `agentflow/pipeline.py` | modify | Release the claim at the end of the turn after a merge (see the decision above). |
| `agentflow/config.py` | modify | `CI_KEYS`, a non-numeric key handling, `NEVER_RESOLVED` gains `merge_failed`, validate checks. |
| `agentflow/defaults/config.yaml` | modify | `auto_merge: []` and `merge_method: squash` under `ci:`. |
| `agentflow/config_edit.py` | modify | `"ci.auto_merge"` in `_PROTECTED_KEYS`, and the `ci.merge_method` enum field. |
| `agentflow/hitl.py` | modify | Help text for a `merge_failed` stop. |
| `agentflow/signals.py` | modify | The `auto_merged` and `auto_merge_skipped` families. |
| `agentflow/doctor.py` | modify | `_merge_method_check`. |
| `agentflow/tests/bin/gh` | modify | Fake `pr merge`, `pr comment`, `api repos/{o}/{r}`, and the merge-state reply. |
| `agentflow/tests/test_auto_merge.py` | new | Unit tests for `auto_merge.py`, and the ci-step integration tests. |
| `agentflow/tests/test_gitops.py`, `test_sync.py`, `test_config.py`, `test_config_edit.py`, `test_signals.py`, `test_doctor.py`, `test_ci.py`, `test_claim_runs.py` | modify | The tests named in each task. |
| `CLAUDE.md`, `ARCHITECTURES.md`, `docs/agentflow-playbook.md`, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | modify | Docs and the release bump (Task 10). |

Test command prefix, written `PYTEST` below: `uv run --no-project --with pyyaml --with pytest pytest --import-mode=prepend -q`.

---

### Task 1: The pure rule module `auto_merge.py`

**Depends on:** none

**Files:**
- Create: `agentflow/auto_merge.py`
- Modify: `agentflow/gitops.py` (add the `MergeState` dataclass only, next to `GhError`)
- Test: `agentflow/tests/test_auto_merge.py`

**Interfaces:**
- Produces, in `gitops.py`:
  ```python
  @dataclass(frozen=True)
  class MergeState:
      mergeable: str      # upper-cased: MERGEABLE | CONFLICTING | UNKNOWN
      merge_state: str    # upper-cased mergeStateStatus: CLEAN | HAS_HOOKS | BEHIND | BLOCKED | UNSTABLE | DIRTY | UNKNOWN | DRAFT
      head: str
      title: str
      number: int
      state: str          # OPEN | MERGED | CLOSED
  ```
- Produces, in `auto_merge.py`:
  - `SKIP_REASONS`, `HUMAN_OVERRIDE_STOPS`, `MERGE_METHODS = ("merge", "squash", "rebase")`, `DEFAULT_METHOD = "squash"` (values as in Global Constraints).
  - `class Action(NamedTuple): kind: str; reason: str = ""; detail: str = ""`. `kind` is `"merge"`, `"sync"` or `"skip"`. A `sync` action's `reason` is `"conflicts"` or `"base_moved"`.
  - `listed(cfg: Config, lane: str) -> bool`: true when `lane` is in `cfg.ci.get("auto_merge") or []`.
  - `method(cfg: Config) -> str`: `cfg.ci.get("merge_method") or DEFAULT_METHOD`.
  - `eligibility(cfg: Config, events: list[dict], lane: str, security: bool, vuln_paths: list[str]) -> str | None`:
    - `None` when the lane isn't listed.
    - `""` when the run is eligible.
    - Otherwise the first failing reason, checked in this order:
      1. `conformance`: the latest `conformance_checked` doesn't have `passed is True`, or there is none.
      2. `security_path`: `security` is true.
      3. `vuln_code_change`: `lane == "vuln"` and `vuln_paths` is non-empty.
      4. `human_override`: there is a `hitl_approved` whose `kind` is in `HUMAN_OVERRIDE_STOPS`, or any `constraint_approved`.
  - `pre_merge(state: MergeState, base_contained: bool) -> Action`. Rows in the spec's order:
    - 0. `state` is `MERGED` or `CLOSED`: skip `closed` with detail = `state`.
    - 1. `mergeable == "CONFLICTING"` or `merge_state == "DIRTY"`: `sync`/`conflicts`.
    - 2. `not base_contained`: `sync`/`base_moved`.
    - 3. `BLOCKED`: skip `blocked`.
    - 4. `UNSTABLE`: skip `unstable`.
    - 5. `merge_state` is `CLEAN` or `HAS_HOOKS` and `mergeable == "MERGEABLE"`: `merge`.
    - Anything else (`UNKNOWN`, `BEHIND` with the base contained, `DRAFT`): skip `unknown` with detail `f"{mergeable}/{merge_state}"`.
    - The head comparison and the round caps belong to `ci_lane`, not here.
  - `merge_args(method: str, url: str, sha: str, title: str, number: int, trailer: str) -> list[str]`:
    - It returns `["pr", "merge", url, f"--{method}", "--match-head-commit", sha]`.
    - When `method != "rebase"`, it adds `f"--subject={title} (#{number})"` and `f"--body={trailer}"`.
    - It raises `ValueError` for a method outside `MERGE_METHODS`, or a `sha` that isn't 40 hex characters.
  - `merged_here(events: list[dict]) -> bool`: true when there is a `pr_merged`, or an `auto_merge_skipped` with `reason == "closed"` and `detail == "MERGED"`.
- Consumes: `config.Config` (only `cfg.ci`), `gitops.MergeState`. `auto_merge.py` imports nothing else from the engine. `gitops` never imports `auto_merge`.

- [x] **Step 1: Write the failing tests** in `agentflow/tests/test_auto_merge.py`. Build a `Config` stand-in as `types.SimpleNamespace(ci={...})`.
  - `test_unlisted_lane_is_none`: with `ci={"auto_merge": ["bug"]}`, `eligibility(cfg, [], "feature", False, []) is None`. With `ci={}` it is `None` for `"bug"` too.
  - `test_eligibility_order`:
    - With no `conformance_checked`: `"conformance"`.
    - With `[{"type":"conformance_checked","passed":True}]` and `security=True`: `"security_path"`.
    - With lane `"vuln"` listed and `vuln_paths=["src/a.py"]`: `"vuln_code_change"`.
    - With a later `{"type":"hitl_approved","kind":"new_advisory"}`: `"human_override"`.
    - With `{"type":"constraint_approved"}`: `"human_override"`.
    - With all clear: `""`.
  - `test_latest_conformance_wins`: `passed: True` followed by `passed: False` gives `"conformance"`.
  - `test_other_approvals_are_not_overrides`: `hitl_approved` with kind `"blocked"` stays `""`.
  - `test_pre_merge_rows`: one parametrized case per row, including:
    - `MERGED` with conflicts gives `closed` (row 0 wins).
    - `CONFLICTING` with `base_contained=False` gives `sync`/`conflicts`.
    - `MERGEABLE`/`BEHIND` with `base_contained=True` gives skip `unknown`.
    - `MERGEABLE`/`HAS_HOOKS` gives `merge`.
    - `UNKNOWN`/`UNKNOWN` gives skip `unknown`.
  - `test_merge_args_squash`: `merge_args("squash", URL, "a"*40, "Fix x", 42, "Co-Authored-By: A <a@b>")` equals `["pr","merge",URL,"--squash","--match-head-commit","a"*40,"--subject=Fix x (#42)","--body=Co-Authored-By: A <a@b>"]`.
  - `test_merge_args_rebase_has_no_subject`: the result has exactly 6 elements.
  - `test_merge_args_title_is_one_element`: with title `"--admin\n; rm -rf ~"`, there is exactly one element starting with `--subject=`, and the result contains no element `== "--admin"`, `"--auto"` or `"--delete-branch"`.
  - `test_merge_args_refuses_bad_input`: `ValueError` for the method `"admin"` and for the sha `"HEAD"`.
  - `test_merged_here`: `pr_merged` gives true; `closed`/`MERGED` gives true; `closed`/`CLOSED` gives false; `[]` gives false.
- [x] **Step 2: Run them and see them fail.** Run `PYTEST agentflow/tests/test_auto_merge.py`. Expected: they fail with `ModuleNotFoundError: agentflow.auto_merge`.
- [x] **Step 3: Implement** `MergeState` in `gitops.py` and the module `auto_merge.py` with the signatures above. Give the module a docstring that says it is pure and lists the events it reads.
- [x] **Step 4: Run them and see them pass.** Run `PYTEST agentflow/tests/test_auto_merge.py agentflow/tests/test_portability.py`, then `uvx ruff@0.17.4 check .`. Expected: the tests pass and ruff prints `All checks passed!`.
- [x] **Step 5: Commit** `agentflow/auto_merge.py agentflow/gitops.py agentflow/tests/test_auto_merge.py`: "Add the pure auto-merge rules".

### Task 2: The gitops calls for the merge, and the fake `gh`

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/gitops.py`: `pr_mergeable` (around `:149`), the `mark_pr_ready` docstring (`:162`), and the new functions next to them.
- Modify: `agentflow/tests/bin/gh` (header docstring and the `pr view`/`pr merge`/`pr comment`/`api` branches)
- Test: `agentflow/tests/test_gitops.py`

**Interfaces:**
- Consumes: `MergeState` (Task 1), `_gh`, `GhError`, the hardened git runner used by `push`.
- Produces:
  - `pr_merge_state(worktree: Path, url: str) -> MergeState`.
    - It runs one `gh pr view <url> --json mergeable,mergeStateStatus,headRefOid,title,number,state`.
    - It raises `GhError` on a failed call, a reply that isn't JSON, a non-int `number`, a `headRefOid` that isn't 40 hex characters, a non-str `title`, or a `state` outside `OPEN|MERGED|CLOSED`.
    - It upper-cases the enums, and a missing `mergeable`/`mergeStateStatus` becomes `UNKNOWN`.
  - `pr_mergeable(worktree, url) -> str` keeps its contract but delegates: it returns `pr_merge_state(...).mergeable`, and `"UNKNOWN"` on `GhError`. That is today's behaviour, so `confirm_mergeable` doesn't change.
  - `pr_merge(worktree: Path, args: list[str]) -> None`: `_gh(args, worktree)`. It raises `ValueError` before calling `gh` unless `args[:2] == ["pr", "merge"]` and none of `--admin`, `--auto` or `--delete-branch` is an element. It raises `GhError` when the call fails.
  - `pr_comment(worktree: Path, url: str, body: str) -> None`: runs `gh pr comment <url> --body=<body>` and raises `GhError`.
  - `delete_remote_branch(worktree: Path, branch: str, protect: str) -> None`: runs `git push --no-verify origin --delete refs/heads/<branch>` through the same hardened runner as `push`. It raises `GitError` without pushing for an empty `branch`, one that starts with `-`, or one equal to `protect`. The caller passes `cfg.project.fork_from` as `protect`.
  - `base_contained(worktree: Path, target: str, sha: str) -> bool`: runs `fetch_remote_branch(worktree, target)`, then `git merge-base --is-ancestor origin/<target> <sha>`. It returns False on any `GitError`; an unknown result counts as not contained, which leads to a sync and never to a merge.
- Fake `gh` additions (document each one in the header docstring):
  - `FAKE_GH_MERGE_STATE`: a comma list played in order like `FAKE_GH_MERGEABLE`, with the cursor `$FAKE_GH_LOG.mergestate`, default `CLEAN`.
  - The mergeable reply also carries `headRefOid` (from `FAKE_GH_HEAD`, else 40 `a`), `title` (from `FAKE_GH_TITLE`, default `"Fix it"`), `number` (`42`) and `state` (`FAKE_GH_STATE`, default `OPEN`).
  - `pr merge`: logged. It fails with exit 1 when `FAKE_GH_MERGE_FAIL` is set (stderr = its value). When `FAKE_GH_HEAD` is set and differs from the `--match-head-commit` value, it fails with "Head branch was modified". Otherwise it succeeds.
  - `pr comment`: logged, and it fails when `FAKE_GH_FAIL_ON` matches `comment`.
  - `api repos/<o>/<r>`: prints `FAKE_GH_REPO`, defaulting to `{"allow_merge_commit":true,"allow_squash_merge":true,"allow_rebase_merge":true}`.

- [x] **Step 1: Write the failing tests** in `test_gitops.py`. They use the fake `gh` on `PATH`, as `test_ci.py`'s `gh` fixture does.
  - `test_pr_merge_state_reads_all_fields`: with `FAKE_GH_MERGEABLE=MERGEABLE`, `FAKE_GH_MERGE_STATE=BLOCKED` and `FAKE_GH_HEAD="b"*40`, the result is `MergeState("MERGEABLE","BLOCKED","b"*40,"Fix it",42,"OPEN")`.
  - `test_pr_merge_state_rejects_partial_reply`: with `FAKE_GH_VIEW_JSON='{"mergeable":"MERGEABLE"}'` (a new fake hook: when set, it replaces the whole `pr view` reply), the call raises `GhError`.
  - `test_pr_mergeable_unchanged`: it returns `"CONFLICTING"` and `"UNKNOWN"` as before.
  - `test_pr_merge_refuses_forbidden_flags`: `pr_merge(wt, ["pr","merge",URL,"--squash","--admin"])` raises `ValueError`, and `gh` is never logged.
  - `test_delete_remote_branch`: on a toy repo with a bare origin (`flow_repo`/`git` fixtures), the branch is gone from `git ls-remote origin`. `branch="main"` with `protect="main"` raises `GitError`, and so does `branch="--force"`.
  - `test_base_contained`: true after the branch merged `origin/main`. False once a new commit lands on origin `main`. False when the fetch fails (origin removed).
- [x] **Step 2: Run them and see them fail.** Run `PYTEST agentflow/tests/test_gitops.py -k "merge_state or mergeable or pr_merge or delete_remote or base_contained"`. Expected: `ImportError` or `AttributeError`.
- [x] **Step 3: Implement** the functions and the fake `gh` branches above. Change `mark_pr_ready`'s docstring from "a human merges" to "a human merges, unless the lane is in `ci.auto_merge`".
- [x] **Step 4: Run them and see them pass.** Run `PYTEST agentflow/tests/test_gitops.py agentflow/tests/test_sync.py agentflow/tests/test_ci.py`, then `uvx ruff@0.17.4 check .`. Expected: the tests pass, which proves `pr_mergeable`'s callers are unchanged, and ruff prints `All checks passed!`.
- [x] **Step 5: Commit**: "Add the gh and git calls an auto-merge needs".

### Task 3: The config keys, the `merge_failed` stop kind, and their four obligations

**Depends on:** none

**Files:**
- Modify: `agentflow/defaults/config.yaml:255` (the `ci:` block)
- Modify: `agentflow/config.py:71` (`CI_KEYS`, `CI_OPTIONAL`, and a new `CI_LISTS = ("auto_merge",)` / `CI_TEXT` gaining `merge_method`), `:227` (`NEVER_RESOLVED`), and the validation around `:3454-3469`.
- Modify: `agentflow/config_edit.py:70` (`_PROTECTED_KEYS`) and the CI section around `:244-254`.
- Modify: `agentflow/hitl.py`: the kind help text near the `dependency_review_failed` entry (around `:800-845`).
- Modify: `docs/agentflow-playbook.md` §14, two lines.
- Test: `agentflow/tests/test_config.py`, `agentflow/tests/test_config_edit.py`

**Interfaces:**
- Produces:
  - `cfg.ci["auto_merge"]` is a list and `cfg.ci["merge_method"]` a str, whenever the defaults supply them.
  - `"merge_failed" in config.NEVER_RESOLVED`.
  - `Config.auto_merge_problems() -> list[str]`, called from `validate`. It returns errors for:
    - `auto_merge` that isn't a list of strings.
    - A lane name that isn't in the pack's `lanes`, which is a **warning** marked like the other lane-name warnings.
    - `merge_method` outside `auto_merge.MERGE_METHODS`.
- Consumes: `auto_merge.MERGE_METHODS` (Task 1). If Task 1 isn't merged yet, inline the tuple and replace it later. Prefer importing it.

- [x] **Step 1: Write the failing tests.**
  - `test_config.py::test_ci_auto_merge_defaults`: the effective config of the `python` fixture pack has `ci["auto_merge"] == []` and `ci["merge_method"] == "squash"`.
  - `test_config.py::test_ci_block_without_auto_merge_keys`: a pack whose own `ci:` block names only `poll_s` etc. validates with 0 errors and 0 warnings.
  - `test_config.py::test_ci_auto_merge_validate`:
    - `auto_merge: "bug"` is an error naming `ci.auto_merge`.
    - `auto_merge: [nolane]` is a warning.
    - `merge_method: fast` is an error naming the three methods.
    - Neither key triggers the "unknown ci key" or numeric-check errors.
  - `test_config.py::test_merge_failed_never_resolved`.
  - `test_config_edit.py::test_ci_auto_merge_is_protected`: `propose` with `{"ci.auto_merge": ["bug"]}` is refused like the other protected keys.
  - `test_config_edit.py::test_ci_merge_method_field`: the form lists `ci.merge_method` as an enum with options `["merge","squash","rebase"]`. Saving `rebase` keeps the file's comments. Saving `admin` is refused.
- [x] **Step 2: Run them and see them fail.** Run `PYTEST agentflow/tests/test_config.py agentflow/tests/test_config_edit.py -k "auto_merge or merge_method or merge_failed"`. Expected: they fail.
- [x] **Step 3: Implement** the defaults (`auto_merge: []` with a comment saying it is protected and lists lanes, and `merge_method: squash`), the key tuples, `auto_merge_problems`, `NEVER_RESOLVED`, the `_PROTECTED_KEYS` entry, the enum field, and the `hitl.py` help text for `merge_failed`. The help text says: "The PR was not merged. `approve` waits for CI once more and tries the merge once; `reject` ends the run with the PR ready for review." Then add the two §14 lines in the playbook.
- [x] **Step 4: Run them and see them pass.** Run `PYTEST agentflow/tests/test_config.py agentflow/tests/test_config_edit.py agentflow/tests/test_hitl.py`, then `bin/agentflow validate` (expected: `0 warnings`), then `uvx ruff@0.17.4 check .`.
- [x] **Step 5: Commit**: "Add ci.auto_merge and ci.merge_method".

### Task 4: Factor `sync_and_push` out of `confirm_mergeable`

**Depends on:** none

**Files:**
- Modify: `agentflow/sync_lane.py:289-321` (`confirm_mergeable`)
- Test: `agentflow/tests/test_sync.py`

**Interfaces:**
- Produces: `SyncLane.sync_and_push(self, phase: Phase, step: Step, key: str) -> tuple[str, str]`.
  - It runs one round: `run_sync` with `step.sync` at `gate_tier="full"`, then `runner_commits_only(key)`, then `head`, then `probe_before_push`, then `push(worktree, branch, sha=sha)`.
  - It returns `("done", sha)` or `("stopped", "")`. Each failure raises its stop exactly as the loop body does today, with the same summaries.
- `confirm_mergeable` keeps its signature, its rounds and its final `blocked` text, and calls `sync_and_push` in its loop.

- [x] **Step 1: Write the failing test.** `test_sync.py::test_sync_and_push_returns_pushed_sha`: on a branch behind `origin/main` with no conflict, `sync_and_push(phase, finish_step, key)` returns `("done", sha)`, where `sha` equals `git rev-parse origin/<branch>` afterwards. Base it on the existing `confirm_mergeable` test setup in that file.
- [x] **Step 2: Run it and see it fail.** Run `PYTEST agentflow/tests/test_sync.py -k sync_and_push`. Expected: `AttributeError`.
- [x] **Step 3: Implement** the method, and make `confirm_mergeable` call it.
- [x] **Step 4: Run them and see them pass.** Run `PYTEST agentflow/tests/test_sync.py agentflow/tests/test_ci.py`, then `uvx ruff@0.17.4 check .`. Expected: every existing `confirm_mergeable` test passes unchanged.
- [x] **Step 5: Commit**: "Factor the sync-and-push round out of confirm_mergeable".

### Task 5: The merge in the `ci` step: eligibility, the merge, after the merge, re-entry and the claim

**Depends on:** Task 1, Task 2, Task 3

**Files:**
- Modify: `agentflow/ci_lane.py`:
  - the docstring (`:1-28`): "Never merge" becomes "Never merge, except for a lane `ci.auto_merge` lists (`_auto_merge`)"
  - `run_ci` (`:91-134`)
  - `_pushed_sha` (`:144-151`)
  - `_ready` (`:339-348`)
  - new `_auto_merge`, `_merge_skip`, `_after_merge`, `_vuln_changed` and `_finish_step`
- Modify: `agentflow/pipeline.py:347-353` (the `finally` of `advance`)
- Test: `agentflow/tests/test_auto_merge.py` (integration section), `agentflow/tests/test_ci.py`, `agentflow/tests/test_claim_runs.py`

**Interfaces:**
- Consumes:
  - `auto_merge.listed`, `eligibility`, `pre_merge`, `merge_args`, `method` and `merged_here` (Task 1)
  - `gitops.pr_merge_state`, `pr_merge`, `pr_comment`, `delete_remote_branch` and `base_contained` (Task 2)
  - `overlays.security_path(self.cfg, self.ctx)`, `vuln.code_change_paths`, `gitops.changed_paths`, `claim_sync.release_merged` and `hitl.notify_run`
- Produces (Tasks 6 and 7 extend these):
  - `CILane._auto_merge(self, phase: Phase, key: str, url: str) -> str`, which returns `"done"`, `"stopped"` or `"wait"`. `"wait"` means go back to the wait loop.
  - `CILane._merge_skip(self, key: str, reason: str, detail: str = "") -> str`: emits `auto_merge_skipped`, then `step_finished` (status `done`, summary `f"ready for review: {url}"`), and returns `"done"`.
  - `CILane._vuln_changed(self, sha: str) -> list[str]`: the `feature_lane._vuln_scope` computation, from the last `base_synced`/`auto_merge_synced` target (else `state["base_sha"]`) to `sha`, through `vuln.code_change_paths`. It returns `[]` for a non-vuln run. Factor the shared part into one helper; don't copy it.
  - `_ci_finish_step(cfg: Config, phase: Phase) -> Step | None`: the phase's first `type: finish` step that has a `sync:` sub-step.
- Behaviour:
  - In `run_ci`, a pass now calls `self._ready(key, url)`.
    - `_ready` emits `pr_marked_ready` only when no `pr_marked_ready` exists yet. It no longer emits `step_finished`.
    - When `auto_merge.listed(cfg, lane)` holds, `run_ci` returns `self._auto_merge(phase, key, url)` and loops on `"wait"`. Otherwise it emits `step_finished` "ready for review" and returns `"done"`.
  - The early return at `:102` applies only when the lane isn't listed, or a `pr_merged`/`auto_merge_skipped` follows the latest `pr_marked_ready`.
  - `_auto_merge` runs in this order:
    1. Eligibility, with `security = overlays.security_path(...)` and `vuln_paths = self._vuln_changed(self._pushed_sha())`. A non-empty reason goes to `_merge_skip`.
    2. `pre_merge`. Task 5 handles only `merge` and the `skip` rows. A `sync` action is Task 6's; until then treat it as a skip `unknown`.
    3. `self.run.refresh()`. If the status isn't `running`, or a pause or cancel is pending, return `"stopped"` with no merge call. Use the same check `_wait` uses between polls.
    4. `pr_merge(self.worktree, merge_args(...))`, with the sha `self._pushed_sha()`, the `title` and `number` from the `MergeState`, and the trailer `self.cfg.project.commit_trailer`.
    5. `_after_merge`, which follows the six-item order in Global Constraints. Each failure there emits its `*_failed` event and goes on.
  - `_pushed_sha` also reads `auto_merge_synced`.
  - In `pipeline.advance`'s `finally`, right after `claim_sync.sync_quietly(cfg, run)`: when `run.refresh()["status"] == "done"` and `auto_merge.merged_here(run.events.read())`, call `claim_sync.release_merged(cfg, Path(run.repo), fetch=True)`. Wrap it so it never raises, the same way the code around it does.

- [x] **Step 1: Write the failing tests** in `test_auto_merge.py`. Reuse `test_ci.py`'s helpers: import `Gh`, `PIPE`, `PASS`, `URL`, `go` and `to_ship`, or move the shared ones to a small module-level helper in `test_ci.py` that both files import. The setup patch is `{**PIPE, "ci": {**PIPE["ci"], "auto_merge": ["bug"]}}`.
  - `test_eligible_bug_run_merges`:
    - The run ends `done`.
    - `gh.calls` has exactly one `pr merge`, with argv `["pr","merge",URL,"--squash","--match-head-commit",<pushed sha>,"--subject=Fix it (#42)","--body=<trailer>"]`.
    - The events hold `pr_merged(url, sha, method="squash")` before the `step_finished` whose summary is `"merged: " + URL`.
    - `git ls-remote origin <branch>` is empty.
    - A `pr comment` call was made with a body containing the run id and the sha.
    - `notified` holds `"merged " + URL`.
  - `test_unlisted_lane_never_merges`: with `auto_merge: ["feature"]`, a bug run makes no `pr merge` call, has no `auto_merge_skipped`, and ends `done` with "ready for review".
  - `test_pack_ci_block_without_keys_never_merges`: with a `ci:` patch that has no `auto_merge` key, there is no merge call.
  - `test_skip_conformance`: monkeypatch `conformance` so the latest `conformance_checked` has `passed: False` under `enforce: report`. The result is `auto_merge_skipped(reason="conformance")`, no merge, and the run is `done`.
  - `test_skip_security_path`: monkeypatch `overlays.security_path` to return `True`. Expect `security_path`.
  - `test_skip_human_override`: emit a `hitl_approved` with kind `dependency_review_failed` before ship. Expect `human_override`.
  - `test_skip_vuln_code_change`: use a vuln run with `auto_merge: ["vuln"]` whose diff touches a non-manifest file. Reuse `test_vuln_lane.py`'s alert setup. If that needs too much setup, test `_vuln_changed` directly against the run's worktree instead.
  - `test_paused_before_merge_never_merges`: a monkeypatched `pr_merge_state` calls `run_control.pause` and then returns a CLEAN state. There is no `pr merge` call.
  - `test_reentry_after_ready_still_merges`:
    - Monkeypatch `CILane._auto_merge` so its first call raises `RuntimeError` (after `pr_marked_ready` was emitted), then restore it, and `resume` the run.
    - Expected: the step goes back to the wait loop and then merges. There is exactly one `pr_marked_ready` and one `step_finished` for the key.
  - `test_ci.py::test_nothing_is_ever_merged` stays as it is and passes, because the lane isn't listed.
  - `test_claim_runs.py::test_auto_merged_run_releases_claim`: a backlog pack with claims on and an auto-merged bug run. After `advance` returns `done`, the run's claim ref is gone from origin and the events hold `claim_released(reason="merged")`.
- [x] **Step 2: Run them and see them fail.** Run `PYTEST agentflow/tests/test_auto_merge.py agentflow/tests/test_claim_runs.py -k "merge or merged"`. Expected: the integration tests fail.
- [x] **Step 3: Implement** the behaviour above.
- [x] **Step 4: Run them and see them pass.** Run `PYTEST agentflow/tests/test_ci.py agentflow/tests/test_auto_merge.py agentflow/tests/test_claim_runs.py agentflow/tests/test_sync.py`, then `git diff --exit-code agentflow/tests/fixtures/explain/`, then `uvx ruff@0.17.4 check .`.
- [x] **Step 5: Commit**: "Merge an eligible PR in the ci step".

### Task 6: Before the merge: closed, conflicts, a moved base, and the unmergeable states

**Depends on:** Task 4, Task 5

**Files:**
- Modify: `agentflow/ci_lane.py` (`_auto_merge`'s `sync` branch, the head check, the round count, and `_stale_head`)
- Test: `agentflow/tests/test_auto_merge.py`

**Interfaces:**
- Consumes: `SyncLane.sync_and_push` (Task 4), `_ci_finish_step` and `_merge_skip` (Task 5).
- Produces: `CILane._merge_syncs(self, key: str) -> int`, the number of `auto_merge_synced` events on `key` since the last `hitl_approved` on `key`, counted like `_rounds`.
- Behaviour:
  - `closed`: no merge and no sync. A `MERGED` PR also calls `claim_sync.release_merged(cfg, repo, fetch=True)`. The run ends `done`, and `pipeline`'s release (Task 5) covers its own claim.
  - The `sync` action:
    - Conflicts with the syncs used up (`_merge_syncs(key) >= int(cfg.ci.get("sync_rounds", DEFAULT_ROUNDS))`): `_ci_raise("blocked", key, "<url> still conflicts with origin/<fork_from> after <n> sync(s).")`, then `"stopped"`.
    - `base_moved` with the syncs used up: `_merge_skip(key, "base_moving")`.
    - No finish step with `sync:`: a `blocked` stop with no session.
    - Otherwise `sync_and_push(phase, finish_step, key)`. On `done`, emit `auto_merge_synced(key, sha, round=n+1, reason)` and return `"wait"`.
  - The head check before merging: `MergeState.head != self._pushed_sha()` skips with `head_moved` (detail: GitHub's head) and makes no merge call.
  - `_stale_head` also checks GitHub's head when any `auto_merge_synced` exists, not only for an early PR. That way a pass reported for the old head never counts.
  - A `GhError` from `pr_merge_state` skips with `unknown`.
  - A `mergeable` of `UNKNOWN` is read again up to `sync_lane.MERGEABLE_TRIES` times, with the same delay `SyncLane._mergeable` uses, before `pre_merge` turns it into a skip `unknown`.

- [ ] **Step 1: Write the failing tests.**
  - `test_already_merged_skips_closed`: `FAKE_GH_STATE=MERGED`. The result is `auto_merge_skipped(reason="closed", detail="MERGED")`, no `pr merge`, no `pr_merged`, no branch deletion (the remote branch still exists), no `pr comment`, and the run is `done`.
  - `test_closed_pr_skips_closed`: `CLOSED`, with the same checks.
  - `test_conflicts_sync_then_merge`:
    - `FAKE_GH_MERGEABLE=CONFLICTING,MERGEABLE`, and the base gets a non-conflicting commit on origin.
    - There is one `auto_merge_synced(reason="conflicts", round=1)`.
    - CI is waited on again: a second `ci_watching` follows it.
    - The merge's `--match-head-commit` equals the synced sha.
  - `test_conflicts_exhausted_blocks`: with `sync_rounds: 1` and `CONFLICTING` always, the run stops `blocked`, there is no `pr merge`, and the summary names "still conflicts".
  - `test_base_moved_resyncs`: push a new commit to origin `main` after CI passes, with GitHub saying `CLEAN`. The result is `auto_merge_synced(reason="base_moved")`, then the merge, and `merge-base --is-ancestor origin/main <merged sha>` holds.
  - `test_base_moving_skips`: with `sync_rounds: 1`, move the base before every merge check. The skip reason is `base_moving`.
  - `test_unmergeable_states_skip`: parametrized over `BLOCKED` to `blocked`, `UNSTABLE` to `unstable`, and `UNKNOWN` (all tries) to `unknown`. None of them makes a merge call, and each run ends `done`.
  - `test_unreadable_merge_state_skips_unknown`: `FAKE_GH_VIEW_JSON='{"mergeable":"MERGEABLE"}'` gives `unknown` and no merge.
  - `test_foreign_head_skips_head_moved`: `FAKE_GH_HEAD="c"*40` before the merge check gives `head_moved` with detail `"c"*40`, and no `pr merge` call.
  - `test_no_finish_sync_blocks`: a pack whose ship phase's finish step has no `sync:`, with `CONFLICTING`. The run stops `blocked`, and `fake_agent` started no session.
- [ ] **Step 2: Run them and see them fail.** Run `PYTEST agentflow/tests/test_auto_merge.py`. Expected: the new tests fail.
- [ ] **Step 3: Implement** the behaviour above.
- [ ] **Step 4: Run them and see them pass.** Run `PYTEST agentflow/tests/test_auto_merge.py agentflow/tests/test_ci.py agentflow/tests/test_sync.py`, then `uvx ruff@0.17.4 check .`.
- [ ] **Step 5: Commit**: "Sync or skip before an auto-merge".

### Task 7: When the merge fails: a moved head, and `merge_failed`

**Depends on:** Task 6

**Files:**
- Modify: `agentflow/ci_lane.py` (the `pr_merge` failure branch in `_auto_merge`)
- Test: `agentflow/tests/test_auto_merge.py`

**Interfaces:**
- Consumes: `pr_merge_state`, `_merge_skip` and `_ci_raise`.
- Behaviour, on a `GhError` from `pr_merge`:
  - Read `pr_merge_state` again. If its head differs from `_pushed_sha()`, emit `auto_merge_refused(key, head)` and then `_merge_skip(key, "head_moved", head)`. The run is `done`, and the step never goes back to the wait loop.
  - Otherwise, call `_ci_raise("merge_failed", key, f"{url} could not be merged ({method}): {error}")` and return `"stopped"`. Cut the error to `EVENT_EXTRA_MAX`.
  - `approve` on that stop re-enters `run_ci`. The re-entry rule from Task 5 sends it to the wait loop: one poll, then eligibility, pre-merge and one merge.
  - A second failure is a new `merge_failed`. `merge_failed` is in `NEVER_RESOLVED` (Task 3), so the resolver never takes it.

- [ ] **Step 1: Write the failing tests.**
  - `test_head_moved_on_merge_refusal`:
    - The fake `gh` reports the pushed head on the first view, then `"c"*40` once `pr merge` was called.
    - To do that, add `FAKE_GH_HEAD_AFTER_MERGE` to the fake `gh` and document it in its header.
    - Expected: the events hold `auto_merge_refused(head="c"*40)` and then `auto_merge_skipped(reason="head_moved")`, the run is `done`, and there is exactly one `pr merge` call.
  - `test_merge_failed_stops_and_approve_retries_once`:
    - `FAKE_GH_MERGE_FAIL="Merge commits are not allowed"`. The run waits with a `merge_failed` stop, and the resolver didn't run (no resolver session in `fake_agent`'s log).
    - Clear the variable and `approve`. There is one more `ci_watching`, then exactly one more `pr merge`, then `pr_merged`, and the run is `done`.
  - `test_merge_failed_twice_is_a_new_stop`: keep the variable set across the approve. The run waits with a second `merge_failed`, after two `pr merge` calls in total.
  - `test_merge_failed_approve_rechecks_base`: after the first `merge_failed`, push a commit to origin `main`, then `approve`. Expected: `auto_merge_synced(reason="base_moved")` before the second `pr merge`, whose `--match-head-commit` is the new synced sha.
- [ ] **Step 2: Run them and see them fail.** Run `PYTEST agentflow/tests/test_auto_merge.py -k "merge_failed or head_moved"`.
- [ ] **Step 3: Implement** the behaviour above.
- [ ] **Step 4: Run them and see them pass.** Run `PYTEST agentflow/tests/test_auto_merge.py agentflow/tests/test_ci.py agentflow/tests/test_hitl.py`, then `uvx ruff@0.17.4 check .`.
- [ ] **Step 5: Commit**: "Stop as merge_failed, or skip a moved head, when the merge fails".

### Task 8: The signals `auto_merged` and `auto_merge_skipped:<reason>`

**Depends on:** none

**Files:**
- Modify: `agentflow/signals.py` (`FAMILIES` around `:106`, `COUNT_FAMILIES` around `:168`, and the event loop around `:583-608`)
- Test: `agentflow/tests/test_signals.py`

**Interfaces:**
- Produces:
  - `FAMILIES["auto_merged"] = ("higher", False)`
  - `FAMILIES["auto_merge_skipped"] = ("lower", True)`
  - `"auto_merge_skipped"` in `COUNT_FAMILIES`
  - A run's signals hold `auto_merged: 1` for each `pr_merged` event, and `auto_merge_skipped:<reason>: n` for each reason.

- [ ] **Step 1: Write the failing test.** `test_signals.py::test_auto_merge_signals`:
  - Events `[pr_merged]` give `signals["auto_merged"] == 1`.
  - Events with two `auto_merge_skipped(reason="blocked")` give `signals["auto_merge_skipped:blocked"] == 2`.
  - A run with neither has no `auto_merged` key, as the other plain families behave. Copy whichever convention `ci_rounds` follows.
  - `lessons` accepts `auto_merge_skipped:blocked` as a valid `target`.
- [ ] **Step 2: Run it and see it fail.** Run `PYTEST agentflow/tests/test_signals.py -k auto_merge`.
- [ ] **Step 3: Implement** the two families and the counting.
- [ ] **Step 4: Run them and see them pass.** Run `PYTEST agentflow/tests/test_signals.py agentflow/tests/test_lessons.py`, then `uvx ruff@0.17.4 check .`.
- [ ] **Step 5: Commit**: "Count auto-merges and their skips as signals".

### Task 9: `doctor` checks the merge method against the repository's settings

**Depends on:** Task 2, Task 3

**Files:**
- Modify: `agentflow/doctor.py` (the docstring at `:1-8`, a new `_merge_method_check` modelled on `_dependabot_check` at `:217-230`, and `run_checks` at `:440-466`)
- Test: `agentflow/tests/test_doctor.py`

**Interfaces:**
- Produces: `_merge_method_check(repo: Path, method: str) -> Check`.
  - It makes one read-only `gh api repos/{owner}/{repo}` call through `run_bounded`. Pass the literal `{owner}/{repo}` placeholders, the way `_dependabot_check` does.
  - It returns `Check("merge method", "ok", ...)` when `allow_<method>` is true. The flag names are `{"merge": "allow_merge_commit", "squash": "allow_squash_merge", "rebase": "allow_rebase_merge"}`.
  - It returns `"warn"` with a fix line naming `ci.merge_method` when the flag is false. It also returns `"warn"` on a failed call or a reply that isn't JSON.
  - `run_checks` calls it only when `cfg.ci.get("auto_merge")` is non-empty and `shutil.which("gh")` finds `gh`.

- [ ] **Step 1: Write the failing tests.**
  - `test_merge_method_allowed`: `auto_merge: [bug]` with the default `FAKE_GH_REPO` gives an `ok` check, and the `gh` log shows one `api repos/{owner}/{repo}` call.
  - `test_merge_method_disallowed`: `FAKE_GH_REPO='{"allow_squash_merge":false}'` gives `warn`, and the fix names `ci.merge_method`.
  - `test_merge_method_api_fails_warns`: `FAKE_GH_FAIL_ON=api` gives `warn`, not an error.
  - `test_no_auto_merge_no_api_call`: with `auto_merge: []`, no `api repos/` call appears in the log.
- [ ] **Step 2: Run them and see them fail.** Run `PYTEST agentflow/tests/test_doctor.py -k merge_method`.
- [ ] **Step 3: Implement** the check above, and add a docstring line listing this as the one read-only call it makes.
- [ ] **Step 4: Run them and see them pass.** Run `PYTEST agentflow/tests/test_doctor.py`, then `uvx ruff@0.17.4 check .`.
- [ ] **Step 5: Commit**: "Check the merge method in doctor".

### Task 10: Docs, changelog and the release bump

**Depends on:** Task 5, Task 6, Task 7, Task 8, Task 9

**Files:**
- Modify: `CLAUDE.md`:
  - the `ci_lane.py` sentence ("It never merges" becomes "It merges only for a lane `ci.auto_merge` lists, inside the `ci` step")
  - the `guards.py` sentence "never merges"
  - the permission paragraph in "Automated runs vs interactive sessions" (merging, for the listed lanes)
  - the `doctor` paragraph: add the one `gh api repos/{owner}/{repo}` call when `ci.auto_merge` is non-empty
- Modify: `ARCHITECTURES.md`: the run lifecycle in §6, the HITL table in §7 (`merge_failed`), and the Git/gh row of §5.
- Modify: `docs/agentflow-playbook.md`:
  - §8: a new "Auto-merge" subsection covering eligibility, the skip reasons, `merge_failed` and what a person sees
  - §10: a cheat-sheet line
  - §14: already done in Task 3, so check it
- Modify: `CHANGELOG.md`: an `Added` line, then the release rename.
- Modify: `pyproject.toml`, `agentflow/pack.py` (`ENGINE_VERSION`)
- Test: `agentflow/tests/test_packaging.py`, `agentflow/tests/test_portability.py`

**Interfaces:** none.

- [ ] **Step 1: Write the docs above.** Read each file by section (`grep -n '^## '`). Don't change any engine prompt (`agentflow/prompts/*.md`), so no `pack_fix.Retired` entry is needed. If one does change, add the entry.
- [ ] **Step 2: Bump the version.** Read the current `ENGINE_VERSION`, raise both files to the next minor, rename `## [Unreleased]` to `## [<new>] - 2026-12-01`, and open a fresh empty `## [Unreleased]`. If `main` moved past that version, bump past it.
- [ ] **Step 3: Verify.** Run these:
  - `PYTEST agentflow/tests/test_portability.py agentflow/tests/test_packaging.py`
  - `bin/agentflow validate` (expected: `0 warnings`)
  - `git diff --exit-code agentflow/tests/fixtures/explain/` (expected: no output)
  - `uvx ruff@0.17.4 check .` (expected: `All checks passed!`)
- [ ] **Step 4: Commit**: "Document auto-merge and release it".

---

## Security checks, carried by the tasks above

- **Argv only:**
  - `merge_args` joins each value to its flag.
  - `pr_merge` refuses `--admin`, `--auto` and `--delete-branch`.
  - `delete_remote_branch` refuses an empty name, a name that starts with `-`, or the base branch.
  - Tasks 1 and 2 test all of these.
- **Pinned head:** every merge carries `--match-head-commit <_pushed_sha()>`. A head GitHub shows that differs from the pushed one never merges, before or after the call (Tasks 6 and 7).
- **Untrusted `gh` replies:** `pr_merge_state` validates every field it reads, and a bad reply skips with `unknown` (Tasks 2 and 6).
- **No unattended retries:** `merge_failed` is in `NEVER_RESOLVED` (Task 3). The run's state is read again just before the merge (Task 5).
- **Opt-in only, and a person's choice:** `ci.auto_merge` is protected from the Settings page (Task 3). An unlisted lane is byte-for-byte today's behaviour (`test_nothing_is_ever_merged`).
- **The fallback is no merge:** any unknown state skips or stops, and the PR stays ready for review.
