"""The read-only rows of the Settings page: every key the form has no field for (spec settings-coverage §2-§4)."""
from __future__ import annotations

import datetime
import json
from pathlib import Path

import pytest

from agentflow import config_edit, config_rows, layers
from agentflow.config import load_config

PACKS = Path(__file__).resolve().parent / "fixtures" / "packs"
PERSONAL = ("github", "azure_devops", "github_enterprise", "gitlab", "gitlab_enterprise", "power", "workspace")
ROW_KEYS = {"key", "label", "why", "state", "value", "block", "entries", "present", "source", "help", "change",
            "decided"}
CUT = "# cut: the value is longer than 8 KB"
ONLY_GATES = 'version: 2\nengine: ">=3,<4"\ngates: {ok: {run: "true"}}\ngate_sets: {setup: [ok], build: [ok], verify: [ok]}\n'


def _pack(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "repo" / ".agentflow" / "config.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _user(text: str) -> Path:
    path = layers.user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _fields(data: dict) -> dict[tuple[str, ...], dict]:
    return {tuple(f["key"]): f for s in data["sections"] for f in s["fields"]}


def _rows(data: dict) -> dict[tuple[str, ...], tuple[str, dict]]:
    found = [(tuple(r["key"]), (s["title"], r)) for s in data["sections"] for r in s["rows"]]
    assert len(found) == len(dict(found)), "a key has two rows"
    return dict(found)


def _built(merged: dict, origins: dict[tuple[str, ...], str]) -> dict[tuple[str, ...], dict]:
    sections = config_rows.repo_rows({}, merged, origins, {}, ())
    return {tuple(r["key"]): r for rows in sections.values() for r in rows}


@pytest.mark.parametrize("pack", ["python", "node", "only gates"])
def test_every_effective_key_is_a_field_or_a_row(tmp_path, pack):
    path = _pack(tmp_path, ONLY_GATES) if pack == "only gates" else PACKS / pack / ".agentflow" / "config.yaml"
    data = config_edit.form_fields(path)
    assert data["load_error"] is None
    rows = _rows(data)
    assert all(set(row) == ROW_KEYS for _, row in rows.values())
    fields = _fields(data)
    assert not set(fields) & set(rows)
    shown = set(fields) | set(rows)
    keys = [tuple(str(part) for part in key) for key in layers.leaf_keys(load_config(path, user=False).merged)]
    assert [k for k in keys if k[0] not in PERSONAL and not any(k[:n] in shown for n in range(1, len(k) + 1))] == []
    assert not [k for k in rows if k[0] in PERSONAL]


def test_a_row_says_what_a_person_reads_and_where_it_comes_from():
    data = config_edit.form_fields(PACKS / "python" / ".agentflow" / "config.yaml")
    section, row = _rows(data)[("agents", "claude", "command")]
    assert section == "Agent: claude"
    assert row["label"] == "Command" and row["why"] == "It decides what the runner runs on this machine."
    assert (row["state"], row["source"], row["present"], row["change"], row["decided"]) == (
        "set", "project", True, "git", True)
    assert isinstance(row["value"], list) and row["block"] is None and row["entries"] is None
    section, gate = next(found for key, found in _rows(data).items() if key[0] == "gates")
    assert section == "Gates and proof" and gate["value"] is None and gate["block"] and gate["entries"] >= 1
    assert _rows(data)[("forge", "host")][1]["source"] == "engine"


def test_an_undecided_key_is_in_other_settings(tmp_cfg):
    data = config_edit.form_fields(tmp_cfg({"ci": {"pol_s": 5}}))
    section, row = _rows(data)[("ci", "pol_s")]
    assert section == "Other settings" and row["decided"] is False and row["change"] == "git"
    assert row["label"] == "ci.pol_s" and row["value"] == 5
    assert row["why"] == "No form field yet: nobody has decided how the Settings page treats this key."
    assert data["sections"][-1]["title"] == "Other settings"
    assert data["groups"][-1] == {"id": "other", "title": "Other"}


def test_an_unset_locked_key_has_a_row(tmp_path):
    rows = _rows(config_edit.form_fields(_pack(tmp_path, ONLY_GATES)))
    section, row = rows[("starter",)]
    assert section == "Project" and row["state"] == "unset" and row["source"] == "unset"
    assert row["value"] is None and row["block"] is None and row["present"] is False
    assert not [k for k in rows if "*" in k or k[0] == "overlays"]  # an entry with `*` gives none


def test_an_azure_boards_section_that_is_off_is_read_only(tmp_cfg):
    data = config_edit.form_fields(tmp_cfg(), boards=False)
    section, row = _rows(data)[("azure_boards", "sync_tag")]
    assert section == "Azure Boards" and row["change"] == "yaml" and row["decided"] is True
    assert row["why"] == "This repository's tracker is not Azure Boards, so it has no effect here."
    assert ("azure_boards", "sync_tag") not in _fields(data)


def test_no_personal_value_or_comment_is_sent(tmp_cfg):
    _user("hitl:\n"
          "  notify: echo SENTINEL_NOTIFY  # SENTINEL_C1\n"
          "  remind_after_h: 7  # SENTINEL_C2\n"
          "github:\n"
          "  token: env:SENTINEL_GH  # SENTINEL_C3\n"
          "gitlab:\n"
          "  connections:  # SENTINEL_C4\n"
          "    - {hostname: SENTINEL-gitlab.example, token: env:SENTINEL_GL}  # SENTINEL_C5\n")
    repo = config_edit.form_fields(tmp_cfg(lambda d: d.get("hitl", {}).pop("notify", None)))
    mine = config_edit.user_form_fields()
    assert repo["load_error"] is None and mine["error"] is None
    assert "SENTINEL" not in json.dumps(repo)
    # Your settings draws your own connection lists, as for the other hosts; no comment or hidden value goes with them
    listed = _fields(mine)[("gitlab", "connections")]["value"]
    assert listed == [{"hostname": "SENTINEL-gitlab.example", "token": "env:SENTINEL_GL"}]
    for hidden in ("SENTINEL_C", "SENTINEL_NOTIFY", "SENTINEL_GH"):
        assert hidden not in json.dumps(mine)
    assert _fields(repo)[("hitl", "remind_after_h")]["value"] == 7  # the user file was read
    on_repo, on_mine = _rows(repo), _rows(mine)
    assert ("gitlab", "connections") not in on_repo
    for key, rows, present in [(("hitl", "notify"), on_repo, False),  # this pack does not state it
                               (("hitl", "notify"), on_mine, True), (("github", "token"), on_mine, True)]:
        row = rows[key][1]
        assert (row["state"], row["source"], row["change"]) == ("hidden", "user", "user")
        assert row["present"] is present
        assert row["value"] is None and row["block"] is None and row["entries"] is None
    assert on_repo[("hitl", "notify")][0] == "Human in the loop"
    assert on_mine[("hitl", "notify")][0] == "Reminders"
    assert _fields(mine)[("gitlab", "enabled")]["present"] is False


def test_a_hidden_row_is_present_when_the_pack_also_states_it(tmp_cfg):
    _user("hitl: {notify: echo SENTINEL_NOTIFY}\n")
    data = config_edit.form_fields(tmp_cfg({"hitl": {"notify": "echo pack"}}))
    row = _rows(data)[("hitl", "notify")][1]
    assert (row["state"], row["source"], row["present"], row["value"]) == ("hidden", "user", True, None)
    assert "SENTINEL" not in json.dumps(data)


def test_your_settings_has_a_row_for_every_personal_key_without_a_field():
    data = config_edit.user_form_fields()
    fields, rows = set(_fields(data)), _rows(data)
    for pattern in layers.USER_KEYS:
        key = tuple(pattern.split("."))
        if "*" not in key:
            assert key in fields or key in rows, pattern
    assert all(set(row) == ROW_KEYS and row["decided"] and row["help"] == "" for _, row in rows.values())
    assert all(row["state"] == "unset" and row["change"] == "user" for _, row in rows.values())


def test_a_map_partly_from_the_user_file_is_hidden():
    merged = {"overlays": {"x": {"a": "kept", "b": "PERSONAL"}}}
    origins = {("overlays", "x", "a"): "project", ("overlays", "x", "b"): "user"}
    row = _built(merged, origins)[("overlays", "x")]
    assert (row["state"], row["source"], row["change"]) == ("hidden", "user", "user")
    assert row["value"] is None and row["block"] is None and row["entries"] is None


def test_a_key_set_below_an_entry_of_the_user_file_is_hidden():
    row = _built({"hitl": {"notify": "PERSONAL"}}, {("hitl",): "user"})[("hitl", "notify")]
    assert row["state"] == "hidden" and row["value"] is None


def test_a_reference_stays_as_written():
    merged = {"conditions": {"security_path": {"paths_changed": "@overlays.security.when_paths"}}}
    row = _built(merged, {("conditions", "security_path"): "project"})[("conditions", "security_path")]
    assert row["block"] == "paths_changed: '@overlays.security.when_paths'\n" and row["entries"] == 1


def test_a_value_json_cannot_carry_is_sent_as_its_text():
    merged = {"made": {"when": datetime.date(2026, 1, 2), "size": float("inf"), "list": [float("-inf"), 1]}}
    rows = _built(merged, {})
    assert rows[("made", "when")]["value"] == "2026-01-02"
    assert rows[("made", "size")]["value"] == ".inf"
    assert rows[("made", "list")]["value"] == ["-.inf", 1]


@pytest.mark.parametrize("run", ["x" * 20000, "é" * 20000, "\n".join(f"line {n}" for n in range(3000))],
                         ids=["one long line", "two-byte characters", "many lines"])
def test_a_long_block_is_cut(run):
    row = _built({"gates": {"big": {"run": run}}}, {("gates", "big"): "project"})[("gates", "big")]
    block = row["block"]
    assert config_rows.BLOCK_MAX - 100 < len(block.encode("utf-8")) <= config_rows.BLOCK_MAX
    assert block.splitlines()[-1] == CUT and "�" not in block
    assert row["entries"] == 1
    if "\n" in run:  # cut at a line end: the last line kept is whole
        assert block.splitlines()[-2].strip().startswith("line ") or block.splitlines()[-2] == ""


def test_a_pack_that_does_not_load_says_why(tmp_path):
    path = _pack(tmp_path, 'version: 2\nengine: ">=3,<4"\ngates: {ok: {run: "true"}}\ngate_sets: {verify: ok}\n'
                           "queue: {human_slot: 3}\n")
    data = config_edit.form_fields(path)
    assert "gate_sets" in data["load_error"]
    assert _fields(data)[("queue", "human_slot")]["value"] == 3
    assert all(f["present"] for f in _fields(data).values())
    rows = _rows(data)
    assert rows[("gates", "ok")][1]["source"] == "project"
    assert all(row["present"] and row["state"] == "set" for _, row in rows.values())


@pytest.mark.parametrize("block", [
    "agents: claude", "agents: [claude]", "agents: true", "lanes: 1", "lanes: feature", "phases: build", "phases: [build]",
    "defaults: 3", "gates: 1", "gate_sets: [a]", "skills: true", "verify: 1", "policy: x", "overlays: 1",
    "project: [a]", "conditions: 1", "guardrails: x", "autonomy: 1", "ci: true", "issues: 1", "queue: 1",
    "dashboard: x", "hitl: [a]", "route: 1", "starter: 5",
])
def test_a_block_of_the_wrong_shape_still_says_why(tmp_path, block):
    """What a pack that does not load is answered with is read from the raw file, whatever shape its blocks have."""
    text = f'version: 2\nengine: ">=3,<4"\n{block}\n'
    data = config_edit.form_fields(_pack(tmp_path, text))
    assert data["load_error"] and data["text"] == text
    assert ("engine",) in _rows(data)  # the file's own values are still listed
    json.dumps(data, allow_nan=False)


def test_lanes_that_are_no_list_give_no_options(tmp_path):
    text = 'version: 2\nengine: ">=3,<4"\nlanes: feature\nissues: {sync_lane: bug}\n'
    data = config_edit.form_fields(_pack(tmp_path, text))
    assert data["load_error"] and _fields(data)[("issues", "sync_lane")]["options"] == []


@pytest.mark.parametrize("text", ["gates: [unclosed\n", "a: &a [*a]\n"], ids=["not YAML", "refused"])
def test_a_file_that_is_not_read_keeps_its_text(tmp_path, text):
    data = config_edit.form_fields(_pack(tmp_path, text))
    assert data["load_error"] and data["text"] == text
    assert data["sections"] == [] and data["groups"] == []


def test_absent_parents_keep_their_fields(tmp_path):
    path = _pack(tmp_path, ONLY_GATES)
    data = config_edit.form_fields(path)
    fields = _fields(data)
    for key in [("dashboard", "agents", "show_exited_min"), ("dashboard", "agents", "idle_warn_min"),
                ("dashboard", "backlog", "sync_base"), ("dashboard", "backlog", "module_lane"),
                ("dashboard", "backlog", "lane_labels")]:
        field = fields[key]
        assert (field["value"], field["present"], field["source"]) == (None, False, "unset"), key
        assert "readonly" not in field
    proposal = config_edit.propose(path, data["sha256"], changes=[{"key": ["dashboard", "agents", "idle_warn_min"],
                                                                   "value": 9}])
    assert not proposal.errors
    config_edit.save(path, proposal)
    assert load_config(path).dashboard["agents"]["idle_warn_min"] == 9


def test_route_mode_is_read_only_without_its_block(tmp_cfg):
    path = tmp_cfg(lambda d: d.pop("route", None))
    data = config_edit.form_fields(path)
    reason = "this pack writes its own phases and has no `route` block; add one in config.yaml"
    assert _fields(data)[("route", "mode")]["readonly"] == reason
    assert "readonly" not in _fields(data)[("checkpoints",)]
    with pytest.raises(config_edit.Refused, match="has no `route` block"):
        config_edit.propose(path, data["sha256"], changes=[{"key": ["route", "mode"], "value": "off"}])


def test_no_row_can_be_saved(tmp_cfg):
    path = tmp_cfg()
    data = config_edit.form_fields(path)
    keys = list(_rows(data))
    assert len(keys) > 50
    for key in keys:
        with pytest.raises(config_edit.Refused):
            config_edit.propose(path, data["sha256"], changes=[{"key": list(key), "value": 1}])
