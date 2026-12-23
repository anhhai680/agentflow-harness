# Spec: `lanes.py` moves the step's brief and read-only session methods into a `StepBrief` mixin — V1

Status: proposed

**Depends on:** issue-256, issue-257

Module `issue-259`, from GitHub issue #259 (candidate 4 of 7 of an architecture review of `agentflow/lanes.py`, issues
#256–#262). It is a **pure move**: no behaviour, brief text, pin field, read-only role, event, command, flag or config
key changes. The human's answer to the one idea question (q1) is settled and recorded as D1. D2–D9 are derived from the
issue, the specs of #256–#258 and the code at `068ccff4`, where #256, #257, #258 and #262 have merged. Line numbers are
from that commit; the issue's own are older.

In short:

- Today 13 methods of `Executor` and three functions in `agentflow/lanes.py` (1,515 lines) decide what a session was
  told (its brief, and the pin that records it) and whether it may edit files (its read-only setting).
- After this change they live in a new module, `agentflow/brief_lane.py`: the methods in a mixin, `StepBrief`, and the
  three functions beside it. `Executor` inherits the methods, so every caller and every test patch works as before.
- In a trial move in a scratch copy, `lanes.py` fell to 1,290 lines and `brief_lane.py` came to 266. These are
  estimates, not targets (D6).

## Objective

**Who benefits:** contributors (and the agents of later runs) who change or review what a session is told and which
files it may edit. That code sits in one file of its own, so a security review can read it whole.

**What "done" means:** the 13 methods and three functions are defined once, in `brief_lane.py`, word for word; the
existing tests pass with one constant read from its new module; the golden `explain` files and the invariants baseline
are byte-identical.

## Assumptions

1. #260 or #261 may merge first, so the build reads the line numbers again before it edits. Neither moves a method that
   this spec names.
2. No pack, prompt or skill names a moved method: a pack is config only (CLAUDE.md, "What this repository is").

## Design

### 1. New module `agentflow/brief_lane.py`

A short module docstring says what the mixin does: it decides whether a fresh session runs read-only and which brief it
gets, pins that brief, and checks the pin before every call. The brief's text comes from `prompt_build.py` and
`brief.py`.

**Constants**, moved word for word with their comments, because only the moved code uses them (D3): `BRIEF_FLAGS`,
`BRIEF_LEAD`, `BRIEF_CARRIED`, `PIN_FIELDS`, `PIN_OPTIONAL`, `PIN_SHA`.

**Functions**, module-level as today: `_pin`, `_pin_ok`, `_same_flags` (`:104`–`:125`).

**`class StepBrief`**, with these methods in today's order. Names, signatures, docstrings, comments and bodies are
today's:

| Group | Methods | Today in `lanes.py` |
|---|---|---|
| Read-only setting | `_decide_read_only`, `_set_read_only_note`, `_load_read_only`, `_guard_read_only`, `_self_contained`, `_read_only_edits_left` | `:1270`–`:1333` |
| Run brief | `_decide_brief`, `_build_brief`, `_write_brief`, `_load_pin`, `_ensure_brief`, `_replace_brief`, `_fresh_session` | `:1337`–`:1458` |

**Annotations.** The class declares what it relies on, as `StepPrompts` does (`prompt_lane.py:42`). They are annotations
only and get no value, so they never shadow the real attribute:

| Annotation | Provided by |
|---|---|
| `cfg: Config`, `run: Run`, `dry_run: bool`, `briefs: bool`, `worktree: Path` | `Executor` |
| `_brief_texts: dict[str, tuple[str, dict]]` | `Executor.__init__`, which still creates it |
| `_cap_stop: Callable[..., None]` | `Executor` |
| `_values: Callable[[StepRun], dict[str, str]]`, `_prompt: Callable[[StepRun], str]`, `_fix_lead: Callable[..., str]` | `prompt_lane.StepPrompts` |

**Imports** are at the top of the file and hold only what the moved code uses. At run time that is `re`, `subprocess`,
`Path`, `brief` (as `brief_mod`), `prompt_build`, `safeio`, `agents.read_only_allow`, `conditions.fmt`,
`gates.results_table`, `guards.changed_paths` and `step_state.Turn`. Names used only in annotations (`Callable`,
`Config`, `Run`, `StepRun`) sit under `TYPE_CHECKING`. The module never imports `lanes`, not even there.

`StepBrief` and `StepPrompts` call each other's methods through the executor. Neither module imports the other.

### 2. `agentflow/lanes.py`

- Delete the 13 methods, the three functions, the six constants, and the section comments that would head nothing
  (`the run brief`, twice, and `read-only roles`). Import `StepBrief` and add it at the end of `Executor`'s base list,
  after `StepPrompts`. No other base defines any of the 13 names, so the position changes nothing.
- Remove the imports the move leaves unused. In the trial move they were `brief as brief_mod`, `safeio`,
  `read_only_allow` and `results_table`; `ruff` names them.
- **These stay:** `_uncommitted_forbidden`, `_rollover`, `_fresh_refine`, `_cap_stop`, `_fail` and its constant
  `READ_ONLY_REVERT`, `_seconds`, and the two attributes `__init__` sets (`briefs`, `_brief_texts`).

No other engine module changes. The annotations in `prompt_lane.py:48`–`:51` are still right, and so are the comments in
`step_state.py`, `prompt_build.py` and `retro.py` that name a moved method, with or without `Executor.`.

### 3. Tests

- **Two reads of one constant change, plus their import:** `test_agent_step.py:504` and `:2440` read
  `brief_lane.BRIEF_CARRIED` instead of `lanes.BRIEF_CARRIED`, and line 20 also imports `brief_lane`. No alias stays in
  `lanes.py` (D4). `READ_ONLY_NOTE` needs no change: it has been in `prompt_build.py` since #257, and tests read it
  there.
- **Patches do not change.** The two patches of moved names are on an executor (`_write_brief`, `:2457`) and on
  `lanes.Executor` (`_ensure_brief`, `:2888`). Both work on an inherited method.
- **No new tests** (D7). These existing tests in `test_agent_step.py` already pin the behaviour that matters most:

| Behaviour | Test |
|---|---|
| A malformed pin is never trusted (ten forged pins) | `:2306` |
| A pin bound to another session is replaced | `:2285` |
| A brief that can't be rebuilt to its pin starts a fresh session | `:2225` |
| A session without a brief never gains one | `:2128` |
| A replaced brief keeps the answers and the gate output | `:2423`, `:2444` |
| A resumed review stays read-only | `:2531` |
| The read-only guard stays on after a rollover and after a restart | `:2565`, `:2592` |
| A wrap-up turn whose brief can't be given is a cap stop | `:2880` |

### 4. Docs, version and changelog

- `docs/large-files.md`: the `lanes.py` row shows the new `wc -l` count and moves to its place in the order (largest
  first, with the `#` column renumbered). The header sentence records the recount after issue 259. The row stays,
  because the file is still over 1,000 lines.
- `ARCHITECTURES.md` §5 module map: a row under **Agent step**, directly after `prompt_lane.py`: `brief_lane.py` —
  "`StepBrief`, the `Executor` mixin that decides a fresh session's read-only setting and run brief, pins the brief,
  checks the pin before every call, and starts a fresh session when the pinned brief can't be given again." The
  "Executor mixins" box of the diagram gains `brief_lane`.
- `CHANGELOG.md`: one `Changed` line: "`lanes.py`'s brief and read-only session methods moved into the `StepBrief` mixin
  (`brief_lane.py`) (no behaviour change)." Then the version bump per CLAUDE.md: `3.101` → `3.102` in `pyproject.toml`
  and `pack.ENGINE_VERSION`, or past `main` if it moved on.
- Unchanged: `docs/feature-map.md`, playbook §14 (no config key), `pack_fix.py` (no text in `agentflow/prompts/`
  changes), and CLAUDE.md's list of security paths (D1).

## Contracts

- **Provided:** `agentflow.brief_lane.StepBrief`, for `Executor` only, and `BRIEF_CARRIED`, which tests read.
- **Needed:** `prompt_build` (`build_brief`, `template`, `READ_ONLY_NOTE`, `DEFAULT_TEMPLATE`, `BRIEF_DIR`,
  `BRIEF_REASON_MAX`) from #257, `step_state` (`StepRun`, `Turn`) from #256, and the attributes in the table of
  §Design 1. All are unchanged.
- There is no route, message or stored model. The events `brief_replaced` and `read_only_skipped`, and the pin's fields,
  keep their shape and text.

## Security

This code decides what an agent is told and whether it may edit files. The review uses `security-and-hardening`, and the
`security-auditor` agent reads all of `brief_lane.py`, not only the version line of `pack.py` that triggers the overlay.
The properties that must survive the move:

- A pin with a missing, extra or wrongly typed field, or bound to another session, is refused, never repaired.
- Before every call of a session with a pin, the text must match the pinned digest, a rebuilt text must also have the
  pinned flags, and the pinned path must be this run's own brief file. The file is then written afresh through `safeio`,
  so a symlink at its path is replaced, never followed.
- A resumed session keeps the read-only setting its own row recorded, whatever the config says now.
- The tree guard stays on for the whole step once one of its sessions ran read-only (`read_only_seen`).
- A restart is refused while a read-only session's edits are still in the tree. If the start tree can't be read, every
  named path counts.

A reviewer can check that the text only moved with
`git diff main... --color-moved=dimmed-zebra -- agentflow/lanes.py agentflow/brief_lane.py`.

## Commands

The commands in this block do not depend on each other, so they can run at the same time. The first two split
`test_agent_step.py` between them and together run all of it.

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_agent_step.py --import-mode=prepend -q -k "brief or read_only or pin or self_contained or fresh or wrap_up"
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_agent_step.py --import-mode=prepend -q -k "not (brief or read_only or pin or self_contained or fresh or wrap_up)"
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_refine.py agentflow/tests/test_cross_review_lane.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_lane.py --import-mode=prepend -q -k "brief or read_only or fresh"
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uv run --no-project --with pyyaml python -c "import agentflow.brief_lane"
uvx ruff@0.17.4 check .
wc -l agentflow/lanes.py agentflow/brief_lane.py
```

## Project structure

- New: `agentflow/brief_lane.py`.
- Edited, code: `agentflow/lanes.py`, `agentflow/pack.py` (the version only).
- Edited, tests: `agentflow/tests/test_agent_step.py` (one import line, two reads).
- Edited, docs and version: `docs/large-files.md`, `ARCHITECTURES.md`, `CHANGELOG.md`, `pyproject.toml`.

## Testing strategy

- The existing whole-step tests check that behaviour did not change: they run steps with the fake agent and read the
  command line, the brief file and the events.
- The `import` command checks that the module loads on its own, with no cycle through `lanes`.
- Locally: the commands above. The full suite runs in CI only.

## Boundaries

- **Always:** move code, docstrings, comments and text word for word; read the current line numbers before editing.
- **Ask first:** moving any code that §Design 1 does not name; changing a check, its order or its reason text.
- **Never:** change `brief.py` or `guards.py`; edit `.agentflow/**`; import `lanes` from `brief_lane.py`; keep an alias
  of a moved name in `lanes.py`; give an annotation of the mixin a value; add a `# noqa`, `# type: ignore` or
  `# pragma: no cover`; edit the `explain` goldens or the invariants baseline.

## Success criteria

- [ ] `agentflow/brief_lane.py` defines `StepBrief` with the 13 methods, the three functions and the six constants, does
      not import `lanes`, has no `# type: ignore`, and is under 1,000 lines.
- [ ] `agentflow/lanes.py` defines none of them, `Executor` has `StepBrief` as a base, and the file is shorter than
      before.
- [ ] The moved code differs from today's in nothing but its place.
- [ ] Of the existing tests, only the import and the two `BRIEF_CARRIED` reads in `test_agent_step.py` changed.
- [ ] The commands of §Commands pass; `agentflow/tests/fixtures/explain/*.txt` and
      `agentflow/tests/fixtures/invariants/baseline.json` are unchanged.
- [ ] `docs/large-files.md` shows the real `lanes.py` count; `ARCHITECTURES.md` §5 names `brief_lane.py`;
      `docs/feature-map.md` is unchanged.
- [ ] The version is bumped in `pyproject.toml` and `pack.ENGINE_VERSION`, with a `CHANGELOG.md` entry.
- [ ] The `security-auditor` agent has read `brief_lane.py`, and no blocking finding is open.

## Out of scope (deferred)

- **Follow-up for a human, after the merge (D1):** add `agentflow/brief_lane.py` to `overlays.security.when_paths` in
  `.agentflow/config.yaml`, and to the matching file list in CLAUDE.md ("Invariants that changes must keep"). A run may
  not edit `.agentflow/**`.
- The other open moves of the series: #260 (`StepGates`) and #261 (`StepOutput`).
- Bringing `lanes.py` under 1,000 lines: this move alone cannot.
- Lowering the counts in `baseline.json`: only a human does that.

## Decisions

- **D1 (q1, answer A).** `brief_lane.py` should join the pack's security overlay paths, as a follow-up that a human
  makes. This change leaves both the config and CLAUDE.md's list as they are, so the two never disagree. It still gets
  its security review, because the version bump changes `pack.py`, which is on the list.
- **D2 (derived).** The names the issue proposes, `StepBrief` and `brief_lane.py`, are kept: nothing in the repository
  uses them. Exactly the methods and functions it lists move, and they keep their names, because `lanes.py`,
  `prompt_lane.py` and tests use them.
- **D3 (derived from #257, D2 and #258, D3).** A constant moves when only moved code uses it. `READ_ONLY_REVERT` stays,
  because `_fail` uses it.
- **D4 (derived from #256–#258).** `lanes.py` keeps no alias of a moved name. The issue allows either an alias or an
  import-only test change; the series uses the second.
- **D5 (derived).** `_brief_texts` is still created in `Executor.__init__`. A mixin with its own `__init__` would be
  new wiring, not a move.
- **D6 (derived from #258, D6).** The issue's "about 200 fewer lines" is not a fixed target. The move is done when the
  agreed code is out and `docs/large-files.md` shows the real count.
- **D7 (derived).** There is no new rule to test, unlike the citation rule of #258. Existing tests cover the moved code
  through whole steps, and new unit tests of private functions would only repeat them.
- **D8 (derived from #258, D7).** `StepBrief` goes last in the base list. The order has no effect, and the end is the
  smallest edit for the parallel issues to rebase over.
- **D9 (derived).** None of the modules the mixin imports needs `lanes` at run time. In the trial move `brief_lane`,
  `prompt_lane`, `lanes`, `graph_lane`, `autonomy` and `retro` each loaded on its own, `ruff` was clean, and the
  brief, read-only, `test_invariants.py` and `test_portability.py` tests passed with only the test edits of §Design 3.

## Open Questions

None. The idea question is answered (D1), and the rest is settled by the issue or derived above.

## Next step

A human approves this spec (edit `Status: proposed` to `approved`), then `writing-plans` writes
`docs/plans/YYYY-MM-DD-issue-259.md`. The plan adds `security-and-hardening`.
