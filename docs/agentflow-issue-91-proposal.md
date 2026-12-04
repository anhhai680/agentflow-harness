# Proposal: CI's full suite as verify evidence, the early draft PR by default, and the starters' fast path (the rest of #84)

Status: proposed

**Depends on:** none

Source: GitHub issue #91, plus a person's answers to five follow-up questions (q1–q5, all answered A, recorded under
"Decided behaviour" below; q5 came from the define grilling). Every claim about today's code was checked on the branch at `e1c8036`.

**This proposal holds no copy of the design.** The design of this slice was settled by issue #84 and lives in
`docs/agentflow-issue-84-proposal.md` (its decision 7: "the only copy, so nothing can drift"). This file points at
its sections by heading and records only what this run adds (q1). Where the two disagree, this file's "Decided
behaviour" wins, because it is later; it never restates a rule of the issue-84 proposal in other words.

## Objective

PR #88 closed issue #84 after building only G1, G3 and G2. The rest of its spec (CI evidence, G4, G5, acceptance
criteria 6–8) is not built, and nothing tracked it until this issue. This run builds it:

1. **CI evidence.** A pack can set `verify.evidence: ci`. Local verify then runs only the affected tier, and the full
   suite runs once, in the pack's named CI checks on the exact commit the runner pushed. The PR stays draft and
   unmerged until a `ci_evidence` record exists for that commit. The run falls back to the local full suite by
   itself when it touched the CI it is judged by, when the named checks never appear, or when it has no `ci` step.
2. **G4.** `ci.early_pr_after` defaults to `verify`, so CI overlaps review.
3. **G5.** The `python-uv` starter ships `affected` and `report`, `detect`/`init` propose the fast path, and the
   playbook gets a §12 "Slow test gates" section.

**User:** a maintainer whose pack has a slow test gate, running agentflow unattended.

**The one hard rule (the engine floor),** unchanged from the issue-84 proposal's Objective: no PR is marked ready,
and nothing merges, without a full green run of the verify set on the pushed commit, either locally on the final
tree or in the pack's named CI checks on that exact sha.

### Today (checked on the branch at `e1c8036`)

1. No code reads `verify.evidence`, `verify.ci_checks` or `verify.ci_paths`; there is no `verify` block in
   `agentflow/defaults/config.yaml` or `config.py`.
2. `ci.early_pr_after` is `""` in the engine defaults (`agentflow/defaults/config.yaml:266`). It is one of
   `CI_OPTIONAL` (`config.py:79`), and `validate` requires it to be empty or a phase before the one holding `finish`
   (`config.py:3597`). This repository's pack already sets it to `verify` (`.agentflow/config.yaml:198`).
3. The starters' test gates have no `affected` and no `report`: `python-uv` `tests: {run: uv run pytest -q}`,
   `node-pnpm` `test: {run: pnpm test}`, `go` `test: {run: go test ./...}` (`agentflow/starters/*/config.yaml`).
4. `gitops.pr_checks` (`gitops.py:110`) reads a PR's checks through `gh pr checks <url> --json
   name,state,bucket,link`: by PR, not by sha, and with no app. The `ci_evidence` reader needs a call pinned to the
   pushed sha that returns each check's app (the plan picks the `gh api` call).
5. The default `ship` phase has `finish` then a `type: ci` step whose `fix` sub-step runs the full `verify` set and
   forbids `.github/workflows/**` (`defaults/config.yaml:363–372`). `finish.sync` and `review/fix_findings` already
   run `verify` at `gate_tier: affected`.
6. `signals._full_suite_runs` (`signals.py:479`) counts batches of local gate results only.
7. `detect` reads CI workflow steps as gates and skips a matrix job (`detect.py:503`). `init` renders the pack as
   YAML blocks with whole comment lines between them (`init.render_pack`, `init.py:199`).

### Decided behaviour (not up for change in this proposal)

From the issue-84 proposal, by heading (read them there; nothing is copied here):
- "Decided behaviour": the CI-evidence, "what changed", G4 and G5 bullets, `full_suite_runs`, and decisions 9
  (starters) and 10 (named checks match by name only, from any app; app and URL recorded).
- "Design" → "Config (each key ships with all four obligations)": the `verify.*` rows and the `ci.early_pr_after` row.
- "Design" → "CI evidence (the later run)" and "G4 and G5 (the later run)".
- "Boundaries": every Always / Ask first / Never line that names CI evidence, `ci_paths` or `waiting_ci`.

From issue #91 (restating the first run's settled answers): the whole `verify` block is in `_PROTECTED_KEYS`;
`.github/workflows/**` is a floor of `verify.ci_paths` and `validate` warns on a list that tries to drop it; only
`python-uv` ships `affected` (`uv run pytest -q {paths}`) and a pytest `--junitxml` `report`.

From this run's answers:
- **q1, the shape of this proposal:** a short proposal that points to the issue-84 sections by heading, copies none
  of their text, and records only this run's decisions. Acceptance criteria 6–8 of the issue-84 proposal are its
  bar, plus the criteria below for q2–q5.
- **q2, what `init` writes for `verify`:** `init` keeps `verify.evidence: local` (it writes no active `verify` key).
  When `detect` finds a CI workflow job (not a matrix job, which `detect` already skips) that runs the proposed test
  gate's command, `init` adds a **commented-out** `verify` block with `evidence: ci` and that job's check name (the
  job's `name:`, else its id), and a comment line telling the maintainer to confirm the name on a real PR before
  uncommenting it. Nothing in it is active until a person uncomments it. The job's name is repository text: it is
  written only if it passes a fixed safe-name check (no newline, no `#`, quoted as a YAML string), else no block is
  written and `init` prints a note.
- **q3, a name that appears more than once on the pushed sha:** for each app, the latest completed run of that name
  on the sha counts. Every one of those latest runs, across apps, must conclude `success`; a failure or any other
  conclusion (`neutral`, `skipped`, `cancelled`, `timed_out`, `action_required`, `stale`) from any app blocks
  (fail closed). A re-run that passes replaces the same app's earlier failure; it never hides another app's.
  `ci_evidence` records every counted run's name, conclusion, app and URL. A run still in progress for a name is not
  yet evidence: the step keeps waiting, as for a pending check.
- **q4, `evidence: ci` on a run that never reaches a `ci` step:** `finish`'s audit decides whether the run will reach
  a `ci` step: the run's lane has a `type: ci` step in the pack's phases after `finish`, and that step's `when:`
  holds at `finish`. If not, it emits `ci_evidence_fallback {reason: "no_ci_step"}` and runs the full verify set
  locally on the final tree, as a `local` pack does. `validate` warns about a pack that sets `evidence: ci` and has
  no `type: ci` step in its phases for some lane in `lanes`.
- **q5, commit statuses:** a commit status whose `context` equals a `verify.ci_checks` name is evidence, read from the
  pushed sha only. The latest status for that context counts as one more "app" under q3's rule (a status has no
  app, so it is recorded with `app: "status"` and the status's target URL). `success` is its only passing state;
  `pending` keeps the step waiting (as a run in progress does); `failure` and `error` block (fail closed). Only the
  latest status per context counts, so a later `success` replaces an earlier `failure` of the same context, as a
  same-app re-run does. The trust boundary is unchanged: a status, like a check run from any app, can be posted by
  whoever has write access, and `ci_paths`, the agents' `gh` denial and the runner-only push still keep a run from
  posting its own.

### Acceptance criteria

The bar is the issue-84 proposal's criteria 6–8 ("Acceptance criteria" → "Built by the later run"), plus:

9. Criterion 1 of the issue-84 proposal still holds: with no new key set (a `local` pack), every existing test
   passes, the golden `explain` files are byte-identical, and `ruff`, `validate` (0 warnings) and
   `test_portability.py` pass.
10. `init` on a repository whose CI job runs the test gate's command writes a commented-out `verify` block naming
    that job, and no active `verify` key; on a repository with no such job (or only a matrix job) it writes none.
11. On a pushed sha where a named check failed once and its re-run (same app) passed, `ci_evidence` is recorded; where
    another app posts the same name with a non-`success` conclusion, it is not.
12. An `evidence: ci` run whose lane has no `ci` step finishes with `ci_evidence_fallback {reason: "no_ci_step"}` and
    one local full verify run, with no human; `validate` warns on such a pack.
13. Every new key (`verify.evidence`, `verify.ci_checks`, `verify.ci_paths`) ships with its four obligations, and
    `ci.early_pr_after`'s new default leaves `validate` at 0 warnings for a pack with no `verify` phase.
14. On a pushed sha where a named check has no check run but its commit status (same `context`) is `success`,
    `ci_evidence` is recorded with `app: "status"`; where the status is `pending` the step keeps waiting, and where
    it is `failure` or `error` (or another app's run of that name is not `success`) it is not recorded.

## Tech Stack

As the issue-84 proposal's "Tech Stack": Python 3.12+, stdlib plus `pyyaml>=6`, `gh` called by the runner only.

## Commands

```bash
# while working: the files this change touches (the plan picks the real names)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py agentflow/tests/test_signals.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_plug_and_play.py agentflow/tests/test_portability.py agentflow/tests/test_packaging.py --import-mode=prepend -q

# before finishing
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q   # 25-60 min
uvx ruff@0.17.4 check .                       # must print "All checks passed!"
bin/agentflow validate                        # must print "0 warnings"
git diff --exit-code agentflow/tests/fixtures/explain/   # the golden files are untouched
```

## Project Structure

The issue-84 proposal's "Project Structure" → "The later run" table is the file list. This run adds:

| File | Change |
|---|---|
| `agentflow/init.py`, `agentflow/detect.py` | The commented-out `verify` block (q2): `detect` reports the CI job that runs the test gate's command and its check name; `init` renders the block and its confirm-the-name comment. |
| `agentflow/ci_lane.py`, `agentflow/gitops.py` | The per-app latest-run rule (q3, with statuses as one more app, q5), as a pure function beside the `gh` calls: check runs by sha, and the combined commit status of the sha. |
| `agentflow/conformance.py`, `agentflow/config.py` | The `no_ci_step` fallback at `finish` and its `validate` warning (q4). |
| `agentflow/tests/bin/gh` | Check runs by sha, with app, re-runs and duplicate names across apps; the sha's commit statuses (`success`, `pending`, `failure`, `error`). |

## Design

As the issue-84 proposal's "Design" → "Config", "CI evidence (the later run)" and "G4 and G5 (the later run)", with
the q2–q5 decisions above. The points that decide how they fit together:

- **Where the per-app rule lives.** A pure function (no file, no clock) takes the check runs `gh` returned for the
  pushed sha, that sha's commit statuses (q5) and the `verify.ci_checks` names, and returns `met`, `failed`,
  `pending` or `missing` with the counted runs. `gh` output is untrusted: a run with no name, no app or no
  conclusion, or a status with no context or no state, is not counted, and an unparseable answer (either read) is
  `pending` until `ci.appear_min`/`ci.timeout_min` decide, never `met`. A name that appears only as a status is
  `missing` only if no status carries it either.
- **The three fallbacks** (`ci_paths`, `no_ci_step` at `finish`; `ci_evidence_missing` in the `ci` step) all end in
  the same local full run on the final (or pushed) tree, whose pass is the evidence and whose failure is an ordinary
  gate failure.
- **G4's default and `validate`.** The default `verify` is applied when the key is absent; a pack with no `verify`
  phase reads `""`, so `validate`'s phase-order check never fires on a default the pack didn't write.

## Code Style

As the issue-84 proposal's "Code Style": a pure rule module (or function) beside the code that acts on it; untrusted
input read by the caller and judged by a function that never raises.

## Testing Strategy

The issue-84 proposal's "Testing Strategy" → "The later run" list, plus one test per criterion 10–14: `init` with and
without a matching CI job (and with a matrix job, and with an unsafe job name); the per-app rule's unit tests (re-run
passes, a second app fails, a pending re-run, `neutral`/`skipped`, a run from an older sha, malformed `gh` output, a
status-only name that is `success`/`pending`/`failure`/`error`, and a status beside a check run of the same name);
an `evidence: ci` run of a lane with no `ci` step; the `validate` warnings. No real model or GitHub: `fake_agent.py`
and the fake `tests/bin/gh`.

## Boundaries

The issue-84 proposal's "Boundaries" apply as written, including: never accept a check from any sha but the pushed
one, never mark a PR ready or merge it while `gates:verify` is `waiting_ci`, never make the `verify` block a Settings
field or a user key. Also:

- **Always:** fail closed on a check's conclusion and a status's state (q3, q5); leave every `verify` key that `init` writes commented out (q2).
- **Ask first (a human decides):** switching this repository's pack to `verify.evidence: ci`; changing this
  repository's CI workflow.
- **Never:** let `init` or `detect` write an active `verify.evidence: ci`; count a check or status that is still running or `pending`; read a status from any sha but the pushed one.

This slice changes what the engine floor's `verified` obligation accepts: plan and review it with the
`security-and-hardening` skill and the `security-auditor` agent.

## Success Criteria

- Acceptance criteria 6–8 of the issue-84 proposal and 9–14 above hold, each with a test.
- The full suite, `uvx ruff@0.17.4 check .`, `bin/agentflow validate` (0 warnings) and `test_portability.py` pass.
- `git diff main -- agentflow/tests/fixtures/explain/` is empty.
- `CHANGELOG.md` has the entries (G4 under `Changed`), and the playbook has §12 "Slow test gates" and the §14 lines.

## Open Questions

None.

## Resolved

**Resolved (2026-12-04, define grilling, each as recommended)**

- **q5 — Commit statuses as CI evidence.** Yes: a commit status counts (see "Decided behaviour" → q5, criterion 14).
  Without it a repository whose CI posts only statuses could never produce `ci_evidence`, which defeats decision 10's
  "any CI provider works"; and `gh pr checks`, which the `ci` step already reads, lists status contexts beside check
  runs, so excluding them only from evidence would be inconsistent. The trust boundary does not change.
