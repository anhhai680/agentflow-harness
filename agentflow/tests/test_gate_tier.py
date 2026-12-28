"""The tier a step's gates run at, and the verify step's scope when CI is the evidence (issue 260)."""
from __future__ import annotations

import pytest

from agentflow import gate_tier

FULL = {"tier": "full", "changed": ()}
CI = {"tier": "affected", "changed": ["ci.py"]}
TESTS = ["tests/**"]


@pytest.mark.parametrize("extra", [{}, {"ci_fix_paths": ""}])
def test_fix_paths_without_paths_is_empty(extra):
    assert gate_tier.fix_paths(extra) == []


def test_fix_paths_drops_blank_lines_and_keeps_the_order():
    assert gate_tier.fix_paths({"ci_fix_paths": "\nb.py\n\na.py\n"}) == ["b.py", "a.py"]


def test_fix_paths_splits_on_newlines_only():
    assert gate_tier.fix_paths({"ci_fix_paths": "a\r.py\nb\u2028.py"}) == ["a\r.py", "b\u2028.py"]


@pytest.mark.parametrize("ci_tier", [None, CI])
@pytest.mark.parametrize("step_tier", ["affected", "full"])
def test_choose_fix_paths_win(ci_tier, step_tier):
    assert gate_tier.choose(["a.py"], ci_tier, step_tier, "abc") == {"tier": "affected", "changed": ["a.py"]}


def test_a_ci_fix_adds_what_the_step_changed():
    assert gate_tier.choose(["a"], None, "full", "abc", ["b", "a"]) == {"tier": "affected", "changed": ["a", "b"]}
    assert gate_tier.choose(["a"], None, "full", "abc", None) == FULL


def test_choose_an_affected_step_whose_changes_cannot_be_read_is_full():
    assert gate_tier.choose([], None, "affected", "abc", None) == FULL


@pytest.mark.parametrize("ci_tier", [CI, FULL, {}])
@pytest.mark.parametrize("step_tier", ["affected", "full"])
def test_choose_a_ci_tier_wins_over_the_steps_own(ci_tier, step_tier):
    assert gate_tier.choose([], ci_tier, step_tier, "abc") is ci_tier


def test_choose_a_full_step_is_full():
    assert gate_tier.choose([], None, "full", "abc") == FULL


def test_choose_an_affected_step_without_a_start_commit_is_full():
    assert gate_tier.choose([], None, "affected", "") == FULL


def test_choose_an_affected_step_with_a_start_commit_leaves_the_diff_to_the_caller():
    assert gate_tier.choose([], None, "affected", "abc") is None


def test_ci_scope_adds_each_test_file_once_after_the_changed_paths():
    edges = [("tests/test_b.py", "b.py"), ("tests/test_a.py", "a.py"), ("tests/test_b.py", "a.py")]
    paths, _ = gate_tier.ci_scope(["a.py", "b.py"], edges, TESTS)
    assert paths == ["a.py", "b.py", "tests/test_b.py", "tests/test_a.py"]


def test_ci_scope_repeats_a_source_that_also_changed():
    paths, _ = gate_tier.ci_scope(["tests/test_a.py", "a.py"], [("tests/test_a.py", "a.py")], TESTS)
    assert paths == ["tests/test_a.py", "a.py", "tests/test_a.py"]


def test_ci_scope_a_path_an_edge_ends_at_is_not_untested():
    assert gate_tier.ci_scope(["a.py"], [("tests/test_a.py", "a.py")], TESTS)[1] == []


def test_ci_scope_a_path_a_pattern_matches_is_not_untested():
    assert gate_tier.ci_scope(["tests/test_a.py"], [], TESTS)[1] == []


def test_ci_scope_any_other_changed_path_is_untested():
    changed = ["a.py", "c.py", "tests/test_x.py", "b.md"]
    assert gate_tier.ci_scope(changed, [("tests/test_a.py", "a.py")], TESTS)[1] == ["c.py", "b.md"]


def test_ci_scope_without_patterns_leaves_nothing_untested():
    assert gate_tier.ci_scope(["a.py"], [], []) == (["a.py"], [])


def test_ci_scope_does_not_change_its_arguments():
    changed, edges, patterns = ["a.py", "c.py"], [("tests/test_a.py", "a.py")], ["tests/**"]
    gate_tier.ci_scope(changed, edges, patterns)
    assert (changed, edges, patterns) == (["a.py", "c.py"], [("tests/test_a.py", "a.py")], ["tests/**"])
