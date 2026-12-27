# Issue 306: small security fixes take the short path, and less waiting in every lane: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A low-risk major bump takes the vuln lane's short path, a fix with an incomplete `resolutions` never reaches CI, and every lane skips gates a change can't affect, finds CI's failures earlier and starts CI fixes sooner.

**Architecture:** The path verdict is a pure function over the run's own events, fed by two fields from the Dependabot alert. The `resolutions` checks are pure rules (`workspace_pins.py`, `transitive_pin.py`) that `pin_lane.py` runs at the moments the pin check already has. Gate selection and early CI fixes follow the repository's convention: a pure rule module beside the mixin that reads and acts. Code moves out of `config.py`, `gates.py`, `doctor.py` and `ci_lane.py` before anything is added to them.

**Tech Stack:** Python 3.12+ stdlib and `pyyaml>=6`; pytest with the fake agent and the `gh` stand-in.

**Spec:** `docs/specs/agentflow-issue-306.md` ("the vuln spec", parts 1–3) and `docs/proposals/agentflow-issue-306-all-lanes.md` ("the all-lanes spec", parts 4–6). One plan and one PR for both.

## Global Constraints

- The runner commits and pushes. A task's last step is green tests and lint, never `git commit`.
- Engine imports: stdlib and `yaml` only. No project name in the engine. Every new module must be reached from `flow.py` in the task that adds it (`test_invariants.py`).
- No file crosses 1,000 lines, and a file already over may not grow. This includes tests, so new tests go in the new files named below. A test file over the limit (`test_config_edit.py`, `test_config.py`, `test_gates.py`, `test_init.py`, `test_doctor.py`, `test_conditions.py`, `test_conformance.py`, `test_forge_azure.py`) is edited in place, at the same length or shorter. New code goes in with the Edit or Write tool, so the `check-loc` hook sees it.
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical. No new `# noqa`, `# type: ignore` or `# pragma: no cover`.
- Security overlay: Tasks 2, 4, 5, 6, 7, 11, 12, 13, 14 and 15 are built with `security-and-hardening` and reviewed by the `security-auditor` agent. Alert fields, `pnpm-workspace.yaml`, workflow files and CI logs are untrusted.
- Fail towards the full path and towards a refusal. A file that can't be read is never a pass. A skip is never evidence.
- Text from the repository, an alert or CI that reaches a reason, an event, a prompt or the PR is quoted and cut as the neighbouring lines do (`vuln_bump._quote`, `clean_fact`, `vuln_pr.code`).
- `CHANGELOG.md`, `docs/large-files.md` and the version are touched only by Tasks 16 and 17, so parallel tasks share no file.
- Before a task is done: its tests, then `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`, then `uvx ruff@0.17.4 check .` (`All checks passed!`). Never the full suite. This is "**the gate step**" below.

## Review Focus

1. **The triage's own `relationship` says `transitive` while the alert says `direct`.** `facts` is model text; only the alert's field may count, so the path is full. (Task 4)
2. **A direct dependency in a workspace member (`packages/web`, with `pnpm-workspace.yaml` at the root).** Nothing is checked for it today, so it must not start stopping for a person. (Task 6)
3. **A file renamed out of a gate's folder.** Its old path is a change, so that gate runs. (Task 9)
4. **Two CI checks with one name (`push` and `pull_request`), one failed and one still running.** The name is handed to a session once per round, and the later failure doesn't start a second session. (Task 15)
5. **A tool whose `--version` hangs, fails or prints no number.** `doctor` gives no row and still finishes. (Task 12)

## File Structure

New modules:

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/gate_config.py` | What a gate is, and reading `gates:` | `Gate`, `Affected`, `AFFECTED_KEYS`, `GATE_LABEL`, `unquoted_paths_word`, `build_gates(data) -> dict[str, Gate]` | `config.py` (re-exports the names), `gate_select.py` |
| `agentflow/gate_select.py` | Which gates run, at which tier, in what order | `order`, `choose`, `Choice`, `matching`, `affected_gate`, `MAX_AFFECTED_PATHS`, `MAX_AFFECTED_COMMAND_BYTES` | `gates.py` (re-exports), `step_gates_lane.py`, `config_validate_lanes.py` |
| `agentflow/workspace_pins.py` | Bytes of a `pnpm-workspace.yaml` → its overrides, and the comparisons on them | `read_overrides`, `problems`, `unchanged`, `foreign_change`, `WorkspaceFileError`, `MAX_BYTES` | `transitive_pin.py`, `pin_lane.py` |
| `agentflow/ci_tools.py` | Which tool versions CI states | `Stated`, `plain`, `stated`, `differs` | `doctor_ci.py`, `detect_folders.py` |
| `agentflow/detect_folders.py` | What `init` and `doctor` learn per folder: lockfiles, `inputs`, kinds of check | `Lockfile`, `lockfiles`, `kinds`, `own_inputs`, `ci_test_jobs`, `frozen_gates` | `detect.py`, `doctor_ci.py` |
| `agentflow/doctor_ci.py` | `doctor`'s three CI rows, plus `gate_time_checks` moved from `doctor.py` | `checks(cfg, repo) -> list[Check]`, `gate_time_checks` | `doctor.py` (inside `run_checks`, as `doctor_integrations`) |
| `agentflow/ci_early.py` | Pure rules of an early CI fix | `ready_early`, `open_round`, `Round`, `MAX_SESSIONS` | `ci_early_lane.py` |
| `agentflow/ci_early_lane.py` | The CI fix round: sessions, the re-read, the push decision | mixin `CIEarlyLane` | `ci_lane.CILane` (a base class) |

Changed modules keep their responsibility. `gate_config.py` and `config.py` would import each other, so `build_gates` imports `ConfigError`, `_require`, `_optional` and `_join` inside the function, as `vuln_policy.merge_code_paths` does with `guards`.

**Rulings this plan makes inside the specs** (each keeps a public contract as written):

- *Skipped gates.* `gate_select` returns its own `Choice`; `gates.py` turns a skip into a `GateResult`. This avoids an import cycle.
- *Results of needed gates.* `run_gates` returns them too, in the order run. The one gate a caller asked for is then the **last** result.
- *`doctor`'s lockfile row* shows only with `vuln` in `lanes`. Only that lane runs the set, and `validate` warns about the set without the lane, so elsewhere the row would ask for something `validate` then warns about.
- *The version in a frozen install.* pnpm's is the one CI states (all-lanes spec 5.1). No CI action states npm's, so npm's comes from `packageManager` in the root `package.json`. The Yarn and uv commands hold no version. Yarn is proposed only when `packageManager` names Yarn 2 or later.
- *Workspace member folders.* The "part of a workspace above" stop stays with the pin rule. A direct dependency gets only the checks that its own folder's files need.
- *Empty `resolutions`.* The vuln spec says "a pack without `resolutions` needs nothing", so both `pnpm-workspace.yaml` rows of its table 3.1 apply only when `resolutions` is not empty.
- *A workspace file unreadable at the merge base only* gives "cannot run", because 3.2 can't be judged.
- *Handed-over checks.* They are stored in one new event, `ci_handed`, because the all-lanes spec 6.2 reads them "from the run's events".
- *`Retired` entries* cover the four prompt files. `pack_fix.py` repairs prompt overrides only, so `SKILL.md` gets none.

---

### Task 1: Move the gate classes and the tier choice out of `config.py` and `gates.py`

**Depends on:** none
**Parallel group:** A

A move with no change in behaviour. It makes the room Tasks 3, 8, 9 and 10 need.

**Files:**
- Create: `agentflow/gate_config.py`, `agentflow/gate_select.py`
- Modify: `agentflow/config.py:259,591-605,685-715,1334-1394`, `agentflow/gates.py:320-388`
- Test: `agentflow/tests/test_gate_select.py` (new)

**Interfaces:**
- Produces, in `gate_config.py`: `GATE_LABEL`, `AFFECTED_KEYS`, `unquoted_paths_word`, `Affected`, `Gate`, `build_gates(data: dict) -> dict[str, Gate]`. `config.py` imports them, so `from agentflow.config import Gate` still works. `gate_timeout_s` stays in `config.py`.
- Produces, in `gate_select.py`: `affected_gate`, `_affected_paths`, `_render_affected`, `MAX_AFFECTED_PATHS`, `MAX_AFFECTED_COMMAND_BYTES`, and

```python
@dataclass(frozen=True)
class Choice:
    gate: Gate      # with the command to run
    tier: str       # "full" or "affected"
    skip: str = ""  # why it doesn't run; "" when it does

def tiered(gate: Gate, tier: str, changed: Sequence[str], cwd: Path) -> Choice: ...
```

`gates.py` re-exports what tests and `gate_report.py:77` import from it today.

- [x] **Step 1: Write the failing test**

```python
def test_the_names_are_the_same_objects():
    assert config.Gate is gate_config.Gate and config.Affected is gate_config.Affected
    assert gates.affected_gate is gate_select.affected_gate
    assert gates.MAX_AFFECTED_PATHS == gate_select.MAX_AFFECTED_PATHS == 200

def test_tiered_says_why_a_gate_is_skipped(tmp_path):
    gate = Gate(name="unit", run="all", affected=Affected(run="one {paths}", paths=["src/**"]))
    assert tiered(gate, "affected", ["docs/a.md"], tmp_path) == Choice(gate, "affected", "no affected paths")
    assert tiered(gate, "full", ["docs/a.md"], tmp_path) == Choice(gate, "full")
```

- [x] **Step 2: Run it.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gate_select.py --import-mode=prepend -q`. Expected: FAIL, no module `gate_config`.
- [x] **Step 3: Move the code.** Cut and paste with its docstrings. `gates._run_resolved` builds `GateResult(name, False, True, choice.skip, None, "", tier="affected")` from a skipped `Choice`.
- [x] **Step 4: Run the new file and the tests of what moved.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gate_select.py agentflow/tests/test_gates.py agentflow/tests/test_gate_tier.py agentflow/tests/test_gate_report.py agentflow/tests/test_gate_live.py agentflow/tests/test_explain_golden.py --import-mode=prepend -q`, then `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py --import-mode=prepend -q -k "gate or affected or paths_word"`. Expected: PASS, with no edit to an existing test.
- [x] **Step 5: The gate step.** `gates.py` should now be under 1,000 lines (`wc -l agentflow/gates.py`).

---

### Task 2: The alert's `scope` and `relationship` reach the triage event

**Depends on:** none

**Files:**
- Modify: `agentflow/vuln.py:68,138-170,658-718,776-833` (about 10 lines of room), `agentflow/vuln_batch.py:27,135,202`, `agentflow/flow_control.py:146`
- Test: `agentflow/tests/test_vuln_path.py` (new)

**Interfaces:**
- Produces: `Alert.scope`, `Alert.relationship`, `Target.scope`, `Target.relationship` (all `str = ""`). `Target.row()` and each `targets` row of `triage_rendered` have both keys (contract C1), as siblings of `facts`.
- Produces, in `vuln_batch.py`: `SCOPES = ("development", "runtime")`, `RELATIONSHIPS = ("direct", "transitive", "unknown", "inconclusive")`, `listed(value: object, allowed: Sequence[str]) -> str`, `agreed(values: Iterable[str]) -> str`. `vuln_batch.py` imports `vuln.py`, so `parse_alert` imports it inside the function, as `vuln.py:404` does.

- [x] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("value, kept", [("development", "development"), ("Development", ""), ("x`y", ""), (None, ""), (["runtime"], "")])
def test_only_a_listed_value_is_kept(value, kept):
    assert listed(value, SCOPES) == kept

def test_a_value_counts_only_when_every_alert_gives_it():
    assert agreed(["development", "development"]) == "development"
    assert agreed(["development", "runtime"]) == agreed(["development", ""]) == agreed([]) == ""
```

  With `batch_run` / `_vuln_run` and `VULN_ALERT` (its `dependency` gains `scope` and `relationship`), also:
  - `test_alert_json_and_the_triage_event_carry_both_fields`: a single run and a batch run; `alert.json`'s rows and the event's `targets` rows hold `"development"` and `"transitive"`.
  - `test_two_alerts_of_one_target_that_disagree_give_an_empty_value`.
  - `test_an_old_alert_json_reads_as_empty`: delete the keys from `alert.json`, then triage; the event's rows hold `""`.
  - `test_an_advisory_run_has_neither`: both are `""`.

- [x] **Step 2: Run them.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_vuln_path.py --import-mode=prepend -q`. Expected: FAIL, `listed` is not defined.
- [x] **Step 3: Implement.** Parse `dependency.scope` and `dependency.relationship` in `parse_alert`. `_from_alerts` merges with `agreed`. The target row parser (`_target`) passes both through `listed`, so an edited `alert.json` can't add free text. `_triage_of` copies both from the target's row, never from the triage result.
- [x] **Step 4: Run them again with** `agentflow/tests/test_vuln.py agentflow/tests/test_vuln_batch.py agentflow/tests/test_vuln_batch_triage.py agentflow/tests/test_vuln_batch_start.py`. Expected: PASS.
- [x] **Step 5: The gate step.**

---

### Task 3: The setting `vuln.major_path`

**Depends on:** Task 1
**Parallel group:** B

The one task for this key (vuln spec, "Settings page").

**Files:**
- Modify: `agentflow/vuln_policy.py`, `agentflow/config.py` (the `VulnPolicy(...)` call, was `:1982`), `agentflow/defaults/config.yaml:156`, `agentflow/config_validate_lanes.py:594-601`, `agentflow/config_keys.py:126`, `agentflow/config_edit.py:78` (that line, in place), `docs/agentflow-playbook.md` §14
- Test: `agentflow/tests/test_config_validate.py`, `agentflow/tests/test_config_edit.py:1811-1822` (in place)

**Interfaces:**
- Produces: `VulnPolicy.major_path: str = "by_risk"` (C6), `MAJOR_PATHS = ("by_risk", "full")` beside `PIN_MODES`.

- [x] **Step 1: Write the failing tests.** In `test_config_validate.py`, beside the `transitive_pin` tests:

```python
@pytest.mark.parametrize("value, bad", [("by_risk", False), ("full", False), ("short", True), ("", True), (True, True)])
def test_major_path_values(tmp_cfg, value, bad): ...
    # level "error" at path "vuln.major_path", text "must be `by_risk` or `full`", exactly when bad
def test_major_path_defaults_to_by_risk(tmp_cfg): ...              # cfg.vuln.major_path == "by_risk", no issue
def test_major_path_without_the_vuln_lane_warns_only_when_set(tmp_cfg): ...
```

  In `test_vuln_source_probe_and_forbid_are_protected`, add `"vuln.major_path"` to the three existing lists, on their lines.
- [x] **Step 2: Run them.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_validate.py --import-mode=prepend -q -k major_path`. Expected: FAIL, no `major_path`.
- [x] **Step 3: Implement.** Keep a value of another type as its text, so `validate` refuses it. The `Locked` entry, in the `vuln` group: `("major_path", "Path of a major bump", _A_FENCE)`, `change="git"`. The §14 line gives both values, the default, and that changing it during a run can stop that run's audit.
- [x] **Step 4: Run** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_validate.py agentflow/tests/test_config_keys.py --import-mode=prepend -q`, then `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py --import-mode=prepend -q -k "vuln or protected"`. Expected: PASS.
- [x] **Step 5:** `bin/agentflow validate` prints "0 warnings", then the gate step.

---

### Task 4: The path verdict, the condition and the `Path:` lines

**Depends on:** Task 2, Task 3
**Parallel group:** C

**Files:**
- Modify: `agentflow/vuln_bump.py`, `agentflow/conditions.py:416-420`, `agentflow/flow_control.py:131-167,681-697` (about 25 lines of room)
- Test: `agentflow/tests/test_vuln_path.py`, `agentflow/tests/test_vuln_major.py`

**Interfaces:**
- Consumes: the `scope` and `relationship` of the event's rows (Task 2), `cfg.vuln.major_path` (Task 3).
- Produces (C2, C3), in `vuln_bump.py`:

```python
@dataclass(frozen=True)
class PathVerdict:
    full: bool
    reason: str

def path_from_events(events: list[dict], major_path: str) -> PathVerdict | None: ...
def path_of(row: object, major_path: str) -> PathVerdict: ...   # one target; the rules 1-5 of vuln spec 1.2
def path_line(verdict: PathVerdict) -> str: ...                 # "Path: short (…)" or "Path: full (…)"
```

`assess`, `from_events` and `auto_merge.py` don't change.

- [x] **Step 1: Write the failing tests** in `test_vuln_path.py`

```python
MAJOR = {"current_version": "4.1.0", "target_version": "5.0.0", "bump": "major"}

def row(scope="development", relationship="transitive", **facts): ...  # a `targets` row with MAJOR | facts

@pytest.mark.parametrize("scope", ["development", "runtime", ""])
@pytest.mark.parametrize("relationship", ["direct", "transitive", "unknown", "inconclusive", ""])
def test_only_a_development_transitive_major_is_short(scope, relationship):
    short = (scope, relationship) == ("development", "transitive")
    assert path_of(row(scope, relationship), "by_risk").full is not short
    assert path_of(row(scope, relationship), "full").full

@pytest.mark.parametrize("bad", [None, [], "x", {}, {"facts": MAJOR}, {"facts": None, "scope": "development"}])
def test_an_unreadable_row_is_full_and_never_raises(bad):
    assert path_of(bad, "by_risk").full

def test_the_reasons():
    assert path_of(row(), "by_risk").reason == "major bump of a development, transitive package"
    assert path_of(row("runtime"), "by_risk").reason == "major bump: scope 'runtime', relationship 'transitive'"

def test_the_triage_text_never_chooses_the_path():      # Review Focus 1
    assert path_of(row("development", "direct", relationship="transitive", scope="development"), "by_risk").full
```

  Also: a version that doesn't parse is full; a `major` label on minor versions follows the fields; a minor is short in both modes; a mixed batch is full; a full-path target that a person approved to skip doesn't count; an event with no `targets` rows and major facts is full; no triage gives `None`; a 5,000-character value gives a one-line, bounded reason.
- [x] **Step 2: Write the failing run tests** in `test_vuln_major.py`, with its `_major_run` helpers:
  - `test_a_development_transitive_major_takes_the_short_path`: the agent steps are triage, patch and `vuln_review`, and there is no plan event and no plan approval. The run ends `done`.
  - `test_major_path_full_keeps_todays_path`: the same alert with `vuln.major_path: full` takes the full path.
  - `test_auto_merge_still_refuses_a_short_path_major`: a listed vuln lane skips the merge with `vuln_major_bump`.
  - `test_triage_md_names_the_path_and_its_reason`: `triage.md` and the approval page hold `Path: short (major bump of a development, transitive package)`; a runtime major holds `Path: full (…)`; a batch has one line under each major target and one for the run.
  - `test_the_run_line_is_the_path_after_the_approval`: a batch whose only full-path target is proposed for a skip says `Path: short`.
- [x] **Step 3: Run them.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_vuln_path.py agentflow/tests/test_vuln_major.py --import-mode=prepend -q`. Expected: FAIL, `path_of` is not defined.
- [x] **Step 4: Implement.** `path_from_events` reuses the row walk of `_of_targets`, with its approved skips. `_vuln_major_bump` returns `(verdict.full, verdict.reason)` or `(None, "no triage yet")`, and its docstring says the name now means "a major bump that needs the full path". `_triage_of` gets the setting as a parameter. The run's line leaves out the targets this triage proposes to skip, because approving the triage approves those skips. A run with one target has only the run's line. Existing tests that expect the full path only because a bump is major get a runtime alert, or stay as they are when they have no fields.
- [x] **Step 5: Run them again with** `agentflow/tests/test_vuln_bump.py agentflow/tests/test_vuln_batch_triage.py agentflow/tests/test_vuln_batch_lane.py agentflow/tests/test_vuln_lane.py agentflow/tests/test_auto_merge.py agentflow/tests/test_explain_golden.py`. Expected: PASS.
- [x] **Step 6: The gate step.**

---

### Task 5: Reading `pnpm-workspace.yaml`, and the folder rules

**Depends on:** none
**Parallel group:** A

Pure code on untrusted bytes.

**Files:**
- Create: `agentflow/workspace_pins.py`
- Modify: `agentflow/transitive_pin.py:280-325`
- Test: `agentflow/tests/test_workspace_pins.py` (new)

**Interfaces:**
- Produces, in `workspace_pins.py` (C4). `read_overrides` and `problems` are as in the vuln spec 3.3 and "Code style":

```python
MAX_BYTES = 1 << 20
class WorkspaceFileError(ValueError): ...    # its text is safe to show and holds no raw file content
def read_overrides(data: bytes) -> dict[str, str]: ...
def problems(overrides: Mapping[str, str], resolutions: Mapping[str, object]) -> list[str]: ...
def unchanged(head: Mapping[str, str], base: Mapping[str, str]) -> dict[str, str]:
    """The overrides the merge base holds and the head keeps with the same value."""
def foreign_change(head: Mapping[str, str], base: Mapping[str, str], targets: Collection[str]) -> str:
    """The first override added, removed or changed that names no target alone, as a reason; "" when there is none."""
```

- Produces, in `transitive_pin.py`:

```python
def check(rule, head_manifest_text, base_manifest_text, also=(), copies: Mapping[str, str] = MappingProxyType({})) -> Verdict: ...
def resolutions_of(manifest_text: str | None) -> dict[str, object] | None: ...   # None: the manifest can't be read
def override_problem(head_text: str | None, base_text: str | None, targets: Mapping[str, str]) -> str: ...
def workspace_problem(resolutions: Mapping[str, object], head: Mapping[str, str], targets: Mapping[str, str]) -> str: ...
```

`copies` is `unchanged(...)`. `targets` maps each npm target's package to its exact target version (`""` when the triage names none). Both `*_problem` functions return a reason, `""` for none.

- [x] **Step 1: Write the failing tests of the reader**

```python
@pytest.mark.parametrize("text, found", [
    ("", {}), ("packages: [a]\n", {}), ("overrides:\n  semver: 1.10\n", {"semver": "1.10"}),
    ("overrides:\n  'semver@^6.0.0': 6.3.1\n  '@a/b': '2.0.0'\n", {"semver@^6.0.0": "6.3.1", "@a/b": "2.0.0"}),
    ("\ufeffoverrides:\r\n  a: 1.0.0\r\n", {"a": "1.0.0"}),
])
def test_overrides_keep_their_written_text(text, found):
    assert read_overrides(text.encode()) == found
```

  `test_refused`, one case each: an alias; an anchor; a merge key; an explicit tag (`!!python/object/apply:os.system`); a duplicate key in `overrides`; a duplicate key in another mapping; nesting of 21; two documents; not UTF-8; `MAX_BYTES + 1` bytes; a list as the document; `overrides` as a list; a mapping as a value; a null value; 2,001 entries; a key of 257 characters; a value of 257 characters; broken YAML. Each raises `WorkspaceFileError`, and a marker string `SECRET-9f` in the file is not in `str(exc)`. `test_the_limits_are_inclusive`: exactly 1 MiB, nesting of 20, 2,000 entries and 256 characters pass.
- [x] **Step 2: Write the failing tests of the rules**

```python
def test_problems():
    assert problems({"a": "1", "b": "2"}, {"a": "1", "b": "2", "c": "3"}) == []
    assert problems({"a": "1", "b": "2"}, {"b": "3"}) == ["'a' is missing from resolutions", "'b' is '3' in resolutions, not '2'"]
```

  - `workspace_problem`: 12 missing keys name the first 10 and then `and 2 more`; an override key naming a target must have the target version in both files; empty `resolutions` gives `""`.
  - `foreign_change`: another package's override added, removed, changed; a target's own is allowed.
  - `check` with `copies={"b": "2.0.0"}`: adding `"b": "2.0.0"` passes; adding `"b": "3.0.0"`, adding `"c"`, and **removing** `"b"` are refused.
  - `override_problem` (npm): a new `overrides.lodash` with no `resolutions`, and with another version, is refused; an unchanged entry with no `resolutions` passes; an unchanged entry that differs from `resolutions` is refused; an entry of another package is ignored.
- [x] **Step 3: Run them.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_workspace_pins.py --import-mode=prepend -q`. Expected: FAIL, no module `workspace_pins`.
- [x] **Step 4: Implement.** Check the size and decode first. Then walk `yaml.parse(text, Loader=yaml.SafeLoader)` with an explicit stack and build only the text of the top-level `overrides` scalars from the events, so nothing is constructed. A value must be a plain or quoted scalar with no explicit tag; an unquoted `null`, `~` or empty value is refused. Catch `yaml.YAMLError`, `RecursionError` and `ValueError`. In `_judge`, the exemption is one more reason to `continue` when `before` differs from `now`, `now` exists, its label is `_label("resolutions", key)` for a key of `copies`, and the values are equal. Which package an override key names comes from `_sole` and `_names`; a key like `a>b` names no target alone, so it counts as another package's.
- [x] **Step 5: Run them again with** `agentflow/tests/test_transitive_pin.py agentflow/tests/test_vuln_batch_pins.py`. Expected: PASS with no edit to the existing tests.
- [x] **Step 6: The gate step.**

---

### Task 6: The folder checks run in the pin lane

**Depends on:** Task 5
**Parallel group:** B

**Files:**
- Create: `agentflow/pin_folders.py` (only if the pin lane would pass 500 lines)
- Modify: `agentflow/pin_lane.py:77-145,187-290`, `agentflow/conformance.py:599`
- Test: `agentflow/tests/test_vuln_workspace_pins.py` (new), `agentflow/tests/test_vuln_pin_lane.py`, `agentflow/tests/test_vuln_batch_pins.py`

**Interfaces:**
- Consumes: everything Task 5 produces.
- Produces (C5): `pin_checked.workspace`, a list of `{"folder": str, "status": str, "reason": str, "keys": int}` with one row per folder that holds an npm target, present (maybe `[]`) in every new event. `ok` is false when any row is not `ok`.
- Produces, in `pin_lane.py`: `unproven(events: Sequence[Mapping], tree: str) -> bool`, true when `transitive_pin.last_passed` finds nothing or its event has no `workspace` key; and `comparison_sha(run) -> str` (renamed from `_comparison_sha`, for Task 11).

- [x] **Step 1: Write the failing tests**, reusing `npm_run`, `green`, `patch_act`, `pinned` and `worktree_of` from `test_vuln_pin_lane.py`:

| Test | Setup | Expected |
|---|---|---|
| `test_a_missing_override_is_refused_by_name_then_fixed` | base workspace `{lodash: 4.17.20, semver: 6.3.1}`; the patch pins only `lodash`, then copies both | first `pin_checked` refused, its reason holds `'semver' is missing from resolutions`; the fix prompt holds it too; the second is `ok`, `keys == 2` |
| `test_a_partial_copy_on_the_base_is_refused` | the base's `resolutions` already lacks `semver` | refused |
| `test_an_override_added_and_copied_on_the_branch_is_refused` | the patch adds `left-pad: 1.3.0` to both files | refused, names `left-pad` |
| `test_a_removed_workspace_file_is_refused` | the file, then only its `overrides`, removed | refused both times |
| `test_an_unreadable_file` | an alias in the file: changed on the branch / the same as the base | `refused` / `cannot_run` and a `blocked` stop with `WAYS_OUT` |
| `test_a_symlink_is_never_followed` | the head file, then the base blob, is a symlink | never `ok` |
| `test_a_direct_dependency_gets_the_folder_checks_alone` | `lodash` in `dependencies` | a missing copy is refused; with a full copy the event has `mode == ""` and the PR still says `Pin: not required (direct dependency)` |
| `test_a_direct_dependency_in_a_workspace_member_is_not_stopped` (Review Focus 2) | folder `packages/web`, workspace file at the root | no stop |
| `test_a_pack_without_resolutions_needs_nothing` | a direct dependency, no `resolutions`, an odd but unchanged workspace file | no stop |
| `test_a_major_leaves_other_overrides_to_the_reviewer` | `MAJOR_FACTS`, another override changed and copied | `ok`; with the copy missing, refused |
| `test_npm_versions_that_differ_are_refused` | `overrides.lodash` 4.17.21, `resolutions.lodash` 4.17.22 | refused |
| `test_off_turns_it_all_off` | `transitive_pin: "off"` | no `pin_checked` |
| `test_a_ci_fix_that_drops_a_copied_entry_is_not_pushed` | after `finish`, a CI fix removes `semver` | `gate_failed`, nothing pushed |
| `test_an_old_event_is_checked_again` | a passing `pin_checked` without `workspace` on the tree | the audit checks again |
| `test_the_pr_line` | a full copy of 12 | ``Workspace pins: `resolutions` holds all 12 overrides of `pnpm-workspace.yaml` `` |

- [x] **Step 2: Run them.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_vuln_workspace_pins.py --import-mode=prepend -q`. Expected: FAIL, the event has no `workspace`.
- [x] **Step 3: Implement.**
  - Group `_targets` by `_folder`, npm only. A folder is judged once, after its targets' pin rules, with the texts `_manifests` read. For a folder with no pin rule, read the two texts without `_require_standalone`.
  - Read the head file with `safeio.read_bytes(…, workspace_pins.MAX_BYTES)` behind the same parent-symlink test as `_head_text`, and the base with `gitops.read_blob`, refusing a symlink blob. Keep "missing" apart from "can't be read".
  - The workspace file is needed when the head's `resolutions` is not empty, or when its bytes differ from the merge base's.
  - Order in a folder: file or `overrides` removed → `foreign_change` (skipped when the folder has a major target) → `workspace_problem` → `override_problem`. The first reason wins.
  - `go_on` says `refused package.json or pnpm-workspace.yaml`. The verdict of the event is the pin's first failure, else the folder's.
  - `run_check` returns `None` with no event only when there is neither a pin rule nor an npm folder.
  - `conformance.audit` tests `pin_lane.unproven(...)`. `probe_before_push` already calls `recheck`.
  - The PR line comes after the `Pin:` lines, only for a folder that was compared (`keys > 0`) and passed on the pushed tree. A subfolder shows its path; several folders are joined with `; `.
  - If `pin_lane.py` would pass 500 lines, put the folder part in `agentflow/pin_folders.py`, imported by `pin_lane.py`.
- [x] **Step 4: Run them again with** `agentflow/tests/test_vuln_pin_lane.py agentflow/tests/test_vuln_batch_pins.py`, then `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_conformance.py --import-mode=prepend -q -k "vuln or pin or probe"`. Expected: PASS. Existing assertions change only where a direct dependency now records an event.
- [x] **Step 5: The gate step.**

---

### Task 7: The prompts, the skill and the `Retired` entries

**Depends on:** Task 4, Task 6

**Files:**
- Modify: `agentflow/prompts/vuln_plan.md`, `vuln_plan_review.md`, `vuln_patch.md`, `vuln_review.md` (items 4 and 7), `agentflow/skills/agentflow-patch/SKILL.md`, `agentflow/pack_fix.py`
- Test: `agentflow/tests/test_vuln_batch_prompts.py`, `agentflow/tests/test_vuln_major.py` (`test_vuln_plan_prompts`), `agentflow/tests/test_pack_fix.py`

- [x] **Step 1: Write the failing tests.** `test_the_prompts_of_issue_306` asserts, on whitespace-normalised text:

| File | Must hold | Must no longer hold |
|---|---|---|
| `vuln_plan.md`, `SKILL.md` | `one task for all targets whose bump is patch or minor`; `one task per major package`; `` under `## Left out`, change nothing for it ``; `if every target of the task is left out, change nothing and finish as done`; `a target with no triage entry counts as major` | `one upgrade task per target` |
| `vuln_plan_review.md` | a target in no upgrade task or in two; a skipped target in one; patch and minor targets split over several tasks; a major package split by manifest or sharing a task; a task without the sentence | the old "a target with no upgrade task" sentence |
| `vuln_plan.md`, `vuln_patch.md`, `SKILL.md` | `pnpm 9`; `pnpm 10–12`: the pin in both files at the same version, every other override of `pnpm-workspace.yaml` copied into `resolutions` unchanged, the target's own added when there is none; npm: the same version in `overrides` and `resolutions` | `pnpm 9–10`, `pnpm 11` |
| `vuln_review.md` | item 4: `unless` the summary shows, from the release notes, that no breaking change applies; item 7: a copy of an unchanged workspace override is allowed | `The runner does not read` |

  In `test_pack_fix.py`: an override that holds each old sentence is repaired by `validate --fix`, and `test_register_matches_the_engine_prompts` stays green.
- [x] **Step 2: Run them.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_vuln_batch_prompts.py agentflow/tests/test_pack_fix.py --import-mode=prepend -q`. Expected: FAIL.
- [x] **Step 3: Implement.** Keep `vuln_triage.md` as it is. The Yarn text stays. Each reworded sentence gets one `Retired` entry with `retired_in` set to the new version of Task 17. The older entries `vuln_patch-one-package-pin` and `vuln_review-one-package-pin` have a `new` text that must stay in the prompt, so update their `new` when those sentences change.
- [x] **Step 4: Run them again with** `agentflow/tests/test_vuln_major.py agentflow/tests/test_vuln_lane.py agentflow/tests/test_vuln_pin_lane.py`. Expected: PASS.
- [x] **Step 5: The gate step.**

---

### Task 8: The keys `gates.<name>.needs` and `gate_sets.lockfiles`

**Depends on:** Task 1, Task 3
**Parallel group:** C

The one task for these keys (all-lanes spec, "Settings page"): loading, `validate`, a Settings case for each and their §14 lines. Tasks 10 and 11 give them their effect.

**Files:**
- Modify: `agentflow/gate_config.py`, `agentflow/gate_select.py`, `agentflow/config_validate_lanes.py:27-85`, `docs/agentflow-playbook.md` §14
- Test: `agentflow/tests/test_gate_needs.py` (new), `agentflow/tests/test_config_edit.py:1268,1424-1425` (in place)

**Interfaces:**
- Produces (F1, F4): `Gate.needs: tuple[str, ...] = ()`; `gate_select.LOCKFILES = "lockfiles"`; and, pure, in `gate_select.py`:

```python
def order(names: Sequence[str], gates: Mapping[str, Gate]) -> list[str]: ...   # needed gates first, else the asked order; each once
def cycle(gates: Mapping[str, Gate]) -> list[str]: ...                         # ["a", "b", "a"], or []
```

- [x] **Step 1: Write the failing tests**

```python
def test_order():
    gates = made(build=(), types=("build",), e2e=("types",), lint=())
    assert order(["lint", "e2e", "types"], gates) == ["lint", "build", "types", "e2e"]
    assert order(["types", "build"], gates) == ["build", "types"]
```

  `test_validate_refuses`, one case each at `gates.<name>.needs`: a string instead of a list; a list holding a number; an unknown gate; the gate itself; a cycle, with the text `a -> b -> a`; a need in another `group`. `test_the_lockfiles_set`: a member without `inputs` is an error at `gate_sets.lockfiles`; the set without `vuln` in `lanes` is a warning; with both right there is no issue, and an absent set gives none.

  In `test_config_edit.py`, on the existing lines: `"gates.unit.needs: [lint]"` joins the `change` list of `:1268`, and `["gate_sets", "lockfiles"]` the `key` list of `:1424`.
- [x] **Step 2: Run them.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gate_needs.py --import-mode=prepend -q`. Expected: FAIL, `Gate` has no `needs`.
- [x] **Step 3: Implement.** `order` must end on a cycle (each name once), because a run can meet a config nobody validated.
- [x] **Step 4: Run** the new file, `agentflow/tests/test_config_keys.py` and `agentflow/tests/test_explain_golden.py`, then `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py --import-mode=prepend -q -k "protected"`. Expected: PASS.
- [x] **Step 5:** `bin/agentflow validate` prints "0 warnings", then the gate step.

---

### Task 9: Skip a gate whose `inputs` no changed file matches

**Depends on:** Task 1
**Parallel group:** B

**Files:**
- Modify: `agentflow/gate_select.py`, `agentflow/gates.py` (`_run_resolved`), `agentflow/gate_tier.py`, `agentflow/step_gates_lane.py:146-170`
- Test: `agentflow/tests/test_gate_select.py`, `agentflow/tests/test_gate_tier.py`, `agentflow/tests/test_verify_ci.py`

**Interfaces:**
- Produces (F2): `tiered(gate, tier, changed, cwd, *, setup: bool = False) -> Choice`, with the skip reason `no changed file matches its inputs`; `matching(gate: Gate, changed: Sequence[str]) -> bool`, true when any path matches `gate.inputs` (Task 11 uses it).
- Changes: `gate_tier.choose(fix, ci_tier, step_tier, start_head, touched: Sequence[str] | None = ())`. With `fix` paths, `changed` is the union of `fix` and `touched`; `touched=None` means it couldn't be read, and gives the full tier.

- [x] **Step 1: Write the failing tests**

```python
WEB = Gate(name="web", run="test", inputs=["web/**"])

@pytest.mark.parametrize("tier, changed, setup, skip", [
    ("affected", ["web/a.ts"], False, ""), ("affected", ["api/a.py"], False, "no changed file matches its inputs"),
    ("affected", ["web/deleted.ts"], False, ""), ("full", ["api/a.py"], False, ""), ("affected", ["api/a.py"], True, ""),
])
def test_the_skip(tmp_path, tier, changed, setup, skip):   # nothing exists in tmp_path, so every path is a deleted file
    choice = tiered(WEB, tier, changed, tmp_path, setup=setup)
    assert choice.skip == skip and choice.tier == ("affected" if skip else "full")

def test_no_inputs_always_runs(tmp_path):
    assert tiered(replace(WEB, inputs=[]), "affected", ["api/a.py"], tmp_path) == Choice(replace(WEB, inputs=[]), "full")

def test_a_ci_fix_adds_what_the_step_changed():
    assert choose(["a"], None, "full", "abc", ["b", "a"]) == {"tier": "affected", "changed": ["a", "b"]}
    assert choose(["a"], None, "full", "abc", None) == {"tier": "full", "changed": ()}
```

  And, as runs: `test_a_skip_still_owes_the_full_set` (a `gate_result` with `skipped` and tier `affected`; `deferred_full` is true, `reusable_passes` doesn't return it, and the full set then runs); `test_a_file_renamed_out_of_the_folder_runs_its_gate` (Review Focus 3: `git mv web/a.ts api/a.ts` in a step, and `web` runs); `test_a_ci_fix_that_edits_another_folder_runs_its_gate` (the session edits a file outside the failed checks' paths, committed by the runner or not).
- [x] **Step 2: Run them.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gate_select.py agentflow/tests/test_gate_tier.py agentflow/tests/test_verify_ci.py --import-mode=prepend -q`. Expected: FAIL.
- [x] **Step 3: Implement.** Match with `guards.path_matches` on the path as it is, as `hash_inputs` does. Don't drop odd names: an unusual path may only cause a run, never a skip. `_gate_tier` reads `touched` as its last branch does today (`changed_paths` from `sr.start_head` plus `_accepted_unfinished`), and passes `None` for no start commit or a git error. `changed_paths` runs with `--no-renames`, so a renamed file gives both its names.
- [x] **Step 4: Run them again with** `agentflow/tests/test_gates.py agentflow/tests/test_ci.py`. Expected: PASS.
- [x] **Step 5: The gate step.**

---

### Task 10: A gate that runs also runs the gates it needs

**Depends on:** Task 8, Task 9

**Files:**
- Modify: `agentflow/gate_select.py`, `agentflow/gates.py` (`run_gates`, `_run_resolved`, `run_gates_reusing`), `agentflow/vuln.py:431`, `agentflow/init.py:484,495`, `agentflow/sync_lane.py:370`
- Test: `agentflow/tests/test_gate_needs.py`

**Interfaces:**
- Consumes: `order`, `tiered`, `Choice`, `Gate.needs`.
- Produces: `gate_select.choose(names, gates, tier, changed, cwd, *, setup: Collection[str] = (), settled: Collection[str] = ()) -> list[Choice]`. It returns the asked gates and the ones they pull in, in `order`. `settled` names needed gates that must not run again.
- Changes: `run_gates(..., settled: Collection[str] = ())`. Results come in `choose` order, so a single asked gate is last.

- [x] **Step 1: Write the failing tests**, on gates that append their name to a file:

| Test | Expected |
|---|---|
| `test_a_need_runs_first_at_both_tiers` | `types` alone, needing `build`: the file reads `build types` at `full` and at `affected` |
| `test_a_chain_and_a_shared_need_run_once` | `e2e → types → build` and `lint → build`: `build` once, before both |
| `test_a_need_uses_its_own_run` | `build` has `affected` and unmatched `inputs`: its `run` command runs, tier `full` |
| `test_a_skipped_gate_pulls_nothing_in` | `types` skipped by its `inputs`: `build` doesn't run |
| `test_a_failed_need_does_not_stop_its_needer` | both results are there, `build` failed |
| `test_a_passed_need_is_reused` | a pass of `build` on this tree, then a skip of it: not run, named in `gates_reused` |
| `test_a_need_whose_last_run_failed_runs_again` | a pass, then a failure of `build` on the same tree: runs |
| `test_a_reused_gate_pulls_nothing_in` | `types` itself is reused: nothing runs |
| `test_the_sync_baseline_ignores_a_need` | a failing `build` in the sync lane's baseline of `types`: only `types` is compared |
| `test_a_single_gate_result_is_the_asked_one` | the probe of a vuln run needs `build`: the verdict reads the probe's output |

- [x] **Step 2: Run them.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gate_needs.py --import-mode=prepend -q`. Expected: FAIL, `build` never runs.
- [x] **Step 3: Implement.** In `choose`, decide the asked gates first. Then add the needs of every gate that runs, until nothing is added: a needed gate becomes `Choice(gate, "full")`, even when it was asked for and would be skipped or use `affected`. In `run_gates_reusing`, take digests and hashes over the closure, and reuse a needed gate only when `reusable_passes` has it **and** its last `gate_result` that wasn't skipped is a pass. Hand those names to `run_gates` as `settled`, and match its results by name rather than with `next(fresh)`. The three callers that unpack one result (`vuln.py`, `init.py` twice) take the last one, and `sync_lane.py:370` keeps only the result whose name it asked for. The other callers read every result and stay as they are. Every needed gate that ran gets its own `gate_result`.
- [x] **Step 4: Run them again with** `agentflow/tests/test_gates.py agentflow/tests/test_gate_live.py agentflow/tests/test_vuln_lane.py agentflow/tests/test_verify_ci.py`, then `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_init.py --import-mode=prepend -q -k baseline`. Expected: PASS.
- [x] **Step 5: The gate step.**

---

### Task 11: The vuln lane runs the frozen install

**Depends on:** Task 6, Task 8, Task 10

**Files:**
- Modify: `agentflow/step_gates_lane.py`, `agentflow/bug_eval.py:260-275,327-341`, `agentflow/conformance.py:599-603,676-693`
- Test: `agentflow/tests/test_vuln_lockfiles.py` (new)

**Interfaces:**
- Consumes: `gate_select.LOCKFILES`, `gate_select.matching`, `pin_lane.comparison_sha`, `run_gates_reusing`.
- Produces, in `step_gates_lane.py`: `run_lockfiles(cfg: Config, run: Run, worktree: Path, key: str) -> list[GateResult]`. It returns `[]` outside the vuln lane, with no set, and when no member's `inputs` match a file changed since the merge base. It records its results.

- [x] **Step 1: Write the failing tests**, on a lockfile gate that is a small Python script comparing `package.json` with `package-lock.json`:
  - `test_only_a_changed_lockfile_runs_its_gate`: two members, one folder changed: one `gate_result`.
  - `test_a_failure_after_patch_goes_to_the_fix_loop`: the fix session gets the gate's output, and the second try passes.
  - `test_a_failure_at_advisory_green_stops_for_a_person`: a stop for a person, as for a refused pin at this step.
  - `test_a_failure_in_the_audit_is_not_pushed` and `test_a_failure_after_a_ci_fix_is_not_pushed`: `gate_failed`, and the remote branch hasn't moved.
  - `test_a_pass_is_reused_while_the_inputs_stay`: one real run, then `gates_reused`.
  - `test_a_feature_run_never_runs_it`.
  - `test_it_runs_with_the_pin_check_off`: `vuln.transitive_pin: "off"`.
  - `test_unreadable_changes_are_a_failure`: `changed_paths` raises: one failing result named `lockfiles`, never `[]`.
  - `test_no_obligation_is_added`: a pack without the set finishes as today.
- [x] **Step 2: Run them.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_vuln_lockfiles.py --import-mode=prepend -q`. Expected: FAIL, no `run_lockfiles`.
- [x] **Step 3: Implement.** Changed files are `guards.changed_paths(worktree, comparison_sha(run), snapshot(worktree))`. Call it right after the pin check at each of its moments: `_check_cleared` returns its failures together with the pin's, `_run_cleared_step` stops, and `conformance.audit` and `probe_before_push` share one helper that raises `gate_failed` in both `policy.enforce` modes. Every member runs through the normal gate environment, which holds no host token.
- [x] **Step 4: Run them again with** `agentflow/tests/test_vuln_lane.py agentflow/tests/test_vuln_pin_lane.py agentflow/tests/test_vuln_workspace_pins.py agentflow/tests/test_vuln_major.py`. Expected: PASS.
- [x] **Step 5: The gate step.**

---

### Task 12: `doctor` compares this machine and the pack with CI

**Depends on:** none

**Files:**
- Create: `agentflow/ci_tools.py`, `agentflow/detect_folders.py`, `agentflow/doctor_ci.py`
- Modify: `agentflow/detect.py` (a public reader, at most 10 lines), `agentflow/doctor.py:1208-1217,1237-1275` (`_gate_time_checks` moves out)
- Test: `agentflow/tests/test_ci_tools.py`, `agentflow/tests/test_doctor_ci.py` (new)

**Interfaces:**
- Produces, in `ci_tools.py` (pure; `read` returns a base-branch file's text or `None`):

```python
@dataclass(frozen=True)
class Stated:
    tool: str      # "node", "python", "go", "uv" or "pnpm"
    version: str   # numeric parts only: "22", "3.12"
    file: str

def plain(value: object) -> str | None: ...                                            # "v22.x" -> "22"; None for any other form
def stated(workflows: Mapping[str, str], read: Callable[[str], str | None]) -> list[Stated]: ...
def differs(local: str, versions: Sequence[Stated]) -> Stated | None: ...              # None when one of them matches
```

- Produces, in `detect_folders.py`: `Lockfile(path: str, folder: str, manager: str)`, manager one of `pnpm`, `npm`, `yarn`, `uv`; `lockfiles(paths: Iterable[str]) -> list[Lockfile]`; `kinds(name: str, run: str) -> frozenset[str]` over `test`, `lint`, `types`, `format`, `build`.
- Produces, in `detect.py`: `ci_steps(repo) -> tuple[list[tuple[str, str, str]], Source]`, the `(name, command, folder)` of every CI step it can read at the base branch, and the reader.
- Produces, in `doctor_ci.py`: `checks(cfg, repo) -> list[Check]`, `gate_time_checks(cfg, repo, names)`.

- [x] **Step 1: Write the failing tests** of `ci_tools`

```python
@pytest.mark.parametrize("value, version", [("22", "22"), (22, "22"), ("v20.11.1", "20.11.1"), ("3.12.x", "3.12"), ("22.x", "22"),
    (">=20", None), ("latest", None), ("lts/*", None), ("${{ matrix.node }}", None), ("1.2.3.4", None), ("20-beta", None), (None, None), ([22], None)])
def test_plain(value, version): assert plain(value) == version

def test_only_the_stated_parts_are_compared():
    assert differs("22.4.1", [Stated("node", "22", "ci.yml")]) is None
    assert differs("22.4.1", [Stated("node", "20", "a.yml"), Stated("node", "22.4", "b.yml")]) is None
    assert differs("20.11", [Stated("node", "22", "ci.yml")]) == Stated("node", "22", "ci.yml")
    assert differs("2.10.0", [Stated("uv", "2.1", "ci.yml")]) is not None
```

  Also one case per source: `actions/setup-node`, `setup-python`, `setup-go`, `astral-sh/setup-uv` with the version input and with a version file; `pnpm/action-setup` with `version`, and without it `packageManager` of the root `package.json`. An unquoted `3.10` (YAML reads `3.1`) gives no row. A version file outside the repository or with a `..` part is not read. Broken YAML gives nothing.
- [x] **Step 2: Write the failing tests** of `doctor_ci`:
  - `test_a_version_that_differs_warns`: detail `node 20.11 here, CI uses 22 (.github/workflows/ci.yml)`, status `warn`. No row when it matches, when no gate runs the tool, and for a manager that `packageManager` pins or whose command names its version (`npx pnpm@10`).
  - `test_the_tool_never_comes_from_the_repository`: a `node` script in the repository, on the gate `PATH`, is not run; the working folder is an empty temporary one.
  - `test_a_tool_with_no_usable_version_gives_no_row` (Review Focus 5): it exits 1, prints words, or outlives the time limit.
  - `test_ci_steps_with_no_gate_make_one_row`: `CI runs these with no gate here: lint (web), types (api)`; a gate of the same kind in **another** folder doesn't cover a step; 12 steps show 10 and `and 2 more`.
  - `test_a_lockfile_with_no_frozen_install_warns`: at most 10 rows, only with `vuln` in `lanes`, none for a lockfile that a `lockfiles` member's `inputs` match.
  - `test_no_row_is_ever_a_failure`, and an unreadable repository gives `[]`.
- [x] **Step 3: Run them.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ci_tools.py agentflow/tests/test_doctor_ci.py --import-mode=prepend -q`. Expected: FAIL, no module `ci_tools`.
- [x] **Step 4: Implement.** Workflow text goes through `detect`'s reader and its size and job limits. A number YAML turned into a float counts only for a source the text shows quoted, so read the raw scalar or give no row. Find the tool with the operator's own `PATH` (`os.environ`), drop a hit whose resolved path is inside the repository, and run the absolute path with `run_bounded`. Node counts as used when a gate runs `node`, `npm`, `npx`, `pnpm` or `yarn`; Python for `python` and `python3`; uv for `uv` and `uvx`. `kinds` uses the words of `detect._GATE_WORDS` and `_FAST_WORDS`, split by kind, plus the words `format`, `fmt`, `prettier` and `build`. `doctor.py` imports `doctor_ci` inside `run_checks`.
- [x] **Step 5: Run them again with** `agentflow/tests/test_detect.py agentflow/tests/test_doctor_gate_programs.py`, then `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor.py --import-mode=prepend -q -k "gate or run_checks"`. Expected: PASS.
- [x] **Step 6:** `bin/agentflow doctor` finishes and shows no new `fail`, then the gate step.

---

### Task 13: What `init` proposes: `inputs`, every CI test job, the frozen install

**Depends on:** Task 8, Task 10, Task 12

**Files:**
- Modify: `agentflow/detect_folders.py`, `agentflow/detect.py:84-86,949-965`, `agentflow/init.py:134-160,186-262`, `docs/proposals/agentflow-issue-306-all-lanes.md` ("Checks by hand")
- Test: `agentflow/tests/test_init_folders.py` (new), `agentflow/tests/test_detect.py:740-761`, `agentflow/tests/test_init.py:855,977,984` (in place)

**Interfaces:**
- Consumes: `Lockfile`, `lockfiles`, `Stated`, `plain`, `transitive_pin.workspace_owner`.
- Produces (F3): `Detected.ci_test_jobs: tuple[str, ...] = ()` in place of `ci_test_job`; `Detected.lockfile_gates: dict[str, dict]`.
- Produces, in `detect_folders.py`:

```python
TESTED: tuple[str, ...]     # the managers whose command passed the hand check
def own_inputs(gates: Mapping[str, dict], paths: Collection[str], read: Callable[[str], str | None]) -> tuple[dict[str, list[str]], list[str]]: ...
def ci_test_jobs(verify: list[str], gates: Mapping[str, dict], jobs: Mapping[str, str | None]) -> tuple[str, ...]: ...
def frozen_gates(found: Sequence[Lockfile], versions: Sequence[Stated], taken: Collection[str], read) -> tuple[dict[str, dict], list[str]]: ...
```

- [ ] **Step 1: Check the commands by hand** and write each result under "Checks by hand" of the all-lanes spec. In a toy project in a temporary folder outside the worktree, run each command of the spec's table 5.3 on a matching and on a stale lockfile, on pnpm 10, 11 and 12, and compare the folder before and after. `TESTED` holds only the managers that passed on the match, failed on the stale one and wrote nothing git would show. If a command can't be run here (no network, or denied), write "not run: <why>", leave that manager out of `TESTED`, and go on.
- [ ] **Step 2: Write the failing tests**
  - `test_a_subfolder_with_its_own_lockfile_gets_inputs`: `web/package.json` and `web/pnpm-lock.yaml`, a CI step in `web`: the gate has `inputs: ["web/**"]`, and the pack's comment asks to check it before `gates_confirmed: true`.
  - `test_a_workspace_member_only_gets_a_note`: a root `package.json` with `workspaces`, a root `pnpm-workspace.yaml`, a `[tool.uv.workspace]`, a `go.work`: no `inputs`, one note each. The same for a subfolder with no lockfile. A root gate gets neither.
  - `test_every_ci_test_job_is_listed`: `#   ci_checks: ["unit", "e2e"]`; distinct, in order, at most 10; no fast check; one unsafe name is left out and keeps `CI_NAME_NOTE`.
  - `test_the_frozen_install_is_proposed` (with `TESTED` patched to all four):

```python
assert pack["gates"]["web_lockfile"] == {
    "run": "npx --yes pnpm@10.4.1 install --frozen-lockfile --lockfile-only --ignore-scripts", "cwd": "web",
    "inputs": ["web/package.json", "web/pnpm-lock.yaml", "web/pnpm-workspace.yaml"]}
assert pack["gate_sets"]["lockfiles"] == ["web_lockfile"]
```

  - `test_a_version_that_is_not_plain_never_reaches_a_command`: `10.4.1; rm -rf /`, `10.x`, `^10`, `latest`, `10.4.1\n`, no version: no pnpm or npm gate, one note.
  - `test_yarn_needs_a_stated_yarn_2`: `packageManager: yarn@4.1.0` gives the gate; `yarn@1.22.0` and no `packageManager` give a note.
  - `test_no_proposal`: a manager not in `TESTED` gives a note; a pack with no probe gate, without `vuln` in its lanes, or on Azure Repos gets neither gate nor set.
  - `test_the_written_pack_validates`: `validate` on the result has no error.
- [ ] **Step 3: Run them.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_init_folders.py --import-mode=prepend -q`. Expected: FAIL.
- [ ] **Step 4: Implement.** Test the version with `re.fullmatch(r"[0-9]+(\.[0-9]+){0,2}", version)` right where the command is built. Name the gate `<folder>_lockfile`, with `/` and other characters as `_`, `root_lockfile` at the root, and a number added when taken. A folder that YAML, a glob or a shell could read in another way gets a note, not a gate. Paths come from `gitops.verified_tree_paths` at the base ref. "The pack gets the vuln lane" is the test `vuln_setup.vuln_block` uses (a probe found or in the starter), plus `vuln` in the merged `lanes` and a forge that isn't Azure Repos.
- [ ] **Step 5: Run them again with** `agentflow/tests/test_detect.py agentflow/tests/test_vuln_init.py agentflow/tests/test_plug_and_play.py`, then `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_init.py --import-mode=prepend -q -k "ci_ or pack or render"`. Expected: PASS.
- [ ] **Step 6: The gate step.**

---

### Task 14: `early_log` on every forge

**Depends on:** none
**Parallel group:** A

**Files:**
- Modify: `agentflow/forge.py:237`, `agentflow/forge_github.py:181-186,398-410`, `agentflow/forge_azure.py:780`, `agentflow/forge_gitlab.py:301`, `agentflow/gitlab_pipelines.py:218`, `agentflow/tests/bin/gh`
- Test: `agentflow/tests/test_forge_early_log.py` (new)

**Interfaces:**
- Produces (F5), on the `Forge` protocol and in the three forges:

```python
def early_log(self, wt: Path, check: Check) -> str | None:
    """The failed check's log while other checks still run, or None when it can't be read yet. Never raises."""
```

- [x] **Step 1: Write the failing tests**
  - GitHub: the stand-in answers `gh api repos/{owner}/{repo}/actions/jobs/222/logs` from `FAKE_GH_JOB_LOG` and exits 1 without it. Text gives the text; exit 1 from both reads, an empty or blank log, a check with no job link, and a link whose job id isn't digits give `None`. A link such as `…/job/222/../../x` runs no command. The log is cut as `failed_log`'s is.
  - GitHub Enterprise: the call carries the connection's `GH_HOST`.
  - Azure and GitLab: a readable log gives its text; the "unavailable" text their `failed_log` returns on an error gives `None`; a `HostError` gives `None`.
  - `test_every_forge_has_it`: each forge class defines `early_log`.
- [x] **Step 2: Run them.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_forge_early_log.py --import-mode=prepend -q`. Expected: FAIL, no `early_log`.
- [x] **Step 3: Implement.** GitHub reuses `job_of` for the id and `_gh` for the call. When REST gives nothing, it tries the read `failed_log` uses (`gh run view --job … --log-failed`), which works once that job's workflow run has finished. For Azure and GitLab, split the read that can say "unavailable" from the text that reports it, so `early_log` never compares message strings. `forge_azure.py` has 58 lines of room.
- [x] **Step 4: Run them again with** `agentflow/tests/test_forge.py agentflow/tests/test_forge_gitlab.py agentflow/tests/test_host_seams.py`, then `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_forge_azure.py --import-mode=prepend -q -k log`. Expected: PASS.
- [x] **Step 5: The gate step.**

---

### Task 15: A CI fix starts while other checks still run

**Depends on:** Task 14
**Parallel group:** C

**Files:**
- Create: `agentflow/ci_early.py`, `agentflow/ci_early_lane.py`
- Modify: `agentflow/ci_lane.py:165-213,290-375,490-572` (`_fix` and `_report` move out; it ends shorter than 999 lines), `agentflow/activity.py:42`, `agentflow/metrics.py:61`
- Test: `agentflow/tests/test_ci_early.py`, `agentflow/tests/test_ci_early_lane.py` (new)

**Interfaces:**
- Consumes: `Forge.early_log` (Task 14).
- Produces, in `ci_early.py` (pure). `ready_early` is as in the all-lanes spec, "Code style":

```python
MAX_SESSIONS = 3
def ready_early(checks: Sequence[Check], fixes: int, fix_rounds: int, handed: Collection[str]) -> list[Check]: ...

@dataclass(frozen=True)
class Round:
    handed: tuple[str, ...]  # the check names its sessions had, in order, each once
    sessions: int
    head: str                # HEAD before its first session
    early: bool

def open_round(events: Sequence[Mapping], key: str) -> Round | None: ...
```

- Produces: the event `ci_handed` `{key, session, names, head, early}`, written just before a session starts. `ci_round` gains `early: bool` (F6), and its `failed` holds every name of the round.
- `open_round` reads the `ci_handed` events after the last `ci_round`, the last `hitl_approved` of `key`, and the last event that carries a pushed sha (`CILane._pushed_sha` lists them). `None` when there are none.
- `_wait(key, url, *, settle: bool = False)`. With `settle` it never returns early.

- [x] **Step 1: Write the failing rule tests**

```python
def test_ready_early():
    checks = [check("unit", "fail"), check("e2e", "cancel"), check("lint", "pending"), check("types", "fail")]
    assert [c.name for c in ready_early(checks, 0, 2, {"types"})] == ["unit"]
    assert ready_early(checks, 2, 2, ()) == []
```

  `open_round`: two sessions join their names once each and keep the first `head`; a `ci_round`, an approval or a pushed sync closes the round; another key's events don't count.
- [x] **Step 2: Write the failing lane tests**, on `test_ci.py`'s `gh` fixture and helpers, with `FAKE_GH_JOB_LOG` set. `mixed` is `unit` failed and `e2e` pending.

| Test | `gh` plays | Expected |
|---|---|---|
| `test_a_fix_starts_while_others_run` | `mixed`, `mixed`, `PASS` | one session, one push, `ci_round` with `early: true`, `failed: ["unit"]` |
| `test_a_second_failure_meanwhile_joins_the_push` | `mixed`, then both failed, `PASS` | two sessions, **one** push, one `ci_round` naming both |
| `test_a_failure_after_the_push_is_the_next_round` | `mixed`, `mixed`, then `e2e` failed, `PASS` | two rounds |
| `test_a_session_that_changes_nothing_waits_for_the_rest` | `mixed` then `e2e` failed | a session for `e2e` in the same round; with `e2e` passing instead, one rerun |
| `test_no_readable_log_waits` | no `FAKE_GH_JOB_LOG` | today's behaviour, `early: false` |
| `test_a_cancelled_check_waits` | `unit` cancelled, `e2e` pending | no session until all settle |
| `test_the_last_round_waits_for_every_check` | `fix_rounds` used up | the stop's report names both failures |
| `test_a_round_has_at_most_three_sessions` | a new failure on every read | three sessions, then the push |
| `test_one_name_is_handed_over_once` (Review Focus 4) | `unit` failed and a second `unit` pending, which then fails | one session |
| `test_unreadable_checks_before_the_push_still_push` | an error on the re-read | the push happens |
| `test_a_resume_finishes_the_round` | stopped during the session, and again after its commit but before the push | the same session goes on; the commit is pushed, with no new session and no rerun |
| `test_a_failed_target_is_synced_first` | the target has the same failure | `_moved_target_sync` runs before any session |
| `test_ready_still_needs_every_check` | `mixed` for ever | never marked ready |

- [x] **Step 3: Run them.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ci_early.py agentflow/tests/test_ci_early_lane.py --import-mode=prepend -q`. Expected: FAIL, no module `ci_early`.
- [x] **Step 4: Implement.** One method, `CIEarlyLane._fix_round(phase, step, key, url, fixes, checks) -> Literal["pushed", "unchanged", "again", "stopped"]`, holds the all-lanes spec's 6.2, and `watch_ci` acts on its answer:
  1. Emit `ci_handed`, run `_fix` on the checks not yet handed over, and compare `HEAD` with the round's first `head`.
  2. Changed: read the checks once. A new `ready_early` check with a readable log, and fewer than `MAX_SESSIONS` sessions: go to 1. Else `_push`.
  3. Unchanged: `_wait(settle=True)`. New failures: go to 1. None: `"unchanged"`, and `watch_ci` reruns or stops as today. Any verdict other than `fail`: `"again"`, back to the watch loop.
  4. On entry, `open_round` tells what an interrupted round handed over. The names of an unfinished session count as not handed over, so `_next_session` resumes it. A round whose commit isn't pushed yet goes straight to 2.

  `_wait` returns `fail` early when `ready_early` has a check whose `early_log` is readable, and hands only those checks on. `_report` uses the early log it already read, with the same tail and the same framing, and `failed_log` once everything has settled. Update the docstrings of `ci_lane.py` that say a failure waits for the rest.
- [x] **Step 5: Run them again with** `agentflow/tests/test_ci.py agentflow/tests/test_ci_evidence_lane.py agentflow/tests/test_ci_queue_lane.py agentflow/tests/test_auto_merge.py`. Expected: PASS. `test_ci.py` needs no edit, because its stand-in gives no early log.
- [x] **Step 6:** `wc -l agentflow/ci_lane.py` is under 999, then the gate step.

---

### Task 16: Documentation and the checks by hand

**Depends on:** Task 4, Task 7, Task 11, Task 13, Task 15

**Files:**
- Modify: `docs/agentflow-playbook.md`, `docs/feature-map.md`, `ARCHITECTURES.md`, `docs/large-files.md`, `docs/specs/agentflow-issue-306.md` ("Checks by hand" only), `docs/specs/agentflow-issue-191.md`, `docs/specs/agentflow-issue-266.md`, `docs/specs/agentflow-vuln-transitive-pin-proposal.md`
- Test: `agentflow/tests/test_feature_map.py` (run, not changed)

- [ ] **Step 1: Playbook.** §8: the CI step starts a fix early, one push is one round, at most three sessions. §10: the two paths of a major. §12: one row each for the new refusals (a missing override, a workspace file that can't be read, a foreign override, npm versions that differ, a failed frozen install), and why a run stops when `vuln.major_path` changes to `full` after the patch. §13: "The pin" with both files, the lane's paths, the frozen install command per manager with its hand-check result, and the three `doctor` rows. §14: `inputs` now also skips at the affected tier.
- [ ] **Step 2: The other maps.** `docs/feature-map.md`: `vuln-lane`, and the entries that own `doctor`, `init`, gates and the CI step, with the new modules in their Code lines. `ARCHITECTURES.md`: §5 for the eight new modules and what `major_bump` now means, §6.5 for the early fix, §6.3 for the skip and `needs`. `SETUP.md` doesn't list `doctor`'s rows apart from the Windows ones, so it stays.
- [ ] **Step 3: The three amended specs** get a short section "Changes made by issue 306" that links to the vuln spec. Leave every `Status:` line for a person.
- [ ] **Step 4: The vuln spec's hand checks.** In a toy repository in a temporary folder outside the worktree: a frozen install on pnpm 10, 11 and 12 with the full and the partial copy, then with override values `-`, `catalog:` and `$name`. Write each result in the spec. Where it can't be run here, write "not run: <why>" and list it in the result's `risks`. **If a full copy doesn't install, stop with `needs_human`:** the rule of 3.1 then goes back to a person.
- [ ] **Step 5: `docs/large-files.md`.** Recount `config.py`, `config_edit.py` and `doctor.py`; drop `gates.py`'s row if it is under 1,000.
- [ ] **Step 6: Run** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_map.py --import-mode=prepend -q`, then the gate step. Expected: PASS.

---

### Task 17: Version, changelog and the last checks

**Depends on:** Task 16

**Files:**
- Modify: `pyproject.toml:7`, `agentflow/pack.py:27`, `CHANGELOG.md`, `agentflow/pack_fix.py` (only if the version moved on)
- Test: `agentflow/tests/test_packaging.py` (run, not changed)

- [ ] **Step 1: Pick the version.** The next minor past `main`: `3.118` while `main` is at `3.117` (`git show origin/main:pyproject.toml`). Set the same number in both files and in the `retired_in` of Task 7's entries. Leave the pack's `version:` alone.
- [ ] **Step 2: Changelog.** Under `## [Unreleased]`: *Added* `vuln.major_path`, `gates.<name>.needs`, `gate_sets.lockfiles`, the check of `pnpm-workspace.yaml`, the three `doctor` rows, `init`'s new proposals. *Changed* the path of a development, transitive major; the grouped upgrade tasks; the skip by `inputs`; the early CI fix. Then rename the heading to `## [3.118] - <today>` and add a fresh, empty `## [Unreleased]` above it.
- [ ] **Step 3: Run** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_pack_fix.py agentflow/tests/test_explain_golden.py --import-mode=prepend -q`. Expected: PASS.
- [ ] **Step 4:** `bin/agentflow validate` prints "0 warnings"; `bin/agentflow explain vuln` still works; `git diff --stat origin/main -- agentflow/tests/fixtures/explain` prints nothing; then the gate step.

## For a person, before the PR is marked ready

These need something no task has, so they are not tasks:

- **GitHub's job log during a run** (all-lanes spec, "Checks by hand"): while this PR's CI runs, ask REST for the log of a finished job. If GitHub gives none, the early fix falls back to waiting, and nothing breaks.
- **The Renovate trial** (vuln spec, success criterion 11).
- Any hand check that Tasks 13 and 16 recorded as "not run".

## Coverage

| Spec | Criteria → tasks |
|---|---|
| Vuln | 1, 2 → 2, 4 · 3 → 3, 4 · 4, 5 → 4 · 6 → 7 · 7, 9, 10 → 5, 6 · 8 → 6, 16 · 11 → a person · 12 → 17 |
| All lanes | 1 → 9 · 2 → 10 · 3 → 8 · 4 → 13 · 5, 6 → 12 · 7 → 11 · 8, 9 → 14, 15 · 10 → 17 |
