"""graph_resolve for Python (K9c-py): handled_by, calls and inherits, on facts the Python walker extracts."""

from __future__ import annotations

import dataclasses
import json
import sqlite3
from pathlib import Path

import pytest
import test_graph_k9_csharp as k9_csharp
import test_graph_k9_node as k9_node
import yaml
from conftest import PYTHON_CONFIG, SPARSE_PACK
from test_graph_build import make_repo, read, store_of
from test_graph_languages import edges_of, short
from test_portability import DENYLIST

from agentflow import context_pack, graph_build, graph_pin, graph_store, graph_walk, pack
from agentflow import flow as flow_cli
from agentflow.config import GraphPolicy, load_config
from agentflow.graph_model import Bind, Def, Edge, Facts, Node, Ref, Route
from agentflow.graph_python import extract
from agentflow.graph_resolve import resolve
from agentflow.graph_resolve_script import ScriptScope
from agentflow.graph_resolve_core import _Lookups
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
    # the fifth is not read as a supertype: the call has no exact edge, only the name fallback's guess
    assert _kinds(resolved({"a.py": _chain(5)}), "calls") == {("calls", "a.py#D.run", "a.py#T0.m", "heuristic")}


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


# --- binds and stores (K9c-py) ---

ABSTRACT_SERVICE = "from abc import ABC\nclass OrderService(ABC):\n    def place(self): ...\n"


def _implements(name: str, module: str = "svc") -> str:
    return f"from {module} import OrderService\nclass {name}(OrderService):\n    pass\n"


def test_depends_register_is_an_exact_bind_beside_the_heuristic_ones():
    files = {
        "svc.py": ABSTRACT_SERVICE,
        "sql.py": _implements("SqlOrderService"),
        "cached.py": _implements("CachedOrderService"),
        "deps.py": "from sql import SqlOrderService\ndef get_svc() -> SqlOrderService: ...\n",
        "api.py": ("from fastapi import Depends\nfrom svc import OrderService\nfrom deps import get_svc\n"
                   "def place(svc: OrderService = Depends(get_svc)): ...\n"),
    }
    assert _kinds(resolved(files), "binds") == {
        ("binds", "svc.py#OrderService", "sql.py#SqlOrderService", "exact"),  # the register wire
        ("binds", "svc.py#OrderService", "sql.py#SqlOrderService", "heuristic"),  # the base list
        ("binds", "svc.py#OrderService", "cached.py#CachedOrderService", "heuristic")}


def test_protocol_and_abcmeta_are_abstract():
    files = {
        "p.py": "from typing import Protocol\nclass Repo(Protocol):\n    def get(self): ...\n",
        "sql.py": "from p import Repo\nclass SqlRepo(Repo):\n    pass\n",
        "m.py": "import abc\nclass Meta(metaclass=abc.ABCMeta):\n    pass\n",
        "impl.py": "from m import Meta\nclass Impl(Meta):\n    pass\n",
        "plain.py": "class Plain:\n    pass\n",
        "sub.py": "from plain import Plain\nclass Sub(Plain):\n    pass\n",
    }
    assert _kinds(resolved(files), "binds") == {("binds", "p.py#Repo", "sql.py#SqlRepo", "heuristic"),
                                                ("binds", "m.py#Meta", "impl.py#Impl", "heuristic")}


def test_a_projects_own_abc_is_not_abstract():
    files = {"base.py": "class ABC: ...\n",
             "svc.py": "from base import ABC\nclass S(ABC):\n    pass\n",
             "impl.py": "from svc import S\nclass I(S):\n    pass\n"}
    assert not _kinds(resolved(files), "binds")


def test_binds_cap():
    from agentflow.graph_resolve_core import MAX_SAME_NAME

    def repo(count: int) -> dict[str, str]:
        return {"svc.py": ABSTRACT_SERVICE, **{f"i{n}.py": _implements(f"Impl{n}") for n in range(count)}}

    assert not _kinds(resolved(repo(MAX_SAME_NAME + 1)), "binds")
    assert len(_kinds(resolved(repo(MAX_SAME_NAME)), "binds")) == MAX_SAME_NAME
    assert _kinds(resolved(repo(2)), "binds") == {("binds", "svc.py#OrderService", "i0.py#Impl0", "heuristic"),
                                                  ("binds", "svc.py#OrderService", "i1.py#Impl1", "heuristic")}


def test_implementations_across_files_need_an_import_of_this_file():
    files = {"svc.py": ABSTRACT_SERVICE,
             "other.py": "class OrderService: ...\n",
             "stranger.py": "from other import OrderService\nclass Stranger(OrderService):\n    pass\n",
             "friend.py": _implements("Friend"),
             "sibling.py": "import svc\nclass Sibling(svc.OrderService):\n    pass\n",
             "relative.py": "from .svc import OrderService\nclass Relative(OrderService):\n    pass\n"}
    assert {dst for _, _, dst, _ in _kinds(resolved(files), "binds")} == {
        "friend.py#Friend", "sibling.py#Sibling", "relative.py#Relative"}


DJANGO_MODEL = "from django.db import models\nclass Order(models.Model):\n    pass\n"


def test_django_stores_through_objects_and_shortcut():
    views = ("from django.shortcuts import get_object_or_404\nfrom models import Order\n"
             "def listing():\n    return Order.objects.filter(a=1)\n"
             "def one(pk):\n    return get_object_or_404(Order, pk=pk)\n"
             "def plain():\n    return Order.objects\n")
    edges = _kinds(resolved({"models.py": DJANGO_MODEL, "views.py": views}), "stores")
    assert edges == {("stores", "views.py#listing", "models.py#Order", "heuristic"),
                     ("stores", "views.py#one", "models.py#Order", "heuristic")}


def test_a_non_entity_manager_call_stores_nothing():
    other = "class Order:\n    pass\n"
    views = "from models import Order\ndef listing():\n    return Order.objects.filter(a=1)\n"
    assert not _kinds(resolved({"models.py": other, "views.py": views}), "stores")


def test_sqlalchemy_stores_through_select_and_session():
    models = ("from sqlalchemy.orm import DeclarativeBase\nclass Base(DeclarativeBase): ...\n"
              "class Order(Base):\n    __tablename__ = 'orders'\n")
    repo = ("from sqlalchemy import select\nfrom sqlalchemy.orm import Session\nfrom models import Order\n"
            "class Repo:\n    def __init__(self, session: Session):\n        self.session = session\n"
            "    def everything(self):\n        return self.session.execute(select(Order))\n"
            "    def one(self, pk):\n        return self.session.get(Order, pk)\n")
    edges = _kinds(resolved({"models.py": models, "repo.py": repo}), "stores")
    assert edges == {("stores", "repo.py#Repo.everything", "models.py#Order", "heuristic"),
                     ("stores", "repo.py#Repo.one", "models.py#Order", "heuristic")}


def test_build_and_query_keeps_both_edges():
    models = ("from sqlalchemy.orm import DeclarativeBase\nclass Base(DeclarativeBase): ...\n"
              "class Order(Base):\n    __tablename__ = 'orders'\n")
    svc = ("from sqlalchemy.orm import Session\nfrom models import Order\n"
           "def make(session: Session):\n    o = Order()\n    session.add(o)\n")
    edges = resolved({"models.py": models, "svc.py": svc})
    assert ("calls", "svc.py#make", "models.py#Order", "exact") in edges
    assert ("stores", "svc.py#make", "models.py#Order", "heuristic") in edges


def test_as_view_without_own_verbs_has_no_handler():
    urls = ("from django.urls import path\nfrom app.views import Inherited, Helper\n"
            "urlpatterns = [path(\"a/\", Inherited.as_view()), path(\"b/\", Helper.as_view())]\n")
    views = ("class Base:\n    def get(self, request): ...\n"
             "class Inherited(Base):\n    pass\n"
             "class Helper:\n    def helper(self): ...\n")
    edges = resolved({"app/urls.py": urls, "app/views.py": views, "app/__init__.py": ""})
    assert not _kinds(edges, "handled_by")


def test_an_inheritance_cycle_ends():
    a = "from b import B\nclass A(B):\n    def run(self):\n        self.m()\n"
    b = "from a import A\nclass B(A):\n    def m(self): ...\n"
    edges = resolved({"a.py": a, "b.py": b})
    assert {("inherits", "a.py#A", "b.py#B", "exact"), ("inherits", "b.py#B", "a.py#A", "exact")} <= edges


def test_a_10000_deep_chain_stays_in_the_caps():
    from agentflow.graph_resolve_core import MAX_LOOKUPS

    depth = 10_000
    files = {"t0.py": "from abc import ABC\nclass T0(ABC):\n    def m(self): ...\n"}
    for i in range(1, depth):
        files[f"t{i}.py"] = f"from t{i - 1} import T{i - 1}\nclass T{i}(T{i - 1}):\n    pass\n"
    files["end.py"] = f"from t{depth - 1} import T{depth - 1}\nclass End(T{depth - 1}):\n    def run(self):\n        self.m()\n"
    facts = _facts(files)

    class Counting(Idx):
        looked = 0

        def providers(self, key):
            Counting.looked += 1
            return super().providers(key)

        def facts(self, path):
            Counting.looked += 1
            return super().facts(path)

    index = Counting(facts)
    for path in ("t0.py", "end.py"):
        _, edges = resolve("r", path, facts[path], index)
        assert {e.kind for e in edges} <= {"contains", "inherits", "binds", "calls", "imports", "references"}
    assert Counting.looked <= 2 * MAX_LOOKUPS


# --- the Python name fallback (K9c-py) ---


def _shippers(count: int, method: str = "ship") -> dict[str, str]:
    return {f"s{n}.py": f"class Ship{n}:\n    def {method}(self): ...\n" for n in range(count)}


def _fallback_calls(caller: str, others: dict[str, str]) -> set[tuple[str, str, str, str]]:
    return _kinds(resolved({"caller.py": caller, **others}), "calls")


UNTYPED = "class Svc:\n    def run(self):\n        self.helper.ship()\n"


@pytest.mark.parametrize("n_methods, want", [(1, 1), (3, 3), (4, 0)])
def test_fallback_counts(n_methods, want):
    edges = _fallback_calls(UNTYPED, _shippers(n_methods))
    assert len(edges) == want
    assert all(e[1] == "caller.py#Svc.run" and e[3] == "heuristic" and e[2].endswith(".ship") for e in edges)


def test_the_fallback_counts_methods_as_well_as_files():
    one_file = "class A:\n    def ship(self): ...\nclass B:\n    def ship(self): ...\n"
    many = "".join(f"class C{n}:\n    def ship(self): ...\n" for n in range(4))
    assert len(_fallback_calls(UNTYPED, {"s.py": one_file})) == 2
    assert not _fallback_calls(UNTYPED, {"s.py": many})


def test_stoplisted_and_dunder_names_never_fall_back():
    caller = ("class Svc:\n    def run(self):\n        self.x.append(1)\n        self.x.__enter__()\n"
              "        self.x.execute()\n        self.x.get()\n")
    lib = ("class L:\n    def append(self): ...\n    def __enter__(self): ...\n    def execute(self): ...\n"
           "    def get(self): ...\n")
    assert not _fallback_calls(caller, {"lib.py": lib})


def test_a_self_call_with_no_target_falls_back_on_its_name():
    caller = "class Svc:\n    def run(self):\n        self.ship()\n"
    assert _fallback_calls(caller, _shippers(1)) == {("calls", "caller.py#Svc.run", "s0.py#Ship0.ship", "heuristic")}


def test_a_resolved_annotated_receiver_never_falls_back():
    helper = "class Helper:\n    def other(self): ...\n"
    caller = ("from helper import Helper\nclass Svc:\n    def __init__(self, h: Helper):\n        self.h = h\n"
              "    def run(self, arg: Helper):\n        arg.ship()\n        self.h.ship()\n")
    assert not _fallback_calls(caller, {"helper.py": helper, **_shippers(1)})


def test_an_annotation_that_means_no_class_still_falls_back():
    caller = ("from nowhere import Unknown\nclass Svc:\n    def run(self, arg: Unknown):\n        arg.ship()\n")
    assert _fallback_calls(caller, _shippers(1)) == {("calls", "caller.py#Svc.run", "s0.py#Ship0.ship", "heuristic")}


def test_import_headed_and_super_calls_never_fall_back():
    caller = ("import json\nfrom helper import Helper\nclass Svc:\n    def run(self):\n"
              "        json.ship()\n        Helper.ship()\n        super().ship()\n")
    assert not _fallback_calls(caller, {"helper.py": "class Helper: ...\n", **_shippers(1)})


def test_fallback_makes_no_references_edge():
    edges = resolved({"caller.py": UNTYPED, **_shippers(1)})
    assert not _kinds(edges, "references")


def test_the_fallback_is_python_only_here():
    from agentflow.graph_resolve_script import fallback_name

    assert fallback_name(Ref("a.append", 1, "f", "call")) == "append"  # the JavaScript default: no Python stoplist
    assert fallback_name(Ref("a.append", 1, "f", "call"), "python") is None
    assert fallback_name(Ref("self.ship", 1, "f", "call"), "python") == "ship"
    assert fallback_name(Ref("self.__enter__", 1, "f", "call"), "python") is None
    assert fallback_name(Ref("self.ship", 1, "f", "construct"), "python") is None
    assert fallback_name(Ref("ship", 1, "f", "call"), "python") is None
    assert fallback_name(Ref("other.ship", 1, "f", "call"), "python", frozenset({"other"})) is None  # bound by an import
    ts = Facts(lang="typescript", defs=(Def("f", "function", 1, 3, "", "", True),), refs=(Ref("a.ship", 2, "f", "call"),))
    other = Facts(lang="typescript", defs=(Def("C", "class", 1, 3, "", "", True), Def("C.ship", "method", 2, 3, "", "", True)))
    assert not _kinds(_resolve_one("a.ts", ts, {"b.ts": other}), "calls")  # TypeScript never falls back


# --- the fixtures end to end: `fixtures/graph/k9-python`, real git, `graph_build.build` ---

PY_ROOT = Path(__file__).parent / "fixtures" / "graph" / "k9-python"
PY_EXPECTED = ("expected_edges.yaml", "expected_flow.yaml", ".DS_Store")
PY_KINDS = ("handled_by", "calls", "inherits", "binds", "stores")
PY_NEW_KINDS = ("handled_by", "calls", "inherits", "binds", "stores", "renders")  # the kinds K2 and K3 never read
ROUTE = "http:POST:/orders"


def py_files() -> dict[str, bytes]:
    return {p.relative_to(PY_ROOT).as_posix(): p.read_bytes() for p in sorted(PY_ROOT.rglob("*"))
            if p.is_file() and p.name not in PY_EXPECTED and "__pycache__" not in p.parts}


def py_expected(name: str = "expected_edges.yaml") -> dict:
    return yaml.safe_load((PY_ROOT / name).read_text(encoding="utf-8"))


def py_pack_bytes() -> bytes:
    config = {**SPARSE_PACK, "graph": {"enabled": True}, "paths": {"state_dir": "../graph-state"},
              "project": {"base_branch": "main"}}
    return yaml.safe_dump(config, sort_keys=False).encode("utf-8")


def py_indexed(where: Path, name: str = "repo") -> Path:
    """The fixture and a pack in a git repository `where/<name>`, indexed (the state dir is `where/graph-state`)."""
    repo = make_repo(where, {**py_files(), ".agentflow/config.yaml": py_pack_bytes()}, name)
    graph_build.build(repo, load_config(repo / ".agentflow" / "config.yaml"), download=False)
    return repo


@pytest.fixture(scope="module")
def python_fixture(tmp_path_factory) -> Path:
    return py_indexed(tmp_path_factory.mktemp("k9c-py"))


@pytest.fixture(autouse=True)
def outside_a_run(monkeypatch):
    """The suite may itself run inside an agentflow session: the CLI would then read that run's snapshot."""
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)
    monkeypatch.delenv(graph_pin.ENV, raising=False)


def py_edges(repo: Path) -> list[tuple[str, str, str, str, str]]:
    return sorted(edges_of(repo))


def py_of_kind(edges, kind: str) -> list[tuple[str, str, str]]:
    return sorted((src, dst, confidence) for k, src, dst, confidence, _ in edges if k == kind)


def py_walked(repo: Path, target: str, direction: str = "out"):
    def run(conn):
        found = graph_walk.resolve(conn, "flow", target)
        assert isinstance(found, graph_walk.Target), found
        return graph_walk.flow(conn, found, 4, 60, None, "", direction=direction)

    return read(repo, run)


def py_flow_edges(repo: Path, sub) -> set[tuple[str, str, str, str]]:
    return {(short(repo, e.src), short(repo, e.dst), e.kind, "heuristic" if e.heuristic else "exact") for e in sub.edges}


def py_keys(repo: Path, sub) -> list[str]:
    return [short(repo, n.key) for n in sub.nodes]


def py_cli(capsys, repo: Path, *argv: str) -> tuple[int, str]:
    code = flow_cli.main(["-C", str(repo), "graph", *argv])
    return code, capsys.readouterr().out


def test_fixture_is_complete_and_portable(python_fixture):
    files = py_files()
    assert len(files) + 2 <= 30
    expected = py_expected()
    assert set(expected) == {"language", "routes", *PY_KINDS}
    nodes = {short(python_fixture, row[0]) for row in read(python_fixture, graph_store.dump)["nodes"]}
    wanted = {f"route:{path}#{key}" for path, keys in expected["routes"].items() for key in keys}
    for kind in PY_KINDS:
        rows = [tuple(row) for row in expected[kind]]
        assert rows and len(set(rows)) == len(rows), kind
        assert all(len(row) == 3 and row[2] in ("exact", "heuristic") for row in rows), kind
        wanted |= {node for row in rows for node in row[:2]}
    assert wanted <= nodes, sorted(wanted - nodes)
    assert {n for n in nodes if n.startswith("route:")} == {w for w in wanted if w.startswith("route:")}
    flow = py_expected("expected_flow.yaml")
    assert set(flow) == {"language", "post_target", "entity", "post", "post_order", "never", "in", "django"}
    texts = [*(p.read_text(encoding="utf-8") for p in PY_ROOT.rglob("*") if p.is_file() and p.name != ".DS_Store")]
    assert not [line for text in texts for line in text.splitlines() if DENYLIST.search(line)]


@pytest.mark.parametrize("kind", PY_KINDS)
def test_edges_match_expected(kind, python_fixture):
    """Success criterion: each kind is exactly the hand-written set, confidences included."""
    got = py_of_kind(py_edges(python_fixture), kind)
    assert len(got) == len(set(got))
    assert got == sorted(tuple(row) for row in py_expected()[kind])


def test_the_same_files_make_no_other_new_kind(python_fixture):
    assert {k for k, *_ in py_edges(python_fixture)} & set(PY_NEW_KINDS) == set(PY_KINDS)  # no `renders` for Python


def test_fastapi_flow(python_fixture):
    """Success criterion 1: route, handler (`exact`), provider, service method, the declared implementation (`exact`,
    first) and the undeclared one (`heuristic`), the entity: and no fallback."""
    spec = py_expected("expected_flow.yaml")
    sub = py_walked(python_fixture, spec["post_target"])
    assert py_flow_edges(python_fixture, sub) == {tuple(row) for row in spec["post"]}
    keys = py_keys(python_fixture, sub)
    assert not set(spec["never"]) & set(keys)
    declared, other = spec["post_order"]
    assert keys.index(declared) < keys.index(other)  # the `exact` branch is listed before the `heuristic` one
    assert sub.fallback == () and not sub.stopped and sub.more == 0


def test_in_from_the_entity_reaches_the_route(python_fixture):
    spec = py_expected("expected_flow.yaml")
    sub = py_walked(python_fixture, f"{pack.repo_id(python_fixture)}:{spec['entity']}", "in")
    keys = py_keys(python_fixture, sub)
    assert set(spec["in"]) <= set(keys), set(spec["in"]) - set(keys)
    assert sub.fallback == ()
    assert "route:shop/api.py#http:POST:/orders" in keys


def test_django_flows_reach_the_model(python_fixture):
    """Success criterion 2: from both views, through the route's `handled_by`, to the model the view queries."""
    for target, rows in py_expected("expected_flow.yaml")["django"].items():
        sub = py_walked(python_fixture, target)
        assert py_flow_edges(python_fixture, sub) == {tuple(row) for row in rows}, target
        assert "symbol:blog/models.py#Article" in py_keys(python_fixture, sub) and sub.fallback == ()


def test_a_non_literal_re_path_and_another_files_include_make_no_route(python_fixture):
    keys = {short(python_fixture, row[0]) for row in read(python_fixture, graph_store.dump)["nodes"]}
    routes = {k for k in keys if k.startswith("route:blog/")}
    assert routes == {"route:blog/urls.py#http:ANY:/archive/:", "route:blog/urls.py#http:ANY:/articles",
                      "route:blog/urls.py#http:ANY:/articles/:", "route:blog/shop/urls.py#http:ANY:/cart"}
    assert not any("legacy" in k for k in routes)  # `(\d+|new)` is not segments and named groups


def test_the_cli_prints_no_fallback_note(python_fixture, capsys):
    code, out = py_cli(capsys, python_fixture, "flow", ROUTE)
    assert code == 0 and "note:" not in out and "references (heuristic)" not in out
    assert "create_order" in out and "OrderService.place" in out and "SqlOrderService.place" in out
    code, as_json = py_cli(capsys, python_fixture, "flow", ROUTE, "--json")
    assert code == 0 and json.loads(as_json)["fallback"] == []


def test_the_index_is_the_same_twice(tmp_path, monkeypatch):
    """The same facts make the same edges of the five kinds, built into two state dirs."""
    runs = []
    for name in ("one", "two"):
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / f"state-{name}"))
        (tmp_path / name).mkdir()
        runs.append(py_edges(py_indexed(tmp_path / name)))
    first, second = ([e for e in edges if e[0] in PY_KINDS] for edges in runs)
    assert first and first == second
    assert {k for k, *_ in first} == set(PY_KINDS)


def _pack_text(rows: dict, kinds_out: tuple[str, ...]) -> str:
    """The context pack of every symbol, route and file as a seed, from the stored rows minus the edges of `kinds_out`."""
    nodes = {row[0]: Node(*row[:9]) for row in rows["nodes"]}
    edges = [Edge(*row) for row in rows["edges"] if row[2] not in kinds_out]
    seeds = [context_pack.Seed(node_id, 1.0) for node_id in sorted(nodes)]
    return context_pack.select(seeds, context_pack.Subgraph(nodes, edges), "0123456789ab", 100_000).text


def test_context_pack_and_impact_unchanged_by_new_edge_kinds(tmp_path, capsys):
    """Decision 1: K2's pointer lines and K3's impact groups read `references`, `imports`, `tests` and the routes, so the
    new kinds' edges, taken out of the store, change neither."""
    repo = py_indexed(tmp_path)
    rows = read(repo, graph_store.dump)
    assert {e[2] for e in rows["edges"]} >= set(PY_KINDS)
    argv = ["impact", "--path", "shop/api.py", "--path", "blog/urls.py"]
    code, before = py_cli(capsys, repo, *argv)
    assert code == 0 and "POST /orders (shop/api.py:9)" in before and "ANY /articles (blog/urls.py:7)" in before
    assert "- shop/tests/test_api.py references shop/api.py" in before  # the mention the new `calls` edge sits beside
    full = _pack_text(rows, ())
    assert "shop/api.py:" in full and "referenced from" in full  # the pack is not empty
    assert _pack_text(rows, PY_NEW_KINDS) == full
    conn = sqlite3.connect(store_of(repo))
    try:
        with conn:
            conn.executemany("DELETE FROM edges WHERE kind = ?", [(kind,) for kind in PY_NEW_KINDS])
    finally:
        conn.close()
    assert not {e[2] for e in read(repo, graph_store.dump)["edges"]} & set(PY_NEW_KINDS)
    assert py_cli(capsys, repo, *argv) == (0, before)
