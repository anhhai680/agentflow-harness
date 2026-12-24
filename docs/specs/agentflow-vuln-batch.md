# Spec Delta: batch all open alerts into one `vuln` run and one PR

Status: approved (2026-12-24)

Delta to `docs/specs/agentflow-vuln-fix-proposal.md`. Everything not named here is inherited from it and from
`agentflow-vuln-transitive-pin-proposal.md` and `agentflow-issue-191.md`.

## Objective

Today the Backlog shows one card per `(ecosystem, package, manifest)`, and each card becomes its own run and PR. A
repository with ten vulnerable packages means ten triage approvals, ten rounds of verify and CI, ten reviews, and
lockfile conflicts between the PRs. A maintainer wants to start **one** card and get **one** PR that fixes every
fixable alert, tested once.

**Success:** with three vulnerable packages open, the Backlog shows one security card, one Start produces one run, one
triage approval and one PR, and the PR names every alert it fixes and every alert it leaves open, with the reason.

## Current Behavior

- `backlog.sync_alerts` groups alerts by package and manifest (`vuln.group_alerts`); each group is a card
  `alert:<lowest number>`.
- `--alert N` takes alert `N` and its siblings in the same manifest (`vuln.gather_alert`).
- "One run covers one package in one manifest" and "No batching" are decided behaviour in the parent spec. This delta
  replaces both.
- The probe, the pin check, the dependency review, the major-bump rule and the PR section all assume one package.

## New Behavior

### 1. Config

`vuln.batch: true | false`, default `true`. `false` keeps today's cards and runs exactly: one per package and manifest.

It is switchable in the pack config and on the dashboard's Settings page. It ships with that Settings field, a
`validate` check (a bool), a `test_config_edit` case and a playbook §14 line.

### 2. Targets

A **target** is one `(ecosystem, package, manifest)` with its open alerts. A batch run has one or more.
`alert.json` gains `targets: [{ecosystem, package, manifest, severity, ids, alerts, advisories, dependabot_prs}]`; the
top-level `alerts` and `ids` are the unions and `severity` the highest. Every new run writes `targets`, with one entry
for a single-package or `--advisory` run. An `alert.json` without it (a run already in flight) reads as one target.

### 3. Intake: `agentflow run vuln --all-alerts`

- Refuses while another batch run is live or its PR is open, so there is only one batch PR at a time.
- Takes every open Dependabot alert at or above `vuln.min_severity` that has a patched version, across packages,
  manifests and ecosystems.
- Leaves out, each with a warning and a line in the PR: an alert with no patched version, an unreadable alert, a
  manifest that is not a file at `project.fork_from`, and a target another live or open-PR vuln run holds.
- One bad alert never refuses the batch. An empty batch refuses, and leaves no run behind.
- At most 100 alerts (one listing call, as today). When the cap is hit, the run and the PR say so.
- Excludes `--alert` and `--advisory`. `--alert N` keeps its meaning with `vuln.batch` on or off.
- `alert.md` holds every target under `DATA_NOTE`, with each description cut to 2,000 characters so the file stays
  readable.
- Branch: `flow/vuln/batch-<first GHSA id of the lowest alert number>`.

### 4. Backlog

With `vuln.batch: true`, the alert cards become one card, `alert:all`: the highest severity, the counts of alerts and
packages, the manifests, and the open Dependabot PRs. Start runs `--all-alerts`.

- While a batch run is live, the card is "in progress".
- While its PR is open, Start is refused (409). Alerts that arrived later wait: "2 new alerts waiting on PR #N".
- Alerts the run left out (skipped, not reproduced, or excluded at intake) are not ready while that PR is open: the
  card shows "1 left open by run X".
- Once the PR is merged or closed, every alert still open counts again. A failed, cancelled or archived run holds
  nothing.
- The refresh reads the PR's state through `forge.py`. A read that fails keeps the hold.
- `--alert N` is still there for anything urgent.
- When nothing left has a patched version, the card reads "no fix yet" and Start is refused (409).

### 5. The probe proves each target

This is the change with the most risk. Today `advisory_present` passes when **one** id matches. Over a batch, a probe
that scans only one ecosystem would name one package, then report the others "cleared" without ever having seen them.

- `advisory_present` is judged **per target**. A target none of whose ids the probe names is **not reproduced**: it
  leaves the run (`target_dropped` event, with the reason), and the PR lists it as left open.
- The run stops with `advisory_not_reproduced` only when no target reproduces.
- `advisory_cleared` requires that no id of any **kept** target is named. Conformance uses the same kept set.
- Limit: an advisory id shared by two targets cannot tell them apart. The PR review checks the lockfile versions, as
  today.

### 6. Triage, approval and skipping

- Triage reports one entry per target: the fields it reports today, plus `package`, `manifest` and an optional `skip`
  reason (no safe upgrade path). `triage.md` has one block per target.
- A target with no matching entry counts as a major bump.
- A `skip` removes the target from the run only when a **person** approves the triage. A triage with any skip is never
  auto-approved, so a model cannot shrink the batch on its own. Skipping every target stops the run.

### 7. Patch, major bumps, review

- One `patch` step upgrades every kept target and makes one commit. The fix loop is unchanged.
- If **any** target is a major bump, the whole run takes the plan-to-review path of issue #191 and is never
  auto-merged.
- `vuln_review` checks each target, and checks that nothing was upgraded that no target needs.
- The transitive pin check runs for each npm target. One refusal refuses the step.
- `vuln.dependency_review` requires the compare to show a change to every kept package.

### 8. PR

The Security advisory section has a line per target (package, manifest, severity, versions, ids, alert links), then
`Left open:` with each excluded alert and its reason, then the probe, pin and review lines.

## Commands

```bash
agentflow run vuln --all-alerts [--dry-run]
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_vuln_batch.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
```

The full suite runs in CI only.

## Project Structure

- New: `agentflow/vuln_batch.py` (pure: targets, batch selection, per-target probe verdict, PR lines) and
  `agentflow/tests/test_vuln_batch.py`. `vuln.py` and `backlog.py` are over 1,000 lines and may not grow, so new logic
  goes in new modules and lines move out of those two as needed.
- Changed: `vuln.py`, `vuln_policy.py`, `vuln_bump.py`, `intake.py`, `flow.py`, `pipeline.py`, `flow_control.py`,
  `bug_eval.py`, `conformance.py`, `pin_lane.py`, `backlog.py`, `dashboard_ui/board.js`, `config_validate.py`,
  `config_edit.py`, `defaults/config.yaml`, the `vuln_*.md` prompts, `skills/agentflow-patch/SKILL.md`.
- Docs: `docs/feature-map.md` (`vuln-lane`), playbook §10 and §14, `ARCHITECTURES.md`, `CHANGELOG.md`, a version bump.
- Reworded engine prompt text gets a `Retired` entry in `pack_fix.py`.

## Code Style

Rules are pure and fail closed, as in `vuln_bump.py`:

```python
def reproduced(targets: Sequence[Target], matched: Collection[str]) -> tuple[list[Target], list[Target]]:
    """(kept, dropped): a target stays only when the probe named at least one of its own ids."""
    kept = [t for t in targets if set(t.ids) & set(matched)]
    return kept, [t for t in targets if t not in kept]
```

## Testing Strategy

pytest with `tests/bin/gh` and `fake_agent.py`; no real model or GitHub.

- Unit: selection and exclusions, per-target verdict, major-bump OR, the holder rules (PR open, merged, closed, unreadable),
  PR lines.
- End to end: two packages go red, patch, cleared, one PR; one target not reproduced; a `skip` under an `auto`
  approval ramp still asks; a patch that fixes only one of two targets fails the fix loop.
- `vuln.batch: false` keeps the existing vuln and Backlog tests passing unchanged.
- The golden `fixtures/explain/*.txt` stay byte-identical.

## Success Criteria

1. Three vulnerable packages give one card, one run, one triage approval and one PR.
2. No alert is shown as fixed unless the probe named its target before the patch and not after.
3. Every open alert at or above the floor, within the cap, is either fixed by the PR or listed as left open.
4. With `vuln.batch: false`, cards, branches and PR text are as today.
5. `validate` prints `0 warnings`; ruff, the `portability` gate and CI pass.

## Boundaries

Inherited, plus:

- **Always:** prove each target with the probe; name every alert left out.
- **Ask first (a stop for a person):** skipping a target.
- **Never:** let a model remove a target without a person; mark an alert fixed that the probe never named; touch a
  Dependabot PR.

This work touches `intake.py` and `config`, so plan and review it with `security-and-hardening` and `security-auditor`.

## Out of Scope (Deferred)

- Choosing alerts by checkbox on the card: use `--alert N` or `vuln.batch: false`.
- Splitting major bumps into a second run: more runs and PRs, which this delta exists to avoid.
- Batching over 100 alerts: run again after the first PR.
- Adding later alerts to an already open batch PR.
- `--advisory` batches.
- Dropping a package mid-patch: a failed patch stops the run. Add a command if this happens often.
- One card per ecosystem.

## Open Questions

None.

**Resolved (grilling, 2026-12-24)**
- Batching is on by default, with `vuln.batch` in the pack config and on the Settings page.
- One run covers every ecosystem and manifest.
- One major bump puts the whole batch on the plan-to-review path, and a person merges the PR.
- A kept target the patch cannot clear stops the whole run. Packages are skipped only at triage approval.
- A target the probe does not reproduce is left out, listed in the PR, and the run goes on.
- Left-out alerts and new alerts both wait until the batch PR is merged or closed.
