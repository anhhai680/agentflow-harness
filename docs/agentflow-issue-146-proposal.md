# Spec: knowledge graph slice K9d-topology — gateway route tables, the gateway hop and link proposals

Status: proposed

**Depends on:** none (K9d-flow, issue #117, has shipped: continuation, the `grpc` and `message` grains and the widened
gate are on `main`)

This spec is GitHub issue #146, the second part of K9d in `docs/agentflow-agentflow-knowledge-graph-k9-proposal.md`
(status `approved`). That proposal is the design and this spec does not repeat it: §5 "Across repositories (K9d)",
Contract C5 "Links (K9d)", Boundaries and Decisions 1 to 49 hold as written, and so do the K9d-flow spec
(`docs/agentflow-issue-117-proposal.md`, Decisions 50 to 55) and K3c's gate, except where this spec says otherwise.

The human's answers to the idea questions (2026-12-09, `questions.md` of run
`20261209-1116-feature-issue-146-knowledge-graph-k9d-topology-r`) settle the scope, each as recommended:

- **Q1 = A. The issue's scope.** The Envoy reader, the gateway hop, `graph links propose|confirm`,
  `config_edit.append_calls` and the dashed `proposed` drawing. `graph links export|import`, the card's
  `calls`/`called_by` and Decision 50's follow-up go to a follow-up backlog item.
- **Q2 = A. Envoy only.** nginx, Traefik, Kong, Kubernetes Ingress and Gateway API, compose, Kubernetes Service and
  Deployment names, Helm values and URL config keys are later backlog items, each with its own hostile-input tests.
- **Q3 = A. Files by name.** `envoy*` or `*.envoy.*` with a `.yaml`, `.yml` or `.json` extension. A file is read as
  Envoy only when its top level has `static_resources` with a route config; anything else gives no endpoint.
- **Q4 = A. Matches and rewrites.** `prefix`, `path` and `path_separated_prefix` matches, with `prefix_rewrite` or no
  rewrite. A `safe_regex` match or a `regex_rewrite` gives no endpoint and is counted as dropped.
- **Q5 = A. Short prefixes.** A gateway prefix needs 2 or more literal segments to match a call
  (`graph_http.CROSS_LITERALS`). A shorter one gives no row and is counted as dropped.
- **Q6 = A. Rows only on declared hops.** `frontend -> gateway` and `gateway -> bff` each make their own rows. A direct
  `frontend -> bff` line does not match through a gateway's rewrite.
- **Q7 = A. Two evidence kinds.** A cluster name that names one repository (kind `name`) proposes `gateway -> <it>`,
  and a consumer's call that matches a gateway prefix (a new kind, `gateway`) proposes `consumer -> gateway`. Both are
  proposals only and never link.
- **Q8 = A. Decision 50 stays open.** Message and gRPC proposals are not in this slice.
- **Q9 = A. Confirm on the CLI only.** The map's details panel for a proposed edge shows its evidence and the
  `agentflow graph links confirm <id>` command. The dashboard writes nothing.

Taken as settled from the K9d-flow spec and K9: relink computes proposals into a separate `proposals` table of
`links.sqlite` (#117 Q5); a proposed edge sets `DEdge.proposed`, is drawn with the existing `dashed` flag and labelled
`proposed` (#117 Q6); Decisions 5, 6, 20, 22 and 48; `workspace.calls` is the only gate; no new config key; a minor
version bump.

## Objective

A frontend that calls its services through an API gateway never links to them. The gateway repository is an Envoy
configuration, the index reads only its README, and the gateway rewrites each path (`/v1/b-kho` → `/v1/bff-kho`), so
a frontend's call path never equals the BFF's route path even with every pair declared.

- **A developer** of the frontend declares `frontend -> gateway` and `gateway -> bff` and types
  `agentflow graph flow "<frontend entry point>"`. The outline goes from the frontend's call, through the gateway's
  route (its prefix, its rewrite and its cluster), to the BFF route the rewritten path reaches, and on into the BFF's
  handler.
- **The same developer**, before declaring anything, types `agentflow graph links propose`. It lists
  `gateway -> bff`, because the gateway's routes send traffic to a cluster called `bff-service`, and
  `frontend -> gateway`, because the frontend's calls match the gateway's prefixes, each with its evidence. They run
  `agentflow graph links confirm <id> <id>` and the two lines are added to their `workspace.calls`.
- **The dashboard's map** draws each proposed pair dashed and labelled `proposed`; its details panel shows the
  evidence and the `confirm` command to copy.
- **Nothing links silently.** A proposal is never a row, never a flow step, and never reaches a prompt, a PR body or
  the context pack. Only a `workspace.calls` line makes a row, as today.
- **No machine detail is stored.** A route's host, address, port and scheme, and every cluster's address, stay out of
  every store, links file, prompt and PR body.

## Assumptions

Read from the code on 2026-12-09 (`main` at 853eef3).

1. **Selection.** `graph_select.language(path)` chooses a contract file by name (`openapi*`, `*.openapi.*`, `swagger*`
   with `.yaml`, `.yml` or `.json`, language `openapi`); `graph_select.LANGUAGES` and `graph_model.LANGUAGES` list every
   language a `files.lang` may hold. An `envoy.yaml` is `unparsed` today.
2. **The YAML reader.** `graph_yaml.scan(text, wanted, max_items)` reads the block style only, asks `wanted(path)` of
   each key and entry, never follows an alias, refuses (and counts as `yaml_anchor`, `yaml_alias`, `yaml_tag`,
   `yaml_flow`, `yaml_complex_key`) the constructs outside its subset, stops at `max_items` (`yaml_cut`) and at
   `MAX_DEPTH` (64). `graph_openapi.extract` is the model of a worker reader: `utf-8-sig`, JSON through `json.loads`
   (`ValueError`/`RecursionError` is `malformed`), YAML through `scan`, notes such as `not_openapi`.
3. **The facts.** `Facts` is a closed schema checked by `graph_model.check_facts`; `LATE_FIELDS` lists the fields a
   cached row may lack. `ROUTE_KINDS = ("http", "rpc", "screen", "msg")`, `NODE_KINDS` has `route`.
4. **The links.** `graph_links.GRAINS = ("package", "module", "proto", "http", "grpc", "message")`,
   `GATED_GRAINS = ("http", "grpc", "message")`, `LINKS_SCHEMA = 1`, and `open_read` refuses a file that lacks any
   table of `_TABLES`. `graph_store.link_key_fits(key, "http")` accepts only `_http_key` (`http:<METHOD>:<template>`).
   `graph_link.link(offer, ask, cap, *, declared=False, ...)` makes the gated rows in steps 5 to 7 only for a declared
   pair, and `graph_workspace._join` joins every declared pair again at every relink.
5. **The HTTP rules.** `graph_http.token_safe`/`token_shaped` turn a segment that could be a secret into `:`,
   `literal_segments` lists a template's literals, `match` and `equal_literals` score a call against a route, and
   `ROUTES_PER_CALL = 10`.
6. **The walk.** `graph_walk.flow` continues a `call` node across a gated row into the provider's store (K9d-flow §1),
   lands on the route the row's `key` names, and goes on from it as from any route. `DEdge.proposed` exists, and
   `graph_diagram.as_json` already sends `"dashed": e.heuristic or e.proposed` and `"proposed"`.
7. **The user file.** `config_edit.save_user` is the one writer of the user file (no symlink followed);
   `layers.workspace_settings` checks `workspace.calls` lines (`<name> -> <name>`, at most `MAX_WORKSPACE_ENTRIES`).
   Nothing writes `workspace.calls` but the Settings page.

## Design

### 1. The Envoy reader (`graph_gateway.py`, in the worker)

`graph_select.language` returns `envoy` for a file whose lower-cased name starts with `envoy` or holds `.envoy.`, and
ends in `.yaml`, `.yml` or `.json` (`envoy.yaml`, `envoy-docker.yaml`, `edge.envoy.json`). `graph_worker.py` sends it
to `graph_gateway.extract(path, data)`, a stdlib module with the rules of `graph_openapi.py`: it only reads, never
follows anything the file names, never expands an alias, and a JSON file goes to `json.loads` (a `ValueError` or
`RecursionError` is `malformed`), anything else to `graph_yaml.scan` with a `wanted` predicate and `MAX_ITEMS`.

What is read, and nothing else:

```
static_resources.listeners[].filter_chains[].filters[].(typed_config|config).route_config.virtual_hosts[].routes[]
    .match.prefix | .match.path | .match.path_separated_prefix | .match.safe_regex (counted, never read)
    .route.cluster | .route.weighted_clusters | .route.cluster_header (counted, never read)
    .route.prefix_rewrite | .route.regex_rewrite (counted, never read)
    .redirect | .direct_response (counted)
```

Not read: `domains`, `static_resources.clusters` (their addresses), `address`, `socket_address`, ports, TLS, headers,
filters other than the route config, `rds` (a dynamic route config: counted as `rds_skipped`). A file whose root has
no `static_resources` gives `not_envoy` and no facts, as `graph_openapi` gives `not_openapi`.

Each route gives at most one `Endpoint` (Contracts):

- `match` is `prefix`, `path` or `sep` (`path_separated_prefix`), and `prefix` its value in the key form of
  `graph_model.route_template`, literal segments only (a `{` or a `:` in Envoy's value refuses it), a trailing `/`
  dropped, each segment through `graph_http.token_safe` so a secret-shaped segment becomes `:` and is no longer a
  literal.
- `rewrite` is `prefix_rewrite` under the same rules, or `""` when there is none. `prefix_rewrite: /` is the root,
  kept as `/`.
- `cluster` is `route.cluster` when it fits `CLUSTER_NAME` (`[A-Za-z0-9_-]{1,100}`, no dot, so no DNS name or
  `outbound|8080||host` form is ever stored) and is not `graph_http.token_shaped`. Anything else drops the route
  (`cluster_skipped`).
- `line` is the line of the route's `match` key.

Dropped and counted, by note: `routes_regex` (a `safe_regex` match), `rewrite_regex`, `routes_no_cluster`
(`weighted_clusters`, `cluster_header`, `redirect`, `direct_response`), `cluster_skipped`, `prefix_skipped` (a value
the grammar refuses), `endpoints_shadowed` (a later route with the same `match` and `prefix` in the file: the first is
kept, as Envoy takes the first match), `endpoints_cut` (past `MAX_ENDPOINTS`), `rds_skipped`, and `graph_yaml`'s
`yaml_*`. A short prefix (fewer than 2 literal segments) is kept as an endpoint: it is the link step that refuses it
(§3), so `graph status` can show it. `graph_yaml`'s block-style subset is not widened in this slice: a route written in
flow style (`match: { prefix: "/x" }`) gives `yaml_flow` and no endpoint, and `graph status` shows that count so the gap
is visible (Decision 63). A JSON file is read in full. A file chosen by name that is not Envoy gives `not_envoy`
and no facts and stays selected as `envoy` (Decision 65).

Bounds: the worker's `DATA_MAX_BYTES`, `MAX_ITEMS` and `MAX_DEPTH` for YAML, an explicit depth limit of
`graph_yaml.MAX_DEPTH` on the walk of a JSON tree, and `MAX_ENDPOINTS` (`graph_model.MAX_ROUTES`). No alias is
followed, so no input loops.

### 2. The store

`graph_resolve.py` makes one `route` node per endpoint, in the file's node, keyed `gw:<match>:<prefix>` (for example
`gw:prefix:/v1/b-x`). Its signature is rebuilt from the checked values only: `<match> <prefix> -> <cluster>
[<rewrite>]`. The store keeps each endpoint's four checked values in an `endpoints` table (`node`, `path`, `line`,
`match`, `prefix`, `rewrite`, `cluster`), created on write-open like `edges_dst_kind` (no schema bump; a store without
it has no endpoints), read back checked against the same grammar. `graph_store.link_key_fits(key, "http")` accepts a
`gw:` key (`_gw_key`) beside `_http_key`, so a gateway row reads back. `graph status` counts `endpoints: N` and the
reader's dropped notes in one line, as it counts calls. `graph card` lists endpoints under a `gw` family of entry
points (a family is a key's text before its first `:`). `EXTRACTOR_VERSIONS` gains `envoy`.

### 3. The gateway hop in links

Two new joins in `graph_link.link`, both gated (`declared=True`, so only for a pair a `workspace.calls` line declares
now), both grain `http`, both `heuristic`:

- **Step 8, consumer → gateway.** The provider offers endpoints. For each HTTP `call` of the consumer (want
  `call:<METHOD>:<template>`), the first endpoint of each provider file, in file order, that holds it gives a row:
  `prefix` and `sep` hold a call whose template starts with the prefix's segments (segment-aligned: Envoy's string
  prefix `/v1/b-k` does not hold `/v1/b-kho`), `path` holds a call whose template equals the prefix. The endpoint's
  prefix needs `CROSS_LITERALS` (2) literal segments; a shorter one gives no row, and the pair's note counts it
  (`short_prefix: N`). The row's `key` is the endpoint's `gw:` key, its `provider_path` the Envoy file, its
  `consumer_path` and `line` the call's, as K9d-flow records them. At most `ROUTES_PER_CALL` rows per call.
- **Step 9, gateway → provider.** The consumer (the gateway) asks with its endpoints. An endpoint takes part only when
  its `cluster` names the provider (§5's `graph_topology.resolve`: exactly one member, and it is this provider). It
  gives one row per provider HTTP route whose template starts with the endpoint's rewritten prefix (`rewrite`, else
  `prefix`), segment-aligned, at most `GATEWAY_ROUTES_PER_ENDPOINT` (50) rows, the rest counted in the pair's note
  (`gateway_rows_cut: N`). The row's `key` is the provider's own route key, its `consumer_path` and `line` the
  endpoint's, and its `via` the endpoint's `gw:` key (Decision 68; every other row has `via` `""`). An endpoint whose
  cluster names no member, or two, gives no row here and is counted (`cluster_unresolved: N`). A gateway whose
  cluster names follow no naming convention therefore links to nothing, and `graph status` and the pair's note say
  how many endpoints were left out (Decision 62).

Both steps spend a work budget like step 5's (`HTTP_WORK`). `graph_workspace._join` passes step 9 the set of cluster
names that resolve to the provider, so `graph_link` stays a pure join of one offer and one ask. Nothing else changes:
`GATED_GRAINS`, `http_gated`, `restricted` and every reader drop a gateway row of an undeclared pair as they drop any
`http` row. A direct `frontend -> bff` line makes no row through a rewrite (Q6).

### 4. The flow across a gateway

A gateway row continues a flow as any `http` row does (K9d-flow §1: outside a run, declared pair, share not `none`,
`SIBLINGS_MAX`, `SIBLINGS_DEADLINE_S`, one budget). The walk lands on the gateway's endpoint `route` node. From an
endpoint node the walk goes on across step 9's rows of that endpoint: the rows whose `consumer_path` and `via` are the
endpoint's file and `gw:` key (`line` alone would not tell them apart in a minified JSON file whose endpoints share
a line; Decision 68):

- When the walk entered the endpoint from a call, it carries that call's template, rewrites it (the endpoint's prefix
  replaced by its rewrite, for `prefix` and `sep`; unchanged for `path` or no rewrite) and keeps only the rows whose
  route template equals the rewritten one, parameters (`:`) matching any segment. So `/v1/b-x/list` crosses to the
  BFF's `/v1/bff-x/list` and to no other route under `/v1/bff-x`.
- When the flow starts at the endpoint (`graph flow "gw:prefix:/v1/b-x"` in the gateway repository), every row of the
  endpoint is followed, under the budget.

The outline prints a gateway node as `gateway <match> <prefix> to <cluster> [rewrite <rewrite>]` (it says
`to`, not an arrow, because `graph_diagram.clean` turns `>` into `_` in every label), and the crossing edges as
K9d-flow prints them (`link http`, `declared <consumer> -> <provider>`):

```
route GET /orders                                src/pages/orders.tsx:4    (index 1a2b3c4d, 2026-12-09)
`- handled_by OrdersPage                         src/pages/orders.tsx:6    (exact)
   `- http  calls GET /v1/b-x/list               src/api/orders.ts:12      (heuristic)
      `- link http  [gateway] gateway prefix /v1/b-x to bff-service rewrite /v1/bff-x  envoy.yaml:40  (heuristic, declared frontend -> gateway)
         `- link http  [bff] route GET /v1/bff-x/list    Api/Orders.cs:8   (heuristic, declared gateway -> bff)
            `- handled_by [bff] OrdersController.List    Api/Orders.cs:9   (exact)
```

`--json` adds no field: the gateway node is a `route` node with its `gw:` key, and its edges carry `grain`,
`evidence`, `src_repo` and `dst_repo` as C2 and K9d-flow fix them. `in` stays this repository only.

### 5. Names and proposals (`graph_topology.py`, pure)

`resolve(name, labels)` finds the repository a cluster name names. Both the name and each member's label are reduced
the same way: split on `-`, `_`, `.`, space and lower-to-upper case boundaries into tokens, lower-cased; the
workspace's common prefix dropped (the first token that more than half of the labels start with, when the workspace
has 3 labels or more); a trailing `service` token and a leading `api` token dropped. The reduced name matches a member
when the token lists are equal. Exactly one match resolves; none or two do not, and say which (`none`, `ambiguous`
with the candidates).

`propose(endpoints, calls, labels, declared)` (Contracts) lists proposals, each a pair `<consumer> -> <provider>` with its
id (Decision 48) and its evidence:

- **`name`**: an endpoint's cluster resolves to a member → proposes `<gateway repo> -> <member>`. Evidence: `ref` the
  cluster name, `repo` the gateway's label, `path` and `line` the endpoint's.
- **`gateway`** (new): a consumer's HTTP call is held by a gateway endpoint (§3's step 8 rule, 2 literal segments) →
  proposes `<consumer> -> <gateway repo>`. Evidence: `ref` the endpoint's `gw:` key, `repo` the consumer's label,
  `path` and `line` the call's.

A pair already in `workspace.calls`, a pair of a member whose `graph.share` is `none`, and a pair of one repository
with itself are never proposed. A cluster name that resolves to no member or to two gives no proposal and is listed
as `unmatched` with its reason and, for `ambiguous`, the candidates' labels. At most `PROPOSALS_MAX` (200) proposals,
`EVIDENCE_MAX` (5) evidence lines each and `UNMATCHED_MAX` (50) unmatched names, each with a `more` count.

Relink (`graph_workspace.relink`) computes the proposals for every ordered pair of linked members, under a work budget
and the relink's deadline, and writes them to a new `proposals` table of `links.sqlite` (#117 Q5), with the unmatched
names. `graph_links.open_read` does not require the table (a file without it has no proposals), `load` reads it
hardened like the rows (every value checked, capped, a bad row dropped), and `LINKS_SCHEMA` stays 1. `graph_pin`
copies rows only: a run's pinned `links.sqlite` holds no `proposals` table, so a proposal cannot reach a run.

### 6. `graph links propose` and `graph links confirm`

- `agentflow graph links propose [--json]` reads the links file's proposals, drops the pairs the user's
  `workspace.calls` declares now, and prints one line per proposal led by its id, its evidence under it, then the
  unmatched names. `--json` is C5's `{"proposals": [...], "more": N}` plus `evidence_more`, `unmatched` and
  `unmatched_more`, exactly as Contracts gives it. With `workspace.graph` off or no links file, it prints `no proposals (the
  workspace graph is off)` or `no proposals (no links file: run agentflow graph build --all)` and exits 0.
- `agentflow graph links confirm N [N ...]` resolves each id against the same list `propose` prints now, all or
  nothing: an id the list does not hold, or that two pairs share, is exit 2 with nothing written. It writes the lines
  through `config_edit.append_calls` and prints `added: <line>` or `already there: <line>` for each, then
  `links follow at the next relink: agentflow graph build --all` (with `workspace.graph_refresh: auto`, the background
  refresh relinks). `confirm` writes the user file only: it opens no sibling store, runs no relink and takes no
  refresh lock (Decision 66).
- Both refuse inside a run (`cannot run inside an agentflow run`, exit 2), as `graph build` does. `agents.GRAPH_READ`
  does not gain `links`, and no MCP tool calls them.

`config_edit.append_calls(lines)` is the one writer of `workspace.calls` lines outside the Settings page: it reads the
user file, checks every line as `layers.workspace_settings` does and the result against `MAX_WORKSPACE_ENTRIES`,
appends the new ones to `workspace.calls` (creating the list when absent, keeping comments), and writes through the
path `save_user` uses (no symlink followed). It refuses inside a run. It returns `(added, already_there)`.

### 7. The map

The `repos` view (`graph_walk.repos`, CLI `graph diagram repos`, MCP `graph_diagram`, the dashboard's Graph tab) draws
each proposal the user has not declared as an edge with `DEdge.proposed` set, its label `proposed`, dashed through the
existing flag; a declared pair keeps today's drawing. The details panel of a proposed edge shows its evidence lines
and the command `agentflow graph links confirm <id>` as text to copy. `GET /api/graph/node` answers only a node id of
the serving repository's own store, so it cannot answer a pair, and no route is added (Decision 67): in the `repos`
view's answer (`GET /api/graph?view=repos`, its scoped form, `graph diagram repos --json` and the MCP `graph_diagram`
tool, all through `graph_diagram.as_json`), an edge with `proposed` set gains one additive key, `"proposal": {"n",
"line", "evidence": [{"kind", "ref", "repo", "path", "line"}], "evidence_more", "command": "agentflow graph links
confirm <n>"}`, built from the links file's checked values only; `graph.js` shows it as text. The dashboard writes
nothing and has no Confirm button (Q9). A `flow` draws no proposal and keeps K9b's `-> leaves repository` for a call no
declared row covers (Decision 64).

## Commands

```bash
# What K9d-topology adds
agentflow graph links propose [--json]           # proposals with their evidence, and the unmatched cluster names
agentflow graph links confirm N [N ...]          # append the named pairs to workspace.calls (user file); refused in a run

# Changed outputs
agentflow graph status                           # gains `endpoints: N` and the dropped counts of an Envoy file
agentflow graph flow TARGET                      # crosses a declared gateway: call -> gateway endpoint -> provider route
agentflow graph diagram repos                    # proposals dashed and labelled `proposed`

# While working (the files a task touched)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_gateway.py --import-mode=prepend -q
uvx ruff@0.17.4 check .

# Before the PR
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q
```

## Contracts

Every interface below is internal to the engine; the dashboard's one change, how a proposed edge's evidence reaches
the map, is the `proposal` key of §7 (Decision 67). Every addition is optional on read, so a store, a cached facts row or a links file written before this
slice reads as "no endpoints, no proposals" and nothing breaks (K9 C6). Names follow the existing modules: a repository
is an id in a store or links table and a label (`graph_workspace.Member.label`) in what a person reads or a
`workspace.calls` line names.

```python
# graph_model.py
LANGUAGES += ("envoy",)
ENDPOINT_MATCHES = ("prefix", "path", "sep")         # Envoy's prefix, path, path_separated_prefix
CLUSTER_NAME = re.compile(r"[A-Za-z0-9_-]{1,100}")  # no dot: a DNS name is never a cluster name here
@dataclass(frozen=True)
class Endpoint:
    match: str    # one of ENDPOINT_MATCHES
    prefix: str   # a key template ("/" + segments, route_path_ok); every segment a literal the file wrote, or ":"
                  # where graph_http.token_safe replaced a secret-shaped one; never "/" alone, never a trailing "/"
    rewrite: str  # the prefix_rewrite in the same form, "/" for the root, or "" when the route has none
    cluster: str  # CLUSTER_NAME, not graph_http.token_shaped
    line: int     # 1-based; the `match` key's line in YAML, the JSON line search's line (graph_openapi's rule) in JSON
# Facts gains endpoints: tuple[Endpoint, ...] = (); LATE_FIELDS gains "endpoints"; check_facts checks each field
# against the grammar above and refuses the whole reply on a miss, as it does for routes.
def gw_key(match: str, prefix: str) -> str     # "gw:<match>:<prefix>", e.g. "gw:prefix:/v1/b-x"
EXTRACTOR_VERSIONS["envoy"] = 1

# graph_gateway.py (worker, stdlib; imports graph_model, graph_http, graph_yaml only)
LANG = "envoy"
MAX_ENDPOINTS = graph_model.MAX_ROUTES
def extract(path: str, data: bytes) -> Facts   # never raises; a fault is a note
# notes (Facts.notes, each "<name>" or "<name> N" as graph_openapi writes them): not_envoy, malformed,
#   routes_regex, rewrite_regex, routes_no_cluster, cluster_skipped, prefix_skipped, endpoints_shadowed,
#   endpoints_cut, rds_skipped, and graph_yaml's yaml_*

# graph_select.py: language(path) -> "envoy" when the lower-cased file name starts with "envoy" or holds ".envoy.",
#   and ends in ".yaml", ".yml" or ".json"; LANGUAGES += ("envoy",). The openapi rule is checked first.

# graph_store.py
@dataclass(frozen=True)
class StoredEndpoint:
    node: str     # the endpoint's route node id
    path: str     # the Envoy file
    line: int
    match: str; prefix: str; rewrite: str; cluster: str   # as graph_model.Endpoint, checked again on read
# table `endpoints (node TEXT, path TEXT, line INTEGER, match TEXT, prefix TEXT, rewrite TEXT, cluster TEXT)`,
#   created on write-open (no schema bump); a store without it reads as no endpoints
def endpoints_of(conn, path: str | None = None) -> tuple[StoredEndpoint, ...]
    # one file's endpoints, or all; sorted by (path, line, node); a row failing a check is dropped; at most
    # MAX_ENDPOINTS per file
# link_key_fits(key, "http") accepts _http_key or _gw_key; _gw_key is "gw:" + one of ENDPOINT_MATCHES + ":" + a prefix
#   of the Endpoint.prefix grammar

# graph_link.py (pure)
GATEWAY_ROUTES_PER_ENDPOINT = 50
@dataclass(frozen=True)
class GatewayEndpoint:
    path: str; line: int; match: str; prefix: str; rewrite: str; cluster: str   # a StoredEndpoint without its node
# Offer gains endpoints: tuple[GatewayEndpoint, ...] = ()   (step 8: the gateway as provider)
# Ask gains endpoints: tuple[GatewayEndpoint, ...] = ()     (step 9: the gateway as consumer)
def link(offer: Offer, ask: Ask, cap: int = ROWS_PER_PAIR, *, declared: bool = False,
         shared_types: frozenset[str] = frozenset(),
         clusters: Mapping[str, str] = {}) -> tuple[tuple[Row, ...], str]
#   clusters: each cluster name of ask.endpoints -> the id of the one member graph_topology.resolve names, or ""
#     when it names none or two; the caller builds it once per relink
#   step 8 (declared): the ask's call: wants against offer.endpoints. Row(provider=offer.repo, provider_path=the
#     Envoy file, package_path="", key=gw_key(match, prefix), grain="http", consumer=ask.repo, consumer_path and
#     line = the call's, confidence="heuristic"), at most graph_http.ROUTES_PER_CALL rows per call
#   step 9 (declared): the ask's endpoints with clusters[cluster] == offer.repo against offer.http.
#     Row(provider=offer.repo, provider_path=the route's file, package_path="", key=the route's http: key,
#     grain="http", consumer=ask.repo, consumer_path and line = the endpoint's, confidence="heuristic",
#     via=the endpoint's gw_key(match, prefix); every other step's rows keep via="")
# Row gains via: str = ""   (checked with graph_store's _gw_key when set; "" otherwise)
#   pair notes gain "short_prefix N", "gateway_rows_cut N", "cluster_unresolved N" (an endpoint whose name maps to
#     "" or is absent), in the note's existing "<name> N" form

# graph_topology.py (pure; reads no file and no clock; imports graph_link and graph_http only)
PROPOSALS_MAX = 200; EVIDENCE_MAX = 5; UNMATCHED_MAX = 50
EVIDENCE_KINDS = ("name", "gateway")                      # this slice's kinds of K9 C5's Evidence.kind
@dataclass(frozen=True)
class Evidence:
    kind: str     # one of EVIDENCE_KINDS
    ref: str      # "name": the cluster name; "gateway": the endpoint's gw: key
    repo: str     # the label of the repository the evidence was read in
    path: str     # repository-relative
    line: int
@dataclass(frozen=True)
class Proposal:
    n: str        # sha256("<consumer> -> <provider>".encode()).hexdigest()[:6] (Decision 48)
    consumer: str # labels, as a workspace.calls line names them
    provider: str
    evidence: tuple[Evidence, ...]   # sorted by (kind, repo, path, line, ref), at most EVIDENCE_MAX
    more: int = 0                    # evidence lines past EVIDENCE_MAX (additive to C5)
@dataclass(frozen=True)
class Unmatched:
    name: str     # the cluster name
    reason: str   # "none" | "ambiguous"
    candidates: tuple[str, ...]      # the labels it names, sorted; () for "none"
    repo: str; path: str; line: int  # the gateway's label and the endpoint's place
@dataclass(frozen=True)
class Resolution:
    label: str    # the one label the name names, or ""
    reason: str   # "" when resolved, else "none" | "ambiguous"
    candidates: tuple[str, ...]
@dataclass(frozen=True)
class Proposals:
    proposals: tuple[Proposal, ...]  # sorted by (consumer, provider), at most PROPOSALS_MAX
    more: int                        # proposals past PROPOSALS_MAX
    unmatched: tuple[Unmatched, ...] # sorted by (repo, path, line, name), at most UNMATCHED_MAX
    unmatched_more: int
def tokens(name: str, common: str) -> tuple[str, ...]   # §5's reduction; common == "" drops no prefix
def common_prefix(labels: Sequence[str]) -> str         # §5's first token, or "" (fewer than 3 labels, or none)
def resolve(name: str, labels: Sequence[str]) -> Resolution
def propose(endpoints: Sequence[tuple[str, GatewayEndpoint]],   # (gateway label, endpoint)
            calls: Sequence[tuple[str, Want]],                  # (consumer label, an http call: want)
            labels: Sequence[str],                              # the linked members' labels
            declared: Collection[tuple[str, str]]) -> Proposals # (consumer, provider) label pairs to leave out
    # replaces C5's propose(endpoints, members, links, calls); a pair of one label with itself is never proposed

# graph_links.py
# tables `proposals (consumer TEXT, provider TEXT, n TEXT, kind TEXT, ref TEXT, repo TEXT, path TEXT, line INTEGER,
#   more INTEGER)` (one row per kept evidence line; consumer, provider, repo are repository ids, mapped to labels
#   through `repos` on read; `more` the pair's Proposal.more), `unmatched (name TEXT, reason TEXT, candidates TEXT,
#   repo TEXT, path TEXT, line INTEGER)` (candidates: ids joined by ","), and `topology_counts (name TEXT PRIMARY
#   KEY, n INTEGER)` (names "proposals_more", "unmatched_more"). All three are optional on read and not in _TABLES.
# load() checks every value (ids against `repos`, n against [0-9a-f]{6} and the pair's own hash, kind against
#   EVIDENCE_KINDS, ref against CLUSTER_NAME or _gw_key, path through safe_path, line >= 1, counts >= 0), drops a
#   bad row, and reads at most PROPOSALS_MAX * EVIDENCE_MAX and UNMATCHED_MAX rows.
# table `rows` gains a column `via TEXT NOT NULL DEFAULT ''` (the endpoint's gw: key on a step-9 row, "" on every
#   other); save() writes it, load() reads a file without the column as "" and checks a non-empty value with _gw_key
#   (a bad row is dropped); graph_pin copies it with the rows. The column is additive: LINKS_SCHEMA stays 1.
# LinkSet gains topology: graph_topology.Proposals = <empty Proposals>; LINKS_SCHEMA stays 1.
# graph_pin copies repos, pairs and rows only: a run's links.sqlite has none of the three tables.

# graph_workspace.py
# _join(...) builds `clusters` once per relink (resolve over the linked members' labels) and passes it to link();
#   it computes graph_topology.propose over the stores it read and writes LinkSet.topology. A focused relink
#   (relink(focus=...)) recomputes the evidence of every pair it joins again and keeps the old file's proposals of the
#   pairs it keeps, as it does for rows; unmatched names are recomputed for each gateway whose store it read.

# graph_walk.py
# ROUTE_KINDS_BY_PREFIX gains ("gw:", "gateway"); flow() steps from a gw: route node across step 9's rows of that
#   endpoint (rows matching consumer_path and via), filtered by the entering call's rewritten template (§4); repos() sets DEdge.proposed on the edge of an
#   undeclared proposal's pair (one edge per ordered pair, beside any declared edge of the same two repositories)
# graph_card.py: FAMILIES gains "gw" after "msg" (a family is a key's text before its first ":")
# graph_diagram.py: as_json adds, to an edge with proposed set (and to no other), "proposal": {"n", "line", "evidence":
#   [{"kind", "ref", "repo", "path", "line"}], "evidence_more", "command"}; DEdge gains the optional checked proposal
#   it is built from, set by graph_walk.repos() from LinkSet.topology (labels and checked values only). No route is
#   added: graph_view's GET /api/graph/node is unchanged and answers own-store node ids only.

# config_edit.py
def append_calls(lines: Sequence[str], path: Path | None = None) -> tuple[tuple[str, ...], tuple[str, ...]]
    # (added, already there), each in the order given; path is the user file (None: the one save_user writes).
    # All or nothing: a line failing layers.workspace_settings' check, or a result past MAX_WORKSPACE_ENTRIES, raises
    # EditError naming the line by its 1-based position, never its text; inside a run (AGENTFLOW_RUN or
    # AGENTFLOW_GRAPH_SNAPSHOT set) it raises Refused. A line already there (after the same normalisation as
    # workspace_settings) is not written twice.

# flow.py
# `graph links propose [--json]`, `graph links confirm N [N ...]` (N: [0-9a-f]{6}, at least one)
# inside a run (AGENTFLOW_RUN or AGENTFLOW_GRAPH_SNAPSHOT set): "error: graph links <cmd> cannot run inside an
#   agentflow run (<NAME> is set)", exit 2, nothing read or written
# exit codes: 0 done (or nothing to propose); 2 an argument fails the id grammar, an id the current list does not hold
#   or holds twice, or in a run, with nothing written; 1 the links file is unusable (graph_store.Unusable) or
#   append_calls raises EditError, with nothing written
```

`graph links propose --json` prints, with labels and checked values only:

```json
{"proposals": [{"n": "a1b2c3", "line": "web -> gateway", "consumer": "web", "provider": "gateway",
                "evidence": [{"kind": "gateway", "ref": "gw:prefix:/v1/b-x", "repo": "web",
                              "path": "src/api/orders.ts", "line": 12}],
                "evidence_more": 0}],
 "more": 0,
 "unmatched": [{"name": "payments", "reason": "ambiguous", "candidates": ["payments-api", "payments-web"],
                "repo": "gateway", "path": "envoy.yaml", "line": 52}],
 "unmatched_more": 0}
```

K9 C5's keys keep their meaning (`more` counts proposals past the cap); `evidence_more`, `unmatched` and
`unmatched_more` are added. With the workspace graph off or no links file, `--json` prints the same object with empty
lists and zero counts, and the text form prints the sentence §6 gives. The text form prints, per proposal, `<n>  <line>`
and under it one indented line per evidence line, `<kind>  <ref>  <repo>  <path>:<line>`, then `  and N more` when
`evidence_more` is not 0; then `unmatched:` and one line per name, `<name>  <reason>[ (<candidates>)]  <repo>
<path>:<line>`.

## Project structure

```
agentflow/graph_gateway.py       new: the Envoy reader (worker, stdlib)
agentflow/graph_topology.py      new: pure name rules, resolve, propose
agentflow/graph_model.py         Endpoint, Facts.endpoints, LANGUAGES, EXTRACTOR_VERSIONS
agentflow/graph_select.py        envoy file names
agentflow/graph_worker.py        the envoy extractor
agentflow/graph_resolve.py       endpoint route nodes, gw: keys
agentflow/graph_store.py         endpoints table, endpoints_of, _gw_key in link_key_fits
agentflow/graph_link.py          steps 8 and 9
agentflow/graph_links.py         proposals and unmatched tables, read optional and hardened
agentflow/graph_workspace.py     cluster sets per pair, proposals at relink
agentflow/graph_pin.py           copies rows only (no proposals in a run)
agentflow/graph_walk.py          gateway step in flow, proposed edges in repos
agentflow/graph_report.py        the gateway node's outline line; status counts; propose text and JSON
agentflow/graph_card.py          the gw family of entry points
agentflow/graph_view.py          proposed edge details
agentflow/dashboard_ui/graph.js  proposed edge details panel (evidence, command as text)
agentflow/config_edit.py         append_calls
agentflow/flow.py                graph links propose|confirm
agentflow/tests/fixtures/graph/k9d-topology/   frontend, gateway (envoy.yaml), bff, svc-a fixture repositories
agentflow/tests/test_graph_gateway.py, test_graph_topology.py, test_graph_links_gateway.py (new)
docs/agentflow-playbook.md       §17 and §18: the gateway hop and proposals
CHANGELOG.md, pyproject.toml, agentflow/pack.py   the version bump
```

## Testing strategy

pytest, as the suite runs it; no test calls a real model or GitHub.

- **Reader unit tests** (`test_graph_gateway.py`): the fixture `envoy.yaml` gives the expected endpoints (prefix,
  rewrite, cluster, line); `path` and `path_separated_prefix`; each dropped kind gives its note and no endpoint
  (`safe_regex`, `regex_rewrite`, `weighted_clusters`, `cluster_header`, `redirect`, `rds`); a file with no
  `static_resources` gives `not_envoy`; the JSON form gives the same facts as the YAML form; the language choice by
  name (and `front-envoy.yaml`, `config.yaml` stay `unparsed`); `envoy-notes.yaml` with no `static_resources` is
  selected as `envoy` and gives `not_envoy` and no facts (Decision 65); a flow-style route gives `yaml_flow`, no
  endpoint, and shows in `graph status` (Decision 63).
- **Hostile input:** a file at the worker's size cap; 10,000 routes (`endpoints_cut`, bounded time); nesting past
  `MAX_DEPTH` in YAML and in JSON (bounded, no `RecursionError` escapes); anchors and aliases (an alias loop is never
  followed: `yaml_alias`); flow collections (`yaml_flow`); a tab indent (`malformed`); secret-shaped prefix segments
  and cluster names (never stored); a cluster named as a DNS name, an IP or `outbound|8080||host` (dropped); a
  `socket_address` with a host and port (absent from every node, table and note). A leak test walks every node,
  endpoint, link row, proposal and outline built from the fixtures and fails on any host, address, port or scheme
  written in the fixture files.
- **Links** (`test_graph_links_gateway.py`): with `frontend -> gateway` and `gateway -> bff` declared, the
  frontend's call to `/v1/b-x/list` gives a step 8 row keyed `gw:prefix:/v1/b-x` and the BFF's `/v1/bff-x/list` gives
  a step 9 row; with either line removed, that hop has no row; a direct `frontend -> bff` line gives no row; a
  one-segment prefix gives no row and counts `short_prefix`; a segment-unaligned prefix holds nothing; a cluster that
  names no member or two gives no step 9 row and counts `cluster_unresolved` (a gateway whose cluster names follow no
  convention links to nothing: Decision 62); a step 9 row carries its endpoint's `gw:` key in `via` and every other
  row has `via` `""`; a links file without the `via` column reads as `""`; caps and the work budget.
- **Flow:** the outline and JSON cross both hops and land on the BFF's handler, and stop at the gateway endpoint when
  `gateway -> bff` is undeclared; two endpoints of a one-line JSON file that share a line each follow only their own
  rows (`via`, Decision 68); a call covered only by a proposal still ends at `-> leaves repository` (Decision 64);
  inside a run the flow stops at the first link, as today.
- **Topology** (`test_graph_topology.py`): `tokens`, `common_prefix`, `resolve` (`bff-service`, `BffService`,
  `API_BFF` → `bff`; none; ambiguous); `propose` evidence, ids (Decision 48), caps, a declared pair never proposed.
- **CLI:** `propose` text and JSON; `confirm` writes the lines (and a second time reports `already there`), refuses
  an unknown or shared id with nothing written, refuses inside a run, never follows a symlinked user file.
- **Links file:** a file without the `proposals` table still opens; hostile proposal rows are dropped; a pinned run
  file holds no proposals.
- **Map:** `repos` JSON sends a proposed pair with `proposed: true` and `dashed: true`; `test_dashboard_js.py` checks
  the details panel sets the evidence and command as text; the proposed edge's `proposal` key holds only checked
  values, a declared edge has none, and `GET /api/graph/node` and the route list are unchanged (Decision 67).
- The golden files `agentflow/tests/fixtures/explain/*.txt` are unchanged.

## Boundaries

- **Always:** treat every byte of an Envoy file as hostile; store names, never addresses; keep `workspace.calls` the
  only gate of a row; run `uvx ruff@0.17.4 check .`; bump the version and add the changelog line.
- **Ask first:** widening the reader to another gateway, compose or Helm; reading a file by its content instead of its
  name; any config key; letting the dashboard write the user file.
- **Never:** store or print a host, address, port, scheme or file path read from a config; make a row from a
  proposal; put a proposal into a prompt, a PR body, the context pack or a run's pinned links; follow a YAML alias or
  anything the file names; add a third-party import; change the golden files.

The plan adds `security-and-hardening` and the `security-auditor` agent: the slice adds a worker reader of untrusted
files and a writer of the user file.

## Success criteria

1. **Indexed.** The fixture gateway's `envoy.yaml` gives one `gw:` route node per kept route, with prefix, rewrite and
   cluster, and `graph status` counts them and the dropped ones; no host, port or address is stored (the leak test).
2. **Two hops.** With `frontend -> gateway` and `gateway -> bff` declared, the frontend's call to `/v1/b-x/list` and
   the BFF route `/v1/bff-x/list` give `http` rows on both pairs, and `graph flow` from the frontend's entry point
   reaches the BFF's handler through the gateway endpoint.
3. **Proposals.** `graph links propose` lists `gateway -> bff` with `name` evidence (`bff-service`) and
   `frontend -> gateway` with `gateway` evidence; `confirm <id>` writes the line; an ambiguous or unknown cluster
   name is listed as unmatched and never linked or proposed.
4. **Bounded.** A huge, deeply nested or aliased Envoy file finishes within the worker's limits with notes, and a
   secret-shaped value is never stored.
5. **No silent link.** No proposal appears in a row, a prompt, a PR body, the context pack or a run's pinned links.
6. **The map** draws a proposed pair dashed and labelled `proposed`, and its details show the evidence and the
   `confirm` command.
7. The golden files are unchanged, and playbook §17/§18 describe the gateway hop and the proposals.

## Out of scope (deferred)

- **Follow-up backlog item** (Q1, Q8): `graph links export|import`, the card's `calls`/`called_by`, and Decision 50
  (keeping a confirmed name-only message match so that it makes a row), with message and gRPC proposals. A person
  adds it to `backlog.yml` after the merge (a run's agent may not write the backlog file); the plan's last task names
  it in its summary.
- Other readers (Q2): nginx, Traefik, Kong, Kubernetes Ingress and Gateway API, API-management route files, compose
  and Kubernetes names, Helm values and URL config keys.
- Envoy beyond Q3/Q4: other file names (`front-envoy.yaml`), dynamic route configs (`rds`, xDS resource files),
  regex matches and rewrites, `weighted_clusters`, `cluster_header`, header and method matchers.
- A bounded reader of flat flow mappings of scalars in `graph_yaml` (Envoy's inline `match: { prefix: "/" }` form);
  a later backlog item with its own hostile-input tests (Decision 63).
- A proposal drawn in a flow, as a terminal dashed `proposed` node (Decision 64).
- A focused relink run by `graph links confirm` (Decision 66).
- A direct `consumer -> provider` row through a gateway's rewrite (Q6).
- A Confirm button on the dashboard (Q9).
- Constant and wrapper call reading in C#/TypeScript (a separate issue).

## Amendments

- The issue asks for "a K9d-topology spec under `docs/specs/`"; this spec is `docs/agentflow-issue-146-proposal.md`,
  where the step that drafted it and the K9d-flow spec put a module's proposal.
- Q3's answer says a non-Envoy file "stays `unparsed`". The selection state is decided by name, before the file is
  read, so such a file is selected as `envoy` and gives `not_envoy` and no facts, as a non-OpenAPI `openapi.yaml`
  gives `not_openapi` (Decision 65).
- K9 §5 and Contract C5 say "the `repos` view and a flow draw proposals dashed and labelled `proposed`". In this slice
  only the `repos` view draws them: a flow keeps `-> leaves repository` for a call no declared row covers, so a flow
  shows only rows the user's `workspace.calls` gates (Decision 64). The K9 proposal names this in its Amendments.
- K9 C5's `Evidence.kind` gains `gateway`, and `propose --json` gains `unmatched` (the issue: "a name that matches no
  repository, or two, gives no proposal and says so").
- K9 §5 keeps the endpoint's "name" for every topology source; for Envoy it is the cluster name only, and the route
  key is `gw:<match>:<prefix>`.
- API review (2026-12-09): K9 C5's `propose(endpoints, members: Sequence[Member], links: LinkSet, calls)` becomes
  `propose(endpoints, calls, labels, declared) -> Proposals`, so `graph_topology` stays pure and never sees a
  `Member` (a path) or a `LinkSet`; `Proposal` gains `more`, and `propose --json` gains `evidence_more`, `unmatched`
  and `unmatched_more` (additive to C5's keys). `graph_link.link` takes `clusters` as a name-to-provider-id map rather
  than a set, so it can count `cluster_unresolved` while it stays a pure join; `Ask` gains `endpoints` beside
  `Offer`'s, as step 9 reads the gateway on the asking side. The card's family is `gw` (`graph_card.FAMILIES` is a
  key's text before its first `:`), not `gateway`; the outline still prints the word `gateway`.

## Open Questions

None open. Q1 to Q7 below are resolved; later questions are added here.

**Resolved (2026-12-09, grilling of the open questions, each as recommended)**

- **Q1 — Must a cluster name the provider for a `gateway -> provider` row?** Yes: step 9 joins an endpoint only to the
  one provider its cluster name resolves to; none or two matches gives no row and counts `cluster_unresolved` (§3,
  §5, Contracts `link`, Decision 62).
- **Q2 — YAML flow style.** The block-style subset stays in this slice and `graph status` shows the `yaml_flow` count;
  a bounded flow-mapping reader is a later backlog item with its own hostile-input tests (§1, Out of scope,
  Decision 63).
- **Q3 — A flow's proposed step.** Only the `repos` view draws proposals; a flow keeps `-> leaves repository`, and K9
  §5's "and a flow" is recorded as an amendment (§7, Amendments, Decision 64).
- **Q4 — A file chosen by name that is not Envoy.** It is selected as `envoy` and gives `not_envoy` and no facts, as
  a non-OpenAPI `openapi.yaml` gives `not_openapi`; no worker reply changes a selection state (§1, Amendments,
  Decision 65).
- **Q5 — After `confirm`.** It writes the user file only and prints that links follow at the next relink (§6,
  Decision 66).

**Resolved (2026-12-09, API review, each as recommended)**

- **Q6 — Which answer carries a proposed edge's evidence to the map.** No new route: a `proposed` edge in the `repos`
  view's `as_json` answer gains one additive `proposal` key, built from checked values only (§7, Contracts
  `graph_diagram.py`, Decision 67).
- **Q7 — How a step-9 row names its endpoint.** `rows` gains `via TEXT NOT NULL DEFAULT ''` (the endpoint's `gw:` key
  on a step-9 row, `""` elsewhere, read as `""` from an older file; `LINKS_SCHEMA` stays 1), and the walk matches on
  `consumer_path` and `via` (§3, §4, Contracts `Row` and `graph_links.py`, Decision 68).

## Decisions

These continue the numbering of the K9 proposal (1 to 49) and the K9d-flow spec (50 to 55), which hold as written.

| # | Decision | Where |
|---|---|---|
| 56 | An Envoy route is a `route` node keyed `gw:<match>:<prefix>`, with its checked prefix, rewrite and cluster in the store's `endpoints` table; no host, address, port or scheme is read. | §1, §2 |
| 57 | A cluster name is `[A-Za-z0-9_-]{1,100}` and not token-shaped: a dotted (DNS) name is dropped, never cut to its first label. | §1 |
| 58 | A gateway prefix holds a call only segment-aligned and only with 2 literal segments; the first endpoint of a file that holds it wins, as Envoy's first match does. | §3 |
| 59 | The gateway hop is two gated `http` rows on two declared pairs; at flow time the entering call's template is rewritten and matched whole against the provider's routes. | §3, §4 |
| 60 | Proposals live in an optional `proposals` table of `links.sqlite` (`LINKS_SCHEMA` stays 1), are never pinned into a run, and are drawn only in the `repos` view. | §5, §7 |
| 61 | `confirm` and `append_calls` refuse inside a run; neither is a read-only graph command, an MCP tool or a dashboard action. | §6 |
| 62 | Step 9 is cluster-gated: an endpoint joins only the one provider its cluster name resolves to, and an endpoint whose cluster resolves to none or two makes no row and is counted as `cluster_unresolved`. A wrong row is a false edge in every flow and in `graph impact`; a missing one is counted. | §3, §5 |
| 63 | `graph_yaml`'s block-style subset is not widened in this slice; flow-style Envoy routes are counted as `yaml_flow` in `graph status`, and a bounded flow-mapping reader is a later backlog item. | §1 |
| 64 | A flow draws no proposal: only the `repos` view does, and K9 §5's "and a flow" is amended. | §7, Amendments |
| 65 | A file chosen as `envoy` by name and not Envoy gives `not_envoy` and no facts and stays selected as `envoy`, as K3b's `not_openapi`; a worker reply never changes a selection state. | §1, Amendments |
| 66 | `graph links confirm` writes only the user file and prints that links follow at the next relink: it opens no sibling store, runs no relink and takes no refresh lock. | §6 |
| 67 | A proposed edge's evidence reaches the map through an additive `proposal` key of the `repos` view's `as_json` answer, built from checked values only; no route is added. | §7, Contracts |
| 68 | `rows` gains `via TEXT NOT NULL DEFAULT ''`, the endpoint's `gw:` key on a step-9 row and `""` elsewhere, read as `""` from an older file; `LINKS_SCHEMA` stays 1, and a flow from an endpoint follows the rows matching `consumer_path` and `via`. | §3, §4, Contracts |

## Next step

Approve this spec by changing `Status: proposed` to `Status: approved`, then `writing-plans` (lane: feature). The plan
adds `security-and-hardening` and the `security-auditor` agent: the slice adds a worker reader of untrusted files and
the engine's second writer of the user file.
