"""The engine's prose invariants (CLAUDE.md, "Invariants") as tests.

Check A: the engine process imports the stdlib and pyyaml only; the parser worker imports the stdlib
and tree-sitter only. Reachability is computed from the AST of every engine file, so a lazy import
inside a function or an `if TYPE_CHECKING:` block counts like a module-level one.
"""
import ast
import json
import sys
import tomllib
from pathlib import Path
from typing import NamedTuple

REPO = Path(__file__).resolve().parents[2]
ENGINE = REPO / "agentflow"
WORKER = "graph_worker.py"
STDLIB = set(sys.stdlib_module_names)


class Import(NamedTuple):
    line: int
    top: str  # the absolute import's top-level name; "" for a relative import
    siblings: tuple[str, ...]  # the sibling files it loads ("lanes.py")


def _sources(engine: Path) -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(engine.glob("*.py"))}


def _from_agentflow(parts: list[str], aliases: list[str], names: set[str]) -> tuple[str, ...]:
    """The siblings of `agentflow.<parts>` (a dotted path) or of `from agentflow import <aliases>`."""
    if parts:
        return (f"{parts[0]}.py",) if f"{parts[0]}.py" in names else ()
    return tuple(f"{a}.py" for a in aliases if f"{a}.py" in names)


def _is_dynamic_import(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    f = node.func
    return (isinstance(f, ast.Attribute) and f.attr == "import_module"
            and isinstance(f.value, ast.Name) and f.value.id == "importlib") or (
        isinstance(f, ast.Name) and f.id in ("__import__", "import_module"))


def _imports(text: str, names: set[str]) -> list[Import]:
    found: list[Import] = []
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if parts[0] == "agentflow":
                    sib = _from_agentflow(parts[1:2], [], names)
                else:
                    sib = (f"{parts[0]}.py",) if f"{parts[0]}.py" in names else ()
                found.append(Import(node.lineno, parts[0], sib))
        elif isinstance(node, ast.ImportFrom):
            aliases = [a.name for a in node.names]
            module = (node.module or "").split(".") if node.module else []
            if node.level:
                sib = _from_agentflow(module[:1], aliases, names)
                found.append(Import(node.lineno, "", sib))
            elif module and module[0] == "agentflow":
                found.append(Import(node.lineno, "agentflow", _from_agentflow(module[1:2], aliases, names)))
            elif module:
                sib = (f"{module[0]}.py",) if f"{module[0]}.py" in names else ()
                found.append(Import(node.lineno, module[0], sib))
        elif _is_dynamic_import(node) and node.args and isinstance(node.args[0], ast.Constant) \
                and isinstance(node.args[0].value, str):
            parts = node.args[0].value.split(".")
            if parts[0] == "agentflow":
                sib = _from_agentflow(parts[1:2], [], names)
            else:
                sib = (f"{parts[0]}.py",) if f"{parts[0]}.py" in names else ()
            found.append(Import(node.lineno, parts[0], sib))
    return found


def _dynamic_imports(text: str) -> list[int]:
    return sorted(n.lineno for n in ast.walk(ast.parse(text)) if _is_dynamic_import(n)
                  and not (n.args and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str)))


def _reach(sources: dict[str, str], entry: str) -> dict[str, tuple[str, ...]]:
    names = set(sources)
    chains: dict[str, tuple[str, ...]] = {entry: (entry,)}
    queue = [entry]
    while queue:
        current = queue.pop(0)
        sibs = sorted({s for imp in _imports(sources[current], names) for s in imp.siblings})
        for sib in sibs:
            if sib in chains or sib not in sources or (sib == WORKER and sib != entry):
                continue
            chains[sib] = chains[current] + (sib,)
            queue.append(sib)
    return chains


def _chain(chain: tuple[str, ...]) -> str:
    return " -> ".join(chain)


def _rule1_hits(sources, reached) -> list[str]:
    names = set(sources)
    stems = {n[:-3] for n in names}
    hits = []
    for name in sorted(reached):
        for imp in _imports(sources[name], names):
            if imp.top == "" or imp.top in STDLIB or imp.top in ("yaml", "agentflow") or imp.top in stems:
                continue
            hits.append(
                f"agentflow/{name}:{imp.line} imports `{imp.top}`, and {name} is loaded by the engine process "
                f"({_chain(reached[name])}).\n"
                "The engine runs on the stdlib and pyyaml only (CLAUDE.md, \"Invariants\"). Use the stdlib instead "
                "(urllib.request,\njson, sqlite3). Code that needs a parser package belongs behind graph_worker.py, "
                "the separate uv script.")
    return hits


def _dynamic_hits(sources, reached) -> list[str]:
    return [f"agentflow/{name}:{line} imports a module whose name is not a constant, and {name} is loaded by the "
            f"engine process ({_chain(reached[name])}). The engine runs on the stdlib and pyyaml only (CLAUDE.md, "
            "\"Invariants\"), and this test can't see what that call loads: import the module by name."
            for name in sorted(reached) for line in _dynamic_imports(sources[name])]


def _rule2_hits(sources, engine_reached, worker_reached) -> list[str]:
    return [f"agentflow/{name} is loaded by neither flow.py nor graph_worker.py. Every engine module is reached from "
            "one of the two entries, so its imports can be checked (CLAUDE.md, \"Invariants\"): import it where it "
            "is used, or delete it if nothing uses it."
            for name in sorted(sources)
            if name not in ("__init__.py", WORKER) and name not in engine_reached and name not in worker_reached]


def _flow_header_dependencies(flow: str) -> list[str]:
    lines, inside = [], False
    for line in flow.splitlines():
        if line.strip() == "# /// script":
            inside = True
        elif inside and line.strip() == "# ///":
            break
        elif inside:
            lines.append(line[2:] if line.startswith("# ") else line.lstrip("#"))
    return tomllib.loads("\n".join(lines)).get("dependencies", [])


def _rule3_hits(pyproject: str, flow: str) -> list[str]:
    declared = [("pyproject.toml's [project] dependencies", tomllib.loads(pyproject)["project"]["dependencies"]),
                ("flow.py's script header dependencies", _flow_header_dependencies(flow))]
    return [f"{what} are {json.dumps(deps)}, and the engine's must be exactly [\"pyyaml>=6\"] (CLAUDE.md, "
            "\"Invariants\"). Remove the new entry and use the stdlib instead; code that needs a parser package "
            "belongs behind graph_worker.py."
            for what, deps in declared if deps != ["pyyaml>=6"]]


def _rule4_hits(sources, worker_reached) -> list[str]:
    names = set(sources)
    stems = {n[:-3] for n in names}
    hits = []
    for name in sorted(worker_reached):
        for imp in _imports(sources[name], names):
            if (imp.top == "" or imp.top in STDLIB or imp.top.startswith("tree_sitter")
                    or imp.top == "agentflow" or imp.top in stems):
                continue
            hits.append(
                f"agentflow/{name}:{imp.line} imports `{imp.top}`, and {name} is loaded by the parser worker "
                f"({_chain(worker_reached[name])}). The worker's script header declares only the tree-sitter "
                "packages, so this import fails at run time (CLAUDE.md, \"Invariants\"). Use the stdlib here, or "
                "move the code to a module only the engine process loads.")
    return hits


def _tree(tmp_path, files):
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    return _sources(tmp_path)


# --------------------------------------------------------------------------- synthetic trees

def test_reach_follows_a_lazy_import_to_a_third_party_import(tmp_path):
    sources = _tree(tmp_path, {"flow.py": "def f():\n    from agentflow import a\n", "a.py": "import requests\n"})
    hits = _rule1_hits(sources, _reach(sources, "flow.py"))
    assert len(hits) == 1
    assert hits[0].startswith("agentflow/a.py:1 imports `requests`, and a.py is loaded by the engine process (flow.py -> a.py).")
    assert "graph_worker.py, the separate uv script" in hits[0]


def test_reach_follows_every_sibling_import_form(tmp_path):
    flow = ("import agentflow.a\nfrom agentflow import b, VERSION\nfrom agentflow.c import x\n"
            "from . import d\nfrom .e import y\nimport importlib\nimportlib.import_module(\"agentflow.f\")\n")
    files = {"flow.py": flow} | {f"{n}.py": "" for n in "abcdef"}
    sources = _tree(tmp_path, files)
    assert set(_reach(sources, "flow.py")) == {"flow.py", "a.py", "b.py", "c.py", "d.py", "e.py", "f.py"}


def test_a_guarded_import_still_counts(tmp_path):
    guarded = "if TYPE_CHECKING:\n    import requests\ntry:\n    import numpy\nexcept ImportError:\n    pass\n"
    sources = _tree(tmp_path, {"flow.py": "from agentflow import a\n", "a.py": guarded})
    hits = _rule1_hits(sources, _reach(sources, "flow.py"))
    assert len(hits) == 2
    assert "`requests`" in hits[0] and "`numpy`" in hits[1]


def test_a_worker_only_module_imported_by_flow_fails_rule_1(tmp_path):
    sources = _tree(tmp_path, {"w.py": "import tree_sitter\n", WORKER: "from agentflow import w\n",
                               "flow.py": "from agentflow import w\n"})
    hits = _rule1_hits(sources, _reach(sources, "flow.py"))
    assert len(hits) == 1
    assert "agentflow/w.py:1 imports `tree_sitter`" in hits[0] and "graph_worker.py" in hits[0]


def test_a_worker_only_module_importing_yaml_fails_rule_4(tmp_path):
    sources = _tree(tmp_path, {WORKER: "from agentflow import w\n", "w.py": "import yaml\nimport tree_sitter_go\n",
                               "flow.py": ""})
    hits = _rule4_hits(sources, _reach(sources, WORKER))
    assert len(hits) == 1
    assert hits[0].startswith("agentflow/w.py:1 imports `yaml`, and w.py is loaded by the parser worker (graph_worker.py -> w.py).")


def test_a_module_neither_entry_reaches_is_dead(tmp_path):
    sources = _tree(tmp_path, {"flow.py": "", WORKER: "", "__init__.py": "", "orphan.py": ""})
    hits = _rule2_hits(sources, _reach(sources, "flow.py"), _reach(sources, WORKER))
    assert len(hits) == 1
    assert hits[0].startswith("agentflow/orphan.py is loaded by neither flow.py nor graph_worker.py.")


def test_a_non_constant_import_module_fails(tmp_path):
    body = "import importlib\ndef f(n):\n    return importlib.import_module(n)\n"
    sources = _tree(tmp_path, {"flow.py": "from agentflow import a\n", "a.py": body})
    hits = _dynamic_hits(sources, _reach(sources, "flow.py"))
    assert len(hits) == 1
    assert hits[0].startswith("agentflow/a.py:3 imports a module whose name is not a constant")


def test_a_second_dependency_fails_rule_3():
    flow = "# /// script\n# dependencies = [\"pyyaml>=6\", \"rich\"]\n# ///\n"
    hits = _rule3_hits("[project]\ndependencies = [\"pyyaml>=6\", \"requests\"]\n", flow)
    assert len(hits) == 2
    assert "pyproject.toml" in hits[0] and "flow.py" in hits[1]
    ok = "# /// script\n# dependencies = [\"pyyaml>=6\"]\n# ///\n"
    assert _rule3_hits("[project]\ndependencies = [\"pyyaml>=6\"]\n", ok) == []


# --------------------------------------------------------------------------- the real tree

def test_the_engine_process_imports_only_the_stdlib_and_yaml():
    sources = _sources(ENGINE)
    reached = _reach(sources, "flow.py")
    assert "lanes.py" in reached and "graph_syntax.py" not in reached
    hits = _rule1_hits(sources, reached) + _dynamic_hits(sources, reached)
    assert not hits, "\n\n".join(hits)


def test_every_engine_module_is_reached_by_an_entry():
    sources = _sources(ENGINE)
    hits = _rule2_hits(sources, _reach(sources, "flow.py"), _reach(sources, WORKER))
    assert not hits, "\n\n".join(hits)


def test_the_engine_declares_only_pyyaml():
    hits = _rule3_hits((REPO / "pyproject.toml").read_text(encoding="utf-8"),
                       (ENGINE / "flow.py").read_text(encoding="utf-8"))
    assert not hits, "\n\n".join(hits)


def test_the_parser_worker_imports_only_the_stdlib_and_tree_sitter():
    sources = _sources(ENGINE)
    reached = _reach(sources, WORKER)
    assert "graph_syntax.py" in reached
    hits = _rule4_hits(sources, reached)
    assert not hits, "\n\n".join(hits)
