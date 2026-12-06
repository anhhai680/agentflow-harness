# Knowledge graph K9d-flow: flows across repositories, messages and gRPC — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A flow out continues across a pair that a `workspace.calls` line declares, outside a run, into the sibling's
route and on through its handler. Message consumers and publishes, and gRPC clients and servers, are read from C# and
Node code, and two new link grains (`grpc`, `message`) sit behind the widened `workspace.calls` gate.

**Architecture:** The facts come first. `graph_model` gains the `msg` route kind and `Call.kind`. The worker's
readers (`graph_msg_csharp.py` and `graph_msg_script.py`, which are new, plus gRPC in `graph_http_csharp` and
`graph_http_script`) emit them from `graph_bind`'s tables. `graph_resolve` turns them into routes, `handled_by` and
in-repository `calls` edges. `graph_store`'s offer and ask, `graph_link`'s steps 6 and 7 and `graph_workspace._join`
make the cross-repository rows. `graph_walk.flow` takes a `siblings` opener (`graph_workspace.siblings`) and walks on in
the provider's store from the row's route, under one budget. `graph_report` and `graph_diagram` name each sibling node
by its repository.

**Tech Stack:** Python 3.12, stdlib `sqlite3` + `pyyaml`, pytest; the worker's tree-sitter walkers (already pinned);
the dashboard's plain JS (`dashboard_ui/graph.js`).

**Spec:** `docs/agentflow-issue-117-proposal.md` (K9d-flow). It rests on
`docs/agentflow-agentflow-knowledge-graph-k9-proposal.md` (§5, Contracts C1, C2, C4, C6, Decisions 1–49) and on K9b's
walk (`docs/specs/agentflow-knowledge-graph-k9b.md`, plan `docs/plans/2026-12-06-agentflow-knowledge-graph-k9b-agentflow-knowledge-graph-k9b.md`).
Where the spec's Project structure says "steps 6 (message) and 7 (grpc)", its Contracts govern: **step 6 is gRPC and
step 7 is messages**.

## Global Constraints

- The engine's dependencies stay stdlib + `pyyaml>=6`. The worker's tree-sitter pins and `graph_worker.py.lock` do not change.
- No project strings in the engine (`test_portability.py`'s `DENYLIST`). Fixture names are invented.
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical (`git diff --exit-code agentflow/tests/fixtures/explain/`).
- No config key is added or changed. `config_edit.py` and playbook §14 are not touched. A pack's `workspace.calls` is still ignored with a warning.
- `SCHEMA_VERSION` stays 2. `LINKS_SCHEMA` stays 1. `graph_links.Pair` gains no column.
- Constants (verbatim): `ROUTE_KINDS = ("http", "rpc", "screen", "msg")`, `CALL_KINDS = ("http", "grpc", "msg")`, `MSG_NAME = re.compile(r"[A-Za-z0-9._/:#-]{1,200}")`, `GRPC_WANT = "grpcsvc:"`, `MSG_WANT = "msgcall:"`, `GRAINS = ("package", "module", "proto", "http", "grpc", "message")`, `GATED_GRAINS = ("http", "grpc", "message")`, `TYPE_NAMES_MAX = OFFER_MAX`, `SIBLINGS_MAX = 8` (in `graph_walk`), `SIBLINGS_DEADLINE_S = 5.0` (in `graph_workspace`).
- `EXTRACTOR_VERSIONS`: `csharp` `"3"` → `"4"`, and `typescript`, `tsx` and `javascript` `"4"` → `"5"`, all bumped once, in Task 1.
- A sibling's node carries only its kind, a `graph_diagram.clean` label, its repository-relative path and line, its checked key and its confidence. It never carries text, a signature, a doc, a summary or `why`. `--why` and `--include-tests` read this repository only.
- Nothing crosses without a line: every `GATED_GRAINS` row passes `http_gated(links, graph_workspace.allowed_calls())` now, and continuation never runs inside a run (`AGENTFLOW_RUN` or `AGENTFLOW_GRAPH_SNAPSHOT` present, even empty).
- Never store or print a host, address, port, scheme, account id or absolute path. A message name that is a URL or ARN keeps only its last path segment or resource name.
- Every inferred edge and row is `heuristic`, except a gRPC row that names its package, matched one route, and is not coarse on either side.
- Test command, written `PYTEST <files>` below: `uv run --no-project --with pyyaml --with pytest pytest <files> --import-mode=prepend -q`.
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!` after every task.
- Security: Tasks 2, 6, 7, 8 and 11 read untrusted code or open sibling stores. Each carries `security-and-hardening` checks, and the final review uses the `security-auditor` agent (spec Boundaries).

## Decisions this plan makes (each within the spec's text)

1. **Per-repository walkers, one budget.** `graph_walk._Out` is split into a shared `_Budget` (`kept`, `dropped`, `layers`, `edges`, `targets`, `leaves`, `branches`, `limit`, `stopped`, `max_nodes`) and one `_Out` per repository it reads (`conn`, its caches, `member` id, `prefix`). This repository's `_Out` has `prefix=""`. A sibling's `_Out` has `prefix=f"{member}|"`, and every id it hands to `_Budget` carries that prefix. A sibling's `_Out` is never asked for `why` or tests. `_In` is unchanged apart from Decision 4.
2. **Lookup keys, as `httpseg:` is for HTTP.** A gRPC route (from a proto file or from code) also provides `grpcm:<Service>/<method>`, where `<method>` has its first letter lower-cased. A gRPC call wants `grpcsvc:<path>`, which is linkable, and `grpcm:<Service>/<method>` for the lookup. A file with a code `rpc` route wants `grpcm:` for each one. A publish wants `msgcall:<name>`, which is linkable, and `msg:<name>` for the lookup. A consumer route provides `msg:<name>`. `offer`, `ask` and `link_digest` never read `grpcm:` keys or `msg:` wants. Like `httpseg:`, these keys never leave the store.
3. **A code `rpc` route's keys are derived keys.** `graph_resolve.derived_keys` gives a code `rpc` route's `grpc:<Service>/<Method>` and `grpcm:` keys only when no `proto` file the index names under that `grpcm:` key has a `grpc:` route ending in `<Service>/<Method>`. When one does, `resolve` makes neither the route node nor its keys. That proto route gets the `handled_by` edge instead.
4. **Calls are matched when the walk runs, as K9b does for HTTP.** A `grpc` or `msg` call node finds its routes in `_Out.matches`. The `calls` edges stored from a method to a `route` (Task 5) are not stepped along directly in `out`: the walk shows them through the call node, so one route is not shown twice. In `in`, a route whose key starts with `msg:` or `grpc:` takes the `symbol` sources of its `calls` edges as steps (its publishers and clients), and every other route stays a stop.
5. **A missing sibling route.** When the provider's store opens but has no non-model `route` node named by the row's key, the walk keeps the terminal `link` node (`link:<provider>:<provider_path>:<key>`) and hangs it under the call node. Its label ends with ` (sibling index has no such route)`. When the opener gives `None` (deadline, cap, refused), the link node is the same, without that suffix.
6. **A crossing back into this repository** (`row.provider == here`, which a chain makes) goes on in this repository's own walker and opens nothing.
7. **A consumer that is a lambda.** The walker writes `handler=""`. `graph_resolve` then takes the innermost method holding the route's line, `heuristic` (`_handlers` with a `msg` route and no handler).
8. **Labels.** `graph_http.key_text` renders `msg:<name>` as `msg:<name>` (checked with `MSG_NAME`). `grpc:` keys keep their K9b text. A call node's label is `calls <METHOD> <path>` for HTTP (unchanged), `calls <Service>/<Method>` for gRPC and `publishes msg:<name>` for messages.
9. **Decision 53 changes counts.** Every declared pair is now joined again at every relink. An existing test that asserts `RelinkResult.joined` or `unchanged`, or `graph build --all`'s `links: N pairs joined` line, with a `workspace.calls` line present, is updated to the new count. No other assertion in it changes.
10. **`_link_nodes` with `siblings`.** With an opener, `_link_nodes` skips each row the walk handled at a call node, whether it crossed or ended at a terminal link there. Without an opener (inside a run, or K9b's callers), `_link_nodes` is unchanged for every grain.
11. **Every reader of rows knows the new grains.** `graph_link.matching` treats `grpc` and `message` rows like `http` rows. `graph_impact.row_text` writes `<path>:<line> calls <Service>/<Method> (grpc, <conf>), from <provider_path>` and `<path>:<line> publishes msg:<name> (message, <conf>), from <provider_path>`.
12. **`type_names`' "class-kind".** A symbol node counts as class-kind when its name has no `.` and its signature's words before the first `(` include `class`, `interface`, `record` or `struct`. It also counts the last segment of each `type:` key the store provides. Each name must fully match `[A-Za-z_][A-Za-z0-9_]{0,199}`.

### Question this plan asked (spec_gap; answered A)

- **Q1: the consumer label in `declared <consumer label> -> <provider label>`.** Contracts fix that string in the
  outline's confidence column. For a crossing from a sibling's call node, the consumer label is that node's
  `DNode.repo`. For a crossing from this repository, `DNode.repo` is `""` and `Indexed.repo` is `""` (both fixed by
  C1/C2), and `flow_lines(sub, target, commit)` has no other way to learn this repository's label.
  **Answered A (2026-12-06):** `Subgraph` gains `here: str = ""`, this repository's `graph_impact.label`. `flow` sets it only
  when the walk made a crossing, so every K9b output stays byte-identical. `flow_lines` uses it, and `flow_json` does
  not emit it. (Not chosen: B, printing `declared -> <provider label>` with no new field.)

## Review Focus

1. **A sibling store whose route row passes the key grammar but holds an unsafe path** (absolute, `..`, a control character). Expected: the crossing lands nowhere (terminal link node, no sibling path printed). Pinned in Task 10: `test_a_sibling_route_with_an_unsafe_path_is_not_landed_on`.
2. **A chain that comes back into this repository** (`web -> backend` and `backend -> web` both declared). Expected: the walk ends, each node prints once (`(see above)` for a repeat), and no store is opened for `web`. Pinned in Task 10: `test_a_chain_back_into_this_repository_reuses_its_store_and_ends`.
3. **A Node gRPC client's lower-cased method** (`reserve`) against a proto's `Reserve`, and two methods that differ past the first letter (`reServe`). Expected: the first matches and the second does not. Pinned in Task 3 (`test_step_6_folds_only_the_first_letter`) and Task 5 (`test_grpc_call_matches_with_the_first_letter_folded`).
4. **A literal publish named like a type** (`Publish("OrderPlaced")`) against a consumer of `type:OrderPlaced`. Expected: no edge and no row, because the names differ. Pinned in Task 5 (`test_a_literal_name_never_matches_a_type_name`) and Task 3 (`test_step_7_literal_vs_type_name`).
5. **A sibling route node of `model` trust named by the row's key.** Expected: it is never landed on, and the walk keeps a terminal link with the missing-route suffix. Pinned in Task 10: `test_a_model_trust_sibling_route_is_not_landed_on`.

---

## File Structure

```
agentflow/graph_model.py      ROUTE_KINDS msg; CALL_KINDS, MSG_NAME, GRPC_WANT, MSG_WANT; Call.kind; call_want;
                              check_facts (_route msg, _call kinds, cached row without kind); EXTRACTOR_VERSIONS  (Task 1)
agentflow/graph_http.py       message_name (the name rule); key_text msg:                                         (Task 1)
agentflow/graph_link.py       KeyedRoute; Offer.grpc/.messages; call_lines over every kind; link(declared=,
                              shared_types=) steps 6 and 7; matching covers grpc/message                         (Tasks 2, 3)
agentflow/graph_store.py      _grpc_key, _msg_key, _grpcsvc_key, _msgcall_key; calls_of every kind; link_key_fits;
                              offer/ask/_line/link_digest; type_names                                            (Task 2)
agentflow/graph_links.py      GRAINS, GATED_GRAINS, http_gated widened, load's recorded-calls check              (Task 3)
agentflow/graph_impact.py     row_text for grpc and message                                                      (Task 3)
agentflow/graph_workspace.py  _join in two passes with shared_types; declared pairs always rejoined (Task 4);
                              SIBLINGS_DEADLINE_S, siblings(here) opener (Task 11)
agentflow/graph_resolve.py    route_key msg; provided/wanted/derived_keys; handled_by for msg and rpc; calls edges;
                              code-route drop                                                                    (Task 5)
agentflow/graph_bind.py       the messaging and gRPC table rows for C# and Node, and their gates          (Tasks 6, 7, 8)
agentflow/graph_msg_csharp.py NEW. read(walk, root, imports) -> graph_http.Found: C# consumers (msg routes) and
                              publishes (msg calls) from graph_bind's tables. Imported by graph_syntax_csharp only (Task 6)
agentflow/graph_msg_script.py NEW. read(walk, root, imports) -> graph_http.Found: the same for TypeScript/TSX/JavaScript.
                              Imported by graph_syntax only                                                      (Task 7)
agentflow/graph_syntax_csharp.py, graph_syntax.py   merge the message reader's Found into the facts         (Tasks 6, 7)
agentflow/graph_http_csharp.py, graph_http_script.py   gRPC client calls and server code routes                  (Task 8)
agentflow/graph_walk.py       call nodes for grpc/msg; _found msg:; _In route callers (Task 9); SIBLINGS_MAX,
                              _Budget/_Out split, siblings, crossing, DEdge.evidence, Subgraph.here (Task 10)
agentflow/graph_report.py     flow_lines crossing; flow_json id/repo/src_repo/dst_repo/evidence; _flow_key       (Tasks 9, 12)
agentflow/graph_diagram.py    as_json node "repo", empty "key" for a sibling's node                              (Task 12)
agentflow/dashboard_ui/graph.js  a node with a repo drawn as a link node, no click                              (Task 12)
agentflow/flow.py, graph_view.py   pass the opener outside a run                                                (Task 13)
agentflow/tests/fixtures/graph/k9d/{web,backend,contracts,gateway}/   the fixture workspace                     (Task 14)
docs/agentflow-playbook.md §17, §18 "Topology and messages"; ARCHITECTURES.md; CLAUDE.md; CHANGELOG.md;
pyproject.toml; agentflow/pack.py                                                                                (Task 15)
```

New test files: `test_graph_msg_csharp.py` (Task 6), `test_graph_msg_script.py` (Task 7), `test_graph_grpc.py` (Task 8),
`test_graph_flow_k9d.py` (Tasks 9, 10, 12; hand-built stores, reusing `test_graph_flow_k9b.build`), `test_graph_k9d.py`
(Task 14; the fixture workspace, reusing `test_graph_workspace`'s `git_repo`, `write_user`, `build_all`, `links`).

---

### Task 1: The model: `msg` routes, `Call.kind`, the name rule

**Files:**
- Modify: `agentflow/graph_model.py` (constants at 29–62, `Route`/`Call` at 128–144, `_CALL_KEYS` at 412, `_route` at 489, `_call` at 558)
- Modify: `agentflow/graph_http.py` (`key_text` at 207; new `message_name`)
- Test: `agentflow/tests/test_graph_model.py`, `agentflow/tests/test_graph_http.py`

**Interfaces:**
- Consumes: none.
- Produces:

```python
# graph_model.py
ROUTE_KINDS = ("http", "rpc", "screen", "msg"); CALL_KINDS = ("http", "grpc", "msg")
MSG_NAME = re.compile(r"[A-Za-z0-9._/:#-]{1,200}"); GRPC_WANT = "grpcsvc:"; MSG_WANT = "msgcall:"
@dataclass(frozen=True)
class Call:  method: str; path: str; line: int; how: str; kind: str = "http"
def call_want(call: Call) -> str        # "call:<METHOD>:<path>" | GRPC_WANT + path | MSG_WANT + path
# graph_http.py
def message_name(raw: str) -> str | None
    # a URL (scheme://...) keeps its last non-empty path segment; an ARN (arn:...) keeps the part after its last ":" or
    # "/"; then None unless MSG_NAME.fullmatch and no "/"- or ":"-separated segment is token_shaped. "type:<Name>" passes as is.
def key_text(key: str) -> str | None    # + "msg:<name>" -> "msg:<name>" when MSG_NAME fits the name
```

- `check_facts`: a `msg` route has `method == ""`, `path` that passes `MSG_NAME`, and a `handler` of `""` or an `ident`. An `rpc` route keeps today's check. `_call` accepts a record with keys `{method, path, line, how}` (a cached row, which reads as `kind="http"`) or `{method, path, line, how, kind}`. `http` keeps today's checks. A `grpc` call needs `rpc_path_ok(path)`, `method` equal to the path's method, and `how == "client"`. A `msg` call needs `method == ""`, `MSG_NAME.fullmatch(path)` and `how == "client"`. `to_json` writes `kind`.

- [x] **Step 1: Write the failing tests** (`test_graph_model.py`)
  - `test_a_cached_call_without_kind_reads_as_http`: `check_facts` of a facts JSON whose call is `{"method": "GET", "path": "/a", "line": 1, "how": "client"}` gives `Call("GET", "/a", 1, "client", "http")`.
  - `test_msg_route_and_calls_check`: parametrized. Rejected: a `msg` route with `method="GET"`; a `msg` call with path `"a*"`, with path `"x" * 201`, with `how="declared"`; a `grpc` call with path `"Orders"`, and one whose `method` is not the path's method; a call with `kind="sms"`; `kind=1`. Accepted: `Route("msg", "", "orders.placed", "", 3, "", "", "Consumer.Consume")` and `Call("Reserve", "shop.Orders/Reserve", 4, "client", "grpc")`.
  - `test_call_want_per_kind`: the three keys above, exactly.
  - `test_extractor_versions_bumped`: `EXTRACTOR_VERSIONS["csharp"] == "4"` and each JS language `== "5"`.
- [x] **Step 2: Write the failing tests** (`test_graph_http.py`)
  - `test_message_name`: `"orders.placed"` → itself; `"amqp://user:pw@host:5672/vhost/orders"` → `"orders"`; `"https://sqs.eu-west-1.amazonaws.com/123456789012/orders-queue"` → `"orders-queue"`; `"arn:aws:sns:eu-west-1:123456789012:order-events"` → `"order-events"`; `"orders.*"` → None; `"x" * 10_000` → None; a 40-character mixed-case token-shaped segment (`token_shaped` true) → None; `"type:OrderPlaced"` → itself.
  - `test_key_text_msg`: `key_text("msg:orders.placed") == "msg:orders.placed"`, and `key_text("msg:a b")` is None.
- [x] **Step 3: Run them to see them fail.** `PYTEST agentflow/tests/test_graph_model.py agentflow/tests/test_graph_http.py`. Expected: FAIL (`CALL_KINDS`, `call_want` and `message_name` are not defined).
- [x] **Step 4: Implement** the constants, `Call.kind`, `call_want`, the `check_facts` cases, the version bumps, `message_name` and the `key_text` branch.
- [x] **Step 5: Run** `PYTEST agentflow/tests/test_graph_model.py agentflow/tests/test_graph_http.py agentflow/tests/test_graph_store.py`. Expected: PASS.
- [x] **Step 6: Commit.** "Add message routes, call kinds and the message name rule to the graph model."

**Depends on:** none

---

### Task 2: The store: gRPC and message keys, offer, ask, `type_names`

**Files:**
- Modify: `agentflow/graph_link.py` (`Offer` at 103, new `KeyedRoute`, `call_lines` at 394)
- Modify: `agentflow/graph_store.py` (`calls_of` at 956, key checks at 1002–1059, `offer` at 1098, `_line` at 1156, `ask` at 1189, `link_digest` at 1229; new `type_names`)
- Test: `agentflow/tests/test_graph_store.py`

**Interfaces:**
- Consumes: Task 1's `Call.kind`, `call_want`, `MSG_NAME`, `GRPC_WANT`, `MSG_WANT`.
- Produces:

```python
# graph_link.py
@dataclass(frozen=True)
class KeyedRoute: key: str; path: str; coarse: bool
# Offer gains (after http): grpc: tuple[KeyedRoute, ...] = (); messages: tuple[KeyedRoute, ...] = ()
def call_lines(facts: Facts) -> dict[str, int]   # call_want(call) -> its lowest line, for every kind
# graph_store.py
def link_key_fits(key, grain) -> bool            # + "grpc": _grpc_key; "message": _msg_key
def calls_of(conn, path, cap=CALLS_MAX) -> list[tuple[str, int]]   # every kind's want key
def offer(conn, repo_id, *, check=None) -> Offer # + grpc then msg route keys, after HTTP, inside OFFER_MAX
def ask(conn, repo_id, *, check=None) -> Ask     # last query reads call:, grpcsvc:, msgcall:
TYPE_NAMES_MAX = OFFER_MAX
def type_names(conn, cap=TYPE_NAMES_MAX) -> frozenset[str]   # Decision 12; sqlite3.Error propagates
```

- The key checks: `_grpc_key` is `"grpc:"` + `rpc_path_ok`. `_msg_key` is `"msg:"` + `MSG_NAME`. `_grpcsvc_key` is `GRPC_WANT` + `rpc_path_ok`. `_msgcall_key` is `MSG_WANT` + `MSG_NAME`. `_call_key` accepts `call:`, `grpcsvc:` and `msgcall:` keys, and `_wanted_key` accepts all three. `_line` gives a `grpcsvc:` or `msgcall:` want its lowest call line, as it does for `call:` today. `link_digest` counts `grpc:` and `msg:` provides and `grpcsvc:` and `msgcall:` wants. It never counts `grpcm:` keys or a `msg:` want (Decision 2).
- Security: each value read from another repository's store is checked with its grammar and `safe_path` before it is kept, as for `http:`. Every new query keeps the inner `LIMIT cap * SCAN_FACTOR` and calls `tick()` on each row.

- [x] **Step 1: Write the failing tests** (`test_graph_store.py`; stores built with `graph_store.begin`, `put_file`, `put_facts`, `set_keys` and `publish`, as the existing offer and ask tests do)
  - `test_link_key_fits_grpc_and_message`: `("grpc:shop.Orders/Reserve", "grpc")` and `("grpc:Orders/Reserve", "grpc")` fit, and so does `("msg:orders.placed", "message")`. `("grpc:Orders", "grpc")`, `("msg:a*", "message")`, `("msg:orders", "grpc")` and `("http:GET:/a", "message")` do not.
  - `test_calls_of_lists_every_kind`: a file whose facts hold one HTTP, one gRPC and one msg call gives their three want keys, by line.
  - `test_offer_reads_grpc_and_msg_routes_after_http`: provides `grpc:shop.Orders/Reserve`, `msg:orders.placed`, `grpcm:Orders/reserve` and `msg:` with a bad name. The offer has one `grpc` and one `messages` `KeyedRoute`, and no `grpcm:` key.
  - `test_ask_keeps_grpcsvc_and_msgcall_wants_even_when_provided_locally`: a file wants `msgcall:orders.placed` and another provides `msg:orders.placed`. The ask holds the want at the call's line (Decision 52). A `msg:` want and a `grpcm:` want are not in the ask.
  - `test_ask_reads_call_kinds_last_within_the_cap`: with `ASK_MAX` monkeypatched to 3 and two module wants, one call-kind want is kept.
  - `test_link_digest_moves_with_a_msgcall_want_not_with_grpcm`: adding a `msgcall:` want moves the digest, and adding a `grpcm:` provide does not.
  - `test_type_names`: a symbol with the signature `public record OrderPlaced(Guid Id)`, a symbol `Orders.Place` (dotted, left out), a provided `type:Contracts.Messages.OrderShipped`, and a symbol named `9bad` give `{"OrderPlaced", "OrderShipped"}`. With `cap=1`, one name.
  - `test_offer_and_ask_drop_unsafe_rows`: a `grpc:` provide at the path `/etc/x.cs` and a `msgcall:` want at `../x.ts` are dropped.
- [x] **Step 2: Run them to see them fail.** `PYTEST agentflow/tests/test_graph_store.py`. Expected: FAIL.
- [x] **Step 3: Implement** the key checks, `KeyedRoute`, the `Offer` fields, `call_lines`, `calls_of`, the `offer`, `ask`, `_line` and `link_digest` changes, and `type_names`.
- [x] **Step 4: Run** `PYTEST agentflow/tests/test_graph_store.py agentflow/tests/test_graph_link.py agentflow/tests/test_graph_build.py`. Expected: PASS.
- [x] **Step 5: Commit.** "Read gRPC and message keys in the store's offer and ask, and list a store's type names."

**Depends on:** Task 1

---

### Task 3: The linker's steps 6 and 7, and the widened gate

**Files:**
- Modify: `agentflow/graph_link.py` (docstring steps, `link` at 155, `matching` at 489)
- Modify: `agentflow/graph_links.py` (`GRAINS` at 36, `load` at 189–225, `http_gated` at 257)
- Modify: `agentflow/graph_impact.py` (`row_text` at 151)
- Modify: `agentflow/graph_workspace.py:624` (the keyword rename only)
- Test: `agentflow/tests/test_graph_link.py`, `agentflow/tests/test_graph_links.py`, `agentflow/tests/test_graph_impact.py`

**Interfaces:**
- Consumes: Task 2's `KeyedRoute`, `Offer.grpc`, `Offer.messages`, the `grpcsvc:` and `msgcall:` wants.
- Produces:

```python
def link(offer: Offer, ask: Ask, cap: int = ROWS_PER_PAIR, *, declared: bool = False,
         shared_types: frozenset[str] = frozenset()) -> tuple[tuple[Row, ...], str]
GRAINS = ("package", "module", "proto", "http", "grpc", "message"); GATED_GRAINS = ("http", "grpc", "message")
def http_gated(links: LinkSet, calls) -> LinkSet   # drops every GATED_GRAINS row of an undeclared pair
```

- Step 6 (gRPC, only with `declared`): a `grpcsvc:<[pkg.]S/M>` want matches each `offer.grpc` route whose key's path has the same `S` and the same `M` with the first letter folded, and the same package when the want names one (the package is the owner's part before its last `.`). It makes at most `ROUTES_PER_CALL` routes a want, sorted by key then path. Each row has grain `grpc`, `provider_path = package_path = route.path`, `key` = the route's key, the want's path and line, and is `exact` only when the want names a package, exactly one route matched and neither side is coarse, else `heuristic`.
- Step 7 (messages, only with `declared`): a `msgcall:<name>` want matches each `offer.messages` route whose key equals `"msg:" + name`. It makes at most `ROUTES_PER_CALL` providing files a want. A name starting with `type:` matches only when its `<Name>` is in `shared_types`. The rows have grain `message` and are always `heuristic`.
- Both steps' rows are counted in the cap and in the note, as step 5's are. The module docstring lists steps 6 and 7.
- `load` drops a `GATED_GRAINS` row whose pair's recorded `calls` is off. `http_gated` keeps its name, and its docstring says it gates every grain in `GATED_GRAINS` (spec Amendments).

- [x] **Step 1: Write the failing tests**
  - `test_link.py::test_step_6_grpc_rows`: a want `grpcsvc:shop.Orders/Reserve` against the routes `grpc:shop.Orders/Reserve` and `grpc:other.Orders/Reserve` gives one `exact` row. The want `grpcsvc:Orders/Reserve` gives two `heuristic` rows. With `declared=False`, no row.
  - `test_link.py::test_step_6_folds_only_the_first_letter`: `grpcsvc:Orders/reserve` matches `grpc:Orders/Reserve`, and `grpcsvc:Orders/reServe` does not.
  - `test_link.py::test_step_7_message_rows`: `msgcall:orders.placed` against `msg:orders.placed` gives one `heuristic` `message` row with the provider's key. A short literal, `msgcall:events` against `msg:events`, also gives a row (Decision 51).
  - `test_link.py::test_step_7_type_name_needs_shared_types`: `msgcall:type:OrderPlaced` against `msg:type:OrderPlaced` gives no row with `shared_types=frozenset()` and one row with `frozenset({"OrderPlaced"})`.
  - `test_link.py::test_step_7_literal_vs_type_name`: `msgcall:OrderPlaced` against `msg:type:OrderPlaced` gives no row, even with `shared_types={"OrderPlaced"}`.
  - `test_link.py::test_steps_6_and_7_count_in_the_cap`: `cap=2` with 3 matching wants gives 2 rows and the note `1 rows past the cap of 2`.
  - `test_link.py::test_matching_covers_grpc_and_message`: a `grpc` row and a `message` row are each matched by their own consumer path.
  - `test_links.py::test_http_gated_drops_grpc_and_message_of_an_undeclared_pair` and `test_links.py::test_load_drops_a_message_row_whose_pair_calls_is_off`.
  - `test_links.py::test_an_older_grain_set_drops_new_rows`: with `GRAINS` monkeypatched to the K3c tuple, `load` drops the `grpc` and `message` rows and keeps the rest (`LINKS_SCHEMA` stays 1).
  - `test_impact.py::test_row_text_grpc_and_message`: the two texts of Decision 11.
- [x] **Step 2: Run them to see them fail.** `PYTEST agentflow/tests/test_graph_link.py agentflow/tests/test_graph_links.py agentflow/tests/test_graph_impact.py`. Expected: FAIL.
- [x] **Step 3: Implement** steps 6 and 7, the `declared` rename (and its one caller at `graph_workspace.py:624`), `GRAINS`, `GATED_GRAINS`, `load`, `http_gated`, `matching` and `row_text`. Update every test that passes `http=` to pass `declared=`.
- [x] **Step 4: Run** the three files above and `agentflow/tests/test_graph_workspace.py`. Expected: PASS.
- [x] **Step 5: Commit.** "Join gRPC and message rows for declared pairs, and gate them as HTTP rows are gated."

**Depends on:** Task 2

---

### Task 4: The relink: shared types, two passes, declared pairs always rejoined

**Files:**
- Modify: `agentflow/graph_workspace.py` (`_join` at 568–642)
- Test: `agentflow/tests/test_graph_workspace.py`

**Interfaces:**
- Consumes: Task 2's `graph_store.type_names`, and Task 3's `link(..., declared=, shared_types=)`.
- Produces: `_join` keeps its signature. A pair in `calls` is always `fresh`, whether or not it is focused, and whatever its digests are (Decision 53).

- First pass: every fresh pair runs `link(offer, ask)` with `declared=False`. Second pass: each fresh declared pair runs `link(offer, ask, declared=True, shared_types=...)`, and its rows replace the first pass's rows for that pair. `shared_types` is the union of `type_names(Q)` over every third member Q (neither end) such that both ends reach Q. An end reaches Q through a `module` row with provider Q, or an npm or Go `package` row with provider Q (`graph_link.FILE_ECOSYSTEMS`), among the first pass's rows and the kept pairs' rows. Each Q's `type_names` is read once a relink, through `_read`'s deadline check and memo (a new `what` of `"types"`). A Q whose read fails adds no names, and the pair is still joined.
- Security: Q's store is already open as hostile input (`_open`). `type_names` checks every name, and its `sqlite3.Error` is caught as `_READ_ERRORS`.

- [x] **Step 1: Write the failing tests.** Use the K9d fixture pieces that Task 14 adds, but in `tmp_path`: three repositories built here with `git_repo`. `contracts` is a C# package (a `.csproj` with `PackageId`, and `OrderPlaced` in namespace `Orders.Contracts`). `web` and `backend` each reference it and write `using Orders.Contracts;`. Hand-written facts are fine: no grammar is needed when the facts are put straight into the store, as `test_graph_flow_k9b.build` does.
  - `test_a_type_name_row_needs_a_shared_package`: with `web -> backend` declared, a `msgcall:type:OrderPlaced` want in `web` and a `msg:type:OrderPlaced` route in `backend` give one `message` row.
  - `test_a_copied_type_gives_no_row_even_when_declared`: the same, but each repository defines `OrderPlaced` itself and neither references `contracts`. No `message` row is made (Decision 50).
  - `test_every_declared_pair_is_joined_again_at_every_relink`: after `relink()`, `relink(focus=<contracts id>)` has `joined >= 1` for `(backend, web)`, and drops the `msg:type:` row once `contracts` no longer defines the type and is rebuilt.
  - `test_relink_counts_with_a_declared_line`: two `relink()` calls in a row, with nothing changed and one line declared, give `joined == 1` the second time.
- [x] **Step 2: Run them to see them fail.** `PYTEST agentflow/tests/test_graph_workspace.py`. Expected: FAIL.
- [x] **Step 3: Implement** the two passes, `shared_types` and the rejoin rule. Then update the existing counts Decision 9 names, and only those.
- [x] **Step 4: Run** `PYTEST agentflow/tests/test_graph_workspace.py agentflow/tests/test_graph_cli.py agentflow/tests/test_graph_refresh_run.py`. Expected: PASS.
- [x] **Step 5: Commit.** "Join declared pairs again at every relink, with the type names of the packages they share."

**Depends on:** Task 3

---

### Task 5: The resolver: message and gRPC routes, handlers and in-repository edges

**Files:**
- Modify: `agentflow/graph_resolve.py` (`route_key` at 313, `provided` at 414, `wanted` at 723, `derived_keys` at 374, `_handlers` at 1608, `resolve` at 1788–1860)
- Test: `agentflow/tests/test_graph_resolve_k9.py`

**Interfaces:**
- Consumes: Task 1's `Route` kind `msg`, `Call.kind`, `call_want`.
- Produces: `route_key(route)` gives `msg:<path>` for `msg`, and `grpc:<path>` for `rpc` (unchanged). The keys of Decisions 2 and 3.

- `resolve`:
  - Each `msg` route gets `handled_by` from `_handlers`, or from `_script_handlers` for JS (Decision 7).
  - Each code `rpc` route that is not shadowed (Decision 3) gets `handled_by` to its `handler`. Its `grpcm:` lookup finds the proto routes ending in `<Service>/<Method>`, and each of them gets `handled_by` to the same handler: `exact` for one route, `heuristic` for several (spec §3).
  - Each `msg` call makes a `heuristic` `calls` edge from the innermost method whose span holds its line (else a `references` edge from the file) to each `msg:` route that `index.providers("msg:" + name)` names, this file included, at most `ROUTES_PER_CALL`.
  - Each `grpc` call does the same through `grpcm:`, keeping the routes whose package matches when the call names one.
  - None of this runs for `coarse` facts.
- Security: every bound of `resolve` holds. The lookups go through `index.providers` once a key (memoized as in `_call_targets`) and are charged to `MAX_HTTP_WORK`. A server whose base names itself (`class OrdersBase : OrdersBase`) makes no edge to itself (`add` already refuses `src == dst`).

- [x] **Step 1: Write the failing tests** (`test_graph_resolve_k9.py`, over hand-made `Facts` and the existing in-memory index helper)
  - `test_msg_route_key_and_handled_by`: a C# `msg` route with `handler="OrderConsumer.Consume"` gives the node `route:...#msg:type:OrderPlaced` and an `exact` `handled_by` edge to that method. With `handler=""` inside `Worker.Run`, the edge goes to `Worker.Run` and is `heuristic`.
  - `test_publish_calls_each_consumer_in_the_repository`: a publish of `orders.placed` in `A.Place` and a consumer in another file give a `heuristic` `calls` edge `A.Place -> route msg:orders.placed`. A publish outside any method gives a `references` edge from the file.
  - `test_a_literal_name_never_matches_a_type_name`: a publish of `OrderPlaced` and a consumer of `type:OrderPlaced` give no edge.
  - `test_grpc_call_matches_with_the_first_letter_folded`: a JS call `Orders/reserve` matches the proto route `grpc:shop.Orders/Reserve`, and a call `Orders/reServe` does not.
  - `test_server_override_with_and_without_the_proto`: with no proto, the code route `grpc:Orders/Reserve` exists, provides `grpc:Orders/Reserve`, and is `handled_by` `OrdersService.Reserve`. With `orders.proto` (package `shop`), no code route node exists, its keys are not derived, and `grpc:shop.Orders/Reserve` is `handled_by` `OrdersService.Reserve`, `exact`.
  - `test_wants_and_provides_of_the_new_kinds`: a publish wants `msgcall:orders.placed` and `msg:orders.placed`. A gRPC call wants `grpcsvc:shop.Orders/Reserve` and `grpcm:Orders/reserve`. A proto route provides `grpcm:Orders/reserve`.
  - `test_resolve_bounds_hold_for_5000_consumers`: one file with 5,000 `msg` routes of one name and a publish elsewhere makes at most `ROUTES_PER_CALL` `calls` edges.
- [x] **Step 2: Run them to see them fail.** `PYTEST agentflow/tests/test_graph_resolve_k9.py`. Expected: FAIL.
- [x] **Step 3: Implement** the changes above.
- [x] **Step 4: Run** `PYTEST agentflow/tests/test_graph_resolve_k9.py agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_build.py agentflow/tests/test_graph_k9_csharp.py agentflow/tests/test_graph_k9_node.py`. Expected: PASS.
- [x] **Step 5: Commit.** "Resolve message consumers, gRPC servers and their in-repository callers."

**Depends on:** Task 1

---

### Task 6: C# messages: the tables and the reader

**Files:**
- Modify: `agentflow/graph_bind.py` (new C# rows)
- Create: `agentflow/graph_msg_csharp.py`
- Modify: `agentflow/graph_syntax_csharp.py:198-207` (merge the reader's `Found` into routes and calls, then call `Found.notes()`)
- Test: `agentflow/tests/test_graph_msg_csharp.py` (needs the grammars: `need_grammars()`)

**Interfaces:**
- Consumes: Task 1's `Route("msg", ...)`, `Call(..., kind="msg")` and `graph_http.message_name`.
- Produces: `graph_msg_csharp.read(walk, root, imports: Sequence[Import]) -> graph_http.Found`, and these `graph_bind` tables:

```python
MSG_GATES = {"csharp": {   # library -> the `using` namespaces that turn its row on (graph_http.imports_any)
    "masstransit": ("MassTransit",), "nservicebus": ("NServiceBus",), "servicebus": ("Azure.Messaging.ServiceBus",),
    "rabbitmq": ("RabbitMQ.Client",), "kafka": ("Confluent.Kafka",),
    "aws": ("Amazon.SQS", "Amazon.SimpleNotificationService")}}
MSG_CONSUMER_BASES = {"csharp": {"IConsumer": ("masstransit", "Consume"), "IHandleMessages": ("nservicebus", "Handle")}}
MSG_PUBLISH_TYPED = {"csharp": {"Publish": ("masstransit", "nservicebus"), "Send": ("masstransit", "nservicebus")}}
MSG_REGISTER = {"csharp": {"CreateProcessor": "servicebus", "BasicConsume": "rabbitmq", "Subscribe": "kafka",
                           "ReceiveMessageAsync": "aws"}}       # a consumer's name: the first literal argument
MSG_PUBLISH_NAMED = {"csharp": {"CreateSender": "servicebus", "BasicPublish": "rabbitmq", "ProduceAsync": "kafka",
                                "Produce": "kafka", "SendMessageAsync": "aws", "PublishAsync": "aws"}}
```

- Name sources:
  - A typed consumer or publish gives `type:<simple name of T>`, from `IConsumer<T>`, `Publish<T>(...)`, `Publish(new T(...))` and `Send(new T(...))`.
  - A named call takes its first literal argument. `BasicPublish(exchange, routingKey)` takes the exchange, or the routing key when the exchange is `""`. AWS calls take the literal `QueueUrl` or `TopicArn` member of the request object. Either way the value goes through `message_name`.
  - A registered consumer's handler is the method named by `ProcessMessageAsync += H` or by the handler argument. A lambda gives `handler=""` (Decision 7).
  - A route's line is the class line for a typed consumer and the call's line for a registered one. A call's line is the invocation's line.
- A name that is not wholly literal (concatenation past `graph_http.OPERANDS_MAX`, or a hole) gives no fact. A name `message_name` refuses is counted with `found.skip("routes")` or `found.skip("calls")`, which becomes a note. Nothing else is noted, and the name is never rewritten.
- Security: the reader reads the tree only. It follows no file, no include and no URL. Every list it reads is cut at `SCAN`, and `Found.notes()` cuts the routes at `MAX_ROUTES` and the calls at `MAX_CALLS`. No value leaves without `message_name` or `ident`.

- [x] **Step 1: Write the failing tests** (`test_graph_msg_csharp.py`, through `graph_syntax.extract(path, data, "csharp")`)
  - `test_masstransit_consumer_and_publish`: `class OrderConsumer : IConsumer<OrderPlaced> { public Task Consume(...) }` gives `Route("msg", "", "type:OrderPlaced", "", <class line>, ..., handler="OrderConsumer.Consume")`. `await bus.Publish(new OrderPlaced(id));` gives `Call("", "type:OrderPlaced", <line>, "client", "msg")`.
  - `test_nservicebus_handler`, `test_service_bus_processor_and_sender`, `test_rabbitmq_consume_and_publish` (exchange, then the routing key when the exchange is `""`), `test_kafka_subscribe_and_produce`, `test_sqs_and_sns_last_segment_only`: one consumer route and one publish call each, with the names fixed in each test.
  - `test_no_gate_no_fact`: the same MassTransit code without `using MassTransit;` gives no route and no call.
  - `test_hostile_names`: a queue named `"amqp://user:secret@10.0.0.1:5672/orders"` is stored as `orders`, and no stored value contains `10.0.0.1`, `5672`, `secret` or `amqp`. A 10,000-character topic gives no fact and the note `calls_skipped: 1`. A credential-looking topic gives no fact and a note. The wildcard topic `"orders.*"` gives no fact.
  - `test_5000_consumers_are_bounded`: 5,000 `IConsumer<T>` classes in one file give `MAX_ROUTES` routes and a `routes_cut` note.
  - `test_lambda_consumer_has_no_handler`: `processor.ProcessMessageAsync += async args => {...};` gives `handler=""`.
- [x] **Step 2: Run them to see them fail.** `PYTEST agentflow/tests/test_graph_msg_csharp.py`. Expected: FAIL (no module `graph_msg_csharp`).
- [x] **Step 3: Implement** the tables, the reader and the merge in `graph_syntax_csharp`.
- [x] **Step 4: Run** `PYTEST agentflow/tests/test_graph_msg_csharp.py agentflow/tests/test_graph_syntax_csharp.py agentflow/tests/test_graph_k9_csharp.py agentflow/tests/test_portability.py`. Expected: PASS.
- [x] **Step 5: Commit.** "Read C# message consumers and publishes from the messaging libraries' names."

**Depends on:** Task 1

---

### Task 7: Node messages: the tables and the reader

**Files:**
- Modify: `agentflow/graph_bind.py` (the JS rows, each also added to `IMPORT_GATES`)
- Create: `agentflow/graph_msg_script.py`
- Modify: `agentflow/graph_syntax.py:235-248` (merge the reader's `Found`)
- Test: `agentflow/tests/test_graph_msg_script.py`

**Interfaces:**
- Consumes: Task 1's types and `message_name`.
- Produces: `graph_msg_script.read(walk, root, imports: Sequence[Import]) -> graph_http.Found`, and JS rows in `graph_bind` (`_js(...)`):

```python
MSG_MODULES = _js({"servicebus": ("@azure/service-bus",), "rabbitmq": ("amqplib", "amqplib/callback_api"),
                   "kafka": ("kafkajs",), "aws": ("@aws-sdk/client-sqs", "@aws-sdk/client-sns"),
                   "nest": ("@nestjs/microservices",)})
MSG_DECORATORS = _js({"EventPattern": "nest", "MessagePattern": "nest"})            # a consumer on the method
MSG_CONSUME_CALLS = _js({"createReceiver": "servicebus", "consume": "rabbitmq", "subscribe": "kafka",
                         "ReceiveMessageCommand": "aws"})
MSG_PUBLISH_CALLS = _js({"createSender": "servicebus", "publish": "rabbitmq", "sendToQueue": "rabbitmq",
                         "send": "kafka", "SendMessageCommand": "aws", "PublishCommand": "aws",
                         "emit": "nest"})   # nest's `.send("p")` is read only on a ClientProxy-typed receiver
```

- Name sources:
  - A decorator's first literal argument.
  - `channel.consume("q", h)` and `sendToQueue("q")`. `publish(ex, key)` takes `ex`, or `key` when `ex` is `""`.
  - Kafka's `{topic: "t"}` option.
  - Service Bus's `createReceiver("q")` and `createSender("q")`. The receiver's `subscribe({processMessage: h})` names the handler.
  - AWS `new SendMessageCommand({QueueUrl: "..."})` and `new PublishCommand({TopicArn: "..."})`.
- A row is read only when its module is imported (`graph_bind.gated`, extended to `MSG_MODULES`) or its decorator is imported from `@nestjs/microservices`. The handler, the lambda and the notes follow Task 6's rules.
- Security: as in Task 6.

- [x] **Step 1: Write the failing tests** (`test_graph_msg_script.py`, through `graph_syntax.extract(path, data, "typescript")`, plus one `javascript` case)
  - `test_nest_event_and_message_patterns`: `@EventPattern("orders.placed") handle(...)` in class `OrdersController` gives `Route("msg", "", "orders.placed", ..., handler="OrdersController.handle")`. `this.client.emit("orders.placed", x)` on a `ClientProxy` field gives a `msg` call.
  - `test_amqplib_consume_and_publish`, `test_kafkajs_subscribe_and_send`, `test_service_bus_receiver_and_sender`, `test_aws_commands_last_segment_only`: one route and one call each, with the names fixed in each test.
  - `test_a_project_publish_without_the_import_is_no_fact`: `publish("x", "y")` with no `amqplib` import gives nothing.
  - `test_hostile_names_node`: the same four hostile inputs as Task 6, with the same results.
  - `test_javascript_reads_the_same`: the amqplib case in a `.js` file.
- [x] **Step 2: Run them to see them fail.** `PYTEST agentflow/tests/test_graph_msg_script.py`. Expected: FAIL.
- [x] **Step 3: Implement** the tables, the reader and the merge.
- [x] **Step 4: Run** `PYTEST agentflow/tests/test_graph_msg_script.py agentflow/tests/test_graph_syntax_node.py agentflow/tests/test_graph_bind.py agentflow/tests/test_graph_k9_node.py agentflow/tests/test_portability.py`. Expected: PASS.
- [x] **Step 5: Commit.** "Read Node message consumers and publishes, gated by the libraries' imports."

**Depends on:** Task 1

---

### Task 8: gRPC clients and servers (C# and Node)

**Files:**
- Modify: `agentflow/graph_bind.py` (gRPC rows), `agentflow/graph_http_csharp.py` (`read` at 78, a new `_grpc` pass), `agentflow/graph_http_script.py` (`read` at 75, a new `_grpc` pass)
- Test: `agentflow/tests/test_graph_grpc.py`

**Interfaces:**
- Consumes: Task 1's `Call(..., kind="grpc")` and `Route("rpc", ...)`.
- Produces: gRPC facts in the readers' `Found`, and these tables:

```python
GRPC_GATES = {"csharp": ("Grpc.Core", "Grpc.Net.Client", "Grpc.Net.ClientFactory"),
              **_js(("@grpc/grpc-js", "@nestjs/microservices"))}
GRPC_CLIENT_SUFFIX = "Client"; GRPC_BASE_SUFFIX = "Base"; GRPC_ASYNC_SUFFIX = "Async"   # C# generated names
GRPC_DECORATORS = _js({"GrpcMethod": "@nestjs/microservices"})
```

- C# client: a variable, field or parameter whose type is `<S>.<S>Client` (from `new <S>.<S>Client(...)`, or a K9a `Bind`), then `<recv>.<M>(...)` or `<recv>.<M>Async(...)`. This gives `Call(M, f"{S}/{M}", line, "client", "grpc")`, with `Async` dropped and no package (a C# namespace is not a proto package).
- C# server: a class whose base list holds `<S>.<S>Base`. Each `override` method `M` in it gives `Route("rpc", M, f"{S}/{M}", "", <method line>, <signature>, "", handler=f"{Class}.{M}")`.
- Node client: NestJS `this.client.getService<T>("<S>")` stored in a field or local, then `<that>.<m>(...)`, and `@grpc/grpc-js` `new <pkg>.<S>(...)` from `loadPackageDefinition(...)`, then `<client>.<m>(...)`. Each gives `Call(m, f"{[pkg.]S}/{m}", ...)`. The package is set only when the code writes it (`proto.shop.Orders` gives `shop`).
- Node server: `@GrpcMethod("<S>", "<M>")` on a method gives the code route with that method as its handler.
- Security: a base list is read at most `SCAN` entries deep. A class whose base names itself (`class OrdersBase : OrdersBase.OrdersBase`) gives no route for `S == Class` and is noted with `routes_skipped`. Every name passes `ident` and `rpc_path_ok`.

- [ ] **Step 1: Write the failing tests** (`test_graph_grpc.py`)
  - `test_csharp_client_call`: `var c = new Orders.OrdersClient(channel); await c.ReserveAsync(req);` gives `Call("Reserve", "Orders/Reserve", <line>, "client", "grpc")`.
  - `test_csharp_client_through_a_field`: a field `private readonly Orders.OrdersClient _orders;` then `_orders.Reserve(req)` gives the same call.
  - `test_csharp_server_override`: `class OrdersService : Orders.OrdersBase { public override Task<R> Reserve(...) }` gives the route `rpc`, `Orders/Reserve`, handler `OrdersService.Reserve`.
  - `test_nest_grpc_client_and_method`: `getService<OrdersClient>("Orders")` then `.reserve(x)` gives `Call("reserve", "Orders/reserve", ...)`. `@GrpcMethod("Orders", "Reserve")` gives the route.
  - `test_grpc_js_client_with_package`: `const client = new proto.shop.Orders(addr, creds); client.reserve(...)` gives the path `shop.Orders/reserve`, and no stored value holds `addr`'s literal host.
  - `test_no_gate_no_fact` and `test_a_base_that_names_itself`.
- [ ] **Step 2: Run them to see them fail.** `PYTEST agentflow/tests/test_graph_grpc.py`. Expected: FAIL.
- [ ] **Step 3: Implement** both passes and the tables.
- [ ] **Step 4: Run** `PYTEST agentflow/tests/test_graph_grpc.py agentflow/tests/test_graph_syntax_csharp.py agentflow/tests/test_graph_syntax_node.py agentflow/tests/test_graph_k9_csharp.py agentflow/tests/test_graph_k9_node.py`. Expected: PASS.
- [ ] **Step 5: Commit.** "Read generated gRPC client calls and server overrides in C# and Node."

**Depends on:** Task 1

---

### Task 9: The walk in one repository: gRPC and message call nodes

**Files:**
- Modify: `agentflow/graph_walk.py` (`_found` at 112–123, `_flow_label` at 283, `_Out.matches`/`call_nodes`/`steps` at 562–651, `_In.steps` at 724)
- Modify: `agentflow/graph_report.py` (`_flow_key` at 619, `_FLOW_KEEPS_DIRECTION`)
- Create: `agentflow/tests/test_graph_flow_k9d.py` (imports `build`, `sym`, `route`, `link` and `walk` from `test_graph_flow_k9b`)

**Interfaces:**
- Consumes: Task 1's `call_want`, and Task 2's `calls_of` over every kind.
- Produces: a call node's id is `<want key>@<path>:<line>`, its name is the want key, and its edge kind is the call's kind (`http`, `grpc`, `msg`) on both of its steps. `resolve(conn, "flow", "msg:<name>")` finds a consumer route.

- `matches(call)` by the want's prefix: `call:` as today. `grpcsvc:` matches the store's non-model `route` nodes with a `grpc:` key, by Task 3's suffix and package rule, highest exactness first and then by id, at most `ROUTES_PER_CALL`. `msgcall:<name>` gives `nodes_of(conn, "route", name="msg:" + name, cap=ROUTES_PER_CALL)`.
- `steps` of a non-type symbol skips a `calls` edge whose far node is a `route` (Decision 4). `_In.steps` of a `msg:` or `grpc:` route takes the `symbol` sources of its `calls` edges.

- [ ] **Step 1: Write the failing tests** (`test_graph_flow_k9d.py`)
  - `test_a_publish_is_a_call_node_that_reaches_its_consumer`: the store holds `A.Place` (a C# file whose facts have a `msg` call at line 5), a route `msg:orders.placed` `handled_by` `B.Handle`, and the stored edge `A.Place -calls-> route`. `edge_set` of a walk out from `A.Place` is exactly `{("symbol A.Place", "publishes msg:orders.placed", "msg", True), ("publishes msg:orders.placed", "route msg:orders.placed", "msg", True), ("route msg:orders.placed", "symbol B.Handle", "handled_by", False)}`.
  - `test_a_publish_with_no_consumer_leaves`: the call node has `leaves=True`.
  - `test_grpc_call_node_and_label`: the label is `calls Orders/Reserve`, and the step reaches `route Orders/Reserve`'s handler.
  - `test_flow_starts_at_a_consumer`: `graph_walk.resolve(conn, "flow", "msg:orders.placed")` is a `Target`, and the walk's layer 0 is the route and its handler.
  - `test_in_from_a_consumer_reaches_its_publishers`: a walk `in` from `B.Handle` reaches `route msg:orders.placed`, then `A.Place`.
  - `test_http_call_nodes_unchanged`: an HTTP call node's id is still `call:GET:/a@<path>:<line>`, and K9b's tests pass unchanged.
- [ ] **Step 2: Run them to see them fail.** `PYTEST agentflow/tests/test_graph_flow_k9d.py`. Expected: FAIL.
- [ ] **Step 3: Implement** the changes above, and `_flow_key` for the three want grammars.
- [ ] **Step 4: Run** `PYTEST agentflow/tests/test_graph_flow_k9d.py agentflow/tests/test_graph_flow_k9b.py agentflow/tests/test_graph_walk.py agentflow/tests/test_graph_card.py`. Expected: PASS.
- [ ] **Step 5: Commit.** "Show gRPC calls and message publishes as call nodes in a flow."

**Depends on:** Task 2

---

### Task 10: Continuation across a declared pair

**Files:**
- Modify: `agentflow/graph_walk.py` (`DEdge` at 65, `Subgraph` at 76, `_link_nodes` at 313, `_Out` at 430, `flow` at 849; new `SIBLINGS_MAX`)
- Test: `agentflow/tests/test_graph_flow_k9d.py`

**Interfaces:**
- Consumes: Task 9's call nodes; Task 3's `GRAINS` (so `graph_impact.safe_row` keeps `grpc` and `message` rows).
- Produces:

```python
SIBLINGS_MAX = 8
def flow(conn, root, depth, max_nodes, links, here, *, direction="out", all_edges=False, why=False,
         include_tests=False, siblings: Callable[[str], sqlite3.Connection | None] | None = None) -> Subgraph
# DEdge gains: evidence: str = ""   ("declared" on a crossing edge)
# Subgraph gains: here: str = ""    (Q1 A: this repository's graph_impact.label, set only when a crossing was made)
```

- At a call node, after its matches, when `siblings` is given, `direction == "out"` and `links` is given: for each row with `consumer` equal to the call's repository, `consumer_path == call.path`, the call's grain (`msg` gives `message`), `line == call.line`, `provider in links.repos`, and `graph_impact.safe_row(row, links.repos)` true:
  - When `provider == here`, go on in this repository's walker (Decision 6).
  - Otherwise, the first time a provider is seen, open it with `siblings(provider)`. Count the stores opened and stop calling once `SIBLINGS_MAX` stores are open. Remember a `None` result too.
  - With a connection, find the provider's route: the first non-model `route` node named `row.key` whose path passes `graph_link.safe_path`. When there is one, step with `DEdge(call_key, f"{provider}|{route.id}", "link", row.grain, row.confidence == "heuristic", evidence="declared")` and continue from the route as K9b's `steps(route)` does. When there is none, add the terminal link node of Decision 5.
  - Depth, `max_nodes`, `HARD_STOP`, `cut` and `more` count every node, in any repository (Decision 1).
- A sibling's `DNode` has `key = f"{member}|{id}"`, `repo = graph_impact.label(links.repos[member])`, its own path and line, a `_flow_label` label, `why=()`, `leaves` as computed, and `cut` as computed. `Subgraph.indexed` gains `_indexed(sibling_conn, label)` for each sibling the walk read. `_tests` and `_why` read only the nodes with no `|` in their key.
- Security: every sibling read goes through `graph_store`'s checked reads on the connection the opener gave. A row that fails `safe_row` is never followed. No node text, signature or summary of a sibling enters a `DNode`.

- [ ] **Step 1: Write the failing tests** (two hand-built stores, a hand-built `LinkSet` with `RepoRow`s for `web` and `backend`, and a dict-backed opener that records its calls)
  - `test_a_call_crosses_into_the_providers_route_and_handler`: the edge set by labels and repos equals a hand-written set: `web` `A.Place` → `publishes msg:orders.placed` → (`link`, `message`, evidence `declared`) → `[backend] route msg:orders.placed` → `handled_by` → `[backend] symbol B.Handle`. Repeat for `http` and `grpc` rows.
  - `test_without_an_opener_k9b_link_nodes_are_unchanged`: `siblings=None` gives K9b's `link:` nodes on the file, byte for byte (compare with a walk on the K9b code path).
  - `test_an_opener_returning_none_keeps_a_terminal_link_at_the_call`.
  - `test_a_missing_route_says_so`: the label ends with ` (sibling index has no such route)`.
  - `test_depth_and_cap_hold_across_the_boundary`: at `depth=2`, the crossing's route is `cut` on the call node. At `max_nodes=5`, `more` counts the sibling nodes past the cap.
  - `test_a_chain_of_nine_opens_at_most_eight`: 9 repositories, each declared to the next. The opener is called for at most `SIBLINGS_MAX` distinct members, and the rest end at terminal link nodes.
  - `test_in_never_calls_the_opener`: `direction="in"` with an opener that raises when called.
  - `test_a_sibling_node_carries_no_text_or_why`: with `why=True` and `include_tests=True`, every node with a `repo` has `why == ()`, and no test pointer has a sibling path.
  - `test_a_sibling_route_with_an_unsafe_path_is_not_landed_on`, `test_a_model_trust_sibling_route_is_not_landed_on`, `test_a_chain_back_into_this_repository_reuses_its_store_and_ends` (Review Focus 1, 5, 2).
  - `test_subgraph_here_set_only_on_a_crossing`.
- [ ] **Step 2: Run them to see them fail.** `PYTEST agentflow/tests/test_graph_flow_k9d.py`. Expected: FAIL.
- [ ] **Step 3: Implement** the `_Budget`/`_Out` split, the crossing, `SIBLINGS_MAX`, `DEdge.evidence`, `Subgraph.here` and Decision 10's `_link_nodes` rule.
- [ ] **Step 4: Run** `PYTEST agentflow/tests/test_graph_flow_k9d.py agentflow/tests/test_graph_flow_k9b.py agentflow/tests/test_graph_walk.py agentflow/tests/test_graph_diagram.py`. Expected: PASS.
- [ ] **Step 5: Commit.** "Continue a flow across a declared pair into the provider's route, under one budget."

**Depends on:** Task 9, Task 3

---

### Task 11: The sibling opener

**Files:**
- Modify: `agentflow/graph_workspace.py` (new `SIBLINGS_DEADLINE_S` and `siblings` after `relink`)
- Test: `agentflow/tests/test_graph_workspace.py`

**Interfaces:**
- Consumes: `_members`, `_refusals`, `_open`, `linked_ids`, `graph_walk.SIBLINGS_MAX` (imported inside the function), and `graph_pin.ENV`.
- Produces:

```python
SIBLINGS_DEADLINE_S = 5.0
@contextmanager
def siblings(here: str) -> Iterator[Callable[[str], sqlite3.Connection | None]]
```

- The opener is lazy: it reads nothing until its first call. The deadline is `time.monotonic() + SIBLINGS_DEADLINE_S`, taken at that first call and passed to `_open`. It returns `None` in each of these cases, and never raises:
  - inside a run (checked at every call);
  - `member == here`;
  - the member is not in `linked_ids()`;
  - `_refusals` names the member;
  - `_open` gives `None`, or raises `BuildError` (the deadline);
  - `SIBLINGS_MAX` stores are already open;
  - the deadline has passed.

  Each member is opened at most once, and a `None` is remembered too. On exit, every connection is closed, even after an exception in the body.
- Security: this is the only new place that opens a sibling store, so it must reuse `_open` unchanged: the checked meta, `_builds_of` and the commit check. It never reads a sibling's pack beyond `_members`' share gate, and never calls `settings_for`.

- [ ] **Step 1: Write the failing tests** (the `workspace` fixture: `lib`, `app`, `stray`)
  - `test_siblings_opens_a_linked_member_once`: two calls for `lib` from `app` give the same connection, and `_open` is called once (spy).
  - `test_siblings_refuses_here_unlinked_share_none_and_refused`: each case gives `None`.
  - `test_siblings_never_opens_inside_a_run`: with `AGENTFLOW_RUN=""` set, every call gives `None` and `_open` is never called.
  - `test_siblings_deadline`: `graph_workspace.time.monotonic` monkeypatched to jump `SIBLINGS_DEADLINE_S + 1` after the first open. The second member gives `None`, and the first stays usable.
  - `test_siblings_cap`: with `graph_walk.SIBLINGS_MAX` monkeypatched to 1, the second member gives `None`.
  - `test_siblings_closes_on_exit`: after the `with` block (one test exits normally, one through an exception), the connection is closed (`sqlite3.ProgrammingError` on use).
- [ ] **Step 2: Run them to see them fail.** `PYTEST agentflow/tests/test_graph_workspace.py`. Expected: FAIL.
- [ ] **Step 3: Implement** `siblings`.
- [ ] **Step 4: Run** `PYTEST agentflow/tests/test_graph_workspace.py`. Expected: PASS.
- [ ] **Step 5: Commit.** "Open a declared sibling's store read-only for a flow, outside a run, under a deadline."

**Depends on:** Task 10

---

### Task 12: The outline, the flow JSON, the diagram and the Graph tab

**Files:**
- Modify: `agentflow/graph_report.py` (`flow_lines` at 662, `flow_json` at 739)
- Modify: `agentflow/graph_diagram.py` (`as_json` at 146)
- Modify: `agentflow/dashboard_ui/graph.js` (node drawing near line 102, click routing)
- Test: `agentflow/tests/test_graph_flow_k9d.py`, `agentflow/tests/test_graph_diagram.py`, `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Consumes: Task 10's `DNode.repo`, `DEdge.evidence`, `Subgraph.here` and the `<member>|<id>` keys.
- Produces (spec Contracts):
  - `flow_json`: a node's `"id"` is its key with any `<member>|` prefix cut, and `"repo"` is `DNode.repo`. An edge gains `"src_repo"`. `"src_repo"` and `"dst_repo"` are each end's `DNode.repo` (`""` here), and the edge gains `"evidence"`.
  - `flow_lines`: a crossing edge's relation is `link <grain>`. A sibling node's label is prefixed `[<repo>] `. The confidence cell is `(<confidence>, declared <consumer label> -> <provider label>)`, where the consumer label is the source node's `repo`, or `sub.here` when that is `""`.
  - `as_json`: a node gains `"repo"`, and its `"key"` is `""` whenever `repo != ""`.
  - `graph.js`: a node with a non-empty `repo` is drawn as K6 draws a `link` node and routes no click.

- [ ] **Step 1: Write the failing tests**
  - `test_flow_lines_marks_a_crossing`: over Task 10's crossing walk, the lines contain `link message  [backend] route msg:orders.placed` and `(heuristic, declared web -> backend)`.
  - `test_flow_json_names_sibling_nodes_by_repo_and_id`: the sibling route's node has `"id"` equal to its bare store id and `"repo": "backend"`. The crossing edge has `src_repo ""`, `dst_repo "backend"`, `grain "message"` and `evidence "declared"`. Every other edge has `evidence ""`.
  - `test_k9b_outputs_unchanged`: K9b's outline and JSON fixtures in `test_graph_flow_k9b.py` pass unchanged. With no crossing, the new keys are `""`.
  - `test_as_json_sibling_node_has_repo_and_no_key` (`test_graph_diagram.py`).
  - `test_graph_js_sibling_node_is_not_clickable` (`test_dashboard_js.py`, in the existing JS harness).
- [ ] **Step 2: Run them to see them fail.** `PYTEST agentflow/tests/test_graph_flow_k9d.py agentflow/tests/test_graph_diagram.py agentflow/tests/test_dashboard_js.py`. Expected: FAIL.
- [ ] **Step 3: Implement** the four changes.
- [ ] **Step 4: Run** the same files plus `agentflow/tests/test_graph_flow_k9b.py` and `agentflow/tests/test_graph_view.py`. Expected: PASS.
- [ ] **Step 5: Commit.** "Name a sibling's nodes and each crossing in the flow outline, JSON and diagram."

**Depends on:** Task 10

---

### Task 13: The callers: CLI, diagram, dashboard and MCP

**Files:**
- Modify: `agentflow/flow.py` (`_graph_flow` at 1918, the flow branch of `_graph_diagram` at 1982)
- Modify: `agentflow/graph_view.py:177`
- Test: `agentflow/tests/test_graph_cli.py`, `agentflow/tests/test_graph_view.py`, `agentflow/tests/test_graph_mcp.py`

**Interfaces:**
- Consumes: Task 11's `graph_workspace.siblings(here)`, and Task 10's `flow(..., siblings=)`.
- Produces: outside a run (`snapshot is None` and no `AGENTFLOW_RUN`), each of the three callers wraps its one `flow()` call in `with graph_workspace.siblings(here) as opener:` and passes `siblings=opener`. Inside a run it passes `None`. MCP's `graph_flow` and `graph_diagram` follow through `flow.cmd_graph`, with no change of their own.

- [ ] **Step 1: Write the failing tests** (monkeypatch `graph_workspace.siblings` with a recording fake)
  - `test_graph_flow_passes_the_opener_outside_a_run_only` (`test_graph_cli.py`): outside a run the fake is entered once and passed to the walk. With `AGENTFLOW_RUN` set, it is never entered.
  - `test_diagram_flow_passes_the_opener` (`test_graph_cli.py`).
  - `test_view_flow_passes_the_opener` (`test_graph_view.py`).
  - `test_mcp_graph_flow_json_continues_outside_a_run_not_inside` (`test_graph_mcp.py`): with the fake opener over a hand-built sibling store, the `format: json` reply has an edge with `evidence "declared"` outside a run and none inside one.
- [ ] **Step 2: Run them to see them fail.** `PYTEST agentflow/tests/test_graph_cli.py agentflow/tests/test_graph_view.py agentflow/tests/test_graph_mcp.py`. Expected: FAIL.
- [ ] **Step 3: Implement** the three call sites.
- [ ] **Step 4: Run** the same files. Expected: PASS.
- [ ] **Step 5: Commit.** "Let graph flow, the flow diagram and the dashboard follow a flow into a declared sibling."

**Depends on:** Task 11, Task 12

---

### Task 14: The fixture workspace, end to end (Success criteria 1–7)

**Files:**
- Create: `agentflow/tests/fixtures/graph/k9d/web/` (C#: `Web.csproj` referencing package `Orders.Contracts`; `Checkout.cs` with a `MapPost("/checkout", ...)` handler `CheckoutController.Post` that makes an `HttpClient` POST to `/orders`, a `ReserveAsync` call through `Orders.OrdersClient`, and `Publish(new OrderPlaced(...))`; and one publish per library row whose consumer is in `backend`)
- Create: `agentflow/tests/fixtures/graph/k9d/backend/` (C#: `Api.csproj` referencing `Orders.Contracts`; `Orders.cs` with `MapPost("/orders", ...)` and a handler that stores through a `DbSet`; `OrdersService : Orders.OrdersBase`; `protos/orders.proto` (package `shop`); one consumer per C# library row. Node: `worker/` with one consumer per Node library row. `events.ts` publishes and consumes `orders.placed`. One `events` consumer)
- Create: `agentflow/tests/fixtures/graph/k9d/contracts/` (`Contracts.csproj` with `PackageId` `Orders.Contracts`, and `OrderPlaced.cs`)
- Create: `agentflow/tests/fixtures/graph/k9d/gateway/` (a `README.md` and one gateway config file; nothing reads them in this slice)
- Create: `agentflow/tests/fixtures/graph/k9d/expected_flow.yaml` (the hand-written edge set of criterion 1)
- Create: `agentflow/tests/test_graph_k9d.py`

**Interfaces:**
- Consumes: everything above; `test_graph_workspace.git_repo`, `write_user`, `build_all` and `links`; `test_graph_build.need_grammars`.

- [ ] **Step 1: Write the fixtures and the tests** (each repository copied into `tmp_path` and committed with `git_repo`, the user file written with `workspace.graph: true`, then `build_all()` and `relink()`)
  - `test_flow_crosses_over_http_grpc_and_message` (criterion 1): with `calls=["web -> backend"]`, the `--json` reply of `flow.main(["graph", "flow", "http:POST:/checkout", "--json"])` run in `web` has exactly `expected_flow.yaml`'s edges as a set of `(src_repo, src label, dst_repo, dst label, kind, grain, evidence)`.
  - `test_without_the_line_the_flow_stops_at_the_edge` (criterion 2): the three call nodes each have `leaves` true, and no node has a `repo`. `graph impact` and the context pack built for `web` name no `backend` row of a gated grain.
  - `test_share_none_stops_the_flow`: `backend`'s pack set to `graph.share: none`.
  - `test_inside_a_run_the_flow_does_not_continue` (criterion 6): with `AGENTFLOW_RUN` set and an opener spy, the reply has no `evidence: declared` and the spy is never entered. Run it through MCP `graph_flow` too.
  - `test_each_library_consumer_is_a_route_with_handled_by` (criterion 4): for each row of spec §2's table, `backend`'s store holds a `msg:` route with a `handled_by` edge. The publish in the same repository has a `heuristic` `calls` edge to it.
  - `test_type_name_message_links_only_through_contracts`, `test_short_literal_events_links_on_the_declared_pair`, and `test_a_self_consuming_publisher_still_links_out` (`events.ts`).
  - `test_grpc_client_and_server_share_one_key` (criterion 5): the `grpc` row's key is `grpc:shop.Orders/Reserve`, and `OrdersService.Reserve` is its handler. With `orders.proto` deleted and rebuilt, both meet at `grpc:Orders/Reserve`.
  - `test_card_lists_msg_and_grpc_entry_points`: `graph card` in `backend` lists the `msg` and `grpc` families.
  - `test_no_machine_detail_in_the_k9d_store_links_or_answers` (criterion 7): every `nodes`, `edges` and `provides`/`wants` value, every links row, and every flow `--json` reply matches none of these patterns: an absolute path (`^/` or `[A-Za-z]:\\`), an IPv4 address, `localhost`, a `:\d{2,5}\b` port, `://` or a 12-digit account id.
  - `test_frozen_outputs`: `test_graph_k9_csharp`'s and `test_graph_k9_node`'s expected edges, and `git diff --exit-code agentflow/tests/fixtures/explain/`, are unchanged (checked with `subprocess`).
- [ ] **Step 2: Run them.** `PYTEST agentflow/tests/test_graph_k9d.py`. Expected: PASS. Fix any task's code a failure points to, and add a unit test there for it first.
- [ ] **Step 3: Run** `PYTEST agentflow/tests/test_graph_k9d.py agentflow/tests/test_graph_k9_csharp.py agentflow/tests/test_graph_k9_node.py agentflow/tests/test_portability.py`. Expected: PASS.
- [ ] **Step 4: Commit.** "Add the K9d fixture workspace and its end-to-end flow tests."

**Depends on:** Task 4, Task 5, Task 6, Task 7, Task 8, Task 13

---

### Task 15: Docs, the changelog, the version bump and the full suite

**Files:**
- Modify: `docs/agentflow-playbook.md` (§17: continuation and the new grains under `workspace.calls`; §18: a new "Topology and messages" subsection covering message and gRPC facts per library, the `msg:` entry point, the crossing outline and what stays K9d-topology's)
- Modify: `ARCHITECTURES.md` (module map rows for `graph_msg_csharp.py` and `graph_msg_script.py`; the K9d paragraph)
- Modify: `CLAUDE.md` (a K9d-flow paragraph after K9w, in the K9b paragraph's style)
- Modify: `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` (`ENGINE_VERSION`)

- [ ] **Step 1:** Write the docs. Then add `Added` lines under `## [Unreleased]`: continuation, messages, gRPC and the two grains. Add one `Changed` line for Decision 53, the `declared` keyword and the C2 `src_repo`/`evidence` keys.
- [ ] **Step 2:** Bump the version from `3.47` to `3.48`, or past `main`'s version if it has moved (`git fetch origin main` then `git show origin/main:pyproject.toml`), in both `pyproject.toml` and `pack.ENGINE_VERSION`. Rename `[Unreleased]` to `## [3.48] - <today>` and open a fresh, empty `## [Unreleased]` above it.
- [ ] **Step 3: Run** `PYTEST agentflow/tests/test_packaging.py agentflow/tests/test_portability.py`, then `bin/agentflow validate` (expected: `0 warnings`), then `uvx ruff@0.17.4 check .` (expected: `All checks passed!`), then `git diff --exit-code agentflow/tests/fixtures/explain/`.
- [ ] **Step 4: Commit.** "Document K9d-flow and release it as 3.48."

**Depends on:** Task 14

---

## Not in K9d-flow

K9d-topology (`graph_gateway.py`, `graph_topology.py`, the `proposals` table, `graph links propose|confirm|export|import`,
`config_edit.append_calls`, the card's links, and proposed edges drawn dashed and labelled `proposed`), the Spring,
Java, Python and Go message rows, continuation in `in`, and continuation inside a run. After approval, add the backlog
item `issue-117-topology` (spec Next step).
