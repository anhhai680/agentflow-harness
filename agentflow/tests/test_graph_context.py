"""The graph's context layer: the backlog's items and the pack's lessons as nodes, built beside the code graph."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from pathlib import Path

import pytest
from conftest import PYTHON_CONFIG, run_git

from agentflow import graph_backlog, graph_store, pack
from agentflow.config import GraphPolicy, WorkSource, load_config
from agentflow.graph_backlog import ITEMS_MAX, backlog_graph, item_id, lessons_graph
from agentflow.graph_build import build
from agentflow.graph_model import SCHEMA_VERSION

BACKLOG = """version: 1
items:
  - {id: core, title: "Core", status: done, spec: docs/specs/core.md}
  - {id: web, title: "Web UI", status: ready, lane: feature, spec: docs/specs/web.md,
     plan: docs/plans/2026-01-01-web.md, depends_on: [core], issue: 12}
"""

LESSONS = """# Lessons

## L-0001 Run the portability gate early
- applies: build, verify
- review_by: 2099-01-01
- target: gate_first_pass:portability
Run the portability gate before the first commit of a task.

## L-0002 Keep prompts short
Prompts over a page lose their last instruction.
"""


def git_commit(root: Path, files: dict[str, bytes | None], message: str = "c", force: bool = False) -> str:
    """Write (or, for None, delete) `files` and commit all of it; the new commit's id."""
    for path, data in files.items():
        target = root / path
        if data is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    run_git(root, "add", "-A", *(["-f", *files] if force else []))
    run_git(root, "commit", "-q", "--allow-empty", "-m", message)
    return run_git(root, "rev-parse", "HEAD").strip()


@dataclass
class GraphRepo:
    """A temp git repository with a backlog pack, `graph.enabled` on, and a backlog and lessons file committed."""

    path: Path
    cfg: object
    repo_id: str

    def build(self, **kwargs):
        return build(self.path, self.cfg, download=False, **kwargs)

    def commit(self, files: dict[str, bytes | None], force: bool = False) -> str:
        return git_commit(self.path, files, force=force)

    def read(self, fn, *args):
        conn = graph_store.open_read(graph_store.path_for(pack.state_dir(self.path)))
        try:
            return fn(conn, *args)
        finally:
            conn.close()

    def node(self, node_id: str):
        return self.read(graph_store.node, node_id)

    def edges(self) -> set[tuple[str, str, str]]:
        return {(e[0], e[1], e[2]) for e in self.read(graph_store.dump)["edges"]}


@pytest.fixture
def graph_repo(tmp_path) -> GraphRepo:
    root = tmp_path / "repo"
    root.mkdir()
    run_git(root, "init", "-q", "-b", "main")
    run_git(root, "config", "user.name", "Test")
    run_git(root, "config", "user.email", "test@example.com")
    run_git(root, "config", "commit.gpgsign", "false")
    git_commit(root, {"backlog.yml": BACKLOG.encode(), pack.LESSONS_FILE: LESSONS.encode(),
                      "pkg/a.py": b"def a():\n    return 1\n", "docs/specs/web.md": b"# Web\n\nStatus: approved\n"})
    base = load_config(PYTHON_CONFIG)
    docs = {**base.project.docs, "specs": "docs/specs"}
    cfg = dataclasses.replace(base, graph=GraphPolicy(enabled=True), work_source=WorkSource("backlog", "backlog.yml"),
                              project=dataclasses.replace(base.project, docs=docs))
    return GraphRepo(root, cfg, pack.repo_id(root))


def edge_set(edges) -> set[tuple[str, str, str]]:
    return {(e.src, e.dst, e.kind) for e in edges}


# --- the pure extractors ---


def test_backlog_graph_items_and_edges():
    nodes, edges, notes = backlog_graph("r", "backlog.yml", BACKLOG, ("docs",))
    assert {n.id for n in nodes} == {"item:core", "item:web"} and all(n.trust == "human" for n in nodes)
    assert all(n.kind == "item" and n.path == "backlog.yml" and (n.line, n.end) == (1, 1) for n in nodes)
    web = next(n for n in nodes if n.id == "item:web")
    assert (web.name, web.signature, web.text) == ("web", "status: ready; lane: feature; issue: #12", "Web UI")
    assert next(n for n in nodes if n.id == "item:core").signature == "status: done"
    got = edge_set(edges)
    assert ("item:web", "item:core", "depends_on") in got
    assert ("r:doc:docs/specs/web.md#", "item:web", "specifies") in got
    assert ("r:doc:docs/specs/core.md#", "item:core", "specifies") in got
    assert ("r:doc:docs/plans/2026-01-01-web.md#", "item:web", "implements") in got
    assert len(got) == len(edges) == 4 and all(e.confidence == "exact" and e.origin == "backlog.yml" for e in edges)
    assert notes == []


def test_backlog_graph_doc_id_follows_the_resolver_for_a_non_markdown_spec():
    # a path the doc roots do not make a doc is named as the resolver would name it: a file
    nodes, edges, _ = backlog_graph("r", "backlog.yml", "version: 1\nitems:\n  - {id: a, title: A, spec: notes/x.txt}\n", ())
    assert edge_set(edges) == {("r:file:notes/x.txt#", "item:a", "specifies")} and len(nodes) == 1


def test_backlog_graph_malformed_gives_notes_and_no_nodes():
    nodes, edges, notes = backlog_graph("r", "backlog.yml", "items: [unclosed", ("docs",))
    assert nodes == [] and edges == [] and notes and all(n.startswith("backlog.yml: ") for n in notes)


def test_backlog_graph_a_bad_item_is_a_note_and_the_others_stay():
    text = "version: 1\nitems:\n  - {id: ok, title: Fine}\n  - {id: bad, title: Odd, status: nope}\n"
    nodes, _, notes = backlog_graph("r", "backlog.yml", text, ())
    assert [n.id for n in nodes] == ["item:ok"] and len(notes) == 1


def test_backlog_graph_over_the_parsers_limit_is_a_note_and_no_nodes():
    text = "version: 1\nitems:\n" + "".join(f"  - {{id: i{n}, title: T}}\n" for n in range(ITEMS_MAX + 1))
    nodes, edges, notes = backlog_graph("r", "backlog.yml", text, ())
    assert nodes == [] and edges == [] and len(notes) == 1 and str(ITEMS_MAX) in notes[0]


def test_backlog_graph_caps_items(monkeypatch):
    monkeypatch.setattr(graph_backlog, "ITEMS_MAX", 3)
    text = "version: 1\nitems:\n" + "".join(f"  - {{id: i{n}, title: T, depends_on: [i0]}}\n" for n in range(5))
    nodes, edges, notes = backlog_graph("r", "backlog.yml", text, ())
    assert [n.id for n in nodes] == ["item:i0", "item:i1", "item:i2"]
    assert len(edges) == 3 and len(notes) == 1 and "3" in notes[0]


def test_backlog_graph_never_raises_on_garbage():
    for text in ("", "\x00\x01", "- a\n- b\n", "version: 1\nitems: {a: b}\n", "version: 1\nitems:\n  - 5\n"):
        nodes, edges, notes = backlog_graph("r", "backlog.yml", text, ())
        assert nodes == [] and edges == []


def test_item_id():
    assert item_id("web") == "item:web"


def test_lessons_graph_nodes():
    nodes, edges, notes = lessons_graph(pack.LESSONS_FILE, LESSONS)
    assert [n.id for n in nodes] == ["lesson:L-0001", "lesson:L-0002"] and edges == [] and notes == []
    first, second = nodes
    assert (first.kind, first.name, first.trust, first.path) == ("lesson", "L-0001", "human", pack.LESSONS_FILE)
    assert first.signature == "applies: build, verify; target: gate_first_pass:portability; review_by: 2099-01-01"
    assert first.text == "Run the portability gate early — Run the portability gate before the first commit of a task."
    assert second.signature == "" and second.text.startswith("Keep prompts short — ")
    assert len(first.text) <= len(first.name) + 3 + 400 + 200


def test_lessons_graph_a_longest_body_fits_and_the_graph_cut_holds(monkeypatch):
    from agentflow import lessons

    body = "w" * lessons.BODY_MAX
    nodes, _, notes = lessons_graph("l.md", f"## L-0001 T\n{body}\n")
    assert notes == [] and len(nodes) == 1 and nodes[0].text == "T — " + body
    monkeypatch.setattr(graph_backlog, "LESSON_TEXT_MAX", 10)
    nodes, _, _ = lessons_graph("l.md", f"## L-0001 T\n{body}\n")
    assert nodes[0].text == "T — " + "w" * 10


def test_lessons_graph_a_malformed_entry_is_a_note():
    nodes, _, notes = lessons_graph("l.md", "## L-0001 T\n- bogus: 1\nbody\n\n## L-0002 U\nfine\n")
    assert [n.id for n in nodes] == ["lesson:L-0002"] and notes and notes[0].startswith("l.md: ")


# --- the build ---


def test_schema_version_is_2():
    assert SCHEMA_VERSION == 2


def test_build_indexes_backlog_and_lessons(graph_repo):
    result = graph_repo.build()
    web = graph_repo.node("item:web")
    assert web.path == "backlog.yml" and web.kind == "item" and web.trust == "human"
    assert graph_repo.node("lesson:L-0001").path == pack.LESSONS_FILE
    assert graph_repo.node(f"{graph_repo.repo_id}:file:backlog.yml#") is not None  # the file node stays
    assert graph_repo.node(f"{graph_repo.repo_id}:doc:{pack.LESSONS_FILE}#") is not None
    got = graph_repo.edges()
    assert ("item:web", "item:core", "depends_on") in got
    # a spec that exists is the node `specifies` points at; the plan that does not exist dangles
    assert (f"{graph_repo.repo_id}:doc:docs/specs/web.md#", "item:web", "specifies") in got
    assert graph_repo.node(f"{graph_repo.repo_id}:doc:docs/specs/web.md#") is not None
    assert (f"{graph_repo.repo_id}:doc:docs/plans/2026-01-01-web.md#", "item:web", "implements") in got
    assert not [n for n in result.notes if "backlog.yml" in n]


def test_a_changed_backlog_is_read_again_and_a_removed_item_leaves(graph_repo):
    graph_repo.build()
    graph_repo.commit({"backlog.yml": b"version: 1\nitems:\n  - {id: core, title: Core}\n"})
    graph_repo.build()
    assert graph_repo.node("item:web") is None and graph_repo.node("item:core") is not None
    assert not [e for e in graph_repo.edges() if e[2] == "depends_on"]


def test_a_deleted_backlog_has_no_items(graph_repo):
    graph_repo.build()
    graph_repo.commit({"backlog.yml": None})
    graph_repo.build()
    assert graph_repo.node("item:web") is None and graph_repo.node(f"{graph_repo.repo_id}:file:backlog.yml#") is None


def test_unchanged_backlog_is_not_read_again(graph_repo, monkeypatch):
    graph_repo.build()
    calls = []
    real_backlog, real_lessons = graph_backlog.backlog_graph, graph_backlog.lessons_graph
    monkeypatch.setattr(graph_backlog, "backlog_graph", lambda *a: calls.append("backlog") or real_backlog(*a))
    monkeypatch.setattr(graph_backlog, "lessons_graph", lambda *a: calls.append("lessons") or real_lessons(*a))
    graph_repo.commit({"pkg/b.py": b"def b():\n    return 2\n"})
    graph_repo.build()
    assert calls == []
    assert graph_repo.node("item:web") is not None and graph_repo.node("lesson:L-0002") is not None
    graph_repo.commit({pack.LESSONS_FILE: LESSONS.encode() + b"\n## L-0003 Third\nA third lesson.\n"})
    graph_repo.build()
    assert calls == ["lessons"] and graph_repo.node("lesson:L-0003") is not None


def test_ignored_backlog_has_no_items(graph_repo):
    graph_repo.commit({".gitignore": b"backlog.yml\n"}, force=True)
    graph_repo.build()
    assert graph_repo.node("item:web") is None and graph_repo.node("item:core") is None
    assert graph_repo.node("lesson:L-0001") is not None  # the lessons file is not ignored


def test_moving_the_backlog_path_rejudges(graph_repo):
    graph_repo.build()
    graph_repo.commit({"work/backlog.yml": BACKLOG.encode()})
    moved = dataclasses.replace(graph_repo.cfg, work_source=WorkSource("backlog", "work/backlog.yml"))
    result = build(graph_repo.path, moved, download=False)
    assert result.full  # the settings JSON differs, so every path is judged again
    assert graph_repo.node("item:web").path == "work/backlog.yml"
    assert graph_repo.node(f"{graph_repo.repo_id}:file:backlog.yml#") is not None  # the old file is an ordinary file
    assert [n for n in graph_repo.read(graph_store.nodes_at, "backlog.yml") if n.kind == "item"] == []


def test_a_pack_with_no_backlog_source_has_no_items(graph_repo):
    off = dataclasses.replace(graph_repo.cfg, work_source=WorkSource("specs", ""))
    build(graph_repo.path, off, download=False)
    assert graph_repo.node("item:web") is None and graph_repo.node("lesson:L-0001") is not None


def test_a_backlog_over_the_size_cap_is_a_note_not_a_stop(graph_repo):
    small = dataclasses.replace(graph_repo.cfg, graph=GraphPolicy(enabled=True, max_file_kb=1))
    graph_repo.commit({"backlog.yml": (BACKLOG + "# " + "x" * 2000 + "\n").encode()})
    result = build(graph_repo.path, small, download=False)
    assert graph_repo.node("item:web") is None
    assert any("backlog.yml" in n for n in result.notes)


def test_a_binary_backlog_is_a_note_not_a_stop(graph_repo):
    graph_repo.commit({"backlog.yml": b"\xff\xfe version: 1\n"})
    result = graph_repo.build()
    assert graph_repo.node("item:web") is None and any("backlog.yml" in n for n in result.notes)


def test_a_malformed_backlog_notes_and_keeps_the_rest(graph_repo):
    graph_repo.commit({"backlog.yml": b"items: [unclosed"})
    result = graph_repo.build()
    assert graph_repo.node("lesson:L-0001") is not None and graph_repo.node("item:web") is None
    assert any(n.startswith("backlog.yml: ") for n in result.notes)


def test_delta_equals_full_with_context(graph_repo, tmp_path, monkeypatch):
    graph_repo.build()
    graph_repo.commit({"backlog.yml": BACKLOG.encode().replace(b"Web UI", b"Web console"), "pkg/a.py": b"def a():\n    return 2\n"})
    delta = graph_repo.build()
    assert not delta.full
    dumped = graph_repo.read(graph_store.dump)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "elsewhere"))
    full = graph_repo.build(full=True)
    assert full.full and full.commit == delta.commit
    again = graph_repo.read(graph_store.dump)
    for table in ("nodes", "edges", "files"):
        assert sorted(again[table]) == sorted(dumped[table]), table
    assert graph_repo.node("item:web").text == "Web console"

