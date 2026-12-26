"""Issue #306: the gate classes live in `gate_config.py` and the tier choice in `gate_select.py`."""
from __future__ import annotations

from dataclasses import replace

import pytest

from agentflow import config, gate_config, gate_select, gates
from agentflow.gate_config import Affected, Gate
from agentflow.gate_select import Choice, matching, tiered

WEB = Gate(name="web", run="test", inputs=["web/**"])
NO_INPUT = "no changed file matches its inputs"


@pytest.mark.parametrize("tier, changed, setup, skip", [
    ("affected", ["web/a.ts"], False, ""), ("affected", ["api/a.py"], False, NO_INPUT),
    ("affected", ["web/deleted.ts"], False, ""), ("full", ["api/a.py"], False, ""), ("affected", ["api/a.py"], True, ""),
])
def test_the_skip(tmp_path, tier, changed, setup, skip):  # nothing exists in tmp_path, so every path is a deleted file
    choice = tiered(WEB, tier, changed, tmp_path, setup=setup)
    assert choice.skip == skip and choice.tier == ("affected" if skip else "full")


def test_no_inputs_always_runs(tmp_path):
    assert tiered(replace(WEB, inputs=[]), "affected", ["api/a.py"], tmp_path) == Choice(replace(WEB, inputs=[]), "full")


@pytest.mark.parametrize("path", ["web/a\nb.ts", "web/../api/a.py", "./web/a.ts", "web/\udcff.ts"])
def test_an_odd_name_is_matched_not_dropped(path):  # an unusual path may only cause a run, never a skip
    assert matching(WEB, ["api/a.py", path])


def test_matching_needs_one_path_under_the_inputs():
    assert not matching(WEB, ["api/a.py", "webx/a.ts"]) and not matching(WEB, [])


def test_a_gate_with_affected_keeps_its_own_rules(tmp_path):  # its `affected.paths` choose, not its `inputs`
    gate = replace(WEB, affected=Affected(run="one {paths}", paths=["src/**"]))
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("", encoding="utf-8")
    assert tiered(gate, "affected", ["src/a.py"], tmp_path) == Choice(replace(gate, run="one src/a.py"), "affected")


def test_a_setup_gate_is_never_skipped_by_its_inputs(tmp_cfg, tmp_path):
    def patch(data: dict) -> None:
        data["gates"] = {**data["gates"], "up": {"run": "true", "inputs": ["web/**"]},
                         "web": {"run": "true", "inputs": ["web/**"]}}
        data["gate_sets"] = {**data["gate_sets"], "setup": ["up"], "build": ["up", "web"]}

    cfg = config.load_config(tmp_cfg(patch))
    got = gates.run_gates(cfg, "build", tmp_path, tmp_path / "logs", tier="affected", changed=["api/a.py"])
    assert [(r.name, r.passed, r.skipped, r.reason if r.skipped else "") for r in got] == [
        ("up", True, False, ""), ("web", False, True, NO_INPUT)]


def test_the_names_are_the_same_objects():
    assert config.Gate is gate_config.Gate and config.Affected is gate_config.Affected
    assert gates.affected_gate is gate_select.affected_gate
    assert gates.MAX_AFFECTED_PATHS == gate_select.MAX_AFFECTED_PATHS == 200


def test_tiered_says_why_a_gate_is_skipped(tmp_path):
    gate = Gate(name="unit", run="all", affected=Affected(run="one {paths}", paths=["src/**"]))
    assert tiered(gate, "affected", ["docs/a.md"], tmp_path) == Choice(gate, "affected", "no affected paths")
    assert tiered(gate, "full", ["docs/a.md"], tmp_path) == Choice(gate, "full")
