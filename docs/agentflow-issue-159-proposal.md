# Spec: Azure Repos — complete PRs for auto-merge lanes and keep ready PRs mergeable (Azure DevOps A5) — V1

Status: proposed

**Depends on:** issue-158

Module `issue-159`, from GitHub issue #159 ("Azure Repos: complete PRs for auto-merge lanes and keep ready PRs
mergeable (Azure DevOps A5)"). It is slice **A5** of `docs/specs/agentflow-azure-devops-proposal.md` (approved
2026-12-09): §3 "Azure Repos as a forge" (the rows `pr_merge_state`, `merge`, `merged_branches`, the paragraph on
publishing re-evaluating the policies, "`sync-prs` and the worktree cleanup"), §8 "Doctor" (the "Merge method" row),
"Security" ("Merging past policy"), "Boundaries" and the Rollout row "A5". That proposal is the design; this spec
settles what A5 builds of it.

It builds on A3 (`docs/agentflow-issue-157-proposal.md`: `forge_azure.AzureForge`, `_get_pr`, `_merge_state_of`, the
URL check, the repository GUID cache) and A4 (`docs/agentflow-issue-158-proposal.md`: `azure_checks.py`,
`AzureForge.policies`, `checks`, `checks_at`, the build `parameters` proof, `ci_queue_lane.py`, the Azure `watch_ci`).

The run's idea step asked five questions (the run's `questions.md`), each answered as recommended. They are D1 to D5
under "Decisions"; the decisions this spec adds are D6 onwards. In short:

- On Azure Repos a lane in `ci.auto_merge` **completes** its ready PR with one `PATCH`: `status: completed`, pinned to
  the pushed sha by `lastMergeSourceCommit`, `bypassPolicy: false`, `deleteSourceBranch: false`,
  `transitionWorkItems: false`, never auto-complete. The runner then polls until Azure says `completed`; a refusal or
  failure is `merge_failed`, a moved head is the `head_moved` skip, exactly as on GitHub.
- Azure has no `mergeStateStatus`, so the forge **derives one from the policy evaluations** for the auto-merge: a
  failed build is `FAILING` (back into the CI watch and its fix rounds), a build still running or not yet proven for
  the pushed sha is `PENDING` (polled within `ci.timeout_min`), an unapproved reviewer-type policy is `BLOCKED` (the
  `blocked` skip: the PR stays ready for a person), and all approved is `CLEAN` (D1, D2).
- A completion still queued when the poll runs out is **cancelled** before the run stops as `merge_failed` (D3).
- `merged_branches` and `branch_merged` read Azure's completed PRs, so `conditions.py` works on Azure Repos;
  `sync-prs` and the worktree cleanup already go through `pr_merge_state` and work once `validate` lets the keys in.
- `doctor` reads the target branch's "Limit merge types" policy and names it when it forbids `ci.merge_method`.

## Objective

After A4, an Azure Repos run watches CI and marks its PR ready, but `validate` refuses `ci.auto_merge` and
`ci.keep_mergeable` there (`integrations.AZURE_AUTO_MERGE`, `AZURE_KEEP_MERGEABLE`), `AzureForge.merge`,
`merged_branches` and `branch_merged` raise `NOT_YET_MERGE`, and the `modules_done`/`branch_merged` conditions fail on
an Azure repository. A team on Azure Repos cannot let a low-risk lane land its own PR, cannot keep its ready PRs
mergeable while `main` moves, and has dependency checks that never see a merged module.

A5 gives Azure Repos what GitHub has: a listed lane's PR is completed once every policy passes **on the pushed
commit**, never past a policy, never later and unattended; `sync-prs` syncs a conflicting ready PR; the worktree
cleanup removes the tree of a merged PR; the conditions read merged PRs. This finishes the Azure Repos part (A3–A5).

**User:** a developer whose code lives in Azure Repos, with build-validation and other branch policies on the target
branch, who lists a lane in `ci.auto_merge` or `ci.keep_mergeable`; and the maintainer of the Boards slices (A6, A7),
who wires `transitionWorkItems` into the completion this slice builds.

**Success:**

- On the fake Azure server, an auto-merge lane completes its PR only after every build-validation evaluation is
  approved for the pushed sha; a head that moved is refused and recorded as `head_moved`.
- A refused, failed or timed-out completion stops the run as `merge_failed` (a timed-out one cancelled first).
- `sync-prs` syncs a conflicting ready Azure PR; the worktree cleanup removes the tree of a merged Azure PR.
- `doctor` names a merge-type policy that forbids `ci.merge_method`.
- GitHub repositories are unchanged: no `gh` argv changes, no GitHub event changes, explain golden files byte-identical.

## Assumptions

1. A4 is merged (engine `3.66`); this PR bumps to `3.67` (or past whatever `main` holds when it ships).
2. Azure DevOps REST API `7.1` (`ado_http.API_VERSION`) is the contract. The calls A5 adds, all through
   `ado_http.request`:
   - `PATCH git/repositories/{repoId}/pullrequests/{id}` with `status: completed`, `lastMergeSourceCommit`,
     `completionOptions` (section 3) — the completion; and with `status: active` and no `completionOptions` — the
     cancel (section 4);
   - `GET git/repositories/{repoId}/pullrequests?searchCriteria.status=completed&searchCriteria.targetRefName=refs/heads/{fork_from}&$top={n}`
     (`merged_branches`), and the same with `searchCriteria.sourceRefName=refs/heads/{branch}&$top=1`
     (`branch_merged`);
   - for `doctor` only: `GET policy/configurations` (A4 already reads it).
3. A completion `PATCH` whose `lastMergeSourceCommit` is not the PR's current source commit is refused by Azure
   (an HTTP 4xx, not a merge). A completion Azure accepts leaves the PR `active` with `mergeStatus: queued` until the
   merge is done, then `status: completed`; a merge Azure cannot make leaves it `active` with `mergeStatus` `conflicts`,
   `rejectedByPolicy` or `failure`. The plan confirms the exact replies, and the length limit of `mergeCommitMessage`
   (`azure_checks.MERGE_MESSAGE_MAX`), against Microsoft's reference and pins them in the fake server.
4. A `PATCH` to `status: active` on a PR whose completion is queued withdraws that completion. If the plan finds Azure
   has no such call, the cancel is recorded as not done (`cancelled: false`) and the rest of section 4 stands.
5. The "Require a merge strategy" ("Limit merge types") policy type id is `fa4e907d-c16b-4a4c-9dfa-4916e5d171ab`, and
   its `settings` carry `allowNoFastForward`, `allowSquash`, `allowRebase` and `allowRebaseMerge` (older policies:
   `useSquashMerge`). The plan confirms the id and keys against Microsoft's reference and pins them with a test.
6. Every reply is untrusted JSON (A2's caps, depth guard and redaction apply); a `sourceRefName` from a list reply is
   accepted only as `refs/heads/<name>` with a name that passes the branch-name check `gitops` uses for pushes.

## Design

### 1. The merge state from the policy evaluations (D1, D6)

`forge.Forge.pr_merge_state` gains a keyword: `pr_merge_state(wt, url, *, policies: bool = False)`. GitHub ignores it
(its `mergeStateStatus` already holds the checks). On Azure Repos:

- `policies=False` (the default, used by `sync-prs`, the worktree cleanup and `pr_sync_run`'s record) is today's one
  `GET` of the PR, with `merge_state` always `UNKNOWN` (A3's D16; `draft` carries the draft flag). No evaluation is
  read, so these callers cost and fail exactly as today.
- `policies=True` (only the auto-merge, section 2), for an `OPEN`, non-draft PR, also reads the policy evaluations
  (A4's `_policies`, unchanged in what it requests) and proves each `build` evaluation's build against the PR's head:
  the one `GET build/builds/{id}` that `_policies` already makes for an ended build evaluation also yields A4's
  `source_commit` over the build's `parameters` (so no build is read twice), and a build whose proof equals the head
  (lower-cased) is in `proven`. A build evaluation still `queued` or `running` has no build read and so is never in
  `proven`. It then sets `merge_state` from the pure rule `azure_checks.merge_state` below. A failed evaluations read
  gives `UNKNOWN`, never a raise (the PR read itself still raises as today); a failed build read is A4's `UNREAD`,
  whose evaluation is `pending` and not `proven`. For a draft or a PR that is not `OPEN`, `policies=True` reads
  nothing more and returns what `policies=False` returns.

`azure_checks.merge_state(policies, proven, mergeable) -> str` (pure, never raises; any odd input gives `UNKNOWN`) reads
only `forge.Policy`'s fields, whose `state` is one of A4's buckets (`pass`, `fail`, `pending`, `skipping`; an expired
evaluation is already `pending`, A4's `_bucket`). The first row that holds:

| Row | Policies | `merge_state` |
|---|---|---|
| 1 | a `build` or `status` evaluation (blocking or optional, as A4's D3 counts them) with `state == "fail"` | `FAILING` |
| 2 | a `build` or `status` evaluation with `state == "pending"`, or a `build` evaluation with `state == "pass"` whose `build` is `None` or not in `proven` (D7: its `parameters` do not name the head) | `PENDING` |
| 3 | a `blocking` `other` evaluation (reviewers, comment resolution, linked work items…) whose `state` is not `pass` | `BLOCKED` |
| 4 | `mergeable == "MERGEABLE"` | `CLEAN` |
| 5 | anything else (`mergeable` `CONFLICTING` or `UNKNOWN`) | `UNKNOWN` |

A `status` evaluation's `pass` counts as is: it names no build, so D7's proof applies to `build` evaluations only, and
Azure re-evaluates a status policy against the PR's latest iteration itself. `skipping` (`notApplicable`) evaluations
never block, and a non-blocking `other` evaluation never blocks. An empty `policies` (a repository with no branch
policy) goes straight to rows 4–5. `FAILING` and `PENDING` are two new words in `MergeState`'s vocabulary; only the
Azure forge gives them, so nothing GitHub sees changes.

### 2. The auto-merge on Azure Repos (`ci_lane.py`; D1, D2, D7, D8)

`auto_merge.pre_merge` gains two rows, after the two sync rows and before `BLOCKED`:

- `FAILING` → `Action("wait", "failing")`;
- `PENDING` → `Action("wait", "pending")`.

GitHub never yields either word, so its table is unchanged.

`CILane._merge_state(url, *, policies: bool = False)` gains the keyword and keeps its `UNKNOWN` re-read; it passes
`policies=True` to `pr_merge_state` only when the keyword is set **and** `self._on_azure()`, so a GitHub call is still
`pr_merge_state(wt, url)` with two arguments (and the test doubles that take `(wt, url)` keep working).
`CILane._auto_merge` reads the state through a new `_settled_state(key, url)`, which calls
`_merge_state(url, policies=True)` and, on Azure only, calls it again every `ci.poll_s` seconds while the state is
`OPEN` and `merge_state == "PENDING"`, for at most `ci.timeout_min` minutes (`time.monotonic`, measured from the first
read). Still `PENDING` at the end is the existing CI timeout stop (`ci_failed`, "CI did not settle within N minutes:
Azure's policies are still evaluating <sha>"), and `_settled_state` returns `None`. A `HostError` from any read
propagates to `_auto_merge`'s existing handler (the `unknown` skip). So `pre_merge` never sees `PENDING` from
`_auto_merge`; its `pending` row keeps the pure rule total. Then `pre_merge` decides as today, with one new branch: a
`wait` action records `auto_merge_waiting` (`key`, `sha`, `reason`) and returns `"wait"`, so `run_ci`'s loop goes back
into `watch_ci`. There a rejected build is a failed check: a fix round from its log, bounded by `ci.fix_rounds`, then
`_ready` and the merge again (D2).

Guard against a loop where the watch passes but the policies still fail (D8): before recording a new
`auto_merge_waiting`, `_auto_merge` looks at this `key`'s events since its last `hitl_approved` (the cut
`_syncs_since_approval` uses, so an approve earns one more try). If the latest `auto_merge_waiting` there has the same
`sha` and no `ci_round` of this `key` comes after it, the run stops `blocked` ("Azure's policies say a check of <sha>
failed or is still running, but the CI watch finds none") and no second `auto_merge_waiting` is recorded. A push
always changes `sha`, so "same `sha`" also covers "no push between". The head check (`state.head != sha` →
`head_moved`) comes before any of this, as today.

The order is deliberate (D7): failed builds first (a fix round can make progress), then pending ones (waiting can),
then `BLOCKED` (only a person can). So a reviewer has the whole build time to approve before the run decides to leave
the PR for a person.

`_merge_state`'s existing callers (`_auto_merge` before this change, `pr_sync_run._go`) pass no keyword, so
`pr_sync_run`'s record keeps its `policies=False` read and is unchanged.

### 3. Completing the PR (`AzureForge.merge`; D4, D5, D9)

`merge(wt, url, sha, method, title, number, trailer)` (the protocol's signature, unchanged):

1. Refuses before any request (`ValueError`, as `forge_github.merge_args` does) a method outside
   `auto_merge.MERGE_METHODS` and a `sha` that is not 40-hex; the URL check is A3's (`OTHER_REPO_URL`).
2. Sends one `PATCH .../pullrequests/{id}`:

   ```json
   {"status": "completed",
    "lastMergeSourceCommit": {"commitId": "<sha>"},
    "completionOptions": {"mergeStrategy": "<noFastForward|squash|rebase>",
                          "deleteSourceBranch": false, "bypassPolicy": false, "transitionWorkItems": false,
                          "mergeCommitMessage": "<title> (#<number>)\n\n<trailer>"}}
   ```

   `mergeStrategy` is `azure_checks.STRATEGIES[method]` (`merge` → `noFastForward`, `squash` → `squash`, `rebase` →
   `rebase`). `mergeCommitMessage` is `azure_checks.merge_message(title, number, trailer, method)`: GitHub's subject
   and body (D5; see Open Questions 2 and 4), and the key is left out when it returns `None` (`rebase`, as GitHub sets
   none there). `sha` is sent lower-cased. `autoCompleteSetBy` is never sent, and no other key is.
3. Polls the PR with A3's `_read_pr` every `ci.poll_s` seconds for at most `ci.timeout_min` minutes (both read from
   the forge's own `cfg.ci` at call time, `time.monotonic` from the accepted `PATCH`), checking each reply as
   `_merge_state_of` does (a reply that fails its checks raises, as today). In this order: `status: completed` returns
   (merged); `status: abandoned` raises; a head (`lastMergeSourceCommit.commitId`, lower-cased) other than `sha` raises;
   `mergeStatus` `conflicts`, `rejectedByPolicy` or `failure` raises; anything else (`queued`, `notSet`, `succeeded`
   while `active`) polls again. Each raise is `HostError` with section 3's fixed text naming the word (never reply
   text). What a failed poll read (`AdoError` after the `PATCH` was accepted) does is Open Question 5. Still `active`
   at the end is section 4.

A refused `PATCH` (any `AdoError`) raises `HostError`. `CILane._merge_refused` is unchanged in what it decides: it
reads the head again, a moved head is `auto_merge_refused` plus the `head_moved` skip, anything else is the
`merge_failed` stop, and an approve tries again from a fresh state read.

On Azure only, `_auto_merge` records `merge_requested` (`key`, `url`, `sha`, `method`) just before calling `merge`, so
a run's log shows a completion may be in flight even if the runner dies during the poll; a resumed run re-reads the
state, and a `MERGED` PR is the existing `closed`/`MERGED` skip that `auto_merge.merged_here` counts as merged.

After a merge, `_after_merge` runs as on GitHub: `pr_merged`, the claim release, the runner's own
`delete_remote_branch` over git (with A3's `git_auth`; Azure's `deleteSourceBranch` stays false, as GitHub's
`--delete-branch` is never used), the notification and the PR comment.

### 4. A completion still queued at the timeout (D3)

When the poll of section 3 ends with the PR still `active`, `merge` sends `PATCH .../pullrequests/{id}`
`{"status": "active"}` (no `completionOptions`) to withdraw the completion, then raises `forge.MergeTimeout`, a
`HostError` subclass carrying `cancelled: bool` (whether that `PATCH` was accepted; a refused one is `False`, never a
raise). For a `MergeTimeout`, `_merge_refused` first records `merge_cancelled` (`key`, `url`, `sha`, `cancelled`),
then runs its head re-read as for any refusal (a moved head is still `auto_merge_refused` plus the `head_moved` skip),
and otherwise stops `merge_failed` with the text "<url> did not complete within N minutes; the completion was
withdrawn" (or "<url> did not complete within N minutes, and the completion could not be withdrawn: Azure may still
complete it"). Any other `HostError` keeps today's `merge_failed` text. An approve
tries the merge again from a fresh state read: if Azure merged it after all, that read is `MERGED` and the step ends
as merged.

### 5. Merged pull requests (`merged_branches`, `branch_merged`; D10)

- `merged_branches(wt, limit) -> set[str]` (the protocol's return type): one `GET` (one page, no continuation) of
  completed PRs into `refs/heads/{fork_from}`, `$top = min(max(limit, 1), 200)`, returning the set of each
  `sourceRefName` with `refs/heads/` removed. A row whose ref is not `refs/heads/<valid name>` is left out, as is a
  row that is not an object. Raises `HostError` when the list cannot be read or its `value` is not a list (as `gh`
  does), which `conditions.py` already reports.
- `branch_merged(wt, branch)`: refuses (returns `False` with no request) a name that fails the branch check; otherwise
  one `GET` with `sourceRefName` and `$top=1`, true when a completed PR whose `sourceRefName` equals
  `refs/heads/<branch>` comes back. Raises `HostError` when the list cannot be read (the protocol's rule).

`conditions.py` needs no change (`_merged_heads` and `_branch_merged` already go through the forge). Its "gh failed:"
wording is left as is (Out of scope).

### 6. `sync-prs` and the worktree cleanup (D11)

Both already use only `pr_merge_state` (`policies=False`), pushes and git, and A3 already maps `completed` → `MERGED`,
`abandoned` → `CLOSED`, `conflicts` → `CONFLICTING`. So:

- `pr_sync.candidates` keeps reading the finished runs' logs (it lists nothing from the host, on GitHub either; see
  Open Question 1); `pr_sync.verdict` sees `draft`, `branch`, `head_moved` and `CONFLICTING` from Azure's state and
  syncs. The record's `watch_ci` watches a published PR, whose builds Azure starts on the push by itself (A4's
  Assumption 5); nothing is queued (A4's D7: only drafts).
- The worktree cleanup's `pr_merge_state` read sees `MERGED` and removes the tree under its existing checks.

What changes is that `validate` lets the keys in (section 8) and that both are tested on the fake server.

### 7. `doctor`: the merge strategy (D12)

With the forge `azure_repos` and `ci.auto_merge` non-empty, the Azure rows gain `ado merge method`: from the
`GET policy/configurations` reply (read once and shared with A4's `ado ci checks` row when both run), each enabled,
blocking merge-strategy policy (Assumption 5) whose scope names this repository (or every repository) and a `refName`
that matches `refs/heads/{fork_from}` (`exact`, or `prefix` matching it). The row is:

- `ok` "no merge strategy policy on <fork_from>: every method is allowed", or "<policy> allows <method>";
- `warn` "<policy name> on <fork_from> allows only <methods>, so completing with ci.merge_method <method> would be
  refused", fix "set `ci.merge_method` to one of them, or allow <method> in the branch policy";
- `warn` on a failed read (A4's `_ado_refusal`), as GitHub's merge-method check is a warning, never a failure.

The policy's display name is cleaned as A4 cleans names; nothing else from the reply is shown.

### 8. `validate`

`config.py` drops the `ci.auto_merge` and `ci.keep_mergeable` errors for an Azure Repos forge, and
`integrations.AZURE_AUTO_MERGE` and `AZURE_KEEP_MERGEABLE` are removed with their assertions. `ci.merge_method`'s
existing check covers Azure (the three methods map one to one). No config key is added or changed, so no Settings,
`test_config_edit.py` or playbook §14 change is owed (the four obligations do not apply). `validate` makes no network
call.

### 9. Docs, changelog, version, pack

- `CHANGELOG.md` `Added` line; `pyproject.toml` and `pack.ENGINE_VERSION` to `3.67` (the per-PR bump `CLAUDE.md` requires).
- `CLAUDE.md` (the host-seams paragraph: A5's merge, the derived merge state, `ci.auto_merge` and
  `ci.keep_mergeable` no longer refused on Azure), `ARCHITECTURES.md` (the forge row), playbook §8 (auto-merge and
  `sync-prs` on Azure Repos, the derived merge-state words, the withdrawal) and §12 (troubleshooting `merge_failed` on
  Azure), and the proposal's Rollout row A5 marked shipped, with Open Question 1's answer recorded in its §3.
- This repository's pack is unchanged (it lists no auto-merge lane and is on GitHub).

## Contracts

### Contracts this module provides

**C1. `forge.py` changes** (additive):

```python
class MergeTimeout(HostError):
    """The completion was still queued when the poll ran out; `cancelled` says whether withdrawing it worked."""
    def __init__(self, message: str, cancelled: bool) -> None: ...
    cancelled: bool

class Forge(Protocol):
    def pr_merge_state(self, wt: Path, url: str, *, policies: bool = False) -> MergeState: ...  # gains policies
```

`MergeState` keeps its fields; `merge_state`'s comment gains `FAILING | PENDING` (Azure only, with `policies=True`).
`Forge.merge`'s signature is unchanged; its docstring gains "returns once the host has merged the pull request; raises
`MergeTimeout` when a host that merges asynchronously had not merged it within `ci.timeout_min`".
`GitHubForge.pr_merge_state` takes and ignores `policies`; its `gh` argv is unchanged, and `forge_github`'s module
function `pr_merge_state(worktree, url)` keeps its two parameters. Every other `Forge` implementation (the test
doubles in `tests/azure_ci_stub.py` and `tests/test_azure_lane.py`) gains the keyword; a GitHub run never passes it
(section 2), so the `(wt, url)` monkeypatches of `test_auto_merge.py` and `test_pr_sync.py` stand.

**C2. `azure_checks.py`** (pure) gains:

```python
MERGE_STRATEGY_TYPE = "fa4e907d-c16b-4a4c-9dfa-4916e5d171ab"   # confirmed by the plan (Assumption 5)
STRATEGIES = {"merge": "noFastForward", "squash": "squash", "rebase": "rebase"}  # keys == auto_merge.MERGE_METHODS
MERGE_MESSAGE_MAX: int  # Azure's limit on `mergeCommitMessage`; the value is confirmed by the plan (Assumption 3)

def merge_state(policies: Sequence[forge.Policy], proven: Collection[int], mergeable: str) -> str: ...
    # one of "FAILING" | "PENDING" | "BLOCKED" | "CLEAN" | "UNKNOWN" (section 1's table); `proven` holds build ids
def allowed_methods(settings: object) -> frozenset[str] | None: ...
    # the `ci.merge_method` words a merge-strategy policy's `settings` allow: allowNoFastForward -> "merge",
    # allowSquash -> "squash", allowRebase -> "rebase" (allowRebaseMerge maps to none); the older form
    # useSquashMerge: true -> {"squash"}, false -> {"merge"} (keys and meaning confirmed by the plan with
    # Assumption 5). None: `settings` is not an object or names none of
    # these keys as a bool (the row then says the policy could not be read, a warn). An empty set is possible.
def merge_message(title: str, number: int, trailer: str, method: str) -> str | None: ...
    # None for "rebase" or a method outside STRATEGIES; else the subject (Open Question 2), "\n\n", the trailer
    # ("" trailer: the subject alone), fitted to MERGE_MESSAGE_MAX as Open Question 4 settles
```

Every function never raises on any input. `MERGE_STRATEGY_TYPE` is a lower-case GUID compared with the reply's
`type.id` lower-cased.

**C3. `forge_azure.AzureForge`**: `merge`, `merged_branches`, `branch_merged` (sections 3–5), and
`pr_merge_state(wt, url, *, policies=False)` (section 1). `_build_result(conn, token, number) -> str` becomes
`_build_read(conn, token, number) -> tuple[str, str | None]` (the `result` word or `UNREAD`, and the build's
`source_commit` or `None`), and `_policies` returns `tuple[list[Policy], frozenset[int]]` (the evaluations as today,
and the `proven` build ids for a given head: `_policies(conn, token, remote, pr_id, head: str | None = None)`, with
`proven` empty when `head` is `None`); `policies()` and `checks()` pass no head and keep their replies. `merge`
raises `ValueError` (before any request) for a method outside `auto_merge.MERGE_METHODS`, a `sha` that is not
40-hex, a `number` that is not a positive `int`, or a `title`/`trailer` that is not a `str`; `HostError` for a URL
that is not this repository's (A3's `OTHER_REPO_URL`), a refused `PATCH`, or a poll that sees a refusal word
(section 3); `MergeTimeout` at the timeout (section 4). `NOT_YET_MERGE` is removed with its assertions. No
`HostError` text holds a token, a header or reply text.

**C4. `auto_merge`**: `pre_merge(state, base_contained) -> Action` gains the two `wait` rows (section 2), after the
two sync rows and before `BLOCKED`: `Action("wait", "failing")` and `Action("wait", "pending")`. `Action.kind` is now
`merge | sync | skip | wait` (the docstring says so); `WAIT_REASONS = ("failing", "pending")` is new;
`SKIP_REASONS` is unchanged. The module docstring's event list gains `auto_merge_waiting`.

**C5. `ci_lane.CILane`**:

```python
def _merge_state(self, url: str, *, policies: bool = False) -> MergeState: ...  # gains policies (Azure only)
def _settled_state(self, key: str, url: str) -> MergeState | None: ...      # None: the ci_failed stop was raised
```

The `wait` branch of `_auto_merge` (with D8's guard: a `"stopped"` outcome after the `blocked` stop), `merge_requested`
before `merge` on Azure only, and `_merge_refused`'s `MergeTimeout` branch (section 4). `MergeOutcome` is unchanged
(`"done" | "stopped" | "wait"`).

**C6. Events** (`state.py` `REQUIRED` rows; no new state handler; all Azure only, so a GitHub run's events are
byte-identical):

| Event | Fields | When |
|---|---|---|
| `auto_merge_waiting` | `key`, `sha`, `reason` (`failing` or `pending`); `REQUIRED`: `("key", "sha", "reason")` | `pre_merge` said `wait` (section 2) |
| `merge_requested` | `key`, `url`, `sha`, `method` (an `auto_merge.MERGE_METHODS` word); `REQUIRED`: `("key", "sha")` | just before `merge` is called (section 3) |
| `merge_cancelled` | `key`, `url`, `sha`, `cancelled` (`bool`); `REQUIRED`: `("key", "sha", "cancelled")` | `merge` raised `MergeTimeout` (section 4) |

`auto_merge_waiting` and `merge_requested` are never read back by `state.py`; `auto_merge_waiting` is read only by
D8's guard (section 2). `merge_cancelled` is read by nothing but the run log and the dashboard's event list.

**C7. Messages** (fixed texts; `<sha>` is the first 12 characters, `<url>` the PR URL, `N` `ci.timeout_min`):

| Where | Text |
|---|---|
| section 2, `ci_failed` | `CI did not settle within N minutes: Azure's policies are still evaluating <sha>.` |
| section 2, `blocked` (D8) | `Azure's policies say a check of <sha> failed or is still running, but the CI watch finds none.` |
| section 3, `HostError` | `Azure Repos refused to complete the pull request: <word>.`, `<word>` one of `conflicts`, `rejectedByPolicy`, `failure`, `abandoned`, `head moved`, `refused` (the `PATCH` itself) |
| section 4, `merge_failed`, withdrawn | `<url> did not complete within N minutes; the completion was withdrawn.` |
| section 4, `merge_failed`, not withdrawn | `<url> did not complete within N minutes, and the completion could not be withdrawn: Azure may still complete it.` |
| section 7, `doctor` `ado merge method` | the `ok` and `warn` texts of section 7, `<policy>` cleaned as A4 cleans names |

The `merge_failed` stop for any other `HostError` keeps today's text (`<url> could not be merged (<method>): <error>`).

### Contracts this module needs

- A4's `azure_checks.policy`, `source_commit`, `forge.Policy`, `AzureForge._policies` and the build read behind
  `checks_at`, `doctor`'s `GET policy/configurations` read and `_ado_refusal`.
- A3's `AzureForge._get_pr`, `_merge_state_of`, `_open`, the URL check; `fake_ado.FakeAdo.repos`.
- `ci_lane`'s `_auto_merge`, `_merge_refused`, `_after_merge`, `_ci_stop`, `_pushed_sha`, `_on_azure`, the
  `hitl_approved` cut of `_syncs_since_approval`, `run_ci`'s `wait` loop; `gitops.delete_remote_branch` (with
  `_origin_env`); `auto_merge.method`, `eligibility`, `merged_here`, `MERGE_METHODS`.
- A4's `Policy.state` buckets (`pass`, `fail`, `pending`, `skipping`, with an expired evaluation already `pending`)
  and `_bucket`'s rule that an approved build evaluation is judged by its build's `result`: section 1's table reads
  them as they are, and A4's public `Forge.policies` and `checks` keep their replies (C3 changes only the private
  `_policies` and `_build_result`).

No other spec names a contract it needs from issue-159 yet. A6 will need `completionOptions.transitionWorkItems`
from section 3.

## Commands

```bash
# While working (the files a task touched)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_azure_checks.py agentflow/tests/test_forge_azure.py agentflow/tests/test_auto_merge.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_azure_ci_run.py agentflow/tests/test_pr_sync.py agentflow/tests/test_worktree_cleanup.py agentflow/tests/test_doctor.py agentflow/tests/test_config.py --import-mode=prepend -q
uvx ruff@0.17.4 check .

# Before the PR
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q
bin/agentflow validate
```

(The plan names the exact existing files; the names above stand for wherever auto-merge, `sync-prs` and the cleanup
are tested today.)

## Project structure

```
agentflow/forge.py                → C1: MergeTimeout, pr_merge_state(policies=)
agentflow/forge_github.py         → takes and ignores policies=
agentflow/forge_azure.py          → C3: merge, merged_branches, branch_merged, the derived merge state; NOT_YET_MERGE removed
agentflow/azure_checks.py         → C2: merge_state, allowed_methods, merge_message, the strategy table
agentflow/auto_merge.py           → C4: the two wait rows
agentflow/ci_lane.py              → C5
agentflow/state.py                → C6 REQUIRED rows
agentflow/config.py, integrations.py → the two Azure errors removed
agentflow/doctor.py               → section 7's row
agentflow/tests/fake_ado.py       → completion, cancel, completed-PR search, merge-strategy configurations
agentflow/tests/test_*.py         → see Testing strategy
CHANGELOG.md, pyproject.toml, agentflow/pack.py, CLAUDE.md, ARCHITECTURES.md, docs/agentflow-playbook.md,
docs/specs/agentflow-azure-devops-proposal.md
```

## Testing strategy

No test calls Azure or GitHub. Every Azure test uses `fake_ado.FakeAdo` with the `AGENTFLOW_ADO_BASE` seam and the
sentinel token.

- **`fake_ado.py`** gains: the completion `PATCH` (refused with a scriptable 4xx when `lastMergeSourceCommit` is not
  the PR's head or a blocking policy is not approved; otherwise `mergeStatus: queued` for a scripted number of reads,
  then a scripted end: `completed`, `conflicts`, `rejectedByPolicy`, `failure`, or never), the cancel `PATCH`
  (accepted or refused, scriptable), the completed-PR search with `sourceRefName`/`targetRefName`/`$top`, a
  merge-strategy policy kind in `add_policy`, and reviewer evaluations whose approval a test can flip. It records each
  completion body so a test asserts every `completionOptions` key.
- **`test_azure_checks.py`** (pure, tables): every row of section 1's table and their precedence (failing over pending
  over blocked); optional `other` policies never block; `skipping` never blocks; a `pass` build not in `proven` is
  `PENDING`; `allowed_methods` with each settings key, the old `useSquashMerge`, all false, missing, hostile types;
  `merge_message` for each method, a long title cut at a line, `rebase` → None.
- **`test_auto_merge.py`**: the two new rows, their place in the order, and GitHub's table unchanged (every existing
  case still passes).
- **`test_forge_azure.py`** (fake server): `pr_merge_state` with `policies=False` sends one request; with `True`, each
  derived word, and a failed evaluations read gives `UNKNOWN`; `merge` sends exactly the body of section 3 for each
  method (no `autoCompleteSetBy`, `bypassPolicy` and `deleteSourceBranch` false, `transitionWorkItems` false, no
  message for `rebase`), refuses a bad method or sha with no request, returns on `completed`, raises on each failure
  word, a moved head and a refused `PATCH`, and on timeout sends the cancel and raises `MergeTimeout` with `cancelled`
  true or false; `merged_branches` (limit capped at 200, hostile `sourceRefName` dropped, read failure raises);
  `branch_merged` (a bad name sends nothing).
- **End to end** (`fake_agent.py` on the A3/A4 Azure fixture repository, `ci.auto_merge: [feature]`), one test per
  acceptance criterion: (1) after `mark_ready` the fake re-queues the build: the run polls (`PENDING`), completes only
  once the evaluation is approved for the pushed sha (`merge_requested`, `pr_merged`), and the remote branch is
  deleted by git; (2) a person pushes after the state read: the completion is refused, `auto_merge_refused` and the
  `head_moved` skip, the PR stays active; (3) the re-evaluated build is rejected: `auto_merge_waiting` `failing`, a
  fix round, the merge after the next pass; (4) a reviewer policy unapproved: the `blocked` skip, nothing sent;
  (5) `rejectedByPolicy` after the `PATCH`: `merge_failed`; (6) never completes: the cancel, `merge_cancelled`,
  `merge_failed`, then an approve after the fake completes it ends as merged; (7) the loop guard of section 2.
- **`sync-prs`** (fake server): a finished Azure run's ready PR that the fake marks `conflicts` gets a `pr_sync`
  record, which syncs, pushes and watches the build Azure starts; a draft, a moved head and an `UNKNOWN` are skips.
- **Worktree cleanup** (fake server): a run whose PR the fake completes has its tree removed by the `sweep` and by
  `archive`; an `active` one is kept.
- **Conditions:** `modules_done` and `branch_merged` on an Azure repository read the fake's completed PRs.
- **Validate:** `ci.auto_merge` and `ci.keep_mergeable` on Azure Repos give no message and no network call.
- **Doctor:** `ado merge method` is `ok` with no policy and with one allowing the method, `warn` naming the policy and
  its methods when it forbids it, ignores a policy for another branch, another repository, disabled or non-blocking,
  absent without `ci.auto_merge`, `warn` on a failed read; a hostile display name is cleaned.
- **Unchanged GitHub:** explain golden files byte-identical; `merge_args` and every `gh` argv assertion unchanged; a
  GitHub auto-merge run's event sequence unchanged. Assertion edits allowed: the tests asserting `NOT_YET_MERGE` and
  the two `validate` errors.
- **Secrets:** after each Azure test, `fake_ado.leaks` over the run dir, the state dir, captured argv and the agent
  and gate env finds no sentinel.

## Boundaries

- **Always:** the runner is the only writer to Azure Repos, and only for a lane `ci.auto_merge` lists; every Azure
  call goes through `ado_http`; replies are untrusted; GitHub behaviour is unchanged; plan and review with
  `security-and-hardening` and the `security-auditor` agent (`forge*.py`, `ado_*.py` are in the overlay's paths).
- **Ask first:** any new config key (including `azure_boards.complete_on_merge`, which is A6's); any change to which
  lanes may merge or to `auto_merge.eligibility`; any change to the engine floor.
- **Never:** set `bypassPolicy`, set auto-complete (`autoCompleteSetBy`), set `deleteSourceBranch`, or complete without
  `lastMergeSourceCommit` set to the pushed sha; leave a completion queued after the run stops watching it without
  trying to withdraw it; complete a PR whose build evaluations are not approved for the pushed sha; let an agent or a
  gate call Azure DevOps; edit `.agentflow/**` in a run.

## Success criteria

- [ ] On the fake server, an auto-merge lane completes its PR only after every build-validation evaluation is approved
      for the pushed sha, with the exact completion body of section 3; a moved head is refused and recorded as
      `head_moved`.
- [ ] A rejected re-evaluation after `mark_ready` goes back into the CI watch for a fix round; a pending one is polled
      within `ci.timeout_min`; an unapproved reviewer policy is the `blocked` skip.
- [ ] A refused or failed completion stops the run as `merge_failed`; a completion still queued at the timeout is
      withdrawn first (`merge_cancelled`).
- [ ] `sync-prs` syncs a conflicting ready Azure PR; the worktree cleanup removes the tree of a merged Azure PR;
      `modules_done` and `branch_merged` see merged Azure PRs.
- [ ] `doctor` names a merge-type policy that forbids `ci.merge_method`.
- [ ] `validate` accepts `ci.auto_merge` and `ci.keep_mergeable` on Azure Repos.
- [ ] GitHub repositories unchanged (explain golden files byte-identical, `gh` argv and events unchanged); the
      sentinel token appears nowhere; `uvx ruff@0.17.4 check .` passes; version `3.67` and a `CHANGELOG.md` line.

## Out of scope (deferred)

- `azure_boards.complete_on_merge`, a non-false `transitionWorkItems` and the epic rule: **A6** (D4).
- Any change to which lanes may merge; this repository's pack lists none.
- Waiting for reviewer approvals before completing: a reviewer policy is a `blocked` skip, and a person completes
  the PR (D1).
- `Forge.ready_prs`, unless Open Question 1 is answered B.
- Host-neutral wording of `conditions.py`'s "gh failed:" messages.
- The semi-linear merge strategy (`rebaseMerge`): `ci.merge_method` has no value for it.

## Decisions

| # | Decision |
|---|---|
| D1 | Azure's merge state is derived from the policy evaluations: all approved → `CLEAN`; a blocking non-build policy (reviewers, comments, work items) not approved → `BLOCKED`, the existing `blocked` skip, the ready PR left for a person, as GitHub's `BLOCKED`. (idea q1) |
| D2 | After `mark_ready`, a pending re-evaluation is polled within `ci.timeout_min` (the existing CI timeout stop at the end); a rejected one goes back into the CI watch as a failed check (a fix round, bounded by `ci.fix_rounds`), then the merge is tried again. (idea q2) |
| D3 | A completion still queued when the poll reaches `ci.timeout_min` is withdrawn (`PATCH` back to active) before the run stops as `merge_failed`, recording whether the withdrawal worked; an approve tries again from a fresh state read. (idea q3) |
| D4 | A5 always sends `transitionWorkItems: false`; `azure_boards.complete_on_merge`, its four obligations and the epic check are A6's. (idea q4) |
| D5 | `mergeCommitMessage` is GitHub's: `<title> (#<N>)`, a blank line, the pack's `commit_trailer`, for `noFastForward` and `squash`; none for `rebase`. (idea q5; see Open Question 2) |
| D6 | The derived merge state is read only when asked (`pr_merge_state(policies=True)`, the auto-merge alone), so `sync-prs`, the cleanup and `pr_sync_run`'s record keep one `GET` and today's failure modes; a failed evaluations read is `UNKNOWN`, which `pre_merge` turns into the `unknown` skip. |
| D7 | `FAILING` and `PENDING` are new `merge_state` words only Azure gives, mapped by two `pre_merge` rows to a `wait` action; failing is judged before pending and both before `BLOCKED`, so a fix round or a wait comes first and a reviewer has the build's time to approve. A build counts as approved only when its `parameters` name the head (A4's proof). |
| D8 | A `wait` records `auto_merge_waiting`; a second one for the same sha with no `ci_round` or push between them stops `blocked`, so the watch and the policies can never disagree in a loop. |
| D9 | The completion is pinned by `lastMergeSourceCommit`; `merge` re-checks the head on every poll; `merge_requested` is recorded before the `PATCH` (Azure only) so a crash mid-poll is visible and a resume re-reads the state. The runner still deletes the branch itself with git after a merge, as on GitHub. |
| D10 | `merged_branches` lists completed PRs into `fork_from` (`$top` at most 200); `branch_merged` searches by `sourceRefName`; both accept only `refs/heads/<valid name>` from a reply. |
| D11 | `sync-prs` and the worktree cleanup need no code change beyond `validate` letting the keys in: they already use `pr_merge_state`, and A3 maps `status` and `mergeStatus`. |
| D12 | `doctor`'s `ado merge method` row reads the shared `policy/configurations` reply and warns (never fails) naming a blocking merge-strategy policy on `fork_from` that forbids `ci.merge_method`. |

## Open Questions

1. **`Forge.ready_prs`.** The proposal (§3, "`sync-prs` and the worktree cleanup") and issue #159 (item 4) say
   `pr_sync.candidates` gets its PR list through a new `Forge.ready_prs(wt, branches)`. In the code, `candidates`
   lists nothing from the host on GitHub either: it reads the finished runs' own logs (`pr_marked_ready`, the last
   `pr_opened` URL), and each candidate's state is then read through `pr_merge_state`. Options:
   - **A (recommended):** add no `ready_prs`; record in the proposal's §3 that candidates come from the run logs on
     both hosts. Nothing on the host can add a PR the runner did not open.
   - B: add `Forge.ready_prs` on both forges and make `candidates` intersect the run logs with it (one more host list
     per pass, and a GitHub change).
2. **`#N` in an Azure merge commit.** D5 copies GitHub's subject `<title> (#<N>)`. In Azure DevOps, `#N` in a commit
   message is a work item mention, so on a repository with commit mention linking (on by default) the merge commit
   would link work item N — an unrelated item that only shares the PR's number. Azure's own pull request mention is
   `!N`. Options:
   - **A (recommended):** `<title> (!<N>)` on Azure Repos, the trailer body unchanged — the same shape, and the
     trailer still on the merge commit (the point of q5).
   - B: keep `<title> (#<N>)` exactly as D5 says, accepting the stray work item link.
   - C: `<title>` with no number, the trailer body unchanged.
3. **An expired build after publish.** A4 queues builds only while the PR is a draft (A4's D7). If the target branch
   moves after `mark_ready` and the build policy's expiration is not automatic, the evaluation stays expired, the
   auto-merge polls `PENDING` and stops `ci_failed` at `ci.timeout_min`. Options:
   - **A (recommended):** for an auto-merge lane only, after `mark_ready`, requeue an expired blocking build evaluation
     for the pushed sha with A4's `to_queue` rule (at most `QUEUE_MAX` per sha, `ci_queued` `why: expired`).
   - B: queue nothing after publish; the timeout stop hands it to a person, who can requeue it on Azure and approve.
4. **A merge commit message over Azure's limit** (API review). D5 says the message is the subject, a blank line and
   the trailer, and section 3 cuts it to `azure_checks.MERGE_MESSAGE_MAX`, but no doc says what is cut. A cut "at a
   line" from the end drops the trailer, which is the point of D5. Options:
   - **A (recommended):** keep the trailer whole and cut the subject's title (at a character, never inside the
     `(#N)`/`(!N)` suffix) so the whole fits; a trailer that alone does not fit leaves the key out (Azure's default
     message), never a message without it.
   - B: cut from the end at a line, accepting a merge commit without the trailer when the title is very long.
   - C: refuse the merge (`ValueError` before any request) when the message does not fit, so the run stops
     `merge_failed` for a person.
5. **A failed read while polling a completion** (API review). Section 3 polls after Azure accepted the completion
   `PATCH`; D3 settles only a completion still queued at the timeout. If one poll `GET` fails (a network error, a 5xx,
   a refused token), the completion may still be in flight. Options:
   - **A (recommended):** treat a failed poll read as "still queued" and keep polling until `ci.timeout_min`; at the
     end, section 4's withdrawal and `MergeTimeout` apply as for a queued completion. A run never stops while a
     completion it asked for may be running unwatched before it has tried to withdraw it.
   - B: raise `HostError` at once with no withdrawal; `_merge_refused` reads the state again and stops
     `merge_failed`, and a person checks the PR on Azure before approving.

## Next step

A human answers the Open Questions and approves this spec (`Status: proposed` → `approved`), then `writing-plans`.
The work touches the security overlay's paths (`forge*.py`, `ado_*.py`; a write that merges code past nothing but the
policies), so the plan adds `security-and-hardening` and the review uses the `security-auditor` agent.
