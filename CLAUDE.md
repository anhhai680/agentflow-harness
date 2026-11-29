# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repository is

**agentflow** is a headless runner that drives Claude Code (or Codex) through a config-driven SDLC workflow (`define → plan → build → verify → review → ship`). It makes one `claude -p` call per step and ends with a PR that is ready for review. It is being turned into a project-agnostic **agent harness**.

- `agentflow/` is the **engine**: a stdlib + `pyyaml` Python package, with `flow.py` as its CLI. It must name no project.
- `.agentflow/` is this repository's **pack**: `config.yaml`, plus `prompts/` for any prompt that overrides the engine's file of the same name. A pack is config only, never code. Here the pack is agentflow working on itself, with only the `feature` and `bug` lanes.
- `AGENTS.md` holds the rules for non-Claude agents (Codex) in a run: follow this file, read skills from `.claude/skills/`, never commit.

Design docs (read them by section, using `grep -n '^## '`):
- `ARCHITECTURES.md`: the contributor's map: module map and reference table (§5), run lifecycle (§6), HITL (§7), state (§8), with Mermaid diagrams. Read it before a change that spans modules.
- `docs/agentflow-harness-proposal.md`: **the overall design**, status `approved`. §1b covers the engine/pack split, §1c plug and play, §1d the team backlog, §3 each piece, and §5 the rollout slices. Slices P (engine/pack), PnP (plug and play) and LR (lessons and retros) have shipped.
- `docs/specs/agentflow-<module>-proposal.md`: one proposal per module, each with a `Status:` line (backlog file, conformance, cost, dashboard UX, issue status/sync/dependencies, throughput, validate fix, verify review, vuln fix, workspace). The doubt review's proposal is `docs/agentflow-doubt-review-proposal.md`. Shipped slice families: backlog B1–B4, throughput T0–T7, cost C0–C6, dashboard U0–U5, vuln V1–V3, workspace W1–W5.
- `docs/agentflow-playbook.md`: how to operate runs. §10 is the cheat sheet, §12 troubleshooting, §13 using agentflow in another repository, §14 the pack reference (one line per config key), §15 lessons and retros, §16 the backlog (`backlog.yml`, claims, migrating from the deprecated `capability_map` and `specs` kinds), and §17 several repositories (the workspace).
- `docs/plans/`: implementation plans (`YYYY-MM-DD-agentflow-harness-<slice>.md`). Completed plans are records and aren't edited afterwards.
- `SETUP.md`: a guided install script for an agent to follow ("Follow SETUP.md and set up agentflow"), including updating an existing install.

The quality bar is the pack's `gate_sets` plus the invariants below. A module's spec is its proposal in `docs/specs/`.

## Commands

The runtime needs Python 3.12+ and `uv`. `bin/agentflow` runs `agentflow/flow.py` as a `uv` script, and PyYAML comes from the script header. To put it on your PATH, run `ln -s "$PWD/bin/agentflow" ~/.local/bin/agentflow`. `pyproject.toml` packages the engine as a tool with an `agentflow` console script, and its version must equal `pack.ENGINE_VERSION`.

```bash
# Tests. --no-project keeps uv from picking up any project file, and --import-mode=prepend is required
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q       # full suite: 25-60 min
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_pack.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest "agentflow/tests/test_pack.py::test_name" --import-mode=prepend -q

# The pack's gates (.agentflow/config.yaml): `portability` gates build, and `engine_tests` (the full suite) gates verify
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py --import-mode=prepend -q

uvx ruff@0.17.4 check .                        # lint: CI's `lint` job runs this exact command (rules in pyproject.toml [tool.ruff.lint]); keep the pin equal to .github/workflows/ci.yml
uv tool install --reinstall --from . agentflow # install (or refresh) the packaged tool from this checkout
bin/agentflow validate                         # run after every config edit; it must print "0 warnings"
bin/agentflow validate --fix [--dry-run]       # repair the warnings validate marks (fixable)
bin/agentflow explain <lane> --module <id>     # what a lane would run, with no agent calls
bin/agentflow run <lane> ... --dry-run         # prints the commands and creates nothing
bin/agentflow next | status | inbox | agents | dashboard
bin/agentflow backlog list|add|set|import|release # the backlog file and its claims (playbook §16)
bin/agentflow retro [--since YYYY-MM-DD] [--dry-run] # lessons from the finished runs as a draft PR (--dry-run: digest and prompt only)
bin/agentflow lessons [--json]                 # each lesson's target signal before and after the runs that carried it
bin/agentflow scorecard [--freeze]            # the finished runs' signals against a frozen baseline; conformance misses are the SLO
bin/agentflow graph build|status|query|show|why # the knowledge graph of the base branch (`graph.enabled: true`; playbook §18); `build` is the only command that may download the parser's packages, and it refuses inside a run (`AGENTFLOW_GRAPH_SNAPSHOT` or `AGENTFLOW_RUN` set)
bin/agentflow doctor                           # agent CLIs and logins, gh, origin, Docker, the state dir, each gate's programs
agentflow -C <path> <cmd>                      # run <cmd> as if started in <path> (like `git -C`)
agentflow status|inbox|agents|next|doctor --all # the same view in each repository of your workspace (user config `workspace.*`)
agentflow workspace list [--json]              # the repositories the workspace holds, and what it skipped
bin/agentflow config show --effective [PREFIX] # every value after the layers merge, with the layer it came from
agentflow init [--starter NAME] [--baseline]   # in another repository: write a sparse pack (playbook §13)
```

The full suite is slow. While you work, run the test files you touched, and run the full suite before you finish. CI (`.github/workflows/ci.yml`) runs the same suite on Python 3.12 with a git identity configured, because tests build throwaway repos and commit in them.

**Lint is required.** Before you commit, push or call work done, you MUST run `uvx ruff@0.17.4 check .` locally and see `All checks passed!`. CI runs the same command and fails the PR on any error, and tests don't catch lint (an assigned `lambda` in a test, E731, has already broken CI once). This applies to `agentflow/tests/` too. Fix the code instead of adding a `noqa` or loosening the rules in `pyproject.toml`. Run it again after any follow-up edit, even a small one, and don't claim the work passes without it.

## Changelog

`CHANGELOG.md` records every change a user can see, in [Keep a Changelog](https://keepachangelog.com) format. A change adds one line under `## [Unreleased]` (`Added`, `Changed`, `Fixed` or `Removed`). A release bumps `pyproject.toml` and `pack.ENGINE_VERSION` together, renames `[Unreleased]` to the new version and date, and opens a fresh `[Unreleased]`. The dashboard header shows `pack.ENGINE_VERSION`. `test_packaging` fails if the changelog has no entry for it.

**Every new PR bumps the version.** Each PR is a release, whatever it changes, including PRs that change only docs or tests. Before you make the PR's last commit and create the PR, you MUST do the following and commit it on the PR's branch:
1. Raise the version in both `pyproject.toml` (`[project] version`) and `agentflow/pack.py` (`ENGINE_VERSION`) to the same number. The default is the next minor (`3.1` → `3.2`). Bump the major (`3.x` → `4.0`) only for a change that breaks existing packs, and then widen the `engine: ">=3,<4"` range in `.agentflow/config.yaml` and the fixture packs in the same change.
2. Rename `## [Unreleased]` in `CHANGELOG.md` to `## [<new version>] - YYYY-MM-DD` (today's date), and add a fresh, empty `## [Unreleased]` above it.
3. Run `test_packaging.py`, which checks that the two versions match and that the changelog has the entry.

Don't create a PR until the bump is committed. Never reuse a version that's already on `main`: if `main` moved on after you bumped, bump again past it. The pack's `version:` key in `.agentflow/config.yaml` is the pack schema version, not the engine version, so leave it alone.

A change that drops or rewords text in an engine prompt (`agentflow/prompts/*.md`) also adds a `Retired` entry to `agentflow/pack_fix.py`, so `validate` can find packs whose overrides still carry the old text and `validate --fix` can repair them (`docs/specs/agentflow-validate-fix-proposal.md`).

## Engine architecture

**Core rule:** the model never decides the next phase. The runner walks the pack's `phases:`. A lane (`feature | bug | vuln` in the engine defaults, of which this repository's pack keeps `feature | bug`, plus `eval | design` in the `python` fixture pack) picks which steps run, and `conditions:` decide what gets skipped. Conditions are evaluated from files and git, never by a model. The harness proposal relaxes this to "the model proposes, the harness disposes", but that work isn't built yet.

How a run flows:
- `flow.py` is the argparse CLI and runs on top of `pipeline.py`, the phase loop: it starts a run, then advances it phase by phase until a human is needed or the run ends. While it advances, `keepawake.py` holds a sleep inhibitor (`caffeinate` or `systemd-inhibit`) tied to the runner's process.
- `flow_control.py` decides which step of a phase runs next and what each kind of step does (agent, gate, checkpoint, `finish`, `ci`).
- `lanes.py` runs one agent step through its lifecycle: the prompt, then `agents.py` (argv/env for `claude -p` / `codex exec`, stream parsing), then the result file, then gates (`gates.py`) and the fix loop, then guards, then the commit. It also handles context rollover. Its `Executor` is assembled from mixins: `feature_lane`, `wave_lane`, `bug_eval`, `sync_lane`, `ci_lane`, `sizing_lane`, `route_lane` and `governor_lane`; a new per-run behaviour usually becomes another mixin plus a pure rule module beside it.
- Lane-specific behaviour lives in its own module. `feature_lane.py` handles plan tasks, per-task review and commits that tick `- [ ]` boxes. `bug_eval.py` holds the bug lane's red/green test expectations, and `intake.py` holds what a bug or eval run starts from (`--issue`, `--log`, `--task`). In `ship`, `sync_lane.py` makes `finish` merge `origin/<fork_from>` in, and `ci_lane.py` waits for CI, fixes failures and marks the PR ready. It never merges.
- `vuln.py` is the `vuln` lane's core: alert intake and validation (`--alert N`, `gather_alert`, `parse_alert`), advisory intake for `--advisory` (`gather_advisory`, which reads GitHub's global advisory database), the dependency review of a pushed head behind `vuln.dependency_review` (`review_dependencies`, whose `new_advisory` and `dependency_review_failed` stops are in `config.NEVER_RESOLVED`), the Backlog's alert groups (`group_alerts`, and `check_group` for a cached group), the probe's verdict and run (`judge`, `run_probe`, the `advisory_present`/`advisory_cleared` checks), the PR's Security advisory section (`pr_lines`) and the lane's forbid list (`ENGINE_FORBID` plus `vuln.forbid`).
- `claims.py` is the backlog claim protocol: a claim is a ref on `origin` (`refs/agentflow/claims/<id>`, or a branch with `backlog.claim_ref: branch`) holding one-file commits, created and moved with leased pushes and read with one `ls-remote` plus a fetch of what changed (`create`, `advance`, `release`, `read`, `list_remote`, `parse_claim`). It knows nothing of runs. `claim_sync.py` joins it to a run: the claim at `pipeline.start` (a refused start leaves no run), `sync` at each phase and status change, and release at the end of the run or after a merge (`release_merged`). A lease that fails stops the run as `claim_lost` (in `config.NEVER_RESOLVED`). `agentflow backlog release <id>` frees any claim.
- `backlog_file.py` parses, renders and text-edits `backlog.yml` (never raises; faults become errors or warnings). `backlog_writes.py` is the runner's own backlog edits: one commit per change, read from the run's `runner_head`, refused if the work tree's copy differs. `backlog_import.py` is `agentflow backlog import` from a deprecated `capability_map`/`specs` pack. `finished.py` holds the hand marks and vetoes of what is done (`runs/done_marks.json`).
- `issue_status.py` marks the GitHub issue a run started from, links its PR and releases it; a `gh` failure is an event, never a stop. `verification.py` parses the verify step's `signals.verification` (untrusted model text) into the PR body's evidence. `constraint.py` turns a person's `approve --constraint` into the runner commit that carries the human-only trailer (`guardrails.constraint_override`).
- `overlays.py` applies the security overlay, which adds skills, a review agent and an approval note when the `security_path` condition holds.
- `autonomy.py` holds what the runner resolves by itself after `plan`: resolver sessions for stops (whose `facts` are kept as run facts for every later session of the run), and refine rounds on blocking findings. It takes a question's recommended answers in every phase, except the kinds in `autonomy.human_question_kinds` (default `boundary`). `hitl.py` holds the `result.json` schema, the inbox, notifications, and `answer`/`approve`/`reject`. `run_control.py` holds `pause`/`resume`/`cancel`/`retry`/`archive`/`attach` for the CLI and the dashboard.

Throughput, cost and scheduling (`docs/specs/agentflow-throughput-proposal.md`, `agentflow-cost-proposal.md`). Each pairs a pure rule module (reads no file and no clock) with the code that acts on it:
- Effort and route: `sizing.py` + `sizing_lane.py` size a step's effort in a short read-only sizer session (`effort_decided`, one escalation on failure); `route.py` + `route_lane.py` triage a run into an `XS`/`S`/`M`/`L` route profile (the route only goes up; unknown falls back to `L`). A sizer that changes the tree stops the run (`sizer_edit`).
- Plan tasks: `waves.py` + `wave_lane.py` build a `**Parallel group:**`'s proven-independent tasks in one session (a failing candidate is demoted, never dropped); `park.py` decides which tasks wait on a stopped one; `carry.py` decides when a task's implementer resumes the previous task's session.
- Approvals: `speculation.py` walks the next phase while an approval waits (`autonomy.speculate`); `approval_ramp.py` is the `off → observe → auto` ramp per phase approval, never for `config.NEVER_AUTO`.
- Machine sharing: `slots.py` leases each live run a `{slot}` number (ports, compose names); `run_cap.py` holds an agent session or gate set past `workspace.max_active_runs` until a machine-wide slot frees; `governor.py` + `governor_lane.py` hold runs on Claude's 5-hour/7-day usage windows (a machine-wide file, untrusted, fails open); `preflight.py` checks a lane's gate programs once before the first phase.

State and the pack:
- `run_env.py` builds the base environment of every agent and gate in a run; `defaults.env_inherit` decides what is dropped.
- `events.py` keeps the append-only `events.jsonl` and the run lock. `state.py` reduces it into `state.json`, and `Run` is the only writer of both. `metrics.py` and `views.py` are read-only passes over them.
- Runs and workspaces live in the state dir (`paths.state_dir`), which defaults to `~/.local/state/agentflow/<repo-id>/`, outside the repo. `workspace.py` gives each run the one directory an agent may write to outside its worktree.
- `pack.py` finds the pack, which is always the **main checkout's** `.agentflow/` and never a linked worktree's copy. It checks `version`/`engine` and resolves prompts and skills. Prompts come from the pack first and the engine's defaults second. Skills come from the repository's `project.skills_dir` first and the engine's bundled ones second. `config.py` loads the pack into typed dataclasses, resolves `@a.b.c` references and implements `validate`. `config_trust.py` decides which config a resumed run may use.
- `layers.py` merges the config layers before `config.py` resolves references, in this order:
  1. The engine defaults (`defaults/config.yaml`), which carry the whole default workflow.
  2. The starter the pack names (`starters/<name>/config.yaml`: `python-uv`, `node-pnpm`, `go` or `docs-only`), which holds gates only.
  3. The pack.
  4. The user file, which may hold personal keys only (`USER_KEYS`).

  So a pack states only what differs, and `config show --effective` prints each value's layer.
- **A step's skill is its brief.** A step with no `brief:` of its own gets its skill's `SKILL.md` as its first brief, read from the main checkout and never from a run's worktree; with a run brief (`context.run_brief`), a repository skill's text comes from the run's fork commit instead. `skills/agentflow-<stage>/SKILL.md` are the bundled generic skills (define, plan, build, debug, patch, verify, review, respond, doubt, retro), so a repository with no skills dir still works.
- `brief.py` renders the run brief, the appended system prompt (`--append-system-prompt-file`) a Claude run session gets: the repository's rules (`project.agent_rules`), the engine preamble, the step's skill and `brief:` files and the result contract. Everything taken from the repository is read at the run's fork commit (`state.base_sha`) through the hardened, verified `gitops.read_blob` and `gitops.verified_tree_paths`, never from a working tree. `lanes.py` assembles it (`build_brief`), writes it under the run's dir and pins it per session (`agent_started.brief`, bound to the session by `state.py`); every resume passes the pinned file, and one that can't be given again starts a fresh session (`brief_replaced`).
- `conditions.py` holds the named condition checks (`file_exists`, `grep`, `section_items`, `status_line`, `changed_paths`, `plan_tasks`, …), the prompt placeholders, and `agentflow explain`. `sources.py` reads plans and specs. `work_source.py` and `module_queue.py` handle `next` and `queue`.
- `doubt.py` holds the rules of the doubt review: before a human approves a spec (`define`) or a plan (`plan`), a fresh `role: review` session (`spec_review`, `plan_review`, `blocks_on_findings`) reviews it, and its `critical`, `high` and `medium` findings open a reconcile round. `_Loop.settle_doubt` (called from `settle`) opens the round (`phase_rejected` with `kind: "reconcile"`), and only the phase's `reconciles: true` step and its review run again. The reconcile step is a fresh session that may change only its `output` (`gitops.outside_only` and `gitops.commit_artifact`, with `guards.HARDENED` and the `outside_output` violation kind) and returns a `dispositions` list. `doubt.py` numbers the findings (`R<round>-F<n>`, restarting at 1 after each human round, so its events are read only since the last one), checks the dispositions (failing closed), applies the stop rules (`unchanged`, `disputed`, `theater`, `bounded`, counted from the last human round) and writes the approval page's and the handoff's finding lines. It imports `autonomy` only inside functions, because `autonomy` imports `flow_control`. The playbook covers it in §7 and §15.
- `policy.py` merges the `policy.obligations` (the engine's `verified`, `reviewed`, `plan_approved` and `red_then_green`, plus the pack's; the `engine_floor` can't be removed) and reads `policy.enforce`. `conformance.py` audits them at `finish`, before the push, from the run's own `events.jsonl` and the tree about to be pushed; it runs a gate that has no passing result there, records `conformance_checked`, and in `block` mode stops the run with `conformance_failed`. `scorecard.py` freezes a baseline of the finished runs' signals (through `safeio`) and compares the later runs with it for `agentflow scorecard` and the dashboard's Metrics tab.

Lessons and retros (playbook §15):
- `signals.py` turns one run's events and metrics into signals keyed in a fixed vocabulary (`gate_first_pass:<gate>`, `fix_attempts:<phase>`, `ci_rounds`, …). A lesson's `target` is one of these keys. Pure functions: it reads no file and no clock.
- `lessons.py` parses and renders the two lessons files: the engine's `lessons.md` (`E-NNNN`, edited by hand) and the pack's `.agentflow/lessons.md` (`L-NNNN`). The pack file has a fixed path, sits under the engine floor, and is read only from the main checkout. `select` fills a step prompt's `{lessons}` slot, dropping lessons past `review_by` and cutting to `memory.lessons_max_tokens`. `effects` compares each lesson's target before and after the runs that carried it (`lessons_injected`) and gives a verdict.
- `retro.py` runs `agentflow retro` as the engine's `retro` pipeline, which is never a lane. It builds a deterministic digest of the runs that finished since the last finished retro, runs one read-only `retro_step` session, and checks every proposal against the run logs. It then commits only the lessons file (`gitops.commit_lessons`), pushes that commit by its sha and opens a draft PR. The session runs read-only (`agents.claude.read_only_roles`), so a tracked or untracked edit to the tree stops it as a `guard_violation` (`read_only_edit`) before any commit or push; the checkout's git state and tree are also compared with how they were before the session (`gitops.git_state`, `tree_state`), and a change only that check sees (the git configuration, hooks or control files) still stops `blocked`. A retro run is never resumed: a stopped one is cancelled and run again.

The knowledge graph (`graph.enabled`, default off; playbook §18, `docs/agentflow-knowledge-graph-proposal.md`) belongs to no lane, but a run reads it (see the end of this paragraph). `agentflow graph build` indexes the base branch's commit into one SQLite file in the state dir (`graph_build.py`, over `graph_store.py`), as a delta that parses only the blobs git says changed, and it reads git objects only: never the working tree, never a remote (`graph_git.py`). `graph_select.py` gives each path one verdict (secret names, `graph_ignore.py`'s `.gitignore` matcher, the vendored list, `graph.exclude`), and only an `indexed` path is read. Repository bytes are untrusted, so the engine never parses them: `graph_parse.py` runs `graph_worker.py` as a limited child process that calls the extractors (`graph_python.py`, `graph_markdown.py`, `graph_manifest.py` over `graph_xml.py` for `pyproject.toml`, `requirements*.txt`, `package.json`, `go.mod`, `.csproj`, `Directory.Packages.props`, `pom.xml` and Gradle files, and `graph_syntax.py` for TypeScript, JavaScript, Java, C# and Go through tree-sitter, one walker module per language over `graph_syntax_base.py`), and checks every reply with `graph_model.check_facts`. A language is read `exact` (a parser) or `coarse` (`graph_coarse.py`: anchored per-line patterns, the fallback when a grammar is missing and the only reader of Kotlin, Rust, Ruby, PHP, Swift, Scala, C and C++), and every edge made from coarse facts is `heuristic`. `graph_resolve.py` turns facts into nodes and edges (Java, C# and Go imports name only the files that define what a file uses), and `graph_report.py` prints the views for `build`, `status`, `query`, `show` and `why`. `doctor` checks FTS5 and the index when `graph.enabled` is on.

K2 (the context layer, `docs/specs/agentflow-knowledge-graph-k2.md`) makes a run read it. The build also indexes the context: `graph_backlog.py` turns `backlog.yml` and `.agentflow/lessons.md` into `item` and `lesson` nodes (parsed in the engine process, from blobs at the indexed commit), and `graph_runs.py` turns each terminal run's log into `run`, `answer` and `pr` nodes stored under `/runs/<id>` pseudo-paths (`answer` text is a model-written question, so it is `trust: model`/marked data). `graph_pin.py` builds the store at the run's fork commit at the end of `pipeline._set_up` (under `graph.build_timeout_s`, no download), copies it to `<run dir>/graph.sqlite` and records `graph_pinned`; `release` removes it when the run ends, is cancelled or archived. It never raises: every failure is a `graph_stale` event and the run goes on with no pack. `context_pack.py` is the pure ranker and renderer of the `{context}` block (`memory.context_max_tokens`, `{context}` sits after `{lessons}` in `_step_head.md`): pointer lines only, every identifier gated by `SAFE_ID`/`SAFE_SIGNATURE`, titles cleaned and quoted, and never a model-trust, `answer` or `pr` node. `graph_lane.py` (an `Executor` mixin) decides which steps get it (`takes_context`: the top-level steps of the pack's phases, their task/wave/implement/review prompts; never a refine, resolver, reconcile, question-writing or `mechanical` step, and a resume, fix, continue or reminder turn builds no new pack), picks the seeds and fills `{context}` and `{graph_cmd}` in `Executor._prompt`. `agents.py` passes the snapshot's path as `AGENTFLOW_GRAPH_SNAPSHOT`, which the CLI accepts only as `<runs root>/<run id>/graph.sqlite` and never replaces with the live store; read-only roles may run `graph status|query|show|why` (`agents.graph_allow`, only for a command that passes `graph_cmd_ok`, which the prompt uses too), and every call denies `Edit` on the graph directory. A build-role session with shell access can still rewrite the store, so the read-only allow list is the only hard boundary. `signals.py` records `turns_to_first_edit`, `context_tokens` and `questions_to_human` with the graph off too.

Setting up a repository (these commands run with no pack, or before one exists):
- `repo_set.py` resolves the user's `workspace.roots`, `repos` and `exclude` (read through `layers.load_user_settings`) into repositories, each as its main checkout, `live` or `not_set_up`. The CLI's `--all` (dest `all_repos`) `chdir`s into each one and calls the command's own function, so a single repository's output never changes.
- `detect.py` reads a repository **from its base branch** through git and never reads its working tree. The exception is a repository with no commits, which it reads from the working tree, with a note. It proposes the base branch, the starter, gates (CI workflow steps first, then `package.json` scripts, `pyproject.toml` tool sections and `Makefile` targets), docs folders and skills. The repository is untrusted input: nothing in it is run, and a malformed file becomes a note.
- `init.py` (`agentflow init`) renders the sparse pack as YAML data with `gates_confirmed: false` and the permission line, then runs `doctor`. Only with `--baseline` does it run the gates, once, on the base branch, in a throwaway worktree in the state dir. A failing gate becomes `baseline: red`, but a missing tool or a timeout is never red. It writes `.agentflow/config.yaml` once, exclusively and, when it picks the `backlog` kind and finds no file, an empty `backlog.yml` the same way (a repository with a specs folder keeps the deprecated `specs` kind, and `init` offers `agentflow backlog import`). It writes nothing else in the repository.
- `doctor.py` (`agentflow doctor`) checks the agent CLIs and logins, `gh`, `origin`, the claims on `origin`, Docker, the state dir and each gate's programs on `PATH`. Apart from looking programs up on `PATH`, the only command it runs is the agent CLI's own login probe (`auth status` / `login status`), for a bare `claude` or `codex` on `PATH`, with any args the pack configures, and, for a pack that can run the vuln lane (`vuln` in `lanes`, `vuln.source: dependabot`, a `vuln.probe`) with `gh` on `PATH`, one read-only `gh api repos/{owner}/{repo}/dependabot/alerts?per_page=1`, and, separately, with `vuln.dependency_review` on, `vuln` in `lanes` and `gh` on `PATH` (whatever `vuln.source` says), one more read-only `gh api repos/{owner}/{repo}/dependency-graph/compare/<fork_from>...<fork_from>`, and, for a `backlog` pack with `backlog.claims` on and an `origin` remote, one read-only `git ls-remote --refs origin '<claim prefix>*'` (no push).

Safety and the UI:
- `guards.py` refuses a step that touches `guardrails.forbidden_paths` or `.agentflow/**` (always refused), moves `HEAD`, or uses a user-only skill, and it rejects commit messages that carry a `guardrails.reject_trailers` trailer. Only the runner commits and pushes (`gitops.py`, `commit_checks.py`), and it never merges. `safeio.py` writes files without following symlinks.
- `dashboard.py`, `dashboard.html` and `backlog.py` make up the local Kanban board: a stdlib HTTP server on 127.0.0.1 that needs a token and sends SSE updates. `backlog.py` also syncs open Dependabot alert groups into Backlog cards (`sync_alerts`, once per refresh, when `vuln.sync` is on). `config_edit.py` backs its Settings page, which edits `config.yaml` while keeping comments and anchors. Its `_PROTECTED_KEYS` lists the keys the page may not change. Its `USER_FIELD_KEYS` lists the personal keys the Your settings section may write to the user file (`user_form_fields`, `propose_user`, `save_user`; `dashboard.py` serves them on `USER_ROUTES`), and never `hitl.notify`, `agents.*.user_settings` or `dashboard.host`.
- The dashboard's read-only views each have their own module: `inbox_view.py`, `plan_view.py`, `activity.py`, `sessions.py`, `transcripts.py`, `artifacts.py` and `run_files.py`. Anything a browser names (a path, a sha, a file name) is untrusted and allow-listed against the run's own commits or a fixed name pattern. The page's JS lives in `dashboard_ui/*.js` (tested by `test_dashboard_js.py`).
- `workspace_view.py` merges and tags each repository's inbox and agents views for the workspace routes, and `dashboard_ui/repos.js` holds the page's repository selection.
- `repo_context.py` is the map of `RepoContext`s the dashboard serves: one repository's checkout, pack and state (`live`, `not_set_up`, `missing`, `error`) together, so a request uses one repository's `repo`, `cfg` and `config` and never a mix. `reconcile` is the pure rescan that turns a `RepoSet` into the next map, `settle_dirs` refuses a runs directory a context may not use, and `plan_start` decides what `agentflow dashboard` serves (one repository, `--config`, or the workspace). The server swaps in a new snapshot whole on each rescan, reaches a repository only by an id its map holds (`/api/repos/<id>/…`), and the legacy routes serve the default repository.
- `prompts/*.md` are the engine's default prompt templates. `_preamble.md`, `_step_head.md` and `_result.md` are shared by all of them.

Tests (`agentflow/tests/`):
- `fake_agent.py` is a scripted stand-in for `claude -p` (`AGENTFLOW_FAKE_SCRIPT`), and `tests/bin/gh` is a fake `gh`. No test calls a real model or GitHub.
- `conftest.py` sets `XDG_STATE_HOME` to a tmp dir for every test.
- The suite runs on two toy fixture packs, `fixtures/packs/python` (the suite's main pack) and `fixtures/packs/node`. Each one is copied into its own temp git repo.
- `test_plug_and_play.py` copies three toy repositories with no pack into temp git repos: `fixtures/repos/python` (which has a CI workflow), `node`, and `docs` (which has no skills dir). On each one it runs `init`, `doctor`, `validate`, `explain` and `run --dry-run`.

## Invariants that changes must keep

- **Engine dependencies stay stdlib + `pyyaml>=6`.** Don't add a third-party import. `graph_worker.py` is a separate `uv` script: its six pinned tree-sitter packages are never imported by the engine process (only the worker imports `graph_syntax.py` and the per-language walkers), and its pins and `graph_worker.py.lock` change only in a reviewed change.
- **No project strings in the engine.** `test_portability.py` has a `DENYLIST` of project-specific names and paths. It fails if one appears in any engine file: the `.py` modules, `dashboard.html`, the default prompts, or the bundled skills and data. Project wording belongs in `.agentflow/prompts/`. `agentflow/tests/` is exempt.
- **The golden files `agentflow/tests/fixtures/explain/*.txt` never change.** They pin `agentflow explain` for every lane of the `python` fixture pack, so a refactor must leave them byte-identical. They are also a forbidden path in runs.
- **Every new or changed config key** ships in the same change with all four of these:
  - a Settings Form field or a `_PROTECTED_KEYS` entry (`config_edit.py`)
  - the matching `validate` checks
  - a `tests/test_config_edit.py` case
  - a line in playbook §14 "Pack reference"
- **Engine floor:** a pack without a non-empty `gate_sets.verify` is refused, `.agentflow/**` is always forbidden in a run, user-only skills are refused, and automatic refinement of `critical`, `high` and `medium` findings can't be switched off (at least one round). A pack can add obligations but can't remove these.
- Changes to `guards.py`, `agents.py`, `config_trust.py`, `safeio.py`, `workspace.py`, `pack.py`, `layers.py`, `detect.py`, `init.py`, `pack_fix.py`, `brief.py`, `vuln.py` or `intake.py` trigger the pack's security overlay (`overlays.security.when_paths`). Plan and review that work with the `security-and-hardening` skill and the `security-auditor` agent.

## Agent workflow

The workflow skills are vendored in `.claude/skills/` (see `.claude/skills/VENDORED.md`), and each stage has one owner skill. The pack's `skills.map` records the same mapping:

| Stage | Skill |
|---|---|
| Define | `grilling` (decisions), `spec-driven-development` (a proposal in `docs/agentflow-<module>-proposal.md`), `api-and-interface-design` (contracts), `domain-modeling` (recording decisions) |
| Plan | `writing-plans`, which writes `docs/plans/YYYY-MM-DD-<feature>.md` |
| Build | `subagent-driven-development`, or `executing-plans` for ≤ 3 tasks, with `test-driven-development` inside both |
| Verify | `verification-before-completion` |
| Review | the plan executor's final review, and `receiving-code-review` for feedback |
| Ship | `finishing-a-development-branch` (only when asked) |

The lanes:
- **feature** runs the whole table.
- **bug** runs `systematic-debugging`, then a failing regression test, then the fix, then verify.
- **design-doc** is interactive only, not a pack lane, and covers Define only: edit a proposal, resolving its Open Questions and keeping its sections consistent.
- **security** is an overlay that applies on the paths above.

`next-step` (or `/next-step`) reads the repo state and names the lane and the next skill. A proposal is approved by editing its status line from `Status: proposed` to `approved`, and the pack's `spec_is_approved` condition reads that line. The pack marks `improve-codebase-architecture`, `constraint-driven-development`, `doubt-driven-development`, `using-git-worktrees` and `writing-for-agents` as user-only skills: use them only when the user asks for them.

### Automated runs vs interactive sessions

`.agentflow/config.yaml` is the durable permission for commits, pushes, draft PRs and marking a PR ready, but **only inside agentflow runs**: `agentflow run | resume | queue`, or a run started from the dashboard Backlog. Those runs use `bypassPermissions`, but the deny rules, the runner's `--settings` denies, hooks and guards still bind them. Agents in a run never commit, push, amend or rebase, because the runner does that. Interactive sessions keep the rule "commit only when asked".

A commit message is one imperative sentence and ends with the `Co-Authored-By` trailer from `project.commit_trailer`. Never add a `Constraints-Approved-By` trailer, because only a human adds one. The pack's `reject_trailers` refuses it.
