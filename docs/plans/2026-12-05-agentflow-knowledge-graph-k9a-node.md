# Knowledge graph K9a-node: TypeScript and JavaScript facts, and call resolution for them — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The index records how TypeScript and JavaScript code runs:
- each Express, Fastify, Koa and NestJS route is tied to its handler;
- each Next.js, React Router, Angular and Vue screen is tied to its component;
- `this.repo.find()` and `svc.place()` resolve to the method they call (§2), and a plain-JavaScript call that cannot be typed falls back to a narrow, `heuristic` name match;
- NestJS providers, CQRS handlers and the TypeORM, Mongoose and Sequelize entities become `binds` and `stores` edges;
- a JSX element becomes a `renders` edge.

**Architecture:**
- K9a-cs's language-neutral model is reused unchanged: `Ref.how`, `Route.handler`, `Bind`, `Wire`, the `screen` route kind and the six edge kinds.
- In the worker, the JavaScript walker (`graph_syntax._Walk`) labels how each name is used and reads receiver calls, typed members and JSX elements. Three readers work over the same tree:
  - `graph_http_script.py` gains Express, Fastify and Koa routers;
  - a new `graph_screens.py` reads screens, the module the spec's Project structure names;
  - a new `graph_bind_script.py` reads NestJS, CQRS and ORM wires from tables in `graph_bind.py`.
- In the engine, `graph_resolve.py` gains a `ScriptScope`, the path-based analogue of K9a-cs's `TypeScope`. It drives §2's lookup order for TypeScript and JavaScript files, plus the name fallback (Decision 19) for plain JavaScript only.

**Tech Stack:** Python 3.12, stdlib plus `pyyaml`. tree-sitter (`tree-sitter-javascript==0.25.0`, `tree-sitter-typescript==0.23.2`, both already pinned) runs in the worker only. Tests use pytest.

**Spec:** `docs/agentflow-agentflow-knowledge-graph-k9-proposal.md` (Status: approved). Read these sections:
- §1 "The model (K9a)": the Express/Fastify/Koa paragraph, "Pages and screens" (client screens, `renders`) and the edge table;
- §2 "Resolving a call (K9a)", all of it;
- §4 "Run-time bindings and data access": its first three paragraphs;
- Testing strategy: "Synthetic fixtures only", "Flow tests compare edges", "Entry points without an API", "Facts are checked like any facts", "Resolver tests are table-driven" (the name-fallback sentence) and "Hostile input";
- Success criteria 1, 2, 4 and 5, as far as edges can show them before K9b;
- Decisions 1, 2, 4, 10, 12, 16, 19 and 23, and the planning decisions 28, 29 and 33 to 44.

**Depends on:** K9a-cs (`docs/plans/2026-12-05-agentflow-knowledge-graph-k9a-cs.md`), which must be merged first (Decision 23). This plan consumes K9a-cs's names exactly as its Interfaces blocks give them. If K9a-cs shipped a name differently, use the shipped name and note it in the task's commit message. K9a-node may ship before or after K9b.

Before Task 1, load `security-and-hardening`: the worker's readers parse untrusted bytes, and this plan adds two readers. The final review uses the `security-auditor` agent.

## Global Constraints

- The engine stays stdlib + `pyyaml>=6`. No new tree-sitter package: `graph_worker.py`'s header and `graph_worker.py.lock` do not change.
- No new file family. `.vue`, `.svelte` and `schema.prisma` stay unread (spec Boundaries, "Ask first").
- No project strings in the engine (`test_portability.py`). Fixture names are invented (`shop`, `Order…`). Library names (`express`, `@nestjs/cqrs`, `Repository`) are adapter-table rows, never a project's names.
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical: `git diff --exit-code agentflow/tests/fixtures/explain/`.
- **Additive edges (Decision 1).** A TypeScript or JavaScript `references` edge is made exactly when it is made today, with two exceptions:
  - a new `inherit` ref (`extends B`, `implements I`) also makes the `references` edge an imported base deserves (spec Decision 43);
  - a `render` ref and a receiver-call ref whose head is `this`, `super`, a `Bind` or an unknown name never make one.

  Existing TypeScript and JavaScript assertions in `test_graph_resolve.py` and `test_graph_syntax.py` keep every pair they have.
- **Names stay ASCII identifiers (Decision 11).** Every new name passes `graph_model.ident`. A name that fails is dropped and counted in the walker's `drops`, never stored.
- **Nothing is evaluated.** Paths, templates and names come only from string literals, template literals without substitutions, and identifiers. No other argument of a call or decorator is read. A `require`, `import()` or `lazy()` target is never followed by a reader.
- **Confidence (§1, last paragraph):**
  - An edge is `exact` only when tree-sitter read it and its target is the single symbol the name can mean.
  - These are `heuristic`: several targets (each one), the `handled_by` window rule, an implementation no registration names, every `stores` edge and every name-fallback edge.
- **Extractor versions:** `typescript`, `tsx` and `javascript` go `"3"` → `"4"`. No other language changes.
- **New constants:**
  - in the worker: `ROUTER_PREFIX_DEPTH = 4`, `SCREEN_DEPTH = 8` (nested route children followed) and `SCREENS_PER_FILE = 500`;
  - in `graph_resolve`: `NAME_FALLBACK_MAX = 3` (the spec's), `BARREL_DEPTH = 1`, and `NAME_STOPLIST` (Task 6).

  K9a-cs's `MAX_BINDS`, `MAX_WIRES`, `BIND_ARGS_MAX`, `HANDLER_WINDOW`, `INHERIT_DEPTH` and `MAX_SAME_NAME` apply unchanged.
- **The resolver's budget.** A TypeScript or JavaScript file's new lookups are charged to K9a-cs's `_Lookups` at `MAX_LOOKUPS`: a supertype's or barrel's own import lookups, fallback lookups and implementation scans. The file's own import lookups stay uncounted, as today.
- **Commits:** each message is one imperative sentence ending with the `Co-Authored-By` trailer from `project.commit_trailer`. Run `uvx ruff@0.17.4 check .` before every commit.
- **Test commands:** `uv run --no-project --with pyyaml --with pytest pytest <file> --import-mode=prepend -q`. Tests that need grammars use `test_graph_syntax.py`'s `exact` fixture pattern and skip without uv's cache.

## Decisions settled in the spec (Decisions 33 to 42)

These were left open by the approved spec, settled in grilling on 2026-12-05 and written into the spec as Decisions 33 to 42 (numbered here 1 to 10, in that order). No task amends the spec.

1. **The name fallback is for `javascript` files only** (`.js`, `.jsx`, `.mjs`, `.cjs`). It covers receiver calls of two segments or more, matched against `method` definitions in any TypeScript or JavaScript file through `method:js:<name>` keys. TypeScript and TSX never fall back, even on an untyped receiver: Decision 19 names plain JavaScript.
2. **JSX gives `renders` only.** A `render` ref makes no `references` edge, so K2's context pack and K3's impact groups are unchanged (Decision 1). TypeScript emits no `type` refs; its declared types travel as `Bind`s.
3. **Prisma has no `stores` edge in K9a-node.** Its models are not TypeScript symbols; K9e's schema reader gives them nodes. TypeORM, Mongoose and Sequelize get `stores` here.
4. **JavaScript adapter gates are imports.** A table name counts in a file only when an import of that file binds it from a module that `graph_bind.IMPORT_GATES` lists. Imports are explicit in JavaScript, unlike C#'s implicit usings (K9a-cs Decision 4).
5. **A router is a name the file itself makes or receives typed.** It is one of these:
   - a variable the same file initialises from the library's factory;
   - a parameter annotated with the library's instance type;
   - the first parameter of a function the same file passes to `fastify-plugin` or to a router's `register`.

   An untyped Fastify plugin parameter in a file that does neither is not read. Express's `<router>.route("/x").get(h).post(h2)` chains are read; Next.js route handlers are not.
6. **A decorator route is handled by the method it names.** A route with an empty `handler` whose `name` is an own method or function is `handled_by` it, `exact`, before the line rules. NestJS decorators sit above the method in the TypeScript grammar, and a stack of more than `HANDLER_WINDOW` decorators is common. This applies to TypeScript and JavaScript only, so K9a-cs's C# behaviour is untouched.
7. **Next.js page files:**
   - `app/**/page.{tsx,jsx,js}` needs no gate.
   - `pages/**` counts only when the file imports from `next` (or `next/…`) or exports `getServerSideProps`, `getStaticProps` or `getStaticPaths`, because a React Router app often has a `src/pages` folder.
   - `pages/api/**`, `_app`, `_document`, `_error`, `middleware` and an app `route.ts` give no screen.
   - `[x]`, `[...x]` and `[[...x]]` are written `:`. A `(group)` or `@slot` segment is dropped from the template, and a `_private` folder gives no screen.
8. **A lazily loaded screen has no `handled_by`.** This covers `loadComponent`, `() => import(...)` and `lazy(...)`. The screen node exists, and a reader never follows the import.
9. **JavaScript's typed fields come from constructors.** `this.x = new T(...)` in any method is a `field` bind of the class; `const x = new T(...)` is a `local` bind. Those, and TypeScript's annotations, are all the types §2 lets an untyped language use.
10. **One barrel hop.** A name imported from a file that re-exports it (`export { X } from "./x"`, `export * from "./x"`) is looked up in the re-exported file, at most `BARREL_DEPTH` hops. The re-exported file's imports are not the caller's wanted keys: this is K9a-cs's Decision 3 gap, documented the same way.

## Review Focus

1. **Arrow-function class fields.** `create = async (req, res) => { … }` in a class is how many Express controllers write handlers. It is a method definition `Class.create`, its body's refs are scoped to it, and `router.post("/o", ctrl.create)` is `handled_by` it. Tests in Tasks 1 and 5.
2. **Express's one-argument `app.get(name)`, and middleware chains.** `app.get("env")` is a settings read, not a route: a route needs a path and at least one handler. In `router.get("/x", auth, validate(schema), ctrl.get)` the handler is the last argument, and `validate`'s arguments are never read. Test in Task 2.
3. **Optional chaining, non-null and `await`.** `this.repo?.find()`, `this.repo!.find()` and `await this.svc.place()` read like `this.repo.find()`. Tests in Tasks 1 and 5.
4. **A parameter shadowing a field.** In `constructor(repo) { this.repo = new Repo(); repo.close(); }`, `this.repo.find()` uses the field bind and `repo.close()` uses the parameter (untyped, so it falls back in JavaScript and makes nothing in TypeScript). A bare name never reaches a field. Test in Task 5.
5. **Barrel files.** `import { OrderService } from "./orders"` reaching `orders/index.ts`'s `export * from "./order.service"` resolves the bind type, and so the call, to `order.service.ts#OrderService`. A barrel that re-exports itself, or two barrels that re-export each other, stop at `BARREL_DEPTH`. Test in Task 5.

---

### Task 1: The JavaScript walker: how a name is used, receiver calls, typed members and JSX

**Files:**
- Modify: `agentflow/graph_syntax.py` (`_Walk`, `extract`)
- Modify: `agentflow/graph_model.py` (`EXTRACTOR_VERSIONS`)
- Modify: `agentflow/graph_bind.py` (`is_abstract_type` for TypeScript)
- Test: `agentflow/tests/test_graph_syntax_node.py` (new, with the `exact` fixture pattern), `agentflow/tests/test_graph_syntax.py` (existing assertions updated only), `agentflow/tests/test_graph_bind.py`

**Interfaces:**
- Consumes (K9a-cs): `Ref.how`, `Bind`, `Base.note(parts, node, scope, how="")`, `graph_bind.merge_how` and `is_abstract_type`.
- Produces:

```python
# graph_syntax
GLOBAL_RECEIVERS = frozenset({"console", "JSON", "Math", "Object", "Array", "Promise", "Number", "String",
                              "Date", "Reflect", "Symbol", "process", "window", "document", "globalThis"})
class _Walk(Base):
    default_name: str          # the Def an `export default` names: a declaration's own name, an identifier's local Def, "default", or ""
    binds: list[Bind]
    def facts(self, root, path: str) -> Facts      # path is new: Task 3's screens read it
# graph_bind
def is_abstract_type(lang: str, signature: str) -> bool   # + typescript/tsx: `interface` or `abstract class`; javascript: False
```

- The rules this task adds:
  - **how:**
    - a call's function is `call`;
    - `new X(...)` is `construct`;
    - a decorator's name is `decorate`;
    - each name in `extends` and `implements` is `inherit` (a new ref, and today's refs keep their pairs);
    - a JSX element whose tag is an upper-case identifier or a member chain (`<Cart/>`, `<Ui.Card>`) is `render` (a new ref);
    - anything else stays `""`.
  - **Receiver calls:** an invoked chain whose head is `this` or `super` is a `call` ref, kept whatever `known` holds. So is one whose head is a `Bind` name visible from the scope. In `javascript` only, so is one whose head is any lower-case identifier not in `GLOBAL_RECEIVERS` (the fallback's input). `?.`, a trailing `!` and `await` are read through. A chain whose base is a call (`a().b()`) gives no receiver ref, as today.
  - **Arrow-function class fields** (Review Focus 1): a class field whose value is an arrow function or function expression is a `method` Def `Class.name`. Its body's refs are scoped to it.
  - **Binds:**
    - a TypeScript class field with a type annotation, and a constructor parameter property (`private readonly svc: OrderService`): `owner` = the class, `how="field"`;
    - in either language, `this.x = new T(...)` in a method: `owner` = the class, `how="field"`;
    - a parameter with a type annotation: `owner` = the method or function, `how="param"`;
    - `const x: T = …` or `const x = new T(...)`: `owner` = the enclosing definition, or `""` at top level, `how="local"`.

    `type` is a `type_identifier` or a dotted `nested_type_identifier`. A generic's head is the type and its plain-name arguments are `args` (at most `BIND_ARGS_MAX`). `T | null`, `T | undefined` and `T?` give `T`. Any other union, an array, tuple, function, object-literal, `any`, `unknown` or primitive type gives no `Bind`. No `return` binds.
  - `extract` passes `path` to `facts`. `Walk.facts` passes `binds` (cut to `MAX_BINDS` with `cut_rows`, drops in `self.drops["binds"]`).

- [x] **Step 1: Write the failing tests.**
  - In `test_graph_bind.py`, `test_is_abstract_type_for_typescript`:
    - `("typescript", "export interface IClock")` and `("tsx", "export abstract class Repo")` are true;
    - `("typescript", "export class InterfaceThing implements IFoo")` is false;
    - `("javascript", "class Repo")` is false.
  - In `test_graph_syntax_node.py`, with this TypeScript source:

    ```typescript
    import { Injectable } from "@nestjs/common";
    import { Repository } from "typeorm";
    import { Base, IAudited } from "./base";
    @Injectable() export class OrderService extends Base implements IAudited {
      private clock: IClock | null; private cache = new Map();
      constructor(private readonly repo: Repository<Order>, svc: Mailer, n: number) { super(); }
      async place(cmd: PlaceOrder) { const r = new Receipt(); r.print(); await this.repo?.save(cmd); this.repo!.find(); super.log(); this.audit(); }
      create = async (req: Request) => { this.place(req.body); };
      audit() {} }
    ```

    The tests:
    - `test_how_labels`: `(name, scope, how)` includes:
      - `("Base", "OrderService", "inherit")`;
      - `("IAudited", "OrderService", "inherit")`;
      - `("Injectable", "OrderService", "decorate")`;
      - `("Receipt", "OrderService.place", "construct")`.
    - `test_receiver_calls` (Review Focus 3): the `call` refs scoped to `OrderService.place` are exactly `{"r.print", "this.repo.save", "this.repo.find", "super.log", "this.audit"}`.
    - `test_arrow_field_is_a_method` (Review Focus 1): `OrderService.create` is a Def of kind `method`, and `("this.place", "OrderService.create", "call")` is a ref.
    - `test_binds`: `(owner, name, type, args, how)` are, in order:
      - `("OrderService", "clock", "IClock", (), "field")`;
      - `("OrderService", "repo", "Repository", ("Order",), "field")`;
      - `("OrderService.constructor", "svc", "Mailer", (), "param")`;
      - `("OrderService.place", "cmd", "PlaceOrder", (), "param")`;
      - `("OrderService.place", "r", "Receipt", (), "local")`;
      - `("OrderService.create", "req", "Request", (), "param")`.

      `n: number` and `cache = new Map()` without an annotation give none. `Map` is a construct but not a field bind, because a field bind needs `this.x = new` or an annotation.
  - With this JavaScript source:

    ```javascript
    const Repo = require("./repo");
    class Svc { constructor(repo) { this.repo = new Repo(); repo.close(); } run(x) { this.repo.find(); x.go(); console.log(x); } }
    ```

    - `test_javascript_constructor_binds` (Review Focus 4): the only `Bind` is `("Svc", "repo", "Repo", (), "field")`.
    - `test_javascript_keeps_untyped_receiver_calls`: the `call` refs include `"repo.close"` (scope `Svc.constructor`), `"this.repo.find"` and `"x.go"`. They include no `"console.log"`.
    - `test_typescript_drops_untyped_receiver_calls`: the same class as TypeScript gives no `"repo.close"` and no `"x.go"`.
  - With this TSX source, `test_jsx_renders`:

    ```tsx
    export default function OrdersPage() { return <Layout><Ui.Card/><div/><OrderList items={[]}/></Layout>; }
    ```

    - the `render` refs are `{"Layout", "Ui.Card", "OrderList"}`, scoped to `OrdersPage`;
    - there is no ref for `div`;
    - `default_name == "OrdersPage"`.
  - `test_default_name_forms`:
    - `export default class { }` gives `"default"`;
    - `const A = () => null; export default A;` gives `"A"`;
    - `export default connect(m)(A);` gives `""`.
  - `test_hostile_jsx_and_chains_are_bounded` (Hostile input) completes in under 2 s with no exception:
    - 5,000 nested `<A>` elements give facts or the `syntax_error` note;
    - a 10,000-link `this.a.b…` chain is dropped by the name check and counted.
  - Update `test_graph_syntax.py`:
    - the languages assertion for `typescript`, `tsx` and `javascript` is now `"4+…"`;
    - each refs assertion gains only the refs this task adds.
- [x] **Step 2: Run them to see them fail.** Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax_node.py agentflow/tests/test_graph_bind.py --import-mode=prepend -q`. Expected: FAIL.
- [x] **Step 3: Implement it.**
  - `chain` accepts a `this` or `super` base.
  - The reference stack's items become `(node, scope, how)`.
  - Inherit refs come from `class_heritage`; render refs from `jsx_opening_element` and `jsx_self_closing_element` names.
  - Bind collection hangs off `klass` (fields, constructor parameters), the method and function `add` paths (parameters), and `walk_references` (`variable_declarator` locals and `this.x = new` assignments, whose class is the scope's head).
  - Update the module docstring's JavaScript-rules paragraph.
- [x] **Step 4: Run the tests to see them pass**, plus `test_graph_syntax.py`, `test_graph_resolve.py` and `test_graph_build.py`. Expected: PASS.
- [x] **Step 5: Commit.** Message: "Label how TypeScript and JavaScript names are used and read receiver calls, typed members and JSX elements."

---

### Task 2: Express, Fastify and Koa routers

**Files:**
- Modify: `agentflow/graph_http_script.py`
- Modify: `agentflow/graph_syntax.py` (inline handler definitions)
- Test: `agentflow/tests/test_graph_syntax_node.py`

**Interfaces:**
- Consumes: K9a-cs's `Route.handler` and `graph_http.inline_handler(scope, line)`, and Task 1's walker.
- Produces:

```python
# graph_http_script
ROUTER_FACTORIES = {"express": ("default", "Router"), "@koa/router": ("default",), "koa-router": ("default",),
                    "fastify": ("default", "fastify", "Fastify")}       # module -> the imported names that make a router
ROUTER_TYPES = {"express": ("Router", "Express", "Application"), "fastify": ("FastifyInstance",),
                "@koa/router": ("default",), "koa-router": ("default",)}  # module -> the imported types that mark a parameter
PLUGIN_WRAPPERS = ("fastify-plugin",)                                  # a default import whose function argument's first parameter is a router
ROUTER_VERBS = {"get": "GET", "post": "POST", "put": "PUT", "delete": "DELETE", "patch": "PATCH",
                "head": "HEAD", "options": "OPTIONS", "all": "ANY"}
ROUTER_PREFIX_DEPTH = 4
def routers(walk, root, imports: Sequence[Import]) -> dict[str, tuple[str, ...]]   # receiver name -> its prefixes ("" = none); bounded by SCAN per list
def handler_argument(walk, call, routers: Mapping[str, tuple[str, ...]]) -> object | None   # the function node a route call registers inline, else None
```

- The rules:
  - **Receivers** (the plan's Decision 5):
    - `const app = express()` (and `express.Router()`, `Router()`, `new Router({...})`, `Fastify()`), each initialised from a `ROUTER_FACTORIES` name the file imports from that module;
    - a parameter whose type annotation is a `ROUTER_TYPES` name imported from that module;
    - the first parameter of a function passed to a `PLUGIN_WRAPPERS` default import, or to `<router>.register(fn, ...)`.

    A receiver assigned twice is counted (`routes_skipped`) and loses its prefix.
  - **Prefixes:**
    - `<router>.use("/p", <name>)`, where `<name>` is a receiver of the same file, gives `<name>` the prefix `join(<router's prefix>, "/p")`;
    - Koa's `new Router({ prefix: "/p" })` gives `/p`;
    - Fastify's `register(fn, { prefix: "/p" })` gives `fn`'s router `/p`.

    Prefixes compose at most `ROUTER_PREFIX_DEPTH` levels, so a cycle stops. A router mounted under several prefixes gets a route under each, cut at `ROUTES_PER_HANDLER`.
  - **Routes:** `<router>.<verb>(<path>, ...handlers)` with at least two arguments (Review Focus 2) is a route `http:<METHOD>:<join(prefix, path)>`, at the call's line. Express's `<router>.route(<path>)` followed by a chain of `.<verb>(...handlers)` calls is one route per verb at that path, each at its verb call's line, with at most `SCAN` links read. Fastify's `<router>.route({ method, url, handler })` is a route too, where `method` is a literal or an array of at most 8 literals.
  - **The handler** is the last argument, or a trailing options object's `handler` property:
    - an identifier or plain member chain is `Route.handler` and `Route.name`, as written (`ctrl.create`, `createOrder`);
    - an arrow function or function expression is `inline_handler(<enclosing scope>, <its line>)`;
    - anything else is `handler=""` and `name=""`.
  - A path that is not a literal is counted. The gate is the import: a file that imports none of the modules reads no router.
  - **Inline handler Defs:** in `walk_references`, a `call_expression` for which `handler_argument` returns a function node adds `Def(inline_handler(scope, line), "function", ...)` spanning the function. Its body is pushed with that scope, so its refs and binds belong to it.

- [x] **Step 1: Write the failing tests**, with this source:

  ```typescript
  import express, { Router } from "express";
  import * as ctrl from "./orders.controller";
  const app = express();
  const orders = Router();
  orders.get("/:id", auth, validate(schema), ctrl.show);
  orders.post("/", (req, res) => { res.json(place(req.body)); });
  app.use("/api/orders", orders);
  app.get("env");
  app.get("/health", health);
  ```

  - `test_express_routes` (Review Focus 2): `(method, path, handler, line)` are, in order:
    - `("GET", "/api/orders/:", "ctrl.show", 5)`;
    - `("POST", "/api/orders", "$handler_6", 6)`;
    - `("GET", "/health", "health", 9)`.

    `app.get("env")` gives no route.
  - `test_inline_handler_is_a_definition`:
    - `Def("$handler_6", "function", 6, 6, ...)` exists;
    - the ref `("place", "$handler_6", "call")` exists;
    - no ref inside the arrow function is scoped `""`.
  - `test_koa_prefix_and_fastify_forms`:
    - `import Router from "@koa/router"; const r = new Router({ prefix: "/v1" }); r.get("/items", list);` gives `GET /v1/items`, handler `list`;
    - `import Fastify from "fastify"; const f = Fastify(); f.route({ method: ["GET", "HEAD"], url: "/p", handler: show }); f.register(plugin, { prefix: "/x" }); async function plugin(app) { app.get("/y", { schema: s }, yHandler); }` gives `GET /p` and `HEAD /p` (handler `show`) and `GET /x/y` (handler `yHandler`).
  - `test_express_route_chains`: `app.route("/books").get(list).post((req, res) => {})` on line 3 gives `("GET", "/books", "list", 3)` and `("POST", "/books", "$handler_3", 3)`, and the inline handler is a Def.
  - `test_typed_parameter_and_plugin_receivers`:
    - `import { Router } from "express"; export function mount(r: Router) { r.delete("/z", del); }` gives `DELETE /z`;
    - `import fp from "fastify-plugin"; export default fp(async (f) => { f.get("/q", q); });` gives `GET /q`.
  - `test_no_router_without_the_import`: the Express source with its first line removed gives no route.
  - `test_router_hostile_input` (Hostile input), with no exception and in under 3 s:
    - `use` prefixes forming a cycle (`a.use("/a", b); b.use("/b", a);`) give routes with at most `ROUTER_PREFIX_DEPTH` prefix levels;
    - 10,000 `app.get("/x{i}", h)` calls keep `MAX_ROUTES` and note the cut;
    - a handler chain of 10,000 middleware arguments reads only `SCAN` positions.
  - Existing NestJS and `fetch` tests in `test_graph_syntax.py` pass unchanged. Their routes carry `handler == ""`.
- [x] **Step 2: Run them to see them fail.** Expected: FAIL.
- [x] **Step 3: Implement it.** `read` calls `routers` once and passes the map down. The walker calls `routers` once before `walk_references`. Update the module docstring's first paragraphs.
- [x] **Step 4: Run the tests to see them pass**, plus `test_graph_syntax.py`. Expected: PASS.
- [x] **Step 5: Commit.** Message: "Read Express, Fastify and Koa routes with their handlers and same-file prefixes."

---

### Task 3: Screens

**Files:**
- Create: `agentflow/graph_screens.py` (worker; stdlib, `graph_model` and `graph_http` only)
- Modify: `agentflow/graph_syntax.py` (`facts` calls it)
- Test: `agentflow/tests/test_graph_screens.py` (new; the pure part needs no grammar), `agentflow/tests/test_graph_syntax_node.py`

**Interfaces:**
- Consumes: K9a-cs's `Route("screen", "", path, name, line, "", "", handler)` and `route_key`, and Task 1's `default_name` and `facts(root, path)`.
- Produces:

```python
SCREEN_MODULES = {"react-router": "react", "react-router-dom": "react", "@angular/router": "angular", "vue-router": "vue"}
NEXT_DATA_EXPORTS = ("getServerSideProps", "getStaticProps", "getStaticPaths")
SCREEN_DEPTH = 8
SCREENS_PER_FILE = 500
def page_template(path: str) -> tuple[str, str] | None        # pure: ("app" | "pages", template) for a Next.js page file, else None
def read(walk, root, path: str, imports: Sequence[Import]) -> Found   # screen routes; dropped ones counted as routes_skipped
```

- The rules:
  - **Next.js** (the plan's Decision 7). `page_template` turns the segments after the first `app` or `pages` segment into a template:
    - `[x]`, `[...x]` and `[[...x]]` become `:`;
    - `(group)` and `@slot` are dropped;
    - `index` is dropped;
    - the file name `page` is dropped (app router).

    It gives None for `_private` folders, `pages/api/**`, `_app`, `_document`, `_error`, `middleware` and `route.*`. `read` makes one screen at line 1 whose `handler` is `walk.default_name`. A `pages` file also needs a `next` import or a `NEXT_DATA_EXPORTS` export.
  - **React Router** (files importing a `react` row):
    - `<Route path="…" element={<X/>}>`, or `Component={X}`, with nested `<Route>` children joined;
    - `createBrowserRouter([...])`, `createHashRouter` and `createMemoryRouter` arrays of `{ path, element | Component, children }`.
  - **Angular** (`angular` row): an array literal typed `Routes`, or passed to `RouterModule.forRoot` or `forChild`, of `{ path, component | loadComponent, children }`. A `redirectTo` entry gives none.
  - **Vue** (`vue` row): `createRouter({ routes: [...] })`, or an array bound to a `const routes` in the file, of `{ path, component, children }`.
  - **Paths:** literal only. Children join their parent with `graph_http.join`, at most `SCREEN_DEPTH` levels. The template is `code_template(path)`, so `:id` and `*` follow K3c's rule and a refused template is counted. An empty child path is its parent's.
  - **Handlers:** an element `<X/>` or an identifier `X` is the handler. A lazy form gives `handler=""` (the plan's Decision 8). A screen with `method != ""` is never made.
  - At most `SCREENS_PER_FILE`; more are cut with a note.

- [x] **Step 1: Write the failing tests.**
  - `test_page_template` (pure, table-driven; each pair is a path and what it gives):
    - `web/app/orders/[id]/page.tsx` → `("app", "/orders/:")`;
    - `app/(shop)/cart/page.jsx` → `("app", "/cart")`;
    - `src/app/page.tsx` → `("app", "/")`;
    - `app/@modal/x/page.tsx` → `("app", "/x")`;
    - `app/_lib/page.tsx` → None;
    - `pages/orders/[...slug].tsx` → `("pages", "/orders/:")`;
    - `pages/index.js` → `("pages", "/")`;
    - `pages/api/orders.ts` → None;
    - `pages/_app.tsx` → None;
    - `app/api/orders/route.ts` → None;
    - `src/components/page.tsx` → None.
  - `test_next_pages_need_a_gate`: `pages/about.tsx` with no `next` import and no data export gives no screen. With `export async function getStaticProps() {}`, it gives `screen:/about`, whose handler is the default export's name.
  - `test_react_router_elements_and_objects`:
    - `<Routes><Route path="/orders" element={<Orders/>}><Route path=":id" element={<Order/>}/></Route></Routes>` gives `[("/orders", "Orders"), ("/orders/:", "Order")]`;
    - `createBrowserRouter([{ path: "/", Component: Home, children: [{ path: "cart", element: <Cart/> }] }])` gives `[("/", "Home"), ("/cart", "Cart")]`.
  - `test_angular_and_vue_tables`:
    - `const routes: Routes = [{ path: "orders/:id", component: OrderComponent }, { path: "", redirectTo: "orders", pathMatch: "full" }, { path: "lazy", loadComponent: () => import("./l").then(m => m.L) }]` gives `[("/orders/:", "OrderComponent"), ("/lazy", "")]`;
    - Vue's `createRouter({ history, routes: [{ path: "/a", component: A }] })` gives `[("/a", "A")]`.
  - `test_a_screen_is_never_an_http_route`: every route `read` gives has `kind == "screen"` and `method == ""`.
  - `test_screens_need_their_import`: the React Router source with no `react-router-dom` import gives none.
  - `test_screen_hostile_input` (Hostile input), with no exception and in under 3 s:
    - children nested 1,000 deep stop at `SCREEN_DEPTH` and are counted;
    - 10,000 routes keep `SCREENS_PER_FILE`, with the cut note;
    - a `path` built with `+` or a `${}` substitution is counted, not read.
- [x] **Step 2: Run them to see them fail.** Expected: FAIL.
- [x] **Step 3: Implement it.** `Walk.facts` appends the screens to `http.routes` before `Found.notes()` cuts them. Bound every array, object and child list with `graph_http_script.SCAN`, as `graph_http_script` does.
- [x] **Step 4: Run the tests to see them pass.** Expected: PASS.
- [x] **Step 5: Commit.** Message: "Read Next.js, React Router, Angular and Vue screens with their components."

---

### Task 4: NestJS, CQRS and ORM wires

**Files:**
- Modify: `agentflow/graph_bind.py` (the JavaScript rows and `IMPORT_GATES`)
- Create: `agentflow/graph_bind_script.py` (worker: the tree reading)
- Modify: `agentflow/graph_syntax.py` (`facts` calls it)
- Test: `agentflow/tests/test_graph_bind.py`, `agentflow/tests/test_graph_syntax_node.py`

**Interfaces:**
- Consumes: K9a-cs's `Wire`, `REGISTER`, `HANDLER_BASES` and `ENTITY_SETS`.
- Produces:

```python
# graph_bind: JavaScript rows, keyed by each of JS_LANGS; every row is gated by IMPORT_GATES (the plan's Decision 4)
REGISTER_FIELDS = {"typescript": frozenset({"useClass", "useExisting"}), ...}               # a NestJS provider object's keys
HANDLER_BASES["typescript"] = {"ICommandHandler": "execute", "IQueryHandler": "execute", "IEventHandler": "handle"}
HANDLER_DECORATORS = {"typescript": {"CommandHandler": "execute", "QueryHandler": "execute", "EventsHandler": "handle"}, ...}
ENTITY_SETS["typescript"] = frozenset({"Repository", "Model"})        # TypeORM, Mongoose: a call on X<T> stores T
ENTITY_BASES = {"typescript": frozenset({"Model", "BaseEntity"}), ...}   # Sequelize, TypeORM active record
ENTITY_FACTORIES = {"typescript": frozenset({"model"}), ...}          # Mongoose
IMPORT_GATES = {"typescript": {"Module": ("@nestjs/common",), "CommandHandler": ("@nestjs/cqrs",), "QueryHandler": ("@nestjs/cqrs",),
                               "EventsHandler": ("@nestjs/cqrs",), "ICommandHandler": ("@nestjs/cqrs",), "IQueryHandler": ("@nestjs/cqrs",),
                               "IEventHandler": ("@nestjs/cqrs",), "Repository": ("typeorm",), "BaseEntity": ("typeorm",),
                               "Model": ("mongoose", "sequelize", "sequelize-typescript"), "model": ("mongoose",)}, ...}
def gated(lang: str, name: str, imports: Sequence[Import]) -> bool
    # csharp: True (K9a-cs Decision 4); JS_LANGS: an import binds `name` (as its alias) from a module IMPORT_GATES[lang][name] lists,
    # or `name` is reached as `<default or namespace import of that module>.<name>` (mongoose.model)
# graph_bind_script
def read(walk, root, imports: Sequence[Import]) -> tuple[list[Wire], dict[str, int]]   # wires, and wires_skipped counts
```

- The rules:
  - **`register`:** in a `@Module({ providers: [...] })` decorator, a provider object `{ provide: X, useClass: Y }` (or `useExisting`), with identifiers `X` and `Y`, gives `Wire("register", X, Y, line)`. A string or `Symbol` token is counted in `wires_skipped`. A bare class in `providers` gives none.
  - **`handles`:** a class with a `HANDLER_DECORATORS` decorator, or an `implements` naming a `HANDLER_BASES` row with one generic argument, gives `Wire("handles", <each decorator argument or the generic argument>, "<Class>.<method>", line)` when the class defines the row's method, else `"<Class>"`. A decorator with several arguments (`@EventsHandler(A, B)`) gives one wire per argument, at most 8. The decorator and the `implements` together give each `(src, dst)` once.
  - **`entity`** (the plan's Decision 3):
    - `class X extends <ENTITY_BASES row>` gives `Wire("entity", "X", "X", line)`;
    - `const X = model<T>("Name", schema)` or `mongoose.model(...)` gives `Wire("entity", "X", "T", line)`, or `"X"` with no type argument.

    A JavaScript entity wire's `src` never holds a dot. K9a-cs's C# `"<Class>.<Member>"` form stays C#'s only.
  - Every name is checked with `ident`, and `MAX_WIRES` is applied with a note, as in K9a-cs Task 6. Reads are bounded by `graph_http_script.SCAN`.

- [x] **Step 1: Write the failing tests:**
  - `test_tables_are_language_keyed`: K9a-cs's test passes with the new tables. Also, every key of every `IMPORT_GATES[lang]` appears in some table row of that language.
  - `test_gated`:
    - `Repository` imported from `typeorm` is gated;
    - `Repository` imported from `./repo` is not;
    - `import mongoose from "mongoose"` with `mongoose.model` is gated for `model`;
    - `gated("csharp", "DbSet", ())` is true.
  - `test_nest_register_wires`: `@Module({ providers: [OrderService, { provide: OrdersPort, useClass: OrderService }, { provide: "TOKEN", useClass: X }] })` gives exactly `[("register", "OrdersPort", "OrderService")]`, with `wires_skipped == 1`.
  - `test_cqrs_handles_wires`:
    - `@CommandHandler(PlaceOrder) export class PlaceOrderHandler implements ICommandHandler<PlaceOrder> { async execute(c: PlaceOrder) {} }` gives exactly `[("handles", "PlaceOrder", "PlaceOrderHandler.execute")]`;
    - `@EventsHandler(Placed, Paid) class H { handle(e) {} }` gives two wires to `"H.handle"`.
  - `test_entity_wires`:
    - `import { Model } from "sequelize"; class Order extends Model {}` gives `("entity", "Order", "Order")`;
    - `import { model } from "mongoose"; export const OrderModel = model<OrderDoc>("Order", s);` gives `("entity", "OrderModel", "OrderDoc")`;
    - `class Order extends Model {}` with `Model` imported from `./base` gives none.
  - `test_wires_need_their_import`: the CQRS source with no `@nestjs/cqrs` import gives none.
  - `test_hostile_wiring_file_is_bounded` (Hostile input): 10,000 provider objects keep `MAX_WIRES` with the cut note, in under 3 s.
- [x] **Step 2: Run them to see them fail.** Expected: FAIL.
- [x] **Step 3: Implement it.** `Walk.facts` passes `wires` to `Facts`. Each table row has a one-line comment naming its library. The module docstring says why the gate is the import (the plan's Decision 4).
- [x] **Step 4: Run the tests to see them pass.** Expected: PASS.
- [x] **Step 5: Commit.** Message: "Read NestJS providers, CQRS handlers and TypeORM, Mongoose and Sequelize entities as wires."

---

### Task 5: The resolver: `ScriptScope`, `calls`, `inherits`, `handled_by` and `renders`

**Files:**
- Modify: `agentflow/graph_resolve.py`
- Test: `agentflow/tests/test_graph_resolve_node.py` (new), `agentflow/tests/test_graph_resolve.py` (unchanged; it must still pass)

**Interfaces:**
- Consumes: Tasks 1 to 3 (facts), K9a-cs's `_Lookups`, `enclosing_type`, `HANDLER_WINDOW`, `INHERIT_DEPTH` and `MAX_SAME_NAME`.
- Produces:

```python
BARREL_DEPTH = 1
class ScriptScope:
    """The names one TypeScript or JavaScript file can see: its own definitions, its import bindings and one barrel
    hop (the plan's Decision 10), with every lookup past the file's own imports charged to the file's budget."""
    def __init__(self, path: str, facts: Facts, index: Index, lookups: "_Lookups", *, own_file: bool = True) -> None
    imported: list[str]                                          # the files an import names (the `imports` edges, unchanged)
    def symbols(self, name: str) -> list[tuple[str, str]]       # (file, definition name) a dotted name as written means; [] past MAX_SAME_NAME
def script_call_targets(scope: ScriptScope, ref: Ref, facts: Facts, own: Mapping[str, Def]) -> list[tuple[str, str]]
    # §2 for one call ref of a TypeScript or JavaScript file: [(file, definition name)], each a function, method or class
```

- **`ScriptScope`** is today's import loop in `resolve`, lifted into a class: `_plan`, `_provider` and `bound`. `resolve` uses it for the `imports` and `tests` edges, which must be byte-identical. `own_file=False` charges each provider lookup to `lookups`. Task 5's supertype and barrel files use that.
  - `symbols` reads `_reference_target` and adds the barrel hop. When the bound file has no definition named `name`, but has an `Import` with `name` equal to `name` (or `*`) and a `.`-relative module, the lookup goes through that file's own `ScriptScope(own_file=False)`, at most `BARREL_DEPTH` hops, never visiting a file twice.
- **`calls`**, for refs whose `how` is `call` or `construct`, in a JS_LANGS file. These are §2's cases, in order:
  - `construct X` gives each class `symbols(X)` returns.
  - **`this.m`:** look up `<E>.m`, where `E = enclosing_type(ref.scope, own)`. Look in the file's own definitions, then in `E`'s supertypes. **`super.m`** starts at the supertypes. Supertypes are breadth-first, at most `INHERIT_DEPTH` levels, never visiting a type twice. Each supertype is an `inherit` ref with scope `T`, resolved through `T`'s file's `ScriptScope` (K9a-cs's Decision 3 gap).
  - **`this.x.m`** where `x` is a `field` bind of `E`, and **`x.m`** where `x` is a `param` or `local` bind whose `owner` is the scope or a dotted ancestor of it (innermost first), or `""`. Resolve the bind's `type` with `symbols`, then look up `<T>.m` in `T`'s file, then in `T`'s supertypes. A bare name never reaches a `field` bind (Review Focus 4).
  - **`X.m`, `ns.f` or `f`**, where the head is an own definition or an import binding: the target `_reference_target` finds, when it is a method or function.
  - Anything else makes no edge here; Task 6's fallback may take it.
  - One target is `exact`, and each of several is `heuristic`.
- **`inherits`:** each `inherit` ref gives an edge from its scope's symbol to each class `symbols(name)` returns.
- **`handled_by`**, for each `http` or `screen` route of a JS_LANGS file:
  - **With `Route.handler`:** an `inline_handler` name is the file's own definition. Any other handler is resolved as the ref `Ref(handler, route.line, <innermost own definition containing route.line, else "">, "call")` through `script_call_targets`. A screen's component also accepts a class.
  - **Without one** (the plan's Decision 6): when `route.name` is an own method or function, it is the target, `exact`. Otherwise K9a-cs's innermost-definition rule (`exact`) and window rule (`heuristic`) apply.
  - An `rpc` route gets none.
- **`renders`:** each `render` ref gives an edge from its scope's symbol, or the file node at top level, to each function or class `symbols(name)` returns. One target is `exact`, several are `heuristic`, and none is no edge.
- **The references pass:** a `render` ref is skipped (the plan's Decision 2). Every other ref goes through `_reference_target` as today. An unknown head, `this` and `super` already find nothing there and spend no lookup.
- Update the module docstring with a "Code edges in TypeScript and JavaScript (K9a)" paragraph, including the barrel gap.

- [x] **Step 1: Write the failing tests**, table-driven, with `test_graph_resolve.py`'s `Idx` and hand-built `Facts`:
  - `test_calls_through_this_and_super`:
    - `OrderService.place` calling `this.audit` gives `("calls", "svc.ts#OrderService.place", "svc.ts#OrderService.audit", "exact")`;
    - `super.log` and `this.log`, where only `base.ts`'s `Base` (imported, `extends Base`) defines `log`, give an edge to `base.ts#Base.log`;
    - a cycle `A extends B`, `B extends A` across two files terminates with no edge.
  - `test_calls_through_typed_members`:
    - `Bind("OrderService", "repo", "OrderRepo", (), "field", 2)` with ref `this.repo.save` gives `calls` to `repo.ts#OrderRepo.save`;
    - `Bind("OrderService.place", "cmd", "PlaceOrder", (), "param", 4)` with `cmd.validate` gives `calls` to `PlaceOrder.validate`;
    - a JavaScript `Bind("Svc", "repo", "Repo", (), "field", 2)` from `this.repo = new Repo()` gives the same as TypeScript.
  - `test_a_bare_name_never_reaches_a_field` (Review Focus 4): with a field bind `repo: Repo` and no param or local named `repo`, the ref `repo.find` in TypeScript gives no `calls` edge.
  - `test_static_bare_and_construct`:
    - `Money.of` (imported class) gives `calls` to `money.ts#Money.of`;
    - a bare `place` imported from `./place` gives `calls` to `place.ts#place`;
    - `construct` `Receipt` gives `calls` to the class and `references` as before.
  - `test_barrel_hop` (Review Focus 5):
    - `import { OrderService } from "./orders"`, where `orders/index.ts` holds `Import("./order.service", "*", "", 0, 1)`, makes the bind type, and so `this.svc.place`, reach `orders/order.service.ts#OrderService.place`;
    - two barrels re-exporting each other give no edge and no exception.
  - `test_ambiguous_and_unresolved`:
    - a bind type that `MAX_SAME_NAME + 1` targets can mean gives no edge;
    - an unresolved bind type gives no `calls` and no `references` edge in TypeScript.
  - `test_inherits_and_renders`:
    - `class OrderService extends Base implements IAudited` gives two `inherits` edges, `exact`;
    - `OrdersPage` rendering `Layout` (imported) and `OrderList` (own) gives two `renders` edges, `exact`, and no new `references` edge.
  - `test_handled_by_rules`:
    - an Express route with `handler="ctrl.show"` and `import * as ctrl from "./orders.controller"` gives `exact` to `orders.controller.ts#show`;
    - `handler="$handler_6"` gives that own definition;
    - `handler="ordersController.create"`, with a top-level `local` bind `ordersController: OrdersController`, gives `OrdersController.create`, which may be an arrow-field method (Review Focus 1);
    - a NestJS route named `UsersController.list` with `handler=""`, four lines above the method, gives `exact` to it (the plan's Decision 6);
    - `screen:/orders` with `handler="Orders"` gives the imported component;
    - a screen with `handler=""` gives none.
  - `test_references_are_unchanged`: for every TypeScript and JavaScript case in `test_graph_resolve.py`, the `references`, `imports` and `tests` edges equal what that module asserts.
  - `test_every_key_resolve_asks_is_wanted`: every key `Index.providers` is asked while resolving these files is in `wanted(path, facts)`, except the keys asked through `own_file=False` scopes (the supertype and barrel gap). The test names that exemption.
- [x] **Step 2: Run them to see them fail.** Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve_node.py --import-mode=prepend -q`. Expected: FAIL.
- [x] **Step 3: Implement it.** First the `ScriptScope` refactor: run `test_graph_resolve.py` and see it pass before writing any new edge. Then add the edges.
- [x] **Step 4: Run the tests to see them pass**, plus `test_graph_resolve*.py` and `test_graph_build.py`. Expected: PASS.
- [x] **Step 5: Commit.** Message: "Resolve TypeScript and JavaScript calls, supertypes, handlers and JSX into calls, inherits, handled_by and renders edges."

---

### Task 6: The name fallback for plain JavaScript

**Files:**
- Modify: `agentflow/graph_resolve.py` (`provided`, `wanted`, and the fallback)
- Test: `agentflow/tests/test_graph_resolve_node.py`

**Interfaces:**
- Consumes: Task 5's `script_call_targets` and `_Lookups`.
- Produces:

```python
NAME_FALLBACK_MAX = 3
NAME_STOPLIST = frozenset({
    "get", "set", "has", "add", "delete", "remove", "clear", "then", "catch", "finally", "map", "filter", "reduce",
    "forEach", "find", "some", "every", "push", "pop", "shift", "unshift", "slice", "splice", "concat", "join",
    "split", "replace", "includes", "indexOf", "keys", "values", "entries", "toString", "valueOf", "send", "save",
    "update", "create", "emit", "on", "off", "once", "log", "error", "warn", "info", "debug", "next", "json", "end",
    "write", "read", "call", "apply", "bind", "init", "run", "start", "stop", "close", "open", "constructor"})
def fallback_name(ref: Ref) -> str | None   # the method name a javascript call ref falls back on: its last segment, when the ref
                                            # has 2+ segments, `how == "call"` and the name is not on the stoplist; else None
```

- **Keys:**
  - every JS_LANGS file provides `method:js:<m>` for each `method` definition `C.m` (one segment after the class, `m != "constructor"`);
  - a `javascript` file wants `method:js:<m>` for each `fallback_name(ref)` of its refs.
- **The fallback** (the plan's Decision 1), only in a `javascript` file, and only for a call ref that Task 5 left with no target:
  - ask `providers("method:js:<m>")` (charged one lookup);
  - more than `NAME_FALLBACK_MAX` providers make no edge;
  - otherwise count the `method` definitions named `*.m` across those files;
  - 1 to `NAME_FALLBACK_MAX` of them each get a `calls` edge, `heuristic`. More get none.
- A call that falls back still makes no `references` edge, as before.
- TypeScript, TSX, C#, Java and Go never call it (§2).

- [x] **Step 1: Write the failing tests** (the spec's Testing strategy sentence):
  - `test_fallback_unique_name`: `x.placeOrder` in `app.js`, with one `OrderService.placeOrder` in `svc.ts`, gives one `calls` edge, `heuristic`.
  - `test_fallback_three_way_fan_out`: three classes defining `charge` give three edges.
  - `test_fallback_past_the_cap_or_on_the_stoplist`: four classes defining `charge` give none, and `x.save` with one `Repo.save` gives none.
  - `test_typescript_never_falls_back`: the same `x.placeOrder` ref in `app.ts`, with or without a bind, gives no fallback edge.
  - `test_a_typed_call_does_not_fall_back`: in `app.js`, `this.repo.placeOrder`, where `this.repo = new OrderService()` resolves, gives one `exact` edge and no `heuristic` duplicate.
  - `test_fallback_keys`:
    - `provided` holds `method:js:placeOrder` for `svc.ts`;
    - `wanted` holds it for `app.js`, and not for `app.ts`;
    - adding a fourth `charge` method elsewhere re-resolves `app.js` through the key and removes its three edges (`Idx` with the keys).
  - `test_fallback_is_bounded` (Hostile input): 2,000 distinct `x.m{i}` refs, each matching one method, spend at most 2,000 lookups and stop at `MAX_LOOKUPS` when it is set lower in the test.
- [x] **Step 2: Run them to see them fail.** Expected: FAIL.
- [x] **Step 3: Implement it.**
- [x] **Step 4: Run the tests to see them pass.** Expected: PASS.
- [x] **Step 5: Commit.** Message: "Fall back to a narrow method-name match for untyped JavaScript calls."

---

### Task 7: The resolver: `binds` and `stores` for TypeScript and JavaScript

**Files:**
- Modify: `agentflow/graph_resolve.py` (`provided`, `wanted`, and the edges)
- Test: `agentflow/tests/test_graph_resolve_node.py`

**Interfaces:**
- Consumes: Task 4's wires and `graph_bind.gated`, Task 5's `ScriptScope.symbols` and bind lookup, and `graph_bind.is_abstract_type`.
- Produces:
  - **Keys:**
    - a JS_LANGS file provides `impl:js:<last segment>` for each `inherit` ref;
    - it wants `impl:js:<name>` for each own definition that `is_abstract_type`.
  - **Binds from wires:**
    - `register`: `binds` from each of `symbols(src)` to each of `symbols(dst)`. One pair is `exact`, several are `heuristic`, and `src == dst` gives none.
    - `handles`: `binds` from each of `symbols(src)` to the file's own `dst`, `exact`.
  - **Binds from implementations** (K9a-cs's Decision 2): for each own abstract type `I`, ask `providers("impl:js:<I>")` (charged). Keep the provider files' `inherit` refs whose last segment is `I`, when one of these holds:
    - the provider is this file;
    - the import binding the ref's head in the provider has a plan whose keys hold `path:<this file>`.

    This check is pure: no further lookup. At most `MAX_SAME_NAME` implementing classes make a `heuristic` `binds` edge from `I` to each; more make none.
  - **Stores**, all `heuristic`:
    - `this.x.m` or `x.m` where `x`'s bind type head is in `ENTITY_SETS[lang]` and `gated` in this file gives a `stores` edge from the scope to `symbols(args[0])`;
    - `X.m` where `symbols(X)` gives `(file, X)` and that file's facts hold `Wire("entity", X, dst)` gives a `stores` edge to `dst`, which is `X` itself when `dst == X`, else `dst` resolved in that file's `ScriptScope(own_file=False)`.

- [x] **Step 1: Write the failing tests:**
  - `test_nest_registration_binds`: `app.module.ts` with `Wire("register", "OrdersPort", "OrderService", 4)`, importing both, gives `("binds", "orders.port.ts#OrdersPort", "order.service.ts#OrderService", "exact")`.
  - `test_cqrs_binds`: `Wire("handles", "PlaceOrder", "PlaceOrderHandler.execute", 3)` gives `binds` from `place-order.ts#PlaceOrder` to `PlaceOrderHandler.execute`, `exact`.
  - `test_implementations_bind_heuristically` (Success criterion 4):
    - one class `implements IClock` (an `interface` signature), importing it, gives one `heuristic` edge;
    - two give two;
    - `MAX_SAME_NAME + 1` give none;
    - a class implementing a same-named `IClock` from another file gives none;
    - a JavaScript base class gives none.
  - `test_stores`:
    - `Bind("OrderService", "repo", "Repository", ("Order",), "field", 3)`, with `Repository` imported from `typeorm` and ref `this.repo.save`, gives `("stores", "…#OrderService.place", "order.entity.ts#Order", "heuristic")`;
    - the same `Repository` imported from `./repo` gives none;
    - `OrderModel.find`, where `order.model.ts` holds `Wire("entity", "OrderModel", "OrderDoc", 5)`, gives a `stores` edge to `OrderDoc` resolved in `order.model.ts`;
    - a Sequelize `Order.findAll` gives one to `Order`.
  - `test_hostile_wiring` (Hostile input): a registration cycle, a self-registration and 500 implementers of one interface each give a bounded edge set and no exception, within `MAX_LOOKUPS`.
  - `test_impl_keys_are_wanted_and_provided`: the key sets above, and a change to an implementer's `implements` list re-resolves the interface's file.
- [x] **Step 2: Run them to see them fail.** Expected: FAIL.
- [x] **Step 3: Implement it.**
- [x] **Step 4: Run the tests to see them pass.** Expected: PASS.
- [x] **Step 5: Commit.** Message: "Resolve NestJS registrations, CQRS handlers, implementations and ORM entities into binds and stores edges."

---

### Task 8: The Node fixtures, their expected edges, and the precision and recall floors

**Files:**
- Create: `agentflow/tests/fixtures/graph/k9-node/` (invented names, at most 30 files):
  - `api/src/` (NestJS, TypeScript):
    - `app.module.ts` (`{ provide: OrdersPort, useClass: OrderService }`, `TypeOrmModule`);
    - `orders/orders.controller.ts` (`@Controller("orders")`, a `@Get(":id")` with four stacked decorators, a `@Post()` that calls `this.commandBus.execute(new PlaceOrder(...))`, and an injected `OrdersPort`);
    - `orders/orders.port.ts` (an abstract class);
    - `orders/order.service.ts` (extends `BaseService`, calls the inherited `log`, uses `this.repo.save`);
    - `orders/base.service.ts`;
    - `orders/index.ts` (a barrel);
    - `orders/place-order.ts`;
    - `orders/place-order.handler.ts` (`@CommandHandler`);
    - `orders/order.entity.ts`;
    - `clock/clock.ts` (an `interface`) and `clock/system-clock.ts`, one implementation with no registration.
  - `legacy/` (plain JavaScript):
    - `server.js` (Express, `app.use("/api/carts", carts)`, an inline handler);
    - `carts.routes.js` (a router whose handlers are `ctrl.add` and an arrow-field method of a class instance);
    - `carts.controller.js`, whose untyped `svc.addItem(...)` falls back;
    - `cart.service.js`;
    - `cart.model.js` (Mongoose `model`);
    - `koa.js` (`@koa/router` with a prefix).
  - `web/` (Next.js and React):
    - `app/orders/[id]/page.tsx`, which renders `OrderView`;
    - `app/(shop)/cart/page.tsx`;
    - `pages/about.tsx` (`getStaticProps`);
    - `components/OrderView.tsx`;
    - `spa/routes.tsx` (React Router `createBrowserRouter` with a child);
    - `ng/app.routes.ts` (Angular, one lazy entry);
    - `vue/router.ts`.
  - `api/test/orders.controller.spec.ts`.
- Create: `agentflow/tests/fixtures/graph/k9-node/expected_edges.yaml`. It is hand-written from the spec and this plan, never generated, in K9a-cs's format. Its sections are `routes` (each key, `http:` and `screen:`), `handled_by`, `calls`, `inherits`, `binds`, `stores` and `renders`, each edge `[src, dst, confidence]`.
- Create: `agentflow/tests/test_graph_k9_node.py`
- Modify: this plan, appending a "Measurements" section (the floors and any misses)

**Interfaces:**
- Consumes: everything above, through the real build (`graph_build.build`, with grammars).
- Produces: `PRECISION_MIN: float` and `RECALL_MIN: float` in the test module (Success criterion 2, "K9a-node's plan sets its own").

- [x] **Step 1: Write the fixture, the expected file and the tests:**
  - `test_the_route_keys`: the built store's route nodes equal `routes`. No `screen:` key is ever matched by a call: no `references` edge from a call lands on a `screen` route node.
  - `test_inherits_binds_stores_renders_are_exact_sets`: for each of those four kinds, `(src, dst, confidence)` equals its section.
  - `test_handled_by_and_calls_precision_and_recall`: K9a-cs Task 12's measure. It prints precision, recall and the `heuristic` count, then the fallback edges' count separately, and asserts both floors.
  - `test_the_wiring_is_followed` (Success criterion 5, as edges): the edges make these paths, each hop checked by edge lookup and never by a flow walk:
    - `OrdersController.show` →calls→ `OrdersPort.find` →(owner type) binds→ `OrderService` → `OrderService.find`;
    - `OrdersController.create` →calls→ `PlaceOrder` →binds→ `PlaceOrderHandler.execute`;
    - `OrderService.place` →stores→ `Order`.
  - `test_no_sibling_endpoint_leaks` (Success criterion 1, as edges): `legacy/server.js` holds an inline handler and a router mount. The inline route is `handled_by` its `$handler_N` only, and every `calls` edge out of that body has `$handler_N` as its source.
  - `test_the_fallback_is_marked`: `CartsController.add`'s `svc.addItem` gives exactly one `calls` edge, `heuristic`, to `CartService.addItem`. No `exact` edge in `legacy/` comes from the fallback.
  - `test_screens_reach_their_components`:
    - `screen:/orders/:` is `handled_by` the page's default export, which `renders` `OrderView`;
    - Angular's lazy screen has no `handled_by`.
  - `test_the_index_is_the_same_twice` (Success criterion 9, rows): two builds give identical `edges` rows of the six kinds.
- [x] **Step 2: Run the test file once with `PRECISION_MIN = RECALL_MIN = 0.0`** and read the printed shares. The rule is K9a-cs Task 12's:
  - shares at or above 0.90 and 0.80: set the floors to the measured shares, rounded down to 0.05;
  - shares below them: record each miss in "Measurements", fix the misses that are bugs in the owning module (with a test there), then set the floors.
- [x] **Step 3: Run it to see it pass.** Expected: PASS.
- [x] **Step 4: Commit.** Message: "Add the K9a Node fixture with its hand-written edges and the precision and recall floors."

---

### Task 9: The docs, the changelog, the version bump and the full suite

**Files:**
- Modify: `docs/agentflow-playbook.md` §18: a "What the index reads from TypeScript and JavaScript (K9a)" subsection beside K9a-cs's. It covers:
  - routers and their prefixes;
  - screens;
  - the adapters;
  - the name fallback and how to read a `heuristic` fan-out;
  - what is not read: untyped Fastify plugins, Prisma models, lazy screens' components, `.vue` files, and Next.js route handlers.
- Modify: `ARCHITECTURES.md` §5: module-map rows for `graph_screens.py` and `graph_bind_script.py`.
- Modify: `CLAUDE.md`: extend K9a-cs's K9a paragraph with one sentence naming the TypeScript and JavaScript readers and the fallback.
- Modify: `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` (`ENGINE_VERSION`)

- [x] **Step 1: Write the docs above.**
- [x] **Step 2: Add the changelog entries** under `## [Unreleased]`:
  - `Added`: "the knowledge graph ties Express, Fastify, Koa and NestJS routes to their handlers and Next.js, React Router, Angular and Vue screens to their components, and records `calls`, `inherits`, `binds` (NestJS providers, CQRS handlers, implementations), `stores` (TypeORM, Mongoose, Sequelize) and `renders` edges for TypeScript and JavaScript";
  - `Added`: "an untyped JavaScript call whose method name at most 3 methods share is a `heuristic` `calls` edge to each".
- [x] **Step 3: Bump the version** to the next minor past `main`'s. Check it with `git fetch && git show origin/main:agentflow/pack.py | grep ENGINE_VERSION`. Rename `## [Unreleased]` to `## [<version>] - <today>` and open a fresh one.
- [x] **Step 4: Verify everything.**
  - `test_packaging.py` and `test_portability.py` PASS.
  - `git diff --exit-code agentflow/tests/fixtures/explain/` shows no diff.
  - `bin/agentflow validate` prints `0 warnings`.
  - `uvx ruff@0.17.4 check .` prints `All checks passed!`.
  - The full suite, `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q`, PASSES.
  - On the TypeScript repository K9a-cs Task 1 measured, `agentflow graph build` finishes. Record in "Measurements":
    - the share of routes with a `handled_by` edge;
    - the share of symbols with a `calls` edge;
    - the fallback edges' share of all `calls` edges;
    - the store size before and after.

    These are observed, not gating.
- [x] **Step 5: Commit.** Message: "Document the K9a TypeScript and JavaScript facts and release <version>."

Then run the final whole-branch review with the `security-auditor` agent. Its focus:
- `graph_screens.py`'s and the routers' tree walks (every list bounded, nesting depth, what reaches a record);
- every new name and template through `check_facts`;
- that no reader reads an argument it should not (decorator options, non-literal paths, `import()` targets);
- the bounds of `ScriptScope`'s barrel hop, supertype walks, implementation scans and the fallback under hostile repositories;
- that `GLOBAL_RECEIVERS` and the stoplist cannot be used to make a reader read more.

## Not in K9a-node

- Prisma `stores` and the schema: K9e (the plan's Decision 3). Client state (Redux, Zustand, Pinia, NgRx): K9e.
- Next.js route handlers (`app/**/route.ts`, `pages/api/**`) as HTTP routes: a later addition, which widens the spec first (Decision 37).
- `.vue` and `.svelte` single-file components: a new file family, which the spec's Boundaries say to ask about first.
- NestJS string or `Symbol` injection tokens (`@Inject("TOKEN")`): counted, never bound.
- Commands and jobs (commander, yargs, `@Cron`, node-cron): K9f. Messages and NestJS microservices: K9d.
- `graph flow`, `graph card` and how a `heuristic` fan-out is drawn: K9b.

## Measurements

### Task 8: the Node fixture (`agentflow/tests/fixtures/graph/k9-node/`, 24 source files)

`test_handled_by_and_calls_precision_and_recall` on the real build, with the floors first at 0.0:

- Precision of the `exact` `calls` and `handled_by` edges: 1.000.
- Recall of the expected `calls` and `handled_by` edges (a `heuristic` edge counts as found): 1.000.
- `heuristic` edges: 1, the name fallback (`CartsController.add` to `CartService.addItem`).
- Floors set: `PRECISION_MIN = 1.0`, `RECALL_MIN = 1.0` (the measured shares, rounded down to 0.05).

Misses found on the way, each fixed or recorded:

- Fixed (bug in `graph_syntax.py`): a `require` read after the routers meant a CommonJS file had no routes. A top-level `const x = require("m")` is now an import when the statements are read (`test_routes_of_a_commonjs_file_are_read_with_its_require_imports`, `test_a_nested_require_is_an_import_once`).
- Fixed (bug in `graph_syntax.py`): an `abstract` method signature was no method, so a call through an injected abstract class (`OrdersPort.find`) had no target. `_METHODS` now holds `abstract_method_signature` (`test_an_abstract_method_is_a_method_of_its_class`); overload signatures stay out.
- Recorded, not changed: a default import (`const X = require("./x")`, `import X from`) binds no name in `ScriptScope`, as K1 already did (`test_references_are_unchanged`). The fixture's `legacy/` files import by name (`const { CartService } = require(...)`).
- Recorded, not changed: a `new X()` or call made at the top level of a file is made in no definition, so it gives no `calls` edge (a top-level `render` does give a `renders` edge from the file).

### Task 9: the real TypeScript repository

Not measured. These are observed values, not gates, and two facts of this run stop them:

- K9a-cs Task 1 found no TypeScript backend in the workspace (its "Measurements" section: the `.ts` and `.tsx` files of `customers-support-agentic-ai` and `Tiva.PGB.Client` are frontends, and no store holds a `route` node in one). There is no repository to name.
- `agentflow graph build` and `graph status` refuse inside a run (`AGENTFLOW_GRAPH_SNAPSHOT` is set, `error: AGENTFLOW_GRAPH_SNAPSHOT is not a run's graph snapshot`), so a build of another repository cannot be started from this step.

To fill the four shares in (routes with a `handled_by` edge, symbols with a `calls` edge, the fallback edges' share of all `calls` edges, the store size before and after), run `agentflow graph build` outside a run on a repository with a Node backend, after upgrading to 3.46. The shares on the 24-file k9-node fixture are above.

## Security

The Task 9 whole-branch audit (security-auditor) reported four Medium availability findings. Each is a hostile repository costing time, never a wrong edge. A file that exceeds the worker's `PARSE_TIMEOUT_S` is lost and the worker restarts (`MAX_RESTARTS`).

- Fixed: `graph_syntax.py` `_Walk` looked up each child's mark with a scan of the whole `marks` tuple, so a 20,000-name `implements` list cost about 2e8 comparisons. The marks are now one dict per node, keyed by the child's byte span (`test_a_long_implements_list_is_linear`).
- Open: `graph_http.code_template` and `signature` (`graph_http.py:101`, `graph_screens.py`, `graph_http_script.py`) run regexes over the whole written route path before `ROUTE_PATH_MAX` is checked. Cost: O(path length x children) in the worker for a very long literal prefix over many routes. Not fixed in this change: the file is lost at the 10 s timeout, nothing is stored wrong. Follow-up: a `RAW_PATH_MAX` check before the template.
- Fixed: `ScriptScope._through` (`graph_resolve.py`) looped over every import of a barrel for each unresolved ref, uncharged (about 4e7 steps for one consumer file in the engine process). Each visited barrel import is now charged to `MAX_LOOKUPS` (`_Lookups.spend`, which stops the file's references with `_Spent`, keeping the edges made so far), and `ScriptScope.symbols` is memoised per name (`test_a_wide_barrel_read_for_thousands_of_refs_is_charged_and_bounded`).
- Open: `_methods_named` (`graph_resolve.py`) sorts before the `NAME_FALLBACK_MAX` check and rescans up to 3 files' defs for each ref. Cost: refs x methods. Follow-up: check the count first and memoise per name.
- Accepted (nit): `_climb`, `_script_stores`' wire scan, `script_implementations` and `_route_base` are bounded by `MAX_SAME_NAME`, `MAX_WIRES`, `MAX_IMPL_FILES` and the 64-step scan.
