"""K9a-node end to end: one invented Node repository (`fixtures/graph/k9-node`, 25 files: NestJS and TypeScript, plain
JavaScript with Express and Koa, and a Next.js, React Router, Angular and Vue front end) built through `graph_build.build`
with real git and the real grammars, and its `handled_by`, `calls`, `inherits`, `binds`, `stores` and `renders` edges
compared with `expected_edges.yaml`.

The expected file is hand-written from the K9 spec and the plan, never from the code's output: a test that fails here names
a bug in the walkers or the resolver, not in the expected list. The precision and recall floors are Success criterion 2.
"""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest
import yaml
from conftest import PYTHON_CONFIG
from test_graph_build import build, make_repo, need_grammars, read
from test_graph_languages import edges_of, short

from agentflow import graph_store
from agentflow.config import GraphPolicy, load_config

ROOT = Path(__file__).parent / "fixtures" / "graph" / "k9-node"
EXPECTED = "expected_edges.yaml"
KINDS = ("handled_by", "calls", "inherits", "binds", "stores", "renders")
PRECISION_MIN = 1.0  # Success criterion 2: the measured shares, rounded down to 0.05 (plan, "Measurements")
RECALL_MIN = 1.0
HANDLER = re.compile(r"\$handler_[0-9]+")
PLAIN_JS = (".js", ".jsx", ".mjs", ".cjs")

Edge = tuple[str, str, str]  # (src, dst, confidence)


@pytest.fixture
def cfg():
    return dataclasses.replace(load_config(PYTHON_CONFIG), graph=GraphPolicy(enabled=True))


def fixture_files() -> dict[str, bytes]:
    return {p.relative_to(ROOT).as_posix(): p.read_bytes() for p in sorted(ROOT.rglob("*"))
            if p.is_file() and p.name not in (EXPECTED, ".DS_Store")}


def expected() -> dict:
    return yaml.safe_load((ROOT / EXPECTED).read_text(encoding="utf-8"))


def want(kind: str) -> list[Edge]:
    return [tuple(edge) for edge in expected()[kind]]


def built(tmp_path: Path, cfg, name: str = "repo") -> tuple[Path, list[tuple[str, str, str, str, str]]]:
    """The fixture repository, built, and its edges `(kind, src, dst, confidence, origin)`, sorted."""
    need_grammars()
    repo = make_repo(tmp_path, fixture_files(), name)
    result = build(repo, cfg, download=False)
    assert all(result.languages[lang] == "exact" for lang in ("typescript", "tsx", "javascript"))
    return repo, sorted(edges_of(repo))


def of_kind(edges, kind: str) -> list[Edge]:
    return sorted((src, dst, confidence) for k, src, dst, confidence, _ in edges if k == kind)


def has(edges, kind: str, src: str, dst: str) -> bool:
    return any(k == kind and s == src and d == dst for k, s, d, _, _ in edges)


def symbols(repo: Path) -> set[str]:
    """The id of each symbol node of the built store."""
    return {short(repo, node[0]) for node in read(repo, graph_store.dump)["nodes"] if short(repo, node[0]).startswith("symbol:")}


def test_the_fixture_is_small_and_its_expected_file_is_complete():
    assert len(fixture_files()) + 1 <= 30
    assert set(expected()) == {"language", "routes", *KINDS}
    for kind in KINDS:
        edges = want(kind)
        assert edges and len(set(edges)) == len(edges), kind
        assert all(len(edge) == 3 and edge[2] in ("exact", "heuristic") for edge in edges), kind


def test_the_route_keys(tmp_path, cfg):
    repo, edges = built(tmp_path, cfg)
    nodes = {short(repo, node[0]) for node in read(repo, graph_store.dump)["nodes"]}
    wanted = {f"route:{path}#{key}" for path, keys in expected()["routes"].items() for key in keys}
    assert {node for node in nodes if node.startswith("route:")} == wanted
    # `OrderView` fetches `/orders/${id}`: the HTTP route answers it, and no `screen:` key is ever matched by a call
    reached = {dst for k, _, dst, _, _ in edges if k == "references" and dst.startswith("route:")}
    assert "route:api/src/orders/orders.controller.ts#http:GET:/orders/:" in reached
    assert not [dst for dst in reached if "#screen:" in dst]


@pytest.mark.parametrize("kind", ["inherits", "binds", "stores", "renders"])
def test_inherits_binds_stores_renders_are_exact_sets(kind, tmp_path, cfg):
    _, edges = built(tmp_path, cfg)
    got = of_kind(edges, kind)
    assert len(got) == len(set(got))
    assert got == sorted(want(kind))


def shares(edges) -> tuple[float, float, int, int]:
    """`(precision, recall, heuristic count, name fallback count)` of the `calls` and `handled_by` edges against the
    expected ones. A fallback edge is a `heuristic` `calls` edge made in a plain JavaScript file."""
    found = [(k, src, dst, confidence, origin) for k, src, dst, confidence, origin in edges if k in ("calls", "handled_by")]
    expect = [(k, *edge) for k in ("calls", "handled_by") for edge in want(k)]
    exact = {edge[:4] for edge in found if edge[3] == "exact"}
    right = {edge for edge in expect if edge[3] == "exact"}
    pairs = {(k, src, dst) for k, src, dst, *_ in found}  # a heuristic edge counts as found
    precision = len(exact & right) / len(exact)
    recall = sum((k, src, dst) in pairs for k, src, dst, _ in expect) / len(expect)
    heuristic = [edge for edge in found if edge[3] == "heuristic"]
    fallback = [edge for edge in heuristic if edge[0] == "calls" and edge[4].endswith(PLAIN_JS)]
    return precision, recall, len(heuristic), len(fallback)


def test_handled_by_and_calls_precision_and_recall(tmp_path, cfg):
    _, edges = built(tmp_path, cfg)
    precision, recall, heuristic, fallback = shares(edges)
    print(f"\nK9a-node fixture: precision {precision:.3f}, recall {recall:.3f}, {heuristic} heuristic edges")
    print(f"K9a-node fixture: {fallback} name fallback edges, counted in the heuristic edges above")
    assert precision >= PRECISION_MIN
    assert recall >= RECALL_MIN


def test_the_wiring_is_followed(tmp_path, cfg):
    """Success criterion 5, as edges: each hop of a path from a controller to the code it reaches is one edge."""
    repo, edges = built(tmp_path, cfg)
    ids = symbols(repo)
    orders = "api/src/orders"
    show = f"symbol:{orders}/orders.controller.ts#OrdersController.show"
    find = f"symbol:{orders}/orders.port.ts#OrdersPort.find"
    port = f"symbol:{orders}/orders.port.ts#OrdersPort"
    service = f"symbol:{orders}/order.service.ts#OrderService"
    assert has(edges, "calls", show, find)  # through the injected, abstract `OrdersPort`
    assert find.startswith(port + ".")  # the method's owner type is the one that is bound
    assert has(edges, "binds", port, service)  # the owner type, bound to its implementation by the module
    assert f"{service}.find" in ids  # whose own method is the next hop
    create = f"symbol:{orders}/orders.controller.ts#OrdersController.create"
    command = f"symbol:{orders}/place-order.ts#PlaceOrder"
    handle = f"symbol:{orders}/place-order.handler.ts#PlaceOrderHandler.execute"
    assert has(edges, "calls", create, command)  # `new PlaceOrder(...)` in the command bus call
    assert has(edges, "binds", command, handle)  # the CQRS handler of that command
    assert handle in ids
    assert has(edges, "stores", f"{service}.place", f"symbol:{orders}/order.entity.ts#Order")  # `this.repo.save(...)`


def test_no_sibling_endpoint_leaks(tmp_path, cfg):
    """Success criterion 1, as edges: server.js holds an inline handler and a router mount, and the route is answered by
    the inline handler only, which is the source of the calls its body makes."""
    _, edges = built(tmp_path, cfg)
    server = "legacy/server.js"
    handled = [(src, dst, confidence) for k, src, dst, confidence, origin in edges if k == "handled_by" and origin == server]
    assert len(handled) == 1
    route, handler, confidence = handled[0]
    assert route == f"route:{server}#http:GET:/health" and confidence == "exact"
    assert HANDLER.fullmatch(handler.rpartition("#")[2]) and handler.startswith(f"symbol:{server}#")
    count = "symbol:legacy/cart.service.js#CartService.count"
    assert [(src, dst) for k, src, dst, _, _ in edges if k == "calls" and dst == count] == [(handler, count)]
    out_of_server = sorted((src, dst) for k, src, dst, _, origin in edges if k == "calls" and origin == server)
    assert out_of_server == [(handler, count)]  # a `new` at the top level is made in no definition, so it gives no edge
    # the sibling router of carts.routes.js: each route is answered by its own handler
    routes = sorted((src, dst) for k, src, dst, _, origin in edges if k == "handled_by" and origin == "legacy/carts.routes.js")
    assert routes == [("route:legacy/carts.routes.js#http:GET:/:", "symbol:legacy/carts.controller.js#CartsController.show"),
                      ("route:legacy/carts.routes.js#http:POST:/:/items", "symbol:legacy/carts.controller.js#CartsController.add")]


def test_the_fallback_is_marked(tmp_path, cfg):
    _, edges = built(tmp_path, cfg)
    add = "symbol:legacy/carts.controller.js#CartsController.add"
    out_of_add = [(dst, confidence) for k, src, dst, confidence, _ in edges if k == "calls" and src == add]
    assert out_of_add == [("symbol:legacy/cart.service.js#CartService.addItem", "heuristic")]  # `this.svc.addItem(...)`
    legacy = [(src, dst, confidence) for k, src, dst, confidence, origin in edges if k == "calls" and origin.startswith("legacy/")]
    exact = sorted(edge for edge in legacy if edge[2] == "exact")
    right = sorted(edge for edge in want("calls") if edge[2] == "exact" and edge[0].split("#")[0].split(":", 1)[1].startswith("legacy/"))
    assert exact == right  # a typed `svc.count()` and a `new` are exact; nothing exact comes from the fallback
    assert [edge for edge in legacy if edge[2] == "heuristic"] == [(add, "symbol:legacy/cart.service.js#CartService.addItem", "heuristic")]


def test_screens_reach_their_components(tmp_path, cfg):
    _, edges = built(tmp_path, cfg)
    page = "symbol:web/app/orders/[id]/page.tsx#OrderPage"
    view = "symbol:web/components/OrderView.tsx#OrderView"
    assert of_kind([e for e in edges if e[1] == "route:web/app/orders/[id]/page.tsx#screen:/orders/:"], "handled_by") == [
        ("route:web/app/orders/[id]/page.tsx#screen:/orders/:", page, "exact")]
    assert of_kind([e for e in edges if e[1] == page], "renders") == [(page, view, "exact")]
    for lazy in ("route:web/ng/app.routes.ts#screen:/reports", "route:web/vue/router.ts#screen:/home"):
        assert lazy.split("#")[1].startswith("screen:")
        assert not [e for e in edges if e[0] == "handled_by" and e[1] == lazy]  # `import()` and a `.vue` file are never followed
    assert has(edges, "handled_by", "route:web/ng/app.routes.ts#screen:/orders", "symbol:web/ng/app.routes.ts#OrderListComponent")


def test_the_index_is_the_same_twice(tmp_path, cfg, monkeypatch):
    """Success criterion 9, as rows: two builds into two state dirs hold the same edges of the six kinds."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state-one"))
    _, first = built(tmp_path, cfg, "one")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state-two"))
    _, second = built(tmp_path, cfg, "two")
    first, second = ([e for e in edges if e[0] in KINDS] for edges in (first, second))
    assert first and first == second
    assert {k for k, *_ in first} == set(KINDS)



def test_a_node_flow_has_no_fallback(tmp_path, cfg):
    from agentflow import graph_walk
    from agentflow.graph_walk import Target

    repo, _ = built(tmp_path, cfg)

    def run(conn):
        found = graph_walk.resolve(conn, "flow", "http:POST:/orders")
        assert isinstance(found, Target), found
        return graph_walk.flow(conn, found, 8, 60, None, "")

    sub = read(repo, run)
    assert sub.fallback == ()
    steps = {(e.kind, e.src.split("#")[-1], e.dst.split("#")[-1]): e.heuristic for e in sub.edges}
    assert steps[("handled_by", "http:POST:/orders", "OrdersController.create")] is False
    assert ("calls", "OrderService.place", "Order") in steps  # the entity, reached by the call chain
    assert not any(kind == "references" for kind, _, _ in steps)
