"""K9c-py, the Python walker: how a name is used, receiver refs, binds, route handlers and the metaclass in a signature."""

from __future__ import annotations

import ast

import pytest

from agentflow import graph_model as gm
from agentflow.graph_bind_python import UNWRAP_MAX, annotated_type
from agentflow.graph_model import EXTRACTOR_VERSIONS, Bind, Wire
from agentflow.graph_python import extract


def _facts(src: str) -> gm.Facts:
    """The facts for `src`, proven to pass `check_facts` unchanged."""
    data = src.encode()
    facts = extract("m.py", data)
    assert gm.check_facts(gm.to_json(facts), "python", data.count(b"\n") + 1) == facts
    return facts


@pytest.mark.parametrize("src, want", [
    ("from s import f\ndef h():\n    f()\n", ("f", "h", "call")),
    ("from b import Base\nclass C(Base): pass\n", ("Base", "C", "inherit")),
    ("from typing import Generic\nfrom p import Proto\nclass C(Proto[int]): pass\n", ("Proto", "C", "inherit")),
    ("from d import deco\n@deco\ndef h(): pass\n", ("deco", "", "decorate")),
    ("from d import deco\n@deco(1)\ndef h(): pass\n", ("deco", "", "decorate")),
    ("from d import deco\nclass C:\n    @deco\n    def m(self): pass\n", ("deco", "C", "decorate")),
    ("from m import Order\ndef h(o: Order) -> Order: ...\n", ("Order", "h", "type")),
    ("from m import Order\ndef h() -> Order: ...\n", ("Order", "h", "type")),
    ("from m import Order\ndef h():\n    x: Order = 1\n", ("Order", "h", "type")),
    ("from m import Order\ndef h(o: Order):\n    return Order()\n", ("Order", "h", "call")),  # the strongest use wins
    ("from m import Order\ndef h(o: Order):\n    return Order\n", ("Order", "h", "type")),
    ("from m import Order\nclass C(Order):\n    def m(self):\n        Order()\n", ("Order", "C", "inherit")),
])
def test_ref_how(src, want):
    assert want in {(r.name, r.scope, r.how) for r in _facts(src).refs}


def test_how_is_per_name_and_scope():
    src = "from m import Order\ndef h(o: Order):\n    return Order()\ndef k(o: Order): ...\n"
    got = {(r.name, r.scope, r.how) for r in _facts(src).refs}
    assert {("Order", "h", "call"), ("Order", "k", "type")} <= got


def test_receiver_refs():
    src = ("from r import Repo\nclass S(Base):\n    repo: Repo\n    def place(self, svc: Repo):\n"
           "        self.repo.save()\n        svc.load()\n        super().close()\n        self.audit()\n        other.x()\n")
    names = {(r.name, r.scope, r.how) for r in _facts(src).refs}
    assert {("self.repo.save", "S.place", "call"), ("svc.load", "S.place", "call"),
            ("super.close", "S.place", "call"), ("self.audit", "S.place", "call")} <= names
    assert not any(n.startswith("other") for n, _, _ in names)  # an unbound head makes no ref


def test_a_local_bind_is_a_receiver_and_a_bare_name_is_not():
    src = "from m import T, Repo\ndef f(svc: Repo):\n    x = T()\n    x.run()\n    return svc\n"
    names = {(r.name, r.scope) for r in _facts(src).refs}
    assert ("x.run", "f") in names and ("T", "f") in names
    assert ("svc", "f") not in names and ("x", "f") not in names


def test_cls_is_a_receiver_head():
    src = "class C:\n    @classmethod\n    def make(cls):\n        return cls.build()\n"
    assert ("cls.build", "C.make", "call") in {(r.name, r.scope, r.how) for r in _facts(src).refs}


@pytest.mark.parametrize("src, bind", [
    ("from m import T\ndef f(x: T): ...\n", Bind("f", "x", "T", (), "param", 2)),
    ("from m import T\ndef f(x: Optional[T]): ...\n", Bind("f", "x", "T", (), "param", 2)),
    ("from m import T\ndef f(x: typing.Optional[T]): ...\n", Bind("f", "x", "T", (), "param", 2)),
    ("from m import T\ndef f(x: T | None): ...\n", Bind("f", "x", "T", (), "param", 2)),
    ("from m import T\ndef f(x: None | T): ...\n", Bind("f", "x", "T", (), "param", 2)),
    ("from m import T\ndef f(x: Annotated[T, 1]): ...\n", Bind("f", "x", "T", (), "param", 2)),
    ("from m import T\ndef f(x: 'm.T'): ...\n", Bind("f", "x", "m.T", (), "param", 2)),
    ("from m import T\ndef f(*, x: T = None): ...\n", Bind("f", "x", "T", (), "param", 2)),
    ("from m import T\nclass C:\n    def m(self, x: T): ...\n", Bind("C.m", "x", "T", (), "param", 3)),
    ("from m import T\nclass C:\n    x: T\n", Bind("C", "x", "T", (), "field", 3)),
    ("from m import T\nclass C:\n    def __init__(self):\n        self.x: T = None\n", Bind("C", "x", "T", (), "field", 4)),
    ("from m import T\nclass C:\n    def __init__(self, t: T):\n        self.x = t\n", Bind("C", "x", "T", (), "field", 4)),
    ("from m import T\nclass C:\n    def __init__(self):\n        self.x = T()\n", Bind("C", "x", "T", (), "field", 4)),
    ("from m import T\ndef f():\n    x = T()\n", Bind("f", "x", "T", (), "local", 3)),
    ("from m import T\ndef f():\n    x = m.T()\n", Bind("f", "x", "m.T", (), "local", 3)),
    ("from m import T\ndef f():\n    x: T = g()\n", Bind("f", "x", "T", (), "local", 3)),
    ("from m import T\ndef f() -> T: ...\n", Bind("f", "return", "T", (), "return", 2)),
    ("from m import T\nclass C:\n    def m(self) -> T: ...\n", Bind("C.m", "return", "T", (), "return", 3)),
])
def test_bind_shapes(src, bind):
    assert bind in _facts(src).binds


def test_a_field_copied_from_an_unannotated_parameter_gives_no_bind():
    src = "class C:\n    def __init__(self, t):\n        self.x = t\n"
    assert _facts(src).binds == ()


def test_a_field_copied_from_a_parameter_only_in_init():
    src = "from m import T\nclass C:\n    def other(self, t: T):\n        self.x = t\n"
    assert not [b for b in _facts(src).binds if b.how == "field"]


@pytest.mark.parametrize("annotation", ["list[T]", "Union[A, B]", "f()", "'T[int]'", "'a b'", "'Ördér'", "dict[str, T]",
                                        "Optional[list[T]]", "T | int", "Annotated[list[T], 1]", "1"])
def test_annotations_that_give_no_bind(annotation):
    facts = _facts(f"def f(x: {annotation}): ...\n")
    assert not [b for b in facts.binds if b.name == "x"]


@pytest.mark.parametrize("annotation, want", [
    ("T", "T"), ("a.b.T", "a.b.T"), ("Optional[T]", "T"), ("'a.T'", "a.T"), ("Optional[Optional[T]]", "T"),
    ("Optional[Annotated[T | None, 1]]", "T"), ("list[T]", None), ("Union[A, B]", None), ("None", None),
    ("'1a'", None), ("Annotated[T]", None),
])
def test_annotated_type(annotation, want):
    assert annotated_type(ast.parse(annotation, mode="eval").body) == want
    assert annotated_type(None) is None


def test_unwrap_is_bounded():
    assert UNWRAP_MAX == 4
    four = "Optional[" * 4 + "T" + "]" * 4
    five = "Optional[" * 5 + "T" + "]" * 5
    assert annotated_type(ast.parse(four, mode="eval").body) == "T"
    assert annotated_type(ast.parse(five, mode="eval").body) is None
    deep = "Optional[" * 50 + "T" + "]" * 50
    facts = _facts(f"def f(x: {deep}): ...\n")  # no bind, no exception
    assert not [b for b in facts.binds if b.name == "x"]


def test_future_annotations_give_the_same_binds():
    body = ("from m import T\nclass C:\n    x: T\n    def __init__(self, t: Optional[T], u: 'T'):\n        self.y = t\n"
            "    def run(self) -> T:\n        z: T = 1\n        w = T()\n")
    plain = {(b.owner, b.name, b.type, b.how) for b in _facts(body).binds}
    future = {(b.owner, b.name, b.type, b.how) for b in _facts("from __future__ import annotations\n" + body).binds}
    assert plain == future and len(plain) == 7


def test_decorator_routes_carry_their_handler():
    src = ('from fastapi import APIRouter\nrouter = APIRouter(prefix="/o")\n@router.post("")\ndef create_order(): ...\n'
           'class V:\n    @router.get("/v")\n    def get(self): ...\n')
    assert {(r.path, r.handler) for r in _facts(src).routes} == {("/o", "create_order"), ("/o/v", "V.get")}


def test_a_nested_route_function_has_no_handler():
    src = ('from fastapi import APIRouter\nrouter = APIRouter()\n'
           'def outer():\n    @router.get("/a")\n    def inner(): ...\n'
           'class A:\n    class B:\n        @router.get("/b")\n        def m(self): ...\n'
           'if True:\n    @router.get("/c")\n    def cond(): ...\n')
    routes = _facts(src).routes
    assert {(r.path, r.handler) for r in routes} == {("/a", ""), ("/b", ""), ("/c", "")}


def test_metaclass_name_is_kept_and_other_keywords_elided():
    sig = {d.name: d.signature for d in _facts(
        'class S(metaclass=ABCMeta, token="secret"): ...\n'
        'class T(metaclass=abc.ABCMeta): ...\n'
        'class U(metaclass=make("secret")): ...\n'
        'class V(Base, **opts): ...\n').defs}
    assert sig == {
        "S": "class S(metaclass=ABCMeta, token=...)",
        "T": "class T(metaclass=abc.ABCMeta)",
        "U": "class U(metaclass=...)",
        "V": "class V(Base, **opts)",
    }
    assert "secret" not in repr(sig)


def test_extractor_version():
    assert EXTRACTOR_VERSIONS["python"] == "4"


def test_non_ascii_names_are_dropped_and_counted_once():
    facts = _facts("def g(é: T, y: Ünï, ok: T): ...\n")
    assert [(b.name, b.type) for b in facts.binds] == [("ok", "T")]
    assert [n for n in facts.notes if n.startswith("dropped 2 binds")]


def test_hostile_binds_and_refs():
    params = "def f(" + ", ".join(f"a{i}: T" for i in range(10_000)) + "): ...\n"
    chain = "class C0: ...\n" + "".join(f"class C{i}(C{i - 1}): ...\n" for i in range(1, gm.MAX_REFS + 1_000))
    facts = _facts("from m import T\n" + params + chain)
    assert len(facts.binds) == gm.MAX_BINDS
    assert any(n.startswith("cut binds") for n in facts.notes)
    assert len(facts.refs) == gm.MAX_REFS and any(n.startswith("cut references") for n in facts.notes)


# --- wiring: Depends, entities and queries (Task 3) ---

FASTAPI = ("from fastapi import Depends, APIRouter\nfrom typing import Annotated\nfrom .svc import OrderService, get_svc\n"
           "router = APIRouter()\n@router.post('/orders')\n"
           "def create(body: dict, svc: OrderService = Depends(get_svc), db=Depends(get_db),\n"
           "           repo: Annotated[Repo, Depends()] = None): ...\n")


def _refs(facts: gm.Facts) -> set[tuple[str, str, str]]:
    return {(r.name, r.scope, r.how) for r in facts.refs}


def _queries(facts: gm.Facts) -> set[tuple[str, str]]:
    return {(w.src, w.dst) for w in facts.wires if w.how == "query"}


def test_depends_gives_refs_binds_and_a_register_wire():
    f = _facts(FASTAPI)
    assert {("get_svc", "create", "call"), ("get_db", "create", "call"), ("Repo", "create", "call")} <= _refs(f)
    assert Bind("create", "db", "get_db", (), "param", 6) in f.binds
    assert Wire("register", "OrderService", "get_svc", 6) in f.wires
    assert not [w for w in f.wires if w.dst in ("get_db", "Repo")]  # no annotation, or Depends() on the annotation


def test_security_and_a_keyword_dependency_are_providers_too():
    src = ("import fastapi\nfrom fastapi import Security\n"
           "def h(a=Security(check), b: T = fastapi.Depends(dependency=make)): ...\n")
    f = _facts(src)
    assert {("check", "h", "call"), ("make", "h", "call")} <= _refs(f)
    assert Bind("h", "a", "check", (), "param", 3) in f.binds
    assert Wire("register", "T", "make", 3) in f.wires


def test_depends_without_the_fastapi_import_gives_no_wire():
    f = _facts(FASTAPI.replace("from fastapi import Depends, APIRouter", "from fastapi import APIRouter\nfrom myapp.di import Depends"))
    assert not f.wires
    assert ("get_svc", "create", "call") not in _refs(f)
    assert not [b for b in f.binds if b.name == "db"]


def test_depends_on_a_relative_or_star_import_gives_no_wire():
    for line in ("from .fastapi import Depends", "from fastapi import *"):
        f = _facts(f"{line}\ndef h(x: T = Depends(p)): ...\n")
        assert not f.wires and ("p", "h", "call") not in _refs(f)


def test_depends_on_a_non_name_gives_nothing():
    src = ("from fastapi import Depends\n"
           "def h(a=Depends(lambda: 1), b=Depends(get()), c=Depends(items[0]), d=Depends(make('x').y), e=Depends()): ...\n")
    f = _facts(src)
    assert not f.wires and not f.binds
    assert not [r for r in f.refs if r.how == "call" and r.scope == "h" and r.name != "Depends"]


def test_same_file_provider_returning_the_annotation_gives_no_wire():
    src = ("from fastapi import Depends\nclass Repo: ...\nclass Impl(Repo): ...\n"
           "def get_repo() -> Repo: ...\ndef get_impl() -> Impl: ...\n"
           "def a(r: Repo = Depends(get_repo)): ...\n"
           "def b(r: Repo = Depends(get_impl)): ...\n"
           "def c(r: Repo = Depends(Repo)): ...\n"
           "def d(r: Repo = Depends(Impl)): ...\n")
    f = _facts(src)
    assert {(w.src, w.dst) for w in f.wires if w.how == "register"} == {("Repo", "get_impl"), ("Repo", "Impl")}
    assert ("get_repo", "a", "call") in _refs(f)


def test_a_providers_own_depends_parameters_are_read():
    src = "from fastapi import Depends\ndef get_db(): ...\ndef get_user(db: Db = Depends(get_db)): ...\n"
    f = _facts(src)
    assert ("get_db", "get_user", "call") in _refs(f)
    assert Wire("register", "Db", "get_db", 3) in f.wires


def test_a_method_parameter_with_depends_is_scoped_to_the_method():
    src = "from fastapi import Depends\nclass V:\n    def get(self, s: S = Depends(prov)): ...\n"
    f = _facts(src)
    assert ("prov", "V.get", "call") in _refs(f)
    assert Wire("register", "S", "prov", 3) in f.wires


def test_django_entity_and_query_wires():
    src = ("from django.db import models\nfrom django.shortcuts import get_object_or_404\n"
           "class Order(models.Model):\n    pass\n"
           "def detail(request, pk):\n    return get_object_or_404(Order, pk=pk)\n")
    f = _facts(src)
    assert Wire("entity", "Order", "Order", 3) in f.wires and Wire("query", "detail", "Order", 6) in f.wires


def test_django_model_imported_directly_and_through_the_package():
    src = ("from django.db.models import Model\nimport django.db.models\n"
           "class A(Model): ...\nclass B(django.db.models.Model): ...\nclass C(Other): ...\n")
    assert {w.src for w in _facts(src).wires if w.how == "entity"} == {"A", "B"}


def test_sqlalchemy_entity_by_tablename_and_by_mapped():
    src = ("from sqlalchemy.orm import Mapped\n"
           "class A(Base):\n    __tablename__ = 'a'\n"
           "class B(Base):\n    id: Mapped[int]\n"
           "class C(Base):\n    name: str\n"
           "class D(Base):\n    __table__ = t\n")
    assert {w.src for w in _facts(src).wires if w.how == "entity"} == {"A", "B", "D"}


def test_a_star_import_binds_nothing():
    src = "from sqlalchemy import *\ndef f():\n    return select(Order)\n"
    assert not _facts(src).wires


def test_a_tablename_without_a_sqlalchemy_import_gives_no_entity():
    src = "class A(Base):\n    __tablename__ = 'a'\nclass B(Base):\n    id: Mapped[int]\n"
    assert not _facts(src).wires


def test_sqlalchemy_select_and_session_methods():
    src = ("from sqlalchemy import select\nfrom sqlalchemy.orm import Session\nfrom mine import MySession\n"
           "class Repo:\n"
           "    def __init__(self, session: Session):\n        self.session = session\n"
           "    def find(self):\n        return self.session.execute(select(Order))\n"
           "    def save(self):\n        order = Order()\n        self.session.add(order)\n"
           "    def load(self, session: Session):\n        session.get(Item, 1)\n        session.query(Thing)\n"
           "        session.add(Other())\n        session.delete(unknown)\n"
           "    def mine(self, session: MySession):\n        session.add(Order())\n        session.get(Item, 1)\n")
    assert _queries(_facts(src)) == {("Repo.find", "Order"), ("Repo.save", "Order"), ("Repo.load", "Item"),
                                     ("Repo.load", "Thing"), ("Repo.load", "Other")}


def test_a_session_through_an_alias_and_a_local():
    src = ("import sqlalchemy as sa\nfrom sqlalchemy.ext.asyncio import AsyncSession\n"
           "def a(s: AsyncSession, o: Order):\n    s.add(o)\n    s.merge(o)\n"
           "def b():\n    s: sa.orm.Session = make()\n    s.get(Item, 1)\n    sa.delete(Gone)\n")
    assert _queries(_facts(src)) == {("a", "Order"), ("b", "Item"), ("b", "Gone")}


def test_an_argument_with_two_types_gives_no_instance_wire():
    src = ("from sqlalchemy.orm import Session\ndef f(s: Session):\n    o = A()\n    o = B()\n    s.add(o)\n")
    assert not _queries(_facts(src))


def test_a_projects_own_names_give_no_wire():
    src = ("from .orm import select\nfrom .base import Model\nfrom shop.orm import *\nfrom shop.db import Session\n"
           "class Model2(Model): ...\nclass Model: ...\nclass A(Model):\n    __tablename__ = 'a'\n"
           "def f(s: Session):\n    s.add(Order())\n    return select(Order)\n")
    assert not _facts(src).wires


def test_an_unknown_library_changes_only_the_wires():
    body = ("from m import T\nclass C{base}:\n    def __init__(self, t: T):\n        self.t = t\n"
            "    {deco}\n    def run(self):\n        return T()\n")
    plain = _facts(body.format(base="", deco=""))
    other = _facts("from injector import inject\nfrom peewee import Model\n" + body.format(base="(Model)", deco="@inject"))
    assert not plain.wires and not other.wires
    assert other.notes == plain.notes and other.routes == plain.routes
    key = {(b.owner, b.name, b.type, b.how) for b in plain.binds}
    assert key == {(b.owner, b.name, b.type, b.how) for b in other.binds}


def test_a_non_ascii_provider_is_dropped_and_counted_once():
    f = _facts("from fastapi import Depends\ndef h(a=Depends(é), b: T = Depends(ok)): ...\n")
    assert [(w.src, w.dst) for w in f.wires] == [("T", "ok")]
    assert [n for n in f.notes if n.startswith("dropped 1 wiring records")]


def test_hostile_depends():
    params = ", ".join(f"p{i}: T{i} = Depends(d{i})" for i in range(10_000))
    f = _facts(f"from fastapi import Depends\ndef f({params}): ...\n")
    assert len(f.wires) == gm.MAX_WIRES and len(f.binds) == gm.MAX_BINDS
    assert len([n for n in f.notes if n.startswith("cut wires")]) == 1
    assert len([n for n in f.notes if n.startswith("cut binds")]) == 1
    assert len(f.refs) <= gm.MAX_REFS
