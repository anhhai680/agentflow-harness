"""One Settings group per code host (spec settings-coverage §6, contract C4)."""
from __future__ import annotations

from pathlib import Path

import pytest

from agentflow import config_edit, config_groups
from agentflow.integrations import Hosts

PACK = Path(__file__).resolve().parent / "fixtures" / "packs" / "python" / ".agentflow" / "config.yaml"
# (hosts, whether the Azure Boards section is a form)
SHAPES = {
    "github": (Hosts("github", "github"), False),
    "azure devops": (Hosts("azure_repos", "azure_boards"), True),
    "gitlab": (Hosts("gitlab", "gitlab"), False),
    "github with boards": (Hosts("github", "azure_boards"), True),
}
HOST_GROUPS = ("github", "azure", "gitlab")
# The issues keys an Azure Boards tracker reads too, in catalog order.
BOARDS_READS = [("issues", "comment"), ("issues", "sync_lane")]


def _form(shape: str) -> dict:
    hosts, boards = SHAPES[shape]
    return config_edit.form_fields(PACK, boards=boards, hosts=hosts)


def _keys(section: dict) -> list[tuple[str, ...]]:
    return [tuple(item["key"]) for item in [*section["fields"], *section["rows"]]]


def _section(data: dict, title: str) -> dict:
    return next(s for s in data["sections"] if s["title"] == title)


def test_no_key_is_listed_twice_or_lost():
    listed = {shape: [k for s in _form(shape)["sections"] for k in _keys(s)] for shape in SHAPES}
    for shape, keys in listed.items():
        assert len(keys) == len(set(keys)), shape
        assert set(keys) == set(listed["github"]), shape
    assert {("issues", "sync_lane"), ("azure_boards", "sync_tag"), ("ci", "poll_s")} <= set(listed["github"])


@pytest.mark.parametrize("shape", SHAPES)
def test_each_host_has_its_own_group(shape):
    data = _form(shape)
    ids = [g["id"] for g in data["groups"]]
    assert [i for i in ids if i in ("memory", "host", *HOST_GROUPS, "dashboard")] == [
        "memory", "host", "github", "azure", "gitlab", "dashboard"]
    assert ids[:2] == ["runs", "gates"]
    by_key = {k: s["group"] for s in data["sections"] for k in _keys(s)}
    assert {g for k, g in by_key.items() if k[0] == "azure_boards"} == {"azure"}
    assert not {k: g for k, g in by_key.items() if k[0] in ("ci", "forge", "tracker") and g in HOST_GROUPS}
    assert by_key[("forge", "host")] == by_key[("tracker", "kind")] == by_key[("ci", "poll_s")] == "host"
    assert {g["id"]: g["used"] for g in data["groups"] if "used" in g} == {
        g: g in config_groups.used(SHAPES[shape][0]) for g in HOST_GROUPS}


def test_an_empty_host_group_still_has_a_section():
    data = _form("github")
    gitlab = [s for s in data["sections"] if s["group"] == "gitlab"]
    assert gitlab == [{"title": "GitLab", "id": "gitlab", "group": "gitlab", "note": "", "fields": [], "rows": []}]
    assert {"id": "gitlab", "title": "GitLab", "used": False} in data["groups"]


@pytest.mark.parametrize("shape", SHAPES)
def test_issues_follow_the_tracker(shape):
    data = _form(shape)
    tracker = SHAPES[shape][0].tracker
    issues = _section(data, "Issues")
    assert issues["group"] == ("gitlab" if tracker == "gitlab" else "github")
    assert issues["note"].endswith("on GitLab." if tracker == "gitlab" else "on GitHub.")
    for key in BOARDS_READS:
        holder = next(s for s in data["sections"] if key in _keys(s))
        assert holder["title"] == ("Azure Boards" if tracker == "azure_boards" else "Issues"), key
    if tracker == "azure_boards":
        last = _section(data, "Azure Boards")["fields"][-2:]
        assert [tuple(f["key"]) for f in last] == BOARDS_READS


def test_what_boards_reads_is_in_azure_boards_when_the_switch_is_off():
    data = config_edit.form_fields(PACK, boards=False, hosts=Hosts("github", "azure_boards"))
    assert [tuple(f["key"]) for f in _section(data, "Azure Boards")["fields"]] == BOARDS_READS


def test_what_boards_reads_makes_the_azure_boards_section_when_there_is_none():
    moved = [{"key": list(key)} for key in BOARDS_READS]
    sections = [{"title": "Issues", "note": "n", "fields": moved, "rows": []}]
    arranged = config_groups.by_host(sections, Hosts("azure_repos", "azure_boards"))
    assert [s["title"] for s in arranged] == ["Azure Boards", "GitHub", "GitLab"]  # the emptied Issues goes
    assert arranged[0]["fields"] == moved
    assert sections[0]["fields"] == moved, "the input is not changed"


def test_used_groups():
    for forge, tracker, expected in (
            ("github", "github", {"github"}), ("azure_repos", "azure_boards", {"azure"}),
            ("gitlab", "gitlab", {"gitlab"}), ("github", "azure_boards", {"github", "azure"}),
            ("github_enterprise", "github_enterprise", {"github"}),
            ("gitlab_enterprise", "gitlab_enterprise", {"gitlab"})):
        assert config_groups.used(Hosts(forge, tracker)) == expected


@pytest.mark.parametrize("shape", SHAPES)
def test_section_ids_are_unchanged(shape):
    ids = {s["title"]: s["id"] for s in _form(shape)["sections"]}
    assert (ids["CI"], ids["Issues"], ids["Vulnerabilities"], ids["Azure Boards"]) == (
        "ci", "issues", "vulnerabilities", "azure-boards")


@pytest.mark.parametrize("shape", SHAPES)
def test_a_group_holds_at_most_30_fields(shape):
    data = _form(shape)
    for group in data["groups"]:
        assert sum(len(s["fields"]) for s in data["sections"] if s["group"] == group["id"]) <= 30, group["id"]
