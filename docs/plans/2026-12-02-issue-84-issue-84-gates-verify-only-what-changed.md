# Issue 84: gates verify only what changed (G1, G3, G2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make slow gates visible while they run (G1), stop treating a timeout as a code failure (G3), and start fix rounds with the failing tests only, capping full runs at two per step (G2).

**Architecture:** `gates.py` streams each gate's output into its log as it arrives, records timeouts as `timed_out`, and reports a start through a callback the caller passes, so `gates.py` still writes no event. Two new modules hold the new rules: `gate_report.py` (pure, untrusted report and output parsing) and `gate_registry.py` (the machine-wide list of running full-tier gates, fail-open like `run_cap.py`). `lanes.py`'s step loop handles both, separately: a timeout waits, retries once, then stops `gate_timeout`; a failure runs the next round at the affected tier on the changed and failed paths before any full rerun. The running-gate line is derived in `views.py` from events and the log tail, and never stored.

**Tech Stack:** Python 3.12, stdlib plus `pyyaml` (engine), `xml.etree.ElementTree` (report parsing, after the DOCTYPE/ENTITY refusal), pytest with `fake_agent.py`, and the dashboard's plain JS (`dashboard_ui/*.js`).

**Spec:** `docs/agentflow-issue-84-proposal.md` (read it by section: `grep -n '^#'`). This run builds G1, G3 and G2 (decision q1). CI evidence, G4 and G5 are Deferred tasks below.

## Global Constraints

- Engine dependencies stay stdlib + `pyyaml>=6`. No new third-party import (ElementTree is stdlib).
- No project strings in the engine. `test_portability.py` must pass.
- The golden files `agentflow/tests/fixtures/explain/*.txt` stay byte-identical: `git diff --exit-code agentflow/tests/fixtures/explain/`.
- With no new key set, behaviour is unchanged apart from the streamed log, the `gate_started` events and the timeout handling (acceptance 1).
- "let the exit code alone decide a gate's result; read every report and log through `safeio`, inside the worktree; keep affected-tier results out of the evidence".
- "Never: resume an agent on a timeout; … parse a report with a DOCTYPE or ENTITY; … edit `.agentflow/**` in a run."
- `gates.py` emits no event itself. `gate_started` goes through a callback.
- `REPORT_MAX_BYTES = 16 * 1024 * 1024`. The `last:` excerpt reads at most the log's last 4 KiB, strips ANSI escapes and control characters, cuts to 60 characters and is quoted. The dashboard inserts it as text, never as HTML.
- `expected_s` is the median `duration_s` of the last 20 passing full-tier `gate_result`s with the same `cmd` across this repository's runs. It is null with fewer than 3, and null for an affected-tier start.
- `gate_timeout` is not in the engine's default `autonomy.resolve_kinds`. A timeout is never a `fix_attempt` and never counts against `defaults.fix_attempts`.
- A gate with `affected` runs at the full tier at most twice per step. A second full failure stops `exhausted_kind(step)` even with fix attempts left (q6).
- Every new config key (`gates.<name>.timeout_min`, `gates.<name>.report`) ships with a `_PROTECTED_KEYS` entry (`gates` is already protected: confirm it), `validate` checks, a `tests/test_config_edit.py` case and a playbook §14 line.
- `safeio.py` is a security-overlay path. Plan and review Task 6 with `security-and-hardening`.
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!`. `bin/agentflow validate` prints `0 warnings`.

## Review Focus

1. **A `gate_started` event between `gate_result`s breaks `full_suite_runs` batching** (`signals._full_suite_runs` closes a batch on any other event). Expect the count to stay unchanged. The test is in Task 5: `test_full_suite_runs_ignores_gate_started`.
2. **A gate whose output has no newline for a long time, or binary/invalid UTF-8 output, while streaming.** Expect the log to grow, the tail to stay bounded at `TAIL_MAX_BYTES`, and no crash. The test is in Task 4: `test_shell_streams_binary_and_unterminated_output`.
3. **A report path that is a symlink, a FIFO, a directory, or left over from an earlier run.** Expect the runner to remove it before the gate runs, give no paths for a non-regular file, never block, and never follow the link. The test is in Task 9: `test_report_symlink_fifo_and_stale_file_give_no_paths`.
4. **A pause or cancel during the timeout wait, and a registry entry left by a crashed runner.** Expect a pause or cancel to end the wait at once, with no retry, and a dead pid's entry not to count as running. The tests are in Task 7 (`test_timeout_wait_ends_on_pause`) and Task 2 (`test_running_skips_dead_pid_and_garbage`).
5. **A log line carrying terminal escapes, HTML or a very long line, shown as `last:`.** Expect it stripped, cut to 60 characters, quoted and rendered as text in the dashboard. The tests are in Task 6: `test_running_line_strips_escapes_and_cuts` and the `test_dashboard_js.py` case `running line is text`.

---

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/gate_report.py` (new) | The pure, untrusted-input rules of G2: the JUnit reader, the output path scanner, the size and DOCTYPE/ENTITY refusals, filtering to tracked and `affected.paths`-matched paths. Reads no file. | `REPORT_MAX_BYTES: int`, `MAX_FAILED_SHOWN = 20`, `failed_paths(report: bytes \| None, tail: str, tracked: Collection[str], patterns: Sequence[str]) -> list[str]` | `lanes.py` |
| `agentflow/gate_registry.py` (new) | The machine-wide list of running full-tier gates: one JSON file per gate under `<user_state_root>/gates_running/`, written with `safeio`, read fail-open. | `REGISTRY_DIR = "gates_running"`, `Entry` (frozen: `pid: int`, `repo: str`, `run: str`, `gate: str`, `started_at: str`, `path: Path`), `enter(repo: str, run: str, gate: str, root: Path \| None = None) -> Path \| None`, `leave(entry: Path \| None) -> None`, `running(exclude_run: str \| None = None, root: Path \| None = None) -> list[Entry]` | `gates.py` (enter/leave), `lanes.py` (running) |
| `agentflow/gates.py` | Streams output, keeps a bounded tail, sets `timed_out`, uses per-gate `timeout_min`, calls `on_start`, registers full-tier gates, removes and reads `report`. | See Tasks 4, 5 and 9 | (existing callers) |
| `agentflow/safeio.py` | Adds a bounded, no-follow tail read. | `read_tail(path: Path, limit: int) -> bytes \| None` | `views.py` |
| `agentflow/metrics.py` | The pure `expected_s` median, the slow-gate rule, and the reader of past passing durations. | `expected_gate_s(durations: Sequence[float]) -> float \| None`, `passing_durations(runs_root: Path, cmd: str) -> list[float]`, `slow_gates(expected: Mapping[str, float \| None], timeout_s: Mapping[str, float]) -> list[dict]` | `gates.py` (emitter), `doctor.py`, `views.py` |
| `agentflow/views.py`, `dashboard_ui/board.js` (+ the agents table's JS) | The running-gate line. | `running_gate(run: Run, events: list[dict], now: datetime) -> dict \| None`, `gate_line(info: dict) -> str` | `flow.py` via `board_table`/`agents_table`, the dashboard |
| `agentflow/lanes.py` | G3 settle (wait, retry, stop) and the G2 failed-first round with the two-full-run cap. | `_settle_timeouts`, `_failed_first`, `_full_failures` (Tasks 7, 9) | — |
| `agentflow/config.py` | `Gate.timeout_min`, `Gate.report`, validate, the `gate_timeout` stop kind. | Task 3 | — |

---

### Task 1: `gate_report.failed_paths`, the pure report and output reader

**Depends on:** none

**Files:**
- Create: `agentflow/gate_report.py`
- Test: `agentflow/tests/test_gate_report.py`

**Interfaces:**
- Consumes: `gates.path_matches(path, patterns)` if it is importable without a cycle; otherwise `fnmatch`-style matching identical to `_affected_paths`'s (read `gates.py:257`). `gates.MAX_AFFECTED_PATHS` (200).
- Produces: `REPORT_MAX_BYTES = 16 * 1024 * 1024`, `MAX_FAILED_SHOWN = 20`, `failed_paths(report: bytes | None, tail: str, tracked: Collection[str], patterns: Sequence[str]) -> list[str]`. The result is ordered, deduplicated, at most `MAX_AFFECTED_PATHS` long, and has every entry relative, tracked and matched by `patterns`. It never raises.

- [x] **Step 1: Write the failing tests** in `test_gate_report.py`, with `tracked = {"tests/test_a.py", "tests/pkg/test_b.py", "src/a.py"}` and `patterns = ["tests/**"]`:
  - `test_junit_file_attribute`: report `<testsuite><testcase file="tests/test_a.py" name="t"><failure/></testcase><testcase file="tests/pkg/test_b.py" name="u"/></testsuite>` gives `["tests/test_a.py"]` (a passing case gives nothing).
  - `test_junit_classname_longest_tracked_prefix`: `classname="tests.pkg.test_b.TestX"` with an `<error/>` child gives `["tests/pkg/test_b.py"]`.
  - `test_refuses_doctype_and_entity`: a report containing `<!DOCTYPE` or `<!ENTITY`, in any case, gives `[]` from the report, and falls back to the tail.
  - `test_malformed_or_oversized_report_falls_back_to_tail`: invalid XML, or `len(report) > REPORT_MAX_BYTES`, with tail `"FAILED tests/test_a.py::t - assert 1"` gives `["tests/test_a.py"]`.
  - `test_output_scanner_tracked_only`: tail mentioning `tests/test_a.py:12`, `/etc/passwd`, `../x.py`, `tests/missing.py` and `src/a.py` gives `["tests/test_a.py"]` (absolute, `..`, untracked and unmatched paths are dropped).
  - `test_report_wins_over_tail`: a report with failures ignores the tail's paths.
  - `test_capped`: 500 tracked failing files give exactly `MAX_AFFECTED_PATHS` paths.
  - `test_never_raises`: `failed_paths(b"\xff\xfe<", "\x00", set(), [])` returns `[]`.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gate_report.py --import-mode=prepend -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'agentflow.gate_report'`

- [x] **Step 3: Implement `agentflow/gate_report.py`.** Follow the spec's Code Style shape: `found = _from_report(report) if report and _readable(report) else []`, then `return _keep(found or _from_output(tail), tracked, patterns)`.
  - `_readable` refuses bytes over `REPORT_MAX_BYTES` and bytes containing `b"<!doctype"` or `b"<!entity"` (compared on `report.lower()`).
  - `_from_report` uses `xml.etree.ElementTree.fromstring` inside `try/except (ET.ParseError, ValueError)`.
  - `_from_output` scans for tokens matching `[\w./-]+\.\w+` with an optional `:line` or `::name` suffix.
  - `_keep` normalizes with `PurePosixPath`, drops absolute paths and any path with a `..` part, and keeps tracked, pattern-matched paths in first-seen order.

- [x] **Step 4: Run the tests and see them pass** (the same command). Expected: `8 passed`.

- [x] **Step 5: Commit**: `git add agentflow/gate_report.py agentflow/tests/test_gate_report.py`, with the message "Add gate_report, the pure reader of a gate's failed paths".

---

### Task 2: `gate_registry`, the machine-wide list of running full-tier gates

**Depends on:** none

**Files:**
- Create: `agentflow/gate_registry.py`
- Test: `agentflow/tests/test_gate_registry.py`

**Interfaces:**
- Consumes: `pack.user_state_root()`, `safeio.ensure_dir`, `safeio.write_new`, `safeio.read_bytes`, `safeio.remove`. Follow `run_cap.py`'s fail-open rules and its module docstring style.
- Produces: `REGISTRY_DIR = "gates_running"`, `Entry`, `enter`, `leave` and `running`, as in File Structure.
  - The entry file is `<pid>-<token_hex(4)>.json`, holding `{"pid", "repo", "run", "gate", "started_at"}`.
  - `enter` returns None on any failure, and says so once per process on stderr, like `run_cap._fail_open`.
  - `leave(None)` does nothing.
  - `running` skips files that are unreadable, over 4 KiB, not JSON or not regular, and entries whose pid is dead (`os.kill(pid, 0)` raising `ProcessLookupError`). It removes a dead pid's file and never raises.

- [x] **Step 1: Write the failing tests** (every call passes `root=tmp_path`):
  - `test_enter_running_leave`: `enter("r1", "run-a", "engine_tests")` then `running()` shows one entry with `gate == "engine_tests"` and `pid == os.getpid()`. After `leave(path)`, `running() == []`.
  - `test_running_excludes_own_run`: entries of `run-a` and `run-b`, and `running(exclude_run="run-a")` holds only `run-b`'s.
  - `test_running_skips_dead_pid_and_garbage`: a hand-written entry with pid `2**22 + 12345` (dead), a non-JSON file, a symlink to an entry and a FIFO are all skipped. The dead pid's file is removed, and `running()` returns within 1 s.
  - `test_symlinked_dir_fails_open`: with `gates_running` a symlink, `enter(...)` is None and `running()` is `[]`.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gate_registry.py --import-mode=prepend -q`
Expected: FAIL, module not found.

- [x] **Step 3: Implement `agentflow/gate_registry.py`.** Import only `pack` and `safeio` at module level, because `gates` will import it. Write the entry with `safeio.write_new(path, json.dumps(...), mode=0o600)`. Read it with `safeio.read_bytes(path, 4096)` inside `try/except (OSError, ValueError)`.

- [x] **Step 4: Run the tests and see them pass** (the same command). Expected: `4 passed`.

- [x] **Step 5: Commit**: `git add agentflow/gate_registry.py agentflow/tests/test_gate_registry.py`, with the message "Add the machine-wide registry of running full-tier gates".

---

### Task 3: the `timeout_min` and `report` gate keys, and the `gate_timeout` stop kind

**Depends on:** none

**Files:**
- Modify: `agentflow/config.py`:
  - the `Gate` dataclass (~666) and `_build_gates` (~1320);
  - the gate checks in `validate`, beside the `gate_timeout_min` check (~2562);
  - the stop-kind list that `autonomy.resolve_kinds` is validated against (~3453).
- Modify: `agentflow/config_edit.py`: confirm `gates` is in `_PROTECTED_KEYS`, and add it if not.
- Modify: `docs/agentflow-playbook.md` §14: two lines, `gates.<name>.timeout_min` and `gates.<name>.report`.
- Test: `agentflow/tests/test_config_edit.py`, `agentflow/tests/test_gates.py` (the config parsing and validate cases)

**Interfaces:**
- Produces:
  - `Gate.timeout_min: float | None = None` and `Gate.report: str | None = None`, both last in the dataclass with defaults, so existing constructors still work.
  - `"gate_timeout"` is a known stop kind, absent from the default `autonomy.resolve_kinds`.
  - `config.gate_timeout_s(cfg: Config, gate: Gate) -> float`, which returns `(gate.timeout_min or cfg.defaults.gate_timeout_min) * 60`.

- [ ] **Step 1: Write the failing tests**:
  - In `test_gates.py`:
    - `test_gate_timeout_min_and_report_parse`: a pack gate with `timeout_min: 90` and `report: build/junit.xml` loads as `Gate.timeout_min == 90` and `Gate.report == "build/junit.xml"`, and `gate_timeout_s` returns `5400`. A gate without them gives `defaults.gate_timeout_min * 60`.
    - `test_validate_gate_timeout_and_report`: `validate` reports these as errors: `timeout_min: 0`, `timeout_min: -1`, `timeout_min: "x"`, `timeout_min: true`, `report: /abs.xml`, `report: ../x.xml` and `report: .git/x.xml`. `report` without `affected` is a warning. A valid pair gives no finding.
    - `test_gate_timeout_not_default_resolve_kind`: `"gate_timeout" not in cfg.autonomy.resolve_kinds` on the fixture pack, and `resolve_kinds: [gate_timeout]` validates with no "unknown kind" error.
  - In `test_config_edit.py`, `test_gate_timeout_and_report_are_protected`: proposing a change to `gates.<name>.timeout_min` or `gates.<name>.report` through the Settings form is refused as protected (follow the existing protected-key case pattern).

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gates.py agentflow/tests/test_config_edit.py --import-mode=prepend -q`
Expected: the four new tests FAIL.

- [ ] **Step 3: Implement**:
  - The fields and their parsing in `_build_gates` (`_optional`).
  - `gate_timeout_s`.
  - The `validate` checks: an error for a non-number, a bool or a value ≤ 0; for `report`, an error for an absolute path, a `..` part or a first part `.git`; a warning for `report` set and `affected` unset.
  - `gate_timeout` added to the stop kinds.
  - The two playbook §14 lines:
    - "`gates.<name>.timeout_min`: this gate's timeout in minutes, overriding `defaults.gate_timeout_min`. It must be a positive number."
    - "`gates.<name>.report`: a JUnit XML file the gate writes, relative to the gate's cwd. The runner removes it before the gate runs and reads it after, to start fix rounds with the failed tests. It needs `affected`."

- [ ] **Step 4: Run the tests and see them pass** (the same command). Then run `bin/agentflow validate` and expect `0 warnings`.

- [ ] **Step 5: Commit** the changed files, with the message "Add per-gate timeout_min and report keys".

---

### Task 4: G1, stream a gate's output to its log, and mark a timeout `timed_out`

**Depends on:** Task 3

**Files:**
- Modify: `agentflow/gates.py`: `GateResult` (~87), `_shell` (~182), `_run_gate` (~340), `_run_resolved` (~443, the timeout)
- Modify: `agentflow/bug_eval.py`, only if it reads `GateResult` attributes this task renames (it reads `ran.timed_out` from another type: leave it alone)
- Test: `agentflow/tests/test_gate_live.py` (new)

**Interfaces:**
- Consumes: `config.gate_timeout_s` (Task 3), `safeio.open_append`, `safeio.write_text`.
- Produces:
  - `TAIL_MAX_BYTES = 64 * 1024`.
  - `GateResult.timed_out: bool = False`, which is true only on the `code is None` path; `exit_code` stays None there.
  - `GateResult.raw_tail: str = ""`: the last ≤ `TAIL_MAX_BYTES` bytes of output, decoded with `errors="replace"`.
  - `_shell(command, cwd, timeout_s, env, env_base, live, log: TextIO | None = None) -> tuple[int | None, str]`, where the returned `str` is now the bounded tail, not the whole output.

- [ ] **Step 1: Write the failing tests** in `test_gate_live.py`, using a tiny `Config` built like `test_gates.py` builds one:
  - `test_log_grows_while_gate_runs`: a gate `python -c "print('a', flush=True); import time; time.sleep(2); print('b')"` runs in a thread. Within 1.5 s the log exists, starts with `$ <run>\n` and contains `a`. After the gate ends it contains `b`.
  - `test_shell_streams_binary_and_unterminated_output`: a gate writes `b"\xff" * 200_000` with no newline and exits 0. The result passes, `len(raw_tail.encode()) <= TAIL_MAX_BYTES * 3` (the replacement characters can triple the size), and the log size is ≥ 200,000 bytes.
  - `test_timeout_sets_timed_out`: a gate `sleep 5` with `timeout_min: 0.02` gives `timed_out is True`, `exit_code is None`, `passed is False`, the reason `timed out after …`, and a log ending in `[agentflow: killed after …]`.
  - `test_per_gate_timeout_overrides_default`: with `defaults.gate_timeout_min: 0.02`, a gate with `timeout_min: 1` running `sleep 2` passes.
  - `test_log_symlink_refused`: a symlink planted at `<log_dir>/<gate>.log` gives a failed result whose reason starts `cannot write its log`, and the link target is unchanged.

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gate_live.py --import-mode=prepend -q`
Expected: FAIL (no `timed_out`, no streaming).

- [ ] **Step 3: Implement**:
  - `_run_gate` opens the log first with `safeio.open_append` after truncating it with `safeio.write_text(log_path, f"$ {gate.run}\n")`, then passes the handle to `_shell`.
  - `_shell` keeps `Popen(..., start_new_session=True)`. It reads `stdout` in a reader thread in 8 KiB chunks, appends each decoded chunk to the log and flushes it, and keeps a `bytearray` trimmed to `TAIL_MAX_BYTES`. The main thread `wait(timeout)`s, then calls `_kill_group` on timeout as today and joins the reader.
  - A log write that fails mid-run stops further writes, without killing the gate.
  - `_run_resolved` takes each gate's timeout from `gate_timeout_s(cfg, gate)` instead of `cfg.defaults.gate_timeout_min`.
  - `tail` stays the last `tail_lines` lines, now of the bounded tail.

- [ ] **Step 4: Run the tests and see them pass**, then the existing gate tests:

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gate_live.py agentflow/tests/test_gates.py agentflow/tests/test_bug_eval_security.py agentflow/tests/test_hardening.py --import-mode=prepend -q`
Expected: all pass.

- [ ] **Step 5: Commit**: `git add agentflow/gates.py agentflow/tests/test_gate_live.py`, with the message "Stream gate output to its log and mark timeouts".

---

### Task 5: the `gate_started` event, `expected_s`, and the registry calls

**Depends on:** Task 2, Task 4

**Files:**
- Modify: `agentflow/gates.py`:
  - `run_gates` (~410), `_run_resolved` (~443), `run_gates_reusing` (~544);
  - `record_results` (~634): it adds `timed_out: true` to a timed-out `gate_result`.
- Modify: `agentflow/metrics.py`: `expected_gate_s` and `passing_durations`.
- Modify: `agentflow/signals.py`: `_full_suite_runs` (~468) ignores `gate_started` and `gate_timeout_wait` events.
- Modify: `agentflow/state.py`: if its per-type required-fields table (~1092) lists event types, add `gate_started: ("key", "gate")` and `gate_timeout_wait: ("key",)`.
- Test: `agentflow/tests/test_gate_live.py`, `agentflow/tests/test_signals.py`

**Interfaces:**
- Consumes: `gate_registry.enter`/`leave` (Task 2), `pack.repo_id`, `command_digest` (`gates.py:216`).
- Produces:
  - `GateStart` (frozen dataclass in `gates.py`): `gate: str`, `tier: str`, `cmd: str`, `timeout_s: float`.
  - `run_gates(..., on_start: Callable[[GateStart], None] | None = None, run_id: str | None = None)`.
  - `started_emitter(run: Run, key: str) -> Callable[[GateStart], None]`. It emits `gate_started {key, gate, tier, cmd, timeout_s, expected_s}`, with `expected_s = expected_gate_s(passing_durations(run.dir.parent, cmd))` for a full-tier start and None for an affected one. It never raises: a failure only skips `expected_s`.
  - `metrics.expected_gate_s(durations: Sequence[float]) -> float | None`: the median of the last 20, or None for fewer than 3.
  - `metrics.passing_durations(runs_root: Path, cmd: str) -> list[float]`: the `duration_s` of each passing, non-skipped, full-tier `gate_result` with that `cmd`, across every run's `events.jsonl`, ordered by `ts`. A reused result is never counted.

- [ ] **Step 1: Write the failing tests**:
  - In `test_gate_live.py`:
    - `test_on_start_fires_after_resource_lock`: two gates sharing a `resource` each fire `on_start` once, with the second only after the first ends (record the timestamps). `cmd == command_digest(...)` of each.
    - `test_run_gates_reusing_emits_gate_started`: a run gets `gate_started` before its `gate_result`, with `expected_s is None` for a fresh repository.
    - `test_expected_s_median_of_last_20`: `expected_gate_s([1,2,3]) == 2`, `expected_gate_s([5,5]) is None`, and with 25 durations only the last 20 count. `passing_durations` skips failed, skipped, affected-tier and other-`cmd` results.
    - `test_registry_holds_full_tier_only`: while a full-tier gate sleeps, `gate_registry.running()` holds it. An affected-tier run registers nothing. After the run, the registry is empty.
  - In `test_signals.py`, `test_full_suite_runs_ignores_gate_started`: events with `gate_started` interleaved before each `gate_result` of a full verify batch give `full_suite_runs == 1`.

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gate_live.py agentflow/tests/test_signals.py --import-mode=prepend -q`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement**:
  - In `_run_resolved.run()`, once the resource lock is held: call `on_start(GateStart(...))` inside `try/except Exception`. Then, for tier `full` only, `entry = gate_registry.enter(repo_id, run_id or "", gate.name)`, and `try/finally: gate_registry.leave(entry)` around `_run_one`.
  - `run_gates_reusing` passes `on_start=started_emitter(run, key)` and `run_id=run.id`.
  - `record_results` adds `timed_out=True` only when set.

- [ ] **Step 4: Run the tests and see them pass**, plus `test_gates.py` (the same command, with `agentflow/tests/test_gates.py` added). Expected: all pass.

- [ ] **Step 5: Commit** the changed files, with the message "Emit gate_started with the expected duration and register running gates".

---

### Task 6: the running-gate line in `status`, `agents` and the run card

**Depends on:** Task 5

Security overlay: `safeio.py` changes, so plan and review this task with `security-and-hardening`.

**Files:**
- Modify: `agentflow/safeio.py`: `read_tail`, and its line in the module docstring.
- Modify: `agentflow/views.py`:
  - `running_gate` and `gate_line`;
  - `_card` (~340) and `_agent_row` (~653) get a `running_gate` field;
  - `board_table` (~975) and `agents_table` (~1007) print `gate_line` under the run's row.
- Modify: `agentflow/dashboard_ui/board.js` (the run card), and the JS that renders the agents table.
- Test: `agentflow/tests/test_views.py`, `agentflow/tests/test_dashboard_js.py`, `agentflow/tests/test_hardening.py` (`read_tail`)

**Interfaces:**
- Consumes: `gate_started` and `gate_result` events (Task 5), `Run.gate_log_dir(key)` (`state.py:1424`), and `views._alive(pid)` for the runner's pid (the field `views` already uses for a live run).
- Produces:
  - `safeio.read_tail(path: Path, limit: int) -> bytes | None`: the last `limit` bytes of a regular file, never through a symlink and never blocking. None when the file is missing. `SymlinkRefused` for a symlink, `ValueError` when it is not a regular file.
  - `views.running_gate(run, events, now) -> dict | None`, returning `{"key", "gate", "tier", "elapsed_s", "timeout_s", "expected_s", "last"}`. The entry is the last `gate_started` with no later `gate_result` of the same `key` and `gate`, while the runner is alive. Otherwise None.
  - `views.gate_line(info: dict) -> str`, e.g. `engine_tests · full · 63 / 90 min · ~70 min expected · last: "[ 91%]"`. It leaves out the `~… expected` part when `expected_s` is None, and the `last:` part when `last` is empty.

- [ ] **Step 1: Write the failing tests**:
  - In `test_hardening.py`, `test_read_tail_refuses_symlink_and_fifo`: a symlink raises `SymlinkRefused`, a FIFO raises `ValueError` without blocking, a missing file gives None, and a 10 KiB file with `limit=4096` gives its last 4096 bytes.
  - In `test_views.py`:
    - `test_running_gate_line`: events `gate_started{key:"verify/verify", gate:"engine_tests", tier:"full", timeout_s:5400, expected_s:4200}` 63 min before `now`, and the log's last line `[ 91%]`. `gate_line(...)` is `engine_tests · full · 63 / 90 min · ~70 min expected · last: "[ 91%]"`.
    - `test_running_gate_gone_after_result`: a later `gate_result` for the same key and gate gives None, and so does a dead runner pid.
    - `test_running_line_strips_escapes_and_cuts`: a last line `"\x1b[31m<b>" + "x"*200 + "\x07"` gives a `last` with no ESC, BEL or other control character, at most 60 characters long, and `gate_line` quotes it.
    - `test_board_and_agents_tables_show_running_gate`: `board_table` and `agents_table` contain the line.
  - In `test_dashboard_js.py`, `running line is text`: a card whose `running_gate.last` is `<img src=x onerror=alert(1)>` renders it via `textContent`, so no `img` element exists.

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_views.py agentflow/tests/test_dashboard_js.py agentflow/tests/test_hardening.py --import-mode=prepend -q`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement**:
  - `read_tail` follows `read_bytes`'s pattern (`_open(path, os.O_RDONLY)`, `fstat` regular, `seek(max(0, size - limit))`).
  - `running_gate` reads `run.gate_log_dir(key) / f"{gate}.log"` with `read_tail(..., 4096)` inside `try/except (OSError, ValueError)`, so an unreadable log gives `last = ""`. It takes the last non-empty line and removes ANSI CSI/OSC sequences, then every character with `unicodedata.category(c)[0] == "C"`, then cuts to 60 characters.
  - The JS builds the line with `textContent` only.

- [ ] **Step 4: Run the tests and see them pass** (the same command). Expected: all pass.

- [ ] **Step 5: Commit** the changed files, with the message "Show the running gate in status, agents and the run card".

---

### Task 7: G3, a timeout waits for other gates, retries once, then stops `gate_timeout`

**Depends on:** Task 2, Task 3, Task 5

**Files:**
- Modify: `agentflow/lanes.py`:
  - the step loop's gate block (~1102-1120);
  - `_failed_gates` (~1393): it returns `list[GateResult] | None`;
  - new `_settle_timeouts`;
  - `_idle_s` (~1129).
- Modify: `agentflow/flow_control.py`: `_prerun_gates` (~592). A timed-out result never goes into `fix_first`, and the step's own gate run after the session settles it.
- Test: `agentflow/tests/test_gate_timeout.py` (new), using `fake_agent.py` and a gate that sleeps past a small `timeout_min`.

**Interfaces:**
- Consumes:
  - `GateResult.timed_out` (Task 4);
  - `gate_registry.running(exclude_run=run.id)` (Task 2);
  - `config.gate_timeout_s` (Task 3);
  - `record_results` (Task 5);
  - `self._wait_until`-style halting (`halted(self.run.refresh()["status"])`).
- Produces:
  - `lanes.TIMEOUT_POLL_S = 10.0` (tests monkeypatch it).
  - `Executor._settle_timeouts(sr: _StepRun, results: list[GateResult], tree: str) -> list[GateResult] | None`. It returns the results with each timed-out gate replaced by its retry result, or None when it stopped the step (`gate_timeout`) or the run was paused or cancelled during the wait.
  - The event `gate_timeout_wait {key, gates, waited_on, max_wait_s}`. Here `waited_on` is a list of `"<repo>/<run>/<gate>"`, and `max_wait_s` is the largest `gate_timeout_s` of the timed-out gates (q5).
  - The stop kind `gate_timeout`, whose summary names each gate, its timeout and the gates waited on.

- [ ] **Step 1: Write the failing tests** in `test_gate_timeout.py`:
  - `test_timeout_retries_once_without_fix_session`: the gate times out once, then passes, using a marker file. The step finishes `done`. The events hold one `gate_result` with `timed_out: true`, one `gate_timeout_wait` and a passing retry, and no `fix_attempt`. The fake agent was called once.
  - `test_second_timeout_stops_gate_timeout`: the gate always times out. The run stops with kind `gate_timeout`, the summary names the gate and its timeout, and there is no `fix_attempt` and no second agent call (acceptance 3).
  - `test_timeout_waits_for_running_gates`: a registry entry of another live pid exists (the test's own child process `sleep 3`). `waited_on` names it, and the retry starts only after that entry leaves, or after `max_wait_s`.
  - `test_timeout_wait_ends_on_pause`: the run is paused (status set through `run_control`) during the wait. There is no retry, and the step returns without a `gate_timeout` stop.
  - `test_timeout_does_not_use_fix_attempts`: with `defaults.fix_attempts: 0`, a timeout followed by a passing retry still finishes `done`.
  - `test_prerun_timeout_is_not_fix_first`: a `gates_first` step whose prerun gate times out starts its session normally, not in the fix loop.
  - `test_idle_s_covers_longest_gate_timeout`: a pack gate with `timeout_min: 120` makes `_idle_s()`'s tool limit ≥ `120*60`.
  - `test_gate_timeout_not_auto_resolved`: with the default `autonomy.resolve_kinds`, a `gate_timeout` stop opens no resolver session.

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gate_timeout.py --import-mode=prepend -q`
Expected: FAIL.

- [ ] **Step 3: Implement**:
  - `_failed_gates` records the first results (with `timed_out`). If any result timed out, it calls `_settle_timeouts`, which:
    1. snapshots `running(exclude_run=self.run.id)`;
    2. emits `gate_timeout_wait`;
    3. polls every `TIMEOUT_POLL_S` until no snapshotted entry is still running, `max_wait_s` passes, or the run is halted (then returns None);
    4. reruns only the timed-out gate names once, with `run_gates_reusing` at the same `tier`/`changed`, and records them;
    5. if any retry `timed_out`, calls `self._stop(sr, "gate_timeout", summary)` and returns None.
  - In the step loop, `failed is None` returns `"stopped"`.
  - Timed-out results never reach the `fix_attempt` branch.
  - `_idle_s` uses `max(cfg.defaults.gate_timeout_min, *(g.timeout_min or 0 for g in cfg.gates.values())) * 60`.

- [ ] **Step 4: Run the tests and see them pass**, plus the step-loop suite:

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gate_timeout.py agentflow/tests/test_agent_step.py --import-mode=prepend -q`
Expected: all pass.

- [ ] **Step 5: Commit** the changed files, with the message "Wait and retry a timed-out gate instead of starting a fix session".

---

### Task 8: `doctor` and `metrics` warn when a gate's median is above 70 % of its timeout

**Depends on:** Task 3, Task 5

**Files:**
- Modify: `agentflow/metrics.py`: `slow_gates`.
- Modify: `agentflow/doctor.py`: `_gate_checks` (~442) adds a `gate_time:<name>` warning check.
- Modify: `agentflow/views.py`: `metrics_view` (~888) adds `slow_gates`, and `metrics_table` (~1063) prints them.
- Test: `agentflow/tests/test_doctor.py`, `agentflow/tests/test_views.py`

**Interfaces:**
- Consumes: `metrics.passing_durations`, `metrics.expected_gate_s` (Task 5), `config.gate_timeout_s` (Task 3), `command_digest`.
- Produces:
  - `metrics.SLOW_GATE_SHARE = 0.7`.
  - `metrics.slow_gates(expected, timeout_s) -> list[dict]`, returning `[{"gate", "expected_s", "timeout_s"}]` for each gate with `expected_s > 0.7 * timeout_s`, sorted by gate name.

- [ ] **Step 1: Write the failing tests**:
  - `test_slow_gates_rule` (in `test_views.py`): `slow_gates({"a": 71.0, "b": 70.0, "c": None}, {"a": 100, "b": 100, "c": 100}) == [{"gate": "a", "expected_s": 71.0, "timeout_s": 100}]`.
  - `test_doctor_warns_slow_gate` (in `test_doctor.py`): seed three runs' `events.jsonl` with passing full-tier results of 80 s for a gate whose timeout is 100 s. `run_checks` holds a `gate_time:<name>` warning whose message names the median, the timeout and `gates.<name>.timeout_min`. With 60 s results there is no such check.
  - `test_metrics_table_warns_slow_gate`: `metrics_table` prints the same warning.

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor.py agentflow/tests/test_views.py --import-mode=prepend -q`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement** `slow_gates`, the doctor check (a warning-level `Check`, never a failure), and the metrics view field and table line. Both read this repository's runs root, the same one `views.list_runs(repo)` reads.

- [ ] **Step 4: Run the tests and see them pass** (the same command). Expected: all pass.

- [ ] **Step 5: Commit** the changed files, with the message "Warn when a gate's median duration nears its timeout".

---

### Task 9: G2, fix rounds start with the failed tests, at most two full runs per step

**Depends on:** Task 1, Task 3, Task 4, Task 7

**Files:**
- Modify: `agentflow/gates.py`, `_run_gate`:
  - Before the gate runs, `safeio.remove(run_dir / gate.report)` when `report` is set and the path resolves inside `run_dir` (otherwise it is left alone and gives no paths).
  - After the gate, `GateResult.report = safeio.read_bytes(..., gate_report.REPORT_MAX_BYTES)` inside `try/except (OSError, ValueError)`, then the file is removed again.
- Modify: `agentflow/lanes.py`:
  - `_StepRun` (~591) gains `failed_paths: dict[str, list[str]]`;
  - `_failed_gates` (~1393);
  - the `fix_attempt` emit (~1112);
  - new `_failed_first` and `_full_failures`.
- Test: `agentflow/tests/test_gate_report.py` (the gates.py report I/O), `agentflow/tests/test_agent_step.py` (the loop)

**Interfaces:**
- Consumes:
  - `gate_report.failed_paths`, `REPORT_MAX_BYTES`, `MAX_FAILED_SHOWN` (Task 1);
  - `GateResult.raw_tail` (Task 4);
  - `Gate.report` (Task 3);
  - `_settle_timeouts` (Task 7);
  - `changed_paths(worktree, a, b)` (already imported in lanes);
  - `run_gates(..., tier="affected", changed=...)` and `_affected_paths` (`gates.py:257`).
- Produces:
  - `GateResult.report: bytes | None = None` (`field(default=None, repr=False, compare=False)`).
  - `Executor._full_failures(sr, gate: str) -> int`: the full-tier, failed, not-skipped, not-timed-out `gate_result`s of `gate` at `sr.key` since the step's latest `step_started` (by `seq`), so the count survives a restart.
  - `Executor._failed_first(sr, failed: list[GateResult], tree: str) -> list[GateResult] | None`: the affected-tier round. It returns the failed affected results, or None when it ran nothing or everything passed.
  - `fix_attempt` gains `failed_paths: {<gate>: {"count": n, "paths": [first MAX_FAILED_SHOWN]}}`.

- [ ] **Step 1: Write the failing tests**:
  - In `test_gate_report.py` (gates.py I/O):
    - `test_report_symlink_fifo_and_stale_file_give_no_paths`: a stale report file is removed before the gate runs. A gate that writes a symlink, a FIFO, or a directory at `report` gives `report is None` without blocking or following it. A report path `../x.xml` (refused by validate; built directly here) is never read or removed.
    - `test_report_read_and_removed`: a gate writing a JUnit file gives `GateResult.report` with those bytes, and the file is gone afterwards.
  - In `test_agent_step.py`, with a pack gate `tests` that has `affected: {command: "... {paths}", paths: ["tests/**"]}` and `report`:
    - `test_fix_round_runs_failed_tests_first`: the first full run fails with a report naming `tests/test_a.py`. After the fix attempt, the next gate run is `tier: "affected"` on `tests/test_a.py` plus the paths changed since the failing tree. The `fix_attempt` event carries `failed_paths == {"tests": {"count": 1, "paths": ["tests/test_a.py"]}}`.
    - `test_affected_failure_skips_full_run`: the affected round fails. The next fix prompt carries its output, and no full-tier `gate_result` is recorded for that round.
    - `test_affected_pass_runs_full_set`: the affected round passes, then the whole gate set runs at the full tier (reuse allowed) and the step finishes `done`.
    - `test_second_full_failure_stops_exhausted`: two full-tier failures with `fix_attempts: 5` stop the step with `exhausted_kind(step)` after the second (acceptance 4).
    - `test_fix_attempts_run_out_in_affected_rounds`: with `fix_attempts: 1` and the affected round still failing, the step stops `exhausted_kind(step)`.
    - `test_no_affected_or_no_paths_runs_full`: a gate without `affected`, or a round with no paths, runs the full tier as today.
    - `test_bad_report_falls_back_to_tail`: a DOCTYPE report and an output tail naming `tests/test_a.py` give that path (acceptance 5: no crash).
    - `test_affected_results_not_evidence`: an affected-tier pass is never reused as a full-tier pass by `reusable_passes` (keep the existing guard, and pin it).

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gate_report.py agentflow/tests/test_agent_step.py --import-mode=prepend -q`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement**:
  - In the step loop, before a fix attempt, compute `sr.failed_paths[g]` for each failed full-tier result `r` whose gate has `affected`, with `failed_paths(r.report, r.raw_tail, tracked, gate.affected.paths)`. `tracked` comes from `git ls-files -z` with `HARDENED`, run once per round.
  - After the fix session, when `sr.fixes > 0` and the gates the last fix named are G2 gates, `_failed_gates` first calls `_failed_first`:
    - Its paths are the union of `changed_paths(worktree, <tree of the latest full failure>, tree)` and `sr.failed_paths[g]`, filtered by `_affected_paths`. The fallback for `sr.failed_paths` is the last `fix_attempt` event's `failed_paths`.
    - It runs `run_gates(..., tier="affected", changed=paths)` and records the results with `tier="affected"`.
    - A non-empty failure goes to the fix loop as `failed` without a full run.
  - Before any full run of a G2 gate, if `_full_failures(sr, g) >= 2` was reached by the run that just failed, stop `exhausted_kind(sr.step)` with the summary `"<gate> failed its full run twice in this step."` and the gate report.
  - A timed-out result goes through `_settle_timeouts` first, never through G2.

- [ ] **Step 4: Run the tests and see them pass**, plus Task 7's:

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gate_report.py agentflow/tests/test_agent_step.py agentflow/tests/test_gate_timeout.py agentflow/tests/test_gates.py --import-mode=prepend -q`
Expected: all pass.

- [ ] **Step 5: Commit** the changed files, with the message "Start fix rounds with the failed tests and cap full runs at two per step".

---

### Task 10: the docs, the changelog, the version, and the whole-change checks

**Depends on:** Task 1, Task 2, Task 3, Task 4, Task 5, Task 6, Task 7, Task 8, Task 9

**Files:**
- Modify: `docs/agentflow-playbook.md`:
  - §10: the running-gate line in `status`/`agents`;
  - §12: "A gate timed out" (wait, retry once, `gate_timeout`, raise `gates.<name>.timeout_min`), and reading the running-gate line;
  - §14: already done in Task 3, so check it.
- Modify: `ARCHITECTURES.md`: §5 (the `gate_report.py` and `gate_registry.py` rows) and §6 (the gate step: streaming, the timeout settle, the failed-first round).
- Modify: `CLAUDE.md`: the engine-architecture bullets for `gate_report.py` and `gate_registry.py`, and `gate_timeout` among the stops.
- Modify: `CHANGELOG.md`: under `## [Unreleased]`, `Added` (live gate output and the running-gate line; `gates.<name>.timeout_min` and `report`; failed-first fix rounds) and `Changed` (a gate timeout waits and retries instead of starting a fix session; at most two full runs per step for a gate with `affected`).
- Modify: `pyproject.toml` and `agentflow/pack.py`: version `3.29` → `3.30`, or past whatever `main` holds then. Rename `[Unreleased]` to `## [3.30] - <date>` and add a fresh `## [Unreleased]`.
- Modify: `agentflow/pack_fix.py`, only if a task dropped or reworded engine prompt text (none is planned).

- [ ] **Step 1: Run the packaging and portability tests** after the version bump:

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_packaging.py --import-mode=prepend -q`
Expected: all pass.

- [ ] **Step 2: Run the spec's checks**:

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gates.py agentflow/tests/test_gate_live.py agentflow/tests/test_gate_timeout.py agentflow/tests/test_gate_report.py agentflow/tests/test_gate_registry.py --import-mode=prepend -q`
Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_agent_step.py agentflow/tests/test_views.py agentflow/tests/test_config_edit.py agentflow/tests/test_doctor.py agentflow/tests/test_signals.py --import-mode=prepend -q`
Run: `uvx ruff@0.17.4 check .`, and expect `All checks passed!`
Run: `bin/agentflow validate`, and expect `0 warnings`
Run: `git diff --exit-code agentflow/tests/fixtures/explain/`, and expect exit 0

- [ ] **Step 3: Commit** the docs, changelog and version files, with the message "Document live gates, gate timeouts and failed-first fix rounds".

---

### Task 11: CI evidence for `verify` (`verify.evidence: ci`)

**Depends on:** Task 10

> **Deferred (built by a later run of this spec, decision q1).** It covers `verify.evidence` local|ci, `verify.ci_checks`, `verify.ci_paths` (the floor `.github/workflows/**`), the `waiting_ci` state, the `ci_evidence`, `ci_evidence_missing` and `ci_evidence_fallback` events, `ci.fix` at the affected tier, and `full_suite_runs` counting a `ci_evidence` as one full run. See the spec's CI evidence section and decisions 7-10.

### Task 12: G4, `ci.early_pr_after` defaults to `verify`

**Depends on:** Task 11

> **Deferred (built by a later run of this spec, decision q1).** A pack without `early_pr_after` opens its draft after `verify`.

### Task 13: G5, starters ship `affected` and a report

**Depends on:** Task 10

> **Deferred (built by a later run of this spec, decision q1).** The `python-uv` starter gets `affected` (`uv run pytest -q {paths}`) and a `--junitxml` report; `detect` proposes a parallel-runner flag; playbook §12 "Slow test gates".

---

## Self-review

1. **Spec coverage.** Each part of the spec has a task:
   - G1: streaming (4), the bounded tail (4), `gate_started` and `expected_s` (5), and the running line in status/agents/card with a safe excerpt (6).
   - G3: `timed_out` (4); `timeout_min` (3, 4); the registry (2, 5); wait, retry, `gate_timeout` and no `fix_attempt` (7); not in `resolve_kinds` (3, 7); the 70 % warnings (8); `_idle_s` (7).
   - G2: the report keys (3); report remove and read (9); `failed_paths` (1); the affected round, the two-full-run cap and the exhaustion (9); `fix_attempt.failed_paths` (9).
   - Signals (5). Docs and changelog (10). CI evidence, G4 and G5 are Deferred (11-13).
2. **Step scan.** Each step names its test, signature, file and spec value. No step says "handle edge cases": each edge case is a named test.
3. **Type consistency.** These are used the same way in every task: `GateResult.timed_out`, `raw_tail` and `report`; `GateStart`; `gate_timeout_s`; `gate_registry.running(exclude_run=)`; `failed_paths(report, tail, tracked, patterns)`; `_settle_timeouts` and `_failed_first` returning None to stop.
4. **Review Focus.** Each of the five lines has its test in the owning task (5, 4, 9, 7/2, 6).
5. **Proportion.** The plan holds signatures, test names and assertions. Only the order of the settle steps is written out, since no signature determines it.
