"""The seam rule (spec C6, issue 155): the engine talks to a code host only through `forge` and `tracker`.

Outside `forge_github.py`, `tracker_github.py`, `vuln.py`, `doctor.py` and `github_auth.py`, no engine module may run `gh`, name its
helpers, spell a `gh` command, or import a host module. The rules are in `host_seam_scan.py`, and they walk the `ast`,
so a string in a docstring or a comment cannot trip them, and a lookalike (`["issue", "task", "after"]`) does not.

This file holds the rules' controls. The scans of the real engine are in `test_invariants.py`, so that the `portability`
gate runs them.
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
from host_seam_scan import (
    ALLOWED,
    AZURE_CLIENT,
    AZURE_CLIENT_IMPORTERS,
    AZURE_CLIENT_REQUIRED,
    GITLAB_CLIENT_IMPORTERS,
    GITLAB_REPO_IMPORTERS,
    GITLAB_REPO_REQUIRED,
    KEYCHAIN_MODULES,
    azure_client_hits,
    client_imports,
    engine_imports,
    gitlab_client_hits,
    gitlab_repo_hits,
    keychain_hits,
    string_value,
    violations,
)

from agentflow import forge
from agentflow.tests.fake_ado import FakeAdo

ENGINE = Path(__file__).resolve().parent.parent
TESTS = ENGINE / "tests"


def _violations(name: str, source: str) -> list[str]:
    return violations(name, ast.parse(source))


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
    assert len(_violations("views.py", source)) == 1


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
    assert _violations("views.py", source) == []


def test_allowed_modules_are_skipped():
    assert _violations("forge_github.py", 'x = "gh"') == []
    assert _violations("vuln.py", 'argv = ["api", p]') == []


def test_the_listed_exceptions_hold_only_where_listed():
    inside = "def for_repo(repo):\n    from agentflow import forge_github\n    return forge_github.FORGE"
    assert _violations("forge.py", inside) == []
    assert _violations("tracker.py", inside.replace("forge", "tracker")) == []
    assert len(_violations("forge.py", "from agentflow import forge_github")) == 1
    assert len(_violations("views.py", inside)) == 1
    block = "from agentflow.forge_github import (\n    _gh as _gh,\n    gh_json as gh_json,\n)"
    assert len(_violations("gitops.py", block)) == 3  # no exception any more: the import, and both helper names
    assert len(_violations("views.py", block)) == 3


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
        dotted = string_value(node.args[0])
        second = string_value(node.args[1]) if len(node.args) >= 2 else None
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


# -- the client, adapter and keychain lists (issue-157, issue-279, issue-280) ------------------------------------------

LIST_RULES = [
    (gitlab_client_hits, "from agentflow import gitlab_http", GITLAB_CLIENT_IMPORTERS, GITLAB_CLIENT_IMPORTERS),
    (gitlab_repo_hits, "from agentflow.gitlab_repo import x", GITLAB_REPO_IMPORTERS, GITLAB_REPO_REQUIRED),
    (azure_client_hits, "def f(): from agentflow import ado_http", AZURE_CLIENT_IMPORTERS, AZURE_CLIENT_REQUIRED),
    (keychain_hits, 'TOOL = "secret-tool"', KEYCHAIN_MODULES, KEYCHAIN_MODULES),
]


def _trees(source: str, names: set[str]) -> dict[str, ast.AST]:
    return {name: ast.parse(source) for name in names}


@pytest.mark.parametrize("hits, source, allowed, required", LIST_RULES)
def test_a_module_off_the_list_is_a_hit(hits, source, allowed, required):
    assert hits(_trees(source, allowed)) == []
    found = hits(_trees(source, allowed) | {"new_lane.py": ast.parse(f"{source}\n{source}")})
    assert [h.split(": ")[0] for h in found] == ["agentflow/new_lane.py:1", "agentflow/new_lane.py:2"]
    assert all("through forge.for_repo or tracker.for_repo" in h or "through token_store" in h for h in found)


@pytest.mark.parametrize("hits, source, allowed, required", LIST_RULES)
def test_a_required_module_that_no_longer_matches_is_a_hit(hits, source, allowed, required):
    gone = sorted(required)[0]
    for trees in (_trees(source, allowed - {gone}), _trees(source, allowed) | {gone: ast.parse("")}):
        [hit] = hits(trees)
        assert hit.startswith(f"agentflow/{gone}: ") and "Take it off" in hit


@pytest.mark.parametrize("hits, source, allowed, required", LIST_RULES)
def test_a_list_rule_ignores_lookalikes(hits, source, allowed, required):
    lookalike = 'from agentflow import forge, gitlab_text\nx = "secret-tools"\ny = "gitlab_repo ado_http gitlab_http"'
    assert hits(_trees(source, required) | {"new_lane.py": ast.parse(lookalike)}) == []


def test_a_client_may_import_itself():
    gitlab = _trees("from agentflow import gitlab_auth", GITLAB_CLIENT_IMPORTERS | {"gitlab_http.py"})
    assert gitlab_client_hits(gitlab) == []
    azure = _trees("from agentflow import ado_auth", AZURE_CLIENT_IMPORTERS | {"ado_http.py"})
    assert azure_client_hits(azure) == []


def test_a_gh_hit_names_the_file_the_rule_and_the_fix():
    first, second = violations("new_lane.py", ast.parse('x = "gh"\ny = "gh"'))
    assert first == ('agentflow/new_lane.py:1: the constant "gh". Only doctor.py, forge_github.py, github_auth.py, '
                     'tracker_github.py and vuln.py may run `gh` (CLAUDE.md, "Seam rules"): call it through '
                     "forge.for_repo or tracker.for_repo.")
    assert second.startswith("agentflow/new_lane.py:2: ")


def test_the_azure_import_scan_sees_a_function_level_import():
    assert client_imports(ast.parse("def f():\n    from agentflow import ado_http"), AZURE_CLIENT)
    assert client_imports(ast.parse("import agentflow.ado_auth"), AZURE_CLIENT)
    assert not client_imports(ast.parse("from agentflow import forge"), AZURE_CLIENT)


def _parse(name: str) -> ast.Module:
    return ast.parse((ENGINE / name).read_text(encoding="utf-8"))


def test_the_azure_forge_runs_no_gh():
    assert "forge_azure.py" not in ALLOWED
    assert violations("forge_azure.py", _parse("forge_azure.py")) == []


def test_the_shared_token_code_imports_no_host():
    assert set(engine_imports(_parse("token_store.py"))) == {"platform_compat", "safeio"}


def test_the_shared_http_code_imports_no_host():
    assert set(engine_imports(_parse("host_http.py"))) == {"forge"}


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
    tree = _parse("finding_issue_lane.py")
    assert "finding_issue_lane.py" not in ALLOWED and violations("finding_issue_lane.py", tree) == []
    assert not client_imports(tree, AZURE_CLIENT)
    imported = {a.name.split(".")[-1] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[-1])
            imported.update(a.name for a in node.names)
    assert not imported & {"tracker_azure", "tracker_github", "forge_github", "forge_azure"}
