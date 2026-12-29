# agentflow harness

A headless runner that drives Claude Code or Codex through a config-driven workflow (`define → plan → build → verify → review → ship`), ending with a PR ready for review.

Each step is one agent session (`claude -p` or `codex exec`). The runner, not the model, walks the phases, checks conditions from files and git, runs your quality gates, commits, pushes and opens the PR. You answer questions, approve the spec and the plan, and merge. agentflow never merges.

- **Project-agnostic engine, per-project pack.** The engine (`agentflow/`) names no project. A repository's `.agentflow/config.yaml` states only what differs from the engine defaults and a starter (`python-uv`, `node-pnpm`, `go` or `docs-only`).
- **Lanes.** `feature` (spec → plan → per-task build → verify → review → ship), `bug` (debug → failing regression test → fix → verify → review → ship) and `vuln` (patch a Dependabot alert or a GitHub advisory, with a probe that must name the advisory before the patch and no longer after it). A pack lists the lanes it uses and can add its own.
- **Safety.** Agents work in their own git worktree. They can't commit, push, edit the pack or touch forbidden paths, and only the runner commits. Budgets are hard stops.
- **Human in the loop, only when needed.** After `plan`, resolver sessions, refine rounds and CI fix rounds settle most stops. What's left goes to the inbox (`agentflow inbox`) or the local dashboard.
- **A backlog and a workspace.** `backlog.yml` is the team's work list (`agentflow backlog`, one claim per item on `origin` so two people never start the same one), and `agentflow queue` runs the ready items in parallel under machine-wide run slots and usage windows. A user-level workspace spans several repositories: `status`, `inbox`, `agents`, `next` and `doctor` take `--all`, and one dashboard serves them all.
- **Keeps a ready PR mergeable.** With `ci.keep_mergeable`, `agentflow sync-prs` merges the base branch into a finished run's conflicting PR and waits for CI again. Only a lane listed in `ci.auto_merge` ever lets the runner merge its own PR, and no lane does by default.
- **Learns from its runs.** `agentflow retro` proposes lessons from finished runs as a draft PR, and `agentflow lessons`, `agentflow scorecard` and `agentflow metrics` measure whether they helped and where time and money went.
- **A knowledge graph, off by default.** With `graph.enabled: true`, `agentflow graph build` indexes the base branch (a repository, its docs, its backlog and its finished runs), a run reads a pinned copy of it as context, and `agentflow graph query|show|why|impact|diagram`, `agentflow ask` and `agentflow graph mcp` read it for you or for your own MCP client. It can link the repositories of your workspace.

## Requirements

Python 3.12+, [`uv`](https://docs.astral.sh/uv/), `git` with an `origin` remote, access to that remote's host (the GitHub CLI `gh` signed in for a GitHub repository, a connection for a GitLab one), and Claude Code (or the Codex CLI) signed in. `agentflow doctor` checks all of them. The other hosts have their own chapters in the playbook: Azure DevOps ([§19](docs/agentflow-playbook.md#19-azure-devops)), GitHub Enterprise ([§20](docs/agentflow-playbook.md#20-github-enterprise)) and GitLab ([§21](docs/agentflow-playbook.md#21-gitlab)).

## Setup

Ask your coding agent to follow [SETUP.md](SETUP.md): *"Follow SETUP.md and set up agentflow."* It asks one short question at a time, shows the full plan once, then installs and configures everything. To set it up by hand, see [the playbook](docs/agentflow-playbook.md) (§3 one-time setup, §13 using agentflow in another repository).

The short version:

```bash
uv tool install --from /path/to/agentflow-harness agentflow   # once; add --reinstall after pulling engine changes

cd /path/to/your-repo
agentflow init --baseline          # writes a sparse .agentflow/config.yaml and runs your gates once on the base branch
agentflow doctor                   # agent CLIs and logins, gh, origin, Docker, the state dir, gate programs
agentflow validate                 # must print "0 warnings" (set gates_confirmed: true once you've checked the gates)
agentflow explain feature --module <id>       # what would run, with no agent calls
agentflow run feature --module <id> --dry-run # the exact commands; creates nothing
agentflow run feature --module <id>           # start; it stops when it needs you
agentflow inbox                    # answer / approve / reject what it asks
agentflow dashboard                # or use the local board (127.0.0.1, token in the URL); its Settings page edits your user file and the pack
agentflow backlog list             # a backlog pack's work list (`backlog.yml`); `agentflow queue` starts the ready items
```

## Using the knowledge graph and the MCP server

The knowledge graph is an index of your repository's code, docs, backlog and finished runs. You search it with `agentflow graph`, a run reads it as context, and an MCP client such as Claude Code can call it as tools. It is off by default, runs no model, and indexes only the committed base branch (`origin/main`), never your working tree: merge and `git fetch` before you expect a change to show up. The full guide is [playbook §18](docs/agentflow-playbook.md#18-the-knowledge-graph), "Getting started, step by step" and "Using the MCP server, and testing it".

```bash
# 1. Turn it on: add `graph: {enabled: true}` to .agentflow/config.yaml, then
agentflow validate                      # still "0 warnings"
agentflow graph build                   # once, while online (it downloads the language parsers); later builds are deltas
agentflow graph status                  # the indexed commit, counts and languages; compare with `git rev-parse origin/main`
agentflow doctor                        # "graph search" and "graph index" say ok

# 2. Use it yourself
agentflow graph query "retry a step"    # find nodes by word, with file:line
agentflow graph show path/to/file.py    # a file and what links to it
agentflow graph why path/to/file.py     # the docs, runs and PRs that explain it
agentflow graph impact --path path/to/file.py   # who imports it
agentflow graph diagram module path/to/file.py  # the same, as Mermaid
agentflow ask "where is X released, and who calls it?"   # one read-only Claude session; costs cents

# 3. Runs use it with no more setup: each run pins a copy and its prompts get a "Where to look" block
```

**The MCP server** (`agentflow graph mcp`) serves eight read-only tools (`graph_status`, `graph_query`, `graph_show`, `graph_why`, `graph_impact`, `graph_diagram`, `graph_flow`, `graph_card`) over stdio. Build the index first, then test it in this order:

```bash
# a. By hand, with no client. Expect four reply lines; the last is an expected isError ("missing required argument: text")
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"smoke","version":"0"}}}' \
  '{"jsonrpc":"2.0","method":"notifications/initialized"}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
  '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"graph_query","arguments":{"text":"retry a step","limit":2}}}' \
  '{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"graph_query","arguments":{"limit":2}}}' \
  | agentflow graph mcp

# b. Register it (agentflow writes no MCP config). Claude Code:
claude mcp add agentflow-graph -- agentflow -C /absolute/path/to/repo graph mcp
claude mcp get agentflow-graph          # then in a session: "call graph_status, then graph_query for <a word from your code>"
# Codex: add [mcp_servers.agentflow-graph] with command = "agentflow", args = ["graph", "mcp"] to config.toml

# c. The automated tests: no model, no network, about 40 seconds
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_mcp.py agentflow/tests/test_ask.py \
  agentflow/tests/test_ask_cli.py agentflow/tests/test_graph_diagram.py --import-mode=prepend -q
```

If a tool answers `no index yet` or finds nothing you expect, see the knowledge graph rows of the [troubleshooting table](docs/agentflow-playbook.md#troubleshooting-1).

## Documentation

| Read | For |
|---|---|
| [ARCHITECTURES.md](ARCHITECTURES.md) | how the engine is built: module map, run lifecycle, state, safety model, diagrams. Start here to contribute |
| [docs/agentflow-playbook.md](docs/agentflow-playbook.md) | operating runs: the cheat sheet (§10), troubleshooting (§12), other repositories (§13), every config key (§14), lessons and retros (§15), the backlog (§16), several repositories (§17), the knowledge graph and its MCP server (§18) |
| [docs/proposals/agentflow-harness-proposal.md](docs/proposals/agentflow-harness-proposal.md) | the design and its rollout slices |
| [docs/specs/](docs/specs/) and the `docs/agentflow-*-proposal.md` files | one proposal per module (backlog file, conformance, cost, dashboard UX and settings, workspace, vuln fix, knowledge graph K1–K8, doubt review, …) |
| [docs/plans/](docs/plans/) | implementation plans, kept as records |
| [CLAUDE.md](CLAUDE.md) / [AGENTS.md](AGENTS.md) | rules for coding agents working in this repository |
| [CHANGELOG.md](CHANGELOG.md) | what changed in each version |

## Contributing

This repository runs agentflow on itself: its pack is [`.agentflow/config.yaml`](.agentflow/config.yaml), with the `feature` and `bug` lanes.

```bash
# the test file you touched (the full suite, agentflow/tests, takes 25-60 min: run it before you finish)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_pack.py --import-mode=prepend -q

uvx ruff@0.17.4 check .        # required: CI runs this exact command
bin/agentflow validate         # runs the engine straight from this checkout
```

Before you open a PR, read [ARCHITECTURES.md §15](ARCHITECTURES.md#15-contributing-the-checklist-that-follows-from-the-architecture) and the invariants in [CLAUDE.md](CLAUDE.md). The main ones: stdlib + `pyyaml` only, no project names in the engine, the `explain` golden files never change, every config key ships with its Settings field, `validate` check, test and playbook line, and every user-visible change gets a `CHANGELOG.md` line.

## Changes

See [CHANGELOG.md](CHANGELOG.md) for what changed in each version.
