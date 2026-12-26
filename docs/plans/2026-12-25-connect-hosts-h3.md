# Connect hosts H3: connect Azure DevOps by token or Azure CLI sign-in — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** From an empty user file, a developer connects a listed Azure DevOps organization with one button, by Azure CLI sign-in (nothing to paste) or with one pasted token, which may serve several organizations, and a failed check saves nothing.

**Architecture:** H2's `host_connect.py` keeps the order (check, preview, store, save, undo) and hands the host-specific parts to an adapter; `connect_azure.py` is the Azure DevOps one and runs `doctor`'s own checks. The form and the connection lines from H2 gain Azure DevOps, and the old connections panel goes.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, plain JS, pytest via `uv`, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-connect-hosts.md`, **slice H3 only** ("New behaviour" §2 to §5 for Azure DevOps). GitLab is #284. Prototype: `docs/specs/agentflow-settings-coverage-prototype.html`, Your settings → Integrations.

**Starts after:** `connect-hosts-h2` is on `main`. Names of H1 and H2 code below come from their plans: check them against `main` before Task 1, and correct this plan where they differ.

**Security:** this handles a pasted token and an Entra token. Build with `security-and-hardening`; review with the `security-auditor` agent before the PR.

## Global Constraints

- A token goes only to the host named on the button, and only after the button is pressed. It never appears in a reply, log, event, diff, argv, exception text or the user file.
- Nothing is stored or saved unless every check passes. No certificate check is ever skipped.
- `az` runs only after Connect or Check again is pressed, through `ado_auth`, never with an argument from a request or a repository.
- With Azure DevOps off, `ado_http` and `ado_auth` are not imported until Connect is pressed for Azure DevOps (D24). Only modules in `test_host_seams.AZURE_CLIENT_IMPORTERS` import them; this plan adds `connect_azure.py` and `doctor_azure.py` to that set, and no other.
- URL, token source and `git_auth` are accepted only through `integrations.parse_connections`.
- No config key, no dependency, no project name in the engine. The default of `git_auth` in the config stays `credential_manager`.
- `dashboard.py`, `doctor.py` and `config_edit.py` may not grow, nor may `test_dashboard.py`, `test_dashboard_js.py` or `test_doctor.py`. New tests go in new files.
- Never edit `.agentflow/**` or the `explain` and `invariants` fixtures. No new `# noqa`, `# type: ignore` or `# pragma: no cover`.
- Never run the full suite. Each task ends with its own tests, the portability gate (`test_portability.py`, `test_invariants.py`) and `uvx ruff@0.17.4 check .` (`All checks passed!`). Below, `PYTEST` is `uv run --no-project --with pyyaml --with pytest pytest --import-mode=prepend -q`, and test files are under `agentflow/tests/`.
- Work on a new branch, `feat/connect-hosts-h3`, cut from `main`. A commit message is one imperative sentence and ends with the attribution trailer.

## Decisions this plan makes

Task 2 adds 1 to 6 to the spec. They add to the approved text and reverse none of it.

1. **One token may connect several organizations, when it works on each of them.** This keeps the spec's rule. agentflow doesn't guess what a token covers: it checks every ticked organization with it. If the token works on some and not on others, nothing is saved, and the form names each organization that refused it and offers to leave it out, to be connected with its own token. With a token or a variable the other organizations start unticked, with Azure CLI sign-in ticked, because most new tokens cover one: Microsoft blocked new Azure DevOps tokens for all organizations in March 2026, and existing ones stop working on January 27, 2027 ([announcement](https://devblogs.microsoft.com/devops/retirement-of-global-personal-access-tokens-in-azure-devops)).
2. **The request gains an optional `project`,** and so does each `setup` row. A GitHub repository with an Azure Boards tracker is matched by project alone (`integrations.match_project`), so an organization-wide connection never serves it. Replace token on a connection that names a project needs it too. Everything else still connects the whole organization.
3. **`hostname` is the one in `origin`:** `dev.azure.com` or `<organization>.visualstudio.com`. Git sends its token header only to the connection's own host, so a `dev.azure.com` connection can't serve a `visualstudio.com` `origin`. H1's rows always say `dev.azure.com`; they now carry the real host. An organization already connected under its other host is refused with the fix, before any request.
4. **Any check that isn't `ok` stops Connect.** `doctor` prints a warning when Azure DevOps can't be reached or a repository isn't visible. In Connect that would save a token nobody tested.
5. **One stored token serves every connection of an organization** in the same place (`ado-<org>.token`, or the keychain entry). Replacing it changes all of them, so their repositories are checked with the new token too.
6. **Saved connections are listed, and Remove works, while Azure DevOps is off,** as for GitHub Enterprise. Check again needs the switch on.
7. **`doctor`'s git row moves to `doctor_azure.py` and stops running the repository's own credential helper.** It calls `git ls-remote` without `git_network.network_args` today, so a `credential.helper` in a cloned repository's `.git/config` would run when Connect is pressed.

## Review Focus

1. **A wrong or expired token that Azure DevOps answers with a sign-in page.** The client reports `refused` ("a reply agentflow refuses to use"), not `auth`. The form must still say to make a new token. (Task 1)
2. **Signed in to `az` with an account of another tenant.** `az` gives a token and the organization refuses it. The form says to sign in to the right tenant, not "run `az login`". (Task 1)
3. **The save fails after the token replaced one that two connections share.** The earlier token is back, and both still work. (Task 2)
4. **A GitHub repository with Azure Boards and no `azure_boards.project` in its pack.** No connection can serve it, so the row says to set the project instead of offering Connect. (Task 3)
5. **Switching sign-in in the form after pasting a token.** Choosing Azure CLI empties the field, and the request carries no token. (Task 4)

## File Structure

| File | Responsibility |
|---|---|
| Create `agentflow/doctor_azure.py` | `ado git auth`, moved from `doctor.py` |
| Create `agentflow/connect_azure.py` | The Azure DevOps adapter: request, checks, fixes, store, undo |
| Modify `agentflow/host_connect.py` | The adapter protocol; H2's GitHub Enterprise parts behind it |
| Modify `agentflow/git_auth.py`, `ado_http.py`, `doctor.py` | A header before a connection is saved; the certificate's own message |
| Modify `agentflow/host_setup.py`, `integrations_run.py`, `integrations_view.py`, `dashboard.py` | `project`, the real hostname, `repos`, listing while off |
| Modify `dashboard_ui/connect_form.js`, `connect.js`, `user_settings.js`, `settings.js`, `board.js`, `repos.js` | The form, the lines, and the old panel's removal |
| Create `test_connect_azure_checks.py`, `test_connect_azure.py`, `test_dashboard_connect_azure.py`, `test_dashboard_js_connect_azure.py` | One per layer |

---

### Task 1: Azure DevOps checks that work before anything is saved

**Files:** Create `agentflow/doctor_azure.py`, `agentflow/connect_azure.py`, `agentflow/tests/test_connect_azure_checks.py`. Modify `agentflow/doctor.py`, `git_auth.py`, `ado_http.py`, `agentflow/tests/test_host_seams.py` (the importer set).

**Interfaces — produces:**

```python
# git_auth.py
def azure_header(conn: Connection, token: str) -> dict[str, str]: ...

# ado_http.py
TLS_MESSAGE: str  # "The host's TLS certificate is not trusted."

# doctor_azure.py
def ado_git_row(conn: Connection, token: str, repo: Path) -> Check: ...

# connect_azure.py
def connect_fix(row: Check, conn: Connection, *, others_ok: bool = False) -> tuple[str, str | None]: ...  # (fix, action)
def checks(conn: Connection, token: str, repos: Sequence[tuple[str, Path, Config]]) -> list[Check]: ...
```

- `azure_header` is the end of `_azure_env`: `_next_index()`, `ado_auth.git_env`, then the test seam's scope. `_azure_env` calls it.
- An untrusted certificate stays `AdoError.kind == "network"`, so no caller changes, but its message is `TLS_MESSAGE`.
- `ado_git_row` is `doctor._git_auth_row` with `git_network.network_args(repo, env)` before `ls-remote`, and `azure_header` when `conn.git_auth` is `pat`. Its words don't change. `doctor._ado_checks` calls it.
- `checks`: `doctor.ado_valid_row`; if that isn't `ok`, stop. Then `ado_scope_rows` once per project the repositories use (at most 8, by name), with `conn.project` set to it, the scopes `doctor.ado_needed_scopes` gives for that project's repositories, and one repository's name for Code. Then `ado_git_row` for one HTTPS Azure Repos repository; with none, `Check("ado git auth", "ok", "not tried: no repository uses https")`. With no repositories at all: only the valid row and `Check("ado scopes", "ok", "checked per repository by doctor")`.
- `connect_fix`, by row and detail (`{org}` is the organization, `{project}` the project). `others_ok` is true when the same request's valid row is `ok` for another organization; its line comes before the other `ado token valid` lines:

| Row and detail | Fix | Action |
|---|---|---|
| Any row, the policy detail, a pasted token or a variable | Your organization doesn't allow this token. Use the Azure CLI sign-in instead. | `use_az_cli` |
| Any row, the policy detail, `az_cli` | Ask your organization's administrator which sign-in its policy allows. | – |
| `ado token valid`, `MESSAGES["auth"]`, `["refused"]` or `["not_found"]`, a token, `others_ok` | This token works for the other organizations but not for {org}. Leave {org} out and connect it with its own token, or paste a token that covers all of them. | `drop_organization` |
| `ado token valid`, `MESSAGES["auth"]` or `["refused"]`, a token | The token is expired, revoked or made for another organization. Make a new one for {org} and paste it here. | `open_token_page` |
| `ado token valid`, the same, `az_cli` | The account you are signed in with can't use {org}. Run `az login --tenant <the organization's tenant>`, then press Connect again. | – |
| `ado token valid`, `MESSAGES["not_found"]` | Azure DevOps has no organization {org}, or you can't see it. Check the address. | – |
| Any row, `TLS_MESSAGE` | Ask IT for the company's CA certificate and add it to the system trust store. agentflow never skips this check. | – |
| `ado scopes`, "missing the … scope" | Add what is missing on the token page, then press Connect again. Your token is still in the field. | `open_token_page` |
| `ado scopes`, "may not use …" | Ask a project administrator for access to {project}. | – |
| `ado scopes`, `MESSAGES["not_found"]` | You can't see {project} or its repository. Ask a project administrator for access. | – |
| `ado git auth`, a token | The host accepted the token but git did not. Check that the token has Code (Read & write), or let your git credential manager sign in, under Advanced. | – |
| `ado git auth`, `az_cli` | Azure DevOps accepted your sign-in but git did not. Check that your account can read this repository, or let your git credential manager sign in, under Advanced. | – |
| Anything else that isn't `ok` | Check your network, VPN and proxy, then press Connect again. | – |

- [ ] **Step 1: Write the failing tests** in `test_connect_azure_checks.py`, with `FakeAdo` and `fake_az`:
  - `test_each_failure_has_its_fix`: the table, row by row, exact text and action.
  - `test_a_sign_in_page_reads_as_a_bad_token` (Review Focus 1): `connectionData` answers 302, and in a second case 203 with HTML.
  - `test_another_tenant_names_the_tenant` (Review Focus 2).
  - `test_a_token_refused_by_one_of_two_names_that_one`: with `others_ok` the text and `drop_organization`; without it, the "Make a new one" line.
  - `test_each_project_is_probed_once`: three repositories in two projects; the fake's log holds one Code and one Build call per project, and Work Items only where the tracker is Azure Boards.
  - `test_nothing_follows_a_refused_token`: one request.
  - `test_git_sends_the_token_with_no_user_file`: Basic for a PAT, Bearer for `az_cli`; no header with `credential_manager`.
  - `test_the_repository_credential_helper_never_runs`: a `credential.helper` in `.git/config` that writes a marker file; no marker.
  - `test_a_refused_git_row_is_redacted`: neither the token nor its base64 is in the `Check`.
  - `test_an_untrusted_certificate_has_its_own_message`: `kind` is still `network`.
- [ ] **Step 2: Run them.** Expected: FAIL, no module `connect_azure`.
- [ ] **Step 3: Implement.** `wc -l agentflow/doctor.py` is lower than before.
- [ ] **Step 4: Run** `PYTEST` on the new file, `test_ado_http.py`, `test_ado_auth.py`, `test_host_seams.py`, `test_switches.py` and `test_doctor.py -k "ado or azure or az"`, then ruff. An existing assertion may change only where it pins the certificate message. The "every module is reached" part of the gate passes from Task 2 on. Expected: PASS.
- [ ] **Step 5: Commit** "Let the Azure DevOps checks run before a connection is saved".

### Task 2: The adapter

**Files:** Modify `agentflow/host_connect.py`, `connect_azure.py`, `docs/specs/agentflow-connect-hosts.md`. Create `agentflow/tests/test_connect_azure.py`.

**Interfaces — consumes:** Task 1; H2's `connect(raw, preview, save, repos)`, whose signature doesn't change.

**Interfaces — produces**, in `host_connect.py`:

```python
class Adapter(Protocol):
    def targets(self, body: dict) -> list[Any]: ...                     # the connections as they would be saved; BadRequest
    def token(self, body: dict, conn: Any) -> str: ...                  # pasted, or read from its source; HostError with .fix
    def checks(self, targets: list, tokens: list[str], repos: Repos) -> list[dict]: ...
    def before_save(self, targets: list) -> None: ...                   # GitHub Enterprise's log line; nothing for Azure DevOps
    def changes(self, listed: object, targets: list) -> list[dict]: ... # the list, then the switch
    def swap(self, conn: Any, token: str) -> Callable[[], None]: ...    # store, and give back the undo
    def after_save(self, listed: object, targets: list) -> None: ...    # log, forget the old place
    def ready(self, targets: list, repos: Repos) -> list[str]: ...

def adapter(kind: str) -> Adapter | None: ...   # imports the host's module only here
```

H2's code becomes the GitHub Enterprise adapter with no change in behaviour: `test_host_connect.py` passes unedited, except the text that refuses other kinds. If `host_connect.py` would pass 500 lines, that adapter moves to `connect_ghe.py`.

The Azure DevOps adapter:

- **Request.** `sign_in` is `token`, `env` or `az_cli`. A 400 with a fixed text, echoing no value, for: a `hostname` other than `dev.azure.com` or `<organization>.visualstudio.com`; several organizations with `project` or a `visualstudio.com` name; `token`, `env_name` or `store` with `az_cli`; a token `integrations_view.PAT_SHAPE` refuses; anything `parse_connections` refuses. `project` with any other kind is a 400 too.
- **The saved entry:** `url` is `https://<hostname>/<organization>` (or `https://<organization>.visualstudio.com`), with `/<project>` when given; `token` is `az_cli`, `keychain`, `file` or `env:NAME`; `git_auth` is always written, `pat` by default (`credential_manager` when the request says so). An entry with the same organization and project is updated in place and keeps its `url`; one under the other hostname gives a failed `ado connection` check: "{org} is already connected as {its host}", fix "Change origin of these repositories to that address, or remove that connection first." The rest of the list stays as written.
- **Checks.** The Azure rules are Decisions 4 and 5. The repositories are those the new list would serve (`integrations.match`, `match_project`), plus those of the organization's other connections that read the same stored token. Every organization is checked, even after another refused the token, so one press shows which ones it covers. Each row carries its organization and `connect_fix`'s answer. For `az_cli`, `ado_auth.az_signed_in` runs once first; `no_az` and "not signed in" are a failed `ado az` check with `ado_auth`'s fix.
- **Swap.** Read what the place holds (`missing` and `empty` count as none), `ado_auth.store`, and return the undo: store the earlier one, or forget the new one. With several organizations the token is stored once for each, and a failure undoes them all. `store` accepts only 20 to 256 characters while `token` reads any length, so an earlier token that couldn't be put back is refused **before** storing: "The token stored now can't be kept safe. Remove the connection first." A refused keychain carries `use_file`, as in H2.
- **After the save.** Log `ado_token_replaced` for a stored token, else `ado_connection_tested` with `ok: true`, each with the scopes that passed for every project. When the entry moved to another place or to `az_cli`, `ado_auth.forget` the earlier one with the new list as `remaining`; a failure is ignored.
- **Ready.** Each repository `connection_for` gives one of the targets and `parked` doesn't hold back, sorted.

- [ ] **Step 1: Write the failing tests** in `test_connect_azure.py`, with a temporary user file:
  - `test_a_fresh_file_reaches_a_usable_repository_by_token` and `…_by_azure_cli`: exact file text (`git_auth: pat`), the token file at mode `0600` or none at all, and `doctor._ado_checks` afterwards has no `fail`.
  - `test_several_organizations_connect_at_once`, for `token`, `env` and `az_cli`: one entry each, and for `token` one stored token each.
  - `test_a_token_that_covers_one_of_two_saves_neither`: both are checked, the refused one carries `drop_organization`, and the same request without it connects the other.
  - `test_a_failed_second_store_undoes_the_first`.
  - `test_each_failing_check_saves_nothing`, for every reply of Task 1's table, `az` missing, `az` signed out and a refused git: the file is byte-identical, nothing stored, `save` never ran.
  - `test_an_unreachable_host_saves_nothing` (Decision 4).
  - `test_a_failed_save_puts_the_shared_token_back` (Review Focus 3); `test_a_shared_token_is_checked_for_every_connection`; `test_an_earlier_token_that_cannot_be_put_back_is_refused_first`.
  - `test_boards_on_github_connects_its_project`: `connection_for` finds it afterwards.
  - `test_a_visualstudio_origin_keeps_its_host`: git's header key names that host; `test_the_other_hostname_is_refused`.
  - `test_moving_to_azure_cli_forgets_the_old_token`, kept when another connection reads it.
  - `test_other_connections_and_comments_are_kept`; `test_env_stores_nothing`; `test_bad_requests`, one case per rule.
  - `test_azure_modules_load_only_on_an_azure_request`, by `sys.modules` in a child process, as `test_switches.py` does.
  - `test_the_token_is_nowhere`: a sentinel PAT and a sentinel Entra token, for every outcome above, in no reply, log line, `caplog` text, argv or user file.
- [ ] **Step 2: Run them.** Expected: FAIL, 400 for the kind.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Add Decisions 1 to 6 to the spec:** §2 (the organizations row), §3, §5, "Contracts" (`project`, `hostname`, the action `drop_organization`) and "Decisions".
- [ ] **Step 5: Run** `PYTEST` on the new file, `test_host_connect.py`, `test_connect_azure_checks.py`, `test_ado_auth.py`, `test_switches.py` and `test_host_seams.py`, then the gate and ruff. Expected: PASS.
- [ ] **Step 6: Commit** "Connect Azure DevOps through the check-then-save step".

### Task 3: What the page is told

**Files:** Modify `agentflow/host_setup.py`, `integrations_run.py`, `integrations_view.py`, `dashboard.py`. Create `agentflow/tests/test_dashboard_connect_azure.py`.

**Interfaces — produces:**
- `SetupRepo` gains `azure_hostname: str = ""` and `boards_project: str | None = None`. `setup_repo` fills them: the host of an HTTPS `origin` on `<organization>.visualstudio.com`, else `dev.azure.com`; and `integrations_run.boards_project` for a repository whose forge isn't Azure Repos.
- Each `setup` row gains `project`: `null` when the whole organization is meant, a name for Azure Boards on another forge, `""` when the pack names none (Review Focus 4). Rows are grouped by it too.
- `integrations.azure_devops.connections` is listed whether the switch is on or off, and each entry gains `organization`, `project`, `hostname` and `repos` (names `connection_for` gives it, sorted).
- `POST /api/user-config/azure/remove` answers while Azure DevOps is off; `test` and `token` stay 404. The dispatch in `_azure_post` moves to `integrations_view.azure_post`, as H2 did for `_ghe_post`.

- [ ] **Step 1: Write the failing tests** in `test_dashboard_connect_azure.py`: `test_connect_turns_azure_on` (the next `GET` has the switch, the connection with its `repos`, and no `setup` row for it), `test_setup_carries_the_real_host_and_project`, `test_boards_without_a_project_says_so`, `test_connections_are_listed_while_off_without_a_token_read`, `test_remove_works_while_off`, `test_check_again_is_404_while_off`, `test_loading_the_page_runs_no_az_and_sends_nothing`, `test_a_stale_hash_is_409`.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** Correct the assertions of #156 that pin "no connections while off", and only those.
- [ ] **Step 4: Run** `PYTEST` on the new file, `test_host_setup.py`, `test_dashboard_setup.py`, `test_dashboard_connect.py`, `test_switches.py` and `test_dashboard.py -k "user_config or integrations or azure"`, then the gate and ruff. Expected: PASS.
- [ ] **Step 5: Commit** "Tell the page what an Azure DevOps connection serves".

### Task 4: The form and the lines

**Files:** Modify `connect_form.js`, `connect.js`, `user_settings.js`, `settings.js`, `board.js`, `repos.js`, `test_dashboard_js_keychain.py`, `test_dashboard_js.py` (it shrinks). Create `agentflow/tests/test_dashboard_js_connect_azure.py`.

**Interfaces — produces:**
- `readRepoUrl` also reads `https://dev.azure.com/<org>[/<project>[/_git/<repo>]]`, the same with `<user>@`, `https://<org>.visualstudio.com/…`, `git@ssh.dev.azure.com:v3/<org>/<project>/<repo>` and `<org>@vs-ssh.visualstudio.com:v3/…`: kind `azure_devops`, the hostname of Decision 3 (`dev.azure.com` for SSH), organization in lower case.
- `tokenPage(hostname, organization)`: `https://dev.azure.com/<org>/_usersSettings/tokens`, or the same path on `<org>.visualstudio.com`.
- `azureLinesInput(field, id)`, beside H2's `gheLinesInput`, draws `azure_devops.connections`.

What it does:
- **Sign in** offers two choices, neither smaller than the other: "Azure CLI sign-in (no token to create)" and "Personal access token". Azure CLI is chosen first, except in Replace token. Its text: "Uses the account you signed in with az login. Nothing is stored." The token choice lists "Code (Read & write), Work Items (Read & write), Build (Read & execute)" and says "One token can connect every organization it has access to. If yours covers only one, connect the others with their own."
- The other organizations show as checkboxes with every sign-in: ticked with Azure CLI, unticked with a token or a variable (Decision 1). Changing the sign-in resets the ticks and empties the token field (Review Focus 5). A form for a `project` or a `visualstudio.com` address shows none.
- `drop_organization` is a button, "Leave out {organization}". It unticks that organization, keeps the token and leaves the pressing to the developer. If it is the one the form was opened for, a ticked one takes its place. It stays in the list with its own **Connect**.
- `use_az_cli` picks that choice and leaves the pressing to the developer.
- **Advanced:** where the token is kept (not for Azure CLI) and "Git signs in with": the same sign-in, or my git credential manager.
- A row with a `project` shows "Azure Boards project {project}" and asks for the organization's address. A row whose `project` is `""` has no button: "Set azure_boards.project in this repository's settings first."
- **Lines:** `hostname / organization` and the project when there is one, "Serves …", then `connectionLine`'s text. Actions: **Check again** (switch on), **Replace token** (keychain and file only) and **Remove**. To change how a connection signs in, connect it again.
- The Board's banner and the picker's "needs …" text open the form for Azure DevOps too.
- `recordsInput`, `azureRequest`, `sendToken`, `sendTest`, `azureFirstOn`, `openAzureForm`, `patInput` and the token-sources list go. What the lines still use moves to `connect.js`.

- [ ] **Step 1: Write the failing tests** in `test_dashboard_js_connect_azure.py`: `test_addresses`, `test_the_token_page`, `test_azure_cli_is_first_and_sends_no_token`, `test_a_token_sends_every_ticked_organization`, `test_ticks_start_by_sign_in`, `test_leave_out_unticks_and_keeps_the_token`, `test_changing_the_sign_in_empties_the_field`, `test_the_policy_button_switches_to_azure_cli`, `test_a_failed_check_keeps_the_token`, `test_a_boards_row_sends_its_project`, `test_a_boards_row_without_a_project_has_no_button`, `test_lines_while_on_and_off`, `test_replace_is_only_for_a_stored_token`, `test_every_reply_value_is_text`. The old panel's tests go from `test_dashboard_js.py`; those of the switch stay.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement,** then search the repository for each removed name: no use is left outside `docs/plans/`, `docs/proposals/` and the changelog.
- [ ] **Step 4: Run** `PYTEST` on the new file, `test_dashboard_js_connect_form.py`, `test_dashboard_js_connect.py`, `test_dashboard_js_ghe.py`, `test_dashboard_js_keychain.py`, `test_dashboard_js.py -k "settings or integrations or azure"` and `test_packaging.py`, then the gate and ruff. Expected: PASS.
- [ ] **Step 5: Look at it in a browser** with a temporary user file, throwaway repositories on invented organizations, `FakeAdo` and `fake_az`: light, dark, 600 px, keyboard only. Compare it with the prototype. Use none of the user's own files or sign-ins, and stop only that dashboard.
- [ ] **Step 6: Commit** "Connect Azure DevOps from the same form".

### Task 5: Docs, review, a real organization and the version

**Files:** Modify `docs/agentflow-playbook.md` (§12, §19 parts 1 to 4, 11 and 12), `docs/feature-map.md`, `docs/specs/agentflow-azure-devops-proposal.md` (§0, D24: point to this spec), `docs/specs/agentflow-connect-hosts.md` (`Status: done` once H1 to H3 are on `main`), the prototype (the Azure DevOps ticks and "Leave out"), `ARCHITECTURES.md` (§5), `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`.

- [ ] **Step 1: Write the docs.** §19 starts with the form; setup by hand stays for machines with no browser. Part 12 no longer says that moving to `az_cli` leaves the old token behind. Name the January 27, 2027 date where §19 speaks of tokens.
- [ ] **Step 2: Review the branch** with the `security-auditor` agent. Ask about: where each token can travel, a hostile `origin` or `.git/config` during the git check, undo when two connections share a token, `az` started by a request, and what loads while Azure DevOps is off. Fix each finding with a failing test first.
- [ ] **Step 3: Ask the developer to try a real organization** and record the result in the PR: the token page link, a good token, one token on two organizations, an expired one, one without Build, Azure CLI in the right and in another tenant, and `doctor` afterwards. Write down the status Azure DevOps answers a bad token with; Task 1 covers 401, 302 and 203, because Microsoft's documentation doesn't say which. Until someone has tried, the PR says it is untested.
- [ ] **Step 4: Check the spec's success criteria** 1 to 5 for Azure DevOps, one by one, and every row of its failure table.
- [ ] **Step 5: Bump the version** to the next number not on `main`, with its changelog entry.
- [ ] **Step 6: Run** `PYTEST` on `test_packaging.py`, `test_feature_map.py`, `test_dev_guards.py` and every new file, then the gate, ruff and `bin/agentflow validate` (`0 warnings`).
- [ ] **Step 7: Commit** "Document connecting Azure DevOps in one step". Open the PR only when asked.
