"""The running-gate line: what `status`, `agents` and the run card say about a gate that is running now."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta

from agentflow import platform_compat
from agentflow.views import _alive, agents_table, agents_view, board, board_table, gate_line, running_gate

KEY = "verify/verify"
START = datetime(2026, 12, 2, 10, 0, 0, tzinfo=UTC)


def _started(ts: datetime = START, **extra) -> dict:
    return {"type": "gate_started", "ts": ts.isoformat(timespec="seconds"), "key": KEY, "gate": "engine_tests",
            "tier": "full", "timeout_s": 5400, "expected_s": 4200, **extra}


def _result(**extra) -> dict:
    return {"type": "gate_result", "ts": (START + timedelta(minutes=70)).isoformat(timespec="seconds"), "key": KEY,
            "gate": "engine_tests", "tier": "full", "passed": True, **extra}


def _log(run, text: str) -> None:
    folder = run.gate_log_dir(KEY)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "engine_tests.log").write_bytes(text.encode("utf-8"))


def _runner(run, pid: int) -> None:
    (run.dir / "runner.lock").write_text(str(pid), encoding="utf-8")


def _dead_pid() -> int:
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


def test_running_gate_line(run):
    _runner(run, os.getpid())
    _log(run, "tests/test_a.py ....\ntests/test_b.py ....\n[ 91%]\n")
    info = running_gate(run, [_started()], START + timedelta(minutes=63))
    assert (info["key"], info["gate"], info["tier"], info["elapsed_s"]) == (KEY, "engine_tests", "full", 3780)
    assert (info["timeout_s"], info["expected_s"], info["last"]) == (5400, 4200, "[ 91%]")
    assert gate_line(info) == 'engine_tests · full · 63 / 90 min · ~70 min expected · last: "[ 91%]"'


def test_gate_line_leaves_out_what_it_does_not_know():
    info = {"key": KEY, "gate": "lint", "tier": "affected", "elapsed_s": 120, "timeout_s": 600, "expected_s": None,
            "last": ""}
    assert gate_line(info) == "lint · affected · 2 / 10 min"


def test_running_gate_gone_after_result(run):
    _runner(run, os.getpid())
    now = START + timedelta(minutes=71)
    assert running_gate(run, [_started()], now) is not None
    assert running_gate(run, [_started(), _result()], now) is None
    assert running_gate(run, [_started(), _result(gate="lint")], now) is not None  # another gate's result
    again = _started(ts=START + timedelta(minutes=71))
    assert running_gate(run, [_started(), _result(), again], now) is not None  # the same gate, run again
    _runner(run, _dead_pid())
    assert running_gate(run, [_started()], now) is None  # nobody runs the gate any more


def test_running_gate_without_a_runner_lock_is_none(run):
    assert running_gate(run, [_started()], START + timedelta(minutes=1)) is None


def test_running_line_strips_escapes_and_cuts(run):
    _runner(run, os.getpid())
    _log(run, "first\n\x1b[31m<b>" + "x" * 200 + "\x07\n\n")
    info = running_gate(run, [_started()], START + timedelta(minutes=1))
    last = info["last"]
    assert last.startswith("<b>xxx")
    assert len(last) <= 60
    assert not any(ord(c) < 32 or ord(c) == 127 or "\x80" <= c <= "\x9f" for c in last)
    assert gate_line(info).endswith(f'last: "{last}"')
    _log(run, "a \x1b]0;title\x07b \x1b[2K\rprogress 50%‮\n")  # an OSC title, a CSI erase, a bidi override
    assert running_gate(run, [_started()], START)["last"] == "progress 50%"


def test_an_unreadable_log_gives_an_empty_last(run):
    _runner(run, os.getpid())
    assert running_gate(run, [_started()], START)["last"] == ""  # no log yet
    folder = run.gate_log_dir(KEY)
    folder.mkdir(parents=True)
    (folder / "elsewhere.log").write_text("secret\n", encoding="utf-8")
    (folder / "engine_tests.log").symlink_to(folder / "elsewhere.log")  # a planted symlink is never followed
    assert running_gate(run, [_started()], START)["last"] == ""


def _card_of(run, repo, cfg) -> dict:
    return next(c for c in board(repo, cfg)["cards"] if c["run_id"] == run.id)


def test_card_waiting_line(run, repo, cfg):
    run.emit("ci_policies", key="ship/ci", policies=[{"name": "Reviewers", "state": "pending", "blocking": True}])
    run.emit("ci_policies", key="ship/ci", policies=[{"name": "Reviewers", "state": "pending", "blocking": True},
                                                     {"name": "Work items", "state": "queued", "blocking": True},
                                                     {"name": "Comments", "state": "pass", "blocking": True}])
    data = board(repo, cfg)
    card = next(c for c in data["cards"] if c["run_id"] == run.id)
    assert card["waiting_reviewers"] == "Reviewers, Work items"
    assert "  waiting on reviewers: Reviewers, Work items" in board_table(data).splitlines()


def test_card_no_waiting_line(run, repo, cfg):
    assert _card_of(run, repo, cfg)["waiting_reviewers"] == ""
    run.emit("ci_policies", key="ship/ci", policies=[{"name": "Reviewers", "state": "pending", "blocking": True}])
    run.emit("ci_policies", key="ship/ci", policies=[{"name": "Reviewers", "state": "pass", "blocking": True}])
    data = board(repo, cfg)
    assert next(c for c in data["cards"] if c["run_id"] == run.id)["waiting_reviewers"] == ""
    assert "waiting on reviewers" not in board_table(data)


def test_card_waiting_line_from_hostile_rows(run, repo, cfg):
    run.emit("ci_policies", key="ship/ci",
             policies=[5, {"name": 7}, {"name": "<b>x</b>", "state": "pending"}])
    data = board(repo, cfg)
    assert next(c for c in data["cards"] if c["run_id"] == run.id)["waiting_reviewers"] == "<b>x</b>"
    run.emit("ci_policies", key="ship/ci", policies="not a list")
    assert _card_of(run, repo, cfg)["waiting_reviewers"] == ""


def test_board_and_agents_tables_show_running_gate(run, repo, cfg):
    _runner(run, os.getpid())
    _log(run, "[ 91%]\n")
    run.emit("agent_started", agent="claude", pid=os.getpid(), model="sonnet", effort="high", step=KEY,
             session_id="s1")
    run.emit("gate_started", key=KEY, gate="engine_tests", tier="full", cmd="pytest", timeout_s=5400, expected_s=4200)
    data = board(repo, cfg)
    card = next(c for c in data["cards"] if c["run_id"] == run.id)
    assert card["running_gate"]["gate"] == "engine_tests"
    line = gate_line(card["running_gate"])
    assert line.startswith("engine_tests · full · 0 / 90 min · ~70 min expected")
    assert line.endswith('last: "[ 91%]"')
    assert line in board_table(data)
    view = agents_view(repo, cfg)
    assert [r["running_gate"]["gate"] for r in view["live"]] == ["engine_tests"]
    assert line in agents_table(view)
    run.emit("gate_result", key=KEY, gate="engine_tests", tier="full", passed=True)
    assert "engine_tests · full" not in board_table(board(repo, cfg))
    assert "engine_tests · full" not in agents_table(agents_view(repo, cfg))


def test_slow_gates_rule():
    from agentflow.metrics import slow_gates

    assert slow_gates({"a": 71.0, "b": 70.0, "c": None}, {"a": 100, "b": 100, "c": 100}) == [
        {"gate": "a", "expected_s": 71.0, "timeout_s": 100}]


def test_metrics_table_warns_slow_gate(repo, cfg):
    from agentflow import gates
    from agentflow.config import gate_timeout_s
    from agentflow.state import runs_root
    from agentflow.views import metrics_table, metrics_view

    name = cfg.gate_sets["verify"][0]
    gate = cfg.gates[name]
    seconds = 0.8 * gate_timeout_s(cfg, gate)
    for i in range(3):
        folder = runs_root(repo) / f"slow-{i}"
        folder.mkdir(parents=True)
        event = {"type": "gate_result", "ts": f"2026-12-0{i + 1}T10:00:00+00:00", "key": KEY, "gate": name,
                 "tier": "full", "passed": True, "cmd": gates.command_digest(gate, cfg.defaults.env),
                 "duration_s": seconds}
        (folder / "events.jsonl").write_text(json.dumps(event) + "\n", encoding="utf-8")
    view = metrics_view(repo, cfg, all_time=True)
    assert [r["gate"] for r in view["slow_gates"]] == [name]
    assert f"gates.{name}.timeout_min" in metrics_table(view)


# --- `_pr_link` on an Azure Repos repository (issue-157) --------------------------------------------------------------

AZURE_PR_FORMS = [
    "https://dev.azure.com/contoso/Fabrikam/_git/repo/pullrequest/12",
    "https://contoso.visualstudio.com/Fabrikam/_git/repo/pullrequest/12",
]


def _azure_cfg(tmp_path):
    from types import SimpleNamespace

    from agentflow import integrations

    return SimpleNamespace(
        switches=integrations.Switches(True, True), hosts=integrations.Hosts("azure_repos", "azure_boards")
    )


def test_pr_link_azure_both_forms(tmp_path):
    from agentflow.views import _pr_link

    cfg = _azure_cfg(tmp_path)
    for url in AZURE_PR_FORMS:
        assert _pr_link({"pr_url": url}, tmp_path, cfg) == url


def test_pr_link_azure_hostile(tmp_path):
    from agentflow.views import _pr_link

    cfg = _azure_cfg(tmp_path)
    for url in [
        "https://github.com/o/r/pull/12",
        "https://evil.example.com/contoso/Fabrikam/_git/repo/pullrequest/12",
        "https://dev.azure.com/contoso/../_git/repo/pullrequest/12",
        "https://dev.azure.com/contoso/Fabrikam/_git/re%2Fpo/pullrequest/12",
        "https://dev.azure.com/contoso/Fabrikam/_git/repo/pullrequest/12/x",
        "javascript:alert(1)//_git/repo/pullrequest/12",
    ]:
        assert _pr_link({"pr_url": url}, tmp_path, cfg) is None, url


def test_a_row_pid_is_judged_by_the_platform_seam_and_a_bad_one_never_reaches_it(monkeypatch):
    asked = []

    def gone(pid):
        asked.append(pid)
        return False

    monkeypatch.setattr(platform_compat, "pid_alive", gone)
    assert _alive(4242) is False
    assert [_alive(0), _alive(-5), _alive(True), _alive("7")] == [False, False, False, False]
    assert _alive(None) is True
    assert asked == [4242]
