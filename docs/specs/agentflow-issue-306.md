# Spec: Vuln lane: small security fixes take the short path — V1

Status: proposed

**Depends on:** none

Module `issue-306`, from GitHub issue #306. The issue asks for two specs. This one holds its parts 1–3, which change only
the vuln lane. [`agentflow-issue-306-all-lanes.md`](../proposals/agentflow-issue-306-all-lanes.md) ("the all-lanes spec")
holds parts 4–6, which change every lane. One plan builds both, parts 1–3 first, in one PR (D1).

**Read both before approving this one.** The runner's approval check reads only this file's status line, so approving it
lets the run plan and build both. The second spec is in `docs/proposals/` because `validate` warns about a file in
`docs/specs/` that no backlog item names.

It amends [`agentflow-issue-191.md`](agentflow-issue-191.md) (the path of a major bump),
[`agentflow-issue-266.md`](agentflow-issue-266.md) and
[`agentflow-vuln-transitive-pin-proposal.md`](agentflow-vuln-transitive-pin-proposal.md) (the pin). **Where they differ,
this spec wins.** Line numbers are from `3ff4954b`. D1–D6 are the answers to the idea questions; D7–D20 were settled in the
idea step or derived from the issue and the code.

In short:

- A major bump of a package that is both development-only and transitive takes the short path: no plan, plan review,
  per-task review or branch review. Every other major keeps the full path.
- `vuln.major_path: full` restores today's behaviour.
- A full-path plan has one task for all patch and minor targets, and one per major package.
- With pnpm, `resolutions` must hold every override of `pnpm-workspace.yaml`. A partial copy is refused before the push.
- With npm, `overrides` and `resolutions` must give the target the same version.
- No major bump gets closer to an automatic merge.

## Objective

**The problem.** One batch run took 145 minutes and $5.98. AI work was 22 of those minutes, but most of its cost: plan and
plan review $1.41, task builds $1.15, task reviews $0.60, branch review $0.34. One major bump puts the whole batch on the
full path, even when the package is a build tool's own dependency that never ships. The plan then has one task per target,
so a set of lockfile bumps costs one build and one review each.

The same run's PR failed CI. The fix wrote `resolutions` with only its own pin. In the issue's replay, pnpm 10 then took
`resolutions` in place of the workspace's `overrides`, and the frozen install failed with
`ERR_PNPM_LOCKFILE_CONFIG_MISMATCH`. The pin check passed, because it never reads `pnpm-workspace.yaml`.

**Who it is for.** An operator who runs `agentflow run vuln`, and the person who approves its triage.

**Success** is a small security fix that costs one patch session and one review, with every safety check still in place, and
a pnpm fix whose frozen install works on the first push.

## Current behaviour

- `vuln_bump.from_events` (`vuln_bump.py:89`) gives one verdict, `major` or not. Two callers use it: the `major_bump`
  condition (`conditions.py:416`), which picks the path, and `auto_merge.py:96`, which refuses to merge a major.
- `major_bump` turns on `vuln_plan`, `vuln_plan_reconcile`, `vuln_plan_review`, `vuln_build`, `advisory_green` and
  `vuln_branch_review`, turns off `patch`, and applies the obligations `vuln_plan_approved` and `vuln_branch_reviewed`.
- `vuln.parse_alert` (`vuln.py:138`) drops the alert's `dependency.scope` and `dependency.relationship`.
- `transitive_pin._judge` (`transitive_pin.py:280`) refuses an added or changed entry of any package that is not a target.
  So a fix that copied the workspace's overrides would be refused today.

## Part 1: the path follows the risk

### 1.1 The alert's fields

`Alert` and `vuln_batch.Target` gain two strings, written to each target row of `alert.json`:

| Field | Source | Accepted values |
|---|---|---|
| `scope` | `dependency.scope` | `development`, `runtime` |
| `relationship` | `dependency.relationship` | `direct`, `transitive`, `unknown`, `inconclusive` |

Any other value, or a missing one, becomes `""`. A target covers several alerts: a value counts only when **every** alert of
the target gives the same one, else it is `""`. A row with no such key (an `alert.json` from an older engine) reads as `""`.
A `--advisory` run has no alert, so both are `""`.

`flow_control._triage_of` copies both fields from `alert.json` into the `targets` rows of the `triage_rendered` event. The
verdict then reads only the run's own event log, as today, and never a file an agent can write.

### 1.2 The verdict

`vuln_bump.py` stays the one home of the verdict and gains one pure function beside `from_events`, which doesn't change:

```python
@dataclass(frozen=True)
class PathVerdict:
    full: bool
    reason: str

def path_from_events(events: list[dict], major_path: str) -> PathVerdict | None:
    """Which path the run takes, or None before triage."""
```

The rules, for each target that no person approved to skip:

1. `assess(facts)` says not major → the target allows the short path, as today.
2. It is major and `major_path` is `full` → full path.
3. It is major and its `current_version` or `target_version` doesn't parse → full path.
4. It is major, `scope` is `development` and `relationship` is `transitive` → the target allows the short path.
5. Anything else → full path.

One full-path target puts the whole batch on the full path. An event with no `targets` rows, or a row that can't be read,
follows rule 5 when its facts are major. No model output takes part except the triage facts `assess` already reads, and a
`major` label still counts: it can add scrutiny, never remove it.

`reason` is one line, built as `assess` builds its own (quoted and cut values), for example
`"major bump of a development, transitive package"` or `"major bump: scope 'runtime', relationship 'transitive'"`.

### 1.3 The condition

The condition stays `major_bump` and its check stays `vuln_major_bump`. Only its answer changes: it is now
`path_from_events(...).full`, "a major bump that needs the full path". So no step, obligation, pack or golden file changes.
`ARCHITECTURES.md` and the check's docstring say what the name now means.

`auto_merge.py:96` keeps `from_events`. A major on the short path is still a major there, and is refused.

The setting is read each time the condition is evaluated. If a person changes `by_risk` to `full` after a short-path patch,
the audit at `finish` asks for a plan approval the run doesn't have, and stops. That is safe, and the playbook says so.

### 1.4 What the short path keeps

| Kept | Dropped |
|---|---|
| The triage and its approval, which still approves the major bump | The plan, its review and its approval |
| `advisory_red`, and the probe after the patch | Per-task builds and reviews |
| The pin check, with a consolidation's required pin | The branch review |
| The build gates, `verify`, `vuln_review`, the dependency review, the audit at `finish` | |

A consolidation (issue 299) can now reach `vuln_patch.md`. Which bumps need a pin doesn't change.

**What the approver sees.** `triage.md` and the approval page get one line under the rows of each major target, and one for
the run: `Path: short (major bump of a development, transitive package)` or `Path: full (<reason>)`. The runner writes it.

### 1.5 The setting

`vuln.major_path`, in `defaults/config.yaml` and `VulnPolicy`:

| Value | Meaning |
|---|---|
| `by_risk` (default) | Section 1.2 |
| `full` | Every major takes the full path, as before this change |

`vuln_policy.py` holds the values beside `PIN_MODES`. `validate` refuses any other value, and warns when a layer other than
the engine sets the key and `vuln` is not in `lanes`, as it does for `vuln.transitive_pin`.

## Part 2: one task per kind of bump

A prompt change, checked by the plan review. The runner parses nothing new.

- **`vuln_plan.md`.** With more than one target, the plan has:
  - one task for **all** targets whose bump is patch or minor, across manifests and ecosystems;
  - one task per **major package**, covering every manifest that has it;
  - then the tasks for breaking call sites, as today.
- A target that `triage.md` marks `Skip:` is in no task. "Major" is what `triage.md` shows, and a target with no triage entry
  counts as major.
- Each grouped task lists its targets. Its text says, for each of them: if `targets.md` lists the target under
  `## Left out`, change nothing for it; if every target of the task is left out, change nothing and finish as done.
- **`vuln_plan_review.md`.** The review looks for: a target in no upgrade task or in two, a skipped target in one, patch and
  minor targets split over several tasks, a major package split by manifest or sharing a task with another package, and a
  task without the sentence above.
- **`skills/agentflow-patch/SKILL.md`** says the same in its planning line.

A plan of three tasks or fewer already uses the existing `small_plan` route. Nothing is added for it.

## Part 3: `resolutions` stays required, and must be complete

### 3.1 What is checked

`vuln.transitive_pin: "off"` turns all of part 3 off, as it does the pin. Otherwise, at each moment the pin check runs, the
runner also checks each **folder** that holds an npm target (direct dependencies and majors included):

| Folder | Condition | Rule |
|---|---|---|
| has `pnpm-workspace.yaml` | `package.json` has a non-empty `resolutions` | every key of the workspace file's `overrides` is in `resolutions`, with the same value |
| has `pnpm-workspace.yaml` | an override key names a target of this run | its value is the exact target version, in both files |
| any npm-family folder | `overrides` in `package.json` has an entry for a target, new or changed on this branch | `resolutions` has the target too, at the same version |
| any npm-family folder | that entry is unchanged and `resolutions` has the target | the two versions are equal |

- **One way only.** `resolutions` may hold entries the workspace file lacks.
- **Same key, same value.** Both are compared as text, exactly. `semver@^6.0.0` and `semver` are two keys.
- **A partial copy on the base is refused too** (D4). The reason names each missing key (the first 10, then a count), so the
  fix session can add them.
- **A pack without `resolutions` needs nothing**, unless the pin itself is required. Then the fix writes `resolutions`, so
  it must also copy the workspace's overrides. The one rule that still holds without it: an override of a target that the
  branch adds or changes in the workspace file is the exact target version (row 2), because pnpm applies it.
- With npm, `overrides` alone never replaces `resolutions` where the pin is required.
- A `pnpm-workspace.yaml` in a folder **above** still stops the run and is never read (issue-266 D7).

### 3.2 Which changes are still refused

- `_judge` accepts an added or changed `resolutions` entry of another package only when its key and value equal an override
  that `pnpm-workspace.yaml` holds, unchanged, **at the merge base**. Every other entry of another package is refused, as
  today. So an agent can't add an override and copy it in one step.
- In the workspace file, an override of a package that is not a target may not be added, removed or changed on the branch.
  A folder with a major target is the exception: there the reviewer judges it, as the pin check already leaves other
  packages' entries to the reviewer for a major (the shape mode, issue-266 D2). The completeness rule of 3.1 still holds.
- Removing `pnpm-workspace.yaml`, or its `overrides`, when the merge base has them is refused.

### 3.3 Reading `pnpm-workspace.yaml`

A person approved reading this file in the engine's process (D2), which issue-266 had put under "Ask first". A new pure
module, `agentflow/workspace_pins.py`, takes the file's bytes and returns its overrides or a reason:

```python
def read_overrides(data: bytes) -> dict[str, str]:
    """The `overrides` of a pnpm-workspace.yaml. Raises WorkspaceFileError, whose text is safe to show."""

def problems(overrides: Mapping[str, str], resolutions: Mapping[str, object]) -> list[str]:
    """Each override `resolutions` lacks or gives another value."""
```

- **Limits.** At most 1 MiB, UTF-8, one document. The head file is read through `safeio`, without following a symlink; the
  base file as a git blob, and a symlink blob is refused. A file holding U+0085, U+2028, U+2029 or a carriage return with
  no line feed after it is refused, because the parsers disagree on them.
- **Before anything is built,** a pass over `yaml.safe_load`'s own parse events refuses aliases, anchors, merge keys,
  explicit tags, duplicate keys in any mapping, and nesting deeper than 20.
- **Shape.** The document is a mapping (an empty file has no overrides). `overrides` is absent or a mapping from strings to
  plain scalars. Values keep their written text, so an unquoted `1.10` stays `1.10`. At most 2,000 entries, and 256
  characters per key or value.
- Any YAML error, including a `RecursionError`, is a `WorkspaceFileError`. **A file that can't be read is never a pass:**

| The file at the head | Result |
|---|---|
| can't be read, and differs from the merge base | a refusal, which the fix session can repair |
| can't be read, and is the same as at the merge base | the check cannot run: a stop for a person, with issue-266 D9's ways out |

The file is needed only when a rule of 3.1 or 3.2 applies to its folder, so an odd file in a repository without
`resolutions` and without a change to that file stops nothing.

### 3.4 Where it runs, and what it records

It runs in `pin_lane.py`, beside the pin check and at the same moments: after `patch` (a refusal goes to the fix loop), at
`advisory_green` (a stop for a person), and in the audit and before every later push (a `gate_failed` stop, in both
`policy.enforce` modes). The comparison base is issue-266's: the merge base, found from the run's own events.

A target the root manifest lists itself has no pin rule today, so nothing runs for it. It now gets the folder checks alone.
Its `Pin:` line in the PR doesn't change, and `transitive_pinned` still needs a pass under the required rule.

The `pin_checked` event gains `workspace`, a list with one row per folder: `{folder, status, reason, keys}`, where `keys`
counts the overrides compared. Its `ok` is false when any row is refused or could not run. A PR whose folders were compared
gets one line: ``Workspace pins: `resolutions` holds all 12 overrides of `pnpm-workspace.yaml` ``.

### 3.5 What the prompts say about each package manager

| Manager | Text |
|---|---|
| pnpm 9 | As today: `resolutions` in `package.json`. |
| pnpm 10–12 | The pin goes in both files at the same version, and every other override of `pnpm-workspace.yaml` is copied into `resolutions` unchanged. With no workspace override yet, add the target's own to `pnpm-workspace.yaml`. |
| npm | The target's version is the same in `overrides` and `resolutions`. |
| Yarn | As today. |

pnpm's own documentation doesn't mention `resolutions`. That pnpm 10 takes it in place of the workspace's overrides, and
that a full copy installs on 10, 11 and 12, rests on the issue's replay and is checked again by hand (below).

`pnpm-workspace.yaml` is not in `vuln.dependency_files`, and stays out. So a fix that edits it counts as a change outside the
dependency files, and auto-merge refuses it. That is stricter, not looser.

## Contracts

| # | Contract |
|---|---|
| C1 | `alert.json` target rows and `triage_rendered` target rows gain `scope` and `relationship` (strings, `""` when unknown). Readers accept their absence. |
| C2 | `vuln_bump.path_from_events(events, major_path) -> PathVerdict \| None`. It never raises. `assess` and `from_events` keep their signatures and results. |
| C3 | The `vuln_major_bump` check returns `(verdict.full, verdict.reason)`, or `(None, "no triage yet")`. |
| C4 | `workspace_pins.read_overrides` and `problems` are pure. `WorkspaceFileError`'s text holds no raw file content. |
| C5 | `pin_checked` gains `workspace`. An event without it, from an older run, is no evidence for a folder that needs the check, so the audit checks again. |
| C6 | `VulnPolicy.major_path: str`, `by_risk` or `full`. |

The all-lanes spec uses C5's moments for its frozen install.

## Settings page

| Key | Section | Label | Kind | Owner | When unset |
|---|---|---|---|---|---|
| `vuln.major_path` | Vulnerabilities | Path of a major bump | read-only: a `Locked` entry with `change="git"`, and in `_PROTECTED_KEYS` | the pack | shows `by_risk`, from the engine defaults |

**Why it is protected:** its value decides whether a major bump gets a plan, a plan approval and a branch review. Changing it
from the page could weaken that fence. The entry reads like its neighbours `vuln.transitive_pin` and `vuln.probe`.

`config_edit.py` is over 1,000 lines, so its existing `_PROTECTED_KEYS` line is edited in place. The plan has one task for
the key: default, `validate`, `Locked` entry, a `test_config_edit.py` case and the playbook §14 line.

## Prompts and `Retired` entries

Each reworded text gets a `Retired` entry in `pack_fix.py`, so `validate --fix` can repair an override that carries it.

| File | Change |
|---|---|
| `vuln_plan.md` | Part 2's tasks; the pnpm and npm rules of 3.5 in the consolidation paragraph |
| `vuln_plan_review.md` | Part 2's checks |
| `vuln_patch.md` | The consolidation rule; the pnpm and npm rules of 3.5; copying a workspace override is allowed |
| `vuln_review.md` item 4 | A major bump with no code or test change is a finding **unless** the summary shows, from the release notes, that no breaking change applies |
| `vuln_review.md` item 7 | A copy of an unchanged workspace override is allowed. The runner now checks the file, and the reviewer still reads any other change to it |
| `skills/agentflow-patch/SKILL.md` | The planning line, step 3 and the pnpm rows |

`vuln_triage.md` doesn't change: it says nothing about which path follows, and the runner writes the `Path:` line.

## Security

The change reads untrusted bytes and moves a fence, so it is planned and reviewed under the security overlay, with
`security-and-hardening` and the `security-auditor` agent.

- **A forged field.** `scope` and `relationship` come from GitHub's alert API and are matched against a fixed list. GitHub
  derives them from the repository's own manifests, so a person with write access could mislabel a package. The approver
  sees the path and its reason, and `vuln_review` still runs.
- **A model that wants the short path.** It writes neither field. Its versions and label can only make a bump major.
- **A hostile workspace file.** Section 3.3 bounds it, builds no Python object from a tag, and expands no alias.
- **An agent that hides a pin change.** Section 3.2 compares with the merge base, which a session can't move.
- **Text shown to people.** Keys, values and folders in reasons, events and the PR go through the same cleaning and inline
  code as today's pin lines.

## Project structure

| File | Change | Size now |
|---|---|---|
| `agentflow/workspace_pins.py` | new, pure: 3.3 and the comparison | – |
| `agentflow/vuln_bump.py` | `PathVerdict`, `path_from_events` | 107 |
| `agentflow/vuln_batch.py`, `agentflow/vuln.py` | the two fields; `vuln.py` has room for about 10 lines | 368, 988 |
| `agentflow/transitive_pin.py` | the exemption of 3.2, the npm rule | 386 |
| `agentflow/pin_lane.py` | reads the workspace file, runs the folder checks | 396 |
| `agentflow/conditions.py`, `agentflow/flow_control.py` | the check; the event rows and `Path:` lines. `flow_control.py` has room for about 25 | 720, 974 |
| `agentflow/vuln_policy.py`, `agentflow/config_validate_lanes.py`, `agentflow/config_keys.py` | the setting | 61, 719, 157 |
| `agentflow/config.py`, `agentflow/config_edit.py` | may not grow: `config.py` gains a line only once the all-lanes spec has moved the gate classes out, or by joining lines | 2061, 1554 |
| `agentflow/prompts/`, `agentflow/skills/agentflow-patch/`, `agentflow/pack_fix.py` | the table above | – |

**Docs:** the playbook (§10, §12 for the new refusals, §13 "The pin" and the lane's paths, §14 `vuln.major_path`),
`docs/feature-map.md` (`vuln-lane`), `ARCHITECTURES.md` §5, and a short "Changes made by issue 306" section in the three
amended specs. **Their `Status:` lines are left for a person.** They still say `proposed`, though their code is on `main`.
The PR bumps the version and the changelog once, for both specs.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_vuln_bump.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_workspace_pins.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate          # must print "0 warnings"
bin/agentflow explain vuln
```

The full suite runs in CI only.

## Code style

As the modules around it: frozen dataclasses, pure rules apart from the code that reads, and reasons that quote cut values.

```python
def problems(overrides: Mapping[str, str], resolutions: Mapping[str, object]) -> list[str]:
    """Each override `resolutions` lacks or gives another value, in the workspace file's order."""
    found = []
    for key, value in overrides.items():
        if key not in resolutions:
            found.append(f"{_quote(key)} is missing from resolutions")
        elif resolutions[key] != value:
            found.append(f"{_quote(key)} is {_quote(resolutions[key])} in resolutions, not {_quote(value)}")
    return found
```

## Testing strategy

Tests come first, with the fake agent and the `gh` stand-in. No test calls a model, GitHub or a package manager.

- **Verdict (table tests):** every pair of `scope` and `relationship`, a missing field, alerts of one target that disagree,
  an old `alert.json`, an `--advisory` run, versions that don't parse, a `major` label on minor versions, a mixed batch, a
  skipped full-path target, and both values of the setting.
- **Runs:** a development and transitive major goes triage, `advisory_red`, `patch`, verify, `vuln_review`, ship with no plan
  event. The same run with `major_path: full` takes the full path. A listed vuln lane skips the merge of a short-path major
  with `vuln_major_bump`.
- **`workspace_pins`:** each refusal of 3.3, one case each, plus `1.10` unquoted, a ranged key, a scoped name, an empty
  file and a file of exactly 1 MiB.
- **Pin lane:** the issue's case (a missing override, refused by name, then fixed in the loop), a partial copy already on the
  base, an override added and copied on the branch, the file removed, a symlink, a direct dependency, a pinless pack, npm
  versions that differ, `transitive_pin: "off"`, and a CI fix after `finish` that drops a copied entry.
- **Existing tests that change:** those that expect the full path only because a bump is major now need a runtime or direct
  alert, or no fields. The golden `explain` files stay byte-identical.

## Boundaries

- **Always:** decide the path from the alert's fields and the versions in the run's own events. Fail towards the full path
  and towards a refusal. Keep `auto_merge` on `from_events`. Compare with the merge base. Use the security overlay.
- **Ask first:** letting any other kind of major take the short path; a waiver for the workspace check; reading another key
  of `pnpm-workspace.yaml`, or a workspace file in a folder above; adding `pnpm-workspace.yaml` to `vuln.dependency_files`.
- **Never:** let a model's opinion choose the short path; let a short-path major merge on its own; pass a file that can't be
  read; parse a lockfile in the engine; change `agentflow/tests/fixtures/explain/*.txt`; grow a file that is over 1,000
  lines; add a third-party import or a project's name to the engine.

## Success criteria

- [ ] 1. A major whose alerts all say `development` and `transitive` takes the short path, with no change to the pack.
- [ ] 2. A major that is runtime, direct, unknown or missing either field takes the full path, and so does its whole batch.
- [ ] 3. `vuln.major_path: full` gives every major today's path. Any other unknown value fails `validate`.
- [ ] 4. A short-path major is still refused by auto-merge, with the reason `vuln_major_bump`.
- [ ] 5. `triage.md` and the approval page name the path and its reason before a person approves.
- [ ] 6. The planning prompt asks for one task for all patch and minor targets and one per major package, and the review
      prompt reports a plan that does otherwise.
- [ ] 7. A pnpm fix whose `resolutions` misses a workspace override is refused before the push, and the reason names the key.
- [ ] 8. A complete copy passes the check, and passes a frozen install on pnpm 10, 11 and 12 (by hand, below).
- [ ] 9. An npm fix whose `overrides` and `resolutions` differ for the target is refused.
- [ ] 10. A `pnpm-workspace.yaml` that can't be read never gives a pass.
- [ ] 11. The Renovate trial's result is written in this spec.
- [ ] 12. The golden files are byte-identical, `validate` prints "0 warnings", and the `portability` gate and lint pass.

## Checks by hand

Before the PR is marked ready, whoever builds this records the result here:

- **Frozen install.** A toy repository with two workspace overrides and a complete copy in `resolutions`: a frozen install
  passes on pnpm 10, 11 and 12, and the partial copy fails on pnpm 10. **Result: passes** (2026-12-27; pnpm 10.34.10,
  11.29.1 and 12.31.0; `install --frozen-lockfile --ignore-scripts` of a lockfile each version wrote from the workspace
  file alone). The full copy installed on all three. The partial copy failed on pnpm 10 with
  `ERR_PNPM_LOCKFILE_CONFIG_MISMATCH`, and installed on 11 and 12.
- **Unusual values.** The same with an override whose value is `-`, `catalog:` or `$name`. If a copy of one doesn't install,
  the rule for that value goes back to a person. **Result: passes** (same date and versions): each complete copy
  installed. pnpm 11 and 12 warn that `$name` is deprecated in favour of `catalog:`.

## For a person to do: the Renovate trial

Renovate may open separate PRs for the two files, which would leave each one partial. Its source suggests so for a ranged key
such as `semver@^6.0.0`. A person tries it on such a key and writes the result here before merging (D5). The design doesn't
wait for it, and the PR names it as open.

**Result: pending.**

## Out of scope (deferred)

- Changing any one repository's pack or CI workflow.
- Splitting a batch into separate runs for its majors and its minors.
- Fixing Renovate, or running it from agentflow.
- The short path for a development-only **direct** major, or for a `replace`.
- Checking the workspace's overrides when `resolutions` is empty and no pin is needed.

## Decisions

### From the idea questions (each answered as recommended)

| # | Decision |
|---|---|
| D1 | Two spec files, one plan with parts 1–3 first, and one PR that meets every criterion. (q1) |
| D2 | The engine may read `pnpm-workspace.yaml` in process with PyYAML's safe loader, within the limits of 3.3. What can't be read is refused, never passed. (q2, a boundary a person approved) |
| D3 | The setting is `vuln.major_path: by_risk \| full`, default `by_risk`, and protected. (q3) |
| D4 | The pnpm check covers every npm target whose folder has the file, whenever `resolutions` is not empty. A copy already partial on the base is refused too. No `resolutions` means nothing is required, and `vuln.transitive_pin: "off"` turns it all off. (q4) |
| D5 | A person does the Renovate trial. The spec carries a pending line, and the design doesn't wait. (q5) |
| D6 | q6–q8 belong to the all-lanes spec. |

### Settled in the idea step, or derived

| # | Decision | Why |
|---|---|---|
| D7 | Both fields must be stated, by every alert of the target. | The issue sends unknown and missing to the full path. |
| D8 | The fields travel in the `triage_rendered` event. | The verdict already reads only events, which an agent can't write. |
| D9 | `major_bump` keeps its name. | Packs that write their own workflow use it, and the golden files pin `explain`. |
| D10 | Versions that don't parse take the full path. | The label alone is a model's claim. |
| D11 | A consolidation may take the short path. | The pin check runs there under the required rule, so nothing is lost. |
| D12 | Triage approval still approves the major on either path, and shows the path. | The person must know that no plan follows. |
| D13 | Grouping is a prompt rule that the plan review checks. | The runner parses no targets out of a plan today, and a wrong grouping costs money, not safety. |
| D14 | The exemption of 3.2 needs the override at the merge base. | Otherwise a session could add an override of any package and "copy" it. |
| D15 | The comparison is one-way and textual. | An extra `resolutions` entry is legitimate, and two ranges that look alike can differ. |
| D16 | A ranged workspace override of the target itself is raised to the exact target. | The pin rule already wants an exact version, and both files must agree. |
| D17 | An unreadable file that the branch didn't change is a stop, not a refusal. | A fix session must not rewrite a file the run has no reason to touch. |
| D18 | An unchanged npm `overrides` entry is compared only when `resolutions` has the target. | A repository that uses `overrides` alone isn't at fault when no pin is required. |
| D19 | `vuln_review` item 4 accepts a shown "no breaking change applies". | A build tool's own dependency has no call site to change, so the old text would block every short-path major. |
| D20 | `pnpm-workspace.yaml` stays out of `vuln.dependency_files`. | Adding it would loosen auto-merge. |

## Open Questions

None.

## Next step

After approval: `api-and-interface-design` for C1–C6 and the all-lanes contracts, then `writing-plans` with
`security-and-hardening`.
