"""`_FileEdges` (the edge rules of one file's resolution) and `_run_passes` (the per-pass lookup budget)."""
import ast
import inspect

import pytest

from agentflow import graph_resolve, graph_resolve_domain
from agentflow.graph_model import Def, Edge, Node, Ref, node_id
from agentflow.graph_resolve import _run_passes
from agentflow.graph_resolve_core import MAX_SAME_NAME, _FileEdges, _kind_of, _Spent

# the passes `resolve` reaches only through the domain module's own helpers, so the facade does not carry them
DOMAIN_PASSES = ("_is_entity", "_entity_targets")
# resolve's former closures and the `_FileEdges` member each became
LIFTED = {
    "add": "add",
    "link": "link",
    "symbol": "symbol",
    "target": "target",
    "scope": "scope",
    "state_id": "state",
}
# resolve's former closures and the module-level pass each became
LIFTED_PASSES = {
    "keyed_calls": "_keyed_call_edges",
    "domain": "_table_edges",
    "handled": "_handled_by_edges",
    "entity_has": "_entity_has_edges",
    "entity": "_is_entity",
    "entities": "_entity_targets",
    "code": "_namespace_inherits_calls_edges",
    "wiring": "_namespace_binds_edges",
    "implementations": "_namespace_implementation_binds_edges",
    "views": "_view_renders_edges",
    "razor": "_razor_edges",
    "script_states": "_state_has_edges",
    "script_code": "_script_inherits_renders_calls_edges",
    "script_stores": "_script_stores_edges",
    "script_wiring": "_script_binds_edges",
    "script_implementations": "_script_implementation_binds_edges",
    "py_handled": "_py_handled_by_edges",
    "py_code": "_py_inherits_calls_edges",
    "py_wiring": "_py_binds_edges",
    "py_stores": "_py_stores_edges",
}
INLINE_PASSES = (
    "_contains_edges",
    "_manifest_depends_on_edges",
    "_mentions_edges",
    "_manifest_link_depends_on_edges",
    "_call_references_edges",
    "_state_contains_edges",
    "_reach_edges",
    "_script_import_edges",
    "_reference_edges",
)


def _b(coarse: bool = False) -> _FileEdges:
    own = {"f": Def("f", "function", 1, 2, "", "", True)}
    return _FileEdges("r", "a.py", own, coarse, node_id("r", _kind_of("a.py"), "a.py"), {})


def test_add_keeps_first_confidence():
    b = _b()
    b.add("s", "d", "calls", "exact")
    b.add("s", "d", "calls", "heuristic")
    assert list(b.edges.values()) == [Edge("s", "d", "calls", "exact", "a.py")]


def test_add_makes_no_self_edge():
    b = _b()
    b.add("x", "x", "calls", "exact")
    assert b.edges == {}


def test_coarse_makes_every_edge_heuristic():
    b = _b(coarse=True)
    b.add("s", "d", "calls", "exact")
    b.link("s", "inherits", [("b.py", "B")])
    assert len(b.edges) == 2
    assert {e.confidence for e in b.edges.values()} == {"heuristic"}


def test_link_caps_at_max_same_name():
    b = _b()
    b.link("s", "calls", [(f"f{i}.py", "N") for i in range(MAX_SAME_NAME + 1)])
    assert b.edges == {}
    b.link("s", "calls", [(f"f{i}.py", "N") for i in range(MAX_SAME_NAME)])
    assert len(b.edges) == MAX_SAME_NAME
    b2 = _b()
    b2.link("s", "calls", [])
    assert b2.edges == {}
    b3 = _b()
    b3.link("s", "calls", [("b.py", "B"), ("b.py", "B")])
    assert [e.confidence for e in b3.edges.values()] == ["exact"]


def test_link_confidence_by_target_count():
    b = _b()
    b.link("s", "calls", [("b.py", "B")], "heuristic")
    assert [e.confidence for e in b.edges.values()] == ["heuristic"]
    b = _b()
    b.link("s", "calls", [("b.py", "B")])
    (edge,) = b.edges.values()
    assert edge.confidence == "exact"
    assert edge.dst == node_id("r", "symbol", "b.py", "B")
    b = _b()
    b.link("s", "calls", [("b.py", "B"), ("c.py", "C")])
    assert [e.confidence for e in b.edges.values()] == ["heuristic", "heuristic"]


def test_scope_target_state():
    b = _b()
    assert b.scope(Ref("x", 1, "f")) == node_id("r", "symbol", "a.py", "f")
    assert b.scope(Ref("x", 1, "g")) == b.me
    assert b.target("b.py") == node_id("r", _kind_of("b.py"), "b.py")
    assert b.state("S") == node_id("r", "state", "a.py", "S")
    assert b.symbol("b.py", "B") == node_id("r", "symbol", "b.py", "B")


def test_builder_keeps_the_nodes_dict():
    nodes: dict[str, Node] = {}
    b = _FileEdges("r", "a.py", {}, False, "me", nodes)
    assert b.nodes is nodes


def test_result_is_sorted():
    b = _b()
    b.nodes["z"] = Node("z", "symbol", "z", "a.py", 1, 1, "code", "", "")
    b.nodes["a"] = Node("a", "symbol", "a", "a.py", 1, 1, "code", "", "")
    b.add("s", "z", "calls", "exact")
    b.add("s", "b", "calls", "exact")
    b.add("a", "q", "calls", "exact")
    nodes, edges = b.result()
    assert [n.id for n in nodes] == ["a", "z"]
    assert [(e.src, e.dst, e.kind) for e in edges] == [("a", "q", "calls"), ("s", "b", "calls"), ("s", "z", "calls")]


def test_run_passes_swallows_spent_per_pass():
    b = _b()

    def first() -> None:
        b.add("s", "d1", "calls", "exact")
        raise _Spent

    def second() -> None:
        b.add("s", "d2", "calls", "exact")

    _run_passes([first, second])
    assert sorted(e.dst for e in b.edges.values()) == ["d1", "d2"]


def test_run_passes_lets_other_errors_out():
    ran: list[str] = []

    def bad() -> None:
        raise ValueError("boom")

    def later() -> None:
        ran.append("later")

    with pytest.raises(ValueError):
        _run_passes([bad, later])
    assert ran == []


def test_closure_is_lifted():
    tree = ast.parse(inspect.getsource(graph_resolve.resolve).replace("\n    ", "\n", 0))
    fn = tree.body[0]
    nested = {n.name for n in ast.walk(fn) if isinstance(n, ast.FunctionDef) and n is not fn}
    for closure, member in LIFTED.items():
        assert closure not in nested, f"{closure} is still a closure of resolve"
        assert callable(getattr(_FileEdges, member))
    for closure, name in LIFTED_PASSES.items():
        assert closure not in nested, f"{closure} is still a closure of resolve"
        owner = graph_resolve_domain if name in DOMAIN_PASSES else graph_resolve
        assert callable(getattr(owner, name))


def test_resolve_shape():
    tree = ast.parse(inspect.getsource(graph_resolve.resolve))
    fn = tree.body[0]
    nested = [n for n in ast.walk(fn)
              if n is not fn and isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))]
    assert nested == []
    assert fn.end_lineno - fn.lineno + 1 <= 120


def test_inline_passes_exist():
    for name in INLINE_PASSES:
        fn = getattr(graph_resolve, name)
        assert inspect.isfunction(fn)
        assert next(iter(inspect.signature(fn).parameters)) == "b"


class _CountingReads:
    def __init__(self) -> None:
        self.calls = 0

    def facts(self, file: str) -> None:
        self.calls += 1
        return None


def test_is_entity_caches_in_the_given_dict():
    reads = _CountingReads()
    classes: dict[str, set[str]] = {"a.py": {"A"}}
    assert graph_resolve_domain._is_entity(classes, reads, "a.py", "A") is True
    assert reads.calls == 0
    assert graph_resolve_domain._is_entity(classes, reads, "b.py", "B") is False
    assert graph_resolve_domain._is_entity(classes, reads, "b.py", "B") is False
    assert reads.calls == 1
    assert classes["b.py"] == set()
    assert graph_resolve_domain._is_entity({}, reads, "b.py", "B") is False
    assert reads.calls == 2
