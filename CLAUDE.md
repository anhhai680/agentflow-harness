# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repository is

**agentflow** is a headless runner that drives Claude Code (or Codex) through a config-driven SDLC workflow (`define → plan → build → verify → review → ship`). It makes one `claude -p` call per step and ends with a PR that is ready for review. It is being turned into a project-agnostic **agent harness**.

- `agentflow/` is the **engine**: a stdlib + `pyyaml` Python package, with `flow.py` as its CLI. It must name no project.
- `.agentflow/` is this repository's **pack**: `config.yaml`, plus `prompts/` for any prompt that overrides the engine's file of the same name. A pack is config only, never code. Here the pack is agentflow working on itself, with only the `feature` and `bug` lanes.
- `AGENTS.md` holds the rules for non-Claude agents (Codex) in a run: follow this file, read skills from `.claude/skills/`, never commit.

Where to read more (by section, using `grep -n '^## '`):
- `ARCHITECTURES.md`: the contributor's map. Module map (§5), run lifecycle (§6), HITL (§7), state (§8), safety (§9). **Read it before a change that spans modules.**
- `docs/proposals/agentflow-harness-proposal.md`: the overall design (`approved`): engine/pack split §1b, plug and play §1c, backlog §1d, rollout slices §5.
- `docs/specs/agentflow-<module>-proposal.md` (and `agentflow-issue-N.md`, `agentflow-knowledge-graph-k*.md`): one spec per module, each with a `Status:` line. A module's spec is its source of truth. The doubt review's is `docs/proposals/agentflow-doubt-review-proposal.md`.
- `docs/feature-map.md`: what an operator can do, one entry per feature, with commands, tabs and code. `test_feature_map.py` checks it.
- `docs/agentflow-playbook.md`: operating runs. §10 cheat sheet, §12 troubleshooting, §13 other repositories, §14 pack reference (one line per config key), §15 lessons and retros, §16 backlog, §17 workspace, §18 knowledge graph, §19 Azure DevOps, §20 GitHub Enterprise, §21 GitLab.
- `docs/plans/`: implementation plans (`YYYY-MM-DD-<feature>.md`). Completed plans are records and aren't edited.
- `SETUP.md`: a guided install script for an agent ("Follow SETUP.md and set up agentflow"), including updating an install.

The quality bar is the pack's `gate_sets` plus the invariants below.

Many hard rules in this file are also enforced: deny rules and hooks in `.claude/settings.json` (scripts in `.claude/hooks/`), and CI's `policy` job (`.github/scripts/policy_checks.py`, tested by `test_dev_guards.py`). Each rule keeps its sentence here, because auto mode and Project threads read this file.

## Commands

The runtime needs Python 3.12+ and `uv`. `bin/agentflow` runs `agentflow/flow.py` as a `uv` script (PyYAML comes from the script header). `pyproject.toml` packages the engine as a tool with an `agentflow` console script, and its version must equal `pack.ENGINE_VERSION`.

```bash
# Tests. --no-project keeps uv from picking up any project file; --import-mode=prepend is required
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q                      # full suite: CI only, never locally
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_pack.py --import-mode=prepend -q         # one file
uv run --no-project --with pyyaml --with pytest pytest "agentflow/tests/test_pack.py::test_name" --import-mode=prepend -q

# The pack's gates: `portability`, `policy` and `lint` gate build and verify; `verify` also checks the changelog file (`changelog`), runs the affected tests and takes CI's `test` job as the full suite (`verify.evidence: ci`)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
python3 .github/scripts/policy_checks.py --base origin/main --worktree   # the `policy` gate (Python 3.12+)
python3 .github/scripts/policy_checks.py --base origin/main --worktree --changelog   # the `changelog` gate

uvx ruff@0.17.4 check .                        # lint; CI runs this exact command (rules in pyproject.toml); keep the pin equal to .github/workflows/ci.yml and the pack's `lint` gate
uv tool install --reinstall --from . agentflow # install or refresh the packaged tool from this checkout
bin/agentflow validate [--fix [--dry-run]]     # run after every config edit; it must print "0 warnings"
bin/agentflow explain <lane> --module <id>     # what a lane would run, with no agent calls
bin/agentflow run <lane> ... --dry-run         # prints the commands and creates nothing
bin/agentflow next | status | inbox | agents | dashboard | doctor
bin/agentflow backlog list|add|set|import|release
bin/agentflow config show --effective [PREFIX] # every value after the layers merge, with its layer
agentflow -C <path> <cmd>                      # like `git -C`; `status|inbox|agents|next|doctor --all` spans the workspace
```

Other commands (`sync-prs`, `retro`, `lessons`, `scorecard`, `graph …`, `ask`, `workspace list`, `init`) are listed in `docs/feature-map.md` and playbook §10. The `graph` subcommands that build or diagram the index refuse to run inside a run (`AGENTFLOW_GRAPH_SNAPSHOT` or `AGENTFLOW_RUN` set); only `graph build` may download the parser's packages.

The full suite takes 25–60 minutes, so it runs in CI only: never run it locally, by hand or as a run's gate. While you work and before you finish, run the test files your change touches and the `portability` gate. CI (`.github/workflows/ci.yml`) runs the full suite on every PR in 4 parallel `test-shard` jobs, and its `test` job passes only if all of them did. They run on Python 3.12 with a git identity configured, because tests build throwaway repos and commit in them. `.github/scripts/shard_tests.py` assigns new test files by itself; correct its `SLOW` table when the slowest shard takes more than 1.5 times as long as the fastest.

**Change files with the file-editing tool, not `sed -i`:** its syntax differs between macOS and Linux.

**After the last edit**, tests and temporary files included, run every affected check again before you call work done. In a run that means the commands you ran yourself: the runner runs the gates again, and the verify prompt tells you not to.

**Code with a failure mode gets a test for it.** In code that parses external data (YAML, HTML, dates, API responses, config values): malformed or oversized input, out-of-range values, unusual paths, and loops that may not end. In code that runs a check or calls something that can fail: a failure that is ignored, or recorded as a pass.

**Lint is required.** Before you commit, push or call work done, you MUST run `uvx ruff@0.17.4 check .` locally and see `All checks passed!`. CI fails the PR on any error, and tests don't catch lint (an assigned `lambda` in a test, E731, has already broken CI once). This applies to `agentflow/tests/` too. Fix the code instead of adding a `noqa` or loosening `pyproject.toml`. Run it again after any follow-up edit, even a small one. `test_invariants.py` counts `# noqa`, `# type: ignore` and `# pragma: no cover` per file against `agentflow/tests/fixtures/invariants/baseline.json`, so a new one fails the `portability` gate; only a human lowers the baseline.

## Changelog and versions

`CHANGELOG.md` ([Keep a Changelog](https://keepachangelog.com)) records every user-visible change. A release writes it; a PR never edits it. `changelog.d/README.md` holds the file format and the release steps.

**A PR that changes `agentflow/` outside its tests adds `changelog.d/<name>.md`** (lowercase letters, digits and hyphens), with bullets under `### Added`, `### Changed`, `### Fixed` or `### Removed`. Any other PR with a user-visible change adds one too.

**Never edit the version** (`[project] version` in `pyproject.toml`, `ENGINE_VERSION` in `agentflow/pack.py`). `main` carries the next, unreleased number, and the maintainer moves it with `.github/scripts/release.py`. The one exception is a change that breaks existing packs: set both to the next major `.0`, unless `main` already carries an unreleased one, and widen `engine: ">=3,<4"` in `.agentflow/config.yaml` and the fixture packs in the same change. The pack's `version:` key in `.agentflow/config.yaml` is the pack schema version, so leave it alone.

A change that drops or rewords text in an engine prompt (`agentflow/prompts/*.md`) also adds a `Retired` entry to `agentflow/pack_fix.py`, so `validate --fix` can repair packs whose overrides carry the old text (`docs/specs/agentflow-validate-fix-proposal.md`).

## Engine architecture

**Core rule:** the model never decides the next phase. The runner walks the pack's `phases:`; a lane (`feature | bug | vuln` in the engine defaults, this pack keeps `feature | bug`) picks which steps run, and `conditions:` decide what is skipped. Conditions are evaluated from files and git, never by a model.

**A run, in order** (details in `ARCHITECTURES.md` §5–§6):
- `flow.py` (argparse CLI) → `pipeline.py` (the phase loop; starts a run and advances it until a human is needed or it ends) → `flow_control.py` (which step runs next; step kinds: agent, gate, checkpoint, `finish`, `ci`) → `lanes.py` (one agent step: prompt → `agents.py` argv/env and stream parsing → result file → gates (`gates.py`) and the fix loop → guards → commit; also context rollover).
- `lanes.py`'s `Executor` is assembled from mixins (`feature_lane`, `wave_lane`, `bug_eval`, `sync_lane`, `ci_lane`, `sizing_lane`, `route_lane`, `governor_lane`, `graph_lane`, `precedent_lane`, …). **Convention:** a new per-run behaviour is an `Executor` mixin plus a pure rule module beside it (reads no file, clock or `gh`) so the rules are unit-testable.
- `ship`: `finish` merges `origin/<fork_from>` in, `ci_lane.py` waits for CI, fixes failures and marks the PR ready, and merges only for a lane `ci.auto_merge` lists (`auto_merge.py` rules, `forge_github.pr_merge`, pinned to the pushed sha). Only the runner commits, pushes and merges; an agent never does.
- Human in the loop: `hitl.py` (`result.json` schema, inbox, `answer`/`approve`/`reject`), `autonomy.py` (the runner settles most stops itself; only `autonomy.human_question_kinds` go to a human), `doubt.py` (a fresh review session before a human approves a spec or plan), `run_control.py` (`pause`/`resume`/`cancel`/`retry`/`archive`/`attach`).
- Audit: `policy.py` merges `policy.obligations` (the engine floor can't be removed); `conformance.py` checks them at `finish` from the run's own events and tree.

**State and the pack:**
- Runs live in the state dir (`paths.state_dir`, default `~/.local/state/agentflow/<repo-id>/`), outside the repo. `events.py` keeps the append-only `events.jsonl` and the run lock; `state.py` reduces it into `state.json`; `Run` is the only writer of both. `metrics.py` and `views.py` are read-only.
- `pack.py` always finds the **main checkout's** `.agentflow/`, never a linked worktree's copy. Prompts come from the pack first, the engine's `prompts/` second; skills from `project.skills_dir` first, the engine's bundled `skills/agentflow-<stage>/` second. A step with no `brief:` gets its skill's `SKILL.md` as its brief.
- `layers.py` merges config in this order: engine defaults (`defaults/config.yaml`) → the pack's named starter (`starters/<name>/config.yaml`, gates only) → the pack → the user file (personal keys only, `USER_KEYS`). A pack states only what differs; `config show --effective` prints each value's layer. `config.py` resolves `@a.b.c` references; `config_validate.py` implements `validate`.
- `brief.py` renders the run brief (appended system prompt): `project.agent_rules`, the preamble, the step's skill and the result contract. **Everything taken from the repository is read at the run's fork commit** (`state.base_sha`) through `gitops.read_blob` and `gitops.verified_tree_paths`, never from a working tree.
- `guards.py` refuses a step that touches `guardrails.forbidden_paths` or `.agentflow/**`, moves `HEAD`, or uses a user-only skill, and rejects commit messages with a `guardrails.reject_trailers` trailer. `safeio.py` writes without following symlinks.

**Seam rules (tests enforce them):**
- Every `gh` call for a PR, CI or an issue lives in `forge_github.py` or `tracker_github.py`, behind the pure protocols `forge.py` and `tracker.py` (callers use `forge.for_repo` / `tracker.for_repo`, never a host name). Only `vuln.py`, `doctor.py` and `github_auth.py` may also run `gh` (`test_invariants.py`). GitHub Enterprise reuses `forge_github.py` and `tracker_github.py` with a per-call `GH_HOST` and token environment that `ghe_auth.gh_env` builds; `ghe_auth.py` reads a connection's token and never runs `gh`. Azure Repos/Boards is `forge_azure.py` / `tracker_azure.py` over `ado_http.py`; only the modules in `AZURE_CLIENT_IMPORTERS` (`agentflow/tests/host_seam_scan.py`) import `ado_http` or `ado_auth`. GitLab's forge is `forge_gitlab.py` and its tracker `tracker_gitlab.py`, both over `gitlab_http.py` on the shared base `gitlab_repo.py`; only `connect_gitlab.py`, `doctor_gitlab.py`, `forge_gitlab.py`, `gitlab_repo.py`, `gitlab_view.py`, `tracker_gitlab.py` and `git_auth.py` import `gitlab_auth` or `gitlab_http`, and every text sent to GitLab goes through `gitlab_text`.
- A host that is switched off (`github.enabled`, `azure_devops.enabled`, `github_enterprise.enabled`, `gitlab.enabled`, `gitlab_enterprise.enabled`) is absent: never imported, no `gh`, no request, no token read. `run_env.py` builds the base environment of every agent and gate and always drops host tokens.
- Repository bytes are untrusted. The engine never parses them in its own process: `graph_worker.py` is a separate `uv` script (the only importer of tree-sitter) run as a limited child, and every reply is checked by `graph_model.check_facts`. Anything a browser sends (a path, sha, file name) is allow-listed against the run's own commits or a fixed pattern.
- YAML and dates from outside the engine are parsed only through `untrusted.py` (`parse_yaml`, `compose_yaml`, `yaml_events`, `iso_date`, `iso_datetime`), each caller with its own byte limit. The two exceptions and the files that turn a limit off are in `agentflow/tests/parse_scan.py`.
- The dashboard is a stdlib HTTP server on 127.0.0.1 with a token and SSE; its views are read-only modules (`inbox_view.py`, `plan_view.py`, `activity.py`, …) and its JS is `dashboard_ui/*.js`, tested by `test_dashboard_js.py`. Labels are always set as text, never `innerHTML`.

**Feature families** (each has a spec in `docs/specs/` and a section in `ARCHITECTURES.md`; read the spec before changing one): backlog and claims (`claims.py`, `backlog_file.py`), throughput (`sizing`, `route`, `waves`, `park`, `speculation`, `approval_ramp`, `slots`, `run_cap`, `governor`), cost, verify proof (`verify_proof.py`, `proof_lane.py`), merge doors (`auto_merge.py`, `ci_evidence.py`, `reverts.py`), `pr_sync`, worktree cleanup, `vuln`, lessons and retros (`signals.py`, `lessons.py`, `retro.py`), workspace (`repo_set.py`, `repo_context.py`), Azure DevOps, and the knowledge graph (`graph_*`, K1–K9; playbook §18). Setup commands (`detect.py`, `detect_gitlab.py` for `.gitlab-ci.yml`, `init.py`, `doctor.py`) read a repository from its base branch through git and run nothing from it.

## Invariants that changes must keep

- **The feature map stays current.** A new or renamed command, dashboard tab or operator-facing behaviour updates `docs/feature-map.md` in the same change. A feature's id never changes once it is on `main`. `test_feature_map.py` fails when a command or tab has no owner.
- **Engine dependencies stay stdlib + `pyyaml>=6`.** Don't add a third-party import. `graph_worker.py`'s pinned tree-sitter packages are never imported by the engine process, and its pins and `graph_worker.py.lock` change only in a reviewed change. `test_invariants.py` enforces it: what `flow.py` reaches imports only the stdlib and `yaml`, what `graph_worker.py` reaches imports no `yaml`, every module is reached by one of them, and both dependency lists are exactly `pyyaml>=6`.
- **A test that scans every engine module goes in `test_invariants.py`**, with its rule code in a helper module beside it, so the `portability` gate runs it.
- **No project strings in the engine.** `test_portability.py` has a `DENYLIST` of project-specific names and paths and fails if one appears in any engine file (`.py`, `dashboard.html`, default prompts, bundled skills and data). Project wording belongs in `.agentflow/prompts/`. `agentflow/tests/` is exempt.
- **The golden files `agentflow/tests/fixtures/explain/*.txt` never change.** They pin `agentflow explain` for every lane of the `python` fixture pack, so a refactor must leave them byte-identical. They are a forbidden path in runs.
- **Every new or changed config key** ships in the same change with: a Settings Form field (`config_edit.py`) or a `Locked` entry (`config_keys.py`), the matching `validate` checks, a `tests/test_config_edit.py` case, and a line in playbook §14 "Pack reference". `test_invariants.py` checks the §14 line, the field or `Locked` entry, and that the page shows the key.
- **The Settings page is decided in the spec, not found missing later.** A spec that adds, renames or removes a config key has a "Settings page" section with one entry per full dotted key: its form section, label, kind and bounds, whether it belongs to the pack or to Your settings, and what the page shows when it is unset. The plan gives that work a task with its tests, and a review treats a missing entry or task as blocking. A bug fix with no spec says the same in its plan or PR.
  - A form field is the default. Protect a key only when changing it from the page could run a command, weaken a fence or move a path or ref the runner uses, and write that reason in the spec. A protected key has a `Locked` entry with `change="git"` and is in `_PROTECTED_KEYS`; `change="yaml"` is for a key the YAML tab may change but the form has no control for. Being under a block that is already protected (`project`, `verify`, `policy`, `guardrails`, `agents.<name>`) is not a decision: each key needs its own entry, or a `*` entry for a map whose names the pack chooses.
  - `test_invariants.py` finds keys in the defaults and starters, the fixture packs and this pack, and the reads in `config.py`. A key read by a computed name is out of its sight, so give it a default in `agentflow/defaults/config.yaml`.
- **Engine floor:** a pack without a non-empty `gate_sets.verify` is refused, `.agentflow/**` is always forbidden in a run, user-only skills are refused, and automatic refinement of `critical`, `high` and `medium` findings can't be switched off. A pack can add obligations but can't remove these.
- Changes to `guards.py`, `agents.py`, `config_trust.py`, `safeio.py`, `workspace.py`, `pack.py`, `layers.py`, `detect.py`, `init.py`, `pack_fix.py`, `brief.py`, `vuln.py`, `intake.py` or `folders.py` trigger the pack's security overlay (`overlays.security.when_paths`). Plan and review that work with the `security-and-hardening` skill and the `security-auditor` agent.

## Tests

`agentflow/tests/`: `fake_agent.py` stands in for `claude -p` (`AGENTFLOW_FAKE_SCRIPT`) and `tests/bin/gh` for `gh`; no test calls a real model or GitHub. No test reaches a real host: `network_block.py` fails a test that tries, so use a stand-in on `127.0.0.1`. `conftest.py` sets `XDG_STATE_HOME` to a tmp dir. The suite runs on two toy fixture packs (`fixtures/packs/python`, the main one, and `node`), each copied into its own temp git repo. `test_plug_and_play.py` runs `init`, `doctor`, `validate`, `explain` and `run --dry-run` on three pack-less toy repos under `fixtures/repos/`.

## Agent workflow

The workflow skills are vendored in `.claude/skills/` (see `.claude/skills/VENDORED.md`), one owner per stage; the pack's `skills.map` sets only the review-feedback skill of a run's task reviews (`agentflow-respond`):

| Stage | Skill |
|---|---|
| Define | `grilling` (decisions), `spec-driven-development` (a spec in `docs/specs/agentflow-<module>.md`), `api-and-interface-design` (contracts), `domain-modeling` (recording decisions) |
| Plan | `writing-plans`, which writes `docs/plans/YYYY-MM-DD-<feature>.md` |
| Build | `subagent-driven-development`, or `executing-plans` for ≤ 3 tasks, with `test-driven-development` inside both |
| Verify | `verification-before-completion` |
| Review | the plan executor's final review, and `receiving-code-review` for feedback |
| Ship | `finishing-a-development-branch` (only when asked) |

Lanes: **feature** runs the whole table; **bug** runs `systematic-debugging`, a failing regression test, the fix, then verify; **design-doc** is interactive only (Define only: edit a proposal, resolve its Open Questions); **security** is an overlay on the paths above. `next-step` (or `/next-step`) reads the repo state and names the lane and next skill. A proposal is approved by editing its status line from `Status: proposed` to `approved` (the pack's `spec_is_approved` condition reads it). The pack marks `improve-codebase-architecture`, `constraint-driven-development`, `doubt-driven-development`, `using-git-worktrees` and `writing-for-agents` as user-only skills: use them only when the user asks.

### Automated runs vs interactive sessions

`.agentflow/config.yaml` is the durable permission for commits, pushes, draft PRs and marking a PR ready (and merging, for a lane `ci.auto_merge` lists; this pack lists none), but **only inside agentflow runs**: `agentflow run | resume | queue | sync-prs`, or a run started from the dashboard Backlog. Those runs use `bypassPermissions`, but deny rules, the runner's `--settings` denies, hooks and guards still bind them. Agents in a run never commit, push, amend, rebase or merge; the runner does. Interactive sessions keep the rule "commit only when asked".

A commit message is one imperative sentence and ends with the `Co-Authored-By` trailer from `project.commit_trailer`. Never add a `Constraints-Approved-By` trailer: only a human adds one, and the pack's `reject_trailers` refuses it.

## Code Structure & Size Limits
A source file may not cross 1,000 lines, and a file already over (listed in `docs/large-files.md`) may not grow. The `check-loc` hook blocks a Write or Edit that breaks this. Codex and edits made through Bash don't go through the hook, so follow the rule there yourself; CI's `policy` job checks every PR. Put new code in a new module instead of a large one, aiming for 300–500 lines.