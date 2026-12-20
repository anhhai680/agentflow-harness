# Spec: Azure DevOps — Microsoft Entra tokens through `az_cli` (Azure DevOps A9) — V1

Status: proposed

**Depends on:** issue-162

Module `issue-163`, from GitHub issue #163 ("Azure DevOps: Microsoft Entra tokens through az_cli for organizations
that restrict PATs (Azure DevOps A9)"). It is slice **A9** of `docs/specs/agentflow-azure-devops-proposal.md`
(approved 2026-12-09): §2 "User file" (`token` names a source), §5 "`ado_http.py`: the one client" (Auth), §6 "Tokens
and git authentication", §8 "Doctor", "Security", "Boundaries", the Rollout row "A9" and decisions D1, D8–D10 and D16.
That proposal is the design; this spec settles what A9 builds of it. A9 is the first slice after v1 (A1–A8).

It builds on A2 (`ado_auth.token`/`store`/`forget`/`git_env`/`AdoAuthError`, `ado_http._call`/`redact`/`AdoError`,
`integrations.parse_connections` and `_TOKEN_SOURCES`, `run_env.TOKEN_FLOOR`/`TOKEN_PREFIX`, `doctor._ado_checks`,
`integrations_view.azure_test`/`azure_token`/`azure_remove`, `user_settings.js`' connection rows), A3
(`git_auth.env_for`/`redact`) and the A3–A8 callers of `ado_auth.token` (`forge_azure.py`, `tracker_azure.py`).

The run's idea step asked five questions (the run's `questions.md`), each answered as recommended. They are D1 to D5
under "Decisions"; the decisions this spec adds are D6 onwards. In short:

- A connection may say `token: az_cli`. The runner then runs `az account get-access-token --resource
  499b84ac-1321-427f-aa17-267ca6975798 --output json` (no secret in argv), reads the Microsoft Entra access token and
  its `expires_on` from stdout, and keeps it **in memory only**, per connection, until 5 minutes before it expires. A
  401 or 403 drops it, so the next call runs `az` again. It is never written to a file, an event, a log or a prompt.
- `ado_http.py` sends `Authorization: Bearer <token>` for an `az_cli` connection and `Basic` for every PAT source.
  `git_auth: pat` with an `az_cli` connection gives git the Bearer header through the same `GIT_CONFIG_*` variables.
- `doctor` checks that `az` is on `PATH`, that `az account show` reports a signed-in account and that
  `connectionData` accepts the token, with "run `az login`" as the fix line.
- Your settings → Integrations offers "Azure CLI sign-in" as a token source. Nothing is stored, and a PAT already
  stored for the organization is left alone.
- In a run whose repository's connection is `az_cli`, the runner denies Claude the `az` commands that reach Azure
  DevOps or print a token (D13). This is best effort, and Codex has no deny rules.

## Objective

Some organizations restrict or forbid personal access tokens, and Microsoft recommends Microsoft Entra tokens for
automation. After A8, every Azure DevOps call of agentflow needs a PAT (`keychain`, `env:NAME` or `file`), and
`doctor` can name the policy that refuses one (D16 of the proposal) but offers no way around it.

After A9, a developer who is signed in to the Azure CLI (`az login`) sets `token: az_cli` on a connection, and every
flow of A3–A8 (the PR, CI, the merge, `sync-prs`, the work item intake and claim, the Backlog sync and import, the
finding work items, `doctor`, the Integrations panel) runs with a short-lived Entra token from `az`, with no PAT.

Who it is for: a developer in an organization whose policy forbids PATs, or who prefers not to create one.

Success: with a fake `az` on `PATH`, a connection with `token: az_cli` passes `doctor` and runs the A3–A7 flows on the
fake server; an expired token is fetched again; the sentinel token is never in a file, argv, an event or the
environment of an agent or a gate; `doctor` says "run `az login`" when `az` is signed out.

## Assumptions

1. `az account get-access-token --resource 499b84ac-1321-427f-aa17-267ca6975798 --output json` prints one JSON object
   with `accessToken` (a JWT: three base64url parts joined by `.`), `tokenType` (`Bearer`) and, in current `az`
   versions, `expires_on` (a POSIX timestamp in seconds). Older `az` prints only `expiresOn`, a local time with no
   zone, which this slice never reads (D3).
2. Azure DevOps accepts that token as `Authorization: Bearer <token>` on its REST API and on Azure Repos' git HTTPS
   endpoint (`http.<url>.extraheader`), with the same permissions as the signed-in account.
3. `az` uses the signed-in account's current tenant (D1). Choosing the tenant is `az`'s job (`az login --tenant`,
   `az account set`).
4. `az account show` exits 0 when an account is signed in and non-zero when it is not; `--output none` prints nothing
   on success.
5. A single `az` call takes about a second, sometimes several (a refresh of its own cache), so it is bounded at 30
   seconds and never run per request (D2).
6. Nothing outside agentflow's own token code needs to know whether a token is a PAT or an Entra token: every caller
   already gets a `str` from `ado_auth.token(conn)` and hands it to `ado_http` or `git_auth` with the connection.

## Design

### 1. The source (`integrations.py`, `config.py`; proposal §2)

- `integrations._TOKEN_SOURCES` becomes `("keychain", "file", "az_cli")`. `parse_connections`' message for a bad
  `token` becomes "must be keychain, file, az_cli, or env:NAME with NAME in capitals, digits and _".
- `integrations.AZ_CLI = "az_cli"` is the one name every module compares with (no other module spells the string).
- `validate` (`config.py`, beside `keychain_tool`): `az_tool(conns)` adds a **warning** (D9) at
  `azure_devops.connections[<i>].token` for each `az_cli` connection when `shutil.which("az")` finds nothing:
  "token: az_cli needs the Azure CLI (`az`) on PATH, and it is missing; install it, or use keychain, file or
  env:NAME". It runs no program, so `validate` stays offline.
- `pat_values` and `pat_shaped` are unchanged: `az_cli` is a source name, never a value.

### 2. Getting the token (`ado_auth.py`; D1–D4, D6–D8)

`token(conn)` gains one branch: `source == "az_cli"` returns `_az_token(conn)`. The other sources are unchanged.

- **The command.** `[<absolute path of az>, "account", "get-access-token", "--resource", AZ_RESOURCE, "--output",
  "json"]`, `AZ_RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"`. `az` is found with `shutil.which` and must be an
  absolute path (as `_find` does for the keychain tools). `stdin` is `DEVNULL`; `stdout` and `stderr` are captured;
  the timeout is `AZ_TIMEOUT_S = 30`. No `--tenant`, `--subscription` or other value from config is passed (D1).
- **Its environment** (D7) is built from scratch: `PATH` and `HOME`, plus these only when set in the runner's
  environment: `AZURE_CONFIG_DIR`, `AZURE_EXTENSION_DIR`, `HTTPS_PROXY`, `HTTP_PROXY`, `NO_PROXY` (and their lower-case
  forms), `REQUESTS_CA_BUNDLE`, `LANG`, `LC_ALL`, `TMPDIR`. No `AGENTFLOW_*` or token variable reaches it.
- **Its output.** `stderr` is never read into a message, an event or a log. `stdout` is at most `AZ_STDOUT_MAX =
  65536` bytes, UTF-8, one JSON object (parsed with the `RecursionError` guard). `parse_az(raw: bytes) -> AzToken | None`
  (pure; `None` for any other shape) checks:
  - `accessToken` is a `str` of at most `AZ_TOKEN_MAX = 16384` characters matching `_JWT =
    [A-Za-z0-9_-]{1,8192}\.[A-Za-z0-9_-]{1,8192}\.[A-Za-z0-9_-]{1,8192}` (ASCII only, so nothing in it can break a
    header or a git config value);
  - `tokenType`, when present, is exactly `Bearer`;
  - `expires_on` is an `int` (not a `bool`) or a string of 1 to 12 ASCII digits, read as POSIX seconds; any other
    value, or none, gives `expires_on = None` (D3). `expiresOn` is never read.
  For `None`, `_az_token` raises `AdoAuthError("az_reply")`. Nothing of the reply other than the token and the number is kept.
- **Errors** (new `AdoAuthError` kinds, each message naming the organization and "the Azure CLI sign-in", never a
  value, and each carrying its fix in the message too, so a stop's text says what to do, D4):
  - `no_az`: `az` is not on `PATH` (or not absolute). Fix: "Install the Azure CLI (`az`) so it is on PATH, or set the
    connection for <org> to keychain, file or env:NAME."
  - `az_failed`: `az` exited non-zero, timed out or could not start. Fix: "Run `az login` (add
    `--allow-no-subscriptions` for an account with no Azure subscription, and `--tenant <the organization's tenant>`
    when you belong to several), then try again."
  - `az_reply`: the reply is not the object above. Fix: "Update the Azure CLI (`az upgrade`), then run `az login`."
  - `az_source`: `store` was asked to save a PAT for an `az_cli` connection. Fix: "The connection for <org> signs in
    with the Azure CLI; nothing is stored. Change its token source to save a PAT."
- **`AzToken`** is a frozen dataclass `(token: str = field(repr=False), expires_on: int | None)`, so no `repr`, log or
  traceback shows the token.

**Reuse in memory (D2, D3, D8).** `ado_auth` keeps one module-level `dict[tuple[str, str], AzToken]` keyed by the
connection's `(origin, org)`, under one `threading.Lock` (the dashboard serves requests on threads; the lock is held
while `az` runs, so two threads never start two `az` for one organization).

- `_az_token(conn)` returns the kept token while `expires_on - AZ_EARLY_S > time.time()` (`AZ_EARLY_S = 300`);
  otherwise it runs `az`, keeps the new token when its `expires_on` is not `None`, and returns it. A token with
  `expires_on = None` is returned once and never kept (D3).
- `drop_cached(conn, token)` removes the kept token of `(origin, org)` only when it equals `token` (so a call that
  failed with an old token never drops a newer one). `ado_http` calls it on a 401 or 403 (section 3). Nothing retries
  the failed request (D2): the caller sees the error as today, and the next call fetches a new token.
- The dictionary is the only place the token lives beyond one call. It is never pickled, written, logged or put in
  an event, and it dies with the process. A `run`, `queue`, `sync-prs` or dashboard process each has its own.
- `forget(conn, remaining)` returns `False` for an `az_cli` connection and touches nothing (D5); it also drops the
  kept token.

`git_env(conn, token, index)` gives `GIT_CONFIG_VALUE_<index> = "Authorization: Bearer <token>"` for an `az_cli`
connection and the `Basic` value as today for every other source. The key and the scope are unchanged.

### 3. The header and redaction (`ado_http.py`, `git_auth.py`, `doctor.py`; proposal §5)

- `_call` builds `Authorization: Bearer <token>` when `conn.token == integrations.AZ_CLI`, else `Basic
  base64(":" + token)` as today. Every other rule of the client (fixed origin, no redirects, TLS, limits, the test
  seam) is unchanged.
- `_forms(token)` already holds the raw token, which is all a Bearer header carries; it is unchanged.
- On a 401 or 403 (`auth` or `policy`) for an `az_cli` connection, `_call` calls `ado_auth.drop_cached(conn, token)`
  before it raises (a function-level import: both modules load only with Azure on).
- `git_auth.redact` also scrubs `GIT_CONFIG_VALUE_<n>` values that start with `Authorization: Bearer ` (the raw
  token after the prefix), as it does the `Basic` form.
- `doctor._scrubbed` already removes the raw token; it is unchanged.

### 4. Git (`git_auth.py`; proposal §6)

`env_for(repo)` is unchanged apart from what `ado_auth.git_env` returns: with `git_auth: pat` and `token: az_cli`,
one runner-owned git subprocess gets the Bearer header through `GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_<n>` and
`GIT_CONFIG_VALUE_<n>`, scoped to the organization's URL, never in argv or `.git/config`. A git call that fails with
the token does not drop it (git's exit says nothing reliable about why); a token near its expiry is fetched again at
the next call anyway. `git_auth: credential_manager` with `token: az_cli` is allowed: REST calls use the Entra token
and git uses Git Credential Manager, as today.

### 5. What a failure does in a run (D4)

An `AdoAuthError` is a `HostError`, and every caller already maps it: a forge call (`forge_azure.py`, `git_auth`)
stops the run `blocked` with the error's text, which for the `az_*` kinds says "run `az login`"; the person signs in
and runs `agentflow retry` or `resume`. A tracker call (`tracker_azure.py`, `claims_boards.py`) records an event and
never stops the run, as today. No new stop kind, hold or event is added.

### 6. Keeping it from agents and gates (proposal §6 "Keeping it from agents and gates")

- The token never enters an environment: it is a Python string handed to `urllib` as a header or to one git
  subprocess as `GIT_CONFIG_VALUE_<n>`. `run_env.TOKEN_FLOOR` and `TOKEN_PREFIX` keep dropping every Azure token
  variable; nothing is added to them because A9 adds no variable.
- An agent's `HOME` still holds `az`'s own sign-in cache, so an agent with a shell could run `az` itself. For a run
  whose repository's connection is `az_cli`, the runner therefore adds to the Claude deny rules `Bash(az account
  get-access-token*)`, `Bash(az rest*)`, `Bash(az devops*)`, `Bash(az repos*)`, `Bash(az boards*)` and
  `Bash(az pipelines*)` (D13, contract C8). Other `az` commands stay allowed, so a project's own Bicep or deployment
  work still runs. The rules are best effort: a script or a wrapper can still call `az`, and Codex has no deny rules.
  The playbook says so.

### 7. Doctor (proposal §8; D1, D3, D10)

For an `az_cli` connection, `_ado_checks` replaces the `ado token` row with these rows, in order; a failed row skips
the rows after it, as today:

| Row | How | Fail / warn |
|---|---|---|
| `ado connection` | as today; the detail says `token from the Azure CLI sign-in (az_cli)` | as today |
| `ado az` | `az` on `PATH` (absolute), then `az account show --output none` with section 2's environment and timeout; its output is never read | fail `az is not on PATH` (fix: install the Azure CLI), or fail `az is not signed in` (fix: "run `az login`", adding `--allow-no-subscriptions` for an account with no Azure subscription) |
| `ado token` | `ado_auth.token(conn)` (the `az account get-access-token` call) | fail with the `AdoAuthError`'s text and fix; **warn** (ok to go on) when the reply had no usable `expires_on`: "az prints no expires_on, so the token is fetched again for every call; update the Azure CLI (`az upgrade`)" (D3) |
| `ado token valid` | `GET _apis/connectionData`, as today | for `az_cli`, an `auth` refusal's fix is "the signed-in account cannot use organization <org>: run `az login --tenant <the organization's tenant>` or `az account set`, or ask an administrator to add your account" (D1) |
| `ado scopes` | the same read-only probes | for `az_cli`, the detail names the account, not a PAT scope: "the signed-in account may not use <scope>", fix "ask a project administrator for access to <scope> in <project>" |
| `ado git auth` | as today, with the Bearer header for `git_auth: pat` | for `az_cli` with `git_auth: pat`, fix "run `az login`, and check that your account can read the repository" |

`doctor` learns whether `expires_on` was usable from `ado_auth.last_expiry_known(conn) -> bool | None` (whether the
last fetch for the connection had one; `None` before any fetch), so it runs `az` once for the row. A `policy` refusal
keeps today's row text. The rows for Boards, CI, merge method, claims and finding type are unchanged.

`doctor._source_label` names `az_cli` as `az_cli`.

### 8. The Integrations panel (`integrations_view.py`, `user_settings.js`; D5, D11)

- The connection row's token field (a free text input today) gets a `<datalist>` offering `keychain`, `file` and
  `az_cli` (shown as "Azure CLI sign-in"), and its placeholder becomes "keychain, file, az_cli or env:NAME". The
  connection is saved with the page's normal user-file save: no PAT field, no Test gate (D5).
- For a saved row whose `token` is `az_cli`, the PAT input and "Save token" are not drawn; "Test" and "Remove"
  stay. The row's line reads "Azure CLI sign-in; nothing is stored" (plus "last checked …" from the log as today).
- `azure_test` with no `pat` for an `az_cli` connection runs `ado_auth.token` (so `az`) and the checks on the server,
  and logs `ado_connection_tested` as today. With a `pat` for an `az_cli` connection it answers `400` with
  `AZ_NO_PAT = "this connection signs in with the Azure CLI; it takes no PAT"`, before any request (a PAT would
  otherwise be sent as a Bearer token).
- `azure_token` for an `az_cli` connection answers `409` with the `az_source` fix, before any request; nothing is
  stored and no `ado_token_replaced` line is written.
- `azure_remove` for an `az_cli` connection removes it from the user file and forgets nothing
  (`token_forgotten: false`, no `error`). A PAT stored earlier for the organization stays where it is (D5); the
  playbook says how to delete it by hand.
- `user_status` serves the row's `token` value as today; the browser decides what to draw from it.

### 9. Docs, changelog, version

- Playbook §14's `azure_devops.connections` line names `az_cli` ("a Microsoft Entra token from the Azure CLI
  sign-in, never stored"); §19 "Azure DevOps" gains a part "Organizations that restrict PATs: `token: az_cli`"
  (`az login`, the tenant, `--allow-no-subscriptions`, the expiry and `az upgrade`, `git_auth: pat` with Bearer, what
  a lapsed sign-in does to a run, how to delete a PAT left in the keychain or file); §12 gains one troubleshooting
  entry ("run `az login`").
- `docs/feature-map.md`: the Azure DevOps connections entry names the new source (no new id).
- `CLAUDE.md` and `ARCHITECTURES.md`: one sentence each on A9 in the Azure DevOps paragraph.
- `docs/specs/agentflow-azure-devops-proposal.md`: the A9 Rollout row gets "(shipped, <version>)", and the Rollout
  text "fetched per call batch" is read as D2's in-memory reuse.
- `CHANGELOG.md` `Added` line; version bump to the next minor past `main` (3.71 when `main` is at 3.70), in
  `pyproject.toml` and `pack.ENGINE_VERSION`.
- No engine prompt changes, so no `pack_fix.py` `Retired` entry.

## Contracts

### Contracts this module provides

```python
# C1 — integrations.py (pure)
AZ_CLI = "az_cli"                                      # the one spelling; every other module compares with it
_TOKEN_SOURCES = ("keychain", "file", AZ_CLI)          # parse_connections accepts token: az_cli
# Connection.token: "keychain" | "file" | "az_cli" | "env:NAME" (the field, its type and Connection's shape are unchanged)
# parse_connections' bad-token message: "must be keychain, file, az_cli, or env:NAME with NAME in capitals, digits and _"
# config_edit's connections field refuses through parse_connections, so it accepts az_cli with no change of its own

# C2 — ado_auth.py
AZ_RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"
AZ_TIMEOUT_S = 30
AZ_STDOUT_MAX = 65536
AZ_TOKEN_MAX = 16384
AZ_EARLY_S = 300
AZ_ENV_NAMES: tuple[str, ...]                          # section 2's allow list (D7), PATH and HOME first

@dataclass(frozen=True)
class AzToken:
    token: str = field(repr=False)                     # matches _JWT; ASCII only
    expires_on: int | None                             # POSIX seconds, or None when az gave no usable expires_on

def parse_az(raw: bytes) -> AzToken | None: ...        # pure; None for any other shape (the caller raises az_reply)
def token(conn: Connection) -> str: ...                # + the az_cli branch: the kept token, else one `az` run (D2, D3)
def drop_cached(conn: Connection, token: str) -> None: ...  # drops (origin, org)'s kept token only when it equals `token`
def last_expiry_known(conn: Connection) -> bool | None: ... # the last successful az fetch for (origin, org) had a usable
                                                       # expires_on; None before one (a failed fetch changes nothing)
def az_signed_in(conn: Connection) -> bool: ...        # `az account show --output none`, section 2's env, timeout and
                                                       # stdin; True on exit 0; False on a non-zero exit, a timeout or a
                                                       # start failure; AdoAuthError("no_az") when az is not found;
                                                       # never reads stdout or stderr; keeps nothing
def store(conn: Connection, pat: str) -> None: ...     # az_cli: AdoAuthError("az_source") after the PAT shape check
                                                       # (a bad PAT is still `malformed`), as env_source is; no process runs
def forget(conn: Connection, remaining: Sequence[Connection]) -> bool: ...  # az_cli: drops the kept token, returns
                                                       # False, runs no tool and touches no file
def git_env(conn: Connection, token: str, index: int = 0) -> dict[str, str]: ...
                                                       # same three keys; az_cli: VALUE is "Authorization: Bearer <token>"

# _source(conn) gains ("az_cli", "the Azure CLI sign-in"), so every message reads
#   "Azure DevOps token for organization <org> (the Azure CLI sign-in): <reason>."
# AdoAuthError kinds gain (the class, its `kind` and `fix` attributes are unchanged; the docstring lists them):
_REASONS_ADDED = {
    "no_az": "the Azure CLI (`az`) is not on PATH",
    "az_failed": "the Azure CLI could not give a token",
    "az_reply": "the Azure CLI's reply is not a token agentflow can use",
    "az_source": "a connection that signs in with the Azure CLI stores no token",
}
# each kind's `fix` is section 2's text for it, with <org> = conn.org; neither text ever holds a value from az

# C3 — ado_http.py (no signature changes)
# _call(conn, token, ...): headers["Authorization"] = f"Bearer {token}" when conn.token == integrations.AZ_CLI,
#   else f"Basic {base64(':' + token)}" as today. A 429 retry reuses the same header.
# On a 401 or 403 (the `auth` or `policy` AdoError, from _status_error) with conn.token == AZ_CLI, _call calls
#   ado_auth.drop_cached(conn, token) and then raises the same AdoError (kind, status and message unchanged).
# KINDS, MESSAGES, _forms and redact are unchanged.

# C4 — git_auth.py
_BEARER = "Authorization: Bearer "
# redact(text, env): for each GIT_CONFIG_VALUE_<n> value that starts with _BEARER, the rest of the value (the raw
#   token) is scrubbed with ado_http.redact(text, token); the _BASIC values are scrubbed as today. Signature unchanged.
# env_for(repo): unchanged; it returns what ado_auth.git_env gives.

# C5 — config.py validate
def az_tool(self, conns: list[Connection]) -> None: ...  # called beside keychain_tool with the same user connections
# self.add("warning", f"azure_devops.connections[{conn.index}].token",   # not fixable
#   "token: az_cli needs the Azure CLI (`az`) on PATH, and it is missing; install it, or use keychain, file or env:NAME")
#   for each az_cli connection, when shutil.which("az") is None. It runs no program (D9).

# C6 — integrations_view.py (routes, bodies and reply shapes unchanged; error body stays {"error": <fixed text>})
AZ_NO_PAT = "this connection signs in with the Azure CLI; it takes no PAT"
# POST /api/user-config/azure/test {"url", "pat"?}: the order of refusals is _lookup (400 URL_REFUSED /
#   USER_FILE_UNREADABLE), BAD_PAT (400), then, when `pat` is sent and the user's connection is az_cli,
#   400 {"error": AZ_NO_PAT}, then NO_CONNECTION (400); all before any process or request.
#   With no `pat` on an az_cli connection: ado_auth.token(conn); an AdoAuthError gives
#   200 {"ok": false, "checks": [{"name": "ado token", "status": "fail", "detail": str(exc), "fix": exc.fix}]} as today;
#   else _rows(conn, token) (with C7's az_cli wording) and 200 {"ok", "checks"}, logging ado_connection_tested as today.
#   Test draws no `ado az` row and no expiry warning (those are doctor's).
# POST /api/user-config/azure/token {"url", "pat"}: after NO_CONNECTION and BAD_PAT, an az_cli connection answers
#   409 {"error": <az_source fix>} (ado_auth.store raises it, as for env:NAME), before any request; nothing is stored
#   and no ado_token_replaced line is written.
# POST /api/user-config/azure/remove {"base_sha256", "url", "confirm"}: for az_cli, forget returns False, so the
#   answer is the save's answer plus "token_forgotten": false, with no "error" key and no ado_token_removed line.
# user_status / ConnectionStatus: unchanged keys; "token" is "az_cli" for such a connection, and "stored" keeps its
#   meaning (the organization's newest token log line), which the browser does not draw for an az_cli row.

# C7 — doctor.py
def _ado_refusal(name: str, exc: BaseException, scope: str = "", az: bool = False) -> Check: ...
#   az=True rewords the `auth` rows only (section 7's table); `policy` and the warn row keep today's text.
#   ado_valid_row and ado_scope_rows (signatures unchanged) pass az=conn.token == integrations.AZ_CLI, so the
#   dashboard's Test, which calls them, shows the same wording.
def _source_label(conn: Connection) -> str: ...        # also names "az_cli"
# _ado_checks for an az_cli connection, rows in order (a fail skips the rest, as today):
#   Check("ado connection", "ok", f"{where}, token from the Azure CLI sign-in (az_cli), git auth {conn.git_auth}")
#   Check("ado az", "fail", "az is not on PATH", <no_az fix>)               # az_signed_in raised no_az
#   Check("ado az", "fail", "az is not signed in", "run `az login` (add --allow-no-subscriptions for an account with no Azure subscription)")
#   Check("ado az", "ok", "az is signed in")
#   Check("ado token", "fail", str(exc), exc.fix)                          # as today
#   Check("ado token", "warn", "az prints no expires_on, so the token is fetched again for every call",
#         "update the Azure CLI (`az upgrade`)")                           # last_expiry_known(conn) is False; not a stop
#   Check("ado token", "ok", "fetched from the Azure CLI sign-in")
#   then `ado token valid`, `ado scopes`, `ado git auth` and the later rows as today, with section 7's az_cli fixes.
# _git_auth_row: for az_cli with git_auth: pat, fix "run `az login`, and check that your account can read the repository".
```

```python
# C8 — agents.py (D13; the one change outside the token code)
# AZ_RUNNER_ONLY_DENY = ("Bash(az account get-access-token*)", "Bash(az rest*)", "Bash(az devops*)",
#                        "Bash(az repos*)", "Bash(az boards*)", "Bash(az pipelines*)")   # fixed, not configurable
# The agent call gains one field, `deny_az: bool` (default False), set by the caller that builds the call from the
# run's repository: True when integrations_run.connection_for(...) finds a connection whose token is AZ_CLI (a
# repository on GitHub, on a PAT source, or with Azure off sets False, and its argv is byte-identical to today's).
# Where `deny` is assembled (the line that adds RUNNER_ONLY_DENY), `deny_az` adds AZ_RUNNER_ONLY_DENY after it.
# Claude only: the Codex argv has no deny rules and is unchanged. No other `az` pattern is denied, and the rules
# never name a value. The field is a boolean computed per call from the run's origin and the user file, so a
# connection switched to or from az_cli takes effect at the next call.
```

No event, route, state field, stop kind or config key is added, and no existing signature changes apart from
`_ado_refusal`'s new keyword (default `False`, so its callers stay valid) and the agent call's new `deny_az` field
(default `False`); `token`'s value set widens.

### Contracts this module needs

- A2's `ado_auth.token`/`store`/`forget`/`git_env`/`AdoAuthError`/`_find`/`_source`, `ado_http._call`/`_forms`/
  `redact`/`AdoError`, `integrations.Connection`/`parse_connections`, `run_env.TOKEN_FLOOR`/`TOKEN_PREFIX`,
  `doctor._ado_checks`/`ado_valid_row`/`ado_scope_rows`/`_git_auth_row`/`_ado_refusal`/`_source_label`,
  `integrations_view.azure_test`/`azure_token`/`azure_remove`/`user_status`, `config_edit`'s connections field.
- A3's `git_auth.env_for`/`redact`; the `HostError` mapping of `forge_azure.py` (stop `blocked`) and
  `tracker_azure.py`/`claims_boards.py` (an event).
- `fake_ado.FakeAdo` (its `auth` header check), `fake_ado.leaks`.

## Commands

```bash
# While working (the files a task touched)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ado_auth.py agentflow/tests/test_ado_http.py agentflow/tests/test_git_auth.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor.py agentflow/tests/test_integrations.py agentflow/tests/test_integrations_view.py agentflow/tests/test_dashboard_js.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py agentflow/tests/test_config_edit.py agentflow/tests/test_forge_azure.py agentflow/tests/test_tracker_azure.py --import-mode=prepend -q
uvx ruff@0.17.4 check .

# Before the PR
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_feature_map.py agentflow/tests/test_invariants.py --import-mode=prepend -q
bin/agentflow validate
```

(The plan names the exact existing test files; the names above stand for wherever the token code, the client, git
auth, doctor, the integrations routes, the dashboard JS and the Azure flows are tested today.)

## Project structure

```
agentflow/integrations.py          → C1
agentflow/ado_auth.py              → C2, section 2
agentflow/ado_http.py              → C3, section 3
agentflow/git_auth.py              → C4, section 4
agentflow/config.py                → C5
agentflow/integrations_view.py     → C6, section 8
agentflow/dashboard_ui/user_settings.js → section 8
agentflow/doctor.py                → C7, section 7
agentflow/agents.py                → C8, section 6 (a security-overlay path), and the caller that builds the agent call
agentflow/tests/bin/az             → the fake `az` (new; scripted by an env variable that names a JSON script file)
agentflow/tests/fake_ado.py        → accepts `Bearer <sentinel JWT>`; can refuse one token with a 401
agentflow/tests/test_*.py          → see Testing strategy
CHANGELOG.md, pyproject.toml, agentflow/pack.py, CLAUDE.md, ARCHITECTURES.md, docs/agentflow-playbook.md,
docs/feature-map.md, docs/specs/agentflow-azure-devops-proposal.md
```

## Testing strategy

No test calls Azure, Microsoft Entra or a real `az`. Every Azure test uses `fake_ado.FakeAdo` with the
`AGENTFLOW_ADO_BASE` seam; every `az` call reaches `tests/bin/az`, a scripted stand-in like `tests/bin/gh`.

- **`tests/bin/az`**: answers `account show --output none` (exit 0 or 1) and `account get-access-token --resource
  <AZ_RESOURCE> --output json` from a script (the reply's JSON, an exit code, a sleep), logs each argv to a file, and
  refuses any other argv. `fake_ado.AZ_SENTINEL` is a JWT-shaped sentinel (three base64url parts) distinct from the
  PAT sentinel; a second sentinel stands for the refreshed token.
- **`test_ado_auth.py`**: `parse_az` over a table (good reply; no `expires_on`; `expires_on` as a `bool`, a float, a
  negative or a 13-digit string; `expiresOn` only; `tokenType` not `Bearer`; a token with `+`, `/`, `=`, a space, a
  newline or non-ASCII; two or four parts; an empty part; 16 385 characters; a reply over 64 KiB; not JSON; nested
  past the depth guard; a list): only the good shapes give an `AzToken`, and `repr` never shows the token. `token`
  with `az_cli`: reused while fresh (one `az` call for many `token` calls); fetched again at `expires_on - 300`
  (a frozen clock); not kept without `expires_on`; `drop_cached` with the kept token drops it, with an older one does
  not; `az` missing, relative on `PATH`, non-zero, timing out → `no_az`/`az_failed`, each message and fix naming the
  organization and never a value; argv is exactly section 2's (no tenant, no secret); the environment holds only the
  allow-listed names; `store` → `az_source` with no process run; `forget` → `False`; `git_env` → the Bearer value.
  Two threads asking at once run `az` once.
- **`test_ado_http.py`**: an `az_cli` connection sends `Authorization: Bearer <sentinel>`, a PAT one `Basic` as
  before (byte-identical); a 401 and a 403 drop the kept token and the next call runs `az` again; no request is
  retried; a reply that echoes the token is redacted.
- **`test_git_auth.py`**: `env_for` with `git_auth: pat` and `az_cli` gives the three variables with the Bearer value
  and the organization's scope; `redact` scrubs the Bearer token from git output.
- **`test_integrations.py`/`test_config.py`**: `token: az_cli` parses; the new message for a bad source; `validate`
  warns (not errors) when `az` is not on `PATH` and says nothing when it is; no check with Azure off.
- **`test_config_edit.py`**: saving a connection with `token: az_cli` through the user save writes exactly that value
  and nothing else.
- **`test_doctor.py`**: the `ado az` row (missing, signed out with the "run `az login`" fix, signed in); the
  `ado token` warn when `expires_on` is missing; `ado token valid` refused with the tenant fix line; `ado scopes`
  account wording; `ado git auth` with the Bearer header; with `az` signed out no request reaches the fake server; one
  `get-access-token` call for the whole doctor run.
- **`test_integrations_view.py`**: `azure_test` for an `az_cli` connection runs `az` and the checks and logs
  `ado_connection_tested`; with a `pat` → `400 AZ_NO_PAT` and no request; `azure_token` → `409`, nothing stored, no
  `ado_token_replaced`; `azure_remove` keeps a PAT stored for the organization (`token_forgotten: false`).
- **`test_agents.py` (and the test of the caller that builds the call)**: with `deny_az` the Claude argv's
  `--settings` deny list holds the six `az` rules after `Bash(gh *)`; without it the argv is byte-identical to
  today's; a run on a repository whose connection is `az_cli` sets it, and one on a PAT source, GitHub or Azure off
  does not; the Codex argv is unchanged either way.
- **`test_dashboard_js.py`**: the token datalist offers `az_cli` as "Azure CLI sign-in"; an `az_cli` row draws no PAT
  input and no "Save token" but keeps "Test" and "Remove"; its line reads "Azure CLI sign-in; nothing is stored";
  labels set as text (the `innerHTML` scan passes).
- **The A3–A7 flows (fake server, fake `az`)**: the existing Azure Repos feature-run test (draft PR, CI, ready, the
  merge), the Boards intake and claim test and the Backlog sync/import test each run once more with `token: az_cli`
  and `git_auth: pat`, and give the same event sequence as with a PAT, apart from host-specific fields. One run spans
  an expiry (the frozen clock moves past `expires_on - 300`): `az` runs again and the later requests carry the second
  sentinel. A run whose `az` goes signed out mid-run stops `blocked` with "run `az login`" on a forge call and
  records an event on a tracker call.
- **Secrets**: after each `az_cli` test, `fake_ado.leaks` (extended with both JWT sentinels) over the run dir, the
  state dir, `integrations.log`, every captured argv (the fake `gh`, the fake `az` and git) and the env given to
  agents and gates finds no sentinel.
- **Unchanged**: explain golden files byte-identical; with every connection on a PAT source, the PAT tests pass
  unchanged.

## Boundaries

- **Always:** the runner is the only one that runs `az` and the only writer to Azure; the token is read from `az`'s
  stdout and kept in memory only; every Azure call goes through `ado_http`; a tracker failure is an event, never a
  stop; GitHub and PAT behaviour are unchanged; plan and review with `security-and-hardening` and the
  `security-auditor` agent (`ado_*.py` and `git_auth.py` are token code, and the work runs an external program for a
  credential).
- **Also always:** a run on an `az_cli` repository denies Claude the six `az` rules of C8 (best effort; the playbook
  says Codex has none and a script can still call `az`).
- **Ask first:** passing any config value to `az` (a tenant, a subscription); keeping the token anywhere but process
  memory; retrying a failed request with a new token; a new config key, event or stop kind; any change to the engine
  floor.
- **Never:** write the token to a file, an event, a log, a prompt, argv or `.git/config`; read `az`'s `stderr` into a
  message; run `az login` or any sign-in flow from agentflow; delete a stored PAT without the person asking; let an
  agent or a gate get the token from agentflow.

## Success criteria

- [ ] With a fake `az` on `PATH`, a connection with `token: az_cli` passes `doctor` and runs the A3–A7 flows on the
      fake server, with `Authorization: Bearer` on every request and through git with `git_auth: pat`.
- [ ] A token is reused until 5 minutes before `expires_on`, fetched again after it or after a 401/403, and never
      kept without `expires_on`.
- [ ] The sentinel token is in no file, argv, event, log or agent or gate env after any test.
- [ ] `doctor` says "run `az login`" when `az` is signed out, names install when it is missing, and warns to upgrade
      when `expires_on` is missing.
- [ ] A lapsed sign-in stops a run `blocked` on a forge call with "run `az login`", and is an event on a tracker call.
- [ ] The Integrations panel offers "Azure CLI sign-in", stores nothing for it, and leaves a stored PAT alone.
- [ ] A Claude session in a run on an `az_cli` repository carries the six `az` deny rules, and one on any other
      repository carries none of them.
- [ ] The widened `token` source's four obligations (the connections Settings field, `validate`,
      `test_config_edit.py`, playbook §14), version bump, `CHANGELOG.md` line; `uvx ruff@0.17.4 check .` passes.

## Out of scope (deferred)

- Service principals, managed identities, workload identity and device-code login inside agentflow: `az` handles
  sign-in (the issue's own out of scope).
- Choosing the tenant or subscription from config (D1).
- Parsing `expiresOn` from older `az` (D3).
- An automatic hold that resumes a run when `az` works again (D4).
- Retrying a request that failed with a stale token (D2).
- A "forget the stored PAT" button for a connection whose source changed (D5); the playbook says how to delete it.
- Entra tokens on Windows hosts beyond what `shutil.which("az")` finds (the engine's platforms are macOS, Linux and Windows; native Windows is experimental).

## Decisions

| # | Decision |
|---|---|
| D1 | `az_cli` uses `az`'s current account and tenant, with no config for either. When `connectionData` refuses the token, `doctor`'s fix line names `az login --tenant <the organization's tenant>` or `az account set`. (idea q1) |
| D2 | The token is kept in memory only, keyed by connection, and reused until 5 minutes before its expiry; a 401 or 403 drops it so the next call fetches a new one; a failed request is not retried; it is never written to disk. (idea q2) |
| D3 | Only `expires_on` is read. Without a usable one, the token is used once and never kept, and `doctor` warns to upgrade `az`. (idea q3) |
| D4 | A lapsed sign-in behaves like a refused PAT today: a forge call stops the run `blocked` with "run `az login`", the person retries or resumes; a tracker failure stays an event. (idea q4) |
| D5 | In the panel, an `az_cli` connection is a plain user-file save with no PAT field and no Test gate; Test runs `az` and `connectionData` on the server; a PAT already stored for the organization is left as it is, never deleted silently. (idea q5) |
| D6 | The `az` command is fixed (`--resource 499b84ac-1321-427f-aa17-267ca6975798 --output json`), found as an absolute path, bounded at 30 s, with stdin closed; its stderr is never read into any text. |
| D7 | `az` runs with an environment built from an allow list (`PATH`, `HOME`, `AZURE_CONFIG_DIR`, `AZURE_EXTENSION_DIR`, the proxy and CA variables, `LANG`, `LC_ALL`, `TMPDIR`), so no agentflow or token variable reaches it and its own sign-in and proxy setup still work. |
| D8 | The token must be a JWT of base64url parts (at most 16 384 characters, ASCII only) before it goes into a header or a git config value; `AzToken` never shows it in a `repr`. |
| D9 | `validate` warns, never errors, when `token: az_cli` is set and `az` is not on `PATH` (settled in the idea step), and runs no program. |
| D10 | `doctor` adds an `ado az` row (on `PATH`, `az account show --output none`) before `ado token`, and rewords the refusal rows for an account instead of a PAT scope; it runs `get-access-token` once. |
| D11 | A PAT is never sent as a Bearer token: `azure_test` refuses a pasted PAT and `azure_token` refuses to store one for an `az_cli` connection, both before any request. |
| D12 | No config key, event, route, state field or stop kind is added; `token`'s value set widens, and its four obligations ride on the existing `azure_devops.connections` entries. |
| D13 | In a run whose repository's connection is `az_cli`, the runner adds `Bash(az account get-access-token*)`, `Bash(az rest*)`, `Bash(az devops*)`, `Bash(az repos*)`, `Bash(az boards*)` and `Bash(az pipelines*)` to the Claude deny rules (after `RUNNER_ONLY_DENY`); other `az` commands stay allowed. The rules are best effort (a script or a wrapper can still call `az`) and Codex has none; the playbook says so. The run's connection reaches the agent call as a boolean `deny_az` (C8). Rejected: denying `Bash(az *)` (breaks a project's own Bicep or deployment work) and no rule (leaves the Azure proposal's "Never: let an agent call Azure DevOps" unprotected). (Q1) |

## Open Questions

None.

**Resolved (2026-12-12, grilling, each as recommended)**
- **Q1 — Deny `az` to agents in a run.** Option A: for an `az_cli` repository's runs, deny the six `az` rules that reach
  Azure DevOps or print a token, and leave other `az` commands allowed; best effort, Codex has no deny rules (D13,
  section 6, contract C8, the Boundaries, the testing strategy and the success criteria).

**Resolved (2026-12-12, API review)**
- Checked C1–C7 against the code they extend (`integrations.Connection`/`parse_connections`, `ado_auth._source`/
  `_REASONS`/`store`/`forget`/`git_env`, `ado_http._call`/`_status_error`, `git_auth.redact`, `config`'s validator
  `add`, `integrations_view`'s three Azure routes and `user_status`, `doctor.Check`/`_ado_refusal`/`_ado_checks`) and
  the reused conventions (the routes' `{"error": <fixed text>}` body, their status codes and refusal order, `Check`
  rows). No other spec needs anything from issue-163. No new question: the contracts were made exact in place (the
  `_source` label and the four reasons, the refusal order of `azure_test` and `azure_token`, `az_signed_in`'s results,
  `_ado_refusal`'s `az` keyword, the doctor row texts, the validate call) without changing a decision. Q1 was still open then; it is resolved above (D13, C8).

## Next step

A human approves this spec (`Status: proposed` → `approved`), then `writing-plans`. The work
touches the security overlay's paths (`ado_*.py`, `git_auth.py` and `agents.py`) and runs an external
program for a credential, so the plan adds `security-and-hardening` and the review uses the `security-auditor` agent.
