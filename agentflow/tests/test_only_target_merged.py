"""`gitops.only_target_merged_since` (#205): adopt a head GitHub moved ahead only when it added a merge of the target."""

from __future__ import annotations

import subprocess
from pathlib import Path

from agentflow import gitops

ENV = ("-c", "user.name=T", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false")


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *ENV, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def commit(cwd: Path, name: str) -> str:
    (cwd / name).write_text(name)
    git(cwd, "add", name)
    git(cwd, "commit", "-q", "-m", name)
    return git(cwd, "rev-parse", "HEAD")


def setup(tmp_path: Path) -> tuple[Path, str]:
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    work = tmp_path / "work"
    git(tmp_path, "clone", "-q", str(origin), str(work))
    commit(work, "base.txt")
    git(work, "push", "-q", "origin", "HEAD:main")
    git(work, "checkout", "-q", "-b", "feat")
    pushed = commit(work, "feat.txt")
    git(work, "push", "-q", "origin", "feat")
    return work, pushed


def advance_main(work: Path) -> None:
    git(work, "checkout", "-q", "main")
    commit(work, "later.txt")
    git(work, "push", "-q", "origin", "main")
    git(work, "checkout", "-q", "feat")


def test_a_merge_of_the_target_is_the_only_addition(tmp_path):
    work, pushed = setup(tmp_path)
    advance_main(work)
    git(work, "fetch", "-q", "origin")
    git(work, "merge", "-q", "--no-ff", "-m", "Merge main", "origin/main")
    assert gitops.only_target_merged_since(work, "main", pushed, git(work, "rev-parse", "HEAD"))


def test_a_commit_of_someone_elses_keeps_the_head_stale(tmp_path):
    work, pushed = setup(tmp_path)
    advance_main(work)
    git(work, "fetch", "-q", "origin")
    git(work, "merge", "-q", "--no-ff", "-m", "Merge main", "origin/main")
    head = commit(work, "foreign.txt")
    assert not gitops.only_target_merged_since(work, "main", pushed, head)


def test_a_head_that_does_not_descend_from_the_pushed_sha_is_refused(tmp_path):
    work, pushed = setup(tmp_path)
    git(work, "checkout", "-q", "-b", "other", "main")
    other = commit(work, "other.txt")
    assert not gitops.only_target_merged_since(work, "main", pushed, other)


def test_a_sha_that_is_not_a_full_sha_is_refused(tmp_path):
    work, pushed = setup(tmp_path)
    assert not gitops.only_target_merged_since(work, "main", pushed, "--all")
    assert not gitops.only_target_merged_since(work, "-x", pushed, pushed)
