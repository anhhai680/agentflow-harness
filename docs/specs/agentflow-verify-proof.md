# Spec: verify proof — check verify's evidence against what ran, and a `proven` obligation — V1

Status: proposed (pending approval)

**Depends on:** feature-map

Module 3 of the slop-prevention map (`docs/proposals/agentflow-slop-prevention-proposal.md` §4.1 and §4.2 items 1–2,
narrowed; the map is in `docs/specs/agentflow-invariant-checks.md`, "Capability map"). It depends on `feature-map`
(`docs/specs/agentflow-feature-map.md`), and `merge-doors` depends on it.

## Objective

The verify step reports what it proved in its result's `signals.verification`: one line per gate, one per acceptance
criterion (`evidence`, `ran`, `passed`) and one per gap (`not_verified`). `verification.py` parses that text as
untrusted, cleans it and prints it in the PR body's Verification section, and nothing checks it against what ran.
Measured on `main` (2026-12-11):

1. **A criterion is whatever verify says.** `Criterion.ran` and `Criterion.passed` are the model's booleans. A
   criterion reported as `ran: true, passed: true` with an `evidence` naming a command no session ran gets a ✓ in the
   PR, exactly like one that ran.
2. **A gate line is whatever verify says.** The runner records every `gate_result` with the tree it ran on, but the
   story's `gates` lines aren't compared with those events. `render_prompt` passes them on to later prompts as given.
3. **Nothing checks that every criterion is accounted for.** A spec with 10 numbered success criteria and a story that
   names 6 of them passes the `verified` obligation (`step:verify`), because that obligation only asks that the step
   finished after the last code change.
4. **Verify has no list of features.** `docs/feature-map.md` now names, for each operator-facing feature, how to see
   it work and the code that implements it, but no prompt carries it, so verify doesn't know which features a diff
   touches.

**What we build:** after verify's gates pass, the runner checks each claim in the story against two records it
already keeps: the gate events on the verified tree, and the Bash commands in the verify step's own session
transcripts. It runs nothing again. A claim nothing backs gets one reminder turn; anything still unbacked is shown as
unproven in the PR. A new `proven` obligation (evidence item `proof:verify`) requires no unproven claim, every
numbered success criterion of the spec accounted for, and, when a pack names a feature map, every touched feature
accounted for. A pack key, `verify.feature_map`, gives verify's prompt the touched features from the map.

**Success:** a verify result that claims a command which never ran, or a gate result the gate events contradict, is
marked unproven in the PR and fails `proven`; with `policy.enforce: block` the run stops at `finish` with
`conformance_failed`. A story that leaves out a numbered criterion or a touched feature fails `proven` the same way.

## Decided (the user's answers to the idea questions, 2026-12-11)

- **q1 — What is checked against what.** Each `gates` line is checked against the gate events on the verified tree
  (same gate, same pass/fail). Each criterion with `ran: true` is checked against a gate result or a Bash command in
  the verify step's own sessions. The runner runs nothing again.
- **q2 — Binding.** A criterion names either a gate (`gate: <name>`) or the exact command (a new `cmd` field). A
  command is backed when a Bash call in this step's sessions on the verified tree has the same command after
  whitespace normalisation and a result that isn't an error. Anything else is `unproven`.
- **q3 — Unbacked claims.** One reminder turn names the unbacked claims, so verify can run the command or move the
  claim to `not_verified`. Anything still unbacked after that is shown as unproven in the PR body, and `proven`
  decides whether it blocks.
- **q4 — What `proven` requires.** No unproven claim remains, and every acceptance criterion the spec numbers is
  accounted for: backed as ran and passed, or listed in `not_verified` with a reason. `not_verified` items are allowed
  and shown in the PR for the human.
- **q5 — Where it lives.** An engine default obligation for `feature` and `bug`, with the new evidence item
  `proof:verify`. Like `verified`, a pack can set it to `null`. It isn't in the engine floor. `policy.enforce` decides
  report or block.
- **q6 — The feature map in the prompt.** Opt in through a new pack key that names the map (unset means off; this
  pack sets `docs/feature-map.md`). The runner finds the touched features through their Code links, read at the fork
  commit, and verify must account for each one's See it work line, as a backed command or as `not_verified`. The key
  ships with a `_PROTECTED_KEYS` entry or Settings field, `validate` checks, a `test_config_edit` case and a §14 line.
- **q7 — No runner-run smoke commands in V1.** Verify runs the See it work commands in its own session; the
  transcript check proves they ran.
- **q8 — No screenshots in V1.** A dashboard criterion is proven by its tests (for example `test_dashboard_js.py`) or
  listed in `not_verified` ("needs a browser"). No headless browser, no new dependency.
- **q9 — Codex.** Gate lines are still checked. Command claims of a verify step that ran on an agent whose stream the
  runner doesn't read for commands (Codex) are `unchecked`, not `unproven`; the PR says so and `proven` doesn't fail
  on them.
- **10 — The feature map entry.** `docs/feature-map.md` gains a new `verify-proof` feature under `## Shipping`, next to
  `ship-pr`. The id is fixed now, because a feature's id never changes once it is on `main`. `ship-pr` and `gates` are
  not edited, and `test_feature_map.py` holds the owner of `verify.feature_map`.
- **11 — Spec criteria that aren't numbered.** The runner's accounting stays deterministic and form-blind (§D:
  `numbered: 0`), and a bullet-list or missing criteria section is caught at `define`: the doubt review's
  `spec_review` prompt line is reworded to ask for a numbered list under `## Success criteria`. A run with no spec (the
  `bug` lane) is never blocked by it, and `proof:verify` doesn't depend on the spec's form.

## Behaviour

### A. The story gains binding fields

The `signals.verification` contract in `agentflow/prompts/verify.md` becomes:

```json
{"verification": {
  "gates": [{"gate": "engine_tests", "cmd": "the command", "result": "result line", "passed": true}],
  "criteria": [
    {"criterion": "Success Criterion 3", "number": 3, "gate": "engine_tests", "evidence": "test_x passes", "ran": true, "passed": true},
    {"criterion": "board shows the card", "feature": "board", "cmd": "bin/agentflow backlog list --json", "evidence": "the item is listed", "ran": true, "passed": true}],
  "not_verified": [{"what": "Success Criterion 7", "number": 7, "why": "needs a browser"},
                   {"what": "the dashboard view", "feature": "board", "why": "needs a browser"}]}}
```

- New optional fields on a criterion: `number` (a positive integer: the spec's success criterion it proves),
  `feature` (a feature id from the map), and exactly one of `gate` (a gate name) or `cmd` (the exact command). A
  criterion with `ran: true` and neither `gate` nor `cmd` is `unproven` ("names no gate or command").
- New optional fields on a gap: `number` and `feature`, with the same meaning.
- `verification.parse` keeps its rules: untrusted text, a malformed item dropped and never repaired. `number` must be
  a non-bool `int` from 1 to 999, `feature` must match the map's id pattern `^[a-z][a-z0-9-]{1,39}$`, `gate` must be a
  gate the pack declares; a field that fails is dropped from the item (the item stays, unbound). `cmd` is kept whole
  for the match, up to `CMD_MAX` (2000) characters; a longer one is `unproven` ("command too long to check"). The
  display copy is still cut to `MAX_TEXT`.
- The prompt line that tells verify what to put in `signals` is reworded, so `agentflow/pack_fix.py` gains a
  `Retired` entry for the old contract line (CLAUDE.md, "Changelog").

### B. What the runner checks the story against

All checks are pure functions in a new module, `agentflow/verify_proof.py`. They read no file and no clock; an
`Executor` mixin, `agentflow/proof_lane.py`, reads the inputs and acts.

- **The verified tree** is the tree the verify step's last gate run passed on (the `tree` of its last `gate_result`
  events, or of `gates_reused`).
- **A gate line** (`gates[i]`) is `backed` when the run's latest `gate_result` for that gate on the verified tree,
  at any tier, or a `gates_reused` entry for it, has the same pass/fail as the line (a skipped gate matches neither).
  Otherwise it is `unproven`, with the reason "no result for this gate on the verified tree" or "the gate
  passed/failed on the verified tree". Gate lines are checked whatever agent ran the step.
- **A criterion with `gate:`** is `backed` when that gate has a passing, not skipped result on the verified tree (as
  above) and the criterion says `passed: true`. A criterion that says `passed: false` and whose gate failed is
  `backed` too (it's a true claim), but it isn't "ran and passed" for the accounting in D.
- **A criterion with `cmd:`** is `backed` when a Bash call in the verify step's sessions qualifies:
  - The call is a `tool_use` block named `Bash` in the stream of a session of this step (`verify/verify`) since its
    last `step_started`, read from `run.transcript_path(key, attempt)` for each attempt in order. Calls of a sub-agent
    (`parent_tool_use_id` set) count.
  - Its `input.command`, with each run of whitespace collapsed to one space and the ends stripped, equals the
    criterion's `cmd` normalised the same way. No other rewriting: no quoting, path or `bin/` prefix rules.
  - Its `tool_result` exists and has no `is_error: true`, and the criterion says `passed: true`. A criterion that says
    `passed: false` is `backed` when the matching result is an error.
  - It ran on the verified tree: no file-changing tool call (`Edit`, `Write`, `MultiEdit`, `NotebookEdit`) comes
    after it in the step's sessions, taken in order. A Bash command that edits files is not seen by this rule; that
    gap is accepted for V1 and named in the playbook.
  - The transcript is read as untrusted input: a line over `LINE_MAX` (1 MiB) or that isn't a JSON object is
    skipped, and at most `TRANSCRIPT_MAX` (64 MiB) per step is read, after which the rest is unread and every claim not
    yet backed is `unproven` ("transcript too large to check").
- **A criterion with `ran: false`** is not checked; it is not "ran and passed" either.
- **Codex.** When any session of the step ran on an agent other than Claude (`agent_started.agent`), every `cmd:`
  claim is `unchecked` ("the runner does not read this agent's commands"). Gate lines and `gate:` criteria are
  checked as above.

Each claim ends with one verdict: `backed`, `unproven` (with a fixed reason) or `unchecked`.

### C. The check, the reminder and the event

`proof_lane.py` runs the check when the verify step's result is `done` and its gates passed, just before the step
finishes, and only for the verify step (`verification.VERIFY_KEY`).

1. It reads the story (`verification.read_story`), the step's events and transcripts, and, when `verify.feature_map`
   is set, the touched features (E). It computes the verdicts and the accounting (D).
2. If any claim is `unproven`, or a numbered criterion or a touched feature is unaccounted for, and the step hasn't
   had its proof reminder, the runner emits `result_reminded` (`kind: "proof"`) and resumes the session once with a
   fixed prompt that lists each unbacked claim by its list and index and the fixed reason, and each missing criterion
   number and feature id, and says: run the command now and keep the claim, or move it to `not_verified` with the
   reason. The prompt carries no model text back (only indices, numbers, ids, gate names and fixed reasons). If the
   tree changes in that turn, the gates run again as after any verify turn, and the check runs again on the new
   result.
3. After the reminder (or when nothing was unbacked), the runner emits one `verify_proof` event:
   `{key, tree, agent, claims: [{list, index, verdict, reason}], criteria: {numbered: N, missing: [n, ...]},
   features: {touched: [id, ...], missing: [id, ...]}, reminded: bool}`. It holds no model text. The step then
   finishes as it does today. The check never stops the step: blocking is `proven`'s job at `finish`.
4. A fix after verify (`review/fix_findings`) changes the tree; the existing `stale_sha` marking in the PR still
   applies, and `proof:verify` goes stale as in F.

### D. Accounting for the spec's criteria and the touched features

- **The spec's numbered criteria** are the top-level ordered-list items (`^\d+\. `) directly under the spec's
  `## Success criteria` heading (matched case-insensitively), read from the run's spec at the commit the verify step
  started from (`gitops.read_blob`). A run with no spec (the `bug` lane) or a spec with no such heading has no
  numbered criteria; the event records `numbered: 0`. The runner doesn't fail a spec for that (decision 11): the doubt
  review's `spec_review` prompt asks for a numbered list under `## Success criteria`, so a spec that lists its
  criteria as bullets gets a finding at `define`.
- A number `n` is **accounted for** when the story has a criterion with `number: n`, `ran: true`, `passed: true` and
  verdict `backed` or `unchecked`, or a gap with `number: n` and a non-empty `why`.
- A touched feature is accounted for the same way, by `feature: <id>`.
- A criterion or gap whose `number` is above the spec's count, or whose `feature` isn't touched, is kept in the PR and
  ignored by the accounting.

### E. The feature map in verify's prompt

- **The key:** `verify.feature_map`, a repository-relative path, default `""` (off). `verify` is already a protected
  key in `config_edit._PROTECTED_KEYS` (a run never changes it), so the new key is covered by that entry.
  `validate` errors on an absolute path or a `..` segment, and warns when the file doesn't exist on the base branch
  or has no feature in it. This repository's pack sets `docs/feature-map.md` (a human's edit in the main checkout:
  `.agentflow/**` is forbidden in a run).
- **Reading it:** a new pure parser, `agentflow/feature_map.py`, reads the format `docs/specs/agentflow-feature-map.md`
  specifies ("The format"): `` ### `<id>`: <title> `` headings, the See it work line and the Code links. It reads the
  file at the run's fork commit (`state.base_sha`) through `gitops.read_blob`, never a working tree. A malformed
  entry is skipped with no error; an unreadable map gives no block and a `feature_map_unread` event.
- **Touched features:** the paths changed since the fork commit (`changed_since`) at the start of the verify step;
  a feature is touched when one of its Code links, resolved relative to the map's folder, equals a changed path.
- **The prompt:** a new `{features}` placeholder in `verify.md`, empty when the key is off or nothing is touched.
  Otherwise one line per touched feature: the id, the title and its See it work text, each a cleaned single line cut
  to `MAX_TEXT`, at most `FEATURES_MAX` (20) with text and the rest by id only, under one sentence saying each must
  be accounted for. The map is the repository's own text read at the fork commit, the same trust as a skill's.
- The placeholder is registered with the other prompt placeholders in `conditions.py`, and `agentflow explain` shows
  it like the others. The `python` fixture pack doesn't set the key, so the explain golden files don't change.

### F. The `proven` obligation

- `config.EVIDENCE_KINDS` gains `proof`, with one valid argument, `verify` (`parse_evidence` refuses any other).
- `agentflow/defaults/config.yaml` gains `proven: {lanes: [feature, bug], require: ["proof:verify"]}` under
  `policy.obligations`. A pack can switch it off with `proven: null`. It is not in `FLOOR_IDS`.
- `conformance._item` evaluates `proof:verify` from the latest `verify_proof` event: met when no claim is `unproven`,
  `criteria.missing` and `features.missing` are empty, and no code change since makes it stale (the same
  `_stale_by` rule as `step:verify`). Otherwise `missing`, with a note that counts each kind ("2 unproven claims;
  criteria 4, 7 unaccounted; feature board unaccounted"). No `verify_proof` event is `missing` ("verify left no
  proof check"). `unchecked` claims never fail it.
- With `verify.evidence: ci` the gate lines and `gate:` criteria are checked against the local results the verify
  step has (the affected tier); `gates:verify` keeps its own `waiting_ci` rule.

### G. The PR body

`verification.render_pr` takes the verdicts:

- A criterion line keeps its ✓/✗/– mark and gains `(unproven: <fixed reason>)` or `(unchecked: <fixed reason>)`;
  a `backed` one gains nothing.
- A gate line verify got wrong gets one line under the story: "- verify's line for gate `x` is unproven: <reason>".
- When the spec numbers criteria or features are touched, one line names any still unaccounted for, by number and id.
- Every model text stays a code span, as today.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_verify_proof.py agentflow/tests/test_feature_map_reader.py agentflow/tests/test_verification.py agentflow/tests/test_conformance.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py agentflow/tests/test_pack_fix.py agentflow/tests/test_explain_golden.py agentflow/tests/test_feature_map.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q   # the portability gate
uvx ruff@0.17.4 check .                       # must print "All checks passed!"
bin/agentflow validate                        # "0 warnings", before and after the pack sets verify.feature_map
bin/agentflow explain feature --module verify-proof   # verify's step shows the {features} placeholder
```

The full suite runs in the `engine_tests` gate and in CI.

## Project structure

```
agentflow/verify_proof.py         new, pure: transcript commands, verdicts, accounting, the reminder text, the event
agentflow/feature_map.py          new, pure: parse a feature map, touched features, the {features} block
agentflow/proof_lane.py           new Executor mixin: read inputs, run the check, the reminder turn, emit verify_proof
agentflow/verification.py         the new fields, CMD_MAX, render_pr's verdicts
agentflow/lanes.py                call the mixin at the verify step's finish; the mixin joins Executor
agentflow/conformance.py          the proof:verify item
agentflow/config.py               EVIDENCE_KINDS, parse_evidence, verify.feature_map, its validate checks
agentflow/conditions.py           the {features} placeholder
agentflow/prompts/verify.md       the contract line and {features}
agentflow/prompts/spec_review.md  line 21: "success criteria that are missing or not a numbered list under ## Success criteria"
agentflow/pack_fix.py             the Retired entries for the old verify contract line and the old spec_review line
agentflow/defaults/config.yaml    verify.feature_map: "" and the proven obligation
agentflow/tests/test_verify_proof.py, test_feature_map_reader.py   new; and cases in the existing test files above
docs/feature-map.md               a new `verify-proof` entry under `## Shipping`, next to `ship-pr` (decision 10)
docs/agentflow-playbook.md        §14 line for verify.feature_map and proven; §8 a "Verify proof" subsection
ARCHITECTURES.md, CLAUDE.md       the new modules in the module map and the architecture notes
CHANGELOG.md, pyproject.toml, agentflow/pack.py   the changelog line and the version bump
```

`.agentflow/config.yaml` (`verify.feature_map: docs/feature-map.md`) is a human's edit in the main checkout after the
change lands.

## Code style

Pure rule modules like `pr_sync.py` and `worktree_cleanup.py`: functions of plain data, frozen dataclasses, fixed
reason strings as module constants, no I/O.

```python
@dataclass(frozen=True)
class Verdict:
    list: str      # "gates" or "criteria"
    index: int
    verdict: str   # BACKED | UNPROVEN | UNCHECKED
    reason: str    # one of REASONS, never model text


def judge_command(cmd: str, passed: bool, calls: Sequence[BashCall], last_edit: int) -> tuple[str, str]:
    want = normalise(cmd)
    hits = [c for c in calls if c.order > last_edit and normalise(c.command) == want]
    if not hits:
        return UNPROVEN, NO_SUCH_COMMAND
    return (BACKED, "") if any(c.ok == passed for c in hits) else (UNPROVEN, RESULT_DIFFERS)
```

## Testing strategy

- `test_verify_proof.py`: the pure rules on synthetic events and stream lines: a gate line matching, contradicted and
  with no result; a `gate:` criterion; a `cmd:` criterion matched after whitespace normalisation, not matched, matched
  with an error result, matched before a later `Edit` (unproven), matched in a sub-agent; a criterion with neither
  binding; a command over `CMD_MAX`; a malformed and an oversized transcript line; a Codex step (`unchecked`); the
  accounting with numbered criteria, gaps, a number above the count and a spec with no Success criteria heading.
- `test_feature_map_reader.py`: parsing the real `docs/feature-map.md` and synthetic maps (a malformed entry skipped,
  a link outside the map's folder), touched features from changed paths, the block's caps.
- A lane test on the `python` fixture pack with `fake_agent.py` emitting `tool_use`/`tool_result` records: a verify
  result with an unbacked command gets one reminder; after it the command runs and the event is clean; a result still
  unbacked after the reminder finishes the step and `verify_proof` records it.
- `test_conformance.py`: `proof:verify` met, missing for each reason, stale after a later code change, `unchecked`
  not failing it; `test_config.py` or its equivalent: `parse_evidence("proof:verify")` and a refused `proof:other`.
- `test_verification.py`: the new fields parsed and dropped as untrusted text; `render_pr` with each verdict.
- `test_config_edit.py`: `verify.feature_map` is refused by the Settings page as protected. `validate` cases for the
  key. `test_pack_fix.py` covers the Retired entries (the verify contract line and the reworded `spec_review` line). `test_explain_golden.py` passes byte for byte.
- No test calls a model, `gh` or the network.

## Boundaries

- **Always:** treat the story, the transcript and the map as untrusted input; keep model text out of events and
  reminder prompts; run `uvx ruff@0.17.4 check .` and the portability gate before calling the work done; bump the
  version as CLAUDE.md says.
- **Ask first:** making `proven` part of the engine floor; adding any binding rule looser than whitespace
  normalisation; letting the runner run any command a claim names.
- **Never:** re-run a claimed command; stop the verify step on an unbacked claim (blocking belongs to `proven` and
  `policy.enforce`); add a dependency or a headless browser; change the explain golden files.

## Success criteria

1. A verify result with a criterion `cmd: "X"` where no Bash call in the step ran `X` gets exactly one reminder turn
   naming it; if the session then runs `X` successfully, the `verify_proof` event marks the claim `backed`.
2. A claim still unbacked after the reminder is `unproven` in the `verify_proof` event and in the PR body
   (`(unproven: …)`), and the step still finishes `done`.
3. A gate line whose pass/fail differs from the gate's result on the verified tree is `unproven`.
4. A matched command followed by an `Edit` in the step's sessions is `unproven`; one run in a sub-agent is `backed`.
5. With a spec numbering 5 success criteria and a story accounting for 1–4, `proven` is `missing` and names criterion
   5; adding a gap with `number: 5` and a reason makes it `satisfied`.
6. `proven` is a default obligation for `feature` and `bug`, a pack can set it to `null`, and with `policy.enforce:
   block` a missing `proven` stops `finish` with `conformance_failed`.
7. With `verify.feature_map` set, verify's prompt lists each feature whose Code link a changed path matches, and
   `proven` fails until each one is accounted for. With the key unset, the prompt and `proven` behave as without a
   map.
8. A verify step that ran on Codex marks `cmd:` claims `unchecked`, checks gate lines, and `proven` doesn't fail on
   the unchecked claims.
9. `validate` errors on an absolute or `..` `verify.feature_map`, warns on a missing file, and prints `0 warnings` on
   this pack before and after a human sets the key.
10. `agentflow explain` output for the `python` fixture pack is byte-identical, `ruff` passes, and the portability gate
    passes.
11. `agentflow/prompts/spec_review.md` asks for success criteria as a numbered list under `## Success criteria`,
    `pack_fix.py` has a `Retired` entry for the old line (covered by `test_pack_fix.py`), and `docs/feature-map.md`
    has a `verify-proof` entry that `test_feature_map.py` accepts.

## Out of scope (deferred)

- **Runner-run smoke commands** (proposal §4.2 item 2): the runner running See it work lines itself. Verify runs
  them in V1; a later backlog item.
- **Screenshots and DOM capture** (proposal §4.1): no headless browser in V1.
- **Reading Codex's `exec --json` command events**: Codex stays disabled; its command claims are `unchecked`.
- **The plan's own verification commands** as accounted items: V1 accounts for the spec's numbered criteria and the
  touched features only.
- **A per-call tree record** that would see a Bash command which edits files: V1 orders calls against the edit tools.
- **A signal for unproven claims** (`signals.py`) and a dashboard view of the proof check: the event and the PR body
  carry it in V1.

## Open Questions

None.

**Resolved (2026-12-11, each as recommended)**

- **Q1 — Feature map entry.** A new `verify-proof` feature under `## Shipping`, next to `ship-pr`, with no pointer line
  added to `ship-pr` (decision 10; Project structure). Its surfaces are GitHub (the Verification section's
  proven/unproven marks) and Files (`verify.feature_map`); it is seen working through the `verify_proof` event and
  `proven`'s note; its Code links are `feature_map.py`, `verification.py` and `conformance.py`.
- **Q2 — A spec with no numbered success criteria.** §D stays as written (`numbered: 0`, nothing to account for), and
  the doubt review closes the gap: `agentflow/prompts/spec_review.md:21` is reworded to "success criteria that are
  missing or not a numbered list under `## Success criteria`", with a `Retired` entry in `agentflow/pack_fix.py`
  (decision 11; §D; Success criterion 11).
