"""GitHub Enterprise E1, C8: what `validate` says about the `github_enterprise` keys, the switch and the host pairs."""
from __future__ import annotations

import shutil
import sys

import pytest
import yaml
from conftest import add_vuln_lane, user_config_file

import agentflow
from agentflow import integrations
from agentflow.config_validate import validate

ON_NO_CONNECTION = "GitHub Enterprise is on, so it needs at least one connection (hostname, organization, token)."
GOOD = {"hostname": "github.contoso.com", "organization": "fabrikam", "token": "env:GHE_PAT"}
TOKEN_SHAPED = "ghp_" + "a" * 36


def user(enabled: bool = True, connections: list | None = None, github: bool = True, azure: bool = False) -> None:
    """The user file: the three switches and, when given, the GitHub Enterprise connections."""
    block: dict = {"enabled": enabled}
    if connections is not None:
        block["connections"] = connections
    data = {"github": {"enabled": github}, "azure_devops": {"enabled": azure}, "github_enterprise": block}
    user_config_file().write_text(yaml.safe_dump(data), encoding="utf-8")


def issues(flow_repo, patch: dict | None = None) -> list[tuple[str, str, str]]:
    """`(level, path, message)` of every issue of the fixture pack."""
    return [(i.level, i.path, i.message) for i in validate(flow_repo.configure(patch), flow_repo.root)]


def at(found: list[tuple[str, str, str]], path: str) -> list[tuple[str, str, str]]:
    return [issue for issue in found if issue[1] == path]


def test_on_with_no_connection(flow_repo):
    user(connections=[])
    assert at(issues(flow_repo), "github_enterprise.connections") == [("error", "github_enterprise.connections",
                                                                         ON_NO_CONNECTION)]
    user_config_file().unlink()
    user()  # the list is absent
    assert ("error", "github_enterprise.connections", ON_NO_CONNECTION) in issues(flow_repo)


def test_missing_keys_and_bad_values(flow_repo):
    user(connections=[
        {"organization": "fabrikam", "token": "keychain"},
        {"hostname": "github.contoso.com", "token": "keychain"},
        {"hostname": "github.contoso.com", "organization": "fabrikam"},
        {"hostname": "github.com", "organization": "fabrikam", "token": "keychain"},
        GOOD,
        dict(GOOD, hostname="GITHUB.contoso.com"),
    ])
    found = issues(flow_repo)
    base = "github_enterprise.connections"
    required = "is required and must be a string"
    assert ("error", f"{base}[0].hostname", required) in found
    assert ("error", f"{base}[1].organization", required) in found
    assert ("error", f"{base}[2].token", required) in found
    assert ("error", f"{base}[3].hostname", "names GitHub itself; use the GitHub integration") in found
    assert ("error", f"{base}[5]", "repeats the hostname and organization of an earlier connection") in found
    assert not at(found, base)  # one connection is valid: no "needs at least one"


def test_token_shaped_value_is_an_error_without_the_value(flow_repo):
    user(connections=[dict(GOOD, token=TOKEN_SHAPED)])
    found = issues(flow_repo)
    assert ("error", "github_enterprise.connections[0].token",
            "looks like a token; store it in the keychain, a file or a variable") in found
    assert not [issue for issue in found if TOKEN_SHAPED in issue[2] or TOKEN_SHAPED in issue[1]]


def test_a_complete_connection_is_clean(flow_repo):
    user(enabled=False)
    off = issues(flow_repo)
    user(connections=[GOOD])
    on = issues(flow_repo)
    assert [issue for issue in on if issue[1].startswith("github_enterprise")] == []
    assert len([i for i in on if i[0] == "warning"]) == len([i for i in off if i[0] == "warning"])


def test_off_checks_shape_only(flow_repo, monkeypatch):
    # another test of this worker may have imported `ghe_auth`: forget it, so only an import made here can bring it back
    monkeypatch.delitem(sys.modules, "agentflow.ghe_auth", raising=False)
    monkeypatch.delattr(agentflow, "ghe_auth", raising=False)
    user(enabled=False, connections=[{"organization": "fabrikam", "token": "keychain"}])
    assert ("error", "github_enterprise.connections[0].hostname", "is required and must be a string") in issues(flow_repo)
    user(enabled=False, connections=[])
    assert [i for i in issues(flow_repo) if i[1].startswith("github_enterprise")] == []
    assert "agentflow.ghe_auth" not in sys.modules


def test_keychain_needs_its_tool_while_on(flow_repo, monkeypatch):
    user(connections=[dict(GOOD, token="keychain")])
    monkeypatch.setattr(shutil, "which", lambda name: None)
    tool = "security" if sys.platform == "darwin" else "secret-tool"
    assert ("error", "github_enterprise.connections[0].token",
            f"token: keychain needs `{tool}` on PATH, and it is missing; use env:NAME or file") in issues(flow_repo)
    user(enabled=False, connections=[dict(GOOD, token="keychain")])
    assert at(issues(flow_repo), "github_enterprise.connections[0].token") == []


@pytest.mark.parametrize("key", ["enabled", "connections"])
def test_pack_may_not_hold_ghe_keys(flow_repo, key):
    user_config_file().write_text("github:\n  enabled: true\n", encoding="utf-8")  # the user file sets neither key
    value = True if key == "enabled" else [GOOD]
    found = issues(flow_repo, {"github_enterprise": {key: value}})
    assert ("error", f"github_enterprise.{key}", "is a personal setting a pack may never hold; put it in Your "
            "settings (your user config)") in found
    assert not [i for i in at(found, f"github_enterprise.{key}") if i[0] == "warning"]


def test_all_three_off(flow_repo):
    user(enabled=False, github=False, azure=False)
    assert ("error", "github.enabled", integrations.BOTH_OFF) in issues(flow_repo)
    user(enabled=True, connections=[GOOD], github=False, azure=False)
    assert ("error", "github.enabled", integrations.BOTH_OFF) not in issues(flow_repo)


def test_pairs(flow_repo):
    user(connections=[GOOD])
    found = issues(flow_repo, {"tracker": {"kind": "github_enterprise"}})
    assert ("error", "tracker.kind", integrations.PAIR_NEEDS_GHE_FORGE) in found
    found = issues(flow_repo, {"forge": {"host": "github_enterprise"}, "tracker": {"kind": "github"}})
    assert ("error", "tracker.kind", integrations.PAIR_GHE_FORGE_TRACKER) in found
    found = issues(flow_repo, {"forge": {"host": "github_enterprise"}, "tracker": {"kind": "azure_boards"}})
    assert not [i for i in found if i[2] in (integrations.PAIR_NEEDS_GHE_FORGE, integrations.PAIR_GHE_FORGE_TRACKER)]


@pytest.mark.parametrize("github", [True, False])
def test_vuln_on_a_ghe_forge(flow_repo, github):
    """The lane, its sync and its dependency review are accepted on GitHub Enterprise (issue #276), and `vuln.*` is
    checked with GitHub off too."""
    user(connections=[GOOD], github=github)

    def owned(data: dict) -> None:
        add_vuln_lane(data)
        data["forge"] = {"host": "github_enterprise"}
        data["vuln"] = {"probe": "ok", "sync": True, "dependency_review": True}

    found = validate(flow_repo.configure(edit=owned), flow_repo.root)
    assert [(i.path, i.message) for i in found if i.level == "error" and "vuln" in f"{i.path} {i.message}"] == []

    def unprobed(data: dict) -> None:
        owned(data)
        data["vuln"]["probe"] = ""

    found = validate(flow_repo.configure(edit=unprobed), flow_repo.root)
    assert [i.path for i in found if i.level == "error" and i.path == "vuln.sync"] == ["vuln.sync"]
