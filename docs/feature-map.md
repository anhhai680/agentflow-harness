# Feature map

This file lists what an operator can do with agentflow, one entry per feature, including features this repository's own pack doesn't use. A feature's id never changes once it is on `main`, so other documents and the knowledge graph can point at it. `agentflow/tests/test_feature_map.py` checks the file: every command of `flow.py` and every dashboard tab has exactly one owner, every agentflow command the map names exists, and every Code link points to a file in the repository. A **See it work:** command is safe to run unattended: it makes no git or GitHub write, creates no run and calls no model. A command that isn't is followed by `(needs a run)` or `(calls a model)`, or the line describes the dashboard view, the event in `agentflow status <run>` or the GitHub result instead.

## Setup and config

### `setup`: Set up a repository
Get a repository ready for agentflow, or find out what is missing before a run fails on it.
- **Commands:** `agentflow init`, `agentflow doctor`
- **Files:** `.agentflow/config.yaml`, `backlog.yml`, the user config (created once when there is none)
- **See it work:** `bin/agentflow doctor` prints one `ok`, `warn` or `fail` row per check: the agent CLIs and their logins, `gh`, `origin`, the claims on `origin`, the state dir and each gate's programs; when there was no user config it creates one and shows a `user config` row first (`created ~/.config/agentflow/config.yaml (workspace.roots = ["~/code"])`), and never touches a file that is there. On native Windows it also prints a `platform` row (`native Windows is supported`) and one row per platform guarantee, `full`, `degraded` or `unavailable`, and a missing Git for Windows `sh` makes `gate shell` fail. `agentflow init` itself writes a sparse `.agentflow/config.yaml` that names the starter and marks its gates unconfirmed, and the same user config with a `wrote <path>: workspace.roots is […]` line, so this line describes that result instead of running it.
- **Against CI:** `doctor` reads the workflows on the base branch and warns about a tool version that differs from the one CI states, about CI steps with no gate, and, in a pack with the vuln lane, about a lockfile with no frozen install. `init` gives a gate detected in a subfolder with its own lockfile (and no workspace above it) `inputs`, and with the vuln lane proposes frozen-install gates in `gate_sets.lockfiles`. On a GitLab repository `init` reads gates from the plain jobs of `.gitlab-ci.yml` first, writes `backlog.claim_ref: branch` and `lanes: [feature, bug]` and proposes no audit gate or `vuln` block, and `doctor` compares the gates with those jobs.
- **Code:** [init.py](../agentflow/init.py), [detect.py](../agentflow/detect.py), [detect_gitlab.py](../agentflow/detect_gitlab.py), [detect_folders.py](../agentflow/detect_folders.py), [doctor.py](../agentflow/doctor.py), [doctor_ci.py](../agentflow/doctor_ci.py), [ci_tools.py](../agentflow/ci_tools.py), [platform_report.py](../agentflow/platform_report.py), [user_seed.py](../agentflow/user_seed.py)

### `pack-check`: Check the pack
Check a pack after every edit, and see which layer each setting comes from.
- **Commands:** `agentflow validate`, `agentflow config show`
- **Files:** `.agentflow/config.yaml`, the user config
- **See it work:** `bin/agentflow validate` prints `ok: config.yaml is valid (0 warnings)`, or one line per problem; `bin/agentflow config show --effective ci` prints each `ci.*` value with the layer it came from, such as `ci.timeout_min: 120  [project]`.
- **Code:** [config.py](../agentflow/config.py), [config_validate.py](../agentflow/config_validate.py), [layers.py](../agentflow/layers.py), [pack_fix.py](../agentflow/pack_fix.py)

### `settings`: Edit settings in the browser
Change the pack's settings and your own from a form, with the comments in `config.yaml` kept.
- **Dashboard:** the Settings icon (`tab:settings`) opens the Settings page, with a repository section and a Your settings section
- **Files:** `.agentflow/config.yaml`, the user config
- **See it work:** in the dashboard, open Settings, change a field and save: the page writes the same key into `.agentflow/config.yaml` and leaves its comments alone, while a Your settings field goes to the user file. A key the form can't change is a read-only row with its value and how to change it, and the **Read-only** filter lists those rows alone. Each code host has its own group, which says **not used** when the repository is not on that host. On an Azure Boards repository the Azure Boards section is a form (the sync tag, iteration, team and the other `azure_boards` fields). A hand edit to the pack file or the user file takes effect on the dashboard's next refresh, with no restart.
- **Code:** [config_edit.py](../agentflow/config_edit.py), [config_keys.py](../agentflow/config_keys.py), [config_rows.py](../agentflow/config_rows.py), [config_groups.py](../agentflow/config_groups.py), [settings_page.js](../agentflow/dashboard_ui/settings_page.js), [settings_rows.js](../agentflow/dashboard_ui/settings_rows.js)

### `workspace`: Work on several repositories
Tell agentflow which repositories belong together, and run a view in each of them with `--all`.
- **Commands:** `agentflow workspace list`
- **Files:** the user config's `workspace.*` keys (`roots`, `repos`, `exclude`)
- **See it work:** `bin/agentflow workspace list --json` prints a `repos` list whose rows have an `id`, a `name`, a `path` and a `state` (`live` when the repository has a pack), and the repositories it skipped. `bin/agentflow status --all` then shows each repository's runs under its name, after a `host: GitHub` line (its forge and tracker).
- **Code:** [repo_set.py](../agentflow/repo_set.py), [workspace_view.py](../agentflow/workspace_view.py)

## Runs

### `run-start`: Start a run
Start the workflow for a lane on a module, an issue or a task, or see first what it would run.
- **Commands:** `agentflow run`, `agentflow explain`, `agentflow next`
- **Dashboard:** a Backlog card's Start button on the Board
- **See it work:** `bin/agentflow run feature --module <id> --dry-run` prints each phase's steps and the `claude -p` command it would run, and creates no run; `bin/agentflow explain feature --module <id>` lists every step with `✓ run` or `– skip` and the condition behind it; `bin/agentflow next` prints the lane, the stage and the next step for the repository's state.
- **Code:** [pipeline.py](../agentflow/pipeline.py), [flow_control.py](../agentflow/flow_control.py), [conditions.py](../agentflow/conditions.py)

### `run-control`: Pause, resume, retry or cancel a run
Stop a run, continue it, redo a failed step, end it, or open a session in its worktree.
- **Commands:** `agentflow resume`, `agentflow retry`, `agentflow pause`, `agentflow cancel`, `agentflow archive`, `agentflow attach`
- **Dashboard:** the Pause, Resume, Retry failed step and Cancel run buttons on a run's page; the Archive button on a cancelled card on the Board
- **See it work:** `agentflow pause <run>` (needs a run) prints `<run> paused: a live agent finishes its step, then the run stops.`; `agentflow resume <run>` (needs a run) continues it; `agentflow retry <run>` (needs a run) prints `retrying <step> for <run>.`; `agentflow cancel <run>` (needs a run) prints `<run> cancelled`; `agentflow archive <run>` (needs a run) prints `<run> archived; its card moves to Done.` (for `archive`, `<run>` may also be the card's title; with several finished runs of one title it lists them and archives none); `agentflow attach <run>` (needs a run) opens a Claude session in the run's worktree. `resume` and `retry` also take `--accept-commits <HEAD sha>` and `--accept-forbidden <path>`, to go on from commits you made in that worktree (see `human-decisions`): pause a working run, commit, then `agentflow resume <run> --accept-commits <HEAD sha>`.
- **Code:** [run_control.py](../agentflow/run_control.py), [accept_cli.py](../agentflow/accept_cli.py), [archive_lookup.py](../agentflow/archive_lookup.py), [run.js](../agentflow/dashboard_ui/run.js), [board.js](../agentflow/dashboard_ui/board.js)

### `run-watch`: Watch a run
See what each run and each agent session is doing, what it has spent and what it is waiting for.
- **Commands:** `agentflow status`, `agentflow agents`
- **Dashboard:** the Agents tab (`tab:agents`) lists the live sessions; a run's page has the Overview tab (`run-tab:overview`), the Agents tab (`run-tab:agents`) and the Activity tab (`run-tab:activity`)
- **See it work:** `bin/agentflow status` prints one row per run with its lane, phase, step, status and spend; `bin/agentflow agents` prints the running sessions with their role, model, effort, context use and last activity.
- **Code:** [views.py](../agentflow/views.py), [activity.py](../agentflow/activity.py), [sessions.py](../agentflow/sessions.py), [run.js](../agentflow/dashboard_ui/run.js), [agents.js](../agentflow/dashboard_ui/agents.js)

### `run-artifacts`: Read what a run produced
Read a run's spec and plan, the files it changed, and each gate's result and log.
- **Dashboard:** on a run's page, the Spec tab (`run-tab:spec`), the Plan tab (`run-tab:plan`), the Files tab (`run-tab:files`) and the Gates tab (`run-tab:gates`)
- **See it work:** in the dashboard, open a finished run: Spec shows the approved spec, Plan shows each task of the plan with its status, review and cost, Files lists the run's own documents and the branch's changed files with a diff per file, and Gates lists each gate with a `✓`, `✗` or `–` mark (a failed one starts open) and the tail of its log.
- **Code:** [artifacts.py](../agentflow/artifacts.py), [plan_view.py](../agentflow/plan_view.py), [run_files.py](../agentflow/run_files.py), [gates.py](../agentflow/gates.py)

### `human-decisions`: Answer what a run asks
See what is waiting on you, then answer a question, approve a phase or send it back with a note. Where you fixed a stop with your own commit, accept it as yours in the same command.
- **Commands:** `agentflow inbox`, `agentflow answer`, `agentflow approve`, `agentflow reject`
- **Dashboard:** the Inbox icon (`tab:inbox`) with its count badge, where each waiting run has Approve, Answer and Reject actions. It can't accept commits: while a run holds one, those actions answer 409 with the command to run
- **See it work:** `bin/agentflow inbox` prints `Nothing is waiting on you.` when no run needs you, and otherwise each waiting run with its questions or its approval; `agentflow answer <run>` (needs a run) prints `Answers recorded for <run> <step>.` and continues the run; `agentflow approve <run> <target>` (needs a run) prints `approved <target> for <run>.`; `agentflow reject <run> <target> --note <text>` (needs a run) prints `rejected <target> for <run>: refine round N recorded.`; `agentflow approve <run> <target> --accept-commits <HEAD sha>` (needs a run with a commit of yours) lists the commits, then prints `accepted 1 commit(s) at <sha> as <you>'s.` before it approves. `answer` and `reject` take the flag too, `--accept-forbidden <path>` names a forbidden file no stop asked for, and on a terminal, without the flag, the commits are listed and asked for.
- **Code:** [hitl.py](../agentflow/hitl.py), [inbox_view.py](../agentflow/inbox_view.py), [accept.py](../agentflow/accept.py), [accept_rules.py](../agentflow/accept_rules.py), [accept_cli.py](../agentflow/accept_cli.py)

## Board and backlog

### `board`: The board
Open the local dashboard and see every card, from an idea to a merged PR, in its column.
- **Commands:** `agentflow dashboard`
- **Dashboard:** the Board tab (`tab:board`), with the Backlog column, one column per phase and Done
- **See it work:** start the dashboard (it keeps running, so it isn't a command to run unattended); it prints a local URL with a token, and the Board tab shows the backlog items and the runs as cards that move across the phases as a run advances. On battery the dashboard polls its event stream and refreshes the Board half as often (it checks the power source every minute; there is no setting).
- **Code:** [dashboard.py](../agentflow/dashboard.py), [dashboard_power.py](../agentflow/dashboard_power.py), [backlog.py](../agentflow/backlog.py), [backlog_cards.py](../agentflow/backlog_cards.py), [backlog_edits.py](../agentflow/backlog_edits.py), [board.js](../agentflow/dashboard_ui/board.js)

### `dashboard-profile`: Profile the dashboard's CPU
Find what the dashboard spends its CPU on while it idles: one `cProfile` over every server thread, written when it stops.
- **Files:** the `AGENTFLOW_DASHBOARD_PROFILE` environment variable (a file path), and the stats file it names
- **See it work:** `AGENTFLOW_DASHBOARD_PROFILE=dash.prof agentflow dashboard`, then Ctrl-C (it keeps running, so it isn't unattended); `python -m pstats dash.prof` shows the entries, and the file covers the request handlers, the live streams and the background loops.
- **Code:** [dashboard_profile.py](../agentflow/dashboard_profile.py)

### `workflow-view`: See the workflow
See the pack's phases and steps for each lane, and which ones a run has reached.
- **Dashboard:** the Workflow tab (`tab:workflow`)
- **See it work:** in the dashboard, open Workflow: each lane shows its phases in order, each step with its skill, model, gates and the condition that decides whether it runs, and the status of the steps of a selected run (done, running, waiting, failed).
- **Code:** [workflow.js](../agentflow/dashboard_ui/workflow.js)

### `queue`: Work through the backlog
Start the backlog's ready items one after another, up to a number of runs at once.
- **Commands:** `agentflow queue`
- **Files:** `backlog.yml`
- **See it work:** `bin/agentflow backlog list` shows which items are `ready`, the ones `agentflow queue` would start next; `bin/agentflow explain feature --module <id>` shows what each one would run.
- **Code:** [module_queue.py](../agentflow/module_queue.py), [work_source.py](../agentflow/work_source.py)

### `backlog`: Keep the backlog file
List, add, change and import the items of `backlog.yml`, the one file that holds every backlog item and its state.
- **Commands:** `agentflow backlog list`, `agentflow backlog add`, `agentflow backlog set`, `agentflow backlog import`
- **Files:** `backlog.yml`
- **See it work:** `bin/agentflow backlog list` prints `<id>  <state>  <title>` for each item, and `bin/agentflow backlog list --json` prints the same rows with their lane, status and claim. `agentflow backlog import` writes `backlog.yml` from a deprecated `capability_map` or `specs` pack, so this line describes that result: it refuses with `there is nothing to import` in a pack that already uses the file.
- **Code:** [backlog_file.py](../agentflow/backlog_file.py), [backlog_edits.py](../agentflow/backlog_edits.py), [backlog_import.py](../agentflow/backlog_import.py)

### `backlog-marks`: Mark and release backlog cards
Mark an item finished by hand, take the mark off, or free a claim that a dead run left behind.
- **Commands:** `agentflow backlog done`, `agentflow backlog undone`, `agentflow backlog release`
- **Files:** `backlog.yml`
- **See it work:** `bin/agentflow backlog list --json` shows the effect of each mark: a done item reads `"status": "done"` with `"detail": "backlog says done"`, and an item someone holds shows its holder under `claim`.
- **Code:** [finished.py](../agentflow/finished.py), [backlog_edits.py](../agentflow/backlog_edits.py), [claims.py](../agentflow/claims.py)

### `pr-sync`: Keep ready PRs mergeable
Merge the target branch into a finished run's ready PR when GitHub reports a conflict, and push the result.
It skips the PRs of `vuln` runs, whose fix it can't check, so a person resolves their conflicts.
What an agent changes is reviewed before the push (`late-review`), and a finding left open stops for a person.
- **Commands:** `agentflow sync-prs`
- **GitHub:** a sync commit on the branch of a ready PR that had a conflict, and a comment listing the late-review findings you approved pushing
- **See it work:** `bin/agentflow sync-prs --dry-run` prints one line per ready PR with the verdict it would reach and why, or `ci.keep_mergeable lists no lane: nothing to keep mergeable` when the pack lists none, and it writes nothing.
- **Code:** [pr_sync.py](../agentflow/pr_sync.py), [pr_sync_run.py](../agentflow/pr_sync_run.py)

### `issue-cards`: Start from an issue and keep it in step
A run started from an issue marks that issue in progress, links its PR into the issue, and releases the issue when the run ends; labelled open issues can become Backlog cards.
- **GitHub:** the in-progress label (`issues.in_progress_label`, `agentflow:in-progress` by default) and a comment on the issue, the PR in the issue's Development section, and the label removed when the run ends
- **Azure Boards:** a Boards repository syncs the current iteration's work items by default (`azure_boards.sync_tag: "*"`, `iteration: "@CurrentIteration"`). The Board says "sync is off" when `sync_tag` is `""`, and says so when the iteration holds no work items.
- **See it work:** `bin/agentflow config show --effective issues` prints the labels and the lane mapping the pack uses, and the run's events hold `issue_status_failed` for a tracker call that failed, which never stops a run (`issue_status.py` records it and goes on).
- **Code:** [issue_status.py](../agentflow/issue_status.py), [intake.py](../agentflow/intake.py), [backlog.py](../agentflow/backlog.py), [synced_issues.py](../agentflow/synced_issues.py)

## Shipping

### `ship-pr`: Open a PR with the evidence in it
`finish` pushes the branch and opens a draft PR whose body is written by the runner from the run's own record, so a reviewer reads what ran instead of what an agent said.
- **GitHub:** the draft PR, with the sections Gates, Verification, Skipped steps, Refine rounds, CI and Findings left open when the run has something to say under them
- **See it work:** open the PR of any finished run: the Gates section lists each gate's result and the Verification section lists what the verify step proved, both written by the runner (`feature_lane.py` assembles them; `verification.py` renders the evidence).
- **Code:** [feature_lane.py](../agentflow/feature_lane.py), [verification.py](../agentflow/verification.py)

### `verify-proof`: Check verify's evidence against what ran
Before the verify step finishes, the runner checks its account against the gate results and the step's own commands. A claim nothing backs earns one reminder turn, the PR marks it, and the `proven` obligation reports it at `finish`.
- **GitHub:** the Verification section's `(unproven: …)` and `(unchecked: …)` marks and the line naming the criteria and features still unaccounted for
- **Files:** `.agentflow/config.yaml` (`verify.feature_map`)
- **See it work:** the `verify_proof` event in `agentflow status <run>` and the `proven` line of the PR's Conformance section (both need a run); `bin/agentflow config show --effective verify` shows `feature_map`.
- **Code:** [feature_map.py](../agentflow/feature_map.py), [verification.py](../agentflow/verification.py), [conformance.py](../agentflow/conformance.py), [verify_proof.py](../agentflow/verify_proof.py), [proof_lane.py](../agentflow/proof_lane.py)

### `ci-watch`: Wait for CI and fix it
After the PR is open the `ci` step polls the PR's checks, gives failures to a fix session, and marks the PR ready when the checks pass. Every poll, and once more before "ready", it asks git and the host whether the PR conflicts with its target: a conflict is synced at once, or left, and then the PR is marked ready with a flag, a notification and the reason. A fix or an agent-edited merge gets a late review before it is pushed (`late-review`).
- **GitHub:** the checks on the PR, a fix commit per CI round, a sync commit for a conflict, and the PR marked ready for review. In `finish`'s sync a conflict in a security-overlay path goes to the `sync` session and is recorded (`security_path_resolved_by_agent`, a line in the merge message), and a `human_paths` or forbidden-path conflict stays a human's, even when the phase resolves its own stops.
- **See it work:** `bin/agentflow config show --effective ci` prints the polling, timeout and round limits the step uses, and the PR's CI section lists one `round N` line per fix round.
- **Early fix:** a fix can start when one check has failed while others still run; one push counts as one round, with at most three fix sessions in a round. A failed check whose log can't be read at two polls in a row is recorded as `ci_early_blocked`.
- **Code:** [ci_lane.py](../agentflow/ci_lane.py), [ci_early.py](../agentflow/ci_early.py), [ci_early_lane.py](../agentflow/ci_early_lane.py), [ci_log.py](../agentflow/ci_log.py), [ci_evidence.py](../agentflow/ci_evidence.py), [ci_conflict.py](../agentflow/ci_conflict.py), [ci_conflict_lane.py](../agentflow/ci_conflict_lane.py), [merge_preview.py](../agentflow/merge_preview.py)

### `auto-merge`: Merge a ready PR by itself
For the lanes `ci.auto_merge` lists, the `ci` step merges the PR when every check passed and every obligation holds, pinned to the pushed commit; a refusal stops the run as `merge_failed`. A listed lane merges only after 20 settled merged PRs at a revert rate of at most `ci.max_revert_rate`, and never when the PR changes a CI path or a `ci.auto_merge_exclude` glob. A PR whose late review (`late-review`) left findings filed, carried or approved by a person is left to a person.
- **GitHub:** the merge of the PR, never with `--admin` or `--auto`
- **See it work:** `bin/agentflow config show --effective ci.auto_merge` prints the lanes allowed to merge (this repository's pack lists none), `bin/agentflow scorecard` prints the "Revert rate" section, and a run that did not merge records an `auto_merge_skipped` event with its reason (`excluded_path` or `revert_rate` for the two doors).
- **Code:** [auto_merge.py](../agentflow/auto_merge.py), [ci_lane.py](../agentflow/ci_lane.py), [reverts.py](../agentflow/reverts.py), [reverts_run.py](../agentflow/reverts_run.py)

### `worktree-cleanup`: Remove a merged run's worktree
Once a done run's PR has merged, the runner removes the run's git worktree, keeping the branch, the state and the events.
- **Files:** the run's worktree under the state directory, gone after the merge
- **See it work:** `bin/agentflow config show --effective project.cleanup_worktree_on_merge` prints the switch (on by default). A removed tree ends in a `worktree_removed` event, a kept one in `worktree_kept` with its reason, and `attach` on a removed tree refuses and says the worktree was removed after its pull request merged (`run_control.py`).
- **Code:** [worktree_cleanup.py](../agentflow/worktree_cleanup.py), [worktree_cleanup_run.py](../agentflow/worktree_cleanup_run.py)

### `finding-issues`: File the findings a run leaves open
With `autonomy.residual_findings: issue`, each medium or high review finding the run did not settle becomes one issue or work item once the PR is open, linked from the PR description. That includes what a late review (`late-review`) leaves open in `finish` or `ci`.
- **GitHub:** one issue per finding with the label `agentflow:review-finding`, and a link to it on the PR's Findings left open line
- **Azure Boards:** one work item per finding, of the type `azure_boards.finding_type` (default `Task`), tagged `agentflow:review-finding` and `severity:<level>`, with the PR as a hyperlink and a link to the run's work item (its parent, or "Related" for an epic); the PR's Findings left open line shows it as `AB#N`
- **See it work:** `bin/agentflow config show --effective autonomy.residual_findings` prints the setting, and a finding that could not be filed stops the run as `finding_untracked`. With a Boards tracker, `bin/agentflow doctor` has an `ado finding type` row that warns when the project lacks `azure_boards.finding_type`.
- **Code:** [finding_issues.py](../agentflow/finding_issues.py), [finding_issue_lane.py](../agentflow/finding_issue_lane.py), [tracker_azure.py](../agentflow/tracker_azure.py)

### `host-badges`: See which hosts a repository uses
Each repository shows its forge and tracker (`GitHub`, `GitHub Enterprise`, `Azure Repos`, `Azure Boards`), so a workspace that mixes hosts is easy to read.
- **CLI:** `--all` on `status`, `inbox`, `agents`, `next` and `doctor` prints a `host: <forge> · <tracker>` line under each repository's header, with its parked reason when it is parked
- **Dashboard:** badges in the repository picker, the Board header and the run page's header; a Boards work item card's `AB#N` links to the work item
- **See it work:** `bin/agentflow status --all` prints the `host:` line under each `== name ==` header; in the dashboard, the picker row of an Azure Repos repository shows `Azure Repos` `Azure Boards`.
- **Code:** [repos.js](../agentflow/dashboard_ui/repos.js), [board.js](../agentflow/dashboard_ui/board.js), [run.js](../agentflow/dashboard_ui/run.js), [dashboard.py](../agentflow/dashboard.py), [repo_context.py](../agentflow/repo_context.py)

## Review and autonomy

### `doubt-review`: Review a spec or plan before a human does
Before a human approves a spec or a plan, a fresh review session reads it, and its critical, high and medium findings open a reconcile round in which a session may change only that document.
- **GitHub:** the PR's Refine rounds section, with a line `Doubt review: N reconcile round(s)` for the phase
- **Files:** the spec or plan the round changed, committed by the runner
- **See it work:** the approval page of a spec or plan lists each finding as `R<round>-F<n>` with its disposition, and the finished run's PR shows the reconcile rounds (`doubt.py` numbers and checks them).
- **Code:** [doubt.py](../agentflow/doubt.py)

### `late-review`: Review what an agent changes in ship
A conflict resolution or CI fix that an agent writes after the branch review is reviewed before it is pushed, with fix rounds and then an issue, a carried finding or a stop for a person.
- **GitHub:** the fix commits of a late round, and the findings still open listed in the PR (`sync-prs` posts them as a PR comment)
- **See it work:** `bin/agentflow explain feature` lists `late review` under the `finish` and `ci` steps of a pack on the default phases (this repository's pack has its own `phases:`, so it shows none until the two `review:` entries are added), and a run where an agent changed code records a `late_reviewed` event with its outcome.
- **Code:** [late_review.py](../agentflow/late_review.py), [late_review_lane.py](../agentflow/late_review_lane.py), [late_change.py](../agentflow/late_change.py)

### `cross-model-review`: Review on a different agent than build
A read-only review step can set `agent: codex` in the pack, so a second model reviews what the first built; the runner holds Codex read-only, prices its sessions from `agents.codex.prices`, and falls back to the phase's agent (and says so) when Codex is disabled, missing, fails or times out.
- **GitHub:** the PR's Review section, one line per step that sets `agent:`: `cross-model`, or `single-model` with the reason
- **Dashboard:** the review approval page shows the same line above its findings
- **See it work:** `bin/agentflow explain feature` prints the agent of a step that sets `agent:`, and a finished run's events hold `review_agent_fallback` when a review ran on the phase's agent instead (`cross_review.py` renders the lines, `cross_review_lane.py` falls back).
- **Code:** [cross_review.py](../agentflow/cross_review.py), [cross_review_lane.py](../agentflow/cross_review_lane.py), [step_agent.py](../agentflow/step_agent.py)

### `autonomy`: Let the runner settle what it can
After `plan`, the runner answers questions with the recommended option, runs resolver sessions for stops it can fix, and refines blocking findings, leaving boundary questions to a human.
- **GitHub:** the PR's Decisions the runner took, Stops the runner settled and Refine rounds sections
- **See it work:** `bin/agentflow config show --effective autonomy` prints the answer, resolver and finding-round settings, and the PR sections above name each decision with the session that took it.
- **Code:** [autonomy.py](../agentflow/autonomy.py)

### `precedents`: Reuse an earlier human answer
With `autonomy.precedent` set to `observe` or `auto`, the runner looks for an earlier human answer to a question like this one, records whether a person agrees, and in `auto` applies it.
- **Dashboard:** the Inbox shows the precedent found beside each question
- **GitHub:** the PR's Precedents applied section lists each one used
- **See it work:** the run's events hold `precedent_found` for each match and `precedent_applied` when `auto` used one, and a question that has an accepted precedent carries its lines in the inbox file and the Inbox view (`hitl.py` writes them, `inbox_view.py` serves them).
- **Code:** [precedent.py](../agentflow/precedent.py), [precedent_lane.py](../agentflow/precedent_lane.py)

### `notifications`: Be told when a run needs you
When a run stops for a person, the runner rings the terminal bell, shows a macOS notification or posts to a webhook, as the user's `hitl.notify` list says; a failed channel is recorded and never stops the run.
- **Files:** the user config's `hitl.notify` list, with `terminal_bell`, `macos` and `webhook` entries
- **See it work:** a run that needs an answer shows the title `agentflow: <run> needs you` on each enabled channel, and a channel that failed leaves a `notify_failed` event (`hitl.py` sends both).
- **Code:** [hitl.py](../agentflow/hitl.py)

## Gates and machines

### `gates`: Run and read the gates
A gate runs at the full, affected or skipped tier with a live log, a timeout and a JUnit report, and the failed tests it names run first in the next fix round. At the affected tier a gate with `inputs` and no `affected` command is skipped when no changed file matches them (never a setup gate), and a gate that runs also runs the gates it `needs`.
- **Files:** each gate's `<gate>.log`, filling as the command prints, and its result in the run's state
- **See it work:** `bin/agentflow status` shows the gate a run is running now as its running-gate line, the dashboard's run page shows each gate's mark and log tail, and a second full-tier timeout stops the run as `gate_timeout` with no fix attempt spent.
- **Code:** [gates.py](../agentflow/gates.py), [gate_select.py](../agentflow/gate_select.py), [gate_config.py](../agentflow/gate_config.py), [gate_report.py](../agentflow/gate_report.py), [gate_registry.py](../agentflow/gate_registry.py)

### `machine-sharing`: Share one machine between runs
A run waits for a free slot when `workspace.max_active_runs` runs are already live, takes its own `{slot}` number for ports and names, and is held when Claude's usage windows run low.
- **Files:** the user config's `workspace.max_active_runs`, and the machine-wide usage window file in the state directory
- **See it work:** `bin/agentflow status` shows a waiting run as `held (<reason>)` or `held until HH:MM (<reason>)`, and `bin/agentflow config show --effective slots` prints `slots.count`, which is 1 (off) by default.
- **Code:** [governor.py](../agentflow/governor.py), [run_cap.py](../agentflow/run_cap.py), [slots.py](../agentflow/slots.py)

### `keep-awake`: Keep the machine awake while a run works, and let a laptop sleep on battery
The runner holds a sleep inhibitor while it works. On battery it lets go unless `power.keep_awake_on_battery` is on, and then at or below `power.battery_floor_pct`; it checks every 60 s.
- **Files:** the user config's `power.keep_awake_on_battery` and `power.battery_floor_pct`
- **See it work:** `bin/agentflow doctor`'s `keep awake` row (for example `caffeinate; on battery: off (the machine may sleep on battery); now: AC power`), and the runner's stderr `keep-awake released:` line on unplugging.
- **Code:** [keepawake.py](../agentflow/keepawake.py), [power_rules.py](../agentflow/power_rules.py), [power_status.py](../agentflow/power_status.py), [power_settings.py](../agentflow/power_settings.py)

### `claims`: Stop two runners taking one card
A run claims its backlog card with a ref on `origin`, so a second start on the same card is refused before any run exists, and a lost claim stops the run as `claim_lost`.
- **GitHub:** the claim ref `refs/agentflow/claims/<id>` on `origin`, holding one `claim.json` per card
- **See it work:** `bin/agentflow backlog list --json` shows a held card's `claim`, and `bin/agentflow doctor` has a claims row that counts the claims on `origin`.
- **Code:** [claims.py](../agentflow/claims.py), [claim_sync.py](../agentflow/claim_sync.py), [claim_cards.py](../agentflow/claim_cards.py)

## Hosts and lanes

### `azure-repos`: Run on Azure Repos
With Azure DevOps switched on and a connection for the repository, runs open their PR on Azure Repos, link work items as `AB#N`, watch the build policies and complete the PR, all without `gh`.
- **Files:** the user config's `azure_devops` switch and connections (a connection's `token` is `keychain`, `file`, `env:NAME` or `az_cli`, a Microsoft Entra token from the Azure CLI sign-in for organizations that restrict PATs), and `git_auth: pat` for HTTPS pushes
- **Dashboard:** Your settings → Integrations: the Azure DevOps toggle, and one line per saved connection with Check again, Replace token and Remove, and **+ Connect another host**; **Repositories that need a connection**, which lists an organization that is off or has no connection, with a **Connect** button; the **Connect** form (also opened by the parked Board's **Connect** link and the picker's "needs …" text), which checks a pasted token (then stores it), a named variable or the Azure CLI sign-in on one or several organizations, adds the connections and turns the switch on, and saves nothing when a check fails; the `Azure DevOps` host badge
- **GitHub:** none: the PR, its thread and its builds live on Azure Repos, and the description is cut to 4000 UTF-16 code units at a whole `## ` section with a pointer to the full text
- **See it work:** `bin/agentflow doctor` has an integrations row that names the repository's forge and tracker, and an `ado merge method` row when Azure is on, and, for a connection with `token: az_cli`, an `ado az` row (the Azure CLI is installed and signed in); a PR description over the limit ends with `Full description in the first comment.` (`pr_fit.py`), the comment that holds it whole.
- **Code:** [forge_azure.py](../agentflow/forge_azure.py), [pr_fit.py](../agentflow/pr_fit.py), [git_auth.py](../agentflow/git_auth.py), [ado_auth.py](../agentflow/ado_auth.py), [doctor_azure.py](../agentflow/doctor_azure.py), [host_setup.py](../agentflow/host_setup.py), [host_connect.py](../agentflow/host_connect.py), [connect_azure.py](../agentflow/connect_azure.py), [connect.js](../agentflow/dashboard_ui/connect.js), [connect_form.js](../agentflow/dashboard_ui/connect_form.js)

### `github-https`: Reach a private GitHub repository over HTTPS
With a `github.com` HTTPS `origin`, the runner's own git calls to `origin` (`push`, `fetch`, `ls-remote`, the branch claims) carry a token from the user config's `github.token` (`keychain`, `file`, `gh`, `none` or `env:NAME`; unset tries `gh auth token` quietly) as a scoped `GIT_CONFIG_*` header for that one subprocess, instead of stopping with `could not read Username`.
- **Files:** the user config's `github.token` (a pack that sets it is a `validate` error)
- **GitHub:** the token reaches only `https://github.com/`; it is never in argv, `.git/config` or the environment of an agent or a gate, and git's output is redacted before it reaches an event or a log; a rejected token is named in the error line
- **See it work:** `bin/agentflow doctor` has a `github git auth` row (only for a GitHub HTTPS `origin`) that runs the runner's own `git ls-remote origin HEAD` and prints `git reads origin (token from <source>)`; a run's `run_started` event carries `github_git_auth`, the source's name.
- **Code:** [github_auth.py](../agentflow/github_auth.py), [git_auth.py](../agentflow/git_auth.py)

### `github-enterprise`: Run on GitHub Enterprise
With GitHub Enterprise switched on and a connection for the repository's host and owner, runs on a GitHub Enterprise Server or `*.ghe.com` `origin` open, fix, mark ready and merge their PR and work with its issues through `gh`, with the connection's token only in each call's own environment.
- **Files:** the user config's `github_enterprise` switch and connections (a connection's `token` is `keychain`, `file` or `env:NAME`, and its `git_auth` is `token` or `credential_manager`); a pack that sets either key is a `validate` error
- **Dashboard:** Your settings → Integrations: the GitHub Enterprise toggle, and one line per saved connection with Check again, Replace token and Remove, and **+ Connect another host**; **Repositories that need a connection**, which also lists an `origin` host agentflow doesn't know, with a **Connect** button for one that looks like GitHub Enterprise or that it doesn't know; the **Connect** form (also opened by the parked Board's **Connect** link and the picker's "needs …" text), which checks a pasted token (then stores it) or a named variable, adds the connections and turns the switch on, and saves nothing when a check fails; the `GitHub Enterprise` host badge
- **GitHub:** the PR, its checks, issues, labels and claims live on the Enterprise host; the token reaches only `https://<hostname>/` and is never in argv, `.git/config`, an event, a log or an agent's or gate's environment
- **See it work:** `bin/agentflow doctor` in a repository with a GitHub Enterprise `origin` prints the `ghe connection`, `ghe token`, `ghe token valid`, `ghe organization`, `ghe scopes`, `ghe version` and `ghe git auth` rows (playbook §20); a run's `run_started` event carries `ghe_host` and `ghe_git_auth`, the token source's name.
- **Code:** [ghe_auth.py](../agentflow/ghe_auth.py), [forge_github.py](../agentflow/forge_github.py), [tracker_github.py](../agentflow/tracker_github.py), [git_auth.py](../agentflow/git_auth.py), [doctor_ghe.py](../agentflow/doctor_ghe.py), [ghe_status.py](../agentflow/ghe_status.py), [host_setup.py](../agentflow/host_setup.py), [host_connect.py](../agentflow/host_connect.py), [ghe_checks.py](../agentflow/ghe_checks.py), [connect.js](../agentflow/dashboard_ui/connect.js), [connect_form.js](../agentflow/dashboard_ui/connect_form.js)

### `gitlab`: Run on a GitLab repository
With GitLab switched on and a connection for the repository's host and group, a run goes from `define` to a merge request that is ready for review: the runner pushes with the connection's token, opens a draft, writes its description, watches the merge request's pipeline, fixes failed jobs and marks it ready once CI passed on the pushed commit. A manual job stops the run (`ci_manual_job`) for a person, who starts it in GitLab; the runner never starts one. A lane `ci.auto_merge` lists merges its own merge request, pinned to the pushed commit, when the project's merge settings fit `ci.merge_method`; any other lane leaves it to a person. `agentflow sync-prs` keeps ready merge requests mergeable, the worktree cleanup removes a merged run's tree, and the merged conditions read GitLab. GitLab issues work too: open issues become Backlog cards with their blockers, `run --issue N` starts a run, the run labels, comments on, links and releases its issue, and `autonomy.residual_findings: issue` files leftover findings as GitLab issues. A confidential issue is no card and never starts or publishes a run. With claims on, the pack needs `backlog.claim_ref: branch` and a `backlog.yml`. With `verify.evidence: ci` the named jobs are the verify evidence. `doctor` checks the connection, its token, the project, git's own login, the merge settings and the CI file setting. To set the repository up, connect first, then `agentflow init` reads gates from `.gitlab-ci.yml` and writes the claim and lane settings GitLab needs, and `doctor` compares the gates with the GitLab jobs.
- **Files:** the user config's `gitlab` (gitlab.com) and `gitlab_enterprise` (self-managed) switches and connections; a connection's `path` is a group or project path, its `token` is `keychain`, `file` or `env:NAME`, and its `git_auth` is `token` or `credential_manager`. A pack that sets either key is a `validate` error. Both are on the Settings page, and a token can also be stored by hand (playbook §21, "Storing a GitLab token by hand").
- **Dashboard:** Your settings → Integrations → **Connect**: paste a repository address and a token, choose the path the token covers, and the token, its scope, the project and git's login are checked before the connection is saved and the switch turned on. Each saved connection's line has Check again, Replace token and Remove.
- **GitHub:** none: nothing about a GitLab repository runs `gh`
- **See it work:** `bin/agentflow doctor` in a repository with a GitLab `origin` prints the `gitlab connection`, `gitlab token`, `gitlab token valid`, `gitlab scopes`, `gitlab project` and `gitlab version` rows, a seventh, `gitlab git auth`, which runs `git ls-remote origin HEAD` with the header the runner would send, and an eighth, `gitlab ci config`, which warns when the project's CI file is outside `verify.ci_paths`; when `ci.auto_merge` lists a lane, a ninth, `gitlab merge settings`, warns (before the CI file row) when the project's merge settings don't fit `ci.merge_method`; with the switch off it prints one failing `gitlab connection` row that says the repository uses GitLab (off) and points at Your settings → Integrations.
- **Code:** [integrations_gitlab.py](../agentflow/integrations_gitlab.py), [gitlab_auth.py](../agentflow/gitlab_auth.py), [gitlab_http.py](../agentflow/gitlab_http.py), [forge_gitlab.py](../agentflow/forge_gitlab.py), [gitlab_merge.py](../agentflow/gitlab_merge.py), [gitlab_checks.py](../agentflow/gitlab_checks.py), [gitlab_pipelines.py](../agentflow/gitlab_pipelines.py), [gitlab_text.py](../agentflow/gitlab_text.py), [tracker_gitlab.py](../agentflow/tracker_gitlab.py), [gitlab_issues.py](../agentflow/gitlab_issues.py), [gitlab_repo.py](../agentflow/gitlab_repo.py), [issue_cards.py](../agentflow/issue_cards.py), [issue_link_lane.py](../agentflow/issue_link_lane.py), [ci_gitlab_lane.py](../agentflow/ci_gitlab_lane.py), [pr_ci_lines.py](../agentflow/pr_ci_lines.py), [git_auth.py](../agentflow/git_auth.py), [doctor_gitlab.py](../agentflow/doctor_gitlab.py), [config_validate_gitlab.py](../agentflow/config_validate_gitlab.py), [connect_gitlab.py](../agentflow/connect_gitlab.py), [gitlab_view.py](../agentflow/gitlab_view.py), [gitlab_status.py](../agentflow/gitlab_status.py), [connect_gitlab.js](../agentflow/dashboard_ui/connect_gitlab.js), [detect_gitlab.py](../agentflow/detect_gitlab.py)

### `vuln-lane`: Fix a vulnerable dependency
The `vuln` lane takes a Dependabot alert or an advisory, proves the dependency is affected with a probe, fixes it, and puts a Security advisory section in the PR.
With `bin/agentflow run vuln --all-alerts` one run takes every open alert that has a patched version into one PR: the probe proves each package, the triage approval can skip one, and the PR lists every alert left open.
A major bump is never auto-merged. With `vuln.major_path: full` it takes the plan, per-task build and branch review path; with the default, a major that the alert shows as low-risk takes the lane's short path (`vuln_bump.py`).
Next to a `pnpm-workspace.yaml`, a non-empty `resolutions` must hold every override of that file with the same value, and a target's override is the exact target version (without `resolutions`, that holds for one the fix adds or changes); the fix may not add, remove or change another package's override (a folder with a major target leaves that to the reviewer), or remove the file or its overrides. The lane also runs the frozen installs (`gate_sets.lockfiles`) for the folders whose files changed.
A patch bump of a transitive npm package must carry its exact version in the root `package.json` `resolutions`: the runner checks the pin (`vuln.transitive_pin`), and the PR's `Pin:` line shows the result.
When several locked major lines of such a package are vulnerable, the run consolidates them on one version with one pin, and the runner requires it. A consolidation is a major bump, so it takes the full path or, when `vuln.major_path` lets it, the short one.
- **GitHub:** the Dependabot alert or advisory the run started from, and the PR's Security advisory section
- **Dashboard:** with `vuln.sync` on, the open alerts appear on the Backlog as one card whose Start runs `--all-alerts` (`vuln.batch`, on by default), or with `vuln.batch: false` as one card per package and manifest
- **GitHub Enterprise:** the same lane, alert cards and dependency review, with every call made on the connection's host with its token; `bin/agentflow doctor` there prints the `dependabot alerts` and `dependency review` rows. Azure Repos has no vuln lane.
- **Setup:** `bin/agentflow init` writes `vuln.probe` and `vuln.source: dependabot` when CI runs an audit scanner (and, on GitHub Enterprise with readable alerts, `vuln.sync: true`); without a scanner it prints the settings to add
- **See it work:** `bin/agentflow config show --effective vuln` prints the lane's source, probe and review settings, and a finished run's PR shows the Security advisory section with the probe's verdict (`vuln_pr.py` writes it).
- **Code:** [vuln.py](../agentflow/vuln.py), [vuln_setup.py](../agentflow/vuln_setup.py), [transitive_pin.py](../agentflow/transitive_pin.py), [pin_lane.py](../agentflow/pin_lane.py), [pin_folders.py](../agentflow/pin_folders.py), [workspace_pins.py](../agentflow/workspace_pins.py), [vuln_bump.py](../agentflow/vuln_bump.py), [step_gates_lane.py](../agentflow/step_gates_lane.py), [vuln_batch.py](../agentflow/vuln_batch.py), [vuln_start.py](../agentflow/vuln_start.py), [vuln_holds.py](../agentflow/vuln_holds.py), [vuln_pr.py](../agentflow/vuln_pr.py), [alert_cards.py](../agentflow/alert_cards.py)

## Learning

### `metrics`: See what runs cost and where time goes
Read each run's wall time split into agent, gates, human and CI time, its cost, and how the finished runs compare with a frozen baseline.
- **Commands:** `agentflow metrics`, `agentflow scorecard`
- **Dashboard:** the Metrics tab (`tab:metrics`)
- **See it work:** `bin/agentflow metrics` prints, for each run, its wall time by phase, its cost and its rework; `bin/agentflow scorecard` tells you to freeze a baseline first when there is none, and otherwise compares the finished runs' signals with it.
- **Code:** [metrics.py](../agentflow/metrics.py), [scorecard.py](../agentflow/scorecard.py), [metrics.js](../agentflow/dashboard_ui/metrics.js)

### `lessons`: Learn from finished runs
Keep the lessons that runs carry into their prompts, see whether each one moved its target, and draft new ones from the finished runs.
- **Commands:** `agentflow lessons`, `agentflow retro`
- **Dashboard:** the Lessons tab (`tab:lessons`)
- **Files:** `.agentflow/lessons.md`
- **GitHub:** a draft PR that changes only `.agentflow/lessons.md`, opened by a retro
- **See it work:** `bin/agentflow lessons` prints one row per lesson with its target signal before and after the runs that carried it, and a verdict; `bin/agentflow retro --dry-run` prints the digest of the runs since the last retro and the prompt the session would get, and starts no session.
- **Code:** [lessons.py](../agentflow/lessons.py), [retro.py](../agentflow/retro.py), [lessons.js](../agentflow/dashboard_ui/lessons.js)

## Knowledge graph

### `graph-index`: Index the repository
Build the knowledge graph of the base branch, and see what it holds and how fresh it is.
- **Commands:** `agentflow graph build`, `agentflow graph status`
- **Files:** `.agentflow/config.yaml` (`graph.enabled`)
- **See it work:** `bin/agentflow graph status` prints the indexed commit and its age, the counts of files, nodes, edges and routes, the languages read and what was left out; `bin/agentflow graph build` indexes the base branch's commit, writes the index under the state dir and prints how many files it parsed and how many came from the cache (it refuses inside a run).
- **Code:** [graph_build.py](../agentflow/graph_build.py), [graph_report.py](../agentflow/graph_report.py)

### `graph-lookup`: Look things up in the index
Search the index, open a node with its neighbours, ask why a file exists, or read the repository on one page.
- **Commands:** `agentflow graph query`, `agentflow graph show`, `agentflow graph why`, `agentflow graph card`
- **See it work:** `bin/agentflow graph query "feature map"` prints matching nodes with their kind and `path:line`; `bin/agentflow graph show agentflow/hitl.py` prints the file with the files that import it; `bin/agentflow graph why agentflow/hitl.py` lists the runs and backlog items that touched it; `bin/agentflow graph card` prints the entry points, entities and packages on one page.
- **Code:** [graph_report.py](../agentflow/graph_report.py), [graph_card.py](../agentflow/graph_card.py)

### `graph-impact`: See who uses a change
List the files that use the paths a change touches, here and in the workspace's other repositories.
- **Commands:** `agentflow graph impact`
- **See it work:** `bin/agentflow graph impact --path agentflow/hitl.py` prints `Impact of 1 changed path` and, under `Used here:`, each file that imports or references `agentflow/hitl.py`.
- **Code:** [graph_impact.py](../agentflow/graph_impact.py)

### `graph-flow`: Follow a flow through the code
Follow what a route's handler calls, stores and renders, or what reaches a symbol, as an outline.
- **Commands:** `agentflow graph flow`
- **See it work:** `bin/agentflow graph flow agentflow/flow.py --depth 1` prints `flow out from file agentflow/flow.py` and the tree of what the file contains and calls, each line with its `path:line` and `(exact)` or `(heuristic)`.
- **Code:** [graph_walk.py](../agentflow/graph_walk.py)

### `graph-map`: Draw the index
Draw the repositories, modules, domain, a flow or a run's trace, as Mermaid text on the command line or as the map in the dashboard.
- **Commands:** `agentflow graph diagram repos`, `agentflow graph diagram module`, `agentflow graph diagram domain`, `agentflow graph diagram flow`, `agentflow graph diagram trace`
- **Dashboard:** the Graph tab (`tab:graph`), which shows when `graph.enabled` is on; a run's page has the Trace tab (`run-tab:trace`)
- **See it work:** `bin/agentflow graph diagram module` prints Mermaid text that starts with `%% agentflow graph diagram module` and `%% indexed: ...` and then `flowchart LR`; in the dashboard, open the Graph tab and pick a view, or open a run's Trace tab.
- **Code:** [graph_diagram.py](../agentflow/graph_diagram.py), [graph_view.py](../agentflow/graph_view.py), [graph_map.js](../agentflow/dashboard_ui/graph_map.js)

### `graph-links`: Link repositories
See which cross-repository links the index proposes, and confirm the ones that are right.
- **Commands:** `agentflow graph links propose`, `agentflow graph links confirm`
- **Files:** the user config's `workspace.calls` lines
- **See it work:** `bin/agentflow graph links propose` prints each proposed `<consumer> -> <provider>` line with its evidence and a six-digit id, or `no proposals (the workspace graph is off)` when `workspace.graph` is off; `agentflow graph links confirm <id>` writes the picked lines into the user file, so this line describes that result.
- **Code:** [graph_topology.py](../agentflow/graph_topology.py)

### `graph-ask`: Ask the index a question
Ask a question about the repository and get an answer in which every claim cites the index.
- **Commands:** `agentflow ask`
- **See it work:** `agentflow ask "<question>"` (calls a model) prints the claims whose citations all resolve, each with its `path:line` lines, and ends with `cost: $... · ... tokens · N turns`; a claim with a citation the index can't confirm is dropped and counted.
- **Code:** [ask.py](../agentflow/ask.py), [ask_run.py](../agentflow/ask_run.py)

### `graph-mcp`: Serve the index to other agents
Give an MCP client (an editor or another agent) the index's read-only tools.
- **Commands:** `agentflow graph mcp`
- **See it work:** `bin/agentflow graph status` prints the same counts that the `graph_status` tool returns. The server itself keeps running, so this line describes it: an MCP client that starts it lists eight tools (`graph_status`, `graph_query`, `graph_show`, `graph_why`, `graph_impact`, `graph_diagram`, `graph_flow` and `graph_card`), each marked read-only.
- **Code:** [graph_mcp.py](../agentflow/graph_mcp.py)
