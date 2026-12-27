"""The seam rule (spec C6, issue 155): the engine talks to a code host only through `forge` and `tracker`.

Outside `forge_github.py`, `tracker_github.py`, `vuln.py`, `doctor.py` and `github_auth.py`, no engine module may run `gh`, name its
helpers, spell a `gh` command, or import a host module. The scan is an `ast` walk over `agentflow/*.py` (never the
tests), so a string in a docstring or a comment cannot trip it, and a lookalike (`["issue", "task", "after"]`) does not.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import ssl
import sys
import types
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from agentflow import forge
from agentflow.tests.fake_ado import FakeAdo

ENGINE = Path(__file__).resolve().parent.parent
TESTS = ENGINE / "tests"

ALLOWED = {"forge_github.py", "tracker_github.py", "vuln.py", "doctor.py", "github_auth.py"}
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
    """Node ids the rules skip: `for_repo`'s body in `forge.py`/`tracker.py`."""
    skip: set[int] = set()
    if path.name in ("forge.py", "tracker.py"):
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "for_repo":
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
    assert ALLOWED == {"forge_github.py", "tracker_github.py", "vuln.py", "doctor.py", "github_auth.py"}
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
    assert len(violations(Path("gitops.py"), block)) == 3  # no exception any more: the import, and both helper names
    assert len(violations(Path("views.py"), block)) == 3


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


def test_gitops_reexports_nothing_from_the_forge_modules():
    """`gitops` exports no forge name (spec success criterion 8): no module-level import of a forge module."""
    tree = ast.parse((ENGINE / "gitops.py").read_text(encoding="utf-8"))
    found = [
        f"gitops.py:{node.lineno}: imports {node.module}"
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.module in ("agentflow.forge", "agentflow.forge_github")
    ]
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


# -- the Azure client is imported only where a host needs it (issue-157) -----------------------------------------------

AZURE_CLIENT = {"ado_http", "ado_auth"}
AZURE_CLIENT_IMPORTERS = {
    "doctor.py", "integrations_view.py", "forge_azure.py", "git_auth.py", "tracker_azure.py", "claims_boards.py",
    "intake.py",  # reads a work item; imports the client inside `_work_item` only (issue-160, Task 5)
    "connect_azure.py", "doctor_azure.py",  # Connect's checks and the git row (connect-hosts H3)
}
# git_auth.py arrives with the push slice; claims_boards.py imports the client inside its actors (issue-160, Task 7)
AZURE_CLIENT_REQUIRED = {"doctor.py", "integrations_view.py", "forge_azure.py", "tracker_azure.py", "claims_boards.py"}


def _imports_azure_client(tree: ast.Module, client: set[str] = AZURE_CLIENT) -> bool:
    """Any `import`/`from ... import` of a `client` module (`ado_http` or `ado_auth` unless another set is given), at
    the top level or inside a function."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(a.name.split(".")[-1] in client for a in node.names):
            return True
        if isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[-1] in client:
                return True
            if (node.module or "") in ("agentflow", "") and any(a.name in client for a in node.names):
                return True
    return False


# -- the GitLab client is imported only where a host needs it (issue-279, issue-280) -----------------------------------

GITLAB_CLIENT = {"gitlab_http", "gitlab_auth"}


def test_only_these_modules_import_the_gitlab_client():
    found = {
        path.name
        for path in _engine_modules()
        if path.name not in {"gitlab_http.py", "gitlab_auth.py"}
        and _imports_azure_client(ast.parse(path.read_text(encoding="utf-8")), GITLAB_CLIENT)
    }
    assert found == {"connect_gitlab.py", "doctor_gitlab.py", "forge_gitlab.py", "git_auth.py", "gitlab_repo.py",
                     "gitlab_view.py", "tracker_gitlab.py"}


def test_only_the_two_adapters_import_gitlab_repo():
    found = {path.name for path in _engine_modules() if "gitlab_repo" in _engine_imports(path)}
    assert found <= {"forge_gitlab.py", "tracker_gitlab.py"}, found
    assert "forge_gitlab.py" in found


def test_only_these_modules_import_the_azure_client():
    found = {
        path.name
        for path in _engine_modules()
        if path.name not in {"ado_http.py", "ado_auth.py"} and _imports_azure_client(ast.parse(path.read_text(encoding="utf-8")))
    }
    assert found <= AZURE_CLIENT_IMPORTERS, found - AZURE_CLIENT_IMPORTERS
    assert AZURE_CLIENT_REQUIRED <= found, AZURE_CLIENT_REQUIRED - found


def test_the_azure_import_scan_sees_a_function_level_import():
    assert _imports_azure_client(ast.parse("def f():\n    from agentflow import ado_http"))
    assert _imports_azure_client(ast.parse("import agentflow.ado_auth"))
    assert not _imports_azure_client(ast.parse("from agentflow import forge"))


def test_the_azure_forge_runs_no_gh():
    assert "forge_azure.py" not in ALLOWED
    path = ENGINE / "forge_azure.py"
    assert violations(path, path.read_text(encoding="utf-8")) == []


def _engine_imports(path: Path) -> set[str]:
    """The names of the engine modules `path` imports: absolute or relative, at the top level or inside a function."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if parts[0] == "agentflow":
                    found.add(parts[1] if len(parts) > 1 else parts[0])
        elif isinstance(node, ast.ImportFrom):
            parts = (node.module or "").split(".") if node.module else []
            if parts[:1] == ["agentflow"]:
                parts = parts[1:]
            elif node.level == 0:
                continue
            found.update(parts[:1] or [alias.name for alias in node.names])
    return found


def test_the_shared_token_code_imports_no_host():
    assert _engine_imports(ENGINE / "token_store.py") == {"platform_compat", "safeio"}


def test_the_shared_http_code_imports_no_host():
    assert _engine_imports(ENGINE / "host_http.py") == {"forge"}


def test_only_the_token_modules_name_the_linux_keychain_tool():
    found = {path.name for path in _engine_modules()
             if any(isinstance(n, ast.Constant) and n.value == "secret-tool"
                    for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))))}
    assert found == {"token_store.py", "github_auth.py"}


def _fail(kind: str) -> forge.HostError:
    """The `fail` of a test host. It is called outside any `except`, so nothing can be chained to what it returns."""
    assert sys.exc_info()[1] is None
    error = forge.HostError(kind)
    error.kind = kind
    return error


def _exchange(fake: FakeAdo) -> tuple:
    from agentflow import host_http  # here: the rest of this file runs without it

    request = urllib.request.Request(fake.url + "x", headers={"Authorization": "secret"})
    return host_http.exchange(request, 10, _fail, direct=True)


def test_exchange_refuses_a_redirect_and_chains_nothing():
    with FakeAdo() as fake, FakeAdo() as elsewhere:
        fake.reply("GET", "/x", 302, None, {"Location": elsewhere.url + "stolen"})
        with pytest.raises(forge.HostError) as err:
            _exchange(fake)
        assert err.value.kind == "refused"
        assert err.value.__cause__ is None and err.value.__context__ is None
        assert elsewhere.requests == []


def test_exchange_returns_a_status_it_does_not_judge():
    with FakeAdo() as fake:
        fake.reply("GET", "/x", 302)
        fake.reply("GET", "/x", 500, b"a" * 20)
        first, second = _exchange(fake), _exchange(fake)
    assert first[0] == 302
    assert (second[0], second[2]) == (500, b"a" * 11)  # cap + 1 bytes


UNTRUSTED = ssl.SSLCertVerificationError(1, "certificate verify failed: secret")


@pytest.mark.parametrize("raised, kind", [
    (UNTRUSTED, "tls"),
    (urllib.error.URLError(UNTRUSTED), "tls"),
    (urllib.error.URLError(ssl.SSLError(1, "handshake failure")), "network"),
    (urllib.error.URLError("no route"), "network"),
    (TimeoutError(), "network"),
])
def test_exchange_names_an_untrusted_certificate(monkeypatch, raised, kind):
    from agentflow import host_http

    def fails(request, timeout):
        raise raised

    monkeypatch.setattr(host_http, "_opener", lambda direct: types.SimpleNamespace(open=fails))
    with pytest.raises(forge.HostError) as err:
        host_http.exchange(urllib.request.Request("https://host.invalid/x"), 10, _fail)
    assert err.value.kind == kind
    assert err.value.__cause__ is None and err.value.__context__ is None


def test_the_finding_lane_is_host_neutral():
    path = ENGINE / "finding_issue_lane.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    assert "finding_issue_lane.py" not in ALLOWED and violations(path, path.read_text(encoding="utf-8")) == []
    assert not _imports_azure_client(tree)
    imported = {a.name.split(".")[-1] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[-1])
            imported.update(a.name for a in node.names)
    assert not imported & {"tracker_azure", "tracker_github", "forge_github", "forge_azure"}
