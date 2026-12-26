# Connect hosts H2: connect GitHub Enterprise with one form and one button — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** From an empty user file, a developer connects a listed GitHub Enterprise host with one pasted token and one button, and a failed check saves nothing.

**Architecture:** `host_connect.py` runs `doctor`'s own checks with the pasted token, then stores the token and saves the connections and the switch, undoing the token if the save fails. `POST /api/user-config/connect` hands it the request and the dashboard's own preview and save. `dashboard_ui/connect_form.js` is the form; `connect.js` (from H1) opens it and draws the saved connections.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, plain JS, pytest via `uv`, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-connect-hosts.md`, **slice H2 only** ("New behaviour" §2 to §5 for GitHub Enterprise, and `POST /api/user-config/connect`). Azure DevOps is H3, GitLab is #284. Prototype: `docs/specs/agentflow-settings-coverage-prototype.html`, Your settings → Integrations.

**Starts after:** `connect-hosts-h1` is on `main` (it makes `connect.js` and `integrations.setup`), and `settings-coverage`, which edits the same page files. Names below are from those plans: check them against `main` before Task 1.

**Security:** this handles a pasted token. Build with `security-and-hardening`; review with the `security-auditor` agent before the PR.

## Global Constraints

- The token goes only to the host named on the button, and only after the button is pressed. It never appears in a reply, log, event, diff, argv, exception text or the user file. The page keeps it in the field only.
- Nothing is stored or saved unless every check passes. No certificate check is ever skipped.
- At most 8 organizations per request. Hostname, organization, `env:NAME` and `git_auth` are accepted only through `integrations.parse_ghe_connections`.
- Only `doctor.py`, `vuln.py`, `github_auth.py` and the two GitHub host modules run `gh` (`test_host_seams.py`). `host_connect.py` calls `doctor`'s row functions and imports host modules inside functions.
- No config key, no dependency, no project name in the engine.
- `dashboard.py` (1,887 lines), `doctor.py` (1,327) and `config_edit.py` (1,615) may not grow, nor may `test_dashboard.py`, `test_dashboard_js.py`, `test_doctor.py` or `test_config_edit.py`. New tests go in new files.
- Never edit `.agentflow/**` or the `explain` and `invariants` fixtures. No new `# noqa`, `# type: ignore` or `# pragma: no cover`.
- Never run the full suite. Each task ends with its own tests, the portability gate (`test_portability.py`, `test_invariants.py`) and `uvx ruff@0.17.4 check .` (`All checks passed!`). Below, `PYTEST` is `uv run --no-project --with pyyaml --with pytest pytest --import-mode=prepend -q`, and test files are under `agentflow/tests/`.
- Work on a new branch, `feat/connect-hosts-h2`, cut from `main`. A commit message is one imperative sentence and ends with the attribution trailer.

## Decisions this plan makes

Task 2 adds 1 to 4 to the spec.

1. **Replace token uses the connect route too.** The spec says "same form, same rules", but also leaves Replace on `ghe/token`, which tries neither scopes nor git before storing. `ghe/*` stays for Check again, Remove and pages already open.
2. **An earlier token is put back, not deleted.** When a save fails after a token replaced an older one, removing "the token just stored" would break a working connection. So Connect first reads what the chosen place holds, keeps it in memory, and restores it.
3. **A passing check is logged before the save** as `ghe_connection_tested`, `ok: true`. The user file's rule for turning the switch on already accepts that line, so the save can be previewed before any token is stored, and `config_edit`'s rule doesn't change.
4. **Each connection in `GET /api/user-config` gains `repos`,** the names it serves. The connection lines in §5 need it.
5. **The checked repositories** of an organization: the scope check takes any of its listed repositories, HTTPS or SSH, and the git check an HTTPS one. Both prefer one whose base commit has workflows, because only that one shows that `workflow` is missing. With only SSH origins, or no repository, the git row says it wasn't tried and doesn't fail.
6. **Text for the form lives beside the rules** (`ghe_checks.py`), so `doctor`'s own rows keep their wording.

## Review Focus

1. **A fine-grained token on a host that isn't saved yet.** `doctor.ghe_scope_rows` finds the repository only on hosts the user file names, so today it would warn and pass. It must probe the repository. (Task 1)
2. **The user file changes between the check and the save.** 409, the file untouched, and the earlier token back in place. (Task 2)
3. **The second of two organizations can't be stored.** The first one's token is undone too. (Task 2)
4. **The dialog is closed, or the page left, while Connect is running.** The field is empty at once. A late success still refreshes the page; a late failure reopens nothing. (Task 4)
5. **Unsaved edits elsewhere in Your settings.** They survive a successful Connect. (Task 4)

## File Structure

| File | Responsibility |
|---|---|
| Modify `agentflow/ghe_checks.py` | Pure: the detail constants, and what the form says for each failed row |
| Modify `agentflow/doctor.py`, `doctor_ghe.py`, `git_auth.py` | Rows that work before a connection is saved |
| Create `agentflow/host_connect.py` | Check, store, save, undo |
| Modify `agentflow/integrations_view.py`, `dashboard.py`, `host_setup.py` | The route; `repos` on each connection |
| Create `agentflow/dashboard_ui/connect_form.js` | The form |
| Modify `connect.js`, `user_settings.js`, `settings.js`, `board.js`, `repos.js`, `dashboard.html` | Open the form; the connection lines |
| Delete `agentflow/dashboard_ui/ghe_settings.js` | Its helpers that stay move to `connect.js` |
| Create `test_connect_checks.py`, `test_host_connect.py`, `test_dashboard_connect.py`, `test_dashboard_js_connect_form.py` | One per layer |

---

### Task 1: Checks that work before anything is saved

**Files:** Modify `agentflow/ghe_checks.py`, `doctor.py`, `doctor_ghe.py`, `git_auth.py`. Create `agentflow/tests/test_connect_checks.py`.

**Interfaces — produces:**

```python
# ghe_checks.py
TLS_DETAIL: str   # "the host's TLS certificate is not trusted"
AUTH_DETAIL: str  # "the host refused the token (expired, revoked or made for another host)"
def connect_fix(name: str, detail: str, hostname: str, organization: str) -> tuple[str, str | None]: ...  # (fix, action)

# git_auth.py
def ghe_header(hostname: str, token: str) -> dict[str, str]: ...

# doctor_ghe.py
def connect_git_row(repo: Path, conn: GheConnection, token: str) -> Check: ...
```

- `doctor.ghe_valid_row` uses the two constants, with its words unchanged. `doctor.ghe_scope_rows` parses `origin` with `integrations_run.enterprise_hosts() | {conn.hostname}` (Review Focus 1). `doctor.py` stays at 1,327 lines or fewer.
- `ghe_header` is what `_ghe_env` does once it has the token: `_next_index()`, then `_header_env` scoped to the seam or `https://<hostname>/`. `_ghe_env` calls it.
- `connect_git_row` runs `git ls-remote origin HEAD` as `ghe_git_row` does (`network_args`, prompts off, `git_auth.redact`), with `ghe_header` when `conn.git_auth` is `token` and no header otherwise. It reads no user file. Both rows share one helper.
- `connect_fix`, by row:

| Row and detail | Fix | Action |
|---|---|---|
| `ghe token valid`, `AUTH_DETAIL` | Make a new token on {hostname} and paste it here. | `open_token_page` |
| `ghe token valid`, `TLS_DETAIL` | Ask IT for the company's CA certificate and add it to the system trust store. agentflow never skips this check. | – |
| `ghe token valid`, the program is missing ("no such file", "cannot find the file") | Install the GitHub CLI (gh), then press Connect again. | – |
| `ghe token valid`, anything else | Check the name, your VPN and your proxy, then press Connect again. | – |
| `ghe organization` | Check that the token's owner belongs to {organization}. If your company uses single sign-on, authorize the token for it on the token page. | `open_token_page` |
| `ghe scopes` | Add what is missing on the token page, then press Connect again. Your token is still in the field. | `open_token_page` |
| `ghe git auth` | The host accepted the token but git did not. Check that the token may read this repository, or let your git credential manager sign in, under Advanced. | – |

- [x] **Step 1: Write the failing tests** in `test_connect_checks.py`:
  - `test_each_failure_has_its_fix`: the table above, row by row, exact text and action.
  - `test_a_fine_grained_token_is_probed_on_an_unsaved_host` (Review Focus 1): an empty user file; the fake `gh` log holds the three `repos/fabrikam/api…` calls, and a failing one gives a `fail` row.
  - `test_git_row_sends_the_pasted_token_with_no_user_file` and `test_git_row_with_the_credential_manager_sends_no_header`, with the local git server of `test_doctor_ghe_git.py`.
  - `test_a_refused_git_row_is_redacted`: neither the token nor its base64 is in the `Check`.
  - `test_the_header_goes_to_the_host_only`: the one key is `http.https://github.contoso.com/.extraheader`.
- [x] **Step 2: Run them.** `PYTEST agentflow/tests/test_connect_checks.py`. Expected: FAIL, `connect_fix` is missing.
- [x] **Step 3: Implement.**
- [x] **Step 4: Run** `PYTEST` on the new file, `test_doctor_ghe.py`, `test_doctor_ghe_git.py`, `test_git_auth_ghe.py` and `test_host_seams.py`, then the gate and ruff. Expected: PASS, with no existing assertion changed.
- [x] **Step 5: Commit** "Let the GitHub Enterprise checks run before a connection is saved".

### Task 2: Check, store, save, undo

**Files:** Create `agentflow/host_connect.py`, `agentflow/tests/test_host_connect.py`. Modify `docs/specs/agentflow-connect-hosts.md`.

**Interfaces — consumes:** Task 1; `integrations_view.append_log`, `parse_body`, `BadRequest`; `ghe_auth.store`, `token`, `drop_cached`, `forget`.

**Interfaces — produces:**

```python
MAX_ORGANIZATIONS = 8
Send = Callable[[str, list], tuple[int, dict]]     # (base_sha256, changes) -> (status, body)
Repos = Sequence[tuple[str, Path, Config]]

def connect(raw: bytes, preview: Send, save: Send, repos: Repos) -> tuple[int, dict]: ...
```

**The request.** `parse_body` types it: `base_sha256`, `kind`, `hostname`, `sign_in`, `token`, `env_name`, `store` and `git_auth` are strings, `organizations` is a list; the first three, `sign_in` and `organizations` are required. A 400 with a fixed text, echoing no value, for: a `kind` other than `github_enterprise` ("this version connects GitHub Enterprise only"); 0 or more than 8 organizations, one that isn't a string, or a repeat ignoring case; `sign_in` other than `token` or `env`; `token` or `store` with `env`, or `env_name` with `token`; a missing `token` or `env_name`; a token `ghe_auth.TOKEN` refuses or that starts with `-`; any pair `parse_ghe_connections` refuses. Defaults: `store` is `keychain` where `token_store.keychain_tool()` names one, else `file`; `git_auth` is `token`.

**The steps, in order:**

1. Read the user file's connections. An unreadable file is 400 with `USER_FILE_UNREADABLE`.
2. For `env`, read the variable with `ghe_auth.token`. A refusal is a failed `ghe token` check with its own fix.
3. Checks: `ghe_valid_row` once; if it fails, stop there. Then `ghe_version_row` once, and for each organization `ghe_org_row`, `ghe_scope_rows` with the scope repository and `connect_git_row` with the git one (Decision 5). All organizations are checked, so one answer names every problem. Any `fail` gives `200 {"ok": false, "checks": […]}`; a `warn` doesn't. `organization` is `""` for host rows.
4. Under one module lock from here on: log `ghe_connection_tested` for each organization (Decision 3), then `preview` the changes. The changes are the whole `github_enterprise.connections` list, with a matching entry updated in place and others appended, untouched entries kept as written, `git_auth` left out when it is the default and wasn't there; and `github_enterprise.enabled: true`. Any other status than 200 is returned as is; `issues` with an error is 400 with the first message.
5. For `token`: read the token each target holds now (`missing`, `empty` and `malformed` count as none), then `store` each. A refusal undoes the ones already stored and answers `ok: false` with a `ghe token store` check: `no_tool` and `tool_failed` for a keychain carry the action `use_file`.
6. `save`. Any status but 200 undoes every store and returns that answer. An undo that fails adds to `error`: "the new token for {hostname}/{organization} could not be removed: {fix}".
7. Log `ghe_token_replaced` for each stored token. When an updated entry named another place, `forget` the old one; a failure there is ignored, because the connection works.
8. `200 {"ok": true, "connected": ["host/org"], "ready": [names], "diff": the preview's}`. `ready` is every repository whose `origin` is on a connected pair and whose merged `forge.host` is `auto` or `github_enterprise`, sorted.

- [x] **Step 1: Write the failing tests** in `test_host_connect.py`, with the `ghe_gh` fixture's fake `gh`, a temporary user file and recording `preview` and `save`:
  - `test_a_fresh_file_reaches_a_usable_repository`: one token, two organizations; exact file text, both token files at mode `0600`, `ready` sorted, and `integrations_run.parked` is `None` for the repository.
  - `test_each_failing_check_saves_nothing`, for each fake `gh` failure and a refused git: the file is byte-identical, no token file or keychain call exists, `save` never ran.
  - `test_every_organization_is_checked_before_answering`; `test_a_refused_token_stops_after_one_call`.
  - `test_a_changed_file_puts_the_earlier_token_back` and `test_a_changed_file_leaves_no_new_token` (Review Focus 2); `test_a_second_store_that_fails_undoes_the_first` (Review Focus 3); `test_an_undo_that_fails_says_so`.
  - `test_a_refused_keychain_offers_the_file`; `test_moving_a_token_forgets_the_old_place`.
  - `test_other_connections_and_comments_are_kept`; `test_an_existing_connection_is_updated_not_repeated`.
  - `test_env_stores_nothing`; `test_bad_requests`, one case per rule above, none reaching `gh`.
  - `test_ssh_and_missing_repositories_do_not_fail`; `test_a_repository_with_workflows_is_preferred`; `test_a_pinned_repository_is_not_ready`.
  - `test_the_token_is_nowhere`: a sentinel token, for every outcome above, in no reply, log line, `caplog` text, `gh` argv or user file.
- [x] **Step 2: Run them.** Expected: FAIL, no module `host_connect`.
- [x] **Step 3: Implement.** Raise and return outside `except` blocks that could chain a token, as `token_store` does.
- [x] **Step 4: Add Decisions 1 to 4 to the spec:** §3, §5, "Contracts" and "Security" (reading the earlier token is part of the same exception to "off reads nothing").
- [x] **Step 5: Run** `PYTEST` on the new file, `test_ghe_auth.py`, `test_ghe_status.py` and `test_host_seams.py`, then ruff. The gate's "every module is reached" check passes only after Task 3, so run it there. Expected: PASS.
- [x] **Step 6: Commit** "Add the check-then-save step that connects a host".

### Task 3: The route

**Files:** Modify `agentflow/dashboard.py`, `integrations_view.py`, `ghe_status.py`, `host_setup.py`. Create `agentflow/tests/test_dashboard_connect.py`.

**Interfaces — produces:** `POST /api/user-config/connect` as in the spec; `repos: [str]` on each `github_enterprise` connection of `GET /api/user-config`, from `host_setup.served(repos: Iterable[SetupRepo], hostname: str, organization: str) -> list[str]` (pure, sorted).

- `DashboardServer`'s handler reads at most `integrations_view.BODY_MAX` bytes and calls `host_connect.connect` with `_user_save_answer` on the preview and the save path, and the name, folder and config of each live context.
- To make room, the key tables and dispatch of `_ghe_post` move to `integrations_view.ghe_post(route: str, raw: bytes, enabled: bool, save: Send) -> tuple[int, dict]`. Check `wc -l agentflow/dashboard.py`: 1,887 or fewer.

- [x] **Step 1: Write the failing tests** in `test_dashboard_connect.py`: `test_connect_turns_the_host_on` (the next `GET` has the switch on, the connection with its `repos`, and no `setup` row for it), `test_it_needs_the_page_token_and_same_site`, `test_get_is_refused`, `test_a_body_over_the_limit_is_400`, `test_a_stale_hash_is_409`, `test_unconfigured_hosts_cost_no_request` (two `GET`s: no `gh api` call, no keychain call), `test_the_token_is_not_in_the_reply_or_the_server_log`.
- [x] **Step 2: Run them.** Expected: FAIL with 404.
- [x] **Step 3: Implement.**
- [x] **Step 4: Run** `PYTEST` on the new file, `test_host_connect.py`, `test_dashboard_ghe.py`, `test_dashboard_setup.py`, `test_ghe_status.py`, `test_host_setup.py` and `test_dashboard.py -k "user_config or integrations"`, then the gate and ruff. Expected: PASS.
- [x] **Step 5: Commit** "Serve the one-step host connection".

### Task 4: The form

**Files:** Create `agentflow/dashboard_ui/connect_form.js`, `agentflow/tests/test_dashboard_js_connect_form.py`. Modify `connect.js`, `board.js`, `repos.js`, `dashboard.html`, and `UI_SCRIPTS` in `dashboard.py` (`connect_form.js` before `connect.js`, on the same line).

**Interfaces — produces:**
- `readRepoUrl(text)`: `{kind, hostname, organization}` or `null`. HTTPS, `git@host:owner/repo` and `ssh://git@host/…`, clone or browser address; a user name or password in it is dropped. `kind` is `"github"` for github.com, the name's guess as H1 makes it, or `null`.
- `tokenPage(hostname)`: `https://<hostname>/settings/tokens/new?scopes=repo,workflow&description=agentflow`, or `null` when the name isn't a plain DNS name.
- `openConnect(start)`: `start` is a `setup` row, a saved connection (Replace token: address and organizations fixed), or `null`.
- `connectRepo(name)`: reads `/api/user-config` when Your settings isn't loaded, then opens the form for the `setup` row that names the repository, or goes to Integrations.

What it does, copying the prototype's layout and words:
- Parts in order: repository address, what was read from it, other organizations on that host as ticked checkboxes, sign-in (scopes, token page link, password field), **Advanced** closed: "Keep the token in" (keychain only where `integrations.keychain` is true, an owner-only file, an environment variable) and "Git signs in with". The form says where the token will be kept.
- The button reads "Connect to {hostname}", with the same value the request sends. It is off until the address is read and a kind is chosen. github.com: "github.com needs no connection: it uses the GitHub CLI." GitLab and Azure DevOps: H1's text for them.
- While it runs the button is off. A failure lists the checks, each with its fix and its action button, then "Nothing was saved."; the token stays. `use_file` picks the file and leaves the pressing to the developer.
- Success empties the field and shows what was connected, "Ready to run: …", the diff folded, and Done. The page is then read again **with its edits kept** (`reloadKeeping`'s way, without its "changed on disk" message), and the repositories too.
- 409 is "Your user config changed on disk. Press Connect again.": the new hash is read, the form and the token stay.
- Closing, `hashchange` and `pagehide` empty the field at once. Nothing goes to `localStorage`, `sessionStorage`, the address or `userSettings`.
- H1's "Set up" becomes **Connect** for GitHub Enterprise rows and rows with no known kind. The Board's banner link and the picker's "needs …" text call `connectRepo` for a GitHub Enterprise repository.

- [x] **Step 1: Write the failing tests** in `test_dashboard_js_connect_form.py`, with the `js` helper from `conftest`: `test_addresses` (each form, a password dropped, junk is `null`), `test_the_token_page_needs_a_plain_name`, `test_the_button_names_the_host_it_sends_to`, `test_an_unknown_host_waits_for_a_kind`, `test_a_failed_check_keeps_the_token`, `test_success_empties_the_field`, `test_closing_while_it_runs` (Review Focus 4), `test_unsaved_edits_survive` (Review Focus 5), `test_a_stale_file_is_read_again`, `test_each_action_button`, `test_no_keychain_means_the_file`, `test_two_presses_send_one_request`, `test_every_reply_value_is_text`, `test_the_badge_and_banner_open_the_form`.
- [x] **Step 2: Run them.** Expected: FAIL.
- [x] **Step 3: Implement.** Links open with `rel="noopener noreferrer"`.
- [x] **Step 4: Run** `PYTEST` on the new file, `test_dashboard_js_connect.py`, `test_dashboard_js_ghe.py` and `test_dashboard.py -k "script or page"`, then the gate and ruff. Expected: PASS.
- [x] **Step 5: Commit** "Add the form that connects GitHub Enterprise".

### Task 5: The saved connections

**Files:** Modify `connect.js`, `user_settings.js`, `settings.js`, `dashboard.py` (`UI_SCRIPTS`), `config_edit.py` (one constant), `test_dashboard_js_ghe.py`, `test_dashboard_js_keychain.py`, and the constant's text in `test_config_edit.py` and `test_ghe_docs.py`. Delete `ghe_settings.js`.

**Interfaces — produces:** `gheLinesInput(field, id)`: what draws `github_enterprise.connections` in place of `gheRecordsInput`.

- One line per saved connection, switch on or off: `hostname / organization`; "Serves a, b" when it has any; where the token is, when it was last checked and the scope result (`gheLine`). Actions: **Check again** (`ghe/test`, only while the switch is on, because it reads the stored token), **Replace token** (`openConnect`; not for `env:NAME`) and **Remove** (as today).
- Below them, **+ Connect another host**. An entry the parser refuses is still shown, with "edit your user file by hand".
- The switch stays. `_GHE_ON_REFUSAL` becomes "Connect a host first: press Connect in Your settings → Integrations".
- `gheSaveSplit`, `gheReapply`, `gheSwitched`, `gheRequest`'s token action, `heldGhe` and `openGheForm` go. The Azure panel doesn't change.

- [x] **Step 1: Write the failing tests** in `test_dashboard_js_ghe.py`, replacing those of the old panel: `test_lines_while_on_and_off`, `test_check_again_sends_no_token`, `test_replace_opens_the_form_for_that_connection`, `test_env_has_no_replace`, `test_remove_asks_first_and_posts_the_hash` (kept), `test_a_broken_entry_is_shown`, `test_turning_it_off_is_one_save`.
- [x] **Step 2: Run them.** Expected: FAIL.
- [x] **Step 3: Implement,** then search the repository for each removed name and for `ghe_settings.js`: no use is left outside `docs/plans/` and the changelog.
- [x] **Step 4: Run** `PYTEST` on `test_dashboard_js_ghe.py`, `test_dashboard_js_keychain.py`, `test_dashboard_js_connect.py`, `test_dashboard_js_connect_form.py`, `test_dashboard_js.py -k "settings or integrations"`, `test_config_edit.py -k ghe`, `test_ghe_docs.py` and `test_packaging.py`, then the gate and ruff. Expected: PASS.
- [x] **Step 5: Look at it in a browser** with a temporary user file and throwaway repositories on invented hosts, the fake `gh` first on `PATH`: light, dark, 600 px, keyboard only. Compare it with the prototype. Use none of the user's own files, and stop only that dashboard.
- [x] **Step 6: Commit** "Show each GitHub Enterprise connection on one line".

### Task 6: Docs, review, a real host and the version

**Files:** Modify `docs/agentflow-playbook.md` (§12, §20), `docs/feature-map.md` (`github-enterprise`), `docs/specs/agentflow-github-enterprise-proposal.md` (§6, D7, D16: point to this spec), `ARCHITECTURES.md` (§5), `CLAUDE.md` if a seam sentence changed, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`.

- [x] **Step 1: Write the docs.** §20 starts with the form; setup by hand stays for machines with no browser.
- [x] **Step 2: Review the branch** with the `security-auditor` agent. Ask about: where the token can travel, a hostile `origin` or repository config during the git check, undo after each possible failure, and two Connects at once. Fix each finding with a failing test first.
- [x] **Step 3: Ask the developer to try a real Enterprise Server** and record the result in the PR: the token page link with its preselected scopes, a classic and a fine-grained token, a wrong token, and `doctor` afterwards. Until someone has, the PR says it is untested. If the link doesn't preselect scopes, drop its query and list them.
- [x] **Step 4: Check the spec's success criteria** 1 to 5 for GitHub Enterprise, one by one.
- [x] **Step 5: Bump the version** to the next number not on `main`, with its changelog entry.
- [x] **Step 6: Run** `PYTEST` on `test_packaging.py`, `test_feature_map.py`, `test_ghe_docs.py`, `test_dev_guards.py` and every new file, then the gate, ruff and `bin/agentflow validate` (`0 warnings`).
- [x] **Step 7: Commit** "Document connecting GitHub Enterprise in one step". Open the PR only when asked.
