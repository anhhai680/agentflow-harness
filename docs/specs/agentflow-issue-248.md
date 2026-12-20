# Spec: Keep-awake lets a laptop sleep on battery by default, and lets go at a battery floor (power P1) — V1

Status: proposed

**Depends on:** none

Module `issue-248`, from GitHub issue #248. It builds slice **P1** of the approved design
`docs/specs/agentflow-power-proposal.md` (module `power`). **That spec is the source of truth for what it settles**:
the rule table (§Design 1), the readers (§Design 2), the watcher (§Design 3), the doctor line (§Design 4), the keys
(§Design 5), decisions D1–D5 and the user's answers q1–q4. This spec cites it and records only what this issue adds:
the answers to the three idea questions (D6–D8) and the details derived while checking the design against the code
at `4a9a3899` (D9–D14).

In short:

- Today `keepawake.holding()` runs `caffeinate -i -w <runner pid>` (macOS), `systemd-inhibit --what=idle:sleep`
  (Linux) or `SetThreadExecutionState` (Windows) for as long as `pipeline.advance` (`pipeline.py:381`) or the PR
  sync runner (`pr_sync_run.py:262`) holds a run's lock. Nothing reads the power source, so on battery it keeps the
  machine awake until the battery is empty.
- After this change `holding()` checks the power source when it is entered and then every 60 s, and starts or stops
  the same inhibitor as today. On AC, or when the power source is unknown, it holds as today. On battery it holds
  only when `power.keep_awake_on_battery` is on (default **off**) and the level is known and above
  `power.battery_floor_pct` (default **10**).
- Both keys are personal (the user file, *Settings → Your settings → Power*). A running runner sees a change within
  60 s, with no restart. A key it can't use falls back to its engine default (D6).
- `agentflow doctor`'s `keep awake` line names the policy and the current power state.
- The run itself is never paused, parked or cancelled for the battery (power q2), and no event type is added (q3).

## Objective

**Who benefits:** anyone who leaves agentflow running on a laptop. On 2026-12-20 a macOS laptop went from 100% to
0% overnight (02:57 → 08:32) because the runner's `caffeinate -i` held `PreventUserIdleSystemSleep` on battery.

**What "done" means** (power spec §Objective): with the defaults, unplugging a laptop that has a run working lets
the machine idle-sleep within about 60 s, and plugging it in holds again within 60 s. With the switch on, the
machine stays awake on battery until the level is at or below the floor, then idle-sleeps. On AC, on a machine with
no battery, and wherever the power source can't be read, nothing changes. A sleeping machine pauses the run; it
carries on when the machine wakes (power Assumption 2, D4).

## Assumptions

1. The power spec's Assumptions 1–3 hold unchanged: the switch means "keep awake on battery", off by default;
   letting go of the inhibitor is enough; an unknown power state means "on AC".
2. `AGENTFLOW_NO_KEEPAWAKE=1` (set by the test suite) still turns keep-awake off entirely: no watcher thread, no
   power read, no settings read.
3. `keepawake.holding()` stays the one seam both callers use. `pipeline.py` (1,347 lines) and `pr_sync_run.py` are
   not edited.

## Design

### 1. The rule: `agentflow/power_rules.py` (new, pure)

Exactly power spec §Design 1: `PowerStatus(source, percent)`, `PowerPolicy(keep_awake_on_battery,
battery_floor_pct)` and `should_hold(status, policy) -> tuple[bool, str]`, with its six-row table and reasons, no
hysteresis. The module reads no file, clock, process or environment.

It also holds the constants the other modules share, so the range is written once (D12):
`FLOOR_MIN = 5`, `FLOOR_MAX = 50`, `DEFAULT_POLICY = PowerPolicy(False, 10)`, and a pure
`policy_from(block: object) -> tuple[PowerPolicy, list[str]]` that turns a raw `power` mapping into a policy and the
dotted keys it could not use (D6): a switch that is not a YAML bool, or a floor that is not an int (a bool is not an
int) in `FLOOR_MIN..FLOOR_MAX`, takes the default for that key only. A missing key takes its default silently.

### 2. The reader: `agentflow/power_status.py` (new, the OS seam)

`read_status(platform: str | None = None) -> PowerStatus`. It never raises; any failure is `unknown`. The parsers
are pure functions over text or a fake tree, so tests use fixtures and never read the machine.

- **macOS:** power spec §Design 2: `pmset -g batt` (path from `shutil.which`, `timeout=5`, `stdin=DEVNULL`,
  stdout only, the first 4 KiB). `Now drawing from 'AC Power'` → `ac`, `'Battery Power'` → `battery`, anything
  else (including `'UPS Power'`) → `unknown`. The level is the first `(\d{1,3})%` on the `InternalBattery` line,
  clamped to 0–100; none → `None`. The child gets a fixed minimal environment, `PATH=/usr/bin:/bin` and
  `LC_ALL=C`, and no inherited variable (D11).
- **Linux:** no process. It lists at most 16 entries of `/sys/class/power_supply/`, resolves each with
  `os.path.realpath` and skips one that doesn't resolve under `/sys/`, then reads small attribute files (`type`,
  `online`, `status`, `scope`, `capacity`, `energy_now`/`energy_full`, `charge_now`/`charge_full`), each capped at
  64 bytes, an unreadable one counting as absent.
  - A supply whose `scope` is `Device` (a mouse's or a headset's battery) is ignored (D10).
  - A `Mains` or `USB` supply with `online == 1` → `ac`.
  - Otherwise, a system `Battery` with `status == Discharging` → `battery`. Any other status with no AC online
    (`Unknown`, `Not charging`, `Full`, …) → `unknown`, which holds as today (D8).
  - No system battery → `unknown`.
  - **The level with several batteries** (D7): the sum of `energy_now` over the sum of `energy_full` when every
    system battery has both (else the same with `charge_now`/`charge_full`), as a rounded percentage; otherwise the
    rounded mean of the `capacity` values that parse as 0–100; otherwise `None`.
- **Windows:** `kernel32.GetSystemPowerStatus` through `ctypes`. `ACLineStatus` 1 → `ac`, 0 → `battery`,
  255 → `unknown`. `BatteryLifePercent` 255 → `None`. `BatteryFlag` with bit 128 ("no system battery") →
  `unknown` (D10).
- **Anything else:** `unknown`.

### 3. The policy: `agentflow/power_settings.py` (new)

`current() -> PowerPolicy`. It reads only the engine defaults and the user file, never a pack (power D2):

- The engine defaults' `power` block comes from `agentflow/defaults/config.yaml`, read once per process.
- The user file (`layers.user_config_path()`) is read like `pack._raw_state_dir` reads one key
  (`layers.read_config_text` + `layers.parse_config`), and cached by path, `st_mtime_ns` and `st_size`. An unchanged
  file is never parsed again, and a Settings change is seen at the next poll.
- It takes only the `power` block, merged over the defaults, through `power_rules.policy_from` (D6). It does **not**
  go through `layers.load_user_settings`, which refuses the whole file for a problem in any other key: a problem
  elsewhere in the file leaves the power keys readable (D9).
- No file → the defaults, silently. A file that can't be read or parsed, or a `power` value that isn't a mapping →
  the defaults, and one stderr line naming the file. A key `policy_from` can't use → its default, and one stderr
  line naming the key and the file's full path, for example `agentflow: power.battery_floor_pct in
  /home/me/.config/agentflow/config.yaml must be a whole number from 5 to 50; using 10`. Each line is written once
  per file version (the cache key), not every poll. The exact lines are in C4.
- It never raises.

### 4. The watcher: `agentflow/keepawake.py`

Power spec §Design 3, with the signature kept compatible with today's callers and tests (D13):

```python
POWER_POLL_S = 60

@contextlib.contextmanager
def holding(platform: str | None = None, *,
            policy: Callable[[], PowerPolicy] | None = None,      # default: power_settings.current
            status: Callable[[], PowerStatus] | None = None,      # default: power_status.read_status for `platform`
            ) -> Iterator[None]
```

- With `AGENTFLOW_NO_KEEPAWAKE` set, nothing starts (Assumption 2).
- Otherwise `holding()` starts one daemon watcher thread and yields at once. The watcher checks `should_hold` at
  start and then every `POWER_POLL_S`, waiting on a `threading.Event`, and starts or stops the inhibitor on a
  change. **The watcher owns the inhibitor on every platform** (D14): it starts and stops the `caffeinate` /
  `systemd-inhibit` process from `inhibitor_argv`, and on Windows it makes every `SetThreadExecutionState` call,
  setting and clearing.
- The block's `finally` sets the event and joins the thread; the watcher stops the inhibitor on its way out. Every
  blocking call in the watcher is bounded (`pmset` 5 s, `proc.wait(timeout=5)`), so the join is bounded and the
  thread and its inhibitor never outlive the block.
- A policy or status call that raises counts as `DEFAULT_POLICY` or `unknown`; an inhibitor that can't start is
  ignored, as today. Nothing the watcher does can fail the run or raise out of the block.
- Each change of decision writes one line to stderr: `agentflow: keep-awake released: <reason>` or
  `agentflow: keep-awake held: <reason>`. The first check writes a line only when it does not hold, so a runner on
  battery says why the machine may sleep (D13). No event is written (power q3).
- `inhibitor_argv`, `describe`, `OFF_ENV` and `WHY` keep their contracts.

`describe_policy(platform: str | None = None) -> str` builds the doctor text (power spec §Design 4) from
`describe()`, `power_settings.current()` and one `read_status()`, for example:
`caffeinate; on battery: off (the machine may sleep on battery); now: AC power` or
`caffeinate; on battery: on until 10%; now: battery 33% (holding)`. It never raises.

### 5. `agentflow doctor`

`_keepawake_check` (`doctor.py:1137`) uses `keepawake.describe_policy()` for its detail. The status stays exactly
as today: `ok` with an inhibitor, `warn` with the same fix text without one. `doctor.py` (1,340 lines) does not grow.

### 6. The config keys

Exactly power spec §Design 5:

| Key | Type | Default | Meaning |
|---|---|---|---|
| `power.keep_awake_on_battery` | bool | `false` | Keep the machine awake on battery while a run works. Off: on battery the machine sleeps as usual, and the run pauses with it. |
| `power.battery_floor_pct` | int, 5–50 | `10` | With keep-awake on battery: let go of it at or below this battery level. |

In the same change (CLAUDE.md "Every new or changed config key"):

- `agentflow/defaults/config.yaml`: a commented `power:` block with both defaults.
- `layers.USER_KEYS` gains `"power.keep_awake_on_battery"` and `"power.battery_floor_pct"`. A pack that sets either
  gets the `personal_in_pack` warning and is ignored.
- `validate`: the switch must be a bool and the floor an int from `FLOOR_MIN` to `FLOOR_MAX`, as errors, in
  `config_validate_hosts.py` next to the `dashboard.*` checks (797 lines today, so it stays under 1,000), with the
  pack-side `personal_in_pack` warning for both keys.
- Settings Form: `_USER_SECTIONS` (`config_edit.py:1167-1228`, with `_LINES` and `_MODELS`) moves into a new
  `agentflow/config_edit_user.py`, imported back so every public name (`USER_FIELD_KEYS`, …) is unchanged. A
  **Power** section is added there, with the note "Read by every running run within a minute; no restart.": a switch
  row and an int row (`min: FLOOR_MIN`, `max: FLOOR_MAX`). `config_edit.py` (1,700 lines) shrinks.
- `tests/test_config_edit.py`: a case that saves both keys to the user file and refuses a floor of 4, 0 and 51.

## Contracts

This module has no HTTP route, no dashboard message and no event: its surface is Python interfaces, two config keys,
stderr lines and the `doctor` detail text. No other spec's "Contracts this module needs" names `issue-248` (checked
2026-12-20), so no consumer constrains these beyond today's callers: `pipeline.py:381` and `pr_sync_run.py:262`
(`with keepawake.holding():`, unchanged) and `doctor._keepawake_check`.

### Contracts this module provides

**C1, C2. `agentflow/power_rules.py`** (pure: no file, clock, process, environment or stderr):

```python
Source = Literal["ac", "battery", "unknown"]

@dataclass(frozen=True)
class PowerStatus:
    source: Source
    percent: int | None            # 0–100; None when the OS doesn't say

@dataclass(frozen=True)
class PowerPolicy:
    keep_awake_on_battery: bool
    battery_floor_pct: int

FLOOR_MIN = 5
FLOOR_MAX = 50
DEFAULT_POLICY = PowerPolicy(keep_awake_on_battery=False, battery_floor_pct=10)
KEY_RULES: dict[str, str] = {      # dotted key -> the rule's wording, shared by validate and power_settings
    "power.keep_awake_on_battery": "must be true or false",
    "power.battery_floor_pct": f"must be a whole number from {FLOOR_MIN} to {FLOOR_MAX}",
}

def should_hold(status: PowerStatus, policy: PowerPolicy) -> tuple[bool, str]: ...
def policy_from(block: object) -> tuple[PowerPolicy, list[str]]: ...
```

- **C1** `should_hold` is total and never raises. With `p = status.percent` and `f = policy.battery_floor_pct`, the
  first matching row wins, and the reason is exactly this text:

  | # | when | hold | reason |
  |---|---|---|---|
  | 1 | `source == "ac"` | `True` | `on AC power` |
  | 2 | `source != "battery"` (`unknown`, or any other value) | `True` | `power source unknown` |
  | 3 | `not keep_awake_on_battery` | `False` | `on battery; keep-awake on battery is off` |
  | 4 | `p is None` | `False` | `on battery; the level is unknown` |
  | 5 | `p <= f` | `False` | `battery at {p}%, at or below the {f}% floor` |
  | 6 | otherwise | `True` | `on battery at {p}%; releases at {f}%` |

- **C2** `policy_from(block)` returns the policy and the keys it could not use, never raises, and ignores any other
  key in `block`:
  - `None` → `(DEFAULT_POLICY, [])`. Any other non-`dict` → `(DEFAULT_POLICY, ["power"])`.
  - A `dict`: each of `keep_awake_on_battery` and `battery_floor_pct` that is absent or `None` takes its default
    silently (`null` deletes a key, as in every layer). A switch whose `type` is not `bool`, or a floor that is not
    an `int` (a `bool` is not one) in `FLOOR_MIN..FLOOR_MAX`, takes its default and adds its dotted key to the list.
    The list is in the order `power.keep_awake_on_battery`, `power.battery_floor_pct`.

**C3. `agentflow/power_status.py`** (the OS seam). Every function here never raises; any failure is `unknown`:

```python
SYSFS_ATTRS = ("type", "online", "status", "scope", "capacity",
               "energy_now", "energy_full", "charge_now", "charge_full")

def read_status(platform: str | None = None) -> PowerStatus: ...
def parse_pmset(text: str) -> PowerStatus: ...                       # pure
def read_supplies(sys_root: Path = Path("/sys")) -> list[dict[str, str]]: ...
def status_from_supplies(supplies: Sequence[Mapping[str, str]]) -> PowerStatus: ...   # pure
def status_from_windows(ac_line_status: int, battery_flag: int,
                        battery_life_percent: int) -> PowerStatus: ...  # pure
```

- `read_status`: `platform` is `sys.platform` when `None`. `"darwin"` runs `pmset -g batt` once (§2: `shutil.which`
  path, `timeout=5`, `stdin=DEVNULL`, `stderr=DEVNULL`, env exactly `{"PATH": "/usr/bin:/bin", "LC_ALL": "C"}`, no
  shell) and passes its stdout, decoded as UTF-8 with `errors="replace"`, to `parse_pmset`. A name starting with
  `"linux"` is `status_from_supplies(read_supplies())`. `"win32"` calls `GetSystemPowerStatus` and passes its three
  fields to `status_from_windows`. Anything else, or any exception, a timeout or a non-zero exit, is
  `PowerStatus("unknown", None)`. No network, no repository bytes.
- `parse_pmset` reads only the first 4,096 characters, by §2's rules.
- `read_supplies` lists `sys_root/class/power_supply` in sorted order, takes at most the first 16 entries, skips an
  entry whose `os.path.realpath` is not under `os.path.realpath(sys_root)`, and returns one `dict` per kept entry
  holding only the `SYSFS_ATTRS` files that exist and are readable: at most 64 bytes each, decoded with
  `errors="replace"`, stripped. Tests pass a temporary `sys_root`; production never passes one.
- `status_from_supplies` applies §2's Linux rules (D7, D8, D10) to those dicts; `status_from_windows` applies §2's
  Windows rules. Both clamp a level to 0–100.

**C4. `agentflow/power_settings.py`**:

```python
def current() -> PowerPolicy: ...
```

- It never raises, reads no pack and runs no process, and is safe to call from several watcher threads at once: a
  module `threading.Lock` guards its cache, which keeps only the latest entry, keyed by
  `(str(path), st_mtime_ns, st_size)` of `layers.user_config_path()`. A cached version is never parsed again, and
  its stderr lines are written once, when it is first parsed.
- The base is the engine defaults' `power` block (read once per process; `DEFAULT_POLICY` if that read fails). The
  user file's `power` keys replace it key by key, and `power_rules.policy_from` turns the result into the policy.
- No user file (`user_config_path()` raises `RuntimeError`, or `stat` raises `FileNotFoundError` or
  `NotADirectoryError`), an empty file, or one with no `power` key → the defaults, silently.
- Otherwise the defaults, and exactly one stderr line, `agentflow: {path} {reason}; using the default power
  settings`, where `{reason}` is one of these fixed texts (never the exception's text or the file's bytes):
  `cannot be read` (any other `OSError`), `is larger than {layers.MAX_CONFIG_BYTES} bytes` (`read_config_text`
  returns `None`), `is not valid YAML` (`UnicodeDecodeError`, `yaml.YAMLError`, `layers.ConfigRefused`,
  `RecursionError`), `is not a mapping` (the top level), `has a power value that is not a mapping` (`policy_from`
  reports `"power"`).
- For each dotted key `policy_from` reports, one stderr line: `agentflow: {key} in {path} {KEY_RULES[key]}; using
  {default}`, where `{default}` is `false` or `10` (the YAML spelling of the default). For example `agentflow:
  power.battery_floor_pct in /home/me/.config/agentflow/config.yaml must be a whole number from 5 to 50; using 10`.
- Lines are written with `print(..., file=sys.stderr, flush=True)`; an `OSError` writing one is ignored.

**C5. `agentflow/keepawake.py`, `holding`** (the names `inhibitor_argv`, `describe`, `OFF_ENV`, `WHY`,
`ES_CONTINUOUS`, `ES_SYSTEM_REQUIRED` and `_execution_state` keep their signatures and behaviour):

```python
POWER_POLL_S: float = 60
WATCHER_NAME = "agentflow-keepawake"

@contextlib.contextmanager
def holding(platform: str | None = None, *,
            policy: Callable[[], PowerPolicy] | None = None,    # None: power_settings.current
            status: Callable[[], PowerStatus] | None = None,    # None: lambda: power_status.read_status(platform)
            ) -> Iterator[None]: ...
```

- `OFF_ENV` set to `1`, `true` or `yes` (as today) → no thread, no read, no line.
- No inhibitor on this platform (`describe(platform) is None`) → no thread, no read, no line, as today (D15).
- Otherwise one daemon thread named `WATCHER_NAME` starts and the block is entered at once. `POWER_POLL_S` is read
  once, on entry (tests set it small). The thread decides with `should_hold(status(), policy())`, a `status` call
  that raises counting as `PowerStatus("unknown", None)` and a `policy` call that raises as `DEFAULT_POLICY`; then it
  waits `POWER_POLL_S` on a `threading.Event` and decides again.
- It acts only when the decision changes (the first decision counts as a change from "not held"): to hold, it
  starts the inhibitor as today (`Popen(inhibitor_argv(os.getpid(), platform), …, **platform_compat.detach_options())`,
  or `_execution_state(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)` on `win32`); to let go, it stops it (`terminate()` then
  `wait(timeout=5)`, or `_execution_state(ES_CONTINUOUS)`). A start that fails is ignored and is not retried until the
  decision changes again, as today (no retry).
- Lines (stderr, as in C4): `agentflow: keep-awake held: {reason}` and `agentflow: keep-awake released: {reason}`,
  one per change of decision; the first decision writes one only when it is "released".
- Leaving the block, by return or exception, sets the event and joins the thread with no timeout; the thread stops
  any inhibitor it started before it ends. The block's own exception propagates unchanged. Nothing in the thread
  raises out of it (each round's exceptions are suppressed), so the block never fails for keep-awake's sake.

**C6. `keepawake.describe_policy`** (the `doctor` detail):

```python
def describe_policy(platform: str | None = None, *,
                    policy: Callable[[], PowerPolicy] | None = None,
                    status: Callable[[], PowerStatus] | None = None) -> str: ...
```

- It never raises (a raising callable counts as in C5). `{tool}` is `describe(platform)`, or `no inhibitor`.
- With `OFF_ENV` set it reads nothing and returns `{tool}; keep-awake is off ({OFF_ENV} is set)` (D16).
- Otherwise exactly `{tool}; on battery: {plan}; now: {now}`, where `{plan}` is `off (the machine may sleep on
  battery)` or `on until {f}%`, and `{now}` is `AC power`, `power source unknown`, `battery {p}%` or `battery, level
  unknown`, followed for a battery only by ` (holding)` or ` (not holding)` from `should_hold`. For example
  `caffeinate; on battery: on until 10%; now: battery 33% (holding)`.
- `doctor._keepawake_check`: with `describe()` truthy, `Check("keep awake", "ok", describe_policy())`; without one,
  today's `warn` row, detail and fix byte for byte.

**C7. The keys** (§6), as seen by `validate` and the Settings form:

- `validate` (a `power()` check in `_HostChecks`, called beside `dashboard()`), on the merged config's `power`
  block, as errors: a non-mapping `power` → `power: must be a mapping`; then each key present and not `None` that
  `policy_from` rejects → `{key}: {KEY_RULES[key]}`. And `personal_in_pack` for both dotted keys.
- Settings form: `agentflow/config_edit_user.py` holds `_LINES`, `_MODELS` and `_USER_SECTIONS`, and `config_edit`
  imports them; `USER_FIELD_KEYS` and every other name `config_edit` exports keep their values. A **Power** section,
  after "Across repositories": note `Read by every running run within a minute; no restart.`, rows
  `(("power", "keep_awake_on_battery"), "Keep the machine awake on battery while a run works", {"kind": "bool"})`
  and `(("power", "battery_floor_pct"), "With keep-awake on battery: let go at or below this battery level (%)",
  {"kind": "int", "min": FLOOR_MIN, "max": FLOOR_MAX})`.

### Contracts this module needs

- `layers.user_config_path() -> Path` (raises `RuntimeError` with no home directory), `layers.read_config_text(path)
  -> str | None` (`None` above `MAX_CONFIG_BYTES`; raises `OSError`, `UnicodeDecodeError`) and
  `layers.parse_config(text) -> Any` (raises `yaml.YAMLError`, `layers.ConfigRefused`, a `ValueError`): the user
  file, read as `pack._raw_state_dir` (`pack.py:92`) reads its one key.
- `layers.USER_KEYS` gains `"power.keep_awake_on_battery"` and `"power.battery_floor_pct"`. `layers.check_user`
  checks keys, not values, so a bad value never makes `load_user_settings` refuse the file; an unknown `power.*` key
  is refused there as `not a personal setting` but ignored by `power_settings` (D9).
- `_HostChecks.personal_in_pack(path)` (`config_validate_hosts.py:442`): the pack-side warning.
- `keepawake.inhibitor_argv(pid, platform)`, `_execution_state(flags)` and `platform_compat.detach_options()`:
  unchanged. Not `run_env.base` (D11).

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_power_rules.py agentflow/tests/test_power_status.py agentflow/tests/test_power_settings.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_keepawake.py agentflow/tests/test_doctor.py agentflow/tests/test_config_edit.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate                      # must print "0 warnings"
wc -l agentflow/doctor.py agentflow/config_edit.py   # doctor 1340 or fewer; config_edit below 1700
```

Manual, once on a Mac (power spec §Testing strategy): start a run, unplug, and within 60 s `pmset -g assertions`
no longer lists its `caffeinate`; plug in, and it returns.

## Project structure

```
agentflow/power_rules.py            → the rule, the range, the defaults, policy_from (new, pure, ~80 lines)
agentflow/power_status.py           → the macOS / Linux / Windows readers and their pure parsers (new, ~170 lines)
agentflow/power_settings.py         → the cached policy read from the user file (new, ~70 lines)
agentflow/keepawake.py              → the watcher thread and describe_policy (97 → ~210 lines)
agentflow/doctor.py                 → _keepawake_check uses describe_policy (no net growth)
agentflow/config_edit_user.py       → _USER_SECTIONS moved here, plus Power (new)
agentflow/config_edit.py            → imports the sections back (shrinks)
agentflow/layers.py                 → USER_KEYS gains two keys (security overlay)
agentflow/defaults/config.yaml      → the power: block
agentflow/config_validate_hosts.py  → the two checks
agentflow/tests/test_power_rules.py, test_power_status.py, test_power_settings.py (new);
agentflow/tests/test_keepawake.py, test_doctor.py, test_config_edit.py (cases added)
docs/agentflow-playbook.md (§8, §14), docs/feature-map.md, ARCHITECTURES.md (§5), CHANGELOG.md,
pyproject.toml, agentflow/pack.py (version), docs/specs/agentflow-power-proposal.md (points here)
```

`pipeline.py` and `pr_sync_run.py` are not edited. No file over 1,000 lines grows.

## Testing strategy

- **`test_power_rules.py`:** the table of power spec §Design 1, row by row, with the floor's edges (`percent ==
  floor` lets go, `floor + 1` holds) and `percent None` on battery. `policy_from`: `None`, `{}`, valid values, a
  string switch (`"yes"`), an int switch (`1`), a floor of 4, 0, 51, `True`, `"10"` and `10.5`: each bad key takes
  its default and is named; the other key is kept.
- **`test_power_status.py`:** `pmset -g batt` fixtures (AC charging, AC charged, battery 54%, UPS, garbage, empty, a
  1 MiB line, a level of 150). A fake `/sys/class/power_supply` tree in `tmp_path` (the reader takes the root as a
  parameter): laptop on AC, laptop discharging, desktop with no battery, two batteries with energy files and with
  only `capacity`, a `Device`-scope mouse battery on a desktop (→ `unknown`), `Not charging` and `Unknown` with no
  AC (→ `unknown`), an entry that resolves outside the root, more than 16 entries, an oversize attribute file. A
  stubbed `GetSystemPowerStatus` struct (each `ACLineStatus`, `BatteryLifePercent` 255, `BatteryFlag` 128). A
  `pmset` timeout and a missing `pmset` give `unknown`. No test reads the real machine.
- **`test_power_settings.py`:** with `XDG_CONFIG_HOME` in `tmp_path`: no file → defaults; valid keys; an
  unparseable file → defaults and one stderr line; a bad floor → default floor, the switch kept, one line; a broken
  `workspace` key elsewhere → the power keys still read (D9); an unchanged file is not parsed twice; a rewritten file
  is read again; a line is not repeated on the next call.
- **`test_keepawake.py`:** the watcher with a scripted status sequence, a scripted policy and `POWER_POLL_S`
  monkeypatched small (or the event driven by the test): AC → battery with the switch off stops the inhibitor;
  battery 11% → 10% with the switch on stops it; battery → AC starts it again; a policy flip from off to on while on
  battery starts it; the block's end stops the thread and the inhibitor; a raising status or policy never raises
  out of the block; `AGENTFLOW_NO_KEEPAWAKE=1` starts neither the thread nor a read. On `win32` every
  `_execution_state` call is made from the watcher thread, never the caller's. The existing cases keep passing
  (positional `holding("win32")`). One stderr line per change, none while the decision is unchanged. No inhibitor
  on the platform → no thread and no read (D15). `describe_policy`: each `{plan}`/`{now}` text of C6, and with
  `AGENTFLOW_NO_KEEPAWAKE` set it calls neither callable (D16).
- **`test_doctor.py`:** the `keep awake` row's detail carries the policy and the state, with
  `AGENTFLOW_NO_KEEPAWAKE` unset and `power_settings.current` and `power_status.read_status` stubbed; the status
  stays `ok`/`warn` as today, and the `warn` row's detail and fix are unchanged.
- **`test_config_edit.py`:** the Power section and its two fields are in the user catalog; a save writes both keys
  to the user file; a floor of 4, 0 and 51 and a non-bool switch are refused; the moved sections produce the same
  catalog as before for every other section.
- The `portability` gate (`test_portability.py`, `test_invariants.py`: no project names, stdlib + `pyyaml` only,
  the §14 lines and the Settings fields for the new keys), `test_feature_map.py`, `test_packaging.py`, and
  `uvx ruff@0.17.4 check .`. The golden `fixtures/explain/*.txt` stay byte-identical.

## Boundaries

- **Always:** fall back to `unknown` (hold, today's behaviour) when the power source can't be read, and to the
  engine default for a policy key that can't be used, never to a crash. Read the battery with no shell, no
  repository bytes and no network. Keep AC and no-battery behaviour exactly as today. Plan and review with
  `security-and-hardening` (`layers.py` is in the security overlay). Bump the minor version and add the CHANGELOG
  **Changed** line.
- **Ask first:** a change to the rule table, the defaults or the 5–50 range; reading any key from the pack; an event
  type for keep-awake; changing `pipeline.py` or `pr_sync_run.py`; treating a Linux status other than
  `Discharging` as battery.
- **Never:** stop, pause, park or cancel a run because of the battery (power q2). Touch a `caffeinate` a runner
  didn't start (power F4). Grow `doctor.py`, `config_edit.py`, `pipeline.py` or any other file over 1,000 lines. Add
  a third-party import, a `noqa`, a `type: ignore` or a `pragma: no cover`. Change the golden `explain` files.

## Success criteria

- [ ] With the defaults, unplugging a laptop with a run working removes the runner's sleep assertion within 60 s
      (`pmset -g assertions`), and plugging in restores it within 60 s.
- [ ] With `power.keep_awake_on_battery: true`, the assertion stays on battery until the level is at or below
      `power.battery_floor_pct`, then goes within 60 s.
- [ ] On AC, on a machine with no battery (including a desktop with only a peripheral's battery), and when the power
      source can't be read, the runner holds as it does today.
- [ ] Both keys are on *Settings → Your settings → Power*; `validate` refuses a non-bool switch and a floor outside
      5–50, and prints `0 warnings` with valid values.
- [ ] A Settings change reaches a running runner within 60 s, with no restart; a bad value there falls back to the
      default with one stderr line naming the key.
- [ ] `agentflow doctor`'s `keep awake` line names the policy and the current power state, with the same status as
      today.
- [ ] Tests: the rule table (with `percent == floor` and `floor + 1`), `pmset` / `/sys` / Windows parsing from
      fixtures (no test reads the real machine), the cached settings read, and the watcher's transitions with a
      scripted status sequence.
- [ ] `doctor.py` and `pipeline.py` don't grow; `config_edit.py` shrinks.
- [ ] Playbook §8 (the keep-awake paragraph, `agentflow-playbook.md:431`) and §14 (one line per key, and the
      user-file key list), `docs/feature-map.md`, `ARCHITECTURES.md` §5 (the three new modules and
      `config_edit_user.py`) and a CHANGELOG **Changed** line are updated; the version is bumped (minor).
- [ ] `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Out of scope (deferred)

- Pausing, parking or cancelling a run at the floor (power q2: no). The runner only lets go of keep-awake.
- A `keep_awake` event in `events.jsonl` (power q3: no).
- Slice P2, the dashboard's idle CPU: its own issue after this one. F3, the full suite inside runs: #249.
- "On AC but discharging" (a weak charger), and throttling the work itself on battery.
- Treating Linux `Not charging` / `Unknown` with no AC as battery (D8): today's behaviour until a human widens it.
- A dashboard header chip that shows "on battery: runs may sleep".

## Decisions

D1–D5 are in `docs/specs/agentflow-power-proposal.md#Decisions` and hold here unchanged, as do its answers q1–q4.

| # | Decision |
|---|---|
| D6 | A policy key the runner can't use (an unparseable file, a non-bool switch, a floor that isn't an int in 5–50) takes its engine default (switch off, floor 10), with one stderr line naming the key or the file. AC and unknown power still hold. (idea q1, answer A) |
| D7 | With several Linux batteries, the level is the combined one: sum of `energy_now` / sum of `energy_full` where readable, otherwise the mean of the `capacity` values. (idea q2, answer A) |
| D8 | On Linux only `status == Discharging` on a system battery means battery; any other status with no AC online is `unknown` and holds as today. (idea q3, answer A) |
| D9 | `power_settings` reads only the user file's `power` block (as `pack._raw_state_dir` reads one key), not through `layers.load_user_settings`, which refuses the whole file for any bad key: a problem elsewhere in the file must not reset the power keys. Derived from D6. |
| D10 | A supply that isn't the machine's own battery counts for nothing: a Linux supply with `scope == Device` (a mouse, a headset) and a Windows `BatteryFlag` of 128 ("no system battery") give `unknown`. Without this a desktop with a wireless mouse would read as "on battery" and change its behaviour, which the power spec's Boundaries forbid. |
| D11 | The `pmset` child gets a fixed minimal environment (`PATH=/usr/bin:/bin`, `LC_ALL=C`) instead of `run_env.base(cfg)`: `holding()` has no `cfg`, and `run_env.base`'s purpose (no host tokens reach a child) is met by passing nothing inherited. `LC_ALL=C` keeps the output in the English the parser expects. |
| D12 | The range (5–50) and defaults live once, in `power_rules` (`FLOOR_MIN`, `FLOOR_MAX`, `DEFAULT_POLICY`); `validate`, the Settings field and `power_settings` import them, and a test checks `DEFAULT_POLICY` against `defaults/config.yaml`. |
| D13 | `holding()` keeps `platform` as its first positional parameter and adds `policy` and `status` as keyword-only (the power spec's sketch put `policy` first, which would break today's `holding("win32")` callers and tests). The first check writes a stderr line only when it does not hold; later checks write one only on a change. |
| D14 | The watcher thread owns the inhibitor on every platform, not only on Windows: one owner for start and stop, so there is no race between the caller and the watcher, and the block's end joins the thread, which stops the inhibitor on its way out. |
| D15 | Where there is no inhibitor (`describe(platform)` is `None`: no `caffeinate`, no `systemd-inhibit`, another OS), `holding()` starts no watcher and reads nothing, as today it does nothing there. A watcher there could hold nothing, and its "held" lines would be false. (API review, derived from Assumption 1 and today's contract) |
| D16 | With `AGENTFLOW_NO_KEEPAWAKE` set, `describe_policy()` reads no settings and no power status and says keep-awake is off, so `doctor` doesn't describe a policy no run applies, and no test reads the machine's power source (Assumption 2). The `doctor` status stays `ok`/`warn` as today. (API review, derived) |

## Open Questions

None. The power spec settles D1–D5 and q1–q4, and a human answered this issue's three idea questions (each as
recommended: D6–D8). D9–D14 are derived from those answers, the power spec's Boundaries and the code at `4a9a3899`;
a reviewer who disagrees with one should raise it before the plan.

**Resolved (2026-12-20, API review)**

1. Checked every interface against the code at `4606b841` (`keepawake.py`, `layers.py:26/68/225/246/403`,
   `pack.py:92`, `config_validate_hosts.py:411-451`, `config_edit.py:1167-1229`, `doctor.py:1137`) and the power
   spec's Design 1–3 and Contracts. The module has no route, message or event; no other spec's "Contracts this module
   needs" names `issue-248`; there is no decision record (ADR) to change. Made exact in "Contracts", without changing
   a decision: the dataclasses and constants, `should_hold`'s reasons in row order, `policy_from`'s handling of
   `None`, a non-mapping and `null` keys, `KEY_RULES` (one wording for `validate` and the stderr lines), the pure
   parser seams of `power_status` (`parse_pmset`, `read_supplies(sys_root)`, `status_from_supplies`,
   `status_from_windows`), `power_settings`' fixed stderr lines, lock and one-entry cache, `holding()`'s thread
   name, act-on-change rule and lines, `describe_policy`'s grammar and keyword seams, `validate`'s messages, and the
   Settings rows. Two derived details are recorded as D15 (no inhibitor → no watcher) and D16 (`describe_policy`
   under `AGENTFLOW_NO_KEEPAWAKE`). Nothing needed a human's answer.

## Next step

A human approves this spec (`Status: proposed` → `approved`). Then `writing-plans`, with `security-and-hardening`:
the change touches `layers.py`, a security-overlay path. The plan goes to `docs/plans/2026-12-20-power.md`.
