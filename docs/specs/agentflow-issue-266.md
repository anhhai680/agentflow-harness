# Spec: Vuln lane: require a checked `resolutions` pin for a transitive npm patch bump — V1

Status: proposed

**Depends on:** none

Module `issue-266`, from GitHub issue #266. The design is
[`agentflow-vuln-transitive-pin-proposal.md`](agentflow-vuln-transitive-pin-proposal.md) ("the proposal"), which was
approved as the source of truth in this run's idea questions (q1). This spec does not repeat it. It records the answers
to those questions (D1–D9), the places where the code or a check made for this draft corrects the proposal (D10–D18),
and the contracts. **Where the two differ, this spec wins.**

## Objective

When the `vuln` lane fixes a transitive npm package with a patch bump, the root `package.json` must hold the patched
version in `resolutions`, and the runner checks it. Today a lockfile-only change can clear the audit and record no
decision (proposal, "Objective"). The user is a maintainer whose alerts are mostly transitive and who wants each fix to
be a small change they can read in review.

## What decides the pin

The runner decides, in this order. "Root manifest" is the `package.json` in the folder of the alert's manifest.

| # | Case | Result |
|---|---|---|
| 1 | `vuln.transitive_pin: off`, or the ecosystem is not `npm` | no check, no obligation |
| 2 | The root manifest at the fork commit lists the package in one of its four dependency fields | direct: no check, no obligation |
| 3 | `vuln_bump.assess` calls the bump major | **shape only**: no pin required and no obligation (D2) |
| 4 | The label is `minor`, and both versions parse and differ in major or minor | **not required**: an existing entry is still checked |
| 5 | Anything else | **required** |

Row 5 covers a `patch` label, versions that say patch, and any case where the label or a version is unusable. The triage
can add the requirement but not remove it by contradicting itself or leaving a fact out (D10).

What is checked in each mode:

| Check | required | not required | shape only |
|---|---|---|---|
| `resolutions` has the bare name or `**/<name>` | yes | no | no |
| Every entry for the package is an exact version | yes | yes | yes |
| Every new or changed entry equals the target and is at or above the patched version | yes | yes | no |
| An entry unchanged from the base is at or above the target (D4) | yes | yes | no |
| The package's own pin is not lowered or removed, and no other package's pin is added, changed or removed | yes | yes | no |

## Decisions

### From the idea questions (each answered as recommended)

| # | Decision |
|---|---|
| D1 | The proposal is approved. This spec links to it and records only the answers. (q1) |
| D2 | On the major path the lane's existing decision wins: no pin and no obligation. `advisory_green` also checks the shape of any existing entry for the package, and stops for a human when it is a range, tag, URL or alias. (q2) |
| D3 | The triage reports the versions of the package in the lockfile. When they span more than one major line it asks a human, because a bare `resolutions` entry forces every copy to one version. The runner's rule does not change. (q3) |
| D4 | An entry unchanged from the base passes when it is an exact version at or above the target. A new or changed entry must equal the target. (q4) |
| D5 | "Changed", "lowered" and "removed" compare with the merge base of the branch and its target, so a pin that landed on the base meanwhile is not blamed on the run. Direct or transitive is still read at the fork commit. (q5) |
| D6 | A failed re-check stops the run in both `policy.enforce` modes, at `finish` and before each later push, as the probe does. (q6) |
| D7 | A `pnpm-workspace.yaml` in a folder above the root manifest also stops the run and is named. Only its presence is checked and it is never read, so a folder that workspace does not list stops too. (q7) |
| D8 | At a workspace root, a package that only a member lists still needs the pin. The PR says "not listed in the root package.json", not "transitive". (q8) |
| D9 | When the check cannot run there is no waiver: approving the stop only checks again. The stop and the playbook name the ways out: fix it by hand, or set `vuln.transitive_pin: off` in the pack and start a new run. (q9) |

### Derived while drafting

| # | Decision | Why |
|---|---|---|
| D10 | A `patch` label with versions that say `minor` requires the pin. | The issue, the proposal's "Decided behaviour" and its Resolved list say either source can require it. One row of the proposal's Testing table says the opposite, and is wrong. |
| D11 | The obligation's evidence is written `expect:transitive_pinned`, not `pin_checked`. | Evidence must have the form `kind:arg` (`config.parse_evidence`), so a bare `pin_checked` would never be satisfied. A step's `expect:` gets no new value (`EXPECT_VALUES` is unchanged). |
| D12 | "Exact version" is a strict pattern in the new module: `MAJOR.MINOR.PATCH` in digits, then an optional pre-release and build part, at most 64 characters. | The proposal reuses `vuln.py`'s pattern, but that one (`vuln.py:57`) accepts `latest`. |
| D13 | A pre-release of a version counts as below it: `4.17.21-rc.1` does not satisfy `4.17.21`. Two different pre-releases of the same version are not ordered: only an equal one passes. | `vuln_bump.parse_version` drops the suffix, so it would call them equal. |
| D14 | With several patched versions in `alert.json`, the floor is the highest one in the target's major line. If that line has none, it is the lowest of all. | One advisory can list `3.10.2` and `4.17.21`. Taking the highest would refuse a correct 3.x fix. The audit still judges the fix. |
| D15 | A key counts as an entry for the package when its last name is the package: `lodash`, `**/lodash`, `parent/lodash`, `parent>lodash`, `lodash@<range>`, and npm's nested `overrides` objects (with `"."`). Only the first two satisfy the pin. | A redirect under a narrow key is still a redirect. |
| D16 | The "no other package's pin" check covers `resolutions`, `overrides` and `pnpm.overrides`. | The issue refuses "an entry for another package" without naming a field, and each field can redirect a package. |
| D17 | A check that cannot run is a `blocked` stop raised with `human_only=True`, and so is a bad shape on the major path. | The build phase lets a resolver session take `blocked` and `gate_failed` stops first. No session can fix these cases, and D2 and D9 give them to a human. No new stop kind is needed. |
| D18 | The re-check of D6 runs in every mode of the table above, not only when the pin is required. | A CI fix or a merge could add a range or URL entry after `finish`. |

## When the check cannot run

These stop the run (D17) and never pass. The message names the file and the ways out of D9.

- There is no `package.json` in the alert's folder at the fork commit.
- An ancestor `package.json` at the fork commit declares `workspaces` that include the folder, or cannot be read.
  Patterns are matched as text. A `!` pattern is ignored, so it can only cause a stop.
- An ancestor folder holds a `pnpm-workspace.yaml` (D7), or the tree at the fork commit cannot be listed.
- The base's `package.json` is not usable JSON, so there is nothing to compare with.
- A pin is required and the triage's `target_version` is not an exact version, after dropping spaces, backticks and one
  leading `v`.

A `package.json` that is malformed, too large or a symlink **in the work tree** is a refusal instead: the agent can fix
it, so it goes to the fix loop.

## Where it runs

| Moment | Code | On a refusal |
|---|---|---|
| `patch`, after a clean probe | `bug_eval._check_cleared` | a failing `transitive_pinned` gate for the fix loop, then `fix_attempts_exhausted` |
| `advisory_green` (major path), after a clean probe | `bug_eval._run_cleared_step` | a stop for a human (D2, D17) |
| the audit at `finish`, when no check passed on the tree to push | `conformance.audit` | a `gate_failed` stop, in both `enforce` modes |
| each push after `finish` (a CI fix, a merge of the base) | `conformance.probe_before_push` | a `gate_failed` stop |

The comparison base (D5) is the `target` of the run's last `base_synced` or `auto_merge_synced` event, else
`state.base_sha`. `ci_lane._vuln_code_paths` finds it the same way, and unlike a git ref, a session cannot move it.

## Contracts

### Contracts this module provides

- **C1 — `agentflow.transitive_pin`** (pure: it reads no file, clock, git or `gh`, and never raises on repository
  text):
  - `PinRule(package: str, target: str, first_patched: str, mode: str)`, frozen. `mode` is `required`, `optional`
    ("not required" above) or `shape`.
  - `rule_for(ecosystem, triage_facts, fork_manifest_text, package, patched: Sequence[str]) -> PinRule | None`: None
    for table rows 1 and 2. The caller handles `off`.
  - `check(rule, head_manifest_text, base_manifest_text) -> Verdict`, with
    `Verdict(status, reason, fields, version)`. `status` is `ok`, `refused` or `cannot_run`. A reason names the field
    and the fact, and each quoted value is cut to 64 characters.
  - `workspace_owner(folder, manifests: Mapping[str, str | None], pnpm_folders) -> str`: the ancestor file that owns
    the folder, or `""`.
- **C2 — `agentflow.pin_lane`**: the reads, and the one function every row of "Where it runs" calls:
  `run_check(cfg, run, worktree, key) -> Verdict | None` (None: nothing to check). It emits C3. The `Executor` mixin
  `_check_pinned(sr)` and `pr_lines(run, pushed_tree) -> list[str]` sit beside it. It does not import `conformance`.
- **C3 — the event `pin_checked`**: `key`, `ok`, `status`, `tree`, `package`, `mode`, `fields`, `version`, `reason`.
  `tree` is the snapshot that was checked, as in the probe's event.
- **C4 — the check `vuln_transitive_pin` and the condition `transitive_pin`** (`on_unknown: false`): true only in the
  `required` mode. Unknown before the triage, so false in `explain`.
- **C5 — the obligation** `transitive_pinned: {lanes: [vuln], when: transitive_pin, require:
  ["expect:transitive_pinned"]}`. It is met only by a `pin_checked` with `ok: true` on exactly the tree to push. It has
  no phase, so a mark-done never waives it. It is not on the engine floor.
- **C6 — the config key** `vuln.transitive_pin: required | off` (default `required`), protected in Settings.
  `vuln.dependency_files` gains the proposal's NuGet and `npm-shrinkwrap.json` globs.
- **C7 — two triage facts**, `parent` and `locked_versions` (D3), rendered in `triage.md` like the others.
- **C8 — the PR's `Pin:` line**, one of:
  - `Pin: resolutions["lodash"] = 4.17.21 (not listed in the root package.json; via <parent>, from the triage)`
  - `Pin: not required (direct dependency)` or `Pin: not required (<bump> bump)`
  - `Pin: not checked (<ecosystem>)` or `Pin: not checked (switched off)`
  - `Pin: not re-checked on the pushed head`, when no check passed on that tree

### Contracts this module needs

All unchanged: `vuln.read_alert`, `vuln_bump.assess` and `parse_version`, the `triage_rendered` event,
`safeio.read_bytes`, `gitops.read_blob` and `verified_tree_paths`, `guards.snapshot` and `path_matches`,
`hitl.raise_hitl(..., human_only=)` and `policy.applicable`.

## What each package manager does with the pin

The issue asked whether the newest pnpm still reads `resolutions`. I searched the published bundle of pnpm 11.29.0
(2026-12-22). I found no code that applies a root `resolutions`, only a warning that a non-root one has no effect. pnpm
11 no longer reads `pnpm.overrides` either: overrides belong in `pnpm-workspace.yaml`.

So the pin **forces** the version with Yarn and pnpm 9–10, and is only a **record** with npm and pnpm 11. The rule is the
same for all of them (proposal, "The requirement"). The docs, prompts and skill must not promise more: for npm and
pnpm 11 they say that the parent upgrade, the lockfile refresh or the manager's own override clears the audit. The runner
never reads `pnpm-workspace.yaml`, so the reviewer checks an override added there.

## Prompts, skill and docs

- As the proposal's section 5, plus `locked_versions` and the D3 question in `vuln_triage.md`, and a pnpm 11 row in the
  skill.
- The triage prompt and the skill say an override or resolution is "only for a transitive dependency no parent upgrade
  can reach". That contradicts a pin that is required even after a parent upgrade, so the sentence changes. The prompt's
  old text gets a `Retired` entry in `pack_fix.py`.
- The proposal gets a short section that points here for D2–D18, and its wrong Testing row is fixed. **Its `Status:` line
  is left for a person to change.**
- `docs/feature-map.md` (`vuln-lane`), `ARCHITECTURES.md` §5 (two modules), and the playbook: §10, §14, the ways out of
  D9, and a note that a pin can linger after a parent upgrade.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_transitive_pin.py agentflow/tests/test_vuln_pin_lane.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_vuln_lane.py agentflow/tests/test_vuln_major.py agentflow/tests/test_config_edit.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate      # must print "0 warnings"
```

## Project structure

New files: `agentflow/transitive_pin.py`, `agentflow/pin_lane.py`, and the tests `test_transitive_pin.py` and
`test_vuln_pin_lane.py`. The proposal's "Files" section lists the changed ones, to which this spec adds `conditions.py`
(C4), `config_validate_lanes.py` (where `vuln.*` is validated), `feature_lane.py` (C8), `pack_fix.py` and
`ARCHITECTURES.md`. `policy.py` needs no change.

**Size limit.** `config.py`, `config_edit.py` and `feature_lane.py` are over 1,000 lines and may not grow, and all three
need an edit. The plan must make room in each, for example by moving the `vuln` policy's constants out of `config.py`.
`vuln.py`, `hitl.py` and `gitops.py` are also over and need no edit.

## Testing strategy

The proposal's Testing table applies, except its row "`bump: patch` and versions agree it is minor" (D10). These cases
are added:

| Case | Expected |
|---|---|
| label `minor` with an unusable version, or no label and versions that say minor | pin required |
| label `patch` with versions `0.0.3` to `0.0.4`, or versions that say major | shape only, and no obligation |
| the major path with an existing entry `^4.17.0`, or a URL | `advisory_green` stops, and no resolver session starts |
| an unchanged exact entry above the target; the same entry lowered to the target | passes; refused |
| value `latest`, or `4.17.21-rc.1` against a floor of `4.17.21` | refused |
| patched versions `3.10.2` and `4.17.21`, with target `3.10.2`; with target `4.17.20` | passes; refused |
| a range under `parent>lodash`, `lodash@^4` or a nested npm override | refused |
| an `overrides` entry for another package | refused |
| another package's pin arrives with a merge of the base | passes |
| the pin is lost in a CI fix, or in a merge of the base, with `enforce: report` | stops, nothing is pushed |
| a `pnpm-workspace.yaml` in an ancestor folder; one beside the root manifest | stops and names it; passes |
| approving a stop for a check that cannot run | the check runs again and stops again |
| JSON nested deep enough to exhaust the parser; `package.json` is a symlink | refused, no crash |

## Boundaries

The proposal's apply, with these additions.

- **Always:** plan and review with `security-and-hardening` and the `security-auditor` agent. The change reads untrusted
  bytes and adds an audit obligation.
- **Ask first:** adding a waiver, a stop kind or a step; accepting a range key; reading `pnpm-workspace.yaml`.
- **Never:** change `agentflow/tests/fixtures/explain/*.txt`; grow a file that is over 1,000 lines; decide direct or
  transitive, or a workspace's owner, from the work tree.

## Success criteria

The issue's acceptance criteria, read with the decisions above, plus:

- [ ] A range or URL entry for the package stops a major run at `advisory_green`.
- [ ] A pin lost after `finish` is never pushed, whatever `policy.enforce` says.
- [ ] A run whose check cannot run always reaches a person, and the message names the file and both ways out.
- [ ] No prompt, skill row or doc says that npm or pnpm 11 enforces `resolutions`.

## Limits

- `current_version` is the triage's claim, because the engine parses no lockfile. A triage that gives a wrong current
  version **and** the matching `minor` label avoids the pin. The human who approves the triage, and the reviewer, are the
  check on that.
- With npm and pnpm 11 the pin records the version and does not enforce it.

## Out of scope (deferred)

The issue's list, and also: checking `overrides` in `pnpm-workspace.yaml` (it matters more now that pnpm 11 reads
overrides only there), and a pin per major line (D3).

## Before the plan

One live `gh api` call on a repository with npm alerts, to see whether `dependency.manifest_path` is the lockfile or
`package.json`. It was not made for this draft. The rule uses only the folder, so it works either way.

## Open Questions

None.

**Resolved (2026-12-22)**

- Idea questions q1–q9, all answered A: D1–D9.
- Whether the newest pnpm still reads `resolutions`: I found no sign that 11.29.0 does ("What each package manager does
  with the pin").
