"""The keep-awake power rules: when the inhibitor holds, and how the two personal `power` keys are read.

Pure: no file, clock, process, environment or stderr. `power_status` reads the OS, `power_settings` reads the user
file; both feed these rules."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Source = Literal["ac", "battery", "unknown"]


@dataclass(frozen=True)
class PowerStatus:
    source: Source
    percent: int | None  # 0-100; None when the OS doesn't say


@dataclass(frozen=True)
class PowerPolicy:
    keep_awake_on_battery: bool
    battery_floor_pct: int


FLOOR_MIN = 5
FLOOR_MAX = 50
DEFAULT_POLICY = PowerPolicy(keep_awake_on_battery=False, battery_floor_pct=10)
KEY_RULES: dict[str, str] = {  # dotted key -> the rule's wording, shared by validate and power_settings
    "power.keep_awake_on_battery": "must be true or false",
    "power.battery_floor_pct": f"must be a whole number from {FLOOR_MIN} to {FLOOR_MAX}",
}


def should_hold(status: PowerStatus, policy: PowerPolicy) -> tuple[bool, str]:
    """Whether the inhibitor should hold now, and why. The first matching row wins; it never raises."""
    if status.source == "ac":
        return True, "on AC power"
    if status.source != "battery":
        return True, "power source unknown"
    if not policy.keep_awake_on_battery:
        return False, "on battery; keep-awake on battery is off"
    percent, floor = status.percent, policy.battery_floor_pct
    if percent is None:
        return False, "on battery; the level is unknown"
    if percent <= floor:
        return False, f"battery at {percent}%, at or below the {floor}% floor"
    return True, f"on battery at {percent}%; releases at {floor}%"


def policy_from(block: object) -> tuple[PowerPolicy, list[str]]:
    """The policy a `power` block says, and the dotted keys it could not use (each of those takes its default).
    Any other key in `block` is ignored. Never raises."""
    if block is None:
        return DEFAULT_POLICY, []
    if not isinstance(block, dict):
        return DEFAULT_POLICY, ["power"]
    bad: list[str] = []
    switch = block.get("keep_awake_on_battery")
    if switch is None:
        switch = DEFAULT_POLICY.keep_awake_on_battery
    elif type(switch) is not bool:
        bad.append("power.keep_awake_on_battery")
        switch = DEFAULT_POLICY.keep_awake_on_battery
    floor = block.get("battery_floor_pct")
    if floor is None:
        floor = DEFAULT_POLICY.battery_floor_pct
    elif type(floor) is not int or not FLOOR_MIN <= floor <= FLOOR_MAX:
        bad.append("power.battery_floor_pct")
        floor = DEFAULT_POLICY.battery_floor_pct
    return PowerPolicy(switch, floor), bad
