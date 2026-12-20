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

- **macOS:** `pmset -g batt` (absolute path from `shutil.which`, `timeout=5`, `stdin=DEVNULL`, the base env from
  `run_env`). `Now drawing from 'AC Power'` → `ac`, `'Battery Power'` → `battery`. Anything else → `unknown`. The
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

`holding()` takes the policy source and becomes a small supervisor:

```python
@contextlib.contextmanager
def holding(policy: Callable[[], PowerPolicy] = power_settings.current, platform: str | None = None) -> Iterator[None]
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
- `pipeline.py:381` and `pr_sync_run.py:262` keep calling `keepawake.holding()` unchanged. The default argument
  supplies the policy, so `pipeline.py`, a large file that may not grow, isn't touched.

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
   Then profile 10 minutes with one tab open and two active runs, and record the top 10 cumulative entries in this
   spec.
2. **Fix what the profile names.** The candidates, in the order F2 ranks them:
   - (a) one shared scanner thread whose results every stream reads, instead of one scan per stream;
   - (b) runs whose state is ended or archived are left out of the per-pass `stat`, with the runs directory's
     mtime showing when a run is new;
   - (c) a Board or run refresh only for event types that change a card;
   - (d) `SSE_POLL_S` raised to 1 s while no run in the workspace is active.
3. **On battery**, the server applies the same `power_status.read_status()` once a minute and doubles its poll and
   refresh intervals. This needs no setting.

Done when: with one tab open and two active runs, the dashboard averages under 5% CPU over 10 minutes on this
machine.

## Contracts

### Contracts this module provides

- `power_rules.should_hold(status, policy) -> tuple[bool, str]`: pure and total; it never raises.
- `power_status.read_status(platform=None) -> PowerStatus`: never raises; any failure is `unknown`. It takes at
  most one `pmset` call, which has a 5 s timeout.
- `keepawake.holding(policy=..., platform=None)`: same contract as today (never raises for the inhibitor's sake,
  never outlives the runner). The new part: it holds only while `should_hold` says yes.
- `keepawake.describe_policy() -> str`: one line for `doctor`.

### Contracts this module needs

- `layers` user-file loading: the two keys merge like any other `USER_KEYS` key.
- `run_env` base environment for the `pmset` child.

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

## Next step

Filed: P1 is #248 (this design, `feature`) and F3 is #249 (the full suite inside runs, `bug`). P2 follows P1 as its own
`feature` run, profiling first. P1's plan goes to `docs/plans/YYYY-MM-DD-power.md` (`writing-plans`), planned and
reviewed with `security-and-hardening` because it changes `layers.py`.
