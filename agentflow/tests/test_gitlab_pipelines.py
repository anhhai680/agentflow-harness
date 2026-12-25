"""`gitlab_pipelines`: a merge request's pipeline read as checks, through the forge over `fake_gitlab` (issue-281,
C3, C4 and C12, Design §1-§4 and §8)."""

from __future__ import annotations

import urllib.error
import urllib.request

import pytest

from agentflow import forge, forge_gitlab, gitlab_auth, gitlab_http, integrations_run
from agentflow.forge import Check, ChecksNotReady, CommitChecks, HostError, ManualJob
from agentflow.tests import test_forge_gitlab as forge_tests
from agentflow.tests.fake_gitlab import FakeGitLab, job, state
from agentflow.tests.test_forge_gitlab import MRS, PROJECT, TOKEN_ENV

world = forge_tests.world  # a repository on each kind of GitLab, with a served fake

ROOT = "/api/v4/projects/fabrikam%2Fplatform%2Fapi"
PUSHED = "a" * 40  # the merge request's sha, without `head_of`
TARGET = "c" * 40
MERGED = "d" * 40  # a merged results commit
# The fake numbers from 101 as it is asked: the pipeline, then each job in order and, after a trigger job, its child.
PIPELINE = f"{ROOT}/pipelines/101"


def _project(world) -> str:
    return f"https://{world.host}/{PROJECT}"


def _planned(world, *states):
    """An open merge request whose pushed commit has this pipeline."""
    world.fake.plan(*states)
    world.create()


def _checks(world):
    return world.forge.checks(world.root, world.url())


def _checks_at(world, sha=PUSHED, url=None):
    return world.forge.checks_at(world.root, sha, url=world.url() if url is None else url)


def _paths(world) -> list[str]:
    return [one["path"] for one in world.fake.requests]


def _jobs_read(world) -> list[str]:
    return [path for path in _paths(world) if path.endswith(("/jobs", "/trigger_jobs", "/bridges"))]


# -- the fake server --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("door", ["play", "retry"])
def test_a_request_for_a_single_job_fails_the_block(door):
    with pytest.raises(AssertionError, match=f"jobs/5/{door}"):
        with FakeGitLab() as fake:
            request = urllib.request.Request(f"{fake.url}api/v4/projects/1/jobs/5/{door}", data=b"{}", method="POST")
            with pytest.raises(urllib.error.HTTPError):
                urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10)


def test_a_pipeline_of_the_fake_moves_and_is_retried(world):
    _planned(world, state(job("lint"), job("build", "running")), state(job("lint"), job("build", "failed")))
    project = _project(world)
    assert [(c.name, c.bucket, c.link) for c in _checks(world)] == [
        ("lint", "pass", f"{project}/-/jobs/102"), ("build", "pending", f"{project}/-/jobs/103")]
    world.fake.tick()
    world.fake.tick()  # the last moment stays
    assert [(c.bucket, c.link) for c in _checks(world)] == [
        ("pass", f"{project}/-/jobs/102"), ("fail", f"{project}/-/jobs/103")]

    world.fake.after_retry(state(job("lint"), job("build", "pending")))
    calls, url = world.forge._calls(world.root)
    assert url == project
    calls.retry(101)
    assert world.fake.retried == [101]
    assert [(one["path"], one["body"]) for one in world.sent("POST")][-1] == (f"{PIPELINE}/retry", {})
    lint, build = _checks(world)
    assert (lint.link, build.bucket) == (f"{project}/-/jobs/102", "pending")
    assert build.link != f"{project}/-/jobs/103"  # a retried job is a new one


def test_the_log_of_a_job_of_this_project(world):
    _planned(world, state(job("build", "failed", log="boom\n")))
    _checks(world)
    assert world.forge._calls(world.root)[0].trace(102) == ("boom\n", True)
    assert _paths(world)[-1] == f"{ROOT}/jobs/102/trace"


def test_a_new_head_gets_a_passing_job(world):
    world.fake.head_of = lambda branch: "b" * 40
    world.create()
    assert _checks(world) == [Check("test", "pass", f"{_project(world)}/-/jobs/102")]
    assert _checks_at(world, "b" * 40).unproven == ()


# -- checks -----------------------------------------------------------------------------------------------------------


def test_checks_of_a_tied_pipeline(world):
    outside = {**job("sonar"), "target_url": "https://sonar.example/report"}
    _planned(world, state(job("build"), job("deploy", child=state(job("inner"))), statuses=[outside]))
    project = _project(world)
    assert _checks(world) == [
        Check("build", "pass", f"{project}/-/jobs/102"),
        Check("deploy", "pass", f"{project}/-/pipelines/101#trigger-103"),
        Check("sonar", "pass", "https://sonar.example/report"),
    ]
    assert f"{ROOT}/repository/commits/{PUSHED}/statuses" in _paths(world)
    assert not [path for path in _paths(world) if path.endswith(PUSHED)]  # its own commit needs no parents
    assert f"{ROOT}/pipelines/104" not in _paths(world)  # a finished trigger's child is not read


def test_no_pipeline_and_no_status_is_none(world):
    world.create()
    assert _checks(world) is None
    assert f"{ROOT}/repository/commits/{PUSHED}/statuses" in _paths(world)
    assert not _jobs_read(world)


def test_statuses_without_a_pipeline_are_the_checks(world):
    _planned(world, state(statuses=[job("sonar", "failed")]))
    assert _checks(world) == [Check("sonar", "fail")]
    assert not _jobs_read(world)


def test_a_merged_results_pipeline_counts(world):
    _planned(world, state(job("build"), sha=MERGED, parents=(TARGET, PUSHED)))
    assert _checks(world) == [Check("build", "pass", f"{_project(world)}/-/jobs/102")]
    assert f"{ROOT}/repository/commits/{MERGED}" in _paths(world)


@pytest.mark.parametrize("parents", [[TARGET], [], None])  # None: the commit answers 404
def test_an_untied_pipeline_is_not_ready(world, parents):
    _planned(world, state(job("build"), sha=MERGED, parents=parents))
    with pytest.raises(ChecksNotReady, match="did not test the pushed commit a{12}$"):
        _checks(world)
    assert not _jobs_read(world)


def test_a_commit_that_cannot_be_read_is_no_verdict_on_the_pipeline(world):
    _planned(world, state(job("build"), sha=MERGED, parents=(PUSHED,)))
    world.fake.reply("GET", f"{ROOT}/repository/commits/{MERGED}", 500)
    with pytest.raises(HostError) as found:
        _checks(world)
    assert not isinstance(found.value, ChecksNotReady)
    assert not _jobs_read(world)


@pytest.mark.parametrize("statuses", [[], [job("sonar")]])
def test_a_skipped_pipeline_is_not_ready(world, statuses):
    _planned(world, state(status="skipped", statuses=statuses))
    with pytest.raises(ChecksNotReady) as found:
        _checks(world)
    assert str(found.value) == "GitLab's pipeline 101 was skipped and has no jobs"


def test_a_blocked_child_holds_its_trigger(world):
    child = state(job("approve", "manual"))
    _planned(world, state(job("deploy", "running", child=child)))
    assert _checks(world) == [Check(
        "deploy", "pending", f"{_project(world)}/-/pipelines/101#trigger-102",
        manual=(ManualJob(103, 104, "approve", True, "deploy"),), held=True,
    )]


def test_a_child_of_another_project_is_not_read(world):
    _planned(world, state(job("deploy", "running", child=state(job("approve", "manual")))))
    world.fake.reply("GET", f"{ROOT}/pipelines/103", 404)
    (deploy,) = _checks(world)
    assert (deploy.bucket, deploy.manual, deploy.held) == ("pending", (), False)
    assert f"{ROOT}/pipelines/103" in _paths(world)
    assert f"{ROOT}/pipelines/103/jobs" not in _paths(world)


def test_at_most_twenty_children_are_read(world):
    _planned(world, state(*[job(f"t{n}", "running", child=state(job("x", "running"))) for n in range(25)]))
    assert len(_checks(world)) == 25
    asked = [path for path in _paths(world) if path.startswith(f"{ROOT}/pipelines/")]
    assert len([path for path in asked if path.count("/") == ROOT.count("/") + 2]) == 20
    assert len([path for path in asked if path.endswith("/jobs") and path != f"{PIPELINE}/jobs"]) == 20


def test_an_older_gitlab_lists_trigger_jobs_as_bridges(world):
    _planned(world, state(job("build"), job("deploy", child={})))
    world.fake.reply("GET", f"{PIPELINE}/trigger_jobs", 404)
    assert [check.name for check in _checks(world)] == ["build", "deploy"]
    assert f"{PIPELINE}/bridges" in _paths(world)


def test_any_other_error_of_the_trigger_jobs_is_raised(world):
    _planned(world, state(job("build")))
    world.fake.reply("GET", f"{PIPELINE}/trigger_jobs", 500)
    with pytest.raises(HostError):
        _checks(world)
    assert f"{PIPELINE}/bridges" not in _paths(world)


def test_jobs_come_over_more_than_one_page(world):
    _planned(world, state(*[job(f"j{n}") for n in range(101)]))
    assert [check.name for check in _checks(world)] == [f"j{n}" for n in range(101)]
    pages = [one["query"] for one in world.fake.requests if one["path"] == f"{PIPELINE}/jobs"]
    assert pages == ["per_page=100&page=1", "per_page=100&page=2"]


def test_more_than_a_thousand_jobs_raise(world):
    _planned(world, state(*[job(f"j{n}") for n in range(1001)]))
    with pytest.raises(gitlab_http.GitLabError) as found:
        _checks(world)
    assert found.value.kind == "refused"


# Every request the reading makes: the commit's parents, both job lists, the statuses, the child and the child's jobs.
EVERYTHING = state(job("build"), job("deploy", "running", child=state(job("approve", "manual"))),
                   sha=MERGED, parents=(PUSHED,))
_HEAD = {"id": 101, "sha": MERGED, "status": "running"}
_JOB = {"id": 7, "name": "x", "status": "success"}


def _mr(**change: object) -> dict:
    return {"iid": 1, "sha": PUSHED, "head_pipeline": _HEAD, **change}


SHAPES = {
    "mr is a list": (f"{MRS}/1", [_mr()]),
    "mr is another": (f"{MRS}/1", _mr(iid=2)),
    "mr without a sha": (f"{MRS}/1", _mr(sha=None)),
    "mr with a short sha": (f"{MRS}/1", _mr(sha="abc")),
    "mr without head_pipeline": (f"{MRS}/1", {"iid": 1, "sha": PUSHED}),
    "head_pipeline is text": (f"{MRS}/1", _mr(head_pipeline="101")),
    "head_pipeline id is text": (f"{MRS}/1", _mr(head_pipeline={**_HEAD, "id": "../101"})),
    "head_pipeline without a sha": (f"{MRS}/1", _mr(head_pipeline={**_HEAD, "sha": "../x"})),
    "commit is a list": (f"{ROOT}/repository/commits/{MERGED}", [PUSHED]),
    "commit without parents": (f"{ROOT}/repository/commits/{MERGED}", {}),
    "parents are text": (f"{ROOT}/repository/commits/{MERGED}", {"parent_ids": PUSHED}),
    "a parent is no sha": (f"{ROOT}/repository/commits/{MERGED}", {"parent_ids": [PUSHED, 7]}),
    "jobs are an object": (f"{PIPELINE}/jobs", {}),
    "a job id is a boolean": (f"{PIPELINE}/jobs", [{**_JOB, "id": True}]),
    "a job without a name": (f"{PIPELINE}/jobs", [{"id": 7, "status": "success"}]),
    "a job without a status": (f"{PIPELINE}/jobs", [{"id": 7, "name": "x"}]),
    "a trigger without downstream": (f"{PIPELINE}/trigger_jobs", [_JOB]),
    "a child id is text": (f"{PIPELINE}/trigger_jobs", [{**_JOB, "downstream_pipeline": {"id": "../9"}}]),
    "a status name is empty": (f"{ROOT}/repository/commits/{PUSHED}/statuses", [{**_JOB, "name": "\x00"}]),
    "the child is a list": (f"{ROOT}/pipelines/104", []),
    "the child has another id": (f"{ROOT}/pipelines/104", {**_HEAD, "id": 101}),
    "a child's jobs are wrong": (f"{ROOT}/pipelines/104/jobs", [{"id": 7}]),
}


def test_the_reading_of_everything_succeeds(world):
    _planned(world, EVERYTHING)
    assert [check.name for check in _checks(world)] == ["build", "deploy"]
    assert {path for path, _ in SHAPES.values()} <= set(_paths(world))


@pytest.mark.parametrize("name", list(SHAPES))
def test_a_wrong_shape_raises(world, name):
    _planned(world, EVERYTHING)
    path, reply = SHAPES[name]
    world.fake.reply("GET", path, 200, reply)
    with pytest.raises(HostError) as found:
        _checks(world)
    assert not isinstance(found.value, ChecksNotReady)
    assert path in _paths(world)


def test_no_reply_leads_outside_the_project(world):
    elsewhere = "https://elsewhere.invalid/api/v4/projects/9/pipelines/1"
    _planned(world, EVERYTHING)
    world.fake.reply("GET", f"{MRS}/1", 200, _mr(web_url=elsewhere, head_pipeline={**_HEAD, "web_url": elsewhere,
                                                                                  "project_id": 9}))
    world.fake.reply("GET", f"{PIPELINE}/trigger_jobs", 200, [
        {**_JOB, "id": 103, "name": "deploy", "status": "running", "web_url": elsewhere,
         "downstream_pipeline": {"id": 999, "project_id": 9, "web_url": elsewhere}},
    ])
    before = len(world.fake.requests)
    assert [check.name for check in _checks(world)] == ["build", "deploy"]
    asked = _paths(world)[before:]
    assert f"{ROOT}/pipelines/999" in asked
    assert all(path.startswith(f"{ROOT}/") for path in asked), asked


# -- checks_at ----------------------------------------------------------------------------------------------------------


def _row(world, number: int, name: str, conclusion: str | None, status: str = "completed") -> dict:
    return {"id": number, "name": name, "status": status, "conclusion": conclusion, "app": "gitlab-ci",
            "url": f"{_project(world)}/-/jobs/{number}"}


@pytest.mark.parametrize("tie", [{}, {"sha": MERGED, "parents": (TARGET, PUSHED)}])
def test_checks_at_gives_a_row_per_job_and_trigger_job(world, tie):
    _planned(world, state(job("build"), job("test", "running"), job("deploy", "failed", child={}), **tie))
    assert _checks_at(world) == CommitChecks([
        _row(world, 102, "build", "success"),
        _row(world, 103, "test", None, "running"),
        {**_row(world, 104, "deploy", "failed"), "url": f"{_project(world)}/-/pipelines/101#trigger-104"},
    ], [])
    assert _checks_at(world, PUSHED.upper()).unproven == ()


def test_checks_at_asks_for_no_statuses_and_adds_no_pipeline_row(world):
    _planned(world, state(job("build"), status="failed", statuses=[job("sonar")]))
    assert _checks_at(world) == CommitChecks([_row(world, 102, "build", "success")], [])
    assert not [path for path in _paths(world) if path.endswith("/statuses")]


def test_checks_at_without_a_pipeline_has_no_rows(world):
    world.create()
    assert _checks_at(world) == CommitChecks([], [])
    assert _checks_at(world, TARGET) == CommitChecks([], [])
    assert not _jobs_read(world)


def test_checks_at_leaves_an_untied_pipeline_unproven(world):
    _planned(world, state(job("build"), sha=MERGED, parents=(TARGET,)))
    assert _checks_at(world) == CommitChecks([], [], ("pipeline 101",))
    assert not _jobs_read(world)


def test_checks_at_of_the_target_is_unproven_though_it_is_a_parent(world):
    _planned(world, state(job("build"), sha=MERGED, parents=(TARGET, PUSHED)))
    assert _checks_at(world, TARGET) == CommitChecks([], [], ("pipeline 101",))
    assert not _jobs_read(world)


@pytest.mark.parametrize("sha, url", [
    ("", None), ("abc", None), ("g" * 40, None), (None, None), (PUSHED, ""),
    (PUSHED, "https://elsewhere.invalid/x/-/merge_requests/1"),
])
def test_checks_at_requests_nothing_for_an_unusable_argument(world, sha, url):
    assert _checks_at(world, sha, url) == CommitChecks(None, None)
    assert not world.fake.requests and world.token_calls == 0


@pytest.mark.parametrize("path, status, body", [
    (f"{MRS}/1", 500, None),
    (f"{MRS}/1", 401, None),
    (f"{MRS}/1", 200, {"iid": 1}),
    (f"{ROOT}/repository/commits/{MERGED}", 500, None),
    (f"{PIPELINE}/jobs", 500, None),
    (f"{PIPELINE}/jobs", 200, [{}]),
    (f"{PIPELINE}/trigger_jobs", 403, None),
])
def test_checks_at_never_raises(world, path, status, body):
    _planned(world, state(job("build"), sha=MERGED, parents=(PUSHED,)))
    world.fake.reply("GET", path, status, body)
    assert _checks_at(world) == CommitChecks(None, None)
    assert path in _paths(world)


def test_checks_at_without_a_connection_or_a_token(world, monkeypatch):
    monkeypatch.delenv(TOKEN_ENV)
    gitlab_auth._CACHE.clear()
    assert _checks_at(world) == CommitChecks(None, None)
    world.origin = f"https://{world.host}/fabrikam-labs/platform/api.git"
    world.forge = forge_gitlab.forge_for(world.root, world.cfg)
    assert _checks_at(world, url=f"https://{world.host}/fabrikam-labs/platform/api/-/merge_requests/1") == CommitChecks(
        None, None)
    assert not world.fake.requests


# -- logs -------------------------------------------------------------------------------------------------------------

CUT = "(This log was cut: its end is missing.)"
NO_LOG = "(GitLab could not give this log: "


def _log(world, check):
    return world.forge.failed_log(world.root, check)


def _one_check(world, *states):
    _planned(world, *states)
    (check,) = _checks(world)
    return check


def _numbers(prefix: str, count: int) -> str:
    return "".join(f"{prefix}{n}\n" for n in range(count))


def test_a_job_log(world, monkeypatch):
    raw = "section_start:1700000000:build\r\x1b[0Kbuild\n\x1b[31mboom\x1b[0m\n"
    check = _one_check(world, state(job("build", "failed", log=raw)))
    assert _log(world, check) == "build\nboom\n"

    monkeypatch.setattr(gitlab_http, "TRACE_READ_MAX", 12)
    world.fake.reply("GET", f"{ROOT}/jobs/102/trace", 200, _numbers("line", 9).encode())
    assert _log(world, check) == f"{CUT}\nline0\nline1"


def test_a_cut_log_keeps_its_note_within_the_line_limit(world, monkeypatch):
    check = _one_check(world, state(job("build", "failed", log=_numbers("l", 9))))
    monkeypatch.setattr(gitlab_http, "TRACE_READ_MAX", 12)  # "l0\nl1\nl2\nl3\n"
    world.cfg.context.gate_output_lines = 3
    assert _log(world, check) == f"{CUT}\nl2\nl3"


def test_a_redirected_trace_gives_the_fixed_line(world):
    check = _one_check(world, state(job("build", "failed", log="boom\n")))
    target = f"{world.fake.url}storage/log"
    world.fake.reply("GET", f"{ROOT}/jobs/102/trace", 302, headers={"Location": target})
    assert _log(world, check) == (
        f"{NO_LOG}GitLab keeps this log in object storage, which agentflow does not read: "
        f"{_project(world)}/-/jobs/102)")
    assert "/storage/log" not in _paths(world)


# pipeline 101, the trigger job 102, its child 103, then the child's jobs from 104 as the child is read.
def _failed_trigger(world, *inner) -> Check:
    return _one_check(world, state(job("deploy", "failed", child=state(*inner))))


def test_a_child_pipelines_failed_logs(world):
    check = _failed_trigger(
        world, job("unit", "failed", log=_numbers("u", 20)), job("e2e", "failed", log=_numbers("e", 20)),
        job("flaky", "failed", allow=True, log="allowed\n"), job("lint", log="passed\n"))
    world.cfg.context.gate_output_lines = 10
    assert _log(world, check).splitlines() == [
        "## unit", "u16", "u17", "u18", "u19", "## e2e", "e16", "e17", "e18", "e19"]

    world.fake.reply("GET", f"{ROOT}/jobs/105/trace", 500)
    assert _log(world, check).splitlines() == [
        "## unit", "u16", "u17", "u18", "u19", "## e2e", f"{NO_LOG}GitLab reported a server error.)"]


def test_at_most_ten_child_jobs_give_a_log(world):
    check = _failed_trigger(world, *[job(f"j{n}", "failed", log="x\n") for n in range(12)])
    text = _log(world, check)
    assert [line for line in text.splitlines() if line.startswith("## ")] == [f"## j{n}" for n in range(10)]


@pytest.mark.parametrize("child", ["elsewhere", "none"])
def test_a_child_elsewhere_gives_a_link(world, child):
    check = _one_check(world, state(job("deploy", "failed", child=state(job("x", "failed")) if child != "none" else {})))
    world.fake.reply("GET", f"{ROOT}/pipelines/103", 404)
    before = len(world.fake.requests)
    assert _log(world, check) == (
        f"(agentflow reads no log of this child pipeline; see the pipeline: {_project(world)}/-/pipelines/101)")
    wanted = [f"{PIPELINE}/trigger_jobs"] + ([f"{ROOT}/pipelines/103"] if child == "elsewhere" else [])
    assert _paths(world)[before:] == wanted


def test_a_child_without_a_failed_job_gives_its_link(world):
    check = _failed_trigger(world, job("x", "canceled"))
    assert _log(world, check) == f"(No job of the child pipeline failed: {_project(world)}/-/pipelines/103)"


@pytest.mark.parametrize("errors, wanted", [
    ("jobs:x has unknown keys: y", "jobs:x has unknown keys: y"),
    (None, "(GitLab gives no reason for this pipeline's status.)"),
])
def test_the_pipeline_check_gives_the_yaml_error(world, errors, wanted):
    _planned(world, state(job("build"), status="failed", yaml_errors=errors))
    _, check = _checks(world)
    assert check.name == "pipeline"
    assert _log(world, check) == wanted


def test_failed_log_never_raises(world, monkeypatch):
    check = _one_check(world, state(job("build", "failed")))
    pipeline = Check("pipeline", "fail", f"{_project(world)}/-/pipelines/101")

    def line(found: Check) -> str:
        text = _log(world, found)
        assert text.startswith(NO_LOG) and text.endswith(")") and "\n" not in text
        assert forge_tests.SENTINEL not in text
        return text

    world.fake.reply("GET", f"{ROOT}/jobs/102/trace", 500)
    line(check)
    world.fake.reply("GET", f"{ROOT}/pipelines/101", 200, [])
    line(pipeline)
    world.fake.reply("GET", f"{ROOT}/pipelines/101/trigger_jobs", 401)
    line(Check("deploy", "fail", f"{_project(world)}/-/pipelines/101#trigger-103"))
    line(Check("sonar", "fail", "https://sonar.example/report"))
    monkeypatch.delenv(TOKEN_ENV)
    gitlab_auth._CACHE.clear()
    line(check)
    world.origin = f"https://{world.host}/fabrikam-labs/platform/api.git"  # no connection covers this group
    world.forge = forge_gitlab.forge_for(world.root, world.cfg)
    line(Check("build", "fail", f"https://{world.host}/fabrikam-labs/platform/api/-/jobs/102"))


def test_job_of_makes_no_request(world, monkeypatch):
    monkeypatch.delenv(TOKEN_ENV)
    monkeypatch.setattr(integrations_run, "gitlab_connection_for", lambda repo, cfg: pytest.fail("asked"))
    project = _project(world)
    found = {link: world.forge.job_of(Check("x", "fail", link)) for link in (
        f"{project}/-/jobs/7", f"{project}/-/pipelines/3#trigger-8", f"{project}/-/pipelines/3",
        f"{project}/-/jobs/{'1' * 5000}", f"https://{world.host}/other/project/-/jobs/7", "",
    )}
    assert list(found.values()) == ["7", "trigger-8", "pipeline-3", None, None, None]
    assert not world.fake.requests and world.token_calls == 0


# -- the retry --------------------------------------------------------------------------------------------------------

# The pipeline is 101, its jobs 102 and on, and a trigger job's child takes the number after the trigger.
TWO_AND_A_TRIGGER = state(job("a", "failed"), job("b", "failed"),
                          job("deploy", "failed", child=state(job("inner", "failed"))))  # trigger 104, child 105


def _failed(world, *states) -> list[Check]:
    _planned(world, *states)
    return [check for check in _checks(world) if check.bucket in ("fail", "cancel")]


def _rerun(world, checks, *seen):
    world.forge.rerun(world.root, checks, seen_manual=seen)


def _retry_posts(world) -> list[str]:
    return [one["path"] for one in world.sent("POST") if one["path"].endswith("/retry")]


def test_rerun_retries_each_pipeline_once_children_first(world):
    checks = _failed(world, TWO_AND_A_TRIGGER)
    before = len(world.fake.requests)
    _rerun(world, checks)
    assert world.fake.retried == [105, 101]
    asked = _paths(world)[before:]
    assert asked.index(f"{PIPELINE}/jobs") < asked.index(f"{ROOT}/pipelines/105/retry")


def test_rerun_reads_only_the_links(world):
    checks = [Check("x", "fail", check.link) for check in _failed(world, TWO_AND_A_TRIGGER)]
    _rerun(world, checks)
    assert world.fake.retried == [105, 101]


@pytest.mark.parametrize("status, word", [("failed", "failed"), ("canceled", "was cancelled")])
def test_a_seen_manual_job_that_failed_stops_the_retry(world, status, word):
    checks = _failed(world, state(job("deploy-review", status), job("build", "failed")))
    seen = ManualJob(101, 999, "deploy-review", True)  # 999: a retry by a person gave the job a new id
    with pytest.raises(forge.ManualJobFailed) as caught:
        _rerun(world, checks, seen)
    assert str(caught.value) == (f"The manual job `deploy-review` {word} after a person started it. Retrying the pipeline "
                                 "could start it again, so agentflow did not.")
    assert caught.value.job == seen and world.fake.retried == []


# 101; build 102, the trigger job `deploy` 103, its child 104.
BUILD_AND_DEPLOY = state(job("build", "failed"), job("deploy", "failed", child=state(job("deploy-review", "failed"))))


@pytest.mark.parametrize("seen, only_trigger", [
    (ManualJob(104, 999, "deploy-review", True, "deploy"), False),  # in the child
    (ManualJob(101, 999, "deploy", True), False),  # the trigger of a child that would be retried
    (ManualJob(101, 999, "deploy", True), True),  # the same, with the parent not retried
])
def test_a_seen_manual_job_around_a_child_stops_every_retry(world, seen, only_trigger):
    checks = _failed(world, BUILD_AND_DEPLOY)
    if only_trigger:
        checks = [check for check in checks if check.name == "deploy"]
    with pytest.raises(forge.ManualJobFailed) as caught:
        _rerun(world, checks, seen)
    assert caught.value.job == seen
    assert world.fake.retried == [] and not _retry_posts(world)


@pytest.mark.parametrize("retried", [("build", "deploy"), ("deploy",), ("build",)])  # ("build",): only the parent
@pytest.mark.parametrize("status, word", [("failed", "failed"), ("canceled", "was cancelled")])
def test_a_seen_manual_trigger_that_stays_manual_stops_every_retry(world, status, word, retried):
    checks = _failed(world, state(job("build", "failed"), job("deploy", "manual", child=state(job("inner", status)))))
    assert [check.name for check in checks] == ["build", "deploy"]  # the trigger reads as its child
    seen = ManualJob(101, 999, "deploy", True)
    with pytest.raises(forge.ManualJobFailed) as caught:
        _rerun(world, [check for check in checks if check.name in retried], seen)
    assert caught.value.job == seen and f"`deploy` {word} after" in str(caught.value)
    assert world.fake.retried == [] and not _retry_posts(world)


def test_a_seen_manual_job_that_does_not_fail_or_is_not_retried_lets_it_retry(world):
    checks = _failed(world, state(job("build", "failed"), job("deploy-review")))
    _rerun(world, checks, ManualJob(101, 103, "deploy-review", True), ManualJob(999, 998, "build", True))
    assert world.fake.retried == [101]


def test_a_failed_trigger_whose_child_is_elsewhere_retries_the_parent(world):
    checks = _failed(world, state(job("deploy", "failed", child=state(job("x", "failed")))))
    world.fake.reply("GET", f"{ROOT}/pipelines/103", 404)
    _rerun(world, checks)
    assert world.fake.retried == [101]


def test_rerun_with_nothing_to_retry_makes_no_request(world):
    project = _project(world)
    _rerun(world, [
        Check("pipeline", "fail", f"{project}/-/pipelines/101"), Check("sonar", "fail", "https://sonar.example/r"),
        Check("x", "fail"),
    ], ManualJob(101, 1, "x", True))
    assert not world.fake.requests and world.token_calls == 0


@pytest.mark.parametrize("reply", [
    {}, [], {"id": 103, "pipeline": {"id": 101}}, {"id": 102, "pipeline": None}, {"id": 102, "pipeline": {"id": "101"}},
])
def test_a_job_reply_of_a_wrong_shape_stops_the_retry(world, reply):
    checks = _failed(world, state(job("build", "failed")))
    world.fake.reply("GET", f"{ROOT}/jobs/102", 200, reply)
    with pytest.raises(HostError):
        _rerun(world, checks)
    assert world.fake.retried == [] and not _retry_posts(world)


def test_a_retry_that_fails_keeps_the_earlier_one_and_repeats_none(world):
    checks = _failed(world, TWO_AND_A_TRIGGER)
    world.fake.reply("POST", f"{PIPELINE}/retry", 500)
    with pytest.raises(HostError) as found:
        _rerun(world, checks)
    assert not isinstance(found.value, forge.ManualJobFailed)
    assert world.fake.retried == [105]
    assert _retry_posts(world) == [f"{ROOT}/pipelines/105/retry", f"{PIPELINE}/retry"]
