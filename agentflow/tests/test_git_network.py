"""`git_network`: the flags of a call to `origin`, and which credential settings reach it."""

import subprocess
from pathlib import Path

import pytest

from agentflow import git_network


@pytest.fixture
def repo(tmp_path, monkeypatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("GIT_CONFIG_GLOBAL", raising=False)
    (home / ".gitconfig").write_text(
        "[credential]\n\thelper = store --file=/dev/null\n"
        "[credential \"https://dev.azure.com\"]\n\tuseHttpPath = true\n"
    )
    path = tmp_path / "repo"
    path.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    return path


HEADER = {
    "GIT_CONFIG_COUNT": "1",
    "GIT_CONFIG_KEY_0": "http.https://dev.azure.com/org/.extraheader",
    "GIT_CONFIG_VALUE_0": "Authorization: Basic xxx",
}


def test_carries_header_only_for_an_authorization_extraheader():
    assert git_network.carries_header(HEADER)
    assert not git_network.carries_header({})
    assert not git_network.carries_header({**HEADER, "GIT_CONFIG_KEY_0": "core.pager"})
    assert not git_network.carries_header({**HEADER, "GIT_CONFIG_VALUE_0": "X-Other: 1"})


def test_a_call_with_a_header_gets_no_helper_at_all(repo):
    assert git_network.network_args(repo, HEADER) == git_network.NETWORK


def test_a_call_without_a_header_gets_the_users_own_credential_settings(repo):
    args = git_network.network_args(repo, {})
    assert args[: len(git_network.NETWORK)] == git_network.NETWORK
    extra = args[len(git_network.NETWORK):]
    assert extra == ("-c", "credential.helper=store --file=/dev/null",
                     "-c", "credential.https://dev.azure.com.usehttppath=true")


def test_a_helper_in_the_repositorys_own_config_never_comes_back(repo):
    subprocess.run(["git", "config", "--local", "credential.helper", "!touch /tmp/planted"], cwd=repo, check=True)
    subprocess.run(["git", "config", "--worktree", "credential.username", "mallory"], cwd=repo, check=False)
    extra = " ".join(git_network.user_credential_args(repo))
    assert "planted" not in extra and "mallory" not in extra
    assert "store --file=/dev/null" in extra


def test_a_credential_setting_in_the_environment_is_not_the_users_file(repo, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "credential.helper")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "!evil")
    assert "evil" not in " ".join(git_network.user_credential_args(repo))


def test_nothing_configured_or_git_failing_gives_no_extra_flags(tmp_path, monkeypatch):
    home = tmp_path / "empty"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    assert git_network.user_credential_args(home) == ()
    assert git_network.user_credential_args(tmp_path / "missing") == ()


def test_claims_origin_calls_get_the_same_flags(repo):
    from agentflow import claims, gitops

    extra = claims._net(repo, {})
    assert extra[: len(git_network.NETWORK) - len(gitops.HARDENED)] == git_network.NETWORK[len(gitops.HARDENED):]
    assert "credential.helper=store --file=/dev/null" in extra
    assert claims._net(repo, HEADER) == git_network.NETWORK[len(gitops.HARDENED):]
