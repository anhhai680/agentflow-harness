# Power P2 (the dashboard's idle cost) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship slice P2's two parts that don't depend on the profile: the `AGENTFLOW_DASHBOARD_PROFILE` profiler (P2-C1) and the battery slowdown (P2-C2). Leave the idle fixes (a)–(d) deferred until a human records the profile.

**Architecture:** Each part goes in its own small module beside `dashboard.py`. `dashboard_profile.py` owns the profiler's lifetime and its file. `dashboard_power.py` owns the battery flag and its 60 s reader thread. `dashboard.py` (1,891 lines, already over the size limit) gets only the hook lines: one `with` in `_bring_up`, one thread start, one attribute, and three `scaled(...)` calls. Its growth is kept to the minimum (about +5 lines).

**Tech Stack:** Python 3.12+ stdlib (`cProfile`, `pstats`, `threading`, `tempfile`, `os.replace`), the shipped P1 `power_status.read_status`, the existing page JS (`main.js`). Tests use pytest and the node-based `js`/`js_async` helpers in `conftest.py`.

**Spec:** `docs/specs/agentflow-power-proposal.md` (approved): §6 "Slice P2", §Contracts P2-C1, P2-C2, P2-C3 and the resolved Q5–Q8. P1 shipped in #251 and is not in this plan.

**Decisions taken at plan time (the runner's answers):**
- **q1 = A.** This plan builds P2-C1 and P2-C2. Fixes (a)–(d) are Deferred tasks (Tasks 4–7) until a human records the 10-minute profile's top 10 in spec §6.1. A follow-up run then plans the fixes the profile names. Success criterion 6 (under 5% CPU) is not met by this plan.
- **q2 = A.** On Python 3.12+, `cProfile` is process-wide (`sys.monitoring`): a second `Profile().enable()` in another thread raises `ValueError: Another profiling tool is already active`. So P2-C1 uses **one process-wide `cProfile.Profile`**, enabled when the server starts and dumped once when it stops. It records every thread (handlers, SSE streams, background loops), and no `Stats.add` merge is needed. All the rest of P2-C1 stands. Task 1 corrects the spec's mechanism text.

## Global Constraints

- Engine dependencies stay stdlib + `pyyaml>=6`; no new third-party import (`test_invariants.py`).
- No project strings in engine files (`test_portability.py` DENYLIST).
- Keep every new source file well under 1,000 lines (aim 60–120). `dashboard.py` grows by at most about 5 lines across both tasks.
- P2-C3: no new route, no new SSE message type, no new `/api/*` field, no event-cursor change. For one run, each stream sends the same messages in the same order as today.
- P2-C1: unset or empty `AGENTFLOW_DASHBOARD_PROFILE` → no profiler and no cost; the server behaves byte for byte as without P2-C1.
- P2-C1 failure line, exactly: `agentflow: cannot write the dashboard profile to {path}`. One line, and the exit status is unchanged.
- P2-C2: on battery means `source == "battery"`; `ac` and `unknown` both count as not on battery. `AGENTFLOW_NO_KEEPAWAKE` does not affect the slowdown.
- P2-C2 doubles `SSE_POLL_S` (0.25 → 0.5), `REFRESH_EVERY_S` (60 → 120) and `/api/info`'s `board_refresh_s` (default 2 → 4). `SSE_PING_S`, `QUIET_EVERY_S` and `REMIND_EVERY_S` keep their values.
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!`. No new `# noqa`, `# type: ignore` or `# pragma: no cover` (the invariants baseline).
- Every PR bumps the version: 3.94 → **3.95** in both `pyproject.toml` and `agentflow/pack.py` (`ENGINE_VERSION`). If `main` has moved past 3.94, bump past it instead.

## Review Focus

1. **The profile path names an existing folder or a symlink.** The folder must be left untouched, and a symlink is replaced as a link, never followed. The server stops normally and prints the one failure line for the folder. (`safeio.replace_file` deletes a folder recursively, so it must **not** be used here.) Pinned in Task 1 by `test_a_folder_at_the_profile_path_is_left_alone` and `test_a_symlink_at_the_profile_path_is_replaced_not_followed`.
2. **Another profiler is already active** (a debugger, coverage on `sys.monitoring`): `enable()` raises `ValueError`. The dashboard must serve normally and print the one failure line at stop, and never crash at start. Pinned in Task 1 by `test_a_profiler_that_cannot_start_costs_one_line_at_stop`.
3. **Ctrl-C stops the server.** `KeyboardInterrupt` comes out of `serve_forever`, and the profile must still be written. Pinned in Task 1 by `test_ctrl_c_still_writes_the_profile`.
4. **The battery flips while a page has a stream open.** The stream must use the new poll interval from its next pass, not the value it saw when it opened. Pinned in Task 2 by `test_an_open_stream_follows_the_flag`.
5. **The power reader raises or hangs past its contract.** The battery thread must not die, and the flag must count as not on battery. Pinned in Task 2 by `test_a_reader_that_raises_counts_as_not_on_battery`.

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/dashboard_profile.py` (new, ~70 lines) | Reads `AGENTFLOW_DASHBOARD_PROFILE` once, runs one process-wide `cProfile.Profile` for the server's lifetime, and writes the stats file without following a symlink or deleting a folder | `PROFILE_ENV`, `profile_path`, `profiling`, `write_stats` (Task 1) | `dashboard.py` (`_bring_up`) |
| `agentflow/dashboard_power.py` (new, ~60 lines) | The server's one battery flag, refreshed by one thread every 60 s; scales an interval by 2 while on battery | `BATTERY_POLL_S`, `BATTERY_FACTOR`, `BatteryFlag`, `watch` (Task 2) | `dashboard.py` (`DashboardServer.__init__`, `_bring_up`, `_refresh_loop`, `/api/info`, the SSE loop) |
| `agentflow/dashboard.py` (modify) | Hook lines only | none new | (existing) |
| `agentflow/tests/test_dashboard_profile.py` (new) | P2-C1 tests | none | pytest |
| `agentflow/tests/test_dashboard_power.py` (new) | P2-C2 tests, including the page's `loadInfo` | none | pytest |

`dashboard_power.py` imports `agentflow.power_status` (shipped, C3: `read_status(platform=None) -> PowerStatus`, never raises) and `agentflow.power_rules.PowerStatus`. `dashboard_profile.py` imports only the stdlib. Neither imports `dashboard.py`, so there is no cycle.

No JS change: `main.js:262-270` already calls `loadInfo()` every 30 s, and `loadInfo` applies a changed `board_refresh_s` (`main.js:235`). The throttles read `boardRefreshMs` through a function on every call (`main.js:60-62`, `sessions.js:176`). Q8's "re-read every 60 s" therefore holds today. Task 2 pins it with tests and corrects the spec's stale "reads it once" text.

---

### Task 1: The dashboard profile (`AGENTFLOW_DASHBOARD_PROFILE`, P2-C1)

**Depends on:** none

**Files:**
- Create: `agentflow/dashboard_profile.py`
- Modify: `agentflow/dashboard.py` (`_bring_up`, lines 919-942: wrap the thread starts and the `serve_forever` try/finally in one `with`; import `dashboard_profile` in the `from agentflow import (...)` block at :164)
- Modify: `docs/feature-map.md` (new entry), `docs/agentflow-playbook.md` §12 (one table row), `ARCHITECTURES.md` §5 module map (one row), `docs/specs/agentflow-power-proposal.md` (§6.1, P2-C1, Q5 mechanism text, and q1's deferral in §6.2), `CHANGELOG.md` (`## [Unreleased]` → `### Added`)
- Test: `agentflow/tests/test_dashboard_profile.py`

**Interfaces:**
- Consumes: `dashboard._bring_up(server, announce, covers="")` (`dashboard.py:919`), `make_server(repo, cfg, host, port, token, ...)` (`dashboard.py:716`), `DashboardServer.close()` (`:690`), `refresh_round(server)` (`:872`), `info_numbers` (`:487`), conftest `flow_repo`.
- Produces:
  - `PROFILE_ENV: str = "AGENTFLOW_DASHBOARD_PROFILE"`
  - `profile_path(environ: Mapping[str, str] | None = None) -> str | None`: the value taken as given; `None` when it is unset or `""`. `environ=None` means `os.environ`.
  - `profiling(path: str | None) -> contextlib.AbstractContextManager[None]` (a `@contextlib.contextmanager`): with `None`, it does nothing, creates no `Profile` and writes nothing. With a path, it enables one `cProfile.Profile` on entry and, in its own `finally`, disables it and calls `write_stats`. It never raises out of entry or exit for profiling reasons. If `enable()` raises, the body still runs, and on exit the failure line is printed once and nothing is written.
  - `write_stats(profile: cProfile.Profile, path: str) -> bool`: dumps the stats to a `tempfile.mkstemp(dir=<the path's folder>)` file (mode 0600), then `os.replace(tmp, path)`. On any `OSError` or `ValueError` it removes the temp file, writes exactly `agentflow: cannot write the dashboard profile to {path}\n` to `sys.stderr` and returns `False`. It never uses `safeio.replace_file` (that one deletes a folder) and never follows a symlink at `path`. `os.replace` replaces the link itself and refuses a folder.

- [x] **Step 1: Write the failing tests** in `agentflow/tests/test_dashboard_profile.py`. Use a local `served` helper that builds `make_server(flow_repo.root, flow_repo.cfg, "127.0.0.1", 0, TOKEN)`, runs `dashboard._bring_up(server, announce=lambda _: None)` in a daemon thread, waits for the port, and stops it with `server.close()` + `join(5)`. Pure unit tests call the module directly.

```python
def test_profile_path_is_none_when_unset_or_empty():
    assert dashboard_profile.profile_path({}) is None
    assert dashboard_profile.profile_path({"AGENTFLOW_DASHBOARD_PROFILE": ""}) is None
    assert dashboard_profile.profile_path({"AGENTFLOW_DASHBOARD_PROFILE": "out.prof"}) == "out.prof"

def test_unset_creates_no_profiler(monkeypatch):
    monkeypatch.setattr(cProfile, "Profile", lambda *a, **k: pytest.fail("profiled"))
    with dashboard_profile.profiling(None):
        pass

def test_the_profile_covers_handler_and_background_threads(flow_repo, tmp_path, monkeypatch):
    out = tmp_path / "dash.prof"
    monkeypatch.setenv("AGENTFLOW_DASHBOARD_PROFILE", str(out))
    # serve, GET /api/info?token=… (a handler thread), wait until refresh_round has run once (a background loop), close
    names = {func[2] for func in pstats.Stats(str(out)).stats}
    assert "info_numbers" in names and "refresh_round" in names

def test_profiling_changes_no_response(flow_repo, tmp_path, monkeypatch):
    # /api/info body and headers with the variable unset equal those with it set (same server settings)

def test_ctrl_c_still_writes_the_profile(flow_repo, tmp_path, monkeypatch):
    # monkeypatch server.serve_forever to raise KeyboardInterrupt; _bring_up returns, announce saw "dashboard stopped",
    # and pstats.Stats(str(out)) loads

def test_a_folder_at_the_profile_path_is_left_alone(tmp_path, capsys):
    folder = tmp_path / "keep"; folder.mkdir(); (folder / "f").write_text("x")
    with dashboard_profile.profiling(str(folder)):
        pass
    assert (folder / "f").read_text() == "x"
    assert capsys.readouterr().err == f"agentflow: cannot write the dashboard profile to {folder}\n"
    assert [p.name for p in tmp_path.iterdir()] == ["keep"]  # no temp file left

def test_a_symlink_at_the_profile_path_is_replaced_not_followed(tmp_path):
    target = tmp_path / "target"; target.write_text("keep"); link = tmp_path / "link"; link.symlink_to(target)
    with dashboard_profile.profiling(str(link)):
        pass
    assert target.read_text() == "keep" and not link.is_symlink()
    pstats.Stats(str(link))

def test_a_missing_folder_costs_one_line(tmp_path, capsys):
    with dashboard_profile.profiling(str(tmp_path / "no" / "such" / "x.prof")):
        pass
    assert capsys.readouterr().err.count("cannot write the dashboard profile") == 1

def test_a_profiler_that_cannot_start_costs_one_line_at_stop(tmp_path, capsys, monkeypatch):
    def refuse(self): raise ValueError("Another profiling tool is already active")
    monkeypatch.setattr(cProfile.Profile, "enable", refuse)
    ran = []
    with dashboard_profile.profiling(str(tmp_path / "x.prof")):
        ran.append(1)
    assert ran == [1] and not (tmp_path / "x.prof").exists()
    assert capsys.readouterr().err == f"agentflow: cannot write the dashboard profile to {tmp_path / 'x.prof'}\n"
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_profile.py --import-mode=prepend -q`
Expected: FAIL (`ModuleNotFoundError: agentflow.dashboard_profile`)

- [x] **Step 3: Implement `agentflow/dashboard_profile.py`** with the Interfaces above. In `dashboard._bring_up`, read the variable once and wrap everything from the first `threading.Thread(...).start()` through the existing `try/except KeyboardInterrupt/finally` in `with dashboard_profile.profiling(dashboard_profile.profile_path()):`. The existing `finally` (`stopping.set()`, `server_close()`) runs first, then the profile is written. That covers `close()`, Ctrl-C and any other stop. Keep the module docstring short, and say in it why there is one process-wide profiler (Python 3.12+ `cProfile` is `sys.monitoring`-based and records every thread).

- [x] **Step 4: Run the tests and the dashboard suite slice that covers `_bring_up`**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_profile.py --import-mode=prepend -q`
Expected: PASS

- [x] **Step 5: Docs, in the same change**
  - `docs/feature-map.md`: a new entry `### \`dashboard-profile\`: Profile the dashboard's CPU` under "## Board and backlog", after `board`. Give it a **Files:** line (the `AGENTFLOW_DASHBOARD_PROFILE` environment variable and the stats file it names), a **See it work:** line (`AGENTFLOW_DASHBOARD_PROFILE=dash.prof agentflow dashboard`, Ctrl-C, then `python -m pstats dash.prof`; it keeps running, so it isn't unattended) and a **Code:** line ([dashboard_profile.py](../agentflow/dashboard_profile.py)). Do **not** add a **Commands:** line: `agentflow dashboard` already has its one owner (`board`).
  - `docs/agentflow-playbook.md` §12: one table row. Symptom: "The dashboard uses a lot of CPU while idle". Fix: run it with `AGENTFLOW_DASHBOARD_PROFILE=<file>`, stop it, and read the top cumulative entries with `python -m pstats <file>`. The file covers every server thread.
  - `ARCHITECTURES.md` §5: a row for `dashboard_profile.py` next to the dashboard rows.
  - `docs/specs/agentflow-power-proposal.md` (q2 = A, q1 = A): in §6.1, P2-C1's second bullet and Q5, replace "each … run under their own `cProfile.Profile` … merged with `pstats.Stats.add`" with one process-wide `cProfile.Profile` from start to stop. It records every server thread because Python 3.12+ `cProfile` is process-wide, and a second profiler raises `ValueError`. In §6.2, add one sentence: the fixes (a)–(d) wait for the recorded profile and a follow-up run (q1).
  - `CHANGELOG.md` `## [Unreleased]` → `### Added`: "`AGENTFLOW_DASHBOARD_PROFILE=<file>` profiles every dashboard thread with `cProfile` and writes the stats when the server stops."

- [x] **Step 6: Verify**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_profile.py agentflow/tests/test_feature_map.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
Expected: PASS
Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

- [x] **Step 7: Commit** (the runner commits): "Add AGENTFLOW_DASHBOARD_PROFILE to profile every dashboard thread"

---

### Task 2: The battery slowdown (P2-C2), and the version bump

**Depends on:** Task 1 (both edit `agentflow/dashboard.py`'s `_bring_up`)

**Files:**
- Create: `agentflow/dashboard_power.py`
- Modify: `agentflow/dashboard.py`: `DashboardServer.__init__` (:543-563, add `self.battery`), `_refresh_loop` (:884-887), `_bring_up` (one `threading.Thread` start next to the other loops), the `/api/info` handler (:1170-1184, the `board_refresh_s` value), the SSE loop's last line (:1782); import `dashboard_power` in the `from agentflow import (...)` block
- Modify: `docs/feature-map.md` (`board` entry: one sentence), `docs/agentflow-playbook.md` §12 (extend Task 1's row with the battery note), `ARCHITECTURES.md` §5 (one row), `docs/specs/agentflow-power-proposal.md` (Q8 and P2-C2: the page already re-reads `/api/info` every 30 s), `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`
- Test: `agentflow/tests/test_dashboard_power.py`

**Interfaces:**
- Consumes: `power_status.read_status(platform: str | None = None) -> PowerStatus` (C3, never raises, at most one `pmset` call with a 5 s timeout); `power_rules.PowerStatus(source, percent)`; `DashboardServer.stopping: threading.Event`; constants `SSE_POLL_S`, `REFRESH_EVERY_S`, `SSE_PING_S`, `QUIET_EVERY_S`, `REMIND_EVERY_S` (`dashboard.py:254-259`), unchanged.
- Produces:
  - `BATTERY_POLL_S: float = 60.0`, `BATTERY_FACTOR: float = 2.0`
  - `class BatteryFlag`:
    - `__init__(self, status: Callable[[], PowerStatus] | None = None) -> None`: `None` means `power_status.read_status`. It reads nothing at construction, and the flag starts as not on battery.
    - `on_battery: bool` (a read-only property).
    - `check(self) -> bool`: one read. It sets and returns `status().source == "battery"`, and any exception counts as `False`. It never raises.
    - `scaled(self, seconds: float) -> float`: `seconds * BATTERY_FACTOR` while on battery, else `seconds`.
  - `watch(flag: BatteryFlag, stopping: threading.Event, every: float = BATTERY_POLL_S) -> None`: `flag.check()` at once, then once per `stopping.wait(every)` until `stopping` is set. It returns with the server and never raises.
  - `DashboardServer.battery: BatteryFlag`, created in `__init__` and started by `_bring_up` only. A server that tests serve directly (`make_server` + `serve_forever`) never reads the power source and keeps today's timings.
  - Hook lines: `server.stopping.wait(server.battery.scaled(REFRESH_EVERY_S))`, `self.server.stopping.wait(self.server.battery.scaled(SSE_POLL_S))` (evaluated on every pass), and `"board_refresh_s": self.server.battery.scaled(refresh)`, applied after `info_numbers`' clamp, so 60 → 120 on battery. No other `/api/info` key changes.

- [x] **Step 1: Write the failing tests** in `agentflow/tests/test_dashboard_power.py`. Build a local server fixture as `test_dashboard.py:86-103` does (`make_server` + a `serve_forever` thread, `close()` on teardown), with `TOKEN = "k3y-" + "x" * 40`. A `Recording(threading.Event)` subclass, `Recording(set_on_wait: int | None = None)`, appends each `wait` timeout to `.waits` and sets itself on its `set_on_wait`-th wait. Set the flag in a test with `server.battery = BatteryFlag(lambda: PowerStatus("battery", 50)); server.battery.check()`.

```python
@pytest.mark.parametrize(("source", "on"), [("ac", False), ("unknown", False), ("battery", True)])
def test_the_flag_is_set_only_on_battery(source, on):
    flag = BatteryFlag(lambda: PowerStatus(source, 40))
    assert flag.on_battery is False  # nothing read before the first check
    assert flag.check() is on and flag.on_battery is on
    assert flag.scaled(0.25) == (0.5 if on else 0.25) and flag.scaled(60.0) == (120.0 if on else 60.0)

def test_a_reader_that_raises_counts_as_not_on_battery():
    answers = iter([PowerStatus("battery", 5)])
    flag = BatteryFlag(lambda: next(answers))  # the second read raises StopIteration
    assert flag.check() is True
    assert flag.check() is False and flag.scaled(2.0) == 2.0  # and check() did not raise

def test_watch_reads_at_once_then_every_minute_and_ends_with_stopping():
    reads = []
    stop = Recording(set_on_wait=2)  # records each wait's timeout and sets itself on its 2nd wait
    flag = BatteryFlag(lambda: reads.append(1) or PowerStatus("ac", None))
    watch(flag, stop)
    assert len(reads) == 2 and stop.waits == [60.0, 60.0]

def test_no_keepawake_does_not_switch_the_slowdown_off(monkeypatch):
    monkeypatch.setenv("AGENTFLOW_NO_KEEPAWAKE", "1")
    flag = BatteryFlag(lambda: PowerStatus("battery", 50))
    assert flag.check() is True

def test_api_info_serves_board_refresh_doubled_on_battery(served):
    # AC: board_refresh_s == 2.0; after the flag is set on battery: 4.0; every other key equal between the two answers

def test_a_60_s_board_refresh_becomes_120_on_battery(served_with_board_refresh_60):
    # dashboard.board_refresh_s: 60 in the pack → /api/info says 120.0 on battery (no re-clamp)

def test_an_open_stream_follows_the_flag(served):
    # server.stopping = Recording() before serving; open /api/events, read ": connected", let a few passes run,
    # set the flag on battery, let a few passes run; waits seen before the flip are 0.25, and after it 0.5

def test_the_refresh_loop_waits_twice_as_long_on_battery(served):
    # Recording that sets itself on its first wait; battery flag on; dashboard._refresh_loop(server)
    # → waits == [120.0]

def test_ping_quiet_and_reminder_timings_do_not_change():
    assert (dashboard.SSE_PING_S, dashboard.QUIET_EVERY_S, dashboard.REMIND_EVERY_S) == (15.0, 2.0, 60.0)
    # and _remind_loop on a battery server waits REMIND_EVERY_S (60.0), not 120.0

def test_bring_up_starts_one_battery_thread(flow_repo, monkeypatch):
    # count threads whose target is dashboard_power.watch after _bring_up starts: exactly 1, and none per stream
    # (open two /api/events streams; still 1); the fake reader is called once at start

@pytest.mark.skipif(NODE is None, reason="node is not on PATH")
def test_load_info_applies_a_changed_board_refresh():
    # the test_dashboard_js.py:4178-4190 pattern: extract loadInfo from main.js, api returns board_refresh_s 2 then 4;
    # boardRefreshMs is 2000 after the first call and 4000 after the second

def test_the_page_rereads_info_within_a_minute():
    source = (ENGINE / "dashboard_ui" / "main.js").read_text(encoding="utf-8")
    # the setInterval whose body calls loadInfo() has a period ≤ 60000 (today 30000)
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_power.py --import-mode=prepend -q`
Expected: FAIL (`ModuleNotFoundError: agentflow.dashboard_power`)

- [x] **Step 3: Implement `agentflow/dashboard_power.py`** and the `dashboard.py` hook lines from the Interfaces. Store the flag as a plain `bool` attribute: one assignment, read by other threads, needs no lock. Start the thread in `_bring_up` next to `_refresh_loop` (`threading.Thread(target=dashboard_power.watch, args=(server.battery, server.stopping), daemon=True).start()`), inside Task 1's `with` so the profile covers it. Do not start it per stream or per request.

- [x] **Step 4: Run the new tests and the existing dashboard tests that touch these lines**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_power.py agentflow/tests/test_dashboard_profile.py --import-mode=prepend -q`
Expected: PASS
Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py -k "sse or stream or info or refresh_round" --import-mode=prepend -q`
Expected: PASS (unchanged behaviour off battery)

- [x] **Step 5: Docs and the version bump**
  - `docs/feature-map.md` `board` entry: one sentence. On battery, the dashboard polls its event stream and refreshes the Board half as often (it checks the power source every minute; no setting). Add `[dashboard_power.py](../agentflow/dashboard_power.py)` to its **Code:** line.
  - `docs/agentflow-playbook.md` §12: in Task 1's row, add that on battery the stream poll, the 60 s refresh and the page's Board refresh double by themselves.
  - `ARCHITECTURES.md` §5: a row for `dashboard_power.py`.
  - `docs/specs/agentflow-power-proposal.md`: in Q8, P2-C2 and §Contracts needed, replace "today it reads it once, at load (`main.js:235`)" and "re-reads every 60 s" with: the page already re-reads `/api/info` every 30 s (`main.js:262-270`) and applies a changed value, so P2 needs no JS change.
  - `CHANGELOG.md`: `### Changed`: "On battery the dashboard polls its event stream, runs its background refresh and refreshes the Board half as often; it checks the power source every minute." Then rename `## [Unreleased]` to `## [3.95] - <today>` and add a fresh empty `## [Unreleased]` above it.
  - `pyproject.toml` `[project] version` and `agentflow/pack.py` `ENGINE_VERSION`: `"3.95"` (or the next number past `main`'s).

- [x] **Step 6: Verify**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_power.py agentflow/tests/test_packaging.py agentflow/tests/test_feature_map.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
Expected: PASS
Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

- [x] **Step 7: Commit** (the runner commits): "Halve the dashboard's polling and refresh rates on battery"

---

### Task 3: Record the profile (manual, after merge)

> **Deferred (needs a human on the target machine: a 10-minute profile with one browser tab and two active runs, spec §6.1; q1 = A).** Run `AGENTFLOW_DASHBOARD_PROFILE=dash.prof agentflow dashboard` with one tab open and two active runs for 10 minutes, stop it, and record `python -m pstats dash.prof` → `sort cumulative` → `stats 10` in spec §6.1. If (c) is named, also record the event types that should still refetch the Board or a run (P2-C3). Then a follow-up `feature` run plans Tasks 4–7.

**Depends on:** Task 1, Task 2

### Task 4: (a) One shared scanner thread for all SSE streams

> **Deferred (waits for Task 3's recorded profile; spec §6.2 "fix what the profile names", q1 = A).** If the profile names the per-stream scan (`dashboard.py:1753-1782`, `:1861-1865`), one server thread scans the runs directories each pass and every stream reads its result, instead of one scan per stream. Each stream's messages and order stay as today (P2-C3).

**Depends on:** Task 3

### Task 5: (b) Leave ended or archived runs out of the per-pass `stat`

> **Deferred (waits for Task 3's recorded profile; q1 = A).** If the profile names the `stat` of every log, runs whose state is ended or archived are skipped, and the runs directory's mtime shows when a run is new.

**Depends on:** Task 3

### Task 6: (c) Refetch the Board or a run only for event types that change a card

> **Deferred (waits for Task 3's recorded profile and the event-type list that P2-C3 requires in the spec before planning; q1 = A).** Changes `main.js:96-99` to mark the Board and the run dirty only for the recorded event types.

**Depends on:** Task 3

### Task 7: (d) Poll every 1 s while no run in the workspace is active

> **Deferred (waits for Task 3's recorded profile; q1 = A).** `SSE_POLL_S` becomes 1 s while no run is active, and it multiplies with Task 2's battery factor (2 s on battery, Q7) through `BatteryFlag.scaled`.

**Depends on:** Task 3, Task 2

---

## Self-review

- **Spec coverage:** P2-C1 → Task 1. P2-C2 → Task 2. P2-C3 (no route, field or message change) → Global Constraints, plus `test_profiling_changes_no_response`, the unchanged-key assertion in `test_api_info_serves_board_refresh_doubled_on_battery` and the existing stream tests in Task 2 Step 4. Q5 and q2 → Task 1 (one process-wide profiler, spec text corrected). Q6 → Task 1 Step 5 (feature map, playbook §12, tests). Q7 → Task 2's `scaled` calls and `test_ping_quiet_and_reminder_timings_do_not_change`. Q8 → Task 2's `/api/info` change and the JS tests. §6.1's measurement and §6.2's fixes → Tasks 3–7 (Deferred, q1). Success criterion 6 is not met by this plan (q1).
- **Security:** no request value reaches either module. The profile path comes only from the operator's own environment. It is written through a 0600 temp file and `os.replace`, never follows a symlink and never deletes a folder (Review Focus 1). The battery reader is P1's `read_status`: a fixed `pmset` argv and environment, no shell, and no repository bytes. No touched file is in the security overlay's `when_paths`.
