"""The pure rules of precedents (observe mode): candidates, the dispose verdicts and the inbox lines."""
from __future__ import annotations

import unicodedata
from datetime import date, timedelta

from agentflow import precedent
from agentflow.graph_model import Node
from agentflow.graph_store import Hit
from agentflow.precedent import Candidate, Verdict

RUN = "20261130-0912-feature-x"
TODAY = date(2026, 12, 2)


def answer_hit(run=RUN, qid="q1", trust="human", option="A: keep the default", text="Keep the default?", score=-1.0):
    node = Node(f"answer:{run}#7:{qid}", "answer", qid, f"/runs/{run}", 1, 1, trust, option, text)
    return Hit(node, score)


def decision_hit(path="docs/x.md", name="q9", line=12, trust="human", text="We keep the default.", score=-2.0):
    node = Node(f"repo:decision:{path}#{name}", "decision", name, path, line, line + 3, trust, "", text)
    return Hit(node, score)


def cand(node="n1", kind="decision", trust="human", day=None, run_id=None, present=True, score=-1.0, chose="", text="t"):
    return Candidate(node, kind, trust, "docs/x.md" if kind == "decision" else f"/runs/{run_id}", 12, text, chose,
                     run_id, day, present, score)


def question(qid="q1", kind="spec_gap", keys=("A", "B")):
    return {"id": qid, "question": "Keep it?", "kind": kind, "options": [{"key": k, "label": k} for k in keys]}


def proposal(qid="q1", node="c1", option="B", why="because"):
    return {"question": qid, "node": node, "option": option, "why": why}


def verdict(cands, prop, **kw):
    q = kw.pop("question", question())
    return precedent.dispose([q], {"q1": cands}, [prop], kw.pop("human_kinds", ("boundary",)))["q1"]


def test_run_date():
    assert precedent.run_date(RUN) == date(2026, 11, 30)
    assert precedent.run_date("not-a-run") is None
    assert precedent.run_date("20261399-0000-x") is None


def test_candidate_from_hits():
    a = precedent.candidate(answer_hit(), set())
    assert a is not None
    assert (a.kind, a.run_id, a.day, a.present) == ("answer", RUN, date(2026, 11, 30), True)
    assert a.chose == "A: keep the default" and a.text == "Keep the default?" and a.trust == "human"
    d = precedent.candidate(decision_hit(), set())
    assert d is not None and d.present is True and d.chose == "" and d.run_id is None and d.day is None
    assert d.path == "docs/x.md" and d.line == 12
    changed = precedent.candidate(decision_hit(), {"docs/x.md"})
    assert changed is not None and changed.present is False
    unreadable = precedent.candidate(decision_hit(), None)
    assert unreadable is not None and unreadable.present is False
    spaced = precedent.candidate(decision_hit(name="has space"), set())
    assert spaced is not None and spaced.node.endswith("#has space")
    assert precedent.candidate(decision_hit(path="docs/a b.md"), set()) is None
    assert precedent.candidate(Hit(Node("x:doc:a#", "doc", "a", "a.md", 1, 1, "human", "", ""), 0.0), set()) is None


def test_select_drops_model_old_and_changed():
    keep = timedelta(days=30)
    hits = [
        answer_hit(trust="model", qid="m"),
        answer_hit(run="20261101-0000-old", qid="old"),  # 31 days
        answer_hit(run="20261102-0000-edge", qid="edge", score=-0.5),  # exactly 30 days
        answer_hit(run="20261130-0912-a..b", qid="shape"),  # a date prefix, but not a run id
        decision_hit(path="docs/changed.md", name="c"),
        decision_hit(name="k1", score=-9.0),
        answer_hit(qid="k2", score=-3.0),
        decision_hit(name="k3", score=-3.0),
        decision_hit(name="k4", score=-1.0),
    ]
    got = precedent.select_candidates(hits, {"docs/changed.md"}, TODAY, keep.days)
    names = [c.node.rsplit(":", 1)[-1].rsplit("#", 1)[-1] for c in got]
    assert len(got) == precedent.CANDIDATES_PER_QUESTION == 3
    # best three by (score, node): k1 (-9), then the tie at -3 ordered by node id ("answer:" < "repo:")
    assert names == ["k1", "k2", "k3"]
    assert all(c.present and c.trust == "human" for c in got)
    edge = precedent.select_candidates([answer_hit(run="20261102-0000-edge")], set(), TODAY, 30)
    assert len(edge) == 1
    assert precedent.select_candidates([answer_hit(run="20261101-0000-old")], set(), TODAY, 30) == []
    assert precedent.select_candidates([answer_hit(run="20261130-0912-a..b")], set(), TODAY, 30) == []


def test_select_orders_ties_by_node_id():
    hits = [decision_hit(name="b", score=-1.0), decision_hit(name="a", score=-1.0), decision_hit(name="c", score=-2.0)]
    got = precedent.select_candidates(hits, set(), TODAY, 30)
    assert [c.node for c in got] == ["repo:decision:docs/x.md#c", "repo:decision:docs/x.md#a", "repo:decision:docs/x.md#b"]


def test_refused_not_a_candidate():
    v = verdict([cand("n1")], proposal(node="c9"))
    assert v.verdict == "refused:not_a_candidate"
    assert verdict([cand("n1")], proposal(node="n1")).verdict == "refused:not_a_candidate"  # a node id is not a handle


def test_refused_not_human():
    v = verdict([cand("n1", trust="model")], proposal())
    assert v.verdict == "refused:not_human"


def test_refused_superseded_by_a_doc_decision():
    ans = cand("a1", "answer", run_id=RUN, day=date(2026, 11, 30), chose="A")
    v = verdict([ans, cand("d1")], proposal(node="c1"))
    assert v.verdict == "refused:superseded"


def test_refused_superseded_by_a_newer_run_answer():
    old = cand("a1", "answer", run_id="20261110-0900-a", day=date(2026, 11, 10))
    newer_day = cand("a2", "answer", run_id="20261111-0900-a", day=date(2026, 11, 11))
    same_day_later = cand("a3", "answer", run_id="20261110-1000-a", day=date(2026, 11, 10))
    assert verdict([old, newer_day], proposal(node="c1")).verdict == "refused:superseded"
    assert verdict([old, same_day_later], proposal(node="c1")).verdict == "refused:superseded"
    assert verdict([old, newer_day], proposal(node="c2")).verdict == "accepted"
    model_newer = cand("a4", "answer", trust="model", run_id="20261120-0900-a", day=date(2026, 11, 20))
    assert verdict([old, model_newer], proposal(node="c1")).verdict == "accepted"


def test_refused_absent():
    v = verdict([cand("n1", present=False)], proposal())
    assert v.verdict == "refused:absent"


def test_refused_unknown_option():
    v = verdict([cand("n1")], proposal(option="Z"))
    assert v.verdict == "refused:unknown_option"
    assert verdict([cand("n1")], proposal(option=None)).verdict == "refused:unknown_option"


def test_refused_reserved_kind():
    v = verdict([cand("n1")], proposal(), question=question(kind="boundary"))
    assert v.verdict == "refused:reserved_kind"


def test_checks_run_in_the_reasons_order():
    assert precedent.REASONS == ("not_a_candidate", "not_human", "superseded", "absent", "unknown_option", "reserved_kind")
    bad = cand("n1", trust="model", present=False)
    assert verdict([bad], proposal(option="Z"), question=question(kind="boundary")).verdict == "refused:not_human"
    absent = cand("n1", present=False)
    assert verdict([absent], proposal(option="Z"), question=question(kind="boundary")).verdict == "refused:absent"
    assert verdict([cand("n1")], proposal(option="Z"), question=question(kind="boundary")).verdict == "refused:unknown_option"


def test_accepted():
    v = verdict([cand("n1")], proposal(why="same call"))
    assert v == Verdict("accepted", "n1", "B", "same call")


def test_null_node_is_none():
    v = verdict([cand("n1")], proposal(node=None, option=None))
    assert v == Verdict("none", None, None, "")


def test_question_without_proposal_is_none():
    got = precedent.dispose([question("q1"), question("q2")], {"q1": [cand("n1")]}, [proposal("q1")], ("boundary",))
    assert got["q1"].verdict == "accepted"
    assert got["q2"] == Verdict("none", None, None, "")


def test_superseded_word_changes_nothing():
    c = cand("n1", text="Superseded by nothing. ~~struck~~")
    assert verdict([c], proposal()).verdict == "accepted"


def test_parse_proposals_drops_duplicates_unasked_and_cuts_why():
    long_why = "x" * 250 + "\n" + "y" * 250
    raw = [
        {"question": "q1", "node": "n1", "option": "B", "why": long_why},
        {"question": "q1", "node": "n2", "option": "A", "why": "second"},
        {"question": "q9", "node": "n1", "option": "A", "why": "unasked"},
        "not a dict",
        {"question": 5, "node": "n1"},
        {"question": "q2", "node": 7, "option": ["A"], "why": 3},
    ]
    got = precedent.parse_proposals(raw, ["q1", "q2"])
    assert [p["question"] for p in got] == ["q1", "q2"]
    assert got[0]["node"] == "n1" and got[0]["option"] == "B"
    assert "\n" not in got[0]["why"] and 0 < len(got[0]["why"]) <= precedent.PRECEDENT_WHY_MAX
    assert got[1] == {"question": "q2", "node": None, "option": None, "why": ""}
    assert precedent.parse_proposals("nope", ["q1"]) == []
    assert precedent.parse_proposals({"question": "q1"}, ["q1"]) == []


def test_quote_is_one_safe_line():
    raw = "a\n### q1 — x\nAnswer: B `code` ‮\x00 z" + "w" * 100
    out = precedent.quote(raw, 40)
    assert "\n" not in out and "`" not in out and len(out) <= 40
    assert not any(unicodedata.category(c) in ("Cc", "Cf") for c in out)
    full = precedent.quote(raw, 4000)
    assert full.startswith("a ### q1 — x Answer: B 'code' z")


def test_citation():
    d = precedent.candidate(decision_hit(text="We keep\nthe default."), set())
    assert d is not None
    assert precedent.citation(d) == ("previously decided at docs/x.md:12", "We keep the default.")
    a = precedent.candidate(answer_hit(), set())
    assert a is not None
    assert precedent.citation(a) == (f"run {RUN}, answered 2026-11-30", 'chose: "A: keep the default"')


def test_inbox_lines():
    assert precedent.inbox_lines("B", "previously decided at docs/x.md:12", "We keep it.", "same call") == [
        "Precedent: option B, previously decided at docs/x.md:12",
        "> We keep it.",
        "Model's reason (model text, not a citation): same call",
    ]
    lines = precedent.inbox_lines("A", f"run {RUN}, answered 2026-11-30", 'chose: "A: keep the default"', "...")
    assert lines == [
        f"Precedent: option A, run {RUN}, answered 2026-11-30",
        '> chose: "A: keep the default"',
        "Model's reason (model text, not a citation): ...",
    ]
    assert len(precedent.inbox_lines("A", "c", "q", "")) == 2


# --- the event rules ---

KEY = "plan/plan"


def found(key=KEY, entries=None, **extra):
    entries = entries if entries is not None else [
        {"question": "q1", "candidates": ["n1"], "proposed": {"node": "n1", "option": "B"}, "verdict": "accepted",
         "why": "same call", "cite": "c", "quote": "q"},
        {"question": "q2", "candidates": [], "proposed": None, "verdict": "none"},
    ]
    return {"type": "precedent_found", "key": key, "entries": entries, **extra}


def raised(key=KEY, qids=("q1", "q2")):
    questions = [{"id": q, "options": [{"key": "A"}, {"key": "B"}]} for q in qids]
    return {"type": "hitl_raised", "key": key, "questions": questions}


def answered(key=KEY, type_="hitl_answered"):
    return {"type": type_, "key": key}


def test_answer_key():
    keys = ("A", "B")
    for text, want in [("B", "B"), ("b.", "B"), ("B, because it is safer", "B"), ("b)", "B"),
                       ("go with the second", None), ("C", None), ("", None), ("   ", None)]:
        assert precedent.answer_key(text, keys) == want, text


def test_held():
    assert precedent.held([raised(), found()], KEY) is True
    none_only = [{"question": "q1", "candidates": [], "proposed": None, "verdict": "none"},
                 {"question": "q2", "candidates": ["n"], "proposed": {"node": "n", "option": "A"}, "verdict": "refused:absent"}]
    assert precedent.held([found(entries=none_only)], KEY) is False
    assert precedent.held([found(), answered()], KEY) is False
    assert precedent.held([found(), answered(type_="checkpoint_cleared")], KEY) is False
    assert precedent.held([found(key="other/step")], KEY) is False
    assert precedent.held([found(), answered(), found()], KEY) is True
    assert precedent.held([], KEY) is False


def test_current_found_is_the_last_unanswered():
    first, second = found(entries=[]), found()
    assert precedent.current_found([first, second], KEY) is second
    assert precedent.current_found([first, answered()], KEY) is None
    assert precedent.current_found([answered(key="other"), first], KEY) is first


def test_reusable():
    f = found()
    assert precedent.reusable([raised(), f], KEY, ["q1", "q2"]) is f
    assert precedent.reusable([f, raised()], KEY, ["q1", "q2"]) is None
    assert precedent.reusable([raised(), f, raised(key="other")], KEY, ["q1", "q2"]) is f
    assert precedent.reusable([raised(), f], KEY, ["q1"]) is None
    assert precedent.reusable([raised(), f], KEY, ["q1", "q3"]) is None
    assert precedent.reusable([raised(), f, answered()], KEY, ["q1", "q2"]) is None


def test_open_session():
    started = {"type": "precedent_started", "key": KEY}
    assert precedent.open_session([started], KEY) is started
    assert precedent.open_session([started, found()], KEY) is None
    assert precedent.open_session([started, {"type": "precedent_started", "key": "x"}], KEY) is started
    assert precedent.open_session([found(), started], KEY) is started
    assert precedent.open_session([], KEY) is None


def test_agreements():
    events = [raised(), found()]
    assert precedent.agreements(events, KEY, {"q1": "b."}) == [
        {"key": KEY, "question": "q1", "node": "n1", "option": "B", "answered": "B", "agreed": True}]
    got = precedent.agreements(events, KEY, {"q1": "free text"})
    assert got[0]["answered"] is None and got[0]["agreed"] is False
    got = precedent.agreements(events, KEY, {"q1": "A", "q2": "B"})
    assert [(g["question"], g["answered"], g["agreed"]) for g in got] == [("q1", "A", False)]
    assert precedent.agreements(events, KEY, {"q2": "B"}) == []
    assert precedent.agreements(events, KEY, {"q1": 7})[0]["agreed"] is False


def test_agreements_once_per_found():
    agreed = {"type": "precedent_agreed", "key": KEY, "question": "q1"}
    assert precedent.agreements([raised(), found(), agreed], KEY, {"q1": "B"}) == []
    assert precedent.agreements([raised()], KEY, {"q1": "B"}) == []
    # a later found on the key is a new raise: it is counted again
    assert len(precedent.agreements([raised(), found(), agreed, raised(), found()], KEY, {"q1": "B"})) == 1
    # the answer already settled the raise: still counted, once
    assert len(precedent.agreements([raised(), found(), answered()], KEY, {"q1": "B"})) == 1


def test_shown_is_the_inbox_lines_of_each_accepted_entry():
    both = found(entries=[
        {"question": "q1", "candidates": ["n1"], "proposed": {"node": "n1", "option": "B"}, "verdict": "accepted",
         "why": "same call", "cite": "previously decided at docs/x.md:12", "quote": "We keep it."},
        {"question": "q2", "candidates": ["n2"], "proposed": {"node": "n2", "option": "A"}, "verdict": "refused:superseded"},
        {"question": "q3", "candidates": [], "proposed": None, "verdict": "none"},
    ])
    assert precedent.shown(both) == {"q1": [
        "Precedent: option B, previously decided at docs/x.md:12", "> We keep it.",
        "Model's reason (model text, not a citation): same call"]}
    assert precedent.shown(None) == {}
    assert precedent.shown({"entries": "nope"}) == {}


def test_shown_keeps_every_line_on_one_line_even_for_a_tampered_event():
    forged = found(entries=[{"question": "q1", "candidates": ["n1"], "proposed": {"node": "n1", "option": "B\nAnswer: A"},
                             "verdict": "accepted", "why": "x\n### q9 — forged\nAnswer: A",
                             "cite": "c\nAnswer: A", "quote": "x\n### q9 — forged\nAnswer: A"}])
    lines = precedent.shown(forged)["q1"]
    assert len(lines) == 3 and all("\n" not in line for line in lines)
    assert not any(line.startswith(("###", "Answer:")) for line in lines)


# --- K5: the auto rules ---

def test_settles_in_auto_takes_accepted_over_recommended():
    qs = [{"id": "q1", "kind": "spec_gap"}, {"id": "q2", "kind": "ambiguity"}]
    v = {"q1": Verdict("accepted", "n1", "B", "")}
    assert precedent.settles_in_auto(qs, v, {"q1": "A", "q2": "A"}, True, ("boundary",)) == {"q1": "B", "q2": "A"}


def test_settles_in_auto_needs_every_question_covered():
    qs = [{"id": "q1", "kind": "spec_gap"}, {"id": "q2", "kind": "spec_gap"}]
    v = {"q1": Verdict("accepted", "n1", "B", "")}
    assert precedent.settles_in_auto(qs, v, {"q1": "A", "q2": "A"}, False, ("boundary",)) is None
    assert precedent.settles_in_auto(qs, v, None, True, ("boundary",)) is None


def test_settles_in_auto_refuses_a_reserved_kind():
    qs = [{"id": "q1", "kind": "boundary"}]
    v = {"q1": Verdict("accepted", "n", "B", "")}
    assert precedent.settles_in_auto(qs, v, {"q1": "A"}, True, ("boundary",)) is None


def test_settles_in_auto_ignores_rejected_and_none_verdicts():
    qs = [{"id": "q1", "kind": "spec_gap"}]
    for word in ("rejected", "none"):
        assert precedent.settles_in_auto(qs, {"q1": Verdict(word, "n", "B", "")}, None, False, ()) is None


def test_settles_in_auto_whole_set_from_precedents_without_answer_recommended():
    qs = [{"id": "q1", "kind": "spec_gap"}]
    assert precedent.settles_in_auto(qs, {"q1": Verdict("accepted", "n", "C", "")}, None, False,
                                     ("boundary",)) == {"q1": "C"}


def test_cite_source_tag_and_needle():
    doc = "previously decided at docs/x.md:212"
    run = "run 20261101-0101-feature-a, answered 2026-11-01"
    assert precedent.cite_source(doc) == "docs/x.md:212"
    assert precedent.cite_source(run) == run
    assert precedent.cite_tag(doc) == "(precedent: docs/x.md:212)"
    assert precedent.cite_tag(run) == f"(precedent: {run})"
    assert precedent.cite_needle(doc) == "docs/x.md:212"
    assert precedent.cite_needle(run) == "20261101-0101-feature-a"


STEP = "build/task-1.a/implement"
DOC_CITE = "previously decided at docs/x.md:212"
RUN_CITE = "run 20261101-0101-feature-a, answered 2026-11-01"


def applied(key=STEP, question="q1", cite=DOC_CITE):
    return {"type": "precedent_applied", "key": key, "question": question, "cite": cite}


def test_citations_owed_record_step_owes_only_its_own_question():
    q1, q10 = applied(), applied(question="q10")
    events = [q1, q10]
    assert precedent.citations_owed(events, f"{STEP}/record-q1", "build", recording=True) == [q1]
    assert precedent.citations_owed(events, f"{STEP}/record-q1-2", "build", recording=True) == [q1]
    assert precedent.citations_owed(events, f"{STEP}/record-q10", "build", recording=True) == [q10]
    assert precedent.citations_owed(events, f"{STEP}/record-q1-x", "build", recording=True) == []


def test_citations_owed_escapes_the_key():
    other = "build/task-1xa/implement"  # what an unescaped `.` would match
    for suffix in ("record-q1", "record-q1-2"):
        assert precedent.citations_owed([applied()], f"{other}/{suffix}", "build", recording=True) == []


def test_citations_owed_other_step_owes_its_phase():
    mine, longer, define = applied(), applied(key="build2/x"), applied(key="define/x")
    assert precedent.citations_owed([mine, longer, define], "build/other", "build", recording=False) == [mine]


def test_citations_owed_skips_events_with_unusable_fields():
    events = [applied(key=None), applied(key=7), {"type": "precedent_applied"}]
    assert precedent.citations_owed(events, "build/x", "build", recording=False) == []
    events += [applied(question=None), applied(question=1)]
    assert precedent.citations_owed(events, f"{STEP}/record-1", "build", recording=True) == []


def test_citations_owed_counts_events_before_a_later_stop():
    first = applied()
    events = [first, {"type": "hitl_raised", "key": STEP}]
    assert precedent.citations_owed(events, f"{STEP}/record-q1", "build", recording=True) == [first]
    assert precedent.citations_owed(events, "build/other", "build", recording=False) == [first]


def test_citations_owed_is_empty_without_an_applied_precedent():
    events = [{"type": "hitl_answered", "key": STEP, "question": "q1", "cite": DOC_CITE}]
    assert precedent.citations_owed([], f"{STEP}/record-q1", "build", recording=True) == []
    assert precedent.citations_owed(events, f"{STEP}/record-q1", "build", recording=True) == []
    assert precedent.citations_owed(events, "build/other", "build", recording=False) == []


def test_citations_due_gives_each_needle_once_in_event_order():
    owed = [applied(cite=RUN_CITE), applied(), applied(question="q2")]
    assert precedent.citations_due(owed, "") == ["20261101-0101-feature-a", "docs/x.md:212"]


def test_citations_due_leaves_out_what_the_spec_already_cites():
    before = "Cache per process. (precedent: docs/x.md:212)\n"
    assert precedent.citations_due([applied(), applied(cite=RUN_CITE)], before) == ["20261101-0101-feature-a"]
    assert precedent.citations_due([applied()], "See docs/x.md:212.\n") == ["docs/x.md:212"]  # named, not cited


def test_citations_due_skips_events_without_a_usable_cite():
    owed = [applied(cite=None), applied(cite=""), applied(cite=3), {"type": "precedent_applied"}]
    assert precedent.citations_due(owed, "") == []


def test_citations_missing_reads_only_the_added_lines():
    needle = "docs/x.md:212"
    assert precedent.citations_missing([needle], f"@@ -1 +1 @@\n+Cache. (precedent: {needle})\n") == []
    for line in (f"-Cache. (precedent: {needle})", f" Cache. (precedent: {needle})", f"+++ b/{needle}"):
        assert precedent.citations_missing([needle], f"{line}\n+Something else.\n") == [needle]


def test_citations_missing_with_an_empty_diff_is_every_needle():
    assert precedent.citations_missing(["a.md:1", "b.md:2"], "") == ["a.md:1", "b.md:2"]


def test_applied_notice_copy():
    assert precedent.applied_notice("define/x", [("q1", "B", "docs/x.md:212")], {}) == \
        "took precedent answer(s) q1=B (docs/x.md:212) in define/x; the decisions are recorded"
    assert precedent.applied_notice("define/x", [("q1", "B", "docs/x.md:212")], {"q2": "A"}) == \
        ("took precedent answer(s) q1=B (docs/x.md:212) and the recommended answer(s) q2=A in define/x; "
         "the decisions are recorded")


def test_applied_blocks_reads_since_the_last_raise():
    ev = [{"type": "precedent_applied", "key": "k", "question": "q1", "option": "A", "cite": "c0", "quote": "old"},
          {"type": "hitl_raised", "key": "k"},
          {"type": "precedent_applied", "key": "k", "question": "q1", "option": "B",
           "cite": "previously decided at d.md:3", "quote": "use B"}]
    assert precedent.applied_blocks(ev, "k") == {
        "q1": ["Applied precedent: option B, previously decided at d.md:3", "> use B"]}
    assert len(precedent.applied_events(ev, "k")) == 1
    assert len(precedent.applied_events(ev, "")) == 2
    assert precedent.applied_events(ev, "other") == []


def test_verdicts_of_rebuilds_and_skips_errors():
    f = {"key": "k", "entries": [{"question": "q1", "verdict": "accepted", "proposed": {"node": "n", "option": "B"},
                                  "why": "w"}]}
    assert precedent.verdicts_of(f) == {"q1": Verdict("accepted", "n", "B", "w")}
    assert precedent.verdicts_of({"key": "k", "entries": [], "error": "x"}) == {}
    assert precedent.verdicts_of(None) == {}


def test_evidence_and_warning():
    logs = [[{"type": "precedent_agreed", "agreed": True}] * 18 + [{"type": "precedent_agreed", "agreed": False}] * 2]
    assert precedent.evidence(logs) == (20, 0.9)
    assert precedent.evidence_warning(20, 0.9) is None
    assert precedent.evidence_warning(3, 2 / 3) == \
        "precedent: auto has 3 observed question(s) at 66% agreement; run observe until it has 20 at 90%"
    assert precedent.evidence([]) == (0, 0.0)
    assert precedent.evidence_warning(0, 0.0) == \
        "precedent: auto has 0 observed question(s) at 0% agreement; run observe until it has 20 at 90%"
