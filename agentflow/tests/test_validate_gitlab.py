"""GitLab L1, Design §5 rows 1-5 and 8: what `validate` says about the two GitLab blocks and the all-off rule."""
from __future__ import annotations

import pytest
import yaml
from conftest import user_config_file

from agentflow import integrations, token_store
from agentflow.config_validate import validate

NEEDS_ONE = {
    "gitlab": "GitLab is on, so it needs at least one connection (path, token).",
    "gitlab_enterprise": "GitLab Enterprise is on, so it needs at least one connection (hostname, path, token).",
}
IN_PACK = "is a personal setting a pack may never hold; put it in your user config"
GOOD = {
    "gitlab": {"path": "fabrikam", "token": "env:GL_PAT"},
    "gitlab_enterprise": {"hostname": "gitlab.contoso.com", "path": "fabrikam", "token": "env:GL_PAT"},
}
KINDS = ["gitlab", "gitlab_enterprise"]


def user(github: bool = True, **blocks: dict) -> None:
    """The user file: GitHub's switch and the host blocks given by name."""
    data = {"github": {"enabled": github}, **blocks}
    user_config_file().write_text(yaml.safe_dump(data), encoding="utf-8")


def issues(flow_repo, patch: dict | None = None) -> list[tuple[str, str, str]]:
    """`(level, path, message)` of every issue of the fixture pack."""
    return [(i.level, i.path, i.message) for i in validate(flow_repo.configure(patch), flow_repo.root)]


def at(found: list[tuple[str, str, str]], path: str) -> list[tuple[str, str, str]]:
    return [issue for issue in found if issue[1] == path]


@pytest.mark.parametrize("key", ["enabled", "connections"])
@pytest.mark.parametrize("kind", KINDS)
def test_a_pack_may_not_hold_a_personal_key(flow_repo, kind, key):
    user()  # the user file sets neither key
    value = True if key == "enabled" else [GOOD[kind]]
    found = issues(flow_repo, {kind: {key: value}})
    assert at(found, f"{kind}.{key}") == [("error", f"{kind}.{key}", IN_PACK)]


@pytest.mark.parametrize("kind", KINDS)
def test_shapes_are_checked_with_the_switch_off(flow_repo, kind):
    user(**{kind: {"enabled": False, "connections": [dict(GOOD[kind], path="a//b")]}})
    found = issues(flow_repo)
    assert [(level, path) for level, path, _ in found if path.startswith(kind)] == [
        ("error", f"{kind}.connections[0].path")]


def test_a_number_as_a_path_is_an_error(flow_repo):
    user_config_file().write_text("gitlab:\n  connections:\n    - path: 2024\n      token: file\n", encoding="utf-8")
    assert at(issues(flow_repo), "gitlab.connections[0].path") == [
        ("error", "gitlab.connections[0].path", "is required and must be a string")]


@pytest.mark.parametrize("kind", KINDS)
def test_on_with_no_connection(flow_repo, kind):
    wanted = [("error", f"{kind}.connections", NEEDS_ONE[kind])]
    user(**{kind: {"enabled": True, "connections": []}})
    assert at(issues(flow_repo), f"{kind}.connections") == wanted
    user(**{kind: {"enabled": True}})  # the list is absent
    assert at(issues(flow_repo), f"{kind}.connections") == wanted
    user(**{kind: {"enabled": False, "connections": []}})
    assert at(issues(flow_repo), f"{kind}.connections") == []


def test_a_hostname_github_enterprise_also_has(flow_repo):
    ghe = {"hostname": "gitlab.contoso.com", "organization": "fabrikam", "token": "env:GHE_PAT"}
    other = dict(GOOD["gitlab_enterprise"], hostname="gitlab.fabrikam.com")
    user(github_enterprise={"enabled": False, "connections": [ghe]},
         gitlab_enterprise={"enabled": False, "connections": [other, GOOD["gitlab_enterprise"]]})
    found = [(level, path) for level, path, _ in issues(flow_repo) if path.startswith("gitlab_enterprise")]
    assert found == [("error", "gitlab_enterprise.connections[1].hostname")]


@pytest.mark.parametrize("kind", KINDS)
def test_keychain_without_a_tool(flow_repo, monkeypatch, kind):
    path = f"{kind}.connections[0].token"
    monkeypatch.setattr(token_store, "platform_name", lambda: "win32")
    user(**{kind: {"enabled": True, "connections": [dict(GOOD[kind], token="keychain")]}})
    assert at(issues(flow_repo), path) == [
        ("error", path, "token: keychain is not supported on native Windows; use env:NAME or file")]
    user(**{kind: {"enabled": False, "connections": [dict(GOOD[kind], token="keychain")]}})
    assert at(issues(flow_repo), path) == []
    user(**{kind: {"enabled": True, "connections": [dict(GOOD[kind], token="file")]}})
    assert at(issues(flow_repo), path) == []


def test_all_five_off(flow_repo):
    user(github=False, **{name: {"enabled": False} for name in integrations.HOSTS if name != "github"})
    # the path also carries the parked line and the "GitHub is off" note, so count this one error
    assert issues(flow_repo).count(("error", "github.enabled", integrations.BOTH_OFF)) == 1


@pytest.mark.parametrize("kind", KINDS)
def test_only_a_gitlab_switch_on_is_not_all_off(flow_repo, kind):
    user(github=False, **{kind: {"enabled": True, "connections": [GOOD[kind]]}})
    assert ("error", "github.enabled", integrations.BOTH_OFF) not in issues(flow_repo)
