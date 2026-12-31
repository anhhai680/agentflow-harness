"""`late_change.read`: the paths of one commit's late change, on throwaway repositories."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from agentflow import late_change
from agentflow.gitops import GitError
from agentflow.late_change import Change, read
from conftest import run_git


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "late"
    root.mkdir()
    run_git(root, "init", "-q", "-b", "main")
    run_git(root, "config", "user.name", "Test")
    run_git(root, "config", "user.email", "t@example.com")
    commit(root, {"a.txt": "base\n", "b.txt": "base\n", "c.txt": "one\ntwo\nthree\n"})
    return root


def commit(repo: Path, files: dict[str, str]) -> str:
    for name, text in files.items():
        (repo / name).write_text(text, encoding="utf-8")
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-q", "-m", "c")
    return run_git(repo, "rev-parse", "HEAD").strip()


def diverge(repo: Path, ours: dict[str, str], theirs: dict[str, str]) -> None:
    """`main` and `target` each get one commit; `main` is left checked out."""
    run_git(repo, "checkout", "-q", "-b", "target")
    commit(repo, theirs)
    run_git(repo, "checkout", "-q", "main")
    commit(repo, ours)


def merge(repo: Path) -> None:
    """Start merging `target`, leaving it uncommitted; a conflict is expected, not an error."""
    subprocess.run(["git", "merge", "--no-commit", "--no-ff", "-q", "target"], cwd=repo, capture_output=True,
                   check=False)


def clean_merge(repo: Path) -> str:
    diverge(repo, {"a.txt": "ours\n"}, {"b.txt": "theirs\n"})
    merge(repo)
    return commit(repo, {})


def merge_resolving(repo: Path, path: str, text: str) -> str:
    """Both sides change `a.txt`, the target alone changes `b.txt`; the conflict is resolved as `text`."""
    diverge(repo, {"a.txt": "ours\n"}, {"a.txt": "theirs\n", "b.txt": "theirs\n"})
    merge(repo)
    return commit(repo, {path: text})


@pytest.fixture
def no_git(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError(f"git was called: {args}")

    monkeypatch.setattr(late_change.subprocess, "run", fail)


def test_a_merge_shows_only_what_differs_from_gits_own(repo):
    sha = merge_resolving(repo, "a.txt", "both\n")
    assert read(repo, sha, merge=True, conflicts=["a.txt"]) == Change(("a.txt",), "")


def test_a_merge_nobody_edited_shows_nothing(repo):
    assert read(repo, clean_merge(repo), merge=True) == Change((), "")


def test_an_edit_made_on_the_way_through_a_merge_is_listed(repo):
    diverge(repo, {"a.txt": "ours\n"}, {"b.txt": "theirs\n"})
    merge(repo)
    sha = commit(repo, {"extra.txt": "slipped in\n"})
    assert read(repo, sha, merge=True) == Change(("extra.txt",), "")


@pytest.mark.parametrize("sha", ["--output=x", "HEAD", "", "A" * 40, "a" * 39, "a" * 65, "a" * 40 + "\n"])
def test_a_sha_that_is_not_one_never_reaches_git(repo, sha, no_git):
    assert read(repo, sha, merge=False).paths is None


def test_a_plain_commit(repo):
    sha = commit(repo, {"a.txt": "changed\n", "new.txt": "n\n"})
    assert read(repo, sha, merge=False) == Change(("a.txt", "new.txt"), "")


def test_a_resolution_that_deletes_or_renames_a_file_is_listed(repo):
    diverge(repo, {"a.txt": "ours\n"}, {"a.txt": "theirs\n"})
    merge(repo)
    (repo / "b.txt").unlink()
    (repo / "c.txt").rename(repo / "moved.txt")
    sha = commit(repo, {"a.txt": "both\n"})
    assert read(repo, sha, merge=True, conflicts=["a.txt"]) == Change(("a.txt", "b.txt", "c.txt", "moved.txt"), "")


def test_odd_names_stay_whole(repo):
    names = ["new\nline.txt", "tệp.txt", "-n.txt", 'say "hi".txt', "\nlead.txt", "cr\rx.txt"]
    sha = commit(repo, dict.fromkeys(names, "x\n"))
    assert sorted(read(repo, sha, merge=False).paths) == sorted(names)


def test_a_name_that_is_not_utf8_can_still_be_written_as_utf8(repo):
    blob = run_git(repo, "rev-parse", "HEAD:a.txt").strip().encode()
    subprocess.run(["git", "update-index", "--index-info"], cwd=repo, check=True,
                   input=b"100644 " + blob + b"\tbad\xff.txt\n")
    run_git(repo, "commit", "-q", "-m", "bytes")  # from the index: the filesystem may refuse such a name
    paths = read(repo, run_git(repo, "rev-parse", "HEAD").strip(), merge=False).paths
    assert [p.encode("utf-8") for p in paths] == ["bad�.txt".encode()]


def test_skip_leaves_the_backlog_file_out(repo):
    sha = commit(repo, {"a.txt": "changed\n", "backlog.yml": "items: []\n"})
    assert read(repo, sha, merge=False, skip=["backlog.yml"]) == Change(("a.txt",), "")


def test_a_setting_cannot_hide_a_path(repo):
    run_git(repo, "config", "diff.renames", "copies")
    run_git(repo, "config", "diff.ignoreSubmodules", "all")
    head = run_git(repo, "rev-parse", "HEAD").strip()
    run_git(repo, "update-index", "--add", "--cacheinfo", f"160000,{head},sub")
    run_git(repo, "commit", "-q", "-m", "gitlink")
    assert read(repo, run_git(repo, "rev-parse", "HEAD").strip(), merge=False).paths == ("sub",)


def old_git(monkeypatch, *, combined: bool = True) -> None:
    """A git that refuses `--remerge-diff` (and, without `combined`, `-c` too)."""
    real = late_change._git

    def run(worktree, *args):
        if "--remerge-diff" in args or (not combined and "-c" in args):
            raise GitError("git show failed: fatal:\n  unrecognized argument: --remerge-diff " + "x" * 400)
        return real(worktree, *args)

    monkeypatch.setattr(late_change, "_git", run)


def test_a_git_without_remerge_diff_falls_back(repo, monkeypatch):
    sha = merge_resolving(repo, "a.txt", "theirs\n")  # one side taken whole: `-c` alone would not list it
    old_git(monkeypatch)
    change = read(repo, sha, merge=True, conflicts=["a.txt", "backlog.yml"], skip=["backlog.yml"])
    assert change.paths == ("a.txt",)
    assert change.fallback.startswith("git show failed: fatal: unrecognized argument")
    assert "\n" not in change.fallback and len(change.fallback) == 300


def test_the_fallback_also_lists_what_the_merge_changed_from_both_sides(repo, monkeypatch):
    sha = merge_resolving(repo, "a.txt", "both\n")
    old_git(monkeypatch)
    assert read(repo, sha, merge=True, conflicts=["c.txt"]).paths == ("a.txt", "c.txt")


def test_a_fallback_that_fails_too_is_unreadable(repo, monkeypatch):
    sha = merge_resolving(repo, "a.txt", "both\n")
    old_git(monkeypatch, combined=False)
    change = read(repo, sha, merge=True, conflicts=["a.txt"])
    assert change.paths is None and change.fallback


@pytest.mark.parametrize("merge_", [True, False])
def test_an_unreadable_commit_is_none_not_empty(repo, merge_):
    assert read(repo, "1" * 40, merge=merge_, conflicts=["a.txt"]).paths is None


def test_a_git_that_cannot_run_is_unreadable_not_an_error(tmp_path):
    assert read(tmp_path / "gone", "1" * 40, merge=False).paths is None


def test_a_git_that_hangs_is_unreadable_not_an_error(repo, monkeypatch):
    def hang(*args, **kwargs):
        raise subprocess.TimeoutExpired("git", 1)

    monkeypatch.setattr(late_change.subprocess, "run", hang)
    assert read(repo, "1" * 40, merge=False).paths is None
