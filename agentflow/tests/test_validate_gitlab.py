"""GitLab L1, Design §5: what `validate` says about the two GitLab blocks, a parked GitLab repository, the pair
and the all-off rule; issue-283, Design 9: the labels, filed findings and the note on a GitLab forge."""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from conftest import run_git, user_config_file

from agentflow import config_edit, config_validate, integrations, integrations_run, layers, token_store
from agentflow.config import load_config
from agentflow.config_validate import validate

NEEDS_ONE = {
    "gitlab": "GitLab is on, so it needs at least one connection (path, token).",
    "gitlab_enterprise": "GitLab Enterprise is on, so it needs at least one connection (hostname, path, token).",
}
IN_PACK = "is a personal setting a pack may never hold; put it in your user config"
GOOD = {
    "gitlab": {"path": "fabrikam", "token": "env:GL_PAT"},
    "gitlab_enterprise": {"hostname": "gitlab.contoso.com", "path": "fabrikam", "token": "env:GL_PAT"},
}
KINDS = ["gitlab", "gitlab_enterprise"]


def user(github: bool = True, **blocks: dict) -> None:
    """The user file: GitHub's switch and the host blocks given by name."""
    data = {"github": {"enabled": github}, **blocks}
    user_config_file().write_text(yaml.safe_dump(data), encoding="utf-8")


def issues(flow_repo, patch: dict | None = None) -> list[tuple[str, str, str]]:
    """`(level, path, message)` of every issue of the fixture pack."""
    return [(i.level, i.path, i.message) for i in validate(flow_repo.configure(patch), flow_repo.root)]


def at(found: list[tuple[str, str, str]], path: str) -> list[tuple[str, str, str]]:
    return [issue for issue in found if issue[1] == path]


@pytest.mark.parametrize("key", ["enabled", "connections"])
@pytest.mark.parametrize("kind", KINDS)
def test_a_pack_may_not_hold_a_personal_key(flow_repo, kind, key):
    user()  # the user file sets neither key
    value = True if key == "enabled" else [GOOD[kind]]
    found = issues(flow_repo, {kind: {key: value}})
    assert at(found, f"{kind}.{key}") == [("error", f"{kind}.{key}", IN_PACK)]


@pytest.mark.parametrize("kind", KINDS)
def test_shapes_are_checked_with_the_switch_off(flow_repo, kind):
    user(**{kind: {"enabled": False, "connections": [dict(GOOD[kind], path="a//b")]}})
    found = issues(flow_repo)
    assert [(level, path) for level, path, _ in found if path.startswith(kind)] == [
        ("error", f"{kind}.connections[0].path")]


def test_a_number_as_a_path_is_an_error(flow_repo):
    user_config_file().write_text("gitlab:\n  connections:\n    - path: 2024\n      token: file\n", encoding="utf-8")
    assert at(issues(flow_repo), "gitlab.connections[0].path") == [
        ("error", "gitlab.connections[0].path", "is required and must be a string")]


@pytest.mark.parametrize("kind", KINDS)
def test_on_with_no_connection(flow_repo, kind):
    wanted = [("error", f"{kind}.connections", NEEDS_ONE[kind])]
    user(**{kind: {"enabled": True, "connections": []}})
    assert at(issues(flow_repo), f"{kind}.connections") == wanted
    user(**{kind: {"enabled": True}})  # the list is absent
    assert at(issues(flow_repo), f"{kind}.connections") == wanted
    user(**{kind: {"enabled": False, "connections": []}})
    assert at(issues(flow_repo), f"{kind}.connections") == []


def test_a_hostname_github_enterprise_also_has(flow_repo):
    ghe = {"hostname": "gitlab.contoso.com", "organization": "fabrikam", "token": "env:GHE_PAT"}
    other = dict(GOOD["gitlab_enterprise"], hostname="gitlab.fabrikam.com")
    user(github_enterprise={"enabled": False, "connections": [ghe]},
         gitlab_enterprise={"enabled": False, "connections": [other, GOOD["gitlab_enterprise"]]})
    found = [(level, path) for level, path, _ in issues(flow_repo) if path.startswith("gitlab_enterprise")]
    assert found == [("error", "gitlab_enterprise.connections[1].hostname")]


@pytest.mark.parametrize("kind", KINDS)
def test_keychain_without_a_tool(flow_repo, monkeypatch, kind):
    path = f"{kind}.connections[0].token"
    monkeypatch.setattr(token_store, "platform_name", lambda: "win32")
    user(**{kind: {"enabled": True, "connections": [dict(GOOD[kind], token="keychain")]}})
    assert at(issues(flow_repo), path) == [
        ("error", path, "token: keychain is not supported on native Windows; use env:NAME or file")]
    user(**{kind: {"enabled": False, "connections": [dict(GOOD[kind], token="keychain")]}})
    assert at(issues(flow_repo), path) == []
    user(**{kind: {"enabled": True, "connections": [dict(GOOD[kind], token="file")]}})
    assert at(issues(flow_repo), path) == []


def test_all_five_off(flow_repo):
    user(github=False, **{name: {"enabled": False} for name in integrations.HOSTS if name != "github"})
    # the path also carries the parked line and the "GitHub is off" note, so count this one error
    assert issues(flow_repo).count(("error", "github.enabled", integrations.BOTH_OFF)) == 1


@pytest.mark.parametrize("kind", KINDS)
def test_only_a_gitlab_switch_on_is_not_all_off(flow_repo, kind):
    user(github=False, **{kind: {"enabled": True, "connections": [GOOD[kind]]}})
    assert ("error", "github.enabled", integrations.BOTH_OFF) not in issues(flow_repo)


# --------------------------------------------------------------------------- a GitLab repository

PAIR_GITLAB = ("a GitLab forge and tracker go only with each other; for a repository on GitLab, leave forge.host and "
               "tracker.kind at auto or set both to the same GitLab host")
URLS = {"gitlab": "https://gitlab.com/fabrikam/app.git",
        "gitlab_enterprise": "https://gitlab.contoso.com/fabrikam/app.git"}


def on_gitlab(flow_repo, monkeypatch, kind: str) -> dict:
    """`flow_repo` with a GitLab `origin`; the pack sits outside the repository, so it names the forge itself."""
    monkeypatch.setattr(integrations_run, "_ORIGINS", {})  # the origin is read once per path per process
    run_git(flow_repo.root, "remote", "set-url", "origin", URLS[kind])
    return {"forge": {"host": kind}}


@pytest.mark.parametrize("kind", KINDS)
def test_a_parked_repository(flow_repo, monkeypatch, kind):
    patch = on_gitlab(flow_repo, monkeypatch, kind)
    user(**{kind: {"enabled": False, "connections": [GOOD[kind]]}})
    assert at(issues(flow_repo, patch), f"{kind}.enabled") == [
        ("error", f"{kind}.enabled", integrations.PARKED_LINE[kind])]
    user(**{kind: {"enabled": True, "connections": [dict(GOOD[kind], path="elsewhere")]}})
    assert at(issues(flow_repo, patch), f"{kind}.connections") == [
        ("error", f"{kind}.connections", integrations.NO_GITLAB_CONNECTION_LINE[kind])]
    user(**{kind: {"enabled": True, "connections": [GOOD[kind]]}})
    found = issues(flow_repo, patch)
    assert at(found, f"{kind}.enabled") == at(found, f"{kind}.connections") == []


@pytest.mark.parametrize("kind", KINDS)
def test_a_wrong_pair_is_reported_once(flow_repo, monkeypatch, kind):
    patch = {**on_gitlab(flow_repo, monkeypatch, kind), "tracker": {"kind": "github"}}
    user(**{kind: {"enabled": True, "connections": [GOOD[kind]]}})
    found = issues(flow_repo, patch)
    assert at(found, "tracker.kind") == [("error", "tracker.kind", PAIR_GITLAB)]
    assert [path for _, path, message in found if message == PAIR_GITLAB] == ["tracker.kind"]


@pytest.mark.parametrize("kind", KINDS)
def test_a_right_pair_is_no_error(flow_repo, monkeypatch, kind):
    patch = {**on_gitlab(flow_repo, monkeypatch, kind), "tracker": {"kind": kind}}
    user(**{kind: {"enabled": True, "connections": [GOOD[kind]]}})
    found = issues(flow_repo, patch)
    assert at(found, "forge.host") == at(found, "tracker.kind") == []


# --------------------------------------------------------------------------- what a later slice builds (issue-280, C8)

BACKLOG = {"work_source": {"kind": "backlog", "path": "backlog.yml"}}  # claims on and `claim_ref: refs` by default
LATER = [
    ("backlog.claim_ref", BACKLOG,
     "must be branch on a GitLab forge: GitLab does not document that it keeps refs/agentflow/claims over git"),
]
LATER_PATHS = [path for path, _, _ in LATER]


def errors_at(found: list[tuple[str, str, str]], path: str) -> list[tuple[str, str, str]]:
    return [issue for issue in at(found, path) if issue[0] == "error"]


@pytest.mark.parametrize("path, patch, message", LATER)
@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("kind", KINDS)
def test_what_a_later_slice_builds_is_an_error(flow_repo, monkeypatch, kind, on, path, patch, message):
    patch = {**on_gitlab(flow_repo, monkeypatch, kind), **patch}
    user(**{kind: {"enabled": on, "connections": [GOOD[kind]]}})
    assert errors_at(issues(flow_repo, patch), path) == [("error", path, message)]


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("kind", KINDS)
def test_auto_merge_and_keep_mergeable_are_no_error(flow_repo, monkeypatch, kind, on):
    patch = {**on_gitlab(flow_repo, monkeypatch, kind), "ci": {"auto_merge": ["bug"], "keep_mergeable": ["bug"]}}
    user(**{kind: {"enabled": on, "connections": [GOOD[kind]]}})
    found = issues(flow_repo, patch)
    assert errors_at(found, "ci.auto_merge") == errors_at(found, "ci.keep_mergeable") == []


@pytest.mark.parametrize("path, patch, message", LATER)
def test_the_same_settings_are_fine_on_github(flow_repo, path, patch, message):
    user()
    assert message not in [text for _, _, text in issues(flow_repo, patch)]


def engine_workflow(data: dict) -> None:  # only such a pack gets the engine's `autonomy` block, so its default
    for key in layers.WORKFLOW_KEYS:
        data.pop(key, None)


@pytest.mark.parametrize("from_default", [False, True])
@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("kind", KINDS)
def test_residual_findings_issue_is_valid(flow_repo, monkeypatch, kind, on, from_default):
    patch = on_gitlab(flow_repo, monkeypatch, kind)
    user(**{kind: {"enabled": on, "connections": [GOOD[kind]]}})
    if from_default:
        cfg = flow_repo.configure(patch, edit=engine_workflow)
        assert "residual_findings" not in Path(cfg.path).read_text(encoding="utf-8")  # the key isn't in the pack
    else:
        cfg = flow_repo.configure({**patch, "autonomy": {"residual_findings": "issue"}})
    assert cfg.autonomy["residual_findings"] == "issue"
    found = [(i.level, i.path, i.message) for i in validate(cfg, flow_repo.root)]
    assert errors_at(found, "autonomy.residual_findings") == []


@pytest.mark.parametrize("mode", ["human", "carry", "issue"])
@pytest.mark.parametrize("kind", KINDS)
def test_a_gitlab_pack_with_the_two_lines_is_clean(flow_repo, monkeypatch, kind, mode):
    patch = {**on_gitlab(flow_repo, monkeypatch, kind), **BACKLOG, "autonomy": {"residual_findings": mode},
             "backlog": {"claim_ref": "branch"}}
    user(**{kind: {"enabled": True, "connections": [GOOD[kind]]}})
    found = issues(flow_repo, patch)
    paths = [*LATER_PATHS, "autonomy.residual_findings"]
    assert [issue for path in paths for issue in errors_at(found, path)] == []


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("kind", KINDS)
def test_the_page_saves_issue_on_a_gitlab_pack(flow_repo, monkeypatch, kind, on):
    patch = {**on_gitlab(flow_repo, monkeypatch, kind), "autonomy": {"residual_findings": "human"}}
    user(**{kind: {"enabled": on, "connections": [GOOD[kind]]}})
    path = Path(flow_repo.configure(patch).path)
    _, sha = config_edit.read(path)
    change = {"key": ["autonomy", "residual_findings"], "value": "issue"}
    proposal = config_edit.propose(path, sha, changes=[change], repo=flow_repo.root)
    if not on:  # a parked repository saves nothing: its own line is then the only error
        assert [i.path for i in proposal.errors] == [f"{kind}.enabled"]
        return
    assert proposal.errors == []
    config_edit.save(path, proposal)
    assert load_config(path).autonomy["residual_findings"] == "issue"


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("kind", KINDS)
def test_ci_may_be_the_verify_evidence(flow_repo, monkeypatch, kind, on):
    patch = {**on_gitlab(flow_repo, monkeypatch, kind), "verify": {"evidence": "ci", "ci_checks": ["test"]}}
    user(**{kind: {"enabled": on, "connections": [GOOD[kind]]}})
    found = issues(flow_repo, patch)
    assert errors_at(found, "verify.evidence") == [] and errors_at(found, "verify.ci_checks") == []


@pytest.mark.parametrize("kind", KINDS)
def test_ci_evidence_still_needs_a_named_check(flow_repo, monkeypatch, kind):
    patch = {**on_gitlab(flow_repo, monkeypatch, kind), "verify": {"evidence": "ci", "ci_checks": []}}
    user(**{kind: {"enabled": True, "connections": [GOOD[kind]]}})
    found = issues(flow_repo, patch)
    assert errors_at(found, "verify.evidence") == []
    assert errors_at(found, "verify.ci_checks") == [
        ("error", "verify.ci_checks", "evidence: ci needs at least one non-empty check name to wait for")]


@pytest.mark.parametrize("change", [
    {**BACKLOG, "backlog": {"claims": False}},
    {"work_source": {"kind": "capability_map", "path": "docs/specs/CAPABILITY-MAP.md"}},
])
@pytest.mark.parametrize("kind", KINDS)
def test_the_claim_rule_needs_claims_on_a_backlog_pack(flow_repo, monkeypatch, kind, change):
    patch = {**on_gitlab(flow_repo, monkeypatch, kind), **change}
    user(**{kind: {"enabled": True, "connections": [GOOD[kind]]}})
    assert errors_at(issues(flow_repo, patch), "backlog.claim_ref") == []


@pytest.mark.parametrize("kind", KINDS)
def test_the_vuln_lane_is_refused(flow_repo, monkeypatch, kind):
    patch = {**on_gitlab(flow_repo, monkeypatch, kind), "lanes": ["feature", "bug", "vuln"],
             "vuln": {"sync": True, "dependency_review": True}}
    user(**{kind: {"enabled": True, "connections": [GOOD[kind]]}})  # GitHub is on: the texts name the forge
    found = issues(flow_repo, patch)
    for path, message in (
        ("lanes", "the vuln lane needs GitHub (Dependabot and its advisories); remove vuln from lanes on a GitLab "
                  "forge."),
        ("vuln.sync", "vuln.sync needs GitHub's Dependabot alerts; set it to false on a GitLab forge."),
        ("vuln.dependency_review", "vuln.dependency_review needs GitHub's dependency review; set it to false on a "
                                   "GitLab forge."),
    ):
        assert found.count(("error", path, message)) == 1, (path, at(found, path))


# --------------------------------------------------------------------------- the issue keys (issue-283, Design 9)


@pytest.mark.parametrize("path, block", [
    ("issues.in_progress_label", {"in_progress_label": "doing,now"}),
    ("issues.sync_label", {"sync_label": "ready,now"}),
    ("issues.lane_labels.bug,ui", {"lane_labels": {"bug,ui": "bug"}}),
    ("issues.epic_labels", {"epic_labels": ["epic", "big,rock"]}),
])
@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("kind", KINDS)
def test_a_label_gitlab_cannot_take(flow_repo, monkeypatch, kind, on, path, block):
    patch = {**on_gitlab(flow_repo, monkeypatch, kind), "issues": block}
    user(**{kind: {"enabled": on, "connections": [GOOD[kind]]}})
    found = errors_at(issues(flow_repo, patch), path)
    assert len(found) == 1 and "comma" in found[0][2], found


@pytest.mark.parametrize("word, refused", [("None", True), ("none", True), ("Any", True), ("ANY", True),
                                           ("anything", False)])
@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("kind", KINDS)
def test_words_gitlab_reads_as_a_filter(flow_repo, monkeypatch, kind, on, word, refused):
    patch = {**on_gitlab(flow_repo, monkeypatch, kind), "issues": {"sync_label": word}}
    user(**{kind: {"enabled": on, "connections": [GOOD[kind]]}})
    found = errors_at(issues(flow_repo, patch), "issues.sync_label")
    assert len(found) == int(refused), found
    assert all("any label" in message for _, _, message in found)


@pytest.mark.parametrize("on", [True, False])
def test_github_keeps_its_rules(flow_repo, on):
    user(github=on)
    found = issues(flow_repo, {"issues": {"epic_labels": ["big,rock"], "sync_label": "Any"}})
    assert errors_at(found, "issues.epic_labels") == errors_at(found, "issues.sync_label") == []


def notes_at(found: list[tuple[str, str, str]], path: str) -> list[str]:
    return [message for level, _, message in at(found, path) if level == "note"]


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("kind", KINDS)
def test_the_note_when_github_is_off(flow_repo, monkeypatch, kind, on):
    patch = on_gitlab(flow_repo, monkeypatch, kind)
    user(github=False, **{kind: {"enabled": on, "connections": [GOOD[kind]]}})
    [note] = notes_at(issues(flow_repo, patch), "github.enabled")
    assert "issues." not in note and "findings" not in note
    assert "`vuln.*`" in note


def test_the_note_on_github_is_unchanged(flow_repo):
    user(github=False)
    assert notes_at(issues(flow_repo), "github.enabled") == [
        "GitHub is off: the vuln lane, GitHub issue cards, the Dependabot sync and residual findings filed as GitHub "
        "issues are off here, so `issues.*` and `vuln.*` are not checked."]


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("kind", KINDS)
def test_the_vuln_keys_stay_unchecked_on_gitlab(flow_repo, monkeypatch, kind, on):
    calls = []
    monkeypatch.setattr(config_validate._Validator, "vuln", lambda self: calls.append(self.cfg.hosts.forge))
    user(**{kind: {"enabled": on, "connections": [GOOD[kind]]}})
    issues(flow_repo)  # the GitHub pack first, so the spy is known to be in place
    assert calls == ["github"]
    issues(flow_repo, on_gitlab(flow_repo, monkeypatch, kind))
    assert calls == ["github"]
