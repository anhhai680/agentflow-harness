# graph_resolve.py: lift resolve's closures into a per-file edge builder — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn `graph_resolve.resolve` (522 lines, 26 closures) into setup + a language choice + a list of pass calls over a private per-file edge builder `_FileEdges`, with no behaviour change.

**Architecture:** `_FileEdges` holds the per-file state (`repo_id`, `path`, `own`, `coarse`, `me`, `nodes`, `edges`) and the five edge rules (`add`, `link`) plus the node-id helpers. Every closure and every inline edge loop of `resolve` becomes a private top-level pass `_<edges>_edges(b, ...)` taking the builder first and what it reads as explicit arguments. `resolve` binds passes with `functools.partial` and runs the three per-pass-`_Spent` lists through `_run_passes`.

**Tech Stack:** Python 3.12, stdlib only (`functools.partial`, `ast` in the test), pytest.

**Spec:** `docs/specs/agentflow-issue-209.md` (sections Design 1–4, Contracts C1–C5, Testing strategy, Boundaries).

## Global Constraints

- Pure refactor: for every input `resolve` returns the same nodes and edges, makes the same appends to `notes` and the same `_Lookups` use. The **sequence** of `add` calls and `nodes` writes per file stays the same (D6: first write wins).
- `resolve` keeps its signature and docstring; it contains no `def` and no `lambda` (D2) and is at most 120 lines, docstring included.
- Everything new is private (`_` prefix): `_FileEdges`, every pass, `_run_passes`, `_is_entity`, `_entity_targets` (D3).
- All code stays in `agentflow/graph_resolve.py`. Never move code to another file (#210/#211); never merge the duplicated `binds`/implementation passes (#212); never change the lookup budget or where `charged` is set (#213).
- Keep every closure's docstring and comments on its pass. Lambdas or `key=` functions inside a pass body stay (D2 is about `resolve`'s body only).
- Each `_Spent` catch stays at its current scope: inside `_keyed_call_edges`, `_table_edges`, `_razor_edges`; per pass through `_run_passes` for the namespace, Python and JS lists; nowhere else.
- Stdlib + `pyyaml` only. No `noqa`, `type: ignore`, `pragma: no cover`, project string, or assigned `lambda` (E731) — also in tests.
- Never edit an existing test or `agentflow/tests/fixtures/explain/*.txt`.
- `uvx ruff@0.17.4 check .` must print `All checks passed!` after every task.

## Review Focus

1. **A coarse file** (`coarse=True`): `keyed_calls`, `domain`, state `contains` and call `references` are skipped, `handled_by` drops `msg` routes, every edge is `heuristic`. `_handled_by_edges` must read `b.coarse` (today it reads the enclosing `coarse`). Covered by Task 1's rule-3 test plus the existing coarse tests in `test_graph_resolve*.py`.
2. **Pass order inside the lists**: swapping two passes changes which confidence wins on a shared `(src, dst, kind)`. Each task keeps the list order exactly as at `graph_resolve.py:2852-2854`, `:3007-3008`, `:3016-3017`; reviewers diff the order against those lines.
3. **A pass that runs out of budget mid-way** (`_Spent`): edges made so far stay and the next pass still runs. Task 1's `_run_passes` tests pin it.
4. **`handled_by` pick binding**: `partial(_handlers, path=path, own=own, flow=flow)` (and `flow=None` for other languages, `names=names` with `_script_handlers`) must leave `route` as the only positional argument. Task 3/Task 4 use the existing parameter names `path`, `own`, `flow`/`names` (`graph_resolve.py:2331`, `:2355`).
5. **Entity class cache**: `_entity_has_edges` makes one `classes = {path: mine}` per call and passes it to `_is_entity`/`_entity_targets`; a module-level or shared cache would leak between files. Task 3's direct test pins one call not seeing another's cache.

---

## File Structure

| File | Responsibility | Change |
|---|---|---|
| `agentflow/graph_resolve.py` | `_FileEdges` (after `_Lookups`, ~line 1360), `_run_passes`, `_is_entity`, `_entity_targets`, and every pass (all placed just above `resolve`, ~line 2510); `resolve` rewritten | Modify |
| `agentflow/tests/test_graph_file_edges.py` | the builder's five rules and helpers, `_run_passes`, per-closure "is lifted" checks, `resolve`'s AST shape | Create |
| `ARCHITECTURES.md:366` | one sentence in the `graph_resolve.py` row (D5) | Modify |
| `CHANGELOG.md`, `pyproject.toml:7`, `agentflow/pack.py:27` | changelog line, version 3.83 → 3.84 | Modify |

Only `resolve` (and the test file) imports the new names. No other module changes.

### Shared test helper (Task 1 creates it, later tasks extend it)

`agentflow/tests/test_graph_file_edges.py` defines

```python
LIFTED: dict[str, str] = {}  # closure name in resolve -> its top-level pass; each task adds its rows

@pytest.mark.parametrize("closure, lifted", sorted(LIFTED.items()))
def test_closure_is_lifted(closure, lifted): ...
```

which asserts, by `ast.parse(Path(graph_resolve.__file__).read_text())`, that no `FunctionDef` named `closure` is nested inside `resolve` and that `lifted` is a module-level `FunctionDef` (or `ClassDef` member for `add`/`link`/… — those rows map to `"_FileEdges.<member>"`, checked as a method of the class). A row is added in the task that lifts it, before the lift (the failing test).

---

### Task 1: The builder `_FileEdges` and `_run_passes`, used by `resolve`

**Depends on:** none

**Files:**
- Modify: `agentflow/graph_resolve.py` (new class after `_Lookups` at ~1320–1360; new `_run_passes` above `resolve`; `resolve` lines 2529–2589, 2689–2690)
- Create: `agentflow/tests/test_graph_file_edges.py`

**Interfaces:**
- Produces (C2): `_FileEdges(repo_id: str, path: str, own: Mapping[str, Def], coarse: bool, me: str, nodes: dict[str, Node])` — keeps the given `nodes` dict (no copy), `edges: dict[tuple[str, str, str], Edge] = {}`. Members: `add(src, dst, kind, confidence) -> None`, `link(src, kind, hits: Sequence[tuple[str, str]], confidence="exact") -> None`, `symbol(file, name) -> str`, `target(file) -> str`, `scope(ref: Ref) -> str`, `state(name) -> str`, `result() -> tuple[list[Node], list[Edge]]`.
- Produces (C4): `_run_passes(passes: Iterable[Callable[[], None]]) -> None`.

- [x] **Step 1: Write the failing tests** in `agentflow/tests/test_graph_file_edges.py` (import `_FileEdges`, `_run_passes`, `_Spent`, `_kind_of`, `MAX_SAME_NAME`, `resolve` from `agentflow.graph_resolve`; `Def`, `Ref`, `Node`, `Edge`, `node_id` from `agentflow.graph_model`). A fixture builder `_b(coarse=False)` returns `_FileEdges("r", "a.py", {"f": Def("f", "function", 1, 2, "", "", True)}, coarse, "r:file:a.py#", {})` (use `node_id("r", _kind_of("a.py"), "a.py")` for `me`).
  - `test_add_keeps_first_confidence`: `add("s","d","calls","exact")`, then `add("s","d","calls","heuristic")` → `list(b.edges.values()) == [Edge("s","d","calls","exact","a.py")]`.
  - `test_add_makes_no_self_edge`: `add("x","x","calls","exact")` → `b.edges == {}`.
  - `test_coarse_makes_every_edge_heuristic`: with `coarse=True`, `add("s","d","calls","exact")` and `link("s","inherits",[("b.py","B")])` → both edges have `confidence == "heuristic"`.
  - `test_link_caps_at_max_same_name`: hits `[(f"f{i}.py", "N") for i in range(MAX_SAME_NAME + 1)]` → no edge; `range(MAX_SAME_NAME)` → exactly `MAX_SAME_NAME` edges; `[]` → no edge; `[("b.py","B"), ("b.py","B")]` → one edge, `exact`.
  - `test_link_confidence_by_target_count`: one hit with `"heuristic"` → `heuristic`; one hit default → `exact`; two distinct hits → both `heuristic`; dst is `node_id("r","symbol",file,name)`.
  - `test_scope_target_state`: `b.scope(Ref("x",1,"f")) == node_id("r","symbol","a.py","f")`; `b.scope(Ref("x",1,"g")) == b.me`; `b.target("b.py") == node_id("r", _kind_of("b.py"), "b.py")`; `b.state("S") == node_id("r","state","a.py","S")`.
  - `test_builder_keeps_the_nodes_dict`: the dict passed in is `b.nodes` (`is`).
  - `test_result_is_sorted`: add edges and nodes out of order → `result()` returns nodes sorted by `id` and edges by `(src, dst, kind)`.
  - `test_run_passes_swallows_spent_per_pass`: pass 1 adds an edge then raises `_Spent()`, pass 2 adds another → both edges present. Use `def` functions, not assigned lambdas.
  - `test_run_passes_lets_other_errors_out`: a pass raising `ValueError` → `pytest.raises(ValueError)`; a later pass did not run.
  - The `LIFTED` table and `test_closure_is_lifted` (File Structure above) with rows `add`, `link`, `symbol`, `target`, `scope`, `state_id` → `_FileEdges.add`, `.link`, `.symbol`, `.target`, `.scope`, `.state`.

- [x] **Step 2: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_file_edges.py --import-mode=prepend -q`
Expected: FAIL with `ImportError: cannot import name '_FileEdges'`.

- [x] **Step 3: Implement `_FileEdges` and `_run_passes`**, bodies copied from `add` (:2533), `target` (:2537), `scope` (:2579), `symbol` (:2582), `link` (:2585), `state_id` (:2689) and the closing `return sorted(...)` line. `_run_passes` is `for p in passes: try: p() except _Spent: pass` with the existing comment `# the edges so far stay; the rest of this file's code edges are not resolved`.

- [x] **Step 4: Make `resolve` use it.** After `me` is computed, `b = _FileEdges(repo_id, path, own, coarse, me, nodes)`; delete the six closures; replace every `add(`/`link(`/`symbol(`/`target(`/`scope(`/`state_id(` call in `resolve` and its remaining closures with `b.add(` etc.; the three `return sorted(...)` lines become `return b.result()`. `nodes.setdefault` calls may keep the local `nodes` (same dict). Nothing else moves.

- [x] **Step 5: Run the new tests and the behaviour proof**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_file_edges.py agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_resolve_k9.py agentflow/tests/test_graph_resolve_k9c.py agentflow/tests/test_graph_resolve_node.py agentflow/tests/test_graph_resolve_jvm.py agentflow/tests/test_graph_resolve_go.py agentflow/tests/test_graph_resolve_consts.py --import-mode=prepend -q`
Expected: all pass.
Run: `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 6: Commit** (the runner commits): "Add the per-file edge builder that holds resolve's edge rules"

---

### Task 2: Lift the passes every file runs

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/graph_resolve.py` (`resolve` lines 2540–2577, 2611–2694; new passes above `resolve`)
- Modify: `agentflow/tests/test_graph_file_edges.py`

**Interfaces:**
- Consumes: `_FileEdges` (Task 1).
- Produces (C3), each `-> None`, builder first:
  - `_contains_edges(b, facts: Facts, conventional: Sequence[tuple[Route, str]])` — :2540–2551, including the conventional route `b.nodes.setdefault`.
  - `_manifest_depends_on_edges(b, facts: Facts)` — :2552–2557; computes `gradle` from `b.path` itself.
  - `_mentions_edges(b, facts: Facts, index: Index)` — :2558–2562.
  - `_manifest_link_depends_on_edges(b, facts: Facts, index: Index)` — :2563–2570; computes `gradle` itself.
  - `_call_references_edges(b, facts: Facts, index: Index, resolved: Resolved | None)` — :2571–2577; reads `b.coarse`; computes `resolved_calls` when `None`.
  - `_keyed_call_edges(b, facts: Facts, routes: _Routes)` — the `keyed_calls` closure, `_Spent` caught inside.
  - `_table_edges(b, facts: Facts, index: Index, notes: list[str] | None)` — the `domain` closure, own `_Lookups`, `_Spent` caught inside, the note appended as today. The `tables.of_model(..., lambda ...)` lambda stays.
  - `_state_contains_edges(b, facts: Facts)` — :2692–2694 (`resolve` calls it only when not coarse).

- [x] **Step 1: Add the failing rows** to `LIFTED`: `keyed_calls` → `_keyed_call_edges`, `domain` → `_table_edges`. Add `test_inline_passes_exist` asserting each of `_contains_edges`, `_manifest_depends_on_edges`, `_mentions_edges`, `_manifest_link_depends_on_edges`, `_call_references_edges`, `_state_contains_edges` is a module-level function of `graph_resolve` whose first parameter is named `b`.
- [x] **Step 2: Run** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_file_edges.py --import-mode=prepend -q` — Expected: the new cases FAIL.
- [x] **Step 3: Lift the eight passes** (bodies moved, `b.` spelled out, docstrings kept; give each inline-loop pass a one-line docstring naming its edges). In `resolve`, compute `conventional = convention_routes(path, facts, index)` in the setup after the `facts` filter (C5), then call in this order: `_contains_edges`, `_manifest_depends_on_edges`, `_mentions_edges`, `_manifest_link_depends_on_edges`, `_call_references_edges`; `if not coarse: _keyed_call_edges(...)`; `if not coarse: _table_edges(...)`; `if not coarse: _state_contains_edges(...)`. `routes` stays computed in setup (used by `_rpc_shadows` too).
- [x] **Step 4: Run** the Task 1 Step 5 command plus `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_domain_k9e.py --import-mode=prepend -q` — Expected: all pass. `uvx ruff@0.17.4 check .` → `All checks passed!`
- [x] **Step 5: Commit**: "Lift the edge passes every file runs out of resolve"

---

### Task 3: Lift the namespace, Razor, other-language and reach passes

**Depends on:** Task 2

**Files:**
- Modify: `agentflow/graph_resolve.py` (add `from functools import partial` to the imports; `resolve`'s `handled`, `entity_has`, `code`, `wiring`, `implementations`, `views`, `razor`, and lines 2849–2875)
- Modify: `agentflow/tests/test_graph_file_edges.py`

**Interfaces:**
- Consumes: `_FileEdges`, `_run_passes` (Task 1).
- Produces (C3), each `-> None`, builder first:
  - `_handled_by_edges(b, facts: Facts, pick: Callable[[Route], tuple[list[tuple[str, str]], str]], conventional: Sequence[tuple[Route, str]], declared: Sequence[Route], shadows: Mapping[str, list[tuple[str, str]]])` — reads `b.coarse` for the `msg` test.
  - `_namespace_inherits_calls_edges(b, facts, flow: _Flow, reached: Sequence[tuple[Ref, str, str]])` (`code`)
  - `_namespace_binds_edges(b, facts, flow)` (`wiring`), `_namespace_implementation_binds_edges(b, facts, flow)` (`implementations`), `_view_renders_edges(b, facts, flow)` (`views`)
  - `_entity_has_edges(b, facts, types: Callable[[str], list[tuple[str, str]]], reads: _Lookups)` with helpers `_is_entity(classes: dict[str, set[str]], reads: _Lookups, file: str, name: str) -> bool` and `_entity_targets(classes, reads, types, path: str, type_name: str, owner: str) -> list[tuple[str, str]]` (C3).
  - `_razor_edges(b, facts, index: Index)` — own `_Lookups`, `charged` and `_Spent` exactly as the closure.
  - `_reach_edges(b, imported: Sequence[str], reached: Sequence[tuple[Ref, str, str]])` — :2867–2874, reads `is_test(b.path)`.

- [ ] **Step 1: Add the failing rows** to `LIFTED`: `handled`, `entity_has`, `entity`, `entities`, `code`, `wiring`, `implementations`, `views`, `razor` → their passes/helpers above; add `_reach_edges` to `test_inline_passes_exist`. Add `test_is_entity_caches_in_the_given_dict`: a stub class with a `facts(self, file)` method that counts calls and returns `None`; `classes = {"a.py": {"A"}}`; `_is_entity(classes, stub, "a.py", "A") is True` with 0 stub calls; `_is_entity(classes, stub, "b.py", "B") is False` twice → 1 stub call and `classes["b.py"] == set()`; a fresh `{}` dict passed to a new call reads `b.py` again (2 calls) — the cache is the caller's, not module state.
- [ ] **Step 2: Run** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_file_edges.py --import-mode=prepend -q` — Expected: new cases FAIL.
- [ ] **Step 3: Lift the passes and rewrite the branch** so it reads:
  - `NAMESPACE_LANGS`: build `flow` and `imported, reached` as today, then `_run_passes([...])` with, in this order, `partial(_namespace_inherits_calls_edges, b, facts, flow, reached)`, `partial(_handled_by_edges, b, facts, partial(_handlers, path=path, own=own, flow=flow), conventional, declared, shadows)`, `partial(_namespace_binds_edges, b, facts, flow)`, `partial(_namespace_implementation_binds_edges, b, facts, flow)`, `partial(_view_renders_edges, b, facts, flow)`, and `partial(_entity_has_edges, b, facts, flow.scope.types, flow.lookups)` appended only when `facts.lang in ENTITY_LANGS`.
  - `razor`: `_razor_edges(b, facts, index)`; `return b.result()`.
  - other non-JS/Python: `_handled_by_edges(b, facts, partial(_handlers, path=path, own=own, flow=None), conventional, declared, shadows)` (direct call, no `_Spent` catch, as today).
  - `NAMESPACE_LANGS` or Go: Go computes `_go_reach(path, facts, own, index)`; `_reach_edges(b, imported, reached)`; `return b.result()`.
  The JS branch still calls `handled` and `entity_has` until Task 4 — point those calls at the new passes now (`_handled_by_edges(b, facts, partial(_script_handlers, path=path, own=own, names=names), conventional, declared, shadows)`, `_entity_has_edges(b, facts, names.types, lookups)`) inside the existing lambdas, so no closure refers to a deleted one.
- [ ] **Step 4: Run** the Task 2 Step 4 commands — Expected: all pass; ruff `All checks passed!`
- [ ] **Step 5: Commit**: "Lift resolve's namespace, Razor and reach passes to top-level functions"

---

### Task 4: Lift the script and Python passes; `resolve`'s final shape

**Depends on:** Task 3

**Files:**
- Modify: `agentflow/graph_resolve.py` (`resolve` lines 2877–3032)
- Modify: `agentflow/tests/test_graph_file_edges.py`

**Interfaces:**
- Consumes: `_FileEdges`, `_run_passes` (Task 1), `_handled_by_edges`, `_entity_has_edges` (Task 3).
- Produces (C3), each `-> None`, builder first:
  - `_script_import_edges(b, names: ScriptScope)` — :2879–2884, reads `is_test(b.path)`.
  - `_script_inherits_renders_calls_edges(b, facts, names, lookups: _Lookups)` (`script_code`), `_script_stores_edges(b, facts, names)`, `_script_binds_edges(b, facts, names)`, `_script_implementation_binds_edges(b, facts, lookups, family: str = "js")`, `_state_has_edges(b, facts, names)` (`script_states`).
  - `_py_handled_by_edges(b, facts, names)`, `_py_inherits_calls_edges(b, facts, names, lookups)`, `_py_binds_edges(b, facts, names)`, `_py_stores_edges(b, facts, names)`.
  - `_reference_edges(b, facts, names, lookups)` — :3023–3030, keeps the `proto` skip and reads `names.bound`, `names._cache`.

- [ ] **Step 1: Write the failing tests**: `LIFTED` rows for `script_states`, `script_code`, `script_stores`, `script_wiring`, `script_implementations`, `py_handled`, `py_code`, `py_wiring`, `py_stores`; `_script_import_edges`, `_reference_edges` in `test_inline_passes_exist`; and `test_resolve_shape`: the `resolve` `FunctionDef` from the module AST has no descendant `FunctionDef`, `AsyncFunctionDef` or `Lambda` (`ast.walk` over its body), and `end_lineno - lineno + 1 <= 120`.
- [ ] **Step 2: Run** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_file_edges.py --import-mode=prepend -q` — Expected: new cases FAIL (`test_resolve_shape` reports the lambdas and closures left).
- [ ] **Step 3: Lift the passes and rewrite the tail of `resolve`**: build `lookups`, `names` as today; `_script_import_edges(b, names)`; then
  - Python: `lookups.charged = True` (keep its comment), `_run_passes([partial(_py_handled_by_edges, b, facts, names), partial(_py_inherits_calls_edges, b, facts, names, lookups), partial(_py_binds_edges, b, facts, names), partial(_script_implementation_binds_edges, b, facts, lookups, "py"), partial(_py_stores_edges, b, facts, names), partial(_entity_has_edges, b, facts, names.types, lookups)])`.
  - JS: `lookups.charged = True`, `_run_passes([partial(_handled_by_edges, b, facts, partial(_script_handlers, path=path, own=own, names=names), conventional, declared, shadows), partial(_script_inherits_renders_calls_edges, b, facts, names, lookups), partial(_script_stores_edges, b, facts, names), partial(_script_binds_edges, b, facts, names), partial(_script_implementation_binds_edges, b, facts, lookups), partial(_state_has_edges, b, facts, names), partial(_entity_has_edges, b, facts, names.types, lookups)])`.
  - `_reference_edges(b, facts, names, lookups)`; `return b.result()`.
  The order in both lists is exactly `:3007-3008` and `:3016-3017`.
- [ ] **Step 4: Run** all spec commands:
  - `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_file_edges.py agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_resolve_k9.py agentflow/tests/test_graph_resolve_k9c.py agentflow/tests/test_graph_resolve_node.py agentflow/tests/test_graph_resolve_jvm.py agentflow/tests/test_graph_resolve_go.py agentflow/tests/test_graph_resolve_consts.py --import-mode=prepend -q`
  - `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_domain_k9e.py agentflow/tests/test_graph_build.py agentflow/tests/test_graph_model.py --import-mode=prepend -q`
  - `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
  - `git diff --exit-code -- agentflow/tests/fixtures/explain/` (no output, exit 0)
  - `uvx ruff@0.17.4 check .` → `All checks passed!`
  Expected: all pass.
- [ ] **Step 5: Commit**: "Lift resolve's script and Python passes so resolve only runs passes"

---

### Task 5: Architecture note, changelog and version

**Depends on:** Task 4

**Files:**
- Modify: `ARCHITECTURES.md:366`, `CHANGELOG.md`, `pyproject.toml:7`, `agentflow/pack.py:27`

**Interfaces:** none.

- [ ] **Step 1:** `ARCHITECTURES.md` `graph_resolve.py` row: add one sentence — `resolve` runs per-language edge passes over a per-file edge builder (`_FileEdges`) that holds the edge rules (D5).
- [ ] **Step 2:** `CHANGELOG.md` under `## [Unreleased]` → `### Changed`: one line, e.g. "`graph_resolve.resolve` runs top-level edge passes over a per-file edge builder that holds the edge rules; no change to the graph."
- [ ] **Step 3:** Version 3.83 → 3.84 in `pyproject.toml` and `ENGINE_VERSION` (if `main` already has 3.84 or later, the next unused minor); rename `## [Unreleased]` to `## [3.84] - 2026-12-14` and add an empty `## [Unreleased]` above it. Do not touch `.agentflow/config.yaml`'s `version:`.
- [ ] **Step 4: Run** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q` → pass; `uvx ruff@0.17.4 check .` → `All checks passed!`
- [ ] **Step 5: Commit**: "Document the edge builder and bump the version to 3.84"
