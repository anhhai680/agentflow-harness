# Spec: GitLab L6: connect GitLab from the dashboard, with its badges and merge request links — V1

Status: proposed

**Depends on:** issue-283

Module `issue-284`, from GitHub issue #284. It is slice **L6** of the approved [`agentflow-gitlab.md`](agentflow-gitlab.md)
("the GitLab spec": §1, §7, §9, D8, D12, D20, D23). The approved [`agentflow-connect-hosts.md`](agentflow-connect-hosts.md)
("connect-hosts") came later and replaces the issue's copied GitHub Enterprise panel: GitLab joins the shared Connect form.
This spec settles how that fits the code at `deacbb83`, where the line numbers come from. D1–D7 are the answers to the seven
idea questions. D8–D25 are derived from the issue, both specs and the code.

In short:

- A developer pastes a GitLab repository's address and a token, picks which path the token covers, and presses Connect.
  agentflow checks the token, stores it, saves the connection and turns the switch on. When a check fails, nothing is saved.
- Your settings → Integrations gets the GitLab and GitLab Enterprise toggles, and one line per saved connection.
- A toggle turns on by itself only when a listed connection has passed a check.
- A merge request (MR) link opens from the page, nested subgroups included. Pages about one GitLab run or repository say
  "merge request".
- The four `gitlab*` config keys become fields of Your settings. No key is added, renamed or removed.

## Objective

**The problem.** Since L5 a GitLab run works from issue to merged MR, but it can only be set up by hand: the developer edits
the user config, stores the token with a keychain command and reads `doctor` to see whether it worked. The page parks a GitLab
repository and tells the developer to edit a file.

**Who benefits:** a developer whose code is on `gitlab.com` or a self-managed GitLab.

**What "done" means:** starting from a user file with no GitLab key, one form and one paste end with a passing `doctor` on the
fake server, for each of the two switches. Its MRs open from the dashboard.

## Assumptions

1. L5 and connect-hosts H1–H3 are merged, with their contracts.
2. **Nothing here was tried on a real GitLab** (D7). See "Checks by hand".
3. Read on 2026-12-27 in GitLab's public docs:
   - `/-/user_settings/personal_access_tokens?name=…&scopes=api` opens the personal token page with both filled in;
   - on gitlab.com, group and project tokens need Premium or Ultimate; a group token needs the Owner role, and a project
     token the Maintainer or Owner role. Self-managed servers offer them with any license;
   - `GET /projects/:id` and `GET /groups/:id/projects` take a URL-encoded path. The second takes `include_subgroups` and
     `min_access_level`, and a project's reply has `permissions`.
4. The docs name the group and project token pages only by menu ("Settings > Access tokens"). Their addresses,
   `/groups/<group>/-/settings/access_tokens` and `/<project>/-/settings/access_tokens`, are an assumption. A wrong one opens
   a "not found" page and sends nothing.

## What changes

| Today | After L6 |
|---|---|
| The Connect form knows GitLab but shows a hint to edit the config | the form connects both GitLab kinds |
| `gitlab_auth.py` only reads a token | it also stores and forgets one |
| The four GitLab keys are protected and not on the page | they are fields of Your settings → Integrations |
| `GET /api/user-config` says nothing about GitLab connections | it lists them, with what the log knows |
| A parked GitLab line says "Set gitlab.enabled: true in your user config" | it points at Your settings → Integrations (GitLab spec, D23) |
| The picker's badge for a parked GitLab repository is "parked" | "needs GitLab (off)", "needs a GitLab connection", and so on |
| The run page shows an MR as plain text while GitHub is off | a link the server has checked is a link, whatever the GitHub switch says |

The `GitLab` and `GitLab Enterprise` host badges already exist and are equal in `repos.js` and `repo_context.py`. They stay.

## Contracts

### Contracts this module provides

**P1. `POST /api/user-config/connect` takes GitLab** (extends connect-hosts C3)

```
request  {"base_sha256": str, "kind": "gitlab" | "gitlab_enterprise", "hostname": str, "organizations": [str],
          "sign_in": "token" | "env", "token"?: str, "env_name"?: str, "store"?: "keychain" | "file",
          "git_auth"?: "token" | "credential_manager", "check_project"?: str}

200 {"ok": true, "connected": [str], "ready": [str], "diff": str, "notes"?: [CheckRow]}
200 {"ok": false, "checks": [CheckRow]}            nothing was saved
400 | 409 | 411 | 415 {"error": str}               nothing was saved

CheckRow = {"organization": str, "name": str, "status": "ok" | "warn" | "fail", "detail": str, "fix": str,
            "action"?: "open_token_page" | "use_file"}
```

What C3 says about the body, the refused page token (403, no body), the order, the undo and sending it twice holds unchanged.

| Field | Rule for GitLab |
|---|---|
| `hostname` | exactly `gitlab.com` for `gitlab`. For `gitlab_enterprise`, what the connection parser accepts, and not a host a GitHub Enterprise connection names (400, D13) |
| `organizations` | the connections' **paths**: 1 to 8, with no repeat ignoring case, each accepted by `integrations_gitlab.parse_connections` |
| `sign_in` | `token` or `env`; `az_cli` is a 400 |
| `token` | `gitlab_auth.TOKEN` (1 to 512 letters, digits, `_`, `-`, `.`) and no leading `-` |
| `store` | as in C3: default `keychain` where the machine has one, else `file` |
| `git_auth` | `token` (default) or `credential_manager` |
| `check_project` | **new, optional, GitLab only.** The full path the pasted address named. It must pass the parser and equal, or lie under, one of the paths, else 400. It is only used for the access check (D11) and never saved |
| `project` | refused: it is Azure DevOps's |

Each refusal is a 400 with one fixed text. Those that are new:

| Case | `error` |
|---|---|
| hostname or a path the parser refuses | `that is not a GitLab hostname and path` |
| a host a GitHub Enterprise connection names | `a GitHub Enterprise connection already uses that host; remove it first` |
| `token` | `token must be 1 to 512 letters, digits, _, - and . and must not start with -` |
| `check_project` refused by the parser, or under none of the paths | `check_project must be one of the organizations or a path under one` |
| `check_project` with another kind | `check_project is for GitLab only` |

- **`organization` in a `CheckRow`** is the connection's path, lower-cased, and `""` for a row about the token or the server.
- **`name`** is one of `gitlab token` (a variable that can't be read), `gitlab token valid`, `gitlab scopes`, `gitlab version`,
  `gitlab project`, `gitlab git auth` and `gitlab token store`. The rows come in that order: those of the request first, then
  for each path, in the request's order, its projects by name and its git row.
- A path can have several `gitlab project` rows, so the `detail` of each starts with the project's full path and `: `. The row
  that says how many repositories weren't checked is a `warn` with that name too.
- `connected` holds `hostname/path`, lower-cased. `ready` holds the sorted names of the workspace repositories the new
  connections serve: for each repository the longest matching path of the **new** list wins, and a pinned `forge.host` of
  another kind leaves it out.
- `notes` is **new and optional**: the `warn` rows of a connect that succeeded. It is left out when there are none, and is
  never sent for the other two hosts, whose replies stay as they are.
- `CheckRow`'s `action` is `open_token_page` or `use_file` for GitLab. No action value is added.
- `KIND_REFUSED` no longer names two hosts: "this version can't connect that kind of host".
- A body over 4096 bytes is still a 400. Eight very long paths can reach that limit; the developer then connects fewer at once.

**P2. Two routes for a saved connection**, in new `gitlab_view.py`

```
POST /api/user-config/gitlab/test     {"kind": str, "hostname": str, "path": str}
  200 {"ok": bool, "checks": [{"name": str, "status": "ok" | "warn" | "fail", "detail": str, "fix": str}]}
POST /api/user-config/gitlab/remove   {"base_sha256": str, "kind": str, "hostname": str, "path": str, "confirm": true}
  200 {"ok": true, "sha256": str, "restart": [str], "rescanned": bool, "token_forgotten": bool, "error"?: str}
both: 400 | 409 {"error": str}, and 411 | 415 as for the other POST routes
```

- Both read the body with `parse_body` (at most `BODY_MAX` bytes, exact types, no unknown key). `kind` names the switch.
  `hostname` is always sent, and is `gitlab.com` for `gitlab`. The connection is found by host and path, ignoring case.
- The first refusal that fits is the answer, in this order. No text repeats a request value.

| Order | Case | Answer |
|---|---|---|
| 1 | a body `parse_body` refuses | 400, its text |
| 2 | `remove` without `confirm: true` | 400 `NEEDS_CONFIRM` |
| 3 | another `kind` | 400 `kind must be gitlab or gitlab_enterprise` |
| 4 | a hostname or path the parser refuses | 400 `that is not a GitLab hostname and path` |
| 5 | `test` with that kind's switch off | 409 `GitLab is off; press Connect to check the connection`. Nothing is read |
| 6 | a user file that can't be read | 400 `USER_FILE_UNREADABLE` |
| 7 | a connection the user file doesn't list | 400 `no GitLab connection in your user config has that hostname and path` |
| 8 | `remove` of the last **valid** connection with the switch on | 409 `Turn GitLab off first, or add another connection.` |
| 9 | `remove` with a stale `base_sha256`, or a save that is refused | the user save's 409 or 400 |

  The texts of 5, 7 and 8 say `GitLab Enterprise` for that kind.
- **`test`** makes the rows of section 2 for that one connection, against the repositories it serves now. A row has no
  `organization`, and `fix` is `doctor`'s, because there is no token field to paste into (`ghe/test` does the same). `ok` is true
  when no row is `fail`. It logs one `gitlab_connection_tested` line with that `ok`. A stored token that can't be read is one
  failed `gitlab token` row with `ok: false` and no log line.
- **`remove`** works with the switch on or off. The entry leaves the file first, and then its token is forgotten.
  `token_forgotten` is false when there was none (always for `env:NAME`) and when it couldn't be removed; only then `error` holds
  the fix, and the connection is gone either way. `gitlab_token_removed` is logged only when it is true.
- Sending `test` twice only checks again. A second `remove` is a 400, because the connection is no longer listed.
- There is no `gitlab/token` route (D5).

**P3. `GET /api/user-config`: two more objects in `integrations`**

```
"gitlab":            {"enabled": bool, "connections": [GitLabConnectionStatus]}
"gitlab_enterprise": {"enabled": bool, "connections": [GitLabConnectionStatus]}

GitLabConnectionStatus = {"kind": str, "index": int, "hostname": str, "path": str, "token": str, "git_auth": str,
                          "stored": bool, "checked_at": str | null, "scopes": [str] | null, "repos": [str]}
```

- `token` is the source's name as written (`keychain`, `file`, `env:NAME`), never a token.
- Only valid entries are listed, under their position in the user file's list, with the switch on **or off** (as Azure DevOps),
  because the last connection can only be removed while the switch is off.
- `kind` repeats the object's own name, so a line can be sent to P2's routes as it is. `index` counts in that kind's list.
  `hostname` and `path` are lower-cased, and `hostname` is `gitlab.com` for `gitlab`.
- `stored`, `checked_at` and `scopes` come from `integrations.log` alone, by the rules `github_enterprise` follows: `stored` is
  true when the newest of `gitlab_token_replaced` and `gitlab_token_removed` is a replacement. `checked_at` is the time of the
  newest replacement or test, and `null` when there is none or a removal came after it. `scopes` is `["api"]`, `[]` (known to be
  missing) or `null` (not known).
- `repos` holds the sorted names of the workspace repositories the connection serves: the longest matching path wins, and a
  repository whose `forge.host` pins another kind is left out.
- Both objects are always present. With a user file that can't be read, `connections` is `[]`. The page treats a missing object as
  an older server's. The list isn't paged: a file holds at most 32 connections of a kind.

**P4. `GET /api/info`:** `integrations` gains the booleans `gitlab` and `gitlab_enterprise`, always present.

**P5. `integrations.setup` rows** (extends connect-hosts C1): a row whose `kind` is `gitlab`, `gitlab_enterprise` or `null`
gains `"projects": [str]`, the sorted full paths of its repositories as `origin` spells them, with no repeat ignoring case. Each
passes the GitLab path rule or is left out, so the list can be `[]`. Rows of other kinds don't have the field.

**P6. What other modules call**

```python
# gitlab_auth.py
def store(conn: GitLabConnection, token: str) -> None: ...     # GitLabAuthError, raised before any tool runs for the first two:
                                                               # "malformed" (not a TOKEN, or a leading "-"), "env_source" (new)
def forget(conn: GitLabConnection) -> bool: ...                # True when a stored token was removed; False for env:NAME

# gitlab_view.py: imported only for a request to P2's routes
def gitlab_post(route: str, raw: bytes, on: Switches, repos: Repos, save: Send) -> tuple[int, dict]: ...    # "test" | "remove"

# connect_gitlab.py: imported only for a GitLab request; the rows Connect and Check again share (D20)
class GitLabAdapter: ...                                       # host_connect.Adapter for both kinds
def check_rows(conns: Sequence[GitLabConnection], listed: Sequence[GitLabConnection], token: str, repos: Repos,
               check_project: str = "") -> tuple[list[tuple[str, Check]], list[str] | None]: ...

# gitlab_status.py: pure; imports neither gitlab_auth nor gitlab_http
def status(kind: str, enabled: bool, connections: object, log_lines: Sequence[dict], repos: Sequence[SetupRepo]) -> dict: ...
def turn_on_allowed(kind: str, connections: object, log_lines: Sequence[dict]) -> bool: ...

# host_setup.py
def gitlab_served(repos: Iterable[SetupRepo], conns: Sequence[GitLabConnection]) -> dict[int, list[str]]: ...
# UnknownHost gains a last field, `project: str = ""`: the full path, "" when the GitLab path rule refuses it

# integrations_view.py
def pinned_elsewhere(cfg: Config, kind: str = integrations.GHE) -> bool: ...     # `kind` is new

# config_edit_user.py: config_edit raises Refused with the text; None means the change may go on
def turn_on_problem(candidate: dict, changes: Sequence[dict]) -> str | None: ...

# git_auth.py: split out of `_gitlab_env`, which calls it
def gitlab_header(hostname: str, token: str) -> dict[str, str]: ...

# doctor_gitlab.py: the first four are today's private functions under public names, with today's rows
def valid_row(conn: GitLabConnection, token: str) -> tuple[Check, dict | None, str | None]: ...   # row, description, error kind
def scopes_row(conn: GitLabConnection, description: dict | None, kind: str | None) -> Check: ...
def project_row(conn: GitLabConnection, token: str, path: str, description: dict | None) -> Check: ...
def version_row(conn: GitLabConnection, token: str) -> Check: ...
def path_row(conn: GitLabConnection, token: str, path: str, description: dict | None) -> Check: ...  # access, no local repository
def connect_git_row(repo: Path, conn: GitLabConnection, token: str) -> Check: ...                 # reads no user file
def error_kind(row: Check) -> str | None: ...                  # the gitlab_http.KINDS member whose fixed text `detail` holds,
                                                               # also after a project's path was put in front
```

- **`check_rows`** gives `(path, Check)` pairs, with `""` for a row about the token or the server, and the scopes for the log.
  `conns` are the connections to check, and `listed` the whole list of that kind that decides which repository belongs to which.
  Its fixes are `doctor`'s; the adapter puts Connect's in their place. A check that couldn't be done is already `fail` (D9).
- **`gitlab_served`** takes connections of one kind and `SetupRepo`s whose `remote` was parsed with their hostnames, and is keyed by
  `index`. Its callers leave out what `pinned_elsewhere(cfg, kind)` names. During a Connect the new host is in no user file yet, so
  the adapter parses `origin` with it.
- **`Adapter`** gains `notes: bool`, true for GitLab only: whether a successful reply carries its `warn` rows. The adapter keeps
  `check_project` from `targets`, which also reads the user file for the hosts of GitHub Enterprise (D13).
- **`turn_on_problem`** looks only at a change that sets `github_enterprise.enabled`, `gitlab.enabled` or
  `gitlab_enterprise.enabled` to true, and returns section 4's line.
- `integrations_view.user_status` keeps its signature: `live_status` adds the two GitLab objects, as it adds `setup`.
- What `doctor` prints doesn't change, except for the fixes that follow the new parked lines (P8).

**P7. Lines in `integrations.log`**

| Event | Written when | Fields |
|---|---|---|
| `gitlab_connection_tested` | Connect's checks passed, once per path and before the preview; and after each `gitlab/test` that ran | `ok: bool`, `scopes` |
| `gitlab_token_replaced` | a connect saved a pasted token, once per path and after the save | `scopes` |
| `gitlab_token_removed` | `gitlab/remove` forgot a token | – |

Each also carries `at`, `host` (the hostname) and `org` (the path), the last two lower-cased. `scopes` is `["api"]`, `[]` or `null`,
as in P3. None holds a token, its length, a prefix or a reply's text.

**P8. The fixed lines** (`integrations.py`), used by the CLI, `doctor` and the page:

| Case | Line |
|---|---|
| off | `This repository uses GitLab (off). Turn it on in Your settings → Integrations.` |
| no connection | `GitLab is on, but no connection matches this repository. Add one in Your settings → Integrations.` |

The Enterprise lines say `GitLab Enterprise`. `doctor_integrations.gitlab_fix` goes, and the rows that
used it take `SETTINGS_FIX`, as the other hosts' do.

### What this changes in earlier contracts

| Contract | Change |
|---|---|
| GitLab spec §9 | the panel is the Connect form, and `gitlab/token` isn't built (D49, D53 there) |
| connect-hosts C1, C3 | `projects`, `check_project` and `notes` are added; nothing is removed |
| connect-hosts C2 | `UnknownHost` gains `project`, with a default |
| `host_connect.Adapter` | gains `notes`, false for the other two hosts |
| L1's `GitLabAuthError` | `kind` gains `env_source`, as issue-279 said it would |
| L1 (issue-279): "the page has no GitLab" | `test_config_edit_user.py:45` and `test_integrations_run_gitlab.py:445` asserted it and are replaced |
| `test_host_seams.py:364`, and CLAUDE.md's sentence | `connect_gitlab.py` and `gitlab_view.py` join the modules that may import `gitlab_auth` |

### Contracts this module needs

- `host_connect.connect` and its `Adapter`, `token_source`, `swap_token` and `not_stored`.
- `integrations_view.parse_body`, `append_log`, `read_log`, `BODY_MAX`, `NEEDS_CONFIRM` and `USER_FILE_UNREADABLE`.
- `dashboard._user_save_answer`, handed over as `save`: its 200 is the body of `remove`'s 200 before `token_forgotten`.
- `integrations_gitlab.parse_connections`, `match_path` and `shared_hostnames`.
- `token_store.write_file`, `save_keychain`, `remove_file` and `clear_keychain`.
- `forge_gitlab`'s `pr_url_pattern()`, which already accepts nested MR URLs on the repository's own host and project.

## Design

### 1. The Connect form for GitLab

The parts only GitLab has live in new `dashboard_ui/connect_gitlab.js`. `connect_form.js` calls them.

**Reading the address.** For GitLab the form keeps every path name, cuts the path at `/-/` and drops a final `.git`.

| Address | Paths offered | Preselected |
|---|---|---|
| `https://gitlab.com/team/backend/api.git` | `team/backend/api`, `team/backend`, `team` | `team/backend` |
| `git@gitlab.example.org:team/api.git` | `team/api`, `team` | `team` |
| `https://gitlab.com/groups/team/backend/-/issues` | `team/backend`, `team` | `team/backend` |
| `https://gitlab.com/team` | `team` | `team` |
| a row of "Repositories that need a connection" | its `projects`, its group, the groups above | its group |

- The choice is one labelled select, **"This token covers"**. A project reads "Only `team/backend/api`", and a group reads
  "`team/backend` and everything under it". The form can't tell a subgroup from a project in a short address, so "Only" never
  says "project".
- For a host agentflow doesn't know, the developer picks the kind first, as today. The path is then read by that kind's rule.
- Only `gitlab.com` itself is the GitLab kind. Another name under it (`altssh.gitlab.com`) isn't recognised as an `origin`
  either, so the form offers nothing for it.
- **Other paths on the same host** that a repository needs are offered as "Also connect …" boxes. They start **unticked**,
  because a GitLab token usually covers one group or project. A path the chosen one already covers isn't offered.

**The token.** The form shows two links (D4), each opening in a new tab:

1. "Create a personal token on `<host>` ↗": `/-/user_settings/personal_access_tokens?name=agentflow&scopes=api`.
2. "Create a token for `<path>` only ↗": the chosen path's own token page. "Only `<path>`" of an address with two or more names
   opens the project form, any other choice the group form.

One line stands above them: "The token needs the `api` scope and the Developer role. A token made for the group or project
reaches less than your personal one, so prefer it where your plan offers it."

**Replace token** opens the same form with the connection's kind, host and path fixed.

**After a connect** the "Connected" view lists `notes` under the ready repositories, and the connection's line keeps them until
the page is reloaded.

### 2. The checks

New `connect_gitlab.py` holds the adapter of both kinds. It is imported only for a GitLab request, as Azure DevOps's is. One
function gives the rows for Connect and for Check again, so the two can't disagree.

| Row | Per | Stops Connect when | Shown only (`notes`) |
|---|---|---|---|
| `gitlab token valid` | request | refused, revoked, inactive, or it couldn't be checked | it expires within 7 days |
| `gitlab scopes` | request | `api` is missing, or the scopes couldn't be read | – |
| `gitlab version` | request | never | older than 15.6, or unreadable |
| `gitlab project` | repository | it fails, or the access or role couldn't be read | – |
| `gitlab git auth` | path | `git ls-remote` fails | not tried: no repository with an HTTPS `origin` under the path |

- **A check that couldn't be done is sent as `fail`** (D9), with what happened in `detail`. The rule "a `fail` stops" then
  holds for the page and the server alike. `doctor` keeps its warnings, because there a busy server is no reason to change
  anything.
- A server too old to describe a token (`personal_access_tokens/self` answers 404) can't show the scope, so Connect stops. The
  fix says to upgrade GitLab, or to write the connection by hand (playbook §14).
- **Which repositories.** Each path is checked against the workspace repositories the new list gives it, by name, at most 10
  (`PROJECTS_MAX`). A note names how many were left out.
- **With no local repository** the access is still checked (`path_row`): `GET projects/<p>`, where `<p>` is `check_project` when
  it lies under the path, else the path itself. A 404 is followed by
  `GET groups/<p>/projects?include_subgroups=true&min_access_level=30`; one project in the reply is enough. Otherwise Connect
  stops, and the fix asks for the address of a project under the path.
- A failed `gitlab token valid` ends the list after one request. A `gitlab project` row that failed with a `network`, `tls` or
  `throttled` error (`error_kind`) ends it too, so a dead host isn't asked again for every repository. The version row never ends
  it: it is only a `warn`, and a list that ended there would save a connection whose access wasn't checked.
- `gitlab git auth` uses the pasted token through `gitlab_header`, or no header for `credential_manager`. It runs in the
  repository with prompts off, and its output is redacted.

Each failed row carries Connect's own fix:

| Failure | Fix | Button |
|---|---|---|
| token refused, revoked or inactive | Make a new token and paste it here. | `open_token_page` |
| `api` missing | Make a token with the `api` scope and paste it here. | `open_token_page` |
| project not visible | This token can't see `<project>`. Use a token that covers it, or choose a path that leaves it out. | `open_token_page` |
| role below Developer | Give the token the Developer role in `<project>`, or choose a path that leaves it out. | – |
| merge requests or issues disabled | Turn them on in `<project>`'s settings, or choose a path that leaves it out. | – |
| certificate not trusted | the platform's fix from `doctor_gitlab._tls_fix` | – |
| GitLab busy, failing or unreachable | GitLab didn't answer. Nothing was saved. Press Connect again. | – |
| git can't read `origin` | GitHub Enterprise's text: the host accepted the token but git did not (`ghe_checks.connect_fix`) | – |
| keychain refused | the store's own fix | `use_file` |

`open_token_page` opens the personal token page. A failure that isn't in the table, and every `warn` row, keeps `doctor`'s fix.

### 3. Storing and saving

The order is C3's: every check, then the `gitlab_connection_tested` line, the preview, the token, the save. A save that isn't a
200 puts back what each place held before.

- An entry with the same host and path is updated in place and keeps its spelling. A new one is appended, `hostname` first for
  Enterprise. `git_auth` is written only when it isn't `token` or the entry already has it.
- When a connection moves from one place to another (keychain to file), the token at the old place is forgotten after the save.
- `gitlab_auth.store` and `forget` use the names the readers use today: service `agentflow-gitlab`, account `<hostname>/<path>`,
  file `gitlab-<hash>.token`. They are a storage format and never change. A token stored by hand is found and replaced.
- Both empty the token cache for that connection.
- On native Windows the page offers `file` and `env:NAME` only, and a request with `store: keychain` ends as the
  `gitlab token store` row with `use_file`, with nothing saved (GitLab spec, D20).

### 4. Turning a switch on and off

- **On by the toggle** (D2): some valid listed connection of that kind has, as its newest log line, `gitlab_token_replaced`, or
  `gitlab_connection_tested` with `ok` exactly `true`. A later failed check or a removal cancels it. An `env:NAME` variable that
  is only set doesn't count. Otherwise the save is refused with today's line for GitHub Enterprise, "Connect a host first: press
  Connect in Your settings → Integrations".
- Connect passes this rule because its own check is logged before the preview.
- A connection written by hand has no log line. Its developer presses Connect once, or sets `enabled: true` in the file.
- **Off:** turning off the last of the five switches stays refused (`integrations.BOTH_OFF`).
- The rule moves from `config_edit.py` into `config_edit_user.py` as one function for the three hosts that have it. GitHub
  Enterprise's own rule doesn't change.

### 5. The connection lines

One line per entry of the file's list, as for the other hosts: `host / path`, "Serves …", where the token is kept and when it was
last checked, then **Check again** (only while the switch is on), **Replace token** (not for `env:NAME`) and **Remove**. An entry
agentflow refuses is shown with no action. `confirmRemove` learns GitLab's two "last connection" texts, so they show as a
message and not as "changed on disk".

### 6. Badges, links and wording

- `parkedBadge` gives "needs GitLab (off)", "needs GitLab Enterprise (off)", "needs a GitLab connection" and "needs a GitLab
  Enterprise connection". The Board's **Connect** link and a click on the badge open the form (`connectsByForm`).
- `hostSwitches` gains both GitLab switches.
- **Links.** The server already sends `pr_link` only for a URL that matches the repository's own host and project, while its
  switch is on. The run page shows a link when it has `pr_link`, and otherwise `pr_url` as text. It no longer looks at GitHub's
  switch, which also fixes an Azure DevOps PR shown as text while GitHub is off. A URL on another host never becomes a link.
- **Wording** (D6). One helper in `repos.js` gives the words for a repository's forge: "PR" and "pull request", or "MR" and
  "merge request" for both GitLab kinds.

| Place | On a GitLab repository |
|---|---|
| Board card link (`board.js:102`), run header (`run.js:248`) | `MR ↗` |
| Mark done, on the Board and the run page (`board.js:42`, `run.js:174`), and its toast (`core.js:221`) | "draft merge request"; "The merge request says so." |
| Run drawer (`drawer.js:39`), Files tab group heading (`files.js:10`) | "merge request" |
| New card dialog (`board.js:599`) | "marks it on GitLab and links the merge request" |

The group's key in the files reply stays `pull request`; only the heading changes. Metrics, retros, the Inbox and the command
line keep "pull request".

### 7. Settings page

All four keys are fields of **Your settings → Integrations**, in this order after GitHub Enterprise. They leave
`_PROTECTED_KEYS` and lose their `Locked` entries. A pack that sets one stays a `validate` error, and the repository's own form
never shows them.

| Key | Label | Kind and bounds | Unset shows |
|---|---|---|---|
| `gitlab.enabled` | GitLab | `bool`; on needs section 4's rule | off |
| `gitlab.connections` | GitLab connections | `records` of `path`, `token`, `git_auth`; at most 32 | "No connection yet." |
| `gitlab_enterprise.enabled` | GitLab Enterprise | `bool`; on needs section 4's rule | off |
| `gitlab_enterprise.connections` | GitLab Enterprise connections | `records` of `hostname`, `path`, `token`, `git_auth`; at most 32 | "No connection yet." |

The lists are drawn as lines, so nothing is typed in them. A saved list goes through the same parsers as `validate`
(`_CONNECTION_PARSERS`), and a refusal names the key and the reason, never the value. `validate` needs no new check: L1 already
has the shapes, the shared hostname, "needs one connection" and the keychain on Windows.

### 8. Tests

| File | Covers |
|---|---|
| `test_connect_gitlab.py` (new) | the adapter on `fake_gitlab.py`: both kinds, every row of section 2's tables, `check_project`, notes, moves, undo |
| `test_dashboard_gitlab.py` (new) | the three routes over HTTP, refusals, the last connection, the status objects, no token in any reply |
| `test_gitlab_status.py` (new) | the turn-on rule, the newest line, a hostile log line |
| `test_dashboard_js_connect_gitlab.py` (new) | the address table, the select, the links, the lines, the parked badges, MR links and words |
| `test_gitlab_auth.py` | store and forget: each source, modes, refusals; both run in CI's `windows` job |
| `test_config_edit.py` | one case per key, the toggle refusals, the last of five switches |
| existing files | the seam list, the new fixed lines, `setup` rows, `/api/info`, `doctor`'s fixes |

Every HTTP test uses a sentinel token and searches each reply, the user file, `integrations.log` and the captured output for it.

### 9. Docs and version

- Playbook §12: the parked and unknown-host rows point at Connect. §14: the four entries lose "Protected. Not on the Settings
  page", and "Storing a GitLab token by hand" becomes the way for a machine with no browser.
- `docs/feature-map.md`: the `gitlab` entry's Files, Dashboard and Code lines. Its id stays.
- `ARCHITECTURES.md` (module map), CLAUDE.md (the seam sentence), and connect-hosts C1 and C3 (the added fields).
- `CHANGELOG.md` and the next minor version past the one on `main` (`3.120` at the base commit).

## Size limits

| File | Lines now | Rule |
|---|---|---|
| `dashboard.py` | 1845 | may not grow. It needs two routes, one script name and two info keys, so the plan moves something out: the `integrations` object of `/api/info` goes to `integrations_view.py`, and the dispatch of the host routes to `gitlab_view.py`'s side |
| `config_edit.py` | 1554 | may not grow; the turn-on rule leaves it |
| `views.py` | 1361 | not touched |
| `connect_form.js`, `board.js` | 499, 899 | GitLab's parts go to `connect_gitlab.js` |
| new files | – | 500 at most |

`GHE_ROUTES` is a slice of the last three `USER_ROUTES`, so new routes go before those three or the slice is written out.

## Security

Plan and review with `security-and-hardening` and the `security-auditor` agent: this slice takes, stores and removes a token.

| Threat | Answer |
|---|---|
| A token leaks through a reply, log, diff, error or the user file | it lives in the request's variables only; fixed error texts; the sentinel tests |
| A cloned repository names a hostile host in `origin` | nothing is contacted until Connect is pressed; the button names the host; an unknown host needs its kind chosen |
| A token for one group is used for another | a connection is matched by whole path names on its exact host; the chosen path is shown and saved as chosen |
| `check_project` makes the server ask about anything | it must lie under a requested path, and goes only to the request's own host, as one quoted segment |
| A page on another site posts to a route | the page token and same-site check of every `POST` route |
| A forged log line turns a switch on | the log is the user's own file; a line counts only when host, path and shape match. The switch alone reads no token |
| An MR URL from GitLab's reply points elsewhere | the server's allow-list; otherwise text. Links are set as attributes with `noopener noreferrer`, labels as text |
| Two hosts claim one name | a host that a GitHub Enterprise connection names is refused before any request |
| GitLab is off | no GitLab client or token module loads on a full lane, `gitlab_status.py` reads no token, and `gitlab/test` answers 409 |

Pressing Connect may read the named variable, or the token its chosen place already holds, while the switch is still off. That is
connect-hosts' existing exception, and it covers nothing more here.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_connect_gitlab.py agentflow/tests/test_dashboard_gitlab.py agentflow/tests/test_gitlab_status.py agentflow/tests/test_dashboard_js_connect_gitlab.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate
```

The full suite runs in CI only.

## Project structure

```
agentflow/connect_gitlab.py                 new: the adapter, the check rows, the fixes
agentflow/gitlab_view.py                    new: gitlab/test and gitlab/remove
agentflow/gitlab_status.py                  new, pure: the status objects and the turn-on rule
agentflow/dashboard_ui/connect_gitlab.js    new: the path choice, the links, the lines
agentflow/gitlab_auth.py                    store and forget
agentflow/host_connect.py                   the adapter choice, check_project, notes
agentflow/doctor_gitlab.py, git_auth.py     the git row for an unsaved connection, the access check
agentflow/config_edit_user.py, config_keys.py, config_edit.py    the fields and the rule
agentflow/integrations.py, integrations_view.py, host_setup.py, doctor_integrations.py    lines, status, projects
```

## Code style

```python
def turn_on_allowed(kind: str, connections: object, log_lines: Sequence[dict]) -> bool:
    """Whether some valid connection of `kind` passed its latest check: its newest line is a stored token or a passing
    test. A variable that is only set does not count (D2)."""
    valid, _ = integrations_gitlab.parse_connections(kind, connections)
    return any(_passed(_newest(log_lines, conn)) for conn in valid)
```

Docstrings say what a reader can't see. An error text is a constant and holds no request value.

## Boundaries

- **Always:** store a token only after its checks passed; keep GitHub, GitHub Enterprise and Azure DevOps replies and panels
  as they are; set labels as text; run the `portability` gate and ruff.
- **Ask first:** a new config key; a route that accepts a token; a change to how a stored token is named; OAuth or device login.
- **Never:** put a token in a URL, reply, log, event or the config; load a GitLab client or token module on a full lane while
  both switches are off; edit the explain golden files or `.agentflow/**`; add a switch that turns TLS checks off.

## Success criteria

Each is a test on the fake server or a check of the page's scripts, and runs for both kinds where it can.

**Connecting**

- [ ] From a user file with no GitLab key, one connect stores the token, adds the connection, turns the switch on and leaves
      `doctor` passing.
- [ ] The address table of section 1 holds, and the group that directly holds the project is preselected.
- [ ] Each failure of section 2 saves nothing, stores nothing and shows its fix.
- [ ] A check GitLab didn't answer (429, 5xx, no connection) saves nothing. An expiry within 7 days, an old version and no HTTPS
      repository are shown as notes, and the connection is saved.
- [ ] With no local repository, access is checked through `check_project`, then the path.
- [ ] A save that fails puts back the token that was there before.
- [ ] A host that a GitHub Enterprise connection names is refused before any request.

**The switches and the lines**

- [ ] The toggle is refused for a connection with no passing check, with a later failed check, and with a variable that is only
      set. It works after a connect.
- [ ] Removing the last valid connection while its switch is on is refused, and so is turning off the last of the five switches.
- [ ] Remove forgets the stored token, and works with the switch off.
- [ ] A route given an unknown `kind`, or a connection the user file doesn't list, answers 400.
- [ ] With no keychain on the machine, the form doesn't offer one.

**The rest of the page**

- [ ] A GitLab repository shows its badge, and a parked one says what it needs and opens the form.
- [ ] An MR in a nested subgroup is a link, also while GitHub is off. A URL on another host is text.
- [ ] The places of section 6 say "merge request" or "MR" on a GitLab repository and are unchanged on every other host.

**Safety and upkeep**

- [ ] The sentinel token is in no reply, no log line, no event and not in the user file.
- [ ] `test_absent_when_off` passes with `connect_gitlab` and `gitlab_view` in its list.
- [ ] The replies of `connect` for GitHub Enterprise and Azure DevOps are unchanged.
- [ ] `test_dashboard_js.py`, `test_feature_map.py`, `test_config_edit.py`, `test_host_seams.py` and `test_invariants.py` pass.
- [ ] The explain golden files are byte-identical, the changelog has the entry and the version is bumped.

## Checks by hand

**None was run** (D7). Each needs a person with an account. A result is recorded in the GitLab spec, "Checks by hand (L6)".

1. One connect on gitlab.com, with a personal token, from an address in a nested subgroup.
2. One connect on a self-managed server, with a group or project token.
3. The personal token link opens with the name and the `api` scope filled in.
4. The group and the project token links open the right pages (assumption 4).
5. With no local repository, a group token passes the access check through `groups/<path>/projects`.

## For a person to do

**The security paths are still missing from the pack.** `overlays.security.when_paths` in `.agentflow/config.yaml` holds none of
the GitLab paths (GitLab spec, D25), and a run can't edit that file. The list is in
[`agentflow-issue-281.md`](agentflow-issue-281.md), "For a person to do". Its `gitlab_*.py` covers `gitlab_auth.py`,
`gitlab_view.py` and `gitlab_status.py`. Please also add `agentflow/connect_gitlab.py` and `agentflow/host_connect.py`. Without
them the overlay may not start by itself for this slice, and only this spec asks for the security review.

## Out of scope (deferred)

| What | Why |
|---|---|
| A new design of Integrations, or changes to the other hosts' panels | the issue excludes them |
| OAuth or device login | the issue excludes them |
| `init`, `detect.py`, playbook §21 | L7 |
| "merge request" in the command line, the Inbox, metrics and retros | D6 |
| Notes after a connect for the other two hosts | their replies stay as they are |
| Creating a token through GitLab's API | the developer makes it in GitLab |

## Decisions

**Answers to the idea questions** (2026-12-27). They are also D49–D55 of the GitLab spec.

| # | Decision |
|---|---|
| D1 | The form offers a choice of path, with the group that directly holds the project preselected. The developer can pick that project alone or a group further up. |
| D2 | A toggle turns on when at least one listed connection has passed a check. A token stored by Connect counts. A variable that is only set doesn't. |
| D3 | Connect stops when a check fails, or when the token, its scope or its access couldn't be checked. Expiry within 7 days, a GitLab older than 15.6 and no local repository to try git on are shown and don't stop it. |
| D4 | The form shows both token links: the personal page with `api` filled in, and the chosen group's or project's page, with one line that recommends the second where it is available. |
| D5 | There is no `gitlab/token` route. GitLab gets `gitlab/test` and `gitlab/remove`; tokens go only through `connect`. |
| D6 | Dashboard pages about one GitLab run or repository say "merge request", with "MR" on short links. Shared command-line and Inbox texts, and totals that can mix hosts, keep "pull request". |
| D7 | L6 ships on the fake server's tests, with its checks by hand listed as not run. |

**Derived from the issue, the specs and the code**

| # | Decision | Why |
|---|---|---|
| D8 | GitLab joins the shared form, in new `connect_gitlab.js`, instead of the issue's `gitlab_settings.js` panel | connect-hosts was approved later and says so (Rollout, L6) |
| D9 | A check that couldn't be done is sent as `fail` | D3 needs some warnings to stop and others not; the rule by status stays the only one, and the other adapters don't change |
| D10 | `notes` in a successful reply | D3 says "shown", and today a successful reply drops warnings |
| D11 | `check_project`, and the group's projects as a fallback | D3 stops when access couldn't be checked, so access needs a check with no local repository. A public group is visible to any token, so seeing the group proves nothing |
| D12 | `projects` on `setup` rows | D1 offers one project alone, and a row names only its group |
| D13 | A host a GitHub Enterprise connection names is refused before any request | `validate` calls it an error, and the repository would stay on GitHub Enterprise |
| D14 | Other paths start unticked | a group or project token covers one path; Azure DevOps does the same |
| D15 | A failed row of any served repository stops the connect; the way out is a narrower path | D3: a failed check always stops |
| D16 | At most 10 repositories per path are checked, and a note says how many weren't | a large group must not hold the request for minutes; `doctor` checks each repository anyway |
| D17 | Connections are listed with the switch off too | the last one can only be removed while it is off |
| D18 | `gitlab/test` answers 409 while the switch is off | a stored token is read only while on (GitLab spec, "off means absent") |
| D19 | The routes name the switch as `kind` | `connect` already does |
| D20 | One function makes the rows for Connect and Check again | the turn-on rule trusts both |
| D21 | A leading `-` in a token is refused | the GitHub Enterprise rule for the same keychain tools |
| D22 | The run page trusts `pr_link` alone | the server's allow-list already includes the switch; the page's own GitHub test was wrong for GitLab and Azure DevOps |
| D23 | The host badge stays visible while a GitLab switch is off | it does today, and the parked badge beside it says "off" |
| D24 | The four keys leave `_PROTECTED_KEYS` | they are personal keys like GitHub Enterprise's; the toggle rule and the parsers guard them |
| D25 | `gitlab_status.py` may import `ghe_status.log_matches` | both modules load only where the status is built, and the log's trust rule stays in one place |

## Open Questions

None.

**Resolved (2026-12-27, API review)**

- P1–P8 were checked against connect-hosts C1–C4, the GitHub Enterprise and Azure DevOps routes, and L1's functions. They reuse
  those conventions: `{"error": str}` with fixed texts, `base_sha256` and no idempotency key, no paging, and additive changes only.
  No other spec's "Contracts this module needs" names `issue-284`, and no decision changed.
- Made exact, each from an existing rule: the full request with `base_sha256`; every new refusal text and the order of P2's
  refusals; `CheckRow`'s `organization`, `name` and order; `scopes` as `["api"]`, `[]` or `null`; when each log line is written;
  and the signatures `connect_gitlab.py`, `gitlab_view.py`, `doctor_gitlab.py` and `config_edit_user.py` give to their callers.
- One gap closed: a version request that fails doesn't end the check list. It is only a `warn`, so ending there would have saved
  a connection whose access wasn't checked, against D3.
- `gitlab/test` shows `doctor`'s fixes and Connect its own, as `ghe/test` and Connect do for GitHub Enterprise.

## Next step

After approval: `writing-plans` with `security-and-hardening` (lane: feature). The API review is done.
