# Knowledge graph K9w: the workspace switch and freshness — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `workspace.graph` and a new user key `workspace.graph_refresh` (`auto` | `off`, default `auto`) are on the Settings page. A refresh pass started in the background by the dashboard and by each `agentflow queue` tick keeps every indexed repository's index at its base commit with no `graph build` typed. `graph status`, the Graph tab and a run's cross-repository group show how old each index is, how far behind it is, and how many names an extractor dropped.

**Architecture:** The engine's usual pair of a pure rule module and the code that acts on it.
- `agentflow/graph_refresh.py` is pure: the budget constants, the order and due rules, the in-a-run refusal, and the status file's shape and parser. It reads no file and no clock.
- `agentflow/graph_refresh_run.py` is the pass: the machine-wide lock, the candidates (one `rev-parse` each), the delta builds within the budget, one relink, the status file. It runs as a detached child process, `python graph_refresh_run.py --repo …`, started the way `module_queue.spawn_pr_sync` starts `sync-prs`. That is an internal entry point, not a CLI command, so the spec's command list is unchanged.
- The dashboard starts a pass from a loop on the rescan's cadence; the queue starts one on each tick after `_pr_sync_if_due`. Neither waits for it.

**Tech Stack:** Python 3.12, stdlib plus `pyyaml`, git (argv only, through `graph_git`), pytest, and node for `test_dashboard_js.py`.

**Spec:** `docs/agentflow-agentflow-knowledge-graph-k9-proposal.md` (Status: approved). Module `agentflow-knowledge-graph-k9` is slice K9w (the backlog's note). Read only: §0 "The workspace switch and freshness (K9w)"; Commands (the paragraph on config keys, "Config keys (K9w)"); C6 Compatibility (`graph status --json` only gains keys); Testing strategy ("Refresh tests (K9w)"); Boundaries; Success criteria 10 and 11; Decisions 8, 13 and 25. The spec's Contracts section says K9w's contracts (`graph_refresh.Status`, `graph_report.status_json`'s `behind` and `dropped`, `graph_view.freshness()`) live in this plan's Interfaces.

This plan supersedes the earlier draft `docs/plans/2026-12-05-agentflow-knowledge-graph-k9w.md` (never executed); Task 9 turns that file into a pointer here.

**Security:** the plan changes `layers.py`, which is on the security overlay's list. Load `security-and-hardening` before Task 2. The final whole-branch review uses the `security-auditor` agent (Task 9).

## Global Constraints

- The engine stays stdlib + `pyyaml>=6`. No project strings in the engine (`test_portability.py`).
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical (`git diff --exit-code agentflow/tests/fixtures/explain/`).
- **`workspace.graph_refresh`:** a user key (`layers.USER_KEYS`, `layers.WORKSPACE_KEYS`, `config_edit.USER_FIELD_KEYS`); values `auto` and `off`; default `auto`. A pack that sets it gets `validate`'s existing `workspace.*` warning and the value is ignored. It ships with all four obligations in Task 2: the Settings field, the `validate` check, a `test_config_edit.py` case, a playbook §14 line.
- `workspace.graph` gains a Settings field. Its meaning and validation are unchanged.
- **No other config key** (Boundaries: "Ask first: … a config key beyond `workspace.graph_refresh`"). The budget is two constants in `graph_refresh.py`, `MAX_BUILDS_PER_PASS` and `PASS_BUDGET_S`, set from the measured values in "Measurements" below (Decision 25). The provisional values are 2 and 30.0.
- **The measurement happens outside any run.** `graph build` refuses inside a run, and the spec's Boundaries say "Never: … refresh an index inside a run". No task of this plan runs `graph build` on the user's workspace; Task 1 only copies the recorded numbers.
- **What a pass never does:** fetch; download (every build is `download=False`; `graph build` stays the only command that may download the parser's packages); write inside a checkout; run when `AGENTFLOW_RUN` or `AGENTFLOW_GRAPH_SNAPSHOT` is in the environment, even if empty; stop on one repository's failure (a failure is that repository's note and state).
- **The budget is checked before each build, never during one.** A started build runs to its end with no deadline, so a large repository's first build is never thrown away. A pass starts no further build once it has built `MAX_BUILDS_PER_PASS` or `PASS_BUDGET_S` seconds have passed.
- **The machine-wide files** live in `<pack.user_state_root()>/graph/`, beside `links.sqlite`: `refresh.lock` (the flock a pass holds), `refresh.json` (the status, written with `safeio.write_text`), `refresh.log` (the pass's output, appended with `safeio.open_append`).
- **`refresh.json` is untrusted input to every reader.** It is read with `safeio.read_bytes(path, STATUS_BYTES_MAX)` and parsed by `graph_refresh.parse_status`, which returns None on any field out of shape. No reader prints a value the parser did not check.
- **Which repositories a pass refreshes:** with `workspace.graph` on, the members whose `indexed` is true (`graph_workspace.placements()`); a member with a placement note is not built and its state is `refused`. Otherwise, the repositories the starter passed with `--repo`, each a main checkout whose pack has `graph.enabled` (§0's one-repository case).
- **Status lines are text from checked values only:** labels through `doctor.printable`, commits cut to 12 hex characters, dates through `graph_impact.indexed_on`.
- **Commits:** one imperative sentence ending with the `Co-Authored-By` trailer from `project.commit_trailer`. Run `uvx ruff@0.17.4 check .` and see `All checks passed!` before every commit.
- Test command prefix (written `PYTEST` below): `uv run --no-project --with pyyaml --with pytest pytest --import-mode=prepend -q`.

## Measurements

> Filled in by the user before this plan is approved, by running the steps below from a normal shell in the main checkout, **outside any agentflow run**. Until the table holds numbers, Task 1 stops as `blocked` (changed by task 1 question q1: B, below: the provisional budget is kept). The user gives the table and the two constants in the plan approval's request-changes note, and the refine round writes them here (decided 2026-12-05, plan question q1: A; Decision 25 holds).

Steps (for the user):
1. `agentflow workspace list --json` and `agentflow config show --effective workspace`: expect 17 repositories and `workspace.graph: true`.
2. `time agentflow graph build --all --full`: each repository's `(N ms)` from its block's summary line, the wall time, and the sum of the blocks (wall time minus the sum approximates the relink).
3. `time agentflow graph build --all` right after step 2 (nothing moved), plus the total time of `git -C <path> rev-parse --verify origin/<base>` over the 17 repositories.
4. `git -C <path> fetch` in each repository, then `time agentflow graph build --all`: the ms of each repository whose commit moved. If none moved, use step 2's times as the upper bound and say so.
5. The constants, by this rule: `median_delta` is the median of step 4 in seconds; `PASS_BUDGET_S = 30.0` when `median_delta <= 15`, else `min(120.0, 5 * ceil(2 * median_delta / 5))`; `MAX_BUILDS_PER_PASS = max(1, min(5, floor(PASS_BUDGET_S / max(median_delta, 1.0))))`.

| Repository | First build ms | No-change build ms | Delta build ms |
|---|---|---|---|
| (not measured yet) | | | |

- rev-parse total (step 3): not measured yet. If over 2 s, say so here: the dashboard starts a pass every 60 s.
- Relink estimate: not measured yet.
- `MAX_BUILDS_PER_PASS`: not measured yet. `PASS_BUDGET_S`: not measured yet. Date: not measured yet.
- **Decided 2026-12-05 (task 1 question q1: B):** the plan was approved without these numbers, so K9w keeps the provisional constants, `MAX_BUILDS_PER_PASS = 2` and `PASS_BUDGET_S = 30.0`. Decision 25 stays open until a later measurement replaces them; Task 1 sets no budget and only records that it is provisional.

## Review Focus

1. **A run starts while a pass builds the same repository.** The run's pin and the pass share `build.lock`. The pin already fails open (`graph_stale`; the run goes on with no pack). When the pass is refused, the repository's state is `busy` with the note "another build is running", and the next pass retries it. Test in Task 5.
2. **A base branch with no commit** (a fresh clone with no `origin/<base>` and no local branch). `graph_git.base_commit` returns None, the state is `no_commit`, no build is tried, and it counts as neither moved nor failed. Test in Task 3.
3. **A corrupt, truncated, oversized or hostile `refresh.json`** (10 MB, non-JSON, a label with control characters, a negative count, a non-hex commit). Every reader acts as if there were no file: `status --all` prints no refresh line and the Graph tab shows no freshness line. Tests in Tasks 3 and 7.
4. **`workspace.graph_refresh` turned `off` during a pass.** The pass reads the user file again before each build, finishes the build it is in, and starts no other. Test in Task 5.
5. **The starter called while a pass runs** (the dashboard every 60 s, the queue every tick). `start` checks the lock first and spawns nothing; a process that wins a race still exits at once, because `run_pass` takes the lock without waiting. Tests in Tasks 5 and 6.

---

### Task 1: Record the measured refresh budget

The numbers in "Measurements" replace the provisional budget before any code uses it (Decision 25). A document change only. **Changed 2026-12-05 (q1: B):** nothing was measured, so this task keeps the provisional budget (2 and 30.0) and follows Steps 1b and 3b below instead of Steps 1 to 3.

**Depends on:** none

**Files:**
- Modify: `docs/agentflow-agentflow-knowledge-graph-k9-proposal.md` (§0, the sentence that starts "The bound is a constant"; Open Questions' resolved item 13)

**Interfaces:**
- Produces: the values of `MAX_BUILDS_PER_PASS: int` and `PASS_BUDGET_S: float`, which Task 3 writes into `graph_refresh.py` (with q1: B, the provisional 2 and 30.0).

- [x] **(Superseded by Step 1b, q1: B; skip.) Step 1: Read the "Measurements" section of this plan.** If any of `MAX_BUILDS_PER_PASS`, `PASS_BUDGET_S` or the date still says "not measured yet", stop with `status: blocked` and the summary "the refresh budget is not measured yet: the user runs the plan's Measurements steps outside a run". Never run `graph build` or `git fetch` yourself.
- [x] **(Superseded by Step 1b, q1: B; skip.) Step 2: Check the constants against the rule** in Measurements step 5 using the table's delta column. If they disagree, stop with `needs_human` naming both values.
- [x] **(Superseded by Step 3b, q1: B; skip.) Step 3: Update the proposal.** In §0, replace "provisionally 2 repositories or 30 seconds per pass, whichever comes first, replaced by numbers measured on the 17-repository workspace in the K9w plan's first task, before K9w ships" with "`MAX_BUILDS_PER_PASS` repositories or `PASS_BUDGET_S` seconds per pass, whichever comes first (<N> and <S>, measured on the 17-repository workspace on <date>)". In Open Questions' resolved item 13, replace "provisionally 2 repositories or 30 seconds per pass" with "<N> repositories or <S> seconds per pass, measured on <date>".
- [x] **Step 1b (replaces Steps 1 and 2, q1: B): Keep the provisional budget.** Do not stop as `blocked`: the Measurements section records that the budget is provisional, `MAX_BUILDS_PER_PASS = 2` and `PASS_BUDGET_S = 30.0`. Never run `graph build` or `git fetch` yourself.
- [x] **Step 3b (replaces Step 3, q1: B): Update the proposal.** In §0, replace "replaced by numbers measured on the 17-repository workspace in the K9w plan's first task, before K9w ships" with "to be replaced by numbers measured on the 17-repository workspace; K9w ships with these provisional values (decided 2026-12-05)". Leave Open Questions' resolved item 13's "provisionally 2 repositories or 30 seconds per pass" as it is, and add to Decision 25 one sentence: "The K9w plan was approved without the measurement, so K9w ships the provisional constants and this decision stays open until a measurement replaces them."
- [x] **Step 4: Commit.** Message: "Record that the graph refresh budget stays provisional." (q1: B; the original message was "Set the graph refresh budget from the measured workspace.")

---

### Task 2: `workspace.graph_refresh` and the two Settings fields

**Depends on:** none

**Files:**
- Modify: `agentflow/layers.py`: `USER_KEYS` (:26), `WORKSPACE_KEYS` (:36), `WorkspaceSettings` (:432), `workspace_settings` (:456)
- Modify: `agentflow/config_edit.py`: `_USER_SECTIONS` (:1102), section "Across repositories"
- Modify: `docs/agentflow-playbook.md`: §14 (the `workspace.graph` line, and a new `workspace.graph_refresh` line after it); §17 "What it writes" (both keys under Across repositories)
- Test: `agentflow/tests/test_layers.py`, `agentflow/tests/test_config_edit.py` (replace `test_workspace_graph_is_not_on_the_user_form` at :2285), `agentflow/tests/test_config.py` (beside `test_a_pack_that_sets_the_cap_or_the_digest_gets_a_warning` at :44)

**Interfaces:**
- Produces: `layers.REFRESH_VALUES = ("auto", "off")`; `layers.WorkspaceSettings.graph_refresh: str = "auto"`, placed last among the fields so positional construction elsewhere still works.

- [x] **Step 1: Write the failing tests.**

```python
# test_layers.py
def test_workspace_graph_refresh_is_personal_and_defaults_to_auto(tmp_path):
    user = tmp_path / "u.yaml"
    user.write_text("workspace:\n  graph_refresh: off\n", encoding="utf-8")
    assert load_user_settings(user).workspace.graph_refresh == "off"
    assert load_user_settings(tmp_path / "none.yaml").workspace.graph_refresh == "auto"

@pytest.mark.parametrize("value", ["on", True, 1, [], "AUTO"])
def test_workspace_graph_refresh_must_be_auto_or_off(tmp_path, value):
    user = tmp_path / "u.yaml"
    user.write_text(yaml.safe_dump({"workspace": {"graph_refresh": value}}), encoding="utf-8")
    with pytest.raises(LayerError) as err:
        load_user_settings(user)
    assert "workspace.graph_refresh" in str(err.value) and "auto or off" in str(err.value)

# test_config_edit.py, replacing test_workspace_graph_is_not_on_the_user_form
def test_workspace_graph_and_refresh_are_on_the_user_form(tmp_path):
    assert ("workspace", "graph") in config_edit.USER_FIELD_KEYS
    assert ("workspace", "graph_refresh") in config_edit.USER_FIELD_KEYS
    # fields of user_form_fields(...): graph is kind "bool"; graph_refresh has options ["auto", "off"]
```

  Read `user_form_fields` (`config_edit.py:1250`) for the real field shape before writing the field assertions. Add `test_workspace_graph_and_refresh_save_to_the_user_file`, shaped like `test_the_cap_and_the_digest_save_to_the_user_file` (:1940): `propose_user` + `save_user` with `graph: true` and `graph_refresh: off`, then `load_user_settings` reads both; a third value (`"sometimes"`) is refused and writes nothing. In `test_config.py`, a pack that sets `workspace.graph_refresh: off` gets a `validate` warning naming the key, as the digest case does.
- [x] **Step 2: Run them to see them fail.** `PYTEST agentflow/tests/test_layers.py agentflow/tests/test_config_edit.py agentflow/tests/test_config.py -k "graph_refresh or graph_and_refresh"`. Expected: FAIL (unknown key, no field).
- [x] **Step 3: Implement.**
  - `layers.py`: add `"workspace.graph_refresh"` to `USER_KEYS` and `"graph_refresh"` to `WORKSPACE_KEYS`. In `workspace_settings`, an absent value gives `"auto"`; a value outside `REFRESH_VALUES` (strings only; `True` is refused) raises `LayerError("workspace.graph_refresh", "must be auto or off")`, following how `digest` is checked.
  - `config_edit._USER_SECTIONS`, "Across repositories", after `digest`: `(("workspace", "graph"), "Index and link every repository of the workspace, with or without an agentflow pack", {"kind": "bool"})` and `(("workspace", "graph_refresh"), "Keep the indexes current", {"kind": "enum", "options": list(layers.REFRESH_VALUES)})`.
  - Check `dashboard.user_saved` and the rescan key set near `dashboard.py:219`: neither key needs a rescan or a restart, because a pass reads the user file each time.
  - Playbook §14: the `workspace.graph` line drops "Not on the Settings page: edit it in your user file" and says "On the Settings page under Across repositories". New line: "`workspace.graph_refresh`: `auto` (the default) or `off`. With `auto` and `workspace.graph` on, the dashboard and the queue keep each indexed repository's index at its base commit in the background (section 17, "Keeping the indexes current"); `off` leaves builds to `agentflow graph build`. User file only: a pack that sets it gets a `validate` warning and the value is ignored." §17 "What it writes": add both keys.
- [x] **Step 4: Run the tests to see them pass**, plus the whole of `test_layers.py`, `test_config_edit.py`, `test_config.py` and `test_dashboard.py`. Expected: PASS.
- [x] **Step 5: Commit.** Message: "Put workspace.graph and the new workspace.graph_refresh user key on the Settings page."

---

### Task 3: The pure rules (`graph_refresh.py`)

**Depends on:** Task 1

**Files:**
- Create: `agentflow/graph_refresh.py`
- Test: `agentflow/tests/test_graph_refresh.py`

**Interfaces:**
- Produces:

```python
MAX_BUILDS_PER_PASS: int          # Task 1's value
PASS_BUDGET_S: float              # Task 1's value
STATUS_BYTES_MAX = 262_144
STATUS_ROWS_MAX = 256             # = layers.MAX_WORKSPACE_ENTRIES
STATES = ("current", "built", "moved", "busy", "failed", "no_commit", "refused")
NOTE_MAX = 200
BUSY_NOTE = "another build is running"

@dataclass(frozen=True)
class Candidate:
    id: str; label: str
    built_at: float | None        # the store's meta `built_at`; None: never built
    indexed: str | None           # the store's meta `commit`
    base: str | None              # graph_git.base_commit; None: no commit to index
    note: str | None = None       # a placement refusal: never built

def moved(c: Candidate) -> bool                          # base is not None and base != indexed and note is None
def due(cands: Sequence[Candidate]) -> list[Candidate]    # the moved ones: never-built first, then built_at ascending, then id
def may_build(built: int, elapsed_s: float) -> bool      # built < MAX_BUILDS_PER_PASS and elapsed_s < PASS_BUDGET_S
def refused_here(environ: Mapping[str, str]) -> str | None  # "inside an agentflow run (<NAME> is set)" or None
def state_of(c: Candidate, built: bool, error: str | None) -> str  # one of STATES

@dataclass(frozen=True)
class RepoStatus:
    id: str; label: str; commit: str; built_at: float | None; behind: int | None
    state: str; dropped: int; note: str

@dataclass(frozen=True)
class Status:
    running: bool; started_at: float; finished_at: float | None; repos: tuple[RepoStatus, ...]
    @property
    def current(self) -> int      # rows whose state is "current" or "built"

def status_json(status: Status) -> dict   # {"version": 1, ...}
def parse_status(raw: object) -> Status | None
```

- [x] **Step 1: Write the failing tests.**
  - `test_moved`: `indexed="a"*40, base="b"*40` has moved; the same commit has not; `base=None` has not (Review Focus 2); one with a `note` has not.
  - `test_due_orders_never_built_first_then_oldest`: `built_at` `None`, 100.0, 50.0, `None` with ids `d`, `c`, `b`, `a`, all moved: `[c.id for c in due(...)] == ["a", "d", "b", "c"]`.
  - `test_may_build`: `may_build(0, 0.0)` is True; `may_build(MAX_BUILDS_PER_PASS, 0.0)` and `may_build(0, PASS_BUDGET_S)` are False.
  - `test_refused_here`: `{"AGENTFLOW_RUN": ""}` and `{"AGENTFLOW_GRAPH_SNAPSHOT": "x"}` each give a string naming the variable; `{}` gives None.
  - `test_state_of`: built → `"built"`; not built, not moved → `"current"`; `base=None` → `"no_commit"`; a note → `"refused"`; `error=BUSY_NOTE` → `"busy"`; any other error → `"failed"`; moved, not built, no error → `"moved"`.
  - `test_status_round_trips`: `parse_status(status_json(s)) == s` for a status with two rows.
  - `test_parse_status_refuses_bad_shapes` (Review Focus 3), each None: not a dict; `version` 2; a missing key; `running` not a bool; a negative `behind` or `dropped`; a `commit` neither 40 lowercase hex nor `""`; a `state` outside `STATES`; more than `STATUS_ROWS_MAX` rows; a `built_at` of `float("nan")` or `float("inf")`; a label holding `"\x1b"`; an id outside the id pattern.
  - `test_parse_status_cuts_long_notes`: a row's note is cut to `NOTE_MAX` characters, never refused; a note's control characters are replaced, never printed.
- [x] **Step 2: Run them to see them fail.** `PYTEST agentflow/tests/test_graph_refresh.py`. Expected: FAIL, `ModuleNotFoundError`.
- [x] **Step 3: Implement `graph_refresh.py`.** Imports: stdlib and `layers` only (for `STATUS_ROWS_MAX`). A label is accepted when printable and 1 to 100 characters (`graph_workspace.LABEL_MAX`; copy the value, as `graph_workspace` reads files). An id must match the id pattern `graph_links` / `graph_workspace` use (`grep -n "_ID = " agentflow/graph_links.py agentflow/graph_workspace.py`); copy it the same way, with a comment naming its source.
- [x] **Step 4: Run the tests to see them pass.** Expected: PASS.
- [x] **Step 5: Commit.** Message: "Add the pure rules of a graph refresh pass."

---

### Task 4: How far behind, and what was dropped, in `graph status`

**Depends on:** none

**Files:**
- Modify: `agentflow/graph_git.py`: add `behind` (beside `_rev` :134)
- Modify: `agentflow/graph_store.py`: add `dropped`
- Modify: `agentflow/graph_report.py`: `status_lines` (:249), `status_json` (:291), new `dropped_line`
- Modify: `agentflow/flow.py`: `_graph_read` (:1704), the `status` branch passes the new values
- Test: `agentflow/tests/test_graph_git.py`, `agentflow/tests/test_graph_store.py`, `agentflow/tests/test_graph_cli.py`

**Interfaces:**
- Produces:

```python
graph_git.behind(repo: Path, old: str, new: str) -> int | None
    # `git rev-list --count --end-of-options <old>..<new>`; None unless both are full ids of commits in `repo`
graph_store.dropped(conn) -> dict[str, int]
    # from `files.note`, split on "; ": "dropped <N> <kind> with names outside …" adds N to <kind>;
    # "cut <kind> from <N> to <M>" and "cut <kind> to <M>" add 1 to "cut"
graph_report.dropped_line(counts: Mapping[str, int]) -> str | None
    # "dropped: 12 definitions, 3 references (names outside the identifier set); 2 lists cut at their cap"; None when all are 0
graph_report.status_lines(meta, counts, now, languages=None, *, behind: int | None = None,
                          dropped: Mapping[str, int] | None = None, base: str = "") -> list[str]
graph_report.status_json(meta, counts, now, languages=None, *, behind=None, dropped=None) -> dict
    # gains "behind": int | None and "dropped": {kind: n} (C6: keys are only added)
```

  `status_lines`' first line becomes `graph: <sha12>, built <age>, <n> commits behind <base>` (`1 commit behind` in the singular) when `behind >= 1`, and is unchanged when `behind` is 0 or None, so existing status tests pass unchanged. `dropped_line` goes after the left-out line.

- [x] **Step 1: Write the failing tests.**
  - `test_behind_counts_commits` (temp repo, three commits): `behind(repo, c1, c3) == 2`; `behind(repo, c3, c3) == 0`; `behind(repo, "x", c3) is None`; `behind(repo, "-n", c3) is None`; `behind(repo, "0"*40, c3) is None`.
  - `test_dropped_sums_notes`: file rows with notes `"dropped 2 definitions with names outside [A-Za-z0-9_$.]"`, `"cut imports from 900 to 500; dropped 1 references with names outside [A-Za-z0-9_$.]"`, `"cut sections to 200"` and `""` give `{"definitions": 2, "references": 1, "cut": 2}`. A note `"dropped 99999999999 x with names outside"` (over 9 digits) adds nothing.
  - `test_graph_cli.py::test_status_shows_behind_and_dropped`: build a fixture repo, commit once more on its base branch without building; `graph status` prints `1 commit behind`; with a `.py` file holding `def café(): ...`, it prints a `dropped:` line naming `definitions`; `graph status --json` has `"behind": 1` and `"dropped": {"definitions": 1}`.
- [x] **Step 2: Run them to see them fail.** `PYTEST agentflow/tests/test_graph_git.py agentflow/tests/test_graph_store.py agentflow/tests/test_graph_cli.py -k "behind or dropped"`. Expected: FAIL.
- [x] **Step 3: Implement.**
  - `graph_git.behind` uses `_git` and `_is_id`, as `_rev` does, with a 64-byte output limit, and parses one int.
  - `graph_store.dropped` reads `SELECT note FROM files WHERE note != ''` and applies anchored regexes to each `"; "` part: `^dropped (\d{1,9}) ([a-z_]{1,32}) with names outside` and `^cut [a-z_]{1,32} (from \d{1,9} )?to \d{1,9}$`. A part cut short by `graph_build`'s `NOTE_MAX` matches neither and counts nothing.
  - In `_graph_read`'s status branch, `behind` comes from the store's `meta["commit"]` and `graph_git.base_commit(repo, base)`, with `base` from `cfg.project.base_branch`, or `graph_workspace.settings_for(member).base_branch` for a member with no pack (as `_graph_all` does). With a snapshot (inside a run), `behind` is None.
- [x] **Step 4: Run the tests to see them pass**, plus the whole of `test_graph_cli.py` and `test_graph_report*.py` if present. Expected: PASS.
- [x] **Step 5: Commit.** Message: "Show in graph status how far an index is behind its base branch and how many names its extractors dropped."

---

### Task 5: The pass (`graph_refresh_run.py`)

**Depends on:** Task 2, Task 3, Task 4

**Files:**
- Create: `agentflow/graph_refresh_run.py`
- Test: `agentflow/tests/test_graph_refresh_run.py`

**Interfaces:**
- Consumes: Task 2's `WorkspaceSettings.graph_refresh`; all of Task 3; Task 4's `graph_git.behind` and `graph_store.dropped`. Existing: `graph_workspace.placements()` (:255), `settings_for(member)` (:366), `enabled()` (:85), `relink(focus=None, *, deadline=None)` (:526, raises `graph_links.LinksBusy`), `graph_build.build_with(repo, settings, *, download=False, …)` (:241), `graph_build.build(repo, cfg, download=False)` (:231), `graph_git.base_commit` (:143), `graph_store.open_read` (:200), `layers.load_user_settings()` (:542), `pack.user_state_root()` (:134).
- Produces:

```python
LOCK, STATUS, LOG = "refresh.lock", "refresh.json", "refresh.log"
def graph_dir() -> Path                    # pack.user_state_root() / "graph"
def pass_running() -> bool                 # a non-blocking flock try on refresh.lock, released at once
def read_status() -> graph_refresh.Status | None   # never raises
@dataclass(frozen=True)
class PassResult:
    built: tuple[str, ...]; failed: tuple[str, ...]; relinked: bool; notes: tuple[str, ...]
def run_pass(repos: Sequence[Path] = (), *, environ: Mapping[str, str] | None = None,
             clock: Callable[[], float] = time.monotonic, now: Callable[[], float] = time.time,
             ) -> PassResult | None        # None: refused in a run, or another pass holds the lock
def start(repos: Sequence[Path]) -> bool   # spawn a detached pass; never raises
def main(argv: Sequence[str]) -> int       # `--repo PATH` (repeatable); prints one line per repository and the notes
```

  `run_pass`, in order: (1) `refused_here`; (2) take the lock without waiting; (3) read `workspace.graph_refresh`, and `off` gives an empty `PassResult` with no status written; (4) build the candidates in workspace or `--repo` mode (Global Constraints), each store's meta read with `graph_store.open_read`, a missing store meaning never built; (5) write a `running: true` status; (6) build `due(...)` while `may_build(built, clock() - started)` holds, reading `workspace.graph_refresh` again before each build and stopping on `off`; (7) once, if `workspace.graph` is on and anything was built, `relink(None)`, a `LinksBusy` becoming a note; (8) `behind` and `dropped` per candidate from the store after the builds; (9) the final status with `running: false`. Every exception per repository becomes that row's `failed` state and note; nothing escapes but `KeyboardInterrupt`.

  `start(repos)` returns False and spawns nothing when `refused_here(os.environ)` is set, the user file does not load, `graph_refresh != "auto"`, `workspace.graph` is off and `repos` is empty, or `pass_running()`. Otherwise it runs `subprocess.Popen([sys.executable, str(Path(__file__).resolve()), *(f"--repo={p}" for p in repos)], cwd=graph_dir(), stdin=DEVNULL, stdout=log, stderr=STDOUT, start_new_session=True)` with `log = safeio.open_append(graph_dir() / LOG)`, and returns True. The module ends with the same `sys.path` bootstrap as `flow.py:26-29`, under `if __name__ == "__main__": sys.exit(main(sys.argv[1:]))`.

- [x] **Step 1: Write the failing tests.** Real temp repos (as `test_graph_workspace.py` builds them); `XDG_STATE_HOME` is isolated by `conftest.py`; a user file with `workspace.roots` and `workspace.graph: true`; a fake `clock` returning set values.
  - `test_nothing_moved_builds_nothing`: after a pass builds both repositories, a second pass builds none, leaves every row `current`, calls `graph_build.build_with` zero times and `graph_git.base_commit` once per repository (both patched to count, the latter wrapping the real one).
  - `test_moved_base_builds_and_relinks`: commit in one repository after a pass; the next pass has `built == (that id,)`, `relinked is True`, and that row `behind == 0`.
  - `test_budget_stops_new_builds_not_a_running_one`: three moved repositories, `MAX_BUILDS_PER_PASS` patched to 5, the clock past `PASS_BUDGET_S` after the first build: exactly one built, the other two `moved`, and the next pass builds them oldest first.
  - `test_max_builds`: `MAX_BUILDS_PER_PASS` patched to 1: one pass builds one repository.
  - `test_refused_in_a_run`: `run_pass(environ={"AGENTFLOW_RUN": ""})` is None and writes no status file.
  - `test_off_does_nothing`: with `graph_refresh: off`, an empty result and no status file.
  - `test_turned_off_mid_pass` (Review Focus 4): the user file switches to `off` after the first build: one built, the other `moved`.
  - `test_build_lock_held_is_busy` (Review Focus 1): hold the repository's `build.lock` with `fcntl.flock`: the row is `busy` with note `BUSY_NOTE`.
  - `test_one_failure_does_not_stop_the_others`: `settings_for` raises for one member: its row is `failed`, the other is built.
  - `test_no_pack_member_is_built_and_nothing_written_in_it`: a member with no `.agentflow/` is built, and `git status --porcelain --ignored` in it is empty afterwards.
  - `test_repo_mode_without_workspace_graph`: `workspace.graph` off, `run_pass([repo])` for a pack with `graph.enabled: true` builds it, and `relinked is False`.
  - `test_second_pass_while_one_holds_the_lock` (Review Focus 5): with the lock held, `run_pass()` is None and `pass_running()` is True; with `subprocess.Popen` patched, `start([repo])` is False and never calls it.
  - `test_start_spawns_detached`: with `Popen` patched, `start([repo])` is True; the argv ends with `--repo=<repo>`; the call has `start_new_session=True` and `cwd=graph_dir()`.
  - `test_builds_never_download`: `graph_build.build_with` patched to record kwargs: `download` is False every time.
  - `test_status_file_is_not_followed_through_a_symlink`: `refresh.json` is a symlink to a file outside the graph dir: the pass does not write through it, and `read_status()` is None.
- [x] **Step 2: Run them to see them fail.** `PYTEST agentflow/tests/test_graph_refresh_run.py`. Expected: FAIL, `ModuleNotFoundError`.
- [x] **Step 3: Implement `graph_refresh_run.py`** to the interfaces. The lock follows `pr_sync_run._pass_lock` (:55) but creates the directory with `safeio.ensure_dir` and opens the file with `O_NOFOLLOW`, as `graph_build._locked` (:167) does.
- [x] **Step 4: Run the tests to see them pass**, plus `test_graph_workspace.py` and `test_graph_build.py`. Expected: PASS.
- [x] **Step 5: Commit.** Message: "Add the graph refresh pass: one rev-parse per repository, delta builds within a budget, one relink."

---

### Task 6: The dashboard and the queue start passes

**Depends on:** Task 5

**Files:**
- Modify: `agentflow/dashboard.py`: a new `_graph_refresh_loop`, started in `_bring_up` (:797) for a workspace server and a single-repository server alike
- Modify: `agentflow/module_queue.py`: a new `_graph_refresh_if_due`, called in `run_queue` (:1141) right after `_pr_sync_if_due` (:1117)
- Test: `agentflow/tests/test_dashboard.py`, `agentflow/tests/test_module_queue.py`

**Interfaces:**
- Consumes: Task 5's `graph_refresh_run.start(repos) -> bool`.
- Produces: `dashboard.graph_refresh_round(server) -> bool` (one call to `start`, with `ctx.repo` for each of `server.live_contexts(server.snap)` whose `ctx.cfg` has `graph.enabled`); `module_queue._graph_refresh_if_due(cfg, repo, say) -> None`.

- [x] **Step 1: Write the failing tests.**
  - `test_graph_refresh_round_passes_the_graph_enabled_repositories`: a workspace server with two live contexts, one with `graph.enabled`; with `start` patched, it is called once with that repository's path.
  - `test_graph_refresh_loop_runs_at_once_then_every_rescan`: the loop calls the round before its first wait; use the stopping event as the existing loop tests do (`grep -n "_rescan_loop\|_refresh_loop" agentflow/tests/test_dashboard.py`).
  - `test_queue_starts_a_graph_refresh_each_tick`: `run_queue(..., once=True)` with `start` patched to return True says `"graph: started a refresh pass in the background"`; patched to raise, it says `"graph: could not start a refresh pass: …"` and the queue goes on.
- [x] **Step 2: Run them to see them fail.** `PYTEST agentflow/tests/test_dashboard.py agentflow/tests/test_module_queue.py -k graph_refresh`. Expected: FAIL.
- [x] **Step 3: Implement.** `_graph_refresh_loop` is `while not server.stopping.is_set(): graph_refresh_round(server); server.stopping.wait(RESCAN_EVERY_S)` in a daemon thread. `_graph_refresh_if_due` calls `start([repo] if cfg.graph.enabled else [])`, says the line only when it returns True, and catches every exception into the "could not start" line, as `_pr_sync_if_due` does.
- [x] **Step 4: Run the tests to see them pass**, plus the whole of `test_dashboard.py` and `test_module_queue.py`. Expected: PASS.
- [x] **Step 5: Commit.** Message: "Start a graph refresh pass from the dashboard and each queue tick, in the background."

---

### Task 7: Freshness in `graph status --all` and on the Graph tab

**Depends on:** Task 5

**Files:**
- Modify: `agentflow/graph_report.py`: new `refresh_lines`
- Modify: `agentflow/flow.py`: `_graph_all` (:1970) prints `refresh_lines(read_status(), time.time())` before the first block of `status --all`
- Modify: `agentflow/graph_view.py`: `info()` (:100) gains `"freshness"`
- Modify: `agentflow/dashboard_ui/graph.js`: a freshness line beside `indexedLine` (:121), from `/api/info` (read at :207)
- Test: `agentflow/tests/test_graph_cli.py`, `agentflow/tests/test_graph_view.py`, `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Consumes: Task 5's `graph_refresh_run.read_status()`.
- Produces:
  - `graph_report.refresh_lines(status: graph_refresh.Status | None, now: float) -> list[str]`: `[]` for None; else `refresh: <current> of <total> indexes current; a pass is running` or `refresh: <current> of <total> indexes current; last pass <age> ago`; then one line per row not current, `  <label>  <state>  <n> commits behind  <note>`; then `dropped: <n> names across <k> repositories (graph status in each says which)` when any are.
  - `graph_view.freshness() -> dict | None`: None with no status; else `{"running": bool, "current": int, "total": int, "dropped": int, "repos": [{"label", "commit" (12 hex), "indexed_on", "behind", "state"}]}`, only the rows not current, at most 20.
  - `graph.js` `freshnessLine(f)`: a `<p class="muted graph-fresh">` set as text, e.g. `Indexes: 15 of 17 current · Shop.Orders 3 commits behind · a refresh pass is running · 12 names dropped`; null when `f` is null.

- [x] **Step 1: Write the failing tests.**
  - `test_status_all_prints_the_refresh_line`: a valid `refresh.json`; `graph status --all` starts with `refresh: 1 of 2 indexes current`.
  - `test_status_all_ignores_a_bad_status_file` (Review Focus 3): for non-JSON, 300 KB of `[`, and a label holding `\x1b[31m`: no `refresh:` line, the exit code unchanged, no escape byte printed.
  - `test_info_has_freshness`: `graph_view.info(...)["freshness"]` has the shape above, and is None with no file.
  - `test_dashboard_js.py`: `freshnessLine` builds the text above from a sample, returns null for null, and sets a label holding `<b>x</b>` as text (`textContent` equals the label); the existing `innerHTML` scan stays green.
- [x] **Step 2: Run them to see them fail.** `PYTEST agentflow/tests/test_graph_cli.py agentflow/tests/test_graph_view.py agentflow/tests/test_dashboard_js.py -k "refresh or freshness"`. Expected: FAIL.
- [x] **Step 3: Implement** to the interfaces; `graph.js` stores `graph.freshness` when `/api/info` is read and renders the line where it renders `indexedLine`.
- [x] **Step 4: Run the tests to see them pass**, plus the whole of `test_graph_view.py` and `test_dashboard_js.py`. Expected: PASS.
- [x] **Step 5: Commit.** Message: "Show each index's freshness and the dropped names in graph status --all and on the Graph tab."

---

### Task 8: The oldest sibling's date in a run's cross-repository group

**Depends on:** none

**Files:**
- Modify: `agentflow/context_pack.py`: `ImpactBlock` (:92) gains `oldest`; the heading in `_group` (:330)
- Modify: `agentflow/graph_lane.py`: `impact_block` (:101) sets `oldest`
- Test: `agentflow/tests/test_context_pack.py`, `agentflow/tests/test_graph_lane.py`

**Interfaces:**
- Produces: `context_pack.ImpactBlock.oldest: str = ""` (a `YYYY-MM-DD` date or `""`, the last field); `context_pack.IMPACT_HEADING_DATED = "Used outside this repository (each repository as it was last indexed, the oldest on {date}; nothing there was changed):"`.

- [x] **Step 1: Write the failing tests.**
  - `test_impact_heading_names_the_oldest_index`: `oldest="2026-12-01"` renders `IMPACT_HEADING_DATED` with that date.
  - `test_impact_heading_without_a_date_is_unchanged`: with `""` or `"2026-13-99x"` (fails `^\d{4}-\d{2}-\d{2}$`), the heading is today's `IMPACT_HEADING`.
  - `test_impact_block_oldest_is_the_earliest_group_date`: groups with `built_at` on 2026-12-01 and 2026-12-03 give `oldest == "2026-12-01"`; a group whose date is `graph_impact.DATE_UNKNOWN` is ignored.
- [x] **Step 2: Run them to see them fail.** `PYTEST agentflow/tests/test_context_pack.py agentflow/tests/test_graph_lane.py -k "oldest or impact_heading"`. Expected: FAIL.
- [x] **Step 3: Implement.** `_group` uses the dated heading only when `oldest` matches the regex; the heading counts toward the token cap as before.
- [x] **Step 4: Run the tests to see them pass**, plus the whole of `test_context_pack.py` and `test_graph_lane.py` (the cap tests included). Expected: PASS.
- [x] **Step 5: Commit.** Message: "Name the oldest sibling index's date in the run's Used outside this repository group."

---

### Task 9: Docs, the changelog, the version bump and the full checks

**Depends on:** Task 1, Task 2, Task 3, Task 4, Task 5, Task 6, Task 7, Task 8

**Files:**
- Modify: `docs/agentflow-playbook.md`: §17 a new "Keeping the indexes current" subsection (what starts a pass, the budget, `refresh.log` and `refresh.json`, what a pass never does, the one-repository case); §18 the `graph status` lines for behind, dropped and `refresh:`; §12 one troubleshooting line, "an index stays behind", pointing at `refresh.log`, the `busy` and `failed` states and `workspace.graph_refresh`
- Modify: `CLAUDE.md`: one sentence in the knowledge graph paragraph naming `graph_refresh.py` (pure) and `graph_refresh_run.py` (the pass, a detached child the dashboard and the queue start)
- Modify: `docs/plans/2026-12-05-agentflow-knowledge-graph-k9w.md`: replace its body with one line, "Superseded by `docs/plans/2026-12-05-agentflow-knowledge-graph-k9-agentflow-knowledge-graph-k9.md`." under its title, so the backlog's `plan:` key still resolves
- Modify: `docs/agentflow-agentflow-knowledge-graph-k9-proposal.md`: in Contracts, "in the K9w plan's Interfaces" names this plan's path
- Modify: `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` (`ENGINE_VERSION`)

- [ ] **Step 1: Write the docs above.** Task 2's §14 lines stay as written.
- [ ] **Step 2: Add the changelog entries** under `## [Unreleased]`, `Added`: "the Settings page's Across repositories has `workspace.graph` and the new `workspace.graph_refresh`; with both on, the dashboard and the queue keep every indexed repository's knowledge graph current in the background"; "`graph status` shows how far an index is behind its base branch and how many names its extractors dropped; `status --all` and the Graph tab show each index's freshness".
- [ ] **Step 3: Bump the version** to the next minor past `main`'s (`3.44` while `main` is at `3.43`; check with `git show origin/main:agentflow/pack.py | grep ENGINE_VERSION`) in `pyproject.toml` and `ENGINE_VERSION`; rename `## [Unreleased]` to `## [3.44] - <today>` and open a fresh `## [Unreleased]`.
- [ ] **Step 4: Verify.**
  - `PYTEST agentflow/tests/test_packaging.py agentflow/tests/test_portability.py`: PASS.
  - `git diff --exit-code agentflow/tests/fixtures/explain/`: no diff.
  - `bin/agentflow validate`: prints `0 warnings`.
  - `uvx ruff@0.17.4 check .`: `All checks passed!`.
  - The full suite runs in the runner's `engine_tests` gate.
- [ ] **Step 5: Commit.** Message: "Document the graph refresh and release 3.44."

The final whole-branch review uses the `security-auditor` agent, focused on: the detached spawn's argv, cwd and environment; the three machine-wide files (symlinks, the read size cap, the parser's refusals); that no pass downloads, fetches or writes in a checkout; the new user key's validation in `layers.py`.

## Not in K9w

- The card's index age: `graph card` arrives in K9b and reuses `graph_report.refresh_lines` and the store's meta.
- The `repos` map coloured by index age: K9v reads `graph_view.freshness()`.
