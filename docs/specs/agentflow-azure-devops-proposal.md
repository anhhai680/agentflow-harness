# Proposal: Azure DevOps as a second host — Azure Repos for branches and PRs, Azure Boards for the backlog

Status: approved (2026-12-09)

Builds on `docs/specs/agentflow-issue-status-proposal.md` (what a run does to its issue),
`docs/specs/agentflow-issue-sync-proposal.md` (how issues become Backlog cards), `docs/specs/agentflow-backlog-file-proposal.md`
(`backlog.yml` and claims) and `docs/specs/agentflow-workspace-proposal.md` (several repositories, user-level settings).

## Objective

### The problem

agentflow speaks to exactly one host: GitHub, through the `gh` CLI. A team whose code lives in **Azure Repos** and
whose work lives in **Azure Boards** can't use it at all: a run can't open its PR, can't watch CI, and the Backlog
can't show the team's user stories. A developer whose workspace holds both GitHub and Azure DevOps repositories can
only point agentflow at half of them.

Today every host call goes through `gh`. A survey of the engine at `6f75a96` (`grep` plus `agentflow graph`) gives:

| Area | Module(s) | GitHub calls today |
|---|---|---|
| Open, edit and read a PR, mark it ready, comment, merge | `gitops.py` (`create_draft_pr`, `update_pr_body`, `pr_head`, `pr_merge_state`, `pr_mergeable`, `pr_merge`, `pr_comment`, `mark_pr_ready`) | `gh pr create/edit/view/ready/comment/merge` |
| Watch CI, read a failed job's log, rerun | `gitops.py` (`pr_checks`, `check_runs_at`, `statuses_at`, `job_log`, `rerun_failed`), callers `ci_lane.py`, `ci_evidence.py` | `gh pr checks`, `gh api .../check-runs`, `gh run view/rerun` |
| Callers of the PR calls | `ci_lane.py` (12), `feature_lane.py` (3), `pr_sync_run.py` (2), `retro.py`, `worktree_cleanup_run.py`, `finding_issue_lane.py`, `conditions.py` (merged PRs) | — |
| Issue intake (`--issue N`) | `intake.py` | `gh issue view` |
| Issue status (label, comment, Development link, release) | `issue_status.py` | `gh issue edit`, `gh api graphql` |
| Issues as Backlog cards, issue dependencies, closed check | `backlog.py`, `module_queue.py` | `gh issue list/view` |
| Residual findings filed as issues | `finding_issue_lane.py` | `gh issue create`, `gh label create` |
| Vuln lane (Dependabot, advisories, dependency review) | `vuln.py`, `backlog.py` | `gh api .../dependabot`, `.../advisories`, `.../dependency-graph` |
| Doctor | `doctor.py` | `gh auth status`, `gh api repos/{owner}/{repo}` |
| Display | `views.py` (`PR_URL`), `graph_runs.py` (`_PULL`, `_PR_URL`), `feature_lane.py` (`Closes #N`) | `github.com/.../pull/N` patterns |

Branch work (fetch, push by sha, delete a branch, claims on `origin`) is plain `git` and needs only
credentials to work against Azure Repos.

### What we build

1. **A host seam.** The engine stops calling `gh` directly. Each repository gets one **forge** (where its branches
   and PRs live: GitHub or Azure Repos), chosen from its `origin` URL. Separately, each repository gets one
   **tracker** (where its work items live: GitHub Issues or Azure Boards). Everything in the table above goes
   through one of these two seams.
2. **Azure Repos as a forge.** Push and fetch branches, open a draft PR linked to its work item, keep its body
   current, watch the PR's build validation and status checks, fix and requeue failed builds, mark it ready, and
   (only for a lane in `ci.auto_merge`) complete it, pinned to the pushed sha.
3. **Azure Boards as a tracker.** User stories (and bugs, and whatever the process calls its backlog items) that
   match the pack's filter become Backlog cards, and a card starts a run. `--issue N` reads work item `N`. A run moves
   its work item to an in-progress state, tags it, links its PR, and leaves its completion to the PR's merge.
4. **Azure DevOps settings.** A developer adds a connection once (organization URL plus project, and a personal
   access token) in the user file or on the dashboard's Your settings page. The token is never written to any YAML
   file, never reaches an agent or a gate, and never appears in argv, a log or an event.
5. **Both hosts at once.** The host is decided per repository, so a workspace mixes GitHub and Azure DevOps
   repositories freely, and `--all` views, the dashboard and the queue treat them alike.
6. **Plug and play: one switch per host.** GitHub and Azure DevOps are each an integration a developer turns on or off
   in agentflow's settings (`github.enabled`, `azure_devops.enabled`). Either one, or both at once, may be on. A host
   that is off is absent: none of its code loads, no call reaches it, no token for it is read, and the dashboard shows
   nothing of it. The defaults (GitHub on, Azure DevOps off) keep every existing install exactly as it is (section 0).

### Who it is for, and what success looks like

A developer at a company on Azure DevOps (for example `https://dev.azure.com/contoso/Fabrikam`) who:

- adds one connection and one token, runs `agentflow init` in an Azure Repos clone, and gets a pack whose `doctor`
  is green;
- sees the sprint's user stories on the Backlog, starts one, and gets a ready PR in Azure Repos with the story
  linked, its build validation green, and the story moved to *Active*;
- keeps their GitHub repositories in the same workspace and sees no change in them.

### Non-goals (this proposal)

- **The vuln lane on Azure DevOps.** Dependabot alerts, GitHub's advisory database and dependency review are
  GitHub-only. GitHub Advanced Security for Azure DevOps has a different API and licensing. On an Azure Repos
  repository, `validate` refuses `vuln` in `lanes` (see Config). A later proposal can add an `advanced_security` source.
- **Azure DevOps Server (on-premises).** Only the cloud (`dev.azure.com`, and the legacy `<org>.visualstudio.com`)
  is in scope. The seam keeps the base URL in one place, so on-premises is a later key, not a redesign.
- **Writing to Azure Boards beyond the run's own work item**: no creating stories from the Backlog, no sprint
  planning, no editing fields other than state, tags, links and one comment. **Assigned To is never written** (D3). (Filing residual findings as work items, slice A8,
  is the one exception, and mirrors what `finding_issue_lane.py` does on GitHub.)
- **The `az` CLI.** See Alternatives.
- **Changing the GitHub path.** With the default switches (GitHub on, Azure DevOps off), GitHub behaviour stays
  byte-identical, and the explain golden files don't change.

## Assumptions

1. Azure DevOps REST API `7.1` (`api-version=7.1`) is the contract. Every call is plain HTTPS + JSON, which the stdlib
   (`urllib.request`, `json`, `html.parser`) covers, so the engine's dependency rule (stdlib + `pyyaml`) holds.
2. An **organization-scoped** personal access token (PAT) with these scopes is enough: **Code (Read & write)**
   (branches, PRs, PR threads, statuses), **Work Items (Read & write)**, **Build (Read & execute)** (read builds and
   logs, queue policy evaluations). Doctor names any scope that is missing. Global ("All accessible organizations")
   PATs are being retired by Microsoft (announced December 2025) and are never recommended. An organization may
   restrict PAT creation by policy; v1 assumes the organizations it serves allow it (D1).
3. The repository's git credentials for `push` either already work (Git Credential Manager, SSH) or come from the
   same PAT (see "Git authentication").
4. Boards uses one of the four built-in processes (Basic, Agile, Scrum, CMMI) or an inherited one. The engine relies
   on **state categories** (`Proposed`, `InProgress`, `Resolved`, `Completed`, `Removed`), which every process has,
   and never on state names.
5. Work item text (title, description, acceptance criteria, comments) is untrusted input, exactly like an issue
   body today.

## Design

### 0. Plug and play: a switch per host (D22–D27)

GitHub and Azure DevOps are two **integrations**, and each one has its own on/off switch. A developer may run with
GitHub only, Azure DevOps only, or both at once.

**Amended by [agentflow-connect-hosts.md](agentflow-connect-hosts.md) (H3).** Connecting now turns the switch on:
pressing **Connect** reads the token or asks `az`, and contacts Azure DevOps, while the switch is still off, and saves
only when every check passes. Saved connections are listed while Azure DevOps is off, and **Remove** works (it deletes
a stored token nothing else reads). The Connect form replaces the panel's Test connection and Save token. Everything
else "off" guarantees (D24) stands.

#### The switches (D22)

Two keys in the **user file**, both in `USER_KEYS`:

```yaml
github:
  enabled: true          # default true: today's behaviour, so no existing install changes
azure_devops:
  enabled: false         # default false: opt in
  connections: [...]     # section 2
```

The dashboard's **Your settings** page gets an **Integrations** panel with two toggles, *GitHub* and
*Azure DevOps*. Each toggle opens that host's own settings below it: for GitHub, the `gh` sign-in status; for
Azure DevOps, the connections and tokens.

The switches belong to the developer, not the pack, because what they control is personal: which accounts this
machine uses, which tokens it reads, which hosts it calls. What a repository *uses* stays a team decision in its pack
(`forge.host`, `tracker.kind`, `azure_boards.*`).

**At least one must be on (D23).** With both off, agentflow could not open a PR anywhere, so the combination is
refused. `validate` reports an error in the user file, and the dashboard won't save a change that turns off the last
switch that is on ("At least one integration must stay on").

#### What a repository needs

Each repository **needs** the hosts its forge and tracker live on. Both are resolved as in section 1 (from `origin`
and the pack):

| Repository | Needs |
|---|---|
| Code on GitHub, GitHub Issues | GitHub |
| Code on Azure Repos, Azure Boards | Azure DevOps |
| Code on GitHub, work in Azure Boards | GitHub **and** Azure DevOps |
| Code on Azure Repos, GitHub Issues | Azure DevOps **and** GitHub |

A repository is **usable** when every host it needs is on. Otherwise it is **parked**:
- `validate` reports one error and `doctor` one failing check;
- `run`, `queue` and Backlog Start refuse it;
- the workspace view shows it with a badge;
- everything uses the same fix line: "This repository uses Azure DevOps (off). Turn it on in Your settings → Integrations."

A parked repository is never half-used. agentflow doesn't fall back to the host that is on, and doesn't call the host
that is off. The other repositories of the workspace work normally.

| `github` | `azure_devops` | GitHub-only repos | Azure-only repos | Mixed repos (GitHub code + Boards, or the reverse) |
|---|---|---|---|---|
| on | off (default) | work, exactly as today | parked | parked |
| off | on | parked | work | parked |
| on | on | work | work | work |
| off | off | refused (D23) | refused | refused |

#### What "off" guarantees (D24)

A host that is off is absent, not merely unused:

- **No code loaded.** `forge.py` and `tracker.py` (pure, always loaded since A1) recognise a host from `origin` and the
  pack by string parsing alone. Each host's modules are imported only **inside** `forge.for_repo`,
  `tracker.for_repo` and `claim_sync`, and only when that host is on:
  - GitHub: `forge_github` and `tracker_github`;
  - Azure DevOps: `forge_azure`, `tracker_azure`, `claims_boards`, `ado_http`, `ado_auth` and `ado_html`.

  Tests run a full feature lane with each host off and assert that host's modules are not in `sys.modules`.
- **No call.**
  - With GitHub off, `gh` is never run, not even `doctor`'s `gh auth status`. The fake `tests/bin/gh` records every
    call, and the test asserts there are none.
  - With Azure DevOps off, no HTTPS request goes to an Azure origin.
  - With either host off, the runner's own `git` never fetches, pushes or claims on an `origin` hosted there. A parked
    repository's runs can't start, so this only matters for runs already in flight (D26).
- **No secret touched.** With Azure DevOps off, no keychain lookup, no token file, no `env:` variable, and no
  `GIT_CONFIG_*` header. With GitHub off, agentflow reads no `GH_TOKEN`/`GITHUB_TOKEN` and runs no `gh auth`.
- **No UI.** `/api/info` gains `integrations: {github: bool, azure_devops: bool}`. The dashboard hides an off host's
  parts, and its routes answer `404`:
  - GitHub: issue cards, the Dependabot sync, GitHub PR links and the `gh` status.
  - Azure DevOps: the connections, the Boards fields of the pack Settings form, and the Azure badges.
- **No feature that depends on it.** With GitHub off, every GitHub-only feature is off too: the vuln lane (Dependabot,
  advisories, dependency review), `issues.sync_label` cards, and residual findings filed as GitHub issues. `validate`
  says so once, and doesn't warn per key.
- **No config noise.** `validate` doesn't check an off host's pack keys (`azure_boards.*`, `issues.*`, `vuln.*`), so a
  pack that carries both hosts' keys for different teammates still shows "0 warnings" to each of them.
  `azure_devops.connections` is kept as written and checked only for well-formedness.

#### Turning a host on (D25)

A switch takes effect at the next command and at the dashboard's next refresh, with no restart.

- **Azure DevOps.** The first time it's turned on, the connection form opens (section 2) with its Test connection
  button. Until a connection passes, its repositories show "Azure DevOps is on, but no connection matches this
  repository", and a run never gets as far as failing.
- **GitHub.** Turning it on runs the `gh` check (`gh auth status`) once and shows the result in the panel.
- **`agentflow init`.** In a repository whose host is off, `init` says how to turn the host on and stops before
  writing anything.

#### Turning a host off with work in flight (D26)

Each run records its forge and tracker in `run_started`, so the engine knows which hosts every run depends on.

- **An active run** on a host that is now off isn't cancelled or failed. At its next step it holds as
  `host_disabled` (with `host: github|azure_devops`). This is a hold like the usage governor's, so it takes no queue
  slot, and the run resumes by itself once the host is on again.
- **Cancel and archive** still work locally. Some writes to the off host are owed and can't happen now: releasing a git
  or work-item claim, removing the in-progress label or tag, finishing the progress comment. Each one is recorded as
  `host_write_pending` and done automatically the next time the host is on. Meanwhile `doctor` lists them, for example
  "AB#123 is still tagged as taken; turn Azure DevOps on to release it".
- **Nothing is deleted.** Connections, stored tokens and the `gh` login stay, so turning a host back on is instant.
  Removing an Azure connection (and its keychain entry or token file) is a separate, explicit action in the panel.

#### Why two switches and not more (D27)

There is no separate switch for Repos vs Boards, or for GitHub PRs vs GitHub Issues. Which part of a host a repository
uses is already its pack's choice (`forge.host`, `tracker.kind`). One personal switch per host, plus the pack keys,
covers every combination without a matrix of flags.

Both switches are new config keys, so each one ships with the four obligations:
- a Your settings field (`USER_FIELD_KEYS`, in the Integrations panel);
- the `validate` checks above, including D23;
- a `test_config_edit.py` case, including the refused "both off" save;
- a playbook §14 line.

### 1. The two seams: forge and tracker

```mermaid
flowchart LR
  subgraph engine["engine (unchanged callers)"]
    ci[ci_lane / feature_lane / pr_sync_run / retro / worktree_cleanup_run]
    bl[backlog / intake / issue_status / module_queue / finding_issue_lane]
  end
  ci --> F{{forge.for_repo}}
  bl --> T{{tracker.for_repo}}
  F --> FG[forge_github.py<br/>gh CLI, today's code moved]
  F --> FA[forge_azure.py<br/>Azure Repos REST]
  T --> TG[tracker_github.py<br/>gh CLI, today's code moved]
  T --> TA[tracker_azure.py<br/>Azure Boards REST]
  FA --> H[ado_http.py<br/>one HTTPS client, token, limits]
  TA --> H
```

New modules, each following the engine's "pure rules + actor" pattern:

| Module | Kind | Holds |
|---|---|---|
| `forge.py` | pure | `Remote` (host, org, project, repo, owner, name) parsed from an `origin` URL; `host_of(url)`; the neutral records (`MergeState` moves here unchanged, plus `Check`, `PrRef`); the `Forge` protocol; the mapping tables from Azure values to the neutral ones. Reads no file, clock or network. |
| `forge_github.py` | actor | Today's `gitops.py` `gh` functions, moved without change. `gitops.py` keeps thin re-exports for one release so nothing outside moves at once. |
| `forge_azure.py` | actor | The same `Forge` methods over Azure Repos (section 3). |
| `tracker.py` | pure | `WorkItem` (id, title, kind, state category, tags, parent, predecessors, url, text), the `Tracker` protocol, lane and epic rules generalised from `issues.*`. |
| `tracker_github.py` | actor | Today's issue code from `intake.py`, `issue_status.py`, `backlog.py`, `module_queue.py`, moved without change. |
| `tracker_azure.py` | actor | Azure Boards (section 4). |
| `ado_http.py` | actor | The one HTTP client for Azure DevOps (section 5). |
| `ado_auth.py` | actor | Finding a connection's token (section 6). |
| `ado_html.py` | pure | Work item HTML to plain text, with stdlib `html.parser`, length-capped. |
| `claims_boards.py` | actor | The claim on a work item: take, confirm, release, read (section 7a); the progress comment's text and its one parse pattern. |

The `Forge` protocol is exactly the set of calls the engine makes today, no more:

```python
class Forge(Protocol):
    name: str                                        # "github" | "azure_repos"
    def create_draft_pr(self, wt, base, branch, title, body_file, links: Links) -> str: ...   # returns the PR URL
    def update_pr_body(self, wt, url, body_file) -> None: ...
    def pr_head(self, wt, url) -> str: ...
    def pr_merge_state(self, wt, url) -> MergeState: ...
    def merge(self, wt, url, sha, method) -> None: ...        # replaces pr_merge(argv); argv building moves into forge_github
    def comment(self, wt, url, body) -> None: ...
    def mark_ready(self, wt, url) -> None: ...
    def checks(self, wt, url) -> list[Check] | None: ...      # None: none reported yet
    def checks_at(self, wt, sha) -> list[Check] | None: ...   # ci_evidence: the checks of one commit
    def failed_log(self, wt, check: Check) -> str: ...
    def rerun(self, wt, check: Check) -> None: ...
    def merged_branches(self, wt, limit) -> list[str]: ...    # conditions.py
    def pr_url_pattern(self) -> re.Pattern: ...               # views.py / graph_runs.py
```

`auto_merge.py` keeps its pure eligibility rules; only `merge_argv` moves into `forge_github.py`, and the forbidden-flag
rule becomes a property of each forge (GitHub: no `--admin`/`--auto`/`--delete-branch`; Azure: no `bypassPolicy`, no
auto-complete, `deleteSourceBranch: false`).

**Choosing them.** At config load, per repository:

- `forge.host: auto` (default) reads `origin`'s URL through `git remote get-url origin` (no network):
  `github.com` → `github`; `dev.azure.com`, `ssh.dev.azure.com`, `*.visualstudio.com` → `azure_repos`; anything else →
  `github` (today's behaviour, which keeps GitHub Enterprise hosts working). A pack may name the host outright.
- `tracker.kind: auto` (default) follows the forge. It may be set to `azure_boards` on a **GitHub** repository (a common
  setup: code on GitHub, work in Boards with the Azure Boards GitHub app), or to `github` with Azure Repos.
- The choice is recorded per run (`run_started.forge`, `run_started.tracker`) so a resumed run never switches host
  mid-flight; `config_trust.py` treats a change of either as a config change a resumed run may not pick up.

### 2. Settings

The settings split along the line the engine already draws: what is personal lives in the user file, what the team
shares lives in the pack.

#### User file (`~/.config/agentflow/config.yaml`), new `USER_KEYS`

```yaml
azure_devops:
  enabled: false                 # the integration's switch (section 0); github.enabled is its GitHub twin
  connections:
    - url: https://dev.azure.com/contoso/Fabrikam   # organization + project (the project is optional)
      token: keychain            # keychain | env:NAME | file   (where the PAT is; the PAT itself is never here)
      git_auth: credential_manager   # credential_manager | pat   (how the runner's own git push/fetch authenticates)
    - url: https://dev.azure.com/another-org
      token: env:ADO_PAT_ANOTHER
```

- `url` accepts `https://dev.azure.com/<org>[/<project>]` and `https://<org>.visualstudio.com[/<project>]`. It is parsed
  once, into an organization and an optional project, each checked against Azure's name rules
  (`[A-Za-z0-9][A-Za-z0-9-]{0,49}` for an organization; a project name is URL-encoded, never concatenated raw). A path,
  query, port or other host is a `validate` error.
- **Which connection a repository uses:** the one whose organization (and project, when given) matches the
  repository's `origin` (for Azure Repos), or the pack's `azure_boards.project` (for Boards on a GitHub repository).
  The most specific match wins; two equally specific matches are a `validate` error. So one connection per
  organization serves every repository in it, and a workspace with two organizations has two connections.
- `token` names a **source**, never a value. The default is `keychain` (D8). Where no keychain tool exists (no
  macOS `security`, no Linux `secret-tool`), `validate` says so and suggests `env:NAME` or `file`; it never falls back
  to a file by itself. A YAML file that holds something that looks like a PAT (52 base32
  characters, or the new 84-character format) under any key is a `validate` error that names the key, not the value.
- `git_auth` is per connection (section 6).

Each key gets its four obligations: a Your settings field (`USER_FIELD_KEYS`), `validate` checks, a
`test_config_edit.py` case, a playbook §14 line.

#### Pack (`.agentflow/config.yaml`), new keys

```yaml
forge:
  host: auto                 # auto | github | azure_repos

tracker:
  kind: auto                 # auto (follows forge.host) | github | azure_boards

azure_boards:                # read only when the tracker is azure_boards
  project: ""                # "" = the repository's own Azure project; set it when Boards lives in another project
  area_path: ""              # e.g. "Fabrikam\\Platform"; "" = the whole project (under the team's default area, if team is set)
  team: ""                   # used for @CurrentIteration; "" = the project's default team
  iteration: ""              # "" | "@CurrentIteration" | an iteration path
  types: ["User Story", "Product Backlog Item", "Requirement", "Issue", "Bug"]   # the work item types that sync
  sync_tag: ""               # like issues.sync_label: "" = off, "*" = every matching item, else items carrying this tag
  type_lanes: {Bug: bug}     # work item type: lane (first match wins); others go to issues.sync_lane
  tag_lanes: {}              # tag: lane, checked before type_lanes
  epic_types: ["Epic", "Feature"]   # a run started from one gets "Related", never transitions it
  in_progress_tag: "agentflow:in-progress"   # the claim (section 7a); "" only when backlog.claims is off
  complete_on_merge: true    # the PR completes with "complete linked work items" (transitionWorkItems)
  state_on_start: ""         # "" = the first state of category InProgress for the item's type; or a state name
  finding_type: Task         # the work item type a residual review finding is filed as (slice A8)
```

`issues.sync_lane`, `issues.epic_labels` and `issues.lane_labels` keep their GitHub meaning; the Boards keys are their
own block because Boards has types, tags and states where GitHub has only labels, and mixing them would make each
key mean two things.

On an `azure_repos` forge, the existing GitHub-only keys get `validate` messages instead of silent no-ops:
`vuln` in `lanes`, `vuln.sync: true` and `vuln.dependency_review: true` are errors; `ci.merge_method` maps (section 3),
so it stays valid.

`init` (`detect.py`) proposes `forge.host`/`tracker.kind` only when `auto` would guess wrong, and for an Azure Repos
repository proposes `backlog.claim_ref: branch` (section 7b, D13). `detect.py` also reads
`azure-pipelines.yml` (and `.azure-pipelines/*.yml`) the way it reads GitHub workflow steps today, to propose gates.

#### Dashboard

- **Your settings → Azure DevOps.** A list of connections: URL, token source, git auth. Adding one shows a
  **write-only** PAT field (never pre-filled, never sent back by any route; the page shows only "a token is stored,
  last checked 2026-12-09, scopes OK") and a **Test connection** button that calls `connectionData` and the scope probes
  (section 8) server-side. Saving with `token: keychain` writes to the OS keychain; with `file`, to a `0600` file in
  the user state root through `safeio`. The PAT never touches the user YAML. The save needs the dashboard's CSRF
  token, and a new PAT must pass Test connection **before** it replaces the stored one, so a bad or hostile paste
  can't break runs. Each replacement appends one non-secret `ado_token_replaced` line (organization, time, scopes
  seen) to the user state log (D9).
- **Repository badge.** Each repository in the workspace picker, the Backlog and the run card shows its forge and
  tracker (`GitHub`, `Azure Repos`, `Azure Boards`). A work item card shows `AB#123` and links to its Boards URL.
- **PR links.** `views.PR_URL` and `graph_runs._PR_URL` come from each forge's `pr_url_pattern()`; Azure's is
  `https://dev.azure.com/<org>/<project>/_git/<repo>/pullrequest/<n>` (and the `visualstudio.com` form).

### 3. Azure Repos as a forge

Branch work stays `git`. Everything else maps one-to-one:

| Engine call | Azure Repos REST (`https://dev.azure.com/{org}/{project}/_apis/...`) | Notes |
|---|---|---|
| `create_draft_pr` | `POST git/repositories/{repo}/pullrequests` with `isDraft: true`, `sourceRefName`, `targetRefName`, `title`, `description`, `workItemRefs: [{id}]` | The repository is addressed by the name from `origin`, resolved once to its GUID (`GET git/repositories/{name}`) and cached per run. Returns the web URL. |
| `update_pr_body` | `PATCH .../pullrequests/{id}` `description` | **Azure caps a description at 4000 characters** (confirmed: 4001 is a 400, "must not be longer than 4000 characters"). The body is cut at the last whole section that fits, ending with a line "Full description in the first comment", and the full body is kept as one PR thread the runner owns and updates on every body change (its id recorded in `pr_opened`). One renderer serves both hosts (D14). |
| `pr_head` | `GET .../pullrequests/{id}` → `lastMergeSourceCommit.commitId` | |
| `pr_merge_state` | same GET | `status` active/completed/abandoned → `OPEN`/`MERGED`/`CLOSED`; `mergeStatus` succeeded → `MERGEABLE`, conflicts → `CONFLICTING`, queued/notSet → `UNKNOWN`, rejectedByPolicy/failure → `UNKNOWN` plus a reason; `isDraft` → `draft`; `sourceRefName` → `branch`. The same strict checks as `gitops.pr_merge_state` (40-hex head, int id, known state). |
| `mark_ready` | `PATCH .../pullrequests/{id}` `isDraft: false` | |
| `comment` | `POST .../pullrequests/{id}/threads` with one comment | |
| `merge` | `PATCH .../pullrequests/{id}` `status: completed`, `lastMergeSourceCommit: {commitId: <pushed sha>}`, `completionOptions: {mergeStrategy, deleteSourceBranch: false, bypassPolicy: false, transitionWorkItems: <azure_boards.complete_on_merge and not an epic>}` | `lastMergeSourceCommit` is Azure's version of `--match-head-commit`: a moved head is refused. Completion is asynchronous: the runner polls the PR until `status: completed` (merged) or a `mergeStatus` failure, bounded by `ci.poll_s`/`ci.timeout_min`; a failure is `merge_failed`, as today. `ci.merge_method`: `merge` → `noFastForward`, `squash` → `squash`, `rebase` → `rebase`. Auto-complete (`autoCompleteSetBy`) is never set: it is Azure's `--auto`. |
| `checks` | `GET .../pullrequests/{id}/statuses` **and** `GET _apis/policy/evaluations?artifactId=vstfs:///CodeReview/CodeReviewId/{projectId}/{prId}` | Each blocking or optional **build validation** policy and each **status check** policy becomes a `Check` (`name` = the policy's display name or the status's `genre/name`; `bucket` pass/fail/pending/skipping from the evaluation status and the build result; `link` = the build's web URL). Reviewer and comment policies are **not** checks (a human approves), but they appear in the run card so "waiting on reviewers" is visible. No policy and no status → `None`, the same as "no checks reported". |
| `checks_at(sha)` | `GET git/repositories/{repo}/commits/{sha}/statuses` plus `GET build/builds?repositoryId=..&branchName=refs/pull/{id}/merge`, keeping each build whose `parameters` JSON names `system.pullRequest.sourceCommitId == sha` | A PR build runs on Azure's **merge commit** (`sourceVersion` = the PR's `lastMergeCommit`), not the head. Azure Repos builds carry **no** `triggerInfo.pr.sourceSha` (only `pr.number`, `pr.isFork`, `pr.triggerRepository`); the build's `parameters` string holds `system.pullRequest.sourceCommitId`, which equals the PR's `lastMergeSourceCommit`, the pushed sha `ci_evidence.judge` needs. `parameters` is parsed as untrusted JSON (size and depth capped), and a build without it is never evidence. Confirmed on Azure Pipelines YAML builds, which is what build validation runs (A0 check 3, resolved); a classic build without the parameter is never evidence, and `doctor` warns about it (A4's D5). `verify.ci_checks` names match the check names above. |
| `failed_log` | `GET build/builds/{id}/timeline` → failed records → `GET build/builds/{id}/logs/{logId}` | Cut to the same tail length `job_log` uses today. |
| `rerun` | `PATCH _apis/policy/evaluations/{evaluationId}` (requeue) | Requeues the policy's build. For a non-policy status, rerun is unsupported and the round counts as a fix round. |
| `merged_branches` | `GET .../pullrequests?searchCriteria.status=completed&$top=200` → `sourceRefName` | |

**Drafts get no CI on Azure (D12).** "Draft pull requests do not trigger a pipeline even if you configure a branch
policy", and no setting changes that, while the docs add that build validation "can be queued manually". agentflow's
model is draft first, ready once green, so the PR stays a draft and **the runner queues the build itself**: after each
push to a draft PR (the open, a fix round, a sync), `forge_azure.py` lists the PR's policy evaluations and requeues every
build-validation one (`PATCH _apis/policy/evaluations/{id}`, the same call as `rerun`), recording one
`ci_queued` event per evaluation. Reviewers are not notified until `mark_ready`. Then `watch_ci` watches as usual.
The build-validation policies run Azure Pipelines (A0 check 1, resolved), and this requeue is the same action as the
PR page's "Queue" button that the docs describe for drafts.

Publishing the PR (`mark_ready`) re-evaluates its policies, and Azure may queue a fresh build. So for a lane in
`ci.auto_merge`, the runner reads the policy evaluations again after `mark_ready` and completes the PR only once every
blocking build-validation evaluation is `approved` for the same pushed sha. The completion is still pinned by
`lastMergeSourceCommit` with `bypassPolicy: false`, so Azure itself refuses a merge while a policy is pending.

Kept as a safety net: if Azure ever refuses the requeue on a draft, `forge_azure.py` records `ci_queue_refused` and
falls back: every pack publishes the PR with a `[WIP] ` title prefix, watches CI as usual, and `mark_ready` removes
the prefix only once CI is green (and, with `verify.evidence: ci`, the evidence holds), so "ready once green" is never
relaxed (A4's D1, `docs/agentflow-issue-158-proposal.md`; this replaces "every other pack keeps the draft", which could
deadlock). Only a definite refusal (HTTP 400, 403, 409) counts (A4's D2). The fallback is chosen from the recorded
event, never by the model.

**Conflicts and "no checks".** Azure runs no PR build while `mergeStatus` is `conflicts`, which is the same situation
`ci.appear_min` and `_conflict_sync` already handle on GitHub. The sync loop needs no change: it sees `CONFLICTING`.

**`sync-prs` and the worktree cleanup** use only `pr_merge_state`, `merge_state` lists and pushes, so they work once the
forge does. `pr_sync.candidates` gets its PR list through a new `Forge.ready_prs(wt, branches)`.

**`retro`** opens its draft PR through `create_draft_pr`, so it works unchanged.

**PR body links (D15).** `feature_lane.issue_line` asks the tracker and the forge together:

| Forge + tracker | Body line | What completes the item |
|---|---|---|
| GitHub + GitHub Issues | `Closes #N` (`Refs #N` for an epic) | GitHub, as today |
| Azure Repos + Azure Boards | `AB#N`, never a closing keyword | `workItemRefs` links it; `transitionWorkItems` at completion moves it. A keyword such as `Fixes AB#N` could set a different state, so it is never written. |
| GitHub + Azure Boards | `Fixes AB#N` when `complete_on_merge` is on and the item is not an epic type, else `AB#N` | The Azure Boards GitHub app, on merge |

### 4. Azure Boards as a tracker

#### 4a. Which work items become Backlog cards

`tracker_azure.sync(cfg, repo)` replaces `backlog.sync_issues` for a Boards tracker and writes the same
`backlog_state.json` entries, so the Backlog, its notes ("only the first 200 shown") and the Start flow are the
existing ones. It runs one WIQL query the **engine** builds from the pack's keys (never free text from the pack, so a
pack can't inject WIQL):

```sql
SELECT [System.Id] FROM WorkItems
WHERE [System.TeamProject] = @project
  AND [System.WorkItemType] IN ('User Story', 'Bug', ...)      -- azure_boards.types, each quoted and escaped
  AND [System.State] <> ''                                    -- then filtered by state category below
  AND [System.AreaPath] UNDER 'Fabrikam\Platform'            -- when area_path is set
  AND [System.IterationPath] = @CurrentIteration('[Fabrikam]\Platform Team')   -- when iteration is set
  AND [System.Tags] CONTAINS 'agentflow'                       -- when sync_tag is a tag
ORDER BY [Microsoft.VSTS.Common.StackRank], [System.Id]
```

then one batch `POST wit/workitemsbatch` (at most 100 ids, the same `ISSUES_MAX`) for `System.Title`,
`System.WorkItemType`, `System.State`, `System.Tags`, `System.AssignedTo`, `System.Parent`, with
`$expand=relations` for predecessors. Items whose state is in category `Completed` or `Removed` are dropped, as closed
issues are today. Each item becomes a card:

- **Lane:** `tag_lanes`, then `type_lanes`, then `issues.sync_lane`.
- **Epic:** its type is in `epic_types`.
- **Blocked by:** each `System.LinkTypes.Dependency-Reverse` (Predecessor) target that is not completed, exactly like
  GitHub's `blockedBy`.
- **Taken elsewhere:** it carries `in_progress_tag` and no run on this machine holds it (the existing rule). The card
  shows the owner, phase and staleness read from the progress comment (section 7a), and Start is refused.

A failure leaves the last list and sets the note ("Azure Boards not updated: …"), and never raises, like today.

#### 4b. Importing into `backlog.yml`

For a `backlog` pack, `agentflow backlog import --from azure-boards [--dry-run]` writes one item per synced work item
(`id: ab-<n>`, `title`, `lane`, `issue: <n>`, `depends_on` from predecessors that are also imported), in one
sha-checked write to the work tree's `backlog.yml` (`backlog_file.append_items`), which never commits, like the other
imports and `add_issue_item` (not `backlog_writes`, which commits a run's own edits). `issue:` keeps its name: in a pack, it means "the item number in this
pack's tracker". An item whose number already appears is skipped. Import is one-shot; the cards above are the live view.

#### 4c. `--issue N` (intake)

`intake.py` asks the tracker for item `N`: `GET wit/workitems/{N}?$expand=relations`. The run's `issue.md` holds the
title, type, state, area, iteration, tags, `System.Description`, `Microsoft.VSTS.Common.AcceptanceCriteria` and
`Microsoft.VSTS.TCM.ReproSteps` (for a bug), each converted from HTML to text by `ado_html.py`, capped, and marked as
untrusted the way an issue body is. The run and branch name come from the title as today. `--work-item N` is an alias
for readability.

#### 4d. What a run does to its work item

`issue_status.py` becomes tracker-neutral (`mark`, `link`, `release`), with this Azure implementation:

| When | GitHub today | Azure Boards |
|---|---|---|
| Run starts | add `in_progress_label`, one comment | **claim** it (7a: `in_progress_tag` added under a revision test, so a second Start is refused); move the item to `state_on_start` (default: the first `InProgress`-category state of its type, read once from `wit/workitemtypes/{type}/states`) **only if** it is in a `Proposed`-category state; post the **progress comment** (7a). An epic type is tagged and commented, never moved. Assigned To is never written (D3). |
| Each phase change | — | edit the progress comment in place (phase, time, PR); a missing tag stops the run as `claim_lost` (7a) |
| PR opened | Development link (GraphQL), epic gets a comment | Azure Repos: `workItemRefs` already links it. GitHub forge: `AB#N` in the body. Either way, a `Hyperlink` relation to the PR URL is added only if no `ArtifactLink` to it exists, so it is never doubled. |
| PR merged | `Closes #N` closes it | Azure Repos: `transitionWorkItems` in the completion moves it to "the next logical state" (Active → Resolved, or Done/Closed by process), as Azure's own UI does. It does nothing to an item already past that (an Agile bug already Resolved stays Resolved). GitHub forge: `Fixes AB#N` in the body, and the Azure Boards GitHub app moves it. With `complete_on_merge: false`, or an epic type, the item is left for the team (D2). |
| Run ends or is archived | remove the label | remove the tag (releasing the claim) and edit the progress comment to its final line |

Every write uses a JSON Patch with a `test` op on `/rev`, so the runner never overwrites a person's concurrent edit: a
conflict is re-read once and retried, then becomes an event. As today, a failure here is an **event, never a stop**.
The two exceptions are the claim's: a refused claim at start creates no run, and a claim that is definitely gone stops
the run as `claim_lost` (7a).

#### 4e. Residual findings (`autonomy.residual_findings: issue`)

`finding_issue_lane.py` files each `medium`/`high` finding as a work item of type `azure_boards.finding_type`
(default `Task`, or `Bug`), tagged `agentflow:review-finding`, parented to the run's work item when it has one, and
linked to the PR. `finding_untracked` stays the stop when one can't be filed.

### 5. `ado_http.py`: the one client

Every Azure DevOps request goes through one function, so the security rules live in one place:

- **Fixed origin.** The URL is built from the connection's organization: `https://dev.azure.com/{org}/` (or
  `https://{org}.visualstudio.com/`). Path segments from config or from Azure replies are quoted with `urllib.parse.quote(safe="")`.
  The only URLs followed from a reply are ones on that same origin (log URLs, continuation links); anything else is refused.
- **No redirects.** A custom opener turns any 3xx into an error, because `urllib` would otherwise carry the
  `Authorization` header to wherever the redirect points.
- **TLS** with the default context (verification on). No option turns it off.
- **Auth** is `Authorization: Basic base64(":" + PAT)`, added inside the function, never logged. Any exception text that
  could carry the header is replaced with a fixed message; replies are scanned for the token before they reach an
  event, a note or a log, and redacted if found.
- **Limits.** Timeout 30 s (120 s for a log), a reply cap (8 MiB, 32 MiB for a log), JSON parsed with a depth guard
  (the `RecursionError` handling `backlog.py` already has), at most 10 continuation pages.
- **Errors** are one `AdoError(kind, status, message)`: `auth` (401/403, with "PAT expired, revoked or missing the scope
  <scope>"), `not_found`, `conflict` (409/412), `throttled` (429: honour `Retry-After` once, up to 60 s), `server`, `network`.
  Callers map them to what they map `GhError` to today.
- **Test seam.** `AGENTFLOW_ADO_BASE` replaces the origin only when it is `http://127.0.0.1:<port>/` **and**
  `AGENTFLOW_TESTING=1`; any other value is ignored with a `doctor` warning, so the seam can't send a token elsewhere.

### 6. Tokens and git authentication

**Finding the PAT** (`ado_auth.py`), by the connection's `token` source:

- `keychain` (default): macOS `security find-generic-password -s agentflow-ado -a <org>`; Linux `secret-tool lookup
  service agentflow-ado org <org>` when it is installed. The token is read from the tool's stdout, never passed in argv.
- `env:NAME`: the variable `NAME` in the **runner's** environment. `NAME` must match `[A-Z_][A-Z0-9_]{0,63}`.
- `file`: `<user state root>/secrets/ado-<org>.token`, read through `safeio` (no symlink), refused unless it is a regular
  file owned by the user with mode `0600`.

**Keeping it from agents and gates.** `run_env.py` gets an engine-floor drop list a pack can't shrink:
`AZURE_DEVOPS_EXT_PAT`, `SYSTEM_ACCESSTOKEN`, `AGENTFLOW_ADO_*`, and every `env:NAME` a connection names. Agents never
call Azure DevOps; read-only roles get no Azure command in `agents.graph_allow`-style allow lists.

**Git push and fetch.** The runner is the only one that pushes, so only its `git` calls need the PAT:

- `git_auth: credential_manager` (default, D10): agentflow adds nothing; Git Credential Manager (or SSH)
  authenticates, as `git` does for GitHub today. `doctor` checks with one `git ls-remote origin HEAD`, and when that
  fails its fix line suggests `git_auth: pat`.
- `git_auth: pat`: for the runner's own `push`, `fetch`, `ls-remote` and claim calls to an Azure remote, `gitops`
  passes the header through git's environment configuration (`GIT_CONFIG_COUNT=1`,
  `GIT_CONFIG_KEY_0=http.https://dev.azure.com/<org>/.extraheader`, `GIT_CONFIG_VALUE_0=Authorization: Basic …`), scoped
  to the organization's URL and **never in argv** (where `ps` would show it) and never in `.git/config`. These variables
  are set on that one subprocess only, so a gate or agent never inherits them.

### 7. Claims

A claim is how one developer's agentflow tells everyone else "I'm working on this item", so two people never start
the same one. Today a claim is a git ref on `origin` (`claims.py`), joined to a run by `claim_sync.py`: taken at
`pipeline.start` (a refused start leaves no run), confirmed at each phase and status change, released when the run
ends. A claim is coordination between teammates, not access control.

With an Azure Boards tracker there are two kinds of item, and each claims in its own place:

| Item | Where the claim lives | Module |
|---|---|---|
| Backed by a work item (a Boards card, `--issue N`, or a `backlog.yml` item with `issue:`) | **On the work item** (7a) | new `claims_boards.py` |
| Hand-written `backlog.yml` item with no work item | A git ref, as today, using branches on Azure Repos (7b) | `claims.py`, unchanged |

`claim_sync.py` picks the place per run and keeps its three hook points and its events (`claim_taken`,
`claim_synced`, `claim_released`, `claim_lost`), each gaining a `where: boards|git` field. The Boards claim applies
when the tracker is `azure_boards` and `backlog.claims` is on, whatever the work source kind.

#### 7a. Claims on the work item (D17–D20)

Azure work item updates are atomic: a JSON Patch can begin with `{"op": "test", "path": "/rev", "value": R}`, and Azure
rejects the whole update if anyone changed the item since revision `R`. That gives the same guarantee as the git claim's
leased push, so no git ref is needed.

- **Take (at `pipeline.start`).** Read the item (revision `R`, tags).
  - If it carries `in_progress_tag` and its progress comment names another run, the start is refused and no run is
    created. The message is "taken by <display name>, phase <phase>, updated <time>".
  - Otherwise, send one patch: `test /rev R`, then replace `System.Tags` with the current tags plus `in_progress_tag`,
    plus the `state_on_start` move from 4d.
  - If Azure rejects the test because someone edited the item meanwhile, re-read once. If the item is still untagged,
    retry. If it is now tagged, refuse the start.

  So when two developers press Start at the same moment, exactly one claim succeeds.
- **The progress comment (D18).** Right after the tag, the runner posts one comment and records its id in
  `claim_taken`. At every phase change it **edits that same comment** (`PATCH wit/workItems/{id}/comments/{commentId}`)
  and never posts another:

  > 🤖 **agentflow** — Dana Lee · run `ab-123-login-sso` · phase **build** (3/6) · updated 2026-12-09 14:20 UTC · PR !412
  > `agentflow-claim: v1 run=ab-123-login-sso`

  - The last line is fixed-format; `claims_boards.py` parses it with one anchored pattern.
  - The name comes from `connectionData`'s display name, never an email address.
  - If a person deletes the comment while the tag stays, the next phase posts a new one and records its id.
  - `azure_boards.comment` is dropped: with claims on, the progress comment is part of the claim. With claims off,
    one plain start comment is still posted, as in 4d.
- **Confirm (each phase or status change).** Read the item.
  - The tag is present and the comment names this run: edit the comment. That edit is the claim's heartbeat.
  - **The tag is gone (D19):** a person took the item back. The run stops as `claim_lost` (already in
    `config.NEVER_RESOLVED`). Its branch and PR stay, and the comment is edited to "stopped: claim removed".
  - **A network or Azure error** is a `claim_sync_failed` event and is retried at the next phase, never a stop. Only a
    claim that is definitely gone stops the run.
- **Stale (D20).** A claim is *stale* when its progress comment's `modifiedDate` is older than
  `backlog.claim_stale_h` (default 24). Other developers' Backlogs show the card as stale, as they do for git claims.
  Taking a stale item over is never automatic: `agentflow backlog release <id>` (or `--work-item N`) removes the tag with
  the same revision test and edits the comment to "released by <display name>".
- **Release (run ends, cancelled or archived).** Remove the tag with the revision test (re-read and retry on a
  conflict). Edit the comment to its final line: "done: PR !412 merged", "cancelled" or "stopped: <reason>".
- **Reading claims for the Backlog.** Card sync (4a) already has each item's tags. Only for tagged items it reads the
  newest comments (`GET .../comments?$top=20`, at most `ISSUES_MAX` items per sync) to find the progress comment, which
  gives the owner, phase and staleness on the card.
- **Trust.** The comment is runner-written but editable by anyone on the project, so it is parsed as untrusted text:
  one anchored pattern, a run id checked against the run-id grammar, and never used as a path or argv. A forged line can
  at worst make a card look taken, which is the same power that person already has by adding the tag.
- **Config.** With `backlog.claims` on and an `azure_boards` tracker, `in_progress_tag` can't be `""` (a `validate`
  error), because the tag *is* the claim. `backlog.claims` and `backlog.claim_stale_h` gain this meaning in their
  playbook §14 lines and Settings help text (the four obligations).

#### 7b. Git claims for hand-written items (D21)

A `backlog.yml` item with no `issue:` has no work item to carry its claim, so it keeps the git claim.

On Azure Repos, a custom ref is proven only through the REST Pushes API (one recorded `201`). Nothing shows that
`git push`, `ls-remote` and `fetch` handle one, or which permission covers it. Branches under `refs/heads/` are
documented, so (D13):

- **On an `azure_repos` forge, `init` proposes and `validate` requires `backlog.claim_ref: branch`**
  (`refs/heads/agentflow/claims/<id>`, which exists today). Claim branches show in the team's branch list; the
  playbook says so.
- **Permissions.** Creating a claim needs *Create branch*. The account that creates a branch gets *Force push* on it by
  default, which covers deleting it at release. `doctor` checks Create branch on the repository and that no branch
  policy covers `agentflow/claims/*` (a policy there forces every change through a PR and would refuse every claim).
- **Don't use the Refs API as compare-and-swap.** A recorded delete with a stale `oldObjectId` still returned
  `succeededCorruptRef`, so claims keep using `git push --force-with-lease` and never the REST Refs API.
- If A0 check 2 shows custom refs work over plain `git` (push, `ls-remote`, fetch), `validate` stops requiring `branch`
  and `refs` becomes allowed again on Azure. This affects only hand-written items.

### 8. Doctor

For each repository whose forge or tracker is Azure:

| Check | How | Fail means |
|---|---|---|
| Connection | a connection matches `origin` / `azure_boards.project` | add one (`fix`: the Your settings page or the YAML lines) |
| Token found | the source yields a token | keychain entry, variable or file missing |
| Token valid | `GET _apis/connectionData` | expired, revoked, wrong organization |
| Scopes | read-only probes: `GET git/repositories/{repo}` (Code), `POST wit/wiql` with `SELECT [System.Id] ... WHERE [System.Id] = 0` (Work Items), `GET build/builds?$top=1` (Build) | names the missing scope; **no write** is probed |
| Git auth | `git ls-remote origin HEAD` with the chosen `git_auth` | push will fail |
| Claims | the existing `ls-remote` of the claim prefix | as today |
| Merge method | with `ci.auto_merge` non-empty: `GET policy/configurations` → "Require a merge strategy" on the target branch allows `ci.merge_method` | the auto-merge would be refused |
| Boards | the project exists, each `azure_boards.types` entry exists, `state_on_start` (if set) is a state of each type | sync or the state move will fail |

The `gh` checks run only for repositories whose forge or tracker is GitHub. A workspace with both shows both,
per repository, in `doctor --all`.

### 9. Mixed workspaces

Nothing about the workspace is host-wide. Each `RepoContext` (`repo_context.py`) gains its resolved `forge` and
`tracker`; `status|inbox|agents|next|doctor --all`, the dashboard's per-repository routes and `agentflow queue` all
use the repository's own pair. A GitHub repository in the same workspace as an Azure one keeps calling `gh` with no
Azure code on its path, and the reverse. `workspace.calls` and the knowledge graph don't depend on the host at all.

The two switches (section 0) are machine-wide because they are personal, so they apply to every repository of the
workspace at once. Each repository is then usable or parked by what it needs: with only GitHub on, the Azure
repositories are listed with a "needs Azure DevOps (off)" badge and every GitHub repository works as today; with
both on, everything works.

## Security

The changed and new modules touch `agents.py`-adjacent environment handling (`run_env.py`), `init.py`, `detect.py`,
`intake.py` and the new token code, so this work triggers the pack's security overlay. Add `forge*.py`,
`tracker*.py`, `ado_*.py` to `overlays.security.when_paths`, and plan and review each slice with
`security-and-hardening` and the `security-auditor` agent.

| Threat | Mitigation |
|---|---|
| The PAT leaks into YAML, argv, events, logs, a PR body or a prompt | It is stored only in the keychain, a variable or a `0600` file; it is sent only as a header by `ado_http.py`; git gets it by environment, scoped to one subprocess; replies and errors are redacted; a `test_portability`-style test scans events, logs and argv produced by the fake-server suite for the test token. |
| The PAT reaches an agent or a gate, which then uses it | Engine-floor env drop list; agents never get an Azure command; a test asserts the env of a fake agent and a gate lacks every token variable. |
| The token is sent to another host (SSRF, redirect, hostile URL in a reply) | Fixed origin, no redirects, same-origin follow only, loopback-only test seam. |
| Hostile work item text (prompt injection) | Same handling as issue bodies: HTML to plain text, length cap, marked untrusted in the prompt, never used as a path, argv or WIQL. |
| WIQL injection via pack values | Engine-built WIQL; each value quoted and `'` doubled; area and iteration paths checked against a path grammar. |
| Merging past policy | `bypassPolicy` never set; auto-complete never set; `lastMergeSourceCommit` pins the sha; only for `ci.auto_merge` lanes, as on GitHub. |
| A PAT with broad scope | Doctor names the scopes it needs; the playbook requires a PAT scoped to the one organization (never "All accessible organizations", which Microsoft is retiring), with only those three scopes and the shortest expiry the team accepts. When an organization or tenant policy refuses a PAT, `doctor` names the policy rather than "invalid token" (D16). |
| A developer who doesn't use a host still exposes it (a stray token read, a `gh` call, an Azure request) | That host's switch is off: its modules aren't imported, and no call, token read or `git` traffic for it happens (D24). Tests assert it through `sys.modules`, the fake `gh` call log and the fake server's request log. |
| A replaced PAT breaks runs, or a dashboard-token holder swaps it | The dashboard writes but never reads a PAT; a new one must pass Test connection before it replaces the old; each replacement is logged without the secret (D9). |

## Rollout (each slice is one PR on the feature lane, each bumps the version from 3.58)

| Slice | What | Done when |
|---|---|---|
| **A0** probe (by hand, no engine code) | Checks 1 and 3 resolved 2026-12-09; check 2 (custom refs over plain `git`) against a scratch repository, any time before A7 | Result recorded under Open Questions; with custom refs working, `validate` stops requiring `claim_ref: branch` on Azure |
| **A1** the seams, GitHub only | `forge.py`, `tracker.py`, `forge_github.py`, `tracker_github.py`; every caller goes through them; `gitops` re-exports | Full suite green, explain golden files byte-identical, no behaviour change |
| **A2** switches, settings, tokens, doctor | `github.enabled` and `azure_devops.enabled` (section 0: parking, the both-off refusal, lazy imports, `host_disabled`, `host_write_pending`), the Integrations panel, `azure_devops.connections`, `forge.host`, `tracker.kind`, `ado_http.py`, `ado_auth.py`, the env drop list, doctor checks | All four switch combinations behave as section 0's table says; with defaults, the suite and the explain golden files are unchanged; `doctor` green against the fake server; token never in any written file |
| **A3** Azure Repos: open the PR | push with `git_auth`, `create_draft_pr`, body (with the 4000 cap), `mark_ready`, `comment`, PR links in views | A feature run on the fake server ends with a ready draft-then-ready PR |
| **A4** Azure Repos: CI | `checks`, `checks_at` (`ci_evidence`), `failed_log`, `rerun`, the conflict path | The CI fix loop and `verify.evidence: ci` pass on the fake server |
| **A5** Azure Repos: merge and keep mergeable | `merge` (async completion), `sync-prs`, worktree cleanup, `merged_branches` | `ci.auto_merge` and `keep_mergeable` work on the fake server (shipped, 3.67) |
| **A6** Azure Boards: one work item | `--issue N` intake, `mark`/`link`/`release`, `AB#N`, the work item claim and its progress comment (`claims_boards.py`, `claim_sync.py` choosing the place), `backlog release --work-item N` | A run from a user story claims it, moves it to Active, keeps one progress comment current through every phase and links the PR; a second Start is refused; removing the tag stops the run as `claim_lost` (shipped, 3.68) |
| **A7** Azure Boards: the Backlog | card sync, lanes, epics, predecessors, taken-elsewhere with owner/phase/stale from the progress comment, `backlog import --from azure-boards`, `init`/`detect` for `azure-pipelines.yml` | Stories appear as cards and start runs; import writes `backlog.yml` (shipped, 3.69) |
| **A8** findings and polish | residual findings as work items, repository badges, playbook §19 "Azure DevOps" | Playbook and doctor cover a mixed workspace end to end (shipped, 3.70) |
| **A9** Entra tokens | `token: az_cli`: a short-lived Microsoft Entra token from `az account get-access-token --resource 499b84ac-1321-427f-aa17-267ca6975798`, fetched per call batch (read as `docs/specs/agentflow-issue-163.md` D2: reused in memory until 5 minutes before `expires_on`), never cached on disk; `git_auth: pat` uses it too | A connection works in an organization that restricts PAT creation (shipped, 3.72) |

The order is deliberate (D11): Azure Repos (A3–A5) comes before Boards (A6–A7), because a run on an Azure Repos
repository can't finish without its PR, so Backlog cards alone would give no working run. A9 is committed as the first
slice after v1, not left for later (D16).

Each slice that adds a config key ships its four obligations in the same PR, and every slice adds its
`CHANGELOG.md` line.

## Testing strategy

- **A fake Azure DevOps server** (`agentflow/tests/fake_ado.py`): a stdlib `http.server` on `127.0.0.1` with scripted
  replies per route, recording each request (method, path, body, the presence, never the value, of `Authorization`),
  in the spirit of `tests/bin/gh`. No test calls Azure.
- **Pure modules** (`forge.py`, `tracker.py`, `ado_html.py`): table tests for URL parsing (every remote form, hostile
  forms: other hosts, userinfo tricks, `..`, encoded slashes), state-category mapping, `mergeStatus` mapping, WIQL
  building with hostile values, HTML conversion with hostile markup.
- **Parity tests**: the same lane scenario (`fake_agent.py` script) run once with `gh` and once with the fake server must
  give the same event sequence, apart from host-specific fields.
- **Mixed workspace**: two temp repositories, one with a `github.com` origin and fake `gh`, one with a
  `dev.azure.com` origin and the fake server; `status --all`, `doctor --all` and the dashboard's workspace routes show each with its own host.
- **Switches** (section 0), one test per row of the combination table:
  - **GitHub on, Azure off:** an Azure repository is parked, and the fake server sees no request.
  - **GitHub off, Azure on:** a GitHub repository is parked, and the fake `gh` logs no call.
  - **Both on:** a mixed repository (GitHub code with Azure Boards) runs.
  - **Both off:** refused by `validate` and by the dashboard save.

  For each off host, its modules are absent from `sys.modules` after a full lane. Turning a host off mid-run gives
  `host_disabled` and resumes when it is on again. A cancel while off leaves a `host_write_pending` that is done at
  switch-on.
- **Secrets**: the test token is a fixed sentinel; after each Azure test a check scans the run dir, the state dir,
  captured argv of every subprocess, and the env given to agents and gates, and fails if the sentinel appears.
- `test_portability.py`'s `DENYLIST` gains nothing project-specific (no organization or project names in the engine);
  the example URL lives only in docs and tests.

## Boundaries

- **Always:** the runner is the only writer to Azure (PRs, work items) as it is to GitHub; a tracker failure is an
  event, never a stop; GitHub behaviour is unchanged.
- **Ask first:** adding the `az` CLI or any Python package; writing to work items other than the run's own and its
  findings; any change to the engine floor.
- **Never:** store a PAT in YAML, argv, `.git/config`, an event or a prompt; set `bypassPolicy` or auto-complete; follow a
  redirect with the token; let an agent call Azure DevOps.

## Alternatives considered

- **The `az` CLI with the `azure-devops` extension**, mirroring `gh`. Rejected: it pulls a large Python runtime and an
  extension the user must install and log into separately, its output is less stable than the REST API, it has no
  PR-policy-evaluation or requeue commands, and authenticating it still means handing it the PAT. The REST client is a
  few hundred lines of stdlib and keeps every security rule in one place.
- **One combined "host" seam** instead of forge plus tracker. Rejected: code on GitHub with work in Azure Boards is a
  common setup, and a single seam would need a fourth combined implementation for it.
- **Mapping Boards onto the `issues.*` keys.** Rejected: labels are one dimension, Boards has types, tags, states, areas
  and iterations; overloading `issues.lane_labels` would make each key mean two things.
- **Storing the PAT in the user YAML** (like `hitl.notify` webhooks). Rejected: the user file is plain text, often
  synced or backed up; a PAT grants write access to code.

## Decisions (grilling, 2026-12-09)

Every decision below was put to the developer and accepted. Facts came from Microsoft Learn (Azure Repos pipelines,
pull requests, branch policies, permissions, the Build and Pull Requests REST 7.1 references, the Boards
auto-complete page, PAT policies, the December 2025 global-PAT retirement post) and from recorded dev.azure.com
responses in an open-source project's test fixtures.

| # | Decision |
|---|---|
| D1 | PAT only in v1. Organization-scoped, three scopes, short expiry. Entra tokens are A9. |
| D2 | `azure_boards.complete_on_merge: true` by default; epic types never move. A team that closes stories at sprint review sets `false`. |
| D3 | A run never writes Assigned To. No `assign_on_start` key. The tag says the item is taken. |
| D4 | GitHub repository + Azure Boards tracker is supported and tested in v1. Azure Repos + GitHub Issues is allowed by config but untested. |
| D5 | Live Backlog cards are the main path; `backlog import --from azure-boards` is a one-shot command. |
| D6 | `backlog.yml`'s `issue:` keeps its name and means "the item number in this pack's tracker". No new key, no migration. |
| D7 | Cloud only (`dev.azure.com`, `*.visualstudio.com`). Azure DevOps Server is out of scope. |
| D8 | `token: keychain` by default; no silent fallback to a file. |
| D9 | The dashboard may store a PAT and never shows it again. A new one must pass Test connection before it replaces the old one. Each replacement logs a non-secret `ado_token_replaced` line. |
| D10 | `git_auth: credential_manager` by default; `doctor` suggests `pat` when `ls-remote` fails. |
| D11 | Build order A1 → A2 → Repos (A3–A5) → Boards (A6–A7) → A8 → A9. |
| D12 | Draft PRs stay drafts; the runner queues build validation itself after each push (section 3, "Drafts get no CI on Azure"). |
| D13 | (A5) A PR completion on Azure Repos is asynchronous: the runner pins it to the pushed commit, polls it within `ci.timeout_min` and withdraws it on a timeout (`docs/agentflow-issue-159-proposal.md`). |
| D13 (earlier) | `backlog.claim_ref: branch` is required on Azure until A0 proves custom refs over plain `git` (section 7b); hand-written items only (D21). |
| D14 | The PR description is cut at the last whole section under 4000 characters; the full body lives in one runner-owned PR thread. |
| D15 | `Fixes AB#N` on a GitHub forge when the item should complete; plain `AB#N` on Azure Repos, where `transitionWorkItems` does the move. |
| D16 | PAT-only stands because the target organization allows PATs; `doctor` names a policy refusal; A9 (`az_cli`) is committed as the next slice. |
| D17 | An item backed by an Azure Boards work item claims on the work item: `in_progress_tag` added under a `/rev` test, so a simultaneous second Start is refused. No git ref for it (section 7a). |
| D18 | Progress shows as one runner-owned comment, edited in place at every phase (owner, run, phase, time, PR); its id is recorded so it is never posted twice. `azure_boards.comment` is dropped. |
| D19 | A person removing the tag takes the item back: the run stops as `claim_lost` at its next phase, keeping its branch and PR. A network error is never a loss. |
| D20 | A claim is stale when its progress comment is older than `backlog.claim_stale_h`; taking over stays a manual `backlog release`. |
| D21 | Hand-written `backlog.yml` items with no work item keep git claims (branches on Azure Repos, D13); A0 check 2 applies only to them. |
| D22 | One switch per host in the user file: `github.enabled` (default `true`) and `azure_devops.enabled` (default `false`), shown as two toggles in Your settings → Integrations. Either or both may be on. |
| D23 | At least one switch must be on; both off is a `validate` error and an unsavable dashboard change. |
| D24 | A host that is off is absent: its modules are never imported, no call or `git` traffic reaches it, no token for it is read, its UI and routes are hidden, and its pack keys are not validated. A repository that needs an off host is parked with one fix line, never half-used. (Amended for connecting and for saved connections by [agentflow-connect-hosts.md](agentflow-connect-hosts.md); see section 0.) |
| D25 | Turning a host on takes effect at the next command or dashboard refresh; Azure's first switch-on opens the connection form. |
| D26 | Turning a host off holds its active runs as `host_disabled` (no slot, auto-resume) and queues owed writes (claim release, tag/label removal, final progress comment) as `host_write_pending`; nothing is deleted. |
| D27 | No finer switches (Repos vs Boards, PRs vs Issues): the pack's `forge.host` / `tracker.kind` already choose the part of a host a repository uses. |

Corrected by the research: a PR build is tied to the pushed commit through the build's `parameters`
(`system.pullRequest.sourceCommitId`), not `triggerInfo.pr.sourceSha`, which Azure Repos builds don't carry.

## Open Questions (A0 checks, by hand against a real Azure repository)

No decision is open. Checks 1 and 3 are resolved (2026-12-09); check 2 is the one fact left, and it already has its
fallback.

1. **Queueing build validation on a draft. Resolved.** The repositories' build validation runs on Azure Pipelines. The
   runner queues it on a draft through the policy evaluation requeue, the same action as the documented manual queue.
   After `mark_ready`, an auto-merge lane waits for the re-evaluated policies before it completes the PR (section 3). The
   `ci_queue_refused` fallback stays as a safety net. Status-check policies (non-pipeline statuses) on drafts are still
   undocumented; the first real run's events will show what they do.
2. **Custom refs over plain `git`. Open, and only for hand-written `backlog.yml` items** (D21; work-item-backed items
   claim on the work item). Do `git push origin <sha>:refs/agentflow/claims/probe` (create, fast-forward,
   `--force-with-lease` move, delete), `git ls-remote origin 'refs/agentflow/claims/*'` and a fetch of it all work, and
   which permission governs them? Repeat the B3 probe
   (`docs/plans/2026-11-25-agentflow-harness-backlog-b3.md`, Task 1). *If not:* D13 stands for good.
3. **Classic pipelines. Resolved.** Build validation runs on Azure Pipelines YAML builds, whose `parameters` carry
   `system.pullRequest.sourceCommitId` (confirmed from recorded dev.azure.com builds). A classic build without it is
   never `ci_evidence`, and `doctor` warns when a `verify.ci_checks` name matches only classic definitions (A4's D5:
   `validate` stays offline), so another team's classic pipeline fails loudly rather than silently.

## Next step

Check 2 doesn't block approval: it concerns only hand-written items (D21), D13 already gives them branch claims, and the probe can only relax that later.
Approved 2026-12-09. Plan A1 (the seams, GitHub only) with `writing-plans`. Run check 2 by hand any time before
A7 (the Backlog, where claims start to matter) and record the result here. A7 has shipped (3.69) with check 2 still
open: hand-written items keep branch claims, `validate` errors on a non-`branch` `claim_ref` on Azure Repos, and
`doctor`'s `ado claims branch` and `ado claims policy` rows show whether those pushes can work.
