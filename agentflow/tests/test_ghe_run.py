"""A whole `feature` run on GitHub Enterprise (github-enterprise-e2, task 8): the fake `gh` (answering for a GHE host)
and a real local `origin` stand behind an `https://<host>/fabrikam/app.git` origin the engine is told about. The run
opens the PR, fixes a failing CI check, marks the PR ready and merges it, and no token reaches a file, an argv or an
agent or gate environment."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest
import test_ci
from conftest import run_git
from late_review_kit import late_entries
from test_azure_repos_run import to_ship
from test_ci import AT_FINISH, FIX, change
from test_git_auth import GH_SENTINEL, _recording, write_gh_user
from test_git_auth_ghe import write_ghe_user

from agentflow import forge, ghe_auth, git_auth, integrations_run, views
from agentflow.integrations import PARKED_LINE
from agentflow.pipeline import RunOptions, StartRefused, start

gh = test_ci.gh  # the fake `gh` fixture of the `ci` step's tests
pytestmark = pytest.mark.usefixtures("eligible_rates")  # a lane that lists `ci.auto_merge` needs its revert rate

SENTINEL = GH_SENTINEL
HOSTS = [("github.contoso.com", "GH_ENTERPRISE_TOKEN"), ("contoso.ghe.com", "GH_TOKEN")]
TOKEN_VARS = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")
COM_ORIGIN = "https://github.com/fabrikam/app.git"
MERGING = {**AT_FINISH, "ci": {**AT_FINISH["ci"], "auto_merge": ["feature"]}}
ENTERPRISE_TOKENS = ("GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")  # a host's own names: the engine floor drops them
# `GH_TOKEN` and `GITHUB_TOKEN` are the user's generic tokens, which the engine floor never drops, so they are not watched
WATCHED = ("GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0", "MY_GHE", *ENTERPRISE_TOKENS)
ENV_GATE ={"gates": {"envdump": {"run": "env"}}, "gate_sets": {"build": ["envdump"], "verify": ["envdump"], "setup": []}}


def pr_url(host: str) -> str:
    return f"https://{host}/fabrikam/app/pull/1"


def checks(host: str) -> list[dict]:
    """The `[FAIL, PASS]` the fake `gh` plays: each check's link is a job on `host`."""
    link = f"https://{host}/fabrikam/app/actions/runs/11/job/22"
    return [{"checks": [{"name": "backend", "state": "FAILURE", "bucket": "fail", "link": link}]},
            {"checks": [{"name": "backend", "state": "SUCCESS", "bucket": "pass", "link": link}]}]


class World:
    """What a scenario reads back: the fake `gh`'s log and env log, and each `git_auth.env_for` result's header keys."""

    def __init__(self, gh, env_log: Path, headers: list[str]) -> None:
        self.gh, self.env_log, self.headers = gh, env_log, headers

    def env_rows(self) -> list[dict]:
        if not self.env_log.exists():
            return []
        return [json.loads(line) for line in self.env_log.read_text(encoding="utf-8").splitlines() if line]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ("GIT_CONFIG_COUNT", "AGENTFLOW_TESTING", "AGENTFLOW_GHE_GIT_BASE", "AGENTFLOW_GITHUB_GIT_BASE",
                 "GH_HOST", "GH_REPO", *TOKEN_VARS):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(ghe_auth, "_CACHE", {})
    integrations_run._ORIGINS.clear()
    yield
    integrations_run._ORIGINS.clear()


def world(flow_repo, gh, monkeypatch, tmp_path, host: str, origin: str, patch: dict) -> World:
    """The fake `gh` for `host`, `origin` as the engine reads it, a loaded config and the recorders. Call it after the
    user file is written: the config's hosts follow both."""
    env_log = tmp_path / "gh-env.log"
    monkeypatch.setenv("FAKE_GH_ENV_LOG", str(env_log))
    monkeypatch.setenv("FAKE_GH_URL", pr_url(host))
    monkeypatch.setenv("MY_GHE", SENTINEL)
    gh.play(*checks(host))
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: origin)
    flow_repo.configure(patch, autopilot=True, edit=late_entries)  # an unreviewed CI fix is never auto-merged
    headers: list[str] = []
    real = git_auth.env_for

    def env_for(repo):
        env = real(repo)
        headers.extend(value for key, value in env.items() if key.startswith("GIT_CONFIG_KEY_"))
        return env

    monkeypatch.setattr(git_auth, "env_for", env_for)
    return World(gh, env_log, headers)


def ship(flow_repo):
    return to_ship(flow_repo, {FIX: [change()]})


def gh_argvs(gh, host: str, run) -> list[list[str]]:
    """Every `gh` argv, with `host`'s PR and job URLs named as github.com's are and the run's id and branch (which a
    second run in the same repository does not share) replaced."""
    def plain(part: str) -> str:
        part = part.replace(f"https://{host}/", "https://github.com/")
        part = part.replace(run.id, "<run>").replace(run.state["branch"], "<branch>")
        return re.sub(r"\b[0-9a-f]{40}\b", "<sha>", part)  # the pushed commits differ by their time

    return [[plain(part) for part in call] for call in gh.calls()]


@pytest.mark.parametrize(("host", "var"), HOSTS)
def test_feature_run_on_ghe_ships(flow_repo, gh, monkeypatch, tmp_path, host, var):
    write_ghe_user(hostname=host)
    seen = world(flow_repo, gh, monkeypatch, tmp_path, host, f"https://{host}/fabrikam/app.git", MERGING)
    run, status = ship(flow_repo)
    assert status == "done", run.state["waiting"]
    types = [e["type"] for e in run.events.read()]
    [opened] = flow_repo.events(run, "pr_opened")
    assert opened["url"] == pr_url(host)
    assert flow_repo.events(run, "ci_round")[0]["action"] == "fix"
    assert [e["outcome"] for e in flow_repo.events(run, "late_reviewed")] == ["clean"]
    assert flow_repo.events(run, "pr_marked_ready")[0]["url"] == pr_url(host)
    [merged] = flow_repo.events(run, "pr_merged")
    assert merged["url"] == pr_url(host)
    assert types.index("pr_marked_ready") < types.index("pr_merged")
    [started] = flow_repo.events(run, "run_started")
    assert started["forge"] == "github_enterprise" and started["ghe_host"] == host
    rows = seen.env_rows()
    assert rows and {row["GH_HOST"] for row in rows} == {host}
    assert {tuple(row["tokens"]) for row in rows} == {(var,)}
    assert seen.headers and set(seen.headers) == {f"http.https://{host}/.extraheader"}  # a push carried the header
    assert views._pr_link(run.state, flow_repo.root, flow_repo.cfg) == pr_url(host)


def test_feature_run_on_ghe_with_github_off(flow_repo, gh, monkeypatch, tmp_path):
    host = "github.contoso.com"
    write_ghe_user(hostname=host, github=False)
    seen = world(flow_repo, gh, monkeypatch, tmp_path, host, f"https://{host}/fabrikam/app.git", MERGING)
    run, status = ship(flow_repo)
    assert status == "done", run.state["waiting"]
    rows = seen.env_rows()
    assert rows and all(row["GH_HOST"] == host for row in rows)
    assert not any(row["GH_HOST"] == "" for row in rows)


def test_feature_run_on_ghe_leaks_no_token(flow_repo, gh, monkeypatch, tmp_path):
    host = "github.contoso.com"
    write_ghe_user(hostname=host)
    patch = {**MERGING, **ENV_GATE}
    world(flow_repo, gh, monkeypatch, tmp_path, host, f"https://{host}/fabrikam/app.git", patch)
    for name in ENTERPRISE_TOKENS:  # in the runner's environment, and they must not reach an agent or a gate
        monkeypatch.setenv(name, "parent_" + name.lower())
    monkeypatch.setenv("AGENTFLOW_FAKE_ENV", ",".join(WATCHED))  # the fake agent records these names if its env has them
    argvs: list[list[str]] = []
    with _recording(monkeypatch, argvs):
        run, status = ship(flow_repo)
    assert status == "done", run.state["waiting"]
    root = Path(os.environ["XDG_STATE_HOME"])
    texts = [path.read_bytes().decode("utf-8", "replace") for path in root.rglob("*") if path.is_file()]
    assert any("PATH=" in text for text in texts)  # the `env` gate ran and its log is among these files
    assert not [text for text in texts if SENTINEL in text], "the token reached a file under the state dir"
    agent_calls = flow_repo.calls()
    assert agent_calls
    for call in agent_calls:
        assert SENTINEL not in json.dumps(call, default=str), "the token reached the fake agent's argv or env"
        assert not set(WATCHED) & set(call["env"]), "a token or a git header reached an agent's environment"
    assert not [argv for argv in argvs if SENTINEL in " ".join(argv)], "the token reached a subprocess's argv"
    assert SENTINEL not in (flow_repo.root / ".git" / "config").read_text(encoding="utf-8")
    assert SENTINEL not in (flow_repo.origin / "config").read_text(encoding="utf-8")
    logs = [path for path in root.rglob("envdump.log") if path.is_file()]
    assert logs
    for path in logs:
        names = {line.split("=", 1)[0] for line in path.read_text(encoding="utf-8", errors="replace").splitlines()}
        assert not set(WATCHED) & names, "a token or a git header reached a gate's environment"


def event_types(flow_repo, run) -> list[str]:
    return [e["type"] for e in run.events.read()]


def test_same_events_as_github_com(flow_repo, gh, monkeypatch, tmp_path):
    host = "github.contoso.com"
    write_ghe_user(hostname=host)
    ghe_seen = world(flow_repo, gh, monkeypatch, tmp_path, host, f"https://{host}/fabrikam/app.git", MERGING)
    ghe_run, status = ship(flow_repo)
    assert status == "done", ghe_run.state["waiting"]
    ghe_types, ghe_argvs = event_types(flow_repo, ghe_run), gh_argvs(gh, host, ghe_run)
    assert ghe_seen.env_rows()
    gh.path.write_text("", encoding="utf-8")  # a second scenario in the same worktree repository: github.com
    (tmp_path / "checks.json.cursor").unlink(missing_ok=True)
    seen_com = World(gh, tmp_path / "com-env.log", [])
    monkeypatch.setenv("FAKE_GH_ENV_LOG", str(seen_com.env_log))
    write_gh_user("env:MY_GH")
    monkeypatch.setenv("MY_GH", SENTINEL)
    integrations_run._ORIGINS.clear()
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: COM_ORIGIN)
    monkeypatch.setenv("FAKE_GH_URL", pr_url("github.com"))
    gh.play(*checks("github.com"))
    flow_repo.configure(MERGING, autopilot=True, edit=late_entries)
    com_run, status = ship(flow_repo)
    assert status == "done", com_run.state["waiting"]
    assert event_types(flow_repo, com_run) == ghe_types
    rows = seen_com.env_rows()
    assert rows and {row["GH_HOST"] for row in rows} == {""}
    assert gh_argvs(gh, "github.com", com_run) == ghe_argvs
    assert forge.for_repo(flow_repo.root, flow_repo.cfg).name == "github"


def test_ghe_off_parks_and_runs_no_gh(flow_repo, gh, monkeypatch, tmp_path):
    host = "github.contoso.com"
    write_ghe_user(enabled=False, hostname=host)
    seen = world(flow_repo, gh, monkeypatch, tmp_path, host, f"https://{host}/fabrikam/app.git", MERGING)
    with pytest.raises(StartRefused) as refused:
        start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions())
    assert str(refused.value) == PARKED_LINE["github_enterprise"]
    assert seen.env_rows() == []
    assert gh.calls() == []
    assert not seen.headers
    assert run_git(flow_repo.root, "branch", "--list", "flow/*").strip() == ""
