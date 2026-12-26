"""What happens when GitLab changes under a run (issue-280, task 8, Design §8): a claim release is owed while the switch
is off or no connection serves the repository, and a resume is refused when `origin` has left the run's GitLab host."""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace

import pytest
import test_integrations_run
from conftest import run_git, user_config_file
from test_git_auth_gitlab import GL_SENTINEL, KINDS, ORIGINS, write_gitlab_user
from test_integrations_run import LABEL, calls
from test_integrations_run_gitlab import CONNECTIONS, URLS, begin, connect, write_user

from agentflow import claim_sync, claims, config_trust, flow, forge, integrations, integrations_run, run_control
from agentflow.config_trust import ConfigUntrusted
from agentflow.forge_gitlab import OTHER_PROJECT_URL
from agentflow.integrations import GITHUB_ONLY, GITLAB_HOST_MOVED, Hosts, Switches
from agentflow.pipeline import RunOptions, start
from agentflow.state import Run
from agentflow.tests import fake_gitlab
from agentflow.tests.fake_gitlab import FakeGitLab

# The fixtures of whole runs against a bare `origin` and the fake `gh`, bound by assignment so pytest finds them here.
cflow = test_integrations_run.cflow
gh = test_integrations_run.gh

BROKEN_USER_FILE = "- not a mapping\n"
GITHUB_ORIGIN = "https://github.com/fabrikam/app.git"
OFF_CASES = ["switch_off", "no_connection", "broken_user_file"]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("GIT_CONFIG_COUNT", raising=False)
    monkeypatch.setenv("MY_GL", GL_SENTINEL)
    monkeypatch.setenv("GL_PAT", GL_SENTINEL)
    integrations_run._ORIGINS.clear()
    yield
    integrations_run._ORIGINS.clear()


@pytest.fixture
def git_argv(monkeypatch):
    """Every argv `claims` ran against a repository, recorded and then run for real."""
    seen: list[tuple] = []
    real = claims._run

    def record(repo, *args, **kwargs):
        seen.append(args)
        return real(repo, *args, **kwargs)

    monkeypatch.setattr(claims, "_run", record)
    return seen


def pair(kind: str) -> Hosts:
    return Hosts(kind, kind)


def gitlab_cfg(cfg, kind: str, *, enabled: bool):
    switches = Switches(github=True, azure_devops=False, github_enterprise=False, **{kind: enabled})
    return dataclasses.replace(cfg, hosts=pair(kind), switches=switches)


def at_origin(monkeypatch, url: str) -> None:
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: url)


def claim_run(cflow, monkeypatch, kind: str):
    """A backlog run on item `b` that reads as one begun on a GitLab forge of `kind`: `(cfg, root, run)`. The bare
    `origin` takes push options, as GitLab does."""
    run_git(cflow.repo.origin, "config", "receive.advertisePushOptions", "true")
    monkeypatch.setattr(config_trust, "run_hosts", lambda run: pair(kind))
    cfg, root = cflow.cfg, cflow.repo.root
    return cfg, root, start(cfg, root, "feature", {"module": "b"}, RunOptions())


def cancelled(cflow, monkeypatch, git_argv, kind: str, case: str):
    """`claim_run`, then cancelled in one row of `OFF_CASES`. `origin` reads as `kind`'s from the cancel on, and
    `git_argv` holds only what the cancel ran."""
    cfg, root, run = claim_run(cflow, monkeypatch, kind)
    at_origin(monkeypatch, ORIGINS[kind])
    write_gitlab_user(kind, path="elsewhere" if case == "no_connection" else "fabrikam")
    if case == "broken_user_file":
        user_config_file().write_text(BROKEN_USER_FILE, encoding="utf-8")
    git_argv.clear()
    run_control.cancel(run, "me", cfg=gitlab_cfg(cfg, kind, enabled=case != "switch_off"), grace_s=0)
    return cfg, root, run


def of_type(run, kind: str) -> list[dict]:
    return [e for e in run.events.read() if e["type"] == kind]


def pushed(argv: list[tuple]) -> bool:
    return any("push" in args for args in argv)


# --------------------------------------------------------------------------- owed writes


@pytest.mark.parametrize("case", OFF_CASES)
@pytest.mark.parametrize("kind", KINDS)
def test_cancel_owes_the_claim_release(kind, case, cflow, monkeypatch, git_argv):
    cfg, root, run = cancelled(cflow, monkeypatch, git_argv, kind, case)
    [event] = of_type(run, "host_write_pending")
    assert (event["host"], event["what"], event["target"], event["reason"]) == (kind, "claim_release", "b", "cancelled")
    assert not pushed(git_argv)
    assert run.refresh()["claim"]["released"] is False
    write_gitlab_user(kind)  # readable again, so that `origin` can be asked
    assert claims.read(cfg, root, "b") is not None


@pytest.mark.parametrize("kind", KINDS)
def test_the_sweep_waits_for_a_connection(kind, cflow, monkeypatch, git_argv):
    cfg, root, run = cancelled(cflow, monkeypatch, git_argv, kind, "switch_off")
    git_argv.clear()
    write_gitlab_user(kind, enabled=False)
    assert integrations_run.settle_pending(cfg, root) == 0
    write_gitlab_user(kind, path="elsewhere")  # on, but no connection serves `origin`
    assert integrations_run.settle_pending(cfg, root) == 0
    assert of_type(run, "host_write_failed") == []
    assert not pushed(git_argv)
    assert [(e["host"], e["what"]) for e in integrations.pending(run.events.read())] == [(kind, "claim_release")]


@pytest.mark.parametrize("kind", KINDS)
def test_the_sweep_releases_the_claim(kind, cflow, monkeypatch, git_argv):
    cfg, root, run = cancelled(cflow, monkeypatch, git_argv, kind, "switch_off")
    write_gitlab_user(kind)
    assert integrations_run.settle_pending(cfg, root) == 1
    [done] = of_type(run, "host_write_done")
    assert (done["host"], done["what"], done["target"]) == (kind, "claim_release", "b")
    assert claims.read(cfg, root, "b") is None
    assert run.refresh()["claim"]["released"] is True
    assert integrations.pending(run.events.read()) == []


@pytest.mark.parametrize("kind", KINDS)
def test_release_merged_pushes_nothing_while_off(kind, cflow, monkeypatch, git_argv):
    cfg, root, run = cancelled(cflow, monkeypatch, git_argv, kind, "switch_off")
    tried: list[object] = []
    monkeypatch.setattr(claim_sync, "_release_merged", lambda *a, **k: tried.append(a))
    git_argv.clear()
    assert claim_sync.release_merged(gitlab_cfg(cfg, kind, enabled=False), root, fetch=True) == []
    assert tried == [] and not pushed(git_argv)
    write_gitlab_user(kind)
    assert claims.read(cfg, root, "b") is not None


@pytest.mark.parametrize("kind", KINDS)
def test_an_owed_label_never_reaches_gh(kind, cflow, monkeypatch, gh):
    cfg, root, run = claim_run(cflow, monkeypatch, kind)
    integrations_run.owe(run, kind, "issue_label_remove", "7", label=LABEL)
    at_origin(monkeypatch, ORIGINS[kind])
    write_gitlab_user(kind)
    gh.unlink(missing_ok=True)
    with FakeGitLab() as served:
        for name, value in fake_gitlab.env(served).items():
            monkeypatch.setenv(name, value)
        served.serve("fabrikam/app")
        issue = served.add_issue(7, labels=[LABEL])
        assert integrations_run.settle_pending(cfg, root) == 1
        assert [(r["method"], r["body"]) for r in served.requests] == [("PUT", {"remove_labels": LABEL})]
        assert issue["labels"] == []
    [done] = of_type(run, "host_write_done")
    assert (done["host"], done["what"], done["target"]) == (kind, "issue_label_remove", "7")
    assert calls(gh) == []


@pytest.mark.parametrize("kind", KINDS)
def test_gitlab_off(kind, tmp_path, monkeypatch):
    def cfg(hosts: Hosts, on: bool):
        return SimpleNamespace(hosts=hosts, switches=Switches(True, True, True, on, on))

    def run_of(hosts: Hosts):
        return SimpleNamespace(state={"forge": hosts.forge, "tracker": hosts.tracker})

    others = (GITHUB_ONLY, Hosts("azure_repos", "azure_boards"), Hosts("github_enterprise", "github_enterprise"))
    for hosts in others:
        assert integrations_run.gitlab_off(cfg(hosts, False), tmp_path) is False
    # the run's pair wins over the pack's
    assert integrations_run.gitlab_off(cfg(pair(kind), False), tmp_path, run_of(GITHUB_ONLY)) is False
    assert integrations_run.gitlab_off(cfg(GITHUB_ONLY, False), tmp_path, run_of(pair(kind))) is True
    at_origin(monkeypatch, ORIGINS[kind])
    write_gitlab_user(kind)
    assert integrations_run.gitlab_off(cfg(pair(kind), False), tmp_path) is True
    assert integrations_run.gitlab_off(cfg(pair(kind), True), tmp_path) is False
    assert integrations_run.gitlab_off(cfg(GITHUB_ONLY, True), tmp_path, run_of(pair(kind))) is False
    write_gitlab_user(kind, path="elsewhere")
    assert integrations_run.gitlab_off(cfg(pair(kind), True), tmp_path) is True
    user_config_file().write_text(BROKEN_USER_FILE, encoding="utf-8")
    assert integrations_run.gitlab_off(cfg(pair(kind), True), tmp_path) is True


# --------------------------------------------------------------------------- a moved `origin`


def both_hosts() -> None:
    """A user file with a connection for each GitLab kind, both switched on."""
    write_user(**{kind: {"enabled": True, "connections": [CONNECTIONS[kind]]} for kind in KINDS})


def other_gitlab(kind: str) -> str:
    return URLS["gitlab_enterprise" if kind == "gitlab" else "gitlab"]


@pytest.mark.parametrize("to", ["another_gitlab_host", "github"])
@pytest.mark.parametrize("kind", KINDS)
def test_resume_on_another_host_is_refused(kind, to, flow_repo, monkeypatch, capsys):
    both_hosts()
    run, event = begin(flow_repo, monkeypatch, URLS[kind])
    line = GITLAB_HOST_MOVED.format(run=run.id, host=event["gitlab_host"])
    at_origin(monkeypatch, GITHUB_ORIGIN if to == "github" else other_gitlab(kind))
    cfg = flow_repo.configure()
    with pytest.raises(ConfigUntrusted) as refused:
        config_trust.pin_hosts(run, cfg)
    assert str(refused.value) == line
    assert flow.main(["-C", str(flow_repo.root), "resume", run.id, "--config", str(cfg.path)]) != 0
    captured = capsys.readouterr()
    assert line in captured.err + captured.out
    assert Run.load(flow_repo.root, run.id).state["status"] == "running"  # nothing ran


@pytest.mark.parametrize("kind", KINDS)
def test_a_removed_connection_is_not_a_moved_origin(kind, flow_repo, monkeypatch):
    connect(kind)
    run, _ = begin(flow_repo, monkeypatch, URLS[kind])
    write_user(**{kind: {"enabled": True, "connections": []}})
    assert config_trust.gitlab_host_moved(run) is None


@pytest.mark.parametrize("kind", KINDS)
def test_another_project_on_the_same_host(kind, flow_repo, monkeypatch):
    connect(kind)
    run, _ = begin(flow_repo, monkeypatch, URLS[kind])
    mr_url = URLS[kind].removesuffix(".git") + "/-/merge_requests/3"
    at_origin(monkeypatch, URLS[kind].replace("/app.git", "/other.git"))
    pinned = config_trust.pin_hosts(run, flow_repo.configure())
    assert pinned.hosts == pair(kind)
    with FakeGitLab() as served:
        for name, value in fake_gitlab.env(served).items():
            monkeypatch.setenv(name, value)
        with pytest.raises(forge.HostError) as err:
            forge.for_repo(flow_repo.root, pinned).pr_head(flow_repo.root, mr_url)
        assert served.requests == []
    assert str(err.value) == OTHER_PROJECT_URL


@pytest.mark.parametrize("kind", KINDS)
def test_a_broken_user_file_refuses_the_resume(kind, flow_repo, monkeypatch):
    connect(kind)
    run, _ = begin(flow_repo, monkeypatch, URLS[kind])
    user_config_file().write_text(BROKEN_USER_FILE, encoding="utf-8")
    line = config_trust.gitlab_host_moved(run)
    assert line is not None and "must hold a mapping at the top level" in line
    with pytest.raises(ConfigUntrusted, match="must hold a mapping"):
        config_trust.pin_hosts(run, flow_repo.cfg)
