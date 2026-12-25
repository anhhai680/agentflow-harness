# Issue 282 (GitLab L4): auto-merge, `sync-prs` and worktree cleanup — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On a GitLab repository, a run of a lane that `ci.auto_merge` lists merges its own merge request (MR) at the commit the runner pushed, and `sync-prs`, worktree cleanup and the "is it merged?" conditions work there too.

**Architecture:** `gitlab_merge.py` holds every rule about settings, messages and the merge body as pure functions; `doctor` and the forge share it. `GitLabForge.merge` does the whole exchange with GitLab (check, call, wait, judge a refusal) behind the unchanged `Forge.merge` signature, and says "not merged, nobody has to act" with the new `forge.MergeSkipped`. `ci_lane.py` keeps the only merge flow; the wait for a running pipeline and the GitLab texts sit in `ci_gitlab_lane.py`.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, pytest via `uv`, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-issue-282.md`. Contracts C1–C8 are the interface to build, and their texts are copied exactly. Each task names the sections it implements; read those first.

**Security:** this is the first slice that changes a GitLab target branch. Build and review every task with `security-and-hardening`, and review the whole change with the `security-auditor` agent. The pack's security overlay doesn't list the GitLab paths yet (spec "For a person to do"), so nothing triggers that by itself.

## Global Constraints

- Always send `sha` and `should_remove_source_branch: false`. Never send `auto_merge`, `merge_when_pipeline_succeeds` or a field that skips a merge train. Never call the rebase endpoint. Never repeat the merge call after an unclear answer. The merge call is the only new write.
- "Merged" is reported only on `state: merged` for this `iid`. A wrong shape or an unread reply is never a merge.
- GitHub, GitHub Enterprise and Azure behaviour and texts stay as they are. `test_auto_merge.py`, `test_azure_merge_run.py`, `test_azure_pr_sync_run.py`, `test_pr_sync.py` and `test_worktree_cleanup.py` pass without edits.
- No text of a GitLab reply reaches a stop, an event or the log. A setting is shown only when it is a known value.
- `gitlab_http` and `gitlab_auth` are imported only by `doctor_gitlab.py`, `forge_gitlab.py` and `git_auth.py` (`test_host_seams.py`, unchanged). No GitLab run calls `gh` or imports `forge_github`.
- A token is never in argv, a message, a `repr`, an event, a log, or an agent's or gate's environment. Test tokens are obviously fake. No test reaches a real host.
- Stdlib + `pyyaml` only. No project name in the engine. No new config key. No new `# noqa`, `# type: ignore` or `# pragma: no cover`.
- `ci_lane.py` has 990 lines and may have at most 1,000. `doctor.py` (1327) may not grow. No other file over 1,000 lines needs a change. Check with `git diff --numstat 63c50809`.
- Never edit `.agentflow/**`, `.claude/**`, `agentflow/tests/fixtures/explain/**` or `agentflow/tests/fixtures/invariants/**`.
- Never run the full suite. Never commit: the runner does. Each task ends with its own tests, `uvx ruff@0.17.4 check .` (`All checks passed!`) and the `portability` gate:
  `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
- Below, "pytest `<files>`" means `uv run --no-project --with pyyaml --with pytest pytest <files, each under agentflow/tests/> --import-mode=prepend -q`.
- Line numbers are those of `63c50809`.

## Review Focus

1. **An odd MR title:** two lines, a line that starts with `/merge`, an emoji. The commit subject is one line with the emoji kept, and no line starts a quick action. (Task 1)
2. **GitLab accepts the merge and then drops it:** the MR stays `opened` with the right head. The run gives up after `ci.timeout_min`, and it made one merge call. (Task 3)
3. **The runner dies right after the merge call.** The resumed run counts the MR as merged, frees the claim and sends no second call. (Task 4)
4. **A person fixes the cause of a `merge_failed` stop and approves it.** CI is read once more and the MR merges. (Task 4)
5. **A merged list with odd rows:** a deleted fork (`source_project_id: null`), a row that is no object, a branch name with a space. They are left out, and the other rows still count. (Task 2)

## File Structure

**New module** (`agentflow/`):

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `gitlab_merge.py` (pure) | Decides whether a project's settings and an MR's squash choice fit `ci.merge_method`, and builds the commit message and the merge call's body | C4: `Misfit`, `settings_misfit`, `squash_misfit`, `merge_message`, `merge_body`, `plain_branch`. None raises | `doctor_gitlab.py` (Task 1), `forge_gitlab.py` (Task 2) |

It imports only `gitlab_text` and the stdlib. It is the deep part of this slice: the forge reads and sends, and every decision about a setting is made here, tested with plain values.

**Changed modules:**

| File | Change | Task |
|---|---|---|
| `doctor_gitlab.py` | `gitlab_merge_row` (C7) | 1 |
| `forge_gitlab.py` | `merged_branches`, `branch_merged` (C5); `merge` (C3) | 2, 3 |
| `forge.py` | `MergeSkipped`, the docstrings of `MergeTimeout` and `Forge.merge` (C1) | 3 |
| `auto_merge.py` | two skip reasons (C2) | 3 |
| `integrations.py` | `GITLAB_NO_MERGE`, then `GITLAB_NO_SYNC` go (C6) | 3, 6 |
| `ci_lane.py` | merges on GitLab, catches `MergeSkipped`; then the wait and the texts | 4, 5 |
| `config_validate_gitlab.py` | `LATER_AUTO_MERGE`, then `LATER_KEEP_MERGEABLE` go (C6) | 4, 6 |
| `flow_control.py` | the dry run's line for the `ci` step (Design §6) | 4 |
| `ci_gitlab_lane.py` | `_settled_on_gitlab` and four texts (C8) | 5 |
| `pr_sync_run.py`, `worktree_cleanup_run.py` | the refusal goes; the same-forge check (Design §7, §8) | 6 |
| `pack.py`, `pyproject.toml` | the version | 7 |

**New tests:** `test_gitlab_merge.py` (Task 1), `test_gitlab_merge_run.py` (Tasks 4, 5, 7), `test_gitlab_pr_sync_run.py` (Task 6). The fake server grows in Tasks 2 and 3, each time with the forge code that needs it.

## Readings of the spec

Four places where the spec allows more than one reading. None adds or changes a contract.

1. **`locked`, then `opened` again, before the call (Design §4, §1 step 1).** "Judged there" means step 1 goes on: an open MR with the pushed head is checked and merged. No call is sent while it is `locked`. After a refusal, `opened` again goes on down the refusal's table, with no second call.
2. **An unclear answer's one read of the MR** is also the MR read of the refusal that may follow. A second read could find the run's own merge and record it as a person's.
3. **A 409 with the MR readable and its head still the pushed one** is "anything else": the client's own text.
4. **A read that fails while the MR is `locked`** counts as "not yet", as in the poll after the call.

---

### Task 1: The rules, and the doctor row that shows them

**Depends on:** none

**Spec:** C4, C7, Design §2, §3, §9.

**Files:**
- Create: `agentflow/gitlab_merge.py`, `agentflow/tests/test_gitlab_merge.py`
- Modify: `agentflow/doctor_gitlab.py:1-4` (docstring), `:222-296`
- Test: `agentflow/tests/test_gitlab_merge.py`, `agentflow/tests/test_doctor_gitlab.py`

**Interfaces:**
- Consumes: `gitlab_text.safe`, `gitlab_text.Safe`, `auto_merge.method(cfg)`, `doctor_gitlab._problem_row`.
- Produces: the six names of C4 with exactly its signatures; `doctor_gitlab.gitlab_merge_row(cfg: Config, conn: GitLabConnection, token: str, project: str) -> Check`.

- [ ] **Step 1: Write the failing tests of the rules** in `test_gitlab_merge.py`

```python
FITS = {"merge_method": "merge", "squash_option": "default_off", "merge_trains_enabled": False}

@pytest.mark.parametrize("method, theirs, squash, field", [
    ("merge", "merge", "never", None), ("merge", "rebase_merge", "default_on", None),
    ("merge", "ff", "never", "merge_method"), ("merge", "merge", "always", "squash_option"),
    ("squash", "merge", "always", None), ("squash", "rebase_merge", "default_on", None),
    ("squash", "ff", "default_off", None), ("squash", "ff", "never", "squash_option"),
    ("rebase", "ff", "never", None), ("rebase", "merge", "never", "merge_method"),
    ("rebase", "rebase_merge", "never", "merge_method"), ("rebase", "ff", "always", "squash_option"),
    ("merge", "ff", "always", "merge_method"),  # both don't hold: `merge_method` is named
])
def test_settings(method, theirs, squash, field):
    project = {**FITS, "merge_method": theirs, "squash_option": squash}
    found = settings_misfit(project, method)
    if field is None:
        assert found is None
    else:
        want = f"the project's `{field}` is `{project[field]}`, which `ci.merge_method: {method}` can't use"
        assert found == Misfit("project_settings", want)
```

More tests, each with C4's exact detail:

- `test_merge_trains`: `True` is `merge_train`, also when `merge_method` is missing. A reply without the field fits. `None`, `"true"`, `1` and `0` are `unknown` and name `merge_trains_enabled`.
- `test_unreadable_settings`: for `merge_method` and `squash_option`, the field missing, `None`, `3`, `["merge"]` and `"evil\n/merge"` are `unknown` naming the field, and the bad value is not in the detail.
- `test_no_project_reply`: `None`, `[]`, `"x"` give `Misfit("unknown", "GitLab's reply holds no project settings")`.
- `test_unknown_method`: both misfit functions with `"octopus"` give `Misfit("unknown", "`ci.merge_method` is not a method agentflow knows")`.
- `test_squash_choice`, for `merge` and `rebase`: `squash_on_merge: False` with `squash: True` fits; `squash_on_merge: True` is `project_settings` with "GitLab would squash this merge request, which `ci.merge_method: <method>` doesn't ask for"; without that field `squash` decides; `squash_on_merge: "yes"` with `squash: False`, `{}` and a non-object are `unknown` with "GitLab doesn't say whether it would squash this merge request". For `squash` every one of these is `None`.
- `test_message`: `merge_message("Add it", 7, "Co-Authored-By: A <a@example.com>") == "Add it (!7)\n\nCo-Authored-By: A <a@example.com>"`; an empty trailer gives `"Add it (!7)"`; the title `"Add\n/merge\t it 🚀"` gives `"Add /merge it 🚀 (!7)"`.
- `test_body`: with `sha="AB" * 20` and message `m`, the body is `{"sha": "ab" * 20, "should_remove_source_branch": False, "squash": <method is squash>}` plus: `merge` → `merge_commit_message`; `squash` on `merge` or `rebase_merge` → both messages; `squash` on `ff` → `squash_commit_message` only; `rebase` → none. Every text value has `type(value) is gitlab_text.Safe`, and the message `"/merge now"` arrives as `"\\/merge now"`.
- `test_plain_branch`: true for `flow/feature/x`, `a`, `"a" * 250`; false for `""`, `"a" * 251`, `-x`, `a..b`, `a//b`, `/a`, `a/`, `a.`, `a/.b`, `a.lock`, `a.lock/b`, `a b`, `a\n`, `é`, `None`, `3`.

- [ ] **Step 2: Run it.** pytest `test_gitlab_merge.py`. Expected: FAIL, no module `agentflow.gitlab_merge`.
- [ ] **Step 3: Implement `gitlab_merge.py`.** Use the `_FITS` table of the spec's "Code style". The known values are the three merge methods and `never`, `always`, `default_on`, `default_off`. Check `isinstance(value, str)` before the lookup, so an unhashable value doesn't raise. `settings_misfit` checks in this order: no object, unknown method, then the rows of Design §2. `plain_branch` repeats the pattern of `forge_azure._BRANCH` (`forge_azure.py:64`) with `fullmatch`; don't import that module.
- [ ] **Step 4: Run it.** Expected: PASS.
- [ ] **Step 5: Write the failing doctor tests** in `test_doctor_gitlab.py`, beside the `gitlab ci config` ones. The row's helper configures `ci.auto_merge: [feature]` and a method, and scripts the project's reply the way `ci_row` does.

| Project's reply | Method | Row |
|---|---|---|
| fits | each of the three | `ok`, "the project's settings fit `ci.merge_method: <method>`" |
| `merge_method: ff` | `merge` | `warn`, the misfit's detail; the fix holds `merge_method` and `ci.merge_method` |
| `merge_trains_enabled: true` | `squash` | `warn`, the misfit's detail |
| fits, `squash_option: default_on` | `merge`, `rebase` (on `ff`) | `warn`, says its merge requests are set to squash and are left for a person; the fix holds `squash_option` and `ci.merge_method` |
| fits, `squash_option: default_on` | `squash` | `ok` |
| `{}`, `[]`, `squash_option: "evil"` | `squash` | `warn`, "couldn't read the merge settings"; `evil` isn't in the row |
| 401, 403, 404, 429, 503, 418 | `squash` | `warn`, `gitlab_http.MESSAGES[kind]`, with a fix |

  Also: the row's place is between `gitlab git auth` and `gitlab ci config`; without a listed lane the names are exactly today's `NAMES`; every request is a `GET`; the token isn't in the row's `repr`.
- [ ] **Step 6: Run it.** pytest `test_doctor_gitlab.py`. Expected: the new tests FAIL, the others pass.
- [ ] **Step 7: Implement `gitlab_merge_row`** and add it in `gitlab_checks` when `cfg.ci.get("auto_merge")` is not empty. It reads the project itself, as `gitlab_ci_row` does, and passes `frozenset(gitlab_http.KINDS)` to `_problem_row`, so it never fails. The order is Design §9's: unreadable, `unknown`, a misfit, `default_on`, fits.
- [ ] **Step 8: Run** pytest `test_gitlab_merge.py test_doctor_gitlab.py`, then ruff and the `portability` gate. Expected: PASS.

---

### Task 2: Which branches are merged

**Depends on:** Task 1

**Spec:** C5, D6, D22, "Security" (a fork's MR).

**Files:**
- Modify: `agentflow/forge_gitlab.py:418-422`, `agentflow/tests/fake_gitlab.py:174-215`
- Test: `agentflow/tests/test_forge_gitlab.py:284-306`, `agentflow/tests/test_gitlab_commands.py:180-220`

**Interfaces:**
- Consumes: `gitlab_merge.plain_branch(name) -> bool`.
- Produces: `GitLabForge.merged_branches(wt: Path, limit: int) -> set[str]` and `branch_merged(wt: Path, branch: str) -> bool`. For tests, `FakeGitLab.add_merged(source: str, target: str = "main", **change) -> dict`: a merged entry of `mrs` from the project itself, with `change` laid over it (`source_project_id=99` is a fork).

- [ ] **Step 1: Let the fake serve the list.** The existing list reply also sorts by `updated_at`, newest first, when the query asks for `order_by=updated_at`, and goes through `_page`. An entry without `updated_at` keeps its place at the end. Add `add_merged`.
- [ ] **Step 2: Write the failing forge tests** in `test_forge_gitlab.py`. `World.cfg` gains `project=SimpleNamespace(fork_from="main")`.

```python
def test_merged_branches(world):
    world.fake.add_merged("flow/feature/a")
    world.fake.add_merged("flow/feature/fork", source_project_id=99)
    world.fake.add_merged("flow/feature/gone", source_project_id=None)  # a deleted fork
    world.fake.add_merged("flow/feature/other", "release")
    world.fake.add_merged("has space")
    assert world.forge.merged_branches(world.root, 200) == {"flow/feature/a"}
    [request] = world.fake.requests
    assert dict(parse_qsl(request["query"])) == {
        "state": "merged", "target_branch": "main", "order_by": "updated_at", "sort": "desc",
        "per_page": "100", "page": "1"}
```

  - `test_merged_branches_reads_what_the_limit_needs`: with 1,200 merged entries, `limit` 200 and 5000 ask for pages 1 and 2 and return 200 names; 100, 50, 1 and 0 ask for page 1 only and return 100, 50, 1 and 1. With 60 entries, 200 asks for page 1 only.
  - `test_odd_rows_are_left_out`: a scripted list of `None`, `3`, `[]`, `{}`, a row with `source_project_id: True` and `target_project_id: True`, and one good row gives the good branch.
  - `test_branch_merged`: true for a merged own branch; false for an open one, a fork's, one merged into `release`, and when the reply names another `source_branch`. The query also holds `source_branch`, and there is one request.
  - `test_a_branch_that_is_not_plain_is_not_merged`: `"-x"`, `"a b"`, `""` give False with `world.token_calls == 0` and no request.
  - `test_merged_reads_fail`: a 500, a 401 and a reply `{}` raise `HostError` in both methods.
  - Drop the two rows of `LATER` for these methods.
- [ ] **Step 3: Write the failing condition tests** in `test_gitlab_commands.py`. `test_is_it_merged_is_unknown` becomes `test_is_it_merged` for both kinds, with `served.serve("fabrikam/app")` and target `next`: with nothing merged, `d`'s `modules_done` and `branch_merged` are False; after `add_merged("flow/feature/b", "next")` both are True; with only a fork's merged MR of that branch both are False; when the list answers 500 both are `(None, gitlab_http.MESSAGES["server"])`. `gh` is never called. Remove the `GITLAB_NO_MERGE` import and correct the module docstring.
- [ ] **Step 4: Run them.** pytest `test_forge_gitlab.py test_gitlab_commands.py`. Expected: the new tests FAIL with "is not available in this version yet".
- [ ] **Step 5: Implement both methods** with `gitlab_http.get`. One private helper reads one page of the query and refuses a reply that is no list; one private rule says whether a row counts. `limit` is held to 1–200, and the first `limit` rows are looked at whether they count or not. Page 2 is asked for only when page 1 had 100 rows and more are wanted.
- [ ] **Step 6: Run** the same files, then ruff and the `portability` gate. Expected: PASS.

---

### Task 3: The merge call

**Depends on:** Task 1, Task 2

**Spec:** C1, C2, C3, C6 (`GITLAB_NO_MERGE`), Design §1, §3, §4, "Security", and "Readings of the spec" above.

**Files:**
- Modify: `agentflow/forge.py:47-60,187-193`, `agentflow/auto_merge.py:22-37`, `agentflow/forge_gitlab.py:1-60,411-416`, `agentflow/integrations.py:84-85`
- Modify: `agentflow/tests/fake_gitlab.py`
- Test: `agentflow/tests/test_forge_gitlab.py`, `agentflow/tests/test_gitlab_merge.py`

**Interfaces:**
- Consumes: C4's functions from Task 1.
- Produces:
  - `forge.MergeSkipped(reason: str, detail: str)`, a `HostError` with `.reason`, whose `str()` is the detail.
  - `auto_merge.SKIP_REASONS` with `"project_settings", "merge_train"` right after `"head_moved"`.
  - `GitLabForge.merge(wt, url, sha, method, title, number, trailer, *, transition=False) -> None`, raising as C3 says.
  - Constants in `forge_gitlab`, with Design §4's texts: `HEAD_MOVED`, `MAY_NOT_MERGE` (a format string with `{branch}`), `NOT_NOW`, and `MERGE_TIMEOUT = "GitLab did not finish the merge in time."`.
  - On `FakeGitLab`, for Tasks 4–7: `settings: dict[str, object]`, the `GET projects/:id` reply (by default Task 1's `FITS`); `on_merge(status: int = 200, *, body: object = <the MR>, reads: Sequence[str] = ("merged",))`, which scripts the next merge call: its answer, and the states the MR's later reads show one by one, the last one staying (`()` leaves the MR as it is); `show(iid: int, *states: str)`, the same for reads without a merge call.

- [ ] **Step 1: Teach the fake to merge.**
  - `GET projects/:id` answers `settings`. A created MR gets `squash: settings["squash_option"] in ("always", "default_on")`. An MR reply holds `squash_on_merge`: true for `always`, false for `never`, else its `squash`.
  - An unscripted `PUT merge_requests/:iid/merge` answers as GitLab: another `sha` is 409; an MR that isn't `opened`, or is a draft, is 405; else it becomes `merged` and the reply is the MR. `squash: true` sets the MR's `squash`; `squash: false` is ignored.
  - A merged MR keeps the `sha` it had, because `head_of` can't read a branch the runner has deleted.
  - Leaving the `with` block fails, as for `_ONE_JOB`, when any request went to `/rebase`, or a merge body had no `sha`, had `should_remove_source_branch` other than `False`, or held a key other than `sha`, `should_remove_source_branch`, `squash`, `merge_commit_message` and `squash_commit_message`. Record this in `_serve`, so a scripted `reply` is checked too.
- [ ] **Step 2: Write the failing contract tests** in `test_gitlab_merge.py`: `MergeSkipped("closed", "MERGED")` is a `HostError` with `.reason == "closed"` and `str() == "MERGED"`; `SKIP_REASONS` holds the two reasons at the two places after `head_moved`.
- [ ] **Step 3: Write the failing forge tests** in `test_forge_gitlab.py`. `World.cfg` gains `ci={"poll_s": 0, "timeout_min": 0}`, and these helpers do the work:

```python
SHA = "a" * 40
TRAILER = "Co-Authored-By: A <a@example.com>"

def ready(world) -> str:
    url = world.create()
    world.fake.mrs[0].update(draft=False, title="Add it")
    world.fake._requests.clear()
    return url

def merge(world, url, *, sha=SHA, method="squash", title="Add it", number=1, trailer=TRAILER) -> None:
    world.forge.merge(world.root, url, sha, method, title, number, trailer)

def merges(world) -> list[dict]:
    return [r["body"] for r in world.fake.requests if r["path"].endswith("/merge")]

def test_merge(world):
    url = ready(world)
    merge(world, url)
    project = MRS.removesuffix("/merge_requests")
    assert [(r["method"], r["path"]) for r in world.fake.requests] == [
        ("GET", f"{MRS}/1"), ("GET", project), ("PUT", f"{MRS}/1/merge")]
    message = f"Add it (!1)\n\n{TRAILER}"
    assert merges(world) == [{"sha": SHA, "should_remove_source_branch": False, "squash": True,
                              "merge_commit_message": message, "squash_commit_message": message}]
    assert world.fake.mrs[0]["state"] == "merged"
```

  A clock for the waits: patch `forge_gitlab.time` with a `SimpleNamespace` whose `sleep(s)` moves its `monotonic()` on by `s`, with `ci = {"poll_s": 30, "timeout_min": 2}`.

  | Test | Given | Then |
  |---|---|---|
  | `test_bad_input` | method `"octopus"`; sha `"a" * 39`, `None`; number `0`, `True`, `"1"`; title `None`; trailer `3` | `ValueError`; no token read, no request |
  | `test_another_projects_url` | a URL of another project | `HostError(OTHER_PROJECT_URL)`; no token read, no request |
  | `test_a_misfit_is_a_skip` | `merge_method: ff` with `merge`; `merge_trains_enabled: True`; an MR with `squash: True` and `rebase` on `ff`; `settings = {}`; `settings = []` | `MergeSkipped` with the reasons `project_settings`, `merge_train`, `project_settings`, `unknown`, `unknown`; no merge call |
  | `test_an_unread_project_is_a_skip` | the project answers 500 | `MergeSkipped("unknown", "the project's settings could not be read: GitLab reported a server error.")`; no merge call |
  | `test_already_settled` | `merged`; `closed` | `MergeSkipped("closed", "MERGED")`, `("closed", "CLOSED")`; no project read, no merge call |
  | `test_a_moved_head` | the MR's `sha` is `"b" * 40` | `HostError(HEAD_MOVED)` that isn't a `MergeSkipped`; no merge call |
  | `test_an_unusable_first_read` | `iid: 2`; `state: "odd"`; `sha: None`; a 500 | `HostError` with the client's fixed text; no merge call |
  | `test_locked_before_the_call` | `show(1, "locked", "locked", s)` for `merged`, `closed`, `opened` | the two `closed` skips without a merge call; for `opened`, one merge call |
  | `test_locked_for_ever` | `show(1, "locked")` | `MergeTimeout`, `cancelled is False`; no merge call |
  | `test_a_slow_merge` | `on_merge(200, reads=("opened", "locked", "merged"))`; the same with `body=None` | returns; one merge call |
  | `test_a_merge_of_another_mr_is_no_merge` | `on_merge(200, body={"iid": 2, "state": "merged"}, reads=("opened",))` | `MergeTimeout`: only this `iid` counts |
  | `test_a_failed_read_is_not_yet` | after a 200 that isn't merged yet, one read answers 500, the next `merged` | returns |
  | `test_an_accepted_merge_that_never_lands` | `on_merge(200, reads=("opened",))` | `MergeTimeout`, `cancelled is False`; one merge call; at most 5 MR reads after it |
  | `test_while_waiting` | the MR closes; its head changes | `MergeSkipped("closed", "CLOSED")`; `HostError(HEAD_MOVED)` |
  | `test_an_unclear_answer` | 500, 502 and a 200 with `body=b"<html>"`, each with the read showing `merged`; `locked` then `merged`; `opened`; the read failing | returns; returns; `HostError` with the client's text for the last two. Always one merge call |
  | `test_an_unclear_answer_is_read_once` | 500, one `opened` read, `merged` from the next on | `HostError`, not `MergeSkipped("closed", …)` |
  | `test_a_refusal` | 401; 405; 422; 403; 404; 409 with the head unchanged | `MAY_NOT_MERGE.format(branch="main")`; `NOT_NOW`; `NOT_NOW`; the client's text for the last three |
  | `test_a_refusal_that_cannot_be_read_again` | 401 and 409 with every later MR read failing | the client's `auth` text; `HEAD_MOVED` |
  | `test_a_refusal_with_a_cause` | after a 405: the MR `merged`; the head changed; settings now `ff` for `merge`; trains now on; the MR now set to squash for `merge`; settings now `{}` | `closed`/`MERGED`; `HEAD_MOVED`; `project_settings`; `merge_train`; `project_settings`; `HostError(NOT_NOW)` |
  | `test_locked_after_a_refusal` | 405, then `locked`, then `merged`; the same ending `opened` | the `closed` skip; `NOT_NOW`. One merge call |
  | `test_the_merge_calls_401_keeps_the_token` | 401 on the merge call, the MR readable | `gitlab_auth.drop_cached` (a spy) isn't called |

  No text of a reply is in any of these errors: script each refusal with the body `{"message": "SECRET-WORDS"}` and check it. Drop the last `GITLAB_NO_MERGE` row of `LATER` and the unused import, and add `merge` to `BY_URL`.
- [ ] **Step 4: Run them.** pytest `test_gitlab_merge.py test_forge_gitlab.py`. Expected: the new tests FAIL.
- [ ] **Step 5: Implement.** Add `MergeSkipped` with C1's code, the two docstrings and the two reasons. In `forge_gitlab`, each read is a session of its own, as `_calls` does it; the merge call's `GitLabError` is caught inside its `with self._session()` block. Keep `merge` to the order of Design §1 and give the waits, the unclear answer and the refusal a private method each:
  - One `_judged(iid)`-style read returns the reply with its checked `state` (one of `_STATE`'s keys) and lower-cased `sha`, else raises `_refused()`.
  - One wait for `locked` serves step 1 and the refusal. One poll serves the accepted call and the unclear `locked`. Each has its own limit of `ci.timeout_min`, and each sleeps `ci.poll_s` before a read. Measure with `time.monotonic()` of a module-level `import time`.
  - An answer is unclear for the kinds `server` and `network`, and for `refused` with `status is None`.
  - The refusal looks at the MR, then reads the project even when the MR couldn't be read, and applies `settings_misfit`, then `squash_misfit`. An `unknown` misfit is ignored there.
  - `transition` is ignored. Delete `GITLAB_NO_MERGE`, and correct the module docstring and the comment at `integrations.py:84`.
- [ ] **Step 6: Run** pytest `test_gitlab_merge.py test_forge_gitlab.py test_gitlab_commands.py test_auto_merge.py test_host_seams.py test_gitlab_run.py test_gitlab_ci_run.py`, then ruff and the `portability` gate. Expected: PASS, `test_auto_merge.py` without an edit.

---

### Task 4: A listed lane merges

**Depends on:** Task 3

**Spec:** C1 (what `_auto_merge` does), C6 (`LATER_AUTO_MERGE`), Design §1, the last paragraph of §6, "Success criteria".

**Files:**
- Create: `agentflow/tests/test_gitlab_merge_run.py`
- Modify: `agentflow/ci_lane.py:1-55` (docstring), `:133`, `:692-696`
- Modify: `agentflow/config_validate_gitlab.py:17,77`, `agentflow/flow_control.py:939-940`
- Test: `agentflow/tests/test_gitlab_run.py:122-139`, `agentflow/tests/test_gitlab_ci_run.py:394-418`, `agentflow/tests/test_validate_gitlab.py:154-190`, `agentflow/tests/test_gitlab_commands.py:275-300`

**Interfaces:**
- Consumes: `forge.MergeSkipped`, and the fake's `settings`, `on_merge` and `show` from Task 3.
- Produces, for Tasks 5 and 7, in `test_gitlab_merge_run.py`: `prepare(flow, monkeypatch, served, *, kind="gitlab", method="squash", patch=None)`, `merges(served) -> list[dict]`, `before_merge(monkeypatch, act)` (calls `act()` each time `GitLabForge.merge` starts) and `skipped(flow, run) -> tuple[str, str]` (the reason and detail of the one `auto_merge_skipped`).

- [ ] **Step 1: Write the failing whole-run tests.** The file has `pytestmark = pytest.mark.usefixtures("eligible_rates")` and the `served` fixture of `test_gitlab_run.py`. `prepare` is `gitlab_fixture.setup` with `ci: {auto_merge: [feature], merge_method: method}` merged under `patch`.

```python
@pytest.mark.parametrize("kind", KINDS)
def test_a_listed_lane_merges(flow_repo, monkeypatch, served, kind):
    prepare(flow_repo, monkeypatch, served, kind=kind)
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    [merged] = flow_repo.events(run, "pr_merged")
    [body] = merges(served)
    assert body["sha"] == merged["sha"] == served.mrs[0]["sha"]
    assert served.mrs[0]["state"] == "merged"
    assert run_git(flow_repo.origin, "branch", "--list", run.state["branch"]).strip() == ""
    assert not flow_repo.events(run, "auto_merge_skipped") and not flow_repo.events(run, "merge_requested")
    assert not gitlab_fixture.gh_log(flow_repo).exists()
```

  - `test_each_method_merges`: `merge` on `merge` and on `rebase_merge`, `squash` on each of the three, `rebase` on `ff`; the body's messages are those of Design §3.
  - `test_an_unlisted_lane_never_merges`: `auto_merge: []` and `auto_merge: [bug]` end `done` with an open, ready MR, no merge call and no `auto_merge_skipped`.
  - `test_settings_that_do_not_fit`: `ff` with `merge`; `squash_option: never` with `squash`; trains on; `settings = {}`. The run ends `done`, the MR is open and ready, the skip has the reason and detail of C4, there is no merge call, and the branch still exists.
  - `test_an_mr_set_to_squash_is_left` (D32): `squash_option: default_on` with `merge`, and with `rebase` on `ff`. The skip is `project_settings` with the squash detail, and no `PUT` has a `squash` key.
  - `test_a_head_that_moved`: somebody pushes in `before_merge`; and a scripted 409 after which the MR shows another head. Both end `done` with one `auto_merge_refused` and a `head_moved` skip; the first has no merge call; no `pr_merged`.
  - `test_a_person_settled_it_first`: `merged` and `closed` in `before_merge` give the skip `("closed", "MERGED")` and `("closed", "CLOSED")`. `ci_lane.claim_sync.release_merged` (a spy) is called by the skip only for `MERGED`.
  - `test_a_refused_merge_stops`: 401, 405, 422 each raise `merge_failed` with the text of `forge_gitlab`'s constant in its summary (`next` for the branch of the 401), and "token" is only in the 401's own sentence, never the client's `auth` text. After `approve` and `go`, the unscripted fake merges and the run ends `done`: one new `ci_watching`, two merge calls in all.
  - `test_an_unclear_answer_that_merged`: 502 with `reads=("merged",)` ends with `pr_merged` and one merge call.
  - `test_a_runner_that_died_after_the_call`: the first `merge` really merges, then raises `RuntimeError`. The resumed run (`go`) ends `done` with the skip `("closed", "MERGED")`, one merge call in all, and the claim released.
  - `test_every_door_still_holds`, with the expected reason: `overlays.security_path` returns True (`security_path`); `CILane._excluded_changed` returns `[".gitlab-ci.yml"]` (`excluded_path`); `CILane._lane_rate` returns None (`revert_rate`); a `constraint_approved` event (`human_override`) and a `conformance_checked` event with `passed: False` (`conformance`) emitted as the `ci` step starts. No merge call and no project read in any.
- [ ] **Step 2: Change the tests that expect L3.**
  - `test_gitlab_run.py::test_never_merges` becomes `test_a_settled_ci_step_asks_nothing_again`: the lane isn't listed; its two passes and no merge call stay as they are.
  - `test_gitlab_ci_run.py::test_never_merges_even_when_listed` becomes `test_a_listed_lane_loads_no_github_module`. The child process has no `eligible_rates`, so the run ends with one `auto_merge_skipped` whose reason is `revert_rate`, no merge call, and `forge_github` not loaded.
  - `test_validate_gitlab.py`: drop the `ci.auto_merge` row of `LATER`; add `test_auto_merge_is_no_error`, for both kinds and the switch on and off, with `errors_at(...) == []`.
  - `test_gitlab_commands.py::test_dry_run_names_a_merge_request`: both dry runs hold `ship/ci: watch the merge request's pipeline; fix what fails and push; mark the merge request ready` and neither holds `gh pr`. The GitHub test also pins `ship/ci: gh pr checks <pr>; fix what fails and push; gh pr ready <pr>`.
- [ ] **Step 3: Run them.** pytest `test_gitlab_merge_run.py test_gitlab_run.py test_gitlab_ci_run.py test_validate_gitlab.py test_gitlab_commands.py`. Expected: the new and changed tests FAIL: no run merges.
- [ ] **Step 4: Implement.** `run_ci` drops `not self._on_gitlab() and`. `_auto_merge` catches `forge.MergeSkipped` before `HostError`: for `closed` with the detail `MERGED` it first calls `claim_sync.release_merged(self.cfg, Path(self.run.repo), fetch=True)`, then returns `self._merge_skip(key, exc.reason, str(exc))`. Correct the module docstring's GitLab paragraph. Remove `LATER_AUTO_MERGE` with its row. The dry run's line follows `:929`'s pattern.
- [ ] **Step 5: Run** the same files, plus `test_auto_merge.py test_azure_merge_run.py`, then ruff and the `portability` gate. Expected: PASS, the last two without edits. `wc -l agentflow/ci_lane.py` is at most 995, which leaves room for Task 5.

---

### Task 5: Waiting for GitLab, and the texts that name it

**Depends on:** Task 4
**Parallel group:** A

**Spec:** C8, Design §5, §6, D3, D11, D17, D18, D30.

**Files:**
- Modify: `agentflow/ci_gitlab_lane.py`, `agentflow/ci_lane.py:671-675,701-711,745-749,776-784`
- Modify: `agentflow/tests/gitlab_fixture.py:81-98`
- Test: `agentflow/tests/test_gitlab_merge_run.py`

**Interfaces:**
- Consumes: `CILane._merge_state(url) -> MergeState`, `CILane._ci_stop(key, summary)`, `CILane._pushed_sha()`, `flow_control.halted(status)`, `ci_gitlab_lane.host_name(forge)`; Task 4's test helpers.
- Produces: `CIGitLabLane._settled_on_gitlab(self, key: str, url: str) -> MergeState | None`, and four format strings in `ci_gitlab_lane.py`:

```python
STATE_UNREAD = "{host}'s merge state could not be read: {error}"
STILL_RUNNING = "CI did not settle within {minutes} minutes: {host} still reports a running pipeline for {sha}."
FAILED_UNSEEN = "{host} says the pipeline of {sha} failed, but the CI watch finds nothing failed."
MERGE_LATE = "{url} did not complete within {minutes} minutes: {host} may still finish it."
```

- [ ] **Step 1: Put the new waits on the fixture's clock.** `gitlab_fixture.clock` also sets `ci_gitlab_lane.time` and `forge_gitlab.time` to its namespace.
- [ ] **Step 2: Write the failing tests**, with `ci: {poll_s: 30, timeout_min: 2, appear_min: 2, early_pr_after: ""}` and the clock. "Shows" means the entry's `detailed_merge_status`, set once the MR is marked ready (wrap `CILane._ready`, as `test_azure_merge_run.after_ready` does).

  | Test | Given | Then |
  |---|---|---|
  | `test_a_running_pipeline_is_waited_out` | shows `ci_still_running`, then `mergeable` after two sleeps | `pr_merged`; one merge call; no stop |
  | `test_a_pipeline_that_never_settles`, both kinds | shows `ci_still_running` for ever | a `ci_failed` stop whose text is `STILL_RUNNING` with `2`, the host's label and `sha[:12]`; no merge call |
  | `test_a_push_during_the_wait` | while it waits, the branch gets another commit | the `head_moved` skip, `done`, no stop |
  | `test_a_pause_or_a_cancel_ends_the_wait` | `run_control.pause`, `run_control.cancel` during a sleep | no merge call, no `ci_failed`, no `auto_merge_skipped` |
  | `test_an_old_server_never_merges` | the MR has no `detailed_merge_status` (`None`) | the `unknown` skip with `UNKNOWN/UNKNOWN`; no merge call |
  | `test_a_missing_approval` | shows `not_approved` | the `blocked` skip |
  | `test_a_failure_the_watch_cannot_see` | `GitLabForge.pr_merge_state` answers with `merge_state="FAILING"` | one `auto_merge_waiting`, then a `blocked` stop with `FAILED_UNSEEN`; "Azure" isn't in it |
  | `test_an_unread_state`, both kinds | the MR's read answers 500 once CI passed | the `unknown` skip whose detail is `STATE_UNREAD` with the host's label |
  | `test_a_merge_that_never_finishes`, both kinds | `on_merge(200, reads=("locked",))` | a `merge_failed` stop with `MERGE_LATE`; one `merge_cancelled` with `cancelled: false`; "Azure" isn't in the text |
  | `test_locked_before_the_call` | `show(1, "locked", "merged")` and `("locked", "closed")` in `before_merge` | `done` with the `closed` skip; no merge call |
  | `test_a_target_that_moved_on` | `land_on_origin` once the MR is ready | one `auto_merge_synced`, a new pipeline, then a merge at the new head |
  | `test_a_conflict` | `has_conflicts` true until the head changes | the same, with the reason `conflicts` |

- [ ] **Step 3: Run it.** pytest `test_gitlab_merge_run.py`. Expected: the wait, `FAILING`, timeout and Enterprise-text tests FAIL; the others may pass already, and stay as proofs.
- [ ] **Step 4: Implement.**
  - `_settled_on_gitlab` reads `_merge_state(url)` and returns it unless the MR is open, `PENDING` and still at the pushed sha. Otherwise, past `ci.timeout_min`, it calls `_ci_stop` with `STILL_RUNNING` and returns None; else it sleeps `ci.poll_s`, refreshes the run and returns None when `halted`. It uses a module-level `import time`. Declare what it borrows under `TYPE_CHECKING`, as the class does already.
  - `_settled_state` hands over to it when `_on_gitlab()`.
  - The unread state's detail is `STATE_UNREAD` for every host, with `Azure Repos` or `host_name(...)`; the GitHub and Azure texts come out as today.
  - `_merge_wait` uses `FAILED_UNSEEN`, and `_merge_refused` `MERGE_LATE`, on GitLab only.
- [ ] **Step 5: Run** pytest `test_gitlab_merge_run.py test_gitlab_ci_run.py test_auto_merge.py test_azure_merge_run.py test_ci.py`, then ruff and the `portability` gate. Expected: PASS, the last three without edits. `wc -l agentflow/ci_lane.py` is at most 1000; shorten a docstring this change makes outdated if it isn't, and move nothing else.

---

### Task 6: `sync-prs` and the worktree cleanup

**Depends on:** Task 4
**Parallel group:** A

**Spec:** C6 (`GITLAB_NO_SYNC`, `LATER_KEEP_MERGEABLE`), Design §7, §8, D13, D23.

**Files:**
- Create: `agentflow/tests/test_gitlab_pr_sync_run.py`
- Modify: `agentflow/pr_sync_run.py:126-138`, `agentflow/worktree_cleanup_run.py:51-66`, `agentflow/config_validate_gitlab.py:1-20,70-83`, `agentflow/integrations.py:84-86`
- Test: `agentflow/tests/test_gitlab_commands.py:223-275`, `agentflow/tests/test_validate_gitlab.py:154-190`

**Interfaces:**
- Consumes: `GitLabForge.pr_merge_state`, `config_trust.run_hosts(run) -> Hosts`, the fake's store.
- Produces: nothing new.

- [ ] **Step 1: Write the failing tests** in `test_gitlab_pr_sync_run.py`, after the pattern of `test_azure_pr_sync_run.py`. `finished(flow, monkeypatch, served, *, kind="gitlab", patch=None)` is a `feature` run that ended with a ready MR, with `ci.keep_mergeable: [feature]`. Set `ci.poll_s: 0` and don't use the fixture's `clock`.
  - `test_a_conflicting_mr_is_synced`, both kinds: `has_conflicts` is true until the head changes, and `land_on_origin` moved the target on. `run_pass` returns 0; one `pr_sync` record is `done`; its `pr_sync_finished` has `outcome: ok` and the MR's new head; the MR is `opened`; no merge call; `gh` never ran.
  - `test_a_listed_lane_is_still_not_merged_by_the_pass`: `ci.auto_merge` is empty for the run and lists `feature` for the pass. The MR is synced and stays open.
  - `test_what_the_pass_skips`: a draft (`draft`), another head (`head_moved`), no `detailed_merge_status` (`unknown`). No record, no push.
  - `test_a_manual_job_stops_the_record`: the synced head's pipeline has a required manual job; the record waits on `ci_manual_job`.
  - `test_the_tree_of_a_merge_by_a_person`: a sweep keeps the tree of an open MR (`pr_open`); after the MR is `merged`, a sweep 11 minutes later removes it (`merged`).
  - `test_the_tree_of_the_runs_own_merge` (with `eligible_rates` and `ci.auto_merge: [feature]`): the tree is gone when the run ends, with one `worktree_removed`.
  - `test_cleanup_can_be_off`: with `project.cleanup_worktree_on_merge: false` the merged run keeps its tree.
- [ ] **Step 2: Change the tests that expect L3.**
  - `test_gitlab_commands.py`: `test_sync_prs_refuses` goes, with its import; `test_sync_prs_with_nothing_to_do` takes its place (a listed lane, no runs, each flag set: exit 0, nothing on stderr, no request).
  - `test_cleanup_leaves_the_worktree` becomes `test_cleanup_asks_no_other_host`: a GitLab run under a GitHub pack; a GitHub run under a GitLab pack; a `gitlab` run under a `gitlab_enterprise` pack. Its assertions stay: the tree is kept, no event, no request, no `gh` call. Correct the module docstring.
  - `test_validate_gitlab.py`: drop the `ci.keep_mergeable` row of `LATER`; Task 4's test also covers `ci.keep_mergeable` now.
- [ ] **Step 3: Run them.** pytest `test_gitlab_pr_sync_run.py test_gitlab_commands.py test_validate_gitlab.py`. Expected: FAIL with `GITLAB_NO_SYNC` and kept trees.
- [ ] **Step 4: Implement.** `run_pass` drops its refusal and that sentence of its docstring. `_candidate` replaces the two GitLab conditions with one: when the run's forge or the pack's is in `GITLAB_KINDS`, both must be equal. Delete `GITLAB_NO_SYNC` and `LATER_KEEP_MERGEABLE`, and correct the comments and docstrings that name them. The errors for `autonomy.residual_findings` and `backlog.claim_ref` stay. Remove imports that nothing uses.
- [ ] **Step 5: Run** the same files, plus `test_pr_sync.py test_worktree_cleanup.py test_azure_pr_sync_run.py`, then ruff and the `portability` gate. Expected: PASS, the last three without edits.

---

### Task 7: Token proofs, docs and version

**Depends on:** Task 5, Task 6

**Spec:** "Success criteria", Design §10, §12, "Known limit" in §2, "Security".

**Files:**
- Modify: `agentflow/tests/test_gitlab_merge_run.py`
- Modify: `docs/agentflow-playbook.md`, `docs/feature-map.md:260-265`, `ARCHITECTURES.md:331-332,363,512,616`, `CHANGELOG.md`, `pyproject.toml:7`, `agentflow/pack.py:27`

**Interfaces:**
- Consumes: everything above. Produces nothing new.

- [ ] **Step 1: Write the proofs** in `test_gitlab_merge_run.py`
  - `test_a_merging_run_leaks_no_token`: `assert_no_token` of `test_gitlab_run.py` holds after a run that was refused once with a 401 whose body repeats the token, then approved and merged.
  - `test_a_merging_run_stays_in_its_project`: every request path is `/api/v4/user`, this project or below it, though the MR's `web_url` names another host.
  - `test_nothing_from_a_reply_is_shown`: `settings["merge_method"] = "SECRET-WORDS"`, and a 405 with that text as its message. It is in no event and no stop.
- [ ] **Step 2: Run them.** pytest `test_gitlab_merge_run.py`. Expected: PASS. A failure is a bug in an earlier task: fix it there.
- [ ] **Step 3: Update the docs**
  - **Playbook §8 "Auto-merge":** rows for `project_settings` and `merge_train` in the reasons table, and a paragraph "On GitLab" after "On Azure Repos": the merge call pinned to the pushed commit; the settings table of Design §2; an MR set to squash is left with `merge` or `rebase`; servers below 15.6 never merge; a branch rule's own squash option isn't checked (D5). Then the revert rate: an MR a person squashed under GitLab's default template (`%{title}`) isn't found, so the lane may stay at `revert_rate`. The remedy is a squash commit template whose subject is `%{title} (%{local_reference})`: `%{local_reference}` prints `!123`, while `%{reference}` prints the whole project path and isn't matched. (Read on 2026-12-25 in GitLab's "Commit message templates" page.) Say that none of this was tried on a real GitLab.
  - **Playbook §8 "Keeping ready PRs mergeable" and "Worktree cleanup after merge":** they cover GitLab; a run whose forge isn't the pack's keeps its tree.
  - **Playbook §12:** a row for `merge_failed` with the 401 text (the role, in the protected branch settings) and one for a timed-out merge ("may still finish it": look at the MR before you approve). In the rows at :732 and "GitLab runs: the pack lines" (:749), drop "leave `ci.auto_merge` and `ci.keep_mergeable` empty" and "Merging … come later".
  - **Playbook §14:** `ci.auto_merge`, `ci.merge_method`, `ci.keep_mergeable`, `gitlab.enabled` and `gitlab_enterprise.enabled`.
  - **Feature map**, entry `gitlab` (the id stays): merging for a listed lane, `sync-prs`, cleanup, the ninth doctor row, a code link to `gitlab_merge.py`. Only issues come later.
  - **`ARCHITECTURES.md`:** `gitlab_merge.py` in the module map, "merging is refused" goes, `_settled_on_gitlab`, the ship step and the cleanup on GitLab. `CLAUDE.md` doesn't change: no seam rule does.
  - `docs/plans/` and the specs of issues 279–281 are records: leave them. `agentflow-gitlab.md` was updated with the spec.
- [ ] **Step 4: Changelog and version.** Under `## [Unreleased]`:
  - Added: auto-merge on GitLab for a lane `ci.auto_merge` lists, pinned to the pushed commit; `sync-prs`, worktree cleanup and the merged conditions on GitLab; the skip reasons `project_settings` and `merge_train`; `doctor`'s `gitlab merge settings` row.
  - Changed: `validate` accepts `ci.auto_merge` and `ci.keep_mergeable` on a GitLab forge.

  Then follow `CLAUDE.md` "Changelog and versions": the next free number, at least **3.113**, in `pyproject.toml` and `pack.py`. Check `git show origin/main:pyproject.toml` first.
- [ ] **Step 5: Run the final checks.** The files of the third command have no edit: `git diff --stat 63c50809 --` with them prints nothing.

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitlab_merge.py agentflow/tests/test_gitlab_merge_run.py agentflow/tests/test_gitlab_pr_sync_run.py agentflow/tests/test_gitlab_commands.py agentflow/tests/test_forge_gitlab.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitlab_run.py agentflow/tests/test_gitlab_ci_run.py agentflow/tests/test_validate_gitlab.py agentflow/tests/test_doctor_gitlab.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_auto_merge.py agentflow/tests/test_azure_merge_run.py agentflow/tests/test_azure_pr_sync_run.py agentflow/tests/test_pr_sync.py agentflow/tests/test_worktree_cleanup.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_host_seams.py agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .                               # All checks passed!
bin/agentflow validate                                # 0 warnings
grep -rnE "GITLAB_NO_MERGE|GITLAB_NO_SYNC|LATER_AUTO_MERGE|LATER_KEEP_MERGEABLE" agentflow  # nothing
git diff --stat 63c50809 -- agentflow/tests/fixtures  # empty
git diff --numstat 63c50809                           # no file over 1,000 lines grew, none crossed it
```

- [ ] **Step 6: Name what is left for a person** in the step's result summary, for the PR's description: the security paths for `overlays.security.when_paths` (spec "For a person to do"), and that none of the five checks by hand was run, so auto-merge on GitLab rests on the fake server's tests.
