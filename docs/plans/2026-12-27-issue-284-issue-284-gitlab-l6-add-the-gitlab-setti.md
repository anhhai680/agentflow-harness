# GitLab L6: connect GitLab from the dashboard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A developer pastes a GitLab address and a token in Your settings → Integrations and presses Connect once; the page then shows, checks and removes the connection, and speaks of merge requests on GitLab repositories.

**Architecture:** GitLab becomes a third `host_connect.Adapter` (`connect_gitlab.py`), loaded only for its own request. One function, `check_rows`, makes the check rows for Connect and for Check again, from `doctor_gitlab`'s rows. `gitlab_status.py` is pure and holds the status objects and the turn-on rule; `gitlab_view.py` answers the test and remove routes. The page's GitLab parts live in `connect_gitlab.js`, which the shared form calls.

**Tech Stack:** Python 3.12 stdlib and `pyyaml`; plain JavaScript in `agentflow/dashboard_ui/`; pytest, with node for the page scripts.

**Spec:** [`docs/specs/agentflow-issue-284.md`](../specs/agentflow-issue-284.md). "P1" to "P8" are its contracts and "§1" to "§9" its design sections. Read the sections a task names; they hold the exact texts.

## Global Constraints

- The runner commits. An implementer never commits, pushes or moves `HEAD`; each task's last step only names the message.
- Dependencies stay stdlib + `pyyaml>=6`. No `# noqa`, `# type: ignore` or `# pragma: no cover`.
- No project string in an engine file. Test names use `fabrikam`, `contoso` and `gitlab.contoso.com`, as the fixtures do.
- Never edit `.agentflow/**`, `.claude/**`, `agentflow/tests/fixtures/explain/**` or `agentflow/tests/fixtures/invariants/**`.
- `dashboard.py` (1845 lines) and `config_edit.py` (1554) may not grow; `views.py` is not touched; `connect_form.js` stays at 500 or less; a new file has 500 lines at most.
- A token is never in a URL, reply, log line, event, exception text or the user file. It is stored only after its checks passed.
- No GitLab client or token module (`gitlab_auth`, `gitlab_http`, `connect_gitlab`, `gitlab_view`) loads while both switches are off and no GitLab request is made. Import them inside functions.
- The replies of `connect` for GitHub Enterprise and Azure DevOps, and their panels, stay as they are.
- `doctor` prints what it prints today, except the fixes that follow P8's lines.
- Page labels and reply values are set as text, never `innerHTML`; a link outside the page has `target="_blank"` and `rel="noopener noreferrer"`.
- Error texts are constants and repeat no request value.
- `PROJECTS_MAX = 10`; at most 8 paths in one request; body at most 4096 bytes; at most `integrations.MAX_CONNECTIONS` (32) connections.
- No new config key: the four `gitlab*` keys exist already.
- "Run tests" below is short for `uv run --no-project --with pyyaml --with pytest pytest <files> --import-mode=prepend -q`. Run only the named files, never the full suite.
- Every task ends with these two, both clean:
  - `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
  - `uvx ruff@0.17.4 check .` → `All checks passed!`

## Review Focus

1. **A connection for a group and one for a subgroup of it, both saved.** Replacing the token of `fabrikam`, testing it or removing it touches that entry only, never `fabrikam/team`, and the other way round. (Tasks 7, 8)
2. **An address copied from the browser's address bar**: a merge request or file page, a query, a fragment, a trailing slash, capitals in the host. It gives the same paths as the clone address. (Task 9)
3. **Two paths in one request, where the second token can't be stored.** The first path's earlier token is back in place and nothing is saved. (Task 8)
4. **A user file with an entry agentflow refuses beside the valid one.** Connect and Remove leave the refused entry as written, and it doesn't count as "another connection" when the last valid one is removed. (Tasks 7, 8)
5. **A workspace repository that can't be read, or whose pack names another host.** It neither blocks a connect nor hides the other repositories. (Task 7)

## File Structure

New modules. Each public name is in the spec's P6.

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/gitlab_status.py` | What the log and the connection list say about GitLab: the P3 objects and the turn-on rule. Pure: no file, clock, token or request | `status(kind, enabled, connections, log_lines, repos) -> dict`, `turn_on_allowed(kind, connections, log_lines) -> bool` | `integrations_view.live_status`, `config_edit_user.turn_on_problem` (both inside the function) |
| `agentflow/connect_gitlab.py` | Everything Connect needs for GitLab: which repositories a path is checked against, the rows, Connect's fixes, storing, the undo | `check_rows(conns, listed, token, repos, check_project="")`, `class GitLabAdapter`, `PROJECTS_MAX` | `host_connect.adapter`, `gitlab_view` (both inside the function) |
| `agentflow/gitlab_view.py` | The two routes `gitlab/test` and `gitlab/remove`, with their refusals in P2's order | `gitlab_post(route, raw, on, repos, save) -> (status, body)` | `integrations_view.host_post` (inside the function) |
| `agentflow/dashboard_ui/connect_gitlab.js` | GitLab's part of the page: paths from an address, the select, the token links, the connection line | Tasks 9 and 10 list the functions | `connect_form.js`, `connect.js`, `settings.js` |

Changed modules:

| File | Change |
|---|---|
| `gitlab_auth.py` | `store`, `forget` |
| `git_auth.py`, `doctor_gitlab.py` | `gitlab_header`; public rows, `path_row`, `connect_git_row`, `error_kind` |
| `host_setup.py` | `UnknownHost.project`, `gitlab_served`, `projects` on setup rows |
| `integrations.py`, `doctor_integrations.py` | P8's lines; `gitlab_fix` goes |
| `integrations_view.py` | `pinned_elsewhere(cfg, kind)`, the GitLab objects in `live_status`, and two helpers moved out of `dashboard.py`: `info` and `host_post` |
| `config_edit_user.py`, `config_edit.py`, `config_keys.py` | the four fields, their parsers, `turn_on_problem` |
| `host_connect.py` | the adapter choice, `check_project`, `notes` |
| `dashboard.py` | two routes, one script name; it gets shorter |

`info` and `host_post` are internal helpers that the spec's "Size limits" section asks for. They sit in `integrations_view.py`, not in `gitlab_view.py`, because P6 lets `gitlab_view.py` load only for a GitLab request.

**Order.** Tasks 1, 2 and 3 are independent. Then lines (4), status (5), settings (6), routes (7), Connect (8), the page (9, 10, 11) and the documents (12).

---

### Task 1: Store and forget a GitLab token

**Depends on:** none
**Parallel group:** A

**Files:**
- Modify: `agentflow/gitlab_auth.py` (module docstring, `_REASONS`, the keychain item inside `_read`)
- Test: `agentflow/tests/test_gitlab_auth.py`

**Interfaces:**
- Consumes: `token_store.save_keychain`, `write_file`, `remove_file`, `clear_keychain`, `keychain_tool`; `gitlab_auth.token_file`, `TOKEN`, `drop_cached`. Models: `ghe_auth.store` and `ghe_auth.forget`.
- Produces: `store(conn: GitLabConnection, token: str) -> None`; `forget(conn: GitLabConnection) -> bool`; `GitLabAuthError.kind` may be `env_source`.

- [x] **Step 1: Write the failing tests**, with the file's own connection helper and fake keychain tool

```python
SENTINEL = "GL-SENTINEL-TOKEN-store-51d0"

def test_store_and_forget_in_the_file(...):          # token: file
    gitlab_auth.store(conn, SENTINEL)
    assert gitlab_auth.token(conn) == SENTINEL and gitlab_auth.token_file(conn).exists()
    assert gitlab_auth.forget(conn) is True and gitlab_auth.forget(conn) is False

def test_the_token_file_is_owner_only(...):          # POSIX: mode 0o600; on Windows the check the file's other tests use
def test_store_and_forget_in_the_keychain(...):      # service "agentflow-gitlab", account "<hostname>/<path>"; the token is in no argv
def test_store_replaces_a_token_put_there_by_hand(...):   # written under token_file(conn), then store: token() is the new one
def test_store_and_forget_empty_the_cache(...):      # token() read before each call is not returned after it

@pytest.mark.parametrize("bad", ["", "has space", "-leading", "x" * 513, "line\nbreak"])
def test_a_malformed_token_is_refused_before_any_tool(bad, ...):
    with pytest.raises(gitlab_auth.GitLabAuthError) as caught: gitlab_auth.store(conn, bad)
    assert caught.value.kind == "malformed" and tool_calls == [] and (not bad or bad not in str(caught.value))

def test_an_env_connection_stores_and_forgets_nothing(...):
    # token "env:MY_GL": store raises kind "env_source" with no tool call; forget returns False
def test_no_keychain_tool(...):                      # keychain_tool() is None: store raises kind "no_tool"
```

- [x] **Step 2: Run tests** on `agentflow/tests/test_gitlab_auth.py`. Expected: FAIL, `gitlab_auth` has no `store`.
- [x] **Step 3: Implement** `store` and `forget`. Take the keychain item (service, account, attributes, label) out of `_read` into `_item(conn)`, so the readers and the writers use one name; the names are a storage format and don't change. Check the token before the source, and both before any tool. Correct the module docstring, which says nothing here stores a token.
- [x] **Step 4: Run tests** on the same file. Expected: PASS. It also runs in CI's `windows` job, so nothing in it may need POSIX without the file's existing guard.
- [x] **Step 5: Portability gate and ruff, then hand over.** Message: `Store and forget a GitLab token`

---

### Task 2: Doctor rows that work for an unsaved connection

**Depends on:** none
**Parallel group:** A

**Files:**
- Modify: `agentflow/git_auth.py:242` (`_gitlab_env`), `agentflow/doctor_gitlab.py:99-222`
- Test: `agentflow/tests/test_doctor_gitlab.py`, `agentflow/tests/test_git_auth_gitlab.py`

**Interfaces:**
- Consumes: `gitlab_http.get(conn, token, path, *, query=None)`, `gitlab_http.KINDS`, `gitlab_http.MESSAGES`; model `doctor_ghe.connect_git_row`.
- Produces:
  - `git_auth.gitlab_header(hostname: str, token: str) -> dict[str, str]`
  - `doctor_gitlab.valid_row(conn, token) -> tuple[Check, dict | None, str | None]`
  - `doctor_gitlab.scopes_row(conn, description, kind) -> Check`
  - `doctor_gitlab.project_row(conn, token, path, description) -> Check`
  - `doctor_gitlab.version_row(conn, token) -> Check`
  - `doctor_gitlab.path_row(conn, token, path, description) -> Check`
  - `doctor_gitlab.connect_git_row(repo: Path, conn, token) -> Check`
  - `doctor_gitlab.error_kind(row: Check) -> str | None`

- [x] **Step 1: Write the failing tests**

```python
def test_gitlab_header_is_scoped_to_the_host():
    env = git_auth.gitlab_header("gitlab.contoso.com", SENTINEL)
    # the same variables _gitlab_env gives for a connection of that host; the config key names https://gitlab.contoso.com/

def test_path_row_reads_the_project(fake):
    # projects/fabrikam%2Fapp answers a Developer: row "gitlab project" is ok, detail starts "fabrikam/app: ",
    # and one request was made for it
def test_path_row_falls_back_to_the_groups_projects(fake):
    # projects/fabrikam → 404; groups/fabrikam/projects → [{...}]: ok
    assert query_of(fake.requests[-1]) == {"include_subgroups": ["true"], "min_access_level": ["30"]}
def test_path_row_with_an_empty_group_fails(fake):   # [] → status "fail", the fix asks for the address of a project under the path
def test_path_row_with_a_group_that_is_not_visible_fails(fake):  # both 404 → "fail"
def test_path_row_quotes_a_nested_path_whole(fake):  # "fabrikam/team/app" is one segment, %2F twice

@pytest.mark.parametrize("kind", gitlab_http.KINDS)
def test_error_kind_reads_the_fixed_text_back(kind):
    text = gitlab_http.MESSAGES[kind]
    assert doctor_gitlab.error_kind(Check("gitlab project", "warn", text)) == kind
    assert doctor_gitlab.error_kind(Check("gitlab project", "fail", "fabrikam/app: " + text)) == kind
def test_error_kind_of_any_other_row_is_none(): ...  # "the role is lower than Developer" → None

def test_connect_git_row_uses_the_pasted_token(served, git_call):      # real git; no user file exists; ok
def test_connect_git_row_sends_no_header_for_the_credential_manager(...):
    # git_auth "credential_manager": no GIT_CONFIG_* of ours in the call's environment
def test_connect_git_row_shows_no_token(git_call):   # git_call.result = (128, f"fatal: {SENTINEL} refused"): SENTINEL not in the row
def test_connect_git_row_never_prompts(git_call):    # GIT_TERMINAL_PROMPT is "0"
```

In `test_doctor_gitlab.py:275`, call `valid_row` instead of `_valid_row`.

- [x] **Step 2: Run tests** on the two files. Expected: FAIL on the missing names.
- [x] **Step 3: Split `gitlab_header` out of `_gitlab_env`.** `_gitlab_env` still asks `_next_index()` before it reads the token.
- [x] **Step 4: Rename the four private row functions** and their callers; their rows don't change. Add `path_row`, `connect_git_row` and `error_kind`. `path_row` takes `path` as the project to ask for first, then as the group (§2, "With no local repository"); an error other than `not_found` is the row `project_row` gives for it. `error_kind` looks for a `MESSAGES` text at the start of `detail` or right after the first `": "`; `throttled` may have a wait after it.
- [x] **Step 5: Run tests** on the two files. Expected: PASS, with no other expected row changed.
- [x] **Step 6: Portability gate and ruff, then hand over.** Message: `Let the GitLab doctor rows check an unsaved connection`

---

### Task 3: Which GitLab projects a repository row and a connection stand for

**Depends on:** none
**Parallel group:** A

**Files:**
- Modify: `agentflow/host_setup.py:24-31, 92-108, 163-192`, `agentflow/integrations_view.py:151` (`pinned_elsewhere` only)
- Test: `agentflow/tests/test_host_setup.py`, `agentflow/tests/test_dashboard_setup.py`

**Interfaces:**
- Consumes: `integrations_gitlab.match_path(conns, hostname, project)`, `integrations_gitlab.parse_connections(kind, raw)`.
- Produces: `UnknownHost(..., project: str = "")`; `gitlab_served(repos: Iterable[SetupRepo], conns: Sequence[GitLabConnection]) -> dict[int, list[str]]`; `setup_rows` with P5's `projects`; `pinned_elsewhere(cfg: Config, kind: str = integrations.GHE) -> bool`.

- [x] **Step 1: Write the failing tests**

```python
def test_setup_rows_name_the_gitlab_projects():
    # two repositories parked on gitlab: fabrikam/Team/api and fabrikam/Team/web
    assert rows[0]["organization"] == "fabrikam/Team" and rows[0]["projects"] == ["fabrikam/Team/api", "fabrikam/Team/web"]
def test_projects_do_not_repeat_ignoring_case(): ...       # Fabrikam/api and fabrikam/API → one entry
def test_an_unknown_host_row_has_projects():               # git.contoso.com, kind None and kind "gitlab_enterprise"
def test_a_project_the_path_rule_refuses_is_left_out():    # projects == [], and the row is still there
def test_the_other_hosts_have_no_projects_field():         # github_enterprise, azure_devops: "projects" not in row

def test_gitlab_served_takes_the_longest_path():
    # connections 0 "fabrikam" and 1 "fabrikam/team"; repositories fabrikam/app, fabrikam/team/api, fabrikam-labs/x
    assert host_setup.gitlab_served(repos, conns) == {0: ["app"], 1: ["api"]}
def test_gitlab_served_ignores_other_hosts_and_repositories_with_no_origin(): ...

def test_pinned_elsewhere_takes_the_kind():
    # forge.host "gitlab": False for kind "gitlab", True for "gitlab_enterprise" and for the default; "auto": False for all
```

Update the `UnknownHost` equality cases (`test_host_setup.py:56`) and the expected rows of a GitLab or unknown kind; the `row()` helper of `test_dashboard_setup.py` gets an optional `projects`.

- [x] **Step 2: Run tests** on the two files. Expected: FAIL.
- [x] **Step 3: Implement.** The full path is `owner/repo` as `origin` spells it. A row's grouping key doesn't change; `projects` is collected as `repos` is. `gitlab_served` leaves out a connection that serves none. Correct the docstrings of `setup_rows` and `pinned_elsewhere`.
- [x] **Step 4: Run tests** on the two files and `agentflow/tests/test_host_connect.py`. Expected: PASS.
- [x] **Step 5: Portability gate and ruff, then hand over.** Message: `Name the GitLab projects of a repository that needs a connection`

---

### Task 4: The fixed lines point at Your settings

**Depends on:** Task 2

**Files:**
- Modify: `agentflow/integrations.py:103-122`, `agentflow/doctor_integrations.py:20,36`, `agentflow/doctor_gitlab.py:30,314,321`
- Test: `agentflow/tests/test_integrations.py`, `test_doctor_integrations.py`, `test_doctor_gitlab.py`, `test_doctor.py`, `test_integrations_run_gitlab.py`, `test_validate_gitlab.py`, `test_workspace_cli.py`, `test_dashboard_js_connect.py:185-212`

**Interfaces:**
- Produces: `integrations.PARKED_LINE` and `integrations.NO_GITLAB_CONNECTION_LINE` with P8's texts. `doctor_integrations.gitlab_fix` no longer exists.

- [x] **Step 1: Write the failing test**

```python
@pytest.mark.parametrize("kind, name", [("gitlab", "GitLab"), ("gitlab_enterprise", "GitLab Enterprise")])
def test_the_gitlab_lines_point_at_the_settings(kind, name):
    assert integrations.PARKED_LINE[kind] == f"This repository uses {name} (off). Turn it on in Your settings → Integrations."
    assert integrations.NO_GITLAB_CONNECTION_LINE[kind] == (
        f"{name} is on, but no connection matches this repository. Add one in Your settings → Integrations.")
```

In the doctor tests, the failing `integrations` and `gitlab connection` rows now expect `doctor_integrations.SETTINGS_FIX`.

The page links any line that names Your settings → Integrations, so two page tests change here too: `test_a_gitlab_banner_has_no_link` now expects the "Open Integrations" link, and in `test_the_picker_badge_does_not_pick_the_repository` a click on the GitLab badge (still "parked") opens Integrations. Task 11 gives both their final words.

- [x] **Step 2: Run tests** on the eight files. Expected: FAIL on the old texts.
- [x] **Step 3: Implement**: change the four texts, delete `gitlab_fix`, use `SETTINGS_FIX` in its three places. Search the tests for literal copies of the old texts (`in your user config`, `under gitlab`) and correct only those that quote these lines.
- [x] **Step 4: Run tests** on the eight files and `agentflow/tests/test_host_setup.py`. Expected: PASS.
- [x] **Step 5: Portability gate and ruff, then hand over.** Message: `Point the GitLab lines at Your settings`

---

### Task 5: The status of GitLab connections

**Depends on:** Task 3, Task 4

**Files:**
- Create: `agentflow/gitlab_status.py`
- Modify: `agentflow/integrations_view.py:158` (`live_status`), `agentflow/dashboard.py:1161-1169` (`/api/info`)
- Test: `agentflow/tests/test_gitlab_status.py` (new), `agentflow/tests/test_dashboard_gitlab.py` (new), `agentflow/tests/test_integrations_run_gitlab.py:431`

**Interfaces:**
- Consumes: `ghe_status.log_matches`; `host_setup.gitlab_served`; `pinned_elsewhere(cfg, kind)`.
- Produces: `gitlab_status.status(...)` and `gitlab_status.turn_on_allowed(...)` (P6); `integrations_view.info(on: Switches) -> dict[str, bool]`, the `integrations` object of `/api/info` with all five switches (P4); P3's `integrations.gitlab` and `integrations.gitlab_enterprise`.

- [x] **Step 1: Write the failing tests** in `test_gitlab_status.py` (no file, no fake server)

```python
CONN = {"path": "Fabrikam/Team", "token": "keychain"}
def line(event, at="2026-12-27T10:00:00Z", **over):
    return {"event": event, "at": at, "host": "gitlab.com", "org": "fabrikam/team", **over}

@pytest.mark.parametrize("lines, expected", [
    ([], False),
    ([line("gitlab_connection_tested", ok=True)], True),
    ([line("gitlab_connection_tested", ok=False)], False),
    ([line("gitlab_connection_tested", ok="true")], False),   # exactly true
    ([line("gitlab_token_replaced")], True),
    ([line("gitlab_token_replaced"), line("gitlab_connection_tested", at=LATER, ok=False)], False),
    ([line("gitlab_token_replaced"), line("gitlab_token_removed", at=LATER)], False),
    ([line("ghe_connection_tested", ok=True)], False),        # another host's event
    ([line("gitlab_connection_tested", ok=True, host="gitlab.contoso.com")], False),
    ([line("gitlab_connection_tested", ok=True, org="fabrikam")], False),  # the parent group is another connection
])
def test_turn_on_allowed_table(lines, expected):
    assert gitlab_status.turn_on_allowed("gitlab", [CONN], lines) is expected

def test_a_set_variable_does_not_turn_it_on(monkeypatch): ...   # token "env:MY_GL", MY_GL set, no line → False
def test_one_passing_connection_is_enough(): ...                # two listed, the second passed → True
@pytest.mark.parametrize("raw", [None, "x", {}, [1], [{"path": "../x"}]])
def test_a_connections_value_that_is_no_list_allows_nothing(raw): ...
@pytest.mark.parametrize("hostile", ["x", {"event": 7}, {**line("gitlab_connection_tested", ok=True), "org": ["fabrikam/team"]}])
def test_a_hostile_log_line_is_ignored(hostile): ...            # no exception, False

def test_status_lists_the_valid_entries():
    # [CONN, {"path": "../bad", "token": "file"}, {"path": "contoso", "token": "file"}], enabled False
    assert [c["index"] for c in got["connections"]] == [0, 2] and got["enabled"] is False
    # and each has exactly the keys kind, index, hostname, path, token, git_auth, stored, checked_at, scopes, repos
@pytest.mark.parametrize("scopes, shown", [(["api"], ["api"]), ([], []), (None, None), (["api", 3], None), ("api", None)])
def test_scopes_are_shown_only_in_the_known_shapes(scopes, shown): ...
```

- [x] **Step 2: Write the failing HTTP tests** in `test_dashboard_gitlab.py`, on the `add_repo` and `serve` fixtures of `test_dashboard_setup.py`

```python
def test_info_names_the_five_switches(...):     # the integrations object of /api/info, gitlab True, the rest as the user file says
def test_the_gitlab_objects_are_always_there(...):
    # no gitlab key in the user file: both are {"enabled": False, "connections": []}
def test_connections_are_listed_with_the_switch_off(...):       # and `repos` names what the longest path serves
def test_a_pinned_repository_is_served_by_no_gitlab_connection(...):
def test_a_user_file_that_cannot_be_read_gives_empty_lists(...):
def test_status_loads_no_gitlab_client(...):    # a fresh process, both switches off: gitlab_auth and gitlab_http not in sys.modules
```

Replace the switch assertions of `test_the_page_shows_the_pair_and_no_new_switch` with the five names, and rename it `test_the_page_shows_the_pair_and_the_switches`.

- [x] **Step 3: Run tests** on the three files. Expected: FAIL, no module `gitlab_status`.
- [x] **Step 4: Implement `gitlab_status.py`.** Import `integrations_gitlab`, `host_setup` and `ghe_status` only. The newest line is picked and `stored` and `checked_at` are filled by GitHub Enterprise's rules (`ghe_status`).
- [x] **Step 5: Wire it.** `live_status` adds the two objects as it adds `setup`, passing each kind the repositories `pinned_elsewhere(cfg, kind)` doesn't leave out. It reads the log also when a GitLab connection is listed. Move the `/api/info` dict into `integrations_view.info`; `test_host_seams` allows no `"gh"` constant there. `wc -l agentflow/dashboard.py` must print less than 1845.
- [x] **Step 6: Run tests** on the three files and `agentflow/tests/test_dashboard_setup.py agentflow/tests/test_dashboard_ghe.py agentflow/tests/test_switches.py`. Expected: PASS.
- [x] **Step 7: Portability gate and ruff, then hand over.** Message: `Show the GitLab connections in the user settings reply`

---

### Task 6: The four fields and the turn-on rule

**Depends on:** Task 5

**Files:**
- Modify: `agentflow/config_edit_user.py:64-88`, `agentflow/config_edit.py:73-82, 1348, 1359-1373`, `agentflow/config_keys.py:140-144`, `docs/agentflow-playbook.md:1006-1009`
- Test: `agentflow/tests/test_config_edit.py`, `agentflow/tests/test_config_edit_user.py:40-47`

**Interfaces:**
- Consumes: `gitlab_status.turn_on_allowed`, `ghe_status.turn_on_allowed`, `integrations_view.read_log`.
- Produces: `config_edit_user.turn_on_problem(candidate: dict, changes: Sequence[dict]) -> str | None`; the four keys in `USER_FIELD_KEYS`; `connection_problem` for both GitLab lists.

- [x] **Step 1: Write the failing tests**, one per key and one per refusal

```python
REFUSAL = "Connect a host first: press Connect in Your settings → Integrations"

@pytest.mark.parametrize("kind", ["gitlab", "gitlab_enterprise"])
class TestGitlabFields:
    def test_enabled_needs_a_passing_check(self, kind): ...        # Refused, str == REFUSAL; after a passing log line: saved as true
    def test_a_set_variable_is_not_enough(self, kind, monkeypatch): ...
    def test_a_later_failed_check_refuses(self, kind): ...
    def test_enabled_can_go_off(self, kind): ...                   # with github on: no log line needed
    def test_connections_are_saved(self, kind): ...                # the YAML holds the list as sent
    def test_a_bad_path_names_the_key_only(self, kind): ...        # f"{kind}.connections[0].path" in the message, the value isn't
    def test_a_token_shaped_value_is_refused(self, kind): ...      # token: "glpat-…" → refused, the value isn't in the message

def test_the_last_of_five_switches_stays_on(): ...                 # only gitlab on: turning it off → integrations.BOTH_OFF
def test_turn_on_problem_looks_only_at_a_switch_going_on():
    assert config_edit_user.turn_on_problem({"gitlab": {"connections": []}}, [{"key": ["gitlab", "enabled"], "value": False}]) is None
    assert config_edit_user.turn_on_problem({}, [{"key": ["github", "enabled"], "value": True}]) is None
```

The four fields have §7's labels and kinds: "GitLab" and "GitLab Enterprise" (`bool`); "GitLab connections" (`records`, fields `path, token, git_auth`) and "GitLab Enterprise connections" (`records`, fields `hostname, path, token, git_auth`), both with `max` 32. Assert them in one test, placed after `github_enterprise.connections` in Integrations. Replace `test_a_gitlab_key_is_protected_and_not_on_the_page` with its opposite. A pack that sets one of the keys is still a `validate` error: keep that test as it is.

- [x] **Step 2: Run tests** on the two files. Expected: FAIL.
- [x] **Step 3: Implement.** Add the fields and the two parsers (`functools.partial(integrations_gitlab.parse_connections, kind)`); take the four keys out of `_PROTECTED_KEYS` and out of `config_keys`' `Locked` loop. Move the GitHub Enterprise rule into `turn_on_problem` with its text and its use of `os.environ`; `config_edit` raises `Refused` with the text it returns. Keep the imports of the status modules inside the function. `wc -l agentflow/config_edit.py` must print less than 1554.
- [x] **Step 4: Correct playbook §14** for the four keys: "Protected. Not on the Settings page" goes, and each names its field in Your settings → Integrations. `test_invariants.py` reads these lines.
- [x] **Step 5: Run tests** on the two files and `agentflow/tests/test_ghe_status.py agentflow/tests/test_validate_gitlab.py`. Expected: PASS.
- [x] **Step 6: Portability gate, ruff and `bin/agentflow validate` (`0 warnings`), then hand over.** Message: `Put the GitLab switches and connections on the Settings page`

---

### Task 7: Check again and Remove

**Depends on:** Task 1, Task 2, Task 3, Task 5, Task 6

**Files:**
- Create: `agentflow/connect_gitlab.py` (`check_rows` only), `agentflow/gitlab_view.py`
- Modify: `agentflow/integrations_view.py` (`host_post`), `agentflow/dashboard.py:241-248, 1472-1526`
- Test: `agentflow/tests/test_connect_gitlab.py` (new), `agentflow/tests/test_dashboard_gitlab.py`, `agentflow/tests/test_host_seams.py:361`, `agentflow/tests/test_integrations_run_gitlab.py:560` (`ABSENT`)

**Interfaces:**
- Consumes: Task 2's rows, `gitlab_served`, `pinned_elsewhere`, `gitlab_auth.token` and `forget`, `integrations_view.parse_body`, `append_log`, `BODY_MAX`, `NEEDS_CONFIRM`, `USER_FILE_UNREADABLE`.
- Produces:
  - `connect_gitlab.PROJECTS_MAX = 10` and `connect_gitlab.check_rows(conns, listed, token, repos, check_project="") -> tuple[list[tuple[str, Check]], list[str] | None]`. `conns` are members of `listed`, so `index` means the same in both.
  - `gitlab_view.gitlab_post(route, raw, on, repos, save) -> tuple[int, dict]`
  - `integrations_view.host_post(path: str, raw: bytes, on: Switches, repos: Repos, preview: Send, save: Send) -> tuple[int, dict]`: answers `connect`, the three `ghe/*` and the two `gitlab/*` routes. Each module is imported for its own route.

- [x] **Step 1: Write the failing tests of `check_rows`** in `test_connect_gitlab.py`, on `FakeGitLab` for both kinds. Take the `World` of `test_host_connect.py` as the model, and clear `integrations_run._ORIGINS` and `gitlab_auth._CACHE` around each test. Stub `doctor_gitlab.connect_git_row` here; Task 2 tested the real one.

```python
def names(rows): return [(path, row.name, row.status) for path, row in rows]

def test_the_rows_of_a_green_path(kind, world):
    assert names(rows) == [("", "gitlab token valid", "ok"), ("", "gitlab scopes", "ok"), ("", "gitlab version", "ok"),
                           ("fabrikam", "gitlab project", "ok"), ("fabrikam", "gitlab git auth", "ok")]
    assert scopes == ["api"] and rows[3][1].detail.startswith("fabrikam/app: ")

@pytest.mark.parametrize("status", [429, 500, 404])   # and a closed port
def test_a_token_that_could_not_be_checked_fails_and_ends_the_list(status, world): ...   # one row, one request
def test_an_expiry_within_seven_days_stays_a_warning(world): ...
def test_unreadable_scopes_fail(world): ...           # scopes is None
def test_a_missing_api_scope_fails(world): ...        # scopes == []
@pytest.mark.parametrize("version", ["15.5.0", "junk"])   # and a 500 for the version request
def test_the_version_never_fails_and_never_ends_the_list(version, world): ...
def test_an_unreadable_role_fails(world): ...
def test_a_project_that_could_not_be_reached_ends_the_list(world):
    # 429 on the first of two repositories: no request for the second
def test_a_project_that_is_not_visible_does_not_end_the_list(world): ...   # the second repository still has its row
def test_ten_projects_and_a_note(world):
    # 12 repositories: 10 "gitlab project" rows by name, then ("fabrikam", "gitlab project", "warn") whose detail holds "2"
def test_the_longest_listed_path_takes_the_repository(world):
    # listed fabrikam and fabrikam/team, conns [fabrikam]: fabrikam/team/api is not asked for
def test_git_is_not_tried_with_ssh_origins_only(world): ...          # project row ok, git row "warn"
def test_no_repository_uses_check_project(world):     # path fabrikam, check_project fabrikam/app: GET projects/fabrikam%2Fapp
def test_no_repository_and_no_check_project_uses_the_path(world): ...
def test_check_project_of_another_path_is_not_used(world): ...       # conns [contoso], check_project fabrikam/app
def test_unreadable_and_pinned_repositories_are_left_out(world):     # a deleted folder, cfg None, forge.host "github": the rest is checked
def test_no_row_holds_the_token(world): ...           # every failure above, repr(rows)
```

- [x] **Step 2: Write the failing route tests** in `test_dashboard_gitlab.py`

```python
def test_test_answers_the_rows_and_logs_one_line(...):
    # {"ok": True, "checks": [...]}, each row exactly name, status, detail, fix; last line gitlab_connection_tested, ok True, scopes ["api"]
def test_a_failed_check_logs_ok_false(...): ...
def test_an_unreadable_stored_token_is_one_row_and_no_line(...): ...
def test_test_with_the_switch_off_reads_nothing(...):
    # 409 "GitLab is off; press Connect to check the connection"; fake.requests == [], the token reader is not called
def test_remove_drops_the_entry_then_the_token(...):  # answer has sha256 and token_forgotten True; one gitlab_token_removed line
def test_remove_works_with_the_switch_off(...): ...
def test_remove_of_an_env_connection(...):            # token_forgotten False and no line
def test_remove_when_the_token_cannot_be_forgotten(...):   # entry gone, 200, token_forgotten False, error is the store's fix
def test_the_last_valid_connection_stays_while_on(...):
    # 409 "Turn GitLab off first, or add another connection."; with a refused entry beside it too; the file is unchanged
def test_remove_leaves_a_refused_entry_as_written(...): ...    # two valid and one refused entry: one valid goes
def test_a_stale_hash_forgets_nothing(...):           # 409 and the token is still stored
@pytest.mark.parametrize("path, other", [("fabrikam", "fabrikam/team"), ("fabrikam/team", "fabrikam")])
def test_remove_and_test_take_the_exact_path(path, other, ...): ...   # the other entry and its token are untouched
def test_a_path_under_a_listed_group_is_not_listed(...): ...   # only fabrikam listed, fabrikam/team asked: 400
```

One parametrised test covers P2's refusal order: a body with two faults answers the earlier one, for each neighbouring pair of 1 to 8. Texts 5, 7 and 8 are checked for both kinds. `POST /api/user-config/gitlab/token` answers as any unknown route does (D5). A POST without the page token is refused for both routes, as `test_dashboard_ghe.py` checks its own.

**Security check:** one helper, used by every test of this file, posts and then searches the reply, the user file, `integrations.log` and the captured output for the sentinel.

- [x] **Step 3: Run tests** on `test_connect_gitlab.py` and `test_dashboard_gitlab.py`. Expected: FAIL.
- [x] **Step 4: Implement `check_rows`** by §2. The repositories come from `origin` parsed with the hostnames of `listed`, then `gitlab_served`; one that raises is left out. A `warn` becomes `fail` (D9) when `valid_row` gave an error kind, when the scopes couldn't be read, and for every `gitlab project` row; the expiry, version, git and "left out" rows stay `warn`. The fixes stay `doctor`'s.
- [x] **Step 5: Implement `gitlab_view.py`** with P2's texts as constants. A listed connection is found by equal hostname and path, never by `match_path`. `remove` follows `ghe_remove`: the save first, then `forget`.
- [x] **Step 6: Route it.** Move the body of `Dashboard._ghe_post` that picks a module into `integrations_view.host_post`, and write `GHE_ROUTES` out by name (it is a slice of the last three `USER_ROUTES` today) with the two new routes. `wc -l agentflow/dashboard.py` must print less than 1845.
- [x] **Step 7: Update the fences.** `test_host_seams.py:361` gains `gitlab_view.py`; `ABSENT` gains `connect_gitlab` and `gitlab_view`.
- [x] **Step 8: Run tests** on the four files and `agentflow/tests/test_dashboard_ghe.py agentflow/tests/test_dashboard_connect.py`. Expected: PASS.
- [x] **Step 9: Portability gate and ruff, then hand over.** Message: `Check and remove a GitLab connection from the dashboard`

---

### Task 8: Connect GitLab in one request

**Depends on:** Task 7

**Files:**
- Modify: `agentflow/connect_gitlab.py` (`GitLabAdapter`), `agentflow/host_connect.py:30-48, 68-101, 128-141, 217-249`, `agentflow/connect_azure.py` (`notes = False`)
- Test: `agentflow/tests/test_connect_gitlab.py`, `agentflow/tests/test_dashboard_gitlab.py`, `agentflow/tests/test_host_connect.py`, `agentflow/tests/test_host_seams.py:361`

**Interfaces:**
- Consumes: `check_rows`, `gitlab_auth.store`, `forget` and `token`; `host_connect.token_source`, `swap_token`, `not_stored`, `Refused`, `NotStored`; `ghe_checks.connect_fix`; `doctor_gitlab.error_kind`, `_tls_fix`.
- Produces: `connect_gitlab.GitLabAdapter`; `Adapter.notes: bool`; `check_project` in the request and `notes` in the reply (P1).

- [ ] **Step 1: Write the failing tests** in `test_connect_gitlab.py`, for both kinds where it can

```python
def test_connect_from_an_empty_user_file(kind, world):
    status, answer = world.connect()
    assert status == 200 and answer["ok"] is True
    assert answer["connected"] == [f"{HOSTNAMES[kind]}/fabrikam"] and answer["ready"] == ["app"] and "notes" not in answer
    assert user_file()[kind] == {"enabled": True, "connections": [EXPECTED[kind]]}     # hostname first for Enterprise, no git_auth
    # doctor's gitlab rows are all ok afterwards; log: gitlab_connection_tested, then gitlab_token_replaced

@pytest.mark.parametrize("body, text", REFUSALS)       # each new text of P1, and `project` → PROJECT_REFUSED, az_cli → SIGN_IN_REFUSED
def test_a_request_that_is_refused_asks_nothing(body, text, world):   # 400, fake.requests == [], no log line, nothing stored
def test_a_host_of_github_enterprise_is_refused_first(world): ...
def test_check_project_is_never_saved(world): ...      # not in the user file, nor in the log

@pytest.mark.parametrize("answers, name, fix, action", FAILURES)      # one entry per row of §2's fix table
def test_a_failure_saves_and_stores_nothing(answers, name, fix, action, world):
    assert answer["ok"] is False and world.saver.previews == [] and world.saver.saves == [] and stored(conn) is None
    assert (row["name"], row["fix"], row.get("action")) == (name, fix, action)
def test_notes_are_the_warn_rows(world):               # expiry, old version and SSH only: saved, three notes in that order

def test_an_entry_is_updated_in_place(world):          # "Fabrikam" keeps its spelling, its place and its git_auth; the rest is unchanged
def test_a_refused_entry_stays_as_written(world): ...
def test_reconnecting_a_group_leaves_its_subgroup_alone(world): ...   # entries and stored tokens of fabrikam/team, and the reverse
def test_two_paths_share_one_token(world): ...         # both stored, both logged, connected in request order
def test_moving_to_the_file_forgets_the_keychain(world): ...          # only after the save; a failed save leaves it
@pytest.mark.parametrize("answer", [(409, {"error": "changed"}), (400, {"error": "x"}), RuntimeError("disk")])
def test_a_failed_save_puts_the_old_token_back(answer, world): ...    # and no gitlab_token_replaced line
def test_the_second_token_cannot_be_stored(world):     # row "gitlab token store" of the 2nd path; the 1st path's old token is back; no save
def test_no_keychain_offers_the_file(world): ...       # `gitlab token store`, action use_file, nothing saved
def test_an_environment_variable(world): ...           # entry token "env:MY_GL"; nothing stored; no gitlab_token_replaced line
def test_an_unset_variable_is_one_row(world): ...      # `gitlab token`, organization ""
def test_ready_leaves_out_a_repository_of_a_narrower_connection(world): ...
def test_the_credential_manager_is_saved_and_gets_no_header(world): ...
```

In `test_host_connect.py`: `check_project` with `github_enterprise` or `azure_devops` answers `check_project is for GitLab only`; a warning row for GitHub Enterprise gives a reply with no `notes` key; the `KIND_REFUSED` case uses a kind that doesn't exist. In `test_dashboard_gitlab.py`: one connect over HTTP per kind, then a turn-off and a turn-on of the switch by a plain save, and the sentinel search; a body over 4096 bytes answers 400.

- [ ] **Step 2: Run tests** on the three files. Expected: FAIL, `this version can't connect that kind of host`.
- [ ] **Step 3: Extend `host_connect.py`.** `_KEYS` gains `check_project`; `adapter` imports `connect_gitlab` for the two kinds; `_apply` adds `notes`, the `warn` rows, when the adapter's `notes` is true and there are any. `notes` is false on the other two adapters.
- [ ] **Step 4: Implement `GitLabAdapter`** on the model of `_Ghe`, with these differences:
  - `passing = ("ok", "warn")`, `notes = True`. `targets` checks every text of P1 and, for `gitlab_enterprise`, reads the user file for the hosts of GitHub Enterprise connections. A file it can't read is no refusal here: `connect` answers `USER_FILE_UNREADABLE` itself right after.
  - An existing entry is found by equal hostname and path, never by `match_path`.
  - `checks` gives `check_rows` the connections as they stand in the **new** list, parsed from the entries it would write, so `index` and the longest path are right. Then it puts Connect's fix and action on each `fail` row.
  - `ready` takes the names `gitlab_served` gives the connected paths in that new list.
- [ ] **Step 5: Add `connect_gitlab.py`** to `test_host_seams.py:361`.
- [ ] **Step 6: Run tests** on the four files and `agentflow/tests/test_connect_azure.py agentflow/tests/test_dashboard_connect.py`. Expected: PASS, with no expected reply of the other hosts changed.
- [ ] **Step 7: Portability gate and ruff, then hand over.** Message: `Connect GitLab with one request`

---

### Task 9: The Connect form for GitLab

**Depends on:** Task 8

**Files:**
- Create: `agentflow/dashboard_ui/connect_gitlab.js`
- Modify: `agentflow/dashboard_ui/connect_form.js`, `agentflow/dashboard_ui/connect.js:29-40` (`connectable`, `setupHint`), `agentflow/dashboard.py:216-218` (`UI_SCRIPTS`: `connect_gitlab.js` right after `connect_form.js`)
- Test: `agentflow/tests/test_dashboard_js_connect_gitlab.py` (new), `test_dashboard_js_connect_form.py:109, 189-215`, `test_dashboard_js_connect.py:74-92`, `test_dashboard.py:487`, and the script lists of `test_dashboard_js.py:3906` and `test_dashboard_js_connect_azure.py:450`

**Interfaces:**
- Consumes: the request and reply of Task 8; a setup row's `projects`; `connectSelect`, `connectInput`, `tokenPageLink`, `setupRows`.
- Produces, in `connect_gitlab.js` (the first four are pure and touch no DOM):
  - `isGitlab(kind) -> bool`: both kinds
  - `gitlabPaths(source) -> {hostname, paths: [string], chosen, project} | null`: `source` is an address or a setup row; `paths` runs from the longest to the shortest; `project` is the full path that may be one project, or null
  - `gitlabTokenPages(hostname, path, project) -> [{text, href}]`: the two links; `[]` for a name a URL can't safely hold
  - `gitlabOtherPaths(data, kind, hostname, path) -> [{organization, count}]`
  - `gitlabPicker(onchange) -> {node, offer(found), path()}`: the select "This token covers"

- [ ] **Step 1: Write the failing tests** in `test_dashboard_js_connect_gitlab.py`, with the `PAGE`, `row`, `data` and `run` pattern of `test_dashboard_js_connect_form.py`

```python
@pytest.mark.parametrize("address, paths, chosen", [
    ("https://gitlab.com/team/backend/api.git", ["team/backend/api", "team/backend", "team"], "team/backend"),
    ("git@gitlab.example.org:team/api.git", ["team/api", "team"], "team"),
    ("https://gitlab.com/groups/team/backend/-/issues", ["team/backend", "team"], "team/backend"),
    ("https://gitlab.com/team", ["team"], "team"),
    # copied from the address bar
    ("https://GitLab.com/team/backend/api/-/merge_requests/3?tab=diffs#note_1", ["team/backend/api", "team/backend", "team"], "team/backend"),
    ("https://gitlab.com/team/backend/api/-/blob/main/a%20b.py", ["team/backend/api", "team/backend", "team"], "team/backend"),
    ("https://gitlab.com/team/backend/api/", ["team/backend/api", "team/backend", "team"], "team/backend"),
    ("ssh://git@gitlab.example.org:2222/team/api.git", ["team/api", "team"], "team"),
])
def test_the_paths_of_an_address(address, paths, chosen): ...

@pytest.mark.parametrize("address", ["https://altssh.gitlab.com/team/api", "https://gitlab.com/", "https://gitlab.com/../x",
                                     "https://user:p@ss@gitlab.com/team/api", "junk"])
def test_an_address_that_offers_nothing(address): ...       # null, the button is off

def test_a_setup_row_offers_its_projects_its_group_and_the_groups_above(): ...   # its group preselected
def test_the_options_say_what_they_cover():
    # "Only team/backend/api", "team/backend and everything under it", "team and everything under it"
def test_the_two_token_links():
    # .../-/user_settings/personal_access_tokens?name=agentflow&scopes=api
    # path team/backend: .../groups/team/backend/-/settings/access_tokens
    # "Only team/backend/api": .../team/backend/api/-/settings/access_tokens; the one-name "team": the group form
    # both target=_blank, rel="noopener noreferrer"; the link texts and the line above them are §1's
def test_an_unknown_host_reads_the_path_after_the_kind_is_picked(): ...   # GitHub Enterprise picked first: no select; then GitLab
def test_the_request():
    # {kind: "gitlab", hostname: "gitlab.com", organizations: ["team/backend"], check_project: "team/backend/api",
    #  sign_in: "token", token: SENTINEL, store: "keychain", git_auth: "token", base_sha256}; a pasted " token\n" is trimmed
def test_a_group_address_sends_no_check_project(): ...
def test_check_project_is_never_sent_for_another_host(): ...
def test_other_paths_start_unticked_and_covered_ones_are_not_offered(): ...
def test_changing_the_path_redraws_the_links_and_the_boxes_and_keeps_the_token(): ...
def test_replace_token_fixes_kind_host_and_path(): ...      # openConnect({kind, hostname, path, token, git_auth}): address disabled, no select
def test_the_notes_are_shown_after_a_connect(): ...         # under "Ready to run", as text
def test_no_keychain_is_offered_without_one(): ...
def test_the_token_field_is_empty_after_success_and_after_closing(): ...
```

Change the old cases that say GitLab can't be connected: the two setup rows now have a **Connect** button and no hint.

- [ ] **Step 2: Run tests** on the six files, with `-k "connect or script or innerhtml or ui"` for `test_dashboard.py` and `test_dashboard_js.py`. Expected: FAIL.
- [ ] **Step 3: Implement `connect_gitlab.js`** by §1. Only `gitlab.com` itself is the `gitlab` kind. The path is cut at `/-/`, a leading `groups/` before such a page is dropped, then a final `.git`. An address may be a subgroup, so its longest path has the "Only" label unless the address was a `groups/` page or has one name.
- [ ] **Step 4: Call it from `connect_form.js`.** For a GitLab kind, `state.info.organization` is the picker's path, and the scopes line, links, boxes, request and replace start come from `connect_gitlab.js`. Replace reads the kind from `start.kind`. `use_file` and `open_token_page` work as they do now, the second with the personal page. `wc -l` of `connect_form.js` must be 500 or less.
- [ ] **Step 5: Run tests** as in Step 2. Expected: PASS, also for the GitHub Enterprise and Azure DevOps cases.
- [ ] **Step 6: Portability gate and ruff, then hand over.** Message: `Offer GitLab in the Connect form`

---

### Task 10: The connection lines

**Depends on:** Task 9

**Files:**
- Modify: `agentflow/dashboard_ui/connect_gitlab.js`, `agentflow/dashboard_ui/connect.js:185-319`, `agentflow/dashboard_ui/connect_form.js` (keeps the notes), `agentflow/dashboard_ui/settings.js:383`, `agentflow/dashboard_ui/user_settings.js:14`
- Test: `agentflow/tests/test_dashboard_js_connect_gitlab.py`, `agentflow/tests/test_dashboard_js_connect.py`

**Interfaces:**
- Consumes: P3's objects; the routes of Task 7; `lineNodes`, `connectionButton`, `confirmRemove`, `checkAgain`, `CONN_BROKEN` in `connect.js`.
- Produces: `gitlabRow(rec, index, status, broken, readonly, kind)`; `keepGitlabNotes(connected, notes)`, in memory until the page is reloaded.

- [ ] **Step 1: Write the failing tests**, for both kinds

```python
def test_a_line_shows_the_connection():     # "gitlab.com / fabrikam/team", "Serves api, web", the token's place, the last check
def test_the_actions_of_a_line(): 
    # on: Check again, Replace token, Remove; off: no Check again; env:NAME: no Replace token
def test_a_refused_entry_has_no_action(): ...
def test_check_again_posts_the_pair_and_shows_the_rows(): ...   # {"kind", "hostname", "path"} to /api/user-config/gitlab/test
def test_a_check_that_fails_shows_the_409_text(): ...
def test_remove_asks_first():               # nothing is posted before the confirmation; then confirm: true and base_sha256
def test_the_last_connection_text_is_a_message():
    # "Turn GitLab off first, or add another connection." and the Enterprise text: not "changed on disk", the settings are not read again
def test_a_token_left_behind_is_shown(): ...     # `error` of a 200 remove
def test_the_notes_stay_on_the_line(): ...  # after a connect with notes, for that connection only
def test_a_hostile_path_is_text(): ...      # path "<img src=x>" comes out as a text node
```

- [ ] **Step 2: Run tests** on the two files. Expected: FAIL.
- [ ] **Step 3: Implement** on the model of `gheRow`. `settings.js` picks the row by the key (GitHub Enterprise, the two GitLab lists, else Azure DevOps). `confirmRemove` takes the "last connection" texts as a list. `gitlabShown` works as `gheShown` does.
- [ ] **Step 4: Run tests** on the two files and `agentflow/tests/test_dashboard_js_connect_form.py agentflow/tests/test_dashboard_js_connect_azure.py`. Expected: PASS.
- [ ] **Step 5: Portability gate and ruff, then hand over.** Message: `Show the GitLab connections with their actions`

---

### Task 11: Badges, merge request links and words

**Depends on:** Task 10

**Files:**
- Modify: `agentflow/dashboard_ui/repos.js:38-64`, `run.js:169-176, 248, 266`, `board.js:39-44, 101, 599`, `core.js:217-223`, `drawer.js:39`, `files.js:10`
- Test: `agentflow/tests/test_dashboard_js_connect_gitlab.py`, `test_dashboard_js.py:3956`, `test_dashboard_js_connect.py:185-212`, `test_dashboard_js_connect_form.py:505`, `test_dashboard_gitlab.py`

**Interfaces:**
- Consumes: Task 4's lines; `/api/info`'s five switches (Task 5); `ui.hosts.forge`; `pr_link` and `pr_url` of a run.
- Produces: in `repos.js`, `prWords(forge) -> {short, long}`: `{short: "MR", long: "merge request"}` for both GitLab kinds, `{short: "PR", long: "pull request"}` for every other value and for none. `runPrNode(link, url)`.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("line, badge", [
    (integrations.PARKED_LINE["gitlab"], "needs GitLab (off)"),
    (integrations.PARKED_LINE["gitlab_enterprise"], "needs GitLab Enterprise (off)"),
    (integrations.NO_GITLAB_CONNECTION_LINE["gitlab"], "needs a GitLab connection"),
    (integrations.NO_GITLAB_CONNECTION_LINE["gitlab_enterprise"], "needs a GitLab Enterprise connection"),
])
def test_a_parked_gitlab_repository_says_what_it_needs_and_opens_the_form(line, badge): ...

def test_the_run_link_follows_pr_link_only():
    # GitHub off, pr_link set: an <a> with text "MR ↗" (gitlab) or "PR ↗" (azure_repos), href the link, target and rel set
    # pr_link null: a <span> "MR " + pr_url with no href, also with GitHub on
def test_the_words_of_each_place():     # §6's table, once with forge "gitlab", once "gitlab_enterprise", once "github"
def test_no_forge_known_says_pull_request(): ...                # ui.hosts null
def test_the_files_key_stays(): ...     # `GROUP_ORDER` and the reply keep the key "pull request"; only its heading changes
```

In `test_dashboard_gitlab.py`: a run whose stored URL is `https://gitlab.com/fabrikam/team/api/-/merge_requests/7` has that `pr_link` with GitHub off; the same URL on another host gives `pr_link` null. `test_pr_link_text_when_github_off` becomes the new rule. The two GitLab cases Task 4 changed in `test_dashboard_js_connect.py` now expect the **Connect** link and the new badge text.

- [ ] **Step 2: Run tests** on `test_dashboard_js_connect_gitlab.py`, `test_dashboard_js_connect.py`, `test_dashboard_js_connect_form.py` and `test_dashboard_gitlab.py`, then `agentflow/tests/test_dashboard_js.py -k "pr_link or parked or done or files"`. Expected: FAIL.
- [ ] **Step 3: Implement** by §6. `hostSwitches` gains both GitLab switches, and `connectsByForm` both kinds. `run.js` calls `runPrNode` when there is a `pr_link` or a `pr_url`, and looks at no switch. `board.js` (899 lines) may not cross 1,000.
- [ ] **Step 4: Run tests** as in Step 2. Expected: PASS.
- [ ] **Step 5: Portability gate and ruff, then hand over.** Message: `Say merge request on GitLab repositories`

---

### Task 12: Documents and version

**Depends on:** Task 1, Task 2, Task 3, Task 4, Task 5, Task 6, Task 7, Task 8, Task 9, Task 10, Task 11

**Files:**
- Modify: `docs/agentflow-playbook.md` (§12, lines 758-778; §14, lines 1006-1019; line 2351), `docs/feature-map.md:261-266`, `ARCHITECTURES.md:331-336`, `CLAUDE.md` (the seam sentence), `docs/specs/agentflow-connect-hosts.md` (C1 at 94, C3 at 157), `docs/large-files.md:11,15`, `CHANGELOG.md`, `pyproject.toml:7`, `agentflow/pack.py:27`
- Test: `agentflow/tests/test_feature_map.py`, `agentflow/tests/test_packaging.py`

**Interfaces:** none; no code but the version.

- [ ] **Step 1: Write the documents**
  - Playbook §12: the parked and unknown-host rows quote P8's lines and point at **Connect**. §14: "Storing a GitLab token by hand" becomes the way for a machine with no browser, and a connection written by hand needs one Connect, or `enabled: true` in the file, to be switched on.
  - Feature map, entry `gitlab` (its id stays): Files loses "Nothing is on the Settings page yet"; Dashboard names Your settings → Integrations → **Connect**, Check again, Replace token and Remove; Code gains `connect_gitlab.py`, `gitlab_view.py`, `gitlab_status.py` and `connect_gitlab.js`.
  - `ARCHITECTURES.md`: the three modules in the module map, with who may import them.
  - `CLAUDE.md`: `connect_gitlab.py` and `gitlab_view.py` join the modules that may import `gitlab_auth` or `gitlab_http`, exactly as `test_host_seams.py:361` lists them.
  - connect-hosts C1 gains `projects`; C3 gains `check_project`, `notes` and the two kinds.
  - `docs/large-files.md`: the new counts of `dashboard.py` and `config_edit.py` from `wc -l`.
- [ ] **Step 2: Raise the version** in `pyproject.toml` and `agentflow/pack.py` to the next minor past the one on `main` (`3.120` at the base commit, so `3.121`). In `CHANGELOG.md`, rename `## [Unreleased]` to `## [3.121] - 2026-12-27` with a new empty `## [Unreleased]` above it. The entry has three lines: Added (Connect for GitLab, with Check again, Replace token and Remove), Changed (the parked lines, and "merge request" on GitLab repositories), Fixed (an Azure DevOps pull request is a link while GitHub is off).
- [ ] **Step 3: Run tests** on `agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py`. Expected: PASS.
- [ ] **Step 4: Run the slice's own tests once together**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_connect_gitlab.py agentflow/tests/test_dashboard_gitlab.py agentflow/tests/test_gitlab_status.py agentflow/tests/test_dashboard_js_connect_gitlab.py agentflow/tests/test_gitlab_auth.py agentflow/tests/test_config_edit.py agentflow/tests/test_host_seams.py --import-mode=prepend -q`
Expected: PASS.

- [ ] **Step 5: Check what may not change.** `git diff --stat deacbb8329ad -- agentflow/tests/fixtures/explain agentflow/tests/fixtures/invariants .agentflow agentflow/views.py` prints nothing.
- [ ] **Step 6: Portability gate, ruff and `bin/agentflow validate` (`0 warnings`), then hand over.** Message: `Document connecting GitLab from the dashboard`

---

## For the review

- The pack's security overlay doesn't list these paths (spec, "For a person to do"), so ask for the `security-and-hardening` skill and the `security-auditor` agent by name. Tasks 1, 2, 6, 7, 8 and 9 take, store, send or remove a token or decide when one may be used.
- The five checks by hand in the spec need a GitLab account. This plan runs none of them, and the PR says so.
