# Knowledge graph K9b: the flow and the card — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `agentflow graph flow` (out and in), `agentflow graph card`, the MCP tools `graph_flow` and `graph_card` with
`format` and `repo` on every tool, `direction` on the flow diagram, and the `edges (dst, kind)` index. Together they
make K9a-cs's code edges answer "what does this entry point do, and what reaches this entity".

**Architecture:** `graph_walk.flow` is rewritten over K9a-cs's edge shapes. It walks out or in, applies the
interface hop and fan-out, falls back to `references` in languages with no call facts, and adds HTTP `call` nodes,
tests and `--why` pointers. The new `graph_card.py` reads the card's rows from the store. `graph_report` renders both
as an ASCII outline and as JSON. `flow.cmd_graph` gains a `GraphAt` seam, so the MCP server can serve an indexed
sibling with no pack. Every walk-time inference lives in the answer only, and the store is never written by a read.

**Tech Stack:** Python 3.12, stdlib `sqlite3` + `pyyaml`, pytest; the dashboard's plain JS (`dashboard_ui/graph.js`).

**Spec:** `docs/specs/agentflow-knowledge-graph-k9b.md`. It rests on `docs/agentflow-agentflow-knowledge-graph-k9-proposal.md`
(Contracts C1, C2, C4 and C6), and its edges are K9a-cs's (`docs/plans/2026-12-05-agentflow-knowledge-graph-k9a-cs.md`,
Tasks 8 to 11, merged in `3b7bd75`).

## Global Constraints

- The engine's dependencies stay stdlib + `pyyaml>=6`. No new import outside the stdlib.
- No project strings in the engine (`test_portability.py`'s `DENYLIST`). Fixture names are invented.
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical (`git diff --exit-code agentflow/tests/fixtures/explain/`).
- No config key is added or changed, so `config_edit.py` and playbook §14 are not touched. No prompt text changes, because that is K9b-ctx's work.
- Walk-time inferences (the walk-time handler, fallback steps, `http` edges, a call's route matches, the interface hop) are never written to the store, and every one is `heuristic`. The hop takes the confidence of its `binds` edge.
- Every label goes through `graph_diagram.clean`. Every `why` ref and card package goes through `context_pack.SAFE_ID`. No node `text`, `summary` or `signature`, no doc prose, and no `plans`, `prs` or `answers` pointer reaches any output.
- The outline is ASCII only (`|-`, `` `- ``, `|  `). Every printed line goes through `doctor.printable`.
- `json` replies are the CLI's `--json` stdout byte for byte, never cut. K8's six tools without `format`/`repo` answer exactly as before.
- The two `repo` refusals are fixed texts that never echo the value: `no such indexed repository in the workspace` and `cannot read another repository inside an agentflow run`.
- A sibling reached through `repo` gets no pack: `graph_workspace.settings_for` and `config.load_config` are never called for it, and `GraphAt.base_branch` is `""`.
- `SCHEMA_VERSION` stays 2.
- Constants: `DIRECTIONS = ("out", "in")`, `CALL_FACT_LANGS = ("csharp",)`, `TESTS_MAX = 20`, `WHY_PER_NODE = 3`, `CARD_OWNERS, CARD_ROWS, CARD_ENTITIES, CARD_PACKAGES = 40, 25, 50, 50`, `CARD_DOCS = 3`, `FAMILIES = ("http", "grpc", "screen", "msg", "cmd", "job")`, `REPLY_MAX_LINES = 200`, `FORMATS = ("outline", "json")`.
- `--depth` is 1 to 8 (default 4) and `--max-nodes` is 1 to 300 (default 60). `HARD_STOP` (10) holds.
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!` after every task.
- `agents.py` is on the security overlay, and `repo` opens sibling stores. Tasks 9 and 10 carry the `security-and-hardening` checks, and the final review uses the `security-auditor` agent.

## Decisions this plan makes (each within the spec's text)

1. **New store reads.** The walk and the card read through `graph_store`, as K6's walks do. They use five small typed reads (Task 1), never raw SQL in `graph_walk` or `graph_card`. `neighbours` is not reused for the K9b walk, because its 200-row cap covers both directions and would cut a busy node's out-edges.
2. **What counts as a type.** A symbol is a *type* when another symbol in its file is named `<its name>.<x>`. The same rule gives `owner` (§1's interface hop and the card) and a class's members in `in` (§2).
3. **Steps come from the edges a symbol has.** §1 splits the steps from a method and from a class. The store holds `calls`, `stores` and `renders` only from methods, and `binds` only from types, so the walk takes every §1 step kind from any symbol, and the split holds by data. Two exceptions are explicit:
   - an HTTP call hangs only under the **innermost** symbol whose `[line, end]` holds its line, so a class never collects its methods' calls;
   - a node reached only by `stores`, or a file reached by `renders`, is a leaf.
4. **A fallback file keeps its stored K9 edges.** A fallback file (§3) takes the §1 steps it has (for example a Razor component's `renders`) plus its `references`, each drawn `heuristic`.
5. **`branches` needs two targets.** `DNode.branches` is set only when a node has 2 or more distinct `binds` targets; otherwise it is 0. The outline shows `(N bindings; showing K)`, where K counts the branch targets the cap kept.
6. **Child order.** Within a node, children go in §1's step order (`calls` to a method, `calls` to a class, `stores`, `renders`, `http`, then `binds`, `exact` before `heuristic`), and by node id within each kind. The walk is breadth first by layer, as in K6. The outline prints depth first from the layer-0 nodes in that child order. A node prints once, at its first visit, and every later edge into it prints `(see above)`, which is then always true.
7. **`why` refs.** `specifies` and `decision` refs are `path:line`. `item` and `run` refs are the node's id. `contract` is the contract operation's `path:line`. The `contract` pointer comes first and is in addition to the `WHY_PER_NODE` others.
8. **HTTP call to route.** The candidates are the routes that the calling file's node `references` (K3c's edges, already matched and capped at `ROUTES_PER_CALL`). They are kept when `graph_http.match(...) > 0`, highest score first, then by id, at most `graph_http.ROUTES_PER_CALL`.
9. **K6's flow tests change.** `test_graph_walk.py`'s three flow tests pin K6's start-at-the-file walk, which §1 and §3 replace (C6: what is drawn changes, not its shape). They are rewritten to K9b's rules in Task 2. The changelog line says so.

### Questions this plan asked (answered 2026-12-06: both A, as recommended)

- **Q1: walk-time handler inside a type.** §3 says the walk-time handler is "the innermost symbol of its file whose span holds the route's line". For a route line inside a class body, the innermost symbol holding that line is the class itself. That covers Spring's or NestJS's annotations, and a Python `@router.get` inside a class. The class would then become the handler, and a class takes no step out, so a Java or TypeScript flow would be empty. **Recommended:** the innermost rule skips a *type* (Decision 2), so a route line in a class body falls through to the window rule and finds the method below it. This mirrors `graph_resolve`'s methods-only `handled_by` rule. The plan is written this way (Task 2's `handlers`).
- **Q2: `Subgraph.more`.** §5 asks for `cut` per node ("children the depth or the cap left out") and an answer-wide `more`. To compute `cut` from the cap, the walk must apply `--max-nodes` itself. C1's `Subgraph` has no `more`, and `flow_lines(sub, ...)` has no `max_nodes`. **Recommended:** `Subgraph` gains `more: int = 0` (flow only: the distinct nodes found past `max_nodes`, up to the hard stop), and `graph_diagram.build` adds `sub.more` to its own count. The plan is written this way (Tasks 2 and 8).

## Review Focus

1. **A route whose line lies inside a class body** (Java or TypeScript annotation, Python class-based view). Expected: the handler is the method that starts just below, not the class (Q1). Pinned in Task 2: `test_walk_time_handler_skips_an_enclosing_type`.
2. **A node with more callers than one read returns** (a logger called from 300 methods, walked `in`). Expected: no crash; `cut` on it reports the callers past the cap; `more` and `stopped` stay honest. Pinned in Task 4: `test_in_from_a_busy_node_reports_cut`.
3. **A path or symbol name with non-ASCII characters or spaces.** Expected: the outline stays ASCII (paths and labels go through `clean`), while the JSON keeps the raw path, which `json.dumps` escapes. Pinned in Task 5: `test_outline_is_ascii_for_a_non_ascii_path`.
4. **A `binds` cycle, and mutual recursion** (`A` binds `B`, `B` binds `A`; `f` calls `g`, `g` calls `f`). Expected: the walk ends, and each node prints once with one `(see above)`. Pinned in Task 2: `test_binds_and_call_cycles_end`.
5. **An MCP `repo` equal to the served repository's own label while a sibling has the same label.** Expected: outside a run, the label is ambiguous and gives the fixed refusal. Inside a run, only the served id or the served label counts as "the same", and nothing of the workspace is read. Pinned in Task 9: `test_repo_label_shared_with_the_served_repo`.

---

## File Structure

```
agentflow/graph_store.py       + edges_dst_kind on write-open; + edges_from, edges_to, file_row, nodes_of, distinct_ends   (Task 1)
agentflow/graph_walk.py        DNode/DEdge/Subgraph fields, Why; handlers, owner; flow out/in, hop, fan-out, fallback,
                               call nodes, tests, why, cut, more                                                     (Tasks 2-4)
agentflow/graph_report.py      flow_lines, flow_json, card_lines, card_json                                          (Tasks 5, 6)
agentflow/graph_card.py        NEW. card(conn, label) -> Card, from the store only. Imports graph_store, graph_walk,
                               graph_diagram.clean, graph_impact.indexed_on, graph_report.sha12, context_pack.SAFE_ID.
                               Imported by flow.py (the CLI) only; K9b-ctx will import it too.                        (Task 6)
agentflow/flow.py              `graph flow`, `graph card`, `diagram flow --direction`; GraphAt; cmd_graph(args, at)  (Task 7)
agentflow/graph_diagram.py     Diagram.direction; branch/leave labels; as_json keys; build adds sub.more             (Task 8)
agentflow/graph_view.py        `direction` on view=flow                                                              (Task 8)
agentflow/dashboard_ui/graph.js  the direction select (flow only)                                                    (Task 8)
agentflow/graph_mcp.py         graph_flow, graph_card; format and repo on every tool                                 (Task 9)
agentflow/agents.py            GRAPH_READ gains flow, card; GRAPH_BARE gains card                                    (Task 10)
agentflow/tests/test_graph_flow_k9b.py      walk rules over hand-built stores, and the fixtures end to end           (Tasks 2-4, 11)
agentflow/tests/test_graph_card.py          the card                                                                 (Task 6)
agentflow/tests/fixtures/graph/k9b/csharp/  an overlay on k9-csharp: docs/orders.md (+ a test file if none reaches the
                                            endpoint) and expected_flow.yaml                                        (Task 11)
agentflow/tests/fixtures/graph/k9b/python/  a FastAPI fallback fixture and its expected_flow.yaml                   (Task 11)
docs/agentflow-playbook.md §18 "Following a flow"; CLAUDE.md, ARCHITECTURES.md; CHANGELOG.md, pyproject.toml, pack.py (Task 12)
```

The `k9-csharp` fixture is not edited. The K9b tests copy it and lay the `k9b/csharp` overlay on top, so
`test_graph_k9_csharp.py`'s file count and expected edges stay as they are.

### Test helper (in `test_graph_flow_k9b.py`, Task 2)

`store(tmp_path, files: dict[str, str], nodes: list[Node], edges: list[Edge], calls: dict[str, list[tuple[str, int]]] = {}) -> sqlite3.Connection`
builds a store by hand. It uses `graph_store.begin`, then `put_file` (lang per path, version from `EXTRACTOR_VERSIONS`
or `COARSE_VERSION` for a path marked coarse), then `put_facts` with `Facts` holding the path's calls, then one
`replace_graph` per path and `publish`, and returns `open_read`. Node ids are `<kind>:<path>#<name>`. Tasks 3 and 4
reuse it.

---

### Task 1: The store: `edges_dst_kind` and the typed reads

**Files:**
- Modify: `agentflow/graph_store.py` (`_SCHEMA` at line 83, `begin` at 303, new reads after `incoming` at 554)
- Test: `agentflow/tests/test_graph_store.py`

**Interfaces:**
- Consumes: none.
- Produces:

```python
def edges_from(conn, node_id: str, kinds: Sequence[str], cap: int = NEIGHBOURS_MAX) -> tuple[list[Edge], int]
    # edges starting at node_id of one of kinds, sorted (kind, dst, origin); one per (dst, kind) keeping "exact" over
    # "heuristic"; at most cap, plus the number there were. A mistyped row is skipped, never raised.
def edges_to(conn, node_id: str, kinds: Sequence[str], cap: int = NEIGHBOURS_MAX) -> tuple[list[Edge], int]
    # the same for edges ending at node_id, sorted (kind, src, origin); uses edges_dst_kind when present
def file_row(conn, path: str) -> FileRow | None          # None for no row or a mistyped one
def nodes_of(conn, kind: str, *, name: str | None = None, cap: int) -> list[Node]
    # nodes of `kind` (and `name`), trust != "model", sorted by id, at most cap; mistyped rows skipped
def distinct_ends(conn, kind: str, end: str, cap: int) -> tuple[list[str], int]
    # end is "src" or "dst": the distinct ids at that end of `kind` edges, sorted, at most cap, plus the total
```

- `_SCHEMA` creates `edges_dst_kind ON edges (dst, kind)` instead of `edges_dst`. `begin` runs `CREATE INDEX IF NOT EXISTS edges_dst_kind ON edges (dst, kind)` and `DROP INDEX IF EXISTS edges_dst` inside the transaction it opens, after `BEGIN`, on both the copied and the fresh path. `open_read` never creates or drops an index.

- [x] **Step 1: Write the failing tests**
  - `test_a_fresh_store_has_edges_dst_kind_only`: `PRAGMA index_list(edges)` names `edges_dst_kind` and not `edges_dst`.
  - `test_an_old_store_gains_the_index_at_its_next_write_open`: hand-make a published store with `edges_dst` and no `edges_dst_kind`. `open_read` leaves the index list unchanged. After `begin` → `publish`, the published file has `edges_dst_kind` and no `edges_dst`, and `meta['schema'] == "2"`.
  - `test_edges_from_and_to_keep_exact_over_heuristic`: two rows `(a, b, binds)` with origins `x` (`heuristic`) and `y` (`exact`) give one edge, `exact`. The count is 1.
  - `test_edges_reads_cap_and_count`: 250 `calls` edges into `t`: `edges_to(conn, "t", ["calls"], 200)` returns 200 edges and the count 250.
  - `test_reads_skip_a_mistyped_row`: an edge row whose `kind` is a blob and a node row whose `line` is text are skipped by `edges_from`, `edges_to` and `nodes_of`, with no exception.
  - `test_nodes_of_by_name_and_trust`: `nodes_of(conn, "route", name="http:GET:/a", cap=10)` returns the non-model rows only.
  - `test_distinct_ends`: three `tests` edges from two sources give `(["s1", "s2"], 2)`.
- [x] **Step 2: Run them to see them fail.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_store.py --import-mode=prepend -q`. Expected: FAIL (no such functions or index).
- [x] **Step 3: Implement** the schema line, the two index statements in `begin`, and the five reads (`_typed` filters rows: skip, don't raise).
- [x] **Step 4: Run** `test_graph_store.py`, `test_graph_build.py` and `test_graph_pin.py`. Expected: PASS.
- [x] **Step 5: Commit.** "Index edges by destination and kind, and add the typed reads the flow walk uses."

**Depends on:** none

---

### Task 2: The walk out: model, handlers, owner, steps, hop, fan-out, cut

**Files:**
- Modify: `agentflow/graph_walk.py` (dataclasses at 34-58, `flow` at 337; `_calls_out`/`_flow_roots` are replaced for flow)
- Modify: `agentflow/tests/test_graph_walk.py` (the three flow tests at 263-291, Decision 9)
- Create: `agentflow/tests/test_graph_flow_k9b.py`

**Interfaces:**
- Consumes: Task 1's `edges_from`, `edges_to`, `file_row`; `graph_resolve.HANDLER_WINDOW` (3) and `INHERIT_DEPTH` (4).
- Produces (C1 plus Q2):

```python
DIRECTIONS = ("out", "in"); CALL_FACT_LANGS = ("csharp",); TESTS_MAX = 20; WHY_PER_NODE = 3
@dataclass(frozen=True)
class Why: kind: str; ref: str           # kind: "specifies" | "decision" | "item" | "run" | "contract"
# DNode gains (defaults): path="", line=0, repo="", leaves=False, branches=0, cut=0, why=()
# DEdge gains: proposed=False, count=1
# Subgraph gains: direction="out", tests=(), tests_total=0, fallback=(), more=0   # `more`: Q2
def handlers(conn, route: Node) -> tuple[tuple[Node, bool], ...]
def owner(conn, symbol: Node) -> Node | None
def flow(conn, root: Target, depth: int, max_nodes: int, links, here: str, *, direction: str = "out",
         all_edges: bool = False, why: bool = False, include_tests: bool = False) -> Subgraph
```

- **`handlers`:** the route's `handled_by` targets (`edges_from`), by node id, each `(node, confidence == "heuristic")`. With none, the walk-time handler, as one heuristic entry:
  - first, the innermost symbol of `route.path` that is *not a type* (Decision 2, Q1) and whose `[line, end]` holds `route.line` (smallest span, then id);
  - else the first symbol, of any kind, starting in `(route.line, route.line + HANDLER_WINDOW]`, by line then id;
  - else `()`.
- **`owner`:** the symbol of `symbol.path` named `symbol.name.rpartition(".")[0]`, else None.
- **Layer 0** (§1):
  - a route: the route plus each handler, with a `handled_by` edge (`heuristic` per `handlers`);
  - a symbol: the symbol itself;
  - a file: the file plus its top-level symbols (names without a dot), up to `max_nodes`, with `contains` edges.
- **Steps** (Decision 3, Decision 6): `calls`, `stores` (the target is a leaf), `renders` (a file target is a leaf, a symbol target steps on), and `binds`.
- **The interface hop:** reaching `T.m` whose `owner` `T` has `binds` targets `U` adds a `binds` edge from `T.m` to `U.m` in `U`'s file, else the first `m` up `U`'s `inherits` edges within `INHERIT_DEPTH` levels (never visiting a type twice), else `U`. Each edge takes the confidence of its `T → U` edge. An `exact` edge and a `heuristic` edge to one target merge into one `exact` edge (Task 1 already merges per target). `branches` follows Decision 5.
- **`--all-edges`:** adds `inherits` and the uncovered `references` as steps, drawn as stored.
- **Labels:** `_flow_label` is kept as it is, and DNodes carry `path` and `line`.
- **The cap (Q2):** nodes are kept in BFS order up to `max_nodes`. The walk goes on counting distinct new nodes into `more` until `HARD_STOP * max_nodes` nodes have been seen, and then sets `stopped`. A kept node at layer `depth`, or one whose children the cap dropped, gets `cut` = its distinct step targets that are not kept.
- A `direction` outside `DIRECTIONS` raises `ValueError`. Links are K6's `_link_nodes` over the walked files, unchanged.

- [x] **Step 1: Write the failing tests** in `test_graph_flow_k9b.py`, table-driven over the helper store. All files are `csharp` unless named:
  - `test_layer_0_per_target_kind`: a route with a `handled_by` edge gives `{route, handler}` at layer 0, joined by an `exact` `handled_by` edge. A symbol gives itself. A file gives itself plus its top-level symbols, with `contains` edges, and never a `Class.member`.
  - `test_each_step_kind_out`: from `C.m`, `calls` to `D.n` and to class `E`, `stores` to entity `O`, `renders` to view file `v.cshtml` and to component `K`. The children are exactly these, in this order. `O` and `v.cshtml` have no children. `K`'s `calls` target is walked.
  - `test_the_interface_hop` (three rows):
    - `I.m` with `I` binding `U`, where `U.m` exists, steps to `U.m`;
    - `U` has no `m` but `U` inherits `B`, which has `m`: it steps to `B.m`;
    - neither has `m`: it steps to `U`.
  - `test_exact_and_heuristic_to_one_target_is_one_exact_branch`.
  - `test_n_implementations_are_n_branches_exact_first`: `I` binds `A` (`exact`), `Z` and `B` (`heuristic`). The children of `I.m` are `A.m`, `B.m`, `Z.m` in that order, and `branches == 3`. With `max_nodes` 2, `cut` on `I.m` is 2 and `sub.more == 2`.
  - `test_a_mediator_request_reaches_its_handler`: `calls` to class `Req` (construct), and `Req` binds `ReqHandler.Handle`.
  - `test_inherits_and_references_only_with_all_edges`.
  - `test_binds_and_call_cycles_end` (Review Focus 4): `A` binds `B` and `B` binds `A`; `f` calls `g` and `g` calls `f`. The walk ends, and each node appears once.
  - `test_cut_counts_what_depth_left_out`: a chain `a→b→c→d` at depth 2 gives `cut == 1` on `c` and `0` elsewhere.
  - `test_handlers_rules`:
    - a stored edge wins;
    - with no edge, the innermost non-type symbol holding the line wins, `heuristic`;
    - else a symbol starting 1 to 3 lines below wins, but not one starting 4 lines below;
    - else `()`.
  - `test_walk_time_handler_skips_an_enclosing_type` (Review Focus 1, Q1): route at line 10 in class `Ctl` (lines 1-30), with method `Ctl.get` at line 11, gives `Ctl.get`.
  - `test_owner`: `owner(Svc.Run)` is `Svc`, and `owner(run)` is None.
  - `test_a_bad_direction_raises`.
  - `test_the_store_is_unchanged_by_a_walk`: `graph_store.dump(conn)` is equal before and after.
  - Rewrite `test_graph_walk.py`'s `test_flow_from_a_route_steps_to_its_file` as `test_flow_from_a_route_starts_at_its_handler`. Layer 0 is `route GET /users/_` and `symbol get_user` (the walk-time handler, a `heuristic` `handled_by` edge), with no `file api/routes.py` node. Keep the depth-0 assertions. In `test_flow_from_a_symbol_and_a_file`, drop the `imports` assertions and keep the layer-0 and `misc/dup.py` ones. (Python is a fallback language, so `RunCapHold` is reached in Task 3.)
- [x] **Step 2: Run them to see them fail.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_flow_k9b.py agentflow/tests/test_graph_walk.py --import-mode=prepend -q`. Expected: FAIL.
- [x] **Step 3: Implement** the fields, `handlers`, `owner` and the out walk.
- [x] **Step 4: Run** the two files, plus `test_graph_diagram.py`, `test_graph_view.py` and `test_graph_cli.py -k diagram`. Expected: PASS, except any K6 assertion that pinned the file-start flow. Rewrite those to K9b's rules in this task and list them in the commit body.
- [x] **Step 5: Commit.** "Walk a flow out over handled_by, calls, binds, stores and renders, with the interface hop and fan-out."

**Depends on:** Task 1

---

### Task 3: Fallback files and HTTP call nodes

**Files:**
- Modify: `agentflow/graph_walk.py`
- Test: `agentflow/tests/test_graph_flow_k9b.py`, `agentflow/tests/test_graph_walk.py`

**Interfaces:**
- Consumes: Task 2's walk; `graph_store.calls_of`, `file_row`, `edges_from`; `graph_model.is_coarse`; `graph_http.split_key`, `match`, `key_text`, `ROUTES_PER_CALL`, `CALL`, `HTTP`.
- Produces: `Subgraph.fallback` filled. DNode kind `"call"` with key `call:<METHOD>:<template>@<path>:<line>`, label `clean("calls " + key_text(HTTP + key[len(CALL):]))` (`graph_report.call_line`'s text without ` (line N)`), and `leaves`. DEdge kind `"http"`.

- **Fallback file:** a file whose `file_row` lang is not in `CALL_FACT_LANGS`, or whose version `is_coarse`. From a symbol in such a file, its `references` to symbols and routes are steps too, each `heuristic` (Decision 4). Its language joins `fallback` the first time such a step or a walk-time handler is used.
- **Call nodes:** for each walked symbol, the `calls_of(conn, path)` entries whose line lies in its span. They hang only under the innermost symbol holding the line (Decision 3), by an `http` edge, `heuristic`. From a call node, its matched routes (Decision 8) are further steps, `heuristic`, and each route goes on through `handlers`. A call with no match is `leaves=True`.

- [x] **Step 1: Write the failing tests:**
  - `test_python_route_falls_back` (`python` files): route `http:POST:/orders` above `create` gives a `heuristic` `handled_by` edge to `create`. `create`'s `references` to `place` is a step, `heuristic` even though it is stored `exact`. `sub.fallback == ("python",)`.
  - `test_a_csharp_route_with_an_edge_uses_it`: `fallback == ()`.
  - `test_a_coarse_csharp_file_falls_back`: its version is `COARSE_VERSION`.
  - `test_the_defect_is_fixed` (Criterion 1, in a Python file and in a C# file): one file holds two routes and their two handlers. The flow from route 1 contains none of route 2's handler's callees.
  - `test_call_nodes`:
    - a call inside `S.m`'s span hangs under `S.m`, not under `S`;
    - a call outside every span hangs under nothing;
    - a call matching an own route continues into that route's handler;
    - an unmatched call is `leaves`.
  - Extend the rewritten `test_flow_from_a_route_starts_at_its_handler`: `symbol RunCapHold` is at layer 1 by a `heuristic` `references` edge, and `fallback == ("python",)`.
- [x] **Step 2: Run them to see them fail.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_flow_k9b.py agentflow/tests/test_graph_walk.py --import-mode=prepend -q`. Expected: FAIL.
- [x] **Step 3: Implement.** Cache `file_row` per path for the walk.
- [x] **Step 4: Run** the same command. Expected: PASS.
- [x] **Step 5: Commit.** "Fall back to references in languages without call facts, and add HTTP call nodes to the flow."

**Depends on:** Task 2

---

### Task 4: The walk in, tests and `--why`

**Files:**
- Modify: `agentflow/graph_walk.py`
- Test: `agentflow/tests/test_graph_flow_k9b.py`

**Interfaces:**
- Consumes: Tasks 2 and 3; `graph_store.edges_to`, `why`, `nodes_of(conn, "route", name=...)`, `file_row`; `context_pack.SAFE_ID`.
- Produces: `flow(..., direction="in")`, `Subgraph.tests` / `tests_total`, and `DNode.why`.

- **Layer 0 in:**
  - a symbol: itself;
  - a type: itself plus its members (`<Type>.*` in its file, up to `max_nodes`), with `contains` edges;
  - a route: itself;
  - a file: as for out.
- **Steps in** (§2). Edges keep caller → callee:
  - into a method: its `calls` and `renders` sources;
  - for `U.m` where `T` binds `U`: `T.m`, else `T`;
  - a mediator handler's request class;
  - each route `handled_by` it, or whose walk-time handler it is (`handlers` over the routes of its file, `nodes_of` by path);
  - into a type: its `stores` sources, `calls` sources (construct) and `binds` sources;
  - in a fallback file: the reversed `references` from symbols, `heuristic`;
  - with `--all-edges`: reversed `references` and `inherits`.
  - A route is a stop.
- **Tests** (§4): the sources of `tests` edges whose target is a walked node or the file of one. Each is `"path:line"` of the source node, distinct and sorted, the first `TESTS_MAX`. `tests_total` counts all of them. They are always filled for `in`, and for `out` only with `include_tests`.
- **`why`** (Decision 7): for each kept node, `graph_store.why` on the node and, for a symbol, its file. The pointers are taken in order `specs`, `docs` (`specifies`), `decisions`, `items`, `runs`, the first `WHY_PER_NODE` whose ref passes `SAFE_ID`. A route first gets `contract`: another route node with the same name whose file's lang is `openapi` or `proto`. `why` is looked up only for kept nodes, and only when `why=True`.

- [x] **Step 1: Write the failing tests:**
  - `test_each_step_kind_in`: the mirror of Task 2's `test_each_step_kind_out`. Every out edge's source is reached `in` from its target (Criterion 3 over the hand-built store), and the edges keep their real direction.
  - `test_in_from_a_type_includes_its_members`.
  - `test_a_route_is_a_stop`: a call that matches route R gives no in-step into R's callers.
  - `test_in_through_the_hop_and_a_walk_time_handler`.
  - `test_tests_are_pointers`: three tests edges to walked files appear in `tests`, sorted, and never as nodes. With 25 of them, `len(tests) == 20` and `tests_total == 25`. `out` without `include_tests` gives `()`.
  - `test_why_pointers`, with a doc that `mentions` the handler's file and a spec, decision, item, run, plan, pr and answer:
    - the order is `specifies`, `decision`, `item`, at most 3;
    - no `plans`, `prs` or `answers` ref appears;
    - a doc path with a space (failing `SAFE_ID`) is dropped;
    - the marker string `ZZ-PROSE-MARKER` in a doc's text appears nowhere in `repr(sub)`;
    - a route with an OpenAPI twin gets `contract` first.
  - `test_in_from_a_busy_node_reports_cut` (Review Focus 2): 300 `calls` sources into `log`, walked `in` with `max_nodes` 60. It does not raise, keeps 60 nodes, and `more + cut` accounts for the rest within Task 1's read cap.
- [x] **Step 2: Run them to see them fail.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_flow_k9b.py --import-mode=prepend -q`. Expected: FAIL.
- [x] **Step 3: Implement.**
- [x] **Step 4: Run** the same command and `test_graph_walk.py`. Expected: PASS.
- [x] **Step 5: Commit.** "Walk a flow in, and add tests and why pointers to the flow."

**Depends on:** Task 3

---

### Task 5: The outline and the flow JSON

**Files:**
- Modify: `agentflow/graph_report.py`
- Test: `agentflow/tests/test_graph_flow_k9b.py` (hand-built `Subgraph`s, no store)

**Interfaces:**
- Consumes: Task 2's types (`Subgraph`, `DNode`, `DEdge`, `Why`); `graph_diagram.clean`; `graph_walk.MISSING_CUT`.
- Produces:

```python
def flow_lines(sub: Subgraph, target: str, commit: str) -> list[str]
def flow_json(sub: Subgraph, target: str, commit: str) -> dict
```

- **The outline** (§7, Decision 6):
  - Head: `flow out from <root label>   (index <sub.indexed[0].commit>, <indexed_on>)`, or `flow in to <root label>   (...)` in `in`.
  - One line per node:
    - the tree prefix (`|- `, `` `- ``, `|  `, three spaces) and the relation (the edge kind; `<- <kind>` in `in`);
    - the label: a symbol's label without its leading `symbol `, and the root's label in full;
    - `path:line` as `clean(path, 200)` followed by `:line`;
    - `(exact)` or `(heuristic)` (none on a root);
    - the markers `(N bindings; showing K)`, `-> leaves repository`, `cut: N`, `why: <kind> <ref>, ...`.
  - The cells are left-aligned to the widest in the answer, joined by two spaces, with trailing spaces stripped. A repeat prints `<relation> <label> (see above)`.
  - After the tree:
    - `tests reaching this flow: N (<path>:<line>, :<line>, <path2>:<line>)`, always in `in` and in `out` when `sub.tests`; a run of the same path drops the path;
    - `entry points: N (<key> <path>:<line>, ...)` in `in`;
    - `more: N nodes past --max-nodes` when `sub.more`, with `+` when `stopped`;
    - `note: no call facts for <a, b> yet; steps from these files are references (heuristic)` when `sub.fallback`.
- **The JSON:** C2's object with the spec's exact values, plus `"fallback": list(sub.fallback)` after `tests_total`. `target` is `clean(target, MISSING_CUT)`, `commit` is the caller's 12 hex, `more` is `sub.more` and `more_plus` is `sub.stopped`. `key` is a route's name when `graph_http.key_text` accepts it, a call node's `call:` key, else `""`. `grain` is the `DEdge.label` of a `link` edge, else `""`. A node carries the `why` key only when its `DNode.why` is non-empty. The walk fills `why` only with `why=True`, so without `--why` no node has the key.

- [x] **Step 1: Write the failing tests:**
  - `test_outline_matches_the_spec_example`: build §7's example `Subgraph` by hand. The lines equal the spec's block up to column padding, compared with each line's runs of spaces collapsed.
  - `test_outline_repeat_says_see_above`.
  - `test_outline_in_head_and_entry_points`.
  - `test_outline_fallback_note_once`.
  - `test_outline_more_line`.
  - `test_outline_is_ascii_for_a_non_ascii_path` (Review Focus 3): a path `src/über café.py` gives all-ASCII lines, and `flow_json` keeps the raw path.
  - `test_flow_json_shape`: the keys and values of C2 plus `fallback`. A call node has `kind == "call"` and `key` starting `call:`. A `link` edge has `grain`. `json.dumps(..., allow_nan=False)` succeeds.
  - `test_flow_json_has_no_why_without_why`.
- [x] **Step 2: Run them to see them fail.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_flow_k9b.py -k "outline or flow_json" --import-mode=prepend -q`. Expected: FAIL.
- [x] **Step 3: Implement.**
- [x] **Step 4: Run** the same command. Expected: PASS.
- [x] **Step 5: Commit.** "Render a flow as an ASCII outline and as JSON."

**Depends on:** Task 2

---

### Task 6: The card

**Files:**
- Create: `agentflow/graph_card.py`
- Modify: `agentflow/graph_report.py` (`card_lines`, `card_json`)
- Create: `agentflow/tests/test_graph_card.py`

**Interfaces:**
- Consumes: Task 1's `nodes_of`, `distinct_ends`, `edges_to`; Task 2's `graph_walk.handlers` and `owner`; `graph_store.why`, `incoming`, `nodes_at`, `meta`; `graph_report.sha12`; `graph_impact.indexed_on`; `context_pack.SAFE_ID`; `graph_diagram.clean`.
- Produces: the spec's `Handler`, `Row`, `Owner`, `Entity` and `Card` dataclasses, its constants, and `card(conn, label) -> Card`, exactly as in its Contracts. Also `card_lines(card) -> list[str]` and `card_json(card) -> dict` in `graph_report`.

- **Entry points:** `nodes_of(conn, "route", cap=graph_store.ROUTES_MAX)`. A route counts when its name passes `SAFE_ID` and its text before the first `:` is in `FAMILIES`.
  - `counts` counts every such route, never cut.
  - Rows group by `(family, owner label, owner path)`, where the owner is `owner(handler)`, else the route's file.
  - `Row.tests` is `len(incoming(conn, <file node of handler.path or route.path>, ["tests"]))`.
  - Owners sort by FAMILIES order, owner, path. Rows sort by key, then id.
  - Caps are `CARD_OWNERS` and `CARD_ROWS`, with `owners_more` and `more`.
- **Entities:** `distinct_ends(conn, "stores", "dst", CARD_ENTITIES)` gives the existing symbol nodes. `docs` are the `specs` then `docs` `path:line` from `why([entity, its file])` that pass `SAFE_ID`, at most `CARD_DOCS`.
- **Packages:** the names of `depends_on` targets (`distinct_ends(..., "dst", ...)` read through `node`) that pass `SAFE_ID`, sorted, at most `CARD_PACKAGES`.
- **Tests:** `distinct_ends(conn, "tests", "src", 0)[1]`.
- **Index:** `commit` is `sha12(meta commit)` when it is hex, else `""`, and `indexed_on` is `indexed_on(meta built_at)`.
- **`card_json`:** C2's card object plus the spec's additions. The handler's `confidence` is `"heuristic"` or `"exact"`, `handler` is `null` when there is none, and `calls` and `called_by` are `[]`.
- **`card_lines`** (exact copy):

```
card <repo or "this repository">   (index <commit or "unknown">, <indexed_on>)
entry points: <total> (<family> <n>, ...)            | entry points: none found (looked for: http, grpc, screen, msg, cmd, job)
  <family>  <owner>  <owner path>
    <key text or key>  <path>:<line>  handler <label> (<confidence>)  tests: <n>     # "handler none" without one
    ... and <more> more
  ... and <owners_more> more owners
entities: <n>
  <label>  <path>:<line>  docs: <ref>, <ref>                                          # "docs: none" without
  ... and <entities_more> more
packages: <a>, <b> ... and <packages_more> more                                       # "packages: none"
tests: <n>
```

- [x] **Step 1: Write the failing tests** over the Task 2 helper store (import it from `test_graph_flow_k9b`):
  - `test_owners_group_by_the_handlers_type_else_the_file`: two routes handled by `Ctl.a` and `Ctl.b` give one owner `Ctl`. A Python route handled by a top-level function gives the owner `<file path>`.
  - `test_caps_and_more`: 26 rows under one owner give 25 rows and `more == 1`. 41 owners give 40 owners and `owners_more == 1`.
  - `test_entities_from_stores_with_docs`.
  - `test_packages_pass_safe_id`: a package named `bad name!` is absent.
  - `test_a_model_trust_route_is_no_entry_point`.
  - `test_a_library_says_what_it_looked_for`.
  - `test_counts_are_never_cut`.
  - `test_card_is_deterministic`: `card_lines` and `json.dumps(card_json(...))` are byte-identical across two runs.
  - `test_card_json_shape`: the spec's keys, including `handler` as `null` or an object with `confidence`.
  - `test_no_text_reaches_the_card`: a marker string in a route's and an entity's `text` and `signature` appears in no output.
- [x] **Step 2: Run them to see them fail.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_card.py --import-mode=prepend -q`. Expected: FAIL.
- [x] **Step 3: Implement.** No clock is read; the only date is `built_at`.
- [x] **Step 4: Run** the same command. Expected: PASS.
- [x] **Step 5: Commit.** "Add the repository card: entry points by owner, entities, packages, tests and the index."

**Depends on:** Task 2

---

### Task 7: The CLI: `graph flow`, `graph card`, `diagram flow --direction`, and `GraphAt`

**Files:**
- Modify: `agentflow/flow.py` (the parser at 1586-1643, `_graph_read` at 1727, `_graph_diagram` at 1838, `cmd_graph` at 2078)
- Test: `agentflow/tests/test_graph_cli.py`

**Interfaces:**
- Consumes: Tasks 4, 5 and 6.
- Produces:

```python
@dataclass(frozen=True)
class GraphAt: repo: Path; store: Path; member: str; label: str; base_branch: str
def cmd_graph(args: argparse.Namespace, at: GraphAt | None = None) -> int
def _graph_read(repo: Path, args, snapshot: Path | None = None, at: GraphAt | None = None) -> tuple[list[str], int] | None
def _graph_diagram(repo: Path, args, at: GraphAt | None = None) -> int
def _card_label(repo: Path, snapshot: Path | None) -> str
    # "" inside a run or with workspace.graph off or no member; else graph_impact.label(RepoRow(id, label, "", "", ""))
```

- **The parser:**
  - `graph flow TARGET` takes `--direction` (`choices=DIRECTIONS`, default `out`), `--depth` (`_graph_number(1, 8)`, default 4), `--max-nodes` (`dest="max_nodes"`, `_graph_number(1, 300)`, default 60), `--all-edges`, `--why` and `--include-tests` (`store_true`), plus `_graph_arg`.
  - `graph card` takes `_graph_arg` only.
  - `diagram flow` gains `--direction`. No other view has it, so argparse refuses it with exit 2.
- **`_graph_read`** handles `flow` and `card`, with `at` replacing the store path and the checkout:
  - `flow`: `resolve(conn, "flow", args.target)`. A Missing or Ambiguous target prints `_graph_diagram`'s `error:` lines (move them into one helper both call) and exits 1. Links come from `_impact_links(repo, snapshot)` inside a run and from `_diagram_links(repo)` outside. `here` is `at.member` or `member_id(checkout_root(repo))`. The answer is `flow_json` or `flow_lines` with `sha12(commit)`.
  - `card`: `card(conn, at.label if at else _card_label(repo, snapshot))`.
  - With `at`, `status` uses `at.base_branch`, and `""` means no `behind`.
- **`cmd_graph(args, at)`:** with `at`, it skips `_find_repo`, `_load_cfg` and `env_snapshot`. `build` returns 1 unrun with `error: graph build cannot run for another repository`. `diagram` goes to `_graph_diagram(at.repo, args, at)`, and the rest to `_graph_read(at.repo, args, None, at)`. The `at=None` path is unchanged. `flow` and `card` are not in the in-run refusal, while `diagram` still is.

- [x] **Step 1: Write the failing tests** (on `test_graph_cli`'s built toy repository):
  - `test_graph_flow_text_and_json`: exit 0. The text starts `flow out from`. The JSON loads and has `direction`, `nodes`, `edges` and `fallback`.
  - `test_graph_flow_missing_and_ambiguous_print_what_diagram_prints`: the same lines and exit 1, with and without `--json`.
  - `test_graph_flow_argument_ranges`: `--depth 9`, `--max-nodes 0` and `--direction sideways` exit 2.
  - `test_graph_card_text_and_json`, `test_graph_card_takes_no_positional`: `graph card x` exits 2.
  - `test_diagram_direction_only_on_flow`: `diagram module X --direction in` exits 2. `diagram flow X --direction in --json` exits 0.
  - `test_flow_and_card_read_the_snapshot_in_a_run`: with `AGENTFLOW_GRAPH_SNAPSHOT` set to a pinned copy and the live store removed, both answer from the snapshot. `diagram` is refused.
  - `test_no_index_exits_1`.
  - `test_cmd_graph_with_at_loads_no_pack`: patch `flow._find_repo`, `flow._load_cfg`, `config.load_config` and `graph_workspace.settings_for` to raise. `cmd_graph(ns, GraphAt(...))` for `status`, `flow`, `card` and `diagram` answers from `at.store`, `status` shows no `behind`, and `build` returns 1.
- [x] **Step 2: Run them to see them fail.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_cli.py --import-mode=prepend -q`. Expected: FAIL.
- [x] **Step 3: Implement.**
- [x] **Step 4: Run** `test_graph_cli.py`, `test_graph_mcp.py` (K8's six still pass) and `test_graph_pin.py`. Expected: PASS.
- [x] **Step 5: Commit.** "Add graph flow and graph card to the CLI, direction to the flow diagram, and the GraphAt seam."

**Depends on:** Task 4, Task 5, Task 6

---

### Task 8: The diagram, `/api/graph` and the Graph tab

**Files:**
- Modify: `agentflow/graph_diagram.py`, `agentflow/graph_view.py` (`NAMES` at 33, `_params` at 54, `diagram` at 138), `agentflow/dashboard_ui/graph.js`
- Test: `agentflow/tests/test_graph_diagram.py`, `agentflow/tests/test_graph_view.py`, `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Consumes: Task 4's `flow(..., direction=)`, `Subgraph.direction` and `more`, and `DNode.leaves`, `branches` and `cut`.
- Produces:
  - `Diagram.direction: str = ""`;
  - `as_json` gains the top-level `"direction"` and the per-node keys `"leaves"`, `"branches"` and `"cut"`;
  - `graph_view._params` returns `(view, target, depth, max_nodes, direction)`;
  - `graphShows(view)` returns `{target, depth, direction}`, and `graphQuery(view, target, depth, direction)`.

- **`build`:** copies `sub.direction` for `flow` only. It adds `sub.more` to `more`. A node's label gains ` (N bindings)` when `branches >= 2` and ` (leaves)` when `leaves`, both through `clean`. Nothing else is added (no `path`, `line`, `why` or tests).
- **`_params`:** `direction` on a view other than `flow` gives `unknown parameter direction`. A value other than `out` or `in`, a repeat or a blank gives `direction must be one of out, in`. An absent value means `out`.
- **`graph.js`:** `graphUi.direction` (default `"out"`). A `<select id="graph-direction" aria-label="Direction">` with `out` and `in` is shown only when `graphShows(view).direction`. `graphQuery` appends `direction=in` only for `flow` with `in`.

- [x] **Step 1: Write the failing tests:**
  - `test_as_json_direction_and_node_keys`: flow gives `"out"`/`"in"`, other views `""`, and every node has `leaves`, `branches` and `cut`. K6's keys are unchanged (compare a module diagram's keys to a K6 key set).
  - `test_branch_and_leave_labels`: the Mermaid text has `(3 bindings)` and `(leaves)`, and heuristic edges stay `-.->`.
  - `test_build_counts_sub_more`.
  - `test_api_graph_direction`: `view=flow&direction=in` gives 200 with `direction == "in"`. `direction=sideways` gives 400 `direction must be one of out, in`, and the body does not contain `sideways`. `view=module&direction=in` gives 400 `unknown parameter direction`. A repeated `direction` gives 400.
  - In `test_dashboard_js.py`, update `test_graph_picker_without_repos`: `graphShows` gives `direction: true` only for `flow`. `graphQuery('flow', 'x', '', 'in') == "view=flow&target=x&direction=in"`, `graphQuery('flow', 'x', '', 'out') == "view=flow&target=x"` and `graphQuery('module', 'x', '2', 'in') == "view=module&target=x&depth=2"`.
- [x] **Step 2: Run them to see them fail.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_diagram.py agentflow/tests/test_graph_view.py agentflow/tests/test_dashboard_js.py -k "graph or diagram or direction" --import-mode=prepend -q`. Expected: FAIL.
- [x] **Step 3: Implement.**
- [x] **Step 4: Run** the same command without `-k`. Expected: PASS.
- [x] **Step 5: Commit.** "Draw the K9b flow on the dashboard, with a direction select."

**Depends on:** Task 4

---

### Task 9: The MCP tools: `graph_flow`, `graph_card`, `format` and `repo`

**Files:**
- Modify: `agentflow/graph_mcp.py`
- Test: `agentflow/tests/test_graph_mcp.py`

**Interfaces:**
- Consumes: Task 7's `flow.GraphAt` and `cmd_graph(args, at)`; `graph_workspace.enabled`, `members`, `placements`, `refusal_at` and `member_id`; `graph_impact.label`; `graph_walk.DIRECTIONS`.
- Produces:

```python
REPLY_MAX_LINES = 200
FORMATS = ("outline", "json")
NO_REPO = "no such indexed repository in the workspace"
RUN_REPO = "cannot read another repository inside an agentflow run"
def check_arguments(name: str, arguments: dict) -> argparse.Namespace | str   # format and repo never enter the Namespace
def resolve_repo(served: Path, value: str | None) -> flow.GraphAt | None | str  # None: the served repo; str: NO_REPO/RUN_REPO
def call_tool(repo: Path, config: str | None, name: str, arguments: object) -> dict
```

- **Schemas:** as the spec's "The MCP tools". Every tool gains `format` (with each tool's `default`) and `repo` (`text`). `graph_diagram` gains `direction`. `additionalProperties` stays `false`, and the new tools carry `READ_ONLY`. `TOOLS` lists eight tools.
- **`check_arguments`:**
  - It adds `graph_flow` (`direction`, `depth` 1-8 default 4, `max_nodes` 1-300 default 60, the three booleans) and `graph_card` (none).
  - A boolean that is not a JSON boolean gives `<name> must be true or false`.
  - `direction` gives `direction must be one of: out, in`, and `graph_diagram` on a view other than `flow` with `direction` gives `view <view> takes no direction`.
  - `format` gives `format must be one of: outline, json`, and `repo` uses `_string`.
  - The Namespace holds `json` (from `format`) and never `format` or `repo`, so K8's six give the same Namespace as before.
- **`resolve_repo`** (§10), in this order:
  1. Inside a run (`AGENTFLOW_GRAPH_SNAPSHOT` or `AGENTFLOW_RUN` set, even empty), the value is "the same" when it equals the served id (`member_id(checkout_root(served))`) or the served folder label (`graph_workspace._label(checkout, id)`). Anything else gives `RUN_REPO`, and nothing of the workspace is read.
  2. `workspace.graph` off gives `NO_REPO`.
  3. Look in `members()` for an id match, else a label match on exactly one member. None or two give `NO_REPO`.
  4. The served id means `None`.
  5. A member that is not indexed, or whose `share == "none"`, gives `NO_REPO`.
  6. The store comes from `placements()` for that member. A missing path or a non-file gives `NO_REPO`, and so does a non-None `refusal_at(member, store)`.
  7. Otherwise `GraphAt(member.path, store, member.id, graph_impact.label(RepoRow(member.id, member.label, "", "", "")), "")`.
- **`call_tool`:** with `format == "outline"`, it runs with `json=False` and keeps the first `REPLY_MAX_LINES` lines, then adds `cut: N more lines`. With `json`, the stdout is returned unchanged. `isError` follows the exit code. A `str` from `resolve_repo` is an `isError` result with that text.

**Security checks (security-and-hardening):**
- No refused value is echoed.
- A sibling's pack is never read.
- A symlinked or in-checkout store is refused (`refusal_at`, then `open_read(..., checkout=at.repo)`).
- A sibling's store rows go through the same typed reads, which skip a bad row (Task 1).
- The in-run check comes first.

- [ ] **Step 1: Write the failing tests:**
  - `test_tools_list_names_exactly_eight_read_only_tools`, which replaces the six-tool test.
  - `test_flow_and_card_answer_the_outline_by_default`: the text starts `flow out from` / `card `.
  - `test_format_json_is_the_cli_stdout_byte_for_byte` for `graph_flow`, `graph_card`, and `graph_status` with `format: json`.
  - `test_k8_tools_without_new_arguments_are_unchanged`: the existing `CASES` still equal the CLI's JSON.
  - `test_outline_over_200_lines_is_cut`: patch `flow.cmd_graph` to print 250 lines. The reply has 201 lines and ends with `cut: 50 more lines`.
  - `test_new_argument_errors`: each message above, with a sentinel value absent from the text.
  - `test_repo_reaches_an_indexed_sibling`: a two-member workspace. `graph_status` with `repo` naming the sibling answers from its store with no `behind`, and `graph_card` shows the sibling's label. `graph_workspace.settings_for` and `config.load_config` are patched to raise and are never called.
  - `test_repo_refusals`: an unknown repo, an ambiguous label, an unindexed member, `share: none`, an unreadable share, a missing store, a symlinked store and `workspace.graph` off each give exactly `NO_REPO`, without the value.
  - `test_repo_inside_a_run`: with `AGENTFLOW_RUN=""`, another repo gives `RUN_REPO`, and `graph_workspace.members` is patched to raise to prove it is not read. The served id answers normally.
  - `test_repo_label_shared_with_the_served_repo` (Review Focus 5).
  - `test_repo_naming_the_served_repo_is_the_same_as_none`.
- [ ] **Step 2: Run them to see them fail.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_mcp.py --import-mode=prepend -q`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit.** "Serve graph_flow and graph_card over MCP, with format and repo on every tool."

**Depends on:** Task 7

---

### Task 10: In a run: `flow` and `card` for read-only roles

**Files:**
- Modify: `agentflow/agents.py:76-77`
- Test: `agentflow/tests/test_graph_pin.py` (or whichever file holds the `graph_allow` tests: `grep -ln graph_allow agentflow/tests`)

**Interfaces:**
- Consumes: Task 7's CLI.
- Produces: `GRAPH_READ = ("status", "query", "show", "why", "impact", "flow", "card")` and `GRAPH_BARE = ("status", "impact", "card")`. `graph_allow` and `graph_cmd_ok` are unchanged.

**Security checks:** the allow list gains exactly `Bash(<cmd> graph flow *)`, `Bash(<cmd> graph card)` and `Bash(<cmd> graph card *)`. `build`, `diagram` and `mcp` stay out of it. The `Edit` deny on the graph directory is unchanged.

- [ ] **Step 1: Write the failing tests:** `test_graph_allow_lists_flow_and_card` checks the exact new rules in order, with no `build`, `diagram` or `mcp` rule. `test_read_only_role_runs_flow_on_the_snapshot` runs the CLI with `AGENTFLOW_GRAPH_SNAPSHOT` set and `AGENTFLOW_RUN` set; `graph flow` answers from the snapshot and `graph build` is refused.
- [ ] **Step 2: Run them to see them fail.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_pin.py --import-mode=prepend -q` (or the file found). Expected: FAIL.
- [ ] **Step 3: Implement** the two tuples.
- [ ] **Step 4: Run** the same command and `agentflow/tests/test_agents.py`. Expected: PASS.
- [ ] **Step 5: Commit.** "Let a read-only role run graph flow and graph card on its pinned snapshot."

**Depends on:** Task 7

---

### Task 11: The fixtures, end to end (Success criteria 1 to 6)

**Files:**
- Create: `agentflow/tests/fixtures/graph/k9b/csharp/docs/orders.md` (a Markdown link to the endpoint handler's file and to `Shop.Core/Orders/Order.cs`), plus `Shop.Tests/OrdersEndpointTests.cs` if no test file reaches the endpoint's handler file. Check this with `tests` edges in Step 1.
- Create: `agentflow/tests/fixtures/graph/k9b/csharp/expected_flow.yaml`. It is hand-written from the fixture's sources and `k9-csharp/expected_edges.yaml`, never generated, and holds the `out` edge set from the route whose handler calls `IOrderService` and builds `PlaceOrder` (check which one in `expected_edges.yaml`) and the `in` node set from `Order`.
- Create: `agentflow/tests/fixtures/graph/k9b/python/` with `app.py` (FastAPI `POST /orders` → `create_order` → `OrderService.place`, and `GET /orders/{id}` → `get_order` → `fetch`), `service.py`, `tests/test_app.py`, and `expected_flow.yaml`.
- Modify: `agentflow/tests/test_graph_flow_k9b.py`

**Interfaces:**
- Consumes: everything above. The tests build with `graph_build.build(..., download=False)` as `test_graph_k9_csharp.built` does, copying `k9-csharp` and then the overlay.

- [ ] **Step 1: Write the failing tests:**
  - `test_csharp_flow_out_matches_expected` (Criterion 1): the edge set is a superset of `expected_flow.yaml`'s `out`. It goes through `IOrderService` to the registered implementation (`exact`, first) and any other (`heuristic`), through `PlaceOrder` to `PlaceOrderHandler.Handle`, and down to `stores` `Order`. It holds no callee of a sibling endpoint in `Program.cs`.
  - `test_in_is_the_inverse_of_out` (Criterion 2): for every expected `out` edge, `flow(target=dst, direction="in")` reaches its `src`.
  - `test_why_names_the_spec_and_in_lists_tests` (Criterion 3): `--why` on the endpoint has a `specifies` ref `docs/orders.md:<line>`. `in` from `Order` lists the endpoint's route and a non-empty `tests`. No line of `docs/orders.md`'s prose appears in any output.
  - `test_python_flow_falls_back` (Criterion 4): the flow starts at `create_order` (`heuristic`), every step is `heuristic`, and the outline prints the note once. The flow from `GET /orders/{id}` holds no `place`.
  - `test_card_on_the_fixtures` (Criterion 5): the C# card lists `OrdersController` and `HomeController` owners, `Order` with `docs/orders.md:<line>`, the packages, `tests > 0` and the commit. A repository with no route prints `none found (looked for: http, grpc, screen, msg, cmd, job)`.
  - `test_outline_is_a_third_of_the_json` (Criterion 6, the size part): for the CLI and for MCP `graph_flow`, `len(outline) * 3 <= len(json)` on the fixture flow.
  - `test_explain_goldens_untouched`: `git diff --exit-code agentflow/tests/fixtures/explain/` (run as a subprocess) exits 0.
- [ ] **Step 2: Run them to see them fail** (or pass where the earlier tasks already make them pass): `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_flow_k9b.py --import-mode=prepend -q`. A failure here that the fixture is not at fault for is a bug in Tasks 2 to 9, so fix it there, not in `expected_flow.yaml`.
- [ ] **Step 3: Implement** the fixtures, and any fix they expose.
- [ ] **Step 4: Run** the same command, plus `test_graph_k9_csharp.py` and `test_portability.py`. Expected: PASS.
- [ ] **Step 5: Commit.** "Add the K9b fixtures and their end-to-end flow, card and MCP checks."

**Depends on:** Task 8, Task 9, Task 10

---

### Task 12: Docs, the changelog, the version bump and the full suite

**Files:**
- Modify: `docs/agentflow-playbook.md` (§18: a new "Following a flow" section after "What the index reads from C# (K9a)", covering `graph flow`, out and in, fallback, `--why`, tests, `graph card` and MCP `format`/`repo`; and a line in "The MCP server")
- Modify: `CLAUDE.md` and `ARCHITECTURES.md` (the module map and reference table, §5): the `graph_card.py` line and a K9b paragraph after K9a-cs's
- Modify: `CHANGELOG.md` (`Added`: graph flow, graph card, MCP tools and arguments; `Changed`: `graph diagram flow` and the Graph tab now start at a route's handler, plus the `edges_dst_kind` index), `pyproject.toml` and `agentflow/pack.py` (3.45 → 3.46, or past `main`'s version at PR time)
- Modify: `docs/specs/agentflow-knowledge-graph-k9b.md`: record Q1 (the walk-time handler's innermost rule skips a type) and Q2 (`Subgraph.more`) as Decisions 11 and 12, "settled in the plan on 2026-12-06 (each as recommended)", and add `more: int = 0` to the Contracts' `Subgraph gains` line.

- [ ] **Step 1:** Write the docs and the changelog lines, and bump the version (CLAUDE.md "Changelog" steps 1-3).
- [ ] **Step 2:** Run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_portability.py --import-mode=prepend -q`. Expected: PASS.
- [ ] **Step 3:** Run `uvx ruff@0.17.4 check .`. Expected: `All checks passed!`.
- [ ] **Step 4:** Run `git diff --exit-code agentflow/tests/fixtures/explain/` (exit 0). The full suite, `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q`, is the runner's `engine_tests` gate.
- [ ] **Step 5: Commit.** "Document graph flow and graph card, and release 3.46."

**Depends on:** Task 11

---

## Not in K9b

These are the spec's "Out of scope": K9b-ctx (the prompt), K9d (crossing into siblings, `proposed`, the card's
`calls`/`called_by`), K9v (the drawing, and `--why` or tests on the map), K9e (`domain`, `expand` and `why` on
`graph_diagram`), call facts for other languages, a CLI `--repo` flag, and caching walks.
