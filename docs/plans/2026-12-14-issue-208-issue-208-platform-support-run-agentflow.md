# Platform seam (issue-208, W1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every POSIX kernel call in the engine goes through one facade, `agentflow/platform_compat.py`, backed by `agentflow/platform_posix.py` (the current code moved as is), with an invariant test that keeps it that way; on `win32` the engine imports cleanly and a seam call raises `PlatformUnsupported`.

**Architecture:** `platform_compat` picks a backend once at import: `platform_posix` off Windows, an in-file stub on `win32`. Engine modules call `platform_compat.<name>(…)` only. `test_invariants.py` rule 5 rejects every inline POSIX form outside `platform_posix.py`, and a stale-patch test rejects tests that patch a moved name at its old location. On macOS and Linux, behaviour doesn't change.

**Tech Stack:** Python 3.12, stdlib only (`fcntl`, `os`, `signal`, `stat`, `subprocess`), pytest, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-issue-208.md` (sections 1–4, 8, Contracts C1–C3, Testing strategy, Boundaries, Success criteria W1). The plan step's question q1 was answered A: C1 gains `open_nonblock`, `open_dir_in`, `open_in`, `stat_in` and `replace_in` for `pack_fix.py`, which the spec's call-site list missed. Task 1 records this in the spec.

## Global Constraints

- Stdlib + `pyyaml>=6` only. No `portalocker` or `pywin32`.
- Move the POSIX code as is: the same flags, modes, exceptions, `errno`s, reason texts and timeouts. Any POSIX behaviour change, even adding `O_NONBLOCK` where it is missing, is "ask first" (spec Boundaries).
- Callers write `from agentflow import platform_compat` and `platform_compat.<name>(…)`. They never use `from agentflow.platform_compat import <name>` or import a backend.
- No new `# noqa`, `# type: ignore` or `# pragma: no cover`. `test_invariants.py` counts them, and ruff F403 rules out `from … import *`.
- Files already over 1,000 lines must not grow. Measure with `wc -l` before and after. Baselines: `gates.py` 1066, `agents.py` 1273, `doctor.py` 1340, `module_queue.py` 1311, `retro.py` 1424, `flow.py` 2505, `gitops.py` 1801, `views.py` 1367, `graph_store.py` 1626, `config_edit.py` 1699. Where a change adds a line, remove one in the same file (for example a dropped `import fcntl` or `import signal`, or a wrapped line joined).
- Never change `agentflow/tests/fixtures/explain/*.txt`. Add no config key.
- Security overlay: `safeio.py`, `agents.py`, `guards.py`, `init.py` and `pack_fix.py` are touched. Tasks 1, 4, 5 and 6 are planned and reviewed with `security-and-hardening` and the `security-auditor` agent.
- `PlatformUnsupported` message (exact): `native Windows is not supported yet (issue #208); run agentflow under WSL`.
- Tests: `uv run --no-project --with pyyaml --with pytest pytest <files> --import-mode=prepend -q`. Lint: `uvx ruff@0.17.4 check .` must print `All checks passed!` before every commit.

## Review Focus

1. **A safe-open site gains or loses `O_NONBLOCK`.** A FIFO planted at the path then hangs `validate --fix`, or a site changes behaviour. Pinned by Task 6's `test_a_fifo_prompt_is_skipped_without_hanging` and a before→after table in Task 6's security review.
2. **`PlatformUnsupported` swallowed as "lock busy".** Five lock sites catch every `OSError`. Pinned by Task 1's `test_platform_unsupported_is_not_an_oserror`.
3. **A global patch in an existing test stops reaching the backend.** `test_agents.py:865`, `test_ado_auth.py:231` and `test_graph_build.py:620` patch `os.killpg`, `os.getuid` and `fcntl.flock` on the stdlib module, so the backend must look these up at call time. Pinned by Task 1's `test_backend_reads_stdlib_names_at_call_time`.
4. **`cancel` when `runner.lock` names a dead PID.** `tree_check` must ignore the failed runner lookup and still pass a valid leader. Pinned by Task 1's `test_tree_check_ignores_a_runner_that_is_gone`.
5. **`validate --fix` on a symlinked `prompts` folder or prompt after the rewrite to folder handles.** The existing `test_pack_fix.py:352`, `:362`, `:465` and `:516` must pass unchanged, and Task 1 adds symlink-refusal tests for `open_dir_in`, `open_in` and `stat_in`.

---

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/platform_compat.py` (new) | Facade: picks the backend; holds the W1 `win32` stub | `__all__` (below), re-exported names | every migrated engine module |
| `agentflow/platform_posix.py` (new, under 500 lines) | POSIX backend, moved as is | same `__all__` | `platform_compat` only |
| `agentflow/tests/test_platform_compat.py` (new) | backend behaviour, facade choice, `win32` stub | n/a | pytest |
| `agentflow/tests/test_invariants.py` | rule 5 + stale-patch scan | `_rule5_hits(sources) -> list[str]`, `_stale_posix_patches(tree) -> list[tuple[int, str]]` | pytest |

**`__all__`, exactly this order, in the facade, the backend and the stub:**
`PlatformUnsupported, lock, unlock, spawn_options, detach_options, track, terminate_tree, kill_tree, pid_alive, tree_check, process_info, rss_mb, open_nofollow, open_nonblock, open_dir_nofollow, open_dir_in, open_in, create_new_in, unlink_in, stat_in, replace_in, fsync_dir, owner_only, make_owner_only, hangup_signals, shell_command`

**Design decisions this plan makes:**
- **No star import (ruff F403).** The facade's POSIX branch is `from agentflow.platform_posix import (PlatformUnsupported, lock, …)` with all 26 names, followed by its own literal `__all__`. Because the names are in `__all__`, F401 stays quiet.
- **Each backend defines its own `class PlatformUnsupported(Exception)`.** The POSIX one is never raised, and the stub can't import `platform_posix` (that would import `fcntl`). Callers catch `platform_compat.PlatformUnsupported`, which resolves on every platform.
- **The `win32` stub** is the facade's `else:` branch. It defines `PlatformUnsupported`, `UNSUPPORTED` (the message, not exported), `def _unsupported(*_args: object, **_kwargs: object) -> NoReturn` that raises `PlatformUnsupported(UNSUPPORTED)`, binds each function name to `_unsupported` (`lock = _unsupported`, …), and sets the same `__all__`.
- **Call-time lookups.** `platform_posix` does `import fcntl, os, signal, stat, subprocess, time` and always calls `fcntl.flock`, `os.killpg`, `os.getuid`, … through the module attribute, never `from fcntl import flock`.
- **New names from q1**, all POSIX, moved from `pack_fix.py`:
  - `open_nonblock(path: str | Path, flags: int) -> int`: `os.open(path, flags | O_NONBLOCK)`. This is `_read`'s `follow=True` case.
  - `open_dir_in(folder_fd: int, name: str) -> int`: `os.open(name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW, dir_fd=folder_fd)`.
  - `open_in(folder_fd: int, name: str, flags: int, *, nonblock: bool) -> int`: `os.open(name, flags | O_NOFOLLOW[ | O_NONBLOCK], dir_fd=folder_fd)`. `flags` never includes `O_CREAT`; `create_new_in` covers creation.
  - `stat_in(folder_fd: int, name: str) -> os.stat_result`: `os.stat(name, dir_fd=folder_fd, follow_symlinks=False)`.
  - `replace_in(folder_fd: int, src: str, dst: str) -> None`: `os.replace(src, dst, src_dir_fd=folder_fd, dst_dir_fd=folder_fd)`.
- **`tree_check` reasons** are three module constants in `platform_posix`, with the texts from C1. `run_control._runner_group(run)` becomes `_runner_pid(run) -> int | None`, which reads the int from `runner.lock` and returns None on `(OSError, ValueError)`. `tree_check` does the `os.getpgid(runner_pid)` and treats an `OSError` from it as "no runner group".
- **`rss_mb`** moves with its own copy of `_DIGITS = re.compile(r"[0-9]{1,15}")`. `graph_parse._DIGITS` stays only if `graph_parse` still uses it.
- **`keepawake.py:60`** uses `detach_options()`, as C1 and the Objective list say. Section 3's "`spawn_options()`" wording is the one place the spec disagrees with itself. Both give `{"start_new_session": True}` on POSIX, and keepawake never calls `track`.
- **Call-site mapping** (what each task applies):
  - `fcntl.flock(x, LOCK_EX)` → `lock(x)`
  - `LOCK_EX | LOCK_NB` → `lock(x, blocking=False)`
  - `LOCK_UN` → `unlock(x)`
  - `pr_sync_run.py:60` → `lock(handle, blocking=blocking)`
  - `os.open(p, F | O_NOFOLLOW[ | O_NONBLOCK], m)` → `open_nofollow(p, F, m, nonblock=<True iff the site had O_NONBLOCK, plain or via getattr>)`. Pass the site's `mode` explicitly whenever it passes one today; `O_CLOEXEC` stays in `F`.
  - `start_new_session=True` → `**platform_compat.spawn_options()` plus `platform_compat.track(proc)` on the next line (agents, gates, bug_eval, doctor, graph_parse), or `**platform_compat.detach_options()` (run_control:509, module_queue:1124/:1285, graph_refresh_run:390, keepawake:60).
  - `os.killpg(pid, SIGKILL)` → `kill_tree(pid)`; `SIGTERM` → `terminate_tree(pid)`. A caller that takes `sig` uses `(platform_compat.terminate_tree if sig == signal.SIGTERM else platform_compat.kill_tree)(pid)`.
  - Each caller keeps its own `except`, guard and helper name.

---

### Task 1: The seam: facade, POSIX backend and their tests

**Depends on:** none
**Parallel group:** A

**Files:**
- Create: `agentflow/platform_compat.py`, `agentflow/platform_posix.py`, `agentflow/tests/test_platform_compat.py`
- Modify: `agentflow/events.py` (`:11` import, `:94`/`:101` lock, `:196` `_pid_alive` delegates to `pid_alive`, `:252`/`:259` reclaim guard). It moves here, not to Task 3, so that from this commit on `test_invariants.py`'s "every module is reached" rule finds the facade through `flow → events`. It is also what the `win32` test imports. `events.py` imports no other engine module at top level.
- Modify: `docs/specs/agentflow-issue-208.md`: add the five q1 names to C1, add `pack_fix.py` to the Objective's safe-open list and to Project structure, and add decision D17 ("`pack_fix.py` goes through the seam via `open_nonblock`, `open_dir_in`, `open_in`, `stat_in`, `replace_in`; W2 rates the folder-relative ones degraded like `create_new_in`; plan q1, answer A"). Leave the status line alone.

**Interfaces:**
- Produces: the 26 names in `__all__` above, with C1's signatures plus the five q1 signatures under File Structure. Reason constants: `REASON_GONE = "it is not running (or not ours)"`, `REASON_OUR_GROUP = "it is in this process's or the runner's process group"`, `REASON_NOT_LEADER = "it is not the session leader the runner starts each agent as"`.
- Source of each moved body: `run_control._ps` (`run_control.py:207-223`) → `process_info`; `run_control._why_not` lines 242–249 plus `_runner_group`'s `getpgid` → `tree_check`; `graph_parse.rss_mb` (`:88-97`) → `rss_mb(pid, group, *, env, timeout_s)`; `graph_links._fsync` with `O_RDONLY | getattr(os, "O_DIRECTORY", 0)` → `fsync_dir`; `safeio.py:48/:82/:88/:94` → `open_nofollow`, `open_dir_nofollow`, `create_new_in`, `unlink_in`.

- [x] **Step 1: Write the failing tests in `agentflow/tests/test_platform_compat.py`.** Each test name below pins an assertion. Spawned children are always reaped in `finally`.
  - `test_export_lists_match`: `platform_compat.__all__ == platform_posix.__all__ == EXPECTED` (the 26-name list above, in order), and every name resolves on the facade.
  - `test_platform_unsupported_is_not_an_oserror`: `issubclass(platform_compat.PlatformUnsupported, Exception) and not issubclass(…, OSError)`.
  - `test_lock_excludes_a_second_holder_until_unlock` (parametrized over fd and file-object targets): a child process (`sys.executable -c` with `fcntl.flock(..., LOCK_EX | LOCK_NB)`) exits non-zero while held, and zero after `unlock`.
  - `test_closing_the_fd_releases_the_lock`: same child check after `os.close(fd)`.
  - `test_lock_nonblocking_raises_blockingioerror`: a second `open()` of the same file, `lock(fd2, blocking=False)` → `BlockingIOError`.
  - `test_pid_alive`: True for `os.getpid()`, False for a reaped child's PID.
  - `test_kill_tree_ends_child_and_grandchild`: child started with `**spawn_options()` spawns a sleeping grandchild and prints its PID; after `kill_tree(child.pid)` both are gone within 5 s (`pid_alive` False after reaping the child).
  - `test_terminate_tree_sends_sigterm`: a child with a SIGTERM handler that writes a marker file; the marker appears.
  - `test_detach_options_starts_a_new_session_that_survives`: `os.getsid(child.pid) == child.pid`; after `kill_tree` of a separate `spawn_options` tree, the detached child is still alive.
  - `test_tree_check_reasons`: a reaped PID → `REASON_GONE`. `os.getpid()` → `REASON_OUR_GROUP`. A `spawn_options` child passed as both `pid` and `runner_pid` → `REASON_OUR_GROUP`. A child started with `process_group=0` (own group, not a session leader) → `REASON_NOT_LEADER`. A `spawn_options` child with `runner_pid=None` → `None`.
  - `test_tree_check_ignores_a_runner_that_is_gone`: a `spawn_options` child with `runner_pid` = a reaped PID → `None`.
  - `test_process_info`: for a `spawn_options` child running `sleep 30`, it returns `(float, str)` with `"sleep"` in the command and the start within 60 s of `time.time()`; a reaped PID → `None`.
  - `test_rss_mb`: `rss_mb(child.pid, child.pid, env=dict(os.environ), timeout_s=5)` is a float > 0; with `group=child.pid + 1` it is `None`.
  - `test_open_nofollow_refuses_a_symlink`: `OSError` with `errno in (ELOOP, EMLINK, getattr(errno, "EFTYPE", -1))`.
  - `test_open_nofollow_nonblock_opens_a_fifo`: `os.mkfifo`; `open_nofollow(fifo, os.O_RDONLY, nonblock=True)` returns without hanging (run it in a thread with a 5 s join, then assert the thread finished).
  - `test_open_nonblock_follows_a_symlink`: a symlink to a regular file opens, and `os.fstat` matches the target.
  - `test_open_dir_nofollow_refuses_a_symlinked_folder` and `test_open_dir_in_refuses_a_symlinked_folder`: `OSError` with `errno in (ELOOP, ENOTDIR)`.
  - `test_open_in_refuses_a_symlink_and_opens_a_file`.
  - `test_stat_in_does_not_follow`: `stat.S_ISLNK(stat_in(dir_fd, "link").st_mode)`.
  - `test_create_new_in_refuses_existing_and_dangling_symlink`: `FileExistsError` both times. A new name is created with the given mode, checked with `S_IMODE` under `os.umask(0)`.
  - `test_unlink_in_and_replace_in`: after `replace_in(fd, "a", "b")`, only `b` exists with `a`'s bytes; after `unlink_in(fd, "b")` it is gone.
  - `test_fsync_dir_on_a_folder`: returns None.
  - `test_owner_only`: True for a file at `0o600`, False at `0o644`.
  - `test_make_owner_only`: folder → `0o700`, file → `0o600`.
  - `test_hangup_signals_and_shell_command`: `hangup_signals() == (signal.SIGHUP,)` and `shell_command("x") == ("x", True)`.
  - `test_spawn_and_detach_options`: both `== {"start_new_session": True}`, and `track(proc)` returns None.
  - `test_backend_reads_stdlib_names_at_call_time`: monkeypatch `os.killpg` with a recorder; `terminate_tree(12345)` records `(12345, signal.SIGTERM)` and `kill_tree(12345)` records `(12345, signal.SIGKILL)`. Monkeypatch `os.getuid` to `lambda: -1`; `owner_only` of a `0o600` file is False.
  - `test_win32_stub` (in a subprocess, `sys.executable -I -c`, with `cwd` = the repo root on `sys.path`): the child pre-imports `subprocess` and any other stdlib module that refuses a faked platform at import (add only stdlib modules, each with a comment), then sets `sys.modules["fcntl"] = None` and `sys.platform = "win32"`, then imports `agentflow.events` and `agentflow.flow`. It checks that `platform_compat.__all__` equals `EXPECTED`, and that every callable name other than `PlatformUnsupported` raises `PlatformUnsupported` with the exact message when called with dummy arguments. It prints `"ok"`; the parent asserts that output and return code 0.

- [x] **Step 2: Run them and see them fail.** Run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_platform_compat.py --import-mode=prepend -q`. Expected: errors, `No module named 'agentflow.platform_compat'`.
- [x] **Step 3: Implement `agentflow/platform_posix.py`** with the 26 names, each body moved from the source given under Interfaces, using call-time module lookups. `rss_mb` passes `env` and `timeout_s` to `subprocess.run` where the old code used `worker_env()` and `PS_TIMEOUT_S`. `process_info` keeps `ps -ww`, the `COLUMNS` drop, `LC_ALL=C`, `timeout=5` and the `strptime` format.
- [x] **Step 4: Implement `agentflow/platform_compat.py`**, the facade and `win32` stub as described under File Structure, with a module docstring that names W2's `platform_windows`. Imports: `sys` and `typing.NoReturn` only, plus the backend.
- [x] **Step 5: Route `events.py` through the seam** (the mapping under File Structure). The `win32` test needs it.
- [x] **Step 6: Run the tests and see them pass.** Run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_platform_compat.py agentflow/tests/test_state.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`, then `uvx ruff@0.17.4 check .`. Expected: PASS, `All checks passed!`.
- [x] **Step 7: Security review.** Run the `security-auditor` agent on `platform_posix.py`. It must confirm that every flag set matches its source line: `O_NOFOLLOW` everywhere it was, `O_NONBLOCK` only where it was, and `O_EXCL` on `create_new_in`.
- [x] **Step 8: Update the spec** (the edits listed under Files).
- [x] **Step 9: Commit.** `Add the platform_compat seam with its POSIX backend`.

### Task 2: Rule 5 in `test_invariants.py` (synthetic tests)

**Depends on:** none
**Parallel group:** A

**Files:**
- Modify: `agentflow/tests/test_invariants.py` (add a `# ---- rule 5: the platform seam` section after rule 4's synthetic tests)

**Interfaces:**
- Produces: `PLATFORM_BACKENDS = frozenset({"platform_posix.py"})`, `POSIX_OS_NAMES = frozenset({"kill", "killpg", "getsid", "getpgid", "getpgrp", "getuid", "geteuid", "O_NOFOLLOW", "O_NONBLOCK", "O_DIRECTORY"})`, `_rule5_hits(sources: dict[str, str]) -> list[str]`. Each hit is `f"{name}:{line}: {form} outside the platform seam; call agentflow.platform_compat instead"`. Modules whose base name is in `PLATFORM_BACKENDS` or is `WORKER` are skipped.
- Forms, found by AST walk:
  - an `Import` or `ImportFrom` of `fcntl`, at any depth;
  - `Attribute(Name("os"), a)` with `a` in `POSIX_OS_NAMES`;
  - `Attribute(Name("signal"), "SIGHUP")`;
  - `Call(Name("getattr"), [Name("os"), Constant(a), …])` with `a` in `POSIX_OS_NAMES`;
  - a call keyword `start_new_session` or `dir_fd` (any value), or `shell` whose value is `Constant(True)`;
  - a `List` or `Tuple` whose first element is `Constant("ps")`.

- [x] **Step 1: Write the failing tests.**
  - `test_rule5_fires_on_each_form` (parametrized, one source per form above, including `import fcntl` inside a function and `from fcntl import flock`): `len(_rule5_hits({"m.py": src})) == 1`.
  - `test_rule5_ignores_lookalikes`: `# "/dev/null"` in a comment, `x.killpg(1, 9)`, `os.kill_all`, `getattr(os, "O_CLOEXEC", 0)`, `run(cmd, shell=False)`, `["git", "ps"]`, `self.dir_fd = 3`, `start_new_session = True`. Expected: `[]`.
  - `test_rule5_skips_the_backend_and_the_worker`: the same `import fcntl` source under `platform_posix.py` and `graph_worker.py` → `[]`; under `platform_compat.py` → one hit.
- [x] **Step 2: Run them and see them fail.** Run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_invariants.py -k rule5 --import-mode=prepend -q`. Expected: `NameError: _rule5_hits`.
- [x] **Step 3: Implement `_rule5_hits`** and the constants.
- [x] **Step 4: Run them and see them pass.** Use the Step 2 command, then `uvx ruff@0.17.4 check .`.
- [x] **Step 5: Commit.** `Add rule 5, the platform seam rule, to the invariant tests`.

### Task 3: Locks and liveness: slots, caps, claims, governor, views

**Depends on:** Task 1
**Parallel group:** B

**Files:**
- Modify: `agentflow/slots.py` (`:143` open, `:145`), `agentflow/run_cap.py` (`:62` `_FLAGS` becomes `os.O_RDWR`, `:104` → `open_nofollow(…, _MODE, nonblock=True)`, `:127`), `agentflow/claim_sync.py` (`:230` `nonblock=False`, `:232`), `agentflow/finished.py` (`:91`), `agentflow/backlog_import.py` (`:321` `nonblock=False`, `:323`), `agentflow/governor.py` (`:473` keeps `handle.fileno()`, `blocking=False`), `agentflow/gate_registry.py` (`:84`, keeps `except OSError: return True`), `agentflow/views.py` (`:78` behind the `pid <= 0` guard, `:870` `nonblock=False`), `agentflow/ask_run.py` (`:45`, `:52`)
- Test: `test_slots.py`, `test_run_cap.py`, `test_claims.py`, `test_claim_runs.py`, `test_finished.py`, `test_backlog_import.py`, `test_governor.py`, `test_gate_registry.py`, `test_views.py`, `test_dashboard.py`, `test_ask_cli.py`

**Interfaces:**
- Consumes: `lock`, `unlock`, `open_nofollow`, `pid_alive` (Task 1). `views._alive` and `gate_registry._alive` keep their names; the body delegates to `pid_alive`.

- [x] **Step 1: Confirm the existing tests pass before any change** (characterisation). Run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_slots.py agentflow/tests/test_run_cap.py agentflow/tests/test_claims.py agentflow/tests/test_claim_runs.py agentflow/tests/test_finished.py agentflow/tests/test_backlog_import.py agentflow/tests/test_governor.py agentflow/tests/test_gate_registry.py agentflow/tests/test_views.py agentflow/tests/test_dashboard.py agentflow/tests/test_ask_cli.py --import-mode=prepend -q`. Expected: PASS.
- [x] **Step 2: Route every listed site through the seam** using the File Structure mapping. Drop each `import fcntl`. `views.py` must not grow (`wc -l` ≤ 1367).
- [x] **Step 3: Check that no rule-5 form is left.** Run `grep -nE 'fcntl|os\.(kill|killpg|getsid|getpgid|getpgrp|getuid|O_NOFOLLOW|O_NONBLOCK|O_DIRECTORY)\b|"O_(NOFOLLOW|NONBLOCK|DIRECTORY)"' agentflow/slots.py agentflow/run_cap.py agentflow/claim_sync.py agentflow/finished.py agentflow/backlog_import.py agentflow/governor.py agentflow/gate_registry.py agentflow/views.py agentflow/ask_run.py`. Expected: no output.
- [x] **Step 4: Run the Step 1 command again, then lint.** Expected: PASS, `All checks passed!`.
- [x] **Step 5: Commit.** `Route the slot, cap, claim and liveness locks through the platform seam`.

### Task 4: Process trees and cancel: agents, gates, bug evaluation, doctor, graph worker, run control, conditions

**Depends on:** Task 1
**Parallel group:** B

**Files:**
- Modify:
  - `agentflow/agents.py`: `:813` `_signal_group` picks terminate/kill and keeps the Darwin `EPERM` wait; `:942` `spawn_options` plus `track`.
  - `agentflow/gates.py`: `:51` drop `fcntl`; `:157` `kill_tree`; `:246-247` `shell_command`, `spawn_options` and `track`; `:517` `nonblock=True`; `:522` `blocking=False`.
  - `agentflow/bug_eval.py`: `:120`, `:132`.
  - `agentflow/doctor.py`: `:94`, `:101`.
  - `agentflow/graph_parse.py`: `:88` `rss_mb(pid, group)` delegates with `env=worker_env(), timeout_s=PS_TIMEOUT_S`; `:194` `spawn_options` plus `track`; `:218` `kill_tree`.
  - `agentflow/run_control.py`: `:197` `_alive`; `:207` `_ps` delegates to `process_info`; `:226` `_runner_group` becomes `_runner_pid`; `:242-249` `tree_check(pid, _runner_pid(run))`; `:315` `_signal`; `:509` `detach_options`.
  - `agentflow/conditions.py`: `:390` `shell_command`.
- Test (retargeted, assertions unchanged):
  - `agentflow/tests/test_gates.py:456/463/505/512`: `real_lock = platform_compat.lock`; the spy is `def counting(target, *, blocking=True)` and calls `real_lock(target, blocking=blocking)`; it is patched with `monkeypatch.setattr(platform_compat, "lock", counting)`.
  - `agentflow/tests/test_agents.py:923/933/2064/2073`: patch both `platform_compat.terminate_tree` and `platform_compat.kill_tree` with a one-argument refuser that raises `PermissionError(1, "Operation not permitted")`. `:865`/`:877` (`os.killpg` on the stdlib) stay as they are.

**Interfaces:**
- Consumes: `spawn_options`, `detach_options`, `track`, `terminate_tree`, `kill_tree`, `pid_alive`, `tree_check`, `process_info`, `rss_mb`, `shell_command`, `lock`, `open_nofollow`, and the reason constants.
- Produces: `run_control._runner_pid(run: Run) -> int | None`, replacing `_runner_group`. `_why_not`'s other reason texts and their order don't change.

- [x] **Step 1: Retarget the `test_gates.py` patches**, then run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gates.py --import-mode=prepend -q`. Expected: the two retargeted tests FAIL ("the gate never polled"), because `gates.py` doesn't call the seam yet. Retarget the `test_agents.py` patches only together with Step 2. Before that change, a seam patch would let the real `os.killpg` reach the fake PID 424242.
- [x] **Step 2: Route every listed site through the seam.** `agents.py`, `gates.py` and `doctor.py` must not grow (`wc -l` ≤ 1273, 1066, 1340). Drop `import signal` from any file that no longer uses it.
- [x] **Step 3: Check that no rule-5 form is left.** Run `grep -nE 'fcntl|os\.(kill|killpg|getsid|getpgid|getpgrp|O_NOFOLLOW|O_NONBLOCK)\b|start_new_session|shell=True|\["ps"' agentflow/agents.py agentflow/gates.py agentflow/bug_eval.py agentflow/doctor.py agentflow/graph_parse.py agentflow/run_control.py agentflow/conditions.py`. Expected: no output.
- [x] **Step 4: Run the tests and see them pass.** Run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gates.py agentflow/tests/test_agents.py agentflow/tests/test_hardening.py agentflow/tests/test_control_cmds.py agentflow/tests/test_control.py agentflow/tests/test_sizing_lane.py agentflow/tests/test_bug_eval_security.py agentflow/tests/test_doctor.py agentflow/tests/test_graph_parse.py agentflow/tests/test_conditions.py --import-mode=prepend -q`, then lint. Expected: PASS, `All checks passed!`.
- [x] **Step 5: Security review** (`agents.py` is on the overlay). Run the `security-auditor` agent on the diff. It must confirm three things: `cancel` still refuses each case it refused before, in the same order; every `spawn_options` spawn is followed by `track`; and no detached spawn is passed to `track` or `kill_tree`.
- [x] **Step 6: Commit.** `Route process trees, cancel checks and shell commands through the platform seam`.

### Task 5: Background spawns, background locks and hangup handlers

**Depends on:** Task 1
**Parallel group:** B

**Files:**
- Modify:
  - `agentflow/module_queue.py`: `:19`, `:1054`, `:1060`, `:1124` and `:1285` (`detach_options`).
  - `agentflow/graph_refresh_run.py`: `:21`; `:87` flags without `O_NOFOLLOW`/`O_NONBLOCK`, opened with `open_nofollow(…, 0o600, nonblock=True)`; `:99`; `:106`; `:390` `detach_options`.
  - `agentflow/pr_sync_run.py`: `:18`, `:60`, `:68`.
  - `agentflow/worktree_cleanup_run.py`: `:13`, `:224`, `:230`.
  - `agentflow/integrations_run.py`: `:12`; `:219` `open_nofollow(path, os.O_WRONLY | os.O_CREAT, 0o600, nonblock=False)`; `:329`; `:339`.
  - `agentflow/keepawake.py`: `:60` `detach_options`.
  - `agentflow/flow.py`: `:636`, a loop over `hangup_signals()` that installs `hangup`. `wc -l` must stay ≤ 2505.
  - `agentflow/init.py`: `:21`; `:388` `(signal.SIGTERM, *platform_compat.hangup_signals())`; `:414` `nonblock=False`; `:416`.
  - `agentflow/retro.py`: `:40`, `:1102`, `:1106`; `:1119` the same tuple as `init.py`. `wc -l` must stay ≤ 1424.
- Test: `test_next_queue.py`, `test_graph_refresh_run.py`, `test_pr_sync.py`, `test_worktree_cleanup.py`, `test_integrations_run.py`, `test_keepawake.py`, `test_init.py`, `test_retro.py`, `test_control_cmds.py`

**Interfaces:**
- Consumes: `lock`, `unlock`, `detach_options`, `open_nofollow`, `hangup_signals` (Task 1).

- [x] **Step 1: Confirm the listed tests pass before any change.** Run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_next_queue.py agentflow/tests/test_graph_refresh_run.py agentflow/tests/test_pr_sync.py agentflow/tests/test_worktree_cleanup.py agentflow/tests/test_integrations_run.py agentflow/tests/test_keepawake.py agentflow/tests/test_init.py agentflow/tests/test_retro.py agentflow/tests/test_control_cmds.py --import-mode=prepend -q`. Expected: PASS. The tests that read `start_new_session=True` from a faked `Popen` keep passing, because `detach_options()` spreads that key.
- [x] **Step 2: Route every listed site through the seam.** The `except OSError`, `except BlockingIOError` and best-effort `except Exception` blocks stay exactly where they are.
- [x] **Step 3: Check that no rule-5 form is left.** Run `grep -nE 'fcntl|os\.(O_NOFOLLOW|O_NONBLOCK)\b|"O_NOFOLLOW"|start_new_session|signal\.SIGHUP' agentflow/module_queue.py agentflow/graph_refresh_run.py agentflow/pr_sync_run.py agentflow/worktree_cleanup_run.py agentflow/integrations_run.py agentflow/keepawake.py agentflow/flow.py agentflow/init.py agentflow/retro.py`. Expected: no output.
- [x] **Step 4: Run the Step 1 command again, then lint.** Expected: PASS, `All checks passed!`.
- [x] **Step 5: Security review** (`init.py` is on the overlay). The `security-auditor` agent checks that the init lock still uses `LOCK_NB` semantics (`blocking=False`) and that the signal sets are unchanged on POSIX.
- [x] **Step 6: Commit.** `Route background spawns, sweep locks and hangup handlers through the platform seam`.

### Task 6: Safe opens, folder-relative writes and the hardened git argv

**Depends on:** Task 1
**Parallel group:** B

**Files:**
- Modify:
  - `agentflow/safeio.py`: `:48` `open_nofollow(path, flags, FILE_MODE, nonblock=True)`; `:82` `open_dir_nofollow`; `:88` `create_new_in`; `:94` `unlink_in`.
  - `agentflow/pack_fix.py`:
    - `:315` `_read`: `open_nonblock(path, os.O_RDONLY) if follow else open_nofollow(path, os.O_RDONLY, nonblock=True)`.
    - `:464` drop `_DIR`.
    - `:473` `open_dir_nofollow`; `:475` `open_dir_in(pack_dir, "prompts")`.
    - `:480` `open_in(folder, name, os.O_RDONLY, nonblock=True)`.
    - `:496` `stat_in`; `:502/:517/:522` `unlink_in`.
    - `:505` `create_new_in(folder, temp, stat.S_IMODE(info.st_mode))`; `:519` `replace_in(folder, temp, name)`.
  - `agentflow/graph_links.py`: `:21`; `:442` `nonblock=True`; `:449`; `:477` `nonblock=False`; `:575` `fsync_dir(path.parent)`.
  - `agentflow/graph_store.py`: `:302` `nonblock=False`; `:407` `fsync_dir`.
  - `agentflow/graph_build.py`: `:75`; `:183` `nonblock=True`; `:190`.
  - `agentflow/graph_workspace.py`: `:103` keeps `getattr(os, "O_CLOEXEC", 0)`, `nonblock=True`.
  - `agentflow/gitops.py`: `:425` and `:1662` `nonblock=True`; `:769` `os.devnull`.
  - `agentflow/guards.py`: `:34` `HARDENED` with `os.devnull` (C3).
  - `agentflow/sources.py`: `:421` `nonblock=True`.
  - `agentflow/route_lane.py`: `:257` `nonblock=True`.
  - `agentflow/run_env.py`: `:191` `nonblock=True`.
  - `agentflow/config_edit.py`: `:1265` `nonblock=True`.
  - `agentflow/run_files.py`: `:40` `nonblock=False`.
- Test: `agentflow/tests/test_pack_fix.py` (add one test), plus the existing `test_safeio.py`, `test_graph_links.py`, `test_graph_store.py`, `test_graph_build.py`, `test_graph_workspace.py`, `test_gitops.py`, `test_guards.py`, `test_sources.py`, `test_route_lane.py`, `test_run_env.py`, `test_config_edit.py`, `test_run_files.py`, `test_hardening.py`

**Interfaces:**
- Consumes: `open_nofollow`, `open_nonblock`, `open_dir_nofollow`, `open_dir_in`, `open_in`, `create_new_in`, `unlink_in`, `stat_in`, `replace_in`, `fsync_dir`, `lock` (Task 1). `safeio._open` keeps mapping `ELOOP` to `SymlinkRefused`, and `write_new` keeps mapping `ELOOP`/`ENOTDIR`. `graph_links._fsync` and `graph_store._fsync` stay for files.

- [x] **Step 1: Write the characterisation test.** Add `test_a_fifo_prompt_is_skipped_without_hanging` to `test_pack_fix.py`: `os.mkfifo` at `.agentflow/prompts/<name>.md` in `pack_repo_python`; `pack_fix.findings(config_path)` returns within 5 s (run it in a thread, join with a timeout, assert the thread finished), and the FIFO appears among the skipped files with reason `"not a regular file"`. Run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_pack_fix.py agentflow/tests/test_safeio.py --import-mode=prepend -q`. Expected: PASS on today's code. It pins behaviour that must survive the move.
- [x] **Step 2: Route every listed site through the seam.** For each `os.open`, record `(file:line, had O_NONBLOCK, nonblock=)` in the run's progress file. The values must match one for one, and Step 5's review reads this table. `gitops.py`, `graph_store.py` and `config_edit.py` must not grow.
- [x] **Step 3: Check that no rule-5 form is left.** Run `grep -nE 'fcntl|os\.(O_NOFOLLOW|O_NONBLOCK|O_DIRECTORY)\b|"O_(NOFOLLOW|NONBLOCK|DIRECTORY)"|dir_fd=' agentflow/safeio.py agentflow/pack_fix.py agentflow/graph_links.py agentflow/graph_store.py agentflow/graph_build.py agentflow/graph_workspace.py agentflow/gitops.py agentflow/guards.py agentflow/sources.py agentflow/route_lane.py agentflow/run_env.py agentflow/config_edit.py agentflow/run_files.py`. Expected: no output. Also run `grep -n '/dev/null' agentflow/guards.py agentflow/gitops.py`. Expected: no output.
- [x] **Step 4: Run the tests and see them pass.** Run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_pack_fix.py agentflow/tests/test_safeio.py agentflow/tests/test_graph_links.py agentflow/tests/test_graph_store.py agentflow/tests/test_graph_build.py agentflow/tests/test_graph_workspace.py agentflow/tests/test_gitops.py agentflow/tests/test_guards.py agentflow/tests/test_sources.py agentflow/tests/test_route_lane.py agentflow/tests/test_run_env.py agentflow/tests/test_config_edit.py agentflow/tests/test_run_files.py agentflow/tests/test_hardening.py --import-mode=prepend -q`, then `bin/agentflow validate` (expect `0 warnings`), then lint.
- [x] **Step 5: Security review** (`safeio.py`, `pack_fix.py` and `guards.py` are on the overlay). Use the `security-and-hardening` skill and the `security-auditor` agent on the diff and the Step 2 table. They must confirm three things: no symlink, FIFO or TOCTOU check is weaker; `pack_fix` still opens every folder on the way without following a link; and `HARDENED`'s argv is byte-identical on POSIX.
- [x] **Step 6: Commit.** `Route safe opens, folder-relative writes and directory syncs through the platform seam`.

### Task 7: Owner-only credential files

**Depends on:** Task 1
**Parallel group:** B

**Files:**
- Modify: `agentflow/github_auth.py:234-235`, `agentflow/ghe_auth.py:241-242` and `agentflow/ado_auth.py:251-252`, each to `or not platform_compat.owner_only(before, path)` in place of the `st_uid`/`S_IMODE` pair. Also `agentflow/ghe_auth.py:338/:343` and `agentflow/ado_auth.py:444/:449` → `make_owner_only(path.parent, directory=True)` and `make_owner_only(path, directory=False)`.
- Test: `agentflow/tests/test_github_auth.py:277` retargeted to `monkeypatch.setattr(os, "getuid", lambda: other)` (the `test_ado_auth.py:231` form), with the assertion unchanged. `test_ghe_auth.py` and `test_ado_auth.py` run unchanged.

**Interfaces:**
- Consumes: `owner_only(info: os.stat_result, path: Path) -> bool`, `make_owner_only(path: Path, *, directory: bool) -> None` (Task 1). The `S_ISREG`, size and identity-tuple checks stay in each `_read_file`.

- [x] **Step 1: Retarget `test_github_auth.py:277`.** Run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_github_auth.py agentflow/tests/test_ghe_auth.py agentflow/tests/test_ado_auth.py --import-mode=prepend -q`. Expected: PASS (the stdlib patch already reaches today's code).
- [x] **Step 2: Route the six sites through the seam.**
- [x] **Step 3: Check that no rule-5 form is left.** Run `grep -nE 'os\.(getuid|geteuid)|os\.chmod\(path' agentflow/github_auth.py agentflow/ghe_auth.py agentflow/ado_auth.py`. Expected: no output.
- [x] **Step 4: Run the Step 1 command again, then lint.** Expected: PASS, `All checks passed!`.
- [x] **Step 5: Commit.** `Route the owner-only credential checks through the platform seam`.

### Task 8: Enforce the seam on the real tree, and catch stale patches

**Depends on:** Task 2, Task 3, Task 4, Task 5, Task 6, Task 7

**Files:**
- Modify: `agentflow/tests/test_invariants.py`

**Interfaces:**
- Consumes: `_rule5_hits` (Task 2).
- Produces:
  - `MOVED_POSIX = {"fcntl": frozenset({"flock", "LOCK_EX", "LOCK_NB", "LOCK_UN"}), "os": frozenset({"kill", "killpg", "getsid", "getpgid", "getpgrp", "getuid", "geteuid"}), "signal": frozenset({"SIGHUP"})}`.
  - `_stale_posix_patches(tree: ast.Module) -> list[tuple[int, str]]`. It finds `x.setattr(<alias>.<m>, "<attr>", …)` and `x.setattr("agentflow.<mod>.<m>.<attr>", …)` where `<alias>` is a local name for `agentflow.<mod>` (from `from agentflow import mod [as alias]`), `<mod>` isn't `platform_posix`, and `<attr>` is in `MOVED_POSIX[<m>]`. It returns `(line, "agentflow.<mod>.<m>.<attr>")`. The alias scan is a local copy of `test_host_seams._module_aliases` (tests aren't a package, so copy rather than import).

- [x] **Step 1: Write the tests.**
  - `test_no_engine_module_calls_posix_outside_the_seam`: `_rule5_hits(_sources(ENGINE)) == []`.
  - `test_the_posix_patch_scan_catches_stale_targets`: on a synthetic source it finds `monkeypatch.setattr(gates.fcntl, "flock", f)` and `monkeypatch.setattr("agentflow.agents.os.killpg", f)`, and does not find `monkeypatch.setattr(os, "killpg", f)`, `monkeypatch.setattr(platform_posix.os, "getuid", f)` or `monkeypatch.setattr(gates.os, "environ", f)`.
  - `test_no_test_patches_a_moved_posix_name`: over `agentflow/tests/*.py` (this file excluded), `_stale_posix_patches` finds nothing.
- [x] **Step 2: Run them and see them pass.** Run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_host_seams.py --import-mode=prepend -q`. Expected: PASS. If the real-tree test fails, the hit names the file and line a migration task missed: fix it in that file.
- [x] **Step 3: Check that the golden files are unchanged.** Run `git diff --stat main -- agentflow/tests/fixtures/explain/`. Expected: no output.
- [x] **Step 4: Lint, then commit.** `Enforce the platform seam on the engine and on test patches`.

### Task 9: Docs, changelog and version

**Depends on:** Task 8

**Files:**
- Modify: `ARCHITECTURES.md` (§5 module map: a row for `platform_compat` and `platform_posix`; §5.1: one entry each; §9: "Platform calls (locks, process trees, safe opens, owner-only files) go through `platform_compat` only; `test_invariants.py` rule 5 enforces it."), `CHANGELOG.md` (`### Changed` under `## [Unreleased]`: "POSIX calls go through one platform seam; no behaviour change"), `pyproject.toml` and `agentflow/pack.py` (`3.83` → `3.84`, or the next minor past `main`'s version if `main` has moved on).
- No feature-map entry and no §14 line (spec §8).

- [ ] **Step 1: Edit the docs and the changelog line.**
- [ ] **Step 2: Bump the version.** Raise the version in both files, rename `## [Unreleased]` to `## [3.84] - <date>`, and add a fresh empty `## [Unreleased]` above it.
- [ ] **Step 3: Verify.** Run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_feature_map.py --import-mode=prepend -q`, `bin/agentflow validate` (expect `0 warnings`), `bin/agentflow explain feature --module x` (output unchanged against `main`) and `uvx ruff@0.17.4 check .`. Expected: PASS, `0 warnings`, `All checks passed!`.
- [ ] **Step 4: Commit.** `Document the platform seam and release 3.84`.
