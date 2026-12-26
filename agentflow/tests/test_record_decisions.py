"""`hitl.record_decisions`: its default is in the engine defaults, `validate` checks it and the Settings form has it."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from agentflow import config_edit
from agentflow.config import load_config
from agentflow.config_validate import validate
from agentflow.feature_lane import FeatureLane

WAS = {"spec_gap": "record_step", "ambiguity": "commit_body", "review_dispute": "commit_body",
       "boundary": "commit_body"}


def mode(path: Path) -> dict:
    """What a run reads for the pack at `path`."""
    return FeatureLane._record_mode(SimpleNamespace(cfg=load_config(path)))


def warnings(path: Path) -> list[tuple[str, str, str]]:
    return [(i.level, i.path, i.message) for i in validate(load_config(path), path.parent.parent)
            if i.path.startswith("hitl.record_decisions")]


def test_the_default_is_what_it_was(tmp_cfg):
    path = tmp_cfg({"hitl": {"record_decisions": None}})
    assert load_config(path).hitl["record_decisions"] == WAS
    assert mode(path) == WAS


def test_a_pack_entry_changes_only_itself(tmp_cfg):
    path = tmp_cfg(lambda raw: raw["hitl"].update(record_decisions={"ambiguity": "record_step"}))
    assert mode(path) == {**WAS, "ambiguity": "record_step"}


def test_validate_warns_about_another_value(tmp_cfg):
    found = warnings(tmp_cfg({"hitl": {"record_decisions": {"ambiguity": "nowhere"}}}))
    assert [(level, where) for level, where, _ in found] == [("warning", "hitl.record_decisions.ambiguity")]
    assert "record_step" in found[0][2] and "commit_body" in found[0][2]
    assert warnings(tmp_cfg({"hitl": {"record_decisions": {"ambiguity": "record_step", "spec_gap": "commit_body"}}})) == []


def test_validate_warns_about_a_value_that_is_not_a_map(tmp_cfg):
    path = tmp_cfg({"hitl": {"record_decisions": "commit_body"}})
    assert [(level, where) for level, where, _ in warnings(path)] == [("warning", "hitl.record_decisions")]
    assert mode(path) == {}


def test_the_form_has_the_field(tmp_cfg):
    for patch in (None, {"hitl": None}):
        path = tmp_cfg(patch)
        fields = {(section["title"], tuple(f["key"])): f
                  for section in config_edit.form_fields(path)["sections"] for f in section["fields"]}
        field = fields["Human in the loop", ("hitl", "record_decisions")]
        assert field["label"] == "Where each kind of answer is recorded"
        assert (field["kind"], field["value_kind"], field["options"]) == ("map", "enum", ["record_step", "commit_body"])
    _, sha = config_edit.read(path)
    proposal = config_edit.propose(path, sha, changes=[{"key": ["hitl", "record_decisions"],
                                                        "value": {**WAS, "ambiguity": "record_step"}}],
                                   repo=path.parent.parent)
    assert not proposal.errors, proposal.errors
    config_edit.save(path, proposal)
    assert load_config(path).hitl["record_decisions"] == {**WAS, "ambiguity": "record_step"}
