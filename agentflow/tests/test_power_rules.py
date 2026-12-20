from __future__ import annotations

import pytest

from agentflow.power_rules import (
    DEFAULT_POLICY, FLOOR_MAX, FLOOR_MIN, KEY_RULES, PowerPolicy, PowerStatus, policy_from, should_hold,
)

BAT, AC = "battery", "ac"
ON, OFF = PowerPolicy(True, 10), PowerPolicy(False, 10)


@pytest.mark.parametrize("status, policy, expected", [
    (PowerStatus(AC, 5), ON, (True, "on AC power")),
    (PowerStatus(AC, None), OFF, (True, "on AC power")),
    (PowerStatus("unknown", 3), OFF, (True, "power source unknown")),
    (PowerStatus("ups", 50), OFF, (True, "power source unknown")),  # any other value
    (PowerStatus(BAT, 90), OFF, (False, "on battery; keep-awake on battery is off")),
    (PowerStatus(BAT, None), ON, (False, "on battery; the level is unknown")),
    (PowerStatus(BAT, 10), ON, (False, "battery at 10%, at or below the 10% floor")),  # == floor lets go
    (PowerStatus(BAT, 0), ON, (False, "battery at 0%, at or below the 10% floor")),
    (PowerStatus(BAT, 11), ON, (True, "on battery at 11%; releases at 10%")),  # floor + 1 holds
])
def test_should_hold_table(status, policy, expected):
    assert should_hold(status, policy) == expected


def test_the_defaults_and_the_range():
    assert DEFAULT_POLICY == PowerPolicy(False, 10)
    assert (FLOOR_MIN, FLOOR_MAX) == (5, 50)
    assert PowerPolicy.__dataclass_params__.frozen and PowerStatus.__dataclass_params__.frozen


@pytest.mark.parametrize("block", [None, {}, {"keep_awake_on_battery": None, "battery_floor_pct": None}])
def test_an_absent_block_or_key_takes_the_defaults_silently(block):
    assert policy_from(block) == (DEFAULT_POLICY, [])


@pytest.mark.parametrize("block", ["x", [1], 3, True])
def test_a_block_that_is_not_a_mapping_is_named(block):
    assert policy_from(block) == (DEFAULT_POLICY, ["power"])


def test_good_values_are_used_and_other_keys_ignored():
    assert policy_from({"keep_awake_on_battery": True, "battery_floor_pct": 20, "other": 1}) == (
        PowerPolicy(True, 20), [])
    assert policy_from({"battery_floor_pct": 5}) == (PowerPolicy(False, 5), [])
    assert policy_from({"battery_floor_pct": 50}) == (PowerPolicy(False, 50), [])


@pytest.mark.parametrize("bad", ["yes", 1])
def test_a_bad_switch_takes_the_default_and_keeps_the_floor(bad):
    assert policy_from({"keep_awake_on_battery": bad, "battery_floor_pct": 20}) == (
        PowerPolicy(False, 20), ["power.keep_awake_on_battery"])


@pytest.mark.parametrize("bad", [4, 0, 51, True, "10", 10.5])
def test_a_bad_floor_takes_the_default_and_keeps_the_switch(bad):
    assert policy_from({"keep_awake_on_battery": True, "battery_floor_pct": bad}) == (
        PowerPolicy(True, 10), ["power.battery_floor_pct"])


def test_both_bad_names_both_keys_in_order():
    assert policy_from({"keep_awake_on_battery": "no", "battery_floor_pct": 99}) == (
        DEFAULT_POLICY, ["power.keep_awake_on_battery", "power.battery_floor_pct"])


def test_key_rules_wording():
    assert KEY_RULES == {"power.keep_awake_on_battery": "must be true or false",
                         "power.battery_floor_pct": "must be a whole number from 5 to 50"}
