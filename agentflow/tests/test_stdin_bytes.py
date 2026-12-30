"""Text fed to git's stdin reaches it unchanged on every platform (`stdin_bytes.run_fed`), and the scan that keeps it
so (`stdin_scan`)."""

from __future__ import annotations

import ast
import subprocess
import sys

import pytest
from conftest import run_git
from stdin_scan import stdin_hits
from test_claims import windows_text_stdin

from agentflow import gitops
from agentflow.stdin_bytes import run_fed

ECHO = "import sys; data = sys.stdin.buffer.read(); sys.stdout.buffer.write(repr(data).encode() + b'\\r\\nend\\r')"


def test_run_fed_sends_the_text_as_it_is_and_reads_lines_as_text_mode_does(monkeypatch):
    windows_text_stdin(monkeypatch)
    proc = run_fed([sys.executable, "-c", ECHO], "a\nb é\n")
    assert proc.stdout == repr("a\nb é\n".encode()) + "\nend\n"
    assert proc.stderr == ""


def test_commit_constraint_writes_no_carriage_return(tmp_git, monkeypatch):
    head = run_git(tmp_git, "rev-parse", "HEAD").strip()
    windows_text_stdin(monkeypatch)
    sha = gitops.commit_constraint(tmp_git, "Lift a constraint\n\nbecause it is wrong", head)
    raw = subprocess.run(["git", "cat-file", "commit", sha], cwd=tmp_git, capture_output=True, check=True).stdout
    assert raw.endswith(b"\n\nLift a constraint\n\nbecause it is wrong\n")
    assert b"\r" not in raw


@pytest.mark.parametrize("src", [
    "import subprocess\nsubprocess.run(a, input=t, text=True)",
    "import subprocess\nsubprocess.run(a, input=t, universal_newlines=True)",
    "import subprocess\nsubprocess.run(a, input=t, encoding='utf-8')",
    "import subprocess\nsubprocess.check_output(a, input=t, errors='replace')",
    "import subprocess\nsubprocess.run(a, text=True, **extra)",
    "import subprocess\nsubprocess.Popen(a, stdin=subprocess.PIPE, text=True)",
    "import subprocess\nsubprocess.Popen(a, stdin=subprocess.PIPE if t else subprocess.DEVNULL, text=flag)",
    "import subprocess as sp\nsp.run(a, input=t, text=True)",
    "from subprocess import run as r\nr(a, input=t, text=True)",
])
def test_the_stdin_rule_fires_on(src):
    assert len(stdin_hits({"x.py": ast.parse(src)})) == 1


@pytest.mark.parametrize("src", [
    "import subprocess\nsubprocess.run(a, input=t.encode(), capture_output=True)",
    "import subprocess\nsubprocess.run(a, input=data, text=False)",
    "import subprocess\nsubprocess.run(a, stdin=subprocess.DEVNULL, text=True, **options)",
    "import subprocess\nsubprocess.run(a, capture_output=True, text=True)",
    "import subprocess\nsubprocess.Popen(a, stdin=subprocess.PIPE, encoding=None)",
    "from agentflow.stdin_bytes import run_fed\nrun_fed(a, t)",
])
def test_the_stdin_rule_allows(src):
    assert stdin_hits({"x.py": ast.parse(src)}) == []
