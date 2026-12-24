# Spec: GitLab L1: the two switches, connections, tokens, API client and doctor rows — V1

Status: proposed

**Depends on:** issue-278

Module `issue-279`, from GitHub issue #279. It is slice **L1** of the approved
[`agentflow-gitlab.md`](agentflow-gitlab.md) ("the GitLab spec": §1, §2, §3, §7, §8, §10 and D1, D2, D6, D7, D12,
D20–D22). That spec settles what is built. This one settles how L1 fits the code at `8a21281c`, where the line numbers
come from. The answers to the three idea questions are D1–D3, and what was taken as settled with them is D4–D11. D12–D26
are derived from the issue, the GitLab spec and the code.

In short:

- A developer turns on `gitlab` or `gitlab_enterprise` in the user file, adds a connection and a token, and
  `agentflow doctor` checks them with six new rows.
- A repository on `gitlab.com`, or on a host that a connection names, is recognised as GitLab instead of being taken for
  GitHub. Without its switch and a matching connection it is parked.
- No run starts on a GitLab repository yet. L2 adds the forge and removes that refusal.

## Objective

**The problem.** A GitLab `origin` is read as GitHub today, so the first `gh` call fails with an error about the wrong
host. There is no place to name a GitLab host, no way to give agentflow a token for it, and an agent or a gate inherits
`GITLAB_TOKEN` from the runner's shell.

**Who benefits:** a developer whose code is on GitLab, who can set up and check the connection now, and the runs that
build L2–L6, which all need the switch, the connection, the token and the client.

**What "done" means:** the developer sets the switch, a connection and a token by following `validate` and `doctor`
alone, sees the six rows green, and gets one clear sentence when they try to start a run.

## Assumptions

1. L0 is merged: `host_http.py` and `token_store.py` exist with the contracts of
   [`agentflow-issue-278.md`](agentflow-issue-278.md).
2. No run on a GitLab forge can exist before L2, so holding a run, owed writes and a run whose `origin` moved to another
   host need no GitLab code here.
3. These GitLab facts come from its public docs and are not checked against a real server in L1. The code must not
   depend on them being exact; each has a stated fallback in Design §7:
   - `GET /personal_access_tokens/self` describes personal, group and project tokens;
   - a missing scope is a 403 whose `error` is `insufficient_scope`;
   - `GET /projects/:id/members/all/:user_id` includes inherited and invited members, and is a 404 for a non-member.

## What changes with default settings

Only these. Everything else, and every `explain` golden file, stays as it is.

| Change | Today | After L1 |
|---|---|---|
| A repository on `gitlab.com` with `forge.host: auto` | taken for GitHub, then the first `gh` call fails | parked, with a line that names the switch; no `gh` call is made |
| `agentflow init` in such a repository | writes a pack that can't run | prints the parked line, writes nothing, exits 1 (D7) |
| The five GitLab token variables | inherited by agents and gates | dropped, whatever the switches say |

`forge.host: github` in the pack keeps today's behaviour for a `gitlab.com` repository. A self-managed host that no
connection names is still read as GitHub (D6).

## Contracts

There is no new route, message or event. The contracts are config keys, fixed texts and Python modules. C9 lists what
the existing routes and commands show for a GitLab repository.

### Contracts this module provides

**C1: config keys.** Personal: only the user file's values count. A pack or a starter that sets one is a `validate`
error.

```yaml
gitlab:
  enabled: false
  connections:            # {path, token, git_auth}
    - path: fabrikam
      token: keychain     # keychain | file | env:NAME
      git_auth: token     # token (default) | credential_manager; only validated in L1
gitlab_enterprise:
  enabled: false
  connections:            # {hostname, path, token, git_auth}
    - hostname: gitlab.contoso.com
      path: fabrikam/platform
      token: env:CONTOSO_GITLAB_TOKEN
```

| Key | Required | Default |
|---|---|---|
| `enabled` | no | `false` |
| `connections` | with the switch on | `[]` |
| `hostname` (`gitlab_enterprise` only), `path`, `token` | yes | none |
| `git_auth` | no | `token` |

`forge.host` and `tracker.kind` also accept `gitlab` and `gitlab_enterprise`.

**C2: names and pure rules.** The switch, the forge kind and the tracker kind share one name for each host: `gitlab` and
`gitlab_enterprise`. They are appended, in that order, to `integrations.HOSTS`, `FORGES` and `TRACKERS`.

```python
# forge.py
GITLAB = "gitlab"
GITLAB_ENTERPRISE = "gitlab_enterprise"
Remote.parse(url, enterprise_hosts=frozenset(), gitlab_hosts=frozenset()) -> Remote | None
host_of(url, enterprise_hosts=frozenset(), gitlab_hosts=frozenset()) -> str | None

# integrations.py
@dataclass(frozen=True)
class Switches:
    ...                                  # the three fields of today, unchanged
    gitlab: bool = False
    gitlab_enterprise: bool = False

class GitLabPairError(ValueError):       # str() is PAIR_GITLAB
    hosts: Hosts                         # the pair to load instead: one GitLab kind on both sides (D14)

def resolve_hosts(forge_key, tracker_key, origin_host) -> Hosts: ...    # may now raise GitLabPairError
def verdict(hosts, switches, connection, ghe_connection=None, gitlab_connection: object | None = None) -> Usable | Parked: ...

# layers.py
class UserSettings(NamedTuple):
    ...                                  # the fields of today, unchanged
    gitlab: dict = {}
    gitlab_enterprise: dict = {}

def switch_values(merged: dict) -> tuple[bool, ...]: ...    # one value per name in HOSTS, in that order
```

- Every new parameter and field comes last and has a default, so today's calls stay valid.
- `Remote` gains no field. For a GitLab remote, `hostname` is lower-case, and `owner` and `name` keep the URL's case.
- `GitLabPairError.hosts` uses the forge's GitLab kind when it has one, else the tracker's. An unknown key value is still
  a plain `ValueError`, raised first.
- For a GitLab pair, `needs` returns that one switch. `verdict` answers `Parked(kind, …)` with a line of C4, or `Usable`.
  "Usable" means only that the switch and the connection are there: `start_line` (C8) still refuses the run.
- `verdict` only tests `gitlab_connection` for None, so its type is `object | None`. `integrations.py` must not import
  `integrations_gitlab`, not even for a type: `test_integrations.py` allows it one engine import, `forge.HostError`. The
  import goes the other way.

**C3: `integrations_gitlab.py`** (pure: no file, clock, process or network; of the engine, it imports `integrations` only):

```python
GITLAB_COM = "gitlab.com"

@dataclass(frozen=True)
class GitLabConnection:
    index: int      # its position in its own connections list (messages name it)
    kind: str       # "gitlab" | "gitlab_enterprise"
    hostname: str   # lower-cased; GITLAB_COM for "gitlab"
    path: str       # lower-cased, no leading or trailing slash
    token: str      # "keychain" | "file" | "env:NAME"
    git_auth: str   # "token" | "credential_manager"

def parse_connections(kind: str, raw: object) -> tuple[list[GitLabConnection], list[tuple[str, str]]]: ...
def match_path(conns: Sequence[GitLabConnection], hostname: str, project: str) -> GitLabConnection | None: ...
def shared_hostnames(ghe: Sequence[GheConnection], gitlab: Sequence[GitLabConnection]) -> list[GitLabConnection]: ...
```

- `parse_connections` never raises, whatever `raw` is. It returns the valid connections in list order, and
  `(dotted path, message)` for every problem. An entry with a problem is left out but keeps its index.
  - The dotted path starts with `<kind>.connections`. A problem with the list is reported there, one with an entry or an
    unknown key at `[i]`, and one with a field at `[i].<key>`. A repeated pair is reported at the later entry's `[i]`.
  - `raw` that isn't a list is one problem, and so is None. `validate` passes `[]` when the key is absent, as it does for
    GitHub Enterprise.
  - A message never holds a value. It may name an unknown key, cut to 40 characters, and one that starts with a known
    token prefix is shown as `<hidden>`.
- `match_path` is the function in the GitLab spec's "Code style". `project` is `<owner>/<name>` of the `Remote`. Its
  callers pass the connections of one kind.
- `shared_hostnames` returns the GitLab Enterprise connections whose hostname a GitHub Enterprise connection also has.

**C4: fixed texts**, constants in `integrations.py`, shared by every caller:

| Constant | Text |
|---|---|
| `GITLAB_NOT_AVAILABLE` | GitLab runs are not available in this version yet. |
| `PARKED_LINE["gitlab"]` | This repository uses GitLab (off). Set gitlab.enabled: true in your user config. GitLab runs are not available in this version yet. |
| `PARKED_LINE["gitlab_enterprise"]` | This repository uses GitLab Enterprise (off). Set gitlab_enterprise.enabled: true in your user config. GitLab runs are not available in this version yet. |
| `NO_GITLAB_CONNECTION_LINE["gitlab"]` | GitLab is on, but no connection matches this repository. Add one under gitlab.connections in your user config. GitLab runs are not available in this version yet. |
| `NO_GITLAB_CONNECTION_LINE["gitlab_enterprise"]` | GitLab Enterprise is on, but no connection matches this repository. Add one under gitlab_enterprise.connections in your user config. GitLab runs are not available in this version yet. |
| `PAIR_GITLAB` | a GitLab forge and tracker go only with each other; for a repository on GitLab, leave forge.host and tracker.kind at auto or set both to the same GitLab host |

The four longer lines are built from `GITLAB_NOT_AVAILABLE`, so L2 removes the last sentence in one place.
`NO_GITLAB_CONNECTION_LINE` is a new dict beside today's two single constants. A caller recognises a case by
`Parked.host` and by comparing the whole line with the constant, never by a part of the text.

**C5: `gitlab_auth.py`** (actor), shaped like `ghe_auth.py`:

```python
KEYCHAIN_SERVICE = "agentflow-gitlab"

class GitLabAuthError(forge.HostError): ...   # .kind, .fix; neither they nor its text ever hold a token
def account(conn: GitLabConnection) -> str: ...        # "<hostname>/<path>"
def token_file(conn: GitLabConnection) -> Path: ...    # <user state root>/secrets/gitlab-<hash>.token
def source_label(source: str) -> str: ...
def token(conn: GitLabConnection) -> str: ...
def drop_cached(conn: GitLabConnection) -> None: ...   # never raises
```

- `kind` is one of `missing`, `empty`, `malformed`, `refused_file`, `no_tool` and `tool_failed`: the five kinds of
  `token_store`, plus `empty`, with the meanings they have in `ghe_auth.py`. L6 adds `env_source` with `store`.
- `token` raises only `GitLabAuthError`. `source_label` never repeats a value that isn't a valid source.

These names are a storage format from this version on. L6 writes to the same places, so they can't change later:

| | Value |
|---|---|
| macOS Keychain | service `agentflow-gitlab`, account `<hostname>/<path>` |
| Linux keyring | attributes `service agentflow-gitlab`, `host <hostname>`, `path <path>` |
| File name | `gitlab-` + the first 32 hex characters of the SHA-256 of the UTF-8 text `<hostname>/<path>` + `.token` |

`<hostname>` and `<path>` are lower-case everywhere in this table, and the `gitlab` kind always uses `gitlab.com`. A test
pins this example: the file for `gitlab.com/fabrikam` is `gitlab-5d1b7f29fa2a6b29842ed74748cad548.token`.

**C6: `gitlab_http.py`** (actor), read-only in L1:

```python
KINDS = ("auth", "scope", "forbidden", "not_found", "conflict", "throttled", "server", "network", "tls", "moved", "refused")
MESSAGES: dict[str, str]                      # one fixed text per kind
REPLY_MAX = 8 * 1024 * 1024
PAGES_MAX = 10
PER_PAGE = 100

class GitLabError(HostError):                 # str() is .message
    kind: str
    status: int | None
    message: str

def get(conn: GitLabConnection, token: str, path: Sequence[str], *,
        query: Mapping[str, str] | None = None, limit: int = REPLY_MAX) -> object: ...
def pages(conn: GitLabConnection, token: str, path: Sequence[str], *,
          query: Mapping[str, str] | None = None) -> list[object]: ...
def redact(text: str, token: str) -> str: ...
```

- `path` is a list of segments after `/api/v4/`, each quoted whole, so a project is `["projects", "fabrikam/platform"]`.
  A bare string or an empty segment is a `ValueError`, raised before any request.
- `get` returns the parsed JSON, or None for an empty 2xx, as `ado_http.request` does. The caller checks the shape.
- `pages` returns the joined lists. It sets `per_page` and `page` itself, and a `query` that holds either is a
  `ValueError`. A page that isn't a list is `refused`. An error on any page raises, so a partial list is never returned.
- `status` is the HTTP status of a 4xx or 5xx reply, else None (`network`, `tls`, `moved`, a 3xx, an unusable 2xx).
- There is no function that writes: L2 adds it together with `gitlab_text.safe`, so no version can post unescaped text.

| Kind | Message |
|---|---|
| `auth` | GitLab refused the token: it may be expired, revoked or for another host. |
| `scope` | The GitLab token is missing a scope that this call needs. |
| `forbidden` | GitLab doesn't let this token do that: its role may be too low. |
| `not_found` | GitLab has no such resource, or the token cannot see it. |
| `conflict` | GitLab refused the change because the resource has changed or is in conflict. |
| `throttled` | GitLab is throttling requests. (With a wait: `Retry after <n> seconds.` follows, as for Azure.) |
| `server` | GitLab reported a server error. |
| `network` | GitLab could not be reached. |
| `tls` | GitLab's certificate isn't trusted on this machine, or is for another name. |
| `moved` | GitLab says this project has moved; update the repository's `origin`. |
| `refused` | GitLab sent a reply agentflow refuses to use. |

**C7: `host_http.exchange`** calls `fail("tls")` when the certificate check fails. `Fail` is then called with exactly one
of `refused`, `network` and `tls`. When it calls each of the first two doesn't change otherwise, and the error is still
raised outside any `except`. `ado_http` is the only other caller. It passes a function that maps `tls` to `network`, and
`AdoError`, its `KINDS` and its `MESSAGES` don't change.

**C8: `integrations_run.py`** gains:

```python
def gitlab_hosts() -> frozenset[str]: ...                                  # hostnames of valid gitlab_enterprise connections
def gitlab_connection_for(repo: Path, cfg: Config) -> GitLabConnection | None: ...
def start_line(cfg: Config, repo: Path) -> str | None: ...                 # the line that refuses a start, or None
```

- `start_line` returns the line of `parked()` when the repository is parked, whatever its host. Otherwise it returns
  `GITLAB_NOT_AVAILABLE` for a GitLab pair, and None for any other. L2 changes only the GitLab case.
- `gitlab_hosts` doesn't depend on the switch, as `enterprise_hosts` doesn't, and never holds `gitlab.com`.
- None of them reads a token. Like `enterprise_hosts`, they raise `layers.LayerError` for a user file that can't be read.
- `resolve` and `parked` keep their signatures. `resolve` may now raise `GitLabPairError`.

**C9: what the existing surfaces show.** No shape, status or exit code changes; only new values appear.

| Surface | For a GitLab repository |
|---|---|
| `run`, `run --dry-run`, `explain` | the line of `start_line` on stderr, exit 2 |
| `queue` | the same line, once per tick, and no start |
| `POST /api/backlog/start` | 409 `{"error": <the same line>}` |
| `/api/info` and `/api/repos` | `hosts.forge` and `hosts.tracker` are `gitlab` or `gitlab_enterprise` |
| `parked` in `/api/repos` and the board | the line of `parked()`; null with the switch on and a matching connection |
| `integrations` in `/api/info` and in `GET /api/user-config` | unchanged: no GitLab key until L6 |

`HOST_LABELS` in `dashboard_ui/repos.js` gains the same two names as `repo_context.HOST_LABELS`, because
`test_host_labels_equal_the_python_table` keeps the two equal. So the page draws a `GitLab` host badge from L1 on.

**C10: `doctor_gitlab.py`:**

```python
def gitlab_checks(cfg: Config, repo: Path, on: Switches) -> list[Check]: ...
```

- It returns the rows of Design §8 as `doctor.Check`, in that order, and never raises for a user file, a token or a
  GitLab error. `doctor.run_checks` imports it only when `needs(cfg.hosts)` holds a GitLab switch.
- The six row names are fixed, and the same for both hosts. Later slices add their rows after `gitlab version`, in the
  order of the GitLab spec's §8.

### Contracts this module needs

`host_http.py` and `token_store.py` as `agentflow-issue-278.md` defines them (C1 and C2 there), `forge.HostError`,
`integrations.GheConnection`, `pack.user_state_root`, `layers.load_user_settings`, `layers.user_config_path` and
`doctor.Check`. All but `host_http` (C7) are used as they are.

L2–L7 have no spec of their own yet. What they need from this one is in the GitLab spec, §1–§3, §7 and §8. No other
spec's "Contracts this module needs" names `issue-279` (checked 2026-12-24).

## Design

### 1. Connections

`parse_connections` follows `integrations.parse_ghe_connections` (:352): at most 32 entries, a bad entry keeps its place
in the indexes, and an unknown key is an error. In addition:

- `path` and `token` are required, and `hostname` for `gitlab_enterprise`. A `hostname` under `gitlab` is an unknown key.
- **`hostname`** is a DNS name with no scheme, port, path or userinfo. `gitlab.com` and its subdomains are refused with
  "use the GitLab integration (gitlab.connections) for gitlab.com".
- **`path`** has 1 to 20 segments of ASCII letters, digits, `_`, `.` and `-`, and at most 512 characters in all. A
  segment is not empty, `.`, `..` or `-`, and doesn't start with `-` or end in `.git` or `.atom`. The check is a little
  wider than GitLab's naming rules, because older groups may not follow them.
- **A repeated (hostname, path) pair**, ignoring case, is an error, so two connections never tie.
- **A value that starts with a known GitLab token prefix** is an error in any key: "looks like a token; store it in the
  keychain, a file or a variable". The prefixes are `glpat-`, `gloas-`, `gldt-`, `glrt-`, `glrtr-`, `glcbt-`, `gljsrt-`,
  `glptt-`, `glft-`, `glimt-`, `glagent-`, `glwt-`, `glsoat-`, `glffct-` and `glhcat-`.

### 2. Recognising a repository

- `Remote.parse` and `host_of` gain a third parameter, `gitlab_hosts: frozenset[str] = frozenset()`. `gitlab.com` is
  built in, so every caller recognises it. The URL forms and all hostile-form rules stay as they are.
- A GitLab remote has at least two path segments. The last one, without `.git`, is `name`. The rest, joined with `/`, is
  `owner`. `hostname` is set for both GitLab kinds. A segment equal to `-` makes the whole URL unrecognised.
- A built-in host is never taken for an enterprise one, and a hostname in both lists is read as GitHub Enterprise, as
  today. `validate` reports that overlap (§5), and no GitLab token is used for it.
- Every existing caller compares `remote.host` with the host it wants, so a new kind changes none of them. The plan
  checks each call again.
- `resolve_hosts`: with `forge.host: auto`, a GitLab `origin` gives its own kind. With `tracker.kind: auto`, the tracker
  follows a GitLab forge.
- **Pairs.** If either side is a GitLab kind, both must be the same one. Anything else raises a `ValueError` with
  `PAIR_GITLAB`. This check comes before the GitHub Enterprise pair rules, so there is one message.
- **A refused pair fails closed (D14).** `config._loaded_hosts` turns a refused pair into GitHub-only today, and `run`
  doesn't validate first, so a GitLab repository could still reach `gh`. The `ValueError` for a GitLab pair therefore
  (`GitLabPairError`, C2) carries the pair to load instead: the GitLab kind on both sides, the forge's when it has one. The repository is then
  parked or refused like any other GitLab one, while `validate` reports the pair.

### 3. Parking and refusing

| Switch | Matching connection | `parked()` | `run`, `run --dry-run`, `explain`, `queue`, dashboard Start |
|---|---|---|---|
| off | any | the parked line | the parked line |
| on | no | the no-connection line | the no-connection line |
| on | yes | not parked | `GITLAB_NOT_AVAILABLE` |

- `verdict` gains a last argument, `gitlab_connection=None`, and `needs` returns the GitLab switch for a GitLab pair.
- `gitlab_connection_for` returns a connection only when `origin` is on the pair's own kind of host and `match_path`
  finds one. A pack that says `forge.host: gitlab` for a repository on another host gets no connection, and so no token.
- `pipeline.start_refusal` (:176) asks `start_line` instead of `parked`. All five callers above go through it, so
  nothing is created and no host is called.
- `forge.for_repo` and `tracker.for_repo` gain a GitLab branch before the fall-through to GitHub: `HostOff` when the
  switch is off, else `HostError(GITLAB_NOT_AVAILABLE)`. Neither imports a host module. This covers every command that
  doesn't start a run, such as `sync-prs`.
- **`hub_on` returns `False` for a GitLab forge.** It returns GitHub's switch for any forge it doesn't know, which would
  let the issue and Dependabot syncs call `gh` for a GitLab repository.
- `repo_context.HOST_LABELS` gains `GitLab` and `GitLab Enterprise`, for the `--all` views, and so does its copy in
  `dashboard_ui/repos.js` (C9).

### 4. Settings layers

- `layers.USER_KEYS`, `UserSettings` and `switch_values` cover both blocks. `switch_values` returns five values in the
  order of `HOSTS`, and `defaults/config.yaml` gets both blocks with `enabled: false` and `connections: []`.
- Both callers build `Switches(*…)` from it. `config._loaded_switches` loops over `integrations.HOSTS` instead of its own
  list of names.
- **The Settings page can't edit these keys until L6 (D5).** `gitlab.enabled`, `gitlab.connections`,
  `gitlab_enterprise.enabled` and `gitlab_enterprise.connections` go in `config_edit._PROTECTED_KEYS`. The page's check
  that one switch stays on (`_both_off`, :1465) counts all five, so a developer who uses only GitLab can turn GitHub off
  there, and nobody can turn off the last one.

### 5. `validate`

`config_validate_gitlab.py` is a mixin beside `config_validate_ghe.py`. It reads no token and never imports
`gitlab_auth`.

| Case | Reported at | When |
|---|---|---|
| a pack or starter sets a personal key | that key | always |
| a bad connection (§1) | `<host>.connections[i]…` | always |
| a hostname that a GitHub Enterprise connection also has | `gitlab_enterprise.connections[i].hostname` | always |
| the switch is on with no connection | `<host>.connections` | switch on |
| `token: keychain` with no keychain tool, or on native Windows | `<host>.connections[i].token`, naming `file` and `env:NAME` | switch on |
| a refused pair | `tracker.kind`, with `PAIR_GITLAB` | always |
| the repository is parked | `<host>.enabled` or `<host>.connections` | always |
| all five switches off | `github.enabled`, with today's text | always |
| `vuln` in `lanes`, `vuln.sync` or `vuln.dependency_review` on a GitLab forge (D8) | that key | always |

- Whether the machine has a keychain is asked of `token_store`, through the shared `_keychain_problem`.
- The vuln checks live here because `config_validate` skips its own when `hub_on` is `False`. Their texts are the Azure
  ones with "a GitLab forge" for "Azure Repos".
- A refused pair is reported once. `ghe_pair` in `config_validate_ghe.py` already reports any `ValueError` of `resolve`
  at `tracker.kind`, so it covers `GitLabPairError` and the new mixin adds no check of its own.
- `backlog.claim_ref` isn't checked: claims are L5.

### 6. Tokens and the token floor

- `gitlab_auth.py` keeps `ghe_auth.py`'s rules: only the source the connection names, no fallback, a found token cached
  for the process under the connection's identity and the user file's modification time, and a miss never cached.
- A token is 1 to 512 ASCII letters, digits, `_`, `-` and `.`, with one trailing newline dropped. Its prefix isn't
  checked, because an administrator can change it.
- **The fix text tells the developer where to put the token (D2).** For `file` it gives the full path of `token_file`.
  For `keychain` it gives the service and account on macOS, and the attributes on Linux. These name a host and a group,
  never a token.
- For a refused file on native Windows, the fix asks for an owner-only file and offers `env:NAME` as the simpler choice.
- There is no function that stores or forgets a token: nothing in L1 would call it. L6 adds both.
- **`run_env.TOKEN_FLOOR`** gains `GITLAB_TOKEN`, `GITLAB_ACCESS_TOKEN`, `GITLAB_PRIVATE_TOKEN`, `GL_TOKEN` and
  `CI_JOB_TOKEN`. The `env:NAME` of every entry in both lists is dropped too, read from the raw list as `_ghe_env_names`
  (:83) does: whatever the switch says, and even when the entry is otherwise invalid.

### 7. The client

`gitlab_http.py` follows `ado_http.py`.

- **URL:** `https://<hostname>/api/v4/<segments>`. The hostname is checked again here before a token is attached.
- **Headers:** `PRIVATE-TOKEN`, `Accept: application/json`, `User-Agent: agentflow`.
- **Limits:** 8 MiB per reply, the shared depth cap and timeout, 10 pages of 100, and one retry of a 429 that names a
  `Retry-After` the shared rule accepts.
- **Pages:** the next page is `x-next-page`. Empty or absent ends the list. A value that isn't a plain number, or isn't
  higher than the current page, is `refused`, and so is an eleventh page. `Link` is never read.
- **Test seam:** `AGENTFLOW_GITLAB_BASE` counts only with `AGENTFLOW_TESTING=1` and exactly `http://127.0.0.1:<port>/`.
  The request then goes to `/api/v4/…` on that port, without a proxy.

| Reply | Kind |
|---|---|
| 401 | `auth` |
| 403 whose JSON `error` is `insufficient_scope` | `scope` |
| any other 403 | `forbidden` |
| 404 | `not_found` |
| 409, 412 | `conflict` |
| 429 after the retry | `throttled` |
| 5xx | `server` |
| a redirect of a `projects/…` call | `moved`: "GitLab says this project has moved; update the repository's `origin`." |
| any other redirect or status, a reply over a limit, or one that isn't JSON | `refused` |
| the certificate isn't trusted, or is for another name | `tls` |
| any other connection failure | `network` |

If GitLab words a missing scope differently, the kind is `forbidden`, and `doctor` still reports a failure.

**`host_http` and Azure (C7).** `exchange` recognises `ssl.SSLCertVerificationError`, raised directly or as the
`reason` of a `URLError`. `ado_http` maps `tls` back to `network`, so an Azure error keeps its kind and its text (D17).

### 8. Doctor

`doctor_gitlab.py` holds the rows. `doctor.run_checks` calls it when the repository needs a GitLab switch, beside the
GitHub Enterprise rows. A failure in the first three rows ends the list.

| Row | ok | fail | warn |
|---|---|---|---|
| `gitlab connection` | host, path and list position | the switch is off, or no connection matches | |
| `gitlab token` | the source's label | `GitLabAuthError`, with its fix | |
| `gitlab token valid` | the token is accepted; its expiry date when it has one | 401 (the cached token is dropped too), a token marked revoked or inactive, `tls`, `network`, or any other kind not named in this row | it expires within 7 days (UTC); a 404, because this server can't describe a token; `throttled` or `server` |
| `gitlab scopes` | `api` is present | `api` is missing, or the call before was `scope` | the scopes couldn't be read |
| `gitlab project` | the project is visible and the role is Developer or higher | the project can't be seen, merge requests or issues are disabled (D9), or the role is lower | the role couldn't be read |
| `gitlab version` | the version | | below 15.6, or unreadable |

- **Calls:** `personal_access_tokens/self`, `projects/<full path>`, `version`, and `members/all/<user id>` only when
  needed. All are reads.
- A `scope` error from the first call proves the token was accepted, so `gitlab token valid` passes and `gitlab scopes`
  fails.
- **Role:** the higher of the two levels under the project's `permissions`. If that is below 30 (Developer) or absent,
  `members/all/<user id>` decides, because a role inherited from a parent group may show only there. A 404 there means
  "not a member". With no user id to ask about, the row warns.
- **Disabled** is `merge_requests_access_level` or `issues_access_level` equal to `disabled`. A server that doesn't send
  them is read by the older `merge_requests_enabled` and `issues_enabled`.
- **The `tls` fix depends on the platform**, asked of `token_store.platform_name()`. On macOS and Linux: set
  `SSL_CERT_FILE` to a file that holds the public CAs and the company's; on macOS it adds that a CA in Keychain isn't
  seen. On native Windows: add the CA to the Windows certificate store. No fix suggests turning checks off.
- **An error in a later row** is judged as in `gitlab token valid`. For the project call, `throttled` and `server` warn,
  and any other kind fails with the kind's own message. For `version`, every error warns.
- With the switch off there is one failing row, and neither `gitlab_auth` nor `gitlab_http` is imported.
- **The `integrations` row** points at Your settings today, which has no GitLab toggle. For a parked GitLab repository
  its fix names the user config key. With the switch on and a connection found, it is a warning with
  `GITLAB_NOT_AVAILABLE`, so green GitLab rows don't suggest that a run will start (D19).
- Text from GitLab (a version, a date) is checked against a pattern before a row shows it. Nothing else from a reply is
  shown.

### 9. Tests

New: `fake_gitlab.py` (a loopback server like `fake_ado.py` that records each request and whether a token was present,
never its value), `test_integrations_gitlab.py`, `test_gitlab_auth.py`, `test_gitlab_http.py`, `test_validate_gitlab.py`
and `test_doctor_gitlab.py`.

- **Tables:** remote forms (nested groups, `ssh` with a port, `git@`, look-alikes such as `gitlab.com.evil.example`, a
  `-` segment); path matching; every forge and tracker pair; the three rows of §3 for both hosts.
- **Absent when off:** with both switches off, `gitlab_http` and `gitlab_auth` are not in `sys.modules` after a run's
  start, `validate` and `doctor`, and the fake server sees no request.
- **Seam:** `test_host_seams.py` gains the list of modules that may import `gitlab_http` or `gitlab_auth`. In L1 that is
  `doctor_gitlab.py` alone.
- **No `gh`:** with the fake `gh` recording calls, a GitLab repository makes none from `run`, `sync-prs`, the backlog
  sync or `doctor`, including with a refused pair.
- **Secrets:** a sentinel token, stored in each source, appears in no file other than its own, and in no argv, event,
  row, error text, or agent or gate environment.
- **Platforms:** the keychain and `tls` cases run for macOS, Linux and Windows on any machine, by patching
  `token_store.platform_name`. `test_gitlab_auth.py` and `test_gitlab_http.py` join the `windows` job in
  `.github/workflows/ci.yml`, where a real owner-only file is written and read, and one that others can read is refused.
- **`tls`:** the shared exchange is tested with a raised `SSLCertVerificationError`, for GitLab (`tls`) and for Azure
  (still `network`).
- **`gitlab` as an unknown value** moves to another word in `test_integrations.py:56`, `test_claims_boards.py:244`,
  `test_ci_evidence.py:18`, `test_config.py:4359`, `test_dashboard_js.py:4138`, `test_integrations_run.py:106,159` and
  `test_repo_context.py:769`. `test_integrations_run.py:82` (`gitlab.example` is read as GitHub) stays: it covers D6.
- `test_config_edit.py` gains the protected keys and the last-switch cases.

### 10. Docs and version

- Playbook §14: one line per new key, and the new values of `forge.host` and `tracker.kind`. Beside them, a short note on
  storing a token before L6, with the `security add-generic-password` and `secret-tool store` commands (D2). Both prompt
  for the token, so it is never typed on a command line.
- `docs/feature-map.md`: a new entry, `gitlab`, that says runs aren't available yet.
- `ARCHITECTURES.md` §5: the new modules. `CLAUDE.md`: the two switches in the seam rules, and who may import the client.
- `CHANGELOG.md`: the switches; `gitlab.com` parking and the `forge.host: github` way out; and that a gate that uses
  `GITLAB_TOKEN`, or another of the five names, needs another variable name.
- The version is raised in `pyproject.toml` and `pack.py`.

## Size limits

These files are over 1,000 lines and may not grow. Any added line is paid for by moving code out in the same change; the
plan names what moves.

| File | Needed there |
|---|---|
| `config.py` | the switch names and the refused pair, both by changing existing lines |
| `pipeline.py` | one changed call in `start_refusal` |
| `doctor.py` | the call to `doctor_gitlab.py` and the `integrations` row's fix; that row can move to a new module |
| `config_edit.py` | four protected keys and two switch keys; the connection checks (:1440–:1462) can move out |
| `dashboard.py` | nothing |

## Security

This handles tokens and edits `layers.py`, which is on the pack's list, so the plan and the review use
`security-and-hardening` and the `security-auditor` agent.

| Threat | Mitigation |
|---|---|
| A token is sent to the wrong host | a checked hostname from the connection, no redirect followed, no URL from a reply used |
| A token is used for a repository outside its path | whole-segment matching; no match means parked |
| A look-alike remote is taken for GitLab | exact hostname match; anything unusual isn't recognised |
| A GitLab repository reaches `gh` with GitHub's token | `hub_on`, both `for_repo`s and refused pairs all fail closed |
| A pack turns a host on or adds a connection | personal keys: read only from the user file, and an error in a pack |
| An agent or gate reads a token | the floor names and every `env:NAME`, dropped whatever the switches say |
| A token leaks through an error, a row or argv | fixed texts per kind, nothing chained, the header only, sentinel tests |
| A token is pasted into the config file | known prefixes are refused, and the message doesn't repeat the value |
| A hostile reply | size, depth and page caps; only checked fields are shown |
| Another user reads the token file | `token_store.read_file` refuses it |

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_integrations_gitlab.py agentflow/tests/test_gitlab_auth.py agentflow/tests/test_gitlab_http.py agentflow/tests/test_validate_gitlab.py agentflow/tests/test_doctor_gitlab.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_integrations.py agentflow/tests/test_integrations_run.py agentflow/tests/test_host_seams.py agentflow/tests/test_ado_http.py agentflow/tests/test_config_edit.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .          # must print "All checks passed!"
bin/agentflow validate           # must print "0 warnings"
```

The full suite runs in CI only.

## Project structure

- **New, code:** `integrations_gitlab.py`, `gitlab_auth.py`, `gitlab_http.py`, `config_validate_gitlab.py`,
  `doctor_gitlab.py`, all in `agentflow/`.
- **New, tests:** the six files in Design §9, in `agentflow/tests/`.
- **Edited, code:** `integrations.py`, `integrations_run.py`, `forge.py`, `tracker.py`, `layers.py`, `config.py`,
  `defaults/config.yaml`, `config_validate.py`, `config_validate_hosts.py`, `config_edit.py`, `run_env.py`,
  `host_http.py`, `ado_http.py`, `pipeline.py`, `doctor.py`, `repo_context.py`, `dashboard_ui/repos.js` (two labels), and
  `pack.py` (the version only).
- **Edited, other:** the tests in Design §9, `.github/workflows/ci.yml`, `pyproject.toml` and the docs in §10.

## Code style

As in the engine: pure rules take and return values, an actor module does the reading, and each user-facing message is
one constant. The GitLab spec's `match_path` is the model.

## Boundaries

- **Always:** decide "off" before importing a GitLab module; keep a token out of argv, messages and `repr`; keep GitHub,
  GitHub Enterprise and Azure behaviour as it is.
- **Ask first:** a new command; any call that writes to GitLab; a change to a file name or keychain name in C5 after
  this ships.
- **Never:** edit `.agentflow/**`, the `explain` goldens or the invariants baseline; follow a redirect; add a way to turn
  certificate checks off; fall back from one token source to another; add `glab` or a dependency.

## Success criteria

- [ ] With default switches, the only behaviour changes are those in "What changes with default settings", and
      `agentflow/tests/fixtures/explain/*.txt` is byte-identical.
- [ ] A `gitlab.com` repository with the switch off is parked with the line in C4. With `forge.host: github`, the same
      repository behaves as before.
- [ ] Each of these is a `validate` error: a switch on with no connection or an incomplete one, a repeated
      (hostname, path), a hostname that GitHub Enterprise also uses, a wrong pair, a personal key in a pack, and all five
      switches off.
- [ ] The dashboard refuses to turn off the last switch that is on, counting the GitLab ones.
- [ ] A connection for `fabrikam` matches `fabrikam/platform/api` and never `fabrikam-labs/api`. The longest path wins.
- [ ] `run`, `run --dry-run`, `queue` and the dashboard's Start refuse a GitLab repository with one line from C4, create
      nothing, and call neither `gh` nor GitLab. This also holds for a refused pair.
- [ ] On the fake server the six rows are green, for `gitlab.com` and for an Enterprise host in a nested subgroup.
- [ ] The fix of a failing `gitlab token` row gives the exact file path, or the keychain names, and a token stored there
      by hand turns the row green.
- [ ] On native Windows, `token: keychain` is a `validate` error that names `file` and `env:NAME`.
- [ ] An untrusted certificate is a `tls` error with the fix for the platform. Azure still reports `network`.
- [ ] A sentinel token appears in no file but its own, and in no argv, event, or agent or gate environment.
- [ ] With both switches off, no GitLab module that reads a token or calls a host is loaded.
- [ ] `test_gitlab_auth.py` and `test_gitlab_http.py` run and pass in CI's `windows` job.
- [ ] The changelog says that a gate using `GITLAB_TOKEN` needs another variable name, the version is bumped, no file
      over 1,000 lines has grown, and `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## For a person to do

The run can't edit `.agentflow/**`, so the PR body lists these paths. A person adds them to
`overlays.security.when_paths` in `.agentflow/config.yaml`, in one separate change **before L2 starts** (D3):

- from the GitLab spec: `agentflow/forge_gitlab.py`, `agentflow/tracker_gitlab.py`, `agentflow/gitlab_*.py`,
  `agentflow/git_auth.py`, `agentflow/run_env.py`;
- from L0: `agentflow/ado_http.py`, `agentflow/ado_auth.py`, `agentflow/ghe_auth.py`, `agentflow/host_http.py`,
  `agentflow/token_store.py`;
- new here: `agentflow/integrations_gitlab.py`, which decides which token serves which repository.

## Out of scope (deferred)

- **L2:** the forge, git auth headers and the `gitlab git auth` row, `gitlab_text.safe` and every write. L2 also removes
  `GITLAB_NOT_AVAILABLE`, and adds the GitLab cases that only a live run needs: holding a run when its switch goes off or
  its connection is removed, owed writes, a run whose `origin` moved, and the `issue_status` path that has no config.
- **L3, L4:** CI and the `gitlab ci config` row; merging and the `gitlab merge settings` row.
- **L5:** the tracker, claims, and the `backlog.claim_ref: branch` check.
- **L6:** the panels, routes and `needs GitLab (off)` badges, storing and forgetting a token from the page, and new wording for the lines in
  C4 that points at Your settings. Until then the Backlog shows a parked GitLab repository with the plain `parked` badge
  beside its host's name.
- **L7:** `init` and `detect.py` for GitLab, and playbook §21. Until then, `init` with the switch on writes the same pack
  as for GitHub, and `validate` says what to change in it (the `vuln` lane).
- Custom HTTPS ports, relative URLs, Windows Credential Manager and `github_auth.py`, as in the GitLab spec.

## Decisions

From the idea questions (developer, 2026-12-24):

- **D1.** The parked and no-connection lines name the config key and the user config, and say that runs aren't available
  yet. L2 drops that sentence, and L6 points the lines at Your settings.
- **D2.** The fix of the `gitlab token` row gives the exact file path or keychain names, and the playbook gets a short
  note with the commands. There is no new command.
- **D3.** A person adds the security paths in one separate change before L2. This run doesn't wait for it.

Taken as settled with those questions:

- **D4.** With the switch on and a matching connection, `run`, `queue` and both `for_repo`s refuse with one fixed line
  before any host call.
- **D5.** The new keys are protected on the Settings page until L6, and count for the rule that one switch stays on.
- **D6.** A self-managed host that no connection names is still read as GitHub.
- **D7.** `init` in a `gitlab.com` repository with the switch off prints the parked line and writes nothing.
- **D8.** The vuln lane is refused on a GitLab forge, as on Azure Repos.
- **D9.** `gitlab project` fails when merge requests or issues are disabled, because a GitLab forge always uses its own
  tracker.
- **D10.** `git_auth` is only validated.
- **D11.** L1 updates playbook §14 and the feature map itself. L7 writes the full guide.

Derived:

- **D12.** One name per host for the switch, the forge and the tracker. Azure needs different names because Repos and
  Boards can be used apart; here they can't.
- **D13.** One connection type for both switches, with a `kind`, since both share one client.
- **D14.** A refused pair that names GitLab loads as GitLab, not as GitHub, so it can never reach `gh`.
- **D15.** The client can only read in L1. Nothing here writes, and a write function without `gitlab_text.safe` would be
  a trap for L2.
- **D16.** `403` is split into `scope` and `forbidden`, because the fixes differ: a new token, or a higher role.
- **D17.** `tls` is a kind of the shared exchange, and Azure maps it back to `network`. Azure's own message for it would
  be a behaviour change to another host.
- **D18.** A redirect means "moved" only for a project call. Elsewhere it may be a login page, and "update `origin`"
  would mislead.
- **D19.** The `integrations` row warns while runs aren't available, so a green doctor doesn't promise a run.
- **D20.** The token file's hash is cut to 32 hex characters (128 bits): short enough to copy, and with no realistic
  chance of two connections sharing a file.
- **D21.** A token may hold `.`, because GitLab's newer routable tokens do.
- **D22.** Known token prefixes are refused in any key, while an unknown prefix can't be: an administrator can choose it.
- **D23.** Connection shapes are checked with the switch off too, as for GitHub Enterprise, so an error shows before the
  switch is turned on.
- **D24.** `store` and `forget` wait for L6, but the storage names are fixed now, because a developer stores tokens by
  hand from this version on.
- **D25.** Servers too old for `personal_access_tokens/self` get warnings, not failures: a run may still work there.
- **D26.** This is one spec and one PR, as the rollout defines the slice.

## Open Questions

None. The idea questions are answered (D1–D3), and the issue, the GitLab spec and the code settle the rest. Assumption 3
lists the GitLab facts that no real server has confirmed.

**Resolved (2026-12-24, API review)**

No question was left for a person. C1–C8 were checked against the code at `8a21281c`, the contracts of
`agentflow-issue-278.md` and the GitLab spec. No decision (D1–D26) changed. What was made exact, each from a rule the
docs or the code already set:

1. **C2:** the signatures and field orders are written out, and a refused pair is `GitLabPairError` with its `hosts`.
   `verdict` takes the connection as `object | None`, because `integrations.py` may import nothing but
   `forge.HostError`.
2. **C3:** where each problem is reported, and that an unknown key shaped like a token is never named.
3. **C5:** `GitLabAuthError` is a `HostError`, like `GhEnterpriseAuthError`, so a caller that catches host errors catches
   it. Its kinds are a closed set, and one file name is pinned by an example.
4. **C6 and C7:** types, the fixed message of each kind, when `status` is None, and what `get` and `pages` return or
   raise. They follow `ado_http.py`.
5. **C9 (new):** the existing commands and routes keep their shapes and codes. `HOST_LABELS` in `dashboard_ui/repos.js`
   has to change in L1, because a test keeps it equal to the Python table.
6. **C10 (new):** the entry point and fixed row names of `doctor_gitlab.py`, which L2–L4 extend.

## Next step

The API review is done. A human approves this spec (edit `Status: proposed` to `approved`), and then `writing-plans`
writes the plan with `security-and-hardening`.
