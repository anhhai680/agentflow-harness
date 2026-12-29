# Changelog

All notable changes to agentflow harness are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/).

A release writes its section here from the files in `changelog.d/`, so a pull request never edits this file
(`changelog.d/README.md`). The version is `pack.ENGINE_VERSION`, and `pyproject.toml` must carry the same number.

## [Unreleased]

## [3.124] - 2026-12-28

### Changed
- The `portability` gate now runs the scans for merge words, `gh` calls, host-client imports, the keychain tool and GitLab text, so a break fails in `build` instead of in CI.
### Added

- `agentflow init` on a GitLab repository reads gates from `.gitlab-ci.yml` and writes the claim and lane settings GitLab needs; `doctor` compares the gates with the GitLab jobs; playbook §21 is the GitLab guide. Not yet tried against a real GitLab.

### Changed

- `validate` no longer reports "lane … is not in `lanes`" for the engine's own default steps when a pack leaves out one of the engine's lanes. A pack's own steps are still checked.

## [3.123] - 2026-12-28

### Added
- This repository's pack runs `policy` and `lint` gates in `build` and `verify`, and `portability` joins `verify`. `policy_checks.py` gained `--worktree`, which checks uncommitted files and refuses new files whose names start with `-`.

### Changed
- A passing preflight is reused only for the same starting tree, so a new commit on the base branch runs the `setup` gates again.
- The engine's preamble tells agents to change files with the file-editing tool and to run tests in the foreground without pipes. The verify prompt tells them to finish edits before the commands they cite.
- This repository's pack turns `preflight` on, sends `agentflow-respond` with task-review findings, and asks its plan and resolver steps to handle pack edits that only a human can make.

### Fixed
- A run no longer fails because the main checkout's pack is ahead of its branch: the pack test validates the branch's own pack.

## [3.122] - 2026-12-28

### Fixed

- The dashboard ends a request quietly when the host aborts the connection (`WinError 10053` on native Windows), for example on `/api/events`, instead of printing a traceback and logging a 500.

## [3.121] - 2026-12-27

### Added

- Connect GitLab, gitlab.com or self-managed, with the same form and button (Your settings → Integrations → **Connect**): one token for one or more group or project paths, checked before anything is saved, and each saved connection's line has Check again, Replace token and Remove. Not yet tried against a real GitLab account.

### Changed

- A parked GitLab repository's line points at Your settings → Integrations instead of a config key, and pages for a GitLab repository say "merge request" (or "MR").

### Fixed

- An Azure DevOps pull request is a link on a run's page while GitHub is off.
- `vuln.major_path` (`by_risk`, the default, or `full`): which major bumps of the vuln lane take the plan, the plan approval and the branch review. `triage.md` and the approval page name the path and why.
- `gates.<name>.needs`: a gate that runs also runs the gates it needs, and theirs, before it. A needed gate whose last run is a reusable pass is not run again.
- `gate_sets.lockfiles`: frozen installs that the vuln lane runs when a file matching a member's `inputs` changed, so a manifest and a lockfile that disagree are found before CI.
- The vuln lane checks `pnpm-workspace.yaml` in each folder that has an npm target: a non-empty `resolutions` must hold every override of that file with the same value, and a target's override must be the target version (without `resolutions`, one the fix adds or changes). A fix may not add, remove or change another package's override there (a folder with a major target leaves that to the reviewer). `vuln.transitive_pin: "off"` turns the check off.
- Three `doctor` rows against the CI workflows on the base branch: a tool version that differs from CI's, CI checks with no gate, and, in a pack with the vuln lane, a lockfile with no frozen install. They warn and never fail.
- `init` gives a gate found in a subfolder with its own lockfile and no workspace above it `inputs`, and with the vuln lane it proposes the frozen-install gates it can in `gate_sets.lockfiles`.

### Changed

- Vuln lane: by default, a major bump of a development, transitive package whose versions parse takes the short path, with no plan, plan approval or branch review. It is still never auto-merged. Set `vuln.major_path: full` to send every major bump down the full path.
- Vuln lane: a plan with more than one target has one task for all the patch and minor targets and one per major package. Run `agentflow validate --fix` if your pack overrides `vuln_plan.md`, `vuln_plan_review.md`, `vuln_patch.md` or `vuln_review.md`.
- At the `affected` tier, a gate with `inputs` and no `affected` command is skipped when no changed file matches its `inputs`. A setup gate never is.
- The `ci` step can start a fix when a check has failed and its log can be read, while other checks still run.
- `init` names every CI job that runs tests (up to 10) in the commented `verify.ci_checks` line, not just one.

## [3.120] - 2026-12-27

### Added

- Connect Azure DevOps with one form and one button (Your settings → Integrations → **Connect**): paste a repository address, then use the Azure CLI sign-in or a personal access token, for one or several organizations. The token, scopes and git sign-in are checked first, and nothing is saved when a check fails; otherwise the connections are added and Azure DevOps turned on. Not yet tried against a real Azure DevOps organization.

### Changed

- Each saved Azure DevOps connection is one line with Check again, Replace token and Remove, in place of the panel with Test connection and Save token. It shows with Azure DevOps off too.
- For a parked Azure DevOps repository, the Board's link and the picker's "needs …" text open the Connect form.
- A connection made with the form lets the runner's git use the same sign-in (`git_auth: pat`) unless you choose your credential manager.

### Fixed

- The `ado git auth` check no longer runs the repository's credential helper or askpass program, and the repository's `.git/config` can no longer switch its certificate check off. It fails without running git when that config sets a proxy, a CA file or folder, or `http.curloptResolve`, and it gives the token only to an HTTP(S) `origin`.
- An Azure DevOps connection's line no longer calls a scope missing, or says no scope passed, when Connect or **Check again** never probed it.

## [3.118] - 2026-12-27

### Removed

- The "Footer mismatches" section of the PR body and the check of each agent's `Next:` line behind it, which reported correct routes as wrong (#301). Runs no longer write `skill_footer` or `footer_mismatch` events; old run logs still load.
### Added

- Connect GitHub Enterprise with one form and one button (Your settings → Integrations → **Connect**): paste a repository address and a token. The token, organization, scopes and git sign-in are checked first, and nothing is saved when a check fails; otherwise the token is stored, the connection added and GitHub Enterprise turned on. Not yet tried against a real GitHub Enterprise Server.

### Changed

- Each saved GitHub Enterprise connection is one line with Check again, Replace token and Remove, in place of the panel with fields per connection. It shows with the switch off too.
- For a parked GitHub Enterprise repository, the Board's link and the picker's "needs …" text open the Connect form.
## [3.119] - 2026-12-26

### Fixed

- A repository whose Claude Code hooks are Python scripts that import a helper no longer blocks every retro with "the retro session changed files: .claude/hooks/__pycache__/". The runner sets `PYTHONDONTWRITEBYTECODE=1` for the retro, `ask` and sizing sessions, which stop on any new file, ignored ones too.

## [3.117] - 2026-12-26

### Added

- The Settings page shows every config key. A key with no form field is a read-only row in its section, with its value, where it comes from, why the form can't change it and how to; a **Read-only** filter lists the rows alone. A value your user file sets is never shown.
- A form field for `hitl.record_decisions` in Human in the loop, and a `validate` warning for any value other than `record_step` or `commit_body`.
- A pack that does not load now shows its error in a banner on the Settings page.
- CI fails a change that adds a config key without deciding how the Settings page treats it.

### Changed

- The repository's Settings menu has one group for each code host (GitHub, Azure DevOps, GitLab), beside **Code host and CI**; a host the repository does not use says **not used**.
- A form field whose parent block no file sets is now shown as *not set*, instead of being left out.

### Removed

- The separate Protected page. Its old address opens the **Read-only** filter.
### Fixed

- Vuln lane: a transitive npm package vulnerable in several locked major lines no longer stops at a pin check it could never pass. The triage consolidates it on the highest patched version with one `resolutions` pin, which the runner now requires on the major path. Run `agentflow validate --fix` if your pack overrides `vuln_triage.md` (issue #299).
### Added

- GitLab issues work: open issues become Backlog cards with their blockers, `--issue N` starts a run, and the run labels, comments on, links and releases its issue. Review findings can be filed as GitLab issues. A confidential issue never starts or publishes a run.

## [3.116] - 2026-12-26

### Added

- Your settings → Integrations lists the repositories that need a connection, found from each `origin` with no host contacted, with a **Set up** link; a parked Board's banner and the repository picker's "needs …" text lead there.

### Changed

- `doctor`'s `integrations` row warns for an `origin` on a host agentflow doesn't know, which is still treated as github.com.

## [3.115] - 2026-12-26

### Added

- Approved specs, not built yet: every config key on the Settings page, with a CI test that fails when one is forgotten; and connecting GitHub Enterprise or Azure DevOps from one form. Both share a clickable prototype.

### Changed

- A spec that adds, renames or removes a config key must say how the Settings page shows it (`CLAUDE.md`).

## [3.114] - 2026-12-25

### Added

- Auto-merge on GitLab for a lane `ci.auto_merge` lists, pinned to the pushed commit.
- `agentflow sync-prs`, the worktree cleanup and the merged conditions on GitLab.
- The auto-merge skip reasons `project_settings` and `merge_train`.
- `doctor`'s `gitlab merge settings` row.

### Changed

- `validate` accepts `ci.auto_merge` and `ci.keep_mergeable` on a GitLab forge.
- The revert rate also counts GitLab's `This reverts merge request !N`, which names no sha.

## [3.113] - 2026-12-25

### Added

- You can accept your own commits in a run's work tree, so a hand fix or a merge of the target branch unblocks a stopped run: `--accept-commits <HEAD sha>` on `approve`, `answer`, `retry`, `reject` and `resume`, or the prompt those commands show on a terminal. A forbidden file no stop asked for also needs `--accept-forbidden <path>`. Accepting passes no gate, constraint or review: finished verify and review steps run again (a review skipped earlier has its condition decided again), auto-merge is skipped, and the pull request lists the accepted commits. The flag prints the list of what it accepts, and the dashboard's command leaves forbidden files for you to name.

### Changed

- `approve`, `answer`, `retry`, `reject` and `resume` now refuse a run that holds a commit nobody accepted, where they could go on before, and the dashboard's actions other than Pause and Cancel answer 409 with the command to run.

### Fixed

- A `git replace` ref in a run's work tree can no longer hide a commit from the runner's list of the commits it did not make.

## [3.112] - 2026-12-25

### Added

- CI on GitLab: a run watches the merge request's pipeline, fixes failed jobs and marks the merge request ready when CI passed on the pushed commit. It never merges.
- The stop `ci_manual_job`: a pipeline that waits for a manual job stops the run for a person.
- `verify.evidence: ci` on GitLab.
- `doctor`'s `gitlab ci config` row.

### Changed

- A GitLab project with no CI now stops as `ci_failed` after `ci.appear_min`.

## [3.111] - 2026-12-25

### Fixed

- On Windows, `agentflow explain` and `run --dry-run` no longer stop with `UnicodeEncodeError` when their output is piped or redirected. Every `agentflow` command now writes UTF-8 to stdout and stderr, even where `PYTHONIOENCODING` names another encoding.
### Added

- A spec for accepting a person's own commits, so a hand fix unblocks a run, and the plan for its first part (`docs/specs/agentflow-accept-commits.md`, backlog item `accept-commits`; not built yet).

## [3.110] - 2026-12-24

### Added

- Runs on GitLab, from the start to a merge request that is ready for review. The pack needs `autonomy.residual_findings: human` or `carry`, and `backlog.claim_ref: branch` with claims on. CI isn't watched yet, so check the pipeline before you merge.
- `doctor`'s `gitlab git auth` row.
- Five `validate` errors for settings GitLab doesn't support yet.

### Changed

- A parked GitLab repository's line no longer says that runs aren't available.

## [3.109] - 2026-12-24

### Added

- `agentflow run vuln --all-alerts`: one run for every open Dependabot alert with a patched version, ending in one pull request that names every alert it leaves open. The probe proves each package, and only a person's triage approval can skip one.
- The `vuln.batch` setting (default `true`).

### Changed

- With `vuln.sync`, the Backlog shows one card for all alerts (`vuln.batch: false` keeps one card per package and manifest).
- Two new host switches, `gitlab.enabled` (gitlab.com) and `gitlab_enterprise.enabled` (self-managed), with their connections and token sources (`keychain`, `file`, `env:NAME`), `validate` checks and six `doctor` rows (`gitlab connection`, `token`, `token valid`, `scopes`, `project`, `version`). Runs on GitLab aren't available yet.
- A repository on `gitlab.com` is parked instead of being taken for GitHub; `forge.host: github` in the pack keeps the old behaviour.
- `GITLAB_TOKEN`, `GITLAB_ACCESS_TOKEN`, `GITLAB_PRIVATE_TOKEN`, `GL_TOKEN` and `CI_JOB_TOKEN` no longer reach agents and gates; a gate that needs one must use another variable name.

## [3.108] - 2026-12-24

### Added

- A spec for batching all open Dependabot alerts into one `vuln` run and one pull request (`docs/specs/agentflow-vuln-batch.md`, backlog item `vuln-batch`; not built yet).

## [3.107] - 2026-12-23

### Changed

- The keychain, token-file and HTTPS code that Azure DevOps and GitHub Enterprise use moved into `token_store.py` and `host_http.py`, one copy each (stored tokens keep working).

### Fixed

- An Azure DevOps or GitHub Enterprise token error no longer carries a chained exception that could hold the token, such as the output of a keychain tool or `az` that timed out.
- On native Windows, a token file that agentflow saves for the first time can be read back: it no longer ends in a carriage return.

## [3.106] - 2026-12-23

### Changed

- The vuln lane works on GitHub Enterprise: `validate` accepts `vuln` in `lanes`, `vuln.sync` and `vuln.dependency_review` there (Azure Repos still refuses them), and `doctor` reads the Dependabot alerts and the dependency review on the connection's host.
- The `vuln.sync` error in `validate` names the settings to add.

### Fixed

- On a GitHub Enterprise repository, the alerts, Dependabot pull request, advisory and dependency review calls use the connection's host and token, and make no call to github.com when the connection is missing, off or has no token.
- With `github.enabled: false` and GitHub Enterprise on, its alerts sync, their cards show and `validate` checks `vuln.*`.
- `agentflow init` writes `vuln.source: dependabot` beside the probe it finds, also on a `docs-only` project, turns `vuln.sync` on for a GitHub Enterprise repository with readable alerts, says why when it leaves it off, and checks the repository's own host (GitHub Enterprise or Azure Repos) instead of github.com.
- `lanes.py`'s start-baseline and finish methods moved into the `StepOutput` mixin (`step_output_lane.py`) (no behaviour change).

## [3.105] - 2026-12-23

### Changed

- `lanes.py`'s in-step gate methods moved into the `StepGates` mixin (`step_gates_lane.py`), and the tier rules into `gate_tier.py` (no behaviour change).

## [3.104] - 2026-12-23

### Changed

- `lanes.py`'s brief and read-only session methods moved into the `StepBrief` mixin (`brief_lane.py`) (no behaviour change).

## [3.103] - 2026-12-23

### Fixed

- On native Windows, `validate` no longer says `token: keychain` needs the Linux tool `secret-tool`, and no longer accepts it when a program of that name is on `PATH`: it says `keychain` is not supported there and names the sources to use.
- On native Windows, Your settings → Integrations no longer offers `keychain` for an Azure DevOps or GitHub Enterprise connection. A new connection starts with `file`, and a saved one that still uses `keychain` says what to choose instead.

## [3.102] - 2026-12-23

### Added

- An approved spec for GitLab and GitLab Enterprise as code hosts and issue trackers, on macOS, Linux and Windows (`docs/specs/agentflow-gitlab.md`), and its backlog item. No code yet.

## [3.101] - 2026-12-22

### Changed

- `lanes.py`'s step prompt methods moved into the `StepPrompts` mixin (`prompt_lane.py`), and the precedent citation rule into `precedent.py` (no behaviour change).

## [3.100] - 2026-12-22

### Changed

- `lanes.py`'s prompt and brief builders moved into `prompt_build.py` (no behaviour change).

## [3.99] - 2026-12-22

### Added

- The `vuln` lane checks the pin of a transitive npm patch bump (#266): the exact target version must be in the root `package.json` `resolutions`. The runner checks it after the probe, at `finish` and before each later push, in both `policy.enforce` modes.
- `vuln.transitive_pin` (`required`, the default, or `"off"`; protected). `"off"` switches off the check and the vuln prompts' instruction to pin.
- The `transitive_pinned` obligation (`expect:transitive_pinned`, when `transitive_pin`) for the `vuln` lane.
- A `Pin:` line in the Security advisory section of a vuln run's pull request.

### Changed

- `agentflow sync-prs` skips the pull requests of `vuln` runs (reason `vuln`), and `validate` warns when `ci.keep_mergeable` lists `vuln`.
- The vuln triage reports two more facts, `parent` and `locked_versions`.
- The default `vuln.dependency_files` also counts `npm-shrinkwrap.json` and the .NET project, props and lock files. A vuln run that changes an MSBuild project, props or targets file is never auto-merged.

## [3.98] - 2026-12-22

### Changed

- `lanes.py`'s cap decisions moved into `cap_rules.py` (no behaviour change).

## [3.97] - 2026-12-21

### Changed

- `lanes.py`'s step state types and event readers moved into `step_state.py` (no behaviour change).
### Fixed

- The settings save can turn GitHub Enterprise on for a connection whose token is `env:NAME` when NAME is set to a token-shaped value (issue #263); it used to be refused with no way to satisfy it.

## [3.96] - 2026-12-20

### Added

- Hooks in `.claude/hooks/` and a CI `policy` job (`.github/scripts/policy_checks.py`) enforce CLAUDE.md's hard rules: the version bump, the golden `explain` files, feature ids, the file-size limit, commit trailers, force pushes and private names.

### Changed

- The full suite runs in CI only: `CLAUDE.md`, `finishing-a-development-branch`, `executing-plans` and the subagent implementer prompt now say to run the affected tests locally, and a hook blocks a local full-suite run.
- The engine default `fix` step of the `bug` lane now runs its gates at the affected tier (`gate_tier: affected`), like the other fix steps: the verify step still runs the full set (#249).

### Fixed

- With `verify.evidence: ci`, the verify step's `gates_first` pre-run now runs its gates at the affected tier too, not the full suite before the session (#249).
- The verify affected tier no longer loses importing test files to the importers cap: `graph_store.importers` takes the edge kinds and cuts to the cap only after keeping them (#249).
- Stale paths and pushy wording in `AGENTS.md`, `CLAUDE.md` and the vendored skills, found by a prompt audit.

## [3.95] - 2026-12-20

### Added

- `AGENTFLOW_DASHBOARD_PROFILE=<file>` profiles every dashboard thread with `cProfile` and writes the stats when the server stops.

### Changed

- On battery the dashboard polls its event stream, runs its background refresh and refreshes the Board half as often; it checks the power source every minute.
- The argparse declarations of the `status`, `agents`, `inbox`, `metrics`, `scorecard`, `lessons`, `dashboard`, `answer`, `approve`, `reject`, `run`, `resume`, `retry` and `graph` commands moved from `flow.py` into their handlers' modules (`add_<command>` in `views_cli.py`, `run_cli.py` and `graph_cli.py`), with the ownership rule in `ARCHITECTURES.md` §5.1. `--help` and every flag are unchanged (#228).

### Fixed

- On native Windows, a run now pins `agentflow.exe` as the graph command (`C:/…` form), so read-only sessions get their `graph` rules; `graph impact --path` takes backslash paths; and publishing the index or links file waits out a reader that holds it open (#247).

## [3.94] - 2026-12-20

### Changed

- Keep-awake lets a laptop sleep on battery by default: `power.keep_awake_on_battery` (off) and `power.battery_floor_pct` (10) in *Settings → Your settings → Power*, checked every 60 s; `doctor` names the policy and the power state (#248).
### Fixed

- `graph build` on Windows: the stdlib parser worker no longer dies for lack of the POSIX-only `resource` module, and the store's file sync opens the file read-write, which Windows needs for `fsync` (#246).

## [3.93] - 2026-12-20

### Added

- `doctor` on native Windows reports each platform guarantee as full, degraded or unavailable, under a "Windows support: experimental" row; the docs cover Windows (WSL recommended).
- Native Windows backend behind `platform_compat` (experimental): `init`, `validate`, `explain`, `run` and `cancel` work without WSL.

### Changed

- The read-only commands (`status`, `inbox`, `agents`, `metrics`, `scorecard`, `lessons`, `dashboard`), the `--watch` loop and their printers moved from `flow.py` into `views_cli.py`, bringing `flow.py` under 1,000 lines. No change to any command, flag, table, output or exit code (#227).

## [3.91] - 2026-12-19

### Added

- `parallel.risk_veto` (default `true`): set `false` to let the plan's `**Parallel group:**` marks, not the plan sizer's `risk` flag, decide which tasks are built in a wave; a risky member is still reviewed in a session of its own.
- `done:<id>` obligation evidence: the step finished clean, with no freshness check against later code changes. A route profile may not skip a step it names (#235).

### Fixed

- The pack's `plan_approved` obligation could never hold on a feature run, because build commits after `plan` and made `step:plan` stale; it requires `done:plan` (#235).
- Verify proof no longer counts the agent's own write of its result or progress file (in the runner's workspace, outside the worktree) as an edit that stales every claimed command (#234).

## [3.90] - 2026-12-19

### Changed

- The run lifecycle commands (`run`, `answer`, `approve`, `reject`, `resume`, `retry`) and their shared tail moved from `flow.py` into `run_cli.py`. No change to any command, flag, output or event (#226).

## [3.89] - 2026-12-18

### Changed

- `agentflow graph` commands moved from `flow.py` into `graph_cli.py`; `graph_mcp.py` no longer imports `flow`. No change to any command, flag or output (#225).
### Added

- `agentflow init` and a single-repository `agentflow doctor` create the user config (`~/.config/agentflow/config.yaml`) once when there is none, with `workspace.roots` set to the repository's parent folder (or only comments when no entry can name it), print what they wrote, and never touch a file that is there (issue 230).

## [3.88] - 2026-12-17

### Changed

- `flow.py`'s shared repository helpers (`repo_root`, `_find_repo`, `_pack_config`, `_load_cfg`, `_by`, `_human_errors`, `_workspace_or_error`, `_host_line`, `_run_all`) move into the new `agentflow/cli_context.py`, so a command module can use them without importing `flow` (issue 224). No command, flag, message or exit code changes.

## [3.87] - 2026-12-17

### Added

- A step may set its own `agent:` (cross-model review): a read-only `role: review` step such as `branch_review` can run on Codex while the phase stays on Claude. If that agent is disabled, not installed, fails or times out, the runner records `review_agent_fallback` and runs the step once on the phase's agent, and the PR's Review section and the review approval page say `single-model` and why. `explain` and `--dry-run` show the step's agent. `validate` checks where `agent:` may be set. The key is protected with the rest of the workflow.
- Codex is held read-only for the roles in `agents.codex.read_only_roles` (`-s read-only` whatever its profile says, no writable folder, the result through `--output-last-message`, never resumed), and `validate` refuses sandbox and approval flags in its arguments while the list is not empty.
- Codex sessions are priced: a cost estimate from `agents.codex.prices` (the engine ships no Codex row, and `validate` warns about a model with none). The Settings page shows the price table and the read-only roles on every agent's section.

### Changed

- Codex sessions count toward `run_budget_usd` and `run_budget_hard_usd` once `agents.codex.prices` has a row for the session's model; before, they were always recorded as 0. A resumed Codex session over-counts its earlier turns.

### Fixed

- Archiving a failed or cancelled run of a capability-map module releases the module: it goes back to a Backlog card that can be started again, instead of vanishing from the board (issue 221). An archived `done` run still counts as done.
- The `user_only_skill` guard no longer trips on a user-only skill's path cited in the text a `Write`, `Edit`, `MultiEdit` or `NotebookEdit` call writes (issue 219), and its violation detail shows the matched span instead of the whole string.

## [3.86] - 2026-12-17

### Changed

- This repository's pack runs `test_invariants.py` and `test_feature_map.py` in its `portability` gate, forbids `agentflow/tests/fixtures/invariants/**` in a run, and requires engine 3.71 or later (`verify.feature_map`).
- The slop-prevention proposal has a status line and a "What Shipped" section that maps it to its specs and PRs.
- `graph_resolve.py` is split into a facade and one module per language family, each under 1,000 lines; no change to the graph (#210).

## [3.85] - 2026-12-14

### Changed

- POSIX calls go through one platform seam; no behaviour change (#208).

## [3.84] - 2026-12-14

### Changed

- `graph_resolve.resolve` runs top-level edge passes over a per-file edge builder that holds the edge rules; no change to the graph (#209).
- The `check-loc` hook now blocks an edit that grows a source file already over 1,000 lines (listed in `docs/large-files.md`); shrinking or same-size edits still pass, so those files can be split.

### Fixed

- Ship no longer waits forever on a pull request whose head GitHub moved ahead by merging the target in ("Update branch"): a head that descends from the pushed sha and adds no commit but a merge of the target is adopted (`head_adopted`) and its checks count; a head with anyone else's commit stays stale (#205).

## [3.83] - 2026-12-13

### Added

- Playbook §20 "GitHub Enterprise": turning it on, the token, connections and token sources, `git_auth`, pack keys, issues, the vuln lane, a mixed workspace with all three switches, and the `doctor` rows; a `github-enterprise` feature-map entry; `ARCHITECTURES.md` and `CLAUDE.md` name the GitHub Enterprise modules and switch.

### Changed

- Playbook §14: the `github_enterprise.enabled` and `github_enterprise.connections` lines describe the Integrations panel that now ships.

## [3.82] - 2026-12-13

### Added

- Your settings → Integrations: a GitHub Enterprise toggle and connections panel (hostname, organization, token source, git sign-in, write-only token, Test connection, Save token, Remove); `POST /api/user-config/ghe/test|token|remove`; the switch saves on only after a connection's token has passed; GitHub Enterprise host and parked badges; `/api/info` reports the GitHub Enterprise switch.

### Fixed

- `ghe_scope_rows` without a repository judges a classic token's `repo` scope instead of always warning.
- GitHub Enterprise tracker: issue cards, `--issue N` intake, issue label/link/release and residual findings filed as issues work on a GHE repository through its connection.
- A GitHub Enterprise run's issue label removal is owed while GHE is off or has no connection, and the sweep makes it on the GHE host; a GHE run whose config can't load sends no `gh` call.

## [3.81] - 2026-12-13

### Changed

- `ship` sync: a conflict in a security-overlay path (for example `agentflow/pack.py`, which every version bump touches) goes to the `sync` session like any other conflict instead of a `blocked` stop that the generic `resolve` session settled without a human. The run records it: a `security_path_resolved_by_agent` event, `security_paths` on `base_synced` and a line in the merge message; the new `security_path_reviewed` obligation (feature and bug lanes, built-in condition `security_path_resolved_by_agent`) asks for a review after it (#198).

### Fixed

- `ship` sync: a conflict in a `human_paths` or forbidden path (for example `**/uv.lock`) now stays with a human even when the phase sets `resolve: true`: the stop is raised `human_only` (`hitl_raised.human_only`), which `runner_settles` never takes (#198).
### Added

- GitHub Enterprise forge: runs on a GHE `origin` open, fix, mark ready and merge pull requests through `gh` with a per-call host environment; the runner's git over HTTPS sends the connection's token as a header scoped to its host; doctor's `ghe git auth` row; `run_started` records `ghe_host` and `ghe_git_auth`.

### Removed

- The GitHub Enterprise "not available in this version" refusal.
### Fixed

- The `ci` step no longer spends fix rounds or reruns on red checks while `origin/<target>` is missing from the pushed head (issue #197): it first merges the target in and pushes it (`ci_synced`, reason `base_moved`, counted in `ci.sync_rounds`), then watches the new head. A red that remains on a head containing the target takes the usual fix path, and its stop names `origin/<target>` when the target fails the same checks.
- The `finish` sync's affected tier now checks only the paths both sides changed since the merge base, plus conflicted ones, and a merged-tree gate whose failed files also fail on a throwaway work tree of the target stops naming the target instead of starting a fix session (issue #197).

## [3.80] - 2026-12-13

### Fixed

- `ship` sync: a conflicted file that a person had settled in the run's work tree but not `git add`ed no longer stops the resumed run again as "a file without conflict markers"; the runner stages a markerless path whose stages had a real text conflict (a binary conflict still goes to a human) and goes on (part of #196; restarting a stopped sync on a moved target and the step guard's exemption for content taken from the target follow separately).

## [3.79] - 2026-12-13

### Added

- GitHub Enterprise switch (`github_enterprise.enabled`, user file, default off), `github_enterprise.connections`, `validate` rules, the `run_env` token floor, parking, and doctor `ghe` rows. GHE runs are refused until the forge slice ships.
- The Settings page has an Azure Boards section (11 fields), and the Board says "sync is off" or that the iteration holds no work items.

### Changed

- The Azure Boards sync defaults to `sync_tag: "*"` and `iteration: "@CurrentIteration"`, which changes behaviour for Boards packs that never set them; a Boards pack whose `lanes` lack `feature` now gets the `issues.sync_lane` error from `validate`.
- A dashboard loads a hand-edited pack or user file again on the next refresh.

## [3.78] - 2026-12-13

### Added

- A vuln run whose upgrade is a major bump takes the plan, per-task build and branch review path, and is never auto-merged (#191).

### Changed

- This repository's pack sets `verify.feature_map: docs/feature-map.md`, so its runs' verify prompt lists the touched features and the `proven` obligation needs each one accounted for.
- This repository's `plan.md` prompt override asks for a `**Parallel group:**` line, so its plans can form waves and `validate` prints 0 warnings.
- The verify-proof, merge-doors, feature-map, retro-checks and settings-gaps specs are marked `Status: done`.

## [3.77] - 2026-12-12

### Fixed

- The runner's own git calls to `origin` (claims, fetch, pull, push) no longer fail with `could not read Password ... terminal prompts disabled` when no token header is sent (an Azure DevOps connection with `git_auth: credential_manager`, or a GitHub `github.token` of `none`). They cleared every credential helper, so git had no credentials at all; they now run with the `credential.*` settings of your own system and global git config (never the repository's `.git/config`). New module `git_network.py`.
- Azure DevOps: `connectionData` (the `ado token valid` doctor row, the Boards display name, the Repos user id) is now asked with `api-version=7.1-preview.1`, the only version the endpoint serves; plain `7.1` was a 400 that read as "a reply agentflow refuses to use" (issue 186).

### Changed

- The config validator moved from `config.py` to `config_validate.py` (with `config_validate_steps.py`, `_lanes.py`, `_hosts.py` and `_rules.py`): import `validate`, `validate_usage` and `deprecation_notes` from `agentflow.config_validate`.

## [3.76] - 2026-12-12

### Added

- A project `PreToolUse` hook (`.claude/hooks/check-loc.py`) that blocks a Claude Code `Write` or `Edit` from taking a source file past 1,000 lines, and only warns when a file already over the limit grows.

### Changed

- Refreshed `CLAUDE.md` and `ARCHITECTURES.md`: the module map covers waves, the backlog file and the constraint override, and `CLAUDE.md` states the 1,000-line source limit.

## [3.74] - 2026-12-12

### Added

- Two protected `ci` keys: `ci.max_revert_rate` (default 0.05) and `ci.auto_merge_exclude` (globs of paths whose change keeps a PR from merging itself), with `validate` warnings for a listed lane without enough settled merged PRs or over the rate.

### Changed

- `ci.auto_merge` merges a listed lane's PR only after 20 settled merged PRs at a revert rate of at most `ci.max_revert_rate` (0.05), and never one that changes a CI path or a `ci.auto_merge_exclude` glob; `agentflow scorecard` and the Metrics tab show each lane's revert rate.

## [3.73] - 2026-12-12

### Added

- The Settings page edits `ci.sync_rounds` (CI), `checkpoints` (Autonomy, `human` or `runner` per name) and `agents.claude.prices` (a table on the claude agent's section).

### Changed

- `lanes` is protected: a person who changed it in the Settings page's YAML tab now edits `.agentflow/config.yaml` in git.

## [3.72] - 2026-12-12

### Added

- `token: az_cli` for an Azure DevOps connection, for organizations that restrict PATs: the runner gets a short-lived Microsoft Entra token from `az account get-access-token`, keeps it in memory only until 5 minutes before it expires, sends it as `Authorization: Bearer` (also for `git_auth: pat`), and stores nothing. `doctor` gains an `ado az` row, the Integrations panel offers "Azure CLI sign-in" with no PAT field, a lapsed sign-in stops a run `blocked` with "run `az login`", and an `az_cli` repository's Claude runs are denied the Azure DevOps and token-printing `az` commands (best effort) (#163).
- GitHub HTTPS token for the runner's own git calls to `origin`: the user config's `github.token` (`keychain`, `file`, `gh`, `none` or `env:NAME`; unset tries `gh auth token` quietly) goes to each `push`, `fetch`, `ls-remote` and claim call as a scoped `GIT_CONFIG_*` header, never in argv, `.git/config` or an agent's environment, with git's output redacted. `run_started` records the source as `github_git_auth`, and `agentflow doctor` has a `github git auth` row.

### Fixed

- A private GitHub repository with an HTTPS `origin` no longer stops a run with `could not read Username for 'https://github.com'`: the runner gives git a token, and a rejected or missing one is named in the error line (playbook §12).

## [3.71] - 2026-12-12

### Added

- Verify proof: before the verify step finishes, the runner checks its `signals.verification` against the gate results and the step's own Bash commands. A claim nothing backs earns one reminder turn, is marked `(unproven: …)` or `(unchecked: …)` in the PR's Verification section, and is recorded in a `verify_proof` event (playbook §8).
- The `proven` obligation (`proof:verify`) for the `feature` and `bug` lanes: met when the latest `verify_proof` event has no unproven claim and no numbered success criterion or touched feature left unaccounted for. A pack turns it off with `proven: null`.
- `verify.feature_map`: a repository-relative path to a feature map. When set, verify's prompt lists the features the branch touches (`{features}`), and each must be accounted for.

### Changed

- The verify prompt's `signals.verification` contract binds each criterion that ran to a `gate` or a `cmd`, with a `number` or a `feature` (`validate --fix` repairs a pack override that has the old line).
- The spec review prompt asks for success criteria as a numbered list under `## Success criteria` (`validate --fix` repairs a pack override that has the old line).

## [3.70] - 2026-12-12

### Added

- Residual review findings as Azure Boards work items: with `autonomy.residual_findings: issue` on an `azure_boards` tracker, each `medium` or `high` finding is filed once the PR is open as one work item of the type `azure_boards.finding_type` (default `Task`), tagged `agentflow:review-finding` and `severity:<level>`, with its text in Description, the PR as a hyperlink and a link to the run's own work item (a child, or "Related" for an epic); a link that cannot be written is a `finding_link_failed` event, never a stop (#162).
- `azure_boards.finding_type`, a protected pack key checked by `validate`, and the `ado finding type` doctor row, which warns when the project lacks that work item type.
- Host badges: the repository picker, the Board header and the run page show each repository's forge and tracker (`GitHub`, `Azure Repos`, `Azure Boards`), and a Boards work item card's `AB#N` links to the item. `/api/info` and `/api/repos/<id>/info` carry `hosts`.
- The `host: <forge> · <tracker>` line under each repository's header in `status`, `inbox`, `agents`, `next` and `doctor` with `--all`, with its parked reason when parked.
- Playbook §19 "Azure DevOps": the integration switches, the PAT, connections, `git_auth`, claims on work items, CI on drafts, findings as work items, the vuln lane, a mixed workspace and `doctor`'s Azure rows.

### Changed

- The engine's default `azure_boards.tag_lanes` is `{"agentflow:review-finding": bug}`, so a finding the Board syncs becomes a `bug` card, as it does on GitHub.
- `autonomy.residual_findings: issue` is no longer refused on an `azure_boards` tracker.
- The `finding_untracked` summary says "issues or work items" instead of "GitHub issues".
- The `Tracker` protocol files a finding with `file_finding` (returning its number, URL and link result) instead of `create_issue`.

## [3.69] - 2026-12-11

### Added

- Azure Boards work items as Backlog cards: with `azure_boards.sync_tag` set (and six more keys: `types`, `type_lanes`, `tag_lanes`, `area_path`, `team`, `iteration`), the Backlog refresh reads the tagged work items and shows each as a card, with its claim state, that a Start takes like any issue (#161).
- `agentflow backlog import --from azure-boards` writes the tagged work items into `backlog.yml` as items, with their predecessors as dependencies, through one sha-checked write that never commits (#161).
- Azure Pipelines gate proposals: `agentflow init` and `detect` read `azure-pipelines.yml` and propose its script steps as gates, as they do a GitHub workflow's (#161).
- `doctor` rows `ado claims branch`, `ado claims policy` and `ado boards`: whether claim branches can be pushed, whether a branch policy blocks them, and whether the Boards queries and permissions the cards need work (#161).

### Changed

- `validate` errors when `backlog.claim_ref` is not `branch` on an Azure Repos forge with claims on and a `backlog` work source; `agentflow init` on Azure Repos writes `claim_ref: branch` (#161).
- `docs/feature-map.md`: the 40 operator-facing features, each with its commands, tabs, how to see it work and its code, checked against the real parser, the dashboard tabs and the repository by `test_feature_map.py`.
- Retro checks: a retro's lesson add names its `enforcement` (`test`, `lint`, `validate` or `prose`, with a `why_prose` for prose), and each non-prose add becomes a `check-l-NNNN` backlog item (status `backlog`) in a second retro commit of `backlog.yml`, listed under "Checks to build" in the PR. A lesson gains two optional keys, `enforcement` and `check`, shown by `agentflow lessons` and the Lessons tab, and `validate` warns when a `check` names no backlog item. An engine older than 3.69 reads the two new keys as unknown.

## [3.68] - 2026-12-11

### Changed

- Engine tests now enforce three CLAUDE.md invariants (`test_invariants.py`): the engine process imports only the stdlib and `pyyaml`, every config key has a playbook §14 line and a Settings field or protection, and suppression markers never rise above a baseline; `RUF100` is selected and the 94 unused `noqa` markers are gone.
### Added

- Azure Boards: `agentflow run <lane> --issue N` (or `--work-item N`) reads work item N, claims it on the item (the `azure_boards.in_progress_tag` tag and its in-progress state, under a revision test), keeps one progress comment current at every phase, links the PR, completes it on an Azure Repos auto-merge (`azure_boards.complete_on_merge`), and releases it at the end or at the PR's merge; `agentflow backlog release --work-item N` frees one by hand (#160).

## [3.67] - 2026-12-11

### Added

- Azure DevOps slice A5: `ci.auto_merge` and `ci.keep_mergeable` work on Azure Repos. The runner completes a PR as an asynchronous, commit-pinned completion (polled, withdrawn on a timeout, `merge_failed` on a refusal), derives a merge state from the PR's status and policy evaluations (`FAILING` and `PENDING` make the `ci` step wait), and `sync-prs`, the worktree cleanup, `merged_branches` and `doctor`'s merge-strategy row follow.

### Changed

- `validate` no longer refuses `ci.auto_merge` and `ci.keep_mergeable` on an Azure Repos repository.

## [3.66] - 2026-12-10

### Added

- CI on Azure Repos: the `ci` step queues the build policies of the draft PR (and of the early draft), falls back to a `[WIP]` title when a policy needs it, fixes failures from the build logs, and takes `verify.evidence: ci` from the builds' `parameters` (`azure_checks.py`, `ci_queue_lane.py`, `forge_azure.py`); `doctor` has an `ado ci checks` row, and the run card shows a "waiting on reviewers" line (#158).

### Changed

- `verify.evidence: ci` is allowed on Azure Repos, and the Azure Pipelines paths are added to the CI-paths floor there.

## [3.65] - 2026-12-10

### Fixed

- `backlog.yml`: the 29 `spec:` paths that pointed at the old `docs/agentflow-*-proposal.md` location now point at `docs/proposals/`, so `test_this_repos_pack_validates_clean` passes on `main` again.

## [3.64] - 2026-12-10

### Added

- Azure Repos: a run on an Azure Repos repository pushes its branch, opens a draft pull request, marks it ready and links its Azure Boards work item (`AB#N` and `workItemRefs`). The description is cut to Azure's 4000 UTF-16 code units at a whole `## ` section and the full text lives in a runner-owned thread (`pr_fit.py`, `forge_azure.py`); the `ci` step records `ci_not_watched` instead of watching CI until the CI slice; `git_auth: pat` gives each runner-owned git call to `origin` a scoped header that never reaches argv, `.git/config` or an agent's environment (`git_auth.py`); `validate` refuses `verify.evidence: ci`, `ci.auto_merge`, `ci.keep_mergeable`, the `vuln` lane, `vuln.sync` and `vuln.dependency_review` on Azure Repos (#157).

## [3.63] - 2026-12-10

### Added

- Integrations: the personal `github.enabled` and `azure_devops.enabled` switches, `azure_devops.connections` (an organisation, a token source and a repository match), per-organisation tokens kept in the user state root, a stdlib Azure DevOps HTTP client, the Settings page's Integrations section and Azure panel with its three routes, a parked repository and the `host_disabled` hold, and `doctor`'s Azure DevOps checks (#156).

### Changed

- `run_started` carries the `forge` and `tracker` a run uses (#156).

### Removed

- `gitops`' re-exports of the forge modules' names (#156).

## [3.62] - 2026-12-09

### Changed

- The engine's GitHub calls now go through the `forge` and `tracker` modules (`forge_github`, `tracker_github`, and `for_repo` to pick the host), with a remote URL parser and a test that no other engine module runs `gh`; nothing behaves differently, and `gitops`' re-exports of the moved names are removed in A2 (#155).

## [3.61] - 2026-12-09

### Added

- The knowledge graph reads C# and TypeScript/JavaScript calls whose path is a constant (in another file of the same repository, through one local or one helper call) and calls through same-repository HTTP client wrappers; `graph status` shows `calls_unresolved` and `calls_no_client`. Wrappers from a shared library are still not read (#145).

### Changed

- Run `agentflow graph build --all` once after upgrading: C#, TypeScript, TSX and JavaScript files are parsed again.

## [3.60] - 2026-12-09

### Added

- The Azure DevOps integration proposal (`docs/specs/agentflow-azure-devops-proposal.md`, approved): Azure Repos as a second forge, Azure Boards as a second tracker with claims on the work item, and an on/off switch per host, rolled out as slices A1–A9.

## [3.59] - 2026-12-09

### Added

- K9d-topology: an Envoy reader (`envoy*` and `*.envoy.*` files, names only: route prefixes, rewrites and cluster names), a flow that follows a request through a declared gateway hop to the provider's handler, `agentflow graph links propose|confirm` (the `workspace.calls` lines the index suggests, and writing the ones you pick), and dashed `proposed` edges in the repositories map.

## [3.58] - 2026-12-09

### Added

- The Graph tab's workspace view gives each repository a role (`service`, `web`, `library`, `contracts` or `deploy`, from a fixed rule over integer counts read from its store) with role colours and a legend under "Colour by: kind", and a language badge on each repository circle (#148).
- A `repos` edge carries a `grains` key (its distinct count per grain) in `/api/graph`, `graph diagram --json` and the MCP `json` format, and a repository's `attrs` carry `role` (#148).

### Changed

- The `repos` edge label (the dashboard's, the CLI's and the MCP's Mermaid) shows distinct counts per grain, such as `module x400, package x1`, and its `count` and a repository's `links_<grain>` attrs are distinct counts, not rows (#148).

## [3.57] - 2026-12-09

### Changed

- The Domain view puts each entity's usage count on the entity (`uses` in the diagram JSON, a ` (used in N places)` Mermaid mark, a map label line and radius, and **Show the N places** in its panel) instead of drawing a separate `N code` node per entity.
### Fixed

- The Graph tab's map draws arrowheads at a fixed size, so a wide bundle no longer gets a head bigger than a repository node, and a line's chip is placed clear of every node and every other chip, or hidden until hover when no spot is free (issue 147).

## [3.56] - 2026-12-09

### Fixed

- The Graph tab's `repos` view no longer asks to "declare workspace.calls" when a `workspace.calls` line is declared but matched no call: it says the declared lines matched no calls in the index (#143).
- The background graph refresh rebuilds an index that another engine version built even when the base commit has not moved, so an upgrade's readers (and the Domain map's edges) reach it without a new commit (#139).
- The Graph tab's maps are readable (#139): the `repos` view draws one edge per repository pair labelled with its grains and says "no service links: declare workspace.calls" when none is declared, the module view drops a `references` edge beside an `imports` one, repo circles grow with their file count, labels wrap at dots and slashes, label boxes and edge chips no longer overlap, and "Colour by" gains language, pack and indexed.
- The C# index reads a verbatim identifier (`@event`) as the name `event` in a parameter or declarator bind and in a call or member chain, instead of dropping it and counting a dropped bind or reference.
- A client call whose path is only unresolved names and `/` (such as `this.get(Cfg.Urls.X + '/' + id)`) is counted as `calls_unresolved`, so `calls_skipped` keeps meaning a malformed or over-long call.

## [3.55] - 2026-12-08

### Changed

- The dashboard header has three rows. The version (`v3.55`) sits beside the agentflow brand. Row 2 holds the repository and a status strip: the run counts by status (coloured and in a fixed order), the agents running (short model names), today's spend with the per-run budget, and the usage window. Each fact keeps its whole text, and the strip wraps between facts instead of cutting the line with an ellipsis. The Board's filters have their own row, on one line. The usage pill reads `5h 34% · 7d 30% · observe` (it was `(observe)`), and a hard usage note is red.
### Added

- Once a done run's pull request has merged, the runner removes the run's git worktree (#109) when it is clean and everything in it is pushed, from the run's own merge, from a sweep that the dashboard refresh and each queue tick run at most every 10 minutes, and from `archive`; a tree it keeps records why (`worktree_kept`). The run's branch, state and events stay, `attach` says the tree was removed, and `status` and the board card show it. `project.cleanup_worktree_on_merge: false` turns it off.

## [3.54] - 2026-12-08

### Added

- Knowledge graph slice K9e (#131): the `domain` map (entities, tables and client state joined by `has` edges, with the code and entry points that use an entity, and "Why" docs), a `module` map that collapses directories into one node with "Expand" and a per-cluster count of what the cap cut, the `graph_schema.py` reader for SQL migrations, `*.prisma`, Laravel migrations and EF Core model snapshots, and client state (Redux Toolkit, Zustand, Pinia, NgRx) as `state` nodes. It is on the dashboard's Domain tab, `agentflow graph diagram domain` and the MCP `graph_diagram` tool; run `agentflow graph build` once after upgrading.

### Changed

- `view` must be one of `repos, module, flow, trace, domain, neighbours` (the Graph route's refusal text gained `domain`).
- `graph query` and `agentflow ask` drop common English words (`the`, `of`, `how`, …) from a question before searching, unless nothing else is left; the index itself is unchanged. This brings the 30-question retrieval check back to 5 misses.
- `list` must be one of `repos, dirs, entries, targets, entities` (the choices route's refusal text gained `entities`).
- `view=module`, `agentflow graph diagram module` and the MCP `graph_diagram` call with `view` `module` and no target now draw the whole repository, collapsed, instead of refusing.

## [3.53] - 2026-12-08

### Changed

- The dashboard header is two rows (#133): the tabs with `+ New task`, the Inbox and Settings icons and `live`, then the repository switcher, the Board's filters (shown on the Board only), the version, usage and summary. The Inbox count is a bare number on the icon with a tooltip, and the Board's counts line is cut to one line with its full text on hover.

### Fixed

- The Graph tab's module picker no longer hides a top-level folder behind a big sibling folder: when the `dirs` list is cut at 200 rows, every directory is kept first and the files fill the rows left.

## [3.52] - 2026-12-08

### Fixed

- The Graph tab's Card view is a grid of panels (#129): a header with the repository, commit, index date and counts as chips, then Entry points (each controller with its route count and first routes), Entities (with their docs), Packages and Tests, instead of one monospace scroll box.

## [3.51] - 2026-12-07

### Fixed

- The Graph tab follows the K9 prototype's layout (#127): each picker is a button that opens a popover, the map and its toolbar sit beside a sticky details panel, the "Indexed" line is one summary line, and the panel shows readable rows and the node's drawn relationships. Labels drop the kind prefix, "Fit" no longer blows small maps up, and a busy map shows a line's chips only at the hovered or chosen node.

## [3.50] - 2026-12-06

### Fixed

- With `verify.evidence: ci`, `finish` no longer runs the full verify set locally before the audit, and the post-PR sync keeps its own gate tier, when CI stands in for the verify set (the audit leaves it `waiting_ci`); every fallback (`ci_paths`, `no_ci_step`, `base_unknown`), `evidence: local` and `pr_sync` records still run it at the full tier.
- The `ci` step no longer stops with "GitHub reported no checks" on a pull request that conflicts with its target: GitHub runs no pull-request CI on such a branch, so the step now brings the target in through `finish`'s sync, pushes it (`ci_synced`) and watches the new head's checks, at most `ci.sync_rounds` times before a `blocked` stop. Before, each approval waited `ci.appear_min` again for checks that could never start.
### Added

- The dashboard's Graph tab is now a map (knowledge graph slice K9v): a force-laid-out drawing with pan, zoom, drag-to-pin, search, "Colour by", hubs/cycles/orphans switches, "Expand" and a "Layout: map | layers" switch, pickers for the repository, directory, entry point and target (`GET /api/graph/choices`), a details panel for the clicked node (`GET /api/graph/node`), the Card view (`GET /api/graph/card`), `view=neighbours` on `/api/graph`, and "Download SVG" and "Copy SVG" built in the browser. The URL form is `#/graph/<view>?repo=<id>&target=<id>[&cluster=links]`.

### Changed

- The dashboard's `repos` and `module` views now draw up to 150 nodes by default (the CLI's 60 is unchanged), and `/api/graph`'s `view must be one of …` refusal now lists `neighbours`.
- The index reads Python call facts, bindings and data access (FastAPI `Depends`, ABC and Protocol implementations, SQLAlchemy and Django ORM, Django `urls.py`), so `graph flow` follows a Python route from its handler through calls, bindings and stores.
- `graph flow` no longer reports Python, TypeScript or JavaScript as a fallback language: their steps are `calls`, `binds` and `stores` edges. Run `agentflow graph build` once after upgrading.

## [3.49] - 2026-12-06

### Added

- `agentflow graph flow`, `graph diagram flow`, the Graph tab's flow view and MCP `graph_flow` follow a flow out of its repository, outside a run, into the provider's store when a `workspace.calls` line declares the pair: the outline marks the crossing (`link <grain>`, the provider's `[label]` on each node it holds, `declared <consumer> -> <provider>` as the evidence), a walk shares one depth and node budget, opens at most 8 sibling stores within 5 seconds, and may cross again from a sibling's call. Inside a run a flow still stops at the link.
- The index reads message facts for C# and for JavaScript and TypeScript: a consumer is a `msg:<name>` entry point (`graph flow "msg:orders.placed"`, listed on `graph card`) and a publish is a call, for MassTransit, NServiceBus, Azure Service Bus, RabbitMQ, Kafka, AWS SQS and SNS, and NestJS microservices. A name is a literal topic or queue, else `type:<Name>`.
- The index reads gRPC facts for C# and for JavaScript and TypeScript: a call through a generated client (or a NestJS `ClientGrpc` service, or an `@grpc/grpc-js` client) and a server class or `@GrpcMethod` method that handles an RPC, matched to a `grpc:` route inside a repository.
- Two new link grains, `grpc` and `message`, cross between the repositories of a declared pair like `http` rows. A `msg:type:<Name>` row needs both repositories to take the type from one shared package; a literal name does not.

### Changed

- Every pair `workspace.calls` declares is joined again at every `graph build --all`, in two passes (the second adds the message rows that depend on a third repository), so the joined and unchanged counts of a workspace with a declared line can differ from before; the gate `graph_links.http_gated` now covers the `http`, `grpc` and `message` grains, and `graph_link.link`'s keyword `http` is renamed `declared`.
- `graph flow --json` edges gain `src_repo`, `evidence` and a `dst_repo` on every edge (`""` in this repository), and `graph diagram flow --json` nodes gain `repo`, with an empty `key` for a node another repository holds. The C# and the JavaScript and TypeScript extractors changed, so run `agentflow graph build` once to read those files again.

## [3.48] - 2026-12-06

### Added

- A run's prompt can carry the repository card (define and plan steps and their doubt reviews), the one-level flow of the entry points a step touches (every step that takes the context pack) and "Reached from" (review steps outside define and plan), the card fitted to 5/16 of `memory.context_max_tokens` and the other two sharing another 5/16 less the cost of the longer ask line, with the fixed `graph_stale` reasons `context: the card could not be built`, `context: the entry points could not be built` and `context: the reach could not be built`; a prompt with no block is unchanged.

## [3.47] - 2026-12-06

### Fixed

- A `section_items` check (the default `spec_has_open_questions`) counts only list items, headings and lines ending in `?` above its `stop_at` marker, so plain prose above a `**Resolved …**` marker is no longer read as an open question (issue #112).

## [3.46] - 2026-12-06

### Added

- `agentflow graph flow TARGET` prints what a route's handler calls, stores, renders and binds (or, with `--direction in`, what reaches a symbol) as an ASCII outline, with `--depth`, `--max-nodes`, `--all-edges`, `--why` (pointers to the docs, items and runs that explain each node), `--include-tests` and `--json`. A route in a language with no call facts yet falls back to a walk-time handler and `references` steps, all marked `heuristic`.
- `agentflow graph card` prints the repository on one page: its entry points by owner, entities, packages and tests count.
- The MCP server has `graph_flow` and `graph_card` tools; every tool takes `format` (`outline` or `json`) and `repo` (an indexed repository of your workspace whose `graph.share` is not `none`), and `graph_diagram` takes `direction`.
- Read-only roles in a run may run `graph flow` and `graph card` on the run's snapshot.

### Changed

- `graph diagram flow` and the Graph tab now start at a route's handler instead of its whole file, and take `direction` (`out` or `in`); a branching node's label shows `(N bindings)` and a leaving one `(leaves)`.
- The store's `edges_dst` index is replaced by `edges_dst_kind` on the next write-open (no schema bump); run `agentflow graph build` once.
- The knowledge graph ties Express, Fastify, Koa and NestJS routes to their handlers and Next.js, React Router, Angular and Vue screens to their components, and records `calls`, `inherits`, `binds` (NestJS providers, CQRS handlers, implementations), `stores` (TypeORM, Mongoose, Sequelize) and `renders` edges for TypeScript and JavaScript.
- An untyped JavaScript call whose method name at most 3 methods share is a `heuristic` `calls` edge to each.

### Fixed

- A CommonJS file's `const x = require("m")` is read as an import before its routers are, so Express and Koa routes of such a file are found; a TypeScript `abstract` method is now a method of its class.

## [3.45] - 2026-12-05

### Added

- The knowledge graph ties C# routes to their handlers (attribute routes, minimal APIs, MVC convention routes, Razor Pages and Blazor `@page` screens) and records `calls`, `inherits`, `binds` (dependency injection, MediatR, implementations), `stores` (EF Core) and `renders` edges.
- `.cshtml` and `.razor` files are indexed as the `razor` language.

### Changed

- An MVC controller method with no route template no longer gets a route at `/`; it is reached through the repository's convention routes.

## [3.44] - 2026-12-05

### Added

- The Settings page's Across repositories has `workspace.graph` and the new `workspace.graph_refresh`; with both on, the dashboard and the queue keep every indexed repository's knowledge graph current in the background.
- `graph status` shows how far an index is behind its base branch and how many names its extractors dropped; `status --all` and the Graph tab show each index's freshness.

### Changed

- README: the `vuln` lane, the backlog and workspace, `ci.keep_mergeable`, `agentflow metrics` and the knowledge graph (`ask`, `graph mcp`) are named, and the documentation table points at playbook sections 16 to 18 and the `docs/` proposals.
- README and playbook §18: a step-by-step guide to the knowledge graph (build, check, explore, see a run use it, `ask`) and to the MCP server (a hand-written stdio smoke test, registering it in Claude Code or Codex, the automated tests), with troubleshooting rows for the cases developers hit.
- Playbook cheat sheet: `agentflow metrics`, `scorecard --lane/--from/--to/--replace`, `retry --reason` and `run --new-module` are listed, and the `ask` and `graph mcp` lines are no longer interleaved.

## [3.43] - 2026-12-04

### Added

- Settings: Your settings › Workspace chooses folders and repositories in a folder browser confined to your home folder, each entry says what it finds, the default is a select of the workspace's repositories, and a save's Review names the repositories it adds and drops (dashboard settings SU4).

## [3.42] - 2026-12-04

### Added

- Settings search with `/` across Your settings, the repository's pack and the protected keys; `All | Set in this pack | Unsaved` filters in the address; out-of-range values marked on their row while typing; Review's validate errors marked on the rows they name, with a Fix link in the save bar; Phases as one table; and Reload, keeping my edits after a conflict (dashboard settings SU3).

## [3.41] - 2026-12-04

### Added
- This repository's pack carries its first three lessons (`L-0001`–`L-0003`) from the retro of 7 runs, and the pack-lessons test now checks that the file parses clean instead of that it is empty.

## [3.40] - 2026-12-04

### Changed
- Planned dashboard settings SU3 (find and fix) and SU4 (workspace picker) in the backlog; the settings proposal records D17 (`repos` on `GET /api/user-config`) and D18 (the folder listing never walks a repository), and this repository's security overlay also covers `agentflow/folders.py`.

## [3.39] - 2026-12-04

### Changed

- Settings is one page per file: a Your settings / Repository switch, a nav of collapsible groups with counts and unsaved-edit dots, one group shown at a time, a layer chip and Use default / Remove the line on each pack field, a link from an overridden pack field to Your settings, one sticky save bar (⌘S), an address for every section and field, a Protected page, and a YAML editor that never drops form edits (dashboard settings SU2).

## [3.38] - 2026-12-04

### Added
- `ci.keep_mergeable` and `agentflow sync-prs`: keep a finished run's ready PR mergeable by syncing its conflicts in a `pr_sync` record that can be resumed.

## [3.37] - 2026-12-04

### Added
- `agentflow graph mcp`: an MCP server on stdio (protocol revision 2025-11-25) with six read-only knowledge-graph tools (`graph_status`, `graph_query`, `graph_show`, `graph_why`, `graph_impact`, `graph_diagram`) that return the CLI's `--json` output; it writes no file and no MCP config (K8).

## [3.36] - 2026-12-04

### Fixed
- A review that comes back clean after a fix round no longer leaves its earlier findings under the PR body's "Findings left open": a non-approval phase now records an empty `step_findings` for each finished review step, as the doubt-review phases already did (#95).
- Ending an agent session whose process had just exited no longer raises on macOS, where `killpg` answers `EPERM` for a group whose leader is not yet reaped; a refusal for a running process still raises.

## [3.35] - 2026-12-04

### Added
- Settings API: sections come grouped and in display order, each with a stable id; Backlog settings get their own section; each pack field reports the value from below the pack and, when your user file overrides it, the pack's value without it; and a `null` change removes a pack line so the value below applies again (dashboard settings SU1).

### Fixed
- On macOS, ending an agent session (a context rollover, a timeout or a stall) no longer crashes the step with `PermissionError` when the session exits just before the runner's signal reaches it.
- `verify.evidence: ci` (with `verify.ci_checks` and `verify.ci_paths`): a pack can take its named CI checks, on the exact commit the runner pushed, as the evidence for the full test suite. Local `verify` then runs the affected tier, the conformance audit reports `gates:verify` as `waiting_ci`, and the `ci` step records a `ci_evidence` event before it marks the PR ready or merges it. The run keeps the full local suite (`ci_evidence_fallback`) when it changed a `ci_paths` file or its lane has no `ci` step, and `validate` warns about such a pack.
- The `python-uv` starter ships an `affected` tier and a pytest JUnit `report`, and `init` adds `-n auto` to a proposed pytest gate when `pytest-xdist` is a dependency.
- `agentflow init` proposes a commented `verify.evidence: ci` block, with the CI job's name quoted, when it finds a CI job that runs the tests. It never turns the block on.

### Changed
- The draft pull request now opens after `verify` is approved when the pack does not set `ci.early_pr_after` (and a `verify` phase comes before `finish`), so CI runs while review does. A pack that sets `early_pr_after: ""` keeps opening it at `finish`.
### Fixed
- A phase with `needs_approval: false` and a `reconciles` step now gets reconcile rounds on its review's findings, as an approval phase does, instead of plain refine rounds that re-reviewed an unchanged spec or plan (a spec committed before the run left the writer skipped). `validate` no longer warns that such a step never runs (#94).

## [3.34] - 2026-12-03

### Changed
- This repository's vendored skills are synced with superpowers 7.0.2 and agent-skills 0.6.19 (mattpocock-skills 1.3.1 is unchanged), merged three ways so the local edits stay. Runs see the new text in the `draft` (delta specs, an "Out of Scope (Deferred)" section), `contracts`, `security_review` (OWASP 2025 labels) and frontend task briefs. No brief file the pack names changed. `.claude/skills/VENDORED.md` now describes the three-way re-sync.

## [3.33] - 2026-12-03

### Changed
- This repository's pack runs `engine_tests` in parallel (`pytest -n auto`), with an `affected` command and a JUnit `report`, so a fix round first runs only the failed test files. It also opens the draft PR after `verify` (`ci.early_pr_after`), lets `bug` runs merge their own PR (`ci.auto_merge: [bug]`, squash), and waits up to 120 minutes for pending CI checks. CI's `test` job runs the suite in parallel too.

### Fixed
- `cancel` and a resumed step recognise a live agent on Linux when `COLUMNS` is set: the PID check reads the whole command line (`ps -ww`, without `COLUMNS`), which procps `ps` used to cut to the terminal width.

## [3.32] - 2026-12-03

### Added
- Knowledge graph K5: `autonomy.precedent: auto` answers a question set from accepted precedents, cites them in the spec and the PR body, and never lets the approval ramp auto-approve that phase; `validate` refuses it with `ci.auto_merge` and warns until 20 observed questions agree at 90%.

## [3.31] - 2026-12-02

### Added
- `autonomy.residual_findings: issue`, now the engine's default for a pack with no `autonomy:` block: the `medium` and `high` findings a phase's refine rounds or a plan task's review leave open no longer stop the run. The runner queues them and, once `finish` has opened the pull request, files one GitHub issue per finding (labels `agentflow:review-finding` and `severity:<level>`) and links them under the PR's open findings. `critical` and unknown severities, and any finding of a `vuln` run or one under the security overlay, still go to a human. A finding that cannot be filed stops the run as `finding_untracked` (`retry` files it again, `approve` ships it as text in the PR). A run that filed issues is never auto-merged (`auto_merge_skipped` reason `findings_filed`), and the conformance audit reports its unapproved findings as missed.

## [3.30] - 2026-12-02

### Added
- `agentflow graph diagram` (repos, module, flow, trace) as Mermaid, the dashboard's Graph tab and a run page Trace tab (K6).
- A gate's output goes to its `gates/<step>/<gate>.log` as the command prints it, and `status`, `agents` and the dashboard run card show a running-gate line (gate, tier, minutes against its timeout, the median of its last passing durations, the log's last line) from the new `gate_started` event; `doctor` and `metrics` warn when a gate's median is above 70 % of its timeout.
- `gates.<name>.timeout_min` sets one gate's timeout in place of `defaults.gate_timeout_min`, and `gates.<name>.report` names the JUnit file a gate writes.
- A fix round starts with the failed tests: a gate with `affected` and a `report` (or a readable output tail) first runs on the files it failed on, and the full set only runs when that passes.

### Changed
- A gate that times out no longer starts a fix session or spends a fix attempt: the runner waits for the full-tier gates other runs were running, runs it once more, and a second timeout stops the step as `gate_timeout`.
- A step runs the full set of a gate that has `affected` with a failure at most twice, however many fix attempts are left.
- K4 precedents in observe mode (`autonomy.precedent: observe`, `graph.precedent_max_age_days`): when a run asks a human a question, the runner looks in the pinned knowledge graph for an earlier human decision and shows it beside the question in the inbox file and on the dashboard card. It never answers for the human, and a set with an accepted precedent is never taken by the runner. New events `precedent_started`, `precedent_found` and `precedent_agreed`, and the `precedent_agreement` signal.

## [3.29] - 2026-12-02

### Changed
- This repository's pack turns on the GitHub issue sync (`issues.sync_label: "*"`), so every open issue of agentflow-harness shows as a Backlog card on the dashboard.

## [3.28] - 2026-12-02

### Added
- `autonomy.residual_findings`: `human` (the default, as before) or `carry`. With `carry`, a phase with `needs_approval: false` whose refine rounds leave only `medium` findings goes on by itself (`findings_carried`, a `phase_approved` with `carried`, one notification line) and the pull request lists them; `critical`, `high` and unknown severities still go to a human. A Settings form field, and `validate` refuses any other value.

### Fixed
- An `answered_file` checkpoint (the `define` grill rounds and the idea questions) now takes its questions' recommended answers by itself under `autonomy.answer_recommended`, as a `needs_human` result already did, so a run no longer stops at every grill round. `boundary` questions, a question the runner already answered there, and a checkpoint the pack's `checkpoints:` lists with any value but `runner` still go to a human. Answers a person already wrote in questions.md stand, and the runner fills only the blanks, so a run stopped at a checkpoint under an older engine and resumed under this one keeps them.

### Changed
- This repository's pack: `define` and `plan` approve themselves (`needs_approval: false`), the idea questions take their recommended answers (`checkpoints.idea_answers: runner`), `medium` findings left after the refine rounds are carried to the pull request, `plan_approved` takes the finished plan step as its evidence, and `engine:` is `>=3.28,<4`, so an older engine says it is too old instead of refusing `residual_findings` as an unknown key.

## [3.27] - 2026-12-01

### Added
- `ci.auto_merge`: a list of lanes (default none) whose runs merge their own pull request inside the `ci` step, once CI passed on the current base and the conformance audit passed. The runner merges with `ci.merge_method` (`squash` by default, `merge` or `rebase`), pinned to the sha it pushed, and never uses `--admin`, `--auto` or `--delete-branch`. A conflicting or behind PR is synced and pushed first. A run that only marks the PR ready records `auto_merge_skipped` with a reason (`conformance`, `security_path`, `vuln_code_change`, `human_override`, `base_moving`, `blocked`, `unstable`, `unknown`, `head_moved`, `closed`), a merge GitHub refuses stops the run as `merge_failed`, and a merged run records `pr_merged`, releases its claim, deletes its remote branch and comments on the PR. The signals `auto_merged` and `auto_merge_skipped:<reason>` count them, and `doctor` warns when the repository's settings disallow the method. Only a person lists lanes in the pack file: the Settings page cannot change it.

## [3.26] - 2026-11-30

### Added
- The knowledge graph reads HTTP routes declared in code (ASP.NET Core, Spring, FastAPI, Flask and NestJS) and HTTP calls (the client libraries, test clients and declarative clients of Python, TypeScript, JavaScript, C#, Java and Go), keeping only a call's path, never its host, credentials or query, and turning a segment that could be a token into a parameter. A call that matches a route of its own repository is named under "Used here"; `workspace.calls` in your user file (`web -> api` lines) names the repositories that call each other, and a sibling's call to a changed route is then listed in `graph impact`, the plan and review prompts and the pull request. `graph impact` also lists the routes in the changed paths, `graph show` a file's calls and `graph status` their count. After upgrading, run `agentflow graph build --all` once: the first build parses every Python, TypeScript, JavaScript, C#, Java and Go file again.
- An HTTP row across repositories needs 2 equal literal segments with the route (`/v1/users/{id}`, not only `/users/{id}`), so a broad route of one repository can't learn another's calls to a third service; the pair's note counts the calls refused. Removing a `workspace.calls` line drops its HTTP rows at once in `graph impact`, a run's prompts and its pull request body, before the next relink. The token rule also judges a segment that holds a parameter (`{team}xoxb…`), a route's stored signature never shows a token-shaped segment, and `graph impact` says `and at least N more` routes when its read stopped at its cap.

## [3.25] - 2026-11-30

### Added
- `workspace.default` in your user file: the repository (the path of its main checkout) a workspace dashboard opens on, whichever folder you start it in. The dashboard's repository dropdown sets and clears it with a star, and it is a field under Workspace in Your settings. `/api/repos` names it as `preferred`, and `POST /api/user-config/default` saves it for a repository id.

### Changed
- The workspace dashboard's repository chips are now one dropdown: a button naming the selected repository opens a list of every repository with its waiting badge and a filter that keeps the names holding every word typed, with arrow keys, Enter and Escape. A long workspace no longer fills the header with rows of chips.

## [3.24] - 2026-11-30

### Added
- The knowledge graph reads OpenAPI and proto documents into route nodes, and names the sibling `.proto` files that import or use a repository's proto contracts. After upgrading, run `agentflow graph build --all` once: a sibling's store built before 3.24 holds no proto keys until it is rebuilt.

## [3.23] - 2026-11-30

### Added
- `workspace.depth` in your user file (1 to 4): how many folder levels below each `workspace.roots` entry are searched for repositories. A repository's own folder is never searched further, and neither is a hidden folder, a symlink or a folder `workspace.exclude` names; a scan lists at most 5000 folders below one root. It is a field under Workspace in the dashboard's Your settings, a change rescans a workspace dashboard at once, and `agentflow workspace list` prints `depth: N` when it is not the default.

### Changed
- A `workspace.roots` entry now finds repositories up to 3 folder levels below it (`workspace.depth`'s default), not only its immediate children, so one root such as `~/work` also finds `~/work/team/app` and `~/work/org/team/app`. Set `workspace.depth: 1` to keep the old behaviour.

## [3.22] - 2026-11-29

### Added
- Cross-repository links in the knowledge graph (slice K3a; playbook §17 and §18). With `workspace.graph: true` in your user file, `agentflow graph build --all` builds every repository of the workspace (one with no pack, or whose pack keeps `graph.enabled` off, is read from git and nothing is written in it) and links them into `<state root>/graph/links.sqlite`: a file of one repository that imports a package of another, or a module of it through a dependency on that package (PyPI, npm, Go, Maven, NuGet; a JavaScript or TypeScript bare specifier now asks for `pkg:npm/<package>`), is a row of eight checked values (label, path, line, key, grain, confidence, commit, date), and no prose of another repository ever crosses. `graph.share: none` in a pack keeps a repository out of every link (a value that can't be read counts as `none`), and `validate` accepts only `none` and `interface`. `agentflow graph impact [--base C] [--path P ...] [--json]` lists a change's users here and in the other repositories, and `graph status --all` prints each repository's index and the links; both `--all` forms refuse inside a run. A run in a repository with the graph on pins its rows at its start (`<run dir>/links.sqlite`, `graph_pinned.links`, never refreshed, deleted at its end); its `plan` and review prompts get a "Used outside this repository" group first in their `## Where to look` block, read-only roles may run `graph impact` on the pinned files, every call also denies edits to `<state root>/graph/` (as every agent call does while `workspace.graph` is on), and its pull request body gets a "Cross-repository impact" section with each consumer's rows in code spans and a quoted `agentflow backlog add` command for that repository, which names no local path and is never run. That section is published, so a sibling's paths and lines appear in this repository's pull request: set `graph.share: none` where that must not happen. With `workspace.graph` off nothing changes. After upgrading, run `agentflow graph build --all` once: a store built before 3.22 is skipped by the relink until it is rebuilt.

## [3.21] - 2026-11-29

### Added
- The knowledge graph's context layer and the context pack (slice K2; playbook §18). With `graph.enabled` on, the index also holds the backlog's items, the pack's lessons and the finished runs (their answers, pull requests and the files their commits touched), each with its trust; a run pins a snapshot of the index at its fork commit when it starts (`graph.build_timeout_s`, default 30, never a download) and deletes it when it ends; the first prompt of the spec, plan, build-task, verify and review steps carries a `## Where to look` block of pointers picked by the runner from that snapshot, with no model text, cut by whole lines to `memory.context_max_tokens` (default 800, `0` turns it off) through the new `{context}` line of `_step_head.md`; every session of the run gets `AGENTFLOW_GRAPH_SNAPSHOT`, read-only roles may run `graph status|query|show|why` on it (`{graph_cmd}`), `graph build` refuses inside a run (`AGENTFLOW_GRAPH_SNAPSHOT` or `AGENTFLOW_RUN` present), and edits to the live store are denied. `agentflow graph why <path>` lists the docs, runs, items, specs, decisions, human answers and PRs that explain a file, `graph status` prints a `context:` line, and `graph show` prints answers and model text only inside a marked data block. Three signals reach the scorecard with the graph on or off: `turns_to_first_edit:<phase>`, `context_tokens:<phase>` and `questions_to_human`. Nothing the graph does stops a run, and with it off every prompt and every agent argv is unchanged (`state.json` still gains `graph: null`, and `agent_exited`'s usage gains `first_edit_turn`). After turning the graph on, and after upgrading to 3.21 (the store's schema moved to 2, so the first build is a full rebuild), run `agentflow graph build` once by hand: a run's start never finishes a first build that takes longer than `graph.build_timeout_s`, and a `graph_stale: timed out` at every start means the build has to be run by hand.

## [3.20] - 2026-11-29

### Added
- The knowledge graph reads C#, Java and Go as `exact` (slice K1b; playbook §18): definitions, imports and exports, with references `heuristic`, as for Python, TypeScript and JavaScript. An import of a namespace, a package or a type names only the files that define what the importing file uses, never every file of the namespace, and a Go import names a file only inside a `go.mod` module of the repository. The references of one Java, C# or Go file stop resolving after 50,000 distinct lookups, keeping the edges made so far. Known gaps: a C# `global using` and implicit usings, a C# namespace alias, a Go package whose clause name differs from its folder, `replace` directives and `vendor/`.
- The coarse extractor: a source file whose grammar is not installed is now indexed `coarse` (its top-level definitions and, for the five tree-sitter languages, its import lines; every edge made from it is `heuristic`; coarse facts hold no references, so a TypeScript or JavaScript import, a Java single-type or static import and a C# alias or `using static` still link files, while a Go import, a C# `using A.B;` and a Java `import a.b.*;` give no edge), and Kotlin, Rust, Ruby, PHP, Swift, Scala, C and C++ files are indexed `coarse` (definitions only). A later build that has the grammar reads the file exactly, without `--full`.
- The graph reads `go.mod` (`go`), `*.csproj` and `Directory.Packages.props` (`nuget`), `pom.xml` and `build.gradle` / `build.gradle.kts` (`maven`) for the package a project declares and what it needs, and `ProjectReference` and Gradle `project(...)` entries become `depends_on` edges. Nothing is evaluated: a property, a version catalog, a variable and Gradle code are kept or skipped as written, a Gradle file's every edge is `heuristic`, a dependency name that is a URL is dropped, and an XML file that declares a DTD gives no facts.

### Changed
- The parser worker pins six tree-sitter packages instead of three (adding C#, Java and Go), locked with hashes in `graph_worker.py.lock`. The one download by `agentflow graph build` is now six packages, and the first build after upgrading judges every path again.
- A TypeScript or JavaScript file whose grammar is missing is now indexed `coarse` instead of being a bare file node with the note `no grammar`.
- `agentflow graph status` and `agentflow doctor` name each language `exact`, `coarse (no grammar)` or `not parsed`, and `--json` carries the same states (`exact`, `coarse`, `not parsed`). Kotlin, Rust, Ruby, PHP, Swift, Scala, C and C++, for which no grammar exists, read plain `coarse`, and `doctor` does not warn for them.

## [3.19] - 2026-11-28

### Added
- `agentflow graph build | status | query | show`, the knowledge graph of the base branch (slice K1; playbook §18). `build` indexes the commit `origin/<project.base_branch>` names (else the local branch) into one SQLite file at `<state dir>/graph/graph.sqlite` (directory `0700`, file `0600`), as a delta: it reads git objects only, never your working tree and never a remote, and a later build parses only the blobs that changed. It indexes Python (`ast`: definitions, imports, references), Markdown (sections, decisions, questions, requirements, links, and the `Status:` line as the doc node's signature), dependencies from `pyproject.toml`, `requirements*.txt` and `package.json`, and TypeScript, TSX and JavaScript (tree-sitter); every other tracked file is a file node. Never read: symlinks, submodules, secret-looking names (`.env*`, keys, `credentials`), paths the repository's tracked `.gitignore` files name (even when force-added; `.git/info/exclude` and `core.excludesFile` are not read, and an ignore file over a size, line or pattern cap leaves every path below its folder out, the safe side), a fixed list of vendored and generated paths, and `graph.exclude`. `status` shows the commit, the counts, the languages and what was left out, `query TEXT` ranks nodes by BM25 (`--kind`, `--limit`), and `show TARGET` lists the nodes linked to a node or a file (`--depth`). Every edge is `exact` or `heuristic`, and every output says which. A signature holds no value: each default, class keyword value and parameter initialiser is written `...`. `status`, `query` and `show` take `--json`. The store is distrusted too: one inside the repository's checkout (a `paths.state_dir` there) is refused, one that fails SQLite's `quick_check` is rebuilt fresh, and a path that becomes left out keeps none of its text in it.
- Three `graph.*` pack keys: `graph.enabled` (default `false`), `graph.exclude` (`.gitignore`-style patterns) and `graph.max_file_kb` (default 512). Each has its Settings field, its `validate` check and its playbook §14 line.
- The parser worker, `agentflow/graph_worker.py`: repository bytes are parsed in a limited child process (10 seconds and a memory limit per file, a reply size cap, bounded restarts, every reply checked before it is stored), never in the engine. TypeScript, TSX and JavaScript use three pinned tree-sitter packages, locked with hashes in `graph_worker.py.lock`. Only `agentflow graph build` may download them, once, on the first build that parses a TypeScript or JavaScript file (a build with none never starts `uv`), and `uv` runs `--locked --no-build --no-config`; offline, those files get a file node and the note `no grammar`. The engine keeps its dependencies at the standard library and `pyyaml`.
- `agentflow doctor` adds two lines when `graph.enabled` is on: `graph search` (this Python's SQLite has FTS5) and `graph index` (an index exists, its commit and its languages; `no index yet` is a warning that names `agentflow graph build`).

### Fixed
- The bug lane's regression test command (`signals.test_command`, for `expect: red` and `expect: green`) now runs in the same environment as the gates, the inherited one with `defaults.env` on top. Before, it ran without `defaults.env`, so a test that needs a pack variable (a database port, say) failed on the missing setting: the red check accepted that failure as a reproduction, and the fix's green check could never pass.

## [3.18] - 2026-11-28

### Added
- Two personal keys for the user file, `workspace.max_active_runs` (a whole number from 1 to 64, or absent for no cap) and `workspace.digest` (true or false, default false). Only the user file is read for them: a pack that sets one gets a `validate` warning and the value is ignored. Your settings has a new Across repositories section with both.
- The run cap: with `workspace.max_active_runs` in your user file, at most that many runs work at once on this machine. Each agent session (fresh, resumed, sizer or triage) and each gate set of a run takes a slot while it runs and gives it back after; past the cap the run is held (`held (run cap)` on the Board, `run cap` in `agentflow status` and the Inbox, with no "until"), notifies once and checks again every 10 seconds. A pause or cancel during the wait stops an agent session, while a gate set runs once without a slot. Waits on a person, an approval or CI hold no slot, and a lock folder or file that can't be used lets the work go on uncapped, said once on stderr.
- The merged digest: with `workspace.digest: true` in your user file, every notification is one line over your whole workspace, titled `agentflow`, whatever each pack's `hitl.digest` says, such as `3 items need you (2 hold a run): billing 2, web 1; 1 run progressing in 3 repositories; 1 not counted`. Another repository is read only from its default state dir, through its runs' `state.json` files, and is never locked or written; one whose pack sets `paths.state_dir`, or that can't be read safely, is `not counted`. The line is sent only when it changed, and is kept in `workspace_digest.txt` under the state root only when a notifier delivered it.

### Changed
- A `workspace.*` save from Your settings rescans the workspace, or asks for a restart on a single-repository dashboard, only for `roots`, `repos` and `exclude`. The restart note on the page goes only on the Workspace section.

## [3.17] - 2026-11-27

### Added
- `config_edit` can write your user file (`user_form_fields`, `propose_user`, `save_user`), for the Settings page's coming Your settings. It takes form changes only, and only to an allow-list of personal keys: `workspace.roots`, `repos` and `exclude`, `dashboard.port`, `board_refresh_s` and `done_shown`, the three `defaults` budgets, `hitl.remind_after_h`, the five `usage.*` keys and `agents.claude.models` / `agents.codex.models`. Any other key is refused, `hitl.notify`, `agents.*.user_settings` and `dashboard.host` included. A new root must be a folder that exists, the text must load as your user file and with every live repository's pack that loads today (an error names the repository), a symlinked or hardlinked file is shown read only and never written, and a new file is created `0o600`. The pack form's fields say they save to the pack (`target: "project"`), and one your user file sets says to change it under Your settings. `load_user_settings` and `load_config` can read a given user file.
- The dashboard serves your user file's settings on `GET /api/user-config`, `POST /api/user-config/preview` and `POST /api/user-config/save`, which need no repository (an empty dashboard answers them) and are 404 under `/api/repos/<id>/`. They take form changes only (a `text` body is a 400), check the change against every live repository's pack (an edit that breaks one is a 400 naming it) and refuse a stale hash with 409. After a save every repository's config is loaded again, a workspace dashboard rescans at once when a `workspace.*` key changed (so a new folder's repositories appear), and the answer's `restart` lists what takes effect only after a restart (`dashboard.port`, and `workspace.*` on a single-repository dashboard).
- The Settings page has a **Your settings** section above the repository's form, shown even with no repository: it edits the personal keys of your user file (the workspace folders one per line, the dashboard's port, refresh and Done count, budgets, the usage window, reminders and your models), sends field changes only, and saves once the change loads with every repository. Every field says where it saves (`saves to: your user config` or `saves to: <repository>`), a repository field your user file sets says to change it under Your settings, a user file the page can't edit shows why with every field read only, and the toast after a save says what took effect and what needs a dashboard restart. Unsaved changes in Your settings survive a repository switch, a rescan and a save of the repository's form.
- A Your settings save must also pass `validate` in every live repository where it passed before, as a run's reload and `agentflow validate` check it: a soft budget above the hard limit, or a `usage.five_hour_soft` at or above `five_hour_hard`, is refused with an error that names the repository (a repository that already fails at that key blocks nothing). On a workspace dashboard, a save also rescans at once when the user file did not load or a repository was in `error` before it, so a repository the save mends appears without waiting for the next rescan.
- Removing every row of a models map in Your settings deletes your key (and the empty blocks above it) instead of writing an empty map, which kept a repository whose pack has no such agent from loading.

### Changed
- A dashboard with no repository opens on Settings and asks for the folder that holds your repositories; after the save they appear with no restart. The repository part of Settings is hidden until there is one, and the Board's empty line points to Settings → Your settings → Workspace.

## [3.16] - 2026-11-27

### Added
- With several repositories, `/api/inbox` and `/api/agents` merge every usable repository's decisions and agents into one view, each row tagged with its `repo` id, oldest decision first; a repository whose runs can't be read is a line of `errors` and the others still answer.
- With several repositories, the dashboard's header has a repository switcher: one chip per repository with its waiting count, the ones not set up greyed and last. The selection rides in the URL (`#/repo/<id>/…`) and survives a reload, the page reads one stream of every repository, and the tab title names the repository (`agentflow · <name>`) or counts them (`agentflow · <n> repositories`). With one repository the page looks as before.
- With several repositories, the Inbox and Agents tabs have an "All repositories" chip (on by default) that lists every repository's decisions and agents, each card and row naming its repository, with the header Inbox count summing every repository. Approve, Answer and Request changes on a card always go to that card's own repository, whichever one is selected, and a repository whose read failed shows as one line while the others still list. Two repositories with the same run id are two cards.

### Changed
- The default notification title and the digest title name the repository (`agentflow · <folder>`) when your user file names a workspace; a `title` you set in `hitl.notify` is kept as written, with no repository name added (a pack that spells out the default title gets no label), and with no workspace the titles are unchanged.
- `/api/events?all=1`, and `/api/inbox` and `/api/agents` on a server that holds several repositories, need no default repository: they answer while the default is broken or gone. With one repository the legacy routes are unchanged and untagged.
- `/api/repos/<id>/inbox` and `/api/repos/<id>/agents` rows carry `repo` when the server holds several repositories, and `/api/repos` counts are cached for 5 seconds per repository.

## [3.15] - 2026-11-26

### Added
- `agentflow dashboard` serves every repository of your workspace from one process, one port and one token, and runs from any directory when your user file names a workspace. Each repository stays live in the background (reminders, environment rechecks and the Backlog refresh, one repository at a time), and the dashboard rescans the workspace every minute, so a repository that joins or leaves needs no restart. The page and the legacy routes still show one repository, the default (the one you started in, else the first live one), until the switcher ships. With no workspace, or with `--config`, it serves the one repository you start in, as before.
- `GET /api/repos` lists the workspace's repositories with their state (`live`, `not_set_up`, `missing` or `error`, with the reason), pack version and `waiting`, `active` and `failed` counts, plus the skipped entries, and `/api/repos/<id>/…` serves every API route for that one repository. An unknown id is a 404 that reads no file.
- `/api/events?all=1` streams every served repository's events on one connection (a repository that left the workspace while a run of it is live included), each message tagged with its `repo` id, and `/api/repos/<id>/events` streams one repository's, tagged. The legacy `/api/events` stays the default repository's, untagged.
- A dashboard whose port is in use says `another dashboard may be running; use --port 0`.
- The playbook's section 17 covers the multi-repository dashboard and its known limits.

### Changed
- `workspace list` and `--all` now report a root's child that git refuses, whose main checkout is outside the root, or whose path is not valid UTF-8, instead of dropping it silently.
- A single-repository `agentflow dashboard` prints a `warning:` line when your user file's `workspace` block can't be read, and still serves the repository.
- A workspace dashboard shows a repository whose `paths.state_dir` is inside the repository's own checkout, another workspace repository's checkout or a workspace root, or points at another repository's state, as `error` and does not serve it; the CLI and a single-repository dashboard are unaffected.

### Fixed
- A user config file or a pack that is not valid UTF-8 is now a load error naming the file, for the CLI and the dashboard alike.
- `agentflow dashboard` with a port outside 0 to 65535 (from `--port`, the user file or the pack) prints `error: dashboard.port …` and exits 1 instead of a traceback.

## [3.14] - 2026-11-26

### Fixed
- A config file that would make the loader run for minutes is refused with a load error naming it: one longer than 128 KiB, one whose nested YAML aliases, `@` references or `<<` merge keys expand to more than 100,000 values (merge keys are counted before the file is built), and one nested more than 64 levels deep through its aliases (the CLI and the dashboard read the same loader, and the dashboard's Settings page refuses such a pack too).

## [3.13] - 2026-11-26

### Added
- `workspace.roots`, `workspace.repos` and `workspace.exclude` in your user config file name the repositories of your workspace: the git repositories directly under each root, the repositories you list, minus the exclusions. A pack that sets one gets a `validate` warning and the value is ignored, and the Settings page can't change them. `dashboard.board_refresh_s` and `dashboard.done_shown` are now personal keys too, so your user file may set them.
- `agentflow -C PATH <command>` runs a command as if started in `PATH`.
- `agentflow status`, `inbox`, `agents`, `next` and `doctor` take `--all`, which runs the command once in each repository of your workspace under a `== <name> (-C <path>) ==` heading, and prints `not set up` for a repository with no pack. `--all` is refused with `-C`, `--config`, `--watch` or a run argument, and the commands that write stay single-repository.
- `agentflow workspace list [--json]` shows the roots, each repository found (live or not set up) and each entry it skipped.
- `agentflow doctor` has a `workspace` check, shown only when your user file names a workspace, and `agentflow init` prints a note when the repository is not in it.
- The playbook has a section on several repositories (§17).

## [3.12] - 2026-11-26

### Added
- The playbook has a Backlog section (§16).
- `agentflow init` writes a `backlog` pack and an empty `backlog.yml` for a repository with no specs folder, and uses an existing `backlog.yml` as it is. A repository with a specs folder keeps the `specs` kind, and `init` offers `agentflow backlog import`.
- In a backlog pack, an item that names `issue: N` shows once on the Board, with the issue's link, and hides issue #N's synced card; the issue's in-progress label still marks the item as taken, and the issue's blockers still hold it.
- A synced GitHub issue that no item names has an **Add to backlog** button in a backlog pack's Board: it appends the item `issue-<N>` (status `backlog`, the issue's title and lane) to `backlog.yml` in your working tree. Only module-lane issues have it, and the button is not offered while the issue's start is in flight, while it is taken (in-progress label) or claimed on `origin`, or when an item already has the id `issue-<N>`.

### Changed
- `init` now writes `backlog.yml` as well as `.agentflow/config.yaml`, in the one case above; neither is written over anything or through a symlink.
- `validate` prints a note (not a warning, so `0 warnings` still holds) on a `capability_map` or `specs` work source, pointing to `agentflow backlog import`; both kinds are deprecated and 4.0 removes them.

## [3.11] - 2026-11-26

### Added
- In a backlog pack with an `origin` remote, starting an item claims it on `origin` (a one-file commit under `refs/agentflow/claims/<id>`, written with a leased push), and every phase and status change of its run moves the claim. A second start of a claimed item, by you or a teammate, is refused before any run, worktree or branch exists, and the message names the claimant. A start whose `origin` can't be reached is refused too, naming `backlog.claims: false`.
- `backlog.claims` (default `true`), `backlog.claim_ref` (`refs` or `branch`, for a host that refuses custom refs) and `backlog.claim_stale_h` (hours, default 24) set how items are claimed.
- `agentflow backlog release <id>` frees the claim on an item, whoever holds it (a stale or unreadable claim too). It works with `backlog.claims: false`.
- The Board draws other machines' claims as read-only cards in their phase column (who holds it, the phase and status, and a stale mark), and `agentflow backlog list` and `agentflow queue` show them, so `queue` starts no item a teammate claimed. A claim on an item that is `done` on `origin` is hidden.
- A run whose claim was freed or taken stops with `claim_lost`, naming the new claimant, and never pushes over it. A person settles it: `approve` claims the item again when it is free, `backlog release` frees the other claim, `cancel` ends the run. A failed push to an unreachable `origin` records `claim_sync_failed` and the run goes on.
- A claim is released when its run ends `failed` or `cancelled`, or is archived, and after a merge: the machine that ran an item frees its claim when it sees the item `done` on `origin/<fork_from>` (in the CI watch, the Board's refresh of its own runs, or `archive`). Reopening a `done` item (`backlog set`, or the Board's Edit) frees its leftover claim.
- `agentflow doctor` checks the claims on `origin` (a `claims` check, with one read-only `git ls-remote`, only with `backlog.claims` in a backlog pack).

### Changed
- `claim` is a reserved step id (the stop of a lost claim is `<phase>/claim`), and the Board's Edit of `backlog.yml` answers with `notes` about the claim of a reopened item.
- A claim push that `origin` refuses is tried once more before the start is refused, and the refusal shows git's own message; it suggests `backlog.claim_ref: branch` only as a maybe (credentials or read-only access refuse a push too), and never to a pack already on `branch`.
- When the release of a `failed`, `cancelled` or archived run's claim fails (say `origin` was unreachable), the claimant's next Board refresh or CI watch tries it again, so the item doesn't stay claimed.

## [3.10] - 2026-11-25

### Added
- In a backlog pack the runner writes `backlog.yml` on the run's branch, as its own commits: it appends a new or local-only item first (a local-only item's block as your working tree writes it, comments and unknown keys included), sets a `backlog` item `ready` when its run starts, records `spec` and `plan` after the step that wrote each, and sets `status: done` in `finish` before the push, so the PR's diff marks the item done. A run reads its item at its latest backlog commit. A gate's pass on the tree before the `done` commit counts for the tree after it. The events are `backlog_updated` and `backlog_skipped`; an item set `dropped` during the run stays dropped.
- The Board adds, edits and moves items of `backlog.yml` in your working tree (Add on "Not on the backlog", Edit and Move up/down on a card), and marks an item that differs from the file on `fork_from` with a `local` badge until you commit it. A write is refused with 409 when the file changed on disk since the page read it. `validate --fix` repairs "done by its runs".

### Changed
- In a backlog pack, agents can't edit `backlog.yml` in a run (its path joins `guardrails.forbidden_paths`), and the base sync settles the file itself: `fork_from`'s file with the run's own recorded changes made on it again, the only version of the file the merge commit lets through. A change to the file committed on the local `fork_from` and not pushed stops the sync instead of being dropped.
- A `module_lane` run of an id that is not an item of `backlog.yml` is refused before any run exists, and the New task form writes a new module to `backlog.yml` as a `ready` item in a backlog pack.

## [3.9] - 2026-11-24

### Added
- `work_source: {kind: backlog, path: backlog.yml}`: one `backlog.yml` holds every backlog item (`id`, `title`, `status` of `backlog`, `ready`, `done` or `dropped`, `lane`, `spec`, `plan`, `depends_on`, `issue`, `notes`), in priority order. An item's `spec` and `plan` replace the file-name rule, and in a run the file is read at the run's fork commit, never from its worktree. `backlog.ignore_specs` lists the spec-folder files that are docs and not items, and `validate` checks the file and warns about a Markdown spec no item names. This repository's pack now uses it.
- `agentflow backlog list [--all] [--json]`, `add`, `set <id> key=value …` and `import [--dry-run]` read and edit `backlog.yml` (comments and line endings stay as they are), and `import` writes the first file from the current work source.
- The Board shows backlog items with their title and an idea chip, lists `dropped` items under Dropped, and lists spec files no item names under Not on the backlog.
- `issues.sync_label: "*"` syncs every open GitHub issue to the Backlog, whatever its labels, and `issues.lane_labels` still picks each one's lane (so a `bug` issue is a bug card). Before, only issues carrying the one sync label were shown.

### Changed
- With a backlog pack, `agentflow backlog done` and `undone` edit the file's `status`, and `agentflow queue` starts only `ready` items and ignores `--include-specs` with a note.

## [3.8] - 2026-11-24

### Added
- `agentflow run vuln --advisory GHSA-…|CVE-… --package NAME --manifest PATH` starts a vuln run from GitHub's global advisory database, for a repository without Dependabot. It needs no token permission and works whatever `vuln.source` says. It excludes `--alert`, and is refused when no advisory names the package, the matches span more than one ecosystem or are all withdrawn, there is no patched version, or the severity is `unknown` or below `vuln.min_severity`. The PR's Security advisory section says `Advisory: <url>`, and the Backlog never starts one.
- `vuln.dependency_review` (default `false`, protected): once CI passes on the head a vuln run pushed, `ci` asks GitHub's dependency review API before it marks the PR ready. A new advisory at or above `vuln.min_severity` stops the run as `new_advisory`, and an API error, a malformed reply or a review that shows no change to the run's package stops it as `dependency_review_failed`. `agentflow approve` accepts that head (the PR says `Dependency review: accepted by <who> (<ids>)`), `retry` asks GitHub again and never accepts, and neither kind can be resolved by the runner itself. `validate` wants a bool, and with `true` wants `vuln` in `lanes`.

### Changed
- `doctor` makes one more read-only call, `gh api repos/{owner}/{repo}/dependency-graph/compare/<fork_from>...<fork_from>`, when `vuln.dependency_review` is on, `vuln` is in `lanes` and `gh` is on `PATH`; a `403` or `404` warns.

## [3.7] - 2026-11-24

### Added
- With `vuln.sync: true`, open Dependabot alerts at or above `vuln.min_severity` become dashboard Backlog cards, grouped by package and manifest (`alert:<lowest number>`). A card shows a severity pill, "N alerts · <manifest>", an open Dependabot PR line for each pull request naming the package, and an "Alert ↗" link; Start runs `vuln --alert N` with the lowest alert that has a patched version. A group with no patched version shows **No fix yet**, and one a vuln run holds shows **In progress** (a live run, or one stopped on an error, holds the package in the manifest; a done run with its PR open holds it only while one of its alerts is still open); both answer Start with 409. Alert cards can't be removed by hand, and a failed alerts call keeps the last list and shows an alerts note on the board and in the CLI board text (`alerts_note`), and a failed `gh pr list` call drops only the PR lines. Each refresh makes one alerts call and one `gh pr list` call.
- `validate` refuses `vuln.sync: true` without `vuln.source: dependabot`, `vuln` in `lanes` and a `vuln.probe`.

## [3.6] - 2026-11-23

### Added
- A `vuln` lane that patches a Dependabot alert's package, proving the advisory present before and gone after with the pack's audit probe (`--alert N`, `vuln:` config, `advisory_cleared` floor obligation). A triage session proposes the upgrade path and the `define` approval decides a major bump; scanner ignore files, scanner config, `dependabot.yml` and CI workflows are forbidden in the lane; `finish` binds the `advisory_cleared` clearance to the tree it pushes, and a later push (a CI fix round's commit, or the merge made when GitHub calls the pull request conflicting) is probed before it goes out. The PR gets a Security advisory section with the package's old and new version (`Target: <from> → <to>`, from the triage's `current_version` and `target_version`) and a `Probe:` line that says `cleared` only for a clearance of the head it shows. `vuln.dependency_files` names the files counted as dependency files: changes outside them are shown in the PR, never refused. A vuln run can't start `--from` a phase past `define`, which would skip the triage approval. `gates.<name>.ok_exit` and `found_exit` set a scanner's exit codes, `skills.map.patch` maps the patch skill, and a run's signals gain `advisory_reproduced`, `vuln_code_change` and `hours_to_pr:<severity>`.
- The starters (`python-uv`, `node-pnpm`, `go`) ship a pinned `audit` probe gate, `detect` and `init` turn an audit scanner step of the CI workflow into `gates.audit` and `vuln.probe`.
- `doctor` checks Dependabot alert access (one read-only `gh api` call) for a pack that can run the `vuln` lane; a `403` is a warning, since intake refuses such a token itself.

### Changed
- A step's `forbid` globs are now enforced at the runner's commit as well as at the step's guard check.

## [3.5] - 2026-11-23

### Fixed
- The dashboard header no longer breaks when the usage window carries a note: the note gets its own full-width line under the header's controls, so the run summary stays one readable block instead of a narrow column and the tab buttons stay on the first row.

## [3.4] - 2026-11-23

### Added
- `autonomy.speculate` (phases that run while the approval before them waits), `autonomy.approvals` (the `off`, `observe` or `auto` ramp for each phase approval, `goal` never `auto`) and `autonomy.ramp_samples` (3 to 50, default 5) are config keys with `validate` checks; `speculate` is a Settings form field, and the other two are protected. They are off by default, and with them off a run behaves as before; the lines below are what they do.
- With a phase in `autonomy.speculate`, the runner walks it while the approval before it waits (`plan` while the spec waits), once per revision and only when that approval's review left nothing blocking: the approval stays the run's wait, the walked phase settles at it (it never raises its own approval or approves itself), its steps may change only their `output`, and a stop in it is queued quietly behind the approval and told once it becomes the run's wait. Approving keeps the work and goes on, mid-walk too; rejecting ends the walk at the next step and runs the refine round; approving with `hold` ends it and rests the run as ready. A runner that died or was paused mid-walk goes on with it. Everything the walk left uncommitted is put back when the spec is rejected (and what a step's fence refused as soon as the walk stops on it), so `define`'s refine commit and later commits never take it (`speculation_started.dirty`, `speculation_ended.discarded`); a hold given while the walked phase refines or its stop waits is kept, so the run rests instead of going on into `build`; the runner never walks a phase a person already approved, or once a later phase started; and `validate` refuses a speculated `role: review` step whose agent wouldn't run it read-only. The approval page says the phase is being drafted, the approved phase's handoff lists only what it changed up to its approval, and the dashboard doesn't rest a run whose next phase is already being walked (`speculation_started`, `speculation_ended`).
- A phase walked behind an approval is re-planned once when the approved artifact changed under it: when the runner walks it again on a revised spec, or, when no walk ran on that revision, before it goes on after the approval. The re-plan is a runner refine round of kind `replan` (`phase_rejected` with `basis` and `from_sha`) whose note names the changed paths and the `git diff` to read, and it is not counted as a finding round. After a rejection, the re-raised approval page, the handoff and the approval phase's refine prompt leave out the files the walked phase committed, the walked phase's uncommitted `output` edits are put back before the refine round runs, and a round of the walked phase the rejection cut goes on as that round after the next raise.
- The approval ramp: for a phase that `autonomy.approvals` sets to `observe` or `auto`, the runner records `would_auto_approve` just before it raises the phase's approval, with the checks that held and those that didn't (`no_open_findings`, `small_route` for an XS or S route profile, `no_security_overlay`, `first_raise`). Under `auto` it approves the phase itself (`phase_approved` with `ramp`) when every check holds, the phase isn't `goal`, the last `ramp_samples` human decisions on the same lane, route profile and phase all agreed, no run it approved since then missed an obligation, a scorecard baseline exists and the lane's conformance isn't worse than it; otherwise a person is asked and the event says why. Conformance takes a ramp approval as the phase's approval unless the security overlay holds on the tree to be pushed (the stop's inbox then names the `agentflow retry` of the phase's review step that asks a person), and the ramp's own approvals never count towards its promotion. A run the ramp approved that is stopped at its audit counts against it at once, and a lane the baseline has no conformance for is never approved by the ramp.
- `agentflow scorecard` prints an `Approval ramp` table (lane, phase, profile, mode, human decisions, how many agreed, the ramp's own approvals, regressions and whether the phase is eligible, with the reason under a row that isn't), and a run's signals gain `replans`, `ramp_agreement:<phase>` and `auto_approvals`, present only for a run that speculated or was looked at by the ramp; a re-plan is no longer counted in `refine_rounds:<phase>`.

## [3.3] - 2026-11-22

### Fixed
- The bundled skills' `SKILL.md` frontmatter is valid YAML again: each `description` is quoted, so GitHub's preview and strict skill loaders no longer fail with "mapping values are not allowed in this context".

## [3.2] - 2026-11-22

### Added

- A board card shows a live run's slot number (a run that has ended shows none) and a badge for each parked step, with its summary as the badge title.
- `slots.count` (1 = off, at most 16) and `queue.human_slot` (default 1) are config keys with a Settings form section and `validate` checks, and `{slot}` is allowed in a gate's `affected.run` beside `{paths}`; `validate` warns when slots are on and nothing uses `{slot}`, or when `human_slot` is not below `count`. The keys do their work through the lines below, and with `slots.count: 1` a run behaves as before.
- With `slots.count` above 1, every run takes a slot number (`0` to `count - 1`) when it starts and keeps it while it is live (`slot_acquired`, the run's `state.json` `slot`), and `{slot}` in `defaults.env`, a gate's `run` and its `affected.run` is that number in the runner's config. A start with every slot held is refused before it creates a run or a worktree (`error: all N slots are held: ...`); a resumed run keeps its number unless `slots.count` was lowered below it, when it takes a free one (or is refused, changing nothing); and `agentflow status <run>` shows `slot:`. Slots can be turned on while runs are live: a live run that started with them off counts as holding `0` and takes its number at its next phase or resume, and a reload that finds no free slot is skipped (`config_reload_skipped`). With `slots.count: 1` nothing changes.
- With `slots.count` above 1, `agentflow queue` starts a run only while more than `queue.human_slot` slots are free, so a slot stays open for a run started by hand, and it reports `waiting for a free slot: ...` once per change; `--max-parallel` still caps it, and with slots off nothing changes.

### Changed

- A gate's `resource` now holds across the runs of a repository, not only within one run: the gate takes a file lock in the state dir's `locks/` around its command, on the plain path too, and a gate that had to wait records `resource_wait_s` on its `gate_result`.

## [3.1] - 2026-11-22

### Added

- Six signals read the waves of a build and join the vocabulary a lesson can target and the scorecard compares: `waves`, `parallel_demoted` (the tasks a wave turned away or set aside, a dissolve counted apart), `scope_violations`, `waves_dissolved` and `parallel_candidates` (the pairs in the run's last `parallel_candidates` event) are always present (0 with no wave), and `agent_parallelism` is the agent seconds of the build window (main sessions plus each sub-agent, from `subagent_started` to `subagent_finished`) over its wall seconds, present only when build had agent time, higher is better. The scorecard's baseline for them starts at the next `agentflow scorecard --freeze`.
- With `parallel.max_subagents` above 1 and the build phase on `claude`, the open tasks of one `**Parallel group:** <letter>` (a line a plan task carries under `**Depends on:**`, which the planner is asked to add to tasks that can be built at the same time, and the runner reads as `PlanTask.group`) that the runner proves independent (no dependency between them, their own files only, no serial path, no `risk` or security path, up to `max_subagents`; a file line's `path:12-30` range and leading `./` are cut, so two ranges of one file are a shared file) are built in one wave session (`build/build/wave-<n>/implement`, prompt `task_wave.md`) that dispatches one sub-agent per task card at once. The runner then keeps a changed path no member owns, and the work of a member that reported `blocked` or `needs_human`, sent no report or strayed (every member, when a stray is named by no report), out of the wave (put back as at the wave's start, uncommitted edits from before it included, and kept in the shelf ref `refs/agentflow/shelf/<run>/<prefix>.wave-<n>`, `scope_violation`), runs the build gates once on the combined tree (a red result reopens the wave session to fix it), and reviews and commits each kept task alone in plan order, each commit holding only that task's files. A task turned away (`parallel_demoted`) or set aside is built alone as before, and a grouped task joins no batch. New events: `wave_started`, `wave_attributed`, `scope_violation`, `parallel_demoted`, `wave_finished`. With waves off there is no wave event or behaviour; the prompt lines, the sub-agent event fields and the signals above still appear.
- A wave's kept members are reviewed by one read-only review wave session (`build/build/wave-<n>/review`, prompt `task_review_wave.md`) that dispatches one reviewer sub-agent per member at once, each with a card holding the member's own review prompt (`wave/wave-<n>/review-<m>.md`); its findings become each member's round-1 `review_result` (with `wave`, and the reviewer's `risks`, which the handoff lists as a review session's), and a member with blocking findings is fixed and re-reviewed alone as before. A member the session does not report on gets a review session of its own, as does every member when the session stops (`review_wave_dropped`, also for a session a runner died in), apart from a guard stop, which stays the run's wait. It runs for two members or more, never under a route profile with `wave_review: false` (the engine's `L`). A wave member's review range, in the review wave and in its own re-reviews, holds only its own files (`git diff <start> -- ':(literal)<file>'...`), and a path its own fix session changes outside its files goes back to how it was before the fix (`scope_violation`); once a stop of that fix is settled (answered, approved, retried or unparked) the check starts from the tree as it is then (`fix_rebased`), and it never touches the plan file or what the runner committed meanwhile.
- A wave whose session stops, dispatches a sub-agent the runner did not ask for (a task outside the wave, another model, an agent type other than `general-purpose`, a call that failed, a sub-agent unfinished when the session ended or one started in the background, since its call returns before it finishes) or not exactly one for each member in its first pass (one `guard_tripped` of kind `wave_dispatch`), leaves a stray from its gates' fix, cannot have its cards written (`cards`), or was found started and not done by a resumed runner once an agent of it ran (one paused before its first call starts fresh) is dissolved (`wave_dissolved`; a guard stop for a forbidden path is told to a person once first): its tree is kept in the shelf ref `refs/agentflow/shelf/<run>/<prefix>.wave-<n>.dissolved`, the paths it changed go back to the wave's start, and each member is built alone (`parallel_demoted`, `dissolved`); a wave stop where `HEAD` moved stays the run's wait, told once, as does any stop of a wave one of whose members already has its projected row or a commit (giving the wave up would undo it). A review wave whose reviewers were dispatched wrongly, or not exactly one per member it reviews, or whose cards cannot be written, is dropped (`review_wave_dropped`, `wave_dispatch`), a read-only review wave session gets the `Agent` and `Task` tools (and only it), allowed for `general-purpose` sub-agents only, and `subagent_finished` carries `ok: false` for a call that came back as an error.
- A build wave session's `max_budget_usd` is the build role's cap times its member count and a review wave session's the review role's cap times its member count; the timeout of either is `defaults.step_timeout_min` plus 15 minutes. A build wave session is never resumed after a stop or a killed runner (only the runner's own gate fix loop resumes it) and never rolled over, so a stop, a crash or a rollover of it dissolves the wave; each member's `wave_attributed` entry carries its one-line summary (`summaries`), which becomes its projected row's summary.
- A sub-agent's `subagent_started` and `subagent_finished` events carry its `description` (cut to 200 characters) and `background` (true when the call set `run_in_background`, any truthy value), and `subagent_finished` also carries `cost_usd`, estimated from the sub-agent's own stream lines at the session's prices.
- With `parallel.max_subagents` above 1, `agentflow explain` lists the waves the plan's `**Parallel group:**` lines would form (a `build/build/wave-1` line naming its tasks, only on the `claude` agent and with a plan), the plan's doubt review is told which ungrouped tasks could share a group (`{parallel_candidates}`) and to check that a group's tasks are independent, and the run records those pairs once as a `parallel_candidates` event; with waves off none of this appears, apart from the doubt review's new line asking it to check any group.
- `parallel.max_subagents` (1 = off, the default; at most 6) and `parallel.serial_paths` switch on waves of plan tasks built together by one session's sub-agents, with `skills.map.build_wave` (default `agentflow-build`) and a route profile's `wave_review` (`false` in the engine's `L`); `validate` checks them and warns when the build phase is not on `claude` or the pack's own `prompts/plan.md` never asks for a `Parallel group` line; the Settings form edits the two `parallel` keys; with waves off there is no wave event or behaviour; the prompt lines, the sub-agent event fields and the signals above still appear.
- `hitl.digest: true` turns each notification into one machine-wide line, such as "2 items need you (1 holds a run); 3 runs progressing", sent only when it differs from the last one sent (a digest that cannot be built falls back to the plain message, with a `notify_failed` event); it is off by default, has a `validate` check and a Settings form field.
- `hitl.park_kinds` names the stops a plan task may park on (`needs_human`, `blocked`, `gate_failed` and the other task stops; `[]` parks nothing, and a run-wide `budget_exceeded` or `environment` stop never parks), and `hitl.park_independent` now defaults to `true`; both have `validate` checks and Settings form fields.
- `agentflow approve <run> <key> --constraint` lifts a constraint gate in one step: with `guardrails.constraint_override` (`{trailer, gates}`, a trailer `reject_trailers` lists) set, a stop one of those gates failed on says so in its inbox, a person approves it, and the runner writes the override commit on `HEAD` itself, ending `<trailer>: <name>` (`--by`, else your login name; the dashboard's "Approve the constraint" also writes your login name, never `dashboard`), records `constraint_approved` and goes on with no `agent_commit` trip. The approval is refused for the runner's name, inside an agent session, for a stop with questions and when no constraint gate failed on the key; `finish` still refuses the trailer on any other commit. The key has `validate` checks and is protected on the Settings page.
- A parked task stop can be approved, answered or retried by its key (`agentflow approve <run> <key>`, `answer --key`, `retry <run> <key>`); settling one while the run waits on a promoted parked stop parks that one again, so the run goes on. `agentflow inbox` shows a parked stop's kind, its blast radius ("blocks task 2; task 3 continues") and its ways out (with `--note "..."` on the approve of a repeated block, as in its constraint line), and `reject` refuses a parked key until it is the run's wait. An `approve` or `answer` while a runner is live only records, and that runner picks it up.
- The dashboard Inbox shows a parked stop with its way on (an answer for one with questions, an approval for one without, its note rule following the stop that parked), an "Approve the constraint" button on a stop a constraint gate failed on (it arms on the first press and sends on the second, and `POST /api/runs/<id>/approve` takes `constraint: true`, judged against the run's own trusted config), and an "Approve all N" button in the approvals group that arms, then approves each phase approval that needs no note and was already shown when it armed (one that arrives in the 4 seconds is left for its own card).
- The dashboard's Plan tab (the run's plan view) shows a task that names a file a stopped task also names as waiting on it, as it already did for a task that depends on it; the same rule decides which tasks a parked stop holds back (its blast radius).
- Two park signals join the vocabulary a lesson can target (`parked_units`, the stops parked to go on with other tasks, and `park_resume_rework`, the parked tasks that then had an unshelve conflict settled or a step retried); both are always present, lower is better, and the scorecard's baseline for them starts at the next `agentflow scorecard --freeze`.

### Fixed

- A resumed step sent back for review fixes that has no session of its own (a wave member, whose work its wave's session did) starts fresh led by the note it was reopened with, which it lost before; this holds with waves off too.

### Changed

- Any stop of a plan task's own step now parks (not only a `needs_human` the agent marked `can_continue_without`) once the resolver could not clear it and some other task can still run: the runner shelves the task's uncommitted work in a ref (`refs/agentflow/shelf/<run>/<task>`, the task key with `/` written as `.`), puts those paths back to `HEAD`, and builds the tasks that neither depend on it nor name one of its files. The shelf is applied back before the task runs again; one that no longer applies changes nothing and stops on `<task>/unshelve`, and approving that goes on with the tree as you left it. The task's review then covers only its own work, from the `HEAD` the shelf was applied on (`unit_unparked` `head`), and a review session that stopped before the park starts fresh, with your note or answers. A run's shelf refs are kept past `finish`, so the work stays recoverable, and deleted when the run is archived. A forbidden-path guard stop that parks has its forbidden edit set aside (put back as at `HEAD`, kept in the shelf ref) instead of shelved, so approving it resumes the task cleanly. A stop stays a stop when nothing else can run and no other task is parked, for a guard stop where `HEAD` moved, and with `hitl.park_independent: false`; each stop's own notice is sent once (`hitl_notified`), and walking the run again or resuming it does not repeat it; a park sends its own `parked <key>: …` notice, and promoting a parked stop to the run's wait (again after a demotion) sends the "No runnable task remains" one. `verify` never starts while a task is parked.
- A stopped member of a batch of tasks (`step.batch`) no longer stops the run: it is split out of its batch (`plan_batched` with `split`, every other batch kept, so a resume sees it) and parks alone, later running with a review of its own, while the rest of its batch goes on in a fresh session under the batch's one review. A batch member held behind a parked task is split out the same way, so the batch's review covers only the members that ran. A batch's last member still stops, since its review is the only one of the members committed before it. Rejecting a stop of a task that was ever in a batch of several, split out since or not, refines the whole phase, so no member committed without a review of its own is passed over.

## [3.0] - 2026-11-20

### Added

- The usage-window governor (`usage.*`): above the soft mark no new run or phase starts, above the hard mark no new session; held runs go again closest to `finish` first; the dashboard header shows the window.
- `carry` on a `foreach: plan_task` step (`{max_tasks, max_context_pct}`, off by default: `{max_tasks: 1}`) lets the next task's implementer resume the previous task's session while that session is clean, below `max_context_pct` of its context (40 by default), not rolled over or compacted, and holds fewer than `max_tasks` tasks; a task the plan sizer flagged `risk` or sized above the session's effort starts fresh, every reviewer stays fresh and every task keeps its own commit. Each decision is recorded once as `session_carried` or `carry_declined` (with its reason). A bad `carry` is refused when the config loads.
- Every run session's call is capped by its role's turn and spend caps (`--max-turns`, `--max-budget-usd`; `run --dry-run` prints both). A capped review (`role: review`) stops at once as `turn_cap` or `budget_cap`, even with a result, so a truncated review is never taken as complete; a usage-window refusal is still a hold. A capped editing step with no valid result gets one wrap-up turn per approval (the same session, `--max-turns 3`, at most $2.50, a `session_capped` event), and stops as `turn_cap` or `budget_cap` when that turn does not finish it, with what is left to do (`signals.todo`, cleaned, one line each) and four ways out in the inbox: approve to raise the cap once, approve with a note to split or descope, or retry. A capped call never counts as a dead agent.
- A Claude call can pass a per-call spend cap (`--max-budget-usd`, from `AgentCall.budget_usd`) and gets the shell-output cap `BASH_MAX_OUTPUT_LENGTH` from `agents.claude.bash_output_chars` when that is above 0 (set by the runner, so `defaults.env` and the inherited environment can't raise it); a result that says the CLI stopped at a turn or spend cap is read as a cap (`AgentOutcome.capped`), not as a failed agent.
- A read-only session's first prompt tells it what it may do and not to stop `blocked` for a denial, and gives it a table of the gates the runner already ran on the run's work (the newest result per gate, up to 20, escaped for `|`); it is the new `{read_only_note}` prompt placeholder, empty for every other session.
- `agents.claude.read_only_roles` (`[review]` by default) and `watchdog.read_only_idle_min` (5) are new keys, with `validate` checks (a role not in `models`, a step of that role that edits the tree, a read-only flag, `--agent` included, in `base_args` or the `command`'s arguments, a non-Claude agent that lists roles, an idle limit above `no_progress_min`) and Settings form fields.
- Each Claude run session gets a run brief, a cached system prompt (`--append-system-prompt-file`) holding the repository's agent rules, the engine preamble, the step's skill and `brief:` files and the result contract, all read at the run's fork commit and never from a working tree; the user prompt keeps only what is specific to the step. A session is pinned to the brief it started with (`agent_started.brief`), every resume passes it, and a brief that can't be given again starts a fresh session (`brief_replaced`). A brief that can't be built or written gives none (`brief_skipped`), and rules it can't carry are left to Claude (`rules_fallback`). The retro, sizers and Codex get none.
- `context.run_brief` (on), `context.resume_gate_lines` (80) and `project.agent_rules` (`[CLAUDE.md]`) are new keys, with `validate` checks (including a warning for each memory file a run brief could not replace, `CLAUDE.local.md` and case variants such as `claude.md` included, for a tree at `HEAD` too large to list within bounds, and for a pack override of `_preamble.md` or `_result.md` that is not committed) and Settings form fields for the two `context` keys.
- `agentflow doctor` has a `claude user settings` check (when `agents.claude.user_settings` is off) that names what your own Claude settings hold that run sessions no longer load (enabled plugins and hook events), and warns about `env`, `apiKeyHelper` and `permissions` there; it reads one file and prints key names and counts only.
- The Metrics tab shows what share of cost went on cache writes, and a "Where the tokens go" table by step kind (sessions, cost by token class, turns p50 and p90, prefix write, tool-output size).
- Six cost signals join the vocabulary a lesson can target (`cache_write_share`, `prefix_write_tokens`, `session_turns_p90:<kind>`, `tool_output_kchars:<kind>`, `compactions`, `usage_holds`), so `lessons`, `scorecard` and the retro digest see them; the scorecard's baseline for them starts at the next `agentflow scorecard --freeze`.
- Run metrics split a run's cost by token class (`usd_split`, `tokens`) and by step kind (`by_step_kind`: sessions, cost, turns, prefix writes and tool-output size per kind such as `build.implement`), and `aggregate` adds `usd_split` and `step_kinds` with the median and p90 over every run's sessions. A run from before `usage` shows empty splits.
- The run state keeps the latest `usage_window` per window (`usage_window`), and a run notes once per setting, in a `cli_setting_ignored` event and `cli_settings_ignored`, when the Claude CLI did not honour `cache_ttl` (the writes landed in the other lifetime) or `lean` (auto-memory was still on). The run goes on.
- `agent_exited` carries the invocation's `usage`: its tokens and USD split by input, output, cache read and 5-minute and 1-hour cache writes (summed over every `result` the invocation sends, never the session's resumed total, and estimated from the messages when no result reported any), its turns, terminal reason, prefix write, tool-output size and whether auto-memory was on. A new `usage_window` event records the five-hour and seven-day utilization when it moves by 5 points or its status changes.
- `agents.claude.cache_ttl` (`5m`, `1h` or `cli`), `lean` (on by default) and `user_settings` (off by default; the user file may set it) are new keys for Claude run sessions, with `validate` checks, Settings form fields and a note for Claude Code 2.1.327 or later.
- With `route.mode: observe` or `on`, the runner raises a run's route profile mid-flight when the plan turns out bigger or riskier than the triage said (more than 3 open tasks: `M`; 12 or more, a task the plan sizer flagged `risk`, or the security overlay: `L`), before the phase starts and again once build's plan sizer answers, and never lowers it. Under an applied profile, per-task reviews run at `medium` unless the plan sizer flagged the task `risk` or the task's own files touch the security overlay's paths. The new `route_upgrades` signal counts the upgrades.
- With `route.mode: on`, the run's route profile applies: the steps in its `skip` are skipped, `doubt_rounds` caps each phase's doubt rounds (never above `autonomy.finding_rounds`, never below 1), and `per_task_review: false` drops the review of a plan task the plan sizer did not flag `risk`, outside the security overlay. `agentflow explain --profile <P>` shows the steps a profile skips.
- With `route.mode: observe` or `on`, a short read-only triage session sizes a run before its first phase and the runner records the route profile its rule picks (`route_profile`); the session may only propose a larger profile, and a triage that edits the repository stops the run as `sizer_edit`, checked before the first phase even if the pack later turns `route` off. `validate` reserves the step id `route`.
- `route`: profiles `XS`, `S`, `M` and `L` that skip steps, cap doubt rounds and drop per-task review, off by default (`route.mode`: `off`, `observe` or `on`). The engine ships the grid, `validate` keeps every obligation and the `finish` and `ci` steps out of a profile's reach, and the Settings form edits `route.mode`.
- The Board filters by lane, status, "needs me" and a search over module, issue and branch, kept in the URL, and Done shows the newest `dashboard.done_shown` cards first with **Show all**.
- Board cards show a phase progress strip, a "needs you" marker with how long it has waited, the live agent count and the step in words.
- `dashboard.done_shown` (10 by default, 1–1000): how many Done cards the Board shows before **Show all**.
- The Inbox groups decisions by run or by kind, takes `j`/`k`/`o`/`a`/`r` from the keyboard (approve takes two presses), and keeps a card you were typing on when the decision is made elsewhere, saying who made it.
- `informed_approval:<phase>` in signals, `agentflow scorecard` and the Metrics tab: the share of a person's phase approvals that viewed every newest revision the phase produced on the dashboard.
- `dashboard.inbox_legacy` (false by default): also show the old Needs-human list at the bottom of the Board (the Inbox tab stays), for one release.
- The Files tab shows the run's own documents in full (`issue.md`, each phase's handoff, refine notes, `pr.md`, `progress.md`), and the branch's changes since it left the base with a diff per file: the pull request's diff, readable before the pull request exists.
- The Plan tab's Tasks mode lists each plan task with its status, tries, review and cost, groups the tasks by status or by dependency wave, and shows what a blocked or parked task holds up and which tasks could go on without it.
- A run's Agents tab lists every session the run started (attempts, resolvers and sizers labelled in words) with model, effort, cost, exit and result, and opens each one's transcript as a readable conversation that follows a live session.
- `agents.claude.max_turns_by_role` (`{review: 45, plan: 60, build: 60, debug: 60, mechanical: 15}`, in the CLI's API-call unit), `agents.claude.session_budget_usd` (`{review: 4, plan: 10, build: 10, debug: 10}`) and `agents.claude.bash_output_chars` (15000) are new keys, and a step may set its own `max_turns`, each with `validate` checks (`0` is no cap, `null` removes an entry, a role must be in `models`, a warning on a non-claude agent; a step's `max_turns` that is not a whole number from 1, a `true` in either map or in `bash_output_chars`, and a spend cap too large for a number are refused when the config loads) and a Settings field. `--max-turns` and `--max-budget-usd` join the flags `validate` refuses in `command`, `base_args` and `effort_arg`, with the key that sets each; `autonomy.resolve_kinds` gains `turn_cap` and `budget_cap`.

### Changed

- The engine is 3.0, a major version: a pack's `engine:` range must include 3, and a pack that declares `>=2,<3` is refused when its config loads until the range is edited (to `>=3,<4`, which `agentflow init` now writes). The pack format stays `version: 2`. The reason is that the usage-window governor is on by default and holds runs and sessions that 2.x would have started.
- The prompts that told a session to run the build or verify gates before it finished (`task_inline`, `fix`, `ci_fix`, `fix_findings`, `sync_conflicts`) now say the runner runs them after the session, and to run only the tests it wrote, changed or covers; the fix turn's lead says to re-run only what failed, with quiet flags. The preamble's `## Shell` gains three lines (quiet flags for tests, Glob and Grep with a result limit instead of `grep -r`, `find` or `ls -R`, read a file once), and `agentflow-build` asks for quiet flags. `validate --fix` repairs a pack override that holds the old sentences (six new retired entries).
- A pack's `agents.<name>.max_turns` no longer caps the roles `agents.claude.max_turns_by_role` names (`review`, `plan`, `build`, `debug` and `mechanical`): they get the role caps, and `max_turns` stays the cap for every other role. The Settings page's agent note says so. Upgrade impact: a pack that sets `agents.<name>.max_turns` now gets the role caps for those roles, so a run may stop at a cap it did not hit before (set a role to `0`, or raise it, to keep the old behaviour); and a pack that removes a role from `agents.claude.models` (for example `models: {mechanical: null}`) must also set `max_turns_by_role.<role>: null` and `session_budget_usd.<role>: null`, because the engine's caps still name the role and `validate` errors on a role not in `models`.
- A doubt review after the first round (`spec_review`, `plan_review`) is shown the artifact's diff since the last review started, in front of the earlier findings and their dispositions, and gets half the resolved turn cap (the step's `max_turns`, else the role's `agents.<name>.max_turns_by_role` entry, else `agents.<name>.max_turns`; none when none is set or the role's entry is `0`). With no usable base (no earlier review in this round, an unreadable base, a deleted or new artifact, an empty diff or one over 400 lines), it gets the full prompt as before. The first round, the stop rules and the finding numbers are unchanged.
- Sessions of a role in `agents.claude.read_only_roles` (`review` by default, the retro included) now run read-only: `dontAsk` with only `Read`, `Grep`, `Glob`, `Bash` and `Write`, an allow list of read-only `git` commands and writes only in the run's workspace `out/` folder (where the result file goes; never `progress.md`), no MCP servers and no skills listing, so their prompts (and those of reconcile steps and the record step) name skill files instead of skills. A session keeps the setting it started with when it resumes, whatever the config says by then; a workspace path a permission rule can't name exactly runs the step as before and records `read_only_skipped` once per run. A read-only session with no tool call open ends after `watchdog.read_only_idle_min`. Its denials are recorded with `read_only: true`, left out of the `permission_denied:<tool>` signals, reported as by design and marked so in the retro digest. A reviewer that changes the tree anyway fails the step with `read_only_edit` (the stop quotes the paths and names at most 15), also when a later session of the step is no longer read-only (a rollover after a config edit, a restarted runner), and a retry is refused until those paths are reverted. **Upgrade impact:** a pack whose `role: review` step sets `output`, `gates`, `commit`, `expect`, `fix_loop` or `reconciles` now fails `validate`; a pack prompt that tells reviewers to run tests will see those commands denied; `agents.claude.read_only_roles: []` keeps the old behaviour.
- A resumed session gets a shorter prompt: a fix turn carries the gate output cut to `context.resume_gate_lines` (the first failure and the tail of each gate's output, with its log path), a refine round that resumes its session sends only the note, and a session that has the run brief gets a one-line result reminder instead of the result contract.
- The step's id, its result file's path and the run's notes (what it already found, the code map, the lessons) move from `_preamble.md` and `_result.md` into a new engine prompt, `_step_head.md`, which every session's prompt now carries between the two; the wording is the same except that the preamble and the result contract point at it. A pack's copy of either file keeps working, and `validate --fix` repairs an exact old copy (three new `Retired` entries). While `context.run_brief` is on, `validate` warns about a pack copy of either file that holds a placeholder a run's brief cannot fill, because the sessions of such a pack will get no brief. A resumed turn now starts with a one-line reminder that names the result file.
- Claude run sessions now use the new `agents.claude` keys: the 5-minute prompt cache by default (neither an inherited TTL variable nor the pack's `defaults.env` can override it), a lean prefix (`--exclude-dynamic-system-prompt-sections`, `--strict-mcp-config`, no auto-memory) and `--setting-sources project,local`, and sizer sessions drop the skills listing (`--disable-slash-commands`). **Upgrade impact:** runs stop loading your own Claude plugins, hooks, MCP servers, `env` and `apiKeyHelper` from your user settings; `agentflow doctor` flags what yours hold, and `agents.claude.user_settings: true` in your user file keeps the old behaviour. `validate` refuses `--setting-sources` in `agents.<name>.base_args`, since the runner sets it. A CLI that refuses one of these flags stops the step as `blocked`, naming the flag and the fix, instead of being held as an outage.
- The engine's defaults now use `sonnet` for the `plan` and `debug` fallback models and the define, plan and build phases' planning models, and turn the watchdog on at `watchdog.no_progress_min: 15`. A pack that states its own values is unaffected.
- Decisions waiting on you move from the Board's Needs-human list to an Inbox tab with a count in the header. Each card has a title in words, the inbox text with its CLI lines folded away, the facts and artifacts it needs, what a stop holds up, and forms in place of the browser's prompt boxes. `dashboard.inbox_legacy: true` brings the old list back.
- A Board card lists every live agent of its run, not just the newest, and the Agents tab groups agents by run, puts idle ones first and opens each one's transcript.
- A run's Activity tab tells its whole log as sentences ("Task 9 · implement finished: …", "You approved define"), filtered to Decisions, Agents, Gates, Commits or Stops. It folds agent turns into "Agent active 14 min, 37 tool calls", pages back to the first event, and shows each line's raw JSON on demand. The run detail no longer sends its last 300 raw events.

### Removed

- The run detail's 16 KB transcript tail (`transcript`, `transcript_file`); the Agents tab's transcript viewer replaces it.

### Fixed

- `validate` now refuses the permission flags and `--setting-sources` in `agents.<name>.command`'s arguments too, which reach every call as `base_args` do.
- The guards' tree snapshot no longer misses a same-size edit made in the second the index was last written: its copy of the index keeps the index's mtime, so git still re-reads racily clean entries.
- A bare `route.mode: off` (which YAML reads as false) keeps the route off at run time instead of triaging every run; `validate` still names it. A route profile may no longer skip a group, repeat or step whose nested or `review` step is a `finish`, `ci` or `foreach` step or an obligation's `step:<id>` evidence, and the runner and `explain --profile` never skip a `finish`, `ci` or `foreach` step even in a pack that was not validated.
- A spec whose answered questions sit under a plain `Resolved:` line (or a `### Resolved` heading) no longer counts them as open: the default `spec_has_open_questions` stops at any of these, and the `record_decision` prompt files a recorded answer under a bold `**Resolved (...)**` heading.
- A repeat group whose round asked no questions while its `until` condition still fails stops for a human after that round instead of running the same round again, and its `max_rounds` stop names the condition (`not spec_has_open_questions`, not `inline condition`) and says why it still fails.

## [2.9] - 2026-11-17

### Added

- On the Spec and Plan tabs you can comment on lines. **Request changes** turns the comments into one reject note (`L34: …`) that you edit before it is sent, and **Approve** sits under the document it approves.
- A run's page in the dashboard has Spec and Plan tabs: each revision `define` and `plan` committed, rendered or raw, a diff with the previous one, and the review findings by round with a dot on their line.
- A dashboard approval of a phase records the spec and plan revisions the page showed (`viewed` on `phase_approved`). The CLI's approvals are unchanged.
- `dashboard.artifact_max_kb` (512 by default, 16–8192): the largest spec, plan revision or diff the dashboard loads.
- `gates.<name>.group` and `gates.<name>.resource`: gates of different groups run at the same time (each group in set order), and gates that share a resource never overlap within a run. Gates with no group run in order as before, and leaving early kills every group's processes.
- `gates.<name>.inputs`: a gate that passed in the run is not run again while none of the files its globs match has changed, even on another tree, and `conformance` accepts that pass as floor evidence on the final tree only when the gate's input hash there is equal. A step whose verify gates were reused still counts as verified work, so its commit leaves the earlier `step:` evidence standing. New `gate_cache_hit` event, `gate_result.input_hash`, and the `gate_cache_hit_rate` signal. Without `inputs`, nothing changes.
- `gates.<name>.affected` and `phases.<name>.steps[].gate_tier`: a step at `gate_tier: affected` runs each gate's `affected` command (`{run, paths}`) on the files it changed, each name shell-quoted (`validate` refuses a `{paths}` that is not its own unquoted word), and skips a gate none of them matches; above 200 paths or a 64 KiB command the gate runs in full. The engine defaults put `review/fix_findings` and `ship/finish.sync` at that tier; `ship/ci.fix` stays full, since the `ci` step pushes its fix with no audit after it. For the same reason, the merge `finish` repeats when GitHub calls the open pull request conflicting runs the `sync` gates in full. Such a result carries `gate_result.tier: "affected"` and is never reused, never floor evidence and never a full-suite run, so the full `verify` set still runs on the final tree. Without `affected`, nothing changes.
- When a step ran the affected tier, `finish` runs the full `verify` set once on the committed tree it is about to audit and push, reusing any pass that still holds there, so the audit has its evidence. A failure goes to a session of the `sync` step at the full tier (`ship/finish/final_fix`, with its fix loop), and the runner commits its fix before the audit, and a stopped `final_fix` session resumes on approval before anything else in `finish`. With no `sync` fix loop, or once that session is done, it is the audit's usual `gate_failed` stop. A run with no affected-tier result finishes as before.
- `ci.early_pr_after` (`""`, off, by default): the runner pushes the branch and opens the draft pull request as soon as the named phase is approved (`pr_opened` with `early: true`), so CI runs while review does. It is a draft only: `finish` still audits the final tree, then pushes it and updates the description (`pr_updated`) instead of opening another, and marking it ready still needs the audit and a green CI: the `ci` step watches it only after `finish` updated it, and reads its checks only while its head on GitHub is the sha the runner pushed last, the merge `finish` pushes again for a conflicting pull request included. A GitHub or push failure then is `early_pr_failed` and never stops the run; `finish` opens the pull request as usual. `validate` wants a phase before the one holding `finish`.

### Fixed

- The run page's Overview and the drawer draw a waiting decision again; the Spec and Plan tabs' approve bar had taken over its drawing function.
- The Backlog no longer shows a module `issue-<N>` whose GitHub issue is closed: such a module is done as `issue closed` once `gh` says so, unless a run of it is live (asked once, then recorded; `agentflow backlog undone` overrides it). Before, a closed issue's module stayed when its run directory was gone, since the branch checked for a merge lacked the issue title's slug.
- A plan names its spec for the "plan complete on <branch>" reason with a plain `Spec:` label or a Markdown link (`**Spec:** [SPEC-x](…/SPEC-x.md)`) too, not only with a backticked path after `**Spec:**`.
- The Spec and Plan tabs refetch their revisions and findings when you come back to them, flag a cut diff (and round its size up), keep your line comments in **Request changes** while you look at a diff, and list only the findings of their own phase or on their own files. A finding's line that is negative or longer than nine digits no longer breaks the findings panel.

## [2.8] - 2026-11-16

### Added

- Each run has its own page in the dashboard (`#/run/<id>/<tab>`), with a stage rail, a waiting banner, Overview, Activity, Gates and Files tabs, and only the buttons the run's state allows. A card's click opens it, and Space opens a short peek.
- `dashboard.board_refresh_s` (2 by default, 0.5–60): the most often the dashboard refetches the Board while events arrive.
- `/api/events?quiet=1` sends each agent session's turns as one `agent_activity` message (last tool, context %) at most every 2 s, the newest always delivered. The dashboard page uses it.
- `watchdog.no_progress_min` (0, off, by default; a finite number up to 1440) ends a step's agent session whose stream has been quiet for that many minutes and stops it as `step_timeout` (`watchdog_fired`), which a resolver may settle. While a tool call is open, and always for Codex, the limit is at least `defaults.gate_timeout_min`.
- `preflight.enabled` (off by default) checks the machine once before a run's first phase: each program of the lane's gates is on `PATH` and starts `--version`, Docker answers when a gate runs it, and the `setup` gate set passes. A failure is one `preflight_failed` stop before any agent runs, approved without a note because approving runs preflight again; a pass is cached for the day.
- A resolver may name its stop's cause in `stop_class` (`environment`, `flaky`, `guard_false_positive`, `spec_gap`, `impact`, `repeated_failure`), recorded once per session as `stop_classified`. For `flaky`, when the resolver changed nothing, the runner reruns each failed gate alone twice and records one `flaky:` run fact if they all pass. Each rerun is the whole gate, and the engine's resolve prompt asks for `stop_class` by default, so a `flaky` claim on a `verify` gate that runs the full suite costs two more runs of that suite. A stop whose resolve attempts are used is recorded as `repeated_failure`.
- A resolver's `environment` is checked by probing the step's gate programs. When the probes fail too, the stop becomes one `environment` inbox item, notified once per distinct problem, and again when it is back after an `approve --note` override. `approve` checks the machine again first (`--note` skips the check), `reject` is refused, and `agentflow queue` and the dashboard approve it themselves and resume the run once the checks pass (a run whose worktree is gone is left to a human).
- `ci.watch_max_h` (0, off, by default) watches CI checks still pending after `ci.timeout_min` for up to that many hours instead of stopping for a human: the run is held (`ci_pending`), told to a human once as needing nothing, frees its queue slot, and charges the time to `ci` in `metrics`. A `gh` error or no checks during the watch is no verdict; past the watch the `ci_failed` stop is raised as before. A new runner ends a hold its dead predecessor left open.

### Changed

- Dashboard live updates no longer rebuild what you are reading. Open sections, the scroll position and dialogs survive them. The Board refetches at most every `dashboard.board_refresh_s`, and an open Run page refetches only its own run.
- The dashboard's Board reuses an unchanged run's phase times, today's spend and time and cost, keyed by its event log's size and mtime, instead of recomputing them on every refresh; a live run's are recomputed at least every 30 s. Each refresh still loads every run's state from its log.
- `GET /api/runs/<id>` no longer embeds the run's whole `state.json`: it returns the fields the page shows, plus `actions` (what the run's state allows now), `label`, `stage_rail` and `live_agents`. `?raw=1` returns the old payload for debugging.
- A `blocked_repeat` stop that comes back after a human's approval says so in its notification and its inbox item, with how many approvals it has outlived (`times` on `hitl_raised` and in the wait). The stop and its refusal of a plain approval are unchanged.

## [2.7] - 2026-11-15

### Added

- Three throughput signals, `lead_time_h`, `human_blocked_share` and `full_suite_runs`, for the scorecard and lesson targets.
- `agentflow metrics` prints where each run's wall time went, as time and share per bucket, with its lead time, the share blocked on a human and its full-suite runs, and the same in total.
- The pull request body has a `Verification` section: each acceptance criterion with what ran to prove it, what verify could not run and why, and evidence older than a review fix marked as such. Each text verify wrote is shown as code, so it cannot render, link or mention.
- Synced issues that GitHub marks *blocked by* another issue show `Runs after:` / `Blocks:` on the Backlog and cannot start until the blocker is met, and `doctor` checks that `gh` can read issue dependencies.

### Changed

- `verify` proves the branch works and debugs a failing gate in its own step, with no fix plan of its own; a criterion it cannot run because it needs something outside the worktree (a browser, a running stack) is listed as not verified and is a `minor` finding, no longer a blocking one. `branch_review` judges five axes, checks verify's evidence under `## What verify proved` and no longer re-checks completeness or coverage. A pack override of `verify.md` or `branch_review.md` with the old text gets a `validate --fix` repair, which also adds that section.
- The per-task review in `build` (`@skills.map.review`, the bundled `agentflow-review` skill) also judges the five axes.

### Fixed

- A synced issue no longer shows `Ready` while an issue it is blocked by is still open.

## [2.6] - 2026-11-13

### Added

- `agentflow validate --fix [--dry-run]` repairs pack prompts that hold text the engine retired or that copy an engine prompt unchanged; it writes only `.agentflow/prompts/`, never commits, and refuses to run inside a run.
- `validate` warns about those prompts, marks a warning it can repair `(fixable)` and ends with `N fixable: run agentflow validate --fix`.
- A doubt review of the spec and the plan runs by default in the `feature` lane, before a human approves `define` or `plan`: the steps `spec_review`, `plan_review`, `spec_reconcile` and `plan_reconcile` are in the engine defaults, with the bundled `agentflow-doubt` skill (`skills.map.doubt`) and prompts.
- A reconcile round: the runner reopens the phase on the reviewer's `critical`, `high` and `medium` findings, runs the `reconciles: true` step and the review again, and stops when the artifact did not change, a disposition is disputed, two rounds fixed nothing or `autonomy.finding_rounds` is used up; the reconcile step may change only its `output`, which a guard and the commit check enforce (`outside_output`).
- The approval page and the handoff list each finding of a doubt review with its disposition and status.
- `validate` checks `reconciles` and `blocks_on_findings` steps, and the keys `phases.<name>.steps[].reconciles` and `skills.map.doubt` are protected in the Settings form.
- Signals `doubt_blocking`, `doubt_rounds`, `doubt_actionable`, `doubt_noise`, `doubt_misread` and `doubt_open`, per phase, from the new `doubt_settled` event, in `agentflow scorecard`, the Metrics tab and as lesson targets.

### Changed

- A step result whose `dispositions` is not a list is unreadable, as one whose `findings` is not a list already was.
- The runner's git calls for the snapshot, the commit and the reconcile checks run with `--no-replace-objects`, `core.hooksPath=/dev/null` and `core.fsmonitor=false`, so a user's own fsmonitor daemon is skipped, which can slow commits in a very large repository.
- The autonomy floor: `autonomy.finding_rounds` counts as at least 1, and findings of severity `critical`, `high` or `medium` (or with none) always block, whatever `autonomy.non_blocking_severities` lists. `validate` refuses a value below the floor, and the Settings form refuses one, so a pack that already sets such a value cannot save from the form until its YAML is fixed.

### Fixed

- `{date}` (so the `plan_target` file name) is pinned at run start in `params["date"]`, so a run resumed on another day keeps its plan path.
- Commits with explicit paths (the runner's `commit(paths=...)`) treat them as literal pathspecs (`--literal-pathspecs`), so a path with glob characters names only itself.
- `validate` reports a prompt that is not UTF-8 text as an error instead of stopping on a traceback.

## [2.5] - 2026-11-13

### Added

- The runner sizes every step before it starts, with a short read-only sizer session, and sizes a plan's build tasks and their reviews in chunks from the plan; a step goes up one level once, in the same session, on its first failed gate or a reopening review. `effort.sizing: false` turns it off.
- Events `sizer_started`, `sizer_finished`, `effort_decided`, `effort_escalated` and `plan_sized`, and signals `effort_escalations:<phase>`, `undersized:<phase>` and `sizer_fallbacks:<phase>`, in `agentflow scorecard`, the Metrics tab and as lesson targets.

### Changed

- Define, plan, review and debug steps never run below `medium`, and `validate` refuses an `effort.allowed` with nothing at or above `medium`.
- `validate` refuses the step ids `size` and `size-<n>`, which are reserved for the sizer's own sessions.

### Removed

- The in-session effort check: no prompt asks the agent to size its own step, and the `effort_change` status is gone from the prompts. A result that still sends one is refused with `effort_refused`.

## [2.4] - 2026-11-11

### Added

- `issues.sync_label`, `issues.sync_lane` and `issues.lane_labels`: the dashboard shows the open GitHub issues that carry the sync label as Backlog cards (`issue:<N>`), each in the lane its labels pick. One that carries the in-progress label with no run on this machine shows "Taken elsewhere" and can't start, so two people never work the same issue.
- A feature card can carry an issue number (`init` now writes `feature: [new_module, issue, after]` for a specs pack). Its run, like a synced issue's, labels and comments on the issue and links its PR into the issue's Development section. In the `module_lane`, an issue with no new module works on the module `issue-<N>`.

- The runner keeps the machine awake while it works (`caffeinate -i` on macOS, `systemd-inhibit` on Linux, tied to the runner's process) and lets go when the run stops for a human or ends; `agentflow doctor` has a `keep awake` check, and `AGENTFLOW_NO_KEEPAWAKE=1` turns it off.
- Signals `gate_minutes:<phase>`, `gate_reruns` and `refine_rounds:<phase>`, in `agentflow scorecard`, the Metrics tab and as lesson targets, so slow gates, gates run twice and runner-opened refine rounds show up on any repository.

### Changed

- A PR link to its issue that GitHub refused at `finish` is tried again on every CI round, not only at archive.
- The spec and plan prompts read the run's `issue.md` when the run comes from an issue.
- A gate that already passed in the run on exactly the tree being gated, with the same command and `defaults.env`, is reused instead of run again (`gates_reused`), across steps and phases; `gate_result` events now carry the command's `cmd` digest. Failures, skips and the `setup` set's gates always run again.
- In a fix attempt, the gates the last attempt failed run first, and the rest wait (`gates_deferred`) while one of them still fails; a step still finishes only once its whole gate set passed on its final tree.
- The plan prompt and skill keep whole-suite, other-module and end-to-end commands out of task steps, and the build prompt tells the implementer to skip such a step when a plan has one: the verify gates run them once for the branch.

### Fixed

- A refine round the runner opened on a phase that needs no human (such as `verify`) leaked into the next phase, which then re-planned and re-gated findings that were already settled. Approving a phase now ends its round.
- The verify prompt names `minor` for an observation that blocks nothing; a made-up severity such as `note` counted as blocking and opened a whole refine round.

## [2.3] - 2026-11-10

### Added

- A `policy` config: `policy.obligations` (merged by id; the engine ships `verified`, `reviewed`, `plan_approved` and `red_then_green`, and `engine_floor`, `gates:verify`, can't be removed) and `policy.enforce` (`report` or `block`). `validate` checks them, and the Settings page can't change them.
- A conformance audit at `finish`, before the push: it checks every obligation against the tree about to be pushed, runs the gates that have no passing result on that tree itself, and records `conformance_checked`. The draft PR gets a Conformance section (each obligation, its status, its evidence as `<run>#<seq>` and the tree). In `report` mode (the default) the run still pushes and the section starts `Conformance: N missing (report mode)`; in `block` mode a missing obligation stops the run with `conformance_failed` and nothing is pushed. `--dry-run` lists the obligations that would apply.
- `agentflow scorecard`: the finished runs' signals (gate first-pass, fix attempts, cost, wall and human-wait time, and the new `conformance_missing` and `conformance_waived`) against a baseline frozen with `--freeze` on this machine (`--replace` to refreeze); each signal reads `better`, `worse` or `same`, and any `conformance_missing` above 0 is an SLO breach listed first. The dashboard's Metrics tab shows the same table under Scorecard (`GET /api/scorecard`).
- A run started from an issue labels it in progress, comments on it, and removes the label when the run ends (or, failing that, when it is archived).
- An issue run's PR is always in the issue's Development section, linked through GitHub's API when `Closes #N` didn't link it (a base that isn't the default branch); an epic gets a comment with the PR's URL instead.

### Changed

- `agentflow retry <run> <step>` on a step of a phase that is already approved now runs that step again (it used to do nothing) and settles the phase again, and on a `conformance_failed` stop it also clears the stop, so `finish` audits again.
- An issue run's draft PR body says `Closes #N`, or `Refs #N` for an issue with an epic label.

### Fixed

- The dashboard's dialogs show why a request was refused: a New task the server rejects (a 400 or 409) now names the bad field inside the open dialog, where before the message was hidden under the modal and only the browser console showed `400 (Bad Request)`.
- The dashboard's terminal log names the reason for every refused request (`POST /api/backlog -> 400: <reason>`), not only its status.
- A Claude agent session's Bash tool now runs with the runner's `PATH`, the same one the gates get. Claude Code starts a login shell, and on macOS `path_helper` moved `/usr/local/bin` ahead of the rest, so an agent could find an older `node` or `python` than the gates and stop `blocked`. The runner writes the `PATH` to a `CLAUDE_ENV_FILE` script next to the step's transcript; a `CLAUDE_ENV_FILE` you set yourself is still sourced after it.
- A New task whose module id is a module that's already done says so and how to add work to it (unticked plan steps, `agentflow backlog undone`, or a new id), not "start module:<id> instead" for a module with no Start button.

## [2.2] - 2026-11-09

### Added

- Lessons and retros: every step's prompt carries the engine's and the pack's lessons (`agentflow/lessons.md`, `.agentflow/lessons.md`) through the new `{lessons}` slot, `agentflow lessons` shows each lesson's target signal before and after the runs that carried it, and `agentflow retro` (the `retro_step` session, run by `agentflow queue` when one is due once the first retro, run by hand, has finished) proposes lessons from the finished runs as a draft PR that changes only `.agentflow/lessons.md`. New keys `memory.lessons_max_tokens`, `memory.digest_tokens` and `memory.retro_every_days`; the dashboard gains a Lessons tab and a "Retro due" banner.

### Changed

- Run events carry more of what went wrong: `gate_result.tail`, `hitl_raised.extra`, `ci_round.failed` and `ci_round.tail`, and `step_retry.reason`, which the new `agentflow retry --reason` sets.
- The runner's `push` runs no repository hooks (a `pre-push` hook no longer runs) and pushes an explicit same-name refspec in every lane, so a `remote.origin.push` setting cannot send it elsewhere; a retro pushes its lessons commit by its sha.

## [2.1] - 2026-11-08

### Added

- A step's result may carry `code_map`: up to 8 lines naming existing code (`path:line`, signature, use). The run keeps the newest 40 for every later session.
- `gates.<name>.agent_check`: a gate the implementer runs itself before it finishes, so a lint failure is fixed in the same session instead of in a gate-fix round.
- `context.max_compactions` (default 3): a session that has auto-compacted that often is replaced by a fresh one seeded from `progress.md`. `validate` now checks the `context` limits.
- `agentflow init` finds a `docs/specs` folder (so the Backlog and "+ New task" are written for it), and sets `project.docs.spec_file` when most of its files are named `PREFIX-<module>.md`.
- The dashboard header shows the engine version (`v2.0`), served by the new `GET /api/info` route.
- This changelog, with a test that it has an entry for the current version.

### Changed

- The build prompts list a step's `agent_check` gates for the implementer to run before it finishes; with none, they read as before.
- Every session's prompt shows the run's code map, and the build prompts stop sending a fresh session back to the plan.
- The bundled plan skill asks for an `**Interfaces:**` list per task, naming the existing code the task calls by `path:line` and signature.

### Fixed

- Auto-compact now fires at 60% of a 200k window instead of 60% of the models' 1M window (600k tokens, so it never fired before the runner's 80% rollover). The runner sets `CLAUDE_CODE_AUTO_COMPACT_WINDOW` from `context.context_window_tokens`, whose default is now 200000 instead of `auto`.

## [2.0] - 2026-11-08

The first changelogged release. It sums up the work from 2026-11-05 to 2026-11-08.

### Added

- Engine and pack split: the engine is project-agnostic and a repository's `.agentflow/` pack holds only config and prompt overrides.
- Installable tool: `pyproject.toml` with an `agentflow` console script, plus bundled generic stage skills.
- Config layers (engine defaults, starter, pack, personal user file) with null deletion and a protected-settings hold; `config show --effective` and the Settings page show each value's layer.
- Starters for python-uv, node-pnpm, go and docs-only repositories.
- `agentflow init` (detects the base branch, starter, gates, docs and skills and writes a sparse pack) and `agentflow doctor`.
- A `specs` work source that lists one module per spec file, with Backlog start, finished-module detection from the base branch on origin, and `agentflow backlog done|undone`.
- A soft run budget that only notifies and a hard run budget that stops the run for approval.
- Resolver sessions and refine rounds that take recommended answers in every phase except the human-only question kinds (default `boundary`).
- `SETUP.md`, an agent-driven setup guide with an update flow, and a GitHub Actions CI that runs ruff and the test suite.

### Changed

- Worktrees live in the state dir by default, and config layer changes are noticed during and across a run.
- A refine round redoes only the task whose stop was rejected, and skips the review of a task whose refine changed nothing.
- Agents and gates no longer see leaked environment variables (`defaults.env_inherit`).
- A build stops before its first task when a plan task names a forbidden path.

### Fixed

- `cancel` falls back when a run's recorded config no longer loads.
- `validate` reads an unreadable permission settings file as a warning instead of raising.
- Format characters are stripped from model text shown in the pull request body.
- A rollover test no longer races the adapter's SIGTERM.

[Unreleased]: https://github.com/anhhai680/agentflow-harness/compare/v2.0...HEAD
[2.0]: https://github.com/anhhai680/agentflow-harness/releases/tag/v2.0
