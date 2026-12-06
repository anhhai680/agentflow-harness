# Spec: knowledge graph slice K9b-ctx — the card and the flow in a run's prompt

Status: proposed

**Depends on:** agentflow-knowledge-graph-k9b

Slice K9b-ctx of `docs/agentflow-agentflow-knowledge-graph-k9-proposal.md` (status `approved`), split from K9b by
`docs/specs/agentflow-knowledge-graph-k9b.md` (its Amendment 1 and Decision 2). It builds the prompt part of the
proposal's §7 "Cost: in a run and through MCP", under Decisions 14 and 26. The walk (`graph_walk.flow`, out and in, the
walk-time handler, the fallback files) and the card (`graph_card.card`) are K9b's and are used here as built. The
context pack, its seeds, its ranking, its line rules, the "Used outside this repository" group, the pinned snapshot
and links, `takes_context`, `context_injected` and `graph_stale` are K2's and K3a's
(`docs/specs/agentflow-knowledge-graph-k2.md`, `docs/specs/agentflow-knowledge-graph-k3a.md`) and stay as built,
except where this spec says otherwise.

This spec settles:
- which steps get the card, which get entry-point flows, and which get the "Reached from" block;
- how a step's entry points are found (task text, `Files:`, changed paths) without echoing the task's text;
- the three blocks' text, their caps and how they share `memory.context_max_tokens`;
- that a prompt with none of the three blocks carries K2's pack byte for byte.

## Objective

After K9b a person or an agent can ask `graph flow` and `graph card`, but a run's agent is told neither unless it
thinks to ask. The define and plan steps still orient themselves by reading files, and a reviewer judging a change to a
service is not told which endpoints reach it. K9 measured this (Assumptions 1 to 3) and set the budget (Decision 26):
the card takes at most 250 of the 800 tokens of `{context}`. K9b-ctx puts three small pointer blocks in that slot:

- **The card**, for a step of the `define` and `plan` phases: the repository's entry points, entities, packages and
  test count, so a spec or a plan starts from the repository's shape, not from a file search.
- **Entry points this step touches**, for any step that takes the context pack: up to two entry points the task names
  or the run changes, each with its handler and that handler's steps one level out, and the tests that reach it.
- **Reached from**, for a review step: the routes an `in` walk reaches from the symbols the run changed, and the tests
  that cover them, so the reviewer knows which endpoints the change can break.

Success is measured on runs, not on the fixtures alone: `turns_to_first_edit` falls and `context_tokens` stays within
its budget (K9 "Observed"), which decides whether Decision 26's share is ever raised.

## Assumptions

Read from the code on 2026-12-05 (`main` at 4c50bdc).

1. **The pack** is built once per first turn of a step in `Executor._prompt` (`GraphLane.context_for` →
   `_pick` → `context_pack.select`), from the run's pinned snapshot only, read-only; a fix, continue, reminder or
   refine turn builds none. `select` fits whole lines into `max_tokens` by `lessons.estimate_tokens` (four characters a
   token), cutting K2's ranked lines first and the impact group's rows second.
2. **The pack's text** is `HEADING`, `LEAD`, the impact group (when the step `takes_impact`), K2's lines, and the
   `_ASK` line naming `why`, `query` and `show` (`context_pack._text`).
3. **A step's task** reaches `_pick` as `sr.extra`: `task_title`, `task_text` and `task_files` (`Files:` paths); a
   top-level `define` or `plan` step has none and is seeded from the backlog item (`item.text`) and its docs.
4. **`changed_since(worktree, base_sha)`** gives the paths the run changed since its fork. Nothing gives the changed
   lines; the snapshot's line numbers are the fork commit's.
5. **Every line is a pointer** built from checked values: a path and a name through `SAFE_ID`, a signature through
   `SAFE_SIGNATURE`, a route rebuilt from its checked key (`context_pack._route`, `graph_http.key_text`); never a
   node's text, summary or signature from prose, and never an `answer`, `pr` or `model`-trust node.
6. **`context_injected`** records `key`, `ids`, `commit`, `digest` and `tokens`; `signals.py` derives
   `context_tokens:<phase>` and `turns_to_first_edit:<phase>` from the run's log.
7. **K9b** gives `graph_walk.flow(conn, root, depth, max_nodes, links, here, *, direction, ...)` over the snapshot,
   with `fallback`, `tests`, `tests_total`, `DNode.branches`, `leaves` and `cut`, and `graph_card.card(conn, label)`.

## Design

### 1. Which steps get which block

All three need what K2 needs: `takes_context` (the graph on, a pinned snapshot, `context_max_tokens` above 0, a
top-level step or its task, wave, implementer or review; never a refine, resolver, reconcile, question-writing or
`mechanical` step).

| Block | Steps | Pure rule in `graph_lane.py` |
|---|---|---|
| Card | a step whose phase (the key's first segment) is in `CARD_PHASES = ("define", "plan")` | `takes_card(cfg, step, key)` |
| Entry points | every step that takes the pack and has at least one entry point (§2) | `takes_flow(cfg, step, key)` (= `takes_context`) |
| Reached from | a step whose role is `review`, outside `CARD_PHASES`, when the run changed a symbol (§4) | `takes_reach(cfg, step, key)` |

A doubt reviewer of the spec or the plan (`spec_review`, `plan_review`) gets the card like the step it reviews; it
gets no "Reached from", since nothing is built yet. The doubt reviewer of the `plan` phase also reads the plan under
review for entry points (§2, source 0), so it can check the plan against the routes the plan names. Phases are named by the engine's defaults as `takes_impact`
already names `plan`; a pack that renames them gets no card, which is safe.

### 2. Finding a step's entry points

At most `ENTRIES_MAX` (2) entry points, the first found in this order, each once:

0. **Named in the plan under review** (the `plan` phase's doubt reviewer only, `doubt.is_doubt_reviewer`). The plan
   is the `plan` step's `output` (`{plan_target}`), which the runner has committed before the review runs. It is read
   with `gitops.read_blob` at the run's runner head (`commit_checks.runner_head`), never from the work tree, at most
   `PLAN_BYTES` (256 KiB); a plan that is missing, larger or not UTF-8 gives no phrases and no event. Its phrases are
   read by the rule of source 1 and come before the item's.
1. **Named in the task's text.** The text is `task_title` and `task_text`, else, for a top-level step, the item's
   `text` from the snapshot. At most `PHRASES_MAX` (8) phrases are read in all (source 0's included), in order of
   appearance, each at most 200 characters:
   - a route key as written (`http:POST:/api/orders`, `grpc:pkg.Svc/Method`, and `screen:/cart` once K9a-node makes
     screens), checked by its grammar;
   - `METHOD /path`, where `METHOD` is one of `graph_http.ROUTE_METHODS` in upper case and the path starts with `/`,
     turned into a template by K3c's token rule (`graph_http`).

   A phrase matches a route node of the snapshot by key equality first, else by `graph_http.match` (K3c's rule). A
   phrase that matches more than `ENTRIES_MAX` routes is ambiguous and gives none. The task's text and the plan are
   model-written and only lookup keys: no part of either is ever written into the pack (every line is rebuilt from
   the matched node).
2. **Declared in the task's `Files:`.** A route whose file is one of `task_files`, or whose handler (the
   `handled_by` target, else K9b's walk-time handler) is in one; by path, then line.
3. **Touched by the run.** The same rule over `changed_since` paths, first `CANDIDATES` paths; by path, then line.

An entry point is a `route` node of the snapshot. Commands, jobs and consumers join when K9d and K9f make them entry
points, with no change here.

### 3. The entry-point block

For each entry point, K9b's walk out from it with `depth=1` and `max_nodes=ENTRY_NODES` (12): the route, its handler
(layer 0), and the handler's steps (layer 1). A step that reaches a type with bindings shows the binding targets on
the same line (the interface hop and the mediator hop are folded into the step, `exact` first, at most
`BRANCHES_SHOWN` (3) and then "and N more"). Tests are pointers, at most 3 per entry point, with the total.

```
Entry points this step touches (one level; `<cmd> flow <key>` for the whole flow):
- route POST /api/orders (Api/Orders.cs:12) -> OrdersController.Create (Api/Orders.cs:14)
  - calls IOrderService.Place (Core/IOrderService.cs:5); bound to OrderService.Place (Core/OrderService.cs:18), FakeOrderService.Place (Tests/Fakes.cs:9) (heuristic)
  - calls PlaceOrder (Core/PlaceOrder.cs:3); handled by PlaceOrderHandler.Handle (Core/PlaceOrderHandler.cs:8)
  - stores Order (Core/Order.cs:7) (heuristic)
  - http POST /payments (Core/OrderService.cs:30) (heuristic), leaves the repository
  - tests: Tests/OrdersTests.cs:10, Tests/ServiceTests.cs:22 (4 in all)
```

- At most `STEPS_SHOWN` (6) step lines per entry point, then `- and N more steps`.
- A `heuristic` edge says `(heuristic)`; a walk that used K9b's fallback adds one line
  `- note: steps in <langs> are references (heuristic)`.
- No `link` node and no cross-repository line: the impact group already carries confirmed links, and continuing a
  flow across repositories is K9d's.

### 4. The "Reached from" block

**Changed symbols.** `gitops.changed_spans(worktree, base_sha)` (new) parses `git diff --unified=0 --no-color
--no-ext-diff <base_sha>` into, per path, the **base-side** line ranges each hunk replaced (a pure insertion counts
as the line before it), so they can be compared with the snapshot, which is at the fork commit. A changed symbol is a
`symbol` node of the snapshot whose span `[line, end]` meets a range of its file, innermost first; at most
`REACH_SEEDS` (20), by path then line. A route or a handler of an entry point already shown in §3 is skipped. A file
added since the fork has no symbols in the snapshot and gives none.

**The walk.** For each seed, K9b's walk `in` with its defaults (`depth` 4, `max_nodes` 60) until `REACH_SEEDS` seeds
are walked or `REACH_WORK` (600) nodes in all have been visited. The routes reached and the tests listed are pooled.

```
Reached from (endpoints and tests that reach what this run changed, as indexed at the fork):
- OrderService.Place (Core/OrderService.cs:18) <- route POST /api/orders (Api/Orders.cs:12), route PUT /api/orders/{} (Api/Orders.cs:30)
- PriceRules.Apply (Core/PriceRules.cs:4) <- no entry point in the index
- tests: Tests/OrdersTests.cs:10, Tests/PriceTests.cs:5 (6 in all)
```

At most `REACH_LINES` (5) seed lines, each naming at most 3 routes and then "and N more"; one tests line of at most
`REACH_TESTS` (5) pointers with the total. A seed reached by no route says so, because "nothing reaches this" is
itself a fact a reviewer uses. The walk stops at routes (K9b Decision 5).

### 5. The card block

`graph_card.card` over the snapshot, computed once per run (kept on the executor, keyed by the snapshot's commit),
rendered in prompt form:

```
Repository card (from the index; `<cmd> card` for the whole card):
- entry points: 12 http, 3 screen
- http POST /api/orders -> OrdersController.Create (Api/Orders.cs:14), 2 tests
- entity Order (Core/Order.cs:7), specified in docs/orders.md:12
- packages: MediatR, Microsoft.EntityFrameworkCore
- tests: 41 files
```

Lines are filled in this order until the card's share is spent, whole lines only: the counts line, the packages line
(at most 10 names), the tests line, then entry-point rows in the card's order (owner, then key) up to `CARD_ENTRIES`
(8), then entities up to `CARD_ENTITIES_SHOWN` (5), then the remaining entry-point rows and entities. One
`- and N more` line is reserved when anything is left out. A repository with no entry point shows
`- entry points: none found`.

### 6. Sharing the budget

`max_tokens = memory.context_max_tokens` stays the whole pack's cap (800 by default; no new key).

- `CARD_SHARE = max_tokens * 5 // 16` and `FLOW_SHARE = max_tokens * 5 // 16` (250 each at 800). The entry-point and
  "Reached from" blocks share `FLOW_SHARE`, entry points first.
- Each block is fitted to its share alone, whole lines, by `estimate_tokens`. What a block does not use is not lent.
- K2's `select` then runs as today with `max_tokens` minus the tokens the blocks used (their text and the blank lines
  around them), so K2's lines and the impact group keep at least `max_tokens - 2 * 250` (300 at 800).
- A block whose heading and first line do not fit its share is left out, and its ids are recorded as dropped.

### 7. The pack's text

```
<HEADING>

<LEAD>

<the impact group, as today>

<the card block>

<the entry-point block>

<the "Reached from" block>

<K2's lines>

<_ASK, extended>
```

When at least one of the three blocks is present, `_ASK` names `flow` and `card` too: ``Ask the index: `<cmd> why
<path>`, `<cmd> query "<text>"`, `<cmd> show <node id>`, `<cmd> flow <entry point>`, `<cmd> card`.`` When none is
present, the pack is K2's (and K3a's) byte for byte: the same text, ids, digest and tokens. The ask line is built only
from `graph_cmd`, which `agents.graph_cmd_ok` checks, and `GRAPH_READ` already lets a read-only role run `flow` and
`card` (K9b §11).

### 8. Line rules

Every line is rebuilt from checked values, like K2's (Assumption 5):

- a path through `SAFE_ID`; a symbol by its `name` through `SAFE_ID` (never its signature); a route through
  `context_pack.route_text` (`http:` and `grpc:` as `context_pack._route` reads them, and `screen:`, whose grammar
  K9a-node added; K2's `_route` itself is unchanged, see Contracts); a package name through `SAFE_ID`;
- never a node's `text` or `summary`, never an `answer`, `pr` or `model`-trust node, and never any of the task's
  text or the plan's (§2);
- a line with any value that fails is dropped and counted, never repaired.

### 9. Events and signals

- `context_injected` gains `parts`: `{"card": <tokens>, "entries": <tokens>, "reach": <tokens>}` (only the blocks
  present), and `entries`: the entry points' node ids. `ids` also carries every node a block line names. Readers that
  ignore unknown keys keep working.
- `memory_truncated` (tier `context`) lists the ids a block's share dropped, as it lists K2's.
- `signals.py` gains no key; `context_tokens:<phase>` already counts the whole pack, and `turns_to_first_edit:<phase>`
  and `questions_to_human` are compared before and after K9b-ctx with `agentflow scorecard`.

### 10. Failing open

Each block is built in its own `try`. A failure leaves that block out, records one `graph_stale` with a fixed reason
(`context: the card could not be built`, `context: the entry points could not be built`, `context: the reach could
not be built`; never an error's text, which may quote repository bytes), and the rest of the pack is built as today.
A snapshot pinned before K9b (no `handled_by` or `calls` edges) still gives a card and, through K9b's fallback, flows.

## Commands

```bash
# While working
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_context_pack.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_lane.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_context_flow.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitops.py -k changed_spans --import-mode=prepend -q

# Before the PR
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q
uvx ruff@0.17.4 check .
git diff --exit-code agentflow/tests/fixtures/explain/

# On real runs, after it ships (not gating)
agentflow scorecard
```

## Contracts

The API review (2026-12-06) made the shapes below exact. K9b-ctx has no route, no CLI flag, no config key and no
file format; its contracts are the pure functions and records of `context_pack.py`, the rules and fixed reasons of
`graph_lane.py`, one `gitops` reader, and two added keys of the `context_injected` event. One audience only: the
agent's prompt. Every line is rebuilt from checked values of the snapshot's nodes (§8); no record below carries a
node's `text`, `summary` or `signature`, a `DNode.label` as written, or any of the task's or the plan's text. K9b's
`graph_walk.flow`, `graph_walk.handlers`, `graph_card.card` and its `Card`, and K2's `Seed`, `Subgraph`, `rank` and
`select` are used as built; `context_pack.Subgraph` (K2's) and `graph_walk.Subgraph` (K9b's) are different types and
are always written qualified below.

### `context_pack.py` (pure: reads no file, no clock, no store)

```python
CARD_PHASES = ("define", "plan")
ENTRIES_MAX, PHRASES_MAX, PHRASE_CHARS = 2, 8, 200
ENTRY_NODES, STEPS_SHOWN, BRANCHES_SHOWN, ENTRY_TESTS = 12, 6, 3, 3
PLAN_BYTES = 256 * 1024           # the most of the plan under review that §2's source 0 reads
REACH_SEEDS, REACH_WORK, REACH_LINES, REACH_ROUTES, REACH_TESTS = 20, 600, 5, 3, 5
CARD_ENTRIES, CARD_ENTITIES_SHOWN, CARD_PACKAGES_SHOWN = 8, 5, 10
PARTS = ("card", "entries", "reach")   # Block.part values, in the pack's order (§7)
CARD_HEADING = "Repository card (from the index; `{cmd} card` for the whole card):"
ENTRY_HEADING = "Entry points this step touches (one level; `{cmd} flow <key>` for the whole flow):"
REACH_HEADING = ("Reached from (endpoints and tests that reach what this run changed, as indexed at the fork):")
_ASK_FLOW = ('Ask the index: `{cmd} why <path>`, `{cmd} query "<text>"`, `{cmd} show <node id>`, '
             '`{cmd} flow <entry point>`, `{cmd} card`.')

def shares(max_tokens: int, graph_cmd: str = "") -> tuple[int, int]  # the flow share is 5/16 less the longer ask line and the blank lines
    # (card share, flow share): (max_tokens * 5 // 16, max_tokens * 5 // 16); (0, 0) for max_tokens <= 0.

def route_text(key: str) -> tuple[str, str] | None
    # (family, text) of a checked route key, else None: ("http", "POST /api/orders/{}") through graph_http.key_text,
    # ("grpc", "<pkg>.<Svc>/<Method>") through graph_http.key_text, ("screen", "/cart/{}") for `screen:<template>` whose
    # template passes graph_http.route_path_ok (each `:` written `{}`). The blocks' one key rule. K2's `_route` is
    # unchanged (it still drops a `screen:` node), so a prompt with no block is K2's byte for byte (Decision 5).

def phrases(texts: Sequence[str]) -> tuple[str, ...]
    # §2's phrases of `texts` (source 0's plan first, then the task's text), as route keys, in order of appearance,
    # each once, at most PHRASES_MAX in all. A route key as written must pass route_text; `METHOD /path` (METHOD in
    # graph_model.ROUTE_METHODS, upper case; the path up to the next whitespace) becomes `http:METHOD:<t>` with
    # t = graph_http.code_template(path), and is skipped when that is None. A candidate longer than PHRASE_CHARS is
    # skipped. A non-str item is skipped. The keys are lookup keys only: no block line is ever built from them.

@dataclass(frozen=True)
class Flow:                       # one entry point and its walk (§3)
    entry: Node                   # the entry point: a `route` node of the snapshot
    sub: graph_walk.Subgraph      # graph_walk.flow(conn, Target(entry), 1, ENTRY_NODES, None, "", direction="out")
    nodes: Mapping[str, Node]     # the snapshot node of each `sub.nodes` key that is a store node id; a walk-only
                                  # `call` node has none

@dataclass(frozen=True)
class Reached:                    # one changed symbol and what reaches it (§4)
    seed: Node                    # a `symbol` node of the snapshot
    routes: tuple[Node, ...]      # the `route` nodes its `in` walk reached, by path, then line, then id; () says
                                  # "no entry point in the index"

@dataclass(frozen=True)
class Reach:
    seeds: tuple[Reached, ...]    # by seed path, then line; at most REACH_SEEDS
    tests: tuple[str, ...]        # pooled `path:line` of every walk's `tests`, distinct, sorted
    tests_total: int              # max(len(tests), each walk's tests_total): a floor, printed as "(N in all)"

@dataclass(frozen=True)
class Block:
    part: str                     # a PARTS value
    lines: tuple[str, ...]        # the heading first; () when the heading and the first line do not fit the share
    ids: tuple[str, ...]          # the snapshot node ids its kept lines name, in line order, each once
    dropped: tuple[str, ...]      # the node ids of the lines the share cut (all of them when lines is ())
    tokens: int                   # estimate_tokens("\n".join(lines)); 0 when lines is ()
    roots: tuple[str, ...] = ()   # entry block only: the ids of the entry points whose route line is kept

def card_block(card: graph_card.Card, share: int, graph_cmd: str) -> Block           # §5
def entry_block(flows: Sequence[Flow], share: int, graph_cmd: str) -> Block          # §3; at most ENTRIES_MAX flows
def reach_block(reach: Reach, share: int) -> Block                                   # §4

def select(seeds: Sequence[Seed], graph: Subgraph, commit: str, max_tokens: int, *, graph_cmd: str = "",
           skip_paths: Collection[str] = (), impact: ImpactBlock | None = None,
           blocks: Sequence[Block] = ()) -> Pack

@dataclass(frozen=True)
class Pack:                       # K2's, with two keys added at the end (defaults keep K2's callers)
    text: str
    ids: tuple[str, ...]
    dropped: tuple[str, ...]
    tokens: int
    digest: str
    parts: tuple[tuple[str, int], ...] = ()   # (Block.part, Block.tokens) of each block placed, in PARTS order
    entries: tuple[str, ...] = ()             # the placed entry block's roots
```

The blocks' rules:

- A heading's `{cmd}` is `graph_cmd` when `_CMD` matches it; otherwise the heading's backticked pointer is left out
  (`Repository card (from the index):`, `Entry points this step touches (one level):`), never filled with other text.
- A block names only what passes §8: a path through `SAFE_ID`; a symbol by its `Node.name` through `SAFE_ID`; a route
  through `route_text`; a package name through `SAFE_ID`; a card `Handler.label` or `Entity.label` through `SAFE_ID`;
  a test pointer through `SAFE_ID`. A walk-only `call` node is named from its `DNode.label` only when it fullmatches
  `calls <METHOD> <template>` with `METHOD` in `ROUTE_METHODS` and the template's text passing `route_text`'s rule;
  its path through `SAFE_ID`. A line with one failing value is dropped and its ids go to neither `ids` nor `dropped`.
- A `heuristic` value (a `DEdge.heuristic`, a `Handler.heuristic`, a walk that used the fallback) says `(heuristic)`
  on its line, as §3 shows.
- Caps that are counts (`STEPS_SHOWN`, `BRANCHES_SHOWN`, `ENTRY_TESTS`, `REACH_LINES`, `REACH_ROUTES`, `REACH_TESTS`,
  `CARD_ENTRIES`, `CARD_ENTITIES_SHOWN`, `CARD_PACKAGES_SHOWN`) end in an "and N more" text and name no id. Only the
  share's cut (§6) records ids in `dropped`. Each block is fitted to its own share by whole lines, keeping the
  heading; the one `- and N more` line §5 reserves for the card is counted inside the share.
- In `entry_block`, the head line of an entry point is `- <route|rpc|screen> <text> (<path>:<line>)` (for `http`,
  `grpc`, `screen` keys) followed by ` -> <handler name> (<path>:<line>)` for each layer-0 handler; its step lines are
  §3's, each a `DEdge` kind of `sub.edges` from a handler (`calls`, `stores`, `renders`, `http`), with `binds` targets
  folded into their step as `bound to ...` and a mediator's `handled_by` as `handled by ...`. `sub.tests` give the
  `tests:` line with `sub.tests_total`. `sub.fallback` gives the `note:` line, its languages through `_WORD`.

`select` with `blocks=()` (or only blocks whose `lines` is `()`) returns K2's `Pack` byte for byte: the same text,
ids, dropped, tokens and digest, `parts=()` and `entries=()`. With a placed block:

- the text is §7's: the impact group, then the placed blocks in `PARTS` order, each followed by one blank line, then
  K2's lines, then the ask line, which is `_ASK_FLOW` instead of `_ASK` (only when `_CMD` matches `graph_cmd`, as
  today);
- `ids` are the impact group's, then each placed block's `ids`, then K2's lines'; `dropped` adds each block's
  `dropped`;
- the whole text is measured against `max_tokens` as today, and a block is never cut by `select`: K2's lines are cut
  first and the impact rows second (as today); if the text still does not fit with no K2 line and no impact row, the
  placed blocks are left out last first (`reach`, `entries`, `card`), each one's `ids` going to `dropped`, until it
  fits; with nothing left the `Pack` is K2's empty one;
- a pack with at least one placed block is not empty, even with no K2 line and no impact group.

### `graph_lane.py`

```python
CARD_FAILED = "context: the card could not be built"           # graph_stale reasons (§10), fixed text
ENTRIES_FAILED = "context: the entry points could not be built"
REACH_FAILED = "context: the reach could not be built"

def takes_card(cfg: Config, step: Step, key: str) -> bool
    # takes_context(cfg, step, key, "first") and key's first segment is in context_pack.CARD_PHASES. Pure.
def takes_flow(cfg: Config, step: Step, key: str) -> bool
    # takes_context(cfg, step, key, "first"). Pure.
def takes_reach(cfg: Config, step: Step, key: str) -> bool
    # takes_context(cfg, step, key, "first"), step.role == "review", and key's first segment is not in CARD_PHASES.
    # Pure; whether the run changed a symbol is decided in _pick.
```

`GraphLane._pick` keeps its signature and builds, each in its own `try` (§10): the card block (when `takes_card`;
`graph_card.card(conn, "")`, cached on the executor per snapshot commit), the entry block (when `takes_flow` and §2
finds at least one entry point), and the reach block (when `takes_reach` and §4 finds at least one changed symbol),
then calls `select` with `max_tokens = cfg.memory.context_max_tokens` and those blocks. A failure records the block's
fixed reason through `record_stale` (once per reason per run) and leaves that block out. Source 0's plan is read with
`gitops.read_blob(self.worktree, commit_checks.runner_head(run), <plan_target>, PLAN_BYTES)` and decoded as UTF-8;
`None`, a missing runner head or a decode error gives no phrases and records nothing. `_record_context` adds to
`context_injected` `parts` (the `Pack.parts` as an object, only when non-empty) and `entries` (the `Pack.entries` as a
list, only when non-empty); `ids` and `memory_truncated`'s `dropped` already carry the blocks' ids through the `Pack`.

### `gitops.py`

```python
def changed_spans(worktree: Path, sha: str) -> dict[str, list[tuple[int, int]]]
```

The base-side line ranges each hunk of `git diff --unified=0 --no-color --no-ext-diff --no-textconv --no-renames
--src-prefix=a/ --dst-prefix=b/ <sha>` replaced (committed since `sha`, staged and unstaged; untracked files are not
read, as they have no symbols in the snapshot), keyed by the `--- a/<path>` header's path. Ranges are 1-based and
inclusive, sorted and merged per path: a hunk `-s,c` with `c > 0` is `(s, s + c - 1)` (a missing `,c` is `c = 1`), and
a pure insertion (`c = 0`) is `(max(s, 1), max(s, 1))`. A file added since `sha` (`--- /dev/null`), a binary file and a
quoted header path are left out. `sha` must be hex (`_READ_SHA`), else `ValueError`; a git failure raises `GitError`
as `changed_since` does, and `_pick`'s reach `try` turns either into `REACH_FAILED`.

### The `context_injected` event

K2's event with two keys added, each present only when its value is non-empty (C6: keys are only added; readers that
ignore unknown keys keep working):

```json
{"type": "context_injected", "key": "review/review", "ids": ["..."], "commit": "...", "digest": "...", "tokens": 640,
 "parts": {"entries": 180, "reach": 62}, "entries": ["<route node id>"]}
```

`parts` holds only the blocks placed (a block whose `lines` is `()` is not placed, so `card` never appears outside
`CARD_PHASES`), in `PARTS` order, each value its `Block.tokens` (an int above 0). `entries` lists the placed entry
block's `roots`, at most `ENTRIES_MAX`.

## Project structure

```
agentflow/context_pack.py      shares, route_text, phrases, Flow/Reached/Reach/Block, the three blocks,
                               select's blocks argument, Pack's parts and entries, _ASK_FLOW                      (modify)
agentflow/graph_lane.py        takes_card, takes_flow, takes_reach, the three fixed reasons; _pick finds entry points (the plan under review for the
                               plan's doubt reviewer) and changed symbols, builds the blocks fail-open, caches
                               the card per run; context_injected's parts and entries                           (modify)
agentflow/gitops.py            changed_spans                                                                    (modify)
agentflow/tests/test_context_flow.py   phrases, entry finding, the blocks, shares, the byte-for-byte rule       (new)
agentflow/tests/test_context_pack.py   select with blocks                                                       (modify)
agentflow/tests/test_graph_lane.py     which steps get which block; fail-open; events                           (modify)
agentflow/tests/test_gitops.py         changed_spans                                                            (modify)
docs/agentflow-playbook.md     §18 "Following a flow": what a run's prompt carries
CHANGELOG.md, pyproject.toml, agentflow/pack.py   the entry and the version bump
CLAUDE.md, ARCHITECTURES.md    the K9b-ctx sentence in the K2 paragraph
```

No engine prompt file changes (`_step_head.md` already has `{context}`), so `pack_fix.py` gains no `Retired` entry.
No config key is added.

## Testing strategy

- **Fixtures.** K9b's C# fixture (its expected flow, its doc and its tests) and its Python fallback fixture, built into
  a store and pinned as a run's snapshot, as `test_graph_lane.py` does today. Names are invented.
- **Which steps.** Table-driven over the default phases and the `python` fixture pack: `draft`, `spec_review`,
  `plan` and `plan_review` get the card; `debug` (bug) and `triage` (vuln) in `define` get it too; a build task and its
  implementer get entry points only; a task review and the `review` phase's step get entry points and "Reached from";
  a refine, resolver, reconcile, question-writing or `mechanical` step gets nothing; with the graph off nothing.
- **Finding entry points.** A task text naming `POST /api/orders` finds it; `http:POST:/api/orders` finds it by
  equality; a phrase matching three routes gives none; a ninth phrase is not read; a 300-character phrase is not
  read; a route in `Files:` and one only in changed paths are found in that order; the cap is 2.
- **The plan under review.** `plan_review` finds a route its committed plan names and the item does not; the `plan`
  step (the author) does not read the plan; an uncommitted edit to the plan in the work tree is not read (the blob at
  the runner head is); a plan over `PLAN_BYTES`, missing or not UTF-8 gives no phrase and the rest of the pack is
  built; `spec_review` reads no spec.
- **Never echoed.** A task text, a plan and a doc text, each with a marker string beside a route phrase: no marker
  appears in the pack. Every line of every block matches the line rules (§8).
- **The blocks.** Each block's text for the fixture equals a hand-written expected text; bindings fold into their
  step, `exact` first; the fallback note appears for the Python fixture; "Reached from" names the endpoint for a
  change inside `OrderService.Place` and "no entry point" for a change in an unreached symbol; a change to an added
  file gives no seed.
- **`changed_spans`.** A replaced range, a pure insertion, a deletion, a rename and a binary file, against a real
  throwaway repository; the ranges are base-side.
- **The budget.** At 800, neither block exceeds 250 and K2's lines keep at least 300; at 400 the shares are 125; a
  block whose heading and first line do not fit is left out and its ids are in `memory_truncated`.
- **Byte for byte.** For every existing `test_context_pack.py` and `test_graph_lane.py` case (no block applies), the
  pack's text, ids, digest and tokens are unchanged.
- **Fail open.** A card or walk that raises leaves its block out, records its fixed `graph_stale` once, and the rest
  of the pack is built; no error text reaches an event.
- **Events.** `context_injected` carries `parts` and `entries` only for blocks present.
- **Frozen things.** The explain goldens, K3a's impact group text, and K8's and K9b's CLI and MCP outputs are
  unchanged.

## Boundaries

The K9 proposal's and K9b's Boundaries hold. For this slice:

- **Always:** rebuild every line from checked values; fit each block to its share with whole lines; fail open with a
  fixed reason; keep a prompt with no block byte for byte K2's.
- **Ask first:** raising a share or `memory.context_max_tokens`' default (Decision 26 waits for the measures); a new
  config key; a block for a phase or role not in §1; any cross-repository line in a block.
- **Never:** put the task's text, a doc's text, a summary, a signature from prose or a model-written answer in a
  block; read the live store or links instead of the run's pinned copies; let a block's failure stop a run.

No file on the security overlay's list changes, but this slice moves repository-derived values into prompts, so the
plan reviews the line rules and the phrase reader with `security-and-hardening`.

## Success criteria

1. On the C# fixture, a `plan` step's pack holds the card within 250 tokens, and a build task whose text names
   `POST /api/orders` holds that route's handler and its one-level steps, the binding folded in, and its tests.
2. A review step of a run that changed `OrderService.Place` holds "Reached from" naming `POST /api/orders` and the
   tests that reach it; `plan_review` of a plan that names `POST /api/orders` holds that route's entry-point block.
3. The Python fallback fixture gives the same blocks, marked `heuristic`, with the note.
4. No block line carries any text from the task, the plan, a doc, a summary or an answer (the marker tests pass).
5. Every prompt that gets no block carries K2's pack byte for byte; at 800 tokens K2's lines keep at least 300.
6. A broken card or walk leaves the run going, with one fixed `graph_stale`.
7. The explain goldens are byte-identical, ruff passes, and the full suite passes.

Observed on real runs, not gating: `turns_to_first_edit:<phase>` for `define`, `plan` and `build` before and after;
`context_tokens:<phase>` stays at or under 800; `questions_to_human` does not rise. Decision 26's share is reviewed
against these.

## Out of scope (deferred)

- Raising `memory.context_max_tokens` or the shares (Decision 26, after the measures).
- Cross-repository flows and "Reached from" across a confirmed link (K9d).
- Commands, jobs and message consumers as entry points (K9f, K9d); they join §2 with no change here.
- A card or flow in a PR body.
- Per-line `changed_spans` for the build step's own entry finding (§2 uses changed paths; only "Reached from" uses
  spans).
- Reading the spec under review for `spec_review` (§2's source 0 for the `define` phase). Specs rarely name routes by
  key or method; added when runs show they do.

## Amendments

To the K9 proposal's §7 "In a prompt", recorded here:

1. **"its `in` routes and tests as pointers"** becomes the "Reached from" block for review steps (§4), seeded by the
   symbols the run changed, and the tests of an entry point in §3.
2. **The flows' share** is fixed at 250 of 800 (`FLOW_SHARE`), beside the card's 250; the proposal named only the
   card's. Both scale with `memory.context_max_tokens`.
3. **"a step whose task names an entry point"** reads route keys and `METHOD /path` phrases from the task's text as
   lookup keys only (§2), and, for the `plan` phase's doubt reviewer, from the plan under review.

## Decisions

Settled in the spec session on 2026-12-05.

1. **Entry points are found from the task's text, its `Files:` and the run's changes** (asked; as recommended). The
   text is a lookup key, never echoed; at most 2 entry points a prompt.
2. **Review steps get "Reached from"** (asked; as recommended): the routes and tests an `in` walk reaches from the
   symbols the run changed.
3. **Flows share at most 250 tokens** (asked; as recommended), beside the card's 250, so K2's lines keep at least 300.
4. **Spans are base-side.** "Reached from" compares the diff's base-side ranges with the fork-commit snapshot, so line
   numbers agree without reading the work tree.
5. **No block, no change.** A prompt without a block is K2's byte for byte, the `_ASK` line included.
6. **No config key and no prompt file change.** Constants in `context_pack.py`; the `{context}` slot already exists.
7. **The plan's doubt reviewer reads the plan for entry points** (asked; option 3 of three: leave it to the item's
   text, give doubt reviewers no block, or read the plan). Without it the reviewer would see only the routes the item
   names, so it could not check what the plan proposes against the code. The plan is read at the runner head with
   `gitops.read_blob`, as a lookup key only, like a task's text.

## Open Questions

None. The one question raised in review (whether `plan_review` gets the entry-point block, and from which text) is
settled by Decision 7.

**Resolved (2026-12-06, API review)**

1. The module has no route, CLI flag, config key or file format; its interfaces were checked against the code they
   join (`context_pack.select`/`Pack`/`_route`, `graph_lane.takes_context`/`_pick`/`_record_context`/`record_stale`,
   `gitops.changed_since`/`read_blob`, `graph_walk.flow`/`Subgraph`/`DNode`, `graph_card.Card`, `graph_http.key_text`/
   `code_template`) and K9b's Contracts. Made exact in Contracts, with no new decision: `Phrase` is a checked route
   key (`phrases` takes the plan's and the task's texts together, so `PHRASES_MAX` counts both); `Flow`, `Reached`,
   `Reach` and `Block.part`/`roots` are defined, and blocks rebuild lines from snapshot `Node`s, never a `DNode.label`
   (a walk-only `call` label only through a fixed pattern); `Pack` gains defaulted `parts` and `entries` so
   `_record_context` can write §9's keys; `screen:` keys use a new `route_text` while K2's `_route` stays as built
   (Decision 5); `takes_flow` and `takes_reach` call `takes_context(..., "first")` as `takes_impact` does; the §10
   reasons are named constants; `select` measures the whole text, never cuts a block, and leaves blocks out last first
   only when they cannot fit at all (K2's "at most `max_tokens`"); `changed_spans`' argv, range arithmetic and
   failures are fixed. No decision record changes.

## Next step

Approve this spec by changing its status line to `Status: approved`. Then plan it in
`docs/plans/<date>-agentflow-knowledge-graph-k9b-ctx.md` with `writing-plans` after K9b's plan, loading
`security-and-hardening` for the line rules and the phrase reader.
