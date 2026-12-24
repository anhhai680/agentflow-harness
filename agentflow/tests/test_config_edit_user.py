import pytest
import yaml

from agentflow import config_edit, config_edit_user, integrations, layers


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


GITLAB_KEYS = ["gitlab.enabled", "gitlab.connections", "gitlab_enterprise.enabled", "gitlab_enterprise.connections"]


@pytest.mark.parametrize("key", GITLAB_KEYS)
def test_a_gitlab_key_is_protected_and_not_on_the_page(key):
    assert key in config_edit._PROTECTED_KEYS
    assert tuple(key.split(".")) not in config_edit.USER_FIELD_KEYS


def _write_user(data: dict) -> None:
    path = layers.user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


@pytest.mark.parametrize("host", ["gitlab", "gitlab_enterprise"])
def test_github_may_go_off_while_a_gitlab_switch_is_on(host):
    _write_user({"github": {"enabled": True}, host: {"enabled": True}})
    proposal = _user_propose((["github", "enabled"], False))
    assert not proposal.errors, proposal.errors
    assert yaml.safe_load(proposal.text)["github"] == {"enabled": False}


def test_the_last_switch_stays_on():
    off = {"enabled": False}
    _write_user({"github": {"enabled": True}, "azure_devops": off, "github_enterprise": off, "gitlab": off,
                 "gitlab_enterprise": off})
    with pytest.raises(config_edit.Refused) as caught:
        _user_propose((["github", "enabled"], False))
    assert str(caught.value) == integrations.BOTH_OFF


def test_connection_problem():
    bad = config_edit_user.connection_problem(("azure_devops", "connections"), "x")
    assert bad == "azure_devops.connections must be a list of connections"
    ghe = config_edit_user.connection_problem(("github_enterprise", "connections"), "x")
    assert ghe == "github_enterprise.connections must be a list of connections"
    assert config_edit_user.connection_problem(("github_enterprise", "connections"), []) is None
    assert config_edit_user.connection_problem(("workspace", "roots"), "x") is None
