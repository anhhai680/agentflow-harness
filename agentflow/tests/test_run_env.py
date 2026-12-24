"""`run_env`: the environment a run's agents and gates inherit, without the variables an IDE or shell leaked in."""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import pytest
from conftest import user_config_file

from agentflow import run_env
from agentflow.config import ConfigError, load_config


@pytest.fixture
def main(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True, capture_output=True)
    return tmp_path


@pytest.fixture
def make(main, tmp_cfg):
    def build(inherit: dict | None = None, env: dict | None = None):
        patch: dict = {"defaults": {}}
        if inherit is not None:
            patch["defaults"]["env_inherit"] = inherit
        if env is not None:
            patch["defaults"]["env"] = env
        return load_config(tmp_cfg(patch))

    return build


def names(rows) -> set[str]:
    return {name for name, _ in rows}


def test_the_default_drops_the_variables_that_repeat_the_dotenv_file(main, make):
    cfg = make()
    assert cfg.defaults.env_inherit.drop == [] and cfg.defaults.env_inherit.drop_dotenv == [".env"]
    (main / ".env").write_text("X_URL=a\nOTHER=1\n", encoding="utf-8")
    environ = {"X_URL": "a", "OTHER": "2", "PATH": "/bin"}
    assert run_env.base(cfg, environ) == {"OTHER": "2", "PATH": "/bin"}  # OTHER differs: the user set it on purpose
    assert run_env.dropped(cfg, environ) == [("X_URL", "same value as .env")]


def test_a_variable_with_another_value_than_the_dotenv_file_is_kept(main, make):
    cfg = make()
    (main / ".env").write_text("X_URL=a\n", encoding="utf-8")
    assert run_env.base(cfg, {"X_URL": "b"}) == {"X_URL": "b"}
    assert run_env.dropped(cfg, {"X_URL": "b"}) == []


def test_a_drop_glob_removes_the_matching_names(main, make):
    cfg = make({"drop": ["*_DATABASE_URL", "EXACT"], "drop_dotenv": []})
    environ = {"APP_DATABASE_URL": "u", "DATABASE_URL": "v", "EXACT": "1", "KEEP": "2"}
    assert run_env.base(cfg, environ) == {"DATABASE_URL": "v", "KEEP": "2"}  # `*_X` needs a prefix and an underscore
    assert names(run_env.dropped(cfg, environ)) == {"APP_DATABASE_URL", "EXACT"}


def test_the_names_a_run_needs_survive_both_kinds_of_drop(main, make):
    cfg = make({"drop": ["*"], "drop_dotenv": [".env"]})
    keep = {"PATH": "/bin", "HOME": "/h", "USER": "u", "LOGNAME": "u", "SHELL": "/bin/sh", "TMPDIR": "/t",
            "LANG": "C", "LC_ALL": "C", "LC_CTYPE": "C", "TERM": "xterm"}
    (main / ".env").write_text("".join(f"{k}={v}\n" for k, v in keep.items()), encoding="utf-8")
    assert run_env.base(cfg, {**keep, "OTHER": "x"}) == keep
    assert names(run_env.dropped(cfg, {**keep, "OTHER": "x"})) == {"OTHER"}


def test_defaults_env_still_sets_a_dropped_name_to_the_packs_value(main, make):
    cfg = make({"drop": ["X_URL"], "drop_dotenv": []}, env={"X_URL": "pack"})
    base = run_env.base(cfg, {"X_URL": "leaked"})
    assert {**base, **cfg.defaults.env}["X_URL"] == "pack"
    assert "leaked" not in base.values()


def test_a_symlinked_dotenv_file_is_ignored(main, make, tmp_path):
    cfg = make()
    elsewhere = tmp_path.parent / f"{tmp_path.name}-real-env"
    elsewhere.write_text("X_URL=a\n", encoding="utf-8")
    (main / ".env").symlink_to(elsewhere)
    assert run_env.base(cfg, {"X_URL": "a"}) == {"X_URL": "a"}


def test_a_dotenv_file_under_a_symlinked_folder_is_ignored(main, make, tmp_path):
    cfg = make({"drop": [], "drop_dotenv": ["conf/.env"]})
    real = tmp_path.parent / f"{tmp_path.name}-real-conf"
    real.mkdir()
    (real / ".env").write_text("X_URL=a\n", encoding="utf-8")
    (main / "conf").symlink_to(real, target_is_directory=True)
    assert run_env.base(cfg, {"X_URL": "a"}) == {"X_URL": "a"}


def test_an_oversized_dotenv_file_is_ignored(main, make):
    cfg = make()
    (main / ".env").write_text("X_URL=a\n" + "#" * run_env.MAX_DOTENV_BYTES, encoding="utf-8")
    assert run_env.base(cfg, {"X_URL": "a"}) == {"X_URL": "a"}


def test_a_dotenv_that_is_a_directory_or_missing_is_ignored(main, make):
    cfg = make()
    assert run_env.base(cfg, {"X_URL": "a"}) == {"X_URL": "a"}
    (main / ".env").mkdir()
    assert run_env.base(cfg, {"X_URL": "a"}) == {"X_URL": "a"}


@pytest.mark.parametrize("line, key, value", [
    ("K=v", "K", "v"),
    ("export K=v", "K", "v"),
    ("export   K = v w ", "K", "v w"),
    ('K="a b # c"', "K", "a b # c"),
    ("K='a b # c' # note", "K", "a b # c"),
    ("K=v # note", "K", "v"),
    ("K=v#notacomment", "K", "v#notacomment"),
    ('K="a\\"b"', "K", 'a"b'),
    ("K=", "K", ""),
    ("_k9=1", "_k9", "1"),
])
def test_dotenv_forms_parse(tmp_path, line, key, value):
    path = tmp_path / ".env"
    path.write_text(f"# comment\n\n{line}\n", encoding="utf-8")
    assert run_env._dotenv(path) == {key: value}


@pytest.mark.parametrize("line", ["1K=v", "K-X=v", "no equals", "=v", "K='unclosed", 'K="unclosed', "A B=c", "$(x)=1",
                                  "K" * 129 + "=v"])
def test_other_lines_are_ignored(tmp_path, line):
    path = tmp_path / ".env"
    path.write_text(line + "\nOK=1\n", encoding="utf-8")
    assert run_env._dotenv(path) == {"OK": "1"}


def test_a_ten_thousand_character_line_returns_quickly(tmp_path):
    path = tmp_path / ".env"
    for line in ("A=" + '"' * 10000, "A=" + " #" * 5000, "export " * 1500 + "A=1", "A" * 10000, "A=" + "\\" * 10000,
                 'A="' + "\\\"" * 5000):
        path.write_text(line + "\nB=2\n", encoding="utf-8")
        started = time.monotonic()
        parsed = run_env._dotenv(path)
        assert time.monotonic() - started < 0.5
        assert parsed.get("B") == "2"


def test_the_parse_is_cached_until_the_file_changes(main, make):
    cfg = make()
    (main / ".env").write_text("X_URL=a\n", encoding="utf-8")
    assert run_env.dropped(cfg, {"X_URL": "a"})
    (main / ".env").write_text("X_URL=bb\n", encoding="utf-8")  # another size: the cache key changes
    assert run_env.dropped(cfg, {"X_URL": "a"}) == []


def test_base_defaults_to_this_process_environment(main, make, monkeypatch):
    cfg = make({"drop": ["LEAKED_*"], "drop_dotenv": []})
    monkeypatch.setenv("LEAKED_ONE", "x")
    monkeypatch.setenv("KEPT_ONE", "y")
    base = run_env.base(cfg)
    assert "LEAKED_ONE" not in base and base["KEPT_ONE"] == "y" and base["PATH"] == os.environ["PATH"]


def test_a_malformed_env_inherit_is_a_config_error(tmp_cfg):
    with pytest.raises(ConfigError):
        load_config(tmp_cfg({"defaults": {"env_inherit": {"drop": "A"}}}))
    with pytest.raises(ConfigError):
        load_config(tmp_cfg({"defaults": {"env_inherit": ["A"]}}))


def write_user(text: str) -> Path:
    path = user_config_file()
    path.write_text(text, encoding="utf-8")
    return path


FLOOR_ENVIRON = {
    "AZURE_DEVOPS_EXT_PAT": "a", "SYSTEM_ACCESSTOKEN": "b", "AGENTFLOW_ADO_X": "c", "MY_PAT": "d", "KEEP": "1",
    "PATH": "/bin",
}


def test_floor_drops_token_variables(main, make):
    write_user("azure_devops:\n  enabled: false\n  connections:\n"
               "    - url: https://dev.azure.com/acme\n      token: env:MY_PAT\n")
    cfg = make()
    assert run_env.base(cfg, FLOOR_ENVIRON) == {"KEEP": "1", "PATH": "/bin"}
    rows = run_env.dropped(cfg, FLOOR_ENVIRON)
    assert names(rows) == {"AZURE_DEVOPS_EXT_PAT", "SYSTEM_ACCESSTOKEN", "AGENTFLOW_ADO_X", "MY_PAT"}
    assert {reason for _, reason in rows} == {"a host token (never inherited)"}
    assert run_env.floor_names(FLOOR_ENVIRON) == names(rows)


def test_floor_ignores_env_inherit(main, make):
    cfg = make({"drop": [], "drop_dotenv": []}, env={"SYSTEM_ACCESSTOKEN": "pack"})
    environ = {"AZURE_DEVOPS_EXT_PAT": "a", "SYSTEM_ACCESSTOKEN": "b", "AGENTFLOW_ADO_X": "c", "KEEP": "1"}
    assert run_env.base(cfg, environ) == {"KEEP": "1"}
    assert names(run_env.dropped(cfg, environ)) == {"AZURE_DEVOPS_EXT_PAT", "SYSTEM_ACCESSTOKEN", "AGENTFLOW_ADO_X"}


def test_never_dropped_is_disjoint_from_the_floor():
    assert run_env.NEVER_DROPPED.isdisjoint(run_env.TOKEN_FLOOR)
    assert not any(name.startswith(run_env.TOKEN_PREFIX) for name in run_env.NEVER_DROPPED)


def test_a_connection_token_named_like_a_protected_variable_keeps_it(main, make):
    write_user("azure_devops:\n  connections:\n    - url: https://dev.azure.com/acme\n      token: env:PATH\n")
    assert run_env.base(make(), {"PATH": "/bin", "KEEP": "1"}) == {"PATH": "/bin", "KEEP": "1"}


def test_floor_loads_the_user_settings_once_per_file_content(main, monkeypatch):
    # `run_env.base` runs on the agent stream's hot path (`governor.account_of`): an unchanged user file is not loaded
    # again, and a changed one is
    write_user("azure_devops:\n  connections:\n    - url: https://dev.azure.com/acme\n      token: env:MY_PAT\n")
    loads = []
    real = run_env.layers.load_user_settings
    monkeypatch.setattr(run_env.layers, "load_user_settings", lambda *a, **k: loads.append(1) or real(*a, **k))
    environ = {"MY_PAT": "d", "OTHER_PAT": "e", "KEEP": "1"}
    assert run_env.floor_names(environ) == {"MY_PAT"}
    assert run_env.floor_names(environ) == {"MY_PAT"}
    assert len(loads) == 1
    write_user("azure_devops:\n  connections:\n    - url: https://dev.azure.com/acme\n      token: env:OTHER_PAT\n")
    assert run_env.floor_names(environ) == {"OTHER_PAT"}
    assert len(loads) == 2


def test_floor_with_a_broken_user_file(main, make):
    cfg = make()  # loads while the file is still good; the file breaks before the run's environment is built
    write_user("azure_devops: [unclosed\n")
    environ = {"AZURE_DEVOPS_EXT_PAT": "a", "SYSTEM_ACCESSTOKEN": "b", "AGENTFLOW_ADO_X": "c", "MY_PAT": "d"}
    assert run_env.base(cfg, environ) == {"MY_PAT": "d"}


GITHUB_ENVIRON = {"MY_GH": "x", "GH_TOKEN": "y", "GITHUB_TOKEN": "z", "KEEP": "1", "PATH": "/bin"}


def test_github_env_token_is_dropped(main, make):
    write_user("github:\n  token: env:MY_GH\n")
    cfg = make()
    assert run_env.floor_names(GITHUB_ENVIRON) == {"MY_GH"}
    assert run_env.base(cfg, GITHUB_ENVIRON) == {"GH_TOKEN": "y", "GITHUB_TOKEN": "z", "KEEP": "1", "PATH": "/bin"}
    assert names(run_env.dropped(cfg, GITHUB_ENVIRON)) == {"MY_GH"}


def test_github_env_token_named_like_a_protected_variable_keeps_it(main, make):
    write_user("github:\n  token: env:PATH\n")
    assert run_env.base(make(), {"PATH": "/bin", "KEEP": "1"}) == {"PATH": "/bin", "KEEP": "1"}


def test_github_env_token_is_dropped_with_github_off(main, make):
    write_user("github:\n  enabled: false\n  token: env:MY_GH\nazure_devops:\n  enabled: true\n")
    assert run_env.floor_names(GITHUB_ENVIRON) == {"MY_GH"}


def test_a_malformed_azure_connections_list_does_not_stop_the_github_name(main, make):
    write_user("github:\n  token: env:MY_GH\nazure_devops:\n  connections: not-a-list\n")
    assert run_env.floor_names(GITHUB_ENVIRON) == {"MY_GH"}


@pytest.mark.parametrize("value", ["env:lower", "gh", "keychain", "[]"])
def test_a_github_token_that_names_no_variable_drops_nothing(main, make, value):
    write_user(f"github:\n  token: {value}\n")
    assert run_env.floor_names(GITHUB_ENVIRON) == set()


def test_base_never_carries_git_config(main, make, monkeypatch):
    """`git_auth.env_for` builds the header for one subprocess: it never lands in this process or a run's base env."""
    from agentflow import git_auth, integrations_run

    write_user("github:\n  token: env:MY_GH\n")
    monkeypatch.setenv("MY_GH", "ghp_SENTINELsentinel0123456789")
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: "https://github.com/acme/private.git")
    env = git_auth.env_for(main)
    assert "GIT_CONFIG_COUNT" in env
    assert not [name for name in os.environ if name.startswith("GIT_CONFIG_")]
    cfg = make()
    assert not [name for name in run_env.base(cfg, dict(os.environ)) if name.startswith("GIT_CONFIG_")]


def test_ghe_token_names_are_always_dropped(main, make, monkeypatch):
    # the entry is invalid (a bad hostname) and the GHE switch is off: its `env:NAME` is still dropped, and the
    # check never imports the connection parser's module
    import sys

    import agentflow

    # another test of this worker may have imported it: forget it, so only an import made here can bring it back
    monkeypatch.delitem(sys.modules, "agentflow.ghe_auth", raising=False)
    monkeypatch.delattr(agentflow, "ghe_auth", raising=False)
    write_user("github_enterprise:\n  enabled: false\n  connections:\n"
               "    - hostname: bad host\n      token: env:MY_GHE_PAT\n")
    environ = {"GH_ENTERPRISE_TOKEN": "x", "GITHUB_ENTERPRISE_TOKEN": "x", "MY_GHE_PAT": "x", "GH_TOKEN": "x"}
    assert run_env.floor_names(environ) == {"GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "MY_GHE_PAT"}
    assert "agentflow.ghe_auth" not in sys.modules


@pytest.mark.parametrize("connections", ["not-a-list", "[3, {token: 4}, {token: 'env:lower'}, {token: gh}]"])
def test_a_malformed_ghe_connections_list_drops_only_the_floor(main, make, connections):
    write_user(f"github_enterprise:\n  connections: {connections}\n")
    assert run_env.floor_names({"GH_ENTERPRISE_TOKEN": "x", "KEEP": "1"}) == {"GH_ENTERPRISE_TOKEN"}


GITLAB_NAMES = ["GITLAB_TOKEN", "GITLAB_ACCESS_TOKEN", "GITLAB_PRIVATE_TOKEN", "GL_TOKEN", "CI_JOB_TOKEN"]
GITLAB_HOSTS = ["gitlab", "gitlab_enterprise"]


@pytest.mark.parametrize("inherit", [None, {"drop": [], "drop_dotenv": []}, {"drop": GITLAB_NAMES, "drop_dotenv": []}])
def test_gitlab_token_names_are_always_dropped(main, make, inherit):
    cfg = make(inherit)  # default switches, no user file
    environ = {**dict.fromkeys(GITLAB_NAMES, "x"), "KEEP": "1"}
    assert run_env.floor_names(environ) == set(GITLAB_NAMES)
    assert run_env.base(cfg, environ) == {"KEEP": "1"}
    assert set(run_env.dropped(cfg, environ)) == {(name, "a host token (never inherited)") for name in GITLAB_NAMES}


def write_gitlab(host: str, connections: object) -> None:
    write_user(f"{host}:\n  enabled: false\n  connections: {json.dumps(connections)}\n")


@pytest.mark.parametrize("host", GITLAB_HOSTS)
def test_a_gitlab_connections_variable_is_dropped(main, host):
    # the switch is off and the entry is otherwise invalid: its `env:NAME` is still dropped
    write_gitlab(host, [{"token": "env:MY_GL_PAT", "path": "bad path"}])
    assert run_env.floor_names({"MY_GL_PAT": "x", "KEEP": "1"}) == {"MY_GL_PAT"}


@pytest.mark.parametrize("host", GITLAB_HOSTS)
@pytest.mark.parametrize("connections", ["x", [7], [{"token": 7}], [{"token": "env:lower"}], {"token": "env:A"}])
def test_a_malformed_gitlab_list_drops_only_the_floor(main, host, connections):
    write_gitlab(host, connections)
    environ = {"GITLAB_TOKEN": "x", "A": "x", "lower": "x", "KEEP": "1"}
    assert run_env.floor_names(environ) == {"GITLAB_TOKEN"}


@pytest.mark.parametrize("host", GITLAB_HOSTS)
def test_a_gitlab_token_named_path_keeps_path(main, host):
    write_gitlab(host, [{"token": "env:PATH"}])
    assert run_env.floor_names({"PATH": "x"}) == set()
