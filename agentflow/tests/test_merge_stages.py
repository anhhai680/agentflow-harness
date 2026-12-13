"""`merge_stages.had_text_conflict` tells a text conflict from the other kinds of unmerged path (issue #196)."""

from __future__ import annotations

import subprocess
from pathlib import Path

from agentflow.merge_stages import had_text_conflict

ID = ["-c", "user.name=Test", "-c", "user.email=t@example.com"]


def git(root: Path, *args: str, check: bool = True) -> None:
    subprocess.run(["git", *ID, *args], cwd=root, check=check, capture_output=True)


def merge(tmp_path: Path, base: dict, ours: dict, theirs: dict, removed_ours=(), removed_theirs=()) -> Path:
    """A repo whose `git merge --no-commit` of `other` into `main` is left in progress."""
    git(tmp_path, "init", "-q", "-b", "main")
    for rel, data in base.items():
        (tmp_path / rel).write_bytes(data)
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "base", "--allow-empty")
    git(tmp_path, "checkout", "-q", "-b", "other")
    for rel, data in theirs.items():
        (tmp_path / rel).write_bytes(data)
    for rel in removed_theirs:
        git(tmp_path, "rm", "-q", rel)
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "theirs", "--allow-empty")
    git(tmp_path, "checkout", "-q", "main")
    for rel, data in ours.items():
        (tmp_path / rel).write_bytes(data)
    for rel in removed_ours:
        git(tmp_path, "rm", "-q", rel)
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "ours", "--allow-empty")
    git(tmp_path, "merge", "--no-commit", "other", check=False)
    return tmp_path


def test_a_text_conflict_is_one_with_or_without_its_markers(tmp_path):
    root = merge(tmp_path, {"a.txt": b"base\n"}, {"a.txt": b"ours\n"}, {"a.txt": b"theirs\n"})
    assert had_text_conflict(root, "a.txt")
    (root / "a.txt").write_text("settled, never staged\n", encoding="utf-8")
    assert had_text_conflict(root, "a.txt")


def test_an_add_add_text_conflict_has_no_base_and_still_counts(tmp_path):
    root = merge(tmp_path, {"keep.txt": b"x\n"}, {"new.txt": b"ours\n"}, {"new.txt": b"theirs\n"})
    assert had_text_conflict(root, "new.txt")


def test_a_binary_conflict_is_not_a_text_conflict(tmp_path):
    root = merge(tmp_path, {"b.bin": b"base\x00\n"}, {"b.bin": b"ours\x00\n"}, {"b.bin": b"theirs\x00\n"})
    assert not had_text_conflict(root, "b.bin")


def test_a_binary_add_add_conflict_is_not_a_text_conflict(tmp_path):
    root = merge(tmp_path, {"keep.txt": b"x\n"}, {"b.bin": b"ours\x00\n"}, {"b.bin": b"theirs\x00\n"})
    assert not had_text_conflict(root, "b.bin")


def test_a_side_that_deleted_the_file_is_not_a_text_conflict(tmp_path):
    root = merge(tmp_path, {"a.txt": b"base\n"}, {}, {"a.txt": b"theirs\n"}, removed_ours=["a.txt"])
    assert not had_text_conflict(root, "a.txt")


def test_the_other_side_deleting_the_file_is_not_a_text_conflict(tmp_path):
    root = merge(tmp_path, {"a.txt": b"base\n"}, {"a.txt": b"ours\n"}, {}, removed_theirs=["a.txt"])
    assert not had_text_conflict(root, "a.txt")


def test_a_path_with_no_unmerged_stages_is_not_a_conflict(tmp_path):
    root = merge(tmp_path, {"a.txt": b"base\n"}, {"a.txt": b"ours\n"}, {"a.txt": b"theirs\n"})
    assert not had_text_conflict(root, "missing.txt")
