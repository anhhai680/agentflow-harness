# Spec: Azure Repos — push the branch and open, update and ready the draft PR (Azure DevOps A3) — V1

Status: proposed

**Depends on:** issue-156

Module `issue-157`, from GitHub issue #157 ("Azure Repos: push the branch and open, update and ready the draft PR
(Azure DevOps A3)"). It is slice **A3** of `docs/specs/agentflow-azure-devops-proposal.md` (approved 2026-12-09): §1
(the `Forge` protocol and `pr_url_pattern`), §2 "Dashboard" (PR links), §3 "Azure Repos as a forge" (the rows
`create_draft_pr`, `update_pr_body`, `pr_head`, `mark_ready`, `comment`, and "PR body links"), §5 "`ado_http.py`", §6
"Git push and fetch", "Security", the Rollout row "A3" and decisions D10, D12, D14 and D15. That proposal is the design;
this spec settles what A3 builds of it.

It builds on A1 (`docs/agentflow-issue-155-proposal.md`: `forge.Forge`, `forge.for_repo`, `forge.Remote`, the seam
rule) and A2 (`docs/agentflow-issue-156-proposal.md`: the switches, `integrations.Connection` with its `git_auth`,
`integrations_run.connection_for`, `ado_auth.token` and `ado_auth.git_env`, `ado_http.request`/`pages`,
`AdoError`, the `AGENTFLOW_ADO_BASE` test seam and `agentflow/tests/fake_ado.py`).

The run's idea step asked seven questions (the run's `questions.md`), each answered as recommended. They are D1 to D7
under "Decisions"; the decisions this spec adds are D8 onwards. In short:

- An Azure Repos repository with Azure DevOps on can run: `forge.for_repo` returns the Azure forge instead of refusing
  with `NOT_YET_FORGE`. `finish` pushes the branch and opens a **draft** PR on Azure Repos; the `ci` step brings the
  description up to date and marks it ready **without watching CI**, which A4 builds (D1).
- Azure refuses a description over 4000 characters. The description is the rendered body cut at the last whole `## `
  section that fits, plus one pointer line when cut. The full body always lives in one runner-owned PR thread, posted
  right after the PR is created and updated on every body change, never posted twice (D3, D4, D7).
- With `git_auth: pat`, every runner-owned git call to an Azure HTTPS remote carries the PAT as an `extraheader`
  through `GIT_CONFIG_*` variables on that one subprocess: never argv, never `.git/config`, never an agent or a gate (D6).
- Azure PR URLs render as links on the dashboard and in the graph's `pr` nodes, through the Azure forge's
  `pr_url_pattern()` and `pr_ref()`.
- On Azure Repos with an Azure Boards item number, the body carries `AB#N` (never a closing keyword) and the PR is
  created with `workItemRefs` (D5). No run reaches that path end to end until A6 lets a run start from a work item.

## Objective

After A2, an Azure Repos repository passes `validate` and `doctor`, but every run is refused
(`integrations.not_yet` → `NOT_YET_FORGE`), because there is no `forge_azure.py`. A run that cannot open its PR cannot
finish, so A4 to A7 have nothing to stand on (D11 of the proposal: Repos before Boards).

A3 makes a feature or bug run on an Azure Repos repository reach `finish` and `ci` and end with a PR that was opened
as a draft, kept up to date and marked ready, the same way a run ends on GitHub today, minus CI.

**User:** a developer whose code lives in Azure Repos and who has turned Azure DevOps on with a connection for the
repository's organization; and the maintainer building A4 (CI) and A5 (merge) on top of it.

**Success:**

- A feature run against the fake Azure server ends with a PR that was opened as a draft, kept up to date and marked
  ready (`pr_opened`, `pr_updated` where it applies, `pr_marked_ready`, and a `ci_not_watched` saying CI was not
  watched).
- A body over 4000 characters is cut at a section boundary; the full body appears in exactly one runner thread, which
  is updated on every body change and never posted twice, also across a retry after a failure.
- With `git_auth: pat`, the push succeeds against a local remote that requires the header; the token is in no argv,
  not in `.git/config`, not in any event or log, and not in the environment of an agent or a gate.
- Azure PR URLs render as links on the dashboard run card.
- GitHub repositories are unchanged: the suite passes with no assertion edits beyond those listed under "Testing
  strategy", and the explain golden files are byte-identical.

## Assumptions

1. A1 and A2 are merged (engine `3.63`); this PR bumps to `3.64` (or past whatever `main` holds when it ships).
2. Azure DevOps REST API `7.1` (A2's `ado_http.API_VERSION`) is the contract. The calls A3 makes:
   `GET git/repositories/{name}`; `POST git/repositories/{repoId}/pullrequests`;
   `GET`/`PATCH git/repositories/{repoId}/pullrequests/{id}`; `GET git/repositories/{repoId}/pullrequests` with
   `searchCriteria.sourceRefName`, `searchCriteria.targetRefName`, `searchCriteria.status=active`;
   `GET`/`POST git/repositories/{repoId}/pullrequests/{id}/threads`;
   `PATCH git/repositories/{repoId}/pullrequests/{id}/threads/{threadId}/comments/{commentId}`; and `GET
   _apis/connectionData` (organization level, `project=False`) for the authenticated user's id.
3. Azure measures the 4000-character description limit in .NET string length, which is UTF-16 code units; a
   character outside the Basic Multilingual Plane counts as 2. The fake server enforces the same rule.
4. A PR thread comment accepts far more than any body `render_pr_body` produces today (a few KB, tens of KB at most). A
   refusal is an `AdoError`, handled as D7 says.
5. A thread may carry `properties` (a string-keyed map of typed values) that the reply returns as given; the runner's
   marker is one such property (section 4).
6. Every reply is untrusted JSON (A2's `ado_http` caps, depth guard and redaction apply). A URL is never taken from a
   reply: the engine builds the PR's web URL from the parsed `origin` and the integer id the reply gives.

## Design

### 1. `forge.for_repo` and the start refusal

- `forge.for_repo`: for an `azure_repos` forge with Azure DevOps on, it returns `forge_azure.forge_for(repo)`, imported
  inside the call, as `forge_github` is (D24 of the proposal: a host that is off is never imported). The object it
  returns is cheap: it holds the repository path and does nothing at construction (no process, no file, no token, no
  request), so `views._pr_link` and `graph_runs` may call `pr_url_pattern()`/`pr_ref()` freely.
- `integrations.not_yet` no longer returns `NOT_YET_FORGE`; `NOT_YET_ISSUE` (an `--issue` on an `azure_boards`
  tracker) stays until A6. `NOT_YET_FORGE` is removed with its test assertion.
- The unbuilt Azure methods (`checks`, `checks_at`, `job_of`, `failed_log`, `rerun`, `merge`, `merged_branches`,
  `branch_merged`) raise `HostError` with one fixed line each (C6), so a caller that reaches one (a `branch_merged`
  condition, the worktree cleanup sweep) gets what it gets today from a failed `gh` call. `job_of` returns `None`.

### 2. The Azure forge: `forge_azure.py` (actor)

`AzureForge(repo)` implements `forge.Forge`. At its first call that needs Azure it resolves, once per object:

- the `Remote` from `origin` (`integrations_run._origin_url`, cached per process), which must be an `azure_repos`
  remote, else `HostError`;
- the connection (`integrations_run.connection_for`), else `HostError(NO_CONNECTION_LINE)`;
- the repository's GUID by `GET git/repositories/{name}` (the name quoted by `ado_http`), cached in a module dict keyed
  by `(origin, org, project, repo name)` for the life of the process, never written to disk. The reply's `id` must be a
  GUID (`[0-9a-fA-F]{8}-…`), else `AdoError("refused")`.

The token is read with `ado_auth.token(conn)` at the start of each forge method that calls Azure, held in a local
variable for that method only, and never cached in a module global.

**URLs.** Every method that takes a `url` checks it against the repository first: it must fully match
`pr_url_pattern()`, and its organization, project and repository segments must equal the `origin`'s (compared
case-insensitively, after one percent-decode). A URL for another repository is a `HostError` before any request, so an
event cannot steer a call elsewhere. The PR id is the `/pullrequest/(\d{1,9})` number. The URL the forge returns is
built from the origin's parts and the reply's integer `pullRequestId`:
`https://dev.azure.com/{org}/{project}/_git/{repo}/pullrequest/{id}`, or
`https://{org}.visualstudio.com/{project}/_git/{repo}/pullrequest/{id}` for a `visualstudio.com` origin, each segment
quoted as `ado_http` quotes a path segment.

| Method | Azure Repos call | Notes |
|---|---|---|
| `create_draft_pr(wt, base, branch, title, body_file, *, work_item=None)` | `POST …/pullrequests` with `sourceRefName: refs/heads/<branch>`, `targetRefName: refs/heads/<base>`, `title`, `description` (section 3's fitted text), `isDraft: true`, and `workItemRefs: [{"id": "<N>"}]` when `work_item` is given | Then section 4's thread. On `AdoError("conflict")` (an active PR from that branch to that target exists), it adopts that PR only under D9's rule, then brings its description and thread up to date; anything else is the `HostError`. Returns the built URL. |
| `update_pr_body(wt, url, body_file)` | `PATCH …/pullrequests/{id}` with `description` | Section 3's fitted text; then section 4's thread, created if missing. |
| `pr_head(wt, url)` | `GET …/pullrequests/{id}` → `lastMergeSourceCommit.commitId` | A 40-hex sha, else `""` (the GitHub method's meaning). |
| `pr_merge_state(wt, url)` | same `GET` | Proposal §3's mapping and strict checks (D10). |
| `pr_mergeable(wt, url)` | same `GET` | `pr_merge_state(...).mergeable`; never raises (a failure is `UNKNOWN`), as the protocol says. |
| `mark_ready(wt, url)` | `PATCH …/pullrequests/{id}` with `isDraft: false` | |
| `comment(wt, url, body)` | `POST …/pullrequests/{id}/threads` with one comment | A plain thread, no marker. A3 has no caller on Azure (A5's merge note uses it). |
| `pr_url_pattern()` | none | Section 6. |
| `pr_ref(url)` | none | Section 6. |

The `Forge` protocol's `create_draft_pr` gains the keyword `work_item: str | None = None`; `GitHubForge` accepts and
ignores it, so every `gh` argv stays byte-identical. Section 5 says who passes it.

### 3. The 4000-character description (D14, D3, D4)

A pure module `pr_fit.py` holds the one rule (D4), and `render_pr_body` stays the one renderer for both hosts:

- `DESCRIPTION_MAX = 4000`, counted in UTF-16 code units (`units(text)`), as Assumption 3 says.
- `POINTER = "Full description in the first comment."`
- `fit(body, limit=DESCRIPTION_MAX) -> tuple[str, bool]` returns `(text, cut)`. A body that fits is returned
  unchanged with `cut=False`. Otherwise the body is split into the **preamble** (everything before the first line that
  starts with `## `) and **sections** (each from one `## ` line up to the next). The result is the preamble, then each
  section in order for as long as the next whole one still fits, then a blank line and `POINTER`; the pointer's length
  (with its blank line) is reserved inside the limit. It stops at the first section that does not fit and never skips
  to a later, smaller one. If the preamble alone does not fit, it is cut at the last whole line that fits; a single line
  longer than the room left is cut at the last code-unit boundary that does not split a surrogate pair. `fit` never
  returns more than `limit` units. A `## ` line inside a code fence still starts a section (the cut may leave a fence
  open; the full text is in the thread).
- `forge_azure` reads `body_file` (UTF-8), sends `fit(body)[0]` as the description, and the whole body to the thread.
  The GitHub forge does not use `pr_fit`.

### 4. The runner's full-description thread (D3, D7, D8)

On Azure the full body **always** lives in one thread the runner owns, so the pointer's "first comment" is true:

- **Created** right after the PR is created, before `create_draft_pr` returns: `POST …/threads` with one comment
  (`parentCommentId: 0`, `commentType: 1`, `content` = the whole body), `status` per Open Question 1, and the marker
  property `agentflow.prBody` (a string `"1"`).
- **Found** (on every later body change, and on an adopted PR) by `GET …/threads`: the thread whose `properties` carry
  the marker **and** whose first comment's `author.id` equals the authenticated user's id (`GET _apis/connectionData`
  → `authenticatedUser.id`, cached per process per connection). A marker on a thread someone else wrote is ignored. Two
  or more matching threads: the lowest id is the runner's; the others are left alone.
- **Updated** on every body change, whether or not the description was cut: `PATCH
  …/threads/{threadId}/comments/{firstCommentId}` with `content`. When the content is already equal, no `PATCH` is
  sent. A missing thread is created then (the retry path of D7).
- The thread's id is recorded as `thread` on `pr_opened` (Azure only; a GitHub `pr_opened` keeps its fields), through
  `Forge.body_thread(wt, url) -> str` (C1), which `GitHubForge` answers with `""` and `AzureForge` from the id it just
  wrote or found (no request when it holds one).
- **A failure** (D7): any `AdoError` from the thread's post, find or update is a `HostError` from
  `create_draft_pr`/`update_pr_body`, which every caller already handles: `finish` stops `blocked` ("Could not push …
  or open the pull request"), the `ci` step stops `blocked` ("… could not be marked ready"), and an early PR records
  `early_pr_failed`. So a PR never stays with a cut description and no full text without a stop that says so; a retry
  runs the same idempotent steps.

### 5. The body line and `workItemRefs` (D15, D5)

- `feature_lane.issue_line(params, host)` gains the forge's name: for an `azure_repos` forge with an `azure_boards`
  tracker it returns `AB#<N>` (for an epic too), never `Fixes`, `Closes` or another keyword. Every other pair returns
  what it returns today (GitHub + GitHub: `Closes #N`/`Refs #N`; GitHub + Azure Boards: none until A6).
- `<N>` is the run's `params.issue` only when it matches `[1-9][0-9]{0,9}`; anything else gives no line and no
  `workItemRefs`.
- `finish` and `open_early_pr` pass `work_item=<N>` to `create_draft_pr` under the same rule (`azure_boards` tracker,
  valid `N`); `retro` passes none. With A2's `--issue` refusal on `azure_boards`, only a `backlog.yml` item whose
  `issue:` names a work item (proposal D6) carries `N` before A6; unit tests and the fake server cover both, and no
  end-to-end run needs to reach it.

### 6. PR links in views (proposal §2 "PR links")

`AzureForge.pr_url_pattern()` is one static pattern (no `origin` read), anchored by `fullmatch`:

- `https://dev\.azure\.com/<seg>/<seg>/_git/<seg>/pullrequest/[1-9][0-9]{0,8}`
- `https://<org>\.visualstudio\.com/(?:DefaultCollection/)?<seg>/_git/<seg>/pullrequest/[1-9][0-9]{0,8}`

where `<org>` is `[a-z0-9][a-z0-9-]{0,49}` (lower case, as A2's `ado_http._ORIGINS`) and `<seg>` is
`[A-Za-z0-9._~%-]{1,128}` (a percent-encoded segment). The pattern itself refuses a segment that is `.` or `..` and
one holding `%2f` or `%5c` in any case (negative lookaheads), as `forge.Remote`'s segment rule does, because
`views._pr_link` uses it with no other check. `pr_ref(url)` gives `PrRef(<id>, url)` when the URL
fully matches, `PrRef(<id>, "")` when only the `/pullrequest/<id>` tail does, else `None`, mirroring the GitHub
method. `views._pr_link` and `graph_runs` need no change: they already ask the repository's forge.

### 7. The `ci` step on Azure Repos until A4 (D1, D2)

- `run_ci`, on an `azure_repos` forge, does not call `watch_ci`. It records `ci_not_watched` (`key`, `sha` = the pushed
  sha, `reason: "azure_repos"`) once per pushed sha, then `_ready` as today (`update_pr_body` and `mark_ready`, then
  `pr_marked_ready`), and finishes the step `done` with the same summary (`ready for review: <url>`). The verify gates
  already passed locally, and `_ready`'s `_evidenced()` check still holds the PR back when a pack wants CI evidence,
  which `validate` refuses on Azure anyway (below).
- No build validation is queued (D2): the requeue after each push, `ci_queued`, `ci_queue_refused` and its fallback
  are A4's.
- `validate` errors, for a repository whose resolved forge is `azure_repos`, each naming the slice that lifts it:
  `verify.evidence: ci` (A4), a non-empty `ci.auto_merge` (A5) and a non-empty `ci.keep_mergeable` (A5; `sync-prs`
  runs the shared CI loop). D11 says why `keep_mergeable` joins the two errors D1 names.

### 8. Git authentication for the runner's git calls (D10 of the proposal, D6)

A new actor module `git_auth.py` holds the one helper:

- `env_for(repo) -> dict[str, str]`: `{}` unless **all** of: Azure DevOps is on (`integrations_run.switches()`; with it
  off no token is read, D24), `origin` parses as an `azure_repos` remote **over HTTPS** (an SSH remote never gets a
  header), a user connection matches it (`integrations.match` on its organization and project), and that connection's
  `git_auth` is `pat`. Then it reads the token (`ado_auth.token`) and returns `ado_auth.git_env(conn, token)`'s three
  variables. When the runner's own environment already holds `GIT_CONFIG_COUNT=<n>`, the entry is added at index `n`
  and the count becomes `n+1`, so a developer's own `GIT_CONFIG_*` settings still apply (`git_env` gains an `index`
  argument, default 0). A token that cannot be read raises `GitError` with `ado_auth`'s fixed fix line, so the call
  fails loudly instead of going out without auth.
- **Which calls** (D6): every runner-owned `git` subprocess that talks to `origin`, in `gitops.py` (`push`,
  `delete_remote_branch`, `pull_base`, `sync_branch`, `fetch_remote_branch`, `base_contained` and any other function
  that runs `push`, `fetch` or `ls-remote` against `origin` when the plan is written) and in `claims.py` (`_push`,
  `_ls_remote`, `_fetch`, the D13 branch claims). Each passes `{**<the env it uses today, or os.environ>,
  **git_auth.env_for(repo)}` as that one subprocess's `env`. `os.environ` is never written. `doctor` keeps its own A2
  check.
- **Never elsewhere:** agents and gates get their env from `run_env.py`, built from `os.environ`, which never holds
  these variables; a test asserts it. No argv carries the header, and no `git config` write is made.
- **Redaction:** a `GitError` built from git's output passes through `ado_http`'s token redaction (`_redact`, exposed as
  `ado_http.redact(text, token)`) before it reaches an event, a stop or a log.

### 9. Docs, changelog, version, pack

- `CHANGELOG.md` `Added` line; version `3.64` in `pyproject.toml` and `pack.ENGINE_VERSION`.
- Playbook §14: the `verify.evidence`, `ci.auto_merge` and `ci.keep_mergeable` lines note the Azure Repos error until
  A4/A5; §17 or §12: "Azure Repos runs: the PR, the 4000-character cut and the thread, `git_auth: pat`".
- `CLAUDE.md` and `ARCHITECTURES.md` §5: `forge_azure.py`, `pr_fit.py`, `git_auth.py`, and the seam rule's module list.
- `test_host_seams.py`: `forge_azure.py` joins the modules that may call Azure (it calls `ado_http`, never `gh`).
- No new config key: `azure_devops.connections[].git_auth` is A2's and already has its four obligations.

## Contracts

### Contracts this module provides

**C1. `forge.Forge` changes.** `create_draft_pr(self, wt, base, branch, title, body_file, *, work_item: str | None =
None) -> str`; new `body_thread(self, wt, url) -> str` (the runner's full-description thread id, `""` when the host
keeps none; never raises). `GitHubForge` implements both with no change to any `gh` argv.

**C2. `forge_azure.py`** (actor; imported only when Azure is on): `forge_for(repo: Path) -> AzureForge`;
`AzureForge` implements C1 and section 2's table. Every Azure request goes through `ado_http.request`/`pages`.
Raises `HostError` (an `AdoError` or `AdoAuthError` is one) on a failed call; `pr_mergeable` and `body_thread` never
raise.

**C3. `pr_fit.py`** (pure: no file, clock, process or network): `DESCRIPTION_MAX`, `POINTER`, `units(text) -> int`,
`fit(body: str, limit: int = DESCRIPTION_MAX) -> tuple[str, bool]`, with section 3's rule and the guarantee
`units(fit(b, n)[0]) <= n` for every `n >= units(POINTER) + 2`.

**C4. `git_auth.py`** (actor; imports `ado_auth` only inside `env_for`, after the switch check): `env_for(repo: Path)
-> dict[str, str]`; raises `GitError` only when a `pat` connection's token cannot be read.

**C5. Events** (each new field joins `state.py`'s required-fields table where required):
- `pr_opened`: optional `thread` (a string of digits), Azure only.
- `ci_not_watched`: `key`, `sha`, `reason` (`"azure_repos"`); once per pushed sha.

**C6. Messages:** `forge_azure.NOT_YET_CI = "Watching CI on Azure Repos arrives in a later release."`,
`forge_azure.NOT_YET_MERGE = "Merging on Azure Repos arrives in a later release."`, `pr_fit.POINTER`, and the three
`validate` errors (section 7), each with its slice.

**C7. `feature_lane.issue_line(params, host, forge_name)`**: section 5.

### Contracts this module needs

- A2's `ado_http.request`/`pages` and `AdoError` kinds (`conflict` for 409/412), `ado_auth.token`, `ado_auth.git_env`,
  `integrations.match`, `integrations_run.connection_for`/`switches`/`_origin_url`, and `fake_ado.FakeAdo` (scripted
  replies per route, the request log, `SENTINEL`, `leaks`).
- A1's `forge.Remote.parse` and its segment rule.

## Commands

```bash
# While working (the files a task touched)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_pr_fit.py agentflow/tests/test_forge_azure.py agentflow/tests/test_git_auth.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_forge.py agentflow/tests/test_host_seams.py agentflow/tests/test_integrations.py --import-mode=prepend -q
uvx ruff@0.17.4 check .

# Before the PR
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q
bin/agentflow validate
```

## Project structure

```
agentflow/forge.py               → C1 (protocol: work_item, body_thread); for_repo returns the Azure forge
agentflow/forge_github.py        → accepts work_item, body_thread() -> ""
agentflow/forge_azure.py         → new: C2
agentflow/pr_fit.py              → new: C3
agentflow/git_auth.py            → new: C4
agentflow/ado_auth.py            → git_env gains index
agentflow/ado_http.py            → redact() public
agentflow/integrations.py        → not_yet without NOT_YET_FORGE
agentflow/gitops.py, claims.py   → origin calls take git_auth.env_for
agentflow/feature_lane.py        → issue_line, work_item, pr_opened.thread
agentflow/ci_lane.py             → run_ci on azure_repos (section 7)
agentflow/config.py              → the three validate errors
agentflow/state.py               → ci_not_watched fields
agentflow/tests/fake_ado.py      → PR, thread and connectionData routes with state; the 4000-unit refusal
agentflow/tests/test_*.py        → see Testing strategy
CHANGELOG.md, pyproject.toml, agentflow/pack.py, CLAUDE.md, ARCHITECTURES.md, docs/agentflow-playbook.md
```

## Testing strategy

No test calls Azure or GitHub. Every Azure test uses `fake_ado.FakeAdo` with the `AGENTFLOW_ADO_BASE` seam and the
sentinel token.

- **`test_pr_fit.py`** (pure, table): a body that fits is unchanged; a cut at each section boundary; the pointer is
  reserved; a preamble that alone does not fit (cut at a line); one line longer than the limit; astral characters
  counted as 2 and never split; `## ` inside a fence; the output never exceeds the limit (a property test over
  generated bodies, a fixed seed).
- **`test_forge_azure.py`** (fake server): create a draft (the request body: `isDraft`, refs, `workItemRefs` only with
  a valid number); the returned URL is built, never taken from the reply; the thread is created once with the marker;
  `update_pr_body` patches the description and the thread's first comment, sends nothing when unchanged, and creates a
  missing thread; a marker thread by another author is ignored; a 409 on create adopts only under D9's rule; a URL of
  another repository is refused with no request; `pr_head`/`pr_merge_state`/`pr_mergeable` mappings and strict checks;
  `mark_ready`; `comment`; the unbuilt methods' fixed lines; the fake refuses a description over 4000 units, and no
  test sees that refusal.
- **`test_git_auth.py`**: `env_for` is `{}` with Azure off (no token read: the keychain stub is not called), for an
  SSH origin, a GitHub origin, `credential_manager`; with `pat` it gives the scoped variables and appends after an
  existing `GIT_CONFIG_COUNT`. **The push acceptance test:** a local smart-HTTP remote (`git http-backend` behind a
  stdlib server on `127.0.0.1`) that refuses any request without the expected `Authorization` header; `gitops.push`
  succeeds with `git_auth: pat`; the sentinel is in no captured argv, not in `.git/config`, and not in the env given
  to a fake agent and a gate. The way the header's scope reaches the loopback remote is the plan's (a test-only seam
  under the same `AGENTFLOW_TESTING=1` guard as `ado_http`'s, never active outside it).
- **A feature run end to end** (`fake_agent.py` script on an Azure Repos fixture repository with a loopback remote and
  the fake server): `pr_opened` (draft, with `thread`), `ci_not_watched`, `pr_marked_ready`; the fake's request log
  shows one thread `POST` and its `PATCH`es; a run whose body passes 4000 units ends with a cut description and the
  full body in the thread; a thread failure stops `finish` `blocked`, and the retry completes without a second PR or a
  second thread.
- **Views:** `views._pr_link` returns an Azure URL for an Azure repository (both URL forms) and `None` for a hostile
  one (another host, `..`, encoded slash, a trailing path); `graph_runs` keeps an Azure `pr` node's URL.
- **Validate:** the three errors on an `azure_repos` repository, none on GitHub.
- **Unchanged GitHub:** the explain golden files byte-identical; `test_forge.py`'s `gh` argv assertions unchanged.
  Assertion edits allowed: `test_integrations.py`'s `NOT_YET_FORGE` lines and `not_yet` cases, and the A2 tests that
  expect an Azure Repos run to be refused.
- **Secrets:** after each Azure test, `fake_ado.leaks` over the run dir, the state dir, captured argv and the agent and
  gate env finds no sentinel.

## Boundaries

- **Always:** the runner is the only writer to Azure Repos; every Azure call goes through `ado_http`; replies are
  untrusted; GitHub behaviour is unchanged; plan and review with `security-and-hardening` and the `security-auditor`
  agent (this slice touches `gitops.py`'s auth, `ado_auth.py` and a token path).
- **Ask first:** any new config key; any change to the engine floor; any change to what `run_env.py` passes to agents
  and gates; writing to a work item (A6).
- **Never:** put the PAT in argv, `.git/config`, `os.environ`, an event, a log, a PR body or a prompt; take a URL from an
  Azure reply; set `bypassPolicy` or auto-complete; let an agent or a gate call Azure DevOps or inherit `GIT_CONFIG_*`;
  edit `.agentflow/**` in a run.

## Success criteria

- [ ] A feature run against the fake Azure server ends with a PR that was opened as a draft, kept up to date and marked
      ready (`pr_opened` with `thread`, `ci_not_watched`, `pr_marked_ready`).
- [ ] A body over 4000 characters (UTF-16 units) is cut at a section boundary, the description never exceeds 4000, and
      the full body appears in exactly one runner thread, which is updated on every body change and never posted
      twice, including after a thread failure and a retry.
- [ ] With `git_auth: pat`, the push succeeds against a local remote that requires the header; the token appears in
      no argv, not in `.git/config`, not in any written file and not in an agent's or a gate's env.
- [ ] Every runner-owned `push`, `fetch` and `ls-remote` to `origin` in `gitops.py` and `claims.py` goes through
      `git_auth.env_for` (a test lists them).
- [ ] Azure PR URLs (both forms) render as links on the dashboard run card; hostile ones do not.
- [ ] `AB#N` and `workItemRefs` for a valid work item number on Azure Repos + Azure Boards; no keyword ever.
- [ ] `validate` errors for `verify.evidence: ci`, `ci.auto_merge` and `ci.keep_mergeable` on an Azure Repos
      repository.
- [ ] GitHub repositories unchanged (explain golden files byte-identical); `uvx ruff@0.17.4 check .` passes; version
      `3.64` and a `CHANGELOG.md` line.

## Out of scope (deferred)

- Watching CI, `checks`, `checks_at`, `failed_log`, `rerun`, the build-validation requeue after each push
  (`ci_queued`, `ci_queue_refused`, the `[WIP]` fallback) and `verify.evidence: ci` on Azure: **A4** (D1, D2).
- `merge`, `ci.auto_merge`, `sync-prs`/`keep_mergeable`, `merged_branches`, `branch_merged` and testing the worktree
  cleanup on Azure: **A5**.
- `--issue N` from Azure Boards, marking, linking and releasing the work item, its claim and progress comment, and the
  GitHub + Azure Boards body line (`Fixes AB#N`): **A6**.
- Status-check (non-pipeline) policies on drafts: A4's first real run.
- Entra tokens for `git_auth`: **A9**.

## Decisions

| # | Decision |
|---|---|
| D1 | Until A4, the `ci` step on an `azure_repos` forge refreshes the body and marks the PR ready without watching CI, recording `ci_not_watched`; `validate` errors on `verify.evidence: ci` and on a lane in `ci.auto_merge` for an Azure Repos repository until A4/A5 lift them. (idea q1) |
| D2 | The build-validation requeue after each push (proposal D12) ships in A4 with the CI watch; A3 queues nothing. (idea q2) |
| D3 | The runner's full-description thread is always created right after the PR, so it is the first comment and D14's pointer holds as written; it is updated on every body change, and the description carries the pointer only when cut. (idea q3) |
| D4 | A section runs from one `## ` heading to the next; the text before the first heading is always kept, cut at the last whole line if it alone does not fit; the pointer's length is reserved inside the 4000; the limit counts as Azure does. (idea q4) |
| D5 | A3 builds `AB#N` and `workItemRefs`, wired to the run's item number and tested at unit level and on the fake server, though no end-to-end run reaches them until A6. (idea q5) |
| D6 | With `git_auth: pat`, every runner-owned git call to the Azure origin gets the scoped header through one helper: the push, the sync fetches, `ls-remote`, and `claims.py`'s ref and branch calls. Agents and gates never do. (idea q6) |
| D7 | A failed thread post or update is handled like a failed PR body update today (the same stop and retry path), so a cut description never stands without the full text unnoticed. (idea q7) |
| D8 | The runner's thread is found by a marker property **and** the authenticated user as its author, so a retry never posts it twice and a thread planted by someone else is never edited; its id is also recorded on `pr_opened`. |
| D9 | On a 409 at create, the runner adopts the existing PR only when exactly one active PR goes from the run's branch to the target, it is a draft, and its `createdBy.id` is the authenticated user; otherwise it stops as today. This makes D7's retry work after a PR was created but its thread was not. |
| D10 | A3 builds `pr_merge_state` and `pr_mergeable` (one `GET`, the proposal's mapping), because `finish`'s `confirm_mergeable` asks for `pr_mergeable` and `pr_head` reads the same reply. See Open Question 2. |
| D11 | `ci.keep_mergeable` on Azure Repos is a `validate` error with the two of D1, because `sync-prs` runs the shared CI loop A4 builds. |
| D12 | The PR's URL is built by the engine from `origin` and the reply's integer id, and every method checks a URL against the repository before any request. |
| D13 | `git_auth.env_for` sends a header only for an HTTPS Azure origin with Azure on and a `pat` connection; it appends after the developer's own `GIT_CONFIG_*` and never writes `os.environ`. |

## Open Questions

1. **The thread's status.** A runner thread posted `active` counts against an Azure "Check for comment resolution"
   branch policy and would block completion until someone resolves it. Options: **(A, recommended)** post it with
   `status: closed`, which no comment-resolution policy counts and which Azure still shows (collapsed) as the first
   comment; (B) post it `active` and leave resolving it to the reviewers.
2. **`pr_merge_state` in A3 (D10).** Building it also makes the worktree cleanup's merge check work on Azure, which the
   rollout gives A5. Options: **(A, recommended)** build it in A3 as D10 says and leave the cleanup's Azure tests to
   A5; (B) build only `pr_mergeable` and `pr_head` in A3, with `pr_merge_state` raising `NOT_YET_MERGE` until A5.
3. **The security overlay's paths.** The proposal's "Security" section asks to add `forge*.py`, `tracker*.py` and
   `ado_*.py` to `overlays.security.when_paths`; A2 did not, and a run may not edit `.agentflow/**`. Options: **(A,
   recommended)** a human adds them (plus `agentflow/git_auth.py`) in the pack before this run's plan, so the overlay
   applies; (B) leave the pack as it is and have the plan apply `security-and-hardening` by hand.

## Next step

Approve this spec (`Status: proposed` → `approved`), then `writing-plans`. The work touches security paths (token
handling, `gitops.py`'s git auth, `ado_auth.py`), so the plan adds `security-and-hardening` and the review uses the
`security-auditor` agent.
