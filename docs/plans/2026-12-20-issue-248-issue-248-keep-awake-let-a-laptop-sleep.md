# Keep-awake lets a laptop sleep on battery (power P1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `keepawake.holding()` watches the power source every 60 s and holds its sleep inhibitor on AC or unknown power, and on battery only when the user's `power.keep_awake_on_battery` is on and the level is above `power.battery_floor_pct`.

**Architecture:** A pure rule module (`power_rules`) decides; an OS seam (`power_status`) reads the power source with no shell and bounded reads; a cached reader (`power_settings`) takes the two personal keys from the user file only. `keepawake.holding()` becomes a supervisor: one daemon watcher thread that owns the inhibitor on every platform and starts or stops it when the decision changes. `doctor` shows the policy through `keepawake.describe_policy()`. The two keys get the full config-key treatment (engine defaults, `USER_KEYS`, `validate`, a Settings section, playbook §14).

**Tech Stack:** Python 3.12 stdlib (`threading`, `subprocess`, `ctypes`, `re`, `os`) + `pyyaml`; pytest with `monkeypatch`, `tmp_path`, `capsys`.

**Spec:** `docs/specs/agentflow-issue-248.md` (the module's spec; its Contracts C1–C7 are exact and approved). Parent design: `docs/specs/agentflow-power-proposal.md` (§Design 1–5, D1–D5, q1–q4).

## Global Constraints

- Engine imports stay stdlib + `yaml` only; no third-party import, no `# noqa`, no `# type: ignore`, no `# pragma: no cover` (`test_invariants.py`).
- Every engine module is reached from `flow.py` (`test_invariants.py::test_every_engine_module_is_reached_by_an_entry`): **a new module must be imported by an existing engine module in the same task that creates it.**
- Every key in `agentflow/defaults/config.yaml` has a playbook §14 line and a Settings field or `_PROTECTED_KEYS` entry (`test_invariants.py`): the `power:` block lands in the same task as its §14 lines and its Settings rows.
- No project strings in engine files (`test_portability.py`).
- `pipeline.py` and `pr_sync_run.py` are not edited; `doctor.py` (1,340 lines) does not grow; `config_edit.py` (1,700) shrinks; no file over 1,000 lines grows except `agentflow/tests/test_config_edit.py`, which the spec and CLAUDE.md require a case in. New test files stay under 1,000 lines.
- The golden files `agentflow/tests/fixtures/explain/*.txt` stay byte-identical.
- Defaults: `power.keep_awake_on_battery: false`, `power.battery_floor_pct: 10`; range `FLOOR_MIN = 5` .. `FLOOR_MAX = 50`; `POWER_POLL_S = 60`; `pmset` `timeout=5`; inhibitor `wait(timeout=5)`.
- Every stderr line is `print(line, file=sys.stderr, flush=True)` with `OSError` suppressed; its text is fixed copy from the spec (C4, C5), never an exception's text or the user file's bytes.
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!` at the end of every task. Agents never commit; the runner does.
- Security overlay: `layers.py` changes (Task 2). Plan and review with `security-and-hardening`; the security checks are listed in each task that touches an OS read or the user file.

Test command prefix used below (`$T`): `uv run --no-project --with pyyaml --with pytest pytest` … `--import-mode=prepend -q`. Write it out in full when you run it (no shell variables).

## Review Focus

1. **A user file caught half-written** (Settings saving while a runner polls): that version gives the defaults and one stderr line; the next version is read normally and the old line is not repeated. Test in Task 3 (`test_a_broken_version_then_a_fixed_one`).
2. **Two watchers in one process** (`pipeline.advance` and the PR sync runner) calling `power_settings.current()` at once: one parse, one line. Test in Task 3 (`test_concurrent_calls_parse_once_and_warn_once`).
3. **A block that ends at once** (a run that stops for a human right after it starts): no inhibitor is left running, even if the watcher's first start lands after the event is set. Test in Task 4 (`test_a_block_that_ends_at_once_leaves_no_inhibitor`).
4. **A worn-out Linux battery with `energy_full` 0** (or a non-number): no `ZeroDivisionError`; the level falls back to `charge_*`, then `capacity`, then `None`. Test in Task 3 (`test_a_zero_energy_full_falls_back`).
5. **Linux AC online while a battery still says `Discharging`** (firmware lag on plug-in): AC wins, so the runner holds. Test in Task 3 (`test_mains_online_wins_over_a_discharging_battery`).

---

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/power_rules.py` (new, ~80 lines) | The rule table, the range, the defaults, the key wording. Pure: no file, clock, process, environment or stderr. | C1/C2: `Source`, `PowerStatus`, `PowerPolicy`, `FLOOR_MIN`, `FLOOR_MAX`, `DEFAULT_POLICY`, `KEY_RULES`, `should_hold(status, policy) -> tuple[bool, str]`, `policy_from(block) -> tuple[PowerPolicy, list[str]]` | `config_validate_hosts`, `config_edit_user`, `power_status`, `power_settings`, `keepawake` |
| `agentflow/power_status.py` (new, ~170 lines) | The OS seam: macOS `pmset`, Linux sysfs, Windows `GetSystemPowerStatus`; pure parsers. Never raises. | C3: `SYSFS_ATTRS`, `read_status(platform=None) -> PowerStatus`, `parse_pmset(text)`, `read_supplies(sys_root=Path("/sys"))`, `status_from_supplies(supplies)`, `status_from_windows(ac_line_status, battery_flag, battery_life_percent)`; private `_get_system_power_status() -> tuple[int, int, int]` (the ctypes call, the test seam) | `keepawake` |
| `agentflow/power_settings.py` (new, ~70 lines) | The policy from the engine defaults + the user file's `power` block only; cached by `(path, mtime_ns, size)` under a lock. Never raises. | C4: `current() -> PowerPolicy`; private `_LOCK`, `_cache`, `_defaults` (tests reset `_cache` and `_defaults`) | `keepawake` |
| `agentflow/keepawake.py` (97 → ~210 lines) | The watcher thread that owns the inhibitor; `describe_policy` for doctor. | C5/C6: `POWER_POLL_S`, `WATCHER_NAME`, `holding(platform=None, *, policy=None, status=None)`, `describe_policy(platform=None, *, policy=None, status=None) -> str`; unchanged `inhibitor_argv`, `describe`, `OFF_ENV`, `WHY`, `ES_*`, `_execution_state` | `pipeline`, `pr_sync_run`, `doctor` (unchanged importers) |
| `agentflow/config_edit_user.py` (new, ~80 lines) | *Your settings* sections (moved from `config_edit.py:1165-1229`), plus Power. | `_LINES`, `_MODELS`, `_USER_SECTIONS`, `USER_FIELD_KEYS` | `config_edit` (re-exports `USER_FIELD_KEYS` through its `__all__`) |

`keepawake` imports `power_settings` and `power_status` as modules (`from agentflow import power_rules, power_settings, power_status`) and resolves its defaults **at call time** (`power_settings.current`, `power_status.read_status`), so tests can monkeypatch them. `power_settings` calls `layers.read_config_text` / `layers.parse_config` through the `layers` module for the same reason.

Dependency order (each task needs the one before; they share files or contracts, so no parallel group): Task 1 → 2 → 3 → 4 → 5.

---

### Task 1: Move *Your settings* sections into `config_edit_user.py`

A pure move so Task 2 adds Power to a small file and `config_edit.py` shrinks.

**Depends on:** none

**Files:**
- Create: `agentflow/config_edit_user.py`
- Modify: `agentflow/config_edit.py:1165-1229` (remove `_LINES`, `_MODELS`, `_USER_SECTIONS`, `USER_FIELD_KEYS`; import them)
- Test: `agentflow/tests/test_config_edit.py`

**Interfaces:**
- Produces: `config_edit_user._USER_SECTIONS` (same type and rows as today), `config_edit_user.USER_FIELD_KEYS`, `_LINES`, `_MODELS`. `config_edit._USER_SECTIONS is config_edit_user._USER_SECTIONS`; `config_edit.USER_FIELD_KEYS` unchanged in value. `_PACK_FIELDS` and `_user_catalog` stay in `config_edit.py` (they read the pack form's `_SECTIONS`).

- [ ] **Step 1: Write the failing test** in `test_config_edit.py` (next to `test_the_user_form_holds_the_allow_list_and_nothing_else`):

```python
def test_the_user_sections_live_in_config_edit_user():
    from agentflow import config_edit_user

    assert config_edit._USER_SECTIONS is config_edit_user._USER_SECTIONS
    assert config_edit.USER_FIELD_KEYS == config_edit_user.USER_FIELD_KEYS
    assert [title for title, _, _ in config_edit_user._USER_SECTIONS] == [
        "Workspace", "Across repositories", "Dashboard", "Budgets", "Usage window", "Reminders", "Models",
        "Integrations"]
```

- [ ] **Step 2: Run it and see it fail** — `uv run --no-project --with pyyaml --with pytest pytest "agentflow/tests/test_config_edit.py::test_the_user_sections_live_in_config_edit_user" --import-mode=prepend -q` → FAIL, `No module named 'agentflow.config_edit_user'`.
- [ ] **Step 3: Move the block.** Cut lines 1165-1229 (the comment header through `USER_FIELD_KEYS`) verbatim into `config_edit_user.py` with a module docstring ("The Settings page's *Your settings* sections: the allow-list of keys written to the user file") and the imports it needs (`from agentflow import integrations, layers`). In `config_edit.py` add `from agentflow.config_edit_user import _USER_SECTIONS, USER_FIELD_KEYS` (import `_LINES`/`_MODELS` only if `config_edit.py` still uses them; ruff must pass). Leave `integrations` imported in `config_edit.py` only if still used there.
- [ ] **Step 4: Run the file** — `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py --import-mode=prepend -q` → all pass (the catalog tests prove nothing else moved).
- [ ] **Step 5: Gates and lint** — `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q` → pass; `uvx ruff@0.17.4 check .` → `All checks passed!`; `wc -l agentflow/config_edit.py` → below 1700.

---

### Task 2: The rule module and the two personal keys

**Depends on:** Task 1

**Files:**
- Create: `agentflow/power_rules.py`, `agentflow/tests/test_power_rules.py`, `agentflow/tests/test_power_keys.py`
- Modify: `agentflow/defaults/config.yaml` (a `power:` block after `dashboard:`, ~line 212), `agentflow/layers.py:26-34` (`USER_KEYS`), `agentflow/config_validate_hosts.py` (`power()` after `dashboard()`, ~line 429), `agentflow/config_validate.py:92` (`v.power()` after `v.dashboard()`), `agentflow/config_edit_user.py` (Power section), `agentflow/tests/test_config_edit.py`, `docs/agentflow-playbook.md` §14 (the user-file key list at ~line 855; two key lines after `github_enterprise.connections`, ~line 936)

**Interfaces:**
- Produces: C1/C2 exactly as in the spec (`power_rules.Source`, `PowerStatus(source, percent)`, `PowerPolicy(keep_awake_on_battery, battery_floor_pct)` — both `@dataclass(frozen=True)` — `FLOOR_MIN`, `FLOOR_MAX`, `DEFAULT_POLICY`, `KEY_RULES`, `should_hold`, `policy_from`). `_HostChecks.power() -> None`.

- [ ] **Step 1: Write the failing rule tests** in `test_power_rules.py`:

```python
BAT, AC = "battery", "ac"
ON, OFF = PowerPolicy(True, 10), PowerPolicy(False, 10)

@pytest.mark.parametrize("status, policy, expected", [
    (PowerStatus(AC, 5), ON, (True, "on AC power")),
    (PowerStatus(AC, None), OFF, (True, "on AC power")),
    (PowerStatus("unknown", 3), OFF, (True, "power source unknown")),
    (PowerStatus("ups", 50), OFF, (True, "power source unknown")),          # any other value
    (PowerStatus(BAT, 90), OFF, (False, "on battery; keep-awake on battery is off")),
    (PowerStatus(BAT, None), ON, (False, "on battery; the level is unknown")),
    (PowerStatus(BAT, 10), ON, (False, "battery at 10%, at or below the 10% floor")),   # == floor lets go
    (PowerStatus(BAT, 0), ON, (False, "battery at 0%, at or below the 10% floor")),
    (PowerStatus(BAT, 11), ON, (True, "on battery at 11%; releases at 10%")),            # floor + 1 holds
])
def test_should_hold_table(status, policy, expected): ...
```

and `policy_from`: `None` → `(DEFAULT_POLICY, [])`; `{}` → `(DEFAULT_POLICY, [])`; `{"keep_awake_on_battery": None, "battery_floor_pct": None}` → `(DEFAULT_POLICY, [])`; `"x"` and `[1]` → `(DEFAULT_POLICY, ["power"])`; `{"keep_awake_on_battery": True, "battery_floor_pct": 20, "other": 1}` → `(PowerPolicy(True, 20), [])`; edges 5 and 50 accepted; for the switch `"yes"` and `1` → default switch, `["power.keep_awake_on_battery"]`, the floor kept; for the floor `4, 0, 51, True, "10", 10.5` → default floor, `["power.battery_floor_pct"]`, the switch kept; both bad → both keys, in that order. Plus `test_key_rules_wording`: `KEY_RULES == {"power.keep_awake_on_battery": "must be true or false", "power.battery_floor_pct": "must be a whole number from 5 to 50"}`.

- [ ] **Step 2: Write the failing key tests** in `test_power_keys.py` (own 2-line `issues_for(tmp_cfg, patch)` helper as in `test_config.py:24`, using `load_config` and `config_validate.validate`):
  - `test_default_policy_matches_the_engine_defaults`: `power_rules.policy_from(layers.parse_config(layers.ENGINE_DEFAULTS.read_text(encoding="utf-8"))["power"]) == (power_rules.DEFAULT_POLICY, [])` (D12).
  - `test_validate_refuses_a_bad_switch_and_floor`: for each bad switch `("yes", 1)` the errors are exactly `[("error", "power.keep_awake_on_battery")]` with message `must be true or false`; for each bad floor `(4, 0, 51, True, "10", 10.5)` exactly `[("error", "power.battery_floor_pct")]` with `must be a whole number from 5 to 50`; `{"power": "on"}` → `("error", "power")`, message `must be a mapping`; good values `(True, 5)`, `(False, 50)` → no error.
  - `test_a_pack_that_sets_a_power_key_is_warned`: a pack with `{"power": {"battery_floor_pct": 20}}` → a `warning` at `power.battery_floor_pct` whose message contains `is a personal setting and is ignored in a pack`; same for the switch.
  - `test_the_user_file_may_hold_both_keys`: write `{"power": {"keep_awake_on_battery": True, "battery_floor_pct": 20}}` to `layers.user_config_path()`; `layers.load_user_settings()` does not raise; a user file with `{"power": {"other": 1}}` raises `LayerError` (unknown keys stay refused there; `USER_KEYS` names exactly the two keys, no `power.*` wildcard).
- [ ] **Step 3: Write the failing Settings test** in `test_config_edit.py` (beside `test_the_depth_saves_to_the_user_file`), and update Task 1's title list to put `"Power"` after `"Across repositories"`:

```python
def test_the_power_keys_save_to_the_user_file():
    from agentflow import layers

    fields = _user_fields()
    assert fields[("power", "keep_awake_on_battery")]["kind"] == "bool"
    floor = fields[("power", "battery_floor_pct")]
    assert (floor["kind"], floor["min"], floor["max"]) == ("int", 5, 50)
    _user_save((["power", "keep_awake_on_battery"], True), (["power", "battery_floor_pct"], 20))
    assert yaml.safe_load(layers.user_config_path().read_text(encoding="utf-8")) == {
        "power": {"keep_awake_on_battery": True, "battery_floor_pct": 20}}
    for bad in (4, 0, 51):
        with pytest.raises(config_edit.EditError):
            _user_propose((["power", "battery_floor_pct"], bad))
    with pytest.raises(config_edit.EditError):
        _user_propose((["power", "keep_awake_on_battery"], "yes"))
```

- [ ] **Step 4: Run and see them fail** — `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_power_rules.py agentflow/tests/test_power_keys.py "agentflow/tests/test_config_edit.py::test_the_power_keys_save_to_the_user_file" "agentflow/tests/test_config_edit.py::test_the_user_sections_live_in_config_edit_user" --import-mode=prepend -q` → FAIL (no module `power_rules`, no `power` fields).
- [ ] **Step 5: Implement `agentflow/power_rules.py`** per C1/C2. `should_hold` evaluates the six rows in order. `policy_from`: a switch is usable iff `type(v) is bool`; a floor iff `type(v) is int and FLOOR_MIN <= v <= FLOOR_MAX`.
- [ ] **Step 6: Wire the keys.**
  - `defaults/config.yaml`: after the `dashboard:` block, a `power:` block with a comment line saying it is personal (user file only; a pack's value is ignored) and `keep_awake_on_battery: false` / `battery_floor_pct: 10`, each with a one-line comment (the §6 meanings).
  - `layers.USER_KEYS`: add `"power.keep_awake_on_battery", "power.battery_floor_pct"` (exact keys, no wildcard).
  - `_HostChecks.power()`: `block = self.cfg.merged.get("power")`; not `None` and not a `dict` → `self.error("power", "must be a mapping")`; a `dict` → for each key in `power_rules.policy_from(block)[1]`, `self.error(key, power_rules.KEY_RULES[key])`; then `self.personal_in_pack(k)` for both dotted keys. Call `v.power()` after `v.dashboard()` in `config_validate.py`.
  - `config_edit_user.py`: after "Across repositories", `("Power", "Read by every running run within a minute; no restart.", [...])` with the two rows of C7 verbatim (`FLOOR_MIN`/`FLOOR_MAX` imported from `power_rules`).
  - Playbook §14: add `power.keep_awake_on_battery` and `power.battery_floor_pct` to the user-file key list (~line 855), and two lines in the form `` - `power.keep_awake_on_battery`: `false` by default. … A personal key: set it in the user file (*Settings → Your settings → Power*); a pack's value is ignored. The Settings page may change it. `` and the same for the floor (`10` by default, a whole number from 5 to 50; at or below it, keep-awake on battery lets go). Each says a running runner reads it within a minute.
- [ ] **Step 7: Run the task's tests** (Step 4 command) → PASS; then `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_power_rules.py agentflow/tests/test_power_keys.py agentflow/tests/test_config_edit.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q` → PASS (the invariants prove the §14 lines, the Settings fields and that `power_rules` is reached).
- [ ] **Step 8: Validate and lint** — `bin/agentflow validate` → `0 warnings`; `bin/agentflow config show --effective power` → both keys from the `engine` layer; `uvx ruff@0.17.4 check .` → `All checks passed!`.

**Security checks (layers.py, security overlay):** `USER_KEYS` gains exactly two literal keys, no pattern; `check_user` still refuses any other `power.*` key; a pack value stays ignored for the runner (Task 3 never reads a pack) and is warned in `validate`.

---

### Task 3: Read the power source and the policy; `doctor` names them

**Depends on:** Task 2

**Files:**
- Create: `agentflow/power_status.py`, `agentflow/power_settings.py`, `agentflow/tests/test_power_status.py`, `agentflow/tests/test_power_settings.py`
- Modify: `agentflow/keepawake.py` (imports, `describe_policy`), `agentflow/doctor.py:1137-1143` (`_keepawake_check`), `agentflow/tests/test_keepawake.py` (`describe_policy` cases), `agentflow/tests/test_doctor.py` (one case beside `test_no_sleep_inhibitor_is_a_warning`, line 275)

**Interfaces:**
- Consumes: `power_rules.PowerStatus`, `PowerPolicy`, `DEFAULT_POLICY`, `KEY_RULES`, `policy_from`, `should_hold` (Task 2); `layers.user_config_path`, `layers.read_config_text`, `layers.parse_config`, `layers.ConfigRefused`, `layers.MAX_CONFIG_BYTES`, `layers.ENGINE_DEFAULTS`.
- Produces: C3 `power_status.*`, C4 `power_settings.current()`, C6 `keepawake.describe_policy(platform=None, *, policy=None, status=None) -> str`. Task 4 uses `power_status.read_status`, `power_settings.current` and the private helpers `keepawake._policy_or_default(policy) -> PowerPolicy` and `keepawake._status_or_unknown(status) -> PowerStatus` (each calls the callable and returns `DEFAULT_POLICY` / `PowerStatus("unknown", None)` if it raises) and `keepawake._say(line: str) -> None` (the stderr writer).

- [ ] **Step 1: Write the failing `power_status` tests** (`test_power_status.py`; no test reads the machine: every `read_status` test monkeypatches `power_status.shutil.which`, `power_status.subprocess.run` or `power_status._get_system_power_status`).
  - `parse_pmset` fixtures (inline strings): `"Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t100%; charged; 0:00 remaining present: true"` → `("ac", 100)`; AC charging 80% → `("ac", 80)`; `"Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t54%; discharging; 3:10 remaining"` → `("battery", 54)`; `'UPS Power'` → source `"unknown"`; garbage and `""` → `("unknown", None)`; `"x" * (1 << 20) + "Now drawing from 'AC Power'"` → `("unknown", None)` (only the first 4,096 characters); a level of `150%` → `100`; a battery line with no `%` → percent `None`.
  - `read_status("darwin")`: `which` → `None` gives `("unknown", None)`; `run` raising `subprocess.TimeoutExpired` gives `unknown`; a `CompletedProcess` with `returncode=1` gives `unknown`; a success records the call and asserts `argv == ["/usr/bin/pmset", "-g", "batt"]`, `kw["env"] == {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}`, `kw["timeout"] == 5`, `kw["stdin"] is subprocess.DEVNULL`, `kw["stderr"] is subprocess.DEVNULL`, `kw.get("shell", False) is False`, and stdout bytes `b"Now drawing from 'Battery Power'\n -InternalBattery-0\t33%"` → `("battery", 33)`. `read_status("sunos5")` → `unknown` with `run` patched to fail the test. `read_status("linux")` with `power_status.read_supplies` monkeypatched (it must be called with no argument, so production reads `/sys`) returns `status_from_supplies` of its result, and one that raises gives `unknown`.
  - Sysfs, with a helper `supply(root, name, **attrs)` writing files under `tmp_path/"class/power_supply"/name`: laptop on AC (`AC` Mains online 1, `BAT0` Battery Charging capacity 80) → `("ac", 80)`; discharging (`AC` online 0, `BAT0` Discharging capacity 42) → `("battery", 42)`; desktop with no supply dir → `("unknown", None)`; two batteries with `energy_now` 30/20 and `energy_full` 50/50 → `("battery", 50)`; two with only `capacity` 40 and 61 → `round(50.5)` = `50`; a `Device`-scope mouse battery Discharging on a desktop → `("unknown", …)`; `Not charging` and `Unknown` with AC offline → `unknown`; `test_mains_online_wins_over_a_discharging_battery` → `ac`; `test_a_zero_energy_full_falls_back` (`energy_full` 0, `capacity` 70 → `70`; and with no `capacity` → `None`, no exception); one Discharging battery plus one `Not charging` → `battery`.
  - `read_supplies`: an entry that is a symlink to a directory outside `sys_root` is skipped; 17 entries → 16 dicts (sorted, the last name dropped); a `capacity` file of 200 bytes → its value is at most 64 characters; a file that is not readable (a directory named `status`) is absent from the dict; only `SYSFS_ATTRS` keys appear.
  - `status_from_windows(1, 0, 80)` → `("ac", 80)`; `(0, 0, 33)` → `("battery", 33)`; `(255, 0, 50)` → `unknown`; `(0, 0, 255)` → `("battery", None)`; `(0, 128, 50)` → `unknown`; `(0, 0, 120)` → `100`. `read_status("win32")` with `_get_system_power_status` → `(0, 0, 33)` gives `("battery", 33)`, and one that raises gives `unknown`.
- [ ] **Step 2: Write the failing `power_settings` tests** (`test_power_settings.py`). An autouse fixture: `monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))`, `monkeypatch.setattr(power_settings, "_cache", None)`, `monkeypatch.setattr(power_settings, "_defaults", None)`. Helper `write(text)` writes `tmp_path/"agentflow/config.yaml"`. Count parses by wrapping `layers.parse_config` with `monkeypatch.setattr(layers, "parse_config", counting)`.
  - no file → `DEFAULT_POLICY`, `capsys` stderr empty; `user_config_path` raising `RuntimeError` → `DEFAULT_POLICY`, silent; an empty file and one with only `workspace:` keys → defaults, silent.
  - valid `power: {keep_awake_on_battery: true, battery_floor_pct: 25}` → `PowerPolicy(True, 25)`; only the switch set → floor 10.
  - `"power: [\n"` → defaults, stderr exactly `f"agentflow: {path} is not valid YAML; using the default power settings\n"`; `"- a\n"` → `… is not a mapping; …`; `"power: 3\n"` → `… has a power value that is not a mapping; …`; a file over `layers.MAX_CONFIG_BYTES` → `… is larger than 131072 bytes; …`; a directory at the file's path → `… cannot be read; …`.
  - a bad floor `power: {keep_awake_on_battery: true, battery_floor_pct: 70}` → `PowerPolicy(True, 10)` and stderr exactly `f"agentflow: power.battery_floor_pct in {path} must be a whole number from 5 to 50; using 10\n"`; a bad switch → `… must be true or false; using false`.
  - D9: `workspace: {depth: "deep"}` (a key `load_user_settings` refuses) beside valid power keys → the power keys are read.
  - caching: two calls on an unchanged file → one parse, and the second call writes no stderr; rewriting with different content (different size) → parsed again.
  - `test_a_broken_version_then_a_fixed_one`: broken → one line; fixed → the new policy, no new line.
  - `test_concurrent_calls_parse_once_and_warn_once`: a bad-floor file, 8 threads calling `current()` behind a `threading.Barrier` → all results equal `PowerPolicy(True, 10)`, one parse, one stderr line.
- [ ] **Step 3: Write the failing `describe_policy` and doctor tests.** In `test_keepawake.py` (`which["caffeinate"] = "/usr/bin/caffeinate"`, `monkeypatch.delenv(keepawake.OFF_ENV, raising=False)`, `platform="darwin"`, callables passed as keywords):
  - `(OFF, ac)` → `"caffeinate; on battery: off (the machine may sleep on battery); now: AC power"`
  - `(ON, battery 33)` → `"caffeinate; on battery: on until 10%; now: battery 33% (holding)"`
  - `(ON, battery 10)` → `"…; now: battery 10% (not holding)"`; `(OFF, battery None)` → `"…; on battery: off (the machine may sleep on battery); now: battery, level unknown (not holding)"`; `(ON, unknown)` → `"…; now: power source unknown"`
  - no caffeinate → starts with `"no inhibitor; on battery: "`
  - both callables raising → `"caffeinate; on battery: off (the machine may sleep on battery); now: power source unknown"`
  - `OFF_ENV=1` with callables that `pytest.fail` → `"caffeinate; keep-awake is off (AGENTFLOW_NO_KEEPAWAKE is set)"`
  - with no keywords, `describe_policy("darwin")` calls `power_settings.current` and `power_status.read_status("darwin")` (both monkeypatched, the second records its argument).

  In `test_doctor.py`: `test_the_keep_awake_row_names_the_policy_and_the_power_state` — `monkeypatch.delenv(keepawake.OFF_ENV, raising=False)`, `keepawake.describe` → `"caffeinate"`, `power_settings.current` → `PowerPolicy(True, 10)`, `power_status.read_status` → `PowerStatus("battery", 33)`; the row is `("ok", "caffeinate; on battery: on until 10%; now: battery 33% (holding)")`. `test_no_sleep_inhibitor_is_a_warning` stays as is, and gains an assert that `check.fix == "keep the machine awake yourself during long runs"`.
- [ ] **Step 4: Run and see them fail** — `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_power_status.py agentflow/tests/test_power_settings.py agentflow/tests/test_keepawake.py agentflow/tests/test_doctor.py --import-mode=prepend -q` → FAIL (no modules, no `describe_policy`).
- [ ] **Step 5: Implement `power_status.py`** per C3 and spec §Design 2. Linux rules in `status_from_supplies`, over dicts whose `scope` is not `Device`:
  1. any `type` in `("Mains", "USB")` with `online == "1"` → `ac`;
  2. else any `type == "Battery"` with `status == "Discharging"` → `battery`;
  3. else `unknown`.
  Percent (for every result, from the system batteries): if every one has `energy_now` and `energy_full` that parse as ints and the `energy_full` sum is > 0, `round(100 * sum_now / sum_full)`; else the same with `charge_*`; else the rounded mean of `capacity` values that parse as ints in 0–100; else `None`. Clamp to 0–100. pmset level: the first `(\d{1,3})%` on the first line containing `InternalBattery`. `_get_system_power_status()` uses a `ctypes.Structure` of `ACLineStatus`, `BatteryFlag`, `BatteryLifePercent`, `SystemStatusFlag` (bytes) and two `DWORD`s, via `ctypes.WinDLL("kernel32")`; `ctypes` is imported inside it, as `keepawake._execution_state` does.
- [ ] **Step 6: Implement `power_settings.py`** per C4. `_defaults` is the engine defaults' `power` block (read once with `layers.read_config_text(layers.ENGINE_DEFAULTS)` + `layers.parse_config`; on any failure `{}`, which gives `DEFAULT_POLICY`). Under `_LOCK`: stat the user file; a missing one → `DEFAULT_POLICY` (no cache entry needed); a key equal to `_cache[0]` → `_cache[1]`; else read, merge `{**_defaults, **user_power}`, `policy_from`, write the lines (C4 texts; `{default}` is `"false"`/`"true"` for the switch, `str(n)` for the floor, from `DEFAULT_POLICY`), store `_cache = (key, policy)`. The whole body is wrapped so it never raises (fall back to `DEFAULT_POLICY`).
- [ ] **Step 7: Implement `describe_policy`, `_policy_or_default`, `_status_or_unknown`, `_say` in `keepawake.py`** per C6, and switch `doctor._keepawake_check`'s `ok` detail to `keepawake.describe_policy()` (the `warn` row byte for byte unchanged; the function does not grow). Update the module docstring with one paragraph on the battery policy.
- [ ] **Step 8: Run the task's tests** (Step 4 command) → PASS; `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q` → PASS; `wc -l agentflow/doctor.py` → 1340 or fewer; `uvx ruff@0.17.4 check .` → `All checks passed!`.

**Security checks:** `pmset` runs with an absolute path from `shutil.which`, no shell, a fixed two-variable environment (no inherited variable, so no host token reaches it), `stdin`/`stderr` to `DEVNULL`, `timeout=5`, and only 4,096 characters of its output are parsed. Sysfs reads are capped (16 entries, 64 bytes per file, `SYSFS_ATTRS` only) and each entry must `realpath` under `sys_root`. `power_settings` reads only the user's own file through `layers.read_config_text` (its size cap) and `layers.parse_config` (`safe_load`-based, merge-key bomb refused), never a pack or repository bytes; its stderr lines carry only the path, the fixed reasons and the fixed `KEY_RULES` text — never a value from the file.

---

### Task 4: The watcher in `holding()`

**Depends on:** Task 3

**Files:**
- Modify: `agentflow/keepawake.py:70-97` (`holding`, plus `POWER_POLL_S`, `WATCHER_NAME`, `_watch`)
- Test: `agentflow/tests/test_keepawake.py`

**Interfaces:**
- Consumes: `power_rules.should_hold`, `DEFAULT_POLICY`, `PowerStatus`; `keepawake._policy_or_default`, `_status_or_unknown`, `_say` (Task 3); `power_settings.current`, `power_status.read_status` (resolved at call time).
- Produces: C5 — `POWER_POLL_S: float = 60`, `WATCHER_NAME = "agentflow-keepawake"`, `holding(platform: str | None = None, *, policy=None, status=None) -> Iterator[None]`. Callers (`pipeline.py:381`, `pr_sync_run.py:262`) are unchanged.

- [ ] **Step 1: Make the existing tests watcher-safe.** Add an autouse fixture that stubs `power_status.read_status` → `PowerStatus("ac", None)` and `power_settings.current` → `DEFAULT_POLICY` (no test reads the machine or the user file), and a helper `_until(predicate, timeout=5.0) -> bool` that polls every 10 ms. The inside-block asserts of `test_windows_holds_the_execution_state_for_the_block` and `test_holding_starts_the_inhibitor_and_ends_it_with_the_block` become `assert _until(lambda: <today's condition>)`; their after-block asserts stay exact (the join makes them deterministic). Every other existing case is unchanged.
- [ ] **Step 2: Write the failing watcher tests** with `monkeypatch.setattr(keepawake, "POWER_POLL_S", 0.01)`, a fake `Popen` class recording starts and `terminate()` calls, `inhibitor_argv` → `["inhibit", str(pid)]`, a mutable `state = {"status": PowerStatus(...), "policy": PowerPolicy(...)}` passed as `status=lambda: state["status"]`, `policy=lambda: state["policy"]`:
  - `test_unplugging_with_the_switch_off_lets_go`: AC → started; set battery 50 → `_until` one terminate; stderr has exactly one `agentflow: keep-awake released: on battery; keep-awake on battery is off` line.
  - `test_the_floor_lets_go`: switch on, battery 11 → held; 10 → released with `battery at 10%, at or below the 10% floor`.
  - `test_plugging_in_holds_again`: battery (switch off) → nothing started, the first line is `released`; AC → started, a `agentflow: keep-awake held: on AC power` line.
  - `test_turning_the_switch_on_holds_on_battery`: battery 50 switch off → not held; policy → `PowerPolicy(True, 10)` → started.
  - `test_the_first_hold_writes_no_line`: AC throughout → stderr empty, and after many polls still one start (no line, no restart while unchanged).
  - `test_the_block_end_stops_the_thread_and_the_inhibitor`: after the block, no thread named `WATCHER_NAME` in `threading.enumerate()` and every started fake was terminated.
  - `test_a_block_that_ends_at_once_leaves_no_inhibitor`: `with holding(): pass` with a slow `status` (sleeps 0.05 s) → starts == terminates.
  - `test_raising_callables_never_fail_the_block`: `status` and `policy` raise → the block runs, the inhibitor is held (unknown holds), nothing raises; the block's own `RuntimeError` propagates unchanged.
  - `test_a_failed_start_is_not_retried_while_unchanged`: `Popen` raises `OSError` → one attempt over many polls.
  - `test_windows_calls_come_from_the_watcher_thread`: `_execution_state` records `threading.current_thread().name`; every name is `WATCHER_NAME`; flags are `[0x80000001, 0x80000000]` after the block.
  - `test_no_inhibitor_means_no_watcher` (D15): `inhibitor_argv` → `None`, `status`/`policy` that `pytest.fail`; no `WATCHER_NAME` thread during the block.
  - `test_the_switch_reads_nothing`: `OFF_ENV=1` with failing callables → no thread, no line.
- [ ] **Step 3: Run and see them fail** — `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_keepawake.py --import-mode=prepend -q` → the new cases FAIL.
- [ ] **Step 4: Implement `holding()`.** `platform = sys.platform if platform is None else platform`; `OFF_ENV` set or `describe(platform) is None` → `yield` and return. Otherwise resolve `policy or power_settings.current` and `status or (lambda: power_status.read_status(platform))`, read `POWER_POLL_S` once, start `threading.Thread(target=_watch, name=WATCHER_NAME, daemon=True, args=(…, stop_event, poll))`, `try: yield` / `finally: stop_event.set(); thread.join()`. The watcher, whose act-on-change and line rules the tests alone don't pin:

```python
def _watch(platform, policy, status, stop, poll):
    held, first, proc = False, True, None        # "not held" before the first decision
    try:
        while True:
            with contextlib.suppress(Exception):
                hold, reason = should_hold(_status_or_unknown(status), _policy_or_default(policy))
                changed = hold != held
                if changed:
                    proc = _start(platform) if hold else _stop(platform, proc)   # _stop returns None
                    held = hold
                if (changed and not first) or (first and not hold):
                    _say(f"agentflow: keep-awake {'held' if hold else 'released'}: {reason}")
                first = False
            if stop.wait(poll):
                return
    finally:
        if held:
            with contextlib.suppress(Exception):
                _stop(platform, proc)
```

  `_start` is today's start (`Popen(inhibitor_argv(os.getpid(), platform), stdin/stdout/stderr=DEVNULL, **platform_compat.detach_options())` with `OSError`/`ValueError` suppressed → `None`; on `win32`, `_execution_state(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)`, suppressed). `_stop` is today's stop (`terminate()` then `wait(timeout=5)`, suppressed; on `win32`, `_execution_state(ES_CONTINUOUS)`). Update the module docstring: the watcher, the 60 s poll, the battery policy, and that the watcher thread owns the inhibitor.
- [ ] **Step 5: Run the file** (Step 3 command) → all PASS, 3 times in a row to show no flake; `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_pipeline.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q` → PASS (conftest's `inhibitor_argv` stub means no watcher starts elsewhere); `git diff --stat agentflow/pipeline.py agentflow/pr_sync_run.py` → empty; `uvx ruff@0.17.4 check .` → `All checks passed!`.

**Security checks:** the watcher touches only the inhibitor it started (never another `caffeinate`, power F4); the thread is joined with no timeout and every blocking call in it is bounded (`pmset` 5 s, `wait` 5 s), so it never outlives the block; nothing in it can raise into the run.

---

### Task 5: Docs, changelog and version

**Depends on:** Task 4

**Files:**
- Modify: `docs/agentflow-playbook.md` (§8 keep-awake paragraph, line 431; the `doctor` row in §12, line 698: `keep awake` now names the policy and the power state), `docs/feature-map.md` ("Gates and machines"), `ARCHITECTURES.md` §5 (the `keepawake.py` row at line 272 plus rows for `power_rules.py`, `power_status.py`, `power_settings.py`, `config_edit_user.py`), `docs/specs/agentflow-power-proposal.md` (one line under its slices pointing P1 to `docs/specs/agentflow-issue-248.md`), `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py:27`
- Test: `agentflow/tests/test_feature_map.py`, `agentflow/tests/test_packaging.py`

- [ ] **Step 1: Playbook §8.** Rewrite the paragraph at line 431: on AC (or when the power source can't be read) the runner holds as today; on battery it lets the machine sleep unless `power.keep_awake_on_battery` is on, and then lets go at or below `power.battery_floor_pct` (default 10); it checks every 60 s and prints one `agentflow: keep-awake held|released: <reason>` line per change; a sleeping machine pauses the run, which goes on when the machine wakes; `AGENTFLOW_NO_KEEPAWAKE=1` still turns it off.
- [ ] **Step 2: Feature map.** Add `### \`keep-awake\`: Keep the machine awake while a run works, and let a laptop sleep on battery`, in the section's format: **Files:** the user config's `power.keep_awake_on_battery` and `power.battery_floor_pct`; **See it work:** `bin/agentflow doctor`'s `keep awake` row (e.g. `caffeinate; on battery: off (the machine may sleep on battery); now: AC power`) and the runner's stderr `keep-awake released:` line on unplugging; **Code:** `keepawake.py`, `power_rules.py`, `power_status.py`, `power_settings.py`.
- [ ] **Step 3: ARCHITECTURES §5 and the power spec pointer** as listed above.
- [ ] **Step 4: CHANGELOG and version.** Under `## [Unreleased]` → `### Changed`: "Keep-awake lets a laptop sleep on battery by default: `power.keep_awake_on_battery` (off) and `power.battery_floor_pct` (10) in *Settings → Your settings → Power*, checked every 60 s; `doctor` names the policy and the power state (#248)." Then bump to the next minor above `main`'s (`3.93` → `3.94` unless `main` moved on: check `git show origin/main:agentflow/pack.py | grep ENGINE_VERSION`) in `pyproject.toml` and `ENGINE_VERSION`, rename `## [Unreleased]` to `## [3.94] - 2026-12-20` and add an empty `## [Unreleased]` above it.
- [ ] **Step 5: Run** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q` → PASS; `bin/agentflow validate` → `0 warnings`; `uvx ruff@0.17.4 check .` → `All checks passed!`; `wc -l agentflow/doctor.py agentflow/config_edit.py` → doctor ≤ 1340, config_edit < 1700.
- [ ] **Step 6: Manual check (a human, once on a Mac; not in a run):** start a run, unplug, and within 60 s `pmset -g assertions` no longer lists the runner's `caffeinate`; plug in and it returns.
