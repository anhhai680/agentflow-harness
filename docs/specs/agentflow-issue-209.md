# Spec: graph_resolve.py: lift resolve's closures into a per-file edge builder and top-level passes — V1

Status: proposed

**Depends on:** none

Module `issue-209`, from GitHub issue #209 ("graph_resolve.py: lift resolve's 26 closures into a per-file edge
builder"). It is candidate 1 of 5 from an architecture review of `agentflow/graph_resolve.py`, and #210, #211 and #212
depend on it. The issue is the design. This spec writes it down as the module's contract, adds what the code shows (read
at `2c6196d8`), and records the five answers to the run's idea questions (the run's `questions.md`, each answered as
recommended: D1–D5).

In short:

- It is a **pure refactor with no behaviour change**. For every input, `resolve` returns the same nodes and edges in the
  same order.
- A private class `_FileEdges` (the **per-file edge builder**) holds `repo_id`, `path`, the file's own definitions,
  `coarse`, `me`, `nodes` and `edges`. It owns the edge rules (`add`, `link`), the node ids (`symbol`, `target`, `scope`,
  `state`) and the sorted result.
- Each of the 26 closures, and each edge-making loop that `resolve` has inline today (D1), becomes a private top-level
  **pass** function named after the edges it makes. It takes the builder plus what it reads, as explicit arguments.
- `resolve` keeps its signature. It does the setup, picks the passes for the file's language, and runs them in today's
  order with today's `_Spent` handling. It defines no `def` and no `lambda` (D2), and is at most about 120 lines.
- A new test file checks the builder's five edge rules directly, and checks `resolve`'s shape with an AST walk (D4).

## Objective

`resolve` (`agentflow/graph_resolve.py:2511`–`3032`) turns one file's facts into nodes and edges. It is one function
of 522 lines that defines 26 nested functions: `add`, `target`, `scope`, `symbol`, `link`, `handled`, `keyed_calls`,
`domain`, `state_id`, `entity_has` (with `entity` and `entities` nested inside it), `script_states`, `code`, `wiring`,
`implementations`, `views`, `razor`, `script_code`, `script_stores`, `script_wiring`, `script_implementations`,
`py_handled`, `py_code`, `py_wiring` and `py_stores`.

All of them write to the same `nodes` and `edges` dicts through `add` (`:2533`) and `link` (`:2585`), and they read
`own`, `facts`, `path`, `coarse`, `me`, `names` and `lookups` from the enclosing scope. So none of them can move to
another file, and none can be tested except through `resolve`. The edge rules live in those two closures:

1. one edge per `(src, dst, kind)`, and the first `add` wins (`edges.setdefault`);
2. no self edge (`src != dst`);
3. every edge `heuristic` when `coarse`;
4. `link` makes no edge when it has more than `MAX_SAME_NAME` distinct targets, or none;
5. `link` makes the given confidence for one target and `heuristic` for several.

Until those rules move out of the closures, `graph_resolve.py` (3,032 lines) can't be split to get under the 1,000-line
limit (CLAUDE.md "Code Structure & Size Limits"). This module moves the rules into a builder and the closures into
top-level functions. Moving them to other files is #210 and #211.

**Who uses it:** the contributors who will split `graph_resolve.py` (#210–#212), and anyone who changes an edge rule
and wants to test it directly. Operators see no change.

**What success looks like:** every existing graph test and golden file passes without an edit. `resolve` reads as
setup, a language choice and a list of pass calls. The edge rules have direct tests.

## Assumptions

1. Output equality is the contract. Because `add` keeps the first edge per key and `nodes.setdefault` keeps the first
   node per id, the order in which the passes call `add` and set nodes decides which confidence or node wins. So the
   refactor keeps the **same sequence** of `add` calls and `nodes` writes for every file, not just the same set of
   edges.
2. No test or module imports a closure of `resolve`. The tests import only `resolve`, `_Lookups`, `ScriptScope`, the
   constants and the public helpers (checked by the idea step), so lifting the closures breaks no import.
3. `graph_resolve.py` stays one file and stays over 1,000 lines after this change. Getting it under the limit is #210 and
   #211 (issue "Out of scope").
4. `graph_resolve.py` is not one of the security overlay's paths (CLAUDE.md "Invariants"), so the overlay doesn't apply.
5. Nothing operator-facing changes: no command, tab, config key or prompt. So `docs/feature-map.md`, playbook §14,
   `config_edit.py` and `pack_fix.py` don't change.

## Design

### 1. The per-file edge builder: `_FileEdges`

A private class in `graph_resolve.py`, defined before `resolve` (near `_Lookups` and `_Flow`, which are also private).
It is built once per `resolve` call, after today's setup has computed `own`, the possibly filtered `facts`, and the
file's own nodes.

| Member | Today | Behaviour (unchanged) |
|---|---|---|
| `repo_id`, `path`, `own`, `coarse` | `resolve`'s arguments and `own` | read-only after construction |
| `me` | `me = node_id(repo_id, _kind_of(path, facts.lang), path)` | the file's node id |
| `nodes: dict[str, Node]` | `{n.id: n for n in reversed(_own_nodes(...))}` | passes add nodes with `nodes.setdefault` |
| `edges: dict[tuple[str, str, str], Edge]` | `edges` | written only through `add` |
| `add(src, dst, kind, confidence)` | `add` | rules 1–3 |
| `link(src, kind, hits, confidence="exact")` | `link` | rules 4–5, through `add` and `symbol` |
| `symbol(file, name)` | `symbol` | `node_id(repo_id, "symbol", file, name)` |
| `target(file)` | `target` | `node_id(repo_id, _kind_of(file), file)` |
| `scope(ref)` | `scope` | the symbol of `ref.scope` when it is in `own`, else `me` |
| `state(name)` | `state_id` | `node_id(repo_id, "state", path, name)` |
| `result()` | the three `return sorted(...)` lines | `(nodes sorted by id, edges sorted by (src, dst, kind))` |

The builder doesn't read `facts`, an index, a file or the clock. It holds no lookup budget.

### 2. The passes

Each former closure becomes a private top-level function, named after the edges it makes (D3). Its first argument is
the builder. After that it takes what it reads, as explicit arguments: `facts`, the `index`, the `_Flow` or
`ScriptScope`, a `_Lookups`, and so on. Its body is the closure's body with `add(...)` → `b.add(...)` and the same
for the other builder members. Its docstring is the closure's docstring.

| Closure | Pass (proposed name) | Reads besides the builder |
|---|---|---|
| `handled` | `_handled_by_edges` | `facts`, `pick`, and `shadows`, `conventional`, `declared` as explicit arguments (issue) |
| `keyed_calls` | `_keyed_call_edges` | `facts`, `routes` (`_Routes`) |
| `domain` | `_table_edges` | `facts`, `index`, `notes` |
| `entity_has` | `_entity_has_edges` | `facts`, `types`, `reads` (`_Lookups`) |
| `entity`, `entities` | module-level helpers of `_entity_has_edges` | the per-call class cache, as an argument |
| `script_states` | `_state_has_edges` | `facts`, `names` (`ScriptScope`) |
| `code` | `_namespace_inherits_calls_edges` | `facts`, `flow`, `reached` |
| `wiring` | `_namespace_binds_edges` | `facts`, `flow` |
| `implementations` | `_namespace_implementation_binds_edges` | `facts`, `flow` |
| `views` | `_view_renders_edges` | `facts`, `flow` |
| `razor` | `_razor_edges` | `facts`, `index` |
| `script_code` | `_script_inherits_renders_calls_edges` | `facts`, `names`, `lookups` |
| `script_stores` | `_script_stores_edges` | `facts`, `names` |
| `script_wiring` | `_script_binds_edges` | `facts`, `names` |
| `script_implementations` | `_script_implementation_binds_edges` | `facts`, `lookups`, `family` (default `"js"`) |
| `py_handled` | `_py_handled_by_edges` | `facts`, `names` |
| `py_code` | `_py_inherits_calls_edges` | `facts`, `names`, `lookups` |
| `py_wiring` | `_py_binds_edges` | `facts`, `names` |
| `py_stores` | `_py_stores_edges` | `facts`, `names` |

`add`, `link`, `target`, `scope`, `symbol` and `state_id` become builder members (section 1).

**The inline loops (D1).** Each edge-making loop that `resolve` runs inline today also becomes a pass, called at the
same point:

| Inline today (lines) | Pass (proposed name) | Edges |
|---|---|---|
| 2540–2551 | `_contains_edges` | `contains` to own symbols, sections, routes and conventional routes (it adds the conventional route nodes) |
| 2552–2557 | `_manifest_depends_on_edges` | a manifest's `depends_on` to each `needs` node (Gradle `heuristic`) |
| 2558–2562 | `_mentions_edges` | a markdown file's `mentions` |
| 2563–2570 | `_manifest_link_depends_on_edges` | a manifest's `depends_on` to linked files |
| 2571–2577 | `_call_references_edges` | `references` from calls (and resolved call sites) to routes |
| 2692–2694 | `_state_contains_edges` | `state` nodes and their `contains` edges |
| 2864–2874 | `_reach_edges` | namespace and Go `imports`, `references` and `tests` |
| 2879–2884 | `_script_import_edges` | `imports` and `tests` of a script or Python file |
| 3023–3030 | `_reference_edges` | the closing `references` loop |

Two inline loops may be one pass only when they are adjacent and the sequence of `add` calls stays the same
(Assumption 1). The plan may shorten a proposed name. A name must still say which edges the pass makes and must start
with `_`.

**What stays the same inside a pass:**

- the `_Spent` handling that is inside a closure today (`keyed_calls`, `domain`, `razor`);
- `domain`'s note (`schema: N foreign keys matched no table`), appended to `notes` when it is given;
- the `lookups.charged = True` points and which `_Lookups` each pass uses: `razor` and `domain` each make their own,
  and a pass that shares one with other passes gets it from `resolve`;
- a lambda or `key=` function inside a pass body (for example `tables.of_model(..., lambda model, ...)`), because D2
  applies to `resolve`'s own body only.

### 3. `resolve`

Its signature, docstring and return type stay as they are. Its body:

1. Today's setup: `own`, `routes`, `declared`, `shadows`, `code_rpc`, the `facts` filter, `conventional` (C5), then the
   builder (with the own nodes and `me`).
2. The passes every file runs, in today's order: contains, the manifest and markdown edges, the call references, then
   `_keyed_call_edges` and `_table_edges` when not `coarse`, then `_state_contains_edges` when not `coarse`.
3. The language branch, as today:
   - `NAMESPACE_LANGS`: build `_Flow` and `_namespace_reach`, then run code, handled-by (picking with `_handlers` and the
     flow), binds, implementation binds, view renders, and entity has (only for `ENTITY_LANGS`). Each runs under its
     own `except _Spent`.
   - `razor`: `_razor_edges`, then return.
   - any other language that is neither JS nor Python: handled-by, picking with `_handlers` and no flow.
   - `NAMESPACE_LANGS` and Go: `_reach_edges` (Go first computes `_go_reach`), then return.
   - otherwise: build `_Lookups` and `ScriptScope`, run `_script_import_edges`, then the Python passes or the JS
     passes in today's order, each under its own `except _Spent` and after `lookups.charged = True`, then
     `_reference_edges`.
4. `return b.result()`.

**No `def` and no `lambda` in `resolve` (D2).** A pass with arguments is bound with `functools.partial` (stdlib), as is
the `pick` for `_handled_by_edges` (for example `partial(_handlers, path=path, own=own, flow=flow)`). A list of passes
runs through one module-level helper, `_run_passes(passes)`, which calls each one under its own
`try`/`except _Spent: pass`, as the three loops do today. A pass that is conditional (entity has, only for
`ENTITY_LANGS`) is left out of the list instead of being a lambda that returns `None`.

`resolve` is at most about 120 lines, docstring included.

### 4. Docs, changelog, version

- `ARCHITECTURES.md` §5, the `graph_resolve.py` row (line 366): one sentence saying that `resolve` runs per-language edge
  passes over a per-file edge builder that holds the edge rules (D5).
- `CHANGELOG.md`: one line under `## [Unreleased]` → `Changed`.
- The version: the next minor in `pyproject.toml` and `pack.ENGINE_VERSION` (today `3.83`, so `3.84` unless `main` has
  moved on), and the changelog section renamed, per CLAUDE.md "Changelog and versions".

## Contracts

### Contracts this module provides

- **C1 — `resolve`** (unchanged): `resolve(repo_id, path, facts, index, *, coarse=False, notes=None, resolved=None) ->
  tuple[list[Node], list[Edge]]`. Same output, same appends to `notes`, same lookups and budget use for every input.
- **C2 — `_FileEdges`** (private, section 1). `#210` moves it to the shared module and chooses any public name then.
  Constructor, in this order: `_FileEdges(repo_id: str, path: str, own: Mapping[str, Def], coarse: bool, me: str,
  nodes: dict[str, Node])`. The builder keeps the `nodes` dict it is given (it doesn't copy it) and starts `edges`
  empty. It takes nothing beyond these. Members, with their exact signatures:
  - `add(self, src: str, dst: str, kind: str, confidence: str) -> None`
  - `link(self, src: str, kind: str, hits: Sequence[tuple[str, str]], confidence: str = "exact") -> None`
  - `symbol(self, file: str, name: str) -> str`, `target(self, file: str) -> str`, `scope(self, ref: Ref) -> str`,
    `state(self, name: str) -> str`
  - `result(self) -> tuple[list[Node], list[Edge]]`
  - the attributes `repo_id`, `path`, `own`, `coarse`, `me`, `nodes`, `edges`, which a pass may read. A pass writes
    `nodes` only with `nodes.setdefault` and never writes `edges` except through `add` (or `link`).
- **C3 — the passes** (private, section 2). Each one returns `None` and changes only `b.nodes` and `b.edges` (and
  `notes`, for `_table_edges`). The builder is the first positional parameter; the others follow in the order below, so
  `resolve` can bind them with `functools.partial`. Names are the proposals of section 2 (the plan may shorten them,
  section 2). The types used: `Pick = Callable[[Route], tuple[list[tuple[str, str]], str]]` (what `_handlers`,
  `_script_handlers` and `_python_handlers` return, once `path`, `own` and the scope are bound), `Reach =
  Sequence[tuple[Ref, str, str]]` (what `_namespace_reach` and `_go_reach` return second).

  | Pass | Signature after `b: _FileEdges` |
  |---|---|
  | `_contains_edges` | `facts: Facts, conventional: Sequence[tuple[Route, str]]` |
  | `_manifest_depends_on_edges` | `facts: Facts` |
  | `_mentions_edges` | `facts: Facts, index: Index` |
  | `_manifest_link_depends_on_edges` | `facts: Facts, index: Index` |
  | `_call_references_edges` | `facts: Facts, index: Index, resolved: Resolved \| None` (computes `resolved_calls` when `None`, as today) |
  | `_keyed_call_edges` | `facts: Facts, routes: _Routes` |
  | `_table_edges` | `facts: Facts, index: Index, notes: list[str] \| None` |
  | `_state_contains_edges` | `facts: Facts` |
  | `_handled_by_edges` | `facts: Facts, pick: Pick, conventional: Sequence[tuple[Route, str]], declared: Sequence[Route], shadows: Mapping[str, list[tuple[str, str]]]` |
  | `_namespace_inherits_calls_edges` | `facts: Facts, flow: _Flow, reached: Reach` |
  | `_namespace_binds_edges`, `_namespace_implementation_binds_edges`, `_view_renders_edges` | `facts: Facts, flow: _Flow` |
  | `_entity_has_edges` | `facts: Facts, types: Callable[[str], list[tuple[str, str]]], reads: _Lookups` |
  | `_razor_edges` | `facts: Facts, index: Index` |
  | `_reach_edges` | `imported: Sequence[str], reached: Reach` |
  | `_script_import_edges` | `names: ScriptScope` |
  | `_script_inherits_renders_calls_edges` | `facts: Facts, names: ScriptScope, lookups: _Lookups` |
  | `_script_stores_edges`, `_script_binds_edges`, `_state_has_edges` | `facts: Facts, names: ScriptScope` |
  | `_script_implementation_binds_edges` | `facts: Facts, lookups: _Lookups, family: str = "js"` |
  | `_py_handled_by_edges`, `_py_binds_edges`, `_py_stores_edges` | `facts: Facts, names: ScriptScope` |
  | `_py_inherits_calls_edges` | `facts: Facts, names: ScriptScope, lookups: _Lookups` |
  | `_reference_edges` | `facts: Facts, names: ScriptScope, lookups: _Lookups` |

  `facts` is always the facts after the setup's `code_rpc` filter, as every closure sees today. `_reach_edges` and
  `_script_import_edges` read `is_test(b.path)` themselves. `entity` and `entities` become two module-level helpers
  of `_entity_has_edges`: `_is_entity(classes: dict[str, set[str]], reads: _Lookups, file: str, name: str) -> bool` and
  `_entity_targets(classes: dict[str, set[str]], reads: _Lookups, types: Callable[[str], list[tuple[str, str]]],
  path: str, type_name: str, owner: str) -> list[tuple[str, str]]`, where `classes` is the per-call cache
  `_entity_has_edges` makes (`{path: mine}`) and passes down.
- **C4 — `_run_passes(passes: Iterable[Callable[[], None]]) -> None`**: calls each one in order and swallows `_Spent`
  per pass. Any other exception goes up. `resolve` uses it for the three loops that have a per-pass `except _Spent`
  today (namespace, Python, JS) and for nothing else; a pass that has its own `except _Spent` inside (`_keyed_call_edges`,
  `_table_edges`, `_razor_edges`) is called directly.
- **C5 — `resolve`'s setup values** (section 3, step 1). Besides today's `own`, `routes`, `declared`, `shadows` and
  `code_rpc`, the setup computes `conventional = convention_routes(path, facts, index)` on the filtered `facts`, before
  any pass, and passes it to both `_contains_edges` and `_handled_by_edges`. Today it is computed between the `contains`
  loops, but it writes no node or edge and spends no `_Lookups` budget, so moving it up keeps the sequence of writes
  (D6). `me` and the own nodes are computed as today and handed to the builder.

### Contracts this module needs

- Everything `resolve` calls today, unchanged: `_defs_by_name`, `_Routes`, `_rpc_shadows`, `_code_rpc`, `_own_nodes`,
  `_kind_of`, `node_id`, `convention_routes`, `_handlers`, `_script_handlers`, `_python_handlers`, `_namespace_reach`,
  `_go_reach`, `_reference_target`, `TypeScope`, `ScriptScope` (including `names.bound` and `names._cache`), `_Flow`,
  `_Lookups`, `_Spent`, `_Tables` and the other helpers the closures use.
- `functools.partial` (stdlib). No new import outside the stdlib.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_file_edges.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_resolve_k9.py agentflow/tests/test_graph_resolve_k9c.py agentflow/tests/test_graph_resolve_node.py agentflow/tests/test_graph_resolve_jvm.py agentflow/tests/test_graph_resolve_go.py agentflow/tests/test_graph_resolve_consts.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_domain_k9e.py agentflow/tests/test_graph_build.py agentflow/tests/test_graph_model.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .                   # must print "All checks passed!"
git diff --exit-code -- agentflow/tests/fixtures/explain/   # the golden files are unchanged
```

## Project structure

```
agentflow/graph_resolve.py              → _FileEdges, the passes, _run_passes; resolve rewritten as setup + pass calls
agentflow/tests/test_graph_file_edges.py → the builder's edge rules and resolve's shape (new)
ARCHITECTURES.md                         → one sentence in the graph_resolve.py row
CHANGELOG.md, pyproject.toml, agentflow/pack.py → changelog line and version bump
```

No other file changes. `graph_resolve.py` stays about the same size: the bodies move, and each pass gains a signature
line or two.

## Code style

A pass reads like the closure it replaces, with the builder spelled out and its inputs explicit:

```python
def _state_has_edges(b: _FileEdges, facts: Facts, names: ScriptScope) -> None:
    """`has` from each client store to the classes its state is made of (one edge per type name that resolves)."""
    for state in facts.states:
        for type_name in state.types:
            b.link(b.state(state.name), "has", names.classes(type_name))
```

and `resolve` runs a list of them:

```python
_run_passes((partial(_py_handled_by_edges, b, facts, names), partial(_py_inherits_calls_edges, b, facts, names, lookups),
             ...))
```

Keep the existing docstrings and comments (they explain edge choices). Keep the file's style for type hints and line
length.

## Testing strategy

- **Unchanged and passing (the behaviour proof):** `test_graph_resolve*.py`, `test_graph_domain_k9e.py`,
  `test_graph_build.py` and `test_graph_model.py`, with no edit. `agentflow/tests/fixtures/explain/*.txt` are
  byte-identical.
- **New: `agentflow/tests/test_graph_file_edges.py` (D4).**
  - The builder's five rules, each tested directly on a `_FileEdges`:
    1. two `add` calls with the same `(src, dst, kind)` keep one edge, and it has the first call's confidence;
    2. `add(x, x, ...)` makes no edge;
    3. with `coarse=True`, an `exact` `add` and an `exact` single-target `link` both make `heuristic` edges;
    4. `link` with `MAX_SAME_NAME + 1` distinct hits makes no edge, with `MAX_SAME_NAME` it makes that many, and with
       none it makes none; duplicate hits count once;
    5. `link` with one hit keeps the given confidence, and with two it makes both `heuristic`.
  - Plus `scope` (own scope vs `me`), `target`, `state` and `result()`'s sort order.
  - `_run_passes`: a pass that raises `_Spent` keeps the edges it made and doesn't stop the next pass; another
    exception goes up.
  - **`resolve`'s shape, by AST** (`ast.parse` of the module source): `resolve` contains no `FunctionDef`,
    `AsyncFunctionDef` or `Lambda` node, and `end_lineno - lineno + 1` is at most 120. None of the 26 closure names is
    defined inside it.
- Lint passes with no new `noqa`, `type: ignore` or `pragma: no cover` (`test_invariants.py` counts them).
- The new test file uses no named `lambda` (E731) and no model or `gh` call.

## Boundaries

- **Always:** keep the sequence of `add` calls and `nodes` writes for each file the same (Assumption 1). Keep each
  `_Spent` catch at the same scope as today. Keep the docstrings. Run the touched test files and
  `uvx ruff@0.17.4 check .`. Bump the version with a changelog line.
- **Ask first:** any change to an edge, key, confidence, note text or pass order. Changing the lookup budget or where
  `charged` is set (#213). Making a name public.
- **Never:** move code to another file (#210, #211). Merge the duplicated `binds` passes (`wiring`, `script_wiring`,
  `py_wiring`) or the duplicated implementation passes (#212). Edit an existing test or a golden `explain` file. Add a
  third-party import, a project string, a `noqa`, a `type: ignore` or a `pragma: no cover`.

## Success criteria

- [ ] `resolve` defines no nested function and no lambda, and is at most about 120 lines (checked by the new AST test).
- [ ] Each former closure and each former inline edge loop is a private top-level function named after the edges it
      makes, taking the builder plus what it reads. `handled`'s `shadows`, `conventional` and `declared` are explicit
      arguments.
- [ ] `_FileEdges` holds the five edge rules, and the new tests check each rule directly.
- [ ] `test_graph_resolve*.py`, `test_graph_domain_k9e.py`, `test_graph_build.py` and `test_graph_model.py` pass without
      an edit.
- [ ] `agentflow/tests/fixtures/explain/*.txt` are unchanged.
- [ ] `ARCHITECTURES.md`'s `graph_resolve.py` row has the one sentence.
- [ ] The version is bumped in `pyproject.toml` and `pack.ENGINE_VERSION`, with a `CHANGELOG.md` entry, and
      `test_packaging.py` passes.
- [ ] `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Out of scope (deferred)

- Moving the builder or the passes to other files: #210 (the shared module) and #211.
- Merging the duplicated `binds` and implementation passes: #212.
- Changing the lookup budget: #213.
- Getting `graph_resolve.py` under 1,000 lines: it needs #210 and #211.
- Public names for the builder and the passes: #210 picks them when it moves the code (D3).

## Decisions

| # | Decision |
|---|---|
| D1 | The edge-making loops that `resolve` runs inline today (contains, manifest `depends_on`, markdown `mentions`, call `references`, state `contains`, the namespace and Go reach edges, the script import edges and the closing `references` loop) also become top-level passes, run at the same point in the same order. So `resolve` keeps only setup, the language choice and the pass calls. (idea q1, answer A) |
| D2 | "No nested function" also rules out `lambda` in `resolve`. Passes and the `handled` picker are bound with `functools.partial` and run through one module-level helper that keeps today's per-pass `except _Spent`. (idea q2, answer A) |
| D3 | The builder and the passes are private for now, like `_Lookups` and `_Flow`: `_FileEdges` and `_`-prefixed passes named after their edges. #210 chooses any public names when it moves them. (idea q3, answer A) |
| D4 | A new test file checks the builder's five edge rules directly, plus an AST check that `resolve` has no nested `def` or `lambda` and is at most about 120 lines. (idea q4, answer A) |
| D5 | `ARCHITECTURES.md`'s `graph_resolve.py` row gets one sentence: `resolve` runs per-language edge passes over a per-file edge builder that holds the edge rules. (idea q5, answer A) |
| D6 | The behaviour contract is the same sequence of `add` and `nodes` writes, not only the same edge set, because the first write wins (Assumption 1). Derived from the issue's "no change to an edge, a key, a confidence or the order passes run in". |

## Open Questions

None open. The run's idea questions q1–q5 were answered before this draft (D1–D5). The pass names in section 2 are
proposals within D3's rule (private, named after the edges). The plan may shorten them without asking.

**Resolved (2026-12-14, API review)**

1. The module has no route, message or data model, and no other spec names `issue-209` in its "Contracts this module
   needs" (checked over `docs/specs/`). Checked C1–C4 against `resolve` at `2c6196d8` (`graph_resolve.py:2511`–`3032`)
   and made them exact without a new decision: the builder's constructor order and member signatures (C2), one
   signature per pass with the types each closure reads today (C3), the `entity`/`entities` helpers' signatures, which
   passes go through `_run_passes` (C4), and where `conventional` is computed (C5, with section 3 step 1). No decision
   record is affected.

## Next step

A human approves this spec (`Status: proposed` → `approved`), then `writing-plans`. The change touches none of the
security overlay's paths.
