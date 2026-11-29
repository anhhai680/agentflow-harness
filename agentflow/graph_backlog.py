"""The context layer's two repository files as graph nodes: the backlog's items and the pack's lessons.

Both are pure: they take a file's path and text and return `(nodes, edges, notes)`, read no file and no clock, and
never raise. Both files are written by people (`trust: "human"`), but their text is free text, so every string is
cleaned and cut by `graph_model.text`, and an id that is not a plain identifier is dropped with a counted note. A
`Problem` or a malformed entry the parsers report becomes a note, `"<path>: <message>"`.

An item's `specifies` and `implements` edges name the document node its `spec` and `plan` path would have, whether or
not that document exists: the edge may dangle, and a later build that adds the document completes it.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from agentflow import backlog_file, graph_resolve, graph_select, lessons
from agentflow.graph_model import NAME_MAX, SIGNATURE_MAX, Edge, Node
from agentflow.graph_model import text as clean

ITEMS_MAX = 2000  # items indexed from one backlog file
LESSON_TEXT_MAX = 400  # characters of a lesson's body kept in its node's text
_TITLE_MAX = 200
_ID = re.compile(r"[A-Za-z0-9_.-]{1,200}")

Graph = tuple[list[Node], list[Edge], list[str]]


def item_id(item: str) -> str:
    """The node id of the backlog item `item`."""
    return "item:" + item


def lesson_id(lesson: str) -> str:
    return "lesson:" + lesson


def _plain(value: object) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _doc_id(repo_id: str, path: str, doc_roots: Sequence[str]) -> str:
    return graph_resolve.file_node(repo_id, path, graph_select.parses(path, doc_roots)).id


def backlog_graph(repo_id: str, path: str, text: str, doc_roots: Sequence[str]) -> Graph:
    """The item nodes of a backlog file, the `depends_on` edges between them and the `specifies` and `implements`
    edges from their spec and plan documents."""
    try:
        items, problems = backlog_file.parse(text)
    except Exception as exc:  # the parser promises not to raise; this is the graph's own fail-open
        return [], [], [f"{path}: cannot be read as a backlog ({type(exc).__name__})"]
    notes = [f"{path}: {problem.message}" for problem in problems]
    if len(items) > ITEMS_MAX:
        notes.append(f"{path}: only the first {ITEMS_MAX} of {len(items)} items are indexed (the limit is {ITEMS_MAX})")
        items = items[:ITEMS_MAX]
    nodes: list[Node] = []
    edges: list[Edge] = []
    dropped = 0
    for item in items:
        if not _plain(item.id):
            dropped += 1
            continue
        me = item_id(item.id)
        parts = [f"status: {item.status}" if item.status else "", f"lane: {item.lane}" if item.lane else "",
                 f"issue: #{item.issue}" if item.issue is not None else ""]
        signature = clean("; ".join(part for part in parts if part), SIGNATURE_MAX)
        nodes.append(Node(me, "item", clean(item.id, NAME_MAX), path, 1, 1, "human", signature, clean(item.title, _TITLE_MAX)))
        for dep in item.deps:
            if _plain(dep):
                edges.append(Edge(me, item_id(dep), "depends_on", "exact", path))
            else:
                dropped += 1
        if item.spec:
            edges.append(Edge(_doc_id(repo_id, item.spec, doc_roots), me, "specifies", "exact", path))
        if item.plan:
            edges.append(Edge(_doc_id(repo_id, item.plan, doc_roots), me, "implements", "exact", path))
    if dropped:
        notes.append(f"{path}: {dropped} id(s) that are not plain identifiers were left out")
    return nodes, edges, notes


def lessons_graph(path: str, text: str) -> Graph:
    """The lesson nodes of the pack's lessons file. A lesson has no edges: its `applies` phases are in its signature."""
    try:
        found, problems = lessons.parse(text, "L")
    except Exception as exc:  # see backlog_graph
        return [], [], [f"{path}: cannot be read as lessons ({type(exc).__name__})"]
    notes = [f"{path}: {problem}" for problem in problems]
    nodes: list[Node] = []
    dropped = 0
    for lesson in found:
        if not _plain(lesson.id):
            dropped += 1
            continue
        parts = [f"applies: {', '.join(lesson.applies)}" if lesson.applies else "",
                 f"target: {lesson.target}" if lesson.target else "",
                 f"review_by: {lesson.review_by.isoformat()}" if lesson.review_by else ""]
        signature = clean("; ".join(part for part in parts if part), SIGNATURE_MAX)
        body = clean(f"{lesson.title} — {lesson.body[:LESSON_TEXT_MAX]}", _TITLE_MAX + 3 + LESSON_TEXT_MAX)
        nodes.append(Node(lesson_id(lesson.id), "lesson", clean(lesson.id, NAME_MAX), path, 1, 1, "human", signature, body))
    if dropped:
        notes.append(f"{path}: {dropped} lesson id(s) that are not plain identifiers were left out")
    return nodes, [], notes
