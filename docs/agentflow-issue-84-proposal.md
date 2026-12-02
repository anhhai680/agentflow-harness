# Proposal: gates verify only what changed, CI's full suite can be the evidence, and a running gate shows progress

Status: proposed

**Depends on:** none

Source: GitHub issue #84, whose design was settled in a grilling session, plus the run's answers to six follow-up
questions (q1–q6, all taken as recommended, recorded under "Decided behaviour" below). This proposal is the spec.
Every claim about today's code was checked on the branch at `b93d3ad`.

## Objective

A pack whose `verify` set holds a slow test suite makes every run wait on it, and the wait looks like a hang. On
three `feature` runs of this repository (issues #74, #76, #81, 2026-12-02), the engine's full suite took 69–80+ min
with three runs on one laptop (12 min 41 s with `pytest -n auto`). One failing test cost the full suite at least
twice locally and once more in CI, about 2.5 h, and nothing was visible for an hour at a time. Any pack with a long
test gate has the same problem.

This change makes four things true:
1. **A running gate is visible.** Its log is written as output arrives, and `status`, `agents` and the dashboard
   show how long it has run, against its timeout and its usual duration, with its last output line (G1).
2. **A timeout is not a code failure.** A timed-out gate never resumes the agent. The runner waits for the other
   full-tier gates on the machine, retries once, then stops `gate_timeout` (G3).
3. **A failing gate runs the full suite at most twice locally.** Each fix attempt first runs the gate's `affected`
   command on the changed paths and the failed test files, and only a pass there pays for the full run (G2).
4. **A pack can make CI the full-suite evidence** (`verify.evidence: ci`). Local verify then runs only what changed,
   and the PR stays draft, unmerged, until the pack's named CI checks pass on the exact commit the runner pushed. A
   run that touches the CI it is judged by, or whose checks never appear, falls back to the local full suite by
   itself (CI evidence). The draft PR also opens after `verify` by default, so CI overlaps review (G4), and the
   starters, `init` and the playbook get the fast path (G5).

**User:** a maintainer whose pack has a slow test gate (this repository's `engine_tests`), running agentflow
unattended or watching a run from the dashboard.

**The one hard rule (the engine floor):** no PR is marked ready, and nothing merges, without a full green run of the
verify set on the pushed commit, either locally on the final tree (as today) or in the pack's named CI checks on
that exact sha.

### Today (checked on the branch)

1. `gates._shell` (`gates.py:182`) reads the gate's output with `proc.communicate(timeout=…)`, and `_run_gate`
   (`gates.py:340`) writes `<gate>.log` only after the command returns (`safeio.write_text`, `gates.py:354`). Nothing
   records that a gate has started: the only event is `gate_result` (`record_results`, `gates.py:634`).
2. Every gate gets the one timeout `defaults.gate_timeout_min` (default 30, `_run_resolved`, `gates.py:446`). A
   timeout is a failure with the reason `timed out after N min` and `exit_code: None` (`gates.py:358`), the same
   `exit_code` a gate that couldn't write its log gets.
3. The step loop (`lanes.py:1102–1119`) treats every failed gate alike: while `sr.fixes < defaults.fix_attempts` it
   resumes the session with the gate output and reruns the step's whole gate set (`fix_attempt`); a timeout is
   "fixed" the same way.
4. The `affected` tier exists (`gates._tiered`, `gates.py:309`; `affected_gate`, `gates.py:298`;
   `Gate.affected: Affected {run, paths}`, `config.py:658`), but only steps with `gate_tier: affected` use it:
   `review/fix_findings` and `ship/finish.sync` (`defaults/config.yaml:352`, `:364`). An affected-tier result is
   never evidence (`gates.deferred_full`, `gates.py:327`), so the full set still runs on the final tree.
5. The conformance audit (`conformance.audit`, `conformance.py:352`) runs at `finish`, before the push, and itself
   runs every gate of an obligation that has no evidence on the final tree. The engine floor's `verified` obligation
   is `require: ["step:verify"]` plus `gates:verify` (`defaults/config.yaml:150`).
6. `ci.early_pr_after` defaults to `""` (`defaults/config.yaml:264`), so the draft PR, and CI, start at `finish`,
   after review. `ci` is a workflow key: a pack with its own `ci:` block (this repository's) replaces the default
   block, and the code reads `early_pr_after` with `.get`.
7. The throughput proposal's decision 3 ("There is no `ci_equivalent` evidence",
   `docs/specs/agentflow-throughput-proposal.md` §10) says CI never satisfies `gates:verify`. This proposal reverses
   it for packs that opt in.
8. The starters' test gates (`starters/python-uv`: `uv run pytest -q`, `node-pnpm`: `pnpm test`, `go`:
   `go test ./...`) have no `affected` command, so a new pack never gets the fast path.
9. The `ci` step's `fix:` sub-step already forbids `.github/workflows/**` (`defaults/config.yaml:370`), and runs the
   full `verify` set.
10. `run_cap.py` already keeps machine-wide state as files under `pack.user_state_root()` (`run_cap/<n>.lock`).

### Decided behaviour (not up for change in this proposal)

From the issue (summarised; the issue's text is the record):
- The keys in the Config table below, with their defaults.
- **Where the full suite runs:** `verify.evidence: local | ci` (default `local`). With `ci`, local verify runs the
  `affected` tier, and the full-suite evidence is `verify.ci_checks`, all passing on the exact commit the runner
  pushed. The PR stays draft and unmerged until they pass. `finish`'s audit marks `gates:verify` as waiting on CI,
  and the `ci` step records the CI evidence before it marks the PR ready or merges it. Automatic fallback to the
  local full suite on the final tree, with no human: when the run changed a path under `verify.ci_paths` compared
  with its fork base, or when the named checks never appear (`ci_evidence_missing`). The `verified` obligation now
  means a full green run on the pushed commit, local or in the named checks.
- **What changed:** the `affected` command gets every changed path, source files included, plus, with
  `graph.enabled`, the test files that import them according to `graph impact`. No tests mapped: the gate is
  skipped, and the PR body's verification section lists the changed files that had no local tests. When CI fails,
  `ci.fix` runs only `affected` locally (the changed paths plus the git-tracked test files named in the failing
  check's log), then pushes again.
- **G1:** the log is written as output arrives; a `gate_started` event carries
  `{key, gate, tier, cmd, timeout_s, expected_s}`, `expected_s` the median of earlier passing runs of the same
  command; the running-gate line `engine_tests · full · 63 / 90 min · ~70 min expected · last: "[ 91%]"`.
- **G2:** after a full-tier failure, each fix attempt first runs `affected` on the changed paths plus the failed test
  files, and the full gate only if that passes; at most two full runs. Failed files come from a JUnit report
  (`gates.<name>.report`), else from file paths in the output that git tracks and that match `affected.paths`. The
  report and the output are untrusted (the rules under G2 below), and the exit code alone decides pass or fail.
- **G3:** a timed-out gate never resumes the agent; the runner waits for the other full-tier gates that were running
  machine-wide, retries once, then stops `gate_timeout`, naming the gates it waited on. `gates.<name>.timeout_min`.
  `doctor` and `metrics` warn when a gate's median duration is above 70 % of its timeout.
- **G4:** the engine default of `ci.early_pr_after` becomes `verify`, for every pack (`Changed` in the changelog).
- **G5:** the `python-uv` starter's test gate ships `affected` and `report` (the others ship neither: decision 9);
  `detect` proposes a parallel-runner flag only when
  the repository already depends on one; a playbook §12 "Slow test gates" section. No counted-slot key.
- `full_suite_runs` also counts CI-evidence runs.
- Out of scope: `agents._signal_group` ignoring `PermissionError`, and this repository's own `engine_tests` gate and
  CI step changes (`pytest-xdist -n auto`, `affected`, `resource: engine_tests`). Both are a separate PR.

From the follow-up answers:
- **q1, scope of this run:** this spec covers the whole design. This run plans and builds **G1, G3 and G2**, which
  change nothing about the floor. A later run of this same spec builds **CI evidence** and **G4 + G5**.
- **q2, where the design lives:** a new proposal holds the issue's decided design, and throughput decision 3 gets one
  line saying it is reversed by it. (The file path: decision 7 below.)
- **q3, Settings:** the whole `verify` block is protected (`_PROTECTED_KEYS`), like `gates`, `gate_sets` and
  `policy`. `gates.<name>.report` and `timeout_min` are already covered: the `gates` block is protected whole.
- **q4, `verify.ci_paths`:** the engine default is a floor. `.github/workflows/**` always applies, and a pack's list
  only adds paths (e.g. `.gitlab-ci.yml`). `validate` warns on a list that tries to drop it (`[]` or `null`).
- **q5, the G3 wait:** it lasts at most one `timeout_min` of the gate that timed out; then the retry runs whether or
  not the other gates have finished.
- **q6, after the second full run fails:** the step stops the way an exhausted fix loop stops today
  (`exhausted_kind`, which the resolver or a human takes up). No third full run.

From the grilling of the Open Questions (2026-12-02, each as recommended):
- **7. Where the proposal lives (was Open Question 1).** `docs/agentflow-issue-84-proposal.md` is the new proposal
  and the only copy. No `docs/specs/agentflow-gate-time-proposal.md` is created, so nothing can drift; throughput
  decision 3 already points here.
- **8. G2's "changed paths" (was Open Question 2).** Paths changed since the tree the failing full run checked, plus
  the failed paths. The full run that follows a pass is the evidence, so the affected run only covers the fix.
- **9. Starters (was Open Question 3).** Only `python-uv` ships `affected` (`uv run pytest -q {paths}`) and a pytest
  `--junitxml` `report`. `node-pnpm` and `go` ship neither; playbook §12 "Slow test gates" shows how to add them.
- **10. Named checks (was Open Question 4).** A `verify.ci_checks` name matches by name only, from any app; each
  check's app and URL are recorded in `ci_evidence`. `ci_paths`, the agents' `gh` denial and the runner-only push are
  what keep a run from posting its own check.

### Acceptance criteria

Built by this run (G1, G3, G2):
1. With no new key set, every existing test passes, the golden `explain` files are byte-identical, and `ruff`,
   `validate` (0 warnings) and `test_portability.py` pass.
2. While a gate runs, its log file grows as the command writes, a `gate_started` event exists, and `status`,
   `agents` and the dashboard show the running-gate line; it disappears when `gate_result` is written.
3. A gate timeout never starts a fix session: the runner waits (bounded by q5), retries the timed-out gate once, and
   stops `gate_timeout` naming the waited-on gates if the retry also times out.
4. A failing full-tier gate with an `affected` command runs at most two full runs in a step, whatever
   `defaults.fix_attempts` is; after the second fails the step stops as an exhausted fix loop (q6).
5. A malformed, oversized, DOCTYPE/ENTITY-bearing or out-of-tree report gives "no paths", never a crash or a read
   outside the worktree.

Built by the later run (CI evidence, G4, G5):
6. A clean `local` run runs the full verify set once; a `ci` run runs it zero times locally and once in CI on the
   pushed commit, and its PR is marked ready only after the `ci_evidence` record.
7. A `ci` run that edits a `verify.ci_paths` path, or whose named checks never appear, falls back to the local full
   suite and still finishes with no human.
8. A pack with no `ci.early_pr_after` opens its draft PR after `verify`.

## Tech Stack

Python 3.12+, stdlib plus `pyyaml>=6` (no new dependency). The JUnit report is parsed with
`xml.etree.ElementTree` after a byte-level DOCTYPE/ENTITY refusal. `gh` is called by the runner only (CI evidence,
through `gitops._gh`). Tests use `fake_agent.py`, the fake `tests/bin/gh`, and small shell gates that print, sleep
and write report files.

## Commands

```bash
# while working: the files this change touches
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gates.py agentflow/tests/test_gate_live.py agentflow/tests/test_gate_timeout.py agentflow/tests/test_gate_report.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_agent_step.py agentflow/tests/test_views.py agentflow/tests/test_config_edit.py agentflow/tests/test_doctor.py agentflow/tests/test_signals.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_packaging.py --import-mode=prepend -q

# before finishing
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q   # 25-60 min
uvx ruff@0.17.4 check .                       # must print "All checks passed!"
bin/agentflow validate                        # must print "0 warnings"
git diff --exit-code agentflow/tests/fixtures/explain/   # the golden files are untouched
```

The plan picks the real test file names; the new ones above are suggestions.

## Project Structure

This run (G1, G3, G2):

| File | Change |
|---|---|
| `agentflow/gates.py` | `_shell` streams output to the log as it arrives (G1); `GateResult.timed_out`; per-gate `timeout_min`; `gate_started` emitted through a callback the caller passes (gates.py writes no event itself today, and keeps it that way); the machine-wide running-gate registry calls (G3); `report` read and removed (G2). |
| `agentflow/gate_report.py` (new) | The pure, untrusted-input rules of G2: `failed_paths(report_bytes, output_tail, tracked, patterns) -> list[str]`, the JUnit reader, the output path scanner, the 16 MiB and DOCTYPE/ENTITY refusals. Reads no file: its caller reads the report with `safeio`. |
| `agentflow/gate_registry.py` (new) | The machine-wide list of running full-tier gates: one file per gate under `<user_state_root>/gates_running/`, written with `safeio`, read fail-open (a dead pid or an unreadable file is not a running gate). `enter`, `leave`, `running(exclude)`. |
| `agentflow/lanes.py` | The step loop splits timed-out results from failed ones (G3 wait and retry, `gate_timeout` stop) and runs the failed-first round of G2 before a full rerun, counting full runs per step. |
| `agentflow/config.py` | `Gate.timeout_min`, `Gate.report`, their `validate` checks; `gate_timeout` among the stop kinds. |
| `agentflow/views.py`, `agentflow/dashboard_ui/*.js` | The running-gate line in `status`, `agents` and the run card, from the last `gate_started` with no later `gate_result` for the same key and gate, and the log's last line. |
| `agentflow/metrics.py`, `agentflow/doctor.py` | The "median above 70 % of its timeout" warning. |
| `agentflow/signals.py` | `full_suite_runs` unchanged in meaning for local runs; G2's affected rounds aren't counted as full runs. |
| Docs | Playbook §10, §12 (the running-gate line, timeouts), §14 (`gates.<name>.report`, `gates.<name>.timeout_min`); `ARCHITECTURES.md` (§5 module table, §6 gate step); `CLAUDE.md` (the new modules); `CHANGELOG.md`. |

The later run (CI evidence, G4, G5):

| File | Change |
|---|---|
| `agentflow/config.py`, `agentflow/defaults/config.yaml` | The `verify` block (`evidence`, `ci_checks`, `ci_paths`) and its checks; `ci.early_pr_after` read with default `verify`. |
| `agentflow/config_edit.py` | `verify` in `_PROTECTED_KEYS`. |
| `agentflow/conformance.py`, `agentflow/policy.py` | The `waiting_ci` status of `gates:verify`; the `ci_evidence` kind of evidence; the `ci_paths` fallback in `audit`. |
| `agentflow/ci_lane.py`, `agentflow/gitops.py` | Reading the named checks on the pushed sha, `ci_evidence` / `ci_evidence_missing` / `ci_evidence_fallback`, the missing-checks fallback, `ci.fix` at the affected tier with `verify.ci_paths` added to its `forbid`. |
| `agentflow/lanes.py`, `agentflow/graph_lane.py` | The `verify` step at the affected tier over the fork-base changes, with graph users. |
| `agentflow/verification.py`, `agentflow/feature_lane.py` | The PR body's "changed files with no local tests" lines. |
| `agentflow/starters/*`, `agentflow/detect.py`, `agentflow/init.py` | `affected` and `report` in the `python-uv` starter only (decision 9); `detect`'s parallel-runner flag; `init` proposing `verify.evidence: ci`. |
| Docs | Playbook §12 "Slow test gates", §14 (`verify.*`, the `ci.early_pr_after` default), §7/§8 (the CI evidence); `CHANGELOG.md` `Changed` for G4. |

## Design

### Config (each key ships with all four obligations)

| Key | Default | Settings | `validate` | Slice |
|---|---|---|---|---|
| `gates.<name>.timeout_min` | `defaults.gate_timeout_min` | covered: `gates` is in `_PROTECTED_KEYS` | a positive number (error otherwise) | G3 |
| `gates.<name>.report` | none | covered: `gates` is protected | a relative path with no `..` segment, not under `.git/` (error); a gate with `report` and no `affected` is a warning (it can't be used) | G2 |
| `verify.evidence` | `local` | `verify` in `_PROTECTED_KEYS` (q3) | `local` or `ci` (error otherwise) | CI evidence |
| `verify.ci_checks` | none | protected | required with `ci`: a non-empty list of non-empty strings (error); set with `local`: a warning | CI evidence |
| `verify.ci_paths` | `[".github/workflows/**"]` | protected | a list of glob strings; `[]` or `null` is a warning, since the engine's entry still applies (q4) | CI evidence |
| `ci.early_pr_after` (new default) | `verify` (was `""`) | already a CI Settings field (`config_edit.py:248`) | unchanged check; when the pack has no `verify` phase, a missing key means `""` | G4 |

Each key gets a `test_config_edit.py` case (the protected ones: the Settings page can't change them) and a playbook
§14 line. The effective `ci_paths` is always `[".github/workflows/**", *pack list]`.

### G1: live gate output

- `_shell` keeps the process group, `start_new_session`, the `live` registry and the kill rules. It reads stdout in
  a reader thread (or a `selectors` loop; the plan chooses) and appends each chunk to the gate's log, opened once
  with `safeio` (never through a symlink), starting with the `$ <cmd>` line it writes today. It keeps an in-memory
  tail bounded in bytes for `GateResult.tail`; the whole output is in the log, not in memory.
- `gate_started` is emitted, through a callback from `run_gates`' caller, just before the command starts (after the
  `resource` lock is taken, so a waiting gate doesn't look like a running one):
  `{key, gate, tier, cmd, timeout_s, expected_s}`. `cmd` is the `command_digest`. `expected_s` is the median
  `duration_s` of the last 20 passing full-tier `gate_result`s with the same `cmd` in this repository's runs, or
  `null` with fewer than 3. An affected-tier start gets `expected_s: null` (its duration varies with its paths).
- The running-gate line is derived, never stored: the last `gate_started` of a key and gate with no later
  `gate_result` for them, while the run's runner process is alive. The elapsed minutes come from the event's `ts`.
  `last:` is the log's last non-empty line, read from at most the last 4 KiB through `safeio`, with control
  characters and ANSI escapes removed, cut to 60 characters and quoted. It is untrusted text: the dashboard puts it
  in the page as text, never as HTML.

### G3: a timeout is not a code failure

- `GateResult.timed_out` is set only on the `code is None` path of `_run_gate`; `exit_code` stays `None`.
- `run_gates` registers each full-tier gate in `gate_registry` while its command runs (`enter` before, `leave` in a
  `finally`). An entry holds the runner's pid, the repo id, the run id, the gate name and the start time.
- In the step loop, when a step's results include timed-out gates:
  1. Snapshot `gate_registry.running()` minus this gate: the gates being waited on.
  2. Emit `gate_timeout_wait {key, gates, waited_on, max_wait_s}` and wait until none of them is still registered,
     or for at most the timed-out gate's own `timeout_min` (q5), polling; a pause or cancel ends the wait the way
     `run_cap`'s does.
  3. Rerun only the timed-out gates, once, at the same tier.
  4. If any of them times out again, stop with the new kind `gate_timeout`, whose message names the gate, its
     timeout and the gates waited on. Otherwise its results replace the timed-out ones.
- Only then do failures go to the fix loop, as today. A timeout never becomes a `fix_attempt` and never counts
  against `fix_attempts`.
- `gate_timeout` is not in the engine's default `autonomy.resolve_kinds`: a resolver can't make a machine less
  loaded. A pack may add it.
- `doctor` and `metrics` warn for a gate whose median passing duration (as `expected_s`) is above 70 % of its
  `timeout_min`.
- The agent watchdog (`lanes._idle_s`) keeps using at least `defaults.gate_timeout_min` while a tool call is open;
  it takes the largest `timeout_min` of the pack's gates instead, so a raised per-gate timeout doesn't trip it.

### G2: fix rounds start with the failed tests

Applies to a step with `fix_loop` whose failed gate ran at the full tier and has an `affected` command. A gate with
no `affected` keeps today's loop: there is nothing cheaper to run first.

1. The first full run fails. The runner works out the gate's **failed paths** (below), and the fix attempt's prompt
   lists them with the output, as today.
2. After each fix attempt, the runner runs the failed gates at the affected tier on: the paths changed since the
   tree the failing full run checked (not since the fork base: the full run that follows a pass is the evidence, so
   the affected run only covers the fix; decision 8), plus the failed paths (each filtered by `affected.paths` and the existing
   `_affected_paths` rules). This is a `gate_result` with `tier: "affected"`, never evidence.
   - It fails: the next fix attempt gets its output; no full run.
   - It passes, or it has no paths at all: the step's whole gate set runs at the full tier (with today's reuse).
3. A step makes at most **two** full runs of a gate with `affected`. The second full run failing stops the step as
   an exhausted fix loop (`exhausted_kind`, q6), even with `fix_attempts` left. Running out of `fix_attempts` in
   the affected rounds stops it the same way.

**Failed paths**, all of it untrusted input:
- With `gates.<name>.report` set: the runner deletes any file at that path before the gate runs, reads it after the
  gate with `safeio` (no symlink, inside the gate's `cwd`, which is inside the worktree), refuses a file over
  16 MiB, and deletes it again so it is never committed. `gate_report.failed_paths` refuses bytes that contain
  `<!DOCTYPE` or `<!ENTITY` (case-insensitive), then parses with `ElementTree`. Each `testcase` with a `failure` or
  `error` child gives its `file` attribute, or else the tracked path its `classname` names (dots read as path
  separators, the longest prefix that git tracks wins). Any parse error gives no paths.
- With no report, or a report that gave none: path-like tokens of the gate's output tail that git tracks.
- Every candidate must be a relative path git tracks in the worktree, match the gate's `affected.paths`, and pass
  the existing `_affected_paths` rules; the list is capped at `MAX_AFFECTED_PATHS`. Nothing from the report or the
  output decides pass or fail: the exit code alone does.
- `fix_attempt` gains `failed_paths` (the count and the first 20) so `signals` and the dashboard can show them.

### CI evidence (the later run)

- With `verify.evidence: ci`, the `verify` step runs `gate_sets.verify` at the affected tier on every path changed
  since the fork base (`state.base_sha`), plus, with `graph.enabled` and a pinned graph, the test files that import
  them (`graph impact` users that match `affected.paths`). A gate with no mapped path is skipped, and those changed
  paths are listed in the PR body's verification section as "changed files with no local tests". A gate with no
  `affected` command runs at the full tier, as today.
- `finish`'s audit: when the run changed no `ci_paths` path since the fork base, `gates:verify` is `waiting_ci`
  (neither met nor missing; `block` mode doesn't stop on it) and the audit runs no verify gate. When it did, the
  audit emits `ci_evidence_fallback {reason: "ci_paths", paths}` and runs the full set locally on the final tree, as
  a `local` pack does.
- The `ci` step, after the checks pass on the pushed sha: it reads each `verify.ci_checks` name on that sha (a check
  matches **by name only**, from any app, so any CI provider works; decision 10). All
  present and `success`: it emits `ci_evidence {sha, checks: [{name, conclusion, app, url}]}`, refreshes the PR body's
  Conformance section, then marks the PR ready or merges it. A named check that fails is an ordinary CI failure.
  A named check missing after `ci.appear_min`: `ci_evidence_missing {sha, missing}`, then the local full suite on
  the pushed tree; its pass is the evidence; its failure goes to the `ci.fix` loop like a failing check.
- `ci.fix` runs its gates at the affected tier (the changed paths plus the git-tracked test files named in the
  failing check's log, through the same `gate_report` path rules), and its `forbid` gains the effective `ci_paths`.
  Every new push needs new evidence on the new sha.
- `full_suite_runs` counts a `ci_evidence` as one full run.
- Throughput decision 3 is reversed for packs that set `verify.evidence: ci`; `local` packs keep it as written.

### G4 and G5 (the later run)

- `ci.early_pr_after` is read as `cfg.ci.get("early_pr_after", "verify")`, so a pack's own `ci:` block without the key
  also gets it; `early_pr_after: ""` keeps the old behaviour. A pack with no `verify` phase gets `""`.
- The starters and `detect`/`init` as in the issue, except that only `python-uv` ships `affected`
  (`uv run pytest -q {paths}`) and a pytest `--junitxml` `report` (decision 9). `node-pnpm` (`pnpm test` names no
  runner) and `go` (`go test` writes no JUnit by itself) ship neither, and the playbook section below shows how to
  add them.
- The playbook §12 "Slow test gates" section: parallel runners, `affected`, `report`, `timeout_min`,
  `early_pr_after`, `verify.evidence`, and `gates.<name>.resource` to keep parallel suites from overlapping.

## Code Style

Follow the existing split of a pure rule module beside the code that acts on it (`route.py` + `route_lane.py`,
`auto_merge.py`). Untrusted input is read by the caller and judged by a pure function that never raises:

```python
REPORT_MAX_BYTES = 16 * 1024 * 1024
_REFUSED = (b"<!doctype", b"<!entity")


def failed_paths(report: bytes | None, tail: str, tracked: Collection[str], patterns: Sequence[str]) -> list[str]:
    """The tracked test files a failed gate run names: its JUnit report's failing cases, else its output's path-like
    tokens. Untrusted: a refused or malformed report gives none, and only a tracked path the gate's `affected.paths`
    match is kept. Never decides pass or fail."""
    found = _from_report(report) if report and _readable(report) else []
    return _keep(found or _from_output(tail), tracked, patterns)
```

Docstrings say what a function decides and why, in plain sentences, as in `gates.py`.

## Testing Strategy

pytest, in `agentflow/tests/`. No real model or GitHub: `fake_agent.py` scripts the fix sessions, gates are small
shell commands (print lines, sleep, exit with a code, write a report file), and `tests/bin/gh` is extended for the
named checks in the later run. `conftest.py`'s `XDG_STATE_HOME` keeps the machine-wide registry in a tmp dir.

This run:
- G1: a gate that prints, then sleeps, has its first line in the log while it still runs; `gate_started` carries the
  six fields; `expected_s` is the median of earlier passes and `null` with fewer than 3; the running-gate line in
  `status`/`agents`/the board, with escapes and control characters stripped; a symlinked log path is refused, as
  today.
- G3: a gate past its `timeout_min` with a registry entry of another live gate waits for it, retries once, passes;
  a second timeout stops `gate_timeout` naming the waited-on gates; no `fix_attempt` event and no agent turn; the
  wait ends after one `timeout_min` even if the other gate still runs; a dead pid's entry isn't waited on; per-gate
  `timeout_min` overrides the default; `doctor`/`metrics` warn above 70 %.
- G2: a failing gate with `affected` and a report: the fix attempt is followed by an affected run on the changed
  paths plus the report's failed files, then one full run; at most two full runs with `fix_attempts: 3`; the second
  full failure stops as exhausted; a gate with no `affected` keeps today's loop.
- `gate_report` unit tests: JUnit with `file`, with `classname` only, with DOCTYPE, with ENTITY, over 16 MiB,
  malformed XML, a path outside the worktree, an untracked path, a path `affected.paths` doesn't match, an absolute
  path, `..` segments; the output scanner on the same cases; the report symlinked outside `cwd` is not read.
- `validate` and `test_config_edit.py` cases for `timeout_min` and `report`.
- The existing `test_gates.py`, `test_agent_step.py`, the explain golden tests and `test_portability.py` pass
  unchanged.

The later run: `evidence: ci` runs the verify set zero times locally and records `ci_evidence` on the pushed sha;
the PR is never ready before it; the `ci_paths` and missing-checks fallbacks finish with no human; a check passing
on an older sha isn't evidence; `ci.fix` runs at the affected tier and can't touch `ci_paths`; `full_suite_runs`
counts `ci_evidence`; a pack without `early_pr_after` opens its draft after `verify`.

## Boundaries

- **Always:** let the exit code alone decide a gate's result; read every report and log through `safeio`, inside
  the worktree; keep affected-tier results out of the evidence; keep the golden `explain` files byte-identical;
  ship each config key with its four obligations; run `ruff` and `validate`.
- **Ask first (a human decides):** switching this repository's pack to `verify.evidence: ci`; changing this
  repository's `engine_tests` gate or CI workflow (out of scope here); any change to what the `verified` obligation
  accepts beyond the two kinds above.
- **Never:** resume an agent on a timeout; accept a CI check from any sha but the pushed one; mark a PR ready or
  merge it while `gates:verify` is `waiting_ci`; let a pack drop `.github/workflows/**` from `ci_paths`; parse a
  report with a DOCTYPE or ENTITY; make the `verify` block a Settings field or a user key; edit `.agentflow/**` in a
  run.

The later run's CI-evidence slice changes the engine floor's evidence: plan and review it with
`security-and-hardening` and the `security-auditor` agent. This run's G2 reads untrusted files; review it the same
way.

## Success Criteria

- Acceptance criteria 1–5 hold after this run, each with a test from the list above; 6–8 after the later run.
- The full suite, `uvx ruff@0.17.4 check .`, `bin/agentflow validate` (0 warnings) and `test_portability.py` pass.
- `git diff main -- agentflow/tests/fixtures/explain/` is empty.
- Throughput decision 3 carries the reversal line, and `CHANGELOG.md` has the entries (G4 under `Changed`).

## Open Questions

None.

**Resolved (2026-12-02, each as recommended)**

- **Q1 — Where the proposal lives.** `docs/agentflow-issue-84-proposal.md` is the only copy; no second file
  (decision 7, spec header, Design).
- **Q2 — G2's changed paths.** Since the failing full run's tree, plus the failed paths (decision 8, G2 step 2).
- **Q3 — Which starters ship `affected` and `report`.** Only `python-uv`; `node-pnpm` and `go` ship neither
  (decision 9, G4 and G5, Project Structure).
- **Q4 — Which check counts as a named check.** Match by name only; record app and URL in `ci_evidence`
  (decision 10, CI evidence).
