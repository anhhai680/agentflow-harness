"""The GitHub Enterprise status object and the turn-on rule (E4, C7/C11): pure functions of the user file's connections
and the `integrations.log` lines."""

from __future__ import annotations

import pytest

from agentflow import ghe_status

HOST, ORG = "ghe.example.com", "acme"
CONN = {"hostname": "Ghe.Example.com", "organization": "Acme", "token": "keychain"}


def line(event: str, host: object = HOST, org: object = ORG, **fields: object) -> dict:
    return {"event": event, "host": host, "org": org, **fields}


def test_status_off_lists_nothing():
    lines = [line("ghe_token_replaced", at="2026-12-13T10:00:00Z")]
    assert ghe_status.status(False, [CONN], lines) == {"enabled": False, "connections": []}


def test_status_lists_valid_connections_only():
    bad = {"hostname": "github.com", "organization": "acme", "token": "keychain"}
    answer = ghe_status.status(True, [bad, CONN], [])
    assert answer["enabled"] is True
    assert answer["connections"] == [{"index": 1, "hostname": HOST, "organization": ORG, "token": "keychain",
                                      "git_auth": "token", "stored": False, "checked_at": None, "scopes": None,
                                      "repos": []}]


def test_status_from_the_log():
    lines = [line("ghe_token_replaced", at="2026-12-13T09:00:00Z", scopes=["repo"]),
             line("ghe_connection_tested", ok=False, scopes=["repo", "x"], at="2026-12-13T10:00:00Z")]
    (shown,) = ghe_status.status(True, [CONN], lines)["connections"]
    assert shown["stored"] is True
    assert shown["checked_at"] == "2026-12-13T10:00:00Z"
    assert shown["scopes"] == ["repo"]
    (gone,) = ghe_status.status(True, [CONN], [*lines, line("ghe_token_removed", at="2026-12-13T11:00:00Z")])["connections"]
    assert gone["stored"] is False and gone["checked_at"] is None and gone["scopes"] is None


def test_status_keeps_scopes_in_their_order_and_drops_a_bad_time():
    lines = [line("ghe_connection_tested", ok=True, scopes=["workflow", "repo", "admin:org"], at="yesterday")]
    (shown,) = ghe_status.status(True, [CONN], lines)["connections"]
    assert shown["scopes"] == ["repo", "workflow"]
    assert shown["checked_at"] is None
    (none,) = ghe_status.status(True, [CONN], [line("ghe_connection_tested", ok=True, scopes="repo")])["connections"]
    assert none["scopes"] is None


def test_status_ignores_the_lines_of_another_host_or_event():
    lines = [line("ghe_token_replaced", host="other.example.com"), line("ado_token_replaced", host=None),
             line("ghe_token_replaced", host=5)]
    (shown,) = ghe_status.status(True, [CONN], lines)["connections"]
    assert shown["stored"] is False and shown["checked_at"] is None


@pytest.mark.parametrize(("lines", "expected"), [
    ([], False),
    ([line("ghe_token_replaced")], True),
    ([line("ghe_connection_tested", ok=True)], True),
    ([line("ghe_connection_tested", ok="true")], False),
    ([line("ghe_connection_tested", ok=False)], False),
    ([line("ghe_token_replaced"), line("ghe_token_removed")], False),
    ([line("ghe_token_removed"), line("ghe_token_replaced")], True),
    ([line("ghe_token_replaced"), line("ghe_connection_tested", ok=True), line("ghe_token_removed")], False),
    ([line("ghe_token_replaced"), line("ghe_connection_tested", ok=False)], False),
    ([line("ghe_token_replaced", host="other.example.com")], False),
    ([{"event": "ado_token_replaced", "org": "fabrikam"}], False),
    ([line("ghe_token_replaced", host=5)], False),
    ([line("ghe_token_replaced", org=None)], False),
    ([line("ghe_token_replaced", org="elsewhere")], False),
    ([line("ghe_token_replaced", host="GHE.Example.COM", org="ACME")], True),
])
def test_turn_on_allowed_table(lines, expected):
    assert ghe_status.turn_on_allowed([CONN], lines) is expected


def test_turn_on_allowed_needs_a_list_of_connections():
    lines = [line("ghe_token_replaced")]
    for raw in (None, "ghe.example.com", {"hostname": HOST}, []):
        assert ghe_status.turn_on_allowed(raw, lines) is False


def test_turn_on_allowed_looks_at_each_valid_connection():
    other = {"hostname": "ghe2.example.com", "organization": "beta", "token": "file"}
    lines = [line("ghe_token_replaced", host="ghe2.example.com", org="beta")]
    assert ghe_status.turn_on_allowed([CONN, other], lines) is True
    assert ghe_status.turn_on_allowed([CONN], lines) is False


def test_save_turns_on_for_an_env_connection_whose_variable_holds_a_token(monkeypatch):
    """Issue #263: an `env:NAME` connection can log neither a stored token nor a passing test while the switch is off,
    so the save that turns it on must accept it when NAME is set to a token-shaped value, and refuse it when unset."""
    import yaml

    from agentflow import config_edit, layers
    from agentflow.config_edit import Refused

    entry = {"hostname": HOST, "organization": ORG, "token": "env:ACME_GHE_TOKEN"}
    path = layers.user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"github": {"enabled": True}, "github_enterprise": {"connections": [entry]}}),
                    encoding="utf-8")
    _, sha, _ = config_edit.read_user(path)
    turn_on = [{"key": ["github_enterprise", "enabled"], "value": True}]

    monkeypatch.delenv("ACME_GHE_TOKEN", raising=False)
    with pytest.raises(Refused):
        config_edit.propose_user(sha, turn_on, (), path)  # variable unset: still refused

    monkeypatch.setenv("ACME_GHE_TOKEN", "ghp_" + "a1B2" * 5)
    proposal = config_edit.propose_user(sha, turn_on, (), path)
    assert yaml.safe_load(proposal.text)["github_enterprise"]["enabled"] is True
