"""`folders`: the home folder's directory tree, listed by `~/...` path for the dashboard's folder picker."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from agentflow import folders, repo_set
from agentflow.layers import WorkspaceSettings
from agentflow.tests.test_repo_set import make_repo


@pytest.fixture
def tree(tmp_path) -> Path:
    home = tmp_path / "home"
    code = home / "code"
    make_repo(code, "a")
    make_repo(code, "b", with_pack=False)
    make_repo(code / "c", "d", with_pack=False)
    make_repo(home / ".hidden", "e", with_pack=False)
    (home / "link").symlink_to(code)
    (home / "notes.txt").write_text("x", encoding="utf-8")
    return home


def test_home_lists_its_real_folders_only(tree):
    got = folders.listing(tree, (), 3, ())
    assert got == {"path": "~", "parent": None, "found": 3, "truncated": False,
                   "entries": [{"name": "code", "repo": False, "pack": False, "inside": 3}]}


def test_a_folder_lists_repositories_and_counts_inside_plain_folders(tree):
    got = folders.listing(tree, ("code",), 3, ())
    assert got["path"] == "~/code" and got["parent"] == "~" and got["found"] == 3
    assert got["entries"] == [{"name": "a", "repo": True, "pack": True, "inside": None},  # D18: no walk in a repository
                              {"name": "b", "repo": True, "pack": False, "inside": None},
                              {"name": "c", "repo": False, "pack": False, "inside": 1}]


@pytest.mark.parametrize("text", ["/etc", "code", "~root", "", "~~", "./~"])
def test_a_path_not_under_tilde_is_a_bad_path(text):
    with pytest.raises(folders.BadPath, match="^path must be ~ or start with ~/$"):
        folders.parse(text)


@pytest.mark.parametrize("text", ["~/", "~/a//b", "~/.", "~/..", "~/code/../..", "~/.hidden", "~/a\0b",
                                  "~/\udcff", "~/" + "/".join(["a"] * 33), "~/" + "x" * 256])
def test_a_bad_name_is_not_found_with_one_message(text):
    with pytest.raises(folders.NotFound, match="^no such folder$"):
        folders.parse(text)


def test_parse_splits_a_good_path():
    assert folders.parse("~") == ()
    assert folders.parse("~/code/c") == ("code", "c")
    assert folders.parse("~/" + "/".join(["a"] * 32)) == ("a",) * 32
    assert len(folders.parse("~/" + "x" * 255)[0]) == 255


@pytest.mark.parametrize("names", [("link",), ("notes.txt",), ("nope",)])
def test_a_symlink_a_file_or_a_missing_name_is_not_found(tree, names):
    with pytest.raises(folders.NotFound, match="^no such folder$"):
        folders.listing(tree, names, 3, ())
    with pytest.raises(folders.NotFound, match="^no such folder$"):
        folders.stat(tree, names, 3, ())


def test_a_symlink_inside_is_never_listed_or_entered(tree, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (tree / "code" / "out").symlink_to(outside)
    assert "link" not in [e["name"] for e in folders.listing(tree, (), 3, ())["entries"]]
    assert "out" not in [e["name"] for e in folders.listing(tree, ("code",), 3, ())["entries"]]
    with pytest.raises(folders.NotFound):
        folders.listing(tree, ("code", "out"), 3, ())


def test_no_file_name_is_ever_returned(tree):
    for names in ((), ("code",)):
        text = json.dumps(folders.listing(tree, names, 3, ()))
        assert "notes.txt" not in text and ".git" not in text


def test_a_symlinked_home_still_lists(tree, tmp_path):
    home_link = tmp_path / "home_link"
    home_link.symlink_to(tree)
    assert folders.listing(home_link, (), 3, ())["entries"] == folders.listing(tree, (), 3, ())["entries"]


@pytest.mark.parametrize("depth", [1, 2, 3])
def test_counts_match_what_resolve_finds(tree, depth):
    code = tree / "code"
    want = len(repo_set.resolve(WorkspaceSettings((str(code),), (), (), depth=depth)).repos)
    assert folders.listing(tree, ("code",), depth, ())["found"] == want
    assert folders.stat(tree, ("code",), depth, ())["found"] == want


def test_counts_apply_exclude(tree):
    got = folders.listing(tree, ("code",), 3, ("d",))
    assert got["found"] == 2
    assert [e["inside"] for e in got["entries"] if e["name"] == "c"] == [0]


def test_the_shared_budget_turns_later_counts_into_null(tree, monkeypatch):
    make_repo(tree / "code" / "c" / "x", "y", with_pack=False)
    monkeypatch.setattr(repo_set, "MAX_FOLDERS", 2)
    got = folders.listing(tree, (), 3, ())
    assert got["found"] is None
    assert [e["inside"] for e in got["entries"]] == [None]
    inner = folders.listing(tree, ("code",), 3, ())
    assert inner["found"] is None
    assert all(e["inside"] is None for e in inner["entries"])


def test_more_than_max_children_sets_truncated(tree, monkeypatch):
    monkeypatch.setattr(repo_set, "MAX_CHILDREN", 2)
    for name in ("p", "q", "r"):
        (tree / "many" / name).mkdir(parents=True)
    got = folders.listing(tree, ("many",), 3, ())
    assert got["truncated"] is True
    assert [e["name"] for e in got["entries"]] == ["p", "q"]


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root reads any folder")
def test_an_unreadable_folder_is_not_found_and_an_unreadable_child_is_not_searched(tree):
    locked = tree / "code" / "c"
    locked.chmod(0)
    try:
        with pytest.raises(folders.NotFound, match="^no such folder$"):
            folders.listing(tree, ("code", "c"), 3, ())
        got = folders.listing(tree, ("code",), 3, ())
        assert [e["inside"] for e in got["entries"] if e["name"] == "c"] == [0]
    finally:
        locked.chmod(0o755)


def test_stat_answers_for_the_folder_itself(tree):
    assert folders.stat(tree, ("code",), 3, ()) == {"found": 3, "repo": False, "pack": False}
    assert folders.stat(tree, ("code", "a"), 3, ()) == {"found": None, "repo": True, "pack": True}
    assert folders.stat(tree, ("code", "b"), 3, ()) == {"found": None, "repo": True, "pack": False}


def test_a_repository_folder_has_no_found_count_but_still_lists(tree):
    got = folders.listing(tree, ("code", "a"), 3, ())
    assert got["found"] is None and got["entries"] == []
