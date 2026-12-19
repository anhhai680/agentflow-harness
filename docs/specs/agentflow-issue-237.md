# Spec: Platform support W2: a native Windows backend behind `platform_compat`, so init, validate and run work on Windows

Status: proposed

**Depends on:** none

Module `issue-237`, from GitHub issue #237. The issue is the design input. It is the second slice (W2) of the
Windows work that `docs/specs/agentflow-issue-208.md` designs and that its W1 (PR #216) started. **The 208 spec stays
the source of truth for everything it settles**: the seam contract C1, the guarantee table of its §5, the CI subset of
its §6, and decisions D1–D17. This spec cites them and records only what W2 adds: the plan-level decisions D18–D25
and the one question left open (idea q1, answer A; D18).

In short:

- On native Windows, `platform_compat` re-exports a real backend (`agentflow/platform_windows*.py`, the stdlib only)
  instead of W1's stub. `init`, `validate`, `explain`, `run` and `cancel` then work without WSL.
- Each Windows mechanism is the one 208 §5 records. Where Windows is weaker than POSIX, the guarantee is rated
  degraded, and every run on Windows says so in one `platform_degraded` event (D1).
- A `windows-latest` CI job runs 208 §6's subset and one full fake-agent run. It has no `continue-on-error`, so a
  red job shows on the PR. A human makes it a required check after merge (idea q2, answer A; D19).
- Nothing changes on macOS or Linux: `platform_posix.py` is untouched, and every call site behaves as before.

## Objective

Today every agentflow command that touches a file, a lock or a child process stops on native Windows with
`PlatformUnsupported: native Windows is not supported yet (issue #208); run agentflow under WSL`. `agentflow init`
fails first (`flow.py:171`: "init stopped on an unexpected PlatformUnsupported").

**Who benefits:** a developer on Windows who wants to run `init`, `validate`, `explain`, `run` and `cancel` without
WSL.

What the code has today (checked at `1dc9fb8e`):

- `agentflow/platform_compat.py:19-60`: `platform_posix` on every platform but `win32`. On `win32`, every C1 name is
  `_unsupported`, which raises `PlatformUnsupported` (an `Exception`, D13). `__all__` is at `:62-67`.
- `agentflow/platform_posix.py` (206 lines) holds the 26 C1 names. Its `__all__` equals the facade's.
- `init` reaches the stub at `init.py:762` (`safeio.write_text` → `safeio.py:50` `open_nofollow`). After that it
  reaches `doctor.py:93-101` (`spawn_options`, `track`, `kill_tree`) and `user_seed.py:129` (`make_owner_only`). With
  `--baseline` it also reaches `init.py:414-417` (`open_nofollow`, `lock`) and the gates' `shell_command`.
  `validate`, `doctor` and `run` reach `events.py` (`lock`, `pid_alive`) and the rest.
- The spawns that end their own tree call `spawn_options()` and then `track(proc)` at once: `agents.py:875/877`,
  `gates.py:246/247`, `graph_parse.py:185/189`, `bug_eval.py:130/132` and `doctor.py:93/96`.
- `cancel` (`run_control._why_not`, `:214-240`) checks, in order: `pid_alive`, `tree_check(pid, runner_pid)` with the
  PID from `runner.lock`, `process_info(pid)`, then the marker test `Path(command[-1]).name in info[1]` and the start
  time.
- `keepawake.inhibitor_argv` (`:33`) knows only `caffeinate` (macOS) and `systemd-inhibit` (Linux).
- `test_invariants.py:382`: `PLATFORM_BACKENDS = frozenset({"platform_posix.py"})` (rule 5). The import-reachability
  rules scan imports with `ast`, so a `win32`-only import in the facade still counts as reached.
- `test_platform_compat.py` is skipped on `win32` as a whole (`:30`), and `test_win32_stub` (`:418`) asserts the stub.
- CI runs only on `ubuntu-latest` (`.github/workflows/ci.yml:18`, `:28`).

## Assumptions

1. The 208 spec's §5, §6, C1 and D1–D17 are settled: W1 was built on them and merged (PR #216), though the 208 status
   line still reads `proposed`. This spec doesn't reopen them. Where a W2 detail
   refines one of them, the decision row says so.
2. `windows-latest` has Git for Windows installed (with `sh.exe`), and `astral-sh/setup-uv` works there.
3. 208's Assumption 2 holds: every `lock` locks a dedicated, empty lock file, so a byte-0 lock blocks no reader.
4. `sys.stdlib_module_names` names `msvcrt`, `ctypes` and `winreg` on every platform, so `test_invariants.py`'s
   "stdlib + `yaml` only" rule accepts them without a change.
5. A named Job Object exists only while a handle to it is open. With `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, a runner
   that dies closes its handle, and the job's processes end with it.

## Design

### 1. The backend files (D20)

Stdlib only (`msvcrt`, `ctypes`, `ctypes.wintypes`, `subprocess`, `os`). Split by family, each file under 500 lines:

```
agentflow/platform_windows.py        → entry: __all__ (== platform_compat.__all__), re-exports the families
agentflow/platform_windows_files.py  → lock/unlock, the safe opens, folder-relative names, fsync_dir
agentflow/platform_windows_procs.py  → spawn/detach options, track, terminate/kill, pid_alive, tree_check,
                                       process_info, rss_mb, hangup_signals, shell_command
agentflow/platform_windows_acl.py    → owner_only, make_owner_only
agentflow/platform_windows_rules.py  → pure rules (no file, clock, process or ctypes call): see D21
```

The plan may merge or split these further (for example a `platform_windows_api.py` that holds the `ctypes`
declarations), as long as each stays under 500 lines and rule 5 lists them all.

**Importable everywhere (idea q3, answer A).** Every `platform_windows*` module imports on macOS and Linux:
`msvcrt`, `ctypes.windll` and `ctypes.WinDLL` are resolved inside the functions that use them, never at import. So
the `__all__` check, rule 5 and the pure-rule tests run on `ubuntu-latest` too. Only the tests that make a real
Windows call are `win32`-only.

### 2. The facade

On `win32`, `platform_compat.py` replaces the stub with `from agentflow.platform_windows import (…)`, listing the C1
names as the POSIX branch does. `PlatformUnsupported` stays a C1 name, defined in `platform_windows.py` like in
`platform_posix.py`, because callers catch it (`user_seed.SEED_ERRORS`). The `UNSUPPORTED` WSL message and
`_unsupported` go. The facade docstring names the Windows backend.

### 3. Mechanisms

208 §5 is the table. W2 settles these details:

- **`lock` / `unlock`.** `target` is an fd or has `fileno()`. `os.lseek(fd, 0, SEEK_SET)`, then `msvcrt.locking` on
  one byte. `blocking=True` loops on `LK_NBLCK` with a short sleep and no time limit (`LK_LOCK` gives up after 10 s).
  With `blocking=False`, the "held by another" failure (`EACCES` or `EDEADLOCK` from `LK_NBLCK`) is raised as
  `BlockingIOError(errno.EAGAIN, …)`, and any other `OSError` keeps its own `errno`. `unlock` is `LK_UNLCK` after the
  same seek. Closing the fd releases the lock (C1).
- **`spawn_options` / `track`.** `spawn_options()` returns `{"creationflags": CREATE_SUSPENDED |
  CREATE_NEW_PROCESS_GROUP}`. `track(proc)` creates the named job (the name is Q1), sets
  `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, assigns the process, then resumes its main thread (D15). `Popen` closes the
  thread handle, so `track` finds the thread by a `CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD)` walk for the child's
  PID. The backend keeps the job handle, keyed by the child's PID, until `kill_tree` or until the process is reaped.
  If any step of `track` fails, it terminates the suspended child and raises `OSError`. A suspended child is never
  left behind (D22).
- **`terminate_tree` / `kill_tree`.** `terminate_tree` sends `CTRL_BREAK_EVENT` to the group (`os.kill(pid,
  signal.CTRL_BREAK_EVENT)`, allowed in a backend by rule 5). When the runner has no console (a detached runner),
  the event can't be delivered. Then `terminate_tree` does nothing more, and the caller's `kill_tree` after its grace
  ends the tree (D23). `kill_tree` is `TerminateJobObject` on the job this process holds, or on the job opened by
  name (for `cancel`, D14). `ProcessLookupError` when no such job or process exists, as C1 requires.
- **`detach_options`.** `{"creationflags": CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS}`, with no job.
- **`pid_alive`.** `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)`: "no such process" is False, access denied is
  True, and otherwise `GetExitCodeProcess` gives `STILL_ACTIVE`. Never `os.kill(pid, 0)`.
- **`tree_check`.** The three reason texts of C1, unchanged and in the same order. `REASON_GONE` when the process
  can't be opened. `REASON_OUR_GROUP` when `pid` is this process or `runner_pid`, or shares a job with this process.
  `REASON_NOT_LEADER` when `pid`'s named job can't be opened or `IsProcessInJob` says `pid` isn't in it. Otherwise
  None.
- **`process_info` (D24).** On Windows it returns `(start time from GetProcessTimes, None)`: the command line isn't
  read (D16). C1's return type widens to `tuple[float, str | None] | None`, where a `None` command means "this platform
  can't read command lines". `run_control._why_not` skips the marker test only when the command is `None`. On POSIX
  `ps` always gives a string, so nothing changes there. On Windows, identity is job membership (`tree_check`) plus the
  start time (D16).
- **`rss_mb`.** `GetProcessMemoryInfo` (`WorkingSetSize`), with "`pid` is in the tree `group` leads" tested by job
  membership instead of the group. None on any failure. It never raises.
- **The safe opens (`open_nofollow`, `open_dir_nofollow`, `open_nonblock`, `open_in`, `open_dir_in`, `stat_in`).**
  The path is made absolute. A device path (`\\.\…`, `\\?\` with a device, or a reserved DOS name such as `NUL`,
  `CON` or `COM1` in any component) is refused by name, before any open (D21). Then each component is opened with
  `CreateFileW(…, FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS)`, and any component whose handle has
  `FILE_ATTRIBUTE_REPARSE_POINT` is refused. The last handle must be `FILE_TYPE_DISK`. The `os.O_*` flags translate
  to a creation disposition and access (`O_CREAT|O_EXCL` → `CREATE_NEW`, `O_TRUNC`, `O_APPEND`), and the handle
  becomes an fd with `msvcrt.open_osfhandle`. Errors keep the POSIX contract: a reparse point is
  `OSError(errno.ELOOP)` (so `safeio` still raises `SymlinkRefused`), a component that isn't a folder is `ENOTDIR`,
  a device or a non-disk handle is `OSError(errno.ENXIO)`, missing is `FileNotFoundError` and existing with
  `O_EXCL` is `FileExistsError`. `nonblock` is accepted and has no other effect: no FIFO can be opened. `open_nonblock`
  follows reparse points, as POSIX follows symlinks, but still refuses devices and non-disk handles.
- **Folder-relative names (`create_new_in`, `unlink_in`, `open_in`, `open_dir_in`, `stat_in`, `replace_in`).**
  Windows has no `dir_fd`. The backend gets the held folder's path from its handle (`GetFinalPathNameByHandleW`),
  joins `name`, and acts by full path with the reparse-point refusals above. The folder stays open while it does.
  Rated degraded (D11, D17): a parent swapped for a junction between the check and the act is the residual risk.
- **`fsync_dir`.** A no-op. Rated degraded.
- **`owner_only` / `make_owner_only`.** `GetNamedSecurityInfoW(path)` reads the owner SID and the DACL.
  `owner_only` is True only when the owner is the current user's SID (from the process token) and every allow ACE
  that grants read goes to the owner, SYSTEM (`S-1-5-18`) or Administrators (`S-1-5-32-544`). A null DACL is False.
  The decision over the parsed ACE list is a pure rule (D21). `make_owner_only` sets a protected DACL (no inherited
  ACEs) with one full-control ACE for the owner. A folder's ACE also carries container and object inheritance. `info`
  is unused on Windows.
- **`hangup_signals`.** `()`. Rated degraded.
- **`shell_command` (D25).** `([sh, "-c", command], False)`. `sh` is `<git root>\usr\bin\sh.exe`, else
  `<git root>\bin\sh.exe`, where `<git root>` is the parent of the folder that holds `git.exe` (`shutil.which("git")`,
  then up one level from `cmd\` or `bin\`). The lookup is done once per process and cached. With no `sh`, it raises
  `PlatformUnsupported("no sh.exe found next to git; install Git for Windows")`. It is not an `OSError`, so no gate
  treats it as a gate failure and starts the fix loop.

### 4. Keep-awake (D9)

`keepawake.holding()` gets a `win32` branch: `SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)` on entry,
`SetThreadExecutionState(ES_CONTINUOUS)` in `finally`, both on the runner's thread. A failed call never fails a run,
and `AGENTFLOW_NO_KEEPAWAKE` still turns it off. `describe("win32")` returns `"SetThreadExecutionState"` so `doctor`
can name it. `inhibitor_argv` stays as it is: Windows has no inhibitor process.

### 5. Never silent: `platform_degraded` (D1)

On `win32`, every run appends exactly one `platform_degraded` event when it starts, before its first step:

```json
{"kind": "platform_degraded", "guarantees": {"create_new_in": "degraded", "unlink_in": "degraded", "open_in": "degraded",
 "open_dir_in": "degraded", "stat_in": "degraded", "replace_in": "degraded", "fsync_dir": "degraded",
 "tree_check": "degraded", "process_info": "degraded", "hangup_signals": "degraded"}}
```

The keys are the C1 names that 208 §5, D11, D16 and D17 rate degraded. The list is the tuple `DEGRADED` in
`platform_windows_rules.py`. W3's `doctor` report reads the same tuple. On POSIX no event is appended. A run that is
resumed doesn't append it again (one per run). Where the run-start code appends it is the plan's choice, under the
size rule (`pipeline.py`, `agents.py` and `gates.py` are already over 1,000 lines and must not grow).

The same run-start code refuses a run on `win32` when `shell_command`'s `sh` lookup finds nothing (D3, D25). The run
stops before its first step and shows the message from section 3.

### 6. Rule 5 and the stub test

- `PLATFORM_BACKENDS` lists every `platform_windows*.py` file. The "fires on each form" and "doesn't fire on
  lookalikes" tests keep passing.
- A new invariant: in engine code, every `Popen`/`spawn` call that passes `**platform_compat.spawn_options()` is
  followed in the same function by `platform_compat.track(...)`. On Windows a missing `track` leaves a child
  suspended forever (D22).
- `test_win32_stub` goes. Tests of the real backend replace it (Testing strategy).

### 7. Windows CI (208 §6, D7, D19)

A `windows` job in `.github/workflows/ci.yml`: `runs-on: windows-latest`, Python 3.12, `astral-sh/setup-uv`, the same
git identity step as `test`, and no `continue-on-error`. It runs:

1. `pytest` on `test_platform_compat.py` (with the new Windows tests), the run-lock and event-log lock tests (208 §6
   says `test_events.py`, which doesn't exist: they live in `test_state.py`, for example
   `test_processes_racing_for_the_lock_have_one_winner` at `:860`; the plan names the exact selection), the
   process-tree tests, `test_hardening.py`'s safeio cases and the new end-to-end test file (below), with
   `--import-mode=prepend -q`.
2. The end-to-end file (`agentflow/tests/test_windows_e2e.py`, `win32`-only, the plan names it) covers `init` on a
   pack-less toy repo from `fixtures/repos/`, `validate` (0 warnings), `explain feature --module <id>` and `run
   feature … --dry-run` on the `python` fixture pack, and one full fake-agent run (`AGENTFLOW_FAKE_SCRIPT`): event
   append, run lock, gates, commit and `finish`.

On Windows the CLI is run as `uv run agentflow/flow.py` (no `bin/agentflow` shim, D9). Each test in those files that
only makes sense on POSIX gets `pytest.mark.skipif(sys.platform == "win32", reason=…)`, with a reason. The module-wide
skip at `test_platform_compat.py:30` is replaced by per-test marks. A human adds the job to the branch-protection
required checks after the PR merges (D19).

### 8. Docs, changelog and version

- `ARCHITECTURES.md` §5 and §5.1 name the Windows backend files and the facade's choice. §9 gets one line: on Windows
  the safe opens refuse reparse points and non-disk handles, and degraded guarantees are reported in
  `platform_degraded`.
- `docs/specs/agentflow-issue-208.md`: one line under "Success criteria (W2 and W3)" pointing here (D18).
- `CHANGELOG.md` `Added`: "native Windows backend behind `platform_compat` (experimental): `init`, `validate`,
  `explain`, `run` and `cancel` work without WSL". The version is bumped in `pyproject.toml` and
  `pack.ENGINE_VERSION`.
- No config key (D3), so no Settings field and no playbook §14 line. The feature map, playbook §12/§13, `SETUP.md`
  and `doctor`'s report are W3 (#238).

## Contracts

### Contracts this module provides

- **C1 (208), unchanged names.** `platform_windows.__all__ == platform_compat.__all__ == platform_posix.__all__`,
  the same 26 names in the same order. No name is added. Each Windows function raises the error types and `errno`
  values section 3 gives, never catches what a call site catches, and validates nothing.
- **C1 refinement (D24).** `process_info(pid) -> tuple[float, str | None] | None`. The command is `None` only on a
  platform that can't read it (Windows). `run_control._why_not` skips the marker test then. POSIX always returns a
  string.
- **C4: the `platform_degraded` event.** Kind `platform_degraded`, body `{"guarantees": {<C1 name>: "degraded",
  …}}`, exactly once per run on `win32`, before the run's first step, never on POSIX. The keys are
  `platform_windows_rules.DEGRADED`.
- **C5: `platform_windows_rules`** (pure, every platform). It exports `DEGRADED` (tuple of C1 names),
  `refused_device(path: str) -> bool`, `owner_only_aces(owner_sid: str, user_sid: str, aces: list[tuple[str, str,
  int]]) -> bool` (each ACE is type, SID, access mask), `sh_candidates(git_exe: str) -> list[str]` and
  `open_disposition(flags: int) -> tuple[int, int]`. The plan may rename them. They read no file, clock or process.
- **C2 (208), extended.** `PLATFORM_BACKENDS` lists `platform_posix.py` and every `platform_windows*.py`.

### Contracts this module needs

- The stdlib only: `msvcrt`, `ctypes` (`kernel32`, `advapi32`, `psapi` through `ctypes.WinDLL`), `subprocess`, `os`,
  `signal`, `errno`, `shutil`, `stat`.
- C1's call sites as they are, except `run_control._why_not`'s marker test (D24).
- `events.EventLog` to append `platform_degraded`.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_platform_compat.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_control_cmds.py agentflow/tests/test_state.py agentflow/tests/test_hardening.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate                     # must print "0 warnings"
```

## Project structure

```
agentflow/platform_windows*.py              → the Windows backend (new, section 1)
agentflow/platform_compat.py                → win32 branch imports platform_windows; stub removed
agentflow/keepawake.py                      → win32 SetThreadExecutionState branch
agentflow/run_control.py                    → marker test skipped for a None command (D24)
<run-start module, plan's choice>           → platform_degraded event and the sh refusal (section 5)
agentflow/tests/test_platform_compat.py     → per-test POSIX skips; Windows backend tests; stub test removed
agentflow/tests/test_platform_windows_rules.py → pure rules, every platform (new)
agentflow/tests/test_windows_e2e.py         → win32-only end-to-end (new)
agentflow/tests/test_invariants.py          → PLATFORM_BACKENDS; spawn_options→track rule
.github/workflows/ci.yml                    → the windows job
ARCHITECTURES.md, CHANGELOG.md, pyproject.toml, agentflow/pack.py, docs/specs/agentflow-issue-208.md
```

`platform_posix.py` doesn't change. No file over 1,000 lines grows.

## Testing strategy

- **Every platform (`ubuntu-latest` and `windows-latest`):**
  - `platform_windows.__all__ == platform_compat.__all__ == platform_posix.__all__`, and every `platform_windows*`
    module imports on POSIX without touching `msvcrt` or `windll`.
  - `test_platform_windows_rules.py`: `DEGRADED` equals the list in section 5. `refused_device` refuses `\\.\pipe\x`,
    `NUL`, `con.txt`, `C:\a\COM1\b`, and accepts `C:\a\console.txt`. `owner_only_aces` is True for owner-only and
    owner+SYSTEM+Administrators, and False for a read grant to another SID, for `Everyone` (`S-1-1-0`), for
    `Users` (`S-1-5-32-545`) and for an owner that isn't the user. `sh_candidates` gives `usr\bin\sh.exe` before
    `bin\sh.exe` for `…\Git\cmd\git.exe` and `…\Git\bin\git.exe`. `open_disposition` maps each flag set C1 allows.
  - `run_control._why_not` with a faked `process_info` returning `(start, None)` skips the marker test and still
    refuses a reused PID by start time. With a string, its behaviour is unchanged.
  - Rule 5 passes with the new backend list, fires on each form and skips each backend file. The
    `spawn_options`→`track` rule passes on the engine and fires on a sample without `track`.
  - Two processes that append to one `events.jsonl` lose and interleave no events (it runs on both platforms in CI).
- **`win32` only:**
  - `lock`: a second process gets `BlockingIOError` with `blocking=False`, and gets the lock after `unlock` or after
    the holder closes its fd. A blocking lock waits past 10 s.
  - `spawn_options` + `track` + `kill_tree`: a child and its grandchild both end. `terminate_tree` then `kill_tree`
    after a grace ends a child that ignores `CTRL_BREAK`. A gate timeout ends the gate's children. `cancel` from a
    second process ends an agent tree through the named job.
  - `pid_alive`: True for this process, False for a reaped child's PID. `detach_options`: the child survives the
    parent's `kill_tree`.
  - `tree_check`: each reason text, and None for a tracked leader. `process_info` gives a start time and `None`.
  - Safe opens: a symlink and a junction in the last component and in a parent are refused (`ELOOP`, and `safeio`
    raises `SymlinkRefused`). `NUL` and a named pipe are refused (`ENXIO`). `create_new_in` refuses an existing name.
    Creating a symlink needs Developer Mode or admin, so the symlink cases skip with a reason when it can't be made.
    Junctions need no privilege and always run.
  - `owner_only`: False after a test grants `Users` read. `make_owner_only` leaves a protected owner-only DACL, and
    `owner_only` is then True.
  - `shell_command` gives Git for Windows' `sh`, and a gate command `test -f x` runs through it.
  - `keepawake.holding()` calls `SetThreadExecutionState` on entry and clears it on exit.
  - The end-to-end file (section 7), including one `platform_degraded` event per run.
- **Unchanged on POSIX:** the full suite passes on `ubuntu-latest`, the golden `fixtures/explain/*.txt` are
  byte-identical, `validate` prints "0 warnings", and `test_portability.py` passes.

## Boundaries

- **Always:** the stdlib only. Engine modules call only `platform_compat`. Keep C1's names, errors and `errno`
  values. Rate every weaker substitute degraded and list it in `DEGRADED`. Plan and review with
  `security-and-hardening` and the `security-auditor` agent (`safeio.py`, `agents.py` and `guards.py` behave
  differently on Windows). Run lint and the touched tests. Bump the version and add the changelog line.
- **Ask first:** any POSIX behaviour change; adding a C1 name; adding a config key (D3); changing what a run refuses
  (D1); weakening a refusal on Windows; marking Windows as more than experimental (D8).
- **Never:** change `platform_posix.py` or the golden `explain` files; add a third-party import (`pywin32`,
  `portalocker`, `psutil`); read a process's command line through WMI/CIM or its PEB (D16); use `os.kill(pid, 0)`
  on Windows; degrade a guarantee silently; add a `noqa`, `type: ignore` or `pragma: no cover`; grow a file that is
  already over 1,000 lines; resolve `msvcrt` or `windll` at import.

## Success criteria

- [ ] On native Windows (Python 3.12, `uv`, Git for Windows), `agentflow init` on a pack-less repository writes
      `.agentflow/config.yaml` and exits 0, with no `PlatformUnsupported`.
- [ ] On native Windows, `validate`, `explain feature --module <id>` and `run feature … --dry-run` succeed on the
      `python` fixture pack.
- [ ] A full fake-agent run completes on Windows: event append, run lock, gates, commit and `finish`.
- [ ] Two processes appending to one `events.jsonl` never interleave or lose events, on both platforms.
- [ ] `cancel` and a gate timeout end the agent or gate and all of its children on Windows.
- [ ] On Windows, opening a run file through a symlink or junction in any path component is refused, and so is
      opening a named pipe or a device.
- [ ] On Windows, a credential file whose DACL grants read to another user is refused.
- [ ] Every run on Windows records one `platform_degraded` event that names the degraded guarantees.
- [ ] `platform_windows.__all__ == platform_compat.__all__ == platform_posix.__all__`, checked on both platforms.
- [ ] The `windows` CI job passes, and every POSIX-only skip carries a reason.
- [ ] On macOS and Linux nothing changes: the full suite passes on `ubuntu-latest`, the golden `explain` files are
      byte-identical, `validate` prints "0 warnings", and `uvx ruff@0.17.4 check .` passes.
- [ ] `ARCHITECTURES.md`, `CHANGELOG.md` and the version are updated, and the 208 spec points here.

## Out of scope (deferred)

- `doctor`'s guarantee report, the "experimental" label in `doctor`, and the Windows docs (playbook §12 and §13,
  `SETUP.md`, the feature map, `docs/specs/agentflow-issue-163.md:491`): W3, #238.
- The full suite on `windows-latest`, which would lift the experimental label (D7, D8).
- A Windows Credential Manager `keychain` source (D5), a `bin/agentflow.cmd` shim, installers or MSI (D9).
- Making packs' gate commands portable (each pack author's job), and the graph worker beyond what its pinned wheels
  support.
- Making the job a required check in branch protection (a human, after merge; D19).

## Risks

- **No local proof.** None of the `ctypes` code runs on macOS or Linux. The `windows` job is its first real test, so
  the PR may need several CI rounds. The pure rules (C5) keep the logic testable on every platform.
- **`STILL_ACTIVE` is 259.** A process that exited with code 259 reads as alive in `pid_alive`. The run lock's
  reclaim then waits for a human instead of reclaiming. That is the safe direction, but the plan may add a
  `WaitForSingleObject(handle, 0)` check (it needs `SYNCHRONIZE` access) if it keeps the decision's mechanism.
- **Lock release on close.** Windows releases a byte-range lock when the handle closes, but not always at once. The
  blocking loop absorbs a short delay.
- **Named-pipe open side effects.** Opening a pipe client connects to its server. So devices and pipes are refused
  by name before any open (D21), and the `FILE_TYPE_DISK` check on the handle is the second line.
- **`CTRL_BREAK_EVENT` without a console.** A detached runner has no console, so a graceful stop can't be delivered.
  `kill_tree` after the grace still ends the tree (D23).

## Decisions

D1–D17 are in `docs/specs/agentflow-issue-208.md#Decisions` and hold here unchanged.

| # | Decision |
|---|---|
| D18 | W2's spec is this file, `docs/specs/agentflow-issue-237.md`. It cites 208 §5, §6 and D1–D17 as settled and records only W2's own decisions. 208 gets one pointer line under "Success criteria (W2 and W3)". Follows the D10 precedent. (idea q1, answer A) |
| D19 | The run adds a `windows` job to `.github/workflows/ci.yml` with no `continue-on-error`, so the PR shows red until it passes. A human adds it to the branch-protection required checks after the PR merges, which is what "required" in D7 means. (idea q2, answer A) |
| D20 | Every `platform_windows*` module imports on every platform: `msvcrt` and `ctypes.windll` are resolved only when a function is called. The pure rules sit in `platform_windows_rules.py`, tested on every platform. Only real Windows calls are `win32`-only tests. (idea q3, answer A) |
| D21 | Pure rules, after the engine's mixin-plus-rule-module convention: the degraded list, the device-name refusal, the owner-only ACE decision, the `sh` candidates and the open-flag translation live in `platform_windows_rules.py`, which reads no file, clock or process. Devices and pipes are refused by name before any open, and again by `FILE_TYPE_DISK` on the handle (refines D2: opening a pipe has side effects). Derived from D20 and CLAUDE.md's convention. |
| D22 | `track` never leaves a suspended child: on any failure it terminates the child and raises `OSError`. An invariant test checks that every engine `spawn_options()` spawn is followed by `track` in the same function. Derived from D15. |
| D23 | `terminate_tree` is a best-effort `CTRL_BREAK_EVENT`: when it can't be delivered (no console), it does nothing more, and the caller's `kill_tree` after its grace ends the tree. Termination stays full because `kill_tree` is `TerminateJobObject`. Derived from D4. |
| D24 | C1's `process_info` returns `tuple[float, str \| None] \| None`. Windows gives `None` as the command, because it doesn't read the command line (D16). `run_control._why_not` skips the marker test only for a `None` command, so identity on Windows is job membership plus the start time. POSIX always returns a string, so nothing changes there. This is the one call-site change W2 makes. Derived from D16. |
| D25 | `shell_command` on Windows returns `([sh, "-c", command], False)` with Git for Windows' `sh` (`usr\bin\sh.exe`, then `bin\sh.exe`, beside `git`'s root), cached per process. With no `sh` it raises `PlatformUnsupported` with an install hint (not an `OSError`, so no gate's fix loop starts). The run-start code refuses a run on `win32` with that message before its first step. Derived from D3 and D13. |

## Open Questions

- **Q1 — What names the job, given that no seam call carries a run id?** D14 names each job
  `Local\agentflow-<run>-<pid>`, so that `cancel` (a separate process) can open it by name. But C1's
  `spawn_options()`, `track(proc)`, `terminate_tree(pid)`, `kill_tree(pid)`, `rss_mb(pid, group, …)` and
  `tree_check(pid, runner_pid)` carry no run id. The runner process has no `AGENTFLOW_RUN` in its own environment (it
  sets it only for agents, `agents.py:799`, and `flow.py:870` treats it as "inside a run"). `doctor`'s probe and the
  graph worker spawn outside any run. Options:
  - **A (recommended):** name the job by the tree's leader PID only, `Local\agentflow-<leader pid>`. Every C1 call
    that ends or checks a tree already has that PID, so no signature or call site changes. PID reuse is caught by
    `cancel`'s start-time check (D16). If the name already exists when `track` creates the job (`ERROR_ALREADY_EXISTS`),
    `track` fails the spawn under D22 rather than share a job. This amends D14's name, not its mechanism.
  - **B:** keep `<run>` in the name and add an optional `run: str | None = None` keyword to `spawn_options`,
    `terminate_tree`, `kill_tree`, `tree_check` and `rss_mb` in every backend (POSIX ignores it). This changes C1's
    signatures, `platform_posix.py` and the call sites in `agents.py` and `gates.py`, both already over 1,000 lines.
  - **C:** use `Local\agentflow-<spawning process pid>-<leader pid>`. `cancel` gets the spawning PID from
    `runner.lock` (as it does for `tree_check`), and the backend remembers it per PID for the `kill_tree` that
    follows. Call order then carries hidden state between seam calls.

  Evidence: `docs/specs/agentflow-issue-208.md#Decisions` (D14), C1 "Names (W1)", `agentflow/platform_posix.py:53-133`,
  `agentflow/run_control.py:214-296`.

## Next step

Grill the open question, then a human approves this spec (`Status: proposed` → `approved`). Then `writing-plans` for
W2. W2 touches `safeio.py`'s behaviour, `agents.py`'s spawns and `guards.py`'s environment on Windows, so the plan
adds `security-and-hardening`, and the review uses the `security-auditor` agent.
