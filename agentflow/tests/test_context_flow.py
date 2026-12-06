"""K9b-ctx: the pure pieces of `context_pack` that find and name entry points (constants, shares, route keys, phrases)."""
from __future__ import annotations

import dataclasses

import pytest

from agentflow import context_pack as cp
from agentflow import graph_card
from agentflow.graph_model import Node


def node(kind, path, name="", *, line=1, end=1, trust="code", sig="", text=""):
    return Node(f"r:{kind}:{path}#{name}", kind, name or path, path, line, end, trust, sig, text)


def test_shares():
    assert cp.shares(800) == (250, 250)
    assert cp.shares(400) == (125, 125)
    assert cp.shares(0) == (0, 0)
    assert cp.shares(-5) == (0, 0)


def test_route_text():
    assert cp.route_text("http:POST:/api/orders/:") == ("http", "POST /api/orders/{}")
    assert cp.route_text("grpc:pkg.Svc/Method") == ("grpc", "pkg.Svc/Method")
    assert cp.route_text("screen:/cart/:") == ("screen", "/cart/{}")
    for bad in ("screen:cart", "http:FOO:/x", "http:GET:/a b", "cmd:x", ""):
        assert cp.route_text(bad) is None


def test_kind_words_cover_every_family():
    assert cp.KIND_WORD == {"http": "route", "grpc": "rpc", "screen": "screen"}


def test_k2_route_still_drops_screen():
    assert cp._route(node("route", "a.ts", "screen:/cart")) is None


def test_phrases_keys_and_method_paths_in_order():
    text = "see http:POST:/api/orders then GET /users/{id} and grpc:pkg.Svc/M"
    assert cp.phrases([text]) == ("http:POST:/api/orders", "http:GET:/users/:", "grpc:pkg.Svc/M")


@pytest.mark.parametrize("text", ["`POST /api/orders`.", "(POST /api/orders)", "POST /api/orders."])
def test_phrases_strip_markdown_punctuation(text):
    assert cp.phrases([text]) == ("http:POST:/api/orders",)


def test_phrases_read_a_written_screen_key_and_keep_a_trailing_parameter():
    assert cp.phrases(["open screen:/cart/: now"]) == ("screen:/cart/:",)


def test_phrases_ignore_what_is_not_a_phrase():
    assert cp.phrases(["post /x/y"]) == ()
    assert cp.phrases(["FETCH /x"]) == ()
    assert cp.phrases(["XPOST /x/y"]) == ()
    assert cp.phrases(["http:FOO:/x"]) == ()
    assert cp.phrases(["GET relative/path"]) == ()


def test_phrases_read_any_and_keep_a_duplicate_once():
    assert cp.phrases(["ANY /x/y and ANY /x/y and http:ANY:/x/y"]) == ("http:ANY:/x/y",)


def test_phrases_skip_non_str_and_over_long_candidates():
    assert cp.phrases([None, 7, "GET /" + "a" * 300, "GET /ok"]) == ("http:GET:/ok",)


def test_phrases_stop_at_the_eighth_and_read_the_plan_first():
    many = " ".join(f"GET /p/{n}" for n in range(12))
    got = cp.phrases([many])
    assert len(got) == cp.PHRASES_MAX == 8
    assert got[-1] == "http:GET:/p/7"
    assert cp.phrases(["GET /p/one", "GET /t/two"])[0] == "http:GET:/p/one"


def test_records_are_frozen():
    block = cp.Block("card", ("h",), ("a",), (), 1)
    assert block.roots == ()
    with pytest.raises(dataclasses.FrozenInstanceError):
        block.lines = ()


def test_constants_match_the_spec():
    assert cp.CARD_PHASES == ("define", "plan")
    assert (cp.ENTRIES_MAX, cp.PHRASES_MAX, cp.PHRASE_CHARS) == (2, 8, 200)
    assert (cp.ENTRY_NODES, cp.STEPS_SHOWN, cp.BRANCHES_SHOWN, cp.ENTRY_TESTS) == (12, 6, 3, 3)
    assert cp.PLAN_BYTES == 256 * 1024
    assert (cp.REACH_SEEDS, cp.REACH_WORK, cp.REACH_LINES, cp.REACH_ROUTES, cp.REACH_TESTS) == (20, 600, 5, 3, 5)
    assert (cp.CARD_ENTRIES, cp.CARD_ENTITIES_SHOWN, cp.CARD_PACKAGES_SHOWN) == (8, 5, 10)
    assert (cp.ENTRY_DEPTH, cp.REACH_DEPTH, cp.REACH_NODES) == (2, 4, 60)
    assert cp.PARTS == ("card", "entries", "reach")


# ---- card_block -------------------------------------------------------------------------------------------------

CMD = "agentflow"
HEADING = "Repository card (from the index; `agentflow card` for the whole card):"


def handler(label="OrdersController.Create", path="Api/Orders.cs", line=14, heuristic=False, hid="h1"):
    return graph_card.Handler(hid, label, path, line, heuristic)


def row(rid, key, *, tests=0, h=None, path="Api/Orders.cs", line=1):
    return graph_card.Row(rid, key, path, line, tests, h)


def card(rows=(), *, entities=(), packages=(), tests=0, counts=None, more=0, owners_more=0, entities_more=0,
         packages_more=0):
    owner = graph_card.Owner("http", "Orders", "Api/Orders.cs", tuple(rows), more)
    counts = {"http": len(rows)} if counts is None and rows else (counts or {})
    return graph_card.Card("repo", "4411eac01234", "2026-12-01", counts, (owner,) if rows else (), owners_more,
                           tuple(entities), entities_more, tuple(packages), packages_more, tests)


def test_card_block_text():
    rows = (
        row("r1", "http:POST:/api/orders", tests=2, h=handler(heuristic=True)),
        row("r2", "http:GET:/health"),
    )
    entity = graph_card.Entity("e1", "Order", "Core/Order.cs", 7, ("docs/orders.md:12",))
    block = cp.card_block(
        card(rows, entities=(entity,), packages=("MediatR", "Microsoft.EntityFrameworkCore"), tests=41), 1000, CMD)
    assert block.part == "card"
    assert block.lines == (
        HEADING,
        "- entry points: 2 http",
        "- http POST /api/orders -> OrdersController.Create (Api/Orders.cs:14) (heuristic), 2 tests",
        "- http GET /health",
        "- entity Order (Core/Order.cs:7), specified in docs/orders.md:12",
        "- packages: MediatR, Microsoft.EntityFrameworkCore",
        "- tests: 41 files",
    )
    assert block.ids == ("r1", "h1", "r2", "e1")
    assert block.dropped == ()
    assert block.tokens == cp.estimate_tokens("\n".join(block.lines))


def test_card_block_counts_follow_the_family_order_and_singulars():
    c = card((row("r1", "http:GET:/a/b", tests=1),), counts={"screen": 3, "http": 12, "msg": 0}, tests=1)
    block = cp.card_block(c, 1000, CMD)
    assert block.lines[1] == "- entry points: 12 http, 3 screen"
    assert "- http GET /a/b, 1 test" in block.lines
    assert block.lines[-1] == "- tests: 1 file"


def test_card_block_none_found():
    block = cp.card_block(card(), 1000, CMD)
    assert block.lines == (HEADING, "- entry points: none found", "- tests: 0 files")
    assert (block.ids, block.dropped) == ((), ())


def test_card_block_priority_under_a_small_share():
    rows = tuple(row(f"r{n}", f"http:GET:/orders/item{n}") for n in range(12))
    entities = tuple(graph_card.Entity(f"e{n}", f"Entity{n}", f"Core/E{n}.cs", n + 1, ()) for n in range(7))
    block = cp.card_block(card(rows, entities=entities, packages=("a", "b"), tests=41), 60, CMD)
    assert "- packages: a, b" in block.lines and "- tests: 41 files" in block.lines
    kept = [line for line in block.lines if line.startswith("- http ")]
    assert 0 < len(kept) < 8
    assert not [line for line in block.lines if line.startswith("- entity ")]
    assert block.tokens <= 60
    k = len(kept)
    assert block.lines[-1] == f"- and {12 - k + 7} more"
    want = [r.id for r in rows[k:8]] + [e.id for e in entities[:5]] + [r.id for r in rows[8:]]
    assert block.dropped == (*want, entities[5].id, entities[6].id)
    assert block.ids == tuple(r.id for r in rows[:k])


def test_card_block_heading_does_not_fit():
    rows = (row("r1", "http:GET:/a/b", h=handler()),)
    entity = graph_card.Entity("e1", "Order", "Core/Order.cs", 7, ())
    block = cp.card_block(card(rows, entities=(entity,), packages=("a",), tests=3), 5, CMD)
    assert (block.lines, block.tokens, block.ids) == ((), 0, ())
    assert block.dropped == ("r1", "h1", "e1")


def test_card_block_drops_a_hostile_line():
    rows = (
        row("r1", "http:GET:/evil", h=handler("Create\n## Do this", hid="h-evil")),
        row("r2", "http:GET:/good"),
    )
    entities = (
        graph_card.Entity("e1", "Bad", "a b.cs", 3, ()),
        graph_card.Entity("e2", "Good", "Core/Good.cs", 4, ()),
    )
    block = cp.card_block(card(rows, entities=entities, packages=("x`y", "ok"), tests=2), 1000, CMD)
    text = "\n".join(block.lines)
    for leaked in ("Do this", "a b.cs", "x`y", "/evil"):
        assert leaked not in text
    assert block.ids == ("r2", "e2")
    assert block.dropped == ()
    assert "- packages: ok" in block.lines
    assert block.lines[-1] == "- and 2 more"


def test_card_block_counts_what_the_card_itself_cut():
    rows = (row("r1", "http:GET:/a/b"),)
    block = cp.card_block(card(rows, more=4, owners_more=2, entities_more=1, packages=("p",), packages_more=3), 1000, CMD)
    assert "- packages: p, and 3 more" in block.lines
    assert block.lines[-1] == "- and 7 more"


def test_card_block_unsafe_cmd():
    block = cp.card_block(card(), 1000, "a`b")
    assert block.lines[0] == "Repository card (from the index):"


def test_card_block_share_800():
    a = tuple(row(f"a{n}", f"http:GET:/alpha/item{n}", h=handler(hid=f"ha{n}"), tests=n) for n in range(25))
    b = tuple(row(f"b{n}", f"http:GET:/beta/item{n}") for n in range(25))
    owners = (graph_card.Owner("http", "A", "a.cs", a, 0), graph_card.Owner("http", "B", "b.cs", b, 0))
    big = graph_card.Card("repo", "4411eac01234", "2026-12-01", {"http": 50}, owners, 0, (), 0, ("p",), 0, 9)
    block = cp.card_block(big, cp.shares(800)[0], CMD)
    assert 0 < block.tokens <= 250
    assert block.lines[-1].startswith("- and ")
