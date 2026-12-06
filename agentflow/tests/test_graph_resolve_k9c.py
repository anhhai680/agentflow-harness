"""graph_resolve for Python (K9c-py): handled_by, calls and inherits, on facts the Python walker extracts."""

from __future__ import annotations

import dataclasses

import pytest
import test_graph_k9_csharp as k9_csharp
import test_graph_k9_node as k9_node
from conftest import PYTHON_CONFIG

from agentflow.config import GraphPolicy, load_config
from agentflow.graph_model import Bind, Def, Facts, Ref, Route
from agentflow.graph_python import extract
from agentflow.graph_resolve import ScriptScope, _Lookups, resolve
from agentflow.tests.test_graph_resolve import Idx


def _tail(node_id: str) -> str:
    return node_id.split(":", 2)[2]


def _facts(files: dict[str, str]) -> dict[str, Facts]:
    return {path: extract(path, source.encode()) for path, source in files.items()}


def resolved(files: dict[str, str], index_cls=Idx) -> set[tuple[str, str, str, str]]:
    """`(kind, src, dst, confidence)` of every edge of every file, node ids without their kind."""
    facts = _facts(files)
    index = index_cls(facts)
    out: set[tuple[str, str, str, str]] = set()
    for path, found in facts.items():
        _, edges = resolve("r", path, found, index)
        out |= {(e.kind, _tail(e.src), _tail(e.dst), e.confidence) for e in edges}
    return out


def _kinds(edges: set[tuple[str, str, str, str]], *kinds: str) -> set[tuple[str, str, str, str]]:
    return {e for e in edges if e[0] in kinds}


def test_decorator_route_is_handled_exactly():
    src = ("from fastapi import APIRouter\nrouter = APIRouter()\n"
           "@router.post(\"/o\")\ndef create(): ...\n"
           "class Api:\n    @router.get(\"/g\")\n    def read(self): ...\n")
    edges = _kinds(resolved({"a.py": src}), "handled_by")
    assert edges == {("handled_by", "a.py#http:POST:/o", "a.py#create", "exact"),
                     ("handled_by", "a.py#http:GET:/g", "a.py#Api.read", "exact")}


def test_imported_view_handles_a_django_route():
    urls = ("from django.urls import path\nfrom app import views\n"
            "urlpatterns = [path(\"orders/<int:pk>/\", views.order_detail)]\n")
    views = "def order_detail(request, pk): ...\n"
    edges = _kinds(resolved({"app/urls.py": urls, "app/views.py": views, "app/__init__.py": ""}), "handled_by")
    assert {(dst, confidence) for _, _, dst, confidence in edges} == {("app/views.py#order_detail", "exact")}
    assert len(edges) == 1


def test_as_view_is_handled_by_the_verb_methods():
    urls = ("from django.urls import path\nfrom app.views import OrderView\n"
            "urlpatterns = [path(\"orders/\", OrderView.as_view())]\n")
    views = ("class OrderView:\n    def get(self, request): ...\n    def post(self, request): ...\n"
             "    def helper(self): ...\n    def dispatch(self): ...\n")
    edges = _kinds(resolved({"app/urls.py": urls, "app/views.py": views, "app/__init__.py": ""}), "handled_by")
    assert {(dst, confidence) for _, _, dst, confidence in edges} == {
        ("app/views.py#OrderView.get", "exact"), ("app/views.py#OrderView.post", "exact")}


def test_as_view_through_a_module_attribute_and_an_unknown_class():
    urls = ("from django.urls import path\nfrom app import views\nfrom lib import Unknown\n"
            "urlpatterns = [path(\"a/\", views.OrderView.as_view()), path(\"b/\", Unknown.as_view())]\n")
    views = "class OrderView:\n    def delete(self, request): ...\n"
    edges = _kinds(resolved({"app/urls.py": urls, "app/views.py": views, "app/__init__.py": ""}), "handled_by")
    assert {dst for _, _, dst, _ in edges} == {"app/views.py#OrderView.delete"}


def test_a_route_with_no_handler_falls_back_to_the_enclosing_or_next_function():
    inside = Facts(lang="python", defs=(Def("h", "function", 1, 6, "", "", True),),
                   routes=(Route("http", "GET", "/x", "", 3, "", ""),))
    below = Facts(lang="python", defs=(Def("g", "function", 4, 6, "", "", True),),
                  routes=(Route("http", "GET", "/y", "", 3, "", ""),))
    assert _kinds(_resolve_one("a.py", inside), "handled_by") == {("handled_by", "a.py#http:GET:/x", "a.py#h", "exact")}
    assert _kinds(_resolve_one("a.py", below), "handled_by") == {("handled_by", "a.py#http:GET:/y", "a.py#g", "heuristic")}


def _resolve_one(path: str, facts: Facts, others: dict[str, Facts] | None = None) -> set[tuple[str, str, str, str]]:
    _, edges = resolve("r", path, facts, Idx({path: facts, **(others or {})}))
    return {(e.kind, _tail(e.src), _tail(e.dst), e.confidence) for e in edges}


def _chain(depth: int) -> str:
    """`m` is defined `depth` levels above `D`."""
    lines = ["class T0:\n    def m(self): ...\n"]
    lines += [f"class T{i}(T{i - 1}):\n    pass\n" for i in range(1, depth)]
    lines.append(f"class D(T{depth - 1}):\n    def run(self):\n        self.m()\n")
    return "".join(lines)


def test_self_method_through_supertypes_and_depth():
    assert ("calls", "a.py#D.run", "a.py#T0.m", "exact") in resolved({"a.py": _chain(4)})  # the fourth level is read
    assert not _kinds(resolved({"a.py": _chain(5)}), "calls")  # the fifth is not


def test_self_cls_and_super_method_calls():
    src = ("class Base:\n    def log(self): ...\n    def make(cls): ...\n"
           "class A(Base):\n    def log(self): ...\n"
           "    def one(self):\n        self.log()\n"
           "    def two(self):\n        super().log()\n"
           "    @classmethod\n    def three(cls):\n        cls.make()\n")
    edges = _kinds(resolved({"a.py": src}), "calls")
    assert edges == {("calls", "a.py#A.one", "a.py#A.log", "exact"), ("calls", "a.py#A.two", "a.py#Base.log", "exact"),
                     ("calls", "a.py#A.three", "a.py#Base.make", "exact")}


def test_self_field_from_init_class_annotation_and_supertype():
    repo = "class Repo:\n    def save(self): ...\n"
    base = "from repo import Repo\nclass Base:\n    store: Repo\n"
    svc = ("from repo import Repo\nfrom base import Base\n"
           "class Svc(Base):\n"
           "    def __init__(self, repo: Repo):\n        self.repo = repo\n"
           "    def a(self):\n        self.repo.save()\n"
           "    def b(self):\n        self.store.save()\n"
           "    def c(self):\n        self.nothing.save()\n")
    edges = _kinds(resolved({"repo.py": repo, "base.py": base, "svc.py": svc}), "calls")
    assert edges == {("calls", "svc.py#Svc.a", "repo.py#Repo.save", "exact"), ("calls", "svc.py#Svc.b", "repo.py#Repo.save", "exact")}


def test_param_and_local_receivers():
    src = ("class OrderService:\n    def place(self): ...\n"
           "class Other:\n    def place(self): ...\n"
           "def run(svc: OrderService):\n    svc.place()\n"
           "def build():\n    svc = Other()\n    svc.place()\n"
           "class K:\n    def m(self, svc: Other):\n        svc.place()\n"
           "def loose(svc):\n    svc.place()\n")
    edges = _kinds(resolved({"a.py": src}), "calls")
    assert ("calls", "a.py#run", "a.py#OrderService.place", "exact") in edges
    assert ("calls", "a.py#build", "a.py#Other.place", "exact") in edges
    assert ("calls", "a.py#K.m", "a.py#Other.place", "exact") in edges
    assert not [e for e in edges if e[1] == "a.py#loose"]  # an unannotated parameter has no type


def test_the_innermost_owner_binds_a_receiver():
    facts = Facts(
        lang="python",
        defs=(Def("A", "class", 1, 2, "", "", True), Def("A.place", "method", 2, 2, "", "", True),
              Def("B", "class", 3, 4, "", "", True), Def("B.place", "method", 4, 4, "", "", True),
              Def("K", "class", 5, 8, "", "", True), Def("K.m", "method", 6, 8, "", "", True)),
        refs=(Ref("svc.place", 7, "K.m", "call"),),
        binds=(Bind("K", "svc", "A", (), "param", 5), Bind("K.m", "svc", "B", (), "param", 6)),
    )
    assert _kinds(_resolve_one("a.py", facts), "calls") == {("calls", "a.py#K.m", "a.py#B.place", "exact")}
    outer_only = Facts(lang=facts.lang, defs=facts.defs, refs=facts.refs, binds=(facts.binds[0],))
    assert _kinds(_resolve_one("a.py", outer_only), "calls") == {("calls", "a.py#K.m", "a.py#A.place", "exact")}


def test_a_class_call_is_construct():
    src = ("class Order:\n    objects = None\n    @staticmethod\n    def create(): ...\n"
           "def make():\n    Order()\n"
           "def build():\n    Order.create()\n"
           "def query():\n    Order.objects.get()\n")
    edges = _kinds(resolved({"a.py": src}), "calls")
    assert ("calls", "a.py#make", "a.py#Order", "exact") in edges
    assert ("calls", "a.py#build", "a.py#Order.create", "exact") in edges
    assert not [e for e in edges if e[1] == "a.py#query"]  # `Order.objects.get`: the tail is not the class


def test_a_function_and_a_module_function_call():
    helper = "def helper(): ...\n"
    src = ("from app.lib import helper as h\nfrom app import lib\ndef local(): ...\n"
           "def run():\n    local()\n    h()\n    lib.helper()\n")
    edges = _kinds(resolved({"a.py": src, "app/lib.py": helper, "app/__init__.py": ""}), "calls")
    assert ("calls", "a.py#run", "a.py#local", "exact") in edges
    assert ("calls", "a.py#run", "app/lib.py#helper", "exact") in edges


def test_a_python_name_is_not_followed_through_a_re_export():
    src = "from app import helper\ndef run():\n    helper()\n"
    package = "from .lib import helper\n"
    edges = resolved({"a.py": src, "app/lib.py": "def helper(): ...\n", "app/__init__.py": package})
    assert not _kinds(edges, "calls")


def test_provider_return_type_types_a_param():
    a = "from fastapi import Depends\nfrom b import get_db\ndef load(db=Depends(get_db)):\n    db.load()\n"
    b = "class Repo:\n    def load(self): ...\ndef get_db() -> Repo: ...\n"
    edges = _kinds(resolved({"a.py": a, "b.py": b}), "calls")
    assert ("calls", "a.py#load", "b.py#Repo.load", "exact") in edges
    assert ("calls", "a.py#load", "b.py#get_db", "exact") in edges


def test_inherits():
    a = "from b import B\nclass C(B): ...\nclass D(C): ...\nclass E(Missing): ...\n"
    b = "class B: ...\n"
    edges = _kinds(resolved({"a.py": a, "b.py": b}), "inherits")
    assert edges == {("inherits", "a.py#C", "b.py#B", "exact"), ("inherits", "a.py#D", "a.py#C", "exact")}


def test_receiver_refs_make_no_references_edge_and_spend_no_lookup():
    src = ("class S:\n    def m(self): ...\n"
           "    def run(self, svc: S):\n        self.m()\n        svc.m()\n")

    class Counting(Idx):
        looked = 0

        def providers(self, key):
            Counting.looked += 1
            return super().providers(key)

        def facts(self, path):
            Counting.looked += 1
            return super().facts(path)

    edges = resolved({"a.py": src}, Counting)
    assert _kinds(edges, "references") == {("references", "a.py#S.run", "a.py#S", "heuristic")}  # the annotation, not `self.m`/`svc.m`
    assert Counting.looked == 0
    assert {("calls", "a.py#S.run", "a.py#S.m", "exact")} == _kinds(edges, "calls")


def test_module_level_call_makes_no_calls_edge():
    src = "def f(): ...\nf()\nclass C:\n    x = f()\n"
    edges = resolved({"a.py": src})
    assert ("calls", "a.py#C", "a.py#f", "exact") in edges  # a class body is a definition's scope
    assert not [e for e in _kinds(edges, "calls") if e[1] in ("a.py", "")]


@pytest.fixture
def cfg():
    return dataclasses.replace(load_config(PYTHON_CONFIG), graph=GraphPolicy(enabled=True))


def _pinned(mod, edges) -> None:
    """The fixture's edges against its `expected_edges.yaml`: the exact-set kinds equal it, every expected `calls` and
    `handled_by` pair is found, and no exact one of those is outside it."""
    for kind in ("inherits", "binds", "stores", "renders"):
        assert mod.of_kind(edges, kind) == sorted(mod.want(kind)), kind
    found = [e for e in edges if e[0] in ("calls", "handled_by")]
    exact = {(k, src, dst) for k, src, dst, confidence, *_ in found if confidence == "exact"}
    expect = {(k, src, dst, confidence) for k in ("calls", "handled_by") for src, dst, confidence in mod.want(k)}
    assert exact <= {e[:3] for e in expect if e[3] == "exact"}
    assert {e[:3] for e in expect} <= {(k, src, dst) for k, src, dst, *_ in found}


def test_the_node_fixture_still_resolves_to_its_expected_edges(tmp_path, cfg):
    _, edges = k9_node.built(tmp_path, cfg)
    _pinned(k9_node, edges)


def test_the_csharp_fixture_still_resolves_to_its_expected_edges(tmp_path, cfg):
    _, edges = k9_csharp.built(tmp_path, cfg)
    _pinned(k9_csharp, edges)


def test_a_scope_reads_only_files_of_its_own_family():
    ts =Facts(lang="typescript", defs=(Def("A", "class", 1, 2, "", "", True),))
    py = Facts(lang="python", defs=(Def("B", "class", 1, 2, "", "", True),))
    index = Idx({"a.ts": ts, "b.py": py})
    ts_scope = ScriptScope("a.ts", ts, index, _Lookups(index))
    py_scope = ScriptScope("b.py", py, index, _Lookups(index))
    assert ts_scope.of("b.py") is None and py_scope.of("a.ts") is None  # one family each
    assert ts_scope.of("a.ts") is ts_scope and py_scope.of("b.py") is py_scope
    wider = Idx({"a.ts": ts, "c.js": Facts(lang="javascript")})
    assert ScriptScope("a.ts", ts, wider, _Lookups(wider)).of("c.js") is not None  # TypeScript and JavaScript share one
