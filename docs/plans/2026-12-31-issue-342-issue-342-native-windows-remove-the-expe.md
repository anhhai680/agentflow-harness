# Native Windows is supported: remove the "experimental" label. Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** on native Windows, `agentflow doctor` prints its `platform` row as `ok`, "native Windows is supported", and the docs and specs say the same while still naming what is weaker there.

**Architecture:** one constant changes in `agentflow/platform_report.py`. `report()`, `rows()` and `doctor` stay as they are. The rest is text: the user docs (Task 2) and the older specs that state the replaced rule D8 (Task 3).

**Tech Stack:** Python 3.12 stdlib, pytest, Markdown.

**Spec:** `docs/specs/agentflow-issue-342.md`. §Design 1–5 and D34–D40 are the source of truth.

## Global Constraints

- The label row is exactly `("platform", "ok", "native Windows is supported", "")`.
- The nine guarantee rows (names, order, levels, details, fixes), `report()`, `rows()`, `WSL_FIX`, `WEAKER`, `INSTALL_SH`, `ROWS`, the `platform_degraded` event, `doctor`'s exit rule and `doctor`'s output on macOS and Linux do not change.
- A superseded decision keeps its text and gets a note after it. No `Status:` line changes, the one of `agentflow-issue-342.md` included.
- Only playbook §12 says that CI runs part of the test suite on Windows, and it gives no numbers (D38). No doc claims that a WSL dashboard opens from a Windows browser (D35).
- Never edit `.github/workflows/**` (D36: the comment at `ci.yml:67` stays), `CHANGELOG.md`, `docs/plans/**` other than this plan's checkboxes, the version, or `.agentflow/**`. Leave `SETUP.md:89` alone: that "experimental" is about Codex.
- Add no `# noqa`, `# type: ignore` or `# pragma: no cover`.
- No config key changes, so there is no Settings page work. No engine prompt changes, so `pack_fix.py` needs no `Retired` entry. No security-overlay path is touched.
- Line numbers are from `2e009c0d`. Find each place again by its text before editing.
- In a run, never commit: the runner does. Use one command per Bash call, without pipes.

## File Structure

No module is added. `agentflow/platform_report.py` keeps its job (the Windows rows `doctor` prints), its interface and its one importer, `doctor.py`. It loses one constant, `LABEL_FIX`, which nothing else uses. The only new file is `changelog.d/issue-342.md`.

| Task | Files |
|---|---|
| 1 | `platform_report.py`, two docstrings, two test files, the changelog file |
| 2 | `SETUP.md`, the playbook, `ARCHITECTURES.md`, the feature map |
| 3 | Five specs and one proposal |

## Review Focus

- `doctor` on Windows without Git for Windows' `sh`: `platform` stays `ok`, `gate shell` fails and the exit code is 1. Pinned in Task 1 by the CLI test.
- Every guarantee `unavailable`: the label row is still the same `ok` row, and the failures below it still show. Pinned in Task 1 by a new test.
- An `ok` row that still carries the old WSL advice as its fix. `render` hides the fix of an `ok` row, so only the full-tuple check catches it. Pinned in Task 1.
- A reader who follows a `doctor` fix to "playbook §12, Windows": the heading must stay `### Windows`. Checked in Task 2.
- A Windows user with runs in both WSL and native Windows who can't find one of them: playbook §12 and `SETUP.md` Q2a say that the two are separate. Checked in Task 2.

---

### Task 1: The `platform` row is `ok`

**Depends on:** none

**Files:**
- Create: `changelog.d/issue-342.md`
- Modify: `agentflow/platform_report.py` (`:18`, `:23`), `agentflow/platform_compat.py:7` and `agentflow/platform_windows.py:1` (docstrings only)
- Test: `agentflow/tests/test_platform_report.py` (`:63`, `:81`, `:210`), `agentflow/tests/test_windows_e2e.py:148`

**Interfaces:**
- Consumes: `platform_report.report(guarantees: Mapping[str, str], sh: str | None, refusal: str | None) -> list[Row]`, unchanged.
- Produces: `platform_report.LABEL: Row = ("platform", "ok", "native Windows is supported", "")`. `platform_report.LABEL_FIX` no longer exists.

**Failure modes, each with its test:**
- A failed check hidden by the new `ok` row: `test_label_row_does_not_hide_failures` and `test_cli_doctor_exits_1_and_names_git_for_windows`.
- A stale fix on an `ok` row: `test_label_first_then_nine_rows_in_order_each_detail_starting_with_its_level`.

- [x] **Step 1: Write the failing tests**

In `test_platform_report.py`, replace the `LABEL[:3]` assertion (`:81`):

```python
    assert LABEL == ("platform", "ok", "native Windows is supported", "")
```

After `test_unavailable_value_fails_the_row`, add:

```python
def test_label_row_does_not_hide_failures():
    got = report({n: "unavailable" for g in ROWS for n in g.c1}, None, REFUSAL)
    assert got[0] == ("platform", "ok", "native Windows is supported", "")
    assert [r[1] for r in got[1:]] == ["fail"] * 9
```

In `test_cli_doctor_exits_1_and_names_git_for_windows`, replace the last assertion (`:210`):

```python
    assert "ok platform native Windows is supported" in [" ".join(line.split()) for line in out.splitlines()]
    assert "experimental" not in out.lower()
```

In `test_windows_e2e.py`, replace the `got[0][:3]` assertion (`:148`):

```python
    assert got[0] == ("platform", "ok", "native Windows is supported", "")
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_platform_report.py agentflow/tests/test_windows_e2e.py --import-mode=prepend -q`
Expected: 3 failed, all in `test_platform_report.py`. `test_windows_e2e.py` is skipped off Windows, so CI's `windows` job is the only proof of its new line.

- [x] **Step 3: Change the row**

In `platform_report.py`, set `LABEL` to the tuple in Produces and delete `LABEL_FIX`. Change nothing else in the file.

- [x] **Step 4: Update the two docstrings**

- `platform_compat.py:7`: `(issue #237, experimental)` becomes `(issue #237)`.
- `platform_windows.py:1`: `(issue #237, W2; experimental, D8)` becomes `(issue #237, W2)`.

- [x] **Step 5: Add `changelog.d/issue-342.md`**

```markdown
### Changed

- `agentflow doctor` on native Windows shows the `platform` row as `ok`, "native Windows is supported", in place of the
  "experimental" warning. `SETUP.md` now offers native Windows first.
```

- [x] **Step 6: Run the checks**

Each must pass:

- the command of Step 2: no failures, with `test_windows_e2e.py` skipped off Windows
- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
- `uv run --no-project --python 3.12 python .github/scripts/policy_checks.py --base origin/main --worktree --changelog`: `ok: changelog file present` (the system `python3` may be too old for this script)
- `uvx ruff@0.17.4 check .`: `All checks passed!`
- `grep -rniE "experimental|LABEL_FIX" agentflow --include=*.py`: one line, the `not in` assertion in `test_platform_report.py`

---

### Task 2: The user docs call native Windows supported

**Depends on:** Task 1

**Parallel group:** A

**Files:**
- Modify: `SETUP.md` (`:78`, `:80`, `:253`), `docs/agentflow-playbook.md` (`:741`, `:860`, `:865`, `:878`), `ARCHITECTURES.md` (`:364`, `:370`), `docs/feature-map.md:11`
- Test: `agentflow/tests/test_feature_map.py`, `agentflow/tests/test_ghe_docs.py`, `agentflow/tests/test_gitlab_docs.py` (existing, not edited)

**Interfaces:**
- Consumes: the row text of Task 1, `native Windows is supported`, status `ok`.
- Produces: the heading `### Windows` in playbook §12, unchanged (`doctor`'s fixes point to it), and the feature id `setup`, unchanged.

This task has no code. The spec sets the `grep` of Step 1 as the check for the word (§Testing strategy), so it takes the place of a failing test.

- [ ] **Step 1: See the lines to change**

Run: `grep -niE "experimental|use wsl" SETUP.md docs/agentflow-playbook.md ARCHITECTURES.md docs/feature-map.md`
Expected: ten lines: `SETUP.md` `:78`, `:89` and `:253`, the playbook's `:741`, `:860`, `:865` and `:878`, `ARCHITECTURES.md` `:364` and `:370`, and `docs/feature-map.md:11`. All change but `SETUP.md:89`.

- [ ] **Step 2: Playbook §12, the opening of `### Windows` (`:860`)**

Replace the paragraph that starts with "**Use WSL.**" with these three:

```markdown
**Native Windows is supported**, with four guarantees weaker than on macOS and Linux (see "What is weaker" below). WSL works too: it is Linux, so every guarantee is `full` and the Linux path applies unchanged. Use it if you already work in it.

**WSL and native Windows keep separate runs and settings.** Each has its own home folder, so by default each has its own state dir and its own user config file. A run started in one doesn't show up in the other.

CI runs only part of agentflow's test suite on Windows.
```

- [ ] **Step 3: The other playbook lines**

- `:741`, the `doctor` row: ``"Windows support: experimental", always `warn` `` becomes ``"native Windows is supported", always `ok` ``. The rest of the cell stays.
- `:865`, "What is weaker": the quoted row `Windows support: experimental` becomes `native Windows is supported`. The four degraded guarantees, the `full` list and the `platform_degraded` sentence stay.
- `:878`, §13, becomes:

```markdown
Supported platforms: macOS, Linux, native Windows and Windows under WSL. Native Windows installs with `uv tool install` only, and four guarantees are weaker there (see "Windows" in section 12).
```

- [ ] **Step 4: `SETUP.md`**

Q2a keeps its heading and its condition. The question (`:78`) becomes:

```markdown
> This is native Windows. 1) Set up agentflow here, natively (recommended), or 2) use WSL, if you already work in it? The two keep separate runs and settings.
```

The paragraph after it (`:80`) gives the native path first, then the WSL one:

- It starts "If the user picks native Windows, the native path applies: install `uv`, …". From "the native path applies" to "with `gate shell` `ok`." the text is today's, word for word.
- It ends "If they pick WSL, tell them to open their WSL shell and start this guide there, and stop."

In Step 5 (`:253`), the quoted row `Windows support: experimental`, "a `warn`", becomes `native Windows is supported`, "an `ok`". The nine row names and the `gate shell` note stay.

- [ ] **Step 5: `ARCHITECTURES.md` and the feature map**

- `ARCHITECTURES.md:364`: `(native Windows, experimental)` becomes `(native Windows)`.
- `ARCHITECTURES.md:370`: ``a `platform` "experimental" row`` becomes ``a `platform` row``.
- `docs/feature-map.md:11`: the quoted row `Windows support: experimental` becomes `native Windows is supported`. The feature's id stays.

- [ ] **Step 6: Run the checks**

- the command of Step 1: only `SETUP.md:89`, the Codex line
- `grep -nE "^### Windows$|keep separate runs and settings|CI runs only part of agentflow" SETUP.md docs/agentflow-playbook.md`: the heading and both sentences in the playbook, and the "separate runs" sentence in `SETUP.md`
- `grep -nE "folder-relative files.: no|directory fsync.: a no-op|cancel identity.: .cancel|hangup.: no SIGHUP" docs/agentflow-playbook.md`: four lines, the weaker guarantees
- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_map.py agentflow/tests/test_ghe_docs.py agentflow/tests/test_gitlab_docs.py --import-mode=prepend -q`: all pass
- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`: all pass
- `uvx ruff@0.17.4 check .`: `All checks passed!`

---

### Task 3: The older specs name the decision that replaced D8

**Depends on:** Task 1

**Parallel group:** A

**Files:**
- Modify: `docs/specs/agentflow-issue-208.md`, `docs/specs/agentflow-issue-237.md`, `docs/specs/agentflow-issue-238.md`, `docs/specs/agentflow-gitlab.md`, `docs/specs/agentflow-issue-163.md`, `docs/proposals/agentflow-run-friction-proposal.md`
- Test: none (documents). The `grep` of Step 5 is the check, as in Task 2.

**Interfaces:**
- Consumes: the label row of Task 1.
- Produces: nothing another task uses.

Re-wrap an edited paragraph to the width its file uses. Below, "342" stands for `` `agentflow-issue-342.md` ``: write the file name out.

- [ ] **Step 1: `agentflow-issue-208.md`**

- The D8 row (`:480`): after "(idea q8, answer A)", add "**Superseded** by D34 of 342: on 2026-12-30 the maintainer decided that the label goes once #341 is merged."
- §7 (`:208`): after the sentence that ends "with each level.", add "D8 is superseded: the row now says "native Windows is supported" (D34 and D40 of 342)."
- "Ask first" (`:421`) and the deferred item (`:458`): `(D8)` becomes "(D8, superseded by D34 of 342)".

- [ ] **Step 2: `agentflow-issue-237.md`**

- `:439`: "and hold here unchanged." becomes "and hold here unchanged, except D8, which D34 of 342 supersedes."
- "Ask first" (`:388`): `(D8)` becomes "(D8, superseded: see Decisions)".

- [ ] **Step 3: `agentflow-issue-238.md`**

These describe the new row or the new docs:

| Place | New text |
|---|---|
| "In short", `:16` | The row is "native Windows is supported" (`ok`). The rest of the bullet stays |
| "In short", `:22` | "The playbook, `SETUP.md`, the feature map and spec 163 cover Windows: native Windows is supported, and WSL is for people who already work in it (D34 and D37 of 342)." |
| §2, `:101` | "Before the rows comes the label row (D34 and D40 of 342, which replace D8): name `platform`, status `ok`, detail `native Windows is supported`, and an empty fix." |
| §6, `:140` | "Native Windows is documented as supported, with its weaker guarantees named. WSL works too: it is Linux, so every guarantee is `full` there and the Linux path applies (D34 and D37 of 342)." The heading stays |
| §6, `:146` | "A new `### Windows` subsection: native Windows is supported, and WSL works too; native needs Git for Windows, …". The rest stays |
| §6, `:150` | "the supported platforms: macOS, Linux, native Windows and Windows under WSL; native Windows installs with `uv tool install` only, and four guarantees are weaker there." |
| §6, `:153` | "On native Windows the script asks whether to set up natively (first, recommended) or in WSL." This replaces the sentence that says WSL is recommended |
| §6, `:160` | "the parenthesis says the engine runs on macOS, Linux and Windows, not "macOS and Linux"." |
| C6, `:187`, and testing, `:254` | The tuple is `("platform", "ok", "native Windows is supported", "")` |
| Success criteria, `:285` | `platform` / "native Windows is supported" (`ok`) |
| Success criteria, `:294` | "(native Windows supported, WSL for people who already work in it)" |

These keep their text and get a note:

| Place | Note |
|---|---|
| "Ask first", `:275`, and the deferred item, `:304` | After the "D8" reference: "D8 is superseded by D34 of 342" |
| `:311` | "they hold here unchanged, except D8, which D34 of 342 supersedes." |
| D31, `:320`, after "(idea q5, answer A)" | "**Superseded in part** by D34 and D37 of 342: native Windows is supported and comes first, and WSL is for people who already work in it. The install path stays." |
| D33, `:322`, at the end | "**Replaced in part** by D40 of 342: the label row is `ok`. The rest stays." |

The changelog text that the spec quotes (`:166`) stays, because it was released.

- [ ] **Step 4: The other three files**

- `agentflow-gitlab.md`, `:61` and `:315`: "and native Windows as experimental" becomes "and native Windows with the weaker guarantees that playbook §12 lists". At `:315`, drop the "(playbook §12)" that follows, which would repeat it.
- `agentflow-issue-163.md:491`: the parenthesis becomes "(the engine's platforms are macOS, Linux and Windows)".
- `agentflow-run-friction-proposal.md:287`: "No change may break an existing pack, or make native Windows work less well than today."

- [ ] **Step 5: Run the checks**

- `grep -rni "experimental" docs/specs docs/proposals`: outside `agentflow-issue-342.md`, only these remain, each a quoted decision, a released text or the past:
  - 208: the W3 bullet (`:21`), §7, the success criterion (`:452`), the deferred item and D8
  - 237: the quoted changelog text (`:250`), "ask first" and the two deferred items (`:415`, `:417`)
  - 238: the quoted changelog text, "ask first", the deferred item and D31
- `grep -rn "agentflow-issue-342.md" docs/specs/agentflow-issue-208.md docs/specs/agentflow-issue-237.md docs/specs/agentflow-issue-238.md`: a match for every note above
- `git diff -U0 -- docs/specs docs/proposals`: no `Status:` line in it
- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`: all pass

---

## After the last task

The final review runs the spec's whole `grep` once, with every task in place:

`grep -rni "experimental" SETUP.md ARCHITECTURES.md docs agentflow .github --exclude-dir=plans`

It must find only `SETUP.md:89`, `ci.yml:67`, the lines Task 3 Step 5 lists, `agentflow-issue-342.md` and the `not in` assertion. CI's `windows` job proves the edit to `test_windows_e2e.py`, and CI's `test` job runs the full suite.

**For a person, before merging:** the pull request says `Closes #342`, so file one issue for part 2 (the full suite on Windows, with the `ci.yml` comment) and one for part 3 (the WSL dashboard) first (D35).
