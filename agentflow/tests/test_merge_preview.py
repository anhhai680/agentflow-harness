"""`merge_preview`: what git says about a merge, asked of throwaway repositories with the real git."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentflow import merge_preview
from agentflow.merge_preview import Preview, both_changed, contained, preview

Files = dict[str, bytes | None]  # None deletes the file


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()


def init(path: Path, *args: str) -> Path:
    path.mkdir()
    git(path, "init", "-q", "-b", "main", *args)
    if "--bare" not in args:
        for key, value in (("user.name", "Tester"), ("user.email", "tester@example.com"), ("commit.gpgsign", "false")):
            git(path, "config", key, value)
    return path


def commit(repo: Path, files: Files) -> str:
    for name, data in files.items():
        if data is None:
            (repo / name).unlink()
        else:
            (repo / name).write_bytes(data)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", "change")
    return git(repo, "rev-parse", "HEAD")


def diverge(repo: Path, base: Files, ours: Files, theirs: Files) -> tuple[str, str]:
    """Two commits on top of one that holds `base`: the checkout ends on `ours`."""
    commit(repo, base)
    git(repo, "checkout", "-q", "-b", "theirs")
    theirs_sha = commit(repo, theirs)
    git(repo, "checkout", "-q", "main")
    return commit(repo, ours), theirs_sha


def text_conflict(repo: Path) -> tuple[str, str]:
    return diverge(repo, {"t.txt": b"a\n"}, {"t.txt": b"b\n"}, {"t.txt": b"c\n"})


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return init(tmp_path / "repo")


# --------------------------------------------------------------------------- preview


def test_a_clean_merge_is_clean(repo):
    ours, theirs = diverge(repo, {"t.txt": b"a\n"}, {"mine.txt": b"m\n"}, {"other.txt": b"o\n"})
    assert preview(repo, ours, theirs) == Preview("clean")


def test_a_text_conflict_names_its_files(repo):
    ours, theirs = text_conflict(repo)
    assert preview(repo, ours, theirs) == Preview("conflict", files=("t.txt",))


def test_a_binary_file_is_unmarked(repo):
    ours, theirs = diverge(repo, {"b.bin": b"\0\1a"}, {"b.bin": b"\0\1b"}, {"b.bin": b"\0\1c"})
    assert preview(repo, ours, theirs) == Preview("conflict", files=("b.bin",), unmarked=("b.bin",))


def test_a_file_one_side_deleted_is_unmarked(repo):
    ours, theirs = diverge(repo, {"del.txt": b"a\n"}, {"del.txt": None}, {"del.txt": b"c\n"})
    assert preview(repo, ours, theirs) == Preview("conflict", files=("del.txt",), unmarked=("del.txt",))


def test_a_union_merge_is_clean(repo):
    base = {".gitattributes": b"u.md merge=union\n", "u.md": b"a\n"}
    ours, theirs = diverge(repo, base, {"u.md": b"a\nb\n"}, {"u.md": b"a\nc\n"})
    assert preview(repo, ours, theirs) == Preview("clean")


def test_a_commit_git_does_not_know_is_unknown(repo):
    ours = commit(repo, {"t.txt": b"a\n"})
    assert preview(repo, ours, "1" * 40) == Preview("unknown")


@pytest.mark.parametrize("bad", ["", "HEAD", "main", "--help", "a" * 39])
def test_only_full_commit_ids_reach_git(repo, monkeypatch, bad):
    monkeypatch.setattr(merge_preview.subprocess, "run", lambda *a, **k: pytest.fail("git was run"))
    good = "a" * 40
    for ours, theirs in ((bad, good), (good, bad)):
        assert preview(repo, ours, theirs) == Preview("unknown")
        assert both_changed(repo, ours, theirs) is None


def test_a_git_without_write_tree_is_unknown(repo, monkeypatch):
    def old_git(args, **kwargs):
        return subprocess.CompletedProcess(args, 129, stdout=b"", stderr=b"usage: git merge-tree\n")

    monkeypatch.setattr(merge_preview.subprocess, "run", old_git)
    assert preview(repo, "a" * 40, "b" * 40) == Preview("unknown")


def test_a_timeout_is_unknown(repo, monkeypatch):
    def slow(args, **kwargs):
        raise subprocess.TimeoutExpired(args, kwargs["timeout"])

    monkeypatch.setattr(merge_preview.subprocess, "run", slow)
    assert preview(repo, "a" * 40, "b" * 40) == Preview("unknown")
    assert both_changed(repo, "a" * 40, "b" * 40) is None


def test_a_newline_in_a_name_is_one_file(repo):
    ours, theirs = diverge(repo, {"n\nl": b"a\n"}, {"n\nl": b"b\n"}, {"n\nl": b"c\n"})
    assert preview(repo, ours, theirs) == Preview("conflict", files=("n\nl",))


def test_a_name_that_is_not_utf8_is_unmarked(repo):
    name = b"caf\xe9.txt".decode("utf-8", "surrogateescape")
    try:
        (repo / name).write_bytes(b"a\n")
    except (OSError, UnicodeError):
        pytest.skip("this file system refuses a name that is not UTF-8")
    ours, theirs = diverge(repo, {name: b"a\n"}, {name: b"b\n"}, {name: b"c\n"})
    assert preview(repo, ours, theirs) == Preview("conflict", files=(name,), unmarked=(name,))


def test_one_time_limit_covers_every_file(repo, monkeypatch):
    names = tuple(f"f{i:02}.txt" for i in range(30))
    ours, theirs = diverge(repo, {n: b"a\n" for n in names}, {n: b"b\n" for n in names}, {n: b"c\n" for n in names})
    now = [0.0]
    calls: list[list[str]] = []
    real = subprocess.run

    def run(args, **kwargs):
        calls.append(args)
        proc = real(args, **kwargs)
        now[0] += 100  # the merge itself used up the limit
        return proc

    monkeypatch.setattr(merge_preview.subprocess, "run", run)
    monkeypatch.setattr(merge_preview, "time", SimpleNamespace(monotonic=lambda: now[0]))
    assert preview(repo, ours, theirs, timeout=60) == Preview("conflict", files=names, unmarked=names)
    assert len(calls) == 1 and "merge-tree" in calls[0]


def test_the_work_tree_and_index_are_untouched(repo):
    ours, theirs = text_conflict(repo)
    (repo / "loose.txt").write_bytes(b"not staged\n")

    def seen() -> tuple[str, ...]:
        return (git(repo, "status", "--porcelain"), git(repo, "rev-parse", "HEAD"), git(repo, "for-each-ref"))

    before = seen()
    assert preview(repo, ours, theirs).state == "conflict"
    assert both_changed(repo, ours, theirs) == ["t.txt"]
    assert seen() == before


# --------------------------------------------------------------------------- contained


def with_origin(tmp_path: Path, repo: Path) -> None:
    origin = init(tmp_path / "origin.git", "--bare")
    git(repo, "remote", "add", "origin", str(origin))


def test_a_failed_fetch_says_nothing(repo, monkeypatch):
    sha = commit(repo, {"t.txt": b"a\n"})
    git(repo, "update-ref", "refs/remotes/origin/main", sha)  # a stale ref must not answer for the fetch
    monkeypatch.setattr(merge_preview, "fetch_remote_branch", lambda *a, **k: False)
    assert contained(repo, "main", sha) == ("", None)


def test_a_missing_target_says_nothing(repo, tmp_path):
    sha = commit(repo, {"t.txt": b"a\n"})
    with_origin(tmp_path, repo)
    git(repo, "push", "-q", "origin", "main")
    assert contained(repo, "release", sha) == ("", None)


def test_contained_yes_and_no(repo, tmp_path):
    first = commit(repo, {"t.txt": b"a\n"})
    second = commit(repo, {"t.txt": b"b\n"})
    with_origin(tmp_path, repo)
    git(repo, "push", "-q", "origin", "main")
    assert contained(repo, "main", second) == (second, True)
    assert contained(repo, "main", first) == (second, False)
    assert contained(repo, "main", "--help") == (second, None)


def test_a_replaced_commit_does_not_read_as_contained(repo, tmp_path):
    first = commit(repo, {"t.txt": b"a\n"})
    second = commit(repo, {"t.txt": b"b\n"})
    third = commit(repo, {"t.txt": b"c\n"})
    with_origin(tmp_path, repo)
    git(repo, "push", "-q", "origin", f"{second}:refs/heads/main")
    git(repo, "replace", first, third)  # `first` now reads as a child of `second`
    assert contained(repo, "main", first) == (second, False)


# --------------------------------------------------------------------------- both_changed


def test_both_changed_lists_the_common_files(repo):
    base = {"both.txt": b"1\n2\n3\n4\n5\n", "mine.txt": b"a\n", "other.txt": b"a\n"}
    ours = {"both.txt": b"0\n2\n3\n4\n5\n", "mine.txt": b"b\n"}
    theirs = {"both.txt": b"1\n2\n3\n4\n9\n", "other.txt": b"b\n"}
    assert both_changed(repo, *diverge(repo, base, ours, theirs)) == ["both.txt"]


def test_no_merge_base_lists_nothing(repo):
    ours = commit(repo, {"t.txt": b"a\n"})
    git(repo, "checkout", "-q", "--orphan", "alone")
    theirs = commit(repo, {"t.txt": b"b\n"})
    assert both_changed(repo, ours, theirs) is None
