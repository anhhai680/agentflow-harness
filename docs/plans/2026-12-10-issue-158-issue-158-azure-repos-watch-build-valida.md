# Azure Repos: watch build validation, fix failed builds, record CI evidence (Azure DevOps A4) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On an Azure Repos repository the `ci` step watches the PR's build-validation policies and statuses with the
same `watch_ci` loop as on GitHub. It queues the draft's builds itself and falls back to `[WIP]` when Azure refuses. It
fixes failures from the build log, and it accepts `verify.evidence: ci` only for builds whose `parameters` name the
pushed sha.

**Architecture:** A pure rule module `agentflow/azure_checks.py` (buckets, names, links, `parameters`, requeue verdicts,
what to queue, the reviewer line) is used by three actors: `forge_azure.py` (the Azure REST reads and writes behind
the `Forge` protocol), a new `Executor` mixin `agentflow/ci_queue_lane.py` (queueing per poll, the `[WIP]` fallback,
the early draft's queue) and `ci_lane.py` (the watch, ready, rerun, report and evidence on Azure). `forge.py` gains
the additive C1 contract, and `ci_evidence.py` gains the Azure CI-paths floor.

**Tech Stack:** Python 3.12, stdlib + `pyyaml` only; tests with pytest, `fake_ado.FakeAdo` (the `AGENTFLOW_ADO_BASE`
seam) and `fake_agent.py`. No test calls Azure or GitHub.

**Spec:** `docs/agentflow-issue-158-proposal.md` (sections 1–10, Contracts C1–C7, Decisions D1–D16). The design
behind it is `docs/specs/agentflow-azure-devops-proposal.md` §3, §5 and §8.

## Global Constraints

- Engine dependencies stay stdlib + `pyyaml>=6`. No new third-party import.
- Azure DevOps REST API `7.1` (`ado_http.API_VERSION`). Every Azure call goes through `ado_http.request` or `ado_http.pages`.
- `azure_checks.py` and `ci_queue_lane.py` import no host module (`forge_azure`, `ado_http`, `ado_auth`, `forge_github`). `azure_checks.py` reads no file, clock, process or network, and none of its functions raises on any input.
- Pinned type ids (Assumption 3, confirmed against Microsoft's policy-type list: "Build" and "Status"): `BUILD_POLICY = "0609b952-1397-4640-95ec-e00a01b2c241"`, `STATUS_POLICY = "cbdc66da-9728-4af8-aada-9a5a32e4a226"`.
- Limits: `PARAMETERS_MAX = 64 * 1024`, `PARAMETERS_DEPTH = 8`, `QUEUE_MAX = 3`, `POLICIES_MAX = 20`, `FAILED_RECORDS_MAX = 5`, `LOG_LINES_MAX = 2000`, `UNREAD = "unread"`; names cleaned to at most 200 characters; `unproven` at most 20 names; a status `targetUrl` is kept only when it is `https://`, at most 500 characters, with no control character or whitespace.
- Fixed texts (C5), verbatim:
  - `forge_azure.RERUN_NEEDS_PR = "On Azure Repos a build is run again through its pull request's policy, not by its check."`
  - `forge_github.NOT_ON_GITHUB = "That call is for Azure Repos only, so agentflow does not make it on GitHub."`
  - `_report` on Azure: `Not an Azure Pipelines build, so no log: <link or "no link">`
  - `ci_round` note on Azure when nothing can be requeued: `no code change, and no failed check can be run again on Azure Repos`
  - doctor `ado ci checks` warning: `<names> match only classic pipelines: a classic build carries no source commit, so CI cannot stand in for verify with it`
  - doctor pipeline-file warning: `<file> is the pipeline of a build that verify.ci_checks names but verify.ci_paths does not cover it, so a run could edit the pipeline that judges it: add it to verify.ci_paths`
- `forge_azure.NOT_YET_CI` and `integrations.AZURE_EVIDENCE_CI` are removed, together with the assertions on them.
- A GitHub run is byte-identical: no `gh` argv changes, no new events, `agentflow/tests/fixtures/explain/*.txt` unchanged.
- No new config key. `verify.evidence: ci` is allowed on Azure Repos. `ci.auto_merge` and `ci.keep_mergeable` stay `validate` errors there (D13).
- Never mark a PR ready, and never drop the `[WIP] ` prefix, before CI is green and the evidence holds. Never take a URL from a reply to call it. Never set `bypassPolicy` or auto-complete.
- Version `3.65` in `pyproject.toml` and `agentflow/pack.py` (`ENGINE_VERSION`), or past whatever `main` holds when the PR is opened, plus a `CHANGELOG.md` entry.
- Security overlay: `forge*.py` and `ado_*.py` are security paths. Every reply, `parameters` value, status URL and build log is untrusted. No `HostError` text may hold a token, a header or reply text. Plan and review the work with `security-and-hardening`.
- `uvx ruff@0.17.4 check .` must print `All checks passed!` before each commit.

Test command form (used by every task): `uv run --no-project --with pyyaml --with pytest pytest <files> --import-mode=prepend -q`.

## Review Focus

1. **Two build policies with the same display name** (for example two pipelines both called `ci`). `_rerun` on Azure
   requeues every build policy whose name matches a failed check, never only the first. `checks_at` names each build
   by the policy whose `buildDefinitionId` equals the build's definition. Tests: Task 7 `test_rerun_requeues_every_policy_of_a_failed_name`; Task 5 `test_checks_at_names_builds_by_definition`.
2. **An upper-case evaluation GUID in a reply.** `Policy.evaluation` is lower-cased, so `to_queue` still matches the
   `ci_queued` events and nothing is queued twice. Test: Task 2 `test_to_queue_matches_upper_case_guid`.
3. **A status whose `targetUrl` imitates a build link** (`https://dev.azure.com/<org>/<proj>/_build/results?buildId=9`).
   `AzureForge.job_of` gives a build id only when the link equals `build_link(origin, id)` for this repository's
   `origin`, so a status from another organization is never read as a build, and a check with no build never fetches
   a log. Test: Task 5 `test_job_of_refuses_foreign_build_links`.
4. **`policies` failing inside a rerun or the policy record.** A `HostError` from `policies` in `_rerun` is the existing
   `blocked` stop ("Could not run the failed CI jobs again: …"). In the `ci_policies` record it records nothing and the
   watch goes on. Tests: Task 7 `test_rerun_policies_read_fails_blocks` and `test_policies_read_failure_records_nothing`.
5. **Hostile names in `ci_policies` reaching the dashboard.** Names are cleaned by `policy()` and shown as text.
   `waiting_line` skips rows that are not dicts or have a name that is not a `str`. `board.js` sets the line with
   `text:`, never HTML. Tests: Task 10 `test_card_waiting_line_from_hostile_rows` and the `test_dashboard_js.py` scan.

---

## File Structure

| File | Responsibility | Interface (new or changed) | Imported by |
|---|---|---|---|
| `agentflow/forge.py` | The pure host protocol (C1) | `Policy` dataclass, `CommitChecks.unproven`, `Requeue`, `Forge.checks_at(…, *, url="")`, `Forge.mark_ready(…, *, title=None)`, `Forge.policies`, `Forge.requeue`, `Forge.publish_wip` | everything that asks a forge |
| `agentflow/forge_github.py` | GitHub forge | `NOT_ON_GITHUB`; `checks_at` ignores `url`; `policies → None`; `requeue`, `publish_wip`, `mark_ready(title=…)` raise `GhError(NOT_ON_GITHUB)` | `forge.for_repo` |
| `agentflow/azure_checks.py` (new) | Pure Azure CI rules (C2) | spec §1's ten functions and its constants | `forge_azure.py`, `ci_queue_lane.py`, `ci_lane.py`, `views.py`, `doctor.py` |
| `agentflow/forge_azure.py` | Azure forge CI methods (C3) | `policies`, `checks`, `checks_at`, `job_of`, `failed_log`, `requeue`, `publish_wip`, `mark_ready(title=)`, `rerun`; `RERUN_NEEDS_PR`; `_PROJECT_IDS` cache | `forge.for_repo` |
| `agentflow/ci_queue_lane.py` (new) | Executor mixin: queueing on the draft, the `[WIP]` fallback, the early queue (C4) | `CIQueueLane.queue_builds(key, url) -> Literal["ok","stopped"]`, `CIQueueLane.queue_early(key, url, sha) -> None` | `lanes.Executor` |
| `agentflow/ci_lane.py` | The watch on Azure (§3) | `_wait` queues, `_ready` title, `_rerun`, `_report`, `_ci_evidence(…, url)`, `_record_policies` | `lanes.Executor` |
| `agentflow/ci_evidence.py` | CI-paths floor (C7) | `AZURE_CI_PATHS_FLOOR`, `effective_ci_paths(pack_paths, host="")` | `ci_lane.py`, `conformance.py`, `doctor.py` |
| `agentflow/feature_lane.py` | early draft | `open_early_pr` calls `queue_early` on Azure | — |
| `agentflow/doctor.py` | `ado ci checks` row (§7) | `_ado_ci_row(cfg, conn, token, remote) -> Check \| None` | — |
| `agentflow/views.py`, `agentflow/dashboard_ui/board.js` | run card line (§8) | card key `waiting_reviewers: str` | — |
| `agentflow/state.py` | C6 `REQUIRED` rows | — | — |
| `agentflow/config.py`, `agentflow/integrations.py` | drop the `verify.evidence` error on Azure Repos (D13) | — | — |
| `agentflow/tests/fake_ado.py` | stateful CI routes | see Tasks 4, 5, 9 | Azure tests |
| `agentflow/tests/azure_ci_stub.py` (new) | `ScriptedForge`, an in-memory Azure forge for lane tests | see Task 6 | `test_ci_queue_lane.py`, `test_azure_lane.py` |

---

### Task 1: The forge protocol's C1 additions and the GitHub side

**Depends on:** none

**Files:**
- Modify: `agentflow/forge.py:61-153` (records and `Forge` protocol)
- Modify: `agentflow/forge_github.py:296-320` (`mark_ready`, `checks_at`, new methods)
- Modify: `agentflow/ci_lane.py:361` (the `CommitChecks` unpacking)
- Test: `agentflow/tests/test_forge.py`

**Interfaces:**
- Produces: `forge.Policy(evaluation: str, kind: str, name: str, state: str, blocking: bool = True, expired: bool = False, build: int | None = None)` (frozen dataclass); `forge.CommitChecks(check_runs, statuses, unproven: tuple[str, ...] = ())`; `forge.Requeue(verdict: str, status: int | None = None)` (NamedTuple); protocol methods `checks_at(wt, sha, *, url="")`, `mark_ready(wt, url, *, title=None)`, `policies(wt, url) -> list[Policy] | None`, `requeue(wt, url, evaluation) -> Requeue`, `publish_wip(wt, url, title) -> None`; `forge_github.NOT_ON_GITHUB`.

- [x] **Step 1: Write the failing tests** in `test_forge.py`:
  - `test_commit_checks_third_field_defaults`: `forge.CommitChecks([], None) == forge.CommitChecks([], None, ())` and `.unproven == ()`.
  - `test_policy_and_requeue_defaults`: `forge.Policy("e", "build", "ci", "pass").blocking is True`, `.expired is False`, `.build is None`; `forge.Requeue("queued") == ("queued", None)`.
  - `test_github_checks_at_ignores_url`: with the fake `gh`, `checks_at(wt, sha, url="https://x")` makes the same argv as `checks_at(wt, sha)`.
  - `test_github_azure_only_calls_refused`: `policies(wt, url) is None` with no `gh` call. `requeue(wt, url, "e")`, `publish_wip(wt, url, "t")` and `mark_ready(wt, url, title="t")` each raise `forge.HostError` whose `str` is `NOT_ON_GITHUB`, with no `gh` call. `mark_ready(wt, url)` keeps today's argv.
  - `test_not_on_github_text`: `forge_github.NOT_ON_GITHUB == "That call is for Azure Repos only, so agentflow does not make it on GitHub."`

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_forge.py --import-mode=prepend -q`
Expected: FAIL (`Policy`, `Requeue` and `NOT_ON_GITHUB` are not defined).

- [x] **Step 3: Implement C1** in `forge.py` and `forge_github.py`, as the Interfaces block gives it. In `ci_lane.py:361`, replace `judge(*self._forge().checks_at(self.worktree, sha), names)` with `found = self._forge().checks_at(self.worktree, sha)` and then `judge(found.check_runs, found.statuses, names)`. `url=` is passed in Task 7. Docstrings: `checks_at` never raises; `policies` is `None` on a host with no policies.

- [x] **Step 4: Run the tests and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_forge.py agentflow/tests/test_ci_evidence_lane.py agentflow/tests/test_host_seams.py --import-mode=prepend -q`
Expected: PASS. Then `uvx ruff@0.17.4 check .` prints `All checks passed!`.

- [x] **Step 5: Commit** — `git add agentflow/forge.py agentflow/forge_github.py agentflow/ci_lane.py agentflow/tests/test_forge.py` then commit with the message "Add the forge protocol's policy, requeue and publish calls".

---

### Task 2: `azure_checks.py`, the pure rules

**Depends on:** Task 1

**Files:**
- Create: `agentflow/azure_checks.py`
- Test: `agentflow/tests/test_azure_checks.py` (create)

**Interfaces:**
- Consumes: `forge.Policy`, `forge.Check`, `forge.Remote` (`host`, `org`, `project`), `forge.AZURE_REPOS`; `ci_evidence._text` (the name cleaner: printable only, at most 200).
- Produces (C2): `BUILD_POLICY`, `STATUS_POLICY`, `PARAMETERS_MAX`, `PARAMETERS_DEPTH`, `QUEUE_MAX`, `POLICIES_MAX`, `FAILED_RECORDS_MAX`, `LOG_LINES_MAX`, `UNREAD`, and the functions:
  - `policy(row: object, result: object = None) -> forge.Policy | None`
  - `status_check(row: object) -> forge.Check | None`
  - `status_checks(rows: object) -> list[forge.Check]`
  - `build_link(remote: forge.Remote, build_id: int) -> str`
  - `build_of(link: str) -> str | None`
  - `source_commit(parameters: object) -> str | None`
  - `requeue_verdict(kind: str, status: int | None) -> Literal["refused", "retry", "auth"]`
  - `to_queue(policies: Sequence[forge.Policy], queued: Sequence[str], sha: str) -> list[forge.Policy]`
  - `other_rows(policies: Sequence[forge.Policy]) -> list[dict]`
  - `waiting_line(rows: object) -> str`

- [x] **Step 1: Write the failing tests** (parametrized tables; a helper `ev(status, type_id=BUILD_POLICY, **context)` builds an evaluation row with a GUID `evaluationId`):
  - `test_type_ids_pinned`: the two ids equal the Global Constraints values.
  - `test_bucket_table`, one parametrize row per D3 row. `approved`+`succeeded` → `pass`. `approved`+`None` (no `buildId`) → `pass`. `approved`/`rejected` + `partiallySucceeded`/`failed`/`canceled` → `fail`. `rejected`/`broken` + any → `fail`. `queued`/`running` → `pending`. `isExpired: True` or `buildIsNotCurrent: True` with `approved` → `pending` and `expired is True`. `notApplicable` (also with `isExpired: True`) → `skipping` and `expired is False`. `approved` + `UNREAD` → `pending`. `approved` + an unknown result word → `pending`.
  - `test_kind_from_type`: `BUILD_POLICY` → `build`, `STATUS_POLICY` → `status`, a reviewer type id or a missing type → `other`.
  - `test_policy_rejects`: not a dict, no `evaluationId`, a non-GUID id and an unknown `status` each give `None`. The GUID comes back lower-cased.
  - `test_policy_name_fallbacks`: `settings.displayName`, then `context.buildDefinitionName`, then `type.displayName`, then `Build 7` (from `buildDefinitionId: 7`). A name holding `"\x1b[31m"` or 300 characters is cleaned to printable text of at most 200 characters.
  - `test_policy_blocking_and_build`: `isBlocking` missing → `True`, `False` → `False`, `"no"` → `True`. `context.buildId: 12` → `12`, `"12"` or `True` → `None`.
  - `test_status_check_mapping`: `succeeded`→`pass`; `failed`/`error`→`fail`; `pending`/`notSet`→`pending`; `notApplicable`→`skipping`. The name is `genre/name`, or just `name` with no genre. A row with no integer `id`, no name or another state gives `None`.
  - `test_status_target_url`: `https://ok/x` kept. `http://…`, a URL of 501 characters, one with a space and one with `\n` each give `link == ""`.
  - `test_status_checks_newest_per_name`: two rows named `a/b` with ids 3 and 9 → the one with id 9. The result is sorted by name. `status_checks("x") == []` and `status_checks({"value": 5}) == []`.
  - `test_build_link_round_trip`: `build_link(Remote(host="azure_repos", org="contoso", project="Fab rikam", …), 42) == "https://dev.azure.com/contoso/Fab%20rikam/_build/results?buildId=42"`, and `build_of(that) == "42"`. The visualstudio form uses `https://contoso.visualstudio.com/…`. `build_of` gives `None` for `"…?buildId=42&x=1"`, `"…?buildId=-1"`, `"…?buildId=0x2a"`, `""` and `"javascript:…"`. Use the same `Remote` field names as `forge.Remote`.
  - `test_source_commit` (each case asserts that no exception escapes):
    - a JSON string holding `system.pullRequest.sourceCommitId` = 40 hex → that sha, lower-cased (from upper-case input too);
    - another sha → that sha;
    - a missing key, non-JSON, a non-`str` value (`None`, `{}`, `b"…"`) → `None`;
    - a string of `PARAMETERS_MAX + 1` bytes → `None`;
    - nesting 9 deep and nesting 10 000 deep (`"[" * 10000`) → `None`;
    - a top-level list, a 39-character value and a 41-character value → `None`.
  - `test_requeue_verdict`: 400, 403 and 409 → `refused`. 401 → `auth`. 429, 500, 503 → `retry`. `("network", None)` → `retry`. `("policy", 403)` → `refused` (status first). 404 → `retry`.
  - `test_to_queue`:
    - a build policy not yet queued is due;
    - one already queued once is not;
    - an `expired` policy queued 2 times is due, and at 3 (`QUEUE_MAX`) it is not;
    - a `skipping` policy and kinds `status` and `other` are never due;
    - the result is sorted by evaluation id.
  - `test_to_queue_matches_upper_case_guid` (Review Focus 2): a policy built by `policy()` from an upper-case `evaluationId`, with `queued=[lower-case id]`, gives `[]`.
  - `test_other_rows`: only `other` policies, as `{"name", "state", "blocking"}`, in order, at most 20 of 25.
  - `test_waiting_line`: rows not in state `pass` joined by `", "`; 7 waiting rows → the first 5 then `" and 2 more"`; all passing → `""`; non-dict rows and non-`str` names skipped; `waiting_line(None) == ""`.
  - `test_imports_no_host_module`: an AST scan of `azure_checks.py` finds no import of `forge_azure`, `ado_http`, `ado_auth`, `forge_github`, `subprocess`, `socket` or `urllib.request`, following `test_forge.py`'s pattern.

- [x] **Step 2: Run and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_azure_checks.py --import-mode=prepend -q`
Expected: FAIL (`ModuleNotFoundError: agentflow.azure_checks`).

- [x] **Step 3: Implement `agentflow/azure_checks.py`.** Bucket order: `notApplicable` → `skipping`. Then expired/not-current → `pending`. Then `queued`/`running` → `pending`. Then `rejected`/`broken` → `fail`. Then `approved`: a `kind == "build"` policy is `fail` for a failing result word, `pass` for `succeeded` or `None`, and otherwise `pending`. A non-build `approved` is `pass`.
  - `source_commit`: check the length before `json.loads`, catch `ValueError` and `RecursionError`, and measure the depth with an iterative walk that stops past `PARAMETERS_DEPTH`.
  - `build_of`: one `re.fullmatch` per accepted form, decimal `[1-9][0-9]{0,9}`.
  - Quote segments with `urllib.parse.quote(segment, safe="")`, as `ado_http` does. `urllib.parse` is pure.
  - Every function has an outer guard that makes "never raises" true for odd input types.

- [x] **Step 4: Run and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_azure_checks.py agentflow/tests/test_host_seams.py --import-mode=prepend -q`
Expected: PASS. Then ruff.

- [x] **Step 5: Commit** — `git add agentflow/azure_checks.py agentflow/tests/test_azure_checks.py`, message "Add the pure Azure CI rules module".

---

### Task 3: The Azure CI-paths floor (C7, D15)

**Depends on:** none

**Files:**
- Modify: `agentflow/ci_evidence.py:14-41`
- Modify: `agentflow/conformance.py:422`, `agentflow/ci_lane.py:474`
- Test: `agentflow/tests/test_ci_evidence.py`, `agentflow/tests/test_conformance.py`, `agentflow/tests/test_verify_ci.py` (or wherever the CI fix's `forbid` is asserted today: grep `effective_ci_paths\|forbid` in `agentflow/tests`)

**Interfaces:**
- Produces: `ci_evidence.AZURE_CI_PATHS_FLOOR = ("azure-pipelines*.yml", ".azure-pipelines/**", ".azuredevops/**")`; `effective_ci_paths(pack_paths: Sequence[str] | None, host: str = "") -> list[str]`.

- [x] **Step 1: Write the failing tests:**
  - `test_effective_ci_paths_azure_floor`: `effective_ci_paths(["ci/**"], "azure_repos") == [".github/workflows/**", "azure-pipelines*.yml", ".azure-pipelines/**", ".azuredevops/**", "ci/**"]`. A pack that repeats a floor path gets it only once, in its floor position.
  - `test_effective_ci_paths_other_hosts_unchanged`: for `host` in `("", "github", "gitlab")` the result equals `effective_ci_paths(paths)` and today's values (`test_config.py:4099` stays as it is).
  - `test_conformance_azure_pipeline_change_not_left_to_ci`: an Azure Repos pack (`forge: {host: azure_repos}`) with `verify.evidence: ci` and a run that changed `azure-pipelines.yml`, and another that changed `.azuredevops/x.yml`. The verify gates run in full there, as a `.github/workflows` change does today. The same change in a GitHub pack is still left to CI. Model the case on the existing conformance test of `.github/workflows/**`.
  - `test_ci_fix_forbids_azure_paths_on_azure_only`: the CI fix step's `forbid` holds `azure-pipelines*.yml` on Azure Repos and not on GitHub.

- [x] **Step 2: Run and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ci_evidence.py agentflow/tests/test_conformance.py --import-mode=prepend -q`
Expected: FAIL.

- [x] **Step 3: Implement.** `host == "azure_repos"` is compared as a plain string: `ci_evidence.py` imports no forge module. Both callers pass `cfg.hosts.forge`.

- [x] **Step 4: Run and see them pass** (the same command plus the file holding the forbid test, and `agentflow/tests/test_config.py -k effective_ci_paths`). Then ruff.

- [x] **Step 5: Commit** — message "Add the Azure Pipelines paths to the CI-paths floor on Azure Repos".

---

### Task 4: The fake server's policy routes and the Azure forge's watch, requeue and publish calls

**Depends on:** Task 1, Task 2

**Files:**
- Modify: `agentflow/tests/fake_ado.py` (`ReposState`), `agentflow/tests/azure_fixture.py:18` (`_CACHES` gains `"_PROJECT_IDS"`)
- Modify: `agentflow/forge_azure.py` (`_repo_id` also caches the project GUID; new methods; `mark_ready(title=)`; `rerun`)
- Test: `agentflow/tests/test_forge_azure.py`

**Interfaces:**
- Consumes: `azure_checks.policy`, `status_checks`, `build_link`, `requeue_verdict`, `UNREAD`, `BUILD_POLICY`; `forge.Policy`, `Requeue`, `Check`.
- Produces on `AzureForge`:
  - `policies(wt, url) -> list[Policy] | None`
  - `checks(wt, url) -> list[Check] | None`
  - `requeue(wt, url, evaluation) -> Requeue`
  - `publish_wip(wt, url, title) -> None`
  - `mark_ready(wt, url, *, title=None) -> None`
  - `rerun(wt, checks)` raises `HostError(RERUN_NEEDS_PR)`
  - private `_project_id(conn, token, remote) -> str`, from the same repository `GET` as `_repo_id`, cached in `_PROJECT_IDS` under the same key.
- Produces in `fake_ado`:
  - `PROJECT_ID` (a GUID constant). The repository `GET` reply gains `"project": {"id": PROJECT_ID, "name": project}`.
  - `ReposState.add_policy(name: str = "ci", *, kind: str = "build", definition: int = 7, blocking: bool = True, results: Sequence[str] = ("succeeded",), process: int = 2, yaml: str = "azure-pipelines.yml") -> str`. It registers a branch policy and returns its evaluation id prefix. `kind` is `build`, `status` or `reviewer`. Each PR created later gets one evaluation per policy: for a build policy in a draft, `status: "queued"` with no `buildId`; for a reviewer, `status: "running"`.
  - `ReposState.refuse(evaluation: str, *statuses: int)`: the next requeues of that evaluation answer these statuses in turn. `0` means "drop the connection".
  - `ReposState.post_status(pr_id: int, genre: str, name: str, state: str, target: str = "")` posts a PR status.
  - Routes: `GET /{org}/{project}/_apis/policy/evaluations?artifactId=vstfs:///CodeReview/CodeReviewId/{PROJECT_ID}/{pr}`; `PATCH /_apis/policy/evaluations/{id}`; `GET …/pullrequests/{id}/statuses`; `GET /_apis/build/builds/{id}`.
  - A requeue starts a build: a new integer id. Its `parameters` is `json.dumps({"system.pullRequest.sourceCommitId": <PR head now>})`. It is `inProgress` on its first read and then `completed` with the evaluation's next scripted result. The evaluation is `running`, then `approved` (for `succeeded`) or `rejected`, with `context.buildId`.
  - The PR `GET` reports `lastMergeSourceCommit` from `head(branch)` at each read. When the head moved since a build was queued, that evaluation shows `buildIsNotCurrent: true`.
  - `prs[n]["mergeStatus"]` can be set by a test.
  - A PATCH with `isDraft: false`, and a later head move while published, starts a build for each build policy (Assumption 5). A draft never starts one by itself.

- [x] **Step 1: Write the failing tests** in `test_forge_azure.py` (with the existing `azure`/`FakeAdo` fixtures):
  - `test_policies_maps_evaluations`: one build, one status-check and one reviewer policy → three `Policy` rows in Azure's order, kinds `build`, `status`, `other`. The evaluations request carries `artifactId=vstfs:///CodeReview/CodeReviewId/<PROJECT_ID>/1`.
  - `test_policies_reads_settled_builds_only`: a `queued` evaluation makes no build `GET`. A settled one makes one. A build `GET` that answers 500 gives `pending` (`UNREAD`) with no raise.
  - `test_policies_none_when_none_listed`.
  - `test_checks_none_without_policies_or_statuses`.
  - `test_checks_none_on_conflicts`: `mergeStatus: "conflicts"` → `None`, and the evaluations route gets no request.
  - `test_checks_maps_builds_and_statuses`:
    - a build policy whose build failed → `Check("ci", "fail", build_link(...))`;
    - a posted status → `Check("genre/name", ...)` after the build rows;
    - a reviewer policy is not a check;
    - a status-check policy with no posted status is not a check (D4).
  - `test_checks_raises_on_failed_reads`: the PR, the evaluations and the statuses read each answering 500 → `HostError` whose text holds no `SENTINEL` and no reply text.
  - `test_requeue_verdicts`: success → `Requeue("queued", None)`. Refusals 400, 403 and 409 → `Requeue("refused", status)`. 429 and 503 → `Requeue("retry", status)`. A dropped connection → `Requeue("retry", None)`. 401 raises `HostError`.
  - `test_requeue_non_guid_sends_nothing`: `requeue(wt, url, "../x")` → `Requeue("refused", None)` and no request recorded.
  - `test_publish_wip_and_mark_ready_bodies`:
    - `publish_wip(wt, url, "[WIP] feature: demo")` sends `{"isDraft": false, "title": "[WIP] feature: demo"}`;
    - `mark_ready(wt, url, title="feature: demo")` sends `{"isDraft": false, "title": "feature: demo"}`;
    - `mark_ready(wt, url)` sends `{"isDraft": false}` (A3's body);
    - a failed PATCH raises `HostError`.
  - `test_rerun_needs_pr`: `rerun` raises `HostError` and `forge_azure.RERUN_NEEDS_PR == "On Azure Repos a build is run again through its pull request's policy, not by its check."`
  - `test_ci_calls_refuse_other_repo_url`: `checks`, `policies`, `requeue` and `publish_wip` with another repository's PR URL raise `HostError(OTHER_REPO_URL)` before any request.
  - Update the A3 assertions for `checks`, `rerun` and `failed_log` at `test_forge_azure.py:349`. The `NOT_YET_CI` constant and its test go in Task 5.

- [x] **Step 2: Run and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_forge_azure.py --import-mode=prepend -q`
Expected: FAIL.

- [x] **Step 3: Implement the fake routes and the forge methods** (spec §2's table; at most one PR `GET`, one evaluations `GET`, one statuses `GET` and one build `GET` per settled build policy, per poll):
  - Use `ado_http.pages` for the evaluations and statuses lists and `ado_http.request` for the rest.
  - A build id taken from a reply goes into a path only as `str(int)` after `policy()` checked it.
  - `requeue` checks the evaluation against `forge_azure._GUID` first, and catches `ado_http.AdoError` to map it with `requeue_verdict(exc.kind, exc.status)`. `auth` raises `HostError(str(exc))`.
  - `checks` reads `pr_merge_state` and returns `None` when `mergeable == "CONFLICTING"`.

- [x] **Step 4: Run and see them pass** — the same command plus `agentflow/tests/test_azure_repos_run.py agentflow/tests/test_azure_lane.py`. Those two still pass: the `ci` step does not watch on Azure until Task 7. Then ruff.

- [x] **Step 5: Commit** — message "Read build-validation policies and statuses, and requeue and publish, on Azure Repos".

---

### Task 5: `checks_at`, `job_of` and `failed_log` on Azure

**Depends on:** Task 4

**Files:**
- Modify: `agentflow/tests/fake_ado.py` (builds by `branchName`, timeline, logs, commit statuses)
- Modify: `agentflow/forge_azure.py` (`checks_at(wt, sha, *, url="")`, `job_of`, `failed_log`; remove `NOT_YET_CI`)
- Test: `agentflow/tests/test_forge_azure.py`

**Interfaces:**
- Consumes: `azure_checks.source_commit`, `build_link`, `build_of`, `FAILED_RECORDS_MAX`, `LOG_LINES_MAX`; `ado_http.redact`; `forge.CommitChecks`.
- Produces on `AzureForge`:
  - `checks_at(wt, sha, *, url="") -> CommitChecks` (never raises)
  - `job_of(check) -> str | None`
  - `failed_log(wt, check) -> str` (never raises)
- Produces in `fake_ado`:
  - `GET /_apis/build/builds?branchName=refs/pull/{id}/merge…`, newest first;
  - `ReposState.add_build(pr_id, *, definition=7, result="succeeded", parameters: object = <PR head>) -> int` (a build with any `parameters`, including hostile ones);
  - `ReposState.timeline(build_id, records: list[dict])` and `ReposState.log(build_id, log_id, lines: list[str])`; the logs route honours `startLine`/`endLine` and replies `{count, value}`;
  - `ReposState.commit_status(sha, genre, name, state, target="")` and `GET …/commits/{sha}/statuses`.

- [x] **Step 1: Write the failing tests:**
  - `test_checks_at_counts_build_naming_sha`: a build whose `parameters` name `sha` → one `check_runs` row `{"id": n, "name": "ci", "status": "completed", "conclusion": "success", "app": "azure-pipelines", "url": build_link(...)}`. `ci_evidence.judge(found.check_runs, found.statuses, ["ci"]).state == "met"`.
  - `test_checks_at_names_builds_by_definition` (Review Focus 1): two policies with definitions 7 and 8, named `ci` and `lint`. Each build is named by its definition's policy. A build of definition 9, which no policy names, uses the build's `definition.name`.
  - `test_checks_at_other_sha_left_out`: a build naming another sha → no row and nothing in `unproven`.
  - `test_checks_at_unproven`: builds with no `parameters`, with `"not json"`, with 1 MiB, and with nesting 10 000 deep → no row. Their names go into `unproven` once each, in first-seen order, at most 20 of 25.
  - `test_checks_at_result_words`: `partiallySucceeded`, `failed` and `canceled` give that word as `conclusion`. An `inProgress` build gives `status: "inProgress"`.
  - `test_checks_at_commit_statuses`: `succeeded`→`success`, `failed`→`failure`, `error`→`error`, `pending`/`notSet`→`pending`; `notApplicable` left out. `url` is the checked `targetUrl` or `""`. The request goes to `commits/<sha>/statuses`, never to the merge commit.
  - `test_checks_at_failed_sides`: the builds `GET` or the evaluations `GET` failing → `check_runs is None` and `unproven == ()`. The statuses `GET` failing → `statuses is None`.
  - `test_checks_at_no_url_no_request`: `checks_at(wt, sha)` → `CommitChecks(None, None, ())` and no request. A `sha` that is not 40 hex → the same, with no request.
  - `test_job_of`: `Check("ci", "fail", build_link(origin, 42))` → `"42"`. A status check with no link → `None`.
  - `test_job_of_refuses_foreign_build_links` (Review Focus 3): a link in build form for another organization or project, and a `visualstudio.com` link when the origin is `dev.azure.com`, each give `None`. `job_of` makes no request and never raises, also when `origin` cannot be resolved.
  - `test_failed_log_tail`:
    - a timeline with 7 failed `Task` records, a failed `Job` record and a succeeded `Task` gives the first 5 failed `Task` logs, each under `## <cleaned record name>`;
    - a record with `log.lineCount: 5000` is requested with `startLine=3001`;
    - a record with no integer `lineCount` is requested with no `startLine`;
    - a log line holding `SENTINEL` comes back as `[redacted]`.
  - `test_failed_log_failure_is_one_line`: a timeline `GET` answering 500 → one line starting `(Azure DevOps could not give this log: `, with no raise. A hostile timeline (`records` not a list, a record without `log`, a `log.id` of `"1/../2"`) never raises and makes no request with a non-integer path segment.
  - Remove `NOT_YET_CI`'s test (`test_forge_azure.py:362`) and assert `not hasattr(forge_azure, "NOT_YET_CI")`.

- [x] **Step 2: Run and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_forge_azure.py --import-mode=prepend -q`
Expected: FAIL.

- [x] **Step 3: Implement** spec §5 and §6.
  - The builds query is `repositoryId`, `repositoryType=TfsGit`, `branchName=refs/pull/{id}/merge`, `queryOrder=queueTimeDescending` and `$top=50`, sent with `ado_http.request` (one page, no continuation).
  - `job_of` resolves `self._where()` inside a `try` that turns `HostError` into `None`. It compares `check.link` with `build_link(remote, int(id))` built from `build_of`'s id.
  - `failed_log` reads the token once, catches `ado_http.AdoError` and `HostError` around each request, and builds its text from fixed strings and the redacted log lines.

- [x] **Step 4: Run and see them pass** — the same command plus `agentflow/tests/test_ci_evidence.py`. Then ruff.

- [x] **Step 5: Commit** — message "Read CI evidence and failed build logs on Azure Repos".

---

### Task 6: `CIQueueLane`: queueing builds on the draft, the `[WIP]` fallback and the early queue

**Depends on:** Task 1, Task 2

**Files:**
- Create: `agentflow/ci_queue_lane.py`
- Create: `agentflow/tests/azure_ci_stub.py`
- Modify: `agentflow/lanes.py:723` (add `CIQueueLane` to `Executor`'s bases)
- Modify: `agentflow/state.py:1203-1206` (`REQUIRED` rows)
- Modify: `agentflow/feature_lane.py:1486-1487` (`open_early_pr`)
- Test: `agentflow/tests/test_ci_queue_lane.py` (create), `agentflow/tests/test_state.py`

**Interfaces:**
- Consumes: `azure_checks.to_queue`; `forge.Requeue`, `Policy`, `MergeState`, `HostError`, `AZURE_REPOS`; from the `Executor`: `self.cfg`, `self.run`, `self.worktree`, `self._forge()`, `self._pushed_sha()`, `self._ci_raise(kind, key, summary)`, `self._pr_title()`; `hitl.clean_fact`.
- Produces:
  - `CIQueueLane.queue_builds(key: str, url: str) -> Literal["ok", "stopped"]`
  - `CIQueueLane.queue_early(key: str, url: str, sha: str) -> None`
  - `CIQueueLane._queued_for(key: str, sha: str) -> list[str]`: the evaluation of each `ci_queued` event for `sha` under any key, since the last `hitl_approved` of `key`, one entry per event.
  - Events: `ci_queued`, `ci_queue_refused`, `ci_wip_published`, `early_pr_failed` with `queue: true`.
  - `state.REQUIRED` gains:
    - `"ci_queued": ("key", "sha", "evaluation")`
    - `"ci_queue_refused": ("key", "sha", "status")`
    - `"ci_wip_published": ("key", "url")`
    - `"ci_policies": ("key", "policies")`
  - `azure_ci_stub.ScriptedForge(name="azure_repos")`, a test double with these attributes and calls:
    - `state: MergeState` (draft, head, mergeable), which a test sets;
    - `listed: list[Policy] | None`;
    - `verdicts: dict[str, list[Requeue | Exception]]`, the replies per evaluation;
    - `calls: list[tuple]`;
    - `publish_error: Exception | None`;
    - `checks_seq: list[list[Check] | None | Exception]`;
    - `at: CommitChecks`;
    - `pr_merge_state`, `policies`, `requeue`, `publish_wip`, `mark_ready(wt, url, *, title=None)`, `update_pr_body`, `checks`, `checks_at(…, *, url="")`, `job_of`, `failed_log`, `body_thread`, `pr_head`, `pr_mergeable`;
    - any other attribute raises `HostError`, as `test_azure_lane.StubForge` does.

- [x] **Step 1: Write the failing tests** in `test_ci_queue_lane.py`. Use the `flow_repo` fixture and `azure_fixture.setup`, and monkeypatch `forge.for_repo` to return one `ScriptedForge`. Build an `Executor` for a run already at `ship/ci` with a `pr_updated` event naming sha `S`, following how `test_azure_lane.py` reaches the step.
  - `test_queues_each_due_policy_once`: a draft at head `S` with two build policies. The first `queue_builds` → `"ok"` and two `ci_queued` events (`why: "draft"`, `sha: S`, `evaluation`, `name`). A second call queues nothing.
  - `test_expired_policy_requeued_up_to_max`: an expired policy is requeued with `why: "expired"` at most 3 times for `S`.
  - `test_nothing_while_head_lags_or_conflicting_or_published`:
    - head `T != S` → no `requeue` call;
    - `mergeable == "CONFLICTING"` → none;
    - `draft False` → none;
    - after a `ci_wip_published` event → no `pr_merge_state` call at all.
  - `test_pr_read_failure_is_no_verdict`: `pr_merge_state` raising `HostError` → `"ok"`, no event.
  - `test_transient_records_nothing_then_queues`: the first verdict `Requeue("retry", 503)` → no event. At the next call `Requeue("queued")` → one `ci_queued`.
  - `test_auth_stops_blocked`: `requeue` raising `HostError("auth text")` → `"stopped"`, and the run waits with kind `blocked` and that text.
  - `test_refusal_publishes_wip`: `Requeue("refused", 403)` → `ci_queue_refused` (`status: 403`, no `early` key), then `publish_wip(wt, url, "[WIP] " + pr_title)`, then `ci_wip_published` (`key`, `url`, `sha: S`) → `"ok"`. A later call queues nothing.
  - `test_failed_publish_blocks_and_retry_publishes`: `publish_error` set → `"stopped"` with a `blocked` stop whose summary starts `Could not publish the pull request after Azure refused to queue its build`. After `publish_error = None`, the next `queue_builds` publishes from the recorded refusal without a new `requeue` call.
  - `test_queue_early`:
    - `queue_early("verify/early_pr", url, S)` on a draft at head `S` → `ci_queued` with `why: "early"` and `key: "verify/early_pr"`;
    - a later `queue_builds("ship/ci", url)` for the same `S` queues nothing (`_queued_for` counts any key).
  - `test_queue_early_refusal_no_fallback`:
    - `Requeue("refused", 400)` → `ci_queue_refused` with `early: True`, no `publish_wip`, no `ci_wip_published`, no stop;
    - a later `queue_builds("ship/ci", …)` for a new sha `S2` queues that policy (`why: "draft"`) and does not publish.
  - `test_queue_early_failures_never_stop`: `pr_merge_state` raising `HostError`, `requeue` raising `HostError` (auth), and `policies` raising `RuntimeError` each give one `early_pr_failed` (`phase: "verify"`, `queue: True`, `reason` cleaned). The run is not stopped.
  - `test_queue_early_nothing_listed`: `listed = None` → no event.
  - `test_open_early_pr_queues_on_azure_only`: on Azure, `open_early_pr` calls `queue_early` after `pr_opened`, with the pushed sha. On GitHub (the fake `gh`) it is not called.
  - In `test_state.py`, parametrized like `test_state_requires_ci_not_watched_fields`: each new `REQUIRED` row refuses an event missing one of its fields.

- [x] **Step 2: Run and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ci_queue_lane.py agentflow/tests/test_state.py --import-mode=prepend -q`
Expected: FAIL.

- [x] **Step 3: Implement `ci_queue_lane.py`.** `queue_builds` runs in this order:
  1. Any `ci_wip_published` → `"ok"`.
  2. Any `ci_queue_refused` without `early` and no `ci_wip_published` → the fallback publish (the retry path).
  3. Spec §4's steps 2–4. A `refused` verdict records `ci_queue_refused`, publishes and stops queueing for this PR.

  `queue_early` wraps steps 2–4 in `try/except Exception` → `early_pr_failed`, with phase `key.split("/")[0]`, `reason=clean_fact(str(exc) or type(exc).__name__)` and `queue=True`. The fallback is chosen only from recorded events (proposal §3). The module imports `forge` and `azure_checks` only, plus typing.

- [x] **Step 4: Run and see them pass** — the same command plus `agentflow/tests/test_azure_lane.py agentflow/tests/test_host_seams.py`. Then ruff.

- [x] **Step 5: Commit** — message "Queue Azure build policies for the draft pull request, with the WIP fallback".

---

### Task 7: The `ci` step watches CI on Azure Repos, and `validate` accepts `verify.evidence: ci`

**Depends on:** Task 1, Task 2, Task 3, Task 6

**Files:**
- Modify: `agentflow/ci_lane.py` (`run_ci:117`, `watch_ci`, `_wait`, `_ci_evidence`, `_evidence`, `_report:447`, `_rerun`, `_ready`, new `_record_policies`)
- Modify: `agentflow/config.py:3877-3879`, `agentflow/integrations.py:73`
- Test: `agentflow/tests/test_azure_lane.py`, `agentflow/tests/test_config.py:4386`

**Interfaces:**
- Consumes: `CIQueueLane.queue_builds`; `Forge.policies`, `requeue`, `checks_at(…, url=)`, `mark_ready(…, title=)`; `azure_checks.other_rows`; `forge.CommitChecks.unproven`; `azure_ci_stub.ScriptedForge`.
- Produces:
  - `CILane._record_policies(key: str, url: str) -> None` (Azure only; never raises on `HostError`);
  - `CILane._ci_evidence(key, sha, waited_s, url: str = "")`;
  - `CILane._evidence(key, url: str = "")`;
  - events `ci_policies` (`key`, `sha`, `policies`) and `ci_evidence_missing` with `unproven`.

- [x] **Step 1: Write the failing tests** in `test_azure_lane.py`, with `ScriptedForge` replacing the `azure` fixture's `StubForge`. Remove `test_ci_marks_ready_without_watching` and `test_ci_not_watched_once_per_sha`; the spec allows these assertion edits.
  - `test_ci_watches_until_green_then_ready`:
    - `checks_seq` = `[pending]`, then `[pass]`;
    - the step ends `done` with one `pr_marked_ready` and no `ci_not_watched`;
    - `queue_builds` ran before the first `checks` call (`calls` order).
  - `test_resumed_run_with_ci_not_watched_finishes`: a run whose log already has `ci_not_watched` and `pr_marked_ready` finishes the step `done` with no `checks` call.
  - `test_ready_drops_wip_prefix`: with a `ci_wip_published` event, `mark_ready` is called with `title == pr_title`, with no `[WIP] ` prefix. Without one, `mark_ready` gets no `title`.
  - `test_never_ready_before_green`: `checks_seq` = `[fail]` with `ci.fix_rounds: 0` → stopped, and `mark_ready` never called.
  - `test_rerun_requeues_failed_build_policies`: a failed check `ci` that a build policy names and a fix session that changes nothing → `ci_queued` with `why: "rerun"`, then `ci_round` with `action: "rerun"`, and no `Forge.rerun` call.
  - `test_rerun_requeues_every_policy_of_a_failed_name` (Review Focus 1): two build policies named `ci` → both requeued.
  - `test_rerun_only_statuses_counts_a_fix_round`: only a status failed → `ci_round` with `action: "fix"` and the C5 note `no code change, and no failed check can be run again on Azure Repos`, and no requeue.
  - `test_rerun_policies_read_fails_blocks` (Review Focus 4): `policies` raises `HostError` inside the rerun → a `blocked` stop `Could not run the failed CI jobs again: …`.
  - `test_report_line_on_azure`: a failed status check with no build → the report holds `Not an Azure Pipelines build, so no log: <link>`. The GitHub line in `test_ci.py` stays as it is.
  - `test_policies_recorded_when_changed`:
    - a reviewer policy `pending` → one `ci_policies` with `policies == [{"name": "Reviewers", "state": "pending", "blocking": True}]` and `sha` the pushed one;
    - the same list again → no new event;
    - after `mark_ready`, `approved` → a second event;
    - an empty first list records nothing.
  - `test_policies_read_failure_records_nothing` (Review Focus 4).
  - `test_evidence_passes_url_and_records_unproven`: `verify.evidence: ci`, `ci_checks: ["ci"]`, and `at = CommitChecks([], [], ("ci",))` past `appear_min` → `checks_at` called with `url=<pr url>`, and `ci_evidence_missing` has `unproven == ["ci"]`. A GitHub run's `ci_evidence_missing` has no `unproven` key (`test_ci_evidence_lane.py` stays as it is).
  - `test_conflicting_pr_syncs`: `checks` `None` past `appear_min`, and `pr_mergeable` → `CONFLICTING` → a `ci_synced` event, as on GitHub.
  - In `test_config.py`:
    - `test_validate_azure_allows_evidence_ci`: an Azure Repos pack with `verify.evidence: ci` gives no `verify.evidence` message;
    - `ci.auto_merge` and `ci.keep_mergeable` still error;
    - drop the `AZURE_EVIDENCE_CI` assertion at `:4386`.

- [x] **Step 2: Run and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_azure_lane.py agentflow/tests/test_config.py -k "azure or Azure" --import-mode=prepend -q`
Expected: FAIL.

- [x] **Step 3: Implement spec §3:**
  - `run_ci`: remove the `_ci_unwatched` branch for new runs. Keep `_ci_unwatched` and the `ci_not_watched` `REQUIRED` row; the existing `pr_marked_ready` check above covers resumed runs.
  - `_wait`: on `forge.AZURE_REPOS`, call `self.queue_builds(key, url)` after the halt check and before `checks`. `"stopped"` → end the hold and return `("stopped", "", [])`.
  - `watch_ci`: on Azure, call `_record_policies(key, url)` after `_wait` returns a verdict other than `stopped`, and pass `url` to `_evidence`.
  - `_ready`: call `_record_policies` after `pr_marked_ready`. The `[WIP]` title is `self._pr_title()`.
  - `_rerun` on Azure:
    - read `policies`;
    - requeue each `build` policy, not `skipping`, whose name is a failed check's, emitting `ci_queued(why="rerun")` for each `queued` verdict;
    - a `refused` or `retry` verdict records nothing, and the `ci_round` `rerun` is still recorded, so `ci.rerun_rounds` bounds it;
    - with no matching policy, emit `ci_round(action="fix", round=self._rounds(key)[0] + 1, note=<C5>, failed=…)`;
    - a `HostError` (from `policies`, or `requeue`'s auth) is the existing `blocked` stop.
  - `_report`: when `host.name == forge.AZURE_REPOS`, use the Azure no-log line.
  - `config.py`: delete the `verify.evidence` error. `integrations.py`: delete `AZURE_EVIDENCE_CI`.

- [x] **Step 4: Run and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_azure_lane.py agentflow/tests/test_config.py agentflow/tests/test_ci.py agentflow/tests/test_ci_evidence_lane.py agentflow/tests/test_ci_queue_lane.py --import-mode=prepend -q`
Expected: PASS (`test_ci.py` and `test_ci_evidence_lane.py` unchanged: GitHub is byte-identical). Then ruff.

- [x] **Step 5: Commit** — message "Watch build validation in the ci step on Azure Repos".

---

### Task 8: End to end on the fake server

**Depends on:** Task 4, Task 5, Task 7

**Files:**
- Create: `agentflow/tests/test_azure_ci_run.py`
- Modify: `agentflow/tests/test_azure_repos_run.py` (the A3 whole-run tests: a passing build policy instead of `ci_not_watched`)
- Modify only as the tests demand: `agentflow/forge_azure.py`, `agentflow/ci_lane.py`, `agentflow/ci_queue_lane.py`, `agentflow/tests/fake_ado.py`

**Interfaces:**
- Consumes: `test_azure_repos_run.to_ship`, `head_of`, `assert_no_leaks`, `only_pr`; `test_ci.PIPE`, `AT_FINISH`; `fake_ado.ReposState.add_policy`, `refuse`, `add_build`, `timeline`, `log`, `post_status`; `azure_fixture.setup`.

- [x] **Step 1: Write the failing tests**, one per acceptance criterion. Each ends with `assert_no_leaks(flow_repo, ado)`. The fix session's environment must hold no `SENTINEL`.
  - `test_draft_build_fails_fixed_and_passes`:
    - `add_policy("ci", results=("failed", "succeeded"))` and a timeline/log for the failing build holding `boom at line 7`;
    - the `ship/ci/fix-1` script writes a file;
    - `ci_queued` (`why: "draft"`) for the `finish` sha, then `ci_round` `fix`, whose fix prompt holds `boom at line 7`;
    - then `ci_queued` for the fix's sha, then `pr_marked_ready`;
    - the fake PR is `isDraft: true` in every request before the ready PATCH.
  - `test_refused_requeue_takes_wip_path`:
    - `refuse(evaluation, 403)` → `ci_queue_refused` (`status: 403`), then `ci_wip_published`;
    - the fake's PR title is `[WIP] feature: demo` until ready;
    - the published PR's build passes;
    - the last PATCH sets `title == "feature: demo"` and `pr_marked_ready` exists.
  - `test_evidence_from_parameters`: with `verify.evidence: ci` and `ci_checks: ["ci"]`, a build naming the pushed sha → `ci_evidence`.
  - `test_evidence_rejects_other_sha_or_no_parameters`: `add_build(1, parameters=None)` gives `ci_evidence_missing` with `unproven == ["ci"]` and a local full verify (`ci_local_verified`). A build naming another sha gives `ci_evidence_missing` with no `unproven`.
  - `test_conflicting_pr_syncs_and_requeues`: `prs[1]["mergeStatus"] = "conflicts"` until the sync's push → `ci_synced`, then `ci_queued` for the synced sha.
  - `test_hostile_replies_never_crash`: `parameters` 10 000 deep, 1 MiB and non-JSON; a timeline whose `records` is a string; a status whose `targetUrl` is `javascript:x`. The run ends `done` or as a clean CI stop, never with a Python traceback in the run's events.
  - `test_flake_requeued`: the fix session changes nothing → `ci_queued` with `why: "rerun"` and `ci_round` `rerun`, then a pass.
  - `test_early_draft_queued_once`: with the shipped `ci.early_pr_after`, `ci_queued` with `why: "early"` under `<phase>/early_pr`. When `finish` changes nothing, the `ci` step makes no second requeue for that sha. With `refuse(evaluation, 400)` on the early queue there is `ci_queue_refused` with `early: True`, no `ci_wip_published` before `finish`, and the run is not stopped.
  - In `test_azure_repos_run.py`, each whole-run test calls `state.add_policy("ci")`, and the `ci_not_watched` assertions become `ci_queued` plus `pr_marked_ready`.

- [x] **Step 2: Run and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_azure_ci_run.py agentflow/tests/test_azure_repos_run.py --import-mode=prepend -q`
Expected: FAIL first on what Tasks 4–7 left out. Fix the code, not the assertions, unless the spec says otherwise.

- [x] **Step 3: Make them pass** with the smallest changes in the modules listed above.

- [x] **Step 4: Run and see them pass** — the same command plus `agentflow/tests/test_forge_azure.py agentflow/tests/test_azure_lane.py`. Then ruff.

- [x] **Step 5: Commit** — message "Test CI on Azure Repos end to end against the fake server".

---

### Task 9: `doctor`'s `ado ci checks` row (§7, D5, D15)

**Depends on:** Task 2, Task 3, Task 4

**Files:**
- Modify: `agentflow/doctor.py:402-444` (`_ado_checks`, new `_ado_ci_row`)
- Modify: `agentflow/tests/fake_ado.py` (`GET /_apis/policy/configurations` and `GET /_apis/build/definitions/{id}` from `add_policy`'s registered policies: `process.type` from `process`, `process.yamlFilename` from `yaml`, scope `[{"repositoryId": REPO_ID, "refName": "refs/heads/main", "matchKind": "exact"}]`, `isEnabled: true`)
- Test: `agentflow/tests/test_doctor.py`

**Interfaces:**
- Consumes: `azure_checks.BUILD_POLICY`; `ci_evidence.effective_ci_paths(paths, host)`, `ci_paths_changed`; `ci_evidence._text`; `doctor._ado_refusal`.
- Produces: `doctor._ado_ci_row(cfg: Config, conn: Connection, token: str, remote: forge.Remote) -> Check | None`. The row is named `ado ci checks`. It is `None` (absent) unless the forge is `azure_repos`, `verify.evidence == "ci"` and `verify.ci_checks` is non-empty.

- [x] **Step 1: Write the failing tests:**
  - `test_ado_ci_row_warns_for_classic_only`: `add_policy("legacy", process=1)` with `ci_checks: ["legacy"]` → `warn`, whose detail is `legacy match only classic pipelines: a classic build carries no source commit, so CI cannot stand in for verify with it`.
  - `test_ado_ci_row_ok_for_yaml`: `add_policy("ci", yaml="azure-pipelines.yml")` → `ok`. So is `.azure-pipelines/ci.yml`.
  - `test_ado_ci_row_warns_for_uncovered_pipeline_file`:
    - `yaml="/build/pipe.yml"` → `warn` with `build/pipe.yml is the pipeline of a build that verify.ci_checks names but verify.ci_paths does not cover it, so a run could edit the pipeline that judges it: add it to verify.ci_paths`;
    - `verify.ci_paths: ["build/**"]` → `ok`;
    - a hostile `yamlFilename` (`"\x1b[2J" + "a" * 500`) is cleaned to at most 200 printable characters.
  - `test_ado_ci_row_unmatched_name_not_warned`: a `ci_checks` name that no policy has is not named.
  - `test_ado_ci_row_scope`: a configuration for another repository GUID or another branch is ignored, and a disabled one too.
  - `test_ado_ci_row_absent_without_evidence_ci`.
  - `test_ado_ci_row_failed_read_warns`: `policy/configurations` answering 500 → `warn` (through `_ado_refusal`), and no `SENTINEL` in the row.
  - `test_ado_ci_row_makes_reads_only`: every recorded request is a `GET`.

- [x] **Step 2: Run and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor.py -k ado_ci --import-mode=prepend -q`
Expected: FAIL.

- [x] **Step 3: Implement.**
  - Read the repository GUID with `GET git/repositories/{remote.repo}`, and the configurations with `ado_http.pages(conn, token, ["policy", "configurations"])`.
  - Keep a configuration whose `type.id` is `BUILD_POLICY`, with `isEnabled is True`, and a scope entry whose `repositoryId` is the GUID or `None`, with `refName == f"refs/heads/{cfg.project.fork_from}"`.
  - Read one `GET build/definitions/{int id}` per kept configuration.
  - A name matches a configuration's `settings.displayName`, else the definition's `name`.
  - Join both warnings, when both apply, into one `warn` row with `"; "`.
  - Call it from `_ado_checks` after the scope rows when `cfg.hosts.forge == "azure_repos"`, and append the row when it is not `None`.

- [x] **Step 4: Run and see them pass** — `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor.py --import-mode=prepend -q`. Then ruff.

- [x] **Step 5: Commit** — message "Warn in doctor about classic pipelines and uncovered pipeline files on Azure Repos".

---

### Task 10: The run card's "waiting on reviewers" line (§8, D6)

**Depends on:** Task 2

**Files:**
- Modify: `agentflow/views.py` (`_digest:201`, `_card:434`, `board_table:1076`)
- Modify: `agentflow/dashboard_ui/board.js:188-192`
- Test: `agentflow/tests/test_views.py`, `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Consumes: `azure_checks.waiting_line(rows: object) -> str`.
- Produces: `_digest(...)["policies"]`, the `policies` of the last `ci_policies` event (else `None`), and the card key `"waiting_reviewers": str` (`""` when none). `board_table` adds the line `"  waiting on reviewers: <text>"` under the card, as it does for `running_gate`.

- [ ] **Step 1: Write the failing tests:**
  - `test_card_waiting_line`: two `ci_policies` events. The card's `waiting_reviewers` comes from the last one (`"Reviewers, Work items"`), and `board_table(...)` holds `waiting on reviewers: Reviewers, Work items`.
  - `test_card_no_waiting_line`: a run without `ci_policies`, and one whose last list is all `pass`, both give `""`, and the table has no line.
  - `test_card_waiting_line_from_hostile_rows` (Review Focus 5): rows `[5, {"name": 7}, {"name": "<b>x</b>", "state": "pending"}]` → `"<b>x</b>"` as plain text in the view.
  - In `test_dashboard_js.py`: the board card renders `card.waiting_reviewers` as `el("div", { class: "sub", text: "waiting on reviewers: " + … })`, and the existing no-`innerHTML` scan still passes.

- [ ] **Step 2: Run and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_views.py agentflow/tests/test_dashboard_js.py --import-mode=prepend -q`
Expected: FAIL.

- [ ] **Step 3: Implement** as the Interfaces block says. No route, tab or reviewer identity is added.

- [ ] **Step 4: Run and see them pass** — the same command plus `agentflow/tests/test_dashboard.py`. Then ruff.

- [ ] **Step 5: Commit** — message "Show waiting on reviewers on the run card".

---

### Task 11: Docs, changelog and version 3.65

**Depends on:** Task 1, Task 2, Task 3, Task 4, Task 5, Task 6, Task 7, Task 8, Task 9, Task 10

**Files:**
- Modify: `CHANGELOG.md`, `pyproject.toml:7`, `agentflow/pack.py:27`
- Modify: `CLAUDE.md` (the Host seams paragraph: A4's `azure_checks.py`, `ci_queue_lane.py`, the events, the Azure floor), `ARCHITECTURES.md` (§5 module table rows for the two new modules)
- Modify: `docs/agentflow-playbook.md` §8, §12, §14 (find them with `grep -n '^## '`)
- Test: `agentflow/tests/test_packaging.py`

**Interfaces:** none.

- [ ] **Step 1: Write the docs.**
  - `CHANGELOG.md` under `## [Unreleased]`:
    - `Added`: CI on Azure Repos (queued draft builds, the `[WIP]` fallback, fixes from build logs, `verify.evidence: ci` through build `parameters`, doctor's `ado ci checks` row, the run card's "waiting on reviewers" line);
    - `Changed`: `verify.evidence: ci` allowed on Azure Repos, and the Azure Pipelines paths added to the CI-paths floor there.
  - Playbook:
    - §8: the queue, the early draft's queue, the `[WIP]` fallback, evidence through `parameters`, the Azure floor and the doctor warning;
    - §12: troubleshooting `ci_queue_refused` and `unproven`;
    - §14: the `verify.evidence` line no longer says GitHub only, if it does.
  - `docs/specs/agentflow-azure-devops-proposal.md` and `docs/agentflow-issue-158-proposal.md` need no change (spec §10).
- [ ] **Step 2: Bump the version** to `3.65` in both files (past `main` if `main` already holds `3.65`). Rename `## [Unreleased]` to `## [3.65] - <today>` and add an empty `## [Unreleased]` above it.
- [ ] **Step 3: Run**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_portability.py --import-mode=prepend -q`, then `bin/agentflow validate` (prints `0 warnings`), then `uvx ruff@0.17.4 check .`.
Expected: PASS, `0 warnings` and `All checks passed!`. The explain golden files are unchanged: `git diff --stat agentflow/tests/fixtures/explain` is empty.

- [ ] **Step 4: Commit** — message "Document CI on Azure Repos and release 3.65".
