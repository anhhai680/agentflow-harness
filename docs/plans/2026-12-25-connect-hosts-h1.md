# Connect hosts H1: say which repositories need a connection — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The dashboard and `agentflow doctor` name every repository whose host isn't connected, instead of treating an unknown host as github.com.

**Architecture:** `host_setup.py` (pure) decides from an `origin` URL, the user's known hosts and the parked verdict. `integrations_run.py` reads those and hands them over. `doctor_integrations.py` prints a warning, `integrations_view.py` adds `setup` to `GET /api/user-config`, and `dashboard_ui/connect.js` draws the list.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, plain JS, pytest via `uv`, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-connect-hosts.md`, **slice H1 only** ("New behaviour" §1 and the `setup` part of "Contracts"). The Connect form and `POST /api/user-config/connect` are H2 and H3.

**Security:** `origin` belongs to a cloned repository and is untrusted. Build with `security-and-hardening`; review with the `security-auditor` agent before the PR.

## Global Constraints

- H1 makes no new request to a host, reads no token and adds no `gh` call. `GET /api/user-config` already runs one `gh auth status` while GitHub is on; that stays.
- Nothing is parked that isn't parked today. An unknown host is a warning.
- Only a checked hostname and organization leave the server. The raw `origin`, which can hold a password, never does. The page draws every value as text.
- No config key, no dependency, no project name in the engine.
- `dashboard.py` (1,887 lines) and `doctor.py` (1,327) may not grow. `test_doctor.py`, `test_dashboard.py` and `test_dashboard_js.py` may not either: new tests go in new files.
- Never edit `.agentflow/**` or the `explain` and `invariants` fixtures. No new `# noqa`, `# type: ignore` or `# pragma: no cover`.
- Never run the full suite. Each task ends with its own tests, the portability gate (`test_portability.py`, `test_invariants.py`) and `uvx ruff@0.17.4 check .` (`All checks passed!`). Below, `PYTEST` is `uv run --no-project --with pyyaml --with pytest pytest --import-mode=prepend -q`, and test files are under `agentflow/tests/`.
- Work on a new branch, `feat/connect-hosts-h1`, cut from `main` once the spec is there. A commit message is one imperative sentence and ends with the attribution trailer.

## Decisions this plan makes

1. **The button says "Set up" until H2.** It opens the host's existing switch or connections field. GitLab has no panel, so its row names the user config key. An unknown host's row names the possible kinds.
2. **SSH aliases with a dot are not reported.** The spec skips only a name with no dot, but `github.com-work` is a common alias for a second account. A name whose last label is neither letters only nor `xn--…` is taken for an alias, and `ssh.github.com` and `altssh.gitlab.com` count as built-in hosts. Task 1 adds this to the spec.
3. **An `origin` agentflow can't connect to** (`http://`, HTTPS with a port, an SSH user other than `git`) gets the `doctor` warning but no row, because no connection could fix it.
4. **The picker's "needs …" text is a mouse shortcut.** The keyboard link is in the Board's banner, because a link can't sit inside a listbox option.
5. **github.com switched off is not listed.** `setup` holds hosts that need a connection, and GitHub needs none. Its banner still links to Integrations.

## Review Focus

1. **A GitHub repository with an Azure Boards tracker.** Its row is Azure DevOps with an empty organization, never the GitHub owner. (Task 1)
2. **An Enterprise repository while GitHub is off.** It is parked as "uses GitHub (off)", and the list still calls its host unknown. (Task 1)
3. **A connection added while the dashboard runs.** The host stops being unknown without a restart: known hosts are read on every request, not taken from the loaded config. (Task 3)
4. **One repository whose folder or `origin` can't be read.** The others are still listed. (Task 3)
5. **An older server's reply with no `setup`, or a malformed one.** The page draws Integrations as today. (Task 4)

## File Structure

| File | Responsibility |
|---|---|
| Create `agentflow/host_setup.py` | Pure: `UnknownHost`, `SetupRepo`, `unknown_host`, `setup_rows` |
| Modify `agentflow/integrations_run.py` | Reads `origin`, the known hosts and the parked verdict for them |
| Modify `agentflow/doctor_integrations.py` | The warning |
| Modify `agentflow/integrations_view.py`, `dashboard.py` | `live_status` moves here from `dashboard.py` and gains `setup` |
| Create `agentflow/dashboard_ui/connect.js` | The list |
| Modify `settings_page.js`, `board.js`, `repos.js`, `dashboard.html` | Place the list; the two links |
| Create `test_host_setup.py`, `test_doctor_integrations.py`, `test_dashboard_setup.py`, `test_dashboard_js_connect.py` | One per layer |

---

### Task 1: The rules and their reader

**Files:** Create `agentflow/host_setup.py`, `agentflow/tests/test_host_setup.py`. Modify `agentflow/integrations_run.py`, `docs/specs/agentflow-connect-hosts.md`.

**Interfaces — produces:**

```python
@dataclass(frozen=True)
class UnknownHost:
    hostname: str      # lower-cased
    organization: str  # the owner, or the GitLab group path; "" when not connectable
    kind: str | None   # "github_enterprise" | "gitlab_enterprise", guessed from the name; None = can't tell
    connectable: bool  # False: agentflow can't use this form of address

@dataclass(frozen=True)
class SetupRepo:
    name: str
    remote: forge.Remote | None     # origin, parsed with the known hosts
    unknown: UnknownHost | None
    forge_set: bool                 # the merged config's forge.host is not "auto"
    parked: integrations.Parked | None

def unknown_host(url: object, enterprise_hosts: frozenset[str] = frozenset(),
                 gitlab_hosts: frozenset[str] = frozenset()) -> UnknownHost | None: ...
def setup_rows(repos: Iterable[SetupRepo]) -> list[dict]: ...
```

`unknown_host` answers `None` when `forge.Remote.parse` recognises the URL, when it has no hostname (a path, `file://`), when the name is an alias (Decision 2) and when it is a built-in host. Otherwise it takes the hostname out of the URL and calls `Remote.parse` again with that name as an Enterprise host, then as a GitLab host: the first answer gives the organization, and no answer means `connectable=False`. There is no second path parser.

`setup_rows` gives `{"kind", "hostname", "organization", "repos", "state"}`, one per kind, hostname, organization (compared without case) and state, in first-seen order with `repos` sorted:
- A repository parked on a host other than `github`: `state` is `off` when the line is `PARKED_LINE[host]`, else `no_connection`. The hostname and organization come from `remote` when it is on that host, else from `unknown` when `forge_set`, else they are `""`. Azure DevOps always has the hostname `dev.azure.com`.
- A connectable `unknown` with `forge_set` false: `state` is `unknown_host`. A repository can give both rows.

In `integrations_run.py`, which makes `flow.py` reach the new module (`test_invariants.py` fails one nothing imports): `forge_set(cfg: Config) -> bool` and `setup_repo(name: str, repo: Path, cfg: Config) -> SetupRepo`. They read `cfg.merged`, `_origin_url`, `enterprise_hosts()`, `gitlab_hosts()` and `parked()`; `LayerError` propagates.

- [x] **Step 1: Write the failing tests** in `test_host_setup.py`:
  - `test_unknown_host_reads_every_form`: `https://github.contoso.com/fabrikam/api.git`, `git@github.contoso.com:fabrikam/api.git` and `ssh://git@github.contoso.com/fabrikam/api` all give `UnknownHost("github.contoso.com", "fabrikam", "github_enterprise", True)`.
  - `test_the_kind_is_guessed_from_the_name`: `contoso.ghe.com` → `github_enterprise`; `gitlab.contoso.com` → `gitlab_enterprise`; `git.contoso.com` → `None`.
  - `test_a_gitlab_subgroup_is_the_organization`: `https://git.contoso.com/a/b/repo.git` → organization `a/b`.
  - `test_these_are_not_unknown`: github.com, `ssh://git@ssh.github.com:443/o/r`, `git@altssh.gitlab.com:o/r`, gitlab.com, dev.azure.com, `x.visualstudio.com`, a host in either known set, `git@work:o/r`, `git@github.com-work:o/r`, `/srv/git/r`, `file:///srv/r`, `C:\\r`, `""`, `None`.
  - `test_an_address_that_cannot_be_connected`: `http://git.contoso.com/o/r`, `https://git.contoso.com:8443/o/r` and `alice@git.contoso.com:o/r` → `connectable is False`, `organization == ""`.
  - `test_a_password_never_survives`: `https://u:sentinel@git.contoso.com/o/r` → `"sentinel" not in repr(result)`.
  - `test_rows_are_grouped`: `Fabrikam` and `fabrikam` on one host → one row, two repositories.
  - `test_boards_on_a_github_repository_has_no_organization` (Review Focus 1) and `test_an_unknown_host_is_listed_while_github_is_off` (Review Focus 2).
  - `test_forge_host_set_is_not_unknown`; and with `forge.host: github_enterprise` and no connection, one `no_connection` row that carries the unknown host's name.
  - `test_a_host_that_cannot_be_connected_has_no_row`, `test_github_off_has_no_row`.
  - `test_setup_repo_reads_the_repository`: a temporary repository with an unknown `origin`, with and without `forge.host` set.
- [x] **Step 2: Run them.** `PYTEST agentflow/tests/test_host_setup.py`. Expected: FAIL, no module `host_setup`.
- [x] **Step 3: Implement** both modules' functions. `host_setup.py` reads no file, clock or process.
- [x] **Step 4: Add Decisions 2 and 3 to the spec**, in "New behaviour" §1 beside "A host with no dot is taken for an alias".
- [x] **Step 5: Run** `PYTEST` on `test_host_setup.py`, `test_integrations_run.py` and `test_host_seams.py`, then the gate and ruff. Expected: PASS.
- [x] **Step 6: Commit** "Add the rules that name an unconnected host".

### Task 2: `doctor` warns

**Files:** Modify `agentflow/doctor_integrations.py`. Create `agentflow/tests/test_doctor_integrations.py`.

**Interfaces — consumes:** `integrations_run.forge_set`, `integrations_run.setup_repo`, `UnknownHost`.

In `integrations_check`, after the parked case and only when `forge_set` is false, an unknown host gives `Check("integrations", "warn", detail, fix)`:
- `detail`: ``origin is on {hostname}, which agentflow doesn't know, so it is treated as github.com``
- `fix`, connectable: ``if it is GitHub Enterprise or GitLab, connect it in Your settings → Integrations in `agentflow dashboard`; if it is an SSH alias for github.com, set forge.host: github in the pack``
- `fix`, not connectable: ``agentflow reads https:// addresses with no port, and ssh addresses with the user git; change origin to one of them``

- [x] **Step 1: Write the failing tests** in `test_doctor_integrations.py`, clearing `integrations_run._ORIGINS` around each as `test_doctor_ghe.py` does: `test_an_unknown_host_warns`, `test_an_address_that_cannot_be_connected_warns`, `test_an_alias_is_ok`, `test_forge_host_set_is_ok`, `test_a_github_repository_is_ok` (`Check("integrations", "ok", "forge github, tracker github")`), `test_a_parked_repository_still_fails` and `test_the_password_in_origin_is_not_printed`. Each asserts the whole `Check`.
- [x] **Step 2: Run them.** Expected: FAIL, the row is `ok`.
- [x] **Step 3: Implement.**
- [x] **Step 4: Run** `PYTEST` on `test_doctor_integrations.py`, `test_doctor.py`, `test_doctor_ghe.py`, `test_doctor_gitlab.py`, `test_integrations_run.py` and `test_host_seams.py`, then the gate and ruff. Expected: PASS.
- [x] **Step 5: Commit** "Warn in doctor when a repository's host is unknown".

### Task 3: `integrations.setup` in the API

**Files:** Modify `agentflow/integrations_view.py`, `agentflow/dashboard.py`. Create `agentflow/tests/test_dashboard_setup.py`.

**Interfaces — produces:** `integrations_view.live_status(on: Switches, repos: Iterable[tuple[str, Path, Config | None]]) -> dict`. It is the body of `dashboard._user_integrations`, moved, with one more key: `setup`, the list `host_setup.setup_rows` gives. `dashboard.py` calls it with `live_switches()` and the name, folder and config of each repository in the snapshot, and `_user_integrations` goes. `user_status` keeps its shape.

A repository with no config is skipped. One that raises is skipped alone (Review Focus 4). A user file that can't be read gives `setup: []`.

- [x] **Step 1: Write the failing tests** in `test_dashboard_setup.py`: `test_setup_lists_each_state` (off, no_connection, unknown_host; exact rows), `test_setup_reads_no_token_and_adds_no_gh_call` (the fake `gh` log is `[["auth", "status"]]` and the fake keychain log is absent), `test_a_password_in_origin_is_not_in_the_reply` (searches the raw body), `test_a_new_connection_clears_the_row_at_once` (Review Focus 3), `test_one_broken_repository_hides_no_other`, `test_an_unreadable_user_file_gives_an_empty_list`.
- [x] **Step 2: Run them.** Expected: FAIL, `KeyError: 'setup'`.
- [x] **Step 3: Move and extend.** Check that `wc -l agentflow/dashboard.py` is 1,887 or less.
- [x] **Step 4: Run** `PYTEST` on `test_dashboard_setup.py`, `test_dashboard_ghe.py`, `test_ghe_status.py`, `test_host_seams.py` and `test_dashboard.py -k "user_config or integrations or info"`, then the gate and ruff. Expected: PASS.
- [x] **Step 5: Commit** "Give the dashboard the repositories that need a connection".

### Task 4: The list and its links

**Files:** Create `agentflow/dashboard_ui/connect.js`, `agentflow/tests/test_dashboard_js_connect.py`. Modify `settings_page.js`, `board.js`, `repos.js`, `dashboard.html` (styles only, if the existing `frow` ones don't cover it) and `UI_SCRIPTS` in `dashboard.py` (`connect.js` after `ghe_settings.js`, on the same line).

**Interfaces — produces:**
- `setupRows(data)`: the valid entries of `data.integrations.setup`, `[]` for anything else.
- `setupTarget(row)`: the dotted key "Set up" opens: `<kind>.enabled` for `off`, `<kind>.connections` for `no_connection`, `github_enterprise.enabled` for an unknown host guessed as GitHub Enterprise; `null` for GitLab and for no guess.
- `setupNode(data)`: the section, or `null` when the reply has no `setup` list.

What it shows, following the prototype:
- Title **Repositories that need a connection**, note "Found from your repositories' origin. No host is contacted."
- One row each: `hostname / organization` (the hostname alone when the organization is empty), "3 repositories: a, b, c", then the state: "GitHub Enterprise is off", "No connection for this organization", "Looks like GitHub Enterprise" or "agentflow doesn't know this host".
- **Set up** is a link, `settingsLink("you", "integrations", { key: setupTarget(row) })`, which already scrolls to the field and focuses it. With no target the row says instead: "GitLab: set gitlab.enabled and gitlab.connections in your user config" (`gitlab_enterprise.*` for a self-managed host), or "GitHub Enterprise: turn it on below. GitLab: see gitlab_enterprise in your user config."
- With no rows: "✓ No repository in your workspace needs a connection."

`renderSettingsBody` puts it above the Integrations section in Your settings, and leaves it out while a search or filter is on. `parkedNote(line)` keeps its text and adds the link "Open Integrations" when the line contains "Your settings → Integrations". In `repoOptionNode`, a click on the parked text opens the same address and stops the click from picking the repository.

- [x] **Step 1: Write the failing tests** in `test_dashboard_js_connect.py`, with the `js` helper from `conftest`: `test_rows_for_each_state`, `test_set_up_opens_the_right_field`, `test_the_empty_state`, `test_a_reply_without_setup_draws_nothing` and malformed entries (Review Focus 5), `test_markup_in_a_name_is_text`, `test_the_list_is_hidden_while_searching`, `test_the_banner_links_to_integrations`, `test_a_gitlab_banner_has_no_link`, `test_the_picker_badge_does_not_pick_the_repository`.
- [x] **Step 2: Run them.** Expected: FAIL.
- [x] **Step 3: Implement.**
- [x] **Step 4: Run** `PYTEST` on `test_dashboard_js_connect.py`, `test_dashboard_js_ghe.py`, `test_dashboard_js_keychain.py`, `test_dashboard_js.py -k "parked or integrations or settings or chip"` and `test_dashboard.py -k "script or page"`, then the gate and ruff. Expected: PASS.
- [x] **Step 5: Look at it in a browser**, with a temporary user file and throwaway repositories on invented hosts: light, dark and 600 px wide. Compare it with the prototype's Integrations page. Use none of the user's own files or repositories.
- [x] **Step 6: Commit** "Show the repositories that need a connection in Integrations".

### Task 5: Docs, review and version

**Files:** Modify `docs/agentflow-playbook.md` (§12, §19, §20), `docs/feature-map.md` (`github-enterprise`, `azure-repos`: Dashboard and Code lines), `ARCHITECTURES.md` (§5), `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`.

- [ ] **Step 1: Write the docs.** The §12 row starts from the symptom: "An Enterprise repository is treated as github.com".
- [ ] **Step 2: Review the branch** with the `security-auditor` agent. Ask it about the raw `origin` reaching a reply, a page or a terminal, and about any request made before a click. Fix what it finds.
- [ ] **Step 3: Bump the version** to the next minor above `main`, and move the changelog entry under it.
- [ ] **Step 4: Run** `PYTEST` on `test_packaging.py`, `test_feature_map.py`, `test_ghe_docs.py`, `test_dev_guards.py` and every new file, then the gate, ruff and `bin/agentflow validate` (`0 warnings`).
- [ ] **Step 5: Commit** "Document the hosts that need a connection". Open the PR only when asked.
