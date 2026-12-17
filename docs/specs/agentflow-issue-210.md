# Spec: graph_resolve.py: one module per language family, each under 1,000 lines — V1

Status: proposed

**Depends on:** issue-209

Module `issue-210`, from GitHub issue #210 ("graph_resolve.py: split it into one module per language family, each under
1,000 lines"). It is candidate 2 of 5 from an architecture review of `agentflow/graph_resolve.py`. It needs #209, which is
on `main`. #211 is an alternative to this issue, so it isn't done as well. This spec is built on the issue and on the
three answers to the run's idea questions (D1–D3). Line numbers are those at `3609518f`.

In short:

- It is a **pure move with no behaviour change**. Every function, class and constant keeps its name and its body.
- `graph_resolve.py` (3,141 lines) becomes a **facade**: the overview docstring, the key functions, `resolve`, and the
  re-exports the engine uses. It stays the only one of these modules that the rest of the engine imports.
- Seven new modules sit behind it: `graph_resolve_core.py` (shared helpers) and `_jvm`, `_razor`, `_script`, `_go`,
  `_routes` and `_domain`.
- Existing tests change only in where they import, look up or patch a name. One small new test file keeps the split in
  place (D3).

## Objective

`graph_resolve.py` is the largest engine file, and CLAUDE.md limits a source file to 1,000 lines. Each language's rules
sit in three distant parts of it: the docstring, the key functions and the edge passes. Go's are at `:48`, `:852`–`:913`
and `:2430`. So fixing one language means reading past all the others.

**Who uses it:** contributors who change how one language family resolves. Operators see no change.

**What success looks like:** to change Go resolution, a contributor opens `graph_resolve_go.py` and the shared
`graph_resolve_core.py`, and nothing else. The graph built from any repository is the same as before.

## Assumptions

1. #209 made every edge pass a top-level function that takes its inputs as arguments, so each can move without an edit.
2. No `graph_resolve*.py` file is a security overlay path (CLAUDE.md "Invariants"), so the overlay doesn't apply.
3. Nothing operator-facing changes: no command, tab, config key or prompt. So `docs/feature-map.md`, playbook §14,
   `config_edit.py` and `pack_fix.py` don't change.

## Design

### 1. Where a name goes

The issue's table gives the modules. It can't be followed name by name: it leaves the node helpers in
`graph_resolve.py`, but `_FileEdges` needs `_kind_of` and `_lookup` needs `_defs_by_name`, which would be a cycle. These
rules decide instead (D2):

1. A helper goes to `graph_resolve_core.py` when two or more of the modules behind the facade use it and it needs nothing
   from a language family.
2. A helper also goes to core when core itself needs it (`_kind_of`), or when the facade and one other module use it and
   it belongs to no family (`_basename`, `_package_key`). The other module can't import it from the facade.
3. Any other name stays with its family. A name that only the facade uses and that belongs to no family stays in the
   facade.
4. A constant goes with the code that reads it, under the same rules.
5. Family modules may import each other as long as there is no cycle.

### 2. The modules

This placement covers every top-level name of today's file. It was checked against the names each definition uses: it
has no cycle. Line counts are estimates that include the docstring section and the imports.

| Module | Holds | ~Lines |
|---|---|---:|
| `graph_resolve.py` | `resolve`, `_run_passes`, `provided`, `wanted`, `derived_keys`, `derived_wants`, `protofile_keys`, `_link_key`, `file_node`, `_own_nodes`, `_section_names`, `_route_signature`, `endpoint_signature`, and the passes no family owns: `_contains_edges`, `_manifest_depends_on_edges`, `_mentions_edges`, `_manifest_link_depends_on_edges`, `_state_contains_edges`, `_reach_edges` | 450 |
| `graph_resolve_core.py` | `Index`; `_normalise`, `_directories`, `_basename`; `_shared`, `_choose`, `_provider`; `_Spent`, `_Lookups`; `_FileEdges`; `_kind_of`, `_defs_by_name`, `_lookup`, `_hit`; `enclosing_type`, `_climb`, `_innermost`, `_abstract_types`; `_short`, `_impl_key`, `_ns_key`, `_own_namespaces`, `_package_key`, `route_key`; `MAX_SAME_NAME`, `MAX_LOOKUPS`, `MAX_IMPL_FILES`, `INHERIT_DEPTH`, `_METHODS` | 340 |
| `graph_resolve_jvm.py` | `NAMESPACE_LANGS`, `_type_key`, `_namespace_wanted`, `_declaring`, `namespace_targets`, `_Types`, `_join`, `_Named`, `TypeScope`, `_namespace_reach`, `_Flow`, and the passes `_namespace_inherits_calls_edges`, `_namespace_binds_edges`, `_namespace_implementation_binds_edges` | 540 |
| `graph_resolve_razor.py` | `RAZOR_IMPORTS`, `_PAGE_HANDLER`, `view_files`, `_razor_area`, `_tag_controller`, `_razor_imports`, `_razor_wanted`, and the passes `_view_renders_edges`, `_razor_edges` | 160 |
| `graph_resolve_script.py` | TypeScript, JavaScript and Python. Import plans: `_Cand`, `_Plan`, `_JS_SUFFIXES`, `_plain`, `_python_keys`, `_path_keys`, `_binding`, `_python_plan`, `_script_plan`, `npm_package`, `_plan`, `_imports_here`. Name fallback: `NAME_FALLBACK_MAX`, `NAME_STOPLIST`, `PY_NAME_STOPLIST`, `_method_key`, `_js_methods`, `_dunder`, `_py_methods`, `_bound_heads`, `fallback_name`, `_methods_named`. Scope and targets: `BARREL_DEPTH`, `_reference_target`, `ScriptScope`, `_members`, `_through_bind`, `script_call_targets`, `_script_receiver`, `_script_stores`, `_python_stores`, `_python_receiver_classes`, `_python_through`, `python_call_targets`, `_python_handlers`, `_script_handlers`. Every `_script_*_edges` and `_py_*_edges` pass, `_state_has_edges`, `_reference_edges` | 850 |
| `graph_resolve_go.py` | `MAX_GO_SEGMENTS`, `_GO_PLAIN`, `_GO_VERSION`, `_go_test`, `_godir_key`, `_go_def_key`, `_go_segments`, `go_binding`, `go_target`, `_go_wanted`, `_go_reach` | 160 |
| `graph_resolve_routes.py` | `_http_routes`, `convention_routes` and its limits (`CONV_KEY`, `CONVENTION_FILES_MAX`, `CONVENTION_WORK_MAX`); `CONST_LOOKUPS`, `_family`, `_const_key`, `_wrap_key`, `_site_keys`, `_site_wants`, `_texts`, `_Sites`, `Resolved`, `resolved_calls`; `_http_calls`, `_msg_calls`, `_rpc_parts`, `_fold`, `_grpcm`, `_code_rpc`, `_Routes`, `_rpc_shadows`; `HANDLER_WINDOW`, `_handlers`; `MAX_HTTP_WORK`, `_last`, `_route_table`, `_call_targets`; and the passes `_call_references_edges`, `_keyed_call_edges`, `_handled_by_edges` | 560 |
| `graph_resolve_domain.py` | `TABLE_KEY`, `MODEL_KEY`, `ENTITY_KEY`, `ENTITY_LANGS`, `_SNAKE`, `table_key`, `model_key`, `entity_key`, `snake`, `_convention_tables`, `_own_class`, `_entity_wires`, `_own_tables`, `_domain_provided`, `_domain_wanted`, `_Tables`, `_is_entity`, `_entity_targets`, and the passes `_table_edges`, `_entity_has_edges` | 270 |

Under these rules, three things differ from the issue's table: `route_key` is in core rather than `_routes`, `_Cand` and
`_Plan` are in `_script` rather than core, and the `ns:` and `impl:` key helpers are in core rather than `_jvm`.

`graph_resolve_script.py` is the only module over 700 lines. The issue keeps the two languages together, because they
share `ScriptScope`, and asks only that *most* modules are under 700.

**Imports between the modules** (all of them):

```
core    → none of the others
jvm     → core
go      → core
domain  → core
razor   → core, jvm          (TypeScope, _Flow)
routes  → core, jvm          (_Flow, in _handlers' annotation only)
script  → core, routes       (_handlers)
graph_resolve → all seven
```

### 3. The facade's re-exports

| Importer | Names |
|---|---|
| `graph_build.py:105` | `Resolved`, `derived_keys`, `derived_wants`, `file_node`, `provided`, `resolve`, `resolved_calls`, `wanted` |
| `graph_walk.py:16` | `HANDLER_WINDOW`, `INHERIT_DEPTH` |
| `graph_backlog.py:17` | `graph_resolve.file_node` |

These imports don't change. `graph_resolve.py` gets an `__all__` with exactly these ten names. Lint rule F401 would
otherwise reject the two constants, which the facade doesn't read, and a new `noqa` isn't allowed. Other engine modules
already use `__all__` this way.

### 4. Docstrings and comments

The text moves as it is. Each new module's docstring starts with one line saying what the module holds, followed by its
section of today's docstring:

| Today's section (lines) | Goes to |
|---|---|
| Overview, ids and values, contract files, manifest links, the accepted gap (1–29, 61–63, 233–236) | `graph_resolve.py` |
| Java and C#, the `MAX_LOOKUPS` budget, C# code edges (31–46, 85–116, 137–139), except the `handled_by` bullet | `_jvm` |
| Go (48–59) | `_go` |
| Constants and wrappers, HTTP, the `handled_by` bullet (90–94), MVC conventions, messages and gRPC (65–83, 118–123, 220–231) | `_routes` |
| Views and Razor (125–135) | `_razor` |
| TypeScript and JavaScript, the name fallback, Python (141–218) | `_script` |

- `_domain` has no section today, so its docstring is the one line. `_core` is the same.
- The facade's docstring also lists the seven modules, one line each, and its last line (what it imports) is corrected.
- A phrase that points at text now in another file ("the lookup order above") names that module instead.
- The comment above a constant or a group of functions moves with it.
- `graph_http_go.py:10` names `graph_resolve.go_binding` in its docstring. It becomes `graph_resolve_go.go_binding`.

### 5. Existing tests

A test imports each name from the module that defines it. No assertion, input or expected value changes.

A patch on a re-exported name has no effect on the module that reads it, so each patch targets the reader:

| Patch today | Name | New target |
|---|---|---|
| `test_graph_resolve.py:595` | `proto_candidates` | `graph_resolve` (unchanged, its only reader stays there) |
| `test_graph_resolve.py:735` | `match` | `graph_resolve_routes` |
| `test_graph_resolve.py:754`, `767`, `769` | `MAX_HTTP_WORK` | `graph_resolve_routes` |
| `test_graph_resolve_k9.py:609` | `expand_convention` | `graph_resolve_routes` |
| `test_graph_resolve_consts.py:132` | `CONST_LOOKUPS` | `graph_resolve_routes` |
| `test_graph_resolve_consts.py:141` | `MAX_CALLS` | `graph_resolve_routes` |
| `test_graph_resolve_node.py:422` | `MAX_LOOKUPS` | `graph_resolve_core` |

`test_graph_file_edges.py` looks passes up with `getattr(graph_resolve, name)`. That still works for every pass, because
`resolve` calls them all. It fails for `_is_entity` and `_entity_targets`, which only `_entity_has_edges` uses, so the
test looks those two up on `graph_resolve_domain`.

### 6. The guard test (D3)

A new file, `agentflow/tests/test_graph_resolve_split.py`, reads the source of every `agentflow/graph_resolve*.py` and
checks three rules:

1. each file is under 1,000 lines;
2. `graph_resolve_core.py` imports no other `graph_resolve*` module;
3. the imports among these modules have no cycle. An import inside a function counts, and so does one of the facade.

It finds the files by pattern, so a module added later is checked too. Each failure message names the file and the rule.

### 7. Docs, changelog, version

- `ARCHITECTURES.md` §5: a row for each new module, with the `graph_resolve.py` row (line 369) cut to what the facade
  does. Line 384 says `graph_resolve_routes.resolved_calls` (the issue's `:381` is this line).
- `docs/specs/agentflow-knowledge-graph-k3a.md:60` (`_script_plan`) and `-k3c.md:644`, `:667` (`MAX_HTTP_WORK`) name the
  new modules. The other `graph_resolve.<name>` references in the five specs the issue lists (k1b, k3a, k3b, k3c, k9b)
  still resolve. `docs/proposals/` and `docs/plans/` are records and don't change.
- `docs/large-files.md`: the `graph_resolve.py` row goes and the rest are renumbered.
- `CHANGELOG.md`: one line under `Changed`. The version goes to the next minor (`3.86`, unless `main` has moved on) in
  `pyproject.toml` and `pack.ENGINE_VERSION`.

## Contracts

### Contracts this module provides

The module has no route, message or stored data model. Its contracts are between Python modules.

- **C1: the facade.** `agentflow.graph_resolve.__all__` is exactly these ten names. Each keeps its signature, value and
  behaviour:

  | Name | Signature or value | Defined in |
  |---|---|---|
  | `resolve` | `(repo_id: str, path: str, facts: Facts, index: Index, *, coarse: bool = False, notes: list[str] \| None = None, resolved: Resolved \| None = None) -> tuple[list[Node], list[Edge]]` | facade |
  | `provided` | `(path: str, facts: Facts \| None) -> frozenset[str]` | facade |
  | `wanted` | `(path: str, facts: Facts) -> frozenset[str]` | facade |
  | `derived_keys` | `(path: str, facts: Facts, index: Index) -> frozenset[str]` | facade |
  | `derived_wants` | `(path: str, facts: Facts, index: Index, resolved: Resolved \| None = None) -> frozenset[str]` | facade |
  | `file_node` | `(repo_id: str, path: str, lang: str \| None) -> Node` | facade |
  | `resolved_calls` | `(path: str, facts: Facts, index: Index) -> Resolved` | `_routes` |
  | `Resolved` | frozen dataclass: `calls: tuple[Call, ...]`, `unresolved: int`, `no_client: int = 0` | `_routes` |
  | `HANDLER_WINDOW` | `3` | `_routes` |
  | `INHERIT_DEPTH` | `4` | `_core` |

  A re-export is the same object as the one in the defining module, never a wrapper or a copy. For every input, `resolve`
  makes the same sequence of `add` calls and node writes as today, appends the same `notes`, and makes the same `index`
  lookups in the same order with the same budget use. The facade also imports the other names it calls, such as the
  passes. They can be read as `graph_resolve.<name>`, but they aren't in `__all__` and no engine module may rely on them.
- **C2: the module boundary.** No engine module outside `graph_resolve*.py` imports a `graph_resolve_<family>` module or
  `graph_resolve_core`. Tests may.
- **C3: the import direction** in section 2. #212 and #213 can rely on it. These imports are plain top-level
  `from agentflow.graph_resolve_<x> import <names>` statements. That includes the one that only an annotation needs
  (`_Flow` in `_routes`): it isn't put under `TYPE_CHECKING`. No module behind the facade imports `graph_resolve`. The
  guard test recognises every form of import: `from agentflow.graph_resolve_x import n`,
  `from agentflow import graph_resolve_x` and `import agentflow.graph_resolve_x`.
- **C4: what the modules take from each other.** These are all the names that cross a boundary between the modules behind
  the facade. Each keeps today's signature (#209's C2 to C4 give those of `_FileEdges`, the passes and `_run_passes`):

  | Importer | From | Names |
  |---|---|---|
  | `_jvm` | `_core` | `Index`, `MAX_IMPL_FILES`, `MAX_SAME_NAME`, `_FileEdges`, `_Lookups`, `_METHODS`, `_Spent`, `_abstract_types`, `_climb`, `_defs_by_name`, `_hit`, `_impl_key`, `_ns_key`, `_own_namespaces`, `_short`, `enclosing_type` |
  | `_go` | `_core` | `Index`, `MAX_SAME_NAME`, `_Lookups`, `_Spent`, `_directories`, `_hit`, `_lookup`, `_normalise`, `_package_key`, `_provider` |
  | `_domain` | `_core` | `Index`, `MAX_SAME_NAME`, `_FileEdges`, `_Lookups`, `_Spent`, `_short` |
  | `_razor` | `_core` | `Index`, `_FileEdges`, `_Lookups`, `_METHODS`, `_Spent`, `_basename`, `_directories`, `_ns_key`, `_own_namespaces`, `_provider`, `route_key` |
  | `_razor` | `_jvm` | `TypeScope`, `_Flow` |
  | `_routes` | `_core` | `Index`, `MAX_SAME_NAME`, `_FileEdges`, `_METHODS`, `_Spent`, `_innermost`, `enclosing_type`, `route_key` |
  | `_routes` | `_jvm` | `_Flow` |
  | `_script` | `_core` | `Index`, `MAX_IMPL_FILES`, `MAX_SAME_NAME`, `_FileEdges`, `_Lookups`, `_METHODS`, `_abstract_types`, `_climb`, `_defs_by_name`, `_directories`, `_hit`, `_impl_key`, `_innermost`, `_lookup`, `_normalise`, `_provider`, `_short`, `enclosing_type`, `route_key` |
  | `_script` | `_routes` | `_handlers` |

- **C5: `Index`** (in `_core`) keeps its two methods, `providers(self, key: str) -> Sequence[str]` (sorted) and
  `facts(self, path: str) -> Facts | None`. An index may also have a `conv_cache` dict, which `convention_routes` reads
  with `getattr(index, "conv_cache", None)` and fills. It stays optional and outside the protocol. `graph_build`'s index
  matches `Index` by shape and doesn't import it.

### Contracts this module needs

- #209's `_FileEdges`, `_run_passes` and passes, as they are on `main`.
- The names today's file imports from `graph_model`, `graph_bind`, `graph_http`, `graph_pages_csharp` and `graph_select`.
  No new dependency.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve_split.py agentflow/tests/test_graph_file_edges.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_resolve_k9.py agentflow/tests/test_graph_resolve_k9c.py agentflow/tests/test_graph_resolve_node.py agentflow/tests/test_graph_resolve_jvm.py agentflow/tests/test_graph_resolve_go.py agentflow/tests/test_graph_resolve_consts.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_domain_k9e.py agentflow/tests/test_graph_model.py agentflow/tests/test_graph_build.py agentflow/tests/test_graph_walk.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
git diff --exit-code -- agentflow/tests/fixtures/
```

## Project structure

```
agentflow/graph_resolve.py                     → the facade
agentflow/graph_resolve_{core,jvm,razor,script,go,routes,domain}.py → new
agentflow/graph_http_go.py                     → one name in its docstring
agentflow/tests/test_graph_resolve_split.py    → the guard test (new)
agentflow/tests/test_graph_resolve*.py, test_graph_file_edges.py,
  test_graph_domain_k9e.py, test_graph_model.py → imports, lookups and patch targets only
ARCHITECTURES.md, docs/large-files.md, docs/specs/agentflow-knowledge-graph-k3a.md, -k3c.md → references
CHANGELOG.md, pyproject.toml, agentflow/pack.py → changelog line and version
```

## Code style

A family module imports by name, as the engine does today, and underscore names are fine between these modules (D1):

```python
"""Go's keys, import targets and references for `graph_resolve`: by directory, inside a module of this repository.

Go resolves by directory. A `go.mod` provides `pkg:go/<module>`; a non-test Go file provides ...
"""
from __future__ import annotations

from agentflow.graph_resolve_core import MAX_SAME_NAME, Index, _directories, _hit, _Lookups, _lookup, _provider, _Spent
```

## Testing strategy

- **The existing graph tests** prove the behaviour. They pass with only the edits of section 5, and the fixtures
  (`explain/*.txt` included) don't change.
- **The move is checked once, during the build.** Parse `graph_resolve.py` at the fork commit and the eight files after the
  split, and compare: every top-level function, class and constant appears exactly once, with identical source text. This is
  a check to run and report, not a test to keep.
- **The guard test** (section 6) keeps the three rules true afterwards.
- **`test_invariants.py`** shows that each new module is reached from `flow.py` and imports only the stdlib and `yaml`,
  with no new suppression marker.

## Boundaries

- **Always:** move a definition with its docstring and comments, unedited. Run the touched tests and
  `uvx ruff@0.17.4 check .`. Bump the version with a changelog line.
- **Ask first:** placing a name against the rules of section 1. Adding a name to the facade's `__all__`. Any edit to a
  moved body.
- **Never:** change a key, edge, confidence, limit, note or pass order. Rename a name. Merge passes (#212) or change the
  lookup budget (#213). Change a test's assertions or a fixture. Import one of these modules from the parser worker. Add
  a third-party import, a project string, a `noqa`, a `type: ignore` or a `pragma: no cover`.

## Success criteria

- [ ] Every `agentflow/graph_resolve*.py` is under 1,000 lines, and all but `graph_resolve_script.py` are under 700.
- [ ] `graph_resolve_core.py` imports none of the others, there is no import cycle, and the new guard test checks both
      rules and the size limit.
- [ ] The one-time comparison finds every top-level definition exactly once, with its source text unchanged.
- [ ] `graph_build.py`, `graph_walk.py` and `graph_backlog.py` are unchanged.
- [ ] The existing graph tests pass, and their diff has only imports, lookups and patch targets.
- [ ] `test_invariants.py` and `test_portability.py` pass, and `agentflow/tests/fixtures/` is unchanged.
- [ ] `ARCHITECTURES.md` §5 has a row for each new module and names `graph_resolve_routes.resolved_calls`.
- [ ] Every `graph_resolve.<name>` in the k1b, k3a, k3b, k3c and k9b specs resolves.
- [ ] `docs/large-files.md` no longer lists `graph_resolve.py`.
- [ ] The version is bumped in both places with a `CHANGELOG.md` entry, and `test_packaging.py` passes.
- [ ] `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Out of scope (deferred)

- Merging the duplicated `binds` and implementation passes: #212.
- The lookup budget: #213.
- Splitting Python from TypeScript and JavaScript: they share `ScriptScope`, and the file is under the limit.
- Public names for the shared helpers (D1).
- The other large files, such as `graph_walk.py` and `graph_store.py`.

## Decisions

| # | Decision |
|---|---|
| D1 | Every name stays exactly as it is, leading underscore included, so the diff is a pure move. Engine modules already import underscore names from a sibling. (idea q1, answer A) |
| D2 | A helper that two or more of the modules behind the facade use, and that needs nothing from a language family, goes to `graph_resolve_core.py`. Anything else stays with its family, and families may import each other without a cycle. (idea q2, answer A) Rule 2 of section 1 is derived from it: it covers helpers that the facade shares with core or with one module, where any other place would be a cycle or an unrelated family. |
| D3 | One new test file checks the size limit, core's imports and the absence of a cycle. The issue's "only imports and monkeypatch targets" applies to the existing tests. (idea q3, answer A) |
| D4 | The facade re-exports through `__all__`, which passes lint without a `noqa`. Derived from CLAUDE.md "Commands" (no new `noqa`). |

## Open Questions

None. The run's idea questions q1–q3 were answered before this draft (D1–D3).

**Resolved (2026-12-17, API review)**

1. The module has no route, message or stored data model, and no other spec names `issue-210` in its "Contracts this
   module needs" (checked over `docs/specs/`). Section 2's placement was checked by AST against `graph_resolve.py` at
   `3609518f`: every top-level name is placed exactly once, the imports are exactly those listed and have no cycle, and
   each patch target in section 5 is the module that reads the name. The contracts were then made exact without a new
   decision: the ten facade signatures (C1), the import forms (C3), the names that cross each boundary (C4) and `Index`
   with its optional `conv_cache` (C5). No decision record is affected.

## Next step

A human approves this spec (`Status: proposed` → `approved`), then `writing-plans`.
