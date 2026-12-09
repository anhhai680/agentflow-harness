"""Finished runs as graph nodes: the run, what people and the runner answered, its pull request, and what it touched.

`run_graph` is pure: it takes one run's events (and the node ids the build worked out for it) and returns
`(nodes, edges, notes)`; it reads no file and no clock and never raises. The two readers beside it (`read_status`,
`read_events`) are the build's only way into the state dir: they follow `lessons.run_logs`' rules (no symlink, a
regular file, a size cap) because everything in a run's folder was writable by an agent. A run's `state.json` is
untrusted too, so it only decides whether the log is worth reading; the run's status always comes from replaying the
log itself.

Every string is cleaned and cut by `graph_model.text`. The answers and the question texts are model or person text, so
an answer is stored `trust: "model"` when the runner settled the stop by itself and `"human"` when a person did, and
the run, pull request and path nodes are `runner`'s own.
"""

from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from agentflow import forge, lessons, state
from agentflow.config import ASK_PIPELINE, PR_SYNC_PIPELINE
from agentflow.events import EventLog
from agentflow.graph_model import NAME_MAX, SECTION_TEXT_MAX, SIGNATURE_MAX, Edge, Node
from agentflow.graph_model import text as clean
from agentflow.graph_store import run_source

if TYPE_CHECKING:
    from agentflow.config import Config

ANSWERS_MAX = 200  # answers indexed per run
TOUCHED_MAX = 2000  # touched paths linked per run
RUNS_MAX = 2000  # runs indexed in all
RUN_LOG_MAX_BYTES = 32 * 1024 * 1024  # a log over this is not read
STATE_MAX_BYTES = 4 * 1024 * 1024  # a `state.json` over this is not read
ANSWER_MAX = 200  # characters of one answer kept

_PLAIN = re.compile(r"[A-Za-z0-9_.-]{1,200}")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")

Graph = tuple[list[Node], list[Edge], list[str]]


def is_run_id(name: str) -> bool:
    """Whether a folder name has the shape of a run id (the shape `lessons` accepts for a lesson's source)."""
    return lessons.SOURCE.match(f"{name}#1") is not None


def last_commit(events: Sequence[dict]) -> str | None:
    """The sha of the last `step_committed` event that has one, None when there is none."""
    found = None
    for event in events:
        if isinstance(event, dict) and event.get("type") == "step_committed":
            sha = event.get("sha")
            if isinstance(sha, str) and _SHA.fullmatch(sha):
                found = sha
    return found


def _seq(event: object) -> int | None:
    seq = event.get("seq") if isinstance(event, dict) else None
    return seq if isinstance(seq, int) and not isinstance(seq, bool) else None


def _day(event: dict) -> str:
    ts = event.get("ts")
    return clean(ts[:10], 10) if isinstance(ts, str) else ""


def _questions(event: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    questions = event.get("questions")
    for item in questions if isinstance(questions, list) else ():
        if isinstance(item, dict) and isinstance(item.get("id"), str) and isinstance(item.get("question"), str):
            out[item["id"]] = item["question"]
    return out


def run_graph(run_id: str, events: Sequence[dict], *, touched: Sequence[str], item_docs: Sequence[str],
              host: forge.Forge | None = None, cfg: Config | None = None) -> Graph:
    """The nodes and edges of one finished run; `([], [], [note])` for a run that is not terminal.

    `touched` holds the node ids of the files the run changed and `item_docs` those of its item's spec and plan.
    `host` is the forge whose pull request URLs are read; without it the forge `cfg` names is used (None: GitHub). A
    forge that cannot be had (its integration is off, or not built yet) leaves the run no `pr` nodes: never a failure.
    """
    try:
        if host is None:
            try:
                host = forge.for_repo(Path("."), cfg)
            except forge.HostError:
                host = None
        return _run_graph(run_id, events, touched, item_docs, host)
    except Exception as exc:  # fail open: a run the graph cannot read is a note, never a stop
        return [], [], [f"{clean(run_id, NAME_MAX)}: cannot be read ({type(exc).__name__})"]


def _run_graph(run_id: str, events: Sequence[dict], touched: Sequence[str], item_docs: Sequence[str],
               host: forge.Forge | None) -> Graph:
    from agentflow.autonomy import MACHINE_BY  # lazy: autonomy imports flow_control, and a later graph_lane import would make a cycle

    events = sorted((e for e in events if _seq(e) is not None), key=_seq)
    reduced = state.replay(events)
    if reduced.get("pipeline") in (ASK_PIPELINE, PR_SYNC_PIPELINE):  # an ask record is the question's own trail, not project history
        return [], [], []
    status = reduced.get("status")
    label = clean(run_id, NAME_MAX)
    if status not in state.TERMINAL:
        return [], [], [f"{label}: is not finished, so it is not indexed"]
    source = run_source(run_id)
    me = "run:" + run_id
    params = reduced.get("params") if isinstance(reduced.get("params"), dict) else {}
    module = params.get("module")
    module = module if isinstance(module, str) and _PLAIN.fullmatch(module) else ""
    days = [d for d in (_day(e) for e in events) if _DAY.fullmatch(d)]
    first, last = (days[0], days[-1]) if days else ("", "")
    pipeline = reduced.get("pipeline")
    pipeline = pipeline if isinstance(pipeline, str) and _PLAIN.fullmatch(pipeline) else ""  # else the part is dropped
    signature = "; ".join(part for part in (pipeline, str(status),
                                            f"item: {module}" if module else "", f"{first}..{last}" if days else "")
                          if part)
    nodes = [Node(me, "run", label, source, 1, 1, "runner", clean(signature, SIGNATURE_MAX), "")]
    edges: list[Edge] = []
    notes: list[str] = []

    if module:
        edges.append(Edge(me, "item:" + module, "implements", "exact", source))
    edges.extend(Edge(me, doc, "implements", "exact", source) for doc in item_docs)
    paths = list(touched)
    if len(paths) > TOUCHED_MAX:
        notes.append(f"{label}: only the first {TOUCHED_MAX} of {len(paths)} touched paths are linked")
        paths = paths[:TOUCHED_MAX]
    edges.extend(Edge(me, path, "touches", "exact", source) for path in paths)

    asked: dict[str, dict[str, str]] = {}  # a stop's key -> the question texts of its latest raise so far
    given = total = 0
    opened: dict[str, int] = {}  # a pull request's number -> the seq it was opened at
    urls: dict[str, str] = {}
    ready: list[int] = []
    for event in events:
        kind = event.get("type")
        seq = _seq(event)
        if kind == "hitl_raised" and isinstance(event.get("key"), str):
            asked[event["key"]] = _questions(event)
        elif kind == "hitl_answered" and isinstance(event.get("answers"), dict):
            by_runner = event.get("by") in MACHINE_BY
            key = event.get("key")
            for qid, option in event["answers"].items():
                if not isinstance(qid, str) or not isinstance(option, str):
                    continue
                total += 1
                if given >= ANSWERS_MAX:
                    continue
                given += 1
                question = asked.get(key, {}).get(qid, "") if isinstance(key, str) else ""
                node = Node(f"answer:{run_id}#{seq}:{clean(qid, NAME_MAX)}", "answer", clean(qid, NAME_MAX), source, 1, 1,
                            "model" if by_runner else "human", clean(option, ANSWER_MAX), clean(question, SECTION_TEXT_MAX))
                nodes.append(node)
                edges.append(Edge(me, node.id, "contains", "exact", source))
        elif kind == "pr_opened" and isinstance(event.get("url"), str) and host is not None:
            ref = host.pr_ref(event["url"])
            if ref and ref.number not in opened:
                opened[ref.number] = seq
                urls[ref.number] = event["url"]
        elif kind == "pr_marked_ready":
            ready.append(seq)
    if total > given:
        notes.append(f"{label}: only the first {given} of {total} answers are indexed")
    for number, at in opened.items():
        url = urls[number]
        node = Node("pr:" + number, "pr", f"#{number}", source, 1, 1, "runner",
                    (host.pr_ref(url) or forge.PrRef(number, "")).url, "ready" if any(r > at for r in ready) else "draft")
        nodes.append(node)
        edges.append(Edge(me, node.id, "contains", "exact", source))
    return nodes, edges, notes


# --- reading a run's folder ---


def _regular(path: Path, limit: int) -> str | None:
    """None when `path` is a regular file of at most `limit` bytes that is not a symlink, else why not."""
    try:
        info = os.lstat(path)
    except OSError:
        return "cannot be read"
    if stat.S_ISLNK(info.st_mode):
        return "is a symbolic link"
    if not stat.S_ISREG(info.st_mode):
        return "is not a regular file"
    return f"is over {limit} bytes" if info.st_size > limit else None


def read_status(folder: Path) -> tuple[str | None, str | None]:
    """`(status, note)` from the folder's `state.json`; the status is None when it cannot be read."""
    path = folder / "state.json"
    why = _regular(path, STATE_MAX_BYTES)
    if why is not None:
        return None, f"{folder.name}: state.json {why}, so the run is not indexed"
    try:
        value = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None, f"{folder.name}: state.json cannot be read, so the run is not indexed"
    status = value.get("status") if isinstance(value, dict) else None
    return (status, None) if isinstance(status, str) else (None, f"{folder.name}: state.json has no status")


def read_events(folder: Path) -> tuple[list[dict] | None, str | None]:
    """`(events, note)` from the folder's `events.jsonl`, read without the lock; None when it cannot be read."""
    path = folder / "events.jsonl"
    why = _regular(path, RUN_LOG_MAX_BYTES)
    if why is not None:
        return None, f"{folder.name}: events.jsonl {why}, so the run is not indexed"
    try:
        return EventLog(path).read(), None
    except lessons.RUN_ERRORS:
        return None, f"{folder.name}: events.jsonl cannot be read, so the run is not indexed"
