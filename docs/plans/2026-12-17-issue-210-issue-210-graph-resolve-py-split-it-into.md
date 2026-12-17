# graph_resolve.py: one module per language family — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Split `agentflow/graph_resolve.py` (3,141 lines) into a facade and seven modules, each under 1,000 lines, with no behaviour change.

**Architecture:** A pure move. `graph_resolve.py` stays the only one of these modules the rest of the engine imports. Behind it sit `graph_resolve_core.py` (shared helpers) and one module per family: `_jvm`, `_go`, `_domain`, `_razor`, `_routes`, `_script`. Modules are extracted in import order, so every task leaves a working, lint-clean tree without a cycle.

**Tech Stack:** Python 3.12, stdlib only, pytest, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-issue-210.md` (Design 1–7, Contracts C1–C5, Boundaries, Success criteria).

## Global Constraints

- Every function, class and constant keeps its name (leading underscore included), body, docstring, decorators and comments, byte for byte. If a body seems to need an edit, stop and report it.
- No key, edge, confidence, limit, note or pass order changes. Don't merge passes (#212) or change the lookup budget (#213).
- Sibling imports are plain top-level `from agentflow.graph_resolve_<x> import <names>`; never under `TYPE_CHECKING`, never inside a function. No module behind the facade imports `graph_resolve`.
- `graph_build.py`, `graph_walk.py` and `graph_backlog.py` don't change. No engine module outside `graph_resolve*.py` imports one of the new modules.
- Existing tests change only in imports, lookups and patch targets: no assertion, input or expected value. `agentflow/tests/fixtures/` doesn't change.
- No `noqa`, `type: ignore`, `pragma: no cover`, third-party import or project string.
- Every `agentflow/graph_resolve*.py` ends under 1,000 lines, and all but `graph_resolve_script.py` under 700.
- `uvx ruff@0.17.4 check .` prints `All checks passed!` after every task.

## Review Focus

1. **A patch that no longer reaches its reader.** A test that patches a limit on the facade, while the reader is in another module, tests nothing. Each task moves the patch with the reader; the patched tests assert the cut, so a wrong target fails (Tasks 1 and 4).
2. **A module imported on its own, first, in a fresh process.** It must load whatever the import order. `test_no_import_cycle` (Task 1) pins the cause, and Task 5 imports each module in its own process.
3. **A re-export removed as "unused".** The facade doesn't read `HANDLER_WINDOW` or `INHERIT_DEPTH`, but `graph_walk` needs them. `__all__` (Task 1) keeps them, `test_graph_walk.py` imports them, and Task 5 checks the ten names and their identity.
4. **An index with no `conv_cache`.** `convention_routes` must still read it with `getattr(..., None)`. The `Idx` test index has none, so `test_graph_resolve_k9.py` covers it (Task 4).
5. **A cycle hidden in a function body.** The next contributor may add a lazy import. Task 1's `test_a_cycle_is_named` covers an import inside a function and one that goes through the facade.

---

## File Structure

| File | Responsibility | Interface (who imports it) |
|---|---|---|
| `agentflow/graph_resolve.py` | Facade: overview docstring, key functions, `resolve`, the passes no family owns | `__all__`: the ten names of C1 (`graph_build`, `graph_walk`, `graph_backlog`) |
| `agentflow/graph_resolve_core.py` | `Index`, path and key helpers, provider choice, lookup budget, `_FileEdges` | all the others |
| `agentflow/graph_resolve_jvm.py` | Java and C#: namespace keys, `TypeScope`, `_Flow`, their passes | facade; `_razor` (`TypeScope`, `_Flow`); `_routes` (`_Flow`) |
| `agentflow/graph_resolve_go.py` | Go keys, import targets, references | facade |
| `agentflow/graph_resolve_domain.py` | Tables and entities: keys and passes | facade |
| `agentflow/graph_resolve_razor.py` | Views and Razor files | facade |
| `agentflow/graph_resolve_routes.py` | Routes, constants and wrappers, HTTP/message/gRPC calls, `handled_by` | facade; `_script` (`_handlers`) |
| `agentflow/graph_resolve_script.py` | TypeScript, JavaScript and Python | facade |
| `agentflow/tests/test_graph_resolve_split.py` | Guard: size, core's imports, no cycle (D3) | – |

Task order follows the imports: core → jvm → go, domain, razor → routes → script. Every move task edits `graph_resolve.py`, so none can be built in parallel.

`agentflow/pack.py` changes by one version constant (Task 6). It is a security overlay path, so the overlay's review runs; there is no security-relevant change to plan for.

---

### Task 1: `graph_resolve_core.py`, `__all__` and the guard test

**Depends on:** none

**Files:**
- Create: `agentflow/graph_resolve_core.py`, `agentflow/tests/test_graph_resolve_split.py`
- Modify: `agentflow/graph_resolve.py`
- Test: `agentflow/tests/test_graph_resolve_go.py`, `agentflow/tests/test_graph_resolve_jvm.py`, `agentflow/tests/test_graph_resolve_k9.py`, `agentflow/tests/test_graph_resolve_k9c.py`, `agentflow/tests/test_graph_resolve_node.py` (imports and patch targets only)

**Interfaces:**
- Consumes: `agentflow.tests.test_invariants._imports(text: str, names: set[str]) -> list[Import]`; `Import.siblings` is a tuple of file names such as `"graph_resolve_go.py"`. It already reads every import form, function bodies included.
- Produces: `agentflow.graph_resolve_core` with these 29 names, unchanged: `Index`, `_normalise`, `_directories`, `_basename`, `_shared`, `_choose`, `_provider`, `_Spent`, `_Lookups`, `_FileEdges`, `_kind_of`, `_defs_by_name`, `_lookup`, `_hit`, `enclosing_type`, `_climb`, `_innermost`, `_abstract_types`, `_short`, `_impl_key`, `_ns_key`, `_own_namespaces`, `_package_key`, `route_key`, `MAX_SAME_NAME`, `MAX_LOOKUPS`, `MAX_IMPL_FILES`, `INHERIT_DEPTH`, `_METHODS`.
- Produces: `graph_resolve.__all__`, exactly the ten names of step 5.
- Produces, in the guard test: `_sources() -> dict[str, str]` (file name → text of each `agentflow/graph_resolve*.py`, by glob), `_siblings(sources) -> dict[str, set[str]]`, `_core_hits(sources) -> list[str]`, `_cycle_hits(sources) -> list[str]`.

- [x] **Step 1: Write the guard test** `agentflow/tests/test_graph_resolve_split.py`. Use `graphlib.TopologicalSorter` for the cycle (`CycleError.args[1]` is the path). Each message names the file or files and the rule.

```python
CORE = "graph_resolve_core.py"

def test_core_imports_no_sibling():
    sources = _sources()
    assert CORE in sources
    assert _core_hits(sources) == []

def test_no_import_cycle():
    assert _cycle_hits(_sources()) == []

@pytest.mark.parametrize("line", [
    "from agentflow.graph_resolve_go import go_target",
    "from agentflow import graph_resolve_go",
    "import agentflow.graph_resolve_go",
    "def f():\n    from agentflow.graph_resolve_go import go_target",
])
def test_core_rule_sees_every_import_form(line):
    [hit] = _core_hits({CORE: line, "graph_resolve_go.py": ""})
    assert CORE in hit and "graph_resolve_go.py" in hit

def test_a_cycle_is_named():
    [hit] = _cycle_hits({"graph_resolve.py": "from agentflow.graph_resolve_go import go_target",
                         "graph_resolve_go.py": "def f():\n    from agentflow.graph_resolve import resolve"})
    assert "graph_resolve.py" in hit and "graph_resolve_go.py" in hit

def test_a_shared_import_is_no_cycle():
    core = "from agentflow.graph_resolve_core import Index"
    assert _cycle_hits({"graph_resolve.py": core + "\nfrom agentflow.graph_resolve_go import go_target",
                        "graph_resolve_go.py": core, CORE: ""}) == []
```

- [x] **Step 2: Point the existing tests at core.** These five files read `MAX_LOOKUPS`, which the facade stops importing, so they must change now. Each one takes every core name it uses from core. The other files that use core names change in the task that already edits them (Tasks 3, 4 and 6); until then they still work through the facade. Line numbers are today's.

| Test file | Edit |
|---|---|
| `test_graph_resolve_go.py:9`, `:306` | `MAX_SAME_NAME`, `MAX_LOOKUPS` from core |
| `test_graph_resolve_jvm.py:6`, `:293` | `MAX_SAME_NAME`, `MAX_LOOKUPS` from core |
| `test_graph_resolve_k9.py:12` | `INHERIT_DEPTH`, `MAX_LOOKUPS`, `MAX_SAME_NAME`, `enclosing_type` from core |
| `test_graph_resolve_k9c.py:24`, `:321`, `:402` | `_Lookups`, `MAX_SAME_NAME`, `MAX_LOOKUPS` from core |
| `test_graph_resolve_node.py:5`, `:7`, `:422`, `:508` | `MAX_SAME_NAME`, `_Lookups` from core; patch and read `graph_resolve_core.MAX_LOOKUPS`; import `graph_resolve_core` in place of `graph_resolve` |

- [x] **Step 3: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve_split.py agentflow/tests/test_graph_resolve_node.py --import-mode=prepend -q`
Expected: `test_core_imports_no_sibling` fails on `CORE in sources`; `test_graph_resolve_node.py` fails to import `agentflow.graph_resolve_core`.

- [x] **Step 4: Create `agentflow/graph_resolve_core.py`.** Docstring: one line saying it holds the helpers that two or more of the `graph_resolve_*` modules share. Then `from __future__ import annotations`, the imports, and these lines of `git show 3609518f:agentflow/graph_resolve.py`, in this order:
  262–263, 271, 273, 289, 296–305, 326–342, 378–385, 916–917, 924–932, 1032–1049, 1128–1129, 1288–1400, 1482–1487, 1496–1500, 1549–1562, 1636–1649, 1783–1809, 2374–2381. The banners `# --- choosing a provider ---` (1285) and `# --- edges ---` (1546) go with them.
  - Copy by line range with a throwaway `python -c` script; retyping 3,000 lines risks a silent change. Remove the definitions from `graph_resolve.py` by name (the line numbers shift after the first cut).
  - Imports: `Callable`, `Mapping`, `Sequence`; `Protocol`; `is_abstract_type`, `python_abstract` (`graph_bind`); `Def`, `Edge`, `Facts`, `Node`, `Ref`, `Route`, `node_id` (`graph_model`); `language` (`graph_select`).

- [x] **Step 5: Update the facade's imports.** `graph_resolve.py` imports from core every core name its remaining code uses, plus `INHERIT_DEPTH`; ruff's F821 and F401 name what is missing or left over. After the imports add:

```python
__all__ = ["HANDLER_WINDOW", "INHERIT_DEPTH", "Resolved", "derived_keys", "derived_wants", "file_node", "provided", "resolve",
           "resolved_calls", "wanted"]
```

  The `check-loc` hook refuses a single Write or Edit that grows a file over 1,000 lines, so remove the moved code before adding the imports.

- [x] **Step 6: Check that nothing was lost or changed**

Run:
```bash
uv run --no-project python -c '
import glob, subprocess
from collections import Counter
old = subprocess.run(["git", "show", "3609518f:agentflow/graph_resolve.py"], capture_output=True, text=True, check=True).stdout
new = [line for f in glob.glob("agentflow/graph_resolve*.py") for line in open(f)]
print("LOST", *(Counter(old.splitlines(True)) - Counter(new)), sep="\n")'
```
Expected: after `LOST`, only lines of the old import block.

- [x] **Step 7: Run the graph tests and lint**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve_split.py agentflow/tests/test_graph_file_edges.py agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_resolve_k9.py agentflow/tests/test_graph_resolve_k9c.py agentflow/tests/test_graph_resolve_node.py agentflow/tests/test_graph_resolve_jvm.py agentflow/tests/test_graph_resolve_go.py agentflow/tests/test_graph_resolve_consts.py agentflow/tests/test_graph_domain_k9e.py agentflow/tests/test_graph_model.py agentflow/tests/test_graph_build.py agentflow/tests/test_graph_walk.py --import-mode=prepend -q`
Expected: all pass: the 818 tests of today plus the guard's.
Run: `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 8: Commit** (the runner commits): "Move graph_resolve's shared helpers into graph_resolve_core"

---

### Task 2: `graph_resolve_jvm.py`

**Depends on:** Task 1

**Files:**
- Create: `agentflow/graph_resolve_jvm.py`
- Modify: `agentflow/graph_resolve.py`
- Test: `agentflow/tests/test_graph_resolve_jvm.py` (imports only)

**Interfaces:**
- Consumes from `agentflow.graph_resolve_core`: `Index`, `MAX_IMPL_FILES`, `MAX_SAME_NAME`, `_FileEdges`, `_Lookups`, `_METHODS`, `_Spent`, `_abstract_types`, `_climb`, `_defs_by_name`, `_hit`, `_impl_key`, `_ns_key`, `_own_namespaces`, `_short`, `enclosing_type`.
- Produces `agentflow.graph_resolve_jvm` with 14 names, unchanged: `NAMESPACE_LANGS`, `_type_key`, `_namespace_wanted`, `_declaring`, `namespace_targets`, `_Types`, `_join`, `_Named`, `TypeScope`, `_namespace_reach`, `_Flow`, `_namespace_inherits_calls_edges`, `_namespace_binds_edges`, `_namespace_implementation_binds_edges`.

- [x] **Step 1: Point the test at the new module.** `test_graph_resolve_jvm.py:6`: import `namespace_targets` from `agentflow.graph_resolve_jvm`; `provided`, `resolve`, `wanted` stay on `graph_resolve`.

- [x] **Step 2: Run to verify it fails**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve_jvm.py --import-mode=prepend -q`
Expected: `ModuleNotFoundError: No module named 'agentflow.graph_resolve_jvm'`.

- [x] **Step 3: Create the module** from these lines of `git show 3609518f:agentflow/graph_resolve.py`, in this order: 261, 920–921, 1052–1066, 1586–1633, 1652–1780, 1812–1996, 2760–2829. Copy by line range with a throwaway `python -c` script, don't retype, and remove the definitions from `graph_resolve.py` by name.
  - Other imports: `Callable`, `Sequence`; `dataclass`; `ENTITY_SETS` (`graph_bind`); `Bind`, `Def`, `Facts`, `Ref` (`graph_model`).
  - Docstring: one line saying what the module holds, then the fork's docstring lines 31–46, 85–89, 95–116 and 137–139, moved out of the facade's. Lines 90–94 (the `handled_by` bullet) stay in the facade until Task 4.
  - Reword only these pointers: "(TypeScript and JavaScript are read below)" at 96 and 114 → "(TypeScript and JavaScript are in `graph_resolve_script`)"; "(the accepted gap below)" at 116 → "(the accepted gap in `graph_resolve`)"; after "Five edge kinds are made on top of it" at 86 add "(`handled_by` is described in `graph_resolve_routes`)".

- [x] **Step 4: Update the facade's imports** from core and `graph_resolve_jvm`; ruff's F821 and F401 name what to add and drop. Remove the moved code before adding imports: the `check-loc` hook refuses a single edit that grows a file over 1,000 lines.

- [x] **Step 5: Check that nothing was lost or changed**

Run:
```bash
uv run --no-project python -c '
import glob, subprocess
from collections import Counter
old = subprocess.run(["git", "show", "3609518f:agentflow/graph_resolve.py"], capture_output=True, text=True, check=True).stdout
new = [line for f in glob.glob("agentflow/graph_resolve*.py") for line in open(f)]
print("LOST", *(Counter(old.splitlines(True)) - Counter(new)), sep="\n")'
```
Expected: only lines of the old import block and the docstring lines reworded in step 3.

- [x] **Step 6: Run the touched tests and lint**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve_split.py agentflow/tests/test_graph_file_edges.py agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_resolve_k9.py agentflow/tests/test_graph_resolve_jvm.py agentflow/tests/test_graph_domain_k9e.py agentflow/tests/test_graph_build.py --import-mode=prepend -q`
Expected: all pass.
Run: `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 7: Commit** (the runner commits): "Move Java and C# resolution into graph_resolve_jvm"

---

### Task 3: `graph_resolve_go.py`, `graph_resolve_domain.py` and `graph_resolve_razor.py`

**Depends on:** Task 2

**Files:**
- Create: `agentflow/graph_resolve_go.py`, `agentflow/graph_resolve_domain.py`, `agentflow/graph_resolve_razor.py`
- Modify: `agentflow/graph_resolve.py`, `agentflow/graph_http_go.py` (docstring, line 10)
- Test: `agentflow/tests/test_graph_resolve_go.py`, `agentflow/tests/test_graph_domain_k9e.py`, `agentflow/tests/test_graph_file_edges.py` (imports and lookups only)

**Interfaces:**
- Consumes from `agentflow.graph_resolve_core`:
  - go: `Index`, `MAX_SAME_NAME`, `_Lookups`, `_Spent`, `_directories`, `_hit`, `_lookup`, `_normalise`, `_package_key`, `_provider`
  - domain: `Index`, `MAX_SAME_NAME`, `_FileEdges`, `_Lookups`, `_Spent`, `_short`
  - razor: `Index`, `_FileEdges`, `_Lookups`, `_METHODS`, `_Spent`, `_basename`, `_directories`, `_ns_key`, `_own_namespaces`, `_provider`, `route_key`
- Consumes from `agentflow.graph_resolve_jvm` (razor only): `TypeScope`, `_Flow`.
- Produces, unchanged:
  - go (11): `MAX_GO_SEGMENTS`, `_GO_PLAIN`, `_GO_VERSION`, `_go_test`, `_godir_key`, `_go_def_key`, `_go_segments`, `go_binding`, `go_target`, `_go_wanted`, `_go_reach`
  - domain (20): `TABLE_KEY`, `MODEL_KEY`, `ENTITY_KEY` (one tuple assignment), `ENTITY_LANGS`, `_SNAKE`, `table_key`, `model_key`, `entity_key`, `snake`, `_convention_tables`, `_own_class`, `_entity_wires`, `_own_tables`, `_domain_provided`, `_domain_wanted`, `_Tables`, `_is_entity`, `_entity_targets`, `_table_edges`, `_entity_has_edges`
  - razor (9): `RAZOR_IMPORTS`, `_PAGE_HANDLER`, `view_files`, `_razor_area`, `_tag_controller`, `_razor_imports`, `_razor_wanted`, `_view_renders_edges`, `_razor_edges`

- [x] **Step 1: Point the tests at the new modules.**

| Test file | Edit |
|---|---|
| `test_graph_resolve_go.py:9`, `:294` | `go_binding`, `go_target`, `MAX_GO_SEGMENTS` from `graph_resolve_go` |
| `test_graph_domain_k9e.py:19` | `entity_key`, `model_key`, `snake`, `table_key` from `graph_resolve_domain` |
| `test_graph_file_edges.py`, `test_closure_is_lifted` and `test_is_entity_caches_in_the_given_dict` | look `_is_entity` and `_entity_targets` up on `graph_resolve_domain`; every other pass stays on `graph_resolve` |
| `test_graph_file_edges.py:9` | `MAX_SAME_NAME`, `_FileEdges`, `_kind_of`, `_Spent` from `graph_resolve_core`; `_run_passes` stays on `graph_resolve` |

- [x] **Step 2: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve_go.py agentflow/tests/test_graph_domain_k9e.py agentflow/tests/test_graph_file_edges.py --import-mode=prepend -q`
Expected: import errors for `graph_resolve_go` and `graph_resolve_domain`. No test imports a Razor name directly; the Razor tests in `test_graph_resolve_k9.py` cover it through `resolve`.

- [x] **Step 3: Create the three modules** from these lines of `git show 3609518f:agentflow/graph_resolve.py`, each in this order. Copy by line range with a throwaway `python -c` script, don't retype, and remove the definitions from `graph_resolve.py` by name.

| Module | Code lines | Docstring after its one-line summary | Other imports |
|---|---|---|---|
| `_go` | 264, 292–293, banner 849, 852–913, 2430–2493 | 48–59 | `re`; `Sequence`; `Def`, `Facts`, `Import`, `Ref`, `module` (`graph_model`) |
| `_domain` | banner 935, 938–1029, 1412–1476, 2639–2694, 2729–2757 | none: one line only | `re`; `Callable`, `Collection`; `Facts`, `JS_LANGS`, `Node`, `PRISMA_PREFIX`, `node_id` (`graph_model`) |
| `_razor` | 290–291, 1069–1125, 2832–2888 | 125–135 | `re`; `replace`; `Facts`, `Import`, `Wire`, `node_id` (`graph_model`); `controller_paths`, `view_paths` (`graph_pages_csharp`) |

  - The docstring lines leave the facade's docstring. Reword one pointer, at 134–135: "is the accepted gap's kind" → "is of the kind of the accepted gap in `graph_resolve`".
  - `graph_http_go.py:10`: `graph_resolve.go_binding` → `graph_resolve_go.go_binding`. The worker still doesn't import it.

- [x] **Step 4: Update the facade's imports**; ruff's F821 and F401 name what to add and drop. Remove the moved code before adding imports: the `check-loc` hook refuses a single edit that grows a file over 1,000 lines.

- [x] **Step 5: Check that nothing was lost or changed**

Run:
```bash
uv run --no-project python -c '
import glob, subprocess
from collections import Counter
old = subprocess.run(["git", "show", "3609518f:agentflow/graph_resolve.py"], capture_output=True, text=True, check=True).stdout
new = [line for f in glob.glob("agentflow/graph_resolve*.py") for line in open(f)]
print("LOST", *(Counter(old.splitlines(True)) - Counter(new)), sep="\n")'
```
Expected: only lines of the old import block and docstring lines that Task 2 or step 3 reworded (the `graph_resolve_jvm` and Razor pointers).

- [x] **Step 6: Run the touched tests and lint**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve_split.py agentflow/tests/test_graph_file_edges.py agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_resolve_k9.py agentflow/tests/test_graph_resolve_go.py agentflow/tests/test_graph_domain_k9e.py agentflow/tests/test_graph_build.py --import-mode=prepend -q`
Expected: all pass.
Run: `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 7: Commit** (the runner commits): "Move Go, domain and Razor resolution into their own modules"

---

### Task 4: `graph_resolve_routes.py`

**Depends on:** Task 3

**Files:**
- Create: `agentflow/graph_resolve_routes.py`
- Modify: `agentflow/graph_resolve.py`
- Test: `agentflow/tests/test_graph_resolve.py`, `agentflow/tests/test_graph_resolve_k9.py`, `agentflow/tests/test_graph_resolve_consts.py` (imports, lookups and patch targets only)

**Interfaces:**
- Consumes from `agentflow.graph_resolve_core`: `Index`, `MAX_SAME_NAME`, `_FileEdges`, `_METHODS`, `_Spent`, `_innermost`, `enclosing_type`, `route_key`. From `agentflow.graph_resolve_jvm`: `_Flow` (an annotation in `_handlers`; still a plain top-level import).
- Produces `agentflow.graph_resolve_routes` with 32 names, unchanged: `CONST_LOOKUPS`, `MAX_HTTP_WORK`, `HANDLER_WINDOW`, `CONVENTION_FILES_MAX`, `CONVENTION_WORK_MAX`, `CONV_KEY`, `_http_routes`, `convention_routes`, `_family`, `_const_key`, `_wrap_key`, `_site_keys`, `_site_wants`, `Resolved`, `_texts`, `_Sites`, `resolved_calls`, `_http_calls`, `_rpc_parts`, `_fold`, `_grpcm`, `_msg_calls`, `_code_rpc`, `_Routes`, `_rpc_shadows`, `_handlers`, `_last`, `_route_table`, `_call_targets`, `_call_references_edges`, `_keyed_call_edges`, `_handled_by_edges`.

- [x] **Step 1: Point the tests at the new module.**

| Test file | Edit |
|---|---|
| `test_graph_resolve.py:727-743`, `:748-754`, `:759-769` | patch `match` and patch or read `MAX_HTTP_WORK` on `graph_resolve_routes` |
| `test_graph_resolve.py:583-595` | unchanged: `proto_candidates` is read by `wanted`, in the facade |
| `test_graph_resolve_k9.py:12`, `:606-618` | `CONVENTION_FILES_MAX`, `HANDLER_WINDOW`, `convention_routes`, `CONVENTION_WORK_MAX` from, and the `expand_convention` patch on, `graph_resolve_routes` |
| `test_graph_resolve_consts.py:8`, `:11`, `:132`, `:141` | `import agentflow.graph_resolve_routes as gr` (the `CONST_LOOKUPS` and `MAX_CALLS` patches follow); `Resolved`, `resolved_calls` from `graph_resolve_routes` |
| `test_graph_resolve_consts.py:75` | `MAX_SAME_NAME` imported from `graph_resolve_core`, in place of `gr.MAX_SAME_NAME` |

- [x] **Step 2: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_resolve_k9.py agentflow/tests/test_graph_resolve_consts.py --import-mode=prepend -q`
Expected: the import of `graph_resolve_routes` fails in each file.

- [x] **Step 3: Create the module** from these lines of `git show 3609518f:agentflow/graph_resolve.py`, in this order: 265–270, 388–439, 459–636, 654–766, 2384–2405, 2496–2561, 2611–2636, 2704–2726. Copy by line range with a throwaway `python -c` script, don't retype, and remove the definitions from `graph_resolve.py` by name.
  - Other imports: `Counter`; `Callable`, `Mapping`, `Sequence`; `dataclass`, `replace`; `chain`; from `graph_http` `CALL`, `HTTP`, `HTTP_CANDIDATES`, `MSG`, `ROUTES_PER_CALL`, `SEGMENT_LOOKUPS`, `call_template`, `code_template`, `match`, `seg_keys`, `signature`, `split_key`, `template_parts`; from `graph_model` `Call`, `CallSite`, `Def`, `Facts`, `JS_LANGS`, `MAX_CALLS`, `MSG_NAME`, `Part`, `ROUTE_METHODS`, `Route`, `node_id`, `rpc_path_ok`; `expand_convention` (`graph_pages_csharp`).
  - Docstring: one line saying what the module holds, then the fork's docstring lines 65–83, 90–94, 118–123 and 220–231, moved out of the facade's. Put one sentence before the `handled_by` bullet: "One of the code edges of `graph_resolve_jvm`, under its confidence rule:".

- [x] **Step 4: Update the facade's imports**, keeping `HANDLER_WINDOW`, `Resolved` and `resolved_calls` for `__all__`; ruff's F821 and F401 name the rest. Remove the moved code before adding imports: the `check-loc` hook refuses a single edit that grows a file over 1,000 lines.

- [x] **Step 5: Check that nothing was lost or changed**

Run:
```bash
uv run --no-project python -c '
import glob, subprocess
from collections import Counter
old = subprocess.run(["git", "show", "3609518f:agentflow/graph_resolve.py"], capture_output=True, text=True, check=True).stdout
new = [line for f in glob.glob("agentflow/graph_resolve*.py") for line in open(f)]
print("LOST", *(Counter(old.splitlines(True)) - Counter(new)), sep="\n")'
```
Expected: only lines of the old import block and docstring lines that Tasks 2 and 3 reworded (the `graph_resolve_jvm` and Razor pointers).

- [x] **Step 6: Run the touched tests and lint**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve_split.py agentflow/tests/test_graph_file_edges.py agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_resolve_k9.py agentflow/tests/test_graph_resolve_k9c.py agentflow/tests/test_graph_resolve_node.py agentflow/tests/test_graph_resolve_consts.py agentflow/tests/test_graph_build.py agentflow/tests/test_graph_walk.py --import-mode=prepend -q`
Expected: all pass.
Run: `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 7: Commit** (the runner commits): "Move route and call resolution into graph_resolve_routes"

---

### Task 5: `graph_resolve_script.py`, the size rule and the finished facade

**Depends on:** Task 4

**Files:**
- Create: `agentflow/graph_resolve_script.py`
- Modify: `agentflow/graph_resolve.py`, `agentflow/tests/test_graph_resolve_split.py`
- Test: `agentflow/tests/test_graph_resolve.py`, `agentflow/tests/test_graph_resolve_k9c.py`, `agentflow/tests/test_graph_resolve_node.py` (imports only)

**Interfaces:**
- Consumes from `agentflow.graph_resolve_core`: `Index`, `MAX_IMPL_FILES`, `MAX_SAME_NAME`, `_FileEdges`, `_Lookups`, `_METHODS`, `_abstract_types`, `_climb`, `_defs_by_name`, `_directories`, `_hit`, `_impl_key`, `_innermost`, `_lookup`, `_normalise`, `_provider`, `_short`, `enclosing_type`, `route_key`. From `agentflow.graph_resolve_routes`: `_handlers`. From the guard test: `_sources() -> dict[str, str]`.
- Produces `agentflow.graph_resolve_script` with 47 names, unchanged: the TypeScript, JavaScript and Python import plans, name fallback, `ScriptScope`, call targets, handlers and passes (the line ranges in step 4 are the full list).

- [x] **Step 1: Write the size test** in `test_graph_resolve_split.py`, with `MAX_LINES = 1000` and `_size_hits(sources) -> list[str]`:

```python
def test_every_module_is_under_the_size_limit():
    assert _size_hits(_sources()) == []

def test_the_size_rule_names_the_file():
    [hit] = _size_hits({"graph_resolve_go.py": "x = 1\n" * 1000, "graph_resolve_jvm.py": "x = 1\n" * 999})
    assert "graph_resolve_go.py" in hit and "1000" in hit
```

- [x] **Step 2: Point the tests at the new module.** From `graph_resolve_script`: `npm_package` (`test_graph_resolve.py:11`); `ScriptScope` and `fallback_name` (`test_graph_resolve_k9c.py:24`, `:494`); `NAME_FALLBACK_MAX`, `ScriptScope`, `fallback_name` (`test_graph_resolve_node.py:7`).

- [x] **Step 3: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve_split.py agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_resolve_k9c.py agentflow/tests/test_graph_resolve_node.py --import-mode=prepend -q`
Expected: the size test fails naming `graph_resolve.py`; the other three files can't import `graph_resolve_script`.

- [x] **Step 4: Create the module** from these lines of `git show 3609518f:agentflow/graph_resolve.py`, in this order: 260, 272, 274–288, 308–320, 345–361, 769–802, 1132–1218, 1565–1583, 1999–2371, 2408–2427, 2903–3059. Copy by line range with a throwaway `python -c` script, don't retype, and remove the definitions from `graph_resolve.py` by name.
  - Other imports: `Callable`, `Collection`, `Mapping`, `Sequence`; `dataclass`, `replace`; `AS_VIEW`, `ENTITY_SETS`, `MANAGERS`, `VIEW_VERBS`, `gated` (`graph_bind`); `Bind`, `Def`, `Facts`, `Import`, `JS_LANGS`, `Ref`, `Route`, `module`, `node_id` (`graph_model`); `is_test` (`graph_select`).
  - Docstring: one line saying what the module holds, then the fork's docstring lines 141–218, moved out of the facade's, with no rewording.

- [x] **Step 5: Finish the facade.**
  - Code left, in the fork's order: banner 323, 364–375, 442–456, 639–651, 805–846, 1221–1282, 1403–1409, banner 1479, 1490–1493, 1503–1543, 2564–2608, 2697–2701, 2891–2900, 3062–3141.
  - Other imports left: `Callable`, `Iterable`, `Sequence`; `replace`; `partial`; `CALL`, `HTTP`, `MSG`, `SEGMENT_LOOKUPS`, `seg_keys`, `split_key` (`graph_http`); `Def`, `Edge`, `Endpoint`, `Facts`, `JS_LANGS`, `MSG_NAME`, `Node`, `Ref`, `Route`, `SIGNATURE_MAX`, `call_want`, `gw_key`, `node_id`, `proto_candidates`, `rpc_path_ok`, `text` (`graph_model`); `is_test` (`graph_select`); and from each of the seven modules what `resolve` and the key functions call.
  - Docstring: lines 1–29, 61–63 and 233–236 stay. Add a list of the seven modules, one line each. The last line becomes: "It imports only `graph_model`, `graph_http`, `graph_select` and the seven modules above, and the parser worker does not import it."

- [x] **Step 6: Run the one-time move check, then the facade check.** Put both outputs in the step's summary. The move check compares every top-level definition, with its decorators and comments, against the fork.

Run:
```bash
uv run --no-project python -c '
import ast, subprocess
from collections import Counter
from pathlib import Path
def defs(text):
    lines, out = text.splitlines(), []
    for n in ast.parse(text).body:
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)): names = [n.name]
        elif isinstance(n, ast.Assign): names = [e.id for t in n.targets for e in (t.elts if isinstance(t, ast.Tuple) else [t])]
        else: continue
        first = min([n.lineno, *(d.lineno for d in getattr(n, "decorator_list", []))]) - 1
        while lines[first - 1].startswith("#") and not lines[first - 1].startswith("# ---"): first -= 1
        out += [(name, "\n".join(lines[first:n.end_lineno])) for name in names if name != "__all__"]
    return out
old = subprocess.run(["git", "show", "3609518f:agentflow/graph_resolve.py"], capture_output=True, text=True, check=True).stdout
files = {p.name: p.read_text() for p in sorted(Path("agentflow").glob("graph_resolve*.py"))}
new = [d for text in files.values() for d in defs(text)]
a, b = Counter(defs(old)), Counter(new)
notes = lambda texts: Counter(x for t in texts for x in t.splitlines() if x.startswith("#"))
for name, text in files.items(): print(name, len(defs(text)), "names", len(text.splitlines()), "lines")
print("missing or changed:", sorted({n for n, _ in a - b}), "extra:", sorted({n for n, _ in b - a}))
print("comments lost:", list(notes([old]) - notes(files.values())), "added:", list(notes(files.values()) - notes([old])))
print("MOVE OK" if a == b and notes([old]) == notes(files.values()) else "MOVE BROKEN", sum(b.values()))
'
```
Expected: `MOVE OK 181`, with 19 names in the facade, core 29, domain 20, go 11, jvm 14, razor 9, routes 32, script 47; every file under 700 lines except `graph_resolve_script.py` (about 850).

The facade's names, and each module imported first in a fresh process:
```bash
uv run --no-project --with pyyaml python -c '
import subprocess, sys
from agentflow import graph_resolve as g, graph_resolve_core as c, graph_resolve_routes as r
assert sorted(g.__all__) == ["HANDLER_WINDOW", "INHERIT_DEPTH", "Resolved", "derived_keys", "derived_wants", "file_node", "provided", "resolve", "resolved_calls", "wanted"]
assert g.Resolved is r.Resolved and g.resolved_calls is r.resolved_calls
assert (g.HANDLER_WINDOW, g.INHERIT_DEPTH) == (r.HANDLER_WINDOW, c.INHERIT_DEPTH) == (3, 4)
for m in ("core", "jvm", "go", "domain", "razor", "routes", "script"):
    subprocess.run([sys.executable, "-c", f"import agentflow.graph_resolve_{m}"], check=True)
print("FACADE OK")'
```
Expected: `FACADE OK`.
Run: `git grep -nE "graph_resolve_(core|jvm|go|domain|razor|routes|script)" -- "agentflow/*.py" ":!agentflow/graph_resolve*.py" ":!agentflow/tests"`
Expected: one line, the docstring of `graph_http_go.py`.

- [x] **Step 7: Run the graph tests, the invariants and lint**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve_split.py agentflow/tests/test_graph_file_edges.py agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_resolve_k9.py agentflow/tests/test_graph_resolve_k9c.py agentflow/tests/test_graph_resolve_node.py agentflow/tests/test_graph_resolve_jvm.py agentflow/tests/test_graph_resolve_go.py agentflow/tests/test_graph_resolve_consts.py agentflow/tests/test_graph_domain_k9e.py agentflow/tests/test_graph_model.py agentflow/tests/test_graph_build.py agentflow/tests/test_graph_walk.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
Expected: all pass.
Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Run: `git diff --exit-code 3609518f -- agentflow/tests/fixtures/ agentflow/graph_build.py agentflow/graph_walk.py agentflow/graph_backlog.py`
Expected: no output.

- [x] **Step 8: Commit** (the runner commits): "Move script and Python resolution into graph_resolve_script"

---

### Task 6: References, docs, changelog and version

**Depends on:** Task 5

**Files:**
- Modify: `ARCHITECTURES.md` (lines 369 and 384), `docs/large-files.md`, `docs/specs/agentflow-knowledge-graph-k3a.md` (line 60), `docs/specs/agentflow-knowledge-graph-k3c.md` (lines 644 and 667)
- Modify: `CHANGELOG.md`, `pyproject.toml` (line 7), `agentflow/pack.py` (line 27)
- Test: `agentflow/tests/test_graph_model.py` (one lookup); the packaging test is run, not changed

**Interfaces:**
- Consumes: the eight modules as Tasks 1–5 left them. Produces nothing later tasks use.

- [x] **Step 1: Bump the version in `agentflow/pack.py` only.** `ENGINE_VERSION` is `3.85`; set it to `3.86`. If `git show origin/main:pyproject.toml` already has 3.86 or later, use the next minor after it, here and below.

- [x] **Step 2: Run to verify the check fails**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q`
Expected: FAIL: `pyproject.toml` and the changelog don't have the new version.

- [x] **Step 3: Finish the version and the changelog.** Set the same version in `pyproject.toml`. In `CHANGELOG.md`, keep an empty `## [Unreleased]` and add below it:

```markdown
## [3.86] - 2026-12-17

### Changed

- `graph_resolve.py` is split into a facade and one module per language family, each under 1,000 lines; no change to the graph (#210).
```

- [x] **Step 4: Update `ARCHITECTURES.md` §5.**
  - Cut the `graph_resolve.py` row to the facade: pure; turns one file's facts into nodes and edges; names the keys a file provides and wants (`provided`, `wanted`, `derived_keys`, `derived_wants`); `resolve` runs the families' passes over a `_FileEdges` builder; edges from coarse facts are all `heuristic`; the only one of these modules the rest of the engine imports.
  - Add one row below it per module. Move the old row's details to the row that now owns them:

| Row | Says |
|---|---|
| `graph_resolve_core.py` | `Index`, the provider choice, the `MAX_LOOKUPS` budget, the edge rules (`_FileEdges`) and the key helpers shared by the families; imports none of the others |
| `graph_resolve_jvm.py` | Java and C#: `ns:` and `type:` keys, `TypeScope`, and the `inherits`, `calls`, `binds` and `stores` edges |
| `graph_resolve_go.py` | Go: `godir:` and `def:go:` keys, import targets and references by directory |
| `graph_resolve_domain.py` | Tables and entities: the table, model and entity keys and the edges between tables, models and entities |
| `graph_resolve_razor.py` | Views and Razor files: `renders`, and a Razor file's `references`, `handled_by` and `calls` |
| `graph_resolve_routes.py` | `http:`, `httpseg:`, `grpc:` and `msg:` keys; constants and wrappers (`resolved_calls`); MVC conventions; calls matched to routes with `graph_http.match` (`heuristic`, at most `ROUTES_PER_CALL`); the K9d message and gRPC wants and handler edges; `handled_by` |
| `graph_resolve_script.py` | TypeScript, JavaScript and Python: import plans, `ScriptScope`, the capped name fallback, and the `calls`, `binds`, `stores` and `handled_by` edges |

  - Line 384: `graph_resolve.resolved_calls` → `graph_resolve_routes.resolved_calls`.

- [x] **Step 5: Fix the spec references and the large-files list.**
  - `agentflow-knowledge-graph-k3a.md:60`: `graph_resolve._script_plan` → `graph_resolve_script._script_plan`.
  - `agentflow-knowledge-graph-k3c.md:644` and `:667`: `graph_resolve.MAX_HTTP_WORK` → `graph_resolve_routes.MAX_HTTP_WORK`. Leave `graph_resolve.resolve` at `:644`.
  - `docs/large-files.md`: remove the `graph_resolve.py` row and renumber the other 23 rows from 1. Change nothing else there.
  - `agentflow/tests/test_graph_model.py:785-789`: `from agentflow import graph_resolve_core` and `graph_resolve_core.route_key`, where `route_key` is defined. The file is over 1,000 lines, so it must not gain a line.
  - Leave `docs/proposals/`, `docs/plans/` and the other specs as they are.

- [x] **Step 6: Check that every reference in the five specs resolves**

Run:
```bash
uv run --no-project --with pyyaml python -c '
import importlib, re
from pathlib import Path
bad = []
for k in ("k1b", "k3a", "k3b", "k3c", "k9b"):
    for mod, name in re.findall(r"`(graph_resolve\w*)\.(\w+)", Path(f"docs/specs/agentflow-knowledge-graph-{k}.md").read_text()):
        if name != "py" and not hasattr(importlib.import_module(f"agentflow.{mod}"), name): bad.append((k, mod, name))
print("STALE", bad)'
```
Expected: `STALE []`.

- [x] **Step 7: Run the tests and lint**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_graph_resolve_split.py agentflow/tests/test_graph_model.py --import-mode=prepend -q`
Expected: all pass.
Run: `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 8: Commit** (the runner commits): "Document the graph_resolve split and bump the version"
