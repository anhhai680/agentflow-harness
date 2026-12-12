"""A whole `feature` run on Azure Repos, against `fake_ado` and the real `forge_azure` (issue-157, slice A3, tests of the
proposal's sections 5 to 8): the draft pull request, its description and the one thread that holds the full body,
the `ci` step watching the policy's build before it marks it ready, a thread that fails and the retry that finishes it, a GitHub-off machine, and a
`git_auth: pat` push to a remote that checks the header. Every test ends by proving the token reached no file, argv,
request body or agent environment."""

from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path

import pytest
from azure_fixture import setup
from conftest import run_git
from fake_ado import AZ_SENTINEL, AZ_SENTINEL2, REPO_ID, SENTINEL, FakeAdo, leaks
from test_ci import AT_FINISH, BIN, PIPE, go
from test_git_auth import _http_backend, _recording

from agentflow import ado_auth, feature_lane, pr_fit
from agentflow.agents import AZ_RUNNER_ONLY_DENY
from agentflow.hitl import approve
from agentflow.pipeline import RunOptions, start
from agentflow.run_control import retry

SPEC, PLAN = "docs/specs/SPEC-demo.md", "docs/plans/2026-10-29-demo.md"
THREADS = f"/contoso/Fabrikam/_apis/git/repositories/{REPO_ID}/pullrequests/1/threads"
PULL = f"/contoso/Fabrikam/_apis/git/repositories/{REPO_ID}/pullrequests/1"

# the `ci` step now watches the policy's build: it needs the minute it may take to appear and to settle
PATIENT = {"ci": {"appear_min": 1, "timeout_min": 1}}
WATCH_PIPE = {**PIPE, "ci": {**PIPE["ci"], **PATIENT["ci"]}}
WATCH_AT_FINISH = {**AT_FINISH, "ci": {**AT_FINISH["ci"], **PATIENT["ci"]}}


@pytest.fixture
def ado():
    with FakeAdo() as fake:
        yield fake


def head_of(flow):
    """The commit a new pull request's source is at: what the bare `origin` holds for the branch."""
    return lambda branch: run_git(flow.origin, "rev-parse", branch).strip()


def script(flow, acts: dict | None = None) -> None:
    flow.script({**(acts or {}),
        "define/draft": [{"write": {SPEC: "# Spec: `demo`\n\n**Status: approved** 2026-10-01\n\n"
                                          "## Open Questions\n\nNone for this module.\n"},
                          "result": {"status": "done", "summary": "drafted"}}],
        "plan/plan": [{"write": {PLAN: "# Plan: demo\n\n### Task 1: One\n\n**Depends on:** none\n\n"
                                       "- [ ] **Step 1: Do it**\n"},
                       "result": {"status": "done", "summary": "planned"}}],
    })


def to_ship(flow, acts: dict | None = None, on_start=None):
    """A feature run started and approved through `define` and `plan`: it stops at the first thing it cannot settle,
    or ends. Returns `(run, status)`. `acts` adds scripted steps (a CI fix session's); `on_start(run)` is called once
    the run exists, before it advances."""
    script(flow, acts)
    run = start(flow.cfg, flow.root, "feature", {"module": "demo"}, RunOptions())
    if on_start is not None:
        on_start(run)
    status = go(flow, run)
    while status == "awaiting_approval":
        approve(run, run.state["waiting"]["phase"], by="me")
        status = go(flow, run)
    return run, status


def state_files() -> list[str]:
    """The text of every file under the state dir (the runs, their worktrees' files, the workspaces), read leniently."""
    root = Path(os.environ["XDG_STATE_HOME"])
    return [path.read_bytes().decode("utf-8", "replace") for path in root.rglob("*") if path.is_file()]


def assert_no_leaks(flow, fake, *argvs) -> None:
    requests = [(item["path"], item["query"], item["body"]) for item in fake.requests]
    assert not leaks(*state_files()), "the token reached a file under the state dir"
    assert not leaks(*requests), "the token reached a request's path, query or body"
    assert not leaks(*flow.calls()), "the token reached the fake agent's argv or environment"
    assert not leaks(*argvs), "the token reached a subprocess's argv"


def only_pr(state) -> dict:
    assert list(state.prs) == [1]
    return state.prs[1]


def test_feature_run_opens_updates_and_readies_a_draft(flow_repo, ado, monkeypatch):
    setup(flow_repo, monkeypatch, ado, patch=WATCH_PIPE)
    state = ado.repos(head=head_of(flow_repo))
    state.add_policy()  # the branch policy whose build the `ci` step queues and watches
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    opened = flow_repo.events(run, "pr_opened")
    assert len(opened) == 1 and opened[0]["thread"] == "10"
    assert opened[0]["url"] == "https://dev.azure.com/contoso/Fabrikam/_git/repo/pullrequest/1"
    assert opened[0]["early"] is True  # the shipped workflow opens the draft after verify; `finish` then updates it
    [updated] = flow_repo.events(run, "pr_updated")
    assert updated["thread"] == "10" and updated["url"] == opened[0]["url"]
    assert not flow_repo.events(run, "ci_not_watched")  # the `ci` step watches the policy's build now
    assert flow_repo.events(run, "ci_watching") and flow_repo.events(run, "ci_queued")
    assert len(flow_repo.events(run, "pr_marked_ready")) == 1
    pull = only_pr(state)
    assert pull["isDraft"] is False and pull["status"] == "active"
    assert pull["sourceRefName"] == f"refs/heads/{run.state['branch']}"
    final = (run.dir / "pr.md").read_text(encoding="utf-8")  # the body `finish` and the `ci` refresh wrote last
    assert pr_fit.fit(final) == (final, False)
    assert pull["description"] == final
    assert "Plan: `docs/plans/2026-10-29-demo.md`" in pull["description"]
    assert pull["description"].startswith(f"Opened by agentflow run `{run.id}`")
    assert len(state.threads[1]) == 1
    runner = state.threads[1][0]
    assert runner["comments"][0]["content"] == final  # the thread holds the whole body, refreshed with the description
    assert str(runner["id"]) == opened[0]["thread"] and runner["status"] == "closed"
    posts = [r for r in ado.requests if r["method"] == "POST" and r["path"] == THREADS]
    patches = [r for r in ado.requests if r["method"] == "PATCH" and r["path"] == PULL]
    assert len(posts) == 1
    assert [json.loads(r["body"]).get("isDraft") for r in patches][-1] is False
    assert len(patches) >= 2  # the body refresh and the ready flag, one request each
    assert_no_leaks(flow_repo, ado)


def test_long_body_is_cut_and_full_in_the_thread(flow_repo, ado, monkeypatch):
    setup(flow_repo, monkeypatch, ado, patch=WATCH_PIPE)
    state = ado.repos(head=head_of(flow_repo))
    state.add_policy()  # the branch policy whose build the `ci` step queues and watches
    real = feature_lane.render_pr_body
    padding = "\n\n## Notes\n\n" + "".join(f"- note {n}: kéo dài mô tả 🚀 để vượt quá bốn nghìn ký tự\n" for n in range(120))

    def long_body(*args, **kwargs):
        return real(*args, **kwargs).rstrip("\n") + padding

    monkeypatch.setattr(feature_lane, "render_pr_body", long_body)
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    pull = only_pr(state)
    assert pr_fit.units(padding) > pr_fit.DESCRIPTION_MAX
    assert pull["description"].endswith(pr_fit.POINTER)
    assert pr_fit.units(pull["description"]) <= pr_fit.DESCRIPTION_MAX
    assert pull["isDraft"] is False
    [thread] = state.threads[1]
    full = thread["comments"][0]["content"]
    final = (run.dir / "pr.md").read_text(encoding="utf-8")
    assert full == final and pull["description"] == pr_fit.fit(final)[0]
    assert padding.strip() in full and full.startswith(f"Opened by agentflow run `{run.id}`")
    assert pr_fit.units(full) > pr_fit.DESCRIPTION_MAX
    # the fake answers 400 to a description over the limit, so a run that ended `done` never sent one
    assert_no_leaks(flow_repo, ado)


def test_thread_failure_stops_finish_and_the_retry_completes_once(flow_repo, ado, monkeypatch):
    setup(flow_repo, monkeypatch, ado, patch=WATCH_AT_FINISH)  # no early draft: the thread must fail inside `finish`
    state = ado.repos(head=head_of(flow_repo))
    state.add_policy()  # the branch policy whose build the `ci` step queues and watches
    ado.once("POST", THREADS, 500)
    run, status = to_ship(flow_repo)
    assert status == "waiting_human"
    waiting = run.state["waiting"]
    assert waiting["kind"] == "blocked" and "Could not push" in waiting["summary"]
    assert "or open the pull request" in waiting["summary"]
    assert flow_repo.events(run, "pr_opened") == []
    assert list(state.prs) == [1] and not state.threads.get(1)
    retry(run, "ship/finish", "me")
    assert go(flow_repo, run) == "done", run.state["waiting"]
    pull = only_pr(state)
    assert pull["isDraft"] is False
    assert len(state.threads[1]) == 1
    assert len(flow_repo.events(run, "pr_opened")) == 1
    assert_no_leaks(flow_repo, ado)


def test_github_off_full_lane(flow_repo, ado, monkeypatch, tmp_path):
    log = tmp_path / "gh.jsonl"
    log.touch()
    monkeypatch.setenv("PATH", f"{BIN}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_LOG", str(log))
    setup(flow_repo, monkeypatch, ado, github=False, patch=WATCH_PIPE)
    state = ado.repos(head=head_of(flow_repo))
    state.add_policy()  # the branch policy whose build the `ci` step queues and watches
    for name in ("agentflow.forge_github", "agentflow.tracker_github"):
        monkeypatch.delitem(sys.modules, name, raising=False)
        monkeypatch.delattr(sys.modules["agentflow"], name.rpartition(".")[2], raising=False)
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert only_pr(state)["isDraft"] is False
    assert "agentflow.forge_github" not in sys.modules and "agentflow.tracker_github" not in sys.modules
    assert log.read_text(encoding="utf-8") == ""
    assert_no_leaks(flow_repo, ado)


@pytest.mark.skipif(not _http_backend(), reason="git http-backend is not installed")
def test_git_auth_pat_run(flow_repo, ado, monkeypatch, tmp_path):
    header = "Basic " + base64.b64encode(f":{SENTINEL}".encode()).decode("ascii")
    remote = ado.serve_git(flow_repo.origin, auth=header)
    setup(flow_repo, monkeypatch, ado, git_auth="pat",
          patch={**WATCH_PIPE, "gates": {"envprint": {"run": "env"}},
                 "gate_sets": {**PIPE["gate_sets"], "build": ["ok", "envprint"]}})
    state = ado.repos(head=head_of(flow_repo))
    state.add_policy()  # the branch policy whose build the `ci` step queues and watches
    run_git(flow_repo.root, "remote", "set-url", "origin", remote)
    run_git(flow_repo.root, "config", "credential.helper", "")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    monkeypatch.setenv("AGENTFLOW_FAKE_ENV", "GIT_CONFIG_COUNT,GIT_CONFIG_KEY_0,GIT_CONFIG_VALUE_0")
    argvs: list[list[str]] = []
    with _recording(monkeypatch, argvs):
        run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert run_git(flow_repo.origin, "rev-parse", run.state["branch"]).strip() == run_git(
        Path(run.state["worktree"]), "rev-parse", "HEAD").strip()
    assert only_pr(state)["isDraft"] is False
    for call in flow_repo.calls():
        assert not [name for name in call["env"] if name.startswith("GIT_CONFIG_")]
    logs = list((run.dir / "gates").rglob("envprint.log"))
    assert logs
    for path in logs:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        assert any(line.startswith("PATH=") for line in lines)  # `env` ran: the log is the gate's whole environment
        assert not [line for line in lines if line.startswith("GIT_CONFIG_")]
    assert [r for r in ado.requests if r["path"].startswith("/contoso/Fabrikam/_git/repo/")]
    assert_no_leaks(flow_repo, ado, *argvs)


# ------------------------------------------------------------------------------------ token: az_cli (issue-163, A9)


def az_reply(token: str, expires_on: int) -> dict:
    return {"reply": {"accessToken": token, "tokenType": "Bearer", "expires_on": expires_on}}


def az_leaks(az, flow, fake, *argvs) -> None:
    """The leak check of an `az_cli` run: A3's (both Entra sentinels now), then what the fake `az` was asked."""
    assert_no_leaks(flow, fake, *argvs)
    assert not leaks(az.calls()), "an Entra token reached the fake az's log"
    integrations_log = Path(os.environ["XDG_STATE_HOME"]).rglob("integrations.log")
    assert not leaks(*[p.read_bytes().decode("utf-8", "replace") for p in integrations_log])


def deny_lists(flow, since: int = 0) -> list[list[str]]:
    lists = []
    for call in flow.calls()[since:]:
        argv = call["argv"]
        if "--settings" in argv:
            lists.append(json.loads(argv[argv.index("--settings") + 1])["permissions"]["deny"])
    return lists


def test_feature_run_with_az_cli(flow_repo, ado, monkeypatch):
    setup(flow_repo, monkeypatch, ado, patch=WATCH_PIPE)  # the PAT run, for the events to compare
    ado.repos(head=head_of(flow_repo)).add_policy()
    pat_run, pat_status = to_ship(flow_repo)
    assert pat_status == "done", pat_run.state["waiting"]
    pat_events = [e["type"] for e in pat_run.events.read()]

    az = setup(flow_repo, monkeypatch, ado, patch=WATCH_PIPE, token="az_cli")
    ado.repos(head=head_of(flow_repo)).add_policy()
    before, calls_before = len(ado.requests), len(flow_repo.calls())
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert [e["type"] for e in run.events.read()] == pat_events
    sent = ado.requests[before:]
    assert sent and all(r["headers"].get("authorization") == f"Bearer {AZ_SENTINEL}" for r in sent)
    assert [c for c in az.calls() if "get-access-token" in c["argv"]]
    lists = deny_lists(flow_repo, calls_before)
    assert lists and all(set(AZ_RUNNER_ONLY_DENY) <= set(deny) for deny in lists)
    az_leaks(az, flow_repo, ado)


@pytest.mark.skipif(not _http_backend(), reason="git http-backend is not installed")
def test_git_auth_pat_run_with_az_cli(flow_repo, ado, monkeypatch, tmp_path):
    remote = ado.serve_git(flow_repo.origin, auth=f"Bearer {AZ_SENTINEL}")
    az = setup(flow_repo, monkeypatch, ado, git_auth="pat", token="az_cli",
               patch={**WATCH_PIPE, "gates": {"envprint": {"run": "env"}},
                      "gate_sets": {**PIPE["gate_sets"], "build": ["ok", "envprint"]}})
    state = ado.repos(head=head_of(flow_repo))
    state.add_policy()
    run_git(flow_repo.root, "remote", "set-url", "origin", remote)
    run_git(flow_repo.root, "config", "credential.helper", "")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    monkeypatch.setenv("AGENTFLOW_FAKE_ENV", "GIT_CONFIG_COUNT,GIT_CONFIG_KEY_0,GIT_CONFIG_VALUE_0")
    argvs: list[list[str]] = []
    with _recording(monkeypatch, argvs):
        run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert run_git(flow_repo.origin, "rev-parse", run.state["branch"]).strip() == run_git(
        Path(run.state["worktree"]), "rev-parse", "HEAD").strip()  # the push landed: git sent the Bearer
    assert only_pr(state)["isDraft"] is False
    for call in flow_repo.calls():
        assert not [name for name in call["env"] if name.startswith("GIT_CONFIG_")]
    logs = list((run.dir / "gates").rglob("envprint.log"))
    assert logs
    for path in logs:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        assert any(line.startswith("PATH=") for line in lines)
        assert not [line for line in lines if line.startswith("GIT_CONFIG_")]
    git_requests = [r for r in ado.requests if r["path"].startswith("/contoso/Fabrikam/_git/repo/")]
    assert git_requests and {r["headers"].get("authorization") for r in git_requests} == {f"Bearer {AZ_SENTINEL}"}
    az_leaks(az, flow_repo, ado, *argvs)


def approve_through(flow, run, status: str, after: dict | None = None) -> str:
    """Approve each phase the run waits at; `after[phase]()` runs once that phase is approved, before the run goes on."""
    while status == "awaiting_approval":
        phase = run.state["waiting"]["phase"]
        approve(run, phase, by="me")
        if after and phase in after:
            after[phase]()
        status = go(flow, run)
    return status


def test_a_run_spanning_the_expiry_fetches_again(flow_repo, ado, monkeypatch):
    az = setup(flow_repo, monkeypatch, ado, patch=WATCH_PIPE, token="az_cli")
    start_at = az.now
    az.script([az_reply(AZ_SENTINEL, int(start_at) + 3600), az_reply(AZ_SENTINEL2, int(start_at) + 7200)])
    ado.repos(head=head_of(flow_repo)).add_policy()
    ado.require_auth(f"Bearer {AZ_SENTINEL}")

    def expire() -> None:
        az.at(start_at + 3600 - 300)  # the kept token is stale from 5 minutes before its `expires_on`
        ado.require_auth(f"Bearer {AZ_SENTINEL2}")

    script(flow_repo)
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions())
    status = approve_through(flow_repo, run, go(flow_repo, run), after={"define": expire})
    assert status == "done", run.state["waiting"]
    fetches = [c for c in az.calls() if "get-access-token" in c["argv"]]
    assert len(fetches) >= 2
    auths = [r["headers"].get("authorization") for r in ado.requests]
    assert auths[0] == f"Bearer {AZ_SENTINEL}" and auths[-1] == f"Bearer {AZ_SENTINEL2}"
    assert set(auths) == {f"Bearer {AZ_SENTINEL}", f"Bearer {AZ_SENTINEL2}"}
    az_leaks(az, flow_repo, ado)


def test_signed_out_mid_run_stops_blocked_with_az_login(flow_repo, ado, monkeypatch):
    az = setup(flow_repo, monkeypatch, ado, patch=WATCH_AT_FINISH, token="az_cli")  # no early draft: the sign-in is read in `finish`
    state = ado.repos(head=head_of(flow_repo))
    state.add_policy()
    good = [az_reply(AZ_SENTINEL, int(az.now) + 3600)]

    def sign_out() -> None:
        az.script([{"exit": 1, "stderr": "ERROR: Please run 'az login' to setup account."}])
        ado_auth._KEPT.clear()

    script(flow_repo)
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions())
    status = approve_through(flow_repo, run, go(flow_repo, run), after={"plan": sign_out})
    assert status == "waiting_human"
    waiting = run.state["waiting"]
    assert waiting["kind"] == "blocked" and "the Azure CLI sign-in" in waiting["summary"]
    assert "`az login`" in waiting["summary"]  # the stop says what to do (the fix of the `az_failed` error)
    assert not leaks(waiting["summary"])
    assert flow_repo.events(run, "pr_opened") == []
    az.script(good)
    retry(run, "ship/finish", "me")
    assert go(flow_repo, run) == "done", run.state["waiting"]
    assert only_pr(state)["isDraft"] is False
    az_leaks(az, flow_repo, ado)
