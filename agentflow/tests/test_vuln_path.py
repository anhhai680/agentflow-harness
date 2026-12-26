"""The alert's `scope` and `relationship`: from GitHub's alert to `alert.json` and the `triage_rendered` event."""
from __future__ import annotations

import copy
import json

import pytest
from conftest import VULN_ALERT

from agentflow import vuln
from agentflow.state import Run
from agentflow.vuln_batch import RELATIONSHIPS, SCOPES, agreed, listed
from test_vuln_batch_start import ALERT_A, ALERT_B, _commit_app, _start
from test_vuln_lane import ADVISORY_RUN, TRIAGE_RESULT, _vuln_run


@pytest.mark.parametrize("value, kept", [
    ("development", "development"), ("runtime", "runtime"), ("Development", ""), ("x`y", ""), (None, ""),
    (["runtime"], "")])
def test_only_a_listed_value_is_kept(value, kept):
    assert listed(value, SCOPES) == kept


def test_the_relationships_are_the_ones_github_documents():
    assert [listed(v, RELATIONSHIPS) for v in ("direct", "transitive", "unknown", "inconclusive", "indirect")] == [
        "direct", "transitive", "unknown", "inconclusive", ""]


def test_a_value_counts_only_when_every_alert_gives_it():
    assert agreed(["development", "development"]) == "development"
    assert agreed(["development", "runtime"]) == agreed(["development", ""]) == agreed([]) == ""


def _with(alert: dict, scope: str = "development", relationship: str = "transitive", number: int | None = None) -> dict:
    data = copy.deepcopy(alert)
    data["dependency"].update(scope=scope, relationship=relationship)
    if number is not None:
        data["number"] = number
    return data


def _single(flow_repo, gh_alerts, alerts: list[dict]) -> Run:
    gh_alerts.write(alerts)
    return _vuln_run(flow_repo)


def _batch(flow_repo, gh_alerts, alerts: list[dict]) -> Run:
    _commit_app(flow_repo)
    gh_alerts.write(alerts)
    return _start(flow_repo)


def _alert_json(run: Run) -> dict:
    return json.loads((run.dir / vuln.ALERT_JSON).read_text(encoding="utf-8"))


def _triage_rows(flow_repo, run: Run) -> list[dict]:
    """The `targets` rows of the run's `triage_rendered` event. The result claims `relationship: direct`, which a row
    must never take."""
    phase = flow_repo.cfg.phases["define"]
    step = next(s for s in phase.steps if s.id == "triage")
    flow_repo.script({"define/triage": [{"result": TRIAGE_RESULT}]})
    assert flow_repo.executor(run).run_steps(phase, [step], "define")[0] == "done"
    [event] = flow_repo.events(run, "triage_rendered")
    return event["targets"]


def _fields(rows: list[dict]) -> list[tuple[str, str]]:
    return [(row["scope"], row["relationship"]) for row in rows]


@pytest.mark.parametrize("start, alerts", [
    (_single, [_with(VULN_ALERT)]),
    (_batch, [_with(ALERT_A), _with(ALERT_B)])], ids=["single", "batch"])
def test_alert_json_and_the_triage_event_carry_both_fields(flow_repo, gh_alerts, start, alerts):
    run = start(flow_repo, gh_alerts, alerts)
    wanted = [("development", "transitive")] * len(alerts)
    assert _fields(_alert_json(run)["targets"]) == wanted
    assert _fields(_triage_rows(flow_repo, run)) == wanted


@pytest.mark.parametrize("start, alerts", [
    (_single, [_with(VULN_ALERT), _with(VULN_ALERT, scope="runtime", number=43)]),
    (_batch, [_with(ALERT_A), _with(ALERT_A, scope="runtime", number=43)])], ids=["single", "batch"])
def test_two_alerts_of_one_target_that_disagree_give_an_empty_value(flow_repo, gh_alerts, start, alerts):
    run = start(flow_repo, gh_alerts, alerts)
    [row] = _alert_json(run)["targets"]
    assert row["alerts"] == [42, 43]
    assert _fields([row]) == [("", "transitive")]


@pytest.mark.parametrize("edit", [
    lambda row: (row.pop("scope"), row.pop("relationship")),
    lambda row: row.update(scope="runtime`\n## Gates", relationship=["direct"])], ids=["old", "edited"])
def test_an_old_or_edited_alert_json_reads_as_empty(flow_repo, gh_alerts, edit):
    run = _single(flow_repo, gh_alerts, [_with(VULN_ALERT)])
    facts = _alert_json(run)
    edit(facts["targets"][0])
    (run.dir / vuln.ALERT_JSON).write_text(json.dumps(facts), encoding="utf-8")
    assert _fields(_triage_rows(flow_repo, run)) == [("", "")]


def test_an_advisory_run_has_neither(flow_repo, gh_advisories):
    run = _vuln_run(flow_repo, params=ADVISORY_RUN)
    assert _fields(_alert_json(run)["targets"]) == [("", "")]
    assert _fields(_triage_rows(flow_repo, run)) == [("", "")]
