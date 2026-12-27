"""The status of the GitLab connections and the rule for turning a GitLab switch on (issue-284, P3)."""

from __future__ import annotations

import pytest

from agentflow import forge, gitlab_status, host_setup

CONN = {"path": "Fabrikam/Team", "token": "keychain"}
AT = "2026-12-27T10:00:00Z"
LATER = "2026-12-27T11:00:00Z"
KEYS = {"kind", "index", "hostname", "path", "token", "git_auth", "stored", "checked_at", "scopes", "repos"}


def line(event: str, at: str = AT, **over: object) -> dict:
    return {"event": event, "at": at, "host": "gitlab.com", "org": "fabrikam/team", **over}


def one(lines: list) -> dict:
    (found,) = gitlab_status.status("gitlab", True, [CONN], lines, [])["connections"]
    return found


@pytest.mark.parametrize("lines, expected", [
    ([], False),
    ([line("gitlab_connection_tested", ok=True)], True),
    ([line("gitlab_connection_tested", ok=False)], False),
    ([line("gitlab_connection_tested", ok="true")], False),  # exactly true
    ([line("gitlab_token_replaced")], True),
    ([line("gitlab_token_replaced"), line("gitlab_connection_tested", at=LATER, ok=False)], False),
    ([line("gitlab_token_replaced"), line("gitlab_token_removed", at=LATER)], False),
    ([line("ghe_connection_tested", ok=True)], False),  # another host's event
    ([line("gitlab_connection_tested", ok=True, host="gitlab.contoso.com")], False),
    ([line("gitlab_connection_tested", ok=True, org="fabrikam")], False),  # the parent group is another connection
])
def test_turn_on_allowed_table(lines, expected):
    assert gitlab_status.turn_on_allowed("gitlab", [CONN], lines) is expected


def test_a_set_variable_does_not_turn_it_on(monkeypatch):
    monkeypatch.setenv("MY_GL", "glpat-fabrikam-test-value")
    assert gitlab_status.turn_on_allowed("gitlab", [{**CONN, "token": "env:MY_GL"}], []) is False


def test_one_passing_connection_is_enough():
    listed = [CONN, {"path": "contoso", "token": "file"}]
    assert gitlab_status.turn_on_allowed("gitlab", listed,
                                         [line("gitlab_connection_tested", ok=True, org="contoso")]) is True


@pytest.mark.parametrize("raw", [None, "x", {}, [1], [{"path": "../x"}]])
def test_a_connections_value_that_is_no_list_allows_nothing(raw):
    lines = [line("gitlab_connection_tested", ok=True, org="../x")]
    assert gitlab_status.turn_on_allowed("gitlab", raw, lines) is False
    assert gitlab_status.status("gitlab", True, raw, lines, []) == {"enabled": True, "connections": []}


@pytest.mark.parametrize("hostile", ["x", {"event": 7},
                                     {**line("gitlab_connection_tested", ok=True), "org": ["fabrikam/team"]}])
def test_a_hostile_log_line_is_ignored(hostile):
    assert gitlab_status.turn_on_allowed("gitlab", [CONN], [hostile]) is False
    shown = one([hostile])
    assert (shown["stored"], shown["checked_at"], shown["scopes"]) == (False, None, None)


def test_status_lists_the_valid_entries():
    listed = [CONN, {"path": "../bad", "token": "file"}, {"path": "contoso", "token": "file"}]
    got = gitlab_status.status("gitlab", False, listed, [], [])
    assert [c["index"] for c in got["connections"]] == [0, 2] and got["enabled"] is False
    assert all(set(c) == KEYS for c in got["connections"])
    assert got["connections"][0] == {
        "kind": "gitlab", "index": 0, "hostname": "gitlab.com", "path": "fabrikam/team", "token": "keychain",
        "git_auth": "token", "stored": False, "checked_at": None, "scopes": None, "repos": []}


def test_the_newest_lines_say_what_is_stored_and_when_it_was_checked():
    replaced = line("gitlab_token_replaced", scopes=["api"])
    shown = one([replaced, line("gitlab_connection_tested", at=LATER, ok=False, scopes=[])])
    assert (shown["stored"], shown["checked_at"], shown["scopes"]) == (True, LATER, [])
    shown = one([replaced, line("gitlab_token_removed", at=LATER)])
    assert (shown["stored"], shown["checked_at"], shown["scopes"]) == (False, None, None)
    assert one([line("gitlab_connection_tested", at="yesterday", ok=True)])["checked_at"] is None


@pytest.mark.parametrize("scopes, shown", [(["api"], ["api"]), ([], []), (None, None), (["api", 3], None),
                                           ("api", None)])
def test_scopes_are_shown_only_in_the_known_shapes(scopes, shown):
    assert one([line("gitlab_connection_tested", ok=True, scopes=scopes)])["scopes"] == shown


def test_status_names_the_repositories_of_the_longest_path():
    def repo(name: str, path: str) -> host_setup.SetupRepo:
        return host_setup.SetupRepo(name, forge.Remote.parse(f"https://gitlab.com/{path}.git"), None, False, None)

    listed = [{"path": "fabrikam", "token": "file"}, CONN]
    got = gitlab_status.status("gitlab", True, listed, [], [repo("web", "fabrikam/web"),
                                                           repo("api", "fabrikam/team/api")])
    assert [c["repos"] for c in got["connections"]] == [["web"], ["api"]]
