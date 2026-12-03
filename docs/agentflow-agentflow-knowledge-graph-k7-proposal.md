# Spec: knowledge graph slice K7 — `agentflow ask`

Status: proposed

**Depends on:** agentflow-knowledge-graph-k2

Slice K7 of the knowledge graph proposal (`docs/agentflow-knowledge-graph-proposal.md`, §8 "`agentflow ask`", the
rollout table, decision 7), from GitHub issue #77. K2 has shipped: a run pins the store, read-only roles may run
`agentflow graph status|query|show|why|impact`, and the CLI accepts `AGENTFLOW_GRAPH_SNAPSHOT` only as
`<runs root>/<run id>/graph.sqlite`. K7 adds one command a person types outside a run, `agentflow ask "<question>"`,
which spends one read-only model session to answer a question from the index, and prints only the parts of the
answer whose citations the runner could check.

## Objective

A person working in a repository asks a question that needs several nodes put together, and gets a short answer in
which every sentence names the files and lines it rests on. The free commands (`graph query|why|show`) cost nothing,
but each one returns ranked nodes, one node's reasons, or one file's contents: the person still has to join them.
`ask` does the joining with one session, and the runner, not the model, decides what is shown.

Questions that motivate it (q1), each answerable from the index of this repository but by no single free command:

1. "Which commands refuse to run inside an agentflow run, and where is each refusal?" (`graph query` ranks nodes that
   mention `AGENTFLOW_RUN`; it cannot say which of them refuse.)
2. "What happens to a run's pinned graph snapshot when the run is cancelled or archived?" (the answer spans
   `graph_pin.py`, `run_control.py` and `pipeline.py`; `graph why` needs a node id to start from.)
3. "Where does the runner decide that a question goes to a human instead of taking its recommended option?"
4. "How does a failed gate become the affected-tier run of the next fix round?" (`gates.py`, `gate_report.py`,
   `lanes.py`.)
5. "Which stops can a resolver session never resolve, and where is that list?"

The backlog's `ready` mark on `agentflow-knowledge-graph-k7` is the human's go-ahead for this conditional slice (q1).

What K7 delivers:

- `agentflow ask "<question>" [--json]`, with `-C <path>`; no `--all` (q8).
- One read-only session per ask, of the role `review` (a `read_only_roles` role), whose only extra tool is
  `agentflow graph status|query|show|why|impact` against a copy of the store pinned for that ask (q3, q6).
- Structured claims: the session returns each sentence with the node ids it cites; the runner keeps a claim only if
  every id it cites resolves in the pinned copy, and prints `not found in the index` when no claim is left.
- The session's cost printed after the answer, metered into the usage governor's window; with `usage.governor: on`
  an ask the governor would hold is refused at once with the governor's reason (q5).
- A small record per ask under the runs root, like a retro's, that no lane, signal, scorecard, retro digest or graph
  build ever reads (q4).

Not in K7:

- The ask box on the dashboard's Graph tab. K6 builds the Graph tab and takes the box as an item of its spec (q2).
- `--all`, or asking several repositories in one command (q8).
- An MCP tool for `ask` (proposal §13 already excludes it).
- A config key (q7). `ask` works only when `graph.enabled` is true and a store exists.
- Any write to the graph. Nothing an ask says, asks or cites is indexed (proposal §8); `graph_runs.py` skips ask
  records.

## Assumptions

1. The store built by `agentflow graph build` is the index an ask reads; the ask never builds it, never downloads the
   parser's packages and never parses repository bytes (q3, q7).
2. The live store can be copied the way `graph_pin._copy` copies it for a run (`COPY_MAX`, a regular file, no
   symlink), without a build first.
3. The engine's existing read-only role call (`AgentCall(read_only_role=True, graph_snapshot=..., graph_cmd=...)`)
   already gives a session the graph allow list (`agents.graph_allow`, `GRAPH_READ`), `Write` only into its `out/`
   dir and no MCP. If the plan finds that it does not hold for a call made outside a run, the gap is closed in
   `agents.py` under the security overlay, not by a new allow rule.
4. The pack's Claude agent (`agents.claude`) is the agent of every ask; a pack whose default agent is Codex still
   uses Claude for `ask`, because only the Claude call has the graph allow rules. When the Claude agent can't be
   used, the ask is refused (§1, q10).
5. An ask is short: one question, one session, a fixed engine cap on turns and time (q7), and an answer of at most
   20 claims.

## Design

### 1. Preconditions, checked before anything is created

`agentflow ask` refuses, prints one line naming the reason, starts no session and writes nothing, when:

| Check | Message (shape) | Exit |
|---|---|---|
| `AGENTFLOW_RUN` or `AGENTFLOW_GRAPH_SNAPSHOT` is set (as `graph build` refuses) | `ask is refused inside an agentflow run` | 2 |
| `graph.enabled` is not true | `the knowledge graph is off (graph.enabled)` | 2 |
| no store, or the store fails `graph_store.open_read` | `no index yet: run agentflow graph build` | 2 |
| the question is empty, over 2,000 characters, or holds a control character other than a newline | `the question is empty, too long or holds control characters` | 2 |
| `agents.claude` is missing from the config, or its CLI is not on `PATH` or not logged in (the `doctor` probe, whatever the pack's default agent is, q10) | `ask needs the Claude agent: <reason>` | 2 |
| `usage.governor: on` and `governor.start_gate(...)` returns a reason | `usage governor: <reason>` | 2 |

With `observe` or `off`, the governor never refuses; an ask still meters its session (§5).

### 2. The ask record

An ask is an engine pipeline record, as a retro is: `ASK_PIPELINE = "ask"` joins `state.ENGINE_PIPELINES`, made with
`Run.create(cfg, repo, ASK_PIPELINE, params, engine_pipeline=True)`, under the runs root, holding `events.jsonl`,
`state.json` and the session's `out/` result. `validate` refuses a lane or phase named `ask`, as it refuses `retro`.

- It holds the question, the session's id and metrics (cost, tokens, turns), the pinned commit, the claims kept and
  the claims dropped with each one's reason. It never holds the rendered answer as a separate artefact.
- It is never a lane run: not on the board, in the inbox, in `agents`, in `next` or `queue`; never resumed (a stopped
  ask is finished as it stands); never read by `signals.py`, `scorecard.py`, `retro.py`'s digest, `metrics` of lane
  runs or `graph_runs.py` (q4). `views.py` treats it as it treats a retro record.
- Its events: `ask_started` (the question's length and hash, not the text; the pinned commit), the session's usual
  `agent_started`/`agent_finished` events, `ask_answered` (claims kept, claims dropped and their reasons, cost), or
  a stop (`read_only_edit`, `blocked`, `cancelled`, `failed`).
- One ask at a time per repository: a lock beside retro's (`runs/ask.lock`); a second ask while one runs is refused
  with exit 2. SIGTERM and SIGHUP finish the record as `cancelled`, as `retro._signals_interrupt` does.

### 3. The pinned copy

After the preconditions, the ask copies the live store into `<runs root>/<ask id>/graph.sqlite` (a
`graph_pin.pin_copy`, the copy half of `graph_pin.pin` with no build), and, when the user's `workspace.graph` is on
and this repository's `graph.share` is not `none`, its rows of the workspace's links into
`<runs root>/<ask id>/links.sqlite`, through the same gates as `graph_pin._links` (HTTP rows only for a pair
`workspace.calls` declares). The session reads that copy (`AGENTFLOW_GRAPH_SNAPSHOT`), and the citation check opens
the same copy, so a `graph build` that runs meanwhile changes neither (q3). `graph_pin.release` removes both files
when the ask ends, whatever its end. A copy that fails ends the ask before the session, exit 2, with the reason.

### 4. The session

- Where: a detached, throwaway worktree at the pinned copy's indexed commit, in the state dir, removed at the end
  (as `retro._Retro.go` adds one on `fork_from`). The session's reads then match the lines its citations name, and
  the user's uncommitted edits in the main checkout can neither leak into an answer nor be taken for the session's
  own edit (q9).
- How: `AgentCall(read_only_role=True, graph_snapshot=<pinned copy>, graph_cmd=graph_pin.entry_command(...),
  graph_dir=<graph dir>, max_turns=ASK_MAX_TURNS, ...)` with the step `Step(id="ask", type="agent", role="review")`,
  the agent from `agents.claude` and its model from `resolve_model`. Tools: `Read`, `Grep`, `Glob`, read-only git,
  `agentflow graph status|query|show|why|impact` (exactly `agents.GRAPH_READ`, q6), and `Write` only to its result
  file. No MCP server.
- Caps (engine constants, q7, q13): `ASK_MAX_TURNS = 30`, `ASK_TIMEOUT_S = 600`. A session that runs out returns no
  result and the ask prints `not found in the index` with the reason `no result`.
- Read-only: the worktree's git state and tree are compared before and after (`gitops.git_state`, `tree_state`) as
  retro does; any tracked or untracked change stops the ask as `guard_violation` with the kind `read_only_edit`,
  prints no claim and exits 1. Cost is still printed and metered.
- The prompt, `agentflow/prompts/ask_step.md` (a pack may override it, as any engine prompt), names the question as
  data between markers, tells the session to look things up with `{graph_cmd}` and to return claims, and carries
  the shared `_preamble.md` and `_result.md`. No `{context}` pack and no `{lessons}`: the ask is not a lane step.

### 5. Cost and the governor

The session runs inside `governor_lane._metered`, so it enters and leaves the machine-wide window file and its
readings reach the governor in every mode (q5). Before the session, with `usage.governor: on`,
`governor.start_gate(usage, governor.account_of(cfg))` decides: a reason refuses the ask (§1). An interactive
command never waits. After the answer, the CLI prints one cost line from the session's metrics:
`cost: $0.12 · 41k tokens · 9 turns`. `--json` carries the same numbers.

### 6. The result contract and the citation check

The session writes its result with `status: "done"` and `signals.claims`, a list of at most 20 items:

```json
{"status": "done", "summary": "...", "signals": {"claims": [
  {"text": "graph build refuses inside a run.", "cites": ["agentflow:function:agentflow/flow.py#_graph_build"]}
]}}
```

`ask.py` (pure: it reads no file and no clock) checks each claim, failing closed:

- `text` is a string of 1-500 characters after control characters are stripped; `cites` holds 1-5 strings.
- Each cited id matches `context_pack.SAFE_ID` and is looked up with `graph_store.node(conn, id)` on the pinned copy
  only. It is never parsed into a path, a query or SQL.
- A claim is kept only if every id it cites resolves to a node whose `trust` is not `model` and whose kind is not
  `answer` or `pr` (the nodes the context pack never shows, q11), so a model's earlier words cannot back a claim.
- A claim that fails is dropped whole, with one reason: `unknown_node`, `bad_id`, `model_node`, `no_cites`,
  `bad_text`. More than 20 claims: the first 20 are checked and the rest dropped as `over_cap`. The caps (20 claims,
  5 citations, 500 and 2,000 characters) are engine constants (q13).
- A result that is missing, not `done`, or has no `signals.claims` list counts as zero claims.

No claim left: the answer is `not found in the index`, exit 0.

### 7. What the CLI prints

An illustration (the lines are made up):

```
$ agentflow ask "Which commands refuse to run inside an agentflow run?"
answer (model text, checked citations only):
  - graph build refuses inside a run.
      agentflow/flow.py:1873
  - ask refuses inside a run, as graph build does.
      agentflow/flow.py:2101
dropped: 1 claim (unknown_node)
cost: $0.09 · 33k tokens · 7 turns
```

- The heading marks the claims as model text (proposal, Security). Each claim's text is printed after control
  characters are stripped; each citation is rendered by the runner from the node in the pinned copy as
  `path:line` (`path` alone when the node has no line), never from what the model wrote.
- Dropped claims are counted with their reasons (`unknown_node`, `bad_id`, `model_node`, `no_cites`, `bad_text`,
  `over_cap`) and their text is never printed, in the plain output or in `--json` (q12).
- `--json` prints one object: `{"question_sha": ..., "commit": ..., "claims": [{"text": ..., "cites": [{"id": ...,
  "path": ..., "line": ...}]}], "dropped": [{"reason": ...}], "found": bool, "cost": {...}, "record": "<ask id>"}`.
- `-C <path>` runs the ask in that repository, as for every command. There is no `--all`.
- Exit codes: 0 an answer or `not found in the index`; 1 the session stopped (`read_only_edit`, `blocked`,
  `failed`, `cancelled`); 2 refused before any session (§1).

## Commands

```bash
agentflow ask "Which commands refuse to run inside an agentflow run?"
agentflow ask --json "What happens to a run's pinned snapshot when it is cancelled?"
agentflow -C ../other-repo ask "Where are the auto-merge rules?"

# Development
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ask.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ask_cli.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate
```

## Project structure

New:

- `agentflow/ask.py`: the pure rules: question checks, `parse_claims`, `check_claims` (over a lookup function),
  the drop reasons, `render_text`, `render_json`.
- `agentflow/ask_run.py`: `run_ask(cfg, repo, question, *, as_json) -> int`: preconditions, the record, the pin,
  the worktree, the metered session, the check, the print, the clean-up.
- `agentflow/prompts/ask_step.md`: the session's prompt.
- `agentflow/tests/test_ask.py`, `agentflow/tests/test_ask_cli.py`.

Changed:

- `agentflow/flow.py`: the `ask` subcommand (`--json`, the inside-a-run refusal).
- `agentflow/state.py`: `ASK_PIPELINE` in `ENGINE_PIPELINES`; `agentflow/config.py`: the name in `validate`'s
  refusal next to `RETRO_PIPELINE`.
- `agentflow/graph_pin.py`: `pin_copy` (copy and links with no build), shared with `pin`.
- `agentflow/views.py`, `agentflow/retro.py`, `agentflow/signals.py`, `agentflow/scorecard.py`,
  `agentflow/graph_runs.py`: skip ask records.
- `agentflow/agents.py` only if Assumption 3 does not hold (security overlay).
- Docs: playbook §18 (an "Asking the index" part) and §10 cheat sheet, `ARCHITECTURES.md` §5, `CLAUDE.md`'s
  commands and engine paragraphs, `CHANGELOG.md`.

## Code style

```python
def check_claims(claims: list[dict], lookup: Callable[[str], Node | None],
                 *, cap: int = MAX_CLAIMS) -> tuple[list[Claim], list[Dropped]]:
    """Keep a claim only if every id it cites resolves to a node the runner may show; fail closed."""
```

Pure rules in `ask.py`, the effects in `ask_run.py`, as `precedent.py`/`precedent_lane.py` split them. Messages are
one plain line. No project string in any engine file (`test_portability.py`).

## Testing strategy

All with `fake_agent.py` and the `python` fixture pack, a store built in a temp repo; no real model.

- `test_ask.py` (pure): a valid claim is kept; a claim with one unknown id is dropped whole; ids that fail `SAFE_ID`,
  a `model`-trust node, an `answer` or `pr` node, empty `cites`, over-long text and the 21st claim are dropped with
  their reasons; control characters are stripped; no claim left gives `found: false`; rendering builds `path:line`
  from the node, never from the claim.
- `test_ask_cli.py`: a scripted answer with one bad citation prints the good claim with its `path:line` and
  `dropped: 1`; a scripted answer with only bad citations prints `not found in the index` (issue acceptance 1); a
  fake session that writes a file stops as `read_only_edit`, exit 1, no claim printed (acceptance 2); the session's
  cost is printed and its readings reach the governor's window file, and with `usage.governor: on` and a held window
  the ask is refused with exit 2 and no session started (acceptance 2, q5); refusal inside a run, with the graph off,
  and with no store, each starting no session; the pinned copy is the store the session's env names, is unchanged by
  a build during the ask, and is gone afterwards; the record exists, is skipped by `signals`, the scorecard, the
  retro digest and `graph_runs`, and is not on the board; `--json` shape; `validate` refuses a lane named `ask`.
- Off means unchanged: the full suite, the golden `explain` files, `ruff`, `validate` (0 warnings) and
  `test_portability.py` pass with no change (acceptance 3).

## Boundaries

- **Always:** check every citation against the pinned copy before showing it; render citations from the store;
  mark claims as model text; meter the session; remove the pinned copy and the worktree at the end; refuse inside a
  run.
- **Ask first:** any change to `agents.py`'s allow rules (security overlay); raising the turn or time caps; adding a
  config key; showing dropped claims' text.
- **Never:** write anything an ask says into the graph or a lessons file; pass the question into SQL, a path or a
  shell (it reaches FTS only through the session's `graph query`, as a bound, escaped parameter); give the session a
  write tool beyond its result file, an MCP server or a graph subcommand outside `GRAPH_READ`; build the store or
  download packages from `ask`; resume an ask; change the golden `explain` files.

## Success criteria

1. A fake-agent answer with one bad citation loses that claim and keeps the others; one with no claim left prints
   `not found in the index` (issue acceptance 1).
2. An edit by the session stops the ask as `read_only_edit`, and the session's cost reaches the governor's window in
   `observe` and `on`; with `on` and a held window the ask is refused before any session (acceptance 2, q5).
3. Every printed citation is a `path:line` of a node in the ask's pinned copy, of a kind and trust the context pack
   may show.
4. No ask leaves a pinned copy, a links copy or a worktree behind, and no ask record reaches signals, the scorecard,
   the retro digest or the graph.
5. With the defaults (graph off), the suite, the golden `explain` files, `ruff`, `validate` (0 warnings) and
   `test_portability.py` pass unchanged (acceptance 3).

## Amendments to the proposal

- §9 "The CLI": `-C` works for `ask`; `--all` does not (q8).
- Rollout table, K7 row: "the Graph tab's box" moves to K6; K6's spec (`agentflow-knowledge-graph-k6`) takes the ask
  box as an item (q2). The plan updates the K6 backlog row's notes to say so.
- §8: an ask pins a copy of the live store (no build) and records itself like a retro (q3, q4); with
  `usage.governor: on` an ask the governor would hold is refused, not held (q5).

## Decisions

Settled by a human on 2026-12-02 (`questions.md`, all option A):

- q1: the backlog's `ready` is the go-ahead; the spec lists example questions the free commands cannot answer.
- q2: CLI only in K7; K6 adds the ask box when it builds the Graph tab.
- q3: pin a copy of the live store per ask (no build, no download), used by the session and the citation check,
  removed at the end.
- q4: a small record under the runs root, excluded from lane runs, signals and the scorecard, never in the graph.
- q5: with `usage.governor: on` a held ask is refused at once with the governor's reason; `observe` runs and
  records; the cost always reaches the governor.
- q6: the same graph allow list and cross-repository gates as a run's read-only roles; nothing new.
- q7: no new config key; gated by `graph.enabled` and an existing store; fixed engine caps; refused inside a run.
- q8: structured claims, runner-rendered citations, model text marked, `--json` and `-C`, no `--all`.

Settled by a human on 2026-12-02 (grill round, `questions.md`, all as recommended; this list continues the one above):

- q9: the session runs in a detached throwaway worktree at the pinned copy's indexed commit, in the state dir,
  removed at the end (§4), not in the main checkout.
- q10: `ask` always uses `agents.claude`, whatever the pack's default agent, and is refused with a one-line reason
  (exit 2) when the Claude agent can't be used (§1, Assumption 4).
- q11: a claim may never cite a `model`-trust node, an `answer` node or a `pr` node, the test the context pack
  applies; such a claim is dropped as `model_node` (§6).
- q12: dropped claims are counted with their reasons and their text is never printed, in the plain output or in
  `--json` (§7).
- q13: the proposed caps (`ASK_MAX_TURNS = 30`, `ASK_TIMEOUT_S = 600`, 20 claims, 5 citations per claim, 500
  characters per claim, 2,000 per question) are engine constants; the plan may tune them, as constants only, with the
  reason recorded in the plan (§4, §6).

## Open Questions

None. The five questions of the grill round are settled as q9-q13 above.

## Next step

A human approves this spec by editing its status line. Then `writing-plans` writes
`docs/plans/YYYY-MM-DD-agentflow-harness-k7.md`. The work may touch `agents.py` (Assumption 3), a security-overlay
path, so the plan and review use the `security-and-hardening` skill and the `security-auditor` agent.
