"""precedent_lane: retrieval from the pinned snapshot, the read-only session, `precedent_found`, and both raise sites."""

from __future__ import annotations

import json
import pathlib
import re
from datetime import date, timedelta

import pytest
from test_autonomy import ASK_AT_CHECKPOINT, ASKED, PIPE, done
from test_feature_lane import BIG, IMPL, begin_build, build, needs_human, plan_text
from test_graph_lane import CODE, GRAPH, _commit, events, pinned, prompts

from agentflow import autonomy, graph_pin, graph_store, pack, precedent, precedent_lane
from agentflow.config import Phase, Step
from agentflow.hitl import answer, approve, write_answers
from agentflow.pipeline import RunOptions, advance, start
from agentflow.state import Run

KEY = "verify/verify"
SESSION = KEY + precedent.PRECEDENT_MARK
DECISIONS = {"docs/decisions.md": "# Decisions log\n\n## Decisions\n\n- widget-config-format-yaml\n"}
TEXT = "Which widget config format should the parser read?"
QUESTION = {"id": "q1", "question": TEXT, "kind": "ambiguity",
            "options": [{"key": "A", "label": "YAML", "recommended": True}, {"key": "B", "label": "TOML"}]}
OBSERVE = {"autonomy": {"precedent": "observe"}}


@pytest.fixture
def prepo(flow_repo):
    flow_repo.configure({**BIG, **GRAPH, **OBSERVE})
    _commit(flow_repo.root, {**CODE, **DECISIONS})
    return flow_repo


def _decision(flow_repo, run) -> str:
    conn = graph_store.open_read(graph_pin.snapshot_path(run), checkout=pack.checkout_root(flow_repo.root))
    try:
        hits = graph_store.search(conn, TEXT, kind="decision")
    finally:
        conn.close()
    assert hits, "the decision is indexed"
    return hits[0].node.id


def _reply(node: str | None, option: str | None, why: str = "the log decided it") -> dict:
    entry = {"question": "q1", "node": node, "option": option, "why": why}
    return {"final_text": json.dumps({"status": "done", "summary": "s", "signals": {"precedents": [entry]}})}


def look(flow_repo, run, questions=(QUESTION,), kind="needs_human", key=KEY):
    return flow_repo.executor(run).look_for_precedents(kind, key, list(questions))


def test_an_accepted_precedent_is_recorded_and_shown(prepo):
    run = pinned(prepo)
    node = _decision(prepo, run)
    prepo.script({SESSION: [_reply("c1", "A")]})
    shown = look(prepo, run)
    found = events(run, "precedent_found")
    assert len(found) == 1 and found[0]["key"] == KEY
    entry = found[0]["entries"][0]
    assert entry["verdict"] == "accepted" and entry["proposed"] == {"node": node, "option": "A"}
    assert entry["cite"].startswith("previously decided at docs/decisions.md:") and entry["quote"]
    assert shown["q1"][0].startswith("Precedent: option A, previously decided at docs/decisions.md:")
    assert events(run, "precedent_started")[0]["key"] == SESSION
    assert not events(run, "sizer_started") and not events(run, "sizer_finished")


def test_the_session_prompt_marks_candidates_as_data(prepo):
    run = pinned(prepo)
    node = _decision(prepo, run)
    prepo.script({SESSION: [_reply(None, None)]})
    look(prepo, run)
    (prompt,) = prompts(prepo, SESSION)
    assert precedent_lane.DATA_LEAD in prompt and "candidate=c1" in prompt and "Change nothing" in prompt
    assert node not in prompt  # the real node id is never given to the model
    assert events(run, "precedent_found")[0]["entries"][0]["verdict"] == "none"


def test_no_candidate_no_session(prepo):
    run = pinned(prepo)
    q = {**QUESTION, "question": "Should the queue retry on timeout?"}
    assert look(prepo, run, [q]) == {}
    assert not prompts(prepo, SESSION) and not events(run, "precedent_started")
    (found,) = events(run, "precedent_found")  # looked and found nothing: the log says so
    assert found["key"] == KEY and "error" not in found
    assert found["entries"] == [{"question": "q1", "candidates": [], "proposed": None, "verdict": "none"}]
    assert look(prepo, run, [q]) == {} and len(events(run, "precedent_found")) == 1  # a resume does not look again


def test_a_proposal_off_the_list_is_refused(prepo):
    run = pinned(prepo)
    prepo.script({SESSION: [_reply("x:decision:other.md#made-up", "A")]})
    assert look(prepo, run) == {}
    assert events(run, "precedent_found")[0]["entries"][0]["verdict"] == "refused:not_a_candidate"


def test_a_prose_decision_is_proposed_accepted_and_shown(flow_repo):
    flow_repo.configure({**BIG, **GRAPH, **OBSERVE})
    _commit(flow_repo.root, {**CODE, "docs/decisions.md": "# Decisions log\n\n## Decisions\n\n- Use YAML for the widget config\n"})
    run = pinned(flow_repo)
    node = _decision(flow_repo, run)
    assert " " in node  # the id holds the item's text, spaces and all
    flow_repo.script({SESSION: [_reply("c1", "A")]})
    shown = look(flow_repo, run)
    (prompt,) = prompts(flow_repo, SESSION)
    assert "candidate=c1" in prompt and node not in prompt
    entry = events(run, "precedent_found")[0]["entries"][0]
    assert entry["verdict"] == "accepted" and entry["candidates"] == [node] and entry["proposed"]["node"] == node
    assert shown["q1"][0].startswith("Precedent: option A, previously decided at docs/decisions.md:")


def test_a_boundary_question_gets_no_retrieval(prepo):
    run = pinned(prepo)
    assert look(prepo, run, [{**QUESTION, "kind": "boundary"}]) == {}
    assert not prompts(prepo, SESSION) and not events(run, "precedent_started")  # the question is in no prompt
    (found,) = events(run, "precedent_found")
    assert found["entries"] == [{"question": "q1", "candidates": [], "proposed": None, "verdict": "none"}]


NO_SIGNAL = {"final_text": json.dumps({"status": "done", "summary": "s"})}


@pytest.mark.parametrize("act", [{"final_text": "not json"}, {"exit": 1, "stderr": "boom"}, NO_SIGNAL],
                         ids=["not json", "non-zero exit", "no signals.precedents"])
def test_a_failed_session_is_an_error_and_todays_path(prepo, act):
    run = pinned(prepo)
    prepo.script({SESSION: [act]})
    assert look(prepo, run) == {}
    (found,) = events(run, "precedent_found")
    assert found["error"] and found["entries"][0]["verdict"] == "none" and found["entries"][0]["candidates"]
    assert not events(run, "guard_tripped") and run.refresh()["status"] != "waiting_human"


def test_an_edit_in_the_session_stops_the_run(prepo):
    run = pinned(prepo)
    prepo.script({SESSION: [{"write": {"src/widget.py": "x = 1\n"}, **_reply("c1", "A")}]})
    ex = prepo.executor(run)
    assert ex.look_for_precedents("needs_human", KEY, [QUESTION]) == precedent_lane.STOPPED
    (tripped,) = events(run, "guard_tripped")
    assert tripped["violations"][0]["kind"] == precedent.PRECEDENT_EDIT
    assert run.refresh()["waiting"]["kind"] == "guard_violation"
    assert not events(run, "precedent_found")


def test_an_edit_in_the_session_refuses_a_restart_until_the_tree_is_back(prepo):
    run = pinned(prepo)
    asks = {"result": {"status": "needs_human", "summary": "pick", "questions": [QUESTION]}}
    prepo.script({SESSION: [{"write": {"src/widget.py": "x = 1\n"}, **_reply("c1", "A")}], KEY: [asks, asks]})
    step = Step(id="verify", type="agent", skill="verification-before-completion", role="build", prompt="step.md")
    phase = Phase(name="verify", agent=None, model="sonnet", skip_if=None, steps=[step])
    assert prepo.executor(run).run_agent_step(phase, step, KEY) == "stopped"
    assert run.refresh()["waiting"]["kind"] == "guard_violation"
    assert [e["violations"][0]["kind"] for e in events(run, "guard_tripped")] == [precedent.PRECEDENT_EDIT]
    assert len(prompts(prepo, KEY)) == 1
    approve(run, KEY, by="me")
    assert prepo.executor(run).run_agent_step(phase, step, KEY) == "stopped"  # refused: src/widget.py is still edited
    tripped = events(run, "guard_tripped")
    assert len(tripped) == 2 and "reset src/widget.py first" in tripped[-1]["violations"][0]["detail"]
    assert len(prompts(prepo, KEY)) == 1 and len(prompts(prepo, SESSION)) == 1  # nothing ran

    (prepo.root / "src" / "widget.py").write_text("def parse_widget(text):\n    return text.split()\n", encoding="utf-8")
    approve(run, KEY, by="me")
    assert prepo.executor(run).run_agent_step(phase, step, KEY) == "stopped"  # the tree is back: the step runs again
    assert len(prompts(prepo, KEY)) == 2


def test_an_interrupted_session_is_compared_and_never_run_again(prepo):
    run = pinned(prepo)
    ex = prepo.executor(run)
    run.emit("precedent_started", key=SESSION, **ex._repo_state())
    assert look(prepo, run) == {}
    (found,) = events(run, "precedent_found")
    assert found["error"] == "interrupted" and not prompts(prepo, SESSION)
    assert len(events(run, "precedent_started")) == 1


def test_an_interrupted_session_that_edited_the_tree_stops_the_run(prepo):
    run = pinned(prepo)
    ex = prepo.executor(run)
    run.emit("precedent_started", key=SESSION, **ex._repo_state())
    (prepo.root / "src" / "widget.py").write_text("x = 1\n", encoding="utf-8")
    assert look(prepo, run) == precedent_lane.STOPPED
    (tripped,) = events(run, "guard_tripped")
    assert tripped["violations"][0]["kind"] == precedent.PRECEDENT_EDIT and "src/widget.py" in tripped["violations"][0]["detail"]
    assert run.refresh()["waiting"]["kind"] == "guard_violation"
    assert not events(run, "precedent_found") and not prompts(prepo, SESSION) and len(events(run, "precedent_started")) == 1


def test_resume_reuses_precedent_found(prepo):
    run = pinned(prepo)
    prepo.script({SESSION: [_reply("c1", "A")]})
    first = look(prepo, run)
    again = look(prepo, run)
    assert again == first and len(prompts(prepo, SESSION)) == 1 and len(events(run, "precedent_found")) == 1


def test_a_doc_decision_the_run_changed_is_not_a_candidate(prepo):
    run = pinned(prepo)
    ex = prepo.executor(run)
    conn = graph_store.open_read(graph_pin.snapshot_path(run), checkout=pack.checkout_root(prepo.root))
    try:
        today = date.today()
        assert ex.candidates(conn, QUESTION, [], today)
        assert ex.candidates(conn, QUESTION, ["docs/decisions.md"], today) == []
        assert ex.candidates(conn, QUESTION, None, today) == []  # unreadable changed paths drop every doc decision
    finally:
        conn.close()


def test_unreadable_changed_paths_drop_every_doc_decision(prepo, monkeypatch):
    run = pinned(prepo)

    def unreadable(worktree, sha):
        raise RuntimeError("git is gone")

    monkeypatch.setattr(precedent_lane, "changed_since", unreadable)
    assert look(prepo, run) == {}
    assert not prompts(prepo, SESSION) and not events(run, "precedent_started")
    (found,) = events(run, "precedent_found")
    assert found["entries"][0]["candidates"] == [] and "error" not in found
    assert not events(run, "graph_stale")


def test_an_unreadable_snapshot_is_graph_stale_and_todays_path(prepo):
    run = pinned(prepo)
    graph_pin.snapshot_path(run).write_bytes(b"not a database")
    assert look(prepo, run) == {}
    assert events(run, "graph_stale") and not events(run, "precedent_found") and not prompts(prepo, SESSION)


def test_resolver_reconcile_and_no_snapshot_do_not_look(prepo):
    run = pinned(prepo)
    reconcile = Step(id="reconcile", type="agent", role="plan", reconciles=True)
    prepo.cfg.phases["define"] = Phase(name="define", agent=None, model="sonnet", skip_if=None, steps=[reconcile])
    for key in (f"{KEY}/resolve-1", "define/reconcile", SESSION):
        assert look(prepo, run, key=key) == {}
    bare = prepo.new_run({"module": "demo"})
    assert look(prepo, bare) == {}
    assert look(prepo, run, [], kind="checkpoint") == {}  # a checkpoint with no questions asks nothing
    assert not events(run, "precedent_found") and not prompts(prepo, SESSION)


def test_off_writes_no_event(flow_repo):
    flow_repo.configure({**BIG, **GRAPH})
    _commit(flow_repo.root, {**CODE, **DECISIONS})
    run = pinned(flow_repo)
    before = [e["type"] for e in run.events.read()]
    assert look(flow_repo, run) == {}
    assert [e["type"] for e in run.events.read()] == before  # no event of K4's, and nothing else either
    assert not prompts(flow_repo, SESSION)


@pytest.fixture
def holding(flow_repo):
    """`prepo` with the runner allowed to take recommended answers: what observe mode must keep from a human."""
    flow_repo.configure({**BIG, **GRAPH, "autonomy": {"precedent": "observe", "answer_recommended": True}})
    _commit(flow_repo.root, {**CODE, **DECISIONS})
    return flow_repo


def _ask(flow_repo, run, reply: dict) -> None:
    flow_repo.script({SESSION: [reply],
                      KEY: [{"result": {"status": "needs_human", "summary": "pick", "questions": [QUESTION]}}]})
    step = Step(id="verify", type="agent", skill="verification-before-completion", role="build", prompt="step.md")
    phase = Phase(name="verify", agent=None, model="sonnet", skip_if=None, steps=[step])
    assert flow_repo.executor(run).run_agent_step(phase, step, KEY) == "stopped"


def test_an_accepted_precedent_reaches_a_human_and_the_inbox(holding):
    run = pinned(holding)
    _ask(holding, run, _reply("c1", "A"))
    assert run.refresh()["waiting"]["kind"] == "needs_human"
    (raised,) = events(run, "hitl_raised")
    assert raised["notified"] is True  # `answer_recommended` would have settled it quietly: a person is told
    assert events(run, "precedent_found")[0]["entries"][0]["verdict"] == "accepted"
    inbox = run.inbox_path(KEY).read_text(encoding="utf-8").splitlines()
    at = next(i for i, line in enumerate(inbox) if line.startswith("Precedent: option A, previously decided at docs/decisions.md:"))
    assert inbox[at + 1].startswith("> ") and inbox[at + 2].startswith("Model's reason (model text, not a citation): the log")


def test_a_set_with_no_accepted_precedent_is_still_the_runners(holding):
    run = pinned(holding)
    _ask(holding, run, _reply(None, None))
    (raised,) = events(run, "hitl_raised")
    assert raised["notified"] is False and "Precedent:" not in run.inbox_path(KEY).read_text(encoding="utf-8")


ANSWERED_TODAY = (date.today() - timedelta(days=5)).strftime("%Y%m%d")
OLD_DAY = (date.today() - timedelta(days=60)).strftime("%Y%m%d")


def _finished_run(repo, run_id: str, qid: str, by: str, option: str = "B") -> None:
    earlier = Run.create(repo.cfg, repo.root, "feature", {"module": "demo"}, run_id=run_id)
    key = "plan/ask-0"
    earlier.emit("hitl_raised", kind="needs_human", key=key, phase="plan", summary="s",
                 questions=[{"id": qid, "question": f"Which {qid}?", "options": [], "evidence": [], "kind": "ambiguity"}])
    earlier.emit("hitl_answered", by=by, key=key, answers={qid: option})
    earlier.emit("run_finished")


def test_model_answers_and_old_answers_are_never_candidates(flow_repo):
    flow_repo.configure({**BIG, **GRAPH, "graph": {"enabled": True, "precedent_max_age_days": 30}, **OBSERVE})
    _commit(flow_repo.root, {**CODE, **DECISIONS})
    _finished_run(flow_repo, f"{ANSWERED_TODAY}-0900-new", "retrypolicy", "alice")
    _finished_run(flow_repo, f"{ANSWERED_TODAY}-0901-bot", "cachettl", "runner")
    _finished_run(flow_repo, f"{OLD_DAY}-0900-old", "oldtopic", "alice")
    run = pinned(flow_repo)
    ex = flow_repo.executor(run)
    conn = graph_store.open_read(graph_pin.snapshot_path(run), checkout=pack.checkout_root(flow_repo.root))
    try:
        def found(qid: str) -> list[str]:
            q = {**QUESTION, "question": qid}  # the text is the search: only the word that names this answer
            return [c.node for c in ex.candidates(conn, q, [], date.today())]

        assert [n.split("#")[0] for n in found("retrypolicy")] == [f"answer:{ANSWERED_TODAY}-0900-new"]
        assert found("cachettl") == []  # the runner's own answer is never a precedent
        assert found("oldtopic") == []  # older than `graph.precedent_max_age_days`
    finally:
        conn.close()


def test_a_run_answer_is_proposed_and_shown(flow_repo):
    flow_repo.configure({**BIG, **GRAPH, **OBSERVE})
    _commit(flow_repo.root, {**CODE, **DECISIONS})
    _finished_run(flow_repo, f"{ANSWERED_TODAY}-0900-new", "retrypolicy", "alice")
    run = pinned(flow_repo)
    q = {**QUESTION, "question": "Which retrypolicy should apply?"}
    node = f"answer:{ANSWERED_TODAY}-0900-new#"
    conn = graph_store.open_read(graph_pin.snapshot_path(run), checkout=pack.checkout_root(flow_repo.root))
    try:
        (chosen,) = [c.node for c in flow_repo.executor(run).candidates(conn, q, [], date.today())]
    finally:
        conn.close()
    assert chosen.startswith(node)
    entry = {"question": "q1", "node": "c1", "option": "B", "why": "asked before"}
    flow_repo.script({SESSION: [{"final_text": json.dumps({"status": "done", "summary": "s",
                                                           "signals": {"precedents": [entry]}})}]})
    shown = look(flow_repo, run, [q])
    assert shown["q1"][0].startswith("Precedent: option B, ") and ANSWERED_TODAY in shown["q1"][0]


ASKED_SESSION = ASKED + precedent.PRECEDENT_MARK


def _asking(flow_repo, option: str | None, mode: dict = OBSERVE) -> Run:
    """A run whose `define` asks QUESTION in questions.md and waits at an `answered_file` checkpoint, with a snapshot;
    the precedent session proposes the doc decision with `option` (or nothing)."""
    flow_repo.configure({**PIPE, **ASK_AT_CHECKPOINT, **GRAPH, **mode}, autopilot=True)
    _commit(flow_repo.root, {**CODE, **DECISIONS})
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions(to_phase="define"))
    assert run.state["graph"]["path"]
    reply = _reply("c1", option) if option else _reply(None, None)
    flow_repo.script({"define/ask": [done("asked", questions=[QUESTION])], ASKED_SESSION: [reply]})
    return run


def test_the_checkpoint_raise_site_shows_the_precedent_and_keeps_the_question_from_the_runner(flow_repo):
    run = _asking(flow_repo, "A")
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"  # `answer_recommended` would have taken A
    assert run.state["waiting"]["key"] == ASKED and run.state["waiting"]["kind"] == "checkpoint"
    assert not flow_repo.events(run, "hitl_answered")
    (found,) = flow_repo.events(run, "precedent_found")
    assert found["key"] == ASKED and found["entries"][0]["verdict"] == "accepted"
    (raised,) = flow_repo.events(run, "hitl_raised")
    assert raised["notified"] is True
    assert "Precedent: option A, previously decided at docs/decisions.md:" in run.inbox_path(ASKED).read_text(encoding="utf-8")


def test_the_checkpoint_raise_site_with_no_precedent_is_todays_path(flow_repo):
    run = _asking(flow_repo, None)
    assert advance(run, flow_repo.cfg, RunOptions()) == "awaiting_approval"  # the runner took the recommended answer
    assert [e["by"] for e in flow_repo.events(run, "hitl_answered")] == ["runner"]
    assert flow_repo.events(run, "precedent_found")[0]["entries"][0]["verdict"] == "none"


def test_answered_file_checkpoint_skips_agreement_after_precedent(flow_repo):
    run = _asking(flow_repo, "A")
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    assert answer(run, ASKED, {"q1": "A"}, by="precedent", precedents=["q1"]) is True
    assert advance(run, flow_repo.cfg, RunOptions()) == "awaiting_approval"
    assert flow_repo.events(run, "checkpoint_cleared")
    assert not flow_repo.events(run, "precedent_agreed")


# --- K5, auto: the runner answers a set from its accepted precedents ---

AUTO = {"autonomy": {"precedent": "auto", "answer_recommended": True}}
AUTO_STRICT = {"autonomy": {"precedent": "auto", "answer_recommended": False}}
WHY = "ZZ-model-says-so"
OTHER = {"id": "q2", "question": "Zebra quokka eviction wording?", "kind": "spec_gap",
         "options": [{"key": "A", "label": "x", "recommended": True}, {"key": "B", "label": "y"}]}
BOUNDARY = {**OTHER, "kind": "boundary"}


@pytest.fixture
def sink(monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr("agentflow.hitl.notify", lambda cfg, title, message, run=None: seen.append(message))
    return seen


def _auto(flow_repo, mode: dict = AUTO) -> Run:
    flow_repo.configure({**BIG, **GRAPH, **mode})
    _commit(flow_repo.root, {**CODE, **DECISIONS})
    return pinned(flow_repo)


def _raise(flow_repo, run, reply: dict, questions=(QUESTION,)) -> None:
    flow_repo.script({SESSION: [reply],
                      KEY: [{"result": {"status": "needs_human", "summary": "pick", "questions": list(questions)}}]})
    step = Step(id="verify", type="agent", skill="verification-before-completion", role="build", prompt="step.md")
    phase = Phase(name="verify", agent=None, model="sonnet", skip_if=None, steps=[step])
    assert flow_repo.executor(run).run_agent_step(phase, step, KEY) == "stopped"


def _take(flow_repo, run) -> bool:
    return autonomy.Resolver(flow_repo.cfg, run, flow_repo.executor(run)).take_over()


def _found(run, option: str = "B", key: str = KEY) -> None:
    run.emit("precedent_found", key=key, entries=[{
        "question": "q1", "verdict": "accepted", "proposed": {"node": "decision:x", "option": option},
        "cite": "previously decided at docs/decisions.md:5", "quote": "widget config format yaml", "why": WHY}])


def _raised(run, key: str = KEY) -> None:
    run.emit("hitl_raised", kind="needs_human", key=key, phase="verify", summary="s", questions=[QUESTION])


def _settles(flow_repo, run) -> bool:
    return autonomy.runner_settles(flow_repo.cfg, run, "needs_human", KEY, [QUESTION])


def test_auto_answers_set_from_precedent(flow_repo, sink):
    run = _auto(flow_repo)
    _raise(flow_repo, run, _reply("c1", "B", WHY))
    (raised,) = events(run, "hitl_raised")
    assert raised["notified"] is False  # the runner takes it: nobody is told of a stop
    assert _take(flow_repo, run) is True
    types = [e["type"] for e in run.events.read()]
    assert types.index("precedent_found") < types.index("precedent_applied") < types.index("hitl_answered")
    (applied,) = events(run, "precedent_applied")
    assert (applied["key"], applied["question"], applied["option"]) == (KEY, "q1", "B")
    assert applied["cite"].startswith("previously decided at docs/decisions.md:") and applied["quote"] and applied["node"]
    (answered,) = events(run, "hitl_answered")
    assert answered["by"] == "precedent" and answered["precedents"] == ["q1"] and answered["answers"] == {"q1": "B"}
    assert not events(run, "precedent_agreed")
    inbox = run.inbox_path(KEY).read_text(encoding="utf-8")
    block = "Applied precedent: option B, previously decided at docs/decisions.md:"
    assert block in inbox and inbox.index(block) < inbox.index("Answer: B") and "Precedent: option" not in inbox
    (notice,) = sink
    assert re.fullmatch(r"took precedent answer\(s\) q1=B \(docs/decisions\.md:\d+\) in verify/verify; "
                        r"the decisions are recorded", notice)
    assert WHY not in json.dumps([applied, answered, inbox, notice])  # the model's reason is never carried over


def test_auto_full_cover_needs_no_answer_recommended(flow_repo):
    run = _auto(flow_repo, AUTO_STRICT)
    _raise(flow_repo, run, _reply("c1", "B"))
    assert events(run, "hitl_raised")[0]["notified"] is False
    assert _take(flow_repo, run) is True
    assert [e["by"] for e in events(run, "hitl_answered")] == ["precedent"]


def test_auto_mixed_set_takes_recommended_for_the_rest(flow_repo, sink):
    run = _auto(flow_repo)
    _raise(flow_repo, run, _reply("c1", "B"), [QUESTION, OTHER])
    assert _take(flow_repo, run) is True
    (answered,) = events(run, "hitl_answered")
    assert answered["answers"] == {"q1": "B", "q2": "A"} and answered["precedents"] == ["q1"]
    assert [e["question"] for e in events(run, "precedent_applied")] == ["q1"]
    assert "and the recommended answer(s) q2=A" in sink[-1]


def test_auto_boundary_question_goes_to_a_person(flow_repo):
    run = _auto(flow_repo)
    _raise(flow_repo, run, _reply("c1", "B"), [QUESTION, BOUNDARY])
    (raised,) = events(run, "hitl_raised")
    assert raised["notified"] is True
    assert _take(flow_repo, run) is False
    assert not events(run, "hitl_answered") and not events(run, "precedent_applied")
    assert "Precedent: option B, previously decided at docs/decisions.md:" in run.inbox_path(KEY).read_text(encoding="utf-8")


def test_auto_partial_cover_without_answer_recommended_goes_to_a_person(flow_repo):
    run = _auto(flow_repo, AUTO_STRICT)
    _raise(flow_repo, run, _reply("c1", "B"), [QUESTION, OTHER])
    assert events(run, "hitl_raised")[0]["notified"] is True
    assert _take(flow_repo, run) is False
    assert not events(run, "hitl_answered") and not events(run, "precedent_applied")


@pytest.mark.parametrize("reply", [_reply(None, None), _reply("c9", "B")], ids=["none", "refused"])
def test_auto_rejected_or_none_verdict_goes_to_a_person(flow_repo, reply):
    run = _auto(flow_repo, AUTO_STRICT)
    _raise(flow_repo, run, reply)
    assert events(run, "hitl_raised")[0]["notified"] is True
    assert _take(flow_repo, run) is False
    assert not events(run, "hitl_answered") and not events(run, "precedent_applied")


def test_auto_asked_again_goes_to_a_person(flow_repo):
    run = _auto(flow_repo)
    _found(run)
    _raised(run)
    assert _settles(flow_repo, run) is True  # the control: a first ask
    run.emit("hitl_answered", by="precedent", key=KEY, answers={"q1": "B"}, precedents=["q1"])
    _found(run)
    _raised(run)
    assert _settles(flow_repo, run) is False  # the same question again: taking the same option would only ask again


def test_auto_stale_found_before_reraise_is_ignored(flow_repo):
    run = _auto(flow_repo, AUTO_STRICT)
    _found(run)
    assert _settles(flow_repo, run) is True  # raised just now: `raise_hitl` has not emitted `hitl_raised` yet
    _raised(run)
    assert _settles(flow_repo, run) is True  # the raise this found belongs to
    _raised(run)  # re-raised with no new look: that found belongs to the earlier raise
    assert _settles(flow_repo, run) is False


def test_auto_option_off_the_question_is_never_applied(flow_repo):
    run = _auto(flow_repo)
    _raise(flow_repo, run, _reply(None, None))
    _found(run, option="Z")  # not a key of QUESTION
    assert _take(flow_repo, run) is True  # today's rule: the recommended answer
    assert not events(run, "precedent_applied")
    (answered,) = events(run, "hitl_answered")
    assert answered["by"] == "runner" and answered["answers"] == {"q1": "A"} and "precedents" not in answered


def test_auto_person_written_answer_wins_over_precedent(flow_repo):
    run = _asking(flow_repo, "B")  # observe: a person is asked, and writes `C` in questions.md
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    write_answers(run.questions_path(), {"q1": "C"})
    flow_repo.cfg.autonomy.update(AUTO["autonomy"])  # the pack is switched to auto, and the run goes on
    assert _take(flow_repo, run) is True
    (answered,) = flow_repo.events(run, "hitl_answered")
    assert answered["answers"] == {"q1": "C"} and answered["by"] == "runner" and "precedents" not in answered
    assert not flow_repo.events(run, "precedent_applied")


def test_auto_answered_file_checkpoint_writes_applied_block_into_questions_md(flow_repo):
    run = _asking(flow_repo, "B", AUTO)
    assert advance(run, flow_repo.cfg, RunOptions()) == "awaiting_approval"
    (answered,) = flow_repo.events(run, "hitl_answered")
    assert answered["by"] == "precedent" and answered["precedents"] == ["q1"]
    assert flow_repo.events(run, "checkpoint_cleared") and not flow_repo.events(run, "precedent_agreed")
    text = run.questions_path().read_text(encoding="utf-8")
    block = "Applied precedent: option B, previously decided at docs/decisions.md:"
    assert block in text and text.index(block) < text.index("Answer: B") and "Precedent: option" not in text


def test_observe_unchanged_by_k5(flow_repo):
    run = _auto(flow_repo, {"autonomy": {"precedent": "observe", "answer_recommended": True}})
    _raise(flow_repo, run, _reply("c1", "B"))
    assert _take(flow_repo, run) is False  # held for a person, as in K4
    assert answer(run, KEY, {"q1": "B"}, by="alice") is True
    assert not events(run, "precedent_applied")
    (answered,) = events(run, "hitl_answered")
    assert "precedents" not in answered and answered["by"] == "alice"
    assert events(run, "precedent_agreed")[0]["agreed"] is True


# --- K5: the citation in the spec ---

SPEC = "docs/specs/SPEC-demo.md"
CITED = {"write": {SPEC: "## M5\n\nCache per process. (precedent: docs/x.md:212)\n"},
         "result": {"status": "done", "summary": "recorded M5"}}
UNCITED = {"write": {SPEC: "## M5\n\nCache per process.\n"}, "result": {"status": "done", "summary": "recorded M5"}}


def _recorded_after_precedent(flow_repo, *record_replies: dict) -> tuple[Run, str]:
    """A `spec_gap` stop the runner answered from a precedent, then the record step scripted with `record_replies`."""
    flow_repo.configure(BIG)
    run = begin_build(flow_repo, plan_text(count=1))
    impl = IMPL.format(n=1)
    record = f"{impl}/record-q1"
    flow_repo.script({impl: [needs_human("spec_gap")], record: list(record_replies)})
    assert build(flow_repo, run) == ("stopped", True)
    run.emit("precedent_applied", key=impl, question="q1", node="decision:x", option="A",
             cite="previously decided at docs/x.md:212", quote="cache per process")
    assert answer(run, impl, {"q1": "A"}, by="me")
    return run, record


def test_citation_missing_gets_one_reminder_then_goes_on(flow_repo):
    run, record = _recorded_after_precedent(flow_repo, UNCITED, UNCITED)
    assert build(flow_repo, run) == ("done", True)  # the second try is let through
    (reminded,) = [e for e in flow_repo.events(run, "result_reminded") if e["key"] == record]
    assert reminded["error"].startswith("citation missing from the spec") and "docs/x.md:212" in reminded["error"]
    calls = [c for c in flow_repo.calls() if c["step"] == record]
    assert len(calls) == 2 and "docs/x.md:212" in calls[1]["argv"][-1]  # the reminder turn names it
    assert any(e["key"] == record for e in flow_repo.events(run, "step_committed"))


def test_citation_present_no_reminder(flow_repo):
    run, record = _recorded_after_precedent(flow_repo, CITED)
    assert build(flow_repo, run) == ("done", True)
    assert not [e for e in flow_repo.events(run, "result_reminded") if e["key"] == record]
    assert len([c for c in flow_repo.calls() if c["step"] == record]) == 1


def test_citation_reminder_fixed_on_the_second_turn_needs_no_more(flow_repo):
    run, record = _recorded_after_precedent(flow_repo, UNCITED, CITED)
    assert build(flow_repo, run) == ("done", True)
    assert len([e for e in flow_repo.events(run, "result_reminded") if e["key"] == record]) == 1
    assert "(precedent: docs/x.md:212)" in (flow_repo.root / SPEC).read_text(encoding="utf-8")


def test_citation_of_another_question_is_not_due_in_a_record_step(flow_repo):
    run, record = _recorded_after_precedent(flow_repo, UNCITED)
    run.emit("precedent_applied", key=IMPL.format(n=1), question="q9", node="decision:y", option="A",
             cite="previously decided at docs/y.md:7", quote="other")
    assert build(flow_repo, run) == ("done", True)
    (reminded,) = [e for e in flow_repo.events(run, "result_reminded") if e["key"] == record]
    assert "docs/x.md:212" in reminded["error"] and "docs/y.md:7" not in reminded["error"]


def test_no_applied_precedent_means_no_citation_work(flow_repo, monkeypatch):
    """A run that applied no precedent makes no git call for the citation check, even when a step edits the spec."""
    from agentflow import lanes

    def refuse(self, *args):
        raise AssertionError(f"citation check ran git: {args}")

    monkeypatch.setattr(lanes.Executor, "_spec_git", refuse)
    flow_repo.configure(BIG)
    run = begin_build(flow_repo, plan_text(count=1))
    impl = IMPL.format(n=1)
    record = f"{impl}/record-q1"
    flow_repo.script({impl: [needs_human("spec_gap")], record: [UNCITED]})
    assert build(flow_repo, run) == ("stopped", True)
    assert answer(run, impl, {"q1": "A"}, by="me")
    assert build(flow_repo, run) == ("done", True)
    assert not [e for e in flow_repo.events(run, "result_reminded") if e["key"] == record]


def test_spec_apply_prompt_has_precedent_line():
    text = (pathlib.Path(precedent_lane.__file__).parent / "prompts" / "spec_apply.md").read_text(encoding="utf-8")
    assert "from a precedent" in text and "(precedent: " in text
    record = (pathlib.Path(precedent_lane.__file__).parent / "prompts" / "record_decision.md").read_text(encoding="utf-8")
    assert "from a precedent" in record and "(precedent: …)" in record
