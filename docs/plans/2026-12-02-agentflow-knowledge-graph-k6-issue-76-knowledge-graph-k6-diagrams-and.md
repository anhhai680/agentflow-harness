# Knowledge graph K6 (diagrams and the Graph tab) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Draw the knowledge graph on request as Mermaid text (`agentflow graph diagram repos|module|flow|trace`), as the dashboard's Graph tab with its own SVG renderer, and as a Trace tab on a run's page.

**Architecture:** `graph_walk.py` reads the live store (only through existing `graph_store` reads) and the gated `LinkSet` into a `Subgraph`. The pure `graph_diagram.py` turns a `Subgraph` into a capped, cleaned, laid-out `Diagram` and then into Mermaid text or the one JSON shape. `flow.py` (CLI), `graph_view.py` (dashboard routes) and `dashboard_ui/graph.js` (SVG, `textContent` only) consume them. No new config key, node kind, edge kind, SQL table or build change.

**Tech Stack:** Python 3.12 stdlib + `pyyaml` (engine); plain browser JS (dashboard); pytest; node, for `test_dashboard_js.py`.

**Spec:** `docs/agentflow-agentflow-knowledge-graph-k6-proposal.md` (§1 interfaces, §2 views, §3 labels, §4 cap, §5 resolving, §6 command, §7 Graph tab, §8 run trace, Security, Testing strategy, Success criteria). Read it by section (`grep -n '^##\|^###'`).

> **Settled q1 (spec gap, header target), answer A.** §6 puts the cleaned target on the Mermaid header's first line, but §1's `Diagram` has no target and `mermaid(d)` takes only `d`. So `Diagram` gains a last field `target: str = ""`, and `build` a keyword-only `target: str = ""`. `mermaid(d)` writes `clean(d.target)` only when it is non-empty, and `as_json`'s `mermaid` key carries the same header. The CLI and `graph_view.diagram` pass the typed target; `run_trace` passes none. Task 1 records this as an Amendment in the K6 spec. The places it touches are marked **(q1)**.

## Global Constraints

- Engine dependencies stay stdlib + `pyyaml>=6`. No vendored JS library (spec Boundaries: "Ask first").
- No project strings in engine files (`test_portability.py` DENYLIST). That covers `graph_walk.py`, `graph_diagram.py`, `graph_view.py`, `dashboard_ui/graph.js` and `dashboard.html`.
- The golden `agentflow/tests/fixtures/explain/*.txt` files never change. No fixture pack changes.
- No new config key (spec decision: the cap and depth are constants), so `config_edit.py` and playbook §14 don't change.
- Constants: `VIEWS = ("repos", "module", "flow", "trace")`, `DEPTHS = {"module": (1, 3), "flow": (4, 8)}` (default, max), `HARD_STOP = 10`, `MAX_NODES = 60`, `MAX_NODES_LIMIT = 300`. A target is 1 to 512 characters.
- `graph_diagram.py` does no I/O: it reads no file, no clock and no environment. Every printed list has a sort key.
- Every label goes through `graph_diagram.clean` (allowed: `A-Z a-z 0-9 space _ . , : / ( ) @ + = * -`). Every CLI line goes through `doctor.printable`. The dashboard sets text only with `textContent`.
- Never drawn: an `answer` node; a node's title, summary, signature or text; any `trust: model` value. Of a sibling's row, only what `graph_impact.safe_row` checks crosses.
- A target is only a lookup (`graph_store` reads). It is never joined into a path or opened.
- `graph diagram` refuses when `AGENTFLOW_GRAPH_SNAPSHOT` or `AGENTFLOW_RUN` is set, even empty. It is added to no allow list. `agents.py`, the PR body, `context_pack.py`, the prompts, the build and `graph_model.py` don't change.
- No file of `overlays.security.when_paths` is touched (`guards.py`, `agents.py`, `config_trust.py`, `safeio.py`, `workspace.py`, `pack.py` beyond `ENGINE_VERSION`, `layers.py`, `detect.py`, `init.py`, `pack_fix.py`, `brief.py`, `vuln.py`, `intake.py`). The `pack.py` change is the version constant only.
- Before a task is done: `uvx ruff@0.17.4 check .` prints `All checks passed!`. Test command form: `uv run --no-project --with pyyaml --with pytest pytest <path> --import-mode=prepend -q`.

## Review Focus

1. **A target typed with shell or path syntax** (`../../etc/passwd`, `pkg/../pkg/a.py`, a trailing `/` on a file, `%2e%2e`) is only looked up and answers "no such target in the index" (404 on the dashboard). Tests in Task 2 (`test_resolve_never_treats_text_as_a_path`) and Task 7 (`test_graph_route_path_like_target_is_a_lookup`).
2. **A repository name, path or symbol holding Mermaid/HTML syntax** (`"]`, `%%{init: …}%%`, `<img src=x onerror=…>`, a backtick, `|`, a newline, `‮`) can't break out of a label or the page. Tests in Task 1 (`test_mermaid_of_hostile_labels_is_inert`), Task 3 (`test_link_node_label_is_cleaned`) and Task 8 (`test_graph_js_labels_are_text`).
3. **A huge module or a fan-out symbol** (thousands of reachable nodes) returns quickly with `and N+ more` and never walks past `HARD_STOP × max_nodes`. Tests in Task 2 (`test_module_walk_stops_at_the_hard_stop`) and Task 1 (`test_build_hard_stop_shows_n_plus`).
4. **A store or links file built before a share or calls change.** A `graph.share: none` member or an undeclared `http` pair must not appear in `repos` or as a `flow` link node, whatever `links.sqlite` still holds. Tests in Task 5 (`test_repos_drops_a_share_none_member_read_now`, `test_repos_drops_undeclared_http`) and Task 3 (`test_flow_link_node_only_through_the_gates`).
5. **A run page opened for a live run, a cancelled run or a run whose module is not plain** (`params.module` absent or failing `_PLAIN`) shows a note, never a 500 or a guess. Tests in Task 7 (`test_run_trace_live_run_note`, `test_run_trace_odd_module_is_no_item`).

---

## File Structure

| File | Responsibility |
|---|---|
| `agentflow/graph_walk.py` (new) | The data types (`Indexed`, `DNode`, `DEdge`, `Subgraph`, `Target`, `Missing`, `Ambiguous`), `resolve`, and the four walks over an open store and a `LinkSet`. It reads stores; it writes nothing. |
| `agentflow/graph_diagram.py` (new, pure) | `clean`, `build` (cap, ids, groups, layout), `mermaid`, `as_json`. |
| `agentflow/graph_view.py` (new) | `diagram(repo, cfg, query)` and `run_trace(run, repo, cfg)` for the dashboard, plus `info(cfg)` for `/api/info`'s `graph` key. Parameter checks, statuses and the gated-links chain for the dashboard. |
| `agentflow/flow.py` | The `graph diagram` subparsers, the in-run refusal, `_graph_diagram(repo, args)`. |
| `agentflow/dashboard.py` | Dispatch `/api/graph`, `/api/repos/<id>/graph` and `/api/runs/<id>/trace`; `/api/info` gains `graph`; `UI_SCRIPTS` gets `graph.js`; `ARTIFACT_ROUTE` gets `trace`. |
| `agentflow/dashboard.html` | The Graph tab button and `graph-view` section; the run page's Trace tab container. |
| `agentflow/dashboard_ui/graph.js` (new) | The picker, target and depth boxes, the SVG renderer, the Mermaid `<pre>` with Copy, candidate buttons, node clicks, and the run page Trace tab. |
| `agentflow/dashboard_ui/main.js`, `run.js` | `VIEWS` gains `graph`; `RUN_TABS` gains `trace`; tab visibility comes from `/api/info`. |
| `agentflow/tests/test_graph_diagram.py`, `test_graph_walk.py`, `test_graph_view.py` (new) | Unit and route tests. |
| `agentflow/tests/test_graph_cli.py`, `test_graph_workspace.py`, `test_dashboard_js.py` | CLI, workspace (success criterion 7) and JS tests. |
| Docs, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | Playbook §10/§18, `ARCHITECTURES.md`, `CLAUDE.md`, "As built in K6", and the 3.29 release. |

Import direction: `graph_diagram` imports only `graph_walk`'s dataclasses and `graph_model.NODE_KINDS`. `graph_walk` imports `graph_store`, `graph_links`, `graph_impact` and `graph_model`. `graph_view` and `flow` import both, plus `graph_workspace`. Nothing imports `graph_view` but `dashboard.py`.

The gated-links chain (spec §2, steps 1 to 3) is a small private helper in each consumer, `flow._diagram_links(repo)` and `graph_view._links(repo)`, following `flow._impact_links` (`flow.py:1654`). It is not a new public interface. Each helper returns `(LinkSet | None, why: str)`.

---

### Task 1: The data types and the pure `graph_diagram`

**Files:**
- Create: `agentflow/graph_walk.py` (only the constants and dataclasses of spec §1 in this task)
- Create: `agentflow/graph_diagram.py`
- Test: `agentflow/tests/test_graph_diagram.py`

**Interfaces:**
- Consumes: `graph_model.NODE_KINDS`, `graph_store.Node`.
- Produces:
  - In `graph_walk`:
    - `VIEWS`, `DEPTHS`, `HARD_STOP`.
    - `Indexed(repo: str, commit: str, indexed_on: str)`.
    - `DNode(key: str, kind: str, label: str, layer: int = 0, group: str = "", current: bool = False)`.
    - `DEdge(src: str, dst: str, kind: str, label: str, heuristic: bool)`.
    - `Subgraph(view: str, nodes: tuple[DNode, ...], edges: tuple[DEdge, ...], indexed: tuple[Indexed, ...], stopped: bool)`.
    - `Target(node: Node | None, prefix: str = "")`, `Missing(message: str)`, `Ambiguous(candidates: tuple[str, ...])`.
  - In `graph_diagram`:
    - `MAX_NODES = 60`, `MAX_NODES_LIMIT = 300`.
    - `clean(text: str, limit: int = 80) -> str`.
    - `Diagram(view, nodes: tuple[DNode, ...], ids: Mapping[str, str], groups: tuple[tuple[str, str], ...], edges: tuple[DEdge, ...], layout: Mapping[str, tuple[int, int]], more: int, more_plus: bool, indexed: tuple[Indexed, ...], target: str = "")`. **(q1)**
    - `build(sub: Subgraph, max_nodes: int = MAX_NODES, *, target: str = "") -> Diagram`. **(q1)**
    - `mermaid(d: Diagram) -> str`.
    - `as_json(d: Diagram) -> dict`. Its keys are `view`, `indexed`, `nodes`, `groups`, `edges`, `more`, `more_plus` and `mermaid`, exactly as spec §7 gives them.

- [x] **Step 1: Write the failing tests** in `test_graph_diagram.py`. Build `Subgraph`s by hand.
  - `test_clean_refuses_every_syntax_character`: for each of `" # < > \` { } [ ] | % ; \n é ‮`, `clean("a" + ch + "b") == "a_b"`. Also check that `clean("a\"]%%{init}%%b") == "a_init_b"`, that `clean("x" * 100) == "x" * 77 + "..."` and that `clean("ok/a.py:f(1) @x+y=z*w-v") == "ok/a.py:f(1) @x+y=z*w-v"`.
  - `test_build_keeps_roots_then_layer_kind_key`: 70 nodes over layers 0 to 2. The kept 60 are sorted by `(layer, kind index in NODE_KINDS + ("repo", "link"), key)`, every layer-0 node is kept even past the cap, `d.more == 10` and `d.more_plus is False`, and no edge has an end that was cut.
  - `test_build_hard_stop_shows_n_plus`: with `sub.stopped=True`, `d.more_plus is True` and the Mermaid line is `  more["and 10+ more"]`.
  - `test_ids_and_edge_order_stable_under_shuffle`: the same nodes and edges, shuffled with `random.Random(1)`, give the same `mermaid(build(...))`.
  - `test_dashed_only_for_heuristic`: an exact edge renders `-->` and a heuristic one `-.->`.
  - `test_layout_layers_and_orders`: `d.layout[key] == (layer, order)`. Order counts from 0 inside each layer after the barycentre pass. Assert one 3-layer example by literal.
  - `test_module_group_is_a_subgraph`: nodes with `group="module pkg"` give the line `  subgraph s0["module pkg"]`. Their node lines are indented 4 spaces, then `  end`. The `groups` field is `(("s0", "module pkg"),)`.
  - `test_mermaid_literal`: one fixed `Diagram` with 3 nodes, 2 edges, a group, `more=2` and one `Indexed`, with `target="pkg/a.py"`. Its `mermaid(d)` equals a literal string beginning `%% agentflow graph diagram module pkg/a.py\n%% indexed: 1a2b3c4d 2026-12-02\nflowchart LR\n`. Check a `trace` diagram uses `flowchart TD`, and a several-repository `indexed` header gives `%% indexed: app 1a2b3c4d 2026-12-02, lib unknown 2026-12-01`.
  - `test_mermaid_of_hostile_labels_is_inert`: node labels and the target hold `"]`, `%%{init: {"theme":"dark"}}%%`, `<img src=x onerror=alert(1)>`, a backtick, `|`, `\n` and `click n0 href "javascript:x"`. The output has no `"` inside any `["…"]` or `|"…"|`, no `%%{`, no `<`, no line that starts `click` or `classDef` or `style`, and exactly the number of lines the node and edge counts give.
  - `test_as_json_shape`: the top keys are exactly spec §7's. Each node has `id, key, kind, label, layer, order, group, current`. Keys are given only for `file/doc/package/symbol/route/item` of at most 512 characters, else `""`, so a `repo:` or `link:` key is `""`. The `more` node is not in `nodes`. Edges are `{src, dst, label, dashed}` with `src`/`dst` the `n<i>` ids. `mermaid` equals `mermaid(d)`.

- [x] **Step 2: Run the tests to verify they fail**
  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_diagram.py --import-mode=prepend -q`
  Expected: FAIL, with ImportError: no module `agentflow.graph_diagram`.

- [x] **Step 3: Implement** the dataclasses in `graph_walk.py`, all frozen, plus `graph_diagram.py`.
  - `clean`: spec "Code style".
  - The kind order for the sort is `NODE_KINDS + ("repo", "link")`.
  - Ids: `n<i>` in kept order. Groups: `s<i>` in sorted order of their label.
  - Layout: the kept order is the starting order. Run one barycentre pass from layer to layer, sorting each layer's nodes by the mean order of their neighbours in the layer above (key as the tie-break). Then number them.
  - `mermaid`:
    - The header follows §6.
    - **(q1)** `d.target` goes in through `clean` and only when non-empty.
    - The node lines come in id order, except that a group's nodes sit inside their `subgraph … end`.
    - The `more` node comes last.
    - The edges are sorted by `(int(src[1:]), int(dst[1:]), label)`.
  - `as_json`'s `indexed` is `[{"repo","commit","indexed_on"}]`.
  - **(q1)** In `docs/agentflow-agentflow-knowledge-graph-k6-proposal.md`, do two things:
    - In §1, add `target: str = ""` as the last field of `Diagram`, and change `build` to `build(sub: Subgraph, max_nodes: int = MAX_NODES, *, target: str = "") -> Diagram`.
    - Add a numbered entry under `## Amendments`: "The header's target (plan q1, answer A): `Diagram` carries the typed target and `build` takes it as a keyword, so `mermaid(d)` can write §6's header. `run_trace` passes none."

- [x] **Step 4: Run the tests to verify they pass** (the same command). Expected: PASS. Then run `uvx ruff@0.17.4 check .` and expect `All checks passed!`.

- [x] **Step 5: Commit.** The runner commits; the message is "Add the pure graph diagram builder and its Mermaid and JSON forms".

**Depends on:** none

---

### Task 2: `resolve` and the `module` view

**Files:**
- Modify: `agentflow/graph_walk.py`
- Test: `agentflow/tests/test_graph_walk.py` (new)

**Interfaces:**
- Consumes:
  - From Task 1: the dataclasses.
  - From `graph_store`: `node(conn, id)`, `nodes_at(conn, path)`, `files(conn)`, `search(conn, query, kind=None, limit=10)`, `SEARCH_MAX`, `incoming(conn, node_id, kinds)`, `neighbours(conn, id, 1)`, `meta(conn)`.
  - `graph_impact.indexed_on(built_at)` and `graph_links.COMMIT`.
- Produces:
  - `resolve(conn, view: str, text: str) -> Target | Missing | Ambiguous`.
  - `module(conn, root: Target, depth: int, max_nodes: int) -> Subgraph`.
  - A private `_indexed(conn, label: str) -> Indexed` helper that later walks reuse. It takes the commit's first 8 characters when it matches `graph_links.COMMIT`, else `""`.

**Fixture.** `test_graph_walk.py` builds one module-scoped toy repository the way `test_graph_cli.py` does: `make_repo` plus `graph build`. Add, beside the K1 files `pkg/slots.py`, `pkg/cap.py` and `tests/test_cap.py`:
- `pkg/pyproject.toml`, a package named `toypkg`;
- `api/routes.py`, a FastAPI `@app.get("/users/{id}")` handler `get_user` that calls `pkg.cap.RunCapHold`;
- `backlog.yml` and the `docs/specs`/`docs/plans` pair from `test_graph_context.BACKLOG`/`SPEC`/`PLAN`.

The trace tests reuse `test_graph_context.graph_repo_with_runs` (import the fixture), so every id form is one the build really writes (`item:<id>`, `run:<id>`, `pr:<n>`).

- [x] **Step 1: Write the failing tests**
  - `test_resolve_forms`:
    - A node id (the text holds `:`) resolves to that node.
    - `http:GET:/users/:id` resolves to the route, found by search with `kind="route"`, `limit=SEARCH_MAX`, name equal to the text, and trust not model.
    - `pkg/cap.py` resolves to the file node, and `pkg` and `pkg/` to `Target(node=None, prefix="pkg/")` for `module` only.
    - For flow, `pkg.cap.RunCapHold` resolves to the one symbol whose name equals the text. For trace, `web` resolves to `item:web`.
  - `test_resolve_refusals`:
    - `""` and `"x" * 513` give `Missing`.
    - `trace` with `pkg/cap.py` gives `Missing("a file node is not a target of the trace view")`.
    - `module` with an unknown path gives `Missing("no such target in the index: nope.py")`.
    - A name found in more than one symbol gives `Ambiguous` with sorted ids, at most 20.
    - `trace` with a spec doc that `specifies` two items gives `Ambiguous`.
  - `test_resolve_never_treats_text_as_a_path`: `../../etc/passwd`, `pkg/../pkg/cap.py` and `/etc/passwd` all give `Missing("no such target in the index: …")`. Monkeypatch `builtins.open` and `os.stat` to raise inside `resolve`: neither is called.
  - `test_module_of_a_file_depth_1`:
    - The node keys are `pkg/slots.py` (root, group `module pkg/slots.py`), `pkg/cap.py` (in, `imports`) and `tests/test_cap.py`. That last one is in through `tests` when the build makes that edge, else through `imports`; assert whatever edge `graph_store.incoming` gives.
    - Every label starts with `file `.
    - A symbol `references` between two files is collapsed to one heuristic edge labelled `references`.
  - `test_module_of_a_directory_and_a_package`: `pkg/` and the `toypkg` package node both group every file under `pkg/` in one group. At depth 2, files that import the depth-1 files are added. No edge is drawn between two outside files.
  - `test_module_walk_stops_at_the_hard_stop`: monkeypatch `graph_walk.HARD_STOP` to 1 and `max_nodes=2`. The result has `stopped=True` and at most 2 nodes recorded past the roots.
  - `test_indexed_line`: `sub.indexed == (Indexed(<label>, <first 8 of meta commit>, <indexed_on(built_at)>),)`.

- [x] **Step 2: Run to verify fail.** Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_walk.py --import-mode=prepend -q`. Expected: FAIL (no `resolve`).

- [x] **Step 3: Implement `resolve` and `module`.**
  - `resolve` follows the spec §5 order and its kinds per view:
    - module: file, doc, package or prefix;
    - flow: route, symbol or file;
    - trace: item, or a doc with an outgoing `specifies`.
  - Messages:
    - Missing is `no such target in the index: <printable(text)[:80]>`.
    - The kind refusal is `a <kind> node is not a target of the <view> view`.
  - The `Ambiguous` candidates are ids, sorted, at most 20.
  - `module`:
    - Breadth first, by layer, from the module's files.
    - Outgoing: `neighbours(conn, id, 1)` filtered to `src == id` and kind `imports`. Incoming: `incoming(conn, id, ["imports", "tests"])`.
    - Symbol `references` are lifted to their files through the `contains` parent.
    - Stop recording at `HARD_STOP * max_nodes` and set `stopped`.
    - No new SQL.

- [x] **Step 4: Run to verify pass** (the same command), then ruff.

- [x] **Step 5: Commit.** The message is "Resolve diagram targets by lookup and walk the module view".

**Depends on:** Task 1

---

### Task 3: The `flow` view and its link nodes

**Files:**
- Modify: `agentflow/graph_walk.py`
- Test: `agentflow/tests/test_graph_walk.py`, `agentflow/tests/test_graph_workspace.py`

**Interfaces:**
- Consumes: `resolve`; `graph_links.LinkSet` and its rows (`consumer`, `provider`, `consumer_path`, `provider_path`, `key`, `grain`, `confidence`); `graph_impact.safe_row(row, repos) -> bool`; `graph_impact.label(repo)`.
- Produces: `flow(conn, root: Target, depth: int, max_nodes: int, links: LinkSet | None, here: str) -> Subgraph`.

- [x] **Step 1: Write the failing tests**
  - `test_flow_from_a_route_steps_to_its_file`: from `http:GET:/users/:id`, the route (layer 0) has a `contains` edge from `api/routes.py`, and `get_user` → `pkg.cap.RunCapHold` is a dashed `references` edge. The walk stops at `depth`.
  - `test_flow_from_a_symbol_and_a_file`: each start yields its own layer 0 and reaches `pkg/slots.py` by `imports` (an exact edge).
  - `test_flow_without_links_stops_at_the_edge`: `links=None` gives no node of kind `link`.
  - In `test_graph_workspace.py`, add `test_flow_link_node_only_through_the_gates`. Use `set_up_http`/`app_calls_lib` and build with `build_all()`.
    - `flow` from `app`'s call file ends in exactly one `link` node.
    - Its key is `link:<lib id>:<provider_path>:<key>` and its label is `<lib label>: <provider_path> <key>`.
    - The edge is kind `link`, labelled with the grain, and dashed for `http`.
    - No node key belongs to `lib`'s store.
    - With `workspace.calls` removed (re-gated with `http_gated`), the `http` link node is gone.
    - With `here` set to `lib`'s id, no link nodes appear.
  - `test_link_node_label_is_cleaned`: a hand-made `LinkSet` row whose `provider_path` holds `"]` is dropped by `safe_row`. A row with a safe but long path is cut by `clean`.

- [x] **Step 2: Run to verify fail.** Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_walk.py agentflow/tests/test_graph_workspace.py --import-mode=prepend -q -k "flow"`. Expected: FAIL.

- [x] **Step 3: Implement `flow`.**
  - Breadth first over outgoing `references` and `imports` (from `neighbours`, filtered to `src == id`).
  - A route root first adds `incoming(route, ["contains"])`'s file.
  - Link rows have `row.consumer == here` and `row.consumer_path` equal to a file path on the walk, and pass `safe_row(row, links.repos)`. Rows grouped by `(provider, provider_path, key)` make one node. Edges are grouped per (file, link node) and are `heuristic` only when all their rows are.
  - Labels are `file <path>`, `symbol <qualified name>` and `route <key rebuilt from the checked key>`.

- [x] **Step 4: Run to verify pass**, then ruff.

- [x] **Step 5: Commit.** The message is "Walk the flow view and end it at checked link nodes".

**Depends on:** Task 2

---

### Task 4: The `trace` view

**Files:**
- Modify: `agentflow/graph_walk.py`
- Test: `agentflow/tests/test_graph_walk.py`

**Interfaces:**
- Consumes: `resolve`, `incoming`, `neighbours`.
- Produces: `trace(conn, root: Target, max_nodes: int, *, run_id: str = "", runs: bool = True) -> Subgraph`.
  - The root's node may be `item:<id>`, or `run:<id>` (from Task 7's `run_trace` only).

- [x] **Step 1: Write the failing tests** (fixture `graph_repo_with_runs`):
  - `test_trace_from_an_item`: `trace(root=item:web)` has these layers:

    | Layer | Contents |
    |---|---|
    | 0 | `item:core` (via `depends_on`) |
    | 1 | `item:web` |
    | 2 | the spec doc `docs/specs/web.md` |
    | 3 | its `section` nodes (not `decision` nodes, so "Use SQLite…" is absent) |
    | 4 | the plan doc |
    | 5 | `run:20261129-0900-web` |
    | 6 | `pr:7`, labelled `PR #7` |
    | 7 | `pkg/a.py` |

    - No node has kind `answer`.
    - Every edge is exact.
    - The layout is `flowchart TD` through `mermaid`.
  - `test_trace_from_a_spec_doc`: `resolve(conn, "trace", "docs/specs/web.md")` gives the item as its root, and the result equals the item's trace.
  - `test_trace_run_id_marks_current`: with `run_id="20261129-0900-web"`, that run and its PR have `current=True` and the other run does not.
  - `test_trace_runs_false_stops_after_plans`: with `runs=False`, every layer is ≤ 4.
  - `test_trace_from_a_run_root`:

    | Layer | Contents |
    |---|---|
    | 1 | `run:<id>` |
    | 2 | `pr:7` |
    | 3 | `pkg/a.py` |
    | 0 | the docs it `implements` |

    - No `answer` node.

- [x] **Step 2: Run to verify fail.** Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_walk.py --import-mode=prepend -q -k trace`.

- [x] **Step 3: Implement `trace`.**
  - Use the fixed layers of spec §2, or §8 for a run root. An end of the wrong kind is skipped, and a `touches` end with no node is skipped.
  - Labels are `item <id>`, `doc <path>`, `section <name>`, `requirement <name>`, `run <id>` and `PR #<n>`.
  - The cap's roots are the item, or the run for a run root.

- [x] **Step 4: Run to verify pass**, then ruff.

- [x] **Step 5: Commit.** The message is "Trace an item or a run through its specs, plans, runs, PRs and files".

**Depends on:** Task 2

---

### Task 5: The `repos` view (success criterion 7)

**Files:**
- Modify: `agentflow/graph_walk.py`
- Test: `agentflow/tests/test_graph_workspace.py`

**Interfaces:**
- Consumes: `LinkSet` (`repos`, `rows`, and each `RepoRow`'s id, commit and built_at), `graph_impact.label`, `graph_impact.safe_row`, `graph_impact.indexed_on`.
- Produces: `repos(links: LinkSet) -> Subgraph`, whose `indexed` holds one entry per `RepoRow`, sorted by label.

- [x] **Step 1: Write the failing tests** in `test_graph_workspace.py`, gated as the caller will gate. Use a local helper `gated(links)` = `http_gated(restricted(links, linked_ids()), allowed_calls())`.
  - `test_repos_edges_equal_the_grouped_rows`:
    - The edges equal `Counter((r.consumer, r.provider, r.grain, r.confidence) for r in gated rows if safe_row(r, links.repos))`. Each edge is labelled `<grain> x<count>` and dashed iff heuristic.
    - `stray` is a node with no edge.
    - Each node is labelled `repo <label>`.
  - `test_repos_drops_undeclared_http`: with no `workspace.calls`, there is no edge with grain `http`.
  - `test_repos_drops_a_share_none_member_read_now`: after `set_pack(lib, share none)` with no relink, `lib` is no node and no edge names it.

- [x] **Step 2: Run to verify fail.** Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_workspace.py --import-mode=prepend -q -k repos`.

- [x] **Step 3: Implement `repos`.** Nodes are keyed `repo:<id>` at layer 0. Edges are keyed by group, and a pair with exact and heuristic rows has two edges.

- [x] **Step 4: Run to verify pass**, then ruff.

- [x] **Step 5: Commit.** The message is "Draw the workspace's repositories and their gated links".

**Depends on:** Task 1

---

### Task 6: `agentflow graph diagram`

**Files:**
- Modify: `agentflow/flow.py:1501-1539` (the parsers), `:1871` (`cmd_graph`), plus a new `_graph_diagram(repo, args) -> int` and `_diagram_links(repo) -> tuple[LinkSet | None, str]` beside `_impact_links`
- Test: `agentflow/tests/test_graph_cli.py`, `agentflow/tests/test_graph_workspace.py`

**Interfaces:**
- Consumes: Tasks 1 to 5; `_graph_number(low, high)` (`flow.py:1210`); `_graph_arg(parser, with_json=True)`; `graph_store.open_read(graph_store.path_for(pack.state_dir(repo)), checkout=pack.checkout_root(repo))`; `graph_report.NO_INDEX`; `graph_workspace.enabled()`, `member_id`, `linked_ids`, `allowed_calls`.
- Produces: the CLI of spec §6:

  ```
  graph diagram repos [--max-nodes N] [--json]
  graph diagram module|flow TARGET [--depth N] [--max-nodes N] [--json]
  graph diagram trace TARGET [--max-nodes N] [--json]
  ```

- [x] **Step 1: Write the failing tests** in `test_graph_cli.py` (fixtures `built`/`indexed`, helper `graph(capsys, *argv)`):
  - `test_diagram_module_prints_mermaid`:
    - `graph diagram module pkg/cap.py` gives exit 0.
    - Line 1 is `%% agentflow graph diagram module pkg/cap.py` **(q1)**, line 2 starts `%% indexed: `, and line 3 is `flowchart LR`.
    - `--json` gives `json.loads(out)["view"] == "module"`.
  - `test_diagram_refuses_inside_a_run`: with `AGENTFLOW_RUN=""` and, separately, `AGENTFLOW_GRAPH_SNAPSHOT=<x>` set, the exit is 1 and the output is `error: graph diagram cannot run inside an agentflow run (<NAME> is set)`.
  - `test_diagram_no_index`: on a repo with no store, the output is `graph_report.NO_INDEX` and the exit is 1.
  - `test_diagram_argparse_bounds`: `--max-nodes 0`, `--max-nodes 301`, `module --depth 4`, `flow --depth 9` and `repos pkg` each exit 2 (`SystemExit`).
  - `test_diagram_missing_and_ambiguous`:
    - A missing target prints `error: no such target in the index: nope.py` and exits 1.
    - An ambiguous one prints the §5 line plus one candidate per line, as text even with `--json`, and exits 1.
  - `test_diagram_dash_C`: `agentflow -C <repo> graph diagram module pkg/cap.py` from another directory prints the same text.
  - `test_diagram_off_still_reads`: with `graph.enabled: false` after a build, the diagram still prints, as `show` does.
  - In `test_graph_workspace.py`:
    - `test_diagram_repos_byte_stable`: `graph diagram repos` run twice gives the same bytes.
    - `test_diagram_repos_refusals`:
      - With `workspace.graph` off: `error: cross-repository links are off (workspace.graph)`.
      - With the links file removed: ``error: no links yet: run `agentflow graph build --all` ``.

- [x] **Step 2: Run to verify fail.** Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_cli.py agentflow/tests/test_graph_workspace.py --import-mode=prepend -q -k diagram`.

- [x] **Step 3: Implement.**
  - **Parser.** `diagram` becomes a subparser of `graph` with `dest="diagram_view"`, required, holding one parser per view.
    - `module` and `flow` take a positional `target` and `--depth` (`_graph_number(1, 3)` default 1; `_graph_number(1, 8)` default 4).
    - All four take `--max-nodes` (`_graph_number(1, 300)`, default 60) and go through `_graph_arg`.
  - **`cmd_graph`.** The in-run refusal condition becomes `args.graph_command in ("build", "diagram") or every`. Then, before `graph_pin.env_snapshot`, `diagram` dispatches to `_graph_diagram`.
  - **`_graph_diagram`.**
    1. `repos` needs `graph_workspace.enabled()`. It then takes `_diagram_links`, calls `repos(links)` and opens no local store.
    2. Every other view opens the live store; no `meta()["commit"]` gives NO_INDEX.
    3. It calls `resolve`. On `Missing` it prints `error: …`. On `Ambiguous` it prints the §5 line and the candidates.
    4. It walks: `flow` gets `links` from `_diagram_links` (None when off or unusable) and `here = member_id(checkout_root(repo))`.
    5. It runs `build(sub, args.max_nodes, target=args.target)` **(q1)**.
    6. It prints `mermaid(d)` or `json.dumps(as_json(d), indent=2)`, every line through `printable`.
    7. It closes the connection in `finally`.

- [x] **Step 4: Run to verify pass**, then run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_cli.py --import-mode=prepend -q` in full (the existing graph commands are unchanged), then ruff.

- [x] **Step 5: Commit.** The message is "Add agentflow graph diagram for the repos, module, flow and trace views".

**Depends on:** Tasks 3, 4, 5

---

### Task 7: The dashboard routes (`graph_view.py`)

**Files:**
- Create: `agentflow/graph_view.py`
- Modify: `agentflow/dashboard.py`:
  - `:194` `ARTIFACT_ROUTE` gains `trace`;
  - `:1026` `_get` dispatches `/api/graph` (the default repository) and `/api/repos/<id>/graph`;
  - `:1033` `/api/info` gains `"graph"`;
  - `:1090` `_artifact_get` handles `trace`.
- Test: `agentflow/tests/test_graph_view.py` (new)

**Interfaces:**
- Consumes: Tasks 1 to 5; `graph_runs._PLAIN` (`graph_runs.py:37`); the run's state `params.module`.
- Produces:
  - `diagram(repo: Path, cfg: Config | None, query: dict[str, list[str]]) -> tuple[int, dict]`.
  - `run_trace(run, repo: Path, cfg: Config | None) -> tuple[int, dict]`.
  - `info(repo: Path, cfg: Config | None) -> dict`, which returns `{"enabled": bool, "repos": bool}`.
    - `enabled` is `cfg.graph.enabled`, False when `cfg` is None.
    - `repos` is `graph_workspace.enabled()` and a usable links file.
  - A 200 answer is `as_json(d)`. An `Ambiguous` answer is 200 `{"candidates": [...]}`. An error is `self._error(status, msg)`.

- [x] **Step 1: Write the failing tests**
  - Drive `diagram(...)` directly, plus a few calls through the server, the way the dashboard tests do (token header).
  - Build stores with `test_graph_walk`'s fixture helpers and `test_graph_context.graph_repo_with_runs`.
  - `test_graph_route_param_checks`. Each case is a 400 with its exact message:

    | Query | Message |
    |---|---|
    | `view=x` | `view must be one of repos, module, flow, trace` |
    | `view` sent twice, or `view=` (blank) | `send exactly one view` |
    | `foo=1` | `unknown parameter foo` |
    | `view=repos&target=a` | `the repos view takes no target` |
    | `view=module` (no target) | `send exactly one target` |
    | `depth=0`, `depth=4` (module) | `depth must be a whole number from 1 to 3` |
    | `depth=9` (flow) | `depth must be a whole number from 1 to 8` |
    | `depth=1` (trace) | `unknown parameter depth` |
    | `max=0`, `max=301`, `max=1e2` | `max must be a whole number from 1 to 300` |
    | a 513-character target | `target must be 1 to 512 characters` |
    | `view=trace&target=pkg/cap.py` | `a file node is not a target of the trace view` |

    - `max` defaults to 60.
  - `test_graph_route_path_like_target_is_a_lookup`: `target=../../etc/passwd` gives 404 `no such target in the index: ../../etc/passwd`.
  - `test_graph_route_statuses`:
    - `graph.enabled` off gives 409 `graph.enabled is off`.
    - No store gives 404 with `graph_report.NO_INDEX`.
    - `repos` with `workspace.graph` off gives 409 `cross-repository links are off (workspace.graph)`, and with no links file gives 409 ``no links yet: run `agentflow graph build --all` ``.
    - An ambiguous target gives 200 with only the `candidates` key.
  - `test_graph_route_json_never_sends_sibling_keys`: a `flow` answer with a link node has `key == ""` for it, and no value of any node equals a `repo:` or `link:` key.
  - `test_graph_routes_by_repository`: `/api/graph` serves the default repository, `/api/repos/<other id>/graph` serves the other, and an unknown id gives 404.
  - `test_info_graph_flags`: the four on/off combinations of `graph.enabled` × `workspace.graph`-with-links give the matching `{"enabled", "repos"}`.
  - Run trace tests. Each answer always carries `indexed` and never `candidates`.
    - `test_run_trace_finished_indexed_run`: 200, rooted at `item:web`, with the run and its PR `current: true` and `"note": ""`.
    - `test_run_trace_live_run_note`: a live run on `web` with no `run` node gives `runs=False` (every layer ≤ 4) and the note `This run joins the index after it ends and the next \`agentflow graph build\`.`
    - `test_run_trace_odd_module_is_no_item`: `params.module` of `../x` or absent, and no run node, gives empty `nodes`, `groups` and `edges`, `mermaid ""`, `more 0` and the note `This run's item is not in the index (built <date>).`
    - `test_run_trace_no_item_indexed_run`: an indexed run with no item gives the run-root trace.
    - `test_run_trace_refuses_params`: `/api/runs/<id>/trace?x=1` gives 400 `unknown parameter x`.
    - Graph off gives 409, and no index gives 404 NO_INDEX.

- [x] **Step 2: Run to verify fail.** Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_view.py --import-mode=prepend -q`.

- [x] **Step 3: Implement.**
  - **Parameter checks.** Check the allowed parameter names per view first (`view`, `target`, `max`, plus `depth` for module and flow). A key `parse_qs` gives with more than one value, or that is present but blank, is "send exactly one <name>". Use `keep_blank_values=True` in the dashboard's call to `graph_view` only, so a blank value is seen. Do not change `_get`'s shared parse.
  - **Integers.** Parse with `str.isdigit()` and no sign, then check the bounds.
  - **The chain.** It mirrors Task 6: `_links(repo)`, open the store, NO_INDEX, `resolve`, walk, then `build(sub, max_nodes, target=target)` **(q1)**. `run_trace` passes no target.
  - **The run trace.** The item comes from `run.state.params.get("module")` and only when `graph_runs._PLAIN.fullmatch` passes. `<date>` is `graph_impact.indexed_on(meta["built_at"])`. Always close the connection.

- [x] **Step 4: Run to verify pass.** Also run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py --import-mode=prepend -q`, since `/api/info` changed shape; existing keys must stay. Then ruff.

- [x] **Step 5: Commit.** The message is "Serve graph diagrams and the run trace on the dashboard".

**Depends on:** Task 6

---

### Task 8: The Graph tab and the run page's Trace tab (`graph.js`)

**Files:**
- Create: `agentflow/dashboard_ui/graph.js`
- Modify:
  - `agentflow/dashboard.py:182` (`UI_SCRIPTS` gains `graph.js`);
  - `agentflow/dashboard.html:369` (a `tab-graph` button after Lessons, hidden by default) and `:442` (a `graph-view` section);
  - the run page's tab strip and a `run-trace` panel;
  - `dashboard_ui/main.js:131` (`VIEWS` gains `"graph"`; `show` calls `loadGraph()`; `loadInfo` hides or shows `tab-graph` from `info.graph.enabled`);
  - `dashboard_ui/run.js:10` (`RUN_TABS` gains `"trace"`, loaded through `loadRunTrace(runId)`).
- Test: `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Consumes: Task 7's JSON (`/api/graph?view=&target=&depth=&max=`, `/api/runs/<id>/trace`, `/api/info` `graph`).
- Produces:
  - `loadGraph()`, `drawGraph(answer, into)` and `loadRunTrace(runId)`.
  - A click handler `graphClick(node)`. It returns the query object it requests, or `null`.

- [ ] **Step 1: Write the failing tests** (`js([...], FAKE_EL + …)`, with stubs from `fixtures/js/`):
  - `test_graph_tab_hidden_when_disabled`: `info.graph.enabled = false` leaves `tab-graph` hidden.
  - `test_graph_picker_without_repos`: `info.graph.repos = false` gives a picker with options `module, flow, trace`.
  - `test_graph_js_labels_are_text`: a node label `<img src=x onerror=alert(1)>` lands in a `textContent` of the SVG `<text>`. No element's `innerHTML` is set, and no `id`/`class` attribute holds the label.
  - `test_graph_svg_up_to_60_mermaid_above`:
    - 60 nodes give an `svg` element plus the Mermaid `<pre>` and Copy.
    - 61 nodes give no `svg`, a `pre` whose `textContent` is the answer's `mermaid`, and a Copy button.
    - A dashed edge gets `stroke-dasharray`.
  - `test_graph_click_routes`:
    - A `file` node with key `pkg/a.py` requests `{view: "module", target: "pkg/a.py"}`.
    - A `symbol` and a `route` request `flow`, and an `item` requests `trace`.
    - A `run` node, or a node with `key ""`, returns `null` and makes no request.
  - `test_graph_candidates_are_buttons`: a `{"candidates": [...]}` answer renders one button per candidate. Clicking one re-requests with that candidate as the target.
  - `test_run_trace_tab_shows_note_and_indexed`: the note and the `indexed` commit and date render as text, and no SVG appears when `nodes` is empty.

- [ ] **Step 2: Run to verify fail.** Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py --import-mode=prepend -q -k "graph or run_trace"`.

- [ ] **Step 3: Implement `graph.js`.**
  - **Layout.** `x = layer * 200` for LR (`y` for trace's TD) and `y = order * 60`. Boxes are `rect` plus `text`. Edges are `line` with `stroke-dasharray="4 3"` when dashed. Build elements with `document.createElementNS` and `setAttribute` only, from numbers and fixed strings.
  - **Requests.** Build them with `URLSearchParams`, each parameter once. The repository comes from `repos.js`'s selection (the `/api/repos/<id>/graph` form).
  - **Controls.** Add no edit control and no build button. The target box is hidden for `repos`, and the depth box shows only for module and flow.

- [ ] **Step 4: Run to verify pass.** Also run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py --import-mode=prepend -q -k "script or html"` (the `UI_SCRIPTS` list), then ruff.

- [ ] **Step 5: Commit.** The message is "Add the dashboard's Graph tab and the run page's Trace tab".

**Depends on:** Task 7

---

### Task 9: Docs and the 3.29 release

**Files:**
- Modify:
  - `docs/agentflow-playbook.md`: §10 (line ~459), one line per `graph diagram` view; §18 (line ~1140), a new "Diagrams" subsection before "Troubleshooting" (~1468) covering the four views, the cap, the header, the Graph tab and the Trace tab.
  - `ARCHITECTURES.md`, module map rows for `graph_walk.py`, `graph_diagram.py`, `graph_view.py` and `dashboard_ui/graph.js`.
  - `CLAUDE.md`, one K6 paragraph after K3c's, plus the `graph diagram` line in Commands.
  - `docs/agentflow-knowledge-graph-proposal.md`, "As built in K6" before "Next step" (~1066).
  - `CHANGELOG.md`, `pyproject.toml:7` and `agentflow/pack.py:27`.
- Test: `agentflow/tests/test_packaging.py`, `agentflow/tests/test_portability.py`

- [ ] **Step 1: Write the docs.** In the playbook §18 "Diagrams", state:
  - the commands of spec §6;
  - that `repos` needs `workspace.graph`;
  - that diagrams are never written to a file;
  - that the command refuses inside a run;
  - the 60-node cap with `--max-nodes` (1–300);
  - what dashed means.
- [ ] **Step 2: Release.**
  - Add a line under `## [Unreleased]` → `### Added`: "`agentflow graph diagram` (repos, module, flow, trace) as Mermaid, the dashboard's Graph tab and a run page Trace tab (K6)."
  - Set `pyproject.toml` `version = "3.29"` and `pack.ENGINE_VERSION = "3.29"`.
  - Rename the section to `## [3.29] - 2026-12-02` and open a fresh empty `## [Unreleased]` above it.
  - If `main` is past 3.29 when the PR is made, bump past it.
- [ ] **Step 3: Verify.**
  - Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_portability.py --import-mode=prepend -q`. Expected: PASS.
  - Run: `bin/agentflow validate`. Expected: `0 warnings`.
  - Run: `uvx ruff@0.17.4 check .`. Expected: `All checks passed!`.
  - Run: `git diff --stat main -- agentflow/tests/fixtures/explain agentflow/agents.py agentflow/context_pack.py agentflow/prompts agentflow/config_edit.py`. Expected: empty output (success criteria 8 and 9).
- [ ] **Step 4: Commit.** The message is "Document graph diagrams and release 3.29".

**Depends on:** Task 8
