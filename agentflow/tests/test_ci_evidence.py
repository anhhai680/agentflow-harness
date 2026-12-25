"""`ci_evidence.judge`: the CI checks of one commit, judged against the names a pack requires."""
from __future__ import annotations

import pytest

from agentflow.ci_evidence import ci_paths_changed, effective_ci_paths, judge


def test_effective_ci_paths_azure_floor():
    assert effective_ci_paths(["ci/**"], "azure_repos") == [
        ".github/workflows/**", "azure-pipelines*.yml", ".azure-pipelines/**", ".azuredevops/**", "ci/**"]
    # a pack that repeats a floor path gets it once, in its floor position
    assert effective_ci_paths(["ci/**", ".azuredevops/**", ".github/workflows/**"], "azure_repos") == [
        ".github/workflows/**", "azure-pipelines*.yml", ".azure-pipelines/**", ".azuredevops/**", "ci/**"]
    assert effective_ci_paths(None, "azure_repos")[-3:] == ["azure-pipelines*.yml", ".azure-pipelines/**", ".azuredevops/**"]


@pytest.mark.parametrize("host", ["", "github", "bitbucket"])
def test_effective_ci_paths_other_hosts_unchanged(host):
    assert effective_ci_paths(["ci/**"], host) == effective_ci_paths(["ci/**"]) == [".github/workflows/**", "ci/**"]
    assert effective_ci_paths(None, host) == [".github/workflows/**"]


@pytest.mark.parametrize("host", ["gitlab", "gitlab_enterprise"])
def test_effective_ci_paths_gitlab_floor(host):
    floor = [".github/workflows/**", ".gitlab-ci*.yml", ".gitlab-ci/**", ".gitlab/ci/**"]
    assert effective_ci_paths(["ci/**"], host) == [*floor, "ci/**"]
    assert effective_ci_paths(["ci/**", ".gitlab/ci/**"], host) == [*floor, "ci/**"]
    assert effective_ci_paths(None, host) == effective_ci_paths([], host) == floor


def test_the_gitlab_floor_matches():
    inside = [".gitlab-ci.yml", ".gitlab-ci-extra.yml", ".gitlab-ci/a/b.yml", ".gitlab/ci/test.yml"]
    outside = ["docs/.gitlab-ci.yml", ".gitlab/CODEOWNERS", "src/.gitlab/ci/x.yml"]
    assert ci_paths_changed([*inside, *outside], effective_ci_paths(None, "gitlab")) == inside


def run(name, app="github-actions", status="completed", conclusion="success", id=1, url=""):
    return {"id": id, "name": name, "app": app, "status": status, "conclusion": conclusion, "url": url}


def test_success_is_met():
    j = judge([run("tests")], [], ["tests"])
    assert j.state == "met"
    assert j.counted[0].as_event() == {"name": "tests", "conclusion": "success", "app": "github-actions", "url": ""}
    assert j.failed == () and j.missing == ()


def test_rerun_pass_on_same_app_counts():
    j = judge([run("tests", conclusion="failure", id=1), run("tests", id=2)], [], ["tests"])
    assert j.state == "met"


def test_latest_run_wins_whatever_the_order():
    j = judge([run("tests", id=2), run("tests", conclusion="failure", id=1)], [], ["tests"])
    assert j.state == "met"


def test_other_app_failure_blocks():
    j = judge([run("tests"), run("tests", app="other-app", conclusion="failure", id=2)], [], ["tests"])
    assert j.state == "failed"
    assert j.failed == ("tests",)


@pytest.mark.parametrize("c", ["neutral", "skipped", "cancelled", "timed_out", "action_required", "stale", "failure"])
def test_non_success_blocks(c):
    assert judge([run("tests", conclusion=c)], [], ["tests"]).state == "failed"


def test_rerun_in_progress_is_pending():
    j = judge([run("tests", id=1), run("tests", status="in_progress", conclusion=None, id=2)], [], ["tests"])
    assert j.state == "pending"


def test_queued_is_pending():
    assert judge([run("tests", status="queued", conclusion=None)], [], ["tests"]).state == "pending"


def test_failure_outranks_pending():
    j = judge([run("tests", conclusion="failure"), run("lint", status="in_progress", conclusion=None)], [],
              ["tests", "lint"])
    assert j.state == "failed" and j.failed == ("tests",)


def test_pending_outranks_missing():
    j = judge([run("lint", status="queued", conclusion=None)], [], ["tests", "lint"])
    assert j.state == "pending"


def test_missing_name():
    j = judge([run("lint")], [], ["tests"])
    assert j.state == "missing"
    assert j.missing == ("tests",)
    assert j.counted == ()  # a check no pack named is not counted


def test_every_name_must_be_met():
    j = judge([run("lint"), run("tests")], [], ["tests", "lint"])
    assert j.state == "met"
    assert [c.name for c in j.counted] == ["tests", "lint"]  # in the order the pack named them


def test_status_success_counts_as_app_status():
    j = judge([], [{"context": "tests", "state": "success", "url": "u", "id": 1}], ["tests"])
    assert j.state == "met"
    assert j.counted[0].as_event() == {"name": "tests", "conclusion": "success", "app": "status", "url": "u"}


def test_status_pending_waits_and_failure_blocks():
    assert judge([], [{"context": "tests", "state": "pending", "id": 1}], ["tests"]).state == "pending"
    assert judge([], [{"context": "tests", "state": "failure", "id": 1}], ["tests"]).state == "failed"
    assert judge([], [{"context": "tests", "state": "error", "id": 1}], ["tests"]).state == "failed"


def test_latest_status_per_context_counts():
    statuses = [{"context": "tests", "state": "failure", "id": 1}, {"context": "tests", "state": "success", "id": 2}]
    assert judge([], statuses, ["tests"]).state == "met"


def test_a_check_run_and_a_status_of_one_name_are_both_needed_green():
    j = judge([run("tests")], [{"context": "tests", "state": "failure", "id": 1}], ["tests"])
    assert j.state == "failed"


def test_malformed_input_never_raises():
    assert judge("x", 3, ["tests"]).state != "met"
    assert judge([1, {"name": None}], [None], ["tests"]).state != "met"
    assert judge([{"name": "tests", "id": "7", "status": 5, "conclusion": [], "app": 1}], [{"context": 4}],
                 ["tests"]).state != "met"


def test_fields_are_cut_and_cleaned():
    j = judge([run("tests", url="http://x/\x1b[31m" + "u" * 300, app="a\nb")], [], ["tests"])
    event = j.counted[0].as_event()
    assert len(event["url"]) <= 200 and "\x1b" not in event["url"]
    assert event["app"] == "ab"


def test_unreadable_checks_are_pending():
    assert judge(None, [], ["tests"]).state == "pending"


def test_unreadable_statuses_are_pending():
    assert judge([run("tests")], None, ["tests"]).state == "pending"


def test_unreadable_does_not_hide_a_failure():
    assert judge([run("tests", conclusion="failure")], None, ["tests"]).state == "failed"
