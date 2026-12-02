"""The pure rules of `agentflow ask` (agentflow/ask.py): the claim check, the question limits, the renderers."""
from __future__ import annotations

import json

import pytest

from agentflow import ask
from agentflow.ask import Answer, Cite, Claim, Dropped
from agentflow.graph_model import Node


def node(id, kind="function", path="pkg/a.py", line=1, trust="exact"):
    return Node(id=id, kind=kind, name="n", path=path, line=line, end=line, trust=trust, signature="", text="")


KNOWN = "r:function:pkg/a.py#f"


def lookup_of(*nodes):
    table = {n.id: n for n in nodes}
    return table.get


def claim(text="t", cites=(KNOWN,)):
    return {"text": text, "cites": list(cites)}


def check(claims, *nodes, **kw):
    return ask.check_claims(claims, lookup_of(node(KNOWN), *nodes), **kw)


def test_a_valid_claim_is_kept():
    kept, dropped = check([claim("it does x")])
    assert kept[0].text == "it does x"
    assert kept[0].cites == (Cite(KNOWN, "pkg/a.py", 1),)
    assert dropped == []


def test_one_unknown_id_drops_the_claim_whole():
    kept, dropped = check([claim(cites=[KNOWN, "pkg:function:missing"])])
    assert kept == []
    assert [d.reason for d in dropped] == ["unknown_node"]


@pytest.mark.parametrize(
    ("bad", "reason"),
    [
        (claim(cites=["a b"]), "bad_id"),
        (claim(cites=["a;b"]), "bad_id"),
        (claim(cites=["x" * 301]), "bad_id"),
        (claim(cites=[7]), "bad_id"),
        (claim(cites=[KNOWN] * 6), "bad_id"),
        (claim(cites=["r:function:m#x"]), "model_node"),
        (claim(cites=["r:answer:m#x"]), "model_node"),
        (claim(cites=["r:pr:m#x"]), "model_node"),
        (claim(cites=[]), "no_cites"),
        ({"text": "t"}, "no_cites"),
        (claim(text=""), "bad_text"),
        (claim(text="\x1b\n"), "bad_text"),
        (claim(text="x" * 501), "bad_text"),
        ({"text": 5, "cites": [KNOWN]}, "bad_text"),
        ("not a dict", "bad_text"),
    ],
)
def test_drop_reasons(bad, reason):
    extra = (
        node("r:function:m#x", trust="model"),
        node("r:answer:m#x", kind="answer"),
        node("r:pr:m#x", kind="pr"),
    )
    kept, dropped = check([bad], *extra)
    assert kept == []
    assert dropped == [Dropped(reason)]


def test_the_21st_claim_is_over_cap():
    kept, dropped = check([claim(f"c{i}") for i in range(21)])
    assert len(kept) == 20
    assert dropped == [Dropped("over_cap")]


def test_control_characters_are_stripped():
    kept, _ = check([claim("a\x1b[31mb\x00\n")])
    assert kept[0].text == "a[31mb"


def test_repeated_ids_in_one_claim_are_rendered_once():
    kept, _ = check([claim(cites=[KNOWN, KNOWN])])
    assert len(kept[0].cites) == 1


def test_parse_claims_takes_only_a_done_result():
    good = [{"text": "t", "cites": ["i"]}]
    assert ask.parse_claims({"status": "done", "signals": {"claims": good}}) == good
    for result in (
        {"status": "needs_human", "signals": {"claims": good}},
        None,
        "x",
        {"status": "done"},
        {"status": "done", "signals": {"claims": {}}},
        {"status": "done", "signals": "x"},
    ):
        assert ask.parse_claims(result) == []


def test_check_claims_never_raises_on_hostile_shapes():
    hostile = [None, 3, {"text": "t", "cites": None}, {"text": "t", "cites": [None]}]
    kept, dropped = check(hostile)
    assert kept == []
    assert [d.reason for d in dropped] == ["bad_text", "bad_text", "no_cites", "bad_id"]


def test_question_limits():
    assert ask.check_question("x" * 2000) is True
    assert ask.check_question("x" * 2001) is False
    for bad in ("", "   ", "a\tb", "a\x1bb", "a\x00b"):
        assert ask.check_question(bad) is False
    assert ask.check_question("a\nb") is True


def test_question_sha_is_the_sha256_of_the_utf8_bytes():
    assert ask.question_sha("abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


COST = {"usd": 0.123, "tokens": 41234, "turns": 9}


def answer(claims=(), dropped=(), cost=COST):
    return Answer("sha", "abc123", tuple(claims), tuple(dropped), cost, "run-1")


def test_no_claim_left_is_not_found():
    a = answer(dropped=[Dropped("unknown_node")])
    assert ask.render_text(a).startswith(ask.NOT_FOUND)
    assert a.found is False
    assert json.loads(ask.render_json(a))["found"] is False


def test_render_builds_path_line_from_the_node_not_the_claim():
    a = answer(claims=[Claim("see other.py:99", (Cite("i", "pkg/a.py", 7),))])
    assert "      pkg/a.py:7" in ask.render_text(a).split("\n")
    a = answer(claims=[Claim("t", (Cite("i", "pkg/a.py", None),))])
    assert "      pkg/a.py" in ask.render_text(a).split("\n")


def test_render_strips_control_bytes_from_store_paths():
    kept, _ = ask.check_claims(
        [claim()], lookup_of(node(KNOWN, path="pkg/\x1b]0;x\x07a.py"))
    )
    out = ask.render_text(answer(claims=kept))
    assert "\x1b" not in out
    assert "\x07" not in out


def test_render_text_shape():
    claims = [
        Claim("first", (Cite("i", "pkg/a.py", 1), Cite("j", "pkg/b.py", None))),
        Claim("second", (Cite("k", "pkg/c.py", 3),)),
    ]
    dropped = [Dropped("unknown_node"), Dropped("unknown_node"), Dropped("over_cap")]
    lines = ask.render_text(answer(claims=claims, dropped=dropped)).split("\n")
    assert lines[:6] == [
        ask.HEADING,
        "  - first",
        "      pkg/a.py:1",
        "      pkg/b.py",
        "  - second",
        "      pkg/c.py:3",
    ]
    assert "dropped: 3 claims (unknown_node, over_cap)" in lines
    assert lines[-1] == "cost: $0.12 · 41k tokens · 9 turns"
    one = ask.render_text(answer(claims=claims, dropped=[Dropped("bad_id")]))
    assert "dropped: 1 claim (bad_id)" in one.split("\n")
    assert "dropped:" not in ask.render_text(answer(claims=claims))


def test_render_json_shape():
    claims = [Claim("first", (Cite("i", "pkg/a.py", 1),))]
    out = ask.render_json(answer(claims=claims, dropped=[Dropped("bad_text")]))
    data = json.loads(out)
    assert set(data) == {"question_sha", "commit", "claims", "dropped", "found", "cost", "record"}
    assert data["claims"] == [{"text": "first", "cites": [{"id": "i", "path": "pkg/a.py", "line": 1}]}]
    assert data["dropped"] == [{"reason": "bad_text"}]
    assert data["found"] is True


def test_format_cost():
    assert ask.format_cost(COST) == "cost: $0.12 · 41k tokens · 9 turns"
    assert ask.format_cost({"usd": 0.0, "tokens": 800, "turns": 1}) == "cost: $0.00 · 800 tokens · 1 turn"
