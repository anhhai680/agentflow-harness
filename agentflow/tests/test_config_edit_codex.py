"""The Settings form for a non-Claude agent (Codex): its price table and read-only roles, and the protected step agent."""

from __future__ import annotations

import json

import pytest
import yaml

from agentflow import config, config_edit
from agentflow.config import load_config
from agentflow.config_edit import Refused

from test_config_edit import REPO, ROW, SHIPPED, _fields, form, shipped as shipped  # `shipped` is a fixture these tests share


def test_codex_section_lists_prices_and_read_only_roles(shipped):
    fields = _fields(shipped)
    prices, roles = fields[("agents", "codex", "prices")], fields[("agents", "codex", "read_only_roles")]
    assert prices["kind"] == "table" and prices["columns"] == list(config.PRICE_KEYS) and not prices["value"]  # the engine ships no Codex row
    assert roles["kind"] == "list"
    section = next(s for s in config_edit.form_fields(shipped)["sections"] if s["title"] == "Agent: codex")
    keys = [tuple(f["key"]) for f in section["fields"]]
    assert ("agents", "codex", "prices") in keys and ("agents", "codex", "read_only_roles") in keys
    assert ("agents", "codex", "lean") not in keys  # the cache and session keys stay claude's


def test_saving_a_codex_price_row_writes_it(shipped):
    row = {**ROW, "input": 1.25, "output": 10}
    proposal = form(shipped, (["agents", "codex", "prices"], {"gpt-5-codex": row}),
                    (["agents", "codex", "read_only_roles"], ["review"]))
    assert not proposal.errors
    config_edit.save(shipped, proposal)
    codex = load_config(shipped).agents["codex"]
    assert codex.prices["gpt-5-codex"]["input"] == 1.25 and codex.prices["gpt-5-codex"]["output"] == 10
    assert codex.read_only_roles == ("review",)


def test_a_step_agent_edit_is_a_protected_change(shipped):
    raw = yaml.safe_load(SHIPPED)
    changed = json.loads(json.dumps(raw))
    step = next(s for s in changed["phases"]["review"]["steps"] if isinstance(s, dict) and s.get("id") == "branch_review")
    step["agent"] = "codex"
    assert "phases.review" in config_edit._protected_changes(raw, changed)
    text = SHIPPED.replace("- {id: branch_review, lanes: [feature, bug, eval],",
                           "- {id: branch_review, agent: codex, lanes: [feature, bug, eval],", 1)
    assert text != SHIPPED
    with pytest.raises(Refused, match="protected"):
        config_edit.propose(shipped, config_edit.read(shipped)[1], text=text, repo=REPO)
