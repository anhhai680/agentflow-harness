"""git's UTF-8 output is read as UTF-8 whatever the code page is (issue 341): a repository in a folder named `Đồ án`
works with a `cp1252` default, and the scan that keeps it so (`stdin_scan.encoding_hits`)."""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest
from conftest import run_git
from stdin_scan import encoding_hits
from test_plug_and_play import toy

from agentflow import pack
from agentflow.flow import main


def windows_code_page(monkeypatch: pytest.MonkeyPatch, name: str = "cp1252") -> None:
    """A text-mode `subprocess` call that names no encoding decodes with `name`, as on Windows."""
    original = subprocess.Popen.__init__

    def init(self, *args, **kwargs):
        text = any(kwargs.get(key) for key in ("text", "universal_newlines", "errors"))
        if text and kwargs.get("encoding") is None:
            kwargs["encoding"] = name
        original(self, *args, **kwargs)

    monkeypatch.setattr(subprocess.Popen, "__init__", init)


def test_init_and_validate_work_in_a_folder_with_vietnamese_letters(tmp_path: Path, monkeypatch, capsys):
    folder = tmp_path / "Đồ án"
    folder.mkdir()
    repo = toy("docs", folder)
    monkeypatch.chdir(repo)
    windows_code_page(monkeypatch)

    assert main(["-C", str(repo), "init"]) == 0, capsys.readouterr()
    assert (repo / ".agentflow" / "config.yaml").is_file()
    assert main(["-C", str(repo), "validate"]) == 0, capsys.readouterr()


def test_a_linked_worktree_in_that_folder_finds_its_main_checkout(tmp_path: Path, monkeypatch):
    folder = tmp_path / "Đồ án"
    folder.mkdir()
    repo = toy("docs", folder)
    linked = folder / "linked"
    run_git(repo, "worktree", "add", "-q", "--detach", str(linked))
    windows_code_page(monkeypatch)

    assert pack.main_checkout(linked) == repo


@pytest.mark.parametrize("src", [
    "import subprocess\nsubprocess.run(a, text=True)",
    "import subprocess\nsubprocess.run(a, universal_newlines=True)",
    "import subprocess\nsubprocess.check_output(a, errors='replace')",
    "import subprocess\nsubprocess.Popen(a, text=flag, encoding=None)",
    "from subprocess import run as r\nr(a, text=True)",
])
def test_the_encoding_rule_fires_on(src):
    assert len(encoding_hits({"x.py": ast.parse(src)})) == 1


@pytest.mark.parametrize("src", [
    "import subprocess\nsubprocess.run(a, capture_output=True)",
    "import subprocess\nsubprocess.run(a, text=False)",
    "import subprocess\nsubprocess.run(a, text=True, encoding='utf-8')",
    "import subprocess\nsubprocess.run(a, encoding='utf-8', errors='replace')",
    "from agentflow.stdin_bytes import run_fed\nrun_fed(a, t)",
])
def test_the_encoding_rule_allows(src):
    assert encoding_hits({"x.py": ast.parse(src)}) == []
