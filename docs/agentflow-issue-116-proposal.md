# Spec: knowledge graph slice K9c-py — Python call facts, bindings and data access

Status: proposed

**Depends on:** agentflow-knowledge-graph-k9a-cs, agentflow-knowledge-graph-k9a-node, agentflow-knowledge-graph-k9b (all done)

From GitHub issue #116 ("Knowledge graph K9c: bindings and data access for Python, Java and Go"). This is the Python
half of slice K9c of `docs/agentflow-agentflow-knowledge-graph-k9-proposal.md` (status `approved`). That proposal is the
design, and this spec does not repeat it: §1 "The model", §2 "Resolving a call", §4 "Run-time bindings and data access"
and Decisions 1 to 49 hold as written, except where "Amendments" below says otherwise. K9a-cs and K9a-node built the
model, the resolver's `TypeScope`/`ScriptScope`, the adapter tables in `graph_bind.py` and the unbound-interface rule;
K9b built `graph flow` and its fallback for languages with no call facts. This slice makes Python a language with call
facts.

The human answers to the idea questions (2026-12-06) settle the scope:
- **q1 (A).** This run is **K9c-py** only: Python call facts, FastAPI `Depends`, SQLAlchemy and the Django ORM, Django
  URLs and the unbound-interface rule for Python. Java (**K9c-java**) and Go (**K9c-go**) are their own backlog items
  and PRs, as K9a-cs and K9a-node were (Decision 23's pattern).
- **q2 (A).** K9c adds call facts (`Ref.how`, receiver binds) and handler ties (`Route.handler`, `handled_by`) for its
  language, as K9a did for C# and Node, and the adapters on top.
- **q3 (A).** Unannotated Python gets the narrow name fallback of Decision 19 (Decision 33 is read as K9a's scope).
- **q4 (A).** FastAPI `Depends` is the only declared Python binding; an "interface" is a class that names `abc.ABC` or
  `typing.Protocol` in its base list (or `abc.ABCMeta` as its metaclass); no DI library, no structural Protocol matching.
- **q5 (A).** A Django URL is an `http:ANY:<path>` route, `handled_by` the view function or a class-based view's verb
  methods; `re_path` only when its regex reduces to literal segments and named groups; same-file `include` prefixes only.
- **q6 and q7** (Java's Lombok, Go's wiring) were answered A and are recorded for the K9c-java and K9c-go specs; they
  are not built here.

The grilling answers (2026-12-06) add two more: **Q1 (A)** a `query` wire records "this definition queries entity X",
and **Q2 (A)** the JS languages join `CALL_FACT_LANGS` in a task of their own (see "Open Questions", Resolved).

## Objective

Today a Python flow is a K9b fallback: the route's handler is the function below the decorator (`heuristic`, walk-time
only), every step is a `references` mention drawn `heuristic`, and the walk stops at the first injected dependency or
ORM call. `agentflow`'s own repository is Python, so its own flows are fallbacks too.

After K9c-py:

- **A developer** types `agentflow graph flow "http:POST:/orders"` on a FastAPI service and reads the handler, the
  `Depends` provider it is given, the service method it calls through the typed parameter, the implementation behind an
  abstract service (`exact` where the provider declares it, `heuristic` per implementation otherwise), and the
  SQLAlchemy or Django entity the method stores, each step with `path:line` and confidence, and no
  `note: no call facts for python yet`.
- **The same developer on a Django project** gets each `urls.py` pattern as a route with its same-file `include`
  prefix, `handled_by` the view function or the class-based view's `get`/`post`/… methods, down to the model the view
  queries through `Model.objects`.
- **An agent** gets the same outline through `graph_flow` (MCP) and, in a read-only role, on the run's snapshot; nothing
  in the prompt path changes.

Success is the issue's acceptance criteria for Python (the FastAPI flow, the Django URLs, the unbound-interface caps,
`CALL_FACT_LANGS`, unrecognised libraries, hostile fixtures, the release checks), K9 Success criteria 1, 4 and 5 holding
on the Python fixture, and every C#, TypeScript and JavaScript output byte-identical.

## Assumptions

Read from the code on 2026-12-06 (`main` at 8da571f).

1. **The Python walker** (`graph_python.py`, `ast`, worker) emits `Def`s (classes, their methods as `Class.method`,
   functions, upper-case constants), `Import`s and `Ref`s, and `graph_http_python.read`'s routes and calls. A `Ref` is
   noted only when its head is an import alias or a top-level definition of the file, so `self.repo.save()` and
   `svc.place()` on a parameter make no ref at all. Every `Ref.how` is `""`; no `Bind`, `Wire` or `Route.handler` is
   emitted. `EXTRACTOR_VERSIONS["python"]` is `"3"`.
2. **Python routes** (K3c) are FastAPI and Flask decorators (`@app.get`, `@router.post`, `@bp.route(methods=[...])`),
   gated by a `fastapi` or `flask` import, with a same-file `APIRouter(prefix=)`/`Blueprint(url_prefix=)` prefix.
   Flask's `add_url_rule` and Django's `urls.py` are not read.
3. **The resolver** (`graph_resolve.py`) resolves Python by module keys (`py:<dotted module>`, `_python_plan`), making
   `imports` and `references` edges only. It makes no `handled_by`, `calls`, `inherits`, `binds` or `stores` edge for a
   Python file. `TypeScope` serves Java, C# and Razor; `ScriptScope` serves TypeScript and JavaScript and is "every
   language with an import plan" for `imports` and `tests`.
4. **The adapter tables** (`graph_bind.py`: `REGISTER`, `HANDLER_BASES`, `ENTITY_CONTAINERS`, `ENTITY_SETS`,
   `ENTITY_BASES`, `ENTITY_FACTORIES`, `IMPORT_GATES`) have rows for `csharp` and the JS languages only.
   `graph_bind.gated` reads JS import shapes (`default`/`*` aliases) and says no for any other language;
   `is_abstract_type` says no for Python.
5. **The name fallback** (`fallback_name`, `NAME_FALLBACK_MAX = 3`, `NAME_STOPLIST`, `method:js:<m>` keys) runs for
   `javascript` files only.
6. **The unbound-interface rule** exists for C# (`impl:csharp:<short>`) and TypeScript/TSX (`impl:js:<short>`): an
   abstract type gets a `heuristic` `binds` edge to each class naming it in a base list, at most `MAX_SAME_NAME` (8),
   none past it, at most `MAX_IMPL_FILES` files read.
7. **The flow** (`graph_walk.py`) treats a file as a fallback file when its language is not in
   `CALL_FACT_LANGS = ("csharp",)` or it was read coarsely. The K9b Python fixture
   (`tests/fixtures/graph/k9b/python/`) pins the Python fallback flow, and `test_graph_flow_k9b.py` asserts
   `fallback == ["python"]` on it.
8. **The model** has every record this slice needs except one meaning, added here as the `query` wire (Q1, Amendment 5):
   `Ref.how` (`call`, `construct`, `inherit`, `type`, `decorate`), `Route.handler`, `Bind` (`field`, `param`, `local`,
   `return`) and `Wire` (`register`, `handles`, `entity`, `view`), with their `check_facts` caps and `LATE_FIELDS`.

## Design

### 1. Python call facts (the walker)

`graph_python.py` gains, under its existing explicit-stack walk and `_Drops` notes, with no recursion on tree depth:

- **`Ref.how`.** `call` for the function part of a call (`f(...)`, `a.b.f(...)`, `self.x.m(...)`); `inherit` for each
  base-list name of a class; `decorate` for each decorator name; `type` for a name in a parameter, return or variable
  annotation. A class call (`Order(...)`) is written `call`: the walker cannot tell a class from a function, so the
  resolver treats a `call` that resolves to a class as a `construct` (§3). `graph_bind.merge_how` keeps the strongest
  per `(name, scope)`, as for the other languages.
- **Receiver refs.** A ref is also noted when its head is `self`, `cls`, `super()` (written `super.m`, as TypeScript's
  `super.m` is), or a name with a `Bind` in the same scope, so `self.repo.save`, `svc.place` and `super.close` are
  refs. These refs make no `references` edge and spend no lookup in the references pass (the C# and TypeScript rule).
- **`Bind`s**, each with `owner` the enclosing definition's dotted name (or `""` at top level):
  - `param`: a parameter with an annotation;
  - `field`: a class-level annotated name (`repo: OrderRepo`, the dataclass and Pydantic shape), `self.x: T = ...`,
    and `self.x = p` in `__init__` where `p` is an annotated parameter (the field takes `p`'s type), and
    `self.x = T(...)`;
  - `local`: `x = T(...)` and `x: T = ...` inside a function.
  An annotation is read through `Optional[T]`, `T | None`, `Annotated[T, ...]` and a string annotation that is a plain
  dotted name (`"T"`), to `T`; any other shape (`list[T]`, `Union[A, B]`, a call) gives no bind. `T` must pass
  `ident`, else the bind is dropped and counted.
- **`Route.handler`.** A decorator route (FastAPI, Flask) is handled by the function it decorates: the walker writes
  that function's dotted name (`Class.method` for a method), so the edge is `exact` (Decision 38's rule, for Python).
  A Django route's handler is §4's.
- `EXTRACTOR_VERSIONS["python"]` becomes `"4"` ("how a name is used, receiver calls, typed members, handlers"), so
  cached facts are extracted again.

### 2. Python wiring (the adapters)

Each row is selected by the file's imports (Decision 36's rule, applied to Python), never by a project's names, and
lives in `graph_bind.py`'s tables under a `python` key where a table fits. `graph_bind.gated` gains Python's import
shape: a name as written is gated in when its head is bound by an import and the import's module, joined with the
bound name and the rest of the written name, starts with a module the row lists (`from fastapi import Depends` →
`Depends`; `import fastapi` → `fastapi.Depends`; `from django.db import models` → `models.Model`).

- **FastAPI `Depends` (binding).** In a file whose `Depends` (or `Security`) is gated from `fastapi`, a parameter whose
  default is `Depends(p)`, or whose annotation is `Annotated[T, Depends(p)]`:
  - gives a `calls` ref from the function to `p` (a function or a class, `construct` when the resolver finds a class),
    so the flow steps into the provider; `Depends()` with no argument depends on the annotation's class itself;
  - gives the parameter a `Bind` whose type is the annotation `T`, else `p`'s declared return type, else `p` when `p`
    is a class;
  - when `T` is given and the provider's declared type `U` (its return annotation, or the class `p`) is a different
    type, gives a `Wire("register", T, <p>)` that the resolver turns into an `exact` `binds` edge `T → U` when both
    resolve to one class each (`heuristic` for several, none for a type onto itself, the K9a rule).
  A provider's own `Depends` parameters are read the same way, so a chain of providers is followed.
- **Unbound interfaces.** A class whose base list names `ABC` gated from `abc`, or `Protocol` gated from `typing` or
  `typing_extensions`, or whose `metaclass=` is `ABCMeta` gated from `abc`, is abstract. The walker records it so the
  resolver can tell (the plan picks the record; `is_abstract_type` reads only the signature, and the signature elides a
  keyword's value). Its implementations are the classes that name it in a base list, found through
  `impl:py:<short name>` keys (provided for each `inherit` ref, wanted for each abstract class), each a `heuristic`
  `binds` edge, at most `MAX_SAME_NAME` and none past it, at most `MAX_IMPL_FILES` files read. A `Depends` registration's
  `exact` edge sits beside them (Decision 28). A Protocol is never matched structurally.
- **Django ORM (entities and stores).** A class whose base list names `Model` gated from `django.db.models` (written
  `models.Model` or `Model`) gives `Wire("entity", <Class>, <Class>)`, as a Sequelize model does. A ref
  `X.objects.<m>` or `X.<m>` made inside a definition, where `X` resolves to a class whose file holds that entity wire,
  is a `heuristic` `stores` edge from the definition to `X` (K9a-node's `X.m` rule, with `objects` the library's own
  manager name). `get_object_or_404(X, ...)` and `get_list_or_404(X, ...)` gated from `django.shortcuts` store their
  first argument the same way.
- **SQLAlchemy (entities and stores).** In a file that imports from `sqlalchemy`, a class whose body assigns
  `__tablename__` or `__table__`, or annotates a member `Mapped[...]` with `Mapped` gated from `sqlalchemy.orm`, gives
  `Wire("entity", <Class>, <Class>)`. A definition stores `X` (`heuristic`) when it calls, with `X` as the first
  argument: `select`, `insert`, `update` or `delete` gated from `sqlalchemy`; or `query`, `get`, `merge`, `add`,
  `delete` or `refresh` on a receiver whose `Bind` type is `Session`, `AsyncSession` or `scoped_session` gated from
  `sqlalchemy.orm` or `sqlalchemy.ext.asyncio`. For `add`, `merge`, `delete` and `refresh` the argument is an instance:
  its class is the `Bind` type of that name in the definition, or `X` for an inline `X(...)`. The fact that carries
  "this definition queries `X`" is `Wire("query", <definition's dotted name>, <X as written>)` (Q1, resolved A): the
  resolver turns it into the same `heuristic` `stores` edge as the `X.<m>` ref, and a definition that both builds and
  queries `X` keeps its `construct`/`call` ref beside it.
- **An unrecognised library costs only the edge.** A DI container, ORM or base class with no row makes no wire, no
  note and no drop: the refs, binds and routes are emitted as for any code.

### 3. Python resolution (the resolver)

Python files resolve with a scope of their own over the existing module keys, the `ScriptScope` shape (own definitions,
import bindings) with `py:` keys and no barrel hop, each provider lookup charged to `MAX_LOOKUPS`:

- **`handled_by`** for each `http` route: its `Route.handler` (§1, §4) resolved as an own definition, a `Class.method`,
  or through an import (`views.order_detail`), `exact` for one target; with no handler, the innermost own function or
  method around the route's line, else the first one within `HANDLER_WINDOW` lines below (`heuristic`).
- **`calls`** for each `call` ref made inside a definition (a ref at module level makes none), in the §2 order of the K9
  proposal: `self.m`/`cls.m` look `<Class>.m` up in the enclosing class, then its supertypes breadth-first, at most
  `INHERIT_DEPTH` levels, no type twice (`super.m`: the supertypes only); `self.x.m` takes `x` from a `field` bind of the
  class or a supertype; `x.m` takes `x` from a `param` or `local` bind owned by the ref's scope or a dotted ancestor,
  innermost first; the bind's type resolves through the file's imports and definitions, and `m` is looked up in that
  class and its supertypes. `X.m` with `X` a class is a static call; `f` and `mod.f` are what the references pass
  reaches. A target that is a class is the `construct` case: the edge goes to the class.
- **`inherits`** from each `inherit` ref's class to each class its name means; supertypes resolve in their own file's
  scope (Decision 29's accepted gap, documented with the others).
- **The name fallback (q3, Decision 19).** A `call` ref of two segments or more in a `python` file that the rules above
  left with no target falls back to its last segment, unless it is a dunder or on the stoplist: every Python file
  provides `method:py:<m>` for each `Class.m` method (never a dunder), a file wants it for each fallback name, more than
  `NAME_FALLBACK_MAX` providers or methods give no edge, else each method gets a `heuristic` `calls` edge. The stoplist
  is `NAME_STOPLIST` plus a Python addition (`PY_NAME_STOPLIST`: the common built-in container, string and I/O method
  names such as `append`, `extend`, `items`, `format`, `strip`, `encode`, `decode`, `lower`, `upper`, `copy`, `commit`,
  `execute`, `fetchone`; the plan lists them), so JavaScript's fallback is unchanged. The fallback makes no
  `references` edge.
- **`binds`** from `register` wires (§2) and from abstract classes to their implementations (§2); **`stores`** from
  entity wires and the query fact (§2).

The resolver reads only facts and the store, never runs or imports repository code, and stays within `MAX_LOOKUPS`,
`MAX_SAME_NAME`, `INHERIT_DEPTH` and `MAX_IMPL_FILES`.

### 4. Django URLs (a route family)

`graph_http_python.py` reads a file named `urls.py` that imports `path` or `re_path` from `django.urls` (or
`django.conf.urls`):

- **Routes.** Each `path(<literal>, <view>, ...)` and `re_path(<literal>, <view>, ...)` in a list assigned to
  `urlpatterns`, or in a list that list `include`s from the same file (a name assigned in the file, or an inline list),
  is a route `http:ANY:/<template>` (method `ANY`, as a Razor Page's, Decision 31). A `<conv:name>` or `<name>` segment
  is `:`; a leading `/` is added. `name=` becomes `Route.name`.
- **`re_path`.** Read only when the regex, with `^` and `$` dropped, is literal segments and named groups
  (`(?P<name>...)`, each one whole segment, written `:`); any other regex makes no route and is counted in one note, as
  Decision 21 counts a computed template.
- **`include` prefixes, same file only.** `path("api/", include(local_list))` prefixes `local_list`'s routes with
  `api/`; `include("app.urls")`, `include(module)` or any other file's patterns give no prefix to that file's routes,
  which are read as their own `urls.py` says.
- **Handlers.** `views.order_detail` or an imported function: `Route.handler` is its dotted name as written.
  `OrderView.as_view(...)`: the route is `handled_by` each of `OrderView`'s methods named after an HTTP verb (`get`,
  `post`, `put`, `patch`, `delete`, `head`, `options`) that the class defines, `exact` for each (`heuristic` when the
  class resolves to several). The plan picks how the walker carries `as_view` (a marker on `Route.handler` such as the
  dotted `OrderView.as_view` name, resolved by the resolver to the verb methods).
- Caps: the existing route caps and `ROUTES_PER_HANDLER`; a hostile `urlpatterns` (huge, nested `include`s) is cut
  with a note; nested same-file `include`s are followed at most `INCLUDE_DEPTH` (a constant, 4) levels, no list twice.

### 5. The flow

- `graph_walk.CALL_FACT_LANGS` gains `python` in the task that makes the Python fixture flow pass end to end, never
  before. A Python file read normally is then no fallback file; one read coarsely still is.
- It gains `typescript`, `tsx` and `javascript` in a task of its own (Q2, resolved A), which is built only once a flow
  over the K9a-node fixture passes end to end with those three listed; the constant then reads
  `("csharp", "python", "typescript", "tsx", "javascript")`. If that flow fails, the task is dropped and the Python work
  is untouched. It is a visible change (a JS flow no longer says it fell back to references), so it has a changelog line.
- K9b's walk rules are unchanged: they already step `handled_by`, `calls`, `binds` (with the interface hop and fan-out,
  `exact` first), `stores` and HTTP `call` nodes.
- K9b's Python fallback fixture and the tests that assert `fallback == ["python"]` move to a language still without
  call facts (Java or Go), so §3 of the K9b spec stays covered. The JS languages join `CALL_FACT_LANGS` here too (Q2,
  resolved A), so any K9b fallback case on a TypeScript or JavaScript file moves to Java or Go as well.

## Commands

```bash
# While working (the files a task touched)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_python_k9c.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_flow_k9b.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py --import-mode=prepend -q

# Before the PR
uvx ruff@0.17.4 check .
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q
bin/agentflow validate                     # 0 warnings
bin/agentflow graph build && bin/agentflow graph flow "http:GET:/api/..."   # on this repository: no python fallback note
```

## Contracts

No CLI flag, JSON key, MCP argument, dashboard route or config key changes. The changes are internal:

```python
# graph_model.py
EXTRACTOR_VERSIONS["python"] = "4"
# Q1 (resolved A): WIRE_HOWS gains "query": Wire("query", src=<the definition's dotted name>, dst=<entity as written>)
#   "a call in src is typed over entity dst"; checked by check_facts like any wire (ident src and dst).

# graph_bind.py: python rows (one row per library name; a new library is a row)
IMPORT_GATES["python"] = {"Depends": ("fastapi",), "Security": ("fastapi",),
                          "ABC": ("abc",), "ABCMeta": ("abc",), "Protocol": ("typing", "typing_extensions"),
                          "Model": ("django.db.models",),
                          "get_object_or_404": ("django.shortcuts",), "get_list_or_404": ("django.shortcuts",),
                          "select": ("sqlalchemy",), "insert": ("sqlalchemy",), "update": ("sqlalchemy",),
                          "delete": ("sqlalchemy",), "Mapped": ("sqlalchemy.orm",),
                          "Session": ("sqlalchemy.orm",), "scoped_session": ("sqlalchemy.orm",),
                          "AsyncSession": ("sqlalchemy.ext.asyncio",)}
ENTITY_BASES["python"] = frozenset({"Model"})                       # Django
SESSIONS = {"python": frozenset({"Session", "AsyncSession", "scoped_session"})}  # receivers whose calls store their
#   first argument's entity (not ENTITY_SETS: a session is not a generic set of one entity type)
QUERY_FUNCTIONS = {"python": frozenset({"select", "insert", "update", "delete",            # sqlalchemy
                                        "get_object_or_404", "get_list_or_404"})}           # django.shortcuts
def gated(lang, name, imports) -> bool        # gains the Python import shape (§2)

# graph_resolve.py
PY_NAME_STOPLIST: frozenset[str]              # added to NAME_STOPLIST for python only
def fallback_name(ref, lang="javascript")     # the python stoplist and dunders when lang == "python"
# provided(): python adds method:py:<m> and impl:py:<short>; wanted(): the matching keys

# graph_http_python.py
INCLUDE_DEPTH = 4
def read(tree, imports, lines, path="")       # the file name decides the Django gate; it is never opened

# graph_walk.py
CALL_FACT_LANGS = ("csharp", "python")        # Python's task
CALL_FACT_LANGS = ("csharp", "python", "typescript", "tsx", "javascript")   # the JS task (Q2, resolved A), gated on a
#   K9a-node fixture flow passing end to end
```

The exact names above are the plan's to confirm; the behaviour in Design is the contract.

## Project structure

```
agentflow/graph_python.py         Ref.how, receiver refs, Binds, Route.handler, Depends/ORM wiring facts     (modify)
agentflow/graph_bind_python.py    the Python wiring reader (Depends, ABC/Protocol, Django and SQLAlchemy),
                                  if graph_python.py would pass ~600 lines; else inside graph_python.py      (new, optional)
agentflow/graph_http_python.py    Django urls.py routes, handlers for decorator routes                         (modify)
agentflow/graph_bind.py           python rows; gated() for Python imports                                     (modify)
agentflow/graph_model.py          EXTRACTOR_VERSIONS; WIRE_HOWS gains `query` (Q1)                             (modify)
agentflow/graph_resolve.py        the Python scope: handled_by, calls, inherits, binds, stores, name fallback  (modify)
agentflow/graph_walk.py           CALL_FACT_LANGS gains python, then typescript, tsx and javascript (Q2)      (modify)
agentflow/tests/test_graph_python_k9c.py      walker facts, gates, Django URLs, hostile input                  (new)
agentflow/tests/test_graph_resolve_k9c.py     resolution, binds caps, stores, fallback                         (new)
agentflow/tests/test_graph_flow_k9b.py        the fallback cases move to a language without call facts         (modify)
agentflow/tests/fixtures/graph/k9-python/     FastAPI + SQLAlchemy app, a Django app, expected_edges.yaml       (new)
agentflow/tests/fixtures/graph/k9b/           the Python fallback fixture replaced by a Java or Go one          (modify)
docs/agentflow-playbook.md        §18 "What the index reads from Python (K9c)"
CHANGELOG.md, pyproject.toml, agentflow/pack.py   the entry and the version bump
CLAUDE.md, ARCHITECTURES.md       the K9c-py paragraph and module lines
```

`graph_worker.py`, its pins and `graph_worker.py.lock` do not change: Python is read with `ast`.

## Testing strategy

- **Fixtures** (`tests/fixtures/graph/k9-python/`, invented names, `test_portability.py` green), each with a
  hand-written `expected_edges.yaml`:
  - a FastAPI app: a router with a prefix, a handler taking `svc: OrderService = Depends(get_order_service)`, an
    abstract `OrderService(ABC)` with a declared implementation returned by the provider and a second, undeclared one,
    a `Protocol` with two implementations, an SQLAlchemy model (`__tablename__`, `Mapped`) and a repository using
    `select(Order)` and `session.add(order)`, and a test;
  - a Django app: `urls.py` with `path`, `re_path` (one literal-reducible, one not), a same-file `include` of a local
    list and an `include("other.urls")`, a function view and a class-based view with `get` and `post`, a `models.Model`
    queried through `Order.objects.filter` and `get_object_or_404`.
- **Expected flows (the release gate, Decision 10).** `graph flow http:POST:/orders` on the FastAPI app gives route →
  handler (`exact`) → provider (`calls`) → service method → the declared implementation (`exact` `binds`, first) and the
  other implementation (`heuristic`) → the entity (`stores`); no fallback note; `--direction in` from the entity reaches
  the route (K9b criterion 2). The Django flow reaches the model from both views.
- **Walker, table-driven.** Each `Ref.how`; receiver refs and their scopes; each bind shape, including
  `Optional`/`| None`/`Annotated`/string annotations, and the shapes that give none; `Route.handler` on decorator
  routes; `Depends()` with no argument; gates: the same code without the library's import gives no wire, and a project's
  own `Model`, `Depends` or `select` gives none.
- **Resolution.** `self.m` through supertypes (and `INHERIT_DEPTH`); `self.x.m` from `__init__`, class annotations and
  supertype fields; `x.m` from params and locals; a class call as `construct`; the name fallback: 1 to 3 methods give
  `heuristic` edges, 4 give none, a stoplisted name and a dunder give none, TypeScript/JS output unchanged; a
  receiver call makes no `references` edge.
- **Binds caps (issue criterion).** An ABC with `MAX_SAME_NAME + 1` implementations gets no `binds` edge; one with 2
  gets two `heuristic` edges beside the `Depends` `exact` one.
- **Django URLs.** Converters to `:`; the local `include` prefix applied; another file's `include` gives no prefix;
  the non-literal `re_path` counted in one note; `as_view` handled by the verb methods; a file not named `urls.py`, or
  without the `django.urls` import, gives no route.
- **Unrecognised libraries.** A file using an unknown DI container and ORM gives the same refs, binds and routes as
  without them, no wire, no note.
- **Hostile input.** A `urlpatterns` of 100 000 entries, deeply nested `include`s, a 10 000-deep inheritance chain and
  a circular one, 10 000 `Depends` parameters, non-ASCII class, parameter and annotation names: the worker stays inside
  its caps, drops with a note and never raises; nothing outside `SAFE_ID` reaches a flow.
- **The query wire (Q1).** `check_facts` accepts `Wire("query", ...)` and rejects one with an unsafe `src` or `dst`; a
  definition that builds and queries `X` keeps both its ref and its `stores` edge; a cached row with no `query` wire
  still loads.
- **JS call facts in flows (Q2).** A flow over the K9a-node fixture (a route, its handler, a provider, an entity) has
  no fallback note with `typescript`, `tsx` and `javascript` listed, and `fallback` still lists a Java or Go file; the
  task is added only once this flow passes.
- **Frozen things.** The explain goldens; the C# and Node fixtures' expected edges; K2's context pack and K3's impact
  groups over the Python fixtures differ only by the new edge kinds they already ignore (Decision 1).

## Boundaries

The K9 proposal's Boundaries hold. For this slice:

- **Always:** read repository bytes only in the worker with `ast`, never compile, import or evaluate them; check every
  fact with `check_facts` and every identifier with `ident`/`SAFE_ID` (ASCII only, Decision 11); select every adapter by
  the file's imports; mark every inference without a declaration `heuristic`; stay inside the existing caps and note
  what was cut.
- **Ask first:** a new tree-sitter or third-party package; a config key; a new edge or node kind; reading a DI library
  (dependency-injector, injector, lagom) or structural Protocol matching (q4); a prompt or PR-body change.
- **Never:** select an adapter by a project's names; follow an `include` into another file for a prefix; parse a
  regex `re_path` beyond literal segments and named groups; let a Python name fallback run in a TypeScript, TSX, C#,
  Java or Go file; change a C# or Node output (the one exception is Q2: a JS flow no longer reports a fallback, and no
  JS fact or edge changes).

The change touches the worker's input handling (`graph_python.py`, `graph_http_python.py`), so the plan uses
`security-and-hardening` and the final review uses the `security-auditor` agent (K9 §Boundaries, the issue's Rules).

## Success criteria

1. On the FastAPI fixture, `agentflow graph flow http:POST:/<path>` shows the route, the handler, the `Depends`
   provider, the service through its abstract type to the declared implementation (`exact`, first) and the others
   (`heuristic`), and the SQLAlchemy entity it stores, with no fallback note.
2. On the Django fixture, routes come from `urls.py` with same-file `include` prefixes only, `http:ANY:`, handled by
   the function view or the class-based view's verb methods, and the flow reaches the model the view queries.
3. An abstract class with more than `MAX_SAME_NAME` implementations gets no `binds` edge; one with fewer gets a
   `heuristic` edge to each, beside any `exact` one.
4. `CALL_FACT_LANGS` lists `python` only once the fixture flow passes, and no flow marks a Python step as a fallback.
   It lists `typescript`, `tsx` and `javascript` only once a flow over the K9a-node fixture passes end to end (Q2); if
   it does not, that task is dropped and this criterion holds for Python alone.
5. An unrecognised ORM or DI library costs only the missing edge, with no error, note or dropped fact.
6. The hostile fixtures stay inside the caps and drop with a note.
7. `test_portability.py`, `validate` (0 warnings), the golden `explain` files, `uvx ruff@0.17.4 check .` and the full
   suite pass; `test_packaging.py` passes with the version bump and the changelog entry; playbook §18 has "What the
   index reads from Python (K9c)".

Observed, not gating: on agentflow's own repository, the share of routes with an `exact` handler and the share of
`calls` edges from the name fallback.

## Out of scope (deferred)

- **K9c-java** (Spring beans, `@Autowired`/constructor injection, Lombok per q6 A, Spring Data, JPA) and **K9c-go**
  (typed receivers, struct fields and `NewX` returns only, per q7 A): their own backlog items, specs and PRs. The plan
  records both items, each depending on this one.
- Flask's `add_url_rule` and Flask-SQLAlchemy (`db.Model`, `Model.query`): later rows (K9 §1 keeps Flask's routes as
  they are).
- A Django model that inherits `models.Model` only through a project base class, and Django REST framework routers
  and viewsets: later rows (direct bases only, as K9a-node's `ENTITY_BASES`).
- Cross-file prefixes (`include("app.urls")`, `app.include_router(router, prefix=...)`).
- Python DI libraries (dependency-injector, injector, lagom) and structural Protocol matching (q4).
- Commands and jobs (click, typer, Celery, management commands: K9f); schema files and `__tablename__` joins to tables
  (K9e); cross-repository continuation (K9d); PHP and the coarse-only languages.

## Amendments

To `docs/agentflow-agentflow-knowledge-graph-k9-proposal.md`, recorded here (Decision 49's rule):

1. **K9c is three PRs.** K9c-py (this spec), then K9c-java, then K9c-go, each with its own version bump, fixtures and
   security review (q1; Decision 23's pattern), in Decision 10's order.
2. **Decision 33 is K9a's scope.** Decision 19 holds for Python: an unresolved Python receiver call falls back to the
   method's name under `NAME_FALLBACK_MAX` and a stoplist (`NAME_STOPLIST` plus a Python addition) (q3). §2's
   "TypeScript with a declared type, C#, Java and Go never use the fallback" holds; an annotated Python receiver that
   resolves never falls back either.
3. **A Django route answers `ANY`** and a class-based view is handled by its verb methods (q5), as a Razor Page is
   (Decision 31); a `re_path` is read only when literal-reducible, else counted (Decision 21's rule).
4. **Python's only declared binding in K9c is FastAPI `Depends`;** an abstract Python type is an explicit `ABC`,
   `ABCMeta` or `Protocol` subclass (q4).

5. **A query wire.** `WIRE_HOWS` gains `query` (Q1): "a call in this definition is typed over entity X", one meaning
   per record (Decision 27). An additive model change under Decision 1's rule, with no new edge or node kind: the
   `stores` edge it yields already exists.
6. **`CALL_FACT_LANGS` also lists the JS languages** (Q2), once the K9a-node fixture flow passes; K9a-node left it at
   `("csharp",)`.

## Open Questions

None.

**Resolved (2026-12-06, grilling, each as recommended)**

- **Q1 — The fact for "this definition queries entity X".** `Wire("query", <definition's dotted name>, <entity as
  written>)`, added to `WIRE_HOWS` and checked by `check_facts` like any wire; B (a `store` ref how) loses information
  when a definition builds and queries `X`, C leaves the function-argument forms with no `stores` edge (§2 SQLAlchemy and
  Django, §3 `stores`, Contracts, Testing strategy "The query wire", Amendment 5).
- **Q2 — JS languages in `CALL_FACT_LANGS`.** Yes: `typescript`, `tsx` and `javascript` join in a task of their own,
  built only once a flow over the K9a-node fixture passes end to end, with a changelog line; if the flow fails, the task
  is dropped without touching the Python work (§5, Contracts, Project structure, Testing strategy "JS call facts in
  flows", Boundaries, Success criterion 4, Amendment 6).

## Next step

Approve this spec by changing its status line to `Status: approved`. Then plan K9c-py in
`docs/plans/<date>-agentflow-issue-116.md` with `writing-plans`, loading `security-and-hardening` (the worker's input
handling), with a paper check that the Python wiring fits `graph_bind.py`'s tables, and recording the
`K9c-java` and `K9c-go` backlog items, each depending on `issue-116`.
