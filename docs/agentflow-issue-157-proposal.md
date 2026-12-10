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

- `forge.for_repo`: for an `azure_repos` forge with Azure DevOps on, it returns `forge_azure.forge_for(repo, cfg)`,
  imported inside the call, as `forge_github` is (D24 of the proposal: a host that is off is never imported). `cfg` is
  passed because `integrations_run.connection_for(repo, cfg)` needs it. Each call returns a **new** `AzureForge`; the
  object is cheap: it holds the repository path and `cfg` and does nothing at construction (no process, no file, no
  token, no request), so `views._pr_link` and `graph_runs` may call `pr_url_pattern()`/`pr_ref()` freely. The HostOff
  refusal for Azure DevOps off and the GitHub branch stay as they are.
- `integrations.not_yet` no longer returns `NOT_YET_FORGE`; `NOT_YET_ISSUE` (an `--issue` on an `azure_boards`
  tracker) stays until A6. `NOT_YET_FORGE` is removed with its test assertion.
- The unbuilt Azure methods raise `HostError` with one fixed line (C6), so a caller that reaches one (a `branch_merged`
  condition, the worktree cleanup sweep) gets what it gets today from a failed `gh` call: `checks`, `failed_log` and
  `rerun` raise `HostError(NOT_YET_CI)`; `merge`, `merged_branches` and `branch_merged` raise
  `HostError(NOT_YET_MERGE)`. The two whose protocol line says "never raises" or has a no-log answer do not raise:
  `checks_at` returns `CommitChecks(None, None)` (both sides unreadable) and `job_of` returns `None`. None of them
  reads a token or sends a request.

### 2. The Azure forge: `forge_azure.py` (actor)

`AzureForge(repo, cfg)` implements `forge.Forge`, with `name = forge.AZURE_REPOS` (`"azure_repos"`). At its first call
that needs Azure it resolves, once per object:

- the `Remote` from `origin` (`forge.Remote.parse(integrations_run._origin_url(repo))`, the URL cached per process),
  which must be an `azure_repos` remote, else `HostError(NOT_AZURE_ORIGIN)` (C6);
- the connection (`integrations_run.connection_for(repo, cfg)`), else `HostError(integrations.NO_CONNECTION_LINE)`;
- the repository's GUID by `GET git/repositories/{name}` (the name quoted by `ado_http`), cached in a module dict keyed
  by `(origin, org, project, repo name)` for the life of the process, never written to disk. The reply's `id` must be a
  GUID (`[0-9a-fA-F]{8}-…`), else `AdoError("refused")`.

The token is read with `ado_auth.token(conn)` at the start of each forge method that calls Azure, right after the
method's `url` check (below), held in a local variable for that method only, and never cached in a module global or
on the object.

**URLs.** Every method that takes a `url` checks it against the repository first: it must fully match
`pr_url_pattern()`, and its organization, project and repository segments must equal the `origin`'s (compared
case-insensitively, after one percent-decode). A URL for another repository is `HostError(OTHER_REPO_URL)` (C6) before
any token read or request, so an event cannot steer a call elsewhere. The PR id is the `/pullrequest/(\d{1,9})` number. The URL the forge returns is
built from the origin's parts and the reply's integer `pullRequestId`:
`https://dev.azure.com/{org}/{project}/_git/{repo}/pullrequest/{id}`, or
`https://{org}.visualstudio.com/{project}/_git/{repo}/pullrequest/{id}` for a `visualstudio.com` origin, each segment
quoted as `ado_http` quotes a path segment.

| Method | Azure Repos call | Notes |
|---|---|---|
| `create_draft_pr(wt, base, branch, title, body_file, *, work_item=None)` | `POST …/pullrequests` with `sourceRefName: refs/heads/<branch>`, `targetRefName: refs/heads/<base>`, `title`, `description` (section 3's fitted text), `isDraft: true`, and `workItemRefs: [{"id": "<N>"}]` when `work_item` is given | Then section 4's thread. On `AdoError("conflict")` (an active PR from that branch to that target exists), it adopts that PR only under D9's rule, then brings its description and thread up to date; anything else is the `HostError`. Returns the built URL. |
| `update_pr_body(wt, url, body_file)` | `PATCH …/pullrequests/{id}` with `description` | Section 3's fitted text; then section 4's thread, created if missing. |
| `pr_head(wt, url)` | `GET …/pullrequests/{id}` → `lastMergeSourceCommit.commitId` | A 40-hex sha, else `""` (the GitHub method's meaning). |
| `pr_merge_state(wt, url)` | same `GET` | Proposal §3's mapping and strict checks (D10), field by field below. |
| `pr_mergeable(wt, url)` | same `GET` | `pr_merge_state(...).mergeable`; never raises (a failure is `UNKNOWN`), as the protocol says. |
| `mark_ready(wt, url)` | `PATCH …/pullrequests/{id}` with `isDraft: false` | |
| `comment(wt, url, body)` | `POST …/pullrequests/{id}/threads` with one comment | A plain thread, no marker. A3 has no caller on Azure (A5's merge note uses it). |
| `pr_url_pattern()` | none | Section 6. |
| `pr_ref(url)` | none | Section 6. |

The `Forge` protocol's `create_draft_pr` gains the keyword `work_item: str | None = None`; `GitHubForge` accepts and
ignores it, so every `gh` argv stays byte-identical. Section 5 says who passes it. `AzureForge` sends `workItemRefs`
only for a `work_item` that fully matches `[1-9][0-9]{0,9}` (the caller already guarantees it); any other value sends
no `workItemRefs` and raises nothing.

**`pr_merge_state`'s fields** (`forge.MergeState`; every check below failing is `AdoError("refused")`, as
`gitops.pr_merge_state`'s strict checks are a `GhError`):

| Field | From the reply | Check |
|---|---|---|
| `number` | `pullRequestId` | an `int` (not a `bool`) equal to the URL's id |
| `head` | `lastMergeSourceCommit.commitId` | 40 hex characters |
| `title` | `title` | a string |
| `state` | `status`: `active` → `OPEN`, `completed` → `MERGED`, `abandoned` → `CLOSED` | any other value is refused |
| `mergeable` | `mergeStatus`: `succeeded` → `MERGEABLE`, `conflicts` → `CONFLICTING`, `notSet`/`queued`/`rejectedByPolicy`/`failure` → `UNKNOWN`; a missing `mergeStatus` → `UNKNOWN` | any other value is refused |
| `merge_state` | Open Question 4 | |
| `draft` | `isDraft` | a `bool`; missing → `False` |
| `branch` | `sourceRefName` with its `refs/heads/` prefix removed | a string starting with `refs/heads/`, else `""` |

The proposal's "plus a reason" for `rejectedByPolicy`/`failure` has no field in `MergeState`, and A3 adds none: the
reason is A5's, when `merge` needs it.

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
  property `agentflow.prBody` (a string `"1"`), sent in Azure's property-collection form:
  `"properties": {"agentflow.prBody": {"$type": "System.String", "$value": "1"}}`. A thread carries the marker when
  its reply's `properties["agentflow.prBody"]` is an object whose `$value` is the string `"1"`; any other shape is no
  marker.
- **Found** (on every later body change, and on an adopted PR) by `GET …/threads`: the thread whose `properties` carry
  the marker **and** whose first comment's `author.id` equals the authenticated user's id (`GET _apis/connectionData`
  → `authenticatedUser.id`, cached per process per connection). A marker on a thread someone else wrote is ignored. Two
  or more matching threads: the lowest id is the runner's; the others are left alone.
- **Updated** on every body change, whether or not the description was cut: `PATCH
  …/threads/{threadId}/comments/{firstCommentId}` with `content`. When the content is already equal, no `PATCH` is
  sent. A missing thread is created then (the retry path of D7).
- The thread's id is recorded as `thread` on `pr_opened` and on `finish`'s `pr_updated` (Azure only; a GitHub event
  keeps its fields byte for byte), through `Forge.body_thread(wt, url) -> str` (C1). `pr_updated` carries it too
  because `update_pr_body` creates a missing thread (D7's retry path after an early PR), whose id would otherwise go
  unrecorded. The caller keeps the one forge object: `host = forge.for_repo(...)`, then `host.create_draft_pr(...)`
  or `host.update_pr_body(...)`, then `host.body_thread(wt, url)`, so no extra request is made. `GitHubForge` answers
  `""`. `AzureForge` answers the id this object last created or found for that `url`, with no request; holding none
  (a new object), it runs section 4's find once (`GET …/threads`) and answers the id or `""`. It never raises: any
  failure is `""`, and an event with `thread: ""` omits the field.
- **A failure** (D7): any `AdoError` from the thread's post, find or update is a `HostError` from
  `create_draft_pr`/`update_pr_body`, which every caller already handles: `finish` stops `blocked` ("Could not push …
  or open the pull request"), the `ci` step stops `blocked` ("… could not be marked ready"), and an early PR records
  `early_pr_failed`. So a PR never stays with a cut description and no full text without a stop that says so; a retry
  runs the same idempotent steps.

### 5. The body line and `workItemRefs` (D15, D5)

- `feature_lane.issue_line(params, host, *, forge_name=forge.GITHUB)` gains the forge's name as a keyword with a
  default, so today's two-argument calls (`test_tracker.py`) keep their meaning. `_issue_line_for` passes
  `cfg.hosts.forge` (`forge.GITHUB` for a `cfg` of `None`, A1's answer). For `forge_name == forge.AZURE_REPOS` with
  an `azure_boards` tracker (`host.name`) it returns `AB#<N>` (for an epic too) without asking the tracker, never
  `Fixes`, `Closes` or another keyword. Every other pair returns what it returns today (GitHub + GitHub:
  `Closes #N`/`Refs #N`; GitHub + Azure Boards: none until A6).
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
- `validate` also errors, for the same repository, on the GitHub-only vuln keys that A2 left to this slice (A2's D17,
  proposal §2 "Settings"): `vuln` in `lanes`, `vuln.sync: true` and `vuln.dependency_review: true`. They are checked
  only with GitHub on, inside the checks `validate` already runs only then (`vuln_lane`, `vuln`); with GitHub off,
  A2's one note (`issues.*` and `vuln.*` are not checked) stands, per proposal §0 "No config noise". `ci.merge_method`
  stays valid on Azure Repos (proposal §2: it maps), so it gets no message.
- Each error is reported at its key's dotted path (`verify.evidence`, `ci.auto_merge`, `ci.keep_mergeable`, `lanes`,
  `vuln.sync`, `vuln.dependency_review`) with C6's fixed text; none is a warning, and none fires for a GitHub forge.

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
- **Exact edges.** `repo` is any directory of the repository (the main checkout or a run's worktree: `origin` is the
  same). It takes no `cfg`, because `gitops` and `claims` have none: it reads the switches with
  `integrations_run.switches()`, the connections with `integrations.parse_connections` over the user file's
  `azure_devops.connections` (as `connection_for` does), and matches them with `integrations.match(conns, remote.org,
  remote.project or None)`; a tie (`integrations.Tie`) or no match is `{}`. The checks run in this order, and each
  later one runs only if the earlier passed: switch, `origin` parse and scheme, match, `git_auth`, then the token, so
  no token is read for a call that will not use it. A user file `switches()` cannot read (`layers.LayerError`) raises
  `GitError` with that error's text and reads no token. A `GIT_CONFIG_COUNT` in the runner's environment that is not
  a decimal integer from 0 to 999 raises `GitError(GIT_CONFIG_COUNT_LINE)` (C6) before the token is read, because
  appending to a count git itself would refuse cannot work. The returned dict holds exactly `GIT_CONFIG_COUNT`,
  `GIT_CONFIG_KEY_<n>` and `GIT_CONFIG_VALUE_<n>`; the developer's own `GIT_CONFIG_KEY_<i>`/`GIT_CONFIG_VALUE_<i>`
  (i < n) pass through unchanged from the env the call already uses.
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
  A4/A5, and the `lanes` (`vuln`), `vuln.sync` and `vuln.dependency_review` lines note it is an error there; §17 or §12: "Azure Repos runs: the PR, the 4000-character cut and the thread, `git_auth: pat`".
- `CLAUDE.md` and `ARCHITECTURES.md` §5: `forge_azure.py`, `pr_fit.py`, `git_auth.py`, and the seam rule's module list.
- `test_host_seams.py`: `forge_azure.py` joins the modules that may call Azure (it calls `ado_http`, never `gh`).
- No new config key: `azure_devops.connections[].git_auth` is A2's and already has its four obligations.

## Contracts

### Contracts this module provides

No route, dashboard payload or CLI output changes in A3: the dashboard and `views` read Azure PR links through the
existing `Forge.pr_url_pattern()`/`pr_ref()` (section 6), and no new response model is added.

**C1. `forge.Forge` changes** (additive; every existing caller keeps working unchanged):

```python
class Forge(Protocol):
    name: str                                   # "github" | "azure_repos" (forge.GITHUB / forge.AZURE_REPOS)
    def create_draft_pr(self, wt: Path, base: str, branch: str, title: str, body_file: Path, *,
                        work_item: str | None = None) -> str: ...   # returns the PR URL
    def body_thread(self, wt: Path, url: str) -> str: ...           # new; never raises
```

`body_thread` is the runner's full-description thread id (a string of 1 to 10 digits), or `""` when the host keeps
none or it cannot be found (section 4: answered without a request when the same object just created or found it).
`GitHubForge` takes `work_item` and ignores it, answers `body_thread` with `""`, and changes no `gh` argv.
`forge.for_repo(repo, cfg)` returns `forge_azure.forge_for(repo, cfg)` for an `azure_repos` forge with Azure DevOps
on (a new object per call), and no longer raises `NOT_YET_FORGE`.

**C2. `forge_azure.py`** (actor; imported only inside `forge.for_repo`, so only when Azure DevOps is on):

```python
NOT_YET_CI: str; NOT_YET_MERGE: str; NOT_AZURE_ORIGIN: str; OTHER_REPO_URL: str   # C6
def forge_for(repo: Path, cfg: Config) -> "AzureForge": ...           # no process, file, token or request
class AzureForge:                                                     # implements forge.Forge (C1)
    name = "azure_repos"
```

`AzureForge` implements section 2's table and section 1's unbuilt methods. Every Azure request goes through
`ado_http.request`/`pages`; it imports neither `subprocess` nor `forge_github`. A failed call raises `HostError` (an
`AdoError`, `AdoAuthError` or `integrations.HostOff` is one); `pr_mergeable` (`UNKNOWN`), `checks_at`
(`CommitChecks(None, None)`), `job_of` (`None`) and `body_thread` (`""`) never raise. No `HostError` text it raises
holds a token, a header or reply text (only `ado_http`'s fixed kind texts and C6's lines).

**C3. `pr_fit.py`** (pure: no file, clock, process or network):

```python
DESCRIPTION_MAX = 4000
POINTER = "Full description in the first comment."
def units(text: str) -> int: ...                                      # UTF-16 code units
def fit(body: str, limit: int = DESCRIPTION_MAX) -> tuple[str, bool]: ...   # (text, cut)
```

Section 3's rule, with `units(fit(b, n)[0]) <= n` for every `n >= units(POINTER) + 2`; a smaller `limit` raises
`ValueError`. `cut` is `True` exactly when the text differs from `body`, and a cut text always ends with `"\n\n" +
POINTER`.

**C4. `git_auth.py`** (actor; imports `ado_auth` only inside `env_for`, after the switch check):

```python
GIT_CONFIG_COUNT_LINE: str                                            # C6
def env_for(repo: Path) -> dict[str, str]: ...
```

Section 8's rule and edges. It returns `{}` or exactly three variables, and raises `gitops.GitError` only for an
unreadable user file, an unusable `GIT_CONFIG_COUNT` or a `pat` connection's token that cannot be read. It never
writes `os.environ`. Every call site of section 8 merges it last: `env={**<the call's env>, **git_auth.env_for(repo)}`.

**C5. Changes to A2's modules** (additive; A2's callers keep their meaning):
- `ado_auth.git_env(conn, token, index: int = 0) -> dict[str, str]`: `GIT_CONFIG_COUNT=str(index + 1)`,
  `GIT_CONFIG_KEY_<index>`, `GIT_CONFIG_VALUE_<index>`; `index=0` is today's output byte for byte (`doctor`).
- `ado_http.redact(text: str, token: str) -> str`: the public name of `_redact` (the token and its base64 forms
  become `[redacted]`); `_redact` stays as an alias so A2's code is unchanged.

**C6. Messages** (fixed texts; none holds a value from a reply, a URL or a token):

| Name | Text |
|---|---|
| `forge_azure.NOT_YET_CI` | `Watching CI on Azure Repos arrives in a later release.` |
| `forge_azure.NOT_YET_MERGE` | `Merging on Azure Repos arrives in a later release.` |
| `forge_azure.NOT_AZURE_ORIGIN` | `origin is not an Azure Repos remote, so agentflow will not call Azure Repos for it.` |
| `forge_azure.OTHER_REPO_URL` | `That pull request URL is not one of this repository's, so agentflow will not use it.` |
| `git_auth.GIT_CONFIG_COUNT_LINE` | `GIT_CONFIG_COUNT in agentflow's environment is not a number from 0 to 999; fix or unset it.` |
| `pr_fit.POINTER` | `Full description in the first comment.` |
| validate, `verify.evidence` | `verify.evidence: ci is not supported on Azure Repos yet; it arrives with Azure DevOps A4. Use local.` |
| validate, `ci.auto_merge` | `ci.auto_merge is not supported on Azure Repos yet; it arrives with Azure DevOps A5. Leave it empty.` |
| validate, `ci.keep_mergeable` | `ci.keep_mergeable is not supported on Azure Repos yet; it arrives with Azure DevOps A5. Leave it empty.` |
| validate, `lanes` | `the vuln lane needs GitHub (Dependabot and its advisories); remove vuln from lanes on Azure Repos.` |
| validate, `vuln.sync` | `vuln.sync needs GitHub's Dependabot alerts; set it to false on Azure Repos.` |
| validate, `vuln.dependency_review` | `vuln.dependency_review needs GitHub's dependency review; set it to false on Azure Repos.` |

A URL for another repository (section 2 "URLs") raises `HostError(OTHER_REPO_URL)`.

**C7. Events** (no new `state.py` handler; `REQUIRED` gains only the `ci_not_watched` row):

| Event | Fields | When |
|---|---|---|
| `pr_opened` | today's (`url`, `key`, `sha` or `early`) plus optional `thread` | `thread` only on Azure Repos and only when `body_thread` gave a non-empty id |
| `pr_updated` | today's (`url`, `key`, `sha`) plus optional `thread` | the same rule, from `finish` |
| `ci_not_watched` | `key` (the `ci` step's key), `sha` (the pushed sha `_pushed_sha()` names), `reason: "azure_repos"`; `REQUIRED`: `("key", "sha", "reason")` | once per pushed sha: a resumed `ci` step that finds one for that sha emits none |

A GitHub run's events are byte-identical to today's.

**C8. `feature_lane.issue_line(params: dict, host: Tracker, *, forge_name: str = forge.GITHUB) -> str | None`**:
section 5.

### Contracts this module needs

- A2's `ado_http.request`/`pages` and `AdoError` kinds (`conflict` for 409/412), `ado_auth.token`, `ado_auth.git_env`
  and `AdoAuthError`, `integrations.match`/`parse_connections`/`Tie`/`NO_CONNECTION_LINE`/`HostOff`,
  `integrations_run.connection_for(repo, cfg)`/`switches()` (and its `layers.LayerError`), the private
  `integrations_run._origin_url` (used as is; A3 does not rename it), and `fake_ado.FakeAdo` (scripted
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
agentflow/ado_auth.py            → C5: git_env gains index
agentflow/ado_http.py            → C5: redact() public
agentflow/integrations.py        → not_yet without NOT_YET_FORGE
agentflow/gitops.py, claims.py   → origin calls take git_auth.env_for
agentflow/feature_lane.py        → C8 issue_line, work_item, C7 thread on pr_opened/pr_updated
agentflow/ci_lane.py             → run_ci on azure_repos (section 7)
agentflow/config.py              → the six validate errors (section 7, C6)
agentflow/state.py               → C7: the ci_not_watched REQUIRED row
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
- **Validate:** the six errors on an `azure_repos` repository with GitHub on (C6's texts, at their paths), only the
  first three with GitHub off (A2's note instead of the vuln ones), none on GitHub; `ci.merge_method` gives nothing.
- **GitHub off, full lane (A2's D1 hand-off):** the end-to-end feature run above with `github.enabled: false` leaves
  `forge_github` and `tracker_github` out of `sys.modules` and the fake `gh` call log empty.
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
      repository, and, with GitHub on, for `vuln` in `lanes`, `vuln.sync` and `vuln.dependency_review` (A2's D17).
- [ ] A full feature run on Azure Repos with GitHub off imports no GitHub module and runs no `gh` (A2's D1).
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
4. **`MergeState.merge_state` on Azure Repos** (API review). `forge.MergeState.merge_state` holds GitHub's words
   (`CLEAN`, `HAS_HOOKS`, `BEHIND`, `BLOCKED`, `UNSTABLE`, `DIRTY`, `UNKNOWN`, `DRAFT`), and proposal §3 maps every
   other field but not this one; Azure has no single equivalent. No A3 caller reads it (`finish` reads only
   `pr_mergeable`; `ci_lane`'s merge path and `sync-prs` are refused on Azure by section 7), but the worktree cleanup
   and A5 will. Options: **(A, recommended)** always `UNKNOWN` in A3, so no caller can act on a guess, and A5 defines
   the mapping with `merge`; (B) map it now: `isDraft` → `DRAFT`, `mergeStatus` `conflicts` → `DIRTY`,
   `rejectedByPolicy` → `BLOCKED`, `succeeded` → `CLEAN`, anything else → `UNKNOWN`. Moot if Open Question 2 is (B).

Note from the API review (2026-12-10), not a question: two contract edits widen a recorded decision additively. D8
and proposal §3's `update_pr_body` row record the thread id on `pr_opened`; C7 also records it on `finish`'s
`pr_updated`, because `update_pr_body` can create the thread (D7's retry). And A2's D17 hand-off (the vuln `validate`
errors on Azure Repos) is now in section 7 and C6; no decision record is edited.

## Next step

Approve this spec (`Status: proposed` → `approved`), then `writing-plans`. The work touches security paths (token
handling, `gitops.py`'s git auth, `ado_auth.py`), so the plan adds `security-and-hardening` and the review uses the
`security-auditor` agent.
