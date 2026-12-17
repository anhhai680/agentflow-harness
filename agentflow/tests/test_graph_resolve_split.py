"""The `graph_resolve*` modules form a tree: the shared helpers sit in `graph_resolve_core`, which imports no sibling,
and no two modules import each other (docs/specs/agentflow-issue-210.md)."""

from __future__ import annotations

from graphlib import CycleError, TopologicalSorter
from pathlib import Path

import pytest

from agentflow.tests.test_invariants import _imports

ENGINE = Path(__file__).resolve().parents[1]
CORE = "graph_resolve_core.py"
MAX_LINES = 1000


def _sources() -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(ENGINE.glob("graph_resolve*.py"))}


def _siblings(sources: dict[str, str]) -> dict[str, set[str]]:
    """For each file, the other `graph_resolve*` files it imports (a lazy import inside a function counts)."""
    names = set(sources)
    return {name: {s for imp in _imports(text, names) for s in imp.siblings if s != name} for name, text in sources.items()}


def _core_hits(sources: dict[str, str]) -> list[str]:
    return [f"agentflow/{CORE} imports {sib}, but the shared helpers module must import no sibling graph_resolve module "
            f"(a sibling imports core, never the other way round)"
            for sib in sorted(_siblings(sources).get(CORE, ()))]


def _cycle_hits(sources: dict[str, str]) -> list[str]:
    try:
        TopologicalSorter(_siblings(sources)).prepare()
    except CycleError as error:
        loop = " -> ".join(error.args[1])
        return [f"the graph_resolve modules import each other in a cycle ({loop}); each module may import only modules "
                "that sit below it, as docs/specs/agentflow-issue-210.md lays out"]
    return []


def _size_hits(sources: dict[str, str]) -> list[str]:
    return [f"agentflow/{name} has {len(text.splitlines())} lines, but a source file must stay under {MAX_LINES} "
            f"(split it by topic, as docs/specs/agentflow-issue-210.md does)"
            for name, text in sources.items() if len(text.splitlines()) >= MAX_LINES]


def test_every_module_is_under_the_size_limit():
    assert _size_hits(_sources()) == []


def test_the_size_rule_names_the_file():
    [hit] = _size_hits({"graph_resolve_go.py": "x = 1\n" * 1000, "graph_resolve_jvm.py": "x = 1\n" * 999})
    assert "graph_resolve_go.py" in hit and "1000" in hit


def test_core_imports_no_sibling():
    sources = _sources()
    assert CORE in sources
    assert _core_hits(sources) == []


def test_no_import_cycle():
    assert _cycle_hits(_sources()) == []


@pytest.mark.parametrize("line", [
    "from agentflow.graph_resolve_go import go_target",
    "from agentflow import graph_resolve_go",
    "import agentflow.graph_resolve_go",
    "def f():\n    from agentflow.graph_resolve_go import go_target",
])
def test_core_rule_sees_every_import_form(line):
    [hit] = _core_hits({CORE: line, "graph_resolve_go.py": ""})
    assert CORE in hit and "graph_resolve_go.py" in hit


def test_a_cycle_is_named():
    [hit] = _cycle_hits({"graph_resolve.py": "from agentflow.graph_resolve_go import go_target",
                         "graph_resolve_go.py": "def f():\n    from agentflow.graph_resolve import resolve"})
    assert "graph_resolve.py" in hit and "graph_resolve_go.py" in hit


def test_a_shared_import_is_no_cycle():
    core = "from agentflow.graph_resolve_core import Index"
    assert _cycle_hits({"graph_resolve.py": core + "\nfrom agentflow.graph_resolve_go import go_target",
                        "graph_resolve_go.py": core, CORE: ""}) == []
