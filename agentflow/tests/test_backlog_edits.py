"""`backlog_edits`: what `backlog`'s tests can't show about the module on its own."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from agentflow import backlog, backlog_edits, backlog_file

YML = """version: 1
items:
  - id: a
    title: Alpha
    status: done
  - id: b
    title: Bee
    status: ready
  - id: c
    title: Cee
    status: ready
"""
ISSUE = {"number": 7, "title": "Login breaks", "labels": [{"name": "agentflow"}],
         "url": "https://github.com/example/repo/issues/7",
         "blockedBy": {"nodes": [], "totalCount": 0}, "blocking": {"nodes": [], "totalCount": 0}}


def test_the_module_loads_neither_the_backlog_nor_the_pipeline():
    probe = (
        "import sys, agentflow.backlog_edits; "
        "bad = [m for m in ('agentflow.backlog', 'agentflow.pipeline') if m in sys.modules]; "
        "print(bad); sys.exit(1 if bad else 0)"
    )
    root = Path(__file__).resolve().parents[2]
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=False, cwd=root)
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.fixture
def edits(flow_repo, gh, monkeypatch):
    """A `backlog` pack with one synced issue, and a fresh file lock: a lock kept anywhere else is another object."""
    flow_repo.configure({"work_source": {"kind": "backlog", "path": None}, "issues": {"sync_label": "agentflow"}})
    (flow_repo.root / "backlog.yml").write_text(YML, encoding="utf-8")
    monkeypatch.setenv("FAKE_GH_ISSUE_LIST", json.dumps([ISSUE]))
    assert backlog.sync_issues(flow_repo.cfg, flow_repo.root) == ""
    monkeypatch.setattr(backlog_edits, "FILE_LOCK", threading.Lock())
    return flow_repo


def sha(repo) -> str:
    return hashlib.sha256((repo.root / "backlog.yml").read_bytes()).hexdigest()


CALLS = {
    "add_file_item": lambda r: backlog_edits.add_file_item(r.cfg, r.root, {"id": "n", "title": "En"}, sha(r)),
    "add_issue_item": lambda r: backlog.add_issue_item(r.cfg, r.root, "7", sha(r)),
    "edit_item": lambda r: backlog_edits.edit_item(r.cfg, r.root, "b", {"title": "Renamed"}, sha(r)),
    "move": lambda r: backlog_edits.move(r.cfg, r.root, "c", "up", sha(r)),
}


@pytest.mark.parametrize("name", list(CALLS))
def test_every_page_edit_writes_under_the_one_file_lock(edits, monkeypatch, name):
    held: list[bool] = []

    def watched(real):
        def call(*args, **kwargs):
            held.append(backlog_edits.FILE_LOCK.locked())
            return real(*args, **kwargs)
        return call

    for writer in ("append_item", "set_fields", "move_item"):
        monkeypatch.setattr(backlog_file, writer, watched(getattr(backlog_file, writer)))
    before = sha(edits)
    CALLS[name](edits)
    assert held == [True]                          # one write, made while the lock is held
    assert sha(edits) != before                    # and it changed the file
    assert not backlog_edits.FILE_LOCK.locked()


def test_edit_item_frees_the_claim_outside_the_lock(edits, monkeypatch):
    calls: list[tuple] = []

    def freed(cfg, repo, item_id, was):
        calls.append((item_id, was, backlog_edits.FILE_LOCK.locked()))
        return ["a: freed"]

    monkeypatch.setattr(backlog_edits, "release_on_reopen", freed)
    new_sha, lines = backlog_edits.edit_item(edits.cfg, edits.root, "a", {"status": "ready"}, sha(edits))
    assert calls == [("a", "done", False)]
    assert (new_sha, lines) == (sha(edits), ["a: freed"])
