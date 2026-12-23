"""What `validate` says about `token: keychain` on each platform, for the three hosts that can use one.

The runtime (`ado_auth`, `ghe_auth`, `github_auth`) has a keychain on macOS (`security`) and Linux (`secret-tool`) only.
`validate` must agree with it: on native Windows it never names a Linux tool, and never accepts the source."""
from __future__ import annotations

import shutil

import pytest
import yaml
from conftest import user_config_file

from agentflow import ado_auth, config_validate_rules, ghe_auth, github_auth, integrations
from agentflow.config_validate import validate

USER = {
    "github": {"enabled": True, "token": "keychain"},
    "azure_devops": {"enabled": True, "connections": [{"url": "https://dev.azure.com/contoso", "token": "keychain"}]},
    "github_enterprise": {"enabled": True, "connections": [
        {"hostname": "github.contoso.com", "organization": "fabrikam", "token": "keychain"}]},
}
PATHS = {
    "github.token": "github.token: keychain",
    "azure_devops.connections[0].token": "token: keychain",
    "github_enterprise.connections[0].token": "token: keychain",
}


def keychain_errors(flow_repo, monkeypatch, platform: str, installed: tuple[str, ...]) -> dict[str, str]:
    """`{path: message}` of the errors at the three token keys, on `platform` with only `installed` keychain tools."""
    real = shutil.which
    monkeypatch.setattr(config_validate_rules, "_platform", lambda: platform)
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: (
        f"/bin/{name}" if name in installed else None) if name in ("security", "secret-tool") else real(name, *a, **k))
    user_config_file().write_text(yaml.safe_dump(USER), encoding="utf-8")
    found = validate(flow_repo.configure(None), flow_repo.root)
    return {i.path: i.message for i in found if i.level == "error" and i.path in PATHS}


@pytest.mark.parametrize("installed", [(), ("secret-tool", "security")])
def test_windows_has_no_keychain_whatever_is_on_path(flow_repo, monkeypatch, installed):
    found = keychain_errors(flow_repo, monkeypatch, "win32", installed)
    assert set(found) == set(PATHS)
    for path, message in found.items():
        assert message.startswith(f"{PATHS[path]} is not supported on native Windows; use env:NAME")
        assert "file" in message and "secret-tool" not in message and "security" not in message
    assert "gh" in found["github.token"]


@pytest.mark.parametrize(("platform", "tool"), [("darwin", "security"), ("linux", "secret-tool")])
def test_macos_and_linux_name_their_own_tool(flow_repo, monkeypatch, platform, tool):
    found = keychain_errors(flow_repo, monkeypatch, platform, ())
    assert set(found) == set(PATHS)
    for path, message in found.items():
        assert message.startswith(f"{PATHS[path]} needs `{tool}` on PATH, and it is missing; use env:NAME")
    assert keychain_errors(flow_repo, monkeypatch, platform, (tool,)) == {}


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32", "freebsd14"])
def test_validate_and_the_runtime_agree_on_the_tool(monkeypatch, platform):
    for module in (ado_auth, ghe_auth, github_auth):
        monkeypatch.setattr(module, "_platform", lambda: platform)
        assert module._tool_name() == integrations.keychain_tool(platform)
