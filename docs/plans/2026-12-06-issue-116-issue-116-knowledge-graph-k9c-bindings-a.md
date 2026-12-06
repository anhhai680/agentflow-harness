# Knowledge graph K9c-py: Python call facts, bindings and data access — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Python a language with call facts: the walker says how each name is used, notes receiver calls and typed
members, ties routes to their handlers, reads FastAPI `Depends`, ABC/Protocol, Django and SQLAlchemy wiring and Django
`urls.py`; the resolver turns them into `handled_by`, `calls`, `inherits`, `binds` and `stores` edges; `graph flow` stops
treating Python (and then TypeScript and JavaScript) as a fallback language.

**Architecture:** The worker side grows in `graph_python.py` (refs, binds, handlers), a new `graph_bind_python.py` (the
wiring reader, gated by `graph_bind`'s new `python` rows) and `graph_http_python.py` (Django URLs). The resolver reuses
`ScriptScope` for Python (it already resolves Python imports through `_python_plan`), with Python call-target, handler,
store and name-fallback rules beside the TypeScript ones. `graph_walk.CALL_FACT_LANGS` gains `python` only in the task
whose fixture flow passes end to end, and the JS languages in a task of their own.

**Tech Stack:** Python 3.12 stdlib (`ast`, `re`, `dataclasses`), PyYAML for fixtures, pytest. No new dependency;
`graph_worker.py`, its pins and its lock do not change.

**Spec:** `docs/agentflow-issue-116-proposal.md` (K9c-py), over `docs/agentflow-agentflow-knowledge-graph-k9-proposal.md`
(§1, §2, §4, Decisions 1 to 49). Read the spec's §1 to §5 for the task you build; the K9 proposal only by section.

## Global Constraints

- Engine dependencies stay stdlib + `pyyaml>=6`; `graph_worker.py`, its pins and `graph_worker.py.lock` do not change.
- No project strings in the engine: `test_portability.py` stays green; fixture names are invented.
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical.
- No config key, CLI flag, JSON key, MCP argument, dashboard route, prompt text, PR-body text, edge kind or node kind
  changes (spec "Contracts", "Boundaries: Ask first"). The only model change is `WIRE_HOWS` gaining `"query"`.
- `EXTRACTOR_VERSIONS["python"] = "4"` ("how a name is used, receiver calls, typed members, handlers").
- Repository bytes are read only in the worker with `ast`; never `compile`, `eval`, `exec`, `import`, or `re.compile` a
  repository string; a string annotation is never parsed; every walk keeps an explicit stack (no recursion on tree depth).
- Every identifier passes `graph_model.ident` (ASCII, `SAFE_ID`), every record passes `check_facts`, every list is cut to
  its cap (`MAX_REFS` 20000, `MAX_BINDS` 5000, `MAX_WIRES` 2000, `MAX_ROUTES` 5000, `ROUTES_PER_HANDLER`) with one note.
- Every adapter is selected by the file's imports (`graph_bind.gated`), never by a project's names; an unrecognised
  library costs only its edge: no wire, no note, no drop.
- Every inference without a declaration is `heuristic`; the resolver stays within `MAX_LOOKUPS` (50 000),
  `MAX_SAME_NAME` (8), `INHERIT_DEPTH` (4), `MAX_IMPL_FILES` (1000) and `NAME_FALLBACK_MAX` (3).
- Never: follow an `include` into another file for a prefix; parse a `re_path` regex beyond literal segments and named
  groups; let the Python name fallback run in a TypeScript, TSX, C#, Java or Go file; change a C# or Node fact or edge.
- `uvx ruff@0.17.4 check .` prints `All checks passed!` before every commit.
- Security overlay: the worker readers handle untrusted input; the final review uses the `security-auditor` agent.

## Decisions this plan makes (the spec leaves them to the plan)

1. **The abstract-class record.** No new record. A Python class is abstract when one of its `inherit` refs (scope = the
   class) is gated to `ABC` or `Protocol`, or its signature names `metaclass=<N>` with `N` gated to `ABCMeta`. To make
   the second readable, `graph_python._signature` keeps a class keyword's value when it is a plain dotted name
   (`metaclass=ABCMeta`, `metaclass=abc.ABCMeta`); any other value stays `...`. `graph_bind.python_abstract` decides.
2. **A provider's declared type.** The walker writes a `return` bind (`Bind(owner=<def dotted name>, name="return",
   type=<T>, args=(), how="return", line)`) for each function or method whose return annotation reduces to a type. A
   `Depends(p)` parameter with no annotation gets a `param` bind of type `p` as written. The resolver's
   `ScriptScope.types(name)` reads a name that means a function as the classes its `return` bind means (one hop), so a
   provider in another file is followed without the walker knowing it.
3. **`as_view`.** A Django route with `X.as_view(...)` carries `Route.handler = "<X as written>.as_view"`; the resolver
   strips `.as_view` and ties the route to each method of `graph_bind.VIEW_VERBS["python"]` the class defines.
4. **The Python scope is `ScriptScope`.** `ScriptScope.of` reads another file of the same family (Python with Python,
   JS with JS); `symbols` uses no barrel hop for Python (depth 0). `_imports_here` also matches the `py:` keys of the
   path (`_python_keys`), since a Python import plan names `py:` keys, not `path:` keys.
5. **Which calls fall back (q3, Amendment 2).** A Python `call` ref falls back to its last segment only when it is a
   receiver call (head `self` or `cls`, or a bind's name), the rules left it with no target, and its receiver bind (if
   any) means no class of the repository. `super.m`, a ref whose head an import binds and a ref whose head is an own
   top-level definition never fall back. An unannotated parameter's `x.m` makes no ref (spec §1: a receiver ref needs
   `self`, `cls`, `super` or a bind), so it has no fallback; `self.x.m` with an untyped `self.x` does.
6. **The Python gate shape.** `gated("python", written, imports)`: `written` is the name as written (dotted allowed);
   its last segment is the row key in `IMPORT_GATES["python"]`. The head must be bound by an absolute import (level 0,
   never `*`); the import's full name is `<module>.<name>` for `from m import n`, `<alias>` (the top package) for a bare
   `import a.b` that binds `a`, else `<module>`; `full + rest` must be `<prefix>.<key>` with `prefix` equal to a listed
   module or starting with `<listed module>.`.
7. **The K9b fallback fixture moves to Java** (`tests/fixtures/graph/k9b/java/`): Go has no route reader
   (`graph_http_go.py` reads client calls only), Java has Spring routes and no call facts.
8. **Files.** The wiring reader is `graph_bind_python.py` (new), since `graph_python.py` would pass ~600 lines; it also
   holds `annotated_type`, which `graph_python.py` imports. All resolver work stays in `graph_resolve.py`.

## File Structure

| File | Responsibility | Interface (new or changed) | Imported by |
|---|---|---|---|
| `agentflow/graph_model.py` | records, caps, `check_facts` | `WIRE_HOWS` + `"query"`; `EXTRACTOR_VERSIONS["python"] = "4"` | everything graph |
| `agentflow/graph_bind.py` | pure library-name tables and gates | python rows (below); `gated` Python shape; `python_abstract(signature, bases, imports) -> bool` | walkers, `graph_resolve` |
| `agentflow/graph_bind_python.py` (new) | worker: Python wiring (Depends, Django/SQLAlchemy entities, query wires), annotation reduction | `UNWRAP_MAX = 4`; `annotated_type(node) -> str \| None`; `Wiring`; `read(tree, imports, binds, line) -> Wiring` | `graph_python` |
| `agentflow/graph_python.py` | worker: Python facts | `Ref.how`, receiver refs, binds, `return` binds, keeps `metaclass=<name>`; passes `path` to `read_http` | `graph_worker` |
| `agentflow/graph_http_python.py` | worker: routes and calls | `INCLUDE_DEPTH = 4`; `read(tree, imports, lines, path="")`; `Route.handler` on decorator routes; Django `urls.py` | `graph_python` |
| `agentflow/graph_resolve.py` | facts → edges | `PY_NAME_STOPLIST`; `fallback_name(ref, lang="javascript")`; `python_call_targets`; `_python_handlers`; `_python_stores`; `ScriptScope.types`/`field`; python keys in `provided`/`wanted` | `graph_build`, `graph_walk` |
| `agentflow/graph_walk.py` | flows | `CALL_FACT_LANGS` | `flow.py`, `graph_mcp`, `graph_view` |
| `agentflow/tests/test_graph_python_k9c.py` (new) | walker facts, gates, Django URLs, hostile input, query wire | — | — |
| `agentflow/tests/test_graph_resolve_k9c.py` (new) | resolution, binds caps, stores, fallback, fixture edges and flows | — | — |
| `agentflow/tests/fixtures/graph/k9-python/` (new) | FastAPI + SQLAlchemy app, Django app, `expected_edges.yaml`, `expected_flow.yaml` | — | — |
| `agentflow/tests/fixtures/graph/k9b/java/` (new), `k9b/python/` (removed) | K9b's fallback fixture | — | `test_graph_flow_k9b.py` |

`graph_bind.py`'s python rows (Task 1), each line one library:

```python
IMPORT_GATES["python"] = {"Depends": ("fastapi",), "Security": ("fastapi",),
                          "ABC": ("abc",), "ABCMeta": ("abc",), "Protocol": ("typing", "typing_extensions"),
                          "Model": ("django.db.models",),
                          "get_object_or_404": ("django.shortcuts",), "get_list_or_404": ("django.shortcuts",),
                          "select": ("sqlalchemy",), "insert": ("sqlalchemy",), "update": ("sqlalchemy",),
                          "delete": ("sqlalchemy",), "Mapped": ("sqlalchemy.orm",),
                          "Session": ("sqlalchemy.orm",), "scoped_session": ("sqlalchemy.orm",),
                          "AsyncSession": ("sqlalchemy.ext.asyncio",)}
PROVIDERS = {"python": frozenset({"Depends", "Security"})}                 # FastAPI
ABSTRACT_BASES = {"python": frozenset({"ABC", "Protocol"})}                # abc, typing
ABSTRACT_METAS = {"python": frozenset({"ABCMeta"})}                        # abc
ENTITY_BASES["python"] = frozenset({"Model"})                              # Django
ENTITY_TABLES = {"python": frozenset({"__tablename__", "__table__"})}      # SQLAlchemy declarative
ENTITY_COLUMNS = {"python": frozenset({"Mapped"})}                         # SQLAlchemy 2.0
SESSIONS = {"python": frozenset({"Session", "AsyncSession", "scoped_session"})}
SESSION_METHODS = {"python": {"query": "type", "get": "type",              # first argument is the entity class
                              "add": "instance", "merge": "instance", "delete": "instance", "refresh": "instance"}}
QUERY_FUNCTIONS = {"python": frozenset({"select", "insert", "update", "delete",        # sqlalchemy
                                        "get_object_or_404", "get_list_or_404"})}      # django.shortcuts
MANAGERS = {"python": frozenset({"objects"})}                              # Django's default manager
VIEW_VERBS = {"python": ("get", "post", "put", "patch", "delete", "head", "options")}  # a class-based view's methods
AS_VIEW = "as_view"
```

`ENTITY_BASES` stays a dict built by `_js(...)`; the python row is added to it. Every new table is keyed by language, so
C# and JS read none of them.

## Review Focus

1. **A class-based view whose verb methods are inherited** (from a mixin or Django's generic views): the route exists,
   gets no `handled_by` edge, and nothing raises. Test in Task 6 (`test_as_view_without_own_verbs_has_no_handler`).
2. **`from __future__ import annotations` and string annotations everywhere**: binds read the same as unquoted ones for
   a plain dotted string, and give none for any other string, which is never parsed. Test in Task 2
   (`test_future_annotations_give_the_same_binds`).
3. **A `Depends` argument that is not a name** (`Depends(get_repo())`, `Depends(lambda: x)`, `Depends(*args)`): no ref,
   no wire, no bind, no note, no exception. Test in Task 3 (`test_depends_on_a_non_name_gives_nothing`).
4. **A project's own `Model`, `Depends` or `select`** (relative import, a same-file definition, `from x import *`): no
   wire. Test in Task 1 (`test_gated_python_shapes`) and Task 3 (`test_a_projects_own_names_give_no_wire`).
5. **A route decorator on a nested function** (`def make_app(): @app.get("/x") def h(): ...`): `Route.handler` is ""
   (no `Def` exists for a nested function), the resolver's existing no-handler rules apply (`_handlers`), and the
   facts still pass `check_facts`. Test in Task 2 (`test_a_nested_route_function_has_no_handler`).

---

### Task 1: Model and the Python rows of `graph_bind`

**Depends on:** none

**Files:**
- Modify: `agentflow/graph_model.py:48` (`WIRE_HOWS`)
- Modify: `agentflow/graph_bind.py` (tables above, `gated`, `python_abstract`)
- Test: `agentflow/tests/test_graph_model.py`, `agentflow/tests/test_graph_bind.py`

**Interfaces:**
- Produces: `graph_model.WIRE_HOWS == ("register", "handles", "entity", "view", "query")`; the tables in "File
  Structure"; `gated(lang: str, name: str, imports: Sequence[Import]) -> bool` (Python: `name` as written, Decision 6);
  `python_abstract(signature: str, bases: Sequence[str], imports: Sequence[Import]) -> bool` (Decision 1: `bases` are
  the class's `inherit` ref names).

- [x] **Step 1: Write the failing tests**

```python
# test_graph_model.py, beside test_wire_checks (its `_k9_with` / `_k9_check` helpers; a bad record makes check_facts None)
def test_query_wire_checks():
    assert _k9_check(_k9_with("wires", how="query", src="OrderRepo.list", dst="Order")) is not None
    for over in ({"dst": "Ördér"}, {"src": "a b"}, {"dst": ""}):
        assert _k9_check(_k9_with("wires", how="query", src="OrderRepo.list", dst="Order", **over)) is None, over

def test_a_cached_row_without_wires_still_loads():   # LATE_FIELDS: a python row cached before K9c has no `wires` key
    raw = gm.to_json(gm.Facts(lang="python")); del raw["wires"]
    assert gm.check_facts(raw, "python", 1, cached=True) is not None

# test_graph_bind.py
@pytest.mark.parametrize("written, imports, want", [
    ("Depends", [Import("fastapi", "Depends", "Depends", 0, 1)], True),
    ("fastapi.Depends", [Import("fastapi", "", "fastapi", 0, 1)], True),
    ("models.Model", [Import("django.db", "models", "models", 0, 1)], True),
    ("Model", [Import("django.db.models", "Model", "Model", 0, 1)], True),
    ("sqlalchemy.orm.Session", [Import("sqlalchemy.orm", "", "sqlalchemy", 0, 1)], True),
    ("Depends", [Import("fastapi.params", "Depends", "Depends", 0, 1)], True),     # a submodule of a listed module
    ("Model", [Import("models", "Model", "Model", 1, 1)], False),                 # relative: the project's own
    ("Model", [Import("django.db.models", "*", "", 0, 1)], False),                # a star import binds nothing
    ("Model", [], False),
    ("select", [Import("myapp.sql", "select", "select", 0, 1)], False),
    ("Thing", [Import("fastapi", "Thing", "Thing", 0, 1)], False),                # not a row
])
def test_gated_python_shapes(written, imports, want):
    assert gated("python", written, imports) is want

def test_gated_is_unchanged_for_js_and_csharp(): ...   # the existing cases still pass, and gated("typescript", "models.Model", ...) is False

@pytest.mark.parametrize("signature, bases, imports, want", [
    ("class S(ABC)", ["ABC"], [Import("abc", "ABC", "ABC", 0, 1)], True),
    ("class S(abc.ABC)", ["abc.ABC"], [Import("abc", "", "abc", 0, 1)], True),
    ("class P(Protocol)", ["Protocol"], [Import("typing_extensions", "Protocol", "Protocol", 0, 1)], True),
    ("class S(metaclass=ABCMeta)", [], [Import("abc", "ABCMeta", "ABCMeta", 0, 1)], True),
    ("class S(ABC)", ["ABC"], [], False),                                          # a project's own ABC
    ("class S(Base)", ["Base"], [Import("abc", "ABC", "ABC", 0, 1)], False),
])
def test_python_abstract(signature, bases, imports, want):
    assert python_abstract(signature, bases, imports) is want

def test_is_abstract_type_still_says_no_for_python():
    assert is_abstract_type("python", "class S(ABC)") is False
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_model.py agentflow/tests/test_graph_bind.py --import-mode=prepend -q`
Expected: FAIL (`query` not in `WIRE_HOWS`; `python_abstract` not defined; Python gate cases False).

- [x] **Step 3: Implement**

`WIRE_HOWS` gains `"query"` (comment: "a call in `src` is typed over entity `dst`", K9c). Add the tables. `gated` gains a
`lang == "python"` branch (Decision 6), the JS branch unchanged. `python_abstract` reads `metaclass=` from the signature
with one engine-defined pattern `metaclass=([A-Za-z_][A-Za-z0-9_.]*)`. Update `graph_bind`'s module docstring with one
paragraph on the Python gate.

- [x] **Step 4: Run the tests to verify they pass**

Run: the Step 2 command. Expected: PASS.

- [x] **Step 5: Lint and commit** — `uvx ruff@0.17.4 check .` → `All checks passed!`; the runner commits.

---

### Task 2: The Python walker: how a name is used, receiver refs, binds and handlers

**Depends on:** Task 1

**Files:**
- Create: `agentflow/graph_bind_python.py` (this task: `UNWRAP_MAX`, `annotated_type` only)
- Modify: `agentflow/graph_python.py` (`_facts`, `_signature`, `_references`, new `_binds`)
- Modify: `agentflow/graph_http_python.py:122-147` (`_routes` writes `Route.handler`)
- Modify: `agentflow/graph_model.py:30` (`EXTRACTOR_VERSIONS["python"] = "4"`)
- Test: `agentflow/tests/test_graph_python_k9c.py`; adjust the expected refs in `agentflow/tests/test_graph_python.py`
  where they now carry a `how` or a receiver ref

**Interfaces:**
- Consumes: `graph_bind.merge_how`, `graph_model.ident`.
- Produces:
  - `graph_bind_python.annotated_type(node: ast.expr | None) -> str | None`: the dotted name `T` an annotation means,
    read through `Optional[T]`, `typing.Optional[T]`, `T | None`, `None | T`, `Annotated[T, ...]` and a string constant
    that fully matches `[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*`, at most `UNWRAP_MAX` (4) wrappers deep; None
    for any other shape (`list[T]`, `Union[A, B]`, a call, a non-ASCII name: `ident` fails).
  - `Facts.refs`: each with `how` per spec §1 (`call`, `inherit` for a base, its `Subscript` value too, `decorate`,
    `type` for a parameter, return or variable annotation's names), merged per `(name, scope)` with `merge_how`; plus
    receiver refs whose head is `self`, `cls`, `super` (written `super.m` for `super().m`) or a name with a `param`,
    `field` (as `self.x`) or `local` bind in the ref's scope.
  - `Facts.binds`: `param` (owner = the def's dotted name: `f`, `C.m`), `field` (owner = the class: class-level
    `x: T`, `self.x: T = ...`, `self.x = p` in `__init__` with `p` an annotated parameter, `self.x = T(...)`), `local`
    (owner = the def: `x = T(...)`, `x: T = ...`), `return` (Decision 2); `T(...)`'s type is the called dotted name.
    A bind whose type fails `ident` is dropped and counted (`dropped N binds ...` note, a new `_Drops` kind).
  - `Route.handler`: the decorated function's dotted name when it is a top-level function (`create_order`) or a method
    of a top-level class (`OrderView.get`); "" for any other function.
  - A class signature keeps `metaclass=<dotted name>` (Decision 1).

- [x] **Step 1: Write the failing tests** (table-driven, each source a few lines, through `graph_python.extract("m.py", src)`)

```python
@pytest.mark.parametrize("src, want", [
    ("from s import f\ndef h():\n    f()\n", ("f", "h", "call")),
    ("from b import Base\nclass C(Base): pass\n", ("Base", "C", "inherit")),
    ("from typing import Generic\nfrom p import Proto\nclass C(Proto[int]): pass\n", ("Proto", "C", "inherit")),
    ("from d import deco\n@deco\ndef h(): pass\n", ("deco", "", "decorate")),
    ("from m import Order\ndef h(o: Order) -> Order: ...\n", ("Order", "h", "type")),
    ("from m import Order\ndef h(o: Order):\n    return Order()\n", ("Order", "h", "call")),   # strongest use wins
])
def test_ref_how(src, want): ...   # want in {(r.name, r.scope, r.how) for r in facts.refs}

def test_receiver_refs():
    src = ("from r import Repo\nclass S(Base):\n    repo: Repo\n    def place(self, svc: Repo):\n"
           "        self.repo.save()\n        svc.load()\n        super().close()\n        self.audit()\n        other.x()\n")
    names = {(r.name, r.scope, r.how) for r in extract("s.py", src.encode()).refs}
    assert {("self.repo.save", "S.place", "call"), ("svc.load", "S.place", "call"),
            ("super.close", "S.place", "call"), ("self.audit", "S.place", "call")} <= names
    assert not any(n.startswith("other") for n, _, _ in names)   # an unbound head makes no ref

@pytest.mark.parametrize("src, bind", [
    ("from m import T\ndef f(x: T): ...\n", Bind("f", "x", "T", (), "param", 2)),
    ("from m import T\ndef f(x: Optional[T]): ...\n", Bind("f", "x", "T", (), "param", 2)),
    ("from m import T\ndef f(x: T | None): ...\n", Bind("f", "x", "T", (), "param", 2)),
    ("from m import T\ndef f(x: Annotated[T, 1]): ...\n", Bind("f", "x", "T", (), "param", 2)),
    ("from m import T\ndef f(x: 'm.T'): ...\n", Bind("f", "x", "m.T", (), "param", 2)),
    ("from m import T\nclass C:\n    x: T\n", Bind("C", "x", "T", (), "field", 3)),
    ("from m import T\nclass C:\n    def __init__(self, t: T):\n        self.x = t\n", Bind("C", "x", "T", (), "field", 4)),
    ("from m import T\nclass C:\n    def __init__(self):\n        self.x = T()\n", Bind("C", "x", "T", (), "field", 4)),
    ("from m import T\ndef f():\n    x = T()\n", Bind("f", "x", "T", (), "local", 3)),
    ("from m import T\ndef f() -> T: ...\n", Bind("f", "return", "T", (), "return", 2)),
])
def test_bind_shapes(src, bind): ...

@pytest.mark.parametrize("annotation", ["list[T]", "Union[A, B]", "f()", "'T[int]'", "'a b'", "'Ördér'", "dict[str, T]"])
def test_annotations_that_give_no_bind(annotation): ...   # no param bind for `x`

def test_future_annotations_give_the_same_binds(): ...     # Review Focus 2: with `from __future__ import annotations`
def test_unwrap_is_bounded():                              # Optional[Optional[...]] 50 deep: no bind, no exception
    ...
def test_decorator_routes_carry_their_handler():
    src = ('from fastapi import APIRouter\nrouter = APIRouter(prefix="/o")\n@router.post("")\ndef create_order(): ...\n'
           'class V:\n    @router.get("/v")\n    def get(self): ...\n')
    assert {(r.path, r.handler) for r in extract("a.py", src.encode()).routes} == {("/o", "create_order"), ("/o/v", "V.get")}
def test_a_nested_route_function_has_no_handler(): ...    # Review Focus 5: handler == "", facts pass check_facts
def test_metaclass_name_is_kept_and_other_keywords_elided():
    # `class S(metaclass=ABCMeta, token="secret")` -> signature "class S(metaclass=ABCMeta, token=...)"
    ...
def test_extractor_version(): assert EXTRACTOR_VERSIONS["python"] == "4"
def test_hostile_binds_and_refs():
    # 10 000 annotated parameters on one function and 10 000 classes in a chain: facts pass check_facts, binds cut to
    # MAX_BINDS with one "cut binds" note, no exception; non-ASCII parameter and annotation names dropped and counted.
    ...
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_python_k9c.py --import-mode=prepend -q`
Expected: FAIL (refs carry `how=""`, no binds, no handler, version "3").

- [x] **Step 3: Implement**

In `graph_python._facts`: build binds first (`_binds(tree, drops) -> list[Bind]`, one explicit-stack pass over top-level
functions and top-level classes' methods), derive `receivers: dict[str, set[str]]` (scope → bound names: the scope's
own `param`/`local` binds and its dotted ancestors'), then `_references(tree, known, receivers, drops)`. `_references`
keeps its explicit stack; `first` maps `(name, scope)` to `(line, how)` and merges with `merge_how`; the `how` comes
from the parent context the stack carries (a `Call`'s `func`, a `ClassDef`'s bases, a decorator list, an annotation
slot). `super().m` is written `super.m`. Cut `binds` with `_cut(..., MAX_BINDS, "binds", notes)` and pass them in
`Facts(binds=...)`. In `graph_http_python.read`, build `id(fn) -> dotted name` from `tree.body` before walking, and give
`_routes` the handler. Bump `EXTRACTOR_VERSIONS["python"]`. Update both module docstrings.

- [x] **Step 4: Run the tests to verify they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_python_k9c.py agentflow/tests/test_graph_python.py agentflow/tests/test_graph_http.py --import-mode=prepend -q`
Expected: PASS (existing tests updated only where a ref now carries a `how`, a receiver ref is new, or a route carries
its handler).

- [x] **Step 5: Lint and commit** — `uvx ruff@0.17.4 check .`; the runner commits.

---

### Task 3: Python wiring: `Depends`, entities and query wires

**Depends on:** Task 2

**Files:**
- Modify: `agentflow/graph_bind_python.py` (`Wiring`, `read`)
- Modify: `agentflow/graph_python.py` (`_facts` merges the wiring)
- Test: `agentflow/tests/test_graph_python_k9c.py`

**Interfaces:**
- Consumes: `graph_bind.gated`, `PROVIDERS`, `ENTITY_BASES`, `ENTITY_TABLES`, `ENTITY_COLUMNS`, `SESSIONS`,
  `SESSION_METHODS`, `QUERY_FUNCTIONS`; Task 2's binds and `annotated_type`.
- Produces:
  - `@dataclass class Wiring: refs: list[Ref]; binds: list[Bind]; wires: list[Wire]; dropped: int`
  - `read(tree: ast.Module, imports: Sequence[Import], binds: Sequence[Bind], line: Callable[[int | None], int]) -> Wiring`
  - Facts per spec §2: for a `Depends(p)`/`Security(p)` default or `Annotated[T, Depends(p)]` parameter (gated): a
    `Ref(p, line, <def>, "call")`; `Depends()` with no argument: `Ref(T, line, <def>, "call")`; a `param` bind of type
    `p` when the parameter has no annotation (Decision 2); `Wire("register", T, p)` when `T` is given, `p` is given,
    `p != T` and `p` is not a same-file function whose `return` bind is `T`. A provider's own parameters are read the
    same way (they are parameters of a function too).
  - `Wire("entity", C, C)` for a class with a gated `Model` base (Django), or, in a file with an import whose module
    is `sqlalchemy` or starts with `sqlalchemy.`, a class whose body assigns a name in `ENTITY_TABLES` or annotates a
    member with a gated `Mapped[...]`.
  - `Wire("query", <def dotted name>, X)` for a call inside a def: a gated `QUERY_FUNCTIONS` name with `X` (a dotted
    name) as first argument; or `<recv>.<m>(arg)` with `m` in `SESSION_METHODS`, where `<recv>` is a bind (`x`, or
    `self.x` through a `field` bind of the enclosing class) whose type is gated to a `SESSIONS` name: for `"type"`
    methods `X` is the argument; for `"instance"` methods `X` is the `param`/`local` bind type of the argument's name in
    the def (or of its dotted ancestors), or `T` for an inline `T(...)`.
  - The merged facts: refs merged into the walker's `(name, scope)` table with `merge_how` before the `MAX_REFS` cut;
    binds and wires cut to `MAX_BINDS`/`MAX_WIRES` with a note; `dropped` counted in one note.

- [x] **Step 1: Write the failing tests**

```python
FASTAPI = ("from fastapi import Depends, APIRouter\nfrom typing import Annotated\nfrom .svc import OrderService, get_svc\n"
           "router = APIRouter()\n@router.post('/orders')\n"
           "def create(body: dict, svc: OrderService = Depends(get_svc), db=Depends(get_db),\n"
           "           repo: Annotated[Repo, Depends()] = None): ...\n")

def test_depends_gives_refs_binds_and_a_register_wire():
    f = extract("api.py", FASTAPI.encode())
    assert {("get_svc", "create", "call"), ("get_db", "create", "call"), ("Repo", "create", "call")} <= refs(f)
    assert Bind("create", "db", "get_db", (), "param", 6) in f.binds
    assert Wire("register", "OrderService", "get_svc", 6) in f.wires
    assert not [w for w in f.wires if w.dst in ("get_db", "Repo")]   # no annotation, or Depends() on the annotation
def test_depends_without_the_fastapi_import_gives_no_wire(): ...     # same code, `from myapp.di import Depends`
def test_depends_on_a_non_name_gives_nothing(): ...                   # Review Focus 3
def test_same_file_provider_returning_the_annotation_gives_no_wire(): ...
def test_django_entity_and_query_wires():
    src = ("from django.db import models\nfrom django.shortcuts import get_object_or_404\n"
           "class Order(models.Model):\n    pass\n"
           "def detail(request, pk):\n    return get_object_or_404(Order, pk=pk)\n")
    f = extract("views.py", src.encode())
    assert Wire("entity", "Order", "Order", 3) in f.wires and Wire("query", "detail", "Order", 6) in f.wires
def test_sqlalchemy_entity_by_tablename_and_by_mapped(): ...
def test_sqlalchemy_select_and_session_methods():
    # `select(Order)` -> query Order; `self.session.add(order)` with `order = Order(...)` -> query Order;
    # `session.get(Item, 1)` with `session: Session` (from sqlalchemy.orm) -> query Item;
    # `session.add(order)` with `session: MySession` (not gated) -> no wire
    ...
def test_a_projects_own_names_give_no_wire(): ...   # Review Focus 4: own `class Model`, `from .orm import select`, star import
def test_an_unknown_library_changes_only_the_wires():
    # the same file with `from injector import inject` / `from peewee import Model`: refs, binds and routes equal the
    # file without those lines (but for the import's own refs); no wire, no new note
    ...
def test_hostile_depends(): ...   # 10 000 `Depends(p<n>)` parameters: refs/binds/wires within caps, one note each, no exception
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_python_k9c.py --import-mode=prepend -q`
Expected: FAIL (`read` not defined; no wires).

- [x] **Step 3: Implement** `Wiring` and `read` in `graph_bind_python.py` with one explicit-stack pass over top-level
defs and top-level classes' methods; `graph_python._facts` calls it after `_binds` and merges as above. Every name is
`ident`-checked before it becomes a record; a name that fails is counted in `dropped`.

- [x] **Step 4: Run the tests to verify they pass** — the Step 2 command, plus `agentflow/tests/test_graph_python.py`. Expected: PASS.

- [x] **Step 5: Lint and commit** — `uvx ruff@0.17.4 check .`; the runner commits.

---

### Task 4: Django `urls.py` routes

**Depends on:** Task 3

**Files:**
- Modify: `agentflow/graph_http_python.py` (`INCLUDE_DEPTH`, `read(..., path="")`, a Django reader)
- Modify: `agentflow/graph_python.py:43-53` (`extract` passes the path to `read_http`; it is never opened)
- Test: `agentflow/tests/test_graph_python_k9c.py`

**Interfaces:**
- Consumes: `graph_http.code_template`, `join`, `signature`, `Found`, `ROUTES_PER_HANDLER`; `graph_bind.AS_VIEW`.
- Produces: `INCLUDE_DEPTH = 4`; `DJANGO_GATE = ("django.urls", "django.conf.urls")`; `read(tree, imports, lines,
  path: str = "") -> Found`. The gate: the path's last segment is `urls.py` and an import binds `path` or `re_path` from
  a `DJANGO_GATE` module. Each route is `Route("http", "ANY", <template>, <name= literal or "">, line,
  signature("ANY", joined), "", handler)` with `handler` = the view's dotted name as written, or `"<X>.as_view"` for
  `X.as_view(...)`; a view of any other shape gives `handler=""`.

- [x] **Step 1: Write the failing tests**

```python
URLS = ("from django.urls import path, re_path, include\nfrom . import views\nfrom .views import OrderView\n"
        "api = [path('orders/', OrderView.as_view(), name='orders')]\n"
        "urlpatterns = [\n"
        "    path('orders/<int:pk>/', views.order_detail, name='order-detail'),\n"
        "    re_path(r'^archive/(?P<year>[0-9]{4})/$', views.archive),\n"
        "    re_path(r'^legacy/.*$', views.legacy),\n"
        "    path('api/', include(api)),\n"
        "    path('shop/', include('shop.urls')),\n"
        "]\n")

def test_django_routes():
    f = extract("app/urls.py", URLS.encode())
    assert {(r.method, r.path, r.handler, r.name) for r in f.routes} == {   # paths as `code_template` writes them
        ("ANY", "/orders/:", "views.order_detail", "order-detail"),
        ("ANY", "/archive/:", "views.archive", ""),
        ("ANY", "/api/orders", "OrderView.as_view", "orders")}  # `api` only through `include`: prefixed, no bare copy
    assert [n for n in f.notes if "routes" in n] == [<the one routes-skipped note `Found.notes` writes for 1 skip>]
def test_converters_become_parameters(): ...           # `<slug:s>`, `<s>`, `<path:p>` -> `:`
def test_another_files_include_gives_no_prefix_and_no_route(): ...
def test_not_named_urls_py_or_no_django_import_gives_no_route(): ...   # "app/routes.py"; urls.py importing from `myapp.urls`
def test_re_path_shapes():   # literal segments and whole-segment named groups only; never compiled
    # r"^a/(?P<x>\d+)/b$" -> "/a/:/b"; r"^a/(?P<x>\d+)-(?P<y>\d+)/$" -> skipped; r"^a\.b/$" -> skipped; r"(?P<x" -> skipped
    ...
def test_includes_nested_past_the_depth_and_cycles():   # 6 nested same-file includes -> routes to depth INCLUDE_DEPTH, a note; a list including itself -> read once
    ...
def test_hostile_urlpatterns():   # 100 000 entries: routes cut to MAX_ROUTES with a note, no exception, facts pass check_facts
    ...
```

- [x] **Step 2: Run the tests to verify they fail** — `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_python_k9c.py --import-mode=prepend -q`. Expected: FAIL (no Django routes).

- [x] **Step 3: Implement** a Django reader in `graph_http_python.py`: find the module-level list assigned to
`urlpatterns` (also `urlpatterns += [...]` of a list literal) and the module-level names assigned to list literals;
walk entries with an explicit stack of `(list node, prefix, depth, seen)`; a `path`/`re_path` call whose first argument
is a string literal and second is `include(<Name of a same-file list or an inline list>)` pushes that list with the
joined prefix (depth `INCLUDE_DEPTH`, no list twice, one note when cut); `include(<anything else>)` gives nothing.
Converters `<conv:name>`/`<name>` become `{name}` before `code_template`; a leading `/` is added. A `re_path` is read by
one engine-defined pattern per segment (`[A-Za-z0-9_~-]+` literal, or `\(\?P<[A-Za-z_][A-Za-z0-9_]*>[^()/]*\)` whole
segment) after one leading `^` and one trailing `$` are dropped; any other is `found.skip("routes")`. The repository
string is never compiled. Update the module docstring.

- [x] **Step 4: Run the tests to verify they pass** — the Step 2 command plus `agentflow/tests/test_graph_http.py`. Expected: PASS.

- [x] **Step 5: Lint and commit** — `uvx ruff@0.17.4 check .`; the runner commits.

---

### Task 5: The resolver: the Python scope, `handled_by`, `calls` and `inherits`

**Depends on:** Task 4

**Files:**
- Modify: `agentflow/graph_resolve.py` (`ScriptScope.of`, `ScriptScope.symbols` depth, new `ScriptScope.types` and
  `ScriptScope.field`, `python_call_targets`, `_python_handlers`, the Python branch of `resolve`, the module docstring)
- Test: `agentflow/tests/test_graph_resolve_k9c.py` (new); adjust `agentflow/tests/test_graph_resolve.py` only where a
  Python case now gains a `handled_by`/`calls`/`inherits` edge

**Interfaces:**
- Consumes: Task 2's facts; `graph_bind.AS_VIEW`, `VIEW_VERBS`.
- Produces:
  - `ScriptScope.of(file)`: a scope for a file of the same family (`"python"` or `JS_LANGS`), else None.
  - `ScriptScope.types(name: str) -> list[tuple[str, str]]`: `classes(name)`, else, for each function among
    `symbols(name)`, the classes its `return` bind's type means in its own file's scope (one hop).
  - `ScriptScope.field(file: str, cls: str, name: str) -> tuple[str, Bind] | None`: the first `field` bind `name` of
    `cls` or its supertypes (`_climb` order), with the file declaring it.
  - `python_call_targets(scope: ScriptScope, ref: Ref, own: Mapping[str, Def]) -> list[tuple[str, str]]` (spec §3
    `calls`: `self.m`/`cls.m`, `super.m`, `self.x.m` via `field`, `x.m` via a `param`/`local` bind of the ref's scope or
    a dotted ancestor, innermost first; the bind's type through `types`; `X.m`, `f`, `mod.f` through `symbols`, a
    method, a function or a class (the construct case)).
  - `_python_handlers(route, path, own, names) -> tuple[list[tuple[str, str]], str]`: the handler as an own definition,
    `Class.method`, or through `names.symbols` (`exact`); no handler: `_handlers(replace(route, handler=""), ...)`.
    `"<X>.as_view"` is handled in `resolve` by `py_handled`: each `VIEW_VERBS` method the classes of `X` define, `exact`
    when `X` means one class, `heuristic` for several (at most `MAX_SAME_NAME` classes).
  - In `resolve`, Python takes the `ScriptScope` path (imports, tests, references as today) plus, under
    `lookups.charged = True` and the `_Spent` guard: `py_handled`, `py_code` (`inherits` through `names.classes`,
    `calls` through `python_call_targets`, only for refs whose scope is an own definition). A receiver ref makes no
    `references` edge and spends no lookup (it already reaches no target in the final loop; a test pins it).

- [x] **Step 1: Write the failing tests** (`resolved(files: dict[str, str]) -> set[(kind, src, dst, confidence)]`, a
  helper over `graph_python.extract` and an in-memory `Index`, as `test_graph_resolve_node.py` builds one)

```python
def test_decorator_route_is_handled_exactly(): ...           # ("handled_by", "route:a.py#http:POST:/o", "symbol:a.py#create", "exact")
def test_imported_view_handles_a_django_route(): ...         # urls.py -> views.order_detail, exact
def test_as_view_is_handled_by_the_verb_methods(): ...      # OrderView.get and OrderView.post, both exact
def test_self_method_through_supertypes_and_depth(): ...    # found at depth 4, not at depth 5
def test_self_field_from_init_class_annotation_and_supertype(): ...
def test_param_and_local_receivers(): ...                   # `svc.place()` -> OrderService.place; innermost owner first
def test_a_class_call_is_construct(): ...                   # `Order(...)` -> calls edge to the class Order
def test_provider_return_type_types_a_param(): ...          # `db=Depends(get_db)` in a.py, `def get_db() -> Repo` in b.py: `db.load()` -> Repo.load
def test_inherits(): ...
def test_receiver_refs_make_no_references_edge(): ...
def test_module_level_call_makes_no_calls_edge(): ...
def test_csharp_and_node_resolution_unchanged(): ...        # resolve the k9-csharp and k9-node fixtures: edges equal their expected_edges.yaml as today
```

- [x] **Step 2: Run the tests to verify they fail** — `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve_k9c.py --import-mode=prepend -q`. Expected: FAIL.

- [x] **Step 3: Implement** as in Interfaces. `symbols` passes depth `BARREL_DEPTH if self.facts.lang in JS_LANGS else 0`.
Every lookup past the file's own imports is charged (`_Lookups`), as for TypeScript.

- [x] **Step 4: Run the tests to verify they pass** — the Step 2 command plus `agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_resolve_node.py agentflow/tests/test_graph_k9_node.py agentflow/tests/test_graph_k9_csharp.py`. Expected: PASS.

- [x] **Step 5: Lint and commit** — `uvx ruff@0.17.4 check .`; the runner commits.

---

### Task 6: The resolver: Python `binds` and `stores`

**Depends on:** Task 5

**Files:**
- Modify: `agentflow/graph_resolve.py` (`provided`, `wanted`, `_abstract_types`, `_imports_here`, `_python_stores`,
  `py_wiring`, `py_implementations`, `py_stores` in `resolve`)
- Test: `agentflow/tests/test_graph_resolve_k9c.py`

**Interfaces:**
- Consumes: Task 1's `python_abstract`, `SESSIONS`, `MANAGERS`; Task 3's wires; Task 5's scope.
- Produces:
  - `provided`: a Python file adds `impl:py:<short>` for each `inherit` ref; `wanted`: `impl:py:<short>` for each
    abstract class (`_abstract_types` Python branch: `python_abstract(d.signature, [inherit ref names in scope d.name],
    facts.imports)`).
  - `_imports_here(path, provider, facts, name)` also matches `_python_keys(path)` (Decision 4).
  - `py_wiring`: a `register` wire gives `binds` from each class `names.classes(src)` to each class
    `names.types(dst)` (`exact` for one pair, `heuristic` for several, none onto itself).
  - `py_implementations`: the TypeScript rule with key family `py` (`heuristic`, at most `MAX_SAME_NAME`, none past it,
    at most `MAX_IMPL_FILES` files read).
  - `_python_stores(scope, ref, own) -> list[tuple[str, str]]`: for a `call` ref `X.m` or `X.<manager>.m` (`MANAGERS`),
    the classes `X` means whose file holds `Wire("entity", X, X)` (`_script_stores`' wire rule); `py_stores` links them
    and each `query` wire's `names.classes(dst)` from `symbol(path, src)` (`src` an own definition), all `heuristic`.

- [x] **Step 1: Write the failing tests**

```python
def test_depends_register_is_an_exact_bind_beside_the_heuristic_ones():
    # OrderService(ABC) with SqlOrderService and CachedOrderService; `def get_svc() -> SqlOrderService` in another file;
    # `svc: OrderService = Depends(get_svc)`: binds OrderService->SqlOrderService exact (from the register wire) and
    # heuristic edges to both implementations
    ...
def test_protocol_and_abcmeta_are_abstract(): ...
def test_a_projects_own_abc_is_not_abstract(): ...          # `class ABC: ...` in the repo: no binds edges
def test_binds_cap():                                        # MAX_SAME_NAME + 1 implementations: no binds edge; 2: two heuristic
    ...
def test_implementations_across_files_need_an_import_of_this_file(): ...   # a same-named base from another module gives none
def test_django_stores_through_objects_and_shortcut(): ...  # `Order.objects.filter` and `get_object_or_404(Order, ...)` -> stores Order
def test_sqlalchemy_stores_through_select_and_session(): ...
def test_build_and_query_keeps_both_edges(): ...            # `o = Order(); session.add(o)`: calls (construct) and stores
def test_as_view_without_own_verbs_has_no_handler(): ...    # Review Focus 1
def test_an_inheritance_cycle_ends(): ...                   # A(B), B(A): self.m resolves or not, no hang
def test_a_10000_deep_chain_stays_in_the_caps(): ...        # resolve returns; lookups within MAX_LOOKUPS
```

- [x] **Step 2: Run the tests to verify they fail** — `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve_k9c.py --import-mode=prepend -q`. Expected: FAIL on the new tests.

- [x] **Step 3: Implement** as in Interfaces; the three new closures run after `py_code` under the same `_Spent` guard.

- [x] **Step 4: Run the tests to verify they pass** — the Step 2 command plus `agentflow/tests/test_graph_resolve_node.py agentflow/tests/test_graph_k9_node.py agentflow/tests/test_graph_k9_csharp.py`. Expected: PASS.

- [x] **Step 5: Lint and commit** — `uvx ruff@0.17.4 check .`; the runner commits.

---

### Task 7: The Python name fallback

**Depends on:** Task 6

**Files:**
- Modify: `agentflow/graph_resolve.py` (`PY_NAME_STOPLIST`, `_method_key`, `_py_methods`, `fallback_name`,
  `_methods_named`, `provided`, `wanted`, `py_code`)
- Test: `agentflow/tests/test_graph_resolve_k9c.py`

**Interfaces:**
- Produces:
  - `PY_NAME_STOPLIST = frozenset({"append", "extend", "insert", "items", "pop", "copy", "format", "strip", "lstrip",
    "rstrip", "encode", "decode", "lower", "upper", "startswith", "endswith", "count", "index", "sort", "setdefault",
    "discard", "commit", "rollback", "execute", "executemany", "fetchone", "fetchall", "fetchmany", "flush", "refresh",
    "merge", "query", "scalar", "scalars", "first", "all", "one", "exclude", "order_by", "exists", "readline",
    "readlines", "writelines", "seek", "tell", "dump", "dumps", "load", "loads", "warning", "exception", "critical",
    "group", "match", "search", "sub"})`
  - `_method_key(name: str, family: str = "js") -> str` (`method:py:<m>` for `"py"`).
  - `_py_methods(facts) -> list[Def]`: `method` defs `C.m` (one dot), never a dunder.
  - `fallback_name(ref: Ref, lang: str = "javascript") -> str | None`: for `"python"`, a `call` ref of two segments or
    more whose head is `self`, `cls` or not bound by an import or an own definition (Decision 5 — `fallback_name` takes
    the plain-ref part; the "no target, receiver means no class" part is checked in `py_code`), last segment not a dunder
    and not in `NAME_STOPLIST | PY_NAME_STOPLIST`, and never `super.*`. Other languages: unchanged.
  - `_methods_named(path, facts, lookups, name, family="js")`.
  - `provided`: a Python file adds `method:py:<m>` for each `_py_methods` def; `wanted`: `method:py:<m>` for each
    `fallback_name(ref, "python")`.

- [x] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("n_methods, want", [(1, 1), (3, 3), (4, 0)])
def test_fallback_counts(n_methods, want): ...    # `self.helper.ship()` with an untyped `self.helper`: heuristic calls edges
def test_stoplisted_and_dunder_names_never_fall_back(): ...   # `self.x.append()`, `self.x.__enter__()`
def test_a_resolved_annotated_receiver_never_falls_back(): ...
def test_import_headed_and_super_calls_never_fall_back(): ...  # `json.dumps_thing()`, `super.ship()`
def test_fallback_makes_no_references_edge(): ...
def test_javascript_fallback_unchanged_and_typescript_never_falls_back():
    assert fallback_name(Ref("a.append", 1, "f", "call")) == "append"          # JS default: PY_NAME_STOPLIST not applied
    ...   # and the k9-node fixture's calls edges equal its expected_edges.yaml
```

- [x] **Step 2: Run the tests to verify they fail** — `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve_k9c.py --import-mode=prepend -q`. Expected: FAIL.

- [x] **Step 3: Implement**: in `py_code`, when `python_call_targets` gives nothing, `fallback_name(ref, "python")` is
not None and the receiver bind (if any) means no class (`names.types(bind.type) == []`), link
`_methods_named(path, facts, lookups, name, "py")` as `heuristic` `calls`. Update the resolver docstring's fallback
paragraph (Python too; TypeScript, TSX, C#, Java and Go never).

- [x] **Step 4: Run the tests to verify they pass** — the Step 2 command plus `agentflow/tests/test_graph_resolve_node.py agentflow/tests/test_graph_k9_node.py`. Expected: PASS.

- [x] **Step 5: Lint and commit** — `uvx ruff@0.17.4 check .`; the runner commits.

---

### Task 8: The Python fixtures, their flows, and `python` in `CALL_FACT_LANGS`

**Depends on:** Task 7

**Files:**
- Create: `agentflow/tests/fixtures/graph/k9-python/` — `shop/` (FastAPI + SQLAlchemy: `api.py`, `deps.py`,
  `services.py`, `notify.py`, `models.py`, `repo.py`, `tests/test_api.py`), `blog/` (Django: `urls.py`, `views.py`,
  `models.py`, `shop/urls.py` as the other file an `include` names), `expected_edges.yaml`, `expected_flow.yaml`
- Create: `agentflow/tests/fixtures/graph/k9b/java/` (a Spring controller and a service, `expected_flow.yaml`);
  delete `agentflow/tests/fixtures/graph/k9b/python/`
- Modify: `agentflow/graph_walk.py:26` → `CALL_FACT_LANGS = ("csharp", "python")`
- Modify: `agentflow/tests/test_graph_flow_k9b.py` (each synthetic `("…py", "python", "3", …)` fallback case becomes
  `("….java", "java", "2", …)`; `python_repo`/`test_python_flow_falls_back` become `java_repo`/`test_java_flow_falls_back`
  over `k9b/java` with `need_grammars()`; `FALLBACK_NOTE` names java), `agentflow/tests/test_graph_walk.py:262-275`
  (the Python route's handler is now a stored `exact` edge and `fallback == ()`)
- Test: `agentflow/tests/test_graph_resolve_k9c.py` (fixture section)

**Interfaces:**
- Consumes: everything above; `graph_build.build`, `graph_walk.flow`, the helpers of `test_graph_k9_node.py` and
  `test_graph_flow_k9b.py` (copy `built`, `indexed_repo`, `walked`, `edges_of_sub` patterns; do not import from a test
  module).
- Produces: `expected_edges.yaml` (hand-written from the sources and the spec, never generated; the same header and
  `[src, dst, confidence]` shape as `k9-node/expected_edges.yaml`) covering `handled_by`, `calls`, `inherits`, `binds`,
  `stores`; `expected_flow.yaml` with the `POST /orders` out flow and the Django flows.

The FastAPI app: `api.py` has `router = APIRouter(prefix="/orders")` and `@router.post("")`
`def create_order(body: dict, svc: OrderService = Depends(get_order_service))` calling `svc.place(body)`; `deps.py`
has `def get_order_service(repo: OrderRepo = Depends(get_repo)) -> SqlOrderService`; `services.py` has
`class OrderService(ABC)` with an abstract `place`, `SqlOrderService(OrderService)` (`__init__(self, repo: OrderRepo)`,
`self.repo = repo`, `place` calls `self.repo.add(order)` after `order = Order(...)`) and the undeclared
`CachedOrderService(OrderService)`; `notify.py` has `class Notifier(Protocol)` with two subclasses; `models.py` has
`class Order(Base)` with `__tablename__` and `Mapped` columns; `repo.py` has `class OrderRepo` with `session: Session`
and `add`/`list` using `self.session.add(order)` and `select(Order)`; `tests/test_api.py` imports `api`. The Django app
per spec "Testing strategy". Every name is invented and passes `test_portability.py`.

- [x] **Step 1: Write the failing tests**

```python
def test_fixture_is_complete_and_portable(): ...          # every expected node exists; DENYLIST clean
@pytest.mark.parametrize("kind", ["handled_by", "calls", "inherits", "binds", "stores"])
def test_edges_match_expected(kind, tmp_path, cfg): ...   # exact sets, confidences included
def test_fastapi_flow(python_fixture):                    # success criterion 1
    sub = walked(python_fixture, "http:POST:/orders")
    assert want_edges(expected_flow()["post"]) <= edges_of_sub(python_fixture, sub)
    assert sub.fallback == ()
    # the declared implementation's binds branch is exact and listed before the heuristic one
def test_in_from_the_entity_reaches_the_route(python_fixture): ...   # --direction in from Order reaches http:POST:/orders
def test_django_flows_reach_the_model(python_fixture): ...           # success criterion 2, both views
def test_the_cli_prints_no_fallback_note(python_fixture, capsys): ...
def test_java_flow_falls_back(java_repo, capsys): ...      # handled_by and references all heuristic; fallback == ("java",)
def test_the_index_is_the_same_twice(tmp_path, cfg, monkeypatch): ...
def test_context_pack_and_impact_unchanged_by_new_edge_kinds(): ...  # K2/K3 output over the fixture ignores the new kinds (Decision 1)
```

- [x] **Step 2: Run the tests to verify they fail** — `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve_k9c.py agentflow/tests/test_graph_flow_k9b.py --import-mode=prepend -q`. Expected: FAIL (`sub.fallback == ("python",)`; no `k9b/java`).

- [x] **Step 3: Implement**: write the fixtures and YAML by hand; fix the resolver or walker where a fixture edge is
missing (a failure is a code bug, not a YAML bug); only once `test_fastapi_flow` and the Django flow pass, change
`CALL_FACT_LANGS`. Move the K9b fallback cases.

- [x] **Step 4: Run the tests to verify they pass** — the Step 2 command plus `agentflow/tests/test_graph_walk.py agentflow/tests/test_graph_k9_node.py agentflow/tests/test_graph_k9_csharp.py agentflow/tests/test_portability.py`. Expected: PASS.

- [x] **Step 5: Lint and commit** — `uvx ruff@0.17.4 check .`; the runner commits.

---

### Task 9: The JS languages in `CALL_FACT_LANGS` (Q2)

**Depends on:** Task 8

**Files:**
- Modify: `agentflow/graph_walk.py:26` → `CALL_FACT_LANGS = ("csharp", "python", "typescript", "tsx", "javascript")`
- Test: `agentflow/tests/test_graph_k9_node.py` (a flow section)

**Interfaces:**
- Consumes: `graph_walk.flow`; the k9-node fixture.

This task is built only if Step 1's flow passes with the JS languages listed. If it cannot pass without changing a JS
fact or edge, drop the task (leave `CALL_FACT_LANGS` at Task 8's value, remove these tests) and say so in the result;
the Python work is untouched.

- [x] **Step 1: Write the failing test**

```python
def test_a_node_flow_has_no_fallback(tmp_path, cfg):
    repo = indexed(tmp_path, cfg)                         # the k9-node fixture
    sub = walked(repo, "http:POST:/orders")               # OrdersController.create
    assert sub.fallback == ()
    # route -> OrdersController.create (handled_by) -> its callee -> ... -> the TypeORM entity Order (stores)
    assert {("handled_by", "exact"), ("stores", "heuristic")} <= {(e.kind, "heuristic" if e.heuristic else "exact") for e in sub.edges}
def test_java_still_falls_back(): ...                      # the K9b java fixture: fallback == ("java",)
```

- [x] **Step 2: Run it to verify it fails** — `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_k9_node.py --import-mode=prepend -q`. Expected: FAIL (`fallback == ("typescript",)`).

- [x] **Step 3: Implement** the constant change only.

- [x] **Step 4: Run the tests to verify they pass** — the Step 2 command plus `agentflow/tests/test_graph_flow_k9b.py agentflow/tests/test_graph_walk.py`. Expected: PASS.

- [x] **Step 5: Lint and commit** — `uvx ruff@0.17.4 check .`; the runner commits.

---

### Task 10: Docs, changelog and the version bump

**Depends on:** Task 9

**Files:**
- Modify: `docs/agentflow-playbook.md` §18: a new "What the index reads from Python (K9c)" subsection after "What the
  index reads from TypeScript and JavaScript (K9a)" (call facts, `Depends`, ABC/Protocol, Django and SQLAlchemy, Django
  URLs with same-file `include` only, the name fallback, the caps, what is out of scope); "Following a flow (K9b)"
  names the languages with call facts.
- Modify: `CLAUDE.md` (a K9c-py paragraph after K9b's; the code map's `CALL_FACT_LANGS` mention), `ARCHITECTURES.md`
  (the module lines for `graph_bind_python.py`, `graph_python.py`, `graph_http_python.py`, `graph_resolve.py`).
- Not in this run: the backlog file is a forbidden path in every run (the runner owns it), so no task edits it. The
  two follow-up items are listed under "Not in K9c-py" below for a human to add after the run with
  `agentflow backlog add`.
- Modify: `CHANGELOG.md`: under `## [Unreleased]`, `Added`: Python call facts, bindings and data access in the index
  (FastAPI `Depends`, ABC/Protocol, SQLAlchemy and Django ORM, Django `urls.py`), so `graph flow` follows a Python
  route; `Changed`: `graph flow` no longer reports Python (and, with Task 9, TypeScript and JavaScript) as a fallback
  language. Then the release: `pyproject.toml` and `agentflow/pack.py` `ENGINE_VERSION` from `3.47` to `3.48` (or past
  `main`'s if it moved), `## [Unreleased]` renamed `## [3.48] - <today>` and a fresh empty `## [Unreleased]` above it.

- [ ] **Step 1: Make the edits.**
- [ ] **Step 2: Run the checks**
  - `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_portability.py --import-mode=prepend -q` → PASS
  - `bin/agentflow validate` → `0 warnings`
  - `uvx ruff@0.17.4 check .` → `All checks passed!`
  - Observed, not gating, and only outside a run (`graph build` refuses inside one): `bin/agentflow graph build`, then
    `bin/agentflow graph status`, noting the share of routes with an `exact` handler and of `calls` from the fallback.
- [ ] **Step 3: The runner commits.**

## Not in K9c-py

Java (`agentflow-knowledge-graph-k9c-java`) and Go (`agentflow-knowledge-graph-k9c-go`), which a human adds to the
backlog after the run (the backlog file is forbidden in a run): two items with `status: backlog`, no `spec:` key, and
`depends_on: [issue-116]`: `agentflow-knowledge-graph-k9c-java` ("Knowledge graph K9c-java: Spring beans, constructor
injection, Lombok, Spring Data and JPA"; notes: "K9 proposal §4; spec of issue-116, Out of scope; q6 A (Lombok).
Security overlay (worker readers).") and `agentflow-knowledge-graph-k9c-go` ("Knowledge graph K9c-go: typed receivers,
struct fields and NewX returns"; notes: "… q7 A …"). Flask's
`add_url_rule` and Flask-SQLAlchemy; Django models through a project base class, DRF routers and viewsets; cross-file
prefixes; Python DI libraries and structural Protocol matching; commands and jobs (K9f); schema joins (K9e);
cross-repository continuation (K9d).

## Security

The worker readers (`graph_python.py`, `graph_bind_python.py`, `graph_http_python.py`) take untrusted bytes. Each task
that touches them pins: no `compile`/`eval`/`exec`/import of repository code, no `re.compile` of a repository string
(the `re_path` reader and the string-annotation check use engine-defined patterns only), no parse of a string
annotation, an explicit stack for every walk, a bound on every wrapper and include chain (`UNWRAP_MAX`,
`INCLUDE_DEPTH`), every name through `ident`, every list cut with a note, and facts that pass `check_facts`. The
resolver reads facts and the store only, inside `MAX_LOOKUPS`, `MAX_SAME_NAME`, `INHERIT_DEPTH` and `MAX_IMPL_FILES`.
A signature now keeps `metaclass=<dotted name>`: only a name that passes the dotted-name pattern, never a keyword's other
value (a default or keyword can hold a secret). Plan the review with `security-and-hardening` and run the final review
with the `security-auditor` agent.
