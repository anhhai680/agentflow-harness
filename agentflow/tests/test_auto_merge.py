"""The pure auto-merge rules: eligibility, the pre-merge table, the merge argv."""

from __future__ import annotations

import types
from dataclasses import replace
from pathlib import Path

import pytest
import test_ci
import test_conformance
import test_vuln_lane
from conftest import run_git
from test_ci import PASS, PIPE, go, position, to_ship

from agentflow import (
    auto_merge,
    ci_evidence,
    ci_lane,
    forge_github,
    overlays,
    reverts,
    reverts_run,
    run_control,
    worktree_cleanup_run,
)
from agentflow.forge import MergeState
from agentflow.gitops import GitError, PushRejected
from agentflow.hitl import approve
from agentflow.pipeline import RunOptions, advance

pytestmark = pytest.mark.usefixtures("eligible_rates")  # a lane that lists `ci.auto_merge` needs its revert rate

URL = "https://github.com/o/r/pull/42"
SHA = "a" * 40
CONFORMED = {"type": "conformance_checked", "passed": True}
MINOR_TRIAGE = {
    "type": "triage_rendered",
    "key": "define/triage",
    "facts": {"bump": "minor", "current_version": "2.31.0", "target_version": "2.32.0"},
}
MAJOR_TRIAGE = {
    "type": "triage_rendered",
    "key": "define/triage",
    "facts": {"bump": "major", "current_version": "2.31.0", "target_version": "3.0.0"},
}


def _clean(n: int) -> list[reverts.Counted]:
    return [reverts.Counted(f"r{i}", reverts.CLEAN, False, float(i)) for i in range(n)]


OK = reverts.rate("feature", _clean(20), 0.05, listed=True)
FEW = reverts.rate("feature", _clean(19), 0.05, listed=True)
DOORS = {"excluded": [], "rate": OK}


def _cfg(host="github", **ci):
    return types.SimpleNamespace(
        ci=ci, verify=types.SimpleNamespace(ci_paths=None), hosts=types.SimpleNamespace(forge=host)
    )


def test_unlisted_lane_is_none():
    assert auto_merge.eligibility(_cfg(auto_merge=["bug"]), [], "feature", False, [], **DOORS) is None
    assert auto_merge.eligibility(_cfg(), [], "bug", False, [], **DOORS) is None


def test_eligibility_order():
    cfg = _cfg(auto_merge=["feature", "vuln"])
    assert auto_merge.eligibility(cfg, [], "feature", True, [], **DOORS) == "conformance"
    assert auto_merge.eligibility(cfg, [CONFORMED], "feature", True, [], **DOORS) == "security_path"
    vuln = [MINOR_TRIAGE, CONFORMED]
    assert auto_merge.eligibility(cfg, vuln, "vuln", False, ["src/a.py"], **DOORS) == "vuln_code_change"
    assert auto_merge.eligibility(cfg, vuln, "vuln", False, [], **DOORS) == ""
    with_hitl = [CONFORMED, {"type": "hitl_approved", "kind": "new_advisory"}]
    assert auto_merge.eligibility(cfg, with_hitl, "feature", False, [], **DOORS) == "human_override"
    with_constraint = [CONFORMED, {"type": "constraint_approved"}]
    assert auto_merge.eligibility(cfg, with_constraint, "feature", False, [], **DOORS) == "human_override"
    assert auto_merge.eligibility(cfg, [CONFORMED], "feature", False, [], **DOORS) == ""


def test_eligibility_doors_order():
    cfg = _cfg(auto_merge=["feature", "vuln"])
    ci_yml = [".github/workflows/ci.yml"]
    assert auto_merge.eligibility(cfg, [CONFORMED], "feature", True, [], excluded=["x"], rate=OK) == "security_path"
    assert (
        auto_merge.eligibility(cfg, [MINOR_TRIAGE, CONFORMED], "vuln", False, ["src/a.py"], excluded=ci_yml, rate=OK)
        == "excluded_path"
    )
    assert auto_merge.eligibility(cfg, [CONFORMED], "feature", False, [], excluded=ci_yml, rate=OK) == "excluded_path"
    override = [CONFORMED, {"type": "constraint_approved"}]
    assert auto_merge.eligibility(cfg, override, "feature", False, [], excluded=[], rate=OK) == "human_override"
    assert auto_merge.eligibility(cfg, override, "feature", False, [], excluded=[], rate=FEW) == "human_override"
    assert auto_merge.eligibility(cfg, [CONFORMED], "feature", False, [], excluded=[], rate=FEW) == "revert_rate"
    assert auto_merge.eligibility(cfg, [CONFORMED], "feature", False, [], excluded=[], rate=None) == "revert_rate"
    assert auto_merge.eligibility(_cfg(auto_merge=["bug"]), [CONFORMED], "feature", False, [], excluded=[], rate=None) is None


def test_eligibility_doors_are_keyword_only_with_no_default():
    cfg = _cfg(auto_merge=["feature"])
    with pytest.raises(TypeError):
        auto_merge.eligibility(cfg, [], "feature", False, [])
    with pytest.raises(TypeError):
        auto_merge.eligibility(cfg, [], "feature", False, [], [], OK)


def test_a_run_with_queued_findings_never_auto_merges():
    cfg = _cfg(auto_merge=["feature"])
    queued = {"type": "findings_queued", "phase": "review", "findings": [{"digest": "a" * 12}]}
    assert auto_merge.eligibility(cfg, [queued, CONFORMED], "feature", False, [], **DOORS) == "findings_filed"
    assert auto_merge.eligibility(cfg, [queued], "feature", True, [], **DOORS) == "findings_filed"  # before conformance
    assert auto_merge.eligibility(_cfg(auto_merge=["bug"]), [queued, CONFORMED], "feature", False, [], **DOORS) is None
    assert "findings_filed" in auto_merge.SKIP_REASONS


def test_latest_conformance_wins():
    cfg = _cfg(auto_merge=["feature"])
    events = [CONFORMED, {"type": "conformance_checked", "passed": False}]
    assert auto_merge.eligibility(cfg, events, "feature", False, [], **DOORS) == "conformance"


def test_other_approvals_are_not_overrides():
    cfg = _cfg(auto_merge=["feature"])
    events = [CONFORMED, {"type": "hitl_approved", "kind": "blocked"}]
    assert auto_merge.eligibility(cfg, events, "feature", False, [], **DOORS) == ""


def test_exclusions():
    floor = ci_evidence.effective_ci_paths(None, "github")
    cfg = _cfg(auto_merge_exclude=["deploy/**", floor[0]])
    assert auto_merge.exclusions(cfg) == [*floor, "deploy/**"]
    assert auto_merge.exclusions(_cfg(auto_merge_exclude=None)) == floor
    azure = auto_merge.exclusions(_cfg(host="azure_repos", auto_merge_exclude=None))
    assert set(ci_evidence.AZURE_CI_PATHS_FLOOR) <= set(azure)
    assert azure == ci_evidence.effective_ci_paths(None, "azure_repos")
    pack = types.SimpleNamespace(
        ci={"auto_merge_exclude": ["deploy/**"]},
        verify=types.SimpleNamespace(ci_paths=["build/**"]),
        hosts=types.SimpleNamespace(forge="github"),
    )
    assert auto_merge.exclusions(pack) == [*ci_evidence.effective_ci_paths(["build/**"], "github"), "deploy/**"]


def test_skip_detail():
    assert auto_merge.skip_detail("excluded_path", ["a", "b"], None) == "a, b"
    assert auto_merge.skip_detail("revert_rate", [], FEW) == reverts.detail(FEW)
    assert auto_merge.skip_detail("revert_rate", [], None) == "revert rate unknown (git log unreadable)"
    assert auto_merge.skip_detail("conformance", [], FEW) == ""


def _state(mergeable="MERGEABLE", merge_state="CLEAN", state="OPEN"):
    return MergeState(mergeable, merge_state, SHA, "T", 42, state)


@pytest.mark.parametrize(
    ("state", "contained", "want"),
    [
        (_state("CONFLICTING", "DIRTY", "MERGED"), True, ("skip", "closed", "MERGED")),
        (_state(state="CLOSED"), True, ("skip", "closed", "CLOSED")),
        (_state("CONFLICTING", "DIRTY"), True, ("sync", "conflicts", "")),
        (_state("MERGEABLE", "DIRTY"), True, ("sync", "conflicts", "")),
        (_state("CONFLICTING", "BLOCKED"), False, ("sync", "conflicts", "")),
        (_state("MERGEABLE", "CLEAN"), False, ("sync", "base_moved", "")),
        (_state("MERGEABLE", "BLOCKED"), True, ("skip", "blocked", "")),
        (_state("MERGEABLE", "UNSTABLE"), True, ("skip", "unstable", "")),
        (_state("MERGEABLE", "CLEAN"), True, ("merge", "", "")),
        (_state("MERGEABLE", "HAS_HOOKS"), True, ("merge", "", "")),
        (_state("MERGEABLE", "BEHIND"), True, ("skip", "unknown", "MERGEABLE/BEHIND")),
        (_state("UNKNOWN", "UNKNOWN"), True, ("skip", "unknown", "UNKNOWN/UNKNOWN")),
        (_state("MERGEABLE", "DRAFT"), True, ("skip", "unknown", "MERGEABLE/DRAFT")),
        (_state("UNKNOWN", "CLEAN"), True, ("skip", "unknown", "UNKNOWN/CLEAN")),
    ],
)
def test_pre_merge_rows(state, contained, want):
    assert tuple(auto_merge.pre_merge(state, contained)) == want


def test_pre_merge_wait_rows():
    assert auto_merge.pre_merge(_state(merge_state="FAILING"), True) == auto_merge.Action("wait", "failing")
    assert auto_merge.pre_merge(_state(merge_state="PENDING"), True) == auto_merge.Action("wait", "pending")
    assert auto_merge.WAIT_REASONS == ("failing", "pending")


def test_pre_merge_wait_rows_order():
    assert auto_merge.pre_merge(_state(merge_state="FAILING", mergeable="CONFLICTING"), True).kind == "sync"
    assert auto_merge.pre_merge(_state(merge_state="PENDING"), False) == auto_merge.Action("sync", "base_moved")
    assert auto_merge.pre_merge(_state(merge_state="FAILING", state="MERGED"), True).reason == "closed"


def test_skip_reasons():
    assert "failing" not in auto_merge.SKIP_REASONS and "pending" not in auto_merge.SKIP_REASONS
    assert auto_merge.SKIP_REASONS[-4:] == ("closed", "excluded_path", "revert_rate", "vuln_major_bump")


def test_vuln_major_bump_door():
    cfg = _cfg(auto_merge=["vuln"])
    # the major-bump door beats the code-change door
    got = auto_merge.eligibility(cfg, [MAJOR_TRIAGE, CONFORMED], "vuln", False, ["src/a.py"], **DOORS)
    assert got == "vuln_major_bump"
    # no triage at all is a major bump, and the door beats findings_filed
    queued = {"type": "findings_queued", "phase": "review", "findings": [{"digest": "a" * 12}]}
    assert auto_merge.eligibility(cfg, [queued, CONFORMED], "vuln", False, [], **DOORS) == "vuln_major_bump"
    assert auto_merge.eligibility(cfg, [CONFORMED], "vuln", False, [], **DOORS) == "vuln_major_bump"
    # the door is for the vuln lane only
    assert auto_merge.eligibility(_cfg(auto_merge=["feature"]), [CONFORMED], "feature", False, [], **DOORS) == ""
    assert auto_merge.eligibility(_cfg(auto_merge=["bug"]), [CONFORMED], "vuln", False, [], **DOORS) is None
    assert auto_merge.skip_detail("vuln_major_bump", [], None) == ""


def test_vuln_major_bump_uses_the_last_triage():
    cfg = _cfg(auto_merge=["vuln"])
    major_then_minor = [MAJOR_TRIAGE, MINOR_TRIAGE, CONFORMED]
    minor_then_major = [MINOR_TRIAGE, MAJOR_TRIAGE, CONFORMED]
    assert auto_merge.eligibility(cfg, major_then_minor, "vuln", False, [], **DOORS) == ""
    assert auto_merge.eligibility(cfg, minor_then_major, "vuln", False, [], **DOORS) == "vuln_major_bump"


def test_merge_args_squash():
    got = forge_github.merge_args("squash", URL, SHA, "Fix x", 42, "Co-Authored-By: A <a@b>")
    assert got == [
        "pr", "merge", URL, "--squash", "--match-head-commit", SHA,
        "--subject=Fix x (#42)", "--body=Co-Authored-By: A <a@b>",
    ]  # fmt: skip


def test_merge_args_rebase_has_no_subject():
    got = forge_github.merge_args("rebase", URL, SHA, "Fix x", 42, "Co-Authored-By: A <a@b>")
    assert got == ["pr", "merge", URL, "--rebase", "--match-head-commit", SHA]


def test_merge_args_title_is_one_element():
    got = forge_github.merge_args("merge", URL, SHA, "--admin\n; rm -rf ~", 1, "T")
    assert len([a for a in got if a.startswith("--subject=")]) == 1
    assert not {"--admin", "--auto", "--delete-branch"} & set(got)


def test_merge_args_refuses_bad_input():
    with pytest.raises(ValueError):
        forge_github.merge_args("admin", URL, SHA, "T", 1, "")
    with pytest.raises(ValueError):
        forge_github.merge_args("squash", URL, "HEAD", "T", 1, "")


def test_merged_here():
    assert auto_merge.merged_here([{"type": "pr_merged"}])
    assert auto_merge.merged_here(
        [{"type": "auto_merge_skipped", "reason": "closed", "detail": "MERGED"}]
    )
    assert not auto_merge.merged_here(
        [{"type": "auto_merge_skipped", "reason": "closed", "detail": "CLOSED"}]
    )
    assert not auto_merge.merged_here([])


def test_method_and_listed():
    assert auto_merge.method(_cfg()) == "squash"
    assert auto_merge.method(_cfg(merge_method="rebase")) == "rebase"
    assert auto_merge.listed(_cfg(auto_merge=["bug"]), "bug")
    assert not auto_merge.listed(_cfg(auto_merge=None), "bug")


# --------------------------------------------------------------------------- the merge in the `ci` step

gh = test_ci.gh
notified = test_ci.notified
ci_gh = test_conformance.ci_gh


def merging(*lanes: str) -> dict:
    return {**PIPE, "ci": {**PIPE["ci"], "auto_merge": list(lanes)}}


def merging_at_finish(*lanes: str) -> dict:
    """`merging`, with the draft PR opened by `finish` (the env these cases set would otherwise reach the early PR)."""
    patch = merging(*lanes)
    return {**patch, "ci": {**patch["ci"], "early_pr_after": ""}}


def merges(gh) -> list[list[str]]:
    return [c for c in gh.calls() if c[:2] == ["pr", "merge"]]


def skips(flow, run) -> list[dict]:
    return flow.events(run, "auto_merge_skipped")


def test_eligible_bug_run_merges(flow_repo, gh, notified):
    gh.play(PASS)
    run = to_ship(flow_repo, merging("bug"))
    assert go(flow_repo, run) == "done"
    pushed = [e["sha"] for e in run.events.read() if e["type"] in ("pr_updated", "pr_opened") and e.get("sha")][-1]
    [call] = merges(gh)
    [trailer] = [a for a in call if a.startswith("--body=")]
    assert call == ["pr", "merge", test_ci.URL, "--squash", "--match-head-commit", pushed,
                    "--subject=Fix it (#42)", trailer]
    assert trailer != "--body=" and "Co-Authored-By" in trailer
    [merged] = flow_repo.events(run, "pr_merged")
    assert (merged["url"], merged["sha"], merged["method"]) == (test_ci.URL, pushed, "squash")
    assert position(run, "pr_merged") < position(run, "step_finished", key="ship/ci", summary=f"merged: {test_ci.URL}")
    assert run_git(flow_repo.origin, "branch", "--list", run.state["branch"]).strip() == ""
    [comment] = [c for c in gh.calls() if c[:2] == ["pr", "comment"]]
    assert run.id in " ".join(comment) and pushed in " ".join(comment)
    assert f"merged {test_ci.URL}" in " ".join(notified)
    assert not skips(flow_repo, run)


def test_github_run_events_unchanged_by_a5(flow_repo, gh, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo, merging("bug"))
    real = forge_github.GitHubForge.pr_merge_state
    calls = []

    def read(self, worktree, url):  # exactly two arguments: a keyword the GitHub path passed would fail here
        calls.append((worktree, url))
        return real(self, worktree, url)

    monkeypatch.setattr(forge_github.GitHubForge, "pr_merge_state", read)
    assert go(flow_repo, run) == "done"
    types = {e["type"] for e in run.events.read()}
    assert not types & {"auto_merge_waiting", "merge_requested", "merge_cancelled"}
    assert "pr_merged" in types
    [opened] = flow_repo.events(run, "pr_opened")
    assert calls and {(str(worktree), url) for worktree, url in calls} == {(run.state["worktree"], opened["url"])}


def _assert_merged_despite(flow_repo, run, failure: str) -> None:
    [failed] = flow_repo.events(run, failure)
    assert failed["error"]
    assert position(run, "pr_merged") < position(run, failure)
    assert position(run, failure) < position(run, "step_finished", key="ship/ci", summary=f"merged: {test_ci.URL}")
    assert run.state["status"] == "done"


def test_a_merged_run_loses_its_worktree(flow_repo, gh, notified):
    gh.play(PASS)
    run = to_ship(flow_repo, merging("bug"))
    assert go(flow_repo, run) == "done"
    tree = Path(run.state["worktree"])
    assert not tree.exists()
    assert str(tree) not in run_git(flow_repo.root, "worktree", "list", "--porcelain")
    [removed] = flow_repo.events(run, "worktree_removed")
    assert (removed["trigger"], removed["reason"]) == ("after_merge", "merged")
    assert run.state["worktree"] == str(tree)  # the path stays in the record
    assert run_git(flow_repo.root, "branch", "--list", run.state["branch"]).strip() != ""  # the local branch stays


def test_a_failing_cleanup_never_stops_the_run(flow_repo, gh, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(worktree_cleanup_run, "clean", boom)
    gh.play(PASS)
    run = to_ship(flow_repo, merging("bug"))
    assert go(flow_repo, run) == "done"
    assert Path(run.state["worktree"]).exists()


def test_no_cleanup_with_the_key_off(flow_repo, gh):
    gh.play(PASS)
    run = to_ship(flow_repo, {**merging("bug"), "project": {"cleanup_worktree_on_merge": False}})
    assert go(flow_repo, run) == "done"
    assert Path(run.state["worktree"]).exists()
    assert not [e for e in run.events.read() if e["type"].startswith("worktree_")]


def test_failed_pr_comment_is_an_event_not_a_stop(flow_repo, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_FAIL_ON", "pr comment")
    gh.play(PASS)
    run = to_ship(flow_repo, merging("bug"))
    assert go(flow_repo, run) == "done"
    _assert_merged_despite(flow_repo, run, "pr_comment_failed")
    assert not flow_repo.events(run, "branch_delete_failed")


def test_failed_branch_delete_is_an_event_not_a_stop(flow_repo, gh, monkeypatch):
    def refuse(worktree, branch, protect):
        raise GitError("remote: refusing to delete the branch")

    monkeypatch.setattr(ci_lane, "delete_remote_branch", refuse)
    gh.play(PASS)
    run = to_ship(flow_repo, merging("bug"))
    assert go(flow_repo, run) == "done"
    _assert_merged_despite(flow_repo, run, "branch_delete_failed")
    assert not flow_repo.events(run, "pr_comment_failed")
    assert [c for c in gh.calls() if c[:2] == ["pr", "comment"]]


def test_unlisted_lane_never_merges(flow_repo, gh):
    gh.play(PASS)
    run = to_ship(flow_repo, merging("feature"))
    assert go(flow_repo, run) == "done"
    assert not merges(gh) and not skips(flow_repo, run)
    [finished] = [e for e in flow_repo.events(run, "step_finished") if e["key"] == "ship/ci"]
    assert finished["summary"] == f"ready for review: {test_ci.URL}"


def test_pack_ci_block_without_keys_never_merges(flow_repo, gh):
    gh.play(PASS)
    run = to_ship(flow_repo, PIPE)
    assert go(flow_repo, run) == "done"
    assert not merges(gh) and not skips(flow_repo, run)


def _fail_conformance(monkeypatch, passed: bool = False) -> None:
    """The audit at `finish` records `passed` as its verdict, whatever the hand-made evidence of the run shows."""
    from agentflow import feature_lane

    real = feature_lane.audit

    def failing(cfg, run, worktree, ctx, key, **kwargs):
        ok = real(cfg, run, worktree, ctx, key, **kwargs)
        run.emit("conformance_checked", key=key, tree="x", enforce="report", passed=passed, missing=[])
        return ok

    monkeypatch.setattr(feature_lane, "audit", failing)


def test_skip_conformance(flow_repo, gh, monkeypatch):
    gh.play(PASS)
    _fail_conformance(monkeypatch)
    run = to_ship(flow_repo, merging("bug"))
    assert go(flow_repo, run) == "done"
    [skip] = skips(flow_repo, run)
    assert skip["reason"] == "conformance"
    assert not merges(gh)
    [finished] = [e for e in flow_repo.events(run, "step_finished") if e["key"] == "ship/ci"]
    assert finished["summary"] == f"ready for review: {test_ci.URL}"


def test_skip_security_path(flow_repo, gh, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo, merging("bug"))
    monkeypatch.setattr(overlays, "security_path", lambda cfg, ctx: True)
    assert go(flow_repo, run) == "done"
    assert [s["reason"] for s in skips(flow_repo, run)] == ["security_path"]
    assert not merges(gh)


def test_skip_human_override(flow_repo, gh):
    gh.play(PASS)
    run = to_ship(flow_repo, merging("bug"))
    run.emit("hitl_approved", by="me", kind="dependency_review_failed", key="ship/ci")
    assert go(flow_repo, run) == "done"
    assert [s["reason"] for s in skips(flow_repo, run)] == ["human_override"]
    assert not merges(gh)


@pytest.mark.parametrize("name, named", [("app.py", ["app.py"]), ("src/App.csproj", [])])
def test_skip_vuln_code_change(flow_repo, gh_alerts, monkeypatch, tmp_path, name, named):
    vl = test_vuln_lane
    vl._ci_checks(monkeypatch, tmp_path, vl.CI_PASS)
    _fail_conformance(monkeypatch, passed=True)  # so that the vuln rule, not conformance, is what stops the merge
    patch = {**vl.CI_PATCH, "ci": {**vl.CI_PATCH["ci"], "auto_merge": ["vuln"]}}
    run = vl._at_ship(flow_repo, write={name: "import requests\n"}, patch=patch, autopilot=True)
    run.emit("triage_rendered", key="define/triage", path="x", facts=vl.TRIAGE_FACTS)  # a minor bump: the code-change door decides
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    [scope] = flow_repo.events(run, "vuln_scope")
    assert scope["code_paths"] == named  # the PR names no project file
    [skip] = skips(flow_repo, run)
    assert skip["reason"] == "vuln_code_change"
    assert not [c for c in vl._gh_calls(gh_alerts) if c[:2] == ["pr", "merge"]]


def _vuln_executor(flow_repo, monkeypatch, tmp_path, write=None):
    """The `ci` lane of a vuln run whose patch ran (and wrote `write` beside `requirements.txt`), and its head."""
    vl = test_vuln_lane
    vl._ci_checks(monkeypatch, tmp_path, vl.CI_PASS)
    run = vl._at_ship(flow_repo, write=write, patch=vl.CI_PATCH)
    return flow_repo.executor(run), run_git(run.state["worktree"], "rev-parse", "HEAD").strip()


def test_vuln_changed_names_a_code_path(flow_repo, gh_alerts, monkeypatch, tmp_path):
    lane, sha = _vuln_executor(flow_repo, monkeypatch, tmp_path, {"app.py": "import requests\n"})
    assert lane._vuln_changed(sha) == ["app.py"]


def test_vuln_changed_is_empty_for_a_manifest_only_change(flow_repo, gh_alerts, monkeypatch, tmp_path):
    lane, sha = _vuln_executor(flow_repo, monkeypatch, tmp_path)
    assert lane._vuln_changed(sha) == []


def test_vuln_changed_counts_an_msbuild_file_at_the_merge_door_only(flow_repo, gh_alerts, monkeypatch, tmp_path):
    lane, sha = _vuln_executor(flow_repo, monkeypatch, tmp_path, {"Directory.Packages.props": "<Project/>\n"})
    assert lane._vuln_changed(sha) == ["Directory.Packages.props"] and lane._vuln_code_paths(sha) == []


def test_vuln_changed_is_empty_for_another_lane(flow_repo):
    run = flow_repo.new_run()  # a feature run
    assert flow_repo.executor(run)._vuln_changed("0" * 40) == []


def test_vuln_changed_counts_an_unreadable_diff_as_a_code_change(flow_repo, gh_alerts, monkeypatch, tmp_path):
    lane, _ = _vuln_executor(flow_repo, monkeypatch, tmp_path, {"app.py": "import requests\n"})
    assert lane._vuln_changed("f" * 40) == ["(unreadable)"]


def test_vuln_changed_starts_at_the_last_merge_the_runner_pushed(flow_repo, gh_alerts, monkeypatch, tmp_path):
    lane, sha = _vuln_executor(flow_repo, monkeypatch, tmp_path, {"app.py": "import requests\n"})
    lane.run.emit("auto_merge_synced", key="ship/ci", sha=sha, target=sha)  # nothing is left to diff from there
    assert lane._vuln_changed(sha) == []


def _commit_files(worktree, files: dict[str, str]) -> str:
    for name, text in files.items():
        path = Path(worktree) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    run_git(worktree, "add", "-A")
    run_git(worktree, "commit", "-q", "-m", "more")
    return run_git(worktree, "rev-parse", "HEAD").strip()


def test_excluded_changed_reads_the_pr_diff(flow_repo, gh_alerts, monkeypatch, tmp_path):
    lane, sha = _vuln_executor(flow_repo, monkeypatch, tmp_path)
    monkeypatch.setitem(lane.cfg.ci, "auto_merge", ["vuln"])
    monkeypatch.setitem(lane.cfg.ci, "auto_merge_exclude", ["deploy/**"])
    assert lane._excluded_changed(sha) == []  # the patch changed requirements.txt only
    sha = _commit_files(lane.worktree, {"src/app.py": "x = 1\n"})
    assert lane._excluded_changed(sha) == []
    sha = _commit_files(lane.worktree, {".github/workflows/ci.yml": "on: push\n", "deploy/prod.yaml": "a: 1\n"})
    assert lane._excluded_changed(sha) == [".github/workflows/ci.yml", "deploy/prod.yaml"]
    monkeypatch.setitem(lane.cfg.ci, "auto_merge", ["bug"])
    assert lane._excluded_changed(sha) == []  # a lane that does not merge is not looked at


def test_excluded_changed_names_a_verify_ci_path(flow_repo, gh_alerts, monkeypatch, tmp_path):
    lane, _ = _vuln_executor(flow_repo, monkeypatch, tmp_path)
    monkeypatch.setitem(lane.cfg.ci, "auto_merge", ["vuln"])
    lane.cfg = replace(lane.cfg, verify=replace(lane.cfg.verify, ci_paths=("build/**",)))
    sha = _commit_files(lane.worktree, {"build/steps.txt": "go\n", "src/app.py": "x = 1\n"})
    assert lane._excluded_changed(sha) == ["build/steps.txt"]


def test_excluded_changed_is_unreadable_when_git_fails(flow_repo, gh_alerts, monkeypatch, tmp_path):
    lane, sha = _vuln_executor(flow_repo, monkeypatch, tmp_path)
    monkeypatch.setitem(lane.cfg.ci, "auto_merge", ["vuln"])

    def broken(*args):
        raise GitError("x")

    monkeypatch.setattr(ci_lane, "changed_paths", broken)
    assert lane._excluded_changed(sha) == ["(unreadable)"]


def test_skip_excluded_path_ci_floor(flow_repo, gh, notified, monkeypatch):
    monkeypatch.setattr(ci_lane.CILane, "_excluded_changed", lambda self, sha: [".github/workflows/ci.yml"])
    gh.play(PASS)
    run = to_ship(flow_repo, merging("bug"))
    assert go(flow_repo, run) == "done"
    assert not merges(gh)
    [skip] = skips(flow_repo, run)
    assert skip["reason"] == "excluded_path"
    assert ".github/workflows/ci.yml" in skip["detail"]
    assert flow_repo.events(run, "pr_marked_ready")  # the PR stays ready for review
    assert not flow_repo.events(run, "pr_merged")


def test_skip_excluded_path_when_git_cannot_list_the_diff(flow_repo, gh, notified, monkeypatch):
    def broken(*args):
        raise GitError("x")

    monkeypatch.setattr(ci_lane, "changed_paths", broken)
    gh.play(PASS)
    run = to_ship(flow_repo, merging("bug"))
    assert go(flow_repo, run) == "done"
    [skip] = skips(flow_repo, run)
    assert (skip["reason"], skip["detail"]) == ("excluded_path", "(unreadable)")
    assert not merges(gh)


def _rates_of(runs: int, reverted: int):
    """A `reverts_run.rates` stand-in: `runs` settled merged PRs of which `reverted` were reverted."""

    def rates(repo, cfg, now, lanes=None):
        counted = [
            reverts.Counted(f"r{i}", reverts.REVERTED if i < reverted else reverts.CLEAN, False, float(i))
            for i in range(runs)
        ]
        return {lane: reverts.rate(lane, counted, 0.05, listed=True) for lane in lanes or []}

    return rates


def test_skip_revert_rate_under_the_sample(flow_repo, gh, notified, monkeypatch):
    monkeypatch.setattr(reverts_run, "rates", _rates_of(19, 0))
    gh.play(PASS)
    run = to_ship(flow_repo, merging("bug"))
    assert go(flow_repo, run) == "done"
    [skip] = skips(flow_repo, run)
    assert skip["reason"] == "revert_rate"
    assert skip["detail"] == "bug: 0 of 19 settled merged PRs reverted (0.0%); needs 20 settled at most 5.0%"
    assert not merges(gh)
    assert flow_repo.events(run, "pr_marked_ready")


def test_revert_rate_20_settled_1_reverted_merges(flow_repo, gh, notified, monkeypatch):
    monkeypatch.setattr(reverts_run, "rates", _rates_of(20, 1))
    gh.play(PASS)
    run = to_ship(flow_repo, merging("bug"))
    assert go(flow_repo, run) == "done"
    assert len(merges(gh)) == 1
    assert not skips(flow_repo, run)


def test_revert_rate_20_settled_2_reverted_skips(flow_repo, gh, notified, monkeypatch):
    monkeypatch.setattr(reverts_run, "rates", _rates_of(20, 2))
    gh.play(PASS)
    run = to_ship(flow_repo, merging("bug"))
    assert go(flow_repo, run) == "done"
    [skip] = skips(flow_repo, run)
    assert skip["reason"] == "revert_rate"
    assert "2 of 20 settled merged PRs reverted (10.0%)" in skip["detail"]
    assert not merges(gh)
    assert flow_repo.events(run, "pr_marked_ready")


def test_paused_before_merge_never_merges(flow_repo, gh, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo, merging("bug"))
    real = forge_github.GitHubForge.pr_merge_state

    def pausing(self, worktree, url):
        run_control.pause(run, "me")
        return real(self, worktree, url)

    monkeypatch.setattr(forge_github.GitHubForge, "pr_merge_state", pausing)
    assert go(flow_repo, run) == "paused"
    assert not merges(gh)


def test_reentry_after_ready_still_merges(flow_repo, gh, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo, merging("bug"))
    real = ci_lane.CILane._auto_merge
    calls = {"n": 0}

    def once(self, phase, key, url):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("boom")
        return real(self, phase, key, url)

    monkeypatch.setattr(ci_lane.CILane, "_auto_merge", once)
    with pytest.raises(RuntimeError):
        go(flow_repo, run)
    assert len(flow_repo.events(run, "pr_marked_ready")) == 1 and not merges(gh)
    assert go(flow_repo, run) == "done"
    assert len(merges(gh)) == 1
    assert len(flow_repo.events(run, "pr_marked_ready")) == 1
    assert len([e for e in flow_repo.events(run, "step_finished") if e["key"] == "ship/ci"]) == 1
    assert flow_repo.events(run, "pr_merged")


# ---------------------------------------------------------------- before the merge: closed, conflicts, a moved base


def play_states(monkeypatch, *states: tuple[str, str]) -> list[int]:
    """GitHub's `(mergeable, mergeStateStatus)` for each read of the merge state, the last pair repeating; the count of
    reads is the returned list's one element. The head, title and state stay what the fake `gh` says."""
    real = forge_github.GitHubForge.pr_merge_state
    reads = [0]

    def read(self, worktree, url):
        mergeable, merge_state = states[min(reads[0], len(states) - 1)]
        reads[0] += 1
        return replace(real(self, worktree, url), mergeable=mergeable, merge_state=merge_state)

    # the method, not the module function: only the ci step reads through it, as before
    monkeypatch.setattr(forge_github.GitHubForge, "pr_merge_state", read)
    return reads


def land_after_ready(monkeypatch, flow_repo, tmp_path, times: int | None = 1) -> None:
    """The base branch moves on `origin` each time the pull request is marked ready (`times` times, or always)."""
    from conftest import land_on_origin

    real = ci_lane.CILane._ready
    landed = [0]

    def ready(self, key, url, **kwargs):
        outcome = real(self, key, url, **kwargs)
        if times is None or landed[0] < times:
            landed[0] += 1
            land_on_origin(flow_repo, tmp_path, {f"docs/landed-{landed[0]}.md": "landed\n"}, fetch=False)
        return outcome

    monkeypatch.setattr(ci_lane.CILane, "_ready", ready)


def pushed_by_sync(flow_repo, run) -> str:
    """The sha the sync pushed: what its `base_synced` event recorded (the branch itself is gone once merged)."""
    return flow_repo.events(run, "base_synced")[-1]["sha"]


@pytest.mark.parametrize("state", ["MERGED", "CLOSED"])
def test_closed_pr_is_left_alone(flow_repo, gh, monkeypatch, state):
    monkeypatch.setenv("FAKE_GH_STATE", state)
    gh.play(PASS)
    run = to_ship(flow_repo, merging("bug"))
    assert go(flow_repo, run) == "done"
    [skipped] = skips(flow_repo, run)
    assert (skipped["reason"], skipped["detail"]) == ("closed", state)
    assert not merges(gh) and not flow_repo.events(run, "pr_merged")
    assert not [c for c in gh.calls() if c[:2] == ["pr", "comment"]]
    assert run_git(flow_repo.origin, "branch", "--list", run.state["branch"]).strip() != ""
    assert not flow_repo.events(run, "auto_merge_synced")


def test_already_merged_skips_closed(flow_repo, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_STATE", "MERGED")
    gh.play(PASS)
    run = to_ship(flow_repo, merging("bug"))
    released = []  # the status the run had at each release: the step's own call comes while the run still runs
    monkeypatch.setattr(ci_lane.claim_sync, "release_merged",
                        lambda cfg, repo, fetch=False: released.append((fetch, run.refresh()["status"])))
    assert go(flow_repo, run) == "done"
    assert released[0] == (True, "running")  # the merge a person made frees the claim at once, as a merge here does


def test_conflicts_sync_then_merge(flow_repo, gh, monkeypatch, tmp_path):
    gh.play(PASS)
    states = play_states(monkeypatch, ("CONFLICTING", "DIRTY"), ("MERGEABLE", "CLEAN"))
    land_after_ready(monkeypatch, flow_repo, tmp_path)
    run = to_ship(flow_repo, merging("bug"))
    assert go(flow_repo, run) == "done"
    [synced] = flow_repo.events(run, "auto_merge_synced")
    assert (synced["round"], synced["reason"]) == (1, "conflicts")
    assert synced["sha"] == pushed_by_sync(flow_repo, run)
    assert len(flow_repo.events(run, "ci_watching")) == 2 and states[0] == 2
    assert len([e for e in flow_repo.events(run, "ci_watching") if e["seq"] > synced["seq"]]) == 1  # CI is watched again
    [call] = merges(gh)
    assert call[call.index("--match-head-commit") + 1] == synced["sha"]
    assert flow_repo.events(run, "pr_merged") and not skips(flow_repo, run)


def test_conflicts_exhausted_blocks(flow_repo, gh, monkeypatch, tmp_path):
    gh.play(PASS)
    play_states(monkeypatch, ("CONFLICTING", "DIRTY"))
    land_after_ready(monkeypatch, flow_repo, tmp_path)
    run = to_ship(flow_repo, {**merging("bug"), "ci": {**merging("bug")["ci"], "sync_rounds": 1}})
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "blocked"
    assert "still conflicts" in run.state["waiting"]["summary"] and "1 sync(s)" in run.state["waiting"]["summary"]
    assert len(flow_repo.events(run, "auto_merge_synced")) == 1 and not merges(gh)


def test_base_moved_resyncs(flow_repo, gh, monkeypatch, tmp_path):
    gh.play(PASS)
    land_after_ready(monkeypatch, flow_repo, tmp_path)
    run = to_ship(flow_repo, merging("bug"))
    assert go(flow_repo, run) == "done"
    [synced] = flow_repo.events(run, "auto_merge_synced")
    assert (synced["round"], synced["reason"]) == (1, "base_moved")
    [call] = merges(gh)
    sha = call[call.index("--match-head-commit") + 1]
    assert sha == synced["sha"] == pushed_by_sync(flow_repo, run)
    run_git(flow_repo.root, "merge-base", "--is-ancestor", f"origin/{flow_repo.cfg.project.fork_from}", sha)
    assert len(flow_repo.events(run, "ci_watching")) == 2 and not skips(flow_repo, run)


def test_base_moving_skips(flow_repo, gh, monkeypatch, tmp_path):
    gh.play(PASS)
    land_after_ready(monkeypatch, flow_repo, tmp_path, times=None)
    run = to_ship(flow_repo, {**merging("bug"), "ci": {**merging("bug")["ci"], "sync_rounds": 1}})
    assert go(flow_repo, run) == "done"
    [skipped] = skips(flow_repo, run)
    assert skipped["reason"] == "base_moving"
    assert len(flow_repo.events(run, "auto_merge_synced")) == 1 and not merges(gh)


@pytest.mark.parametrize(
    ("mergeable", "merge_state", "reason"),
    [("MERGEABLE", "BLOCKED", "blocked"), ("MERGEABLE", "UNSTABLE", "unstable"), ("UNKNOWN", "UNKNOWN", "unknown")],
)
def test_unmergeable_states_skip(flow_repo, gh, monkeypatch, mergeable, merge_state, reason):
    from agentflow.sync_lane import MERGEABLE_TRIES

    gh.play(PASS)
    reads = play_states(monkeypatch, (mergeable, merge_state))
    run = to_ship(flow_repo, merging("bug"))
    assert go(flow_repo, run) == "done"
    [skipped] = skips(flow_repo, run)
    assert skipped["reason"] == reason
    assert reads[0] == (MERGEABLE_TRIES if reason == "unknown" else 1)  # an UNKNOWN verdict is read again, no more
    assert not merges(gh) and not flow_repo.events(run, "auto_merge_synced")


def test_unknown_then_mergeable_merges(flow_repo, gh, monkeypatch):
    gh.play(PASS)
    reads = play_states(monkeypatch, ("UNKNOWN", "UNKNOWN"), ("UNKNOWN", "UNKNOWN"), ("MERGEABLE", "CLEAN"))
    run = to_ship(flow_repo, merging("bug"))
    assert go(flow_repo, run) == "done"
    assert reads[0] == 3 and len(merges(gh)) == 1 and not skips(flow_repo, run)


def test_unreadable_merge_state_skips_unknown(flow_repo, gh, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo, merging_at_finish("bug"))
    monkeypatch.setenv("FAKE_GH_VIEW_JSON", '{"mergeable": "MERGEABLE"}')  # no mergeStateStatus, head, title or number
    assert go(flow_repo, run) == "done"
    [skipped] = skips(flow_repo, run)
    assert skipped["reason"] == "unknown" and not merges(gh)


def test_foreign_head_skips_head_moved(flow_repo, gh, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo, merging_at_finish("bug"))
    monkeypatch.setenv("FAKE_GH_HEAD", "c" * 40)  # someone else pushed to the branch
    assert go(flow_repo, run) == "done"
    [skipped] = skips(flow_repo, run)
    assert (skipped["reason"], skipped["detail"]) == ("head_moved", "c" * 40)
    assert not merges(gh)


def test_no_finish_sync_blocks(flow_repo, gh, monkeypatch):
    gh.play(PASS)
    play_states(monkeypatch, ("CONFLICTING", "DIRTY"))
    run = to_ship(flow_repo, merging("bug"))
    for step in flow_repo.cfg.phases["ship"].steps:
        step.sync = None
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "blocked"
    assert "no `sync:`" in run.state["waiting"]["summary"]
    assert not [e for e in flow_repo.events(run, "agent_started") if "sync" in (e.get("step") or "")]  # no session
    assert not merges(gh) and not flow_repo.events(run, "auto_merge_synced")


# ---------------------------------------------------------------- when the merge fails


REFUSED = "Merge commits are not allowed"


def resolver_sessions(flow_repo) -> list[str]:
    return [c["step"] for c in flow_repo.calls() if "resolve" in c["step"]]


def test_head_moved_on_merge_refusal(flow_repo, gh, monkeypatch):
    gh.play(PASS)
    monkeypatch.setenv("FAKE_GH_HEAD_AFTER_MERGE", "c" * 40)  # a person pushes just as the merge is asked for
    run = to_ship(flow_repo, merging("bug"))
    assert go(flow_repo, run) == "done"
    [refused] = flow_repo.events(run, "auto_merge_refused")
    assert refused["head"] == "c" * 40
    [skipped] = skips(flow_repo, run)
    assert (skipped["reason"], skipped["detail"]) == ("head_moved", "c" * 40)
    assert position(run, "auto_merge_refused") < position(run, "auto_merge_skipped")
    assert len(merges(gh)) == 1 and not flow_repo.events(run, "pr_merged")


def test_merge_failed_stops_and_approve_retries_once(flow_repo, gh, monkeypatch):
    gh.play(PASS)
    monkeypatch.setenv("FAKE_GH_MERGE_FAIL", REFUSED)
    run = to_ship(flow_repo, merging("bug"))
    assert go(flow_repo, run) == "waiting_human"
    waiting = run.state["waiting"]
    assert waiting["kind"] == "merge_failed" and REFUSED in waiting["summary"] and "(squash)" in waiting["summary"]
    assert len(merges(gh)) == 1 and not resolver_sessions(flow_repo)
    watching = len(flow_repo.events(run, "ci_watching"))
    monkeypatch.delenv("FAKE_GH_MERGE_FAIL")
    approve(run, "ship/ci", by="me")
    assert go(flow_repo, run) == "done"
    assert len(flow_repo.events(run, "ci_watching")) == watching + 1
    assert len(merges(gh)) == 2 and flow_repo.events(run, "pr_merged") and not skips(flow_repo, run)


def test_merge_failed_twice_is_a_new_stop(flow_repo, gh, monkeypatch):
    gh.play(PASS)
    monkeypatch.setenv("FAKE_GH_MERGE_FAIL", REFUSED)
    run = to_ship(flow_repo, merging("bug"))
    assert go(flow_repo, run) == "waiting_human"
    approve(run, "ship/ci", by="me")
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "merge_failed" and REFUSED in run.state["waiting"]["summary"]
    assert len(merges(gh)) == 2 and not resolver_sessions(flow_repo)
    assert not flow_repo.events(run, "pr_merged")


def test_merge_failed_approve_rechecks_base(flow_repo, gh, monkeypatch, tmp_path):
    from conftest import land_on_origin

    gh.play(PASS)
    monkeypatch.setenv("FAKE_GH_MERGE_FAIL", REFUSED)
    run = to_ship(flow_repo, merging("bug"))
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "merge_failed"
    monkeypatch.delenv("FAKE_GH_MERGE_FAIL")
    land_on_origin(flow_repo, tmp_path, {"docs/landed-after-failure.md": "landed\n"}, fetch=False)
    approve(run, "ship/ci", by="me")
    assert go(flow_repo, run) == "done"
    [synced] = flow_repo.events(run, "auto_merge_synced")
    assert synced["reason"] == "base_moved"
    first, second = merges(gh)
    assert second[second.index("--match-head-commit") + 1] == synced["sha"]
    assert first[first.index("--match-head-commit") + 1] != synced["sha"]
    assert position(run, "auto_merge_synced") < position(run, "pr_merged")


def stub_sync(monkeypatch, error):
    """A SyncLane whose sync, commits and probe all pass and whose push raises `error`; the stops it raises."""
    from agentflow import sync_lane

    stops = []

    def refuse(*args, **kwargs):
        raise error

    monkeypatch.setattr(sync_lane, "push", refuse)
    monkeypatch.setattr(sync_lane, "head", lambda worktree: "abc123")
    monkeypatch.setattr(sync_lane, "probe_before_push", lambda *args: True)
    monkeypatch.setattr(sync_lane, "raise_hitl", lambda cfg, run, kind, key, text: stops.append((kind, text)))
    lane = types.SimpleNamespace(run=types.SimpleNamespace(state={"branch": "flow/x"}), cfg=None, worktree=None,
                                 run_sync=lambda phase, step, key: "done", runner_commits_only=lambda key: True,
                                 _late_open=lambda key: False, late_review=lambda phase, step, key: "done")
    step = types.SimpleNamespace(sync=None)
    return lambda **kw: sync_lane.SyncLane.sync_and_push(lane, None, step, "ship/ci", **kw), stops


def test_sync_and_push_moved_ok_returns_moved(monkeypatch):
    call, stops = stub_sync(monkeypatch, PushRejected("rejected: the remote branch moved"))
    assert call(moved_ok=True) == ("moved", "")
    assert not stops


def test_sync_and_push_without_moved_ok_blocks_on_a_moved_branch(monkeypatch):
    call, stops = stub_sync(monkeypatch, PushRejected("rejected: the remote branch moved"))
    assert call() == ("stopped", "")
    [(kind, text)] = stops
    assert kind == "blocked" and "Could not push flow/x after syncing it" in text


def test_sync_and_push_moved_ok_still_blocks_on_another_push_failure(monkeypatch):
    call, stops = stub_sync(monkeypatch, GitError("no permission"))
    assert call(moved_ok=True) == ("stopped", "")
    assert [kind for kind, _ in stops] == ["blocked"]


def tier_of_sync(monkeypatch, evidence, events):
    """The `gate_tier` the `sync` step's gates get from `sync_and_push`, for a log of `events` under `evidence`."""
    import dataclasses

    from agentflow import sync_lane

    @dataclasses.dataclass(frozen=True)
    class Sync:
        gate_tier: str = "affected"

    @dataclasses.dataclass(frozen=True)
    class Step:
        sync: Sync | None = Sync()

    seen = []
    monkeypatch.setattr(sync_lane, "push", lambda *args, **kwargs: None)
    monkeypatch.setattr(sync_lane, "head", lambda worktree: "abc123")
    monkeypatch.setattr(sync_lane, "probe_before_push", lambda *args: True)
    lane = types.SimpleNamespace(
        run=types.SimpleNamespace(state={"branch": "flow/x"}, events=types.SimpleNamespace(read=lambda: events),
                                  emit=lambda type_, **fields: None),
        cfg=types.SimpleNamespace(verify=types.SimpleNamespace(evidence=evidence)), worktree=None,
        run_sync=lambda phase, step, key: seen.append(step.sync.gate_tier) or "done",
        runner_commits_only=lambda key: True, _late_open=lambda key: False,
        late_review=lambda phase, step, key: "done")
    assert sync_lane.SyncLane.sync_and_push(lane, None, Step(), "ship/ci") == ("done", "abc123")
    return seen[0]


def audit(**finding):
    return [{"type": "conformance_checked", "obligations": [{"id": "verified", **finding}]}]


@pytest.mark.parametrize("finding", [{"status": "waiting_ci"}, {"status": "met", "via": "ci_evidence"}])
def test_sync_keeps_its_own_tier_when_the_audit_left_verify_to_ci(monkeypatch, finding):
    assert tier_of_sync(monkeypatch, "ci", audit(**finding)) == "affected"


@pytest.mark.parametrize("evidence, events", [
    ("local", audit(status="waiting_ci")),
    ("ci", audit(status="met", via="gate")),
    ("ci", []),
])
def test_sync_stays_at_the_full_tier_unless_ci_stands_in(monkeypatch, evidence, events):
    assert tier_of_sync(monkeypatch, evidence, events) == "full"


def test_transition_rule():
    assert auto_merge.transition("azure_boards", True, "42", False) is True
    for args in (
        ("github", True, "42", False),
        ("azure_boards", False, "42", False),
        ("azure_boards", True, None, False),
        ("azure_boards", True, "", False),
        ("azure_boards", True, "42", True),
    ):
        assert auto_merge.transition(*args) is False
