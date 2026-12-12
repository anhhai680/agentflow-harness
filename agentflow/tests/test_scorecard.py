"""The scorecard: signals of the finished runs against a frozen per-machine baseline, with conformance as the SLO."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from agentflow import scorecard
from agentflow.safeio import SymlinkRefused
from agentflow.state import runs_root

NOW = datetime(2026, 11, 10, 12, 0, tzinfo=UTC)


def _run(run_id: str, lane: str, ended: str) -> SimpleNamespace:
    events = [{"seq": 1, "ts": ended, "type": "run_finished", "by": "runner"}]
    return SimpleNamespace(id=run_id, state={"pipeline": lane}, events=SimpleNamespace(read=lambda: events))


class _FakeRuns(dict):
    """`{id: (lane, ended, signals)}`; `full_suite` lists the `full_suite` each `run_row` call received."""

    def __init__(self) -> None:
        super().__init__()
        self.full_suite: list = []


@pytest.fixture
def fake_runs(monkeypatch):
    """Finished runs and their signals are synthetic: `runs` is `{id: (lane, ended, signals)}`."""
    table = _FakeRuns()

    def finished(_repo, since):
        out = [_run(rid, lane, ended) for rid, (lane, ended, _s) in sorted(table.items())]
        return [r for r in out if since is None or datetime.fromisoformat(r.events.read()[0]["ts"]) > since]

    monkeypatch.setattr(scorecard, "finished_runs", finished)

    def row(run, now, **kw):
        table.full_suite.append(kw.get("full_suite"))
        return dict(table[run.id][2])

    monkeypatch.setattr(scorecard, "run_row", row)
    return table


def _baseline_runs(table: dict) -> None:
    table["r1"] = ("feature", "2026-11-01T10:00:00+00:00", {"gate_first_pass:lint": 0.5, "cost_usd": 2.0})
    table["r2"] = ("feature", "2026-11-02T10:00:00+00:00", {"gate_first_pass:lint": 0.5, "cost_usd": 4.0})


def test_freeze_then_refuse_then_replace(tmp_git, fake_runs):
    _baseline_runs(fake_runs)
    data = scorecard.freeze(tmp_git, None, None, None, False, NOW)
    path = runs_root(tmp_git) / scorecard.BASELINE
    lane = data["lanes"]["feature"]
    assert path.is_file() and json.loads(path.read_text(encoding="utf-8")) == data
    assert lane["runs"] == ["r1", "r2"] and lane["engine"]
    assert lane["from"] == "2026-11-01T10:00:00+00:00" and lane["to"] == "2026-11-02T10:00:00+00:00"
    assert lane["signals"]["cost_usd"] == {"runs": 2, "mean": 3.0}
    assert scorecard.load_baseline(tmp_git) == data
    with pytest.raises(FileExistsError):
        scorecard.freeze(tmp_git, None, None, None, False, NOW)
    fake_runs["r3"] = ("feature", "2026-11-03T10:00:00+00:00", {"cost_usd": 9.0})
    again = scorecard.freeze(tmp_git, None, None, None, True, NOW)
    assert again["lanes"]["feature"]["runs"] == ["r1", "r2", "r3"]


def test_compare_marks_direction_and_slo(tmp_git, fake_runs):
    _baseline_runs(fake_runs)
    scorecard.freeze(tmp_git, None, None, None, False, NOW)
    fake_runs["r3"] = ("feature", "2026-11-05T10:00:00+00:00",
                       {"gate_first_pass:lint": 1.0, "cost_usd": 5.0, "conformance_missing": 2})
    fake_runs["r4"] = ("bug", "2026-11-06T10:00:00+00:00", {"cost_usd": 1.0})
    view = scorecard.scorecard_view(tmp_git, None, None, None, NOW)
    assert view["baseline"] is True and list(view["lanes"]) == ["feature", "bug"]
    rows = view["lanes"]["feature"]
    by = {r["signal"]: r for r in rows}
    assert rows[0]["signal"] == "conformance_missing" and rows[0]["slo"] is True
    assert not any(r["slo"] for r in rows[1:])
    assert (by["gate_first_pass:lint"]["verdict"], by["gate_first_pass:lint"]["delta"]) == ("better", 0.5)
    assert (by["cost_usd"]["verdict"], by["cost_usd"]["baseline"], by["cost_usd"]["current"]) == ("worse", 3.0, 5.0)
    assert (by["cost_usd"]["baseline_n"], by["cost_usd"]["current_n"]) == (2, 1)
    assert by["conformance_missing"]["baseline"] is None and by["conformance_missing"]["delta"] is None
    # the baseline's own runs are not "current": only runs that ended after its `to` count
    assert by["cost_usd"]["current_n"] == 1
    table = scorecard.scorecard_table(view)
    assert "conformance_missing" in table and "worse" in table and "better" in table
    # a lane with no baseline entry still shows its current runs, with no "before" and the same SLO rule
    fake_runs["r4"] = ("bug", "2026-11-06T10:00:00+00:00", {"cost_usd": 1.0, "conformance_missing": 1})
    bug = scorecard.scorecard_view(tmp_git, None, None, None, NOW)["lanes"]["bug"]
    assert bug[0]["signal"] == "conformance_missing" and bug[0]["slo"] is True and bug[0]["baseline"] is None
    assert (bug[0]["baseline_n"], bug[0]["delta"], bug[0]["verdict"], bug[0]["current"]) == (0, None, "same", 1.0)
    assert bug[1]["signal"] == "cost_usd" and bug[1]["slo"] is False and bug[1]["current_n"] == 1
    assert "bug" in scorecard.scorecard_table(scorecard.scorecard_view(tmp_git, None, None, None, NOW))
    only = scorecard.scorecard_view(tmp_git, "feature", None, None, NOW)
    assert list(only["lanes"]) == ["feature"]
    assert list(scorecard.scorecard_view(tmp_git, "bug", None, None, NOW)["lanes"]) == ["bug"]


def test_a_drop_in_a_higher_is_better_family_reads_worse(tmp_git, fake_runs):
    _baseline_runs(fake_runs)
    scorecard.freeze(tmp_git, None, None, None, False, NOW)
    fake_runs["r3"] = ("feature", "2026-11-05T10:00:00+00:00", {"gate_first_pass:lint": 0.25})
    rows = scorecard.scorecard_view(tmp_git, None, None, None, NOW)["lanes"]["feature"]
    row = next(r for r in rows if r["signal"] == "gate_first_pass:lint")
    assert (row["signal"], row["delta"], row["verdict"], row["slo"]) == ("gate_first_pass:lint", -0.25, "worse", False)


def test_scorecard_without_baseline_says_how_to_freeze(tmp_git, fake_runs):
    view = scorecard.scorecard_view(tmp_git, None, None, None, NOW)
    assert view == {"baseline": False, "lanes": {}}
    assert scorecard.scorecard_table(view) == "No baseline yet: run `agentflow scorecard --freeze` first."
    assert scorecard.load_baseline(tmp_git) is None


def test_freeze_refuses_a_symlinked_baseline(tmp_git, fake_runs):
    _baseline_runs(fake_runs)
    outside = tmp_git.parent / "outside.json"
    outside.write_text("untouched", encoding="utf-8")
    path = runs_root(tmp_git) / scorecard.BASELINE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(outside)
    with pytest.raises(SymlinkRefused):
        scorecard.freeze(tmp_git, None, None, None, True, NOW)
    assert outside.read_text(encoding="utf-8") == "untouched" and path.is_symlink()
    with pytest.raises(SymlinkRefused):
        scorecard.load_baseline(tmp_git)


def test_cli_scorecard_json(flow_repo, capsys):
    from agentflow.flow import main

    assert main(["scorecard", "--json", "--config", str(flow_repo.cfg.path)]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["baseline"] is False and isinstance(data["revert_rate"], dict)
    assert main(["scorecard", "--config", str(flow_repo.cfg.path)]) == 0
    assert capsys.readouterr().out.strip().startswith(
        "No baseline yet: run `agentflow scorecard --freeze` first.\nRevert rate (newest 100 settled merged PRs")


def test_cli_scorecard_passes_lane_not_dates(flow_repo, fake_runs, capsys, monkeypatch):
    from agentflow import reverts_run
    from agentflow.flow import main

    _baseline_runs(fake_runs)
    seen: list = []

    def rates(_repo, _cfg, _now, lanes=None):
        seen.append(lanes)
        return {}

    monkeypatch.setattr(reverts_run, "rates", rates)
    cfg = ["--config", str(flow_repo.cfg.path)]
    assert main(["scorecard", "--lane", "bug", "--from", "2026-01-01", *cfg]) == 0
    assert main(["scorecard", *cfg]) == 0
    assert main(["scorecard", "--freeze", *cfg]) == 0
    capsys.readouterr()
    assert seen == [["bug"], None]


def _rate(lane="bug", *, listed=True, all_=(25, 21, 1, 4), auto=(5, 5, 0, 0), verdict="eligible", unknown=""):
    from agentflow import reverts

    def counts(m, s, r, p):
        return reverts.Counts(m, s, r, p, r / s if s else None)

    return reverts.Rate(lane, listed, counts(*all_), counts(*auto), verdict, unknown, 0.05, 20, 100)


def test_view_without_revert_rate_is_unchanged(tmp_git, fake_runs):
    assert "revert_rate" not in scorecard.scorecard_view(tmp_git, None, None, None, NOW)
    assert scorecard.scorecard_table({"baseline": False, "lanes": {}}) == scorecard.NO_BASELINE
    _baseline_runs(fake_runs)
    scorecard.freeze(tmp_git, None, None, None, False, NOW)
    view = scorecard.scorecard_view(tmp_git, None, None, None, NOW)
    assert "revert_rate" not in view
    text = scorecard.scorecard_table(view)
    assert text.startswith("feature\n") and "Revert rate" not in text


HEADER = "Revert rate (newest 100 settled merged PRs, reverts within 30 days; a listed lane needs 20 settled at most 5.0%)"


def test_revert_rate_section_with_and_without_baseline(tmp_git, fake_runs):
    from agentflow import reverts

    r = _rate()
    view = scorecard.scorecard_view(tmp_git, None, None, None, NOW, revert_rate={"bug": r})
    assert view == {"baseline": False, "lanes": {}, "revert_rate": {"bug": reverts.as_json(r)}}
    text = scorecard.scorecard_table(view)
    lines = text.splitlines()
    assert lines[0] == scorecard.NO_BASELINE and lines[1] == HEADER
    assert lines[2].split() == ["lane", "listed", "merged", "settled", "reverted", "pending", "rate", "auto-merged",
                                "verdict"]
    assert lines[3].split(None, 7)[:7] == ["bug", "yes", "25", "21", "1", "4", "4.8%"]
    assert lines[3].endswith("0 of 5 settled (0.0%)  eligible") and len(lines) == 4
    assert lines[2].startswith("  lane  ") and lines[3].startswith("  bug   ")
    _baseline_runs(fake_runs)
    scorecard.freeze(tmp_git, None, None, None, False, NOW)
    view = scorecard.scorecard_view(tmp_git, None, None, None, NOW, revert_rate={"bug": r})
    assert view["baseline"] is True and view["revert_rate"]["bug"] == reverts.as_json(r)
    text = scorecard.scorecard_table(view)
    assert text.index("gate_first_pass:lint") < text.index(HEADER) and "bug" in text.split(HEADER)[1]


def test_revert_rate_section_follows_the_ramp(tmp_git, fake_runs, monkeypatch):
    from agentflow import approval_ramp

    _baseline_runs(fake_runs)
    scorecard.freeze(tmp_git, None, None, None, False, NOW)
    rows = [{"lane": "feature", "phase": "plan", "profile": "XS", "mode": "observe", "human": 5, "agreeing": 5,
             "auto": 0, "regressions": 0, "eligible": True, "why": "w"}]
    monkeypatch.setattr(approval_ramp, "ramp_view", lambda repo, cfg, now: rows)
    view = scorecard.scorecard_view(tmp_git, None, None, None, NOW, cfg=object(), revert_rate={"bug": _rate()})
    text = scorecard.scorecard_table(view)
    assert text.index("Approval ramp") < text.index(HEADER)


def test_revert_rate_section_unknown_and_empty(tmp_git, fake_runs):
    cut = _rate("feature", listed=False, all_=(0, 0, 0, 0), auto=(0, 0, 0, 0), verdict="unknown", unknown="cut")
    text = scorecard.scorecard_table(scorecard.scorecard_view(tmp_git, None, None, None, NOW,
                                                              revert_rate={"feature": cut}))
    row = text.splitlines()[3]
    assert row.split()[:7] == ["feature", "no", "0", "0", "0", "0", "-"] and row.endswith("unknown (cut)")
    empty = scorecard.scorecard_table(scorecard.scorecard_view(tmp_git, None, None, None, NOW, revert_rate={}))
    assert empty.splitlines()[1:] == [HEADER, "  (no merged PRs)"]


def test_revert_rate_lane_filter(tmp_git, fake_runs):
    view = scorecard.scorecard_view(tmp_git, "bug", None, None, NOW,
                                    revert_rate={"bug": _rate("bug"), "feature": _rate("feature")})
    assert list(view["revert_rate"]) == ["bug"]


def test_scorecard_json_carries_only_the_c1_fields(tmp_git, fake_runs):
    view = scorecard.scorecard_view(tmp_git, None, None, None, NOW,
                                    revert_rate={"feature": _rate("feature"), "bug": _rate("bug")})
    assert list(view["revert_rate"]) == ["bug", "feature"]
    for value in view["revert_rate"].values():
        assert set(value) == {"lane", "listed", "merged", "settled", "reverted", "pending", "rate", "auto_merged",
                              "verdict", "unknown", "bar", "minimum", "horizon", "window_days"}


def test_cli_freeze_refuses_a_second_freeze_without_replace(flow_repo, fake_runs, capsys):
    from agentflow.flow import main

    _baseline_runs(fake_runs)
    cfg = ["--config", str(flow_repo.cfg.path)]
    path = runs_root(flow_repo.root) / scorecard.BASELINE
    assert main(["scorecard", "--freeze", *cfg]) == 0 and path.is_file()
    verify = tuple(flow_repo.cfg.gate_sets["verify"])
    assert verify and fake_runs.full_suite and set(fake_runs.full_suite) == {verify}
    capsys.readouterr()
    before = path.read_bytes()
    fake_runs["r3"] = ("feature", "2026-11-03T10:00:00+00:00", {"cost_usd": 9.0})
    assert main(["scorecard", "--freeze", *cfg]) != 0
    message = capsys.readouterr().out.strip()
    assert message.startswith("error:") and "--replace" in message and "\n" not in message
    assert path.read_bytes() == before
    assert main(["scorecard", "--freeze", "--replace", *cfg]) == 0
    assert "r3" in path.read_text(encoding="utf-8")


def test_run_row_carries_the_throughput_signals(flow_repo):
    verify = tuple(flow_repo.cfg.gate_sets["verify"])
    run = flow_repo.new_run()
    run.emit("phase_started", phase="verify")
    for gate in verify:
        run.emit("gate_result", key="verify/verify", gate=gate, passed=True, skipped=False, duration_s=1.0)
    run.emit("pr_marked_ready", url="u", key="ship/ci")
    time.sleep(0.2)  # a run of no wall time has no `human_blocked_share`
    run.emit("run_finished")
    row = scorecard.run_row(run, datetime.now(UTC), full_suite=verify)
    assert row["full_suite_runs"] == 1 and row["lead_time_h"] >= 0 and "human_blocked_share" in row


def test_informed_approval_reaches_the_scorecard_row(flow_repo):
    spec = {"path": "s.md", "sha": "a" * 40}
    run = flow_repo.new_run()
    run.emit("phase_started", phase="define")
    run.emit("phase_approval_raised", phase="define", round=0, summary="s")
    run.emit("phase_approved", phase="define", by="dashboard", produced=[spec], viewed=[spec])
    run.emit("run_finished")
    assert scorecard.run_row(run, datetime.now(UTC))["informed_approval:define"] == 1.0


def test_the_scorecard_prints_the_approval_ramp(tmp_git, fake_runs, monkeypatch):
    from agentflow import approval_ramp

    _baseline_runs(fake_runs)
    scorecard.freeze(tmp_git, None, None, None, False, NOW)
    rows = [{"lane": "feature", "phase": "define", "profile": "S", "mode": "auto", "human": 4, "agreeing": 3,
             "auto": 1, "regressions": 0, "eligible": False, "why": "3 of 5 agreeing human decisions"},
            {"lane": "feature", "phase": "plan", "profile": "XS", "mode": "observe", "human": 5, "agreeing": 5,
             "auto": 0, "regressions": 0, "eligible": True, "why": "5 of 5 agreeing human decisions"}]
    seen = []

    def ramp_view(repo, cfg, now):
        seen.append(cfg)
        return rows

    monkeypatch.setattr(approval_ramp, "ramp_view", ramp_view)
    cfg = object()
    view = scorecard.scorecard_view(tmp_git, None, None, None, NOW, cfg=cfg)
    assert view["ramp"] == rows and seen == [cfg]
    text = scorecard.scorecard_table(view)
    assert "Approval ramp" in text and text.index("Approval ramp") > text.index("gate_first_pass:lint")
    lines = text.splitlines()
    head = next(i for i, line in enumerate(lines) if "Approval ramp" in line)
    assert lines[head + 1].split() == ["lane", "phase", "profile", "mode", "human", "agreeing", "auto",
                                       "regressions", "eligible"]
    assert lines[head + 2].split() == ["feature", "define", "S", "auto", "4", "3", "1", "0", "no"]
    assert "3 of 5 agreeing human decisions" in lines[head + 3] and lines[head + 3].startswith(" ")
    assert lines[head + 4].split() == ["feature", "plan", "XS", "observe", "5", "5", "0", "0", "yes"]
    assert len(lines) == head + 5  # an eligible row has no `why` line


def test_the_scorecard_has_no_ramp_without_a_cfg_or_rows(tmp_git, fake_runs, monkeypatch):
    from agentflow import approval_ramp

    _baseline_runs(fake_runs)
    scorecard.freeze(tmp_git, None, None, None, False, NOW)
    assert "ramp" not in scorecard.scorecard_view(tmp_git, None, None, None, NOW)
    monkeypatch.setattr(approval_ramp, "ramp_view", lambda repo, cfg, now: [])
    view = scorecard.scorecard_view(tmp_git, None, None, None, NOW, cfg=object())
    assert "Approval ramp" not in scorecard.scorecard_table(view)


def test_scorecard_compares_the_graph_families(tmp_git, fake_runs):
    fake_runs["r1"] = ("feature", "2026-11-01T10:00:00+00:00",
                       {"turns_to_first_edit:build": 8.0, "context_tokens:plan": 400.0, "questions_to_human": 4})
    fake_runs["r2"] = ("feature", "2026-11-02T10:00:00+00:00",
                       {"turns_to_first_edit:build": 6.0, "context_tokens:plan": 600.0, "questions_to_human": 2})
    scorecard.freeze(tmp_git, None, None, None, False, NOW)
    fake_runs["r3"] = ("feature", "2026-11-05T10:00:00+00:00",
                       {"turns_to_first_edit:build": 3.0, "context_tokens:plan": 800.0, "questions_to_human": 3})
    rows = scorecard.scorecard_view(tmp_git, None, None, None, NOW)["lanes"]["feature"]
    by = {r["signal"]: r for r in rows}
    assert (by["turns_to_first_edit:build"]["baseline"], by["turns_to_first_edit:build"]["current"]) == (7.0, 3.0)
    assert by["turns_to_first_edit:build"]["verdict"] == "better"
    assert (by["context_tokens:plan"]["delta"], by["context_tokens:plan"]["verdict"]) == (300.0, "worse")
    assert (by["questions_to_human"]["delta"], by["questions_to_human"]["verdict"]) == (0.0, "same")
    assert all(not r["slo"] for r in rows)
    table = scorecard.scorecard_table({"baseline": True, "lanes": {"feature": rows}})
    assert "turns_to_first_edit:build" in table and "questions_to_human" in table


def test_run_row_carries_the_graph_signals(flow_repo):
    run = flow_repo.new_run()
    run.emit("phase_started", phase="build")
    run.emit("agent_started", agent="claude", pid=1, model="m", effort="low", step="build/impl", session_id=None,
             sizing=False, phase="build", role="implement")
    run.emit("context_injected", key="build/impl", ids=["a"], commit="c", digest="d", tokens=120)
    run.emit("agent_exited", key="build/impl", session_id="s1", exit_code=0, cost=0.0, usage={"first_edit_turn": 3})
    run.emit("hitl_answered", by="alice", key="build/ask", answers={"Q1": "A", "Q2": "B"})
    run.emit("run_finished")
    row = scorecard.run_row(run, datetime.now(UTC))
    assert (row["turns_to_first_edit:build"], row["context_tokens:build"], row["questions_to_human"]) == (3, 120, 2)


def test_scorecard_shows_precedent_agreement(tmp_git, fake_runs):
    fake_runs["r1"] = ("feature", "2026-11-01T10:00:00+00:00", {"precedent_agreement": 0.5})
    scorecard.freeze(tmp_git, None, None, None, False, NOW)
    fake_runs["r2"] = ("feature", "2026-11-05T10:00:00+00:00", {"precedent_agreement": 1.0})
    rows = scorecard.scorecard_view(tmp_git, None, None, None, NOW)["lanes"]["feature"]
    by = {r["signal"]: r for r in rows}
    assert (by["precedent_agreement"]["baseline"], by["precedent_agreement"]["current"]) == (0.5, 1.0)
    assert by["precedent_agreement"]["verdict"] == "better"


def test_precedents_applied_signal_compared(tmp_git, fake_runs):
    fake_runs["r1"] = ("feature", "2026-11-01T10:00:00+00:00", {"precedents_applied": 1})
    scorecard.freeze(tmp_git, None, None, None, False, NOW)
    fake_runs["r2"] = ("feature", "2026-11-05T10:00:00+00:00", {"precedents_applied": 3})
    rows = scorecard.scorecard_view(tmp_git, None, None, None, NOW)["lanes"]["feature"]
    by = {r["signal"]: r for r in rows}
    assert (by["precedents_applied"]["baseline"], by["precedents_applied"]["current"]) == (1.0, 3.0)
    assert by["precedents_applied"]["verdict"] == "better"
    assert "precedents_applied" in scorecard.scorecard_table({"baseline": True, "lanes": {"feature": rows}})
