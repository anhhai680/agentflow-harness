"""`graph_store.importers` cuts its answer to the cap after it keeps only the edge kinds asked for (#249)."""

from __future__ import annotations

import pytest
from test_graph_store import edge, node

from agentflow import graph_store as gs


@pytest.fixture
def store_conn(tmp_path):
    c, temp = gs.begin(gs.path_for(tmp_path / "state"))
    yield c
    gs.discard(c, temp)


def test_importers_cut_to_the_cap_after_the_kinds_filter(store_conn):
    """The cap used to count rows of every kind, so a few `references` sources that sort before a test file crowded
    its `imports` edge out of a small answer, and the verify affected tier lost the test."""
    lib = node("lib.py")
    gs.replace_graph(store_conn, "lib.py", [lib], [])
    for name in ("a1.py", "a2.py", "a3.py"):
        src = node(name)
        gs.replace_graph(store_conn, name, [src], [edge(src, lib, name, "references")])
    t = node("tests/t.py")
    gs.replace_graph(store_conn, "tests/t.py", [t], [edge(t, lib, "tests/t.py", "imports")])
    assert gs.importers(store_conn, ["lib.py"], 2, kinds=("imports", "tests")) == [("tests/t.py", "imports", "lib.py")]
    assert [row[0] for row in gs.importers(store_conn, ["lib.py"], 2)] == ["a1.py", "a2.py"]  # every kind, as before
