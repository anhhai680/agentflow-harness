# Platform support W2: a native Windows backend (issue-237) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On native Windows, `platform_compat` re-exports a real stdlib-only backend (`agentflow/platform_windows*.py`) instead of W1's stub, so `init`, `validate`, `explain`, `run` and `cancel` work without WSL, and every Windows run says which guarantees are degraded.

**Architecture:** The facade's `win32` branch imports `platform_windows`, which re-exports four family modules (files, jobs, processes, ACLs), built on a `ctypes` plumbing module and a pure rules module. Every module imports on every platform (`msvcrt` and `ctypes.WinDLL` are resolved only inside functions), so the export check, rule 5 and the pure rules run on `ubuntu-latest`. The only real proof of the `ctypes` code is a new `windows-latest` CI job. One new engine module, `platform_run.py`, adds the `platform_degraded` event (from `Run.create`) and the missing-`sh` start refusal (from `pipeline.start_refusal`). Both hooks are one-line, net-zero edits in files already over 1,000 lines.

**Tech Stack:** Python 3.12 stdlib (`msvcrt`, `ctypes`, `ctypes.wintypes`, `subprocess`, `os`, `signal`, `errno`, `shutil`, `stat`, `ntpath`), pytest, GitHub Actions.

**Spec:** `docs/specs/agentflow-issue-237.md` (W2). It cites `docs/specs/agentflow-issue-208.md` §5, §6, C1 and D1–D17 as settled. Section numbers below (§3 and so on) are the 237 spec's unless they say 208.

## Global Constraints

- Stdlib + `pyyaml>=6` only. Never `pywin32`, `portalocker` or `psutil` (Boundaries: Never).
- `platform_windows.__all__ == platform_compat.__all__ == platform_posix.__all__`: the same 26 names in the same order. Add no name (C1).
- C1 signatures, defaults and keyword-only markers stay character for character as in `agentflow/platform_posix.py`. The only change is `process_info(pid: int) -> tuple[float, str | None] | None` (D24).
- `msvcrt`, `ctypes.windll` and `ctypes.WinDLL` are never resolved at import (D20). Defining `ctypes.Structure` classes and integer constants at import is allowed.
- Each `platform_windows*.py` file stays under 500 lines (§1). Every source file stays under 1,000 lines. `pipeline.py` (1347), `state.py` (1571), `agents.py`, `gates.py`, `flow.py`, `module_queue.py`, `dashboard.py` and `test_state.py` (1515) must not grow: their `wc -l` after the change is at most their count before.
- `platform_posix.py` and `agentflow/tests/fixtures/explain/*.txt` stay byte-identical.
- Once Task 5 lands, `PlatformUnsupported` is raised on Windows only by `shell_command`, with the text `no sh.exe found next to git; install Git for Windows`. It stays `class PlatformUnsupported(Exception)` with no `errno` (D13). (Build order explains the stub that exists until then.)
- Never `os.kill(pid, 0)` on Windows. Never read a process's command line (no WMI/CIM, no PEB; D16).
- No new `# noqa`, `# type: ignore` or `# pragma: no cover` (baseline in `test_invariants.py`).
- No config key (D3), no new C1 name, and no POSIX behaviour change (Boundaries: Ask first).
- `uvx ruff@0.17.4 check .` prints `All checks passed!` after every task.
- Version bump: `3.89` → `3.90` in `pyproject.toml` and `agentflow/pack.py` `ENGINE_VERSION`, or the next minor past `main`'s if `main` has moved.
- Security overlay: Tasks 3, 4, 5 and 7 change behaviour that `safeio.py`, `agents.py`, `guards.py` and run start rely on. Plan and review them with `security-and-hardening` and the `security-auditor` agent.

## Review Focus

1. **A lock taken through a file object opened in `"a"` mode** (7 sites: `ask_run`, `integrations_run`, `module_queue`, `pr_sync_run`, `retro`, `worktree_cleanup_run`, `governor`). `lock` must seek to byte 0 on that handle, and a second process must be excluded. Pinned by Task 3's `test_lock_works_on_an_append_mode_file_object`.
2. **A tracked child that exits normally** (every gate and agent that ends on its own, without `kill_tree`). Its job handle must be released and must not leak across hundreds of gates. Because of `KILL_ON_JOB_CLOSE`, closing the handle also ends any grandchild it left behind. Pinned by Task 4's `test_finished_children_release_their_job_handles`.
3. **Device and path spellings a user can type**: forward slashes, mixed case, a trailing dot or space (`C:/x/Nul`, `aux .md`), `\\?\C:\…` (accepted) versus `\\?\GLOBALROOT\…` (refused), and an ordinary UNC share (`\\srv\share\x`, accepted). Pinned by Task 2's parametrized `refused_device` cases.
4. **A repository or state folder that sits under a junction** (redirected profiles, OneDrive). Every open there is refused by design (§3). The refusal must name the component it refused, so the user can tell why. Pinned by Task 3's `test_a_junction_in_a_parent_is_refused_and_named`, which asserts `exc.filename` is the junction's path.
5. **`cancel` against a reused PID on Windows**, where there is no command line to match (D24). Identity rests on job membership and the start time, so a process that started after the recorded time is still refused. Pinned by Task 6's `test_why_not_still_refuses_a_reused_pid_without_a_command_line` and Task 4's `test_tree_check_reasons`.

---

## File Structure

### The backend (new, built on §1; `codebase-design`: one deep module per family behind the C1 facade)

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/platform_windows_rules.py` | Pure rules (C5, D21). Reads no file, clock, environment or process, and makes no `ctypes` call. Paths go through `ntpath` | `DEGRADED`, `refused_device`, `owner_only_aces`, `READ_WRITE_BITS`, `sh_candidates`, `open_disposition` and the access/disposition constants (Task 2) | `platform_windows`, `_api`, `_files`, `_acl`, `platform_run` |
| `agentflow/platform_windows_api.py` | `ctypes` plumbing: lazy DLL loaders with argtypes, Win32 constants, structures, the Windows-error→`OSError` mapping and `FILETIME` conversion | Task 3's Interfaces | `_files`, `_jobs`, `_procs`, `_acl` |
| `agentflow/platform_windows_files.py` | `lock`, `unlock`, the safe opens, the folder-relative names, `fsync_dir` (§3) | C1 names only | `platform_windows` |
| `agentflow/platform_windows_jobs.py` | The Job Object registry: `track`, `terminate_tree`, `kill_tree`, `tree_check`, plus job-membership helpers (§3, D14 as amended by D26, D22, D23) | C1 names, plus `job_name`, `in_tree` and `held_pids` (Task 4) | `platform_windows`, `_procs` |
| `agentflow/platform_windows_procs.py` | `spawn_options`, `detach_options`, `pid_alive`, `process_info`, `rss_mb` (§3) | C1 names only | `platform_windows` |
| `agentflow/platform_windows_acl.py` | `owner_only`, `make_owner_only` (§3) | C1 names only | `platform_windows` |
| `agentflow/platform_windows.py` | Entry point: `__all__`, defines `PlatformUnsupported`, `hangup_signals` and `shell_command` (with the cached `sh` lookup), and re-exports the families | `__all__` == the facade's | `platform_compat` (`win32` branch) |

This follows the spec's allowance in §1 ("the plan may merge or split these further"). `platform_windows_api.py` is the `ctypes` file §1 suggests. The jobs split out of `_procs` keeps each file under 500 lines. `shell_command` lives in the entry file because `PlatformUnsupported` must be defined there (§2) and a family module importing the entry module would be an import cycle.

### Build order (why the stub moves before it goes)

`test_invariants.py` rule 2 fails any engine module that `flow.py` doesn't reach, and it has no exemption. A backend module is reached only through `platform_compat` → `platform_windows` → the family. So Task 2 creates the entry module and switches the facade first. In the entry module, every C1 name whose family isn't built yet is bound to W1's stub, moved out of the facade: it raises `PlatformUnsupported("native Windows is not supported yet (issue #208); run agentflow under WSL")`, the facade's current text. Tasks 3, 4 and 5 each replace their family's names with real imports. Task 5 deletes the stub. Between tasks, Windows behaves as W1 for the names not yet built, and POSIX never executes the branch.

### Engine changes

| File | Change |
|---|---|
| `agentflow/platform_compat.py` | The `win32` branch imports the 26 names from `agentflow.platform_windows`. `UNSUPPORTED`, `_unsupported` and the `NoReturn` import leave the facade. The docstring names the Windows backend |
| `agentflow/platform_run.py` (new) | The run-start module §5 leaves to the plan: `ON_WINDOWS`, `guarantees()`, `note_degraded(run)`, `sh_refusal()` (Task 7). Imports `platform_compat` and `platform_windows_rules`, never `state` |
| `agentflow/state.py` | `from . import pack` → `from . import pack, platform_run`. `Run.create`'s `return run` (`:1403`) → `return platform_run.note_degraded(run)`. Net zero lines |
| `agentflow/pipeline.py` | Add `platform_run` to the `from agentflow import (...)` line `:66`. `start_refusal`'s last line `:185` → `return found.line if found is not None else platform_run.sh_refusal()`. Net zero lines |
| `agentflow/run_control.py` | `_ps` is annotated `tuple[float, str \| None] \| None`. The marker test at `:232-234` runs only when `info[1] is not None` (D24) |
| `agentflow/keepawake.py` | `holding(platform: str \| None = None)`, the `win32` branch and `_execution_state(flags) -> bool`. `describe("win32") == "SetThreadExecutionState"` (§4) |

Placing `note_degraded` in `Run.create` covers every creator of a run (`pipeline.start`, `retro`, `ask_run`, `pr_sync_run`) exactly once. `resume`, `retry` and a detached runner never call `Run.create`, so they never append it again (C4).

### Tests and CI

| File | Change |
|---|---|
| `agentflow/tests/test_invariants.py` | `PLATFORM_BACKENDS` lists every backend file. Adds the spawn→`track` rule (Task 1) |
| `agentflow/tests/test_platform_windows_rules.py` (new) | C5, on every platform |
| `agentflow/tests/test_platform_windows_api.py` (new) | The pure parts of `_api`, on every platform |
| `agentflow/tests/test_platform_windows_files.py`, `_procs.py`, `_acl.py` (new) | Real Windows calls (`win32`-only). The two option-dict tests in `_procs.py` run on every platform |
| `agentflow/tests/test_platform_compat.py` | Per-test POSIX marks replace the module skip. The export check covers all three lists. `test_win32_stub` is replaced by `test_win32_facade_picks_the_windows_backend` |
| `agentflow/tests/test_user_seed_commands.py` | The two W1-stub tests and their child (`:205-245`) go (see Spec notes) |
| `agentflow/tests/test_platform_run.py` (new) | `platform_degraded` and the `sh` refusal, on POSIX with `ON_WINDOWS` patched |
| `agentflow/tests/test_control_cmds.py`, `test_keepawake.py` | D24 and §4 cases |
| `agentflow/tests/test_events.py` (new) | Two processes append to one log (both platforms). This is the file 208 §6 names |
| `agentflow/tests/test_windows_e2e.py` (new) | `win32`-only end-to-end (§7) |
| `agentflow/tests/test_hardening.py` | Imports `fcntl`, `pty` and `termios` inside the tests that use them, so the file imports on Windows. Those tests get a POSIX mark |
| `.github/workflows/ci.yml` | The `windows` job |

### Spec notes (no contract changes)

- **Lock sites (handoff risk, Assumption 3).** All 19 `platform_compat.lock(` sites were checked at `1dc9fb8e`. Each locks a dedicated lock file that no code writes to or reads from while it is held: `events.jsonl.lock`, `runner.lock.reclaim`, `slots`, `queue.lock`, `init.lock`, the gate resource locks, the `governor`/`run_cap` locks and the rest. `runner.lock` itself is never byte-locked. So `msvcrt.locking`'s mandatory lock blocks no reader. No site changes.
- **`test_user_seed_commands.py`'s W1-stub tests** fake `win32` on POSIX and depend on every seam call raising the stub's `PlatformUnsupported`. Once the facade imports `platform_windows`, they test a moving stub and, after Task 3, real `ctypes` calls. They go with the facade's stub in Task 2: §2 and §6 remove the stub, and §6's `test_win32_stub` is their sibling. Real `user_seed` behaviour on Windows is covered by the end-to-end `init` test.
- **The `mode` argument of the safe opens on Windows** has the effect `os.open` gives it there: when the owner-write bit (`0o200`) is clear, the file is created read-only. Otherwise the file takes its folder's inherited ACL. Owner-only files come from `make_owner_only`, which C1's callers already call where it matters (`user_seed`).

---

### Task 1: Rule 5's backend list and the spawn→`track` invariant

**Depends on:** none
**Parallel group:** A

**Files:**
- Modify: `agentflow/tests/test_invariants.py:380-479`

**Interfaces:**
- Produces: `PLATFORM_BACKENDS = frozenset({"platform_posix.py", "platform_windows.py", "platform_windows_api.py", "platform_windows_files.py", "platform_windows_jobs.py", "platform_windows_procs.py", "platform_windows_acl.py", "platform_windows_rules.py"})`. Task 4 relies on it: `_jobs` calls `os.kill(pid, signal.CTRL_BREAK_EVENT)`, which rule 5 flags anywhere else.
- Produces: `_spawn_track_hits(sources: dict[str, str]) -> list[str]`. For every `ast.Call` whose `func` is the attribute `platform_compat.spawn_options`, the innermost enclosing `FunctionDef`/`AsyncFunctionDef` must contain an `ast.Call` to `platform_compat.track` with a greater `lineno`. A call at module level counts as having no `track`. Hit text: `f"{name}:{line}: a spawn with platform_compat.spawn_options() has no platform_compat.track(...) after it in the same function (D22)"`.

- [x] **Step 1: Write the failing tests**

```python
def test_every_windows_backend_file_is_listed():
    on_disk = {p.name for p in ENGINE.glob("platform_windows*.py")}
    assert on_disk <= PLATFORM_BACKENDS

def test_rule5_skips_the_backend_and_the_worker():  # replaces the existing test
    src = "import fcntl\n"
    files = {f"agentflow/{name}": src for name in PLATFORM_BACKENDS} | {"agentflow/graph_worker.py": src}
    assert _rule5_hits(files) == []
    assert len(_rule5_hits({"agentflow/platform_compat.py": src})) == 1

SPAWN = "def f():\n    p = Popen(a, **platform_compat.spawn_options())\n"

def test_spawn_track_rule_fires_without_track():
    hits = _spawn_track_hits({"m.py": SPAWN})
    assert len(hits) == 1 and hits[0].startswith("m.py:2:") and "(D22)" in hits[0]

def test_spawn_track_rule_fires_when_track_is_in_another_function():
    assert len(_spawn_track_hits({"m.py": SPAWN + "def g(p):\n    platform_compat.track(p)\n"})) == 1

def test_spawn_track_rule_fires_when_track_comes_first():
    src = "def f():\n    platform_compat.track(p)\n    p = Popen(a, **platform_compat.spawn_options())\n"
    assert len(_spawn_track_hits({"m.py": src})) == 1

def test_spawn_track_rule_passes_with_track():
    assert _spawn_track_hits({"m.py": SPAWN + "    platform_compat.track(p)\n"}) == []

def test_every_engine_spawn_is_tracked():
    hits = _spawn_track_hits(_sources(ENGINE))
    assert not hits, "\n\n".join(hits)
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_invariants.py --import-mode=prepend -q -k "rule5 or spawn_track or windows_backend or engine_spawn"`
Expected: FAIL (`_spawn_track_hits` is not defined; the skip test fails on `platform_windows*.py`).

- [x] **Step 3: Implement** the `PLATFORM_BACKENDS` value above and `_spawn_track_hits`, next to rule 5.

- [x] **Step 4: Run the portability gate**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
Expected: PASS. The five engine spawns (`agents.py:875`, `gates.py:246`, `graph_parse.py:185`, `bug_eval.py:130`, `doctor.py:93`) already call `track` right after, so `test_every_engine_spawn_is_tracked` passes with no engine change.

- [x] **Step 5: Lint and commit**

Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Commit: `Add the Windows backend files to rule 5 and check every tracked spawn`

---

### Task 2: The pure rules, the entry module and the facade switch

**Depends on:** none
**Parallel group:** A

**Files:**
- Create: `agentflow/platform_windows_rules.py`, `agentflow/platform_windows.py`
- Modify: `agentflow/platform_compat.py:1-67`
- Modify: `agentflow/tests/test_platform_compat.py` (module `pytestmark` `:30` → per-test marks; export tests `:81-92`; stub test `:394-423`)
- Modify: `agentflow/tests/test_user_seed_commands.py:205-245` (remove the W1-stub child and its two tests)
- Test: `agentflow/tests/test_platform_windows_rules.py`

**Interfaces:**
- Produces in `platform_windows_rules` (C5, exact shapes from the spec's Contracts section):
  - `DEGRADED: tuple[str, ...] = ("create_new_in", "unlink_in", "open_in", "open_dir_in", "stat_in", "replace_in", "fsync_dir", "tree_check", "process_info", "hangup_signals")`. This name is fixed, because W3's `doctor` imports it.
  - `refused_device(path: str) -> bool`
  - `READ_WRITE_BITS: int = 0x1 | 0x2 | 0x4 | 0x40000 | 0x80000 | 0x10000000 | 0x40000000 | 0x80000000`
  - `owner_only_aces(owner_sid: str, user_sid: str, aces: list[tuple[int, str, int]] | None) -> bool`
  - `sh_candidates(git_exe: str) -> list[str]`
  - `open_disposition(flags: int) -> tuple[int, int]`, with the constants `GENERIC_READ = 0x80000000`, `GENERIC_WRITE = 0x40000000`, `CREATE_NEW = 1`, `CREATE_ALWAYS = 2`, `OPEN_EXISTING = 3`, `OPEN_ALWAYS = 4`, `TRUNCATE_EXISTING = 5`
- Produces in `platform_windows`:
  - `__all__`: the 26 names, in the facade's order.
  - `class PlatformUnsupported(Exception)`.
  - `NO_SH = "no sh.exe found next to git; install Git for Windows"`.
  - `hangup_signals() -> tuple[int, ...]`, which returns `()`.
  - `shell_command(command: str) -> tuple[str | list[str], bool]`, which returns `([sh, "-c", command], False)` and raises `PlatformUnsupported(NO_SH)` when `_sh()` is None.
  - `_sh() -> str | None` runs once per process. It finds `git` with `shutil.which("git")` and takes the first `sh_candidates(git)` entry that `os.path.isfile` accepts. Its result is cached in a module global with a sentinel, None included, so a failed lookup is cached too (`functools.cache` would work as well, since None is a return value, not an exception).
  - Until Tasks 3–5: `_not_built(*_args, **_kwargs) -> NoReturn`, raising `PlatformUnsupported(UNSUPPORTED)` with the facade's current text, bound to the 23 other C1 names (Build order).

- [x] **Step 1: Write the failing tests**

`test_platform_windows_rules.py` (every platform):

```python
def test_degraded_is_the_spec_list_and_each_is_a_c1_name():
    assert DEGRADED == ("create_new_in", "unlink_in", "open_in", "open_dir_in", "stat_in", "replace_in",
                        "fsync_dir", "tree_check", "process_info", "hangup_signals")
    assert set(DEGRADED) <= set(platform_compat.__all__)

@pytest.mark.parametrize("path", [r"\\.\pipe\x", "//./pipe/x", r"C:\x\NUL", "C:/x/Nul", r"C:\a\con.txt",
    r"C:\a\COM1\b", r"C:\a\aux .md", r"C:\a\LPT¹", r"C:\a\CONIN$", r"\\?\GLOBALROOT\Device\x",
    r"\\srv\pipe\x", r"\\srv\MailSlot\x"])
def test_refused_device(path):
    assert refused_device(path) is True

@pytest.mark.parametrize("path", [r"C:\a\console.txt", r"C:\a\COM10", r"\\?\C:\a\b", r"\\?\UNC\srv\share\x",
    r"\\srv\share\x", r"C:\a\nulls\b"])
def test_refused_device_accepts(path):
    assert refused_device(path) is False

USER, ADMINS, SYSTEM = "S-1-5-21-1-2-3-1001", "S-1-5-32-544", "S-1-5-18"
def test_owner_only_aces():
    assert owner_only_aces(USER, USER, [(0, USER, 0x1F01FF)]) is True
    assert owner_only_aces(USER, USER, [(0, USER, 0x1F01FF), (0, SYSTEM, 0x1F01FF), (0, ADMINS, 0x1F01FF)]) is True
    assert owner_only_aces(USER, USER, [(0, USER, 0x1F01FF), (0, "S-1-5-21-9-9-9-1002", 0x1)]) is False
    assert owner_only_aces(USER, USER, [(0, USER, 0x1F01FF), (0, "S-1-1-0", 0x80000000)]) is False   # Everyone
    assert owner_only_aces(USER, USER, [(0, USER, 0x1F01FF), (0, "S-1-5-32-545", 0x2)]) is False     # Users write
    assert owner_only_aces(ADMINS, USER, [(0, USER, 0x1F01FF)]) is False                             # not the user
    assert owner_only_aces(USER, USER, None) is False                                                # null DACL
    assert owner_only_aces(USER, USER, [(0, USER, 0x1F01FF), (5, USER, 0x1)]) is False               # object ACE
    assert owner_only_aces(USER, USER, [(0, USER, 0x1F01FF), (1, "S-1-1-0", 0x1)]) is True           # deny narrows
    assert owner_only_aces(USER, USER, [(0, USER, 0x1F01FF), (0, "S-1-1-0", 0x20)]) is True          # execute only

def test_sh_candidates():
    assert sh_candidates(r"C:\Program Files\Git\cmd\git.exe") == [
        r"C:\Program Files\Git\usr\bin\sh.exe", r"C:\Program Files\Git\bin\sh.exe"]
    assert sh_candidates(r"C:\Program Files\Git\BIN\git.exe")[0] == r"C:\Program Files\Git\usr\bin\sh.exe"
    assert sh_candidates(r"C:\tools\git.exe") == []

def test_open_disposition():  # values of os.O_* read at call time
    R, W = GENERIC_READ, GENERIC_WRITE
    assert open_disposition(os.O_RDONLY) == (R, OPEN_EXISTING)
    assert open_disposition(os.O_WRONLY | os.O_CREAT | os.O_EXCL) == (W, CREATE_NEW)
    assert open_disposition(os.O_RDWR | os.O_CREAT | os.O_TRUNC) == (R | W, CREATE_ALWAYS)
    assert open_disposition(os.O_RDWR | os.O_CREAT) == (R | W, OPEN_ALWAYS)
    assert open_disposition(os.O_WRONLY | os.O_TRUNC) == (W, TRUNCATE_EXISTING)
    assert open_disposition(os.O_WRONLY | os.O_APPEND) == (W, OPEN_EXISTING)
```

`test_platform_compat.py`:

```python
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="exercises the POSIX backend")  # on every POSIX test

def _posix_all() -> list[str]:  # platform_posix can't import on Windows (fcntl): read its __all__ from the source
    tree = ast.parse((REPO_ROOT / "agentflow" / "platform_posix.py").read_text(encoding="utf-8"))
    return next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                and getattr(n.targets[0], "id", "") == "__all__")

def test_export_lists_match() -> None:  # every platform
    from agentflow import platform_windows
    assert platform_compat.__all__ == platform_windows.__all__ == _posix_all() == EXPECTED
    for name in EXPECTED:
        assert hasattr(platform_compat, name) and hasattr(platform_windows, name), name

def test_windows_platform_unsupported_is_not_an_oserror() -> None:  # every platform
    from agentflow import platform_windows
    assert issubclass(platform_windows.PlatformUnsupported, Exception)
    assert not issubclass(platform_windows.PlatformUnsupported, OSError)

def test_shell_command_uses_sh_or_raises_the_install_hint(monkeypatch) -> None:  # every platform
    # patch platform_windows._sh to return None: shell_command("x") raises PlatformUnsupported whose str is NO_SH
    # patch it to return r"C:\Git\usr\bin\sh.exe": shell_command("test -f x") == ([that, "-c", "test -f x"], False)
    # platform_windows.hangup_signals() == ()

@posix_only
def test_win32_facade_picks_the_windows_backend() -> None:
    # a child built like today's _WIN32_CHILD: it pre-imports `ctypes, ctypes.wintypes` with the other stdlib modules,
    # sets sys.modules["fcntl"] = None and sys.modules["msvcrt"] = None, then sys.platform = "win32", imports
    # agentflow.events and agentflow.flow, and asserts for every name n in EXPECTED:
    # getattr(platform_compat, n) is getattr(platform_windows, n); and "agentflow.platform_posix" not in sys.modules;
    # it prints "ok"
```

Delete `test_win32_stub`, `_WIN32_CHILD`, `UNSUPPORTED`, the old `test_platform_unsupported_is_not_an_oserror` and the top-level `from agentflow import platform_posix` (any POSIX test that used it imports it locally). Every remaining POSIX test gets `@posix_only`.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_platform_windows_rules.py agentflow/tests/test_platform_compat.py --import-mode=prepend -q`
Expected: FAIL (`ModuleNotFoundError: agentflow.platform_windows_rules` / `agentflow.platform_windows`).

- [x] **Step 3: Implement**
  - `platform_windows_rules.py`: the rules exactly as C5 states them. `refused_device` first replaces `/` with `\`, then uses `ntpath.splitdrive` for the `\\?\` and UNC forms. Each component is cut at its first `.` and has trailing spaces stripped before the comparison against the reserved set, which includes `COM0`–`COM9`, `LPT0`–`LPT9` and `COM¹ COM² COM³ LPT¹ LPT² LPT³`. Imports only `ntpath` and `os`; `os` is used only for the `O_*` values inside `open_disposition`.
  - `platform_windows.py`: as in Interfaces, with a docstring that names the families, says Windows is experimental (D8), and points at `platform_windows_rules.DEGRADED` for what is degraded.
  - `platform_compat.py`: the `else:` branch becomes `from agentflow.platform_windows import (...)` with the same 26 names, sorted as in the POSIX branch. `UNSUPPORTED`, `_unsupported` and `NoReturn` leave the facade. The docstring's `win32` bullet becomes: "`win32`: `agentflow.platform_windows` (issue #237, experimental), on stdlib `msvcrt` and `ctypes`."
  - Remove `test_user_seed_commands.py:205-245` and any import left unused.

- [x] **Step 4: Verify**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_platform_windows_rules.py agentflow/tests/test_platform_compat.py agentflow/tests/test_user_seed_commands.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
Expected: PASS, including rule 2 (`platform_windows` and `platform_windows_rules` are reached from `flow.py` through the facade's import, which rule 2 scans with `ast`).
Run: `git diff --quiet -- agentflow/platform_posix.py agentflow/tests/fixtures/explain` → exit 0.

- [x] **Step 5: Lint and commit**

Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Commit: `Add the Windows backend's pure rules and entry module and switch the facade to it`

---

### Task 3: The `ctypes` plumbing, locks and safe opens

**Depends on:** Task 1, Task 2
**Parallel group:** B

**Files:**
- Create: `agentflow/platform_windows_api.py`, `agentflow/platform_windows_files.py`
- Modify: `agentflow/platform_windows.py` (import the 12 file names from `_files` instead of `_not_built`)
- Test: `agentflow/tests/test_platform_windows_api.py` (every platform), `agentflow/tests/test_platform_windows_files.py` (`pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="real Windows file calls")`)

**Interfaces:**
- Consumes: Task 2's `refused_device`, `open_disposition` and constants.
- Produces in `platform_windows_api`:
  - `kernel32() -> ctypes.WinDLL`, `advapi32() -> ctypes.WinDLL`, `psapi() -> ctypes.WinDLL`: each loads `ctypes.WinDLL(name, use_last_error=True)` on first call, sets `argtypes`/`restype` for every function the families use, and caches it in the module dict `_DLLS: dict[str, object]` (empty after import). Tasks 4 and 5 add the declarations they need.
  - `errno_for(winerror: int) -> int` (pure). Mapping: 2, 3, 161 → `ENOENT`; 5, 32, 33, 1920 → `EACCES`; 80, 183 → `EEXIST`; 87, 123 → `EINVAL`; 206 → `ENAMETOOLONG`; 267 → `ENOTDIR`; anything else → `EINVAL` (CPython's default).
  - `win_error(winerror: int, filename: str | None = None) -> OSError` (pure): `OSError(errno_for(winerror), f"Windows error {winerror}", filename)`, so the subclass (`FileNotFoundError` and the rest) follows the errno.
  - `last_error(filename: str | None = None) -> OSError`: `win_error(ctypes.get_last_error(), filename)`.
  - `filetime_to_epoch(value: int) -> float` (pure): `(value - 116444736000000000) / 10_000_000`.
  - `closing(handle: int | None) -> contextlib.AbstractContextManager[int | None]`: `CloseHandle` on exit, ignoring a `None`/0 handle.
  - Integer constants used by Tasks 3–5: `CREATE_SUSPENDED = 0x4`, `DETACHED_PROCESS = 0x8`, `CREATE_NEW_PROCESS_GROUP = 0x200`, `STILL_ACTIVE = 259`, `PROCESS_TERMINATE = 0x1`, `PROCESS_SET_QUOTA = 0x100`, `PROCESS_QUERY_LIMITED_INFORMATION = 0x1000`, `SYNCHRONIZE = 0x100000`, `THREAD_SUSPEND_RESUME = 0x2`, `JOB_OBJECT_ASSIGN_PROCESS = 0x1`, `JOB_OBJECT_QUERY = 0x4`, `JOB_OBJECT_TERMINATE = 0x8`, `JOB_OBJECT_SET_ATTRIBUTES = 0x10`, `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000`, `JobObjectExtendedLimitInformation = 9`, `TH32CS_SNAPTHREAD = 0x4`, `ERROR_FILE_NOT_FOUND = 2`, `ERROR_ACCESS_DENIED = 5`, `ERROR_INVALID_PARAMETER = 87`, `ERROR_ALREADY_EXISTS = 183`, `FILE_FLAG_BACKUP_SEMANTICS = 0x02000000`, `FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000`, `FILE_ATTRIBUTE_READONLY = 0x1`, `FILE_ATTRIBUTE_DIRECTORY = 0x10`, `FILE_ATTRIBUTE_REPARSE_POINT = 0x400`, `FILE_READ_ATTRIBUTES = 0x80`, `FILE_SHARE_READ = 1`, `FILE_SHARE_WRITE = 2`, `FILE_SHARE_DELETE = 4`, `FILE_TYPE_DISK = 1`, `WAIT_OBJECT_0 = 0`.
  - Structures (`ctypes.Structure` with `ctypes.wintypes` fields): `FILETIME`, `BY_HANDLE_FILE_INFORMATION`, `THREADENTRY32`, `IO_COUNTERS`, `JOBOBJECT_BASIC_LIMIT_INFORMATION`, `JOBOBJECT_EXTENDED_LIMIT_INFORMATION`, `PROCESS_MEMORY_COUNTERS`.
- Produces in `platform_windows_files` (C1 signatures, verbatim from `platform_posix.py`): `lock(target: int | IO, *, blocking: bool = True) -> None`, `unlock(target: int | IO) -> None`, `open_nofollow(path: str | Path, flags: int, mode: int = 0o600, *, nonblock: bool) -> int`, `open_nonblock(path: str | Path, flags: int) -> int`, `open_dir_nofollow(path: str | Path) -> int`, `open_dir_in(folder_fd: int, name: str) -> int`, `open_in(folder_fd: int, name: str, flags: int, *, nonblock: bool) -> int`, `create_new_in(folder_fd: int, name: str, mode: int) -> int`, `unlink_in(folder_fd: int, name: str) -> None`, `stat_in(folder_fd: int, name: str) -> os.stat_result`, `replace_in(folder_fd: int, src: str, dst: str) -> None`, `fsync_dir(path: str | Path) -> None`.

Behaviour is §3's `lock`/`unlock`, safe-open, folder-relative and `fsync_dir` bullets. These details the spec leaves to the plan:
- **The component walk** (`_open_chain(path, flags, mode, *, follow: bool) -> int`): make the path absolute, then refuse `refused_device` with `OSError(errno.ENXIO, …, path)`. Each parent, from the drive root down, is opened with `FILE_READ_ATTRIBUTES` and `FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT`, share mode `FILE_SHARE_READ | FILE_SHARE_WRITE` and **no** `FILE_SHARE_DELETE`. The parent handles stay open until the final open returns, so no parent can be renamed or swapped for a junction during the walk. A reparse parent is `OSError(errno.ELOOP, …, <that component's path>)`, and a non-folder parent is `ENOTDIR` with that path.
- **The final open** uses share mode `FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE`, so others can still rename or delete the file, as on POSIX, and is opened with no inheritance. A reparse last component is `ELOOP`, unless `follow` (only `open_nonblock`). `GetFileType != FILE_TYPE_DISK` closes the handle and raises `ENXIO`. The handle becomes an fd through `msvcrt.open_osfhandle`, passing `os.O_APPEND` when `flags` has it and `os.O_RDONLY` for read-only access. When `mode & 0o200 == 0`, `FILE_ATTRIBUTE_READONLY` is set on create (see Spec notes).
- **Folder opens** (`open_dir_nofollow`, `open_dir_in`) open with `FILE_FLAG_BACKUP_SEMANTICS`, refuse a non-folder with `ENOTDIR`, and return an fd through `open_osfhandle`.
- **Folder-relative names** join `name` to `GetFinalPathNameByHandleW(msvcrt.get_osfhandle(folder_fd))` (normalized, DOS volume name), check the joined path with `refused_device`, and act through `_open_chain`, `os.unlink`, `os.stat(…, follow_symlinks=False)` or `os.replace`. `name` is not validated (C1).
- **`lock`** retries `LK_NBLCK` every 0.05 s when `blocking`.

- [x] **Step 1: Write the failing tests**

`test_platform_windows_api.py` (every platform):

```python
def test_no_dll_is_loaded_at_import():
    # child `python -I -c`: sys.path.insert(0, REPO_ROOT); sys.modules["msvcrt"] = None;
    # from agentflow import platform_windows_api as api; assert api._DLLS == {}; print("ok")
    # -> returncode 0 and stdout "ok"

@pytest.mark.parametrize(("code", "cls"), [(2, FileNotFoundError), (3, FileNotFoundError), (5, PermissionError),
    (80, FileExistsError), (183, FileExistsError), (267, NotADirectoryError)])
def test_win_error_picks_the_subclass(code, cls):
    exc = api.win_error(code, "x")
    assert type(exc) is cls and exc.filename == "x"

def test_errno_for_defaults_to_einval():
    assert api.errno_for(87) == errno.EINVAL and api.errno_for(99999) == errno.EINVAL
    assert api.errno_for(206) == errno.ENAMETOOLONG

def test_filetime_to_epoch():
    assert api.filetime_to_epoch(116444736000000000) == 0.0
    assert api.filetime_to_epoch(116444736000000000 + 15 * 10_000_000) == 15.0
```

`test_platform_windows_files.py` (`win32`-only). Add a helper `_junction(link, target)` that runs `["cmd", "/c", "mklink", "/J", str(link), str(target)]`, and `_symlink_or_skip(link, target)` that calls `pytest.skip("creating a symlink needs Developer Mode or admin")` on `OSError`. Hold a lock in a second process through a `python -c` child that calls `platform_compat.lock` and waits on stdin.

```python
@pytest.mark.parametrize("as_fd", [True, False])
def test_lock_excludes_a_second_process_until_unlock(tmp_path, as_fd): ...   # held elsewhere, then free after unlock
def test_lock_works_on_an_append_mode_file_object(tmp_path): ...             # open(p, "a"); excluded elsewhere (Review Focus 1)
def test_closing_the_fd_releases_the_lock(tmp_path): ...
def test_lock_nonblocking_raises_blockingioerror_eagain(tmp_path): ...       # BlockingIOError, exc.errno == errno.EAGAIN
def test_a_blocking_lock_waits_past_ten_seconds(tmp_path): ...               # holder releases after 11 s; elapsed >= 10.5
def test_a_junction_in_the_last_component_is_refused(tmp_path): ...          # ELOOP; safeio.read_text raises SymlinkRefused
def test_a_junction_in_a_parent_is_refused_and_named(tmp_path): ...          # ELOOP, exc.filename == str(link) (Review Focus 4)
def test_a_symlink_in_the_last_component_and_in_a_parent_is_refused(tmp_path): ...  # _symlink_or_skip
def test_devices_and_pipes_are_refused_before_any_open(): ...  # "NUL", r"\\.\pipe\agentflow-test", r"C:\x\COM1" -> errno ENXIO
def test_create_new_in_refuses_an_existing_name_and_a_dangling_junction(tmp_path): ...  # FileExistsError for both
def test_folder_relative_round_trip(tmp_path): ...   # open_dir_nofollow, create_new_in, open_in, stat_in, replace_in, unlink_in
def test_stat_in_identity_matches_os_stat(tmp_path): ...    # (st_dev, st_ino) equal to os.stat's
def test_the_fd_is_binary_and_not_inheritable(tmp_path): ...   # write b"a\nb", read back b"a\nb"; os.get_inheritable(fd) is False
def test_open_nonblock_follows_a_junction_but_refuses_nul(tmp_path): ...
def test_fsync_dir_is_a_no_op(tmp_path): ...
```

Write each body from its comment. The assertions named in the comments are the required ones.

- [x] **Step 2: Run and see what fails**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_platform_windows_api.py agentflow/tests/test_platform_windows_files.py --import-mode=prepend -q -rs`
Expected: the `_api` tests FAIL (module missing). The `_files` tests are SKIPPED with reason `real Windows file calls`; they fail for real only on `windows-latest` (Task 8's job), so no local run can show their red step.

- [x] **Step 3: Implement** both modules as above. `msvcrt` is imported inside each function that uses it, and `ctypes.WinDLL`/`ctypes.get_last_error` are looked up inside functions. In `platform_windows.py`, import the 12 names from `platform_windows_files` and drop them from the `_not_built` binding.

- [x] **Step 4: Verify**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_platform_windows_api.py agentflow/tests/test_platform_windows_files.py agentflow/tests/test_platform_compat.py agentflow/tests/test_invariants.py agentflow/tests/test_portability.py --import-mode=prepend -q`
Expected: PASS (the `_files` tests are skipped). Rule 2 passes: `_files` is reached through the entry, and `_api` through `_files`.

Security check (`security-and-hardening`): in review, confirm that every path reaching `CreateFileW` passed `refused_device` first; that no handle is created inheritable; that a parent handle is never opened with `FILE_SHARE_DELETE`; and that every early return closes the handles it opened (`closing` or `try…finally`).

- [x] **Step 5: Lint and commit**

Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Commit: `Add Windows locks and safe opens behind the platform seam`

---

### Task 4: Process trees, `platform_windows_jobs.py` and `platform_windows_procs.py`

**Depends on:** Task 1, Task 3

**Files:**
- Create: `agentflow/platform_windows_jobs.py`, `agentflow/platform_windows_procs.py`
- Modify: `agentflow/platform_windows_api.py` (the declarations these modules call), `agentflow/platform_windows.py` (import the 9 process names instead of `_not_built`)
- Test: `agentflow/tests/test_platform_windows_procs.py`

**Interfaces:**
- Consumes: Task 3's loaders, `last_error`, `win_error`, `closing`, `filetime_to_epoch` and constants.
- Produces in `_jobs`: `track(proc: subprocess.Popen) -> None`, `terminate_tree(pid: int) -> None`, `kill_tree(pid: int) -> None`, `tree_check(pid: int, runner_pid: int | None) -> str | None`; the constants `REASON_GONE`, `REASON_OUR_GROUP` and `REASON_NOT_LEADER`, with texts identical to `platform_posix.py:27-29`; `job_name(pid: int) -> str` (`f"Local\\agentflow-{pid}"`, D26); `in_tree(pid: int, group: int) -> bool`; `held_pids() -> frozenset[int]`; and the module-level helper `_create_job(name: str) -> int`, so a test can make it fail.
- Produces in `_procs`: `spawn_options() -> dict[str, object]` (`{"creationflags": CREATE_SUSPENDED | CREATE_NEW_PROCESS_GROUP}`), `detach_options() -> dict[str, object]` (`{"creationflags": CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS}`), `pid_alive(pid: int) -> bool`, `process_info(pid: int) -> tuple[float, str | None] | None` (always `(start, None)` or None), and `rss_mb(pid: int, group: int, *, env: dict[str, str], timeout_s: float) -> float | None`.

Behaviour is §3's bullets for these names. These details the spec leaves to the plan:
- **The registry**: `_HELD: dict[int, tuple[int, int]]` maps the leader PID to `(job handle, process handle opened with SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION)`. It is guarded by a `threading.Lock`, because gates run in threads. `_prune()` runs at the start of `track` and `kill_tree`: every entry whose process handle is signalled (`WaitForSingleObject(h, 0) == WAIT_OBJECT_0`) has both handles closed and is dropped. Closing the job handle ends what the leader left behind (`KILL_ON_JOB_CLOSE`; Review Focus 2).
- **`track`** opens the child with `PROCESS_SET_QUOTA | PROCESS_TERMINATE | SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION`, so `proc._handle` is never used. It then calls `_create_job(job_name(pid))` (`CreateJobObjectW`, raising `win_error(183)` on `ERROR_ALREADY_EXISTS`), sets the limit, assigns the child, and resumes every thread of the PID found by the `TH32CS_SNAPTHREAD` walk. On any failure it calls `TerminateProcess(child, 1)`, closes what it opened, and raises the `OSError`.
- **`terminate_tree`** finds the job: `_HELD`, else `OpenJobObjectW(JOB_OBJECT_TERMINATE | JOB_OBJECT_QUERY, False, job_name(pid))`, where `ERROR_FILE_NOT_FOUND` → `ProcessLookupError` and `ERROR_ACCESS_DENIED` → `PermissionError`. Then it runs `os.kill(pid, signal.CTRL_BREAK_EVENT)` inside `contextlib.suppress(OSError)` and closes a handle it opened by name (D23). **`kill_tree`** is `TerminateJobObject(job, 1)` on the same lookup, then closes and forgets a held entry.
- **`pid_alive`**: `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE)`, retried with `PROCESS_QUERY_LIMITED_INFORMATION` alone on `ERROR_ACCESS_DENIED`. It is True when `GetExitCodeProcess == STILL_ACTIVE` and, if `SYNCHRONIZE` was granted, `WaitForSingleObject(h, 0) != WAIT_OBJECT_0` (the spec's Risks allow this check). Error codes follow §3.
- **`in_tree(pid, group)`**: the job for `group` (`_HELD` or by name), then `IsProcessInJob`. False on any failure. `rss_mb` returns None unless `in_tree(pid, group)` is True. It ignores `env` and `timeout_s`, which are kept for C1.

- [x] **Step 1: Write the failing tests.** Two tests run on every platform. The rest are marked per test with `win32_only = pytest.mark.skipif(sys.platform != "win32", reason="real Windows process calls")`. Reuse `test_platform_compat.py`'s `spawn` fixture pattern (kill and reap at teardown). A grandchild writes its PID to a file so the test can check it is gone.

```python
def test_spawn_options_are_suspended_in_a_new_group():
    assert platform_windows_procs.spawn_options() == {"creationflags": 0x4 | 0x200}

def test_detach_options_are_a_detached_new_group():
    assert platform_windows_procs.detach_options() == {"creationflags": 0x200 | 0x8}

@win32_only
def test_spawn_track_kill_tree_ends_child_and_grandchild(spawn, tmp_path): ...
@win32_only
def test_terminate_then_kill_ends_a_child_that_ignores_ctrl_break(spawn): ...   # child sets SIGBREAK to SIG_IGN
@win32_only
def test_gate_timeout_ends_the_gates_children(tmp_path): ...
    # gates._shell(<command starting a sleeper grandchild>, tmp_path, 2.0)[0] is None; the grandchild is gone
@win32_only
def test_cancel_from_a_second_process_ends_the_tree_through_the_named_job(spawn, tmp_path): ...
    # a `python -c` child calls platform_compat.kill_tree(<pid>) knowing only the PID; leader and grandchild end
@win32_only
def test_track_failure_leaves_no_suspended_child(monkeypatch): ...
    # patch platform_windows_jobs._create_job to raise win_error(183); track raises OSError; the child is gone within 5 s
@win32_only
def test_finished_children_release_their_job_handles(spawn): ...
    # three tracked children exit; after a fourth track, held_pids() == {fourth.pid}
@win32_only
def test_pid_alive_true_for_self_false_for_a_reaped_child(): ...
@win32_only
def test_detached_child_survives_the_parents_kill_tree(spawn, tmp_path): ...
@win32_only
def test_tree_check_reasons(spawn): ...
    # os.getpid() -> REASON_OUR_GROUP; a tracked leader -> None; a child spawned without spawn_options -> REASON_NOT_LEADER;
    # a reaped pid -> REASON_GONE; a tracked leader with runner_pid=<a pid that cannot be opened> -> None
@win32_only
def test_process_info_gives_a_start_time_and_no_command(spawn): ...   # abs(start - time.time()) < 120, info[1] is None
@win32_only
def test_rss_mb_needs_the_pid_in_the_groups_job(spawn): ...   # > 0 for (leader, leader); None for (os.getpid(), leader)
@win32_only
def test_terminate_and_kill_tree_raise_processlookuperror_with_no_job(): ...   # an untracked pid
```

Write each body from its comment. The assertions named in the comments are the required ones.

- [x] **Step 2: Run on POSIX**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_platform_windows_procs.py --import-mode=prepend -q -rs`
Expected: the two option tests FAIL (module missing); the rest are skipped with their reason.

- [x] **Step 3: Implement** both modules as above. Add their `ctypes` declarations to `_api`. In `platform_windows.py`, import `spawn_options`, `detach_options`, `track`, `terminate_tree`, `kill_tree`, `pid_alive`, `tree_check`, `process_info` and `rss_mb` from the two modules and drop them from `_not_built`.

- [x] **Step 4: Verify**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_platform_windows_procs.py agentflow/tests/test_platform_compat.py agentflow/tests/test_invariants.py agentflow/tests/test_portability.py --import-mode=prepend -q`
Expected: the option tests PASS, the `win32` tests are skipped, rule 5 passes (the files are in `PLATFORM_BACKENDS` from Task 1), and rule 2 passes. `wc -l agentflow/platform_windows_*.py` shows every file under 500.

Security check: in review, confirm that `track` can't return with the child suspended (every path either resumes or terminates it); that `kill_tree` and `terminate_tree` act only on a job found for that PID and never fall back to `TerminateProcess` on a bare PID; and that `tree_check` returns a reason whenever a step can't be decided.

- [x] **Step 5: Lint and commit**

Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Commit: `Add Windows process trees on named job objects behind the platform seam`

---

### Task 5: Owner-only files, `platform_windows_acl.py`, and the stub's removal

**Depends on:** Task 4

**Files:**
- Create: `agentflow/platform_windows_acl.py`
- Modify: `agentflow/platform_windows_api.py` (`advapi32` declarations), `agentflow/platform_windows.py` (import `owner_only` and `make_owner_only`; delete `_not_built`, `UNSUPPORTED` and `NoReturn`)
- Test: `agentflow/tests/test_platform_windows_acl.py` (module `pytestmark`, `win32`-only, reason `real Windows ACL calls`)

**Interfaces:**
- Consumes: Task 2's `owner_only_aces`. Task 3's `advapi32()`, `kernel32()`, `last_error`, `win_error` and `closing`.
- Produces: `owner_only(info: os.stat_result, path: Path) -> bool` and `make_owner_only(path: Path, *, directory: bool) -> None` (C1). Internal helpers: `_current_user_sid() -> str` (process token, `TokenUser`, `ConvertSidToStringSidW`) and `_read_aces(path: Path) -> tuple[str, list[tuple[int, str, int]] | None]` (the owner SID and the ACE list, or None for a null DACL, via `GetNamedSecurityInfoW` and `GetAce`).

Behaviour is §3's `owner_only`/`make_owner_only` bullet. `owner_only` returns `owner_only_aces(owner, _current_user_sid(), aces)` with `owner, aces = _read_aces(path)`; any exception while reading gives False. `make_owner_only` builds an ACL with one `ACCESS_ALLOWED` ACE, mask `0x1F01FF` (`FILE_ALL_ACCESS`), for the user's SID, with ACE flags `0x3` (container and object inherit) when `directory`. It then calls `SetNamedSecurityInfoW(path, SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION, …)`. A nonzero return raises `win_error(code, str(path))`.

- [x] **Step 1: Write the failing tests** (`win32`-only)

```python
@pytest.mark.parametrize("directory", [False, True])
def test_make_owner_only_then_owner_only_is_true(tmp_path, directory): ...
    # create a file or folder; make_owner_only; owner_only(path.stat(), path) is True;
    # `icacls <path>` lists exactly one grant and no "(I)" inherited entry
def test_owner_only_is_false_after_users_are_granted_read(tmp_path): ...
    # make_owner_only, then `icacls <path> /grant *S-1-5-32-545:R`; owner_only is False
def test_owner_only_is_false_when_security_cannot_be_read(tmp_path): ...   # a missing path: False, no exception
def test_make_owner_only_raises_oserror_for_a_missing_path(tmp_path): ...
```

- [x] **Step 2: Run on POSIX**: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_platform_windows_acl.py --import-mode=prepend -q -rs` → all skipped with the reason.

- [x] **Step 3: Implement** the module, wire the two names into the entry, and delete the stub.

- [x] **Step 4: Verify**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_platform_windows_acl.py agentflow/tests/test_platform_compat.py agentflow/tests/test_invariants.py agentflow/tests/test_portability.py --import-mode=prepend -q` → PASS (the ACL tests are skipped).
Run: `grep -rn "_not_built\|not supported yet" agentflow --include=*.py` → no output.

Security check: `owner_only` fails closed on every error path and never raises. A null DACL, an object or callback ACE, or a non-user owner is False (C5). `make_owner_only` sets `PROTECTED_DACL_SECURITY_INFORMATION`, so no inherited ACE survives.

- [x] **Step 5: Lint and commit**

Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Commit: `Add Windows owner-only files on ACLs and retire the W1 stub`

---

### Task 6: `cancel` without a command line (D24) and Windows keep-awake (§4)

**Depends on:** none
**Parallel group:** A

**Files:**
- Modify: `agentflow/run_control.py:201-203`, `:229-234`
- Modify: `agentflow/keepawake.py:1-70`
- Test: `agentflow/tests/test_control_cmds.py`, `agentflow/tests/test_keepawake.py`

**Interfaces:**
- Produces: `run_control._ps(pid: int) -> tuple[float, str | None] | None`. `_why_not` tests the marker only when `info[1] is not None`.
- Produces in `keepawake`: `holding(platform: str | None = None)`, `ES_CONTINUOUS = 0x80000000`, `ES_SYSTEM_REQUIRED = 0x1`, and `_execution_state(flags: int) -> bool`, which resolves `ctypes.WinDLL("kernel32", use_last_error=True).SetThreadExecutionState` at call time and returns whether the result is nonzero. `describe("win32") == "SetThreadExecutionState"`. On `win32`, `holding` calls `_execution_state(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)` on entry and `_execution_state(ES_CONTINUOUS)` in `finally`, each inside `contextlib.suppress(Exception)`, and starts no inhibitor process. `AGENTFLOW_NO_KEEPAWAKE` turns it off as before. `inhibitor_argv` is unchanged.

- [x] **Step 1: Write the failing tests**

In `test_control_cmds.py`, use the conftest `run` fixture and patch `run_control._alive` → True, `run_control.platform_compat.tree_check` → None, and `run_control._ps`:

```python
ROW = {"pid": 4242, "agent": "claude", "started_at": "2026-12-19T14:00:00Z"}
COMMANDS = {"claude": ["python", "fake_agent.py"]}
def _at(seconds_after_recorded: float) -> float: ...  # parse_iso(ROW["started_at"]).timestamp() + seconds

def test_why_not_skips_the_marker_for_a_platform_without_command_lines(run, monkeypatch): ...
    # _ps -> (_at(0), None): run_control._why_not(run, ROW, COMMANDS) is None
def test_why_not_still_refuses_a_reused_pid_without_a_command_line(run, monkeypatch): ...   # Review Focus 5
    # _ps -> (_at(START_SLACK_S + 60), None): == "it started after the agent was recorded (the PID was reused)"
def test_why_not_still_checks_the_marker_when_the_command_is_text(run, monkeypatch): ...
    # _ps -> (_at(0), "python other.py"): == "its command does not run fake_agent.py"
```

In `test_keepawake.py` (call `monkeypatch.delenv("AGENTFLOW_NO_KEEPAWAKE", raising=False)` where the switch must be off):

```python
def test_windows_holds_the_execution_state_for_the_block(monkeypatch): ...
    # record keepawake._execution_state calls; inside `with keepawake.holding("win32")` calls == [0x80000001];
    # after the block calls == [0x80000001, 0x80000000]; subprocess.Popen is never called (patch it to fail)
def test_windows_execution_state_failure_never_fails_the_run(monkeypatch): ...   # helper raises OSError; the block runs
def test_the_switch_turns_off_the_windows_branch(monkeypatch): ...               # env set: no call
def test_describe_names_set_thread_execution_state():
    assert keepawake.describe("win32") == "SetThreadExecutionState"
@pytest.mark.skipif(sys.platform != "win32", reason="a real SetThreadExecutionState call")
def test_set_thread_execution_state_really_works():
    assert keepawake._execution_state(keepawake.ES_CONTINUOUS) is True
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_control_cmds.py agentflow/tests/test_keepawake.py --import-mode=prepend -q -k "why_not or windows or describe or execution_state"`
Expected: FAIL (`TypeError: argument of type 'NoneType' is not iterable`; `holding()` takes no argument).

- [x] **Step 3: Implement** both changes. `keepawake.py`'s docstring gains the Windows bullet.

- [x] **Step 4: Verify**: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_control_cmds.py agentflow/tests/test_keepawake.py --import-mode=prepend -q` → PASS (the real-call test is skipped).

- [x] **Step 5: Lint and commit**

Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Commit: `Let cancel verify by start time where command lines are unread and keep Windows awake`

---

### Task 7: `platform_degraded` and the missing-`sh` start refusal (§5, C4, D25)

**Depends on:** Task 2
**Parallel group:** B

**Files:**
- Create: `agentflow/platform_run.py`
- Modify: `agentflow/state.py:24` (import) and `:1403` (`return`)
- Modify: `agentflow/pipeline.py:66` (import line) and `:185` (`start_refusal`'s last line)
- Test: `agentflow/tests/test_platform_run.py`

**Interfaces:**
- Consumes: Task 2's `DEGRADED`. `platform_compat.shell_command` and `platform_compat.PlatformUnsupported` (C1). `Run.emit(type, by="runner", **data)`, which appends through `EventLog.append` under the log lock.
- Produces:
  - `ON_WINDOWS: bool = sys.platform == "win32"` (tests patch it)
  - `guarantees() -> dict[str, str]`: `{name: "degraded" for name in DEGRADED}`, in `DEGRADED`'s order
  - `note_degraded(run: R) -> R` (with `R = TypeVar("R")`, so `Run.create` still returns `Run` and `state` is never imported): when `ON_WINDOWS`, `run.emit("platform_degraded", guarantees=guarantees())`. Always returns `run`.
  - `sh_refusal() -> str | None`: None unless `ON_WINDOWS`. Otherwise it calls `platform_compat.shell_command("")`, returns `str(exc)` on `platform_compat.PlatformUnsupported`, and returns None if the call succeeds.

- [x] **Step 1: Write the failing tests** (POSIX; `monkeypatch.setattr(platform_run, "ON_WINDOWS", True)` where needed). Import the fixture and helpers with `from test_pipeline import begin, go, nothing_created, pipe`.

```python
def test_guarantees_names_each_degraded_name_in_order():
    assert list(platform_run.guarantees()) == list(DEGRADED)
    assert set(platform_run.guarantees().values()) == {"degraded"}

def test_a_windows_run_records_one_platform_degraded_event_before_any_step(pipe, monkeypatch): ...
    # ON_WINDOWS True; run = begin(pipe); go(pipe, run)
    # hits = [e for e in run.events.read() if e["type"] == "platform_degraded"]; len(hits) == 1
    # hits[0]["by"] == "runner"; set(hits[0]) == {"seq", "ts", "type", "by", "guarantees"}
    # hits[0]["guarantees"] == platform_run.guarantees(); its seq is run_started's seq + 1;
    # it comes before every step_started event; json.dumps(run.state) contains neither "platform_degraded" nor "guarantees"

def test_resume_appends_no_second_event(pipe, monkeypatch): ...
    # ON_WINDOWS True; run = begin(pipe); go(pipe, run); go(pipe, Run.load(pipe.root, run.id)); still exactly 1

def test_a_posix_run_records_none(pipe): ...   # ON_WINDOWS False: no platform_degraded event after begin + go

def test_a_windows_start_without_sh_is_refused_and_creates_nothing(pipe, monkeypatch): ...
    # ON_WINDOWS True; platform_compat.shell_command patched to raise PlatformUnsupported(<the NO_SH text>)
    # start_refusal(pipe.cfg, pipe.root, {"module": "demo"}) == "no sh.exe found next to git; install Git for Windows"
    # pytest.raises(StartRefused) around begin(pipe); nothing_created(pipe)

def test_the_cli_exits_2_for_run_dry_run_and_explain(pipe, monkeypatch, capsys): ...
    # same patch; for each argv of test_pipeline.test_cmd_run_exit_2: main([...]) == 2 and the line is on stderr

def test_posix_makes_no_sh_check(pipe, monkeypatch): ...
    # ON_WINDOWS False; shell_command patched to raise AssertionError; start_refusal(...) is None
```

- [x] **Step 2: Run and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_platform_run.py --import-mode=prepend -q`
Expected: FAIL (`agentflow.platform_run` missing).

- [x] **Step 3: Implement** `platform_run.py`, then the two one-line hooks:
  - `state.py`: `from . import pack` → `from . import pack, platform_run`. In `Run.create`, `return run` → `return platform_run.note_degraded(run)`.
  - `pipeline.py`: add `platform_run,` after `pack,` on line 66 (the same physical line). Line 185 → `return found.line if found is not None else platform_run.sh_refusal()`. If you touch the `start_refusal` docstring, keep its line count.

- [x] **Step 4: Verify**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_platform_run.py agentflow/tests/test_pipeline.py agentflow/tests/test_invariants.py agentflow/tests/test_portability.py --import-mode=prepend -q` → PASS.
Run: `wc -l agentflow/pipeline.py agentflow/state.py` → at most `1347` and `1571`.

Security check: the refusal comes before any run, worktree, branch or claim exists (`start_refusal` is `start`'s first statement, `pipeline.py:199`). `platform_degraded` adds no state field (C4), so no POSIX state output changes.

- [x] **Step 5: Lint and commit**

Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Commit: `Record degraded guarantees on every Windows run and refuse a start without sh`

---

### Task 8: The Windows CI job, the two-process event test and the end-to-end file

**Depends on:** Task 5, Task 6, Task 7

**Files:**
- Modify: `.github/workflows/ci.yml` (new `windows` job)
- Create: `agentflow/tests/test_events.py`, `agentflow/tests/test_windows_e2e.py`
- Modify: `agentflow/tests/test_hardening.py:8,12,15` (move `fcntl`, `pty` and `termios` into the tests that use them; those tests get `pytest.mark.skipif(sys.platform == "win32", reason=…)`)
- Modify only if a selected test needs a reasoned POSIX skip: `agentflow/tests/test_state.py`. That file is over 1,000 lines, so remove as many lines elsewhere in it as you add (for example by joining a split call); `wc -l` stays at most 1515.

**Interfaces:**
- Consumes: everything above. The fixtures `flow_repo`, `pipe` and `begin`/`go` (from `test_pipeline`), `fake`, `run`, the pack-less toy repos under `agentflow/tests/fixtures/repos/`, and `agentflow.flow.main`.

- [ ] **Step 1: Write the tests**

`test_events.py` (every platform):

```python
def test_two_processes_appending_to_one_log_lose_and_interleave_nothing(tmp_path): ...
    # two `python -I -c` children (REPO_ROOT on sys.path), each calling
    # EventLog(tmp_path / "events.jsonl").append("tick", n=i, who=k) for i in range(200), started together.
    # After both exit: 400 lines, each json.loads cleanly, seq values exactly 1..400 with no gap or repeat,
    # and each child's n values in order 0..199
```

`test_windows_e2e.py` (module `pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the native Windows end-to-end run")`):

```python
def test_init_writes_a_pack_on_a_packless_repo(tmp_path): ...
    # a fixtures/repos/ toy repo copied into a git repo; main(["-C", str(repo), "init"]) == 0; .agentflow/config.yaml exists
def test_validate_explain_and_dry_run_on_the_python_pack(pipe, capsys): ...
    # validate == 0 with "0 warnings"; explain feature --module demo == 0; run feature --module demo --dry-run == 0
def test_a_full_fake_agent_run_finishes(pipe): ...
    # begin(pipe), then go() through finish with the fake agent, using the same acts as an existing full-run test in
    # test_pipeline.py; status "done"; the branch has the runner's commits; gates ran; exactly one platform_degraded event
def test_shell_command_uses_git_for_windows_sh(tmp_path): ...
    # platform_compat.shell_command("test -f x")[0][0] ends with "sh.exe"; gates._shell("test -f x", tmp_path, 30)[0] == 1;
    # after creating x, it is 0
```

- [ ] **Step 2: Add the job** to `.github/workflows/ci.yml` after `test`:

```yaml
  # Native Windows (issue #237, experimental): the issue #208 §6 subset and one full fake-agent run. No
  # continue-on-error; a human makes it a required check after merge (D19).
  windows:
    runs-on: windows-latest
    timeout-minutes: 60
    steps:
      - name: Configure git
        run: |
          git config --global core.autocrlf false
          git config --global user.name "ci"
          git config --global user.email "ci@example.com"
          git config --global init.defaultBranch main
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v6
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - name: pytest (Windows subset)
        run: >-
          uv run --no-project --python 3.12 --with pyyaml --with pytest pytest
          agentflow/tests/test_platform_compat.py agentflow/tests/test_platform_windows_rules.py
          agentflow/tests/test_platform_windows_api.py agentflow/tests/test_platform_windows_files.py
          agentflow/tests/test_platform_windows_procs.py agentflow/tests/test_platform_windows_acl.py
          agentflow/tests/test_events.py
          agentflow/tests/test_state.py::test_stalled_lock
          agentflow/tests/test_state.py::test_dead_pid_lock_is_reclaimed
          agentflow/tests/test_state.py::test_release_leaves_a_lock_it_does_not_own
          agentflow/tests/test_state.py::test_a_new_lock_never_exists_without_its_pid
          agentflow/tests/test_state.py::test_threads_racing_for_the_lock_have_one_winner
          agentflow/tests/test_state.py::test_processes_racing_for_the_lock_have_one_winner
          agentflow/tests/test_hardening.py::test_symlinked_runner_log_is_refused
          agentflow/tests/test_hardening.py::test_symlinked_gate_log_is_refused
          agentflow/tests/test_hardening.py::test_symlinked_test_command_log_is_refused
          agentflow/tests/test_hardening.py::test_gate_times_out_and_its_group_is_killed
          agentflow/tests/test_keepawake.py::test_set_thread_execution_state_really_works
          agentflow/tests/test_windows_e2e.py
          --import-mode=prepend -q -rs
```

`core.autocrlf false` comes before the checkout, so fixture files keep LF endings. The repository tracks no symlinks.

- [ ] **Step 3: Verify on POSIX**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_events.py agentflow/tests/test_windows_e2e.py agentflow/tests/test_hardening.py --import-mode=prepend -q -rs`
Expected: `test_events.py` PASSES, the e2e tests are skipped with their reason, and `test_hardening.py` passes as before.
Run: `uv run --no-project --with pyyaml python -c "import yaml; j = yaml.safe_load(open('.github/workflows/ci.yml'))['jobs']['windows']; assert 'continue-on-error' not in str(j); print(j['runs-on'])"` → `windows-latest`.
Check by reading the diff: every `skipif(sys.platform == "win32"` and `skipif(sys.platform != "win32"` this change adds carries a `reason=`.

The `windows` job is the first place the `ctypes` code runs (spec Risks). A red job after the push is fixed in code by ship's CI step, which may not edit `.github/workflows/**`. So the selection above must be right in this commit, and a selected test that turns out to be POSIX-only gets a reasoned skip rather than leaving the selection.

- [ ] **Step 4: Lint and commit**

Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Commit: `Add a native Windows CI job with an end-to-end fake-agent run`

---

### Task 9: Docs, changelog and version

**Depends on:** Task 8

**Files:**
- Modify: `ARCHITECTURES.md` (§5 diagram node `:187`, §5.1 rows `:322-323` plus new rows, §9 table `:702`)
- Modify: `CHANGELOG.md`, `pyproject.toml:7`, `agentflow/pack.py:27`
- Check: `docs/specs/agentflow-issue-208.md:441` (the pointer to this spec is already there, D18)

- [ ] **Step 1: Edit the docs**
  - §5 diagram: `platform["platform_compat.py → platform_posix.py | platform_windows.py<br/>locks, process trees, safe opens"]`.
  - §5.1: the `platform_compat.py` row says it picks `platform_posix` (macOS, Linux) or `platform_windows` (native Windows, experimental), and drops "every call raises one clear 'unsupported' error". Add one row for `platform_windows.py` (the entry; `PlatformUnsupported` only for a missing `sh`), one for the family files (`_files`, `_jobs`, `_procs`, `_acl`, `_api`), one for `platform_windows_rules.py` (pure, `DEGRADED`), and one for `platform_run.py` (`platform_degraded` at run creation, and the `sh` start refusal).
  - §9: one line: "On Windows the safe opens refuse reparse points in every path component, devices and non-disk handles; each degraded guarantee is recorded in the run's `platform_degraded` event."
  - `CHANGELOG.md`, under `## [Unreleased]` → `### Added`: ``- Native Windows backend behind `platform_compat` (experimental): `init`, `validate`, `explain`, `run` and `cancel` work without WSL.``
  - Version: `3.89` → `3.90` in both files (or the next minor past `main`'s). Rename `## [Unreleased]` to `## [3.90] - 2026-12-19` and add an empty `## [Unreleased]` above it.

- [ ] **Step 2: Verify**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_feature_map.py agentflow/tests/test_invariants.py agentflow/tests/test_portability.py --import-mode=prepend -q` → PASS.
Run: `bin/agentflow validate` → `0 warnings`.
Run: `uvx ruff@0.17.4 check .` → `All checks passed!`

- [ ] **Step 3: Commit**: `Document the Windows backend and bump the version to 3.90`

---

## Coverage check (spec → task)

| Spec | Task |
|---|---|
| §1 files, D20 importable everywhere | 2 (rules, entry, facade child test), 3 (`_api` import test), 3–5 |
| §2 facade | 2 (switch), 5 (stub gone) |
| §3 locks, safe opens, folder-relative names, `fsync_dir` | 3 |
| §3 `spawn_options`, `track`, `terminate_tree`/`kill_tree`, `detach_options`, `pid_alive`, `tree_check`, `process_info`, `rss_mb` (D22, D23, D26) | 4 |
| §3 `owner_only`/`make_owner_only` | 5 |
| §3 `hangup_signals`, `shell_command` (D25) | 2 |
| D24 `_why_not` | 6 |
| §4 keep-awake | 6 |
| §5 / C4 `platform_degraded`, `sh` refusal | 7 |
| §6 rule 5, spawn→`track` invariant, stub test | 1, 2 |
| §7 Windows CI, e2e, two-process append, POSIX skips with reasons | 8 |
| §8 docs, changelog, version, 208 pointer | 9 |
| Success: nothing changes on POSIX | every task's gates; 2 (`git diff --quiet` on `platform_posix.py` and the goldens); 7 (`wc -l`) |
