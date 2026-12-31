# Spec: Native Windows is supported: remove the "experimental" label — V1

Status: proposed

**Depends on:** none

Module `issue-342`, from GitHub issue #342. The issue has three parts, and this module builds **part 1 only**: removing
the label (D35). Part 2 (the full test suite on Windows) and part 3 (the WSL dashboard check) are deferred. Issue #341,
which the issue says must come first, is merged (`4ccd11f2`).

This is a change to what `docs/specs/agentflow-issue-238.md` (W3) shipped. That spec and
`docs/specs/agentflow-issue-208.md` stay the source of truth for the guarantees. A human answered the six idea questions,
each as recommended; they are D34–D39. Line numbers are from `edfb8d8d`.

In short:

- On native Windows, the `platform` row of `agentflow doctor` changes from a warning, "Windows support: experimental", to
  `ok`, "native Windows is supported". The nine guarantee rows below it do not change.
- `SETUP.md` offers native Windows first, and WSL to people who already work in it. The other docs stop calling native
  Windows experimental and stop telling Windows users to switch to WSL.
- The docs still name the four guarantees that are weaker on native Windows. They newly say that WSL and native Windows
  keep separate runs and settings, and that CI runs only part of the test suite on Windows.
- Nothing changes on macOS or Linux, and no guarantee gets stronger or weaker.

## Objective

Most developers who use agentflow on Windows work natively, without WSL. `doctor` and the docs still tell them that this
is second best. Decision D8 of the #208 spec keeps the label until the full suite passes on `windows-latest`. The
maintainer replaced that rule on 2026-12-30: the label goes once #341 is merged.

**Who benefits:** a developer who installs or runs agentflow on native Windows.

**What "done" means:** `doctor` and the docs call native Windows supported, still say plainly what is weaker there, and
the specs record who changed the rule and when.

## Current behaviour

- `agentflow/platform_report.py:23` defines `LABEL`, a `warn` row whose fix (`LABEL_FIX`, `:18`) points to WSL.
  `report()` puts it before the nine guarantee rows. `doctor` and `init` both print the rows through `run_checks`.
- `SETUP.md:78` recommends WSL. Playbook §12 "Windows" starts with "Use WSL" (`docs/agentflow-playbook.md:860`).
- No doc says that WSL and native Windows keep separate runs and settings. They do by default: the state dir and the user
  config file are under the home folder (`pack.user_state_root`, `layers.user_config_path`), and WSL has its own.

## Assumptions

1. No one parses `doctor`'s text: it has no JSON form (238, C6), so changing a row's status and text breaks no contract.
2. The four `degraded` rows stay warnings, so `doctor` on native Windows still ends with warnings. Closing those gaps is
   out of scope.

## Design

### 1. The `platform` row (D40)

In `agentflow/platform_report.py`:

```python
LABEL: Row = ("platform", "ok", "native Windows is supported", "")
```

- `LABEL_FIX` is deleted, because an `ok` row has no fix. Nothing else uses it.
- `LABEL` keeps its name and place: still the first of the ten rows, and still absent off Windows.
- `WSL_FIX`, `WEAKER`, `INSTALL_SH`, `ROWS`, `report()` and `rows()` do not change. The fix of a degraded row still says
  "nothing to do: WSL gives this guarantee in full". That is a fact about the guarantee, not advice to switch.
- The row does not depend on the others. With no Git for Windows `sh`, `platform` is `ok`, `gate shell` is `fail`, and
  `doctor` exits 1, as today.
- The summary line counts one warning fewer and one `ok` more. The exit code does not change, because a warning never
  affected it.

Two module docstrings drop the word and keep the rest: `platform_compat.py:7` ("issue #237, experimental") and
`platform_windows.py:1` ("issue #237, W2; experimental, D8").

### 2. User docs

The meaning below is fixed. The plan may adjust the wording.

| Place | Change |
|---|---|
| Playbook §12, `doctor` row (`:741`) | The `platform` row is "native Windows is supported", always `ok`. The rest of the cell stays |
| Playbook §12 "Windows", first paragraph (`:860`) | Replaced by the text below |
| Playbook §12 "Windows", "What is weaker" (`:865`) | The `platform` row is `native Windows is supported`. The four degraded guarantees, the `full` list and the `platform_degraded` sentence stay |
| Playbook §13 (`:878`) | Supported platforms: macOS, Linux, native Windows and Windows under WSL. Native Windows installs with `uv tool install` only, and four guarantees are weaker there (see "Windows" in section 12) |
| `SETUP.md` Q2a (`:77`–`:80`) | See below (D37) |
| `SETUP.md` Step 5 (`:253`) | The `platform` row is `native Windows is supported`, an `ok`. The nine row names and the `gate shell` note stay |
| `ARCHITECTURES.md` (`:364`, `:370`) | `platform_windows` is "(native Windows)". The `platform_report.py` row says "a `platform` row", without "experimental" |
| `docs/feature-map.md` (`:11`) | The `platform` row is `native Windows is supported`. The feature's id stays |

**Playbook §12, the new opening.** The heading stays `### Windows`, because `doctor`'s fixes point to it.

> **Native Windows is supported**, with four guarantees weaker than on macOS and Linux (see "What is weaker" below). WSL
> works too: it is Linux, so every guarantee is `full` and the Linux path applies unchanged. Use it if you already work
> in it.
>
> **WSL and native Windows keep separate runs and settings.** Each has its own home folder, so by default each has its
> own state dir and its own user config file. A run started in one doesn't show up in the other.
>
> CI runs only part of agentflow's test suite on Windows.

The last sentence is D38. It has no numbers, because they would go out of date, and part 2 removes it. The playbook says
nothing yet about opening a WSL dashboard from a Windows browser: part 3 has to test that first (D35).

**`SETUP.md` Q2a, the new question.** It keeps its heading and is still asked only on native Windows:

> This is native Windows. 1) Set up agentflow here, natively (recommended), or 2) use WSL, if you already work in it? The
> two keep separate runs and settings.

The paragraph after it gives the native path first, with the same instructions as today, and then the WSL one: open the
WSL shell, start this guide there, and stop.

### 3. Specs and proposals (D39)

These edits correct what each document says about today. They do not rewrite its history: a superseded decision keeps its
text and gets a note after it.

| File | Change |
|---|---|
| `agentflow-issue-208.md` | The D8 row (`:480`) gets: "**Superseded** by D34 of `agentflow-issue-342.md`: on 2026-12-30 the maintainer decided that the label goes once #341 is merged." §7 (`:208`), the "ask first" item (`:421`) and the deferred item (`:458`) each get a short note that D8 is superseded |
| `agentflow-issue-238.md` | The spec describes the new row: "In short" (`:16`, `:22`), §2 (`:101`), §6 (`:140`–`:161`), C6 (`:187`), testing (`:254`) and success criteria (`:285`, `:294`). The "ask first" item (`:275`), the deferred item (`:304`), the line that says D1–D17 hold unchanged (`:311`), D31 and D33 get a note that names the decision that replaces them. The changelog text it quotes (`:166`) stays, because it was released |
| `agentflow-issue-237.md` | One pointer at "D1–D17 … hold here unchanged" (`:439`): D8 is superseded, see `agentflow-issue-342.md`. The "ask first" item (`:388`) refers to it |
| `agentflow-gitlab.md` (`:61`, `:315`) | Native Windows is supported, with the weaker guarantees that playbook §12 lists |
| `agentflow-issue-163.md` (`:491`) | The parenthesis lists macOS, Linux and Windows, without "native Windows is experimental" |
| `docs/proposals/agentflow-run-friction-proposal.md` (`:287`) | The sentence drops "which is experimental" |

No `Status:` line changes.

### 4. What keeps the word

- `CHANGELOG.md`: released entries stay as they are.
- `docs/plans/`: completed plans are records.
- `SETUP.md:89`: that "experimental" is about Codex.
- `.github/workflows/ci.yml:67`: a comment, left for a person (D36).
- The #208, #237 and #238 specs, where they quote a superseded decision or describe the past.

### 5. Changelog

`changelog.d/issue-342.md`, one bullet under `### Changed`: `agentflow doctor` on native Windows shows the `platform` row
as `ok`, "native Windows is supported", in place of the "experimental" warning; `SETUP.md` now offers native Windows
first.

No engine prompt changes, so `pack_fix.py` needs no `Retired` entry.

## Settings page

No config key is added, renamed or removed, so the page does not change.

## Contracts

- **Changed:** C6 of the #238 spec, in one value: the first row that `report()` returns on Windows is
  `("platform", "ok", "native Windows is supported", "")`.
- **Removed:** `platform_report.LABEL_FIX`, which C6 does not list as a public name.
- **Kept:** the ten rows and their order, the nine guarantee rows byte for byte, `rows()` returning `[]` off Windows,
  `platform_run.guarantees()`, the `platform_degraded` event, and `doctor`'s exit rule.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_platform_report.py agentflow/tests/test_feature_map.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
python3 .github/scripts/policy_checks.py --base origin/main --worktree --changelog
uvx ruff@0.17.4 check .
grep -rni "experimental" SETUP.md ARCHITECTURES.md docs agentflow .github --exclude-dir=plans   # only what §Design 4 lists, this spec and the tests' "not in" check
```

The full suite runs in CI only.

## Project structure

- New: `changelog.d/issue-342.md`.
- Edited, code: `agentflow/platform_report.py`; docstrings only in `agentflow/platform_compat.py` and
  `agentflow/platform_windows.py`.
- Edited, tests: `agentflow/tests/test_platform_report.py`, `agentflow/tests/test_windows_e2e.py`.
- Edited, docs: `SETUP.md`, `docs/agentflow-playbook.md`, `ARCHITECTURES.md`, `docs/feature-map.md`, and the six files of
  §Design 3.

No file on CLAUDE.md's security overlay list changes.

## Testing strategy

- `test_platform_report.py:81`: the label row equals the whole new tuple, its empty fix included. The existing check
  that every `ok` row has an empty fix (`:87`) then covers it too.
- `test_platform_report.py:210`: `doctor`'s output contains "native Windows is supported" and, in any letter case, no
  "experimental". This test has no `sh`, so it also proves that the row stays `ok` while `gate shell` fails and `doctor`
  exits 1.
- `test_windows_e2e.py:148`: the first row equals the new tuple. It runs only on Windows, so CI's `windows` job is its
  only proof.
- Unchanged and still passing: the tests of the nine rows, their order and their levels, and
  `test_doctor_has_no_platform_rows_off_windows`, which covers macOS and Linux.
- Docs have no test for the word. The `grep` in §Commands is the check, in review.

## Boundaries

- **Always:** keep the four weaker guarantees named in playbook §12; keep a superseded decision's text and add the note
  after it; read the current line numbers before editing.
- **Ask first:** changing a guarantee's level, reason or fix; changing any other `doctor` row; claiming in a doc that
  something works on Windows that no test or person has checked.
- **Never:** edit `.github/workflows/**` (D36), a released `CHANGELOG.md` entry, a completed plan or the version; change
  `doctor`'s output on macOS or Linux; make the dashboard listen on anything but `127.0.0.1`, or weaken its token and
  `Host` checks; add a `# noqa`, `# type: ignore` or `# pragma: no cover`.

## Success criteria

- [ ] On native Windows, `agentflow doctor` prints `platform` as `ok`, "native Windows is supported", with no fix and no
      "experimental" text.
- [ ] The nine guarantee rows, `doctor`'s exit rule, and its output on macOS and Linux do not change.
- [ ] No user-facing doc calls native Windows experimental or tells Windows users to switch to WSL.
- [ ] `SETUP.md` Q2a offers native Windows first, marked recommended, and WSL to people who already work in it.
- [ ] Playbook §12 names the four weaker guarantees, says that WSL and native Windows keep separate runs and settings, and
      says that CI runs only part of the test suite on Windows.
- [ ] D8 in the #208 spec is marked as superseded with the 2026-12-30 date, the #238 spec describes the new row, and the
      other files of §Design 3 are corrected.
- [ ] The `grep` in §Commands finds only what §Design 4 lists, this spec and the tests.
- [ ] `changelog.d/issue-342.md` exists; the version, `CHANGELOG.md` and `ci.yml` are not edited.
- [ ] The test files of §Commands pass, CI's `windows` job passes, and `uvx ruff@0.17.4 check .` prints
      `All checks passed!`.

## Before merging (a person)

The pull request says `Closes #342`, so merging it closes the issue while parts 2 and 3 are still open. File one issue
for each part first (D35).

## Out of scope (deferred)

- **Part 2, the full suite on `windows-latest`:** run it once, list the failures by cause, fix or skip each one with a
  reason, and run it in CI in parallel parts, with the dashboard tests. It changes CI, so it needs a person or an
  interactive session. It also removes the D38 sentence.
- **The word in the `ci.yml` comment** (`:67`): a one-line edit for a person, at the latest in part 2 (D36).
- **Part 3, the WSL dashboard:** open it from a Windows browser in NAT and mirrored mode, with `127.0.0.1` and
  `localhost`, then write the result in playbook §12. It needs a Windows machine.
- From the issue: closing the four weaker guarantees, what `agentflow init` detects or asks, a Windows installer, and a
  Windows Credential Manager source for tokens.

## Decisions

The numbers go on from the Windows specs: D1–D17 are in `agentflow-issue-208.md`, D18–D26 in `agentflow-issue-237.md` and
D27–D33 in `agentflow-issue-238.md`. They hold unless a row below replaces them.

| # | Decision |
|---|---|
| D34 | The label goes now, before the full suite has run on Windows. **Supersedes D8.** The maintainer decided it on 2026-12-30 (issue #342), and a human confirmed it on 2026-12-31 in this run's questions. (idea q1, answer A) |
| D35 | This module builds part 1 only. Parts 2 and 3 are deferred, and the maintainer files an issue for each before merging. (idea q2, answer A) |
| D36 | The run does not touch `ci.yml`. The comment there is a person's edit, although part 1 of the issue lists it. (idea q3, answer A) |
| D37 | `SETUP.md` still asks "native Windows or WSL", with native first and recommended, and one line on separate runs and settings. With D34, **supersedes D31**'s recommendation of WSL. D31's install path stays. (idea q4, answer A) |
| D38 | Playbook §12, and no other user doc, says in one plain sentence that CI runs only part of the test suite on Windows. (idea q5, answer A) |
| D39 | The GitLab and #163 specs and the run-friction proposal are corrected too, and the #237 spec gets a pointer. Completed plans and released changelog entries stay. (idea q6, answer A) |
| D40 | The row is `ok`, "native Windows is supported", with an empty fix, and `LABEL_FIX` is deleted. **Replaces D33**'s "the label row is `warn`"; the rest of D33 stays. From the issue and C6's rule that an `ok` row has no fix. |

## Open Questions

None. The six idea questions are answered (D34–D39), and D40 follows from the issue.

## Next step

A human approves this spec (edit `Status: proposed` to `approved`), then `writing-plans` writes the plan in
`docs/plans/`. No security-overlay path is touched, so the plan needs no `security-and-hardening` pass.
