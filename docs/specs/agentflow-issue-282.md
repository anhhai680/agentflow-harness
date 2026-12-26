# Spec: GitLab L4: auto-merge the merge request, `sync-prs` and worktree cleanup — V1

Status: proposed

**Depends on:** issue-281

Module `issue-282`, from GitHub issue #282. It is slice **L4** of the approved [`agentflow-gitlab.md`](agentflow-gitlab.md)
("the GitLab spec": §4 "Merging", §8, D14, D17). That spec settles what is built. This one settles how L4 fits the code at
`ea81d6e7`, where the line numbers come from. D1–D7 are the answers to the seven idea questions, D8–D13 were taken as
settled with them, D14–D25 are derived from the issue, the GitLab spec and the code, D26–D31 come from the API review, and
D32 answers the one question this draft left open.

In short:

- A run of a lane that `ci.auto_merge` lists merges its own GitLab merge request (MR) once the pipeline passed, pinned to
  the commit the runner pushed.
- When the project's settings don't fit, or it uses merge trains, the run still ends `done`, with the MR ready and the
  reason recorded.
- When the settings fit and GitLab still refuses, the run stops as `merge_failed`, as on GitHub and Azure.
- `sync-prs`, worktree cleanup and the "is it merged?" conditions work on GitLab.
- `doctor` gains the `gitlab merge settings` row.
- With `ci.merge_method: merge` or `rebase`, an MR that GitLab would squash is left ready for a person, because GitLab
  ignores `squash: false` (D32).
- Nothing merges unless a pack lists a lane. Issues (L5) are still refused.

## Objective

**The problem.** Since L3 a GitLab run ends with a ready MR whose pipeline passed. A person has to merge every one, even for
a lane whose merges have proven safe. A ready MR that starts to conflict stays that way, a merged run's worktree is never
removed, and a module that depends on a merged one is never seen as unblocked.

**Who benefits:** a developer whose code is on `gitlab.com` or a self-managed GitLab, who gets what a GitHub or Azure Repos
user already has.

**What "done" means:** on the fake server, for `gitlab.com` and for an Enterprise host, a listed lane's run merges its MR at
the pushed commit, and each project whose settings don't fit ends with a ready MR and a recorded reason.

## Assumptions

1. L3 is merged, with its contracts C1–C12 ([`agentflow-issue-281.md`](agentflow-issue-281.md)).
2. **Nothing here was tried on a real GitLab** (D7). See "Checks by hand".
3. These facts were read on 2026-12-25 in GitLab's public docs, or in the merge handler of its public source
   (`lib/api/merge_requests.rb`, `master`):
   - a refused merge is a 401 (the user may not merge into the target), 405 (the MR can't be merged), 409 (`sha` isn't the
     head) or 422 (the branch can't be merged);
   - a project's `merge_method` is `merge`, `rebase_merge` (semi-linear) or `ff`;
   - a merged MR's list can be ordered by `merged_at` only from 17.2 on;
   - `locked` is a short state an MR passes through while it merges;
   - **`squash: false` is ignored.** The handler reads `merge_request.update(squash: params[:squash]) if params[:squash]`,
     so the call can turn a squash on, never off (D32).
4. These are not in the docs we could read. None has to be true for the code to be safe:

| Assumed | If it is wrong |
|---|---|
| A project without merge trains may leave `merge_trains_enabled` out | D1's risk: a Premium project that hides the field from the token could have its train bypassed |
| The merge is finished when the call returns | the runner polls until `merged` |
| `squash_on_merge` says whether GitLab will squash this MR | the commit has another shape than `ci.merge_method` asks for |
| A 401 on the merge call means "not allowed", not "bad token" | the MR is read again with the same token before the text blames the role |

## What changes

| On a GitLab forge | Today (L3) | After L4 |
|---|---|---|
| `ci.auto_merge` | a `validate` error; never merges | works, behind every existing merge door |
| `ci.keep_mergeable` | a `validate` error; `sync-prs` exits 2 | `sync-prs` works |
| A merged run's worktree | kept forever | removed, as `project.cleanup_worktree_on_merge` says |
| `modules_done`, `branch_merged` | unknown | answered from GitLab |
| `doctor` | eight GitLab rows | a ninth, `gitlab merge settings`, when `ci.auto_merge` lists a lane |

Nothing changes for GitHub, GitHub Enterprise or Azure. The `explain` golden files stay as they are, and there is no new
config key.

## Contracts

### Contracts this module provides

**C1. `forge.MergeSkipped(HostError)`: "not merged, and nobody has to act".** `merge` raises it, and the run doesn't stop:

```python
class MergeSkipped(HostError):
    """The host was not asked to merge, or refused, for a reason that leaves the pull request ready for a person.
    `reason` is one of `auto_merge.SKIP_REASONS`; the message is the skip's detail."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
```

- `_auto_merge` catches it before `HostError` and calls `_merge_skip(key, exc.reason, str(exc))`. For the reason `closed`
  with the detail `MERGED` it first calls `claim_sync.release_merged`, as the pre-merge table's `closed` row does.
- Only the GitLab forge raises it. `Forge.merge` keeps its signature, and its docstring names the new exception.
- `MergeTimeout` keeps its shape. `cancelled=False` now also covers a host that has no call to withdraw a merge.

**C2. `auto_merge.SKIP_REASONS` gains `project_settings` and `merge_train`**, right after `head_moved`. They don't go at the
end: `test_auto_merge.py`, which must pass without edits, pins the last four. The signals, the scorecard and the Metrics tab
count reasons by name, so they need no change. No event or event field is new:

| Event on a GitLab forge | Fields |
|---|---|
| `auto_merge_skipped` | `key`, `reason`, `detail`, as today |
| `auto_merge_refused` | `key`, `head`, as today, when the head moved |
| `merge_cancelled` | `key`, `url`, `sha`, `cancelled: false`, for every `MergeTimeout`, as `_merge_refused` writes it today |
| `merge_requested` | never written (D20) |

**C3. `GitLabForge.merge(wt, url, sha, method, title, number, trailer, *, transition=False) -> None`.** `transition` is
ignored, as on GitHub. It returns only when GitLab says `merged`. These are a `ValueError` before any token read or request,
as on Azure: an unknown `method`, a `sha` that isn't 40 hex characters, a `number` that isn't a positive integer, and a
`title` or `trailer` that isn't text. A URL of another project is `HostError(OTHER_PROJECT_URL)`, also before the token.

| Raises | When |
|---|---|
| `MergeSkipped("merge_train", …)` | the project uses merge trains |
| `MergeSkipped("project_settings", …)` | the settings don't fit `method`; the detail names the setting and its value |
| `MergeSkipped("unknown", …)` | before the merge call only: the project can't be read ("the project's settings could not be read: " and the client's text), or a setting has a wrong shape |
| `MergeSkipped("closed", "MERGED" or "CLOSED")` | a person merged or closed the MR in the meantime |
| `MergeTimeout(…, cancelled=False)` | the MR wasn't `merged` within `ci.timeout_min` after GitLab accepted the merge, or stayed `locked` that long. There is nothing to withdraw |
| another `HostError` | any other refusal or failure, a head other than `sha` among them. Its text is one of Design §4 |

The merge call's own error is caught inside the token's session, so its 401 doesn't drop the token from the cache:
the reads that follow show whether the token still works.

**C4. The rules, in a new pure module `gitlab_merge.py`:**

```python
class Misfit(NamedTuple):
    reason: str  # "project_settings", "merge_train" or "unknown"
    detail: str

def settings_misfit(project: object, method: str) -> Misfit | None: ...
def squash_misfit(mr: object, method: str) -> Misfit | None: ...            # D32
def merge_message(title: str, number: int, trailer: str) -> str: ...
def merge_body(project: Mapping[str, object], method: str, sha: str, message: str) -> dict[str, Safe | bool]: ...
def plain_branch(name: object) -> bool: ...
```

- None of them raises. `None` from the first two means "it fits". `doctor` uses `settings_misfit`, so it and the runner can't
  disagree. Their `method` is one of `auto_merge.MERGE_METHODS`; `validate` and C3 refuse any other, and here it is an
  `unknown` misfit that says "`ci.merge_method` is not a method agentflow knows".
- `merge_body` is the whole body of Design §3, ready for `gitlab_http.send`: the sha in lower case and each message as
  `gitlab_text.Safe`, the rest `bool`. It is called only with a project and a method that fit.
- `merge_message` puts the title on one line (each run of whitespace becomes one space). An empty trailer leaves out the
  blank line too.
- `plain_branch` holds the rule of `forge_azure._BRANCH`: 1 to 250 of `A-Za-z0-9._/-`, within git's ref rules, with no
  leading `-`. The Azure module can't be imported on GitLab, and it isn't changed.

The details. `<field>` and `<value>` are a setting and a value from GitLab's documented list, so no other text of a reply is
shown:

| `reason` | `detail` |
|---|---|
| `merge_train` | the project uses merge trains (`merge_trains_enabled: true`) |
| `project_settings` | the project's `<field>` is `<value>`, which `ci.merge_method: <method>` can't use |
| `project_settings`, from `squash_misfit` | GitLab would squash this merge request, which `ci.merge_method: <method>` doesn't ask for |
| `unknown` | the project's `<field>` is missing or has a value agentflow doesn't know |
| `unknown`, for a reply that is no object | GitLab's reply holds no project settings |
| `unknown`, from `squash_misfit` | GitLab doesn't say whether it would squash this merge request |

When both `merge_method` and `squash_option` don't hold, `merge_method` is named.

**C5. `merged_branches(wt, limit) -> set[str]` and `branch_merged(wt, branch) -> bool`** read `GET merge_requests` with
`state=merged`, `target_branch=<project.fork_from>` (D6), `order_by=updated_at`, `sort=desc` and `per_page=100`. A row counts
only when its `source_project_id` equals its `target_project_id`, both positive integers, and its `source_branch` is a
`plain_branch`. Any other row is left out, without an error.

- `merged_branches` looks at the first `limit` rows, at least 1 and at most 200, whether they count or not. It asks for
  `page=1` and, only when that page was full and more rows are wanted, `page=2`. It uses `gitlab_http.get`, because
  `gitlab_http.pages` fails on a project with more than ten pages.
- `branch_merged` also sends `source_branch`, reads one page, and compares the name in the reply. A name that isn't a
  `plain_branch` is False, with no token read or request.
- A failed read, or a reply that is no list, is a `HostError`. The condition is then unknown, with that text as its reason.

**C6. Removed:** `integrations.GITLAB_NO_MERGE` and `GITLAB_NO_SYNC`, and `config_validate_gitlab`'s `LATER_AUTO_MERGE` and
`LATER_KEEP_MERGEABLE`. The errors for `autonomy.residual_findings` and `backlog.claim_ref` stay until L5.

**C7. The doctor row `gitlab merge settings`**: `doctor_gitlab.gitlab_merge_row(cfg: Config, conn: GitLabConnection,
token: str, project: str) -> Check`. `gitlab_checks` puts it between `gitlab git auth` and `gitlab ci config`, only when
`ci.auto_merge` lists a lane. It never fails, only `ok` or `warn` (Design §9).

**C8. What `ci_gitlab_lane.py` gives `ci_lane.py`.** The mixin gains one method, and the module four texts:

```python
def _settled_on_gitlab(self, key: str, url: str) -> MergeState | None: ...   # on CIGitLabLane
```

`_settled_state` returns its answer on a GitLab forge. It is the wait of Design §5: the state to decide on, or `None` when
the `ci_failed` stop is raised or the run was paused or cancelled meanwhile. It raises `HostError` when the state can't be
read. The texts are in Design §6.

**What this changes in earlier contracts:**

| Earlier | Now |
|---|---|
| L2 (`agentflow-issue-280.md`), C4's row for `merge`, `merged_branches` and `branch_merged` | C3 and C5 here |
| L2's C6 texts `GITLAB_NO_MERGE` and `GITLAB_NO_SYNC`, and what printed them | deleted (C6 here) |
| L2's C8 errors for `ci.auto_merge` and `ci.keep_mergeable` | gone; the other two stay |
| L3 (`agentflow-issue-281.md`), Design §9: a listed lane still ends at "ready" | it goes on to the merge |

No other spec's "Contracts this module needs" names `issue-282` (checked 2026-12-25). L5–L7 have no spec yet.

### Contracts this module needs

- From L1–L3, all as they are: `gitlab_http.get` and `send`; `gitlab_text.safe` and `Safe`; `gitlab_checks.merge_state`;
  `ci_gitlab_lane.host_name`; `forge_gitlab`'s URL check, project path, token session and MR read. `send` takes no plain
  `str` but a branch name, so the sha goes through `safe` too, which leaves 40 hex characters unchanged.
- From the engine: `claim_sync.release_merged`; `ci_lane`'s `_merge_skip`, `_merge_refused` and `_merge_state`.
- From GitLab, REST v4 on the run's own project:

| Request | For | Read from the reply |
|---|---|---|
| `GET merge_requests/:iid` | the state and the head, before, during and after the merge | `iid`, `state`, `sha`, `squash_on_merge`, `squash` |
| `GET projects/:id` | whether the settings fit, for the runner and `doctor` | `merge_method`, `squash_option`, `merge_trains_enabled` |
| `PUT merge_requests/:iid/merge` | the merge; the only write L4 adds | `iid`, `state` |
| `GET merge_requests`, with C5's query | which branches are merged | `source_branch`, `source_project_id`, `target_project_id` |

On an MR read, a wrong `iid`, a `state` that isn't one of GitLab's four, or a `sha` that isn't 40 hex characters is a wrong
shape, so a failed read. The settings follow Design §2, and the merge call's reply follows Design §4.

## Design

### 1. The order of a merge

The existing steps come first, unchanged: CI evidence for the pushed commit, `auto_merge.eligibility`, the merge state,
`pre_merge`, the head check, and the check for a pause or a cancel. Then `merge`:

1. Reads the MR. It must be `opened` and its `sha` must be the pushed one. Merged or closed is the `closed` skip, and
   `locked` is waited out (§4). A moved head is a `HostError`, which `_merge_refused` already turns into
   `auto_merge_refused` and a `head_moved` skip.
2. Reads the project and applies §2. A misfit is a `MergeSkipped`, and no merge is requested.
3. Sends `PUT merge_requests/:iid/merge` with the fields of §3.
4. Reads the answer (§4), then polls if it has to.

`run_ci` stops excluding GitLab at line 133. A lane that isn't listed still ends at "ready".

### 2. Do the settings fit?

The first row that holds decides:

| The project's reply | Result |
|---|---|
| `merge_trains_enabled` is `true` | `merge_train` |
| `merge_method` or `squash_option` is missing or not a value we know | `unknown` |
| `merge_trains_enabled` is there and isn't `true` or `false` | `unknown` |
| `merge_trains_enabled` is missing | no merge train (D1); go on |
| the method's row below doesn't hold | `project_settings` |

| `ci.merge_method` | `merge_method` must be | `squash_option` must not be |
|---|---|---|
| `merge` | `merge` or `rebase_merge` | `always` |
| `squash` | any | `never` |
| `rebase` | `ff` | `always` |

**The MR's own squash choice (D32).** For `merge` and `rebase` the MR's `squash_on_merge`
must be `false`. If it is `true`, the result is `project_settings`, with a detail that says the MR is set to squash. Only a
reply without that field is read by `squash`. If the field that is read isn't a boolean, or neither is there, the result is
`unknown`. For `squash` the MR's choice isn't read, because `squash: true` is obeyed.

**Known limit (D5).** On Premium and Ultimate a branch rule can set its own squash option. Only the project's is checked. On
such a branch GitLab may refuse the merge (§4) or squash differently from `ci.merge_method`. The playbook says so.

### 3. What is sent

| Field | Value |
|---|---|
| `sha` | the pushed commit, always |
| `should_remove_source_branch` | `false`; the runner deletes the branch itself, after its own check |
| `squash` | `true` for `squash`, else `false` |
| `merge_commit_message` | for `merge`, and for `squash` when the project's method is `merge` or `rebase_merge` |
| `squash_commit_message` | for `squash` |

- A message is `<MR title> (!N)`, a blank line and the commit trailer (D4). `rebase` creates no commit, so it sends none.
  This overrides the project's own templates.
- Never sent: `auto_merge`, `merge_when_pipeline_succeeds`, or any field that skips a merge train. The rebase endpoint is
  never called.

### 4. GitLab's answer

| Answer | What the runner does |
|---|---|
| 2xx, `state: merged` for this `iid` | done |
| 2xx, any other JSON reply or an empty one | waits `ci.poll_s` seconds and reads the MR, again and again until it is `merged`, for at most `ci.timeout_min` minutes. A failed read counts as "not yet". `merged` is looked at first; then a closed MR is the `closed` skip and a moved head a `HostError` |
| unclear: the error kind `server` or `network`, or `refused` without a status (a 2xx whose body can't be used) | nobody knows whether it merged. Reads the MR once: `merged` is done, `locked` goes on as above, anything else, a failed read too, is refused. The merge call isn't sent again |
| any other error | refused |

The client's own second try after a 429 stays: GitLab turned the first one away without acting on it.

**Refused (D2).** Before it gives up, `merge` reads the MR and then the project once more. The first row that holds decides:

| It finds | Result |
|---|---|
| the MR merged or closed | `MergeSkipped("closed", …)`; when merged, the run's claim is released |
| another head | the `head_moved` skip |
| a `project_settings` or `merge_train` misfit of §2 | that skip |
| none of these, an `unknown` misfit or a failed read too | a `HostError`, so a `merge_failed` stop |

**`locked` is never a final answer.** When step 1 of §1 or the read after a refusal shows it, GitLab is already merging. No
merge call is sent; the MR is read every `ci.poll_s` seconds until it shows another state, which is then judged there. After
`ci.timeout_min` minutes it is a `MergeTimeout`.

The text of the `HostError`, which the `merge_failed` stop shows, names the likely cause:

| Cause | Text |
|---|---|
| another head (shown only if the head can't be read again) | The merge request's head is no longer the commit agentflow pushed. |
| the MR can't be read before the call | the client's fixed text |
| 401, and the MR could be read again | GitLab doesn't let this token merge into `<fork_from>`. Give its role permission to merge there in the project's protected branch settings. |
| 405, 422 | GitLab says this merge request can't be merged now. |
| anything else | the merge call's own fixed text from the client, as today |

GitLab's own words are never copied. An approval of the stop waits for CI once more and tries once more, as today.

### 5. Waiting for GitLab's merge state

- **`PENDING`** (GitLab still sees a running pipeline) is read again every `ci.poll_s` seconds for at most `ci.timeout_min`
  minutes, as on Azure (D3). Then the run stops as `ci_failed`, with the text of §6.
- The wait ends at once when the MR's head is no longer the pushed commit, so a person's push is a `head_moved` skip and not
  a stop. A pause or a cancel ends it too.
- **`UNKNOWN`** keeps today's few short tries, then is an `unknown` skip. That is how a server below 15.6 never merges (D11):
  there, only a conflict gives another state.
- **`FAILING`** goes back to the CI watch. If the watch then finds nothing failed for the same commit, the run stops as
  `blocked`.
- **`BLOCKED`** (an approval or an open thread is missing) is a `blocked` skip.
- **`DIRTY`**, or a target that moved on, goes through the existing sync and CI again.

### 6. Texts

On a GitLab forge these four texts are used. `<host>` is `host_name`, so `GitLab` or `GitLab Enterprise`, and `<sha>` is the
first 12 characters:

| Where | Text |
|---|---|
| the `unknown` skip's detail | `<host>`'s merge state could not be read: `<error>` |
| the `ci_failed` stop of §5 | CI did not settle within `<n>` minutes: `<host>` still reports a running pipeline for `<sha>`. |
| the `blocked` stop of §5 | `<host>` says the pipeline of `<sha>` failed, but the CI watch finds nothing failed. |
| the `merge_failed` stop after a `MergeTimeout` | `<url>` did not complete within `<n>` minutes: `<host>` may still finish it. |

The dry run's line for the `ci` step (`flow_control.py:940`) reads there: "watch the merge request's pipeline; fix what fails
and push; mark the merge request ready". The GitHub and Azure texts stay exactly as they are.

### 7. `sync-prs`

`run_pass` drops its refusal. The rest already works through the forge: it syncs only an MR that conflicts, only when the
head is what the runner pushed last, and watches the pipeline after the push. A manual job stops the record as
`ci_manual_job`. It never merges, whatever `ci.auto_merge` says.

### 8. Worktree cleanup

`_candidate` drops its two GitLab conditions and gains one: when the run's forge or the pack's is a GitLab one, both must be
the same. Otherwise a run from before the repository moved would have its MR's URL given to `gh`, or its pull request's to
GitLab. Such a run keeps its worktree, as today. The rules that keep a tree (dirty, not merged, commits not pushed) are
unchanged.

### 9. `doctor`

`gitlab merge settings` comes after `gitlab git auth` and before `gitlab ci config`, only when `ci.auto_merge` lists a lane.
It only warns, like the "merge method" row on GitHub, and writes nothing.

| The project | Row |
|---|---|
| fits | ok: "the project's settings fit `ci.merge_method: <method>`" |
| doesn't fit, or uses merge trains | warns with the misfit's detail. The fix names the project setting and `ci.merge_method` |
| turns squash on for new MRs (`default_on`), with `merge` or `rebase` | warns that its MRs are set to squash, so they are left for a person (D32) |
| can't be read | warns with the client's text and its usual fix |
| was read, but a setting is `unknown` (§2) | warns "couldn't read the merge settings"; the fix is to check them in the project |

The rows are tried from the bottom up: unreadable, `unknown`, a misfit, `default_on`, fits. It can't see whether the token may merge into the target. That shows as the 401 of §4.

### 10. The revert-rate door on GitLab

The door's bar is unchanged: a lane needs 20 settled merged MRs before anything merges. One rule is added (D24): GitLab's
Revert button on a commit that landed an MR writes `This reverts merge request !N` and no sha, so the revert scan reads
that line too. Without it such a revert counts as clean and the lane goes on merging. A revert whose own message was lost
(squashed under a template that keeps only the title) is still not found. The rate reads git only. It finds an MR a
person merged with a merge commit. It may not find one a person *squashed* under GitLab's default template, whose subject has
no `(!N)`; that MR counts as not merged. So such a project may stay at `revert_rate` for longer. That is safe, and the
playbook says it, with the remedy: a squash template whose subject ends in `(!N)`. The plan looks up the template variable for
the MR number in GitLab's docs; it wasn't checked for this spec.

### 11. Tests

- `fake_gitlab.py` learns the project's merge settings, merge trains, the merge call with each refusal, `locked` and slow
  merges, and `state=merged` lists with forks and pages. It ignores `squash: false`, as GitLab does. It fails the test on a
  request to the rebase endpoint, and on a merge body that has a forbidden field or no `sha`.
- **Pure rules** (`test_gitlab_merge.py`): every row of §2 and §3, and wrong shapes.
- **Whole runs** (`test_gitlab_merge_run.py`, `test_gitlab_pr_sync_run.py`): each success criterion below that names a run,
  on both kinds of host.
- **Existing tests that expect L3's behaviour change:** in `test_gitlab_commands.py` (the merged question, the refusal of
  `sync-prs`, the cleanup), `test_forge_gitlab.py::test_later_slices`, `test_validate_gitlab.py`, and the two runs that list a
  lane and never merge (`test_gitlab_run.py`, `test_gitlab_ci_run.py`).

### 12. Docs and version

- The playbook: §8 "Auto-merge" gains "On GitLab" (the settings table, the two reasons, the limits of §2 and §10); "Keeping
  ready PRs mergeable" and "Worktree cleanup after merge"; §12 (`merge_failed` with a 401, "GitLab runs: the pack lines");
  §14 (`ci.auto_merge`, `ci.merge_method`, `ci.keep_mergeable`, and the `gitlab.enabled` lines).
- `docs/feature-map.md`: the `gitlab` entry. Its id stays.
- `ARCHITECTURES.md`: the module map and the ship step.
- `agentflow-gitlab.md`: D37–D43 and the L4 checks by hand (done with this draft), and D44 with its note under the merge
  table (done with D32).
- `CHANGELOG.md`, and the next minor version in both places.

## Size limits

| File | Lines | How |
|---|---|---|
| `ci_lane.py` | 990, and may not cross 1,000 | the GitLab wait and texts live in `ci_gitlab_lane.py` (167) |
| `doctor.py` | 1327, and may not grow | nothing is needed; the row lives in `doctor_gitlab.py` (296) |
| `forge_gitlab.py` | 427 | the rules live in `gitlab_merge.py` |

No other file over 1,000 lines should need a change.

## Security

The plan and the review use `security-and-hardening` and the `security-auditor` agent **whether or not the overlay's paths
are in the pack yet**. This slice is the first that changes a GitLab target branch.

| Threat | Mitigation |
|---|---|
| A commit nobody checked is merged | `sha` is always sent, the MR's head is compared first, and CI evidence is for that sha |
| A rule of the project is bypassed | only a `CLEAN` state merges; no auto-merge flag, no train skip, no rebase call; merge trains always skip |
| A merge is reported that didn't happen, or the reverse | done only on `state: merged`; an unclear answer is read, never assumed |
| An unlisted lane merges, even with `validate` skipped | `auto_merge.listed` in `run_ci`, and again in `eligibility` |
| An MR title runs a quick action or adds text to the commit | the message is built by the runner and goes through `gitlab_text.safe`; the title is one line |
| A fork's MR marks a module as done | only MRs from the project itself, into the base branch, count |
| Another project's MR is merged | the URL is checked against `origin` before any token is read |
| A reply's text reaches a stop or the log | fixed texts; a setting is shown only when it is a known value |

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitlab_merge.py agentflow/tests/test_gitlab_merge_run.py agentflow/tests/test_gitlab_pr_sync_run.py agentflow/tests/test_gitlab_commands.py agentflow/tests/test_forge_gitlab.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitlab_run.py agentflow/tests/test_gitlab_ci_run.py agentflow/tests/test_validate_gitlab.py agentflow/tests/test_doctor_gitlab.py --import-mode=prepend -q
# must pass without edits: GitHub and Azure didn't change
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_auto_merge.py agentflow/tests/test_azure_merge_run.py agentflow/tests/test_azure_pr_sync_run.py agentflow/tests/test_pr_sync.py agentflow/tests/test_worktree_cleanup.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_host_seams.py agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .          # must print "All checks passed!"
bin/agentflow validate           # must print "0 warnings"
```

The full suite runs in CI only.

## Project structure

- **New, code** (in `agentflow/`): `gitlab_merge.py`.
- **New, tests** (in `agentflow/tests/`): `test_gitlab_merge.py`, `test_gitlab_merge_run.py`, `test_gitlab_pr_sync_run.py`.
- **Edited, code:** `forge.py`, `forge_gitlab.py`, `auto_merge.py`, `ci_lane.py`, `ci_gitlab_lane.py`, `pr_sync_run.py`,
  `worktree_cleanup_run.py`, `doctor_gitlab.py`, `config_validate_gitlab.py`, `integrations.py`, `flow_control.py`, and
  `pack.py` (the version only).
- **Edited, other:** `pyproject.toml`, the tests in Design §11 and the docs in Design §12.

## Code style

As in the engine: pure rules take and return values, an actor module does the reading, and each message is one constant.

```python
_FITS = {  # ci.merge_method: (the project's merge methods it can use, the squash option that rules it out)
    "merge": (("merge", "rebase_merge"), "always"),
    "squash": (("merge", "rebase_merge", "ff"), "never"),
    "rebase": (("ff",), "always"),
}
```

## Boundaries

- **Always:** send `sha`; read the settings right before each merge; keep every existing merge door; keep GitHub, GitHub
  Enterprise and Azure behaviour as it is.
- **Ask first:** any new write to GitLab besides the merge call; a GraphQL call; a new dependency; a change to a merge door
  or to the engine floor.
- **Never:** send `auto_merge` or `merge_when_pipeline_succeeds`; call the rebase endpoint; skip a merge train; send the
  merge call again after an unclear answer; let an agent merge; edit `.agentflow/**`, the `explain` goldens or the invariants
  baseline.

## Success criteria

- [ ] On the fake server, for `gitlab.com` and for an Enterprise host, a listed lane's run merges its MR at the pushed sha,
      records `pr_merged`, deletes the branch and ends `done`.
- [ ] A lane that `ci.auto_merge` doesn't list never sends a merge call, also when `validate` was skipped.
- [ ] No request body carries `auto_merge` or `merge_when_pipeline_succeeds`, every merge call carries `sha` and
      `should_remove_source_branch: false`, and the rebase endpoint is never called.
- [ ] A head that moved, before the call or as a 409, is never merged, and the run ends with a `head_moved` skip.
- [ ] Each row of the merge-method table merges when the project fits, and is skipped with `project_settings` when it
      doesn't. The detail names the setting.
- [ ] A project with merge trains is skipped with `merge_train`. A reply without the field merges when the method and the
      squash option are readable. A value that isn't true or false is skipped as `unknown`.
- [ ] An MR that GitLab would squash is not merged with `ci.merge_method: merge` or `rebase`: the run ends with the MR ready
      and a `project_settings` skip that says it is set to squash, and nothing is written to the MR to change that (D32).
- [ ] The commits of each method carry the messages of Design §3, both of them for a squash in a merge-commit project.
- [ ] A 401 on the merge call stops the run as `merge_failed` with a text about the branch, not the token. A 405 and a 422
      stop it too. Settings that changed in the meantime are a skip.
- [ ] A 5xx, or a 2xx with an unusable body, after which the MR is `merged` ends as merged, with one merge call.
- [ ] An MR that is `locked` before the call gets no merge call, and ends as the state that follows says.
- [ ] A merge that never finishes stops as `merge_failed`, and the text names GitLab.
- [ ] A state that stays `PENDING` stops as `ci_failed` after `ci.timeout_min`, naming GitLab. A person's push during the
      wait is a `head_moved` skip.
- [ ] On a server without `detailed_merge_status`, no run merges.
- [ ] Every existing door (security path, excluded path, revert rate, human override, conformance) skips on GitLab as on
      GitHub.
- [ ] `sync-prs` brings a conflicting MR up to date on both kinds of host and never merges it.
- [ ] A merged run's worktree is removed, whether the runner or a person merged. A run whose forge isn't the pack's keeps
      its worktree, and neither host is asked.
- [ ] An MR merged from a fork, or into another branch than `project.fork_from`, doesn't count as a merged branch. A project
      with more than 1,000 merged MRs still gets an answer.
- [ ] `doctor` shows each row of Design §9, only with `ci.auto_merge`, and sends no write.
- [ ] No GitLab run calls `gh` or imports `forge_github`. A sentinel token appears in no event, argv, log, or agent or gate
      environment.
- [ ] The GitHub, GitHub Enterprise and Azure tests of merging, `sync-prs` and cleanup pass without edits.
- [ ] `agentflow/tests/fixtures/explain/*.txt` is byte-identical, `CHANGELOG.md` has its entries, the version is bumped, no
      file over 1,000 lines has grown, `ci_lane.py` is at most 1,000 lines, and `uvx ruff@0.17.4 check .` prints
      `All checks passed!`.

## Checks by hand

**None was run** (D7). They need a scratch project; check 3 needs GitLab Premium. Until then auto-merge on GitLab rests on
the fake server's tests, and it stays off unless a pack lists a lane.

1. **The settings reply:** which of `merge_method`, `squash_option` and `merge_trains_enabled` does a Free and a Premium
   project return, for a Developer and a Maintainer token?
2. **One merge per method:** is the reply already `merged`, and do the commits carry the runner's messages?
3. **A merge-train project:** is the field `true`, and does the run skip?
4. **Squash:** does `squash: false` leave an MR's own choice as it is, and does `squash_on_merge` show the result?
5. **A token that may not merge into the target:** is the answer a 401?

## For a person to do

**The security paths are still missing from the pack.** `overlays.security.when_paths` in `.agentflow/config.yaml` holds none
of the GitLab paths (GitLab spec, D25), and a run can't edit that file. The list to add is in
[`agentflow-issue-281.md`](agentflow-issue-281.md), "For a person to do"; its `gitlab_*.py` pattern covers `gitlab_merge.py`.
This doesn't block L4.

## Out of scope (deferred)

| What | Where |
|---|---|
| Joining a merge train, approvals, reviewer assignment | not planned (GitLab spec) |
| Issue labels, closing links, claim release | L5 |
| Dashboard panels, routes and badges | L6 |
| `init`, `detect.py`, playbook §21 | L7 |
| A branch rule's own squash option | a known limit (D5); it would need another API |
| Checking that a person hasn't pointed the MR at another target branch | GitHub and Azure don't check it either; one change for all hosts |
| Finding person-squashed MRs without `(!N)` in the revert rate | on demand; it changes a rule every host shares |

## Decisions

**Answers to the idea questions** (developer, 2026-12-25)

| # | Decision |
|---|---|
| D1 | A settings reply without `merge_trains_enabled` means no merge train, but only when the merge method and the squash option are readable. `true` skips as `merge_train`; any other value that isn't `false` skips as `unknown`. |
| D2 | When the settings fit and GitLab still refuses, the run stops as `merge_failed` with the likely cause. First the MR and the settings are read again: a moved head, a mismatch or a merge train found then is a skip. |
| D3 | `PENDING` is waited out as on Azure, then stops as `ci_failed`. `UNKNOWN` keeps a few short tries, then skips. |
| D4 | The runner sends `<MR title> (!N)` and the commit trailer for every commit GitLab will create, both fields when a squash also creates a merge commit, and none for `rebase`. |
| D5 | Only the project's settings are checked. A branch rule's own squash option is a documented limit. |
| D6 | Only a merge into `project.fork_from` counts as merged, as on Azure. |
| D7 | L4 ships on the fake server's tests. The checks by hand are listed and marked as not run. |

**Taken as settled with them** (from the GitLab spec, the issue, and how GitHub and Azure work today)

| # | Decision |
|---|---|
| D8 | The merge call always sends `sha` and never an auto-merge flag. No rebase call. |
| D9 | A mismatch or a merge train finishes the run with the MR ready (GitLab spec, D14). |
| D10 | Every existing merge door applies unchanged. |
| D11 | A server below 15.6 never auto-merges (GitLab spec, D17). |
| D12 | Settings that can't be read are an `unknown` skip, and the `doctor` row only warns. |
| D13 | `sync-prs` syncs only conflicts, cleanup follows `project.cleanup_worktree_on_merge`, and the runner deletes the branch itself. |

**Derived**

| # | Decision | Why |
|---|---|---|
| D14 | The skip reaches `ci_lane` as an exception class, `MergeSkipped`, raised by `merge`. | The issue leaves this open. The check then sits right before the merge call, the protocol gains no method, and `ci_lane.py` grows by two lines. |
| D15 | The rules are a new pure module, `gitlab_merge.py`. | `doctor` and the forge share it, and `gitlab_checks.py` is about pipelines. |
| D16 | An unclear answer is settled by reading the MR, and the merge call isn't repeated. | GitLab may have merged. A stop would then ask a person about a merge that landed. |
| D17 | A merge that times out is reported as "GitLab may still finish it". | GitLab has no call to withdraw a merge that is under way. |
| D18 | The `PENDING` wait ends when the head moves. | Otherwise a person's push would turn into a `ci_failed` stop after `ci.timeout_min`. |
| D19 | An MR that a person merged or closed at the last moment is a `closed` skip, and the claim is released when it was merged. | It is what the pre-merge table does a second earlier. |
| D20 | `merge_requested` isn't recorded on GitLab. | After a restart the MR's own state says whether it merged. |
| D21 | A 401 blames the role only after the same token could read the MR again. | The client reads every 401 as a bad token. |
| D22 | Merged MRs are ordered by `updated_at`. | `merged_at` needs GitLab 17.2. |
| D23 | Cleanup needs the run's forge and the pack's to be the same when either is GitLab. | Dropping both conditions could send an MR's URL to `gh`. |
| D24 | The revert scan also reads `This reverts merge request !N`; nothing else in the revert rate changes for GitLab. | A missed MR only delays merging, but a missed revert lets the lane go on merging. Changed by this run's security review; the runner took the recommended option, not a person. |
| D25 | The fake server ignores `squash: false`. | A fake that obeyed it would hide the case D32 covers. |

**From the API review** (2026-12-25; precision that follows from the decisions above and the code, no new choice)

| # | Decision | Why |
|---|---|---|
| D26 | `project_settings` and `merge_train` go after `head_moved` in `SKIP_REASONS`. | `test_auto_merge.py` pins the last four, and it must pass without edits. |
| D27 | A 2xx whose body can't be used is an unclear answer, like a 5xx. | It extends D16: GitLab accepted the call. Read as a refusal, the run's own merge would be recorded as a person's. |
| D28 | `locked` before the call or after a refusal is waited out, and no merge call is sent. | GitLab is already merging, and `locked` is a short state (Assumption 3). |
| D29 | After a refusal, settings that can't be read leave the refusal standing. | D2 names only a moved head, a mismatch and a merge train as skips. |
| D30 | A `MergeTimeout` still writes `merge_cancelled` with `cancelled: false`. | The event says only that nothing was withdrawn, and `_merge_refused` needs no new branch. |
| D31 | The branch-name rule is written again in `gitlab_merge.py`. | An unused host's module is never imported, and Azure's code stays as it is. |

**Answer to the open question** (developer, 2026-12-25)

| # | Decision |
|---|---|
| D32 | With `ci.merge_method: merge` or `rebase`, an MR that GitLab would squash isn't merged. It is left ready, with a `project_settings` skip whose detail says it is set to squash. L4 makes no new write to GitLab for it. |

The cost, accepted: a project that turns squash on by default never auto-merges with `merge` or `rebase` until that setting
or `ci.merge_method` changes. `doctor` says so beforehand. `squash`, the default method, isn't affected.

## Open Questions

None.

## Resolved

- **Q1 — What if GitLab would squash an MR that `ci.merge_method` says not to squash?** Leave the MR for a person. GitLab
  ignores `squash: false` (Assumption 3), so the merge would squash against the pack's setting, and that can't be undone on
  the target branch (D32; Design §2 and §9; contract C4).
  - Not taken: turning squash off on the MR with a `PUT` right before the merge (a new write, and it overrides a person's
    tick), and setting squash when the run opens the draft MR (it changes how every GitLab MR is opened).

## Next step

The API review is done and no question is open. After a person has approved this spec: `writing-plans` with
`security-and-hardening` (lane: feature).
