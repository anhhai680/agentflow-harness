# Knowledge graph K9b-ctx (the card and the flow in a run's prompt) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Put three pointer blocks into the `{context}` pack: the repository card (define and plan steps), "Entry points this step touches" (every pack step with an entry point), and "Reached from" (review steps outside define and plan). A prompt with no block stays K2's pack byte for byte.

**Architecture:** `context_pack.py` stays pure. It gains the constants, `shares`, `route_text`, `phrases`, the records `Flow`/`Reached`/`Reach`/`Block`, the three block renderers, and a `blocks` argument to `select` (with `Pack.parts`/`Pack.entries`). `graph_lane.py` decides which steps get which block (`takes_card`/`takes_flow`/`takes_reach`). In `_pick` it finds the entry points and the changed symbols in the run's pinned snapshot, runs K9b's `graph_walk.flow` and `graph_card.card`, and builds each block in its own `try`, so a failure records one fixed `graph_stale` and the rest of the pack is built as before. `gitops.changed_spans` gives the base-side line ranges of the run's diff.

**Tech Stack:** Python 3.12 stdlib + `pyyaml` (engine), pytest, git.

**Spec:** `docs/specs/agentflow-knowledge-graph-k9b-ctx.md`. Its Contracts section is the interface. Its §2 to §10 are the behaviour, as amended by the answer below.

**Answer taken in the plan step (q1, option A).** The entry-point walk is `graph_walk.flow(conn, Target(entry), 2, ENTRY_NODES, None, "", direction="out", include_tests=True)`. Its result is *shown* one level deep. `entry_block` draws step lines only for the layer-1 steps of the layer-0 handlers, and it reads layer 2 only for the `binds` edges out of a layer-1 node. It folds those into that step's line: `handled by ...` when the layer-1 node is a type step (a mediator request: K9b §1 "Steps from a class", recognised by a `Node.name` with no `.`), else `bound to ...`. Exact targets come first, then node id. After `BRANCHES_SHOWN` targets it ends in `, and N more`, with N = max(`DNode.branches`, the binds edges drawn) minus the number shown. No other layer-2 node is ever a line. The reason: a `binds` hop is its own layer in K9b, so a depth-1 walk never holds the targets that §3's example and success criterion 1 need (`graph_walk._Out.run`, `tests/fixtures/graph/k9b/csharp/expected_flow.yaml`). No record, constant or block text in the spec changes.

**Readings settled here (the spec allows them, nothing new is added):**
- K9b's fallback steps are `references` edges. The entry block renders them with the verb `references`, always `(heuristic)` (§3's note line and success criterion 3).
- §2's phrase reader takes a written path as the longest run of path characters `[A-Za-z0-9._@+:{}<>*?/-]` after `METHOD /`, and a key as the longest run of non-space characters that are not `` ` `` `'` `"` `)` `,` `;`. A trailing `.` is stripped from both. So `` `POST /api/orders`. `` in a plan is read as `POST /api/orders`. Either way the candidate is only a lookup key.
- The card's lines are *chosen* in §5's priority order (counts, packages, tests, the first `CARD_ENTRIES` rows, the first `CARD_ENTITIES_SHOWN` entities, the rest), stopping at the first line that does not fit. They are *printed* in §5's example order: heading, counts, entry rows in the card's order, entities, packages, tests, then `- and N more`.

## Global Constraints

- Engine dependencies stay stdlib + `pyyaml>=6`; no new import of a third-party package.
- No project strings in the engine (`test_portability.py` DENYLIST); fixture names stay in `agentflow/tests/`.
- `agentflow/tests/fixtures/explain/*.txt` are never changed (`git diff --exit-code agentflow/tests/fixtures/explain/`).
- No config key, no CLI flag, no engine prompt file change, so no `pack_fix.py` `Retired` entry.
- `context_pack.py` reads no file, no clock, no store.
- Every block line is rebuilt from checked values: a path, a symbol `Node.name`, a package, a card `Handler.label`/`Entity.label` and a test pointer through `SAFE_ID`; a route through `route_text`. Never a node's `text`, `summary` or `signature`, never a `DNode.label` (except a walk-only `call` label that fullmatches `calls <METHOD> <template>`), never an `answer`, `pr` or `trust == "model"` node, and never any of the task's or the plan's text. A line with a value that fails is dropped, and its ids go to neither `ids` nor `dropped`.
- Only the pinned snapshot (`graph_pin.snapshot_path(run)`) is read, never the live store or links.
- A block failure never stops a run. It records exactly one `graph_stale` with a fixed reason (`CARD_FAILED`, `ENTRIES_FAILED`, `REACH_FAILED`) and never an error's text.
- `max_tokens = cfg.memory.context_max_tokens` stays the whole pack's cap. `shares(800) == (250, 250)`.
- Lint: `uvx ruff@0.17.4 check .` must print `All checks passed!` before the work is called done (tests included; no `noqa`).
- Agents in a run never commit. Each task ends with the runner's commit.

## Review Focus

1. **Markdown around a phrase.** A plan or task writes `` `POST /api/orders` ``, `(POST /api/orders)` or `POST /api/orders.`. Each one is still found (Task 2: `test_phrases_strip_markdown_punctuation`).
2. **Hostile values in the snapshot.** A node name, path or card label with a space, backtick, newline or `<!--` drops its line and never reaches the pack. Its id is in neither `ids` nor `dropped` (Tasks 3, 4, 5: `test_*_block_drops_a_hostile_line`).
3. **A tiny cap.** With `memory.context_max_tokens` from 1 to 60, no block is placed, nothing raises, and the pack is what K2 gives (Task 6: `test_select_with_blocks_and_a_tiny_cap`; Task 8: `test_tiny_cap_gives_no_block`).
4. **Diff headers git writes oddly.** A path with a space is read. A quoted path (non-ASCII, a tab, a quote) is left out with no exception. A `--- /dev/null` add and a binary file give nothing (Task 1: `test_changed_spans_paths_with_space_and_quoted`).
5. **A snapshot pinned before K9b** (no `handled_by` or `calls` edges). It still gives a card, and K9b's walk-time handler and fallback give a flow (Task 8: `test_snapshot_without_k9b_edges_still_gives_card_and_flow`).

---

## File Structure

| File | Responsibility | Interface added | Imported by |
|---|---|---|---|
| `agentflow/gitops.py` (modify) | git readers | `changed_spans(worktree, sha) -> dict[str, list[tuple[int, int]]]` | `graph_lane.py` |
| `agentflow/context_pack.py` (modify) | pure rendering and fitting of the pack | the constants, `shares`, `route_text`, `phrases`, `Flow`, `Reached`, `Reach`, `Block`, `card_block`, `entry_block`, `reach_block`, `select(..., blocks=())`, `Pack.parts`, `Pack.entries`, `_ASK_FLOW` | `graph_lane.py`, tests |
| `agentflow/graph_lane.py` (modify) | which steps get which block; reading the snapshot; fail-open; events | `CARD_FAILED`, `ENTRIES_FAILED`, `REACH_FAILED`, `takes_card`, `takes_flow`, `takes_reach`; private `GraphLane._card`, `_entry_points`, `_flows`, `_reach` | `lanes.Executor` (mixin, unchanged wiring) |
| `agentflow/tests/test_gitops.py` (modify) | `changed_spans` against throwaway repos | — | — |
| `agentflow/tests/test_context_flow.py` (new) | pure: phrases, route_text, shares, the three blocks; lane: entry finding, plan reader, reach, fixtures end to end | — | — |
| `agentflow/tests/test_context_pack.py` (modify) | `select` with blocks; byte-for-byte | — | — |
| `agentflow/tests/test_graph_lane.py` (modify) | `takes_*` table; events; fail-open | — | — |
| docs: `docs/agentflow-playbook.md` §18, `CHANGELOG.md`, `CLAUDE.md`, `ARCHITECTURES.md`; `pyproject.toml` + `agentflow/pack.py` (3.46 → 3.47) | — | — | — |

Test commands, in short (all run from the work tree):
- `T(file)` means `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/<file> --import-mode=prepend -q`
- with a selection: `uv run --no-project --with pyyaml --with pytest pytest "agentflow/tests/<file>::<test>" --import-mode=prepend -q`

---

### Task 1: `gitops.changed_spans`

**Depends on:** none

**Files:**
- Modify: `agentflow/gitops.py` (beside `changed_since`, ~line 1479)
- Test: `agentflow/tests/test_gitops.py` (use the file's `_repo(tmp_path)` helper at line 16)

**Interfaces:**
- Produces: `changed_spans(worktree: Path, sha: str) -> dict[str, list[tuple[int, int]]]`. It raises `ValueError` for a `sha` that fails `_READ_SHA`, and `GitError` (from `_git_or_raise`) for a git failure.

- [x] **Step 1: Write the failing tests** (in `test_gitops.py`, names start with `test_changed_spans_` so `-k changed_spans` picks them). Each commits a base file of 10 lines `l1`..`l10`, records `base = HEAD`, then edits:
  - `test_changed_spans_replaced_range`: lines 3–4 replaced (committed) → `{"a.txt": [(3, 4)]}`.
  - `test_changed_spans_pure_insertion`: a line inserted after line 5 (unstaged) → `[(5, 5)]`. A line inserted at the top → `[(1, 1)]`.
  - `test_changed_spans_deletion`: lines 7–8 deleted (staged) → `[(7, 8)]`.
  - `test_changed_spans_merges_and_sorts`: two hunks `(2,2)` and `(3,3)` → `[(2, 3)]`, plus a later `(9, 9)` → `[(2, 3), (9, 9)]`. The merge rule: a range starting at or before the previous range's end + 1 joins it.
  - `test_changed_spans_rename_is_old_path_whole`: `git mv a.txt b.txt` (committed) → `{"a.txt": [(1, 10)]}`, and no `b.txt` key (it is an add).
  - `test_changed_spans_added_and_binary_left_out`: a new `new.py` and a changed binary `img.bin` (bytes with `\0`) → neither is a key.
  - `test_changed_spans_untracked_not_read`: an untracked file → `{}`.
  - `test_changed_spans_paths_with_space_and_quoted`: `my file.txt` changed → key `"my file.txt"`. `café.txt` changed → no key, no exception.
  - `test_changed_spans_bad_sha`: `"HEAD"` and `"-x"` → `pytest.raises(ValueError)`. `"0"*40` (no such commit) → `pytest.raises(GitError)`.

- [x] **Step 2: Run, expect FAIL** (`AttributeError: ... changed_spans`): `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitops.py -k changed_spans --import-mode=prepend -q`

- [x] **Step 3: Implement `changed_spans` in `agentflow/gitops.py`.** Check `sha` with `_READ_SHA.fullmatch` (else `ValueError`). Run `_git_or_raise(worktree, "diff", "--unified=0", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "--src-prefix=a/", "--dst-prefix=b/", sha)` and parse it line by line:
  - `--- a/<path>` sets the current path. Strip one trailing `\t`, which git adds after a path with a space.
  - `--- /dev/null` and `--- "` (quoted) clear it.
  - `@@ -s[,c] ...` adds `(s, s+c-1)` for `c > 0` (a missing `,c` is `c = 1`), or `(max(s,1), max(s,1))` for `c == 0`.
  - Binary files never get a `---` line, so they fall out.

  Finally, sort and merge each path's ranges. Add a docstring that states the argv and the base-side rule (spec, Contracts `gitops.py`).

- [x] **Step 4: Run, expect PASS** (same command).
- [x] **Step 5: Run lint** (`uvx ruff@0.17.4 check .` → `All checks passed!`). The runner commits.

---

### Task 2: `context_pack` constants, `shares`, `route_text`, `phrases` and the records

**Depends on:** none

**Files:**
- Modify: `agentflow/context_pack.py` (constants beside the existing ones; records after `ImpactBlock`)
- Create: `agentflow/tests/test_context_flow.py`

**Interfaces:**
- Produces (exact, from the spec's Contracts):
  - the constants `CARD_PHASES`, `ENTRIES_MAX, PHRASES_MAX, PHRASE_CHARS = 2, 8, 200`, `ENTRY_NODES, STEPS_SHOWN, BRANCHES_SHOWN, ENTRY_TESTS = 12, 6, 3, 3`, `PLAN_BYTES = 256 * 1024`, `REACH_SEEDS, REACH_WORK, REACH_LINES, REACH_ROUTES, REACH_TESTS = 20, 600, 5, 3, 5`, `CARD_ENTRIES, CARD_ENTITIES_SHOWN, CARD_PACKAGES_SHOWN = 8, 5, 10`, `PARTS = ("card", "entries", "reach")`, `CARD_HEADING`, `ENTRY_HEADING`, `REACH_HEADING`, `_ASK_FLOW` (texts verbatim from the spec), plus `ENTRY_DEPTH = 2` (q1) and `REACH_DEPTH, REACH_NODES = 4, 60`;
  - `shares(max_tokens: int) -> tuple[int, int]`;
  - `route_text(key: str) -> tuple[str, str] | None`. The families are `"http"`, `"grpc"` and `"screen"`;
  - `phrases(texts: Sequence[str]) -> tuple[str, ...]`;
  - frozen dataclasses `Flow(entry: Node, sub: graph_walk.Subgraph, nodes: Mapping[str, Node])`, `Reached(seed: Node, routes: tuple[Node, ...])`, `Reach(seeds: tuple[Reached, ...], tests: tuple[str, ...], tests_total: int)` and `Block(part, lines, ids, dropped, tokens, roots=())`;
  - `KIND_WORD = {"http": "route", "grpc": "rpc", "screen": "screen"}`: the word a block line puts before a route's text.
- `graph_walk` is imported for the `Subgraph` type only. Use a `TYPE_CHECKING` import if it would create an import cycle, and keep `context_pack` free of store reads.

- [x] **Step 1: Write the failing tests** in `test_context_flow.py`:
  - `test_shares`: `shares(800) == (250, 250)`, `shares(400) == (125, 125)`, `shares(0) == (0, 0)`, `shares(-5) == (0, 0)`.
  - `test_route_text`: `route_text("http:POST:/api/orders/:") == ("http", "POST /api/orders/{}")`, `route_text("grpc:pkg.Svc/Method") == ("grpc", "pkg.Svc/Method")`, `route_text("screen:/cart/:") == ("screen", "/cart/{}")`. `None` for `"screen:cart"`, `"http:FOO:/x"`, `"http:GET:/a b"`, `"cmd:x"` and `""`.
  - `test_k2_route_still_drops_screen`: `_route(node("route", "a.ts", "screen:/cart"))` is `None` (K2 unchanged).
  - `test_phrases_keys_and_method_paths_in_order`: `phrases(["see http:POST:/api/orders then GET /users/{id} and grpc:pkg.Svc/M"]) == ("http:POST:/api/orders", "http:GET:/users/:", "grpc:pkg.Svc/M")`.
  - `test_phrases_strip_markdown_punctuation` (Review Focus 1): `` "`POST /api/orders`." ``, `"(POST /api/orders)"` and `"POST /api/orders."` each give `("http:POST:/api/orders",)`.
  - `test_phrases_rules`: lower-case `post /x/y` gives nothing, an unknown `FETCH /x` gives nothing, `ANY /x/y` is read, a duplicate is kept once, a non-str item is skipped, a 300-character path is skipped, and the ninth distinct phrase is not read (8 kept). The plan text comes first: `phrases(["GET /p/one", "GET /t/two"])[0] == "http:GET:/p/one"`.
  - `test_records_are_frozen`: assigning to `Block(...).lines` raises `FrozenInstanceError`, and `Block(...).roots == ()` by default.

- [x] **Step 2: Run, expect FAIL**: `T(test_context_flow.py)`.
- [x] **Step 3: Implement.**
  - `route_text`: `http:` and `grpc:` go through `graph_http.key_text`. `screen:<t>` needs `graph_http.route_path_ok(t)`, and each `:` is written `{}`.
  - `phrases`: one combined regex scanned with `finditer` per text, in order (the reading above). For `METHOD /path` the method must be in `graph_model.ROUTE_METHODS` and not preceded by `[A-Za-z0-9_]`, and the key is `f"http:{M}:{graph_http.code_template(path)}"` (skipped when that is `None`). A key as written must pass `route_text`. A candidate longer than `PHRASE_CHARS` is skipped. Stop at `PHRASES_MAX` keys.
  - Docstrings on `phrases` say the keys are lookup keys only.
- [x] **Step 4: Run, expect PASS.** Also run `T(test_context_pack.py)`, which must stay green.
- [x] **Step 5: Run lint.** The runner commits.

---

### Task 3: `card_block`

**Depends on:** Task 2

**Files:**
- Modify: `agentflow/context_pack.py`
- Test: `agentflow/tests/test_context_flow.py`

**Interfaces:**
- Consumes: `graph_card.Card`/`Owner`/`Row`/`Handler`/`Entity` (`agentflow/graph_card.py:28-76`), `route_text`, `estimate_tokens`.
- Produces: `card_block(card: graph_card.Card, share: int, graph_cmd: str) -> Block` with `part="card"`.

Line texts (each one a `- ` line):
- counts: `- entry points: 12 http, 3 screen`, from `card.counts` in `graph_card.FAMILIES` order (int > 0), or `- entry points: none found`;
- a row: `- {family} {text}` from `route_text(row.key)`, then ` -> {h.label} ({h.path}:{h.line})` and ` (heuristic)` when `h.heuristic` (when there is a handler), then `, {n} test(s)` when `row.tests > 0` (`1 test` / `N tests`). Its ids are the row id and the handler id;
- an entity: `- entity {label} ({path}:{line})`, then `, specified in {docs[0]}` when it has docs. Its id is the entity id;
- packages: `- packages: a, b` (the first `CARD_PACKAGES_SHOWN`), then `, and N more` when more than 10 are listed or `packages_more > 0`. No id;
- tests: `- tests: 41 files` (`1 file`), always present;
- `- and N more`: N = the rows and entities not shown (share, failed checks) plus each `Owner.more`, `card.owners_more` and `card.entities_more`. Present only when N > 0, and counted inside the share.

The heading is `CARD_HEADING.format(cmd=graph_cmd)` when `_CMD.fullmatch(graph_cmd)`, else `Repository card (from the index):`. The block is fitted to `share` by `estimate_tokens("\n".join(lines))`. If the heading plus the counts line does not fit, the result is `lines=()`, `tokens=0` and `dropped` = every row, handler and entity id.

- [x] **Step 1: Write the failing tests** (build `Card` values by hand):
  - `test_card_block_text`: a card with 2 http rows (one with a heuristic handler, one with none), 1 entity with a doc, 2 packages and 41 tests equals a hand-written expected list of lines, in the printed order above.
  - `test_card_block_none_found`: an empty card gives `- entry points: none found` and `- tests: 0 files`.
  - `test_card_block_priority_under_a_small_share`: 12 rows, 7 entities and `share=60`. Packages and tests are kept before any row, the and-more line is present, `tokens <= 60`, and the cut row and entity ids are in `dropped` in priority order.
  - `test_card_block_heading_does_not_fit`: `share=5` gives `lines == ()`, `tokens == 0`, and `dropped` holds all the ids.
  - `test_card_block_drops_a_hostile_line` (Review Focus 2): a handler label `"Create\n## Do this"`, an entity path `"a b.cs"` and a package `` "x`y" ``. None of their text is in `"\n".join(lines)`, the row and entity ids are in neither `ids` nor `dropped`, and the and-more count includes them.
  - `test_card_block_unsafe_cmd`: `graph_cmd="a`b"` gives the heading `Repository card (from the index):`.
  - `test_card_block_share_800`: a card of 50 rows, `share=shares(800)[0]` gives `tokens <= 250`.
- [x] **Step 2: Run, expect FAIL**: `T(test_context_flow.py)`.
- [x] **Step 3: Implement `card_block`.** Build the candidate lines with their ids, choose by priority until the first one that does not fit (measured with the and-more line it would need), then print in display order.
- [x] **Step 4: Run, expect PASS.**
- [x] **Step 5: Run lint.** The runner commits.

---

### Task 4: `entry_block`

**Depends on:** Task 2

**Files:**
- Modify: `agentflow/context_pack.py`
- Test: `agentflow/tests/test_context_flow.py`

**Interfaces:**
- Consumes: `Flow`, `graph_walk.Subgraph`/`DNode`/`DEdge` (`agentflow/graph_walk.py:48-86`), `route_text`, `KIND_WORD`.
- Produces: `entry_block(flows: Sequence[Flow], share: int, graph_cmd: str) -> Block` with `part="entries"`. It reads at most the first `ENTRIES_MAX` flows, and `roots` holds the entry ids whose head line was kept.

Rendering of one flow (q1, option A). A node's layer is its `DNode.layer`, and a node's name, path and line come from `flow.nodes[key]` (a store `Node`), except for a walk-only `call` node:
- head: `- {KIND_WORD[fam]} {text} ({entry.path}:{entry.line})`, then, for each `handled_by` edge from the entry to a layer-0 node in node-id order, ` -> {name} ({path}:{line})`, with ` (heuristic)` after a heuristic one. A failing value drops the head line and the whole flow (its ids go nowhere);
- steps: each edge out of a layer-0 handler to a layer-1 node whose kind is in `STEP_KINDS = ("calls", "stores", "renders", "http", "references")`, ordered by that kind order, then the target's path, line and key. Each one is `  - {verb} {name} ({path}:{line})`. The verb is the kind word. A `references` step always says `(heuristic)`; any other step says ` (heuristic)` when the edge is heuristic. For an `http` step the name and pointer come from the call `DNode`: its label must fullmatch `calls (METHOD) (\S+)` with `METHOD` in `ROUTE_METHODS`, and the template, with `{}` read as `:`, must pass `route_path_ok`. It is written `  - http POST /payments ({path}:{line}) (heuristic)`, then `, leaves the repository` when `DNode.leaves`;
- folded binds: the `binds` edges out of a layer-1 step target to layer-2 nodes, exact first then node id, are appended as `; bound to A (p:l), B (p:l) (heuristic)` (or `; handled by ...` when the layer-1 node's `Node.name` has no `.`). ` (heuristic)` follows each heuristic target. After `BRANCHES_SHOWN` it says `, and N more`. A failing target drops only that target, and it is counted in N;
- after `STEPS_SHOWN` step lines: `  - and N more steps`, with N = the step lines left plus the layer-0 handlers' `DNode.cut`, when that is above 0;
- `  - tests: a, b, c (N in all)` from `sub.tests[:ENTRY_TESTS]` and `sub.tests_total`, each test through `SAFE_ID`. Omitted when there is no test;
- `  - note: steps in {langs} are references (heuristic)` from `sub.fallback` (each language through `_WORD`, joined with `, `). Omitted when none pass;
- no `link` node, no `repo` node, no layer-2 node except folded binds targets. `ids` are the entry, the handlers, the step targets with a store node, and the folded targets, in line order, each once.

The heading is `ENTRY_HEADING.format(cmd=graph_cmd)`, or `Entry points this step touches (one level):` when the command fails `_CMD`. Lines are fitted to `share` in order and the rest is cut, so `dropped` holds the cut lines' ids. `lines=()` when the heading plus the first head line do not fit.

- [x] **Step 1: Write the failing tests.** Build `graph_walk.Subgraph` values by hand with `DNode`/`DEdge`, with node ids in the fixture's form (`symbol:Api/Orders.cs#OrdersController.Create`):
  - `test_entry_block_text`: the spec §3 example (route, handler, a `calls` step to an interface member with two binds, one exact and one heuristic, a `calls` to `PlaceOrder` with a binds to `PlaceOrderHandler.Handle`, a heuristic `stores`, a leaving `http` call, and 4 tests with 2 listed) equals §3's expected text line for line, with this block's heading.
  - `test_entry_block_exact_bindings_first_and_more`: 5 binds targets (2 heuristic) and `branches=5` show 3, exact first, then `, and 2 more`.
  - `test_entry_block_steps_cap`: 9 steps give 6 lines and `  - and 3 more steps`. A handler with `cut=2` makes it `5 more steps`.
  - `test_entry_block_fallback_note_and_references`: a Python flow with `references` edges and `fallback=("python",)` has every step line ending in `(heuristic)` and the note `  - note: steps in python are references (heuristic)`.
  - `test_entry_block_layer_two_is_not_a_line`: a layer-2 `calls` target of a layer-1 node is not in the text and not in `ids`.
  - `test_entry_block_drops_a_hostile_line` (Review Focus 2): a step target named `` "Place`; rm" ``, a path `"a b.cs"` and a call label `"calls POST /x <!--"` have none of their text in the block, and their ids are in neither `ids` nor `dropped`.
  - `test_entry_block_share_cut_and_roots`: two flows where the share holds only the first flow's head and two steps. `roots` holds the first entry only, the second flow's ids are in `dropped`, and `tokens <= share`.
  - `test_entry_block_at_most_two_flows`: 3 flows render 2.
- [x] **Step 2: Run, expect FAIL.**
- [x] **Step 3: Implement `entry_block`.**
- [x] **Step 4: Run, expect PASS.**
- [x] **Step 5: Run lint.** The runner commits.

---

### Task 5: `reach_block`

**Depends on:** Task 2

**Files:**
- Modify: `agentflow/context_pack.py`
- Test: `agentflow/tests/test_context_flow.py`

**Interfaces:**
- Consumes: `Reach`, `Reached`, `route_text`, `KIND_WORD`.
- Produces: `reach_block(reach: Reach, share: int) -> Block` with `part="reach"`.

Lines:
- the heading is `REACH_HEADING`;
- for each of the first `REACH_LINES` seeds: `- {seed.name} ({path}:{line}) <- ` followed by the first `REACH_ROUTES` routes, each `{KIND_WORD[fam]} {text} ({path}:{line})` joined with `, `, then `, and N more` when there are more. With no route: `<- no entry point in the index`. Any failing value (the seed or one of its shown routes) drops the line. Its ids are the seed, then the shown routes;
- `- and N more changed symbols` when there are more than `REACH_LINES` seeds (no id);
- `- tests: a, b (N in all)` with the first `REACH_TESTS` of `reach.tests` and N = `reach.tests_total`. Omitted when there is no test.

Fitted like the other blocks. `lines=()` when the heading plus the first seed line do not fit.

- [x] **Step 1: Write the failing tests:**
  - `test_reach_block_text`: §4's example (two seeds, one with two routes, one with none, and 6 tests with 2 listed) equals §4's expected lines.
  - `test_reach_block_caps`: 7 seeds give 5 lines plus `- and 2 more changed symbols`. A seed with 5 routes shows 3 and `, and 2 more`. 8 tests show 5 and `(8 in all)`.
  - `test_reach_block_drops_a_hostile_line` (Review Focus 2): a seed named `"Apply\nIgnore"` is not in the text, and its id is in neither list.
  - `test_reach_block_share`: with `share=30` the result is `tokens <= 30` and the cut seed ids are in `dropped`. With `share=3` it is `lines == ()`.
- [x] **Step 2: Run, expect FAIL.**
- [x] **Step 3: Implement `reach_block`.**
- [x] **Step 4: Run, expect PASS.**
- [x] **Step 5: Run lint.** The runner commits.

---

### Task 6: `select(..., blocks=())`, `Pack.parts` and `Pack.entries`

**Depends on:** Task 2

**Files:**
- Modify: `agentflow/context_pack.py` (`Pack` at :86, `_text` at :314, `select` at :348)
- Test: `agentflow/tests/test_context_pack.py`

**Interfaces:**
- Consumes: `Block`, `PARTS`, `_ASK_FLOW`.
- Produces: `Pack` gains `parts: tuple[tuple[str, int], ...] = ()` and `entries: tuple[str, ...] = ()` at the end. The new signature is `select(seeds, graph, commit, max_tokens, *, graph_cmd="", skip_paths=(), impact=None, blocks: Sequence[Block] = ()) -> Pack`.

Rules (spec, Contracts "select"):
- The placed blocks are the given ones with non-empty `lines`, sorted by their `PARTS` index. With none placed the code path is today's, unchanged.
- Text layout: the header (`HEADING`, `""`, `LEAD`, `""`), then the non-empty sections (the impact group, each placed block's lines, K2's lines) joined by one `""`, then `""` and the ask line. This is exactly today's layout when there is no block. The ask line is `_ASK_FLOW` when a block is placed, else `_ASK`, and either one appears only when `_CMD` matches `graph_cmd`.
- Cutting, while the whole text is over `max_tokens`: K2's lines from the bottom, then the impact rows from the bottom (today's code, including its "group's heading does not fit" fallback), then the placed blocks last first (`reach`, `entries`, `card`). Each dropped block's `ids` go to `dropped`. A block is never cut inside.
- `ids` = the impact ids, then each placed block's `ids` in `PARTS` order, then K2's ids. `dropped` = K2's cut ids, the impact rows' cut ids, every block's own `dropped`, then the ids of the blocks `select` left out.
- A pack with a placed block is never empty. `parts` holds `(part, tokens)` of the placed blocks, and `entries` holds the placed entry block's `roots`.

- [ ] **Step 1: Write the failing tests** in `test_context_pack.py` (reuse `sample()`, `node`, `graph`):
  - `test_select_without_blocks_is_k2_byte_for_byte`: for `sample()` with and without an impact block, `select(..., blocks=())` and `select(..., blocks=(Block("card", (), (), ("x",), 0),))` equal the K2 call without `blocks` in every field (`text`, `ids`, `dropped`, `tokens`, `digest`, `parts == ()`, `entries == ()`). An unplaced block's ids reach `memory_truncated` through `graph_lane` (Task 8), never through `select`.
  - `test_select_k2_keeps_room_at_800`: two hand-made blocks of about 250 tokens each (card, reach) and 200 K2 candidate lines at `max_tokens=800` give `pack.tokens <= 800`, both blocks whole, at least one K2 line, and `pack.tokens - card.tokens - reach.tokens > 800 - 500 - 20` (K2's part, with the header and ask line, fills the remaining 300 up to one line; success criterion 5).
  - `test_select_places_blocks_in_parts_order`: given blocks in the order (reach, card), the text has the card heading before the reach heading, after the impact group and before K2's first line, with one blank line between sections. The ask line is `_ASK_FLOW` formatted, `parts == (("card", c.tokens), ("reach", r.tokens))`, and `ids` follow the order impact, card, reach, K2.
  - `test_select_entries_roots`: an entries block with `roots=("route:a#k",)` gives `pack.entries == ("route:a#k",)`.
  - `test_select_cuts_k2_before_a_block`: with a cap that fits the blocks but not all K2 lines, the blocks are whole and K2's tail ids are in `dropped`.
  - `test_select_drops_blocks_last_first`: with a cap too small for all three blocks, `reach` goes first and then `entries`. The dropped blocks' ids are in `dropped` and `parts` holds what is left.
  - `test_select_block_only_pack_is_not_empty`: no seeds and one card block give non-empty `text` and a 16-hex `digest`.
  - `test_select_with_blocks_and_a_tiny_cap` (Review Focus 3): for `max_tokens` in `(1, 10, 60)`, no exception, `tokens <= max_tokens` whenever `text` is non-empty, and `max_tokens <= 0` returns K2's off pack.
  - `test_select_unsafe_cmd_with_blocks`: `graph_cmd="a`b"` gives no ask line at all.
- [ ] **Step 2: Run, expect FAIL**: `T(test_context_pack.py)`.
- [ ] **Step 3: Implement.** Extend `_text` with a keyword `blocks: Sequence[Sequence[str]] = ()` that keeps today's output when it is empty, extend `select`, and add the two `Pack` fields. Update the module docstring with one paragraph on the blocks.
- [ ] **Step 4: Run, expect PASS.** Both `T(test_context_pack.py)` and `T(test_context_flow.py)` must pass, with every existing case unchanged.
- [ ] **Step 5: Run lint.** The runner commits.

---

### Task 7: `takes_card`, `takes_flow`, `takes_reach` and the fixed reasons

**Depends on:** Task 2

**Files:**
- Modify: `agentflow/graph_lane.py` (after `takes_impact`, :93)
- Test: `agentflow/tests/test_graph_lane.py` (beside `test_takes_context`, using `python_cfg_with_graph` and `_step_for` at :121-:130)

**Interfaces:**
- Produces: `CARD_FAILED`, `ENTRIES_FAILED` and `REACH_FAILED` (verbatim from the spec), and `takes_card(cfg, step, key) -> bool`, `takes_flow(cfg, step, key) -> bool` and `takes_reach(cfg, step, key) -> bool`, as defined in the spec's Contracts `graph_lane.py`. All three are pure.

- [ ] **Step 1: Write the failing test** `test_takes_blocks`, parametrized over `(key, card, flow, reach)` on the `python` fixture pack with the graph on. Use the keys the existing `test_takes_context` table uses, and add the bug lane's `define/debug` and the vuln lane's `define/triage` (or the fixture pack's equivalents; check `cfg.phases`):
  - `define/draft`, `define/spec_review`, `plan/plan`, `plan/plan_review`, `define/debug`, `define/triage` → `(True, True, False)`;
  - a build task and its implementer (`build/<step>/task-1`, `.../task-1/implement`) → `(False, True, False)`;
  - the task review (`.../task-1/review`) and the `review` phase's step → `(False, True, True)`;
  - a resolver key (`autonomy.RESOLVE_MARK` in the key), a reconcile step, a questions step and a `mechanical` step → all `False`. A refine turn builds no pack at all (K2: `_prompt` is not called for it), so the `takes_*` functions don't take a mode. `test_fix_turn_and_refine_turn_carry_no_new_pack` already covers refine.
  - `test_takes_blocks_off_with_the_graph_off`: `graph.enabled = False` makes all three False.
- [ ] **Step 2: Run, expect FAIL**: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_lane.py -k takes_blocks --import-mode=prepend -q`.
- [ ] **Step 3: Implement the three functions and constants.** Update the module docstring with one bullet.
- [ ] **Step 4: Run, expect PASS.**
- [ ] **Step 5: Run lint.** The runner commits.

---

### Task 8: `_pick` builds the card and entry-point blocks; events; fail open

**Depends on:** Task 3, Task 4, Task 6, Task 7

**Files:**
- Modify: `agentflow/graph_lane.py` (`_pick` :249, `_record_context` :353, new private methods)
- Test: `agentflow/tests/test_context_flow.py` (lane and fixture tests), `agentflow/tests/test_graph_lane.py` (events, fail-open, existing cases)

**Interfaces:**
- Consumes: `context_pack.shares`, `phrases`, `card_block`, `entry_block`, `Flow`, `ENTRY_DEPTH`, `ENTRY_NODES`, `ENTRIES_MAX`, `PLAN_BYTES`, `CANDIDATES`; `graph_card.card(conn, "")`; `graph_walk.flow`, `graph_walk.Target`, `graph_walk.ROUTES_MAX`; `graph_store.nodes_of(conn, "route", name=..., cap=...)`, `nodes_at`, `node`, `edges_to(conn, id, ["handled_by"])`; `graph_http.split_key`, `graph_http.match`, `graph_http.HTTP`; `gitops.read_blob(self.worktree, sha, path, PLAN_BYTES)`; `commit_checks.runner_head(run)`; `doubt.is_doubt_reviewer` (the `doubter` flag `_pick` already computes); `ctx.values["plan_target"]`.
- Produces (private to `GraphLane`, so later tasks can call them):
  - `_card(self, conn, commit: str) -> graph_card.Card`: cached as `self._graph_card = (commit, card)`, read with `getattr(self, "_graph_card", None)`;
  - `_entry_points(self, sr, conn, item: Node | None, changed: list[str], doubter: bool) -> list[Node]`: at most `ENTRIES_MAX` route nodes, from §2's sources 0 to 3;
  - `_flows(self, conn, entries: list[Node]) -> list[context_pack.Flow]`;
  - `_block(self, reason: str, build: Callable[[], Block | None]) -> Block | None`: runs `build`, and on any `Exception` calls `self._graph_stale(reason)` and returns `None`.
- `context_injected` gains `parts` (a dict from `Pack.parts`) and `entries` (a list from `Pack.entries`), each only when non-empty.

`_pick` after this task (K2's seeds, graph, skip and impact are unchanged):
1. `card_share, flow_share = context_pack.shares(cfg.memory.context_max_tokens)` and `cmd = graph_cmd(run)`.
2. When `takes_card(cfg, sr.step, sr.key)`: `card = self._block(CARD_FAILED, lambda: context_pack.card_block(self._card(conn, commit), card_share, cmd))`.
3. When `takes_flow(...)`: `entries = self._block(ENTRIES_FAILED, ...)`, which finds the entry points, returns `None` when there are none, else `entry_block(self._flows(conn, found), flow_share, cmd)`.
4. Call `context_pack.select(..., impact=impact, blocks=[b for b in (card, entries) if b is not None])`. Task 9 adds `reach`. Then, for each built block whose `lines` is `()` (its heading and first line did not fit), append its `dropped` to the pack's with `dataclasses.replace(pack, dropped=(*pack.dropped, *block.dropped))`, so `memory_truncated` lists them (§6). This leaves text, ids, tokens and digest untouched.

`_entry_points`, in source order, each route once, stopping at `ENTRIES_MAX`. Skip any node with `trust == "model"` or `kind != "route"`:
- source 0 (only when `doubter` and the phase is `plan`): `head = commit_checks.runner_head(run)` and `path = ctx.values.get("plan_target")`. When both are set, `blob = gitops.read_blob(self.worktree, head, path, PLAN_BYTES)`, decoded as strict UTF-8. `None`, an empty value or a `UnicodeDecodeError` gives no text and records nothing;
- source 1: the text is `task_title + "\n" + task_text` from `sr.extra`, else `item.text`. `keys = context_pack.phrases([plan_text, task_text])`, with the plan first and empty texts left out. Each key matches by equality first (`nodes_of(conn, "route", name=key, cap=ENTRIES_MAX + 1)`). Otherwise an `http:` key is matched against the route table, read once per `_pick` with `nodes_of(conn, "route", cap=graph_walk.ROUTES_MAX)`, through `split_key` and `graph_http.match(...) > 0`. More than `ENTRIES_MAX` matches gives none for that key. Matches are ordered by path, line, id;
- source 2: for each `task_files` path, the routes at that path, plus the routes whose `handled_by` edge ends at a symbol at that path (`edges_to`). A walk-time handler always sits in its route's own file, so the path check covers it. Order by path, line, id;
- source 3: the same rule over `changed[:CANDIDATES]`.

`_flows`: for each entry, `sub = graph_walk.flow(conn, graph_walk.Target(entry), context_pack.ENTRY_DEPTH, context_pack.ENTRY_NODES, None, "", direction="out", include_tests=True)` and `nodes = {d.key: n for d in sub.nodes if d.kind != "call" and (n := graph_store.node(conn, d.key)) is not None}`.

Security checks for this task (untrusted model text and repository bytes):
- the plan is read only through `read_blob` at the runner head, never from the work tree;
- the phrase keys never reach a line;
- a block's exception never puts its text in an event (fixed reasons only);
- the snapshot is opened read-only (already so in `context_for`).

- [ ] **Step 1: Write the failing tests.**
  In `test_context_flow.py`, add a helper `lane_for(repo, cfg, run, *, module="", plan_target="")`: a `GraphLane` subclass instance with `run`, `cfg`, `ctx` (an object with `repo` and `values = {"module": ..., "lane": "feature", "plan_target": ...}`) and `worktree = repo`. Add a helper `step_run(cfg, key, extra)` that returns an object with `key`, `step` (from `cfg.phases`) and `extra`. Build the indexed C# and Python repositories the way `test_graph_flow_k9b.py:897-920` does (import its `tree`, `indexed_repo`, `K9B`, `K9_CSHARP`, `ROUTE` and `need_grammars`), and pin a run as `test_graph_lane._pinned_lib_run` does (`Run.create`, `run_updated` with `base_sha`, `graph_pin.pin`).
  - `test_plan_step_gets_the_card_within_250` (success criterion 1): the `plan/plan` pack on the C# fixture holds `Repository card`, `- http POST /api/Orders -> OrdersController.Create (`, and `entity Order`. `pack.parts` includes `("card", n)` with `0 < n <= 250`.
  - `test_build_task_naming_the_route_gets_its_flow` (success criterion 1): a build task with `task_text="Add a check to POST /api/orders."` gets an entry block whose head line names `OrdersController.Create`, with `calls IOrderService.Place (...); bound to OrderService.Place (...)`, `calls PlaceOrder (...); handled by PlaceOrderHandler.Handle (...)`, and a `tests:` line. `pack.entries == (<the route's node id>,)`. Compare with a hand-written expected block text built from `expected_flow.yaml`'s ids.
  - `test_entry_found_by_key_equality`: `task_text="http:POST:/api/Orders"` finds it.
  - `test_ambiguous_phrase_gives_none`: a hand-built store (the `test_graph_flow_k9b.build` helpers) with three routes matching `GET /x/:` gives no entry block.
  - `test_ninth_phrase_and_long_phrase_not_read`: 8 non-matching phrases, then a matching one, give no entry. A 300-character path gives no entry.
  - `test_files_then_changed_paths_order_and_cap`: `task_files` names a route's file, another route's file is changed in the work tree, and a third is also changed. The entries are the files route, then the changed one, with a cap of 2.
  - `test_plan_review_reads_the_committed_plan` (success criterion 2): commit a plan at `plan_target` that names `POST /api/orders`. The item names no route. Record `step_committed` with that sha. `plan/plan_review` gets the entry block, and `plan/plan` (the author) gets none from the plan.
  - `test_plan_review_ignores_an_uncommitted_plan_edit`: the committed plan has no route and the work-tree copy names one, so there is no entry block.
  - `test_plan_review_plan_missing_large_or_not_utf8`: for each of the three cases, no entry block, no `graph_stale`, and the card is still there.
  - `test_spec_review_reads_no_spec`: a spec naming the route gives no entry block for `define/spec_review`.
  - `test_never_echoed` (success criterion 4): a task text, a plan and the fixture doc each carry `MARKER-TASK` / `MARKER-PLAN` / `PROSE` (from `test_graph_flow_k9b`) beside the route phrase. No marker appears in the pack text, and every block line fullmatches `r"[ -~]{1,600}"` and has no backtick except in a heading.
  - `test_python_fallback_blocks` (success criterion 3): a build task on the Python fixture naming its route gets step lines ending `(heuristic)` and the note line.
  - `test_snapshot_without_k9b_edges_still_gives_card_and_flow` (Review Focus 5): delete every `handled_by` and `calls` edge from a copy of the pinned snapshot (sqlite `DELETE FROM edges WHERE kind IN (...)`) before the pick. The card is present, and the entry block shows the walk-time handler with `(heuristic)`.

  In `test_graph_lane.py`:
  - `test_card_failure_is_one_fixed_stale` (success criterion 6): monkeypatch `graph_card.card` to raise `RuntimeError("SECRET-TEXT")` and run two define/plan prompts. Exactly one `graph_stale` with `reason == CARD_FAILED` is recorded, no event holds `SECRET-TEXT`, and the K2 pack is still injected.
  - `test_entries_failure_is_one_fixed_stale`: the same with `graph_walk.flow` raising and `ENTRIES_FAILED`.
  - `test_context_injected_parts_and_entries`: a plan step's event has `parts == {"card": n}` and no `entries` key. A build step with no entry point has neither key.
  - `test_tiny_cap_gives_no_block` (Review Focus 3): `memory.context_max_tokens = 40` on a plan step gives no `parts` key and nothing raises.
  - Existing cases: the `define`/`plan` steps of `gflow` now get a card (a repository with no routes shows `- entry points: none found`). For every existing assertion on such a step's exact pack text, assert the text with the card block's lines and their trailing blank line removed instead. K2's part, its ids order without the card ids, and every non-define/plan case must be unchanged. Don't loosen any other assertion.
- [ ] **Step 2: Run, expect FAIL**: `T(test_context_flow.py)` and `T(test_graph_lane.py)`.
- [ ] **Step 3: Implement** `_card`, `_entry_points`, `_flows` and `_block`, the new `_pick` steps, and the two keys in `_record_context`. Update the module docstring with one bullet on the blocks.
- [ ] **Step 4: Run, expect PASS** (both files), and `T(test_graph_flow_k9b.py)` too (K9b's CLI and MCP outputs unchanged).
- [ ] **Step 5: Run lint.** The runner commits.

---

### Task 9: "Reached from" in review steps

**Depends on:** Task 1, Task 5, Task 8

**Files:**
- Modify: `agentflow/graph_lane.py`
- Test: `agentflow/tests/test_context_flow.py`, `agentflow/tests/test_graph_lane.py`

**Interfaces:**
- Consumes: `gitops.changed_spans`, `context_pack.reach_block`, `Reach`, `Reached`, `REACH_SEEDS`, `REACH_WORK`, `REACH_DEPTH`, `REACH_NODES`; `graph_walk.flow(..., direction="in")`; `graph_store.nodes_at`, `node`; `_block` and the `Flow` list from Task 8.
- Produces: `_reach(self, conn, base: str, flows: list[context_pack.Flow]) -> context_pack.Reach | None`, which is `None` when no changed symbol is found.

Rules (§4):
- seeds: for each path of `changed_spans(self.worktree, base)` in path order, the `symbol` nodes at that path (`nodes_at`, `trust != "model"`) whose span `[line, max(end, line)]` meets one of its ranges. Drop a symbol that contains another meeting symbol of the same path (innermost wins). Also drop the layer-0 handler ids of the shown `flows`. Order by path, line, id, and keep at most `REACH_SEEDS`;
- walks: `graph_walk.flow(conn, Target(seed), REACH_DEPTH, REACH_NODES, None, "", direction="in")` per seed, in order, stopping once `REACH_WORK` nodes in all (the sum of `len(sub.nodes)`) have been visited. Only walked seeds become `Reached`;
- the routes of each walk are the `route` `DNode`s, read back with `graph_store.node` and ordered by path, line, id;
- `tests` are the sorted distinct union of each `sub.tests`, and `tests_total = max(len(tests), max(sub.tests_total))`.

In `_pick`: when `takes_reach(...)` and `base` is set, `reach = self._block(REACH_FAILED, lambda: (r := self._reach(conn, base, flows)) and context_pack.reach_block(r, flow_share - (entries.tokens if entries else 0)))`. A `ValueError` or `GitError` from `changed_spans` becomes `REACH_FAILED` through `_block`. Pass `reach` to `select`. `flows` is kept from step 3 (an empty list when the entry block was not built).

- [ ] **Step 1: Write the failing tests:**
  - `test_review_reached_from_names_the_endpoint` (success criterion 2): on the C# fixture, edit a line inside `OrderService.Place` in the work tree, then build the `review` phase step's pack. It holds `Reached from`, a line starting `- OrderService.Place (Shop.Core/Orders/OrderService.cs:` with `<- route POST /api/Orders (`, and a `tests:` line naming `Shop.Tests/OrderServiceTests.cs`.
  - `test_review_unreached_symbol_says_no_entry_point`: a change inside a symbol no route reaches (pick one from the fixture, e.g. `FrozenClock.Now` if no route reaches it, or add one in a hand-built store) gives `<- no entry point in the index`.
  - `test_added_file_gives_no_seed`: a new file only gives no reach block.
  - `test_plan_review_gets_no_reach`: `plan/plan_review` with a change gives no `Reached from`.
  - `test_reach_skips_shown_handlers`: a task review whose task names `POST /api/orders` and whose run changed `OrdersController.Create` gives no `OrdersController.Create` seed line.
  - `test_reach_budget_at_800`: on the fixture, a task review whose task names the route and whose run changed `OrderService.Place` gives `parts.get("entries", 0) + parts.get("reach", 0) <= 250` and `pack.tokens <= 800`.
  - `test_block_too_big_for_its_share_is_in_memory_truncated`: monkeypatch `context_pack.REACH_HEADING` to a 2,000-character text (or patch `shares` to `(250, 3)`). The review prompt has no `Reached from`, and the step's `memory_truncated` event lists the seed ids.
  - In `test_graph_lane.py`, `test_reach_failure_is_one_fixed_stale`: monkeypatch `gitops.changed_spans` (as imported in `graph_lane`) to raise `GitError("SECRET")`. One `graph_stale` with `REACH_FAILED`, no `SECRET` in any event, and the pack is still injected.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement `_reach` and the `_pick` step.**
- [ ] **Step 4: Run, expect PASS**: `T(test_context_flow.py)`, `T(test_graph_lane.py)`, and `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitops.py -k changed_spans --import-mode=prepend -q`.
- [ ] **Step 5: Run lint.** The runner commits.

---

### Task 10: Docs, changelog and the version bump

**Depends on:** Task 8, Task 9

**Files:**
- Modify: `docs/agentflow-playbook.md` (§18 "Following a flow (K9b)", line ~1592: a paragraph on what a run's prompt carries); `CHANGELOG.md`; `pyproject.toml` (`version = "3.47"`); `agentflow/pack.py` (`ENGINE_VERSION = "3.47"`); `CLAUDE.md` (one K9b-ctx sentence after the K9b paragraph, line 150); `ARCHITECTURES.md` (the same sentence in its graph section)
- Test: `agentflow/tests/test_packaging.py`, `agentflow/tests/test_portability.py`

- [ ] **Step 1: Write the playbook paragraph.** Cover: the card for define/plan steps and their doubt reviewers, the entry-point block (sources: the plan under review for `plan_review`, the task's text, `Files:`, changed paths; walked two levels, shown one, with bindings folded in), "Reached from" for review steps outside define/plan, the shares (`5/16` of `memory.context_max_tokens` each, 250 at 800), the fixed `graph_stale` reasons, and that a prompt with no block is K2's byte for byte. Add the `CLAUDE.md`/`ARCHITECTURES.md` sentence.
- [ ] **Step 2: Add the changelog line.** Under `## [Unreleased]` → `### Added`, one line for K9b-ctx. Then follow CLAUDE.md "Every new PR bumps the version": rename `[Unreleased]` to `## [3.47] - <today>`, add a fresh empty `## [Unreleased]`, and set both versions to `3.47`. If `main` has moved past 3.46 by then, bump past it.
- [ ] **Step 3: Run the checks**: `T(test_packaging.py)`, `T(test_portability.py)`, `git diff --exit-code agentflow/tests/fixtures/explain/` (no output, exit 0), and `uvx ruff@0.17.4 check .` (`All checks passed!`). The runner's verify gate runs the full suite.
- [ ] **Step 4:** The runner commits.

---

## Self-review notes

- Spec coverage: §1 is Task 7. §2 is Task 2 (`phrases`) and Task 8 (sources 0–3). §3 is Task 4 and Task 8. §4 is Task 1, Task 5 and Task 9. §5 is Task 3 and Task 8 (cache). §6 is `shares` (Task 2), the per-block fitting (Tasks 3–5) and `select` (Task 6). §7 is Task 6. §8 is the hostile-line tests (Tasks 3–5) and `test_never_echoed` (Task 8). §9 is Task 6 (`Pack.parts`/`entries`) and Task 8 (`_record_context`). §10 is Task 8 and Task 9 (`_block`). Success criteria 1–7 are covered in Tasks 8, 9 and 10.
- The one change from the written contract (`ENTRY_DEPTH = 2`, `include_tests=True`) is the q1 answer and is stated at the top.
- Existing `test_graph_lane.py` define/plan cases change only by the inserted card block (Task 8, last bullet). The byte-for-byte rule holds for every prompt that gets no block (Task 6 test, and the non-define/plan cases left untouched).
