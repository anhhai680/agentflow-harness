# Spec Delta: connect a host in one step — GitHub Enterprise, Azure DevOps, then GitLab

Status: approved (2026-12-25)

**Depends on:** none

Prototype: [agentflow-settings-coverage-prototype.html](agentflow-settings-coverage-prototype.html), Your settings → Integrations. *Today* and *Proposed* switch between the two flows, and the top bar picks what the host answers. Its hosts, organizations and repositories are invented.

Changes `agentflow-github-enterprise-proposal.md` (§6, D7, D16), `agentflow-azure-devops-proposal.md` (§0, D24) and `agentflow-gitlab.md` (§9, slice L6). Everything they say that is not named here stays.

## Objective

A developer with a GitHub Enterprise or Azure DevOps repository connects it from one form, with one token and one button. When it can't work, the form says why and what to do, and nothing is half saved.

Developers report that setup is hard. The causes below come from reading the code and running it, not from a survey.

| # | What happens today | Where |
|---|---|---|
| 1 | **Nothing says that setup is missing.** A repository on an Enterprise host that no connection names is read as github.com: `doctor` prints `ok integrations forge github, tracker github`. | `Remote.parse` knows only configured hosts |
| 2 | **Two "Review and save" rounds around a token.** GitHub Enterprise saves the connection, then needs Save token, then a second save for the switch. Azure needs the switch saved before its form appears. | the GitHub Enterprise panel, `recordsInput` |
| 3 | **Test connection throws the token away.** The field is cleared after every request, and a passing test stores nothing, so the developer pastes it again for Save token. | `gheRequest`, `azureRequest` |
| 4 | **The form asks for what agentflow can read.** Hostname, organization and URL are typed by hand, though `origin` holds them. | the GitHub Enterprise panel |
| 5 | **It asks for choices most people can't judge:** `keychain`, `file` or `env:NAME`, and `token`, `pat` or `credential_manager`. | both panels |
| 6 | **It doesn't say how to make the token.** The scopes and the page to create it are only in the playbook. | playbook §19, §20 |
| 7 | **A passing test isn't enough to run.** It doesn't try git, and an Azure connection for a whole organization skips the scope checks. The push fails later. | `_ghe_rows`, `_rows` |
| 8 | **One organization at a time.** Three organizations on one host mean three rows and the same token three times. | one connection per organization |

## New behaviour

### 1. agentflow says what needs connecting

- Integrations starts with **Repositories that need a connection**: one line per host and organization, read from the `origin` of the workspace's repositories, with their names and a **Connect** button.
- A host agentflow doesn't recognise is listed too: "agentflow doesn't know git.contoso.com". Connect then asks whether it is GitHub Enterprise or GitLab. A name that starts with `github.` or `gitlab.`, or ends with `.ghe.com`, preselects the answer, and the developer can change it. agentflow never contacts the host to find out.
- `doctor`'s `integrations` row **warns** for such a host instead of printing `ok`, and names the fix. It does not park the repository, because a host can be an SSH alias for github.com. A host with no dot is taken for an alias and not listed, and a pack that sets `forge.host` is never warned. So is a name whose last label is neither letters only nor `xn--…`, because `github.com-work` is a common alias for a second account; `ssh.github.com` and `altssh.gitlab.com` count as built-in hosts.
- An `origin` agentflow can't connect to (`http://`, HTTPS with a port, an SSH user other than `git`) gets the `doctor` warning but no line in the list, because no connection could fix it.
- The "needs … (off)" and "needs a … connection" badges become links that open the form for that repository.

### 2. One form

| Part | Behaviour |
|---|---|
| **Repository URL** | Filled in from the list. Otherwise, paste any clone URL or browser URL, HTTPS or SSH. The form shows what it read: host, organization and which integration it is. |
| **Organizations** | The other organizations on that host found in the workspace, as checkboxes. One token connects each one ticked, and only when it works on each: agentflow checks every ticked one, and if one refuses the token nothing is saved, and the form names it and offers to leave it out, to connect it with its own token. With a token or a variable the others start unticked; with Azure CLI sign-in, ticked. |
| **Sign-in** | A token field, with a link to the host's own token page and the exact scopes to choose. For Azure DevOps, **Azure CLI sign-in** is an equal first choice: no token to create or renew. |
| **Advanced** (closed) | Where the token is kept, and how git signs in. |

Defaults, so that Advanced can stay closed:

- **Token storage:** the keychain where this machine has a working one, else the owner-only file. The form says which it will use.
- **Git sign-in:** the same token. For Azure DevOps this changes the default for connections made here, from `credential_manager` to `pat`. Existing connections and the config default don't change.
- **Azure DevOps scope:** the whole organization, not one project. A project is named only where an organization-wide connection can't serve: a GitHub repository with an Azure Boards tracker is matched by its project alone, and replacing the token of a connection that names a project names it too.
- **Azure DevOps host:** the one in `origin`, `dev.azure.com` or `<organization>.visualstudio.com`, because git sends its token header only to the connection's own host. An organization already connected under its other host is refused with the fix, before any request.

The others start unticked with a token because most new Azure DevOps tokens cover one organization: Microsoft blocked new tokens for all organizations in March 2026, and existing ones stop working on January 27, 2027 ([announcement](https://devblogs.microsoft.com/devops/retirement-of-global-personal-access-tokens-in-azure-devops)).

### 3. One button

**Connect to `<host>`** checks, then saves. The name of the host the token goes to is on the button.

1. Check the token, the organization, the scopes and, for one listed repository per organization, `git ls-remote` with the chosen sign-in. These are `doctor`'s own checks. With the token for git, the repository tried is one whose `origin` is on the connection's own host, because the token is sent nowhere else. SSH origins skip the git check.
2. If any check fails, save nothing. If all pass, record that they passed, store the token, then add the connections and turn the switch on in one write of the user file. The record is a `ghe_connection_tested` line with `ok: true`, the line that the rule for turning the switch on already accepts, so the change is previewed before any token is stored.
3. Say what was connected and which repositories are ready. The file's diff is one click away.

For Azure DevOps, any check that isn't `ok` stops Connect, a warning too: `doctor` warns when the host can't be reached or a repository isn't visible, and saving then would keep a token nobody tested. One stored token serves every connection of an organization in the same place (`ado-<org>.token`, or the keychain entry), so replacing it changes all of them, and their repositories are checked with the new token too. Its record is written after the save, because turning its switch on asks for no earlier line.

If the file can't be written, the token just stored is removed again. Where it replaced an earlier token, the earlier one is put back instead, so a working connection stays working: Connect reads what the chosen place holds before it stores, and keeps it in memory only. A file that changed on disk is refused and re-read, as today.

After a failure the token **stays in the field**, so the developer fixes the permission and presses Connect again. It is cleared on success, on close and when the page is left.

### 4. Failures say what to do

| Failure | The form says |
|---|---|
| Scope missing | Which one, with the link to the token page |
| Token refused | Expired, revoked or made for another host; make a new one |
| Organization not visible | The token can't see it; on a host with single sign-on, authorize the token for it |
| Private certificate | The computer doesn't trust the host's certificate; ask IT for the CA certificate and add it to the system trust store. Checks are never skipped. |
| Host unreachable | Check the name, VPN and proxy |
| Policy bans tokens (Azure) | Use Azure CLI sign-in, with a button that switches to it |
| Not signed in to Azure CLI | Run `az login`, then press Connect again |
| Git refused | The host's API accepted the token but git did not, with git's last line, redacted |
| Keychain refused | A button that keeps the token in the owner-only file instead |

### 5. After it is connected

Each connection is one line: host, organization, the repositories it serves, and when it was last checked. Its actions are **Check again**, **Replace token** (same form, same rules, through the same `connect` route) and **Remove**. The switch stays, so turning a host off keeps its connections and tokens. Saved connections stay listed, and **Remove** works, while GitHub Enterprise or Azure DevOps is off; **Check again** needs the switch on.

`env:NAME` stays possible under Advanced: the form then takes a variable name and reads the variable during the check.

## Contracts

Made exact by the API review of 2026-12-26. C1 and C2 ship in H1. C3 and C4 ship in H2, and H3 extends them. All of them are additive.

### C1. `integrations.setup` in `GET /api/user-config` (H1)

```
"setup": [SetupRow]        always present; [] when nothing needs a connection or the user file can't be read

SetupRow = {"kind": "github_enterprise" | "azure_devops" | "gitlab" | "gitlab_enterprise" | null,
            "hostname": str, "organization": str, "repos": [str],
            "state": "off" | "no_connection" | "unknown_host", "project"?: str, "projects"?: [str]}
```

H3 adds `project`, for a repository that only a connection naming its project can serve.

issue-284 adds `projects` to a row whose `kind` is `gitlab`, `gitlab_enterprise` or `null`: the sorted full paths of its repositories as `origin` spells them, with no repeat ignoring case. Each passes the GitLab path rule or is left out, so the list can be `[]`. Rows of other kinds don't have the field.

| `state` | Means | `kind` |
|---|---|---|
| `off` | the repository's host is known and its switch is off | that host's kind |
| `no_connection` | the switch is on and no connection serves the repository | that host's kind |
| `unknown_host` | agentflow doesn't know the host of `origin`, and `forge.host` is `auto` | the kind guessed from the name, `github_enterprise` or `gitlab_enterprise`; `null` when the name says nothing |

- **One row** per `kind`, `hostname`, `organization` (compared without case, shown as first seen) and `state`, in the order the repositories were first seen. There is no paging: a repository gives at most two rows, one for its unknown `origin` and one for the host it is parked on.
- **`repos`** holds the names of `GET /api/user-config`'s own `repos` rows, sorted, and is never empty.
- **`hostname`** is lower-cased. It is `gitlab.com` for `gitlab`. An `azure_devops` row carries the host of `origin` from H3 on (until then it is always `dev.azure.com`). **`organization`** is the owner, the Azure DevOps organization, or the GitLab group path (`a/b`). Either is `""` when `origin` doesn't give it, as for a GitHub repository with an Azure Boards tracker, whose GitHub owner is never sent as the organization.
- **Only checked names leave the server.** `hostname` and `organization` come from `Remote`, and each must pass the rule of its kind's connection parser (either parser's for a `null` kind). A parked repository's name that doesn't pass is sent as `""`. The raw `origin`, which can hold a password, is never sent, logged or printed.
- **Not listed:** GitHub switched off, because it needs no connection; an `origin` no connection could serve (C2, `connectable`); a repository whose config didn't load or whose folder can't be read, which hides no other. A parked repository with no `origin` is still listed, with `""` for the names it lacks.
- Every request reads the switches and connections again, so a new connection clears its row without a restart. `origin` is read once per process. The list makes no request to a host, reads no token and adds no `gh` call.
- The rest of the reply, and `integrations` in `GET /api/info`, don't change. The page treats a missing or malformed `setup` as an older server's and draws Integrations as today.

### C2. What other modules call (H1)

```python
# host_setup.py: pure, reads no file, clock or process
@dataclass(frozen=True)
class UnknownHost:
    hostname: str        # lower-cased
    organization: str    # "" when not connectable
    kind: str | None     # "github_enterprise" | "gitlab_enterprise" | None, guessed from the name
    connectable: bool    # False: agentflow can't use this form of address, or no parser accepts its names

@dataclass(frozen=True)
class SetupRepo:
    name: str
    remote: forge.Remote | None            # origin, parsed with the known hosts
    unknown: UnknownHost | None
    forge_set: bool                        # the merged config's forge.host is not "auto"
    parked: integrations.Parked | None

def unknown_host(url: object, enterprise_hosts: frozenset[str] = frozenset(),
                 gitlab_hosts: frozenset[str] = frozenset()) -> UnknownHost | None: ...
def setup_rows(repos: Iterable[SetupRepo]) -> list[dict]: ...      # C1's rows

# integrations_run.py: LayerError propagates
def forge_set(cfg: Config) -> bool: ...
def setup_repo(name: str, repo: Path, cfg: Config) -> SetupRepo: ...

# integrations_view.py: the whole `integrations` object, moved from dashboard._user_integrations, plus `setup`
def live_status(on: Switches, repos: Iterable[tuple[str, Path, Config | None]]) -> dict: ...
```

- **`unknown_host` never raises.** It answers `None` for a URL `Remote.parse` recognises, a value with no hostname (a path, `file://`, not a string), an alias, a built-in host and a host in either known set, whatever the form of the URL. It also answers `None` for a URL with an `@` after its address part: a password holding `/`, `?` or `#` ends the address early, so what reads as the hostname may be part of it.
  - An **alias** is a name with no dot, or one whose last label is neither letters only nor `xn--…` (`github.com-work`).
  - The **built-in hosts** are github.com, gitlab.com, dev.azure.com, visualstudio.com and every name under them. The connection parsers already refuse the names under github.com and gitlab.com as the host itself.
- **`connectable`** is true when `Remote.parse`, given the name as an Enterprise host and then as a GitLab host, reads the URL, and that kind's connection parser accepts the hostname and organization. The first kind that does gives `organization`. So `http://`, HTTPS with a port, an SSH user other than `git` and a name no parser takes are all `False`.
- **`doctor`** gives one `Check("integrations", "warn", detail, fix)` for an unknown host, connectable or not, when the repository isn't parked and `forge_set` is false. `detail` names the hostname and never the URL. A parked repository's row stays `fail`, and every other row stays as it is.

### C3. `POST /api/user-config/connect` (H2, H3)

```
request  {"base_sha256": str, "kind": str, "hostname": str, "organizations": [str], "sign_in": "token" | "az_cli" | "env",
          "token"?: str, "env_name"?: str, "store"?: "keychain" | "file", "git_auth"?: str, "project"?: str,
          "check_project"?: str}

200 {"ok": true,  "connected": [str], "ready": [str], "diff": str, "notes"?: [CheckRow]}
200 {"ok": false, "checks": [CheckRow]}                                nothing was saved
400 | 409 | 411 | 415 {"error": str}                                   nothing was saved

CheckRow = {"organization": str, "name": str, "status": "ok" | "warn" | "fail", "detail": str, "fix": str,
            "action"?: "open_token_page" | "use_az_cli" | "use_file" | "drop_organization"}
```

**Request.** It is read by `parse_body`: at most `BODY_MAX` bytes, exact types, no unknown key. The page token and same-site check are those of the other `POST` routes, and a failed one is a 403 with no body. The route answers whether the kind's switch is on or off.

| Field | Rule |
|---|---|
| `kind` | H2 takes `github_enterprise` only, and H3 adds `azure_devops`. A kind this version can't connect is a 400. |
| `organizations` | 1 to 8, with no repeat ignoring case |
| `hostname` | for Azure DevOps, `dev.azure.com` or `<organization>.visualstudio.com`; the second takes one organization |
| `project` | Azure DevOps only, with one organization; the connection then names that project |
| `sign_in` | `token` needs `token` and may have `store`. `env` needs `env_name` (the name, without `env:`). `az_cli` is for Azure DevOps only and takes none of the three. Any other mix is a 400. |
| `store` | default: `keychain` where this machine has one, else `file` |
| `git_auth` | the values of that kind's connections. Default `token` for GitHub Enterprise, `pat` for Azure DevOps. |
| names and tokens | what that kind's connection parser and token rule accept, else a 400 |

issue-284 adds the kinds `gitlab` and `gitlab_enterprise` (spec `agentflow-issue-284.md`, P1). For them `organizations` holds group or project paths, `hostname` is `gitlab.com` for `gitlab`, `sign_in` is `token` or `env`, `git_auth` defaults to `token`, `project` is refused, and the optional `check_project` (a project under one of the paths) is read by the access check only, never saved, and refused for the other two hosts. A warning doesn't stop their Connect: a successful answer lists the `warn` rows in `notes`, which is left out when there are none and is never sent for the other two hosts.

**Answers.**

- `ok: true`: `connected` holds `hostname/organization`, lower-cased, in the request's order. `ready` holds the sorted names of the repositories the new connections serve, without an HTTPS one on the organization's other host when the token is what git would use. `diff` is the user file's, `""` when only the stored token changed.
- `ok: false`: at least one row is `fail` (for Azure DevOps, a `warn` stops it too, because doctor warns when it couldn't reach the host). `checks` holds every check that ran, in order, so one answer names every problem. `organization` is `""` for a row about the host itself, and `action` is left out when there is no button. A refused keychain is such a row too, with `use_file`.
- 400: a malformed body, a refused value, a user file that can't be read, or a change that doesn't validate. 409: the user file changed on disk. A malformed body gets a fixed text that repeats no request value. If the stored token could not be removed again after a failed save, `error` says so and names the connection.
- No answer holds the token, whatever happens.

**Order.** Every check runs first. Then, one request at a time: each organization's passing check is logged (`ghe_connection_tested`, `ok: true`), the change is previewed, the token is stored and the user file is saved. For Azure DevOps the log line follows the save instead: `ado_token_replaced` for a stored token, else `ado_connection_tested` with `ok: true`. An Azure DevOps line's `scopes` is what passed, or `null` when no scope was probed, and its `probed` names those tried (a line without it means all three); the connection's line calls only a probed scope missing. A save that isn't a 200 takes every stored token back: an earlier token is put back, and only a place that held none is emptied. An earlier token that can't be read stops the connect as a refused store does, because it could not be put back.

**Sending it twice.** `base_sha256` is the guard, and there is no idempotency key. A repeat after a save that changed the file is a 409. A repeat that would only store the same token again stores it again. An organization that is already connected is updated in place, never added a second time.

### C4. The routes and fields around it (H2, H3)

- **Replace token** goes through `connect`, so it follows the same rules (§5). `ghe/test` and `azure/test` stay for Check again, and `ghe/remove` and `azure/remove` for Remove. `ghe/token` and `azure/token` keep their contracts for pages that are already open.
- In H2 each connection of `integrations.github_enterprise.connections` gains `"repos": [str]`, the sorted names it serves.
- H3 may add optional request fields, `SetupRow` fields and `action` values. It changes no field above, except that an `azure_devops` row then carries the real host of `origin`. The page ignores a field or an `action` it doesn't know.

## Security

Plan and review with `security-and-hardening` and the `security-auditor` agent.

- **A token goes only to the host on the button.** The list comes from `origin`, which a cloned repository controls, so nothing is sent until the developer presses it. An unrecognised host also needs its kind chosen.
- **No request reaches a host before Connect is pressed.** Listing reads git config only. Pressing it is the act of turning the host on, so it may read the Azure CLI sign-in or a named variable while the switch is still off. This is the one exception to "off reads nothing" (D16, D24), as `env:NAME` already is. Reading the token that the chosen place already holds, to put it back if the save fails, is part of the same exception. That token is kept in memory only and appears nowhere else.
- The token is never stored before it passes, and never appears in a reply, log, event, diff or the user file. The page holds it in the field only, not in browser storage.
- Every field is allow-listed by the parsers that read the user file today. At most 8 organizations per request.
- Each organization keeps its own connection and stored token, so a token still never serves an owner nobody chose (D4).

## Settings page

No config key is added, renamed or removed. `github_enterprise.enabled`, `github_enterprise.connections`, `azure_devops.enabled` and `azure_devops.connections` stay fields of Your settings → Integrations; this spec changes how that section draws them. The GitLab keys follow in L6.

## Rollout

| Slice | Ships | Done when |
|---|---|---|
| **H1** say what is missing | the list, the `doctor` warning, linked badges | an unconfigured Enterprise repository is named on the page and by `doctor` |
| **H2** GitHub Enterprise | the form, the route, the failure texts | a fresh user file reaches a passing `doctor` with one token paste |
| **H3** Azure DevOps | its sign-in choice, checks and defaults | the same, by token and by Azure CLI |
| **L6** GitLab (#284) | GitLab uses this form | issue #284's criteria, with this form instead of a copied panel |

## Project structure

| File | Change |
|---|---|
| `agentflow/host_setup.py` (new) | which hosts need connecting. Pure. |
| `agentflow/host_connect.py` (new) | check, store, save, undo; one adapter per host |
| `agentflow/dashboard_ui/connect.js` (new) | the list, the form and the connection lines |
| `user_settings.js`, the GitHub Enterprise panel | their panels give way to `connect.js` |
| `agentflow/dashboard.py` | two route lines; it may not grow, so code moves out |
| `agentflow/doctor.py`, `integrations_view.py`, `repos.js` | the warning, `setup`, linked badges |
| playbook §12, §19, §20, `docs/feature-map.md`, `CHANGELOG.md` | the new flow; hand setup stays documented for machines with no browser |

## Testing strategy

Tests first, against the fake `gh` and the Azure test server; no test calls a real host.

- **Nothing half saved:** for each failing check, and for a failed file write, the user file is byte-identical and no token is stored.
- **Secrecy:** a sentinel token appears in no reply, log, diff or file, for every failure.
- **No early request:** loading Integrations with unconfigured hosts makes no call and reads no token source.
- **Recognition:** HTTPS, SSH and browser URLs; an SSH alias; an `origin` with a password in it.
- **Page:** the token survives a failed Connect and is gone after success, close and navigation; every value is drawn as text.
- **By hand, before H2 and H3 ship:** a real Enterprise Server and a real Azure organization. The token page link with preselected scopes is known to work on github.com and has not been tried on Enterprise Server.

## Success criteria

1. From an empty user file, connecting a listed host takes one pasted token (none with Azure CLI) and one button.
2. No token has to be pasted twice because a check ran.
3. When Connect succeeds, `doctor`'s connection, token, scope and git rows pass for the repositories it checked.
4. Every row of the failure table appears with its fix.
5. Existing user files load unchanged, and a machine that uses only GitHub sees no new requirement.

## Boundaries

- **Always:** check before storing; show the host the token goes to.
- **Ask first:** contacting a host before Connect; reusing a `gh` login for an Enterprise host (D2 refused it).
- **Never:** skip certificate checks; put a token in the user file, a URL or a log.

## Decisions

Confirmed with the approval of this spec (2026-12-25):

1. **Connect saves without the "Review and save" dialog.** The button is the confirmation, and the diff is shown afterwards.
2. **The token stays in the field after a failed check.** Today it is cleared after every request.
3. **New Azure DevOps connections use the token for git too,** instead of the git credential manager.
4. **GitLab (#284) is built on this form,** not as a third copy of the current panel.

Added by the H3 plan (2026-12-25). They add to the text above and reverse none of it:

5. **One token may connect several organizations, when it works on each of them.** agentflow doesn't guess what a token covers: it checks every ticked organization with it (§2).
6. **The request gains an optional `project`,** and so does each `setup` row (C1, C3).
7. **`hostname` is the one in `origin`,** `dev.azure.com` or `<organization>.visualstudio.com` (§2).
8. **Any Azure DevOps check that isn't `ok` stops Connect** (§3).
9. **One stored token serves every connection of an organization** in the same place, so their repositories are checked with a new one too (§3).
10. **Saved connections are listed, and Remove works, while Azure DevOps is off,** as for GitHub Enterprise. Check again needs the switch on (§5).

## Out of scope (deferred)

- An `agentflow connect` command for machines with no browser.
- Signing in through the browser (OAuth or device login): it needs an app registered on each host.
- Warning before a token expires.

## Open Questions

None.

**Resolved (2026-12-26, API review)**

- No question is open, and no approved decision changed. The review checked "Contracts" against the H1, H2 and H3 plans, `forge.Remote`, the connection parsers of `integrations.py` and `integrations_gitlab.py`, and the `ghe/*` and `azure/*` routes. It wrote out what those already settle: the row rules and H1's module interfaces (C1, C2), and the connect route's fields, defaults and errors (C3).
- Two points are now stated that were only implied. A name leaves the server only when its connection parser accepts it, so a malformed `origin` can't carry part of a password into `organization`. Every name under github.com or gitlab.com counts as that host, not as an unknown one, because the parsers refuse to connect it.
- The old text left Replace token on the `ghe/*` and `azure/*` routes. C4 moves it to `connect`, as §5 ("same form, same rules") and the H2 plan's Decision 1 say.
