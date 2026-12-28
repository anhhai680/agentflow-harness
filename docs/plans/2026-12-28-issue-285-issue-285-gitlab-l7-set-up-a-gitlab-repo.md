# GitLab L7: set up a GitLab repository Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `agentflow init` in a GitLab repository proposes gates from `.gitlab-ci.yml` and writes a pack that `validate` passes with 0 warnings; `doctor` compares the gates with the GitLab jobs; playbook §21 explains the setup.

**Architecture:** One new module, `detect_gitlab.py`, turns `.gitlab-ci.yml` into gates and notes behind a single function, `job_gates`. `detect._ci_gates` calls it first when a keyword-only `gitlab` flag is set, and `init` and `doctor_ci` set that flag from the resolved forge. `validate` stops reporting a lane that only the engine's own default steps name.

**Tech Stack:** Python 3.12 stdlib and `pyyaml>=6`; pytest; Markdown docs.

**Spec:** [`docs/specs/agentflow-issue-285.md`](../specs/agentflow-issue-285.md). "P1" to "P7" are its contracts, "§1" to "§10" its design sections, "D…" its decisions. "Playbook §21" is always written with the word playbook. Read the sections a task names.

## Global Constraints

- The runner commits. An implementer never commits, pushes or moves `HEAD`; each task's last step only names the message.
- Dependencies stay stdlib + `pyyaml>=6`. No `# noqa`, `# type: ignore` or `# pragma: no cover`.
- No project string in an engine file. Examples use `contoso`, `fabrikam` and `gitlab.contoso.com`.
- Never edit `.agentflow/**`, `.claude/**`, `agentflow/tests/fixtures/explain/**` or `agentflow/tests/fixtures/invariants/**`.
- No config key is added, renamed or removed (§9), so nothing changes on the Settings page.
- `detect.py` has 990 lines and may not pass 1,000. `detect_gitlab.py` aims for 300. `test_init.py` and `test_detect.py` get no new case.
- `.gitlab-ci.yml` is untrusted. It is read from the base branch through git, with the safe loader; no `include:` is opened, printed or fetched; nothing in the repository is run; what can't be read becomes a note, never an exception.
- For GitHub, GitHub Enterprise and Azure Repos, the pack and the printed text stay byte-identical.
- `init` makes no request to GitLab for detection. No test reaches a real host: patch `integrations_run._origin_url`, or set `GIT_ALLOW_PROTOCOL=file` with a token variable that is not set.
- A GitLab gap found while writing the docs gets its own issue. Describe what the code does and report the gap in the result; don't fix it here.
- Stop and ask before: a new config key, reading a second file, a request to GitLab from `init`, a change to `validate` beyond D29.
- "Run tests" below is short for `uv run --no-project --with pyyaml --with pytest pytest <files> --import-mode=prepend -q`. Run only the named files, never the full suite.
- Every task ends with these two, both clean:
  - `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
  - `uvx ruff@0.17.4 check .` → `All checks passed!`

## Review Focus

1. **A job that replaces a file variable.** The file has `DB: $CI_HOST` and the job has `DB: local`: the job's plain value is used and its commands are kept. The other way round, the file's plain value must not leak into the gate. (Task 3)
2. **Setup under `default:`.** `image`, `services` and `before_script` there give the same notes as at the top level, and a job's own `before_script: []` switches the inherited one off. (Task 3)
3. **A job named `audit` that only runs tests, and two jobs with the same command.** The first becomes gate `audit_2`, not the vuln probe; the second pair gives one gate. (Task 2)
4. **Job names that aren't plain words:** a number, a non-ASCII name, a name with `#`, a quote or a line break. Detection doesn't crash, and the pack still loads. (Tasks 2, 5)
5. **A file where every job is skipped, beside a workflow file.** The workflow's gates are proposed, and the notes still say why the GitLab jobs were left out. (Task 3)

## File Structure

New module. Its interface is one function and one constant, so its rules can change without touching a caller, and it is tested through `detect.detect`.

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/detect_gitlab.py` | Everything agentflow knows about `.gitlab-ci.yml`: the loader, the limits, which jobs and commands are read, gate names, the notes | `FILE = ".gitlab-ci.yml"`, `job_gates(src, notes, gates) -> None` (P1). It adds to `gates` and `notes`, reads only `FILE` and never raises for what the file holds. It imports `detect`, `layers` and `yaml` | `detect._ci_gates`, inside the function |

Changed modules:

| File | Change |
|---|---|
| `detect.py` | the `gitlab` keyword on `detect`, `ci_steps` and `_ci_gates`; no audit gate on GitLab (P2) |
| `init.py`, `vuln_setup.py` | host first, the two pack blocks, no vuln output (P3, P4) |
| `doctor_ci.py` | passes the flag (P5) |
| `config_validate_steps.py`, `config_validate_rules.py` | P7 and its helper |
| `connect_gitlab.py` | one section number (P6) |

Tests: `test_detect_gitlab.py`, `test_init_gitlab.py`, `test_gitlab_docs.py` and `fixtures/repos/gitlab/` are new.

Build order: 1 and 2 together; then 3, 4 and 5 together; then 6, 7, 8.

---

### Task 1: `validate` accepts inherited steps of a left-out lane (P7, D29)

**Depends on:** none
**Parallel group:** A

**Files:**
- Modify: `agentflow/config_validate_rules.py`, `agentflow/config_validate_steps.py:233-235`
- Test: `agentflow/tests/test_config_validate.py`

**Interfaces:**
- Consumes: `layers.origin_of(origins, dotted)`, `layers.base_layers(None)[0].data["lanes"]`, `Config.layer_origins`, `Step.path` (such as `phases.verify.steps[1]`).
- Produces, in `config_validate_rules.py`: `_engine_lanes() -> frozenset[str]` (cached: the engine defaults are parsed once) and `_inherited_lane(cfg: Config, path: str, lane: str) -> bool`.

- [x] **Step 1: Write the failing tests.** Add a helper `sparse(tmp_path, **extra) -> Path` that writes `.agentflow/config.yaml` with `version: 2`, `engine: ">=3,<4"`, `starter: python-uv`, `gates_confirmed: true` and `extra`, and `lane_errors(path) -> list[str]`, the paths of the errors whose message ends with "is not in `lanes`".

```python
def test_inherited_steps_may_name_a_lane_the_pack_leaves_out(tmp_path):
    assert lane_errors(sparse(tmp_path, lanes=["feature", "bug"])) == []

def test_a_packs_own_steps_are_still_checked(tmp_path):
    # `setup_step()`: the engine's `verify/setup` gate step, with `lanes: [feature, vuln]`
    found = lane_errors(sparse(tmp_path, lanes=["feature", "bug"], phases={"verify": {"steps": [setup_step()]}}))
    assert found == ["phases.verify.steps[0].lanes"]

def test_an_inherited_lane_the_engine_does_not_name_is_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(config_validate_rules, "_engine_lanes", lambda: frozenset({"feature", "bug"}))
    assert lane_errors(sparse(tmp_path, lanes=["feature", "bug"]))

def test_a_step_outside_the_phases_is_still_checked(tmp_path):
    # `record_step()`: the engine's own, with `lanes: [vuln]` added
    assert lane_errors(sparse(tmp_path, lanes=["feature", "bug"], record_step=record_step())) == ["record_step.lanes"]
```

  Both step helpers deep-copy from `layers.base_layers(None)[0].data`. Copy only the first verify step: the second refers to `@skills.map.verify`, which this small pack doesn't resolve. Parametrize the first test over a plain repository and one whose user file connects GitLab and whose `_origin_url` is patched to `https://gitlab.com/contoso/web.git`.

- [x] **Step 2: Run them.** Run tests: `agentflow/tests/test_config_validate.py`. Expected: the first test FAILS with 16 lane errors, and the third because `_engine_lanes` doesn't exist. The second fails too, because it also gets the inherited steps' errors; so does the fourth.
- [x] **Step 3: Implement.** `_inherited_lane` is true only when `path` starts with `phases.<phase>.steps`, the origin of that key is `"engine"` and `lane in _engine_lanes()`. The check becomes `if lane not in self.cfg.lanes and not _inherited_lane(self.cfg, step.path, lane)`, with its text unchanged. Use module functions, not a new mixin method: `test_no_method_was_dropped` pins the methods. `config_validate_rules.py` now imports `layers`, so correct its docstring.
- [x] **Step 4: Run them again.** Same file, plus `agentflow/tests/test_plug_and_play.py -k starter`. Expected: PASS.
- [x] **Step 5: Gate and lint** (Global Constraints). Commit message: `Accept a left-out lane in the engine's own default steps`

---

### Task 2: Read plain GitLab jobs into gates (P1, P2, §1, §2)

**Depends on:** none
**Parallel group:** A

**Files:**
- Create: `agentflow/detect_gitlab.py`, `agentflow/tests/test_detect_gitlab.py`
- Modify: `agentflow/detect.py` (`_ci_gates` :733, `ci_steps` :746, `detect` :923)

**Interfaces:**
- Consumes, from `detect.py`: `_Source.read`, `_Gates.add(name, run, cwd, step, job)`, `_step_gate(label, step, env, shell, working_dir)`, `_slug`, `_Skip`, `UNPARSABLE`, `AUDIT`, `_GATE_WORDS`, `MAX_JOBS`, `MAX_STEPS`; from `layers.py`: `_merged_entries(node)`, `MAX_EXPANDED_NODES`.
- Produces:
  - `detect_gitlab.FILE`, `detect_gitlab.job_gates(src: detect._Source, notes: list[str], gates: detect._Gates) -> None`
  - `detect.detect(repo, starter=None, *, gitlab: bool = False) -> Detected`
  - `detect.ci_steps(repo, *, gitlab: bool = False)`, returning what it returns today

- [x] **Step 1: Write the failing tests.** Import `make`, `ci`, `gate_runs` and `notes_text` from `test_detect` (list the fixture in `__all__`, as `test_vuln_init.py` does). Helper:

```python
def read(make, text: str, files: dict[str, str] | None = None) -> Detected:
    return detect.detect(make({".gitlab-ci.yml": textwrap.dedent(text), **(files or {})}), gitlab=True)
```

  Gates and names:

```python
def test_a_job_with_one_check_names_its_gate(make):
    found = read(make, "unit-tests:\n  script:\n    - npm ci\n    - npm test\n")
    assert gate_runs(found) == {"unit_tests": "npm test"}
    assert found.gate_source == "ci" and found.ci_test_jobs == ("unit-tests",)

def test_a_job_with_several_checks_adds_the_word(make):
    assert gate_runs(read(make, "ci:\n  script: [npm run lint, [npm test, npm run build]]\n")) == {
        "ci_lint": "npm run lint", "ci_test": "npm test"}

@pytest.mark.parametrize("job, name", [('"測試"', "npm_test"), ("audit", "audit_2"), ("42", "42")])
def test_odd_job_names(make, job, name):
    found = read(make, f"{job}:\n  script: npm test\n")
    assert gate_runs(found) == {name: "npm test"} and found.probe is None

def test_the_same_command_in_two_jobs_is_one_gate(make):
    assert gate_runs(read(make, "a:\n  script: npm test\nb:\n  script: npm test\n")) == {"a": "npm test"}

def test_ci_steps_have_no_name_and_no_folder(make):
    repo = make({".gitlab-ci.yml": "ci:\n  script: [npm ci, npm test, npm run build]\n"})
    assert detect.ci_steps(repo, gitlab=True)[0] == [("", "npm test", ""), ("", "npm run build", "")]
```

  Also: a multi-line item is one gate; global keywords (every name in §2) give no job; hidden jobs give no gate and one note that lists them; `include:` gives one note that holds no path or URL from the file.

  Sources:

```python
def test_gitlab_jobs_come_before_the_workflow(make):
    text, flow = "t:\n  script: npm test\n", ci("- run: pytest -q")
    assert gate_runs(read(make, text, flow)) == {"t": "npm test"}
    assert "npm test" not in gate_runs(detect.detect(make({".gitlab-ci.yml": text, **flow}))).values()

def test_without_the_flag_the_reader_is_not_imported(make, monkeypatch):
    monkeypatch.delitem(sys.modules, "agentflow.detect_gitlab", raising=False)
    detect.detect(make({".gitlab-ci.yml": "t:\n  script: npm test\n"}))
    assert "agentflow.detect_gitlab" not in sys.modules

def test_only_the_one_file_is_read(make, monkeypatch):
    # record every `_Source.read` path; `include: {local: ci/more.yml}` with that file in the repository
    assert ".gitlab-ci.yml" in reads and "ci/more.yml" not in reads
```

  Audit: `audit: {script: [pip-audit]}`, and the same scanner in a workflow file beside a `.gitlab-ci.yml` with no gate, each give no `audit` in `gates`, `probe is None`, and exactly one note with "audit", which says the vuln lane isn't available on GitLab. No note contains `gates.audit`.

  What can't be read: one test, parametrized over a module-level dict `BAD: dict[str, str]` (case name to file text), which Task 5 uses too. Each value gives no GitLab gate (`gate_source != "ci"`) and exactly one note starting `.gitlab-ci.yml: skipped, `:

| Case | Text |
|---|---|
| broken YAML | `a: [` |
| second document | `spec: {}` + `---` + a job |
| not a map | `- a` |
| unknown tag | `a: !vault x` |
| Python tag | `a: !!python/object/apply:os.system [x]` |
| deep nesting | 5,000 × `[` in a key's value |
| merge-key bomb | twelve maps, each `<<: [*previous, *previous, *previous]` |
| merge of a reference | `a: {<<: !reference [.b]}` |
| alias bomb in `script:` | nine lists of nine aliases each |
| a list that holds itself | `script: &a [*a]` |
| too many jobs | `MAX_JOBS + 1` jobs |
| too many commands | one job with `MAX_STEPS + 1` commands |

  The two "too many" cases start with a good job, so the test proves D28: no gate at all. Every case must finish in seconds. A job whose `script:` holds a `!reference`, a number or a map gives `.gitlab-ci.yml/<job>: skipped, `, and the other jobs still give gates. A job with no `script:` is skipped in the same way.

- [x] **Step 2: Run them.** Run tests: `agentflow/tests/test_detect_gitlab.py`. Expected: FAIL, `detect() got an unexpected keyword argument 'gitlab'`.
- [x] **Step 3: Implement `detect_gitlab.py`.** Private helpers are free; these points are not:
  - The loader is a subclass of `yaml.SafeLoader`. `!reference` constructs an inert marker object that is no str, list or dict. `construct_document` raises `yaml.constructor.ConstructorError` when `layers._merged_entries(node) > layers.MAX_EXPANDED_NODES`, before anything is built. Never register the constructor on `yaml.SafeLoader` itself. (Tried on PyYAML 6.0.3: every bomb above ends this way or in `RecursionError`, all in `UNPARSABLE`.)
  - Flatten each `script:` with an explicit stack and one node count for the whole file, so nesting can't recurse. Hidden jobs aren't walked. Count jobs and nodes over all jobs before the first `gates.add`.
  - Each command goes through `_step_gate(label, {"run": command}, env, "bash", None)`, with `env` empty until Task 3. A `_Skip` there becomes `.gitlab-ci.yml/<job>/<n>: skipped, <reason>` (n from 1), as for a workflow step.
  - Collect all of a job's results first, then name them (P1) and call `gates.add`. Audit scanners and commands that are no check don't count towards "several".
  - `str(key)` is the job's name.
- [x] **Step 4: Change `detect.py`** as P2 says: the lazy import and early return in `_ci_gates`, the flag through `ci_steps` and `detect`, and one constant note instead of `_audit_notes` when `gitlab` is set. Check `wc -l agentflow/detect.py` ≤ 1000; if it is more, move `_docs` and `_spec_file` to a new module in this task.
- [x] **Step 5: Run them again.** Run tests: `agentflow/tests/test_detect_gitlab.py agentflow/tests/test_detect.py`. Expected: PASS.
- [x] **Step 6: Security check** with the `security-and-hardening` skill: only `FILE` is read, nothing is run, every loop over file content has a limit, and no text from `include:` reaches a note.
- [x] **Step 7: Gate and lint.** Commit message: `Read gates from .gitlab-ci.yml when the repository is on GitLab`

---

### Task 3: Which jobs and commands count (§3, §4)

**Depends on:** Task 2
**Parallel group:** B

**Files:**
- Modify: `agentflow/detect_gitlab.py`
- Test: `agentflow/tests/test_detect_gitlab.py`

**Interfaces:**
- Consumes: Task 2's `job_gates` and loader; `detect._env_of({"env": <plain values>}, "variables")`, `detect._segments(line)`, `detect._OPENERS`, `detect._without_installs(command)`.
- Produces: no new public name. The notes below.

Grouped notes, one line each. They name only jobs that were read, at most 10, then `and N more`. `<jobs>` is that list:

| Kind | Text after `.gitlab-ci.yml: ` |
|---|---|
| image | ``these jobs run in an `image:`, so its tools must be installed on this machine: <jobs>`` |
| the file's `services:` | ``the file starts `services:`, which a gate does not; check that these jobs work without them: <jobs>`` |
| rules | ``these jobs have `rules:`, `only:` or `except:`; check them before `gates_confirmed: true`: <jobs>`` |
| extends | ``what these jobs inherit with `extends:` is not read: <jobs>`` |
| before_script | ``what `before_script:` does besides installing is not part of the gates: <jobs>`` |
| parallel | ``GitLab reports each copy of a numbered `parallel:` job by its own name; add the names to `verify.ci_checks` after you see them on a merge request: test 1/5 to test 5/5`` |
| variables | ``these variables hold a `$` and are left out of the gates: <names>`` |

- [x] **Step 1: Write the failing tests.** One parametrized test per half of the §3 table. Each case adds its lines to `t: {script: [npm test]}`, beside a second job `ok: {script: [ruff check .]}` that must always stay a gate.

  Skipped, with a note that starts `.gitlab-ci.yml/t: skipped, ` and no gate `t`:
  - `services: [postgres]`
  - `when:` with `manual`, `delayed`, `on_failure`, `never`, an unknown word and a `!reference`
  - `allow_failure:` with `true`, `{exit_codes: 3}` and a `!reference`
  - `environment: production`
  - `trigger: other/project`
  - `extends: .base` with no `script:`
  - `parallel:` with `{matrix: [{A: [x]}]}`, `true`, `0`, `201` and a `!reference`
  - `variables:` with a `!reference` as the whole value, a `!reference` as one value, a list, and a name that is no shell variable (`{"A B": x}`)

  Read, gate `t` present:
  - a plain job, `when: on_success`, `when: always`, `allow_failure: false`: no note about `t`
  - `image: node:22` on the job, at the top level, and under `default:`: the image note
  - `services:` at the top level and under `default:`: the services note
  - `rules: [{when: manual}]`, `only: [main]`, `except: [tags]`, `rules: !reference [.r, rules]`: the rules note
  - `extends: .base` with a `script:`: the extends note
  - `parallel: 5`: the parallel note with `t 1/5 to t 5/5`, and `ci_test_jobs == ()` when it is the only job

  Commands:

```python
@pytest.mark.parametrize("first", ["cd web", "pushd web", "export A=1", "source .env", ". .env", "unset A", "alias t=x",
                                   "set -e", "eval x", "A=1", "true && cd web", "test -d web || cd web",
                                   "if [ -d web ]; then cd web; fi", "echo hi\ncd web"])
def test_a_job_that_changes_its_shell_is_skipped(make, first):
    found = read(make, yaml.safe_dump({"t": {"script": [first, "npm test"]}, "ok": {"script": ["ruff check ."]}}))
    assert gate_runs(found) == {"ok": "ruff check ."}
    assert notes_text(found).count(".gitlab-ci.yml/t: skipped, ") == 1

@pytest.mark.parametrize("script", [["npm ci", "cd web && npm test"], ["(cd web && npm test)", "echo done"],
                                    ["A=1 npm test", "echo done"]])
def test_a_job_that_keeps_its_shell_is_read(make, script):
    assert "t" in read(make, yaml.safe_dump({"t": {"script": script}})).gates

@pytest.mark.parametrize("used", ["$CI_COMMIT_SHA", "${CI_COMMIT_SHA}", "$GITLAB_USER_ID", "$[[ inputs.x ]]"])
def test_a_command_with_a_ci_value_is_skipped_alone(make, used):
    found = read(make, yaml.safe_dump({"t": {"script": [f"npm test {used}", "npm run lint"]}}))
    assert gate_runs(found) == {"t": "npm run lint"} and ".gitlab-ci.yml/t/1: skipped, " in notes_text(found)
```

  Variables:

```python
def test_variables_become_the_gates_environment(make):
    run = read(make, "variables: {A: 1, B: {value: two, description: d}}\nt:\n  variables: {A: x y}\n  script: npm test\n").gates["t"]["run"]
    assert "export A='x y'" in shlex.split(run)[-1] and "export B=two" in shlex.split(run)[-1]

@pytest.mark.parametrize("top, own, kept", [("$CI_HOST", "local", True), ("local", "$CI_HOST", False)])
def test_a_job_variable_replaces_the_files(make, top, own, kept):
    found = read(make, yaml.safe_dump({"variables": {"DB": top}, "t": {"variables": {"DB": own}, "script": ["npm test $DB"]}}))
    assert ("t" in found.gates) is kept
    if kept:
        assert "export DB=local" in found.gates["t"]["run"]
```

  Also: a command that doesn't use the left-out variable stays a gate; `variables:` with nothing after it is empty; a file-level value `_env_of` refuses gives one `.gitlab-ci.yml: skipped, ` note and no gate.

  The rest: `before_script: [npm ci]` gives no note, `before_script: [npm ci, ./prepare.sh]` gives one, on the job, at the top level and under `default:`; a job's `before_script: []` removes the inherited one's note; `after_script:` gives nothing; `eslint --fix` is skipped; twelve jobs with `rules:` give one line that ends in `and 2 more`; a `.gitlab-ci.yml` with only skipped jobs beside a workflow gives the workflow's gates and keeps the skip notes.

- [x] **Step 2: Run them.** Run tests: `agentflow/tests/test_detect_gitlab.py`. Expected: the new cases FAIL, Task 2's pass.
- [x] **Step 3: Implement.** Points the tests don't fix:
  - Order for one job: the skip reasons of the §3 table, then `variables:`, then the shell-state rule, then the commands. A job gets one skip note.
  - "The file's" `image`, `services`, `before_script` means the top level or `default:`. A `default:` that is no map counts as absent.
  - A `variables:` entry that is a map counts as its `value`; a map with no `value` is empty. A value with `$` anywhere is left out, and the name is removed from what the job inherits. A command uses it when it holds `$NAME` or `${NAME`.
  - Shell state: for every script item but the last, split each line with `_segments` and at `||`, strip `_OPENERS`, and look at the first word. A segment made only of `NAME=value` words counts too.
  - `before_script:` never counts towards `MAX_STEPS`: a long one shared by an alias would refuse a good file. Its walk stops at the first item that does more than install, and at `MAX_STEPS` nodes, which also counts as "more".
- [x] **Step 4: Run them again.** Run tests: `agentflow/tests/test_detect_gitlab.py agentflow/tests/test_detect.py`. Expected: PASS.
- [x] **Step 5: Security check** with the `security-and-hardening` skill: a variable's value reaches the pack only through `_env_of` and `shlex.quote` (in `_command`); every pattern run on file text is linear.
- [x] **Step 6: Gate and lint.** Commit message: `Skip GitLab jobs and commands that can't run as a gate`

---

### Task 4: `doctor` compares the gates with the GitLab jobs (P5, §6)

**Depends on:** Task 2
**Parallel group:** B

**Files:**
- Modify: `agentflow/doctor_ci.py:174` (`checks`)
- Test: `agentflow/tests/test_doctor_ci.py`

**Interfaces:**
- Consumes: `detect.ci_steps(repo, *, gitlab=False)` (Task 2), `integrations.GITLAB_KINDS`, `cfg.hosts.forge`.
- Produces: nothing new; `checks(cfg, repo)` keeps its signature.

- [x] **Step 1: Write the failing tests.** `_cfg` gains `forge: str = "github"` and sets `hosts=SimpleNamespace(forge=forge)`.

```python
GL = {".gitlab-ci.yml": "web:\n  script: [npm run lint, npm test]\n"}

@pytest.mark.parametrize("forge", ["gitlab", "gitlab_enterprise"])
def test_a_gitlab_command_with_no_gate_warns(tmp_path, forge):
    repo = _repo(tmp_path, GL)
    assert [(r.status, r.detail) for r in _ci(_cfg(forge=forge), repo)] == [
        ("warn", "CI runs these with no gate here: `npm run lint`, `npm test`")]
    assert _ci(_cfg({"l": _gate("npm run lint"), "t": _gate("npm test")}, forge=forge), repo) == []

@pytest.mark.parametrize("forge", ["github", "github_enterprise", "azure_repos"])
def test_another_forge_does_not_read_the_gitlab_file(tmp_path, forge):
    assert _ci(_cfg(forge=forge), _repo(tmp_path, GL)) == []
```

- [x] **Step 2: Run them.** Run tests: `agentflow/tests/test_doctor_ci.py`. Expected: the `gitlab` cases FAIL with an empty list.
- [x] **Step 3: Implement** the one argument in `checks`. The tool-version row keeps reading workflow files only.
- [x] **Step 4: Run them again**, with `agentflow/tests/test_doctor.py`. Expected: PASS. If a test there builds a config without `hosts`, give that config one; don't make the code tolerate it.
- [x] **Step 5: Gate and lint.** Commit message: `Compare the gates with the GitLab jobs in doctor`

---

### Task 5: What `init` writes for GitLab (P3, P4, §5)

**Depends on:** Task 2
**Parallel group:** B

**Files:**
- Modify: `agentflow/init.py` (`pack_data` :187, `render_pack` :230, `init` :767-812), `agentflow/vuln_setup.py:54` (`init_note`)
- Create: `agentflow/tests/test_init_gitlab.py`

**Interfaces:**
- Consumes: `detect.detect(repo, starter, *, gitlab=False)` (Task 2), `_origin_hosts(repo) -> Hosts`, `integrations.GITLAB_KINDS`.
- Produces: `pack_data(…, azure_repos=False, gitlab=False, alert_sync=False)` and `render_pack(…)` with the same keyword.

- [x] **Step 1: Write the failing tests.** Import `fakebin, pack_file, run_init, set_ci, toy_repo, written` from `test_init`. A fixture `on_gitlab(monkeypatch)` returns `use(kind)`. It writes the user file (that kind enabled, one connection with `path: contoso` and `token: env:MY_GL`, plus `hostname: gitlab.contoso.com` for `gitlab_enterprise`), leaves `MY_GL` unset and patches `integrations_run._origin_url` to `https://gitlab.com/contoso/web.git` or `https://gitlab.contoso.com/contoso/web.git`. `set_gitlab(repo, text)` commits `.gitlab-ci.yml` and pushes.

```python
BLOCKS = """# this engine keeps a GitLab claim on a branch, and `agentflow validate` asks for this line (playbook section 21)
backlog:
  claim_ref: branch

# the vuln lane is not available on GitLab
lanes: [feature, bug]
"""

@pytest.mark.parametrize("kind", integrations.GITLAB_KINDS)
def test_the_pack_has_the_two_gitlab_blocks(toy_repo, on_gitlab, kind):
    on_gitlab(kind)
    set_gitlab(toy_repo, "unit:\n  script: pytest -q\n")
    code, out = run_init(toy_repo)
    assert code == 0, out
    assert BLOCKS in pack_file(toy_repo).read_text(encoding="utf-8")
    assert list(written(toy_repo)["gates"]) == ["unit"]
```

  More tests in the same style:
  - **No vuln output:** a job that runs `pip-audit`, a lockfile in the repository, and each starter (`layers.starter_names()`): the pack has no `vuln`, no `gates.audit` and no `gate_sets.lockfiles`; the output has no `vuln.sync`; with the scanner it has the one audit note. `vuln_setup.init_note(kind, {}, {}, [])` is None for both kinds.
  - **Host first:** record the calls of `init._origin_hosts` and `detect.detect`; the first comes first, and `detect` gets `gitlab=True`.
  - **The working tree is ignored:** an uncommitted `.gitlab-ci.yml` with another command changes nothing in the pack.
  - **Names that aren't plain words:** jobs `42`, `"a # b"`, `'q"uote'` and `"line\nbreak"`, each with its own test command: exit 0, `load_config` accepts the pack, and no line of the pack outside a comment holds a job name.
  - **Exit 0 on what can't be read:** parametrized over `test_detect_gitlab.BAD` and one file with an `include:`, a hidden job and a `!reference`: exit 0 and a `.gitlab-ci.yml` note in the output.
  - **Other hosts are unchanged:** for GitHub, GitHub Enterprise and Azure Repos (connections and origins as in `test_vuln_init.py` and `test_plug_and_play.py`), run `init` once and remove what it wrote (this settles first-run messages). Run it again and keep the output and the pack. Remove them, commit a `.gitlab-ci.yml` and run it a third time. The second and third runs' output and pack are equal, byte for byte.
  - `pack_data(d, base=b)` has neither `lanes` nor `backlog`.

- [x] **Step 2: Run them.** Run tests: `agentflow/tests/test_init_gitlab.py`. Expected: FAIL; the first on the missing blocks. The "other hosts" tests pass already: they guard today's output.
- [x] **Step 3: Implement.**
  - `hosts = _origin_hosts(repo)` moves above `detect.detect`. One local, `gitlab = hosts.forge in integrations.GITLAB_KINDS`, goes to `detect`, `pack_data` and both `render_pack` calls.
  - `render_pack` writes the `backlog` comment by host. `lanes` is dumped in flow style, as in `BLOCKS`. No text from the repository goes into either block.
  - `pack_data` leaves out `vuln` and the lockfile gates when `gitlab` is set, whatever `d` and `base` hold (D25).
- [x] **Step 4: Run them again.** Run tests: `agentflow/tests/test_init_gitlab.py agentflow/tests/test_init.py agentflow/tests/test_vuln_init.py`. Expected: PASS, with no change to the last two files.
- [x] **Step 5: Security check** with the `security-and-hardening` skill: job names and commands reach the pack only through `_checked`, `_dump` and `_ci_check_name`, and the terminal only through `_show`. `gates_confirmed: false` is still written.
- [x] **Step 6: Gate and lint.** Commit message: `Write the GitLab claim and lane settings in init`

---

### Task 6: A GitLab repository end to end (§10)

**Depends on:** Task 1, Task 3, Task 4, Task 5

**Files:**
- Create: `agentflow/tests/fixtures/repos/gitlab/` with `.gitlab-ci.yml`, `ci/included.yml`, `pyproject.toml`, `greet.py`, `test_greet.py`, `README.md`
- Test: `agentflow/tests/test_plug_and_play.py`, `agentflow/tests/test_init_gitlab.py`

**Interfaces:**
- Consumes: everything above; from `test_plug_and_play.py`: `toy`, `agentflow`, `verify_commands`, `add_bug_lane_rule`, `confirm_gates`, `git_status`, `INIT_WRITES`, `_shown`.
- Produces: the toy repository `gitlab`.

- [x] **Step 1: Write the toy repository.** Copy the three Python files from `fixtures/repos/python`. The CI file leaves a trace for each thing that must not happen:

```yaml
include:
  - local: ci/included.yml

default:
  before_script:
    - touch ran-before

unit:
  script:
    - touch ran-job
    - python3 -m unittest -q
```

  `ci/included.yml`: a job `included` with the script `touch ran-included` and `python3 -m unittest -q included`.

- [x] **Step 2: Write the tests.** `test_init_to_dry_run_on_gitlab` in `test_plug_and_play.py`, modelled on `test_init_azure_origin_proposes_claim_ref_branch`. It sets `GIT_ALLOW_PROTOCOL=file`, connects `gitlab` with `path: contoso` and an unset token variable, and points `origin` at `https://gitlab.com/contoso/web.git`. Then it asserts, in order:
  1. `init` exits 0 and `verify_commands(repo) == ["python3 -m unittest -q"]`; the pack text doesn't hold `included`.
  2. `doctor` prints a `gitlab token` row. Its exit code is 1, because the token isn't set, so don't assert 0. It prints no `ci checks` row.
  3. The sentinel: `list(repo.rglob("ran-*")) == []`.
  4. After `add_bug_lane_rule` and `confirm_gates`, `validate` exits 0 with "(0 warnings)".
  5. After `backlog add greet --title Greet --status ready`, `explain feature --module greet` and `run feature --module greet --dry-run` exit 0, and the dry run holds the gate's command.
  6. `git_status(repo) == INIT_WRITES`, and `ran-*` is still absent.

  In `test_init_gitlab.py`:

```python
@pytest.mark.parametrize("kind", integrations.GITLAB_KINDS)
@pytest.mark.parametrize("starter", layers.starter_names())
def test_every_starter_validates_clean_on_gitlab(toy_repo, on_gitlab, kind, starter):
    on_gitlab(kind)
    set_gitlab(toy_repo, "unit:\n  script: pytest -q\n")
    code, out = run_init(toy_repo, starter=starter)
    assert code == 0, out
    add_bug_lane_rule(toy_repo, out)
    confirm_gates(toy_repo)
    assert [i for i in config_validate.validate(load_config(pack_file(toy_repo)), toy_repo) if i.level in ("error", "warning")] == []
```

  And one more: a numbered job, `t: {parallel: 3, script: [pytest -q]}`, as the only job. The pack holds no `ci_checks`, and the output holds `t 1/3 to t 3/3`.

- [x] **Step 3: Run them.** Run tests: `agentflow/tests/test_plug_and_play.py agentflow/tests/test_init_gitlab.py`. Expected: PASS, since the code exists. A failure is a defect of Tasks 1 to 5: fix it there, with a unit test for it. To prove the sentinel can fail, run `touch ran-job` in the toy inside the test once, see the assertion fail, and undo that.
- [x] **Step 4: Gate and lint.** Commit message: `Test a GitLab repository from init to a dry run`

---

### Task 7: Playbook §21 "GitLab" (§7, P6)

**Depends on:** Task 6

**Files:**
- Modify: `docs/agentflow-playbook.md`, `docs/feature-map.md:265`, `agentflow/connect_gitlab.py:36`, `agentflow/tests/test_connect_gitlab.py:518`, `agentflow/tests/test_ghe_docs.py`
- Create: `agentflow/tests/test_gitlab_docs.py`

**Interfaces:**
- Consumes: the notes and blocks of Tasks 2, 3 and 5; the rows of `doctor_gitlab.py`; `integrations.PARKED_LINE`, `integrations.NO_GITLAB_CONNECTION_LINE`.
- Produces: the heading `## 21. GitLab`, which Task 8's docs link to.

- [ ] **Step 1: Write the failing tests.**
  - `test_connect_gitlab.py:518`: the expected text ends in `(playbook §21).`
  - `test_ghe_docs.py`: `_chapter()` ends at `"\n## 21. GitLab"`. The "last chapter" test now checks that §19, §20 and §21 are in order.
  - `test_gitlab_docs.py`, modelled on `test_ghe_docs.py`:

```python
PARTS = ["### Connect with the form", "### 1. Turning it on", "### 2. The token",
         "### 3. Connections and where the token is kept", "### 4. Git over HTTPS", "### 5. Private certificates",
         "### 6. The pack", "### 7. Issues, claims and findings", "### 8. CI, manual jobs and merging",
         "### 9. Troubleshooting with `doctor`", "### 10. Limits"]
```

    - the parts are in this order, and §21 is the last chapter;
    - every name that matches `"(gitlab [a-z ]+)"` in the source of `doctor_gitlab.py` has a row ``| `<name>` |`` in part 9, and the match finds at least the nine known rows: `gitlab connection`, `token`, `token valid`, `scopes`, `project`, `version`, `git auth`, `merge settings`, `ci config`;
    - the chapter holds both kinds' `PARKED_LINE` and `NO_GITLAB_CONNECTION_LINE`, `claim_ref: branch`, `lanes: [feature, bug]`, `ci_manual_job`, `SSL_CERT_FILE` and `not tried on a real GitLab`;
    - it holds no `glpat-`, no `http.sslVerify` and no `GIT_SSL_NO_VERIFY`, and no command in it takes a token as an argument;
    - each of the four `gitlab*` keys has its §14 line, which points to section 21; "Storing a GitLab token by hand" is in §21 and not in §14;
    - no line of the playbook, `docs/feature-map.md`, `README.md`, `SETUP.md` or `agentflow/*.py` sends a reader to §14 for the GitLab setup. Check it as: no line holds both `GitLab` and `playbook §14`, and `GitLab (section 14)` is nowhere. `docs/feature-map.md:265` fails this today, so fix that one pointer in this task.
- [ ] **Step 2: Run them.** Run tests: `agentflow/tests/test_gitlab_docs.py agentflow/tests/test_ghe_docs.py agentflow/tests/test_connect_gitlab.py`. Expected: FAIL on the missing chapter and the old number.
- [ ] **Step 3: Write the docs.** Use the table in §7 for what each part holds, with the shape and tone of §19 and §20.
  - Move the by-hand token text (§14, lines 1023–1028) and the setup text of "GitLab runs: the pack lines" (§12, lines 793–799) into §21. Leave a pointer.
  - Part 2 recommends a group or project token. Part 3 says to connect first and run `init` second, because an unknown self-managed host is treated as GitHub (§1). Part 6 lists what is read, noted and skipped, in the words of the notes.
  - §12: "GitLab (section 14)" becomes section 21. Add an entry for a parked GitLab repository, a refused token and a stopped `ci_manual_job` where one is missing.
  - §13 step 2 names `.gitlab-ci.yml` beside the workflow files. §14: `lanes` and `backlog.claim_ref` say what `init` writes on GitLab, and the four `gitlab*` lines agree with `config_keys.py`.
  - Check each statement about behaviour against the code (`doctor_gitlab.py`, `gitlab_auth.py`, `git_auth.py`, `gitlab_checks.py`, `forge_gitlab.py`). Part 10 comes from "Out of scope" in `docs/specs/agentflow-gitlab.md`.
  - `connect_gitlab.py:36`: `§14` becomes `§21`.
- [ ] **Step 4: Run them again**, with `agentflow/tests/test_feature_map.py`. Expected: PASS.
- [ ] **Step 5: Gate and lint.** Commit message: `Add the GitLab chapter to the playbook`

---

### Task 8: The other docs and the version (§8)

**Depends on:** Task 7

**Files:**
- Modify: `README.md`, `SETUP.md`, `ARCHITECTURES.md`, `CLAUDE.md`, `docs/feature-map.md`, `CHANGELOG.md`, `pyproject.toml:7`, `agentflow/pack.py:27`
- Test: `agentflow/tests/test_gitlab_docs.py`

**Interfaces:**
- Consumes: playbook §21 (Task 7).
- Produces: version `3.123`.

- [ ] **Step 1: Write the failing tests** in `test_gitlab_docs.py`: `README.md` and `SETUP.md` each name GitLab and playbook §21, §19 and §20; `SETUP.md` names `.gitlab-ci.yml`; `ARCHITECTURES.md`, `CLAUDE.md` and the `setup` and `gitlab` entries of `docs/feature-map.md` each name `detect_gitlab.py`.
- [ ] **Step 2: Run them.** Run tests: `agentflow/tests/test_gitlab_docs.py`. Expected: the new cases FAIL.
- [ ] **Step 3: Write the docs.**
  - `README.md` "Requirements": `gh` signed in for a GitHub repository, a connection for a GitLab one, and one sentence that points to playbook §19 and §20 for the other hosts.
  - `SETUP.md`: the same in the prerequisites table and wherever it asks for the `gh` login (lines 26, 41, 80, 123, 154, 305); line 59 looks for `.gitlab-ci.yml` too. On GitLab, connect comes before `init`.
  - `ARCHITECTURES.md`: `detect_gitlab.py` in the Setup row (line 384); one sentence each in the setup and safety sections on what the reader refuses: no `include:`, no unknown tag, a limit on aliases and merge keys.
  - `CLAUDE.md`: "§21 GitLab" in the playbook list, and `detect_gitlab.py` beside `detect.py` in the "Setup commands" sentence.
  - `docs/feature-map.md`: what `init` and `doctor` do on GitLab, in both entries. No id changes.
- [ ] **Step 4: Bump the version.** `3.123` in `pyproject.toml` and `agentflow/pack.py`. If `main` already has 3.123, use the next free minor. `CHANGELOG.md`: a fresh empty `## [Unreleased]`, then `## [3.123] - 2026-12-28` with:
  - `Added`: `agentflow init` on a GitLab repository reads gates from `.gitlab-ci.yml` and writes the claim and lane settings GitLab needs; `doctor` compares the gates with the GitLab jobs; playbook §21 is the GitLab guide. Not yet tried against a real GitLab.
  - `Changed`: `validate` no longer reports "lane … is not in `lanes`" for the engine's own default steps when a pack leaves out one of the engine's lanes. A pack's own steps are still checked.
- [ ] **Step 5: Run the slice's tests.** Expected: PASS.
  - Run tests: `agentflow/tests/test_gitlab_docs.py agentflow/tests/test_ghe_docs.py agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py`
  - Run tests: `agentflow/tests/test_detect_gitlab.py agentflow/tests/test_init_gitlab.py agentflow/tests/test_doctor_ci.py agentflow/tests/test_config_validate.py agentflow/tests/test_connect_gitlab.py`
- [ ] **Step 6: Final checks.**
  - `bin/agentflow validate` → 0 warnings, unless a warning was there before this branch.
  - `git diff --stat origin/main -- agentflow/tests/fixtures/explain agentflow/tests/fixtures/invariants .agentflow .claude` → prints nothing.
  - `wc -l agentflow/detect.py agentflow/detect_gitlab.py` → at most 1000, and about 300.
- [ ] **Step 7: Gate and lint.** Commit message: `Document GitLab setup and release 3.123`

---

## For the review

- **Security:** Tasks 2, 3 and 5 read untrusted repository text. Review them with the `security-and-hardening` skill and the `security-auditor` agent. The pack's overlay starts because `detect.py` and `init.py` are on its list; `detect_gitlab.py` isn't, and only a person can add it (spec, "For a person to do").
- **Not run:** the spec's "Checks by hand" need a real GitLab project. Say so in the pull request.
- **CI only:** the full suite.
