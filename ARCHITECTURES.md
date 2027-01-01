# agentflow architecture

This document is the map for contributors and new developers. It explains how agentflow is put together, how a run moves through it, and where each piece of behaviour lives. It summarises the design without replacing it. For the authoritative detail, follow the links:

- [`CLAUDE.md`](CLAUDE.md): commands, invariants and a module-by-module description.
- [`docs/proposals/agentflow-harness-proposal.md`](docs/proposals/agentflow-harness-proposal.md): the current design (§1b engine/pack, §1c plug and play, §5 rollout).
- [`docs/agentflow-playbook.md`](docs/agentflow-playbook.md): how to operate runs (§10 cheat sheet, §11 safety model, §14 pack reference, §15 lessons and retros).
- [`docs/specs/`](docs/specs/): one proposal per module (conformance, cost, doubt review, dashboard UX, …).

The diagrams use Mermaid, which GitHub renders inline.

---

## 1. What agentflow is

agentflow is a **headless runner**. It drives an agent CLI (`claude -p` or `codex exec`) through a config-driven SDLC workflow and ends with a pull request that is ready for review:

```
define → plan → build → verify → review → ship
```

Every **step** is exactly one agent session. The runner, not the model, decides what comes next. It walks the configured phases, evaluates conditions from files and git, runs the quality gates, commits, pushes and opens the PR. Agents only edit files and write a `result.json`.

**Core rule: the model never decides the next phase.** The harness proposal relaxes this to *"the model proposes, the harness disposes"*: a model may choose *how* the work gets done, but the harness always decides *what "done" means*. The conductor that would let a model pick its own route is still a design and isn't built. Today the model's choices are limited to effort sizing and route profiles, both of which are bounded by rules (see §10).

---

## 2. System context

```mermaid
flowchart LR
    Human(["Developer / reviewer"])

    subgraph Local["Developer machine"]
        CLI["agentflow CLI<br/>(flow.py)"]
        Dash["Dashboard<br/>127.0.0.1 + token"]
        Engine["Engine<br/>(agentflow/ package)"]
        State[("State dir<br/>~/.local/state/agentflow/{repo-id}/<br/>runs/ · workspaces/ · worktrees/")]
        AgentCLI["Agent CLI<br/>claude -p · codex exec"]
        Gates["Gate commands<br/>pytest, ruff, npm test, …"]
    end

    subgraph Repo["Target git repository"]
        Pack[".agentflow/<br/>config.yaml · prompts/ · lessons.md"]
        Skills[".claude/skills/"]
        Code["Source tree"]
    end

    GitHub[("GitHub<br/>origin · PRs · CI · issues")]

    Human -->|run / approve / answer| CLI
    Human -->|browser| Dash
    CLI --> Engine
    Dash --> Engine
    Engine -->|reads, main checkout only| Pack
    Engine -->|reads at fork commit| Skills
    Engine <-->|events, state, inbox| State
    Engine -->|one session per step| AgentCLI
    AgentCLI -->|edits worktree| State
    Engine -->|runs| Gates
    Engine -->|commit, push, draft PR, CI watch<br/>via git and gh| GitHub
    Code -.->|worktree forked from fork_from| State
```

Key points:

- Each run works in its **own git worktree**, on a branch `flow/<lane>/<slug>` forked from `project.fork_from`. The worktree lives in the state dir, outside the repo.
- The engine is **stdlib + `pyyaml` only**. It talks to git and `gh` through subprocess argv (no shell) and to the agent through its CLI.
- Humans interact through the CLI (`approve`, `answer`, `reject`, `inbox`, …) or the local dashboard. Both write to the same append-only event log.

---

## 3. Engine and pack

The single most important architectural split: **the engine is generic, and the pack is one project's configuration.**

```mermaid
flowchart TB
    subgraph Engine["agentflow/ (engine, names no project)"]
        direction TB
        E1["Runner: pipeline, flow_control, lanes"]
        E2["Agent adapters: agents.py"]
        E3["Gates, guards, conformance, policy"]
        E4["Default prompts: prompts/*.md"]
        E5["Bundled skills: skills/agentflow-*"]
        E6["Defaults: defaults/config.yaml<br/>(the whole default workflow)"]
        E7["Starters: starters/{python-uv,node-pnpm,go,docs-only}"]
        E8["Engine lessons: lessons.md (E-NNNN)"]
    end

    subgraph Pack["{repo}/.agentflow/ (pack, config only, never code)"]
        P1["config.yaml: only what differs"]
        P2["prompts/: overrides by file name"]
        P3["lessons.md (L-NNNN)"]
    end

    Engine ---|"pack.py finds the pack in the MAIN checkout<br/>and checks version / engine range"| Pack
```

| Concern | Engine (generic) | Pack (a project's values) |
|---|---|---|
| Workflow | phase and step mechanics, lanes as data | which steps, skills and prompts a lane runs |
| Quality bar | gate runner, obligation engine, conformance audit | `gates`, `gate_sets`, extra `policy.obligations` |
| Conditions | generic checks (`file_exists`, `grep`, `section_items`, `status_line`, `changed_paths`, `plan_tasks`, …) | named conditions with the project's paths |
| Guardrails | the engine floor, guard checks, deny-rule generation | `forbidden_paths`, `reject_trailers`, `user_only_skills` |
| Prompts and skills | default templates and bundled `agentflow-*` skills | overrides in `.agentflow/prompts/` and `project.skills_dir` |

Two tests enforce the split. `test_portability.py` fails when a project-specific string appears in any engine file. The suite also runs against two toy fixture packs (`fixtures/packs/python` and `fixtures/packs/node`).

### 3.1 Config layering

`layers.py` merges four layers before `config.py` resolves `@a.b.c` references and builds typed dataclasses:

```mermaid
flowchart LR
    L1["Layer 1: engine defaults<br/>defaults/config.yaml"] --> L2["Layer 2: starter<br/>starters/{name}/config.yaml<br/>(gates only)"]
    L2 --> L3["Layer 3: pack<br/>.agentflow/config.yaml"]
    L3 --> L4["Layer 4: user file<br/>(personal keys only: USER_KEYS)"]
    L4 --> R["config.py<br/>resolve @refs → Config dataclasses"]
    R --> V["config_validate.py<br/>validate"]
```

A pack therefore states only what differs. `agentflow config show --effective` prints each value together with the layer it came from. `agentflow validate` must print `0 warnings` after any config edit.

### 3.2 Prompt and skill resolution

- **Prompts**: the pack's `.agentflow/prompts/<name>.md` wins over the engine's `agentflow/prompts/<name>.md`. Shared partials: `_preamble.md`, `_step_head.md`, `_result.md`.
- **Skills**: the repository's `project.skills_dir` (default `.claude/skills`) wins over the engine's bundled `agentflow/skills/agentflow-<stage>/`. A repository with no skills still works.
- **A step's skill is its brief.** A step with no `brief:` of its own gets its skill's `SKILL.md` as its brief. A repository skill is read from the run's fork commit, never from the worktree the agent is editing.

---

## 4. Repository layout

```
agentflow-harness/
├── agentflow/                 # the engine (Python package; flow.py is the CLI)
│   ├── defaults/config.yaml   # layer 1: the whole default workflow
│   ├── starters/              # layer 2: gate presets for `agentflow init`
│   ├── prompts/               # default prompt templates
│   ├── skills/                # bundled generic skills (agentflow-define, -plan, -build, …)
│   ├── dashboard.html         # dashboard shell
│   ├── dashboard_ui/*.js      # dashboard scripts (board, inbox, run, plan, metrics, graph, settings, …)
│   ├── lessons.md             # engine lessons (E-NNNN)
│   └── tests/                 # pytest suite, fake agent, fake gh, fixture packs and repos
├── .agentflow/                # this repository's own pack (agentflow working on itself)
├── .claude/skills/            # vendored workflow skills (see VENDORED.md)
├── bin/agentflow              # runs flow.py as a uv script
├── docs/                      # proposal, playbook, specs/, plans/
├── AGENTS.md                  # rules for non-Claude agents in a run
├── CLAUDE.md                  # rules and module guide for Claude Code
└── CHANGELOG.md               # Keep a Changelog; every user-visible change
```

---

## 5. Module map

About 36k lines across roughly 75 modules. The groups below describe responsibilities. Dependencies run mostly downward.

```mermaid
flowchart TB
    subgraph Entry["Entry points"]
        flow["flow.py<br/>argparse CLI"]
        dashboard["dashboard.py<br/>HTTP + SSE"]
        retro["retro.py<br/>retro pipeline"]
        setup["init.py · doctor.py · detect.py"]
    end

    subgraph Orchestration["Orchestration"]
        pipeline["pipeline.py<br/>phase loop (_Loop)"]
        flowctl["flow_control.py<br/>StepControl: next step, step kinds"]
        lanes["lanes.py<br/>Executor: agent step lifecycle"]
        mixins["Executor mixins:<br/>feature_lane · wave_lane · bug_eval · sync_lane · ci_lane · ci_conflict_lane · ci_early_lane<br/>sizing_lane · route_lane · governor_lane · graph_lane · precedent_lane · pin_lane · prompt_lane · brief_lane · step_gates_lane · step_output_lane<br/>final_check_lane · late_review_lane"]
        autonomy["autonomy.py<br/>Resolver, refine rounds"]
        doubt["doubt.py<br/>spec/plan doubt review"]
        overlays["overlays.py<br/>security overlay"]
    end

    subgraph Execution["Execution and safety"]
        agents["agents.py<br/>claude / codex adapters, stream parsing"]
        brief["brief.py<br/>run brief (system prompt)"]
        gates["gates.py<br/>gate runner, fix loop input"]
        guards["guards.py<br/>forbidden paths, HEAD, skills, trailers"]
        gitops["gitops.py · commit_checks.py<br/>only the runner commits/pushes"]
        workspace["workspace.py · run_env.py · safeio.py"]
        platform["platform_compat.py → platform_posix.py | platform_windows.py<br/>locks, process trees, safe opens"]
        policy["policy.py · conformance.py"]
    end

    subgraph StateL["State"]
        events["events.py<br/>append-only events.jsonl + run lock"]
        state["state.py<br/>Run: reduce events → state.json"]
        hitl["hitl.py<br/>result schema, inbox, approve/answer"]
        runctl["run_control.py<br/>pause/resume/cancel/retry"]
    end

    subgraph Config["Config"]
        pack["pack.py"]
        layers["layers.py"]
        config["config.py<br/>dataclasses, @refs"]
        config_validate["config_validate.py<br/>validate"]
        trust["config_trust.py"]
        conditions["conditions.py · sources.py"]
        cfgedit["config_edit.py · pack_fix.py"]
    end

    subgraph ReadOnly["Read-only views and analytics"]
        views["views.py · metrics.py · activity.py · sessions.py<br/>transcripts.py · artifacts.py · plan_view.py · inbox_view.py<br/>repo_context.py · workspace_view.py"]
        learn["signals.py · lessons.py · scorecard.py"]
        work["work_source.py · module_queue.py · backlog.py · backlog_cards.py · backlog_edits.py · synced_issues.py · claim_cards.py · backlog_file.py · finished.py"]
    end

    subgraph Graph["Knowledge graph"]
        gbuild["graph_build.py<br/>delta build of the base branch"]
        gparse["graph_parse.py → graph_worker.py<br/>child process: exact and coarse extractors"]
        gctxsrc["graph_backlog.py · graph_runs.py<br/>items, lessons, finished runs (in-process)"]
        gstore["graph_store.py<br/>one SQLite file"]
        greport["graph_report.py<br/>text and JSON views"]
        gpin["graph_pin.py<br/>a run's pinned snapshot"]
        gpack["context_pack.py<br/>pure: seeds → pointer lines"]
        gws["graph_workspace.py<br/>who is indexed and linked, the relink<br/>graph_refresh_run.py: background refresh"]
        glink["graph_link.py · graph_impact.py<br/>pure: offer × ask → rows; rows × paths → impact"]
        glinks["graph_links.py<br/>links.sqlite"]
    end

    flow --> pipeline
    flow --> gbuild
    gbuild --> gparse
    gbuild --> gctxsrc
    gbuild --> gstore
    pipeline --> gpin --> gbuild
    gpin --> gws
    flow --> gws
    gws --> glink
    gws --> glinks
    mixins --> gpack
    mixins --> glink
    flow --> greport
    dashboard --> views
    dashboard --> hitl
    dashboard --> runctl
    pipeline --> flowctl --> lanes
    lanes --- mixins
    pipeline --> autonomy
    pipeline --> doubt
    lanes --> agents
    lanes --> brief
    lanes --> gates
    lanes --> guards
    lanes --> gitops
    lanes --> workspace
    pipeline --> state --> events
    lanes --> hitl
    pipeline --> config
    config --> layers --> pack
    flowctl --> conditions
    mixins --> policy
```

### 5.1 Module reference

A command's argparse declaration lives in the module that holds its handler, as one `add_<command>(sub)` function per command. `flow.py`'s `build_parser` creates the top-level parser and the subparsers action, then calls those functions and its own declarations in `--help` order. `flow.py` owns the top-level parser, `-C`, `--all` (dest `all_repos`, which `main` reads for `cli_context._run_all`), `main`, the dispatch through `args.func` and the command order.

| Area | Module | Responsibility |
|---|---|---|
| **CLI** | `flow.py` | Owns `-C`, `--all`, `main`, the dispatch and the command order; declares only the commands whose handlers it holds: `init`, `doctor`, `validate`, `config`, `explain`, `next`, `pause`, `cancel`, `archive`, `attach`, `queue`, `sync-prs`, `backlog`, `retro`, `ask`, `workspace` |
| | `cli_context.py` | The shared context of the CLI commands: repository and pack discovery (`repo_root`, `_find_repo`, `_pack_config`), config loading (`_load_cfg`), the actor (`_by`), the refusals printed as errors (`_human_errors`), and the `--all` fan-out (`_run_all`, `_workspace_or_error`, `_host_line`). Imported by `flow.py` and the command modules; never imports `flow`. |
| | `graph_cli.py` | The `agentflow graph` commands (`cmd_graph`, `cmd_graph_mcp`) and their helpers, `GraphAt` and the parser validators `_graph_path` / `_graph_number`. Declares the `graph` commands' flags (`add_graph`), which `flow.py`'s `build_parser` calls last, and is reused by `graph_mcp.py`; imports `cli_context`, never `flow`. |
| | `run_cli.py` | The run lifecycle commands (`cmd_run`, `cmd_answer`, `cmd_approve`, `cmd_reject`, `cmd_resume`, `cmd_retry`) and their shared tail `_continue` (`_run_cfg`, `_preflight`, `_report`, `_spawn_resume`, `_survive_hangup`). Declares its commands' flags (`add_answer`, `add_approve`, `add_reject`, `add_run`, `add_resume`, `add_retry`, with `_continue_flags`), which `flow.py`'s `build_parser` calls in `--help` order, with `_preflight` and `_run_cfg` reused by `queue`, `retro` and `attach`; imports `cli_context`, never `flow`. |
| | `views_cli.py` | The read-only commands (`cmd_status`, `cmd_inbox`, `cmd_agents`, `cmd_metrics`, `cmd_scorecard`, `cmd_lessons`, `cmd_dashboard`), the `--watch` loop `_watch` and their printers (`_print_run_detail`, `_print_last_pass`, `_table`, `_spend`); they print what `views`, `metrics`, `scorecard` and `hitl` compute. Declares its commands' flags (`add_status`, `add_agents`, `add_inbox`, `add_metrics`, `add_scorecard`, `add_lessons`, `add_dashboard`), which `flow.py`'s `build_parser` calls in `--help` order (`flow.py` adds `--all`), with `_print_retro_due`, `_print_usage_wait` and `_table` reused by `next` and `workspace list`; imports `cli_context`, never `flow`. |
| **Phase loop** | `pipeline.py` | `start` creates the run and its worktree. `advance` holds the run lock and walks phases, then settles each one (approval, refine and reconcile rounds), writes `handoff.md` and reloads the pack before each phase. |
| | `flow_control.py` | `StepControl`: walks a phase's steps and handles `when`/`unless`, groups with `repeat`, checkpoints, gate steps, `foreach`, `finish` and `ci`. Also produces the dry-run output. |
| | `keepawake.py` | Holds a sleep inhibitor (`caffeinate` or `systemd-inhibit`) while a run advances, with a watcher thread that starts or stops it every 60 s as `power_rules.should_hold` changes; `describe_policy` words the `doctor` row. |
| | `power_rules.py` | Pure: whether to hold, from the power state and the policy (`keep_awake_on_battery`, `battery_floor_pct`). |
| | `power_status.py` | Reads the power source and battery level (`pmset`, sysfs, Windows); never raises, unknown on any failure. |
| | `power_settings.py` | Reads the user file's `power` block, cached by mtime and size; a bad file gives the defaults. |
| | `config_edit_user.py` | The Settings page's *Your settings* sections (moved out of `config_edit.py`), including Power. |
| | `config_keys.py` | Pure: the Settings decision for each key that has no form field (`Locked`, `LOCKED`): its section, label, reason and how to change it. |
| | `config_rows.py` | Pure: the Settings page's read-only rows, one for every key with no field. A value the user file sets is never put in a row. |
| | `config_groups.py` | Pure: the Settings menu's groups, with one group for each code host and whether the repository uses it. |
| **Agent step** | `lanes.py` | `Executor.run_agent_step`: budget → model and effort → prompt → call → guards → result → gates and fix loop → rollover → commit. |
| | `step_state.py` | The state one agent step works on (`StepRun`, `Turn`, `Called`) and the pure readers of its event log (`answers`, `approved`, `after_approval`, `count`), shared by `lanes.py` and its mixins. |
| | `cap_rules.py` | Pure: a step's per-call turn and spend caps, its one wrap-up turn, and the text of a `turn_cap` or `budget_cap` stop. `lanes.py` emits the events and raises the stop. |
| | `prompt_build.py` | Builds a step's prompt (`build_prompt`) and a fresh session's run brief and its pin (`build_brief`), with their placeholder values and fixed texts. Used by `lanes.py`, its mixins and `retro.py`. |
| | `prompt_lane.py` | `StepPrompts`, the `Executor` mixin that builds the text of each turn (first, continue, refine, reminder, fix) and of a stop's report, and checks that the spec cites the precedents the runner applied (the rule is in `precedent.py`). |
| | `brief_lane.py` | `StepBrief`, the `Executor` mixin that decides a fresh session's read-only setting and run brief, pins the brief, checks the pin before every call, and starts a fresh session when the pinned brief can't be given again. |
| | `step_gates_lane.py` | `StepGates`, the `Executor` mixin that runs a step's gates and doc checks: the tier, the failed-first fix round, and the one retry of a timed-out gate after it waited for the others. It also runs the vuln lane's frozen installs (`gate_sets.lockfiles`) for the folders whose files changed. |
| | `gate_tier.py` | Pure: which tier a step's gates run at, and the paths the verify step's affected tier covers when CI is the evidence. `step_gates_lane.py` does the reads. |
| | `gate_config.py`, `gate_select.py` | `gate_config.py` is the `gates:` block as the pack wrote it (moved out of `config.py`). `gate_select.py` holds what a gate runs at a step's tier (including the skip of a gate whose `inputs` match no changed path), the gates it pulls in through `needs`, their order and which earlier pass stands for a run; `gates.py` runs the result. |
| | `step_output_lane.py` | `StepOutput`, the `Executor` mixin that records and checks the baseline a step starts from (also after a resume, and for a fenced step), and ends the step: the output check, the commit, the backlog record, the code map and cited lessons, or the guard failure. |
| | `gates.py` | Runs a step's gates: the full, affected or skipped tier of each, the live `<gate>.log` (written as the command prints), the per-gate timeout (`timeout_min`), the `gate_started` event, and the optional JUnit `report`. |
| | `gate_report.py` | Pure: the failed paths of a gate, read from its test report (or its output tail), each kept only when it is relative, free of `..`, tracked by git and matched by the gate's globs. Feeds the failed-first fix round. |
| | `gate_registry.py` | The machine-wide list of the full-tier gates running now (`<user state root>/gates_running/`), advice that fails open: a gate that timed out waits on it before its one retry. |
| | `agents.py` | `ClaudeAgent` and `CodexAgent`: argv and env, stream-json parsing, cost and usage, interruptions. The prompt goes on the agent's stdin, never on its command line, which Windows caps at 32,767 characters. |
| | `agent_program.py` | Native Windows: refuses an agent that `PATH` holds only as a `.cmd` (an npm install), naming the native installer. `doctor` and the check before a run both use it. |
| | `brief.py` | Renders the appended system prompt: repo rules, preamble, skill, briefs and the result contract, all read at the fork commit. |
| **Lane mixins** | `feature_lane.py` | Plan tasks (`foreach: plan_task`), batching, per-task review, commits that tick `- [ ]`, `finish`, and the PR body (with its Cross-repository impact section and `impact_listed` when the run pinned links). |
| | `bug_eval.py` | Red/green expectations: the regression test must fail, then the fix must make it pass. |
| | `intake.py` | What a bug or eval run starts from (`--issue`, `--log`, `--task`). |
| | `sync_lane.py` | `finish` merges `origin/<fork_from>` and resolves conflicts in an agent session. |
| | `sync_baseline.py` | Pure rules of the sync's merged-tree gates: `both_sides` (the paths both sides changed plus the conflicted ones) and `split` (which failed gates the target fails too). `sync_lane.py` runs the baseline on a throwaway work tree of the target. |
| | `final_check_lane.py` | `FinalCheckLane`: `finish`'s full `verify` run on the final tree and the `final_fix` session of the `sync` step for what it finds. |
| | `late_review.py` | Pure rules of the late review of what an agent changed in `ship`: which commits are owed a review, the pass keys and rounds, what becomes of open findings, which agent changes no late review covers (read by `conformance.py`) and whether the audit is due again. |
| | `late_change.py` | Git reads: what one late commit changed, through `git show --remerge-diff` for a merge, or why that could not be used. |
| | `late_review_lane.py` | `LateReviewLane`: one review pass with its fix rounds, a person's approval, and the resume of an open pass. It never pushes; its callers push only after it returns "done". |
| | `pushes.py` | Pure: `pushed_sha`, the sha an event proves was pushed (`sync_pushed` counts; a `base_synced` with `agent_edited` only proves a commit). |
| | `ci_target.py` | `target_red_note`: the sentence a `ci_failed` stop adds when `origin/<target>` fails the same checks. |
| | `merge_stages.py` | Reads a merge's index stages: whether an unmerged path had a text conflict, so a settled, unstaged file is staged by the runner. |
| | `ci_lane.py` | Waits for CI, fixes failures, marks the PR ready. It merges only for a lane `ci.auto_merge` lists, inside the `ci` step (rules in `auto_merge.py`). |
| | `ci_conflict.py`, `ci_conflict_lane.py` | A conflict with the target during the watch (issue-339). `ci_conflict.py` is pure: whether to sync or leave one, the reasons and their words, and the flag. `ci_conflict_lane.py` is the mixin of `ci_lane.py` that asks on each poll and before "ready", runs the `conflicts` and `base_moved` syncs, and flags and notifies. |
| | `merge_preview.py` | `git merge-tree` of two commits with no work tree (clean, conflict or unknown, and the conflicted files without markers), whether the fetched target is in a commit, and the files both sides changed. |
| | `ci_early.py`, `ci_early_lane.py` | The fix round of the `ci` step (issue-306). `ci_early.py` is pure: which failed checks a session can start on while others still run, and what the round in progress has handed over. `ci_early_lane.py` is the mixin that runs the round's sessions and writes their report; one push is one round, with at most three sessions. |
| | `ci_log.py` | Pure: `plain_log` removes escape sequences and control characters (all but tab and newline) from a CI log. `ci_early_lane.py` applies it to every host's log before a session reads it. |
| | `ci_tools.py`, `doctor_ci.py`, `detect_folders.py` | CI compared with this machine and the pack (issue-306). `ci_tools.py` reads the tool versions workflows state and `packageManager` pins; `doctor_ci.py` makes `doctor`'s three rows (tool versions, CI steps with no gate, lockfiles with no frozen install); `detect_folders.py` is what `init` proposes for them: `inputs` for subfolder gates and the frozen-install gates. |
| | `reverts.py` | Pure rules of the revert rate: `land` finds the base-branch commit each merged run landed as, `rate` turns the newest settled merged PRs of a lane into a `Rate` (counts and a verdict), `as_json` is its wire shape. `auto_merge.eligibility` reads it as the `revert_rate` door. |
| | `reverts_run.py` | The actor of the revert rate: `rates(repo, cfg, now)` reads the runs' logs and the base branch's history (read-only git, no fetch) and returns each lane's `Rate`; `ci_lane.py`, `agentflow scorecard`, `/api/scorecard`, the Metrics tab and `validate` use it. |
| | `ci_evidence.py` | Pure rules for `verify.evidence: ci`: `judge` decides from a pushed commit's check runs and statuses whether the named `verify.ci_checks` passed, `effective_ci_paths` and `untested` name the paths that force the local suite or that no local test covers. `ci_lane.py` reads the checks and records the `ci_evidence` event, and `conformance.py` reports `waiting_ci` until it exists. |
| | `pr_sync.py` | Pure rules of `agentflow sync-prs`: `candidates` (finished runs of a `ci.keep_mergeable` lane with a ready, unmerged PR), `verdict` (sync, or skip with a reason from `SKIP_REASONS`; the pass itself skips a `vuln` run's PR with the reason `vuln`, before it reads GitHub), `last_pushed`, `failed_in_a_row`. Reads no file, no clock and no `gh`. |
| | `pr_sync_run.py` | The pass and the record: the repository's pass lock, the GitHub reads, one `pr_sync` engine pipeline record per conflicting PR (detached worktree at the PR head, the shared sync-and-CI helpers of `ci_lane.py`, a push by sha), and its end with the worktree removed. Approvable, retryable and rejectable; holds a `{slot}`. |
| | `sizing.py` / `sizing_lane.py` | A read-only sizer session answers a checklist, and a pure rule picks `low`/`medium`/`high` effort. |
| | `route.py` / `route_lane.py` | Triages a run at its start into an `XS`/`S`/`M`/`L` route profile, which can drop ceremony but never an obligation. |
| | `governor.py` / `governor_lane.py` | Holds runs against Claude's 5-hour and 7-day usage windows, using a machine-wide file. It fails open. |
| | `carry.py` | Decides whether a plan task may resume the previous task's session. |
| | `waves.py` / `wave_lane.py` | Waves (slice T5). `waves.py` is pure: which tasks of one `**Parallel group:**` the runner proves independent (`form_wave`); the plan's author groups tasks and the runner never does. A task that fails a check is demoted and built alone, in plan order, as with no group. `wave_lane.py` (`WaveLane`, mixed into `Executor` beside `FeatureLane`) builds a wave's members in one session through staged events (`wave_started`, …), each stage checking its own event so a walk that returns to a wave picks it up where it stopped. |
| | `park.py` | Pure: which plan tasks wait on a stopped (held) task, either by `depends_on` (transitively, since a waiting task is held too) or by naming a file the held task names. A task that names no file shares none; a `done` task never waits. The plan walk, the plan view and the inbox read the same walk (`held_tasks`, `blocks`, `blast_radius`), so they cannot disagree. |
| | `speculation.py` | Pure rules for `autonomy.speculate`: while a `needs_approval` phase's approval waits, the runner walks the phase after it (`due`, `basis`, `page_line`). Never when the run ends at that phase, a blocking finding is open, or the run already left it. `pipeline._Loop.speculate` acts on them. |
| | `approval_ramp.py` | Pure (slice T7): the `off → observe → auto` ramp for each phase approval, from the event logs. `_Loop.settle` calls `decide` just before a phase raises its approval, for the phases `autonomy.approvals` names. `observe` and `auto` record `would_auto_approve` with the `CHECKS` that held; under `auto` the runner approves the phase itself (`phase_approved{by: AUTO_BY, ramp}`, which `conformance` accepts as evidence) only when every check holds, the phase is not in `config.NEVER_AUTO` and `eligible` says so. Under `off` nothing is read or written. |
| | `slots.py` | Leases each live run of a repository a `{slot}` number (`0` to `slots.count - 1`) for ports, compose project names and database names that two runs never share. Held while the run's status is not terminal. With `slots.count: 1` (default) nothing is written and `{slot}` renders `0`. |
| | `run_cap.py` | The machine-wide cap `workspace.max_active_runs`. A run is active only while the runner works for it (an agent session or a gate set); each piece takes one slot through a `working` block at three take sites (`lanes`, `sizing_lane._sizer_call`, `gates.run_gates`). A wait on a person, an approval, CI or a pause holds nothing. |
| | `preflight.py` | Checks once that this machine can run the lane's gates. |
| **Autonomy** | `autonomy.py` | `Resolver` sessions for stops, refine rounds on blocking findings, auto-answers to recommended questions (except `boundary` questions). |
| | `finding_issues.py`, `finding_issue_lane.py` | Review findings queued by `autonomy.residual_findings: issue`, filed as one issue or work item each through `Tracker.file_finding` after `finish` opens the PR (`finding_untracked` when one cannot be). A tracker names its body format (`finding_format`: Markdown for GitHub, HTML for Azure Boards) and item prefix (`ref_prefix`: `#` or `AB#`); `AzureTracker.file_finding` creates the work item and then links it to the run's item (`finding_link_failed` when that second write fails, never a stop). Playbook §19 is the Azure DevOps chapter. |
| | `doubt.py` | Adversarial review of a spec or plan before approval, reconcile rounds, dispositions and stop rules. |
| | `step_agent.py` | Pure: `step_agent(cfg, phase, step)`, the agent a step runs on (the step's, else the phase's, else `defaults.agent`), and `speculation_writes`, which checks each review step's own agent. |
| | `cross_review.py` / `cross_review_lane.py` | Cross-model review. The pure rules (which agents built, which reviewed, the `cross-model` or `single-model` label, the PR's "Review" section and the approval page's lead line, all from the run's events) and the `Executor` mixin that picks the agent, falls back to the phase's agent with `review_agent_fallback` (disabled, not installed, failed, timeout) and starts a fresh session there. |
| | `overlays.py` | The security overlay: extra skills, a review agent and an approval note when `security_path` holds. |
| **Safety** | `guards.py` | Refuses forbidden paths, `.agentflow/**`, moving `HEAD`, user-only skills and rejected trailers. |
| | `gitops.py`, `commit_checks.py` | The only code that commits and pushes, always in the runner (`delete_remote_branch` too). It runs no `gh`: the pull-request calls live in `forge_github.py`, and `gitops` no longer re-exports the moved names (A2 removed them). Includes the hardened `read_blob` / `verified_tree_paths`. |
| | `forge.py`, `forge_github.py` | The code host's pull requests and CI. `forge.py` is pure (no `subprocess`, no host import): the `MergeState`, `Check`, `CommitChecks` and `PrRef` records, the `Forge` protocol, `for_repo` (which host a repository uses: GitHub, or `forge_azure.forge_for(repo, cfg)` for an Azure Repos one, or, in its `github_enterprise` branch and after the switch check, `forge_github.forge_for_enterprise(connection)`) and the `Remote.parse(url, enterprise_hosts)` remote URL parser, which answers `None` for any form it does not recognise exactly and gives `host="github_enterprise"` with the `hostname` for a configured Enterprise host. `forge_github.GhHost` carries the host of a call: a `github.com` call keeps `env=None`, an Enterprise call gets its `GH_HOST` and token environment. `forge_github.py` is the one place that runs `gh` for a PR or CI: create and update a draft PR, the head and merge state, the merge itself (`pr_merge`, for a lane `ci.auto_merge` lists, pinned to the pushed sha), comments, ready, checks, job logs, reruns and the merged branches. |
| | `azure_checks.py`, `ci_queue_lane.py` | CI on Azure Repos (issue-158, slice A4). `azure_checks.py` is pure: `policy`, `status_checks`, `build_link`/`build_of`, `source_commit` (the build `parameters` that prove a build is of the pushed commit), `requeue_verdict`, `to_queue` and `waiting_line` (the run card's "waiting on reviewers"). `ci_queue_lane.py` is an `Executor` mixin: `queue_builds` queues the draft PR's build policies once per poll (and after the early draft), with the `[WIP]` title fallback and the `ci_queued` and `ci_queue_refused` events. |
| | `forge_azure.py`, `pr_fit.py`, `git_auth.py` | Azure Repos' side of the forge seam (issue-157, slice A3). `forge_azure.py` implements `Forge` over `ado_http.py` (draft PR, `workItemRefs`, ready, the head and merge state, derived from `status`, `mergeStatus` and the policy evaluations, URLs; the merge itself as an async completion pinned to the pushed commit and withdrawn on a timeout, `merged_branches` and `branch_merged` (A5, issue-159); it runs no `gh`) and keeps the full PR body in a runner-owned thread (`body_thread`). `pr_fit.py` is pure: `fit(body)` cuts a description to Azure's 4000 UTF-16 code units at a whole `## ` section, leaving a pointer to the thread. `git_auth.py` is an actor: `env_for(repo)` gives the three `GIT_CONFIG_*` variables of a `git_auth: pat` connection to the one runner-owned git subprocess that talks to `origin` (`gitops.py`, `claims.py`), never argv, `.git/config` or an agent's environment. `git_network.py` holds the flags of those calls (`NETWORK`: no repository credential helper) and, when no header is sent, puts back the user's own system and global `credential.*` settings (`network_args`). The Azure client (`ado_http`, `ado_auth`) is imported only by `doctor.py`, `integrations_view.py`, `forge_azure.py`, `git_auth.py`, `tracker_azure.py`, `claims_boards.py` and `intake.py` (inside `_work_item`) (`test_only_these_modules_import_the_azure_client`). |
| | `integrations.py`, `integrations_run.py`, `host_lane.py` | The five host switches (user keys `github.enabled`, `azure_devops.enabled`, `github_enterprise.enabled`, `gitlab.enabled`, `gitlab_enterprise.enabled`; all but GitHub are off by default). A GitLab repository with its switch on and a matching connection runs; otherwise it is parked (`NO_GITLAB_CONNECTION_LINE` without a connection). Its issues are cards while its own GitLab switch is on (`issue_cards_on`). `integrations.py` is pure: `Switches`, the host pair a repository needs (`resolve_hosts`, `needs`), `verdict` (run, or park with a fixed line, `NO_GHE_CONNECTION_LINE` for an Enterprise repository without a matching connection), `parse_connections` and `match` for `azure_devops.connections`, and `parse_ghe_connections` and `match_ghe` for `github_enterprise.connections`, which `validate` also uses with the host off. `integrations_run.py` reads files and `origin`: `connection_for`, `parked`, `setup_repo` (what `host_setup.py` needs of one repository, with `forge_set` for a pack that names its `forge.host`), and the sweep of owed host writes (`settle_pending`, `host_write_pending`/`host_write_done`). `host_lane.py` is an `Executor` mixin: before each step a run whose host pair has an off host emits `run_held` with `reason: host_disabled` (the governor's hold shape, before the run-cap slot) and waits until it is on; a GitHub Enterprise or GitLab run whose connection was removed is held with `cause: no_connection` and resumes when a matching one is back. `forge.for_repo` and `tracker.for_repo` take `cfg` and refuse an off host; a host that is off is never imported. |
| | `host_setup.py` | Which repositories need a connection (spec `agentflow-connect-hosts.md`, H1). Pure: `unknown_host` names the host of an `origin` agentflow doesn't know (None for a recognised or built-in host, an SSH alias and a path), and `setup_rows` turns what was read of each repository into the rows of `integrations.setup` (`off`, `no_connection`, `unknown_host`). Only checked names come out, never the `origin`, which can hold a password. `dashboard_ui/connect.js` draws the rows in Integrations, with a Connect button where the form can connect that host. |
| | `host_connect.py`, `connect_azure.py`, `doctor_azure.py` | `POST /api/user-config/connect` (spec `agentflow-connect-hosts.md`, H2 GitHub Enterprise, H3 Azure DevOps). `host_connect.py` parses the request and asks the host's `Adapter` for the targets, tokens and checks; when every check passes it previews the user-file change, stores the tokens and saves. A store that fails, or a save that does not answer 200, takes back what was stored and puts an earlier token back. One lock covers preview to undo, and the save's base hash refuses a file that changed. The GitHub Enterprise adapter runs `doctor`'s `ghe` checks and `doctor_ghe.connect_git_row` with the token not yet saved and logs `ghe_connection_tested`. `connect_azure.py` is the Azure DevOps adapter (imported only for an `azure_devops` request): one pasted token, `env:NAME` or `az_cli` sign-in for up to 8 organizations, `doctor`'s token and scope probes on the repositories the new list would give each connection, and `doctor_azure.ado_git_row` (also `doctor`'s `ado git auth` row: the repository's credential helper and askpass never run, its config can't switch the certificate check off, and git is not run when that config sets a proxy, a CA or `http.curloptResolve`). Any check that is not ok, a warning too, saves nothing. The form is `dashboard_ui/connect_form.js`; `dashboard_ui/connect.js` draws the saved connections. |
| | `github_auth.py`, `git_auth.py` (GitHub branch) | GitHub over HTTPS (issue-177, G1). `github_auth.py` is an actor, the GitHub copy of `ado_auth.py`: it finds the token the user file's `github.token` names (`keychain`, `file` under the user state root, `gh` (`gh auth token --hostname github.com` with a minimal environment), `none` or `env:NAME`; unset tries `gh` quietly), builds the `GIT_CONFIG_*` triple of an `http.https://github.com/.extraheader`, and caches a found token in memory only (`forget()` drops it). It is one of the modules allowed to run `gh`, beside `forge_github.py`, `tracker_github.py`, `vuln.py` and `doctor.py` (`test_invariants.py`). `git_auth.env_for(repo)` imports it only for a `github.com` HTTPS `origin` with GitHub on; `git_auth.redact` scrubs the token from git's text and `git_auth.explain` puts one line in front of it when GitHub rejected the token (calling `forget`) or no token was sent. `gitops._scrubbed` and `claims._run` apply both, `run_env` drops the variable `env:NAME` names, `run_started` records `github_git_auth` (`git_auth.github_source`) and `doctor` has the `github git auth` row. |
| | `ghe_auth.py`, `git_auth.py` (GitHub Enterprise branch), `doctor_ghe.py`, `config_validate_ghe.py`, `ghe_status.py` | GitHub Enterprise (spec `agentflow-github-enterprise-proposal.md`, E1–E4). `ghe_auth.py` is an actor keyed by connection: it finds a token from `keychain`, `file` or `env:NAME` (no `gh` source; it never runs `gh`), `gh_env` builds the environment of each Enterprise `gh` call, and `store` and `forget` write and drop a token; it reads and stores tokens through `token_store.py`. It is imported only after a GitHub Enterprise switch check, by `forge_github.py`, `git_auth.py`, `doctor.py`, `doctor_ghe.py`, `integrations_view.py` and `ghe_status.py` (only for its `SOURCE` and `TOKEN` patterns), and without a switch check by `host_connect.py` (check, then save: connecting a host is what turns its switch on) (`config_validate_ghe.py` and `run_env.py` do not import it). `git_auth.py`'s Enterprise branch builds a header scoped to `https://<hostname>/` (test seam `AGENTFLOW_GHE_GIT_BASE`). `doctor_ghe.py` is the `ghe git auth` row and the vuln lane's `dependabot alerts` and `dependency review` rows on the connection's host; the vuln lane's own `gh` calls get that host from `forge_github.host_kw`. `config_validate_ghe.py` holds the `validate` checks of the connections and pairs without reading a token. `ghe_status.py` is pure: the panel's status object and the turn-on rule (the caller passes `os.environ`, so an `env:NAME` connection counts when NAME is set to a token-shaped value; its value is never kept or shown). |
| | `integrations_gitlab.py`, `gitlab_auth.py`, `gitlab_http.py`, `config_validate_gitlab.py`, `doctor_gitlab.py`, `doctor_integrations.py` | GitLab (issue-279, L1; spec `agentflow-issue-279.md`). `integrations_gitlab.py` is pure: it parses the `gitlab` and `gitlab_enterprise` connections and matches a repository to one by the longest group path. `gitlab_auth.py` is an actor keyed by connection that reads a token from `keychain`, `file` or `env:NAME` through `token_store.py`, and stores or forgets one for Connect and Remove. `gitlab_http.py` is the API client over `host_http.py` (one host, no redirect followed, bounded replies and pages). `config_validate_gitlab.py` holds the `validate` checks without reading a token. `doctor_gitlab.py` holds the `gitlab connection`, `token`, `token valid`, `scopes`, `project`, `version` and `git auth` rows. `doctor_integrations.py` holds `doctor`'s `integrations` row (which also warns, without parking, for an `origin` on a host agentflow doesn't know) and picks the other hosts' rows, importing `doctor_gitlab.py` only for a GitLab repository. |
| | `connect_gitlab.py`, `gitlab_view.py`, `gitlab_status.py` | Connecting GitLab from the dashboard (issue-284, L6; spec `agentflow-issue-284.md`). `connect_gitlab.py` is the adapter of both GitLab kinds for `POST /api/user-config/connect` and `check_rows`, the one function behind Connect's and Check again's rows; only `host_connect.py` (for a GitLab request) and `gitlab_view.py` import it. `gitlab_view.py` answers `gitlab/test` and `gitlab/remove` (the entry is saved out of the user file before its token is forgotten); `integrations_view.host_post` imports it. `gitlab_status.py` is pure: the status objects of `GET /api/user-config` and the turn-on rule, which reads only the integrations log; `integrations_view.py` and `config_edit_user.py` import it. Of the three, `connect_gitlab.py` and `gitlab_view.py` import `gitlab_auth`. The form and the connection lines are `dashboard_ui/connect_gitlab.js`. |
| | `forge_gitlab.py`, `gitlab_text.py`, `gitlab_checks.py`, `tracker_gitlab.py`, `gitlab_pipelines.py`, `ci_gitlab_lane.py`, `pr_ci_lines.py`, `gitlab_merge.py` | A run on GitLab, to a merge request that is ready or, for a listed lane, merged (issue-280 to issue-282; specs `agentflow-issue-280.md`, `agentflow-issue-281.md`, `agentflow-issue-282.md`). `forge_gitlab.py` implements `Forge` over `gitlab_http.py`: it opens a draft (or takes over this run's own), writes the description, marks it ready, reads the head and merge state and, through `gitlab_pipelines.py`, the pipeline; it merges with one REST call pinned to the pushed sha (waiting out `locked`, and reading again after a refusal to name the cause) and reads the merged branches. `gitlab_merge.py` is pure: whether the project's settings and the merge request's squash choice fit `ci.merge_method`, the commit message, the merge call's body and the plain branch name rule. `gitlab_text.py` is pure: every title, description and note goes through it, so no line can start a quick action. `gitlab_checks.py` is pure: the merge state of a merge request, the job-to-check table, the rule that ties a pipeline to the pushed commit, manual jobs, evidence rows, links and log cleaning. `gitlab_pipelines.py` is an actor that reads the head pipeline, its jobs, child pipelines, commit statuses and job logs, and retries a pipeline; it gets its requests from the forge and can't start a single job. `ci_gitlab_lane.py` is what a GitLab forge adds to the `ci` step's watch (the host's words, the manual-job record and the `ci_manual_job` stop, the failures a job is allowed, the wait for a pipeline beside commit statuses, and `_settled_on_gitlab`, the wait for GitLab's merge state before a merge), and `pr_ci_lines.py` writes the CI lines of the description. `git_auth.py` sends the connection's token to the runner's own git calls only. Only `connect_gitlab.py`, `doctor_gitlab.py`, `forge_gitlab.py`, `gitlab_repo.py`, `gitlab_view.py`, `tracker_gitlab.py` and `git_auth.py` import `gitlab_auth` or `gitlab_http` (`test_invariants.py`). |
| | `tracker_gitlab.py`, `gitlab_issues.py`, `gitlab_repo.py`, `issue_cards.py`, `issue_link_lane.py` | GitLab issues (issue-283, L5; spec `agentflow-issue-283.md`). `gitlab_repo.py` holds what the forge and the tracker share: `origin`, the connection, the token and reading a merge request. `gitlab_issues.py` is pure: reply shapes, issue URLs, the confidential rule (a missing value counts as confidential), blockers from links and which cards are due a read (at most one every 10 minutes per card). `tracker_gitlab.py` implements `Tracker` over `gitlab_http.py`: it refuses a confidential issue in its own read, lists the cards, reads blockers, adds and removes labels, comments, says whether a merge request will close its issue and files findings as issues with a `relates_to` link; no request closes, reopens or deletes an issue. `issue_cards.py` holds the card parsing of every host, `IssueHost` (one host's URL patterns and texts) and GitLab's blocker refresh. `issue_link_lane.py` is an `Executor` mixin: the merge request link, the description's line when merging won't close the issue, and one more read of the issue before the branch is first pushed, which stops a run `human_only` when it is confidential or unreadable. |
| | `vuln_bump.py` | The pure major-bump rule of the vuln lane (issue-191) and its plan key: `assess(facts)` reads a run's `triage_rendered` facts and `from_events(events)` returns the last assessment, which `auto_merge`'s `vuln_major_bump` skip reason reads: every major bump is refused. `path_from_events(events, major_path)` (issue-306) says which path the run takes and feeds the `major_bump` condition (check `vuln_major_bump`), which now means a major bump that needs the full path: with `vuln.major_path: by_risk`, a major of a development, transitive dependency takes the short one. |
| | `workspace_pins.py`, `pin_folders.py` | The `overrides` of a pnpm workspace in the pin check (issue-306). `workspace_pins.py` is pure: it reads the overrides from `pnpm-workspace.yaml`'s parser events, building no object from the bytes, and compares them with another side's. `pin_folders.py` reads the file in each target's folder at the work tree (never through a symlink) and at the merge base, and checks `resolutions` against npm's `overrides` and the workspace's; `pin_lane` runs it. |
| | `transitive_pin.py`, `pin_lane.py` | The `resolutions` pin of a transitive npm patch bump (issue-266), and of a consolidation of several locked major lines onto one version (issue 299). `transitive_pin.py` is pure: `rule_for` (required, optional or shape only), `check` (the work tree's `package.json` against the merge base's), `workspace_owner` and `last_passed`; no function raises on repository or triage text, and what can't be judged fails closed. `pin_lane.py` reads git and the work tree (never through a symlink), records `pin_checked`, raises the stops and builds the PR's `Pin:` line; the `PinLane` mixin runs the check at `patch`, and `recheck` is the door of the audit and of each later push. It feeds the built-in `transitive_pin` condition and the `transitive_pinned` obligation (`expect:transitive_pinned`). |
| | `vuln_policy.py` | The pack's `vuln` block, moved out of `config.py`: `VulnPolicy`, its allowed values and its defaults (`pin_mode` reads a bare YAML `off` as `"off"`). |
| | `vuln_batch.py` | The pure rules of a vuln run over several targets (a target is one ecosystem, package and manifest with its open alerts): `select` (the `--all-alerts` listing into targets and what is left out), `targets_of`, `match_triage`, the skips a person approved, the per-target probe verdict and `standing` (the targets kept and everything left open), the one call its consumers use. |
| | `vuln_start.py` | The start of a vuln run: the parameter checks `pipeline.start` makes before anything is read, the `--all-alerts` intake (`gather_all`, which writes `alert.json` and `alert.md`) and the refusal of a second batch. |
| | `vuln_holds.py` | Which vuln runs still hold alerts: a live one, and a `done` one while its pull request is open or can't be read (`read_pr`, through `forge.py`, never raises). Intake and the one Backlog card share it. |
| | `vuln_pr.py` | The pull request's `Security advisory` section, written at `finish`: one alert's facts, or for several targets a line per kept one, `Left open:` and the probe and review lines. |
| | `backlog_cards.py` | The Backlog's card log and form cards, moved out of `backlog.py`: `backlog.jsonl` and its replay, the checks for adding and removing a card, and the `Invalid` (400) and `Refused` (409) errors. |
| | `backlog_edits.py` | A person's edits of `backlog.yml`, moved out of `backlog.py`: the `agentflow backlog` commands `add`, `set`, `done`, `undone` and `release`, the page's add, edit and move behind one file lock, and `validate --fix`'s done items. It commits nothing. |
| | `alert_cards.py` | The Backlog's Dependabot alert cards, moved out of `backlog.py`: reading and checking the alert groups, the run that holds one and, with `vuln.batch`, the `alert:all` card and the pull request states it waits on. It writes nothing. |
| | `synced_issues.py` | The Backlog's synced issue cards, moved out of `backlog.py`: reading the open issues of GitHub, GitLab or Azure Boards, checking the cached ones, the check at the moment of starting and each host's wording. It writes nothing. |
| | `claim_cards.py` | Other machines' claims as the Board and `backlog list` show them, moved out of `backlog.py`: which cached claims decide their item's state, the read-only card and the wording. It runs no git and reads no file. |
| | `ado_auth.py`, `ado_http.py` | Azure DevOps access, imported only with Azure on. `ado_auth.py` finds a connection's token (keychain, `file` under the user state root, or `env:NAME`) and builds the three `GIT_CONFIG_*` variables for one git subprocess; `ado_http.py` is the stdlib HTTP client (one host, TLS, bounded replies, the token never logged). `ado_auth.py` reads and stores tokens through `token_store.py`, and `ado_http.py` sends through `host_http.py`. `run_env` always drops the Azure token variables from an agent's or a gate's environment. |
| | `host_http.py`, `token_store.py` | The host-neutral half of a code host's client (issue-278), which names no host and imports none. `host_http.py` makes one HTTPS round trip (TLS checked, no redirect followed, a capped body) and has the reply checks: redaction, the JSON depth limit and `Retry-After`. `token_store.py` reads, stores and deletes a token in the platform's keychain (`security` or `secret-tool`) or in an owner-only file, and `keychain_tool()` is the one answer to which tool the machine has, for `validate` and the dashboard too. Each takes the host's `fail(kind)` and raises what it returns outside any `except`, so no error chains an exception that holds a token. `github_auth.py` still has its own copy. |
| | `integrations_view.py` | The dashboard's read side for the switches and Azure connections: `/api/user-config`'s `integrations` key (`live_status`, whose `setup` lists the repositories that need a connection), the three Azure routes (test, save, remove), the three GitHub Enterprise routes `POST /api/user-config/ghe/test`, `/token` and `/remove` (they answer whether GitHub Enterprise is on or off) with the connection lines of `dashboard_ui/connect.js`, and `integrations.log`. |
| | `tracker.py`, `tracker_github.py` | The issue tracker. `tracker.py` is pure: the `WorkItem` record, the `Tracker` protocol and `for_repo`. `tracker_github.py` is the one place that runs `gh` for an issue: view, list, labels, comments, creating a finding's issue and linking a PR to its issue, with the field lists those calls ask for. |
| | `tracker_azure.py`, `ado_html.py`, `claims_boards.py` | Azure Boards' side of the tracker seam and the work item claim (issue-160, slice A6). `tracker_azure.py` (`AzureTracker`) reads a work item and edits it with JSON Patch under a revision test (tags, state, comments, `link_pr`). `ado_html.py` is pure: a work item's HTML to checked text. `claims_boards.py` claims a work item for a run (`take`: the `azure_boards.in_progress_tag` tag and in-progress state), keeps one progress comment current (`confirm`, at every phase; `ok`, `reposted` or `lost`), and frees it (`release`, `release_item` for `backlog release --work-item N`); its comment helpers are pure. `claim_sync.place` picks git ref or work item for a start's claim, and every claim event of a work item carries `where: boards`. Slice A7 (issue-161) adds `boards_sync.py` (pure: the Boards query grammars, the WIQL builder, the card entries read from a batch reply and the import plan) and `AzureTracker.read_cards`/`sync`/`status`, which the Backlog refresh calls when `azure_boards.sync_tag` is set, so Boards work items are cards beside issues; `backlog_import.run_boards` imports them into `backlog.yml`. Slice A8 (issue-162) adds `AzureTracker.file_finding` and shows the hosts: `repo_context.HOST_LABELS` and `host_line` print the `host:` line of `--all`, `/api/info` carries `hosts`, and `repos.js`, `board.js` and `run.js` draw the badges. Slice A9 (issue-163) adds `token: az_cli`: `ado_auth.token` runs `az account get-access-token` (a built-from-scratch environment, a checked JWT reply, an in-memory reuse until 5 minutes before `expires_on`, `drop_cached` on a 401 or 403), `ado_http` and `git_auth` send it as `Bearer`, `doctor` gains the `ado az` row, the Integrations panel stores nothing for such a connection, and an `az_cli` repository's Claude runs get six `az` deny rules (best effort). |
| | `auto_merge.py` | Pure rules of the auto-merge: eligibility, the skip reasons and the merge state's next action. Reads no file and no clock; the merge argv is `forge_github.merge_args`. |
| | `workspace.py`, `run_env.py`, `safeio.py` | The one writable dir outside the worktree, the agent and gate environment, and writes that never follow symlinks. |
| | `platform_compat.py` | The platform seam: file locks, process trees and cancel, background spawns, safe opens and folder-relative writes, owner-only files. It picks a backend by `sys.platform`: `platform_posix` (macOS, Linux) or `platform_windows` (native Windows). Callers import it, never `fcntl`, `os.killpg` or `os.getsid`. |
| | `platform_posix.py` | The POSIX backend of `platform_compat` (macOS and Linux): `fcntl.flock`, process groups and sessions, `ps`, `O_NOFOLLOW` and `dir_fd` opens. It is the only engine module that uses these calls. |
| | `platform_windows.py` | The Windows backend entry of `platform_compat`: it re-exports the same names as `platform_posix`. `PlatformUnsupported` is raised only when `sh` is missing. |
| | `platform_windows_files.py`, `_jobs.py`, `_procs.py`, `_acl.py`, `_api.py` | The Windows backend's family files: safe opens and locks, job-object process trees, spawn options and process info, owner-only ACLs, and the `ctypes` declarations of the Win32 calls. |
| | `platform_windows_rules.py` | Pure rules for the Windows backend: `DEGRADED`, the list of guarantees that are weaker than on POSIX. Reads no file or clock. |
| | `platform_run.py` | Windows-only run start rules: records a `platform_degraded` event at run creation, and the start refusal when `sh` is missing. |
| | `platform_report.py` | The Windows guarantee rows `doctor` prints before `keep awake`: a `platform` row, then each guarantee full, degraded or unavailable, with levels read from `platform_run.guarantees()`; `[]` off Windows. |
| | `policy.py`, `conformance.py` | Obligations (`verified`, `reviewed`, `plan_approved`, `red_then_green`, `proven`, `vuln_reviewed`, the major-bump vuln pair, plus the pack's), audited at `finish`. |
| | `constraint.py` | A person's override of a constraint gate. `agentflow approve <run> <key> --constraint` records `hitl_approved{constraint: True}` (`hitl.approve` refuses the runner, an agent session and a key no constraint gate failed on). Between steps `write` turns each such approval into one commit on `HEAD` (`gitops.commit_constraint`, `HEAD`'s own tree) whose message ends with the human-only trailer `guardrails.constraint_override` names (one `reject_trailers` lists, so no agent may carry it). |
| | `accept.py`, `accept_rules.py`, `accept_cli.py` | A person's own commits (spec `agentflow-accept-commits.md`, part 1). `--accept-commits <HEAD sha>` on `approve`, `answer`, `retry`, `reject` or `resume` (or the prompt a terminal gets) records `commits_accepted{key, by, sha, commits, paths, forbidden, target}` before the action's own event. `accept_rules.py` is pure: who may accept and what is refused, the listing, the steps made stale and the pull request lines. `accept.py` reads git and the run: it lists every unrecorded commit from the fork commit to `HEAD`, fetches the target branch, refuses a live runner or agent, and has the runner retry the finished verify and review steps (`rerun_stale`); a review step skipped earlier has its condition decided again after an acceptance. Its readers: `commit_checks` (accepted commits count as recorded), `step_output_lane` (the step's new baseline and recorded sha), `step_gates_lane` (their paths join the `affected` tier), `conformance` (a code change that stales evidence) and `auto_merge` (`human_override`). `dashboard.py` can't accept and answers 409 with the command. |
| | `verify_proof.py`, `feature_map.py`, `proof_lane.py` | The verify proof check. `verify_proof.py` (pure) reads the step's transcripts and judges each claim of `signals.verification` as `backed`, `unproven` or `unchecked`, and accounts for the spec's numbered criteria and the touched features; `feature_map.py` (pure) parses `docs/feature-map.md` for `verify.feature_map`; `proof_lane.py` (`Executor` mixin) fills the verify prompt's `{features}`, sends one reminder turn and records the `verify_proof` event that `conformance.py`'s `proof:verify` evidence reads. |
| **State** | `events.py` | Append-only `events.jsonl` (`seq`, `ts`, `type`, `by`) with a file lock, plus `RunLock`. |
| | `state.py` | `Run`: the only writer, which reduces events into `state.json`. |
| | `hitl.py` | `result.json` schema, inbox items, notifications, `answer` / `approve` / `reject`. |
| | `run_control.py` | `pause`, `resume`, `cancel`, `retry`, `archive`, `attach`. `archive` of a `done` run runs the worktree cleanup check last; `attach` refuses a run whose worktree was removed. |
| | `archive_lookup.py` | Which run `agentflow archive <text>` means: an exact id, else a card's title, else a part of one id. It never guesses between two runs. |
| | `worktree_cleanup.py` | Pure rules of the worktree cleanup: `verdict` (the first keeping check wins), `due` (a kept tree is looked at again after 10 minutes), `known_merge` and the reason names. Reads no file, clock or `gh`. |
| | `worktree_cleanup_run.py` | The actor: `clean` is the one check (lock, recorded path, merge state, clean tree, everything pushed), then `gitops.remove_worktree`; one `worktree_removed` or `worktree_kept` event each time, never an exception. Its three triggers are `after_turn` (the run's own merge), `sweep` (dashboard refresh and each queue tick, under `runs/worktree_cleanup.lock`, at most `SWEEP_GH_MAX` `gh` reads a pass) and `archive`. |
| | `issue_status.py` | Marks the source issue and links the PR, through the tracker (`tracker.for_repo`). A tracker error never fails a run. |
| **Config** | `pack.py`, `layers.py`, `config.py`, `config_validate.py` (with `config_validate_steps.py`, `_lanes.py`, `_hosts.py`, `_rules.py`), `config_trust.py` | Find the pack, merge the layers, type it, check it against the checkout, and decide which config a resumed run may use. |
| | `untrusted.py` | Parses YAML and dates from outside the engine, with a byte or character limit and limits on expansion. A `Refused` is safe to show; a `yaml.YAMLError` may quote the file. |
| | `stdin_bytes.py` | Text on a child's stdin as UTF-8 bytes, so Windows never turns `\n` into `\r\n`: `run_fed` (`claims.py`, the commit messages of `gitops.py`) and `fed_file` (the agent's prompt, `agents.py`). `test_invariants.py` refuses a text-mode `subprocess` call that feeds stdin, and one that names no `encoding`. |
| | `conditions.py`, `sources.py` | Named condition checks, prompt placeholders, `explain`, and reading plans and specs. |
| | `config_edit.py`, `pack_fix.py` | Dashboard Settings editing that keeps comments and anchors, and `validate --fix` for retired prompt text. |
| | `backlog_file.py`, `backlog_writes.py`, `backlog_import.py`, `claim_sync.py` | The backlog file and its runner writes. `backlog_file.py` parses, renders and text-edits `backlog.yml` and never raises: a file-level fault gives no items and one error, an item-level error drops only that item, an unknown key is a warning (whether a spec exists or a lane is known is `validate`'s business). `backlog_writes.py` is the runner's own edits: one commit per change (`backlog_updated`, a runner commit), read from the run's `runner_head`, refused if the work tree's copy differs. `backlog_import.py` is `agentflow backlog import`: builds the first `backlog.yml` from a deprecated `capability_map` or `specs` pack and the Board's local cards (never over an existing file, never commits). `claim_sync.py` joins `claims.py` to a run: the claim at `pipeline.start` (a refused start leaves no run) placed by `place` (on the work item for Azure Boards, else a git ref), `sync` at each phase and status change, release at the end or after a merge. |
| **Work intake** | `work_source.py`, `module_queue.py`, `backlog.py`, `backlog_cards.py`, `backlog_edits.py`, `synced_issues.py`, `claim_cards.py`, `finished.py` | `next`, `queue`, the dashboard Backlog (its issue cards come from GitHub issues, or from tagged Azure Boards work items through `tracker_azure.py` and `boards_sync.py`), and which modules are done. |
| **Learning** | `signals.py`, `lessons.py`, `scorecard.py`, `retro.py`, `metrics.py` | Signals per run, lessons injected into prompts, before/after effects, baseline scorecard, retro PRs. |
| **Views** | `views.py`, `activity.py`, `sessions.py`, `transcripts.py`, `artifacts.py`, `plan_view.py`, `inbox_view.py`, `run_files.py`, `verification.py` | Pure or read-only passes over events and git for the CLI and dashboard. |
| **Setup** | `detect.py`, `detect_gitlab.py`, `init.py`, `vuln_setup.py`, `doctor.py` | Read a repo from its base branch, write a sparse pack, check the machine. `detect_gitlab.py` reads the plain jobs of `.gitlab-ci.yml` into gates. `vuln_setup.py` is the pure rule for the vuln keys `init` writes and what it says when `vuln.sync` stays off. |
| | `user_seed.py` | Creates the user config once, when nothing is at its path: `init` (after the pack is written) and single-repository `doctor` (once its pack loads) call it. `workspace.roots` is the checkout's parent folder, or the file holds only comments when no entry can name it; the write is `safeio.write_new` at mode `0600` plus the `platform_compat` seam, it removes the folders it made when the write fails, and it never raises. `root_entry` and `render` are pure; `seed` is the only function that touches the file system. |
| **Workspace** | `repo_set.py` | Resolves the user's `workspace.roots`, `repos` and `exclude` into repositories (main checkout, `live` or `not_set_up`). A scan reads directory names and whether `.git` and `.agentflow/config.yaml` exist, and nothing inside a repository; its one subprocess is the `git rev-parse --git-common-dir` of `pack.checkout_root`. The CLI's `--all` `chdir`s into each one and calls the command's own function. |
| | `repo_context.py` | One repository as the dashboard serves it: checkout, pack and state (`live`, `not_set_up`, `missing`, `error`) together, so a request uses one repository's `repo`, `cfg` and `config` and never a mix. `reconcile` is the pure rescan that turns a `RepoSet` into the next map (a broken repository becomes an `error` context and never costs the others their place), `settle_dirs` refuses a runs dir a context may not use, `plan_start` decides what `agentflow dashboard` serves. A context carries a config stamp (the SHA-256 of the pack file and of the user file), and its config is loaded again when the stamp changes. `dashboard.py` checks the stamp before each request and each background round, so a hand edit takes effect on the next refresh. Starts no server or thread. |
| | `workspace_view.py` | The workspace's merged Inbox and Agents: `tagged_inbox`/`tagged_agents` put the repository id on every row, `merged_inbox`/`merged_agents` read each usable repository in turn, guarded one by one (a raising read becomes an `errors` line). No request value reaches it. |
| **Folder browser** | `folders.py` | The Settings page's folder listing: one level of folder names under the user's home folder, each with what it finds (repository, pack), and never a walk into a repository. |
| | `dashboard_profile.py` | `AGENTFLOW_DASHBOARD_PROFILE=<file>`: `_bring_up` runs the loops and `serve_forever` inside `profiling(profile_path())`, one process-wide `cProfile.Profile` (it records every thread on Python 3.12+) that `write_stats` dumps through a temp file and `os.replace` after the server stops. A failure costs one stderr line; it never deletes a folder or follows a symlink at the path. |
| | `dashboard_power.py` | The battery slowdown: `DashboardServer.battery` is a `BatteryFlag` that reads nothing until `_bring_up` starts one `watch` thread, which calls `power_status.read_status()` at once and then every 60 s (it ends with `stopping`). While `source == "battery"`, `scaled()` doubles the SSE poll, the 60 s `_refresh_loop` wait and `/api/info`'s `board_refresh_s`; ping, quiet and reminder timings don't change. |
| | `dashboard_ui/folder_picker.js` | The browser dialog and the path-list rows of `workspace.roots`, `repos` and `exclude`; it sets every name as text and reads only `GET /api/user-config/folders`. |
| **Knowledge graph** | `graph_model.py` | The vocabulary: node and edge kinds, the `Facts` an extractor returns and `check_facts`, which distrusts them. The worker imports it, so it is stdlib only. |
| | `graph_schema.py` | K9e: the worker's reader for the `schema` language (SQL migrations, `*.prisma`, Laravel migrations) and, called by the C# walker, EF Core `*ModelSnapshot.cs` (`extract`, `snapshot`). One linear scanner, no pattern that can backtrack without limit, statements and nesting bounded (`SCHEMA_STATEMENT_MAX`, `SCHEMA_DEPTH_MAX`), only names kept. It gives `Table` and `ForeignKey` facts and imports nothing but `graph_model`. Migrations are read as a union. |
| | `graph_ignore.py` | A pure `.gitignore` matcher with no regular expression and a per-path work budget; also holds `graph.exclude`. |
| | `graph_select.py` | One verdict per tracked path (`indexed`, `ignored`, `secret`, `vendored`, `excluded`, `symlink`, `submodule`, `unparsed`) and the language to parse it as. |
| | `graph_python.py`, `graph_bind_python.py`, `graph_markdown.py`, `graph_manifest.py` | Extractors that return facts from `ast` (with calls, receiver types and binds for Python, K9c-py; `graph_bind_python.py` reads annotation names and the Python adapter rows), Markdown and the manifests: `pyproject.toml`, `requirements*.txt`, `package.json`, `go.mod`, `*.csproj`, `Directory.Packages.props`, `pom.xml` and Gradle files. They run in the worker and import nothing but `graph_model` (and `graph_xml`). |
| | `graph_xml.py` | A stdlib `expat` reader for `.csproj`, props and `pom.xml`: a document with a DTD gives no facts, and element depth and count are capped. Used by `graph_manifest`. |
| | `graph_yaml.py` | Pure: a reader for the block style of YAML only, for OpenAPI. One pass over the lines with an indent stack, never a tree; it reports only the paths its caller wants, and an anchor, alias, tag, flow collection or block scalar on them is a counted note, never followed. |
| | `graph_openapi.py` | The OpenAPI 3 and Swagger 2 extractor (YAML through `graph_yaml`, JSON through `json`): one `http` route per path and method, with its operationId, summary and line, and the servers' shared path prefix. No `$ref` is followed and no host is kept. It runs in the worker. |
| | `graph_proto.py` | The proto extractor: a capped tokenizer and a one-pass reader of `package`, imports, messages, enums, services and `rpc` routes, and of the qualified types a file names. No `import` is opened. It runs in the worker. |
| | `graph_http.py` | Pure: K3c's HTTP rules, shared by the worker and the engine. The token rule (a literal segment that could be a secret becomes `:`), a route's and a call's path as a key template (a call's scheme, authority, leading hole, query and fragment dropped), the prefix join, the `httpseg:` keys and `match`, the suffix join of a call to a route (2 segments, one equal literal, `ANY`, at most `ROUTES_PER_CALL`). It imports only the stdlib and `graph_model`. |
| | `graph_http_python.py`, `graph_http_script.py`, `graph_http_csharp.py`, `graph_http_java.py`, `graph_http_go.py` | The HTTP readers, one per language, each called by its walker in the worker: routes from FastAPI, Flask and Django `urls.py` (same-file `include` only), NestJS, ASP.NET Core and Spring attributes and decorators (a prefix only from the same file), and calls from the client libraries, the test clients and the declarative clients (Feign, `@HttpExchange`, Refit; Go has calls only). A path is read only from literals, template literals, f-strings, interpolated strings, `Sprintf` and capped concatenations, never evaluated; every list is bounded before it is read, and what is dropped is a counted note. K9d gives the C# and the script readers the gRPC facts: a call through a generated client (or a NestJS `ClientGrpc` service, or a `@grpc/grpc-js` client) is a `Call` of kind `grpc`, and a class extending the generated base or a `@GrpcMethod` method is the handler of a code `rpc` route. |
| | `graph_coarse.py` | The `coarse` extractor: top-level definitions, and for the five tree-sitter languages import lines, from anchored per-line patterns. It is the fallback when a grammar is missing and the only reader of Kotlin, Rust, Ruby, PHP, Swift, Scala, C and C++. |
| | `graph_syntax.py` | The tree-sitter extractor: the dispatch to each language's walker, and the TypeScript, TSX and JavaScript walker. Only the worker imports it: under the locked `uv` mode it loads the grammars, and in the stdlib mode, which has none, `available()` is `{}`. |
| | `graph_syntax_base.py` | The helpers every tree-sitter walker shares: node text, line clamping, notes, doc comments and the signature with annotations and values written over. |
| | `graph_syntax_java.py`, `graph_syntax_csharp.py`, `graph_syntax_go.py` | One walker per language, since the three grammars share no node names. Each returns definitions, imports, exports, references and the package. |
| | `graph_bind.py` | Pure data and rules K9a's readers and the resolver share: the language-keyed library name tables (`REGISTER`, `HANDLER_BASES`, `ENTITY_CONTAINERS`, `ENTITY_SETS`: a library is one row away), the ranking that merges the `how` of two refs to one name (`HOW_RANK`, `merge_how`) and `is_abstract_type`. It imports nothing at all. K9d adds the message tables (`MSG_*`: the library gates, consumer bases, registering and publishing calls, per language) and the gRPC tables (`GRPC_*`: gate namespaces and modules, the generated client and base suffixes, the decorators and getters). |
| | `graph_msg_csharp.py`, `graph_msg_script.py` | K9d's message readers, one per language family, each called by its walker in the worker: a consumer is a `msg` route keyed `msg:<name>` (`IConsumer<T>`, `IHandleMessages<T>`, a registered processor or subscription, `@EventPattern`/`@MessagePattern`), a publish or send is a `Call` of kind `msg`. A name is a literal (a URL or ARN keeps its last segment) or `type:<Name>`, checked against `MSG_NAME` and `graph_http.token_shaped`; a library's rows are read only in a file that imports it (`graph_bind.MSG_GATES`, `MSG_MODULES`), every list is bounded before it is read, and a dropped name is a counted note. |
| | `graph_gateway.py` | K9d-topology's `envoy` extractor, a stdlib reader the worker offers in both its modes, for a file chosen by name (`envoy*` or `*.envoy.*`, `.yaml`, `.yml`, `.json`): each route's `match` (`prefix`, `path`, `path_separated_prefix`), literal `cluster` and `prefix_rewrite` become an `Endpoint` fact (`graph_yaml.scan` or `json.loads`, bounded depth and items); addresses, ports, domains, TLS and every other filter are never read, and a regex, weighted cluster, redirect, `rds` or flow-style route is only counted as a note. Resolved into a `route` node keyed `gw:<match>:<prefix>`. |
| | `graph_topology.py` | Pure (K9d-topology): `resolve` maps a gateway cluster name to exactly one repository label by tokens, and `propose` makes the `name` and `gateway` proposals of undeclared pairs (`proposal_id`, evidence capped, unmatched names listed). The relink stores them in the links file's optional `proposals` tables; `graph links propose` and `confirm` read them, and a run's pinned copy has none. |
| | `graph_bind_csharp.py` | The C# wires, called by the walker in the worker: `register` (dependency injection), `handles` (MediatR handler classes) and `entity` (EF Core sets of a `DbContext`), gated by the names in `graph_bind`'s tables and never by the shape of a call; every list is bounded before it is read, and what is dropped is a counted `wires_skipped`. |
| | `graph_pages_csharp.py` | The C# MVC reader, called by the walker: `Convention`s (`MapControllerRoute` and kin), the `Action`s of controllers (a method with no route template), `View(...)` wires, and the pure expansion of an action through a convention into a path (`expand_convention`, `view_paths`, `controller_paths`). |
| | `graph_razor.py` | The `razor` extractor, a stdlib reader the worker offers in both its modes: a `.cshtml` or `.razor` file's directives (`@page`, `@model`, `@inject`, `@using`, `@namespace`) and `asp-action`/`asp-page` literals, one anchored pattern per line, never markup. Its facts pass `check_facts` like any other language's. |
| | `graph_screens.py` | TypeScript and JavaScript screens, called by the walker in the worker: Next.js pages (from the file's path), React Router, Angular and Vue route tables, each read only in a file that imports its module, as `screen` routes with their component as handler. Every list is read through `SCAN` with an explicit stack, tables nest at most `SCREEN_DEPTH` levels, and a path built any other way is a counted `routes_skipped`. |
| | `graph_bind_script.py` | The TypeScript and JavaScript wires, called by the walker in the worker: `register` (NestJS `providers`), `handles` (CQRS handler classes) and `entity` (TypeORM, Mongoose and Sequelize), each gated by an import from the library's own modules (`graph_bind.gated`), never by the shape of code; every list is bounded before it is read, and what is dropped is a counted `wires_skipped`. |
| | `graph_worker.py` | The parser process: a `uv` script with six pinned packages and a hash lock (`graph_worker.py.lock`). It reads one file's bytes at a time and answers with JSON. |
| | `graph_parse.py` | The engine's side of the worker: starts and limits the child, falls back to the stdlib mode, and checks every reply with `check_facts`. |
| | `graph_resolve.py` | The facade. Pure: turns one file's facts into nodes and edges, and names the keys a file provides and wants (`provided`, `wanted`, `derived_keys`, `derived_wants`; `path:`, `py:` and `pkg:` are its own). `resolve` runs the families' passes over a `_FileEdges` builder. Edges made from coarse facts are all `heuristic`. The only one of these modules the rest of the engine imports. |
| | `graph_resolve_core.py` | `Index`, the provider choice, the `MAX_LOOKUPS` budget, the edge rules (`_FileEdges`) and the key helpers shared by the families; imports none of the others. |
| | `graph_resolve_jvm.py` | Java and C#: `ns:` and `type:` keys, `TypeScope`, and the `inherits`, `calls`, `binds` and `stores` edges. |
| | `graph_resolve_go.py` | Go: `godir:` and `def:go:` keys, import targets and references by directory. |
| | `graph_resolve_domain.py` | Tables and entities: the table, model and entity keys and the edges between tables, models and entities. |
| | `graph_resolve_razor.py` | Views and Razor files: `renders`, and a Razor file's `references`, `handled_by` and `calls`. |
| | `graph_resolve_routes.py` | `http:`, `httpseg:`, `grpc:` and `msg:` keys; constants and wrappers (`resolved_calls`); MVC conventions; calls matched to routes with `graph_http.match` (`heuristic`, at most `ROUTES_PER_CALL`); the K9d message and gRPC wants (`graph_model.MSG_WANT`, `GRPC_WANT`) and handler edges; `handled_by`. A contract's operations and RPCs, and a route in code, are `route` nodes. |
| | `graph_resolve_script.py` | TypeScript, JavaScript and Python (K9c-py): import plans, `ScriptScope`, the capped name fallback, and the `calls`, `binds`, `stores` and `handled_by` edges. |
| | `graph_store.py` | The SQLite store (`<state dir>/graph/graph.sqlite`), built as a copy and swapped in by rename: tables, FTS5 search, `neighbours`, and for the links the bounded `offer`, `ask`, `link_digest` and `importers` reads. Every value is a bound parameter. |
| | `graph_git.py` | The reads from git: a commit's tree, the difference of two commits and blobs by id, hardened and never touching a remote or a working tree. |
| | `graph_build.py` | `build`: the delta over the last snapshot (change list, `.gitignore`, facts, resolution), parsing only changed blobs, under `build.lock`. |
| | `graph_index_version.py` | The index's own version: a hash of the modules that build it. A store under another hash is judged again. A module a hashed one imports directly is listed as hashed or unrelated, and a test checks it. |
| | `graph_report.py` | Pure: the text and JSON views of `agentflow graph build`, `status`, `query`, `show`, `why`, `impact`, `flow` (the ASCII outline) and `card`, and the relink and links lines of `build --all` and `status --all`. Answer and `model`-trust text is printed only inside a marked data block, and a model-written id or option outside it through a safe-label rule. |
| | `graph_backlog.py` | Pure: `backlog.yml` and `.agentflow/lessons.md` (blobs at the indexed commit) into `item` and `lesson` nodes, `depends_on`, `specifies` and `implements` edges. `human` trust; parsed in the engine process. |
| | `graph_runs.py` | Pure: one terminal run's events into `run`, `answer` (`human` or `model`) and `pr` nodes and their edges, plus the size-capped, no-symlink readers of a run's `state.json` and log. |
| | `graph_pin.py` | At a run's start, builds the live store at the fork commit under `graph.build_timeout_s` and copies it to `<run dir>/graph.sqlite`, the run's snapshot for life; releases it at a terminal status, cancel or archive. Fails open (`graph_stale`). `env_snapshot` checks `AGENTFLOW_GRAPH_SNAPSHOT` for the CLI. With `workspace.graph` on, it also relinks this repository under the same deadline and pins its rows to `<run dir>/links.sqlite` (`graph_pinned.links`). |
| | `context_pack.py` | Pure: seeds and a bounded subgraph into the ranked, capped `## Where to look` pointer lines. No model text, no answer or PR line, an unsafe name drops its line. |
| | `graph_lane.py` | Executor mixin: which steps get the pack (`takes_context`), the subgraph read from the pinned snapshot, the `{context}` and `{graph_cmd}` values, `context_injected` and `memory_truncated`. With pinned links, the "Used outside this repository" group for the `plan` and review steps (`takes_impact`, `impact_block`). |
| | `precedent.py` / `precedent_lane.py` | K4 (observe mode). The pure rules (candidates from a pinned snapshot's `decision` and human `answer` nodes, the checks of a model's proposal in `REASONS` order, the inbox lines, the event rules `held`/`reusable`/`agreements`, the citation rule) and the `Executor` mixin that retrieves, runs the read-only precedent session and records `precedent_found`, at both raise sites. `autonomy.runner_settles` keeps a set with an accepted precedent for a human. |
| | `graph_link.py` | Pure: one repository's offer (its packages and module keys) and another's ask (its dependencies and unresolved imports, with lines) into link rows. A module links only through a package dependency, a proto file through its own import or qualified type (grain `proto`), an HTTP call to a route through `match` only for a pair a `workspace.calls` line declares (grain `http`, always `heuristic`), a gRPC call to a `grpc:` route (grain `grpc`, step 6) and a published message to a subscriber's `msg:` route (grain `message`, step 7, a `msg:type:` row only through a shared package: the `shared_types` its caller hands over), both only for a declared pair (K9d; the keyword is `declared`), a repository never links itself, and the rows are capped per pair. |
| | `graph_links.py` | The workspace's `links.sqlite` (`<state root>/graph/`, and a run's pinned copy beside its snapshot): load (read-only, hardened, every value checked, capped), save (a copy swapped in by rename, `0600`), `locked`, and `slice_for` a provider. |
| | `graph_workspace.py` | Which repositories of the user's workspace are indexed and linked (`workspace.graph`, the fail-closed `graph.share` reader), their build settings (`settings_for`, the engine's for a repository with no pack), and `relink`: each sibling store opened as hostile input (a store another member's or inside a checkout is refused), pairs joined again only when a digest moved or the pair's `workspace.calls` gate changed (a declared pair is joined again at every relink, in two passes: the shared types of third members, then the declared pair's rows). It resolves the user's `workspace.calls` lines against the members (`call_lines`, `call_pairs`). K9d's `siblings(here)` is the opener a flow walk passes to `graph_walk.flow` outside a run: a lazy, deadline-bounded (`SIBLINGS_DEADLINE_S`) reader of a linked member's store, opened as hostile input like the relink's, or None. |
| | `graph_refresh.py` / `graph_refresh_run.py` | K9w, keeps the workspace's indexes current in the background (user `workspace.graph` on and `workspace.graph_refresh: auto`). `graph_refresh.py` is pure: the budget, the due order and the status record, whose parser treats the file as untrusted. `graph_refresh_run.py` is the pass: a machine-wide lock, one `git rev-parse` per repository (`graph_git.base_commit`), at most two delta builds, one relink if anything was built, and `refresh.json` and `refresh.log` beside `links.sqlite`. It never downloads, fetches, writes in a checkout or runs inside a run; a detached child that the dashboard (once a minute) and each `agentflow queue` tick start. |
| | `graph_paths_csharp.py`, `graph_paths_script.py` | Issue-145: the worker's reader of a call's path argument, for C# and for TypeScript/JavaScript. `constants` finds the path or URL constants (`const string`, `static readonly string`; module-level `const`, object-literal members to `MEMBER_DEPTH`, `static readonly`), `argument` reads one argument as a `Path` of parts (literal text, holes, constant references, a helper call) and whether it is pending (the constant may sit in another file), and `Scope` is what a body binds (parameters and once-bound locals). Never evaluates or imports anything; an explicit stack, no recursion. `graph_resolve_routes.resolved_calls` finishes pending paths from the index. |
| | `graph_impact.py` | Pure: changed paths, the store's importers and the pinned or live rows into `graph impact`'s three groups (used here, used outside, and the HTTP and gRPC routes in the changed paths); `safe_row`, `row_text`, the safe `label` (`repo-<8 hex>` otherwise) and the PR section's `ready_command`. |
| | `graph_walk.py` | K6's reads of the live store, as data: `resolve` (a target looked up, never opened: `Target`, `Missing` or `Ambiguous`) and the four walks `module`, `flow`, `trace` and `repos`, each returning a `Subgraph` (nodes with a layer, edges, the `Indexed` commit and date, a hard stop at `HARD_STOP` times the cap). It draws nothing; a flow's `link` nodes come from the already gated links, only the eight checked values of a row. K9b's `flow` walks `out` (from a route's handler through `calls`, `stores`, `renders`, `binds` and walk-only `call` nodes) or `in` (the same edges backwards, a route is a stop), with the walk-time handler and `references` steps for a language with no call facts (`fallback`), `tests` and `why` pointers, and the cap applied in the walk (`more`, `cut`); `handlers` and `owner` are the rules `graph_card.py` shares. K9d's `flow` also walks `grpc` and `msg` call nodes (id `<want key>@<path>:<line>`) and, given an opener, continues `out` across a declared pair's row into the provider's store (one budget across repositories, at most `SIBLINGS_MAX` stores, a `DNode.repo` label on each sibling node); without one (in a run) it keeps K9b's terminal `link` nodes. K9e adds `domain` (the entities, `table` and `state` nodes with their `has` edges, the target's code and entry points joined by view-only `reaches` edges, and `DNode.source`) and a collapsing `module` (`dir` nodes, `expand`, at most `EXPAND_MAX`, with the cut made in the walk and counted per cluster in `Subgraph.dropped`); a `module` call with no collapse is unchanged. |
| | `graph_card.py` | K9b: `card(conn, label)`, the repository on one page read from the store: entry points (route nodes by key family, grouped by the type holding the handler, each with the count of tests that reach it), entities (`stores` targets with doc pointers), packages and the tests count, every list capped and sorted, with no clock but the index's own date. `graph_report.card_lines` and `card_json` print it. K9b-ctx puts it in a run's prompt: `graph_lane._pick` builds the card block (define and plan steps and their doubt reviews), the entry-point block (every step that takes the pack) and "Reached from" (review steps outside define and plan) in their own `try`, and `context_pack.card_block`, `entry_block` and `reach_block` fit them to 5/16 of `memory.context_max_tokens` for the card and 5/16 for the entry points and "Reached from" together, less the cost of the longer ask line and the blank lines (it gets what the entry points left; K2's lines keep at least 6/16) for `select(..., blocks=)`; a failed block is one `graph_stale` with a fixed reason, and a prompt with no block is K2's byte for byte. |
| | `graph_diagram.py` | Pure: a `Subgraph` into a `Diagram` (`build`: the 60-node cap with the "and N more" node, ids `n0…`, layer and order by one barycentre pass), its Mermaid text (`mermaid`: two `%%` header lines, no `click`, no style, no HTML) and its JSON (`as_json`). `clean` is the one label cleaner: ASCII only, `"`, `#`, `<`, brackets and the rest become `_`. |
| | `graph_view.py` | The dashboard's reads of a diagram: `diagram` (`/api/graph`, params checked first, 400/404/409 with an engine-text message; K9v adds `view=neighbours`, K9e `view=domain`, `expand` and `why`, with the whole-repository `module` when no target is sent), `node` (`/api/graph/node`), `card` (`/api/graph/card`), `choices` (`/api/graph/choices`) and `run_trace` (a run's page, from the live store, with its note), and the `graph` key of `/api/info`. It opens the store per request and writes nothing; only the `repos` list opens a linked member's store, read-only, for aggregate counts. |
| | `graph_choices.py` | K9v, pure: `choices(name, stores, links, members)` builds the pickers' lists (`repos`, `dirs`, `entries`, `targets`, and K9e's `entities`) as grouped, cleaned rows capped at 200 with a `more` count. It reads no file and no clock; the caller passes the open stores and the gated links. Issue-148 adds `role(agg, imported)`, the fixed rule behind a repository's `role` attr, and `graph_walk.link_unit` gives the distinct per-grain link counts of a `repos` edge. |
| | `ask.py` | Pure (K7): the question's limits (`check_question`, `question_sha`), `parse_claims` over the session's untrusted `signals.claims`, `check_claims` (each cited id resolved through a lookup on the pinned copy; a claim with any bad citation is dropped whole, with one reason), and the text and `--json` renderers. Dropped text is never rendered. |
| | `ask_run.py` | `agentflow ask`: the one-at-a-time lock, `refusal` (every reason an ask does not start, before anything is created), then one metered read-only `review` session over a pinned copy of the store (`graph_pin.pin_copy`) in a detached worktree at its commit. It compares the git and tree state after, checks the claims against the same copy, prints, and ends the `ask` engine pipeline record terminal on every path (`retro.py`'s lock and signal pattern). |
| | `graph_mcp.py` | `agentflow graph mcp`: a stdlib JSON-RPC 2.0 server on stdio, pinned to MCP revision 2025-11-25. `TOOLS` is eight read-only tools (six from K8, `graph_flow` and `graph_card` from K9b); `check_arguments` turns a call's arguments into the `Namespace` the CLI parser would build (reusing its validators), and `call_tool` runs `graph_cli.cmd_graph` with stdout captured, so a tool's text is the CLI's `--json` output (`format: outline`, the default of the two new tools, is the CLI's text cut at `REPLY_MAX_LINES`). `repo` reads an indexed sibling's store through `graph_cli.GraphAt` with no pack (`resolve_repo`: a member whose `graph.share` is not `none`, else one fixed refusal text). `serve` reads one line at a time, never stops on a fault and writes only protocol messages to stdout. |

`Executor` combines the step lifecycle with every lane behaviour through mixins:

```python
class Executor(BugEvalLane, StepControl, FeatureLane, WaveLane, SyncLane, CILane, CIQueueLane, FindingIssueLane,
               SizingLane, RouteLane, GovernorLane, HostLane, GraphLane, PrecedentLane, ProofLane, PinLane): ...
```

---

## 6. The workflow

### 6.1 Phases, lanes and steps

`defaults/config.yaml` defines **one** workflow. A **lane** (`feature`, `bug`; `eval` and `design` exist only in the `python` fixture pack) selects which steps of it run. A phase in which no step runs for the lane is skipped.

The diagram shows the **engine's default** workflow. A pack that writes the `steps` of any phase replaces the whole workflow (`layers.py`), so steps are never merged with the defaults. This repository's pack does so:

- `define` adds an `idea` group (grilling, used only when no spec exists) and a `contracts` step (`api-and-interface-design`).
- `review` adds a `security_review` step, run when `security_path` holds and required by the pack's `security_reviewed` obligation.
- It has no automated doubt review: `spec_review`, `spec_reconcile`, `plan_review` and `plan_reconcile` are absent, so the spec and the plan go straight to the human approval. Instead, on a security path, `plan`'s approval note offers `doubt-driven-development` for the human to run. The runner never runs it.

Use `agentflow config show --effective phases`, or `agentflow explain <lane> --module <id>`, to see what a given pack runs.

A step's agent can differ from its phase's. `step_agent.py`'s `step_agent(cfg, phase, step)` is `step.agent`, else the phase's `agent`, else `defaults.agent`, and every place that picks an agent calls it. Only a read-only `role: review` step may set it (`validate` enforces that). If that agent is disabled, not installed, ends with no valid result or times out, `cross_review_lane.py` records `review_agent_fallback` and runs the step once, in a fresh session, on the phase's own agent. `cross_review.py` turns the run's events into the PR's "Review" section and the approval page's lead line (`cross-model` or `single-model`).

```mermaid
flowchart LR
    subgraph define["define (needs approval)"]
        d1["debug (bug)"]
        d2["draft spec"]
        d3["grill open questions<br/>⟲ until none, max 2"]
        d4["spec_review (doubt)<br/>⇄ spec_reconcile"]
    end
    subgraph plan["plan (needs approval)"]
        p1["plan"]
        p2["plan_review (doubt)<br/>⇄ plan_reconcile"]
    end
    subgraph build["build (auto)"]
        b0["setup gate"]
        b1["foreach plan_task<br/>implement → gates → fix loop<br/>→ task review → commit"]
        b2["regression_test: expect red (bug)"]
        b3["fix: expect green (bug)"]
    end
    subgraph verify["verify (auto)"]
        v1["gates first → verify session<br/>→ fix loop"]
    end
    subgraph review["review (auto)"]
        r1["branch_review"]
        r2["refine round:<br/>plan_fixes → fix_findings"]
    end
    subgraph ship["ship (auto)"]
        s1["finish: sync origin/fork_from,<br/>conformance, push, draft PR"]
        s2["ci: watch, fix, mark ready"]
    end

    define --> plan --> build --> verify --> review --> ship
    r1 -. blocking findings .-> r2 -.-> r1
```

| Lane | Path through the workflow |
|---|---|
| `feature` | draft spec → grill → doubt review → **human approves spec** → plan → doubt review → **human approves plan** → build each task → verify → review → ship |
| `bug` | debug (root cause) → **human approves** → failing regression test (`expect: red`) → fix (`expect: green`) → verify → review → ship |

A phase is skipped when its `skip_if` holds (for example, `plan` is skipped when a plan with unticked tasks already exists, and `build` is skipped when every task is ticked). Steps are gated by `when` / `unless` **conditions**, which `conditions.py` evaluates from files and git. A condition that comes out unknown follows its `on_unknown` setting: `false`, `ask_human`, or one `mechanical` agent call.

Use `agentflow explain <lane> --module <id>` to see exactly what a lane would run, with no agent calls. Its output for every lane of the `python` fixture pack is pinned by golden files (`tests/fixtures/explain/*.txt`) that must never change.

### 6.2 The phase loop (`pipeline._Loop`)

`run_cli`'s `cmd_run` starts a run with `pipeline.start` and `advance`, and every command that continues one after a human acts (`answer`, `approve`, `reject`, `resume`, `retry`) goes through `run_cli._continue`, which ends in `advance` (or, for a `pr_sync` record, `pr_sync_run.resume_record`).

Host switches bracket the loop. `pipeline.start` asks `integrations.verdict` before a claim, branch, worktree or run directory exists: a repository whose host is off, or that needs an Azure DevOps, GitHub Enterprise or GitLab connection it lacks, is parked (refused with one fixed line; `run` exits 2, `queue` skips it, the dashboard's Start answers 409). A GitLab repository with a connection runs, up to a merge request that is ready, or merged for a lane `ci.auto_merge` lists (the `ci` step watches its pipeline and fixes failures), and a start with `--issue` is refused there. Inside a run, before each step (an agent session, a gate set, `finish`, `ci`) and before triage, `host_lane` checks the recorded host pair against the live switches and holds the run as `run_held` (`reason: host_disabled`) until the host is on (a GitHub Enterprise or GitLab run whose connection was removed is held with `cause: no_connection`); the check sits before the run-cap slot, so a held run holds no machine-wide slot. A cancel, archive or end that would write to an off host records `host_write_pending`, and the sweep `integrations_run.settle_pending` (dashboard refresh, each `queue` tick) does it once the host is on.

```mermaid
stateDiagram-v2
    [*] --> Reload: before each phase
    Reload --> SkipCheck: re-read pack (config_reloaded / config_reload_skipped)
    SkipCheck --> Skipped: skip_if holds, or no step ran
    SkipCheck --> RunSteps: phase_started
    RunSteps --> Stopped: stop the runner cannot settle
    RunSteps --> Settle
    Stopped --> Resolver: phase has resolve: true
    Resolver --> RunSteps: resolved
    Resolver --> HumanInbox: unresolved
    Settle --> Reconcile: doubt review found critical/high/medium
    Reconcile --> Settle: reconcile step + review run again
    Settle --> Refine: blocks_on_findings (auto phase)
    Refine --> Settle: refine round, up to finding_rounds
    Settle --> AwaitApproval: needs_approval: true
    Settle --> Approved: auto phase, nothing blocking
    AwaitApproval --> Approved: human approve
    AwaitApproval --> Refine: human reject with note
    Approved --> Handoff: write handoff.md
    Handoff --> [*]: next phase, or end at --to
    Skipped --> [*]
    HumanInbox --> [*]: run stops, resume later
```

- **A run's gates match its work tree.** For a run on the repository's pack, `gates` and `gate_sets` come from the pack committed at the last `main` commit the run took in (`config_trust.taken_sha`: a merge in progress, else the last `base_synced`, `auto_merge_synced` or `commits_accepted` target, else the fork commit), read through git. A merge target not on `origin/<fork_from>` doesn't count, because a half-done merge is read from `MERGE_HEAD`, which a session can write. `_Loop.__init__` and `reload` pin them, and `sync_lane.run_sync` moves to the merged commit's before it checks the merge (`config_trust.take_gates`). A config that a resume had to cut down, or whose reload was skipped only for its gates (`config_trust.reload_config`), is kept as `Config.unfitted`, and `take_gates` fits that one, so the next merge brings back what was left out. It changes the live `Phase` and `Step` objects in place, `run_steps` walks a restored step, and a merged pack that doesn't load, or a sync step that lost its `sync`, is a `blocked` stop. Every other setting is the main checkout's. A name the pinned gates lack skips a reload; on a resume or a merge (`config_trust.pin_and_fit`), only that reference is replaced by what the committed step names, or left out (a `review`, `fix` or `sync` session is never left ungated); a `vuln.probe` they lack becomes the committed pack's probe, or none (then `vuln.sync` is off too); and no other setting comes from the old pack; a config that still does not validate stops the run. A commit with no pack, and a `--config` run, keep the file's gates.
- `needs_approval: true` phases (`define`, `plan`) always stop for a human at `<phase>_approved`.
- Auto phases are approved by the runner once their `blocks_on_findings` steps report nothing blocking. Blocking findings open refine rounds, up to `autonomy.finding_rounds`, after which the phase goes to a human.
- A human `pause` or `cancel` is honoured **before every step**, so a live agent always finishes its current step first.

### 6.3 One agent step (`lanes.Executor.run_agent_step`)

```mermaid
sequenceDiagram
    autonumber
    participant R as Runner (Executor)
    participant W as Workspace
    participant A as Agent CLI
    participant G as Gates
    participant Gu as Guards
    participant Git as gitops
    participant E as events.jsonl

    R->>R: budget check (soft: notify, hard: stop)
    R->>R: model + effort (sizer session or effort.default)
    R->>R: build prompt (template + placeholders + lessons + context pack) and run brief
    R->>W: prepare inputs (task.md, handoff.md, results/*.json …)
    R->>E: agent_started (session, pinned brief)
    R->>A: claude -p … --append-system-prompt-file brief
    A-->>W: out/{step}.json (result) + progress.md
    A-->>R: stream-json (turns, cost, usage)
    R->>E: agent_exited, spend, permission_denied…
    R->>Gu: diff vs snapshot: forbidden paths? HEAD moved? user-only skill?
    alt guard violation
        R->>E: guard_violation → stop for a human
    end
    R->>W: take_result (copy into run dir, then parse)
    R->>G: run the step's gates (the log streams to a file under gates/, gate_started names the gate for status)
    alt a gate timed out
        R->>G: wait for other runs' full-tier gates (gate_registry), run it once more, else stop gate_timeout
    end
    alt gates fail
        R->>G: affected tier on the failed tests first (gate_report), the full set only when that passes
        R->>A: resume same session with gate output (fix loop, up to fix_attempts, at most two full runs of a gate with affected)
    end
    opt context above rollover_pct
        R->>A: fresh session with handoff (max_rollovers, then human)
    end
    R->>Git: commit (runner only, on recorded HEAD, checked trailers)
    R->>E: step_committed, step_finished
```

Everything needed to continue is in the event log, so a new `Executor` can **resume** a step's recorded session after a crash, a `pause`, or a usage-limit wait.

**Skips and `needs` (issue-306).** At the affected tier, a gate with `inputs` and no `affected` command is skipped when no changed path matches them; a `setup` gate never is, and the full tier runs it. A gate that runs pulls in the gates it `needs` (and theirs), ordered before it and run at the full tier. A needed gate is not run again when its last run that wasn't skipped is the pass that can be reused (`gate_select.py`).

### 6.4 The feature lane's build phase

- `foreach: plan_task` walks the plan's `- [ ]` tasks. Each task gets an implementer session, its `build` gate set with a fix loop, then a fresh **task review** session. Blocking findings reopen the implementer's session with the `review_feedback` skill.
- `batch` groups up to 3 small tasks (≤ 3 files) into one session. `carry.py` decides when a task may resume the previous task's session.
- For a small plan (`plan_is_small`, ≤ 3 tasks), a single shared session runs `executing-plans` inline, without per-task review.
- Each task commit ticks its checkbox in the plan, so `plan_done` (and `build_done`) can be evaluated from git.

### 6.5 Ship

```mermaid
flowchart LR
    F1["finish"] --> F2["merge origin/fork_from<br/>(sync session on conflict,<br/>affected verify gates)"]
    F2 --> LR["late review of what<br/>an agent changed"]
    LR -->|open findings| LS["filed, carried or<br/>review_unresolved → human"]
    LR --> F3["conformance audit<br/>on the tree to be pushed"]
    F3 -->|block mode, miss| Stop["conformance_failed → human"]
    F3 --> F4["push by sha (never --force)<br/>open draft PR"]
    F4 --> C1["ci: poll checks"]
    C1 -->|failure| C2["ci_fix session<br/>(.github/workflows/** forbidden)"]
    C2 --> CR["late review,<br/>then push"]
    CR --> C1
    C1 -->|green| CA["audit again if an agent<br/>changed code (stops nothing),<br/>file queued findings"]
    CA --> C3["mark PR ready for review"]
    C3 -->|lane not in ci.auto_merge| Done(["Human reviews and merges"])
    C3 -->|lane in ci.auto_merge| M1{"eligible and<br/>mergeable?"}
    M1 -->|conflicts or base moved| M2["sync_and_push, back to CI"]
    C1 -->|"conflict"| M2
    M2 --> C1
    M1 -->|skip: reason in auto_merge_skipped| Done
    M1 -->|yes| M3["gh pr merge --match-head-commit<br/>(runner only)"]
    M3 -->|refused| MF["merge_failed → human"]
    M3 -->|merged| M4["pr_merged, claim release,<br/>branch delete, comment"]
```

The runner merges **only** for a lane that `ci.auto_merge` lists (default none), inside the `ci` step, after CI passed on the current base and the conformance audit passed (`auto_merge.py` holds the pure rules). Everything else is a skip with a reason (`auto_merge_skipped`): the PR stays ready for a human. The merge is pinned to the pushed sha, never uses `--admin`, `--auto` or `--delete-branch`, and a refusal stops the run as `merge_failed` (a human decides). Without the setting, merging is always a human decision. On GitLab the same doors apply: `_settled_state` waits through `ci_gitlab_lane._settled_on_gitlab`, and `forge_gitlab.merge` reads the project's settings (`gitlab_merge.py`) right before the call, so a misfit or a merge train is a skip (`project_settings`, `merge_train`).

**The late review.** What an agent changes in `ship` (a merge it edited, a final fix, a CI fix, a late fix) is reviewed before the next push, in `run_finish`, in `sync_and_push` (`confirm_mergeable`, the `ci` step's merges, `sync-prs`) and before a CI fix is pushed, with the `review:` entry of the `finish` or `ci` step (`late_review_lane.py`; `confirm_mergeable` uses `finish`'s, the rest `ci`'s). Blocking findings get at most `autonomy.finding_rounds` fix rounds from the step's own fixer; a leftover is filed, carried or a `review_unresolved` stop for a person (always in `sync-prs`, a `vuln` run and on a security path). What a person approves in `sync-prs` goes on the PR as a comment before the push, and a failed comment stops it. `conformance.py` counts a `role: review` step's evidence as stale after an agent change that no clean or approved late review covers.

**The second audit.** Before the `ci` step marks the PR ready, if an agent changed code since the last `conformance_checked` (`late_review.audit_due`), the runner audits again (`conformance.recheck`). It runs no gate and stops nothing, whatever `policy.enforce` says.

**A conflict during the watch.** Each poll first asks whether the PR conflicts with its target (`ci_conflict_lane.py`; a `pr_sync` record skips this). Git decides first: the target is fetched, one already in the pushed head means no conflict whatever the host says, and else `merge_preview.py` merges the two commits. The host's verdict counts as a second opinion, and only for an open PR at the pushed head. A conflict is synced at once through `finish`'s sync, or left (`ci_conflict.py`): no `sync:`, a head the runner can't push over, a conflicted file that is a person's, has no markers or can't be named, or `ci.sync_rounds` conflict syncs used. A left one changes nothing while checks are reported; with none for `ci.appear_min` minutes the sync runs after all, or is a `blocked` stop past the limit. The last question is asked right before the PR is marked ready, after the CI evidence and the dependency review: a left conflict then flags `pr_marked_ready` and notifies once.

**The early CI fix.** The `C1 → C2` edge doesn't wait for every check: a fix session starts once a check has failed, fix rounds are left and that check's log can be read. One push is one round, with at most three sessions, and each failed check is handed over once. A log that can't be read at two polls in a row is recorded as `ci_early_blocked`, once per check and head. Passing, the CI evidence, the dependency review and the auto-merge still need every check to finish (`ci_early.py`, `ci_early_lane.py`).

**After a merge: the worktree cleanup.** With `project.cleanup_worktree_on_merge` on (the default), a run that merged its own PR has its worktree removed at the end of the same turn: `pipeline.advance` calls `worktree_cleanup_run.after_turn` last, after the claim sync, the release after a merge and the run lock, and the check removes the tree only when it is clean and its `HEAD` is on the PR head (`gh` is not read, since the run's `pr_merged` already knows the merge). A tree it keeps is looked at again by the sweep (every 10 minutes, from the dashboard refresh and each `queue` tick), as is a PR a person merged by hand. The branch, `state.json` and the events stay. It covers GitLab merge requests too; when the run's forge or the pack's is a GitLab one, both must be the same, else the run keeps its tree.

**After the run ends: `pr_sync`.** For a lane that `ci.keep_mergeable` lists, `agentflow sync-prs` (and one background pass per `agentflow queue` tick) keeps a finished run's ready PR mergeable. A pass takes the repository's pass lock and skips the PR of a `vuln` run unread (reason `vuln`: its record holds no alert and no triage, so neither the probe nor the pin check could run before a push). It reads each other candidate's GitHub state once; `pr_sync.verdict` skips with a reason (`closed`, `draft`, `branch`, `head_moved`, `declined`, `unknown`, `mergeable`, `waiting`) or says sync. A sync creates one `pr_sync` engine pipeline record: it waits for a slot, fetches the PR branch, checks that `origin/<branch>` is the sha the runner pushed last, adds a detached worktree there, then runs the same sync-and-CI helpers the `ci` step uses (`sync_and_push`, `watch_ci`, fix rounds, a push by sha, never forced). It ends `done` once GitHub reports the PR mergeable, or stops (`blocked`, `ci_failed`, a sync session's stop) for a person: `approve` earns fresh rounds, `retry` continues, `reject` ends the record `cancelled` and later passes skip the PR as `declined`. The worktree is removed whenever the record ends. The record is never a lane and never calls `pipeline.advance`; `pr_sync_run.py` continues it.

---

## 7. Human in the loop and autonomy

A run stops for a human only when the runner can't settle something by itself.

```mermaid
flowchart TB
    Stop["A stop: gate_failed, blocked, step_timeout,<br/>fix_attempts_exhausted, red_test_passes, turn_cap, …"]
    Stop --> Q{"phase has<br/>resolve: true?"}
    Q -->|yes| Res["Resolver session<br/>(autonomy.resolve_kinds budget per kind)"]
    Res -->|settled, facts kept as run facts| Continue["run continues"]
    Res -->|not settled| Inbox
    Q -->|no| Inbox["Inbox item<br/>runs/{run}/inbox/ + notification"]
    Inbox --> H["Human: agentflow answer / approve / reject<br/>or the dashboard Inbox"]
    H --> Resume["agentflow resume (or dashboard)"]
    Resume --> Continue

    Question["Agent asks a question"] --> K{"kind in<br/>human_question_kinds?<br/>(default: boundary)"}
    K -->|no, has recommended answer| Auto["runner takes the recommendation"]
    K -->|yes| Inbox
```

**Precedents** (`precedent.py`, `precedent_lane.py`, K4): with `autonomy.precedent: observe`, a raise of questions first looks in the run's pinned graph snapshot for an earlier human decision. A read-only session proposes at most one candidate and option per question, `precedent.dispose` checks it, and an accepted one is written into the inbox block and the dashboard card (`precedent_found`). The runner then never takes that set by itself (`autonomy.runner_settles`); the person's answer records `precedent_agreed`, and the `precedent_agreement` signal measures how often it matched. With `autonomy.precedent: auto` (K5), `runner_settles` settles a whole set when `precedent.settles_in_auto` says every question has an accepted precedent, and `Resolver.take_over` emits `precedent_applied` and answers `by: "precedent"` (`MACHINE_BY`).

**`merge_failed`** (a stop of the `ci` step, `config.NEVER_RESOLVED`): GitHub refused the auto-merge for a reason other than a moved head (a disallowed method, permissions, an outage). No resolver session retries a merge. `approve` waits for CI once more and tries the merge once; `reject` ends the run with the PR left ready for review.

**Doubt review** (`doubt.py`): before a human sees a spec or a plan, a fresh `role: review` session reviews it adversarially. Its `critical`, `high` and `medium` findings open **reconcile rounds**, in which only the reconcile step (which may change only its `output` file) and the review run again. Findings are numbered `R<round>-F<n>`, each one gets a disposition, and stop rules (`unchanged`, `disputed`, `theater`, `bounded`) end the rounds. The approval page shows every finding's disposition.

---

## 8. State and persistence

### 8.1 Event sourcing

```mermaid
flowchart LR
    W1["Runner"] -->|append| Ev[("events.jsonl<br/>seq · ts · type · by")]
    W2["CLI: approve / answer / pause"] -->|append| Ev
    W3["Dashboard actions"] -->|append| Ev
    Ev -->|reduce| St[("state.json")]
    Ev --> V["views · metrics · signals<br/>scorecard · activity (read-only)"]
    Ev -->|SSE| UI["Dashboard"]
```

- `events.jsonl` is **the** record of a run. Writers take an advisory file lock, so the CLI, the dashboard and the runner can append concurrently without interleaving lines or reusing a `seq`.
- `state.Run` is the only writer of both files. `state.json` is a reduction of the events and can always be rebuilt from them.
- `RunLock` (`runner.lock`) ensures that only one runner advances a run at a time.
- Analytics (`metrics.py`, `signals.py`, `scorecard.py`, `activity.py`) are **pure functions over the event list**. They read no clock and no other files.

### 8.2 The state dir

Runs live outside the repository, in `paths.state_dir`, which defaults to `~/.local/state/agentflow/<repo-id>/`:

```
<state dir>/
├── runs/
│   ├── <run-id>/                 # source of truth; NO agent can write here
│   │   ├── events.jsonl          # append-only log (+ .lock)
│   │   ├── state.json            # reduced state
│   │   ├── runner.lock · runner.log
│   │   ├── inbox/                # pending human decisions
│   │   ├── results/              # checked copies of each step's result.json
│   │   ├── transcripts/          # agent stream logs
│   │   ├── graph.sqlite          # the run's pinned graph snapshot (graph.enabled), deleted at a terminal status
│   │   ├── links.sqlite          # the run's pinned cross-repository rows (workspace.graph), deleted with the snapshot
│   │   ├── handoff.md · issue.md · …
│   ├── queue.json · done_marks.json
│   ├── worktree_cleanup.lock     # held by a sweep pass of the worktree cleanup (flock, never blocks)
├── graph/graph.sqlite · build.lock   # the live knowledge graph store (agentflow graph build); edits denied in runs
├── workspaces/<run-id>/          # the agent's ONLY writable dir besides its worktree
│   ├── out/<step>.json           # result written by the agent (AGENTFLOW_RESULT)
│   ├── progress.md               # agent notes
│   └── task.md · handoff.md · results/*.json   # read-only input copies, refreshed each call
└── worktrees/<run-id>/           # the run's git worktree on flow/<lane>/<slug>; removed once its PR has merged
```

The machine-wide usage-window file used by the governor lives at `${XDG_STATE_HOME:-~/.local/state}/agentflow/usage_window.json`. It is a scheduling aid, not a security boundary.

The workspace's cross-repository links (`workspace.graph`) live at `${XDG_STATE_HOME:-~/.local/state}/agentflow/graph/links.sqlite`, beside `links.lock`; every Claude call of a run with the graph on denies edits there.

---

## 9. Safety model and trust boundaries

agentflow treats the agent, the repository's contents and the agent's result text as **untrusted**.

```mermaid
flowchart TB
    subgraph Trusted["Trusted: runner"]
        Runner["Runner process"]
        RunDir[("runs/{run}/")]
        PackMain[".agentflow/ in main checkout"]
    end
    subgraph Untrusted["Untrusted: agent's reach"]
        Agent["Agent session<br/>bypassPermissions, but bound by deny rules,<br/>--settings denies, hooks, guards"]
        WT["Worktree"]
        WS["workspaces/{run}/"]
    end

    Agent -->|edit| WT
    Agent -->|write result/progress| WS
    Runner -->|"copy result in, then parse<br/>(take_result)"| WS
    Runner -->|"diff + guards before every commit and push"| WT
    Runner -->|"read rules and skills at the fork commit<br/>(gitops.read_blob)"| WT
    Runner --> RunDir
    Runner --> PackMain
```

| Layer | What it enforces |
|---|---|
| **Engine floor** (a pack can't remove it) | non-empty `gate_sets.verify`; `.agentflow/**` always forbidden in a run; no user-only skills; at least one refine round for `critical`/`high`/`medium` findings; budget is a hard stop |
| **Guards** (`guards.py`) | forbidden paths, pack edits, `HEAD` moves, user-only skills, `reject_trailers` (for example, `Constraints-Approved-By`). Checked after every call and again before each commit and the push |
| **Git** (`gitops.py`) | only the runner commits and pushes, only on top of the `HEAD` it recorded, push by sha, never `--force`, merge only a PR of a lane `ci.auto_merge` lists (never an agent, never `--admin`) |
| **A person's commits** (`accept.py`) | a commit the runner did not record is refused until a person accepts it by naming `HEAD` in full; never the runner's own name, never inside an agent session, never while a runner or one of the run's agents is alive. Acceptance settles who made it and passes no gate, constraint or review. A forbidden file no stop asked for needs a second yes, since an agent's uncommitted edit can ride in on `git add -A`: that list is the protection |
| **Filesystem** (`workspace.py`, `safeio.py`) | one writable dir outside the worktree; input copies replaced rather than written through; no symlink following |
| **Platform calls** (`platform_compat.py`) | Platform calls (locks, process trees, safe opens, owner-only files) go through `platform_compat` only; `test_invariants.py` rule 5 enforces it. On Windows the safe opens refuse reparse points in every path component, devices and non-disk handles; each degraded guarantee is recorded in the run's `platform_degraded` event |
| **Brief integrity** (`brief.py`) | repo rules and skills read at the fork commit through hardened, verified git reads, never from the worktree |
| **Config trust** (`config_trust.py`) | decides which config a resumed run may use, and takes its gates from the pack committed at the last `main` commit it took in |
| **Conformance** (`conformance.py`) | obligations audited at `finish` against the run's own events and the tree about to be pushed |
| **Dashboard** | binds `127.0.0.1`, needs a token on every data route, token only in the URL fragment |
| **Security overlay** | changes to guards, agents, config_trust, safeio, workspace, pack, layers, detect, init, pack_fix or brief add security skills and a security review agent |

The setup reader for `.gitlab-ci.yml` (`detect_gitlab.py`) runs nothing and opens nothing the file names: no `include:`, no unknown YAML tag, and a limit on what aliases and merge keys may expand to.

**Residual risk:** gate commands execute code from the worktree, which the agent wrote, with your permissions. Review diffs at approvals, and use a disposable environment for risky work (playbook §11).

---

## 10. Cost, effort and scheduling

```mermaid
flowchart LR
    Start["run starts"] --> Pre["preflight<br/>gates runnable?"]
    Pre --> Tri["route triage (route.mode: off · observe · on)<br/>sizer → route.py → XS/S/M/L profile"]
    Tri --> Phase["each phase"]
    Phase --> Gov["governor soft mark<br/>(5h / 7d usage windows)"]
    Gov --> Step["each step"]
    Step --> Size["sizer session → sizing.py<br/>effort low/medium/high"]
    Size --> Hard["governor hard mark<br/>before a fresh session"]
    Hard --> Call["agent call"]
    Call -->|first failed gate / reopened review| Esc["escalate effort one level, once"]
    Call --> Budget["soft: run_budget_usd (+ task_budget_usd per task) notifies<br/>hard: run_budget_hard_usd stops"]
```

- **Effort** is sized per step by a short read-only session that answers a checklist. A pure rule (`sizing.py`) turns the answers into a level inside `effort.allowed`, and judgement steps (define, plan, review, debug) get at least `medium`.
- **Route profiles** drop ceremony for small work (for example, `XS` skips grilling and the doubt reviews). They never drop an obligation, and conformance still runs.
- **Budgets**: crossing the soft budget (`run_budget_usd`, which grows by `task_budget_usd` per open plan task when `build` starts) sends one notification. Crossing the hard budget (`run_budget_hard_usd`, 65 by default) stops the run. A usage limit just waits for its reset, while `recovery` bounds outages and failed attempts. Per-call turn and spend caps (`max_turns_by_role`, `session_budget_usd`) bound each session.
- **Watchdog**: a session whose stream stays quiet for `watchdog.no_progress_min` (15) minutes, or a read-only one idle for `read_only_idle_min` (5), is ended as `step_timeout`.
- **Context**: Claude Code auto-compacts at `context.autocompact_pct`. Above `rollover_pct` the runner starts a fresh session with a handoff, and after `max_rollovers` a human splits the task.

---

## 11. Learning loop: signals, lessons and retros

```mermaid
flowchart LR
    Runs["finished runs<br/>events.jsonl"] --> Sig["signals.py<br/>gate_first_pass:{gate}, fix_attempts:{phase}, ci_rounds, …"]
    Sig --> Retro["agentflow retro<br/>deterministic digest → 1 read-only session"]
    Retro --> Check["every proposal checked<br/>against the run logs"]
    Check --> PR["commit .agentflow/lessons.md, then backlog.yml<br/>(check items) → draft PR (human merges)"]
    PR --> Lessons[(".agentflow/lessons.md (L-NNNN)<br/>agentflow/lessons.md (E-NNNN)")]
    Lessons -->|"{lessons} slot, capped by<br/>memory.lessons_max_tokens"| Prompts["step prompts"]
    Prompts --> Runs
    Sig --> Eff["agentflow lessons<br/>target signal before vs after"]
    Sig --> Score["agentflow scorecard<br/>vs frozen baseline"]
```

A retro session runs **read-only**. Any edit to the tree, the git configuration or hooks stops it before any commit or push. A stopped retro is cancelled and run again, never resumed.

---

## 12. Onboarding a repository

These commands run with no pack, or before one exists:

```mermaid
flowchart LR
    D["detect.py<br/>reads base branch via git<br/>(never the working tree, never executes)"] --> I["agentflow init<br/>writes sparse .agentflow/config.yaml<br/>gates_confirmed: false"]
    I --> Doc["agentflow doctor<br/>agent CLIs + logins, gh, origin,<br/>Docker, state dir, gate programs"]
    I -. "--baseline" .-> B["run gates once on base branch<br/>in a throwaway worktree<br/>(failing → baseline: red)"]
    Doc --> V["agentflow validate → 0 warnings"]
    V --> E["agentflow explain feature --module X"]
    E --> R["agentflow run feature … --dry-run"]
```

`detect.py` proposes the base branch, a starter, gates (CI workflow steps first, then `package.json` scripts, `pyproject.toml` tool sections and `Makefile` targets), docs folders and skills. Repository contents are untrusted: a malformed file becomes a note, not an error.

On a GitLab repository `detect_gitlab.py` reads `.gitlab-ci.yml` first: it opens no `include:`, gives no gate for a file with an unknown YAML tag (`!reference` excepted, and never followed), and limits what aliases and merge keys may expand to.

---

## 13. The dashboard

`agentflow dashboard` starts a stdlib `ThreadingHTTPServer` on `127.0.0.1` and prints `http://127.0.0.1:<port>/#token=<token>`.

- **Shell**: `dashboard.html` plus `dashboard_ui/*.js` (board, inbox, run, plan, sessions, activity, artifacts, metrics, lessons, graph, settings, …), served from a fixed list. `dashboard_ui/graph_map.js` draws every Graph-tab view as one interactive map (a deterministic force layout or the layered positions, bundled edges, Expand merges, filters, saving as SVG built in the browser) and `dashboard_ui/graph.js` is the Graph tab and the run page's Trace tab around it: the pickers, the `#/graph/<view>?…` URL and the details panel. Both set every label as text, and a click on a node routes by its kind.
- **API**: JSON routes (`/api/board`, `/api/runs/<id>`, `/api/inbox`, `/api/metrics`, `/api/scorecard`, `/api/lessons`, artifacts and diffs read from git, …) built on the read-only view modules.
- **Live updates**: Server-Sent Events (`/api/events`) stream every run's new events.
- **Actions**: approve, answer, reject, pause, resume, cancel, and start a run from the Backlog. Each action appends events the same way the CLI does.
- **Settings**: `config_edit.py` edits `config.yaml` while keeping comments and anchors. `_PROTECTED_KEYS` lists the keys a save refuses to change. Every other key with no form field is a read-only row (`config_keys.py`, `config_rows.py`; drawn by `dashboard_ui/settings_rows.js`), so the page shows the whole effective config.

---

## 14. Testing architecture

- **No real model or GitHub.** `tests/fake_agent.py` is a scripted stand-in for `claude -p` (`AGENTFLOW_FAKE_SCRIPT`), and `tests/bin/gh` is a fake `gh`.
- **No network.** `tests/network_block.py`, which `conftest.py` turns on, refuses every connection, send and name lookup that isn't local, and the test that tried fails in teardown with the host's name, also when the code handled the error. git may use only `file` and `http` (`GIT_ALLOW_PROTOCOL`), unless a test or the engine sets its own value for a call. Child processes other than git aren't covered.
- **Isolation.** `conftest.py` points `XDG_STATE_HOME` at a tmp dir. Each fixture pack is copied into its own temp git repo.
- **Fixture packs.** `fixtures/packs/python` (the main one, with `feature`, `bug`, `eval` and `design` lanes) and `fixtures/packs/node`.
- **Plug and play.** `test_plug_and_play.py` runs `init`, `doctor`, `validate`, `explain` and `run --dry-run` on three toy repos with no pack (`python`, `node`, `docs`).
- **Golden files.** `fixtures/explain/*.txt` pin `explain` output and must stay byte-identical.
- **Portability.** `test_portability.py` scans every engine file against a project-name denylist. `test_invariants.py` scans the engine for merge words, `gh` calls, host-client imports, the keychain tool, GitLab text made or sent outside the modules that may do so, YAML and dates parsed outside `untrusted.py`, stdin fed to a child in text mode, and a text-mode `subprocess` call with no `encoding`; its rules are in `merge_word_scan.py`, `host_seam_scan.py`, `parse_scan.py` and `stdin_scan.py`. The `portability` gate runs both files.

```bash
# one file while you work
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_pack.py --import-mode=prepend -q
# full suite before you finish (25-60 min)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q
# lint, required (CI runs the same pin)
uvx ruff@0.17.4 check .
```

---

## 15. Contributing: the checklist that follows from the architecture

| If you… | You must also… |
|---|---|
| add an import | keep it stdlib or `pyyaml`; no third-party dependency |
| touch any engine file | keep project names out (`test_portability.py`) |
| add or change a config key | add a Settings field or a `Locked` entry (`config_keys.py`; a `git` one is also in `_PROTECTED_KEYS`), the `validate` checks, a `test_config_edit.py` case and a playbook §14 line, all in the same change; the spec's "Settings page" section decides the field first (CLAUDE.md, "Invariants") |
| drop or reword text in `agentflow/prompts/*.md` | add a `Retired` entry to `pack_fix.py` |
| change `agentflow/` outside its tests, or user-visible behaviour | add a `changelog.d/<name>.md` file (`changelog.d/README.md`); never edit the version or `CHANGELOG.md` |
| change guards, agents, config_trust, safeio, workspace, pack, layers, detect, init, pack_fix or brief | plan and review it with the `security-and-hardening` skill and the `security-auditor` agent |
| refactor anything `explain` touches | leave `tests/fixtures/explain/*.txt` byte-identical |
| release | run `.github/scripts/release.py`, merge its PR with a merge commit and tag its first commit |

### Where to start reading the code

1. `agentflow/defaults/config.yaml`: the whole workflow as data.
2. `agentflow/pipeline.py` docstring and `_Loop`: how phases advance.
3. `agentflow/flow_control.py` docstring: how steps are chosen.
4. `agentflow/lanes.py` docstring and `Executor.run_agent_step`: one agent call end to end.
5. `agentflow/events.py` and `agentflow/state.py`: what is recorded and how state is derived.
6. `agentflow/guards.py` and `agentflow/workspace.py`: what keeps an agent in bounds.
7. Run `bin/agentflow explain feature --module <id>` and `bin/agentflow run feature … --dry-run` against this repo's own pack to see it all without spending a token.
