# Spec: knowledge graph slice K3c — routes in code and HTTP links

Status: approved (2026-11-30; four decisions asked in the spec session, see "Decisions"; built in 3.26, see "As built in K3c")

Amended by `docs/agentflow-issue-145-proposal.md` (constants, one local, one helper call and same-repository wrappers for C# and TypeScript/JavaScript).

Slice K3c of `docs/agentflow-knowledge-graph-proposal.md` (status `approved`). That proposal is the design, and this
spec does not repeat it. The model, the worker, the delta build, the `.gitignore` rule and the store are K1's and K1b's.
The context layer, the pinned snapshot and `{context}` are K2's. The workspace, the offer and the ask, the linker,
`links.sqlite`, `graph impact`, the "Used outside this repository" group and the PR section are K3a's
(`docs/specs/agentflow-knowledge-graph-k3a.md`). The `route` node, the template grammar, the `http:` keys of OpenAPI
documents and the proto rows are K3b's (`docs/specs/agentflow-knowledge-graph-k3b.md`). They stay as built.

K3b's "K3c, sketched" is the starting point. This spec settles:
- which attributes and decorators declare a route, in which five frameworks, and how a route's prefix is found;
- which client calls are a consumer's want, in which six languages, and how a path expression becomes a template;
- the rule that matches a call to a route, which is shared by the repository's own edges and by the links across
  repositories;
- the user key `workspace.calls`, which gates every HTTP row, and how the linker uses it;
- what the existing views show of it, and the "Routes in the changed paths" group that K3b's decision 5 left to K3c.

Where this spec differs from the proposal's text, from K3a's or from K3b's, the difference is listed under
"Amendments".

## Objective

After K3b a run is told which sibling repositories import its packages, modules and proto files. It is told nothing
about who calls its HTTP API. A change to a controller's route, which a sibling's frontend or service calls, is planned,
reviewed and opened as a pull request without anyone being told about that caller. Inside one repository it is no
better: `graph impact` cannot say which tests or frontend files call a changed route. K3c changes both:

- **HTTP callers across repositories are named.** When the user declares that `web` calls `api` (`workspace.calls`), a
  file of `web` with a client call whose literal path matches one of `api`'s routes is a row. It appears in `graph
  impact`, in the plan and review steps' "Used outside this repository" group, and in the PR body's "Cross-repository
  impact" section with its ready command. All of this goes through K3a's code, with one new grain, `http`.
- **Routes in code are indexed.** An ASP.NET, Spring, FastAPI, Flask or NestJS route is a `route` node with the same
  `http:` key an OpenAPI operation has. `graph query`, `graph show` and the context pack find it as they find K3b's.
- **Callers in the repository are named too.** A call that matches a route of its own repository is a `references`
  edge marked `heuristic`. So "Used here" in `graph impact`, and the context pack, list the test and the frontend file
  that call a changed route.
- **A changed contract is visible even with no caller.** `graph impact` lists the HTTP and gRPC routes defined in the
  changed paths, whether or not a caller is linked.

Who it is for: the developer whose services call each other over HTTP, and anyone who wants to know which tests and
clients exercise a route.

Not in K3c:
- imperative routers: Express, Fastify, Go's `net/http` mux and its routers, ASP.NET minimal APIs (`app.MapGet`),
  Starlette's `Route` lists and Spring's functional `RouterFunction` (proposal decision 13). A later slice can add them
  if a real workspace needs them;
- a prefix declared outside the file that holds the route: `include_router(prefix=…)`, `register_blueprint(…,
  url_prefix=…)`, `setGlobalPrefix`, `RouterModule`, `MapGroup`, `server.servlet.context-path`, a conventional
  `MapControllerRoute` template. The suffix join (section 4) is built to work without them;
- a path that is not written in the call: a URL from a config value, a constant of another file, a builder chain
  (`UriComponentsBuilder`), an OpenAPI-generated client's methods. A constant declared in the same file is not
  followed either;
- gRPC calls in code (generated stubs). gRPC consumers keep K3b's proto rows;
- GraphQL, WebSocket and server-sent-event routes, and the `google.api.http` transcoding that K3b left out;
- a call's own literal crossing repositories. A row carries the consumer's path and line and the provider's route key,
  and never the consumer's literal (section 6);
- any new event or signal, and any change to `graph.share`.

## Assumptions

1. **Off means unchanged.** With `graph.enabled` off and `workspace.graph` off, nothing of K3c runs. With the graph on
   and no route or call in a repository, every prompt and PR body is the same as K3b's, except that the store's facts
   may carry an empty `calls` list. With `workspace.graph` on and no `workspace.calls` line, no HTTP row exists.
2. **A declared dependency is the gate for HTTP, as a package dependency is for a module.** An HTTP call has no import
   and no manifest entry behind it, so nothing in either repository says that one calls the other. A common path
   (`/health`, `/users/:`) would otherwise link every pair of services. The user says which repository calls which
   (`workspace.calls`, a personal key, never a pack's), and a row exists only for a declared pair. This keeps K3a's
   rule that nothing links without a declared dependency.
3. **Inside one repository no gate is needed.** A repository is one unit of work, and a call that matches its own route
   is a fair lead for "who uses this". The edge is `heuristic`, so no rule of the harness depends on it (the proposal's
   non-goal "no compiler-grade call graph").
4. **The parsers already see what is needed.** Python's `ast` keeps decorators and call arguments. The tree-sitter
   grammars keep attributes, annotations, decorators, template literals and interpolated strings. The walkers skip
   attribute and annotation arguments today, because a literal there can be any value (K1's as-built items 4 and 8:
   no literal value reaches the store). K3c reads such an argument only when it is a route or call path, and keeps it
   only when it passes the template grammar after the token rule (section 1).
5. **The first build after upgrading parses every file of the seven languages it reads.** The extractor versions of
   `python`, `typescript`, `tsx`, `javascript`, `csharp`, `java` and `go` move, so their cached facts are extracted
   again (K1's rule). That costs about as much as a first build. A run's start may not finish it within
   `graph.build_timeout_s` (K2's as-built item 16), so the playbook says to run `agentflow graph build --all` once
   after upgrading. `markdown`, `manifest`, `proto`, `openapi` and the coarse languages are not parsed again.
6. **Coarse facts hold no route and no call.** A file read `coarse` (a missing grammar, or a language outside the six)
   provides no `http:` key and wants no `call:` key. Line patterns cannot tell a route attribute's argument from any
   other string.

## Design

### 1. Facts, keys and the token rule

`graph_model` gains:

- `ROUTE_METHODS`, `HTTP_METHODS` plus `ANY`. `ANY` stands for a route that takes every method (an ASP.NET `[Route]`
  with no verb, a Spring `@RequestMapping` with no `method`, a NestJS `@All`) and for a call whose method is not
  written as a literal. An `http` route from code, and a call, carry a method from `ROUTE_METHODS`. K3b's OpenAPI
  reader still writes only `HTTP_METHODS`.
- a `Call` record, `(method, path, line, how)`, and a `calls` field on `Facts` (at most `MAX_CALLS`, 5,000).
  - `method` is in `ROUTE_METHODS`, and `path` passes `route_path_ok`.
  - `how` is `client` (an imperative call) or `declared` (a method of a declarative client interface, section 3).
  - `check_facts` reads a cached record with no `calls` key as `()`. For a new reply `calls` is required, as every
    other field is.
- `EXTRACTOR_VERSIONS`: `python` `3`, `typescript`, `tsx` and `javascript` `3`, `csharp`, `java` and `go` `2`.

**The token rule.** Before a literal path is written as a template, each of its literal segments that could be a
secret becomes a parameter (`:`): a segment of 16 characters or more that holds both a letter and a digit, and any
segment of more than 40 characters. `/services/T0123/B0456/XyZ8…` (a webhook URL's token) is kept as
`/services/T0123/B0456/:`, and `/v1/users/2024-01` is kept as it is. A segment that holds a hole is judged piece by
piece between its holes (as built, item 22): `{team}xoxb4711…` becomes `:`, and `:.json` stays. The rule applies to
routes and calls alike, in the worker, before `check_facts`, and a route node's signature prints such a segment `{}`
(item 23).

**Keys** (what `graph_resolve.provided` and `wanted` add; the `provides` and `wants` tables are unchanged):

| Source | Provides | Wants |
|---|---|---|
| an HTTP route in code (section 2) | `http:<METHOD>:<template>`, `METHOD` from `ROUTE_METHODS`, as K3b's OpenAPI keys | |
| any HTTP route (code or OpenAPI) | `httpseg:<s>` for each literal segment `s` of its template, lower-cased | |
| a call (section 3) | | `call:<METHOD>:<template>`, and `httpseg:<s>` for each of its last 8 literal segments, lower-cased |

A literal segment is one that holds no `:`. `httpseg:` keys exist only so that a delta build re-resolves the right
files (section 5). They never enter an offer, an ask or a row. A `call:` key is never provided by any file, so every
call stays in its repository's ask (section 6), whether or not a route of its own repository matches it.

**Nodes.** A route from code is a `route` node as K3b defines it: id `<repo>:route:<path>#<key>`, named by its key,
trust `code`, with a `contains` edge from its file. Its record's `name` is the handler's name (a function or method
name), and its node's signature is `<handler>: <METHOD> <template as written>` (`read_greeting: GET
/v1/greetings/{name}`), K3b's as-built item 7 with the handler in the place of the operationId. Its text is the first
line of the handler's docstring or doc comment, when the extractor already reads one, else empty. A call is not a node.

### 2. Routes in code

Each framework's routes are read by the extractor that already reads its language. Its walker runs in the worker, as
before. A route is kept only when its file passes the framework's **gate**, which keeps a same-named decorator of
another library from becoming a route.

| Framework | Gate (in the file) | Prefix (same file only) | Route |
|---|---|---|---|
| FastAPI | an import of `fastapi` | `<name> = APIRouter(prefix="…")` at module level | `@<name>.get("…")` and `post`, `put`, `delete`, `patch`, `head`, `options`, `trace`; `@<name>.api_route("…", methods=[…])` |
| Flask | an import of `flask` | `<name> = Blueprint(…, url_prefix="…")` at module level | `@<name>.route("…", methods=[…])` (no `methods`: `GET`); `@<name>.get("…")` and the other verbs |
| NestJS | an import from `@nestjs/common` | `@Controller("…")` on the class (a string; `@Controller()` gives none) | `@Get("…")`, `@Post`, `@Put`, `@Delete`, `@Patch`, `@Head`, `@Options`; `@All` is `ANY`; no argument is the prefix alone |
| ASP.NET Core | a class with `[ApiController]`, or a class whose name ends `Controller` | `[Route("…")]` on the class | `[HttpGet("…")]` and `HttpPost`, `HttpPut`, `HttpDelete`, `HttpPatch`, `HttpHead`, `HttpOptions`; `[AcceptVerbs("…", …)]`; a `[Route("…")]` on the method with no verb is `ANY` |
| Spring MVC and WebFlux | an import from `org.springframework.web.bind.annotation`, on a class or interface that is not a declarative client (section 3) | `@RequestMapping("…")` on the type (`value` or `path`) | `@GetMapping("…")` and `PostMapping`, `PutMapping`, `DeleteMapping`, `PatchMapping`; `@RequestMapping` with `method = RequestMethod.X` or a list of them, and with none it is `ANY` |

Rules that hold for all five:

- **Literals only.** A route's path is a string literal, or a `+` concatenation of string literals (Java, C#). A named
  constant, an f-string, an interpolated string, or any other expression is not read: that route is dropped and
  counted (`routes_skipped: <n>`). A path argument may be positional or named (`path=`, `rule=`, `value=`,
  `template:`). A list of paths (`@GetMapping({"/a", "/b"})`, NestJS `@Get(["a", "b"])`, several class
  `[Route]`s) gives one route for each, at most 8 a declaration, and at most 16 routes a handler after the prefixes
  are joined.
- **Joining.** The prefix and the route's path are joined with one `/` between them. A route with no path is the prefix
  alone, and with neither it is `/`. In ASP.NET, a method template that starts with `/` or `~/` ignores the class
  prefix. A handler's methods are the route's methods, one route each (`methods=["GET", "POST"]` gives two). A method
  named in a literal is upper-cased, and one outside `ROUTE_METHODS` drops the route.
- **Parameters.** Each framework's parameter is written `:`, as K3b's `{name}` is:
  - `{id}`, `{id:int}`, `{id?}`, `{id=5}`, `{*rest}` and `{**rest}` (ASP.NET, Spring, FastAPI, Refit);
  - `<id>` and `<int:id>` (Flask);
  - `:id` (NestJS).

  An optional parameter gives one route, with the parameter's segment in it. A template with anything else outside
  the grammar (`*`, `**`, a regular expression that holds `/`, `(`, `{` or `}`) drops the route with a count.
- **Tokens.** ASP.NET's `[controller]` is the class name without its `Controller` suffix, and `[action]` is the method
  name. A route with `[area]`, or any other token, is dropped with a count.
- **Names.** An attribute or annotation is matched by its last name, with a C# `Attribute` suffix removed
  (`Microsoft.AspNetCore.Mvc.HttpGetAttribute` is `HttpGet`). A decorator's receiver may have any name in Python. In
  TypeScript the decorator must be the name imported from `@nestjs/common`, an alias included.
- **Lines.** A route's line is the line of its handler's first decorator, attribute or annotation.

### 3. Calls in code

A call is a consumer's want: a client call whose path argument is a **path expression** (below), or a method of a
declarative client interface. Every call is `heuristic`. A file passes a language's gate, or its calls are not read.

| Language | Gate (in the file) | Calls |
|---|---|---|
| Python | an import of `requests`, `httpx`, `aiohttp`, `fastapi.testclient` or `starlette.testclient` | `<expr>.get(…)` and `post`, `put`, `delete`, `patch`, `head`, `options`, with the path as the first argument or `url=`; `<expr>.request("<METHOD>", …)` |
| TypeScript, JavaScript | none for `fetch`; else an import of `axios`, `ky`, `@angular/common/http` or `supertest` | `fetch(…)`, with `method` read from a literal options object (none: `GET`; not a literal: `ANY`); `<expr>.get(…)` and the other verbs |
| C# | none | `<expr>.GetAsync(…)`, `PostAsync`, `PutAsync`, `DeleteAsync`, `PatchAsync`, `GetStringAsync`, `GetStreamAsync`, `GetByteArrayAsync`, `GetFromJsonAsync`, `PostAsJsonAsync`, `PutAsJsonAsync`, `PatchAsJsonAsync`, `DeleteFromJsonAsync`; `new HttpRequestMessage(HttpMethod.<Verb>, …)` |
| Java | an import from `org.springframework.web.client`, `org.springframework.web.reactive.function.client` or `org.springframework.test.web.servlet.request` | RestTemplate's `getForObject`, `getForEntity`, `postForObject`, `postForEntity`, `postForLocation`, `put`, `delete`, `patchForObject`, `headForHeaders`, `optionsForAllow`, and `exchange(…, HttpMethod.X, …)`; `.get().uri(…)` and the other verbs, and `.method(HttpMethod.X).uri(…)` (RestClient, WebClient); MockMvc's `get(…)`, `post(…)` and the other verbs |
| Go | none: the receiver is the name `net/http` or `net/http/httptest` is imported as | `http.Get(…)`, `http.Head(…)`, `http.Post(…)`, `http.PostForm(…)`; `http.NewRequest(<method>, …)`, `http.NewRequestWithContext(ctx, <method>, …)`, `httptest.NewRequest(<method>, …)`, with `<method>` a literal or an `http.MethodX` constant (else `ANY`) |

The test clients (`TestClient`, `supertest`, MockMvc, `httptest`, `WebApplicationFactory`'s `HttpClient`) are on the
list on purpose. They are how a repository tests its own routes, so they make the in-repository edges of section 5
name a route's tests.

**Declarative clients** (decision 3) are interfaces whose methods carry a path in the same kinds of annotations a route
does. Each of their methods is a call with `how: declared`, and never a route:

- Java: an interface with `@FeignClient` (gate: an import from `org.springframework.cloud.openfeign`). Its Spring
  mapping annotations are read as section 2 reads them, and `@FeignClient(path = "…")` and a type-level
  `@RequestMapping` are the prefix. `url` and `name` are not read.
- Java: an interface with `@HttpExchange` (gate: an import from `org.springframework.web.service.annotation`).
  `@HttpExchange("…")` on the type is the prefix. `@GetExchange("…")`, `PostExchange`, `PutExchange`, `DeleteExchange`
  and `PatchExchange` give the method, and `@HttpExchange(method = "…", url = "…")` on a method gives both.
- C#: an interface whose file has `using Refit;`. `[Get("…")]`, `[Post]`, `[Put]`, `[Delete]`, `[Patch]`, `[Head]`
  and `[Options]` are its methods. Refit's parameters are written `:` as in section 2.

A declared path is a literal, as a route's is (section 2).

**Path expressions.** An imperative call's path argument may be any of these:
- a string literal;
- a template literal (`` `${base}/users/${id}` ``);
- a Python f-string;
- a C# interpolated string;
- a Go `fmt.Sprintf` call with a literal format;
- a `+` concatenation of at most 16 operands.

The expression is read as literal text and **holes**: a `${…}` or `{…}` placeholder, a `%s`, `%d`, `%v` or `%q` verb,
and any operand that is not a literal. Then:

1. A leading `scheme://authority` is dropped, so no host, port or credential is stored. So is a leading hole (the base
   URL), and the text up to its first `/`.
2. Everything from the first `?` or `#` is dropped. A query string can hold a key.
3. A path with no leading `/` gets one (C#'s `client.GetAsync("api/users")`).
4. Each remaining hole is written `:`, also inside a segment (`/files/:.json`). A `{name}` written in the literal (a
   RestTemplate, MockMvc or Refit template) is a parameter, as in section 2.
5. The token rule (section 1) applies, then K3b's grammar. A path that fails it, or that has no literal segment, is
   dropped and counted (`calls_skipped: <n>`).

A call with no path argument, or whose argument is a plain variable, is not a call.

### 4. The match rule

`graph_http.py` is a new pure module (it reads no file and no clock), beside the code that acts on it. `match(call,
route)` decides whether a call may reach a route. Both the repository's own edges (section 5) and the linker (section
6) use it.

- **Segments, from the end.** The two templates are split on `/`, and their last segments are compared, then the ones
  before those, until the shorter template runs out. The shorter template must be a suffix of the longer one. So a
  route whose prefix is declared elsewhere (`include_router(prefix="/api")`) still matches a call that writes it, and a
  call whose base URL holds `/api` still matches a route that writes it.
- **Two segments compare equal** when they are equal ignoring ASCII case (ASP.NET and Spring route without regard to
  case), or when either is exactly `:`.
- **The floor.** The shorter template has at least 2 segments, and at least one compared position has a literal
  segment on both sides that is equal. So `/` and `/health` never match, and `/:/:` never matches anything.
- **Methods.** Equal, or either is `ANY`.
- **Ranking.** A call's matches are sorted by the number of segments compared (most first), then the provider's path,
  then the key. At most `ROUTES_PER_CALL` (10) are kept, and the rest are counted.

```python
def match(call_method: str, call_path: str, route_method: str, route_path: str) -> int:
    """How many segments the call and the route share from the end when the call may reach the route, else 0: the
    shorter template is a suffix of the longer, segments equal ignoring ASCII case or either is `:`, at least 2 of
    them, at least one literal on both sides, and the methods equal or either `ANY`. Pure."""
```

### 5. In the repository

- **Edges.** For each call of a file, `graph_resolve` looks up the files that provide one of the call's `httpseg:`
  keys (at most `HTTP_CANDIDATES`, 200 files, the rest counted), and keeps their routes that `match` accepts. Each
  kept route gets a `references` edge, marked `heuristic`, from the calling file to the route node, at the call's
  line. A file that calls its own route gets no edge.
- **Delta.** A match needs at least one equal literal segment, and its file then provides that segment's `httpseg:`
  key. So a change to a route re-resolves exactly the files that may call it, by K1's rule ("re-resolves exactly the
  files whose wanted keys a change touched"). A call looks up only its last 8 literal segments. A call with more than
  8 literal segments can therefore miss a route that matches it only on an earlier segment, until its own file is
  resolved again. That is accepted, and the count of such calls is a note.
- **"Used here"** (`graph impact`, K3a section 5) lists the files with an edge into a changed path. It now also counts
  an edge that ends at a route node of a changed file, as K3a's as-built item 16 counts one that ends at a symbol.
- **The context pack.** A route from code has K3b's route line, rebuilt from the checked key. `ANY` is shown as `ANY`,
  and each `:` as `{}`: `- toylib/api.py:12 route GET /v1/greetings/{} — defined here`. A calling file reaches the pack
  as a neighbour of a seed through its edge, as an importer does.

### 6. `workspace.calls` and the HTTP link

**The key.** `workspace.calls` is a user key (decision 1): a list of lines, each `<consumer> -> <provider>`, where each
name is a repository's label (its folder name, the label `graph impact` prints).

```yaml
workspace:
  graph: true
  calls:
    - web -> api
    - api -> billing
```

- `layers.workspace_settings` checks its shape:
  - at most `MAX_WORKSPACE_ENTRIES` lines;
  - each line is two names of `[A-Za-z0-9_.-]{1,64}` around `->`, with spaces around them allowed;
  - the two names differ.

  Any other value is a `LayerError` that names `workspace.calls`. A repeated line counts once.
- A pack that sets it gets a `validate` warning and the value is ignored, as `workspace.graph` is.
- It is not on the Settings page, for the same reason `workspace.graph` is not: it widens what crosses between
  repositories. Edit it in the user file. The pack form's existing `workspace` entry in `_PROTECTED_KEYS` covers it,
  and it is not added to `USER_FIELD_KEYS`.

**Resolving names.** `graph_workspace` resolves each line against the members it already lists. A name that matches no
member, or more than one, makes that line give nothing, and the relink records a fixed note: `workspace.calls: <line>
names no single repository of the workspace`, with the line cleaned. A line whose repositories are not both linked (the
share gate, K3a section 1) gives nothing, with no note. `graph status --all` lists each line with its verdict: `linked`,
`no such repository`, `two repositories have this name` or `not linked`.

**The offer and the ask.**
- `graph_store.offer` reads each `http:` key a file provides, from OpenAPI documents and from code, checked by a new
  `_http_key` (`http:`, a method from `ROUTE_METHODS`, and a template that `route_path_ok` accepts). It comes within
  `OFFER_MAX`.
- `ask` reads each `call:` key a file wants, checked the same way, with the lowest line of the file's calls with that
  key (`graph_link.call_lines`, read once a file, as `proto_lines` is).
- `link_digest` covers both.

**The link.** `graph_link.link` gains `http: bool`, and a fifth step after K3b's four:

5. **HTTP rows** (grain `http`), only when `http` is true. For each `call:` want of C, the `http:` keys of P that
   `match` accepts with at least 2 compared positions that are equal literals on both sides (as built, item 21: a
   matched provider key reveals the consumer's matched suffix, so one shared literal is not enough across
   repositories), ranked and cut to `ROUTES_PER_CALL`, give one row each:
   - provider P's file that provides the key, as the provider path and the package path;
   - the key, which is the provider's route key, not the consumer's call;
   - consumer C's file and the call's line;
   - confidence `heuristic`, always.

   A key that several of P's files provide (an OpenAPI document and a controller) gives one row for each file. Rows
   count toward K3a's `ROWS_PER_PAIR`, and the pair's note counts the calls cut by `ROUTES_PER_CALL`.

`graph_workspace._join` passes `http=True` for the pair (P, C) exactly when a resolved `C -> P` line exists.

**The pair records the gate.** A pair in `links.sqlite` gains a `calls` column (0 or 1), the `http` it was joined with.
A relink joins a pair again when either digest moved, or when its `calls` differs from what the lines now say. A links
file without the column (written before K3c, or a run's pinned copy) reads every pair as 0, so a run pinned before K3c
reads its file as it did. A change to `workspace.calls` takes effect at the next relink on the pair's side, and
`graph build --all` joins it at once (with no new commit, it parses nothing). A removed line takes effect at once
where rows are read (as built, item 24).

**The other K3a code** takes the grain with one rule each, as K3b's `proto` grain did:
- `graph_links.GRAINS` gains `http`;
- `graph_store.link_key_fits` checks an `http` row's key with `_http_key`;
- `graph_link.matching` treats an `http` row as a module row: a changed path matches it when it is the row's
  provider path;
- `graph_impact.row_text` writes `web/src/api.ts:12 calls GET /v1/users/{} (http, heuristic), from openapi.yaml`.
  The text is rebuilt from the checked key, with each `:` shown as `{}`.

The prompt group, the PR section, its ready command, `impact_listed` and the pinning take those rows with no other
change.

**What crosses.** An HTTP row carries what K3a's rows carry: a label, a path, a line, the provider's own key, a grain, a
confidence, a commit and a date. The consumer's call literal never leaves the consumer's store. No route node,
signature, handler name or docstring of a sibling is read for a row. K3a's Assumption 4 holds as written. The
provider's key does tell the provider the suffix of the consumer's call it matched, and the consumer's file path and
line reach the provider's prompts and PR body, which may be public while the consumer is private: hence the user's
own `workspace.calls` line, and the floor of 2 equal literal positions across repositories (as built, item 21), so a
broad route (`ANY /{x}/charges`) cannot learn the consumer's calls to a third service.

### 7. What the views show

- **`graph query`** finds a route from code by the words of its key and of its signature (its handler name, its
  template as written), as K3b's as-built item 7 made it for operations.
- **`graph show <path>`** of a file lists its routes, and its calls as `calls GET /v1/users/{} (line 12)`, rebuilt
  from the checked key. `graph show` of a route node lists its callers in the repository.
- **`graph status`** counts route nodes as before, and gains `calls <n>` when above 0. `--json` always carries
  `"calls"`.
- **`graph impact`** gains a third group, "Routes in the changed paths" (decision 4). It lists each HTTP and gRPC route
  (from code, OpenAPI or proto) that a changed path defines, read from this repository's store (the pinned snapshot
  inside a run), rebuilt from its checked key: `- GET /v1/greetings/{} (toylib/api.py:12)`. It is shown with
  `workspace.graph` off too. It holds at most 20 lines, then "and N more", and its last line says that a caller in
  another repository is listed above only when `workspace.calls` declares it. `--json` gives the same routes, uncut up
  to 500. The group is not in any prompt or PR body.

## Security

K3c reads more of the bytes the worker already parses, and it opens one new channel: the consumer's path and line of
an HTTP call, told to the provider's run. The rules, each tested:

- **The worker is unchanged.** Routes and calls are read by the existing walkers (`ast`, and the tree-sitter walkers in
  the worker), under the worker's time and memory limits, and their replies go through `check_facts`. Nothing is
  evaluated, imported or followed: no constant is resolved, no URL is fetched, no prefix is read from another file.
- **No literal value reaches the store, except a path that passes the grammar.** A route's or call's path is kept only
  after the token rule and K3b's template grammar. The host, the port, the credentials, the query string and the
  fragment of a URL are dropped before anything is stored. Every other argument of an attribute, annotation, decorator
  or call is still skipped, as K1 and K1b skip it.
- **The gate is the user's, and it fails closed.**
  - An HTTP row needs `workspace.graph`, both shares not `none`, and a `workspace.calls` line that names exactly one
    repository on each side.
  - `workspace.calls` is a personal key, so a pack can neither set it nor read it into a run. A pack that sets it is
    ignored.
  - A name that matches two members gives nothing, so a planted folder with a sibling's name cannot take a row.
- **Only checked values cross, and only the provider's.** A row is K3a's eight checked values. Its key is the
  provider's own route key, and `link_key_fits` refuses a planted `http` row whose key is not of the grammar. A
  consumer's literal stays in the consumer's store.
- **The prompt sees only key characters.** The pack's route line, the row text, `graph show`'s call line and the
  impact group's route line are all rebuilt from checked keys, never from a stored signature, docstring or handler
  name.
- **Bounded work.** `match` is linear in the segments (at most 32). A call looks up at most 8 `httpseg:` keys and 200
  candidate files, keeps at most 10 routes, and a file holds at most 5,000 calls. The linker's HTTP step indexes the
  offer's routes once a pair by each of their literal segments, and a file's routes by their last segment, which only
  filters what `match` scores (as built, item 13); its work is bounded a pair, and its rows count toward `ROWS_PER_PAIR`.
- **Touched security paths:** `layers.py` (`USER_KEYS`, `workspace_settings`) is on the overlay's list
  (`overlays.security.when_paths`). The plan and the review use `security-and-hardening` and the `security-auditor`
  agent.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_http.py agentflow/tests/test_graph_python.py agentflow/tests/test_graph_syntax.py agentflow/tests/test_graph_syntax_csharp.py agentflow/tests/test_graph_syntax_java.py agentflow/tests/test_graph_syntax_go.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_model.py agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_build.py agentflow/tests/test_graph_link.py agentflow/tests/test_graph_impact.py agentflow/tests/test_context_pack.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_workspace.py agentflow/tests/test_graph_links.py agentflow/tests/test_graph_pin.py agentflow/tests/test_layers.py agentflow/tests/test_config_edit.py agentflow/tests/test_portability.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q   # before the PR
uvx ruff@0.17.4 check .
bin/agentflow validate
agentflow graph build --all && agentflow graph impact --path toylib/api.py   # by hand, with workspace.graph on and a calls line
```

`test_graph_http.py` is new. Every other file exists.

## Project structure

```
agentflow/graph_http.py        the match rule, the path-expression rules and the token rule (pure, new)
agentflow/graph_model.py       ROUTE_METHODS, Call, Facts.calls, the token rule's caps, check_facts, the extractor versions
agentflow/graph_python.py      FastAPI and Flask routes; requests, httpx, aiohttp and test-client calls
agentflow/graph_syntax.py      NestJS routes; fetch, axios, ky, Angular and supertest calls (TypeScript, JavaScript)
agentflow/graph_syntax_csharp.py   ASP.NET routes; HttpClient calls; Refit interfaces
agentflow/graph_syntax_java.py     Spring routes; RestTemplate, RestClient, WebClient and MockMvc calls; Feign and HttpExchange
agentflow/graph_syntax_go.py   net/http and httptest calls
agentflow/graph_resolve.py     http: keys from code, call: and httpseg: keys, the in-repository references edges
agentflow/graph_store.py       http: keys in the offer, call: keys in the ask, the digest, _http_key, link_key_fits
agentflow/graph_link.py        the HTTP rows (step 5), call_lines, matching
agentflow/graph_links.py       the http grain, the pairs' calls column (a file without it reads 0)
agentflow/graph_workspace.py   workspace.calls resolved against the members, the http flag per pair, the notes
agentflow/graph_impact.py      the http row text, "Used here" through route nodes, the routes group
agentflow/graph_report.py      calls in show and status, the calls lines in status --all
agentflow/context_pack.py      the route line takes ANY
agentflow/layers.py            workspace.calls in USER_KEYS, WORKSPACE_KEYS and workspace_settings
agentflow/config.py            the validate warning for a pack that sets workspace.calls
agentflow/tests/fixtures/workspace/   lib gains a FastAPI router and a TestClient test; app calls lib's OpenAPI
                               and FastAPI routes; stray calls lib's route with no calls line (no row)
docs/agentflow-playbook.md §14, §17, §18; ARCHITECTURES.md; CLAUDE.md; CHANGELOG.md; the proposal's rollout row and "As built" list
```

The fixture additions extend K3a's and K3b's tests' expected rows and leave their existing rows as they are. The
fixture packs and the golden `explain` files do not change.

## Code style

The repository's own: stdlib plus `pyyaml` in the engine, stdlib only in the worker's own modules (the tree-sitter
walkers keep their pinned grammars), type hints, a one-line imperative docstring that states the rule, and a pure rule
module beside the code that acts on it. `graph_http` is imported by the worker (the path rules and the token rule) and
by the engine (the match rule), so it imports only the stdlib and `graph_model`.

```python
def call_template(parts: Sequence[str | None]) -> str | None:
    """A call's path expression as a key template: `parts` is its literal text with None for each hole. The scheme
    and authority, a leading hole and the query are dropped, a leading `/` is added, each hole is `:`, and the token
    rule applies. None when no literal segment is left or the result fails `route_path_ok`. Pure."""
```

## Testing strategy

No test calls a model or GitHub. The extractor tests are source strings in, facts out. The workspace tests copy
`fixtures/workspace/` into temp git repositories, as K3a's and K3b's do, with a user file that holds `workspace.graph:
true` and `calls: [app -> lib]`.

- **The match rule:** a table of call and route pairs:
  - a suffix in each direction, equal templates, and case that differs;
  - `:` on either side, and `:.json` against `x.json`;
  - the 2-segment floor, a match with no equal literal, `/` and `/health`;
  - `ANY` on either side, and two different methods;
  - the ranking, and the cut at 10.
- **Path expressions**: each language's literal, template literal, f-string, interpolated string, `Sprintf` and
  concatenation give the expected template:
  - a base-URL hole is dropped;
  - a host, port and credentials are dropped (`https://u:p@h:8080/v1/x` gives `/v1/x`);
  - a query is dropped;
  - a hole inside a segment is kept;
  - a path of holes only is skipped and counted;
  - the token rule turns a 24-character token segment into `:` and keeps `2024-01`.
- **Routes**, for each of the five frameworks:
  - a class or module prefix is joined;
  - several paths and several methods give one route each;
  - each parameter syntax is written `:`;
  - `[controller]` and `[action]` are replaced, and `[area]` drops the route;
  - a method template with `~/` ignores the prefix;
  - `ANY` comes from `[Route]`, `@RequestMapping` and `@All`;
  - a constant or an f-string path is skipped and counted;
  - a file that fails its gate gives no route (a `@router.get` in a file with no `fastapi` import, a `@Get` not
    imported from `@nestjs/common`);
  - a route's line is its first decorator's.
- **Calls**, for each of the six languages: every listed client form gives a call with its method:
  - `fetch` with no options is `GET`, with a literal `method` is that method, and with a variable one is `ANY`;
  - `http.MethodPost` is `POST`;
  - a call in a file that fails its gate is not read;
  - a call with a variable path is not a call;
  - a Feign, an `@HttpExchange` and a Refit interface give `declared` calls and no route.
- **Model:** `check_facts` refuses a call of an unknown method or with a bad template, and an OpenAPI route with
  `ANY`. It reads cached facts with no `calls` key as `()`, and requires `calls` in a fresh reply.
- **Build:**
  - the first build after upgrading re-parses the seven languages' files and no `markdown`, `manifest`, `proto`
    or `openapi` file;
  - a second build parses nothing;
  - a delta that adds a route re-resolves the files whose calls share a literal segment with it, and only those;
  - a coarse file has no route and no call.
- **In the repository:** the TestClient test in `lib` gets a `references` edge to the `GET /v1/greetings/{}` route
  node, and "Used here" of `toylib/api.py` lists it. A call that matches no route gets no edge, and a file that calls
  its own route gets none.
- **Linker and workspace:**
  - with `app -> lib`, `app`'s `fetch` to `${API}/users/${id}` gives a row to `openapi.yaml`'s `GET /v1/users/:`,
    and its `requests.post` to `{BASE}/v1/greetings` gives a row to `toylib/api.py`'s `POST /v1/greetings`;
  - `app`'s `fetch("/invoices")` gives no row (one segment);
  - `stray`'s call to the same route gives no row (no line);
  - with the line removed, the next relink drops `app`'s HTTP rows;
  - with it added back, `graph build --all` joins them again with no parse;
  - a line naming a missing repository, or a name two members share, gives a note and no row;
  - `graph.share: none` on either side gives no row;
  - a links file without the `calls` column loads with every pair at 0;
  - `link_key_fits` refuses a planted `http` row whose key is not of the grammar;
  - `ROUTES_PER_CALL` and `ROWS_PER_PAIR` cut with notes.
- **Config:**
  - `layers.workspace_settings` takes good lines and refuses a line with no `->`, a bad name, the same name twice
    and too many lines;
  - a pack that sets `workspace.calls` gets a `validate` warning;
  - `test_config_edit.py`: the Your settings section never writes `workspace.calls`, and the pack form refuses it.
- **Views:**
  - the http row text appears in `graph impact`, in the plan and review group, and in the PR section with its
    ready command;
  - the routes group lists a changed file's routes, with `workspace.graph` off too, and is in no prompt;
  - a planted signature or docstring on a route node never reaches a prompt.
- **Unchanged:**
  - with no route and no call in a repository, K3b's prompts and PR bodies that the suite pins are byte-identical;
  - with no `calls` line, no `links.sqlite` holds an `http` row;
  - the golden `explain` files do not change, and `test_portability.py` passes.

## Boundaries

- **Always:**
  - the proposal's, K2's, K3a's and K3b's Boundaries;
  - read routes and calls in the worker's existing walkers;
  - keep a literal only when it is a path that passes the token rule and the grammar;
  - rebuild prompt and PR text from checked keys;
  - gate every HTTP row on a resolved `workspace.calls` line;
  - cap every list, and make every value past a cap a counted note;
  - bump the version and the changelog in the PR.
- **Ask first:**
  - reading a prefix, a constant or a base URL from another file or a config value;
  - adding an imperative router (Express, Go, minimal APIs);
  - linking HTTP across repositories with no declared line, or declaring lines in a pack;
  - putting `workspace.calls` on the Settings page;
  - adding the routes group to a prompt or the PR body;
  - letting a consumer's literal, or a route's signature or docstring, cross repositories.
- **Never:**
  - store a host, a port, a credential, a query string or a fragment;
  - store a literal that is not a route or call path;
  - evaluate, import or fetch anything a source file names;
  - read routes or calls from coarse facts;
  - change the golden `explain` files.

## Success criteria

1. **HTTP callers are named.** In the fixture workspace with `calls: [app -> lib]`, a run in `lib` that changes
   `toylib/api.py` lists `app`'s calling file and line in four places: its `plan` prompt's pack, its review prompts'
   pack, its PR body and `graph impact`. The same holds for a change to `openapi.yaml` and `app`'s `fetch`. `stray`,
   which calls the same route with no line, gets no row. With the line removed, or `workspace.graph` off, or
   `graph.share: none` on either side, none of the four lists an HTTP row.
2. **Routes in code are indexed.** A test source file for each of the five frameworks gives one `route` node for each
   path and method, with its joined prefix, its `:` parameters and its line. `graph query` finds each by a word of its
   path and by its handler's name.
3. **Callers in the repository are named.** `graph impact --path toylib/api.py` in `lib` lists the TestClient test
   under "Used here", and lists `GET /v1/greetings/{}` and `POST /v1/greetings` under "Routes in the changed paths",
   with `workspace.graph` off too.
4. **No secret is stored.** Calls to `https://user:pass@host:8080/v1/x?key=abc` and to a webhook URL with a
   24-character token leave neither the host, the credentials, the query nor the token in any store, any `graph show`
   output or any links file.
5. **The upgrade is bounded.** The first build after upgrading this repository parses only its Python, TypeScript,
   JavaScript, C#, Java and Go files (the `graph_built` counts show them), and a second build parses nothing.
6. **Off means unchanged.** The full suite passes, the golden `explain` files are byte-identical, and `ruff`,
   `validate` (0 warnings), `test_portability.py` and `test_packaging.py` pass.

## Amendments (to the proposal, to K3a and to K3b; recorded in the proposal's "As built in K3c" list when built)

1. **A route's method may be `ANY`** for a route from code and for a call (section 1). K3b's grammar holds only the
   eight methods, which OpenAPI documents still use.
2. **K3b's sketch is completed**:
   - Go joins the extractors whose version moves, for its `net/http` calls;
   - test clients are calls on purpose;
   - declarative clients (Feign, `@HttpExchange`, Refit) are calls and never routes (decision 3).
3. **A call matching a route of its own repository is an edge** (decision 2). The proposal's §5 table speaks only of
   matches across repositories.
4. **`graph impact` lists the routes in the changed paths** (decision 4), which K3b's decision 5 left to K3c. The group
   is in no prompt and no PR body.
5. **The token rule** (section 1) is new, and applies to every path K3c stores. K1 kept no literal value at all.
6. **`workspace.calls` is a user key off the Settings page** (decision 1), as `workspace.graph` is. The proposal's §11
   table gains its line.
7. **The pairs of `links.sqlite` gain a `calls` column**, which a file without it reads as 0 (section 6).

## Decisions (asked 2026-11-30, in the spec session)

1. **`workspace.calls` is a list of `<consumer> -> <provider>` lines** naming repositories by their label. A name that
   matches no member, or two, gives nothing and a note. (The question said the lines fit the Your settings form. The
   spec keeps the key off the page, as `workspace.graph` is, because it widens what crosses. That is the one point
   where the spec differs from the answer as it was put, and it is open to change at approval.)
2. **A call that matches its own repository's route is a `heuristic` `references` edge**, with no gate. A call is still
   asked of the siblings, because a suffix match is never proof.
3. **Declarative clients are read as calls**: Spring `@FeignClient` and `@HttpExchange` interfaces, and C# Refit
   interfaces. They are never routes.
4. **`graph impact` lists the HTTP and gRPC routes in the changed paths** in a third group, in no prompt and no PR
   body.

Settled in the spec, each with its reason in the section named. Change any of them at approval:

5. **Each framework and client library has a file-level gate** (sections 2 and 3). C#'s ASP.NET gate is the
   controller class, because `Microsoft.AspNetCore.Mvc` often comes from a global `using`.
6. **A prefix is read only in the route's own file**: a class-level attribute, or a module-level `APIRouter(prefix=)`
   or `Blueprint(url_prefix=)`. The suffix join stands in for the rest (section 2).
7. **The join is a segment suffix in either direction**, ignoring ASCII case, with `:` matching any one segment, a
   floor of 2 segments with at least one equal literal, and at most 10 routes a call (section 4).
8. **Every HTTP row is `heuristic`**, whatever parsed either side (section 6).
9. **A route's path is a literal or a concatenation of literals. A call's may hold holes** (sections 2 and 3).
10. **Coarse facts hold no route and no call** (Assumption 6).
11. **Imperative routers stay out**, as the proposal's decision 13 says, ASP.NET minimal APIs included.
12. **The numbers are starting values**, like the proposal's decision 18:
    - 5,000 calls a file;
    - 10 routes a call;
    - 8 paths a declaration and 16 routes a handler;
    - 8 `httpseg:` lookups and 200 candidate files a call;
    - 16 operands a concatenation;
    - the token rule's 16 and 40 characters.

No new event or signal. One new config key, `workspace.calls`, with its `validate` checks, its `test_config_edit.py`
case, its `_PROTECTED_KEYS` cover and its playbook §14 line.

## Open Questions

None open. Decision 1's note (the Settings page) is the one point to confirm at approval.

## As built in K3c (2026-11-30)

Where slice K3c, as built (release 3.26), differs from or adds to the text above. Items 1 to 7 are the amendments
above, as built; the rest are details that planning and implementation settled. The proposal's "As built in K3c" list
carries the same items. The final review's findings (the security audit) are added to both lists as they are settled.

1. **A route's method may be `ANY`** (amendment 1), for a route from code and for a call. `check_facts` refuses `ANY` on an OpenAPI route, which still carries only the eight methods.
2. **K3b's sketch is completed** (amendment 2): Go's extractor version moved for its `net/http` and `httptest` calls, the test clients are calls on purpose, and Feign, `@HttpExchange` and Refit interfaces give `declared` calls and never a route.
3. **A call matching a route of its own repository is an edge** (amendment 3): a `heuristic` `references` edge from the calling file to the route node, and none from a file to its own route. "Used here" in `graph impact` counts an edge that ends at a route node of a changed file.
4. **`graph impact` lists the routes in the changed paths** (amendment 4), with `workspace.graph` off too, in no prompt and no PR body. The group is always printed: `- none` when no changed path defines a route, then its closing line about `workspace.calls`.
5. **The token rule** (amendment 5) applies to every route and call path, in the worker, before `check_facts`.
6. **`workspace.calls` is a user key off the Settings page** (amendment 6). The proposal's §11 table has its row, and playbook §14 its line; playbook §17's list of the workspace keys names it.
7. **The pairs of `links.sqlite` gain a `calls` column** (amendment 7), which a file without it reads as 0.
8. **The readers are modules of their own.** The project structure put the routes and calls in `graph_python.py` and the `graph_syntax*.py` walkers. They are `graph_http_python.py`, `graph_http_script.py`, `graph_http_csharp.py`, `graph_http_java.py` and `graph_http_go.py`, each called by its walker in the worker, over `graph_http.py`, which also holds the shared `Found` record and its notes (`routes_skipped`, `calls_skipped`, `routes_cut`, `calls_cut`, and `calls_long` for the calls with more than 8 literal segments that section 5 said would be a note).
9. **An in-repository edge carries no line.** Section 5 put the edge "at the call's line", but an `Edge` has no line field, so the `references` edge from a calling file to a route node has none. A cross-repository row carries the call's line as section 6 says: the lowest line of the file's calls with that key (`graph_link.call_lines`).
10. **Candidate files are ranked before they are cut.** Inside the repository and in the linker alike, the files that provide one of a call's `httpseg:` keys are ranked by how many of those keys each provides (most first), then by path, and cut to `HTTP_CANDIDATES` (200); only their routes whose last segment can equal the call's (the same lower-cased, or either `:`) are scored with `match`.
11. **The in-repository cuts are silent, and bounded by work.** Section 5 said the candidate files past `HTTP_CANDIDATES` are counted, and section 4 that the routes past `ROUTES_PER_CALL` are. `graph_resolve.resolve` returns no notes (K1's `MAX_LOOKUPS` cut is silent too), so neither cut is counted anywhere in the repository. A new bound, `graph_resolve_routes.MAX_HTTP_WORK` (1,000,000 units a calling file: a provider path read, a candidate file visited, a route of a candidate read into its table, a route scored), stops matching the rest of that file's calls, silently, and keeps the edges already made. In the linker, the candidate files past `HTTP_CANDIDATES` are not counted either; the routes past `ROUTES_PER_CALL` are, in the pair's note (`<n> calls matched more than 10 routes`).
12. **The linker's HTTP step has a work bound.** `graph_link.HTTP_WORK` (1,000,000 units a pair: a route and its segments indexed, a bucket entry read, a candidate, a route scored, the index included) stops the step; the calls not matched by then give no row and are counted in the pair's note: `<n> calls past the work bound of 1000000 were not matched`. A known limit of recall: when many of a provider's files share a common segment (`api`, `v1`), a pair with many calls can reach the bound. The rows are capped at `ROWS_PER_PAIR` before they are merged, with the same output.
13. **The linker indexes the offer's routes by each literal segment** (the spec's Security section said "by their last literal segment"; its sentence now says what was built). Indexing by the last segment alone would miss a real suffix match: the call `/b/:` matches the route `/a/b/c`, whose last literal segment is `c`. Each literal segment of a route names the files that hold it, and a file's routes are kept in buckets by their last segment, which only filters what is scored and is exact with respect to `match`.
14. **A consumer's calls take what is left of the ask's budget.** `call:` wants are read in a second `graph_store.ask` query, after K3a's and K3b's wants, for what the needs and those wants leave of `ASK_MAX` (as `offer` reads routes last), so a consumer with many calls never crowds out its module and proto wants. The final review found the first build read them in one query on equal terms (security audit L6).
15. **`counts()["calls"]` is absent at 0.** `graph_store.counts` gives `calls` only above 0; the views read it with a default, so `graph status --json` always carries `"calls"` (0 when there is none) and the text line shows `calls <n>` only above 0, as section 7 says.
16. **What the readers do where the spec is silent:**
    - a C# interpolated string with no hole in a route attribute is read as a literal;
    - a `methods` list of 18 items or more is skipped whole, with one count, even when it would come to fewer methods without its repeats;
    - a router or controller prefix that is not a literal (`APIRouter(prefix=PREFIX)`, `@Controller(PREFIX)`, `[Route(Prefix)]`) gives no prefix, and it is not counted; the routes are kept without it;
    - a Java type with more than 64 modifiers loses its type-level prefix, and its routes are kept without it;
    - a method that is not a literal or a named constant in Python's `request(…)`, Java's `exchange(…)` and `.method(…)` and C#'s `new HttpRequestMessage(…)` makes no call at all, where section 1 says a non-literal method is `ANY`; JavaScript's `fetch` and Go's `NewRequest` give `ANY` as written;
    - a literal method that is not a verb (`"ANY"` included) drops the call in C#, Java and Go;
    - an escape in a string literal of a call is a counted skip in Go and a hole in Java;
    - a call's line is the line its invocation starts on in C#, and the line of its method name in Java (a chained `client\n    .get()` gives `.get`'s line).
17. **`graph_store.routes_at` applies its SQL `LIMIT` before the key checks**, so 501 or more planted route nodes that sort before the valid ones can hide those from the routes group; they are counted in its "and N more". It is bounded, and a planted node never reaches the output.
18. **`graph query` takes a query's words as alternatives**, as K1's search does. `graph query read_greeting --kind route` gives the handler's route first, and also the other `greeting` route and the OpenAPI operation whose summary says "Read"; `graph query greetings --kind route` gives exactly the two FastAPI routes (success criterion 2, `test_query_finds_a_code_route_by_its_handler_and_its_path`).
19. **The walker tests run on the `exact` worker fixture.** The plan named a `syntax_lang` fixture that does not exist, so the TypeScript, C#, Java and Go readers' tests were written against each test file's existing `exact` worker fixture; they ran, and none was skipped.
20. **The prompt group's text check admits `{}`.** `context_pack._IMPACT_TEXT` had no `{` or `}`, so an `http` row whose key holds a parameter (`web.js:5 calls GET /v1/users/{} …`) failed the check and was counted in "and N more" instead of shown in the plan and review prompts. It now admits `{}` as a pair, and only as a pair. The end-to-end test of success criterion 1 on `openapi.yaml` found it.
21. **Across repositories a match needs 2 equal literal positions** (security audit M1, ruling 8). `graph_link` refuses a route that `match` accepts but that shares fewer than 2 compared positions holding the same literal on both sides (`graph_http.equal_literals`, `CROSS_LITERALS`), and the pair's note counts the calls refused (`<n> calls matched routes on one literal only, which were not linked`). A matched provider key reveals the consumer's matched suffix, so a hostile provider's broad routes (`ANY /:/charges`, `ANY /keys/:`) were an oracle for the consumer's calls to other services. The in-repository match is unchanged. The cost is recall: `/users/{id}` no longer reaches `/v1/users/{id}` across repositories, and the workspace fixture's `web.js` call is written `${API}/v1/users/${id}`.
22. **The token rule judges each piece of a segment that holds a hole** (security audit L1, ruling 9). A segment such as `:T0123456789abcdefXYZ` (a hole, then a token) was kept, since only a segment with no `:` was judged; now each piece between its `:`s is, so it becomes `:`, and `:.json` stays. The leading `./` and `../` of a call are stripped in one linear pass (security audit L5: a long run of them was quadratic).
23. **A route's signature is built from the checked path** (security audit L2, ruling 9). The signature kept the path as the framework wrote it, before the token rule, so a token-shaped literal reached the store there. `graph_http.signature`, shared by the four readers, prints each segment the token rule would write `:` as `{}` and keeps every other segment, parameter names included, as written.
24. **`workspace.calls` is checked again where rows are read** (security audit L3, ruling 10). `graph_links.load` drops an `http` row whose pair was joined without `calls`, and `graph impact`, the run's pin, the prompts' group and the PR section drop the `http` rows of a pair no line declares now (`graph_workspace.allowed_calls`, `graph_links.http_gated`), so a removed line takes effect before the relink. The routes group says `and at least N more` when its read stopped at its cap of 501, where the count is a floor (`--json`: `routes_more_at_least`).
25. **Known limits, parked** (ruling 11):
    - the in-repository match has no build-wide HTTP budget, only `graph_resolve_routes.MAX_HTTP_WORK` a calling file, so a hostile repository can slow its own `graph build --all`; a run's pin is bounded by `graph.build_timeout_s`;
    - a schemeless host literal (`api.internal.corp/v1/x`) keeps its host as a path segment, in the consumer's own store only;
    - a secret of 16 to 40 characters of letters only or digits only, and a short mixed one, pass the token rule's thresholds, as the spec sets them;
    - `graph_store.routes_at` applies its SQL `LIMIT` before the key checks (item 17);
    - `graph status --all` can print `(linked)` for a `workspace.calls` line of a member that the relink refuses; the relink's refusal note is printed too;
    - every edit to a router file resolves again the callers that share a common `httpseg:` key with it, a cost of the delta;
    - the linker's recall drops when many of a provider's files share a common segment (item 12);
    - a Java type with more than 64 modifiers loses its type-level prefix (item 16).

## Next step

`writing-plans` for `docs/plans/<date>-knowledge-graph-k3c.md`, with `security-and-hardening` and the
`security-auditor` agent: the slice touches `layers.py`, which is on the security overlay's list, and it widens what
the worker keeps from untrusted bytes.
