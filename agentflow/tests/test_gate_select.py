"""Issue #306: the gate classes live in `gate_config.py` and the tier choice in `gate_select.py`."""
from __future__ import annotations

from agentflow import config, gate_config, gate_select, gates
from agentflow.gate_config import Affected, Gate
from agentflow.gate_select import Choice, tiered


def test_the_names_are_the_same_objects():
    assert config.Gate is gate_config.Gate and config.Affected is gate_config.Affected
    assert gates.affected_gate is gate_select.affected_gate
    assert gates.MAX_AFFECTED_PATHS == gate_select.MAX_AFFECTED_PATHS == 200


def test_tiered_says_why_a_gate_is_skipped(tmp_path):
    gate = Gate(name="unit", run="all", affected=Affected(run="one {paths}", paths=["src/**"]))
    assert tiered(gate, "affected", ["docs/a.md"], tmp_path) == Choice(gate, "affected", "no affected paths")
    assert tiered(gate, "full", ["docs/a.md"], tmp_path) == Choice(gate, "full")
