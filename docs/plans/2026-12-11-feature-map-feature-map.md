# Feature map Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `docs/feature-map.md`, one entry per operator-facing feature, and `agentflow/tests/test_feature_map.py`, which fails when a command, a dashboard tab or a Code link drifts from the map.

**Architecture:** The map is plain Markdown in the spec's format. The test reads three files as text (`docs/feature-map.md`, `agentflow/dashboard.html`, `agentflow/dashboard_ui/run.js`), imports only `agentflow.flow.build_parser`, and checks rules F1 to F4 with module-level helpers that take the texts, the parser and the tab lists as arguments. Each rule is tested twice: on a synthetic map and a toy `argparse` parser (Task 1), and on the real tree (Task 2). The engine itself does not change.

**Tech Stack:** Python 3.12 stdlib (`argparse`, `re`, `pathlib`, `dataclasses`), pytest.

**Spec:** `docs/specs/agentflow-feature-map.md` ("The format", "The features", "The checks", "Wiring", "Testing strategy", "Success criteria").

## Global Constraints

- No engine code changes and no config key. The only changes under `agentflow/` are the new test and `pack.py`'s version (success criterion 9). So no Settings field, `validate` check, `test_config_edit.py` case or playbook §14 line is owed.
- The test imports only `agentflow.flow` (for `build_parser`), plus stdlib and pytest. It runs no command and calls no model, `gh` or network. It computes `ROOT = Path(__file__).resolve().parents[2]` itself (no `conftest` import).
- Feature ids match `^[a-z][a-z0-9-]{1,39}$`, are unique, and are the spec's ids exactly ("The features", both tables). Renaming one is "Ask first".
- Each of the 51 leaf commands and each of the 16 tabs (8 `tab:<id>`, 8 `run-tab:<key>`) has exactly one owner, as the spec's table assigns.
- Surface kinds are only **Commands:**, **Dashboard:**, **Files:** and **GitHub:**. **See it work:** and **Code:** are required.
- A See it work command is safe unattended (no git or GitHub write, no run created, no model call; writing under the state dir is allowed), or is followed by `(needs a run)` or `(calls a model)`, or the line describes the dashboard view, the event in `agentflow status <run>` or the GitHub result instead. Every line is checked against the real command's output or the cited code (Task 2, Task 3 record it).
- The map names no company, person or Azure DevOps organization.
- Every failure message has the form "what, where, the rule, the fix", and each check reports all misses in one assert (`"\n\n".join(misses)`).
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical.
- Version `3.68` in `pyproject.toml` and `pack.ENGINE_VERSION` (or past `main` if it moved), with one `CHANGELOG.md` `Added` line.
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!` after every task (no assigned `lambda`, no `noqa`).

## Review Focus

1. **A `###` heading that isn't in the id form** (`### Run start`, or `### run-start: Start a run` without backticks): it must be an F4 miss naming the line. If the parser skipped it, its bullets would be read as the previous feature's, and that feature would own its commands silently. Tested in Task 1 (`test_heading_not_in_id_form_fails`).
2. **A backtick span broken across a wrapped bullet line** (`` `agentflow graph `` at a line's end, then `` frobnicate` `` on the indented next line): F2 still checks it, and on a Commands line it still counts as ownership. Tested in Task 1 (`test_span_across_line_break_is_checked`).
3. **A Code link that leaves the repository, names a directory, or carries a `#fragment`** (`../../etc/hosts`, `../agentflow/`, `../agentflow/hitl.py#L10`): the first two fail F4, and the fragment is dropped before the file is checked. Tested in Task 1 (`test_code_link_outside_repo_or_directory_fails`, `test_code_link_fragment_is_ignored`).
4. **A group command with no subcommand, or a flag or placeholder before it** (`agentflow graph`, `agentflow graph --json build`, `agentflow graph <x>`): F2 fails it with "needs a subcommand", and it never counts as owning `graph build`. Tested in Task 1 (`test_group_without_subcommand_fails`).
5. **`RUN_TAB_LABEL` reformatted over several lines, or renamed or deleted** (and the same for the `id="tab-` buttons): the reader still finds the keys of a multi-line literal, and when it finds no tab at all it fails loudly. F3 must never pass with zero tabs. Tested in Task 1 (`test_run_tabs_read_multiline_literal`, `test_no_tabs_found_fails_loudly`).

---

## File Structure

No new package. The spec's `feature_map` module is a document plus an engine test, so there's no package seam to design.

| File | Responsibility | Interface | Read or imported by |
|---|---|---|---|
| `docs/feature-map.md` (new) | the map: preamble, `##` groups, one `###` entry per feature | the spec's format | `test_feature_map.py`, the knowledge graph (`mentions` edges), people, later `verify-proof` |
| `agentflow/tests/test_feature_map.py` (new) | checks F1 to F4, plus the synthetic tests of each rule | the helpers below (module-private) | pytest; the pack's `portability` gate (Task 5) |
| `CLAUDE.md`, `docs/agentflow-playbook.md` §1 | the invariant bullet, the design-docs line, a pointer sentence | — | people and agents |
| `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | the `Added` line and the `3.68` bump | — | `test_packaging.py` |
| `.agentflow/config.yaml` | the `portability` gate also runs `test_feature_map.py` | a human edit in the main checkout (Task 5, deferred) | the runner |

Helpers in `test_feature_map.py` (Task 1 defines them all, and Task 2 uses them unchanged):

```python
ROOT = Path(__file__).resolve().parents[2]
MAP = ROOT / "docs" / "feature-map.md"
ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,39}$")
SURFACES = ("Commands", "Dashboard", "Files", "GitHub")

@dataclass(frozen=True)
class Feature:
    id: str                               # the text in the heading's backticks, unchecked
    title: str
    line: int                             # 1-based line of the ### heading
    bullets: dict[str, tuple[int, str]]   # "Commands" -> (line, text with its indented continuation lines joined by one space)

def _features(text: str) -> list[Feature]                         # only headings matching r"^### `([^`]+)`: (.+)$"
def _bad_headings(text: str) -> list[str]                         # F4 misses: "### " lines not of that form
def _spans(text: str) -> list[tuple[int, str]]                    # every backtick span (it may cross one newline), whitespace collapsed, with its start line
def _leaf_commands(parser: argparse.ArgumentParser) -> list[str]  # "graph diagram trace", in parser order
def _parse_command(span: str, parser: argparse.ArgumentParser) -> tuple[str, str | None]  # (command path, reason it fails or None)
def _command_owners(features: list[Feature], parser: argparse.ArgumentParser) -> dict[str, list[str]]  # path -> owning ids, from Commands spans
def _unowned(path: str, owners: dict[str, list[str]]) -> str      # the F1 message for 0 or 2+ owners
def _owner_misses(features, parser) -> list[str]                  # F1
def _command_misses(text: str, parser) -> list[str]               # F2
def _header_tabs(html: str) -> list[str]                          # ids of id="tab-<id>"
def _run_tabs(js: str) -> list[str]                               # keys of `const RUN_TAB_LABEL = { ... };`
def _tab_misses(features, text: str, header: list[str], run: list[str]) -> list[str]  # F3
def _feature_misses(text: str, root: Path) -> list[str]           # F4; links resolve against root / "docs"
```

---

### Task 1: The checks F1 to F4, tested on a synthetic map

**Depends on:** none

**Files:**
- Create: `agentflow/tests/test_feature_map.py` (the helpers and the synthetic tests only; the four real-tree tests come in Task 2)

**Interfaces:**
- Consumes: `agentflow.flow.build_parser` (not called in this task)
- Produces: every helper in "File Structure", with those exact names and signatures

The synthetic fixtures in the test file:
- `_toy_parser()`: an `argparse.ArgumentParser` with `-C PATH` and required subcommands `run` (it takes `--dry-run` and a positional), `status`, and `graph` → {`build`, `flow`, `diagram` → {`trace`, `flow`}, `links` → {`propose`, `confirm`}}. Its 8 leaves are `run`, `status`, `graph build`, `graph flow`, `graph diagram trace`, `graph diagram flow`, `graph links propose`, `graph links confirm`.
- `_toy_map()`: a map string with 3 features that own all 8 leaves and both toy tabs (header `board`, run-page `gates`): `run-start` (`agentflow run`, `agentflow status`, the Board tab `tab:board`), `graph-tools` (`graph build`, `graph flow`, `graph links propose`, `graph links confirm`, the Gates tab `run-tab:gates`) and `graph-map` (both `graph diagram` commands). Each has a See it work line with one `bin/agentflow -C <path> run feature --dry-run` style span and a Code line linking `../agentflow/x.py`. Tests break it with `str.replace`.
- `_toy_root(tmp_path)`: writes `tmp_path/docs/` and `tmp_path/agentflow/x.py`, and returns `tmp_path`.

The messages (tests assert on the quoted parts):
- F1, no owner, as the spec gives it: `` `agentflow {path}` is a command (flow.py's build_parser) that no feature in docs/feature-map.md owns.\nEvery operator-facing command has exactly one owner (CLAUDE.md, "Invariants"): add it to the **Commands:** line of the feature it belongs to{hint}, or add a feature. ``, where `{hint}` is `` (`{owner}` owns the other `{prefix}` commands)``. `{prefix}` is the longest non-empty proper prefix of the path that other owned leaves share, and `{owner}` is the owner of the first of those leaves in sorted order. A top-level command gets no hint.
- F1, two or more owners: `` `agentflow {path}` is owned by {n} features in docs/feature-map.md: `{a}`, `{b}`.\nEvery operator-facing command has exactly one owner (CLAUDE.md, "Invariants"): keep it on one feature's **Commands:** line, and name it in the others' **See it work:** line if they need it. ``
- F2: `` `{span}` in docs/feature-map.md (line {n}) names no command: {reason}.\nEvery `agentflow ...` span must parse with flow.py's build_parser: write an existing command path, or remove the span. `` `{reason}` is either `` `{word}` is not a command of `agentflow{prefix}` (it has: {sorted choices}) `` or `` `agentflow{prefix}` needs a subcommand (it has: {sorted choices}) ``, or for a bad `-C`, `` -C needs a path ``.
- F3, no owner or several: `` The {header|run-page} tab `{token}` ({dashboard.html's id="tab-{id}" | run.js's RUN_TAB_LABEL}) is owned by {no feature | n features: `a`, `b`} in docs/feature-map.md.\nEvery dashboard tab has exactly one owner (CLAUDE.md, "Invariants"): write its token after its visible label on one feature's **Dashboard:** line, for example "the Gates tab (`run-tab:gates`)". ``
- F3, stale token: `` `{token}` in docs/feature-map.md (line {n}) names no tab: the header tabs are {ids} (dashboard.html) and the run-page tabs are {keys} (run.js's RUN_TAB_LABEL).\nRename the token to an existing tab, or remove it. ``
- F3, no tabs found: `` Found no {header tabs (id="tab-<id>" in dashboard.html) | run-page tabs (const RUN_TAB_LABEL in run.js)}: the reader in test_feature_map.py no longer matches the code. Update _header_tabs/_run_tabs. ``
- F4: `` Feature `{id}` (docs/feature-map.md line {n}) {problem}.\n{rule and fix}. ``, where `{problem}` is one of: `has an id that doesn't match ^[a-z][a-z0-9-]{1,39}$`, `repeats the id of line {m}`, `has no **See it work:** line`, `has no **Code:** line`, `has no surface line (Commands, Dashboard, Files or GitHub)`, `links {target}, which is not a file in the repository`, `links {target}, which is not a relative path inside the repository`, `has no Code link under agentflow/`. A bad heading is `` docs/feature-map.md line {n} is a ### heading that isn't a feature: write it as ### `<id>`: <title>. ``

- [x] **Step 1: Write the failing tests**

One test per rule and case, on the toy fixtures (each one fails or passes with its message):

```python
def test_toy_map_passes():                      # all four *_misses helpers return [] on _toy_map()
def test_leaf_commands_walks_nested_subparsers(): assert _leaf_commands(_toy_parser()) == ["run", "status", "graph build", "graph flow", "graph diagram trace", "graph diagram flow", "graph links propose", "graph links confirm"]
def test_unowned_command_names_nearest_sibling_owner():   # drop `agentflow graph links confirm` from the Commands line ->
    # one miss containing "`agentflow graph links confirm` is a command" and "(`graph-tools` owns the other `graph links` commands)"
def test_unowned_top_level_command_has_no_hint():         # drop `agentflow status` -> miss without "owns the other"
def test_command_owned_twice_fails():                     # add `agentflow graph flow` to graph-map -> "is owned by 2 features" with "`graph-map`, `graph-tools`" (sorted)
def test_stale_command_fails():                           # `agentflow graph frobnicate` anywhere -> "`frobnicate` is not a command of `agentflow graph`"; `agentflow sync` -> "`sync` is not a command of `agentflow`"
def test_nested_subcommand_without_parent_fails():        # `agentflow diagram trace` -> "`diagram` is not a command of `agentflow`"
def test_chdir_prefix_is_accepted():                      # `bin/agentflow -C <path> graph build --json` -> no miss; `agentflow -C` alone -> "-C needs a path"
def test_group_without_subcommand_fails():                # `agentflow graph`, `agentflow graph --json build`, `agentflow graph <x>` -> "`agentflow graph` needs a subcommand"; on a Commands line none counts as owning `graph build`
def test_span_across_line_break_is_checked():             # a Commands span split over a wrapped bullet line still owns its command, and a split `agentflow graph\n  frobnicate` still fails F2
def test_stale_tab_token_fails():                         # `run-tab:nope` -> "names no tab"
def test_tab_owned_twice_fails():                         # `tab:board` on two Dashboard lines -> "is owned by 2 features"
def test_unowned_tab_fails():                             # header tabs ["board", "graph"] with no `tab:graph` -> "The header tab `tab:graph`" and "is owned by no feature"
def test_run_tabs_read_multiline_literal():               # _run_tabs on 'const RUN_TAB_LABEL = {\n  overview: "Overview",\n  gates: "Gates",\n};' == ["overview", "gates"]
def test_no_tabs_found_fails_loudly():                    # _tab_misses with header=[] (or run=[]) -> one miss starting "Found no header tabs"
def test_duplicate_id_fails():                            # two `run-start` headings -> "repeats the id of line"
def test_bad_id_fails():                                  # ### `Run_Start`: x -> "doesn't match ^[a-z][a-z0-9-]{1,39}$"
def test_heading_not_in_id_form_fails():                  # "### Run start" -> "is a ### heading that isn't a feature"; its Commands bullet owns nothing
def test_feature_without_see_it_work_fails():             # -> "has no **See it work:** line"
def test_feature_without_surface_fails():                 # strip Commands and Dashboard from one feature -> "has no surface line"
def test_dead_code_link_fails():                          # [y.py](../agentflow/y.py) -> "links ../agentflow/y.py, which is not a file in the repository", naming the feature id
def test_code_links_outside_agentflow_fail():             # only [r](../README.md) (file created) -> "has no Code link under agentflow/"
def test_code_link_outside_repo_or_directory_fails():     # ../../etc/hosts and ../agentflow/ -> "not a relative path inside the repository" / "not a file in the repository"; an http:// link also fails
def test_code_link_fragment_is_ignored():                 # [x](../agentflow/x.py#L3) -> no miss
def test_misses_are_collected_not_first_only():           # two dead links and one stale span -> _feature_misses has 2, _command_misses has 1
```

- [x] **Step 2: Run the tests to make sure they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_map.py --import-mode=prepend -q`
Expected: FAIL (`NameError` on the helpers).

- [x] **Step 3: Implement the helpers** in `agentflow/tests/test_feature_map.py` with the signatures in "File Structure"

- `_features`: a bullet is a line matching `^- \*\*(Commands|Dashboard|Files|GitHub|See it work|Code):\*\* ?(.*)$`. Lines after it that start with two spaces are its continuation and are joined with one space. A `##` or `###` line ends the feature.
- `_spans`: `` re.finditer(r"`([^`\n]+(?:\n[^`\n]+)?)`", text) ``, collapsing whitespace with `" ".join(s.split())`. F2 takes the spans that start with `agentflow ` or `bin/agentflow `, and F3 the spans matching `^(tab|run-tab):[a-z0-9-]+$`. Ownership reads the spans of the Commands or Dashboard bullet text with the same regex.
- `_leaf_commands`: walk `argparse._SubParsersAction` actions, depth-first in `choices` order, and skip a parser object already seen (aliases).
- `_parse_command`: drop the first word (`agentflow` or `bin/agentflow`). If the next word is `-C`, drop it and its path (a missing path, or one that starts with `-`, gives `-C needs a path`). Then at each parser that has subparsers, the next word must be one of its `choices`. A missing word, or a word that starts with `-`, `<` or `[`, gives "needs a subcommand". Stop at the first parser with no subparsers, and return the joined path.
- `_header_tabs`: `re.findall(r'id="tab-([a-z0-9-]+)"', html)`. `_run_tabs`: `re.search(r"const RUN_TAB_LABEL\s*=\s*\{(.*?)\}", js, re.S)`, then `re.findall(r"([A-Za-z_][\w-]*)\s*:", body)`. Each returns `[]` when nothing matches.
- `_feature_misses`: resolve each Code link with `(root / "docs" / target.split("#")[0]).resolve()`. A target with a scheme (`://`) or one starting with `/` fails as "not a relative path inside the repository", and so does a resolved path that isn't under `root.resolve()`. A path that isn't a file fails as "not a file in the repository". Read nothing from outside `root`.

- [x] **Step 4: Run the tests to make sure they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_map.py --import-mode=prepend -q` → all pass.
Run: `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 5: Commit** ("Add the feature map checks F1 to F4 with synthetic tests")

---

### Task 2: The map's preamble and the 25 features that own a command or tab, checked on the real tree

**Depends on:** Task 1

**Files:**
- Create: `docs/feature-map.md`
- Modify: `agentflow/tests/test_feature_map.py` (the four real-tree tests)
- Modify: `docs/plans/2026-12-11-feature-map-feature-map.md` ("See it work record" at the end: this task's rows)

**Interfaces:**
- Consumes: Task 1's helpers; `agentflow.flow.build_parser`
- Produces: `docs/feature-map.md`, with the 25 ids of the spec's first table, which Task 3 adds to

- [x] **Step 1: Write the four real-tree tests** (they fail: the map doesn't exist yet)

```python
def test_every_command_has_exactly_one_owner():
    misses = _owner_misses(_features(MAP.read_text()), build_parser())
    assert len(_leaf_commands(build_parser())) >= 51          # the walk still sees flow.py's commands
    assert not misses, "\n\n".join(misses)

def test_every_command_the_map_names_exists():        # _command_misses(MAP.read_text(), build_parser()) == []
def test_every_tab_has_exactly_one_owner():           # _tab_misses(features, text, _header_tabs(dashboard.html), _run_tabs(run.js)) == []
def test_every_feature_is_whole():                    # _bad_headings(text) + _feature_misses(text, ROOT) == []
```

- [x] **Step 2: Run them to make sure they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_map.py --import-mode=prepend -q`
Expected: the 4 real-tree tests FAIL (`FileNotFoundError`), and Task 1's tests pass.

- [x] **Step 3: Write `docs/feature-map.md`**

- The preamble (4 to 6 sentences) says what the file is (one entry per operator-facing feature of the engine, including features this repository's pack doesn't use) and that ids never change once on `main`. It says that `agentflow/tests/test_feature_map.py` checks it (each command and each tab has one owner, every named command exists, every Code link resolves). And it gives the See it work rule with its two markers, `(needs a run)` and `(calls a model)`.
- The `##` groups, in this order: Setup and config, Runs, Board and backlog, Shipping, Review and autonomy, Gates and machines, Hosts and lanes, Learning, Knowledge graph. Task 3's features go into these groups too.
- The 25 entries of the spec's first table, with exactly its owners. Write each tab token after its visible label (Board, Workflow, Agents, Metrics, Lessons, Graph, Inbox, Settings; Overview, Spec, Plan, Agents, Activity, Gates, Files, Trace).
- Code links (relative to `docs/`, so `../agentflow/...`): pick the files that implement the feature, at least one under `agentflow/`, from CLAUDE.md's architecture section, for example `setup` → `init.py`, `detect.py`, `doctor.py`; `pack-check` → `config.py`, `layers.py`, `pack_fix.py`; `settings` → `config_edit.py`, `dashboard_ui/settings_page.js`; `workspace` → `repo_set.py`, `workspace_view.py`; `run-control` → `run_control.py`; `run-watch` → `views.py`, `activity.py`, `sessions.py`, `dashboard_ui/run.js`; `run-artifacts` → `artifacts.py`, `plan_view.py`, `run_files.py`, `gates.py`; `human-decisions` → `hitl.py`, `inbox_view.py`; `board` → `dashboard.py`, `backlog.py`, `dashboard_ui/board.js`; `workflow-view` → `dashboard_ui/workflow.js`; `queue` → `module_queue.py`, `work_source.py`; `backlog` → `backlog_file.py`, `backlog_import.py`; `backlog-marks` → `finished.py`, `claims.py`; `pr-sync` → `pr_sync.py`, `pr_sync_run.py`; `metrics` → `metrics.py`, `scorecard.py`; `lessons` → `lessons.py`, `retro.py`; `graph-index` → `graph_build.py`; `graph-lookup` → `graph_report.py`, `graph_card.py`; `graph-impact` → `graph_impact.py`; `graph-flow` → `graph_walk.py`; `graph-map` → `graph_diagram.py`, `graph_view.py`, `dashboard_ui/graph_map.js`; `graph-links` → `graph_topology.py`; `graph-ask` → `ask.py`, `ask_run.py`; `graph-mcp` → `graph_mcp.py`. Read a file before linking it, and link `hitl.py` from `human-decisions` (success criterion 10).
- See it work: give each command one span, so a span never holds `&&` or a pipe. Commands safe to run unattended include `validate`, `config show --effective`, `explain`, `run ... --dry-run`, `next`, `status`, `agents`, `inbox`, `doctor`, `workspace list --json`, `backlog list --json`, `backlog import --dry-run`, `metrics`, `scorecard`, `lessons`, `retro --dry-run`, `sync-prs --dry-run`, `graph build` (it writes under the state dir) and the other `graph` reads, `graph diagram ...` and `graph links propose`. These aren't safe: `init`, `backlog add`, `backlog set`, `backlog done`, `backlog undone`, `backlog release`, `graph links confirm` and `queue` (all write or create something), `dashboard` and `graph mcp` (they keep running), and `answer`, `approve`, `reject`, `resume`, `retry`, `pause`, `cancel`, `archive` and `attach` (each takes `(needs a run)`). For `ask`, use `(calls a model)`. A feature whose commands are all unsafe describes the result instead, or shows a safe command from another feature.

- [x] **Step 4: Check every See it work line, and record it**

Run each safe command from the worktree (`bin/agentflow ...`) and compare its output with what the line says. Fix the line, never the command. For each marked command and each view-only line, open the linked code and note the `file:line` that produces what the line describes. Add one row per feature to "See it work record" below.

- [x] **Step 5: Run the tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_map.py agentflow/tests/test_portability.py --import-mode=prepend -q` → all pass.
Run: `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 6: Commit** ("Add docs/feature-map.md with the command and tab features")

---

### Task 3: The 15 runner features with no command or tab

**Depends on:** Task 2

**Files:**
- Modify: `docs/feature-map.md`
- Modify: `docs/plans/2026-12-11-feature-map-feature-map.md` ("See it work record": this task's rows)

**Interfaces:**
- Consumes: Task 2's map and real-tree tests
- Produces: the full map, with 40 features

- [x] **Step 1: Add the 15 entries** of the spec's second table (`ship-pr`, `ci-watch`, `auto-merge`, `worktree-cleanup`, `finding-issues`, `issue-cards`, `vuln-lane`, `doubt-review`, `autonomy`, `precedents`, `notifications`, `azure-repos`, `claims`, `machine-sharing`, `gates`) to the groups Task 2 made.

- Each one's surface line is **GitHub:** or **Files:** (or **Dashboard:** with no tab token where that fits, such as the bell for `notifications`). It has no **Commands:** line, and it owns no tab.
- See it work names the event in `agentflow status <run>`, the PR section, or the dashboard view, or a safe command from another feature (for example `bin/agentflow sync-prs --dry-run` for `ci-watch`, or `bin/agentflow config show --effective ci` for `auto-merge`). A command it names still has to pass F2.
- Suggested Code links: `ship-pr` → `feature_lane.py`, `verification.py`; `ci-watch` → `ci_lane.py`, `ci_evidence.py`; `auto-merge` → `auto_merge.py`, `ci_lane.py`; `worktree-cleanup` → `worktree_cleanup.py`, `worktree_cleanup_run.py`; `finding-issues` → `finding_issues.py`, `finding_issue_lane.py`; `issue-cards` → `issue_status.py`, `intake.py`, `backlog.py`; `vuln-lane` → `vuln.py`; `doubt-review` → `doubt.py`; `autonomy` → `autonomy.py`; `precedents` → `precedent.py`, `precedent_lane.py`; `notifications` → `hitl.py`; `azure-repos` → `forge_azure.py`, `pr_fit.py`, `git_auth.py`; `claims` → `claims.py`, `claim_sync.py`; `machine-sharing` → `governor.py`, `run_cap.py`, `slots.py`; `gates` → `gates.py`, `gate_report.py`, `gate_registry.py`. Check each one before linking it.
- Keep it to engine wording: no organization, company or person names (for example, no Azure DevOps organization in the `azure-repos` entry).

- [x] **Step 2: Check every See it work line, and record it** in "See it work record", as in Task 2 Step 4.

- [x] **Step 3: Run the tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_map.py agentflow/tests/test_portability.py --import-mode=prepend -q` → all pass.
Run: `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 4: Commit** ("Add the runner features to the feature map")

---

### Task 4: Wiring, changelog and version

**Depends on:** Task 3

**Files:**
- Modify: `CLAUDE.md`: a bullet under "Invariants that changes must keep" saying that a new or renamed command, dashboard tab or operator-facing behaviour updates `docs/feature-map.md` in the same change, and that feature ids never change. Also a line in the design-docs list: "`docs/feature-map.md`: what an operator can do, one entry per feature with its commands, tabs, how to see it work and its code; `test_feature_map.py` checks it."
- Modify: `docs/agentflow-playbook.md` §1 ("What agentflow does for you"): one sentence pointing to `docs/feature-map.md` as the list of what agentflow does.
- Modify: `CHANGELOG.md` (one `Added` line under `[Unreleased]`, then rename it to `## [3.68] - <today>` with a fresh empty `## [Unreleased]` above), `pyproject.toml` (`version = "3.68"`), `agentflow/pack.py:27` (`ENGINE_VERSION = "3.68"`). If `main` has moved past 3.67, use the next minor past it.
- Test: `agentflow/tests/test_packaging.py`, `agentflow/tests/test_explain_golden.py`

- [x] **Step 1: Check that "See it work record" has a row for each of the 40 features.** Every safe command is in the first list, and every marked or view-only line is in the second, with its `file:line` (success criterion 8).

- [x] **Step 2: Make the edits above.**

- [x] **Step 3: Verify**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_map.py agentflow/tests/test_portability.py agentflow/tests/test_packaging.py agentflow/tests/test_explain_golden.py --import-mode=prepend -q` → all pass.
Run: `bin/agentflow validate` → `0 warnings`.
Run: `git diff --stat main -- agentflow` → only `agentflow/tests/test_feature_map.py` and `agentflow/pack.py` (success criterion 9).
Run: `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 4: Commit** ("Wire the feature map into CLAUDE.md and the playbook, and release 3.68")

---

### Task 5: The pack's portability gate runs the map's checks

**Depends on:** Task 4

> **Deferred (a human's edit in the main checkout: `.agentflow/**` is forbidden in a run, and the pack is always read from the main checkout).** After the PR merges, a human changes the `portability` gate in `.agentflow/config.yaml` from `pytest agentflow/tests/test_portability.py` to `pytest agentflow/tests/test_portability.py agentflow/tests/test_feature_map.py`. If `test_invariants.py` has landed by then, it stays in the same command. The full line: `portability:  {run: "uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_feature_map.py --import-mode=prepend -q", agent_check: true}`. Then `bin/agentflow validate` prints `0 warnings` (success criterion 7). Then run `bin/agentflow graph build` and then `bin/agentflow graph why agentflow/hitl.py`, which lists `docs/feature-map.md` (success criterion 10).

---

## Before the PR

`uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q` (the runner's verify gate), and `git diff --stat main -- agentflow/tests/fixtures/explain` is empty.

## See it work record

Success criterion 8. Tasks 2 and 3 fill in these tables, and Task 4 checks that they cover all 40 features.

**Safe commands run on the change's tree** (the command as written in the map, and what its output showed):

| Feature | Command | What the output showed |
|---|---|---|
| `setup` | `bin/agentflow doctor` | One row per check starting `ok`: integrations, `agent:claude` logged in, `gh`, merge method, `origin`, `claims` (3 claims on origin). |
| `pack-check` | `bin/agentflow validate` | `ok: config.yaml is valid (0 warnings)`. |
| `pack-check` | `bin/agentflow config show --effective ci` | `ci.poll_s: 60  [project]`, `ci.timeout_min: 120  [project]` and the other `ci.*` values with their layer. |
| `workspace` | `bin/agentflow workspace list --json` | A `repos` list whose rows have `id`, `name`, `path` and `state` (`live`). |
| `workspace` | `bin/agentflow status --all` | `== agentflow-harness (-C <path>) ==` and then that repository's run table. |
| `run-start` | `bin/agentflow run feature --module feature-map --dry-run` | `dry run: feature {...} (no run, no worktree, no agent calls)`, then each phase: the skipped steps with their conditions and the `claude -p ...` command of each agent step. |
| `run-start` | `bin/agentflow explain feature --module feature-map` | Each step as `✓ run` or `– skip` with the condition behind it. |
| `run-start` | `bin/agentflow next` | `Lane: ... · Stage: ...`, `Evidence: ...`, `Next: ...`. |
| `run-watch` | `bin/agentflow status` | Header `RUN LANE PHASE STEP STATUS SPEND`, one row per run. |
| `run-watch` | `bin/agentflow agents` | `Agents running: N` and a table with ROLE, AGENT, MODEL, EFFORT, STATUS, CTX, SPEND, FOR, LAST ACTIVITY. |
| `human-decisions` | `bin/agentflow inbox` | `Nothing is waiting on you.` |
| `queue` | `bin/agentflow backlog list` | `<id>  <state>  <title>` rows with states such as `done`, `backlog`, `blocked` and a phase name for an item with a run (`ready` is the state of a ready item nothing else holds, `backlog.py:1298`); none was `ready` on this tree, so `agentflow queue` was not run. |
| `backlog` | `bin/agentflow backlog list` | Same rows. |
| `backlog` | `bin/agentflow backlog list --json` | A JSON list of `{id, title, lane, status, state, detail, claim}`. |
| `backlog-marks` | `bin/agentflow backlog list --json` | Done items read `"status": "done"`, `"detail": "backlog says done"`, `"claim": null`. |
| `metrics` | `bin/agentflow metrics` | `all lanes · <range> · N runs`, then per run the wall-time split, cost and a phase table with REWORK. |
| `metrics` | `bin/agentflow scorecard` | `No baseline yet: run `agentflow scorecard --freeze` first.` |
| `lessons` | `bin/agentflow lessons` | Header `ID VERDICT TARGET BASELINE AFTER CITED TITLE`, one row per lesson. |
| `lessons` | `bin/agentflow retro --dry-run` | `# Retro digest` with Runs, Evidence, Signals, Lessons and then the step's prompt; no session started. |
| `graph-index` | `bin/agentflow graph status` | The indexed commit and age, `files ... nodes ... edges ... routes`, languages, `left out`, `context`. |
| `graph-lookup` | `bin/agentflow graph query "feature map"` | `# index at <sha>` then `item`, `doc`, `requirement`, `symbol`, `section` rows with `path:line`. |
| `graph-lookup` | `bin/agentflow graph show agentflow/hitl.py` | The file node and `<- imports [exact]` rows for its importers. |
| `graph-lookup` | `bin/agentflow graph why agentflow/hitl.py` | `runs (6): runs that touched it` and `items (6)` lists. |
| `graph-lookup` | `bin/agentflow graph card` | `card this repository`, `entry points: 71 (http 35, ...)` and the entry points by owner. |
| `graph-impact` | `bin/agentflow graph impact --path agentflow/hitl.py` | `Impact of 1 changed path (index at <sha>)` and `Used here:` with `imports` and `references` rows. |
| `graph-flow` | `bin/agentflow graph flow agentflow/flow.py --depth 1` | `flow out from file agentflow/flow.py` and a tree of `contains` and `calls` lines with `path:line` and `(exact)`. |
| `graph-mcp` | `bin/agentflow graph status` | The counts that the `graph_status` tool returns as JSON (`graph status --json` printed `commit`, `built_at`, `files`, `nodes`, ...). |
| `issue-cards` | `bin/agentflow config show --effective issues` | `issues.in_progress_label: "agentflow:in-progress"`, `issues.comment: true`, `issues.sync_label: "*"` and `issues.lane_labels.bug: "bug"`. |
| `ci-watch` | `bin/agentflow config show --effective ci` | `ci.poll_s: 60`, `ci.appear_min: 5`, `ci.timeout_min: 120`, `ci.fix_rounds: 3`, `ci.rerun_rounds: 1`, `ci.sync_rounds: 2`, `ci.merge_method: "squash"`. |
| `auto-merge` | `bin/agentflow config show --effective ci.auto_merge` | `ci.auto_merge: ["bug"]  [project]`. |
| `worktree-cleanup` | `bin/agentflow config show --effective project.cleanup_worktree_on_merge` | `project.cleanup_worktree_on_merge: true  [engine]`. |
| `finding-issues` | `bin/agentflow config show --effective autonomy.residual_findings` | `autonomy.residual_findings: "issue"  [project]`. |
| `autonomy` | `bin/agentflow config show --effective autonomy` | `autonomy.finding_rounds: 2`, `autonomy.residual_findings: "issue"`, `autonomy.answer_recommended: true` and the `autonomy.resolve_kinds.*` counts. |
| `gates` | `bin/agentflow status` | The run table (`RUN LANE PHASE ...`), with a running-gate line under a run that has one (`views.py:1096`); this tree has no running gate. |
| `machine-sharing` | `bin/agentflow config show --effective slots` | `slots.count: 1  [engine]`, which is off. The `held (...)` text is checked below. |
| `claims` | `bin/agentflow doctor` | `ok    claims                 3 claims on origin`. |
| `azure-repos` | `bin/agentflow doctor` | `ok    integrations           forge github, tracker github`; no `ado merge method` row, because Azure is off here. |
| `vuln-lane` | `bin/agentflow config show --effective vuln` | `vuln.source: "dependabot"`, `vuln.min_severity: "medium"`, `vuln.probe: ""`, `vuln.sync: false`, `vuln.dependency_review: false`, ... |

**Marked commands and view-only lines, checked against the code** (the line, then the `file:line` that produces it):

| Feature | Line | Checked against |
|---|---|---|
| `setup` | `agentflow init` writes a sparse `.agentflow/config.yaml` that names the starter and marks its gates unconfirmed | `agentflow/init.py:189` (`"gates_confirmed": False`), `agentflow/init.py:58` (the comment that tells you to confirm them) |
| `settings` | Settings saves a field into `config.yaml` and keeps its comments; a protected key is not a field | `agentflow/config_edit.py:1` (docstring: keeps the file's comments and layout), `agentflow/dashboard_ui/settings_page.js:121` (`protectedRows`), `:106` (Your settings scope) |
| `run-control` | `agentflow pause <run>` (needs a run) | `agentflow/flow.py:1120` prints `<run> paused: a live agent finishes its step, then the run stops.` |
| `run-control` | `agentflow resume <run>` (needs a run) | `agentflow/flow.py:754` (`cmd_resume`) continues the run through `_continue` |
| `run-control` | `agentflow retry <run>` (needs a run) | `agentflow/flow.py:1175` prints `retrying <key> for <run>.` |
| `run-control` | `agentflow cancel <run>` (needs a run) | `agentflow/flow.py:1135` prints `<run> cancelled` |
| `run-control` | `agentflow archive <run>` (needs a run) | `agentflow/flow.py:1164` prints `<run> archived; its card moves to Done.` |
| `run-control` | `agentflow attach <run>` (needs a run) | `agentflow/run_control.py:468` runs `claude --resume <session>` interactively in the run's worktree |
| `run-control` | the Pause, Resume, Retry failed step and Cancel run buttons | `agentflow/dashboard_ui/run.js:170-184` |
| `run-artifacts` | Spec, Plan, Files and Gates tabs of a run | `agentflow/plan_view.py:1` (a task's status, review, cost), `agentflow/dashboard_ui/files.js:5` (documents and `/changes` diff per file), `agentflow/dashboard_ui/run.js:291` (`gateNode`: `✓`, `✗`, `–` mark and the log tail) |
| `human-decisions` | `agentflow answer <run>` (needs a run) | `agentflow/flow.py:477` prints `Answers recorded for <run> <step>.` |
| `human-decisions` | `agentflow approve <run> <target>` (needs a run) | `agentflow/flow.py:550` prints `approved <target> for <run>.` |
| `human-decisions` | `agentflow reject <run> <target> --note <text>` (needs a run) | `agentflow/flow.py:568` prints `rejected <target> for <run>: refine round N recorded.` |
| `human-decisions` | Inbox icon with a count badge and the Approve, Answer and Reject actions | `agentflow/dashboard.html:564-566` (`tab-inbox`, `inbox-count`), `agentflow/dashboard_ui/run.js:12` (`DECISION_ACTIONS`) |
| `board` | `agentflow dashboard` keeps running and prints a local URL with a token; the Board has Backlog, phase and Done columns | `agentflow/dashboard.py:6` (the printed URL), `agentflow/dashboard_ui/board.js:370-374` (Backlog and phase columns, Done) |
| `workflow-view` | The Workflow tab: steps with skill, model, gates and the condition; step statuses | `agentflow/dashboard_ui/workflow.js:24` (`step.model`, `gates`, `runs_when`), `:7` (`stepSkills`), `:5` (`STATUS_CLASS`) |
| `queue` | `agentflow queue` starts the items a backlog file marks `ready` | `agentflow/flow.py:853` (the note that a backlog pack starts the items its file marks `ready`), `agentflow/backlog.py:1298` (state `ready`) |
| `backlog` | `agentflow backlog import` refuses with `there is nothing to import` in a backlog pack | `agentflow/backlog_import.py:204`; also run: it printed `error: work_source is already backlog: there is nothing to import` on this tree |
| `pr-sync` | `bin/agentflow sync-prs --dry-run` (safe, but refused inside this agent session, exit 2) | `agentflow/flow.py:941` (the refusal), `agentflow/pr_sync_run.py:131` (`ci.keep_mergeable lists no lane: nothing to keep mergeable`), `:196` (no ready PR) and `:199` (`<url> <verdict> <reason>`) |
| `graph-index` | `bin/agentflow graph build` (safe, writes under the state dir; refused inside this session) | `agentflow/graph_report.py:235` (`graph: <sha12>: parsed N, from cache N, re-resolved N, removed N`), `agentflow/flow.py:2358-2364` (the refusal) |
| `graph-map` | `bin/agentflow graph diagram module` (safe; refused inside this session) | `agentflow/graph_diagram.py:289-299` (`%% agentflow graph diagram module`, `%% indexed: ...`, `flowchart LR`), `agentflow/flow.py:2358-2364` (the refusal) |
| `graph-map` | Graph tab (hidden unless `graph.enabled`) and a run's Trace tab | `agentflow/dashboard.html:560` (`tab-graph ... hidden`), `agentflow/dashboard_ui/run.js:11` (`trace` in `RUN_TAB_LABEL`) |
| `graph-links` | `bin/agentflow graph links propose` (safe; refused inside this session) | `agentflow/flow.py:2279-2280` (the refusal inside a run), `agentflow/graph_report.py:428` (`no proposals (the workspace graph is off)`), `:456` (`<n>  <consumer> -> <provider>` and evidence lines); the six-digit id is `agentflow/flow.py:2262` (`PROPOSAL_ID`) |
| `graph-links` | `agentflow graph links confirm <id>` writes the picked lines to the user file | `agentflow/flow.py:2318-2323` (`config_edit.append_calls`, `added:` lines) |
| `graph-ask` | `agentflow ask "<question>"` (calls a model) | `agentflow/ask.py:157-170` (`render_text`: claims with `path:line` cites, dropped count, cost line), `:142-147` (`cost: $... · ... tokens · N turns`) |
| `graph-mcp` | `agentflow graph mcp` serves eight read-only tools | `agentflow/graph_mcp.py:97-140` (`_build_tools`: `graph_status`, `graph_query`, `graph_show`, `graph_why`, `graph_impact`, `graph_diagram`, `graph_flow`, `graph_card`; each `annotations: READ_ONLY`) |
| `issue-cards` | The issue gets the in-progress label and a comment, its PR is linked, and the label is removed at the end | `agentflow/issue_status.py:80-104` (`mark`, `release`), `:29` (`issue_status_failed`, never a stop) |
| `ship-pr` | The PR holds Gates, Verification, Refine rounds, CI and Findings left open | `agentflow/feature_lane.py:1947-1961` (`_section(...)` calls), `agentflow/verification.py` (`render_pr`) |
| `ci-watch` | The PR's CI section lists one `round N` line per fix round | `agentflow/feature_lane.py:1712-1713` (`_ci_lines` from `ci_round` events), `agentflow/ci_lane.py` module docstring (poll, fix, sync, mark ready) |
| `auto-merge` | A run that did not merge records `auto_merge_skipped` with its reason | `agentflow/ci_lane.py:843` (`run.emit("auto_merge_skipped", ...)`), `agentflow/auto_merge.py` (the pure rules) |
| `worktree-cleanup` | `worktree_removed` or `worktree_kept`; `attach` refuses a removed tree | `agentflow/worktree_cleanup_run.py:186,89` (the two events), `agentflow/run_control.py:471-474` (the refusal text) |
| `finding-issues` | One issue per finding with `agentflow:review-finding`, linked on the PR; unfiled stops as `finding_untracked` | `agentflow/finding_issues.py:15` (`LABEL`), `agentflow/feature_lane.py:1716-1736` (`_issue_link`, the link on the findings line), `agentflow/finding_issue_lane.py:77` (`finding_untracked`) |
| `doubt-review` | The PR line `Doubt review: N reconcile round(s)`; findings numbered `R<round>-F<n>` | `agentflow/feature_lane.py:1936`, `agentflow/doubt.py:4` (numbering) and `:251-264` (the approval page's finding lines) |
| `autonomy` | The PR sections Decisions the runner took, Stops the runner settled, Refine rounds | `agentflow/feature_lane.py:1955-1958` |
| `precedents` | `precedent_found`, `precedent_applied`, the question's precedent lines in the inbox file and Inbox view, the PR's Precedents applied | `agentflow/precedent_lane.py:225` (`precedent_found`), `agentflow/precedent.py:407` (`precedent_applied` events read), `agentflow/hitl.py:277-292` (the inbox file lines), `agentflow/inbox_view.py:175-198`, `agentflow/feature_lane.py:1957` |
| `notifications` | The title `agentflow: <run> needs you` on each channel; `notify_failed` for a channel that failed | `agentflow/hitl.py:58` (`DEFAULT_TITLE`), `:400` (`terminal_bell`), `:389` (`notify_failed`) |
| `gates` | The running-gate line, the Gates tab's mark and log tail, `gate_timeout` after a second full-tier timeout | `agentflow/gates.py:406-417` (`gate_started`), `agentflow/views.py:151,1096` (`running_gate` and its line), `agentflow/dashboard_ui/run.js:291` (`gateNode`), `agentflow/lanes.py:1525` (`gate_timeout`) |
| `machine-sharing` | A waiting run shows `held (<reason>)` or `held until HH:MM (<reason>)` | `agentflow/views.py:392-394` |
| `claims` | `backlog list --json` shows `claim`, `doctor` counts claims on `origin` | `agentflow/doctor.py:634-637` (the `claims` row); `backlog list --json` and `claim` were run in Task 2 |
| `azure-repos` | `doctor` shows an `ado merge method` row when Azure is on; an over-long description ends with `Full description in the first comment.` | `agentflow/doctor.py:461,504` (`ado merge method`), `agentflow/pr_fit.py:9,51-75` (`POINTER`, `fit`); the row is absent here because Azure is off |
| `vuln-lane` | The PR's Security advisory section with the probe's verdict | `agentflow/feature_lane.py:1856-1869` (`_section("Security advisory", ...)`), `agentflow/vuln.py` (`pr_lines`) |
