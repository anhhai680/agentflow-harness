"""The Backlog's Azure Boards sync, cache and cards (issue-161, slice A7, task 7; spec sections 1, 3 and 4, C4)."""

from __future__ import annotations

import dataclasses
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fake_ado import FakeAdo, leaks, relation
from test_azure_boards_run import boards_repo
from test_tracker_azure import RUN_ID, WHEN, note_progress

from agentflow import backlog, boards_sync, dashboard
from agentflow.integrations import Hosts, Switches

PRED = "System.LinkTypes.Dependency-Reverse"
SUCC = "System.LinkTypes.Dependency-Forward"
PACK = {"azure_boards": {"sync_tag": "*", "epic_types": ["Epic"], "types": ["User Story", "Bug", "Epic"]}}
CLAIMS_OFF = {"backlog": {"claims": False}}


@pytest.fixture
def ado():
    with FakeAdo() as fake:
        yield fake


def rig(flow_repo, ado, monkeypatch, extra=None):
    """An Azure Repos + Azure Boards repository that syncs every item of three types; returns the fake's Boards state
    with no work item on it."""
    state = boards_repo(flow_repo, ado, monkeypatch, patch={**PACK, **(extra or {})})
    state.items.clear()
    return state


def cards_of(flow_repo, now=None):
    snap = backlog.snapshot(flow_repo.cfg, flow_repo.root, now)
    return {card["key"]: card for card in snap["cards"]}, snap


def tag_of(flow_repo) -> str:
    return flow_repo.cfg.azure_boards.in_progress_tag


def test_stories_become_cards_with_lane_epic_and_blocked_by(flow_repo, ado, monkeypatch):  # acceptance 1
    state = rig(flow_repo, ado, monkeypatch)
    state.add_item(5, kind="Bug", title="Crash on login", relations=[relation(SUCC, 7)])
    state.add_item(7, kind="User Story", title="Login with SSO", relations=[relation(PRED, 5)])
    state.add_item(9, kind="Epic", title="Single sign-on")
    assert backlog.sync_issues(flow_repo.cfg, flow_repo.root) == ""
    cards, _ = cards_of(flow_repo)
    assert sorted(cards) == ["issue:5", "issue:7", "issue:9"]
    assert [cards[k]["lane"] for k in ("issue:5", "issue:7", "issue:9")] == ["bug", "feature", "feature"]
    assert cards["issue:7"]["label"] == "AB#7 · Login with SSO"
    assert cards["issue:5"]["label"] == "AB#5 · Crash on login"
    assert [cards[k]["epic"] for k in ("issue:5", "issue:7", "issue:9")] == [False, False, True]
    assert cards["issue:7"]["deps"] == ["issue:5"] and cards["issue:7"]["status"] == "blocked"
    assert cards["issue:5"]["blocks"] == [{"key": "issue:7", "label": "AB#7"}]
    assert cards["issue:7"]["url"].endswith("/_workitems/edit/7")


def test_an_empty_title_is_the_bare_reference(flow_repo, ado, monkeypatch):
    state = rig(flow_repo, ado, monkeypatch)
    state.add_item(7, title="")
    backlog.sync_issues(flow_repo.cfg, flow_repo.root)
    cards, _ = cards_of(flow_repo)
    assert cards["issue:7"]["label"] == "AB#7"


def test_taken_card_shows_owner_phase_and_stale(flow_repo, ado, monkeypatch):  # acceptance 2
    state = rig(flow_repo, ado, monkeypatch)
    state.add_item(7, tags=tag_of(flow_repo))
    note_progress(state, 7)
    backlog.sync_issues(flow_repo.cfg, flow_repo.root)
    cards, _ = cards_of(flow_repo, WHEN + timedelta(minutes=10))
    card = cards["issue:7"]
    assert card["status"] == "taken"
    assert (card["by"], card["run"], card["phase"], card["updated"]) == ("Lee Dana", RUN_ID, "build", "2026-12-11 14:20 UTC")
    assert card["note"] == f"taken by Lee Dana: run {RUN_ID}, phase build, updated 2026-12-11 14:20 UTC"
    assert card["age_s"] == 600 and card["stale"] is False
    late = WHEN + timedelta(hours=flow_repo.cfg.backlog.claim_stale_h, minutes=1)
    stale, _ = cards_of(flow_repo, late)
    assert stale["issue:7"]["stale"] is True and stale["issue:7"]["note"].endswith(", stale")
    assert stale["issue:7"]["age_s"] == flow_repo.cfg.backlog.claim_stale_h * 3600 + 60


def test_tagged_without_comment_is_unknown_owner_never_stale(flow_repo, ado, monkeypatch):
    state = rig(flow_repo, ado, monkeypatch)
    state.add_item(7, tags=tag_of(flow_repo))
    backlog.sync_issues(flow_repo.cfg, flow_repo.root)
    cards, _ = cards_of(flow_repo, WHEN + timedelta(days=400))
    card = cards["issue:7"]
    assert card["status"] == "taken" and card["note"] == "taken by unknown owner (no agentflow progress comment)"
    assert (card["by"], card["run"], card["phase"], card["updated"]) == ("unknown", "", "unknown", "")
    assert card["age_s"] is None and card["stale"] is False


def test_claims_off_taken_note(flow_repo, ado, monkeypatch):
    state = rig(flow_repo, ado, monkeypatch, CLAIMS_OFF)
    state.add_item(7, tags=tag_of(flow_repo))
    backlog.sync_issues(flow_repo.cfg, flow_repo.root)
    cards, _ = cards_of(flow_repo)
    card = cards["issue:7"]
    assert card["status"] == "taken" and card["note"] == backlog.TAKEN_BOARDS
    assert not {"by", "run", "phase", "updated", "age_s", "stale"} & set(card)
    assert [r for r in ado.requests if "comments" in r["path"]] == []


def test_a_card_that_is_not_taken_carries_no_claim_fields(flow_repo, ado, monkeypatch):
    state = rig(flow_repo, ado, monkeypatch)
    state.add_item(7)
    backlog.sync_issues(flow_repo.cfg, flow_repo.root)
    cards, _ = cards_of(flow_repo)
    assert not {"by", "run", "phase", "updated", "age_s", "stale"} & set(cards["issue:7"])
    assert cards["issue:7"]["status"] == "ready"


def test_failed_wiql_keeps_last_list_and_sets_note(flow_repo, ado, monkeypatch):
    state = rig(flow_repo, ado, monkeypatch)
    state.add_item(7)
    assert backlog.sync_issues(flow_repo.cfg, flow_repo.root) == ""
    state.fail("POST", "wit/wiql", 503)
    assert backlog.sync_issues(flow_repo.cfg, flow_repo.root) == "Azure Boards not updated: server"
    cards, snap = cards_of(flow_repo)
    assert list(cards) == ["issue:7"] and snap["issues_note"] == "Azure Boards not updated: server"


def test_grammar_refusal_note(flow_repo, ado, monkeypatch):
    rig(flow_repo, ado, monkeypatch)
    cfg = dataclasses.replace(flow_repo.cfg, azure_boards=dataclasses.replace(flow_repo.cfg.azure_boards, area_path="a\\\\b"))
    before = len(ado.requests)
    note = backlog.sync_issues(cfg, flow_repo.root)
    assert note == "Azure Boards not updated: azure_boards.area_path cannot be used in a query: has an empty level"
    assert len(ado.requests) == before


def test_a_value_error_with_other_text_is_only_refused(flow_repo, ado, monkeypatch):
    rig(flow_repo, ado, monkeypatch)
    secret = "sk-not-for-the-board"

    def boom(cfg, repo):
        raise ValueError(f"the reply said {secret}")

    from agentflow import tracker_azure

    monkeypatch.setattr(tracker_azure, "sync", boom)
    note = backlog.sync_issues(flow_repo.cfg, flow_repo.root)
    assert note == "Azure Boards not updated: refused" and secret not in note


def test_changed_filter_drops_cached_list(flow_repo, ado, monkeypatch):
    state = rig(flow_repo, ado, monkeypatch)
    state.add_item(7, tags="x")
    backlog.sync_issues(flow_repo.cfg, flow_repo.root)
    assert list(cards_of(flow_repo)[0]) == ["issue:7"]
    changed = dataclasses.replace(flow_repo.cfg, azure_boards=dataclasses.replace(flow_repo.cfg.azure_boards, sync_tag="x"))
    assert backlog.snapshot(changed, flow_repo.root)["cards"] == []  # before the next sync


def test_synced_boards_hostile_cache(flow_repo, ado, monkeypatch):
    rig(flow_repo, ado, monkeypatch)
    cfg = flow_repo.cfg
    good = "https://dev.azure.com/contoso/Fabrikam/_workitems/edit/7"
    base = {"title": "T", "lane": "feature", "in_progress": True, "blocked_by": [], "blocks": [],
            "deps_complete": True, "deps_note": ""}
    entries = [
        {**base, "number": "7", "url": good, "epic": True, "claim": {"by": "Lee", "run": "", "phase": "build", "updated": ""}},
        {**base, "number": "8", "url": "https://evil.example/x", "epic": "yes", "claim": "bad"},
        {**base, "number": "9", "url": good, "epic": 1, "claim": {"by": "Lee", "run": "../x", "phase": "build", "updated": ""}},
        {**base, "number": "10", "url": "http://dev.azure.com/c/p/_workitems/edit/10", "epic": False, "claim": None},
    ]
    backlog._save_state(flow_repo.root, issues=entries, issues_label=boards_sync.cache_key(cfg.azure_boards))
    synced = {e["number"]: e for e in backlog._synced(cfg, backlog._load_state(flow_repo.root))}
    assert synced["7"]["url"] == good and synced["7"]["epic"] is True and synced["7"]["claim"]["by"] == "Lee"
    assert synced["8"]["url"] == "" and synced["8"]["epic"] is False and synced["8"]["claim"] == dict(boards_sync.UNKNOWN_CLAIM)
    assert synced["9"]["url"] == "" and synced["9"]["epic"] is False and synced["9"]["claim"] == dict(boards_sync.UNKNOWN_CLAIM)
    assert synced["10"]["url"] == "" and synced["10"]["claim"] is None


def test_azure_off_no_request_no_module(flow_repo, ado, monkeypatch):  # acceptance 5
    state = rig(flow_repo, ado, monkeypatch)
    state.add_item(7)
    off = dataclasses.replace(flow_repo.cfg, switches=Switches(github=True, azure_devops=False))
    for name in ("agentflow.tracker_azure", "agentflow.ado_http"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.delattr("agentflow.tracker_azure", raising=False)
    monkeypatch.delattr("agentflow.ado_http", raising=False)
    before = len(ado.requests)
    assert backlog.sync_issues(off, flow_repo.root) == ""
    assert len(ado.requests) == before
    assert "agentflow.tracker_azure" not in sys.modules and "agentflow.ado_http" not in sys.modules
    assert "issues" not in backlog._load_state(flow_repo.root)


def test_the_backlog_loads_no_azure_client():
    probe = (
        "import sys, agentflow.backlog; "
        "bad = [m for m in ('agentflow.ado_http', 'agentflow.ado_auth', 'agentflow.tracker_azure') if m in sys.modules]; "
        "print(bad); sys.exit(1 if bad else 0)"
    )
    root = Path(__file__).resolve().parents[2]
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=False, cwd=root)
    assert done.returncode == 0, done.stdout


def test_boards_cards_shown_with_github_off(flow_repo, ado, monkeypatch):  # review focus 1
    state = rig(flow_repo, ado, monkeypatch)
    state.add_item(7)
    backlog.sync_issues(flow_repo.cfg, flow_repo.root)
    monkeypatch.setattr(dashboard, "live_switches", lambda: Switches(github=False, azure_devops=True))
    monkeypatch.setattr(dashboard.repo_context, "parked_line", lambda cfg, repo: None)
    ctx = SimpleNamespace(cfg=flow_repo.cfg, repo=flow_repo.root)
    snap = backlog.snapshot(flow_repo.cfg, flow_repo.root)
    data = dashboard._board_hosts({"backlog": snap["cards"], "issues_note": "Azure Boards not updated: server",
                                   "alerts_note": "x"}, ctx)
    assert [c["key"] for c in data["backlog"]] == ["issue:7"]
    assert data["issues_note"] == "Azure Boards not updated: server" and data["alerts_note"] == ""
    github = dataclasses.replace(flow_repo.cfg, hosts=Hosts("github", "github"))
    gone = dashboard._board_hosts({"backlog": snap["cards"], "issues_note": "n", "alerts_note": "x"},
                                  SimpleNamespace(cfg=github, repo=flow_repo.root))
    assert gone["backlog"] == [] and gone["issues_note"] == ""


def test_refresh_syncs_boards_with_github_off(flow_repo, ado, monkeypatch):
    rig(flow_repo, ado, monkeypatch)
    monkeypatch.setattr(dashboard, "live_switches", lambda: Switches(github=False, azure_devops=True))
    monkeypatch.setattr(dashboard.worktree_cleanup_run, "sweep", lambda cfg, repo: None)
    monkeypatch.setattr(dashboard.integrations_run, "settle_pending", lambda cfg, repo: 0)
    seen = []
    monkeypatch.setattr(backlog, "sync_issues", lambda cfg, repo: seen.append(backlog.sync_on(cfg)) or "")
    dashboard._refresh(SimpleNamespace(), SimpleNamespace(cfg=flow_repo.cfg, repo=flow_repo.root))
    assert seen == [True]


def test_remove_refusal_on_boards(flow_repo, ado, monkeypatch):
    rig(flow_repo, ado, monkeypatch)
    cfg = flow_repo.cfg
    assert backlog.leaves_text(cfg, "7") == "AB#7 leaves Backlog when it is closed on Azure Boards"
    tagged = dataclasses.replace(cfg, azure_boards=dataclasses.replace(cfg.azure_boards, sync_tag="ready"))
    assert (backlog.leaves_text(tagged, "7")
            == "AB#7 leaves Backlog when it is closed or loses the 'ready' tag on Azure Boards")
    github = dataclasses.replace(cfg, hosts=Hosts("github", "github"),
                                 issues=dataclasses.replace(cfg.issues, sync_label="ready"))
    assert (backlog.leaves_text(github, "7")
            == "issue #7 leaves Backlog when it is closed or loses the 'ready' label on GitHub")


def test_sync_on_and_ref_text(flow_repo):
    cfg = flow_repo.cfg
    github = dataclasses.replace(cfg, hosts=Hosts("github", "github"), issues=dataclasses.replace(cfg.issues, sync_label="x"),
                                 azure_boards=dataclasses.replace(cfg.azure_boards, sync_tag="y"))
    assert backlog.sync_on(github) is True and backlog.sync_on(
        dataclasses.replace(github, issues=dataclasses.replace(cfg.issues, sync_label=""))) is False
    assert backlog.ref_text(github, "5") == "issue #5" and backlog.issue_module(github, "5") == "issue-5"
    boards = dataclasses.replace(github, hosts=Hosts("github", "azure_boards"))
    assert backlog.sync_on(boards) is True  # its own tag, not the GitHub label
    off = dataclasses.replace(boards, azure_boards=dataclasses.replace(cfg.azure_boards, sync_tag=""))
    assert backlog.sync_on(off) is False  # whatever the GitHub label says
    assert backlog.ref_text(boards, "5") == "AB#5" and backlog.issue_module(boards, "5") == "ab-5"


def test_no_sentinel_after_sync(flow_repo, ado, monkeypatch):
    state = rig(flow_repo, ado, monkeypatch)
    state.add_item(5, tags=tag_of(flow_repo))
    state.add_item(7, relations=[relation(PRED, 5)])
    note_progress(state, 5)
    backlog.sync_issues(flow_repo.cfg, flow_repo.root)
    snap = backlog.snapshot(flow_repo.cfg, flow_repo.root, datetime(2026, 12, 11, 15, 0, tzinfo=UTC))
    root = Path(os.environ["XDG_STATE_HOME"])
    files = [p.read_bytes().decode("utf-8", "replace") for p in root.rglob("*") if p.is_file()]
    assert not leaks(snap, *files)
