"""The doctor's `ghe` rows (github-enterprise-e1, Task 9, C9): the pure parsing rules in `ghe_checks`, and each row
against the fake `gh`, which answers `api --hostname <host> <path>` and logs the environment it was given."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from conftest import user_config_file

from agentflow import doctor, doctor_ghe, ghe_auth, ghe_checks, integrations_run
from agentflow.config import load_config
from agentflow.doctor import Check, render, run_checks
from agentflow.integrations import NO_GHE_CONNECTION_LINE, PARKED_LINE

ENGINE_BIN = Path(__file__).resolve().parent / "bin"
SYSTEM_PATH = os.environ.get("PATH", "")
SENTINEL = "GHE-SENTINEL-TOKEN-9f3a7c"
GHE_URL = "https://github.contoso.com/fabrikam/app.git"
CONNECTION = {"hostname": "github.contoso.com", "organization": "fabrikam", "token": "env:GHE_PAT"}
GHE_NAMES = ["ghe connection", "ghe token", "ghe token valid", "ghe organization", "ghe scopes", "ghe version",
             "ghe git auth"]


@pytest.mark.parametrize("head, expected", [
    ("HTTP/2.0 200 OK\nX-OAuth-Scopes: repo, workflow\n", ["repo", "workflow"]),
    ("HTTP/2.0 200 OK\nx-oauth-scopes: repo\n\n{}", ["repo"]),
    ("HTTP/2.0 200 OK\nX-OAuth-Scopes: \n", []),
    ("HTTP/2.0 200 OK\nX-Other: 1\n", None),
    ("HTTP/2.0 200 OK\n\nX-OAuth-Scopes: repo\n", None),  # after the blank line it is the body, not a header
])
def test_oauth_scopes(head, expected):
    assert ghe_checks.oauth_scopes(head) == expected


@pytest.mark.parametrize("scopes, workflow, expected", [
    (["repo", "workflow"], True, []),
    (["repo"], True, ["workflow"]),
    (["repo"], False, []),
    (["read:org"], True, ["repo", "workflow"]),
    ([], False, ["repo"]),
])
def test_missing_scopes(scopes, workflow, expected):
    assert ghe_checks.missing_scopes(scopes, workflow) == expected


@pytest.mark.parametrize("installed, expected", [
    ("3.13.9", True), ("3.14.0", False), ("3.14", False), ("3.2.0", True), ("4.0.1", False),
    ("x", None), ("3.14.0-rc1", None), (None, None), (3.14, None), ("", None),
])
def test_version_below(installed, expected):
    assert ghe_checks.version_below(installed) is expected


@pytest.mark.parametrize("output, kind", [
    ("tls: failed to verify certificate: x509: certificate signed by unknown authority", "tls"),
    ("gh: Bad credentials (HTTP 401)", "auth"),
    ("gh: Not Found (HTTP 404)", "not_found"),
    ("dial tcp: no such host", "other"),
])
def test_refusal_kind(output, kind):
    assert ghe_checks.refusal_kind(output) == kind


@pytest.mark.parametrize("paths, expected", [
    ([".github/workflows/ci.yml", "a.py"], True),
    (["src/.github/workflows/ci.yml"], False),
    ([".github/CODEOWNERS", "workflows/ci.yml"], False),
    ([], False),
])
def test_has_workflows(paths, expected):
    assert ghe_checks.has_workflows(paths) is expected


def test_server_floor():
    assert ghe_checks.SERVER_FLOOR == (3, 14)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    bins = tmp_path / "fakebin"
    bins.mkdir()
    (bins / "gh").symlink_to(ENGINE_BIN / "gh")
    monkeypatch.setenv("PATH", f"{bins}{os.pathsep}{SYSTEM_PATH}")
    for name in ("claude", "codex"):
        script = bins / name
        script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("GHE_PAT", SENTINEL)
    monkeypatch.setenv("FAKE_GH_SCOPES", "repo, workflow")
    monkeypatch.setenv("FAKE_GH_LOG", str(tmp_path / "gh.log"))
    monkeypatch.setenv("FAKE_GH_ENV_LOG", str(tmp_path / "gh-env.log"))
    integrations_run._ORIGINS.clear()
    ghe_auth._CACHE.clear()
    # the `ghe git auth` row reaches the network; test_doctor_ghe_git.py runs the real one against a local remote
    monkeypatch.setattr(doctor_ghe, "ghe_git_row", lambda repo, conn: Check("ghe git auth", "ok", "stubbed"))
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "remote", "add", "origin", GHE_URL], cwd=tmp_path, check=True, capture_output=True)
    yield tmp_path
    integrations_run._ORIGINS.clear()
    ghe_auth._CACHE.clear()


def write_user(*, enabled: bool = True, connections: list | None = None) -> None:
    block: dict = {"enabled": enabled, "connections": [CONNECTION] if connections is None else connections}
    user_config_file().write_text(yaml.safe_dump({"github_enterprise": block}), encoding="utf-8")


def patch_pack(data: dict) -> None:
    data["agents"] = {"claude": {**data["agents"]["claude"], "enabled": True, "command": ["claude"]}}
    data["gates"] = {"build": {"run": "true"}}
    data["gate_sets"] = {"verify": ["build"], "build": ["build"]}


def all_checks(tmp_cfg, repo: Path) -> list[Check]:
    return run_checks(load_config(tmp_cfg(patch_pack)), repo)


def ghe_rows(tmp_cfg, repo: Path) -> list[Check]:
    return [c for c in all_checks(tmp_cfg, repo) if c.name.startswith("ghe")]


def env_log(repo: Path) -> list[dict]:
    path = repo / "gh-env.log"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def test_ghe_off_one_row(tmp_cfg, repo):
    write_user(enabled=False)
    rows = ghe_rows(tmp_cfg, repo)
    assert [(c.name, c.status, c.detail) for c in rows] == [("ghe connection", "fail", PARKED_LINE["github_enterprise"])]
    assert rows[0].fix == "set github_enterprise.enabled: true in your user config"
    assert env_log(repo) == []


def test_ghe_off_never_imports_ghe_auth(tmp_cfg, repo):
    write_user(enabled=False)
    config = tmp_cfg(patch_pack)
    code = (
        "import sys\n"
        "from pathlib import Path\n"
        "from agentflow import doctor\n"
        "from agentflow.config import load_config\n"
        f"cfg = load_config(Path({str(config)!r}))\n"
        f"rows = [c for c in doctor.run_checks(cfg, Path({str(repo)!r})) if c.name.startswith('ghe')]\n"
        "assert [c.name for c in rows] == ['ghe connection'], rows\n"
        "assert 'agentflow.ghe_auth' not in sys.modules\n")
    root = Path(__file__).resolve().parents[2]
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=repo,
                          env={**os.environ, "PYTHONPATH": str(root)})
    assert done.returncode == 0, done.stderr


def test_no_connection_ends_the_list(tmp_cfg, repo):
    write_user(connections=[{**CONNECTION, "organization": "other"}])
    rows = ghe_rows(tmp_cfg, repo)
    assert [(c.name, c.status, c.detail) for c in rows] == [("ghe connection", "fail", NO_GHE_CONNECTION_LINE)]
    assert rows[0].fix == ("add a connection for this host and owner under github_enterprise.connections in your "
                           "user config")
    assert env_log(repo) == []


def test_missing_token_ends_the_list(tmp_cfg, repo, monkeypatch):
    monkeypatch.delenv("GHE_PAT")
    write_user()
    rows = ghe_rows(tmp_cfg, repo)
    assert [(c.name, c.status) for c in rows] == [("ghe connection", "ok"), ("ghe token", "fail")]
    assert "GHE_PAT" in rows[1].detail and rows[1].fix
    assert env_log(repo) == []


def test_all_green_on_a_server(tmp_cfg, repo):
    write_user()
    rows = ghe_rows(tmp_cfg, repo)
    assert [c.name for c in rows] == GHE_NAMES
    assert [c.status for c in rows] == ["ok"] * 7, rows
    assert rows[0].detail == "github.contoso.com/fabrikam (github_enterprise.connections[0])"
    assert rows[1].detail == "from the environment variable GHE_PAT"
    calls = env_log(repo)
    assert calls and all(call["GH_HOST"] == "github.contoso.com" for call in calls)
    assert all(call["tokens"] == ["GH_ENTERPRISE_TOKEN"] for call in calls)
    assert all(call["argv"][:2] == ["api", "--hostname"] for call in calls)
    paths = [call["argv"][-1] for call in calls]
    assert paths == ["/user", "orgs/fabrikam", "/user", "meta"]  # the second /user is the one with --include


def test_ghe_com(tmp_cfg, repo):
    subprocess.run(["git", "remote", "set-url", "origin", "https://fabrikam.ghe.com/fabrikam/app.git"], cwd=repo,
                   check=True, capture_output=True)
    write_user(connections=[{**CONNECTION, "hostname": "fabrikam.ghe.com"}])
    rows = ghe_rows(tmp_cfg, repo)
    assert [c.name for c in rows] == [*GHE_NAMES[:5], "ghe git auth"]
    assert [c.status for c in rows] == ["ok"] * 6, rows
    calls = env_log(repo)
    assert calls and all(call["tokens"] == ["GH_TOKEN"] for call in calls)
    assert all(call["GH_HOST"] == "fabrikam.ghe.com" for call in calls)


def test_rejected_token_ends_the_list_and_drops_the_cache(tmp_cfg, repo, monkeypatch):
    monkeypatch.setenv("FAKE_GH_GHE_FAIL", "/user")
    dropped = []
    monkeypatch.setattr(ghe_auth, "drop_cached", lambda conn: dropped.append(conn.hostname))
    write_user()
    rows = ghe_rows(tmp_cfg, repo)
    assert [(c.name, c.status) for c in rows] == [
        ("ghe connection", "ok"), ("ghe token", "ok"), ("ghe token valid", "fail")]
    assert rows[2].detail == "the host refused the token (expired, revoked or made for another host)"
    assert rows[2].fix == "make a new token on github.contoso.com and store it again"
    assert dropped == ["github.contoso.com"]


def test_unreachable_host_reads_the_last_line(tmp_cfg, repo, monkeypatch):
    monkeypatch.setenv("PATH", str(repo / "nogh") + os.pathsep + os.environ["PATH"])
    broken = repo / "nogh"
    broken.mkdir()
    script = broken / "gh"
    script.write_text("#!/bin/sh\necho 'dial tcp: lookup github.contoso.com: no such host' >&2\nexit 1\n",
                      encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    write_user()
    rows = ghe_rows(tmp_cfg, repo)
    assert rows[-1].name == "ghe token valid" and rows[-1].status == "fail"
    assert rows[-1].detail == "dial tcp: lookup github.contoso.com: no such host"
    assert rows[-1].fix == "check the network and the hostname, then run doctor again"


def test_org_falls_back_to_users(tmp_cfg, repo, monkeypatch):
    monkeypatch.setenv("FAKE_GH_GHE_FAIL", "orgs/fabrikam")
    write_user()
    rows = {c.name: c for c in ghe_rows(tmp_cfg, repo)}
    assert rows["ghe organization"].status == "ok"
    assert "users/fabrikam" in [call["argv"][-1] for call in env_log(repo)]


def test_organization_the_token_cannot_see(tmp_cfg, repo, monkeypatch):
    monkeypatch.setenv("FAKE_GH_GHE_FAIL", "orgs/fabrikam users/fabrikam")
    write_user()
    rows = {c.name: c for c in ghe_rows(tmp_cfg, repo)}
    org = rows["ghe organization"]
    assert (org.status, org.detail) == ("fail", "the token cannot see fabrikam on github.contoso.com")
    assert org.fix == ("give the token access to that organization or user, or correct the connection's "
                       "organization")


def test_old_server_warns(tmp_cfg, repo, monkeypatch):
    monkeypatch.setenv("FAKE_GH_GHE_VERSION", "3.13.2")
    write_user()
    version = {c.name: c for c in ghe_rows(tmp_cfg, repo)}["ghe version"]
    assert (version.status, version.detail) == ("warn", "GitHub Enterprise Server 3.13.2 is below 3.14")
    assert version.fix == "ask your administrator to upgrade; runs still start"


def test_unreadable_version_warns(tmp_cfg, repo, monkeypatch):
    monkeypatch.setenv("FAKE_GH_GHE_VERSION", "not-a-version")
    write_user()
    assert {c.name: c for c in ghe_rows(tmp_cfg, repo)}["ghe version"].status == "warn"


def test_missing_repo_scope(tmp_cfg, repo, monkeypatch):
    monkeypatch.setenv("FAKE_GH_SCOPES", "read:org")
    write_user()
    scopes = [c for c in ghe_rows(tmp_cfg, repo) if c.name == "ghe scopes"]
    assert [(c.status, c.detail) for c in scopes] == [("fail", "missing the repo scope")]
    assert scopes[0].fix == ("make a classic token with the repo scope (and workflow, for a repository with "
                             ".github/workflows) and store it again")


def test_workflow_scope_is_needed_for_a_repository_with_workflows(tmp_cfg, repo, monkeypatch):
    monkeypatch.setenv("FAKE_GH_SCOPES", "repo")
    workflows = repo / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "ci.yml").write_text("on: push\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "ci"],
                   cwd=repo, check=True, capture_output=True)
    write_user()
    scopes = [c for c in ghe_rows(tmp_cfg, repo) if c.name == "ghe scopes"]
    assert [(c.status, c.detail) for c in scopes] == [("fail", "missing the workflow scope")]


def test_fine_grained_token_probes_the_repository(tmp_cfg, repo, monkeypatch):
    monkeypatch.delenv("FAKE_GH_SCOPES")
    monkeypatch.setenv("FAKE_GH_GHE_FAIL", "repos/fabrikam/app/pulls?per_page=1")
    write_user()
    scopes = [c for c in ghe_rows(tmp_cfg, repo) if c.name == "ghe scopes"]
    assert [(c.status, c.detail) for c in scopes] == [("fail", "the token cannot read the repository's pull requests")]
    assert scopes[0].fix == ("give the fine-grained token read and write access to contents, pull requests, issues "
                             "and checks")
    probed = [call["argv"][-1] for call in env_log(repo)]
    assert "repos/fabrikam/app" in probed and "repos/fabrikam/app/issues?per_page=1" in probed


def test_scope_rows_without_a_repository_fine_grained_warn(repo, monkeypatch):
    from agentflow.integrations import GheConnection

    conn = GheConnection(0, "github.contoso.com", "fabrikam", "env:GHE_PAT", "token")
    monkeypatch.delenv("FAKE_GH_SCOPES")
    rows = doctor.ghe_scope_rows(conn, SENTINEL, None)
    assert [(c.name, c.status, c.detail) for c in rows] == [("ghe scopes", "warn", "checked per repository by doctor")]


def test_scope_rows_without_a_repository_classic(repo, monkeypatch):
    from agentflow.integrations import GheConnection

    conn = GheConnection(0, "github.contoso.com", "fabrikam", "env:GHE_PAT", "token")
    monkeypatch.setenv("FAKE_GH_SCOPES", "repo")
    rows = doctor.ghe_scope_rows(conn, SENTINEL, None)
    assert [(c.name, c.status) for c in rows] == [("ghe scopes", "ok")]
    assert env_log(repo)[-1]["argv"][-2:] == ["--include", "/user"]
    monkeypatch.setenv("FAKE_GH_SCOPES", "read:org")
    rows = doctor.ghe_scope_rows(conn, SENTINEL, None)
    assert [(c.name, c.status, c.detail) for c in rows] == [("ghe scopes", "fail", "missing the repo scope")]


def test_sentinel_never_shown(tmp_cfg, repo, monkeypatch):
    monkeypatch.setenv("FAKE_GH_GHE_FAIL", "orgs/fabrikam")
    write_user()
    checks = all_checks(tmp_cfg, repo)
    for check in checks:
        assert SENTINEL not in f"{check.name}{check.status}{check.detail}{check.fix}"
    assert SENTINEL not in render(checks)
    for name in ("gh.log", "gh-env.log"):
        assert SENTINEL not in (repo / name).read_text(encoding="utf-8")


def test_a_github_repo_gets_no_ghe_rows(tmp_cfg, repo):
    subprocess.run(["git", "remote", "set-url", "origin", "https://github.com/acme/app.git"], cwd=repo, check=True,
                   capture_output=True)
    write_user()
    assert ghe_rows(tmp_cfg, repo) == []
