"""K9c-py, the Python walker: how a name is used, receiver refs, binds, route handlers and the metaclass in a signature."""

from __future__ import annotations

import ast

import pytest

from agentflow import graph_model as gm
from agentflow.graph_bind_python import UNWRAP_MAX, annotated_type
from agentflow.graph_model import EXTRACTOR_VERSIONS, Bind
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
