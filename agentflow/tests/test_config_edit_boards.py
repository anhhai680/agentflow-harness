"""The Azure Boards section of the Settings page (issue 190, Task 6): shown only on a Boards repository."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from agentflow import config_edit, layers
from agentflow.config import load_config
from agentflow.config_edit import EditError, Refused
from test_dashboard import dash as dash, payload  # `dash` is a fixture these tests share

BOARDS_FIELDS = ("sync_tag", "iteration", "team", "area_path", "types", "type_lanes", "tag_lanes", "epic_types",
                 "state_on_start", "complete_on_merge", "finding_type")
_BOARDS = {"tracker": {"kind": "azure_boards"}, "azure_boards": {"project": "Fabrikam"},
           "autonomy": {"residual_findings": "carry"}}


def _user(azure: bool) -> None:
    """The user file: Azure DevOps on or off, with a connection that serves the `Fabrikam` project."""
    target = layers.user_config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    connections = [{"url": "https://dev.azure.com/acme/Fabrikam", "token": "env:AZ_TOKEN"}]
    target.write_text(yaml.safe_dump({"azure_devops": {"enabled": azure, "connections": connections}}), encoding="utf-8")


@pytest.fixture
def boards_pack(tmp_cfg) -> Path:
    """A pack with an Azure Boards tracker, and a user file with Azure DevOps on."""
    _user(True)
    return tmp_cfg(_BOARDS)


def _form(path: Path, *changes: tuple[list[str], object], boards: bool = True) -> config_edit.Proposal:
    _, sha = config_edit.read(path)
    return config_edit.propose(path, sha, changes=[{"key": k, "value": v} for k, v in changes],
                               repo=path.parent.parent, boards=boards)


def _refused_or_invalid(path: Path, key: str, value: object) -> bool:
    """The form's kind check or `validate` turns the value down."""
    try:
        proposal = _form(path, (["azure_boards", key], value))
    except EditError:
        return True
    return bool(proposal.errors)


def _boards_fields(path: Path) -> list[dict]:
    form = config_edit.form_fields(path, boards=True)
    return [f for s in form["sections"] if s["title"] == "Azure Boards" for f in s["fields"]]


def _titles(form: dict) -> list[str]:
    """The sections that hold a field: one the repository has no use for keeps only its read-only rows."""
    return [s["title"] for s in form["sections"] if s["fields"]]


def test_only_project_and_in_progress_tag_stay_protected():
    assert [k for k in config_edit._PROTECTED_KEYS if k.startswith("azure_boards.")] == [
        "azure_boards.project", "azure_boards.in_progress_tag"]


def test_boards_section_follows_the_flag(boards_pack):
    on, off = config_edit.form_fields(boards_pack, boards=True), config_edit.form_fields(boards_pack)
    assert "Azure Boards" in _titles(on) and "Azure Boards" not in _titles(off)
    assert [f["key"][1] for f in _boards_fields(boards_pack)] == list(BOARDS_FIELDS)
    assert {s["title"]: s["group"] for s in on["sections"]}["Azure Boards"] == "azure"
    assert sorted(r["key"][1] for s in on["sections"] for r in s["rows"] if r["key"][0] == "azure_boards") == [
        "in_progress_tag", "project"]


def test_the_section_note_and_labels(boards_pack):
    form = config_edit.form_fields(boards_pack, boards=True)
    (section,) = [s for s in form["sections"] if s["title"] == "Azure Boards"]
    assert section["note"] == "Which Azure Boards work items the Backlog shows, and what a run does to its work item."
    by_key = {f["key"][1]: f for f in section["fields"]}
    assert by_key["sync_tag"]["kind"] == "text" and by_key["sync_tag"]["allow_empty"] is True
    assert by_key["types"]["kind"] == "list"
    assert by_key["type_lanes"]["kind"] == "map" and by_key["type_lanes"]["value_kind"] == "text"
    assert by_key["complete_on_merge"]["kind"] == "bool"
    assert by_key["finding_type"]["kind"] == "text" and "allow_empty" not in by_key["finding_type"]
    assert by_key["sync_tag"]["value"] == "*"


def test_iteration_default_is_shown_and_editable(boards_pack):
    (field,) = [f for f in _boards_fields(boards_pack) if f["key"][1] == "iteration"]
    assert field["value"] == "@CurrentIteration" and not field.get("readonly")
    for value in ("Fabrikam\\Sprint 1", "", "@CurrentIteration"):
        proposal = _form(boards_pack, (["azure_boards", "iteration"], value))
        assert not proposal.errors, (value, proposal.errors)
        assert yaml.safe_load(proposal.text)["azure_boards"]["iteration"] == value


def test_another_at_value_stays_a_reference(tmp_cfg):
    _user(True)
    path = tmp_cfg({**_BOARDS, "azure_boards": {"project": "Fabrikam", "area_path": "@defaults.agent"}})
    (field,) = [f for f in _boards_fields(path) if f["key"][1] == "area_path"]
    assert field["readonly"] == "a reference to another key; change it in the YAML tab"
    with pytest.raises(Refused, match="reference"):
        _form(path, (["azure_boards", "area_path"], "Fabrikam\\Web"))


@pytest.mark.parametrize("key, good, want, bad", [
    ("sync_tag", "ready", "ready", "a;b"),
    ("iteration", "Fabrikam\\Sprint 2", "Fabrikam\\Sprint 2", "a\nb"),
    ("team", "Core", "Core", "a;b"),
    ("area_path", "Fabrikam\\Web", "Fabrikam\\Web", "a\nb"),
    ("types", ["Bug"], ("Bug",), []),
    ("type_lanes", {"Task": "feature"}, {"Bug": "bug", "Task": "feature"}, {"Bug": 3}),
    ("tag_lanes", {"urgent": "bug"}, {"agentflow:review-finding": "bug", "urgent": "bug"}, {"a;b": "bug"}),
    ("epic_types", ["Epic"], ("Epic",), ["a\nb"]),
    ("state_on_start", "Active", "Active", "a\nb"),
    ("complete_on_merge", False, False, "yes"),
    ("finding_type", "Issue", "Issue", "a\nb"),
])
def test_each_boards_field_saves_and_a_bad_value_is_refused(boards_pack, key, good, want, bad):
    proposal = _form(boards_pack, (["azure_boards", key], good))
    assert not proposal.errors, proposal.errors
    config_edit.save(boards_pack, proposal)
    assert getattr(load_config(boards_pack).azure_boards, key) == want
    assert _refused_or_invalid(boards_pack, key, bad)


def test_the_section_is_absent_for_a_github_tracker_and_with_azure_off(tmp_cfg):
    _user(True)
    github = tmp_cfg()
    assert config_edit.boards_section_on(load_config(github)) is False
    _user(False)
    assert config_edit.boards_section_on(load_config(tmp_cfg(_BOARDS))) is False
    _user(True)
    assert config_edit.boards_section_on(load_config(tmp_cfg(_BOARDS))) is True


def test_a_boards_key_is_refused_when_the_section_is_off(boards_pack):
    with pytest.raises(Refused, match="is not a setting this page can change; use the YAML tab"):
        _form(boards_pack, (["azure_boards", "sync_tag"], "ready"), boards=False)


def test_yaml_tab_can_change_an_unprotected_boards_key(boards_pack):
    _, sha = config_edit.read(boards_pack)
    data = yaml.safe_load(boards_pack.read_text(encoding="utf-8"))
    data["azure_boards"]["sync_tag"] = "ready"
    proposal = config_edit.propose(boards_pack, sha, text=yaml.safe_dump(data, sort_keys=False),
                                   repo=boards_pack.parent.parent)
    assert not proposal.errors
    data["azure_boards"]["in_progress_tag"] = "other"  # still protected
    with pytest.raises(Refused, match="protected"):
        config_edit.propose(boards_pack, sha, text=yaml.safe_dump(data, sort_keys=False),
                            repo=boards_pack.parent.parent)


# --------------------------------------------------------------------------- the dashboard


def _make_boards(path: Path) -> None:
    """Turn the pack at `path` into a Boards pack, as a hand edit would, and switch Azure DevOps on."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["tracker"] = {"kind": "azure_boards"}
    data["azure_boards"] = {"project": "Fabrikam"}
    data.setdefault("autonomy", {})["residual_findings"] = "carry"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    _user(True)


def _form_titles(dash) -> list[str]:
    status, _, body = dash.get("/api/config")
    assert status == 200
    return [s["title"] for s in payload(body)["sections"] if s["fields"]]


def test_dashboard_settings_shows_the_section_only_on_a_boards_repository(dash):
    assert "Azure Boards" not in _form_titles(dash)
    _make_boards(Path(dash.server.cfg.path))
    assert "Azure Boards" in _form_titles(dash)  # the request reloaded the changed pack and user file


def _change(base: str, key: str, value: object) -> dict:
    return {"base_sha256": base, "changes": [{"key": ["azure_boards", key], "value": value}]}


def test_dashboard_save_takes_the_flag_from_the_loaded_config_not_the_text(dash):
    base = payload(dash.get("/api/config")[2])["sha256"]
    status, _, body = dash.post("/api/config/preview", _change(base, "sync_tag", "x"))
    assert status == 400 and b"not a setting this page can change" in body  # a GitHub repository: no such field

    path = Path(dash.server.cfg.path)
    _make_boards(path)
    base = payload(dash.get("/api/config")[2])["sha256"]
    status, _, body = dash.post("/api/config/save", _change(base, "state_on_start", "Active"))
    assert status == 200, body
    assert yaml.safe_load(path.read_text(encoding="utf-8"))["azure_boards"]["state_on_start"] == "Active"
    assert dash.get("/api/info")[0] == 200
    assert dash.server.cfg.azure_boards.state_on_start == "Active"
