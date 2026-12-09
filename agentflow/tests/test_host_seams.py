"""The seam rule (spec C6, issue 155): the engine talks to a code host only through `forge` and `tracker`.

Outside `forge_github.py`, `tracker_github.py`, `vuln.py` and `doctor.py`, no engine module may run `gh`, name its
helpers, spell a `gh` command, or import a host module. The scan is an `ast` walk over `agentflow/*.py` (never the
tests), so a string in a docstring or a comment cannot trip it, and a lookalike (`["issue", "task", "after"]`) does not.
"""

from __future__ import annotations

import ast
import importlib
import inspect
from pathlib import Path

import pytest

ENGINE = Path(__file__).resolve().parent.parent
TESTS = ENGINE / "tests"

ALLOWED = {"forge_github.py", "tracker_github.py", "vuln.py", "doctor.py"}
HOST_MODULES = {"forge_github", "tracker_github"}
GH_HELPERS = {"gh_json", "_gh", "_gh_out"}
GH_NOUNS = {"pr", "issue", "run", "label"}
GH_VERBS = {"create", "edit", "view", "list", "checks", "comment", "ready", "merge", "rerun"}


def _subtree(node: ast.AST) -> set[int]:
    return {id(n) for n in ast.walk(node)}


def _text(node: ast.AST | None) -> str | None:
    """The value of a string constant node, else None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _imports_host(node: ast.AST) -> bool:
    """An `import`/`from ... import` of `forge_github` or `tracker_github`, absolute or relative."""
    if isinstance(node, ast.Import):
        return any(a.name.split(".")[-1] in HOST_MODULES and a.name.startswith("agentflow.") for a in node.names)
    if isinstance(node, ast.ImportFrom):
        module = node.module or ""
        if module.split(".")[-1] in HOST_MODULES:
            return True
        if module in ("agentflow", "") and (node.level > 0 or module == "agentflow"):
            return any(a.name in HOST_MODULES for a in node.names)
    return False


def _exempt(path: Path, tree: ast.Module) -> set[int]:
    """Node ids the rules skip: `for_repo`'s body in `forge.py`/`tracker.py`, and `gitops.py`'s re-export block."""
    skip: set[int] = set()
    if path.name in ("forge.py", "tracker.py"):
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "for_repo":
                skip |= _subtree(node)
    if path.name == "gitops.py":
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("forge_github"):
                skip |= _subtree(node)
    return skip


def violations(path: Path, source: str) -> list[str]:
    """The seam-rule breaks in one module's source, each as `name:line: what`."""
    if path.name in ALLOWED:
        return []
    tree = ast.parse(source)
    skip = _exempt(path, tree)
    found: list[str] = []
    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        where = f"{path.name}:{getattr(node, 'lineno', 0)}"
        if _text(node) == "gh":
            found.append(f'{where}: the constant "gh"')
        if isinstance(node, ast.Name) and node.id in GH_HELPERS:
            found.append(f"{where}: names {node.id}")
        elif isinstance(node, ast.Attribute) and node.attr in GH_HELPERS:
            found.append(f"{where}: names {node.attr}")
        elif isinstance(node, ast.alias) and {node.name, node.asname} & GH_HELPERS:
            found.append(f"{where}: imports {node.name}")
        if isinstance(node, (ast.List, ast.Tuple)) and node.elts and (head := _text(node.elts[0])) is not None:
            verb = _text(node.elts[1]) if len(node.elts) > 1 else None
            if head == "api" or (head in GH_NOUNS and verb in GH_VERBS):
                found.append(f"{where}: spells a gh command ({head!r}...)")
        if _imports_host(node):
            found.append(f"{where}: imports a host module")
    return found


def _engine_modules() -> list[Path]:
    return sorted(p for p in ENGINE.glob("*.py") if p.name != "__init__.py")


def test_no_engine_module_runs_gh_outside_the_host_modules():
    found: list[str] = []
    for path in _engine_modules():
        if path.name in ALLOWED:
            continue
        found += violations(path, path.read_text(encoding="utf-8"))
    assert found == []


def test_allowed_modules_are_exactly_these():
    assert ALLOWED == {"forge_github.py", "tracker_github.py", "vuln.py", "doctor.py"}
    for name in ALLOWED:
        assert (ENGINE / name).is_file(), name


@pytest.mark.parametrize(
    "source",
    [
        'x = "gh"',
        "from agentflow.gitops import gh_json",
        'argv = ["pr", "view", url]',
        'argv = ("api", path)',
        "import agentflow.forge_github",
        "def f():\n    from agentflow import tracker_github",
    ],
)
def test_each_rule_fires(source):
    assert len(violations(Path("views.py"), source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        'argv = ["issue", "task", "after"]',
        "try:\n    pass\nexcept GhError:\n    pass",
        "try:\n    pass\nexcept HostError:\n    pass",
        'argv = ["run", "--x"]',
        'doc = "ghost"',
        "from agentflow import forge",
    ],
)
def test_rules_do_not_fire_on_lookalikes(source):
    assert violations(Path("views.py"), source) == []


def test_allowed_modules_are_skipped():
    assert violations(Path("forge_github.py"), 'x = "gh"') == []
    assert violations(Path("vuln.py"), 'argv = ["api", p]') == []


def test_the_listed_exceptions_hold_only_where_listed():
    inside = "def for_repo(repo):\n    from agentflow import forge_github\n    return forge_github.FORGE"
    assert violations(Path("forge.py"), inside) == []
    assert violations(Path("tracker.py"), inside.replace("forge", "tracker")) == []
    assert len(violations(Path("forge.py"), "from agentflow import forge_github")) == 1
    assert len(violations(Path("views.py"), inside)) == 1
    block = "from agentflow.forge_github import (\n    _gh as _gh,\n    gh_json as gh_json,\n)"
    assert violations(Path("gitops.py"), block) == []
    assert len(violations(Path("views.py"), block)) == 3  # the import, and both helper names


# -- review focus 1: a patch must target the module that now holds the name -------------------------------------------

MOVED = {
    "pr_checks",
    "pr_merge_state",
    "pr_merge",
    "pr_head",
    "job_log",
    "check_runs_at",
    "mark_pr_ready",
    "merge_args",
    "JOB_LINK",
    "PR_URL",
    "gh_json",
    "_gh",
    "_gh_out",
    "_api_link",
    "create_argv",
    "ISSUE_FIELDS",
    "ISSUE_LIST_FIELDS",
    "LINK_MUTATION",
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


def _target_module(node: ast.AST, aliases: dict[str, str]) -> str | None:
    if isinstance(node, ast.Name):
        return aliases.get(node.id)
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "agentflow":
        return f"agentflow.{node.attr}"
    return None


def _patches(tree: ast.Module) -> list[tuple[int, str, str]]:
    """Each `x.setattr(module, "attr", ...)` and `x.setattr("agentflow.mod.attr", ...)` as (line, module, attr)."""
    aliases = _module_aliases(tree)
    found: list[tuple[int, str, str]] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "setattr"):
            continue
        if not node.args:
            continue
        dotted = _text(node.args[0])
        second = _text(node.args[1]) if len(node.args) >= 2 else None
        if dotted is not None and dotted.startswith("agentflow.") and dotted.count(".") >= 2:
            module, _, attr = dotted.rpartition(".")
            found.append((node.lineno, module, attr))
        elif second is not None and (module := _target_module(node.args[0], aliases)):
            found.append((node.lineno, module, second))
    return found


def _patch_problem(module: str, attr: str) -> str | None:
    try:
        mod = importlib.import_module(module)
    except ImportError:
        return f"{module} cannot be imported"
    if not hasattr(mod, attr):
        return f"{module} has no {attr} (a patch with raising=False sets a name nothing reads)"
    value = getattr(mod, attr)
    if inspect.isfunction(value) and value.__module__ != module:
        return f"{attr} lives in {value.__module__}, so patching {module}.{attr} changes only a re-export"
    return None


def test_no_test_patches_a_moved_name_where_it_no_longer_lives():
    found: list[str] = []
    for path in sorted(TESTS.glob("*.py")):
        if path.name == Path(__file__).name:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for line, module, attr in _patches(tree):
            if attr in MOVED and (problem := _patch_problem(module, attr)):
                found.append(f"{path.name}:{line}: {problem}")
    assert found == []


def test_the_patch_scan_sees_both_spellings_and_catches_a_stale_target():
    source = (
        "from agentflow import ci_lane, gitops as g\n"
        "def t(monkeypatch):\n"
        '    monkeypatch.setattr(ci_lane, "pr_merge", f, raising=False)\n'
        '    monkeypatch.setattr("agentflow.ci_lane.pr_head", f)\n'
        '    monkeypatch.setattr(g, "other", f)\n'
    )
    patches = _patches(ast.parse(source))
    assert [(m, a) for _, m, a in patches] == [
        ("agentflow.ci_lane", "pr_merge"),
        ("agentflow.ci_lane", "pr_head"),
        ("agentflow.gitops", "other"),
    ]
    assert _patch_problem("agentflow.ci_lane", "pr_merge_that_does_not_exist")
    assert _patch_problem("agentflow.forge_github", "pr_head") is None


# -- D8: nothing uses gitops' re-exports ------------------------------------------------------------------------------


def _reexported() -> set[str]:
    """The names `gitops.py` imports from the forge modules only to re-export them."""
    tree = ast.parse((ENGINE / "gitops.py").read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module in ("agentflow.forge", "agentflow.forge_github"):
            names |= {a.asname or a.name for a in node.names if a.asname == a.name}
    return names


def _gitops_uses(path: Path, names: set[str]) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    aliases = {"gitops"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "agentflow":
            aliases |= {a.asname or a.name for a in node.names if a.name == "gitops"}
        elif isinstance(node, ast.Import):
            aliases |= {a.asname for a in node.names if a.name == "agentflow.gitops" and a.asname}
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "agentflow.gitops":
            found += [f"{path.name}:{node.lineno}: imports {a.name}" for a in node.names if a.name in names]
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in aliases and node.attr in names:
            found.append(f"{path.name}:{node.lineno}: reads gitops.{node.attr}")
    return found


def test_the_reexport_block_is_what_the_scan_expects():
    names = _reexported()
    assert {"GhError", "_gh", "gh_json", "pr_checks", "pr_merge", "MergeState"} <= names


def test_gitops_reexports_are_the_moved_objects():
    """The one place that reads the block: code outside this repository still gets the same objects (D8)."""
    from agentflow import forge, forge_github, gitops

    for name in _reexported():
        moved = getattr(forge_github, name, None) or getattr(forge, name)
        assert getattr(gitops, name) is moved, name
    assert issubclass(forge_github.GhError, forge.HostError)


def test_nothing_uses_gitops_reexports():
    names = _reexported()
    found: list[str] = []
    for path in [*_engine_modules(), *sorted(TESTS.glob("*.py"))]:
        if path.name == "gitops.py" and path.parent == ENGINE:
            continue
        found += _gitops_uses(path, names)
    assert found == []


def test_for_repo_with_github_off_imports_nothing():
    """A refused `for_repo` raises before it imports a host module (D-switches): GitHub off loads no GitHub code."""
    import subprocess
    import sys

    code = (
        f"import sys; sys.path.insert(0, {str(ENGINE.parent)!r})\n"
        "from types import SimpleNamespace\n"
        "from agentflow import forge, integrations, tracker\n"
        "cfg = SimpleNamespace(switches=integrations.Switches(False, True), hosts=integrations.GITHUB_ONLY)\n"
        "for module in (forge, tracker):\n"
        "    try:\n"
        "        module.for_repo('.', cfg)\n"
        "    except integrations.HostOff:\n"
        "        pass\n"
        "    else:\n"
        "        raise SystemExit('no HostOff')\n"
        "print('agentflow.forge_github' in sys.modules or 'agentflow.tracker_github' in sys.modules)\n"
    )
    proc = subprocess.run([sys.executable, "-I", "-c", code], cwd=ENGINE.parent, capture_output=True, text=True,
                          timeout=120)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "False"


@pytest.mark.parametrize("name", ["forge.py", "tracker.py"])
def test_for_repo_stays_pure(name):
    """The pure modules import no host and no `integrations` at module level (it imports `forge`: a cycle)."""
    tree = ast.parse((ENGINE / name).read_text(encoding="utf-8"))
    top = []
    for node in tree.body:
        if isinstance(node, ast.If):  # `if TYPE_CHECKING:` blocks are not runtime imports
            continue
        if isinstance(node, ast.Import):
            top += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            top.append(node.module or "")
    assert not [m for m in top if m in ("agentflow.forge_github", "agentflow.tracker_github", "subprocess", "os",
                                        "socket")]
    assert "agentflow.integrations" not in top
