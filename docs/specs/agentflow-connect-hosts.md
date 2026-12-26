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
| 2 | **Two "Review and save" rounds around a token.** GitHub Enterprise saves the connection, then needs Save token, then a second save for the switch. Azure needs the switch saved before its form appears. | `gheSaveSplit`, `recordsInput` |
| 3 | **Test connection throws the token away.** The field is cleared after every request, and a passing test stores nothing, so the developer pastes it again for Save token. | `gheRequest`, `azureRequest` |
| 4 | **The form asks for what agentflow can read.** Hostname, organization and URL are typed by hand, though `origin` holds them. | `gheRecordsInput` |
| 5 | **It asks for choices most people can't judge:** `keychain`, `file` or `env:NAME`, and `token`, `pat` or `credential_manager`. | both panels |
| 6 | **It doesn't say how to make the token.** The scopes and the page to create it are only in the playbook. | playbook §19, §20 |
| 7 | **A passing test isn't enough to run.** It doesn't try git, and an Azure connection for a whole organization skips the scope checks. The push fails later. | `_ghe_rows`, `_rows` |
| 8 | **One organization at a time.** Three organizations on one host mean three rows and the same token three times. | one connection per organization |

## New behaviour

### 1. agentflow says what needs connecting

- Integrations starts with **Repositories that need a connection**: one line per host and organization, read from the `origin` of the workspace's repositories, with their names and a **Connect** button.
- A host agentflow doesn't recognise is listed too: "agentflow doesn't know git.contoso.com". Connect then asks whether it is GitHub Enterprise or GitLab. A name that starts with `github.` or `gitlab.`, or ends with `.ghe.com`, preselects the answer, and the developer can change it. agentflow never contacts the host to find out.
- `doctor`'s `integrations` row **warns** for such a host instead of printing `ok`, and names the fix. It does not park the repository, because a host can be an SSH alias for github.com. A host with no dot is taken for an alias and not listed, and a pack that sets `forge.host` is never warned.
- The "needs … (off)" and "needs a … connection" badges become links that open the form for that repository.

### 2. One form

| Part | Behaviour |
|---|---|
| **Repository URL** | Filled in from the list. Otherwise, paste any clone URL or browser URL, HTTPS or SSH. The form shows what it read: host, organization and which integration it is. |
| **Organizations** | The other organizations on that host found in the workspace, as checkboxes. One token connects each one ticked. |
| **Sign-in** | A token field, with a link to the host's own token page and the exact scopes to choose. For Azure DevOps, **Azure CLI sign-in** is an equal first choice: no token to create or renew. |
| **Advanced** (closed) | Where the token is kept, and how git signs in. |

Defaults, so that Advanced can stay closed:

- **Token storage:** the keychain where this machine has a working one, else the owner-only file. The form says which it will use.
- **Git sign-in:** the same token. For Azure DevOps this changes the default for connections made here, from `credential_manager` to `pat`. Existing connections and the config default don't change.
- **Azure DevOps scope:** the whole organization, not one project.

### 3. One button

**Connect to `<host>`** checks, then saves. The name of the host the token goes to is on the button.

1. Check the token, the organization, the scopes and, for one listed repository per organization, `git ls-remote` with the chosen sign-in. These are `doctor`'s own checks. SSH origins skip the git check.
2. If any check fails, save nothing. If all pass, store the token, then add the connections and turn the switch on in one write of the user file.
3. Say what was connected and which repositories are ready. The file's diff is one click away.

If the file can't be written, the token just stored is removed again. A file that changed on disk is refused and re-read, as today.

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

Each connection is one line: host, organization, the repositories it serves, and when it was last checked. Its actions are **Check again**, **Replace token** (same form, same rules) and **Remove**. The switch stays, so turning a host off keeps its connections and tokens.

`env:NAME` stays possible under Advanced: the form then takes a variable name and reads the variable during the check.

## Contracts

```
GET  /api/user-config            integrations.setup = [{"kind": "github_enterprise" | "azure_devops" | "gitlab" | "gitlab_enterprise" | null,
                                   "hostname": str, "organization": str, "repos": [str], "state": "off" | "no_connection" | "unknown_host"}]
POST /api/user-config/connect    {"base_sha256", "kind", "hostname", "organizations": [str], "sign_in": "token" | "az_cli" | "env",
                                   "token"?, "env_name"?, "store"?: "keychain" | "file", "git_auth"?}
     200 {"ok": true, "connected": [str], "ready": [str], "diff": str}
     200 {"ok": false, "checks": [{"organization", "name", "status", "detail", "fix", "action"?}]}    nothing was saved
     400 a malformed body    409 the file changed on disk
```

- `setup` holds the host and owner from `Remote`, never the raw `origin`, which can contain a password.
- `action` comes from a closed list: `open_token_page`, `use_az_cli`, `use_file`.
- The existing `ghe/*` and `azure/*` routes stay for Check again, Replace token and Remove.

## Security

Plan and review with `security-and-hardening` and the `security-auditor` agent.

- **A token goes only to the host on the button.** The list comes from `origin`, which a cloned repository controls, so nothing is sent until the developer presses it. An unrecognised host also needs its kind chosen.
- **No request reaches a host before Connect is pressed.** Listing reads git config only. Pressing it is the act of turning the host on, so it may read the Azure CLI sign-in or a named variable while the switch is still off. This is the one exception to "off reads nothing" (D16, D24), as `env:NAME` already is.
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
| `user_settings.js`, `ghe_settings.js` | their panels give way to `connect.js` |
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

## Out of scope (deferred)

- An `agentflow connect` command for machines with no browser.
- Signing in through the browser (OAuth or device login): it needs an app registered on each host.
- Warning before a token expires.

## Open Questions

None.
