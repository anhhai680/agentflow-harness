# Proposal: file each unresolved medium or high code-review finding as a GitHub issue instead of stopping for a human

Status: proposed

**Depends on:** none

Source: GitHub issue #81, plus a person's answers to nine follow-up questions (q1–q9, all answered A, recorded under
"Decided behaviour" below). This proposal is the spec. Every claim about today's code was checked on the branch at
`489d252`.

## Objective

Today, when the code review of a run (a plan task's review, or the `verify` or `review` phase) still finds a
`medium` or `high` problem after the refine rounds, the run either stops for a person (`autonomy.residual_findings:
human`, the engine default) or, for `medium` only, writes the finding into the PR body and goes on (`carry`). A stop
holds the whole run, its Backlog item and its claim for one person's click. Carrying leaves the finding as PR text
that is easy to lose once the PR merges.

This change adds a third mode, `autonomy.residual_findings: issue`, and makes it the engine default. In `issue` mode
the runner still tries to resolve every finding first (the refine rounds, the per-task fix round, the resolver). What
is left, if it is `medium` or `high`, is recorded as pending; once `finish` has opened the PR, the runner files **one
GitHub issue per finding**, links each issue from the PR body, and the run goes on. A finding it can't file stops the
run in `ship`, before the PR is marked ready, as a new `finding_untracked` stop.

**User:** a maintainer who runs agentflow unattended (the queue, the Backlog) and wants a run to finish with its
leftover review findings tracked as work items, instead of stopping for a person or burying them in a PR body.

**The one hard rule:** a finding is never dropped. It is fixed, filed as an issue that the PR links, or held for a
person (a stop). It never becomes untracked PR text without a person's approval.

### Today (checked on the branch)

1. `_Loop.settle` (`pipeline.py:607-658`) settles a `needs_approval: false` phase. It collects `phase_findings`
   (`autonomy.py:134`), emits `step_findings`, and picks the blocking ones (`autonomy.blocking_of`, the engine floor
   `FLOOR_BLOCKING = (critical, high, medium)`, `config.py:80`). With nothing blocking it approves; with rounds left
   (`autonomy.finding_rounds < round_limit`, default 2) it opens a refine round; otherwise, when
   `autonomy.carries(cfg, blocking)` (`autonomy.py:168`) holds, it emits `findings_carried` and
   `phase_approved(by="runner", carried=N)` (`pipeline.py:651`); otherwise it raises the phase approval for a person.
2. `autonomy.residual_mode` (`autonomy.py:161`) reads `autonomy.residual_findings`, one of `RESIDUAL_MODES =
   ("human", "carry")` (`config.py:66`); an invalid value reads as `human`. `carries` holds only when every blocking
   finding is in `CARRY_SEVERITIES = ("medium",)` (`autonomy.py:158`). `validate` errors on any other value
   (`config.py:3443-3446`), and the Settings page edits it as an enum (`config_edit.py:236-237`). The engine default is
   `human` (`defaults/config.yaml:226-240`); this repository's pack sets `carry` (`.agentflow/config.yaml:168`).
3. A plan task's review (`FeatureLane._review_task`, `feature_lane.py:955-992`) runs round 1, a fix round and round 2.
   If round 2 still blocks, `_unresolved_approver` (`feature_lane.py:1163`) asks the resolver. With no resolver
   approval it raises `review_unresolved` (`_raise_unresolved`, `feature_lane.py:994`) for a person; with one it runs
   round 3, and a round 3 that still blocks after a runner approval raises `review_unresolved` again. The residual mode
   plays no part in the per-task review.
4. `finish` (`FeatureLane.run_finish`, `feature_lane.py:1341-1412`) syncs, runs the conformance audit
   (`feature_lane.py:1384`), writes the PR body (`write_pr_body`, `feature_lane.py:1519`), pushes, opens the draft PR
   or updates its body, emits `pr_opened` or `pr_updated`, and calls `issue_status.link` and `confirm_mergeable`. A
   re-entry that finds its own `pr_opened`/`pr_updated` only calls `link` and finishes.
5. The PR body's "Findings left open" section (`feature_lane.py:1843`) comes from `_open_findings`
   (`feature_lane.py:1646`): the last round of every review in `state["reviews"]` and every `step_findings`, each as
   `autonomy.finding_line` text (`- [sev] file:line: text`, `autonomy.py:116`). It links nothing.
6. The `ci` step (`ci_lane.run_ci`, `ci_lane.py:103`) waits for CI, then `_ready` (`ci_lane.py:366`) rewrites the PR
   body, runs `gh pr ready` and emits `pr_marked_ready`.
7. `issue_status.py` is today's only code that writes GitHub issues. It never stops a run: a `GhError` or `OSError` is
   an `issue_status_failed` event. Every call goes through `gitops._gh` (an argv list, no shell), a missing label is
   created with `gh label create` (`_add_label`, `issue_status.py:53`), and a body is written to the run dir with
   `safeio.write_text` and passed with `--body-file`.
8. The conformance audit (`conformance._step`, `conformance.py:152-174`) counts a step obligation with blocking
   findings as met only when a person (`by != "runner"`) approved the phase after them. A carried finding therefore
   misses `verified`/`reviewed`, `conformance_checked.passed` is false, and `ci.auto_merge` skips the merge with reason
   `conformance` (`auto_merge.py`). With `policy.enforce: block`, `finish` stops as `conformance_failed`.
9. `config.NEVER_RESOLVED` (`config.py:231-235`) lists the stop kinds the resolver never takes. `config.NEVER_AUTO =
   ("goal",)` (`config.py:69`) lists **phases** whose approval is always a person's; the approval ramp covers phase
   approvals only, never a stop.
10. The default `issues.lane_labels` is `{bug: bug}` (`defaults/config.yaml:128-134`), which maps a GitHub label to the
    lane an issue synced into the Backlog runs in.

### Decided behaviour

These were settled by a person (questions q1–q9, all answered A). They are not open.

- **q1, the switch.** `autonomy.residual_findings` gains a third value: `human | carry | issue`. `issue` becomes the
  engine default. `human` keeps today's stop (the issue's "approve" option); `carry` keeps today's behaviour. This
  repository's pack moves from `carry` to `issue` (a person's edit, see Boundaries).
- **q2, granularity.** One issue per finding.
- **q3, severities.** `medium` and `high` findings become issues. A `critical` finding, or a blocking finding whose
  severity is unknown or empty, still stops for a person, exactly as in `human` mode.
- **q4, per-task review.** The per-task review files issues too. Once the fix round, the re-review and the resolver's
  look are spent, the eligible findings are queued, the task commits with the findings listed in its commit body, and
  the run goes on.
- **q5, scope.** Code findings only: the per-task review and every phase `_Loop.settle` settles (`verify` and
  `review`). The define and plan doubt reviews (`doubt.py`) keep their stops and their reconcile rounds unchanged.
- **q6, when to file.** The findings are recorded as pending when they are settled. In `ship`, after `finish` has
  opened the draft PR and before the `ci` step marks it ready, the runner files the issues with the PR's link, then
  rewrites the PR body's "Findings left open" to link them.
- **q7, filing fails.** A new stop kind, `finding_untracked`, raised in `ship` before the PR is marked ready. It lists
  the findings not filed. The resolver never takes it (it joins `config.NEVER_RESOLVED`; the issue said
  `NEVER_AUTO`, but that list holds phases, so `NEVER_RESOLVED` is where a stop kind goes). Approving it ships the
  unfiled findings as PR text; `retry` files again.
- **q8, untrusted text and security.** The runner never files an issue for a `vuln` lane run, or for a run whose
  security overlay is active (`overlays.security_path`): those fall back to `human`. Every other issue quotes the
  finding's text as data, with length caps and no @-mentions.
- **q9, labels.** Fixed engine label names: `agentflow:review-finding` and `severity:<level>`, each created once with
  `gh label create` when GitHub doesn't have it. A label failure is an event and the issue is still filed (with the
  labels that exist). The default `issues.lane_labels` gains `agentflow:review-finding: bug`, so a synced finding runs
  in the bug lane. `issues.sync_label` is unchanged.

### Acceptance criteria

1. With `residual_findings: issue`, a `medium` or `high` finding that a refine round, the fix round or the resolver
   fixes opens no issue.
2. With `residual_findings: issue`, a `verify` or `review` phase whose remaining blocking findings are all `medium` or
   `high` is approved by the runner (`phase_approved` with `by: "runner"` and `queued: N`) after a
   `findings_queued` event, and the run goes on with no person.
3. With `residual_findings: issue`, a plan task whose review still blocks after the fix round and the resolver's look,
   with only `medium`/`high` findings, queues them, commits with them listed in its commit body, and the run goes on;
   no `review_unresolved` is raised.
4. A `critical` finding, or a blocking finding with an unknown or empty severity, still raises the phase approval or
   `review_unresolved`, whatever the mode.
5. A `vuln` lane run, or a run with the security overlay active, never files an issue: in `issue` mode it behaves as
   `human`.
6. In `ship`, after `finish` opens the draft PR, the runner files one issue per queued finding with
   `gh issue create`, emits `finding_issue_opened` per issue, and rewrites the PR body so that each finding in
   "Findings left open" links its issue. Filing happens before the `ci` step marks the PR ready.
7. Filing is idempotent per run id plus finding digest: a re-entry of `finish` (a resume, a `retry`) files only the
   findings with no `finding_issue_opened` event for their digest.
8. A `gh` failure while filing emits `finding_issue_failed` and stops the run as `finding_untracked`, listing the
   unfiled findings. The resolver never takes it. `approve` ships them as PR text and the run goes on; `retry` files
   again.
9. A label failure emits `finding_label_failed`; the issue is still filed.
10. Non-blocking findings (`minor`, `low`, `info`, `nit`) stay PR text, as today, and open no issue.
11. The issue body quotes the finding's text as data: capped in length, with every `@` neutralized so it mentions
    no one, inside a fenced block. The title is built from the severity, the path and a capped, single-line excerpt.
12. `residual_findings: human` and `carry` behave exactly as today.
13. The tests use the fake `gh` (`tests/bin/gh`) and `fake_agent.py`; no test calls GitHub or a model. The golden files
    `agentflow/tests/fixtures/explain/*.txt` are byte-identical.
14. The playbook (§8, where HITL lives; the issue said §7) documents the mode and the `finding_untracked` stop, §14
    documents the key's new value, and `CHANGELOG.md` has the line.

## Tech Stack

Python 3.12+, stdlib + `pyyaml>=6` (the engine's only dependency; nothing new). GitHub through the `gh` CLI, called
only by `gitops._gh`. Tests with `pytest`, the scripted `fake_agent.py` and the fake `tests/bin/gh`.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_finding_issues.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_autonomy.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q   # full suite, before finishing
uvx ruff@0.17.4 check .
bin/agentflow validate          # must print "0 warnings"
```

## Project Structure

| File | Change |
|---|---|
| `agentflow/finding_issues.py` (new) | The pure rules, reading no file and no clock: `eligible(cfg, lane, security, finding)` (`medium`/`high` only; never for the `vuln` lane or the security overlay), `digest(run_id, finding)` (a stable hash of the run id, the step key, severity, path, line and whitespace-normalized text), `title(finding)`, `body(finding, ctx)` (text quoted as data, capped, `@` neutralized), `labels(finding)`, `create_argv(...)`, and `pending(events)` (the queued findings that have no `finding_issue_opened` for their digest). |
| `agentflow/finding_issue_lane.py` (new) | An `Executor` mixin, the I/O half: `file_findings()` called from `run_finish`, which creates the labels once, writes each body with `safeio.write_text` and runs `gh issue create --body-file`, emitting `finding_issue_opened`, `finding_label_failed` or `finding_issue_failed`, then raises `finding_untracked` when any finding stays unfiled. Every `gh` call goes through `gitops._gh`, as `issue_status.py` does. |
| `agentflow/autonomy.py` | `residual_mode` accepts `issue`; a new `queues(cfg, lane, security, blocking)` holds when the mode is `issue` and every blocking finding is eligible. The module docstring describes the mode. |
| `agentflow/pipeline.py` | `_Loop.settle`: a `queues` branch beside the `carries` branch emits `findings_queued(phase, findings)` and `phase_approved(by="runner", queued=N)`, then hands off. |
| `agentflow/feature_lane.py` | `_review_task`: where `review_unresolved` would be raised for a person (round 2 with no resolver approval, or round 3 after a runner approval), `queues` makes it emit `findings_queued(key, findings)` and return done. `_commit_task` lists the queued findings in the commit body. `run_finish` calls `file_findings()` after `link`/`confirm_mergeable` and in its re-entry branch. `_open_findings` links each finding to its issue by digest. |
| `agentflow/lanes.py` | The `Executor` gains the new mixin. |
| `agentflow/config.py` | `RESIDUAL_MODES = ("human", "carry", "issue")`; `finding_untracked` joins `NEVER_RESOLVED`; `validate` accepts the new value. |
| `agentflow/config_edit.py` | The enum field's label is reworded ("Medium and high findings left after the rounds"); its options come from `RESIDUAL_MODES`. |
| `agentflow/defaults/config.yaml` | `autonomy.residual_findings: issue`; `issues.lane_labels` gains `"agentflow:review-finding": bug`. |
| `agentflow/auto_merge.py` | A `findings_filed` skip reason joins `SKIP_REASONS`: `eligibility` returns it when the run has a `findings_queued` event, whatever the audit says (Resolved 2). `conformance.py` is unchanged (Resolved 1). |
| `agentflow/hitl.py` | The `finding_untracked` way-on text (approve ships the findings as PR text; retry files again), beside `review_unresolved`'s. |
| `agentflow/state.py` | Reduces `findings_queued` and `finding_issue_opened` so the views and the PR body read them. |
| `agentflow/signals.py` | A `findings_filed` signal (count per run). |
| `agentflow/tests/bin/gh` | Answers `issue create` (prints an issue URL) and `label create`, with a scripted failure. |
| `agentflow/tests/test_finding_issues.py` (new) | The pure rules and the mixin's behaviour (below). |
| `agentflow/tests/test_autonomy.py`, `test_config_edit.py`, `test_pipeline*.py`, `test_feature_lane*.py` | The settle branch, the per-task branch, the Settings field, `human`/`carry` unchanged. |
| `docs/agentflow-playbook.md` | §8: the mode, the `finding_untracked` stop and its way on; §14: the key's line lists `issue` and its default; the `issues.lane_labels` line names the new default label. |
| `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | The `[Unreleased]` line and the version bump (the build's last commit, per CLAUDE.md). |
| `CLAUDE.md`, `ARCHITECTURES.md` | One line each naming `finding_issues.py`/`finding_issue_lane.py` in the module map. |

## Design

### Settling a finding

A finding goes through the same path as today until the last point where the runner would raise a stop for a person.
There, in `issue` mode, `autonomy.queues` decides:

```
queues(cfg, lane, security, blocking) =
    residual_mode(cfg) == "issue"
    and lane != "vuln" and not security
    and blocking is not empty
    and every finding in blocking has severity in ("medium", "high")
```

When it holds, the runner emits `findings_queued` with the findings (each with its `digest`), approves as the runner,
and goes on. When it doesn't, the run behaves as `human` mode: the phase approval or `review_unresolved` is raised for
a person. `carry` mode keeps its own branch, unchanged.

`security` is `overlays.security_path(cfg, ctx)` at settle time, and is evaluated again at filing time (below), since a
later task may touch a security path.

### Filing

`run_finish` calls `file_findings()` after the PR is open (both the first pass and the re-entry branch):

1. Read `pending(events)`: every queued finding whose digest has no `finding_issue_opened`. If the run is now a
   `vuln` run or its security overlay is active, raise `finding_untracked` with all of them instead of filing.
2. Ensure the labels exist, once per run: `gh label create agentflow:review-finding` and `severity:<level>` for each
   level present, treating "already exists" as success. A failure emits `finding_label_failed` and filing goes on
   without that label.
3. For each pending finding: render the body, write it to `<run dir>/finding-issues/<digest>.md` with
   `safeio.write_text`, run `gh issue create --title <title> --body-file <path> --label ...`, and parse the issue URL
   from stdout (it must match `https://github.com/<owner>/<repo>/issues/<n>`; anything else is a failure). Emit
   `finding_issue_opened(digest, issue, url, key, severity)`. A `GhError`, `OSError` or `ValueError` emits
   `finding_issue_failed(digest, error)` (error capped at 300 characters) and filing continues with the next finding.
4. Rewrite the PR body (`update_pr_body(write_pr_body())`), so that "Findings left open" links the filed issues.
5. If any finding stayed unfiled, raise `finding_untracked`, listing those findings with `finding_line`. `approve`
   records a person's approval and `finish` goes on with them as PR text; `retry` re-enters `finish`, which files only
   what is still pending.

Filing stays after the push and the PR, so under `policy.enforce: block` the order is audit, push, PR, filing. The audit
stops the run with `conformance_failed` before any issue is filed (Resolved 1); the queued findings then live in the
run's events and on the approval page. A person's approval of that stop lets `finish` push and open the PR, and
`file_findings()` then files them as above. A `retry` of the review step would only queue the same findings again
(Resolved 4).

The `ci` step's `_ready` rewrites the body again before `gh pr ready`, so the links survive.

### The issue

- **Title:** `[agentflow] <severity> finding: <path>:<line>`, plus a single-line excerpt of the text, capped at 80
  characters.
- **Body:** the severity, `file:line`, the step key, the run id, the PR link, the source issue or Backlog item, and the
  number of fix attempts, as engine-written lines; then the finding's text inside a fenced block, capped at 4,000
  characters, with each `@` replaced by `@​` (or an equivalent that GitHub does not turn into a mention) and any
  run of backticks long enough to close the fence shortened. Nothing in the body is a command or a link built from
  the finding's text.
- **Labels:** `agentflow:review-finding` and `severity:<level>`.

The run id and digest are written into the body as a hidden marker (`<!-- agentflow-finding: <run id> <digest> -->`)
for a person searching GitHub; idempotency itself rests on the run's own events, never on searching GitHub.

### Events

| Event | Fields | Meaning |
|---|---|---|
| `findings_queued` | `phase` or `key`, `findings` (each with `digest`) | Findings settled as pending issues. |
| `finding_issue_opened` | `digest`, `issue`, `url`, `key`, `severity` | One issue filed. |
| `finding_issue_failed` | `digest`, `error` | One filing attempt failed. |
| `finding_label_failed` | `label`, `error` | A label could not be created. |

### Conformance and auto-merge

A queued finding is approved by the runner, never by a person, so the conformance audit is unchanged and treats it as it
treats a carried one today: the `verified` or `reviewed` obligation is reported missed (Resolved 1). With
`policy.enforce: block` the run stops with `conformance_failed` at `finish`, which a person may approve (it is in
`auto_merge.HUMAN_OVERRIDE_STOPS`). `ci.auto_merge` skips the merge with reason `conformance`, and also with the new
explicit reason `findings_filed` whenever the run has a `findings_queued` event, so the skip survives any later change
to the audit (Resolved 2).

## Code Style

Follow `issue_status.py`: a pure module beside a thin I/O half, an argv list per `gh` call, every GitHub failure an
event.

```python
def eligible(lane: str, security: bool, finding: dict) -> bool:
    """True when a leftover finding may become a GitHub issue: medium or high, and never in a vuln or security run."""
    if lane == "vuln" or security:
        return False
    return str(finding.get("severity") or "").lower() in FILED_SEVERITIES
```

- Constants in capitals at the top: `FILED_SEVERITIES = ("medium", "high")`, `LABEL = "agentflow:review-finding"`,
  `TEXT_CAP`, `TITLE_CAP`.
- No project names (`test_portability.py`).
- Docstrings say what a function returns or decides, in one or two sentences.

## Testing Strategy

`pytest`, in `agentflow/tests/`, with the fixture packs and the fake `gh`; no network, no model.

- **Unit (`test_finding_issues.py`):** `eligible` per severity, lane and security flag; `digest` is stable and
  changes with each field; `title` and `body` cap the text, neutralize `@`, keep a closing fence from escaping, and
  carry the run id, step key, PR link and source; `labels`; `create_argv`; `pending` skips a filed digest.
- **Settle (`test_pipeline`/`test_autonomy`):** in `issue` mode a `verify` phase with leftover `medium`/`high`
  findings emits `findings_queued` and a runner approval; a `critical` or unknown severity raises the approval; a
  `vuln` run and a security-overlay run raise it; `human` and `carry` behave as today.
- **Per-task (`test_feature_lane`):** with the fake agent's review blocking on round 2 and no resolver approval, the
  task queues its findings, commits with them in its body and the run goes on; with a `critical` it raises
  `review_unresolved`.
- **Filing:** the fake `gh` files each finding once, `finding_issue_opened` per finding, the PR body links them, a
  re-entry files nothing new; a scripted `issue create` failure emits `finding_issue_failed` and raises
  `finding_untracked`; `approve` goes on with PR text; `retry` files the rest; a `label create` failure emits
  `finding_label_failed` and still files.
- **Config:** `validate` accepts `issue` and still refuses an unknown value; a `test_config_edit.py` case for the enum
  field; the default is `issue`.
- **Goldens:** `agentflow/tests/fixtures/explain/*.txt` unchanged (`explain` prints no residual mode today; if a
  change would alter them, the change is wrong).

## Boundaries

- **Always:** resolve first and file only what is left; file through `gitops._gh` with an argv list and a body file;
  record every GitHub failure as an event; keep `human` and `carry` byte-for-byte as today; run ruff and the touched
  tests.
- **Ask first:** changing the conformance audit or `auto_merge.py`'s skip rules beyond the `findings_filed` reason
  decided in Resolved 2; renaming an event, stop kind, signal or module after the build starts (Resolved 3); filing for any phase other than the
  per-task review, `verify` and `review`; filing `critical` findings.
- **Never:** let a run edit `.agentflow/**` (moving this repository's pack from `carry` to `issue`, and raising its
  `engine:` range to the new version, are a person's edits outside the run); file an issue for a `vuln` run or a
  security-overlay run; put a finding's text into an argv, a title link or a mention; change the doubt reviews; change
  the explain goldens; add a dependency.

## Success Criteria

- Every acceptance criterion above has a test that fails before the change and passes after it.
- A fixture run in `issue` mode with a leftover `medium` finding ends with a PR whose "Findings left open" links an
  issue the fake `gh` recorded, and no human stop.
- `bin/agentflow validate` prints "0 warnings"; `uvx ruff@0.17.4 check .` prints "All checks passed!"; the full suite
  passes; `test_packaging.py` passes after the version bump.

## Open Questions

None.

## Resolved

**Resolved (2026-12-02, each as recommended)**

- **Q1 — Conformance for a filed finding.** Keep the audit unchanged (option A): a finding filed as an issue is approved
  by the runner, so `verified`/`reviewed` is reported missed as for `carry`, the gap stays visible on the PR, and only
  a person clears blocking findings (Design > Conformance and auto-merge; Project Structure lists no `conformance.py`
  change).
- **Q2 — Auto-merge with filed findings.** Add the explicit `findings_filed` skip reason to `auto_merge.SKIP_REASONS`
  (option A), returned by `eligibility` when the run has a `findings_queued` event (Design > Conformance and
  auto-merge; Project Structure; Boundaries).
- **Q3 — Event, stop and file names.** Adopt the proposed names as written (option A): `findings_queued`,
  `finding_issue_opened`, `finding_issue_failed`, `finding_label_failed`, `finding_untracked`, `findings_filed`,
  `finding_issues.py`, `finding_issue_lane.py`. The plan may rename one only before the build starts, never after
  (they are persisted in `events.jsonl`; Boundaries).
- **Q4 — `block` mode ordering.** Keep the order audit, push, PR, filing (option A): filing needs the PR link, a
  `conformance_failed` stop shows the queued findings on the approval page, and approving it files them after the PR
  opens (Design > Filing; the playbook's §8 text says so).
