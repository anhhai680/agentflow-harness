"""Archiving a run: the lookup behind `agentflow archive`, the dashboard's route and the Board's button.

Archiving can't be undone, so the lookup never guesses between two runs."""

from __future__ import annotations

import json

import pytest

import test_accept_cli
from agentflow.flow import main
from agentflow.run_control import archive, cancel
from agentflow.state import Run
from test_accept import blocked
from test_accept_event import hand
from test_dashboard_js import FAKE_EL, js, js_async

server = test_accept_cli.server  # the fixture: a dashboard that records each runner it would start
PARAMS = {"module": "demo"}


def made(flow_repo, params: dict | None = None, *, end: str | None = "cancelled") -> Run:
    """A run of the feature lane that ended as `end`; with `end=None` it is still live."""
    run = Run.create(flow_repo.cfg, flow_repo.root, "feature", params or PARAMS)
    if end == "cancelled":
        cancel(run, by="me")
    elif end == "failed":
        run.emit("run_failed", reason="it broke")
    elif end == "done":
        run.emit("run_finished")
    return run


def archived(flow_repo, run: Run) -> bool:
    return bool(Run.load(flow_repo.root, run.id).state["archived"])


# --------------------------------------------------------------------------- `agentflow archive <text>`


def test_the_title_picks_the_only_run_that_can_still_be_archived(flow_repo):
    old = made(flow_repo)
    archive(old, by="me")
    wanted = made(flow_repo)
    assert main(["archive", "demo"]) == 0
    assert archived(flow_repo, wanted)


def test_a_title_that_is_not_in_the_run_id_finds_its_run(flow_repo):
    run = made(flow_repo, {"module": "graph-k4", "slug": "precedents and more"})
    assert "graph-k4" not in run.id
    assert main(["archive", "graph-k4"]) == 0
    assert archived(flow_repo, run)


def test_a_title_never_archives_another_run_whose_id_contains_it(flow_repo):
    titled = made(flow_repo, {"module": "graph-k4", "slug": "precedents and more"})
    other = made(flow_repo, {"module": "graph-k4b"})
    assert "graph-k4" in other.id
    assert main(["archive", "graph-k4"]) == 0
    assert archived(flow_repo, titled) and not archived(flow_repo, other)


def test_an_archived_title_does_not_fall_through_to_a_part_of_an_id(flow_repo, capsys):
    titled = made(flow_repo, {"module": "graph-k4", "slug": "precedents and more"})
    archive(titled, by="me")
    other = made(flow_repo, {"module": "graph-k4b"})
    assert main(["archive", "graph-k4"]) == 1
    assert "already archived" in capsys.readouterr().out
    assert not archived(flow_repo, other)


def test_several_finished_runs_of_one_title_are_listed_and_none_is_archived(flow_repo, capsys):
    first = made(flow_repo)
    second = made(flow_repo, end="failed")
    live = made(flow_repo, end=None)
    assert main(["archive", "demo"]) == 1
    out = capsys.readouterr().out
    assert f"{first.id} (cancelled)" in out and f"{second.id} (failed)" in out
    assert live.id not in out
    assert not archived(flow_repo, first) and not archived(flow_repo, second)


def test_a_title_with_no_run_left_to_archive_lists_each_with_its_status(flow_repo, capsys):
    old = made(flow_repo)
    archive(old, by="me")
    live = made(flow_repo, end=None)
    assert main(["archive", "demo"]) == 1
    out = capsys.readouterr().out
    assert f"{old.id} (cancelled, archived)" in out and live.id in out
    assert not archived(flow_repo, live)


def test_a_full_id_and_a_unique_part_of_an_id_still_work(flow_repo):
    first = made(flow_repo)
    second = made(flow_repo, {"module": "widgets"})
    assert main(["archive", first.id]) == 0
    assert main(["archive", "widg"]) == 0
    assert archived(flow_repo, first) and archived(flow_repo, second)


@pytest.mark.parametrize("text", ["", "   "])
def test_an_empty_text_is_refused_even_with_only_one_run(flow_repo, text):
    run = made(flow_repo)
    assert main(["archive", text]) == 1
    assert not archived(flow_repo, run)


# --------------------------------------------------------------------------- the dashboard


def test_the_dashboard_archives_a_cancelled_run(flow_repo, server):
    run = made(flow_repo)
    status, _, _ = server.post(f"/api/runs/{run.id}/archive")
    assert status == 200 and archived(flow_repo, run)
    assert server.spawned == []


def test_the_dashboard_answers_409_for_a_live_run(flow_repo, server):
    run = made(flow_repo, end=None)
    status, _, raw = server.post(f"/api/runs/{run.id}/archive")
    assert status == 409 and "only a finished run can be archived" in json.loads(raw)["error"]
    assert not archived(flow_repo, run)


def test_the_dashboard_archives_a_run_that_holds_unaccepted_commits(flow_repo, server):
    run = blocked(flow_repo)
    hand(flow_repo.root, {"fix.txt": "by hand\n"})
    cancel(run, by="me")
    status, _, _ = server.post(f"/api/runs/{run.id}/archive")
    assert status == 200 and archived(flow_repo, run)


# --------------------------------------------------------------------------- the Board's button


DRAW = (FAKE_EL + "ui = {}; money = limits = arrow = ago = dur = () => ''; goRun = openPeek = () => {};"
        " confirm = () => true;")
CARD = {"run_id": "r1", "module": "m", "status": "cancelled", "column": "plan", "badge": "cancelled", "gates": [],
        "strip": [], "agent": None, "agents": [], "time_in_phase_s": 1, "wall_s": 1}


def buttons(node) -> list[str]:
    if not isinstance(node, dict):
        return []
    own = [node["p"].get("text")] if node["tag"] == "button" else []
    return own + [text for child in node["c"] for text in buttons(child)]


@pytest.mark.parametrize(("status", "column", "shown"), [
    ("cancelled", "plan", True),
    ("cancelled", "Done", False),  # archived already
    ("failed", "plan", False),
    ("done", "plan", False),  # stopped early
    ("done", "Done", False),
    ("running", "plan", False),
    ("paused", "plan", False),
])
def test_only_a_cancelled_card_outside_done_has_an_archive_button(status, column, shown):
    node = js(["board.js"], DRAW + "cardNode(args)", {**CARD, "status": status, "column": column})
    assert ("Archive" in buttons(node)) is shown


def test_a_card_drawn_again_during_the_request_keeps_its_button_off():
    got = js_async(["board.js"], DRAW + """
      var done;
      act = () => new Promise((resolve) => { done = resolve; });
      entry = (key, data) => data;
      (async () => {
        const find = (n) => n.tag === "button" ? n : (n.c || []).map(find).find(Boolean);
        const click = find(cardNode(args)).p.onclick({ stopPropagation() {}, currentTarget: {} });
        const drawn = () => find(cardNode(columnEntries({}, "plan", [args])[1])).p.disabled;
        const during = drawn();
        done(true);
        await click;
        return [during, drawn()];
      })()""", CARD)
    assert got == ["disabled", None]


def test_declining_the_question_archives_nothing():
    got = js_async(["board.js"], DRAW + """
      var asked = [], sent = 0, opened = 0, stopped = 0;
      confirm = (text) => { asked.push(text); return false; };
      goRun = () => { opened += 1; };
      act = () => { sent += 1; return Promise.resolve(true); };
      entry = (key, data) => data;
      (async () => {
        const find = (n) => n.tag === "button" ? n : (n.c || []).map(find).find(Boolean);
        const target = { disabled: false };
        await find(cardNode(args)).p.onclick({ stopPropagation: () => { stopped += 1; }, currentTarget: target });
        const redrawn = find(cardNode(columnEntries({}, "plan", [args])[1])).p.disabled;
        return [asked, sent, opened, stopped, target.disabled, redrawn];
      })()""", CARD)
    assert got == [["Archive m (r1)? This can't be undone."], 0, 0, 1, False, None]


def test_the_button_sends_the_run_id_once_and_does_not_open_the_run():
    got = js_async(["board.js"], DRAW + """
      var sent = [], opened = 0, stopped = 0, done;
      goRun = () => { opened += 1; };
      act = (id, action) => { sent.push([id, action]); return new Promise((resolve) => { done = resolve; }); };
      (async () => {
        const find = (n) => n.tag === "button" ? n : (n.c || []).map(find).find(Boolean);
        const button = find(cardNode(args));
        const target = { disabled: false };
        const click = () => button.p.onclick({ stopPropagation: () => { stopped += 1; }, currentTarget: target });
        const first = click();
        const during = target.disabled;
        done(false);
        await first;
        return [sent, opened, stopped, during, target.disabled];
      })()""", CARD)
    assert got == [[["r1", "archive"]], 0, 1, True, False]
