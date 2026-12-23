# Issue 278 (GitLab L0): the shared HTTP and token code moves into `host_http.py` and `token_store.py` — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Define the host-neutral keychain, token-file and HTTPS code once, so that the GitLab client (L1) can use it and adds no third copy.

**Architecture:** `token_store.py` takes over the keychain and token-file code that `ado_auth.py` and `ghe_auth.py` each hold. `host_http.py` takes the host-neutral half of `ado_http.py`. The shared code gets each host difference as a value (`KeychainItem`, a path, the secrets to redact) and raises what the host's `fail(kind)` returns, so it names no host.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, pytest via `uv`, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-issue-278.md`. Its "Contracts" section (C1, C2) is the interface to build; read it before Tasks 1 and 4. Each task names the Design section it implements.

**Security:** this work moves the owner-only file permission checks and the code that reads, stores and deletes tokens. Build and review it with `security-and-hardening`, and review it with the `security-auditor` agent (D4).

## Global Constraints

- Move a check with its order and its comment intact. The spec's "What must not change" table is exact: item shapes, file names, token shapes, error kinds and texts stay as they are.
- `token_store.py` imports only the stdlib, `platform_compat` and `safeio`. `host_http.py` imports only the stdlib and `forge.HostError`. Neither names a host.
- Other modules call `token_store.platform_name()` and `token_store.keychain_tool()` through the module, never by a bare imported name. `token_store` calls both through its own globals, `keychain_tool()` with no argument.
- Never raise, and never call `fail`, inside an `except` block. Note the fault inside and raise after it. `from None` is not enough: the exception stays in `__context__`.
- A token reaches a tool through stdin only. It is never in argv, a message or a `repr`.
- A moved private name leaves no alias (D12). The only aliases are `ghe_auth.TOOL_TIMEOUT_S` and `ghe_auth.FILE_MAX_BYTES`.
- Existing tests change only where they patch or what they import, never in what they assert. `test_ado_http.py` and `test_github_auth.py` do not change at all.
- Do not edit `github_auth.py`, `safeio.py`, `platform_*.py`, `.agentflow/**`, `agentflow/tests/fixtures/explain/*.txt` or the invariants baseline. A behaviour change needed there is a question for a human: stop and ask.
- No new `# noqa`, `# type: ignore` or `# pragma: no cover`. `dashboard.py` (1887 lines) and `test_dashboard.py` (5430 lines) may not grow.
- Never run the full suite locally. Never commit: the runner does.
- Line numbers are those of `f498bde4`.

## One Windows defect to fix inside `token_store.py`

`safeio.write_new` writes text, so on native Windows its `"\n"` lands on disk as `"\r\n"`. A token file saved for the first time there reads back as `tok\r`, and the host refuses it as `malformed`. (Replacing a file is not affected: `replace_file` writes bytes.) C1 says the file holds `secret` plus one `\n`, and the new tests must pass on Windows, so `write_file` uses `safeio.replace_file` when `platform_name()` is `win32`. On macOS and Linux the calls stay exactly as today. `safeio.py` is not touched. Task 1 tests this on every platform, and Task 5 records it in the changelog.

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/token_store.py` (new) | Reads, stores and deletes one token in the platform's keychain or in an owner-only file; says which keychain tool the machine has | C1: `KeychainItem`, `Fail`, `platform_name`, `keychain_tool`, `read_keychain`, `save_keychain`, `clear_keychain`, `read_file`, `write_file`, `remove_file`, `TOOL_TIMEOUT_S`, `FILE_MAX_BYTES` | `ado_auth.py`, `ghe_auth.py`, `config_validate_rules.py`, `dashboard.py` |
| `agentflow/host_http.py` (new) | One HTTPS round trip and the checks on its reply, for any host | C2: `segment`, `redact`, `depth_ok`, `parse_json`, `retry_after`, `exchange`, `Fail`, `TIMEOUT_S`, `DEPTH_MAX`, `RETRY_AFTER_MAX_S` | `ado_http.py` |
| `agentflow/ado_auth.py` | Azure's sources, token shapes, texts, the `az_cli` path and `git_env` | unchanged | as today |
| `agentflow/ghe_auth.py` | GitHub Enterprise's sources, token shapes, texts, cache and `gh_env` | unchanged | as today |
| `agentflow/ado_http.py` | Azure's origins, URLs, authorization, retry, paging and status mapping | unchanged | as today |
| `agentflow/integrations.py` | The host switches (pure) | loses `keychain_tool` | as today |
| `agentflow/tests/test_token_store.py` (new) | C1 on macOS, Linux and native Windows | none | CI's `test` and `windows` jobs |

`token_store.py` lands together with its first callers (`config_validate_rules.py`, `dashboard.py`), because `test_every_engine_module_is_reached_by_an_entry` fails for a module that nothing imports.

## Review Focus

Ways a slip would reach a person, most likely first, each with the test that pins it:

1. A token file saved for the first time on native Windows can't be read back: `test_a_new_file_holds_one_lf_on_windows_too` (Task 1).
2. A machine with no `HOME`, `PATH` or D-Bus variables, such as a service: the tool runs without them and nothing raises a `KeyError`: `test_the_environment_leaves_out_what_is_not_set` (Task 1).
3. A keychain item that exists but is empty: it is reported as `empty`, not `missing`, and `secret-tool` exiting 1 with output is `tool_failed`: `test_empty_is_not_missing` (Task 1).
4. The token file is swapped between the checks and the read: `test_a_file_swapped_during_the_read_is_refused` (Task 1).
5. A redirect refused by the new private exception carries that exception along, and with it the request's headers: `test_exchange_refuses_a_redirect_and_chains_nothing` (Task 4).

---

### Task 1: `token_store.py`, and one answer about the keychain

**Depends on:** none

Implements C1 and Design §3 and §4.

**Files:**
- Create: `agentflow/token_store.py`, `agentflow/tests/test_token_store.py`
- Modify: `agentflow/integrations.py:24-29`, `agentflow/config_validate_rules.py:1-26`, `agentflow/dashboard.py:164-185` and `:835`
- Test: `agentflow/tests/test_validate_keychain.py`, `agentflow/tests/test_dashboard_js_keychain.py:12` and `:41`, `agentflow/tests/test_host_seams.py`

**Interfaces:**
- Consumes: `safeio.ensure_dir`, `write_new`, `replace_file`, `remove`, `read_bytes`; `platform_compat.owner_only`, `make_owner_only`.
- Produces: C1, with the exact signatures of the spec. `Fail = Callable[[str], Exception]`. Also the test helper `_engine_imports(path: Path) -> set[str]` in `test_host_seams.py`, which Task 4 uses.

- [x] **Step 1: Write `agentflow/tests/test_token_store.py`**

Shared by the tests; no shell script, so the file runs on Windows:

```python
SENTINEL = "SENTINELtok0123456789"
AZURE = KeychainItem("svc-a", "contoso", (("org", "contoso"),), "label a", lookup_before_clear=True)
GHE = KeychainItem("svc-g", "git.contoso.com/fabrikam", (("host", "git.contoso.com"), ("org", "fabrikam")), "label g")

class Boom(Exception):
    def __init__(self, kind): super().__init__(kind); self.kind = kind

def fail(kind):
    assert sys.exc_info()[1] is None  # never called inside an `except`
    return Boom(kind)

def refused(action, *args) -> Boom:   # runs action(*args, fail); checks that nothing is chained and nothing leaks
    with pytest.raises(Boom) as err: action(*args, fail)
    assert err.value.__cause__ is None and err.value.__context__ is None
    assert SENTINEL not in repr(err.value)
    return err.value
```

A fixture `tool(monkeypatch, tmp_path)` returns a function `(platform, *replies) -> calls`. It patches `token_store.platform_name`, makes `token_store.shutil.which` return `str(tmp_path / name)`, and replaces `token_store.subprocess.run` with a recorder that plays `(returncode, stdout)` replies in order, or raises a reply that is an exception. `calls` holds `(argv, kwargs)`.

*Keychain tests.* `EXE` is the path `which` returned:

| Test | Asserts |
|---|---|
| `test_keychain_tool` (`darwin`, `linux`, `linux2`, `win32`, `freebsd14`) | `security`, `secret-tool`, `secret-tool`, None, None, both as an argument and with `platform_name` patched |
| `test_read_argv` (both items, both tools) | macOS `[EXE, "find-generic-password", "-s", S, "-a", A, "-w"]`; Linux `[EXE, "lookup", "service", S, *ATTRS]`; `stdin is subprocess.DEVNULL`, `timeout == 10`, `capture_output is True`, no `input` |
| `test_save_argv_and_stdin` (both, both) | macOS `[EXE, "-i"]` with input `b"add-generic-password -U -s S -a A -w <secret>\n"`; Linux `[EXE, "store", "--label", L, "service", S, *ATTRS]` with input `<secret>` and no newline; the secret is in no argv part |
| `test_clear_argv` (both, both) | macOS `delete-generic-password -s S -a A`; Linux `AZURE` runs `lookup` then `clear`, `GHE` runs `clear` only; each returns True on exit 0 |
| `test_clear_says_false_only_when_it_knows` | macOS exit 44 is False for both items; Linux `AZURE` with a `lookup` of `(1, b"")` is False and runs no `clear`; Linux `GHE` with exit 1 is `tool_failed` |
| `test_clear_drops_what_it_looked_up` | Linux `AZURE` with a `lookup` of `(0, b"\xff")` still clears and returns True |
| `test_missing` | macOS exit 44 and Linux `(1, b"")` are `missing` |
| `test_empty_is_not_missing` | `(0, b"")` and `(0, b"\n")` read as `""` on both tools; Linux `(1, b"x")` is `tool_failed` |
| `test_one_newline_is_dropped` | `b"tok\n"` is `tok`; `b"tok\n\n"` is `tok\n`; `b"tok\r\n"` is `tok\r` |
| `test_the_environment_is_minimal` | with `PATH`, `HOME`, both D-Bus names and `GH_TOKEN` set: `PATH` and `HOME` on macOS, and the two D-Bus names as well on Linux |
| `test_the_environment_leaves_out_what_is_not_set` | with all of them deleted, `env == {"PATH": ""}` on both |
| `test_no_tool` (read, save, clear) | `no_tool` when the platform is `win32`, when `which` returns None, and when it returns `os.path.join(".", name)`; no process ran |
| `test_a_failing_tool` (read, save, clear) | `(1, SENTINEL.encode())`, `OSError("x")` and `subprocess.TimeoutExpired(["x"], 10, output=SENTINEL.encode())` are each `tool_failed` |
| `test_bytes_that_are_not_ascii` | `SENTINEL.encode() + b"\xff"` is `malformed` |
| `test_save_refuses_unsafe_input` (`"a b"`, `'a"b'`, `"a'b"`, `"a\nb"`, `"é"`, `""`, each as the service, the account and the secret; on `darwin`, `linux` and `win32`) | `malformed`, and no process ran |
| `test_save_accepts_what_the_hosts_accept` | a secret `"-a_B9"` and an account `"git.contoso.com/fab-rikam"` are saved |

*Real-file tests.* They write under `tmp_path / "secrets" / "x.token"` and have no skip of any kind:

| Test | Asserts |
|---|---|
| `test_write_read_replace_remove` | `write_file` then `read_file` gives the secret; `platform_compat.owner_only` is True for the file; on POSIX the modes are `0o600` and `0o700`; a second write replaces it; `remove_file` is True, then False; `read_file` is then `missing` |
| `test_a_new_file_holds_one_lf_on_windows_too` (`platform_name` real, and patched to `win32`) | `path.read_bytes() == b"tok\n"` after the first write and after the second; `owner_only` is still True |
| `test_a_file_others_can_read_is_refused` | `chmod(0o644)` on POSIX; `icacls <path> /grant *S-1-5-32-545:R` on Windows (as in `test_platform_windows_acl.py:46`); `refused_file` |
| `test_what_is_not_a_small_regular_file_is_refused` (folder, symlink to a good file, 4097 bytes) | `refused_file`; a file of exactly 4096 bytes is read. Build the last two with `write_file` first and then write bytes in place, so the file stays owner-only |
| `test_a_file_that_is_not_ascii` | `malformed` |
| `test_a_file_swapped_during_the_read_is_refused` | patch `token_store.os.lstat` so that every call for the path after the first reports `st_ino + 1` (as in `test_github_auth.py:253-274`); `refused_file` |
| `test_write_refuses_a_folder_it_cannot_use` (the parent is a file; the parent is a symlink to a folder) | `refused_file`, and nothing is written through the link |
| `test_remove_never_follows_a_link` | the link is gone and its target is still there |
| `test_a_failed_remove` | `safeio.remove` patched to raise `PermissionError`: `tool_failed` |

- [x] **Step 2: Point the existing tests at `token_store`, and add the seam test**

- `test_validate_keychain.py`: import `github_auth` and `token_store` only; `keychain_errors` patches `token_store.platform_name`. The docstring names `token_store` and `github_auth` as the runtime. The equality test becomes:

```python
monkeypatch.setattr(github_auth, "_platform", lambda: platform)
monkeypatch.setattr(token_store, "platform_name", lambda: platform)
assert github_auth._tool_name() == token_store.keychain_tool()
```

- `test_dashboard_js_keychain.py`: import `token_store` too, and line 41 calls `token_store.keychain_tool(platform)`.
- `test_host_seams.py`: add `_engine_imports(path)`, the names of the engine modules a file imports, in any form (`from agentflow import x`, `from agentflow.x import y`, `import agentflow.x`, relative) and at any depth, found with `ast.walk`. Then:

```python
def test_the_shared_token_code_imports_no_host():
    assert _engine_imports(ENGINE / "token_store.py") == {"platform_compat", "safeio"}
```

- [x] **Step 3: Run the tests to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_token_store.py agentflow/tests/test_validate_keychain.py agentflow/tests/test_dashboard_js_keychain.py --import-mode=prepend -q`
Expected: collection errors, `cannot import name 'token_store' from 'agentflow'`.

- [x] **Step 4: Create `agentflow/token_store.py`**

Take the bodies from `ado_auth.py`: `_find` `:189`, `_run` `:197`, `_keychain_get` `:215`, the decoding in `_read_keychain` `:230`, `_read_file` `:241`, `store` `:428-436`, `_store_file` `:439`, `forget` `:467-486`, with their comments. The changes from that code:

- `conn` becomes `item` or `path`, and `_error(kind, conn)` becomes `fail(kind)`.
- Every `raise` that sits in an `except` moves after it, in the pattern of Design §4. This covers the decoding, both `lstat` blocks, the write and the removal. Keep the order of the checks and which fault gives which kind.
- `save_keychain` first checks `service`, `account` and `secret` with `fullmatch` against `[A-Za-z0-9._/-]+` and fails with `malformed` (D9), before it looks for a tool.
- `write_file` calls `safeio.replace_file` directly when `platform_name() == "win32"`, with a comment that says why (see "One Windows defect" above). `ensure_dir` and both `make_owner_only` calls stay on every platform.
- The module docstring states: the imports it may have, that a token goes to a tool only by stdin, that `fail` is called and raised outside any `except` and why, and the closed set of kinds.

- [x] **Step 5: Move the callers**

- `integrations.py`: delete `keychain_tool`.
- `config_validate_rules.py`: delete `_platform` and the imports of `sys` and `integrations`, which nothing else there uses. `_keychain_problem` calls `token_store.keychain_tool()` and `token_store.platform_name()`; its messages do not change. The module docstring names `token_store` in place of `integrations`.
- `dashboard.py`: line 835 passes `token_store.keychain_tool() is not None`. The import joins an existing line: `reverts_run, token_store,`. `sys` stays, other code uses it.

- [x] **Step 6: Run the tests to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_token_store.py agentflow/tests/test_validate_keychain.py agentflow/tests/test_dashboard_js_keychain.py agentflow/tests/test_host_seams.py agentflow/tests/test_integrations.py agentflow/tests/test_validate_ghe.py agentflow/tests/test_dashboard_ghe.py --import-mode=prepend -q`
Expected: all pass, and no test of `test_token_store.py` is skipped.

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py -k "keychain" --import-mode=prepend -q`
Expected: all pass.

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
Expected: all pass.

Run: `wc -l agentflow/dashboard.py`
Expected: 1887 or less.

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

- [x] **Step 7: Security check**

Compare `token_store.py` with `ado_auth.py:189-272` and `:439-450` side by side. Confirm that no check was dropped or reordered (regular file, owner-only, size, bounded read, same identity after the read), that no `raise` or `fail(` sits inside an `except`, and that no argv holds a secret.

- [x] **Step 8: Leave the commit to the runner**

---

### Task 2: `ado_auth.py` uses `token_store`

**Depends on:** Task 1
**Parallel group:** A

Implements Design §1 and the `_az` part of §4.

**Files:**
- Modify: `agentflow/ado_auth.py`
- Test: `agentflow/tests/test_ado_auth.py`, `agentflow/tests/test_dashboard.py:5031-5035` and `:5232-5247`

**Interfaces:**
- Consumes: C1 from Task 1.
- Produces: nothing new. The public functions of `ado_auth.py` keep their signatures, kinds and texts.

- [ ] **Step 1: Move the patches and write the new tests**

- `test_ado_auth.py`: the seven patches of `ado_auth._platform` (`:78`, `:84`, `:149`, `:278`, `:292`, `:337`, `:436`) become `token_store.platform_name`.
- `test_dashboard.py`: the `ado` fixture patches `token_store.platform_name`. `test_token_route_tool_errors` saves, patches and restores `token_store.keychain_tool`. The local `from agentflow import ado_auth` of both becomes `from agentflow import token_store`, so the file keeps its line count.
- New in `test_ado_auth.py`; each patches `subprocess.run` to raise `subprocess.TimeoutExpired(argv, 30, output=<sentinel>.encode())`:

```python
def test_a_timed_out_az_chains_nothing(az, monkeypatch):            # through ado_auth.subprocess, AZ_SENTINEL
    ...  # ado_auth.token(az_conn()) raises
    assert err.value.kind == "az_failed"
    assert err.value.__cause__ is None and err.value.__context__ is None

def test_a_timed_out_keychain_tool_chains_nothing(macos, monkeypatch):  # through token_store.subprocess, PAT
    ...  # ado_auth.token(conn()) raises
    assert err.value.kind == "tool_failed"
    assert err.value.__cause__ is None and err.value.__context__ is None
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ado_auth.py --import-mode=prepend -q`
Expected: both new tests fail, because `__cause__` is a `TimeoutExpired`. The tests patched to the other platform fail too.

- [ ] **Step 3: Rewrite the storage half of `ado_auth.py`**

- Add `_item(conn: Connection) -> token_store.KeychainItem`: service `KEYCHAIN_SERVICE`, account `conn.org`, attributes `(("org", conn.org),)`, label `f"agentflow Azure DevOps {conn.org}"`, `lookup_before_clear=True`.
- `token`: the keychain and file sources return `_checked(...)` of `token_store.read_keychain` and `token_store.read_file(token_file(conn.org), ...)`. The `env` source still passes its value to `_checked` as it is, so a trailing newline there stays `malformed` (D8).
- `store` and `forget` keep the order of their checks and call `save_keychain`/`write_file` and `clear_keychain`/`remove_file`. The `_ORG` check before a keychain save stays.
- `fail` is always `lambda kind: _error(kind, conn)`.
- `_fix` uses `token_store.keychain_tool()` and `token_store.FILE_MAX_BYTES`.
- `_az` notes the fault inside the `except` and raises `az_failed` after it.
- Delete `_platform`, `_tool_name`, `_find`, `_run`, `_keychain_get`, `_read_keychain`, `_read_file`, `_store_file`, `_MAC_MISSING`, `_BUS`, `TOOL_TIMEOUT_S`, `FILE_MAX_BYTES` and the unused imports (`stat`, `sys`, `platform_compat`, `safeio`). Keep `_az_exe` as it is (D13). The docstring gains one sentence that says `token_store` does the reading and storing.

- [ ] **Step 4: Run the tests to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ado_auth.py agentflow/tests/test_ado_http.py agentflow/tests/test_git_auth.py --import-mode=prepend -q`
Expected: all pass.

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py -k "azure or token or integrations or remove" --import-mode=prepend -q`
Expected: all pass.

Run: `wc -l agentflow/tests/test_dashboard.py`
Expected: 5430 or less.

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

- [ ] **Step 5: Security check**

Read `git diff HEAD -- agentflow/ado_auth.py agentflow/tests/test_ado_auth.py`. Confirm that a bad PAT is still refused before any process or file, that `_REASONS`, `_fix` and `token_file` give the same texts and names, and that no existing assertion changed.

- [ ] **Step 6: Leave the commit to the runner**

---

### Task 3: `ghe_auth.py` uses `token_store`

**Depends on:** Task 1
**Parallel group:** A

Implements Design §1 for GitHub Enterprise.

**Files:**
- Modify: `agentflow/ghe_auth.py`
- Test: `agentflow/tests/test_ghe_auth.py`

**Interfaces:**
- Consumes: C1 from Task 1.
- Produces: nothing new. `ghe_auth.TOOL_TIMEOUT_S` and `ghe_auth.FILE_MAX_BYTES` stay, as aliases of the `token_store` values.

- [ ] **Step 1: Move the patches and write the new tests**

- Every patch of `ghe_auth._platform` becomes `token_store.platform_name`. Both patches of `ghe_auth.subprocess` (`:62`, `:219`) become `token_store.subprocess`.
- New:

```python
@pytest.mark.parametrize("source", ["keychain", "file"])
def test_two_trailing_newlines_are_malformed(tmp_path, monkeypatch, source):   # the stored value is SENTINEL + "\n\n"
    ...
    assert err.value.kind == "malformed"

def test_a_timed_out_keychain_tool_chains_nothing(tmp_path, monkeypatch):      # TimeoutExpired(argv, 10, output=SENTINEL.encode())
    ...
    assert err.value.kind == "tool_failed"
    assert err.value.__cause__ is None and err.value.__context__ is None
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ghe_auth.py --import-mode=prepend -q`
Expected: the timeout test fails, because `__cause__` is a `TimeoutExpired`. The tests patched to the other platform fail too. The newline test can already pass: it guards the move (D8).

- [ ] **Step 3: Rewrite the storage half of `ghe_auth.py`**

- Add `_item(conn: GheConnection) -> token_store.KeychainItem`: service `KEYCHAIN_SERVICE`, account `account(conn)`, attributes `(("host", conn.hostname), ("org", conn.organization))`, label `f"agentflow GitHub Enterprise {account(conn)}"`. `lookup_before_clear` stays False: `forget` never reads a token.
- `_checked` no longer drops a newline. `_read` drops one for `env:NAME` only, before `_checked`; the shared read has already dropped it for the other two sources (D8).
- `store` and `forget` keep the order of their checks, the `_SAFE_NAME` checks and `drop_cached`. `fail` is `lambda kind: _error(kind, conn)`, and `_fix` uses `token_store.keychain_tool()`.
- `TOOL_TIMEOUT_S = token_store.TOOL_TIMEOUT_S` and `FILE_MAX_BYTES = token_store.FILE_MAX_BYTES`.
- Delete `_platform`, `_tool_name`, `_find`, `_run`, `_keychain_get`, `_read_keychain`, `_read_file`, `_store_file`, `_decoded`, `_MAC_MISSING`, `_BUS` and the unused imports (`shutil`, `stat`, `subprocess`, `sys`, `platform_compat`, `safeio`). The docstring gains one sentence that says `token_store` does the reading and storing.

- [ ] **Step 4: Run the tests to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ghe_auth.py agentflow/tests/test_git_auth_ghe.py agentflow/tests/test_dashboard_ghe.py agentflow/tests/test_doctor_ghe.py --import-mode=prepend -q`
Expected: all pass.

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

- [ ] **Step 5: Security check**

Read `git diff HEAD -- agentflow/ghe_auth.py agentflow/tests/test_ghe_auth.py`. Confirm that `forget` on Linux runs `clear` and no `lookup`, that a PAT with a leading `-` is still refused before any process or file, that the texts and file names are the same, and that no existing assertion changed.

- [ ] **Step 6: Leave the commit to the runner**

---

### Task 4: `host_http.py`, and `ado_http.py` uses it

**Depends on:** Task 1
**Parallel group:** A

Implements C2 and Design §2. It needs Task 1 only for `_engine_imports` in `test_host_seams.py`.

**Files:**
- Create: `agentflow/host_http.py`
- Modify: `agentflow/ado_http.py`
- Test: `agentflow/tests/test_host_seams.py`; `agentflow/tests/test_ado_http.py` runs unchanged

**Interfaces:**
- Consumes: `_engine_imports(path: Path) -> set[str]` from Task 1; `forge.HostError`.
- Produces: C2, with the exact signatures of the spec. `Fail = Callable[[str], HostError]`.

- [ ] **Step 1: Write the failing tests in `test_host_seams.py`**

`fail` in the second test checks `sys.exc_info()[1] is None` and returns a `forge.HostError` with a `kind`. `FakeAdo` is the loopback server that `test_ado_http.py` uses; both replies and the request go through `host_http.exchange(urllib.request.Request(fake.url + "x", headers={"Authorization": "secret"}), 10, fail, direct=True)`.

```python
def test_the_shared_http_code_imports_no_host():
    assert _engine_imports(ENGINE / "host_http.py") == {"forge"}

def test_exchange_refuses_a_redirect_and_chains_nothing():
    ...  # GET /x is a 302 with a Location on a second FakeAdo, `elsewhere`
    assert err.value.kind == "refused"
    assert err.value.__cause__ is None and err.value.__context__ is None
    assert elsewhere.requests == []

def test_exchange_returns_a_status_it_does_not_judge():
    ...  # GET /x is a 302 with no Location, then a 500 with the 20-byte body b"a" * 20
    assert first[0] == 302
    assert (second[0], second[2]) == (500, b"a" * 11)  # cap + 1 bytes
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_host_seams.py --import-mode=prepend -q`
Expected: the new tests fail, because `host_http` does not exist. (Import it inside the two `exchange` tests, so the rest of the file still runs.)

- [ ] **Step 3: Create `agentflow/host_http.py`**

Move the bodies from `ado_http.py` with their docstrings and comments: `_segment` `:115`, `_depth_ok` `:167`, `_json` `:178`, `_wait` `:203`, `_exchange` `:211`, `_Refuse` `:135`, `_opener` `:142`, `_RETRY_AFTER`, `_REDACTED` and the three constants. The changes from that code:

- `redact` and `parse_json` take `secrets: Iterable[str]` and skip an empty one. Say in `redact`'s docstring that it is a collection, never one string.
- The redirect handler raises a private `_Redirected(Exception)`. `exchange` catches it, notes `refused`, and raises `fail("refused")` after the `except`. `_Redirected` must not derive from `OSError` or `ValueError`, or it would become `network`.
- `_opener(direct: bool)` adds the empty `ProxyHandler` only when `direct` is true.

- [ ] **Step 4: Make `ado_http.py` use it**

- Delete what Design §2 lists, with no alias, and the unused imports (`ssl`, `urllib.error`).
- `_url` uses `host_http.segment`. `redact(text, token)` is `host_http.redact(text, _forms(token))`, and `_redact = redact` stays. `_policy` and `_call` use `host_http.parse_json(raw, _forms(token))`, and `_call` uses `host_http.retry_after`.
- `_call` calls `host_http.exchange(request, limit, AdoError, direct=_seam_port() is not None)`. The check `len(raw) > limit`, the retry and `_status_error` do not change.

- [ ] **Step 5: Run the tests to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ado_http.py agentflow/tests/test_host_seams.py agentflow/tests/test_finding_issues.py --import-mode=prepend -q`
Expected: all pass.

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
Expected: all pass.

Run: `git diff --stat HEAD -- agentflow/tests/test_ado_http.py`
Expected: no output.

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

- [ ] **Step 6: Security check**

Confirm in the diff that TLS still uses `ssl.create_default_context()`, that a body is redacted before it is parsed, that the reply is still read up to `cap + 1` bytes, and that `direct` is false unless the loopback seam is on.

- [ ] **Step 7: Leave the commit to the runner**

---

### Task 5: Hold the seam, run the file tests on Windows, docs and version

**Depends on:** Task 2, Task 3, Task 4

Implements Design §6 and the last seam test of §5.

**Files:**
- Modify: `.github/workflows/ci.yml`, `ARCHITECTURES.md:330` and `:334`, `CHANGELOG.md`, `pyproject.toml:7`, `agentflow/pack.py:27`
- Test: `agentflow/tests/test_host_seams.py`; `agentflow/tests/test_packaging.py` (exists, unchanged)

**Interfaces:**
- Consumes: the finished modules of Tasks 1 to 4.
- Produces: nothing a later task uses.

- [ ] **Step 1: Add the seam test that needs both hosts moved**

```python
def test_only_the_token_modules_name_the_linux_keychain_tool():
    found = {path.name for path in _engine_modules()
             if any(isinstance(n, ast.Constant) and n.value == "secret-tool"
                    for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))))}
    assert found == {"token_store.py", "github_auth.py"}
```

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_host_seams.py --import-mode=prepend -q`
Expected: all pass. A failure names a copy that Task 2 or 3 left behind.

- [ ] **Step 2: Add the new test file to the `windows` job**

In `.github/workflows/ci.yml`, put `agentflow/tests/test_token_store.py` on its own line after `agentflow/tests/test_events.py` in the "pytest (Windows subset)" command. Change nothing else in the workflow (D5).

- [ ] **Step 3: Update `ARCHITECTURES.md` §5**

- After the `ado_auth.py`, `ado_http.py` row, add: `| | `host_http.py`, `token_store.py` | The host-neutral half of a code host's client (issue-278), which names no host and imports none. `host_http.py` makes one HTTPS round trip (TLS checked, no redirect followed, a capped body) and has the reply checks: redaction, the JSON depth limit and `Retry-After`. `token_store.py` reads, stores and deletes a token in the platform's keychain (`security` or `secret-tool`) or in an owner-only file, and `keychain_tool()` is the one answer to which tool the machine has, for `validate` and the dashboard too. Each takes the host's `fail(kind)` and raises what it returns outside any `except`, so no error chains an exception that holds a token. `github_auth.py` still has its own copy. |`
- In the `ado_auth.py`, `ado_http.py` row and the `ghe_auth.py` row, add that they read and store tokens through `token_store.py`, and that `ado_http.py` sends through `host_http.py`.

- [ ] **Step 4: Bump the version**

Read `main`'s version with `git show origin/main:agentflow/pack.py`. The new version is `3.107`, or the next minor past `main` if it moved on. Set it in `pyproject.toml` and in `ENGINE_VERSION`; change nothing else in `pack.py`.

In `CHANGELOG.md`, rename `## [Unreleased]` to `## [3.107] - <build date, YYYY-MM-DD>`, add a fresh, empty `## [Unreleased]` above it, and give the new version:

```markdown
### Changed

- The keychain, token-file and HTTPS code that Azure DevOps and GitHub Enterprise use moved into `token_store.py` and `host_http.py`, one copy each (stored tokens keep working).

### Fixed

- An Azure DevOps or GitHub Enterprise token error no longer carries a chained exception that could hold the token, such as the output of a keychain tool or `az` that timed out.
- On native Windows, a token file that agentflow saves for the first time can be read back: it no longer ends in a carriage return.
```

- [ ] **Step 5: Verify the whole change**

The three test commands do not depend on each other. Expected: all pass.

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_token_store.py agentflow/tests/test_ado_auth.py agentflow/tests/test_ghe_auth.py agentflow/tests/test_ado_http.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_validate_keychain.py agentflow/tests/test_dashboard_js_keychain.py agentflow/tests/test_validate_ghe.py agentflow/tests/test_dashboard_ghe.py agentflow/tests/test_integrations.py agentflow/tests/test_host_seams.py agentflow/tests/test_github_auth.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_packaging.py --import-mode=prepend -q
```

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

Run: `git diff --stat 32657f24 -- agentflow/github_auth.py agentflow/safeio.py agentflow/tests/test_ado_http.py agentflow/tests/test_github_auth.py agentflow/tests/fixtures .agentflow docs/feature-map.md`
Expected: no output.

Run: `git diff 32657f24 -- agentflow/pack.py`
Expected: only the `ENGINE_VERSION` line.

- [ ] **Step 6: Hand over what the run can't do**

Put these in the result file's `risks`, so that they reach the PR body:

1. A person adds `ado_http.py`, `ado_auth.py`, `ghe_auth.py`, `host_http.py` and `token_store.py` to the pack's `overlays.security.when_paths` (D4).
2. A person files a follow-up issue for the same chained exception in `github_auth.py`, at lines 207 and 263 (D3).
3. The real-file tests run on Windows only in CI: check that the `windows` job's log lists no skipped test of `test_token_store.py`.

- [ ] **Step 7: Leave the commit to the runner**
