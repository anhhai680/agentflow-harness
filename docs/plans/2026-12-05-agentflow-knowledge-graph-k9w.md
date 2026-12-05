# Knowledge graph K9w: the workspace switch and freshness — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `workspace.graph` and a new user key `workspace.graph_refresh` (`auto` | `off`, default `auto`) are on the Settings page. A refresh pass started in the background by the dashboard and by each `agentflow queue` tick keeps every indexed repository's index at its base commit with no `graph build` typed. `graph status`, the Graph tab and a run's cross-repository group show how old each index is, how far behind it is, and how many names an extractor dropped.

**Architecture:** This follows the engine's pairing of a pure rule module with the code that acts on it.
- `agentflow/graph_refresh.py` is pure. It holds the budget constants, the order and due rules, the in-a-run refusal and the status file's shape and parser. It reads no file and no clock.
- `agentflow/graph_refresh_run.py` is the pass:
  - the machine-wide lock;
  - the candidates, one `rev-parse` each;
  - the delta builds, within the budget;
  - one relink;
  - the status file.

  It runs as a detached child process, `python graph_refresh_run.py --repo …`, started the way `module_queue.spawn_pr_sync` starts `sync-prs`. That is an internal entry point, not a CLI command, so the spec's command list is unchanged.
- The dashboard starts a pass from a loop on the rescan's cadence. The queue starts one on each tick after `_pr_sync_if_due`. Neither waits for it.

**Tech Stack:** Python 3.12, stdlib plus `pyyaml`, git (argv only, through `graph_git`), pytest, and node for `test_dashboard_js.py`.

**Spec:** `docs/agentflow-agentflow-knowledge-graph-k9-proposal.md` (Status: approved). Read these sections:
- §0 "The workspace switch and freshness (K9w)";
- Commands (the paragraph on config keys);
- Testing strategy ("Refresh tests (K9w)");
- Success criteria 10 and 11;
- Decisions 8, 13 and 25.

Before Task 2, load `security-and-hardening`, because the plan changes `layers.py`, which is on the security overlay's list. The final review uses the `security-auditor` agent.

## Global Constraints

- The engine stays stdlib + `pyyaml>=6`. No project strings in the engine (`test_portability.py`).
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical. Check with `git diff --exit-code agentflow/tests/fixtures/explain/`.
- **`workspace.graph_refresh`:**
  - It is a user key: `layers.USER_KEYS`, `layers.WORKSPACE_KEYS` and `USER_FIELD_KEYS`.
  - Its values are `auto` and `off`, and the default is `auto`.
  - A pack that sets it gets `validate`'s existing `workspace.*` warning, and the value is ignored.
  - It ships with all four obligations in Task 2: the Settings field, the `validate` check, a `test_config_edit.py` case and a playbook §14 line.
- `workspace.graph` gains a Settings field. Its meaning and its validation are unchanged.
- **No other config key is added.** The budget is two constants in `graph_refresh.py`: `MAX_BUILDS_PER_PASS` and `PASS_BUDGET_S`. They start at 2 and 30.0, and Task 1 replaces them with measured values (Decision 25).
- **What a pass never does:**
  - It never fetches.
  - It never downloads, because every build is `download=False`. `graph build` stays the only command that may download the parser's packages.
  - It never writes inside a checkout.
  - It never runs when `AGENTFLOW_RUN` or `AGENTFLOW_GRAPH_SNAPSHOT` is in the environment, even if empty.
  - It never stops on one repository's failure. A failure is that repository's note and state.
- **The budget is checked before each build, never during one.** A started build runs to the end with no deadline, so a large repository's first build is never thrown away. A pass starts no further build once it has built `MAX_BUILDS_PER_PASS` or `PASS_BUDGET_S` seconds have passed.
- **The machine-wide files** live in `<pack.user_state_root()>/graph/`, beside `links.sqlite`:
  - `refresh.lock`, the flock a pass holds;
  - `refresh.json`, the status, written with `safeio.write_text`;
  - `refresh.log`, the pass's output, appended with `safeio.open_append`.
- **`refresh.json` is untrusted input to every reader.** It is read with `safeio.read_bytes(path, STATUS_BYTES_MAX)` and parsed by `graph_refresh.parse_status`, which returns None on any field out of shape. A reader never prints a value from it that the parser did not check.
- **Which repositories a pass refreshes:**
  - With `workspace.graph` on: the workspace's members whose `indexed` is true (`graph_workspace.placements()`). A member with a placement note is not built; its state is `refused`.
  - Otherwise: the repositories the starter passed with `--repo`. Each must be a main checkout whose pack has `graph.enabled`. This is the one-repository case of §0.
- **Commits:** each commit message is one imperative sentence ending with the `Co-Authored-By` trailer from `project.commit_trailer`. Run `uvx ruff@0.17.4 check .` before every commit.
- **Status lines are text from checked values only:** labels through `doctor.printable`, commits cut to 12 hex characters, dates through `graph_impact.indexed_on`.

## Review Focus

1. **A run starts while a pass builds the same repository.** The run's pin and the pass share `build.lock`. The pin already fails open (a `graph_stale` event; the run goes on with no pack). When the pass is the one refused, the repository's state is `busy` with the note "another build is running", and the next pass retries it. Test in Task 5.
2. **A base branch with no commit.** This happens in a fresh clone with no `origin/<base>` ref and no local branch. `graph_git.base_commit` returns None, the state is `no_commit`, and no build is tried. It must not count as moved or as failed. Test in Task 3.
3. **A corrupt, truncated, oversized or hostile `refresh.json`.** That includes a 10 MB file, non-JSON, a label with control characters, a negative count or a commit that isn't hex. Every reader acts as if there were no file. `status --all` prints no refresh line, and the Graph tab shows no freshness line. Tests in Tasks 3 and 7.
4. **`workspace.graph_refresh` is turned `off` during a pass.** The pass reads the user file again before each build, finishes the build it is in, and starts no other. Test in Task 5.
5. **The starter is called while a pass is running.** The dashboard does this every 60 s and the queue on every tick. `start` checks the lock first and spawns nothing. A process that wins a race with another still exits at once, because `run_pass` takes the lock without waiting. Tests in Tasks 5 and 6.

---

### Task 1: Measure a refresh pass on the 17-repository workspace

The numbers this task records replace the provisional budget before any code uses it (Decision 25). The task commits a document change only.

**Files:**
- Modify: `docs/plans/2026-12-05-agentflow-knowledge-graph-k9w.md` (append a "Measurements" section at the end)
- Modify: `docs/agentflow-agentflow-knowledge-graph-k9-proposal.md` (§0, the sentence that starts "The bound is a constant")

**Interfaces:**
- Produces: the values of `MAX_BUILDS_PER_PASS: int` and `PASS_BUDGET_S: float`, which Task 3 writes into `graph_refresh.py`.

- [ ] **Step 1: Confirm the workspace.** Run `agentflow workspace list --json` and `agentflow config show --effective workspace`.
  Expected: 17 repositories, and `workspace.graph: true`. If either differs, stop and ask the user. Don't edit the user file in this task.
- [ ] **Step 2: Measure first builds.** Run `time agentflow graph build --all --full`.
  Record each repository's `(N ms)` from its block's summary line (`graph_report.build_lines`), the wall time, and the sum of the blocks. The wall time minus that sum approximates the relink.
- [ ] **Step 3: Measure a pass where nothing moved.**
  - Run `time agentflow graph build --all` right after Step 2, and record each block's ms.
  - For each repository, also time `git -C <path> rev-parse --verify origin/<base>` with its base branch from `config show --effective project.base_branch` (`detect.default_branch` for a repository with no pack), and record the total.
- [ ] **Step 4: Measure delta builds.**
  - Run `git -C <path> fetch` in each repository; this is the measurement only, a pass never fetches.
  - Then run `time agentflow graph build --all` and record the ms of each repository whose commit moved.
  - If none moved, use Step 2's times as the upper bound and say so in the record.
- [ ] **Step 5: Choose the constants by this rule and record them.**
  - `median_delta`: the median ms of Step 4, in seconds.
  - `PASS_BUDGET_S = 30.0` when `median_delta <= 15`, else `min(120.0, 5 * ceil(2 * median_delta / 5))`.
  - `MAX_BUILDS_PER_PASS = max(1, min(5, floor(PASS_BUDGET_S / max(median_delta, 1.0))))`.
  - Append the "Measurements" section to this plan: a table of each repository's first build, no-change build and delta build in ms, plus the rev-parse total, the relink estimate, the two chosen constants and the date.
  - If the rev-parse total of Step 3 is over 2 s, add a line saying so. The dashboard starts a pass every 60 s, so the Task 5 reviewer must see it.
- [ ] **Step 6: Update the proposal.** In §0, replace "provisionally 2 repositories or 30 seconds per pass, whichever comes first, replaced by numbers measured on the 17-repository workspace in the K9w plan's first task, before K9w ships" with "`MAX_BUILDS_PER_PASS` repositories or `PASS_BUDGET_S` seconds per pass, whichever comes first (<N> and <S>, measured on the 17-repository workspace on <date>)", using the values from Step 5.
- [ ] **Step 7: Commit.**

```bash
git add docs/plans/2026-12-05-agentflow-knowledge-graph-k9w.md docs/agentflow-agentflow-knowledge-graph-k9-proposal.md
git commit -m "Measure a graph refresh pass on the 17-repository workspace and set its budget."
```

---

### Task 2: `workspace.graph_refresh` and the two Settings fields

**Files:**
- Modify: `agentflow/layers.py`: `USER_KEYS`, `WORKSPACE_KEYS`, `WorkspaceSettings`, `workspace_settings`
- Modify: `agentflow/config_edit.py`: `_USER_SECTIONS` "Across repositories"
- Modify: `docs/agentflow-playbook.md`: §14 (the `workspace.graph` line, and a new `workspace.graph_refresh` line after it), §17 "What it writes" (add both keys under Across repositories)
- Test: `agentflow/tests/test_layers.py`, `agentflow/tests/test_config_edit.py`, `agentflow/tests/test_config.py` (or wherever the `workspace.*` pack warning is tested: `grep -n "WORKSPACE_KEYS\|workspace.digest" agentflow/tests/test_config*.py`)

**Interfaces:**
- Produces:
  - `layers.REFRESH_VALUES = ("auto", "off")`.
  - `layers.WorkspaceSettings.graph_refresh: str = "auto"`. It is placed last among the fields, so positional construction elsewhere still works.

- [ ] **Step 1: Write the failing tests.**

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

# test_config_edit.py: replaces test_workspace_graph_is_not_on_the_user_form
def test_workspace_graph_and_refresh_are_on_the_user_form(tmp_path):
    assert ("workspace", "graph") in config_edit.USER_FIELD_KEYS
    assert ("workspace", "graph_refresh") in config_edit.USER_FIELD_KEYS
    fields = {tuple(f["key"]): f for s in config_edit.user_form_fields(tmp_path / "u.yaml")["sections"] for f in s["fields"]}
    assert fields[("workspace", "graph")]["kind"] == "bool"
    assert fields[("workspace", "graph_refresh")]["options"] == ["auto", "off"]
    # a save writes both, and a third value is refused
    ...  # follow the shape of the existing `workspace.digest` save test: propose_user + save_user, then load_user_settings
```

Check the real shape of `user_form_fields` (`config_edit.py:1250`) and copy it into the assertions above. In the config test, add a case where a pack sets `workspace.graph_refresh: off`: `validate` warns and names the key, as it does for `workspace.digest`.

- [ ] **Step 2: Run the tests to see them fail.**
  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_layers.py agentflow/tests/test_config_edit.py -k "graph_refresh or graph_and_refresh" --import-mode=prepend -q`
  Expected: FAIL, because `graph_refresh` is an unknown key and the form has no field.
- [ ] **Step 3: Implement the key and the fields.**
  - In `layers.py`, add `"workspace.graph_refresh"` to `USER_KEYS` and `"graph_refresh"` to `WORKSPACE_KEYS`. In `workspace_settings`, an absent value gives `"auto"`, and any value outside `REFRESH_VALUES` raises `LayerError("workspace.graph_refresh", "must be auto or off")`.
  - In `config_edit._USER_SECTIONS`, under "Across repositories", add after `digest`:
    - `(("workspace", "graph"), "Index and link every repository of the workspace, with or without an agentflow pack", {"kind": "bool"})`;
    - `(("workspace", "graph_refresh"), "Keep the indexes current", {"kind": "enum", "options": list(layers.REFRESH_VALUES)})`.
  - Check `dashboard.user_saved` and the rescan key set at `dashboard.py:219`. Neither key rescans and neither needs a restart, because a pass reads the user file each time.
  - In the playbook:
    - §14: the `workspace.graph` line drops "Not on the Settings page: edit it in your user file", and gains "On the Settings page under Across repositories".
    - §14: the new line reads: "`workspace.graph_refresh`: `auto` (the default) or `off`. With `auto` and `workspace.graph` on, the dashboard and the queue keep each indexed repository's index at its base commit in the background (section 17, "Keeping the indexes current"); `off` leaves builds to `agentflow graph build`. User file only: a pack that sets it gets a `validate` warning and the value is ignored."
    - §17 "What it writes": add both keys to the list.
- [ ] **Step 4: Run the tests to see them pass**, plus the whole of `test_layers.py`, `test_config_edit.py` and `test_dashboard.py`.
  Expected: PASS.
- [ ] **Step 5: Commit.** Message: "Put workspace.graph and the new workspace.graph_refresh user key on the Settings page."

---

### Task 3: The pure rules (`graph_refresh.py`)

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

@dataclass(frozen=True)
class Candidate:
    id: str; label: str
    built_at: float | None        # the store's meta `built_at`; None: never built
    indexed: str | None           # the store's meta `commit`
    base: str | None              # graph_git.base_commit; None: no commit to index
    note: str | None = None       # a placement refusal: never built

def moved(c: Candidate) -> bool                       # base is not None and base != indexed, and note is None
def due(cands: Sequence[Candidate]) -> list[Candidate]  # the moved ones, never-built first, then built_at ascending, then id
def may_build(built: int, elapsed_s: float) -> bool   # built < MAX_BUILDS_PER_PASS and elapsed_s < PASS_BUDGET_S
def refused_here(environ: Mapping[str, str]) -> str | None  # "inside an agentflow run (<NAME> is set)" or None
def state_of(c: Candidate, built: bool, error: str | None) -> str  # one of STATES; see the tests

@dataclass(frozen=True)
class RepoStatus:
    id: str; label: str; commit: str; built_at: float | None; behind: int | None
    state: str; dropped: int; note: str

@dataclass(frozen=True)
class Status:
    running: bool; started_at: float; finished_at: float | None; repos: tuple[RepoStatus, ...]
    @property
    def current(self) -> int      # rows whose state is "current" or "built"

def status_json(status: Status) -> dict
def parse_status(raw: object) -> Status | None
```

- [ ] **Step 1: Write the failing tests.** The test names and their assertions:
  - `test_moved`:
    - `Candidate(... indexed="a"*40, base="b"*40)` has moved;
    - one with the same commit has not;
    - one with `base=None` has not (Review Focus 2);
    - one with a `note` has not.
  - `test_due_orders_never_built_first_then_oldest`: candidates with `built_at` values `None`, 100.0, 50.0 and `None`, ids `d`, `c`, `b` and `a`, all moved. `due` gives ids `["a", "d", "b", "c"]`.
  - `test_may_build`:
    - `may_build(0, 0.0)` is true;
    - `may_build(MAX_BUILDS_PER_PASS, 0.0)` is false;
    - `may_build(0, PASS_BUDGET_S)` is false.
  - `test_refused_here`:
    - `{"AGENTFLOW_RUN": ""}` and `{"AGENTFLOW_GRAPH_SNAPSHOT": "x"}` each give a string naming the variable;
    - `{}` gives None.
  - `test_state_of`:
    - built gives `"built"`;
    - not built and not moved gives `"current"`;
    - `base=None` gives `"no_commit"`;
    - a note gives `"refused"`;
    - `error="another build is running"` gives `"busy"`;
    - any other error gives `"failed"`;
    - moved, not built and no error gives `"moved"` (the budget left it for the next pass).
  - `test_status_round_trips`: `parse_status(status_json(s)) == s` for a status with two rows.
  - `test_parse_status_refuses_bad_shapes` (Review Focus 3): each of these gives None:
    - not a dict;
    - a missing key;
    - `running` that is not a bool;
    - a negative `behind`;
    - a `commit` that is neither 40 lowercase hex characters nor `""`;
    - a `state` outside `STATES`;
    - more than `STATUS_ROWS_MAX` rows;
    - a `built_at` of `float("nan")`;
    - a label holding `"\x1b"`.
  - `test_parse_status_cuts_long_notes`: a row's note is cut to `NOTE_MAX` characters, never refused.
- [ ] **Step 2: Run the tests to see them fail.**
  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_refresh.py --import-mode=prepend -q`
  Expected: FAIL, `ModuleNotFoundError`.
- [ ] **Step 3: Implement `graph_refresh.py`.** It imports only stdlib and `layers` (for `STATUS_ROWS_MAX`). A label is accepted only when it is printable, 1 to `graph_workspace.LABEL_MAX` (100) characters long; copy the constant rather than importing `graph_workspace`, which reads files. An id must match `graph_links`' id pattern; read its name with `grep -n "_ID = " agentflow/graph_links.py agentflow/graph_workspace.py` and copy the pattern the same way. `status_json` writes `{"version": 1, ...}`, and `parse_status` refuses any other version.
- [ ] **Step 4: Run the tests to see them pass.** Expected: PASS.
- [ ] **Step 5: Commit.** Message: "Add the pure rules of a graph refresh pass."

---

### Task 4: How far behind, and what was dropped, in `graph status`

**Files:**
- Modify: `agentflow/graph_git.py`: add `behind`
- Modify: `agentflow/graph_store.py`: add `dropped`
- Modify: `agentflow/graph_report.py`: `status_lines`, `status_json`, and a new `dropped_line`
- Modify: `agentflow/flow.py`: `_graph_read` (the `status` branch) passes the two new values
- Test: `agentflow/tests/test_graph_git.py`, `test_graph_store.py`, `test_graph_cli.py`

**Interfaces:**
- Produces:

```python
graph_git.behind(repo: Path, old: str, new: str) -> int | None
    # `git rev-list --count --end-of-options <old>..<new>`; None unless both are full ids of commits in `repo`
graph_store.dropped(conn) -> dict[str, int]
    # summed over `files.note`: "dropped <N> <kind> with names outside …" gives {kind: N};
    # "cut <kind> from <N> to <M>" adds 1 to "cut". Notes are split on "; " (graph_build._indexed joins them so).
graph_report.dropped_line(counts: Mapping[str, int]) -> str | None
    # "dropped: 12 definitions, 3 references (names outside the identifier set); 2 lists cut at their cap"; None when all are 0
graph_report.status_lines(meta, counts, now, languages=None, *, behind: int | None = None,
                          dropped: Mapping[str, int] | None = None) -> list[str]
graph_report.status_json(..., *, behind=None, dropped=None)  # gains "behind": int | None and "dropped": {kind: n}
```

`status_lines`' first line becomes `graph: <sha12>, built <age>, <n> commits behind <base>` when `behind` is 1 or more. It is unchanged when `behind` is 0 or None, so existing status tests keep passing. The base branch's name goes in through a keyword argument `base: str = ""`.

- [ ] **Step 1: Write the failing tests.**
  - `test_behind_counts_commits`, in a temp repo with three commits:
    - `behind(repo, c1, c3) == 2`;
    - `behind(repo, c3, c3) == 0`;
    - `behind(repo, "x", c3) is None`;
    - `behind(repo, "-n", c3) is None`.
  - `test_dropped_sums_notes`: put three file rows with notes `"dropped 2 definitions with names outside [A-Za-z0-9_$.]"`, `"cut imports from 900 to 500; dropped 1 references with names outside …"` and `""`. Expect `{"definitions": 2, "references": 1, "cut": 1}`.
  - In `test_graph_cli.py`, `test_status_shows_behind_and_dropped`:
    - build a fixture repo, then commit once more on its base branch without building;
    - `graph status` prints `1 commit behind`;
    - with a file whose def name is non-ASCII (`def café(): ...` in a `.py`), it prints a `dropped:` line naming `definitions`;
    - `graph status --json` has `"behind": 1` and `"dropped": {"definitions": 1}`.
- [ ] **Step 2: Run the tests to see them fail.** Run the three files with `-k "behind or dropped"`. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - `graph_git.behind` uses `_git` and `_is_id`, the same as `_rev`, with a 64-byte limit, and parses one int.
  - `graph_store.dropped` reads `SELECT note FROM files WHERE note != ''` with anchored regexes, `^dropped (\d{1,9}) ([a-z_]{1,32}) with names outside` and `^cut [a-z_ ]{1,32} from \d{1,9} to \d{1,9}$`, applied to each `"; "`-separated part.
  - In `_graph_read`'s status branch, compute `behind` from the store's `meta["commit"]` and `graph_git.base_commit(repo, cfg.project.base_branch)`. Use `graph_workspace.settings_for(member).base_branch` when it is called for a member with no pack, as `_graph_all` does. Inside a run (a snapshot), `behind` is None.
- [ ] **Step 4: Run the tests to see them pass**, plus the whole of `test_graph_cli.py` and `test_graph_report*` if present. Expected: PASS.
- [ ] **Step 5: Commit.** Message: "Show in graph status how far an index is behind its base branch and how many names its extractors dropped."

---

### Task 5: The pass (`graph_refresh_run.py`)

**Files:**
- Create: `agentflow/graph_refresh_run.py`
- Test: `agentflow/tests/test_graph_refresh_run.py`

**Interfaces:**
- Consumes:
  - Task 3: everything in `graph_refresh`.
  - Task 4: `graph_git.behind` and `graph_store.dropped`.
  - Existing: `graph_workspace.placements()`, `graph_workspace.settings_for(member)`, `graph_workspace.enabled()`, `graph_workspace.relink(None)` (raises `graph_links.LinksBusy`), `graph_build.build_with(..., download=False, store=...)`, `graph_build.build(repo, cfg, download=False)`, `graph_git.base_commit` and `layers.load_user_settings()`.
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

`run_pass` does the following, in order:
1. `refused_here` is checked first.
2. It takes the lock without waiting.
3. It reads `workspace.graph_refresh`; `off` gives an empty `PassResult`, and no status is written.
4. It builds the candidates: the workspace mode or the `--repo` mode (Global Constraints). Each candidate's store meta is read with `graph_store.open_read`; a missing store means never built.
5. It writes a `running: true` status.
6. It builds `due(...)` while `may_build(built, clock() - started)` holds. It reads `workspace.graph_refresh` again before each build and stops if it is `off`.
7. Once, if `workspace.graph` is on and anything was built, it calls `relink(None)`. A `LinksBusy` is a note.
8. It computes `behind` and `dropped` per candidate from the store after the builds.
9. It writes the final status with `running: false`.

Every exception per repository becomes that repository's `failed` state and note. Nothing escapes except `KeyboardInterrupt`.

`start(repos)` returns False, spawning nothing, when any of these holds:
- `refused_here(os.environ)` is set;
- the user file doesn't load;
- `graph_refresh != "auto"`;
- `workspace.graph` is off and `repos` is empty;
- `pass_running()` is true.

Otherwise it runs `subprocess.Popen([sys.executable, str(Path(__file__).resolve()), *(f"--repo={p}" for p in repos)], cwd=graph_dir(), stdin=DEVNULL, stdout=log, stderr=STDOUT, start_new_session=True)` with `log = safeio.open_append(graph_dir() / LOG)`, and returns True. The module ends with the same `sys.path` bootstrap as `flow.py:26-29`, under `if __name__ == "__main__": sys.exit(main(sys.argv[1:]))`.

- [ ] **Step 1: Write the failing tests.** Use real temp repos (as `test_graph_workspace.py` does), with `XDG_STATE_HOME` already isolated by `conftest.py`, and a user file written with `workspace.roots` and `workspace.graph: true`. A fake `clock` gives each call a set value.
  - `test_nothing_moved_builds_nothing`: after one pass builds both repositories, a second pass:
    - builds none;
    - leaves every row `current`;
    - runs `graph_build.build_with` zero times (patch it to count).
  - `test_moved_base_builds_and_relinks`: commit in one repository after a pass. The next pass's `built == (that id,)` and `relinked is True`, and its row shows `behind == 0`.
  - `test_budget_stops_new_builds_not_a_running_one`: with three moved repositories, `MAX_BUILDS_PER_PASS` patched to 5 and a clock past `PASS_BUDGET_S` after the first build:
    - exactly one is built;
    - the other two are `moved`;
    - the next pass builds them oldest first.
  - `test_max_builds`: with `MAX_BUILDS_PER_PASS` patched to 1, one pass builds one repository.
  - `test_refused_in_a_run`: `run_pass(environ={"AGENTFLOW_RUN": ""})` is None and writes no status file.
  - `test_off_does_nothing`: with `graph_refresh: off`, the result is empty and there is no status file.
  - `test_turned_off_mid_pass` (Review Focus 4): the user file switches to `off` after the first build. The pass builds one repository and leaves the other `moved`.
  - `test_build_lock_held_is_busy` (Review Focus 1): hold the repository's `build.lock` with `fcntl.flock`, and the row is `busy` with the note "another build is running".
  - `test_one_failure_does_not_stop_the_others`: `settings_for` raises for one member. Its row is `failed`, and the other is built.
  - `test_no_pack_member_is_built_and_nothing_written_in_it`: a member with no `.agentflow/` is built, and `git status --porcelain --ignored` in it is empty afterwards.
  - `test_repo_mode_without_workspace_graph`: with `workspace.graph` off, `run_pass([repo])` for a pack with `graph.enabled: true` builds it, and `relinked is False`.
  - `test_second_pass_while_one_holds_the_lock` (Review Focus 5):
    - with the lock held, `run_pass()` is None and `pass_running()` is True;
    - with `subprocess.Popen` patched, `start([repo])` returns False and never calls it.
  - `test_start_spawns_detached`: with `Popen` patched, `start([repo])` returns True. The argv ends with `--repo=<repo>`, and the call has `start_new_session=True` and `cwd=graph_dir()`.
  - `test_builds_never_download`: patch `graph_build.build_with` to record its kwargs; `download` is False every time.
- [ ] **Step 2: Run the tests to see them fail.** Expected: FAIL, `ModuleNotFoundError`.
- [ ] **Step 3: Implement `graph_refresh_run.py`** to the interfaces above. The lock follows `pr_sync_run._pass_lock`, but creates the directory with `safeio.ensure_dir` and opens the file with `O_NOFOLLOW`, as `graph_build._locked` does.
- [ ] **Step 4: Run the tests to see them pass**, plus `test_graph_workspace.py` and `test_graph_build.py`. Expected: PASS.
- [ ] **Step 5: Commit.** Message: "Add the graph refresh pass: one rev-parse per repository, delta builds within a budget, one relink."

---

### Task 6: The dashboard and the queue start passes

**Files:**
- Modify: `agentflow/dashboard.py`: a new `_graph_refresh_loop`, started in `_bring_up` for a workspace server and a single-repository server alike
- Modify: `agentflow/module_queue.py`: a new `_graph_refresh_if_due`, called in `run_queue` right after `_pr_sync_if_due`
- Test: `agentflow/tests/test_dashboard.py`, `agentflow/tests/test_module_queue.py`

**Interfaces:**
- Consumes: Task 5's `graph_refresh_run.start(repos) -> bool`.
- Produces:
  - `dashboard.graph_refresh_round(server) -> bool`: one call to `start`. Its repositories are `ctx.repo` for each of `server.live_contexts(server.snap)` whose `ctx.cfg` has `graph.enabled`.
  - `module_queue._graph_refresh_if_due(cfg, repo, say) -> None`.

- [ ] **Step 1: Write the failing tests.**
  - `test_graph_refresh_round_passes_the_graph_enabled_repositories`: a workspace server with two live contexts, one with `graph.enabled`. With `start` patched, it is called once with that one repository's path.
  - `test_graph_refresh_loop_runs_at_once_then_every_rescan`: the loop calls the round before its first wait. Use the stopping event, as the existing loop tests do (`grep -n "_rescan_loop\|_refresh_loop" agentflow/tests/test_dashboard.py`).
  - `test_queue_starts_a_graph_refresh_each_tick`: `run_queue(..., once=True)` with `start` patched to return True says `"graph: started a refresh pass in the background"`. Patched to raise, it says `"graph: could not start a refresh pass: …"`, and the queue goes on.
- [ ] **Step 2: Run the tests to see them fail.** Expected: FAIL.
- [ ] **Step 3: Implement.**
  - `_graph_refresh_loop` is `while not server.stopping.is_set(): graph_refresh_round(server); server.stopping.wait(RESCAN_EVERY_S)`, in a daemon thread.
  - `_graph_refresh_if_due` calls `start([repo] if cfg.graph.enabled else [])`, says the line only when it returns True, and catches every exception into the "could not start" line, as `_pr_sync_if_due` does.
- [ ] **Step 4: Run the tests to see them pass**, plus the whole of `test_dashboard.py` and `test_module_queue.py`. Expected: PASS.
- [ ] **Step 5: Commit.** Message: "Start a graph refresh pass from the dashboard and each queue tick, in the background."

---

### Task 7: Freshness in `graph status --all` and on the Graph tab

**Files:**
- Modify: `agentflow/graph_report.py`: a new `refresh_lines(status, now) -> list[str]`
- Modify: `agentflow/flow.py`: `_graph_all` prints `refresh_lines(read_status(), time.time())` before the first block of `status --all`
- Modify: `agentflow/graph_view.py`: `info()` gains `"freshness"`
- Modify: `agentflow/dashboard_ui/graph.js`: a freshness line above the drawing
- Test: `agentflow/tests/test_graph_cli.py`, `test_graph_view.py`, `test_dashboard_js.py`

**Interfaces:**
- Consumes: Task 5's `graph_refresh_run.read_status()`.
- Produces:
  - `graph_report.refresh_lines(status: Status | None, now: float) -> list[str]`:
    - `[]` when `status` is None;
    - otherwise `refresh: <current> of <total> indexes current; a pass is running`, or `refresh: <current> of <total> indexes current; last pass <age> ago`;
    - then one line per row that is not current: `  <label>  <state>  <n> commits behind  <note>`;
    - then `dropped: <n> names across <k> repositories (graph status in each says which)` when any are.
  - `graph_view.freshness() -> dict | None`: None when there is no status. Otherwise `{"running": bool, "current": int, "total": int, "dropped": int, "repos": [{"label", "commit" (12 hex), "indexed_on", "behind", "state"}]}`, with only the rows that are not current, at most 20.
  - In `graph.js`, `freshnessLine(f)` returns a `<p class="muted graph-fresh">` set as text: `Indexes: 15 of 17 current · Shop.Orders 3 commits behind · a refresh pass is running · 12 names dropped`. It returns null when `f` is null.

- [ ] **Step 1: Write the failing tests.**
  - `test_status_all_prints_the_refresh_line`: write a valid `refresh.json` and check that `graph status --all` starts with `refresh: 1 of 2 indexes current`.
  - `test_status_all_ignores_a_bad_status_file` (Review Focus 3): with each of non-JSON, 300 KB of `[` and a label holding `\x1b[31m`, there is no `refresh:` line, the exit code is unchanged and no escape byte is printed.
  - `test_info_has_freshness`: `graph_view.info(...)["freshness"]` has the shape above. It is None with no file.
  - In `test_dashboard_js.py`, `freshnessLine`:
    - builds the text above from a sample;
    - returns null for null;
    - sets a label holding `<b>x</b>` as text, so `textContent` equals the label;
    - the existing scan for `innerHTML` stays green.
- [ ] **Step 2: Run the tests to see them fail.** Expected: FAIL.
- [ ] **Step 3: Implement** to the interfaces. `graph.js` renders the line in the same place it renders `indexedLine`, from `/api/info`'s `graph.freshness`. Store the value when `/api/info` is read (`graph.js:207`).
- [ ] **Step 4: Run the tests to see them pass**, plus the whole of `test_graph_view.py` and `test_dashboard_js.py`. Expected: PASS.
- [ ] **Step 5: Commit.** Message: "Show each index's freshness and the dropped names in graph status --all and on the Graph tab."

---

### Task 8: The oldest sibling's date in a run's cross-repository group

**Files:**
- Modify: `agentflow/context_pack.py`: `ImpactBlock.oldest`, and the heading in `_group`
- Modify: `agentflow/graph_lane.py`: `impact_block` sets `oldest`
- Test: `agentflow/tests/test_context_pack.py`, `agentflow/tests/test_graph_lane.py`

**Interfaces:**
- Produces:
  - `context_pack.ImpactBlock.oldest: str = ""`, a `YYYY-MM-DD` date or `""`, added as the last field.
  - `context_pack.IMPACT_HEADING_DATED = "Used outside this repository (each repository as it was last indexed, the oldest on {date}; nothing there was changed):"`.

- [ ] **Step 1: Write the failing tests.**
  - `test_impact_heading_names_the_oldest_index`: a block with `oldest="2026-12-01"` renders `IMPACT_HEADING_DATED` with that date.
  - `test_impact_heading_without_a_date_is_unchanged`: with `""`, or `"2026-13-99x"`, which fails `^\d{4}-\d{2}-\d{2}$`, the heading is today's `IMPACT_HEADING`.
  - `test_impact_block_oldest_is_the_earliest_group_date`: two groups with `built_at` values on 2026-12-01 and 2026-12-03 give `oldest == "2026-12-01"`. A group whose date is `graph_impact.DATE_UNKNOWN` is ignored.
- [ ] **Step 2: Run the tests to see them fail.** Expected: FAIL.
- [ ] **Step 3: Implement.** `_group` picks the dated heading only when `oldest` matches the regex. The heading counts toward the token cap as before, so check that the existing cap tests still pass.
- [ ] **Step 4: Run the tests to see them pass**, plus the whole of `test_context_pack.py` and `test_graph_lane.py`. Expected: PASS.
- [ ] **Step 5: Commit.** Message: "Name the oldest sibling index's date in the run's Used outside this repository group."

---

### Task 9: Docs, the changelog, the version bump and the full suite

**Files:**
- Modify: `docs/agentflow-playbook.md`:
  - §17: a new "Keeping the indexes current" subsection, covering what starts a pass, the budget, `refresh.log` and `refresh.json`, what a pass never does, and the one-repository case;
  - §18: the `graph status` lines for behind, dropped and `refresh:`;
  - §12: one troubleshooting line, "an index stays behind", pointing at `refresh.log`, the `busy` and `failed` states and `workspace.graph_refresh`.
- Modify: `CLAUDE.md`: add one sentence to the knowledge graph paragraph naming `graph_refresh.py` (pure) and `graph_refresh_run.py` (the pass, a detached child started by the dashboard and the queue).
- Modify: `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` (`ENGINE_VERSION`)

- [ ] **Step 1: Write the docs** above. In §14, Task 2's lines stay as written.
- [ ] **Step 2: Add the changelog entries** under `## [Unreleased]`:
  - `Added`: "the Settings page's Across repositories has `workspace.graph` and the new `workspace.graph_refresh`; with both on, the dashboard and the queue keep every indexed repository's knowledge graph current in the background";
  - `Added`: "`graph status` shows how far an index is behind its base branch and how many names its extractors dropped; `status --all` and the Graph tab show each index's freshness".
- [ ] **Step 3: Bump the version.**
  - Raise `pyproject.toml` and `ENGINE_VERSION` to the next minor past `main`'s; that is `3.44` if `main` is still at `3.43` (`git fetch && git show origin/main:agentflow/pack.py | grep ENGINE_VERSION`).
  - Rename `## [Unreleased]` to `## [3.44] - <today>` and open a fresh `## [Unreleased]`.
- [ ] **Step 4: Verify everything.**
  - `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_portability.py --import-mode=prepend -q` must PASS.
  - `git diff --exit-code agentflow/tests/fixtures/explain/` must show no diff.
  - `bin/agentflow validate` must print `0 warnings`.
  - `uvx ruff@0.17.4 check .` must print `All checks passed!`.
  - The full suite, `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q`, must PASS.
- [ ] **Step 5: Commit.** Message: "Document the graph refresh and release 3.44."

Then run the final whole-branch review with the `security-auditor` agent. Its focus:
- the detached spawn's argv, cwd and environment;
- the three machine-wide files (symlinks, the read size cap, the parser's refusals);
- that no pass downloads, fetches or writes in a checkout.

## Not in K9w

- The card's index age. `graph card` arrives in K9b, which shows the age from `refresh.json` and the store's meta, reusing `graph_report.refresh_lines`.
- The `repos` map coloured by index age. That is K9v, which reads `graph_view.freshness()`.
