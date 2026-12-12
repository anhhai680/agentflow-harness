# GitHub HTTPS token for the runner's git calls (issue-177, G1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give every runner-owned git call to a private `github.com` HTTPS `origin` a token from one user-chosen source (`github.token`), through scoped `GIT_CONFIG_*` variables, with redaction, a clear failure line, a `doctor` row and the source name on `run_started`.

**Architecture:** A new actor module `github_auth.py` (the GitHub copy of `ado_auth.py`) finds the token from exactly one source, caches a found token per process, and builds the header variables. `git_auth.env_for` gains a GitHub branch beside the unchanged Azure one, `git_auth.redact` scrubs the GitHub header, and a new `git_auth.explain` turns git's two authentication failures into one line; `gitops._scrubbed` and `claims._run` apply it. `run_env`, `config.validate`, `state`/`pipeline` and `doctor` each take one small, additive change.

**Tech Stack:** Python 3.12 stdlib + `pyyaml>=6`; git ≥ 2.31 (`GIT_CONFIG_COUNT`); pytest with `tests/bin/gh` (fake `gh`) and `fake_ado.FakeAdo.serve_git` (`git http-backend` behind a header-checking loopback server).

**Spec:** `docs/specs/agentflow-issue-177.md` (sections 1–9, Contracts C1–C6, Decisions D1–D15). Read the section a task names; the Contracts block is the source of every name and text below.

## Global Constraints

- Engine dependencies stay stdlib + `pyyaml>=6`; no new third-party import (`test_invariants.py`).
- `github_auth.py` is imported only by `git_auth.py` (after its GitHub switch check, inside functions), `config.py` and `doctor.py`; never by `run_env.py`, `state.py` or `pipeline.py` (C1). Nothing of `ado_*` is imported on the GitHub path (section 4).
- The token never appears in argv, `.git/config`, a file the runner writes, an event, a log, a stop reason, a `GitError`/`Unreachable` text, or an agent's or gate's environment — raw, as `x-access-token:<token>`, or base64 (Boundaries "Never").
- `os.environ` is never written by `github_auth` or `git_auth`; callers merge `env_for`'s result into one subprocess's env (section 3).
- No message echoes a `github.token` value or a token, its length or a prefix (sections 1, 2).
- Token grammar `[A-Za-z0-9_-]{1,255}` after one trailing `\n` is dropped; source grammar `keychain|file|gh|none|env:[A-Z_][A-Z0-9_]{0,63}`; both `fullmatch`, ASCII only, `[0-9]` never `\d` (C1).
- The header is exactly `http.https://github.com/.extraheader` = `Authorization: Basic base64("x-access-token:<token>")`; no `http.followRedirects` entry (D14).
- `gh` is run as `[<abs gh>, "auth", "token", "--hostname", "github.com"]`, 5 s timeout, stdin closed, env only the `GH_ENV_PASS` names that are set (D8).
- Keychain item: service `agentflow-github`, account `github.com` (Linux attribute `host github.com`) (D5).
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical; Azure `env_for` tests stay unchanged in what they assert.
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!`; no new `# noqa`/`# type: ignore`/`# pragma: no cover`.
- Version `3.71` (`pyproject.toml` and `pack.ENGINE_VERSION`), or past whatever `main` holds at ship time (Assumption 1).
- Security overlay applies (`layers.py`, credential handling): implement and review with `security-and-hardening`; the review uses the `security-auditor` agent.

## Decisions this plan adds (internal, no public interface changes)

- **P1 — `env_for` reads the switches once, then dispatches on the origin's host.** Today it returns `{}` as soon as Azure is off; the GitHub branch must run with Azure off. New order: `integrations_run.switches()` (a `LayerError` → `GitError`, as today), then `_origin_url`/`Remote.parse`; an `AZURE_REPOS` host takes the unchanged Azure checks (Azure off → `{}`), a `GITHUB` host takes section 3's checks (GitHub off → `{}`), anything else `{}`. No token is read and no `ado_*`/`github_auth` module is imported for a host whose switch is off.
- **P2 — the fake `gh` is scripted through `GH_CONFIG_DIR`.** The `gh` call passes only `GH_ENV_PASS`, so `FAKE_GH_*` variables never reach it. `tests/bin/gh` answers `auth token --hostname github.com` from files in `$GH_CONFIG_DIR`: `fake_token` (printed verbatim, exit 0); absent → `no oauth token found for github.com` on stderr, exit 1; `fake_sleep` (seconds to sleep first); every call appends `{"argv": [...], "env": sorted(os.environ)}` as one JSON line to `$GH_CONFIG_DIR/auth.log`. This branch sits before any other handling.
- **P3 — test isolation.** `conftest.py` gains an autouse fixture that sets `GH_CONFIG_DIR` to a fresh tmp dir (so a real `gh` on a developer's `PATH` never finds a login) and, after the test, calls `github_auth.forget()` when `agentflow.github_auth` is in `sys.modules` (no import otherwise).
- **P4 — the loopback seam also applies to `explain`.** With `seam_scope()` set, `explain` matches `could not read Username for '<seam without trailing />'` and `Authentication failed for '<seam>` as it matches the `github.com` forms, so the real-git failure tests (which talk to `http://127.0.0.1:<port>/`) exercise the real lines (D9).
- **P5 — `claims._detail` keeps `explain`'s line.** `_detail` takes git's last line, which would drop the line `explain` prepends. When the first non-empty line starts with `"GitHub refused the token from "` or `"No GitHub token for git over HTTPS "`, `_detail` returns `f"{first} ({last})"`, made printable and cut to `_DETAIL_MAX` as today.
- **P6 — `run_env` reads `github.token` apart from the Azure connections**, so a malformed Azure list never hides the GitHub `env:NAME` (and vice versa); both go into the one cached name set.
- **P7 — an unreadable user file.** `pipeline.start_refusal` already refuses a start when the user file cannot be read (`integrations_run.parked` fails closed, `pipeline.py:177`), and `integrations_run.switches()` reads the same file, so C2's rule ("switches unreadable → `None` / text unchanged") is what an unreadable file gives in `github_source` and `explain`. `SOURCE_UNKNOWN` (D15) comes from a malformed `github.token`, and from `configured()` raising `LayerError` after `switches()` succeeded (the file changed in between). The run-level "unknown, and the run still starts" test therefore uses a malformed value.

## Review Focus

1. **Host lookalikes and case** — `https://GitHub.COM/acme/repo` gets the header; `https://github.com.evil.example/a/b`, `https://evil.example/github.com/a/b` and `http://github.com/a/b` get `{}` and read no source. Pinned in Task 3 (`test_env_for_github_host_is_exact`).
2. **Editor artefacts in a token** — a token file or env value ending in `\r\n`, starting with a UTF-8 BOM, or holding a second line is `malformed`, and neither the message nor the fix holds any of it. Pinned in Task 1 (`test_token_rejects_editor_artefacts`).
3. **`gh` noise** — `gh` writing a warning to stderr while printing the token on stdout still yields the token; `gh` printing two lines (multiple accounts) is `malformed` for `gh` and a quiet `None` unset. Pinned in Task 1 (`test_gh_reads_stdout_only`, `test_gh_two_lines`).
4. **`explain` on text that is not GitHub's failure** — an Azure origin's `could not read Username for 'https://dev.azure.com'`, a `Repository not found` with the GitHub key present, and an unreadable user file all leave the text unchanged or name `unknown`, and `explain` never raises. Pinned in Task 4 (`test_explain_leaves_other_failures`, `test_explain_never_raises`).
5. **A stale token after the user changes their mind** — editing `github.token` in the user file (new mtime) or a 401 makes the next call read the source again; a token cached for one source is never returned for another. Pinned in Task 1 (`test_cache_*`) and Task 4 (`test_wrong_token_forgets_and_tries_nothing_else`).

---

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/github_auth.py` (new) | Find the GitHub token from exactly one source; cache found tokens; build the header variables | C1 exactly (constants, `GitHubAuthError`, `token_file`, `configured`, `token`, `source_label`, `source_name`, `forget`, `seam_scope`, `git_env`) | `git_auth.py` (function-level, after the switch check), `config.py`, `doctor.py` |
| `agentflow/git_auth.py` | The scoped header for runner git calls to `origin`, its redaction and the failure line | C2: `env_for`, `redact`, `explain`, `github_source`, `SOURCE_UNKNOWN`, `GITHUB_REJECTED_LINE`, `GITHUB_NO_TOKEN_LINE` | `gitops.py`, `claims.py`, `pipeline.py`, `doctor.py` |
| `agentflow/gitops.py` | `_scrubbed` = `explain(redact(...))` | unchanged signatures | — |
| `agentflow/claims.py` | `_run` explains every origin call's output; `_detail` keeps the line (P5) | unchanged signatures | — |
| `agentflow/layers.py` | `USER_KEYS` gains `"github.token"` | C3 | — |
| `agentflow/config.py` | `validate`: pack refusal, grammar, keychain tool | C3 | — |
| `agentflow/config_edit.py` | `_PROTECTED_KEYS` gains `"github.token"` | C3 | — |
| `agentflow/run_env.py` | drop the variable `github.token: env:NAME` names | C6 | — |
| `agentflow/state.py`, `agentflow/pipeline.py` | `run_started.github_git_auth` | C4 | — |
| `agentflow/doctor.py` | `_github_git_auth_row(repo) -> Check \| None` | C5 | — |
| `agentflow/tests/bin/gh` | `auth token` answers (P2) | — | tests |
| `agentflow/tests/conftest.py` | `GH_CONFIG_DIR` + cache reset (P3) | — | tests |
| `agentflow/tests/test_github_auth.py` (new) | C1 unit tests | — | — |
| `agentflow/tests/test_github_https_run.py` (new) | whole-run leak + `run_started` test | — | — |

---

### Task 1: `github_auth.py` — the token lookup (C1)

Spec: section 2, C1, D2, D5, D6, D8. Model: `agentflow/ado_auth.py:139` (`_run`), `:183` (`_read_file`), `:46` (`AdoAuthError`); copy their rules, never import `ado_auth`.

**Files:**
- Create: `agentflow/github_auth.py`
- Modify: `agentflow/layers.py:26-33` (`USER_KEYS` += `"github.token"`)
- Modify: `agentflow/tests/bin/gh` (P2 branch at the top, and its docstring)
- Modify: `agentflow/tests/conftest.py` (P3 autouse fixture)
- Modify: `agentflow/tests/test_host_seams.py:3,20,103` (`ALLOWED` += `"github_auth.py"`, docstring)
- Test: `agentflow/tests/test_github_auth.py` (new), `agentflow/tests/test_layers.py`

**Interfaces:**
- Consumes: `layers.load_user_settings().github` (dict) and `.path`, `layers.LayerError`, `pack.user_state_root()`, `safeio.read_bytes(path, limit)`, `forge.HostError`.
- Produces (C1, exact):
  - constants `KEYCHAIN_SERVICE = "agentflow-github"`, `KEYCHAIN_ACCOUNT = "github.com"`, `TOOL_TIMEOUT_S = 10`, `GH_TIMEOUT_S = 5`, `FILE_MAX_BYTES = 4096`, `TOKEN`, `SOURCE`, `SOURCE_NAMES = ("keychain", "file", "env", "gh", "none")`, `GH_ENV_PASS = ("PATH", "HOME", "GH_CONFIG_DIR", "XDG_CONFIG_HOME", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")`, `DEFAULT_SCOPE = "https://github.com/"`
  - `class GitHubAuthError(forge.HostError)`: `__init__(self, kind: str, fix: str, message: str)`, attrs `kind`, `fix`; `str(err) == f"GitHub token for git over HTTPS ({source_label(source)}): {reason}."`
  - `token_file() -> Path`, `configured() -> str | None`, `token(source: str | None) -> str | None`, `source_label(source: str | None) -> str`, `source_name(source: str | None) -> str`, `forget() -> None`, `seam_scope() -> str | None`, `git_env(token: str, index: int = 0, scope: str = DEFAULT_SCOPE) -> dict[str, str]`

- [x] **Step 1: Write the failing tests** in `agentflow/tests/test_github_auth.py`. Sentinel `SENTINEL = "ghp_SENTINELsentinel0123456789"`; a helper `leaky(text)` true when `text` holds the sentinel, `x-access-token:<sentinel>` or its base64. Write the user file through `conftest.user_config_file()` (`github:\n  token: <value>\n`). Tests:
  - `test_configured_accepts_each_form`: `keychain`, `file`, `gh`, `none`, `env:MY_GH`, `env:_X9` round-trip; unset → `None`.
  - `test_configured_refuses_without_echo` (parametrized: `SENTINEL`, `env:lower`, `env:`, `env:` + 65×`A`, `[1, 2]`, `42`, `"Keychain"`): raises `GitHubAuthError` with `kind == "malformed"`; `"github.token"` in `str(err)`; the value's text is in neither `str(err)` nor `err.fix`.
  - `test_configured_unreadable_user_file_raises_layer_error` (a user file that is not YAML).
  - `test_source_name_table`: `None→"gh"`, `"gh"→"gh"`, `"keychain"→"keychain"`, `"file"→"file"`, `"env:MY_GH"→"env"`, `"none"→"none"`; every result in `SOURCE_NAMES`.
  - `test_source_label_table`: `"the keychain (agentflow-github)"`, `"the token file github.token"`, `"the environment variable MY_GH"`, `"gh auth token"` (for `gh` and `None`), `"no source"` (`none`).
  - `test_git_env_exact`: `git_env("abc", 2)` == `{"GIT_CONFIG_COUNT": "3", "GIT_CONFIG_KEY_2": "http.https://github.com/.extraheader", "GIT_CONFIG_VALUE_2": "Authorization: Basic " + b64("x-access-token:abc")}`; no key contains `followRedirects`; `git_env("abc", 0, "http://127.0.0.1:8080/")` scopes to that URL.
  - `test_seam_scope`: `None` without `AGENTFLOW_TESTING=1`; `"http://127.0.0.1:8080/"` with it and that exact value; `None` for `http://localhost:8080/`, `https://127.0.0.1:8080/`, `http://127.0.0.1:0/`, `http://127.0.0.1:65536/`, `http://127.0.0.1:8080/x/`, `http://127.0.0.1:8080`.
  - `test_token_env`: `env:MY_GH` with `MY_GH=SENTINEL` → `SENTINEL`; absent → `kind == "missing"`; `""` → `empty`.
  - `test_token_rejects_editor_artefacts` (Review Focus 2; env and file): `SENTINEL + "\r\n"`, `"﻿" + SENTINEL`, `SENTINEL + "\nsecond"`, `"a b"`, `"é"`, `"x" * 256`, `"a\x00b"` → `malformed`; not `leaky(str(err) + err.fix)`. `SENTINEL + "\n"` (one newline) is accepted.
  - `test_token_file`: written `0600` via `os.open(..., 0o600)` under `token_file()` → token; symlink, mode `0644`, size `FILE_MAX_BYTES + 1` → `refused_file`; missing → `missing`; identity swapped between `lstat`s (monkeypatch `os.lstat` to return a different `st_ino` on the second call) → `refused_file`; owner check via monkeypatched `os.getuid` returning another uid → `refused_file`.
  - `test_token_keychain`: monkeypatch `github_auth._platform` to `"darwin"` and put a fake `security` script on `PATH` that logs argv and prints `SENTINEL\n` → token; argv `[<abs security>, "find-generic-password", "-s", "agentflow-github", "-a", "github.com", "-w"]`; exit 44 → `missing`; exit 1 → `tool_failed`; no tool on `PATH` → `no_tool`; with `"linux"`, a fake `secret-tool` gets `["lookup", "service", "agentflow-github", "host", "github.com"]`, and its env holds only `PATH`, `HOME` and the bus names that are set.
  - `test_gh_call_shape`: monkeypatch `github_auth.subprocess.run` to a recorder returning `CompletedProcess(argv, 0, b"tok\n", b"")`; with `GH_TOKEN`, `GITHUB_TOKEN`, `GH_ENTERPRISE_TOKEN`, `GITHUB_ENTERPRISE_TOKEN`, `GH_HOST`, `GH_CONFIG_DIR` set in the parent: argv `== [shutil.which("gh"), "auth", "token", "--hostname", "github.com"]` (absolute), `set(env) <= set(GH_ENV_PASS)` and `GH_CONFIG_DIR` in it, `stdin is subprocess.DEVNULL`, `timeout == 5`.
  - `test_gh_unset_is_quiet` (with the fake `gh` from `conftest.GH_BIN` first on `PATH`): no `fake_token` → `token(None) is None`; `fake_token` = `"bad token"` → `None`; `fake_sleep` = `"2"` with `GH_TIMEOUT_S` monkeypatched to `0.5` → `None`; `PATH` with no `gh` → `None`.
  - `test_gh_explicit_is_loud`: the same four cases with `token("gh")` → `missing` (logged out), `malformed`, `tool_failed` (timeout), `no_gh`; each `str(err)` contains `"gh auth token"`.
  - `test_gh_reads_stdout_only` (Review Focus 3): recorder returns stdout `SENTINEL + "\n"`, stderr `b"warning: something"` → `SENTINEL`.
  - `test_gh_two_lines` (Review Focus 3): stdout `"a\nb\n"` → `token("gh")` `malformed`, `token(None)` `None`.
  - `test_cache_hit_is_reused`: `env:MY_GH`; second `token` call after `MY_GH` changes returns the first value (cached); `forget()` then returns the new one.
  - `test_cache_miss_is_not_kept`: `MY_GH` absent → `missing`; set it → token on the next call.
  - `test_cache_keyed_on_source_and_mtime`: a token cached for `env:A` is not returned for `env:B`; rewriting the user file with a new `mtime_ns` (`os.utime`) reads again.
  - `test_none_runs_nothing`: `token("none") is None` with `subprocess.run` patched to fail the test if called.
  - `test_writes_no_environ`: `os.environ` is equal before and after each source's lookup.
  - In `test_layers.py`: `test_user_file_may_hold_github_token` — a user file with `github: {token: gh}` loads; `load_user_settings().github["token"] == "gh"`.
  - In `test_host_seams.py`: update `test_allowed_modules_are_exactly_these` to the five names.

- [x] **Step 2: Run them to see them fail**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_github_auth.py agentflow/tests/test_layers.py agentflow/tests/test_host_seams.py --import-mode=prepend -q`
  Expected: FAIL (`ModuleNotFoundError: agentflow.github_auth`, `test_user_file_may_hold_github_token`, `test_allowed_modules_are_exactly_these`).

- [x] **Step 3: Implement**
  - `layers.USER_KEYS` += `"github.token"`.
  - `github_auth.py` per C1 and section 2. Copy `ado_auth._run`'s rules for the keychain tool (`_platform()`, `_tool_name()`, absolute-path `_find`, minimal env) and `_read_file`'s rules for the file; `token_file()` is `pack.user_state_root() / "secrets" / "github.token"`. `configured()` reads `layers.load_user_settings().github.get("token")`: `None` → `None`; a `str` that `SOURCE.fullmatch`es → it; anything else → `GitHubAuthError("malformed", ...)` whose message names `github.token` and lists the allowed forms (no value). `_checked(text)`: drop one trailing `"\n"`, `""` → `empty`, no `TOKEN.fullmatch` → `malformed`; decode bytes as ASCII (a decode error is `malformed`). The `gh` call: `shutil.which("gh")` absolute, else `no_gh`; env from `GH_ENV_PASS` names present in `os.environ`; `subprocess.run([...], capture_output=True, stdin=subprocess.DEVNULL, timeout=GH_TIMEOUT_S, env=env)`; non-zero exit → `missing`, empty stdout → `missing`, `SubprocessError`/`OSError` → `tool_failed`; for `source is None` every `GitHubAuthError` becomes `None`. Cache: `_CACHE: dict[tuple[str | None, int | None], str]` and `_LOCK = threading.Lock()`; key `(source, mtime_ns of load_user_settings().path or None)`; store only a found token; `forget()` clears under the lock. Reasons table mirrors `ado_auth._REASONS` (plus `no_gh: "gh is not on PATH"`); each `fix` names the source and, for `gh`/unset, `gh auth login`.
  - `tests/bin/gh`: P2. `conftest.py`: P3 (export `GH_BIN` if not already exported).
  - `test_host_seams.py`: `ALLOWED` and its docstring line gain `github_auth.py`.

- [x] **Step 4: Run them to see them pass**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_github_auth.py agentflow/tests/test_layers.py agentflow/tests/test_host_seams.py --import-mode=prepend -q`
  Expected: PASS. Then `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 5: Hand to the runner** (agents never commit): message "Add the GitHub token lookup for git over HTTPS".

**Depends on:** none

---

### Task 2: The user key — `validate`, protection, `run_env`, §14 (C3, C6)

Spec: sections 1 and 6, C3, C6, D3, D7.

**Files:**
- Modify: `agentflow/config.py` (`_Validator.integrations` at `:3965`; reuse `keychain_tool`'s platform rule at `:4185`)
- Modify: `agentflow/config_edit.py:72` (`_PROTECTED_KEYS` += `"github.token"`)
- Modify: `agentflow/run_env.py:64-86` (P6)
- Modify: `docs/agentflow-playbook.md` §14 (one `github.token` line: user-only; `keychain`, `file`, `gh`, `none`, `env:NAME`; unset tries `gh auth token` quietly; a pack may never set it)
- Test: `agentflow/tests/test_config.py`, `agentflow/tests/test_config_edit.py`, `agentflow/tests/test_run_env.py`

**Interfaces:**
- Consumes: `github_auth.SOURCE` (Task 1), `layers.origin_of`, `layers.load_user_settings`.
- Produces: `validate` errors at path `"github.token"`; `run_env.floor_names` drops the named variable.

- [x] **Step 1: Write the failing tests**
  - `test_config.py::test_github_token_in_pack_is_an_error`: a pack with `github: {token: "<SENTINEL>"}` → an **error** (not a warning) at `github.token` whose message contains `"is a personal setting a pack may never hold"`; no finding's text contains the sentinel. Same for a value from a starter if the fixture allows; at least the `project` origin.
  - `test_config.py::test_github_token_user_value_must_match` (parametrized `env:lower`, `token123`, `[]`): an error at `github.token` listing `keychain, file, gh, none, env:NAME`, without the value.
  - `test_config.py::test_github_token_keychain_needs_the_tool`: user `github.token: keychain`, `shutil.which` patched to `None` for the platform's tool → error at `github.token` naming the tool; with GitHub off (user `github.enabled: false`, Azure on so the pack stays valid) → no such error.
  - `test_config.py::test_github_token_valid_user_value_is_quiet`: `gh` and `env:MY_GH` → no finding at `github.token`.
  - `test_config_edit.py::test_github_token_is_protected`: `"github.token"` in `config_edit._PROTECTED_KEYS`; proposing a pack change to it is refused like another protected key; `save_user` with a user file holding a hand-written `github:\n  token: gh` keeps that line after saving another Your settings field.
  - `test_run_env.py::test_github_env_token_is_dropped`: user `github.token: env:MY_GH`; `run_env.base` (or `floor_names`) drops `MY_GH`; `GH_TOKEN` and `GITHUB_TOKEN` stay; `github.token: env:PATH` keeps `PATH`; the name is dropped with GitHub off too; a malformed Azure `connections` list does not stop `MY_GH` being dropped (P6).

- [x] **Step 2: Run to see them fail**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py agentflow/tests/test_config_edit.py agentflow/tests/test_run_env.py --import-mode=prepend -q`
  Expected: FAIL on the new tests.

- [x] **Step 3: Implement**
  - `config.py`: a `_Validator.github_token()` called from `integrations()`: (a) `layers.origin_of(self.cfg.layer_origins, "github.token")` is `"project"` or starts with `"starter"` → `self.error("github.token", "is a personal setting a pack may never hold; put it in Your settings (your user config)")`; (b) the user file's raw value (`layers.load_user_settings().github.get("token")`, `LayerError` → skip, it is reported elsewhere) that is not `None` and not a `str` matching `github_auth.SOURCE` → `self.error("github.token", "must be one of keychain, file, gh, none or env:NAME (NAME in [A-Z_][A-Z0-9_]{0,63})")`; (c) value `keychain`, `self.cfg.switches.github` on and the platform tool (`security` on darwin, else `secret-tool`, as `keychain_tool`) not on `PATH` → `self.error("github.token", f"github.token: keychain needs `{tool}` on PATH, and it is missing; use env:NAME, file or gh")`. Import `github_auth` inside the method.
  - `config_edit._PROTECTED_KEYS` += `"github.token"` (not `USER_FIELD_KEYS`).
  - `run_env`: `_load_connection_env_names` returns the Azure names (own `try`) united with `_github_env_name()` (own `try`; raw `github.token` that `re.fullmatch(r"env:[A-Z_][A-Z0-9_]{0,63}", value)` → `{value[4:]}`), whatever the switch; no `github_auth` import. `TOKEN_FLOOR` unchanged.
  - Playbook §14 line.

- [x] **Step 4: Run to see them pass**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py agentflow/tests/test_config_edit.py agentflow/tests/test_run_env.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
  Expected: PASS. `bin/agentflow validate` → `0 warnings`. `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 5: Hand to the runner**: "Refuse github.token in a pack and drop its env variable from runs".

**Depends on:** Task 1

---

### Task 3: `git_auth.env_for`'s GitHub branch, `redact`, `github_source` (C2)

Spec: sections 3, 5, 6, C2, D9, D14, D15.

**Files:**
- Modify: `agentflow/git_auth.py` (P1 restructure, GitHub branch, `redact`, `github_source`, `SOURCE_UNKNOWN`)
- Test: `agentflow/tests/test_git_auth.py`, `agentflow/tests/test_run_env.py`

**Interfaces:**
- Consumes: Task 1's `github_auth.configured`, `token`, `git_env`, `seam_scope`, `DEFAULT_SCOPE`, `source_name`, `GitHubAuthError`.
- Produces: `env_for(repo: Path) -> dict[str, str]` (now also GitHub), `redact(text: str, env: Mapping[str, str]) -> str` (GitHub entries), `github_source(repo: Path) -> str | None`, `SOURCE_UNKNOWN = "unknown"`.

- [x] **Step 1: Write the failing tests** in `test_git_auth.py` (new section "GitHub"; constants `GH_ORIGIN = "https://github.com/acme/private.git"`, `GH_SENTINEL = "ghp_SENTINELsentinel0123456789"`, `GH_B64 = b64("x-access-token:" + GH_SENTINEL)`; a `write_gh_user(token=..., github=True, azure=False)` helper; extend `_clean_env` with `AGENTFLOW_GITHUB_GIT_BASE`):
  - `test_env_for_github_gives_the_three_variables`: `env:MY_GH` → exactly `github_auth.git_env(GH_SENTINEL, 0)`; no `followRedirects` anywhere (D14).
  - `test_env_for_github_host_is_exact` (Review Focus 1): `https://GitHub.COM/acme/repo` → three variables; `https://github.com.evil.example/a/b`, `https://evil.example/github.com/a/b`, `http://github.com/a/b`, `git@github.com:a/b.git`, `ssh://git@github.com/a/b.git`, `https://ghe.example.com/a/b`, the Azure HTTPS origin with Azure off, `None` → `{}`, and `github_auth.token` (patched recorder) was never called.
  - `test_env_for_github_off_loads_nothing`: subprocess like `test_env_for_is_empty_when_azure_is_off` with `github: {enabled: false}`, Azure on, origin forced to `GH_ORIGIN` via a tiny wrapper → `[{}, False]` for `'agentflow.github_auth' in sys.modules`.
  - `test_env_for_github_none_reads_nothing`: `github.token: none` → `{}`, recorder not called.
  - `test_env_for_github_appends_after_existing_git_config`: `GIT_CONFIG_COUNT=2` → keys `_2`, count `"3"`; a bad count (`"x"`, `"1000"`) → `GitError(GIT_CONFIG_COUNT_LINE)`.
  - `test_env_for_github_source_failure_is_loud`: `github.token: env:MY_GH` unset → `GitError` whose text is `f"{err} {err.fix}"` and whose `__cause__` is a `GitHubAuthError`; malformed `github.token` → `GitError` naming `github.token`, cause `GitHubAuthError`; unreadable user file → `GitError` from `LayerError`.
  - `test_env_for_github_unset_and_no_gh_is_empty`: unset key, fake `gh` with no `fake_token` → `{}`.
  - `test_env_for_github_seam`: `AGENTFLOW_TESTING=1`, `AGENTFLOW_GITHUB_GIT_BASE=http://127.0.0.1:8080/` → key `http.http://127.0.0.1:8080/.extraheader`; without `AGENTFLOW_TESTING` → `https://github.com/`.
  - `test_env_for_azure_unchanged_with_github_on`: the existing Azure tests keep passing; add one asserting the Azure PAT path with GitHub on still gives Azure's variables and never calls `github_auth.token`.
  - `test_redact_scrubs_github_header`: env `git_env(GH_SENTINEL)`; text containing `GH_SENTINEL`, `x-access-token:GH_SENTINEL` and `GH_B64` → none survive; `ado_http` not in `sys.modules` after (run in a subprocess, as the Azure-off test does).
  - `test_git_auth_imports_azure_only_inside_env_for`: extend to also forbid a module-level `github_auth` import.
  - `test_github_source`: `None` for SSH, Azure, GitHub off, and `integrations_run.switches` raising `LayerError` (C2); `"gh"` unset, `"env"` for `env:MY_GH`, `"none"`; `"unknown"` for a malformed value and for `github_auth.configured` raising `LayerError` (monkeypatched, P7); `github_auth.token` and `subprocess.run` never called.
  - **Real git (success)**: a `gh_served` fixture modelled on `served` (`:261`): `FakeAdo().serve_git(bare, auth="Basic " + GH_B64)` as the real `origin`, `integrations_run._origin_url` patched to `GH_ORIGIN`, `AGENTFLOW_TESTING=1`, `AGENTFLOW_GITHUB_GIT_BASE=fake.url`, Azure off, no `GIT_ASKPASS`. Parametrize the source (`gh` via `$GH_CONFIG_DIR/fake_token`, `keychain` via a fake `security`/`secret-tool` on `PATH`, `file`, `env:MY_GH`): `test_github_sources_reach_a_remote_that_requires_the_header` runs `git ls-remote` with `env_for`'s env, `gitops.sync_branch(work, "main")` == `""`, `gitops.push(work, "main")` lands the sha, and `claims.read`'s underlying `_ls_remote` succeeds; then `_leaks_nowhere`-style checks with a GitHub `leaks` (sentinel raw, `x-access-token:` form, base64) over recorded argvs, both `.git/config` files and `os.environ`.
  - `test_every_origin_call_takes_github_env_for`: as `test_every_origin_call_takes_env_for`, with `Spy(monkeypatch, github_auth.git_env(GH_SENTINEL))`; each network call's env carries the three GitHub variables and the `NETWORK` flags.
  - `test_run_env.py::test_base_never_carries_git_config`: after `git_auth.env_for` runs for `GH_ORIGIN` with `env:MY_GH` set, `os.environ` and `run_env.base(...)`'s result hold no `GIT_CONFIG_*` name.

- [x] **Step 2: Run to see them fail**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_git_auth.py agentflow/tests/test_run_env.py --import-mode=prepend -q`
  Expected: FAIL on the new tests; the existing Azure tests pass.

- [x] **Step 3: Implement** in `git_auth.py`:
  - P1 restructure; Azure checks and behaviour byte-for-byte the same once the host is Azure.
  - GitHub branch, after `switches.github`: `urlsplit(url)`: scheme `https` and `hostname` (lowercased) exactly `github.com`, else `{}`; `github_auth.configured()` (`LayerError` → `GitError(str(exc))`, `GitHubAuthError` → `GitError(f"{exc} {exc.fix}")`, both `from exc`); `"none"` → `{}`; the `GIT_CONFIG_COUNT` check as for Azure; `github_auth.token(source)` (`None` → `{}`, `GitHubAuthError` → `GitError(f"{exc} {exc.fix}") from exc`); return `github_auth.git_env(token, index, github_auth.seam_scope() or github_auth.DEFAULT_SCOPE)`.
  - `redact`: for each `Authorization: Basic ` value, decode; when it decodes to `x-access-token:<secret>`, replace the base64, the decoded form and `<secret>` with `[redacted]` by plain `str.replace` and import nothing; otherwise the existing Azure path (`ado_http` imported only then).
  - `github_source(repo)`: never raises; `switches()` failure or GitHub off → `None`; origin not `github.com` HTTPS → `None`; `configured()` raising `LayerError`/`GitHubAuthError` → `SOURCE_UNKNOWN`; else `github_auth.source_name(source)`.

- [x] **Step 4: Run to see them pass**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_git_auth.py agentflow/tests/test_run_env.py agentflow/tests/test_github_auth.py agentflow/tests/test_claims.py agentflow/tests/test_gitops.py --import-mode=prepend -q`
  Expected: PASS. `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 5: Hand to the runner**: "Give git calls to a github.com HTTPS origin the token header".

**Depends on:** Task 1

---

### Task 4: `git_auth.explain` and its call sites

Spec: section 4, C2 (`explain`, the two lines, callers), D2, D10, D12, Assumption 6; P4, P5.

**Files:**
- Modify: `agentflow/git_auth.py` (`explain`, `GITHUB_REJECTED_LINE`, `GITHUB_NO_TOKEN_LINE`)
- Modify: `agentflow/gitops.py:89-95` (`_scrubbed`)
- Modify: `agentflow/claims.py:119-145` (`_run`, `_detail`)
- Test: `agentflow/tests/test_git_auth.py`

**Interfaces:**
- Consumes: Task 1 (`configured`, `source_label`, `source_name`, `forget`, `seam_scope`, `DEFAULT_SCOPE`), Task 3 (`env_for`, `redact`).
- Produces: `explain(text: str, env: Mapping[str, str]) -> str`; `gitops._scrubbed(text, env) == git_auth.explain(git_auth.redact(text, env or {}), env or {})`, with `explain` running even when `env` is empty or `None`.

- [x] **Step 1: Write the failing tests** in `test_git_auth.py`:
  - `test_lines_are_the_spec_texts`: extend with `GITHUB_REJECTED_LINE` and `GITHUB_NO_TOKEN_LINE` equal to C2's strings.
  - `test_explain_rejected`: env `git_env(GH_SENTINEL)`, user `env:MY_GH`, text `"fatal: Authentication failed for 'https://github.com/acme/private.git/'"` → result's first line `GITHUB_REJECTED_LINE.format(label="the environment variable MY_GH", source="env")`, then the text; `github_auth.forget` (recorder) called once.
  - `test_explain_no_token`: env `{}`, unset key, text `"fatal: could not read Username for 'https://github.com': terminal prompts disabled"` → first line `GITHUB_NO_TOKEN_LINE.format(source="unset")`; with `github.token: gh` → `source="gh"`; same for an `Authentication failed for 'https://github.com/...` text with no key; `forget` not called.
  - `test_explain_leaves_other_failures` (Review Focus 4): an Azure text (`could not read Username for 'https://dev.azure.com'`), `remote: Repository not found.` with the GitHub key present, and any text with GitHub off → unchanged and `github_auth` not imported (GitHub off, in a subprocess).
  - `test_explain_never_raises` (Review Focus 4): a malformed value → the no-token line with `source="unknown"`; `github_auth.configured` raising `LayerError` (monkeypatched) → `unknown`; an unreadable user file (so `switches()` raises) → text unchanged (C2, P7).
  - `test_explain_seam`: with the seam set, `could not read Username for 'http://127.0.0.1:8080'` and `Authentication failed for 'http://127.0.0.1:8080/x'` match (P4); without the seam they do not.
  - `test_scrubbed_explains_with_empty_env`: `gitops._scrubbed(text, None)` and `(text, {})` add the no-token line for the `github.com` text.
  - `test_claims_detail_keeps_the_line` (P5): a `CompletedProcess` whose stderr is `explain`'s output → `claims._detail` holds the GitHub line and git's last line, ≤ `_DETAIL_MAX`.
  - **Real git (failure)** with Task 3's `gh_served` fixture:
    - `test_real_git_pins_the_two_messages` (Assumption 6): `ls-remote` with no header → stderr's last line matches `could not read Username for 'http://127.0.0.1:<port>': terminal prompts disabled`; with a wrong token's header → `Authentication failed for 'http://127.0.0.1:<port>/`.
    - `test_unset_and_no_gh_names_the_fix`: no `fake_token`, key unset → `gitops.sync_branch(work, "main")` is non-empty, contains `` `github.token` `` and `` `gh auth login` `` and git's text; `claims._ls_remote` raises `Unreachable` whose text contains `github.token`.
    - `test_wrong_token_forgets_and_tries_nothing_else` (Review Focus 5): `env:MY_GH` = a wrong token, a `fake_token` present for `gh` → `sync_branch`'s line contains `"GitHub refused the token from the environment variable MY_GH (github.token: env)"`; `$GH_CONFIG_DIR/auth.log` is absent (gh never run); `MY_GH` fixed → the next `sync_branch` succeeds without `forget()` being called by the test (the 401 dropped the cache).
    - `test_explicit_gh_without_gh_names_the_source`: `github.token: gh`, `PATH` without `gh` → `sync_branch`'s line contains `"gh auth token"` and the `no_gh` fix; no token leaks anywhere (`leaks` over the returned text).

- [x] **Step 2: Run to see them fail**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_git_auth.py --import-mode=prepend -q`
  Expected: FAIL on the new tests.

- [x] **Step 3: Implement**
  - `git_auth.explain`: wrap everything in `try/except Exception` → return `text` (never raises). `switches().github` false → `text` (no `github_auth` import). Scopes = `DEFAULT_SCOPE` plus `seam_scope()` when set; "carries the key" = any `GIT_CONFIG_KEY_<n>` value equal to `f"http.{scope}.extraheader"`. Read `configured()` (`LayerError`/`GitHubAuthError` → source `"unknown"`, label `"an unreadable source"`). Rejected: key present and `f"Authentication failed for '{scope}"` in text → `forget()`, line = `GITHUB_REJECTED_LINE.format(label=source_label(src), source=source_name(src))`. No token: key absent and (`f"could not read Username for '{scope.rstrip('/')}'"` or `f"Authentication failed for '{scope}"`) in text → line = `GITHUB_NO_TOKEN_LINE.format(source="unset" if src is None else source_name(src))` (or `"unknown"`). Return `f"{line}\n{text}"`.
  - `gitops._scrubbed`: `explain(redact(text, env or {}), env or {})`.
  - `claims._run`: keep the redact rule; then apply `git_auth.explain(text, env or {})` to `proc.stderr` on every call whose `env` came from `claims._origin_env` (i.e. `env is not None`). `_detail`: P5.

- [x] **Step 4: Run to see them pass**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_git_auth.py agentflow/tests/test_claims.py agentflow/tests/test_gitops.py agentflow/tests/test_claim_runs.py --import-mode=prepend -q`
  Expected: PASS. `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 5: Hand to the runner**: "Explain GitHub's authentication failures on origin calls".

**Depends on:** Task 3

---

### Task 5: `run_started.github_git_auth` and the whole-run leak test (C4)

Spec: section 7, C4, D11, D15; Testing strategy "Leaks" and "`run_started`".

**Files:**
- Modify: `agentflow/state.py:1360-1391` (`Run.create` keyword)
- Modify: `agentflow/pipeline.py:248` (pass `git_auth.github_source(repo)`)
- Create: `agentflow/tests/test_github_https_run.py`
- Test: `agentflow/tests/test_state.py`

**Interfaces:**
- Consumes: Task 3's `git_auth.github_source(repo) -> str | None`, `SOURCE_UNKNOWN`.
- Produces: `Run.create(cls, cfg, repo, pipeline, params, *, engine_pipeline: bool = False, run_id: str | None = None, github_git_auth: str | None = None)`; `run_started` carries `github_git_auth` only when not `None`.

- [x] **Step 1: Write the failing tests**
  - `test_state.py::test_run_started_github_git_auth_is_optional`: `Run.create(..., github_git_auth="gh")` → event holds `"github_git_auth": "gh"`; without it → key absent; the reduced state is identical either way apart from nothing (the reducer ignores it); `state.py`'s source has no `git_auth` import (AST check).
  - `test_github_https_run.py` (model: `test_azure_repos_run.py::test_git_auth_pat_run` at `:197` and its `assert_no_leaks`):
    - `test_run_started_records_the_source` (parametrized `gh`→`gh`, unset→`gh`, `keychain`, `file`, `env:MY_GH`→`env`, `none`): `flow_repo`, `integrations_run._origin_url` patched to `GH_ORIGIN`, `pipeline.start` → `run_started.github_git_auth` equals the name; `github_auth.token` and `subprocess.run` for `gh` never called by `start` (patch `github_auth.token` with a recorder).
    - `test_run_started_unknown_still_starts`: malformed `github.token` → the run starts, `github_git_auth == "unknown"`, and the run's first origin call (`gitops.push` in the worktree) raises `GitError` naming `github.token`.
    - `test_run_started_absent_off_github`: SSH origin, Azure origin (Azure on), GitHub off → no `github_git_auth` key.
    - `test_feature_run_leaks_no_github_token`: `github.token: env:MY_GH` with `MY_GH=GH_SENTINEL`, origin patched to `GH_ORIGIN` while the real origin stays the local bare repo (the header is scoped to `https://github.com/`, so git never sends it there), the fake agent driven through to `finish` with the existing helpers; then the sentinel (raw, `x-access-token:` form, base64) is in no file under the state dir (events, logs, gate logs), no recorded subprocess argv, no fake-agent argv or env (`flow_repo.calls()`), no `.git/config`, and `os.environ` holds no `GIT_CONFIG_*` and the agent env holds no `MY_GH`.

- [x] **Step 2: Run to see them fail**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_state.py agentflow/tests/test_github_https_run.py --import-mode=prepend -q`
  Expected: FAIL on the new tests.

- [x] **Step 3: Implement**: the keyword on `Run.create`, emitted into `run_started` only when not `None`; `pipeline.start` passes `github_git_auth=git_auth.github_source(repo)` (import `git_auth` in `pipeline.py`). The retro, ask and `pr_sync` records pass nothing.

- [x] **Step 4: Run to see them pass**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_state.py agentflow/tests/test_github_https_run.py agentflow/tests/test_pipeline.py --import-mode=prepend -q`
  Expected: PASS. `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 5: Hand to the runner**: "Record the GitHub git token source on run_started".

**Depends on:** Task 3

---

### Task 6: `doctor`'s `github git auth` row (C5)

Spec: section 8, C5. Model: `doctor._git_auth_row` at `agentflow/doctor.py:378`.

**Files:**
- Modify: `agentflow/doctor.py` (`_github_git_auth_row`, and `run_checks` at `:1040` appends it right after `_remote_check(repo)` when not `None`)
- Test: `agentflow/tests/test_doctor.py`

**Interfaces:**
- Consumes: `gitops._origin_env`, `gitops.NETWORK`, `git_auth.redact`, `git_auth.explain`, `github_auth.configured`/`source_name`/`GitHubAuthError`, `doctor.run_bounded(argv, cwd, env) -> tuple[int | None, str]`, `doctor._last_line`, `integrations_run.switches`, `integrations_run._origin_url`.
- Produces: `_github_git_auth_row(repo: Path) -> Check | None`.

- [x] **Step 1: Write the failing tests** in `test_doctor.py` (patch `doctor.run_bounded` with a recorder unless noted):
  - `test_github_git_auth_row_ok_with_token`: `env:MY_GH` set, origin `GH_ORIGIN`, `run_bounded` → `(0, "")` → `Check("github git auth", "ok", "git reads origin (token from env)")`; the recorded argv is `["git", *gitops.NETWORK, "ls-remote", "origin", "HEAD"]` and holds no sentinel; the env carries `GIT_TERMINAL_PROMPT=0` and the GitHub variables.
  - `test_github_git_auth_row_ok_without_token`: unset, no `gh` login → `"git reads origin (no token)"`.
  - `test_github_git_auth_row_source_error`: `github.token: gh`, no `gh` on `PATH` → fail, detail `str(GitHubAuthError)`, `fix == err.fix`; `run_bounded` never called.
  - `test_github_git_auth_row_explained`: `run_bounded` → `(128, "fatal: could not read Username for 'https://github.com': terminal prompts disabled")` with no token → `"git could not read origin: " + GITHUB_NO_TOKEN_LINE.format(source="unset")`, and the fix names `github.token` and `gh auth login`; an output with the sentinel and no matching case → detail is `_last_line` of the redacted text (no sentinel).
  - `test_github_git_auth_row_timeout`: `(None, "timed out")` → `"git could not read origin: timed out"`.
  - `test_github_git_auth_row_absent`: SSH, Azure origin, `https://ghe.example.com/a/b`, GitHub off → `None`; `run_checks` has no `github git auth` row then, and has it right after `remote` for `GH_ORIGIN`.

- [x] **Step 2: Run to see them fail**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor.py --import-mode=prepend -q`
  Expected: FAIL on the new tests.

- [x] **Step 3: Implement**: `None` unless `integrations_run.switches().github` (any `LayerError` → `None`) and the origin is `github.com` over HTTPS (reuse `git_auth.github_source(repo) is not None` for the test). `env = gitops._origin_env(repo, {**os.environ, "GIT_TERMINAL_PROMPT": "0"})`; a `GitError` → fail with `str(cause)`/`cause.fix` when `__cause__` is a `GitHubAuthError`, else `str(exc)` and the generic fix. `run_bounded(["git", *gitops.NETWORK, "ls-remote", "origin", "HEAD"], repo, env)`. ok text names `source_name(configured())` when `env` carries the GitHub key, else `(no token)`. Fail detail: `redacted = git_auth.redact(output, env)`, `explained = git_auth.explain(redacted, env)`; detail = the first line of `explained` when `explained != redacted`, else `_last_line(redacted)` or `f"exit {code}"`. Fix: ``"set `github.token` in your user config to a token that may read this repository, or run `gh auth login`"``.

- [x] **Step 4: Run to see them pass**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor.py agentflow/tests/test_host_seams.py --import-mode=prepend -q`
  Expected: PASS. `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 5: Hand to the runner**: "Add doctor's github git auth row".

**Depends on:** Task 4

---

### Task 7: Docs, feature map, changelog and version

Spec: section 9, D4, D13, D14; CLAUDE.md "Changelog" and "Invariants".

**Files:**
- Modify: `docs/agentflow-playbook.md` §12 (new entry "Could not read Username for 'https://github.com'": cause, each source with an example user-file line, `gh auth login` with the key unset, the SSH workaround `git remote set-url origin git@github.com:OWNER/REPO.git`, the `url.<https>.insteadOf git@github.com:` rewrite, update `origin` after a rename (D14), storing a token by hand: `security add-generic-password -U -s agentflow-github -a github.com -w`, `secret-tool store --label "agentflow GitHub token" service agentflow-github host github.com`, the `0600` file `<user state root>/secrets/github.token` created under `umask 077`; no command puts the token in argv)
- Modify: `docs/feature-map.md` (`github-https` entry "Reach a private GitHub repository over HTTPS" under "Hosts and lanes", beside `azure-repos`: user key `github.token`, the `github git auth` doctor row, code `agentflow/github_auth.py`, `agentflow/git_auth.py`, and how to see it work)
- Modify: `CLAUDE.md` and `ARCHITECTURES.md` (`git_auth.py`'s GitHub branch and `explain`; `github_auth.py`; `github_auth.py` added to the modules allowed to run `gh`, beside `forge_github.py`, `tracker_github.py`, `vuln.py`, `doctor.py`)
- Modify: `CHANGELOG.md` (`Added`: GitHub HTTPS token for the runner's git calls from `github.token`, and the `doctor` row; `Fixed`: "could not read Username" on private GitHub HTTPS remotes), then rename `[Unreleased]` to `## [3.71] - <today>` and add a fresh `## [Unreleased]`
- Modify: `pyproject.toml` (`version = "3.71"`), `agentflow/pack.py` (`ENGINE_VERSION = "3.71"`) — past `main`'s version if it moved

**Interfaces:** none.

- [ ] **Step 1: Write the docs and the feature-map entry**, then bump the version and the changelog.
- [ ] **Step 2: Run the doc and packaging checks**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_invariants.py agentflow/tests/test_portability.py agentflow/tests/test_feature_map.py --import-mode=prepend -q`
  Expected: PASS. `bin/agentflow validate` → `0 warnings`. `uvx ruff@0.17.4 check .` → `All checks passed!`

- [ ] **Step 3: Hand to the runner**: "Document the GitHub HTTPS token and release 3.71".

**Depends on:** Task 2, Task 5, Task 6

---

## Spec coverage

| Spec | Task |
|---|---|
| §1 user key, validate, protection | 1 (`USER_KEYS`), 2 |
| §2 `github_auth.py`, cache, `gh` env | 1 |
| §3 header, order of checks, seam, redirects | 3 |
| §4 `redact`, `explain` | 3 (`redact`), 4 (`explain`) |
| §5 every origin call | 3 (GitHub variant), 4 (`_scrubbed`, `claims`) |
| §6 `run_env` | 2, 3 (`GIT_CONFIG_*` test) |
| §7 `run_started` | 3 (`github_source`), 5 |
| §8 doctor row | 6 |
| §9 docs, changelog, version, feature map | 2 (§14), 7 |
| Testing "Leaks" | 3, 5 |
