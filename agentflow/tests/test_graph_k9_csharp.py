"""K9a-cs end to end: one invented C# repository (`fixtures/graph/k9-csharp`, 23 files) built through `graph_build.build` with
real git and the real grammars, and its `handled_by`, `calls`, `inherits`, `binds`, `stores` and `renders` edges compared with
`expected_edges.yaml`.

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

ROOT = Path(__file__).parent / "fixtures" / "graph" / "k9-csharp"
EXPECTED = "expected_edges.yaml"
KINDS = ("handled_by", "calls", "inherits", "binds", "stores", "renders")
PRECISION_MIN = 1.0  # Success criterion 2: the measured shares, rounded down to 0.05 (plan, "Measurements")
RECALL_MIN = 1.0
HANDLER = re.compile(r"\$handler_[0-9]+")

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
    """The fixture repository, built, and its edges of the six kinds `(kind, src, dst, confidence, origin)`, sorted."""
    need_grammars()
    repo = make_repo(tmp_path, fixture_files(), name)
    result = build(repo, cfg, download=False)
    assert result.languages["csharp"] == "exact" and result.languages["razor"] == "exact"
    return repo, sorted(edge for edge in edges_of(repo) if edge[0] in KINDS)


def of_kind(edges, kind: str) -> list[Edge]:
    return sorted((src, dst, confidence) for k, src, dst, confidence, _ in edges if k == kind)


def test_the_fixture_is_small_and_its_expected_file_is_complete():
    assert len(fixture_files()) + 1 <= 25
    assert set(expected()) == {"language", "routes", *KINDS}
    for kind in KINDS:
        edges = want(kind)
        assert edges and len(set(edges)) == len(edges), kind
        assert all(len(edge) == 3 and edge[2] in ("exact", "heuristic") for edge in edges), kind


def test_the_route_keys(tmp_path, cfg):
    repo, _ = built(tmp_path, cfg)
    nodes = {short(repo, node[0]) for node in read(repo, graph_store.dump)["nodes"]}
    wanted = {f"route:{path}#{key}" for path, keys in expected()["routes"].items() for key in keys}
    assert {node for node in nodes if node.startswith("route:")} == wanted


@pytest.mark.parametrize("kind", ["inherits", "binds", "stores", "renders"])
def test_inherits_binds_stores_renders_are_exact_sets(kind, tmp_path, cfg):
    _, edges = built(tmp_path, cfg)
    got = of_kind(edges, kind)
    assert len(got) == len(set(got))
    assert got == sorted(want(kind))


def shares(edges) -> tuple[float, float, int]:
    """`(precision, recall, heuristic count)` of the `calls` and `handled_by` edges against the expected ones."""
    found = [(k, src, dst, confidence) for k, src, dst, confidence, _ in edges if k in ("calls", "handled_by")]
    expect = [(k, *edge) for k in ("calls", "handled_by") for edge in want(k)]
    exact = {edge for edge in found if edge[3] == "exact"}
    right = {edge for edge in expect if edge[3] == "exact"}
    pairs = {(k, src, dst) for k, src, dst, _ in found}  # a heuristic edge counts as found
    precision = len(exact & right) / len(exact)
    recall = sum((k, src, dst) in pairs for k, src, dst, _ in expect) / len(expect)
    return precision, recall, sum(edge[3] == "heuristic" for edge in found)


def test_handled_by_and_calls_precision_and_recall(tmp_path, cfg):
    _, edges = built(tmp_path, cfg)
    precision, recall, heuristic = shares(edges)
    print(f"\nK9a-cs fixture: precision {precision:.3f}, recall {recall:.3f}, {heuristic} heuristic edges")
    assert precision >= PRECISION_MIN
    assert recall >= RECALL_MIN


def has(edges, kind: str, src: str, dst: str) -> bool:
    return any(k == kind and s == src and d == dst for k, s, d, _, _ in edges)


def test_the_wiring_is_followed(tmp_path, cfg):
    """Success criterion 5, as edges: each hop of a path from a controller to the code it reaches is one edge."""
    repo, edges = built(tmp_path, cfg)
    create = "symbol:Shop.Api/Controllers/OrdersController.cs#OrdersController.Create"
    place = "symbol:Shop.Core/Orders/IOrderService.cs#IOrderService.Place"
    service = "symbol:Shop.Core/Orders/IOrderService.cs#IOrderService"
    impl = "symbol:Shop.Core/Orders/OrderService.cs#OrderService"
    impl_place = "symbol:Shop.Core/Orders/OrderService.cs#OrderService.Place"
    assert has(edges, "calls", create, place)  # through the injected IOrderService field
    assert place.startswith(service + ".")  # the method's owner type is the one that is bound
    assert has(edges, "binds", service, impl)  # the owner type, bound to its implementation
    assert impl_place in symbols(repo)  # whose own method is the next hop
    command = "symbol:Shop.Core/Orders/PlaceOrder.cs#PlaceOrder"
    handle = "symbol:Shop.Core/Orders/PlaceOrderHandler.cs#PlaceOrderHandler.Handle"
    assert has(edges, "calls", create, command)  # `new PlaceOrder(...)` in the mediator call
    assert has(edges, "binds", command, handle)  # the mediator's handler of that request
    assert handle in symbols(repo)


def symbols(repo: Path) -> set[str]:
    """The id of each symbol node of the built store."""
    return {short(repo, node[0]) for node in read(repo, graph_store.dump)["nodes"] if short(repo, node[0]).startswith("symbol:")}


def test_no_sibling_endpoint_leaks(tmp_path, cfg):
    """Success criterion 1, as edges: Program.cs holds two endpoints, and each is answered by its own handler only."""
    _, edges = built(tmp_path, cfg)
    program = "Shop.Api/Program.cs"
    post = of_kind([e for e in edges if e[1] == f"route:{program}#http:POST:/api/orders"], "handled_by")
    assert post == [(f"route:{program}#http:POST:/api/orders", "symbol:Shop.Api/Endpoints/OrderEndpoints.cs#OrderEndpoints.Create", "exact")]
    get = [(dst, confidence) for k, src, dst, confidence, _ in edges
           if k == "handled_by" and src == f"route:{program}#http:GET:/api/orders/:"]
    assert len(get) == 1 and get[0][1] == "exact"
    lambda_scope = get[0][0]
    assert HANDLER.fullmatch(lambda_scope.rpartition("#")[2]) and lambda_scope.startswith(f"symbol:{program}#")
    out_of_program = [(src, dst) for k, src, dst, _, origin in edges if k == "calls" and origin == program]
    assert out_of_program == [(lambda_scope, "symbol:Shop.Core/Orders/IOrderService.cs#IOrderService.Find")]
    assert not [e for e in edges if e[0] == "calls" and e[1] in (f"file:{program}#", "symbol:Shop.Api/Endpoints/OrderEndpoints.cs#OrderEndpoints.Create")
                and e[2] == "symbol:Shop.Core/Orders/IOrderService.cs#IOrderService.Find"]


def test_the_index_is_the_same_twice(tmp_path, cfg, monkeypatch):
    """Success criterion 9, as rows: two builds into two state dirs hold the same edges of the six kinds."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state-one"))
    _, first = built(tmp_path, cfg, "one")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state-two"))
    _, second = built(tmp_path, cfg, "two")
    assert first and first == second
    assert {k for k, *_ in first} == set(KINDS)
