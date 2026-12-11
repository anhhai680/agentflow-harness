# Spec: feature map — what an operator can do, in one checked file — V1

Status: proposed

Module 2 of the slop-prevention map (`docs/proposals/agentflow-slop-prevention-proposal.md` §4.2 item 1; the map is in
`docs/specs/agentflow-invariant-checks.md`, "Capability map"). It has no dependencies. `verify-proof` depends on it.

## Objective

A run's verify step proves a change works by naming "the test or command that ran". It has no list of what the
product does from an operator's side, so each session works out on its own which command or dashboard view shows the
change working, and which features a diff touches. Two sessions name the same feature two different ways, and a
reviewer can't tell whether verify looked at the right thing. Measured on `main` (2026-12-10):

1. `flow.py`'s `build_parser()` has **51 leaf commands** (26 top-level commands with no subcommand, plus `config show`,
   7 `backlog`, 1 `workspace` and 16 `graph` subcommands). The playbook describes them across §5 to §18, and nothing
   lists them in one place or checks that a new one is described.
2. The dashboard has **8 header tabs** (`dashboard.html`'s `id="tab-*"`: board, workflow, agents, metrics, lessons,
   graph, inbox, settings) and **8 run-page tabs** (`dashboard_ui/run.js`'s `RUN_TAB_LABEL`: overview, spec, plan,
   agents, activity, gates, files, trace). No doc maps them to what they're for.
3. The knowledge graph (`graph.enabled: true` in this pack) turns a Markdown file's relative links into `mentions`
   edges, and `agentflow graph why <file>` lists the docs that mention a file. No doc links features to the modules
   that implement them, so `graph why agentflow/hitl.py` can't answer "which operator feature is this".

**What we build:** `docs/feature-map.md`, one entry per operator-facing feature. Each entry has a stable id, the
commands and dashboard tabs it owns, one line on how to see it working, and relative links to its code. A test,
`agentflow/tests/test_feature_map.py`, keeps the map and the product in step.

**Success:** a change that adds, renames or removes a command or a dashboard tab, or that breaks a code link, fails
the pack's `portability` gate. The message says which feature to edit. `verify-proof` can then cite features by id and
find the features a diff touches through their code links.

## Decided (the user's choices, 2026-12-10)

- **The map lives at `docs/feature-map.md`**, outside `project.docs.specs` (`docs/specs`), so the backlog never reads
  it as a spec. The graph indexes it with the rest of `docs/`.
- **It describes the engine's product, not this pack.** The `vuln` lane, Azure Repos and the workspace are features
  even though this repository's pack doesn't use them.
- **The checks are an engine test**, like `invariant-checks`, run by the `portability` gate and by the full suite.
- **No engine code changes, and no config key.** The engine doesn't read the map. Whether a run's prompt gets it
  (and whether a pack can name its own map) is `verify-proof`'s decision.

Settled while grilling (2026-12-10):

- **Runner behaviour with no command or tab is a feature in V1.** That's 15 features (listed under "The features"),
  for example the draft PR and its body, the CI watch, auto-merge, claims and the gates. This is what verify most
  often has to prove. Its surface line is **GitHub:** or **Files:** instead of **Commands:** or **Dashboard:**.
- **Each command and each tab has exactly one owner.** That gives `verify-proof` one answer to "which feature is
  `agentflow sync-prs`". A feature can own several commands and tabs. Another feature may still name a command it
  doesn't own in its See it work line, and F2 checks that the command exists.
- **Dashboard tabs are named by token**: `` `tab:<id>` `` for a header tab (the `<id>` of `id="tab-<id>"`) and
  `` `run-tab:<key>` `` for a run-page tab (a `RUN_TAB_LABEL` key), with the visible label written next to each
  one: "the Gates tab (`run-tab:gates`)". The test reads ids from code, which is stable. Reading labels out of the
  HTML would break whenever someone restyles a button (Inbox and Settings are icons with a hidden label).
- **A See it work command is safe to run unattended.** It makes no git or GitHub write, creates no run and calls no
  model, so `verify-proof` or a later smoke harness can run it. Writing under the state dir (`graph build`) is
  allowed. The map's preamble states the rule, and no test checks it. A feature that can't be shown safely marks its
  command `(needs a run)` or `(calls a model)`, or describes the dashboard view, the event in
  `agentflow status <run>`, or the GitHub result instead.
- **GitHub and Files lines aren't checked against the code in V1.** Section titles are built in several modules,
  sometimes from parts, so a string match would need a list of where to look and could pass on text that's never
  printed. F4 still checks each feature's Code links.

## The format

```markdown
# Feature map

<short preamble: what this file is, that ids never change, that test_feature_map.py checks it, and the
See it work safety rule with its two markers>

## Runs

### `run-start`: Start a run
Start the workflow for a lane on a module, an issue or a task, or see first what it would run.
- **Commands:** `agentflow run`, `agentflow explain`, `agentflow next`
- **Dashboard:** a Backlog card's Start (`tab:board`)
- **See it work:** `bin/agentflow run feature --module <id> --dry-run` prints each phase's commands and creates no
  run; `bin/agentflow explain feature --module <id>` lists the steps and why each one runs or is skipped.
- **Code:** [pipeline.py](../agentflow/pipeline.py), [flow_control.py](../agentflow/flow_control.py),
  [conditions.py](../agentflow/conditions.py)
```

The rules:

- A feature is a `###` heading of the form `` ### `<id>`: <title> ``. `<id>` matches `^[a-z][a-z0-9-]{1,39}$` and is
  unique in the file. `##` headings group features and carry no rules.
- The line under the heading is one or two sentences from the operator's side: what they do or what they get.
- Then come bullet lines, in this order. Each one is optional except where marked:
  - **Commands:** the `agentflow ...` commands the feature owns, each in backticks, written as the full command path
    with no flags (`` `agentflow graph diagram trace` ``).
  - **Dashboard:** what the operator clicks, with each owned tab as a `tab:`/`run-tab:` token after its visible
    label ("the Gates tab (`run-tab:gates`)").
  - **Files:** the operator-edited files, for example `backlog.yml`, `.agentflow/config.yaml`, the user config and
    `.agentflow/lessons.md`.
  - **GitHub:** what shows up on GitHub, for example a PR body section, a label, an issue or a check.
  - **See it work:** *required.* The concrete observation: a command and what its output shows, or a dashboard path
    and what appears there. It names no internal function. A command here is safe to run unattended (no git or
    GitHub write, no run created, no model call; read-only commands, `--json` and `--dry-run` qualify). A command
    that isn't is followed by `(needs a run)` or `(calls a model)`, for example
    `` `agentflow approve <run>` (needs a run) ``, or the line describes the dashboard view, the event in
    `agentflow status <run>` or the GitHub result instead.
  - **Code:** *required.* Relative Markdown links to the files that implement the feature, at least one under
    `agentflow/`. The graph makes each link a `mentions` edge.
- At least one of Commands, Dashboard, Files or GitHub is present.

## The features

The plan writes the entries. These are the ids and owners the test must accept. The plan may merge or split
features, as long as every command and tab keeps exactly one owner and an id never changes once it's on `main`.

| Id | Commands | Dashboard tabs |
|---|---|---|
| `setup` | `init`, `doctor` | |
| `pack-check` | `validate`, `config show` | |
| `settings` | | `tab:settings` |
| `workspace` | `workspace list` | |
| `run-start` | `run`, `explain`, `next` | |
| `run-control` | `resume`, `retry`, `pause`, `cancel`, `archive`, `attach` | |
| `run-watch` | `status`, `agents` | `tab:agents`, `run-tab:overview`, `run-tab:agents`, `run-tab:activity` |
| `run-artifacts` | | `run-tab:spec`, `run-tab:plan`, `run-tab:files`, `run-tab:gates` |
| `human-decisions` | `inbox`, `answer`, `approve`, `reject` | `tab:inbox` |
| `board` | `dashboard` | `tab:board` |
| `workflow-view` | | `tab:workflow` |
| `queue` | `queue` | |
| `backlog` | `backlog list`, `backlog add`, `backlog set`, `backlog import` | |
| `backlog-marks` | `backlog done`, `backlog undone`, `backlog release` | |
| `pr-sync` | `sync-prs` | |
| `metrics` | `metrics`, `scorecard` | `tab:metrics` |
| `lessons` | `lessons`, `retro` | `tab:lessons` |
| `graph-index` | `graph build`, `graph status` | |
| `graph-lookup` | `graph query`, `graph show`, `graph why`, `graph card` | |
| `graph-impact` | `graph impact` | |
| `graph-flow` | `graph flow` | |
| `graph-map` | `graph diagram repos`, `graph diagram module`, `graph diagram domain`, `graph diagram flow`, `graph diagram trace` | `tab:graph`, `run-tab:trace` |
| `graph-links` | `graph links propose`, `graph links confirm` | |
| `graph-ask` | `ask` | |
| `graph-mcp` | `graph mcp` | |

That covers all 51 commands and 16 tabs. These 15 features have no command or tab:

| Id | What the operator sees |
|---|---|
| `ship-pr` | The draft PR and its body's evidence sections |
| `ci-watch` | The runner waits for CI, fixes failures and marks the PR ready |
| `auto-merge` | A run of a `ci.auto_merge` lane merges its own PR |
| `worktree-cleanup` | A merged run's worktree is removed |
| `finding-issues` | Residual `medium`/`high` findings filed as GitHub issues |
| `issue-cards` | GitHub issues as Backlog cards; the issue a run started from is marked and linked |
| `vuln-lane` | Alert and advisory runs, the probe, Dependabot cards |
| `doubt-review` | The spec and plan review before approval, and its reconcile rounds |
| `autonomy` | Resolver sessions, recommended answers taken, refine rounds on findings |
| `precedents` | Past answers offered or applied to a new question |
| `notifications` | The bell, macOS and webhook notices when a run needs a human (`hitl.notify`) |
| `azure-repos` | Runs on an Azure Repos repository: the PR, the 4000-character cut, `git_auth: pat` |
| `claims` | The backlog claim on `origin` (`refs/agentflow/claims/<id>`): who holds a card, and the `claim_lost` stop |
| `machine-sharing` | The usage governor, the run cap (`workspace.max_active_runs`) and slots: why a run shows as held |
| `gates` | The gate tiers (full, affected, skipped), the live `<gate>.log`, gate timeouts and the fix loop |

## The checks

All checks live in `agentflow/tests/test_feature_map.py`. It reads `docs/feature-map.md`, `agentflow/dashboard.html`
and `agentflow/dashboard_ui/run.js` as text, and imports only `agentflow.flow` (for `build_parser`). It runs no
command.

- **F1 — every command has one owner.** Walk `build_parser()`'s subparsers to the leaves (51 today). Each leaf's
  `agentflow <path>` appears in backticks on exactly one feature's **Commands:** line.
- **F2 — every command the map names exists.** Every backtick span in the file that starts with `agentflow ` or
  `bin/agentflow ` (Commands and See it work lines alike) must parse: after an optional `-C <path>`, its words name a
  command, then a subcommand at each level that has them, before the first flag or placeholder. `agentflow graph
  frobnicate` fails, and so does `agentflow sync`.
- **F3 — every tab has one owner.** The header tab ids (`id="tab-<id>"` in `dashboard.html`) and the run-page tab keys
  (the keys of `RUN_TAB_LABEL` in `run.js`) each appear as a token on exactly one feature's **Dashboard:** line. A token
  that names no tab fails.
- **F4 — every feature is whole.** Ids match the pattern and are unique. Each feature has a See it work line, a Code
  line and at least one surface line. Every Code link resolves, relative to `docs/`, to a file that exists in the
  repository. At least one link points under `agentflow/`.
- Each check collects every miss and asserts on all of them at once. Each message says what is wrong, where, and what
  to write:

  ```
  `agentflow graph links confirm` is a command (flow.py's build_parser) that no feature in docs/feature-map.md owns.
  Every operator-facing command has exactly one owner (CLAUDE.md, "Invariants"): add it to the **Commands:** line of
  the feature it belongs to (`graph-links` owns the other `graph links` commands), or add a feature.
  ```

  The hint in parentheses names the feature that owns the command's nearest sibling, when one exists.

## Wiring

- **The pack's `portability` gate** runs `test_feature_map.py` beside `test_portability.py`, so a build task that
  adds a command fails right there. `.agentflow/**` is forbidden in a run, and the pack is always read from the main
  checkout, so a human makes this edit in the main checkout. If `invariant-checks` has landed, its file stays in the
  same command.
- **CLAUDE.md**: a bullet under "Invariants that changes must keep": a new or renamed command, dashboard tab or
  operator-facing behaviour updates `docs/feature-map.md` in the same change, and feature ids never change. It also
  gets a line in the design-docs list.
- **Playbook §1** gets one sentence pointing to the map as the list of what agentflow does.
- **CHANGELOG.md** gets one `Added` line. The version bump follows CLAUDE.md, like every PR.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_map.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_feature_map.py --import-mode=prepend -q   # the gate
uvx ruff@0.17.4 check .                        # must print "All checks passed!"
bin/agentflow validate                         # must print "0 warnings" after the pack edit
bin/agentflow graph build && bin/agentflow graph why agentflow/hitl.py   # after merge: lists docs/feature-map.md
```

The full suite runs in CI only (the `test` check).

## Project structure

```
docs/feature-map.md                    new: the map
agentflow/tests/test_feature_map.py    new: checks F1-F4
.agentflow/config.yaml                 the portability gate's command (a human's edit in the main checkout)
CLAUDE.md, docs/agentflow-playbook.md  as "Wiring" says
CHANGELOG.md, pyproject.toml, agentflow/pack.py   the changelog line and the version bump
```

## Code style

These are ordinary engine tests, written the way `test_invariants.py` is specified: module-level helpers that take
the texts and the parser as arguments, plain `assert`, and one test per rule.

```python
def test_every_command_has_exactly_one_owner():
    owners = _command_owners(_features(MAP.read_text()))
    hits = [_unowned(path, owners) for path in _leaf_commands(build_parser()) if len(owners.get(path, ())) != 1]
    assert not hits, "\n\n".join(hits)
```

In the map: short sentences in the operator's words. A See it work line says what to run and what to look for in the
output. It never says "check that it works".

## Testing strategy

- The checks are tests themselves, and they pass on the change's own tree.
- Each rule is also tested on a synthetic map and a small `argparse` parser built in the test: an unowned command, a
  command owned twice, a stale command, a nested subcommand written without its parent (`agentflow diagram trace`),
  a `-C <path>` prefix, a stale tab token, a tab owned twice, a duplicate id, a bad id, a feature with no See it work
  line, a dead Code link, and a feature whose only links are outside `agentflow/`. Each one fails or passes with the
  expected message.
- No test calls a model, `gh` or the network.

## Boundaries

- **Always:** keep every message in the form "what, where, the rule, the fix". Run `uvx ruff@0.17.4 check .` and the
  gate's two files before calling the work done. Bump the version as CLAUDE.md says.
- **Ask first:** renaming an id in the table above once the plan is approved. Adding a surface kind beyond Commands,
  Dashboard, Files and GitHub. Making the engine read the map.
- **Never:** change engine behaviour or a command's interface to fit the map. Write a See it work line that wasn't
  checked against the real command's output. Name a company, a person or an Azure DevOps organization in the map.

## Success criteria

1. `docs/feature-map.md` exists in the format above, and `test_feature_map.py` passes on the change's tree.
2. All 51 leaf commands of `build_parser()` and all 16 tabs (8 header, 8 run-page) each have exactly one owner.
3. Adding a subcommand to `flow.py` without a map entry fails F1, and the message names the command and the owner of
   its nearest sibling. Owning a command in two features fails F1.
4. A backtick span `agentflow graph frobnicate`, anywhere in the map, fails F2.
5. Adding a header tab to `dashboard.html` or a key to `RUN_TAB_LABEL` without a token fails F3, and so does a token
   for a tab that doesn't exist.
6. Deleting or renaming a file a Code link points to fails F4 and names the feature and the link.
7. The pack's `portability` gate runs the new file, and `bin/agentflow validate` prints `0 warnings`.
8. Every safe See it work command (one with no `(needs a run)` or `(calls a model)` marker) was run on the change's
   tree, and its output shows what the line says. Every marked command, and every line that only describes a
   dashboard view or a GitHub result, was checked against the code its feature links to, with the file and line
   named. The plan's verify task records both lists.
9. `agentflow explain` output is byte-identical (`test_explain_golden.py` passes), and the only changes under
   `agentflow/` are the new test and `pack.py`'s version.
10. After merge and `agentflow graph build`, `agentflow graph why agentflow/hitl.py` lists `docs/feature-map.md`.

## Out of scope (deferred)

- **Giving the map to a run's prompt** (a verify brief, a `{features}` placeholder, or a pack key that names a map).
  That's `verify-proof`'s decision, made along with what verify must cite.
- **Running the See it work lines automatically** (a CLI smoke harness, a headless dashboard driver). These are the
  proposal's "reusable verification drivers" (§4.2 item 2), and `verify-proof` decides whether they're in.
- **Property-based UI checks and state-chart diagrams** (proposal §4.2 item 3). Not in this map's V1.
- **Checking that every engine module is linked from some feature.** Many modules (`safeio.py`, `events.py`) are
  plumbing that no operator sees, so a rule would force fake links.
- **Settings controls one by one.** The `settings` feature owns the page. Each key's line is playbook §14's, and
  `invariant-checks` B2 checks that each key has a field.
- **Pinning ids against renames** with a baseline. The CLAUDE.md invariant and review cover it for V1.

## Open Questions

None.

**Resolved (2026-12-10, grilling)**

1. *Runner behaviour with no command or tab:* in V1, with `claims`, `machine-sharing` and `gates` added to the
   first list, for 15 features.
2. *Ownership:* exactly one owner per command and tab. A See it work line may name a command it doesn't own.
3. *Tab names:* `tab:`/`run-tab:` tokens, each written after its visible label.
4. *See it work commands:* safe to run unattended. The preamble states the rule, nothing tests it, and an unsafe
   command is marked `(needs a run)` or `(calls a model)`.
5. *GitHub and Files lines:* not checked against the code in V1.
6. *Success criterion 8:* run every safe line, and check the marked or view-only lines against the code they cite.
