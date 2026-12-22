"""The `{context}` slot: which steps get the context pack, the pack read from the run's pinned snapshot, its events.

`GraphLane` is a mixin of `Executor`, like `SizingLane` and `RouteLane`.

- `takes_context` (pure) decides which prompts carry a pack. The key must be `<phase>/<step id>` of a top-level step
  of that phase in `cfg.phases`, followed only by segments that match `CONTEXT_SEGMENT` (a plan task, a wave, its
  implementer or its review). A resolver's session (`autonomy.RESOLVE_MARK`), a refine round, a `mechanical` role, a
  reconcile step and a step that writes questions get none, and nothing does with the graph or the pack turned off.
  So the record, resolve and retro steps, the sizer, `ship`'s `ci` fix and `finish` sync, and a nested step get none.
- `Executor._prompt`, the one builder of a step's whole prompt, asks `context_for` for the pack and keeps it on the
  step run; `Executor._call` records it with `_record_context` before the call. A fix, continue, reminder or refine
  turn is built elsewhere, so it never carries a new pack.
- `context_for` reads the run's own snapshot (`graph_pin.snapshot_path`) read-only, never the live store, so a resumed
  run sees the index it started with. The seeds and their weights are the spec's: the task's `Files:` paths (quiet:
  only a fact gives one a line) and the item at 1.0, the item's spec and plan docs at 0.9, the first `CANDIDATES`
  paths (in path order) the run changed since its fork commit at 0.8 (quiet too), then the top `SEARCH_SEEDS` hits
  for the task's title (else the item's) at `SEARCH_WEIGHT`, `x SEARCH_DECAY` per rank. The subgraph is a breadth-first read of `neighbours` from the seeds,
  `HOPS` deep, `FANOUT` rows a node, at most `CANDIDATES` nodes; the last level's nodes also get the edges a line
  reads its facts from. `context_pack.select` renders it.
- It fails open: a run that never pinned (the graph off at its start, or a run from before the graph was pinned) gets
  nothing and records nothing; a snapshot gone at a prompt records one `graph_stale` (`snapshot missing`) per run and
  gives no pack from then on; any other failure is a `graph_stale` with its reason (once per reason) and no pack.
- `graph_cmd` is `{graph_cmd}`: `"<cmd> graph"` while the run has its snapshot and a pinned command that
  `agents.graph_cmd_ok` accepts (the same check the read-only allow rules use), else `""`.
- The "Used outside this repository" group (K3a): a step that `takes_impact` (a pack step whose phase is `plan` or
  whose role is `review`) of a run that pinned links (`state["graph"]["links"]`) reads the run's own `links.sqlite`
  (`graph_pin.links_path`, never the live file) and gets `graph_impact.impact` of its paths: for a review, what the
  run changed since its fork commit plus the task's `Files:`; for `plan`, the paths of the first `PLAN_PATHS` file and
  symbol nodes the pack ranks. `impact_block` turns it into `context_pack.ImpactBlock` lines through
  `graph_impact.row_text` and `label`. A run with no links gets no group (its pack is K2's, byte for byte), and a links
  file that is gone or unusable gives no group and one `graph_stale` with a fixed reason, never an error's text.
- The K9b-ctx blocks: `takes_card` (a step of a `context_pack.CARD_PHASES` phase), `takes_flow` (every step that takes
  the pack) and `takes_reach` (a `review`-role step outside `CARD_PHASES`) are pure and call `takes_context` with
  `"first"`, as `takes_impact` does. A block that fails to build records one `graph_stale` with `CARD_FAILED`,
  `ENTRIES_FAILED` or `REACH_FAILED`, never an error's text.
- `_pick` builds the card block (`graph_card.card` of the snapshot, kept per snapshot commit) and the entry-point block
  (`_entry_points`: the routes the plan under review, the task's text, its `Files:` and the run's changed paths name,
  in that order, at most `ENTRIES_MAX`; `_flows`: each one's `graph_walk.flow`) each in its own `try` (`_block`),
  fits them to `context_pack.shares` and passes them to `context_pack.select`. A block whose heading and first line
  do not fit has its ids added to the pack's `dropped`. The plan is read only from the runner head's commit
  (`gitops.read_blob`), and the task's text and the plan are lookup keys, never written into a prompt.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable, Iterable, Sequence
from typing import TYPE_CHECKING

from agentflow import (
    agents,
    commit_checks,
    context_pack,
    doubt,
    gitops,
    graph_card,
    graph_http,
    graph_impact,
    graph_links,
    graph_pin,
    graph_store,
    graph_walk,
    graph_workspace,
    pack,
)
from agentflow.autonomy import RESOLVE_MARK
from agentflow.context_pack import CANDIDATES, FANOUT, HOPS, SEARCH_DECAY, SEARCH_SEEDS, SEARCH_WEIGHT, Seed, Subgraph
from agentflow.flow_control import writes_questions
from agentflow.gitops import changed_since
from agentflow.guards import path_matches
from agentflow.graph_backlog import item_id

if TYPE_CHECKING:
    from agentflow.config import Config, Step
    from agentflow.context_pack import Block
    from agentflow.graph_model import Edge, Node
    from agentflow.state import Run

CONTEXT_SEGMENT = re.compile(r"task-\d+|wave-\d+|implement|review")
MISSING = "snapshot missing"
REASON_MAX = 300
TASK_WEIGHT = 1.0
ITEM_WEIGHT = 1.0
DOC_WEIGHT = 0.9
CHANGED_WEIGHT = 0.8
PATH_KINDS = ("file", "doc")  # the node a path seed becomes
DOC_EDGES = ("specifies", "implements")
# The edges a line reads its facts from (`context_pack._Index`): a node on the last level gets these as well.
FACT_EDGES = frozenset({"references", "imports", "tests", "touches", "contains", "specifies"})
_CMD = re.compile(r"[^\x00-\x1f\x7f`]{1,300}")
PLAN_PATHS = 20  # the ranked file and symbol nodes whose paths a `plan` step's group is read for
IMPACT_KINDS = ("file", "symbol")
TEST_EDGE_KINDS = ("imports", "tests")  # the edges that map a changed file to the test file that covers it
TEST_EDGES_MAX = 200
LINKS_MISSING = "links: the run's links file is missing"
LINKS_UNREADABLE = "links: the run's links file cannot be read"
LINKS_NO_ID = "links: this repository has no id to link"
LINKS_FAILED = "links: the impact group could not be built"
CARD_FAILED = "context: the card could not be built"  # `graph_stale` reasons of K9b-ctx's blocks: fixed text, no error's
ENTRIES_FAILED = "context: the entry points could not be built"
REACH_FAILED = "context: the reach could not be built"
_COMMIT_DROP = re.compile(r"[^0-9a-f]")
HANDLER_SYMBOLS = 200  # the symbols of one path looked at for a `handled_by` edge from a route (entry points, source 2 and 3)


def takes_context(cfg: Config, step: Step, key: str, mode: str) -> bool:
    """Whether the prompt of `step`, run as `key` in `mode`, carries the context pack. Pure: it reads only `cfg`."""
    if not cfg.graph.enabled or cfg.memory.context_max_tokens <= 0:
        return False
    if mode == "refine" or RESOLVE_MARK in key:
        return False
    if (step.role or "") == "mechanical" or step.reconciles or writes_questions(step):
        return False
    parts = key.split("/")
    if len(parts) < 2:
        return False
    phase = cfg.phases.get(parts[0])
    if phase is None or not any(top.id == parts[1] for top in phase.steps):
        return False
    return all(CONTEXT_SEGMENT.fullmatch(part) for part in parts[2:])


def takes_impact(cfg: Config, step: Step, key: str) -> bool:
    """Whether the prompt of `step`, run as `key`, carries the "Used outside this repository" group when its run pinned
    links: it takes the context pack, and its phase is `plan` or its role is `review`. Pure: it reads only `cfg`."""
    if not takes_context(cfg, step, key, "first"):
        return False
    return key.split("/")[0] == "plan" or (step.role or "") == "review"


def takes_card(cfg: Config, step: Step, key: str) -> bool:
    """Whether the prompt of `step`, run as `key`, carries the card block: it takes the context pack and its phase is one
    of `context_pack.CARD_PHASES`. Pure: it reads only `cfg`."""
    return takes_context(cfg, step, key, "first") and key.split("/")[0] in context_pack.CARD_PHASES


def takes_flow(cfg: Config, step: Step, key: str) -> bool:
    """Whether the prompt of `step`, run as `key`, carries the entry-point block when the run has an entry point: it
    takes the context pack. Pure: it reads only `cfg`."""
    return takes_context(cfg, step, key, "first")


def takes_reach(cfg: Config, step: Step, key: str) -> bool:
    """Whether the prompt of `step`, run as `key`, carries the "Reached from" block when the run changed a symbol: it
    takes the context pack, its role is `review` and its phase is not in `context_pack.CARD_PHASES`. Pure: it reads
    only `cfg`; whether a symbol changed is decided in `_pick`."""
    return (takes_context(cfg, step, key, "first") and (step.role or "") == "review"
            and key.split("/")[0] not in context_pack.CARD_PHASES)


def impact_block(result: graph_impact.Impact, links: graph_links.LinkSet, provider: str) -> context_pack.ImpactBlock:
    """`result`'s rows as the group's lines, each `(link:<provider>:<consumer>:<n>, text)` with `n` the row's index in
    `links.rows_of(provider)` and `text` `- <label> (index at <7 hex>, <date>): <row text>` (`graph_impact.indexed_on`),
    grouped by repository in `result`'s order and cut at `context_pack.IMPACT_LINES`. The
    rows past the cut, the ones whose id fails `SAFE_ID` and the ones that failed `graph_impact.safe_row` are counted
    in `more`. Pure."""
    index: dict[int, int] = {}
    for n, row in enumerate(links.rows_of(provider)):
        index.setdefault(id(row), n)  # `impact` hands back the same row objects it was given
    lines: list[tuple[str, str]] = []
    total = 0
    dates: list[str] = []
    for group in result.outside:
        total += len(group.rows) + group.more
        commit = _COMMIT_DROP.sub("", str(group.commit))[:7]
        date = graph_impact.indexed_on(group.built_at)
        if date != graph_impact.DATE_UNKNOWN:
            dates.append(date)  # `YYYY-MM-DD`, so the least string is the oldest day
        for row in group.rows:
            ident = f"link:{provider}:{row.consumer}:{index.get(id(row), -1)}"
            if id(row) in index and context_pack.SAFE_ID.fullmatch(ident) and len(lines) < context_pack.IMPACT_LINES:
                lines.append((ident, f"- {group.label} (index at {commit}, {date}): {graph_impact.row_text(row)}"))
    more = total - len(lines) + result.dropped + result.repos_more
    return context_pack.ImpactBlock(tuple(lines), more, len([rid for rid in links.repos if rid != provider]),
                                    min(dates, default=""))


def record_stale(run: Run, reason: str) -> None:
    """One `graph_stale` per reason in the run: a snapshot or a links file that fails once fails the same way at
    every prompt and every PR body (`feature_lane` records its section's through this too). Never raises."""
    reason = " ".join(str(reason).split())[:REASON_MAX] or "unknown"
    try:
        if not any(e["type"] == "graph_stale" and e.get("reason") == reason for e in run.events.read()):
            run.emit("graph_stale", reason=reason)
    except Exception:  # the log is out of reach: the run goes on without this event
        pass


def graph_cmd(run: Run | None) -> str:
    """`{graph_cmd}`: the pinned command followed by `graph` while the run has its snapshot file and the command is one a
    session can paste unquoted (`agents.graph_cmd_ok`), else `""`."""
    if run is None:
        return ""
    pinned = run.state.get("graph")
    if not isinstance(pinned, dict):
        return ""
    cmd = pinned.get("cmd")
    # only a command a session can paste unquoted and a rule can name (`agents.graph_cmd_ok`): else no Ask line at all
    if not isinstance(cmd, str) or not _CMD.fullmatch(cmd) or not agents.graph_cmd_ok(cmd) \
            or graph_pin.snapshot_path(run) is None:
        return ""
    return f"{cmd} graph"


def _lines(value: object) -> list[str]:
    return [line.strip() for line in str(value or "").splitlines() if line.strip()]


def _code_map_paths(run: Run) -> list[str]:
    """The paths the run's code map names: each entry's text up to its first `:`, its backticks taken off."""
    paths: list[str] = []
    for entry in run.state.get("code_map") or []:
        text = str(entry.get("text") or "") if isinstance(entry, dict) else ""
        path = text.strip().lstrip("`").split(":", 1)[0].strip()
        if path and context_pack.SAFE_ID.fullmatch(path):
            paths.append(path)
    return paths


class _Reader:
    """The subgraph a pack is picked from, read from one open snapshot."""

    def __init__(self, conn) -> None:
        self.conn = conn
        self.nodes: dict[str, Node] = {}
        self.edges: dict[tuple[str, str, str, str], Edge] = {}

    def node(self, node_id: str) -> Node | None:
        if node_id not in self.nodes:
            found = graph_store.node(self.conn, node_id)
            if found is None:
                return None
            self.nodes[node_id] = found
        return self.nodes[node_id]

    def path_nodes(self, paths: Iterable[str]) -> list[str]:
        """The `file` or `doc` node of each path, in the order given."""
        out: list[str] = []
        for path in dict.fromkeys(paths):
            for found in graph_store.nodes_at(self.conn, path):
                if found.kind in PATH_KINDS:
                    self.nodes.setdefault(found.id, found)
                    out.append(found.id)
        return out

    def expand(self, seeds: list[Seed]) -> Subgraph:
        """A breadth-first read from the seeds: `HOPS` levels, `FANOUT` rows a node, at most `CANDIDATES` nodes. The
        last level's nodes get their fact edges (`FACT_EDGES`) too, with the nodes at their far ends."""
        frontier = sorted({seed.node_id for seed in seeds if self.node(seed.node_id) is not None})
        seen = set(frontier)
        for _ in range(HOPS):
            following: list[str] = []
            for here in frontier:
                for edge, far in graph_store.neighbours(self.conn, here, 1)[:FANOUT]:
                    if far.id not in seen:
                        if len(seen) >= CANDIDATES:
                            continue
                        seen.add(far.id)
                        following.append(far.id)
                    self.nodes.setdefault(far.id, far)
                    self.edges.setdefault((edge.src, edge.dst, edge.kind, edge.origin), edge)
            frontier = sorted(following)
        for here in frontier:
            for edge, far in graph_store.neighbours(self.conn, here, 1)[:FANOUT]:
                if edge.kind in FACT_EDGES:
                    self.nodes.setdefault(far.id, far)
                    self.edges.setdefault((edge.src, edge.dst, edge.kind, edge.origin), edge)
        return Subgraph(dict(self.nodes), [self.edges[key] for key in sorted(self.edges)])


class GraphLane:
    """`context_for` and `_record_context` for `lanes.Executor`; relies on its `cfg`, `run`, `ctx` and `worktree`."""

    def context_for(self, sr) -> context_pack.Pack | None:
        """The pack for `sr`'s prompt from the run's pinned snapshot, or None (no pin, no snapshot, any failure)."""
        run = self.run  # type: ignore[attr-defined]
        pinned = run.state.get("graph")
        if not isinstance(pinned, dict) or not pinned.get("path"):
            return None  # never pinned, or pinned to no store: the pin already said why
        if any(e["type"] == "graph_stale" and e.get("reason") == MISSING for e in run.events.read()):
            return None
        path = graph_pin.snapshot_path(run)
        if path is None:
            self._graph_stale(MISSING)
            return None
        try:
            conn = graph_store.open_read(path, checkout=pack.checkout_root(self.ctx.repo))  # type: ignore[attr-defined]
        except Exception as exc:  # fail open: an unreadable snapshot gives no pack, never a stop
            self._graph_stale(f"the snapshot could not be read: {exc}")
            return None
        try:
            return self._pick(sr, conn, str(pinned.get("commit") or ""))
        except Exception as exc:
            self._graph_stale(f"the context pack could not be read: {type(exc).__name__}: {exc}")
            return None
        finally:
            conn.close()

    def _pick(self, sr, conn, commit: str) -> context_pack.Pack:
        run, cfg, ctx = self.run, self.cfg, self.ctx  # type: ignore[attr-defined]
        reader = _Reader(conn)
        seeds = [Seed(node_id, TASK_WEIGHT, quiet=True) for node_id in reader.path_nodes(_lines(sr.extra.get("task_files")))]
        module = str(ctx.values.get("module") or "")
        item = reader.node(item_id(module)) if module else None
        if item is not None:
            seeds.append(Seed(item.id, ITEM_WEIGHT))
            for src in graph_store.incoming(conn, item.id, DOC_EDGES, origin_not_under=graph_store.RUN_SOURCE):
                if reader.node(src) is not None:
                    seeds.append(Seed(src, DOC_WEIGHT))
        base = run.state.get("base_sha")
        changed: list[str] = []
        if isinstance(base, str) and base:
            changed = sorted(changed_since(self.worktree, base))  # type: ignore[attr-defined]
            # quiet: a changed path still lends its score to its tests and importers, but only a fact gives it a line
            seeds.extend(Seed(node_id, CHANGED_WEIGHT, quiet=True) for node_id in reader.path_nodes(changed[:CANDIDATES]))
        query = str(sr.extra.get("task_title") or (item.text if item is not None else ""))
        hits = [hit for hit in graph_store.search(conn, query, limit=SEARCH_SEEDS * 4)
                if hit.node.trust != "model" and hit.node.kind not in ("answer", "pr")][:SEARCH_SEEDS] if query else []
        for rank, hit in enumerate(hits):
            reader.nodes.setdefault(hit.node.id, hit.node)
            seeds.append(Seed(hit.node.id, SEARCH_WEIGHT * SEARCH_DECAY ** rank))
        graph = reader.expand(seeds)
        lane = str(ctx.values.get("lane") or "")
        phase = sr.key.split("/")[0]
        doubter = sr.step.blocks_on_findings and sr.step.role == "review" and doubt.is_doubt_reviewer(cfg, phase, sr.step, lane)
        skip = () if doubter else _code_map_paths(run)  # a doubt reviewer's prompt has no code map to repeat
        impact = None
        if takes_impact(cfg, sr.step, sr.key):
            impact = self._impact(sr, seeds, graph, changed, commit)
        cmd = graph_cmd(run)
        card_share, flow_share = context_pack.shares(cfg.memory.context_max_tokens, graph_cmd=cmd)
        card = entries = None
        if takes_card(cfg, sr.step, sr.key):
            card = self._block(CARD_FAILED, lambda: context_pack.card_block(self._card(conn, commit), card_share, cmd))
        flows: list[context_pack.Flow] = []
        if takes_flow(cfg, sr.step, sr.key):
            entries = self._block(ENTRIES_FAILED,
                                  lambda: self._entry_block(sr, conn, item, changed, doubter, flow_share, cmd, flows))
        reach = None
        if isinstance(base, str) and base and takes_reach(cfg, sr.step, sr.key):
            shown = [f for f in flows if entries is not None and f.entry.id in entries.roots]  # the flows the pack shows
            left = flow_share - (entries.tokens if entries is not None else 0)
            reach = self._block(REACH_FAILED, lambda: self._reach_block(conn, base, shown, left))
        built = [block for block in (card, entries, reach) if block is not None]
        picked = context_pack.select(seeds, graph, commit, cfg.memory.context_max_tokens, graph_cmd=cmd, skip_paths=skip,
                                     impact=impact, blocks=built)
        for block in built:
            if not block.lines:  # its heading and first line did not fit: the ids it would have named are dropped
                more = [i for i in block.dropped if i not in picked.ids and i not in picked.dropped]
                picked = dataclasses.replace(picked, dropped=(*picked.dropped, *more))
        return picked

    def _block(self, reason: str, build: Callable[[], Block | None]) -> Block | None:
        """`build()`, or None after one `graph_stale` with the fixed `reason`: a block that fails (any exception, whose
        text may quote repository bytes) is left out and the rest of the pack is built as before."""
        try:
            return build()
        except Exception:
            self._graph_stale(reason)
            return None

    def _card(self, conn, commit: str) -> graph_card.Card:
        """The snapshot's card, kept for the snapshot's commit (the next step of the run reads it again)."""
        kept = getattr(self, "_graph_card", None)
        if kept is not None and kept[0] == commit:
            return kept[1]
        found = graph_card.card(conn, "")
        self._graph_card = (commit, found)
        return found

    def _entry_block(self, sr, conn, item: Node | None, changed: list[str], doubter: bool, share: int,
                     cmd: str, flows: list[context_pack.Flow]) -> Block | None:
        """The entry block; the walks it was built from are appended to `flows` (the reach block skips their handlers)."""
        found = self._entry_points(sr, conn, item, changed, doubter)
        if not found:
            return None
        flows.extend(self._flows(conn, found))
        return context_pack.entry_block(flows, share, cmd)

    def _entry_points(self, sr, conn, item: Node | None, changed: list[str], doubter: bool) -> list[Node]:
        """At most `ENTRIES_MAX` route nodes of the snapshot, each once, from (in order) the plan under review, the
        task's text, the task's `Files:` and the run's changed paths (spec §2). Only a `route` node that is not
        `model` trust is ever one; the texts are lookup keys, never read into a line."""
        run, ctx, worktree = getattr(self, "run"), getattr(self, "ctx"), getattr(self, "worktree")
        found: dict[str, Node] = {}
        cap = context_pack.ENTRIES_MAX

        def add(nodes: Iterable[Node]) -> None:
            for node in nodes:
                if len(found) < cap and node.kind == "route" and node.trust != "model":
                    found.setdefault(node.id, node)

        texts: list[str] = []
        if doubter and sr.key.split("/")[0] == "plan":
            head, target = commit_checks.runner_head(run), ctx.values.get("plan_target")
            blob = gitops.read_blob(worktree, head, str(target), context_pack.PLAN_BYTES) if head and target else None
            try:
                plan = blob.decode("utf-8") if blob else ""
            except UnicodeDecodeError:
                plan = ""
            if plan:
                texts.append(plan)
        extra = sr.extra
        task = "\n".join(part for part in (str(extra.get("task_title") or ""), str(extra.get("task_text") or "")) if part)
        if task:
            texts.append(task)
        elif item is not None and len(sr.key.split("/")) == 2 and item.text:
            texts.append(item.text)
        table: list[Node] | None = None
        for key in context_pack.phrases(texts):
            if len(found) >= cap:
                break
            matches = graph_store.nodes_of(conn, "route", name=key, cap=cap + 1)
            if not matches and key.startswith(graph_http.HTTP) and (want := graph_http.split_key(key, graph_http.HTTP)):
                if table is None:
                    table = graph_store.nodes_of(conn, "route", cap=graph_walk.ROUTES_MAX)
                matches = [r for r in table if (have := graph_http.split_key(r.name, graph_http.HTTP)) is not None
                           and graph_http.match(want[0], want[1], have[0], have[1]) > 0]
            if len(matches) <= cap:
                add(sorted(matches, key=lambda n: (n.path, n.line, n.id)))
        add(self._routes_at(conn, _lines(extra.get("task_files"))))
        add(self._routes_at(conn, changed[:CANDIDATES]))
        return list(found.values())

    def _routes_at(self, conn, paths: Iterable[str]) -> list[Node]:
        """The routes in each path, then the routes whose `handled_by` edge ends at a symbol in it, path by path (each
        path's routes by line, then id). A walk-time handler is always in its route's own file, so this covers it."""
        out: list[Node] = []
        for path in dict.fromkeys(paths):
            nodes = graph_store.nodes_at(conn, path)
            here = {n.id: n for n in nodes if n.kind == "route"}
            for node in [n for n in nodes if n.kind == "symbol"][:HANDLER_SYMBOLS]:
                for edge in graph_store.edges_to(conn, node.id, ["handled_by"])[0]:
                    route = graph_store.node(conn, edge.src)
                    if route is not None and route.kind == "route":
                        here.setdefault(route.id, route)
            out += sorted(here.values(), key=lambda n: (n.path, n.line, n.id))
        return out

    def _flows(self, conn, entries: list[Node]) -> list[context_pack.Flow]:
        """Each entry point's out walk (`ENTRY_DEPTH`, `ENTRY_NODES`) with the snapshot node of each walked node."""
        flows = []
        for entry in entries:
            sub = graph_walk.flow(conn, graph_walk.Target(entry), context_pack.ENTRY_DEPTH, context_pack.ENTRY_NODES, None, "",
                                  direction="out", include_tests=True)
            nodes = {d.key: n for d in sub.nodes if d.kind != "call" and (n := graph_store.node(conn, d.key)) is not None}
            flows.append(context_pack.Flow(entry, sub, nodes))
        return flows

    def _reach_block(self, conn, base: str, flows: list[context_pack.Flow], share: int) -> Block | None:
        reach = self._reach(conn, base, flows)
        return context_pack.reach_block(reach, share) if reach is not None else None

    def _reach(self, conn, base: str, flows: list[context_pack.Flow]) -> context_pack.Reach | None:
        """What reaches the symbols the run changed (spec §4), or None when it changed none. A seed is a `symbol` node
        of the snapshot whose span meets a base-side range of `gitops.changed_spans(worktree, base)`, the innermost
        one where a symbol holds another (a class and its method), never a handler an entry flow already shows; the
        first `REACH_SEEDS` by path, line, id are walked inward (`REACH_DEPTH`, `REACH_NODES`) until `REACH_WORK`
        nodes in all have been seen. `ValueError` or `GitError` from the diff is the caller's (`_block`)."""
        spans = gitops.changed_spans(getattr(self, "worktree"), base)
        shown = {d.key for flow in flows for d in flow.sub.nodes if d.layer == 0 and d.kind == "symbol"}
        seeds: list[Node] = []
        for path in sorted(spans):
            met = [n for n in graph_store.nodes_at(conn, path) if n.kind == "symbol" and n.trust != "model"
                   and any(n.line <= hi and max(n.end, n.line) >= lo for lo, hi in spans[path])]
            seeds += [n for n in met if n.id not in shown and not any(
                o.id != n.id and n.line <= o.line and max(o.end, o.line) <= max(n.end, n.line)
                and (n.line, max(n.end, n.line)) != (o.line, max(o.end, o.line)) for o in met)]
        seeds = sorted(seeds, key=lambda n: (n.path, n.line, n.id))[:context_pack.REACH_SEEDS]
        if not seeds:
            return None
        reached: list[context_pack.Reached] = []
        tests: set[str] = set()
        total = work = 0
        for seed in seeds:
            if work >= context_pack.REACH_WORK:
                break
            sub = graph_walk.flow(conn, graph_walk.Target(seed), context_pack.REACH_DEPTH, context_pack.REACH_NODES,
                                  None, "", direction="in")
            work += len(sub.nodes)
            routes = {n.id: n for d in sub.nodes if d.kind == "route" and (n := graph_store.node(conn, d.key)) is not None}
            reached.append(context_pack.Reached(seed, tuple(sorted(routes.values(), key=lambda n: (n.path, n.line, n.id)))))
            tests.update(sub.tests)
            total = max(total, sub.tests_total)
        pooled = tuple(sorted(tests))
        return context_pack.Reach(tuple(reached), pooled, max(len(pooled), total))

    def _impact(self, sr, seeds: list[Seed], graph: Subgraph, changed: list[str],
                commit: str) -> context_pack.ImpactBlock | None:
        """The group for `sr` from the run's pinned links, or None: the run pinned none (nothing is read or recorded),
        or the file is gone or unusable (one `graph_stale` with a fixed reason). Never raises."""
        run = self.run  # type: ignore[attr-defined]
        pinned = run.state.get("graph")
        if not isinstance(pinned, dict) or not isinstance(pinned.get("links"), dict):
            return None
        path = graph_pin.links_path(run)
        if path is None:
            self._graph_stale(LINKS_MISSING)
            return None
        try:
            links = graph_links.load(path)
        except Exception:  # the reason is fixed: an error's text may quote a sibling's value or a path
            self._graph_stale(LINKS_UNREADABLE)
            return None
        links = graph_links.http_gated(links, graph_workspace.allowed_calls())  # a line removed since the pin
        try:
            provider = graph_workspace.member_id(pack.checkout_root(self.ctx.repo))  # type: ignore[attr-defined]
        except Exception:
            self._graph_stale(LINKS_NO_ID)
            return None
        try:
            if (sr.step.role or "") == "review":
                paths = sorted({*changed, *_lines(sr.extra.get("task_files"))})
            else:  # `plan`: nothing is changed yet, so the files the pack points at
                ranked = [graph.nodes[node_id] for node_id, _ in context_pack.rank(seeds, graph)]
                paths = list(dict.fromkeys(n.path for n in ranked if n.kind in IMPACT_KINDS))[:PLAN_PATHS]
            result = graph_impact.impact(paths[:graph_impact.PATHS_MAX], (), links, provider, commit=commit, off="",
                                         rows_cap=context_pack.IMPACT_LINES, repos_cap=graph_links.MAX_REPOS)
            return impact_block(result, links, provider)
        except Exception:
            self._graph_stale(LINKS_FAILED)
            return None

    def _test_edges(self, paths: Sequence[str], patterns: Sequence[str]) -> list[tuple[str, str]]:
        """`(source, target)` of each `imports` or `tests` edge of the run's pinned snapshot that ends at one of `paths`
        and starts in a tracked file of the work tree that `patterns` (globs) match, at most `TEST_EDGES_MAX`. `[]`
        for no paths, no pins, no snapshot or any error (never a `graph_stale`: verify goes on with the changed paths).
        The store's rows are untrusted: it is opened read-only, and a source that is not a tracked path is dropped."""
        run = self.run  # type: ignore[attr-defined]
        pinned = run.state.get("graph")
        if not paths or not isinstance(pinned, dict) or not pinned.get("path"):
            return []
        path = graph_pin.snapshot_path(run)
        if path is None:
            return []
        try:
            conn = graph_store.open_read(path, checkout=pack.checkout_root(self.ctx.repo))  # type: ignore[attr-defined]
        except Exception:
            return []
        try:
            rows = graph_store.importers(conn, list(paths), TEST_EDGES_MAX, TEST_EDGE_KINDS)
            tracked = self._tracked_paths()  # type: ignore[attr-defined]
        except Exception:
            return []
        finally:
            conn.close()
        return [(src, dst) for src, kind, dst in rows
                if kind in TEST_EDGE_KINDS and src in tracked and any(path_matches(src, p) for p in patterns)]

    def _test_importers(self, paths: Sequence[str], patterns: Sequence[str]) -> list[str]:
        """The source paths of `_test_edges`, each once and in order."""
        return list(dict.fromkeys(src for src, _ in self._test_edges(paths, patterns)))

    def _graph_stale(self, reason: str) -> None:
        """One `graph_stale` per reason in the run (`record_stale`)."""
        record_stale(self.run, reason)  # type: ignore[attr-defined]

    def _record_context(self, sr, turn) -> None:
        """Record the pack `_prompt` built for this turn's prompt, then forget it, only when the pack is in the prompt
        (its text is; an empty pack: the step head has the `{context}` slot): `memory_truncated` (tier `context`) for
        the lines the cap dropped, and `context_injected` for a pack with text."""
        picked, sr.context_pack = sr.context_pack, None
        if picked is None:
            return
        run = self.run  # type: ignore[attr-defined]
        placed = picked.text in turn.prompt if picked.text else self._has_slot()
        if picked.dropped and placed:
            run.emit("memory_truncated", key=sr.key, tier="context", dropped=list(picked.dropped))
        if picked.text and placed:
            pinned = run.state.get("graph") or {}
            blocks: dict[str, object] = {}
            if picked.parts:
                blocks["parts"] = dict(picked.parts)
            if picked.entries:
                blocks["entries"] = list(picked.entries)
            run.emit("context_injected", key=sr.key, ids=list(picked.ids), commit=pinned.get("commit"),
                     digest=picked.digest, tokens=picked.tokens, **blocks)

    def _has_slot(self) -> bool:
        """Whether the step head (the pack's own copy, else the engine's) has the `{context}` slot."""
        from agentflow import prompt_build  # prompt_build imports this module

        try:
            return "{context}" in prompt_build.template(self.cfg, prompt_build.STEP_HEAD)  # type: ignore[attr-defined]
        except Exception:  # a head that can't be read: the prompt was never built from it
            return False
