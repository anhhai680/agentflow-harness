"""`gitlab_checks`: the merge-state words of one merge request reply (issue-280, C3 and Design §3)."""

from __future__ import annotations

import pytest

from agentflow import gitlab_checks

DIRTY = ("CONFLICTING", "DIRTY")
UNKNOWN = ("UNKNOWN", "UNKNOWN")
BLOCKING = ("not_approved", "discussions_not_resolved", "requested_changes", "merge_request_blocked",
            "status_checks_must_pass", "commits_status", "jira_association_missing", "merge_time",
            "security_policy_pipeline_check", "security_policy_violations", "locked_paths", "locked_lfs_files",
            "title_regex")
UNSETTLED = ("checking", "unchecked", "preparing", "approvals_syncing", "not_open")
TABLE = [
    ("conflict", DIRTY),
    ("mergeable", ("MERGEABLE", "CLEAN")),
    ("need_rebase", ("MERGEABLE", "BEHIND")),
    ("draft_status", ("MERGEABLE", "DRAFT")),
    ("ci_still_running", ("MERGEABLE", "PENDING")),
    ("ci_must_pass", ("MERGEABLE", "BLOCKED")),
    *[(status, ("MERGEABLE", "BLOCKED")) for status in BLOCKING],
    *[(status, UNKNOWN) for status in UNSETTLED],
]
PIPELINE = [
    *[(status, "PENDING") for status in ("created", "waiting_for_resource", "preparing", "pending", "running",
                                         "scheduled")],
    ("failed", "FAILING"),
    *[(status, "BLOCKED") for status in ("success", "canceled", "skipped", "manual", "new-word", "", None, 3, [], {})],
]
JUNK = [{}, None, 7, [], ["mergeable"], {"status": "failed"}, "a-status-gitlab-adds-later", "MERGEABLE"]


@pytest.mark.parametrize("status, wanted", TABLE)
def test_every_row_of_the_table(status, wanted):
    assert gitlab_checks.merge_state({"detailed_merge_status": status, "has_conflicts": False}) == wanted


@pytest.mark.parametrize("status, wanted", PIPELINE)
def test_ci_must_pass_reads_the_head_pipeline(status, wanted):
    mr = {"detailed_merge_status": "ci_must_pass", "head_pipeline": {"status": status}}
    assert gitlab_checks.merge_state(mr) == ("MERGEABLE", wanted)


@pytest.mark.parametrize("pipeline", [None, {}, [], 7, "failed"])
def test_ci_must_pass_without_a_usable_pipeline_is_blocked(pipeline):
    mr = {"detailed_merge_status": "ci_must_pass", "head_pipeline": pipeline}
    assert gitlab_checks.merge_state(mr) == ("MERGEABLE", "BLOCKED")


@pytest.mark.parametrize("status", [status for status, _ in TABLE] + [None, 7, "a-status-gitlab-adds-later"])
def test_a_conflict_beats_every_status(status):
    assert gitlab_checks.merge_state({"has_conflicts": True, "detailed_merge_status": status}) == DIRTY


@pytest.mark.parametrize("flag", [None, 1, "true", [True], {}])
def test_only_true_is_a_conflict(flag):
    mr = {"has_conflicts": flag, "detailed_merge_status": "mergeable"}
    assert gitlab_checks.merge_state(mr) == ("MERGEABLE", "CLEAN")


@pytest.mark.parametrize("value", JUNK)
@pytest.mark.parametrize("field", ["detailed_merge_status", "has_conflicts", "head_pipeline"])
def test_a_missing_or_wrong_field_is_unknown(field, value):
    assert gitlab_checks.merge_state({field: value}) == UNKNOWN


def test_an_empty_reply_is_unknown():
    assert gitlab_checks.merge_state({}) == UNKNOWN
