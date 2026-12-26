"""The guard behind the Settings page's one decision per key: `config_keys.decision` and the scan of known keys."""
from __future__ import annotations

from pathlib import Path

import pytest
from config_key_scan import form_field_keys, known_keys, message, tuple_keys, undecided, yaml_keys

from agentflow import config_edit, config_keys
from agentflow.config_keys import Locked, decision

REPO = Path(__file__).resolve().parents[2]


def test_decision_matches_one_segment(monkeypatch):
    entries = (Locked("agents.*.command", "Agent: <name>", "Command", "It runs."),
               Locked("a.*", "A", "Any", "why"), Locked("a.b", "A", "B", "why"), Locked("a.b.c", "A", "C", "why"))
    monkeypatch.setattr(config_keys, "LOCKED", entries)
    assert decision(("agents", "x", "command")) is entries[0]
    assert decision(("agents", "x", "y", "command")) is None
    assert decision(("agents", "x")) is None                      # a bare parent decides nothing
    assert decision(("agents", "x", "command", "0")) is entries[0]  # a key below an entry takes that entry
    assert decision(("a", "z")) is entries[1]
    assert decision(("a", "b")) is entries[2]                     # the fewest `*` wins
    assert decision(("a", "b", "c", "d")) is entries[3]           # the most segments wins


@pytest.mark.parametrize("block", ["project", "verify", "policy", "guardrails", "agents.claude", "ci", "hitl"])
def test_the_guard_bites(block):
    data: dict = {"made_up": 1}
    for part in reversed(block.split(".")):
        data = {part: data}
    key = (*block.split("."), "made_up")
    assert yaml_keys(data) == {key}
    assert undecided(yaml_keys(data), form_field_keys(REPO)) == [key]


def test_an_unlisted_key_tuple_is_reported():
    with pytest.raises(AssertionError, match="NEW_KEYS"):
        tuple_keys('NEW_KEYS = ("a",)\n')
    assert tuple_keys('CI_KEYS = ("poll_s",)\nSTEP_KEYS = ("id",)\n') == {("ci", "poll_s"): "CI_KEYS"}


@pytest.mark.parametrize("key, source", [
    ("project.base_branch", "agentflow/defaults/config.yaml"),
    ("vuln.probe", "agentflow/starters/python-uv/config.yaml"),
    ("work_source.kind", ".agentflow/config.yaml"),
    ("gates_confirmed", "agentflow/tests/fixtures/packs/node/.agentflow/config.yaml"),
    ("autonomy.precedent", "agentflow/config.py: AUTONOMY_KEYS"),
    ("project.worktrees_dir", "agentflow/config.py: _optional"),
    ("hitl.remind_after_h", "agentflow/hitl.py: .get"),
    ("dashboard.show_done_days", "agentflow/views.py: .get"),
])
def test_each_source_is_read(key, source):
    assert source in known_keys(REPO)[tuple(key.split("."))]


def test_the_message_says_what_to_do():
    assert message(("verify", "retry_flaky"), ["agentflow/defaults/config.yaml"]) == (
        "config key `verify.retry_flaky` has no decision about the Settings page.\n"
        "  found in: agentflow/defaults/config.yaml\n"
        "  Being under the protected block `verify` is not a decision: the page needs this key's own label and reason.\n"
        "Do one of these, as the spec's \"Settings page\" section says:\n"
        "  - add a form field for it in agentflow/config_edit.py, or\n"
        "  - add `Locked(\"verify.retry_flaky\", section=..., label=..., why=...)` in agentflow/config_keys.py.")
    assert "protected block" not in message(("queue", "made_up"), ["x"])


def test_every_protected_key_has_its_own_entry():
    entries = [entry.key for entry in config_keys.LOCKED]
    assert [p for p in config_edit._PROTECTED_KEYS if not any(e == p or e.startswith(p + ".") for e in entries)] == []
