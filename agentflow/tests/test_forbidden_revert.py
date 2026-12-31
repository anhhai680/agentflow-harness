"""The runner puts a forbidden change back when it was the commit that refused it, not the step's guard."""

from __future__ import annotations

from pathlib import Path

from test_autonomy import FIXED, GOOD_TEST, RED, begin_bug, go
from test_autonomy import auto as auto  # `auto` is a fixture these tests share


def test_a_refused_commit_is_put_back_and_the_run_goes_on(auto, git):
    # The file is changed before the step starts, so only the commit sees it, and refuses in a sentence.
    auto.script({RED: [{"write": {"src/keep.py": "x = 1\n"}, **GOOD_TEST}, GOOD_TEST], "build/fix": [FIXED]})
    run = begin_bug(auto, to="build")
    worktree = Path(run.state["worktree"])
    (worktree / "CONSTRAINTS.md").write_text("weaker\n", encoding="utf-8")

    status = go(auto, run)

    assert [e["paths"] for e in auto.events(run, "forbidden_reverted")] == [["CONSTRAINTS.md"]]
    assert status == "done"
    assert (worktree / "CONSTRAINTS.md").read_text(encoding="utf-8") == "rules\n"
    committed = git(worktree, "log", "--name-only", "--format=", auto.head() + "..HEAD").split()
    assert "src/keep.py" in committed and "CONSTRAINTS.md" not in committed
