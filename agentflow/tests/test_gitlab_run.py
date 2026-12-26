"""A feature run on a GitLab repository, from its start to a ready merge request (issue-280, Design §5)."""

from __future__ import annotations

import base64
import contextlib
import json
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import quote

import gitlab_fixture
import pytest
from conftest import run_git
from fake_gitlab import FakeGitLab
from test_azure_repos_run import PLAN, script, state_files, to_ship
from test_ci import go
from test_finding_issue_lane import queue
from test_finding_issues import MEDIUM
from test_git_auth import _http_backend, _recording
from test_retro import KEY as RETRO_KEY
from test_retro import NOW, SEQ, _add, _retro_result, _two_runs_failing

from agentflow import ci_lane, feature_lane, forge_gitlab, gitlab_auth, gitlab_http, gitops, integrations_run, pr_ci_lines
from agentflow import finding_issues, retro
from agentflow.hitl import approve
from agentflow.integrations import NO_GITLAB_CONNECTION_LINE
from agentflow.pipeline import RunOptions, StartRefused, start
from agentflow.tests.fake_ado import FakeAdo

KINDS = ["gitlab", "gitlab_enterprise"]
MR_PATH = f"/api/v4/projects/{quote('fabrikam/platform/api', safe='')}/merge_requests/1"


@pytest.fixture
def served():  # not `fake`: that name is the fake agent's, which `flow_repo` uses
    with FakeGitLab() as gitlab:
        yield gitlab


def not_watched(sha: str) -> str:
    return (f"agentflow did not watch CI for `{sha[:12]}`: it can't read GitLab pipelines yet. Check the pipeline "
            "before you merge.")


def before_ci(monkeypatch, act) -> None:
    """Call `act` each time the `ci` step starts: what a person does while the run is on its way."""
    real = ci_lane.CILane.run_ci

    def run_ci(lane, phase, step, key):
        act()
        return real(lane, phase, step, key)

    monkeypatch.setattr(ci_lane.CILane, "run_ci", run_ci)


def close_once(monkeypatch, served, state: str) -> None:
    done = []

    def act() -> None:
        if not done:
            served.mrs[0]["state"] = state
            done.append(state)

    before_ci(monkeypatch, act)


def title_writes(served) -> list[dict]:
    return [r for r in served.requests if r["method"] == "PUT" and "title" in r["body"]]


@pytest.mark.parametrize("kind", KINDS)
def test_a_feature_run_ends_with_a_ready_mr(flow_repo, monkeypatch, served, kind):
    gitlab_fixture.setup(flow_repo, monkeypatch, served, kind=kind)
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    [mr] = served.mrs
    assert mr["draft"] is False and not mr["title"].startswith("Draft:") and mr["state"] == "opened"
    assert not flow_repo.events(run, "ci_not_watched") and "did not watch CI" not in mr["description"]
    assert flow_repo.events(run, "pr_marked_ready") and len(flow_repo.events(run, "ci_watching")) == 1


@pytest.mark.parametrize("state", ["closed", "merged"])
def test_a_closed_mr_stops_the_run(flow_repo, monkeypatch, served, state):
    gitlab_fixture.setup(flow_repo, monkeypatch, served)
    close_once(monkeypatch, served, state)
    run, status = to_ship(flow_repo)
    assert status != "done"
    waiting = run.state["waiting"]
    url = flow_repo.events(run, "pr_opened")[0]["url"]
    assert waiting["kind"] == "blocked"
    assert f"CI passed, but {url} could not be marked ready: {forge_gitlab.MR_NOT_OPEN}" in waiting["summary"]
    assert title_writes(served) == [] and served.mrs[0]["draft"] is True
    assert not flow_repo.events(run, "pr_marked_ready")


def test_a_reopened_mr_goes_on(flow_repo, monkeypatch, served):
    gitlab_fixture.setup(flow_repo, monkeypatch, served)
    close_once(monkeypatch, served, "closed")
    run, _ = to_ship(flow_repo)
    assert run.state["waiting"]["kind"] == "blocked"
    served.mrs[0]["state"] = "opened"
    approve(run, run.state["waiting"]["key"], by="me")
    assert go(flow_repo, run) == "done", run.state["waiting"]
    assert served.mrs[0]["draft"] is False


def test_a_reply_that_is_still_a_draft_stops_the_run(flow_repo, monkeypatch, served):
    gitlab_fixture.setup(flow_repo, monkeypatch, served)
    before_ci(monkeypatch, lambda: served.reply("PUT", MR_PATH, 200, dict(served.mrs[0])))  # GitLab keeps the draft
    run, status = to_ship(flow_repo)
    assert status != "done"
    waiting = run.state["waiting"]
    assert waiting["kind"] == "blocked"
    assert f"could not be marked ready: {gitlab_http.MESSAGES['refused']}" in waiting["summary"]
    assert title_writes(served) and not flow_repo.events(run, "pr_marked_ready")


def test_a_settled_ci_step_asks_nothing_again(flow_repo, monkeypatch, served):
    gitlab_fixture.setup(flow_repo, monkeypatch, served)  # no lane is listed
    real = ci_lane.CILane.run_ci
    passes = []

    def twice(lane, phase, step, key):
        first = real(lane, phase, step, key)
        before = len(served.requests)
        second = real(lane, phase, step, key)  # as after a runner that died before the step was settled
        passes.append((first, second, len(served.requests) - before))
        return second

    monkeypatch.setattr(ci_lane.CILane, "run_ci", twice)
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert passes == [("done", "done", 0)]
    assert not [r for r in served.requests if r["path"].endswith("/merge")]
    assert not flow_repo.events(run, "auto_merge_skipped") and not flow_repo.events(run, "pr_merged")


def test_ci_evidence_without_validate(flow_repo, monkeypatch, served):
    gitlab_fixture.setup(flow_repo, monkeypatch, served, patch={"verify": {"evidence": "ci", "ci_checks": ["test"]}})
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    [event] = flow_repo.events(run, "ci_evidence")
    assert [c["name"] for c in event["checks"]] == ["test"]
    assert served.mrs[0]["draft"] is False


def test_the_merge_state_may_stay_unknown(flow_repo, monkeypatch, served):
    gitlab_fixture.setup(flow_repo, monkeypatch, served)
    view = served._view
    monkeypatch.setattr(served, "_view", lambda mr: {**view(mr), "detailed_merge_status": "checking"})
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert served.mrs[0]["draft"] is False


def test_ci_lines():
    rounds = [{"type": "ci_round", "round": 1, "note": "fixed and pushed"}]
    older = {"type": "ci_not_watched", "sha": "a" * 40, "reason": "gitlab"}
    newer = {"type": "ci_not_watched", "sha": "b" * 40, "reason": "gitlab_enterprise"}
    assert pr_ci_lines.ci_lines(rounds) == ["- round 1: fixed and pushed"]
    assert pr_ci_lines.ci_lines([older, *rounds, newer]) == [
        "- round 1: fixed and pushed", f"- {not_watched('b' * 40)}"]
    assert pr_ci_lines.ci_lines([{"type": "ci_not_watched", "sha": "c" * 40, "reason": "azure_repos"}]) == []

    watching = {"type": "ci_watching", "round": 0}
    assert pr_ci_lines.ci_lines([older, watching, *rounds]) == ["- round 1: fixed and pushed"]
    assert pr_ci_lines.ci_lines([watching, newer]) == [f"- {not_watched('b' * 40)}"]  # only a later watch drops it

    def failed(*jobs: str) -> dict:
        return {"type": "ci_allowed_failures", "jobs": list(jobs)}

    assert pr_ci_lines.ci_lines([failed("old"), *rounds, failed("audit", "lint`-docs")]) == [
        "- round 1: fixed and pushed", "- Allowed to fail, and failed: `audit`, `lint-docs`"]
    assert pr_ci_lines.ci_lines([failed("old"), failed()]) == []
    assert pr_ci_lines.ci_lines([failed("`", "a\n/merge")]) == ["- Allowed to fail, and failed: `a /merge`"]


# ---------------------------------------------------------------- full runs: tokens, quick actions, recovery

MR_URL = "https://gitlab.com/fabrikam/platform/api/-/merge_requests/1"
TOKEN_B64 = base64.b64encode(f"oauth2:{gitlab_fixture.SENTINEL}".encode()).decode("ascii")
ENV_GATE = {"gates": {"envdump": {"run": "env"}},
            "gate_sets": {"build": ["envdump"], "verify": ["envdump"], "setup": []}}
GIT_VARS = ("GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")
FORMS = "/merge\r\n/merge\n\u200b/merge"
QUICK_ACTION = re.compile("[\\s\u200b\u200c\u200d\u2060\ufeff]*/[A-Za-z]")


def holds_token(*values: object) -> bool:
    forms = [gitlab_fixture.SENTINEL, TOKEN_B64.rstrip("=")]
    return any(form in str(value) for value in values for form in forms)


def quick_lines(text: str) -> list[str]:
    """The lines of `text` GitLab would read as a quick action."""
    return [line for line in text.splitlines() if QUICK_ACTION.match(line)]


def assert_ready(served) -> None:
    [mr] = served.mrs
    assert mr["draft"] is False and mr["state"] == "opened"


@contextlib.contextmanager
def authed_remote(flow, monkeypatch):
    """Make `flow`'s real `origin` a smart-HTTP remote that answers 401 without the run's header (the git seam)."""
    if not _http_backend():
        pytest.skip("git http-backend is not installed")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    monkeypatch.delenv("GIT_ASKPASS", raising=False)
    with FakeAdo() as remote:
        url = remote.serve_git(flow.origin, auth=f"Basic {TOKEN_B64}")
        monkeypatch.setenv("AGENTFLOW_GITLAB_GIT_BASE", remote.url)
        run_git(flow.root, "remote", "set-url", "origin", url)
        run_git(flow.root, "config", "credential.helper", "")
        with pytest.raises(subprocess.CalledProcessError):
            run_git(flow.root, "ls-remote", "origin")  # without the header the remote refuses git
        yield


WATCHED = [gitlab_fixture.TOKEN_ENV, "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0"]


def watch_agent_env(monkeypatch) -> None:
    """Have the fake agent record each of `WATCHED` that is set in its environment."""
    monkeypatch.setenv("AGENTFLOW_FAKE_ENV", ",".join(["PATH", *WATCHED]))


def assert_no_token(flow, run, served, argvs: list[list[str]], *, token_files: list[Path]) -> None:
    """The token is in no file but `token_files`, and in no commit, argv, event, request, agent or gate environment."""
    state_root = Path(os.environ["XDG_STATE_HOME"])
    holders = [path for root in (state_root, flow.root, flow.origin) for path in root.rglob("*")
               if path.is_file() and holds_token(path.read_bytes().decode("utf-8", "replace"))]
    assert holders == token_files
    assert not holds_token(run_git(flow.origin, "log", "--all", "-p"))  # objects are compressed on disk
    assert any("PATH=" in text for text in state_files())  # the `env` gate ran and its log is among these files
    assert argvs and not holds_token(*argvs)
    events = run.events.read()
    assert events and not holds_token(json.dumps(events, default=str))
    requests = [(r["path"], r["query"], r["body"]) for r in served.requests]
    assert requests and not holds_token(*requests)

    calls = flow.calls()
    assert calls
    for call in calls:
        assert not holds_token(json.dumps(call, default=str))
        assert "PATH" in call["env"] and not set(WATCHED) & set(call["env"])
    logs = [path for path in state_root.rglob("envdump.log") if path.is_file()]
    assert logs
    for log in logs:
        names = {line.split("=", 1)[0] for line in log.read_text(encoding="utf-8", errors="replace").splitlines()}
        assert "PATH" in names and gitlab_fixture.TOKEN_ENV not in names
        assert not [name for name in names if name.startswith(GIT_VARS)]


@pytest.mark.parametrize("case", ["env", "file", "seam"])
def test_a_run_leaks_no_token(flow_repo, monkeypatch, served, case):
    watch_agent_env(monkeypatch)
    argvs: list[list[str]] = []
    if case == "file":
        with _recording(monkeypatch, argvs):
            run, status = gitlab_fixture.file_token_run(flow_repo, monkeypatch, served, patch=ENV_GATE)
    else:
        gitlab_fixture.setup(flow_repo, monkeypatch, served, patch=ENV_GATE)
        with authed_remote(flow_repo, monkeypatch) if case == "seam" else contextlib.nullcontext():
            with _recording(monkeypatch, argvs):
                run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert_ready(served)

    files = [gitlab_auth.token_file(integrations_run.gitlab_connection_for(flow_repo.root, flow_repo.cfg))]
    assert_no_token(flow_repo, run, served, argvs, token_files=files if case == "file" else [])


def test_a_run_calls_no_gh(flow_repo, monkeypatch, served):
    gitlab_fixture.setup(flow_repo, monkeypatch, served)
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    log = gitlab_fixture.gh_log(flow_repo)
    assert not log.exists(), log.read_text(encoding="utf-8")
    subprocess.run(["sh", "-c", "gh probe"], check=False)  # the recorder does record
    assert log.read_text(encoding="utf-8") == "gh probe\n"


def test_quick_actions_never_arrive(flow_repo, monkeypatch, served):
    assert quick_lines(FORMS) == FORMS.splitlines()  # the pattern sees all three forms
    gitlab_fixture.setup(flow_repo, monkeypatch, served)
    # No section of the body keeps a model's line breaks today, and the title is `<lane>: <module>`, so both renderers
    # are made to hand the forms to the forge as they are.
    render = feature_lane.render_pr_body
    monkeypatch.setattr(feature_lane, "render_pr_body", lambda *a, **kw: f"{render(*a, **kw)}\n{FORMS}\n")
    monkeypatch.setattr(feature_lane.FeatureLane, "_pr_title", lambda lane: "\u200b/merge")
    script(flow_repo)
    acts = json.loads(flow_repo.fake.script_path.read_text(encoding="utf-8"))
    for act in (acts["define/draft"][0], acts["plan/plan"][0]):
        act["result"]["summary"] = FORMS
    acts["plan/plan"][0]["write"] = {PLAN: f"# Plan: {FORMS}\n\n### Task 1: /merge\n\n**Depends on:** none\n\n"
                                           "- [ ] **Step 1: Do it**\n"}
    flow_repo.script(acts)
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions())
    status = go(flow_repo, run)
    while status == "awaiting_approval":
        approve(run, run.state["waiting"]["phase"], by="me")
        status = go(flow_repo, run)
    assert status == "done", run.state["waiting"]

    bodies = [r["body"] for r in served.requests if r["body"]]
    titles = [body["title"] for body in bodies if "title" in body]
    descriptions = [body["description"] for body in bodies if "description" in body]
    notes = [body["body"] for body in bodies if "body" in body]
    assert [line for text in (*titles, *descriptions, *notes) for line in quick_lines(text)] == []
    assert titles == ["Draft: \u200b\\/merge", "\u200b\\/merge"]
    assert descriptions and all(text.splitlines().count("\\/merge") == 2 for text in descriptions)
    assert all("\u200b\\/merge" in text for text in descriptions)


class Died(BaseException):
    """The runner's process ending where it stands."""


def test_a_crash_after_create_uses_the_same_mr(flow_repo, monkeypatch, served):
    gitlab_fixture.setup(flow_repo, monkeypatch, served)
    real = forge_gitlab.GitLabForge.create_draft_pr
    created: list[str] = []

    def dies_once(forge, *args, **kwargs):
        url = real(forge, *args, **kwargs)
        created.append(url)
        if len(created) == 1:
            raise Died
        return url

    monkeypatch.setattr(forge_gitlab.GitLabForge, "create_draft_pr", dies_once)
    runs: list = []
    with pytest.raises(Died):
        to_ship(flow_repo, on_start=runs.append)
    [run] = runs
    assert len(served.mrs) == 1 and not flow_repo.events(run, "pr_opened")
    assert go(flow_repo, run) == "done", run.state["waiting"]
    assert_ready(served)
    assert [e["url"] for e in flow_repo.events(run, "pr_opened")] == [MR_URL] and created == [MR_URL, MR_URL]
    posts = [r for r in served.requests if r["method"] == "POST" and r["path"].endswith("/merge_requests")]
    assert len(posts) == 2  # the second was refused and the draft taken over


def test_an_open_finding_is_filed(flow_repo, monkeypatch, served):
    gitlab_fixture.setup(flow_repo, monkeypatch, served, patch={"autonomy": {"residual_findings": "issue"}})
    queued: list[dict] = []
    run, status = to_ship(flow_repo, on_start=lambda run: queued.extend(queue(run, MEDIUM)))
    assert status == "done", run.refresh()["waiting"]
    assert_ready(served)
    [issue] = served.issues
    assert issue["title"] == finding_issues.title(queued[0])
    assert issue["labels"] == finding_issues.labels(queued[0])
    assert MEDIUM["text"] in issue["description"]
    url = f"https://gitlab.com/fabrikam/platform/api/-/issues/{issue['iid']}"
    [opened] = flow_repo.events(run, "finding_issue_opened")
    assert (opened["issue"], opened["url"], opened["link"]) == (issue["iid"], url, "none")
    assert not flow_repo.events(run, "finding_label_failed")

    sent = len(served.requests)  # a second pass owes nothing, so it files nothing
    assert flow_repo.executor(run).file_findings("ship/finish") == "done"
    assert len(served.requests) == sent and len(served.issues) == 1


@contextlib.contextmanager
def git_envs(monkeypatch, envs: list[dict]):
    """Record the environment of each `git` process started."""
    real = subprocess.Popen

    class Popen(real):
        def __init__(self, args, *rest, **kwargs) -> None:
            if not isinstance(args, (str, bytes, os.PathLike)) and Path(os.fsdecode(args[0])).name == "git":
                envs.append(dict(kwargs.get("env") or os.environ))
            super().__init__(args, *rest, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(subprocess, "Popen", Popen)
        yield


def headers(envs: list[dict]) -> list[str]:
    return [value for env in envs for name, value in env.items()
            if name.startswith("GIT_CONFIG_VALUE_") and value.startswith("Authorization:")]


def test_an_ssh_origin_needs_no_header(flow_repo, monkeypatch, served):
    gitlab_fixture.setup(flow_repo, monkeypatch, served, origin="git@gitlab.com:fabrikam/platform/api.git")
    envs: list[dict] = []
    with git_envs(monkeypatch, envs):
        run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert_ready(served)
    assert envs and headers(envs) == []
    assert [e["url"] for e in flow_repo.events(run, "pr_opened")] == [MR_URL]
    # the same recorder sees the header once `origin` is the HTTPS URL
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: "https://gitlab.com/fabrikam/platform/api.git")
    with git_envs(monkeypatch, envs):
        gitops.push(Path(run.state["worktree"]), run.state["branch"])
    assert headers(envs) == [f"Authorization: Basic {TOKEN_B64}"]


def test_a_neighbouring_group_is_never_called(flow_repo, monkeypatch, served):
    gitlab_fixture.setup(flow_repo, monkeypatch, served,
                         origin="https://gitlab.com/fabrikam-labs/platform/api.git")  # the connection is `fabrikam`
    reads: list = []
    monkeypatch.setattr(gitlab_auth, "token", reads.append)
    with pytest.raises(StartRefused) as refused:
        start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions())
    assert str(refused.value) == NO_GITLAB_CONNECTION_LINE["gitlab"]
    assert served.requests == [] and reads == []


def test_a_retro_opens_a_draft_mr(flow_repo, monkeypatch, served):
    gitlab_fixture.setup(flow_repo, monkeypatch, served)
    render = retro.pr_body
    monkeypatch.setattr(retro, "pr_body", lambda *a, **kw: f"{render(*a, **kw)}\n{FORMS}\n")
    a, b = _two_runs_failing(flow_repo, "unit")
    flow_repo.script({RETRO_KEY: [_retro_result(add=[_add(sources=[f"{a}#{SEQ}", f"{b}#{SEQ}"])])]})
    out = retro.run_retro(flow_repo.root, flow_repo.cfg, None, False, NOW)
    assert out.pr_url == MR_URL, out
    [mr] = served.mrs
    assert mr["draft"] is True and mr["title"].startswith("Draft: Lessons from 2 runs")
    assert quick_lines(mr["description"]) == []
    assert mr["description"].splitlines().count("\\/merge") == 2 and "\u200b\\/merge" in mr["description"]


def test_a_file_token_run(flow_repo, monkeypatch, served):
    run, status = gitlab_fixture.file_token_run(flow_repo, monkeypatch, served)
    assert status == "done", run.state["waiting"]
    assert_ready(served)
    assert served.requests and all(r["token"] for r in served.requests)
    assert not os.environ.get(gitlab_fixture.TOKEN_ENV)  # the file was the only source
