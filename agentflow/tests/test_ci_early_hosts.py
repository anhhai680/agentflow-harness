"""The early CI fix on every host (issue-337): the same two decisions of the `ci` step, once per forge, each on its own
stand-in. A session reads a log without terminal codes, and a log nobody can read is recorded."""

from __future__ import annotations

import time
from collections.abc import Callable
from types import SimpleNamespace

import azure_fixture
import gitlab_fixture
import pytest
import test_ci
import test_ghe_run
from fake_ado import BUILD_FIRST, FakeAdo
from fake_gitlab import FakeGitLab, job, state
from test_azure_repos_run import WATCH_AT_FINISH, head_of, to_ship
from test_ci import FIX, LINK, PASS, change
from test_git_auth_ghe import write_ghe_user

from agentflow import ci_lane

gh = test_ci.gh  # the fake `gh` of the `ci` step's tests
_clean_env = test_ghe_run._clean_env  # no token or host of the machine, and no cached one

COLOURED = "\x1b[31mboom\x1b[0m at line 7\x01"
POLLS = 4  # the polls that see the failed check beside a running one, when its log can't be read
GHE = "github.contoso.com"
GITLAB_CI = {"ci": {"poll_s": 30, "appear_min": 2, "timeout_min": 30, "early_pr_after": ""}}


def github(flow, monkeypatch, gh, log: str | None, link: str = LINK) -> None:
    def checks(unit: str, e2e: str) -> dict:
        return {"checks": [{"name": name, "state": bucket.upper(), "bucket": bucket, "link": link}
                           for name, bucket in (("unit", unit), ("e2e", e2e))]}

    monkeypatch.setenv("FAKE_GH_FAIL_ON", "run view")  # `gh` refuses while the workflow run is still going
    if log is not None:
        monkeypatch.setenv("FAKE_GH_JOB_LOG", log)
    running = [checks("fail", "pending")] * (POLLS if log is None else 2)  # 2: the watch, then before the push
    gh.play(*running, *([checks("fail", "pass")] if log is None else []), PASS)


@pytest.fixture(params=["github", "github_enterprise", "azure_repos", "gitlab", "gitlab_enterprise"])
def host(request, flow_repo, monkeypatch, tmp_path) -> Callable[[str | None], None]:
    """Makes `flow_repo` a repository of the host whose check `unit` failed with `log` (None: it can't be read) while
    `e2e` runs. With no log, `e2e` passes after `POLLS` polls; the fix's commit passes everything."""
    kind = request.param

    def on_github(log: str | None) -> None:
        fake = request.getfixturevalue("gh")
        if kind == "github":
            flow_repo.configure(WATCH_AT_FINISH, autopilot=True)
            github(flow_repo, monkeypatch, fake, log)
            return
        write_ghe_user(hostname=GHE)
        test_ghe_run.world(flow_repo, fake, monkeypatch, tmp_path, GHE, f"https://{GHE}/fabrikam/app.git",
                           WATCH_AT_FINISH)
        github(flow_repo, monkeypatch, fake, log, f"https://{GHE}/fabrikam/app/actions/runs/11/job/22")

    def on_azure(log: str | None) -> None:
        ado = request.getfixturevalue("ado")
        azure_fixture.setup(flow_repo, monkeypatch, ado, patch=WATCH_AT_FINISH)
        repos = ado.repos(head=head_of(flow_repo))
        repos.add_policy("unit", results=("failed", "succeeded"))
        repos.post_status(1, "", "e2e", "pending")
        if log is not None:  # else the build has no timeline
            repos.timeline(BUILD_FIRST, [{"type": "Task", "result": "failed", "name": "build",
                                          "log": {"id": 11, "lineCount": 1}}])
            repos.log(BUILD_FIRST, 11, [log])
        seen = []

        def sleep(_seconds: float) -> None:
            """`e2e` ends once the failed build was seen beside it at `POLLS` polls, or the fix's build started."""
            if repos.builds.get(BUILD_FIRST, {}).get("status") == "completed":
                seen.append(True)
            if len(seen) > POLLS or len(repos.builds) > 1:
                repos.statuses[1][0]["state"] = "succeeded"

        monkeypatch.setattr(ci_lane, "time", SimpleNamespace(monotonic=time.monotonic, time=time.time, sleep=sleep))

    def on_gitlab(log: str | None) -> None:
        served = request.getfixturevalue("served")
        gitlab_fixture.setup(flow_repo, monkeypatch, served, kind=kind, patch=GITLAB_CI)
        gitlab_fixture.clock(monkeypatch, served)
        failed = job("unit", "failed", log=log or "")  # GitLab's stand-in for no log: a blank one
        running = state(failed, job("e2e", "running"))
        served.plan(*[running] * (POLLS + 1), state(failed, job("e2e")))  # `finish` reads the first moment

    return {"azure_repos": on_azure, "gitlab": on_gitlab, "gitlab_enterprise": on_gitlab}.get(kind, on_github)


@pytest.fixture
def ado():
    with FakeAdo() as fake:
        yield fake


@pytest.fixture
def served():
    with FakeGitLab() as fake:
        yield fake


def test_a_coloured_log_reaches_an_early_session_cleaned(flow_repo, host):
    host(COLOURED)
    run, status = to_ship(flow_repo, {FIX: [change()]})
    assert status == "done", run.state["waiting"]
    [handed] = flow_repo.events(run, "ci_handed")
    assert (handed["names"], handed["early"]) == (["unit"], True)
    [kept] = run.gate_log_dir("ship/ci").glob("ci-*.log")
    [session] = [c for c in flow_repo.calls() if c["step"] == FIX]
    for text in (kept.read_text(encoding="utf-8"), "\n".join(session["argv"])):
        assert "boom at line 7" in text
        assert not [c for c in text if c not in "\t\n" and (c < " " or "\x7f" <= c <= "\x9f")]
    assert not flow_repo.events(run, "ci_early_blocked")


def test_a_log_unreadable_at_two_polls_is_recorded_once(flow_repo, host):
    host(None)
    run, status = to_ship(flow_repo, {FIX: [change()]})
    assert status == "done", run.state["waiting"]
    [blocked] = flow_repo.events(run, "ci_early_blocked")
    [handed] = flow_repo.events(run, "ci_handed")
    assert (blocked["key"], blocked["names"], blocked["sha"]) == ("ship/ci", ["unit"], handed["head"])
    assert blocked["seq"] < handed["seq"] and handed["early"] is False
