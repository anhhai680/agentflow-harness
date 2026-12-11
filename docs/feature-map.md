# Feature map

This file lists what an operator can do with agentflow, one entry per feature, including features this repository's own pack doesn't use. A feature's id never changes once it is on `main`, so other documents and the knowledge graph can point at it. `agentflow/tests/test_feature_map.py` checks the file: every command of `flow.py` and every dashboard tab has exactly one owner, every agentflow command the map names exists, and every Code link points to a file in the repository. A **See it work:** command is safe to run unattended: it makes no git or GitHub write, creates no run and calls no model. A command that isn't is followed by `(needs a run)` or `(calls a model)`, or the line describes the dashboard view, the event in `agentflow status <run>` or the GitHub result instead.

## Setup and config

### `setup`: Set up a repository
Get a repository ready for agentflow, or find out what is missing before a run fails on it.
- **Commands:** `agentflow init`, `agentflow doctor`
- **Files:** `.agentflow/config.yaml`, `backlog.yml`
- **See it work:** `bin/agentflow doctor` prints one `ok`, `warn` or `fail` row per check: the agent CLIs and their logins, `gh`, `origin`, the claims on `origin`, the state dir and each gate's programs. `agentflow init` itself writes a sparse `.agentflow/config.yaml` that names the starter and marks its gates unconfirmed, so this line describes that result instead of running it.
- **Code:** [init.py](../agentflow/init.py), [detect.py](../agentflow/detect.py), [doctor.py](../agentflow/doctor.py)

### `pack-check`: Check the pack
Check a pack after every edit, and see which layer each setting comes from.
- **Commands:** `agentflow validate`, `agentflow config show`
- **Files:** `.agentflow/config.yaml`, the user config
- **See it work:** `bin/agentflow validate` prints `ok: config.yaml is valid (0 warnings)`, or one line per problem; `bin/agentflow config show --effective ci` prints each `ci.*` value with the layer it came from, such as `ci.timeout_min: 120  [project]`.
- **Code:** [config.py](../agentflow/config.py), [layers.py](../agentflow/layers.py), [pack_fix.py](../agentflow/pack_fix.py)

### `settings`: Edit settings in the browser
Change the pack's settings and your own from a form, with the comments in `config.yaml` kept.
- **Dashboard:** the Settings icon (`tab:settings`) opens the Settings page, with a repository section and a Your settings section
- **Files:** `.agentflow/config.yaml`, the user config
- **See it work:** in the dashboard, open Settings, change a field and save: the page writes the same key into `.agentflow/config.yaml` and leaves its comments alone, while a Your settings field goes to the user file. A key the page may not change shows as protected instead of as a field.
- **Code:** [config_edit.py](../agentflow/config_edit.py), [settings_page.js](../agentflow/dashboard_ui/settings_page.js)

### `workspace`: Work on several repositories
Tell agentflow which repositories belong together, and run a view in each of them with `--all`.
- **Commands:** `agentflow workspace list`
- **Files:** the user config's `workspace.*` keys (`roots`, `repos`, `exclude`)
- **See it work:** `bin/agentflow workspace list --json` prints a `repos` list whose rows have an `id`, a `name`, a `path` and a `state` (`live` when the repository has a pack), and the repositories it skipped. `bin/agentflow status --all` then shows each repository's runs under its name.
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
- **Dashboard:** the Pause, Resume, Retry failed step and Cancel run buttons on a run's page
- **See it work:** `agentflow pause <run>` (needs a run) prints `<run> paused: a live agent finishes its step, then the run stops.`; `agentflow resume <run>` (needs a run) continues it; `agentflow retry <run>` (needs a run) prints `retrying <step> for <run>.`; `agentflow cancel <run>` (needs a run) prints `<run> cancelled`; `agentflow archive <run>` (needs a run) prints `<run> archived; its card moves to Done.`; `agentflow attach <run>` (needs a run) opens a Claude session in the run's worktree.
- **Code:** [run_control.py](../agentflow/run_control.py), [run.js](../agentflow/dashboard_ui/run.js)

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
See what is waiting on you, then answer a question, approve a phase or send it back with a note.
- **Commands:** `agentflow inbox`, `agentflow answer`, `agentflow approve`, `agentflow reject`
- **Dashboard:** the Inbox icon (`tab:inbox`) with its count badge, where each waiting run has Approve, Answer and Reject actions
- **See it work:** `bin/agentflow inbox` prints `Nothing is waiting on you.` when no run needs you, and otherwise each waiting run with its questions or its approval; `agentflow answer <run>` (needs a run) prints `Answers recorded for <run> <step>.` and continues the run; `agentflow approve <run> <target>` (needs a run) prints `approved <target> for <run>.`; `agentflow reject <run> <target> --note <text>` (needs a run) prints `rejected <target> for <run>: refine round N recorded.`
- **Code:** [hitl.py](../agentflow/hitl.py), [inbox_view.py](../agentflow/inbox_view.py)

## Board and backlog

### `board`: The board
Open the local dashboard and see every card, from an idea to a merged PR, in its column.
- **Commands:** `agentflow dashboard`
- **Dashboard:** the Board tab (`tab:board`), with the Backlog column, one column per phase and Done
- **See it work:** start the dashboard (it keeps running, so it isn't a command to run unattended); it prints a local URL with a token, and the Board tab shows the backlog items and the runs as cards that move across the phases as a run advances.
- **Code:** [dashboard.py](../agentflow/dashboard.py), [backlog.py](../agentflow/backlog.py), [board.js](../agentflow/dashboard_ui/board.js)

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
- **Code:** [backlog_file.py](../agentflow/backlog_file.py), [backlog_import.py](../agentflow/backlog_import.py)

### `backlog-marks`: Mark and release backlog cards
Mark an item finished by hand, take the mark off, or free a claim that a dead run left behind.
- **Commands:** `agentflow backlog done`, `agentflow backlog undone`, `agentflow backlog release`
- **Files:** `backlog.yml`
- **See it work:** `bin/agentflow backlog list --json` shows the effect of each mark: a done item reads `"status": "done"` with `"detail": "backlog says done"`, and an item someone holds shows its holder under `claim`.
- **Code:** [finished.py](../agentflow/finished.py), [claims.py](../agentflow/claims.py)

### `pr-sync`: Keep ready PRs mergeable
Merge the target branch into a finished run's ready PR when GitHub reports a conflict, and push the result.
- **Commands:** `agentflow sync-prs`
- **GitHub:** a sync commit on the branch of a ready PR that had a conflict
- **See it work:** `bin/agentflow sync-prs --dry-run` prints one line per ready PR with the verdict it would reach and why, or `ci.keep_mergeable lists no lane: nothing to keep mergeable` when the pack lists none, and it writes nothing.
- **Code:** [pr_sync.py](../agentflow/pr_sync.py), [pr_sync_run.py](../agentflow/pr_sync_run.py)

## Shipping

## Review and autonomy

## Gates and machines

## Hosts and lanes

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
