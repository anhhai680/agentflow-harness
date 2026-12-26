# Proposal: GitHub Enterprise as a third host — V1

Status: approved (2026-12-13)

Builds on `docs/specs/agentflow-azure-devops-proposal.md` (the forge and tracker seams, the switch per host,
connections, tokens, parking: sections 0–2, 6, 8 and decisions D22–D27) and `docs/specs/agentflow-issue-177.md`
(`github.token` and the scoped git header for `github.com`). This proposal reuses both designs. It names only what is
new for GitHub Enterprise.

## Objective

### The problem

agentflow knows two hosts: `github.com` and Azure DevOps. A team on **GitHub Enterprise** (GHE), meaning a GitHub
Enterprise Server or a GHE.com data-residency subdomain such as `github.contoso.com` or `contoso.ghe.com`, gets
only accidental support today:

- `forge.Remote.parse` recognises only `github.com` and the Azure hosts. `integrations.resolve_hosts` treats any
  other `origin` as `github`, so a GHE repository runs through `gh` only if the developer's own `gh` happens to be
  signed in to that host. Nothing checks this, and `doctor` checks only `github.com`.
- The runner's git calls over HTTPS get a token only for `https://github.com/` (`git_auth._github_https`). A private
  GHE repository over HTTPS fails with `could not read Username`.
- PR links don't render: `forge_github.PR_URL` is fixed to `https://github.com/…`.
- There is no switch. A developer can't turn GHE on or off, can't see it on the dashboard, and can't tell agentflow
  which token to use.

### What we build

1. **A third integration switch, `github_enterprise.enabled`** (user file, default `false`). It sits beside
   `github.enabled` and `azure_devops.enabled` and is set in the user config or on the dashboard's **Your settings →
   Integrations** panel. It behaves exactly like the Azure DevOps switch: off means absent (D24), a repository that
   needs it while it is off is parked (one fix line), and turning it off with runs in flight holds them as
   `host_disabled` (D26).
2. **Required connection settings while it is on.** `github_enterprise.connections` holds one entry per
   organization, and each entry needs three values:
   - `hostname`: the GHE host, for example `github.contoso.com`;
   - `organization`: the organization (or user account) that owns the repositories;
   - `token`: the **source** of a personal access token (`keychain | file | env:NAME`), never the token itself.

   With the switch on, `validate` refuses an empty list or an entry that lacks any of the three values. The dashboard
   won't save that switch on until one connection is complete and its token has passed **Test connection**.
3. **GHE as a forge and a tracker.** A repository whose `origin` host matches a connection's `hostname` resolves to
   forge `github_enterprise` and tracker `github_enterprise`. It gets the whole GitHub path: draft PR, body, CI checks
   and logs, fix loop, mark ready, `ci.auto_merge`, `sync-prs`, issue intake (`--issue N`), issue status, issue cards
   and residual findings as issues. All of it runs through the existing `gh` code in `forge_github.py` and
   `tracker_github.py`, with a per-call environment that points `gh` at the GHE host and its token.
4. **Git over HTTPS for GHE.** The runner's own `origin` calls carry the connection's token as a `GIT_CONFIG_*`
   header scoped to `https://<hostname>/`, set on that one subprocess, the same way `github.com` works in issue-177.
5. **Doctor, PR links and badges.** `doctor` gets `ghe …` rows per GHE repository. PR links render for
   `https://<hostname>/<owner>/<repo>/pull/N`. Repository badges say `GitHub Enterprise`.

### Who it is for, and what success looks like

A developer whose code is on `https://github.contoso.com/fabrikam/*`:

- turns on GitHub Enterprise in Your settings → Integrations, enters `github.contoso.com`, `fabrikam` and a token,
  presses Test connection, and saves;
- runs `agentflow doctor` in a clone and sees every `ghe` row green;
- starts an issue from the Backlog and gets a ready PR on `github.contoso.com` with CI green and the issue linked;
- keeps their `github.com` and Azure DevOps repositories in the same workspace and sees no change in them.

With the default switches (GitHub on, Azure DevOps off, GHE off), nothing changes for anyone: the explain golden
files stay byte-identical, and a GHE origin with no matching connection resolves to `github` exactly as it does today.

## Assumptions

Correct any of these now; the design below depends on them.

1. **"GitHub Enterprise" means a host other than `github.com`**: GitHub Enterprise Server (self-hosted) or GHE.com
   (`<subdomain>.ghe.com`). Both are in V1 (D9). GitHub Enterprise Cloud on `github.com` is already the GitHub
   integration and isn't touched.
2. **`gh` is the client** (D5), as it is for `github.com`, so the engine adds no HTTP client and no dependency. The
   engine's `gh` calls already live only in `forge_github.py` (plus `doctor.py` and the token lookup), so pointing
   them at another host is a per-call environment change. From `gh help environment` (checked 2026-12-13):
   - `gh` reads `GH_ENTERPRISE_TOKEN` (then `GITHUB_ENTERPRISE_TOKEN`) for a GitHub Enterprise Server host.
   - It reads `GH_TOKEN` (then `GITHUB_TOKEN`) for `github.com` and any `*.ghe.com` subdomain. It treats every
     other host as Enterprise Server.
   - `GH_HOST` applies only when no host is given and none can be inferred from the local git repository.
3. **Supported GHE Server versions are those GitHub still supports** (currently 3.14 and later). They serve draft
   PRs, the check-runs and statuses APIs, and the GraphQL fields `issue_status.py` uses. Doctor reads the server
   version (`GET /api/v3/meta`, `installed_version`) and only warns below the floor (D3). GHE.com has no version
   to check.
4. **One token per (hostname, organization).** Fine-grained PATs are scoped to one resource owner, so a connection
   per organization is the natural unit. A classic PAT works too. The token needs to read and write the repository's
   contents, pull requests, issues and checks; doctor names a missing scope.
5. **The host's TLS certificate is trusted** by the system store, or by the `git`/`gh` configuration the developer
   already has. agentflow adds no option that turns verification off.
6. **The vuln lane works on GHE** (delta for issue #276, 2026-12-23; V1 had it `github.com`-only). Its availability
   varies per installation: Dependabot alerts need GitHub Connect on GHE Server, and dependency review on a private
   repository needs GitHub Advanced Security, so `doctor` reads both on the host (§7).

## Design

### 1. The switch (mirrors Azure D22–D27)

```yaml
# ~/.config/agentflow/config.yaml (user file only; a pack that sets any of this is a validate error)
github_enterprise:
  enabled: false                       # default off: opt in
  connections:
    - hostname: github.contoso.com     # a DNS name: lower-case labels, no scheme, port, path or userinfo
      organization: fabrikam           # the owner segment of the repositories' URLs (case-insensitive match)
      token: keychain                  # keychain | file | env:NAME  (where the PAT is; never the PAT)
      git_auth: token                  # token (default) | credential_manager: how the runner's own git authenticates
```

- `integrations.HOSTS` becomes `("github", "azure_devops", "github_enterprise")`, and `Switches` gains
  `github_enterprise: bool = False`. `FORGES` and `TRACKERS` gain `"github_enterprise"`.
- **At least one switch must stay on (D23)** now covers three switches. `BOTH_OFF`'s text becomes "At least one
  integration must stay on." (unchanged), and it applies when all three are off.
- **Needs and parking.** `integrations.needs` adds `github_enterprise` when the forge or tracker is
  `github_enterprise`. A repository that needs it while it is off is parked with
  `PARKED_LINE["github_enterprise"]` = "This repository uses GitHub Enterprise (off). Turn it on in Your settings →
  Integrations." If it is on but no connection matches, the repository is parked with
  `NO_GHE_CONNECTION_LINE` = "GitHub Enterprise is on, but no connection matches this repository's host and
  organization. Add one in Your settings → Integrations."
- **What "off" guarantees (D24, extended).** With GHE off:
  - no `gh` call carries `GH_HOST` for an enterprise host;
  - no GHE token source is read (no keychain lookup, file or `env:` variable);
  - no `git` traffic reaches a connection's `hostname`;
  - the dashboard hides the GHE badges, and the panel shows only the toggle and, at the first switch-on, the
    connection form (D16). Unlike Azure's (D24), `/api/user-config/ghe/*` answer whether the switch is on or off,
    because Save needs a passing Test connection first. With GHE off, Test connection accepts only a pasted `pat`
    and never reads a stored token source, so the guarantee above still holds. The Azure decision is unchanged;
  - `validate` checks `github_enterprise.connections` only for well-formedness.

  `github.enabled: false` keeps its meaning for `github.com` only. With GitHub off and GHE on, `gh` runs, but only
  with `GH_HOST` set to a connection's `hostname` (the fake `gh` records each call's `GH_HOST`, and a test asserts it
  is never empty).
- **Turning it on (D25).** The first switch-on opens the connection form. The switch takes effect at the next
  command and at the dashboard's next refresh. `init` in a repository whose host is a configured GHE hostname with the
  switch off prints the parked line and writes nothing.
- **Turning it off in flight (D26)** reuses `host_disabled` (with `host: github_enterprise`) and
  `host_write_pending` (label removal, claim release on the GHE `origin`). Nothing stored is deleted.
- **Removing or changing a connection in flight (D11)** is treated as if the host were off. A run whose repository no
  longer matches a connection holds as `host_disabled` (`host: github_enterprise`, `reason: no_connection`) at its
  next step, and the writes it owes wait as `host_write_pending`. It resumes by itself once a matching connection
  exists again. A settings edit never fails a run half-way.

### 2. Which repositories are GHE

`forge.py` stays pure. Today `Remote.parse(url)` knows hosts only by built-in constants. V1 adds one keyword:

```python
Remote.parse(url, enterprise_hosts: frozenset[str] = frozenset())  # lower-cased DNS names from the connections
```

- With a host in `enterprise_hosts`, `https://<host>/<owner>/<repo>[.git]`, `ssh://git@<host>[:port]/<owner>/<repo>`
  and `git@<host>:<owner>/<repo>` parse to `Remote(host="github_enterprise", hostname=<host>, owner, name)`. Every
  hostile-form rule that applies to `github.com` applies unchanged.
- A host that isn't in the set parses as today (`None`, so it resolves to `github`). An existing user's behaviour
  doesn't move until they add a connection.
- `resolve_hosts`: with `forge.host: auto`, an `origin_host` of `github_enterprise` gives forge
  `github_enterprise`. `tracker.kind: auto` follows the forge. A pack may also name `forge.host: github_enterprise`
  outright. The connection must still match the origin's hostname and owner, or the repository is parked.
- **Matching a connection:** `hostname` equal (case-insensitive) and `organization` equal to the origin's owner
  (case-insensitive). Two connections with the same pair are a `validate` error.
  - `organization` restricts which repositories are served (D4). A repository on a configured host whose owner
    matches no connection is parked with `NO_GHE_CONNECTION_LINE`, so a token is never used outside the owner it
    was made for.
  - The owner may be an organization or a personal account (D10). The field means "the owner in the repository's
    URL".
- **Which pairs naming `github_enterprise` are accepted (D14).** A connection is matched from `origin`'s hostname
  and owner, and there is no `ghe_issues.*` block, so a pair is valid only if every GHE half has a hostname to match:
  - a `github_enterprise` tracker only with a `github_enterprise` forge;
  - a `github_enterprise` forge with a `github_enterprise` or `azure_boards` tracker;
  - any other pair that names `github_enterprise` (a GHE tracker under `github` or `azure_repos`, a `github` tracker
    under a GHE forge) is a `validate` error. No `github.com` call is ever made for a GHE repository, and no new
    config key is needed.

  Mixed pairs are therefore only GHE code with Azure Boards, as Azure D4 allows them, and aren't tested in V1.
- **Until E2 ships (D15).** E1 resolves a configured GHE `origin` to `github_enterprise`, but the GHE forge is E2's.
  So `forge.for_repo` and `tracker.for_repo` gain the `github_enterprise` branch in E1: switch off raises `HostOff`;
  switch on raises a `HostError` with one fixed line (`GHE_NOT_SHIPPED_LINE`, Contracts C2), before any import of
  `forge_github`, so no `gh` call with an ambient token is possible. `run` and `queue` refuse to start a run whose
  pair names `github_enterprise`, with that line. E2 removes both refusals.
- `run_started` records `forge: github_enterprise`, `tracker: github_enterprise` and `ghe_host: <hostname>`.
  `config_trust.py` treats a change of host as a config change a resumed run can't pick up, as today.

### 3. The forge and tracker: GitHub's code, another host

`forge_github.GitHubForge` stops being a single module-level instance with an implicit host. It gains one field:

```python
@dataclass(frozen=True)
class GhHost:
    hostname: str | None          # None: github.com, today's behaviour, gh called with the parent environment unchanged
    token_env: Callable[[], dict[str, str]] | None  # GHE only: returns {"GH_HOST": ..., <token variable>: ...}

FORGE = GitHubForge(GhHost(None, None))   # github.com: byte-identical argv and env to today


# ghe_auth.token_variable (Contracts C6: it lives in ghe_auth, beside gh_env, because E1's doctor needs it first)
def token_variable(hostname: str) -> str:
    """The variable `gh` reads the token from for `hostname` (D9): GH_TOKEN for a `*.ghe.com` subdomain,
    GH_ENTERPRISE_TOKEN for any other (Enterprise Server) host. Pure; `hostname` is already validated."""
    return "GH_TOKEN" if hostname.endswith(".ghe.com") else "GH_ENTERPRISE_TOKEN"
```

- `gh_json` and `_gh` take the host and build the subprocess `env` from it. For GHE that env starts from the parent
  environment. It removes `GH_TOKEN`, `GITHUB_TOKEN`, `GH_ENTERPRISE_TOKEN` and `GITHUB_ENTERPRISE_TOKEN`. Then it
  adds `GH_HOST` and `token_variable(hostname)`, both from the connection. So the connection's token is the only
  one present, whichever variable `gh` reads for that host. The env is built per call and never written to
  `os.environ`. `github.com` calls keep passing `env=None`, so they don't change.
- `forge.for_repo` returns `forge_github.forge_for_enterprise(connection)` for a `github_enterprise` forge, after the
  switch check and before any import, as the Azure branch does. `tracker.for_repo` mirrors it.
- **URLs.** `pr_url_pattern()` and `pr_ref()` use the connection's hostname:
  `^https://<re.escape(hostname)>/[\w.-]+/[\w.-]+/pull/\d{1,9}$`. `views.PR_URL` and `graph_runs._PR_URL` already
  ask the forge for its pattern. The job-log link pattern gets the same host.
- **The vuln lane** (delta, issue #276). `validate` accepts `vuln` in `lanes`, `vuln.sync` and
  `vuln.dependency_review`; only Azure Repos refuses them. Every `gh` call the lane makes (alerts, Dependabot pull
  requests, advisories, dependency review) takes its host and token from `forge.for_repo(...).host`
  (`forge_github.host_kw`), so a missing, switched-off or tokenless connection stops the call with its own message and
  never falls back to `github.com`. `integrations.hub_on(hosts, switches)` is the switch over those calls, so with
  GitHub off and GHE on, alerts still sync, their cards show and `validate` checks `vuln.*`. `init` writes
  `vuln.source: dependabot` with the probe, and turns `vuln.sync` on when there is an audit gate and the alerts can be
  read on the host.
- `issues.*` keys keep their meaning on GHE: same labels, same lanes, same sync. No `ghe_issues.*` block is needed,
  because a GHE issue is a GitHub issue.
- Claims stay git refs on `origin` (`claims.py`), which works on GHE as on `github.com`. `backlog.claim_ref` keeps its
  default.

### 4. Tokens (`ghe_auth.py`, new; a copy of `github_auth.py` keyed by connection)

| Source | Where |
|---|---|
| `keychain` (default) | macOS `security find-generic-password -s agentflow-ghe -a <hostname>/<organization>`; Linux `secret-tool lookup service agentflow-ghe host <hostname> org <organization>`. Read from stdout, never argv. |
| `file` | `<user state root>/secrets/ghe-<hostname>-<organization>.token`, read through `safeio`, regular file, owned by the user, mode `0600`. |
| `env:NAME` | `NAME` in the runner's environment, `[A-Z_][A-Z0-9_]{0,63}`. |

- There is no `gh` source and no fallback to `gh auth token --hostname <h>` (D2). The token is always one the
  developer chose and stored for agentflow.
- Same caching rule as issue-177 D2: only a found token is cached (per process, keyed by connection and the user
  file's mtime), and a rejected token is dropped.
- `GhEnterpriseAuthError(kind, fix)` names the source, never the value.
- **`run_env` floor (D8).** `GH_ENTERPRISE_TOKEN` and `GITHUB_ENTERPRISE_TOKEN` join `TOKEN_FLOOR`. They are always
  dropped, even with GHE off, because dropping a variable reads no secret. Every `env:NAME` a GHE connection names
  joins `floor_names`, so agents and gates never see a GHE token. `GH_TOKEN` stays out of the floor (issue-177 D3).
  A GHE.com token reaches `gh` as `GH_TOKEN` only in the runner's own per-call env, never in `os.environ`.

### 5. Git authentication (`git_auth.py`, a third branch)

`git_auth.env_for(repo)` gains a GHE branch. It applies only when GHE is on, `origin` is an `https` URL whose host
equals a connection's hostname, and the owner matches that connection. Then it sets
`GIT_CONFIG_COUNT/KEY_0/VALUE_0` with
`http.https://<hostname>/.extraheader = Authorization: Basic base64("x-access-token:" + token)`, on that one
subprocess only. `redact` and `explain` learn the GHE key, and a rejected token names the connection.
`git_auth: credential_manager` adds nothing, as on Azure. SSH remotes get nothing (they already work).
`run_started.ghe_git_auth` records the source name only.

### 6. Settings and the dashboard

**Changed by connect-hosts H2** (`agentflow-connect-hosts.md`): a connection is now added with one form and one button (`POST /api/user-config/connect`), and each saved one is a single line with Check again, Replace token and Remove. That spec replaces the connections list, its per-row fields and its Test connection button described below.

- **User keys.** `github_enterprise.enabled` and `github_enterprise.connections` join `layers.USER_KEYS` and
  `config_edit.USER_FIELD_KEYS`. In a pack, `github_enterprise.connections` is a `validate` error (not a
  `personal_in_pack` warning), because it is a route to a token, as with issue-177 D7.
- **Between E1 and E4 (D17).** Both keys are in `USER_FIELD_KEYS`, but the Settings catalog marks them hidden and
  the page draws neither (E4 owns the GHE panel). A page save that sets `github_enterprise.enabled` to true is
  refused ("Add a connection and pass Test connection first") until E4 replaces that refusal with C11's condition.
  Connections saved from the page are checked with `parse_ghe_connections`, and GHE counts for the all-off rule.
  In E1 a user turns GHE on only by editing the user file, which `validate` checks.
- **Where "required" is enforced (D7):** in `validate`, offline, for the shape of each connection; in `doctor` and
  parking for the token itself; and in the dashboard's save, which needs a passing Test connection.
- **`validate` rules while the switch is on:**
  - `connections` is empty: error, "GitHub Enterprise is on, so it needs at least one connection (hostname,
    organization, token)."
  - An entry missing `hostname`, `organization` or `token`: error naming the entry's index and the missing key.
  - `hostname` is not a DNS name (`^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$`),
    is `github.com` or `*.github.com` ("use the GitHub integration"), or carries a scheme, port, path or userinfo:
    error.
  - `organization` doesn't match GitHub's login grammar (`^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$`): error.
  - `token` doesn't match `keychain|file|env:NAME`, or a value under any GHE key looks like a token (`ghp_`,
    `github_pat_`, `gho_`, `ghs_`, or 40 hex characters): error naming the key, never the value.

  `validate` stays offline: it never reads a token. A token that can't be found is a `doctor` failure and a parked
  repository, never a `validate` error.
- **Your settings → Integrations** gains a third toggle, **GitHub Enterprise**. While it is on, it shows a
  connections list in the Azure panel's style (`user_settings.js`), with these fields per row:
  - Hostname and "Organization (or user)" (text). Both are read-only once saved (D12). To change either, remove the
    connection, which deletes its stored token after a confirm, and add a new one, which needs a token and Test
    connection again. A token is never moved to a new hostname or organization;
  - Token source (select);
  - Git sign-in (select);
  - a **write-only** token field that is never pre-filled and never sent back;
  - **Test connection** and **Remove** buttons.

  Routes: `POST /api/user-config/ghe/test|token|remove`, CSRF-checked like `/api/user-config/azure/*`, and answering
  whether the switch is on or off (D16; with it off, Test connection takes only a pasted `pat`). Test
  connection runs server-side `gh api --hostname <h> /user` and `gh api --hostname <h> orgs/<org>` with the token
  env, and reads `X-OAuth-Scopes` for a classic token.
- **Turning it on from the dashboard is all-or-nothing.** The section's Save with the switch on is refused ("Connect
  a host first: press Connect in Your settings → Integrations", as connect-hosts H2 words it) unless at least one connection is complete and its token has passed
  Test connection, or a stored token for it already passed. An `env:NAME` connection can log neither while the
  switch is off, so for it the save looks at the variable once, as part of the act of turning on (the one exception
  to D16's "no token source is read while off"): NAME must be set to a token-shaped value. Only that it is set and
  shaped is checked; the value is never logged, returned or kept. A new token must pass Test connection before it
  replaces the stored one (Azure D9).
- **The last connection can't be removed while the switch is on (D13).** Remove answers "Turn GitHub Enterprise off
  first, or add another connection." and changes nothing. Turning the integration off is always its own visible
  action, never a side effect. Each store, replace or remove appends one non-secret `ghe_token_replaced` or
  `ghe_token_removed` line (hostname, organization, time, scopes seen) to `integrations.log`.
- `/api/info.integrations` gains `github_enterprise: bool`. Badges and run cards show the label
  `GitHub Enterprise` alone (E4 adds no hostname field to `/api/repos` rows or `/api/info`, and C11 is unchanged).
  The hostname waits for a later spec delta that adds the field, or, for run cards, for E2's
  `run_started.ghe_host` (C10).
- The pack's `forge.host` value list gains `github_enterprise`, and its Settings field's choices add it.

### 7. Doctor

For each repository whose forge or tracker is `github_enterprise` (`doctor --all` shows them per repository):

| Row | Check | Fails when |
|---|---|---|
| `ghe connection` | a connection matches `origin`'s hostname and owner | no match (the fix names Your settings) |
| `ghe token` | the source yields a token | keychain entry, file or variable missing |
| `ghe token valid` | `gh api --hostname <h> /user` | expired, revoked, wrong host, TLS untrusted (the fix names the certificate) |
| `ghe organization` | `gh api --hostname <h> orgs/<org>` (falls back to `users/<org>`) | the token can't see the owner |
| `ghe scopes` | classic token: `X-OAuth-Scopes` includes `repo` (and `workflow` when `.github/workflows` exists at the base); fine-grained: read-only probes of the repository, its pulls and its issues | names the missing scope; **no write is probed** |
| `ghe version` | `GET /api/v3/meta` `installed_version` (Enterprise Server only; skipped for `*.ghe.com`) | below 3.14: **warn only**, runs still start (D3) |
| `ghe git auth` | `git ls-remote origin HEAD` with the chosen `git_auth` | push will fail |
| `dependabot alerts` | as for `github.com`, on the connection's host (only when the vuln lane reads Dependabot and has a probe) | **warn**: the alerts can't be read |
| `dependency review` | as for `github.com`, on the connection's host (only with `vuln.dependency_review`) | **warn**: the comparison can't be read |

The `gh` rows for `github.com` run only for repositories whose forge or tracker is `github`.

## Contracts

API review, 2026-12-13. Each block names the slice that ships it. The shapes reuse the Azure DevOps ones
(`integrations.Connection`, `parse_connections`, `ado_auth`, `integrations_view`'s three routes) and issue-177's C1–C6;
a name that already exists keeps its meaning. The three questions this review could not settle are resolved as D14–D16
(see Resolved); the blocks they touch cite them.

### Contracts this module provides

```python
# C1 (E1) — integrations.py, still pure (no file, clock, process or network; imports only forge.HostError).
HOSTS = ("github", "azure_devops", "github_enterprise")       # verdict() and host_lane check them in this order
FORGES = ("github", "azure_repos", "github_enterprise")
TRACKERS = ("github", "azure_boards", "github_enterprise")

@dataclass(frozen=True)
class Switches:
    github: bool
    azure_devops: bool
    github_enterprise: bool = False      # a default, so every existing Switches(a, b) stays valid
# DEFAULT_SWITCHES is unchanged: Switches(github=True, azure_devops=False), so github_enterprise is False.

@dataclass(frozen=True)
class GheConnection:                     # one valid entry of github_enterprise.connections
    index: int                           # its position in the list (messages name it)
    hostname: str                        # lower-cased DNS name, already checked against section 6's grammar
    organization: str                    # lower-cased; the identity of the stored token (C6) uses this form
    token: str                           # "keychain" | "file" | "env:NAME"
    git_auth: str                        # "token" | "credential_manager"

PARKED_LINE["github_enterprise"] = ("This repository uses GitHub Enterprise (off). Turn it on in Your settings → "
                                    "Integrations.")
NO_GHE_CONNECTION_LINE = ("GitHub Enterprise is on, but no connection matches this repository's host and "
                          "organization. Add one in Your settings → Integrations.")
# BOTH_OFF keeps its text; validate and the dashboard save refuse it when all three switches are off.
def hub_on(hosts: Hosts, switches: Switches) -> bool: ...   # GHE's switch on a GHE forge, else GitHub's (issue #276)

def resolve_hosts(forge_key: str, tracker_key: str, origin_host: str | None) -> Hosts: ...
    # forge "auto": "azure_repos" -> azure_repos, "github_enterprise" -> github_enterprise, anything else -> github.
    # tracker "auto": azure_repos -> azure_boards, github_enterprise -> github_enterprise, else github.
    # Which explicit pairs naming github_enterprise are accepted (D14): a GHE tracker only with a GHE forge; a GHE
    # forge only with a GHE or azure_boards tracker. Any other pair naming it raises ValueError (validate's error).
def needs(hosts: Hosts) -> frozenset[str]: ...
    # + "github_enterprise" when forge or tracker is "github_enterprise". "github" is needed only for the literal
    # "github" forge or tracker, so a GHE pair never needs the GitHub switch.
def verdict(hosts: Hosts, switches: Switches, connection: Connection | None,
            ghe_connection: GheConnection | None = None) -> Usable | Parked: ...
    # 1. the first needed host, in HOSTS order, whose switch is off: Parked(host, PARKED_LINE[host]);
    # 2. Azure DevOps needed and connection None: Parked("azure_devops", NO_CONNECTION_LINE);
    # 3. GHE needed and ghe_connection None: Parked("github_enterprise", NO_GHE_CONNECTION_LINE);
    # else Usable(). Existing three-argument calls are unchanged.
def parse_ghe_connections(raw: object) -> tuple[list[GheConnection], list[tuple[str, str]]]: ...
    # Mirrors parse_connections: never raises; at most MAX_CONNECTIONS (32) entries are read; a bad entry is left
    # out but keeps its index; (dotted path, message) pairs at "github_enterprise.connections[<i>].<key>"; no
    # message holds a value. Keys: hostname, organization, token (all three required; no default) and git_auth
    # (default "token"); any other key is an error. Section 6 gives the rules. A (hostname, organization) pair
    # equal, case-insensitively, to an earlier entry's: "repeats the hostname and organization of an earlier
    # connection", and the entry is left out, so at most one connection can match a repository.
def match_ghe(conns: Sequence[GheConnection], hostname: str, owner: str) -> GheConnection | None: ...
    # Exact equality on hostname.lower() and owner.lower(); never a suffix or prefix match. No Tie: the parser
    # already dropped repeats.

# C2 (E1) — forge.py
GITHUB_ENTERPRISE = "github_enterprise"

@dataclass(frozen=True)
class Remote:
    ...                                  # every existing field unchanged
    hostname: str = ""                   # lower-cased; set only when host == GITHUB_ENTERPRISE, "" for every other host

    @staticmethod
    def parse(url: object, enterprise_hosts: frozenset[str] = frozenset()) -> "Remote | None": ...
        # The built-in hosts are tried first and keep their answers, so a name in enterprise_hosts that is a
        # built-in host never parses as GHE. A host equal to a member of enterprise_hosts (both lower-cased) gives
        # Remote(host=GITHUB_ENTERPRISE, hostname=<host>, owner=<owner>, name=<repo>) for exactly the three forms
        # of section 2, under the github.com rules: https (no port), ssh with user "git" (port 1..65535 allowed),
        # and scp "git@<host>:<owner>/<repo>". Two path segments, a trailing ".git" dropped. Anything else: None.
def host_of(url: object, enterprise_hosts: frozenset[str] = frozenset()) -> str | None: ...
def for_repo(repo: Path | str, cfg: Config | None = None) -> Forge: ...
    # + a "github_enterprise" forge: switch off -> integrations.HostOff("github_enterprise"), before any import
    # of forge_github. Switch on: E2 returns forge_github.forge_for_enterprise(connection). In E1 (D15) it raises
    # HostError(GHE_NOT_SHIPPED_LINE) instead, before any import of forge_github, and `run` and `queue` refuse a
    # pair naming github_enterprise with the same line; E2 removes both. tracker.for_repo mirrors both.
GHE_NOT_SHIPPED_LINE = ("GitHub Enterprise runs are not available in this version yet; "
                        "turn GitHub Enterprise off or wait for the forge slice.")   # in forge.py; E1 only, E2 deletes it

# C3 (E1) — integrations_run.py (the actor)
def switches() -> Switches: ...           # the three switches; a LayerError propagates (fails closed, as today)
def enterprise_hosts() -> frozenset[str]: ...
    # The hostnames of the user file's valid GHE connections (parse_ghe_connections), whatever the GHE switch,
    # so a GHE origin is recognised (and parked) while GHE is off. Reads no token. A LayerError propagates.
def resolve(repo: Path, forge_key: str, tracker_key: str) -> Hosts: ...
    # origin parsed with enterprise_hosts(). Raises resolve_hosts' ValueError and enterprise_hosts' LayerError.
def ghe_connection_for(repo: Path, cfg: Config) -> GheConnection | None: ...
    # None unless "github_enterprise" is in needs(cfg.hosts). A github_enterprise forge: origin parsed with
    # enterprise_hosts(); None unless it is a GITHUB_ENTERPRISE remote; else match_ghe(conns, remote.hostname,
    # remote.owner). A GHE tracker under another forge is a validate error (D14), so it never reaches here.
    # Reads no token, runs no gh.
def parked(cfg: Config, repo: Path) -> Parked | None: ...
    # verdict(cfg.hosts, switches(), connection_for(repo, cfg), ghe_connection_for(repo, cfg)).

# C4 (E1) — host_lane.HostLane.hold_for_hosts also holds a run whose recorded pair needs github_enterprise while
#      the switch is on and ghe_connection_for(run.repo, cfg) is None (D11). Events:
#        run_held {key, reason: "host_disabled", host: "github_enterprise", cause: "no_connection", until}
#      `reason` keeps its one value ("host_disabled"); `cause` is new, optional, and present only for this case,
#      so the run_held of a switch that is off stays byte-identical. The reducer copies `cause` into
#      state["hold"] when present. The notification uses NO_GHE_CONNECTION_LINE. run_hold_ended is unchanged.
#      The hold ends by itself once a connection matches; it fails open as today.

# C5 (E1) — layers.py
USER_KEYS += ("github_enterprise.enabled", "github_enterprise.connections")
class UserSettings(NamedTuple):
    ...                                    # existing fields unchanged
    github_enterprise: dict = {}           # the merged `github_enterprise` block; {} when it is not a mapping
def switch_values(merged: dict) -> tuple[bool, bool, bool]: ...
    # (github, azure_devops, github_enterprise); an absent block or key is the default (True, False, False).
    # LayerError at "github_enterprise" (not a mapping) or "github_enterprise.enabled" (not a bool). Every caller
    # moves to the 3-tuple in E1.
# config_edit: both keys join USER_FIELD_KEYS (section 6); a pack that sets either one is a validate error at
# the key's path (not a personal_in_pack warning). In E1 the catalog marks both hidden (the page draws no GHE
# panel) and a page save of enabled=true is refused until E4's C11 condition replaces it (D17).

# C6 (E1) — ghe_auth.py (actor; new). Imported only after a GHE switch check, by doctor.py (E1), git_auth.py and
#      forge_github.py (E2) and integrations_view.py (E4); never by run_env, state, pipeline, integrations or
#      integrations_run, so with GHE off it is never imported. Writes no os.environ; writes a file only in store().
KEYCHAIN_SERVICE = "agentflow-ghe"
TOOL_TIMEOUT_S = 10
FILE_MAX_BYTES = 4096
TOKEN = re.compile(r"[A-Za-z0-9_-]{1,255}")            # github_auth.TOKEN's rule; fullmatch after one trailing "\n"
SOURCE = re.compile(r"keychain|file|env:[A-Z_][A-Z0-9_]{0,63}")    # fullmatch; validate uses it too
SOURCE_NAMES = ("keychain", "file", "env")
GH_TOKEN_VARIABLES = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")

class GhEnterpriseAuthError(forge.HostError):           # the shape of ado_auth.AdoAuthError
    def __init__(self, kind: str, fix: str, message: str) -> None: ...
    kind: str   # missing | empty | malformed | refused_file | no_tool | tool_failed
    fix: str    # one line; names the source and the connection, never a value
    # str(err) == "GitHub Enterprise token for <hostname>/<organization> (<source_label>): <reason>."

def account(conn: GheConnection) -> str: ...            # pure: f"{conn.hostname}/{conn.organization}"
def token_file(conn: GheConnection) -> Path: ...        # <user state root>/secrets/ghe-<hostname>-<organization>.token
def source_name(source: str) -> str: ...                # pure: a SOURCE_NAMES member ("env" for env:NAME)
def source_label(source: str) -> str: ...               # pure: "the keychain (agentflow-ghe)" | "the token file
    # ghe-<hostname>-<organization>.token" | "the environment variable NAME"
def token(conn: GheConnection) -> str: ...
    # The token from exactly conn.token (section 4's table), else GhEnterpriseAuthError. Never falls back, never
    # runs gh. Cached per process under (hostname, organization, conn.token, user file mtime_ns); only a found
    # token is cached.
def drop_cached(conn: GheConnection) -> None: ...      # a rejected token leaves the cache; never raises
def token_variable(hostname: str) -> str: ...           # pure (D9): "GH_TOKEN" for *.ghe.com, else "GH_ENTERPRISE_TOKEN"
def gh_env(conn: GheConnection, token: str, parent: Mapping[str, str]) -> dict[str, str]: ...
    # Pure: a copy of `parent` without GH_TOKEN_VARIABLES and GH_HOST, plus GH_HOST=conn.hostname and
    # token_variable(conn.hostname)=token. The one builder of a GHE call's env: doctor (E1) and
    # forge_github.GhHost.token_env (E2) both use it, so section 3's token_variable lives here, not in forge_github.
# E4 adds, mirroring ado_auth:
def store(conn: GheConnection, pat: str) -> None: ...  # keychain or file only; an env: source raises
    # GhEnterpriseAuthError (it stores nothing); the pat is passed on stdin or written 0600, never argv
def forget(conn: GheConnection, remaining: Sequence[GheConnection]) -> bool: ...
    # deletes the stored token (keychain item or file) unless a connection in `remaining` has the same identity

# C7 (E1) — run_env.py
TOKEN_FLOOR = frozenset({"AZURE_DEVOPS_EXT_PAT", "SYSTEM_ACCESSTOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"})
# _load_connection_env_names also returns NAME for every raw github_enterprise.connections[*].token that
# fullmatches "env:[A-Z_][A-Z0-9_]{0,63}", whatever the GHE switch, without importing ghe_auth (as the Azure and
# github.token names do); floor_names drops them. GH_TOKEN stays out of the floor (issue-177 D3).

# C8 (E1) — validate (config_validate_hosts.py). Paths and texts:
#   github_enterprise.connections        "GitHub Enterprise is on, so it needs at least one connection (hostname,
#                                         organization, token)."                       (switch on, list empty or absent)
#   github_enterprise.connections[<i>]   parse_ghe_connections' messages (switch on: errors; switch off: the same
#                                         messages, well-formedness only, and no token source is checked)
#   github_enterprise.connections[<i>].hostname   "must be a DNS name with no scheme, port, path or userinfo" |
#                                         "names GitHub itself; use the GitHub integration"   (github.com, *.github.com)
#   github_enterprise.connections[<i>].organization   "must be a GitHub owner name (letters, digits and -, 1 to 39)"
#   github_enterprise.connections[<i>].token   "must be keychain, file, or env:NAME with NAME in capitals, digits and _"
#   <dotted key>                         "looks like a token; store it in the keychain, a file or a variable" (any
#                                         value under github_enterprise with a token's shape; never the value)
#   lanes / vuln.sync / vuln.dependency_review   no GHE error (issue #276); the vuln.* checks run under hub_on
#   forge.host and tracker.kind accept "github_enterprise" (D14). A pair naming it that isn't one of: GHE forge
#                                         with GHE tracker, GHE forge with azure_boards: error at "tracker.kind":
#                                         "GitHub Enterprise issues need a GitHub Enterprise forge" | "a GitHub
#                                         Enterprise forge takes a GitHub Enterprise or Azure Boards tracker".

# C9 (E1) — doctor.py. Rows are doctor.Check(name, status, detail, fix), status "ok" | "warn" | "fail", added by
#      run_checks for a repository whose pair needs github_enterprise, in section 7's order:
#        GHE off: one row, "ghe connection" fail, detail PARKED_LINE["github_enterprise"]; ghe_auth isn't imported.
#        "ghe connection" fail ends the list; "ghe token" fail ends it; "ghe token valid" fail ends it (and calls
#        ghe_auth.drop_cached). "ghe version" is absent for *.ghe.com. Each fail has one fix line.
#      E1 rows: ghe connection, ghe token, ghe token valid, ghe organization, ghe scopes, ghe version. E2 adds
#      "ghe git auth". The pieces E4's Test connection reuses (as integrations_view uses ado_valid_row):
def ghe_valid_row(conn: GheConnection, token: str) -> Check: ...       # "ghe token valid": gh api /user
def ghe_org_row(conn: GheConnection, token: str) -> Check: ...         # "ghe organization": orgs/<o>, then users/<o>
def ghe_scope_rows(conn: GheConnection, token: str, repo: Path | None) -> list[Check]: ...
    # "ghe scopes": a classic token is judged from X-OAuth-Scopes; a fine-grained one needs `repo` (read-only
    # probes); with repo None a fine-grained token gives one "warn" row "checked per repository by doctor"
def ghe_version_row(conn: GheConnection, token: str) -> Check | None: ...   # None for *.ghe.com; below 3.14: warn
# Every gh call here runs with env=ghe_auth.gh_env(conn, token, <doctor's parent env>) and `--hostname`.

# C10 (E2) — events. run_started gains, optional and absent unless the pair names github_enterprise:
#      ghe_host: str (the connection's hostname) and ghe_git_auth: str (a ghe_auth.SOURCE_NAMES member, or
#      "credential_manager"; never a value). config_trust.run_hosts accepts "github_enterprise" from FORGES and
#      TRACKERS; a resumed run whose current origin hostname differs from ghe_host is refused like a changed config.
#      host_write_pending / host_write_done take host "github_enterprise", with the existing what/target fields.

# C11 (E4) — integrations_view.py and the dashboard. Bodies are parsed by parse_body (BODY_MAX, exact types, no
#      other key); every refusal is {"error": "<fixed text>"} (never a request value); POST, CSRF and the
#      dashboard token as for /api/user-config/azure/*. The three routes answer whether GHE is on or off (D16;
#      Azure's answer 404 while off, D24, and that is unchanged). With GHE off, ghe/test accepts only a pasted pat:
#      a body with no pat is 400 and reads no stored token source; ghe/token stores a pasted pat and reads none;
#      ghe/remove reads none (D13's last-connection refusal applies only while on).
#   POST /api/user-config/ghe/test    {"hostname": str, "organization": str, "pat"?: str}
#     200 {"ok": bool, "checks": [Check]}   ghe_valid_row, ghe_org_row, ghe_scope_rows(…, None), ghe_version_row
#     400 {"error"}  a hostname/organization that parse_ghe_connections refuses; a pat that isn't ghe_auth.TOKEN;
#                    no pat and no such connection in the user file
#     Only a test of the stored token appends {"event": "ghe_connection_tested", "host", "org", "at", "ok", "scopes"}.
#   POST /api/user-config/ghe/token   {"hostname": str, "organization": str, "pat": str}
#     200 {"ok": true, "stored": true, "checks": [Check]}  stored only after ghe_valid_row and ghe_org_row pass
#     400 {"error": "the token did not pass; nothing was stored", "checks": [Check]}  |  400 {"error"} as test
#     409 {"error": <GhEnterpriseAuthError.fix>}  an env: source (stores no token) or a store that failed
#     Appends {"event": "ghe_token_replaced", "host", "org", "at", "scopes"}.
#   POST /api/user-config/ghe/remove  {"base_sha256": str, "hostname": str, "organization": str, "confirm": true}
#     200 {<the user save's answer>, "token_forgotten": bool, "error"?: <fix>}  as azure_remove
#     409 {"error": "Turn GitHub Enterprise off first, or add another connection."}  the last valid connection
#          while the switch is on (D13); nothing changes
#     Appends {"event": "ghe_token_removed", "host", "org", "at"} when the token was forgotten.
#   integrations.log lines for GHE carry "host" (the hostname) besides "org"; a GHE line is matched by the pair,
#   so it never counts for an Azure organization of the same name.
#   GET /api/user-config  integrations.github_enterprise = {"enabled": bool, "connections": [GheConnectionStatus]}
#     GheConnectionStatus = {"index": int, "hostname": str, "organization": str, "token": str, "git_auth": str,
#                            "stored": bool, "checked_at": str | None, "scopes": list[str] | None}
#     connections is [] while GHE is off; only valid connections are listed (as the Azure list).
#   GET /api/info  integrations gains "github_enterprise": bool.
#   The user save with github_enterprise.enabled true is refused (400, "Connect a host first: press Connect in Your
#   settings → Integrations") unless a valid connection's newest set line is ghe_token_replaced, or its newest test line is
#   ghe_connection_tested with ok true, and no later ghe_token_removed.
```

### Contracts this module needs

- `forge.HostError`, `forge.Remote.parse`'s hostile-form helpers; `integrations.MAX_CONNECTIONS`, `Hosts`,
  `Usable`, `Parked`, `HostOff`, `parse_connections` (the shape copied); `layers.load_user_settings`,
  `layers.LayerError`, `layers.user_config_path`; `pack.user_state_root`; `safeio`'s regular-file read.
- `ado_auth`'s keychain and file rules (copied, not imported: with Azure off nothing of Azure DevOps loads).
- `doctor.Check`, `doctor.run_checks`, `doctor.run_bounded`; `run_env._load_connection_env_names`, `floor_names`;
  `host_lane.HostLane`, `config_trust.run_hosts`; `integrations_view.parse_body`, `append_log`, `read_log`.

No other spec's "Contracts this module needs" names GitHub Enterprise.

## Security

`ghe_auth.py`, `git_auth.py`, `run_env.py`, `forge_github.py`, `integrations*.py`, `layers.py`, `config_edit.py`,
`init.py`, `detect.py` and the dashboard routes change. This work triggers the security overlay. Add
`agentflow/ghe_auth.py`, `agentflow/git_auth.py` and `agentflow/forge_github.py` to `overlays.security.when_paths`.
Plan and review each slice with `security-and-hardening` and the `security-auditor` agent.

| Threat | Mitigation |
|---|---|
| The GHE token leaks into YAML, argv, events, logs, a PR body or a prompt | Stored only in the keychain, a `0600` file or a variable. Given to `gh` by a per-call env and to `git` by a per-call `GIT_CONFIG_*` env. `validate` refuses token-shaped values. A sentinel-token test scans the run dir, the state dir, the `integrations.log`, the captured argv and the agent and gate env. |
| The token goes to the wrong host | `GH_HOST` and the git header are scoped to the connection's exact hostname. A connection can't name `github.com`. All four `gh` token variables are removed from a GHE call's env before the connection's own is set (`GH_TOKEN` for `*.ghe.com`, `GH_ENTERPRISE_TOKEN` otherwise), so a `github.com` token never reaches a GHE host, and the reverse holds too. The git header is scoped to `https://<hostname>/`, so a redirect to another host gets no header. |
| A hostile `origin` claims to be the GHE host | `Remote.parse` keeps every hostile-form rule (userinfo tricks, encoded slashes, `..`, control characters). A host matches only by exact equality with a configured hostname, never by suffix. |
| An agent or gate uses the token | `TOKEN_FLOOR` gains `GH_ENTERPRISE_TOKEN` and `GITHUB_ENTERPRISE_TOKEN`, plus every GHE `env:NAME`. A test asserts their absence in a fake agent's and a gate's env. |
| A dashboard-token holder swaps the token | Write-only field. Test-before-replace. A non-secret log line per replacement. CSRF. |
| TLS downgrade | No verification switch exists. Doctor names an untrusted certificate and points at the system store, not at a bypass. |

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_integrations.py agentflow/tests/test_forge.py agentflow/tests/test_ghe_auth.py agentflow/tests/test_git_auth.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py agentflow/tests/test_run_env.py agentflow/tests/test_host_seams.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q   # the build gate
uvx ruff@0.17.4 check .                     # must print "All checks passed!"
bin/agentflow validate                      # must print "0 warnings"
bin/agentflow doctor                        # in a fixture repository with a GHE origin and the fake gh
```

The full suite runs in CI (the `test` check), not locally.

## Project structure

| Path | Change |
|---|---|
| `agentflow/integrations.py` | third host, `GheConnection`, `needs`, `verdict`, the two new lines |
| `agentflow/integrations_run.py`, `integrations_view.py` | read the GHE connections and log; the dashboard status object |
| `agentflow/forge.py` | `Remote.parse(..., enterprise_hosts)`, `Remote.hostname`, the `github_enterprise` branch of `for_repo` |
| `agentflow/forge_github.py`, `tracker_github.py` | `GhHost`, per-call env, host-aware URL patterns, `forge_for_enterprise` |
| `agentflow/ghe_auth.py` (new) | the token sources, with each connection as its key |
| `agentflow/git_auth.py`, `run_env.py` | the GHE header branch; the token floor |
| `agentflow/config_validate_hosts.py`, `layers.py`, `config_edit.py` | user keys, `validate` rules, Settings fields |
| `agentflow/doctor.py`, `dashboard.py`, `dashboard_ui/user_settings.js` | `ghe` rows; `/api/user-config/ghe/*`; the panel |
| `agentflow/defaults/config.yaml` | `github_enterprise: {enabled: false, connections: []}`; `forge.host` comment |
| `agentflow/tests/` | `test_ghe_auth.py` (new) plus cases in the existing host, switch, config-edit and dashboard-JS tests; `tests/bin/gh` records `GH_HOST` and whether `GH_ENTERPRISE_TOKEN` is set (never its value) |
| `docs/` | playbook §14 lines, a new playbook §20 "GitHub Enterprise", a `github-enterprise` feature-map entry, `CHANGELOG.md`, `ARCHITECTURES.md` §5 module map |

No new module may go past 1,000 lines. `ghe_auth.py` should be about 300 lines, and the panel JS went in its
own file, since replaced by `dashboard_ui/connect.js` (`agentflow-connect-hosts.md`).

## Code style

Pure rules in `integrations.py` take values and return verdicts. The actor reads the files:

```python
def match_connection(remote: Remote, connections: Sequence[GheConnection]) -> GheConnection | None:
    """The connection whose hostname and organization equal the remote's (case-insensitive); None when none does.
    `validate` has already refused two connections with the same pair, so at most one matches."""
    if remote.host != "github_enterprise":
        return None
    for conn in connections:
        if conn.hostname == remote.hostname and conn.organization.lower() == remote.owner.lower():
            return conn
    return None
```

Messages are one plain sentence with one fix, kept as module constants and shared by `validate`, `doctor`, `run`, the
dashboard and `init` (C8).

## Testing strategy

- **Pure tables** (`test_forge.py`, `test_integrations.py`):
  - every GHE remote form, plus hostile forms: a look-alike host such as `github.contoso.com.evil.test`, userinfo
    tricks and encoded slashes;
  - `resolve_hosts`, `needs`, `verdict` and `match_connection` for every switch combination (2³ rows, with all-off
    refused);
  - the PR URL pattern for a configured host, which rejects any other host;
  - `token_variable`: `contoso.ghe.com` gives `GH_TOKEN`, while `github.contoso.com` and `ghe.com.evil.test` give
    `GH_ENTERPRISE_TOKEN`;
  - an organization and a personal-account owner both match; another owner on the same host is parked.
- **Connection edits.** Removing a connection with a run in flight holds the run as `host_disabled` and resumes it
  when a matching connection is added back. Removing the last connection while the switch is on is refused.
  Hostname and organization can't be changed in place.
- **Fake `gh`.** The same feature-lane scenario runs once on a `github.com` origin and once on a GHE origin. Both give
  the same event sequence, apart from host fields. On the GHE run, every recorded `gh` call has
  `GH_HOST=<hostname>` and the right token variable present (run once for a Server host and once for a `*.ghe.com`
  host). On the `github.com` run, no call has `GH_HOST`. The argv of `github.com`
  calls is byte-identical to today.
- **Switches.** With GHE off, a GHE repository is parked. `ghe_auth` is absent from `sys.modules` after a full lane.
  No `gh` call carries an enterprise `GH_HOST`, and no keychain tool is run. With GitHub off and GHE on, a GHE
  repository runs, and no call lacks `GH_HOST`.
- **Required settings.** `validate` errors for: switch on with no connection, a missing hostname, a missing
  organization, a missing token, a `github.com` hostname, a duplicate pair, a token-shaped value. The dashboard save
  is refused until Test connection passes (`test_config_edit.py`, `test_dashboard_js.py`).
- **Secrets.** A sentinel token never appears in the run dir, the state dir, `integrations.log`, captured argv, or an
  agent's or gate's env.
- **Real git** against a loopback server (the issue-177 D9 seam, `AGENTFLOW_GHE_GIT_BASE` under
  `AGENTFLOW_TESTING=1`, `http://127.0.0.1:<port>/` only): the header reaches that host and no other.
- The explain golden files and the default-switch suite stay unchanged.

## Rollout (each slice is one PR on the feature lane; each bumps the version)

| Slice | What | Done when |
|---|---|---|
| **E1** switch and settings | the third switch, `connections`, `validate` rules (with D14's pair rules), `ghe_auth.py`, the `run_env` floor, `Remote.parse(enterprise_hosts)`, parking, the `github_enterprise` branch of `forge.for_repo` and `tracker.for_repo` with `GHE_NOT_SHIPPED_LINE` and the `run`/`queue` refusal (D15), doctor `ghe connection/token/token valid/organization/scopes/version` rows, the four obligations per key | every switch combination behaves as section 1 says; defaults change nothing; doctor green against the fake `gh`; no `gh` call is made for a GHE repository |
| **E2** forge | `GhHost`, the per-call env, host-aware URLs, `ghe git auth` and the git header, `for_repo` (replaces E1's refusal, and removes the `run`/`queue` one) | a feature run on a GHE origin ends with a ready PR through the fake `gh`, with CI fix loop and `ci.auto_merge` |
| **E3** tracker | issue intake, status, cards, findings through `tracker.for_repo` | an issue card on a GHE repository starts a run and gets its label, link and release |
| **E4** dashboard | the Integrations toggle and panel, `/api/user-config/ghe/*`, test-before-save, badges, `/api/info` | the dashboard turns GHE on only after Test connection passes |
| **E5** docs | playbook §20, the feature-map entry, `ARCHITECTURES.md`, `CLAUDE.md` seam line (`ghe_auth.py` may run `gh`) | `test_feature_map.py` passes; playbook covers a mixed workspace |

E4 can run in parallel with E2 and E3 once E1 is merged.

## Boundaries

- **Always:**
  - the runner is the only writer to GHE (PRs, issues, labels, claims);
  - `github.com` and Azure behaviour stays byte-identical with GHE off;
  - every new config key ships with its four obligations (Settings field or protected key, `validate`,
    `test_config_edit.py` case, playbook §14 line).
- **Ask first:** adding an HTTP client for GHE instead of `gh`; a `gh` token source (D2); any change to the engine
  floor.
- **Never:**
  - store a GHE token in YAML, argv, `.git/config`, an event, a log or a prompt;
  - send a GHE token to any host but the connection's own;
  - add a TLS-verification switch;
  - let an agent or gate see a GHE token.

## Success criteria

- [ ] With default switches, the suite and the explain golden files are unchanged, and a GHE-looking origin with no
      connection resolves to `github` as today.
- [ ] `github_enterprise.enabled: true` with no connection, or with an entry missing `hostname`, `organization` or
      `token`, is a `validate` error. With a complete entry, `validate` prints "0 warnings".
- [ ] The dashboard turns GHE on only when a complete connection has passed Test connection. Turning it off holds
      in-flight GHE runs as `host_disabled`, and turning it back on resumes them.
- [ ] All three switches off is refused by `validate` and by the dashboard save.
- [ ] A feature run on a GHE `https` origin (fake `gh`, loopback git) pushes with the GHE header, opens a draft PR,
      fixes a failed check, marks it ready, and renders the PR link on the dashboard.
- [ ] An issue card from a GHE repository starts a run, and the issue gets its label, its link and its release.
- [ ] `doctor` shows every `ghe` row, and each failure has one fix line.
- [ ] A sentinel token appears in no file, argv or agent/gate env, and `ghe_auth` isn't imported with GHE off.
- [ ] `uvx ruff@0.17.4 check .` passes. The feature map, playbook §14 and §20, and the changelog are updated, and
      the version is bumped per slice.

## Out of scope (deferred)

- **GitHub Enterprise Cloud on `github.com` with SAML SSO token authorization:** the GitHub integration already
  covers it. A doctor hint for an unauthorized-SSO token is a later item.
- **GitHub Apps or OAuth device flow** instead of a PAT: PAT-only in V1, as Azure D1.
- **A CLI command to store a token:** the dashboard and the playbook's keychain commands cover V1.
- **Mixed pairs:** only GHE code with Azure Boards is accepted (D14), and it is untested in V1. A GHE tracker under
  another forge, and a `github` tracker under a GHE forge, are `validate` errors; a `ghe_issues.*` block to allow them
  is a later item.
- **Several hostnames sharing one token:** one token per (hostname, organization).

## Decisions (grilling, 2026-12-13)

Each was put to the developer with a recommendation, and each recommendation was accepted.

| # | Decision |
|---|---|
| D1 | `github_enterprise.connections` is a list, one entry per (hostname, organization), each with its own token. |
| D2 | Token sources are `keychain`, `file` and `env:NAME` only: no `gh` source and no fallback to `gh auth token`. |
| D3 | An Enterprise Server below 3.14 gets a `doctor` warning only; runs still start. |
| D4 | `organization` restricts which repositories are served: another owner on the same host is parked, so a token is never used outside its owner. |
| D5 | `gh` is the client for GHE, reached with a per-call environment; no new HTTP client. |
| D6 | `git_auth: token` is the default: the runner's own git calls send the connection's token as a header scoped to `https://<hostname>/`. |
| D7 | "Required" is enforced in `validate` (offline, shape only, never reads a token), in `doctor` and parking (the token itself), and in the dashboard's save (Test connection must pass). Connect-hosts H2 (`agentflow-connect-hosts.md`) adds the Connect route, which runs the checks before it saves. |
| D8 | `GH_ENTERPRISE_TOKEN` and `GITHUB_ENTERPRISE_TOKEN` join `run_env.TOKEN_FLOOR` and are always dropped for agents and gates, even with GHE off. |
| D9 | GHE.com (`*.ghe.com`) is in V1. The connection's token reaches `gh` as `GH_TOKEN` for a `*.ghe.com` host and as `GH_ENTERPRISE_TOKEN` for any other host, after all four `gh` token variables are removed from the call's env. |
| D10 | `organization` may name a personal account: it means the owner in the repository's URL; doctor checks `orgs/<name>`, then `users/<name>`. |
| D11 | Removing or changing a connection while a run is in flight holds the run as `host_disabled` (`reason: no_connection`) with owed writes as `host_write_pending`; it resumes when a matching connection exists again. |
| D12 | Hostname and organization are read-only once saved; changing either is a remove (deleting the stored token after a confirm) plus an add (a new token and Test connection). |
| D13 | The last connection can't be removed while the switch is on: "Turn GitHub Enterprise off first, or add another connection." |
| D14 | A `github_enterprise` tracker is accepted only with a `github_enterprise` forge, and a `github_enterprise` forge only with a `github_enterprise` or `azure_boards` tracker; any other pair naming it is a `validate` error. No `ghe_issues.*` key is added. |
| D15 | Until E2 ships, `forge.for_repo` and `tracker.for_repo` take the `github_enterprise` branch in E1: off raises `HostOff`, on raises a `HostError` with `GHE_NOT_SHIPPED_LINE` before any import of `forge_github`; `run` and `queue` refuse such a pair with that line. E2 removes both refusals. |
| D16 | `/api/user-config/ghe/*` answer whether the switch is on or off. With GHE off, Test connection accepts only a pasted `pat` and reads no stored token source. This extends Azure D24 for GHE only; the Azure decision is unchanged. Connect-hosts H2 (`agentflow-connect-hosts.md`, Security) adds one exception: pressing Connect may read a named variable, or the token the chosen place already holds, while the switch is off. |
| D17 | In E1 the two GHE keys are in `USER_FIELD_KEYS` but hidden in the Settings catalog and not drawn; a page save with `github_enterprise.enabled` true is refused until E4 swaps in C11's condition; page-saved connections go through `parse_ghe_connections`; GHE counts for the all-off rule. Users enable GHE in E1 by editing the user file. |

## Open Questions

None. The four questions of the first draft are D1, D2, D3 and D4; the three the API review left are D14–D16.

### Resolved

**Resolved (2026-12-13, API review, each as recommended)**

- **Q5 — Forge/tracker pairs.** A `github_enterprise` tracker only with a `github_enterprise` forge; a
  `github_enterprise` forge with a `github_enterprise` or `azure_boards` tracker; any other pair naming it is a
  `validate` error, and no new config key (D14; section 2, C1 `resolve_hosts`, C3, C8, Out of scope).
- **Q6 — A GHE repository between E1 and E2.** E1 adds the `github_enterprise` branch to both `for_repo`s: off
  `HostOff`, on `HostError(GHE_NOT_SHIPPED_LINE)` before any `forge_github` import; `run` and `queue` refuse such a
  pair; E2 removes both refusals (D15; section 2, C2, Rollout E1 and E2).
- **Q7 — The `ghe/*` routes while GHE is off.** They answer on or off; with GHE off, Test connection takes only a
  pasted `pat` and reads no stored token source; Azure D24 is unchanged (D16; sections 1 and 6, C11).

**Resolved (2026-12-13, plan phase, as recommended)**

- **Q1 — Your settings for the GHE keys in E1.** Both keys join `USER_FIELD_KEYS` but are hidden in the catalog and
  not drawn; a page save with `enabled` true is refused until E4 applies C11's condition; page-saved connections are
  checked with `parse_ghe_connections`; GHE counts for the all-off rule; users enable GHE in E1 by editing the user
  file (D17; section 6, C5, Rollout E1 and E4).

**Resolved (2026-12-13, build phase of E4, as recommended)**

- **Q8 — The hostname on badges and run cards.** E4 draws the label `GitHub Enterprise` alone; no approved route
  carries a repository's GHE hostname, and C11 adds none. The hostname waits for a spec delta that adds the field,
  or for E2's `run_started.ghe_host` on run cards (section 6, C10, C11).

## Next step

Approved 2026-12-13. `writing-plans`
plans slice E1, with `security-and-hardening` (it touches `git_auth.py`, `run_env.py`, `layers.py` and a new token
module).
