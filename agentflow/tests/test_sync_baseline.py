"""The pure rules of the sync's merged-tree gates (`sync_baseline`): the both-sides set and whose failure it is."""

from __future__ import annotations

from agentflow.sync_baseline import both_sides, split


def test_both_sides_keeps_only_paths_changed_on_each_side_then_the_conflicted_ones():
    assert both_sides(["a.py", "b.py", "c.py"], ["b.py", "c.py", "d.py"], ["x.py", "b.py"]) == ["b.py", "c.py", "x.py"]
    assert both_sides(["a.py"], ["b.py"]) == []


def test_a_gate_whose_failed_files_all_fail_on_the_target_is_the_targets():
    assert split({"t": ["a.py", "b.py"]}, {"t": ["b.py", "a.py"]}, ["t"]) == (["t"], [])


def test_a_gate_with_one_file_that_passes_on_the_target_is_the_branchs():
    assert split({"t": ["a.py", "b.py"]}, {"t": ["a.py"]}, ["t"]) == ([], ["t"])


def test_a_gate_with_no_named_files_is_the_branchs():
    assert split({}, {}, ["t"]) == ([], ["t"])
    assert split({"t": []}, {"t": []}, ["t"]) == ([], ["t"])


def test_a_mixed_set_is_sorted_per_gate():
    assert split({"t": ["a.py"], "u": ["b.py"]}, {"t": ["a.py"]}, ["t", "u", "v"]) == (["t"], ["u", "v"])
