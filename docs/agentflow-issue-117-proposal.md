# Spec: knowledge graph slice K9d-flow — flows across repositories, messages and gRPC

Status: proposed

**Depends on:** agentflow-knowledge-graph-k9b, agentflow-knowledge-graph-k9a-node (both done)

This spec is GitHub issue #117, the first of two parts of K9d in `docs/agentflow-agentflow-knowledge-graph-k9-proposal.md`
(status `approved`). That proposal is the design and this spec does not repeat it: §5 "Across repositories (K9d)", §7
"Cost", Contracts C1, C2, C4 and C6, Boundaries, and Decisions 1 to 49 hold as written. K9b's walk
(`docs/specs/agentflow-knowledge-graph-k9b.md` §1 to §12) and K3c's HTTP gate stay as built except where this spec says
otherwise.

The human's answers to the idea questions (2026-12-06, `questions.md` of run
`20261206-1641-feature-issue-117-knowledge-graph-k9d-flows-acro`) settle the scope:

- **Q1 = A. K9d ships as two PRs.** This one, **K9d-flow**: continuation, and messages and gRPC read from code, with a
  pair confirmed by a `workspace.calls` line the user writes by hand. A follow-up backlog item, **K9d-topology**, does the
  rest: the `graph_gateway.py` readers, `graph_topology.py`, `graph links propose|confirm|export|import`,
  `config_edit.append_calls`, the card's links and the drawing of proposals. Topology holds the hostile file readers
  and the writer of the user file, so it gets its own security review.
- **Q2 = A. C# and Node only.** MassTransit, NServiceBus, Azure Service Bus, RabbitMQ, Kafka, SQS/SNS and NestJS
  `@EventPattern`/`@MessagePattern`, plus generated gRPC clients and servers. The Spring, Java, Python and Go rows are
  added as table rows once K9c lands.
- **Q3 = A. A line points `publisher -> subscriber`.** The side whose code starts the step is on the left, as for HTTP
  and gRPC callers. One line covers every grain (`http`, `grpc`, `message`) between the pair. The syntax does not
  change.
- **Q4 = A. Outside a run, continuation opens the provider's store** read-only as hostile input, as the MCP `repo`
  argument and `graph_workspace` already do: only for a member whose `graph.share` is not `none`, only across a pair a
  `workspace.calls` line declares, and never inside a run. The links file still decides which pairs exist.
- **Q5 = A and Q6 = A** (relink computes proposals into a separate `proposals` table of `links.sqlite`; a proposed
  edge sets `DEdge.proposed`, is drawn with the existing `dashed` flag and labelled `proposed`) belong to K9d-topology.
  They are recorded here so that spec starts from them. This slice builds neither.

This spec settles:
- how a flow step crosses into a sibling, which node it lands on, and how the budget, the gate and the run boundary
  hold across it;
- the fact shapes for a message consumer, a publish, a gRPC client call and a gRPC server override, and the
  per-library table rows for C# and Node;
- the two new link grains and how they are gated;
- what of the issue's acceptance criteria this slice meets, and which move to K9d-topology (Amendments).

## Objective

After K9b a developer can follow a route through one repository, but a flow ends at the repository's edge:
`graph_walk._link_nodes` (`agentflow/graph_walk.py:313`) draws one terminal `link` node per row of the links file and
"a sibling's store is never opened". Only HTTP is matched across repositories (K3c). A message consumer is not an entry
point, a publish is not a call, and a gRPC client call links to nothing. K9d-flow makes a flow follow the request:

- **A developer** of a client service types `agentflow graph flow "http:POST:/checkout"` and reads, in one outline, the
  client's handler, its HTTP call to the backend, the backend's route handler and what it stores. They also see its gRPC
  call to the backend's service implementation and the message it publishes to the backend's consumer. Each step
  that crosses names its grain (`http`, `grpc`, `message`) and its evidence, and every node a sibling holds names the
  sibling.
- **The same developer** types `agentflow graph flow "msg:orders.placed"` in the backend and starts at the consumer's
  handler, as at any entry point.
- **An agent** asks the same through MCP `graph_flow`, outside a run. Inside a run, the flow stops at the link as it
  does today.
- **Nothing crosses without a person's line.** A pair no `workspace.calls` line declares gives no row and no
  continuation. The flow stops at the edge with `-> leaves repository`, as K9b does.

## Assumptions

Read from the code on 2026-12-06 (`main` at 8da571f).

1. **The walk.** `graph_walk.flow(conn, root, depth, max_nodes, links, here, *, direction, all_edges, why,
   include_tests)` walks one store (`_Out`, `_In`). It makes a walk-only `call` node per stored HTTP call
   (`call:<METHOD>:<template>@<path>:<line>`, `graph_walk.py:589`), matches it to the routes of the same store
   (`_Out.matches`, at most `graph_http.ROUTES_PER_CALL` = 10), and marks one that matches none `leaves`. With `links`,
   `_link_nodes` adds a `link` node per gated row whose `consumer_path` is the file of a walked node. A `link` node is
   attached to the file's lowest-layer walked node, not to the call.
2. **The facts.** `Route.kind` is one of `ROUTE_KINDS = ("http", "rpc", "screen")`. A `rpc` route comes only from a
   `.proto` file (K3b) and is keyed `grpc:[<package>.]<Service>/<Method>` (`graph_resolve.py:314`). `Call` is
   `(method, path, line, how)` with `how` in `("client", "declared")`, HTTP only. `Facts.calls` is in `LATE_FIELDS`. No
   walker reads a message library or a generated gRPC client or base class. `graph_card.FAMILIES` already lists `msg`.
3. **The links.** `graph_links.GRAINS = ("package", "module", "proto", "http")`, `LINKS_SCHEMA = 1`. `load` drops a
   row whose grain is not in `GRAINS` or whose key fails `graph_store.link_key_fits(key, grain)`. It also drops an
   `http` row of a pair whose recorded `calls` flag is off. `http_gated(links, calls)` drops the `http` rows of a pair
   not in `calls`. Every reader applies it: `flow._impact_links`/`_diagram_links`, `graph_view`, `graph_lane`,
   `graph_pin` and `feature_lane`. `graph_link.link(offer, ask, cap, *, http=False)` makes HTTP rows (step 5) only
   with `http=True`, which `graph_workspace._join` passes for a declared pair.
4. **Siblings.** `graph_workspace` opens each sibling store as hostile input (`_open`, deadline-bounded, every value
   checked). `flow.GraphAt` and `graph_mcp.resolve_repo` already read one indexed member's store with
   `graph_workspace.settings_for(member)` and never its pack. A member whose `graph.share` is `none` is never linked.
5. **In a run** a flow reads the pinned snapshot and the pinned `links.sqlite` (`AGENTFLOW_GRAPH_SNAPSHOT`), never a
   live store. `agents.GRAPH_READ` already holds `flow` and `card`.

## Design

### 1. Continuation

A flow out (`direction="out"`) continues across a row only when all of these hold:

- the walk is not inside a run (`AGENTFLOW_RUN` and `AGENTFLOW_GRAPH_SNAPSHOT` unset);
- the row passed `graph_links.restricted(links, graph_workspace.linked_ids())` and the widened gate (§4), so its pair
  is declared by a `workspace.calls` line now;
- the row's grain is `http`, `grpc` or `message`, and it starts at a walked `call` node: the row's `consumer_path` is
  the call node's `path`, its grain is the call's kind (`msg` gives `message`), and its `line` is the lowest line of a
  call in that file with the call node's want key (`graph_store.calls_of`). A row records only that lowest line
  (`graph_store.ask`), so every call of the file with the same want key continues across the same rows;
- the provider is an indexed member whose `graph.share` is not `none`, and its store opens (`graph_workspace`'s
  hostile-input open, under a per-walk deadline of `SIBLINGS_DEADLINE_S`, 5 seconds for all the opens of one walk;
  Decision 54).

The crossing is: the `call` node, then an edge of kind `link` (the row's grain as its label, `heuristic` as the row's
confidence says), then the provider's `route` node found by the row's `key` in the provider's store (the provider's
own route key, never the consumer's literal), then the walk goes on in the provider's store from that route as K9b §1
goes on from any route (`handled_by`, then `calls`, `stores`, `renders`, `binds`, and that store's own calls). When the
route key is not in the provider's store (an index older than the links file), the walk keeps today's terminal `link`
node for that row and the outline says `(sibling index has no such route)`.

- **One budget.** Depth and `max_nodes` count every node, in any repository. `layer` goes on increasing across the
  crossing, `cut`, `more` and `HARD_STOP` behave as K9b §5, and a walk opens at most `SIBLINGS_MAX` (8, an engine
  constant) sibling stores, each at most once.
- **Chains.** A walk that reached a sibling may cross again from a sibling's `call` node, under the same rules, with
  that sibling as the consumer of the next pair.
- **Node names.** A node a sibling holds has `DNode.repo` set to its `graph_impact.label`, and its `DNode.key` is
  `<member id>|<store node id>` (unique in a `Subgraph`, never a store id of this repository; a member id never holds
  `|`, so the first `|` splits it). The JSON (C2) names it by `(repo, id)`, with `id` the bare store node id, and names
  each edge's two ends the same way (`src_repo`, `dst_repo`; Contracts). `Subgraph.indexed` lists each sibling read
  with its commit and index date, read from the sibling's own store.
- **What a sibling's node may carry.** Its kind, a label built by `graph_diagram.clean`, its repository-relative path
  and line, its checked key and its confidence. Never its text, signature, doc, summary or `why` pointers. `--why`
  and `--include-tests` read this repository only.
- **Rows that are not calls.** `package`, `module` and `proto` rows keep today's terminal `link` nodes on the file, so
  the K6 and K9b outputs for them are unchanged.
- **`in` is unchanged.** A walk in never opens a sibling (Out of scope).
- **The dashboard** flow view (`graph_view`) and `graph diagram flow` continue as `graph flow` does: every caller of
  `graph_walk.flow` outside a run passes the same opener (Contracts). A sibling's node is not clickable: `as_json`
  sends it with its `repo` label and an empty `key` whatever its kind, and `graph.js` draws a node with a non-empty
  `repo` as K6 draws a `link` node and routes no click for it.
- **MCP.** `graph_flow` runs `flow.cmd_graph`, so it continues outside a run, reads the links the way the CLI does, and
  inside a run stops at the link.

The outline (K9b §7) marks a crossing on the edge and a sibling's node by its repository:

```
route POST /checkout                           Web/Checkout.cs:10       (index 1a2b3c4d, 2026-12-06)
`- handled_by CheckoutController.Post          Web/Checkout.cs:12       (exact)
   |- http  calls POST /orders                 Web/OrdersClient.cs:20   (heuristic)
   |  `- link http  [backend] route POST /orders   Api/Orders.cs:8      (heuristic, declared web -> backend)
   |     `- handled_by [backend] OrdersEndpoint.Create  Api/Orders.cs:9 (exact)
   |- grpc  calls Orders/Reserve               Web/Stock.cs:14          (heuristic)
   |  `- link grpc  [backend] route grpc:shop.Orders/Reserve  protos/orders.proto:7  (heuristic, declared web -> backend)
   `- msg   publishes msg:type:OrderPlaced     Web/Checkout.cs:30       (heuristic)  -> leaves repository
```

`declared <consumer> -> <provider>` is the evidence: the `workspace.calls` line that let the row exist. With `--json`,
the crossing edge has `dst_repo` (the provider's label) and `grain` set, as C2 fixes. An edge also gains `evidence`,
`"declared"` on a crossing and `""` elsewhere.

### 2. Messages

- **A consumer** is a `Route` of the new kind `msg`. `method` is `""`, `path` is the message name, `handler` is the
  handling method, and its key is `msg:<name>`. A consumer is an entry point: `graph card` lists it under its `msg`
  family and `graph flow "msg:<name>"` starts there.
- **A publish or send** is a `Call` of the new kind `msg`: `method` `""`, `path` the name, `how` `client`.
- **The name** is the literal topic, queue, subject, exchange or pattern when the code writes one as a literal
  (concatenation follows `graph_http.OPERANDS_MAX`, and a name that is not wholly literal gives no fact). Otherwise
  it is `type:<Name>`, the message type's simple name (`IConsumer<OrderPlaced>`, `Publish(new OrderPlaced(...))`). A
  literal that is a URL or ARN keeps only its last path segment or resource name. The scheme, host, account,
  region and port are dropped. A name that fails `MSG_NAME` (letters, digits and `._-/:#`, 1 to 200 characters; a
  name holding a `*` or `>` wildcard fails it, because a key's character set is `graph_links.KEY`), or
  any of whose segments `graph_http.token_shaped` calls a possible secret, is dropped with a note. It is never
  rewritten.
- **Adapters are table rows** in `graph_bind.py`, chosen by imports (C# `using` namespaces, Node `IMPORT_GATES`). The
  first column is the library, the second is a consumer, the third a publish:

  | Library | Consumer | Publish |
  |---|---|---|
  | MassTransit (C#) | a class implementing `IConsumer<T>`; its `Consume` handles `type:T` | `Publish<T>`, `Publish(new T(...))`, `Send(new T(...))` |
  | NServiceBus (C#) | `IHandleMessages<T>`; its `Handle` handles `type:T` | `Publish`/`Send` of `new T(...)` or `<T>` |
  | Azure Service Bus (C#, Node) | `CreateProcessor("q")` with `ProcessMessageAsync += H` (C#), `createReceiver("q")`/`subscribe({processMessage})` (Node) | `CreateSender("q")`/`createSender("q")`, then a send |
  | RabbitMQ (`RabbitMQ.Client`, `amqplib`) | `BasicConsume("q", ...)`, `channel.consume("q", h)` | `BasicPublish(exchange, routingKey)` (the exchange, else the routing key), `publish(ex, key)`, `sendToQueue("q")` |
  | Kafka (`Confluent.Kafka`, `kafkajs`) | `Subscribe("t")`, `consumer.subscribe({topic: "t"})` | `ProduceAsync("t", ...)`, `producer.send({topic: "t"})` |
  | SQS/SNS (AWS SDK, C# and Node) | a receive on a literal queue URL or name | `SendMessage`/`Publish` with a literal `QueueUrl`/`TopicArn` (the last segment only) |
  | NestJS microservices | `@EventPattern("p")`, `@MessagePattern("p")` on a method | `ClientProxy.emit("p", ...)`, `.send("p", ...)` |

  When a consumer is registered rather than declared (Service Bus, RabbitMQ, Kafka), its handler is the method passed
  as the handler. When it is a lambda, the handler is the enclosing method, and the route's `handled_by` is
  `heuristic`. The plan fixes the exact rows from the fixtures and adds none for a library outside the list.
- **Inside a repository** the resolver stores a `heuristic` `calls` edge from the method whose span holds the
  publish's line (else a `references` edge from the file, as K3c does) to each `msg:` route of the repository whose name
  equals the call's name, at most `ROUTES_PER_CALL`. The walk shows a publish as a `call` node (`publishes
  msg:<name>`, edge kind `msg`), steps to each matched consumer route and its handler, and marks one that matches
  none `leaves`. A walk in from a consumer reaches its publishers through the stored edges.
- **Across repositories** a publish matches a consumer as a row of grain `message`: the provider is the subscriber, the
  key is the subscriber's route key, and the row is always `heuristic`. It exists only for a declared pair (§4).
  A `msg:type:<Name>` key gives a row only when both sides take the type from the same shared package: a third member
  Q (neither the publisher nor the subscriber) such that the publisher and the subscriber each have a K3a `module` row
  to Q, or for npm and Go the `package` row that stands for the module, and `<Name>` is in Q's `graph_store.type_names`.
  When both sides copy the type and take it from no shared package, there is no row, even on a declared pair: the
  declared line is not a confirmation of a name-only match, the flow stops at the edge (`leaves`), and K9d-topology
  decides how a confirmed name-only proposal is kept so that it can make a row (Decision 50).
  A literal name needs no shared package, whatever it is: a short or generic literal (`events`, `default`) on a
  declared pair makes a `heuristic` row like any other, with no length check or stoplist (Decision 51). The rows of a
  `msg:type:` key depend on a third member, so every declared pair is joined again at every relink (§4, Decision 53).

### 3. gRPC

- **A client call** through a generated client is a `Call` of the new kind `grpc`. `method` is the RPC's name, `path`
  is `[<package>.]<Service>/<Method>`, and `how` is `client`. C#: `new <Service>.<Service>Client(channel)` (or a field
  or parameter of that type, through K9a's `Bind`), then `<Method>` or `<Method>Async`, with `Async` dropped. Node:
  NestJS `ClientGrpc.getService<T>("<Service>")` then a method, and an `@grpc/grpc-js` client built from a loaded
  package's `<Service>`. The method name is matched with its first letter folded, because the generated Node client
  lowercases it. The package is set only when the code names it. A C# namespace is not a proto package.
- **A server** is a class extending the generated base (C# `<Service>.<Service>Base`) or a NestJS method with
  `@GrpcMethod("<Service>", "<Method>")`. Each override or decorated method is the handler of the RPC: the resolver
  makes a `handled_by` edge from each `grpc:` route of the repository whose key ends in `<Service>/<Method>`
  (`exact` for one, `heuristic` for several). When the repository has no `.proto` route for it, the walker emits a
  code route (`kind` `rpc`, `path` `<Service>/<Method>`, `handler` set), and the resolver drops it when a proto route
  of the same service and method exists.
- **Matching.** A call's key matches a route key when the route's `<Service>/<Method>` equals the call's, and the
  route's package equals the call's package when the call names one. Inside a repository that is a `heuristic` `calls`
  edge from the calling method to each matched route, at most `ROUTES_PER_CALL`, and the walk shows a `call` node (edge
  kind `grpc`) as for HTTP. Across repositories it is a row of grain `grpc` with the provider's route key, `exact`
  when the call named the package and one route matched, else `heuristic`, only for a declared pair (§4).

### 4. Links and the gate

- `graph_links.GRAINS` gains `grpc` and `message`. `graph_store.link_key_fits` checks a `grpc` row's key with a new
  `_grpc_key` (`grpc:` plus the checked `[<package>.]<Service>/<Method>` path K3b's route keys use) and a `message` row's key with `msg:` plus `MSG_NAME`.
  `LINKS_SCHEMA` stays 1: an older engine drops the rows of a grain it does not know, which `load` already does.
- `graph_links.GATED_GRAINS = ("http", "grpc", "message")`. `http_gated` keeps its name and signature and drops a row
  of any gated grain whose `(consumer, provider)` the user's `workspace.calls` does not declare now. `load`'s
  recorded-`calls` check applies to every gated grain. Every reader that calls `http_gated` today gets the widened gate
  without a change of its own.
- `graph_link.link`'s keyword `http` is renamed `declared` and makes the `http`, `grpc` and `message` rows (steps 5 to
  7). `graph_workspace._join` passes it as it passes `http` now. The type-name check of §2 needs the rows of other
  pairs, so `_join` joins in two passes: first every fresh pair with `declared=False` (steps 1 to 4), then each fresh
  declared pair again with `declared=True` and `shared_types`, whose rows replace its first-pass rows. `shared_types`
  is the simple type names of every third member Q that both ends of the pair reach through a `module` row (or an npm
  or Go `package` row) among the first pass's rows and the kept pairs' rows, from Q's `graph_store.type_names`. `link`
  stays pure: it is handed the names for its own pair and never sees another pair's rows.
- **Re-joining.** `_join` keeps a pair whose two store digests and recorded `calls` are unchanged, as it does today,
  except a declared pair: every pair `workspace.calls` declares is joined again (both passes) at every relink,
  focused on one repository or not, because a `msg:type:` row also depends on the third member Q and on the rows of
  `web -> Q` and `backend -> Q`, and goes stale when Q gains or drops the type. `workspace.calls` lines are few and
  hand-written, so this is cheap. `graph_links.Pair` gains no column and `LINKS_SCHEMA` stays 1 (Decision 53).
- A `message` or `grpc` row is a row like an `http` row everywhere rows are read: `graph impact`'s groups, the plan and
  review prompts' "Used outside this repository" group and the PR body's Cross-repository impact section (each only
  for a declared pair, as today), and `graph_walk.repos`. Only the eight checked values of a row cross, as K3a fixes.
- A pack's `workspace.calls` is still ignored with a warning. No config key is added or changed.

### 5. The store and the facts

- `ROUTE_KINDS` gains `msg`. `Call` gains `kind: str = "http"` (`CALL_KINDS = ("http", "grpc", "msg")`), checked by
  `check_facts`. A cached row without `kind` reads as `http`, so no cached HTTP call changes. `EXTRACTOR_VERSIONS` of
  `csharp`, `typescript`, `tsx` and `javascript` are bumped, so their files are read again. `SCHEMA_VERSION` stays 2.
- A `msg` call wants `msgcall:<name>` (`MSG_WANT`; Decision 52), where `<name>` is the call's `path` (a literal name, or
  `type:<Name>`). No node provides a `msgcall:` key, so, like HTTP's `call:` and gRPC's `grpcsvc:`, `graph_store.ask`
  never drops it for a `msg:` consumer route of the same repository: a repository that publishes and handles
  `orders.placed` still links the message out to a declared subscriber, and the resolver and `link` match the want
  against `msg:` route keys by name (`msg:<name>`, the same name). A `grpc` call wants `grpcsvc:` plus its `path`,
  `[<package>.]<Service>/<Method>` (the lookup key: it keeps the package when the call names one, which §3's matching
  and its `exact` row need, and a call without a package finds a route of any package); no node provides a `grpcsvc:` key, so, like HTTP's
  `call:`, `graph_store.ask` never drops it for a route of the same repository, and the resolver and `link` match it
  against `grpc:` route keys by their `<Service>/<Method>` suffix. Both are checked keys. A call node's id is
  `<want key>@<path>:<line>` for every kind (today's `call:<METHOD>:<template>@<path>:<line>` is that rule for HTTP).
- Each new fact field gets a `check_facts` case: over-cap, a wrong type, a name failing its grammar, a kind not in its
  list.

## Commands

```bash
# What K9d-flow changes (no new command)
agentflow graph flow "http:POST:/checkout" [--depth N] [--max-nodes N] [--json]   # continues across declared pairs, outside a run
agentflow graph flow "msg:orders.placed"                                         # a consumer is an entry point
agentflow graph card                                                             # lists msg consumers and grpc services as entry points
agentflow graph build --all                                                      # relinks the new grains

# While working (the files a task touched)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_walk.py --import-mode=prepend -q

# Before the PR
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate
```

## Contracts

API review, 2026-12-06. Everything here is additive: each new field, parameter and JSON key has a default or an
empty value that keeps K3a to K9b's callers and outputs unchanged, except `graph_link.link`'s renamed keyword
(Amendments). The CLI's and MCP's `--json` (C2 of the K9 spec) and the dashboard's `as_json` stay two models for two
audiences: the first names nodes by `(repo, store node id)`, the second by diagram ids and never sends a sibling's
store key. Neither carries a sibling's text, signature, doc, summary or `why` pointers.

```python
# graph_model.py
ROUTE_KINDS = ("http", "rpc", "screen", "msg")
CALL_KINDS = ("http", "grpc", "msg")
MSG_NAME = re.compile(r"[A-Za-z0-9._/:#-]{1,200}")   # a subset of graph_links.KEY: no `*` or `>` wildcard
GRPC_WANT = "grpcsvc:"                                 # a grpc call's want prefix; no node provides it
MSG_WANT = "msgcall:"                                  # a msg call's want prefix; no node provides it (Decision 52)
@dataclass(frozen=True)
class Route:                                           # unchanged fields; kind gains "msg"
    kind: str       # http | rpc | screen | msg
    method: str     # an HTTP method, an RPC's method name, "" for a screen or msg
    path: str       # a key template, "[<package>.]<Service>/<Method>", or a message name / "type:<Name>"
@dataclass(frozen=True)
class Call:
    method: str     # an HTTP method or ANY; an RPC's method name (first letter as written); "" for msg
    path: str       # a key template; "[<package>.]<Service>/<Method>"; a message name or "type:<Name>"
    line: int
    how: str        # client | declared (grpc and msg calls are always client)
    kind: str = "http"   # a CALL_KINDS value; a cached row without it reads as "http"
# Wants: http -> call:/httpseg: (K3c, unchanged); grpc -> GRPC_WANT + path; msg -> MSG_WANT + name (Decision 52).
# Route keys: msg -> msg:<name>; rpc (code) -> grpc:<Service>/<Method>; proto routes keep K3b's grpc: keys.

# graph_store.py
def link_key_fits(key: str, grain: str) -> bool   # grpc: _grpc_key ("grpc:" + [<package>.]<Service>/<Method>);
                                                  # message: "msg:" + MSG_NAME
def calls_of(conn, path, cap=CALLS_MAX) -> list[tuple[str, int]]   # (want key, line) of every call kind, by line
def offer(conn, repo_id, *, check=None) -> Offer  # also each grpc: and msg: key a file provides, after the HTTP
                                                  # routes, inside the same OFFER_MAX
def ask(conn, repo_id, *, check=None) -> Ask      # grpcsvc: and msgcall: wants are read in the last query with call:,
                                                  # each at the lowest line of a call with that key in its file; no
                                                  # local file provides either, so neither is ever dropped as local
TYPE_NAMES_MAX = OFFER_MAX
def type_names(conn, cap=TYPE_NAMES_MAX) -> frozenset[str]
    # the simple names of the store's class-kind symbol nodes and the last segment of each type: key it provides,
    # each fully matching an identifier ([A-Za-z_][A-Za-z0-9_]{0,199}); sqlite3.Error propagates (the caller's catch)

# graph_links.py
GRAINS = ("package", "module", "proto", "http", "grpc", "message")
GATED_GRAINS = ("http", "grpc", "message")
LINKS_SCHEMA = 1   # unchanged: an older engine's load drops a row whose grain it does not know
def http_gated(links: LinkSet, calls: set[tuple[str, str]] | frozenset[tuple[str, str]]) -> LinkSet
    # drops every GATED_GRAINS row whose (consumer, provider) is not in `calls`; other rows untouched

# graph_link.py
@dataclass(frozen=True)
class KeyedRoute:          # a grpc: or msg: route key a provider's file provides
    key: str
    path: str
    coarse: bool
@dataclass(frozen=True)
class Offer:               # gains, after http:
    grpc: tuple[KeyedRoute, ...] = ()
    messages: tuple[KeyedRoute, ...] = ()
def link(offer: Offer, ask: Ask, cap: int = ROWS_PER_PAIR, *, declared: bool = False,
         shared_types: frozenset[str] = frozenset()) -> tuple[tuple[Row, ...], str]
    # steps 5 (http), 6 (grpc) and 7 (message) run only with `declared`; `shared_types` is this pair's simple type
    # names (graph_workspace computes it) and is read by step 7 only.
    # Step 6 row: provider_path = package_path = P's file, key = P's grpc: route key, consumer_path/line = the want's,
    #   at most ROUTES_PER_CALL routes a want; exact only when the want names a package, one route matched and
    #   neither side is coarse, else heuristic.
    # Step 7 row: the same paths, key = P's msg: route key, equal to "msg:" + the want's name (the want is
    #   MSG_WANT + name); a msg:type: key only when its <Name> is in shared_types (never because the pair is
    #   declared); a literal name needs no check, however short or generic; at most ROUTES_PER_CALL providing files
    #   a want; always heuristic.
    # graph_workspace._join joins every declared pair again at every relink (no Pair column, LINKS_SCHEMA stays 1).

# graph_workspace.py
SIBLINGS_DEADLINE_S = 5.0   # the per-walk time budget, in seconds, for all the opens of one walk; an engine
                            # constant, never a config key (Decision 54)
@contextmanager
def siblings(here: str) -> Iterator[Callable[[str], sqlite3.Connection | None]]
    # The opener `graph_walk.flow` takes. Yields a callable that returns a read-only connection to `member_id`'s
    # store (the hostile-input `_open`), or None when: inside a run (AGENTFLOW_RUN or AGENTFLOW_GRAPH_SNAPSHOT set;
    # then it never opens anything), the member is `here`, not in linked_ids(), shares `none`, its store is refused
    # (refusal_at) or fails to open, SIBLINGS_MAX stores are already open, or SIBLINGS_DEADLINE_S has passed. Each
    # member is opened at most once (a None is remembered too). Every connection is closed on exit; never raises.

# graph_walk.py
SIBLINGS_MAX = 8        # sibling stores one walk opens
def flow(conn, root, depth, max_nodes, links, here, *, direction="out", all_edges=False, why=False,
         include_tests=False, siblings: Callable[[str], sqlite3.Connection | None] | None = None) -> Subgraph
    # None (the default) keeps K9b's behaviour. With `direction="in"` it is never called.
# Subgraph gains:
    here: str = ""      # this repository's graph_impact.label; flow() sets it only when the walk made a crossing,
                        # so every K9b output stays byte-identical (Decision 55). flow_lines reads it as the consumer
                        # label of a crossing from this repository; flow_json does not emit it.
# DNode: unchanged fields. A sibling's node: key "<member id>|<store node id>", repo = its graph_impact.label,
#   path/line its own, label from graph_diagram.clean, why = ().
# DEdge gains:
    evidence: str = ""  # "declared" on a crossing edge (kind "link", label its grain), else ""
# A call step's edge kind is the call's kind ("http", "grpc", "msg"); a crossing's is "link".

# graph_report.py: flow_json, additive to C2
#   node: "id" is the bare store node id (a sibling's key with its "<member id>|" cut), "repo" its label or "".
#   edge: gains "src_repo"; "src_repo" and "dst_repo" name each end's repository on every edge ("" here), so an edge
#   between two of a sibling's nodes is addressable; gains "evidence" (DEdge.evidence); "grain" as C2 (the label of a
#   "link" edge).
# flow_lines: a crossing edge prints `link <grain>`, the node `[<repo label>]`, and the confidence column
#   `(<confidence>, declared <consumer label> -> <provider label>)` (the consumer label is `Subgraph.here` for a
#   crossing from this repository, else the crossing sibling's `DNode.repo`); a missing route prints
#   `(sibling index has no such route)` on today's terminal link node.

# graph_diagram.py: as_json, additive to K6 §7
#   node: gains "repo" (DNode.repo); "key" is "" whenever "repo" is not "", whatever the kind.

# Callers that pass `siblings` (outside a run only; inside one they pass None):
#   flow.py `graph flow` and `graph diagram flow` (so MCP's graph_flow and graph_diagram follow), graph_view's flow
#   view. Each opens `with graph_workspace.siblings(here) as opener:` around its one flow() call.
```

`flow`'s new argument is a callable rather than the walk opening stores itself, so `graph_walk` stays a reader of
connections it is handed. The opening rules (§1) live with `graph_workspace` and are tested there.

## Project structure

```
agentflow/graph_model.py         ROUTE_KINDS msg, Call.kind, MSG_NAME, check_facts cases
agentflow/graph_bind.py          the messaging and gRPC table rows (C#, Node), chosen by imports
agentflow/graph_msg_csharp.py    C# consumers and publishes over the tables (new)
agentflow/graph_msg_script.py    TypeScript/JavaScript consumers and publishes over the tables (new)
agentflow/graph_http_csharp.py   gRPC client calls and server overrides (C#)
agentflow/graph_http_script.py   gRPC client calls and @GrpcMethod servers (Node)
agentflow/graph_resolve.py       msg/grpc routes, handled_by for overrides, in-repository calls edges, code-route drop
agentflow/graph_link.py          steps 6 (message) and 7 (grpc); `declared`; shared types
agentflow/graph_links.py         GRAINS, GATED_GRAINS, the widened gate
agentflow/graph_store.py         link_key_fits for grpc and message
agentflow/graph_workspace.py     the sibling opener for continuation; shared types for _join
agentflow/graph_walk.py          continuation; call nodes for grpc and msg
agentflow/graph_report.py        the crossing in the outline and the JSON (dst_repo, grain, evidence)
agentflow/graph_diagram.py       a sibling node drawn as a link node, never CLICKABLE
agentflow/flow.py, graph_view.py pass `siblings` outside a run
agentflow/tests/fixtures/graph/k9d/{gateway,web,backend,contracts}/   the fixture workspace
docs/agentflow-playbook.md       §17 and §18 "Topology and messages"
CHANGELOG.md, pyproject.toml, agentflow/pack.py   the version bump (3.47 -> 3.48 or past main)
ARCHITECTURES.md, CLAUDE.md      the module map lines for the new modules
```

## Testing strategy

- **The fixture workspace** (`fixtures/graph/k9d/`), names invented: `web` (a C# client service: an HTTP endpoint whose
  handler makes an HTTP call to `backend`, a gRPC call through a generated client, and a MassTransit publish of a
  type from `contracts`), `backend` (C# and a Node service: the matching HTTP route, a `<Service>Base` override, a
  MassTransit consumer, and one consumer per library of §2's table, each with a literal-name or type-name publish in
  `web` or `backend`), `contracts` (a shared package both take `OrderPlaced` from) and `gateway`. The gateway's files
  are present so K9d-topology can reuse the workspace, but nothing reads them in this slice. Each repository is
  copied into a temp git repo and indexed with `graph build --all`, with `workspace.graph` on.
- **Continuation.** With `web -> backend` in the user file, a flow out from `web`'s endpoint reaches `backend`'s handler
  over `http`, `grpc` and `message`. The expected edge set is hand-written and compared as a set. Without the line
  the same flow stops at the three `call` nodes, each `leaves`, and no sibling node is in the answer. With the line
  but `backend`'s `graph.share: none`, it stops too. Inside a run (`AGENTFLOW_RUN` set) it stops at the link, and the
  sibling opener is never called (a test opener fails if it is).
- **Budget.** At `--depth 2` the crossing is cut and reported (`cut`). At `--max-nodes 5`, `more` counts the sibling
  nodes past the cap. A chain of 9 declared repositories opens at most `SIBLINGS_MAX` stores.
- **Grain and evidence.** Each crossing edge in `--json` has `grain`, `dst_repo` and `evidence: "declared"`. A
  sibling node has `repo` set and no `why`, signature or text.
- **Messages.** Each library row has a fixture consumer that becomes a `msg:` route with `handled_by`. A publish in the
  same repository is a `heuristic` `calls` edge to it. A `msg:type:` key links across `web -> backend` through
  `contracts`, and the same key with the type copied into both repositories (no shared package) gives no row, even
  with `web -> backend` declared. A short literal (`events`) on a declared pair gives a `heuristic` row. A repository
  that publishes and handles `orders.placed` still links the message to a declared subscriber (its call wants
  `msgcall:`). After `contracts` drops the type, a relink focused on another repository removes the `web -> backend`
  `msg:type:` row, because every declared pair is joined again.
- **Sibling deadline.** With a test clock past `SIBLINGS_DEADLINE_S` (5 s), the opener returns `None` for the stores
  not yet opened, and the walk keeps a terminal `link` node for each row it has not crossed.
- **gRPC.** The client's `Call` and the server override resolve to the same `grpc:` route key, with and without the
  proto route in the backend (the code route is dropped when the proto route exists).
- **Gate.** `http_gated` drops `grpc` and `message` rows of an undeclared pair. A links file with a `message` row
  whose recorded `calls` is off loads without it. Removing the line after a relink hides the rows at once.
- **Hostile input.** A credential-looking topic name, a 10,000-character name, a URL with a host, port and
  credentials as a queue name, an ARN with an account id, 5,000 consumers in one file, and a server base that names
  itself. Each gives a bounded result and a note, and nothing machine-specific is stored.
- **No machine detail leaks.** A test walks every `nodes`, `edges` and link row built from the K9d fixtures, and every
  flow answer's JSON, and fails on an absolute path, a hostname, an IP address or a port.
- **Frozen.** K9b's flow over a single repository, K6's diagrams, K8's six tools and the `package`/`module`/`proto`
  rows answer as before. The golden `explain` files do not change. `test_portability.py` stays green.
- **MCP.** `graph_flow` with `format: json` continues outside a run and does not inside one.

## Boundaries

- Always: open a sibling's store only through `graph_workspace`'s hostile-input open; gate every crossing on the user's
  `workspace.calls` now; build every label with `graph_diagram.clean` and every key through its grammar; keep one
  budget across repositories and say what it cut; mark every inferred edge and row `heuristic`.
- Ask first: a new grain beyond `grpc` and `message`; a messaging library outside §2's table; continuation in `in`;
  letting a sibling's node into a prompt or a PR body.
- Never: continue a flow inside a run; read a sibling's pack; store or print a host, address, port, scheme, account id
  or absolute path; write a `workspace.calls` line (that is K9d-topology's, with a person's confirmation); let a pack
  declare a pair; add a config key; follow a URL or an include.
- The plan uses `security-and-hardening` and the `security-auditor` agent (K9 Boundaries): this slice adds worker
  readers of untrusted code and opens sibling stores in a new place.

## Success criteria

1. In the fixture workspace with `web -> backend` declared, a flow from `web`'s entry point crosses into `backend`'s
   handler over HTTP, gRPC and a published message, and each crossing edge names its grain and evidence.
2. Without the line, the same flow stops at the repository's edge (`-> leaves repository`), and no sibling node, row
   or name appears in a flow, a prompt, a PR body or the context pack.
3. Depth, `max_nodes`, `HARD_STOP` and `SIBLINGS_MAX` hold across the boundary, and `cut`/`more` report what they cut.
4. Each library of §2's table has a fixture consumer that is a `msg:` route with `handled_by`. A publish in one
   repository matches it as a `heuristic` `calls` edge. A type-name key links across repositories only through a
   shared package.
5. A generated gRPC client call and a server override of the generated base resolve to the same `grpc:` route key.
6. Inside a run, a flow (CLI or MCP) never opens a sibling store and answers as K9b does.
7. The hostile fixtures each give a bounded result and a note with nothing stored, and the no-machine-detail test
   passes on the K9d fixtures.
8. `test_portability.py`, `validate` (0 warnings), the golden `explain` files and `uvx ruff@0.17.4 check .` pass.
   `test_packaging.py` passes with the version bump and the changelog line.

## Out of scope (deferred)

- **K9d-topology** (a follow-up backlog item, Q1): `graph_gateway.py` (gateway, ingress, compose, Kubernetes, Helm and
  config-URL readers, `endpoint` facts), `graph_topology.py` and the `proposals` table (Q5), `graph links
  propose|confirm|export|import`, `config_edit.append_calls`, the card's `calls`/`called_by`, and drawing a
  proposed step dashed and labelled `proposed` (Q6). The issue's acceptance criteria on propose, confirm,
  export/import, the card's links and the gateway hostile fixtures move there.
- Message and gRPC rows for Spring, Java, Python and Go (Q2): added as table rows once K9c lands.
- Continuation in a flow `in` (from a route here to a sibling's caller). It needs the reverse lookup over consumer
  rows, and the issue asks only for the outbound step.
- Continuation inside a run (Q4): a run reads its pinned snapshot and links only.
- Following a flow through a repository that is not indexed, or reading a sibling's pack.
- K9e/K9f (domain and module maps, commands and jobs) and dashboard drawing beyond today's.

## Amendments

- Issue #117's acceptance criterion 2 says that before confirmation the flow "labels the step `proposed`". In this
  slice the step stops with K9b's `-> leaves repository`. The `proposed` label needs proposals, which come with
  K9d-topology (Q1, Q6).
- K9 §5's "Across repositories it is a row of grain `message`, gated exactly like HTTP (a declared or confirmed
  pair)": in this slice only a declared (hand-written) line exists. Confirmation writes the same line in K9d-topology,
  so the gate does not change then.
- `graph_link.link`'s keyword `http` becomes `declared`, since it now gates three grains. `http_gated` keeps its name,
  which CLAUDE.md and the playbook use, and its docstring says it gates every grain in `GATED_GRAINS`.
- The C2 edge JSON gains `evidence` beside `dst_repo` and `grain`, and `src_repo` (API review): C2 names a node by
  `(repo, id)`, and an edge between two nodes of a sibling, which a chain makes, needs both ends named that way.
  `dst_repo` names the destination's repository on every edge, not only on a crossing.
- K9 §5's message names allowed every character of a topic pattern; `MSG_NAME` leaves out `*` and `>` (API review),
  because a row's key must fit `graph_links.KEY`. A wildcard subscription gives no fact.
- K6's `as_json` node gains `repo`, and a node with a `repo` sends no `key` whatever its kind (API review).

## Open Questions

None open. Q1 to Q6 below are resolved; later questions are added here.

**Resolved (2026-12-06, grilling of the open questions, each as recommended)**

- **Q1 — A type-name message match on a declared pair with no shared package.** No row: a declared line is not the
  confirmation of a name-only match. The flow stops at the edge, and K9d-topology decides how a confirmed name-only
  proposal is kept so that it can make a row (§2, Testing strategy, Decision 50).
- **Q2 — A literal message name that two unrelated pairs share (`events`, `default`).** No extra check: a literal match
  on a declared pair makes a `heuristic` row whatever the name, with no length check or stoplist (§2, Decision 51).

**Resolved (2026-12-06, API review, each as recommended)**

- **Q3 — A publisher that also consumes its own message.** A `msg` call wants `msgcall:<name>` (`MSG_WANT`), a key no
  node provides, as HTTP's `call:` and gRPC's `grpcsvc:` are (§5, Contracts `MSG_WANT`, `ask` and `link` step 7,
  Decision 52).
- **Q4 — When a declared pair's message rows are joined again.** Every declared pair is joined again at every relink,
  focused or not; `LINKS_SCHEMA` stays 1 (§2, §4 "Re-joining", Contracts `graph_workspace._join`, Decision 53).
- **Q5 — The time budget for opening sibling stores in one walk.** `SIBLINGS_DEADLINE_S` is 5 seconds for all the
  opens of one walk, an engine constant, not a config key (§1, Contracts, Testing strategy, Decision 54).

**Resolved (2026-12-06, plan phase, answered by a human as recommended)**

- **Q6 — How the outline's consumer label is supplied.** `Subgraph.here` (this repository's `graph_impact.label`, default
  `""`) is set by `flow()` only when the walk made a crossing, so K9b's outputs stay byte-identical. `flow_lines` uses
  it for a crossing from this repository, and `flow_json` does not emit it (Contracts `graph_walk.py`, Decision 55).

## Decisions

These continue the numbering of the K9 proposal's Decisions Log (1 to 49), which holds as written. The K9 proposal is
not edited: these settle what its §5 left to this slice.

| # | Decision | Where |
|---|---|---|
| 50 | A declared `workspace.calls` line does not confirm a type-name message match. A `msg:type:<Name>` row needs the shared package, and a name-only match makes no row until K9d-topology keeps a confirmed proposal. This is the strict reading of K9 §5 and Decision 22. | §2, Testing |
| 51 | A literal message name on a declared pair makes a `heuristic` row whatever the name. No short-name rule, no stoplist. | §2 |
| 52 | A `msg` call wants `msgcall:<name>` (`MSG_WANT`), a key no node provides, so a repository that publishes and handles a message still links it out. | §5, Contracts |
| 53 | Every declared pair is joined again at every relink. `graph_links.Pair` gains no column and `LINKS_SCHEMA` stays 1. | §4, Contracts |
| 54 | `graph_workspace.SIBLINGS_DEADLINE_S` is 5 seconds for all the opens of one walk, an engine constant. Past it, a row not yet crossed keeps its terminal `link` node. | §1, Contracts |
| 55 | `Subgraph.here` (this repository's label, default `""`) is set by `flow()` only when the walk made a crossing, and gives `flow_lines` the consumer label of a crossing from this repository. `flow_json` does not emit it. | Contracts |

## Next step

Approve this spec by changing `Status: proposed` to `Status: approved`, then `writing-plans` (lane: feature). The plan
adds `security-and-hardening` and the `security-auditor` agent: the slice adds worker readers of untrusted code and
opens sibling stores in a new place. Add a backlog item `issue-117-topology` (K9d-topology) when this spec is approved.
