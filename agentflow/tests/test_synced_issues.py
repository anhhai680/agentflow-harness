"""`synced_issues`: what `backlog`'s tests can't show about the module on its own."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentflow import backlog, synced_issues, tracker, tracker_azure
from agentflow.forge import HostError
from agentflow.integrations import Hosts, Switches
from agentflow.state import runs_root

NONE = {"nodes": [], "totalCount": 0}
URL = "https://github.com/acme/api/issues/{}"
ROW = {"number": 7, "title": "t", "url": URL.format(7), "labels": [], "blockedBy": NONE, "blocking": NONE}
CARD = {"number": "7", "title": "t", "lane": "feature", "in_progress": False, "url": URL.format(7), "blocked_by": [],
        "blocks": [], "deps_complete": True, "deps_note": ""}


def _cfg(tracker_kind="github", *, on=True):
    """A repository whose issues come from `tracker_kind`, with its sync `on` or off."""
    return SimpleNamespace(
        hosts=Hosts("github", tracker_kind), switches=Switches(github=True, azure_devops=True),
        lanes={"feature": {}}, backlog=SimpleNamespace(claims=False),
        issues=SimpleNamespace(sync_label="agentflow" if on else "", lane_labels={}, sync_lane="feature",
                               in_progress_label=""),
        azure_boards=SimpleNamespace(sync_tag="*" if on else ""))


def _host(monkeypatch, **calls):
    monkeypatch.setattr(tracker, "for_repo", lambda repo, cfg: SimpleNamespace(**calls))


def _fail(*args):
    raise HostError("SECRET reply")


def _saved(repo) -> bool:
    return (runs_root(repo) / backlog.STATE_NAME).exists()


def test_the_module_loads_neither_the_backlog_nor_an_azure_client():
    probe = (
        "import sys, agentflow.synced_issues; "
        "bad = [m for m in ('agentflow.backlog', 'agentflow.tracker_azure', 'agentflow.ado_http', 'agentflow.ado_auth') "
        "if m in sys.modules]; "
        "print(bad); sys.exit(1 if bad else 0)"
    )
    root = Path(__file__).resolve().parents[2]
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=False, cwd=root)
    assert done.returncode == 0, done.stdout + done.stderr


def test_a_working_sync_returns_what_to_save_and_writes_nothing(monkeypatch, tmp_path):
    _host(monkeypatch, open_issues=lambda repo, label, limit: ([ROW], False))
    changes = synced_issues.refreshed(_cfg(), tmp_path, {})
    assert set(changes) == {"issues", "issues_label", "issues_note", "issues_at"}
    assert (changes["issues"], changes["issues_label"], changes["issues_note"]) == ([CARD], "agentflow", "")
    assert not _saved(tmp_path)


@pytest.mark.parametrize("kind, note", [
    ("github", "GitHub issues not updated: SECRET reply"),  # `gh`'s own first line, as today
    ("azure_boards", "Azure Boards not updated: refused"),  # never a reply's text
], ids=["github", "boards"])
def test_a_failed_sync_returns_the_note_alone(monkeypatch, tmp_path, kind, note):
    _host(monkeypatch, open_issues=_fail)
    monkeypatch.setattr(tracker_azure, "sync", _fail)
    state = {"issues_label": "agentflow", "issues": [CARD]}
    assert synced_issues.refreshed(_cfg(kind), tmp_path, state) == {"issues_note": note}
    assert not _saved(tmp_path)


@pytest.mark.parametrize("kind", ["github", "azure_boards"])
def test_a_sync_that_is_off_clears_the_cache_once(monkeypatch, tmp_path, kind):
    _host(monkeypatch, open_issues=_fail)
    monkeypatch.setattr(tracker_azure, "sync", _fail)
    cfg = _cfg(kind, on=False)
    cleared = {"issues": [], "issues_label": "", "issues_note": ""}
    assert synced_issues.refreshed(cfg, tmp_path, {}) == {}
    assert synced_issues.refreshed(cfg, tmp_path, {"issues_label": "x", "issues": [CARD]}) == cleared
    assert backlog.sync_issues(cfg, tmp_path) == "" and not _saved(tmp_path)  # nothing cached: no file is written
    backlog._save_state(tmp_path, issues_label="x", issues=[CARD], issues_note="old", merged={"r": True})
    assert backlog.sync_issues(cfg, tmp_path) == ""
    assert backlog._load_state(tmp_path) == {**cleared, "merged": {"r": True}}  # the other keys stay


def test_the_start_check_uses_the_state_it_is_given(monkeypatch, tmp_path):
    blocker = {"nodes": [{"number": 3, "url": URL.format(3), "state": "OPEN"}], "totalCount": 1}
    _host(monkeypatch, issue_status_facts=lambda repo, number: (
        {"state": "OPEN", "labels": [], "blockedBy": blocker}, False))
    state = {"issues_label": "agentflow", "issues": [CARD]}  # the cached url says which repository is this one
    says = "issue #7 is blocked: runs after "
    assert synced_issues.taken_now(_cfg(), tmp_path, "7", state) == says + "issue #3 (open)"
    assert synced_issues.taken_now(_cfg(), tmp_path, "7", {}) == says + "acme/api#3 (open)"
