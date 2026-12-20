from __future__ import annotations

import pytest
import yaml

from agentflow import layers, power_rules
from agentflow.config import Issue, load_config
from agentflow.config_validate import validate


def issues_for(tmp_cfg, patch) -> list[Issue]:
    path = tmp_cfg(patch)
    return validate(load_config(path), path.parent.parent)


def test_default_policy_matches_the_engine_defaults():
    block = layers.parse_config(layers.ENGINE_DEFAULTS.read_text(encoding="utf-8"))["power"]
    assert power_rules.policy_from(block) == (power_rules.DEFAULT_POLICY, [])


@pytest.mark.parametrize("bad", ["yes", 1])
def test_validate_refuses_a_bad_switch(tmp_cfg, bad):
    found = issues_for(tmp_cfg, {"power": {"keep_awake_on_battery": bad}})
    assert [(i.level, i.path) for i in found if i.level == "error"] == [("error", "power.keep_awake_on_battery")]
    assert next(i for i in found if i.level == "error").message == "must be true or false"


@pytest.mark.parametrize("bad", [4, 0, 51, True, "10", 10.5])
def test_validate_refuses_a_bad_floor(tmp_cfg, bad):
    found = issues_for(tmp_cfg, {"power": {"battery_floor_pct": bad}})
    assert [(i.level, i.path) for i in found if i.level == "error"] == [("error", "power.battery_floor_pct")]
    assert next(i for i in found if i.level == "error").message == "must be a whole number from 5 to 50"


def test_validate_refuses_a_power_block_that_is_not_a_mapping(tmp_cfg):
    found = issues_for(tmp_cfg, {"power": "on"})
    assert [(i.level, i.path) for i in found if i.level == "error"] == [("error", "power")]
    assert next(i for i in found if i.level == "error").message == "must be a mapping"


@pytest.mark.parametrize("switch, floor", [(True, 5), (False, 50)])
def test_validate_accepts_good_values(tmp_cfg, switch, floor):
    found = issues_for(tmp_cfg, {"power": {"keep_awake_on_battery": switch, "battery_floor_pct": floor}})
    assert [i for i in found if i.level == "error" and i.path.startswith("power")] == []


@pytest.mark.parametrize("patch, key", [
    ({"battery_floor_pct": 20}, "power.battery_floor_pct"),
    ({"keep_awake_on_battery": True}, "power.keep_awake_on_battery"),
])
def test_a_pack_that_sets_a_power_key_is_warned(tmp_cfg, patch, key):
    found = issues_for(tmp_cfg, {"power": patch})
    warned = [i for i in found if i.level == "warning" and i.path.startswith("power")]
    assert [i.path for i in warned] == [key]
    assert "is a personal setting and is ignored in a pack" in warned[0].message


def test_the_user_file_may_hold_both_keys_and_no_others():
    target = layers.user_config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(yaml.safe_dump({"power": {"keep_awake_on_battery": True, "battery_floor_pct": 20}}),
                      encoding="utf-8")
    layers.load_user_settings()  # does not raise
    target.write_text(yaml.safe_dump({"power": {"other": 1}}), encoding="utf-8")
    with pytest.raises(layers.LayerError):
        layers.load_user_settings()
    assert [k for k in layers.USER_KEYS if k.startswith("power")] == [
        "power.keep_awake_on_battery", "power.battery_floor_pct"]
