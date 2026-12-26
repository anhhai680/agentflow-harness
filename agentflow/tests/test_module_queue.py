"""`agentflow queue` in a `backlog` pack with claims on (D9): it reads the claims on `origin` live, never starts a
claimed item or an idea, and starts nothing when `origin` can't be read."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fake_ado import FakeAdo
from test_azure_boards_run import boards_repo
from test_backlog import ClaimBoard

from agentflow import module_queue, tracker
from agentflow.module_queue import QueueState, queue_tick

QUEUE_YML = """version: 1
items:
  - {id: a, title: Alpha, status: ready}
  - {id: b, title: Bee, status: ready}
  - {id: c, title: Sea, status: ready}
  - {id: d, title: Dee, status: ready, depends_on: [a]}
  - {id: i, title: An idea, status: backlog}
"""


def test_queue_skips_a_claimed_item_and_starts_ready_ones(flow_repo, tmp_path):
    cb = ClaimBoard(flow_repo, tmp_path, QUEUE_YML)
    cb.claim("a", status="waiting")
    started: list[str] = []
    said: list[str] = []

    def go(module: str) -> str:
        started.append(module)
        return f"run-{module}"

    assert queue_tick(cb.cfg, cb.root, 5, go, log=said.append) == ["b", "c"]
    assert started == ["b", "c"]  # `a` is claimed, `d` waits on it, `i` is an idea
    assert "queue: a blocked — claimed by Other (plan, waiting)" in said
    assert "queue: d blocked — waiting on a: claimed by Other (plan, waiting)" in said
    entries = {e["id"]: e for e in QueueState.load(cb.root).modules}
    assert entries["a"]["claim"]["by"] == "Other" and entries["a"]["run_id"] is None
    assert entries["i"]["run_id"] is None and "claim" not in entries["b"]
    found = module_queue.assess_modules(cb.cfg, cb.root)
    assert found.claims_error == "" and found.occupied == 0  # a claim elsewhere holds no slot here

    cb.take_origin_away()
    said.clear()
    # `b` and `c` have no run (the starter made none), so with origin readable they would start again
    assert queue_tick(cb.cfg, cb.root, 5, go, log=said.append) == []
    assert started == ["b", "c"]
    assert any(s.startswith("queue: could not read claims on origin: ") and "no item starts" in s for s in said)
    assert module_queue.assess_modules(cb.cfg, cb.root).claims_error.startswith("could not read claims on origin: ")


def test_queue_starts_a_graph_refresh_each_tick(flow_repo, tmp_path, monkeypatch):
    from agentflow import graph_refresh_run

    cb = ClaimBoard(flow_repo, tmp_path, QUEUE_YML)
    cb.cfg.graph.enabled = True
    calls: list[list] = []
    outcome: list = [True]

    def fake_start(repos) -> bool:
        calls.append(list(repos))
        if isinstance(outcome[0], Exception):
            raise outcome[0]
        return outcome[0]

    monkeypatch.setattr(graph_refresh_run, "start", fake_start)
    started: list[str] = []

    def go(module: str) -> str:
        started.append(module)
        return f"run-{module}"

    said: list[str] = []
    assert module_queue.run_queue(cb.cfg, cb.root, 5, go, once=True, log=said.append) == 0
    assert calls == [[cb.root]]
    assert "graph: started a refresh pass in the background" in said

    outcome[0] = OSError("no fork")  # a pass that cannot start never stops the queue
    said.clear()
    started.clear()
    assert module_queue.run_queue(cb.cfg, cb.root, 5, go, once=True, log=said.append) == 0
    assert "graph: could not start a refresh pass: OSError: no fork" in said
    assert started  # the modules still start

    outcome[0] = False  # refused or already running: nothing is said
    said.clear()
    assert module_queue.run_queue(cb.cfg, cb.root, 5, go, once=True, log=said.append) == 0
    assert not [line for line in said if line.startswith("graph:")]

    cb.cfg.graph.enabled = False  # graph off: the pass is asked about no repository
    calls.clear()
    outcome[0] = True
    assert module_queue.run_queue(cb.cfg, cb.root, 5, go, once=True, log=said.append) == 0
    assert calls == [[]]


def test_a_failed_run_here_gives_way_to_a_claim_elsewhere(flow_repo, tmp_path):
    from agentflow.state import Run

    cb = ClaimBoard(flow_repo, tmp_path, QUEUE_YML)
    mine = Run.create(cb.cfg, cb.root, "feature", {"module": "a"})
    mine.emit("run_failed", reason="boom")
    cb.claim("a", status="running")  # D4 released this run's claim, and the other clone took the item
    said: list[str] = []
    queue_tick(cb.cfg, cb.root, 5, lambda module: f"run-{module}", log=said.append)
    assert "queue: a blocked \u2014 claimed by Other (plan, running)" in said
    assert not any("a human must retry" in s for s in said)
    assert QueueState.load(cb.root).modules[0]["claim"]["by"] == "Other"


def test_a_live_run_here_wins_over_a_claim_elsewhere(flow_repo, tmp_path):
    from agentflow.state import Run

    cb = ClaimBoard(flow_repo, tmp_path, QUEUE_YML)
    Run.create(cb.cfg, cb.root, "feature", {"module": "a"})
    cb.claim("a")
    queue_tick(cb.cfg, cb.root, 5, lambda module: f"run-{module}")
    assert "claim" not in QueueState.load(cb.root).modules[0]


def test_a_capability_map_queue_reads_no_claims(flow_repo, monkeypatch):
    from agentflow import claims

    def no_git(*args, **kwargs):
        raise AssertionError("a capability map pack read claims")

    monkeypatch.setattr(claims, "_run", no_git)
    found = module_queue.assess_modules(flow_repo.configure({"backlog": {"claims": True}}), flow_repo.root)
    assert found.claims_error == ""


def test_queue_tick_skips_a_parked_repository(flow_repo, tmp_path, monkeypatch):
    from conftest import user_config_file

    from agentflow import gitops, graph_refresh_run
    from agentflow.integrations import PARKED_LINE

    cb = ClaimBoard(flow_repo, tmp_path, QUEUE_YML)
    user_config_file().write_text("github:\n  enabled: false\nazure_devops:\n  enabled: true\n", encoding="utf-8")
    fetched: list = []
    refreshed: list = []
    monkeypatch.setattr(gitops, "fetch_remote_branch", lambda *a, **k: fetched.append(a))
    monkeypatch.setattr(graph_refresh_run, "start", lambda repos: refreshed.append(repos))
    monkeypatch.setattr(module_queue, "_pr_sync_if_due", lambda *a, **k: refreshed.append("pr_sync"))
    swept: list = []
    monkeypatch.setattr(module_queue, "_sweep_worktrees", lambda *a, **k: swept.append(1))
    started: list[str] = []
    said: list[str] = []

    def go(module: str) -> str:
        started.append(module)
        return f"run-{module}"

    assert module_queue.run_queue(cb.cfg, cb.root, 5, go, once=True, log=said.append) == 0
    assert said.count(PARKED_LINE["github"]) == 1
    assert started == [] and fetched == [] and refreshed == []
    assert swept == [1]  # a parked repository's finished worktrees are still cleaned up
    assert not [line for line in said if line.startswith("started ")]

    user_config_file().write_text("github:\n  enabled: true\n", encoding="utf-8")  # switched on: the tick runs again
    said.clear()
    assert module_queue.run_queue(cb.cfg, cb.root, 5, go, once=True, log=said.append) == 0
    assert PARKED_LINE["github"] not in said and fetched and started


def test_issue_of_module_boards():
    assert module_queue.issue_of_module("ab-12", boards=True) == "12"
    assert module_queue.issue_of_module("issue-12", boards=True) is None
    assert module_queue.issue_of_module("ab-12") is None and module_queue.issue_of_module("issue-12") == "12"
    for odd in ("ab-0", "ab-012", "ab-", "ab-1-x", "AB-12", "ab-12345678901"):
        assert module_queue.issue_of_module(odd, boards=True) is None, odd


@pytest.fixture
def ado():
    with FakeAdo() as fake:
        yield fake


def test_done_reason_closed_work_item(flow_repo, ado, monkeypatch):
    from agentflow import finished, sources

    state = boards_repo(flow_repo, ado, monkeypatch)
    cfg, root = flow_repo.cfg, flow_repo.root
    view = module_queue.origin_view(cfg, root)
    node, marks = sources.ModuleNode("ab-42", []), finished.read_marks(root)

    def asked():
        return module_queue.done_reason(cfg, root, node, None, {}, view, {"ab-42"}, marks)

    assert asked() == (None, None)  # open
    state.items[42]["fields"]["System.State"] = "Closed"
    assert asked() == (finished.ISSUE_CLOSED, None)
    state.items[42]["fields"]["System.State"] = "Active"
    gone = sources.ModuleNode("issue-42", [])  # a GitHub-shaped module id is not a work item's on Boards
    assert module_queue.done_reason(cfg, root, gone, None, {}, view, {"issue-42"}, marks) == (None, None)


def test_issue_is_closed_boards_texts(flow_repo, ado, monkeypatch):
    from agentflow import tracker_azure

    boards_repo(flow_repo, ado, monkeypatch)
    cfg, root = flow_repo.cfg, flow_repo.root
    assert module_queue.issue_is_closed(cfg, root, "42") == (False, "")
    monkeypatch.setattr(tracker_azure.AzureTracker, "issue_state", lambda self, repo, number: {"state": 1})
    assert module_queue.issue_is_closed(cfg, root, "42") == (None, "Azure Boards gave no state for AB#42")


def test_issue_is_closed_github_text_with_no_state(flow_repo, monkeypatch):
    stateless = SimpleNamespace(issue_state=lambda repo, number: {})
    monkeypatch.setattr(tracker, "for_repo", lambda repo, cfg: stateless)
    assert module_queue.issue_is_closed(flow_repo.cfg, flow_repo.root, "42") == (None, "gh gave no state for issue #42")


def test_issue_is_closed_boards_failed_read_is_the_kind(flow_repo, ado, monkeypatch):
    state = boards_repo(flow_repo, ado, monkeypatch)
    state.fail("GET", "wit/workitems", 503, times=3)
    assert module_queue.issue_is_closed(flow_repo.cfg, flow_repo.root, "42") == (None, "server")
