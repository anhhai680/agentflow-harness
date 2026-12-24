"""The doctor's GitLab rows (issue-279, L1, C10) and the `integrations` row for a GitLab repository (D19)."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from conftest import ROOT, run_git, user_config_file

from agentflow import doctor_gitlab, gitlab_auth, integrations_run, platform_compat
from agentflow.config import Config, load_config
from agentflow.doctor import Check, run_checks
from agentflow.integrations import (
    GITLAB_NOT_AVAILABLE,
    NO_GITLAB_CONNECTION_LINE,
    PARKED_LINE,
    Switches,
)
from agentflow.integrations_gitlab import GitLabConnection

ENGINE_BIN = Path(__file__).resolve().parent / "bin"
SYSTEM_PATH = os.environ.get("PATH", "")
KINDS = ["gitlab", "gitlab_enterprise"]
URLS = {
    "gitlab": "https://gitlab.com/fabrikam/app.git",
    "gitlab_enterprise": "https://gitlab.contoso.com/fabrikam/app.git",
}
CONNECTIONS = {
    "gitlab": {"path": "fabrikam", "token": "env:GL_PAT"},
    "gitlab_enterprise": {"hostname": "gitlab.contoso.com", "path": "fabrikam", "token": "env:GL_PAT"},
}
HOSTNAMES = {"gitlab": "gitlab.com", "gitlab_enterprise": "gitlab.contoso.com"}
NOT_YET_FIX = "you can set up and check the connection now; runs come in a later version"


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    bins = tmp_path / "fakebin"
    bins.mkdir()
    (bins / "gh").symlink_to(ENGINE_BIN / "gh")
    for name in ("claude", "codex"):
        script = bins / name
        script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bins}{os.pathsep}{SYSTEM_PATH}")
    monkeypatch.setenv("GL_PAT", "GL-SENTINEL-TOKEN-4b1e")
    monkeypatch.setenv("FAKE_GH_LOG", str(tmp_path / "gh.log"))
    integrations_run._ORIGINS.clear()  # the repository's origin is read once per process
    gitlab_auth._CACHE.clear()
    run_git(tmp_path, "init", "-q", "-b", "main")
    yield tmp_path
    integrations_run._ORIGINS.clear()
    gitlab_auth._CACHE.clear()


def origin(repo: Path, url: str) -> None:
    run_git(repo, "remote", "add", "origin", url)


def write_user(**blocks: dict) -> None:
    user_config_file().write_text(yaml.safe_dump(blocks), encoding="utf-8")


def gitlab_user(host: str, *, enabled: bool = True, path: str = "fabrikam") -> None:
    """A self-managed host is only recognised through its connections, so every case keeps one on its hostname."""
    write_user(**{host: {"enabled": enabled, "connections": [{**CONNECTIONS[host], "path": path}]}})


def patch_pack(data: dict) -> None:
    data["agents"] = {"claude": {**data["agents"]["claude"], "enabled": True, "command": ["claude"]}}
    data["gates"] = {"build": {"run": "true"}}
    data["gate_sets"] = {"verify": ["build"], "build": ["build"]}


def load(tmp_cfg) -> Config:
    return load_config(tmp_cfg(patch_pack))


def rows_of(tmp_cfg, repo: Path) -> tuple[Check, list[Check]]:
    """The `integrations` row and every row whose name starts with "gitlab "."""
    checks = run_checks(load(tmp_cfg), repo)
    assert checks[0].name == "integrations"
    return checks[0], [c for c in checks if c.name.startswith("gitlab ")]


@pytest.mark.parametrize("host", KINDS)
def test_switched_off(host, tmp_cfg, repo):
    origin(repo, URLS[host])
    gitlab_user(host, enabled=False)
    integrations_row, rows = rows_of(tmp_cfg, repo)
    assert [(c.name, c.status, c.detail) for c in rows] == [("gitlab connection", "fail", PARKED_LINE[host])]
    assert rows[0].fix == f"set {host}.enabled: true in your user config"
    assert (integrations_row.status, integrations_row.detail) == ("fail", PARKED_LINE[host])
    assert integrations_row.fix == f"set {host}.enabled: true in your user config"


@pytest.mark.parametrize("host", KINDS)
def test_no_connection(host, tmp_cfg, repo):
    origin(repo, URLS[host])
    gitlab_user(host, path="elsewhere")
    integrations_row, rows = rows_of(tmp_cfg, repo)
    line = NO_GITLAB_CONNECTION_LINE[host]
    assert [(c.name, c.status, c.detail) for c in rows] == [("gitlab connection", "fail", line)]
    assert (integrations_row.status, integrations_row.detail) == ("fail", line)
    fix = f"add a connection for this repository under {host}.connections in your user config"
    assert (integrations_row.fix, rows[0].fix) == (fix, fix)


@pytest.mark.parametrize("host", KINDS)
def test_connected(host, tmp_cfg, repo):
    origin(repo, URLS[host])
    gitlab_user(host)
    integrations_row, rows = rows_of(tmp_cfg, repo)
    assert rows[0] == Check("gitlab connection", "ok", f"{HOSTNAMES[host]}/fabrikam ({host}.connections[0])")
    assert integrations_row == Check("integrations", "warn", GITLAB_NOT_AVAILABLE, NOT_YET_FIX)


def test_the_token_row(tmp_cfg, repo):
    origin(repo, URLS["gitlab"])
    write_user(gitlab={"enabled": True, "connections": [{"path": "fabrikam", "token": "file"}]})
    path = gitlab_auth.token_file(GitLabConnection(0, "gitlab", "gitlab.com", "fabrikam", "file", "token"))
    _, rows = rows_of(tmp_cfg, repo)
    assert [(c.name, c.status) for c in rows] == [("gitlab connection", "ok"), ("gitlab token", "fail")]
    assert str(path) in rows[1].fix and str(path) not in rows[1].detail

    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600)  # by hand, as the fix says
    path.write_text("GL-SENTINEL-TOKEN-4b1e\n", encoding="utf-8")
    platform_compat.make_owner_only(path, directory=False)
    _, rows = rows_of(tmp_cfg, repo)
    assert rows[1] == Check("gitlab token", "ok", "the token file")
    assert "GL-SENTINEL-TOKEN-4b1e" not in repr(rows)


def test_a_user_file_that_cannot_be_read(tmp_cfg, repo):
    origin(repo, URLS["gitlab"])
    gitlab_user("gitlab")
    cfg = load(tmp_cfg)
    user_config_file().write_text("gitlab: [unclosed\n", encoding="utf-8")
    integrations_run._ORIGINS.clear()
    on = Switches(github=True, azure_devops=False, gitlab=True)
    rows = doctor_gitlab.gitlab_checks(cfg, repo, on)
    assert [(c.name, c.status, c.fix) for c in rows] == [("gitlab connection", "fail", "repair the user file")]
    assert rows[0].detail.startswith("could not read the user file: ")


def test_another_hosts_parked_row_is_as_before(tmp_cfg, repo):
    origin(repo, "https://github.com/fabrikam/app.git")
    write_user(github={"enabled": False}, azure_devops={"enabled": True})
    integrations_row, rows = rows_of(tmp_cfg, repo)
    assert rows == []
    assert (integrations_row.status, integrations_row.detail) == ("fail", PARKED_LINE["github"])
    assert integrations_row.fix == "open Your settings → Integrations in `agentflow dashboard`"


def test_a_github_repository_imports_no_gitlab_module(tmp_cfg, repo):
    origin(repo, "https://github.com/fabrikam/app.git")
    write_user(gitlab={"enabled": True, "connections": [CONNECTIONS["gitlab"]]})
    config = tmp_cfg(patch_pack)
    code = (
        "import sys\n"
        "from pathlib import Path\n"
        "from agentflow import doctor\n"
        "from agentflow.config import load_config\n"
        f"rows = doctor.run_checks(load_config(Path({str(config)!r})), Path({str(repo)!r}))\n"
        "assert rows[0].name == 'integrations' and rows[0].status == 'ok', rows[0]\n"
        "loaded = [m for m in ('doctor_gitlab', 'gitlab_auth', 'gitlab_http') if f'agentflow.{m}' in sys.modules]\n"
        "assert loaded == [], loaded\n")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=repo,
                          env={**os.environ, "PYTHONPATH": str(ROOT)})
    assert done.returncode == 0, done.stderr
