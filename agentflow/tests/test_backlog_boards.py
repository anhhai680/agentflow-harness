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
from fake_ado import AZ_SENTINEL, FakeAdo, leaks, relation
from test_azure_boards_run import boards_repo
from test_tracker_azure import RUN_ID, WHEN, note_progress

from agentflow import backlog, backlog_cards, boards_sync, dashboard, synced_issues
from agentflow.integrations import Hosts, Switches

PRED = "System.LinkTypes.Dependency-Reverse"
SUCC = "System.LinkTypes.Dependency-Forward"
PACK = {"azure_boards": {"sync_tag": "*", "epic_types": ["Epic"], "types": ["User Story", "Bug", "Epic"]}}
CLAIMS_OFF = {"backlog": {"claims": False}}


@pytest.fixture
def ado():
    with FakeAdo() as fake:
        yield fake


def rig(flow_repo, ado, monkeypatch, extra=None, token="env"):
    """An Azure Repos + Azure Boards repository that syncs every item of three types; returns the fake's Boards state
    with no work item on it. `token="az_cli"` signs in with the (fake) Azure CLI; the state's `az` is its handle."""
    state = boards_repo(flow_repo, ado, monkeypatch, patch={**PACK, **(extra or {})}, token=token)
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


def test_sync_with_az_cli(flow_repo, ado, monkeypatch):
    state = rig(flow_repo, ado, monkeypatch, token="az_cli")
    state.add_item(5, kind="Bug", title="Crash on login", relations=[relation(SUCC, 7)])
    state.add_item(7, kind="User Story", title="Login with SSO", relations=[relation(PRED, 5)])
    state.add_item(9, kind="Epic", title="Single sign-on")
    assert backlog.sync_issues(flow_repo.cfg, flow_repo.root) == ""
    cards, snap = cards_of(flow_repo)  # the cards of test_stories_become_cards_with_lane_epic_and_blocked_by
    assert sorted(cards) == ["issue:5", "issue:7", "issue:9"]
    assert [cards[k]["lane"] for k in ("issue:5", "issue:7", "issue:9")] == ["bug", "feature", "feature"]
    assert cards["issue:7"]["label"] == "AB#7 · Login with SSO"
    assert [cards[k]["epic"] for k in ("issue:5", "issue:7", "issue:9")] == [False, False, True]
    assert cards["issue:7"]["deps"] == ["issue:5"] and cards["issue:7"]["status"] == "blocked"
    assert cards["issue:5"]["blocks"] == [{"key": "issue:7", "label": "AB#7"}]
    assert state.az.calls() and {r["headers"].get("authorization") for r in ado.requests} == {f"Bearer {AZ_SENTINEL}"}
    root = Path(os.environ["XDG_STATE_HOME"])
    files = [p.read_bytes().decode("utf-8", "replace") for p in root.rglob("*") if p.is_file()]
    assert not leaks(snap, *files, state.az.calls())  # both Entra sentinels, over what sync left behind and az's log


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
    assert card["status"] == "taken" and card["note"] == synced_issues.TAKEN_BOARDS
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
    synced = {e["number"]: e for e in synced_issues.synced(cfg, backlog._load_state(flow_repo.root))}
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


SYNC_OFF = {"azure_boards": {**PACK["azure_boards"], "sync_tag": ""}}
EMPTY_NOTE = "no work items in the current iteration of the project's default team"  # the defaults' iteration and team


def test_sync_off_note_on_boards_with_azure_on(flow_repo, ado, monkeypatch):
    rig(flow_repo, ado, monkeypatch, extra=SYNC_OFF)
    assert flow_repo.cfg.azure_boards.sync_tag == ""
    assert synced_issues.BOARDS_SYNC_OFF == 'Azure Boards sync is off: set azure_boards.sync_tag in Settings ("*" for every work item).'
    assert backlog.snapshot(flow_repo.cfg, flow_repo.root)["issues_note"] == synced_issues.BOARDS_SYNC_OFF


def test_no_sync_off_note_with_azure_off_or_on_github(flow_repo, ado, monkeypatch):
    cfg = flow_repo.cfg
    assert cfg.hosts.tracker != synced_issues.BOARDS and not cfg.issues.sync_label
    assert backlog.snapshot(cfg, flow_repo.root)["issues_note"] == ""  # GitHub, sync_label ""
    rig(flow_repo, ado, monkeypatch, extra=SYNC_OFF)
    off = dataclasses.replace(flow_repo.cfg, switches=Switches(github=True, azure_devops=False))
    assert backlog.snapshot(off, flow_repo.root)["issues_note"] == ""  # Boards, Azure DevOps off


def test_an_empty_sync_stores_the_empty_note(flow_repo, ado, monkeypatch):
    rig(flow_repo, ado, monkeypatch)
    assert backlog.sync_issues(flow_repo.cfg, flow_repo.root) == EMPTY_NOTE
    assert backlog.snapshot(flow_repo.cfg, flow_repo.root)["issues_note"] == EMPTY_NOTE
    stored = backlog._load_state(flow_repo.root)
    assert stored["issues_note"] == EMPTY_NOTE and synced_issues.BOARDS_SYNC_OFF not in str(stored)


def test_a_failed_sync_gets_no_empty_note(flow_repo, ado, monkeypatch):
    state = rig(flow_repo, ado, monkeypatch)
    state.fail("POST", "wit/wiql", 503)
    note = backlog.sync_issues(flow_repo.cfg, flow_repo.root)
    assert note.startswith("Azure Boards not updated: ") and "no work items" not in note


def test_refresh_reply_is_unchanged_while_the_sync_is_off(flow_repo, ado, monkeypatch):
    rig(flow_repo, ado, monkeypatch, extra=SYNC_OFF)
    assert backlog.sync_issues(flow_repo.cfg, flow_repo.root) == ""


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
    monkeypatch.setattr(backlog, "sync_issues", lambda cfg, repo: seen.append(synced_issues.sync_on(cfg)) or "")
    dashboard._refresh(SimpleNamespace(), SimpleNamespace(cfg=flow_repo.cfg, repo=flow_repo.root))
    assert seen == [True]


def test_remove_refusal_on_boards(flow_repo, ado, monkeypatch):
    rig(flow_repo, ado, monkeypatch)
    cfg = flow_repo.cfg
    assert synced_issues.leaves_text(cfg, "7") == "AB#7 leaves Backlog when it is closed on Azure Boards"
    tagged = dataclasses.replace(cfg, azure_boards=dataclasses.replace(cfg.azure_boards, sync_tag="ready"))
    assert (synced_issues.leaves_text(tagged, "7")
            == "AB#7 leaves Backlog when it is closed or loses the 'ready' tag on Azure Boards")
    github = dataclasses.replace(cfg, hosts=Hosts("github", "github"),
                                 issues=dataclasses.replace(cfg.issues, sync_label="ready"))
    assert (synced_issues.leaves_text(github, "7")
            == "issue #7 leaves Backlog when it is closed or loses the 'ready' label on GitHub")


def test_sync_on_and_ref_text(flow_repo):
    cfg = flow_repo.cfg
    github = dataclasses.replace(cfg, hosts=Hosts("github", "github"), issues=dataclasses.replace(cfg.issues, sync_label="x"),
                                 azure_boards=dataclasses.replace(cfg.azure_boards, sync_tag="y"))
    assert synced_issues.sync_on(github) is True and synced_issues.sync_on(
        dataclasses.replace(github, issues=dataclasses.replace(cfg.issues, sync_label=""))) is False
    assert synced_issues.ref_text(github, "5") == "issue #5" and synced_issues.issue_module(github, "5") == "issue-5"
    boards = dataclasses.replace(github, hosts=Hosts("github", "azure_boards"))
    assert synced_issues.sync_on(boards) is True  # its own tag, not the GitHub label
    off = dataclasses.replace(boards, azure_boards=dataclasses.replace(cfg.azure_boards, sync_tag=""))
    assert synced_issues.sync_on(off) is False  # whatever the GitHub label says
    assert synced_issues.ref_text(boards, "5") == "AB#5" and synced_issues.issue_module(boards, "5") == "ab-5"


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


# ---------------------------------------------------------------------------------- starting a Boards card (task 8)


def started(flow_repo, key="issue:7"):
    """`begin_start` then `run_start` with a spawn that starts the run through `pipeline.start`, as the real one does."""
    from agentflow.pipeline import RunOptions, start

    job = backlog.begin_start(flow_repo.cfg, flow_repo.root, key)
    seen = []

    def spawn(repo, lane, params, **kw):
        seen.append((lane, dict(params)))
        return start(flow_repo.cfg, repo, lane, params, RunOptions()).id

    return job, backlog.run_start(flow_repo.cfg, flow_repo.root, job, spawn=spawn), seen


def fresh(flow_repo, ado, monkeypatch, extra=None, token="env", **items):
    state = rig(flow_repo, ado, monkeypatch, extra, token)
    for number, kw in items.items():
        state.add_item(int(number.lstrip("n")), **kw)
    backlog.sync_issues(flow_repo.cfg, flow_repo.root)
    return state


def test_card_start_runs_a6_flow(flow_repo, ado, monkeypatch):  # acceptance 1
    state = fresh(flow_repo, ado, monkeypatch, n7={})
    job, run_id, seen = started(flow_repo)
    assert job.label == "AB#7" and job.params == {"issue": "7", "module": "ab-7"}
    assert seen == [("feature", {"issue": "7", "module": "ab-7"})]
    assert run_id is not None
    assert state.items[7]["fields"]["System.Tags"] == tag_of(flow_repo)
    assert len(state.posts) == 1 and state.posts[0][0] == 7
    assert job.new_module is None or job.new_module["responsibility"] == "Azure Boards work item AB#7"


def test_taken_card_start_refused_with_a6_text(flow_repo, ado, monkeypatch):
    state = fresh(flow_repo, ado, monkeypatch, n7={})
    state.items[7]["fields"]["System.Tags"] = tag_of(flow_repo)
    note_progress(state, 7)
    backlog.sync_issues(flow_repo.cfg, flow_repo.root)
    with pytest.raises(backlog_cards.Refused) as refused:
        backlog.begin_start(flow_repo.cfg, flow_repo.root, "issue:7")
    assert str(refused.value) == (f"AB#7 is taken by Lee Dana: run {RUN_ID}, phase build, updated 2026-12-11 14:20 UTC "
                                  "(agentflow backlog release --work-item 7 frees it)")
    assert state.patches == [] and state.posts == []


def test_unknown_owner_start_refused(flow_repo, ado, monkeypatch):
    state = fresh(flow_repo, ado, monkeypatch, n7={})
    state.items[7]["fields"]["System.Tags"] = tag_of(flow_repo)
    backlog.sync_issues(flow_repo.cfg, flow_repo.root)
    with pytest.raises(backlog_cards.Refused) as refused:
        backlog.begin_start(flow_repo.cfg, flow_repo.root, "issue:7")
    assert str(refused.value) == ("AB#7 is taken by unknown owner (no agentflow progress comment); "
                                  "agentflow backlog release --work-item 7 frees it")


def test_claims_off_taken_start_refused_with_the_tag_text(flow_repo, ado, monkeypatch):
    state = fresh(flow_repo, ado, monkeypatch, CLAIMS_OFF, n7={})
    state.items[7]["fields"]["System.Tags"] = tag_of(flow_repo)
    backlog.sync_issues(flow_repo.cfg, flow_repo.root)
    with pytest.raises(backlog_cards.Refused) as refused:
        backlog.begin_start(flow_repo.cfg, flow_repo.root, "issue:7")
    assert str(refused.value) == f"AB#7 {synced_issues.TAKEN_BOARDS}"


def test_taken_now_refuses_closed_and_blocked(flow_repo, ado, monkeypatch):  # acceptance 4
    state = fresh(flow_repo, ado, monkeypatch, n7={}, n8={})
    cfg, root = flow_repo.cfg, flow_repo.root
    assert synced_issues.taken_now(cfg, root, "7", backlog._load_state(root)) is None
    state.items[7]["fields"]["System.State"] = "Closed"
    assert synced_issues.taken_now(cfg, root, "7", backlog._load_state(root)) == "AB#7 is closed on Azure Boards"
    state.add_item(5)
    state.add_item(6, state="Closed")
    state.add_item(4)
    state.items[8]["relations"] = [relation(PRED, 5), relation(PRED, 6), relation(PRED, 4)]
    says = "AB#8 is blocked: runs after AB#5 (open), AB#4 (open)"
    assert synced_issues.taken_now(cfg, root, "8", backlog._load_state(root)) == says


def test_taken_now_leaves_tagged_to_take_with_claims_on(flow_repo, ado, monkeypatch):
    state = fresh(flow_repo, ado, monkeypatch, n7={})
    state.items[7]["fields"]["System.Tags"] = f"Other; {tag_of(flow_repo).upper()}"
    assert synced_issues.taken_now(flow_repo.cfg, flow_repo.root, "7", backlog._load_state(flow_repo.root)) is None


def test_taken_now_tag_folded_claims_off(flow_repo, ado, monkeypatch):  # review focus 5
    state = fresh(flow_repo, ado, monkeypatch, CLAIMS_OFF, n7={})
    state.items[7]["fields"]["System.Tags"] = f"Other; {tag_of(flow_repo).upper()}"
    said = synced_issues.taken_now(flow_repo.cfg, flow_repo.root, "7", backlog._load_state(flow_repo.root))
    assert said == f"AB#7 {synced_issues.TAKEN_BOARDS}"


def test_taken_now_failed_read_is_none(flow_repo, ado, monkeypatch):
    state = fresh(flow_repo, ado, monkeypatch, n7={})
    state.items[7]["fields"]["System.State"] = "Closed"
    state.fail("GET", "wit/workitems", 503, times=3)
    assert synced_issues.taken_now(flow_repo.cfg, flow_repo.root, "7", backlog._load_state(flow_repo.root)) is None


def test_add_issue_item_writes_ab_id(flow_repo, ado, monkeypatch):
    import hashlib

    from conftest import run_git

    fresh(flow_repo, ado, monkeypatch, {"work_source": {"kind": "backlog", "path": None}}, n7={"title": "Login with SSO"})
    (flow_repo.root / "backlog.yml").write_text("version: 1\nitems:\n  - {id: other, title: Other, status: ready}\n",
                                                encoding="utf-8")
    run_git(flow_repo.root, "add", "-A")
    run_git(flow_repo.root, "commit", "-q", "-m", "backlog")
    sha = hashlib.sha256((flow_repo.root / "backlog.yml").read_bytes()).hexdigest()
    backlog.add_issue_item(flow_repo.cfg, flow_repo.root, "7", sha)
    text = (flow_repo.root / "backlog.yml").read_text(encoding="utf-8")
    assert "id: ab-7" in text and "issue: 7" in text and "issue-7" not in text
    item = next(i for i in backlog.backlog_file.read(flow_repo.root / "backlog.yml")[0] if i.id == "ab-7")
    assert (item.title, item.issue) == ("Login with SSO", 7)


def test_issue_blocker_texts_say_ab(flow_repo, ado, monkeypatch):
    fresh(flow_repo, ado, monkeypatch, n7={})
    pic = backlog._picture(flow_repo.cfg, flow_repo.root)
    assert pic["boards"] is True
    assert backlog._issue_blocker("7", pic) is None
    pic["file_items"]["ab-7"] = backlog.BacklogItem(id="ab-7", deps=[], title="t", lane="", status="ready", spec="",
                                                    issue=7, notes="")
    assert backlog._issue_blocker("7", pic) == "AB#7 is item ab-7: start module:ab-7 instead"
    assert synced_issues.ref_text(flow_repo.cfg, "7") == "AB#7"
    with pytest.raises(backlog_cards.Refused) as refused:
        backlog.begin_start(flow_repo.cfg, flow_repo.root, "issue:99")
    assert str(refused.value).startswith("AB#99 is not open")
