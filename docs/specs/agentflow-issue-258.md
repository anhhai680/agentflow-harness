# Spec: `lanes.py` moves the step's prompt methods into a `StepPrompts` mixin — V1

Status: proposed

**Depends on:** issue-256, issue-257

Module `issue-258`, from GitHub issue #258 (candidate 3 of 7 of an architecture review of `agentflow/lanes.py`, issues
#256–#262). It is a **pure move**: no behaviour, prompt text, event, command, flag or config key changes. The human's
answer to the one idea question (q1) is settled and recorded as D1. D2–D9 are derived from the issue, the specs of
#256, #257 and #262, and the code at `b3f0ec81`, where all three have merged. Line numbers are from that commit; the
issue's own are older.

In short:

- Today 19 methods of `Executor` in `agentflow/lanes.py` (1,733 lines) only build the text a step is sent, or check
  that the spec cites the precedents the runner applied.
- After this change they are methods of a new mixin, `StepPrompts`, in `agentflow/prompt_lane.py`. `Executor` inherits
  them, so every caller and every test patch on `Executor` works as before.
- The rule that decides which citations are owed, and which are missing, becomes three pure functions in the existing
  `agentflow/precedent.py`, with unit tests. The git reads stay in the mixin.
- In a trial move in a scratch copy, `lanes.py` fell to about 1,520 lines and `prompt_lane.py` came to about 230. These
  are estimates, not targets (D6).

## Objective

**Who benefits:** contributors (and the agents of later runs) who change what a step is told. The prompt methods sit in
one file, apart from the step's lifecycle, and the citation rule can be tested without running a step.

**What "done" means:** the 19 methods are defined once, in `StepPrompts`; the citation rule reads no file and no git;
the existing tests pass with one import changed; the golden `explain` files and the invariants baseline are
byte-identical.

## Assumptions

1. #259, #260 or #261 may merge first, so the build reads the line numbers again before it edits. If #259 has moved the
   brief and read-only methods, the annotations of §Design 1 still hold: they name what `Executor` provides, not where.
2. No pack, prompt or skill names a moved method: a pack is config only (CLAUDE.md, "What this repository is").
   `{stop_report}` in `resolve.md` is a placeholder that `autonomy.py` fills, and it does not change.

## Design

### 1. New module `agentflow/prompt_lane.py`

A short module docstring says what the mixin does: it builds the text of each of a step's turns and of the reports its
stops show, and checks the spec for owed citations. The text itself comes from `prompt_build.py` and the citation rule
from `precedent.py`.

**Constants**, moved word for word, because only the moved methods use them (D3): `RESULT_REMINDER`,
`RESOLVER_FINDINGS_SHOWN`, `RESOLVER_FINDING_MAX`, `DENIED_TEXT_MAX`, `READ_ONLY_DENIED`.

**`class StepPrompts`**, with these methods in today's order. Names, signatures, docstrings and bodies are today's,
except for the two citation methods (§Design 2):

| Group | Methods | Today in `lanes.py` |
|---|---|---|
| Prompt pieces | `_rec`, `_step_extra`, `_values`, `_prompt` | `:1278`–`:1306` |
| Resumed turns | `_result_partial`, `_refine_prompt`, `_continue_prompt`, `_answered_by`, `_reminder_prompt`, `_citation_prompt` | `:1500`–`:1571` |
| Citation check | `_spec_git`, `_citations_due`, `_missing_citations` | `:1573`–`:1622` |
| Reports and fix turns | `stop_report`, `_earlier_resolver_findings`, `_denied_report`, `_gate_report`, `_fix_lead`, `_fix_prompt` | `:1624`–`:1676` |

**Annotations.** The class declares what it relies on, as `SyncLane` does (`sync_lane.py:84`). They are annotations only
and get no value, so they never shadow the real attribute:

| Annotation | Provided by |
|---|---|
| `cfg: Config`, `run: Run`, `ctx: Ctx`, `dry_run: bool`, `worktree: Path` | `Executor` |
| `_decide_brief`, `_decide_read_only`, `_set_read_only_note`: `Callable[[StepRun], None]` | `Executor` (#259 may move them) |
| `_self_contained: Callable[[StepRun], bool]` | `Executor` |
| `context_for: Callable[[StepRun], Pack \| None]` | `graph_lane.GraphLane` |
| `set_features: Callable[[StepRun], None]` | `proof_lane.ProofLane` |

With `ctx` declared, `self.ctx.values.get("spec")` needs no `# type: ignore`. The module has none.

**Imports** are at the top of the file and hold only what the moved code uses. Names used only in annotations may sit
under `TYPE_CHECKING`. The module never imports `lanes`, not even there.

### 2. The citation rule in `agentflow/precedent.py`

Three pure functions join the helpers the rule already calls (`applied_events`, `cite_tag`, `cite_needle`). They take
plain values and read no file, git or clock, which is that module's own rule.

```python
def citations_owed(events: list[dict], key: str, phase: str, recording: bool) -> list[dict]:
    """The `precedent_applied` events whose citation the step `key` owes. A record step (`recording`) owes only its own
    question's, any other step its phase's."""

def citations_due(owed: list[dict], before: str) -> list[str]:
    """The needles (`cite_needle`) of the owed events that `before`, the spec's text at the step's start, does not cite
    yet: each once, in event order."""

def citations_missing(needles: list[str], diff: str) -> list[str]:
    """The needles that no line `diff` adds contains (a plain substring test)."""
```

What each keeps from today's code (`lanes.py:1582`–`:1622`):

- `citations_owed`: with `recording`, an event counts when its `key` and `question` are strings and the step's key is
  `<key>/record-<question>`, alone or followed by `-<number>`. The key is escaped, so a `.` in it matches only a `.`.
  Without `recording`, an event counts when its key starts with `<phase>/`. Events before a later stop count too:
  `applied_events` is called with an empty key.
- `citations_due`: an event with no `cite`, an empty one or one that is not a string is skipped. An event is already
  cited when `cite_tag(cite)` is in `before`.
- `citations_missing`: the added lines are those that start with `+` but not `+++`, without that first character.

The mixin's two methods keep their names and signatures. They read, and leave the decisions to the rule:

```python
def _citations_due(self, sr: StepRun, tree: str) -> list[str]:
    spec = self.ctx.values.get("spec")
    if not isinstance(spec, str) or not spec or not sr.start_tree:
        return []
    record = self.cfg.record_step
    owed = precedent.citations_owed(self.run.events.read(), sr.key, sr.phase.name,
                                    recording=record is not None and sr.step.id == record.id)
    if not owed or spec not in changed_paths(self.worktree, sr.start_tree, tree):
        return []
    return precedent.citations_due(owed, self._spec_git("show", f"{sr.start_tree}:{spec}") or "")
```

`_missing_citations` calls it, returns `[]` with no `git diff` when nothing is due or when the diff fails, and otherwise
returns `precedent.citations_missing(needles, diff)`. The git commands and their flags do not change.

**The order of the reads is part of the contract:** a run that applied no precedent makes no git call, and a step that
did not change the spec does not read it (`test_precedent_lane.py:624` checks the first).

### 3. `agentflow/lanes.py`

- Delete the 19 methods, the five constants and the comment `# -- prompt pieces`. Import `StepPrompts` and add it at the
  end of `Executor`'s base list. No other base defines any of the 19 names, so the position changes nothing.
- Remove the imports the move leaves unused; `ruff` names them (seven names in the trial move). Do not keep one for a
  test's sake.
- **These stay on `Executor`:** `_decide_brief`, `_decide_read_only`, `_set_read_only_note`, `_self_contained`,
  `_fresh_session`, `_replace_brief`, `_rollover`, `_fresh_refine`, `_uncommitted_forbidden` and `_effort_change`. So do
  the constants they use: `BRIEF_LEAD`, `BRIEF_CARRIED`, `BRIEF_FLAGS`, and `READ_ONLY_REVERT` (used by `_fail`).
- The `# type: ignore[attr-defined]` in `_ci_scope` (`:1001`) stays. It belongs to #260's code.

No other engine module changes. The mixins and `autonomy.py` reach the moved methods through the executor, and the
annotation of `_gate_report` in `sync_lane.py` is still right.

### 4. Tests

- **One existing line changes:** `test_refine.py:283` imports `RESULT_REMINDER` from `agentflow.prompt_lane`. No alias
  stays in `lanes.py` (D4).
- **Patches do not change.** Every patch of a moved name is on `lanes.Executor` (only `_spec_git`,
  `test_precedent_lane.py:631`), and an inherited method can be patched there.
- **New unit tests** in `test_precedent.py`, one behaviour each:
  - `citations_owed`: a record step owes its own question and no other; `record-q1-2` counts and `record-q10` does not
    for `q1`; a key with a `.` matches only itself; another step owes its phase's events and not those of a phase whose
    name only starts the same (`build` and `build2`); an event whose key or question is not a string is skipped; no
    `precedent_applied` event gives an empty list.
  - `citations_due`: a doc source and a run source give their needles; a citation already in `before` is not due; the
    same needle comes once; an event without a usable `cite` is skipped.
  - `citations_missing`: a needle on an added line is not missing; one only on a removed line, a context line or the
    `+++` header is; an empty diff leaves every needle missing.

The whole-step citation tests (`test_precedent_lane.py:569` on) stay as they are. They check that the wiring did not
change.

### 5. Docs, version and changelog

- `docs/large-files.md`: the `lanes.py` row shows the new `wc -l` count and moves to its place in the order (largest
  first, with the `#` column renumbered). The header sentence records the recount after issue 258. The row stays,
  because the file is still over 1,000 lines.
- `ARCHITECTURES.md` §5 module map: a row under **Agent step**, directly after `prompt_build.py`: `prompt_lane.py` —
  "`StepPrompts`, the `Executor` mixin that builds the text of each turn (first, continue, refine, reminder, fix) and of
  a stop's report, and checks that the spec cites the precedents the runner applied (the rule is in `precedent.py`)."
  The `precedent.py` row gains "the citation rule", and the "Executor mixins" box of the diagram gains `prompt_lane`.
- `CHANGELOG.md`: one `Changed` line: "`lanes.py`'s step prompt methods moved into the `StepPrompts` mixin
  (`prompt_lane.py`), and the precedent citation rule into `precedent.py` (no behaviour change)." Then the version bump
  per CLAUDE.md: `3.100` → `3.101` in `pyproject.toml` and `pack.ENGINE_VERSION`, or past `main` if it moved on.
- Unchanged: `docs/feature-map.md`, playbook §14 (no config key) and `pack_fix.py` (no text in `agentflow/prompts/`
  changes).

## Contracts

- **Provided:** `agentflow.prompt_lane.StepPrompts`, for `Executor` only, and `RESULT_REMINDER`, which a test reads;
  `precedent.citations_owed`, `citations_due` and `citations_missing`, as in §Design 2. None of the three changes its
  arguments or raises on an event with missing or wrongly typed fields.
- **Needed:** `prompt_build` (`build_prompt`, `template`, `step_values`, `refine_values`, `read_file_skills`,
  `skill_path`, `RESULT`, `DEFAULT_REFINE`) from #257, `step_state` (`StepRun`, `after_approval`, `DENIED_SHOWN`) from
  #256, and the attributes in the table of §Design 1. All are unchanged.
- There is no route, message, event or stored model. `result_reminded` keeps its fields and text.

## Commands

The test commands do not depend on each other, so they can run at the same time.

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_precedent.py agentflow/tests/test_refine.py agentflow/tests/test_headless.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_precedent_lane.py agentflow/tests/test_autonomy.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_agent_step.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_lane.py agentflow/tests/test_cross_review_lane.py agentflow/tests/test_proof_lane.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uv run --no-project --with pyyaml python -c "import agentflow.prompt_lane"
uvx ruff@0.17.4 check .
wc -l agentflow/lanes.py agentflow/prompt_lane.py agentflow/precedent.py
```

## Project structure

- New: `agentflow/prompt_lane.py`.
- Edited, code: `agentflow/lanes.py`, `agentflow/precedent.py`, `agentflow/pack.py` (the version only).
- Edited, tests: `agentflow/tests/test_precedent.py` (new tests), `agentflow/tests/test_refine.py` (one import).
- Edited, docs and version: `docs/large-files.md`, `ARCHITECTURES.md`, `CHANGELOG.md`, `pyproject.toml`.

`pack.py` is on CLAUDE.md's security overlay list, so the overlay applies to the plan and the review, though only its
version line changes.

## Testing strategy

- The new unit tests are written first and fail, because the three functions do not exist yet. They fix the rule's
  behaviour before the methods call it.
- The existing whole-step tests check that behaviour did not change: they run steps with the fake agent and read what it
  was sent.
- The `import` command checks that the module loads on its own, with no cycle through `lanes`.
- Locally: the commands above. The full suite runs in CI only.

## Boundaries

- **Always:** move methods, docstrings, comments and text word for word, apart from the two citation methods; keep the
  order of the reads in `_citations_due`; read the current line numbers before editing.
- **Ask first:** moving any code that §Design 1 does not name; changing what counts as a citation.
- **Never:** change a prompt's text; import `lanes` from `prompt_lane.py`; keep an alias of a moved constant in
  `lanes.py`; give an annotation of the mixin a value; add a `# noqa`, `# type: ignore` or `# pragma: no cover`; edit the
  `explain` goldens or the invariants baseline.

## Success criteria

- [ ] `agentflow/prompt_lane.py` defines `StepPrompts` with the 19 methods and the five constants, does not import
      `lanes`, has no `# type: ignore`, and is under 1,000 lines.
- [ ] `agentflow/lanes.py` defines none of them, `Executor` has `StepPrompts` as a base, and the file is shorter than
      before.
- [ ] `precedent.py` holds `citations_owed`, `citations_due` and `citations_missing`, still reads no file, git or clock,
      and each case of §Design 4 has a passing test.
- [ ] Of the existing tests, only the import at `test_refine.py:283` changed; the patch of `Executor._spec_git` still
      works.
- [ ] The commands of §Commands pass; `agentflow/tests/fixtures/explain/*.txt` and
      `agentflow/tests/fixtures/invariants/baseline.json` are unchanged.
- [ ] `docs/large-files.md` shows the real `lanes.py` count; `ARCHITECTURES.md` §5 names `prompt_lane.py`;
      `docs/feature-map.md` is unchanged.
- [ ] The version is bumped in `pyproject.toml` and `pack.ENGINE_VERSION`, with a `CHANGELOG.md` entry.
- [ ] `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Out of scope (deferred)

- The brief and read-only methods `_prompt` calls: #259 (`StepBrief`).
- The other open moves of the series: #260 (`StepGates`) and #261 (`StepOutput`).
- Lowering the counts in `baseline.json`: only a human does that. A count below the baseline passes.
- Bringing `lanes.py` under 1,000 lines: this move alone cannot.

## Decisions

- **D1 (q1, answer A).** The pure citation rule goes into the existing `precedent.py`, with its unit tests in
  `test_precedent.py`. All citation rules stay in one place and there is no extra module.
- **D2 (derived).** The names the issue proposes, `StepPrompts` and `prompt_lane.py`, are kept: nothing in the
  repository uses them. Exactly the 19 methods it lists move, and they keep their names, because other mixins, tests and
  `autonomy.py` call them.
- **D3 (derived from #257, D2).** A constant moves when only moved methods use it. The others stay until their methods
  move.
- **D4 (derived from #256 and #257).** `lanes.py` keeps no alias of a moved name, so one test import changes.
- **D5 (derived).** The issue asks for "a pure function of the spec text and the tree". The rule is three functions
  because the git reads come between its parts: the events decide whether git is asked at all, then the spec's earlier
  text, then the diff. One function would need every read up front, which would add git calls to runs that applied no
  precedent. It gets the tree as the diff's text, because `precedent.py` reads no git.
- **D6 (derived from #262, D4 and #257, D8).** The issue's "about 200 fewer lines" is not a fixed target. The move is
  done when the agreed code is out and `docs/large-files.md` shows the real count.
- **D7 (derived).** `StepPrompts` goes last in the base list. The order has no effect, and the end is the smallest edit
  for the parallel issues to rebase over.
- **D8 (derived).** Both blockers have merged, so the work does not wait for #259–#261. Whichever of them merges later
  takes in `main` and bumps the version again.
- **D9 (derived).** Of the modules the mixin imports, none imports `lanes` at run time. The trial move loaded
  `prompt_lane`, `lanes`, `graph_lane` and `autonomy` each on its own, so the top-level imports are safe.

## Open Questions

None. The idea question is answered (D1), and the rest is settled by the issue or derived above.

## Next step

A human approves this spec (edit `Status: proposed` to `approved`), then `writing-plans` writes
`docs/plans/YYYY-MM-DD-issue-258.md`.
