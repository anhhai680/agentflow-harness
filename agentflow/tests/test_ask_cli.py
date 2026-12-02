"""`agentflow ask`: the ask record is an engine pipeline that nothing lists, counts or resumes."""
from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from agentflow import graph_runs, hitl, lessons, module_queue, scorecard, state, views
from agentflow.config import ASK_PIPELINE, load_config, validate
from agentflow.flow import main
from agentflow.retro import _finished
from agentflow.state import Run, find_run, list_runs

# --------------------------------------------------------------------------- record


def ask_record(flow_repo, *, finished: bool = True) -> Run:
    run = Run.create(flow_repo.cfg, flow_repo.root, ASK_PIPELINE, {}, engine_pipeline=True)
    run.emit("phase_started", phase=ASK_PIPELINE)
    if finished:
        run.emit("run_finished", by="runner")
    return run


def test_validate_refuses_a_lane_named_ask(tmp_cfg):
    def as_lane(data):
        data["lanes"] = [*data["lanes"], "ask"]

    def as_phase(data):
        data["phases"]["ask"] = {"needs_approval": False, "steps": [{"id": "x", "type": "gate", "gates": ["ok"]}]}
        data.setdefault("gates", {})["ok"] = {"run": "true"}

    for patch, path in ((as_lane, "lanes[4]"), (as_phase, "phases.ask")):
        file = tmp_cfg(patch)
        found = [i for i in validate(load_config(file), file.parent.parent) if i.level == "error" and i.path == path]
        assert found and "ask" in found[0].message, path


def test_an_ask_record_is_not_listed(flow_repo):
    run = ask_record(flow_repo)
    assert run.id not in [r.id for r in list_runs(flow_repo.root)]
    assert run.id in [r.id for r in list_runs(flow_repo.root, asks=True)]
    assert find_run(flow_repo.root, run.id).id == run.id
    assert ASK_PIPELINE in state.ENGINE_PIPELINES


def test_an_ask_record_is_not_on_the_board(flow_repo):
    run = ask_record(flow_repo, finished=False)  # a live one: the views that show open runs would list it
    repo, cfg = flow_repo.root, flow_repo.cfg
    seen = {
        "board": views.board(repo, cfg),
        "agents": views.agents_view(repo, cfg),
        "inbox": hitl.inbox_items(repo),
        "next": repr(module_queue.next_step(cfg, repo)),
    }
    for name, view in seen.items():
        assert run.id not in json.dumps(view, default=str), name


def test_an_ask_record_reaches_no_signal(flow_repo):
    run = ask_record(flow_repo)
    assert run.id not in [r.id for r, _events in _finished(flow_repo.root, None)]
    assert scorecard._select(flow_repo.root, None, None, None) == []
    assert lessons._run_facts(run.events.read(), datetime.now(UTC), ()) is None


def test_graph_runs_skips_an_ask_record(flow_repo):
    run = ask_record(flow_repo)
    assert graph_runs.run_graph(run.id, run.events.read(), touched=[], item_docs=[]) == ([], [], [])


@pytest.mark.parametrize("argv", [["resume", "{id}"], ["retry", "{id}"], ["answer", "{id}", "--set", "q1=A"]])
def test_an_ask_record_is_never_resumed(flow_repo, capsys, argv):
    flow_repo.install_pack()
    run = ask_record(flow_repo, finished=False)
    before = len(run.events.read())
    code = main(["-C", str(flow_repo.root), *[a.format(id=run.id) for a in argv]])
    out = capsys.readouterr().out.strip()
    assert code != 0
    assert len(out.splitlines()) == 1 and out.startswith("error:")
    assert len(run.events.read()) == before
    if argv[0] != "answer":  # an answer finds nothing waiting on a record that never waits
        assert "an ask is never resumed: run agentflow ask again" in out
