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
  (`_runner_group`, `:226`) and `ps -ww -o lstart= -o command=` (`_ps`, `:207`).
- **Hangup:** `signal.SIGHUP` at `flow.py:636` (redirects a foreground runner's output), `init.py:388` and
  `retro.py:1119` (raise `KeyboardInterrupt`).
- **Symlink and FIFO-safe opens:** `os.O_NOFOLLOW`, `os.O_NONBLOCK` and `os.O_DIRECTORY`, written directly or
  through `getattr(os, "O_…", 0)`, in `safeio.py:48`/`:82`/`:88` (with `dir_fd=` at `:88`/`:94`), `slots.py:143`,
  `gates.py:517`, `graph_refresh_run.py:87`, `graph_build.py:183`, `graph_links.py:442`/`:477`/`:575`,
  `graph_store.py:302`/`:407`, `graph_workspace.py:103`, `run_cap.py:62`, `claim_sync.py:230`,
  `backlog_import.py:321`, `init.py:414`, `integrations_run.py:219`, `gitops.py:425`/`:1662`, `sources.py:421`,
  `route_lane.py:257`, `run_env.py:191`, `config_edit.py:1265`, `run_files.py:40` and `views.py:870`. The `O_DIRECTORY`
  uses in `graph_links.py:575` and `graph_store.py:407` fsync a directory.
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
- `sys.platform == "win32"`: in **W1**, an in-file stub. Every C1 function raises `PlatformUnsupported`, an `OSError`
  whose message is "native Windows is not supported yet (issue #208); run agentflow under WSL". Importing the facade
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

`keepawake.py` stays the keep-awake module (it is already a seam of its own, with a `platform` argument for tests).
Its spawn goes through `spawn_options()`, and W2 adds its Windows branch there (D9). The keychain lookups
(`github_auth._platform` and its copies) don't change. They already report "no supported keychain" on an unknown
platform (D5).

### 4. Enforcing the seam (W1, `test_invariants.py`)

A new AST rule (rule 5) fails for any engine module other than `platform_posix.py` (and, from W2,
`platform_windows.py`) that contains any of these:

- `import fcntl` / `from fcntl import …` (also inside a function);
- an attribute `os.killpg`, `os.getsid`, `os.getpgid`, `os.getpgrp`, `os.getuid`, `os.geteuid`, `os.O_NOFOLLOW`,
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
| `spawn_options` / `track` / `terminate_tree` / `kill_tree` | Each agent, gate or worker goes in a Job Object (`ctypes`, `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`). `kill_tree` is `TerminateJobObject`. `terminate_tree` first sends `CTRL_BREAK_EVENT` to the new process group (`CREATE_NEW_PROCESS_GROUP`). W2 closes the window between spawn and job assignment (D4). | full |
| `open_nofollow` / `open_dir_nofollow` | `CreateFileW` with `FILE_FLAG_OPEN_REPARSE_POINT` on every path component. Any reparse point (symlink or junction) is refused from the open handle's attributes, and anything but `FILE_TYPE_DISK` is refused (no pipes or devices). The handle becomes an fd through `msvcrt.open_osfhandle`. | full (D2) |
| `create_new_in` / `unlink_in` (today's `dir_fd`) | Windows has no `dir_fd`. The folder is opened as above and held open (so it can't be removed), then the file is created exclusively by full path, again refusing reparse points. **Residual risk:** a parent component swapped for a junction between the folder check and the create. | degraded (D2, D11) |
| `fsync_dir` | No directory fsync on Windows. It is a no-op (NTFS journals metadata). | degraded |
| `owner_only` / `make_owner_only` | The file's owner SID must equal the current user's SID. The DACL must grant read only to the owner, SYSTEM (`S-1-5-18`) and Administrators (`S-1-5-32-544`). Applying sets a protected DACL with only the owner. | full (D5) |
| `tree_check` / `process_info` | Job membership (`IsProcessInJob` on a job the runner created) replaces the session and group checks. `GetProcessTimes` gives the start time and `QueryFullProcessImageNameW` the image. The command line isn't read. | degraded |
| `rss_mb` | `GetProcessMemoryInfo` via `ctypes`, with the group test replaced by job membership. | full |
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
level. W3 also updates playbook §12 and §13 (supported platforms), `SETUP.md` (on Windows, the entry point is the
`uv tool install` console script, and there is no `bin/agentflow` shim; D9), `docs/feature-map.md` (the guarantee
report) and `docs/specs/agentflow-issue-163.md:491`.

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
exactly what each call site does today:

- `class PlatformUnsupported(OSError)`.
- `lock(target: int | IO, *, blocking: bool = True) -> None`: an exclusive lock on the whole file.
  `blocking=False` raises `BlockingIOError` when another holder has it (as `flock(LOCK_EX | LOCK_NB)` does).
  POSIX: `fcntl.flock`.
- `unlock(target: int | IO) -> None`.
- `spawn_options() -> dict[str, object]`: keyword arguments for `subprocess.Popen` and `run` that start the child as
  the leader of a new process tree. POSIX: `{"start_new_session": True}`.
- `track(proc: subprocess.Popen) -> None`: called right after a spawn that used `spawn_options()`. POSIX: does
  nothing. W2: job assignment.
- `terminate_tree(pid: int) -> None` / `kill_tree(pid: int) -> None`: end the tree whose leader is `pid`.
  `ProcessLookupError` means it is gone, and `PermissionError` propagates. Callers keep their own handling
  (`agents._signal_group`'s Darwin `EPERM` wait stays in `agents.py`). POSIX: `os.killpg(pid, SIGTERM | SIGKILL)`.
- `tree_check(pid: int, runner_pid: int | None) -> str | None`: None when `pid` leads its own tree and is outside
  this process's tree and the runner's. Otherwise it returns today's reason text ("it is not running (or not ours)",
  "it is in this process's or the runner's process group", "it is not the session leader the runner starts each
  agent as"). POSIX: `run_control.py:242`–`249`, and `_runner_group` with the PID that `run_control` reads from
  `runner.lock`.
- `process_info(pid: int) -> tuple[float, str] | None`: (start time in epoch seconds, command line). POSIX:
  `run_control._ps`, unchanged.
- `rss_mb(pid: int, group: int, env: dict[str, str]) -> float | None`: POSIX: `graph_parse.rss_mb`'s `ps` call,
  unchanged. `graph_parse.rss_mb` keeps its name and delegates.
- `open_nofollow(path: str | Path, flags: int, mode: int = 0o600, *, nonblock: bool) -> int`: `os.open` that never
  follows a symlink in the last component. With `nonblock`, a FIFO doesn't hang. Each call site passes the
  `nonblock` it uses today. Error behaviour matches `os.open` with `O_NOFOLLOW`: `OSError` with `ELOOP` (or, on
  some systems, `EMLINK`/`EFTYPE`). `safeio._open` keeps mapping that to `SymlinkRefused`.
- `open_dir_nofollow(path: str | Path) -> int`: POSIX: `O_RDONLY | O_DIRECTORY | O_NOFOLLOW`.
- `create_new_in(folder_fd: int, name: str, mode: int) -> int` and `unlink_in(folder_fd: int, name: str) -> None`:
  POSIX: `os.open(name, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, mode, dir_fd=folder_fd)` and
  `os.unlink(name, dir_fd=folder_fd)`.
- `fsync_dir(path: str | Path) -> None`: POSIX: what `graph_links._fsync` and `graph_store._fsync` do today with
  `O_DIRECTORY`.
- `owner_only(info: os.stat_result, path: Path) -> bool`: True when the file belongs to the current user and only
  they can read or write it. POSIX: `info.st_uid == os.getuid() and S_IMODE(info.st_mode) == 0o600`. Each
  `_read_file` keeps its `S_ISREG`, size and identity checks. The identity tuple keeps `st_uid`, which exists on
  Windows (always 0).
- `make_owner_only(path: Path, *, directory: bool) -> None`: POSIX: `os.chmod(path, 0o700 if directory else
  0o600)`.
- `hangup_signals() -> tuple[int, ...]`: POSIX `(signal.SIGHUP,)`. `init` and `retro` install
  `(signal.SIGTERM, *hangup_signals())`, and `flow.py` installs its handler for each one.
- `shell_command(command: str) -> tuple[str | list[str], bool]`: the `args` and `shell` values for `Popen` or
  `run`. POSIX: `(command, True)`.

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
           run_files,views,github_auth,ghe_auth,ado_auth}.py → call the seam
agentflow/tests/test_platform_compat.py → the backend's behaviour and the facade's choice (new)
agentflow/tests/test_invariants.py    → rule 5 and its form and lookalike tests
```

No file grows. Each call-site change replaces one call with one call. `gates.py` (1,066), `agents.py` (1,273),
`flow.py`, `doctor.py`, `module_queue.py`, `retro.py` and `gitops.py` are already over 1,000 lines. They must not grow
in W1. Where a change would add a line, the plan finds a matching line to remove in the same file.

## Testing strategy

- **`test_platform_compat.py` (new), on POSIX:**
  - `lock`: a second process can't take a held lock with `blocking=False` (`BlockingIOError`), and gets it after
    `unlock`. It works with an fd and with a file object.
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
  (D8).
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
- The full suite on `windows-latest` (D7), which would lift the experimental label (D8).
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
| D8 | Windows support is labelled "experimental" in the docs and in `doctor` until the full suite passes on `windows-latest`. (idea q8, answer A) |
| D9 | Keep-awake gets the `SetThreadExecutionState` backend in `keepawake.py`. There is no new launcher: on Windows the entry point is the `uv tool install` console script. (idea q9, answer A) |
| D10 | The spec lives at `docs/specs/agentflow-issue-208.md`, the path the run's define step names for module `issue-208` (where the run's approval check finds it), not at the `docs/specs/agentflow-windows-proposal.md` the issue names. W3's docs point here. Derived from the run's module naming. |
| D11 | On Windows, folder-relative creation (`create_new_in`) counts as **degraded**, not full. A substitute exists, so the run isn't refused (D1). But it is weaker than `dir_fd`, so D1's "never silently" means it is reported. Derived from D1 and D2. |
| D12 | In W1, the facade on `win32` is a stub that raises `PlatformUnsupported` on use, never on import. So `--help`, `validate`'s imports and the invariant test's reachability hold on every platform, and the failure names WSL as the way to run today. Derived from D6. |

## Open Questions

These are for W2's plan, not W1. None of them blocks this module:

1. **Cancelling from another process.** `agentflow cancel` runs in a different process from the runner, so it can't
   hold the runner's Job Object handle. W2 must choose: a named job (`Local\agentflow-<run>-<pid>`) opened by name,
   or `cancel` asking the runner to end its jobs (through the event log or a control file). The recommendation is a
   named job, checked against the run's recorded PIDs with `IsProcessInJob`.
2. **The spawn-to-assignment window.** A child can start grandchildren before `track(proc)` puts it in the job. W2
   must choose: create the process suspended and resume it after assignment, or have every spawn go through a small
   launcher that joins the job first. The recommendation is the suspended start.
3. **`cancel`'s command check without a command line.** On Windows, `process_info` gives the image path, not the
   command line, so `_why_not`'s marker test (`Path(command[-1]).name in command line`) may see `node.exe` instead of
   the agent's name. W2 must choose: rely on job membership plus the start time (degraded, and reported), or read
   the command line through WMI/CIM. The recommendation is job membership plus the start time, reported as
   degraded.

## Next step

A human approves this spec (`Status: proposed` → `approved`), then `writing-plans` for W1. W1 touches `safeio.py`,
`agents.py`, `guards.py` and `init.py`, which are security-overlay paths, so the plan adds `security-and-hardening`,
and the review uses the `security-auditor` agent. A human adds W2 and W3 to the backlog, each depending on the one
before (`agentflow backlog add`).
