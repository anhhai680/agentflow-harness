# Spec: integrations — GitHub and Azure DevOps on/off switches, Azure connections, tokens and doctor (Azure DevOps A2) — V1

Status: proposed

**Depends on:** issue-155

Module `issue-156`, from GitHub issue #156 ("Integrations: GitHub and Azure DevOps on/off switches, Azure connections,
tokens and doctor (Azure DevOps A2)"). It is slice **A2** of `docs/specs/agentflow-azure-devops-proposal.md` (approved
2026-12-09): §0 "Plug and play: a switch per host (D22–D27)", §1 "Choosing them", §2 "Settings" (user file, the
`forge`/`tracker` pack keys, the dashboard panel), §5 "`ado_http.py`", §6 "Tokens and git authentication", §8 "Doctor",
§9 "Mixed workspaces", "Security", the Rollout row "A2" and the Testing strategy. That proposal is the design; this spec
settles what A2 builds of it, and how A2 treats the parts of Azure DevOps that only later slices build.

It builds on A1 (`docs/agentflow-issue-155-proposal.md`, merged): `forge.for_repo`, `tracker.for_repo`,
`forge.Remote.parse`/`host_of`, `forge.HostError`, and the seam rule of `test_host_seams.py`.

The run's idea step asked three questions (the run's `questions.md`), each answered as recommended. They are D1 to D3
under "Decisions"; the decisions this spec adds are D4 to D21. In short:

- Two personal switches, `github.enabled` (default `true`) and `azure_devops.enabled` (default `false`), decide which
  hosts this machine uses. Both off is refused. A repository that needs a host that is off is **parked**; a host that
  is off is **absent** (no module loaded, no call, no token read, no UI).
- Two pack keys, `forge.host` and `tracker.kind`, say which host a repository's code and work live on, resolved from
  `origin` when `auto`. Each run records its pair in `run_started`. A third, `azure_boards.project`, names the project of
  a GitHub repository's Azure Boards tracker (D18).
- A developer adds Azure DevOps connections (`azure_devops.connections`); `ado_auth.py` finds a connection's token and
  `ado_http.py` is the one HTTPS client. The token never reaches YAML, argv, `.git/config`, an event, a log, a prompt,
  an agent or a gate.
- `doctor` checks a connection end to end against Azure DevOps (a stdlib fake server in tests).
- Nothing in A2 opens a PR on Azure Repos or reads Azure Boards: an Azure Repos repository passes `validate` and
  `doctor` but its runs are refused with one fixed line (D1); a GitHub repository whose tracker is Azure Boards runs on
  GitHub and skips its tracker writes (D2).

## Objective

After A1 every GitHub call sits behind a seam, but the engine still assumes GitHub everywhere: `doctor` always runs
`gh auth status` (`doctor.py:_gh_check`), there is no setting for another host, no way to hold an Azure token, and the
environment given to agents and gates (`run_env.py`) drops no Azure token variable. A3 to A9 each need the same
foundation: the switches, the per-repository host choice, the connection settings, the token handling and the HTTP
client.

A2 builds that foundation and nothing that talks to Azure Repos or Azure Boards on a run's behalf.

**User:** a developer who wants agentflow to use GitHub only (today), Azure DevOps only, or both; and the maintainer
building A3 to A9 on top of it.

**Success:**

- With the default switches, nothing changes: the suite passes with no assertion edits beyond the ones listed under
  "Testing strategy", and the explain golden files are byte-identical.
- Each row of proposal §0's combination table behaves as the table says, with a test per row.
- A developer can add an Azure DevOps connection on the dashboard or in the user file, store its token in the OS
  keychain, an environment variable or a `0600` file, and get a green `doctor` (green against the fake server in tests).
- A host that is off leaves no trace: its modules are not in `sys.modules`, the fake `gh` records no call (GitHub off)
  and the fake Azure server records no request (Azure off).
- A fixed sentinel token never appears in the run dir, the state dir, any subprocess argv, or the env given to agents
  and gates.

## Assumptions

1. A1 is merged: `forge.py`, `tracker.py`, `forge_github.py`, `tracker_github.py` exist, `for_repo` imports its host
   module inside the call, `forge.Remote.parse` parses GitHub and Azure remotes, and `gitops.py` still carries A1's
   re-exports (A1 "Out of scope": A2 removes them).
2. Azure DevOps REST API `7.1` is the contract (proposal "Assumptions" 1); `GET _apis/connectionData`, `GET
   _apis/git/repositories/{repo}`, `POST _apis/wit/wiql` and `GET _apis/build/builds?$top=1` are read-only and enough
   for the checks of §8. Every call is stdlib `urllib.request` + `json`.
3. macOS has `/usr/bin/security`; Linux may have `secret-tool` (libsecret). `security -i` reads its commands from stdin
   and `secret-tool store` reads the secret from stdin, so neither write puts the token in argv (D11).
4. An Azure DevOps PAT is made of ASCII letters and digits only: the classic format is 52 characters of base32
   (`[a-z2-7]`), the newer one 84 alphanumeric characters carrying the `AZDO` signature (proposal §2).
5. Azure DevOps answers a request refused by an organization or tenant PAT policy with a 401/403 whose JSON names the
   policy; the plan records the exact `typeKey`/message patterns from Microsoft Learn in `ado_http.POLICY_PATTERNS` and
   the fake server replays one (D16 of the proposal: `doctor` names a policy refusal).
6. The current engine version is `3.62`; this PR bumps it to `3.63` (or past whatever `main` holds when it ships).
7. This run's own security overlay already applies: A2 changes `layers.py`, `init.py`, `doctor.py`'s token-adjacent
   checks and `run_env.py`'s neighbour code, and `agentflow/layers.py` and `agentflow/init.py` are in today's
   `overlays.security.when_paths`.

## Design

### 1. The switches (proposal §0, D22–D23)

Two keys in the **user file**, added to `layers.USER_KEYS` (`github.enabled`, `azure_devops.enabled`,
`azure_devops.connections`) and to the engine defaults (`defaults/config.yaml`: `github: {enabled: true}`,
`azure_devops: {enabled: false, connections: []}`), so `config show --effective` prints each with its layer.

- They are personal: a pack's `github` or `azure_devops` block is ignored with one `validate` warning ("a personal
  setting; set it in your user file"), as a pack's `workspace.calls` is today (D4).
- **Both off** is a `validate` error on the user file ("At least one integration must stay on") and a `Refused` from
  `config_edit.propose_user` with the same text; the dashboard shows it and saves nothing.
- A switch takes effect at the next command and at the dashboard's next refresh, with no restart (D25 of the proposal).
  The engine reads it through one function, `integrations_run.switches()`, which reads the user layer each call (no
  process-wide cache), so a run's hold (section 6) sees a change.

### 2. What a repository uses and needs (proposal §0 "What a repository needs", §1 "Choosing them")

Three new pack keys:

```yaml
forge:
  host: auto       # auto | github | azure_repos
tracker:
  kind: auto       # auto (follows the forge) | github | azure_boards
azure_boards:
  project: ""      # the Azure DevOps project of a GitHub repository's azure_boards tracker (D18)
```

`azure_boards.project` is read only on a GitHub forge with an `azure_boards` tracker, where it must be set (1–64
characters, section 4's project rules); on an `azure_repos` forge A2 does not read it (the project comes from
`origin`). The `azure_boards` block gains no other key in A2 (A6).

- `forge.host: auto` resolves from `origin`: `integrations_run.resolve(repo, cfg)` runs one `git remote get-url
  origin` (hardened, no network, the result cached per process per repository path) and passes the URL to the pure
  `forge.host_of`: `github` → `github`, `azure_repos` → `azure_repos`, anything else (no `origin`, GitHub Enterprise,
  any other host, an unparsable URL) → `github`, today's behaviour.
- `tracker.kind: auto` follows the forge (`github` → `github`, `azure_repos` → `azure_boards`).
- `integrations.needs(hosts)` gives the hosts a repository needs: `github` for a `github` forge or tracker,
  `azure_devops` for an `azure_repos` forge or an `azure_boards` tracker.
- `integrations.verdict(hosts, switches, connection)` is `Usable()` or `Parked(host, line)` (C2). A repository is parked
  when a host it needs is off, with the one fix line of proposal §0:
  `This repository uses Azure DevOps (off). Turn it on in Your settings → Integrations.` (and its GitHub twin). A
  repository that needs Azure DevOps with Azure on but no matching connection is parked with
  `Azure DevOps is on, but no connection matches this repository. Add one in Your settings → Integrations.`
  (proposal D25).
- A parked repository gets one `validate` error and one failing `doctor` check, both carrying the line; `run`, `queue`
  and the dashboard's Backlog Start refuse it with the line (section 7); the workspace views show it with a badge
  (`needs Azure DevOps (off)`).
- `forge.for_repo(repo, cfg)` and `tracker.for_repo(repo, cfg)` keep A1's signature and stay pure. They read the
  resolved pair and the switches the config carries (`cfg.hosts: Hosts` and `cfg.switches: Switches`, both filled when
  the config loads, by `integrations_run.resolve` and `integrations_run.switches`; a `cfg` of `None` is `github`/`github`
  with the engine-default switches, A1's answer, so every caller on a path GitHub-off must not reach passes its `cfg`),
  and import a host module only inside the call and only when its switch is on. A call
  for a host that is off raises `integrations.HostOff(host)` (a `HostError`) before any import; callers already treat
  `HostError` as today's `GhError`, and section 6's hold keeps a run from reaching one.
- Each run records its pair: `run_started` gains `forge` and `tracker` (D6). A resumed run uses its recorded pair, never
  a newly resolved one; `config_trust.py` treats a change of either as a config change a resumed run may not pick up
  (proposal §1). A run started before A2 has neither field and counts as `github`/`github` (D7).

### 3. Azure parts A2 does not build yet (D1, D2)

- **Azure Repos forge (D1).** With Azure DevOps on and a matching connection, a repository whose forge is
  `azure_repos` is usable: `validate` and `doctor` pass. `run`, `queue` and Start refuse it, before anything is
  created, with the one fixed line `Azure Repos runs are not supported yet; they arrive in a later release.`
  (`integrations.NOT_YET_FORGE`), so no agent time is spent. `explain` and `run --dry-run` print the line too and exit
  as a refused `run` does.
- **Azure Boards tracker on a GitHub forge (D2).** With both hosts on, a GitHub repository with `tracker.kind:
  azure_boards` runs on the GitHub forge exactly as today. `tracker.for_repo` returns `integrations.UnbuiltTracker`
  (pure, in `integrations.py`, no Azure import): each write (`add_label`, `remove_label`, `comment`, `link_pr`,
  `create_label`) does nothing, and the caller records one `tracker_unsupported` event per run (fields `tracker`,
  `what`: the first write it skipped), following the rule that a tracker failure is an event and never a stop.
  `--issue N` is refused with `Reading Azure Boards work items arrives in a later release.`, and no Boards cards sync.
  `issue_state` answers "unknown" (`module_queue` keeps its existing "can't tell" path), and the PR body carries no
  closing line (D8). The GitHub tracker features that remain are settled by D19: `autonomy.residual_findings: issue` on
  such a repository is a `validate` error, `NOT_YET_FINDINGS` ("Filing findings as Azure Boards work items arrives in a
  later release; use `human` or `carry`."), because an unfiled finding stops a run as `finding_untracked` and that guarantee
  does not weaken; the engine default is `issue`, so such a repository sets `human` or `carry`. `issues.sync_label`
  syncs no GitHub issue cards on it (`backlog.sync_issues` skips it), with one `validate` note, `NOTE_NO_CARDS`
  ("GitHub issue cards are not synced here: this repository's tracker is Azure Boards."), which is a `note`, not a
  warning. A run that passed `validate` never calls `UnbuiltTracker.create_issue`.
- An Azure Repos repository with `tracker.kind: github` (allowed, untested, proposal D4) is refused as any Azure Repos
  repository is.

### 4. Connections (proposal §2)

```yaml
azure_devops:
  enabled: true
  connections:
    - url: https://dev.azure.com/contoso/Fabrikam   # organization + optional project
      token: keychain                               # keychain (default) | env:NAME | file
      git_auth: credential_manager                  # credential_manager (default) | pat
```

- Parsing and matching are pure, in `integrations.py` (`parse_connections`, `match`, C2), because `validate` checks a
  connection's well-formedness even with Azure off (proposal D24 "No config noise"), when no Azure module may load.
- `url` is `https://dev.azure.com/<org>[/<project>]` or `https://<org>.visualstudio.com[/<project>]`, with no
  userinfo, port, query, fragment, further path or trailing segment other than one `/`. `<org>` matches
  `[A-Za-z0-9][A-Za-z0-9-]{0,49}` and is compared lower-cased; `<project>` is percent-decoded once, must be 1–64
  characters with no control character, `/`, `\` or `..`, and is compared case-insensitively. Anything else is a
  `validate` error naming the entry's index, never echoing the value past 80 printable characters.
- `token` is `keychain`, `file` or `env:NAME` with `NAME` matching `[A-Z_][A-Z0-9_]{0,63}`; `git_auth` is
  `credential_manager` or `pat`. Missing keys take their defaults; an unknown key is an error. At most 32 connections
  (D9); two entries with the same organization and project are an error.
- **Matching:** for an `azure_repos` forge, the connections whose organization equals `origin`'s, and whose project, when
  given, equals `origin`'s project. The most specific wins (organization + project over organization alone); two
  equally specific matches are a `validate` error naming both indexes. For an `azure_boards` tracker on a GitHub forge
  (D18), the connections whose project equals the pack's `azure_boards.project` (case-insensitive, `match_project`); a
  connection without a project never serves such a repository, since a project name alone would pick an organization
  by guess. No match parks the repository with `NO_CONNECTION_LINE` and is a `validate` error; two matches (the same
  project name in two organizations) are a `validate` error naming both indexes, and `connection_for` returns `None`.
  An unset `azure_boards.project` on such a repository is a `validate` error too, and it is not read on an
  `azure_repos` forge.
- **PAT-shaped values:** a string anywhere in the user file or the pack's `config.yaml` that matches the classic
  (`^[a-z2-7]{52}$`) or the new (`^[A-Za-z0-9]{84}$` containing `AZDO`) format is a `validate` error that names the
  dotted key and never the value (D10). It is checked whatever the switches say: a secret in YAML is a leak with
  Azure off too.
- Where `token: keychain` is chosen and no keychain tool exists (`security` on macOS, `secret-tool` on Linux, looked
  up on `PATH` only), `validate` reports an error for that connection when Azure is on, suggesting `env:NAME` or
  `file`; there is no silent fallback (proposal D8). With Azure off it is not checked.

### 5. Tokens: `ado_auth.py` (proposal §6)

An actor module, imported only when Azure is on (proposal D24).

- `token(conn) -> str` reads the connection's source:
  - `keychain`: macOS `security find-generic-password -s agentflow-ado -a <org> -w`; Linux `secret-tool lookup service
    agentflow-ado org <org>`. The token comes from stdout (stripped of one trailing newline), never argv; the tool runs
    with a bounded timeout and a minimal environment.
  - `env:NAME`: `os.environ[NAME]` of the runner's process.
  - `file`: `<user state root>/secrets/ado-<org>.token` read through `safeio.read_bytes` (no symlink), refused unless it
    is a regular file owned by the user with mode `0600`, at most 4 KiB, one line.
  - A missing or empty token, a non-ASCII-alphanumeric token, or a refused file raises `AdoAuthError(kind, fix)` whose
    text names the source and the organization, never a value. There is no fallback from one source to another.
- `store(conn, pat)` (the dashboard's save, D11): macOS `security -i` with `add-generic-password -U -s agentflow-ado -a
  <org> -w <pat>` on **stdin**; Linux `secret-tool store --label 'agentflow Azure DevOps <org>' service agentflow-ado
  org <org>` with the PAT on stdin; `file` through `safeio.write_new` with mode `0600` under a `0700` `secrets/`
  directory (replaced atomically with `safeio.replace_file` when one exists). `env:NAME` is never written: the panel
  says to set the variable. `store` accepts only a PAT of 20 to 256 ASCII letters and digits, so nothing can break out of
  the `security -i` line.
- `forget(conn, remaining)` (Remove connection, D3; `remaining` is the connections left after the removal):
  `security delete-generic-password -s agentflow-ado -a <org>`, `secret-tool
  clear service agentflow-ado org <org>`, or `safeio.remove` of the token file; never anything for `env:NAME`. The
  stored token is per organization, so it is forgotten only when no connection that remains names the same organization
  and source (D12).
- `git_env(conn, token) -> dict[str, str]`: `GIT_CONFIG_COUNT=1`, `GIT_CONFIG_KEY_0=http.https://dev.azure.com/<org>/.extraheader`
  (or the `visualstudio.com` origin), `GIT_CONFIG_VALUE_0=Authorization: Basic <base64(":" + token)>`, for one
  subprocess's env only. In A2 its one caller is `doctor`'s `git ls-remote origin HEAD` with `git_auth: pat`; A3 uses
  it for push and fetch.

### 6. The HTTP client: `ado_http.py` (proposal §5)

An actor module, imported only when Azure is on. One entry point:

```python
def request(conn: Connection, token: str, method: str, path: Sequence[str], *, query: Mapping[str, str] = {},
            body: object | None = None, project: bool = True, limit: int = REPLY_MAX) -> object: ...
def pages(conn, token, path, *, query={}, project=True) -> list[object]: ...   # at most PAGES_MAX continuation pages
class AdoError(HostError):   # kind: auth | policy | not_found | conflict | throttled | server | network | refused
    kind: str; status: int | None; message: str
```

- **Fixed origin.** The URL is `https://dev.azure.com/{org}/` (or `https://{org}.visualstudio.com/`), then the project
  when `project` is true and the connection has one, then `_apis/`, then each `path` segment quoted with
  `urllib.parse.quote(safe="")`, then `api-version=7.1` and the `query`. A continuation is read only from the
  `x-ms-continuationtoken` header and passed as a query value; no URL from a reply is followed in A2.
- **No redirects.** A custom `HTTPRedirectHandler` turns every 3xx into `AdoError("refused")`, so the header never goes
  elsewhere.
- **TLS** with `ssl.create_default_context()`; nothing turns verification off.
- **Auth** is `Authorization: Basic base64(":" + token)`, added inside `request`. Every exception's text is replaced
  with a fixed message per kind; a reply body is scanned for the token and its base64 form before any text from it
  leaves the function, and redacted to `[redacted]` if found.
- **Limits.** Timeout `TIMEOUT_S = 30`; a reply cap `REPLY_MAX = 8 MiB` (read one byte past the cap and refuse);
  JSON parsed with a nesting depth guard (`DEPTH_MAX = 64`, plus the `RecursionError` catch `backlog.py` has);
  `PAGES_MAX = 10`. Log calls (120 s, 32 MiB) are A4's.
- **Errors.** 401/403 → `auth` ("PAT expired, revoked or missing the scope …"), or `policy` when the reply matches
  `POLICY_PATTERNS` (Assumption 5); 404 → `not_found`; 409/412 → `conflict`; 429 → `throttled`, honouring
  `Retry-After` once, up to 60 s; 5xx → `server`; a connection, TLS or timeout fault → `network`.
- **Test seam.** `AGENTFLOW_ADO_BASE` replaces the origin only when it is exactly `http://127.0.0.1:<port>/` (port
  1–65535) **and** `AGENTFLOW_TESTING=1`; any other value is ignored, and `doctor` warns that it was ignored. With the
  seam, the path layout is the same, so the fake server sees `/<org>/<project>/_apis/...`.

### 7. Parking, refusals and holds (proposal §0, D24–D26)

- **Starting.** `pipeline.start` asks `integrations.verdict` (and D1's `NOT_YET_FORGE`, D2's `--issue` rule) first,
  before a claim, a branch, a worktree or a run dir exists, so a refused start leaves nothing, as a refused claim does
  today. `run` prints the line and exits 2; `queue` skips the repository's items and prints the line once per tick;
  the dashboard's Start answers `409` with the line.
- **`init`.** In a repository whose resolved host is off, `init` prints how to turn the host on and stops before
  writing anything (proposal D25). It reads `origin` the way `resolve` does; it never calls the host.
- **Holding (`host_disabled`).** Before each step (an agent session, a gate set, `finish`, `ci`) and before a new run's
  triage, a run checks that every host its recorded pair needs is on. If one is off, it emits `run_held` with `reason:
  host_disabled`, `host: github|azure_devops`, `key: <phase>/host`, and polls `switches()` every `governor.POLL_S`
  until the host is on (then `run_hold_ended`), a human pauses or cancels it, or the run's process ends. It reuses the
  governor's hold shape (`governor_lane.govern`): the check sits before the run-cap slot is taken, so a held run holds
  no machine-wide slot; its `{slot}` lease stays (D13). The new `host_lane.py` mixin holds it; it never raises (it fails
  open on a read fault, as the governor does, because a host that is really off still refuses through `HostOff`).
- **Owed writes (`host_write_pending`).** When a cancel, archive or end of a run would write to a host that is off, the
  write is not attempted. Instead the run records `host_write_pending` in its own `events.jsonl` with `host`, `what`
  (`claim_release`, `issue_label_remove`, and the kinds later slices add) and `target` (the claim id or the issue
  number, as text; C6). In A2 the owed writes are GitHub's: releasing a git claim on a
  GitHub `origin` and removing the issue's in-progress label (D14). A sweep, `integrations_run.settle_pending(cfg, repo)`,
  called from the dashboard's `_refresh` and each `queue` tick under a non-blocking lock (`runs/host_writes.lock`),
  reads every run of the repository's runs directory (archived ones included) and does each owed write once its host
  is on and records `host_write_done` (or keeps it pending on a failure, with a
  `host_write_failed` event at most once per hour). `doctor` lists the pending ones with a fix line ("issue #12 is
  still labelled as taken; turn GitHub on to release it").
- **Off means absent (D24).** With a host off: none of its modules is imported (GitHub: `forge_github`,
  `tracker_github`; Azure: `ado_http`, `ado_auth`, and later `forge_azure`, `tracker_azure`, `claims_boards`,
  `ado_html`); `gh` is never run, `doctor`'s `gh` checks included; no request goes to an Azure origin; no keychain
  lookup, token file or `env:` variable is read; the runner's own `git` never fetches, pushes or claims on an `origin`
  of that host (only an in-flight run could, and it holds first).
- **Off host's features and keys.** With GitHub off, the vuln lane, `issues.sync_label` cards, the Dependabot sync and
  residual findings filed as GitHub issues are off; `validate` says so in one `note`, and does not check `issues.*` or
  `vuln.*`. With Azure off, `validate` checks `azure_devops.connections` only for well-formedness (section 4).

### 8. `run_env` floor (proposal §6)

`run_env.base` and `run_env.dropped` always drop, whatever `defaults.env_inherit` says and whatever the switches say:
`AZURE_DEVOPS_EXT_PAT`, `SYSTEM_ACCESSTOKEN`, every variable starting with `AGENTFLOW_ADO_`, and every `NAME` a
connection's `token: env:NAME` names (read from the user file's well-formed connections, even with Azure off, D15).
A pack cannot shrink the list; `NEVER_DROPPED` cannot hold any of these names (a test asserts the two sets are
disjoint). `AGENTFLOW_TESTING` stays as today.

### 9. Doctor (proposal §8)

For each repository, `run_checks` first adds one `integrations` check: `ok` with the resolved pair (`forge github,
tracker github`), or `fail` with the parked line. Then:

- **GitHub's checks** (`_gh_check`, `_gh_fields_check`, `_dependabot_check`, `_merge_method_check`,
  `_dependency_review_check`) run only when GitHub is on **and** the repository needs GitHub. Their argv and texts are
  unchanged.
- **Azure's checks** run only when Azure is on and the repository needs Azure DevOps, and import `ado_auth`/`ado_http`
  inside the function:

  | Check | How | Fail means |
  |---|---|---|
  | `ado connection` | a connection matches (section 4) | add one (the Your settings page, or the YAML lines) |
  | `ado token` | `ado_auth.token(conn)` | keychain entry, variable or file missing or refused (its `fix`) |
  | `ado token valid` | `GET _apis/connectionData` (organization level) | expired, revoked, wrong organization; or the organization's policy refuses PATs, named as such |
  | `ado scopes` | read-only probes: `GET git/repositories/{repo}` (Code) and `GET build/builds?$top=1` (Build) for an `azure_repos` forge; `POST wit/wiql` with `SELECT [System.Id] FROM WorkItems WHERE [System.Id] = 0` (Work Items) for an `azure_boards` tracker | names each missing scope; no write is probed (D16) |
  | `ado git auth` | `git ls-remote origin HEAD` with the connection's `git_auth` (`pat`: `ado_auth.git_env` on that one subprocess) | push will fail; the fix suggests `git_auth: pat` when it was `credential_manager` (proposal D10) |
  | `ado test seam` | `AGENTFLOW_ADO_BASE` set but ignored | a warning only |

  The merge-method and Boards checks of proposal §8 are A5's and A7's.
- **Owed writes:** one `warn` check per `host_write_pending` that is not done.
- `doctor --all` shows each repository's own checks, so a mixed workspace shows both hosts' checks, per repository.

### 10. Dashboard (proposal §0 "No UI", §2 "Dashboard", D3, D9)

The routes follow the dashboard's existing conventions, which this section reuses and does not decide again: every
`/api/*` route needs the dashboard token (`X-Agentflow-Token`) and passes the same-site check (one `Host` the server
serves, an `Origin`, when sent, its own), which together are the dashboard's CSRF defence (there is no separate CSRF
token); an error is `{"error": "<text>"}` (`_error`), 400 for a bad body, 404 for a route that is not served, 409 when
the user file changed since the page read it (`base_sha256`) or the state refuses the action; a user route is 404
under `/api/repos/<id>/`. C7 lists every route's exact body and answer.

- **`/api/info`** (and `/api/repos/<id>/info`) gains `integrations: {"github": bool, "azure_devops": bool}`, the
  switches read for that request (`integrations_run.switches()`).
- **`/api/repos`**: each repository row gains `parked`: the parked line (section 2) or `null`, and `hosts`:
  `{"forge": ..., "tracker": ...}` or `null` for a repository that is not live. No path, URL or connection is added.
- **Your settings → Integrations** (a new user section): two toggles, *GitHub* (`github.enabled`) and *Azure DevOps*
  (`azure_devops.enabled`), saved through the existing `/api/user-config/preview|save` (`propose_user`/`save_user`;
  both keys in `USER_FIELD_KEYS`). `GET /api/user-config` gains the `integrations` object of C7, which carries the `gh`
  sign-in state from one bounded `gh auth status` per request when GitHub is on, and nothing from `gh` when it is off
  (proposal D25). Turning Azure on for the first time opens the connection form.
- **Azure DevOps panel** (shown only when Azure is on): the list of connections (URL, token source, git auth, "a token
  is stored, last checked <date>, scopes OK"), editable through `azure_devops.connections` in `USER_FIELD_KEYS` (a
  list-of-mappings field with section 4's checks in `propose_user`). The "stored" and "last checked" facts come from
  `<user state root>/integrations.log` (C7's log lines), never from a keychain or token-file read. Three new routes join
  `USER_ROUTES`; each is `POST` only, answers 404 `not found` with Azure off (read per request) and reads no body then,
  imports `ado_auth`/`ado_http` inside the handler, and takes a body of at most 4 KiB:
  - `POST /api/user-config/azure/test`: runs `connectionData` and the scope probes of D21 server-side, with the pasted
    PAT if given (held in memory only) or the stored one; answers the check rows, never a token. The routes have no
    repository, so the probes are the connection's own: for a connection with a project, three project-level probes,
    one `CheckRow` named `ado scopes` each (Code `GET git/repositories`, Build `GET build/builds?$top=1`, Work Items
    `POST wit/wiql` with the id-0 query, all read-only); an organization-only connection gets one `warn` `ado scopes`
    row, "checked per repository by doctor".
  - `POST /api/user-config/azure/token`: runs the same test with the pasted PAT and, only if it passes,
    `ado_auth.store`s it (D9 of the proposal: a new PAT must pass before it replaces the old). It **passes** when
    `connectionData` succeeds and no probed scope fails that a live workspace repository matched to this connection
    needs (D16: Code and Build for an `azure_repos` forge, Work Items for an `azure_boards` tracker, matched as
    `connection_for` matches); the other scope rows are shown only. A repository the PAT does not serve, or an
    organization-only connection, blocks nothing beyond `connectionData`. Each replacement appends one
    `ado_token_replaced` line to `integrations.log`.
  - `POST /api/user-config/azure/remove`: removes the connection from the user file through `propose_user`/`save_user`
    (so the `base_sha256` check and the validation apply), then `ado_auth.forget`s the stored token as section 5 says
    and appends one `ado_token_removed` line (D3).
  - The PAT field is write-only: no route ever returns a token, a token's length or a prefix; the page never pre-fills
    it. A request body is never logged, and no error text holds a request value (the `_log_reason` line logs the error
    text).
- **Hidden parts.** With GitHub off: issue cards (`/api/backlog` sends no card that `backlog.sync_issues` made, and
  `/api/backlog/file`'s `add_issue` op answers 404 `not found`), the Dependabot sync (`_refresh` calls neither
  `sync_issues` nor `sync_alerts`), GitHub PR links (the page draws a run's PR URL as text, never as a link) and the
  `gh` status are hidden. With Azure off:
  the connections panel and its three routes. A parked repository shows a badge in the workspace picker (from
  `/api/repos`' `parked`) and on the Backlog (`/api/backlog`'s new top-level `parked`, the same value).
- **Pack Settings form.** `forge.host`, `tracker.kind` and `azure_boards.project` go into `_PROTECTED_KEYS` (D5, D18):
  they decide where the runner pushes and whom it calls, which the page may not change.

### 11. Removing `gitops`' re-exports (A1 "Out of scope")

`gitops.py` drops the re-export block A1 left (A1's D8). `test_host_seams.py` drops its `gitops.py` exception and the
two D8 tests that guarded the re-exports; `test_autonomy.py`'s `MERGE_MODULES` drops `gitops.py` (A1's C7 said so). The
`CHANGELOG.md` line names the removal.

### 12. Docs, changelog, version, pack

- `ARCHITECTURES.md` and `CLAUDE.md` name `integrations.py`, `integrations_run.py`, `host_lane.py`, `ado_auth.py` and
  `ado_http.py`, the switches and parking.
- Playbook §14 gets one line per new key (`github.enabled`, `azure_devops.enabled`, `azure_devops.connections`,
  `forge.host`, `tracker.kind`, `azure_boards.project`); §12 gets the parked and `host_disabled` entries; §13 says how to turn Azure on.
- `CHANGELOG.md`: one `Added` line (switches, connections, doctor), one `Changed` line (`run_started` carries the host
  pair) and one `Removed` line (`gitops`' re-exports).
- Version `3.62` → `3.63` in `pyproject.toml` and `pack.ENGINE_VERSION`. The pack's `engine:` range stays (no change
  breaks a pack).
- The security overlay's `when_paths` should gain `agentflow/forge*.py`, `agentflow/tracker*.py`,
  `agentflow/ado_*.py` and `agentflow/integrations*.py`. That line is in `.agentflow/config.yaml`, which no run may
  edit (CLAUDE.md "Engine floor"), so a human adds it by hand, on `main` or on this branch before the PR merges, and
  updates the CLAUDE.md invariant that lists the overlay paths in the same edit (D20). Nothing in the run touches
  `.agentflow/` or that invariant; the PR body lists the exact line to add.

## Contracts

### Contracts this module provides

**C1. Config keys** (each with its four obligations: a Settings field or `_PROTECTED_KEYS` entry, `validate` checks, a
`test_config_edit.py` case, a playbook §14 line):

| Key | Layer | Values | Default | Settings |
|---|---|---|---|---|
| `github.enabled` | user | bool | `true` | Your settings → Integrations toggle |
| `azure_devops.enabled` | user | bool | `false` | Your settings → Integrations toggle |
| `azure_devops.connections` | user | list of `{url, token, git_auth}` (section 4) | `[]` | Your settings → Azure DevOps panel |
| `forge.host` | pack | `auto`, `github`, `azure_repos` | `auto` | `_PROTECTED_KEYS` |
| `tracker.kind` | pack | `auto`, `github`, `azure_boards` | `auto` | `_PROTECTED_KEYS` |
| `azure_boards.project` | pack | a project name (section 4's rules), or `""` | `""` | `_PROTECTED_KEYS` |

**C2. `integrations.py`** (pure: no file, clock, process or network; imports no host module):

```python
from agentflow.forge import HostError          # the one import from another engine module

HOSTS = ("github", "azure_devops")             # the switch names, in the order verdict() checks them
FORGES = ("github", "azure_repos")
TRACKERS = ("github", "azure_boards")

@dataclass(frozen=True)
class Switches:
    github: bool
    azure_devops: bool
DEFAULT_SWITCHES = Switches(github=True, azure_devops=False)   # the engine defaults (section 1)

@dataclass(frozen=True)
class Hosts:
    forge: str                                 # one of FORGES
    tracker: str                               # one of TRACKERS
GITHUB_ONLY = Hosts("github", "github")        # A1's answer, a cfg of None, a run with no recorded pair (D7)

@dataclass(frozen=True)
class Connection:
    index: int                                 # its position in azure_devops.connections (messages name it)
    org: str                                   # lower-cased
    project: str | None                        # percent-decoded once; None when the URL names none
    origin: str                                # "https://dev.azure.com" or "https://<org>.visualstudio.com", no path
    token: str                                 # "keychain" | "file" | "env:NAME"
    git_auth: str                              # "credential_manager" | "pat"

@dataclass(frozen=True)
class Usable: pass

@dataclass(frozen=True)
class Parked:
    host: str                                  # one of HOSTS
    line: str                                  # PARKED_LINE[host] or NO_CONNECTION_LINE, verbatim

class HostOff(HostError):                      # str(e) == PARKED_LINE[host]
    host: str

class Tie(ValueError):                         # two equally specific connections match
    indexes: tuple[int, int]                   # ascending

def resolve_hosts(forge_key: str, tracker_key: str, origin_host: str | None) -> Hosts: ...
def needs(hosts: Hosts) -> frozenset[str]: ...
def verdict(hosts: Hosts, switches: Switches, connection: Connection | None) -> Usable | Parked: ...
def not_yet(hosts: Hosts, issue: bool) -> str | None: ...
def parse_connections(raw: object) -> tuple[list[Connection], list[tuple[str, str]]]: ...
def match(conns: Sequence[Connection], org: str, project: str | None) -> Connection | None: ...
def match_project(conns: Sequence[Connection], project: str) -> Connection | None: ...   # D18
def pat_shaped(data: object) -> list[str]: ...
def pending(events: Sequence[dict]) -> list[dict]: ...
class UnbuiltTracker: ...                      # satisfies tracker.Tracker; name "azure_boards"
PARKED_LINE: dict[str, str]                    # keyed by HOSTS
NO_CONNECTION_LINE: str; NOT_YET_FORGE: str; NOT_YET_ISSUE: str; BOTH_OFF: str
NOT_YET_FINDINGS: str; NOTE_NO_CARDS: str      # D19: validate's error and note for an azure_boards tracker
```

Exactly:

- `resolve_hosts`: `forge_key` is `auto`, `github` or `azure_repos`; `tracker_key` is `auto`, `github` or
  `azure_boards`; `origin_host` is `forge.host_of(<origin URL>)` or `None` (no `origin`). `auto` forge is
  `origin_host` when it is `azure_repos`, else `github`; `auto` tracker is `github` for a `github` forge and
  `azure_boards` for an `azure_repos` forge. Any other key raises `ValueError` (`validate` refuses it first).
- `needs`: `{"github"}` when the forge or the tracker is `github`, plus `{"azure_devops"}` when the forge is
  `azure_repos` or the tracker is `azure_boards`.
- `verdict`: for each host of `HOSTS` in order that `needs(hosts)` holds and `switches` has off, `Parked(host,
  PARKED_LINE[host])` (so GitHub's line comes first when both are off); else, when `azure_devops` is needed and
  `connection` is `None`, `Parked("azure_devops", NO_CONNECTION_LINE)`; else `Usable()`. It never looks at `not_yet`.
- `not_yet`: `NOT_YET_FORGE` when the forge is `azure_repos`; else `NOT_YET_ISSUE` when the tracker is `azure_boards`
  and `issue` is true (the run starts from `--issue`); else `None`. Callers ask it only after `verdict` is `Usable`.
- `parse_connections`: never raises. A non-list `raw` is one error at `azure_devops.connections`; each bad entry gives
  errors at `azure_devops.connections[<i>]` or `azure_devops.connections[<i>].<key>` and is left out of the list;
  past 32 entries, one error and the rest unread; two entries with the same `(org, project)` give one error at the
  second index. A message never holds more than 80 printable characters of a value, and never a value that
  `pat_shaped` would flag.
- `match`: the connections whose `org` equals `org` (lower-cased) and whose `project` is `None` or equals `project`
  case-insensitively; the one with a project wins over one without; `None` when none match; `Tie` when the most
  specific level holds two (the two lowest indexes).
- `match_project` (D18): the connections whose `project` is not `None` and equals `project` case-insensitively (a
  connection without a project never matches); the one, else `None` for none, else `Tie` (the two lowest indexes).
  It is the rule for a GitHub forge with an `azure_boards` tracker only.
- `pat_shaped`: the dotted keys (`a.b[2].c`), sorted, of every string value matching section 4's two PAT forms; it
  walks mappings and lists only, to the layers' `MAX_DEPTH`, and never returns a value.
- `pending`: the `host_write_pending` events of one run's log (in log order) with no later `host_write_done` of the
  same `host`, `what` and `target`.
- `UnbuiltTracker` (D2, D8) satisfies A1's `tracker.Tracker`, with `name = "azure_boards"`: `issue` raises
  `HostError(NOT_YET_ISSUE)`; `issue_state` returns `None` (module_queue's "can't tell" path); `issue_status_facts`
  returns `(None, False)`; `open_issues` returns `([], False)`; `add_label`, `remove_label`, `create_label` and
  `comment` do nothing and return `None`; `link_pr` does nothing and returns `""` (nothing linked); `closing_line`
  returns `""`; `create_issue` raises `HostError(NOT_YET_FINDINGS)` (D19: `validate` refuses the one setting that
  would reach it, so a run never does). A caller that
  writes checks `isinstance(tracker, UnbuiltTracker)` first and records `tracker_unsupported` (C6) instead of calling.

**C3. `integrations_run.py`** (actor; imports no host module):

```python
def switches() -> Switches: ...
def resolve(repo: Path, forge_key: str, tracker_key: str) -> Hosts: ...
def connection_for(repo: Path, cfg: Config) -> Connection | None: ...      # D18 for a GitHub forge + azure_boards
def settle_pending(cfg: Config, repo: Path) -> None: ...
```

- `switches()` loads the user layer on every call (`layers.load_user_settings`, no process-wide cache) and returns
  `Switches` with `DEFAULT_SWITCHES` for an absent key. It raises the `layers.LayerError` every command already stops
  on when the user file cannot be read or is invalid; `host_lane` catches it and fails open (section 7).
- `resolve` is what fills `cfg.hosts` while the config loads: one hardened `git remote get-url origin` per process
  per resolved `repo` path (cached), `forge.host_of` on the URL, then `resolve_hosts`. A failed or missing `origin`
  is `origin_host=None`. It raises only `resolve_hosts`' `ValueError`.
- `connection_for` parses the user file's `azure_devops.connections` (`parse_connections`) and matches them for the
  repository's pair: for an `azure_repos` forge, `origin`'s `Remote.org` and `Remote.project`; for an `azure_boards`
  tracker on a GitHub forge, `match_project` on the pack's `azure_boards.project` (D18; an unset project matches
  nothing). It returns `None` when nothing matches, when `match` raises `Tie`
  (`validate` reports the tie), and when the pair needs no Azure DevOps. It reads no token.
- `settle_pending` never raises (section 7).

**C4. `ado_auth.py`** (actor; imported only when Azure is on):

```python
KEYCHAIN_SERVICE = "agentflow-ado"
def token_file(org: str) -> Path: ...                  # <user state root>/secrets/ado-<org>.token
def token(conn: Connection) -> str: ...
def store(conn: Connection, pat: str) -> None: ...
def forget(conn: Connection, remaining: Sequence[Connection]) -> bool: ...
def git_env(conn: Connection, token: str) -> dict[str, str]: ...
class AdoAuthError(HostError):
    kind: str      # missing | empty | malformed | refused_file | no_tool | tool_failed | env_source
    fix: str       # one fixed line naming the source and the organization, never a value
```

- `token` returns the token (section 5) or raises `AdoAuthError`; `str(e)` names the source and the organization.
- `store` raises `AdoAuthError("malformed")` before any process or file for a PAT that is not 20–256 ASCII letters and
  digits, and `AdoAuthError("env_source")` for an `env:NAME` connection; a keychain tool's failure is `tool_failed`,
  a missing tool `no_tool`.
- `forget` returns `True` when it removed a stored token, `False` when it kept it (a connection in `remaining` names
  the same organization and source, D12) or there was none; it never touches an `env:` variable; a tool's failure
  raises `AdoAuthError("tool_failed")`.
- `git_env` is pure: section 5's three variables, nothing else.

**C5. `ado_http.py`** (actor; imported only when Azure is on):

```python
TIMEOUT_S = 30; REPLY_MAX = 8 * 1024 * 1024; DEPTH_MAX = 64; PAGES_MAX = 10; API_VERSION = "7.1"
POLICY_PATTERNS: tuple[re.Pattern[str], ...]
KINDS = ("auth", "policy", "not_found", "conflict", "throttled", "server", "network", "refused")
MESSAGES: dict[str, str]                               # one fixed text per kind
def base_url(conn: Connection) -> str: ...
def seam_ignored() -> bool: ...
def request(conn: Connection, token: str, method: str, path: Sequence[str], *, query: Mapping[str, str] | None = None,
            body: object | None = None, project: bool = True, limit: int = REPLY_MAX) -> object: ...
def pages(conn: Connection, token: str, path: Sequence[str], *, query: Mapping[str, str] | None = None,
          project: bool = True) -> list[object]: ...
class AdoError(HostError):
    kind: str                                          # one of KINDS
    status: int | None                                 # the HTTP status; None for network and refused
    message: str                                       # MESSAGES[kind], plus Retry-After's wait for throttled
```

- `base_url` ends with `/`: `https://dev.azure.com/<org>/`, `https://<org>.visualstudio.com/`, or with the seam
  `http://127.0.0.1:<port>/<org>/`. `seam_ignored()` is true when `AGENTFLOW_ADO_BASE` is set and section 6 ignores it
  (doctor's `ado test seam` row).
- `request` returns the parsed JSON reply, or `None` for an empty 2xx body; `body` is sent as JSON with
  `Content-Type: application/json` (`POST`/`PATCH` only). A reply past `limit`, past `DEPTH_MAX` or not JSON is
  `AdoError("refused")`, as a 3xx is.
- `pages` returns the concatenated `value` lists of the pages; a page whose `value` is not a list, or a
  continuation past `PAGES_MAX` pages, is `AdoError("refused")`.
- No `AdoError` text, `repr` or `args` holds a token, its base64 form, a header or a reply body.

**C6. Events** (in the run's own `events.jsonl`; each new event's fields join `state.py`'s required-fields table, and
every field is text unless the row says otherwise; no field holds a URL, a token or a path):

| Event | Fields | When |
|---|---|---|
| `run_started` | adds `forge` (one of `FORGES`), `tracker` (one of `TRACKERS`); absent on a run from before A2, read as `GITHUB_ONLY` (D7) | every new run |
| `run_held` | `key: "<phase>/host"`, `reason: "host_disabled"`, `host` (one of `HOSTS`), `until` (ISO time of the hold's start: the hold has no end time) | a host the run needs is off |
| `run_hold_ended` | `key` (the governor's shape, unchanged) | the host is on again |
| `host_write_pending` | `host`, `what` (`claim_release` or `issue_label_remove` in A2), `target` (the claim id or issue number) | an owed write was not attempted |
| `host_write_done` | `host`, `what`, `target` | the sweep did it |
| `host_write_failed` | `host`, `what`, `target`, `reason` (a fixed text per failure kind, never a host's reply) | the sweep failed, at most once per hour per `(host, what, target)` |
| `tracker_unsupported` | `tracker` (`"azure_boards"`), `what` (the first skipped method's name: `add_label`, `remove_label`, `create_label`, `comment` or `link_pr`) | D2's first skipped tracker write in a run, once per run |

A reader of `run_held` that does not know `host_disabled` (an older dashboard) shows the run as held, as for the
governor's reason; `run_started` keeps every field it has.

**C7. Routes and the files they write** (section 10's conventions; every body is a JSON object, and an unknown key, a
wrong type or a body past 4 KiB is 400 with a fixed text that echoes no value):

| Route | Body | Answer |
|---|---|---|
| `GET /api/info` | none | adds `"integrations": {"github": bool, "azure_devops": bool}` |
| `GET /api/repos` | none | each row adds `"parked": str \| null` and `"hosts": {"forge": str, "tracker": str} \| null` |
| `GET /api/backlog` | none | adds `"parked": str \| null` |
| `GET /api/user-config` | none | adds `"integrations"`: `{"github": {"enabled": bool, "gh": "signed_in" \| "signed_out" \| "no_gh" \| null}, "azure_devops": {"enabled": bool, "connections": [ConnectionStatus]}}`; `gh` is `null` with GitHub off (no `gh` run), `connections` is `[]` with Azure off |
| `POST /api/user-config/azure/test` | `{"url": str, "pat"?: str}` | 200 `{"ok": bool, "checks": [CheckRow]}`; 400 for a `url` `parse_connections` refuses, or no `pat` and no connection of that URL in the user file |
| `POST /api/user-config/azure/token` | `{"url": str, "pat": str}` | 200 `{"ok": true, "stored": true, "checks": [CheckRow]}`; 400 `{"error": "the token did not pass; nothing was stored", "checks": [CheckRow]}`; 400 when no connection in the user file has that URL; 409 `{"error": <AdoAuthError fix>}` for `env_source`, `no_tool` or `tool_failed` |
| `POST /api/user-config/azure/remove` | `{"base_sha256": str, "url": str, "confirm": true}` | 200 `{"ok": true, "sha256": str, "restart": [...], "rescanned": bool, "token_forgotten": bool}` (the save's answer plus `token_forgotten`); 400 without `"confirm": true` or for a URL no connection has; 409 when the user file changed; when the save succeeds and `forget` raises, 200 with `"token_forgotten": false` and `"error"` holding the fix |

- `ConnectionStatus` is `{"index": int, "url": str, "token": str, "git_auth": str, "stored": bool, "checked_at": str
  | null, "scopes": [str] | null, "probed": [str] | null}`: `url`, `token` and `git_auth` are the user file's own values (the user's own data,
  served only on this token-guarded user route); `stored`, `checked_at`, `scopes` and `probed` come from the newest
  `integrations.log` line for that organization, never from a keychain or file read.
- `CheckRow` is doctor's `Check` as `{"name": str, "status": "ok" | "warn" | "fail", "detail": str, "fix": str}`, with
  section 9's `ado token valid` and `ado scopes` names; no row holds a token, a header or a reply body.
- `url` in a body is matched to a connection by `parse_connections`' `(org, project)`, never by string, and is never
  joined to a path or sent anywhere but `ado_http`'s fixed origin.
- `<user state root>/integrations.log` is JSON lines, appended through `safeio.open_append`, one line per event, each
  with `event`, `org` (lower-cased) and `at` (ISO UTC): `ado_token_replaced` adds `scopes` (the scope names that
  passed, `null` when none was probed); `ado_connection_tested` (a test of the stored token only, never of a pasted
  one) adds `ok` and `scopes`. A Connect adds `probed` to either (the scope names tried; a line without it tried all
  three). `ado_token_removed` adds nothing. A line that does not parse is skipped. Nothing else writes it.

**C8. Messages:** `integrations.PARKED_LINE`, `NO_CONNECTION_LINE`, `NOT_YET_FORGE`, `NOT_YET_ISSUE`, `BOTH_OFF`,
`NOT_YET_FINDINGS` and `NOTE_NO_CARDS` are the only texts for these cases, used by `validate`, `doctor`, `run`,
`queue`, the dashboard and `init`, character for character:

| Constant | Text |
|---|---|
| `PARKED_LINE["github"]` | `This repository uses GitHub (off). Turn it on in Your settings → Integrations.` |
| `PARKED_LINE["azure_devops"]` | `This repository uses Azure DevOps (off). Turn it on in Your settings → Integrations.` |
| `NO_CONNECTION_LINE` | `Azure DevOps is on, but no connection matches this repository. Add one in Your settings → Integrations.` |
| `NOT_YET_FORGE` | `Azure Repos runs are not supported yet; they arrive in a later release.` |
| `NOT_YET_ISSUE` | `Reading Azure Boards work items arrives in a later release.` |
| `BOTH_OFF` | `At least one integration must stay on.` |
| `NOT_YET_FINDINGS` | ``Filing findings as Azure Boards work items arrives in a later release; use `human` or `carry`.`` |
| `NOTE_NO_CARDS` | `GitHub issue cards are not synced here: this repository's tracker is Azure Boards.` |

`run` prints the line to stderr and exits 2; the dashboard's Start answers 409 `{"error": <line>}`; `doctor`'s
`integrations` row is `fail` with the line as its `detail`.

**C9. Test seams:** `AGENTFLOW_ADO_BASE` (exactly `http://127.0.0.1:<port>/`, port 1–65535, and only with
`AGENTFLOW_TESTING=1`; any other value is ignored and `ado_http.seam_ignored()` is true), and
`agentflow/tests/fake_ado.py` (section "Testing strategy").

### Contracts this module needs

From issue-155 (A1): `forge.for_repo`, `tracker.for_repo`, `forge.host_of`, `forge.Remote`, `forge.HostError`,
`forge_github`/`tracker_github` imported only inside `for_repo`, and `test_host_seams.py`'s rule.

## Commands

```bash
# While working (the files a task touched)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_integrations.py agentflow/tests/test_ado_auth.py agentflow/tests/test_ado_http.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_switches.py agentflow/tests/test_doctor.py agentflow/tests/test_run_env.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py agentflow/tests/test_layers.py agentflow/tests/test_host_seams.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py --import-mode=prepend -q
bin/agentflow validate

# Before the PR
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
git diff --exit-code main -- agentflow/tests/fixtures/explain/
```

## Project structure

```
agentflow/integrations.py          new, pure: switches, hosts, needs, verdict, connections, PAT shapes, lines, UnbuiltTracker
agentflow/integrations_run.py      new, actor: switches(), resolve(), connection_for(), settle_pending()
agentflow/host_lane.py             new, Executor mixin: the host_disabled hold
agentflow/ado_auth.py              new, actor: token sources, store, forget, git_env
agentflow/ado_http.py              new, actor: the one HTTPS client, AdoError
agentflow/forge.py, tracker.py     for_repo reads cfg.hosts and the switches; HostOff before any import
agentflow/layers.py                USER_KEYS gains the three user keys
agentflow/defaults/config.yaml     github, azure_devops, forge, tracker defaults
agentflow/config.py                Config.hosts; validate checks (sections 1, 2, 4, 7)
agentflow/config_trust.py          forge/tracker change is a config change
agentflow/config_edit.py           Integrations section, connections field, BOTH_OFF refusal, _PROTECTED_KEYS
agentflow/run_env.py               the token drop floor
agentflow/pipeline.py, flow.py     start refusals; run_started fields; host hold before steps
agentflow/lanes.py                 Executor gains HostLane
agentflow/issue_status.py, intake.py, claim_sync.py, run_control.py   tracker_unsupported, --issue refusal, owed writes
agentflow/doctor.py                integrations check; gh checks gated; Azure checks
agentflow/init.py                  host-off stop
agentflow/dashboard.py, dashboard_ui/*.js   /api/info integrations, Integrations panel, azure routes, hidden parts
agentflow/repo_context.py, workspace_view.py   the parked badge
agentflow/gitops.py                re-exports removed
agentflow/tests/fake_ado.py        new: stdlib fake Azure DevOps server
agentflow/tests/bin/security, tests/bin/secret-tool   new: fake keychain tools recording argv and stdin presence
agentflow/tests/test_integrations.py, test_ado_auth.py, test_ado_http.py, test_switches.py   new
agentflow/tests/test_config_edit.py, test_doctor.py, test_run_env.py, test_layers.py, test_host_seams.py, test_autonomy.py   cases added
ARCHITECTURES.md, CLAUDE.md, docs/agentflow-playbook.md, CHANGELOG.md, pyproject.toml, agentflow/pack.py   docs and version
```

## Testing strategy

pytest in `agentflow/tests/`, with `tests/bin/gh`, `fake_agent.py` and the new `fake_ado.py`; no real `gh`, Azure,
keychain or network.

- **`fake_ado.py`**: a stdlib `http.server` on `127.0.0.1:0`, started per test, with scripted replies per
  `(method, path)` and a request log of method, path, query, body and whether `Authorization` was present (never its
  value). Tests reach it with `AGENTFLOW_ADO_BASE` and `AGENTFLOW_TESTING=1`.
- **`test_integrations.py`** (pure): `resolve_hosts` for every `forge.host`/`tracker.kind`/origin combination;
  `needs` and `verdict` for the four rows of proposal §0's table, plus the no-connection case; `parse_connections` with
  every valid form and hostile forms (userinfo, port, query, fragment, extra segments, `..`, `%2F`, backslash, control
  characters, overlong organization, non-string values, more than 32 entries, duplicates, unknown keys, bad `env:`
  names); `match` most-specific and tie; `pat_shaped` on both formats, nested keys, lists, and near misses (51/53
  characters, a 40-hex sha, a 64-hex digest); `pending` over event sequences; `UnbuiltTracker` writes call nothing.
- **`test_ado_http.py`**: against `fake_ado.py`: URL building with hostile project names (quoted, never a new
  segment); a 3xx is `refused` and the redirect target gets no request; each status maps to its kind, `policy` from a
  `POLICY_PATTERNS` reply; `Retry-After` honoured once and capped; the reply cap and the depth guard; ten pages and no
  more; the token and its base64 never in an `AdoError`'s text, even when the reply echoes them; the seam ignored for a
  non-loopback URL, for `localhost`, for `https://127.0.0.1`, and without `AGENTFLOW_TESTING=1`.
- **`test_ado_auth.py`**: each source, with `tests/bin/security` and `tests/bin/secret-tool` on `PATH`; the token
  never in any recorded argv; `store` puts it on stdin only and refuses a PAT with any other character; the file source
  refuses a symlink, mode `0644`, another owner, an empty or multi-line file; no fallback between sources; `forget`
  keeps a token another connection of the organization still names; `git_env` scoped to the organization origin.
- **`test_switches.py`** (one per row of proposal §0's table, as the issue's acceptance criteria ask):
  - **GitHub on, Azure off (default):** a GitHub repository runs a full feature lane with the fake `gh`; `ado_http`
    and `ado_auth` are not in `sys.modules` afterwards (checked in a subprocess that runs the lane), and the fake Azure
    server logs no request. An Azure Repos repository is parked: one `validate` error, one failing `doctor` check, and
    `run`, `queue` and Start refuse it with the parked line.
  - **GitHub off, Azure on:** a GitHub repository is parked; an Azure Repos repository passes `validate` and `doctor`
    against the fake server and its start is refused with `NOT_YET_FORGE` (D1). Across `validate`, `doctor`,
    `status`, a `queue` tick, a dashboard refresh and that refused start, the fake `gh` logs no call and
    `forge_github`/`tracker_github` are not in `sys.modules`. The full-lane form of this check is A3's (D1).
  - **Both on:** a GitHub repository with `tracker.kind: azure_boards`, `azure_boards.project` equal to a connection's
    project and `residual_findings: carry` runs a full feature lane on the fake `gh`, records `tracker_unsupported` once
    when it has an issue number, and `--issue N` is refused (D2). `validate` on the same repository reports: an unset
    `azure_boards.project`, no matching connection (and a parked run) and two matching connections (D18);
    `residual_findings: issue` (`NOT_YET_FINDINGS`) and, with `issues.sync_label` set, the `NOTE_NO_CARDS` note, which
    is not counted as a warning (D19).
  - **Both off:** `validate` reports `BOTH_OFF`; `propose_user` refuses the save.
  - **Mid-run:** turning GitHub off while a run waits before a step gives `run_held` with `reason: host_disabled`, no
    run-cap slot held; turning it on gives `run_hold_ended` and the run carries on. A cancel while GitHub is off records
    `host_write_pending` for the claim release, and the next sweep with GitHub on does it and records
    `host_write_done`.
- **Secrets**: a fixed sentinel token is used in every Azure test; after each, a helper scans the run dir, the state
  dir (including `integrations.log`), every argv the fakes recorded, and the env given to `fake_agent.py` and to a gate,
  and fails on the sentinel or its base64 form.
- **`test_run_env.py`**: the floor drops `AZURE_DEVOPS_EXT_PAT`, `SYSTEM_ACCESSTOKEN`, `AGENTFLOW_ADO_X` and a
  connection's `env:NAME` whatever `defaults.env_inherit` says; `NEVER_DROPPED` is disjoint from them.
- **`test_doctor.py`**: green against the fake server; a missing scope named (Code, Build, Work Items each); a policy
  refusal named; `git_auth: pat` passes the header by env only; `gh` checks skipped when GitHub is off or the repository
  doesn't need it; the ignored-seam warning; a pending owed write listed.
- **`test_config_edit.py`**: a case per new key (the two toggles, the connections field with an invalid URL refused,
  `forge.host`/`tracker.kind`/`azure_boards.project` refused as protected) and the refused both-off save.
- **Dashboard**: `/api/info` carries `integrations`; the three Azure routes need both tokens, answer `404` with Azure
  off, never return a token; `token` writes only after a passing test (D21: `connectionData` and every scope a live
  matched repository needs; an organization-only connection stores on `connectionData` alone, with its one `warn`
  row) and appends `ado_token_replaced`; `remove` needs
  `confirm` and appends `ado_token_removed`; hidden GitHub routes answer `404` with GitHub off. `test_dashboard_js.py`
  covers the panel's write-only field (never set from a reply).
- **Existing tests**: with the default switches no assertion changes, except `test_host_seams.py` (the `gitops.py`
  exception and the two re-export tests go, section 11), `test_autonomy.py`'s `MERGE_MODULES` (drops `gitops.py`) and
  any test that pins the exact field set of `run_started` (gains `forge`, `tracker`). The explain golden files are
  byte-identical.

## Boundaries

- **Always:** keep GitHub behaviour byte-identical with the default switches; keep `integrations.py`, `forge.py` and
  `tracker.py` pure; import a host's modules only when its switch is on; keep a tracker failure an event, never a stop;
  run the four obligations for every new key; run `uvx ruff@0.17.4 check .`.
- **Ask first:** adding a Python package or the `az` CLI; any write to Azure DevOps (A2 makes none: every Azure call is a
  read); any change to the engine floor beyond the `run_env` drop list; widening a route's answer to include anything
  derived from a token.
- **Never:** put a token in YAML, argv, `.git/config`, an event, a log, a prompt, an error text or a reply; follow a
  redirect with the token; turn TLS verification off; fall back from one token source to another; let an agent or a
  gate inherit a token variable; edit `.agentflow/config.yaml` or the explain golden files in the run.
- **Security overlay:** the change touches `layers.py`, `init.py`, `run_env.py` and new token code, so the plan and
  the review use `security-and-hardening` and the `security-auditor` agent. Sections 4–6 and 8 are the review's
  checklist; the threat table of the proposal's "Security" section applies as written.

## Success criteria

1. Each row of proposal §0's combination table has a passing test in `test_switches.py`: GitHub-only, Azure-only, both,
   and both-off refused.
2. With Azure off, after a full feature lane on a GitHub repository, `ado_http` and `ado_auth` are not in `sys.modules`
   and the fake Azure server logged no request. With GitHub off, across `validate`, `doctor`, `status`, a `queue` tick,
   a dashboard refresh and a refused start, `forge_github` and `tracker_github` are not in `sys.modules` and the fake
   `gh` logged no call (D1).
3. Turning a host off mid-run gives `run_held` with `reason: host_disabled` and no run-cap slot; turning it on resumes
   the run by itself. A cancel while off records `host_write_pending`, and the sweep completes it after switch-on.
4. The fixed sentinel token never appears in the run dir, the state dir, any recorded subprocess argv, or the env given
   to agents and gates.
5. `doctor` is green against `agentflow/tests/fake_ado.py`, names a missing scope, and names a policy refusal.
6. With the default switches, the full suite passes with only the test edits listed under "Testing strategy", and
   `agentflow/tests/fixtures/explain/*.txt` are byte-identical to `main`.
7. Each of the six new keys has its four obligations; `bin/agentflow validate` prints "0 warnings" on this repository.
8. `gitops.py` holds no re-export of the forge modules, and `test_host_seams.py` has no `gitops.py` exception.
9. The version is bumped in both places, `CHANGELOG.md` has its lines, `test_packaging.py` and `test_portability.py`
   pass, and `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Out of scope (deferred)

- Opening, updating, watching, merging or syncing a PR on Azure Repos, and `git_auth: pat` for push and fetch: A3–A5.
  Until A3, an Azure Repos repository's runs are refused (D1).
- The full-lane `sys.modules`/fake-`gh` check with GitHub off: A3, when an Azure Repos run can finish (D1).
- Reading or writing Azure Boards (`--issue N`, marking, linking, claims on work items, Backlog cards, import),
  `azure_boards.*` keys beyond `azure_boards.project` (D18), and `ado_html.py`: A6–A7.
- Residual findings as work items (until then `residual_findings: issue` is a `validate` error under an
  `azure_boards` tracker, D19), repository badges beyond the parked one, playbook §19 "Azure DevOps": A8.
- `token: az_cli` (Entra tokens): A9.
- `doctor`'s merge-method check against Azure policies (A5) and its Boards checks (A7).
- `detect.py` reading `azure-pipelines.yml`, and `init` proposing `forge.host`/`tracker.kind`/`claim_ref: branch`: A7.
- Validate's errors for `vuln` and `ci.merge_method` on an `azure_repos` forge (proposal §2): A3, the first slice where
  such a repository can run; until then its runs are refused anyway (D17).

## Decisions

D1–D3 are the run's `questions.md` answers (each the recommended option). D4–D17 are this spec's, each the narrower or
safer reading of the proposal where it leaves A2's shape open. D18–D21 are the answers to the spec's four open
questions (each the recommended option).

| # | Decision |
|---|---|
| D1 | With Azure on, an `azure_repos` repository is usable (`validate` and `doctor` pass) but `run`, `queue` and Start refuse it with `Azure Repos runs are not supported yet; they arrive in a later release.` The GitHub-off absence check covers `validate`, `doctor`, `status`, a `queue` tick, a dashboard refresh and that refused start; the full-lane form moves to A3. |
| D2 | With both on, a GitHub repository with `tracker.kind: azure_boards` runs on the GitHub forge; each tracker write is skipped with one `tracker_unsupported` event per run; `--issue N` is refused with a fixed line; no Boards cards sync. |
| D3 | A2's Azure DevOps panel has Remove connection: it needs the CSRF token and a confirmation, deletes only the stored token for that organization (never an `env:` variable), and logs one non-secret `ado_token_removed` line next to `ado_token_replaced`. |
| D4 | A pack's `github.*` or `azure_devops.*` is ignored with one `validate` warning, as a pack's `workspace.calls` is; the switches are personal (proposal D22). |
| D5 | `forge.host` and `tracker.kind` are `_PROTECTED_KEYS`: the dashboard's pack form may not change where the runner pushes or whom it calls. They are edited in YAML. |
| D6 | `run_started` gains `forge` and `tracker`; `config_trust.py` refuses a resumed run a changed pair (proposal §1). |
| D7 | A run with no recorded pair (started before A2) counts as `github`/`github`, the only host there was. |
| D8 | `UnbuiltTracker` (D2) lives in pure `integrations.py`, imports nothing of Azure, and gives no closing line, so the PR body of such a run has no `Closes`/`Refs` line. |
| D9 | At most 32 connections, like the workspace lists' bound, so a hostile user file is cut off; a hand-written one never nears it. |
| D10 | The PAT-shape check runs on the user file and the pack's `config.yaml` whatever the switches say, and names the dotted key only. |
| D11 | Keychain writes put the token on stdin (`security -i`, `secret-tool store`), never argv; `store` accepts only ASCII letters and digits (20–256), so the `security -i` line can't be broken out of. |
| D12 | A stored token is keyed by the lower-cased organization (keychain account, `ado-<org>.token`); `forget` keeps it while a remaining connection of the same organization and source names it. |
| D13 | `host_disabled` is a `run_held` with `reason: host_disabled`, checked before the run-cap slot is taken, as the governor's hold is; the `{slot}` lease stays. |
| D14 | In A2 the owed writes are GitHub's (git claim release on a GitHub `origin`, the issue's in-progress label); the sweep runs from the dashboard refresh and the `queue` tick, as the worktree cleanup sweep does. |
| D15 | The `run_env` floor drops every connection's `env:NAME` even with Azure off: dropping a variable reads no secret, and a stale variable must not reach an agent. |
| D16 | The scope probes follow what the repository needs: Code and Build for an `azure_repos` forge, Work Items for an `azure_boards` tracker. A PAT is not failed for a scope the repository never uses. |
| D17 | Proposal §2's `validate` errors for GitHub-only keys on an `azure_repos` forge (`vuln` in `lanes`, `vuln.sync`, `vuln.dependency_review`) wait for A3, because before A3 such a repository's runs are refused (D1) and its pack can't be exercised. |
| D18 | A2 adds one pack key, `azure_boards.project` (default `""`), which names the Azure DevOps project a GitHub repository's `azure_boards` tracker lives in. It is a `_PROTECTED_KEYS` entry (it decides whom the runner calls). On a GitHub forge with an `azure_boards` tracker it must be set; it matches the connections whose project equals it (case-insensitive); a connection without a project never serves such a repository; no match is `NO_CONNECTION_LINE` (parked) and a `validate` error, and two matches are a `validate` error naming both indexes. On an `azure_repos` forge A2 does not read it. The other `azure_boards.*` keys stay A6's. |
| D19 | A repository whose tracker is `azure_boards` has `autonomy.residual_findings: issue` refused by `validate` (`NOT_YET_FINDINGS`) until A8, so the `finding_untracked` stop stays the only outcome of an unfiled finding and no finding is silently left untracked; the engine default is `issue`, so such a repository sets `human` or `carry`. `issues.sync_label` syncs no GitHub issue cards on it, with one `validate` note (`NOTE_NO_CARDS`). `UnbuiltTracker.create_issue` is never reached by a run that passed `validate`. |
| D20 | The `overlays.security.when_paths` edit (`agentflow/forge*.py`, `agentflow/tracker*.py`, `agentflow/ado_*.py`, `agentflow/integrations*.py`) and the matching line of CLAUDE.md's security-overlay invariant are made by a human, by hand, on `main` or on this branch before the PR merges. The run touches neither `.agentflow/` nor CLAUDE.md's invariant, and its PR body lists the exact line to add. |
| D21 | The panel's Test connection runs `connectionData`, then for a connection with a project three project-level probes (Code `GET git/repositories`, Build `GET build/builds?$top=1`, Work Items `POST wit/wiql` with the id-0 query), one `CheckRow` each; an organization-only connection gets one `warn` `ado scopes` row ("checked per repository by doctor"). A pasted PAT is stored when `connectionData` succeeds and no probed scope needed by a live workspace repository matched to this connection (D16) fails; the other scope rows are shown only. |

## Open Questions

None open.

**Resolved (2026-12-09, API review, each as recommended)**

- **Q1 — Which connection serves a GitHub repository whose tracker is `azure_boards`?** The one pack key
  `azure_boards.project`, matched to the connections that give an equal project, case-insensitively (D18; sections 2
  and 4, C1, C2 `match_project`, C3 `connection_for`).
- **Q2 — What do the GitHub tracker features do under an `azure_boards` tracker?** `autonomy.residual_findings: issue`
  is a `validate` error until A8, and `issues.sync_label` syncs no cards, with one `validate` note (D19; section 3, C2,
  C8).
- **Q3 — How does the `overlays.security.when_paths` edit land?** A human adds the four path globs to
  `.agentflow/config.yaml` and updates CLAUDE.md's overlay invariant by hand; nothing in the run touches `.agentflow/`
  (D20; section 12).
- **Q4 — What does Test connection probe, and what must a pasted PAT pass?** `connectionData`, then three project-level
  scope probes for a connection with a project (one `warn` row for an organization-only one); the PAT is stored when
  `connectionData` passes and no scope a live matched repository needs fails (D21; section 10, C7).

Note (API review, 2026-12-09): section 10 and C7 make D3's "the CSRF token" exact as the dashboard's token plus its
same-site check, which are the dashboard's only CSRF defence today; no separate CSRF token is added, and D3's row is
left as written. The panel's routes move from `/api/user/azure/*` to `/api/user-config/azure/*`, under the existing
`USER_ROUTES` prefix; no decision covered the old names.

## Next step

Approve this spec (`Status: approved`), then `writing-plans` (lane: feature). A human makes the overlay edit of D20 by
hand on `main` or on this branch. The spec touches security paths (`layers.py`, `init.py`, `run_env.py`, new token
code), so the plan adds `security-and-hardening` and the review uses the `security-auditor` agent.
