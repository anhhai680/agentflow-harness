"""Controls for the merge-word rules in merge_word_scan.py. test_invariants.py runs the scan on the real tree."""

from __future__ import annotations

import pytest
from merge_word_scan import MERGE_MODULES, flag_hits, merge_hits

LISTED = {f"agentflow/{name}": "" for name in MERGE_MODULES}


@pytest.mark.parametrize("text", ['x = "merge"', "x = 'merge'", "gh pr merge 7", "gh pr\n  merge", "--auto", "--admin"])
def test_each_merge_word_is_found(text):
    [hit] = merge_hits({"agentflow/new_lane.py": f"\n{text}\n"})
    assert hit.startswith("agentflow/new_lane.py:2: ") and "forge.for_repo" in hit


@pytest.mark.parametrize("text", ["merge = 1", "dict(merge=1)", 'x = "merged"', "--automatic", "pr_merge(url)"])
def test_a_lookalike_is_not_a_merge_word(text):
    assert merge_hits({"agentflow/new_lane.py": text}) == []


def test_every_merge_word_is_listed():
    hits = merge_hits({"agentflow/a.py": '"merge"\n--auto', "agentflow/prompts/b.md": "pr merge"})
    assert [h.split(": ")[0] for h in hits] == ["agentflow/a.py:1", "agentflow/a.py:2", "agentflow/prompts/b.md:1"]


def test_an_allowed_module_may_name_a_merge():
    assert merge_hits(dict.fromkeys(LISTED, 'x = "merge"')) == []


@pytest.mark.parametrize("flag", ['"--admin"', "'--auto'", '"--delete-branch"'])
def test_each_forbidden_flag_is_found(flag):
    [hit] = flag_hits(LISTED | {"agentflow/auto_merge.py": f"\nx = {flag}"})
    assert hit.startswith("agentflow/auto_merge.py:2: ") and "remove it" in hit


def test_a_flag_lookalike_and_the_refusing_module_are_no_hit():
    assert flag_hits(LISTED | {"agentflow/auto_merge.py": '# --admin\nx = "--auto-x"',
                               "agentflow/forge_github.py": 'x = "--admin"'}) == []


def test_a_listed_module_that_is_gone_is_a_hit():
    [hit] = flag_hits({k: v for k, v in LISTED.items() if k != "agentflow/doctor.py"})
    assert hit.startswith("agentflow/doctor.py: ") and "Take it off" in hit
