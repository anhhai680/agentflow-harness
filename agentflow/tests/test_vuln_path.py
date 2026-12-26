"""The alert's `scope` and `relationship`: from GitHub's alert to `alert.json` and the `triage_rendered` event."""
from __future__ import annotations

import copy
import json

import pytest
from conftest import VULN_ALERT

from agentflow import vuln
from agentflow.autonomy import AUTO_BY
from agentflow.state import Run
from agentflow.vuln_batch import RELATIONSHIPS, SCOPES, agreed, listed
from agentflow.vuln_bump import PathVerdict, path_from_events, path_line, path_of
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


# ----------------------------------------------------------------------------- the path verdict

MAJOR = {"current_version": "4.1.0", "target_version": "5.0.0", "bump": "major"}
SHORT = "major bump of a development, transitive package"


def row(alert_scope="development", alert_relationship="transitive", /, **facts):
    """A `targets` row with `MAJOR | facts` as its triage facts."""
    return {"ecosystem": "npm", "package": "a", "manifest": "package.json", "skip": "", "scope": alert_scope,
            "relationship": alert_relationship, "facts": MAJOR | facts}


def _triaged(*rows: dict, **event) -> dict:
    return {"type": "triage_rendered", "key": "define/triage", "facts": {}, "targets": list(rows), **event}


@pytest.mark.parametrize("scope", ["development", "runtime", ""])
@pytest.mark.parametrize("relationship", ["direct", "transitive", "unknown", "inconclusive", ""])
def test_only_a_development_transitive_major_is_short(scope, relationship):
    short = (scope, relationship) == ("development", "transitive")
    assert path_of(row(scope, relationship), "by_risk").full is not short
    assert path_of(row(scope, relationship), "full").full


@pytest.mark.parametrize("bad", [None, [], "x", {}, {"facts": MAJOR}, {"facts": None, "scope": "development"}])
def test_an_unreadable_row_is_full_and_never_raises(bad):
    assert path_of(bad, "by_risk").full


def test_the_reasons():
    assert path_of(row(), "by_risk").reason == SHORT
    assert path_of(row("runtime"), "by_risk").reason == "major bump: scope 'runtime', relationship 'transitive'"


def test_the_triage_text_never_chooses_the_path():
    assert path_of(row("development", "direct", relationship="transitive", scope="development"), "by_risk").full


@pytest.mark.parametrize("field", ["current_version", "target_version"])
@pytest.mark.parametrize("value", ["latest", "", None, "1" * 65])
def test_a_version_that_does_not_parse_is_full(field, value):
    assert path_of(row(**{field: value}), "by_risk").full


def test_a_major_label_on_minor_versions_follows_the_alerts_fields():
    assert not path_of(row(target_version="4.2.0"), "by_risk").full
    assert path_of(row("runtime", target_version="4.2.0"), "by_risk").full


@pytest.mark.parametrize("mode", ["by_risk", "full"])
def test_a_minor_bump_is_short_in_both_modes(mode):
    assert not path_of(row("runtime", "direct", bump="minor", target_version="4.2.0"), mode).full


@pytest.mark.parametrize("values", [
    {"current_version": "9\n## Gates\n" * 500}, {"target_version": "x" * 5000}, {"bump": "y\n" * 2500}])
def test_a_long_value_gives_one_bounded_line(values):
    for scope in ("runtime", "s\n" * 2500):
        verdict = path_of(row(scope, **values), "by_risk")
        assert "\n" not in verdict.reason and len(verdict.reason) < 200


def test_one_full_path_target_puts_the_batch_on_the_full_path():
    events = [_triaged(row(), row("runtime"))]
    assert path_from_events(events, "by_risk") == PathVerdict(
        True, "major bump: scope 'runtime', relationship 'transitive'")


def test_a_short_batch_gives_the_reason_of_its_major_target():
    minor = row("runtime", bump="minor", target_version="4.2.0")
    assert path_from_events([_triaged(minor, row())], "by_risk") == PathVerdict(False, SHORT)


@pytest.mark.parametrize("by, full", [(None, True), (AUTO_BY, True), ("me", False)])
def test_a_full_path_target_a_person_skipped_does_not_count(by, full):
    events = [_triaged(row(), {**row("runtime"), "package": "b", "skip": "no safe path"})]
    if by:
        events.append({"type": "phase_approved", "phase": "define", "by": by})
    assert path_from_events(events, "by_risk").full is full


@pytest.mark.parametrize("targets", [{}, {"targets": []}], ids=["absent", "empty"])
def test_an_event_with_no_targets_rows_and_major_facts_is_full(targets):
    event = {"type": "triage_rendered", "facts": {**MAJOR, "scope": "development", "relationship": "transitive"},
             **targets}
    assert path_from_events([event], "by_risk").full
    assert not path_from_events([{**event, "facts": {"bump": "minor"}}], "by_risk").full


def test_no_triage_gives_no_path():
    assert path_from_events([], "by_risk") is None
    assert path_from_events([{"type": "phase_started"}, "x"], "by_risk") is None


def test_the_path_line():
    assert path_line(PathVerdict(False, SHORT)) == f"Path: short ({SHORT})"
    assert path_line(PathVerdict(True, "why")) == "Path: full (why)"
