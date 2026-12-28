# Spec: Gates, `doctor` and CI fixes: less waiting in every lane — V1

Status: proposed

**Depends on:** none

The second spec of module `issue-306`, from GitHub issue #306. It holds the issue's parts 4–6, which change every lane.
[`agentflow-issue-306.md`](../specs/agentflow-issue-306.md) ("the vuln spec") holds parts 1–3 and is the module's own spec:
the runner's approval check reads only that file. One plan builds both, parts 1–3 first, in one PR. Line numbers are from
`3ff4954b`. E1–E4 are answers to the idea questions; E5–E19 were settled in the idea step or derived from the issue and the
code.

In short:

- At the affected tier, a gate whose `inputs` match no changed file is skipped. The full tier and the final evidence don't
  change.
- `gates.<name>.needs` names the gates a gate depends on, and they run with it.
- `init` proposes `inputs` for a gate that lives in its own subfolder, and names every CI test job.
- `doctor` warns when a local tool's version differs from CI's, when a CI check has no gate, and when a lockfile has no
  frozen install.
- The vuln lane runs a frozen install for each lockfile it changed, before the push.
- A CI fix starts when the first check fails, while the others still run.

## Objective

**The problem.** In the issue's run, 69 of 145 minutes were spent waiting for CI and 31 on local gates.

- A fix round at the affected tier runs every gate that has no `affected` command in full, even for a part of the
  repository the change never touched.
- The failures CI found could have shown up locally, but no gate ran the check, or the local tool had another version.
- The runner reads a failed check only once every other check has finished (`ci_lane.py:348`), so a two-minute lint failure
  waits for a thirty-minute test job.

**Who it is for.** Everyone who runs agentflow, and a person who sets up a pack with `init` and `doctor`.

**Success** is a shorter run with the same proof at the end: nothing that was evidence before is replaced by a skip.

## Part 4: run only the gates a change needs

### 4.1 The skip

`gates._tiered` (`gates.py:372`) runs a gate with no `affected` command in full at every tier. The new rule applies when the
tier is `affected`, the gate has no `affected`, and its `inputs` are not empty:

| Changed paths | Result |
|---|---|
| at least one matches `inputs` | the gate runs in full, as today |
| none matches | skipped: `skipped: true`, `tier: affected`, reason `no changed file matches its inputs` |

- Paths match as they do for the reuse hash of `inputs`, and **a deleted file counts as changed**.
- A gate without `inputs` always runs. A gate with `affected` keeps today's rules.
- **A skip is never evidence.** It carries the tier `affected`, so `deferred_full` still reports that the full set is owed on
  the final tree, and `reusable_passes` never reuses it.
- The full tier skips nothing new. `setup` gates are never skipped by this rule.

**The changed paths must be complete.** For a CI fix, the affected tier's paths are today only those the failed checks point
to (`ci_lane._ci_fix_paths`), computed before the fix session runs. A file the session then edits is missing, and with the
skip its gate would not run. The list becomes the union of those paths and what the step itself changed, committed or not.
When what the step changed can't be read, the tier is `full`.

### 4.2 `needs`

`gates.<name>.needs: [build]` says that a gate reads another gate's output.

- When a gate runs, the gates it needs run too, and theirs, each once and before it. This holds at both tiers, and also when
  a needed gate is outside the set the step asked for.
- A needed gate runs its own `run` command, never its `affected` one, and is not skipped by 4.1.
- It is not run again when its last real run in this run is a pass that `reusable_passes` would reuse now. A skip in
  between doesn't matter; a failure does.
- When a needed gate fails, the gate that needs it still runs, as every gate does after a failure today.
- A gate that is skipped pulls nothing in.

`validate` refuses: a value that isn't a list of names, an unknown gate, the gate itself, a cycle (it names the cycle), and a
needed gate in another `group`, because groups run at the same time. An undeclared dependency makes the gate fail, or run on
stale output of an earlier gate in the worktree. Neither is final evidence, because the full set still runs.

### 4.3 What `init` proposes

- **`inputs`** for a gate detected in a subfolder: `["<folder>/**"]`, but only when the folder has its own lockfile and no
  workspace above it includes it. For any other subfolder gate `init` prints a note that `inputs` could be set. The files may
  read shared code that `init` can't see, so the pack's comment asks the person to check it before `gates_confirmed: true`.
- `validate` already warns, once any gate has `inputs`, for each verify gate without. That stays.
- **Every CI test job.** `Detected.ci_test_job` becomes `ci_test_jobs`, a tuple of the distinct jobs behind the verify gates
  that are no fast checks, in order, at most 10. The commented `ci_checks:` line of the new pack lists them all, and a job
  whose check name can't be written keeps today's note.

## Part 5: find CI's failures before CI does

### 5.1 The version check in `doctor`

A new module, `agentflow/ci_tools.py`, reads which tool versions CI states, from the workflow files at the base branch,
through git, as `detect.py` does. It runs nothing.

| Tool | Read from |
|---|---|
| Node, Python, Go, uv | `actions/setup-node`, `setup-python`, `setup-go` and `astral-sh/setup-uv`: their version input or the version file it names |
| pnpm | `pnpm/action-setup`'s `version`, else `packageManager` in the root `package.json` |

- Only a plain version counts: one to three numeric parts, with an optional `v` and a trailing `.x`. A range, `latest`,
  `lts/*`, a `${{ … }}` expression or a matrix gives **no row**, not a warning.
- Only the parts CI states are compared: `22` accepts any 22. When CI states several versions, matching one is enough.
- Only tools that a gate's command runs are checked. The local version comes from `<tool> --version`, through
  `run_bounded`, in an empty temporary folder, so a repository's own settings can't redirect it.
- A package manager that `packageManager` pins, or whose command names its own version, is not compared, because the version
  on PATH isn't the one that runs.
- The row is `warn`, never `fail`: `node 20.11 here, CI uses 22 (.github/workflows/ci.yml)`.

### 5.2 CI checks with no gate

`doctor` compares the CI steps that `detect` can read with the pack's gates. A step is covered when a gate **of the same
folder** has the same kind: test, lint, types, format or build, by the word lists `detect` already uses. The steps left over
make one `warn` row, with the first 10 and a count: `CI runs these with no gate here: lint (web), types (api)`. A step
with no name, or whose name another listed step of the folder has, is shown by its command, cut to 80 characters. A step
`detect` can't read (a `uses:`, a matrix, a service container) is not listed.

### 5.3 The frozen install

A frozen install fails when the manifest and the lockfile disagree. Its command and its manager's version belong to the
repository, so the pack states it (E3):

```yaml
gates:
  web_lockfile:
    run: npx --yes pnpm@10.4.1 install --frozen-lockfile --lockfile-only --ignore-scripts
    cwd: web
    inputs: [web/package.json, web/pnpm-lock.yaml, web/pnpm-workspace.yaml]
gate_sets:
  lockfiles: [web_lockfile]
```

- **`gate_sets.lockfiles`** is a set name the engine knows. It is optional. `validate` refuses a member without `inputs`,
  and warns when the set exists and `vuln` is not in `lanes`.
- **When it runs.** Only in the vuln lane, and only the members whose `inputs` match a file changed since the merge base. It
  runs at the same moments as the pin check of the vuln spec (its 3.4):

| Moment | On a failure |
|---|---|
| after `patch` | the fix loop, as for a build gate |
| at `advisory_green` | a stop for a person |
| the audit at `finish`, and each later push | a `gate_failed` stop |

- A pass is reused while no `inputs` file changed, so the later moments usually cost nothing.
- A gate that did not run is not recorded as passed. There is no new policy obligation.
- **`doctor`** warns for each lockfile at the base branch that no member of the set covers, up to 10. Existing packs get this
  row until someone adds the gate. The playbook gives the command for each manager.
- **`init`** proposes the gate for each lockfile it finds, when the pack gets the vuln lane, with the version CI states. The
  version goes into a command, so it must match `[0-9]+(\.[0-9]+){0,2}` in full. With no such version, `init` leaves the gate
  out and says so. A person confirms the result, as every proposed gate (`gates_confirmed`).

| Manager | Command | Check by hand (below) |
|---|---|---|
| pnpm | `npx --yes pnpm@<v> install --frozen-lockfile --lockfile-only --ignore-scripts` | passed |
| npm | `npx --yes npm@<v> ci --dry-run --ignore-scripts` | passed |
| Yarn 2+ | `yarn install --immutable --mode=skip-build` | failed: it writes to the work tree, so `init` does not propose it |
| uv | `uv lock --check` | passed |

A manager without a tested command is not proposed, only noted. At a workspace's root, the proposed `inputs` also name the
members' manifests (`**/package.json`, or `**/pyproject.toml` for uv), so a member's change runs the gate.

## Part 6: start the CI fix early

### 6.1 When it starts

`ci_lane._wait` returns `fail` while other checks are still pending when all of these hold:

1. a check has failed (the bucket `fail`; a cancelled check waits, because a cancel is often a side effect);
2. fix rounds are left (`fixes < ci.fix_rounds`);
3. the failed check's log can be read now.

Otherwise it waits, as today. Manual and held checks, timeouts and the watch past `timeout_min` don't change.

**Reading the log.** `gh run view --log-failed` refuses while the workflow run is still going, even for a job that has
finished. The forge protocol therefore gains one method:

```python
def early_log(self, wt: Path, check: Check) -> str | None:
    """The failed check's log while other checks still run, or None when it can't be read yet."""
```

GitHub first asks REST for the one job's log (`actions/jobs/<id>/logs`, the id taken from the check's link and matched as
digits). Azure and GitLab use the reads they have. An error or an empty log is `None`, so the runner waits for the next poll.
If GitHub gives no job log during a run, the result is today's behaviour, not a failure.

### 6.2 What happens around the push

| The session | Then |
|---|---|
| committed a fix | The runner reads the checks once more before it pushes. A check that failed meanwhile, and was not yet handed to a session in this round, gets another session first. Then one push. |
| changed nothing | The runner waits until every check has settled. New failures get a session in the same round; if there are none, it reruns or stops, as today. |

- **One push is one round.** One `ci_round` event is written, with the names of every failed check its sessions had, and
  `early: true` when it started before the others finished. Each check name is handed over at most once per round, and a round
  has at most three sessions.
- If the checks can't be read before the push, the runner pushes. The new head gets fresh checks anyway.
- The push cancels or outdates the checks still running on the old head. Only the pushed head counts, as today, so a failure
  that comes later is seen on the new head and starts the next round.
- With no rounds left, the runner waits for every check before it stops, so the report is complete.
- A failed check that is the target branch's own fault still goes through `_moved_target_sync` first.
- After an interruption, `resume` finds the unfinished session as today. What the round already handed over is read from the
  run's events, not from memory.
- `pass`, the CI evidence, the dependency review and auto-merge still need every check to finish.

There is no setting for this. It starts no work that would not have started later.

## Contracts

| # | Contract |
|---|---|
| F1 | `Gate.needs: tuple[str, ...]`, empty by default. `gate_select.order(names, gates) -> list[str]` is pure: needed gates first, otherwise the asked order. |
| F2 | A skip by 4.1 is a `gate_result` with `skipped: true` and `tier: "affected"`. Readers need no change. |
| F3 | `Detected.ci_test_jobs: tuple[str, ...]` replaces `ci_test_job`. |
| F4 | `gate_sets.lockfiles`: optional, every member has `inputs`. |
| F5 | `early_log` on the forge protocol, implemented by every forge. It never raises. |
| F6 | `ci_round` gains `early: bool`. An older event without it reads as false. |

## Settings page

| Key | Section | Label | Kind | Owner | When unset |
|---|---|---|---|---|---|
| `gates.<name>.needs` | Gates and proof | under the gate's own row | read-only: covered by the `Locked` entry `gates.*` (`change="git"`) | the pack | not shown |
| `gate_sets.lockfiles` | Gates and proof | Gate set | read-only: covered by the `Locked` entry `gate_sets.*` (`change="git"`) | the pack | not shown |

**Why they are protected:** both decide which commands the runner runs and what a run must pass. The two wildcard entries
exist, because the pack chooses the names below them. The plan has one task for the keys: `validate`, a `test_config_edit.py`
case for each, and their playbook §14 lines.

## Security

`detect.py` and `init.py` are on the pack's security list, and parts 4 and 5 are planned and reviewed under the overlay.

- **Workflow files are untrusted.** They are read at the base branch through the reader and the limits `detect.py` has.
  `doctor` runs no command it found in one.
- **A version that becomes a command.** Only `init` does this, only after the full match above, and a person confirms it.
- **The frozen install runs with `--ignore-scripts`** or its equivalent, so a changed dependency's install scripts don't
  run. It runs in the gate environment, which holds no host token.
- **`<tool> --version`** runs the tool on the operator's PATH, never one from the repository.
- **A CI log is untrusted text.** The early log goes through the same limits and the same prompt framing as today's.

## Project structure

| File | Change | Size now |
|---|---|---|
| `agentflow/gate_select.py` | new, pure: `_affected_paths`, `_render_affected`, `affected_gate` and `_tiered` move here; the skip and `order` | – |
| `agentflow/gates.py` | shrinks; calls the new module | 1066 |
| `agentflow/gate_config.py` | new: `Gate`, `Affected` and `_build_gates` move out of `config.py`, which re-exports the names | – |
| `agentflow/config.py` | shrinks | 2061 |
| `agentflow/step_gates_lane.py` | the union of paths; runs the `lockfiles` set | 255 |
| `agentflow/config_validate_lanes.py` | `needs`, `lockfiles` | 719 |
| `agentflow/ci_tools.py` | new, pure: the versions CI states | – |
| `agentflow/doctor_ci.py` | new: the three `doctor` checks. `doctor.py` is over the limit, so an existing gate check moves here to make room for the calls | – |
| `agentflow/detect.py`, `agentflow/init.py` | `ci_test_jobs`, `inputs`, the lockfile gates. `detect.py` has 17 lines left, so new logic goes in a module beside it | 983, 842 |
| `agentflow/ci_early.py`, `agentflow/ci_early_lane.py` | new: the pure rules of part 6, and the mixin. `_fix` and `_report` move here | – |
| `agentflow/ci_lane.py` | shrinks: it has one line left | 999 |
| `agentflow/forge.py` and the three forges | `early_log` | 471 and others |

**Docs:** the playbook (§8 on the CI step, §12, §13 with the frozen install commands, §14 for `needs`, `inputs` and
`lockfiles`), `docs/feature-map.md`, `ARCHITECTURES.md` §5 and §6, and `SETUP.md` if it lists `doctor`'s rows.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gate_select.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ci_early.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ci_tools.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate          # must print "0 warnings"
bin/agentflow doctor
```

The full suite runs in CI only.

## Code style

A pure rule module beside the mixin that uses it, as elsewhere in the engine:

```python
def ready_early(checks: Sequence[Check], fixes: int, fix_rounds: int, handed: Collection[str]) -> list[Check]:
    """The failed checks a fix session can start on while others still run; empty means keep waiting."""
    if fixes >= fix_rounds:
        return []
    return [c for c in checks if c.bucket == "fail" and c.name not in handed]
```

## Testing strategy

Tests come first. No test calls a model, a forge or a package manager.

- **Skip:** a match, no match, a deleted file, no `inputs`, a gate with `affected`, and the full tier. After a run with
  skips, the full set is still owed and still runs.
- **Paths:** a CI fix session that edits a file outside the failed checks' paths runs that file's gate.
- **`needs`:** the order, a chain, a shared need run once, a need outside the set, a need whose last run failed, and each
  `validate` refusal.
- **`init`:** a subfolder with its own lockfile, one inside a workspace, two test jobs, and a version that isn't plain.
- **`ci_tools`:** each source, each form that gives no row, and several versions.
- **`doctor`:** each new row, its limit of 10, and that no row is ever `fail`.
- **Lockfiles:** runs only for a changed lockfile, a failure at each moment, a pass reused, and nothing in a feature run.
- **CI:** a failure with others pending; a second one during the session; one after the push; a session that changes nothing;
  no readable log; a cancelled check; the last round; a resume in the middle of a round. The tests drive the clock and the
  `gh` stand-in.

## Boundaries

- **Always:** keep the full set owed after any skip. Count a push as one round. Fall back to waiting when a log can't be
  read. Read CI files at the base branch. Move code out before adding to a file at its limit.
- **Ask first:** skipping anything at the full tier; making a `doctor` row fail; running the frozen install in other lanes;
  adding a policy obligation for it; starting a fix on a cancelled check.
- **Never:** count a skip as evidence; run a command found in a workflow file from `doctor`; put an unmatched version in a
  command; merge or mark a PR ready before every check has finished; change `agentflow/tests/fixtures/explain/*.txt`; name a
  project in the engine.

## Success criteria

- [ ] 1. At the affected tier, a gate whose `inputs` match no changed file is skipped, and the final evidence is still a full
      run.
- [ ] 2. A gate that needs another gate's output still runs correctly, with `needs`, at both tiers.
- [ ] 3. `validate` refuses an unknown name and a cycle in `needs`, and a `lockfiles` member without `inputs`.
- [ ] 4. `init` proposes `inputs` for a gate in a subfolder with its own lockfile, and names every CI test job.
- [ ] 5. `doctor` warns about a tool version that differs from CI's, and about a CI check with no gate.
- [ ] 6. `doctor` warns about a lockfile with no frozen install.
- [ ] 7. A vuln run whose lockfile fails its frozen install does not push.
- [ ] 8. A CI fix starts while other checks still run.
- [ ] 9. A check that fails later, before or after the push, is still handled, and a push counts as one round.
- [ ] 10. The golden files are byte-identical, `validate` prints "0 warnings", and the `portability` gate and lint pass.

## Checks by hand

Before the PR is marked ready, whoever builds this records the result here:

- **pnpm.** On 10, 11 and 12, the command of 5.3 fails on a lockfile that doesn't match and passes on one that does, and
  writes nothing to the work tree. **Result: passes** (2026-12-27; pnpm 10.4.1, 10.34.10, 11.29.1 and 12.31.0, on a toy
  project with one dependency and a `preinstall` script, run with `--dir`). The match exits 0; the stale one exits 1 with
  `ERR_PNPM_OUTDATED_LOCKFILE`; `git status --ignored` shows no new or changed file, and the script did not run.
- **npm and Yarn.** The same for their commands. A command that fails the check is not proposed by `init`.
  - **npm. Result: passes** (npm 10.9.11, 11.21.3 and 12.2.3, run with `--prefix`): exit 0 on the match, exit 1 (`EUSAGE`)
    on the stale lockfile, nothing written, no script run.
  - **Yarn. Result: fails** (Yarn 4.6.0, run with `--cwd`): it passes on the match and fails on the stale lockfile, but on a
    checkout without them it writes `.pnp.cjs` and `.yarn/install-state.gz`, which git shows unless the repository ignores
    them. **`init` does not propose it** (`detect_folders.TESTED`).
- **uv. Result: passes** (uv 0.13.8, `uv lock --check`, run with `--directory`): exit 0 on the match, exit 1 on a changed
  requirement, nothing written.
- **GitHub's job log during a run.** REST returns the log of a finished job while its workflow run is still going. GitHub's
  documentation doesn't say, and this step's `gh` call to look at a live run was denied. If it returns none, a fix can start
  early only when the failed job is in another workflow run that has finished. **Result: pending.**

## Out of scope (deferred)

- How long a repository's own CI takes, or its runners.
- Changing any one repository's pack or CI workflow.
- Working out `needs` or `inputs` from what a gate reads.
- The frozen install outside the vuln lane.
- Cancelling CI jobs that a new push made pointless.

## Decisions

### From the idea questions (each answered as recommended)

| # | Decision |
|---|---|
| E1 | Two spec files, one plan, one PR (q1). |
| E2 | `gates.<name>.needs` is a new key: a gate that runs also runs the gates it needs. `validate` refuses unknown names and cycles. An undeclared dependency gives a failing gate, not a false pass. (q6) |
| E3 | The frozen install is a gate the pack states per lockfile. `init` proposes it with CI's version, the vuln lane runs those whose lockfile changed, `doctor` warns about a lockfile with none, and existing packs must add it. (q7) |
| E4 | The fix starts at once, and the runner reads the checks again before it pushes. A failure that appeared meanwhile is fixed before the same push, and both count as one round. A session that finds nothing to change makes the runner wait for the other checks before it reruns or stops. (q8) |

### Settled in the idea step, or derived

| # | Decision | Why |
|---|---|---|
| E5 | The full tier and the final evidence don't change. | The saving comes from the rounds in between, not from the proof. |
| E6 | A skip has the tier `affected`. | `deferred_full` then owes the full set with no new code. |
| E7 | A deleted file counts as changed. | Deleting a source file can break the gate that reads it. |
| E8 | The affected tier's paths include what the step changed. | Without it, the new skip could hide a gate that the CI fix itself broke. |
| E9 | A needed gate runs its whole command. | A partial build is not the output the other gate reads. |
| E10 | A need in another `group` is refused. | Groups run at the same time, so the order would not hold. |
| E11 | `init` proposes `inputs` only for a folder with its own lockfile outside a workspace. | Any other folder may read shared code, and a wrong `inputs` skips a gate that mattered. |
| E12 | `doctor` compares only versions CI states plainly, and only warns. | A guess would warn about nothing, and a warning must not block a run. |
| E13 | Coverage is judged by folder and kind of check, not by command text. | The same check is often written differently in CI and in a pack. |
| E14 | The set has a fixed name, `gate_sets.lockfiles`. | The engine must know which gates to run, and `gate_sets` already holds that kind of choice. |
| E15 | Its members need `inputs`. | That is how the runner knows which lockfile each one is for. |
| E16 | No obligation is added for it. | An obligation would fail every existing pack that has no such gate. |
| E17 | A cancelled check doesn't start an early fix. | Its cause is usually another job's failure. |
| E18 | A round has at most three sessions. | It bounds the cost when checks keep failing one after another. |
| E19 | The early start has no setting. | It does the same work sooner, and falls back to waiting. |

## Open Questions

None.

## Next step

After approval: `api-and-interface-design` for F1–F6, then `writing-plans`, with the vuln spec's parts first.
