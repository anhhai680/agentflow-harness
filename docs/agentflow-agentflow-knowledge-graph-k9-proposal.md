# Spec: knowledge graph slice K9 — follow an entry point through the code

Status: approved

**Depends on:** agentflow-knowledge-graph-k1b, agentflow-knowledge-graph-k2, agentflow-knowledge-graph-k3a, agentflow-knowledge-graph-k3b, agentflow-knowledge-graph-k3c, agentflow-knowledge-graph-k6, agentflow-knowledge-graph-k8

Slice K9 of the knowledge graph proposal (`docs/agentflow-knowledge-graph-proposal.md`). K1 to K8 index a repository,
link repositories, and draw the index. K9 makes the index answer the question a developer or a coding agent actually
asks of an unfamiliar codebase: **"from this entry point, what runs, what depends on it, and which requirement
explains it?"**, inside one repository and then across the repositories of a workspace. It is written for any stack,
project and machine: it names no project, framework-specific rules live in per-language adapters, and nothing it adds
depends on a naming convention.

Revised 2026-12-05 after a review against the four needs it must meet: (1) one switch indexes every repository of
a workspace, with or without an agentflow pack, and keeps the indexes current; (2) relationships are drawn inside a
repository and across repositories, through HTTP, RPC, messages and shared libraries and models; (3) a flow leads to
the business requirement behind it, for a developer and for an agent discovering a spec or analysing impact; (4) the
graph is cheap to use in a run and through the MCP server; and (5) the dashboard draws the graph as an interactive
map of entities, relationships and their attributes, where patterns, clusters and dependencies can be seen. A
repository with no API (a server-rendered site, a front end, a PHP site, a library) gets a flow and a domain map
too: an entry point is anything a user or a scheduler starts, and entities come from the schema and the client state
as well as from an ORM (Decision 16). Amended 2026-12-05 with the K9a plans' decisions (Decisions 27 to 44). The languages come in this order: **C#, TypeScript and
JavaScript (Node) first, then Python, Java and Go** (Decision 10).

## Objective

Today the graph can say which files import which, and which symbols mention which names. It cannot follow a request,
it is not kept current by itself, and nothing ties code to the requirement it implements. The goal is a **flow**: an
entry point (an HTTP or RPC route, a server-rendered page, a client screen, a message consumer, a command or a
scheduled job; or any file or symbol, for a repository that declares none) expanded layer by layer into the handler it runs, what the handler calls, the types those calls stand for at run time, the data they
touch, and the calls and messages that leave the repository, with each step pointing at the docs and tests that say
what it is for. A developer reads it as a diagram or an outline. An agent gets the same answer from the CLI, from the
MCP server and, within a token budget, in its prompt.

What K9 delivers, in this order (each is one slice, one PR, one version bump; K9a is two, Decision 23):

- **K9w, the workspace switch and freshness (first).** `workspace.graph` gets a field on the Settings page, and a new
  user key `workspace.graph_refresh` (`auto`, the default, or `off`) makes the dashboard's rescan and the queue's tick
  apply each indexed repository's delta build, staggered, never inside a run. A repository needs no pack to be
  indexed (true since K3a) and now needs no manual `graph build` to stay current. Every later slice reads these
  indexes, so they must be fresh first.
- **K9v, the map.** The dashboard's Graph tab becomes an interactive map: entities as coloured circles, relationships
  as labelled arrows, a details panel with each node's attributes, pan, zoom, drag, expand-in-place, filters, search
  and clusters, so a person can spot hubs, clusters, cycles and dependencies at a glance. It draws today's facts
  (repositories, files, imports, references, routes, links), so it needs no K9a fact and ships second.
- **K9a, the facts, for C# (K9a-cs) and then for TypeScript and JavaScript (K9a-node), one PR each.** A route is tied to the method that handles it,
  including routes registered in code (ASP.NET Core minimal APIs, Express, Fastify, Koa), which no reader sees today.
  A reference says *how* a name is used (call, construct, inherit, type, decorate). Typed members let `x.save()`
  resolve to `Repo.save`. **Each language ships with its own run-time bindings and data access** (dependency
  injection, mediator and command-bus dispatch, ORM entities), because a C# or NestJS flow that stops at the first
  injected interface is not a flow (Decision 12). **Pages and screens are entry points too:** an ASP.NET Core MVC
  action reached by a convention route, a Razor Page, a Blazor `@page`, and a front end's screens (Next.js page
  files, React Router, Angular and Vue route tables), with a `renders` edge to the view or components they draw, so a
  site or an app with no API has a flow (§1).
- **K9b, the flow and the card** (needs K9a-cs; K9a-node may ship before or after it). `graph flow <target>` (CLI, MCP tool, diagram, dashboard) in two directions: **out**
  (what this runs) and **in** (what reaches this: the endpoints behind a service or an entity, and the tests that
  exercise it). `--why` puts the docs, decisions and backlog items that explain each step beside it, as pointers.
  `graph card <repo>` gives an agent a one-page orientation of a repository. Ambiguity is shown, not hidden.
- **K9c, the other focus languages.** Python, then Java, each with the same facts, bindings and data-access adapters
  as K9a, plus Django's URL configuration for Python. Go follows them, in the same slice if it fits, else in its own.
- **K9d, across repositories.** An outbound HTTP call, gRPC call or published message matched to a route, service or
  consumer in another repository continues the same flow across the boundary. Gateway, ingress, compose, Helm and
  config files feed the matching as `endpoint` facts. `graph links propose` lists candidate pairs for a person to
  confirm; the card gains what the repository calls and what calls it.
- **K9e, the module and domain maps.** The `module` view becomes a collapsible directory graph instead of a cut
  list, and a new `domain` view draws the domain entities K9a finds, how they relate and what reads and writes them,
  on K9v's map. Entities come from the ORM adapters, from **the schema** (SQL migrations, Prisma, Laravel and EF Core
  migrations), which needs no ORM adapter, and from **client state** (Redux, Zustand, Pinia, NgRx) (§4). An optional
  `graph build --rev` indexes a branch other than the base.
- **K9f, commands and jobs.** CLI commands and scheduled or background jobs become entry points in every focus
  language, from one adapter table (§4), so a worker or a tool has a flow.
- **K9p, PHP by patterns.** Laravel and Symfony routes, plain `.php` pages, console commands, Eloquent and Doctrine
  entities, Blade views and migrations, read by `graph_coarse.py`'s line patterns. A PHP site gets a flow and a
  domain map whose every step is `heuristic`, until a PHP parser exists (a later proposal, Open Question 1).

Not in K9:

- A language server, type checker or build. Resolution is static, from the facts the extractors already read, and says
  so (`heuristic`) when it infers.
- Any claim of completeness. Reflection, convention-based wiring, dynamic dispatch and generated code are outside what
  a static index can see, and a flow never says it has the whole picture.
- Running, tracing or instrumenting the program.
- A change to the engine's dependencies (stdlib and `pyyaml` only; tree-sitter stays in the worker).
- Any project, company, framework-of-one-team or naming rule in the engine.
- Indexing the working tree. The index still reads git objects of the base branch (an optional `--rev` is K9e).
- Widening the name check. Names stay ASCII identifiers (Decision 11): a name with any other character is dropped
  with a note, as today.
- Putting repository prose into a prompt. Business meaning lives in prose (doc text, OpenAPI summaries, comments, test
  titles), and the engine's rule stays: prompts carry pointers (`path:line`, checked identifiers), never that text.
  An agent that wants the requirement reads the file the pointer names (Decision 14).

## Assumptions

What the index looked like, measured on two real indexes on 2026-12-04: agentflow itself (Python, about 680 files)
and a 17-repository workspace of .NET, Node and Helm repositories. They are evidence of the shape of the problem, not
fixtures; no test depends on them. Items 9 to 12 were read from the engine's code on 2026-12-05.

1. **A route is a leaf.** In a repository with 305 route nodes, the only edge touching any route is `contains` from its
   file. Nothing ties a route to its handler method.
2. **`references` is already symbol to symbol, but unlabeled.** 31,136 of 31,136 `references` edges in the .NET index
   and 37,841 of 38,323 in the Python one run between symbols. They are name mentions resolved by import and
   namespace: an action method "references" its request type, its DTOs and its base class alike. A call, a type
   annotation and an `extends` look the same.
3. **`flow` starts too wide.** `graph_walk.flow` takes a route's file and every symbol in it that references
   something, then walks `imports` and `references` outward (`_flow_roots`, `_calls_out`). One route therefore fans out
   to every sibling endpoint's references.
4. **The edge kinds are `contains`, `imports`, `references`, `tests`, `depends_on`, `mentions`, `specifies`,
   `implements`, `touches`** (`graph_model.EDGE_KINDS`). `implements` and `touches` belong to the context layer
   (item and run nodes), not to code. There is no `calls`, no `inherits`, no dependency-injection or dispatch edge.
5. **Cross-repository links come from shared packages and contract files only.** The sample workspace's links were
   module and package rows into one shared library. HTTP rows need a `workspace.calls` line a person wrote, and none
   existed. Gateway and ingress route tables, compose and Helm files and configuration keys that hold service URLs are
   indexed as text or not at all.
6. **The `module` view keeps the first 60 nodes in kind order.** `module <dir>` on a 400-file directory drew files in
   name order from `.gitignore` onward: a slice, not a picture.
7. **Indexes age silently.** `graph build` is run by hand; most indexes in the sample workspace were four days old.
   The parent proposal's §10 says the dashboard rescan applies each repository's delta; that was never built
   (`flow.py` is the only caller of `graph_build`). A run's start pins only its own repository (`graph_pin.pin`), so
   the sibling stores a run's cross-repository impact reads are as old as the last manual `graph build --all`.
8. **Extractor output is a closed, checked schema.** `graph_model.check_facts` refuses a reply with an unknown field,
   an over-cap list or a name that is not an ASCII identifier, and `EXTRACTOR_VERSIONS` forces re-extraction when an
   extractor's output changes. K9 adds fields under that discipline; it does not relax it.
9. **The route readers miss the common registration styles of the focus languages.** TypeScript and JavaScript read
   NestJS decorators only (`graph_http_script.py`): an Express, Fastify or Koa backend has no route node, so nothing
   can match a call to it. C# reads controllers only (`graph_http_csharp.py`), not minimal APIs (`MapGet`,
   `MapGroup`). Python reads FastAPI and Flask, not Django. Java reads Spring. **Nothing that renders is an entry
   point.** C# makes a route only from a verb or `[Route]` attribute, so an MVC action reached by a convention route
   (`MapControllerRoute("default", "{controller=Home}/{action=Index}/{id?}")`) has none, and Razor Pages, Blazor
   `@page` and `.cshtml`/`.razor` files are not read. No reader sees a front end's routes (Next.js page files, React
   Router, Angular and Vue route tables), so a front end has calls but nothing a flow can start from. PHP has no
   route reader at all. A repository with no API therefore offers nothing to the flow view.
10. **The workspace switch is not on the Settings page.** A repository with no pack is indexed and linked when the
    user's `workspace.graph` is on (`graph_workspace._members`: indexed is `graph.enabled or workspace.graph`), but
    `workspace.graph` is not in `config_edit._USER_SECTIONS`, so the only way to turn it on is to edit the user file.
11. **Nothing reads messaging, and gRPC links nothing.** No extractor recognises a broker client, a publisher or a
    consumer (MassTransit, NServiceBus, Azure Service Bus, RabbitMQ, Kafka, SQS/SNS, NestJS microservices). K3b's
    `grpc:` route keys exist, but no reader finds a gRPC client call, so they match nothing.
12. **The MCP server serves one repository and answers in JSON.** `cmd_graph_mcp` resolves one checkout, and each
    tool's text is the CLI's `--json` output (`graph_mcp.call_tool`). A session opened at a workspace cannot ask
    about a sibling, and a flow as JSON costs several times the tokens of the same flow as an outline.
13. **The dashboard draws a grid, not a map.** `graph.js` places a node at `x = layer * 200, y = order * 60` from the
    server's layered layout (`graph_diagram._layout`). The `repos` view puts every repository at layer 0, so a
    17-repository workspace is one column of boxes, and each edge runs from one box's right side to another's left
    side, back across the column through the boxes between. An edge's label (`package x12`) is only an SVG `<title>`,
    so no relationship is named on the picture, and one pair with two grains is two overlapping lines. Nodes are
    identical grey boxes whatever their kind, labels are cut at 22 characters with the kind word (`repo `) spending
    five of them, and the drawing has no pan, zoom, drag, filter, legend or details. Nothing about a node beyond its
    label can be seen without leaving the page.
14. **Entities exist only where an ORM adapter will recognise them.** K9a's plan makes an entity from an ORM call's
    type. A repository whose data model is in its migrations (`CREATE TABLE`, `Schema::create`, `schema.prisma`)
    but whose ORM has no adapter, or a front end whose model is its client state, would have an empty domain map.

Assumptions that carried design weight were grilled with the Open Questions on 2026-12-05.

## Design

### 0. The workspace switch and freshness (K9w)

- **One switch.** The Settings page's "Across repositories" section gains two fields: `workspace.graph` ("Index and
  link every repository of the workspace, with or without an agentflow pack") and `workspace.graph_refresh`
  ("Keep the indexes current": `auto` or `off`). Both are user keys (`layers.USER_KEYS`, `USER_FIELD_KEYS`). A pack
  key cannot do this job: a repository with no pack has nowhere to hold one, and a pack never governs a sibling.
- **Indexing needs no pack.** As since K3a, a repository with no pack is read from git with the engine's default
  graph settings (`graph_workspace.settings_for`) and nothing is written inside it. A pack's `graph.enabled` still
  decides only whether that repository's own runs pin a snapshot; `graph.share: none` still keeps it out of the links.
- **Refresh.** With `workspace.graph` and `workspace.graph_refresh: auto`, the dashboard's rescan and each
  `agentflow queue` tick start a refresh pass in the background and never wait for it (as `sync-prs` does). The pass
  takes a machine-wide lock, checks each indexed repository's base commit (one `git rev-parse`; nothing more when it
  has not moved), applies the delta build of the ones that moved, at most a bounded number of repositories and a
  bounded time per pass, oldest first, then relinks the repositories it rebuilt. The bound is a constant in
  `graph_refresh.py`, not a config key: provisionally 2 repositories or 30 seconds per pass, whichever comes first,
  to be replaced by numbers measured on the 17-repository workspace; K9w ships with these provisional values
  (decided 2026-12-05) (Decision 25). The first full build of a large workspace therefore spreads over several passes. A pass never fetches, never runs inside a run
  (`AGENTFLOW_RUN` or `AGENTFLOW_GRAPH_SNAPSHOT` set), and a failure is a note on that repository, never a stop.
- **Visible age.** `graph status --all`, the Graph tab and the card show each index's commit, its age, how far behind
  its base branch it is, and whether a refresh pass is building it ("indexed 5 of 17"). A run's context pack heading
  already tells the agent the commit it was built at; it gains the age of the oldest sibling a cross-repository line
  came from.
- **Visible loss.** `graph status` prints one line counting the names an extractor dropped, by reason (a name that
  fails the ASCII check, a cap), and the Graph tab's freshness line shows the same count, so a flow that stops at a
  dropped name is explained rather than silent. No config key.
- **A repository with no workspace** (one dashboard on one repository) with `graph.enabled` gets the same refresh of
  its own index under the same user key.

### 1. The model (K9a)

**Facts gain three things**, each checked by `check_facts` with its own cap, each bumping the affected languages'
`EXTRACTOR_VERSIONS`:

- `Ref.how`: `call | construct | inherit | type | decorate | ""` (empty when the extractor cannot tell, as the coarse
  reader cannot). Existing consumers read `references` as they do today.
- `Route.handler`: the dotted name of the function a registration names, when the registration is in code
  (`app.MapGet("/x", Handler)`, `router.get("/x", handler)`, `fastify.post(...)`, `path("x/", views.handler)`,
  `app.add_url_rule`); empty when the route is declared by an attribute or decorator on the handler itself. An inline
  lambda handler is a Def of its own at the registration's line.
- `Bind`: a typed member the resolver can use as a receiver: `owner` (the enclosing Def), `name`, `type` (a dotted
  name as written), `how` (`field | param | local | return`). Fields and constructor or method parameters with a
  declared type are the cases that matter; a local `var` initialised from a constructor counts when the type is
  written on the right.

Three more records carry the wiring and the convention routes (Decision 27): `Wire` (`how` of `register`, `handles`,
`entity` or `view`: a DI registration, a mediator handler, an ORM entity set or model, a `View()` call), `Convention`
(the "Convention fact" below) and `Action` (the "page fact" below). They are the worker's internal schema, checked by
`check_facts` with their own caps like the three above.

**New route families**, each behind an import or file gate as K3c's are, each in its language's `graph_http_*.py`:
ASP.NET Core minimal APIs (`Map{Get,Post,Put,Delete,Patch,Methods}` on a builder, with a `MapGroup` prefix from the
same file) in K9a; Express, Fastify and Koa (`@koa/router`) routers, with a `use("/prefix", router)` prefix from the
same file, and Express's `app.route("/x").get(...)` chains, in K9a (a router is a name the file creates from the
library, a parameter typed with the library's instance type, or the first parameter of a Fastify plugin function the
file wraps or registers, Decision 37; Next.js route handlers are a later addition); Django's `path` and `re_path` in a `urls.py`, with `include` prefixes from the same file only, in
K9c. Spring, NestJS, controllers, FastAPI and Flask stay as they are.

**Pages and screens (K9a).** An entry point that renders something is read in the same two languages:

- **A server-rendered page is an HTTP route** with an `http:` key, so a link, a form or another repository's call
  matches it as K3c's rule does today, and it gains a `renders` edge. An ASP.NET Core MVC action with no route attribute
  is reached by a convention route: `Program.cs`'s `MapControllerRoute` or `MapAreaControllerRoute` template (a
  string literal, `{area:exists}` included) or `MapDefaultControllerRoute()` (the default template) is a `Convention` fact, each public action of a `*Controller`
  class with no route attribute is a page fact (its verb from `[HttpPost]` and the others, default `GET`, its area from
  `[Area]`), and `graph_resolve.py` expands the template per action. A template that is not a literal, or more than
  `CONVENTIONS_MAX` of them, makes no route and is counted, and so does a custom `IRouteConvention` or a template
  built in code: reading them would mean running code, and the "looked for" line names them (Decision 21). A public
  method with no route template no longer gets a route at its class prefix; the convention reaches it (Decision 32).
  A Razor Page (`Pages/**/*.cshtml` with `@page`) is the route `http:ANY:<path>` at its path (or its `@page`
  template), `handled_by` its page model's `OnGet`, `OnPost` and named handler methods (Decision 31).
- **A client screen has its own key family, `screen:<template>`,** which no HTTP call ever matches: Next.js page
  files (`app/**/page.{tsx,jsx,js}` and `pages/**`, a `[id]` segment written `:`), React Router (`<Route path=...
  element={<X />}>` and `createBrowserRouter([{ path, element | Component }])`, with nested `children` joined in the
  same file), Angular `Routes` (`{ path, component | loadComponent }`) and Vue Router (`{ path, component }`), and
  Blazor's `@page "/x"` in a `.razor` file. Only literal paths count, and only a prefix from the same file. A screen's
  method is empty. A Next.js `pages/` file counts only when it imports from `next` or exports a data function, and
  `pages/api`, `_app`, `_document`, `_error`, `middleware` and `route` files never do (Decision 39). A screen is
  `handled_by` its component (a lazily loaded one has none, Decision 40), and the calls its code makes continue the flow as any call does (K3c, K9d), so a
  screen's flow crosses into the backend over a confirmed link.
- **`renders`** is the sixth edge kind: a component to a component a JSX element names (`Ref.how` gains `render`), an
  MVC action to its view (`View()` and `View("Name")`, located at `Views/<Controller>/<Action>.cshtml`, then
  `Views/Shared/`), and a page model to its `.cshtml`. It is `exact` when the named file or symbol exists, else no
  edge. A JSX `render` ref makes a `renders` edge only, never a `references` edge (Decision 34).
- **Razor views are read by line patterns** (`graph_razor.py`, worker, stdlib, like `graph_coarse.py`): `@page`,
  `@model`, `@inject`, and the `asp-controller`, `asp-action` and `asp-page` tag helpers. `@model` gives the view a
  `type` reference to its model, and a form or link tag helper gives a `heuristic` `calls` edge to the action it
  names. Markup, text and expressions are never read.

**Edges gain six kinds** (`EDGE_KINDS`), all additive: a `calls` edge sits beside the `references` edge for the same
pair, so K2's context pack, K3's impact groups and the tests-to-code mapping read what they read now. Two new refs
also make the `references` edge K1 missed (Decision 43): a C# attribute's name, which may reach the repository's own
attribute class, and a TypeScript or JavaScript `extends` or `implements` name.

| Kind | From → to | Made from |
|---|---|---|
| `handled_by` | route → method or function symbol | the innermost Def containing the route's line, else the first Def starting within a small window below it (a decorator or attribute sits above the method); `Route.handler` when present; in TypeScript and JavaScript, a decorator route named by an own method is handled by it first (Decision 38) |
| `calls` | symbol → symbol | `Ref.how` of `call` or `construct`, resolved as in §2 |
| `inherits` | symbol → symbol | `Ref.how` of `inherit` (extends, implements, base class, embedded type) |
| `binds` | symbol → symbol | a type that stands for another at run time (interface → implementation, request → handler), §4 |
| `stores` | symbol → symbol | code that reads or writes a persisted entity, from per-ORM adapters, §4 |
| `renders` | page, action, page model or component → view or component | `Ref.how` of `render`, the view conventions above |

An edge's confidence is `exact` only when the language's parser read it and the target is the single symbol the name
can mean; every other case is `heuristic`, as the coarse reader's edges are today.

### 2. Resolving a call (K9a)

For `receiver.method(...)` the resolver looks, in order: the receiver is `self`, `this` or the enclosing type itself;
the receiver names a `Bind` of the enclosing method or its type, whose type resolves (through imports and namespaces,
the rules `graph_resolve.py` already has) to a type symbol; the receiver is itself a type name (a static call). It
then looks for `Type.method` among that type's symbols, and, failing that, in the types it `inherits`. A bare
`function(...)` resolves like a reference does today. A name more than `MAX_SAME_NAME` things can mean makes no edge,
as now. Languages without declared types (plain JavaScript, unannotated Python) resolve only the first and third
cases and the cases an annotation or a constructor call settles. In those languages only, a call still unresolved
falls back to the method's name (Decision 19): when the name matches at most `NAME_FALLBACK_MAX` (3) methods of the
repository and is not on the stoplist of common names (`get`, `set`, `then`, `map`, `push`, `send`, `save`, and the
like, a constant in `graph_resolve.py`), each match is a `calls` edge marked `heuristic`, drawn as a dashed fan-out
branch whose label gives the count. Past the cap, or on the stoplist, the call stays `references`. TypeScript with a
declared type, C#, Java and Go never use the fallback. "Plain JavaScript" is a `.js`, `.jsx`, `.mjs` or `.cjs` file;
TypeScript never falls back, even on an untyped receiver, and the fallback takes only receiver calls, matched against
class methods (Decision 33). In plain JavaScript a member's type is settled only by `new` (`this.x = new T()`,
`const x = new T()`), never by JSDoc (Decision 41).

A supertype's member, an entity set's type and a `_ViewImports.cshtml` `@using` are resolved in the scope of the file
that wrote them, and a name imported through a barrel file is followed one re-export deep. Those files' imports are
not the caller's wanted keys, so such an edge is refreshed when the caller or the named file changes and may stay
stale, until `graph build --full`, when only a third file changes: an accepted gap like Go's nested module
(Decisions 29 and 42).

The resolver reads only facts and the store. It never runs, imports or evaluates repository code, and it makes at
most the existing `MAX_LOOKUPS` provider lookups per file.

### 3. The flow (K9b)

`graph_walk.flow` changes meaning for a route or a symbol:

- **Start at the handler.** A route's layer-0 is the route and its `handled_by` target, not its file and every symbol
  in it.
- **Step by what the code does.** Out from a symbol: its `calls` and `binds` edges, then `inherits` for the inherited
  members it uses, then `stores` and calls and messages that leave the repository (§5). `references` of other kinds
  are shown only with `--all-edges`, as a type mention is context, not a step.
- **Fan-out is visible.** A target with several `binds` shows each as a dashed branch; none is dropped, and the label
  says how many there were.
- **Two directions.** `--direction out` (the default) is what the target runs. `--direction in` is what reaches it:
  the symbols that call it, up to the routes and consumers that handle through them, and the tests that reach any of
  them (`tests` edges), listed as pointers. It answers "which endpoints break if I change this service or entity, and
  which tests say what they should do", for a developer and for an agent's impact check.
- **Tests are behaviour evidence, not steps.** `out` hides tests (`--include-tests` shows them); `in` always lists the
  tests that reach the walked symbols, as a count and pointers, never as further layers.
- **Why each step exists.** `--why` adds, beside each step, the pointers `graph why` already finds for its symbol or
  file: the spec section that specifies it, the decision or ADR that mentions it, the backlog item and the runs that
  touched it, and, for a route, the contract document's operation (by its key). Pointers only: `path:line`, a node id,
  a checked key. No section text, summary or title beyond what `context_pack.py` already allows.
- **Bounded.** `--depth` (default 4), `--max-nodes` (default 60, 300 at most) and the existing `HARD_STOP`. A cut is
  reported as a count on its parent, never silently.

`graph_diagram.build` keeps shaping the answer, so the Mermaid text, the JSON and the dashboard tab come from one
`Subgraph`. The flow also has a text form, because most readers and every agent want an outline, not a picture:

```
$ agentflow graph flow "http:POST:/orders" --depth 3 --why
route POST /orders                       orders/api.py:40       why: docs/orders.md:12 (specifies)
└─ handled_by  create_order              orders/api.py:41   (exact)
   ├─ calls    OrderService.place        orders/service.py:18   (exact)   why: item ORD-14
   │  ├─ calls   InventoryClient.reserve  clients/inventory.py:22   (exact)  -> leaves repository
   │  ├─ calls   PaymentGateway.charge    payments/gateway.py:9    (3 bindings; showing 3)
   │  ├─ publishes OrderPlaced            orders/events.py:4       (heuristic)  -> leaves repository
   │  └─ stores  Order                    orders/models.py:7       (heuristic)
   └─ calls    audit.record              audit/log.py:5        (exact)
tests reaching this flow: 4  (tests/test_orders.py:10, :31, :58, tests/test_service.py:22)
```

The CLI is `agentflow graph flow TARGET [--direction out|in] [--depth N] [--max-nodes N] [--all-edges] [--why]
[--include-tests] [--json]`, a sibling of `show` and `why`; `graph diagram flow` draws the same walk (it replaces K6's
file-based flow; see Amendments). `TARGET` resolves as `graph_walk.resolve` does today: a node id, a path, a key, or a
name found exactly once; an ambiguous name returns its candidates and no walk.

**The card (K9b).** `graph card [REPO]` prints a deterministic one-page orientation of a repository: its entry points
by kind and grouped by the controller, router or module that declares them; its domain entities (the targets of
`stores`) with the docs that specify them; the shared libraries it uses; the count of tests; and its index's commit
and age. K9d adds what it calls and what calls it (confirmed links only). It works with no workspace. It is budgeted
by `memory.context_max_tokens` and offered to prompts as §7 says.

### 4. Run-time bindings and data access (K9a, K9c)

A binding is a fact about a program's wiring, so it is read from the wiring: registration calls
(`services.AddScoped<I, T>()`, `bind(I).to(T)`, `container.register(I, T)`), annotations that make a type a bean,
provider or module member (`@Service`, `@Component`, `@Injectable`, a NestJS module's `providers`), and the
generic-interface convention of mediator and command-bus libraries (`IRequestHandler<Request, Response>` binds
`Request` to the class that implements it, so `mediator.Send(new Request(...))` continues to the handler). Each family
is one small adapter inside its language's walker, selected by the imports the file has, never by a project's names.
In C#, whose implicit global usings hide most imports, the selector is the library's own names written in the code
(`AddScoped`, `IRequestHandler`, `DbSet`), never a project's (Decision 30); in TypeScript and JavaScript it is the
import (Decision 36). Where nothing declares a binding, an interface or abstract type gets a `heuristic` `binds` edge
to each of its implementations in the repository, up to `MAX_SAME_NAME`, and none past it; one implementation is the
single-edge case, and a registration's `exact` edge sits beside them (Decision 28).

Persistence is the same shape: per-ORM adapters recognise an entity type that a query, repository or session call is
typed over and make a `stores` edge to its symbol (EF Core `DbSet<T>` and `DbContext` calls; TypeORM, Prisma,
Mongoose and Sequelize; SQLAlchemy and the Django ORM; JPA and Spring Data repositories). An unrecognised ORM costs
nothing but the edge. Prisma's `stores` edges wait for K9e: its models live in `schema.prisma`, not in a TypeScript
symbol (Decision 35).

Adapters ship with their language, so each slice's flows run end to end: **K9a** carries C# (Microsoft dependency
injection, the mediator convention, EF Core) and TypeScript and JavaScript (NestJS providers, constructor injection of
classes, the ORMs above); **K9c** carries Python (FastAPI's `Depends`, the ORMs above) and Java (Spring beans and
`@Autowired`/constructor injection, Spring Data), then Go. Adapters ship as data-shaped tables where possible
(`graph_bind.py`), so a new library is a row, not a module.

Languages, in order (Decision 10): K9a covers C#, then TypeScript and JavaScript (Node); K9c adds Python, then Java,
then Go. K9a proves the model on one statically typed language and on two whose types are optional or absent
(TypeScript has annotations, plain JavaScript has none), so the resolver's fallbacks (§2) are exercised from the start
and Python, the next dynamic one, needs no new idea. Java's walker has the same shape as C#'s, so C#'s adapter design
must carry it without a rewrite (a K9a plan task checks this on paper). PHP is read only coarsely today
(`graph_coarse.py`, anchored per-line patterns), so it gets no typed receiver resolution and stays `references` until
it has a parser: adding one means a seventh tree-sitter package in `graph_worker.py`'s pinned header and
`graph_worker.py.lock`, which the repository allows only in a reviewed change. That change is its own proposal, after
K9c, not a K9 task. The other coarse-only languages stay `references` too, and every flow says when a step crossed
one (`heuristic`).

**The schema is a domain source of its own (K9e).** `graph_schema.py` (worker, stdlib) reads a repository's
schema without an ORM adapter: SQL files under a migrations directory (anchored `CREATE TABLE`, column lists,
`REFERENCES` and `FOREIGN KEY`), `schema.prisma` (`model` blocks and `@relation`), Laravel migrations
(`Schema::create('t', ...)`, `foreignId(...)->constrained()`, `foreign(...)->references(...)->on('t')`) and, through
the C# walker, EF Core's `*ModelSnapshot.cs` (`ToTable`, `HasOne`, `HasMany`). Each table is a `table` node keyed
`table:<name>` (an ASCII identifier), and each foreign key gives a `has` edge. A table and the entity an ORM maps to it
are one entity in the domain view when the mapping is written (`[Table]`, `ToTable`, `$table`, `@Table`, `@@map`,
`__tablename__`), and are joined `heuristic` by the naming convention otherwise. Nothing is executed. A statement
over `SCHEMA_STATEMENT_MAX` bytes is skipped and counted.

**Client state (K9e).** A front end's model is its state. An adapter row marks a store definition (Redux Toolkit
`createSlice`, Zustand `create`, Pinia `defineStore`, NgRx `createFeature`) as a `state` symbol, with `has` edges to
the types its state declares. The domain view draws it with the source "client state", and the type a screen's call
sends as its body (`fetch` or axios with a typed argument) is drawn next to the backend entity it reaches, over the
confirmed link.

**Commands and jobs (K9f).** These are rows of the same adapter table, with keys `cmd:<name>` and `job:<name>`, each
`handled_by` its method: for C#, `BackgroundService` and `IHostedService`, Hangfire `RecurringJob.AddOrUpdate`,
Quartz `IJob` and System.CommandLine; for TypeScript and JavaScript, `bin` in `package.json`, commander and yargs
`command`, NestJS `@Cron` and node-cron; for Python, click and typer commands, argparse `add_parser`, Celery tasks and
Django management commands; for Java, `@Scheduled`, picocli `@Command` and Spring Batch jobs; for Go, cobra
`Command{Use: ...}`. `main` is not an entry point of its own (it is a root, §6).

**PHP by patterns (K9p).** `graph_coarse.py`'s PHP rows grow, still anchored per line:
- **Routes.** Laravel `Route::<verb>('<path>', [X::class, 'm'])` and `'X@m'` in `routes/*.php`, and Symfony
  `#[Route('<path>', methods: [...])]` on the next method.
- **Plain pages.** A `.php` file under `public/` (or under the root of a repository with no framework) is the page
  `http:ANY:/<path>.php`.
- **Commands.** A Laravel `$signature` and Symfony's `#[AsCommand(name: ...)]`.
- **Entities.** An Eloquent model (`extends Model`, `$table`), whose `hasMany(Y::class)` and `belongsTo` give `has`
  edges, and Doctrine's `#[ORM\Entity]`, `#[ORM\Table]` and relation attributes.
- **Views and includes.** A Blade `view('a.b')` `renders` `resources/views/a/b.blade.php`, and a literal `require`
  or `include` is an import.

Every edge from these rows is `heuristic`, and the flow's note says so.

### 5. Across repositories (K9d)

The flow already has the pieces: K3c turns a client call with a literal path into a `Call` and matches it to a
`route` in the same repository, and across repositories a pair a person declared in `workspace.calls` yields an HTTP
row. K9d connects them to the flow and widens what is matched.

- **Continuation.** A flow step that leaves the repository (`-> leaves repository` above) continues into the provider
  repository's flow at the matched route's or consumer's handler, within the same depth and node budget, over the
  links file as `graph_walk.flow` reads it now (`graph_links.restricted`, `http_gated`). Each cross-repository step is
  labelled with its grain and evidence. A pair no line declares never continues a flow into a prompt.
- **Messages.** A message consumer is an entry point: a `route` node keyed `msg:<name>` and `handled_by` its handler.
  A publish or send is a `Call` wanting `msg:<name>`. The name is the literal topic, queue, subject or exchange name
  when the code writes one, else the message type's name (`msg:type:<Name>`, as `IConsumer<OrderPlaced>` and
  `Publish(new OrderPlaced(...))` do). Adapters are table rows per library, selected by imports: MassTransit,
  NServiceBus, Azure Service Bus, RabbitMQ and Kafka clients (C#, Node, Python, Java), SQS/SNS, NestJS
  `@EventPattern`/`@MessagePattern`, Spring `@KafkaListener`/`@RabbitListener` and `KafkaTemplate`. Inside a
  repository a publish is matched to a consumer as a `calls` edge marked `heuristic`; across repositories it is a row
  of grain `message`, gated exactly like HTTP (a declared or confirmed pair). A type-name key matches only a type both
  sides take from the same shared package (K3a's module rows). A match on the name alone, for teams that copy
  message contracts between repositories, is a proposal: `graph links propose` lists it with its evidence, the map
  and a flow draw it dashed and labelled `proposed`, and `graph links confirm` turns its pair into a link like any
  other (Decision 22).
- **gRPC.** A call through a generated client (`new X.XClient(channel).MethodAsync(...)`, a Java `XGrpc` stub, a Node
  or Python client built from the service) is a `Call` wanting `grpc:...<Service>/<Method>`; a server class that
  extends the generated base (`XBase`, `XImplBase`, a servicer) gives its overrides `handled_by` from K3b's `grpc:`
  route keys. Matching across repositories is grain `grpc`, gated like HTTP.
- **More sources of what a service is called.** K3b reads contract documents; K9d adds the other standard places a
  topology is written, each a stdlib reader in the worker with the same hostile-input rules as `graph_openapi.py`:
  gateway and ingress route tables (Envoy, nginx, Traefik, Kong, Kubernetes Ingress and Gateway API, API-management
  route files), compose and Kubernetes Service and Deployment names, Helm values, and any configuration key whose value
  is a URL. Each produces an `endpoint` fact: a *name* (the key path, service or cluster name) and, for a route table,
  a path prefix and the upstream name. **No host, address, port, scheme or file path is stored**; only the names that
  identify a service across machines.
- **Proposals, never silent links.** `graph links propose` matches endpoints to repositories of the workspace by
  normalised name (case and separators folded, a prefix common to most repositories of the workspace dropped), by
  declared image or service name, by a contract the provider offers, and by message and gRPC keys both sides use,
  then lists each candidate with its evidence. The `repos` view and a flow draw proposals dashed and labelled
  `proposed`. `graph links confirm <n>` (`<n>` is the pair's 6-hex id that `propose` prints, Decision 48) appends the pair to the user's `workspace.calls` through
  `config_edit.py`'s user-file writer (the path `save_user` uses: no symlink followed, refused inside a run), skips a
  line already there and prints each line it adds (Decision 20); only confirmed pairs reach a
  prompt, a PR body or the context pack, which keeps K3c's gate exactly as it is. A pack can propose nothing: its
  `workspace.calls` is still ignored with a warning.
- **Sharing a decision.** `graph links export` and `graph links import` move a user's confirmed pairs between
  machines or colleagues as a file the user holds. `import` writes through the same writer as `confirm`, so
  importing a file twice changes nothing. Nothing reads such a file from a repository.
- **The card across repositories.** `graph card <repo>` gains what the repository calls and publishes, and what calls
  it and consumes from it (confirmed links only), with each sibling's index age.

### 6. The map: drawing the graph (K9v, K9e)

The Graph tab, the run page's Trace tab and every view (`repos`, `module`, `flow`, `trace`, and K9e's `domain`)
draw on one map component (`dashboard_ui/graph_map.js`). The Mermaid text stays beside it, as today, for a person
who wants to paste a diagram into a document.

A clickable prototype of the views below, built on the dashboard prototype's styles and run on invented mock data,
is `docs/specs/agentflow-knowledge-graph-k9-prototype.html`. Open it in a browser; it loads nothing from the
network.

**K9v, the map** (today's facts, no K9a dependency):

- **Choosing what to draw: pickers, not a text box.** Today's bar asks the person to type a file, symbol, route or
  item; they must already know the exact name, and a typo draws nothing. K9v replaces the target box and the
  "Draw" button with a row of pickers, read left to right as a path, and a change in any of them draws at once:
  - Workspace: **Repositories**, a multi-select of the indexed repositories, filtered by language, kind
    (service, web app, library, config), cluster and "pack or git only", with "Choose shown", "Clear shown" and
    "+ their direct neighbours". A neighbour pulled in that way is drawn fainter than a chosen one.
  - Module: **Repository** › **Directory**, a tree of that repository's directories and their files, with file
    and route counts, plus "(whole repository)". Choosing one centres and focuses the map on it.
  - Flow: **Repository** › **Entry point** (direction out), grouped by owner (each controller, the minimal APIs,
    convention-routed pages, Razor Pages, screens, the message consumers, commands, jobs, gRPC services),
    filtered by kind and by "no test reaches it"; or **Target** (direction in), grouped as entities, interfaces,
    methods and messages. The Out/In switch sits beside it. Two groups close every Entry point list:
    - **Roots (inferred):** files and symbols outside the tests that nothing in the repository imports or calls
      (`Program.cs`, `index.ts`, `public/index.php`, `main.go`, a library's public types), computed when the list
      is asked for, capped and marked *inferred*.
    - **Start from code:** the directory › file › symbol tree, so a flow can start anywhere.

    A repository with no entry point says what was looked for ("No entry points found in X (C#, library). Looked
    for: controllers, minimal APIs, MVC pages, Razor Pages, Blazor `@page`, consumers, gRPC services, jobs and
    commands."), from the reader table of its languages, and never draws an empty map.
  - Domain: **Repositories** (a multi-select) › **Entity**, with "(all entities)", listing entities, tables and
    client state. Choosing one focuses its neighbourhood. "Colour by" adds **source** (an ORM, an ORM read by
    patterns, the schema, client state).
  - Card: **Repository**.

  The repository chosen is shared by the Module, Flow and Card views, and the workspace map's details panel sets
  it ("Card", "Module map", "Flows" open that view for the clicked repository). Every picker has a filter box
  (arrow keys, Enter and Escape work). Its last row, "Search the whole index for …", is the only place free text
  reaches the server: it runs today's `graph_walk.resolve`, where one match draws and several list as candidates,
  as today. The choice is kept in the page's URL (`#/graph/flow-out?repo=…&target=…`), so a view can be linked,
  and a value the URL names that the lists do not hold is ignored, never echoed. The lists come from
  `GET /api/graph/choices` (see Commands).
- **Entities.** A node is a circle coloured by kind (repository, directory, file, symbol, route, message, package,
  doc, item, decision, run, link, and K9's entity, table, client state, page, screen, component, view, command and
  job; each entry-point kind has its own colour), from one fixed palette with a legend, and its radius grows with
  its degree in three steps, so hubs stand out. Its label is drawn under the circle, wrapped to two lines and cut at
  32 characters, with no kind word (the colour says the kind), and its full label is the hover title. The current
  node (the target, a run's own nodes) has a ring.
- **Relationships.** An edge is a line with an arrowhead and its label drawn at the middle, on a chip, not hidden in
  a tooltip: the edge kind (`imports`, `calls`, `handled_by`, `stores`, …) or, between repositories, the grain and
  count (`package x12`). All edges between one pair are one line, its labels stacked and its width growing with the
  count. Dashed means `heuristic` or `proposed`; a cross-repository edge has its own colour.
- **Layout.** For `repos`, `module` and `domain`, a force layout in the browser (repulsion between nodes, a spring
  on each edge, collision by radius, a pull toward the centre and toward a node's cluster), dependency-free and
  deterministic: it starts from positions the server computes from the node ids, runs a fixed number of steps
  before the first paint, and uses no random source, so one answer always draws the same picture. `flow` and
  `trace` keep the layered layout from `graph_diagram.py`, because their direction is the point, and draw it with
  the same circles, chips and interactions; a "Layout: map | layers" switch offers the other on any view.
- **Interaction.** Pan by dragging the background; zoom with the wheel, a pinch or the + and − buttons; "Fit"
  frames everything. Dragging a node pins it and the rest settle around it (double-click unpins). Hovering a node
  lights its neighbours and edges and dims the rest. Clicking selects it and opens the details panel. "Expand" adds
  a node's neighbours in place (`view=neighbours`), without redrawing what is there, up to the cap; "Hide" removes
  a node. The search box lights the drawn matches and, on Enter, asks for one that is not drawn. Nodes are
  reachable by keyboard (Tab and Enter), and the map has a text alternative: the outline of §3.
- **Attributes.** The details panel shows a node's properties as text: its kind, label, `path:line`, key or
  signature, repository, index commit and age, degree in and out by edge kind, and the count of its `exact` and
  `heuristic` edges; for a route its method and template, for a repository its files, routes, packages and links
  by grain, for a link its eight checked values. Its actions open the node's flow, module or trace and copy its
  key. The panel reads `GET /api/graph/node?id=`, which takes a store node id of a kind a click may draw
  (Decision 45), and shows only structured, cleaned values: no doc text, summary, comment or model-written answer,
  and of a sibling only its link row, as K6 allows today. A repository's and a link's values (which have no key the
  browser may hold) arrive inside the `/api/graph` answer as structured, cleaned `attrs` on the node, and the panel
  reads them from there; "Expand" and the node route are offered only on a node that has a key.
- **Patterns.** "Colour by" kind, repository, directory or cluster. A cluster is computed in `graph_diagram.py`
  (directories by default; a deterministic label propagation over the drawn edges on request), drawn as a soft
  hull with its name. The legend's toggles hide node kinds and edge kinds, and three switches light the hubs (the
  top tenth by degree), the cycles (strongly connected components of `imports` and `calls`, from the server) and
  the orphans.
- **Size.** SVG to 300 nodes (`MAX_NODES_LIMIT`); a map view's default cap rises from 60 to 150. Past the cap the
  cut is reported per cluster (K9e), not as one "and N more" node. Nothing past 300 nodes: no canvas renderer.
- **Saving the picture.** "Copy SVG", "Copy Mermaid" and "Download SVG". The download is a blob the browser builds
  from the drawn SVG when the user clicks; there is no server route for it and the server writes nothing, so K6's
  rule that the engine never writes a diagram to a file holds (Decision 24). Every label in the SVG is set as text, so
  the file carries no markup from a repository.
- **The workspace map.** `repos` is the first picture a workspace user sees: repositories sized by indexed files,
  coloured by whether they have a pack and by index age (from K9w), edges bundled per pair with their grains. A
  repository's details show its card's counts; "Open" switches the dashboard to that repository's Graph tab.

**K9e, on the map:**

- **`module` collapses, then expands.** A directory is a node, its edges are the sum of its files' imports, and a
  click on "Expand" (or `--expand <dir>`) opens it into its children in place. When a level still exceeds the cap,
  the cut keeps the nodes with the most edges and every edge between kept nodes, and shows what was cut as a count
  on its cluster.
- **`domain`, the business map.** Entities (K9a's `stores` targets and the ORM adapters' entity classes) are the
  nodes; an entity that holds or names another through a typed field has a `has` edge to it; and the routes,
  handlers, messages and repositories that read or write each entity hang off it, collapsed per kind until
  expanded. `--why` adds each entity's specifying doc as a node, so the picture runs from a requirement to the
  data it governs. It is the map a person reaches for to see a system's business shape.
- **Optional:** `graph build --rev <branch-or-sha>` to index a commit that is not the base branch, so a developer
  can explore the branch they are on. Still git objects only; the store records the revision it holds.

### 7. Cost: in a run and through MCP (K9b, K9d)

- **In a prompt** (Decision 26): the define and plan steps get the card of the run's repository;
  a step whose task names an entry point, or whose changed paths contain one, gets that entry point's flow one level
  out and its `in` routes and tests as pointers; nothing deeper, and only confirmed links. All of it inside the
  existing `memory.context_max_tokens` (800), of which the card takes at most 250 (a constant, not a key; Decision
  26), ranked by `context_pack.py`, which already gates every identifier
  through `SAFE_ID`. Deeper answers are the agent's to ask for, through `graph flow` (§8), so the prompt stays small.
- **Through MCP.** The server gains `graph_flow` and `graph_card`. Every tool gains `format` (`outline`, the default
  for `graph_flow` and `graph_card`, or `json`). An `outline` reply is capped at `REPLY_MAX_LINES` (200, an engine
  constant) and ends in `cut: N more lines`, since an agent pays for every token of a reply; a `json` reply is never
  cut, so it stays the CLI's whole output, parseable and bounded by each command's own caps (Decision 46). Every
  tool gains an optional `repo` (a workspace member's id or label, as `graph status --all` prints it) so a session
  opened at a workspace can follow a flow into a sibling. The CLI gains no flag for it: the server resolves `repo` to
  exactly one indexed member (an id first, else a label exactly one member has) and runs the same subcommand with
  that member's main checkout as its repository and `graph_workspace.settings_for(member)` as its graph settings,
  never the sibling's pack (§0, as K3a reads a sibling). A sibling's store is opened as hostile input, as
  `graph_workspace` opens it, and only an indexed member is reachable (Decision 47). Inside a run, a `repo` other
  than the run's own is refused, and the tools read the pinned snapshot and links only, as today.
- **Build cost.** `calls`, `inherits` and `handled_by` edges are added beside `references`, so the store grows and every
  run copies it at its start. The store gains an index on edges by destination and kind, so `in` walks are indexed
  lookups. Budgets are in Success criteria 10 and 11.

## Commands

```bash
agentflow graph flow TARGET [--direction out|in] [--depth N] [--max-nodes N] [--all-edges] [--why] [--include-tests] [--json]  # K9b
agentflow graph diagram flow TARGET [--direction out|in] [--depth N] [--max-nodes N] [--json]                                 # K9b
agentflow graph card [REPO] [--json]                                                                                         # K9b (K9d adds links)
agentflow graph links propose [--json]                                                                                       # K9d
agentflow graph links confirm N [N ...]                                                                                      # K9d
agentflow graph links export|import FILE                                                                                     # K9d
agentflow graph diagram module [TARGET] [--expand DIR ...] [--max-nodes N] [--json]                                          # K9e
agentflow graph diagram domain [TARGET] [--why] [--max-nodes N] [--json]                                                     # K9e
agentflow graph build [--rev REV]                                                                                            # K9e
```

A flow's `TARGET` is any entry-point key (`http:`, `grpc:`, `msg:`, `screen:`, `cmd:`, `job:`), a symbol, a file or
a node id. `graph diagram domain` takes an entity, a table or a client-state symbol.

`graph flow`, `graph card` and `graph links propose` are read-only and allowed to read-only roles in a run
(`agents.graph_allow`, only for a command `graph_cmd_ok` passes). `graph links confirm|import` and `graph build`
write, so they refuse inside a run, as `build` does; `confirm` and `import` write the user file through
`config_edit.py`'s user-file writer only. The MCP server gains `graph_flow` and `graph_card`, and every
tool gains `format` and `repo` (§7).

The dashboard (K9v) adds `GET /api/graph?view=neighbours&target=ID` (one node's neighbours, for "Expand") and
`GET /api/graph/node?id=ID` (the details panel), both read-only, both taking only an id the drawn answer holds, and
the JSON of `/api/graph` gains each node's `degree` and `cluster` and each edge's `kind`, `count` and `cycle`. The
pickers read `GET /api/graph/choices?list=repos|dirs|entries|targets|entities[&repo=ID]`; `entries` carries the
roots, the "Start from code" group and the "looked for" line of a repository with none. It is read-only and
reads the same live stores and gated links as `/api/graph`. `repo` must be an id the `repos` list holds. Each
list is capped (200 rows, with a count of the rest) and grouped, and each row holds only a node id or checked key,
a label cleaned by `graph_diagram.clean`, its group and short counts (files, routes, tests, index age). No
path or label from the browser is opened or echoed. K9v adds no config key and no CLI command.

Config keys (K9w), both user keys: `workspace.graph` gains a Settings field (it exists; the field is new) and
`workspace.graph_refresh` (`auto` | `off`, default `auto`) is new. Per the repository's rule each ships with a
Settings field in "Your settings", a `validate` check, a `tests/test_config_edit.py` case and a playbook §14 line. No
pack key is added.

## Contracts

API review, 2026-12-05. This section fixes the shapes the Design and Commands sections name. Everything in it is
additive to K6's interfaces and routes (K6 §1, §7) and to K8's tools (K8 §3, §4), except for the three changes the
Amendments section names (Decisions 47 to 49 record how the API review settled them). Two sets of contracts live in their plans and
are not repeated: the K9a fact records (`Ref.how`, `Route.handler`, `Bind`, `Wire`, `Convention`, `Action`), in the
K9a-cs and K9a-node plans' Interfaces (Decision 44), and K9w's (`graph_refresh.Status`, `graph_report.status_json`'s
`behind` and `dropped`, `graph_view.freshness()`), in the Interfaces of
`docs/plans/2026-12-05-agentflow-knowledge-graph-k9-agentflow-knowledge-graph-k9.md`.

Two audiences, two models. The dashboard's answers (C3) name nodes by the diagram's own ids (`n0`, `n1`, …), send a
store key only for a node K6 lets a click draw, and carry cleaned labels only. The CLI's and the MCP tools' `--json`
answers (C2, C4, C5) are for a person or an agent that will ask the next question, so they name nodes by store node
id (as `graph show` and `graph query` already do). Neither ever carries a node's `text`, a doc's prose, a summary or a
model-written answer.

### C1. The walk and the diagram (K9b, K9v, K9e)

```python
# graph_walk.py
VIEWS = ("repos", "module", "flow", "trace", "domain")   # "domain" from K9e; "neighbours" is a route view, not a walk (C3)
DIRECTIONS = ("out", "in")

@dataclass(frozen=True)
class Why:                 # one `--why` pointer (§3); pointers only
    kind: str              # "specifies" | "decision" | "item" | "run" | "contract"
    ref: str               # "path:line", a node id or a checked key; SAFE_ID-gated, at most 512 characters

# DNode gains, each with a default, so K6's callers and outputs are unchanged:
    path: str = ""         # the node's repository-relative path; "" for repo, link and more nodes
    line: int = 0          # its line, 0 when it has none
    repo: str = ""         # a sibling's graph_impact.label for a node a K9d continuation reached; "" here
    leaves: bool = False   # a step that leaves the repository ("-> leaves repository")
    branches: int = 0      # the binds or name-fallback branches the node fans out to ("3 bindings; showing 3")
    cut: int = 0           # children the depth or the cap cut, reported on this parent (§3)
    why: tuple[Why, ...] = ()
# DEdge gains:
    proposed: bool = False # a K9d proposal: drawn dashed and labelled `proposed`, never in a prompt
    count: int = 1         # the edges between one pair bundled into this one (K9v)
# Subgraph gains:
    direction: str = "out" # flow only; a DIRECTIONS value
    tests: tuple[str, ...] = ()  # "path:line" of the tests that reach the walked symbols, sorted, at most 20
    tests_total: int = 0   # all of them; tests are pointers in both directions and never become nodes

def flow(conn, root: Target, depth: int, max_nodes: int, links: LinkSet | None, here: str, *,
         direction: str = "out", all_edges: bool = False, why: bool = False,
         include_tests: bool = False) -> Subgraph
    # include_tests fills `tests` in `out`; `in` always fills it
def domain(conn, root: Target | None, max_nodes: int, *, why: bool = False) -> Subgraph   # K9e; None = all entities
def module(conn, root: Target, depth: int, max_nodes: int, *, expand: tuple[str, ...] = ()) -> Subgraph  # K9e

# graph_diagram.py
MAP_MAX_NODES = 150        # the default cap of the repos, module and domain views (K9v); flow and trace keep 60
CLUSTERS = ("dir", "links")  # "dir" is the default (Decision 24)
# Diagram gains: clusters: tuple[tuple[str, str, int], ...] (id "c0", cleaned label, nodes cut in it),
#   cluster: Mapping[str, str] (DNode.key -> cluster id), degree: Mapping[str, int],
#   cycles: frozenset[tuple[str, str]] (edges inside a strongly connected component of imports and calls),
#   seed: Mapping[str, tuple[int, int]] (start positions, a pure function of the node ids)
def build(sub: Subgraph, max_nodes: int = MAX_NODES, *, target: str = "", cluster: str = "dir") -> Diagram
```

`degree` counts the answer's own edges (the sum of `count` over the edges that touch the node), so it needs no
further query; the details panel (C3) gives the store's counts by edge kind.

### C2. The CLI's JSON (K9b, K9d)

`graph flow ... --json` prints one object (exit 0). A target that is `Missing` or `Ambiguous` prints what `graph
diagram` prints today, with or without `--json`: an `error:` line and, for an ambiguous one, its candidate node ids one
per line, on standard output, exit 1 (so K8's `isError` text is unchanged in kind):

```json
{"commit": "<12 hex>", "target": "<as typed, cleaned, 80 characters>", "direction": "out",
 "indexed": [{"repo": "", "commit": "1a2b3c4d", "indexed_on": "2026-12-05"}],
 "nodes": [{"id": "<store node id>", "repo": "", "kind": "route", "label": "<cleaned>", "path": "orders/api.py",
            "line": 40, "key": "http:POST:/orders", "layer": 0, "leaves": false, "branches": 0, "cut": 0,
            "why": [{"kind": "specifies", "ref": "docs/orders.md:12"}]}],
 "edges": [{"src": "<node id>", "dst": "<node id>", "dst_repo": "", "kind": "handled_by", "confidence": "exact",
            "proposed": false, "grain": ""}],
 "tests": ["tests/test_orders.py:10"], "tests_total": 4, "more": 0, "more_plus": false}
```

A node is named by `(repo, id)`: `repo` is `""` for this repository and a sibling's label for a node a confirmed link
reached. `key` is a checked entry-point key or `""`. `grain` is set on a cross-repository edge only (`package`,
`proto`, `http`, `grpc` or `message`). `why` is present only with `--why`. The text outline of §3 prints the same
answer.

`graph card [REPO] --json` prints:

```json
{"repo": "<label>", "commit": "<12 hex>", "indexed_on": "2026-12-05",
 "entry_points": [{"kind": "http", "owner": "<cleaned label of the declaring type, router or file>",
                   "rows": [{"id": "<node id>", "key": "http:POST:/orders", "path": "orders/api.py", "line": 40,
                             "tests": 2}], "more": 0}],
 "entities": [{"id": "<node id>", "label": "<cleaned>", "path": "orders/models.py", "line": 7,
               "docs": ["docs/orders.md:12"]}],
 "packages": ["<package name>"], "tests": 41,
 "calls": [{"repo": "<label>", "grain": "http", "count": 3, "indexed_on": "2026-12-01"}],
 "called_by": [{"repo": "<label>", "grain": "message", "count": 1, "indexed_on": "2026-12-03"}]}
```

`kind` is `http`, `grpc`, `msg`, `screen`, `cmd` or `job`. `calls` and `called_by` are K9d's, from confirmed links
only, and are `[]` before it. `--json` carries every row up to each list's cap with its `more` count; only the text
card and the prompt's card are cut to their token share (§7).

### C3. The dashboard's routes (K9v, K9e)

Every route below is reached through `dashboard.py`'s dispatch as K6's are (the token, the same-site check,
`refusal(ctx)`), has a scoped form under `/api/repos/<id>/`, reads the live store and the gated links per request,
writes nothing, and answers a refusal with the dashboard's error body `{"error": "<message>"}` under K6's status
rules: 400 for a refused parameter, 404 for no index or nothing found, 409 for `graph.enabled` off, `workspace.graph`
off or no links file. A parameter name not listed is refused (`unknown parameter <name>`), each listed one is sent
at most once unless the table says it repeats, and no value from the browser appears in a message.

**`GET /api/graph`** gains these parameters beside K6's `view`, `target`, `depth` and `max`:

| Name | Views | Value |
|---|---|---|
| `view` | | gains `domain` (K9e) and `neighbours` (K9v) |
| `target` | `neighbours`: required, a store node id of a kind `CLICKABLE` lists (Decision 45); `domain`: optional | 1 to 512 characters |
| `direction` | `flow` | `out` (default) or `in` |
| `expand` | `module` | a directory the answer holds; repeats, at most `graph_walk.EXPAND_MAX` times (a constant the K9e plan sets) |
| `why` | `flow`, `domain` | `1`; absent means off |
| `cluster` | `repos`, `module`, `domain` | `dir` (default) or `links` |
| `max` | all | 1 to `MAX_NODES_LIMIT`; default `MAP_MAX_NODES` for `repos`, `module`, `domain` and `neighbours`, else `MAX_NODES` |

A parameter sent to a view that does not take it is refused with `the <view> view takes no <name>` (K6's message
for `repos` and `target`, generalised). `view=neighbours` answers a diagram of the target and its direct neighbours,
one hop each way over every edge kind, and the page merges it into the drawn map by `key`.

The answer `as_json(d)` gains, all additive: per node `degree` (an integer) and `cluster` (a `clusters` id or `""`)
and `seed` (`[x, y]`, integers) and `attrs` (a flat object of cleaned, structured values, set only on a `repo` or
`link` node: a repository's counts, index commit and age, a link's eight checked values; `{}` elsewhere); per edge `kind`, `count`, `cycle` and `proposed` (`dashed` stays, true when the edge
is `heuristic` or `proposed`); and at the top `clusters` (`[{"id": "c0", "label": "<cleaned>", "more": 0}]`, `[]`
when the view has none), and, for `flow`, `direction`, `tests` and `tests_total`. `graph_diagram.CLICKABLE` gains
each store node kind K9 adds that a click can draw (the plans list them); `repo:` and `link:` keys still never reach
the browser.

**`GET /api/graph/node?id=ID`** takes `id` only (required, 1 to 512 characters): a store node id of a kind
`CLICKABLE` lists, the same ids `as_json` sends as a node's `key` (Decision 45); the server keeps no copy of a drawn
answer. An id of any other kind, a `repo:` or `link:` key included, is 400 `unknown node`, and the panel never asks
for one (their details are the node's `attrs`). Its 200 answer is the details panel's model, not
`graph_report.node_json` (which carries `text`):

```json
{"id": "<store node id>", "kind": "route", "label": "<cleaned>", "path": "orders/api.py", "line": 40,
 "key": "http:POST:/orders", "signature": "<cleaned, 80 characters, or \"\">", "repo": "",
 "indexed": {"repo": "", "commit": "1a2b3c4d", "indexed_on": "2026-12-05"},
 "degree": {"in": {"calls": 3}, "out": {"handled_by": 1}}, "confidence": {"exact": 3, "heuristic": 1},
 "route": {"method": "POST", "template": "/orders"}}
```

`route` is `null` for every other kind. A node of a drawable kind the store does not hold is 404
`no such node in the index`.

**`GET /api/graph/choices?list=NAME[&repo=ID]`**:

| Name | Value |
|---|---|
| `list` | required: `repos`, `dirs`, `entries`, `targets` or `entities` |
| `repo` | `dirs`, `entries`, `targets`: required, once; `entities`: optional, repeats (the multi-select; absent means every indexed repository); `repos`: refused. Each must be a row id the `repos` list holds (a `pack.repo_id`, as `/api/repos/<id>/` already uses), else 404 `no such repository in the workspace` |

```json
{"list": "entries", "groups": [{"label": "<engine text or a cleaned owner label>",
   "rows": [{"id": "<store node id, or a repo id in the repos list>", "key": "<checked key or \"\">",
             "label": "<cleaned>", "kind": "route", "inferred": false,
             "counts": {"files": 0, "routes": 0, "tests": 2}, "indexed_on": ""}]}],
 "more": 0, "looked_for": "<engine text, or \"\">"}
```

A `repos` row also carries `language` (the main one, or `""`), `has_pack` (a boolean) and `cluster`, the fields its
filters read; the page filters rows itself and asks again only when the list or the repository changes. The rows of
all groups together are capped at 200, and `more` counts the rest. `looked_for` is set only for an `entries` list
with no entry point.

```python
# graph_choices.py (pure; reads no file and no clock; the caller passes the open stores and the gated links)
LISTS = ("repos", "dirs", "entries", "targets", "entities")
ROWS_MAX = 200
def choices(name: str, stores: Mapping[str, sqlite3.Connection], links: LinkSet | None,
            members: Sequence[Member]) -> dict
# graph_view.py (dashboard.py writes the pair with its own _json, as K6's diagram() does)
def node(repo: Path, cfg: Config | None, query: Mapping[str, list[str]]) -> tuple[int, dict]
def choices(repo: Path, cfg: Config | None, query: Mapping[str, list[str]]) -> tuple[int, dict]
```

### C4. The MCP tools (K9b, K9d)

| Tool | CLI equivalent | Arguments |
|---|---|---|
| `graph_flow` | `graph flow TARGET [...]` | `target` (string, required), `direction` (`out` or `in`, default `out`), `depth` (integer 1 to 8, default 4), `max_nodes` (integer 1 to 300, default 60), `all_edges`, `why`, `include_tests` (booleans, default false) |
| `graph_card` | `graph card [REPO]` | none of its own: the CLI's `REPO` is the `repo` argument every tool gains |
| `graph_diagram` | `graph diagram VIEW [...]` | `view` gains `domain`; gains `direction` (`flow` only), `expand` (array of strings, `module` only, `_graph_path`-checked) and `why` (`domain` only, boolean) |

Every tool gains `format` (`outline` or `json`) and `repo` (string). `outline` is the text the CLI prints without
`--json`, and `json` is what K8 returns today. The default is `json` for K8's six tools, so their replies are
unchanged, and `outline` for `graph_flow` and `graph_card` (Decision 9).

```python
# graph_mcp.py
REPLY_MAX_LINES = 200   # an outline reply keeps this many lines, then one `cut: N more lines` line
# a json reply is the CLI's stdout byte for byte, never cut (Decision 46)
# repo -> one Member (graph_workspace; an id, else a label exactly one member has) -> that main checkout and
#   graph_workspace.settings_for(member); the CLI parser has no --repo flag (Decision 47)
```

A `repo` that names no indexed member, or a label more than one member has, is a tool error with the fixed text
`no such indexed repository in the workspace`; inside a run, any `repo` other than the run's own is a tool error with
the fixed text `cannot read another repository inside an agentflow run`. Neither echoes the value.

### C5. Links (K9d)

```python
# graph_topology.py (pure)
@dataclass(frozen=True)
class Evidence:
    kind: str     # "name" | "image" | "contract" | "message" | "grpc"
    ref: str      # the checked key, or the endpoint's name (a key path, service or cluster name), cleaned
    repo: str     # the label of the repository the evidence was read in
    path: str     # its repository-relative path
    line: int
@dataclass(frozen=True)
class Proposal:
    n: str        # the id `confirm` takes: sha256("<consumer> -> <provider>").hexdigest()[:6] (Decision 48)
    consumer: str # member labels, as a workspace.calls line names them
    provider: str
    evidence: tuple[Evidence, ...]
def propose(endpoints, members: Sequence[Member], links: LinkSet, calls: Sequence[str]) -> tuple[Proposal, ...]
    # a pair already in workspace.calls is never proposed; sorted by (consumer, provider)

# config_edit.py: the one writer of workspace.calls lines (the path save_user uses; no symlink followed)
def append_calls(lines: Sequence[str]) -> tuple[tuple[str, ...], tuple[str, ...]]   # (added, already there)
    # every line checked as layers.workspace_settings checks it, all or nothing; refused inside a run
```

- `graph links propose --json` prints `{"proposals": [{"n", "line": "web -> api", "consumer", "provider",
  "evidence": [{"kind", "ref", "repo", "path", "line"}]}], "more": 0}`, where `n` is the 6-hex id; the text form
  prints one line per proposal, led by its id, and its evidence under it.
- `graph links confirm N [N ...]` takes ids as `propose` printed them, not positions, so a background refresh
  (`workspace.graph_refresh: auto`) that changes the list between the two commands cannot make an id name a pair the
  user did not see. It writes all the named lines or none: an `N` the current list does not hold (or that two pairs
  of it share) is exit 2 with nothing written. It prints `added: <line>` or `already there: <line>` for each.
- `graph links export FILE` writes the user's `workspace.calls` lines, one per line, UTF-8, through `safeio`, and
  refuses a `FILE` that exists. `graph links import FILE` reads at most `IMPORT_MAX` (64 KiB), ignores blank lines,
  and refuses the whole file (exit 2, naming the first bad line by its number, never its text) when a line fails
  `layers.workspace_settings`' check or the result would pass `MAX_WORKSPACE_ENTRIES`. `confirm`, `import` and
  `export` all refuse inside a run (`cannot run inside an agentflow run`, exit 2).

### C6. Compatibility

- K6's `as_json` keys keep their meaning, K8's six tools answer as today when `format` and `repo` are absent, and
  `graph status --json` only gains keys (K9w). A reader that ignores unknown keys keeps working.
- `graph diagram flow` and the dashboard's flow view change what they draw (the K9b walk; Amendments), not their
  shape. The changelog records it, as Decision 32's route change.
- `agentflow/tests/fixtures/explain/*.txt` do not change: K9 adds no lane, step or condition.

## Project structure

```
agentflow/graph_refresh.py       pure rules of a refresh pass: which repositories, in what order, within what budget  (K9w)
agentflow/graph_refresh_run.py   the pass: its lock, the delta builds, the relink; started by the dashboard and queue  (K9w)
agentflow/layers.py              `workspace.graph_refresh` in USER_KEYS                                                 (K9w)
agentflow/config_edit.py         the two "Across repositories" fields (K9w); the append-only `workspace.calls` writer   (K9d)
agentflow/graph_model.py         Ref.how, Route.handler, Bind, Wire, Action, Convention, screen, state, table, command
                                 and job facts, EDGE_KINDS, their caps and check_facts rules                            (K9a, K9e, K9f)
agentflow/graph_bind_csharp.py   worker: C# DI registrations, mediator handlers and EF Core entity sets as wires        (K9a)
agentflow/graph_bind_script.py   worker: NestJS providers, CQRS handlers, TypeORM, Mongoose and Sequelize wires         (K9a)
agentflow/graph_python.py        how/bind facts for Python                                                              (K9c)
agentflow/graph_syntax_*.py      how/bind facts per language, one walker each                                           (K9a, K9c)
agentflow/graph_http_*.py        Route.handler; minimal APIs, Express/Fastify/Koa (K9a), Django (K9c); gRPC (K9d)
agentflow/graph_pages_csharp.py  MVC convention facts and actions, Razor Page models                                     (K9a)
agentflow/graph_razor.py         worker: .cshtml and .razor by line patterns (@page, @model, @inject, asp-* helpers)    (K9a)
agentflow/graph_screens.py       worker: Next.js page files, React Router, Angular and Vue route tables                 (K9a)
agentflow/graph_schema.py        worker: SQL migrations, schema.prisma, Laravel migrations; tables and foreign keys      (K9e)
agentflow/graph_entry.py         pure: the adapter table of commands and jobs per language                              (K9f)
agentflow/graph_coarse.py        PHP rows: routes, plain pages, commands, Eloquent, Doctrine, Blade, includes            (K9p)
agentflow/graph_bind.py          pure rules and tables of the binding, ORM and messaging adapters                       (K9a, K9c, K9d)
agentflow/graph_resolve.py       handled_by, calls, inherits, binds, stores, renders; the name fallback; convention
                                 and area routes; message matching; entity-table joins                                  (K9a, K9d, K9e)
agentflow/graph_walk.py          flow: handler start, edge kinds, direction, fan-out, tests, why                        (K9b)
agentflow/graph_report.py        the text outline of `graph flow` and `graph card`                                      (K9b, K9d)
agentflow/graph_store.py         the edges(dst, kind) index                                                             (K9b)
agentflow/graph_topology.py      pure matcher of endpoints, message and gRPC keys to repositories; `propose`            (K9d)
agentflow/graph_gateway.py       worker readers of route tables, compose, Helm, config URLs                             (K9d)
agentflow/graph_mcp.py           graph_flow and graph_card tools; `format` and `repo` on every tool                     (K9b, K9d)
agentflow/context_pack.py        the card and the one-level flow in `{context}`                                         (K9b)
agentflow/graph_diagram.py       degree, clusters, cycles, bundled edges, seed positions (K9v); flow shaping (K9b);
                                 module collapse, cut by degree, the domain view (K9e)
agentflow/graph_view.py          view=neighbours, /api/graph/node and /api/graph/choices                                (K9v)
agentflow/graph_choices.py       pure: the pickers' lists (repositories, directory tree, entry points by owner,
                                 flow-in targets, entities), inferred roots, the "looked for" line; grouped,
                                 cleaned and capped                                                                     (K9v, K9e)
agentflow/dashboard_ui/graph_map.js  the map: force layout, drawing, pan, zoom, drag, hover, expand, filters, panel     (K9v)
agentflow/dashboard_ui/graph.js  the tab's bar, views and the details panel over graph_map.js; index age             (K9v, K9w, K9b, K9e)
```

New code follows the engine's split: a pure rule module beside the code that acts on it, reads no clock, and is
tested in isolation. Nothing here imports a third-party package; only the worker imports tree-sitter.

## Testing strategy

- **Synthetic fixtures only.** One small repository per focus language (an entry point declared by attribute or
  decorator and one registered in code, a handler, a service behind an interface with one or two implementations
  registered through the language's DI, a mediator-dispatched request, a repository over an ORM entity, one outbound
  HTTP call, one published message and one consumer, a doc that specifies the endpoint, and tests that reach it) with
  a hand-written `expected_flow` file, and a three-repository workspace (a gateway config, a client service, a
  backend that consumes the client's message and serves its gRPC call) for K9d. Repositories with no API have
  fixtures of their own: an ASP.NET Core MVC site (convention routes, a Razor Page, a view with `@model` and a
  form), a Next.js app and a React Router app (screens, components, a Redux slice, a typed `fetch`), an Angular
  app's route table, a migrations-only schema (SQL and Prisma), a PHP site (Laravel routes, a plain page, an
  artisan command, an Eloquent model, a migration), and a library with no entry point. Names are invented;
  `test_portability.py`'s `DENYLIST` stays green and no real project's name appears in the engine or its fixtures.
- **Flow tests compare edges, not pictures.** For each fixture, the labelled flow's edges are the expected set. A
  test fails on a missing `handled_by`, a `calls` edge to the wrong overload, a sibling endpoint's callee in the
  flow (the defect today), a flow that stops at an injected interface the wiring binds, or an `exact` edge that should
  be `heuristic`.
- **Entry points without an API.** Each such fixture's pickers list its pages, screens or commands, and its
  expected flow starts there: the MVC page reaches its view, its model and its API call; the screen reaches its
  components, its state and, in the workspace fixture, the backend handler over the confirmed link; every PHP edge
  is `heuristic`. The library lists only roots and "Start from code", with the "looked for" line. A screen key never
  matches an HTTP call. A convention template that is not a literal, or a custom `IRouteConvention`, makes no route and is counted; a
  literal `MapAreaControllerRoute` template makes the area's routes.
- **Why and tests.** `--why` on the fixture's endpoint names the specifying doc section; `in` lists the fixture's
  tests; neither puts any doc or test text in its output beyond the pointer.
- **Facts are checked like any facts.** `check_facts` has a case per new field: over-cap, wrong type, a non-identifier
  name, a missing field in a cached row from before K9 (cached rows must still load and re-extract).
- **Resolver tests are table-driven:** receiver `self`, a typed field, a typed parameter, a static call, an inherited
  method, an ambiguous name (no edge), an unresolved type (stays `references`). The name fallback: in plain
  JavaScript a unique name gives one `heuristic` edge, three give a three-way fan-out, four or a stoplist name give
  none, and the same call in TypeScript with a declared type or in C# never falls back.
- **The user-file writer.** `links confirm` and `links import` append each new line once, print it, skip a line
  already there, refuse a symlinked user file and refuse inside a run; a second import of the same file writes
  nothing.
- **Refresh tests (K9w).** A pass with nothing moved runs one `rev-parse` per repository and builds nothing; a moved
  base builds that repository's delta and relinks it; a pass stops at its repository and time budget and the next one
  continues oldest first; a pass inside a run, or with `workspace.graph_refresh: off`, does nothing; a repository with
  no pack is built and nothing is written in it; two passes never run at once.
- **Hostile input.** A fixture with a route registration naming an enormous handler chain, a binding cycle, a
  registration that names itself, an interface with hundreds of implementations, a topic name that looks like a
  credential, an endpoint config with a credential-looking value and an IP address, and a gateway file with an alias
  bomb. Each yields a bounded result, no stored host, address or secret, and a note.
- **No machine detail leaks.** A test walks every `nodes`, `edges` and link row built from the K9d fixtures and fails
  on an absolute path, a hostname, an IP address or a port.
- **The map (K9v).** In `test_dashboard_js.py`, with node and no DOM: the layout is deterministic (one answer, the
  same positions twice); on fixtures of 17, 60, 150 and 300 nodes no two circles overlap after the first paint's
  steps, and 300 nodes lay out in under a second; edges between one pair bundle into one line with every label;
  the neighbourhood of a hovered node is its edges' far ends; filters and "Colour by" give the expected sets; a
  click routes by kind as today. In Python: `as_json`'s degree, clusters and cycles on small graphs; `view=neighbours`
  and `/api/graph/node` refuse an id the answer does not hold without echoing it, and the panel's JSON holds no doc
  text, summary or answer and, for a sibling, only the link row's checked values. `/api/graph/choices` returns
  each list grouped, cleaned and capped. It refuses a `repo` the `repos` list does not hold, without echoing it.
  A sibling's rows carry only checked values. In `test_dashboard_js.py`, the pickers' filter and facets give the
  expected rows, a URL builds the same choice it was made from, and a URL value the lists do not hold is
  dropped. "Download SVG" builds its blob in the browser and calls no server route. A scan of `graph.js` and
  `graph_map.js` fails on `innerHTML`, `insertAdjacentHTML` or an attribute name built from server text.
- **MCP.** `format: outline` returns the outline the CLI prints; a reply over its cap ends with the cut line; `repo`
  reaches an indexed sibling, refuses an unknown or unindexed one without echoing it, and refuses any other
  repository inside a run.
- **Frozen things stay frozen.** The golden `agentflow explain` files are unchanged (the graph is off in that pack);
  K2's context pack, K3's impact groups and K8's six tools with no new argument return what they returned before for
  every query that does not name a new kind.
- **Run the suite as the repository's rules say:** touched files while working, the full suite and
  `uvx ruff@0.17.4 check .` before each PR.

## Boundaries

Always: read facts and the store, never repository code; mark every inference `heuristic`; build labels with
`graph_diagram.clean` and identifiers with `SAFE_ID`; keep a flow bounded and say what it cut; make a new edge kind
additive; give a prompt pointers, never repository prose; set every label on the map as text.

Ask first: any new edge kind beyond the six; a config key beyond `workspace.graph_refresh`; reading a new file family
in the worker; letting a proposed link into a prompt; a new cross-repository grain beyond `message` and `grpc`
(a shared-table grain is a later proposal, Open Question 10).

Never: store a host, address, port, scheme or absolute path from a repository's configuration; let a pack declare
cross-repository links; follow a `$ref`, include or URL while reading a topology file; add a project-specific rule,
name or naming convention to the engine; claim a flow is complete; run, import or evaluate repository code; refresh
an index inside a run.

K9 touches `graph_model.py`, the worker's readers, `layers.py` (K9w's user key) and `agents.graph_allow`.
`graph_worker.py`'s readers parse untrusted bytes, and `agents.py` and `layers.py` are on the security overlay's list,
so the plans for K9w, K9a, K9c and K9d add `security-and-hardening` and the `security-auditor` agent.

## Success criteria

Measured on the fixtures, by the tests above:

1. **The defect is fixed.** `flow` from a route reaches that route's handler and what it runs, and contains no
   sibling endpoint's callee.
2. **Precision and recall of a labelled flow.** Per focus language: a share of the `exact` `calls` and `handled_by`
   edges in a flow are in its expected set, and a share of the expected edges are found (`heuristic` ones count as
   found, and are reported separately). The K9a-cs plan sets the shares from a first fixture pass (Open Question 9),
   and K9a-node's plan sets its own; 90% and 80% are only the starting guesses.
3. **`in` is the inverse of `out`.** For every edge in a fixture's labelled flow, a walk `in` from its target reaches
   its source.
4. **Fan-out is shown, not guessed.** An interface with N implementations yields N branches, each `heuristic` unless
   the wiring names one.
5. **Wiring is followed.** In each focus language's fixture, a flow from the controller or route passes through the
   injected interface and the mediator dispatch to the implementation and handler the wiring names.
6. **Requirement and tests are reachable.** `flow --why` from the fixture's endpoint names its specifying doc section,
   and `flow --direction in` from its entity lists the endpoint and the tests that reach it.
7. **Cross-repository continuation.** In the fixture workspace, a flow from the client's entry point crosses the
   gateway into the backend's handler over HTTP, gRPC and a published message once each pair is confirmed, and stops
   at the repository's edge, labelled `proposed`, before it is.
8. **The `module` view past the cap keeps all edges between its kept nodes** and reports what it cut.
9. **Nothing machine-specific is stored or printed** (the leak test passes), and the same fixtures build to the same
   rows on a second machine.
10. **A repository with no workspace, no gateway and no other repository** still gets K9w's refresh of its own index
    and slices K9v, K9a, K9b (with the card), K9c, K9e, K9f and K9p in full, and K9d degrades to "no links known".
11. **Fresh without a hand.** With `workspace.graph` and `workspace.graph_refresh: auto`, a fixture workspace whose
    base commits move is indexed at the new commits after a bounded number of passes, with no `graph build` typed.
12. **Cost.** A fixture-scale build with K9 stays within 20% of its K8 time and store size; `graph flow` and an `in`
    walk over a 50,000-node store answer in under a second on a laptop; the MCP `graph_flow` outline of a fixture
    flow is at most a third of its JSON's size (the timings are measured, not asserted in CI; the sizes are tested).
13. **The map is readable.** The fixture workspace's `repos` view draws with no overlapping circles, every edge's
    label on the picture, one line per pair, and the same positions on every load; the same holds for a 150-node
    `module` view of the agentflow fixture.
14. **Attributes are one click away.** Every drawn node opens a details panel with its kind, location, repository,
    index age and degree by edge kind, and every action in it reaches the view it names.
15. **Nothing has to be typed.** Every view of the fixture workspace (each repository's module map and card, a
    flow out from each of its entry points, a flow in to each entity, the domain map of each entity) is reachable
    with the pickers alone, and a copied URL opens the same view.
16. **Every repository has somewhere to start.** In the fixture workspace, the MVC site, the front end, the PHP site
    and the library each offer entry points or roots, and a flow from each one's first entry point reaches its
    expected set. The front end's flow crosses into the backend.
17. **A domain map needs no ORM adapter.** The migrations-only fixture draws its tables with a `has` edge per foreign
    key. The front end draws its client state. The PHP fixture draws its Eloquent models joined to their tables, as
    `heuristic`.

Observed on the two real indexes of the Assumptions, not gating:

- The share of routes with a `handled_by` edge, the share of symbols with at least one `calls` edge, and the mean
  flow size at depth 4 (a flow larger than the cap on most routes means the edge kinds are too coarse and the slice
  is not done). On the .NET workspace, the share of flows that stop at an unbound interface.
- On the 17-repository workspace: the `repos` map against today's column (Assumption 13), and whether a person can
  name its three most-depended-on repositories and its clusters from the picture alone.
- On the 17-repository workspace: store size before and after K9, the run start's delta and copy time against
  `graph.build_timeout_s`, and the time of a full refresh spread over passes.
- On runs before and after K9b (`signals.py` and `agentflow scorecard`): `turns_to_first_edit`, `context_tokens` and
  `questions_to_human`. K9 should lower the first and not raise the second past its budget.

## Amendments to the proposal

Section 7 ("the diagrams") and K6's decision that a command is a flow target by its handler symbol stay; a route is a
flow target by its `handled_by` symbol from K9b, and `graph diagram flow` draws the K9b walk instead of K6's file-based
one (the K6 view's roots were a route's whole file, Assumption 3). The proposal's relation list gains `handled_by`,
`calls`, `inherits`, `binds`, `stores` and `renders`, and its key families gain `screen:`, `cmd:`, `job:` and
`table:`. `graph show` for a symbol lists them. K3c's statement that a call's
`references` edge goes "from the file node to the route node" stays; K9d adds the continuation beside it. Section 10
("Freshness")'s dashboard delta is built by K9w, under the user's `workspace.graph_refresh`. Section 13's MCP server
gains `format` and `repo`. Three earlier decision records change, and their specs stay as they are (completed records
are not edited afterwards; Decision 49): K3c's decision 1 and amendment 6 keep `workspace.graph` off the Settings page
"because it widens what crosses", and §0 puts it on the page (a repository with no pack has nowhere else to hold the
key; Assumption 10); K8's q3 says no tool takes `json` because `--json` is always on, and §7 makes `outline` the
default of `graph_flow` and `graph_card` (Decision 9); K8 §4 says the server adds no cap, filter or gate and a reply
is exactly the CLI's, and §7 adds an `outline` reply cap and `repo` (Decisions 46 and 47). K6's dashboard drawing (boxes on a layer grid) is replaced by K9v's map; K6's views,
routes, label cleaner and Mermaid text stay, and its rule that a diagram is never written to a file holds: the map's
"Download SVG" is the browser's, not the engine's. The playbook's §14 gets the two user keys, §17 the refresh, and §18 a "Following a flow"
section in K9b and a "Topology and messages" section in K9d. §5's and C5's "the `repos` view and a flow draw proposals
dashed and labelled `proposed`" is narrowed by the K9d-topology spec (`docs/agentflow-issue-146-proposal.md`, Decision 64):
only the `repos` view draws a proposal, and a flow keeps `-> leaves repository` for a call no declared row covers.

## Decisions

All decisions below were confirmed in grilling on 2026-12-05, when the proposal was approved.

1. **Additive, not a replacement.** `calls` sits beside `references`. Cost: more edges. Benefit: K2, K3 and K8
   consumers and the tests-to-code mapping change not at all.
2. **Resolution is static and typed where it can be.** No type checker; declared types and constructors only.
3. **No third-party layout or drawing library in the dashboard** (K6's stance, kept; revised 2026-12-05). The map's
   force layout is a small dependency-free module in the browser, because dragging, expanding in place and hiding
   need a layout that moves; it is deterministic, so it is testable like the server's. The layered layout stays in
   `graph_diagram.py` for `flow`, `trace` and the Mermaid text. Collapse and the 300-node cap keep SVG enough.
4. **Bindings, entities and messages come from adapters selected by imports**, never from names. A
   one-implementation interface is the only convention-free default, and is `heuristic`.
5. **Topology sources store names, never addresses.** The machine-independent part of a configuration is its names.
6. **Proposals are views, confirmation is the gate.** The existing `workspace.calls` stays the only thing that lets a
   link of any grain (`http`, `grpc`, `message`) into a prompt.
7. **`flow` is the one entry point to the new capability**, in CLI, MCP, diagram and dashboard, with `in` and `out`.
   No second "trace" vocabulary (K6's `trace` is traceability from a backlog item).
8. **Refresh is on when the workspace graph is on (revised 2026-12-05).** `workspace.graph_refresh` defaults to
   `auto`: a user who turns the workspace graph on wants current indexes, and a pass whose bases have not moved costs
   one `rev-parse` per repository. `off` is there for a machine where builds must be manual. It is a user key, not a
   pack key, because it governs repositories that may have no pack.
9. **A flow is an outline first.** Text and JSON are the primary forms; the picture is a view over them, and the MCP
   tools answer in the outline by default.
10. **Language order (decided 2026-12-04, revised 2026-12-05):** C#, then TypeScript and JavaScript (Node) in K9a;
    Python, then Java, then Go in K9c. The focus languages are C#, TypeScript, JavaScript, Python and Java; Go comes
    after them. PHP and the other coarse-only languages stay `references` until a parser exists. The order is a
    delivery order, not a design bias: the model, the resolver and the adapter tables are language-neutral, and each
    language's own fixture and expected flow gate its release.
11. **Names stay ASCII (decided 2026-12-05).** The identifier check is a security boundary between repository bytes
    and prompts, and the languages to support are English-named code. K9 does not widen it; a name with any other
    character is dropped with a note, as today. Another script is a later proposal, if a user needs it.
12. **Bindings ship with their language.** A slice that adds a language adds its DI, mediator and ORM adapters in the
    same slice, so its flows do not stop at the first injected interface. K9a carries C# and Node's; K9c Python's,
    Java's, then Go's.
13. **Freshness comes first.** K9w ships before K9a, because every later slice's value is read from the indexes it
    keeps current.
14. **Business meaning reaches a prompt as pointers.** `--why`, the card and the context pack point at the spec,
    decision, item and tests; they never quote them. The agent reads the file. This keeps the boundary between
    repository bytes and prompts where K2 put it.
15. **The map comes early (decided 2026-12-05).** K9v draws today's facts, so it ships right after K9w and before
    any new fact: a person sees the graph well before the facts deepen, and each later slice adds kinds and edges
    to a picture that already works. The map shows structured, cleaned values only; prose stays out of the
    dashboard's graph as it stays out of prompts.
16. **An entry point is anything a user or a scheduler starts (decided 2026-12-05).** Pages and screens ship in K9a
    with the C# and TypeScript facts, commands and jobs in K9f. A server-rendered page is an HTTP route with a
    `renders` edge, because a browser reaches it over HTTP. A client screen has its own key family (`screen:`), because
    no HTTP call reaches it. A repository with none still has inferred roots and "Start from code", so no repository
    shows an empty flow view.
17. **The schema is a domain source of its own (decided 2026-12-05).** Tables and foreign keys come from migrations
    and schema files, which name a system's data more reliably than code does and need no ORM adapter. The ORM's
    entity joins its table when the mapping is written. Client state is the domain of a front end.
18. **PHP gets a flow before it gets a parser (decided 2026-12-05).** K9p reads PHP's routes, pages, commands,
    entities and views with line patterns, every edge `heuristic`, so a PHP site is not blank. A parser is a later
    proposal (Open Question 1).
19. **Untyped calls fall back to the name, narrowly (decided 2026-12-05).** Only plain JavaScript and unannotated
    Python, only for a name at most 3 methods share and not on the stoplist, always `heuristic` and drawn as fan-out.
    A flow that stops at its first hop is worse than a dashed branch a reader can discount.
20. **The engine writes `workspace.calls` for the user (decided 2026-12-05).** `links confirm` and `links import`
    append through `config_edit.py`'s user-file writer, the one place that writes the user file. Printing a line to
    paste would be no safer and easier to get wrong.
21. **Convention routes are read where they are literal (decided 2026-12-05).** `MapControllerRoute`,
    `MapAreaControllerRoute` and `MapDefaultControllerRoute`; a custom convention or a computed template is counted,
    never guessed.
22. **A message name with no shared package is a proposal (decided 2026-12-05).** Teams copy contracts; the match is
    shown dashed and confirmed like any pair, and nothing unconfirmed reaches a prompt (Decision 6).
23. **K9a is two PRs (decided 2026-12-05).** K9a-cs, then K9a-node, each with its own version bump, fixtures and
    security review; K9b needs only K9a-cs.
24. **The map can be saved by the user (decided 2026-12-05).** Copy SVG, Copy Mermaid and a browser-built Download SVG;
    the server writes nothing. SVG only, to 300 nodes; clusters default to directories, with "cluster by links" a
    switch.
25. **Measure, then set the refresh budget (decided 2026-12-05).** The K9w plan's first task measures a pass on the
    17-repository workspace; until then the budget is a provisional constant, never a config key. The K9w plan was approved without the measurement, so K9w ships the provisional constants and this decision stays open until a measurement replaces them.
26. **The card has a share, not a budget of its own (decided 2026-12-05).** `memory.context_max_tokens` stays 800 and
    the card takes at most 250 of it; a raise waits for `context_tokens` and `turns_to_first_edit` after K9b.

Decisions 27 to 44 were confirmed in grilling on 2026-12-05, while planning K9a-cs
(`docs/plans/2026-12-05-agentflow-knowledge-graph-k9a-cs.md`) and K9a-node
(`docs/plans/2026-12-05-agentflow-knowledge-graph-k9a-node.md`).

27. **Wiring and convention routes are fact records of their own.** `Wire`, `Convention` and `Action` sit beside
    `Ref.how`, `Route.handler` and `Bind`, so each record keeps one meaning and one cap.
28. **N implementations give N `heuristic` branches.** Up to `MAX_SAME_NAME`, none past it; a registration's `exact`
    edge sits beside them, and K9b shows declared bindings first. This reconciles §4 with Success criterion 4.
29. **Cross-file scope lookups accept a staleness gap.** A supertype's member, an entity set's type and a
    `_ViewImports` `@using` are resolved in their own file's scope; a change to only a third file waits for a full
    build. Documented in `graph_resolve` and exempted, by name, in the wanted-keys test.
30. **C# adapters are selected by the library's names.** Implicit global usings make an import gate miss most
    projects; K3c's controller rule is the precedent. Never a project's names (Decision 4 holds).
31. **A Razor Page answers `ANY`; a Blazor `@page` is a screen.** `http:ANY:<path>`, `handled_by` each `On<Verb>`
    handler; `screen:<path>` with an empty method.
32. **An untemplated MVC action loses its `/` route.** It gives an `Action` fact and is reached by convention
    expansion; a visible change, recorded in the changelog.
33. **The name fallback is for `.js`, `.jsx`, `.mjs` and `.cjs` files only**, receiver calls only, against class
    methods only; TypeScript never falls back.
34. **JSX makes `renders` only.** No `references` edge, so K2 and K3 consumers read what they read now.
35. **Prisma waits for K9e.** Its models are not TypeScript symbols; TypeORM, Mongoose and Sequelize get `stores` in
    K9a.
36. **TypeScript and JavaScript adapters are selected by imports.** Imports are explicit there, and `Repository` or
    `Model` are too common as a project's own names.
37. **A router is a name the file makes or receives typed.** A library factory's result, a parameter typed with the
    library's instance type, or a Fastify plugin's first parameter; an untyped plugin elsewhere is not read. Express
    `app.route()` chains are read; Next.js route handlers are a later addition.
38. **A TypeScript or JavaScript decorator route is handled by the method it names**, `exact`, before the line rules:
    NestJS stacks more decorators than any window covers.
39. **Next.js `pages/` files need a `next` import or a data-function export**, because SPAs have `src/pages` too;
    `[x]` segments are `:`, route groups and slots are dropped, private folders give no screen.
40. **A lazily loaded screen has no `handled_by`.** A reader never follows `import()`.
41. **Plain JavaScript's member types come from `new` only.** JSDoc is a later addition.
42. **One barrel hop.** A name imported through an `index` re-export is followed one level (`BARREL_DEPTH = 1`),
    under Decision 29's gap.
43. **Two new refs also make `references` edges:** a C# attribute's name and a TypeScript or JavaScript `extends` or
    `implements` name. Decision 1 keeps consumers working; it does not freeze K1's misses.
44. **The plans' decisions live in this spec.** The K9a plans cite these decisions and do not amend the spec at build
    time.

Decisions 45 to 49 were confirmed on 2026-12-05, in the answers to the API review (Contracts section), each as
recommended.

45. **The browser names a node by a store id of a kind a click may draw.** `GET /api/graph/node` and
    `view=neighbours` take it, K6's rule that no `repo:` or `link:` key reaches the browser holds, and `CLICKABLE`
    grows by K9's store kinds. A repository's and a link's details travel as cleaned `attrs` in the `/api/graph`
    answer, and Expand is offered only on a node with a key. Cost: no click walks again; the routes stay stateless.
46. **Only an `outline` MCP reply is capped.** `REPLY_MAX_LINES` (200) lines, then `cut: N more lines`. A `json` reply
    is the CLI's whole output, parseable, bounded by each command's own caps, so K8's six tools answer as today.
47. **`repo` reaches a sibling in the MCP server, not in the CLI.** The server resolves it to one indexed member and
    runs the same subcommand over that member's main checkout with `graph_workspace.settings_for(member)`, never
    the sibling's pack. The fixed refusals in C4 apply unchanged.
48. **`graph links confirm` takes a pair-derived id.** The first 6 hex characters of the SHA-256 of
    `<consumer> -> <provider>`, printed by `propose`; a changed list cannot shift it, and an id the current list does
    not hold writes nothing. `confirm` stays tied to a proposal, so it never writes a pair the user did not see.
49. **Changes to earlier records are named here, not edited there.** `workspace.graph` on the Settings page (K3c),
    `outline` as a tool default (K8 q3) and the `outline` reply cap and `repo` (K8 §4) are listed in "Amendments to
    the proposal"; the K3c and K8 specs stay as the completed records they are.

## Open Questions

All 21 questions are resolved: 1 to 16 in grilling on 2026-12-05, and 17 to 21 in the API review of the same day.
They are kept as a record of what was asked.

**Resolved (2026-12-05, API review, each as recommended)**

- **Q17 — How the browser names a node.** Store node ids of a kind `CLICKABLE` lists, for both
  `GET /api/graph/node` and `view=neighbours`; repository and link details are `attrs` in the `/api/graph` answer
  (Decision 45; §6 Attributes, C3).
- **Q18 — The MCP reply cap.** Only `outline` replies, `REPLY_MAX_LINES` = 200, ending in `cut: N more lines`; `json`
  is never cut (Decision 46; §7, C4).
- **Q19 — How `repo` reaches a sibling.** The server resolves it and uses `graph_workspace.settings_for(member)`; the
  CLI gains no flag and the sibling's pack is never read (Decision 47; §7, C4).
- **Q20 — What `N` in `graph links confirm` names.** A 6-hex id derived from the pair, not a position (Decision 48;
  §5, C5, Commands).
- **Q21 — Three earlier decision records this spec changes.** Named in "Amendments to the proposal", with the K3c and
  K8 specs left unedited (Decision 49).

Questions 1 to 16, resolved in grilling:

1. **Resolved: PHP's parser.** K9a is C#, TypeScript and JavaScript; K9c is Python, Java, then Go (Decision 10). PHP
   is read by patterns in K9p (Decision 18). A PHP parser (a pinned tree-sitter package, a reviewed change) is its own
   proposal after K9c, opened when K9p's fixture shows what the patterns miss.
2. **Resolved: dropped names are reported.** `graph status` prints one line counting them by reason, and the Graph
   tab's freshness line shows it; no config key (§0).
3. **Resolved: a narrow name fallback for untyped calls** (Decision 19, §2): plain JavaScript and unannotated Python
   only, at most 3 matches, a stoplist, `heuristic`, drawn as fan-out.
4. **Resolved: `links confirm` writes the user file** through `config_edit.py`'s user-file writer, and `links import`
   uses the same writer (Decision 20, §5).
5. **Resolved: entry points** are routes, gRPC methods, consumers, pages and screens (K9a to K9d), commands and jobs
   (K9f), PHP's (K9p), and inferred roots for the rest (Decision 16). Convention routes are read where their
   template is a literal, area routes included; a custom `IRouteConvention` is counted, no route (Decision 21).
6. **Resolved: the prompt budget** stays 800 tokens, with the card capped at 250 (Decision 26, §7).
7. **Resolved: tests in a flow** as proposed: `out` hides them unless `--include-tests`; `in` lists them as pointers.
8. **Resolved: generated code gets nothing new.** `graph.exclude` and `.gitignore` as today; the gRPC reader keys on
   the generated base class's name. Header-marker detection is a later addition if fixtures show clutter.
9. **Resolved: precision and recall targets** are set by each K9a plan from a first fixture pass (Success criterion 2).
10. **Resolved: a shared-table grain is a later proposal**, starting from a proposal-only match that needs a confirm.
    The index stores no connection, so it cannot tell the same database from the same table name.
11. **Resolved: a message type-name match with no shared package is a proposal** (Decision 22, §5).
12. **Resolved: K9a is two PRs**, K9a-cs then K9a-node (Decision 23).
13. **Resolved: the refresh budget is measured** in the K9w plan's first task; provisionally 2 repositories or 30
    seconds per pass (Decision 25, §0).
14. **Resolved: Copy SVG, Copy Mermaid and Download SVG**, the download built by the browser (Decision 24, §6).
15. **Resolved: no canvas renderer.** SVG to 300 nodes; collapse, clusters and filters keep a view under it.
16. **Resolved: clusters default to directories**, with "cluster by links" as a switch.

## Next step

Approved 2026-12-05. Plan K9w in `docs/plans/<date>-agentflow-knowledge-graph-k9w.md` with
`security-and-hardening` (it adds a user key in `layers.py`); its first task measures a refresh pass on the
17-repository workspace (Decision 25). K9v shares no file with K9w but `graph.js` (the index age) and adds no key, so
it can be planned beside it with `frontend-ui-engineering`. Then K9a-cs and K9a-node, each its own plan, also with `security-and-hardening`, as they change the worker's extractor
schema. Before the K9a-cs plan, measure, on a C# and a TypeScript repository, the share
of routes whose handler the "innermost Def or the next one" rule finds, the share of routes registered in code
(minimal APIs, Express) that no reader sees today, and the share of controller calls that go through an injected
interface or a mediator.
