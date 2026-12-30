"""The engine's prose invariants (CLAUDE.md, "Invariants") as tests.

Check A: the engine process imports the stdlib and pyyaml only; the parser worker imports the stdlib
and tree-sitter only. Reachability is computed from the AST of every engine file, so a lazy import
inside a function or an `if TYPE_CHECKING:` block counts like a module-level one.
"""
import ast
import copy
import io
import json
import re
import sys
import tokenize
import tomllib
from pathlib import Path
from typing import NamedTuple

import pytest
from config_key_scan import OPEN_MAPS, code_sourced, form_field_keys, known_keys, message, undecided
from conftest import PYTHON_CONFIG
from host_seam_scan import (
    azure_client_hits,
    gitlab_client_hits,
    gitlab_repo_hits,
    keychain_hits,
    safe_text_hits,
    send_hits,
    violations,
)
from merge_word_scan import flag_hits, merge_hits
from parse_scan import parse_hits
from stdin_scan import encoding_hits, stdin_hits

from agentflow import config_edit, config_keys, layers
from agentflow.config import load_config

REPO = Path(__file__).resolve().parents[2]
ENGINE = REPO / "agentflow"
BASELINE = ENGINE / "tests" / "fixtures" / "invariants" / "baseline.json"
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


FIXES = {
    "E402": "move the import to the top of the module, or into the function that needs it",
    "E731": "write a `def`",
    "BLE001": "catch the exceptions the call can raise",
    "attr-defined": "check the attribute exists, or narrow the type with an isinstance check",
    "arg-type": "pass the type the function declares, or convert the value first",
}
GENERIC_FIX = "change the code so the rule holds"

_NOQA = re.compile(r"#\s*noqa(?::\s*([A-Za-z0-9,\s]+))?", re.IGNORECASE)
_TYPE_IGNORE = re.compile(r"#\s*type:\s*ignore(?:\[([^\]]*)\])?")
_PRAGMA = re.compile(r"#\s*pragma:\s*no cover")
_CODE = re.compile(r"[A-Za-z]+\d+")


def _markers(text: str) -> list[tuple[int, str]]:
    """(line, kind) of each suppression marker, read from COMMENT tokens only."""
    found: list[tuple[int, str]] = []
    for tok in tokenize.generate_tokens(io.StringIO(text).readline):
        if tok.type != tokenize.COMMENT:
            continue
        line = tok.start[0]
        for m in _NOQA.finditer(tok.string):
            codes = _CODE.findall(m.group(1) or "")
            found += [(line, f"noqa:{c.upper()}") for c in codes] or [(line, "noqa:*")]
        for m in _TYPE_IGNORE.finditer(tok.string):
            codes = [c.strip() for c in (m.group(1) or "").split(",") if c.strip()]
            found += [(line, f"type-ignore:{c}") for c in codes] or [(line, "type-ignore:*")]
        if _PRAGMA.search(tok.string):
            found.append((line, "pragma-no-cover"))
    return found


def _marker_files(engine: Path, repo: Path) -> dict[str, str]:
    skip = engine.relative_to(repo).as_posix() + "/tests/fixtures/"
    files = {}
    for p in sorted(engine.rglob("*.py")):
        rel = p.relative_to(repo).as_posix()
        if not rel.startswith(skip):
            files[rel] = p.read_text(encoding="utf-8")
    return files


def _marker_counts(files: dict[str, str]) -> dict[str, dict[str, int]]:
    counts: dict[str, dict[str, int]] = {}
    for path, text in files.items():
        for _, kind in _markers(text):
            counts.setdefault(path, {}).setdefault(kind, 0)
            counts[path][kind] += 1
    return counts


def _load_baseline(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _spelling(kind: str) -> str:
    if kind == "pragma-no-cover":
        return "# pragma: no cover"
    family, code = kind.split(":", 1)
    if family == "noqa":
        return "# noqa" if code == "*" else f"# noqa: {code}"
    return "# type: ignore" if code == "*" else f"# type: ignore[{code}]"


def _fix_clause(kind: str) -> str:
    if kind == "pragma-no-cover":
        return "for pragma: no cover, test the line"
    family, code = kind.split(":", 1)
    label = code if code != "*" else ("noqa" if family == "noqa" else "type: ignore")
    return f"for {label}, {FIXES.get(code, GENERIC_FIX)}"


def _suppression_hits(files: dict[str, str], baseline: dict[str, dict[str, int]]) -> list[str]:
    hits = []
    for path in sorted(files):
        marks = _markers(files[path])
        for kind in sorted({k for _, k in marks}):
            lines = [line for line, k in marks if k == kind]
            allowed = baseline.get(path, {}).get(kind, 0)
            if len(lines) > allowed:
                hits.append(
                    f"{path}:{lines[-1]} adds `{_spelling(kind)}`; {path.rsplit('/', 1)[-1]} may hold {allowed} of "
                    f"those and now holds {len(lines)}. Fix the code instead\n"
                    f"of suppressing the rule (CLAUDE.md, \"Lint is required\"): {_fix_clause(kind)}.")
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


def test_marker_kinds():
    text = ("x = 1  # noqa\ny = 2  # noqa: E731, F401\nz = 3  # type: ignore[attr-defined]\n"
            "w = 4  # type: ignore\nif v:  # pragma: no cover\n")
    assert _markers(text) == [(1, "noqa:*"), (2, "noqa:E731"), (2, "noqa:F401"), (3, "type-ignore:attr-defined"),
                              (4, "type-ignore:*"), (5, "pragma-no-cover")]


def test_a_marker_in_a_string_is_not_counted():
    assert _markers('s = "# noqa: E731"\n"""# type: ignore"""\n') == []


def test_a_new_noqa_fails():
    text = "a = lambda: 1  # noqa: E731\nb = 2\nc = 3\nd = 4\ne = lambda: 5  # noqa: E731\n"
    hits = _suppression_hits({"agentflow/a.py": text}, {"agentflow/a.py": {"noqa:E731": 1}})
    assert hits == ["agentflow/a.py:5 adds `# noqa: E731`; a.py may hold 1 of those and now holds 2. Fix the code instead\n"
                    "of suppressing the rule (CLAUDE.md, \"Lint is required\"): for E731, write a `def`."]


def test_a_lowered_count_passes():
    files = {"agentflow/a.py": "a = lambda: 1  # noqa: E731\n"}
    assert _suppression_hits(files, {"agentflow/a.py": {"noqa:E731": 3}}) == []


def test_a_new_file_with_a_marker_fails():
    files = {"agentflow/tests/test_new.py": "x = f()  # type: ignore[arg-type]\n"}
    hits = _suppression_hits(files, {})
    assert len(hits) == 1
    assert "agentflow/tests/test_new.py:1" in hits[0] and "may hold 0 of those and now holds 1" in hits[0]
    assert "pass the type the function declares" in hits[0]


def test_fixtures_are_not_counted(tmp_path):
    for rel in ("agentflow/tests/fixtures/repos/x.py", "agentflow/a.py"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("x = 1  # noqa\n", encoding="utf-8")
    assert list(_marker_files(tmp_path / "agentflow", tmp_path)) == ["agentflow/a.py"]


# --------------------------------------------------------------------------- rule 5: the platform seam

PLATFORM_BACKENDS = frozenset({
    "platform_posix.py", "platform_windows.py", "platform_windows_api.py", "platform_windows_files.py",
    "platform_windows_jobs.py", "platform_windows_procs.py", "platform_windows_acl.py",
    "platform_windows_rules.py",
})
POSIX_OS_NAMES = frozenset({"kill", "killpg", "getsid", "getpgid", "getpgrp", "getuid", "geteuid",
                            "O_NOFOLLOW", "O_NONBLOCK", "O_DIRECTORY"})


def _rule5_form(node: ast.AST) -> str | None:
    """Name the POSIX-only form `node` is, or None."""
    if isinstance(node, ast.Import) and any(a.name == "fcntl" for a in node.names):
        return "`import fcntl`"
    if isinstance(node, ast.ImportFrom) and node.module == "fcntl" and node.level == 0:
        return "`from fcntl import`"
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        if node.value.id == "os" and node.attr in POSIX_OS_NAMES:
            return f"`os.{node.attr}`"
        if node.value.id == "signal" and node.attr == "SIGHUP":
            return "`signal.SIGHUP`"
    if isinstance(node, ast.Call):
        args = node.args
        if (isinstance(node.func, ast.Name) and node.func.id == "getattr" and len(args) >= 2
                and isinstance(args[0], ast.Name) and args[0].id == "os"
                and isinstance(args[1], ast.Constant) and args[1].value in POSIX_OS_NAMES):
            return f"`getattr(os, {args[1].value!r})`"
    if isinstance(node, ast.keyword):
        if node.arg in ("start_new_session", "dir_fd"):
            return f"the `{node.arg}=` argument"
        if node.arg == "shell" and isinstance(node.value, ast.Constant) and node.value.value is True:
            return "the `shell=True` argument"
    if isinstance(node, (ast.List, ast.Tuple)) and node.elts:
        first = node.elts[0]
        if isinstance(first, ast.Constant) and first.value == "ps":
            return "a `ps` command line"
    return None


def _rule5_hits(sources: dict[str, str]) -> list[str]:
    """POSIX-only forms outside the platform backend and the graph worker."""
    hits: list[str] = []
    for name, text in sorted(sources.items()):
        base = Path(name).name
        if base in PLATFORM_BACKENDS or base == WORKER:
            continue
        for node in ast.walk(ast.parse(text)):
            form = _rule5_form(node)
            if form is None:
                continue
            line = getattr(node, "lineno", 1)
            hits.append(f"{name}:{line}: {form} outside the platform seam; call agentflow.platform_compat instead")
    return hits


@pytest.mark.parametrize("src", [
    "import fcntl\n",
    "def f():\n    import fcntl\n",
    "from fcntl import flock\n",
    "import os\nos.kill(1, 0)\n",
    "import os\nos.killpg(1, 9)\n",
    "import os\nos.getsid(0)\n",
    "import os\nos.getpgid(0)\n",
    "import os\nos.getpgrp()\n",
    "import os\nos.getuid()\n",
    "import os\nos.geteuid()\n",
    "import os\nx = os.O_NOFOLLOW\n",
    "import os\nx = os.O_NONBLOCK\n",
    "import os\nx = os.O_DIRECTORY\n",
    "import signal\nsignal.signal(signal.SIGHUP, h)\n",
    "import os\nx = getattr(os, 'O_NOFOLLOW', 0)\n",
    "run(cmd, start_new_session=True)\n",
    "run(cmd, start_new_session=flag)\n",
    "open(p, dir_fd=3)\n",
    "run(cmd, shell=True)\n",
    "run(['ps', '-o', 'rss='])\n",
    "run(('ps', '-p', '1'))\n",
])
def test_rule5_fires_on_each_form(src):
    hits = _rule5_hits({"m.py": src})
    assert len(hits) == 1
    assert "outside the platform seam; call agentflow.platform_compat instead" in hits[0]
    assert hits[0].startswith("m.py:")


def test_rule5_ignores_lookalikes():
    src = ("# \"/dev/null\"\n"
           "x.killpg(1, 9)\n"
           "import os\n"
           "os.kill_all\n"
           "getattr(os, 'O_CLOEXEC', 0)\n"
           "run(cmd, shell=False)\n"
           "y = ['git', 'ps']\n"
           "self.dir_fd = 3\n"
           "start_new_session = True\n")
    assert _rule5_hits({"m.py": src}) == []


def test_every_windows_backend_file_is_listed():
    on_disk = {p.name for p in ENGINE.glob("platform_windows*.py")}
    assert on_disk <= PLATFORM_BACKENDS


def test_rule5_skips_the_backend_and_the_worker():
    src = "import fcntl\n"
    files = {f"agentflow/{name}": src for name in PLATFORM_BACKENDS} | {"agentflow/graph_worker.py": src}
    assert _rule5_hits(files) == []
    assert len(_rule5_hits({"agentflow/platform_compat.py": src})) == 1


def _is_platform_call(node: ast.AST, attr: str) -> bool:
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == attr and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "platform_compat")


def _spawn_track_hits(sources: dict[str, str]) -> list[str]:
    """A spawn with `spawn_options()` must have a `track(...)` after it in the same function."""
    hits: list[str] = []
    funcs = (ast.FunctionDef, ast.AsyncFunctionDef)
    for name, text in sorted(sources.items()):
        tree = ast.parse(text)
        owner: dict[int, ast.AST | None] = {}

        def walk(node: ast.AST, fn: ast.AST | None) -> None:
            for child in ast.iter_child_nodes(node):
                owner[id(child)] = fn
                walk(child, child if isinstance(child, funcs) else fn)

        walk(tree, None)
        for node in ast.walk(tree):
            if not _is_platform_call(node, "spawn_options"):
                continue
            fn = owner.get(id(node))
            tracked = fn is not None and any(
                _is_platform_call(n, "track") and n.lineno > node.lineno for n in ast.walk(fn))
            if not tracked:
                hits.append(f"{name}:{node.lineno}: a spawn with platform_compat.spawn_options() has no "
                            "platform_compat.track(...) after it in the same function (D22)")
    return hits


SPAWN = "def f():\n    p = Popen(a, **platform_compat.spawn_options())\n"


def test_spawn_track_rule_fires_without_track():
    hits = _spawn_track_hits({"m.py": SPAWN})
    assert len(hits) == 1 and hits[0].startswith("m.py:2:") and "(D22)" in hits[0]


def test_spawn_track_rule_fires_when_track_is_in_another_function():
    assert len(_spawn_track_hits({"m.py": SPAWN + "def g(p):\n    platform_compat.track(p)\n"})) == 1


def test_spawn_track_rule_fires_when_track_comes_first():
    src = "def f():\n    platform_compat.track(p)\n    p = Popen(a, **platform_compat.spawn_options())\n"
    assert len(_spawn_track_hits({"m.py": src})) == 1


def test_spawn_track_rule_fires_at_module_level():
    assert len(_spawn_track_hits({"m.py": "p = Popen(a, **platform_compat.spawn_options())\n"
                                          "platform_compat.track(p)\n"})) == 1


def test_spawn_track_rule_passes_with_track():
    assert _spawn_track_hits({"m.py": SPAWN + "    platform_compat.track(p)\n"}) == []


# --------------------------------------------------------------------------- the real tree

def test_every_engine_spawn_is_tracked():
    hits = _spawn_track_hits(_sources(ENGINE))
    assert not hits, "\n\n".join(hits)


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


def test_suppression_markers_never_increase():
    hits = _suppression_hits(_marker_files(ENGINE, REPO), _load_baseline(BASELINE)["suppressions"])
    assert not hits, "\n\n".join(hits)


def test_the_parser_worker_imports_only_the_stdlib_and_tree_sitter():
    sources = _sources(ENGINE)
    reached = _reach(sources, WORKER)
    assert "graph_syntax.py" in reached
    hits = _rule4_hits(sources, reached)
    assert not hits, "\n\n".join(hits)


def test_nothing_in_agentflow_can_merge():
    files = {f"agentflow/{name}": text for name, text in _sources(ENGINE).items()}
    others = [*ENGINE.glob("prompts/*.md"), PYTHON_CONFIG]
    files |= {p.relative_to(REPO).as_posix(): p.read_text(encoding="utf-8") for p in others}
    assert "agentflow/lanes.py" in files and any(name.endswith(".md") for name in files)
    hits = merge_hits(files)
    assert not hits, "\n\n".join(hits)


def test_no_merge_module_builds_a_forbidden_flag():
    hits = flag_hits({f"agentflow/{name}": text for name, text in _sources(ENGINE).items()})
    assert not hits, "\n\n".join(hits)


@pytest.fixture(scope="module")
def engine_trees() -> dict[str, ast.AST]:
    """Every engine file outside `tests/`, parsed, by its path relative to `agentflow/`."""
    paths = {p.relative_to(ENGINE).as_posix(): p for p in sorted(ENGINE.rglob("*.py"))}
    return {name: ast.parse(p.read_text(encoding="utf-8")) for name, p in paths.items() if not name.startswith("tests/")}


@pytest.fixture(scope="module")
def engine_modules(engine_trees) -> dict[str, ast.AST]:
    return {name: tree for name, tree in engine_trees.items() if "/" not in name and name != "__init__.py"}


def test_no_engine_module_runs_gh_outside_the_host_modules(engine_modules):
    assert "lanes.py" in engine_modules
    hits = [hit for name, tree in engine_modules.items() for hit in violations(name, tree)]
    assert not hits, "\n\n".join(hits)


def test_only_these_modules_import_the_gitlab_client(engine_modules):
    hits = gitlab_client_hits(engine_modules)
    assert not hits, "\n\n".join(hits)


def test_only_the_two_adapters_import_gitlab_repo(engine_modules):
    hits = gitlab_repo_hits(engine_modules)
    assert not hits, "\n\n".join(hits)


def test_only_these_modules_import_the_azure_client(engine_modules):
    hits = azure_client_hits(engine_modules)
    assert not hits, "\n\n".join(hits)


def test_only_the_token_modules_name_the_linux_keychain_tool(engine_modules):
    hits = keychain_hits(engine_modules)
    assert not hits, "\n\n".join(hits)


def test_only_the_text_module_creates_safe_text(engine_trees):
    hits = safe_text_hits(engine_trees) + send_hits(engine_trees)
    assert not hits, "\n\n".join(hits)


def test_no_engine_module_feeds_a_childs_stdin_in_text_mode(engine_trees):
    assert not (hits := stdin_hits(engine_trees) + encoding_hits(engine_trees)), "\n".join(hits)  # or decodes unnamed


def _parsed(src: str, name: str = "x.py") -> list[str]:
    return parse_hits({name: ast.parse(src)})


def test_yaml_and_dates_are_parsed_only_in_untrusted(engine_trees):
    assert "lanes.py" in engine_trees and "untrusted.py" in engine_trees
    hits = parse_hits(engine_trees)
    assert not hits, "\n".join(hits)


@pytest.mark.parametrize("src", [
    "import yaml\nyaml.safe_load(t)", "import yaml as y\ny.load(t)", "import yaml\nyaml.compose(t)",
    "import yaml\nyaml.parse(t)", "import yaml\nyaml.scan(t)", "import yaml\nclass L(yaml.SafeLoader): pass",
    "import yaml\ngetattr(yaml, name)", "import yaml\nload = yaml", "import yaml\nyaml.constructor.ConstructorError",
    "from yaml import safe_load", "from yaml import *", "from yaml.constructor import SafeConstructor",
    "import yaml.reader", "def f():\n    import yaml\n    yaml.safe_load(t)",
    "import importlib\nimportlib.import_module('yaml')", "from agentflow import layers\nlayers.yaml.safe_load(t)",
    "from agentflow.layers import yaml", "from datetime import date\ndate.fromisoformat(t)",
    "import datetime as d\nd.datetime.fromisoformat(t)", "from datetime import date\nf = date.fromisoformat",
    "untrusted.parse_yaml(t, 9, merge_limit=False)", "untrusted.parse_yaml(t, 9, value_limits=off)",
    "untrusted.parse_yaml(t, 9, **options)", "from agentflow.untrusted import parse_yaml as p\np(t, 9, **options)",
    "functools.partial(untrusted.parse_yaml, merge_limit=False)", "partial(untrusted.parse_yaml, **options)",
])
def test_the_parse_rule_fires_on(src):
    assert any(hit.startswith("agentflow/x.py:") for hit in _parsed(src))


@pytest.mark.parametrize(("src", "use"), [
    ("yaml.safe_load(t)", "untrusted.parse_yaml"), ("yaml.compose(t)", "untrusted.compose_yaml"),
    ("yaml.parse(t)", "untrusted.yaml_events"), ("d.fromisoformat(t)", "untrusted.iso_date or untrusted.iso_datetime"),
])
def test_the_parse_rule_names_the_replacement(src, use):
    [hit] = _parsed("import yaml\n" + src)
    assert hit.startswith("agentflow/x.py:2: ") and hit.endswith(f": use {use}")


@pytest.mark.parametrize("src", [
    "yaml.YAMLError", "yaml.dump(v)", "yaml.safe_dump(v)", "class D(yaml.SafeDumper): pass", "yaml.MappingNode",
    "yaml.AliasEvent", "from yaml.nodes import MappingNode, Node", "untrusted.parse_yaml(t, 9)",
    "untrusted.parse_yaml(t, 9, merge_limit=True)", "json.loads(t)",
])
def test_the_parse_rule_allows(src):
    assert _parsed("import yaml\n" + src) == []


def test_the_parse_rule_exceptions_are_one_call_each():
    one = "import yaml\nyaml.safe_load(t)"
    for name in ("config.py", "user_seed.py"):
        assert _parsed(one, name) == []
        assert len(_parsed(one + "\nyaml.safe_load(u)", name)) == 1
        assert _parsed("import yaml\nload = yaml.safe_load", name)
    assert len(_parsed("import yaml\nyaml.load(t)", "config.py")) == 1


def test_the_parse_rule_limits_off_by_file():
    for name in ("hitl.py", "backlog_file.py", "detect.py", "ci_tools.py"):
        assert _parsed("untrusted.parse_yaml(t, 9, merge_limit=False, value_limits=False)", name) == []
        assert _parsed("untrusted.parse_yaml(t, 9, merge_limit=off)", name)
    assert _parsed("untrusted.parse_yaml(t, 9, value_limits=False)", "detect_gitlab.py") == []
    assert _parsed("untrusted.parse_yaml(t, 9, merge_limit=False)", "detect_gitlab.py")


def test_the_parse_rule_skips_only_untrusted():
    assert _parsed("import yaml\nyaml.safe_load(t)", "untrusted.py") == []
    assert _parsed("import yaml\nyaml.safe_load(t)", "layers.py")


# --------------------------------------------------------------------------- check B: config keys

Key = tuple[str, ...]


def _is_open(key: Key) -> bool:
    return ".".join(key) in OPEN_MAPS or key[-1] in OPEN_MAPS


def _config_keys(defaults: dict) -> dict[Key, bool]:
    """Every key of the defaults in pre-order, mapped to whether it is walked (a non-empty mapping that is not open)."""
    keys: dict[Key, bool] = {}

    def walk(node: dict, prefix: Key) -> None:
        for name, value in node.items():
            key = prefix + (str(name),)
            walked = isinstance(value, dict) and bool(value) and not _is_open(key)
            keys[key] = walked
            if walked:
                walk(value, key)

    walk(defaults, ())
    return keys


def _section_14(playbook: str) -> str:
    lines, inside = [], False
    for line in playbook.splitlines():
        if line.startswith("## 14."):
            inside = True
        elif line.startswith("## 15."):
            break
        if inside:
            lines.append(line)
    return "\n".join(lines)


_BULLET = re.compile(r"^- `([^`]+)`")


def _bullets(section: str) -> dict[str, str]:
    """Each bullet's first backticked name -> the bullet's whole text (its line and continuation lines)."""
    found: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in section.splitlines():
        m = _BULLET.match(line)
        if m:
            current = found.setdefault(m.group(1), [])
            current.append(line)
        elif not line.strip() or line.startswith("#") or line.startswith("- "):
            current = None
        elif current is not None:
            current.append(line)
    return {name: "\n".join(parts) for name, parts in found.items()}


def _undocumented(keys: dict[Key, bool], section: str) -> list[Key]:
    bullets = _bullets(section)
    documented: dict[Key, bool] = {}
    children: dict[Key, list[Key]] = {}
    for key in keys:
        if len(key) > 1:
            children.setdefault(key[:-1], []).append(key)

    def own(key: Key) -> bool:
        if f"`{'.'.join(key)}`" in section:
            return True
        for n in range(len(key) - 1, 0, -1):
            text = bullets.get(".".join(key[:n]))
            if text is not None:
                return f"`{key[-1]}`" in text
        return False

    def ok(key: Key) -> bool:
        if key not in documented:
            documented[key] = own(key) or (keys[key] and ".".join(key) not in bullets
                                           and all(ok(c) for c in children.get(key, [])))
        return documented[key]

    return [key for key in keys if not ok(key)]


def _b1_message(key: Key) -> str:
    name = ".".join(key)
    return (f"config key `{name}` has no line in docs/agentflow-playbook.md §14 \"Pack reference\". Every config key\n"
            f"ships with one (CLAUDE.md, \"Invariants\"): add `- \\`{name}\\`: <meaning>. <Protected. | The Settings\n"
            "page may change it.>` in §14.")


def _a_save_refuses(pattern: str) -> bool:
    """Whether a save that changes only the key `pattern` names is refused."""
    parts = [part if part != "*" else "name" for part in pattern.split(".")]
    # an agent or a phase that appears is itself a protected change, so it is there before the save
    old = {parts[0]: {parts[1]: {}}} if parts[0] in ("agents", "phases") and len(parts) > 2 else {}
    new = copy.deepcopy(old)
    node = new
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = "changed"
    return bool(config_edit._protected_changes(old, new))


def test_open_maps_are_one_key():
    keys = _config_keys({"gates": {"a": {"run": "x"}}, "agents": {"claude": {"prices": {"m": 1}, "cmd": "c"}},
                         "policy": {"obligations": {"x": {}}, "enforce": "report"}})
    assert list(keys) == [("gates",), ("agents",), ("agents", "claude"), ("agents", "claude", "prices"),
                          ("agents", "claude", "cmd"), ("policy",), ("policy", "obligations"), ("policy", "enforce")]
    assert keys[("gates",)] is False and keys[("agents", "claude")] is True


def test_a_key_with_no_reference_line_fails():
    keys = _config_keys({"queue": {"max_parallel": 2}})
    hits = _undocumented(keys, "- `queue`: the queue.\n")
    assert hits == [("queue", "max_parallel")]
    assert _b1_message(hits[0]) == (
        "config key `queue.max_parallel` has no line in docs/agentflow-playbook.md §14 \"Pack reference\". Every config key\n"
        "ships with one (CLAUDE.md, \"Invariants\"): add `- \\`queue.max_parallel\\`: <meaning>. <Protected. | The Settings\n"
        "page may change it.>` in §14.")


def test_a_key_documented_only_in_its_ancestors_bullet_passes():
    keys = _config_keys({"ci": {"fix_rounds": 1, "poll_s": 2}})
    assert _undocumented(keys, "- `ci`: `fix_rounds` and `poll_s`.\n") == []


def test_a_key_named_in_a_continuation_line_of_its_ancestors_bullet_passes():
    keys = _config_keys({"ci": {"fix_rounds": 1, "poll_s": 2}})
    assert _undocumented(keys, "- `ci`: `fix_rounds` and\n  `poll_s`.\n") == []
    other = "- `ci`: `fix_rounds`.\n- `other`: `poll_s`.\n"
    assert _undocumented(keys, other) == [("ci", "poll_s")]


def test_only_the_nearest_ancestor_with_a_bullet_counts():
    keys = _config_keys({"a": {"b": {"c": 1}}})
    assert _undocumented(keys, "- `a`: `b` and `c`.\n- `a.b`: the b map.\n") == [("a", "b", "c")]


def test_a_map_key_documented_through_its_children_passes():
    keys = _config_keys({"slots": {"base": 1, "size": 2}})
    assert _undocumented(keys, "- `slots.base`: x.\n- `slots.size`: y.\n") == []


def _defaults() -> dict:
    return layers.parse_config(layers.ENGINE_DEFAULTS.read_text(encoding="utf-8"))


def test_every_config_key_has_a_pack_reference_line():
    playbook = (REPO / "docs" / "agentflow-playbook.md").read_text(encoding="utf-8")
    hits = [_b1_message(k) for k in _undocumented(_config_keys(_defaults()), _section_14(playbook))]
    assert not hits, "\n\n".join(hits)


def test_every_config_key_has_a_settings_decision():
    fields = form_field_keys(REPO)
    assert ("ci", "fix_rounds") in fields and ("agents", "claude", "models") in fields
    known = known_keys(REPO)
    hits = [message(key, known[key]) for key in undecided(known, fields)]
    assert not hits, "\n\n".join(hits)


@pytest.mark.parametrize("pack", ["python", "node"])
def test_every_config_key_is_on_the_page(pack):
    path = ENGINE / "tests" / "fixtures" / "packs" / pack / ".agentflow" / "config.yaml"
    data = config_edit.form_fields(path)
    assert data["load_error"] is None
    shown = {tuple(item["key"]) for section in data["sections"] for item in (*section["fields"], *section["rows"])}
    personal = ("github", "azure_devops", "github_enterprise", "gitlab", "gitlab_enterprise", "power", "workspace")
    missing = [".".join(map(str, key)) for key in layers.leaf_keys(load_config(path, user=False).merged)
               if key[0] not in personal and not any(tuple(map(str, key[:n])) in shown for n in range(1, len(key) + 1))]
    assert not missing, f"not on the Settings page: {missing}"


def test_locked_entries_match_protection():
    hits = [f"`{e.key}` says `{e.change}`, but a save {'refuses' if _a_save_refuses(e.key) else 'accepts'} it"
            for e in config_keys.LOCKED
            if e.change != "user" and _a_save_refuses(e.key) != (e.change == "git")]
    assert not hits, "\n".join(hits)


def test_locked_entries_are_specific():
    known = known_keys(REPO)
    named = {*config_edit._PROTECTED_KEYS, *layers.USER_KEYS}  # some of them are in none of the five sources
    hits = []
    for entry in config_keys.LOCKED:
        under = [key for key in known if config_keys.matches(entry.key, key)]
        length = entry.key.count(".") + 1
        if not entry.label.strip() or not entry.why.strip():
            hits.append(f"`{entry.key}` has no label or no reason")
        if not under and entry.key.removesuffix(".*") not in named:
            hits.append(f"`{entry.key}` matches no known key")
        if any(len(key) > length and code_sourced(known[key]) for key in under):
            hits.append(f"`{entry.key}` names a block: give each key below it its own entry")
    assert not hits, "\n".join(hits)
    assert len({e.key for e in config_keys.LOCKED}) == len(config_keys.LOCKED)


def test_no_engine_module_calls_posix_outside_the_seam():
    assert _rule5_hits(_sources(ENGINE)) == []


# -- a patch must target the backend that now holds a POSIX name, not the module that used it

MOVED_POSIX = {
    "fcntl": frozenset({"flock", "LOCK_EX", "LOCK_NB", "LOCK_UN"}),
    "os": frozenset({"kill", "killpg", "getsid", "getpgid", "getpgrp", "getuid", "geteuid"}),
    "signal": frozenset({"SIGHUP"}),
}


def _module_aliases(tree: ast.Module) -> dict[str, str]:
    """Local name -> dotted `agentflow.<module>` for the module imports of one test file."""
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "agentflow" and node.level == 0:
            for a in node.names:
                aliases[a.asname or a.name] = f"agentflow.{a.name}"
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name.startswith("agentflow.") and a.asname:
                    aliases[a.asname] = a.name
    return aliases


def _stale_posix_patches(tree: ast.Module) -> list[tuple[int, str]]:
    """`x.setattr(<module>.<m>, "<attr>", ...)` and `x.setattr("agentflow.<mod>.<m>.<attr>", ...)` aimed at a moved name."""
    aliases = _module_aliases(tree)
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "setattr"):
            continue
        if not node.args:
            continue
        first = node.args[0]
        target: str | None = None
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            parts = first.value.split(".")
            if len(parts) == 4 and parts[0] == "agentflow" and parts[3] in MOVED_POSIX.get(parts[2], ()):
                target = first.value
        elif (len(node.args) >= 2 and isinstance(first, ast.Attribute) and isinstance(first.value, ast.Name)
              and first.value.id in aliases and isinstance(node.args[1], ast.Constant)
              and node.args[1].value in MOVED_POSIX.get(first.attr, ())):
            target = f"{aliases[first.value.id]}.{first.attr}.{node.args[1].value}"
        if target is not None and target.split(".")[1] != "platform_posix":
            found.append((node.lineno, target))
    return found


def test_the_posix_patch_scan_catches_stale_targets():
    src = ("from agentflow import gates, platform_posix\n"
           "def t(monkeypatch, f):\n"
           "    monkeypatch.setattr(gates.fcntl, 'flock', f)\n"
           "    monkeypatch.setattr('agentflow.agents.os.killpg', f)\n"
           "    monkeypatch.setattr(os, 'killpg', f)\n"
           "    monkeypatch.setattr(platform_posix.os, 'getuid', f)\n"
           "    monkeypatch.setattr(gates.os, 'environ', f)\n")
    assert _stale_posix_patches(ast.parse(src)) == [
        (3, "agentflow.gates.fcntl.flock"),
        (4, "agentflow.agents.os.killpg"),
    ]


def test_no_test_patches_a_moved_posix_name():
    found: list[str] = []
    for path in sorted((ENGINE / "tests").glob("*.py")):
        if path.name == Path(__file__).name:
            continue
        for line, target in _stale_posix_patches(ast.parse(path.read_text(encoding="utf-8"))):
            found.append(f"{path.name}:{line}: patches {target}; patch the platform_compat name instead")
    assert not found, "\n".join(found)
