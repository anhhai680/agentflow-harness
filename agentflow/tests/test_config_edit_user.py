import pytest
import yaml

from agentflow import config_edit, config_edit_user, layers


def test_the_user_sections_live_in_config_edit_user():
    assert config_edit._USER_SECTIONS is config_edit_user._USER_SECTIONS
    assert config_edit.USER_FIELD_KEYS == config_edit_user.USER_FIELD_KEYS
    assert [title for title, _, _ in config_edit_user._USER_SECTIONS] == [
        "Workspace", "Across repositories", "Power", "Dashboard", "Budgets", "Usage window", "Reminders", "Models",
        "Integrations"]


def _user_fields() -> dict:
    return {tuple(f["key"]): f for s in config_edit.user_form_fields()["sections"] for f in s["fields"]}


def _user_propose(*changes) -> config_edit.Proposal:
    _, sha, _ = config_edit.read_user(layers.user_config_path())
    return config_edit.propose_user(sha, [{"key": k, "value": v} for k, v in changes], (), None)


def test_the_power_keys_save_to_the_user_file():
    fields = _user_fields()
    assert fields[("power", "keep_awake_on_battery")]["kind"] == "bool"
    floor = fields[("power", "battery_floor_pct")]
    assert (floor["kind"], floor["min"], floor["max"]) == ("int", 5, 50)
    proposal = _user_propose((["power", "keep_awake_on_battery"], True), (["power", "battery_floor_pct"], 20))
    assert not proposal.errors, proposal.errors
    config_edit.save_user(proposal, None)
    assert yaml.safe_load(layers.user_config_path().read_text(encoding="utf-8")) == {
        "power": {"keep_awake_on_battery": True, "battery_floor_pct": 20}}
    for bad in (4, 0, 51):
        with pytest.raises(config_edit.EditError):
            _user_propose((["power", "battery_floor_pct"], bad))
    with pytest.raises(config_edit.EditError):
        _user_propose((["power", "keep_awake_on_battery"], "yes"))
