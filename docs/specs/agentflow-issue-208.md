# Spec: Platform support: run agentflow natively on Windows behind a POSIX/Windows compat seam — V1

Status: proposed

**Depends on:** none

Module `issue-208`, from GitHub issue #208 ("Platform support: run agentflow natively on Windows behind a POSIX/Windows
compat seam"). The issue is the design input. This spec writes it down as the module's contract, adds what the code
shows, and records the nine answers to the run's idea questions (the run's `questions.md`, each answered A: D1–D9).
It is the Windows proposal the issue asks for (`docs/specs/agentflow-windows-proposal.md` in the issue's wording; D10).

In short:

- The work ships in three slices (D6). **This module builds W1 only**: a platform seam
  (`agentflow/platform_compat.py`) with the POSIX backend (`agentflow/platform_posix.py`) moved from the current code
  as is. Every inline POSIX call goes through the seam, and an invariant test keeps it that way. Nothing changes on
  macOS or Linux. On native Windows the engine then imports cleanly, and any seam call fails with one clear message
  instead of `ModuleNotFoundError: No module named 'fcntl'`.
- **W2** (a later backlog item, depends on W1) adds the Windows backend, the stdlib only (`msvcrt`, `ctypes`). It also
  adds the `platform_degraded` audit event and a required `windows-latest` CI job.
- **W3** (a later backlog item, depends on W2) adds the `doctor` guarantee report and the docs, labelled experimental.
- Where Windows can't match a POSIX guarantee, the rule depends on what the guarantee protects (D1). If it guards
  repository bytes and has no substitute, the run is refused. Any other gap is a degraded guarantee: `doctor` warns,
  and the run records a `platform_degraded` event. A gap is never silent.

## Objective

agentflow runs only on macOS and Linux (WSL included). On native Windows, starting a run fails at once with
`ModuleNotFoundError: No module named 'fcntl'`. That is not one stray import. The engine's safety guarantees (advisory
file locks, process-group kill, symlink- and FIFO-safe opens, owner-only credential files) call POSIX kernel APIs
directly in about 30 modules, and there is no platform seam. `docs/specs/agentflow-issue-163.md:491` records it: "the
engine's platforms are macOS and Linux". CI runs only on `ubuntu-latest` (`.github/workflows/ci.yml:18`, `:28`).

**Who benefits:** a developer on Windows who wants `agentflow run` end to end without WSL. W1 benefits maintainers too:
platform code then lives in one place, so a POSIX safety rule can't be bypassed by an inline call that a reviewer
missed.

What the code has today (checked at `0f90949c`):

- **File locks (`fcntl.flock`)** in 18 engine modules: `events.py:94`/`:101` (the event-log lock) and `:252`/`:259`
  (run-lock reclaim), `slots.py:145`, `gates.py:522`, `governor.py:473`, `module_queue.py:1054`, `claim_sync.py:232`,
  `pr_sync_run.py:60`, `worktree_cleanup_run.py:224`, `graph_refresh_run.py:99`, `integrations_run.py:329`,
  `ask_run.py:45`, `backlog_import.py:323`, `finished.py:91`, `graph_build.py:190`, `graph_links.py:449`,
  `init.py:416`, `retro.py:1102` and `run_cap.py:127`. Each one locks a file that serves only as a lock. Some calls
  pass a file object and some an fd. Some block, others use `LOCK_NB` and catch `BlockingIOError`/`OSError`.
  `events` is imported by 33 modules, so the whole engine fails to import on Windows. `flow.py` imports lazily, so
  `--help` still works.
- **Process groups:** `start_new_session=True` at `agents.py:942`, `gates.py:247`, `bug_eval.py:132`,
  `doctor.py:94`, `graph_parse.py:194`, `graph_refresh_run.py:390`, `module_queue.py:1124`/`:1285`,
  `run_control.py:509` and `keepawake.py:60`. `os.killpg` at `agents.py:813` (TERM, then KILL), `gates.py:157`,
  `bug_eval.py:120`, `doctor.py:101`, `graph_parse.py:218` (KILL) and `run_control.py:317` (TERM, then KILL). Only
  TERM and KILL are ever sent to a group. `cancel` checks a PID before signalling it (`run_control._why_not`,
  `:233`). The checks are `os.getsid`, `os.getpgid` and `os.getpgrp`, the runner's group from `runner.lock`
  (`_runner_group`, `:226`) and `ps -ww -o lstart= -o command=` (`_ps`, `:207`). Five of the
  `start_new_session=True` spawns end their tree through the runner (`agents.py`, `gates.py`, `bug_eval.py`,
  `doctor.py`, `graph_parse.py`). The other five start a process that the runner never ends as a tree and that may
  outlive it: the detached runner (`run_control.py:509`), the background `pr_sync` pass and the `run --detach` call
  (`module_queue.py:1124`, `:1285`), the background graph refresh (`graph_refresh_run.py:390`) and the keep-awake
  inhibitor (`keepawake.py:60`, ended with `proc.terminate()`).
- **Liveness probes:** `os.kill(pid, 0)` at `events.py:196`, `run_control.py:199`, `views.py:78` and
  `gate_registry.py:84`. Each one treats `ProcessLookupError` as "gone" and `PermissionError` as "alive"
  (`gate_registry` treats any other `OSError` as alive too). On Windows `os.kill(pid, 0)` doesn't probe:
  signal 0 is `CTRL_C_EVENT`, which it sends to the console process group `pid`.
- **Hangup:** `signal.SIGHUP` at `flow.py:636` (redirects a foreground runner's output), `init.py:388` and
  `retro.py:1119` (raise `KeyboardInterrupt`).
- **Symlink and FIFO-safe opens:** `os.O_NOFOLLOW`, `os.O_NONBLOCK` and `os.O_DIRECTORY`, written directly or
  through `getattr(os, "O_…", 0)`, in `safeio.py:48`/`:82`/`:88` (with `dir_fd=` at `:88`/`:94`), `slots.py:143`,
  `gates.py:517`, `graph_refresh_run.py:87`, `graph_build.py:183`, `graph_links.py:442`/`:477`/`:575`,
  `graph_store.py:302`/`:407`, `graph_workspace.py:103`, `run_cap.py:62`, `claim_sync.py:230`,
  `backlog_import.py:321`, `init.py:414`, `integrations_run.py:219`, `gitops.py:425`/`:1662`, `sources.py:421`,
  `route_lane.py:257`, `run_env.py:191`, `config_edit.py:1265`, `run_files.py:40` and `views.py:870`. The `O_DIRECTORY`
  uses in `graph_links.py:575` and `graph_store.py:407` fsync a directory.
- **Folder-relative rewrite in `pack_fix.py`** (`validate --fix`): `os.open(..., dir_fd=)` at `:475`/`:480`,
  `os.stat(dir_fd=)` at `:496`, `os.unlink(dir_fd=)` at `:502`/`:517`/`:522`, a temp file created with `dir_fd` at
  `:505`, `os.replace(src_dir_fd=, dst_dir_fd=)` at `:519`, `_read` (`:315`) with `O_NONBLOCK` and `O_NOFOLLOW` (these
  are the safe opens of this list too), and the
  module-level `_DIR = O_RDONLY | O_DIRECTORY | O_NOFOLLOW` (`:464`), which raises `AttributeError` on import on
  Windows. `config_validate_steps.py:12` imports it, so `validate` reaches it. D17 routes all of it through the seam.
- **Owner-only credential files:** `st_uid != os.getuid()` and `S_IMODE != 0o600` at `github_auth.py:234`,
  `ghe_auth.py:241` and `ado_auth.py:251`. Writes use `chmod(0o700)` on the folder and `0o600` on the file
  (`ghe_auth.py:338`, `ado_auth.py:444`).
- **External tools:** `ps -o rss=,pgid=` (`graph_parse.rss_mb`, `:88`). `shell=True` gate and condition commands
  (`gates.py:246`, `conditions.py:390`). `core.hooksPath=/dev/null` (`guards.py:34`, `gitops.py:769`), while
  `init.py:544` already uses `os.devnull`. `keepawake.py:33` knows only `caffeinate` and `systemd-inhibit`.
  `bin/agentflow` is a `#!/bin/sh` script.
- No golden `explain` file and no engine default or prompt contains `hooksPath`, `/dev/null` or `start_new_session`.
  W1 can't change them.

## Assumptions

1. On POSIX, `os.devnull == "/dev/null"`. So switching `guards.HARDENED` and `gitops.py:769` to `os.devnull` leaves
   their argv byte-identical.
2. Every `flock` in the engine locks a dedicated lock file that holds no data (checked at each call site above). So
   W2's mandatory Windows byte-range lock on byte 0 never blocks a reader of real data.
3. The engine sends only SIGTERM and SIGKILL to process groups (checked by grep). The seam needs no general
   "send any signal to a group".
4. The knowledge-graph worker (`graph_worker.py`) runs as a separate `uv` script and makes none of these calls. Its
   parent side (`graph_parse.py`) does, so W1 moves those calls.
5. Tests that patch these names where they live today (`module.fcntl.flock`, `module.os.killpg`, `run_control._ps`,
   `graph_parse.rss_mb`, …) are in the 19 test files that name them. W1 retargets them to the seam. The plan lists
   each one.

## Design

### 1. The seam: `platform_compat.py` (new, facade)

`agentflow/platform_compat.py` chooses a backend once, at import:

- `sys.platform != "win32"`: `from agentflow.platform_posix import *` (the names in C1).
- `sys.platform == "win32"`: in **W1**, an in-file stub. Every C1 function raises `PlatformUnsupported`, an `Exception` outside the
  `OSError` family (D13), whose message is "native Windows is not supported yet (issue #208); run agentflow under WSL". Importing the facade
  never raises, so `flow.py --help` and importing `events` both work on Windows. In **W2**, the stub is replaced by
  `from agentflow.platform_windows import *`.

The facade holds no logic beyond that choice. It is reached from `flow.py` through `events`, so
`test_invariants.py`'s "every module is reached" rule holds. Engine modules call only `platform_compat`, never a
backend directly.

### 2. The POSIX backend: `platform_posix.py` (new, W1)

The current code, **moved as is**: the same flags, modes, exceptions, timeouts and reason texts. Each family stays
small. If the file would pass 500 lines, the plan splits it by family (`platform_posix_files.py`, …) behind the same
facade.

### 3. Call sites (W1)

Every site listed under Objective calls the seam instead. For example:

```python
# events.py, before
self._fd = os.open(self._lock_path, os.O_CREAT | os.O_RDWR, 0o644)
fcntl.flock(self._fd, fcntl.LOCK_EX)
# after
self._fd = os.open(self._lock_path, os.O_CREAT | os.O_RDWR, 0o644)
platform_compat.lock(self._fd)
```

```python
# gates.py, before
proc = subprocess.Popen(command, shell=True, cwd=cwd, ..., start_new_session=True)
# after
args, shell = platform_compat.shell_command(command)
proc = subprocess.Popen(args, shell=shell, cwd=cwd, ..., **platform_compat.spawn_options())
platform_compat.track(proc)
```

A spawn whose tree the runner ends (agent, gate, bug evaluation, `doctor` probe, graph worker) uses
`spawn_options()` and `track()`. A spawn the runner never ends as a tree (the five detached spawns under Objective)
uses `detach_options()`, so W2 never puts it in a Job Object that would end it with its parent.

`keepawake.py` stays the keep-awake module (it is already a seam of its own, with a `platform` argument for tests).
Its spawn goes through `spawn_options()`, and W2 adds its Windows branch there (D9). The keychain lookups
(`github_auth._platform` and its copies) don't change. They already report "no supported keychain" on an unknown
platform (D5).

### 4. Enforcing the seam (W1, `test_invariants.py`)

A new AST rule (rule 5) fails for any engine module other than `platform_posix.py` (and, from W2,
`platform_windows.py`) that contains any of these:

- `import fcntl` / `from fcntl import …` (also inside a function);
- an attribute `os.kill`, `os.killpg`, `os.getsid`, `os.getpgid`, `os.getpgrp`, `os.getuid`, `os.geteuid`, `os.O_NOFOLLOW`,
  `os.O_NONBLOCK`, `os.O_DIRECTORY` or `signal.SIGHUP`, or `getattr(os, "<one of those names>", …)`;
- a keyword `start_new_session=`, `dir_fd=` or `shell=True` in a call;
- a list or tuple literal whose first element is the string `"ps"`.

`graph_worker.py` is exempt because it is a separate process with its own rule 4. `agentflow/tests/` is exempt.
Like `test_host_seams.py`, the rule has a "fires on each form" test and a "doesn't fire on lookalikes" test
(`"/dev/null"` in a comment, an attribute `x.killpg` on a non-`os` name). A second test, modelled on
`test_host_seams.MOVED`, fails when a test still patches a moved name where it no longer lives.

### 5. The Windows backend: `platform_windows.py` (W2, stdlib only)

Recorded here so W1's contract fits it. W2's plan settles the details.

| Seam | Windows mechanism | Guarantee level |
|---|---|---|
| `lock` / `unlock` | `msvcrt.locking` on byte 0 after `seek(0)`. A blocking lock loops on `LK_NBLCK` with a short sleep (`LK_LOCK` gives up after 10 s). | full |
| `spawn_options` / `track` / `terminate_tree` / `kill_tree` | Each agent, gate or worker goes in a Job Object (`ctypes`, `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`). `kill_tree` is `TerminateJobObject`. `terminate_tree` first sends `CTRL_BREAK_EVENT` to the new process group (`CREATE_NEW_PROCESS_GROUP`). The job is named `Local\agentflow-<run>-<pid>` so `cancel`, a separate process, can open it by name (D14). The child starts `CREATE_SUSPENDED`, is assigned to the job, then its main thread is resumed, so no grandchild exists before assignment (D15). | full |
| `open_nofollow` / `open_dir_nofollow` | `CreateFileW` with `FILE_FLAG_OPEN_REPARSE_POINT` on every path component. Any reparse point (symlink or junction) is refused from the open handle's attributes, and anything but `FILE_TYPE_DISK` is refused (no pipes or devices). The handle becomes an fd through `msvcrt.open_osfhandle`. | full (D2) |
| `create_new_in` / `unlink_in` (today's `dir_fd`) | Windows has no `dir_fd`. The folder is opened as above and held open (so it can't be removed), then the file is created exclusively by full path, again refusing reparse points. **Residual risk:** a parent component swapped for a junction between the folder check and the create. | degraded (D2, D11) |
| `fsync_dir` | No directory fsync on Windows. It is a no-op (NTFS journals metadata). | degraded |
| `owner_only` / `make_owner_only` | The file's owner SID must equal the current user's SID. The DACL must grant read only to the owner, SYSTEM (`S-1-5-18`) and Administrators (`S-1-5-32-544`). Applying sets a protected DACL with only the owner. | full (D5) |
| `tree_check` / `process_info` | Job membership (`IsProcessInJob` on the run's named job, D14) replaces the session and group checks. `GetProcessTimes` gives the start time and `QueryFullProcessImageNameW` the image. The command line isn't read, so `cancel`'s marker test is replaced by job membership plus the start time (D16). | degraded |
| `rss_mb` | `GetProcessMemoryInfo` via `ctypes`, with the group test replaced by job membership. | full |
| `detach_options` | `creationflags` with `CREATE_NEW_PROCESS_GROUP \| DETACHED_PROCESS`, and no Job Object, so the child outlives its parent. | full |
| `pid_alive` | `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` and `GetExitCodeProcess` (`STILL_ACTIVE`); an access-denied open counts as alive. Never `os.kill`. | full |
| `hangup_signals` | `()`: SIGHUP doesn't exist, and a closed console can end a foreground runner. `--detach` avoids it. | degraded |
| `shell_command` | `[<Git for Windows>\usr\bin\sh.exe or bin\sh.exe, "-c", command]`, found next to `git` (D3). A run is refused, with a clear message, when no `sh` is found. | full, or refused |
| keep-awake (`keepawake.py`) | `SetThreadExecutionState(ES_CONTINUOUS \| ES_SYSTEM_REQUIRED)` via `ctypes`, cleared on exit (D9). | full |

**Refuse or degrade (D1).** A guarantee that guards repository bytes (symlink, reparse-point and FIFO-safe opens of
the run's files) is refused when it has no substitute. On Windows every one of them has a substitute, so none is
refused. A degraded guarantee never fails silently: from W2, every run on Windows appends a `platform_degraded` event
at start, with `{"guarantees": {<name>: "degraded", …}}`, and from W3 `doctor` lists each guarantee as `full`,
`degraded` or `unavailable`.

### 6. Windows CI (W2)

A `windows-latest` job, required to pass, runs a named subset with Python 3.12 and `uv`:
`test_platform_compat.py`, the lock tests of `test_events.py`, the process-tree tests, `test_hardening.py`'s safeio
cases, and `validate`, `explain` and `run --dry-run` on the `python` fixture pack. It also runs one full fake-agent
run (`AGENTFLOW_FAKE_SCRIPT`). A test that only makes sense on POSIX gets an explicit `skipif` with a reason, so skips
are counted and never silent. The full suite on Windows is a follow-up (D7).

### 7. `doctor` and docs (W3)

`doctor` on Windows prints "Windows support: experimental" (D8) and the guarantee table of section 5 with each
level. D8 is superseded: the row now says "native Windows is supported" (D34 and D40 of
`agentflow-issue-342.md`). W3 also updates playbook §12 and §13 (supported platforms), `SETUP.md` (on Windows, the
entry point is the `uv tool install` console script, and there is no `bin/agentflow` shim; D9), `docs/feature-map.md`
(the guarantee report) and `docs/specs/agentflow-issue-163.md:491`.

### 8. W1 docs, changelog and version

- `ARCHITECTURES.md` §5 and §5.1: the facade and the POSIX backend. §9 gets one line: platform calls go through
  `platform_compat` only, and `test_invariants.py` rule 5 enforces it.
- No feature-map entry: W1 changes no command, tab or operator-facing behaviour.
- `CHANGELOG.md` (`Changed`: "POSIX calls go through one platform seam; no behaviour change"), and the version bumped
  in `pyproject.toml` and `pack.ENGINE_VERSION`.
- No config key is added in any slice (D3), so there is no Settings field and no §14 line.

## Contracts

### Contracts this module provides (W1)

**C1: `agentflow.platform_compat`.** These names are re-exported from the backend, and their POSIX behaviour is
exactly what each call site does today.

Rules for every name:

- **Export list.** `platform_compat.__all__` is exactly the names below, in this order. `platform_posix.__all__`
  equals it, the W1 `win32` stub defines every one of them, and from W2 `platform_windows.__all__` equals it too. A
  test in `test_platform_compat.py` asserts all three. A new name is added to every backend in the same change.
- **How callers use it.** `from agentflow import platform_compat`, then `platform_compat.<name>(…)` at the call.
  Never `from agentflow.platform_compat import <name>` and never a backend module directly. So a test patches one
  place, `agentflow.platform_compat.<name>`, and the stale-patch test can find a patch of the old location.
- **Errors.** A function raises what the POSIX call it replaces raises today (`OSError` and its subclasses), with the
  same `errno`. It never catches an error the call site catches today: each call site keeps its own `except`. The W1
  `win32` stub raises `PlatformUnsupported` (not an `OSError`, D13) from every function, and from nothing at import.
- **No validation in the seam.** Arguments come from engine code, not from a user or a repository, so the seam
  checks no types or ranges. Each caller keeps the guard it has today (for example `views._alive`'s `pid <= 0` and
  `run_control._why_not`'s `pid <= 1`).

Names (W1):

- `class PlatformUnsupported(Exception)`: its message is "native Windows is not supported yet (issue #208); run
  agentflow under WSL". It carries no `errno`. It is deliberately **not** an `OSError` (D13): five non-blocking lock
  sites (`worktree_cleanup_run.py:225`, `integrations_run.py:330`, `pr_sync_run.py:62`, `module_queue.py:1055`,
  `graph_links.py:450`) catch every `OSError` as "someone else holds the lock", so an `OSError` stub would be
  swallowed there. `worktree_cleanup_run.py:231` and `integrations_run.py:340` also wrap their lock in a best-effort
  `except Exception`, so those two background sweeps stay quiet on Windows under any choice; the foreground command
  reaches the stub first and shows the message.
- `lock(target: int | IO, *, blocking: bool = True) -> None`: an exclusive, advisory lock on the whole file.
  `target` is an fd or any object with `fileno()` (both forms are in use today, and `governor.py:473` passes
  `handle.fileno()`). With `blocking=True` it waits without a time limit. With `blocking=False`, a lock that another
  open file holds raises `BlockingIOError`, and any other failure (`ENOLCK`, `EOPNOTSUPP`) raises its own `OSError`,
  as `flock(LOCK_EX | LOCK_NB)` does. Closing the fd releases the lock, and several call sites rely on that instead
  of `unlock` (`graph_links.py:454`), so every backend must keep it. POSIX: `fcntl.flock(target, LOCK_EX[ | LOCK_NB])`.
- `unlock(target: int | IO) -> None`: POSIX: `fcntl.flock(target, LOCK_UN)`.
- `spawn_options() -> dict[str, object]`: keyword arguments for `subprocess.Popen` that start the child as the leader
  of a new process tree **that this process will end** with `terminate_tree`/`kill_tree`. Every such spawn calls
  `track(proc)` right after it. Used by `agents.py:942`, `gates.py:247`, `bug_eval.py:132`, `doctor.py:94` and
  `graph_parse.py:194`. POSIX: `{"start_new_session": True}`.
- `detach_options() -> dict[str, object]`: keyword arguments for `subprocess.Popen` or `subprocess.run` that start
  the child in its own process tree, away from this process's terminal signals, **free to outlive this process**. It
  is never passed to `track`, `terminate_tree` or `kill_tree`. Used by `run_control.py:509`, `module_queue.py:1124`
  and `:1285`, `graph_refresh_run.py:390` and `keepawake.py:60`. POSIX: `{"start_new_session": True}`.
- `track(proc: subprocess.Popen) -> None`: called right after a spawn that used `spawn_options()`. POSIX: does
  nothing. W2: job assignment.
- `terminate_tree(pid: int) -> None` / `kill_tree(pid: int) -> None`: end the tree whose leader is `pid`, a PID
  that a spawn with `spawn_options()` returned (in this process, or, for `cancel`, one that `tree_check` passed).
  `ProcessLookupError` means it is gone, and `PermissionError` propagates. Callers keep their own handling
  (`agents._signal_group`'s Darwin `EPERM` wait stays in `agents.py`). POSIX: `os.killpg(pid, SIGTERM)` and
  `os.killpg(pid, SIGKILL)`. Used by `agents.py:813`, `gates.py:157`, `bug_eval.py:120`, `doctor.py:101`,
  `graph_parse.py:218` and `run_control.py:317` (whose `_signal(pid, sig)` becomes a choice between the two).
- `pid_alive(pid: int) -> bool`: whether a process with this PID exists. False on `ProcessLookupError`, True on
  `PermissionError` (it exists but isn't ours); any other `OSError` propagates. POSIX: `os.kill(pid, 0)`. Used by
  `events._pid_alive`, `run_control._alive`, `views._alive` and `gate_registry._alive`, which keep their names and
  delegate (`gate_registry` keeps its `except OSError: return True`).
- `tree_check(pid: int, runner_pid: int | None) -> str | None`: called after `pid_alive(pid)` is True. None when
  `pid` leads its own tree and is outside this process's tree and the runner's. Otherwise one of these reason texts,
  unchanged and checked in this order:
  1. "it is not running (or not ours)": the tree lookup raised `ProcessLookupError` or `PermissionError`.
  2. "it is in this process's or the runner's process group".
  3. "it is not the session leader the runner starts each agent as".

  `runner_pid` is the PID `run_control` reads from `runner.lock`, or None when it can't (`OSError`, `ValueError`),
  as `_runner_group` does today. When the runner's tree can't be looked up (`OSError`), only this process's tree is
  compared. POSIX: `run_control.py:242`–`249`, with `os.getpgid(runner_pid)` from `_runner_group`.
- `process_info(pid: int) -> tuple[float, str] | None`: (start time in epoch seconds, command line), or None when the
  system can't say. It never raises. POSIX: `run_control._ps`, unchanged (`ps -ww`, no `COLUMNS`, `LC_ALL=C`, 5 s
  timeout). `run_control._ps` keeps its name and delegates.
- `rss_mb(pid: int, group: int, *, env: dict[str, str], timeout_s: float) -> float | None`: the resident size of
  `pid` in MiB, or None when the system gives no number or `pid` isn't in tree `group`. It never raises. `env` and
  `timeout_s` come from the caller (`graph_parse.worker_env()` and `graph_parse.PS_TIMEOUT_S`). POSIX:
  `graph_parse.rss_mb`'s `ps -o rss=,pgid=` call and its parsing, unchanged. `graph_parse.rss_mb(pid, group)` keeps
  its name and signature and delegates.
- `open_nofollow(path: str | Path, flags: int, mode: int = 0o600, *, nonblock: bool) -> int`: `os.open` that never
  follows a symlink in the last component. `flags` is built from `O_RDONLY`, `O_WRONLY`, `O_RDWR`, `O_CREAT`,
  `O_EXCL`, `O_TRUNC`, `O_APPEND` and `O_CLOEXEC` only. The seam adds `O_NOFOLLOW`, and `O_NONBLOCK` when `nonblock`
  is True (a FIFO then doesn't hang the open). Every call site that passes `O_CREAT` passes its current `mode`, and
  passes the `nonblock` it uses today; a site that writes `getattr(os, "O_NOFOLLOW", 0)` today gets the same flag
  on POSIX. Error behaviour matches `os.open` with `O_NOFOLLOW`: `OSError` with `ELOOP` (or, on some systems,
  `EMLINK`/`EFTYPE`). `safeio._open` keeps mapping that to `SymlinkRefused`. POSIX: `os.open(path, flags |
  O_NOFOLLOW[ | O_NONBLOCK], mode)`.
- `open_dir_nofollow(path: str | Path) -> int`: an fd for the folder, refusing a symlink. Errors as
  `os.open(path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW)` gives them (`ELOOP` or `ENOTDIR`, which `safeio.write_new`
  maps to `SymlinkRefused`). POSIX: that call.
- `create_new_in(folder_fd: int, name: str, mode: int) -> int`: create `name` inside the open folder, exclusively,
  for writing. `FileExistsError` when anything is already at `name`, a dangling symlink included. POSIX:
  `os.open(name, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, mode, dir_fd=folder_fd)`.
- `unlink_in(folder_fd: int, name: str) -> None`: POSIX: `os.unlink(name, dir_fd=folder_fd)`.
- `open_dir_in(folder_fd: int, name: str) -> int`: an fd for the sub-folder `name` of the open folder, refusing a
  symlink (D17). POSIX: `os.open(name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW, dir_fd=folder_fd)`.
- `open_in(folder_fd: int, name: str, flags: int, *, nonblock: bool) -> int`: `open_nofollow` relative to an open
  folder (D17). `flags` is built from the same set as `open_nofollow`'s. POSIX: `os.open(name, flags | O_NOFOLLOW[ |
  O_NONBLOCK], dir_fd=folder_fd)`.
- `stat_in(folder_fd: int, name: str) -> os.stat_result`: stat that doesn't follow a symlink (D17). POSIX:
  `os.stat(name, dir_fd=folder_fd, follow_symlinks=False)`.
- `replace_in(folder_fd: int, src: str, dst: str) -> None`: rename within one open folder, replacing `dst` (D17).
  POSIX: `os.replace(src, dst, src_dir_fd=folder_fd, dst_dir_fd=folder_fd)`.
- `open_nonblock(path: str | Path, flags: int) -> int`: `os.open` that follows a symlink but never blocks on a FIFO
  (D17). It exists for `pack_fix._read`, which follows a symlink only when its caller asks to (its `follow=True`
  case; otherwise it uses `open_nofollow(..., nonblock=True)`). POSIX: `os.open(path, flags | O_NONBLOCK)`.
- `fsync_dir(path: str | Path) -> None`: flush a folder's entries to disk. Errors propagate. POSIX: what
  `graph_links._fsync` and `graph_store._fsync` do today with `O_RDONLY | O_DIRECTORY`. Their `_fsync` of a file stays
  as it is.
- `owner_only(info: os.stat_result, path: Path) -> bool`: True when the file belongs to the current user and only
  they can read or write it. POSIX: `info.st_uid == os.getuid() and S_IMODE(info.st_mode) == 0o600`; `path` is
  unused there (W2 reads the ACL from it). Each `_read_file` (`github_auth.py:234`, `ghe_auth.py:241`,
  `ado_auth.py:251`) keeps its `S_ISREG`, size and identity checks. The identity tuple keeps `st_uid`, which exists on
  Windows (always 0).
- `make_owner_only(path: Path, *, directory: bool) -> None`: POSIX: `os.chmod(path, 0o700 if directory else
  0o600)`. Used for the credential folder and file at `ghe_auth.py:338`/`:343` and `ado_auth.py:444`/`:449`. The
  `chmod(0o700)` of the graph folders (`graph_links.py:429`, `graph_store.py:272`) protects no credential and stays
  as it is (`os.chmod` isn't in rule 5).
- `hangup_signals() -> tuple[int, ...]`: POSIX `(signal.SIGHUP,)`. `init` and `retro` install
  `(signal.SIGTERM, *hangup_signals())`, and `flow.py` installs its handler for each one.
- `shell_command(command: str) -> tuple[str | list[str], bool]`: the `args` and `shell` values for `Popen` or
  `run`. POSIX: `(command, True)`. Used by `gates.py:246` and `conditions.py:390`.

**C2: `test_invariants.py` rule 5** (section 4), with the backend list `{"platform_posix.py"}` (W2 adds
`"platform_windows.py"`).

**C3:** `guards.HARDENED` and `gitops.py:769` use `os.devnull` (Assumption 1).

### Contracts this module needs

- `subprocess`, `os`, `signal`, `fcntl` and `stat` from the stdlib (POSIX backend), and only the stdlib.
- `test_invariants.py`'s `_reach`/`_imports` machinery and its baseline of suppression markers. W1 adds no `noqa`,
  `type: ignore` or `pragma: no cover`. A backend-only branch is reached by testing the facade with a patched
  `sys.platform`, not hidden with a pragma.
- `test_host_seams.py`'s `_patches` and `_module_aliases` helpers, as the pattern for the stale-patch test (copied
  or imported, the plan decides).

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_platform_compat.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_hardening.py agentflow/tests/test_control_cmds.py agentflow/tests/test_gates.py agentflow/tests/test_agents.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_feature_map.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate                     # must print "0 warnings"
bin/agentflow explain feature --module x   # unchanged
```

## Project structure

```
agentflow/platform_compat.py          → the facade: backend choice, W1 Windows stub (new)
agentflow/platform_posix.py           → the POSIX backend, moved as is (new)
agentflow/platform_windows.py         → the Windows backend (W2, not this module)
agentflow/{events,slots,gates,governor,module_queue,claim_sync,pr_sync_run,worktree_cleanup_run,
           graph_refresh_run,integrations_run,ask_run,backlog_import,finished,graph_build,graph_links,
           graph_store,graph_workspace,init,retro,run_cap,safeio,agents,bug_eval,doctor,graph_parse,
           run_control,keepawake,flow,conditions,guards,gitops,sources,route_lane,run_env,config_edit,
           run_files,views,pack_fix,github_auth,ghe_auth,ado_auth}.py → call the seam
agentflow/tests/test_platform_compat.py → the backend's behaviour and the facade's choice (new)
agentflow/tests/test_invariants.py    → rule 5 and its form and lookalike tests
```

No file grows. Each call-site change replaces one call with one call. `gates.py` (1,066), `agents.py` (1,273),
`flow.py`, `doctor.py`, `module_queue.py`, `retro.py` and `gitops.py` are already over 1,000 lines. They must not grow
in W1. Where a change would add a line, the plan finds a matching line to remove in the same file.

## Testing strategy

- **`test_platform_compat.py` (new), on POSIX:**
  - `lock`: a second process can't take a held lock with `blocking=False` (`BlockingIOError`), and gets it after
    `unlock`. It works with an fd and with a file object. Closing the fd also releases it.
  - `__all__`: the facade's, `platform_posix`'s and the `win32` stub's export lists are equal (C1, "Export list").
  - `pid_alive`: True for this process, False for a reaped child's PID.
  - `detach_options`: a child started with it is in its own session (`os.getsid(child) == child`) and isn't ended
    by ending the parent's tree.
  - `open_nofollow`: refuses a symlink (`ELOOP`). With `nonblock=True`, it opens a FIFO without hanging.
    `open_dir_nofollow` refuses a symlinked folder. `create_new_in` refuses an existing name and a symlink.
  - `spawn_options` + `kill_tree`: a child and its grandchild both end.
  - `tree_check`: returns each of the three reason texts for the matching case, and None for a session leader that
    the test spawned.
  - `owner_only`: true for `0o600`, false for `0o644`.
  - `hangup_signals` is `(SIGHUP,)`. `shell_command("x")` is `("x", True)`.
  - The facade with `sys.platform` patched to `"win32"` (re-imported in a subprocess): import succeeds, and each C1
    function raises `PlatformUnsupported` with the WSL message.
- **`test_invariants.py`:** rule 5 passes on the engine. It fires on each form in section 4, doesn't fire on the
  lookalikes, and skips the backend. The stale-patch test passes.
- **Existing tests:** the 19 test files that patch or name a moved call are retargeted to the seam. Their assertions
  don't change. The full suite passes on macOS and Linux with no test deleted or skipped.
- **Unchanged:** the golden `fixtures/explain/*.txt` are byte-identical, and `validate` on both fixture packs and on
  this repository prints "0 warnings".
- `test_portability.py` passes: the new modules name no project.

## Boundaries

- **Always:** move POSIX code as is (the same flags, modes, exceptions, reason texts and timeouts). Call only
  `platform_compat` from engine modules. Use the stdlib only. Run lint and the touched test files. Plan and review
  with `security-and-hardening` and the `security-auditor` agent, because W1 touches `safeio.py`, `agents.py`,
  `guards.py` and `init.py` (the security overlay). Bump the version and add a changelog line.
- **Ask first:** any POSIX behaviour change, even a "harmless" one (for example, adding `O_NONBLOCK` to a site that
  lacks it); adding a config key; changing which guarantees refuse a run (D1); marking Windows as fully supported
  (D8, superseded by D34 of `agentflow-issue-342.md`).
- **Never:** change `agentflow/tests/fixtures/explain/*.txt`; add a third-party import (no `portalocker` or
  `pywin32`); weaken a symlink, FIFO or TOCTOU check on POSIX; degrade a guarantee on Windows silently; add a
  `noqa`, `type: ignore` or `pragma: no cover`; grow a file that is already over 1,000 lines; import a host module
  the seam doesn't need (a host that is switched off stays absent).

## Success criteria (W1, this module)

- [ ] No engine module other than `platform_posix.py` contains a form listed in section 4 (`test_invariants.py`
      rule 5 passes, and fires on each form in its own test).
- [ ] On macOS and Linux, behaviour is unchanged: the full suite passes, and the golden `explain` files are
      byte-identical.
- [ ] `test_platform_compat.py` passes the cases listed under Testing strategy.
- [ ] With `sys.platform == "win32"`, `import agentflow.events` succeeds, and a seam call raises
      `PlatformUnsupported` with the WSL message.
- [ ] `bin/agentflow validate` prints "0 warnings", lint passes, and no file over 1,000 lines grew.
- [ ] `ARCHITECTURES.md` §5, §5.1 and §9, `CHANGELOG.md` and the version are updated.

## Success criteria (W2 and W3, later items; from the issue's acceptance list)

W2's own spec, which cites this one and records W2's plan decisions, is `docs/specs/agentflow-issue-237.md`.

W3's own spec, the `doctor` guarantee report and the Windows docs, is `docs/specs/agentflow-issue-238.md`.

- [ ] On native Windows with Python 3.12 and `uv`, `validate`, `explain feature --module <id>` and
      `run feature … --dry-run` succeed on the `python` fixture pack.
- [ ] A full fake-agent run completes on Windows: event append, run lock, gates, commit and `finish`.
- [ ] Two processes appending to one `events.jsonl` never interleave or lose events, on both platforms.
- [ ] `cancel` and a gate timeout end the agent or gate and all of its children on Windows.
- [ ] A required `windows-latest` CI job passes (section 6).
- [ ] Every run on Windows records `platform_degraded`, and `doctor` reports each guarantee as full, degraded or
      unavailable, with the experimental label.
- [ ] Docs, feature map and changelog are updated, and the version is bumped in each slice.

## Out of scope (deferred)

- W2 (the Windows backend, `platform_degraded`, the CI job) and W3 (`doctor` report, docs): later backlog items (D6).
- The full suite on `windows-latest` (D7), which would lift the experimental label (D8, superseded by D34 of
  `agentflow-issue-342.md`).
- A Windows Credential Manager backend for the `keychain` credential source (D5).
- Merging the three copies of `_platform()` in `github_auth.py`, `ghe_auth.py` and `ado_auth.py`.
- Installers, MSI, or a `bin/agentflow.cmd` shim (D9).
- Making existing packs' gate commands portable (each pack author's job). Git Bash `sh` runs POSIX gate commands
  as they are (D3).
- The knowledge-graph worker on Windows beyond what its pinned wheels support. Its parent-side `ps` and `killpg`
  calls are in scope through the seam.
- Switching `O_NONBLOCK` on at the lock-file sites that lack it today (`backlog_import.py:321`, `claim_sync.py:230`,
  `init.py:414`, `events.py:93`). That is a hardening change, not a move.

## Decisions

| # | Decision |
|---|---|
| D1 | Split by guarantee. A run is refused when a guarantee that guards repository bytes has no substitute. Any other gap is degraded, with a `doctor` warning and a `platform_degraded` audit event in the run. `doctor` lists each guarantee as full, degraded or unavailable. (idea q1, answer A) |
| D2 | Symlink-safe opens on Windows: `CreateFileW(FILE_FLAG_OPEN_REPARSE_POINT)` on every path component, refusing any reparse point from the open handle's attributes. The loss of `dir_fd` is the recorded residual risk. (idea q2, answer A) |
| D3 | Gate and condition commands on Windows run under Git for Windows' `sh`, found next to `git`, with no new config key. `doctor` names the shell, and a run is refused when `sh` isn't found. (idea q3, answer A) |
| D4 | Process trees on Windows: a Job Object per agent, gate or worker (`KILL_ON_JOB_CLOSE`), ended with `TerminateJobObject`. (idea q4, answer A) |
| D5 | Credentials on Windows: no keychain (the existing "no supported keychain" message). The `file` source checks the ACL owner SID and refuses a DACL that grants read beyond the owner, SYSTEM and Administrators. `env:` and `gh` are unchanged. Credential Manager is a backlog item. (idea q5, answer A) |
| D6 | Three slices. This module writes the full spec and builds W1 (the seam, the POSIX backend moved as is, every call replaced, the invariant). W2 (the Windows backend and CI) and W3 (`doctor` report and docs) are dependent backlog items. (idea q6, answer A) |
| D7 | The required `windows-latest` job runs a named subset and one full fake-agent run, with explicit skips that carry reasons. The full suite there is a follow-up. (idea q7, answer A) |
| D8 | Windows support is labelled "experimental" in the docs and in `doctor` until the full suite passes on `windows-latest`. (idea q8, answer A) **Superseded** by D34 of `agentflow-issue-342.md`: on 2026-12-30 the maintainer decided that the label goes once #341 is merged. |
| D9 | Keep-awake gets the `SetThreadExecutionState` backend in `keepawake.py`. There is no new launcher: on Windows the entry point is the `uv tool install` console script. (idea q9, answer A) |
| D10 | The spec lives at `docs/specs/agentflow-issue-208.md`, the path the run's define step names for module `issue-208` (where the run's approval check finds it), not at the `docs/specs/agentflow-windows-proposal.md` the issue names. W3's docs point here. Derived from the run's module naming. |
| D11 | On Windows, folder-relative creation (`create_new_in`) counts as **degraded**, not full. A substitute exists, so the run isn't refused (D1). But it is weaker than `dir_fd`, so D1's "never silently" means it is reported. Derived from D1 and D2. |
| D12 | In W1, the facade on `win32` is a stub that raises `PlatformUnsupported` on use, never on import. So `--help`, `validate`'s imports and the invariant test's reachability hold on every platform, and the failure names WSL as the way to run today. Derived from D6. |
| D13 | `PlatformUnsupported` subclasses `Exception`, not `OSError`. Five non-blocking lock sites catch every `OSError` as "someone else holds the lock", so an `OSError` stub would be swallowed there on Windows. Nothing changes on POSIX, and D12's message propagates. Refines D12 (section 1, C1). (API review q4, answer A) |
| D14 | W2: `agentflow cancel` ends a run's process tree on Windows through a named job `Local\agentflow-<run>-<pid>` that it opens by name. Before ending it, `cancel` checks it against the run's recorded PIDs with `IsProcessInJob`. It works when the runner is hung or dead, which is when cancel matters most. (grill q1, answer A) |
| D15 | W2: close the spawn-to-assignment window by creating the child suspended (`CREATE_SUSPENDED`), assigning it to the job, then resuming its main thread. No launcher shim and no extra binary. Refines D4. (grill q2, answer A) |
| D16 | W2: on Windows, `cancel`'s identity check is job membership plus the process start time, since `process_info` gives the image path and not the command line. The command check is reported as degraded in `doctor` and in a `platform_degraded` event (D1, D11 style). No WMI/CIM and no PEB read. (grill q3, answer A) |
| D17 | `pack_fix.py` (`validate --fix`) is in W1's scope. It goes through the seam via `open_nonblock`, `open_dir_in`, `open_in`, `stat_in` and `replace_in`, each with its POSIX behaviour moved as is, in every backend and the W1 `win32` stub. `pack_fix.py` then calls the seam, its module-level `_DIR` goes, and rule 5 holds with no exemption. W2 rates the folder-relative names degraded, like `create_new_in` (D11). `pack_fix.py` is on the security overlay list, so its plan and review use `security-and-hardening` and `security-auditor`. (plan q1, answer A) |

## Open Questions

None open. Nothing here blocks W1 or W2's plan.

**Resolved (2026-12-14, grill, each as recommended)**

- **Q1 — Cancelling from another process.** A named job `Local\agentflow-<run>-<pid>`, opened by name by `cancel` and
  checked against the run's recorded PIDs with `IsProcessInJob` (D14; section 5, `spawn_options` / `track` row).
- **Q2 — The spawn-to-assignment window.** Start the child suspended, assign it to the job, then resume it (D15;
  section 5, same row).
- **Q3 — `cancel`'s command check without a command line.** Job membership plus the start time, reported as degraded
  (D16; section 5, `tree_check` / `process_info` row).

**Resolved (2026-12-14, API review, each as recommended)**

- **Q4 — `PlatformUnsupported`'s base class.** `class PlatformUnsupported(Exception)`, outside the `OSError` family
  (D13; section 1 and C1 in "Contracts this module provides", Errors and Names). It refines D12 and changes no
  decision record (none exists for this pack).

**Resolved (2026-12-14, W1 plan, as recommended)**

- **Q5 — `pack_fix.py` is missing from the call-site list.** Add it to scope and to C1: `open_dir_in`, `open_in`,
  `stat_in`, `replace_in` and `open_nonblock`, POSIX moved as is, so rule 5 holds with no exemption and
  `validate` imports on Windows (D17; Objective, C1 "Names (W1)").

## Next step

A human approves this spec (`Status: proposed` → `approved`), then `writing-plans` for W1. W1 touches `safeio.py`,
`agents.py`, `guards.py` and `init.py`, which are security-overlay paths, so the plan adds `security-and-hardening`,
and the review uses the `security-auditor` agent. A human adds W2 and W3 to the backlog, each depending on the one
before (`agentflow backlog add`).
