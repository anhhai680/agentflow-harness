# Spec: GitLab L4: auto-merge the merge request, `sync-prs` and worktree cleanup — V1

Status: proposed

**Depends on:** issue-281

Module `issue-282`, from GitHub issue #282. It is slice **L4** of the approved [`agentflow-gitlab.md`](agentflow-gitlab.md)
("the GitLab spec": §4 "Merging", §8, D14, D17). That spec settles what is built. This one settles how L4 fits the code at
`ea81d6e7`, where the line numbers come from. D1–D7 are the answers to the seven idea questions, D8–D13 were taken as
settled with them, and D14–D25 are derived from the issue, the GitLab spec and the code.

In short:

- A run of a lane that `ci.auto_merge` lists merges its own GitLab merge request (MR) once the pipeline passed, pinned to
  the commit the runner pushed.
- When the project's settings don't fit, or it uses merge trains, the run still ends `done`, with the MR ready and the
  reason recorded.
- When the settings fit and GitLab still refuses, the run stops as `merge_failed`, as on GitHub and Azure.
- `sync-prs`, worktree cleanup and the "is it merged?" conditions work on GitLab.
- `doctor` gains the `gitlab merge settings` row.
- Nothing merges unless a pack lists a lane. Issues (L5) are still refused.

**One question is open (Q1):** GitLab ignores `squash: false`, which the approved table relies on.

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
     so the call can turn a squash on, never off (Q1).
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

`_auto_merge` catches it before `HostError` and calls `_merge_skip(key, exc.reason, str(exc))`. Only the GitLab forge raises
it. `Forge.merge` keeps its signature.

**C2. `auto_merge.SKIP_REASONS` gains `project_settings` and `merge_train`.** The signals, the scorecard and the Metrics tab
count reasons by name, so they need no change.

**C3. `GitLabForge.merge(wt, url, sha, method, title, number, trailer, *, transition=False)`.** `transition` is ignored, as
on GitHub. Bad input is a `ValueError` before any request, as on Azure. It returns only when GitLab says `merged`.

| Raises | When |
|---|---|
| `MergeSkipped("merge_train", …)` | the project uses merge trains |
| `MergeSkipped("project_settings", …)` | the settings don't fit `method`; the detail names the setting and its value |
| `MergeSkipped("unknown", …)` | the settings can't be read, or have a wrong shape |
| `MergeSkipped("closed", "MERGED" or "CLOSED")` | a person merged or closed the MR in the meantime |
| `MergeTimeout(…, cancelled=False)` | GitLab accepted the merge and it wasn't `merged` within `ci.timeout_min`. There is nothing to withdraw |
| another `HostError` | any other refusal or failure |

**C4. The rules, in a new pure module `gitlab_merge.py`:**

```python
class Misfit(NamedTuple):
    reason: str  # "project_settings", "merge_train" or "unknown"
    detail: str

def settings_misfit(project: object, method: str) -> Misfit | None: ...
def squash_misfit(mr: object, method: str) -> Misfit | None: ...            # Q1
def merge_fields(project: Mapping, method: str, message: str) -> dict[str, str]: ...
```

None of them raises. `doctor` uses the first one, so it and the runner can't disagree.

**C5. `merged_branches(wt, limit)` and `branch_merged(wt, branch)`** read `GET merge_requests` with `state=merged` and
`target_branch=<project.fork_from>` (D6). A row counts only when its `source_project_id` equals its `target_project_id`; a
missing or null id doesn't count.

- `merged_branches` reads the most recently updated ones first, 100 a page, up to `limit` and never more than 200. It reads
  pages itself, because `gitlab_http.pages` fails on a project with more than ten.
- `branch_merged` also sends `source_branch`, and compares the name in the reply. A name that isn't a plain branch name is
  False, with no request.
- A failed read, or a reply that is no list, is a `HostError`. The condition is then unknown, with that text as its reason.

**C6. Removed:** `integrations.GITLAB_NO_MERGE` and `GITLAB_NO_SYNC`, and `config_validate_gitlab`'s `LATER_AUTO_MERGE` and
`LATER_KEEP_MERGEABLE`. The errors for `autonomy.residual_findings` and `backlog.claim_ref` stay until L5.

### Contracts this module needs

`gitlab_http.get` and `send`, `gitlab_text.safe`, `gitlab_checks.merge_state`, and `ci_gitlab_lane.host_name`, all as they
are. `send` takes no plain `str` but a branch name, so the sha and the messages go through `gitlab_text.safe`. That leaves a
40-hex sha unchanged.

## Design

### 1. The order of a merge

The existing steps come first, unchanged: CI evidence for the pushed commit, `auto_merge.eligibility`, the merge state,
`pre_merge`, the head check, and the check for a pause or a cancel. Then `merge`:

1. Reads the MR. It must be open and its `sha` must be the pushed one. A moved head is a `HostError`, which `_merge_refused`
   already turns into `auto_merge_refused` and a `head_moved` skip.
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

**The MR's own squash choice (Q1, written for its recommended answer).** For `merge` and `rebase` the MR's `squash_on_merge`
must be `false`. If it is `true`, the result is `project_settings`, with a detail that says the MR is set to squash. A reply
without that field is read by `squash`; with neither a boolean, the result is `unknown`.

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
| 2xx, `state: merged` | done |
| 2xx, any other state | reads the MR every `ci.poll_s` seconds until it is `merged`, for at most `ci.timeout_min` minutes. A failed read counts as "not yet". A closed MR or a moved head ends the wait |
| a 5xx, or the connection failed | nobody knows whether it merged. Reads the MR once: `merged` is done, `locked` goes on as above, anything else is refused. The merge call isn't sent again |
| any other error | refused |

**Refused (D2).** Before it gives up, `merge` reads the MR and the project again:

| It finds | Result |
|---|---|
| the MR merged or closed | `MergeSkipped("closed", …)`; when merged, the run's claim is released |
| another head | the `head_moved` skip |
| a misfit of §2 | that skip |
| none of these | a `HostError`, so a `merge_failed` stop |

The text of that stop names the likely cause:

| Status | Text |
|---|---|
| 401, and the MR could be read again | GitLab doesn't let this token merge into `<fork_from>`. Give its role permission to merge there in the project's protected branch settings. |
| 405, 422 | GitLab says this merge request can't be merged now. |
| anything else | the client's fixed text, as today |

GitLab's own words are never copied. An approval of the stop waits for CI once more and tries once more, as today.

### 5. Waiting for GitLab's merge state

- **`PENDING`** (GitLab still sees a running pipeline) is read again every `ci.poll_s` seconds for at most `ci.timeout_min`
  minutes, as on Azure (D3). Then the run stops as `ci_failed`: "CI did not settle within `<n>` minutes: GitLab still reports
  a running pipeline for `<sha>`."
- The wait ends at once when the MR's head is no longer the pushed commit, so a person's push is a `head_moved` skip and not
  a stop. A pause or a cancel ends it too.
- **`UNKNOWN`** keeps today's few short tries, then is an `unknown` skip. That is how a server below 15.6 never merges (D11):
  there, only a conflict gives another state.
- **`FAILING`** goes back to the CI watch. If the watch then finds nothing failed for the same commit, the run stops as
  `blocked`.
- **`BLOCKED`** (an approval or an open thread is missing) is a `blocked` skip.
- **`DIRTY`**, or a target that moved on, goes through the existing sync and CI again.

### 6. Texts

On a GitLab forge each of these names GitLab (`host_name`): "merge state could not be read", the two `blocked` and
`ci_failed` texts of §5, and the merge timeout: "`<url>` did not complete within `<n>` minutes: GitLab may still finish it."
The dry run's line for the `ci` step (`flow_control.py:940`) names no `gh` command there. The GitHub and Azure texts stay
exactly as they are.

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
| turns squash on for new MRs (`default_on`), with `merge` or `rebase` | warns that its MRs are set to squash, so they are left for a person (Q1) |
| can't be read | warns with the client's text, or "couldn't read the merge settings" |

It can't see whether the token may merge into the target. That shows as the 401 of §4.

### 10. The revert-rate door on GitLab

The door is unchanged: a lane needs 20 settled merged MRs before anything merges. The rate reads git only. It finds an MR a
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
- `agentflow-gitlab.md`: D37–D43 and the L4 checks by hand (done with this draft). If Q1's answer changes the merge table, the
  table is edited then.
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
- [ ] An MR that GitLab would squash is not merged with `ci.merge_method: merge` or `rebase` (Q1).
- [ ] The commits of each method carry the messages of Design §3, both of them for a squash in a merge-commit project.
- [ ] A 401 on the merge call stops the run as `merge_failed` with a text about the branch, not the token. A 405 and a 422
      stop it too. Settings that changed in the meantime are a skip.
- [ ] A 5xx after which the MR is `merged` ends as merged, with one merge call.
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
| D24 | The revert rate isn't changed for GitLab. | The issue keeps every door as it is, and a missed MR only delays merging. |
| D25 | The fake server ignores `squash: false`. | A fake that obeyed it would hide Q1. |

## Open Questions

- **Q1 — What if GitLab would squash an MR that `ci.merge_method` says not to squash?** The approved table sends
  `squash: false` for `merge` and `rebase`, and lets them run unless the project *requires* squash. But GitLab's handler
  ignores `squash: false` (Assumption 3). When squash is on for the MR, because the project turns it on by default or a
  person ticked it, the merge would squash anyway. That can't be undone on the target branch. This narrows the approved
  table, so a person should decide.
  - **A (recommended).** Leave the MR ready, with `project_settings` and a detail that says it is set to squash. No new write,
    and a person's tick is respected. The cost: with `merge` or `rebase`, a project that turns squash on by default never
    auto-merges until that setting or `ci.merge_method` changes. `doctor` says so beforehand.
  - **B.** Turn squash off on the MR with one more `PUT` right before the merge. More projects merge, but it is a new write to
    GitLab, and it overrides a person's tick.
  - **C.** Set squash to match `ci.merge_method` when the run opens the draft MR, and skip as in A if it has changed since.
    Projects with the default on work, and a person's later tick is respected. It changes how every GitLab MR is opened.

## Next step

After Q1 is answered and a person has approved this spec: `api-and-interface-design` for the contracts, then `writing-plans`
with `security-and-hardening` (lane: feature).
