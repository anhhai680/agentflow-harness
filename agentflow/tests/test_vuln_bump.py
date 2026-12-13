"""The major-bump rule, the `major_bump` condition and a vuln run's plan key (docs/specs/agentflow-issue-191.md §1-§3)."""

from __future__ import annotations

import pytest
import yaml
from conftest import add_vuln_lane

from agentflow import conditions, layers, vuln_bump
from agentflow.state import Run
from agentflow.vuln_bump import Assessment, assess, from_events, parse_version, plan_key


def _facts(current: str, target: str, label: str) -> dict:
    return {"current_version": current, "target_version": target, "bump": label}


@pytest.mark.parametrize("current,target,label,major", [
    ("3.4.17", "4.0.0", "", True), ("3.4.17", "3.5.0", "minor", False),
    ("0.5.2", "0.6.0", "minor", True), ("0.5.2", "0.5.9", "patch", False),
    ("0.0.3", "0.0.4", "patch", True), ("v2.1", "3.0.0", "minor", True),
    ("2.0.0", "2.0.0", "major", True), ("", "", "", True),
    ("not-a-version", "also-not", "minor", False),
    ("2024.8.30", "2025.1.31", "minor", True),   # D2: a calendar version is not an exception
    ("0.0.0", "0.0.1", "patch", True),            # D7: no non-zero component, any difference counts
    ("3", "3.1", "minor", False),                 # missing components count as 0
])
def test_assess_table(current, target, label, major):
    assert assess(_facts(current, target, label)).major is major


def test_parse_version():
    assert parse_version("4.0.0-rc.1") == (4, 0, 0)
    assert parse_version("v2.1") == (2, 1)
    assert parse_version(" `V3.2` ") == (3, 2)
    assert parse_version("abc") is None
    assert parse_version("") is None
    long = "1." + "0." * 31 + "0"
    assert len(long) == 65
    assert parse_version(long) is None


def test_assess_of_nothing_is_major():
    assert assess({}) == Assessment(True, "no usable bump label or versions")
    assert assess({"bump": None, "current_version": 3, "target_version": ["x"]}).major is True


def test_range_versions_fall_back_to_the_label():
    assert assess(_facts("^4.0.0", "^5.0.0", "minor")).major is False
    assert assess(_facts(">=3.0", "==4.0", "")).major is True
    assert assess(_facts("3.x", "4.x", "patch")).major is True


def test_label_is_case_and_space_insensitive():
    assert assess(_facts("1.0.0", "1.0.0", " Major ")).major is True
    assert assess(_facts("1.0.0", "1.0.0", "MAJOR")).major is True
    assert assess(_facts("1.2.0", "1.3.0", "breaking")).major is False


def test_reason_wording():
    assert assess(_facts("1.0.0", "1.0.0", "major")).reason == "bump label 'major'"
    assert "changes the first non-zero component" in assess(_facts("3.4.17", "4.0.0", "")).reason
    assert assess(_facts("3.4.17", "3.5.0", "minor")).reason == (
        "'3.4.17' -> '3.5.0' keeps the first non-zero component; bump label 'minor'")


def test_reason_is_one_bounded_line():
    for facts in (_facts("4.0.0\n## Gates", "5.0.0", "minor"), _facts("\x1b[31m4.0.0", "5.0.0", "minor"),
                  _facts("9" * 500, "9" * 500 + ".1", "x\ny"), {"bump": "major\n## Gates"}):
        reason = assess(facts).reason
        assert "\n" not in reason
        assert len(reason) <= 300


def _triage(facts) -> dict:
    return {"type": "triage_rendered", "key": "define/triage", "path": "x", "facts": facts}


def test_from_events_takes_the_last_triage():
    minor = _triage(_facts("3.4.17", "3.5.0", "minor"))
    major = _triage(_facts("3.4.17", "4.0.0", "major"))
    assert from_events([]) is None
    assert from_events([{"type": "other"}]) is None
    assert from_events([minor, major]).major is True
    assert from_events([major, minor]).major is False
    assert from_events([major, _triage("x")]) is None


@pytest.mark.parametrize("lane,module,slug,key", [
    ("vuln", "", "requests-ghsa-1", "vuln-requests-ghsa-1"), ("vuln", "crm", "s", ""),
    ("vuln", "", "", ""), ("feature", "", "s", ""), ("bug", "", "s", ""),
])
def test_plan_key(lane, module, slug, key):
    assert plan_key(lane, module, slug) == key


def _vuln_pack(data: dict) -> None:
    """The fixture pack writes its own `conditions:`, so it gets the engine default's `major_bump` here."""
    add_vuln_lane(data)
    data["conditions"].setdefault("major_bump", _default_major_bump())


def _default_major_bump() -> dict:
    defaults = yaml.safe_load(layers.ENGINE_DEFAULTS.read_text(encoding="utf-8"))
    return defaults["conditions"]["major_bump"]


def test_the_default_condition_is_the_check_with_a_false_unknown():
    assert _default_major_bump() == {"check": "vuln_major_bump", "on_unknown": False}


def _vuln_run(flow_repo, params: dict | None = None) -> Run:
    flow_repo.configure(edit=_vuln_pack)
    return Run.create(flow_repo.cfg, flow_repo.root, "vuln", params or {"alert": "42", "slug": "requests-ghsa-1"})


def test_major_bump_is_false_before_triage_and_without_a_run(flow_repo):
    cfg = flow_repo.configure(edit=_vuln_pack)
    ctx = conditions.make_ctx(cfg, flow_repo.root, "vuln", {"alert": "42", "slug": "requests-ghsa-1"})
    unknown = conditions.evaluate(cfg, {"check": "vuln_major_bump"}, ctx)
    assert unknown.value is None
    assert unknown.reason == "no triage yet"
    assert conditions.evaluate(cfg, "major_bump", ctx).value is False

    run = _vuln_run(flow_repo)
    ctx = conditions.make_ctx(flow_repo.cfg, flow_repo.root, "vuln", run.state["params"], run)
    assert conditions.evaluate(flow_repo.cfg, {"check": "vuln_major_bump"}, ctx).value is None
    assert conditions.evaluate(flow_repo.cfg, "major_bump", ctx).value is False

    run.emit("triage_rendered", key="define/triage", path="x", facts=_facts("3.4.17", "4.0.0", "major"))
    assert conditions.evaluate(flow_repo.cfg, "major_bump", ctx).value is True
    run.emit("triage_rendered", key="define/triage", path="x", facts=_facts("3.4.17", "3.5.0", "minor"))
    assert conditions.evaluate(flow_repo.cfg, "major_bump", ctx).value is False


def test_make_ctx_gives_a_vuln_run_its_plan_key(flow_repo):
    cfg = flow_repo.configure(edit=add_vuln_lane)
    plans = cfg.project.docs["plans"]
    params = {"alert": "42", "slug": "requests-ghsa-1", "date": "2026-12-13"}
    values = conditions.make_ctx(cfg, flow_repo.root, "vuln", params).values
    assert values["plan_target"] == f"{plans}/2026-12-13-vuln-requests-ghsa-1.md"
    assert values["plan"] == ""
    assert values["module"] == ""

    earlier = flow_repo.root / plans / "2026-01-02-vuln-requests-ghsa-1.md"
    earlier.parent.mkdir(parents=True, exist_ok=True)
    earlier.write_text("# plan\n", encoding="utf-8")
    values = conditions.make_ctx(cfg, flow_repo.root, "vuln", params).values
    assert values["plan"] == f"{plans}/2026-01-02-vuln-requests-ghsa-1.md"
    assert values["plan_target"] == f"{plans}/2026-12-13-vuln-requests-ghsa-1.md"


def test_make_ctx_leaves_other_runs_alone(flow_repo):
    cfg = flow_repo.configure(edit=add_vuln_lane)
    plans = cfg.project.docs["plans"]
    feature = conditions.make_ctx(cfg, flow_repo.root, "feature", {"module": "crm", "date": "2026-12-13"}).values
    assert feature["plan_target"] == f"{plans}/2026-12-13-crm-crm.md"
    with_module = conditions.make_ctx(cfg, flow_repo.root, "vuln", {"module": "crm", "slug": "s", "date": "2026-12-13"})
    assert with_module.values["plan_target"] == f"{plans}/2026-12-13-crm-s.md"
    bug = conditions.make_ctx(cfg, flow_repo.root, "bug", {"topic": "x", "date": "2026-12-13"}).values
    assert bug["plan_target"] == ""
    assert vuln_bump.plan_key("vuln", "", "s") == "vuln-s"
