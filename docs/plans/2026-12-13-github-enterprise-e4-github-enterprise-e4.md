# GitHub Enterprise E4 (the dashboard: Integrations toggle and connections panel) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Inside an agentflow run the runner commits after each task's gates; an agent never commits.

**Goal:** Let a person turn GitHub Enterprise on from Your settings → Integrations, but only after a complete connection has passed Test connection. This adds the three `/api/user-config/ghe/*` routes, `ghe_auth.store`/`forget`, the GHE status object, `/api/info.integrations.github_enterprise`, the panel, and the GHE host and parked badges.

**Architecture:** This slice follows the Azure DevOps panel (issue-156 C7). A new pure module `ghe_status.py` turns the user file's GHE connections and the `integrations.log` lines into the status object and into the turn-on verdict. `integrations_view.py` gets the three route functions, which are actors: they import `ghe_auth` and `doctor` inside the function. `dashboard.py` only wires them. `config_edit.py` replaces E1's blanket refusal with the C11 rule. The page code goes in a new `dashboard_ui/ghe_settings.js`.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`; pytest with `agentflow/tests/bin/gh` (the fake `gh`, which already answers `--hostname` calls, `FAKE_GH_SCOPES`, `FAKE_GH_GHE_FAIL` and `FAKE_GH_ENV_LOG`); dashboard JS is tested through the `js(...)` harness of `test_dashboard_js.py`.

**Spec:** `docs/specs/agentflow-github-enterprise-proposal.md` (approved). Read section 1 ("What off guarantees", "Turning it on"), section 4, section 6, Contracts C6 (the "E4 adds" part), C9's four row functions, C11, Security, and decisions D12, D13 and D16. Rollout row **E4** is this plan. E1 is merged. E2 and E3 may land in parallel, and this plan touches none of their files.

## Global Constraints

- Engine imports stay stdlib + `yaml`. No project names go in engine files (`test_portability.py`). Every label in the JS is set as text, never `innerHTML`.
- Every source file stays under 1,000 lines. `dashboard.py` (1,847), `config_edit.py` (1,692) and `doctor.py` (1,336) are already over the limit, so this plan adds only wiring to them (about 40, 15 and 10 lines). The logic goes in `ghe_status.py`, `integrations_view.py` (about 520 lines when done) and `ghe_settings.js`. New tests go in new files, because `test_dashboard.py` (5,424) and `test_dashboard_js.py` (4,406) are too big to grow.
- **Off still means absent, with D16's exception.** With GHE off, `ghe/test` without a `pat` answers 400 before reading the user file's token source. `ghe/token` stores the pasted pat and reads no source. `ghe/remove` reads no token (`forget` only deletes). With GHE off, `GET /api/user-config` lists no GHE connection and reads no keychain.
- A pasted pat lives only in the route function's locals and in the `gh` child's env (through `doctor`'s rows, which use `ghe_auth.gh_env`). It is never in an answer, an `integrations.log` line, argv, a server log line or an error. The keychain tool gets it on stdin, and the token file is written `0600`.
- Every refusal is `{"error": "<fixed text>"}` and never holds a request value. Bodies go through `integrations_view.parse_body` (BODY_MAX 4096, exact types, no other key).
- Exact texts from the spec, copied verbatim: `"Add a connection and pass Test connection first"` (already `config_edit._GHE_ON_REFUSAL`), `"Turn GitHub Enterprise off first, or add another connection."`, and `"the token did not pass; nothing was stored"` (already `integrations_view.NOT_PASSED`).
- Azure's routes and status keep their behaviour byte for byte: they still answer 404 with Azure DevOps off (D24 is unchanged).
- With default switches nothing changes: `agentflow/tests/fixtures/explain/*.txt` stay byte-identical.
- This slice adds no config key. The two GHE keys (E1) already have their §14 lines; E4 only stops hiding their fields.
- `forge.host` is a protected key with no Settings field (`config_edit._PROTECTED_KEYS`), so section 6's "its Settings field's choices add it" has nothing to change.
- E5 owns `docs/feature-map.md`, playbook §20 and `ARCHITECTURES.md`. This slice adds no command and no tab, so `test_feature_map.py` is unaffected.
- E2 owns run cards' hostname (`run_started.ghe_host`, C10) and GHE PR links (`runPrNode`).
- **Decided (plan question q1 = A):** section 6 says that badges show "GitHub Enterprise and the hostname", but no approved route carries a repository's GHE hostname (`/api/repos` and `/api/info` give `hosts: {forge, tracker}` only). E4 draws the label `GitHub Enterprise` alone (Objective item 5) and adds no route field. The hostname on badges and run cards waits for a spec delta, or comes with E2's `ghe_host` for run cards.
- **Known limit, from C11 as written:** a connection whose source is `env:NAME` can't be switched on from the page while GHE is off. `ghe/token` stores nothing for it, and a stored-token test is refused while off, so no line that counts is ever logged. That user turns GHE on in the user file, as in E1. For such a row while off, the panel's line says: `"This token is read from the environment; turn GitHub Enterprise on in your user config."`
- Lint: `uvx ruff@0.17.4 check .` must print `All checks passed!`. Add no `# noqa`, `# type: ignore` or `# pragma: no cover`.
- Test command form: `uv run --no-project --with pyyaml --with pytest pytest <files> --import-mode=prepend -q`.
- Security overlay: `ghe_auth.py` gets a store path. Review Task 1 and Task 4 with `security-and-hardening`.

## Review Focus

1. **A pasted pat leaks.** A sentinel pat sent to `ghe/test` and `ghe/token` (both passing and failing) must appear in no answer, no `integrations.log` line, no recorded `gh` argv (`FAKE_GH_LOG`) and no stored file other than the token file itself. Pinned in Task 4 (`test_pasted_pat_never_leaks`).
2. **GHE off still reads a token source.** With GHE off and a connection whose `token` is `env:GHE_PAT` or `keychain`, `ghe/test` with no `pat` must answer 400, run no keychain tool and call no `gh`. `ghe/remove` must run no `find-generic-password` or `lookup`. Pinned in Task 4 (`test_off_reads_no_source`) and Task 1 (`test_forget_never_reads`).
3. **Hostname and organization matching.** `GitHub.Contoso.COM`/`FABRIKAM` names the user's `github.contoso.com`/`fabrikam` connection. `github.com` is refused (`GHE_REFUSED`). `github.contoso.com.evil.test` names no connection, so `ghe/token`, `ghe/remove` and a `ghe/test` with no pat answer `GHE_NO_CONNECTION`, and no stored token is ever read for it. Only a pasted pat goes to a host the user typed. Removing `fabrikam` on a host never forgets the token of `other` on the same host. Pinned in Task 4.
4. **A turn-on verdict from the wrong log line.** The turn-on rule must ignore an `ado_*` line for an Azure organization of the same name, a GHE line for the same organization on another host, a `ghe_connection_tested` line with `ok: false`, a line followed by `ghe_token_removed`, and lines whose fields have the wrong types. Pinned in Task 3 (`test_turn_on_allowed_table`).
5. **A stale page removes a connection.** `ghe/remove` with an old `base_sha256` answers 409, the file is unchanged, and the token is not forgotten. With the switch on, removing the last valid connection answers 409 with the D13 text and changes nothing. Pinned in Task 4.

---

## File Structure

| File | Change | Responsibility · interface · imported by |
|---|---|---|
| `agentflow/ghe_auth.py` | modify | C6's E4 additions: `store(conn, pat) -> None` and `forget(conn, remaining) -> bool`, plus a private `_run(conn, args, stdin)` and a new error kind `env_source`. About 75 lines added (295 → ~370). Imported lazily by `doctor.py` and `integrations_view.py`. |
| `agentflow/doctor.py` | modify | `ghe_scope_rows(conn, token, None)` judges a classic token from `X-OAuth-Scopes`, as C9 says. Only a fine-grained token, or an unreadable header, gives the `warn` row. |
| `agentflow/ghe_status.py` | **create** | Pure (no file, clock, process or network; imports only `integrations` and `events.parse_iso`). `status(enabled, connections, log_lines) -> dict` (C11's `integrations.github_enterprise`), `turn_on_allowed(connections, log_lines) -> bool` (C11's last paragraph), `log_matches(entry, hostname, organization) -> bool`. About 110 lines. Imported by `integrations_view.py` and `config_edit.py`. |
| `agentflow/integrations_view.py` | modify | `user_status(..., ghe_connections=None)` adds the `github_enterprise` key. New route functions `ghe_test(body, enabled)`, `ghe_token(body)` and `ghe_remove(body, save, enabled)`, and their fixed texts. |
| `agentflow/dashboard.py` | modify | `GHE_ROUTES`, an explicit `AZURE_ROUTES` tuple, `_ghe_post`, `_user_integrations` passing the GHE connections, `/api/info.integrations.github_enterprise`, and `"ghe_settings.js"` in `UI_SCRIPTS` after `user_settings.js`. |
| `agentflow/config_edit.py` | modify | Drop `_HIDDEN_UNTIL_PANEL` and its `hidden` marking. A change of `github_enterprise.enabled` to `true` is refused with `_GHE_ON_REFUSAL` only when `ghe_status.turn_on_allowed(<candidate's connections>, integrations_view.read_log())` is False. |
| `agentflow/dashboard_ui/ghe_settings.js` | **create** | The GHE panel: pure helpers first (`gheOf`, `gheOn`, `gheStatuses`, `gheStatusFor`, `gheLine`, `gheRecord`, `gheSaveSplit`), then `gheRecordsInput(field, id, scope)`, `gheRequest`, `removeGheConnection`. About 250 lines. Loaded after `user_settings.js`; it uses that file's `checkLines`, `lineNodes`, `patInput`, `refreshIntegrations` and `afterUserSave`. |
| `agentflow/dashboard_ui/settings.js` | modify | The `records` dispatch: `github_enterprise.connections` → `gheRecordsInput`. Changing the user bool `github_enterprise.enabled` redraws the page (`renderSettingsPage()`), so the panel opens or closes. |
| `agentflow/dashboard_ui/user_settings.js` | modify | `switchesOf` covers three hosts. `reviewUserSettings` holds back the GHE turn-on edit with `gheSaveSplit` (Task 6). `afterUserSave` opens the GHE form on the first switch-on. |
| `agentflow/dashboard_ui/repos.js`, `agentflow/repo_context.py` | modify | `HOST_LABELS.github_enterprise = "GitHub Enterprise"`, `hostSwitches.github_enterprise`, the hidden GHE badge while off, and the two GHE `parkedBadge` texts. |
| `agentflow/tests/test_ghe_auth.py` | modify | `store`/`forget` cases. |
| `agentflow/tests/test_doctor_ghe.py` | modify | The `repo=None` scope cases. |
| `agentflow/tests/test_ghe_status.py` | **create** | Pure tables for `status` and `turn_on_allowed`. |
| `agentflow/tests/test_dashboard_ghe.py` | **create** | Route and status tests through the `dash` fixture (imported from `test_dashboard`). |
| `agentflow/tests/test_config_edit.py` | modify | The turn-on rule through `propose_user`; the fields are no longer hidden. |
| `agentflow/tests/test_dashboard_js_ghe.py` | **create** | Panel and badge tests, importing `js`, `FAKE_EL`, `DOM_STUB` and `FORM_STUB` from `test_dashboard_js`. |
| `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | modify | Version 3.81 and the changelog entry. |

---

### Task 1: `ghe_auth.store` and `ghe_auth.forget` (C6, E4 additions)

**Depends on:** none
**Parallel group:** A

**Files:**
- Modify: `agentflow/ghe_auth.py`
- Test: `agentflow/tests/test_ghe_auth.py`

**Interfaces:**
- Produces: `store(conn: GheConnection, pat: str) -> None`. It raises `GhEnterpriseAuthError` with kind `malformed` (a pat that isn't `TOKEN`, or starts with `-`), `env_source` (an `env:` source, before any process runs or file is made), `refused_file`, `no_tool` or `tool_failed`.
- Produces: `forget(conn: GheConnection, remaining: Sequence[GheConnection]) -> bool`. It raises `GhEnterpriseAuthError("tool_failed")` when the tool or the file removal fails.
- New kind `env_source`: `_REASONS["env_source"] = "an environment variable is set outside agentflow"`. Its fix is `f"{label} for {who} is read from the environment; set it there (agentflow stores nothing for it)."`, where `label` is `_label(conn)`.

- [x] **Step 1: Write the failing tests** in `test_ghe_auth.py`, using the existing `recorder`, `fake_tool`, `only_path` and `write_token_file` helpers:
  - `test_store_keychain_macos`: `_platform` is `"darwin"` and `recorder` is used. `store(KEYCHAIN_CONN, SENTINEL)` runs `[<abs security>, "-i"]` with `input == b"add-generic-password -U -s agentflow-ghe -a github.contoso.com/fabrikam -w " + SENTINEL.encode() + b"\n"`. `SENTINEL` is in no argv element.
  - `test_store_keychain_linux`: argv `[..., "store", "--label", "agentflow GitHub Enterprise github.contoso.com/fabrikam", "service", "agentflow-ghe", "host", "github.contoso.com", "org", "fabrikam"]`, `input == SENTINEL.encode()`, and `SENTINEL` is not in argv.
  - `test_store_file`: `store(FILE_CONN, SENTINEL)` writes `token_file(FILE_CONN)` with the contents `SENTINEL + "\n"`, mode `0o600`, in a `0o700` folder. A second store replaces the contents, and `token(FILE_CONN) == SENTINEL` afterwards.
  - `test_store_refusals`: `store(SERVER, SENTINEL)` raises kind `env_source` and runs nothing. `"-U"`, `""`, `"a b"`, `"x" * 256` and `"tok\n"` each raise `malformed`, run no process and make no file. `SENTINEL` is in no `str(err)` or `err.fix`.
  - `test_store_drops_the_cache`: a cached token for `FILE_CONN` is replaced: `token()` returns the new value after `store`.
  - `test_store_tool_failed`: a nonzero exit raises `tool_failed`.
  - `test_forget_file`: the file is deleted → `True`. No file → `False`. A connection in `remaining` with the same `(hostname, organization, token)` → `False`, and the file is kept.
  - `test_forget_never_reads`: macOS runs `["delete-generic-password", "-s", "agentflow-ghe", "-a", "github.contoso.com/fabrikam"]`, and exit 44 gives `False`. Linux runs `["clear", "service", "agentflow-ghe", "host", "github.contoso.com", "org", "fabrikam"]`, and exit 0 gives `True`. No call has `find-generic-password` or `lookup`. An `env:` connection runs nothing and returns `False`.

- [x] **Step 2: Run the tests and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ghe_auth.py --import-mode=prepend -q`
Expected: FAIL (`store` is not defined).

- [x] **Step 3: Implement `store`, `forget` and `_run(conn, args: Sequence[str], stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]` in `ghe_auth.py`.** Copy the shape of `ado_auth.store`/`_store_file`/`forget`/`_run`. The tool comes from `_find` (an absolute path). The env holds only `PATH`, `HOME` and, on Linux, `_BUS`. Use `timeout=TOOL_TIMEOUT_S`, and an exception becomes `tool_failed`. The file goes through `safeio.ensure_dir` + `chmod 0o700` + `write_new(…, 0o600)`, or `replace_file` when the file exists. `store` and `forget` both call `drop_cached(conn)`. Update the module docstring: `store` writes a file or a keychain item, and nothing else here writes.

- [x] **Step 4: Run the tests and see them pass** (same command). Expected: PASS.

- [x] **Step 5: Commit** (the runner commits): "Add ghe_auth.store and forget for the dashboard's GitHub Enterprise panel".

### Task 2: `ghe_scope_rows` without a repository judges a classic token (C9)

**Depends on:** none
**Parallel group:** A

**Files:**
- Modify: `agentflow/doctor.py:514-540`
- Test: `agentflow/tests/test_doctor_ghe.py`

**Interfaces:**
- Produces: `ghe_scope_rows(conn, token, None)` returns `[Check("ghe scopes", "ok", "classic token with the <scopes> scopes")]` when `X-OAuth-Scopes` includes `repo`. It returns `[Check("ghe scopes", "fail", "missing the repo scope", <the existing fix>)]` when the header lacks `repo`. It returns the existing `warn` row `"checked per repository by doctor"` for a fine-grained token (no header), and the existing "could not read the token's scopes" `warn` row for a failed call. With `repo=None`, `workflow` is never required.

- [x] **Step 1: Write the failing tests.** Rename `test_scope_rows_without_a_repository_warn` to `test_scope_rows_without_a_repository_fine_grained_warn`; it keeps `FAKE_GH_SCOPES` unset and its assertion. Add `test_scope_rows_without_a_repository_classic`, with `FAKE_GH_SCOPES="repo"`, which expects `[("ghe scopes", "ok")]`, and with `"read:org"`, which expects `[("ghe scopes", "fail", "missing the repo scope")]`. The recorded call's cwd is irrelevant, and its argv ends `["--include", "/user"]`.
- [x] **Step 2: Run** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor_ghe.py --import-mode=prepend -q`. Expected: the classic case fails.
- [x] **Step 3: Implement.** In `ghe_scope_rows`, run the `--include /user` call with `cwd = repo or Path.cwd()`. Return the fine-grained `warn` row only when `repo is None` and `oauth_scopes` is None. Call `missing_scopes(scopes, repo is not None and _needs_workflow_scope(repo))`. Keep the net addition under 10 lines.
- [x] **Step 4: Run the same command.** Expected: PASS, with the existing doctor cases unchanged.
- [x] **Step 5: Commit**: "Judge a classic GitHub Enterprise token's scopes without a repository".

### Task 3: The GHE status object and the turn-on rule (`ghe_status.py`), in `GET /api/user-config` and `/api/info`

**Depends on:** none
**Parallel group:** A

**Files:**
- Create: `agentflow/ghe_status.py`
- Modify: `agentflow/integrations_view.py:88-103` (`user_status`), `agentflow/dashboard.py:816-825` (`_user_integrations`), `agentflow/dashboard.py:1173` (`/api/info`)
- Test: `agentflow/tests/test_ghe_status.py` (create), `agentflow/tests/test_dashboard_ghe.py` (create)

**Interfaces:**
- Produces, in `ghe_status.py`:
  - `SET_EVENTS = ("ghe_token_replaced", "ghe_token_removed")`
  - `TEST_EVENT = "ghe_connection_tested"`
  - `SCOPE_NAMES = ("repo", "workflow")`
  - `log_matches(entry: dict, hostname: str, organization: str) -> bool`: `entry["host"]` and `entry["org"]` are both `str` and equal the pair, compared lower-case. Any other shape is False.
  - `status(enabled: bool, connections: object, log_lines: Sequence[dict]) -> dict`: returns `{"enabled": enabled, "connections": [GheConnectionStatus]}`. It is `[]` when `enabled` is False. Only the valid connections from `integrations.parse_ghe_connections(connections)` are listed. Each one is `{"index", "hostname", "organization", "token", "git_auth", "stored", "checked_at", "scopes"}`:
    - `stored`: the newest matching `SET_EVENTS` line is `ghe_token_replaced`;
    - `checked_at`/`scopes`: from the newest matching line among `ghe_token_replaced`, `TEST_EVENT` and `ghe_token_removed`, and `None` when that line is a removal. `checked_at` is kept only if `parse_iso` reads it. `scopes` keeps only `SCOPE_NAMES` members, in their order, or is `None` when the line holds no list.
  - `turn_on_allowed(connections: object, log_lines: Sequence[dict]) -> bool`: True if some valid connection's newest matching line among `ghe_token_replaced`, `TEST_EVENT` and `ghe_token_removed` is `ghe_token_replaced`, or is `TEST_EVENT` with `ok is True`. A later `ghe_token_removed` therefore cancels both.
- Produces: `integrations_view.user_status(switches, connections, log_lines, gh, ghe_connections: object = None) -> dict`. It gains the key `"github_enterprise": ghe_status.status(switches.github_enterprise, ghe_connections, log_lines)`. Callers with four arguments keep their answer, plus the new key.
- Produces: the `/api/info` body's `integrations` gains `"github_enterprise": bool`.

- [ ] **Step 1: Write the failing pure tests** (`test_ghe_status.py`):
  - `test_status_off_lists_nothing`: `status(False, [CONN], lines)["connections"] == []`.
  - `test_status_lists_valid_connections_only`: an invalid entry at index 0 and a valid one at index 1 → one status with `index == 1`, the hostname and organization lower-cased, `token == "keychain"`, `git_auth == "token"`.
  - `test_status_from_the_log`: a replacement, then a test with `ok: false`, `scopes: ["repo", "x"]`, `at: "2026-12-13T10:00:00Z"` → `stored is True`, `checked_at == "2026-12-13T10:00:00Z"`, `scopes == ["repo"]`. A later removal → `stored is False`, `checked_at is None`, `scopes is None`.
  - `test_turn_on_allowed_table`: a parametrized table of `(lines, expected)`. It covers: no lines → False; a replacement → True; a test with `ok: true` → True; a test with `ok: "true"` → False; a replacement then a removal → False; a removal then a replacement → True; a replacement with `host: "other.example.com"` → False; `{"event": "ado_token_replaced", "org": "fabrikam"}` → False; a line whose `host` is `5` → False; a replacement for a pair no valid connection has → False; and `connections` that are not a list → False.
- [ ] **Step 2: Write the failing route test** (`test_dashboard_ghe.py`, importing `dash` and `payload` from `test_dashboard` the way `test_switches.py` does, and `user_config_file` from `conftest`): `test_user_config_and_info_carry_github_enterprise`. With GHE off, `GET /api/user-config` gives `integrations.github_enterprise == {"enabled": False, "connections": []}` and `/api/info` gives `integrations.github_enterprise is False`. With GHE on and one connection whose `token` is `keychain`, it gives one status with `stored is False`, and no keychain tool runs (a fake `security`/`secret-tool` on `PATH` that writes a marker file; the marker is absent).
- [ ] **Step 3: Run** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ghe_status.py agentflow/tests/test_dashboard_ghe.py --import-mode=prepend -q`. Expected: FAIL (no module `ghe_status`).
- [ ] **Step 4: Implement** `ghe_status.py` as specified. Then the `user_status` keyword. Then `_user_integrations`: read `settings.github_enterprise.get("connections")` from the same `load_user_settings()` call (`None` on `LayerError`), and read the log when `on.azure_devops or on.github_enterprise`. Then `/api/info`.
- [ ] **Step 5: Run the same command, plus** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py -k "integrations or info" --import-mode=prepend -q`. Expected: PASS. If an existing test compares the whole `integrations` object, update it to include the new key.
- [ ] **Step 6: Commit**: "Show GitHub Enterprise connections and the switch in the dashboard's integrations status".

### Task 4: The three routes `/api/user-config/ghe/test|token|remove` (C11)

**Depends on:** Task 1, Task 2, Task 3
**Parallel group:** B

**Files:**
- Modify: `agentflow/integrations_view.py` (append a "part 3: the GitHub Enterprise routes" section), `agentflow/dashboard.py:238-242` (route tuples), `agentflow/dashboard.py:1478-1527` (`_user_config_post`, the new `_ghe_post`), and the module docstring's route list
- Test: `agentflow/tests/test_dashboard_ghe.py`

**Interfaces:**
- Consumes: `ghe_auth.token`, `store`, `forget` and `GhEnterpriseAuthError` (Task 1); `doctor.ghe_valid_row`, `ghe_org_row`, `ghe_scope_rows(…, None)` (Task 2) and `ghe_version_row`; `ghe_status.SCOPE_NAMES` (Task 3); `integrations.parse_ghe_connections` and `GheConnection`; `parse_body`, `append_log`, `_answered`, `NOT_PASSED`, `USER_FILE_UNREADABLE` and `NEEDS_CONFIRM` from `integrations_view`.
- Produces, in `integrations_view.py`:
  - texts: `GHE_REFUSED = "that is not a GitHub Enterprise hostname and organization"`, `GHE_NO_CONNECTION = "no GitHub Enterprise connection in your user config has that hostname and organization"`, `GHE_BAD_PAT = "pat must be 1 to 255 letters, digits, _ and -"`, `GHE_OFF_NEEDS_PAT = "GitHub Enterprise is off; paste a token to test the connection"`, and `GHE_LAST = "Turn GitHub Enterprise off first, or add another connection."`.
  - `ghe_test(body: dict, enabled: bool) -> tuple[int, dict]`, `ghe_token(body: dict) -> tuple[int, dict]`, `ghe_remove(body: dict, save: Callable[[str, list], tuple[int, dict]], enabled: bool) -> tuple[int, dict]`.
- Produces, in `dashboard.py`: `GHE_ROUTES = ("/api/user-config/ghe/test", "/api/user-config/ghe/token", "/api/user-config/ghe/remove")`, appended to `USER_ROUTES`. `AZURE_ROUTES` becomes the explicit tuple of the three Azure paths, since `USER_ROUTES[-3:]` would now name GHE's. Body keys:
  - test: `{"hostname": str, "organization": str, "pat": str}`, required `{hostname, organization}`;
  - token: the same, with all three required;
  - remove: `{"base_sha256": str, "hostname": str, "organization": str, "confirm": bool}`, required `{base_sha256, hostname, organization}`.
  `_ghe_post` answers whatever the switch says (D16), reads `live_switches().github_enterprise` per request, and passes it as `enabled`.

Route behaviour, in refusal order. `_ghe_requested(body)` is `parse_ghe_connections([{"hostname": h, "organization": o, "token": "keychain"}])`'s single entry, or None. `_ghe_mine(wanted)` is the user file's valid connection with an equal `(hostname, organization)`; a `LayerError` gives 400 `USER_FILE_UNREADABLE`.
- **test:**
  1. The pair is refused: 400 `GHE_REFUSED`.
  2. A `pat` that doesn't fullmatch `ghe_auth.TOKEN`: 400 `GHE_BAD_PAT`.
  3. No `pat` and GHE off: 400 `GHE_OFF_NEEDS_PAT`, before the user file is read.
  4. No `pat` and no matching connection: 400 `GHE_NO_CONNECTION`.
  5. The token is `pat`, or else `ghe_auth.token(mine)`. A `GhEnterpriseAuthError` answers 200 `{"ok": False, "checks": [Check("ghe token", "fail", str(exc), exc.fix)]}`.
  6. The rows are `ghe_valid_row`. If that passes, they continue with `ghe_org_row`, `ghe_scope_rows(conn, token, None)` and `ghe_version_row` (dropped when None).
  7. `ok` is: the valid row is `ok` and no row is `fail`.
  8. Only with no `pat`: `append_log("ghe_connection_tested", conn.organization, host=conn.hostname, ok=ok, scopes=<scopes seen>)`. The scopes seen are `["repo"]` when the `ghe scopes` row is `ok`, `[]` when it is `fail`, and `None` otherwise (or when the row is absent).
- **token:**
  1. Pair refused: 400 `GHE_REFUSED`.
  2. No matching connection: 400 `GHE_NO_CONNECTION`.
  3. Bad `pat`: 400 `GHE_BAD_PAT`.
  4. An `env:` source: `ghe_auth.store` raises before any request, giving 409 `{"error": exc.fix}`.
  5. Rows as for test. Unless both the valid and the organization rows are `ok`, answer 400 `{"error": NOT_PASSED, "checks": rows}`.
  6. `store(mine, pat)`. A `GhEnterpriseAuthError` gives 409 `{"error": exc.fix}`.
  7. `append_log("ghe_token_replaced", org, host=hostname, scopes=<scopes seen>)`, then 200 `{"ok": True, "stored": True, "checks": rows}`.
- **remove:**
  1. `confirm is not True`: 400 `NEEDS_CONFIRM`.
  2. Pair refused: 400 `GHE_REFUSED`.
  3. No match: 400 `GHE_NO_CONNECTION`.
  4. `enabled` and no other valid connection remains: 409 `{"error": GHE_LAST}`, and nothing changes.
  5. `save(base, [{"key": ["github_enterprise", "connections"], "value": kept or None}])`. A non-200 answer is returned as it is.
  6. `forget(mine, remaining)`. An error gives `token_forgotten: False` plus `error: fix`.
  7. When the token was forgotten: `append_log("ghe_token_removed", org, host=hostname)`.

- [ ] **Step 1: Write the failing tests** in `test_dashboard_ghe.py`. Add a fixture `ghe_gh` that puts `tests/bin/gh` first on `PATH` (as `test_doctor_ghe.repo` does) and sets `FAKE_GH_SCOPES="repo"`, `FAKE_GH_LOG` and `FAKE_GH_ENV_LOG`. The user file has `{"hostname": "github.contoso.com", "organization": "fabrikam", "token": "file"}`, so stores write under the temp state root.
  - `test_ghe_routes_need_the_token_and_same_site` (parametrized over the three routes): a missing or wrong token, a foreign `Origin` and `Origin: null` → 403.
  - `test_ghe_routes_answer_with_ghe_off`: `ghe/test` with a pat → 200 while off. A GET of any route → 404. The Azure routes still → 404 with Azure off.
  - `test_ghe_body_limits`: an unknown key, `pat: 5`, a missing hostname or a body over 4096 bytes → 400 with `parse_body`'s texts.
  - `test_ghe_test_rows`: with a pasted pat, the check names are `["ghe token valid", "ghe organization", "ghe scopes", "ghe version"]`, `ok is True`, and nothing is logged. Without a pat, with GHE on and the token stored, one `ghe_connection_tested` line with `host == "github.contoso.com"`, `org == "fabrikam"`, `ok is True` and `scopes == ["repo"]`. Each `gh` call in `FAKE_GH_ENV_LOG` has `GH_HOST == "github.contoso.com"`.
  - `test_ghe_test_refusal_order`: the table of the five 400s above, each with its exact text. `{"hostname": "github.com", …}` → `GHE_REFUSED`. `"github.contoso.com.evil.test"` with no pat, while on → `GHE_NO_CONNECTION`, and no `gh` call. `"GitHub.Contoso.COM"`/`"FABRIKAM"` with no pat, while on → 200.
  - `test_off_reads_no_source`: GHE off, `token: env:GHE_PAT` set to the sentinel, and a fake keychain tool that writes a marker. `ghe/test` with no pat → 400 `GHE_OFF_NEEDS_PAT`, no `gh` call and no marker.
  - `test_ghe_token_stores_only_after_pass`: `FAKE_GH_GHE_FAIL="orgs/fabrikam"` and `users/fabrikam` → 400 `NOT_PASSED` with rows, no file and no log line. With both passing → 200, the file holds the pat, and one `ghe_token_replaced` line. An `env:` connection → 409 with `ghe_auth`'s `env_source` fix and no `gh` call.
  - `test_ghe_remove`: a stale `base_sha256` → 409 and the token file is kept. A missing `confirm` → 400 `NEEDS_CONFIRM`. While on, with one connection → 409 `GHE_LAST` and the file unchanged. While on, with two connections (`fabrikam` and `other` on the same host, both `file`) → 200 and `token_forgotten is True`; `other`'s token file is kept and `fabrikam`'s is gone; one `ghe_token_removed` line. While off, with one connection → 200.
  - `test_pasted_pat_never_leaks`: run the test, token (fail and pass) and remove routes with `SENTINEL`. The sentinel is in no answer body, no `integrations.log` line, no `FAKE_GH_LOG` argv line and no file under the state root except the token file.
- [ ] **Step 2: Run** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_ghe.py --import-mode=prepend -q`. Expected: the new tests fail (404).
- [ ] **Step 3: Implement** the three functions and texts in `integrations_view.py`. Import `ghe_auth`, `doctor` and `layers` inside the functions. Then wire `dashboard.py`: `_user_config_post` sends `GHE_ROUTES` to `_ghe_post`, which mirrors `_azure_post` without the off-404, and `remove`'s `save` is the same `_user_save_answer` lambda.
- [ ] **Step 4: Run the same command, plus** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py -k azure --import-mode=prepend -q`. Expected: PASS.
- [ ] **Step 5: Commit**: "Add the dashboard's GitHub Enterprise test, token and remove routes".

### Task 5: The Settings save turns GHE on only after a passing test (C11, D17's replacement)

**Depends on:** Task 3
**Parallel group:** B

**Files:**
- Modify: `agentflow/config_edit.py:1228-1246` (drop `_HIDDEN_UNTIL_PANEL` and the `hidden` marking), `agentflow/config_edit.py:1452-1480` (the rule), `agentflow/config_edit.py:1490` (the comment)
- Test: `agentflow/tests/test_config_edit.py`

**Interfaces:**
- Consumes: `ghe_status.turn_on_allowed(connections, log_lines)` (Task 3) and `integrations_view.read_log()`. Import both inside the function, so `config_edit`'s import graph gains nothing at load.
- Produces: `propose_user`/`save_user` raise `Refused(_GHE_ON_REFUSAL)` for a change that sets `github_enterprise.enabled` to `true` only when the rule is False for the **candidate** file's `github_enterprise.connections` (after the changes apply). The catalog's two GHE fields carry no `hidden` key.

- [ ] **Step 1: Write the failing tests** (next to E1's GHE cases in `test_config_edit.py`; find them with `grep -n "_GHE_ON_REFUSAL\|github_enterprise" agentflow/tests/test_config_edit.py`):
  - `test_ghe_on_refused_without_a_passing_test`: a file with one valid connection and an empty log; a change to `enabled: true` → `Refused` whose text is `"Add a connection and pass Test connection first"`.
  - `test_ghe_on_allowed_after_a_stored_token`: append `{"event": "ghe_token_replaced", "host": "github.contoso.com", "org": "fabrikam", "at": …}` to `integrations_view.log_path()` → the proposal succeeds, and its text has `enabled: true`.
  - `test_ghe_on_refused_when_the_same_save_removes_the_passed_connection`: the same log, with changes `enabled: true` and `connections: [<another pair>]` → `Refused`.
  - `test_ghe_on_refused_after_removal`: replaced, then removed → `Refused`.
  - Update E1's test that asserted `hidden` on the two fields: both are now drawn, with no `hidden` key.
- [ ] **Step 2: Run** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py -k "ghe or github_enterprise" --import-mode=prepend -q`. Expected: the allowed case fails.
- [ ] **Step 3: Implement.** Remove the per-change `raise Refused(_GHE_ON_REFUSAL)`. After `candidate = _parse_user(new_text, path)`, if any change sets `_GHE_ENABLED_KEY` to `True`, read the candidate's `github_enterprise.connections` (None when the block is not a mapping) and refuse unless `turn_on_allowed(...)`. Replace the E1 comment with one naming C11.
- [ ] **Step 4: Run the same command, and then the whole file** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py --import-mode=prepend -q`. Expected: PASS.
- [ ] **Step 5: Commit**: "Let Your settings turn GitHub Enterprise on once a connection has passed".

### Task 6: The Integrations panel (`dashboard_ui/ghe_settings.js`)

**Depends on:** Task 3, Task 4, Task 5, Task 7

**Files:**
- Create: `agentflow/dashboard_ui/ghe_settings.js`
- Modify: `agentflow/dashboard_ui/settings.js:382` (the `records` dispatch) and the user-bool change handler (`settings.js:327-332`); `agentflow/dashboard_ui/user_settings.js` (`switchesOf`, `reviewUserSettings`, `afterUserSave`, the `userSettings` fields `openGheForm`, `gheShown: new Map()` and `heldGhe: null`); `agentflow/dashboard.py:211-213` (`UI_SCRIPTS` gains `"ghe_settings.js"` after `"user_settings.js"`)
- Test: `agentflow/tests/test_dashboard_js_ghe.py` (create). Add `"ghe_settings.js"` after `"user_settings.js"` in `test_dashboard_js.py`'s `PAGE`, `USER_UI`, `ROW_UI` and `USER_FORM` lists if a catalog fixture there draws the GHE field.

**Interfaces:**
- Consumes: the status object (Task 3); the routes and their texts (Task 4); unhidden fields (Task 5); `checkLines`, `lineNodes`, `patInput`, `refreshIntegrations`, `afterUserSave`, `conflictDialog`, `dialog`, `toast`, `api`, `el`, `setEdit`, `valueOf`, `baseOf` and `keyId` (existing globals).
- Produces (globals in `ghe_settings.js`):
  - `GHE_PATH = "/api/user-config/ghe/"`, `GHE_CONN_KEY = keyId(["github_enterprise", "connections"])`, `GHE_ON_KEY = keyId(["github_enterprise", "enabled"])`, `GHE_SOURCES = ["keychain", "file", "env"]` and `GHE_GIT_AUTHS = ["token", "credential_manager"]`.
  - `gheOf(data)`, `gheOn(data) -> bool` and `gheStatuses(data) -> array`, shaped like the `azure*` helpers.
  - `gheStatusFor(data, index, hostname, organization)`: the status with that index whose hostname and organization equal the row's, lower-cased; else null.
  - `gheLine(status) -> string`: `"no token stored"` | `"the token is read from the environment variable NAME"` (an `env:` source) | `"a token is stored"`, plus `", last checked YYYY-MM-DD"` and then `", repo scope OK"` (scopes include `repo`) or `", missing the repo scope"` (scopes `[]`).
  - `gheRecord(orig, hostname, organization, source, envName, gitAuth) -> object`: the record a row saves. It keeps `orig`'s other keys. `token` is `"env:" + envName` when `source === "env"`. `git_auth` is omitted when it is `"token"` and `orig` had none.
  - `gheSaveSplit(edits) -> {changes, held} | null`: when the edits hold both `GHE_CONN_KEY` and `GHE_ON_KEY` with value `true`, `changes` is every edit's value except the switch's, and `held` is the switch edit. Otherwise null.
  - `gheRecordsInput(field, id, scope) -> Element` and `removeGheConnection(status) -> void`.

Panel behaviour (section 6; D12, D13 and D16):
- **Drawn** when `gheOn(data)` is true or the edit of `GHE_ON_KEY` is `true`. Otherwise it shows the muted note `"GitHub Enterprise is off. Turn it on above to add a connection."`
- **Opening the form.** The first switch-on (the edit or the save turns it on and the field's value lists no connection) opens one blank row.
- **Each row** has these fields:
  - Hostname (`aria-label` `"GitHub Enterprise hostname"`) and Organization (`"Organization (or user)"`), both text. They are disabled once the row is in the saved field value (`baseOf(field)` lists an entry with the same hostname and organization; D12).
  - Token source, a select of `GHE_SOURCES`. A text input `"Variable name"` is shown only for `env`.
  - Git sign-in, a select of `GHE_GIT_AUTHS`.
  - A `patInput()`, never pre-filled.
  - The status line: `gheLine(status)` for a listed status, `"Save, then store the token here."` for an unsaved row, and `"Saved; paste a token and press Save token."` for a saved row while off (an `env:` row while off shows the known-limit line from Global Constraints).
  - The actions:
    - **Test connection**: `ghe/test` with the hostname, the organization and the pasted pat if one was typed.
    - **Save token**: a saved row whose source is not `env`. It needs a pasted pat, else the line `"Paste a token first."`.
    - **Remove**: a saved row, behind a confirm dialog (`removeGheConnection`). It sends `base_sha256`, the hostname, the organization and `confirm: true`; a 409 conflict opens `conflictDialog`, and success calls `afterUserSave()`.
    - **×**: discards an unsaved row.
  - The pat field is cleared after every request, whatever the answer. Check lines are drawn with `lineNodes(checkLines(...))` and kept in `userSettings.gheShown` under `hostname/organization`.
- **Held turn-on.** `reviewUserSettings` calls `gheSaveSplit(userSettings.edits)`. When it returns a split, the preview and save send `split.changes` and `userSettings.heldGhe = split.held`. After `afterUserSave()`, `setEdit` re-applies the held switch edit and the toast says `"Connections saved. Store a token with Save token, then save again to turn GitHub Enterprise on."` Turning the switch on after that is a plain save that the server decides (Task 5).
- `switchesOf(data)` joins three booleans: GitHub, Azure DevOps and `gheOn(data)`.

- [ ] **Step 1: Write the failing tests** in `test_dashboard_js_ghe.py`, in the style of `test_dashboard_js.py:3891-4060`, with a `ghe_data(enabled, conns)` helper and a `GHE_FIELD` catalog entry:
  - `test_ghe_pure_helpers`: `gheLine` for each case above. `gheStatusFor` matches case-insensitively and needs the same index. `gheRecord` with `env` gives `token: "env:MY_PAT"`. `gheSaveSplit` returns null without the switch edit, null with only the switch edit, and a split with both.
  - `test_ghe_panel_off_note`: off with no edit → the note text, and no input.
  - `test_ghe_panel_opens_on_the_switch_edit`: the edit of `GHE_ON_KEY` is `true` with no connection → one blank row with the hostname, organization, token source, git sign-in and pat inputs. Typing gives `setEdit` the value `[{"hostname": "github.contoso.com", "organization": "fabrikam", "token": "keychain"}]`.
  - `test_ghe_saved_row_is_read_only_and_offers_actions`: a saved and listed row has the hostname and organization `disabled`, and the buttons `Test connection`, `Save token` and `Remove`. An `env:` row has no `Save token`.
  - `test_ghe_request_clears_the_pat_and_shows_rows`: a stubbed `api` records `(path, body)`. Test connection sends `{"hostname", "organization", "pat"}` to `/api/user-config/ghe/test`, the pat input's value is `""` afterwards, and the rows are drawn as text nodes.
  - `test_ghe_labels_are_text`: a hostname status of `"<img src=x>"` appears only as a `text` property, and `ghe_settings.js` contains no `innerHTML`.
  - `test_held_turn_on`: `reviewUserSettings` with both edits posts the preview without the switch change, and the switch edit is back in `userSettings.edits` after the save.
- [ ] **Step 2: Run** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js_ghe.py --import-mode=prepend -q`. Expected: FAIL (`ghe_settings.js` is missing).
- [ ] **Step 3: Implement** `ghe_settings.js` and the three small edits. In `settings.js`, the `records` kind calls `keyId(field.key) === GHE_CONN_KEY ? gheRecordsInput(field, id, scope) : recordsInput(field, id, scope)`. The user-bool select's change handler calls `renderSettingsPage()` after `edit(...)` when `keyId(field.key) === GHE_ON_KEY`.
- [ ] **Step 4: Run** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js_ghe.py agentflow/tests/test_dashboard_js.py --import-mode=prepend -q`. Expected: PASS. Then check the served list: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py -k "ui or script" --import-mode=prepend -q` → PASS.
- [ ] **Step 5: Commit**: "Add the GitHub Enterprise panel to Your settings → Integrations".

### Task 7: GHE host badges and parked badges

**Depends on:** none
**Parallel group:** A

**Files:**
- Modify: `agentflow/dashboard_ui/repos.js:36-69`, `agentflow/repo_context.py:385-386`
- Test: `agentflow/tests/test_dashboard_js_ghe.py` (create; Task 6 adds to it), `agentflow/tests/test_repo_context.py` (or wherever `host_line` is tested: `grep -rln "host_line" agentflow/tests`)

**Interfaces:**
- Produces:
  - `HOST_LABELS.github_enterprise = "GitHub Enterprise"` in both `repos.js` and `repo_context.HOST_LABELS`.
  - `hostSwitches = { github: true, azure_devops: true, github_enterprise: true }`.
  - `hostBadges(hosts)` leaves out the `GitHub Enterprise` label while `hostSwitches.github_enterprise === false` (section 1: the dashboard hides the GHE badges when off).
  - `parkedBadge(line)`: a line that includes `"GitHub Enterprise (off)"` gives `"needs GitHub Enterprise (off)"`, and a line that starts with `"GitHub Enterprise is on"` gives `"needs a GitHub Enterprise connection"`. Both are checked before the GitHub checks.

- [ ] **Step 1: Write the failing tests**:
  - `test_ghe_badges`: `hostBadges({forge: "github_enterprise", tracker: "github_enterprise"})` is `["GitHub Enterprise"]`. After `setHostSwitches({integrations: {github: true, azure_devops: false, github_enterprise: false}})` it is `[]`. With Azure Boards as the tracker it is `["GitHub Enterprise", "Azure Boards"]`.
  - `test_ghe_parked_badges`: the verbatim `PARKED_LINE["github_enterprise"]` and `NO_GHE_CONNECTION_LINE` (read from `agentflow.integrations` in the test) map to the two texts, and `"This repository uses GitHub (off)…"` still gives `"needs GitHub (off)"`.
  - `test_host_line_ghe`: `host_line(Hosts("github_enterprise", "github_enterprise"), None) == "host: GitHub Enterprise"`.
- [ ] **Step 2: Run** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js_ghe.py -k badge agentflow/tests/<host_line test file> -k host_line --import-mode=prepend -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the label, the switch default, the hide-while-off rule in `hostBadges`, and the two `parkedBadge` branches.
- [ ] **Step 4: Run the same command, and then** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py -k "badge or host" --import-mode=prepend -q`. Expected: PASS.
- [ ] **Step 5: Commit**: "Show GitHub Enterprise host and parked badges on the dashboard".

### Task 8: Version, changelog, final gates

**Depends on:** Task 1, Task 2, Task 3, Task 4, Task 5, Task 6, Task 7

**Files:**
- Modify: `pyproject.toml` (`[project] version`) and `agentflow/pack.py:27` (`ENGINE_VERSION`) → `3.81`, or the next minor past `main`'s version if `main` has moved (E2 or E3 may have merged).
- Modify: `CHANGELOG.md`:
  - under `## [Unreleased]` → `Added`: "Your settings → Integrations: a GitHub Enterprise toggle and connections panel (hostname, organization, token source, git sign-in, write-only token, Test connection, Save token, Remove); `POST /api/user-config/ghe/test|token|remove`; the switch saves on only after a connection's token has passed; GitHub Enterprise host and parked badges; `/api/info` reports the GitHub Enterprise switch.";
  - `Fixed`: "`ghe_scope_rows` without a repository judges a classic token's `repo` scope instead of always warning.";
  - then rename it to `## [3.81] - <date>` with a fresh, empty `## [Unreleased]` above it.

- [ ] **Step 1:** Make the bump and the changelog entry.
- [ ] **Step 2:** Run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`. Expected: PASS.
- [ ] **Step 3:** Run `uvx ruff@0.17.4 check .` (expect `All checks passed!`) and `bin/agentflow validate` (expect `0 warnings`). Check that `git diff --stat agentflow/tests/fixtures/explain/` is empty.
