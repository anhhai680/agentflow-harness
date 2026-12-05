"""The pure rules of a graph refresh pass (K9w): which repositories, in what order, within what budget, and the
status record a pass leaves."""

import copy

import pytest

from agentflow import graph_refresh as gr

A, B = "a" * 40, "b" * 40


def cand(ident="x", built_at=None, indexed=A, base=B, note=None):
    return gr.Candidate(id=ident, label=ident, built_at=built_at, indexed=indexed, base=base, note=note)


def row(**over):
    base = dict(id="repo-1", label="repo", commit=A, built_at=100.0, behind=0, state="current", dropped=0, note="")
    base.update(over)
    return gr.RepoStatus(**base)


def status(**over):
    base = dict(running=False, started_at=10.0, finished_at=20.0, repos=(row(), row(id="repo-2", label="two", state="built", behind=3)))
    base.update(over)
    return gr.Status(**base)


def test_moved():
    assert gr.moved(cand(indexed=A, base=B))
    assert gr.moved(cand(indexed=None, base=B))
    assert not gr.moved(cand(indexed=A, base=A))
    assert not gr.moved(cand(indexed=A, base=None))
    assert not gr.moved(cand(indexed=A, base=B, note="not placed"))


def test_due_orders_never_built_first_then_oldest():
    cands = [
        cand("d", built_at=None),
        cand("c", built_at=100.0),
        cand("b", built_at=50.0),
        cand("a", built_at=None),
        cand("e", built_at=1.0, indexed=B, base=B),
    ]
    assert [c.id for c in gr.due(cands)] == ["a", "d", "b", "c"]


def test_may_build():
    assert gr.may_build(0, 0.0)
    assert gr.may_build(gr.MAX_BUILDS_PER_PASS - 1, gr.PASS_BUDGET_S - 0.1)
    assert not gr.may_build(gr.MAX_BUILDS_PER_PASS, 0.0)
    assert not gr.may_build(0, gr.PASS_BUDGET_S)


def test_refused_here():
    assert "AGENTFLOW_RUN" in gr.refused_here({"AGENTFLOW_RUN": ""})
    assert "AGENTFLOW_GRAPH_SNAPSHOT" in gr.refused_here({"AGENTFLOW_GRAPH_SNAPSHOT": "x"})
    assert gr.refused_here({"HOME": "/h"}) is None
    assert gr.refused_here({}) is None


def test_state_of():
    assert gr.state_of(cand(), True, None) == "built"
    assert gr.state_of(cand(indexed=A, base=A), False, None) == "current"
    assert gr.state_of(cand(base=None), False, None) == "no_commit"
    assert gr.state_of(cand(note="not placed"), False, None) == "refused"
    assert gr.state_of(cand(), False, gr.BUSY_NOTE) == "busy"
    assert gr.state_of(cand(), False, "boom") == "failed"
    assert gr.state_of(cand(), False, None) == "moved"


def test_state_of_only_gives_known_states():
    for c in (cand(), cand(base=None), cand(note="n"), cand(indexed=A, base=A)):
        for built in (True, False):
            for err in (None, "x", gr.BUSY_NOTE):
                assert gr.state_of(c, built, err) in gr.STATES


def test_status_round_trips():
    s = status()
    assert gr.parse_status(gr.status_json(s)) == s
    assert gr.status_json(s)["version"] == 1
    running = status(running=True, finished_at=None, repos=(row(built_at=None, behind=None, commit="", state="moved"),))
    assert gr.parse_status(gr.status_json(running)) == running


def test_current_counts_current_and_built():
    s = status(repos=(row(state="current"), row(id="b", state="built"), row(id="c", state="failed"), row(id="d", state="busy")))
    assert s.current == 2


def _bad(mutate):
    raw = copy.deepcopy(gr.status_json(status()))
    mutate(raw)
    return raw


def _row0(**over):
    def mutate(raw):
        raw["repos"][0].update(over)

    return mutate


def _drop_row_key(raw):
    del raw["repos"][0]["state"]


def _drop_key(raw):
    del raw["running"]


def _many_rows(raw):
    raw["repos"] = [dict(raw["repos"][0], id=f"r{i}") for i in range(gr.STATUS_ROWS_MAX + 1)]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda raw: raw.update(version=2),
        _drop_key,
        _drop_row_key,
        lambda raw: raw.update(running="yes"),
        lambda raw: raw.update(running=1),
        lambda raw: raw.update(started_at=float("nan")),
        lambda raw: raw.update(finished_at="soon"),
        lambda raw: raw.update(repos={"a": 1}),
        lambda raw: raw["repos"].append("row"),
        _row0(behind=-1),
        _row0(behind=True),
        _row0(behind=1.5),
        _row0(dropped=-1),
        _row0(commit="abc"),
        _row0(commit="A" * 40),
        _row0(state="exploded"),
        _row0(built_at=float("nan")),
        _row0(built_at=float("inf")),
        _row0(built_at=10**400),
        _row0(label="a\x1bb"),
        _row0(label=""),
        _row0(label="x" * 101),
        _row0(id="a/b"),
        _row0(id=""),
        _row0(id="x" * 101),
        _row0(note=5),
        _many_rows,
    ],
)
def test_parse_status_refuses_bad_shapes(mutate):
    assert gr.parse_status(_bad(mutate)) is None


@pytest.mark.parametrize("raw", [None, [], "x", 3, [1, 2]])
def test_parse_status_refuses_a_non_dict(raw):
    assert gr.parse_status(raw) is None


def test_parse_status_cuts_long_notes():
    s = gr.parse_status(_bad(_row0(note="n" * 5000)))
    assert s is not None
    assert s.repos[0].note == "n" * gr.NOTE_MAX


def test_parse_status_replaces_control_characters_in_notes():
    s = gr.parse_status(_bad(_row0(note="a\x1b[31mb\nc‮d")))
    assert s is not None
    note = s.repos[0].note
    assert all(ch.isprintable() for ch in note)
    assert "\x1b" not in note and "\n" not in note and "‮" not in note
    assert note.startswith("a") and note.endswith("d")
