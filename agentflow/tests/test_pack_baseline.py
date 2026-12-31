"""Issue 345: the tests of this repository's own pack fail only for what the branch added (`pack_baseline`)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from conftest import ROOT, run_git
from pack_baseline import added_issues

LISTED = "version: 1\nitems:\n  - {id: a, title: A, status: done, spec: docs/specs/agentflow-a.md, issue: 5}\n"
TWICE = LISTED + "  - {id: b, title: B, status: done, issue: 5}\n"  # one `issue` on two items: a validate error


def write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


def commit(root: Path, files: dict[str, str]) -> str:
    write(root, files)
    run_git(root, "add", "-A")
    run_git(root, "commit", "-q", "-m", "change")
    return run_git(root, "rev-parse", "HEAD").strip()


@pytest.fixture
def repo(tmp_cfg, tmp_path) -> Path:
    """A repository on `main`, equal to `origin/main`, whose pack reads a backlog; its work is done on `work`."""
    tmp_cfg({"work_source": {"kind": "backlog", "path": "backlog.yml"}})
    run_git(tmp_path, "init", "-q", "-b", "main")
    for key, value in (("user.name", "Test"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        run_git(tmp_path, "config", key, value)
    sha = commit(tmp_path, {"backlog.yml": LISTED, "docs/specs/agentflow-a.md": "# A\n"})
    run_git(tmp_path, "update-ref", "refs/remotes/origin/main", sha)
    return tmp_path


def unlisted(name: str) -> dict[str, str]:
    return {f"docs/specs/agentflow-{name}.md": f"# {name}\n"}


def about(repo: Path, text: str) -> list[str]:
    return [i.message for i in added_issues(repo) if text in i.message]


def push_main(repo: Path, files: dict[str, str]) -> None:
    """A commit on `main` that origin has too, made from the `work` branch."""
    run_git(repo, "checkout", "-q", "main")
    run_git(repo, "update-ref", "refs/remotes/origin/main", commit(repo, files))
    run_git(repo, "checkout", "-q", "work")


@pytest.mark.parametrize("pushed", [True, False])
def test_a_problem_inherited_from_main_is_not_the_branchs(repo, pushed):
    sha = commit(repo, unlisted("x"))
    if pushed:
        run_git(repo, "update-ref", "refs/remotes/origin/main", sha)
    run_git(repo, "checkout", "-q", "-b", "work")

    assert added_issues(repo) == []  # HEAD equals the base: just cut
    commit(repo, {"code.txt": "work\n"})
    assert added_issues(repo) == []


def test_a_merged_problem_is_not_the_branchs_during_the_merge_or_after_it(repo):
    run_git(repo, "checkout", "-q", "-b", "work")
    commit(repo, {"code.txt": "work\n"})
    push_main(repo, unlisted("x"))
    run_git(repo, "merge", "-q", "--no-ff", "--no-commit", "main")

    assert added_issues(repo) == []
    run_git(repo, "commit", "-q", "-m", "merge")
    assert added_issues(repo) == []


def test_a_problem_merged_from_a_commit_no_main_ref_holds_yet_counts_only_after_the_merge(repo):
    run_git(repo, "checkout", "-q", "-b", "side")
    commit(repo, unlisted("x"))
    run_git(repo, "checkout", "-q", "-b", "work", "main")
    run_git(repo, "merge", "-q", "--no-ff", "--no-commit", "side")

    assert added_issues(repo) == []  # MERGE_HEAD is a base while the merge is in progress
    run_git(repo, "commit", "-q", "-m", "merge")
    assert about(repo, "agentflow-x.md")


def test_what_the_branch_adds_still_counts_beside_an_inherited_problem(repo):
    run_git(repo, "update-ref", "refs/remotes/origin/main", commit(repo, unlisted("x")))
    run_git(repo, "checkout", "-q", "-b", "work")
    write(repo, unlisted("y"))  # not committed: the tree is what is judged

    assert about(repo, "agentflow-y.md") and not about(repo, "agentflow-x.md")


def test_a_branch_that_breaks_the_pack_fails(repo):
    run_git(repo, "checkout", "-q", "-b", "work")
    write(repo, {".agentflow/config.yaml": "gates: [\n"})

    assert [i.level for i in added_issues(repo)] == ["error"]


def test_an_inherited_problem_stays_inherited_when_its_item_moves(repo):
    run_git(repo, "update-ref", "refs/remotes/origin/main", commit(repo, {"backlog.yml": TWICE}))
    run_git(repo, "checkout", "-q", "-b", "work")
    assert added_issues(repo) == []
    commit(repo, {"backlog.yml": TWICE.replace("items:\n", "items:\n  - {id: z, title: Z, status: done}\n")})

    assert about(repo, "issue #5") == []


def test_main_itself_is_strict(repo):
    run_git(repo, "update-ref", "refs/remotes/origin/main", commit(repo, unlisted("x")))

    assert about(repo, "agentflow-x.md")


def test_without_a_base_every_issue_counts(repo):
    commit(repo, unlisted("x"))
    run_git(repo, "checkout", "-q", "-b", "work")
    run_git(repo, "branch", "-D", "main")
    run_git(repo, "update-ref", "-d", "refs/remotes/origin/main")

    assert about(repo, "agentflow-x.md")


def test_ci_checks_out_the_history_the_base_is_found_in():
    """A shallow checkout has no common commit with `origin/main`, so every inherited problem would fail a PR."""
    jobs = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))["jobs"]
    (checkout,) = [s for s in jobs["test-shard"]["steps"] if str(s.get("uses", "")).startswith("actions/checkout@")]

    assert checkout.get("with", {}).get("fetch-depth") == 0
