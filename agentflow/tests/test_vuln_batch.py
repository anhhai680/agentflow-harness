"""The pure rules of a batch vuln run: its targets, what is left out of it, and which targets are still kept."""
from __future__ import annotations

import copy
import json

import pytest

from agentflow import vuln, vuln_batch
from agentflow.autonomy import AUTO_BY
from agentflow.pipeline import RunOptions, start
from conftest import VULN_ALERT

KEY = ("pip", "requests", "requirements.txt")
A1, A2, B1 = "GHSA-cccc-2222-ffff", "CVE-2024-1111", "GHSA-ffff-3333-cccc"
ADVISORY_ROW = {"number": 42, "severity": "high", "ids": [A1, A2], "vulnerable_range": "< 2.32.0",
                "patched": "2.32.0", "url": "https://github.com/acme/app/security/dependabot/42"}
ROW = {"ecosystem": "pip", "package": "requests", "manifest": "requirements.txt", "severity": "high",
       "ids": [A1, A2], "alerts": [42], "advisories": [ADVISORY_ROW], "dependabot_prs": [7],
       "scope": "development", "relationship": "transitive"}
ROW_B = {**ROW, "package": "flask", "severity": "critical", "ids": [B1, A2], "alerts": [44], "advisories": [],
         "dependabot_prs": [7, 8]}
FACTS = {"source": "dependabot", "alert": 42, **ROW}
BATCH = {"source": "dependabot", "alert": None, "ecosystem": "", "package": "", "manifest": "",
         "targets": [ROW, ROW_B]}


def _alert(number: int, package: str = "requests", manifest: str = "requirements.txt", **changes) -> dict:
    data = copy.deepcopy(VULN_ALERT)
    data["number"] = number
    data["html_url"] = f"https://github.com/acme/app/security/dependabot/{number}"
    data["dependency"]["package"]["name"] = package
    data["dependency"]["manifest_path"] = manifest
    data["security_advisory"].update(ghsa_id=f"GHSA-cfgh-2345-vw{number}", cve_id=None, identifiers=[])
    data.update(changes)
    return data


def _nobody(key, alerts):
    return None


def _select(listing, floor="high", is_file=lambda path: True, held=_nobody):
    return vuln_batch.select(listing, floor, is_file, held)


def test_facts_without_targets_read_as_one_target():
    [target] = vuln_batch.targets_of(FACTS)
    assert target.key == KEY
    assert (target.ids, target.alerts, target.severity, target.dependabot_prs) == ((A1, A2), (42,), "high", (7,))
    assert target.row() == ROW


def test_targets_are_read_from_the_targets_key():
    assert [t.row() for t in vuln_batch.targets_of(BATCH)] == [ROW, ROW_B]


def test_a_target_row_keeps_no_text_of_the_advisory():
    noisy = {**ADVISORY_ROW, "description": "secret", "summary": "s", "references": ["r"]}
    [target] = vuln_batch.targets_of({"targets": [{**ROW, "advisories": [noisy], "description": "d"}]})
    assert target.row() == ROW


@pytest.mark.parametrize("bad", [
    [], "x", None, [{}], ["x"], [{**ROW, "ids": []}], [{**ROW, "alerts": ["1"]}], [{**ROW, "alerts": [True]}],
    [{**ROW, "ids": ["nope"]}], [{**ROW, "package": ""}], [{**ROW, "manifest": "a\nb"}], [{**ROW, "severity": []}],
    [{**ROW, "ecosystem": "cobol"}], [{**ROW, "advisories": ["x"]}], [{**ROW, "dependabot_prs": "7"}],
    [{**ROW, "advisories": [{**ADVISORY_ROW, "patched": 2}]}]])
def test_malformed_targets_are_refused(bad):
    with pytest.raises(vuln.AlertError):
        vuln_batch.targets_of({**FACTS, "targets": bad})


def test_malformed_top_level_facts_are_refused():
    with pytest.raises(vuln.AlertError):
        vuln_batch.targets_of({"ids": [A1], "package": "requests", "ecosystem": "pip"})


@pytest.mark.parametrize("facts,batch", [
    (BATCH, True), (FACTS, False), ({"source": "advisory", "alert": None}, False)])
def test_is_batch(facts, batch):
    assert vuln_batch.is_batch(facts) is batch


def test_select_groups_and_leaves_out_with_reasons():
    unpatched = _alert(43)
    unpatched["security_vulnerability"]["first_patched_version"] = None
    unreadable = _alert(46, "urllib3")
    del unreadable["security_vulnerability"]
    selection = _select(
        [_alert(45, "django"), _alert(44, "flask", "gone/requirements.txt"), unpatched, _alert(42), unreadable],
        is_file=lambda path: not path.startswith("gone/"),
        held=lambda key, alerts: "r9" if key[1] == "django" else None)
    assert [(t.key, t.alerts) for t in selection.targets] == [(KEY, (42,))]
    assert {o.alerts: o.reason for o in selection.left_out} == {
        (43,): vuln_batch.NO_PATCH, (44,): vuln_batch.NO_MANIFEST, (45,): "held by run r9",
        (46,): vuln_batch.UNREADABLE}
    [no_patch] = [o for o in selection.left_out if o.alerts == (43,)]
    assert no_patch.key == KEY and no_patch.urls == ("https://github.com/acme/app/security/dependabot/43",)
    assert selection.capped is False


def test_select_fills_the_target_and_orders_targets_by_alert_number():
    selection = _select([_alert(45, "django"), _alert(44, "flask"), _alert(42), _alert(47)])
    assert [t.alerts for t in selection.targets] == [(42, 47), (44,), (45,)]
    first = selection.targets[0]
    assert first.ids == ("GHSA-cfgh-2345-vw42", "GHSA-cfgh-2345-vw47")
    assert first.severity == "high" and first.dependabot_prs == ()
    assert first.advisories[0] == {
        "number": 42, "severity": "high", "ids": ["GHSA-cfgh-2345-vw42"], "vulnerable_range": "< 2.32.0",
        "patched": "2.32.0", "url": "https://github.com/acme/app/security/dependabot/42"}
    assert vuln_batch.targets_of({"targets": [t.row() for t in selection.targets]}) == list(selection.targets)


def test_select_ids_exclude_the_unpatched_alert():
    unpatched = _alert(43)
    unpatched["security_vulnerability"]["first_patched_version"] = None
    [target] = _select([_alert(42), unpatched]).targets
    assert target.ids == ("GHSA-cfgh-2345-vw42",)


def test_select_tests_the_hold_before_the_manifest():
    [left] = _select([_alert(42)], is_file=lambda path: False, held=lambda key, alerts: "r1").left_out
    assert left.reason == "held by run r1"


def test_select_ignores_closed_and_below_floor_alerts():
    low = _alert(44, "flask")
    low["security_advisory"]["severity"] = "low"
    selection = _select([_alert(42, state="fixed"), low])
    assert selection.targets == () and selection.left_out == ()


def test_select_leaves_out_an_unreadable_entry_with_no_number():
    selection = _select(["junk", {"number": True}, {"number": -1}])
    assert [(o.alerts, o.reason) for o in selection.left_out] == [((), vuln_batch.UNREADABLE)] * 3


def test_select_says_when_the_cap_is_hit():
    assert _select([_alert(42)] * 100).capped is True
    assert _select([_alert(42)] * 99).capped is False


def test_select_refuses_a_listing_that_is_no_list():
    with pytest.raises(vuln.AlertError):
        _select({"message": "Not Found"})


def test_union_is_highest_severity_and_ordered_ids():
    assert vuln_batch.union(vuln_batch.targets_of(BATCH)) == {
        "alerts": [42, 44], "ids": [A1, A2, B1], "severity": "critical", "dependabot_prs": [7, 8]}


def test_reproduced_is_per_target():
    a, b = vuln_batch.targets_of({"targets": [ROW, {**ROW_B, "ids": [B1]}]})
    assert vuln_batch.reproduced([a, b], [A1]) == ([a], [b])


def test_match_triage():
    web = {**ROW, "manifest": "web/requirements.txt"}
    targets = vuln_batch.targets_of({"targets": [ROW, web]})
    one = {"package": "Requests", "manifest": "requirements.txt"}
    two = {"package": "requests", "manifest": "web/requirements.txt"}
    assert vuln_batch.match_triage(targets, [two, one]) == ([one, two], 0)
    assert vuln_batch.match_triage(targets, [one, one, two]) == ([None, two], 0)
    stranger = {"package": "django", "manifest": "requirements.txt"}
    assert vuln_batch.match_triage(targets, [one, stranger, "x", {"package": 3}]) == ([one, None], 3)
    assert vuln_batch.match_triage(targets, {}) == ([None, None], 0)
    assert vuln_batch.match_triage(targets[:1], {}) == ([{}], 0)
    assert vuln_batch.match_triage(targets, "text") == ([None, None], 0)
    assert vuln_batch.match_triage(targets[:1], "text") == ([None], 0)


def _rendered(skip: object = "no safe upgrade", key: str = "triage/triage") -> dict:
    rows = [{"ecosystem": "pip", "package": "requests", "manifest": "requirements.txt", "skip": skip},
            {"ecosystem": "pip", "package": "flask", "manifest": "requirements.txt", "skip": ""}]
    return {"type": "triage_rendered", "key": key, "targets": rows}


def _approved(by: str = "me", phase: str = "triage") -> dict:
    return {"type": "phase_approved", "phase": phase, "by": by}


def test_proposed_skips_reads_the_last_triage_as_one_line():
    events = [_rendered("old"), _rendered("  no\n safe\u202e path " + "x" * 400)]
    [(key, reason)] = vuln_batch.proposed_skips(events).items()
    assert key == KEY and reason.startswith("no safe path x") and len(reason) == 300
    assert vuln_batch.proposed_skips(events, "triage") == {key: reason}
    assert vuln_batch.proposed_skips(events, "plan") == {}
    assert vuln_batch.proposed_skips([_rendered(["x"])]) == {}
    assert vuln_batch.proposed_skips([{"type": "triage_rendered", "key": "triage/triage", "targets": "x"}]) == {}
    assert vuln_batch.proposed_skips([]) == {}


@pytest.mark.parametrize("after", [
    [], [_approved(AUTO_BY)], [_approved("")], [_approved(phase="plan")],
    [_approved(), {"type": "phase_rejected", "phase": "triage", "by": "me"}]])
def test_only_a_person_approves_a_skip(after):
    assert vuln_batch.approved_skips([_rendered(), *after]) == {}


def test_a_persons_approval_applies_the_skips_of_the_last_triage():
    assert vuln_batch.approved_skips([_rendered(), _approved()]) == {KEY: "no safe upgrade"}
    assert vuln_batch.approved_skips([_approved(), _rendered()]) == {}
    assert vuln_batch.approved_skips([_rendered(), _approved(), _rendered()]) == {}


def _checked(matched: list, ok: bool = True, expect: str = "advisory_present") -> dict:
    return {"type": "expectation_checked", "expect": expect, "ok": ok, "matched": matched}


def test_standing_combines_the_three_sources():
    out = {"ecosystem": "npm", "package": "left", "manifest": "package.json", "alerts": [50], "ids": [],
           "urls": [], "reason": vuln_batch.NO_PATCH}
    django = {**ROW, "package": "django", "ids": ["GHSA-gggg-4444-jjjj"], "alerts": [45], "advisories": []}
    facts = {**BATCH, "targets": [ROW, ROW_B, django], "left_out": [out]}
    events = [_rendered(), _approved(), _checked([B1])]
    assert [t.package for t in vuln_batch.unskipped(facts, events)] == ["flask", "django"]
    standing = vuln_batch.standing(facts, events)
    assert [t.package for t in standing.kept] == ["flask"]
    assert [(o.package, o.reason) for o in standing.left_open] == [
        ("left", vuln_batch.NO_PATCH), ("requests", "skipped at triage: no safe upgrade"),
        ("django", vuln_batch.NOT_REPRODUCED)]
    skipped = standing.left_open[1]
    assert (skipped.alerts, skipped.ids, skipped.urls) == ((42,), (A1, A2), (ADVISORY_ROW["url"],))
    assert standing.left_open[0].row() == out


def test_standing_without_a_check_keeps_every_target():
    standing = vuln_batch.standing(BATCH, [_checked([], expect="advisory_cleared")])
    assert [t.package for t in standing.kept] == ["requests", "flask"] and standing.left_open == ()


def test_standing_uses_the_last_ok_present_check():
    events = [_checked([A1]), _checked([B1]), _checked([A1], ok=False), _checked([], expect="advisory_cleared")]
    assert [t.package for t in vuln_batch.standing(BATCH, events).kept] == ["flask"]


@pytest.mark.parametrize("bad", ["x", [3], [{"reason": "r"}]])
def test_malformed_left_out_is_refused(bad):
    with pytest.raises(vuln.AlertError):
        vuln_batch.left_out_of({"left_out": bad})


def _written(run) -> tuple[dict, list]:
    facts = json.loads((run.dir / vuln.ALERT_JSON).read_text(encoding="utf-8"))
    return facts, facts["targets"]


def _one_target_of(facts: dict) -> dict:
    """The target row of a one-package run's top-level facts; this alert names no scope or relationship."""
    return {**{key: facts[key] for key in ROW if key not in ("scope", "relationship")}, "scope": "", "relationship": ""}


def test_a_new_run_writes_targets(flow_repo, gh_alerts):
    run = start(flow_repo.cfg, flow_repo.root, "vuln", {"alert": "42"}, RunOptions())
    facts, targets = _written(run)
    assert targets == [_one_target_of(facts)]
    assert targets[0]["alerts"] == [42] and vuln_batch.is_batch(facts) is False


def test_a_new_advisory_run_writes_targets(flow_repo, gh_advisories):
    params = {"advisory": "GHSA-cfgh-2345-vwxj", "package": "requests", "manifest": "requirements.txt"}
    run = start(flow_repo.cfg, flow_repo.root, "vuln", params, RunOptions())
    facts, targets = _written(run)
    assert targets == [_one_target_of(facts)]
    assert targets[0]["alerts"] == [] and vuln_batch.is_batch(facts) is False
