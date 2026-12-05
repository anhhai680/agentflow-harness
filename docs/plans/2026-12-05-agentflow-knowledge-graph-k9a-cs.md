# Knowledge graph K9a-cs: the model, and its C# facts — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The index records how C# code runs. Each route is tied to the method that handles it, and that includes minimal APIs, convention-routed MVC actions, Razor Pages and Blazor `@page` screens. A reference records how a name is used. Typed members let `_orders.Place()` resolve to `OrderService.Place`. Dependency-injection registrations, mediator handlers and EF Core `DbSet`s become `binds` and `stores` edges. An MVC action and a page model get `renders` edges to their views.

**Architecture:**
- The model is language-neutral. In `graph_model.py`, `Ref` gains `how`, `Route` gains `handler`, and there are four new records: `Bind`, `Wire`, `Convention` and `Action`. There is a `screen` route kind and six new edge kinds. All of it is checked by `check_facts` under the same closed-schema discipline as today.
- In the worker, C# is read by three modules over one tree:
  - the walker, `graph_syntax_csharp.py`: `how`, receiver calls and `Bind`s;
  - `graph_bind_csharp.py`: DI, mediator and EF Core `Wire`s, from the tables in the pure `graph_bind.py`;
  - `graph_pages_csharp.py`: MVC conventions, actions and `View()` calls.

  `graph_http_csharp.py` also reads minimal APIs. A new stdlib reader, `graph_razor.py`, reads `.cshtml` and `.razor` files by line patterns.
- In the engine, `graph_resolve.py` turns the facts into the six edges. Its namespace lookup is refactored into one reusable `TypeScope`, so the existing references are unchanged. `graph_build.py` stores the keys of convention-expanded routes and re-resolves the call sites they touch, in one extra wave.

**Tech Stack:** Python 3.12, stdlib plus `pyyaml`. tree-sitter (`tree-sitter-c-sharp==0.24.0`, already pinned) runs in the worker only. Tests use pytest.

**Spec:** `docs/agentflow-agentflow-knowledge-graph-k9-proposal.md` (Status: approved). Read these sections:
- §1 "The model (K9a)";
- §2 "Resolving a call (K9a)";
- §4 "Run-time bindings and data access", the first three paragraphs and the language paragraph;
- Testing strategy: "Synthetic fixtures only", "Flow tests compare edges", "Entry points without an API", "Facts are checked like any facts", "Resolver tests are table-driven" and "Hostile input";
- Success criteria 1, 2, 4 and 5, as far as edges can show them before K9b;
- Decisions 1, 2, 4, 10, 12, 16, 21 and 23, and the planning decisions 27 to 32, 43 and 44.

This is K9a-cs, the first of K9a's two PRs (Decision 23). K9a-node is its own plan. It ships after K9w (Decision 13). It shares no file with K9v.

Before Task 2, load `security-and-hardening`: the worker's readers parse untrusted bytes, and this plan adds a reader and a file family (§ Boundaries, last paragraph). The final review uses the `security-auditor` agent.

## Global Constraints

- The engine stays stdlib + `pyyaml>=6`. No new tree-sitter package: `graph_worker.py`'s header and `graph_worker.py.lock` do not change.
- No project strings in the engine (`test_portability.py`). Fixture names are invented (`Shop.*`). Library names (`DbSet`, `IRequestHandler`, `AddScoped`) are adapter table rows, never a project's names.
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical: `git diff --exit-code agentflow/tests/fixtures/explain/`.
- **Additive edges (Decision 1).** A `references` edge is made exactly when it is made today, except for refs that only exist because of this plan:
  - a `decorate` ref, an attribute's name, which may now reach an attribute class of the repository;
  - a receiver call, which never makes a `references` edge.

  Both are spec Decision 43. K1b's C# fixture (`fixtures/graph/csharp/expected.yaml`) keeps its `imports`, `references`, `tests` and `depends_on` edges unchanged.
- **Names stay ASCII identifiers (Decision 11).** Every new name field passes `graph_model.ident`. A name that fails is dropped and counted in the walker's `drops` (so K9w's dropped-names line counts it), never stored.
- **Nothing is evaluated.** Paths, templates and names are read only from string literals and identifiers. An attribute's or a call's other arguments are never read.
- **Confidence (§1, last paragraph):**
  - An edge is `exact` only when tree-sitter read it and its target is the single symbol the name can mean.
  - These are `heuristic`: several targets (each one), the `handled_by` window rule, an implementation that no registration names, every `stores` edge and every edge whose origin is a `razor` file.
  - Coarse facts make none of the six kinds.
- **Extractor versions:** `csharp` goes `"2"` → `"3"`. `razor` is new at `"1"`. No other language's version changes: their `Ref.how` is `""` and `Route.handler` is `""`.
- **Cached rows from before K9 still load (Testing strategy):**
  - a cached `Facts` row may lack `binds`, `wires`, `conventions` and `actions`;
  - a cached ref may lack `how`;
  - a cached route may lack `handler`.

  A reply from a worker must carry them all.
- **New caps** (`graph_model`):
  - `MAX_BINDS = 5000`, `MAX_WIRES = 2000`, `MAX_ACTIONS = 5000`;
  - `CONVENTIONS_MAX = 16` per file, the spec's name;
  - `BIND_ARGS_MAX = 4`.

  In the resolver: `HANDLER_WINDOW = 3` lines, `INHERIT_DEPTH = 4`, `CONVENTION_FILES_MAX = 8`, `VIEW_DEPTH = 4` ancestor directories, and implementations at most `MAX_SAME_NAME` (8).
- The resolver keeps `MAX_LOOKUPS` per file. Every new type lookup is charged to it.
- **Commits:** each message is one imperative sentence ending with the `Co-Authored-By` trailer from `project.commit_trailer`. Run `uvx ruff@0.17.4 check .` before every commit.
- **Test commands:** `uv run --no-project --with pyyaml --with pytest pytest <file> --import-mode=prepend -q`. Tests that need grammars use the existing `exact` fixture or `need_grammars()` and skip without uv's cache.

## Decisions settled in the spec (Decisions 27 to 32)

These were left open by the approved spec, settled in grilling on 2026-12-05 and written into the spec as Decisions 27 to 32 (numbered here 1 to 6, in that order). No task amends the spec.

1. **`Wire`, `Convention` and `Action` are fact records.** §1 names three additions. A DI registration, a mediator handler, an EF entity set and a `View()` call need a record of their own, and so do the spec's "Convention fact" and "page fact" (here `Action`). Facts are the worker's internal schema, not a public interface.
2. **Implementations without a registration (§4 against Success criterion 4).** For an interface or abstract class with N implementations in the repository, the file declaring it makes a `heuristic` `binds` edge to each one, as long as N ≤ `MAX_SAME_NAME`. Past that it makes none. A registration's `binds` edge is `exact` and sits beside them. K9b shows declared bindings first. So criterion 4 holds, and N = 1 is §4's case.
3. **The inherited-member gap.** Some lookups resolve a name written in another file, in that file's scope:
   - a supertype's member;
   - an entity set's entity type;
   - a `_ViewImports.cshtml` `@using`.

   That file's imports are not among the caller's wanted keys. So such an edge is refreshed when the caller or the named file changes, and not when only a third file changes. This is the accepted gap, like Go's nested module. It is documented in `graph_resolve`'s docstring and exempted, by name, in the "every key is wanted" test.
4. **C# adapter gates are the library's own names written in the code, not imports.** ASP.NET Core's implicit global usings make an import gate miss most projects. K3c's controller gate is the precedent. Decision 4's "never by a project's names" holds.
5. **A Razor Page answers `ANY`.** Its route is `http:ANY:<template>`, and every `On<Verb>…` handler of its page model is `handled_by` from it. A Blazor `@page` is a `screen` route whose method is `""`.
6. **An MVC action with no verb attribute is `GET`** (the spec's default). An action in a controller with neither a class `[Route]` nor `[ApiController]`, whose verb attributes carry no template, gives `Action` facts and no route. Today such a method wrongly gets a route at the class prefix, `/`.

## Review Focus

1. **Partial types.** A `this.Audit()` call whose `Audit` lives in the other file of a `partial` class gets a `calls` edge to it. Two declaring files give two edges, `heuristic`. Test in Task 8.
2. **A local or parameter shadowing a field.** `var orders = new OrderCache(); orders.Get()` in a type that has a field `orders` of another type resolves through the local. The innermost owner wins. Tests in Tasks 3 and 8.
3. **Generic, nullable and qualified declared types.** For `IRepository<Order>?` and `Shop.Core.IClock`, `Bind.type` is the head and the generic arguments are kept. An array, tuple, pointer or `dynamic` type gives no `Bind`. Test in Task 3.
4. **Methods that are not conventional actions.** These give no `Action`, and an attribute-routed controller never gets a `/` route:
   - `[NonAction]`, `static`, non-public and `abstract` methods;
   - every method of an `[ApiController]`;
   - a method in a class with a class-level `[Route]`.

   Test in Task 5.
5. **Top-level `Program.cs`.** These cases are counted and give the route with no prefix, never the wrong one:
   - a group variable declared in another method, or reassigned;
   - a `MapGet` whose path is not a literal;
   - a handler that is a top-level local function, which is not a definition, so its route gets no `handled_by`.

   Test in Task 4.

---

### Task 1: Measure, and check the adapter design against Java

The spec's Next step asks for three shares to be measured before this plan's code. Success criterion 2's thresholds come later, in Task 12. This task commits documents only.

**Files:**
- Modify: `docs/plans/2026-12-05-agentflow-knowledge-graph-k9a-cs.md` (append a "Measurements" section and a "Java check" section at the end)

**Interfaces:**
- Produces:
  - `HANDLER_WINDOW: int`, which Task 8 uses; it stays 3 unless the measurement says otherwise;
  - the Java check's verdict.

- [x] **Step 1: Pick the repositories.** Run `agentflow workspace list --json`. Choose one C# web repository with controllers, and one TypeScript backend.
- [x] **Step 2: Measure the handler rule.** Write a scratch script in the session's scratchpad, never in the repository. It opens each repository's live store with `graph_store.open_read`. For every `route` node it takes the file's `symbol` nodes (`graph_store.nodes_at`) and counts:
  - the routes with a symbol whose `line ≤ route.line ≤ end`;
  - the routes with none, but whose first symbol starts within 1, 2, 3 or 5 lines below the route.

  Record the share for each window. Set `HANDLER_WINDOW` to the smallest window that reaches the share plateau. Keep 3 when 3 is on it.
- [x] **Step 3: Measure routes no reader sees.** On each base branch, run `git grep -cE '\.Map(Get|Post|Put|Delete|Patch|Methods|Group)\(' origin/<base> -- '*.cs'` and `git grep -cE '\b(app|router|fastify)\.(get|post|put|delete|patch|use)\(' origin/<base> -- '*.ts' '*.js'`. Record those counts next to the route nodes the index holds.
- [x] **Step 4: Measure calls through wiring.** In the C# repository's controller files, use `git grep` to count the method calls whose receiver is a field or constructor parameter typed `I<Upper>…`, then the `.Send(` and `.Publish(` calls on a mediator-typed field, and divide each by all member calls in those files. Record the two shares.
- [x] **Step 5: The Java check (§4, "C#'s adapter design must carry it without a rewrite").** Write a table of one row per Java family. The columns are the `graph_bind` row kind it needs (`register`, `handler_base`, `entity_container`, `entity_set`, `store_receiver`) and what is missing. The families are:
  - Spring `@Service`/`@Component`/`@Repository` beans;
  - `@Autowired` and constructor injection;
  - Guice `bind(I).to(T)`;
  - Spring Data `JpaRepository<T, ID>`;
  - JPA `@Entity` with an `EntityManager`.

  A family that needs a row kind the tables lack is named as a K9c addition. A family that needs a change to an existing row's fields is a failure: fix Task 6's table shape before Task 6 starts.
- [x] **Step 6: Commit.** Message: "Record the K9a-cs measurements and the Java check of the adapter tables."

---

### Task 2: The model

**Files:**
- Modify: `agentflow/graph_model.py`
- Modify: `agentflow/graph_resolve.py` (`route_key` only)
- Test: `agentflow/tests/test_graph_model.py`

**Interfaces:**
- Produces (`graph_model`):

```python
EDGE_KINDS = (..., "handled_by", "calls", "inherits", "binds", "stores", "renders")  # appended, order kept
ROUTE_KINDS = ("http", "rpc", "screen")
REF_HOWS = ("", "call", "construct", "inherit", "type", "decorate", "render")
BIND_HOWS = ("field", "param", "local", "return")
WIRE_HOWS = ("register", "handles", "entity", "view")
MAX_BINDS, MAX_WIRES, MAX_ACTIONS, CONVENTIONS_MAX, BIND_ARGS_MAX = 5000, 2000, 5000, 16, 4
LATE_FIELDS = ("routes", "calls", "binds", "wires", "conventions", "actions")  # a cached row may lack these

@dataclass(frozen=True)
class Ref:  name: str; line: int; scope: str; how: str = ""
@dataclass(frozen=True)
class Route: kind; method; path; name; line; signature; doc; handler: str = ""  # a dotted name, or "" (declared on the handler)
@dataclass(frozen=True)
class Bind: owner: str; name: str; type: str; args: tuple[str, ...]; how: str; line: int
@dataclass(frozen=True)
class Wire: how: str; src: str; dst: str; line: int
@dataclass(frozen=True)
class Convention: template: str; area: str; line: int   # template as written: "{controller=Home}/{action=Index}/{id?}"
@dataclass(frozen=True)
class Action: controller: str; action: str; method: str; area: str; line: int   # one per verb
# Facts gains: binds, wires, conventions, actions (tuples, default ())
```

- `route_key(route)`: `screen:<path>` for `kind == "screen"`; `http` and `rpc` keys are unchanged.

- [x] **Step 1: Write the failing tests** in `test_graph_model.py`:
  - `test_new_records_round_trip`: `check_facts(to_json(f), "csharp", 50) == f`, where `f` holds one record of each new kind, a `Ref` with `how="call"` and a `Route` with `handler="Program.$handler_12"`.
  - `test_ref_how_must_be_known`: `how="invoke"` refuses the whole reply (None).
  - `test_bind_checks`: each of these gives None:
    - a `name` with a dot;
    - a `type` of `"a b"`;
    - 5 `args`;
    - `how="global"`;
    - a line past the file;
    - an `owner` of `"1x"`.

    `owner=""` is accepted, for a top-level statement.
  - `test_wire_checks`:
    - `dst=""` is accepted only when `how == "view"`;
    - `src` must be an identifier;
    - an unknown `how` is refused.
  - `test_convention_checks`: `"{controller=Home}/{action=Index}/{id?}"` and `"{area:exists}/{controller}/{action}"` are accepted. These give None:
    - a template holding `"<"` or a space;
    - a template of 201 characters;
    - a template with a `..` segment;
    - an `area` with a dot.
  - `test_action_checks`:
    - `method="ANY"` is refused, because an action's verb is a real verb;
    - an `action` with a dot is refused;
    - `area=""` is accepted.
  - `test_screen_routes`:
    - `Route("screen", "", "/cart", "", 3, "", "")` is accepted;
    - a screen route with `method="GET"` is refused;
    - `route_key` of it is `"screen:/cart"`.
  - `test_caps`: `MAX_BINDS + 1` binds refuses the reply, and so do `CONVENTIONS_MAX + 1` conventions.
  - `test_a_cached_row_from_before_k9_loads` (Testing strategy): a dict with no `binds`, `wires`, `conventions` or `actions` key, whose refs have no `how` and whose routes have no `handler`, loads with `cached=True` (all empty, `how == ""`, `handler == ""`). The same dict with `cached=False` gives None.
  - `test_edge_kinds_are_additive`: `EDGE_KINDS[:9]` equals the K8 tuple, written out in the test, and the six new kinds follow in the order above.
- [x] **Step 2: Run them to see them fail.** Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_model.py --import-mode=prepend -q`. Expected: FAIL, `ImportError` or `AttributeError`.
- [x] **Step 3: Implement it.**
  - Keep the dataclass field order above, so that every existing positional `Ref(...)` and `Route(...)` call still works.
  - `to_json` writes `args` as a list.
  - The convention template pattern is `[A-Za-z0-9._@+/{}=?:*~-]{0,200}`, with no `..` segment.
  - For a cached row, extend the existing "absent keys" rule to `LATE_FIELDS`, and fill a missing `how` or `handler` on each record.
  - Update the module docstring's paragraph on `check_facts`.
- [x] **Step 4: Run the tests to see them pass**, plus `test_graph_resolve.py`, `test_graph_build.py` and `test_graph_store.py`. Expected: PASS. Nothing else changed behaviour.
- [x] **Step 5: Commit.** Message: "Add the K9 fact records, the screen route kind and six edge kinds to the graph model."

---

### Task 3: The C# walker: how a name is used, receiver calls and typed members

**Files:**
- Create: `agentflow/graph_bind.py` (pure, stdlib + `graph_model`; Task 6 adds its tables)
- Modify: `agentflow/graph_syntax_base.py` (`Base.note` takes `how`)
- Modify: `agentflow/graph_syntax_csharp.py`
- Modify: `agentflow/graph_http.py` (`inline_handler`)
- Modify: `agentflow/graph_model.py` (`EXTRACTOR_VERSIONS["csharp"] = "3"`)
- Test: `agentflow/tests/test_graph_syntax_csharp.py`, `agentflow/tests/test_graph_bind.py` (new)

**Interfaces:**
- Consumes: Task 2's `Ref.how`, `Bind` and `REF_HOWS`.
- Produces:

```python
# graph_bind
HOW_RANK = {"inherit": 6, "construct": 5, "call": 4, "render": 3, "decorate": 2, "type": 1, "": 0}
def merge_how(a: str, b: str) -> str            # the higher-ranked of two
def is_abstract_type(lang: str, signature: str) -> bool  # csharp: an `interface`, or an `abstract` class
# graph_http
def inline_handler(scope: str, line: int) -> str  # "<scope>.$handler_<line>", or "$handler_<line>" at top level; "" if not an identifier
# graph_syntax_base.Base
def note(self, parts: list[str], node, scope: str, how: str = "") -> None  # keeps one ref per (name, scope); its how is merge_how of all
```

- The C# rules this task adds:
  - **how:**
    - a type position is `type`;
    - `new T(...)` is `construct`;
    - a `base_list` entry or a primary-constructor base is `inherit`, but its generic arguments are `type`;
    - an attribute's name is `decorate` (attribute lists were skipped until now; their arguments are still never read);
    - the function of an `invocation_expression` is `call`;
    - an upper-case chain that is not invoked stays `""`.
  - **Receiver calls:** an invoked chain whose head is a lower-case identifier, `this` or `base` (`_orders.Place`, `this.Save`, `base.Run`) is a `Ref` with `how="call"`. So is an unqualified invocation `Save(...)`, whether or not the file has a `using static`. A conditional access (`x?.Save()`) is read like `x.Save()`.
  - **Binds:**
    - a field or property with a declared type: `owner` = the type, `how="field"`;
    - a method parameter: `owner` = the method;
    - a constructor or primary-constructor parameter: `owner` = the type, `how="param"`;
    - a local whose type is written (`Foo x = ...` or `var x = new Foo(...)`): `owner` = the enclosing definition, `how="local"`.

    `type` is the head of a `generic_name` or `qualified_name`, with a nullable `?` removed. `args` are the generic arguments that are plain or qualified names, at most `BIND_ARGS_MAX`, and more are cut. `var` from anything but `new`, and array, tuple, pointer, `dynamic` and `object` types, give no `Bind`. C# emits no `return` binds.
  - **Inline handlers:** a lambda passed as the second argument of a minimal-API `Map{Get,Post,Put,Delete,Patch}`, or as the third argument of `MapMethods`, is a `Def` named `inline_handler(scope, line)` of kind `function`, spanning the lambda. Its body's refs and its parameters' binds are scoped to it. Task 4's reader names the same handler.

- [x] **Step 1: Write the failing tests.**
  - In `test_graph_bind.py`:
    - `test_merge_how_keeps_the_strongest`: `merge_how("type", "construct") == "construct"` and `merge_how("call", "inherit") == "inherit"`.
    - `test_is_abstract_type`: `"public interface IClock"` and `"public abstract class Repo"` are true. `"public class InterfaceThing : IFoo"` and `"public sealed class Repo"` are false.
    - `test_inline_handler`: `("", 12)` gives `"$handler_12"`, `("Api", 7)` gives `"Api.$handler_7"`, and a 199-character scope gives `""`.
  - In `test_graph_syntax_csharp.py` (exact fixture), with this source:

    ```csharp
    namespace Shop;
    [Serializable] public class OrdersController : ControllerBase, IAudited {
        private readonly IOrderService _orders; private IRepository<Order>? _repo; public IClock Clock { get; }
        public OrdersController(IOrderService orders, IMediator mediator) { _orders = orders; }
        public object Create(PlaceOrder cmd, int n) { var cache = new OrderCache(); cache.Get(); _orders.Place(cmd); this.Save(); Save(); base.Run(); return new Receipt(); }
        void Save() {} }
    ```

    The tests:
    - `test_how_labels`: `(name, scope, how)` includes:
      - `("ControllerBase", "OrdersController", "inherit")`;
      - `("IAudited", "OrdersController", "inherit")`;
      - `("Serializable", "OrdersController", "decorate")`;
      - `("PlaceOrder", "OrdersController.Create", "type")`;
      - `("Receipt", "OrdersController.Create", "construct")`;
      - `("OrderCache", "OrdersController.Create", "construct")`.
    - `test_receiver_calls`: the refs with `how == "call"` scoped to `OrdersController.Create` are exactly `{"cache.Get", "_orders.Place", "this.Save", "Save", "base.Run"}`.
    - `test_binds` (Review Focus 2 and 3): `(owner, name, type, args, how)` are, in order:
      - `("OrdersController", "_orders", "IOrderService", (), "field")`;
      - `("OrdersController", "_repo", "IRepository", ("Order",), "field")`;
      - `("OrdersController", "Clock", "IClock", (), "field")`;
      - `("OrdersController", "orders", "IOrderService", (), "param")`;
      - `("OrdersController", "mediator", "IMediator", (), "param")`;
      - `("OrdersController.Create", "cmd", "PlaceOrder", (), "param")`;
      - `("OrdersController.Create", "cache", "OrderCache", (), "local")`.

      `n` (an `int`) gives none.
    - `test_no_bind_for_untyped_or_shapeless_types`: `var x = Make(); int[] a; (int, int) t; dynamic d; object o;` gives no `Bind`, and a qualified `Shop.Core.IClock c` gives `type == "Shop.Core.IClock"`.
    - `test_minimal_api_lambda_is_a_definition`: `app.MapGet("/x", (IOrderService s) => s.Find(1));` at line 3 of a top-level file gives `Def("$handler_3", "function", ...)`, `Bind("$handler_3", "s", "IOrderService", (), "param", 3)` and a ref `("s.Find", "$handler_3", "call")`.
    - `test_a_ten_thousand_link_chain_is_bounded` (Hostile input): `a.b.c…` with 10,000 links as one invocation parses in under 2 s with no exception. Its ref is dropped by the name check and counted in the notes.
  - Update the existing tests:
    - `exact.languages["csharp"]` is now `"3+0.24.0"`;
    - each exact-set refs assertion (e.g. the one asserting `{("Baz", "C.M"), ("Qux", "C.M")}`) gains only the receiver-call and decorate refs this task adds, and keeps every pair it had.
- [x] **Step 2: Run them to see them fail.** Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax_csharp.py agentflow/tests/test_graph_bind.py --import-mode=prepend -q`. Expected: FAIL.
- [x] **Step 3: Implement it.**
  - `Base` keeps a `hows: dict[tuple[str, str], str]` beside `chains`, so the Java, Go and JS walkers are untouched and emit `how=""`.
  - In the C# walker, the reference stack's items become `(node, scope, typed, how)`.
  - Bind collection hangs off `members` (fields and properties), `method` (parameters), the type's primary-constructor parameters, constructors (which today are roots) and `walk_references` (locals).
  - `Walk.facts` passes `binds` to `Facts`. Cut them to `MAX_BINDS` with `cut_rows`, and count drops in `self.drops["binds"]`.
  - Update the module docstring's rules paragraph.
- [x] **Step 4: Run the tests to see them pass**, plus `test_graph_languages.py -k csharp`. Expected: PASS. K1b's C# expected edges are unchanged; the global constraint says why.
- [x] **Step 5: Commit.** Message: "Label how C# names are used and read typed members and receiver calls."

---

### Task 4: Minimal APIs and route handlers

**Files:**
- Modify: `agentflow/graph_http_csharp.py`
- Test: `agentflow/tests/test_graph_syntax_csharp.py` (an exact-fixture section "minimal APIs")

**Interfaces:**
- Consumes: `graph_http.inline_handler`, and Task 2's `Route.handler`.
- Produces: `Route("http", <verb>, <template>, "", line, signature, "", handler)` for each minimal-API registration. Its `handler` is one of:
  - the method group as written (`"OrderEndpoints.Create"`, or `"Create"`);
  - `inline_handler(scope, line)` for a lambda;
  - `""` for anything else, which is still a route.

- The rules:
  - `<recv>.Map{Get,Post,Put,Delete,Patch}(path, handler)` and `<recv>.MapMethods(path, new[] {"GET", ...}, handler)` count when their first argument is a literal (`_literal`). The verbs of `MapMethods` are literals in `ROUTE_METHODS` other than `ANY`, at most `PATHS_PER_DECL`.
  - A prefix comes from `var g = <recv>.MapGroup("/p")` declared in the same scope (method, or the top-level statements). A group of a known group joins its prefix (`var v1 = g.MapGroup("/v1")`), and so does a chained `app.MapGroup("/api").MapGet(...)`.
  - A receiver that is not a known group variable has no prefix, and that is not counted. A group variable assigned twice in one scope is unknown: its routes take no prefix and add one `routes_skipped`.
  - At most 64 group variables are kept per file; more add `routes_skipped`.
  - A path that is not a literal is counted (`routes_skipped`), as K3c does.
  - The gate is the method names, per the plan's Decision 4.

- [x] **Step 1: Write the failing tests:**
  - `test_minimal_api_routes_and_handlers`, on this source:

    ```csharp
    var app = builder.Build();
    var api = app.MapGroup("/api"); var v1 = api.MapGroup("v1");
    v1.MapGet("/orders/{id:int}", (int id, IOrderService s) => s.Find(id));
    api.MapPost("/orders", OrderEndpoints.Create);
    app.MapGroup("/admin").MapDelete("/orders/{id}", Remove);
    app.MapMethods("/ping", new[] { "GET", "HEAD" }, () => "ok");
    ```

    The `(method, path, handler)` are:
    - `("GET", "/api/v1/orders/:", "$handler_3")`;
    - `("POST", "/api/orders", "OrderEndpoints.Create")`;
    - `("DELETE", "/admin/orders/:", "Remove")`;
    - `("GET", "/ping", "$handler_6")`;
    - `("HEAD", "/ping", "$handler_6")`.
  - `test_minimal_api_prefix_only_from_the_same_scope` (Review Focus 5): a group declared in `static void A()` and used in `static void B()` gives the route with no prefix. A group variable assigned twice gives no prefix and one `routes_skipped`. `MapGet(path, h)` with `path` a variable gives no route and one `routes_skipped`.
  - `test_attribute_routes_have_no_handler_name`: the existing controller test's routes all have `handler == ""`.
  - `test_a_thousand_groups_are_bounded` (Hostile input): 1,000 chained `MapGroup` declarations keep 64 groups, add `routes_skipped`, and parse in under 2 s.
- [x] **Step 2: Run them to see them fail.** Expected: FAIL.
- [x] **Step 3: Implement it** in `read`. Groups are tracked per scope, in a dict keyed by `(scope, variable)` that is filled as the explicit stack meets `local_declaration_statement`s, in document order. Update the module docstring.
- [x] **Step 4: Run the tests to see them pass.** Expected: PASS.
- [x] **Step 5: Commit.** Message: "Read ASP.NET Core minimal API routes and the handlers they name."

---

### Task 5: MVC conventions, conventional actions and `View()` calls

**Files:**
- Create: `agentflow/graph_pages_csharp.py` (the worker's tree reading, plus pure path rules the resolver also uses)
- Modify: `agentflow/graph_syntax_csharp.py` (`Walk.facts` calls `graph_pages_csharp.read`)
- Modify: `agentflow/graph_http_csharp.py` (it makes no route for a conventional action)
- Test: `agentflow/tests/test_graph_pages_csharp.py` (new: the pure rules need no grammar, and the reading uses the exact fixture)

**Interfaces:**
- Consumes: `graph_http_csharp`'s `_attributes`, `_template`, `_literal`, `_simple_name` and `_arguments`. Import them, never copy them.
- Produces:

```python
DEFAULT_TEMPLATE = "{controller=Home}/{action=Index}/{id?}"
CONVENTION_METHODS = ("MapControllerRoute", "MapAreaControllerRoute", "MapDefaultControllerRoute")
VIEW_METHODS = ("View", "PartialView")

@dataclass
class Pages:
    conventions: list[Convention]; actions: list[Action]; wires: list[Wire]   # wires: how="view"
    skipped: dict[str, int]                                                    # conventions_skipped, actions_skipped, views_skipped
    def notes(self) -> list[str]
def read(walk, root) -> Pages
def conventional(walk, class_node) -> bool   # a *Controller class (or one whose base list names Controller) with no class [Route] and no [ApiController]
# pure:
def expand_convention(template: str, area: str, controller: str, action: str) -> list[str]  # written paths, at most ROUTES_PER_HANDLER
def view_paths(controller_file: str, controller: str, area: str, view: str) -> list[str]
def controller_paths(view_file: str, controller: str, area: str) -> list[str]
```

- The rules:
  - **A `Convention`** comes from:
    - `MapControllerRoute(name, pattern)`, with the pattern positional or named `pattern:`;
    - `MapAreaControllerRoute(name, areaName, pattern)`, whose `area` is `areaName`;
    - `MapDefaultControllerRoute()`, whose template is `DEFAULT_TEMPLATE`.

    These add `conventions_skipped` and give no fact: a non-literal pattern or area, more than `CONVENTIONS_MAX` in one file, and a class whose base list names `IControllerModelConvention`, `IApplicationModelConvention` or `IActionModelConvention` (Decision 21).
  - **An `Action`** is one per verb of each public, non-static, non-abstract method of a `conventional` class that has no `[NonAction]` and whose verb attributes carry no template:
    - `controller` is the class's qualified definition name;
    - `action` is the method's name;
    - `method` comes from `[HttpGet]`, `[HttpPost]` and the rest, default `GET`;
    - `area` comes from the class's or the method's `[Area("X")]` literal.
  - **`graph_http_csharp._class`** returns before handlers for a `conventional` class whose methods carry no template. A method with a templated verb attribute or a `[Route]` still gives K3c's route.
  - **A `Wire("view", <action definition>, <name>, line)`** comes from `View()` or `View("Name")` (and `PartialView`) inside a method of a `*Controller` class. A name holding `/` or `~` is not read, and adds `views_skipped`. The `dst` is `""` for `View()`.
  - **`expand_convention`:** split the template on `/`.
    - `{controller}` and `{controller=D}` give `controller` without its `Controller` suffix, and `{action…}` gives the action.
    - `{area}` and `{area:exists}` give the area. They give nothing when the action has no area.
    - Any other `{x}`, `{x?}`, `{x:int}` or `{*x}` is a parameter, kept for `code_template`.
    - A literal stays.
    - A convention whose `area` is non-empty matches only actions of that area. A template without an area token never matches an action that has an area.
    - The variants are every prefix of the segment list whose dropped tail is all optional (`?`) or defaulted to the substituted value (case-insensitive).
- **The pure path rules:**
  - `view_paths` gives `<D>/Views/<C>/<V>.cshtml`, then `<D>/Views/Shared/<V>.cshtml`, for each ancestor `D` of the controller file, nearest first, at most `VIEW_DEPTH`. With an area it gives `<D>/Areas/<A>/Views/<C>/<V>.cshtml` and `<D>/Areas/<A>/Views/Shared/<V>.cshtml` first.
  - `controller_paths` gives `<D>/Controllers/<C>Controller.cs` (and the `Areas/<A>/Controllers/` form first, with an area) for each ancestor `D` of the view file, nearest first, at most `VIEW_DEPTH`.

- [x] **Step 1: Write the failing tests:**
  - `test_expand_the_default_template`: `expand_convention(DEFAULT_TEMPLATE, "", "HomeController", "Index")` is `["/", "/Home", "/Home/Index", "/Home/Index/{id?}"]` in some fixed order. `("OrdersController", "Edit")` gives `["/Orders/Edit", "/Orders/Edit/{id?}"]`.
  - `test_expand_areas`:
    - `("{area:exists}/{controller=Home}/{action=Index}/{id?}", "", "AdminController", "Index")` with action area `"Ops"` includes `"/Ops/Admin"`;
    - the same action with no area gives `[]`;
    - a convention with `area="Ops"` gives `[]` for an action of area `"Sales"`.
  - `test_expand_is_capped`: a template of 30 optional segments gives at most `ROUTES_PER_HANDLER` paths.
  - `test_view_and_controller_paths`: `view_paths("src/Web/Controllers/HomeController.cs", "Home", "", "Index")` starts with `"src/Web/Controllers/Views/Home/Index.cshtml"`, `"src/Web/Controllers/Views/Shared/Index.cshtml"`, `"src/Web/Views/Home/Index.cshtml"`. `controller_paths("src/Web/Views/Home/Index.cshtml", "Home", "")` includes `"src/Web/Controllers/HomeController.cs"`.
  - `test_conventions_and_actions` (exact fixture), on a `Program.cs` with `MapControllerRoute("default", "{controller=Home}/{action=Index}/{id?}")`, `MapAreaControllerRoute("ops", "Ops", "Ops/{controller}/{action}")`, `MapDefaultControllerRoute()` and `MapControllerRoute("x", pattern)`. It gives three conventions, and the last one is `conventions_skipped: 1`.
  - `test_conventional_actions` (Review Focus 4): in `class HomeController : Controller`:
    - `Index()` gives `GET`;
    - `[HttpPost] Save()` gives `POST`;
    - `[NonAction] public void Helper()`, `private` and `static` methods give nothing;
    - no route is produced for the class.

    An `[ApiController] class OrdersController` with `[HttpGet("{id}")]` gives its K3c route and no `Action`.
  - `test_view_wires`: `return View();` in `HomeController.Index` gives `Wire("view", "HomeController.Index", "", line)`. `View("Saved")` gives `dst == "Saved"`. `View("~/Views/X.cshtml")` gives no wire and `views_skipped: 1`.
- [x] **Step 2: Run them to see them fail.** Expected: FAIL.
- [x] **Step 3: Implement it.**
  - `Walk.facts` adds `conventions`, `actions` and the view `wires` to `Facts`, and the `Pages` notes to `notes`.
  - The reading walks the same tree with its own explicit stack, and reads at most `SCAN` positions of every list, as `graph_http_csharp` does.
- [x] **Step 4: Run the tests to see them pass**, plus `test_graph_syntax_csharp.py`. Expected: PASS.
- [x] **Step 5: Commit.** Message: "Read MVC convention routes, conventional actions and View calls from C#."

---

### Task 6: DI, mediator and EF Core wires

**Files:**
- Modify: `agentflow/graph_bind.py` (the tables)
- Create: `agentflow/graph_bind_csharp.py` (worker: the tree reading)
- Modify: `agentflow/graph_syntax_csharp.py` (`Walk.facts` calls it)
- Test: `agentflow/tests/test_graph_bind.py`, `agentflow/tests/test_graph_syntax_csharp.py`

**Interfaces:**
- Consumes: Task 2's `Wire`, and Task 5's attribute helpers.
- Produces:

```python
# graph_bind: one table per row kind. Task 1's Java check confirmed the kinds.
REGISTER = {"csharp": frozenset({"AddScoped", "AddTransient", "AddSingleton", "TryAddScoped",
                                 "TryAddTransient", "TryAddSingleton", "AddHttpClient"})}
HANDLER_BASES = {"csharp": {"IRequestHandler": "Handle", "INotificationHandler": "Handle",
                            "IStreamRequestHandler": "Handle"}}
ENTITY_CONTAINERS = {"csharp": frozenset({"DbContext", "IdentityDbContext"})}
ENTITY_SETS = {"csharp": frozenset({"DbSet"})}       # also the store_receiver row: a call on a DbSet<T> stores T
# graph_bind_csharp
def read(walk, root) -> tuple[list[Wire], dict[str, int]]   # wires, and skipped counts (wires_skipped)
```

- The rules:
  - **`register`:** `<x>.AddScoped<I, T>()`, and `<x>.AddScoped(typeof(I), typeof(T))`, for a method name in `REGISTER["csharp"]`. It gives `Wire("register", I, T, line)`. A one-type form (`AddScoped<T>()`) gives none.
  - **`handles`:** a class whose base list names a key of `HANDLER_BASES` with one or two generic arguments gives `Wire("handles", <first argument>, "<Class>.Handle", line)` when the class defines `Handle`, else `"<Class>"`.
  - **`entity`:** in a class whose base list names an `ENTITY_CONTAINERS` row, either bare or generic, a property or field typed `DbSet<T>` gives `Wire("entity", "<Class>.<Member>", T, line)`.
  - A name that fails `ident` is dropped and counted. At most `MAX_WIRES` wires are kept; more are cut with a note.

- [x] **Step 1: Write the failing tests:**
  - `test_tables_are_language_keyed` (`test_graph_bind.py`): every table's keys are languages in `graph_model.LANGUAGES`, and every name is an identifier.
  - `test_register_wires`: `services.AddScoped<IOrderService, OrderService>(); services.AddSingleton(typeof(IClock), typeof(SystemClock)); services.AddScoped<OrderService>(); services.AddScoped<Foo, Foo>();` gives these, in order, and nothing for the one-type form:
    - `("register", "IOrderService", "OrderService")`;
    - `("register", "IClock", "SystemClock")`;
    - `("register", "Foo", "Foo")`.

    The self-registration is kept here; the resolver drops it, in Task 9.
  - `test_handles_wires`: `class PlaceOrderHandler : IRequestHandler<PlaceOrder, OrderDto> { public Task<OrderDto> Handle(PlaceOrder r, CancellationToken c) {...} }` gives `("handles", "PlaceOrder", "PlaceOrderHandler.Handle")`. A class with no `Handle` gives `dst == "PlaceOrderHandler"`.
  - `test_entity_wires`: `class ShopDb : DbContext { public DbSet<Order> Orders { get; set; } public DbSet<Line> Lines => Set<Line>(); }` gives `("entity", "ShopDb.Orders", "Order")` and `("entity", "ShopDb.Lines", "Line")`. The same members in a class that does not derive an entity container give nothing.
  - `test_a_hostile_registration_file_is_bounded` (Hostile input): 10,000 registrations keep `MAX_WIRES` wires, add the cut note, and parse in under 3 s.
- [x] **Step 2: Run them to see them fail.** Expected: FAIL.
- [x] **Step 3: Implement it.**
  - `Walk.facts` concatenates the view wires (Task 5) and these, in that order, before the cut.
  - Reads are bounded by `SCAN`, as in Task 5.
  - Each table row has a one-line comment naming its library. The module docstring says why the gate is the library's names (the plan's Decision 4).
- [x] **Step 4: Run the tests to see them pass.** Expected: PASS.
- [x] **Step 5: Commit.** Message: "Read C# dependency injection, mediator handlers and EF Core entity sets as wires."

---

### Task 7: The Razor reader

**Files:**
- Create: `agentflow/graph_razor.py` (worker, stdlib + `graph_model` + `graph_http`)
- Modify: `agentflow/graph_select.py` (`.cshtml` and `.razor` are `razor`)
- Modify: `agentflow/graph_model.py` (`"razor"` in `LANGUAGES`, and `EXTRACTOR_VERSIONS["razor"] = "1"`)
- Modify: `agentflow/graph_worker.py` (offer `razor` in both modes)
- Test: `agentflow/tests/test_graph_razor.py` (new), `agentflow/tests/test_graph_select.py`, `agentflow/tests/test_graph_parse.py` (the handshake offers razor)

**Interfaces:**
- Produces:

```python
LINE_MAX = 2000          # longer lines are not read
PAGES_PER_FILE = 8       # = graph_http.PATHS_PER_DECL
def extract(path: str, data: bytes) -> Facts      # lang "razor"; never raises
def page_paths(path: str, written: str | None) -> list[str]  # a Razor Page's written paths, before code_template
```

- What it reads, each line on its own, with anchored patterns. It never reads markup, text or expressions:
  - **`@page`** with an optional `"template"`:
    - In a `.cshtml` under a `Pages` directory segment, it is `Route("http", "ANY", code_template(p), "", line, signature, "")` for each `p` of `page_paths`.
    - In a `.razor`, it is `Route("screen", "", code_template(t), "", line, "", "")`, and only for a literal template that starts with `/`.
    - A `.cshtml` `@page` outside a `Pages` directory, or a file name that starts with `_`, adds `routes_skipped`.
  - **`page_paths`:**
    - The path is the segments after the last `Pages`, with `.cshtml` dropped; an `Areas/<A>/` right before `Pages` puts `/<A>` in front.
    - `Index` gives both the folder path and the `/Index` path.
    - A written template that starts with `/` replaces the path; any other template is appended to it.
  - **`@model T`**, for a plain or dotted name, is `Ref(T, line, "", "type")`. A generic model is not read.
  - **`@inject T Name`** is `Bind(<component or "">, Name, T, (), "field", line)` and `Ref(T, line, "", "type")`.
  - **`@using A.B`** is `Import("A.B", "*", "", 0, line)`. **`@using X = A.B.C`** is `Import("A.B", "C", "X", 0, line)`. **`@namespace A.B`** is `package`.
  - **A tag helper.** For a line with `asp-action="A"`, `C` is the line's `asp-controller="C"` if there is one, else the folder above the view, read from a `Views/<C>/…` path. That gives `Ref("<C>Controller.<A>", line, "", "call")`. An `asp-page="/X/Y"` that starts with `/` is a `Call("ANY", call_template(["/X/Y"]), line, "client")`. Any other value is not read.
  - **A `.razor` component** is a `Def(<file stem>, "class", 1, lines, "", "", True)` when the stem is an identifier. A `.cshtml` file defines nothing.
  - A non-UTF-8 file gives `empty("razor", "UnicodeDecodeError")`. Records that fail a check are dropped and counted, as the walkers do, so `check_facts` always accepts the reply.

- [x] **Step 1: Write the failing tests** (no grammar needed):
  - `test_razor_page_routes`: `Pages/Orders/Edit.cshtml` with `@page "{id:int}"` gives `[("http", "ANY", "/Orders/Edit/:")]`. `Pages/Orders/Index.cshtml` with a bare `@page` gives `"/Orders"` and `"/Orders/Index"`. `Areas/Ops/Pages/Jobs.cshtml` gives `"/Ops/Jobs"`. `@page "/custom"` gives `"/custom"`.
  - `test_page_outside_pages_or_a_partial_is_skipped`: `Views/Home/Index.cshtml` with `@page` gives no route and the note `routes_skipped: 1`. `Pages/_Layout.cshtml` gives the same.
  - `test_blazor_screen`: `Components/Cart.razor` with `@page "/cart"` and `@inject ICartService Cart` gives:
    - `Route("screen", "", "/cart", ...)`;
    - `Def("Cart", "class", 1, ...)`;
    - `Bind("Cart", "Cart", "ICartService", (), "field", 2)`.
  - `test_model_using_namespace_and_tag_helpers`: `Views/Home/Index.cshtml` with `@using Shop.Web.Models`, `@model HomeModel`, `<form asp-controller="Home" asp-action="Save">`, `<a asp-action="Index">` and `<a asp-page="/Orders/Edit">` gives:
    - the import;
    - `Ref("HomeModel", ..., "type")`;
    - `Ref("HomeController.Save", ..., "call")`;
    - `Ref("HomeController.Index", ..., "call")`;
    - `Call("ANY", "/Orders/Edit", ...)`.
  - `test_markup_is_never_read`: `<p>@Model.Secret @("x" + y)</p>` and `@{ var token = "abc"; }` give no record beyond the file's own.
  - `test_hostile_razor_is_bounded` (Hostile input): a 5 MB file of one line, 100,000 `@page` lines, and a non-UTF-8 file each give a bounded result, accepted by `check_facts`, in under 2 s.
  - `test_razor_is_a_language`: `graph_select.language("a/b.cshtml") == "razor"` and the same for `.razor`. The stdlib worker's handshake offers `razor` at `"1"`.
- [x] **Step 2: Run them to see them fail.** Expected: FAIL.
- [x] **Step 3: Implement it.**
  - Each pattern is a compiled `re` with no nested quantifier.
  - Lines longer than `LINE_MAX` are skipped and counted.
  - Records are capped with the `graph_model` caps.
  - Update `graph_worker.py`'s docstring list of extractors, and `graph_select.py`'s language table.
- [x] **Step 4: Run the tests to see them pass**, plus `test_graph_select.py`, `test_graph_parse.py` and `test_graph_build.py`. Expected: PASS.
- [x] **Step 5: Commit.** Message: "Read Razor pages, views and Blazor components by line patterns."

---

### Task 8: The resolver: `TypeScope`, `handled_by`, `calls` and `inherits`

**Files:**
- Modify: `agentflow/graph_resolve.py`
- Test: `agentflow/tests/test_graph_resolve_k9.py` (new), `agentflow/tests/test_graph_resolve_jvm.py` (unchanged; it must still pass)

**Interfaces:**
- Consumes: Tasks 2 to 4 (facts), and `graph_bind.HOW_RANK`.
- Produces:

```python
HANDLER_WINDOW = 3          # Task 1's value
INHERIT_DEPTH = 4
class TypeScope:
    """The type names one Java, C# or Razor file can see, with every lookup charged to the file's budget."""
    def __init__(self, path: str, facts: Facts, index: Index, lookups: "_Lookups", lang: str | None = None) -> None
    def types(self, name: str) -> list[tuple[str, str]]   # (file, definition name) a dotted name as written means; [] past MAX_SAME_NAME
    imported: list[str]                                  # the files an import names or a namespace import reached
def enclosing_type(scope: str, own: Mapping[str, Def]) -> str   # the type owning a method scope; the scope itself for a type; ""
```

- **`TypeScope`** is `_namespace_reach`'s lookup order, unchanged and lifted into a class. `_namespace_reach` is rewritten on top of it, and its existing tests are the guard. `lang` overrides the key language; Task 11 passes `"csharp"` for `razor`.
- **`handled_by`**, for each `http` or `screen` route of the file (an `rpc` route has none):
  - **With `Route.handler`:**
    - an `inline_handler` name is the file's own definition;
    - a name whose head is upper-case is looked up through `TypeScope`;
    - a bare name is `<enclosing type of the innermost definition containing the route's line>.<name>`, else the file's own top-level definition of that name.
  - **Without one:** the innermost own method or function containing `route.line` (`exact`). Failing that, the first own method or function starting in `(route.line, route.line + HANDLER_WINDOW]` (`heuristic`).
  - The edge goes from the route node to the symbol.
- **`calls`**, for refs whose `how` is `call` or `construct`, in a `csharp` file. These are §2's cases:
  - `construct` gives each class `TypeScope.types(name)` returns.
  - **`this.m` or a bare `m`:** look up `<E>.m`, where `E = enclosing_type(scope)`. Look in the file's own definitions first. Then look in the other files that declare `E` (a `partial` type, through `type:` keys, at most `MAX_SAME_NAME` of them). Then look in `E`'s supertypes, breadth-first, at most `INHERIT_DEPTH` levels, never visiting a type twice. **`base.m`** starts at the supertypes.
  - **`x.m`, `this.x.m`, or `x.y.m` where `x` names a `Bind`:** take the binds whose `owner` is the scope or one of its dotted ancestors, innermost first, then the binds whose `owner` is `E`. The first owner that has `x` decides. Resolve the bind's `type` with `TypeScope`. Then look up `<T>.m` in `T`'s file, then in `T`'s supertypes, as above. Task 9 adds the `stores` cases.
  - **`T.m` with an upper-case `T`** (a static call): the target is the one today's references pass finds, when its name is exactly `T.m` and it is a method or function.
  - Anything else makes no edge.
  - A name more than `MAX_SAME_NAME` things can mean makes no edge.
  - A supertype is named in another file's scope (the plan's Decision 3).
  - C# never uses the name fallback (§2).
- **`inherits`:** each ref whose `how` is `inherit` gives an edge from its scope's symbol (the class) to each type `TypeScope.types(name)` returns.
- **The references pass:**
  - It skips a ref whose `how` is `call` and whose head is `this` or `base`, or a `Bind` visible from its scope. That spends no lookup and makes no `references` edge.
  - A `decorate` ref tries `<name>Attribute` before `<name>`.
  - Every other ref is resolved as today.
- **Confidence:** one target is `exact`, and each of several is `heuristic`. The `handled_by` window rule is `heuristic`. With `coarse`, every edge stays `heuristic`, and coarse facts carry no `how`, so they make none of the new kinds.
- Update the module docstring with a "Code edges (K9a)" paragraph, including the gap of the plan's Decision 3.

- [x] **Step 1: Write the failing tests**, table-driven, with `Idx` and hand-built `Facts`. These are the spec's resolver cases:
  - `test_calls_through_this_and_a_bare_name`: `Svc.Run` calling `this.Save` and `Save` gives `("calls", "Svc.cs#Svc.Run", "Svc.cs#Svc.Save", "exact")`, once.
  - `test_calls_through_a_typed_field_and_a_typed_parameter`: `Bind("Ctl", "_s", "IOrderService", (), "field", 3)` and `Bind("Ctl.Create", "cmd", "PlaceOrder", (), "param", 5)`, with refs `_s.Place` and `cmd.Validate` in another namespace's files imported by `using`, give `calls` edges to `IOrderService.Place` and `PlaceOrder.Validate`, `exact`.
  - `test_a_local_shadows_a_field` (Review Focus 2): a field `orders: OrderRepo` and a local `orders: OrderCache` in `Ctl.Get` make `orders.Get` call `OrderCache.Get` only.
  - `test_a_static_call_and_a_construct`: `Money.Of` gives `calls` to `Money.Of`. A `construct` ref `Receipt` gives `calls` to the class `Receipt`, and `references` to it as before.
  - `test_an_inherited_method`: `Svc : BaseSvc`, where only `BaseSvc` defines `Log`, so `this.Log` calls `BaseSvc.Log`. A three-type cycle `A : B`, `B : C`, `C : A` terminates with no edge for an undefined member.
  - `test_partial_type_members` (Review Focus 1): `Biller` is declared in two files. A `this.Audit()` call in one, with `Audit` defined only in the other, gives one `exact` edge. `Audit` defined in both other partial files gives two `heuristic` edges.
  - `test_ambiguous_and_unresolved_make_no_call`: a bind type declared by `MAX_SAME_NAME + 1` files gives no edge. An unresolved bind type gives no `calls` edge, and no `references` edge for `_s.Place`.
  - `test_inherits`: `class Svc : BaseSvc, IAudited` gives two `inherits` edges, `exact`.
  - `test_handled_by_rules`:
    - an attribute route on the method's first line gives `exact` to the method;
    - a route two lines above a method with no enclosing definition gives `heuristic`;
    - a route with `handler="$handler_3"` gives `exact` to that definition;
    - `handler="OrderEndpoints.Create"` resolves through `TypeScope`;
    - a bare `handler="Remove"` inside `static class Api` gives `Api.Remove`;
    - a bare `handler="Local"` that no definition has (a top-level local function, Review Focus 5) gives none;
    - an `rpc` route gets none.
  - `test_references_are_unchanged`: for every file of `test_graph_resolve_jvm.py`'s C# set, the `references` and `imports` edges are the same as before. Assert it by running that module's expectations through the new code: import its `_cs` facts and compare against its asserted sets.
  - `test_receiver_calls_spend_no_reference_lookup`: with the counting index from `test_graph_resolve_jvm.py`, a file of 1,000 `_s.M{i}` refs on one bound field spends no more `providers` calls than one ref does.
  - `test_every_key_resolve_asks_is_wanted` (extend the JVM test to the K9 facts): every key `Index.providers` is asked while resolving these files is in `wanted(path, facts)` or covered by a wanted `ns:` key, except the keys asked while `TypeScope` resolves a supertype's name in its own file (Decision 3). The test names that exemption.
- [x] **Step 2: Run them to see them fail.** Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve_k9.py --import-mode=prepend -q`. Expected: FAIL.
- [x] **Step 3: Implement it.** First the `TypeScope` refactor: run `test_graph_resolve_jvm.py` and `test_graph_languages.py -k csharp` and see them pass before writing any new edge. Then add the edges.
- [x] **Step 4: Run the tests to see them pass**: the new file, `test_graph_resolve*.py` and `test_graph_languages.py`. Expected: PASS.
- [x] **Step 5: Commit.** Message: "Resolve C# handlers, calls and supertypes into handled_by, calls and inherits edges."

---

### Task 9: The resolver: `binds` and `stores`

**Files:**
- Modify: `agentflow/graph_resolve.py` (`provided`, `wanted`, and the edges)
- Test: `agentflow/tests/test_graph_resolve_k9.py`

**Interfaces:**
- Consumes: `TypeScope` and the bind lookup from Task 8, Task 6's tables, and `graph_bind.is_abstract_type`.
- Produces:
  - **Keys:**
    - a C# file provides `impl:csharp:<last segment>` for each ref whose `how` is `inherit`;
    - it wants `impl:csharp:<short name>` for each own type that `is_abstract_type`.
  - **Binds from wires:**
    - `register`: `binds` from each type of `TypeScope.types(src)` to each of `types(dst)`. One pair is `exact`, several are `heuristic`, and `src == dst` gives none.
    - `handles`: `binds` from each type of `types(src)` to the file's own `dst`, `exact`.
  - **Binds from implementations** (the plan's Decision 2): for each own abstract type `I`, collect the files that provide `impl:csharp:<short I>`, this file included. Keep each ref with `how` `inherit` whose last segment is `I`'s short name, when one of these holds:
    - its file's package equals `I`'s package;
    - its file imports `I`'s package;
    - its written name is `<I's package>.<I>`.

    At most `MAX_SAME_NAME` implementing classes make a `heuristic` `binds` edge from `I` to each; more make none.
  - **Stores**, both `heuristic`:
    - `x.m` where `x`'s `Bind.type` head is in `ENTITY_SETS` gives a `stores` edge from the scope to `types(args[0])`;
    - `x.Y.m` where `x`'s bind type `T` resolves to a file whose `entity` wire has `src == "<T>.Y"` gives a `stores` edge to that wire's `dst`, resolved in `T`'s file's scope (Decision 3).

- [x] **Step 1: Write the failing tests:**
  - `test_registration_binds`: `Program.cs` with `Wire("register", "IOrderService", "OrderService", 4)` and usings of both namespaces gives `("binds", "IOrderService.cs#IOrderService", "OrderService.cs#OrderService", "exact")`. A self-registration gives none.
  - `test_mediator_binds`: `Wire("handles", "PlaceOrder", "PlaceOrderHandler.Handle", 3)` gives `binds` from `PlaceOrder` to `PlaceOrderHandler.Handle`, `exact`.
  - `test_implementations_bind_heuristically` (Success criterion 4):
    - one implementer of `IClock` (`interface` signature) gives one `heuristic` `binds` edge;
    - two give two;
    - `MAX_SAME_NAME + 1` give none;
    - a same-named `IClock` in an unrelated namespace that the implementer neither imports nor shares gives none;
    - a non-abstract base class with one subclass gives none.
  - `test_registration_and_implementation_sit_side_by_side`: a registered `IOrderService` with one implementation has an `exact` edge (origin `Program.cs`) and a `heuristic` edge (origin `IOrderService.cs`) to the same target.
  - `test_stores_through_a_db_context_and_a_db_set`: `OrderService.Place` with `Bind(..., "_db", "ShopDb", ...)` and ref `_db.Orders.Add`, where `ShopDb.cs` has `Wire("entity", "ShopDb.Orders", "Order", 5)`, gives `("stores", "...#OrderService.Place", "Order.cs#Order", "heuristic")`. A `Bind` typed `DbSet` with `args=("Order",)` and ref `_set.Add` gives the same edge.
  - `test_hostile_wiring` (Hostile input): a binding cycle (`I → T` and `T → I` registered), 500 implementers of one interface, and a registration naming itself each give a bounded edge set and no exception, within `MAX_LOOKUPS`.
  - `test_impl_keys_are_wanted_and_provided`: the `provided` and `wanted` sets above, and a change to an implementer's base list re-resolves the interface's file (`Idx` with the keys).
- [x] **Step 2: Run them to see them fail.** Expected: FAIL.
- [x] **Step 3: Implement it.**
- [x] **Step 4: Run the tests to see them pass.** Expected: PASS.
- [x] **Step 5: Commit.** Message: "Resolve C# registrations, mediator handlers, implementations and entity sets into binds and stores edges."

---

### Task 10: Convention routes in the store

**Files:**
- Modify: `agentflow/graph_resolve.py` (`convention_routes`, `derived_keys`, `_route_table`, and the nodes and edges)
- Modify: `agentflow/graph_build.py` (`_resolve`: the derived keys and one more wave)
- Test: `agentflow/tests/test_graph_resolve_k9.py`, `agentflow/tests/test_graph_build.py`

**Interfaces:**
- Consumes: Task 5's `expand_convention` and the `Action` and `Convention` facts.
- Produces:

```python
CONVENTION_FILES_MAX = 8
def convention_routes(path: str, facts: Facts, index: Index) -> list[tuple[Route, str]]
    # (route, the action's definition name), for each Action of `facts` and each Convention of the files that provide
    # conv:csharp (at most CONVENTION_FILES_MAX, sorted; past it, none). Routes are Route("http", action.method,
    # code_template(p), "", action.line, signature(method, p), "") for p in expand_convention(...); deduplicated.
def derived_keys(path: str, facts: Facts, index: Index) -> frozenset[str]
    # the http: and httpseg: keys of convention_routes
```

- **Keys:** a C# file provides `conv:csharp` when it has conventions, and wants `conv:csharp` when it has actions.
- `resolve` gives each convention route a `route` node in the controller's file, a `contains` edge, and an `exact` `handled_by` edge to the action.
- `_route_table` takes `(path, facts, index)` and adds the convention routes, so a call in the same repository matches them.
- **The build** (`graph_build._resolve`):
  - After a path is resolved, its stored keys become `provided(path, facts) | derived_keys(...)`.
  - The keys that differ from what the path provided before this build are collected.
  - After the loop, the paths that want any of them and were not resolved in this build are resolved once more. That is one wave, and a path in it never adds a further wave. The module docstring's step 4 says so.

- [x] **Step 1: Write the failing tests:**
  - `test_convention_routes`: a `HomeController.cs` with `Action("HomeController", "Index", "GET", "", 5)` and a `Program.cs` with `Convention(DEFAULT_TEMPLATE, "", 3)` give route nodes `http:GET:/`, `http:GET:/Home`, `http:GET:/Home/Index` and `http:GET:/Home/Index/:`, each `handled_by` to `HomeController.Index`, `exact`.
  - `test_a_call_matches_a_convention_route`: a third file with `Call("GET", "/Home/Index", 2, "client")` gets K3c's `references` edge to `http:GET:/Home/Index`.
  - `test_too_many_convention_files_give_none`: `CONVENTION_FILES_MAX + 1` providers of `conv:csharp` give no convention route.
  - `test_a_template_change_reaches_the_calls` (`test_graph_build.py`, `need_grammars`): commit a repository with `Program.cs`, `HomeController.cs` and a caller of `/Home/Index`. Change the template to `"site/{controller}/{action}"` in a second commit. Then:
    - the controller and the caller are both re-resolved;
    - the caller's route edge now points at nothing, because the new route is `/site/Home/Index`;
    - `graph_store.providers(conn, "http:GET:/site/Home/Index")` lists the controller.
  - `test_the_offer_carries_convention_routes`: `graph_store.offer` of that store includes `http:GET:/site/Home/Index`.
- [x] **Step 2: Run them to see them fail.** Expected: FAIL.
- [x] **Step 3: Implement it.**
- [x] **Step 4: Run the tests to see them pass**, plus `test_graph_build.py`, `test_graph_links.py` and `test_graph_impact.py`. Expected: PASS.
- [x] **Step 5: Commit.** Message: "Store MVC convention routes with their handlers and re-resolve the calls they touch."

---

### Task 11: Razor resolution and `renders`

**Files:**
- Modify: `agentflow/graph_resolve.py`
- Test: `agentflow/tests/test_graph_resolve_k9.py`

**Interfaces:**
- Consumes: Task 5's `view_paths` and `controller_paths`, Task 7's razor facts, Task 8's `TypeScope(lang="csharp")`, and the C# view wires.
- Produces:
  - **A `razor` file's scope:** its own imports and package, plus the `@using` imports of every ancestor directory's `_ViewImports.cshtml` (for `.cshtml`) or `_Imports.razor` (for `.razor`), nearest last. They are read through `index.facts`.
  - **What a `razor` file wants:**
    - the `path:` keys of those ancestor files;
    - its sibling `<path>.cs`;
    - its tag helpers' `controller_paths`;
    - the `ns:csharp:<module>` key of each own `@using`.

    It provides only its `path:` and route keys.
  - **Edges from a `razor` file**, every one `heuristic` per the global constraint:
    - **`@model` and `@inject`:** `references` from the file node to `TypeScope.types(name)`.
    - **Razor Page:** its route is `handled_by` each definition of the sibling `<path>.cs` named `<Model>.On<Get|Post|Put|Delete|Patch>…`, where `<Model>` is the `@model` name's last segment. The model class gets a `renders` edge to the page's file node.
    - **Blazor screen:** its route is `handled_by` the component's own definition.
    - **Tag helper:** a `call` ref `C.A` gives `calls` from the file node to `C.A` in the first `controller_paths` file that has a provider and defines it.
  - **C# view wires:** `Wire("view", action, name)` gives `renders` from the action to the file node of the first `view_paths(path, <controller less Controller>, <the action's area>, name or <action>)` with a provider, `exact`. A C# file wants those `path:` keys.

- [x] **Step 1: Write the failing tests:**
  - `test_mvc_action_renders_its_view`:
    - `HomeController.Index` with `View()`, plus a listed `Views/Home/Index.cshtml`, gives `("renders", "...#HomeController.Index", "file:Views/Home/Index.cshtml#", "exact")`;
    - `View("Saved")` with only `Views/Shared/Saved.cshtml` listed renders the shared view;
    - with no view file there is no edge.
  - `test_razor_page_handlers_and_render`: `Pages/Orders/Edit.cshtml` (route `http:ANY:/Orders/Edit/:`, `@model EditModel`) and `Pages/Orders/Edit.cshtml.cs` (`EditModel`, `EditModel.OnGet`, `EditModel.OnPostAsync` and `EditModel.Helper`) give:
    - `handled_by` to `OnGet` and to `OnPostAsync`, but not to `Helper`;
    - `renders` from `EditModel` to the `.cshtml`.

    All three are `heuristic`.
  - `test_view_imports_resolve_the_model`: `Views/Home/Index.cshtml`'s `@model HomeModel` resolves through `Views/_ViewImports.cshtml`'s `@using Shop.Web.Models` to `Models/HomeModel.cs#HomeModel` (`references`, `heuristic`). Without the view imports file there is no edge.
  - `test_tag_helper_calls_the_action`: `Ref("HomeController.Save", 4, "", "call")` in `Views/Home/Index.cshtml` gives `calls` to `Controllers/HomeController.cs#HomeController.Save`, `heuristic`.
  - `test_blazor_screen_is_handled_by_its_component`: `screen:/cart` is `handled_by` `Components/Cart.razor#Cart`.
  - `test_screen_keys_never_match_calls`: a `Call("GET", "/cart", ...)` gets no edge to `screen:/cart`.
  - `test_razor_keys_are_wanted`: the wanted keys above. A change to `_ViewImports.cshtml` re-resolves the views under it (`Idx`).
- [x] **Step 2: Run them to see them fail.** Expected: FAIL.
- [x] **Step 3: Implement it.**
- [x] **Step 4: Run the tests to see them pass.** Expected: PASS.
- [x] **Step 5: Commit.** Message: "Resolve Razor pages, views and components, and the views MVC actions render."

---

### Task 12: The C# fixtures, their expected edges, and the precision and recall floors

**Files:**
- Create: `agentflow/tests/fixtures/graph/k9-csharp/` (invented names, at most 25 files):
  - `Shop.Api/Program.cs`:
    - `AddScoped<IOrderService, OrderService>()`;
    - a `/api` group with an inline `MapGet("/orders/{id}")` and `MapPost("/orders", OrderEndpoints.Create)`;
    - `MapControllerRoute` with the default template.
  - `Shop.Api/Controllers/OrdersController.cs`: an `[ApiController]` with an injected `IOrderService` and `IMediator`, and `_mediator.Send(new PlaceOrder(...))`.
  - `Shop.Api/Endpoints/OrderEndpoints.cs`.
  - `Shop.Core/Orders/`:
    - `IOrderService.cs`;
    - `OrderService.cs`, which derives a `Repo` base, calls the inherited `Log`, and uses `_db.Orders.Add`;
    - `Repo.cs`;
    - `PlaceOrder.cs`;
    - `PlaceOrderHandler.cs` (`IRequestHandler<PlaceOrder, OrderDto>`);
    - `OrderDto.cs`;
    - `Order.cs`;
    - `ShopDb.cs` (`DbSet<Order>`);
    - `IClock.cs` and `SystemClock.cs`, with one unregistered implementation.
  - `Shop.Web/`:
    - `Controllers/HomeController.cs`, with a conventional `Index` and a `[HttpPost] Save` that calls `View("Saved")`;
    - `Models/HomeModel.cs`;
    - `Views/_ViewImports.cshtml`;
    - `Views/Home/Index.cshtml`, with `@model` and a form with `asp-controller` and `asp-action`;
    - `Views/Shared/Saved.cshtml`;
    - `Pages/Orders/Edit.cshtml` and `Edit.cshtml.cs`;
    - `Components/Cart.razor`.
  - `Shop.Tests/OrderServiceTests.cs`.
- Create: `agentflow/tests/fixtures/graph/k9-csharp/expected_edges.yaml`. It is hand-written from the spec and this plan, never generated, with the K1b file's header style. Its sections:
  - `routes` (each key);
  - `handled_by`;
  - `calls`;
  - `inherits`;
  - `binds`;
  - `stores`;
  - `renders`.

  Each edge is `[src, dst, confidence]`.
- Create: `agentflow/tests/test_graph_k9_csharp.py`
- Modify: this plan's "Measurements" section (the floors)

**Interfaces:**
- Consumes: everything above, through the real build (`graph_build.build`, with grammars).
- Produces: `PRECISION_MIN: float` and `RECALL_MIN: float` in the test module (Success criterion 2).

- [x] **Step 1: Write the fixture, the expected file and the tests:**
  - `test_the_route_keys`: the built store's route nodes equal `routes`.
  - `test_inherits_binds_stores_renders_are_exact_sets`: for each of those four kinds, `(src, dst, confidence)` equals its section.
  - `test_handled_by_and_calls_precision_and_recall` (Success criterion 2):
    - precision is the share of found `exact` `calls` and `handled_by` edges that are in the expected set;
    - recall is the share of expected edges found, where a `heuristic` edge counts as found;
    - the test prints both, and the `heuristic` count separately;
    - it asserts `precision >= PRECISION_MIN` and `recall >= RECALL_MIN`.
  - `test_the_wiring_is_followed` (Success criterion 5, as edges): the `exact` and `heuristic` edges the fixture holds make a path `OrdersController.Create` →calls→ `IOrderService.Place` →(owner type `IOrderService`) binds→ `OrderService` → `OrderService.Place`. There is also a path `OrdersController.Create` →calls→ `PlaceOrder` →binds→ `PlaceOrderHandler.Handle`. The test checks each hop by edge lookup, never by a flow walk, which is K9b's.
  - `test_no_sibling_endpoint_leaks` (Success criterion 1, as edges): `Program.cs` holds two endpoints. These hold:
    - `http:POST:/api/orders` is `handled_by` `OrderEndpoints.Create` only;
    - `http:GET:/api/orders/:` is `handled_by` the inline `$handler_N` only;
    - every `calls` edge out of the lambda's body has `$handler_N` as its source, never the file or `OrderEndpoints.Create`.
  - `test_the_index_is_the_same_twice` (Success criterion 9, rows): two builds of the fixture into two state dirs give identical `edges` rows of the six kinds.
- [x] **Step 2: Run the test file once with `PRECISION_MIN = RECALL_MIN = 0.0`** and read the printed shares.
  - Shares at or above the spec's starting guesses (0.90 and 0.80): set the floors to the measured shares, rounded down to 0.05.
  - Shares below them: record the misses, edge by edge, in "Measurements". Fix the misses that are bugs in Tasks 3 to 11 in the owning module, with a test in that module's test file. Set the floors only after that.
- [x] **Step 3: Run it to see it pass.** Expected: PASS.
- [x] **Step 4: Commit.** Message: "Add the K9a C# fixture with its hand-written edges and the precision and recall floors."

---

### Task 13: Docs, the changelog, the version bump and the full suite

**Files:**
- Modify: `docs/agentflow-playbook.md` §18: a short "What the index reads from C# (K9a)" subsection. It covers:
  - the six edge kinds and when each is `exact`;
  - minimal APIs, conventions, Razor Pages and Blazor screens;
  - the adapters (DI, MediatR, EF Core);
  - the `razor` language;
  - what is not read: custom conventions, templates built in code, top-level local functions, generic `@model`, and markup.

  K9b adds "Following a flow".
- Modify: `ARCHITECTURES.md` §5: module-map rows for `graph_bind.py`, `graph_bind_csharp.py`, `graph_pages_csharp.py` and `graph_razor.py`.
- Modify: `CLAUDE.md`: a K9a paragraph after K8's, naming the records, the six kinds, the C# modules and the razor reader. It is one paragraph, in the existing style.
- Modify: `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` (`ENGINE_VERSION`)

- [x] **Step 1: Write the docs above.**
- [x] **Step 2: Add the changelog entries** under `## [Unreleased]`:
  - `Added`: "the knowledge graph ties C# routes to their handlers (attribute routes, minimal APIs, MVC convention routes, Razor Pages and Blazor `@page` screens) and records `calls`, `inherits`, `binds` (dependency injection, MediatR, implementations), `stores` (EF Core) and `renders` edges";
  - `Added`: "`.cshtml` and `.razor` files are indexed as the `razor` language";
  - `Changed`: "an MVC controller method with no route template no longer gets a route at `/`; it is reached through the repository's convention routes".
- [x] **Step 3: Bump the version** to the next minor past `main`'s. Check it with `git fetch && git show origin/main:agentflow/pack.py | grep ENGINE_VERSION`. Rename `## [Unreleased]` to `## [<version>] - <today>` and open a fresh one.
- [x] **Step 4: Verify everything.**
  - `test_packaging.py` and `test_portability.py` PASS.
  - `git diff --exit-code agentflow/tests/fixtures/explain/` shows no diff.
  - `bin/agentflow validate` prints `0 warnings`.
  - `uvx ruff@0.17.4 check .` prints `All checks passed!`.
  - The full suite, `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q`, PASSES.
  - On the measured C# repository from Task 1, `agentflow graph build` finishes. Record in "Measurements":
    - the share of routes with a `handled_by` edge;
    - the share of symbols with a `calls` edge;
    - the store size before and after.

    These are observed, not gating (Success criteria, "Observed on the two real indexes").
- [x] **Step 5: Commit.** Message: "Document the K9a C# facts and release <version>."

Then run the final whole-branch review with the `security-auditor` agent. Its focus:
- `graph_razor.py`'s patterns (backtracking, line and file caps, what reaches a record);
- every new name and template path through `check_facts`;
- that no reader reads an argument it should not (attribute values, non-literal paths);
- the bounds of `TypeScope` lookups, supertype walks and implementation scans under hostile repositories;
- that nothing machine-specific is stored.

## Not in K9a-cs

- TypeScript and JavaScript facts, screens and the name fallback: K9a-node, its own plan.
- `graph flow`, `graph card`, `--why`, the `edges(dst, kind)` index and the MCP tools: K9b. K9b also decides how declared and heuristic `binds` are shown together (the plan's Decision 2).
- Messages, gRPC clients and cross-repository continuation: K9d.
- The schema, client state and the `domain` view: K9e. Commands and jobs: K9f.
- Blazor child components in markup, and a generic `@model`. Spec §1 says markup is never read.

## Measurements

Task 1's record, taken on 2026-12-05 before any K9a-cs code. The scratch scripts (`graph_store.open_read` over each live store, and `git` over the repository) lived outside the repository and are not kept. Counts are exact; the shares are rounded to four places.

**The repositories.** `agentflow workspace list --json` holds 17 repositories, 6 of them `live` besides this one. Chosen:

- **C# web repository with controllers:** `Tiva.PGB.BFF` (56 `*Controller.cs` files, 305 `route` nodes). The index is at `964237aa`, which is `origin/master` (the base branch). `Tiva.PGB.IdentityServer` (94 `route` nodes) is the cross-check.
- **TypeScript backend:** none. No repository of the workspace has one: the `.ts`/`.tsx` files of `customers-support-agentic-ai` (`webadmin/`) and of `Tiva.PGB.Client` are frontends, and neither store holds a `route` node in a `.ts`, `.tsx` or `.js` file. The one non-C# evidence is `customers-support-agentic-ai`'s Python routes (232 `route` nodes: 220 in `.py` files and 12 from OpenAPI `.json`), which have the same shape as a decorated TypeScript handler (the route line above the handler). **Task 12's labelled sample must include a TypeScript backend** (K9a-node's plan owns it): this plan has no measurement for one.

**Step 2, the handler rule** (a route's line against the `symbol` nodes of its file; "member" means a symbol that is not a class, interface, record, struct or enum):

| Repository | Routes | A member contains the route line | + first member starting 1 / 2 / 3 / 5 lines below | None |
|---|---|---|---|---|
| `Tiva.PGB.BFF` | 305 | 304 (0.9967) | +0 / +0 / +0 / +0 (0.9967 each) | 1, its next member is 17 lines below |
| `Tiva.PGB.IdentityServer` | 94 | 92 (0.9787) | +0 / +0 / +0 / +0 (0.9787 each) | 2, their next members are 11 and 18 lines below |
| `customers-support-agentic-ai` (Python, decorated) | 232 | 67 (0.2888) | +135 / +135 / +138 / +145 (0.8707 / 0.8707 / 0.8836 / 0.9138) | 12 (the OpenAPI routes, which have no handler) |

- In C# the route line is the method's own line, so containment gives the whole share and a window adds nothing: the plateau starts at window 0, and 3 is on it. The only routes left over sit 11 to 18 lines from a member, where a window wide enough to take them would bind a neighbour.
- In the Python repository a decorated handler sits 1 line below its route for 135 of 220 routes; windows 3 and 5 add 3 and 7 more. That is a slow tail, not a plateau: a window of 5 or more would start to take other members' routes, which the C# data does not need.
- **`HANDLER_WINDOW = 3`** (unchanged). Task 8 keeps the `heuristic` fallback at `(route.line, route.line + 3]`.

**Step 3, routes no reader sees** (`git grep -cE` on the base branch's tree):

| Pattern | `Tiva.PGB.BFF` | `Tiva.APIGateway` | `Tiva.PGB.IdentityServer` | `customers-support-agentic-ai` | `Tiva.PGB.Client` |
|---|---|---|---|---|---|
| `\.Map(Get\|Post\|Put\|Delete\|Patch\|Methods\|Group)\(` in `*.cs` | 0 | 0 | 0 | not C# | not C# |
| `\b(app\|router\|fastify)\.(get\|post\|put\|delete\|patch\|use)\(` in `*.ts`, `*.js` | not run | not run | not run | 0 | 0 |

The BFF count ran on the indexed commit; the `Tiva.APIGateway` and `Tiva.PGB.IdentityServer` counts ran on each checkout's `HEAD`. No repository of the workspace uses minimal APIs or an Express-style router, so the share of routes no reader sees is 0 on this evidence, for the C# repositories and for the two with TypeScript. As a control, `\[Http(Get|Post|Put|Delete|Patch)` finds 309 lines in the BFF's 56 controller files against 305 `route` nodes. Four lines do not make a node (a duplicate key, a commented-out line or an attribute on a non-action); that difference was not traced.

**Step 4, calls through wiring** (the 56 `Tiva.PGB.BFF` controller files; comments removed; "member call" is every `.name(` or `.name<T>(`, 437 in all):

| Share | Calls | Of 437 |
|---|---|---|
| A call on a field or constructor parameter typed `I<Upper>…`, a mediator type excluded | 0 | 0.0000 |
| `.Send(` or `.Publish(` on a mediator-typed field declared in the same file | 0 | 0.0000 |
| `.Send(` or `.Publish(` on `Mediator`, the field the base class declares | 309 | 0.7071 |

- Every controller has `public XController(IMediator mediator) : base(mediator)` and no field of its own; `Mediator` is `protected IMediator Mediator;` in `CustomBaseApiController` (`Presentation/Controllers/CustomBaseApiController.cs:17`). 70.7% of the controllers' member calls are `Mediator.Send(`, and all of them reach the handler through the base class's field. **Task 8's `TypeScope` must therefore resolve a receiver that is an inherited field** (depth-bounded by `INHERIT_DEPTH`), and Task 11's fixtures need a controller whose mediator is inherited, not constructor-bound in the same file. A scope that reads only the file's own fields would resolve none of the 309.
- The BFF's controllers call no domain service directly: the `I<Upper>` share is for these files only. The handlers behind `Send` are a different set of files and were not measured.

**Task 12, the floors** (the spec's starting guesses were 0.90 precision and 0.80 recall; measured on 2026-12-05 by `test_graph_k9_csharp.py` with both floors at 0.0, on `fixtures/graph/k9-csharp`, 23 files, built with the real grammars):

| Share | Measured | Floor set | Definition |
|---|---|---|---|
| Precision | 1.000 | `PRECISION_MIN = 1.0` | the found `exact` `calls` and `handled_by` edges that are in the hand-written expected set as `exact` |
| Recall | 1.000 | `RECALL_MIN = 1.0` | the expected `calls` and `handled_by` edges found, a `heuristic` edge counting as found (4 heuristic edges: the Razor Page's two handlers, the Blazor screen's component and the tag helper's call) |

- Both shares are at or above the spec's guesses, so no miss is recorded and nothing in Tasks 3 to 11 was changed. The floors are the measured shares rounded down to 0.05, which on a fixture of 16 expected `calls` and 12 expected `handled_by` edges is the whole set: one missed or wrong edge fails the test. They are floors for this fixture only; a real repository's shares (the BFF's inherited-field mediator calls above) are not claimed by them, and the fixture's controller injects its mediator into a field of its own, as the task text says, because the inherited-field receiver is covered by Task 8's tests.
- The other four kinds (`inherits`, `binds`, `stores`, `renders`) are exact sets, not shares.

## Java check

Spec §4 asks that "C#'s adapter design must carry [Java] without a rewrite". Task 6's tables (`REGISTER`, `HANDLER_BASES`, `ENTITY_CONTAINERS`, `ENTITY_SETS`, whose second use is the `store_receiver` row) give three wire kinds: `register`, `handles` and `entity`. A name triggers a row; the reading of arguments, generic arguments and call chains is the per-language reader's (`graph_bind_csharp.read`, and in K9c a Java one). A family "fits" when a table row plus that reader covers it.

| Java family | Row kinds it needs | Fits the tables as Task 6 shapes them? | What is missing |
|---|---|---|---|
| Spring `@Service`, `@Component`, `@Repository` beans (and `@Bean` methods) | `register` | No row: the trigger is an annotation on a class (or a method's return type), not a call name | **K9c addition:** a `REGISTER_ANNOTATIONS` table (annotation name to the wire `Wire("register", <interface it implements>, <class>)`; for `@Bean`, the method's return type) |
| `@Autowired` and constructor injection | none | Yes: this is the consuming side, a typed field or constructor parameter, which the `TypeScope` already reads for C# | Nothing in `graph_bind`. The Java walker's scope reads `@Autowired` fields, constructor parameters and Lombok `final` fields; `@Qualifier` and `@Primary` pick among several implementations, which is the resolver's `MAX_SAME_NAME` fallback, not a table |
| Guice `bind(I).to(T)` | `register` | Yes: `REGISTER["java"] = frozenset({"bind"})`, and the `graph_bind_java` reader climbs the chain to `.to(`, as the C# reader reads `typeof(I), typeof(T)` | A reader, no table field. `bind(I.class).toInstance(...)` gives no wire (one type) |
| Spring Data `JpaRepository<T, ID>` | `store_receiver` (derived from the receiver type's base, not a generic argument of the receiver) | No row: C#'s `ENTITY_SETS` names a type whose own generic argument is the entity | **K9c addition:** a `STORE_BASES` table (base name to the index of the generic argument that is the entity: `JpaRepository`, `CrudRepository`, `ListCrudRepository`, `PagingAndSortingRepository` at 0), giving `Wire("entity", "<Interface>", T)`. The `entity` wire's `src` has no `.<Member>` part here; Task 9's consumer must accept that |
| JPA `@Entity` with an `EntityManager` | `entity_container` (none: there is no container class) and `store_receiver` (derived from a call argument, `em.persist(x)`, `em.find(X.class, id)`) | No row for either | **K9c addition:** an `ENTITY_ANNOTATIONS` table (`Entity`, `Table`, which gives `Wire("entity", "<Class>", "<Class>")`) and a `STORE_CALLS` table (receiver type to `{method: argument position}`, e.g. `EntityManager: {persist: 0, merge: 0, remove: 0, find: 0}`). C#'s own `Set<T>()` and `Add(entity)` forms would use the same table later |

**Verdict: the design carries Java without a rewrite.** Every family is either covered by an existing row plus a reader (Guice, `@Autowired`) or needs a new table (`REGISTER_ANNOTATIONS`, `STORE_BASES`, `ENTITY_ANNOTATIONS`, `STORE_CALLS`, all K9c additions). None needs a change to the fields of an existing row, and the three wire kinds (`register`, `handles`, `entity`) and the `Wire(kind, src, dst, line)` shape are enough for all five. Task 6's table shape stands as written. Out of the five families, Spring's `ApplicationListener<E>` fits `HANDLER_BASES` as it is (`{"ApplicationListener": "onApplicationEvent"}`), and `@EventListener` would be another annotation-triggered table.

## Task 13: the build on the measured repository

Not taken in the build step: `agentflow graph build` refuses inside a run (`AGENTFLOW_RUN` is set), and it would rewrite the user's live store of `Tiva.PGB.BFF`. The three observed figures (the share of routes with a `handled_by` edge, the share of symbols with a `calls` edge, the store size before and after) are not gating (Success criteria, "Observed on the two real indexes"); run `agentflow graph build` in `Tiva.PGB.BFF` after merging, note its first-build size against the pre-K9a store, and compare with the Step 2 and Step 4 shares above.
