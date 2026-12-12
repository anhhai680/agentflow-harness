"""A run on a `github.com` HTTPS `origin` and the GitHub token for git (issue-177, spec section 7, C4): `run_started`
names the source (never a token), a source that cannot be read still starts the run, and a whole `feature` run to
`finish` leaves the token in no file, argv, agent environment or `.git/config`."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from azure_fixture import setup as azure_setup
from conftest import run_git
from fake_ado import FakeAdo
from test_azure_repos_run import to_ship
from test_ci import PASS, PIPE
from test_git_auth import GH_ORIGIN, GH_SENTINEL, _recording, gh_leaks, write_gh_user

from agentflow import github_auth, gitops, integrations_run
from agentflow.gitops import GitError
from agentflow.pipeline import RunOptions, start

PARAMS = {"module": "demo"}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ("GIT_CONFIG_COUNT", "AGENTFLOW_TESTING", "AGENTFLOW_GITHUB_GIT_BASE"):
        monkeypatch.delenv(name, raising=False)


def started(flow, run) -> dict:
    [event] = flow.events(run, "run_started")
    return event


@pytest.fixture
def token_reads(monkeypatch):
    """A recorder for `github_auth.token`: nothing at run start may ask for a token."""
    asked: list[object] = []

    def token(source):
        asked.append(source)
        return GH_SENTINEL

    monkeypatch.setattr(github_auth, "token", token)
    return asked


@pytest.mark.parametrize(
    ("token", "recorded"),
    [("gh", "gh"), (None, "gh"), ("keychain", "keychain"), ("file", "file"), ("env:MY_GH", "env"), ("none", "none")],
)
def test_run_started_records_the_source(flow_repo, monkeypatch, token_reads, token, recorded):
    write_gh_user(token)
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: GH_ORIGIN)
    argvs: list[list[str]] = []
    with _recording(monkeypatch, argvs):
        run = start(flow_repo.cfg, flow_repo.root, "feature", PARAMS, RunOptions())
    assert started(flow_repo, run)["github_git_auth"] == recorded
    assert token_reads == []
    assert not [argv for argv in argvs if argv[1:3] == ["auth", "token"]]
    assert GH_SENTINEL not in json.dumps(started(flow_repo, run))


def test_run_started_unknown_still_starts(flow_repo, monkeypatch, token_reads):
    write_gh_user("not-a-source")
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: GH_ORIGIN)
    run = start(flow_repo.cfg, flow_repo.root, "feature", PARAMS, RunOptions())
    assert started(flow_repo, run)["github_git_auth"] == "unknown"
    with pytest.raises(GitError, match=r"github\.token"):
        gitops.push(Path(run.state["worktree"]), run.state["branch"])
    assert token_reads == []


def test_run_started_absent_for_an_ssh_origin(flow_repo, monkeypatch, token_reads):
    write_gh_user("env:MY_GH")
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: "git@github.com:acme/private.git")
    run = start(flow_repo.cfg, flow_repo.root, "feature", PARAMS, RunOptions())
    assert "github_git_auth" not in started(flow_repo, run)


@pytest.mark.parametrize("github", [True, False])
def test_run_started_absent_for_an_azure_origin(flow_repo, monkeypatch, token_reads, github):
    with FakeAdo() as fake:
        azure_setup(flow_repo, monkeypatch, fake, github=github)
        run = start(flow_repo.cfg, flow_repo.root, "feature", PARAMS, RunOptions())
    assert "github_git_auth" not in started(flow_repo, run)
    assert token_reads == []


def state_files() -> list[str]:
    root = Path(os.environ["XDG_STATE_HOME"])
    return [path.read_bytes().decode("utf-8", "replace") for path in root.rglob("*") if path.is_file()]


def test_feature_run_leaks_no_github_token(flow_repo, gh, tmp_path, monkeypatch):
    checks = tmp_path / "checks.json"
    checks.write_text(json.dumps([PASS]), encoding="utf-8")
    monkeypatch.setenv("FAKE_GH_CHECKS", str(checks))
    write_gh_user("env:MY_GH")
    monkeypatch.setenv("MY_GH", GH_SENTINEL)
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: GH_ORIGIN)
    flow_repo.configure({**PIPE, "gates": {"envprint": {"run": "env"}},
                         "gate_sets": {**PIPE["gate_sets"], "build": ["ok", "envprint"]}}, autopilot=True)
    monkeypatch.setenv("AGENTFLOW_FAKE_ENV", "GIT_CONFIG_COUNT,GIT_CONFIG_KEY_0,GIT_CONFIG_VALUE_0,MY_GH")
    argvs: list[list[str]] = []
    with _recording(monkeypatch, argvs):
        run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert started(flow_repo, run)["github_git_auth"] == "env"
    assert run_git(flow_repo.origin, "rev-parse", run.state["branch"]).strip() == run_git(
        Path(run.state["worktree"]), "rev-parse", "HEAD").strip()
    assert not gh_leaks(*state_files()), "the token reached a file under the state dir"
    assert not gh_leaks(*flow_repo.calls()), "the token reached the fake agent's argv or environment"
    assert not gh_leaks(*argvs), "the token reached a subprocess's argv"
    for call in flow_repo.calls():
        assert not [name for name in call["env"] if name.startswith("GIT_CONFIG_") or name == "MY_GH"]
    logs = list((run.dir / "gates").rglob("envprint.log"))
    assert logs
    for path in logs:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        assert any(line.startswith("PATH=") for line in lines)  # `env` ran: the log is the gate's whole environment
        assert not [line for line in lines if line.startswith(("GIT_CONFIG_", "MY_GH="))]
    for config in (flow_repo.root / ".git" / "config", Path(run.state["worktree"]) / ".git"):
        if config.is_file():
            assert not gh_leaks(config.read_text(encoding="utf-8"))
    assert not [name for name in os.environ if name.startswith("GIT_CONFIG_")]
