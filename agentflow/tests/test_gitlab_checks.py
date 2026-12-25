"""`gitlab_checks`: the merge-state words of one merge request reply (issue-280, C3 and Design §3), and the pure CI
rules (issue-281, Design §1-§4 and §6-§8)."""

from __future__ import annotations

import time

import pytest

from agentflow import gitlab_checks
from agentflow.forge import Check, HostError, ManualJob
from agentflow.gitlab_checks import Child, Pipeline, Row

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


P = "https://gitlab.com/fabrikam/platform/api"
A, B, C = "a" * 40, "b" * 40, "c" * 40


def job(ident, name, status, *, allow=False, child=None, trigger=False):
    """A parsed row: a job, or with `trigger` a trigger job of pipeline 3."""
    link = f"{P}/-/pipelines/3#trigger-{ident}" if trigger else f"{P}/-/jobs/{ident}"
    return Row(ident, name, status, allow, link, child, trigger)


def bridge(ident, name, status, child, *, allow=False):
    return job(ident, name, status, allow=allow, child=child, trigger=True)


def checks_of(status, rows=(), statuses=(), children=None):
    return gitlab_checks.job_checks(P, Pipeline(3, A, status), list(rows), list(statuses), children or {})


def shown(checks):
    return [(c.name, c.bucket) for c in checks]


def held(checks):
    return [c.name for c in checks if c.held]


@pytest.mark.parametrize("status, hard, soft", [
    ("success", "pass", "pass"), ("failed", "fail", "skipping"), ("canceled", "cancel", "cancel"),
    ("skipped", "skipping", "skipping"), ("manual", "pending", "skipping"),
    *[(s, "pending", "pending") for s in ("created", "pending", "running", "preparing", "scheduled",
                                          "waiting_for_resource", "canceling", "new-word", "", None, 3, ["success"])],
])
def test_bucket(status, hard, soft):
    assert (gitlab_checks.bucket(status, False), gitlab_checks.bucket(status, True)) == (hard, soft)


@pytest.mark.parametrize("pipeline_sha, parents, wanted", [
    (A, None, True), (B, [A, C], True), (B, [C], False), (B, [], False), (B, None, False),
])
def test_tied(pipeline_sha, parents, wanted):
    assert gitlab_checks.tied(A, pipeline_sha, parents) is wanted


@pytest.mark.parametrize("link, wanted", [
    (f"{P}/-/jobs/7", "7"), (f"{P}/-/pipelines/3#trigger-9", "trigger-9"), (f"{P}/-/pipelines/3", "pipeline-3"),
    ("", None), (f"{P}/-/jobs/7/", None), (f"{P}/-/jobs/07", None), (f"{P}/-/jobs/0", None), (f"{P}/-/jobs/7?x=1", None),
    (f"{P}-2/-/jobs/7", None), ("https://ci.example/-/jobs/7", None), (f"{P}/-/pipelines/3#trigger-", None),
    (f"{P}/-/jobs/٧", None),
])
def test_handle(link, wanted):
    assert gitlab_checks.handle(P, link) == wanted


def test_pipeline_link():
    assert gitlab_checks.pipeline_link(P, 41) == f"{P}/-/pipelines/41"


# --- the replies ---------------------------------------------------------------------------------------------------

PIPELINE_REPLY = {"id": 3, "sha": A, "status": "running"}
JOB_REPLY = {"id": 7, "name": "test", "status": "success", "allow_failure": False}
BAD_IDS = [None, True, 0, -1, "7", 7.0]


@pytest.mark.parametrize("reply", [
    None, 7, [PIPELINE_REPLY],
    *[{**PIPELINE_REPLY, "id": bad} for bad in BAD_IDS],
    {"sha": A, "status": "running"}, {"id": 3, "status": "running"}, {"id": 3, "sha": A},
    {**PIPELINE_REPLY, "sha": "a" * 39}, {**PIPELINE_REPLY, "sha": "a" * 41}, {**PIPELINE_REPLY, "sha": "g" * 40},
    {**PIPELINE_REPLY, "sha": A + "\n"}, {**PIPELINE_REPLY, "status": None},
])
def test_parse_a_wrong_pipeline(reply):
    with pytest.raises(HostError):
        gitlab_checks.parse_pipeline(reply)


def test_parse_a_pipeline_asked_for_by_id():
    assert gitlab_checks.parse_pipeline(PIPELINE_REPLY, wanted=3) == (3, A, "running")
    with pytest.raises(HostError):
        gitlab_checks.parse_pipeline(PIPELINE_REPLY, wanted=4)


@pytest.mark.parametrize("row", [
    None, 7, "job", ["job"],
    *[{**JOB_REPLY, "id": bad} for bad in BAD_IDS],
    {"name": "test", "status": "success"}, {"id": 7, "status": "success"}, {**JOB_REPLY, "name": "\n\x1b\u200b"},
    {**JOB_REPLY, "name": 7}, {"id": 7, "name": "test"}, {**JOB_REPLY, "status": 3},
])
def test_parse_wrong_shapes(row):
    with pytest.raises(HostError):
        gitlab_checks.parse_jobs([row], P)
    with pytest.raises(HostError):
        gitlab_checks.parse_statuses([row], P, ())


@pytest.mark.parametrize("parse", [
    lambda reply: gitlab_checks.parse_jobs(reply, P),
    lambda reply: gitlab_checks.parse_statuses(reply, P, ()),
])
@pytest.mark.parametrize("replies", [None, 7, JOB_REPLY, "jobs"])
def test_parse_a_list_that_is_not_one(parse, replies):
    with pytest.raises(HostError):
        parse(replies)


@pytest.mark.parametrize("extra", [
    {}, {"downstream_pipeline": 4}, {"downstream_pipeline": {}}, {"downstream_pipeline": {"id": "4"}},
    {"downstream_pipeline": {"id": True}},
])
def test_parse_a_wrong_trigger_job(extra):
    with pytest.raises(HostError):
        gitlab_checks.parse_jobs([{**JOB_REPLY, **extra}], P, triggers_of=3)


def test_parse_jobs_and_trigger_jobs():
    assert gitlab_checks.parse_jobs([JOB_REPLY], P) == [Row(7, "test", "success", False, f"{P}/-/jobs/7")]
    replies = [{**JOB_REPLY, "downstream_pipeline": {"id": 4}},
               {"id": 8, "name": "deploy", "status": "manual", "allow_failure": True, "downstream_pipeline": None}]
    assert gitlab_checks.parse_jobs(replies, P, triggers_of=3) == [
        Row(7, "test", "success", False, f"{P}/-/pipelines/3#trigger-7", 4, True),
        Row(8, "deploy", "manual", True, f"{P}/-/pipelines/3#trigger-8", None, True),
    ]


@pytest.mark.parametrize("flag", [None, 1, "true", False])
def test_parse_tolerates_an_odd_allow_failure(flag):
    assert gitlab_checks.parse_jobs([{**JOB_REPLY, "allow_failure": flag}], P)[0].allow_failure is False


def test_parse_tolerates_a_missing_allow_failure_and_target_url():
    reply = {"id": 7, "name": "test", "status": "success"}
    assert gitlab_checks.parse_jobs([reply], P)[0].allow_failure is False
    assert gitlab_checks.parse_statuses([reply], P, ())[0].link == ""


@pytest.mark.parametrize("name, wanted", [
    ("a\nb`c/merge\u200b🎉", "ab`c/merge🎉"), ("x" * 300, "x" * 200), ("\r\x00 ", " "), (None, ""), (7, ""),
])
def test_clean_name(name, wanted):
    assert gitlab_checks.clean_name(name) == wanted


def test_parsed_names_are_cleaned():
    assert gitlab_checks.parse_jobs([{**JOB_REPLY, "name": "te\nst" + "x" * 300}], P)[0].name == "test" + "x" * 196


# --- commit statuses ------------------------------------------------------------------------------------------------

def status_reply(ident=9, status="success", url=None, **extra):
    return {"id": ident, "name": "lint", "status": status, "allow_failure": False, "target_url": url, **extra}


@pytest.mark.parametrize("word", ["pending", "running", "success", "failed", "canceled", "skipped"])
def test_status_rows_are_kept(word):
    assert [row.status for row in gitlab_checks.parse_statuses([status_reply(status=word)], P, ())] == [word]


@pytest.mark.parametrize("word", ["new-word", "created", "manual", ""])
def test_status_rows_with_another_status_are_dropped(word):
    assert gitlab_checks.parse_statuses([status_reply(status=word)], P, ()) == []


def test_status_rows_of_a_known_job_are_dropped():
    replies = [status_reply(7), status_reply(9)]
    assert [row.id for row in gitlab_checks.parse_statuses(replies, P, {7})] == [9]


@pytest.mark.parametrize("url", ["https://ci.example/run/1", "https://ci.example/-/jobs/7", "https://" + "a" * 492,
                                 f"{P}/-/jobs/7/"])
def test_a_status_link_is_kept(url):
    assert gitlab_checks.parse_statuses([status_reply(url=url)], P, ())[0].link == url


@pytest.mark.parametrize("url", [
    None, 7, ["https://ci.example"], "", "http://ci.example/1", "javascript:alert(1)", " https://ci.example",
    "https://ci.example/a b", "https://ci.example/a\nb", "https://ci.example/\u200b", "https://" + "a" * 493,
    f"{P}/-/jobs/7", f"{P}/-/pipelines/3", f"{P}/-/pipelines/3#trigger-9",
])
def test_parse_tolerates_an_unusable_target_url(url):
    assert gitlab_checks.parse_statuses([status_reply(url=url)], P, ())[0].link == ""


# --- checks ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("status, extra", [
    ("running", [("pipeline", "pending")]), ("failed", [("pipeline", "fail")]), ("canceled", [("pipeline", "cancel")]),
    ("manual", [("pipeline", "pending")]), ("success", []), ("skipped", []),
])
def test_the_pipeline_check_is_a_second_opinion(status, extra):
    checks = checks_of(status, [job(1, "build", "success"), job(2, "lint", "failed", allow=True)])
    assert shown(checks) == [("build", "pass"), ("lint", "skipping"), *extra]


def test_the_pipeline_check_links_the_pipeline():
    assert checks_of("created") == [Check("pipeline", "pending", f"{P}/-/pipelines/3")]


@pytest.mark.parametrize("status", ["failed", "canceled", "running"])
def test_a_row_that_is_not_good_replaces_the_pipeline_check(status):
    assert [c.name for c in checks_of("failed", [job(1, "build", status)])] == ["build"]


def test_statuses_are_checks_and_count_for_the_pipeline_check():
    assert shown(checks_of("failed", [job(1, "build", "success")], [Row(9, "lint", "failed", False, "")])) == [
        ("build", "pass"), ("lint", "fail")]


def test_status_checks():
    statuses = [Row(9, "lint", "failed", True, "https://ci.example/1"), Row(10, "scan", "running", False, "")]
    assert gitlab_checks.status_checks(statuses) == [
        Check("lint", "skipping", "https://ci.example/1", allowed=True), Check("scan", "pending")]


def test_a_name_twice_gives_two_checks():
    checks = checks_of("failed", [job(1, "test", "success"), job(2, "test", "failed")])
    assert shown(checks) == [("test", "pass"), ("test", "fail")]
    assert [c.link for c in checks] == [f"{P}/-/jobs/1", f"{P}/-/jobs/2"]


def test_only_a_failed_job_with_allow_failure_is_allowed():
    rows = [job(1, "a", "failed", allow=True), job(2, "b", "failed"), job(3, "c", "skipped", allow=True),
            job(4, "d", "manual", allow=True)]
    assert [c.allowed for c in checks_of("success", rows)] == [True, False, False, False]


def test_a_required_manual_job_holds_the_pipeline():
    checks = checks_of("manual", [job(1, "build", "success"), job(2, "approve", "manual"), job(3, "ship", "created")])
    assert shown(checks) == [("build", "pass"), ("approve", "pending"), ("ship", "pending")]
    assert held(checks) == ["approve", "ship"]


@pytest.mark.parametrize("other", ["running", "pending", "scheduled", "new-word"])
def test_an_active_job_means_not_held(other):
    assert held(checks_of("manual", [job(1, "approve", "manual"), job(2, "test", other)])) == []


@pytest.mark.parametrize("word", ["pending", "running"])
def test_an_unfinished_status_means_not_held(word):
    assert held(checks_of("manual", [job(1, "approve", "manual")], [Row(9, "scan", word, False, "")])) == []


def test_an_optional_manual_job_alone_holds_nothing():
    assert held(checks_of("manual", [job(1, "extra", "manual", allow=True), job(2, "ship", "created")])) == []


@pytest.mark.parametrize("status", ["running", "failed", "success"])
def test_the_pipeline_status_has_to_be_manual_to_hold(status):
    assert held(checks_of(status, [job(1, "approve", "manual"), job(2, "ship", "created")])) == []


def test_a_failed_job_beside_a_manual_one_leaves_the_pending_ones_held():
    rows = [job(1, "test", "failed"), job(2, "approve", "manual"), job(3, "ship", "created"),
            job(4, "extra", "manual", allow=True)]
    assert held(checks_of("manual", rows)) == ["approve", "ship"]


def test_a_manual_job_is_carried_by_its_own_check():
    rows = [job(1, "approve", "manual"), job(2, "extra", "manual", allow=True), job(3, "build", "running"),
            bridge(4, "deploy", "manual", None)]
    checks = checks_of("running", rows)
    assert shown(checks) == [("approve", "pending"), ("extra", "skipping"), ("build", "pending"), ("deploy", "pending")]
    assert [c.manual for c in checks] == [
        (ManualJob(3, 1, "approve", True, ""),), (ManualJob(3, 2, "extra", False, ""),), (),
        (ManualJob(3, 4, "deploy", True, ""),)]


# --- children --------------------------------------------------------------------------------------------------------

def child(*jobs, status="manual"):
    return Child(11, status, jobs)


BLOCKED = child(job(21, "approve", "manual"), job(22, "extra", "manual", allow=True), job(23, "ship", "created"),
                job(24, "build", "success"))
CHILD_MANUAL = (ManualJob(11, 21, "approve", True, "deploy"), ManualJob(11, 22, "extra", False, "deploy"))


@pytest.mark.parametrize("other, wanted", [
    ("success", ["deploy"]), ("failed", ["deploy"]), ("canceled", ["deploy"]), ("skipped", ["deploy"]),
    ("created", ["deploy"]), ("manual", ["deploy"]), ("running", []), ("pending", []), ("scheduled", []),
])
def test_children_of_an_unfinished_trigger_are_read_when_nothing_else_is_active(other, wanted):
    rows = [job(1, "test", other), bridge(2, "deploy", "running", 11)]
    assert [r.name for r in gitlab_checks.children_to_read(rows, [])] == wanted


def test_an_active_status_or_childless_trigger_stops_the_reading():
    trigger = bridge(2, "deploy", "running", 11)
    assert gitlab_checks.children_to_read([trigger], [Row(9, "scan", "running", False, "")]) == []
    assert gitlab_checks.children_to_read([trigger, bridge(3, "other", "pending", None)], []) == []


def test_running_triggers_do_not_hide_each_other():
    rows = [bridge(2, "deploy", "running", 11), bridge(3, "other", "running", 12)]
    assert gitlab_checks.children_to_read(rows, []) == rows


def test_a_started_manual_trigger_is_always_read_and_a_finished_one_never():
    rows = [job(1, "test", "running"), bridge(2, "deploy", "manual", 11), bridge(3, "done", "success", 12),
            bridge(4, "unstarted", "manual", None)]
    assert [r.name for r in gitlab_checks.children_to_read(rows, [])] == ["deploy"]


def test_at_most_twenty_children_are_read():
    rows = [bridge(i, f"t{i}", "running", 100 + i) for i in range(1, 26)]
    assert [r.id for r in gitlab_checks.children_to_read(rows, [])] == list(range(1, 21))


@pytest.mark.parametrize("pipeline, status", [("running", "running"), ("manual", "manual")])
def test_a_blocked_child_holds_its_trigger(pipeline, status):
    checks = checks_of(pipeline, [bridge(2, "deploy", status, 11)], children={2: BLOCKED})
    assert shown(checks) == [("deploy", "pending")]
    assert held(checks) == ["deploy"]
    assert checks[0].manual == CHILD_MANUAL


@pytest.mark.parametrize("blocked", [
    child(job(21, "approve", "manual"), job(23, "test", "running")),
    child(job(21, "approve", "manual"), job(23, "test", "pending")),
    child(job(21, "extra", "manual", allow=True), job(23, "ship", "created")),
    child(job(21, "approve", "manual"), status="running"),
    child(job(21, "approve", "manual"), bridge(25, "grandchild", "running", 12)),
])
def test_a_child_that_still_moves_or_needs_nobody_is_not_blocked(blocked):
    checks = checks_of("running", [bridge(2, "deploy", "running", 11)], children={2: blocked})
    assert shown(checks) == [("deploy", "pending")]
    assert held(checks) == [] and checks[0].manual == ()


def test_a_blocked_child_beside_an_active_job_carries_its_jobs_but_is_not_held():
    rows = [job(1, "test", "running"), bridge(2, "deploy", "manual", 11)]
    checks = checks_of("running", rows, children={2: BLOCKED})
    assert held(checks) == []
    assert checks[1].manual == CHILD_MANUAL


@pytest.mark.parametrize("rows, wanted", [
    ([job(3, "ship", "created")], ["ship"]),
    ([], ["pipeline"]),
])
def test_the_blocked_child_of_an_optional_trigger_still_holds(rows, wanted):
    trigger = bridge(2, "deploy", "manual", 11, allow=True)
    checks = checks_of("manual", [trigger, *rows], children={2: BLOCKED})
    assert shown(checks)[0] == ("deploy", "skipping")
    assert held(checks) == wanted
    assert checks[0].manual == CHILD_MANUAL


def test_a_finished_trigger_ignores_its_child():
    checks = checks_of("success", [bridge(2, "deploy", "success", 11)], children={2: BLOCKED})
    assert checks == [Check("deploy", "pass", f"{P}/-/pipelines/3#trigger-2")]


@pytest.mark.parametrize("status, allow, wanted", [
    ("success", False, "pass"), ("failed", False, "fail"), ("failed", True, "skipping"), ("running", False, "pending"),
])
def test_a_started_manual_trigger_shows_its_child(status, allow, wanted):
    checks = checks_of("success", [bridge(2, "deploy", "manual", 11, allow=allow)],
                       children={2: child(status=status)})
    assert (checks[0].name, checks[0].bucket) == ("deploy", wanted)
    assert checks[0].manual == () and checks[0].allowed is (allow and status == "failed")


@pytest.mark.parametrize("allow, wanted", [(False, "pending"), (True, "skipping")])
def test_a_started_manual_trigger_without_its_child_is_never_held(allow, wanted):
    rows = [bridge(2, "deploy", "manual", 11, allow=allow), job(3, "approve", "manual")]
    checks = checks_of("manual", rows)
    assert shown(checks)[0] == ("deploy", wanted)
    assert checks[0].manual == () and held(checks) == []


# --- evidence rows ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("word, status, conclusion", [
    ("success", "completed", "success"), ("failed", "completed", "failed"), ("canceled", "completed", "canceled"),
    ("skipped", "completed", "skipped"), ("running", "running", None), ("manual", "manual", None),
    ("created", "created", None), ("new-word", "new-word", None),
])
def test_evidence_rows(word, status, conclusion):
    assert gitlab_checks.evidence_rows([job(7, "test 1/3", word)]) == [
        {"id": 7, "name": "test 1/3", "status": status, "conclusion": conclusion, "app": "gitlab-ci",
         "url": f"{P}/-/jobs/7"}]


def test_an_allowed_failure_is_failed_evidence():
    assert gitlab_checks.evidence_rows([job(7, "lint", "failed", allow=True)])[0]["conclusion"] == "failed"


@pytest.mark.parametrize("length, kept", [(200, True), (201, False)])
def test_an_evidence_link_is_never_cut(length, kept):
    link = "https://" + "a" * (length - 8)
    assert gitlab_checks.evidence_rows([Row(7, "test", "success", False, link)])[0]["url"] == (link if kept else "")


# --- seen manual jobs ------------------------------------------------------------------------------------------------

SEEN = ManualJob(3, 1, "approve", True)


@pytest.mark.parametrize("status, word", [("failed", "failed"), ("canceled", "was cancelled")])
def test_seen_failure_matches_by_pipeline_and_name(status, word):
    assert gitlab_checks.seen_failure([SEEN], 3, [job(50, "approve", status)]) == (SEEN, word)


@pytest.mark.parametrize("pipeline, rows", [
    (3, [job(50, "approve", "success")]), (3, [job(50, "approve", "manual")]), (3, [job(50, "approve", "running")]),
    (4, [job(50, "approve", "failed")]), (3, [job(1, "other", "failed")]), (3, []),
])
def test_seen_failure_is_none(pipeline, rows):
    assert gitlab_checks.seen_failure([SEEN], pipeline, rows) is None


def test_one_failed_row_of_a_name_is_enough():
    rows = [job(50, "approve", "success"), job(51, "approve", "failed")]
    assert gitlab_checks.seen_failure([SEEN], 3, rows) == (SEEN, "failed")


# --- logs ------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, wanted", [
    ("\x1b[32;1m$ make\x1b[0;m ok\x1b[K\x1b[2A\x1b[?25l", "$ make ok"),
    ("\x1b]0;a title\x07kept\x1b]8;;https://x.example\x1b\\link", "keptlink"),
    ("section_start:1700000000:build[collapsed=true]\r\x1b[0KBuilding\nsection_end:1700000001:build\r\x1b[0K",
     "Building\n"),
    ("\x1b[0Ksection_start:1700000000:step_script\r\x1b[0K\x1b[36;1mRunning\x1b[0;m", "Running"),
    ("done section_end:1700000001:a.b-c\r\x1b[0K", "done "),
    ("a\x00b\x07c\x08d\x0be\x0cf\x7fg\x9bh\x1bi\x1b(Bj", "abcdefghij"),
    ("10%\r50%\r100%\n", "100%\n"), ("10%\r50%\r\nnext", "50%\nnext"), ("a\r\nb", "a\nb"), ("kept\r", "kept"),
    ("kept\r\x1b[0m\n", "kept\n"), ("\tindented 🎉\n\n", "\tindented 🎉\n\n"), ("", ""),
])
def test_clean_log(text, wanted):
    assert gitlab_checks.clean_log(text) == wanted


@pytest.mark.parametrize("piece", [
    "\x1b[", "\r", "section_start:", "x", "\x1b]", "section_start:1:x[", "\x1b[1", "a\r\x1b[0K",
])
def test_clean_log_is_linear(piece):
    text = piece * (1024 * 1024 // len(piece))
    started = time.monotonic()
    gitlab_checks.clean_log(text)
    assert time.monotonic() - started < 2
