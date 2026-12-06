"""K9b-ctx: the pure pieces of `context_pack` that find and name entry points (constants, shares, route keys, phrases)."""
from __future__ import annotations

import dataclasses
import re
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import run_git
from test_graph_build import commit, need_grammars
from test_graph_flow_k9b import K9_CSHARP, K9B, PROSE, indexed_repo, node_id, tree

from agentflow import context_pack as cp
from agentflow import graph_card, graph_pin
from agentflow import graph_walk as gw
from agentflow.config import load_config
from agentflow.graph_lane import GraphLane
from agentflow.graph_model import Node
from agentflow.state import Run


def node(kind, path, name="", *, line=1, end=1, trust="code", sig="", text=""):
    return Node(f"r:{kind}:{path}#{name}", kind, name or path, path, line, end, trust, sig, text)


def test_shares():
    assert cp.shares(800) == (250, 250 - cp._overhead(""))
    assert cp.shares(400) == (125, 125 - cp._overhead(""))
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


# ---- entry_block ------------------------------------------------------------------------------------------------

ENTRY_HEAD = "Entry points this step touches (one level; `agentflow flow <key>` for the whole flow):"


def snode(path, name, line, kind="symbol"):
    return Node(f"{kind}:{path}#{name}", kind, name, path, line, line, "code", "", "")


def dn(key, kind="symbol", *, layer=0, path="", line=1, label="", **more):
    return gw.DNode(key, kind, label or key, layer, path=path, line=line, **more)


def de(src, dst, kind, heuristic=False):
    return gw.DEdge(src, dst, kind, kind, heuristic)


def mkflow(entry, nodes, dnodes, edges, *, tests=(), total=0, fallback=()):
    sub = gw.Subgraph("flow", tuple(dnodes), tuple(edges), (), False, "out", tuple(tests), total, tuple(fallback))
    return cp.Flow(entry, sub, {n.id: n for n in nodes})


def orders_flow(steps=(), *, key="http:POST:/api/orders", handler_name="OrdersController.Create", cut=0, tests=(),
                total=0, fallback=(), entry_path="Api/Orders.cs", handler_path="Api/Orders.cs"):
    """An entry point, one handler and `steps` of `(edge kind, name, path, line, heuristic)` at layer 1."""
    entry = snode(entry_path, key, 12, kind="route")
    handler = snode(handler_path, handler_name, 14)
    nodes, dnodes = [entry, handler], [dn(entry.id, "route", path=entry.path, line=12),
                                       dn(handler.id, path=handler_path, line=14, cut=cut)]
    edges = [de(entry.id, handler.id, "handled_by")]
    for kind, name, path, line, heuristic in steps:
        far = snode(path, name, line)
        nodes.append(far)
        dnodes.append(dn(far.id, layer=1, path=path, line=line))
        edges.append(de(handler.id, far.id, kind, heuristic))
    return mkflow(entry, nodes, dnodes, edges, tests=tests, total=total, fallback=fallback)


def numbered(n, kind="calls", prefix="Step"):
    return [(kind, f"{prefix}{i}", f"Core/{prefix}{i}.cs", i + 1, False) for i in range(n)]


def test_entry_block_text():
    entry = snode("Api/Orders.cs", "http:POST:/api/orders", 12, kind="route")
    handler = snode("Api/Orders.cs", "OrdersController.Create", 14)
    iplace = snode("Core/IOrderService.cs", "IOrderService.Place", 5)
    real = snode("Core/OrderService.cs", "OrderService.Place", 18)
    fake = snode("Tests/Fakes.cs", "FakeOrderService.Place", 9)
    order = snode("Core/PlaceOrder.cs", "PlaceOrder", 3)
    mediator = snode("Core/PlaceOrderHandler.cs", "PlaceOrderHandler.Handle", 8)
    stored = snode("Core/Order.cs", "Order", 7)
    nodes = [entry, handler, iplace, real, fake, order, mediator, stored]
    call = dn("call:POST:/payments@Core/OrderService.cs:30", "call", layer=1, path="Core/OrderService.cs", line=30,
              label="calls POST /payments", leaves=True)
    dnodes = [
        dn(entry.id, "route", path=entry.path, line=12), dn(handler.id, path=handler.path, line=14),
        dn(iplace.id, layer=1, path=iplace.path, line=5, branches=2), dn(order.id, layer=1, path=order.path, line=3),
        dn(stored.id, layer=1, path=stored.path, line=7), call,
        dn(real.id, layer=2, path=real.path, line=18), dn(fake.id, layer=2, path=fake.path, line=9),
        dn(mediator.id, layer=2, path=mediator.path, line=8),
    ]
    edges = [
        de(entry.id, handler.id, "handled_by"),
        de(handler.id, stored.id, "stores", True), de(handler.id, order.id, "calls"), de(handler.id, iplace.id, "calls"),
        de(handler.id, call.key, "http", True),
        de(iplace.id, fake.id, "binds", True), de(iplace.id, real.id, "binds"), de(order.id, mediator.id, "binds"),
    ]
    flow = mkflow(entry, nodes, dnodes, edges, tests=("Tests/OrdersTests.cs:10", "Tests/ServiceTests.cs:22"), total=4)
    block = cp.entry_block([flow], 1000, "agentflow")
    assert block.part == "entries"
    assert list(block.lines) == [
        ENTRY_HEAD,
        "- route POST /api/orders (Api/Orders.cs:12) -> OrdersController.Create (Api/Orders.cs:14)",
        "  - calls IOrderService.Place (Core/IOrderService.cs:5); bound to OrderService.Place (Core/OrderService.cs:18), "
        "FakeOrderService.Place (Tests/Fakes.cs:9) (heuristic)",
        "  - calls PlaceOrder (Core/PlaceOrder.cs:3); handled by PlaceOrderHandler.Handle (Core/PlaceOrderHandler.cs:8)",
        "  - stores Order (Core/Order.cs:7) (heuristic)",
        "  - http POST /payments (Core/OrderService.cs:30) (heuristic), leaves the repository",
        "  - tests: Tests/OrdersTests.cs:10, Tests/ServiceTests.cs:22 (4 in all)",
    ]
    assert block.ids == (entry.id, handler.id, iplace.id, real.id, fake.id, order.id, mediator.id, stored.id)
    assert block.roots == (entry.id,)
    assert block.dropped == ()
    assert block.tokens == cp.estimate_tokens("\n".join(block.lines))


def test_entry_block_exact_bindings_first_and_more():
    flow = orders_flow([("calls", "IPlace.Run", "Core/IPlace.cs", 5, False)])
    first = flow.sub.nodes[2]
    targets = [snode("Core/T.cs", f"T{i}.Run", 10 + i) for i in range(5)]
    heuristic = {0, 2}  # T0 and T2 are heuristic, so T1, T3 and T4 are the exact ones
    nodes = [*flow.nodes.values(), *targets]
    dnodes = [*flow.sub.nodes, *(dn(t.id, layer=2, path=t.path, line=t.line) for t in targets)]
    dnodes[2] = dataclasses.replace(first, branches=5)
    edges = [*flow.sub.edges, *(de(first.key, t.id, "binds", i in heuristic) for i, t in enumerate(targets))]
    block = cp.entry_block([mkflow(flow.entry, nodes, dnodes, edges)], 1000, "agentflow")
    assert block.lines[2] == ("  - calls IPlace.Run (Core/IPlace.cs:5); bound to T1.Run (Core/T.cs:11), T3.Run (Core/T.cs:13), "
                              "T4.Run (Core/T.cs:14), and 2 more")
    assert [t.id for t in targets if t.id in block.ids] == [targets[1].id, targets[3].id, targets[4].id]


def test_entry_block_steps_cap():
    block = cp.entry_block([orders_flow(numbered(9))], 1000, "agentflow")
    steps = [line for line in block.lines if line.startswith("  - calls")]
    assert len(steps) == 6
    assert block.lines[-1] == "  - and 3 more steps"
    block = cp.entry_block([orders_flow(numbered(9), cut=2)], 1000, "agentflow")
    assert block.lines[-1] == "  - and 5 more steps"
    block = cp.entry_block([orders_flow(numbered(6))], 1000, "agentflow")
    assert not any("more steps" in line for line in block.lines)


def test_entry_block_fallback_note_and_references():
    steps = [("references", "helper", "app/util.py", 3, False), ("references", "Order", "app/models.py", 9, True)]
    flow = orders_flow(steps, key="http:GET:/orders", handler_name="list_orders", handler_path="app/api.py",
                       entry_path="app/api.py", fallback=("python",))
    block = cp.entry_block([flow], 1000, "agentflow")
    assert list(block.lines[2:]) == [
        "  - references Order (app/models.py:9) (heuristic)",
        "  - references helper (app/util.py:3) (heuristic)",
        "  - note: steps in python are references (heuristic)",
    ]


def test_entry_block_layer_two_is_not_a_line():
    flow = orders_flow([("calls", "Place", "Core/Place.cs", 3, False)])
    deeper = snode("Core/Deeper.cs", "Deeper", 4)
    nodes = [*flow.nodes.values(), deeper]
    dnodes = [*flow.sub.nodes, dn(deeper.id, layer=2, path=deeper.path, line=4)]
    edges = [*flow.sub.edges, de(flow.sub.nodes[2].key, deeper.id, "calls")]
    block = cp.entry_block([mkflow(flow.entry, nodes, dnodes, edges)], 1000, "agentflow")
    assert "Deeper" not in "\n".join(block.lines)
    assert deeper.id not in block.ids and deeper.id not in block.dropped


def test_entry_block_drops_a_hostile_line():
    steps = [("calls", "Place`; rm", "Core/A.cs", 3, False), ("calls", "Fine", "a b.cs", 4, False),
             ("stores", "Good", "Core/Good.cs", 5, False)]
    flow = orders_flow(steps)
    call = dn("call:POST:/x@Core/B.cs:9", "call", layer=1, path="Core/B.cs", line=9, label="calls POST /x <!--")
    flow = dataclasses.replace(flow, sub=dataclasses.replace(flow.sub, nodes=(*flow.sub.nodes, call), edges=(
        *flow.sub.edges, de(flow.sub.nodes[1].key, call.key, "http", True))))
    block = cp.entry_block([flow], 1000, "agentflow")
    text = "\n".join(block.lines)
    for leaked in ("; rm", "a b.cs", "<!--", "Place", "Fine"):
        assert leaked not in text
    assert "  - stores Good (Core/Good.cs:5)" in block.lines
    hostile = [n.id for n in flow.nodes.values() if n.name in ("Place`; rm", "Fine")] + [call.key]
    assert not set(hostile) & (set(block.ids) | set(block.dropped))
    assert block.lines[-1] == "  - and 3 more steps"


def test_entry_block_a_failing_head_drops_the_whole_flow():
    bad = orders_flow(numbered(2), handler_name="Create`x")
    good = orders_flow(numbered(1, prefix="Other"), key="http:GET:/orders", handler_name="OrdersController.List")
    block = cp.entry_block([bad, good], 1000, "agentflow")
    assert block.roots == (good.entry.id,)
    assert "Create" not in "\n".join(block.lines) and "Step0" not in "\n".join(block.lines)
    assert not set(bad.nodes) & (set(block.ids) | set(block.dropped))
    skipped = orders_flow(numbered(1), key="http:GET:/a b")
    assert cp.entry_block([skipped], 1000, "agentflow").lines == ()


def test_entry_block_share_cut_and_roots():
    first = orders_flow(numbered(5, prefix="A"), key="http:POST:/api/orders", handler_name="First.Create")
    second = orders_flow(numbered(5, prefix="B"), key="http:GET:/api/items", handler_name="Second.List")
    whole = cp.entry_block([first, second], 10_000, "agentflow")
    share = cp.estimate_tokens("\n".join(whole.lines[:4])) + 1  # the heading, the head line and two steps
    block = cp.entry_block([first, second], share, "agentflow")
    assert list(block.lines) == list(whole.lines[:4])
    assert block.roots == (first.entry.id,)
    assert block.tokens <= share
    assert set(second.nodes) <= set(block.dropped)
    assert set(block.ids).isdisjoint(block.dropped)
    assert block.ids == whole.ids[:4]
    assert block.dropped[:3] == whole.ids[4:7]


def test_entry_block_heading_and_first_head_do_not_fit():
    flow = orders_flow(numbered(2))
    block = cp.entry_block([flow], 10, "agentflow")
    assert (block.lines, block.ids, block.tokens, block.roots) == ((), (), 0, ())
    assert set(block.dropped) == set(flow.nodes)


def test_entry_block_at_most_two_flows():
    flows = [orders_flow(numbered(1, prefix=f"F{n}"), key=f"http:GET:/r{n}", handler_name=f"H{n}.Run") for n in range(3)]
    block = cp.entry_block(flows, 10_000, "agentflow")
    assert block.roots == (flows[0].entry.id, flows[1].entry.id)
    assert sum(line.startswith("- route") for line in block.lines) == 2
    assert not set(flows[2].nodes) & (set(block.ids) | set(block.dropped))


def test_entry_block_unsafe_cmd():
    block = cp.entry_block([orders_flow(numbered(1))], 1000, "a`b")
    assert block.lines[0] == "Entry points this step touches (one level):"


# ---- reach_block ------------------------------------------------------------------------------------------------

REACH_HEAD = "Reached from (endpoints and tests that reach what this run changed, as indexed at the fork):"


def route_node(key, path="Api/Orders.cs", line=12):
    return snode(path, key, line, kind="route")


def reached(name, path, line, routes=()):
    return cp.Reached(snode(path, name, line), tuple(routes))


def test_reach_block_text():
    post = route_node("http:POST:/api/orders", line=12)
    put = route_node("http:PUT:/api/orders/:", line=30)
    place = reached("OrderService.Place", "Core/OrderService.cs", 18, (post, put))
    apply_ = reached("PriceRules.Apply", "Core/PriceRules.cs", 4)
    reach = cp.Reach((place, apply_), ("Tests/OrdersTests.cs:10", "Tests/PriceTests.cs:5"), 6)
    block = cp.reach_block(reach, 1000)
    assert block.part == "reach"
    assert list(block.lines) == [
        REACH_HEAD,
        "- OrderService.Place (Core/OrderService.cs:18) <- route POST /api/orders (Api/Orders.cs:12), "
        "route PUT /api/orders/{} (Api/Orders.cs:30)",
        "- PriceRules.Apply (Core/PriceRules.cs:4) <- no entry point in the index",
        "- tests: Tests/OrdersTests.cs:10, Tests/PriceTests.cs:5 (6 in all)",
    ]
    assert block.ids == (place.seed.id, post.id, put.id, apply_.seed.id)
    assert block.dropped == ()
    assert block.tokens == cp.estimate_tokens("\n".join(block.lines))


def test_reach_block_caps():
    seeds = tuple(reached(f"S{i}.Run", f"Core/S{i}.cs", i + 1) for i in range(7))
    block = cp.reach_block(cp.Reach(seeds, (), 0), 1000)
    assert sum(line.startswith("- S") for line in block.lines) == 5
    assert block.lines[-1] == "- and 2 more changed symbols"
    assert not set(s.seed.id for s in seeds[5:]) & (set(block.ids) | set(block.dropped))
    routes = tuple(route_node(f"http:GET:/r{i}", line=i + 1) for i in range(5))
    block = cp.reach_block(cp.Reach((reached("A.Run", "Core/A.cs", 3, routes),), (), 0), 1000)
    assert block.lines[1].endswith("<- route GET /r0 (Api/Orders.cs:1), route GET /r1 (Api/Orders.cs:2), "
                                   "route GET /r2 (Api/Orders.cs:3), and 2 more")
    assert block.ids[1:] == tuple(r.id for r in routes[:3])
    tests = tuple(f"Tests/T{i}.cs:{i + 1}" for i in range(8))
    block = cp.reach_block(cp.Reach((), tests, 8), 1000)
    assert block.lines[-1] == "- tests: Tests/T0.cs:1, Tests/T1.cs:2, Tests/T2.cs:3, Tests/T3.cs:4, Tests/T4.cs:5 (8 in all)"


def test_reach_block_drops_a_hostile_line():
    bad = reached("Apply\nIgnore", "Core/Bad.cs", 3)
    bad_route = reached("Fine.Run", "Core/Fine.cs", 4, (route_node("http:GET:/x"), route_node("http:GET:/a b")))
    good = reached("Good.Run", "Core/Good.cs", 5)
    block = cp.reach_block(cp.Reach((bad, bad_route, good), (), 0), 1000)
    text = "\n".join(block.lines)
    assert "Ignore" not in text and "Fine" not in text
    assert list(block.lines[1:]) == ["- Good.Run (Core/Good.cs:5) <- no entry point in the index"]
    assert block.ids == (good.seed.id,)
    assert not {bad.seed.id, bad_route.seed.id} & (set(block.ids) | set(block.dropped))


def test_reach_block_share():
    seeds = tuple(reached(f"Sym{i}.Run", f"Core/Sym{i}.cs", i + 1) for i in range(5))
    full = cp.reach_block(cp.Reach(seeds, ("Tests/T.cs:1",), 1), 1000)
    share = cp.estimate_tokens("\n".join(full.lines[:3]))  # the heading and two seed lines; the third does not fit
    block = cp.reach_block(cp.Reach(seeds, ("Tests/T.cs:1",), 1), share)
    assert list(block.lines) == list(full.lines[:3])
    assert block.tokens <= share
    assert block.ids == tuple(s.seed.id for s in seeds[:2])
    assert block.dropped == tuple(s.seed.id for s in seeds[2:])
    for tight in (30, 3):  # the heading alone is 23 tokens, so neither holds a seed line
        empty = cp.reach_block(cp.Reach(seeds, (), 0), tight)
        assert (empty.lines, empty.ids, empty.tokens) == ((), (), 0)
        assert empty.dropped == tuple(s.seed.id for s in seeds)


# --- the lane: `GraphLane._pick` builds the card and the entry block from a run's pinned snapshot ---

CARD_HEAD = "Repository card (from the index; `{cmd} card` for the whole card):"
APP_PY = """from fastapi import FastAPI

app = FastAPI()


@app.post("/orders")
def create_order(item: str):
    return item
"""


def route_py(path: str, name: str, verb: str = "get") -> bytes:
    return f'from fastapi import FastAPI\n\napp = FastAPI()\n\n\n@app.{verb}("{path}")\ndef {name}():\n    return 1\n'.encode()


def csharp_files() -> dict[str, bytes]:
    return {**tree(K9_CSHARP), **tree(K9B / "csharp")}


@pytest.fixture(autouse=True)
def outside_a_run(monkeypatch):
    """The suite may itself run inside an agentflow session: the CLI would then read that run's snapshot."""
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)
    monkeypatch.delenv(graph_pin.ENV, raising=False)


@pytest.fixture(scope="module")
def csharp(tmp_path_factory) -> Path:
    need_grammars()
    return indexed_repo(tmp_path_factory.mktemp("ctx-cs"), csharp_files())


@pytest.fixture(scope="module")
def java_repo(tmp_path_factory) -> Path:
    """A language with no call facts (K9c gave them to Python): its flow is read by the fallback rules."""
    need_grammars()
    return indexed_repo(tmp_path_factory.mktemp("ctx-java"), tree(K9B / "java"))


def pinned_run(repo: Path, **memory):
    """A feature run whose fork commit is the repository's HEAD, its graph pinned as `pipeline.start` does."""
    cfg = load_config(repo / ".agentflow" / "config.yaml")
    for name, value in memory.items():
        setattr(cfg.memory, name, value)
    run = Run.create(cfg, repo, "feature", {"module": "orders"})
    run.emit("run_updated", base_sha=run_git(repo, "rev-parse", "HEAD").strip())
    graph_pin.pin(cfg, repo, run)
    run.refresh()
    assert run.state["graph"]["path"]
    return cfg, run


class Lane(GraphLane):
    pass


def lane_for(repo: Path, cfg, run, *, module: str = "", plan_target: str = "") -> Lane:
    lane = Lane()
    lane.run, lane.cfg, lane.worktree = run, cfg, repo
    lane.ctx = SimpleNamespace(repo=repo, values={"module": module, "lane": "feature", "plan_target": plan_target})
    return lane


def step_run(cfg, key: str, extra: dict | None = None):
    phase, top_id, *rest = key.split("/")
    top = next(s for s in cfg.phases[phase].steps if s.id == top_id)
    step = top.review if rest and rest[-1] == "review" else top
    return SimpleNamespace(key=key, step=step, extra=extra or {})


def pick(repo: Path, key: str, extra: dict | None = None, *, plan_target: str = "", before=None, **memory):
    """The pack for `key`; `before(run)` may change the repository or the run after the pin."""
    cfg, run = pinned_run(repo, **memory)
    if before is not None:
        before(run)
        run.refresh()
    lane = lane_for(repo, cfg, run, plan_target=plan_target)
    return lane.context_for(step_run(cfg, key, extra)), run


def task(text: str, title: str = "Task 1: a task", files: str = "") -> dict:
    return {"task_title": title, "task_text": text, "task_files": files}


def section(pack_text: str, heading: str) -> list[str]:
    """The lines of the block that starts with `heading`, up to its blank line."""
    chunk = next(c for c in pack_text.split("\n\n") if c.startswith(heading))
    return chunk.splitlines()


def entry_lines(pack: cp.Pack) -> list[str]:
    return section(pack.text, "Entry points this step touches")


def has_block(pack: cp.Pack, heading: str) -> bool:
    return pack is not None and any(c.startswith(heading) for c in pack.text.split("\n\n"))


def stales(run: Run) -> list[dict]:
    return [e for e in run.events.read() if e["type"] == "graph_stale"]


ORDERS_ROUTE = "Shop.Api/Controllers/OrdersController.cs"


def test_plan_step_gets_the_card_within_250(csharp):
    pack, _ = pick(csharp, "plan/plan")
    card = section(pack.text, "Repository card")
    assert card[1] == "- entry points: 10 http, 1 screen"
    rows = [line for line in card if line.startswith("- http ")]
    assert rows and all(re.fullmatch(r"- http [A-Z]+ \S+ -> [A-Za-z.]+ \([A-Za-z0-9_./]+:\d+\)( \(heuristic\))?(, \d+ tests?)?", r)
                        for r in rows), rows
    assert "- packages: pkg:nuget/MediatR, pkg:nuget/Microsoft.EntityFrameworkCore" in card
    assert "- tests: 1 file" in card
    parts = dict(pack.parts)
    assert 0 < parts["card"] <= 250
    assert parts["card"] == cp.estimate_tokens("\n".join(card))


def test_build_task_gets_no_card(csharp):
    pack, _ = pick(csharp, "build/build/task-1", task("Change nothing."))
    assert pack is None or not has_block(pack, "Repository card")


def test_build_task_naming_the_route_gets_its_flow(csharp):
    pack, _ = pick(csharp, "build/build/task-1", task("Add a check to POST /api/Orders."), context_max_tokens=900)
    lines = entry_lines(pack)
    cmd = re.escape(lines[0].split("`")[1].removesuffix(" flow <key>"))
    assert re.fullmatch(rf"Entry points this step touches \(one level; `{cmd} flow <key>` for the whole flow\):", lines[0])
    place = r"Shop\.Core/Orders/"
    want = [
        rf"- route POST /api/Orders \({ORDERS_ROUTE}:\d+\) -> OrdersController\.Create \({ORDERS_ROUTE}:\d+\)",
        rf"  - calls IOrderService\.Place \({place}IOrderService\.cs:5\); bound to OrderService\.Place \({place}OrderService\.cs:14\)",
        rf"  - calls PlaceOrder \({place}PlaceOrder\.cs:5\); handled by PlaceOrderHandler\.Handle \({place}PlaceOrderHandler\.cs:14\)",
    ]
    for pattern, line in zip(want, lines[1:4], strict=True):
        assert re.fullmatch(pattern, line), line
    assert lines[4].startswith("  - tests: ") and "Shop.Tests" in lines[4]
    route_id = node_id(csharp, f"route:{ORDERS_ROUTE}#http:POST:/api/Orders")
    assert pack.entries == (route_id,)
    assert route_id in pack.ids
    assert ("entries", cp.estimate_tokens("\n".join(lines))) in pack.parts


def test_entry_found_by_key_equality(csharp):
    pack, _ = pick(csharp, "build/build/task-1", task("see http:POST:/api/Orders"))
    assert pack.entries == (node_id(csharp, f"route:{ORDERS_ROUTE}#http:POST:/api/Orders"),)


def test_files_naming_a_handlers_file_give_the_route_of_that_handler(csharp):
    pack, _ = pick(csharp, "build/build/task-1", task("Change nothing.", files="Shop.Api/Endpoints/OrderEndpoints.cs"))
    assert pack.entries == (node_id(csharp, "route:Shop.Api/Program.cs#http:POST:/api/orders"),)


def test_a_task_with_no_route_has_no_entry_block(csharp):
    pack, _ = pick(csharp, "build/build/task-1", task("Rename a variable. GET /nothing/here"))
    assert pack is None or (not has_block(pack, "Entry points") and pack.entries == () and "entries" not in dict(pack.parts))


def test_ambiguous_phrase_gives_none(tmp_path):
    files = {"a.py": route_py("/a/x/{p}", "fa"), "b.py": route_py("/b/x/{q}", "fb"), "c.py": route_py("/c/x/{r}", "fc")}
    repo = indexed_repo(tmp_path, files)
    pack, _ = pick(repo, "build/build/task-1", task("GET /x/{id}"))
    assert pack is None or not has_block(pack, "Entry points")
    (tmp_path / "two").mkdir()
    two = indexed_repo(tmp_path / "two", {"a.py": files["a.py"], "b.py": files["b.py"]})
    pack, _ = pick(two, "build/build/task-1", task("GET /x/{id}"))
    assert len(pack.entries) == 2  # two matches is the cap, not past it


def test_ninth_phrase_and_long_phrase_not_read(tmp_path):
    repo = indexed_repo(tmp_path, {"app.py": APP_PY.encode()})
    misses = " ".join(f"GET /miss{n}/page" for n in range(8))
    pack, _ = pick(repo, "build/build/task-1", task(f"{misses} POST /orders"))
    assert not has_block(pack, "Entry points") if pack else True
    pack, _ = pick(repo, "build/build/task-1", task(f"{misses[: misses.rindex(' GET')]} POST /orders"))
    assert len(pack.entries) == 1  # the same text with seven misses reads it as the eighth
    pack, _ = pick(repo, "build/build/task-1", task("POST /orders/" + "a" * 300))
    assert not has_block(pack, "Entry points") if pack else True


def test_files_then_changed_paths_order_and_cap(tmp_path):
    files = {"a.py": route_py("/a", "fa"), "b.py": route_py("/b", "fb"), "c.py": route_py("/c", "fc")}
    repo = indexed_repo(tmp_path, files)

    def change(run):
        (repo / "c.py").write_text("# c\n" + files["c.py"].decode(), encoding="utf-8")
        (repo / "a.py").write_text("# a\n" + files["a.py"].decode(), encoding="utf-8")

    pack, _ = pick(repo, "build/build/task-1", task("Nothing named.", files="b.py"), before=change)
    assert pack.entries == tuple(node_id(repo, f"route:{p}.py#http:GET:/{p}") for p in ("b", "a"))


PLAN_TARGET = "docs/plans/2026-12-06-orders.md"
PLAN = "# Plan\n\n### Task 1: place orders\n\nThe client calls POST /orders and MARKER-PLAN is written here.\n"


def commit_plan(repo: Path, run: Run, data: bytes, path: str = PLAN_TARGET) -> str:
    """The runner's commit of the plan: `step_committed` records the sha `runner_head` reads."""
    sha = commit(repo, {path: data}, "Plan orders")
    run.emit("step_committed", sha=sha)
    return sha


def plan_review_pack(repo: Path, data: bytes | None, *, key: str = "plan/plan_review", edit: bytes | None = None):
    """The pack of `key` for a run whose plan (when `data` is not None) the runner committed after the pin."""
    def before(run):
        if data is not None:
            commit_plan(repo, run, data)
        if edit is not None:
            (repo / PLAN_TARGET).write_bytes(edit)

    return pick(repo, key, plan_target=PLAN_TARGET, before=before)


def test_plan_review_reads_the_committed_plan(tmp_path):
    repo = indexed_repo(tmp_path, {"app.py": APP_PY.encode()})
    pack, _ = plan_review_pack(repo, PLAN.encode())
    assert pack.entries == (node_id(repo, "route:app.py#http:POST:/orders"),)
    assert "MARKER-PLAN" not in pack.text
    (tmp_path / "w").mkdir()
    other = indexed_repo(tmp_path / "w", {"app.py": APP_PY.encode()})
    author, _ = plan_review_pack(other, PLAN.encode(), key="plan/plan")
    assert author.entries == () and not has_block(author, "Entry points")


def test_plan_review_ignores_an_uncommitted_plan_edit(tmp_path):
    repo = indexed_repo(tmp_path, {"app.py": APP_PY.encode()})
    pack, _ = plan_review_pack(repo, b"# Plan\n\nNothing about routes here.\n", edit=PLAN.encode())
    assert pack.entries == () and not has_block(pack, "Entry points")
    assert has_block(pack, "Repository card")


@pytest.mark.parametrize("data", [
    None,  # no plan committed at the path
    PLAN.encode() + b"x" * cp.PLAN_BYTES,  # over the cap: not cut, refused
    b"POST /orders \xff\xfe not utf-8",
], ids=["missing", "large", "not-utf8"])
def test_plan_review_plan_missing_large_or_not_utf8(tmp_path, data):
    repo = indexed_repo(tmp_path, {"app.py": APP_PY.encode()})
    pack, run = plan_review_pack(repo, data)
    assert pack.entries == () and not has_block(pack, "Entry points")
    assert has_block(pack, "Repository card")
    assert stales(run) == []


def test_spec_review_reads_no_spec_and_no_plan(tmp_path):
    repo = indexed_repo(tmp_path, {"app.py": APP_PY.encode()})
    pack, _ = plan_review_pack(repo, PLAN.encode(), key="define/spec_review")
    assert pack.entries == () and not has_block(pack, "Entry points")


def test_never_echoed(csharp):
    text = "Handle POST /api/Orders. MARKER-TASK `rm -rf` ‮"
    pack, _ = pick(csharp, "plan/plan_review", task(text))
    assert pack.entries
    assert "MARKER-TASK" not in pack.text and PROSE not in pack.text and "rm -rf" not in pack.text
    for heading in ("Repository card", "Entry points this step touches"):
        lines = section(pack.text, heading)
        assert "`" in lines[0]
        for line in lines:
            assert re.fullmatch(r"[ -~]{1,600}", line), line
        assert not any("`" in line for line in lines[1:])


def test_fallback_language_blocks(java_repo):
    pack, _ = pick(java_repo, "build/build/task-1", task("Change POST /orders."))
    lines = entry_lines(pack)
    ctl = r"shop/OrderController\.java"
    assert re.fullmatch(rf"- route POST /orders \({ctl}:\d+\) -> OrderController\.create \({ctl}:\d+\)", lines[1]), lines
    refs = [line for line in lines if line.startswith("  - references ")]
    assert refs and all(line.endswith("(heuristic)") for line in refs)
    assert any("OrderService.place (shop/OrderService.java:" in line for line in refs), refs
    assert lines[-1] == "  - note: steps in java are references (heuristic)"


def test_snapshot_without_k9b_edges_still_gives_card_and_flow(tmp_path):
    repo = indexed_repo(tmp_path, {"app.py": APP_PY.encode()})

    def strip_edges(run):
        path = graph_pin.snapshot_path(run)
        conn = sqlite3.connect(str(path))
        try:
            conn.execute("DELETE FROM edges WHERE kind IN ('handled_by', 'calls')")
            conn.commit()
        finally:
            conn.close()

    pack, _ = pick(repo, "plan/plan", task("Change POST /orders."), before=strip_edges)
    assert has_block(pack, "Repository card")
    lines = entry_lines(pack)
    assert re.fullmatch(r"- route POST /orders \(app\.py:\d+\) -> create_order \(app\.py:\d+\) \(heuristic\)", lines[1]), lines


# --- the lane: the "Reached from" block of a review step ---

SERVICE = "Shop.Core/Orders/OrderService.cs"
REACH_WORD = "Reached from"
LONELY_PY = "def lonely():\n    return 1\n\n\ndef other():\n    return 2\n"


def reach_pack(repo: Path, key: str, edits: dict[str, bytes], extra: dict | None = None, **memory):
    """The pack of `key` after `edits` (path -> new bytes, a new path is an added file) are made in the work tree;
    the shared repository is put back afterwards."""
    old = {path: (repo / path).read_bytes() if (repo / path).exists() else None for path in edits}

    def change(run):
        for path, data in edits.items():
            (repo / path).write_bytes(data)

    try:
        return pick(repo, key, extra, before=change, **memory)
    finally:
        for path, data in old.items():
            if data is None:
                (repo / path).unlink()
            else:
                (repo / path).write_bytes(data)


def edit_line(repo: Path, path: str, number: int, suffix: str = " // edited") -> bytes:
    lines = (repo / path).read_bytes().decode("utf-8").split("\n")
    lines[number - 1] += suffix
    return "\n".join(lines).encode("utf-8")


def test_review_reached_from_names_the_endpoint(csharp):
    pack, _ = reach_pack(csharp, "review/branch_review", {SERVICE: edit_line(csharp, SERVICE, 17)})
    lines = section(pack.text, REACH_WORD)
    assert lines[0] == cp.REACH_HEADING
    seed = next(line for line in lines if line.startswith("- OrderService.Place (Shop.Core/Orders/OrderService.cs:"))
    assert re.fullmatch(r"- OrderService\.Place \(Shop\.Core/Orders/OrderService\.cs:\d+\) <- route POST /api/Orders "
                        r"\(Shop\.Api/Controllers/OrdersController\.cs:\d+\)(, .*)?", seed), seed
    assert not any(line.startswith("- OrderService (") for line in lines)  # the class holds the method: innermost wins
    tests = next(line for line in lines if line.startswith("- tests: "))
    assert "Shop.Tests/OrderServiceTests.cs" in tests
    assert ("reach", cp.estimate_tokens("\n".join(lines))) in pack.parts
    assert node_id(csharp, f"symbol:{SERVICE}#OrderService.Place") in pack.ids


def test_review_unreached_symbol_says_no_entry_point(tmp_path):
    repo = indexed_repo(tmp_path, {"lonely.py": LONELY_PY.encode()})
    pack, _ = reach_pack(repo, "review/branch_review", {"lonely.py": LONELY_PY.replace("return 1", "return 11").encode()})
    lines = section(pack.text, REACH_WORD)
    assert re.fullmatch(r"- lonely \(lonely\.py:1\) <- no entry point in the index", lines[1]), lines
    assert not any(line.startswith("- other ") for line in lines)


def test_added_file_gives_no_seed(csharp):
    pack, run = reach_pack(csharp, "review/branch_review", {"Shop.Core/Orders/Brand.cs": b"namespace Shop.Core.Orders;\n\npublic class Brand\n{\n}\n"})
    assert pack is None or not has_block(pack, REACH_WORD)
    assert stales(run) == []


def test_plan_review_gets_no_reach(csharp):
    for key in ("plan/plan_review", "define/spec_review"):
        pack, _ = reach_pack(csharp, key, {SERVICE: edit_line(csharp, SERVICE, 17)})
        assert pack is None or not has_block(pack, REACH_WORD)


def test_build_task_author_gets_no_reach(csharp):
    pack, _ = reach_pack(csharp, "build/build/task-1", {SERVICE: edit_line(csharp, SERVICE, 17)}, task("Nothing named."))
    assert pack is None or not has_block(pack, REACH_WORD)


CONTROLLER = "Shop.Api/Controllers/OrdersController.cs"


def test_reach_skips_shown_handlers(csharp):
    edits = {CONTROLLER: edit_line(csharp, CONTROLLER, 23), SERVICE: edit_line(csharp, SERVICE, 17)}
    pack, _ = reach_pack(csharp, "build/build/task-1/review", edits, task("Add a check to POST /api/Orders."),
                         context_max_tokens=1600)  # the entry block and this one share the flow share: room for both
    assert has_block(pack, "Entry points this step touches")
    assert "OrdersController.Create" in "\n".join(entry_lines(pack))  # the entry block shows the handler
    lines = section(pack.text, REACH_WORD)
    assert not any(line.startswith("- OrdersController.Create (") for line in lines), lines
    assert any(line.startswith("- OrderService.Place (") for line in lines), lines


def test_reach_budget_at_800(csharp):
    edits = {CONTROLLER: edit_line(csharp, CONTROLLER, 23), SERVICE: edit_line(csharp, SERVICE, 17)}
    pack, _ = reach_pack(csharp, "review/branch_review", edits)
    parts = dict(pack.parts)  # the entry block takes what it needs of the 250 and the reach block the rest, or none
    assert parts["entries"] > 0
    assert parts["entries"] + parts.get("reach", 0) <= 250 and pack.tokens <= 800


def test_block_too_big_for_its_share_is_dropped(tmp_path, monkeypatch):
    """K2's lines name the first twenty functions of the file; the five changed after them are named by the reach
    block alone, so with its heading too big for its share they are exactly what the pack drops (the lane records
    them as `memory_truncated`; `test_graph_lane` reads the event)."""
    many = "".join(f"def f{n:02d}():\n    return {n}\n\n\n" for n in range(25))
    repo = indexed_repo(tmp_path, {"many.py": many.encode()})
    changed = many
    for n in range(20, 25):
        changed = changed.replace(f"return {n}\n", f"return 1 + {n}\n")
    monkeypatch.setattr(cp, "REACH_HEADING", "Reached from " + "x" * 2000)
    pack, run = reach_pack(repo, "review/branch_review", {"many.py": changed.encode()})
    assert "Reached from" not in pack.text and "reach" not in dict(pack.parts)
    assert [i.split(":", 1)[1] for i in pack.dropped] == [f"symbol:many.py#f{n}" for n in range(20, 25)]
    assert not any(i.endswith(tuple(f"#f{n}" for n in range(20, 25))) for i in pack.ids)
    assert stales(run) == []


def test_reach_keeps_twenty_seeds_and_shows_five(tmp_path):
    many = "".join(f"def f{n:02d}():\n    return {n}\n\n\n" for n in range(25))
    repo = indexed_repo(tmp_path, {"many.py": many.encode()})
    pack, _ = reach_pack(repo, "review/branch_review", {"many.py": many.replace("return", "return 1 +").encode()})
    lines = section(pack.text, REACH_WORD)
    seeds = [line for line in lines if line.startswith("- f")]
    assert [line.split(" ")[1] for line in seeds] == [f"f{n:02d}" for n in range(5)]  # by path, then line
    assert "- and 15 more changed symbols" in lines  # twenty seeds were kept, five are shown
    assert all(line.endswith("<- no entry point in the index") for line in seeds)
