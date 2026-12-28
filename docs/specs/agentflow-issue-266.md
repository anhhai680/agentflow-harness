# Spec: Vuln lane: require a checked `resolutions` pin for a transitive npm patch bump — V1

Status: proposed

**Depends on:** none

Module `issue-266`, from GitHub issue #266. The design is
[`agentflow-vuln-transitive-pin-proposal.md`](agentflow-vuln-transitive-pin-proposal.md) ("the proposal"), which was
approved as the source of truth in this run's idea questions (q1). This spec does not repeat it. It records the answers
to those questions (D1–D9), the places where the code or a check made for this draft corrects the proposal (D10–D23),
the answer to the one question this spec raised (D24), and the contracts. **Where the two differ, this spec wins.**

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
| 2a | A consolidation: `vuln_bump.assess` calls the bump major, the method is `override`, and `locked_versions` spans more than one major line | **required** (D2) |
| 3 | `vuln_bump.assess` calls the bump major otherwise | **shape only**: no pin required and no obligation (D2) |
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
| D2 | On the major path the lane's existing decision wins: no pin and no obligation. `advisory_green` also checks the shape of any existing entry for the package, and stops for a human when it is a range, tag, URL or alias. (q2) **Changed by issue 299:** one major bump does require the pin, a consolidation (method `override`, `locked_versions` in more than one major line), because only that one entry delivers it. It takes the major path, and the check runs there under the required rule, with its obligation. |
| D3 | The triage reports the versions of the package in the lockfile. A bare `resolutions` entry forces every copy to one version, and no pin per major line can pass the check. **Changed by issue 299** (it asked a human whenever the versions spanned more than one major line): when more than one of those lines is vulnerable, the triage does not ask, and consolidates every copy on the highest patched version, never below a locked one (`bump: major`, `method: override`). When only one is vulnerable it still asks a human, and offers only answers the check accepts: consolidate the same way, or leave the package to a person. (q3) |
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
| D17 | A check that cannot run is a `blocked` stop raised with `human_only=True`, and so is a refusal on the major path (a bad shape, or the missing or wrong pin of a consolidation). | The build phase lets a resolver session take `blocked` and `gate_failed` stops first. No session can fix these cases, and D2 and D9 give them to a human. No new stop kind is needed. |
| D18 | The re-check of D6 runs in every mode of the table above, not only when the pin is required. | A CI fix or a merge could add a range or URL entry after `finish`. |

### Fixed in the API review

Each follows from a decision above or from an existing convention in the code.

| # | Decision | Why |
|---|---|---|
| D19 | The condition `transitive_pin` is a built-in one (`conditions.BUILTIN_CONDITIONS`), not an entry of the defaults' `conditions:`. | A pack that writes its own workflow drops the engine's `conditions:` but keeps its obligations, and an obligation whose condition is undefined counts as holding (`policy.applicable`). Every vuln run of such a pack would then miss the evidence, a pip one too. |
| D20 | The **last** `pin_checked` on a tree decides, and the obligation wants one whose `mode` is `required`. | An older pass on the same tree, or one made under a looser mode, must not cover a later refusal. |
| D21 | A bare `off` in the pack loads as `off`, with a `validate` warning to quote it. The stop message and the docs write `transitive_pin: "off"`. | YAML reads a bare `off` as false. `usage.governor` has the same rule (`config._governor`). |
| D22 | `validate` warns that `vuln` is not in `lanes` only when a layer other than the engine sets the key (`cfg.layer_origins`). | The proposal's warning would appear in every pack without the vuln lane, because `required` is the default. |
| D23 | In the PR, the pin and the parent are inline code. | As `vuln._code` does for the package. A bare `@babel/core` would mention a GitHub user or organisation. |

### From this spec's open question (answered as recommended)

| # | Decision |
|---|---|
| D24 | `agentflow sync-prs` leaves the PRs of `vuln` runs alone, and `validate` warns when `ci.keep_mergeable` lists `vuln`. A person resolves their conflicts. Neither the probe nor the pin check can run on a `sync-prs` push, because its record holds no alert and no triage. (q10, C9) |

## When the check cannot run

These stop the run (D17) and never pass. They apply in every mode, unless a line says otherwise, and never to a case
where nothing is checked (rows 1 and 2). The message names the file and the ways out of D9.

- There is no `package.json` in the alert's folder at the fork commit.
- An ancestor `package.json` at the fork commit declares `workspaces` that include the folder, or cannot be read.
  Patterns are matched as text. A `!` pattern is ignored, so it can only cause a stop.
- An ancestor folder holds a `pnpm-workspace.yaml` (D7), or the tree at the fork commit cannot be listed.
- The base's `package.json` is not usable JSON, so there is nothing to compare with.
- A pin is required and the triage's `target_version` is not an exact version, after dropping spaces, backticks and one
  leading `v`.
- An entry has to be compared with the patched version, and no patched version in `alert.json` parses. The same holds
  for an unchanged entry and a target that is not an exact version.
- The run has no usable `triage_rendered` event, `alert.json` lacks a usable ecosystem, package or manifest, or git
  cannot read the tree or a commit.

A `package.json` that is malformed, too large or a symlink **in the work tree** is a refusal instead: the agent can fix
it, so it goes to the fix loop.

## Where it runs

| Moment | Code | On a refusal |
|---|---|---|
| `patch`, after a clean probe | `bug_eval._check_cleared` | a failing `transitive_pinned` gate for the fix loop, then `fix_attempts_exhausted` |
| `advisory_green` (major path), after a clean probe | `bug_eval._run_cleared_step` | a stop for a human (D2, D17) |
| the audit at `finish`, when no check passed on the tree to push | `conformance.audit` | a `gate_failed` stop, in both `enforce` modes |
| each push after `finish` by the run itself (a CI fix, a merge of the base) | `conformance.probe_before_push` | a `gate_failed` stop |

`agentflow sync-prs` is not in this table: it pushes nothing to a vuln run's PR (D24, C9).

The comparison base (D5) is the `target` of the run's last `base_synced` or `auto_merge_synced` event, else
`state.base_sha`. `ci_lane._vuln_code_paths` finds it the same way, and unlike a git ref, a session cannot move it.

## Contracts

The module has no HTTP route and no message to another service. Its contracts are two Python modules, one event, one
condition, one obligation, one config key, two triage facts, one PR line and one `sync-prs` skip.

### Contracts this module provides

**C1: `agentflow.transitive_pin`.** Pure: it reads no file, clock, git or `gh`. No function raises on repository, alert
or triage text.

```python
REQUIRED, OPTIONAL, SHAPE = "required", "optional", "shape"   # PinRule.mode; `optional` is "not required" above
OK, REFUSED, CANNOT_RUN = "ok", "refused", "cannot_run"       # Verdict.status
MANIFEST_MAX = 1 << 20                                        # bytes of a package.json, for every read of one

@dataclass(frozen=True)
class PinRule:
    package: str
    target: str         # the triage's target_version without spaces, backticks and one leading `v`; "" when not exact
    first_patched: str  # the floor of D14; "" when no patched version parses
    mode: str

@dataclass(frozen=True)
class Verdict:
    status: str
    reason: str = ""               # "" only when `ok`; one line
    fields: tuple[str, ...] = ()   # the package's entries, as `resolutions["lodash"]`; one that satisfies the pin first
    version: str = ""              # the value of fields[0] when it is an exact version

def rule_for(ecosystem: str, triage_facts: Mapping[str, object], fork_manifest_text: str | None, package: str,
             patched: Sequence[str]) -> PinRule | None: ...
def check(rule: PinRule, head_manifest_text: str | None, base_manifest_text: str | None) -> Verdict: ...
def workspace_owner(folder: str, manifests: Mapping[str, str | None], pnpm_folders: Collection[str]) -> str: ...
def last_passed(events: Sequence[Mapping], tree: str) -> dict | None: ...
```

- `rule_for` is None for an ecosystem other than `npm` and for a direct package. The caller tests `off` and the
  ecosystem first, so after those None means "direct". A `fork_manifest_text` that is None or not usable JSON lists
  nothing, so the package counts as transitive.
- A manifest text is None when the file is missing, over `MANIFEST_MAX`, not UTF-8 or refused by the reader. Usable JSON
  is an object with no duplicate key, whose `resolutions`, `overrides`, `pnpm` and `pnpm.overrides` are objects where
  they exist. JSON nested too deeply to parse is not usable.
- `check` gives `cannot_run` for an unusable base text, for a `required` rule with an empty `target`, and for an empty
  `first_patched` when an entry has to be compared with it. The first two come before any look at the head. An unusable
  head text is `refused`. In the `optional` mode with an empty `target`, a new or changed entry is `refused`, because it cannot equal
  the target, and an unchanged one is `cannot_run`, because there is nothing to compare it with.
- Versions compare by `vuln_bump.parse_version`, with missing components read as 0, and then by D13.
- A reason names the field and the fact, and each quoted value is `repr` text cut to 64 characters.
- `workspace_owner` takes repository paths: `folder` is `""` for the root, `manifests` maps each ancestor
  `package.json` that exists to its text (None: it cannot be read), and `pnpm_folders` are the folders that hold a
  `pnpm-workspace.yaml`. It returns the path of the owning file, the nearest first, or `""`. Only folders strictly above
  `folder` count.
- `last_passed` is the last `pin_checked` event on `tree` when its `ok` is true, else None. An empty `tree` never
  matches. The audit, the obligation and the PR line all use it (D20).

**C2: `agentflow.pin_lane`.** The reads and the stops. It does not import `conformance`, and `conditions` and
`conformance` import it inside the function that needs it.

```python
def current_rule(cfg: Config, run: Run) -> PinRule | None: ...
def run_check(cfg: Config, run: Run, worktree: Path, key: str) -> Verdict | None: ...
def recheck(cfg: Config, run: Run, worktree: Path, key: str) -> bool: ...
def pr_lines(cfg: Config | None, run: Run, pushed_tree: str) -> list[str]: ...

class PinLane:   # an Executor mixin
    def _check_pinned(self, sr) -> list[GateResult] | Literal["stopped"]: ...
```

- `current_rule` reads the alert, the last `triage_rendered` facts and the manifest at `state.base_sha`. It is None when
  nothing is checked, and before the triage.
- `run_check` is None, with no event, when the run's lane is not `vuln`, the key is `off`, or row 1 or 2 holds. Else it
  writes one C3 event and returns the verdict. No usable triage is a `cannot_run`, not a None. It never raises for a
  git, alert or file error: that is a `cannot_run`, or a `refused` when the work tree's `package.json` is the cause. It
  writes to no file of the repository.
- `recheck` is what the audit and the push call, after `_reprobe` returned True. True: go on. False: a stop is raised.
  The audit calls it only when `last_passed` finds nothing on the tree. A push always calls it.
- `_check_pinned` returns `[]` when the verdict is None or `ok`, and a refusal as
  `[GateResult("transitive_pinned", False, False, reason)]`.
- `pr_lines` is C8: one line, or `[]` for a run with no alert.

Who stops, and how:

| Caller | `refused` | `cannot_run` |
|---|---|---|
| `patch` (`_check_pinned`) | the failing gate goes to the fix loop | `blocked`, `human_only` |
| `advisory_green` (`_run_cleared_step`) | `blocked`, `human_only` | `blocked`, `human_only` |
| `recheck` (the audit, each later push) | `gate_failed` | `blocked`, `human_only` |

`lanes._stop` has no `human_only`, so these stops call `hitl.raise_hitl` directly.

**C3: the event `pin_checked`.**

| Field | Type | Value |
|---|---|---|
| `key` | string | the step that checked |
| `ok` | bool | true only for the status `ok` |
| `status` | string | `ok`, `refused` or `cannot_run` |
| `tree` | string | the snapshot that was checked, taken before the manifest is read; `""` when git could not take it |
| `package` | string | the alert's package; `""` when `alert.json` has none |
| `mode` | string | `required`, `optional` or `shape`; `""` when no rule could be made |
| `fields` | list of strings | `Verdict.fields` |
| `version`, `reason` | string | as in the verdict |

It joins the event types that `activity.py` shows.

**C4: the check `vuln_transitive_pin` and the condition `transitive_pin`** (`{check: vuln_transitive_pin, on_unknown:
false}`, built in: D19). The check is unknown with no run or no triage, so the condition is false in `explain`. Else it
is true only when `current_rule` has the mode `required`. A pack's own condition of that name wins, as for every
built-in one. The check's name joins `conditions.CHECKS` and `config.BUILTIN_CHECKS`.

**C5: the obligation**, in the defaults' `policy.obligations`:

```yaml
transitive_pinned: {lanes: [vuln], when: transitive_pin, require: ["expect:transitive_pinned"]}
```

`config.EXPECT_EVIDENCE` gains `transitive_pinned`. The item is met only by a `last_passed` event on exactly the tree to
push whose `mode` is `required`. It has no phase, so a mark-done never waives it. It is not on the engine floor: a pack
can switch it off with `null`, and the stops of D6 still hold then.

**C6: the config key** `vuln.transitive_pin`, on `VulnPolicy` as `transitive_pin: str = "required"`.

| Pack value | Loads as | `validate` |
|---|---|---|
| absent, or `required` | `required` | nothing (D22: a warning when a pack sets it and `vuln` is not in `lanes`) |
| `"off"` | `off` | nothing |
| a bare `off` | `off` | a warning to quote it (D21) |
| anything else | as given; the runner treats it as `required` | an error: must be `required` or `"off"` |

It joins `_PROTECTED_KEYS`. The default of `vuln.dependency_files` gains the proposal's NuGet and `npm-shrinkwrap.json`
globs. A pack that sets its own list is unchanged.

Added 2026-12-22 (review): `off` also switches off the prompts' instruction to pin (they carry the value as
`{pin_mode}`), and a changed `*.csproj`, `*.fsproj`, `*.vbproj`, `*.props` or `*.targets` file always keeps
`ci.auto_merge` from merging a vuln run, whatever `vuln.dependency_files` lists, because MSBuild can run commands.

**C7: two triage facts** in `signals.triage`, added to `flow_control.TRIAGE_FIELDS` after `method`. Both are optional
one-line strings, cleaned like the others, and `(not given)` in `triage.md` when absent. An older event without them
reads as `""`.

| Fact | Label | Value |
|---|---|---|
| `parent` | Parent | the package that pulls it in, or `none` for a direct one |
| `locked_versions` | Locked versions | every version of the package in the lockfile, separated by `, ` |

The D3 question has the kind `boundary`, the one kind the runner never answers itself. The runner reads
`locked_versions` for one thing, the consolidation of D2: a major line is a version's first number, and a part that does
not start with a number is ignored. It takes no decision from `parent`.

**C8: the PR's `Pin:` line**, the last one of the "Security advisory" section. The first row that holds:

| When | Line |
|---|---|
| the ecosystem is not npm | `Pin: not checked (<ecosystem>)` |
| `vuln.transitive_pin` is `off` | `Pin: not checked (switched off)` |
| a direct package | `Pin: not required (direct dependency)` |
| no `last_passed` on the pushed tree, or its `mode` is not the rule's | `Pin: not re-checked on the pushed head` |
| `optional`; `shape` | `Pin: not required (minor bump)`; `Pin: not required (major bump)` |
| `required` | ``Pin: `resolutions["lodash"] = 4.17.21` (not listed in the root package.json; via `<parent>`, from the triage)`` |

The last line takes its field and version from the event. It leaves out `; via …` when the parent is empty or `none`.
The parent is cut to `vuln.TARGET_MAX`. No label or other triage text appears in the line, and it passes
`hitl.clean_fact`. With no `cfg`, the "switched off" row is skipped.

**C9: `sync-prs` skips vuln runs** (D24). It does not depend on `vuln.transitive_pin` or the ecosystem.

- `pr_sync.SKIP_REASONS` gains `vuln`. `pr_sync.candidates` still returns a vuln run when `ci.keep_mergeable` lists the
  lane, and the pass reports it as `skip` `vuln` before it looks for a waiting record or reads GitHub, with
  `--dry-run` too. No record is created.
- `pr_sync_run.resume_record` refuses a record whose source run's pipeline is `vuln`, before it takes a slot. It pushes
  nothing and leaves the record as it is. The message says to resolve the conflict by hand and to `agentflow cancel`
  the record.
- `validate` warns on `ci.keep_mergeable` when it lists `vuln` and the pack has that lane. The message says that
  `sync-prs` skips its PRs.

**Compatibility.** Apart from C9, everything is an addition. A pack that lists `vuln` in `ci.keep_mergeable` still loads,
but its vuln PRs are no longer synced. A run started by an older engine has no `pin_checked` event, so its audit
runs the check once. A vuln run whose fix is already built without the pin then stops at `finish`.

### Contracts this module needs

All unchanged: `vuln.read_alert`, `vuln_bump.assess` and `parse_version`, the `triage_rendered` event,
`safeio.read_bytes`, `gitops.read_blob` and `verified_tree_paths`, `guards.snapshot` and `path_matches`,
`hitl.raise_hitl(..., human_only=)`, `hitl.clean_fact` and `policy.applicable`. What they do that matters here:

- `alert.json` keeps the patched versions in `advisories[].patched`. `read_alert` checks only the ids, so `pin_lane`
  checks the types of the other fields.
- `read_blob` returns None both for a missing file and for one it refuses or finds over the limit. Whether a file exists
  comes from `verified_tree_paths`.
- `auto_merge_synced` carries no `target`. Each such sync writes a `base_synced` first, so reading both is harmless.
  `head_adopted.target` is a branch name, not a commit, and it does not move the work tree, so it is not read.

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
- The proposal gets a short section that points here for D2–D24, and its wrong Testing row is fixed. **Its `Status:` line
  is left for a person to change.**
- `docs/feature-map.md` (`vuln-lane`), `ARCHITECTURES.md` §5 (two modules), and the playbook: §10, §14, the ways out of
  D9, and a note that a pin can linger after a parent upgrade.
- For D24: the playbook (§8 "Keeping ready PRs mergeable" and the `ci.keep_mergeable` line of §14) says `sync-prs` skips
  vuln runs and a person resolves their conflicts, and the `sync-prs` entry of `docs/feature-map.md` says the same.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_transitive_pin.py agentflow/tests/test_vuln_pin_lane.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_vuln_lane.py agentflow/tests/test_vuln_major.py agentflow/tests/test_config_edit.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_pr_sync.py agentflow/tests/test_pr_sync_run.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate      # must print "0 warnings"
```

## Project structure

New files: `agentflow/transitive_pin.py`, `agentflow/pin_lane.py`, and the tests `test_transitive_pin.py` and
`test_vuln_pin_lane.py`. The proposal's "Files" section lists the changed ones, to which this spec adds `conditions.py`
(C4), `config_validate_lanes.py` (where `vuln.*` is validated), `feature_lane.py` (C8), `pr_sync.py`,
`pr_sync_run.py` and `config_validate_hosts.py` (C9), `pack_fix.py` and `ARCHITECTURES.md`. `policy.py` needs no change.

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
| a pack with its own workflow and no `conditions:`, on a pip alert | the obligation does not apply (D19) |
| two `pin_checked` events on one tree, a pass and then a refusal | the obligation is missing (D20) |
| a bare `off`, `"off"` and `never` as the key's value | off with a warning; off; an error, and it runs as `required` |
| the engine default in a pack without the vuln lane | `validate` prints no warning (D22) |
| the PR line for `@babel/core` | the name appears only as inline code (D23) |
| an alert whose patched version does not parse, with a pin required | stops, and no resolver session starts |
| `sync-prs` with `vuln` listed and a conflicting PR of a vuln run, with and without `--dry-run` | `skip` `vuln`, no record, no GitHub read, nothing pushed |
| approving or retrying a waiting `pr_sync` record of a vuln run | refused, nothing pushed |
| `validate` on a pack whose `ci.keep_mergeable` lists `vuln` | a warning |
| issue 299: a consolidation of two locked major lines, in either order, alone and in a batch run | pin required |
| a consolidation whose pin is missing, a range or below the patched version, or that changes another package's pin | refused |
| a patch bump in one major line, with another major line locked | stays a patch bump, pin required |
| a major `override` with no `locked_versions`, or with one major line in it | shape only |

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
- [ ] `agentflow sync-prs` pushes nothing to the PR of a vuln run.
- [ ] A run whose check cannot run always reaches a person, and the message names the file and both ways out.
- [ ] No prompt, skill row or doc says that npm or pnpm 11 enforces `resolutions`.

## Limits

- `current_version` is the triage's claim, because the engine parses no lockfile. A triage that gives a wrong current
  version **and** the matching `minor` label avoids the pin. The human who approves the triage, and the reviewer, are the
  check on that.
- With npm and pnpm 11 the pin records the version and does not enforce it.
- `locked_versions` is the triage's claim too (issue 299). A consolidation whose triage leaves it out, or names only one
  major line in it, is checked for shape only, so a missing pin passes. The fact is also cut at `hitl.FACT_MAX`
  characters. A version line below 1.0 counts as line 0, so `0.1.x` and `0.2.x` are one line. The human who approves the
  triage, and the reviewer, are the check on all three.
- A package the root manifest lists itself is never checked, a consolidation included. A per-line entry already in
  `resolutions` can't be removed or left below the target: the fix raises it to the target beside the bare one.
- A vuln run's ready PR that starts to conflict is resolved by a person (D24). The runner does not check what that
  person pushes.

## Out of scope (deferred)

The issue's list, and also: checking `overrides` in `pnpm-workspace.yaml` (it matters more now that pnpm 11 reads
overrides only there), and a pin per major line (D3).

## Before the plan

One live `gh api` call on a repository with npm alerts, to see whether `dependency.manifest_path` is the lockfile or
`package.json`. It was not made for this draft. The rule uses only the folder, so it works either way.

## Changes made by issue 306

[Issue 306](agentflow-issue-306.md) amends this spec. In each folder that holds an npm target, the pin check also reads `pnpm-workspace.yaml`, in the engine process and from the parser's events only. With a non-empty `resolutions`, `resolutions` must hold every override of the workspace file with the same value, and an override of a target must be the exact target version. The workspace file does not have to carry an override for a target, and it may keep other packages' overrides: the branch may not add, remove or change one (a folder with a major target leaves that to the reviewer), and may not remove the file or its overrides. `package.json`'s npm `overrides` and `resolutions` must agree for a target. The lane also runs the frozen installs (`gate_sets.lockfiles`) after the patch.

## Open Questions

None.

**Resolved (2026-12-22)**

- Idea questions q1–q9, all answered A: D1–D9.
- Issue 299, both questions answered A (2026-12-26): a consolidation replaces what D2, D3 and C7 said of it, and one
  vulnerable line among several still asks a human.
- Whether the newest pnpm still reads `resolutions`: I found no sign that 11.29.0 does ("What each package manager does
  with the pin").
- **Q10 — `sync-prs` and vuln runs.** `sync-prs` skips their PRs, does not continue a waiting record of one, and
  `validate` warns about the listing (D24, C9).
