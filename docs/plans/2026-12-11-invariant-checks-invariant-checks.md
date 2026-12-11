# Invariant checks Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn three of CLAUDE.md's prose invariants (stdlib + `pyyaml` imports, every config key documented and editable or protected, no new suppression markers) into one engine test file that the `portability` gate runs.

**Architecture:** One new test file, `agentflow/tests/test_invariants.py`, made of module-level helpers that take a root path or file texts as arguments (so synthetic trees under `tmp_path` exercise every rule) and one real test per rule that passes the repository's own files. It reads source and data only (`ast`, `tokenize`, `tomllib`, `json`), runs no command, and imports no engine module except `config_edit` and `layers`. A JSON baseline under `agentflow/tests/fixtures/invariants/` records today's suppression counts and the four known Settings gaps; a human makes it a forbidden path.

**Tech Stack:** Python 3.12 stdlib (`ast`, `tokenize`, `tomllib`, `json`, `copy`), PyYAML through `layers.parse_config`, pytest, `ruff@0.17.4`.

**Spec:** `docs/specs/agentflow-invariant-checks.md` (approved 2026-12-10)

## Global Constraints

- The test file reads source files and data only: it runs no command and imports no engine module except `config_edit` and `layers` (spec, Behaviour). Using conftest's `tmp_cfg` fixture is test infrastructure, not an engine import.
- Engine dependencies stay stdlib + `pyyaml>=6`. No third-party import anywhere, tests included.
- Never change engine behaviour: apart from removing the dead `noqa` markers (Task 1), no engine module changes.
- Never change `agentflow/tests/fixtures/explain/*.txt`. Never raise a baseline count to make a check pass.
- Ask first (stop with `needs_human`): selecting `BLE001` or any `ruff` rule beyond `RUF100`; removing a marker RUF100 does not report; changing what counts as a config key beyond `OPEN_MAPS`.
- Every failure message has the form "what, where, the rule, the fix", and each real test collects every hit and asserts on all of them at once (`assert not hits, "\n\n".join(hits)`).
- One test per rule; module-level helpers; plain `assert`. No `noqa`, no assigned `lambda` (E731).
- Tests run with `uv run --no-project --with pyyaml --with pytest pytest <files> --import-mode=prepend -q` (written `PYTEST <files>` below). `uvx ruff@0.17.4 check .` must print `All checks passed!` at the end of every task.
- Task 1 touches `agentflow/agents.py` (a comment only), which is on the security overlay's paths: review that diff with `security-and-hardening` and confirm only `# noqa: BLE001` text went away.
- Version `3.67` → `3.68` (or past whatever `main` holds) in `pyproject.toml` and `agentflow/pack.py` `ENGINE_VERSION`; the pack's `engine:` range stays; one `Changed` line in `CHANGELOG.md`.
- The run never edits `.agentflow/**` (always forbidden): the pack's two edits are the Human follow-up at the end.

## Measured at 8021c7ed (verify before relying on it)

- `uvx ruff@0.17.4 check . --select RUF100` reports exactly 94 unused `noqa` markers, none under `agentflow/tests/fixtures/` or `.claude/`; 60+ are `BLE001`, the rest `E731`, `E402` and one `F401`.
- Walking `agentflow/defaults/config.yaml` with the spec's `OPEN_MAPS` (an entry without a dot matches a key's last segment; `policy.obligations` matches the dotted key) gives 196 keys, not the spec's 194; `defaults/config.yaml` gained keys after the spec was measured. The tests assert no key count. B1 must still pass for every key: write the §14 line for any key B1 reports beyond the spec's ten.
- `flow.py` imports siblings only as `from agentflow import x` and `from agentflow.x import y`, almost all inside functions. `graph_syntax.py:152` has a non-constant `importlib.import_module(mod)`; it is worker-only, so the dynamic-import rule (flow-reached modules only) does not see it.
- `config_edit.form_fields(path)` needs a pack file; when the pack does not load it silently falls back to the file alone (`_layers`, `config_edit.py:383`), which would yield almost no fields.

## Review Focus

1. **Every sibling-import form is followed.** `import agentflow.x`, `from agentflow import x, y`, `from agentflow.x import y`, `from . import x`, `from .x import y`, and a constant `importlib.import_module("agentflow.x")` all reach `x.py`; a name in `from agentflow import name` that is not a module file is not an edge. Pinned by `test_reach_follows_every_sibling_import_form` (Task 2).
2. **A marker inside a string or docstring is not a marker.** `test_invariants.py` itself holds `# noqa` text in its synthetic data; counting it would fail the ratchet on its own file. Pinned by `test_a_marker_in_a_string_is_not_counted` (Task 3).
3. **An import under `if TYPE_CHECKING:` or in `try/except ImportError` still counts.** A third-party import there is still a hit. Pinned by `test_a_guarded_import_still_counts` (Task 2).
4. **A form that silently lost its fields.** If `form_fields` falls back to the bare file, B2 must fail loudly, not report every key as a gap. Pinned by the sanity asserts in `test_every_config_key_is_editable_or_protected` (Task 4).
5. **A §14 bullet that spans several lines, or names several keys.** The ancestor rule reads the whole bullet (its line plus continuation lines up to the next `- ` line, blank line or heading). Pinned by `test_a_key_named_in_a_continuation_line_of_its_ancestors_bullet_passes` (Task 4).

---

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/tests/test_invariants.py` (new) | Checks A, B, C as helpers + one real test per rule + synthetic-tree tests | helpers below (module-private, `_`-prefixed); constants `ENGINE`, `REPO`, `BASELINE`, `OPEN_MAPS`, `FIXES` | pytest only |
| `agentflow/tests/fixtures/invariants/baseline.json` (new) | `{"settings_gaps": [sorted dotted keys], "suppressions": {path: {kind: count}}}` | read by `_load_baseline(path)` | `test_invariants.py` |
| `pyproject.toml` | `[tool.ruff.lint] select` gains `"RUF100"` | — | ruff |
| `agentflow/**/*.py` | the 94 dead `noqa` markers removed (comment text only) | — | — |
| `docs/agentflow-playbook.md` §14 | lines for every key B1 reports | — | B1 reads §14 |
| `CLAUDE.md`, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | section E wiring and the version bump | — | — |

Constants in `test_invariants.py`: `ENGINE = Path(__file__).resolve().parents[1]` (the `agentflow/` dir), `REPO = ENGINE.parent`, `BASELINE = ENGINE / "tests" / "fixtures" / "invariants" / "baseline.json"`.

---

### Task 1: Select RUF100 and remove the dead `noqa` markers

**Depends on:** none

**Files:**
- Modify: `pyproject.toml:26` (`select = ["E4", "E7", "E9", "F", "RUF100"]`)
- Modify: every `agentflow/**/*.py` file RUF100 reports (comment text only)

**Interfaces:**
- Consumes: nothing.
- Produces: a tree where `uvx ruff@0.17.4 check .` passes with RUF100 selected, so Task 3's baseline records only markers that suppress something.

- [x] **Step 1: Confirm the report** — Run: `uvx ruff@0.17.4 check . --select RUF100 --output-format concise --quiet`. Expected: 94 `RUF100` lines, none under `agentflow/tests/fixtures/` or `.claude/`. If any line names a path under `.claude/` or `agentflow/tests/fixtures/explain/`, stop as `blocked` (forbidden paths).
- [x] **Step 2: Add `"RUF100"` to `[tool.ruff.lint] select` in `pyproject.toml`.**
- [x] **Step 3: Remove the markers** — Run: `uvx ruff@0.17.4 check . --select RUF100 --fix`. Then `git diff --stat` must list only `pyproject.toml` and `.py` files from Step 1, and `git diff` must change only trailing comment text (no other token on any line). Leave every marker RUF100 does not report.
- [x] **Step 4: Verify** — Run: `uvx ruff@0.17.4 check .` Expected: `All checks passed!`. Run: `PYTEST agentflow/tests/test_portability.py`. Expected: pass.
- [x] **Step 5: Commit** (the runner commits: "Select RUF100 and remove the unused noqa markers").

---

### Task 2: Check A — the engine process imports stdlib and `pyyaml` only

**Depends on:** none

**Files:**
- Create: `agentflow/tests/test_invariants.py`

**Interfaces:**
- Consumes: nothing.
- Produces (Tasks 3–4 append to the same file):
  - `Import = NamedTuple("Import", [("line", int), ("top", str), ("siblings", tuple[str, ...])])` — `top` is the absolute import's top-level name (`""` for a relative one); `siblings` the sibling file names it loads (`"lanes.py"`).
  - `_sources(engine: Path) -> dict[str, str]` — every `engine/*.py` file name → text (no subdirectories).
  - `_imports(text: str, names: set[str]) -> list[Import]` — every `import`/`from` node anywhere in the AST (module level, functions, `if TYPE_CHECKING:`, `try`), plus `importlib.import_module("<const>")` / `__import__("<const>")` calls as imports. `names` is the set of sibling file names. Sibling rules: top `agentflow` → the next dotted segment, or for `from agentflow import a, b` each alias whose `<alias>.py` is in `names`; a relative import → `<module>.py` or each alias's `.py` in `names`; `import x` where `x.py` is in `names` → `x.py`.
  - `_dynamic_imports(text: str) -> list[int]` — lines of `importlib.import_module(...)` / `__import__(...)` calls whose first argument is not a string constant.
  - `_reach(sources: dict[str, str], entry: str) -> dict[str, tuple[str, ...]]` — BFS from `entry` over `Import.siblings` (iterate in sorted order so chains are deterministic), never entering `graph_worker.py` unless it is the entry; value = the chain from `entry` to the module, both included (`("flow.py", "lanes.py", "foo.py")`).
  - `_rule1_hits(sources, reached) -> list[str]`, `_rule2_hits(sources, engine_reached, worker_reached) -> list[str]`, `_rule3_hits(pyproject: str, flow: str) -> list[str]`, `_rule4_hits(sources, worker_reached) -> list[str]`.

Messages (paths always written `agentflow/<file>`, chains joined with ` -> `):
- Rule 1 (exactly the spec's text): ``agentflow/foo.py:12 imports `requests`, and foo.py is loaded by the engine process (flow.py -> lanes.py -> foo.py).\nThe engine runs on the stdlib and pyyaml only (CLAUDE.md, "Invariants"). Use the stdlib instead (urllib.request,\njson, sqlite3). Code that needs a parser package belongs behind graph_worker.py, the separate uv script.``
- Dynamic: ``agentflow/foo.py:9 imports a module whose name is not a constant, and foo.py is loaded by the engine process (<chain>). The engine runs on the stdlib and pyyaml only (CLAUDE.md, "Invariants"), and this test can't see what that call loads: import the module by name.``
- Rule 2: ``agentflow/foo.py is loaded by neither flow.py nor graph_worker.py. Every engine module is reached from one of the two entries, so its imports can be checked (CLAUDE.md, "Invariants"): import it where it is used, or delete it if nothing uses it.``
- Rule 3: ``<pyproject.toml's [project] dependencies | flow.py's script header dependencies> are <list>, and the engine's must be exactly ["pyyaml>=6"] (CLAUDE.md, "Invariants"). Remove the new entry and use the stdlib instead; code that needs a parser package belongs behind graph_worker.py.``
- Rule 4: ``agentflow/foo.py:3 imports `yaml`, and foo.py is loaded by the parser worker (graph_worker.py -> foo.py). The worker's script header declares only the tree-sitter packages, so this import fails at run time (CLAUDE.md, "Invariants"). Use the stdlib here, or move the code to a module only the engine process loads.``

Rules (spec A): Rule 1 allows `sys.stdlib_module_names`, `yaml`, `agentflow`, and a top that is a sibling stem; a relative import is a sibling. Rule 4 allows the stdlib, a top starting with `tree_sitter`, `agentflow` and siblings, and checks `graph_worker.py` itself too. Rule 2 skips `__init__.py` and `graph_worker.py`. Rule 3 reads `[project] dependencies` with `tomllib`, and the flow header as the lines between `# /// script` and `# ///`, each stripped of its leading `# ` and parsed with `tomllib`.

- [x] **Step 1: Write the failing synthetic tests.** Each builds files under `tmp_path` with a helper `_tree(tmp_path, files: dict[str, str]) -> dict[str, str]` (writes them, returns `_sources(tmp_path)`):
  - `test_reach_follows_a_lazy_import_to_a_third_party_import` — `flow.py`: `def f():\n    from agentflow import a\n`; `a.py`: `import requests\n`. `_rule1_hits` has one hit that starts ``agentflow/a.py:1 imports `requests`, and a.py is loaded by the engine process (flow.py -> a.py).`` and contains `graph_worker.py, the separate uv script`.
  - `test_reach_follows_every_sibling_import_form` — `flow.py` uses `import agentflow.a`, `from agentflow import b, VERSION`, `from agentflow.c import x`, `from . import d`, `from .e import y`, `importlib.import_module("agentflow.f")`; files `a.py`…`f.py` exist (empty). `set(_reach(...)) == {"flow.py", "a.py", "b.py", "c.py", "d.py", "e.py", "f.py"}`.
  - `test_a_guarded_import_still_counts` — reached `a.py` holds `if TYPE_CHECKING:\n    import requests\n` and `try:\n    import numpy\nexcept ImportError:\n    pass\n`; `_rule1_hits` names both `requests` and `numpy`.
  - `test_a_worker_only_module_imported_by_flow_fails_rule_1` — `w.py`: `import tree_sitter\n`; `graph_worker.py`: `from agentflow import w\n`; `flow.py`: `from agentflow import w\n`. One Rule 1 hit naming ``agentflow/w.py:1 imports `tree_sitter``` and `graph_worker.py`.
  - `test_a_worker_only_module_importing_yaml_fails_rule_4` — `graph_worker.py` imports `w`; `w.py`: `import yaml\nimport tree_sitter_go\n`. `_rule4_hits` is exactly one hit, starting ``agentflow/w.py:1 imports `yaml`, and w.py is loaded by the parser worker (graph_worker.py -> w.py).``
  - `test_a_module_neither_entry_reaches_is_dead` — `flow.py`, `graph_worker.py`, `__init__.py`, `orphan.py` (all empty). `_rule2_hits` is exactly one hit starting `agentflow/orphan.py is loaded by neither flow.py nor graph_worker.py.`
  - `test_a_non_constant_import_module_fails` — reached `a.py`: `import importlib\ndef f(n):\n    return importlib.import_module(n)\n`. One dynamic hit starting `agentflow/a.py:3 imports a module whose name is not a constant`.
  - `test_a_second_dependency_fails_rule_3` — pyproject text `[project]\ndependencies = ["pyyaml>=6", "requests"]\n` and a flow text with header `dependencies = ["pyyaml>=6", "rich"]`: two hits, one naming `pyproject.toml`, one naming `flow.py`; with both lists `["pyyaml>=6"]`, no hit.
- [x] **Step 2: Run them to see them fail** — Run: `PYTEST agentflow/tests/test_invariants.py`. Expected: FAIL (`_sources` not defined).
- [x] **Step 3: Implement the helpers** listed in Interfaces, with the messages above.
- [x] **Step 4: Add the real tests**, each passing `_sources(ENGINE)`:
  - `test_the_engine_process_imports_only_the_stdlib_and_yaml` — Rule 1 hits plus dynamic hits over `_reach(sources, "flow.py")`; also asserts `"lanes.py"` is reached and `"graph_syntax.py"` is not (sanity that reach works on the real tree).
  - `test_every_engine_module_is_reached_by_an_entry` — Rule 2.
  - `test_the_engine_declares_only_pyyaml` — Rule 3 over `REPO / "pyproject.toml"` and `ENGINE / "flow.py"`.
  - `test_the_parser_worker_imports_only_the_stdlib_and_tree_sitter` — Rule 4 over `_reach(sources, "graph_worker.py")`; also asserts `"graph_syntax.py"` is worker-reached.
- [x] **Step 5: Run** — `PYTEST agentflow/tests/test_invariants.py`. Expected: all pass. If a real test fails on the untouched tree, stop as `blocked` with its message (the spec says `main` passes). Then `uvx ruff@0.17.4 check .` → `All checks passed!`.
- [x] **Step 6: Commit** (the runner commits: "Test that the engine process imports only the stdlib and pyyaml").

---

### Task 3: Check C — suppression markers never increase, and the baseline

**Depends on:** Task 1, Task 2

**Files:**
- Modify: `agentflow/tests/test_invariants.py`
- Create: `agentflow/tests/fixtures/invariants/baseline.json`

**Interfaces:**
- Consumes: `ENGINE`, `REPO`, `BASELINE` (Task 2's constants).
- Produces:
  - `_markers(text: str) -> list[tuple[int, str]]` — (line, kind) for each marker in a `tokenize` `COMMENT` token only. Kinds: `noqa:<CODE>` per code (`# noqa: E731, F401` → two), bare `# noqa` → `noqa:*`; `type-ignore:<code>` per code in `[...]`, bare → `type-ignore:*`; `pragma-no-cover`. `noqa` is matched case-insensitively, `#noqa` without a space counts.
  - `_marker_files(engine: Path, repo: Path) -> dict[str, str]` — repo-relative posix path (`agentflow/lanes.py`) → text for every `engine/**/*.py`, except paths under `engine/tests/fixtures/`.
  - `_marker_counts(files: dict[str, str]) -> dict[str, dict[str, int]]` — only files with at least one marker.
  - `_load_baseline(path: Path) -> dict` — the parsed JSON (`suppressions`, `settings_gaps`).
  - `FIXES: dict[str, str]` — `"E402": "move the import to the top of the module, or into the function that needs it"`, `"E731": "write a `def`"`, `"BLE001": "catch the exceptions the call can raise"`, `"attr-defined": "check the attribute exists, or narrow the type with an isinstance check"`, `"arg-type": "pass the type the function declares, or convert the value first"`. Any other code: `"change the code so the rule holds"`.
  - `_suppression_hits(files: dict[str, str], baseline: dict[str, dict[str, int]]) -> list[str]` — one hit per (file, kind) whose count exceeds its baseline (missing = 0), naming the **last** line holding that kind. Message (the spec's form): ``agentflow/lanes.py:812 adds `# noqa: E731`; lanes.py may hold 3 of those and now holds 4. Fix the code instead\nof suppressing the rule (CLAUDE.md, "Lint is required"): for E731, write a `def`.`` The marker is written back as the source spelling of its kind (`# noqa: <CODE>`, `# noqa`, `# type: ignore[<code>]`, `# type: ignore`, `# pragma: no cover`); for `pragma-no-cover` the fix clause is `for pragma: no cover, test the line`; for a code not in `FIXES`, `for <CODE>, <generic>`.

- [x] **Step 1: Write the failing synthetic tests:**
  - `test_marker_kinds` — `_markers` of `x = 1  # noqa\ny = 2  # noqa: E731, F401\nz = 3  # type: ignore[attr-defined]\nw = 4  # type: ignore\nif v:  # pragma: no cover\n` equals `[(1, "noqa:*"), (2, "noqa:E731"), (2, "noqa:F401"), (3, "type-ignore:attr-defined"), (4, "type-ignore:*"), (5, "pragma-no-cover")]`.
  - `test_a_marker_in_a_string_is_not_counted` — `_markers('s = "# noqa: E731"\n"""# type: ignore"""\n') == []`.
  - `test_a_new_noqa_fails` — baseline `{"agentflow/a.py": {"noqa:E731": 1}}`, file with two `# noqa: E731` lines (2 and 5): one hit equal to ``agentflow/a.py:5 adds `# noqa: E731`; a.py may hold 1 of those and now holds 2. Fix the code instead\nof suppressing the rule (CLAUDE.md, "Lint is required"): for E731, write a `def`.``
  - `test_a_lowered_count_passes` — baseline 3, file holds 1: no hit.
  - `test_a_new_file_with_a_marker_fails` — empty baseline, `agentflow/tests/test_new.py` with `# type: ignore[arg-type]` on line 1: one hit naming `agentflow/tests/test_new.py:1`, `may hold 0 of those and now holds 1`, and `pass the type the function declares`.
  - `test_fixtures_are_not_counted` — `_marker_files(tmp_engine, tmp_repo)` over a tree holding `agentflow/tests/fixtures/repos/x.py` and `agentflow/a.py` returns only `agentflow/a.py`.
- [x] **Step 2: Run them to see them fail** — `PYTEST agentflow/tests/test_invariants.py -k "marker or noqa or count or fixtures"`. Expected: FAIL (`_markers` not defined).
- [x] **Step 3: Implement the helpers** in Interfaces.
- [x] **Step 4: Write the baseline** — `baseline.json` = `json.dumps({"settings_gaps": ["agents.claude.prices", "checkpoints", "ci.sync_rounds", "lanes"], "suppressions": _marker_counts(_marker_files(ENGINE, REPO))}, indent=2, sort_keys=True) + "\n"`, computed on the tree after Task 1 (produce it with a one-off `uv run --no-project --with pyyaml python -c ...` that imports the helper, or by hand from its output; the file is data, nothing generates it at test time). The four gaps are the spec's exact list (Task 4 checks them).
- [x] **Step 5: Add the real test** `test_suppression_markers_never_increase` — `_suppression_hits(_marker_files(ENGINE, REPO), _load_baseline(BASELINE)["suppressions"])` is empty. Confirm `test_invariants.py` itself has no entry in the baseline (its marker text lives in strings only).
- [x] **Step 6: Run** — `PYTEST agentflow/tests/test_invariants.py`. Expected: all pass. `uvx ruff@0.17.4 check .` → `All checks passed!`.
- [x] **Step 7: Commit** (the runner commits: "Test that suppression markers never increase past the baseline").

---

### Task 4: Check B — every config key is documented and editable or protected

**Depends on:** Task 3

**Files:**
- Modify: `agentflow/tests/test_invariants.py`
- Modify: `docs/agentflow-playbook.md` §14 (`## 14. Pack reference`, line 725, to `## 15.`)

**Interfaces:**
- Consumes: `_load_baseline`, `BASELINE`, `ENGINE`, `REPO`; `layers.ENGINE_DEFAULTS`, `layers.parse_config(text)`; `config_edit.form_fields(path)`, `config_edit.USER_FIELD_KEYS`, `config_edit._protected_changes(old, new)`; conftest's `tmp_cfg` fixture (the `python` fixture pack over the engine defaults).
- Produces:
  - `OPEN_MAPS = frozenset({"gates", "gate_sets", "conditions", "phases", "record_step", "resolve_step", "retro_step", "prices", "models", "skills", "checkpoints", "route", "policy.obligations", "lanes"})` — an entry with a dot matches the whole dotted key, one without matches a key's last segment.
  - `Key = tuple[str, ...]`; `_config_keys(defaults: dict) -> dict[Key, bool]` — every key in pre-order → whether it is walked (a non-empty mapping not in `OPEN_MAPS`). A leaf is a key that is not walked. Segments are `str(k)`.
  - `_section_14(playbook: str) -> str` — the text from the line starting `## 14.` up to the line starting `## 15.`.
  - `_bullets(section: str) -> dict[str, str]` — for each bullet whose line starts `` - `<name>` `` (the first backticked token right after `- `), `<name>` → the bullet's whole text: its line plus continuation lines up to the next line starting `- `, a blank line or a heading.
  - `_undocumented(keys: dict[Key, bool], section: str) -> list[Key]` — B1, keys in pre-order: documented when (1) `` `a.b.c` `` occurs in `section`; or (2) the nearest proper ancestor with an entry in `_bullets` holds `` `<last segment>` `` in its bullet text; or (3) the key is walked, has no bullet of its own, and every child is documented.
  - `_b1_message(key: Key) -> str` — the spec's text with the key filled in: ``config key `queue.max_parallel` has no line in docs/agentflow-playbook.md §14 "Pack reference". Every config key\nships with one (CLAUDE.md, "Invariants"): add `- \`queue.max_parallel\`: <meaning>. <Protected. | The Settings\npage may change it.>` in §14.``
  - `_is_protected(defaults: dict, key: Key) -> bool` — deep-copy `defaults`, set the key to the sentinel string `"<invariant-checks sentinel>"`, true when `config_edit._protected_changes(defaults, copy)` is non-empty.
  - `_settings_gaps(defaults: dict, keys: dict[Key, bool], form_keys: set[Key], user_keys: set[Key]) -> list[Key]` — leaves that are at or under no form key, at or under no user key, and not protected.
  - `_b2_message(key: Key) -> str`: ``config key `ci.sync_rounds` has no Settings field and is not protected. Every config key ships with a Settings Form field or a `_PROTECTED_KEYS` entry (CLAUDE.md, "Invariants"): add a field for it in agentflow/config_edit.py's form sections, or add `ci.sync_rounds` to `_PROTECTED_KEYS` if only git may change it.``

- [ ] **Step 1: Write the failing synthetic tests** (defaults and §14 given as literals):
  - `test_open_maps_are_one_key` — `_config_keys({"gates": {"a": {"run": "x"}}, "agents": {"claude": {"prices": {"m": 1}, "cmd": "c"}}, "policy": {"obligations": {"x": {}}, "enforce": "report"}})` has keys `gates`, `agents`, `agents.claude`, `agents.claude.prices`, `agents.claude.cmd`, `policy`, `policy.obligations`, `policy.enforce` and no others; `gates` is a leaf.
  - `test_a_key_with_no_reference_line_fails` — defaults `{"queue": {"max_parallel": 2}}`, section `` - `queue`: the queue.\n ``: `_undocumented` is `[("queue", "max_parallel")]`, and `_b1_message` of it equals the spec's message above.
  - `test_a_key_documented_only_in_its_ancestors_bullet_passes` — section `` - `ci`: `fix_rounds` and `poll_s`.\n ``, defaults `{"ci": {"fix_rounds": 1, "poll_s": 2}}`: nothing undocumented.
  - `test_a_key_named_in_a_continuation_line_of_its_ancestors_bullet_passes` — same, with `` `poll_s` `` on the bullet's second line; and a key named only in a *different* bullet fails.
  - `test_only_the_nearest_ancestor_with_a_bullet_counts` — bullets for `a` (naming `c`) and `a.b` (not naming it): `a.b.c` is undocumented.
  - `test_a_map_key_documented_through_its_children_passes` — defaults `{"slots": {"base": 1, "size": 2}}`, section names `` `slots.base` `` and `` `slots.size` `` only: nothing undocumented.
  - `test_a_key_protected_only_through_agents_name_passes` — defaults `{"agents": {"claude": {"command": "claude", "prices": {}}}}`, no form or user keys: `_settings_gaps` is `[("agents", "claude", "prices")]` (`command` is protected through `agents.<name>`, `prices` is in `AGENT_FREE_KEYS`).
  - `test_a_key_with_no_field_that_is_not_protected_fails` — defaults `{"ci": {"fix_rounds": 2, "sync_rounds": 3}}`, form keys `{("ci", "fix_rounds")}`: `_settings_gaps` is `[("ci", "sync_rounds")]`, and `_b2_message` names `` `ci.sync_rounds` ``; with `("ci",)` as a form key, no gap.
  - `test_a_user_key_passes` — `{"dashboard": {"port": 1}}` with user key `("dashboard", "port")`: no gap.
- [ ] **Step 2: Run them to see them fail** — `PYTEST agentflow/tests/test_invariants.py -k "key or open_maps or ancestor"`. Expected: FAIL (`_config_keys` not defined).
- [ ] **Step 3: Implement the helpers** in Interfaces.
- [ ] **Step 4: Add the real tests:**
  - `test_every_config_key_has_a_pack_reference_line` — `keys = _config_keys(layers.parse_config(layers.ENGINE_DEFAULTS.read_text(encoding="utf-8")))`; `hits = [_b1_message(k) for k in _undocumented(keys, _section_14(playbook))]`; assert empty.
  - `test_every_config_key_is_editable_or_protected(tmp_cfg)` — `form_keys = {tuple(f["key"]) for s in config_edit.form_fields(tmp_cfg())["sections"] for f in s["fields"]}`; sanity: `("ci", "fix_rounds") in form_keys and ("agents", "claude", "models") in form_keys` (a form that lost its fields fails here, not as 190 gaps); `user_keys = set(config_edit.USER_FIELD_KEYS)`; hits are `_b2_message(k)` for each gap whose dotted name is not in the baseline's `settings_gaps`; assert empty.
- [ ] **Step 5: Run** — `PYTEST agentflow/tests/test_invariants.py`. Expected: B1 fails, naming at least the spec's ten keys (`parallel`, `slots`, `queue`, `graph`, `issues.lane_labels.agentflow:review-finding`, `azure_devops`, `forge`, `tracker`, `phase_approval.refine_prompt`, `phase_approval.show`). B2 passes with exactly the baseline's four gaps. If B2 finds a gap beyond the four, stop with `needs_human` (`spec_gap`; recommended option: record nothing, ask which Settings decision applies) — never add it to the baseline.
- [ ] **Step 6: Write §14 lines** for every key B1 reports, in §14's existing style (`` - `<key>`: <meaning>. Protected. `` or `` … The Settings page may change it. ``), placed beside related keys. A map key gets a parent bullet that names each child's last segment in backticks. Take each meaning from `agentflow/defaults/config.yaml`'s comments and the code that reads the key; decide "Protected." by `_is_protected` and "may change it" by the form. Change no other §14 line.
- [ ] **Step 7: Run** — `PYTEST agentflow/tests/test_invariants.py agentflow/tests/test_portability.py`. Expected: all pass. `uvx ruff@0.17.4 check .` → `All checks passed!`.
- [ ] **Step 8: Commit** (the runner commits: "Test that every config key has a pack reference line and a Settings field or protection").

---

### Task 5: Wiring — CLAUDE.md, changelog and version

**Depends on:** Task 4

**Files:**
- Modify: `CLAUDE.md` (the "Lint is required" paragraph, line 67; the `portability` gate command in "Commands"; the two Invariants bullets at lines 190 and 193)
- Modify: `CHANGELOG.md`, `pyproject.toml` (`[project] version`), `agentflow/pack.py` (`ENGINE_VERSION`)

**Interfaces:**
- Consumes: the test names from Tasks 2–4.
- Produces: nothing code uses.

- [ ] **Step 1: CLAUDE.md** — the stdlib + `pyyaml` bullet ends with "`agentflow/tests/test_invariants.py` enforces it: what `flow.py` reaches imports only the stdlib and `yaml`, what `graph_worker.py` reaches imports no `yaml`, every module is reached by one of them, and both dependency lists are exactly `pyyaml>=6`." The config-key bullet gains "`test_invariants.py` checks the §14 line and the field or protection (the other two stay review items)." The "Lint is required" paragraph gains "`test_invariants.py` counts `# noqa`, `# type: ignore` and `# pragma: no cover` per file against `agentflow/tests/fixtures/invariants/baseline.json`, so a new one fails the `portability` gate; only a human lowers the baseline." The Commands block's `portability` line runs `agentflow/tests/test_portability.py agentflow/tests/test_invariants.py`.
- [ ] **Step 2: Version and changelog** — `3.67` → `3.68` (past `main`'s if it moved) in both files; rename `## [Unreleased]` to `## [3.68] - <today>` with a fresh empty `## [Unreleased]` above, holding under `### Changed`: "Engine tests now enforce three CLAUDE.md invariants (`test_invariants.py`): the engine process imports only the stdlib and `pyyaml`, every config key has a playbook §14 line and a Settings field or protection, and suppression markers never rise above a baseline; `RUF100` is selected and the 94 unused `noqa` markers are gone."
- [ ] **Step 3: Run** — `PYTEST agentflow/tests/test_packaging.py agentflow/tests/test_invariants.py agentflow/tests/test_portability.py agentflow/tests/test_explain_golden.py`. Expected: all pass. `uvx ruff@0.17.4 check .` → `All checks passed!`.
- [ ] **Step 4: Commit** (the runner commits: "Wire the invariant checks into CLAUDE.md and bump the version to 3.68").

---

## Human follow-up (the run never edits `.agentflow/**`)

A human edits `.agentflow/config.yaml` on this branch before the PR merges, then runs `bin/agentflow validate` and sees `0 warnings`:

```yaml
gates:
  portability:  {run: "uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q", agent_check: true}

guardrails:
  forbidden_paths:
    - .claude/**
    - agentflow/tests/fixtures/explain/**
    - agentflow/tests/fixtures/invariants/**   # the invariant baseline: only a human lowers it
```

This covers spec D and the first bullet of spec E, and success criteria 1 and 9.

## Spec coverage

| Spec | Task |
|---|---|
| A Reach, Rules 1–4, dynamic imports; criteria 2–4 | 2 |
| B key set, B1, B2, the ten §14 lines; criteria 5–6 | 4 (baseline gaps written in 3) |
| C markers, counting, ratchet, RUF100 removal; criteria 7–8 | 1, 3 |
| D baseline file | 3; forbidden path: Human follow-up |
| E wiring, changelog; criteria 1, 9, 10 | 5; gate command: Human follow-up |
