import pytest
import yaml

from agentflow import config_edit, config_edit_user, config_keys, integrations, integrations_view, layers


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
def test_a_gitlab_key_is_on_the_page_and_not_protected(key):
    assert key not in config_edit._PROTECTED_KEYS
    assert tuple(key.split(".")) in config_edit.USER_FIELD_KEYS
    assert config_keys.decision(tuple(key.split("."))) is None


def test_turn_on_problem_looks_only_at_a_switch_going_on():
    off = [{"key": ["gitlab", "enabled"], "value": False}]
    assert config_edit_user.turn_on_problem({"gitlab": {"connections": []}}, off) is None
    assert config_edit_user.turn_on_problem({}, [{"key": ["github", "enabled"], "value": True}]) is None
    assert config_edit_user.turn_on_problem({}, [{"key": ["azure_devops", "enabled"], "value": True}]) is None


@pytest.mark.parametrize("host", ["github_enterprise", "gitlab", "gitlab_enterprise"])
def test_turn_on_problem_refuses_a_host_with_no_ready_connection(host):
    changes = [{"key": [host, "enabled"], "value": True}]
    for candidate in ({}, {host: None}, {host: {"connections": []}}):
        assert config_edit_user.turn_on_problem(candidate, changes) == (
            "Connect a host first: press Connect in Your settings → Integrations")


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


def test_the_gitlab_fields_are_drawn_after_github_enterprise():
    section = next(s for s in config_edit.user_form_fields()["sections"] if s["title"] == "Integrations")
    keys = [tuple(f["key"]) for f in section["fields"]]
    start = keys.index(("github_enterprise", "connections")) + 1
    assert keys[start:] == [tuple(key.split(".")) for key in GITLAB_KEYS]
    drawn = [(f["label"], f["kind"], f.get("fields"), f.get("max")) for f in section["fields"][start:]]
    assert drawn == [
        ("GitLab", "bool", None, None),
        ("GitLab connections", "records", ["path", "token", "git_auth"], 32),
        ("GitLab Enterprise", "bool", None, None),
        ("GitLab Enterprise connections", "records", ["hostname", "path", "token", "git_auth"], 32)]
    assert not any("hidden" in f for f in section["fields"][start:])


_REFUSAL = "Connect a host first: press Connect in Your settings → Integrations"
_HOSTS = {"gitlab": "gitlab.com", "gitlab_enterprise": "gitlab.acme.example"}
_ENTRIES = {"gitlab": {"path": "acme", "token": "keychain"},
            "gitlab_enterprise": {"hostname": "gitlab.acme.example", "path": "acme", "token": "keychain"}}


def _log(kind: str, event: str, **fields) -> None:
    integrations_view.append_log(event, "acme", host=_HOSTS[kind], **fields)


def _saved() -> dict:
    return yaml.safe_load(layers.user_config_path().read_text(encoding="utf-8"))


def _save(*changes) -> None:
    proposal = _user_propose(*changes)
    assert not proposal.errors, proposal.errors
    config_edit.save_user(proposal, None)


@pytest.mark.parametrize("kind", ["gitlab", "gitlab_enterprise"])
class TestGitlabFields:
    @staticmethod
    def _listed(kind: str, **block) -> None:
        _write_user({"github": {"enabled": True}, kind: {"connections": [_ENTRIES[kind]], **block}})

    def _refused(self, kind: str, *changes) -> None:
        with pytest.raises(config_edit.Refused) as caught:
            _user_propose(([kind, "enabled"], True), *changes)
        assert str(caught.value) == _REFUSAL

    def test_enabled_needs_a_passing_check(self, kind):
        self._listed(kind)
        before = _saved()
        self._refused(kind)
        assert _saved() == before
        _log(kind, "gitlab_connection_tested", ok=True)
        _save(([kind, "enabled"], True))
        assert _saved()[kind]["enabled"] is True

    def test_enabled_after_a_stored_token(self, kind):
        self._listed(kind)
        _log(kind, "gitlab_token_replaced")
        _save(([kind, "enabled"], True))
        assert _saved()[kind]["enabled"] is True

    def test_a_set_variable_is_not_enough(self, kind, monkeypatch):
        monkeypatch.setenv("MY_GL", "glpat-" + "a" * 20)
        _write_user({"github": {"enabled": True}, kind: {"connections": [{**_ENTRIES[kind], "token": "env:MY_GL"}]}})
        self._refused(kind)

    @pytest.mark.parametrize("event,fields", [("gitlab_connection_tested", {"ok": False}), ("gitlab_token_removed", {})])
    def test_a_later_failed_check_refuses(self, kind, event, fields):
        self._listed(kind)
        _log(kind, "gitlab_connection_tested", ok=True)
        _log(kind, event, **fields)
        self._refused(kind)

    def test_the_passed_connection_must_stay_listed(self, kind):
        self._listed(kind)
        _log(kind, "gitlab_token_replaced")
        self._refused(kind, ([kind, "connections"], [{**_ENTRIES[kind], "path": "other"}]))

    def test_enabled_can_go_off(self, kind):
        self._listed(kind, enabled=True)
        _save(([kind, "enabled"], False))
        assert _saved()[kind]["enabled"] is False

    def test_connections_are_saved(self, kind):
        conns = [_ENTRIES[kind], {**_ENTRIES[kind], "path": "acme/Web", "token": "env:GL_WEB",
                                  "git_auth": "credential_manager"}]
        _save(([kind, "connections"], conns))
        assert _saved()[kind]["connections"] == conns
        assert _user_fields()[(kind, "connections")]["value"] == conns

    def test_a_bad_path_names_the_key_only(self, kind):
        with pytest.raises(config_edit.Refused) as caught:
            _user_propose(([kind, "connections"], [{**_ENTRIES[kind], "path": "secret-team/bad path"}]))
        assert f"{kind}.connections[0].path" in str(caught.value)
        assert "secret-team" not in str(caught.value)

    def test_a_token_shaped_value_is_refused(self, kind):
        token = "glpat-" + "a1B2" * 5
        with pytest.raises(config_edit.Refused) as caught:
            _user_propose(([kind, "connections"], [{**_ENTRIES[kind], "token": token}]))
        assert f"{kind}.connections" in str(caught.value)
        assert token not in str(caught.value)


def test_a_bad_value_in_the_user_file_is_shown_not_raised():
    path = layers.user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("a: !!bool x", encoding="utf-8")
    shown = config_edit.user_form_fields(path)
    assert shown["editable"] is False and str(path) in shown["error"]
    path.write_text("[" * 5000, encoding="utf-8")
    assert config_edit.user_form_fields(path)["error"].endswith("is nested too deeply to read; fix it by hand")


def test_the_last_of_five_switches_stays_on():
    off = {"enabled": False}
    _write_user({"github": off, "azure_devops": off, "github_enterprise": off, "gitlab": {"enabled": True},
                 "gitlab_enterprise": off})
    with pytest.raises(config_edit.Refused) as caught:
        _user_propose((["gitlab", "enabled"], False))
    assert str(caught.value) == integrations.BOTH_OFF
