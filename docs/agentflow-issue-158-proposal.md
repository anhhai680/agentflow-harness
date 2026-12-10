# Spec: Azure Repos — watch build validation, fix failed builds and record CI evidence (Azure DevOps A4) — V1

Status: proposed

**Depends on:** issue-157

Module `issue-158`, from GitHub issue #158 ("Azure Repos: watch build validation, fix failed builds and record CI
evidence (Azure DevOps A4)"). It is slice **A4** of `docs/specs/agentflow-azure-devops-proposal.md` (approved
2026-12-09): §3 "Azure Repos as a forge" (the rows `checks`, `checks_at(sha)`, `failed_log`, `rerun`, "Drafts get no
CI on Azure (D12)", "Kept as a safety net", "Conflicts and 'no checks'"), §5 "`ado_http.py`", §8 "Doctor", "Security",
the Rollout row "A4" and Open Questions 1 and 3. That proposal is the design; this spec settles what A4 builds of it.

It builds on A3 (`docs/agentflow-issue-157-proposal.md`): `forge_azure.AzureForge` (`_where`, `_open`, `_get_pr`, the
URL check, the repository GUID cache, `pr_merge_state`), the `ci` step's `_ci_unwatched` path and `ci_not_watched`,
the `validate` error on `verify.evidence: ci` for an Azure Repos repository, and `fake_ado.FakeAdo.repos`.

The run's idea step asked six questions (the run's `questions.md`), each answered as recommended. They are D1 to D6
under "Decisions"; the decisions this spec adds are D7 onwards. In short:

- On Azure Repos the `ci` step **watches CI** instead of recording `ci_not_watched`: the same `watch_ci` loop (fix
  rounds from the failed build's log, reruns, `ci.timeout_min`, `ci.watch_max_h`, the conflict sync) runs over the
  PR's build-validation policy evaluations and its posted statuses.
- Azure builds no draft PR, so while the PR is a draft the runner **queues each build-validation evaluation itself**
  for every sha it pushes (`ci_queued`). A definite refusal (`ci_queue_refused`) publishes the PR with a `[WIP] `
  title prefix, for every pack, and the prefix comes off only at the real `mark_ready`, once CI is green (D1, D2).
- `verify.evidence: ci` works on Azure Repos: a build is evidence for the pushed sha only when its untrusted
  `parameters` JSON names that sha as `system.pullRequest.sourceCommitId` (D5).
- `doctor` warns when a `verify.ci_checks` name matches only classic pipelines; `validate` stays offline (D5).
- Reviewer and other non-check policies are recorded (names and states only) and shown as one "waiting on reviewers"
  line on the run card (D6).
- On an Azure Repos repository the CI-paths floor also holds the conventional Azure Pipelines YAML paths, so a run
  never uses a pipeline it edited as its verify evidence; `doctor` warns about a pipeline file outside them (D15).
- The early draft (`ci.early_pr_after`) gets its build policies queued once, best effort and with no `[WIP]`
  fallback (D16).

## Objective

After A3, a run on an Azure Repos repository ends with a PR marked ready **without its CI ever being read**
(`ci_not_watched`), and `validate` refuses `verify.evidence: ci` there. A PR whose build fails is handed to a human
as "ready", and a team that relies on CI as its verify evidence cannot use agentflow on Azure Repos at all.

A4 gives an Azure Repos run what a GitHub run has today: CI is watched until green, a failure gets a fix session from
the failed build's log, a flake is requeued, a conflicting PR is synced, and with `verify.evidence: ci` the PR is
marked ready only once the named checks passed **on the exact pushed commit**.

**User:** a developer whose code lives in Azure Repos with build-validation branch policies (Azure Pipelines YAML),
who has turned Azure DevOps on with a connection for the repository's organization; and the maintainer building A5
(merge, `keep_mergeable`) on the same CI loop.

**Success:**

- On the fake Azure server, a draft PR's build is queued by the runner (`ci_queued`), fails, gets a fix round from its
  log, is queued again for the fix's sha, and passes; the PR is then marked ready.
- A refused requeue records `ci_queue_refused`, publishes the PR as `[WIP] <title>` (`ci_wip_published`), watches CI,
  and removes the prefix in `mark_ready` once CI is green.
- `verify.evidence: ci` accepts a build whose `parameters` names the pushed sha and rejects one naming another sha or
  carrying no `parameters`; hostile `parameters` never crash the watch.
- A conflicting PR goes through the existing `_conflict_sync` path.
- GitHub repositories are unchanged: no `gh` argv changes, the explain golden files are byte-identical.

## Assumptions

1. A3 is merged (engine `3.64`); this PR bumps to `3.65` (or past whatever `main` holds when it ships).
2. Azure DevOps REST API `7.1` (`ado_http.API_VERSION`) is the contract. The calls A4 adds, all through
   `ado_http.request`/`pages`:
   - `GET _apis/policy/evaluations?artifactId=vstfs:///CodeReview/CodeReviewId/{projectId}/{prId}` (the project's GUID
     comes from the `GET git/repositories/{name}` reply A3 already makes, cached beside the repository GUID);
   - `PATCH _apis/policy/evaluations/{evaluationId}` (requeue; no body);
   - `GET git/repositories/{repoId}/pullrequests/{id}/statuses`;
   - `GET git/repositories/{repoId}/commits/{sha}/statuses`;
   - `GET build/builds?repositoryId={repoId}&repositoryType=TfsGit&branchName=refs/pull/{id}/merge` and
     `GET build/builds/{buildId}`;
   - `GET build/builds/{buildId}/timeline` and `GET build/builds/{buildId}/logs/{logId}?startLine=&endLine=` with
     `Accept: application/json` (a `{count, value: [lines]}` reply, so `ado_http`'s JSON-only parser serves it);
   - for `doctor` only: `GET policy/configurations` and `GET build/definitions/{id}`.
3. A policy evaluation's `configuration.type.id` tells its kind. The build-validation type is
   `0609b952-1397-4640-95ec-e00a01b2c241` and the status-check type `cbdc66da-9728-4af8-aada-9a5a32e4a226`; every other
   type (minimum reviewers, required reviewers, comment resolution, work item linking, merge strategy…) is "other".
   The plan confirms both ids against Microsoft's REST reference and pins them in `azure_checks.py` with a test.
4. An evaluation's `status` is one of `queued`, `running`, `approved`, `rejected`, `notApplicable`, `broken`; a build
   evaluation's `context` may carry `buildId`, `buildDefinitionId`, `buildDefinitionName`, `isExpired` and
   `buildIsNotCurrent`. Any other value, type or a missing field is read as section 2 says, never as a pass.
5. Publishing a PR (`isDraft: false`) makes Azure evaluate its build-validation policies on its own, as it does for
   every later push to a published PR; the `[WIP]` fallback relies on that and queues nothing (D14).
6. Every reply is untrusted JSON (A2's caps, depth guard and redaction apply). No URL is taken from a reply to be
   called; a link shown to a person or a prompt is either built by the engine from integer ids (builds) or checked
   (section 2, D9).

## Design

### 1. A pure rule module: `azure_checks.py`

It reads no file, clock, process or network, and imports no host module (`forge_azure`, `ado_http`, `ado_auth`), so
`ci_lane.py`, the new mixin and `forge_azure.py` can all use it. It holds:

- `BUILD_POLICY`, `STATUS_POLICY`: the two type ids (Assumption 3).
- `policy(row: object, result: object = None) -> Policy | None`: one evaluation reply row as a `forge.Policy` (C1),
  with `result` the build's `result` word when the forge read the build (else `None`): `kind` `build`, `status` or
  `other` (by `configuration.type.id`: `BUILD_POLICY`, `STATUS_POLICY`, anything else); `evaluation` the
  `evaluationId` lower-cased; `name` (the policy's `configuration.settings.displayName`, else the evaluation context's
  `buildDefinitionName`, else `configuration.type.displayName`, else `Build <definition id>`; cleaned as
  `ci_evidence._text` does: printable only, at most 200 characters); `state` (D3, below); `expired`; `blocking`
  (`configuration.isBlocking`, a `bool`, missing → `True`); `build` (the integer `context.buildId`, else `None`).
  A row that is not a dict, has no GUID `evaluationId` or an unknown status is `None` (left out).
- The **bucket rule** (D3, D4), from the evaluation status and, for a build, the build's `result`:

  | Evaluation | Build `result` | Bucket |
  |---|---|---|
  | `approved` | `succeeded` or none read | `pass` |
  | `approved` or `rejected` | `partiallySucceeded`, `failed`, `canceled` | `fail` |
  | `rejected`, `broken` | any | `fail` |
  | `queued`, `running` | any | `pending` |
  | any, with `isExpired` or `buildIsNotCurrent` true | any | `pending` (and requeued, section 4) |
  | `notApplicable` | any | `skipping` (never requeued) |

  A build's `result` is read with one `GET build/builds/{buildId}` per build-validation evaluation that names a build
  and is not `queued`/`running`; it is the only way to see `partiallySucceeded` and `canceled`. "None read" in the
  table means the evaluation names no build; when that build `GET` fails, the forge passes `result="unread"` and the
  policy is `pending` for that poll (an unreadable side is never a pass, as `checks_at`'s `None` is not). Optional
  (non-blocking) build policies count like blocking ones (D3), as a non-required GitHub check does today.
- `status_check(row: object) -> forge.Check | None`: one PR status. `name` is `genre/name` (just `name` with no
  genre), cleaned; `succeeded` → `pass`, `failed`/`error` → `fail`, `pending`/`notSet` → `pending`, `notApplicable` →
  `skipping`; a row with no integer `id`, no name or another state is `None`. `link` is the status's `targetUrl` only
  when it is an `https://` URL of at most 500 characters with no control character or whitespace, else `""` (D9).
- `status_checks(rows: object) -> list[forge.Check]`: `status_check` over a reply's `value` list, keeping only the
  newest row (highest integer `id`) of each name, sorted by name. Never raises (a reply that is not a list is `[]`).
- `build_link(remote: forge.Remote, build_id: int) -> str`:
  `https://dev.azure.com/{org}/{project}/_build/results?buildId={id}` (or the `https://{org}.visualstudio.com/…` form
  when `remote.host` is one), each segment quoted as `ado_http` quotes one; `build_of(link: str) -> str | None` reads
  the decimal build id back for `job_of` (`None` for any other string, including a status's `targetUrl`).
- `source_commit(parameters: object) -> str | None` (D5, D10): the build's `parameters` value parsed as untrusted
  JSON. Only a `str` of at most `PARAMETERS_MAX` (64 KiB) is parsed; a parse error, `RecursionError`, a nesting deeper
  than `PARAMETERS_DEPTH` (8), a value that is not an object, or a `system.pullRequest.sourceCommitId` that is not 40
  hex characters is `None`. It never raises. The sha is returned lower-cased.
- `requeue_verdict(kind: str, status: int | None) -> Literal["refused", "retry", "auth"]` (D2), from an
  `ado_http.AdoError`'s `kind` and `status`, decided by `status` first: `400`, `403` and `409` are `refused`; `401` is
  `auth`; `429`, any `5xx` and a `None` status (`network`, a timeout) are `retry`; anything else is `retry`.
- `to_queue(policies: Sequence[Policy], queued: Sequence[str], sha: str) -> list[Policy]` (D7): the build policies
  to requeue now. `queued` holds the `evaluation` of each `ci_queued` event of the step's `key` for `sha` since the
  last `hitl_approved` of that key (as `CILane._rounds` cuts), one entry per event, so a repeat counts. A build policy
  is due when its evaluation is not in `queued`, or when it is `expired` and appears fewer than `QUEUE_MAX` (3) times.
  A `kind` other than `build` and a `skipping` (`notApplicable`) policy are never due. Sorted by evaluation id.
- `other_rows(policies: Sequence[Policy]) -> list[dict]`: the `ci_policies` event's `policies` value: one
  `{"name", "state", "blocking"}` per `other` policy, in `policies`' order, at most `POLICIES_MAX` (20).
- `waiting_line(rows: object) -> str`: the run card's "waiting on reviewers" text from a `ci_policies` event's
  `policies` list (D6): the names of the rows whose `state` is not `pass`, in order, joined by `", "`, at most 5 and
  then ` and N more`; `""` when none. A row that is not a dict or has no `str` name is skipped; never raises.

### 2. The Azure forge's CI methods (`forge_azure.py`)

Each method that takes a `url` runs A3's URL check before any token read or request, and reads the token per method
as A3 does.

| Method | Azure call | Notes |
|---|---|---|
| `policies(wt, url)` | the evaluations `GET`, plus `GET build/builds/{id}` for each settled build evaluation | `[Policy]` in Azure's order, `None` when none is listed. A failed build `GET` is `result="unread"` (section 1), never a raise. |
| `checks(wt, url)` | `pr_merge_state`'s `GET`, `policies`, the PR statuses `GET` | `None` while `mergeStatus` is `conflicts` (Azure runs no PR build then, D8), or when there is no build policy and no posted status. Otherwise one `Check(name, bucket=state, link)` per build policy (`link` = `build_link`, `""` with no build) in `policies`' order, then `status_checks`' rows. A status-check **policy** is never a check itself: only its posted status is (D4). `other` policies are not checks. Raises `HostError` when the PR, evaluations or statuses read fails (the poll's no-verdict path, as on GitHub). |
| `checks_at(wt, sha, *, url)` | the commit statuses `GET`; the PR builds `GET` (`branchName=refs/pull/{id}/merge`); the evaluations `GET` | Section 5. Never raises: an unreadable side is `None`, as on GitHub. |
| `job_of(check)` | none | The build id from `build_link`'s form, else `None` (a status has no log). |
| `failed_log(wt, check)` | the build's timeline, then each failed record's log | Section 6. Never raises: a failure is one line saying why. |
| `requeue(wt, url, evaluation)` | `PATCH _apis/policy/evaluations/{id}` | `Requeue("queued", None)` on success, else `Requeue(verdict, error.status)` by `requeue_verdict`; `auth` raises `HostError` (the token stop), as does a token or connection that cannot be read. The evaluation id must be a GUID, else `Requeue("refused", None)` with no request (the lane only passes a `Policy.evaluation`, always a GUID). |
| `publish_wip(wt, url, title)` | `PATCH …/pullrequests/{id}` with `isDraft: false` and `title` | The fallback (D1). |
| `mark_ready(wt, url, *, title=None)` | `PATCH …/pullrequests/{id}` with `isDraft: false`, plus `title` when given | A3's call, plus the title that drops the `[WIP] ` prefix (D1). |
| `rerun(wt, checks)` | none | Raises `HostError(RERUN_NEEDS_PR)` (C5): the engine reruns through `requeue` on Azure (section 4). |

`checks`'s requests are at most: one PR `GET`, one evaluations `GET`, one statuses `GET` and one build `GET` per
settled build policy, per poll.

### 3. The `ci` step on Azure Repos

`run_ci` no longer takes `_ci_unwatched` on an `azure_repos` forge; it runs the same loop as on GitHub (`watch_ci`,
then `_ready`). `_ci_unwatched` and `ci_not_watched` stay in the code for runs started before this version that
already recorded one (a resumed run's `ci` step with a `pr_marked_ready` finishes as it does today), and `state.py`'s
`REQUIRED` row stays. What changes on Azure:

- **Queueing** (section 4) runs at every poll of `_wait`, before the checks are read.
- **The ready step** (`_ready`): when the run recorded `ci_wip_published`, `mark_ready` gets `title=` the run's own PR
  title, so the prefix comes off in the same request that would publish a draft. `_evidenced()` still holds the PR
  back first: nothing is marked ready before CI is green and, with `verify.evidence: ci`, before `ci_evidence` or
  `ci_local_verified` exists for the pushed sha (D1).
- **Reruns** (`_rerun`): on Azure it requeues the build policy of each failed check whose name a build policy has,
  each recorded as `ci_queued` with `why: "rerun"`, then the `ci_round` with `action: "rerun"` as today. When no failed
  check is a build policy (only statuses failed, which nothing can requeue), the round is recorded as a `ci_round` with
  `action: "fix"` and the note `no code change, and no failed check can be run again on Azure Repos`, so
  `ci.fix_rounds` bounds it (D12).
- **The report** (`_report`): a check with no log says `Not an Azure Pipelines build, so no log: <link>` on Azure; the
  GitHub line is byte-identical.
- **Evidence**: `_ci_evidence` calls `checks_at(wt, sha, url=url)`; when `judge` says `missing` and `checks_at`
  returned names whose builds could not prove the sha (`CommitChecks.unproven`), `ci_evidence_missing` carries them
  as `unproven` (D5). The existing path follows: the verify gates run in full on the pushed tree.
- **Policies** (D6): at the end of each watch round (with its verdict) and once after `mark_ready`, the step reads
  `policies` and records `ci_policies` (`policies` = `other_rows(...)`, `sha` = `_pushed_sha()`) when that list is not
  equal, row for row, to the `policies` of the run's last `ci_policies` (none counts as `[]`, so an empty first list
  records nothing). A failed read records nothing.
- **Conflicts** (D8): unchanged code. `checks` is `None` on a conflicting PR, so after `ci.appear_min` `_wait` asks
  `_mergeable`, which is `CONFLICTING`, and `_conflict_sync` syncs and pushes as on GitHub.

`validate` drops the `verify.evidence: ci` error for an Azure Repos repository (and `integrations.AZURE_EVIDENCE_CI`
with it); `ci.auto_merge` and `ci.keep_mergeable` stay errors until A5 (D13).

### 4. Queueing builds on a draft (proposal D12; D1, D2, D7, D14)

A new `Executor` mixin, `ci_queue_lane.py` (`CIQueueLane.queue_builds(key, url) -> "ok" | "stopped"`), called by
`_wait` at each poll on an `azure_repos` forge only (a GitHub run makes no extra call). Per poll:

1. The run has a `ci_wip_published` → nothing to queue (D14): Azure builds a published PR on its own. Return `ok`.
2. Read the PR (`pr_merge_state`). A read that fails is no verdict: return `ok` (the poll goes on as today). The PR is
   not a draft, or its `head` is not the sha the runner pushed last (`_pushed_sha()`; Azure has not seen the push
   yet), or its `mergeable` is `CONFLICTING` (no build can start, D8) → return `ok` and try at the next poll.
3. Read `policies`; `to_queue(policies, <ci_queued for this sha>, sha)` names the due build policies.
4. `requeue` each one, in order, by the returned `Requeue.verdict`:
   - `queued` → `ci_queued` (`key`, `sha`, `evaluation`, `name`, `why`: `expired` for an `expired` policy, else
     `draft`; `early` is only the early draft's, below).
   - `retry` → nothing recorded; the next poll tries again. If it never succeeds the watch ends under
     `ci.appear_min`/`ci.timeout_min`/`ci.watch_max_h` as today (D2).
   - `refused` → `ci_queue_refused` (`key`, `sha`, `evaluation`, `name`, `status` = `Requeue.status`), then the
     fallback: `publish_wip`
     with `"[WIP] " + <the run's PR title>`, recorded as `ci_wip_published` (`key`, `url`, `sha`), and no further
     requeue for this PR. A `HostError` from `publish_wip` is a `blocked` stop ("could not publish the pull request
     after Azure refused to queue its build"); a retry after an approval finds the `ci_queue_refused` and publishes
     again. A `ci_queue_refused` with `early: true` (below) is not a refusal of the final head and never selects the
     fallback; the `ci` step tries that policy again for its own sha. The fallback is chosen from the recorded events,
     never by the model (proposal §3).
   - a `HostError` (the `auth` verdict) → a `blocked` stop with `ado_http`'s fixed auth text, as a failed
     `update_pr_body` is today.

Pushes made before the `ci` step (`finish`'s push and its `pr_opened`/`pr_updated`), the fix rounds' pushes
(`ci_round`), and the syncs' pushes (`ci_synced`, `base_synced`) are all "the sha the runner pushed last", so the
first poll after each queues for it. The early draft (`ci.early_pr_after`) is the one push this does not cover: it
has its own, best-effort queue (D16), below. The `queued` list `to_queue` receives is the `ci_queued` events for the
sha under **any** key (the early draft's counts) since the `ci` step's last `hitl_approved`, so a head the early draft
already queued and `finish` did not change is not queued twice.

**The early draft (D16).** `CIQueueLane.queue_early(key, url, sha) -> None` is called by `open_early_pr` right after
it emits `pr_opened` (and its `link`), on an `azure_repos` forge only, with the early key (`<phase>/early_pr`) and the
sha it pushed (`pr_opened` carries none, so `_pushed_sha()` is not used). It runs section 4's steps 2 to 4 once, with
three differences: the sha is the argument; `ci_queued` has `why: early`; and a `refused` verdict records
`ci_queue_refused` with `early: true` and takes **no** fallback (nothing is published before `finish`'s conformance
audit), while `retry` records nothing. It never raises and never stops the run: a `HostError` (the `auth` verdict
included) or any other exception is recorded as `early_pr_failed` (`phase`, `reason` cleaned, `queue: true`), and
`finish` and the `ci` step go on as if the early draft had not been queued, since the `ci` step's first poll queues
what is due for its own sha. A PR whose evaluations are not listed yet (Azure creates them after the PR) queues
nothing, with no retry; that is the same "no build until the `ci` step" outcome. Its checks are still not read before
`finish` (`_stale_head`).

### 5. `checks_at` and `verify.evidence: ci` (proposal §3 `checks_at(sha)`; D5, D10)

`Forge.checks_at` gains the keyword `url: str = ""` (C1); the GitHub forge ignores it and its `gh` argv are unchanged.
On Azure, with no valid `url`, both sides are `None` (no request). Otherwise:

- **Builds → `check_runs`.** The PR's builds (`branchName=refs/pull/{id}/merge`, `queryOrder=queueTimeDescending`,
  `$top=50`, one page, no continuation) are kept only when `source_commit(build["parameters"]) == sha`. Each kept build is one row in the shape
  `ci_evidence.judge` reads: `id` (the integer build id), `name` (the name of the build policy whose
  `buildDefinitionId` is the build's `definition.id`, from the evaluations `GET`; the definition's `name` when no
  policy names it), `status` (`completed` when the build's `status` is `completed`, else that status), `conclusion`
  (`success` for `succeeded`, else the build's `result` word, so `partiallySucceeded`, `failed` and `canceled` block,
  D3), `app: "azure-pipelines"` and `url` (`build_link`).
- **Builds that prove nothing.** A build whose `parameters` names another sha is left out (it is another commit's). A
  build with no or unparsable `parameters` is left out too, and its name goes into `CommitChecks.unproven` (C1: named
  as a kept row would be, cleaned, each once, in first-seen order, at most 20), so a named check that only a classic
  pipeline runs is reported as `unproven` in `ci_evidence_missing` and never counted.
- **Commit statuses → `statuses`.** `GET commits/{sha}/statuses` (the statuses of that commit, never of the merge
  commit): `id`, `context` (`genre/name`), `state` (`succeeded` → `success`, `failed` → `failure`, `error` → `error`,
  `pending`/`notSet` → `pending`), `url` (the checked `targetUrl`, D9). A `notApplicable` status is left out (not
  reported).
- A side whose request fails is `None` (the evidence is then `pending`, as on GitHub). The builds side needs both the
  builds `GET` and the evaluations `GET` (a build is named by its policy), so either failing makes `check_runs` `None`
  and `unproven` `()`; a build is never named by its definition because the policies could not be read.

`judge` itself does not change.

### 6. `failed_log` (proposal §3 `failed_log`; D11)

For the build `job_of(check)` names: `GET build/builds/{id}/timeline`, keep the records whose `result` is `failed`
and whose `type` is `Task` (the leaves; a `Job` or `Stage` record is a parent of one), at most `FAILED_RECORDS_MAX`
(5) in timeline order, each with an integer `log.id`. For each, `GET …/logs/{logId}` with `startLine` set so that only
the last `LOG_LINES_MAX` (2000) lines come back (the record's `log.lineCount`, when it is an integer, gives the
start; otherwise the whole log under `ado_http`'s reply cap). The text is the records' logs, each under a
`## <record name>` header (the name cleaned), the token redacted (`ado_http.redact`). `_report` writes it to
`ci-<build id>.log` and cuts the prompt's tail to `context.gate_output_lines`, as today. A failed request gives one
line, `(Azure DevOps could not give this log: <ado_http's fixed text>)`, never raised.

### 7. `doctor`: classic pipelines (proposal OQ3; D5)

For a repository whose forge is `azure_repos`, with `verify.evidence: ci` and a non-empty `verify.ci_checks`, one row
`ado ci checks`: `GET policy/configurations`, keep the enabled build-validation configurations whose scope names the
repository's GUID (or no repository) and the branch `refs/heads/<project.fork_from>`; for each, `GET
build/definitions/{buildDefinitionId}` → `process.type` (`2` YAML, `1` classic designer). The row warns, naming each
`verify.ci_checks` entry that matches (by the policy's display name, else the definition's name) only classic
definitions: "a classic build carries no source commit, so CI cannot stand in for verify with it". A name that
matches no build policy is not warned (it may be a status). The same `definitions` reply also gives the YAML
definition's `process.yamlFilename`: for each matched YAML definition, the row also warns when that file (cleaned,
repository-relative, a leading `/` dropped, at most 200 characters, shown as text) is not matched by
`effective_ci_paths(verify.ci_paths, host)` (section 9), naming it and saying that the pack should add it to
`verify.ci_paths` (D15). No extra request is made. A failed read is a `warn` row through A2's `_ado_refusal`. No write
is probed.

### 8. Run card: waiting on reviewers (D6)

`views.py`'s run summary (the CLI `status`/`agents` card and the dashboard's run card, which read the same view) gains
one line from the run's last `ci_policies` event when `waiting_line(event["policies"])` is not empty:
`waiting on reviewers: <waiting_line>`, shown as text (never HTML) on the dashboard.
No route, tab or reviewer identity is added.

### 9. The CI-paths floor on Azure Repos (D15)

`ci_evidence.py` keeps `CI_PATHS_FLOOR = (".github/workflows/**",)` and gains
`AZURE_CI_PATHS_FLOOR = ("azure-pipelines*.yml", ".azure-pipelines/**", ".azuredevops/**")`.
`effective_ci_paths(pack_paths, host="")` (C7) returns, in order and each once, the GitHub floor, then
`AZURE_CI_PATHS_FLOOR` when `host == forge.AZURE_REPOS`, then the pack's own `verify.ci_paths`. A pack can add paths
but never drop either floor. Its two callers pass `cfg.hosts.forge`: `conformance.py`'s check (a change to one of
these paths makes the verify gates run in full and CI no evidence for it) and `ci_lane.py`'s fix session (its
`forbid` list, so a CI fix may not edit the pipeline). A GitHub repository's list, and so its behaviour, is
unchanged. A pipeline file under any other name or folder (`yamlFilename` can name any path) is covered by `doctor`'s
warning (section 7) and the pack's `verify.ci_paths`, not by the engine: `validate` stays offline (D5).

### 10. Docs, changelog, version, pack

- `CHANGELOG.md` (`Added`: CI on Azure Repos; `Changed`: `verify.evidence: ci` allowed on Azure Repos, and the
  Azure Pipelines paths added to the CI-paths floor on Azure Repos), version
  `3.65` in `pyproject.toml` and `pack.ENGINE_VERSION`.
- `CLAUDE.md` and `ARCHITECTURES.md`: the A4 paragraph (the `azure_checks.py` pure module, `ci_queue_lane.py`, the
  events, the Azure floor in `ci_evidence.py`).
- `docs/agentflow-playbook.md`: §8 (CI on Azure Repos: the queue, the early draft's queue, the `[WIP]` fallback,
  evidence through `parameters`, the Azure Pipelines paths in the CI-paths floor and the `doctor` warning for a
  pipeline file outside them), §12 (troubleshooting `ci_queue_refused`, `unproven`), §14 (no new key; the `verify.evidence` line no
  longer says "GitHub only" if it does).
- `docs/specs/agentflow-azure-devops-proposal.md`: §3's "Kept as a safety net" paragraph, its `checks_at(sha)` row
  and Open Question 3 already record D1, D2 and D5 (edited with this spec); the build adds nothing there.
- No pack key is added, so the four config-key obligations do not apply.

## Contracts

### Contracts this module provides

No route, dashboard payload or CLI output changes beyond the run card line (section 8) and the new `doctor` row.

**C1. `forge.py` changes** (additive; every existing caller keeps working):

```python
@dataclass(frozen=True)
class Policy:
    evaluation: str          # the evaluation's GUID, lower-cased
    kind: str                # "build" | "status" | "other"
    name: str                # cleaned, at most 200 characters
    state: str               # a Check bucket: "pass" | "fail" | "pending" | "skipping" (never "cancel")
    blocking: bool = True
    expired: bool = False
    build: int | None = None # the build the evaluation names (context.buildId), if any

class CommitChecks(NamedTuple):
    check_runs: list[dict] | None
    statuses: list[dict] | None
    unproven: tuple[str, ...] = ()    # new: names of builds whose parameters proved no sha (at most 20)

class Requeue(NamedTuple):            # new: what one requeue did
    verdict: str                      # "queued" | "refused" | "retry"
    status: int | None = None         # the HTTP status of a "refused" or "retry" reply; None otherwise

class Forge(Protocol):
    def checks_at(self, wt: Path, sha: str, *, url: str = "") -> CommitChecks: ...   # gains url
    def mark_ready(self, wt: Path, url: str, *, title: str | None = None) -> None: ...  # gains title
    def policies(self, wt: Path, url: str) -> list[Policy] | None: ...           # new
    def requeue(self, wt: Path, url: str, evaluation: str) -> Requeue: ...       # new
    def publish_wip(self, wt: Path, url: str, title: str) -> None: ...           # new
```

`CommitChecks(a, b)` still builds (and equals `CommitChecks(a, b, ())`), but the third field breaks unpacking: the one
caller that unpacks it, `CILane._ci_evidence`'s `judge(*checks_at(...), names)` (`ci_lane.py:361`), becomes
`judge(found.check_runs, found.statuses, names)`. `GitHubForge`: `checks_at` ignores `url`; `policies` returns `None` with no
call; `requeue`, `publish_wip` and
`mark_ready` with a `title` raise `HostError(NOT_ON_GITHUB)` (C5) with no call (the engine never makes them for a
GitHub forge); `mark_ready` without a title is today's `gh` argv.

**C2. `azure_checks.py`** (pure): section 1's names, `PARAMETERS_MAX = 64 * 1024`, `PARAMETERS_DEPTH = 8`,
`QUEUE_MAX = 3`, `POLICIES_MAX = 20`, `FAILED_RECORDS_MAX = 5`, `LOG_LINES_MAX = 2000`, `UNREAD = "unread"` (the
`result` a failed build read passes to `policy`). Its signatures:

```python
def policy(row: object, result: object = None) -> forge.Policy | None: ...
def status_check(row: object) -> forge.Check | None: ...
def status_checks(rows: object) -> list[forge.Check]: ...
def build_link(remote: forge.Remote, build_id: int) -> str: ...
def build_of(link: str) -> str | None: ...
def source_commit(parameters: object) -> str | None: ...
def requeue_verdict(kind: str, status: int | None) -> Literal["refused", "retry", "auth"]: ...
def to_queue(policies: Sequence[forge.Policy], queued: Sequence[str], sha: str) -> list[forge.Policy]: ...
def other_rows(policies: Sequence[forge.Policy]) -> list[dict]: ...
def waiting_line(rows: object) -> str: ...
```

It imports `forge` (the pure protocol module) and nothing that runs a host. Every function never raises on any input.

**C3. `forge_azure.AzureForge`**: section 2's table. `checks_at`, `job_of`, `failed_log` and `policies`' build reads
never raise (`policies` raises `HostError` only when the evaluations list itself cannot be read; `checks` raises it
when its PR, evaluations or statuses read fails; `requeue` only for the `auth` verdict or an unreadable token or
connection; `publish_wip` and `mark_ready` on any failed `PATCH`). No `HostError` text holds a token, a header or
reply text.

**C4. `ci_queue_lane.CIQueueLane`** (an `Executor` mixin): `queue_builds(key, url) -> Literal["ok", "stopped"]` and
`queue_early(key, url, sha) -> None` (never raises; the early draft's, D16), section 4. It reads events through
`self.run`, calls only `Forge` methods, and imports no host module. `feature_lane.open_early_pr` calls `queue_early`
after `pr_opened`, only when `cfg.hosts.forge == forge.AZURE_REPOS`.

**C5. Messages** (fixed texts):

| Name | Text |
|---|---|
| `forge_azure.RERUN_NEEDS_PR` | `On Azure Repos a build is run again through its pull request's policy, not by its check.` |
| `forge_github.NOT_ON_GITHUB` | `That call is for Azure Repos only, so agentflow does not make it on GitHub.` |
| `_report` line, Azure | `Not an Azure Pipelines build, so no log: <link or "no link">` |
| `ci_round` note, Azure, nothing to requeue | `no code change, and no failed check can be run again on Azure Repos` |
| `doctor`, `ado ci checks` warn | `<names> match only classic pipelines: a classic build carries no source commit, so CI cannot stand in for verify with it` |
| `doctor`, `ado ci checks` warn, pipeline file | `<file> is the pipeline of a build that verify.ci_checks names but verify.ci_paths does not cover it, so a run could edit the pipeline that judges it: add it to verify.ci_paths` |

`forge_azure.NOT_YET_CI` and `integrations.AZURE_EVIDENCE_CI` are removed with their assertions.

**C6. Events** (`state.py` `REQUIRED` rows; no new state handler):

| Event | Fields | When |
|---|---|---|
| `ci_queued` | `key`, `sha` (`_pushed_sha()`), `evaluation` (a `Policy.evaluation`), `name` (its `Policy.name`), `why` (`draft`, `expired`, `rerun`, `early`); `REQUIRED`: `("key", "sha", "evaluation")` | each successful requeue (section 4, `queue_early` for `early`, and `_rerun` on Azure) |
| `ci_queue_refused` | `key`, `sha`, `evaluation`, `name`, `status` (the `int` 400, 403 or 409, from `Requeue.status`), `early` (`true`, only on the early draft's; absent otherwise); `REQUIRED`: `("key", "sha", "status")` | a definite refusal (D2, D16) |
| `early_pr_failed` | today's (`phase`, `reason`), plus `queue: true` only when the failure was `queue_early`'s (the PR is open) | section 4 (D16) |
| `ci_wip_published` | `key`, `url`, `sha` (`_pushed_sha()`, `""` when none); `REQUIRED`: `("key", "url")` | the fallback published the PR |
| `ci_policies` | `key`, `sha`, `policies` (`other_rows`: at most 20 `{"name": str, "state": str, "blocking": bool}`); `REQUIRED`: `("key", "policies")` | the `other` policies changed (D6, section 3) |
| `ci_evidence_missing` | today's, plus `unproven` (a list of at most 20 names) only when `CommitChecks.unproven` is not empty, so GitHub's event is unchanged | section 5 |

A GitHub run's events are byte-identical to today's.

**C7. `ci_evidence.py` changes** (pure; section 9, D15):

```python
CI_PATHS_FLOOR = (".github/workflows/**",)                                             # unchanged
AZURE_CI_PATHS_FLOOR = ("azure-pipelines*.yml", ".azure-pipelines/**", ".azuredevops/**")  # new
def effective_ci_paths(pack_paths: Sequence[str] | None, host: str = "") -> list[str]: ...  # gains host
```

`host` is a forge name as a plain string (`"azure_repos"`, the value of `forge.AZURE_REPOS`); `ci_evidence.py` imports
no forge module, and any other value (`""` included) gives today's list, so existing callers and GitHub are
unchanged. `config.Verify.ci_paths`'s default stays `CI_PATHS_FLOOR` (the Azure paths are added at read time, never
written to a pack or shown as a pack value), so no config key changes.

### Contracts this module needs

- A3's `AzureForge` internals (`_where`, `_open`, `_get_pr`, the URL check, the repository GUID cache, which now also
  keeps the project GUID), `pr_merge_state`, `fake_ado.FakeAdo.repos`.
- A2's `ado_http.request`/`pages`, `AdoError` (`kind`, `status`), `ado_http.redact`, `doctor._ado_refusal`.
- `ci_evidence.judge` and the row shapes it reads (unchanged).
- `forge.Remote` (`host`, `org`, `project`) for `build_link`; `forge.Check` and `forge.HostError` (unchanged).
- `CILane._pushed_sha()`, the `hitl_approved` cut `CILane._rounds` uses, `_ci_raise`, and `views.py`'s run summary.

No other spec names a contract it needs from issue-158 yet (no "Contracts this module needs" row mentions it).

## Commands

```bash
# While working (the files a task touched)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_azure_checks.py agentflow/tests/test_forge_azure.py agentflow/tests/test_ci_queue_lane.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ci_lane.py agentflow/tests/test_ci_evidence.py agentflow/tests/test_forge.py agentflow/tests/test_host_seams.py --import-mode=prepend -q
uvx ruff@0.17.4 check .

# Before the PR
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q
bin/agentflow validate
```

(The plan names the existing CI test files; `test_ci_lane.py` stands for wherever `watch_ci` is tested today.)

## Project structure

```
agentflow/azure_checks.py         → new: C2 (pure)
agentflow/ci_queue_lane.py        → new: C4 (Executor mixin)
agentflow/forge.py                → C1: Policy, CommitChecks.unproven, the protocol's new methods and keywords
agentflow/forge_github.py         → C1: url/title keywords, policies → None, NOT_ON_GITHUB
agentflow/forge_azure.py          → C3: the CI methods; NOT_YET_CI removed; project GUID cached
agentflow/ci_lane.py              → section 3: no _ci_unwatched on new runs, queue in _wait, _ready title, _rerun, _report, evidence url
agentflow/lanes.py                → Executor gains CIQueueLane
agentflow/config.py, integrations.py → the verify.evidence error on Azure Repos removed
agentflow/ci_evidence.py          → C7: AZURE_CI_PATHS_FLOOR, effective_ci_paths(host)
agentflow/conformance.py          → section 9: passes cfg.hosts.forge to effective_ci_paths
agentflow/feature_lane.py         → open_early_pr calls queue_early (section 4, D16)
agentflow/doctor.py               → section 7's row (classic pipelines, pipeline files outside the floor)
agentflow/views.py                → section 8's line
agentflow/state.py                → C6 REQUIRED rows
agentflow/tests/fake_ado.py       → stateful CI routes (section "Testing strategy")
agentflow/tests/test_*.py         → see Testing strategy
CHANGELOG.md, pyproject.toml, agentflow/pack.py, CLAUDE.md, ARCHITECTURES.md, docs/agentflow-playbook.md,
docs/specs/agentflow-azure-devops-proposal.md
```

## Testing strategy

No test calls Azure or GitHub. Every Azure test uses `fake_ado.FakeAdo` with the `AGENTFLOW_ADO_BASE` seam and the
sentinel token.

- **`fake_ado.py`** gains stateful CI routes for the A3 repository: policy evaluations per PR (build, status-check and
  reviewer types), the requeue `PATCH` (a scripted build lifecycle per evaluation: queued → running → a scripted
  result; scriptable refusal with 400/403/409 and transient 429/5xx/drop), PR and commit statuses, builds by id and by
  `branchName`, with `parameters` naming the PR's source commit at queue time, the timeline and logs (JSON lines, with
  `startLine`/`endLine`). A draft PR's evaluation never starts a build by itself; a published one does on publish and
  on push (Assumption 5).
- **`test_azure_checks.py`** (pure, tables): every row of D3's bucket table; unknown status or type; the name
  fallbacks and cleaning; `status_check` mapping and the newest-by-id rule; `targetUrl` accepted and refused forms;
  `build_link`/`build_of` round trip and hostile links; `source_commit` with the sha, another sha, upper-case hex,
  missing key, non-JSON, not a string, 64 KiB + 1, nesting 9 and 10 000 deep, a top-level list, a 39- and 41-character
  value — none raises; `requeue_verdict` for 400/401/403/409/429/500/503 and `network`; `to_queue` (first queue,
  already queued, expired under and at `QUEUE_MAX`, `notApplicable`, order).
- **`test_forge_azure.py`** (fake server): `checks` (`None` with nothing, `None` on `conflicts`, builds and statuses
  mapped, reviewer policies left out, status-check policy without a status left out); `checks_at` (a build naming the
  sha counted with the policy's name, another sha left out, no `parameters` → `unproven`, commit statuses mapped,
  `notApplicable` left out, a failed side `None`, no `url` → no request); `failed_log` (only failed Task records, at
  most 5, the tail via `startLine`, the token redacted, a failure is one line); `requeue` verdicts and a non-GUID id
  sending nothing; `publish_wip` and `mark_ready(title=)` request bodies; `rerun` raises `RERUN_NEEDS_PR`; a URL of
  another repository is refused before any request.
- **`test_ci_queue_lane.py`**: queued once per (sha, evaluation); nothing while Azure's head lags the pushed sha, while
  `CONFLICTING`, or once `ci_wip_published` exists; a transient error records nothing and the next poll queues; a 401
  stops `blocked`; a refusal records `ci_queue_refused` then `ci_wip_published` with a `[WIP] ` title; a failed
  publish stops `blocked` and the retry publishes from the recorded refusal; `queue_early`: queued with `why: early`
  under the early key, a refusal is `ci_queue_refused` with `early: true` and no `ci_wip_published`, a later `ci`
  step ignores that refusal when choosing the fallback and tries the policy for its own sha, a `HostError` is
  `early_pr_failed` with `queue: true` and never a stop, no evaluation listed yet queues nothing, and the same sha is
  not queued again by the `ci` step.
- **`test_ci_evidence.py`**: `effective_ci_paths` with `host="azure_repos"` holds both floors first, once each and in
  order, then the pack's paths; any other `host` (and none) is today's list, so a GitHub list is byte-identical; a
  pack cannot drop either floor. A conformance case: a run on Azure Repos that changes `azure-pipelines.yml` or a file
  under `.azuredevops/` is never left to CI evidence, while the same change on GitHub is not matched; the CI fix
  session's `forbid` holds the Azure paths on Azure only.
- **End to end** (`fake_agent.py` script on the A3 Azure Repos fixture repository, the loopback remote and the fake
  server), one test per acceptance criterion: (1) draft → `ci_queued` → build fails → fix round from the log (the fix
  prompt holds the log tail) → pushed → `ci_queued` for the new sha → passes → `pr_marked_ready`, the PR still a draft
  until then; (2) a refused requeue → `ci_queue_refused` → `ci_wip_published` → CI watched → `mark_ready` drops the
  prefix (the fake's last PR title has none); (3) `verify.evidence: ci`: a build naming the pushed sha gives
  `ci_evidence`; one naming another sha, or with no `parameters`, gives `ci_evidence_missing` (with `unproven` for the
  latter) and the local full verify; (4) a PR the fake marks `conflicts` goes through `_conflict_sync` (`ci_synced`)
  and is queued again after the sync's push; (5) hostile `parameters` (deep nesting, 1 MiB, non-JSON) and a hostile
  timeline never crash the watch; (6) a flake: the fix session changes nothing, the build is requeued
  (`ci_queued` `why: rerun`, `ci_round` `rerun`); only a status failed → `ci_round` `action: fix`.
- **Validate:** `verify.evidence: ci` on an Azure Repos repository gives no message; `ci.auto_merge` and
  `ci.keep_mergeable` still error.
- **Doctor:** the `ado ci checks` row warns for a name only a classic definition matches, is `ok` for YAML, is absent
  without `verify.evidence: ci`, and is a `warn` on a failed read. It also warns for a matched YAML definition whose
  `yamlFilename` the effective `verify.ci_paths` does not cover (a hostile name is cleaned and shown as text), and is
  `ok` once the pack adds it or the file is under the floor (`azure-pipelines.yml`, `.azure-pipelines/ci.yml`).
- **Views:** the run card shows `waiting on reviewers: …` from the last `ci_policies` and nothing without one.
- **Unchanged GitHub:** the explain golden files byte-identical; the `gh` argv assertions of `test_forge.py` and the CI
  tests unchanged. Assertion edits allowed: the A3 tests asserting `ci_not_watched` on a new Azure run, `NOT_YET_CI`,
  and the `verify.evidence` `validate` error on Azure Repos.
- **Secrets:** after each Azure test, `fake_ado.leaks` over the run dir, the state dir, the captured argv and the agent
  and gate env (the CI fix session's included) finds no sentinel.

## Boundaries

- **Always:** the runner is the only writer to Azure Repos; every Azure call goes through `ado_http`; replies,
  `parameters`, status URLs and build logs are untrusted; GitHub behaviour is unchanged; plan and review with
  `security-and-hardening` and the `security-auditor` agent (`forge*.py` and `ado_*.py` are in the security overlay's
  paths since A3).
- **Ask first:** any new config key; any change to `ci_evidence.judge`'s rules; any change to the engine floor or to
  what `run_env.py` passes to agents and gates (D15's Azure paths are the one change to the CI-paths floor this spec
  makes, and a human approved it); publishing a PR in any way other than D1's fallback.
- **Never:** mark a PR ready, or drop the `[WIP] ` prefix, before CI is green and the evidence holds; count a build
  as evidence without `parameters` naming the pushed sha; take a URL from a reply to call it; set `bypassPolicy` or
  auto-complete; let an agent or a gate call Azure DevOps; edit `.agentflow/**` in a run.

## Success criteria

- [ ] On the fake server, a draft PR's build is queued by the runner, fails, gets a fix round from its log, is
      requeued, and passes; each queue is a `ci_queued` event, and the PR is marked ready only after the pass.
- [ ] A refused requeue (400/403/409) records `ci_queue_refused` and takes the `[WIP]` fallback chosen from that event;
      the prefix is removed only by the `mark_ready` that follows a green CI. A transient failure records nothing and
      is retried at the next poll.
- [ ] `verify.evidence: ci` accepts a build whose `parameters` names the pushed sha and rejects one that names another
      sha or has no `parameters` (`unproven` in `ci_evidence_missing`).
- [ ] A conflicting PR goes through the existing `_conflict_sync` path.
- [ ] Hostile `parameters` (deep nesting, huge, non-JSON) and a hostile timeline or status never crash the watch.
- [ ] A failed status (not a build) that nothing can requeue counts as a fix round.
- [ ] `doctor` warns when a `verify.ci_checks` name matches only classic pipelines; `validate` accepts
      `verify.evidence: ci` on Azure Repos and makes no network call.
- [ ] The run card shows "waiting on reviewers" from the recorded non-check policies, with no reviewer identity.
- [ ] On an Azure Repos repository the effective CI-paths floor holds `azure-pipelines*.yml`, `.azure-pipelines/**` and
      `.azuredevops/**` besides `.github/workflows/**`, and `doctor` warns for a named build's `yamlFilename` that
      `verify.ci_paths` does not cover; a GitHub repository's floor is unchanged.
- [ ] With `ci.early_pr_after`, the early draft's build policies are queued once on the fake server (`ci_queued`
      `why: early`); an early refusal is `ci_queue_refused` with `early: true`, publishes nothing and never stops the
      run.
- [ ] GitHub repositories unchanged (explain golden files byte-identical, `gh` argv unchanged); the sentinel token
      appears nowhere; `uvx ruff@0.17.4 check .` passes; version `3.65` and a `CHANGELOG.md` line.

## Out of scope (deferred)

- Completing the PR (`merge`, async completion), `ci.auto_merge`, `sync-prs`/`ci.keep_mergeable`, `merged_branches`,
  `branch_merged` and reading the policies again after `mark_ready` for an auto-merge lane: **A5**. Reviewer approvals
  stay a human's job.
- Statuses posted to a PR iteration (not to a commit) as evidence: they carry no sha the runner can check; only commit
  statuses and builds count in A4.
- A finer view of reviewer policies (a route, a tab, who must approve): **A8** if wanted.
- Classic (designer) pipelines as evidence: never, by the proposal (OQ3); `doctor` warns.
- Entra tokens: **A9**.

## Decisions

| # | Decision |
|---|---|
| D1 | A refused requeue takes the `[WIP]` path for every pack: publish the PR with a `[WIP] ` title prefix, watch CI as usual, and remove the prefix (the real `mark_ready`) only once CI is green and, with `verify.evidence: ci`, the evidence holds. The "ready once green" rule is never relaxed. This replaces proposal §3's "every other pack keeps the draft". (idea q1) |
| D2 | Only a definite refusal of the requeue `PATCH` (HTTP 400, 403, 409) records `ci_queue_refused`. A 401 is the token stop (`blocked`); a network error, timeout, 429 or 5xx is retried at the next poll and never counts as refused. (idea q2) |
| D3 | `partiallySucceeded` and `canceled` builds are `fail`; `notApplicable` is `skipping` and never requeued; an expired evaluation is `pending` and requeued like a draft's build; optional build policies count like blocking ones. (idea q3) |
| D4 | A status-check policy with no posted status is not a check yet: it neither blocks nor passes; once a status is posted it is a check like any other. A `verify.ci_checks` name that never reports takes the existing `ci_evidence_missing` path. (idea q4) |
| D5 | The classic-pipeline warning lives in `doctor`, which already makes read-only Azure probes; `validate` stays offline. At run time a named check whose build has no `parameters` is never evidence and is recorded as `unproven`. (idea q5) |
| D6 | The watch records the non-check policies' names and states (no reviewer identity) as `ci_policies`, and the run card shows one "waiting on reviewers" line from the last one; no new route or tab. (idea q6) |
| D7 | The requeue runs in the `ci` step's watch, at each poll, for the sha the runner pushed last, only while the PR is a draft, Azure's head equals that sha and the PR is not conflicting; once per (sha, evaluation), plus at most `QUEUE_MAX` (3) for an expired one. One place covers `finish`'s open, the fix rounds and the syncs, and a build of a head Azure has not caught up with is never queued. |
| D8 | `checks` is `None` while `mergeStatus` is `conflicts`, and nothing is queued then, so the existing `ci.appear_min` → `_mergeable` → `_conflict_sync` path runs unchanged and a requeue on a conflicting PR is never misread as a refusal. |
| D9 | A build's link is built by the engine from the origin and the integer build id; a status's `targetUrl` is kept only as a checked `https://` link for display and is never fetched. |
| D10 | `checks_at` gains a `url` keyword (the PR is needed to list its merge-ref builds); builds become `check_runs` rows named by their build policy, commit statuses become `statuses` rows; `judge` is unchanged. |
| D11 | `failed_log` reads only failed `Task` records (at most 5), each log's last 2000 lines through `startLine`, and never raises; the prompt's tail stays `context.gate_output_lines`. |
| D12 | On Azure a rerun requeues the failed checks' build policies (each a `ci_queued`, `why: rerun`); when only statuses failed, nothing can be requeued and the round is a `ci_round` with `action: fix`, so `ci.fix_rounds` bounds it. `Forge.rerun` is not used on Azure. |
| D13 | `validate` drops the `verify.evidence: ci` error for Azure Repos; `ci.auto_merge` and `ci.keep_mergeable` stay errors until A5. |
| D14 | Once the PR is published by the fallback, the runner queues nothing more: Azure evaluates build validation on a published PR's pushes by itself (Assumption 5). |
| D15 | For an `azure_repos` forge the CI-paths floor also holds `azure-pipelines*.yml`, `.azure-pipelines/**` and `.azuredevops/**` (`ci_evidence.AZURE_CI_PATHS_FLOOR`, added by `effective_ci_paths(…, host)`; a pack adds to it, never drops it), so a run is never judged by a pipeline it edited. A pipeline file under another name is `doctor`'s warning (the `ado ci checks` row: a named YAML build's `yamlFilename` that `verify.ci_paths` does not cover) and the pack's `verify.ci_paths`; `validate` stays offline (D5). (OQ1, A) |
| D16 | `open_early_pr` queues the early draft's build policies once on Azure, best effort (`CIQueueLane.queue_early`): each queue is `ci_queued` with `why: early`, a refusal is `ci_queue_refused` with `early: true` and takes no `[WIP]` fallback (nothing is published before `finish`'s audit), and any failure is `early_pr_failed` with `queue: true`, never a stop. The `ci` step still queues the final head (D7) and ignores an early refusal when it chooses the fallback. (OQ2, A) |

## Open Questions

None open.

**Resolved (2026-12-10, grilling, each as recommended)**

- **Q1 — The CI-paths floor on Azure Repos.** Option A: the floor also holds `azure-pipelines*.yml`,
  `.azure-pipelines/**` and `.azuredevops/**` for an `azure_repos` forge, and `doctor` also warns for a named YAML
  build whose `yamlFilename` `verify.ci_paths` does not cover (D15; section 9, section 7, C5, C7, Testing strategy,
  Boundaries, Success criteria). The floor's `*` does not cross `/` and `.yaml` is not listed: a pipeline under any
  other name is `doctor`'s warning and the pack's `verify.ci_paths`.
- **Q2 — Queueing on the early draft.** Option A: `open_early_pr` queues the build policies once, best effort, with
  `ci_queued` `why: early`, `ci_queue_refused` with `early: true` and no `[WIP]` fallback, and any failure as
  `early_pr_failed` with `queue: true`, never a stop (D16; section 4, C4, C6, Testing strategy, Success criteria).

**Resolved (2026-12-10, API review)**

- Checked section 1–5 and 8 and C1–C6 against `forge.py`, `forge_azure.py`, `ado_http.AdoError`, `ci_lane.py` and
  `ci_evidence.judge`; no new question. Made exact, with no decision record changed: every `azure_checks` signature
  (C2), `policy` taking the build's `result` and a failed build read being `pending` (never a pass, as `checks_at`'s
  unreadable side is), `status_checks` (newest per name), `to_queue`'s `queued` as evaluation ids since the step's
  last `hitl_approved`, `other_rows`/`waiting_line` over the `ci_policies` rows, `requeue` returning
  `forge.Requeue(verdict, status)` so `ci_queue_refused.status` has a source, `checks`' raise rule, the builds query
  and that a failed evaluations read makes `check_runs` `None`, and the `CommitChecks` unpacking at
  `ci_lane.py:361` that the new `unproven` field breaks. Open Questions 1 and 2 stay for the grilling step.

## Next step

A human approves this spec (`Status: proposed` → `approved`; both Open Questions are resolved), then
`writing-plans`. The work touches the security overlay's paths (`forge*.py`, `ado_*.py`; untrusted
`parameters`, logs and status URLs), so the plan adds `security-and-hardening` and the review uses the
`security-auditor` agent.
