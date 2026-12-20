# Spec: power: let a laptop sleep on battery, and let go of keep-awake at a battery floor

Status: approved

**Depends on:** none

Module `power`. The input is a battery investigation on a macOS laptop (2026-12-20): the battery went from 100% to
0% overnight (02:57 → 08:32) while agentflow runs were working. This spec does three things:

- It says which part of that drain agentflow caused (§Findings).
- It designs the fix the user asked for (§Design, slice P1): on battery, keep-awake is **off by default**. A
  Settings switch turns it on, and even then the runner lets go of it at **10% battery**.
- It records two more agentflow costs found along the way. Slice P2 is the dashboard's CPU. F3, the full test
  suite running inside runs, needs its own issue.

In short:

- Today `keepawake.holding()` runs `caffeinate -i -w <runner pid>` for as long as a runner advances
  (`keepawake.py:41-42`, `pipeline.py:381`, `pr_sync_run.py:262`). `-i` blocks idle sleep on battery as well as on
  AC, so a run left going on an unplugged laptop keeps it awake until the battery is empty.
- After P1 the runner checks the power source when it takes the hold and then every 60 s. On AC it holds, as today.
  On battery it holds only when `power.keep_awake_on_battery` is on (default **off**) and the battery is above
  `power.battery_floor_pct` (default **10**). Otherwise it lets go and the OS sleeps the machine as usual. A
  sleeping machine pauses the run; nothing fails, and the run carries on when the machine wakes.
- Both keys are personal settings: the user file and the Settings page's *Your settings → Power* section. A change
  applies to running runs within one poll, with no restart.

Slice P1 is specified for implementation in `docs/specs/agentflow-issue-248.md`.

## Objective

**Who benefits:** anyone who leaves agentflow running on a laptop. Today the default drains the battery to empty,
and deep discharges wear the battery out.

**What "done" means:** with the defaults, unplugging a laptop that has a run working lets the machine idle-sleep
within about 60 s. With the switch on, the machine stays awake on battery until the battery reaches the floor, then
idle-sleeps. On AC, and on a machine with no battery, nothing changes.

## Findings (measured on 2026-12-20, at commit `89b524fb`)

### F1. Keep-awake holds on battery: the root cause of the drain (fixed by P1)

- `pmset -g assertions` shows `caffeinate` (PID 80411) holding `PreventUserIdleSystemSleep` "on behalf of Process
  ID 80405". PID 80405 is `flow.py resume 20261220-0958-feature-issue-228-…`. A second run (PID 8409,
  `20261220-1019-bug-issue-246-…`) holds its own `caffeinate -i -w 8409`.
- `keepawake.py` already lets go while a run waits for a human, and when it ends (`holding()` covers
  `pipeline.advance` only). The gap is the power source: `-i` works the same on battery as on AC, and nothing in the
  engine reads the battery.
- macOS forces sleep by itself only at a critical battery level, so a run left going overnight runs the battery
  close to empty. The 02:57 → 08:32 drain is that.

### F2. The dashboard costs a core's fifth to a third while idle (slice P2)

- `agentflow dashboard` (PID 79577): `top` sampled it at 21.8% and 35.1% CPU, with **one** browser stream
  connected (`lsof`: one established connection on `127.0.0.1:7788`). The report saw 71%, probably with more tabs
  or more active runs.
- The SSE loop wakes every `SSE_POLL_S = 0.25` s (`dashboard.py:255`). Each pass walks every repository's runs
  directory: it resolves each runs directory, globs `*/events.jsonl`, and checks `is_symlink` and `stat` on every log
  (`dashboard.py:1753-1782`, `:1861-1865`). This runs once **per open stream**.
- A copy of that pass, timed over this machine's state dirs (10 repositories, 149 logs), takes about 5.2 ms. At 4
  passes a second that is about **2% of a core**, so the poll interval alone does not explain 20–35%. The likelier
  costs are what each stream message triggers: every event that isn't `agent_activity` marks the Board and its run
  dirty (`main.js:96-99`), so the page asks for the Board and the run again at every `dashboard.board_refresh_s`.
  On a page of several repositories, every message also asks for `/api/repos` (`main.js:78`). Then come the 60 s
  background rounds (`refresh_round`, the workspace rescan, the graph refresh). **P2 starts by profiling**; this
  spec doesn't guess the fix.

### F3. Runs run the whole test suite on every core (separate issue, not in this spec)

- Both live runs were running `pytest agentflow/tests -n auto` (the pack's `engine_tests` gate,
  `.agentflow/config.yaml:95`) with `"tier": "full"` in their `gate_started` events. One was at `verify/verify`,
  even though `verify.evidence: ci` (`lanes.py:1555-1579`). The other was at the bug lane's `build/fix`.
- A full run takes 13–28 minutes of every core, and the tests create and commit in throwaway repos. That is a steady
  stream of file writes, which is what keeps `fseventsd` busy. It also goes against CLAUDE.md's rule that the full
  suite never runs locally, by hand or as a run's gate.
- Filed as #249, with the root cause traced. `FlowControl._prerun_gates` (`flow_control.py:597-610`) runs a
  `gates_first` step's gates without `_gate_tier`, so they run at the full tier. Separately, the bug lane's `fix` step
  has no `gate_tier: affected`. Not designed here.

### F4. Not ours: Claude Code's own `caffeinate`

- `caffeinate -i -t 300` (PID 89351) belongs to the interactive `claude` session (PID 80488), not to agentflow. P1
  doesn't touch it. The doctor check (§4) says so, so that a user who finds a `caffeinate` after a run has stopped
  knows where it came from.

## Assumptions

1. The user's request "switch ON/OFF on battery (OFF by default)" means the setting is **keep the machine awake on
   battery**, off by default, and the 10% floor applies when it is on. The user confirmed this
   reading (q1, answer yes).
2. Letting go of the inhibitor is enough. A run whose machine sleeps is suspended, not killed: its lock, its child
   processes and its gate clock all stop together (`keepawake.py`'s docstring already relies on this). On macOS,
   `time.monotonic()` doesn't advance while the machine sleeps.
3. An unknown power state (a desktop, a VM, a reader that fails) means "on AC". That keeps today's behaviour
   everywhere P1 can't see a battery.

## Design

### 1. The rule (`power_rules.py`, pure)

Following the convention, an `Executor`-free pure module that reads no file, clock or process:

```python
@dataclass(frozen=True)
class PowerStatus:
    source: Literal["ac", "battery", "unknown"]
    percent: int | None            # 0–100, None when the OS doesn't say

@dataclass(frozen=True)
class PowerPolicy:
    keep_awake_on_battery: bool    # power.keep_awake_on_battery, default False
    battery_floor_pct: int         # power.battery_floor_pct, default 10 (5–50)

def should_hold(status: PowerStatus, policy: PowerPolicy) -> tuple[bool, str]:
    """Whether to hold the sleep inhibitor now, and a one-line reason."""
```

| `source` | switch | `percent` | hold? | reason |
|---|---|---|---|---|
| `ac` | any | any | yes | `on AC power` |
| `unknown` | any | any | yes | `power source unknown` (today's behaviour) |
| `battery` | off | any | **no** | `on battery; keep-awake on battery is off` |
| `battery` | on | `None` | **no** | `on battery; the level is unknown` (when unsure, let go) |
| `battery` | on | `<= floor` | **no** | `battery at 9%, at or below the 10% floor` |
| `battery` | on | `> floor` | yes | `on battery at 54%; releases at 10%` |

There is no hysteresis: on battery the level only falls, and plugging in holds again at the next poll.

### 2. Reading the power source (`power_status.py`, the OS seam)

`read_status(platform=None) -> PowerStatus`. It never raises; any failure is `unknown`.

- **macOS:** `pmset -g batt` (absolute path from `shutil.which`, `timeout=5`, `stdin=DEVNULL`, `stderr=DEVNULL`,
  env exactly `{"PATH": "/usr/bin:/bin", "LC_ALL": "C"}`, not `run_env.base`: issue-248 D11). `Now drawing from 'AC Power'` → `ac`, `'Battery Power'` → `battery`. Anything else → `unknown`. The
  level is the first `(\d{1,3})%` of the `InternalBattery` line, clamped to 0–100. The output is OS output, but it
  is still parsed with anchored patterns and a length cap (the first 4 KiB).
- **Linux:** no process. It reads `/sys/class/power_supply/*/type`, `online` and `status`, `capacity`
  (`safeio`-style reads, no symlink following outside `/sys`, at most 16 supplies). A `Mains`/`USB` supply with
  `online == 1` → `ac`. A `Battery` with `status == Discharging` → `battery` with its `capacity`. No battery
  supply → `unknown`.
- **Windows:** `kernel32.GetSystemPowerStatus` through `ctypes` (stdlib). `ACLineStatus` 1 → `ac`, 0 → `battery`,
  255 → `unknown`. `BatteryLifePercent` 255 → `None`.
- **Anything else:** `unknown`.

### 3. Holding and letting go (`keepawake.py`)

`holding()` takes the policy source and becomes a small supervisor (as shipped, issue-248 C5):

```python
@contextlib.contextmanager
def holding(platform: str | None = None, *,
            policy: Callable[[], PowerPolicy] | None = None,    # None: power_settings.current
            status: Callable[[], PowerStatus] | None = None,    # None: power_status.read_status(platform)
            ) -> Iterator[None]
```

- On entry it checks `read_status()` and `should_hold()`, and starts the inhibitor when the answer is yes. That is
  the same `caffeinate -i -w <pid>` / `systemd-inhibit` as today, so on AC the lid and the power button still win.
- A daemon thread checks again every `POWER_POLL_S = 60` and starts or stops the inhibitor on a change. It waits on
  a `threading.Event` that the block's `finally` sets, so it ends with the block, never later. A plug or unplug
  shows within 60 s at most.
- **Windows:** `SetThreadExecutionState` belongs to the thread that calls it. So the watcher thread makes every
  call, both setting and clearing, and clears on its way out. A thread that ends drops its state anyway.
- Each change writes one line to the runner's stderr, for example: `agentflow: keep-awake released: battery at 10%,
  at or below the 10% floor`. V1 adds no event type (q3, answer no).
- `AGENTFLOW_NO_KEEPAWAKE=1` still turns all of this off: no watcher, no reads.
- `pipeline.py:381` and `pr_sync_run.py:262` keep calling `keepawake.holding()` unchanged. The `None` defaults
  supply the policy and the reader, so `pipeline.py`, a large file that may not grow, isn't touched.

`power_settings.current()` reads the two keys from the merged config: the engine defaults and the user file (§5).
It caches by the user file's path, mtime and size, like `pack._raw_state_dir`, so a Settings change reaches a
running runner at its next poll and an unchanged file is never parsed again.

### 4. `agentflow doctor`

The `keep awake` check also prints the policy and what it would do right now. For example: `caffeinate; on battery:
off (the machine may sleep on battery); now: AC power` or `… on battery: on until 10%; now: battery 33% (holding)`.
It stays `ok`/`warn` exactly as today. The text is built in `keepawake.describe_policy()`, so `doctor.py` (a large
file) gets a net-zero edit: its `_keepawake_check` body is replaced by one call.

### 5. The config keys

| Key | Type | Default | Meaning |
|---|---|---|---|
| `power.keep_awake_on_battery` | bool | `false` | Keep the machine awake on battery while a run works. Off: on battery the machine sleeps as usual, and the run pauses with it. |
| `power.battery_floor_pct` | int, 5–50 | `10` | With keep-awake on battery: let go of it at or below this battery level. |

Per CLAUDE.md, in the same change:

- `agentflow/defaults/config.yaml`: a `power:` block with both defaults.
- `layers.USER_KEYS`: `"power.keep_awake_on_battery"`, `"power.battery_floor_pct"`. They are personal, because the
  battery belongs to the machine and not to the repository. **`layers.py` is in the security overlay's
  `when_paths`**, so plan and review with `security-and-hardening`. The risk is small: two scalars, no command, no
  path.
- `validate`: the bool must be a bool, and the floor an int from 5 to 50 (`config_validate_hosts.py`, next to the
  `dashboard.*` checks, or a new `config_validate_power.py` if that file would cross its size budget).
- Settings Form: a **Power** section in *Your settings*, with the note "Read by every running run within a minute;
  no restart." The two rows are a switch and a number. `config_edit.py` is a large file that may not grow, so the
  change first moves `_USER_SECTIONS` (about 60 lines) into a new `config_edit_user.py` and imports it back. That
  is a net shrink, and the Power rows go in the new module.
- `tests/test_config_edit.py`: a case that writes both keys to the user file and refuses a floor of 0 and of 51.
- Playbook §14: one line per key, and the user-file key list gains both. Playbook §8's keep-awake paragraph
  (`agentflow-playbook.md:431`) is rewritten to describe the battery rule.
- `docs/feature-map.md`: the keep-awake entry gains the setting and the battery behaviour.
- `CHANGELOG.md` → **Changed**: "On battery the runner no longer keeps the machine awake by default; turn
  `power.keep_awake_on_battery` on to keep it awake down to `power.battery_floor_pct` (10%)." This is a minor
  version bump: no pack breaks.

### 6. Slice P2: the dashboard's idle cost

P2 ships separately, after P1:

1. **Measure.** `AGENTFLOW_DASHBOARD_PROFILE=<file>` runs the server under `cProfile` and writes the stats on exit.
   One process-wide `cProfile.Profile` runs from start to stop and records every server thread (request handlers, SSE
   streams, background loops), since `cProfile` is process-wide on Python 3.12+.
   Then profile 10 minutes with one tab open and two active runs, and record the top 10 cumulative entries in this
   spec.
2. **Fix what the profile names.** The candidates, in the order F2 ranks them:
   - (a) one shared scanner thread whose results every stream reads, instead of one scan per stream;
   - (b) runs whose state is ended or archived are left out of the per-pass `stat`, with the runs directory's
     mtime showing when a run is new;
   - (c) a Board or run refresh only for event types that change a card;
   - (d) `SSE_POLL_S` raised to 1 s while no run in the workspace is active.

   The fixes (a)–(d) wait for the recorded profile and a follow-up run (Q9).
3. **On battery**, the server applies the same `power_status.read_status()` once a minute and doubles `SSE_POLL_S`,
   `REFRESH_EVERY_S` and the page's `board_refresh_s`. The ping, quiet and reminder timings stay as they are. With
   (d) the factors multiply: no active run, on battery, polls every 2 s. An open page already re-reads `/api/info`
   every 30 s (`main.js:262-270`) and applies a changed `board_refresh_s`, so it picks up the doubled value (Q8)
   with no JS change. This needs no setting.

Order of work (Q9): the first P2 plan builds steps 1's hook and step 3 only; fixes (a)–(d) wait, as Deferred tasks,
for a human to record the profile here. A follow-up run builds the ones it names.

Done when: with one tab open and two active runs, the dashboard averages under 5% CPU over 10 minutes on this
machine.

## Contracts

The module has no HTTP route, no stored model and no event type (q3). P1's surface is Python interfaces, two
personal config keys, stderr lines and the `doctor` detail. P2 adds one environment variable and changes only
timing. No other spec's "Contracts this module needs" names `power` or `issue-248` (checked 2026-12-20). So the only
consumers are today's callers: `pipeline.py:381` and `pr_sync_run.py:262` (`with keepawake.holding():`), and
`doctor._keepawake_check` (`doctor.py:1139-1141`).

### Contracts this module provides

**P1 (shipped in #251).** `docs/specs/agentflow-issue-248.md` §Contracts C1–C7 is the source of truth: the exact
reason texts, the stderr lines, the `policy_from` rules and the Settings rows. In summary:

```python
# agentflow/power_rules.py (pure)
Source = Literal["ac", "battery", "unknown"]
class PowerStatus: source: Source; percent: int | None                 # frozen dataclass
class PowerPolicy: keep_awake_on_battery: bool; battery_floor_pct: int # frozen dataclass
FLOOR_MIN = 5; FLOOR_MAX = 50
DEFAULT_POLICY = PowerPolicy(keep_awake_on_battery=False, battery_floor_pct=10)
KEY_RULES: dict[str, str]
def should_hold(status: PowerStatus, policy: PowerPolicy) -> tuple[bool, str]: ...   # C1, total
def policy_from(block: object) -> tuple[PowerPolicy, list[str]]: ...                 # C2, never raises
# agentflow/power_status.py (the OS seam; every function never raises, any failure is "unknown")
def read_status(platform: str | None = None) -> PowerStatus: ...                    # C3, at most one pmset call, 5 s
# agentflow/power_settings.py
def current() -> PowerPolicy: ...                                                   # C4, thread-safe, cached by mtime/size
# agentflow/keepawake.py
POWER_POLL_S: float = 60
def holding(platform: str | None = None, *, policy: Callable[[], PowerPolicy] | None = None,
            status: Callable[[], PowerStatus] | None = None) -> Iterator[None]: ...  # C5, context manager
def describe_policy(platform: str | None = None, *, policy: Callable[[], PowerPolicy] | None = None,
                    status: Callable[[], PowerStatus] | None = None) -> str: ...     # C6, never raises
```

P2 doesn't change any of these names, signatures or texts.

**P2-C1. `AGENTFLOW_DASHBOARD_PROFILE`** (an environment variable of `agentflow dashboard`, §6.1):

- `agentflow dashboard` reads it once at start. Unset or empty: no profiler and no cost. Nothing is written, and the
  server behaves byte for byte as without P2-C1.
- Set: the value is a file path, taken as given (relative to the current directory). When the server stops, by
  any path that sets its `stopping` event (Ctrl-C included), it creates or replaces that file with `cProfile` stats
  that `pstats.Stats(path)` loads. The stats cover every server thread: each request handler, each SSE stream and the
  server's own background loops (`refresh_round`, reminders, the graph refresh) are recorded by one process-wide
  `cProfile.Profile`, enabled from the start of the loops to the stop. That is possible because Python 3.12+ `cProfile`
  is process-wide, and a second profiler would raise `ValueError`. It is written to a temp file beside the path and
  moved into place with `os.replace`, so a folder or a symlink at the path is never followed or deleted.
- Profiling never changes a response, a header or the SSE stream. A failure to write the file prints exactly one
  stderr line, `agentflow: cannot write the dashboard profile to {path}`, and leaves the exit status unchanged.
- It stays after P2 as a documented operator feature (Q6). It gets a `docs/feature-map.md` entry, a line in
  playbook §12 (troubleshooting) and a test, so the dashboard can be measured again later.

**P2-C2. The battery slowdown** (§6.3, no setting):

- One server thread, not one per stream, calls `power_status.read_status()` at start and then every 60 s. It waits
  on the server's `stopping` event, so it ends with the server. It keeps one flag: on battery means
  `source == "battery"`, and `ac` and `unknown` both count as not on battery (D3's "unknown → as today").
- `AGENTFLOW_NO_KEEPAWAKE` doesn't affect the slowdown: that variable switches off the runner's inhibitor only.
- While the flag is set, `SSE_POLL_S`, `REFRESH_EVERY_S` and `board_refresh_s` double (Q7); `SSE_PING_S`,
  `QUIET_EVERY_S` and `REMIND_EVERY_S` don't. With (d)'s 1 s idle poll the factors multiply (2 s). How an open
  page learns that the flag changed is Q8: `/api/info` serves `board_refresh_s` already doubled while on battery, and
  the page already re-reads `/api/info` every 30 s (`main.js:262-270`) and applies a changed value, so P2 needs no
  JS change.

**P2-C3. What P2 keeps.** P2 adds no route and no SSE message type. It changes no `/api/*` response shape (Q8 adds no
field: only the value of `/api/info.board_refresh_s` varies with the battery flag), and no event cursor. For one run, each stream sends the same messages in the same order as today. The
fixes (a)–(d) change only when work happens. If the profile names (c), the list of event types that still make the
page refetch the Board or a run is recorded in this spec with the profile, before the plan is written (like §6.1's
top 10).

### Contracts this module needs

- P1: as `docs/specs/agentflow-issue-248.md` §"Contracts this module needs" says. That covers `layers.user_config_path`,
  `read_config_text`, `parse_config` and `USER_KEYS`, plus `_HostChecks.personal_in_pack`,
  `keepawake.inhibitor_argv` and `_execution_state`, and `platform_compat.detach_options`. The `pmset` child gets a
  fixed environment, not `run_env.base` (issue-248 D11).
- P2: the dashboard server's `stopping` event (`dashboard.py:1782`), `SSE_POLL_S` and `REFRESH_EVERY_S`
  (`dashboard.py:254-255`), `info_numbers` and `/api/info`'s `board_refresh_s` (`dashboard.py:487`, `:1178`), the
  page's `boardRefreshMs` (`main.js:8`, set from `/api/info` at `main.js:235`, which the page re-reads every 30 s at
  `main.js:262-270`), and C3's `read_status`.

## Project structure

| File | Change |
|---|---|
| `agentflow/power_rules.py` | new, about 60 lines, pure |
| `agentflow/power_status.py` | new, about 150 lines, the OS readers |
| `agentflow/power_settings.py` | new, about 60 lines, the cached policy read |
| `agentflow/keepawake.py` | the watcher thread and `describe_policy` (97 → about 200 lines) |
| `agentflow/doctor.py` | `_keepawake_check` calls `describe_policy` (net ≤ 0) |
| `agentflow/config_edit.py` → `agentflow/config_edit_user.py` | move `_USER_SECTIONS`, add Power (net < 0 in `config_edit.py`) |
| `agentflow/layers.py`, `agentflow/defaults/config.yaml`, a `config_validate_*` | keys, defaults, checks |
| `agentflow/tests/test_power_rules.py`, `test_power_status.py`, `test_keepawake.py`, `test_config_edit.py`, `test_doctor.py` | tests |
| `docs/agentflow-playbook.md` (§8, §14), `docs/feature-map.md`, `CHANGELOG.md`, `ARCHITECTURES.md` §5 | docs |

## Testing strategy

- `test_power_rules.py`: the table in §1, row by row, plus the floor's edges (`percent == floor`, `floor + 1`).
- `test_power_status.py`: fixtures for `pmset -g batt` output (AC charging, AC charged, battery, UPS, garbage, empty,
  a 1 MiB line), a fake `/sys/class/power_supply` tree in `tmp_path` (laptop, desktop, a symlink loop), and a
  stubbed `GetSystemPowerStatus` struct. No test reads the real machine.
- `test_keepawake.py`: the watcher with a scripted status sequence and a fake poll event: AC → battery (switch off)
  stops the inhibitor; battery 11% → 10% (switch on) stops it; battery → AC starts it again; the block's end stops
  the thread and the inhibitor; `AGENTFLOW_NO_KEEPAWAKE=1` starts neither. On Windows the watcher thread makes
  every `SetThreadExecutionState` call.
- `test_config_edit.py` / `test_doctor.py`: as in §5 and §4.
- The `portability` gate (the new modules name no project) and `uvx ruff@0.17.4 check .`.
- **Manual, once on a Mac:** start a run, unplug, and within 60 s `pmset -g assertions` no longer lists its
  `caffeinate`. Plug in, and the `caffeinate` returns.

## Boundaries

- **Always:** fall back to `unknown` (hold, today's behaviour) when the power source can't be read, never to a
  crash. Read the battery with no shell, no repository bytes and no network.
- **Never:** stop, pause or cancel a run because of the battery (q2, answer no). Never touch a `caffeinate` that a runner
  didn't start (F4). Never change AC behaviour.

## Success criteria

1. With the defaults, a laptop on battery with a run working idle-sleeps (no agentflow assertion within 60 s of
   unplugging).
2. With `power.keep_awake_on_battery: true`, the assertion stays until the battery reaches `battery_floor_pct`,
   then goes within 60 s.
3. On AC, and on a machine with no battery, the assertions match today's.
4. Both keys are editable on *Your settings → Power*. A change reaches a running runner within 60 s, and `validate`
   prints `0 warnings`.
5. `agentflow doctor` prints the policy and the current power state.
6. P2: the dashboard is under 5% CPU in the measurement of §6.

## Out of scope (deferred)

- F3 (the full suite inside runs): its own bug issue.
- A laptop "on AC" that still discharges (a weak USB-C charger). V1 treats AC as AC.
- Throttling the work itself on battery (fewer parallel runs, no `-n auto`). `workspace.max_active_runs` already
  caps runs by hand.
- A dashboard header chip that shows "on battery: runs may sleep".

## Risks

- **A run sleeps through a deadline.** A machine that sleeps mid-step pauses the run. Gate timeouts use the
  monotonic clock, which stops while the machine sleeps, but an agent CLI's own network session may drop and then
  retry or fail. That is the same risk as closing the lid today, and `retry` recovers it.
- **`pmset` output changes.** If it does, the parse fails to `unknown` and the runner holds as today. It never
  drains worse than today, and the doctor line shows `unknown`.
- **Behaviour change.** Users who rely on overnight runs on battery must turn the switch on. The CHANGELOG
  `Changed` line and the doctor line say how.

## Decisions

| # | Decision | Why |
|---|---|---|
| D1 | Poll every 60 s in the runner rather than `caffeinate -s` | `-s` is macOS-only and can't apply a floor. It is also a `PreventSystemSleep` assertion, stronger than today's idle-only `-i`, and could change lid behaviour on AC. One poll covers macOS, Linux and Windows the same way. |
| D2 | Personal keys (user file), not pack keys | The battery belongs to the machine; two people on one repository have different laptops. |
| D3 | Unknown → hold; battery with an unknown level → let go | Desktops keep today's behaviour; a laptop that can't report its level is treated as low. |
| D4 | Release the inhibitor only; the run keeps going | The request was to stop keeping the machine awake. Sleep already pauses the run safely. |
| D5 | The default is off (sleep on battery) | The request, and the safe side for battery health. |

## Decided (the user's answers to the open questions, 2026-12-20)

- **q1. Is the switch "keep awake on battery", off by default, with the 10% floor applying when it is on?**
  **Yes.** Assumption 1 and D5 stand: `power.keep_awake_on_battery` defaults to `false`, and
  `power.battery_floor_pct` applies only when it is `true`.
- **q2. At the floor, should the runner also stop before its next agent step (park the run) instead of only letting
  the machine sleep?** **No.** The runner only lets go of keep-awake (D4); sleep pauses the run, and no human is
  needed to resume it.
- **q3. Should a release or re-hold be recorded as a `keep_awake` event in the run's `events.jsonl`?** **No.** A
  change writes one line to the runner's stderr, and no event type is added (§3).
- **q4. Is the floor's range 5–50 right?** **Yes.** `validate` and the Settings field accept an int from 5 to 50.

## Open Questions

The API review (2026-12-20) found P1's contracts already exact: issue-248 C1–C7 matches the shipped code. It brought
§2, §3 and §Contracts in line with that code: the `holding`/`describe_policy` signatures, and the `pmset`
environment, which is not `run_env`. These questions are about P2's interfaces (§Contracts P2-C1, P2-C2), which the
docs don't settle. No decision record covers them. All four are resolved below; none is left open.

**Resolved (2026-12-20, API review, the recommended options q5–q8: A)**

- **Q8 — How an open page learns the battery flag changed.** While on battery, `/api/info` serves `board_refresh_s`
  already doubled, with no new field. The page already re-reads `/api/info` every 30 s (`main.js:262-270`) and
  applies a changed value (`main.js:235`), so P2 needs no JS change. No new message type: the SSE stream is
  unchanged (P2-C3).
- **Q5 — Threads the profile covers.** Every request handler, every SSE stream, and the server's own background
  loops (`refresh_round`, reminders, the graph refresh), recorded by one process-wide `cProfile.Profile` from start to
  stop into the one file (P2-C1, §6.1). One profiler, not one per thread: Python 3.12+ `cProfile` is process-wide, and
  a second profiler raises `ValueError`.
- **Q6 — Whether `AGENTFLOW_DASHBOARD_PROFILE` stays.** Yes: it is a kept operator feature, not a measurement-only
  hook. It gets a `docs/feature-map.md` entry, a playbook §12 troubleshooting line and a test, as the feature-map
  invariant asks for operator-facing behaviour (P2-C1).
- **Q7 — Which intervals double on battery.** `SSE_POLL_S` (0.25 s), `REFRESH_EVERY_S` (60 s, `refresh_round`) and the
  page's `board_refresh_s` (default 2 s) double. `SSE_PING_S`, `QUIET_EVERY_S` and `REMIND_EVERY_S` keep their
  timings. With (d), the factors multiply: a workspace with no active run, on battery, polls every 2 s (1 s × 2).
  Written into §6.3 and P2-C2.

**Resolved (2026-12-20, plan step, a human's answer: A)**

- **Q9 — What the P2 plan covers while no profile is recorded.** A headless run can't take the §6.1 profile (it needs
  `AGENTFLOW_DASHBOARD_PROFILE`, which P2-C1 adds, and 10 minutes with a tab open and two active runs). So the P2
  plan covers only the parts that don't depend on it: P2-C1 (the profile hook, every thread in one process-wide
  stats file, with its feature-map entry, playbook §12 line and test) and P2-C2 (the battery thread, the doubled
  `SSE_POLL_S`, `REFRESH_EVERY_S` and `board_refresh_s`; the page already re-reads `/api/info` every 30 s). Fixes
  (a)–(d) are Deferred tasks in the plan until a human records the profile's top 10 (and, for (c), the event types
  that still refetch) in §6.1. A follow-up run then plans and builds the fixes the profile names. The first run
  does not meet success criterion 6 (under 5% CPU); the follow-up does.

## Next step

Filed: P1 is #248 (this design, `feature`) and F3 is #249 (the full suite inside runs, `bug`). P2 follows P1 as its own
`feature` run, profiling first. P1's plan goes to `docs/plans/YYYY-MM-DD-power.md` (`writing-plans`), planned and
reviewed with `security-and-hardening` because it changes `layers.py`.
