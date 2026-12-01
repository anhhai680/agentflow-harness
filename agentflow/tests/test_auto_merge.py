"""The pure auto-merge rules: eligibility, the pre-merge table, the merge argv."""

from __future__ import annotations

import types

import pytest
import test_ci
import test_conformance
import test_vuln_lane
from conftest import run_git
from test_ci import PASS, PIPE, go, position, to_ship

from agentflow import auto_merge, ci_lane, overlays, run_control
from agentflow.gitops import MergeState
from agentflow.pipeline import RunOptions, advance

URL = "https://github.com/o/r/pull/42"
SHA = "a" * 40
CONFORMED = {"type": "conformance_checked", "passed": True}


def _cfg(**ci):
    return types.SimpleNamespace(ci=ci)


def test_unlisted_lane_is_none():
    assert auto_merge.eligibility(_cfg(auto_merge=["bug"]), [], "feature", False, []) is None
    assert auto_merge.eligibility(_cfg(), [], "bug", False, []) is None


def test_eligibility_order():
    cfg = _cfg(auto_merge=["feature", "vuln"])
    assert auto_merge.eligibility(cfg, [], "feature", True, []) == "conformance"
    assert auto_merge.eligibility(cfg, [CONFORMED], "feature", True, []) == "security_path"
    assert auto_merge.eligibility(cfg, [CONFORMED], "vuln", False, ["src/a.py"]) == "vuln_code_change"
    assert auto_merge.eligibility(cfg, [CONFORMED], "vuln", False, []) == ""
    with_hitl = [CONFORMED, {"type": "hitl_approved", "kind": "new_advisory"}]
    assert auto_merge.eligibility(cfg, with_hitl, "feature", False, []) == "human_override"
    with_constraint = [CONFORMED, {"type": "constraint_approved"}]
    assert auto_merge.eligibility(cfg, with_constraint, "feature", False, []) == "human_override"
    assert auto_merge.eligibility(cfg, [CONFORMED], "feature", False, []) == ""


def test_latest_conformance_wins():
    cfg = _cfg(auto_merge=["feature"])
    events = [CONFORMED, {"type": "conformance_checked", "passed": False}]
    assert auto_merge.eligibility(cfg, events, "feature", False, []) == "conformance"


def test_other_approvals_are_not_overrides():
    cfg = _cfg(auto_merge=["feature"])
    events = [CONFORMED, {"type": "hitl_approved", "kind": "blocked"}]
    assert auto_merge.eligibility(cfg, events, "feature", False, []) == ""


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


def test_merge_args_squash():
    got = auto_merge.merge_args("squash", URL, SHA, "Fix x", 42, "Co-Authored-By: A <a@b>")
    assert got == [
        "pr", "merge", URL, "--squash", "--match-head-commit", SHA,
        "--subject=Fix x (#42)", "--body=Co-Authored-By: A <a@b>",
    ]  # fmt: skip


def test_merge_args_rebase_has_no_subject():
    got = auto_merge.merge_args("rebase", URL, SHA, "Fix x", 42, "Co-Authored-By: A <a@b>")
    assert got == ["pr", "merge", URL, "--rebase", "--match-head-commit", SHA]


def test_merge_args_title_is_one_element():
    got = auto_merge.merge_args("merge", URL, SHA, "--admin\n; rm -rf ~", 1, "T")
    assert len([a for a in got if a.startswith("--subject=")]) == 1
    assert not {"--admin", "--auto", "--delete-branch"} & set(got)


def test_merge_args_refuses_bad_input():
    with pytest.raises(ValueError):
        auto_merge.merge_args("admin", URL, SHA, "T", 1, "")
    with pytest.raises(ValueError):
        auto_merge.merge_args("squash", URL, "HEAD", "T", 1, "")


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

    def failing(cfg, run, worktree, ctx, key):
        ok = real(cfg, run, worktree, ctx, key)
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


def test_skip_vuln_code_change(flow_repo, gh_alerts, monkeypatch, tmp_path):
    vl = test_vuln_lane
    vl._ci_checks(monkeypatch, tmp_path, vl.CI_PASS)
    _fail_conformance(monkeypatch, passed=True)  # so that the vuln rule, not conformance, is what stops the merge
    patch = {**vl.CI_PATCH, "ci": {**vl.CI_PATCH["ci"], "auto_merge": ["vuln"]}}
    run = vl._at_ship(flow_repo, write={"app.py": "import requests\n"}, patch=patch, autopilot=True)
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    [scope] = flow_repo.events(run, "vuln_scope")
    assert scope["code_paths"] == ["app.py"]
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


def test_paused_before_merge_never_merges(flow_repo, gh, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo, merging("bug"))
    real = ci_lane.pr_merge_state

    def pausing(worktree, url):
        run_control.pause(run, "me")
        return real(worktree, url)

    monkeypatch.setattr(ci_lane, "pr_merge_state", pausing)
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
