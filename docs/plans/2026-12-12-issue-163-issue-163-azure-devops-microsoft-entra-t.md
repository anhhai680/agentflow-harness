# Azure DevOps A9: Microsoft Entra tokens through `az_cli` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A connection may say `token: az_cli`; every Azure DevOps flow then runs with a short-lived Microsoft Entra token from `az account get-access-token`, kept in process memory only, sent as `Authorization: Bearer`, with doctor rows, an Integrations panel source and Claude deny rules for `az` in such a repository's runs.

**Architecture:** The whole change sits behind the existing token seam: `ado_auth.token(conn)` gains one source branch that runs a fixed `az` command with an allow-listed environment and keeps the parsed JWT in a locked module dictionary; `ado_http._call` and `ado_auth.git_env` pick `Bearer` from `conn.token`; `doctor`, `integrations_view` and `user_settings.js` learn the source's wording; `agents.AgentCall` gains one boolean that adds six fixed deny rules. No config key, event, route, state field or stop kind is added.

**Tech Stack:** Python 3.12 stdlib (`subprocess`, `threading`, `json`, `re`, `dataclasses`), vanilla JS for the dashboard, pytest with `fake_ado.FakeAdo` and a new scripted `tests/bin/az`.

**Spec:** `docs/specs/agentflow-issue-163.md` (Contracts C1–C8, sections 1–9, Testing strategy). Read the contract block for the task you build; the plan does not repeat its texts unless a step needs them in a test.

## Global Constraints

- Engine imports stay stdlib + `pyyaml>=6`; no new third-party import (`test_invariants.py`).
- `integrations.AZ_CLI = "az_cli"` is the only spelling of the source; every other module compares with it.
- The `az` command is exactly `[<absolute az>, "account", "get-access-token", "--resource", "499b84ac-1321-427f-aa17-267ca6975798", "--output", "json"]`; no tenant, subscription or other config value is ever passed (Boundaries: "Ask first").
- `az` runs with stdin `DEVNULL`, stdout and stderr captured, timeout `AZ_TIMEOUT_S = 30`, and an environment built only from `AZ_ENV_NAMES`.
- `az`'s stderr is never read into a message, an event or a log; stdout is at most `AZ_STDOUT_MAX = 65536` bytes.
- The token is kept only in `ado_auth`'s module dictionary; never in a file, an event, a log, a prompt, argv, `.git/config` or an agent's or gate's environment.
- Reuse until `expires_on - AZ_EARLY_S` (`AZ_EARLY_S = 300`); a token with no usable `expires_on` is used once and never kept; a 401/403 drops it; no request is retried.
- PAT sources and GitHub behave byte-identically to today (headers, argv, doctor rows, routes).
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical.
- `uvx ruff@0.17.4 check .` must print `All checks passed!`; no new `# noqa`, `# type: ignore` or `# pragma: no cover`.
- Security overlay: `agents.py` is an overlay path and `ado_*.py`/`git_auth.py` are token code. Build and review Tasks 2, 3, 4, 5 and 7 with the `security-and-hardening` skill; the final review uses the `security-auditor` agent.
- Version: next minor past `main` (`3.71` while `main` is at `3.70`) in `pyproject.toml` and `agentflow/pack.ENGINE_VERSION`; bump again if `main` moved.

## Review Focus

1. **`az` fails and prints the token (or any secret) on stderr.** A person expects the stop text to say "run `az login`" and hold nothing from `az`. Test in Task 2: `test_az_stderr_never_reaches_the_error`.
2. **`az` prints the JSON with a trailing newline or surrounding whitespace** (every real `az` does). Expected: it parses. Test in Task 2: `test_parse_az_accepts_surrounding_whitespace`.
3. **A token whose `expires_on` is already within 5 minutes** (clock skew, a nearly expired `az` cache). Expected: it is returned for this call, and the next call runs `az` again; no error. Test in Task 2: `test_a_token_near_expiry_is_used_and_fetched_again`.
4. **Two connections for two organizations in one process** (the dashboard serves the workspace). Expected: each gets its own token; a token is never served to the other organization, and dropping one keeps the other. Test in Task 2: `test_tokens_are_kept_per_organization`.
5. **A connection switched to or from `az_cli` while a run is live.** Expected: the next agent call carries (or drops) the six deny rules. Test in Task 7: `test_deny_az_follows_the_user_file_per_call`.

---

## File Structure

No new engine module. Changed files and their responsibility in this slice:

| File | Responsibility here | Imported by |
|---|---|---|
| `agentflow/integrations.py` | `AZ_CLI`, the widened `_TOKEN_SOURCES` and message (C1) | everything Azure |
| `agentflow/config.py` | `Validator.az_tool` warning (C5) | `flow.py validate` |
| `agentflow/ado_auth.py` | `AzToken`, `parse_az`, the `az_cli` branch of `token`, the kept-token dictionary, `drop_cached`, `last_expiry_known`, `az_signed_in`, `store`/`forget`/`git_env` for `az_cli` (C2) | `ado_http`, `git_auth`, `doctor`, `integrations_view`, `forge_azure`, `tracker_azure` |
| `agentflow/ado_http.py` | the `Bearer` header and `drop_cached` on 401/403 (C3) | unchanged importers |
| `agentflow/git_auth.py` | `_BEARER` redaction (C4) | unchanged importers |
| `agentflow/doctor.py` | the `ado az` row, the `ado token` warn, az wording (C7) | `flow.py doctor`, `integrations_view` |
| `agentflow/integrations_view.py` | `AZ_NO_PAT`, the az_cli refusals (C6) | `dashboard.py` |
| `agentflow/dashboard_ui/user_settings.js` | the token datalist and the az_cli row (section 8) | `dashboard.html` |
| `agentflow/agents.py` | `AZ_RUNNER_ONLY_DENY`, `AgentCall.deny_az` (C8) | `lanes.py`, `sizing_lane.py` |
| `agentflow/lanes.py`, `agentflow/sizing_lane.py` | set `deny_az` from the run's repository | — |
| `agentflow/tests/bin/az` | new: the scripted fake `az` | tests (through `PATH`) |
| `agentflow/tests/fake_ado.py` | `AZ_SENTINEL`, `AZ_SENTINEL2`, `leaks` over both, `FakeAdo.require_auth` | tests |
| `agentflow/tests/azure_fixture.py` | `setup(..., token=)` for an `az_cli` connection | flow tests |

---

### Task 1: The `az_cli` source name and the validate warning

**Depends on:** none

**Files:**
- Modify: `agentflow/integrations.py:139` (`_TOKEN_SOURCES`, the bad-token message in `parse_connections`)
- Modify: `agentflow/config.py:3990` (call `az_tool(user)` beside `keychain_tool(user)`, under the same `cfg.switches.azure_devops` check), `agentflow/config.py:4185` (add `az_tool` after `keychain_tool`)
- Test: `agentflow/tests/test_integrations.py`, `agentflow/tests/test_config.py`, `agentflow/tests/test_config_edit.py`

**Interfaces:**
- Produces: `integrations.AZ_CLI: str = "az_cli"`; `integrations._TOKEN_SOURCES = ("keychain", "file", AZ_CLI)`; `Validator.az_tool(self, conns: list) -> None`.

- [x] **Step 1: Write the failing tests**

In `test_integrations.py`, add `{"url": "https://dev.azure.com/contoso", "token": "az_cli"}` to `test_parse_connections_valid_forms`' table with `token == "az_cli"`, and:

```python
def test_az_cli_is_the_one_spelling():
    assert integrations.AZ_CLI == "az_cli"
    assert integrations._TOKEN_SOURCES == ("keychain", "file", "az_cli")

def test_bad_token_message_names_az_cli():
    _, errors = integrations.parse_connections([{"url": "https://dev.azure.com/contoso", "token": "AZ_CLI"}])
    assert errors[0][1] == "must be keychain, file, az_cli, or env:NAME with NAME in capitals, digits and _"
```

In `test_config.py`, beside `test_validate_keychain_tool_missing` (line 4560), using the same fixtures:
- `test_validate_az_tool_missing_is_a_warning`: a user connection `token: az_cli`, Azure on, `PATH` holding no `az` → exactly one finding at `azure_devops.connections[0].token`, level `warning`, not fixable, message `"token: az_cli needs the Azure CLI (`az`) on PATH, and it is missing; install it, or use keychain, file or env:NAME"`; no error.
- `test_validate_az_tool_present`: `PATH` holds an executable `az` → no finding at that path.
- `test_validate_az_tool_runs_no_program`: monkeypatch `subprocess.run` and `subprocess.Popen` to raise → validate still completes with the warning.
- `test_validate_az_tool_off_with_azure_off`: `azure_devops.enabled: false` → no az finding.

In `test_config_edit.py`, following `test_user_connections_field` (line 2562): `test_user_connections_field_saves_az_cli` saves `[{"url": "https://dev.azure.com/contoso", "token": "az_cli"}]` through the user save and asserts the user file's connection holds `token: az_cli` and no other key changed.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_integrations.py agentflow/tests/test_config.py agentflow/tests/test_config_edit.py -k "az_cli or az_tool or valid_forms or bad_token" --import-mode=prepend -q`
Expected: FAIL (`AZ_CLI` missing, `az_cli` refused, no warning).

- [x] **Step 3: Implement**

`AZ_CLI` and `_TOKEN_SOURCES` per C1; `az_tool` per C5 with `self.add("warning", ...)` (`config.py:2138`), checking `shutil.which("az") is None` once and running no program.

- [x] **Step 4: Run the tests and see them pass**

Run: the Step 2 command. Expected: PASS. Then `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 5: Commit** (the runner commits in a run): `Accept token: az_cli and warn when az is missing`

---

### Task 2: Fetch the Entra token from `az` and keep it in memory

**Depends on:** Task 1

**Files:**
- Create: `agentflow/tests/bin/az` (executable, `#!/usr/bin/env python3`, stdlib only)
- Create: `agentflow/tests/fake_az.py` (the test helper every later task imports)
- Modify: `agentflow/ado_auth.py` (`_REASONS`, `AdoAuthError` docstring, `_source`, `_fix`, `token`, `store`, `forget`; new names below)
- Modify: `agentflow/tests/fake_ado.py` (sentinels and `leaks`)
- Test: `agentflow/tests/test_ado_auth.py`

**Interfaces:**
- Consumes: `integrations.AZ_CLI` (Task 1).
- Produces (C2): constants `AZ_RESOURCE`, `AZ_TIMEOUT_S`, `AZ_STDOUT_MAX`, `AZ_TOKEN_MAX`, `AZ_EARLY_S`, `AZ_ENV_NAMES = ("PATH", "HOME", "AZURE_CONFIG_DIR", "AZURE_EXTENSION_DIR", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy", "REQUESTS_CA_BUNDLE", "LANG", "LC_ALL", "TMPDIR")`; `@dataclass(frozen=True) class AzToken(token: str = field(repr=False), expires_on: int | None)`; `parse_az(raw: bytes) -> AzToken | None`; `token(conn) -> str` (az branch); `drop_cached(conn, token: str) -> None`; `last_expiry_known(conn) -> bool | None`; `az_signed_in(conn) -> bool`; `store(conn, pat)` raising `az_source`; `forget(conn, remaining) -> False` for az_cli. Private: `_now() -> float` (returns `time.time()`; the tests' frozen clock), `_KEPT: dict[tuple[str, str], AzToken]`, `_KNOWN: dict[tuple[str, str], bool]`, `_AZ_LOCK = threading.Lock()`, `_az_exe(conn) -> str`, `_az_env() -> dict[str, str]`, `_az(conn, args) -> subprocess.CompletedProcess[bytes]`.
- Produces (tests): `fake_ado.AZ_SENTINEL = "SENTINELaz1head.SENTINELaz1body.SENTINELaz1sig"`, `fake_ado.AZ_SENTINEL2 = "SENTINELaz2head.SENTINELaz2body.SENTINELaz2sig"` (both match `_JWT`); `leaks` also reports either (raw, and the base64 of `:<token>`); `tests/bin/az` as below; `fake_az.install(monkeypatch, folder: Path, *, now: float = 1_900_000_000.0) -> FakeAz`, which puts `tests/bin` first on `PATH`, sets `AZURE_CONFIG_DIR` to `folder`, monkeypatches `ado_auth._KEPT` and `ado_auth._KNOWN` to `{}`, freezes `ado_auth._now` at `now`, and writes a default script playing `AZ_SENTINEL` with `expires_on = int(now) + 3600`; `FakeAz.script(token: list[dict], show_exit: int = 0) -> None` rewrites the script (and resets the cursor), `FakeAz.calls() -> list[dict]` reads the log, and `FakeAz.at(t: float) -> None` moves the frozen clock.

**The fake `az`.** `ado_auth` hands `az` only `AZ_ENV_NAMES`, so a `FAKE_AZ_*` variable would never reach it: the fake is scripted through `AZURE_CONFIG_DIR` (allow-listed, `az`'s own config folder). It reads `$AZURE_CONFIG_DIR/fake-az.json`: `{"show": {"exit": 0}, "token": [{"reply": <object or string>, "raw": "<stdout text, wins over reply>", "stderr": "...", "exit": 0, "sleep": 0}]}`; `account show --output none` uses `show` (default exit 0, prints nothing); `account get-access-token --resource 499b84ac-1321-427f-aa17-267ca6975798 --output json` plays the next `token` entry (the last repeating, the place kept in `$AZURE_CONFIG_DIR/fake-az.cursor`); any other argv writes `fake az: unexpected argv` to stderr and exits 2. Each call appends `{"argv": [...], "env": [sorted names]}` as one JSON line to `$AZURE_CONFIG_DIR/fake-az-calls.jsonl` (names only, never values). The module docstring says all of this, like `tests/bin/gh`'s.

- [x] **Step 1: Write the failing tests**

Add a fixture `az(home, tmp_path, monkeypatch)` that returns `fake_az.install(monkeypatch, tmp_path / "azcfg")`. Extend `KINDS` with `"no_az", "az_failed", "az_reply", "az_source"`. Tests (`conn(token="az_cli")`):

```python
GOOD = {"accessToken": AZ_SENTINEL, "tokenType": "Bearer", "expires_on": 1_900_003_600}

@pytest.mark.parametrize("reply, want", [
    (GOOD, ("tok", 1_900_003_600)),
    ({**GOOD, "expires_on": "1900003600"}, ("tok", 1_900_003_600)),
    ({k: v for k, v in GOOD.items() if k != "expires_on"}, ("tok", None)),
    ({**GOOD, "expires_on": True}, ("tok", None)),
    ({**GOOD, "expires_on": 1.9e9}, ("tok", None)),
    ({**GOOD, "expires_on": -5}, ("tok", None)),
    ({**GOOD, "expires_on": "1900003600123"}, ("tok", None)),   # 13 digits
    ({**GOOD, "expires_on": "１９００"}, ("tok", None)),         # non-ASCII digits
    ({"accessToken": AZ_SENTINEL, "expiresOn": "2030-01-01 10:00:00.000000"}, ("tok", None)),
    ({**GOOD, "tokenType": "PAT"}, None),
    ({**GOOD, "accessToken": "a.b+c.d"}, None), ({**GOOD, "accessToken": "a.b/c.d"}, None),
    ({**GOOD, "accessToken": "a.b=.d"}, None), ({**GOOD, "accessToken": "a.b c.d"}, None),
    ({**GOOD, "accessToken": "a.b\nc.d"}, None), ({**GOOD, "accessToken": "a.bé.d"}, None),
    ({**GOOD, "accessToken": "a.b"}, None), ({**GOOD, "accessToken": "a.b.c.d"}, None),
    ({**GOOD, "accessToken": "a..d"}, None),
    ({**GOOD, "accessToken": "a" * 8192 + "." + "b" * 8190 + ".c"}, None),   # 16 385 characters, each part in range
    ([GOOD], None), ({**GOOD, "accessToken": 7}, None),
])
def test_parse_az_table(reply, want): ...   # want None -> parse_az(json bytes) is None; else token == AZ_SENTINEL and expires_on == want[1]
```

and, each asserting exactly what its name says:
- `test_parse_az_refuses_non_json_too_big_and_too_deep`: `b"not json"`, `b" " * 65537`, `b"[" * 100_000` → `None`, no exception.
- `test_parse_az_accepts_surrounding_whitespace` (Review Focus 2): `b"\n  " + json.dumps(GOOD).encode() + b"\n"` → an `AzToken`.
- `test_az_token_repr_hides_the_token`: `AZ_SENTINEL not in repr(parse_az(...))`.
- `test_token_runs_the_fixed_command_with_the_allow_listed_env`: monkeypatch extra env (`AGENTFLOW_RUN`, `AGENTFLOW_ADO_TEST_PAT`, `HTTPS_PROXY`, `SECRET_X`) → one logged call whose `argv[1:]` is `["account", "get-access-token", "--resource", "499b84ac-1321-427f-aa17-267ca6975798", "--output", "json"]`, whose `env` names are a subset of `AZ_ENV_NAMES` and include `HTTPS_PROXY` and `AZURE_CONFIG_DIR`, and none starts with `AGENTFLOW`.
- `test_token_is_reused_while_fresh`: five `token(c)` calls → one logged `get-access-token`.
- `test_token_is_fetched_again_at_expires_on_minus_300`: frozen clock moved to `1_900_003_300.0` → a second call (script plays `AZ_SENTINEL2`) returns `AZ_SENTINEL2`; at `1_900_003_299.0` it does not.
- `test_a_token_without_expires_on_is_never_kept`: two calls → two `az` runs; `last_expiry_known(c) is False`.
- `test_last_expiry_known`: `None` before any fetch; `True` after a good one; unchanged by a failed one.
- `test_a_token_near_expiry_is_used_and_fetched_again` (Review Focus 3): `expires_on = now + 60` → returned; the next call runs `az` again.
- `test_tokens_are_kept_per_organization` (Review Focus 4): connections for `contoso` and `fabrikam` (script plays `AZ_SENTINEL`, then `AZ_SENTINEL2`) → each `token` keeps its own; `drop_cached(contoso, AZ_SENTINEL)` leaves fabrikam's.
- `test_drop_cached_only_the_same_token`: kept `AZ_SENTINEL`; `drop_cached(c, AZ_SENTINEL2)` keeps it (no new `az` run on the next `token`); `drop_cached(c, AZ_SENTINEL)` drops it (one more run). `drop_cached` on a keychain connection does nothing.
- `test_az_missing_or_relative_is_no_az`: `PATH` without `tests/bin` → `AdoAuthError` kind `no_az`; `PATH` = `"."` with an `az` in the cwd → `no_az`; message `"Azure DevOps token for organization contoso (the Azure CLI sign-in): the Azure CLI (`az`) is not on PATH."`; fix `"Install the Azure CLI (`az`) so it is on PATH, or set the connection for contoso to keychain, file or env:NAME."`.
- `test_az_failure_kinds`: exit 1 → `az_failed`; `sleep` 3 with `AZ_TIMEOUT_S` monkeypatched to 1 → `az_failed`; `raw` `"{}"` → `az_reply`; each error passes `clean(exc, AZ_SENTINEL)` and its fix is section 2's text for the kind.
- `test_az_stderr_never_reaches_the_error` (Review Focus 1): exit 1 with `stderr` = `AZ_SENTINEL + " ERROR: please run az login"` → `clean(exc, AZ_SENTINEL, "please run az login")`.
- `test_two_threads_run_az_once`: `sleep` 0.5; two threads call `token(c)` at once → both get `AZ_SENTINEL`; one logged `get-access-token`.
- `test_az_signed_in`: show exit 0 → `True`; exit 1 → `False`; `AZ_TIMEOUT_S` 1 with a sleeping show → `False`; no `az` → raises kind `no_az`; nothing kept (`_KEPT == {}`).
- `test_store_az_cli`: a bad PAT → `malformed`; a good PAT → `az_source` with fix `"The connection for contoso signs in with the Azure CLI; nothing is stored. Change its token source to save a PAT."`; no `az` call logged and no keychain call (`calls(home) == []`).
- `test_forget_az_cli_keeps_everything`: with a token kept and a keychain PAT stored for `contoso` → `forget(c, []) is False`, `_KEPT == {}`, the keychain still holds the PAT.
- Add `token: az_cli` to `test_no_fallback_between_sources` and `test_errors_hold_no_token` so a missing `az` never falls back to a stored PAT.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ado_auth.py --import-mode=prepend -q`
Expected: FAIL (`parse_az`, `AZ_SENTINEL`, the az branch missing).

- [x] **Step 3: Implement**

- `tests/bin/az` as described above; `chmod +x`. `fake_az.py` as in Interfaces.
- `fake_ado.py`: the two sentinels and `leaks` over all three secrets.
- `ado_auth.py`: `_REASONS` gains C2's four entries; `_source` gains `("az_cli", "the Azure CLI sign-in")` for `conn.token == integrations.AZ_CLI`; `_fix` returns section 2's text for `no_az`, `az_failed`, `az_reply`, `az_source` (with `conn.org`); the docstring lists the new kinds.
- `parse_az`: refuse `len(raw) > AZ_STDOUT_MAX`, decode UTF-8, `json.loads` inside `except (ValueError, RecursionError)`, require a `dict`; `accessToken` a `str`, `len <= AZ_TOKEN_MAX`, `re.fullmatch(r"[A-Za-z0-9_-]{1,8192}\.[A-Za-z0-9_-]{1,8192}\.[A-Za-z0-9_-]{1,8192}", ...)`; `tokenType` absent or `== "Bearer"`; `expires_on` an `int` that is not a `bool` with `0 <= v < 10**12`, or a `str` matching `[0-9]{1,12}`, else `None`.
- `_az_exe`: `shutil.which("az")`, absolute, else `_error("no_az", conn)`. `_az_env`: `PATH` (default `""`) plus each other name of `AZ_ENV_NAMES` present in `os.environ`. `_az`: `subprocess.run([exe, *args], stdin=DEVNULL, capture_output=True, timeout=AZ_TIMEOUT_S, env=_az_env())`, mapping `SubprocessError`/`OSError` to `_error("az_failed")`; never touches `.stderr`.
- `token`: `source == "az_cli"` → `_az_token(conn)`, which under `_AZ_LOCK` returns `_KEPT[(conn.origin, conn.org)]` while `expires_on - AZ_EARLY_S > _now()`, else runs `_az`, maps non-zero exit to `az_failed` and `parse_az(...) is None` to `az_reply`, sets `_KNOWN[key] = expires_on is not None`, keeps it only when `expires_on` is not `None`, and returns it.
- `drop_cached`, `last_expiry_known`, `az_signed_in` (runs `account show --output none` through `_az`; an `az_failed` from `_az` becomes `False`), `store` (after the `_STORE` check, `az_cli` raises `az_source`), `forget` (first line: `az_cli` drops the kept token under the lock and returns `False`).

- [x] **Step 4: Run the tests and see them pass**

Run: the Step 2 command. Expected: PASS (the existing keychain, file and env tests unchanged). `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 5: Commit**: `Fetch a Microsoft Entra token from az for token: az_cli and keep it in memory`

---

### Task 3: Bearer on the wire: REST, git and redaction

**Depends on:** Task 2

**Files:**
- Modify: `agentflow/ado_http.py:263-283` (`_call`), `agentflow/ado_auth.py:302` (`git_env`), `agentflow/git_auth.py:27,84` (`_BEARER`, `redact`)
- Modify: `agentflow/tests/fake_ado.py` (`FakeAdo.require_auth`)
- Test: `agentflow/tests/test_ado_http.py`, `agentflow/tests/test_ado_auth.py`, `agentflow/tests/test_git_auth.py`

**Interfaces:**
- Consumes: `ado_auth.drop_cached`, `AZ_SENTINEL`, `AZ_SENTINEL2`, the fake `az` (Task 2).
- Produces: C3 (no signature change); `ado_auth.git_env(conn, token, index=0)` giving `"Authorization: Bearer <token>"` for az_cli; `git_auth._BEARER = "Authorization: Bearer "`; `FakeAdo.require_auth(value: str | None) -> None`: with a value, a REST request whose `Authorization` header is not exactly it gets a 401 with an empty body (recorded like any request); `None` turns the check off (the default).

- [x] **Step 1: Write the failing tests**

`test_ado_http.py` (the existing `fake` fixture, plus `fake_az.install` from Task 2):
- `test_az_cli_sends_bearer`: `fake.require_auth(f"Bearer {AZ_SENTINEL}")`; `ado_http.request(az_conn, AZ_SENTINEL, "GET", ["connectionData"], project=False)` succeeds.
- `test_pat_still_sends_basic`: `fake.require_auth("Basic " + base64.b64encode(f":{SENTINEL}".encode()).decode())`; a keychain connection's request succeeds (byte-identical header).
- `test_401_and_403_drop_the_kept_token` (parametrized on 401 and 403): kept `AZ_SENTINEL`; `fake.require_auth(f"Bearer {AZ_SENTINEL2}")` for 401 (a scripted 403 reply for 403); the request raises the same `AdoError` kind and status as today; exactly one request reached the fake (no retry); the next `ado_auth.token(c)` runs `az` once more and returns `AZ_SENTINEL2`, and a request with it passes.
- `test_a_pat_401_drops_nothing`: a keychain connection's 401 leaves `ado_auth._KEPT` untouched.
- `test_a_reply_echoing_the_bearer_token_is_redacted`: like `test_a_reply_is_redacted_before_it_is_returned`, with `AZ_SENTINEL`.

`test_ado_auth.py`: `test_git_env_az_cli_is_bearer` → the same three keys as `test_git_env`, `GIT_CONFIG_VALUE_0 == f"Authorization: Bearer {AZ_SENTINEL}"`; the PAT tests unchanged.

`test_git_auth.py`:
- `test_env_for_pat_with_az_cli_gives_bearer` (like `test_env_for_pat_gives_the_three_variables`, user file `token: az_cli`, `git_auth: pat`, fake `az` scripted): the three variables, the organization's scope, the Bearer value.
- `test_redact_scrubs_the_bearer_token`: `redact(f"fatal: {AZ_SENTINEL} refused", env)` → no `AZ_SENTINEL`.
- `test_env_for_az_failure_is_loud`: like `test_env_for_token_failure_is_loud`, with `az` exiting 1 → the same error path, text says "run `az login`" (from the fix) and holds no sentinel.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ado_http.py agentflow/tests/test_ado_auth.py agentflow/tests/test_git_auth.py --import-mode=prepend -q`
Expected: FAIL (Basic sent for az_cli, no `require_auth`, no drop).

- [x] **Step 3: Implement**

- `_call`: `headers["Authorization"]` is `f"Bearer {token}"` when `conn.token == integrations.AZ_CLI`, else today's Basic. Before `raise _status_error(...)`, build the error; when `err.kind in ("auth", "policy")` and the connection is az_cli, `from agentflow import ado_auth` (function-level) and `ado_auth.drop_cached(conn, token)`; then raise it.
- `git_env`: the value's header part picks Bearer for az_cli; keys and scope unchanged.
- `git_auth.redact`: collect values starting with `_BASIC` (as today) and with `_BEARER`; for a Bearer value scrub `value[len(_BEARER):]` with `ado_http.redact`.
- `FakeAdo.require_auth`: store the value under the lock; the REST handler checks it before routing (git requests keep `serve_git`'s own check).

- [x] **Step 4: Run the tests and see them pass**

Run: the Step 2 command. Expected: PASS. `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 5: Commit**: `Send the Entra token as a Bearer header to Azure DevOps and git`

---

### Task 4: Doctor rows for an `az_cli` connection

**Depends on:** Task 3

**Files:**
- Modify: `agentflow/doctor.py:316` (`_ado_refusal`), `:331` (`ado_valid_row`), `:353` (`ado_scope_rows`), `:378` (`_git_auth_row`), `:395` (`_source_label`), `:402` (`_ado_checks`)
- Test: `agentflow/tests/test_doctor.py`

**Interfaces:**
- Consumes: `ado_auth.az_signed_in`, `ado_auth.last_expiry_known`, `ado_auth.token` (Task 2); Bearer requests (Task 3).
- Produces: C7. `_ado_refusal(name, exc, scope="", az=False) -> Check`. Two private pure helpers name the place, because `_ado_refusal` has no connection: `_az_org_fix(org: str) -> str` gives `"the signed-in account cannot use organization <org>: run `az login --tenant <the organization's tenant>` or `az account set`, or ask an administrator to add your account"`; `_az_scope_fix(scope: str, project: str | None) -> str` gives `"ask a project administrator for access to <scope> in <project>"` (without ` in <project>` when `project` is None). `_ado_refusal(az=True)` gives, for `auth` with a scope, detail `"the signed-in account may not use <scope>"`; `ado_valid_row` and `ado_scope_rows` pass `az=conn.token == integrations.AZ_CLI` and, for an `auth` refusal, `dataclasses.replace` the fix with the helper's text. `policy` and warn rows keep today's text.

- [x] **Step 1: Write the failing tests**

Using `test_doctor.py`'s existing Azure fixtures (FakeAdo, user file) with the connection `token: az_cli` and the fake `az`:
- `test_ado_az_rows_signed_in`: rows in order `ado connection` (detail `"contoso/Fabrikam, token from the Azure CLI sign-in (az_cli), git auth credential_manager"`), `ado az` ok `"az is signed in"`, `ado token` ok `"fetched from the Azure CLI sign-in"`, then `ado token valid` ok; every REST request carried `Bearer AZ_SENTINEL`.
- `test_ado_az_missing`: no `az` on PATH → last row `Check("ado az", "fail", "az is not on PATH", <the no_az fix>)`; no request reached the fake; no `ado token` row.
- `test_ado_az_signed_out`: show exit 1 → `Check("ado az", "fail", "az is not signed in", "run `az login` (add --allow-no-subscriptions for an account with no Azure subscription)")`; no request reached the fake; no `get-access-token` logged.
- `test_ado_token_warns_without_expires_on`: reply without `expires_on` → `Check("ado token", "warn", "az prints no expires_on, so the token is fetched again for every call", "update the Azure CLI (`az upgrade`)")`, and the later rows still run.
- `test_ado_token_fails_with_the_az_text`: get-access-token exit 1 → `ado token` fail with `str(exc)` and `exc.fix` (holds "az login").
- `test_one_get_access_token_per_doctor`: the whole doctor run logs exactly one `get-access-token`.
- `test_ado_token_valid_refused_names_the_tenant`: `connectionData` 401 → fix `_az_org_fix("contoso")`'s text, verbatim as above.
- `test_ado_scopes_account_wording`: a scope probe 401 → detail `"the signed-in account may not use Code"`, fix `"ask a project administrator for access to Code in Fabrikam"`; a `policy` refusal keeps today's text.
- `test_ado_git_auth_bearer` (skip without `git http-backend`, as the other git tests do): `git_auth: pat`, `serve_git(..., auth=f"Bearer {AZ_SENTINEL}")` → `ado git auth` ok; refused → fix `"run `az login`, and check that your account can read the repository"`.
- `test_source_label_names_az_cli`: `_source_label(az_conn) == "az_cli"`.
- `test_pat_rows_unchanged`: the existing PAT doctor tests pass untouched (run, don't edit).
- After each az test: `not leaks(rows, fake.requests' path/query/body)`.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor.py -k "ado" --import-mode=prepend -q`
Expected: FAIL on the new tests.

- [x] **Step 3: Implement**

C7's row list in `_ado_checks`: for az_cli, the connection row's detail, then `az_signed_in` (its `no_az` `AdoAuthError` → the missing row with `exc.fix`; `False` → the signed-out row; both return early), then `token` (fail as today), then the warn row when `last_expiry_known(conn) is False` else the ok row, then the rows after as today. `_git_auth_row` picks the az fix for `az_cli` with `git_auth: pat`. `_source_label` accepts `integrations.AZ_CLI`.

- [x] **Step 4: Run the tests and see them pass**

Run: the Step 2 command, then `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor.py --import-mode=prepend -q`. Expected: PASS. `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 5: Commit**: `Check the Azure CLI sign-in in doctor for an az_cli connection`

---

### Task 5: The dashboard's Azure routes for an `az_cli` connection

**Depends on:** Task 4

**Files:**
- Modify: `agentflow/integrations_view.py:217-240` (`azure_test`), `:258-284` (`azure_token`); add `AZ_NO_PAT` beside the other refusal texts
- Test: `agentflow/tests/test_dashboard.py` (the Azure route tests live there, near line 5052)

**Interfaces:**
- Consumes: Task 2's `store`/`forget`/`token`, Task 4's az wording through `_rows`.
- Produces: C6. `AZ_NO_PAT = "this connection signs in with the Azure CLI; it takes no PAT"`.

- [ ] **Step 1: Write the failing tests**

With the user file's connection `token: az_cli`, the fake `az` and `FakeAdo`, calling the route functions (or the routes, as the neighbouring tests do):
- `test_azure_test_az_cli_runs_az_and_the_checks`: `{"url": ...}` → 200, `ok` true, the checks are `_rows`' rows (no `ado az` row, no expiry warn row), one `ado_connection_tested` line in `integrations.log`, one `get-access-token` logged.
- `test_azure_test_az_cli_signed_out`: get-access-token exit 1 → 200 `{"ok": false, "checks": [{"name": "ado token", "status": "fail", ...}]}`, fix holds "az login".
- `test_azure_test_az_cli_refuses_a_pat`: `{"url", "pat": PAT}` → `(400, {"error": AZ_NO_PAT})`; no request reached the fake; no `az` call logged.
- `test_azure_test_refusal_order`: a bad URL → `URL_REFUSED`; a malformed `pat` on an az_cli connection → `BAD_PAT` (not `AZ_NO_PAT`).
- `test_azure_token_az_cli_is_409`: `{"url", "pat": PAT}` → `409`, `{"error": <the az_source fix>}`; no request; nothing in the keychain or token file; no `ado_token_replaced` line.
- `test_azure_remove_az_cli_keeps_a_stored_pat`: a PAT stored in the keychain for `contoso`, then remove the az_cli connection → 200, `token_forgotten` false, no `error` key, the keychain still holds the PAT, no `ado_token_removed` line.
- `test_user_status_az_cli_token`: `user_status` serves `"token": "az_cli"` for the row.
- Each ends with `not leaks(...)` over `integrations.log` and the answers.

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py -k "azure" --import-mode=prepend -q`
Expected: FAIL (a PAT is accepted for an az_cli connection; `azure_token` probes before refusing).

- [ ] **Step 3: Implement**

`azure_test`: after the `BAD_PAT` check, `if pat is not None and mine is not None and mine.token == integrations.AZ_CLI: return 400, {"error": AZ_NO_PAT}`, then `NO_CONNECTION` as today. `azure_token`: the pre-probe `store` call also runs for `mine.token == integrations.AZ_CLI` (it raises `az_source` → 409). `azure_remove` needs no change (the test pins it).

- [ ] **Step 4: Run the tests and see them pass**

Run: the Step 2 command. Expected: PASS. `uvx ruff@0.17.4 check .` → `All checks passed!`

- [ ] **Step 5: Commit**: `Refuse a PAT for an az_cli connection in the Integrations routes`

---

### Task 6: The Integrations panel offers "Azure CLI sign-in"

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/dashboard_ui/user_settings.js:153` (`connectionLine`), `:204` (`azureRequest`), `:250` (remove toast), `:282-305` (`addRow`)
- Test: `agentflow/tests/test_dashboard_js.py` (beside `test_a_connection_line_says_what_is_stored_and_what_passed`, line 3946)

**Interfaces:**
- Consumes: `user_status`' `"token"` value (unchanged route).
- Produces: one `<datalist id="conn-token-sources">` per panel with options `keychain`, `file`, `az_cli` (label `Azure CLI sign-in`); the token input's `list` attribute names it and its placeholder is `"keychain, file, az_cli or env:NAME"`; `connectionLine(c)` for `c.token === "az_cli"` returns `"Azure CLI sign-in; nothing is stored"` plus `", last checked YYYY-MM-DD"` when `checked_at` is a string; `azureRequest(action, conn, input, out)` accepts `input === null` (sends no `pat`).

- [ ] **Step 1: Write the failing tests** (the file's existing harness)
- `test_token_field_offers_az_cli`: the datalist holds the three options, `az_cli`'s label is `Azure CLI sign-in`, the placeholder is the new text.
- `test_an_az_cli_row_has_no_pat_and_no_save_token`: a saved row with `token: "az_cli"` draws no password input and no "Save token" button, keeps "Test" and "Remove"; its line reads `"Azure CLI sign-in; nothing is stored"` (and `", last checked 2026-12-09"` with `checked_at`).
- `test_az_cli_test_sends_no_pat`: pressing Test posts `{"url": ...}` only.
- `test_removing_an_az_cli_connection_says_removed`: an answer `{"token_forgotten": false}` with no `error` toasts `"Connection removed"`.
- A keychain row still draws the PAT input and "Save token" (`test_the_connections_field_sends_the_list_it_shows` unchanged).
- The file's label scan (`innerHTML` and the like) still passes.

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py -k "connection or az_cli or token_field" --import-mode=prepend -q`
Expected: FAIL.

- [ ] **Step 3: Implement** with `el(...)` and text labels only; `azureRequest` reads `input ? input.value : ""` and clears only a given input; the remove toast shows the failure text only when `answer.token_forgotten === false && answer.error`.

- [ ] **Step 4: Run the tests and see them pass**

Run: the Step 2 command, then the whole `test_dashboard_js.py`. Expected: PASS. `uvx ruff@0.17.4 check .` → `All checks passed!`

- [ ] **Step 5: Commit**: `Offer Azure CLI sign-in as a token source in the Integrations panel`

---

### Task 7: Deny Claude the Azure DevOps `az` commands in an `az_cli` repository's runs

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/agents.py:109` (`AgentCall.deny_az`), `:1031` (`AZ_RUNNER_ONLY_DENY`), `:1136` (deny assembly)
- Modify: `agentflow/lanes.py:1188` (`_agent_call`, plus a new `Executor._deny_az`), `agentflow/sizing_lane.py:480`
- Test: `agentflow/tests/test_agents.py`, `agentflow/tests/test_headless.py`

**Interfaces:**
- Consumes: `integrations.AZ_CLI` (Task 1), `integrations_run.connection_for(repo, cfg)`.
- Produces: C8. `AZ_RUNNER_ONLY_DENY: tuple[str, ...] = ("Bash(az account get-access-token*)", "Bash(az rest*)", "Bash(az devops*)", "Bash(az repos*)", "Bash(az boards*)", "Bash(az pipelines*)")`; `AgentCall.deny_az: bool = False`; `Executor._deny_az(self) -> bool`: `True` when `integrations_run.connection_for(self.run.repo, self.cfg)` returns a connection whose `token == integrations.AZ_CLI`; `False` when it returns `None` or another source; on `layers.LayerError` (an unreadable user file) it returns `True` (fail closed: the rules only take commands away, and `connection_for` returns `None` before reading the file for a pair that needs no Azure DevOps, so a GitHub repository's argv is never affected).

- [ ] **Step 1: Write the failing tests**

`test_agents.py`:
- `test_deny_az_adds_the_six_rules_after_gh`: a `ClaudeAgent` argv for `AgentCall(..., deny_az=True)` → the `--settings` deny list holds `AZ_RUNNER_ONLY_DENY` in order, immediately after `"Bash(gh *)"`; the same for a `read_only_role` call.
- `test_without_deny_az_the_argv_is_unchanged`: `deny_az=False` argv `==` the argv of a call built without the field.
- `test_codex_argv_ignores_deny_az`: `CodexAgent` argv equal with and without.
- `test_az_rules_name_no_value`: every rule matches `r"Bash\(az [a-z -]+\*\)"`.

`test_headless.py` (with `flow_repo`, `run_impl` and `flow_repo.calls()` as the deny tests at line 148 do; the repository made Azure Repos the way `azure_fixture.setup` does, but with the user file written in the test so its connection says `token: az_cli`, because `setup`'s `token=` parameter comes in Task 8; no `az` runs, since `_deny_az` reads no token):
- `test_an_az_cli_run_denies_az`: the recorded argv's deny list contains `AZ_RUNNER_ONLY_DENY` after `*RUNNER_ONLY_DENY`.
- `test_a_pat_or_github_or_azure_off_run_does_not`: parametrized on `token: env:NAME`, a GitHub repository, and `azure_devops.enabled: false` → the deny list equals today's (`test_settings_hold_only_...`'s list).
- `test_deny_az_follows_the_user_file_per_call` (Review Focus 5): two calls of one run, the user file switched from `az_cli` to `keychain` between them → the first carries the rules, the second does not.
- `test_a_sizer_call_carries_deny_az`: a sizing session of an az_cli run carries the rules (use the existing sizer test helper in `test_sizing*.py` if one sets up the call; otherwise assert on `Executor._sizer_call`'s `AgentCall`).

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_agents.py agentflow/tests/test_headless.py -k "deny" --import-mode=prepend -q`
Expected: FAIL (`deny_az` unknown).

- [ ] **Step 3: Implement**

`deny = [*(Edit(./...)), *RUNNER_ONLY_DENY, *(AZ_RUNNER_ONLY_DENY if call.deny_az else ())]`. `_agent_call` and the sizer's `AgentCall` pass `deny_az=self._deny_az()`; `_deny_az` imports `integrations_run` at function level (it loads nothing Azure).

- [ ] **Step 4: Run the tests and see them pass**

Run: the Step 2 command, then `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_agents.py agentflow/tests/test_headless.py --import-mode=prepend -q`. Expected: PASS. `uvx ruff@0.17.4 check .` → `All checks passed!`

- [ ] **Step 5: Commit**: `Deny Claude the Azure DevOps az commands in an az_cli repository's runs`

---

### Task 8: The A3–A7 flows with `token: az_cli`

**Depends on:** Task 3, Task 7

**Files:**
- Modify: `agentflow/tests/azure_fixture.py` (`setup(..., token: str = "env")`)
- Test: `agentflow/tests/test_azure_repos_run.py`, `agentflow/tests/test_azure_boards_run.py`, `agentflow/tests/test_backlog_boards.py`

**Interfaces:**
- Consumes: the fake `az`, `AZ_SENTINEL`, `AZ_SENTINEL2`, `leaks` (Task 2); `FakeAdo.require_auth` (Task 3); `AZ_RUNNER_ONLY_DENY` (Task 7).
- Produces: `azure_fixture.setup(flow, monkeypatch, fake, *, github=True, git_auth="credential_manager", patch=None, token="env")`; with `token="az_cli"` it writes `token: az_cli`, calls `fake_az.install(monkeypatch, <a fresh folder>)`, calls `fake.require_auth(f"Bearer {AZ_SENTINEL}")`, and sets no token variable. The Boards and Backlog tests build their repository through their own helpers (`boards_repo`, `rig`, `fresh`); give those helpers the same `token` keyword, passing it on to whatever writes their user file.

- [ ] **Step 1: Write the failing tests**
- `test_azure_repos_run.py::test_feature_run_with_az_cli`: as `test_feature_run_opens_updates_and_readies_a_draft` with `token="az_cli"` → `done`, the same event names in the same order as the PAT run (compare `[e["event"] for e in events]` of the two runs, host fields aside), every REST request accepted under `require_auth`, `assert_no_leaks` (now covering both az sentinels) plus the fake `az`'s log and every agent call's deny list holding `AZ_RUNNER_ONLY_DENY`.
- `test_git_auth_pat_run_with_az_cli`: as `test_git_auth_pat_run`, `serve_git(..., auth=f"Bearer {AZ_SENTINEL}")` → the push lands; no `GIT_CONFIG_*` in agent or gate env.
- `test_a_run_spanning_the_expiry_fetches_again`: after `define` is approved, move `ado_auth._now` past `expires_on - 300` and switch `require_auth` to `Bearer AZ_SENTINEL2` (the script's next entry) → `done`; the later requests carry the second sentinel; `az` logged at least two `get-access-token`.
- `test_signed_out_mid_run_stops_blocked_with_az_login`: before `finish`, rewrite `fake-az.json` so get-access-token exits 1 and clear `_KEPT` → the run stops `blocked`, its stop text holds "az login" and no sentinel; after restoring the script, `retry` finishes it.
- `test_azure_boards_run.py::test_start_claims_story_with_az_cli`: as `test_start_claims_story_and_records_events` with `token: az_cli` → the same events; then, signed out, a tracker write records its failure event and the run goes on (as `test_boards_failures_are_issue_status_failed` does for a PAT).
- `test_backlog_boards.py::test_sync_with_az_cli`: as `test_stories_become_cards_with_lane_epic_and_blocked_by` with `token: az_cli` → the same cards; `test_no_sentinel_after_sync`'s check over both az sentinels.
- `leaks` over the run dir, the state dir, `integrations.log`, the fake `gh`/`az`/git argvs and agent and gate env after each.

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_azure_repos_run.py agentflow/tests/test_azure_boards_run.py agentflow/tests/test_backlog_boards.py -k "az_cli or expiry or signed_out" --import-mode=prepend -q`
Expected: FAIL (`setup` takes no `token`).

- [ ] **Step 3: Implement** `setup`'s `token` parameter as described; no engine change is expected. If a flow fails, the fix belongs in the task that owns the code (report it rather than patching around it in the test).

- [ ] **Step 4: Run the tests and see them pass**

Run: the Step 2 command, then those three files whole (the PAT tests must pass unchanged). Expected: PASS. `uvx ruff@0.17.4 check .` → `All checks passed!`

- [ ] **Step 5: Commit**: `Run the Azure Repos and Boards flows with an az_cli connection`

---

### Task 9: Docs, changelog and version

**Depends on:** Task 1, Task 2, Task 3, Task 4, Task 5, Task 6, Task 7, Task 8

**Files:**
- Modify: `docs/agentflow-playbook.md` (§14 `azure_devops.connections` line; §19 new part "Organizations that restrict PATs: `token: az_cli`"; §12 one entry), `docs/feature-map.md` (the Azure DevOps connections entry; no new id), `CLAUDE.md` and `ARCHITECTURES.md` (one sentence on A9 in the Azure DevOps paragraph), `docs/specs/agentflow-azure-devops-proposal.md` (A9 Rollout row "(shipped, 3.71)" and the "fetched per call batch" note), `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`
- Test: `agentflow/tests/test_packaging.py`, `agentflow/tests/test_feature_map.py`, `agentflow/tests/test_invariants.py`

- [ ] **Step 1: Write the docs** per spec section 9. §19's part covers `az login` (with `--tenant` and `--allow-no-subscriptions`), the current-tenant rule, the 5-minute reuse and `az upgrade` for a missing `expires_on`, `git_auth: pat` sending Bearer, a lapsed sign-in stopping a run `blocked` ("run `az login`", then `agentflow retry`), the six deny rules being best effort (a script can still call `az`; Codex has no deny rules), and how to delete a PAT left in the keychain (`security delete-generic-password -s agentflow-ado -a <org>` / `secret-tool clear service agentflow-ado org <org>`) or the token file (`<user state root>/secrets/ado-<org>.token`).
- [ ] **Step 2: Changelog and version.** One `Added` line under `## [Unreleased]`; bump `pyproject.toml` and `ENGINE_VERSION` to `3.71` (or the next minor past `main`); rename `[Unreleased]` to `## [3.71] - <today>` and open a fresh empty `## [Unreleased]`. No engine prompt changed, so no `pack_fix.py` entry.
- [ ] **Step 3: Run the checks**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_feature_map.py agentflow/tests/test_invariants.py agentflow/tests/test_portability.py --import-mode=prepend -q`
Expected: PASS. Then `bin/agentflow validate` → `0 warnings`; `uvx ruff@0.17.4 check .` → `All checks passed!`

- [ ] **Step 4: Commit**: `Document token: az_cli and release 3.71`

---

## Spec coverage

| Spec | Task |
|---|---|
| §1, C1, C5 | 1 |
| §2, C2 (token, reuse, errors, store, forget, az_signed_in) | 2 |
| §3, §4, C3, C4, `git_env` | 3 |
| §5 (a failure in a run) | 8 (no engine change) |
| §6, C8 | 7 (and `run_env` unchanged, proven by Task 8's leak checks) |
| §7, C7 | 4 |
| §8, C6 | 5, 6 |
| §9 | 9 |
| Testing strategy "Secrets", "Unchanged" | 2–8 leak checks; explain goldens untouched |
