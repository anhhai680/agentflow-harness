# Ship syncs as soon as a PR conflicts with its target: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The `ci` step looks for a conflict with the target on every poll and syncs at once, and a PR it has to leave conflicting is marked ready with a flag that says so.

**Architecture:** `merge_preview.py` asks git (merge-tree, no work tree). `ci_conflict.py` holds the pure rule: sync, or leave with a reason. `ci_conflict_lane.py`, a new base of `CILane`, gathers the facts and acts. `ci_lane.py` calls it in `_wait`, `_evidence` and right before `_ready`. No forge method, config key or kind of stop is added.

**Tech Stack:** Python 3.12 stdlib, git (`merge-tree --write-tree` from 2.38, the host alone below that), pytest.

**Spec:** `docs/specs/agentflow-issue-339.md`. Read §1 and §2 before Tasks 1, 2 and 4, §5 before Task 3, §3 and §4 before Task 5.

## Global Constraints

- **Never:** start a sync after a failed fetch or on a host verdict about another commit; interrupt a session; mark a PR ready before every check passed; add a new kind of stop.
- Always check with git that the target is missing from the pushed head before a sync. Push only through the existing sync (`_sync_for`), with its gates, guards and vuln probe.
- File names from git are untrusted text. Pass only full commit ids to git, and run it with `guards.HARDENED` and a timeout.
- `pr_sync`, the auto-merge's own sync and its count, and `gitops.base_contained` don't change. A PR without a conflict keeps the `pr_marked_ready` event it has today.
- Texts this change touches name the host with `repo_context.HOST_LABELS`. Leave `host_name` alone: `test_the_words_of_each_host` pins it.
- **Line limits, tests included** (`policy` gate, `wc -l`): `ci_lane.py` (942 now), `forge_azure.py` (958), `test_ci.py` (889) and `test_auto_merge.py` (992) stay at 1,000 or less. `gitops.py`, `test_forge_azure.py` (1,512) and `test_config_edit.py` (2,936) may not grow. New tests go in new files.
- Never edit `agentflow/tests/fixtures/explain/*.txt`, `.agentflow/**`, the version or `CHANGELOG.md`. Add no `# noqa`, `# type: ignore` or `# pragma: no cover`.
- No test calls a real host.
- In an agentflow run the runner commits each task, so leave the changes in the work tree. The message on a task's last line is for an interactive session, and there it ends with the repository's `Co-Authored-By` trailer.
- After a task's last edit, run its test command again, then `uvx ruff@0.17.4 check .` (expected: `All checks passed!`).

Test commands below are shortened: `PYTEST <files>` means
`uv run --no-project --with pyyaml --with pytest pytest <files> --import-mode=prepend -q`, with each file under `agentflow/tests/`.

## Review Focus

- **A conflicted file whose name isn't UTF-8 or holds a newline.** The conflict is left, and the event log can still be written (Tasks 1, 2 and 5).
- **Hundreds of conflicted files, or a git that hangs.** One time limit covers the whole look, and the next poll reuses the answer (Tasks 1 and 4).
- **The target branch was deleted or renamed on `origin`.** Every fetch fails, so no sync starts, and the last question ends after `ci.appear_min` (Task 5).
- **An auto-merge lane's PR is marked ready with a conflict, and is synced afterwards.** The final summary doesn't repeat the old conflict (Task 5).
- **The host's verdict flips between two polls, on an old git.** No sync starts on `UNKNOWN`, and the last question reads it again (Tasks 4 and 5).

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/merge_preview.py` (new) | What git says about merging two commits. Writes no work tree, index or ref, and never raises | `Preview`, `preview`, `contained`, `both_changed` (Task 1) | `ci_conflict_lane` |
| `agentflow/ci_conflict.py` (new) | Pure: the table of spec §2, the reasons, their words, the event's fields and the summary | `Reason`, `Conflict`, `Left`, `Answer`, `leave_reason`, `words`, `event_fields`, `flagged`, `ready_summary` (Task 2) | `ci_conflict_lane`, `ci_lane`, `activity` |
| `agentflow/ci_conflict_lane.py` (new) | Mixin `CIConflictLane`: the question, the last question, the conflict and moved-target syncs, the notification | `_conflict`, `_before_ready`, `_conflict_sync`, `_moved_target_sync`, `_syncs_conflicts`, `_tell_conflict`, `_ready_summary`, and the function `ci_finish_step` (Tasks 4 and 5) | `ci_lane` |
| `agentflow/ci_lane.py` | The watch. Loses what moves, and calls the mixin | `_ready` gains `left`; `_syncs_since_approval` gains `reason` | unchanged |
| `agentflow/azure_checks.py`, `agentflow/forge_azure.py` | Which Azure builds count during a conflict | `azure_checks.all_proven` | `forge_azure` |
| `agentflow/activity.py` | The event's line | unchanged | unchanged |
| `agentflow/tests/conflicts.py` (new) | Test helpers: make a real conflict, or a host-only one, at a known moment | Task 4 | the `ci` tests |

`ci_conflict_lane.py` imports nothing from `ci_lane.py`. That is why `_ci_finish_step` moves with the syncs (as `ci_finish_step`) and `ci_lane.py` imports it back for `_sync_for`.

Tasks 1, 2 and 3 share no file and can be built together.

---

### Task 1: `merge_preview.py`, what git says about a merge

**Depends on:** none
**Parallel group:** A

**Files:**
- Create: `agentflow/merge_preview.py`, `agentflow/tests/test_merge_preview.py`

**Interfaces:**
- Consumes: `guards.HARDENED`, `gitops.fetch_remote_branch`, `gitops.remote_branch_sha`, `gitops.is_ancestor`, `sync_baseline.both_sides`.
- Produces:

```python
@dataclass(frozen=True)
class Preview:
    state: Literal["clean", "conflict", "unknown"]
    files: tuple[str, ...] = ()     # the conflicted files git names, not cleaned
    unmarked: tuple[str, ...] = ()  # those of `files` with no conflict marker in the merged tree

def preview(worktree: Path, ours: str, theirs: str, *, timeout: float = 60) -> Preview: ...
def contained(worktree: Path, target: str, sha: str) -> tuple[str, bool | None]:
    """`origin/<target>` after a fetch, and whether `sha` holds it. ("", None) after a failed fetch or with no such branch."""
def both_changed(worktree: Path, ours: str, theirs: str, *, timeout: float = 60) -> list[str] | None:
    """The files both sides changed since their merge base; None when git can't list them."""
```

**Security:** the arguments and the file names come from a host and from the repository. An argument that isn't a full commit id never reaches git.

**Failure modes, each with a test below:** a failed command read as "no conflict", a failed fetch read as "contained", a timeout, too many files, names that aren't UTF-8.

- [ ] **Step 1: Write the failing tests in `test_merge_preview.py`**

A `repo` fixture builds a throwaway repository with a git identity and `commit.gpgsign false`. A helper `diverge(repo, base, ours, theirs)` takes three `{path: bytes | None}` maps (None deletes the file) and returns the two commit ids.

```python
def test_a_clean_merge_is_clean                # Preview("clean")
def test_a_text_conflict_names_its_files       # state "conflict", files == ("t.txt",), unmarked == ()
def test_a_binary_file_is_unmarked             # b"\0\1a" / b"\0\1b" / b"\0\1c": files == unmarked == ("b.bin",)
def test_a_file_one_side_deleted_is_unmarked   # files == unmarked == ("del.txt",)
def test_a_union_merge_is_clean                # ".gitattributes": b"u.md merge=union" in the base: Preview("clean")
def test_a_commit_git_does_not_know_is_unknown # theirs = "1" * 40 (git exits 1 and prints no tree id): Preview("unknown")
@pytest.mark.parametrize("bad", ["", "HEAD", "main", "--help", "a" * 39])
def test_only_full_commit_ids_reach_git        # subprocess.run patched to fail the test: Preview("unknown"), both_changed is None
def test_a_git_without_write_tree_is_unknown   # subprocess.run answers exit 129: Preview("unknown")
def test_a_timeout_is_unknown                  # subprocess.run raises TimeoutExpired: Preview("unknown"), both_changed is None
def test_a_newline_in_a_name_is_one_file       # files == ("n\nl",), unmarked == ()
def test_a_name_that_is_not_utf8_is_unmarked   # b"caf\xe9.txt" (skip where the file system refuses it): one file, in `unmarked`
def test_one_time_limit_covers_every_file      # 30 conflicted files, a clock past `timeout` after the merge: all unmarked, no blob read
def test_the_work_tree_and_index_are_untouched # `status --porcelain`, HEAD and `for-each-ref` equal before and after
def test_a_failed_fetch_says_nothing           # fetch_remote_branch -> False: contained(...) == ("", None)
def test_a_missing_target_says_nothing         # a real `origin` without the branch: ("", None)
def test_contained_yes_and_no                  # (sha, True) and (sha, False), sha == origin's
def test_both_changed_lists_the_common_files   # the clean, one-sided files are left out
def test_no_merge_base_lists_nothing           # two unrelated roots: None
```

- [ ] **Step 2: Run them**

Run: `PYTEST test_merge_preview.py`
Expected: FAIL, `No module named 'agentflow.merge_preview'`.

- [ ] **Step 3: Implement `merge_preview.py`**

- The merge is `git *HARDENED merge-tree --write-tree --name-only -z --no-messages <ours> <theirs>`, with bytes output and no stdin. The output is NUL-separated: the tree id, then the files.
- Exit 0 is `clean`. Exit 1 is `conflict` only when the first field is a full object id. Everything else is `unknown`: a bad commit also exits 1, but prints no tree id.
- Decode names with `errors="surrogateescape"`. A file is marked when `git cat-file blob <tree>:<path>` has a line that matches `gitops._MARKER`. A read that fails, a name that isn't valid UTF-8 (the sync can't read those either) and a file reached after the shared time limit all count as unmarked.
- `both_changed` runs its own `merge-base` and two `diff --name-only --no-renames -z` calls, because `gitops.changed_between` has no time limit and decodes strictly. `both_sides` joins them.

- [ ] **Step 4: Run them again**

Run: `PYTEST test_merge_preview.py`
Expected: PASS.

- [ ] **Step 5: Leave it for the runner** (interactive: `Add a merge preview that touches no work tree`)

---

### Task 2: `ci_conflict.py`, the rule and its words

**Depends on:** none
**Parallel group:** A

**Files:**
- Create: `agentflow/ci_conflict.py`, `agentflow/tests/test_ci_conflict.py`

**Interfaces:**
- Consumes: `hitl.clean_fact`.
- Produces:

```python
Reason = Literal["no_sync", "head_moved", "human_only", "no_markers", "unknown_files", "limit", "unfetched"]
FILES_MAX = 20

class Conflict: ...      # the frozen dataclass of the spec's "Code style": files, reserved, unmarked, resuming
def leave_reason(conflict: Conflict, *, has_sync: bool, can_push: bool, used: int, limit: int) -> Reason | None: ...

@dataclass(frozen=True)
class Left:
    """A conflict the runner leaves."""
    reason: Reason
    files: tuple[str, ...] = ()  # only what git itself names

@dataclass(frozen=True)
class Answer:
    """What one poll learned. `none`: no conflict. `unfetched`: no verdict. `other_head`: the host shows an open PR at
    another commit; `left` is set when it also reports a conflict."""
    state: Literal["none", "sync", "leave", "unfetched", "other_head"]
    left: Left | None = None  # always set with "leave"

def words(reason: object) -> str: ...
def event_fields(left: Left | None) -> dict[str, object]: ...
def flagged(events: list[dict]) -> str | None:
    """The reason of the last `pr_marked_ready` when it has `conflicts` and no later `ci_synced` or `auto_merge_synced` ended the conflict."""
def ready_summary(url: str, target: str, reason: str | None) -> str: ...
```

**Failure modes, each with a test below:** an unknown reason from an old event log, a file name that can't be written as UTF-8, more than 20 files.

- [ ] **Step 1: Write the failing tests in `test_ci_conflict.py`**

```python
PLAIN = Conflict(files=("a.py",), reserved=False, unmarked=False, resuming=False)
OPEN = {"has_sync": True, "can_push": True, "used": 0, "limit": 2}

def test_a_plain_conflict_is_synced():
    assert leave_reason(PLAIN, **OPEN) is None

@pytest.mark.parametrize(("conflict", "facts", "reason"), [
    ({}, {"has_sync": False}, "no_sync"),
    ({}, {"can_push": False}, "head_moved"),
    ({"reserved": True}, {}, "human_only"),
    ({"unmarked": True}, {}, "no_markers"),
    ({"files": None}, {}, "unknown_files"),
    ({}, {"used": 2}, "limit"),
    ({}, {"limit": 0}, "limit"),
])
def test_each_row_leaves(conflict, facts, reason):
    assert leave_reason(replace(PLAIN, **conflict), **{**OPEN, **facts}) == reason

def test_the_first_row_wins
    # start with every row true (files=None, reserved, unmarked, used=2), then clear them one at a time from the top:
    # no_sync, head_moved, human_only, no_markers, unknown_files, limit, None
def test_a_merge_in_progress_skips_the_file_rows
    # resuming=True with files=None, reserved and unmarked: None; the same with used=2: "limit"; with has_sync=False: "no_sync"
def test_no_conflicted_file_is_synced          # files=(): the host's conflict where git merges cleanly
def test_every_reason_has_its_own_words        # set(get_args(Reason)): each non-empty, one line, all different
def test_an_unknown_reason_has_words           # words("gone") and words(None): non-empty, no exception
def test_event_fields():
    assert event_fields(None) == {}
    assert event_fields(Left("limit")) == {"conflicts": True, "conflict_reason": "limit", "conflict_files": []}
def test_event_files_are_cut_and_clean
    # 25 names give 20; "n\nl" gives "n l"; "caf\udce9.txt" encodes as UTF-8 and is kept as one readable name
def test_flagged
    # None with no event and for an unflagged one; the reason for a flagged one; None once a later ci_synced or auto_merge_synced exists
def test_ready_summary():
    assert ready_summary(URL, "main", None) == f"ready for review: {URL}"
    assert ready_summary(URL, "main", "limit") == (
        f"ready for review, but it conflicts with origin/main ({words('limit')}): {URL}")
```

- [ ] **Step 2: Run them**

Run: `PYTEST test_ci_conflict.py`
Expected: FAIL, `No module named 'agentflow.ci_conflict'`.

- [ ] **Step 3: Implement `ci_conflict.py`**

The words are:

| Reason | Words |
|---|---|
| `no_sync` | this pipeline's finish step has no sync |
| `head_moved` | its head is not the runner's own commit |
| `human_only` | a conflicted file is reserved for a person |
| `no_markers` | a conflicted file has no conflict markers |
| `unknown_files` | the conflicted files can't be listed |
| `limit` | the syncs of `ci.sync_rounds` are used up |
| `unfetched` | the target could not be fetched |
| anything else | no reason was recorded |

Replace lone surrogates before `clean_fact`: it keeps them, and the event log is written as UTF-8.

- [ ] **Step 4: Run them again**

Run: `PYTEST test_ci_conflict.py`
Expected: PASS.

- [ ] **Step 5: Leave it for the runner** (interactive: `Add the rule that syncs or leaves a conflict`)

---

### Task 3: Azure Repos `checks` during a conflict

**Depends on:** none
**Parallel group:** A

**Files:**
- Create: `agentflow/tests/test_azure_conflict_checks.py`
- Modify: `agentflow/azure_checks.py`, `agentflow/forge_azure.py:570-645` (`_policies`, `checks`), `agentflow/tests/test_forge_azure.py:557-562` (remove `test_checks_none_on_conflicts`, which the new file replaces)

**Interfaces:**
- Consumes: `_build_read`, `azure_checks.source_commit`, the `azure` fixture and constants of `test_forge_azure.py`.
- Produces: `azure_checks.all_proven(policies: Iterable[forge.Policy], proven: Collection[int]) -> bool`, and `_policies(..., head: str | None = None, *, running: bool = False)`. With `running`, a build that hasn't ended is read too, for its proof only: its state stays the evaluation's.

**Security:** `parameters` is untrusted JSON. It is read only through `source_commit`, with its size and depth limits.

**Failure modes, each with a test below:** an old green build that counts for a newer head, malformed or oversized `parameters`, a build that can't be read.

- [ ] **Step 1: Write the failing tests in `test_azure_conflict_checks.py`**

```python
def test_started_builds_are_returned_during_a_conflict
    # add_policy("ci") and a posted status, mergeStatus="conflicts": the first read gives the running build as "pending" plus the
    # status, a later read gives it as "pass"
def test_a_policy_with_no_build_gives_none          # two build policies, one evaluation with "build" None
def test_an_expired_build_gives_none                # evaluation "expired" True
def test_a_build_for_another_commit_gives_none      # the build's parameters name OLD, and it succeeded
@pytest.mark.parametrize("parameters", [None, 7, "", "{", "[]", "{}", '{"system.pullRequest.sourceCommitId": "x"}',
                                        "[" * 5000, "x" * (azure_checks.PARAMETERS_MAX + 1)])
def test_malformed_parameters_give_none
def test_a_build_that_cannot_be_read_gives_none     # the builds route answers 500
def test_a_policy_that_does_not_apply_is_ignored    # status "notApplicable" beside a proven build: the proven build is returned
def test_a_pr_with_no_head_commit_gives_none        # lastMergeSourceCommit missing
def test_no_running_build_is_read_without_a_conflict  # azure.paths("GET") holds no build path
```

Put the table cases of `all_proven` here as well: no build policy is True; a `skipping` one is ignored; `build` None, `expired`, and an id outside `proven` are False.

- [ ] **Step 2: Run them**

Run: `PYTEST test_azure_conflict_checks.py`
Expected: FAIL, no `all_proven`, and `checks` returns None for the started build.

- [ ] **Step 3: Implement**

In `checks`, keep the one PR read. When it says `CONFLICTING`: return None without a head commit, call `_policies(..., head=<that head>, running=True)`, and return None unless `all_proven`. Otherwise go on as today. The path without a conflict sends the same requests as before.

- [ ] **Step 4: Run them, with the files that read the same code**

Run: `PYTEST test_azure_conflict_checks.py test_forge_azure.py test_azure_checks.py test_azure_lane.py`
Expected: PASS. `wc -l agentflow/forge_azure.py` is at most 1,000.

- [ ] **Step 5: Leave it for the runner** (interactive: `Read Azure builds proven for the head while a PR conflicts`)

---

### Task 4: Ask on every poll, and sync at once

**Depends on:** Task 1, Task 2

**Files:**
- Create: `agentflow/ci_conflict_lane.py`, `agentflow/tests/conflicts.py`, `agentflow/tests/test_ci_conflict_lane.py`
- Modify: `agentflow/ci_lane.py`: the class line (`:105`), `watch_ci` (`:158`), `_wait` (`:268`), `_evidence` (`:413`), `_syncs_since_approval` (`:753`), the three methods at `:762-801` and `_ci_finish_step` at `:912` (both move out), and the module text
- Modify: `agentflow/tests/test_ci.py:224-277`, `agentflow/tests/test_azure_lane.py:382`, `agentflow/tests/test_azure_ci_run.py:138`, `agentflow/tests/test_gitlab_ci_run.py:193-217`

**Interfaces:**
- Consumes: Task 1's `preview`, `contained`, `both_changed`; Task 2's `Conflict`, `Left`, `Answer`, `leave_reason`; `SyncLane._human_only`, `vuln.run_forbidden`, `config.backlog_path`, `gitops.is_ancestor`, `gitops.merge_in_progress`.
- Produces, in `CIConflictLane` (`class CILane(CIConflictLane, CIEarlyLane, CIGitLabLane)`):

```python
def ci_finish_step(cfg: Config, phase: Phase) -> Step | None: ...    # moved, body unchanged
def _conflict(self, key: str, url: str, *, last: bool = False) -> Answer:
    """Whether the PR conflicts now, and what the runner does about it. Writes no event and never raises. `last` is Task 5's."""
def _syncs_conflicts(self) -> bool: ...                              # moved
def _conflict_sync(self, phase, key, url) -> Literal["wait", "stopped"]: ...              # moved, counts "conflicts"
def _moved_target_sync(self, phase, key, url) -> Literal["wait", "stopped", "none"]: ...  # moved, counts "base_moved"
```

- In `ci_lane.py`: `_syncs_since_approval(self, key: str, event: str, reason: str | None = None) -> int`. With `reason`, only events with that `reason` count.
- In `tests/conflicts.py`:

```python
OURS = "fixed.txt"  # the file the bug run of `test_ci.to_ship` adds, so a target that gets it too conflicts
def once_before_ci(monkeypatch, act: Callable[[CILane, str], None]) -> None      # moved from test_gitlab_ci_run.py
def during_checks(monkeypatch, forge_class: type, act: Callable[[], None]) -> list[int]
    # calls act() inside the first `checks` read of the `ci` step (a `ci_watching` event exists); the list's one element counts the reads after it
def host_conflicts(flow, run, tmp_path, monkeypatch, *, times: int) -> list[int]
    # replaces `conflicting_while_watched`: at each of the first `times` calls of `CILane._wait` the target gets a new file
    # (git merges it cleanly) and `pr_merge_state` answers CONFLICTING at the pushed head until the next sync. Set the returned
    # list's element to 0 to stop it
```

**Security:** the host's reply decides only when its head is the pushed commit. `_conflict` passes only `_pushed_sha()` and the sha of `contained` to git.

**Failure modes, each with a test below:** a failed fetch, host read or preview taken as a conflict or as proof of none; a watch that never ends because a left conflict repeats; a hold that isn't ended.

- [ ] **Step 1: Write `conflicts.py` and the failing tests in `test_ci_conflict_lane.py`** (GitHub, with the `gh`, `clock` and `notified` fixtures of `test_ci.py`)

The sync session is `ship/ci/sync-1`. A script that writes `OURS` settles the conflict.

```python
def test_a_conflict_while_checks_run_is_synced_at_the_next_poll
    # PENDING, then PASS; the target gets OURS during the first read. One ci_synced (reason "conflicts", round 1), no `checks`
    # read between the landing and it, then ready
def test_a_conflict_goes_before_a_failed_check        # FAIL beside the conflict: ci_synced comes first, no ci_handed
def test_a_conflict_in_a_hold_ends_it_once            # WATCH: one run_held, one run_hold_ended, before ci_synced
def test_a_conflict_in_a_settling_fix_round_waits_for_the_session
    # it lands while the fix session runs: that session finishes, then ci_synced
def test_a_conflict_while_named_checks_run_is_synced  # verify.evidence "ci", the named check pending; as test_ci_evidence_lane.py
def test_a_failed_fetch_starts_no_sync                # merge_preview.fetch_remote_branch -> False, host CONFLICTING, PENDING then PASS
def test_a_contained_target_never_asks_the_host       # host CONFLICTING, target in the head: no ci_synced, pr_merge_state not called
def test_a_host_conflict_at_another_head_starts_no_sync   # FAKE_GH_HEAD is an older sha, the target moved on
def test_a_persons_push_is_never_synced_over          # origin's branch has a person's commit, the target conflicts: no ci_synced
@pytest.mark.parametrize("state", ["MERGED", "CLOSED"])
def test_a_pr_that_is_not_open_is_not_synced
def test_a_host_that_cannot_be_read_leaves_it_to_git  # pr_merge_state raises HostError, git sees the conflict: synced
def test_an_old_git_leaves_it_to_the_host             # preview -> Preview("unknown"): CONFLICTING syncs; UNKNOWN goes on to the checks
def test_an_old_git_looks_at_the_files_both_sides_changed
    # preview unknown, host CONFLICTING, `uv.lock` changed on both sides: left. both_changed -> None: left too
def test_only_the_backlog_file_conflicts              # a `backlog` work source: synced, although the file is a forbidden path
def test_a_reserved_file_starts_no_sync               # `uv.lock` on both sides (`test_sync.own_work` before `finish`): checks go on
def test_a_forbidden_file_of_a_vuln_run_starts_no_sync   # vuln.run_forbidden names it: left
def test_no_finish_sync_starts_none                   # `sync:` dropped from the phase: checks go on, no `blocked` stop
def test_an_adopted_head_is_left                      # a head_adopted event, HEAD lacks it: left, no push
def test_a_left_conflict_with_no_checks_is_todays_stop
    # NONE, ci.sync_rounds 0: waiting kind "blocked", summary has "still conflicts" and "GitHub runs no CI"
def test_a_stale_conflict_with_no_checks_is_ci_failed # NONE, target in the head, host CONFLICTING: waiting kind "ci_failed"
def test_a_red_check_after_a_left_conflict_brings_the_target_in
    # conflict syncs used up, then FAIL: ci_synced reason "base_moved", round 1, before any fix session
def test_each_reason_has_its_own_count                # ci.sync_rounds 1: one "conflicts" and one "base_moved" sync, both round 1
def test_a_merge_left_by_a_stop_is_finished_first
    # the sync session leaves markers: `blocked`. A person resolves the file and approves: the merge is committed and pushed
def test_the_same_commits_are_previewed_once          # preview patched to count: 5 polls of a left conflict, 1 call, also when "unknown"
def test_a_pr_sync_record_is_never_asked              # pipeline == PR_SYNC_PIPELINE: _conflict() is Answer("none"), and no fetch
```

- [ ] **Step 2: Run them**

Run: `PYTEST test_ci_conflict_lane.py`
Expected: FAIL. The checks decide first, so there is no `ci_synced` while a check is reported.

- [ ] **Step 3: Implement `_conflict` and move the syncs**

`_conflict` follows spec §1 in order:

1. `Answer("none")` for a `pr_sync` record or with no pushed sha.
2. `contained(...)`: None is `unfetched`, True is `none`.
3. One `pr_merge_state` read. Not open: `none`. Another head: `other_head`, with `Left("head_moved")` when it says `CONFLICTING`. A `HostError` leaves the verdict to git.
4. `preview`, kept on the instance for the pair (pushed sha, target sha), `unknown` included. The same goes for `both_changed`.
5. No conflict from either: `none`. Otherwise build `Conflict` and call `leave_reason`.

The facts for `Conflict`:

- `files` is git's list. With git `unknown`, or a conflict that names no file, it is `both_changed`. With git `clean` it is `()`.
- Leave `backlog_path(cfg.work_source)` out before judging `reserved` (`_human_only` or a match of `vuln.run_forbidden`) and `unmarked`.
- `can_push` is `is_ancestor(pushed, HEAD) is True`. `used` counts `conflicts` syncs. The finish step comes from `self.cfg.phases.get(key.split("/")[0])`; no such phase means no sync.
- `Left.files` holds git's own names only, never the `both_changed` list.

`_conflict_sync` names the host with `HOST_LABELS.get(forge, forge)`. The rest of its text, its stop and its limit stay.

- [ ] **Step 4: Wire the watch in `ci_lane.py`**

- `_wait`: ask right after the halted check and before `queue_builds`. `sync` ends the hold and returns `("conflict", "", [])`. Any other answer goes on to the checks. `ci_early_lane.py` needs no change: it already ends a settling round on this verdict, and the next watch syncs.
- `_wait`, no check for `appear_min`: a `leave` from this poll's answer returns `"conflict"` too. This replaces the `_mergeable` call.
- `_evidence`: ask after its sleep and halted check, with the same return for `sync`.
- `watch_ci`: handle `"conflict"` once, after the evidence block, so both waits reach `_conflict_sync`.
- Module text: point 1 says that each poll looks for a conflict, and when the runner leaves one.

- [ ] **Step 5: Move the old tests to the new helpers**

`test_ci.py` and `test_azure_lane.py` use `host_conflicts`. `test_azure_ci_run.py` lands its file before the watch's first poll. In `test_a_conflict_past_the_sync_rounds_names_gitlab` the target must move on first, because a contained target is no conflict. What these tests assert about stops, counts and events stays.

- [ ] **Step 6: Run everything that uses the watch**

Run: `PYTEST test_ci_conflict_lane.py test_ci.py test_ci_early_lane.py test_ci_evidence_lane.py test_sync.py`
Run: `PYTEST test_auto_merge.py test_pr_sync.py test_azure_lane.py test_azure_ci_run.py test_gitlab_ci_run.py`
Expected: PASS, with `test_pr_sync.py` and `test_auto_merge.py` unchanged. `wc -l agentflow/ci_lane.py` is under 942.

- [ ] **Step 7: Leave it for the runner** (interactive: `Look for a conflict on every CI poll and sync at once`)

---

### Task 5: The last question before "ready", and the flag

**Depends on:** Task 4

**Files:**
- Create: `agentflow/tests/test_ci_conflict_ready.py`
- Modify: `agentflow/ci_conflict_lane.py`, `agentflow/ci_lane.py` (`run_ci` `:113-156`, `_ready` `:569`, `_merge_skip` `:848`), `agentflow/activity.py:200`, `agentflow/tests/test_activity.py`
- Modify: `agentflow/tests/test_ci.py` (`clock`) and `agentflow/tests/gitlab_fixture.py:83`, which also patch `ci_conflict_lane.time`; the `ready` wrappers at `agentflow/tests/test_auto_merge.py:681` and `agentflow/tests/test_azure_merge_run.py:54`, which take `**kwargs` and pass them on

**Interfaces:**
- Consumes: Task 4's `_conflict` and `_conflict_sync`; Task 2's `Left`, `event_fields`, `flagged`, `ready_summary`, `words`; `CILane._merge_state`.
- Produces:

```python
def _before_ready(self, phase: Phase, key: str, url: str) -> tuple[Literal["ready", "wait", "stopped"], Left | None]: ...
def _tell_conflict(self, url: str, left: Left) -> None: ...   # one notify_run; the text is ready_summary(...)
def _ready_summary(self, url: str) -> str: ...                # ready_summary(url, fork_from, flagged(events))
# ci_lane.py
def _ready(self, key: str, url: str, left: Left | None = None) -> Outcome: ...
```

**Security:** the notification names no file. File names reach the event only through `event_fields`.

**Failure modes, each with a test below:** a wait that never ends, a conflict dropped without a word, a stale flag, a notification sent twice.

- [ ] **Step 1: Write the failing tests in `test_ci_conflict_ready.py`** (GitHub, `gh`, `clock` and `notified`)

```python
def test_a_conflict_after_the_last_poll_is_synced     # the target gets OURS after watch_ci returned "pass": ci_synced, then watched again
def test_a_left_conflict_is_flagged
    # ci.sync_rounds 0, PASS. event: conflicts True, conflict_reason "limit", conflict_files ["fixed.txt"]
    # the step's summary and the one notification are ready_summary(URL, <fork_from>, "limit"); the notification names no file
def test_no_conflict_means_no_flag_and_no_notification
    # the event's keys are {"type", "seq", "ts", "by", "url", "key"}; summary f"ready for review: {URL}"; notified == []
def test_a_fetch_that_fails_for_appear_min_is_flagged_unfetched   # host CONFLICTING at the pushed head: ready, "unfetched", files []
def test_a_fetch_that_fails_without_a_host_conflict_is_unflagged  # ready after appear_min
def test_a_deleted_target_branch_ends_the_wait                    # `fork_from` deleted on origin after `finish`: ready, no ci_synced
def test_a_fetch_that_works_again_ends_the_wait                   # False, False, then real, with a conflict: ci_synced
@pytest.mark.parametrize("command", ["pause", "cancel"])
def test_a_halt_ends_the_wait                                     # no pr_marked_ready
def test_a_conflict_at_another_head_is_flagged_head_moved         # host open and CONFLICTING at a person's commit
def test_a_merged_pr_is_not_flagged                               # FAKE_GH_STATE=MERGED: as today
def test_an_unknown_verdict_is_read_again_when_git_cannot_say     # preview unknown; UNKNOWN, UNKNOWN, CONFLICTING: not marked ready unflagged
def test_a_resumed_step_keeps_the_flagged_summary                 # run_ci again after pr_marked_ready: the same flagged summary, no new notification
def test_a_skipped_merge_keeps_the_flagged_summary                # a lane in ci.auto_merge, _merge_skip
def test_a_synced_merge_drops_the_flag                            # flagged, then auto_merge_synced: "ready for review: <url>"
def test_a_name_that_is_not_utf8_reaches_the_event                # preview patched with "caf\udce9.txt": the run ends, and the log is valid UTF-8
def test_a_failed_mark_ready_sends_no_notification                # `gh pr ready` fails: today's `blocked` stop, notified has no conflict text
```

In `test_activity.py`: a flagged event reads `Pull request marked ready, with a conflict`, and its detail holds the url and the reason's words. An unflagged one is unchanged. A flagged one with no or an odd `conflict_reason` doesn't raise.

- [ ] **Step 2: Run them**

Run: `PYTEST test_ci_conflict_ready.py test_activity.py`
Expected: FAIL. The PR is marked ready without the flag.

- [ ] **Step 3: Implement**

- `_before_ready` asks `_conflict(key, url, last=True)`:

| Answer | Result |
|---|---|
| `none` | `("ready", None)` |
| `sync` | `_conflict_sync`, so `"wait"` or `"stopped"` |
| `leave`, `other_head` | `("ready", answer.left)` |
| `unfetched` | ask again every `ci.poll_s` until `ci.appear_min` minutes passed on `monotonic`, refreshing the run each time; halted is `("stopped", None)`. At the end read the host with `_merge_state`: open and `CONFLICTING` gives `Left("unfetched")` at the pushed head and `Left("head_moved")` at another. Anything else, a `HostError` too, gives None |

- With `last`, `_conflict` reads an `UNKNOWN` verdict again through `_merge_state`, but only when git can't say.
- `run_ci` calls it after the dependency review and before `_ready`. `"wait"` goes back to the top of its loop.
- `_ready` adds `event_fields(left)` to `pr_marked_ready` and calls `_tell_conflict` right after that emit, so both happen once and only when the PR was marked.
- The three places that write `ready for review: <url>` use `_ready_summary`.

- [ ] **Step 4: Run them, with everything that ends in `_ready`**

Run: `PYTEST test_ci_conflict_ready.py test_activity.py test_ci_conflict_lane.py test_ci.py test_ci_early_lane.py test_ci_evidence_lane.py`
Run: `PYTEST test_auto_merge.py test_azure_merge_run.py test_gitlab_merge_run.py test_gitlab_ci_run.py test_pr_sync.py`
Expected: PASS. `ci_lane.py` and `test_auto_merge.py` have at most 1,000 lines.

- [ ] **Step 5: Leave it for the runner** (interactive: `Flag a PR that is marked ready with a conflict`)

---

### Task 6: The same behaviour on all five integrations

**Depends on:** Task 3, Task 5

**Files:**
- Create: `agentflow/tests/test_ci_conflict_hosts.py`
- Modify: `agentflow/tests/conflicts.py`

**Interfaces:**
- Consumes: `during_checks` and `once_before_ci` of `conflicts.py`; the per-host setups that `test_ci_early_hosts.py` uses (`azure_fixture`, `gitlab_fixture`, `test_ghe_run.world`, `write_ghe_user`).
- Produces: a `host` fixture with one value per integration (`github`, `github_enterprise`, `azure_repos`, `gitlab`, `gitlab_enterprise`). It has `forge_class`, `running()` and `passed()` for CI, and `conflicts(head: str | None = None)`, which makes the stand-in report a conflict, at an older head when one is given.

**Failure modes:** each scenario proves that a stand-in's stale or missing answer isn't read as a pass or as a reason to sync.

- [ ] **Step 1: Write the six scenarios, each run once per integration**

A feature run from `test_azure_repos_run.to_ship`. `test_sync.own_work` in `on_start` gives the branch `shared.txt` or `uv.lock`, and `land_on_origin(..., fetch=False)` gives the target its own version.

```python
def test_a_conflict_while_checks_run_is_synced_within_two_polls  # reads after the landing before ci_synced: 0
def test_green_checks_and_a_conflict_are_synced_first            # ci_synced["seq"] < pr_marked_ready["seq"], and the event has no "conflicts"
@pytest.mark.parametrize("stale", ["contained", "older_head"])
def test_a_stale_host_conflict_starts_no_sync                    # no ci_synced. "contained" also ends ready and unflagged
def test_a_failed_fetch_starts_no_sync                           # no ci_synced; ready and flagged "unfetched"
def test_past_the_limit_the_pr_is_ready_and_flagged
    # ci.sync_rounds 0, CI passes: event reason "limit", the summary and the one notification match ready_summary
def test_a_reserved_file_is_left_and_flagged                     # uv.lock: the same three places, "human_only", no ci_synced
```

With `older_head`, GitLab never reads checks of a head that isn't the pushed one, so that run ends in today's `ci_failed` stop. Assert only that no `ci_synced` exists there.

- [ ] **Step 2: Run them**

Run: `PYTEST test_ci_conflict_hosts.py`
Expected: PASS, 35 tests: the behaviour exists since Task 5. For each scenario, check that the test can fail: make `_conflict` return `Answer("none")`, see scenarios 1, 2, 4, 5 and 6 fail, and undo it. A failure on one integration is a bug of Tasks 3 to 5: fix it there, with a test in that task's file.

- [ ] **Step 3: Run the neighbours**

Run: `PYTEST test_ci_early_hosts.py test_azure_lane.py test_azure_ci_run.py test_gitlab_ci_run.py`
Expected: PASS.

- [ ] **Step 4: Leave it for the runner** (interactive: `Test the conflict sync on every integration`)

---

### Task 7: Docs, the Settings help text and the changelog

**Depends on:** Task 6

**Files:**
- Create: `changelog.d/issue-339.md`
- Modify: `agentflow/defaults/config.yaml:327` (comment only), `agentflow/tests/test_ci_conflict.py`
- Modify: `docs/feature-map.md:144-149`, `ARCHITECTURES.md` (§5 near `:307`, §6.5 at `:618-642`), `docs/agentflow-playbook.md` (§8 from `:309`, `:354`, `:1132`), `docs/specs/agentflow-ship-fail-fast.md:126`

**Interfaces:**
- Consumes: the behaviour of Tasks 3 to 5.
- Produces: nothing in code. No key is added, so the form field at `config_edit.py:259` stays as it is.

**Failure mode, with its test below:** the help text is lost or attached to another key.

- [ ] **Step 1: Write the failing test in `test_ci_conflict.py`** (`test_config_edit.py` may not grow)

```python
def test_the_settings_help_of_sync_rounds(tmp_cfg):
    # a pack with no ci.sync_rounds: the field's value is 2, and its "help" (`test_config_edit._fields`) names
    # `finish`, conflicts and a moved target
```

Run: `PYTEST test_ci_conflict.py`
Expected: FAIL, the help is empty.

- [ ] **Step 2: Add the comment beside `sync_rounds: 2`**

`# resolver sessions at finish; in ci the limit for syncs of a conflict and, counted apart, of a moved target`

- [ ] **Step 3: Write the docs**

- **Feature map, `ci-watch`** (the id stays): the check on every poll, a PR that is ready but flagged, and links to the three new files under **Code**.
- **`ARCHITECTURES.md`:** a §5 row for `ci_conflict.py` with `ci_conflict_lane.py`, and one for `merge_preview.py`; `ci_conflict_lane` in the mixin list at `:174`. In §6.5, an edge `C1 -->|"conflict"| M2` and one paragraph, "A conflict during the watch". It says who decides (git, then the host at the pushed head), when it is left, and the last question.
- **Playbook §8:** a short paragraph with the seven reasons in words and what to do about a flagged PR: merge the target in by hand, then review. Stop table, `ci_failed`: a conflict is synced while checks run too, and one the runner leaves with no checks is a `blocked` stop. §14, `ci`: `sync_rounds` counts conflict syncs and moved-target syncs apart; `appear_min` is also how long the last question waits for a fetch.
- **Parent spec, S2:** one sentence: `docs/specs/agentflow-issue-339.md` is the source of truth for this slice.
- **`changelog.d/issue-339.md`:** under `### Changed`: the check on every poll, the flag with its notification, the separate counts. Under `### Fixed`: a stale host verdict no longer starts a sync, Azure Repos builds that ran before a conflict are read to the end, and the conflict stop names Azure Repos.

- [ ] **Step 4: Run the final checks**

Run: `PYTEST test_ci_conflict.py test_config_edit.py test_feature_map.py test_portability.py test_invariants.py`
Run: `python3 .github/scripts/policy_checks.py --base origin/main --worktree --changelog`
Run: `python3 .github/scripts/policy_checks.py --base origin/main --worktree`
Run: `uvx ruff@0.17.4 check .`
Run: `git diff --stat origin/main -- agentflow/tests/fixtures/explain CHANGELOG.md pyproject.toml .agentflow/config.yaml`
Expected: tests pass, both policy checks report no failure, `All checks passed!`, and the last command prints nothing.

- [ ] **Step 5: Leave it for the runner** (interactive: `Document the conflict check of the ci step`)

---

## Spec coverage

| Spec | Task |
|---|---|
| §1 the question, D15, D16, D19 | 1, 4 |
| §2 the table, the leave cases, the counts, D10–D12, D17 | 2, 4 |
| §3 the last question, D14 | 5 |
| §4 the flag, D13; the host's label | 2, 5; 4 |
| §5 Azure Repos, D18 | 3 |
| §7 docs, "Settings page" | 7 |
| Success criteria 1 and 2 | 4, 6 |
| Success criterion 3 | 5, 6 |
| Success criteria 4, 5, 6 | 4 |
| Success criterion 7 | 3 |
| Success criterion 8 | 4, 5 (`test_pr_sync.py` and what `test_auto_merge.py` asserts don't change) |
| Success criterion 9 | 6, 7 |
