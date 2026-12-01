"""The pure auto-merge rules: eligibility, the pre-merge table, the merge argv."""

from __future__ import annotations

import types

import pytest

from agentflow import auto_merge
from agentflow.gitops import MergeState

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
