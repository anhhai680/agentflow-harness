"""Which engine modules may run `gh`, import a host client, send text to GitLab or name the Linux keychain tool.
The rules read no file.

`trees` maps a path relative to `agentflow/` (`lanes.py`) to its parsed tree.
"""

from __future__ import annotations

import ast
from collections.abc import Mapping

ALLOWED = {"forge_github.py", "tracker_github.py", "vuln.py", "doctor.py", "github_auth.py"}
HOST_MODULES = {"forge_github", "tracker_github"}
GH_HELPERS = {"gh_json", "_gh", "_gh_out"}
GH_NOUNS = {"pr", "issue", "run", "label"}
GH_VERBS = {"create", "edit", "view", "list", "checks", "comment", "ready", "merge", "rerun"}

# -- the Azure client is imported only where a host needs it (issue-157) -----------------------------------------------

AZURE_CLIENT = {"ado_http", "ado_auth"}
AZURE_CLIENT_IMPORTERS = {
    "doctor.py", "integrations_view.py", "forge_azure.py", "git_auth.py", "tracker_azure.py", "claims_boards.py",
    "intake.py",  # reads a work item; imports the client inside `_work_item` only (issue-160, Task 5)
    "connect_azure.py", "doctor_azure.py",  # Connect's checks and the git row (connect-hosts H3)
}
# git_auth.py arrives with the push slice; claims_boards.py imports the client inside its actors (issue-160, Task 7)
AZURE_CLIENT_REQUIRED = {"doctor.py", "integrations_view.py", "forge_azure.py", "tracker_azure.py", "claims_boards.py"}

# -- the GitLab client is imported only where a host needs it (issue-279, issue-280) -----------------------------------

GITLAB_CLIENT = {"gitlab_http", "gitlab_auth"}
GITLAB_CLIENT_IMPORTERS = {
    "connect_gitlab.py", "doctor_gitlab.py", "forge_gitlab.py", "git_auth.py", "gitlab_repo.py", "gitlab_view.py",
    "tracker_gitlab.py",
}
GITLAB_REPO_IMPORTERS = {"forge_gitlab.py", "tracker_gitlab.py"}
GITLAB_REPO_REQUIRED = {"forge_gitlab.py"}

KEYCHAIN_MODULES = {"token_store.py", "github_auth.py"}

# -- only one module makes safe text, and only the forge and the tracker send it (issue-280) ---------------------------

SAFE_MAKERS = {"gitlab_text.py"}
SENDERS = {"forge_gitlab.py", "tracker_gitlab.py"}


def string_value(node: ast.AST | None) -> str | None:
    """The value of a string constant node, else None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _subtree(node: ast.AST) -> set[int]:
    return {id(n) for n in ast.walk(node)}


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


def _exempt(name: str, tree: ast.AST) -> set[int]:
    """Node ids the rules skip: `for_repo`'s body in `forge.py`/`tracker.py`."""
    skip: set[int] = set()
    if name in ("forge.py", "tracker.py"):
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "for_repo":
                skip |= _subtree(node)
    return skip


def _names(modules: set[str]) -> str:
    """The sorted modules as `a, b and c`, or one module alone."""
    *head, last = sorted(modules)
    return f"{', '.join(head)} and {last}" if head else last


def violations(name: str, tree: ast.AST) -> list[str]:
    """The seam-rule breaks in one module's tree."""
    if name in ALLOWED:
        return []
    skip = _exempt(name, tree)
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        line = getattr(node, "lineno", 0)
        if string_value(node) == "gh":
            found.append((line, 'the constant "gh"'))
        if isinstance(node, ast.Name) and node.id in GH_HELPERS:
            found.append((line, f"names {node.id}"))
        elif isinstance(node, ast.Attribute) and node.attr in GH_HELPERS:
            found.append((line, f"names {node.attr}"))
        elif isinstance(node, ast.alias) and {node.name, node.asname} & GH_HELPERS:
            found.append((line, f"imports {node.name}"))
        if isinstance(node, (ast.List, ast.Tuple)) and node.elts and (head := string_value(node.elts[0])) is not None:
            verb = string_value(node.elts[1]) if len(node.elts) > 1 else None
            if head == "api" or (head in GH_NOUNS and verb in GH_VERBS):
                found.append((line, f"spells a gh command ({head!r}...)"))
        if _imports_host(node):
            found.append((line, "imports a host module"))
    return [
        f"agentflow/{name}:{line}: {what}. Only {_names(ALLOWED)} may run `gh` (CLAUDE.md, \"Seam rules\"): call it "
        "through forge.for_repo or tracker.for_repo."
        for line, what in found
    ]


def client_imports(tree: ast.AST, client: set[str]) -> list[int]:
    """The lines that import a `client` module, at the top level or inside a function."""
    found: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            hit = any(a.name.split(".")[-1] in client for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            hit = module.split(".")[-1] in client or (
                module in ("agentflow", "") and any(a.name in client for a in node.names))
        else:
            continue
        if hit:
            found.append(node.lineno)
    return sorted(found)


def engine_imports(tree: ast.AST) -> dict[str, list[int]]:
    """Each engine module `tree` imports, absolute or relative, at the top level or inside a function, with the lines."""
    found: dict[str, list[int]] = {}
    for node in ast.walk(tree):
        modules: set[str] = set()
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if parts[0] == "agentflow":
                    modules.add(parts[1] if len(parts) > 1 else parts[0])
        elif isinstance(node, ast.ImportFrom):
            parts = (node.module or "").split(".") if node.module else []
            if parts[:1] == ["agentflow"]:
                parts = parts[1:]
            elif node.level == 0:
                continue
            modules.update(parts[:1] or [alias.name for alias in node.names])
        for module in modules:
            found.setdefault(module, []).append(node.lineno)
    return {module: sorted(lines) for module, lines in found.items()}


def _name(node: ast.expr) -> str:
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""


def _imports_from(tree: ast.AST, module: str, names: set[str]) -> list[int]:
    return [
        node.lineno for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[-1] == module
        and any(alias.name in names for alias in node.names)
    ]


def makes_safe(tree: ast.AST) -> list[int]:
    """The lines that call or subclass `Safe`, or import the name, under which the source could do either unseen."""
    found = set(_imports_from(tree, "gitlab_text", {"Safe", "*"}))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _name(node.func) == "Safe":
            found.add(node.lineno)
        if isinstance(node, ast.ClassDef) and any(_name(base) == "Safe" for base in node.bases):
            found.add(node.lineno)
    return sorted(found)


def uses_send(tree: ast.AST) -> list[int]:
    """The lines that import `send` from the client, or read `send` from a name the client is bound to."""
    bound = {"gitlab_http"}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            bound.update(a.asname for a in node.names if a.asname and a.name.split(".")[-1] == "gitlab_http")
    found = set(_imports_from(tree, "gitlab_http", {"send", "*"}))
    found.update(
        node.lineno for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and node.attr == "send" and _name(node.value) in bound
    )
    return sorted(found)


def _list_hits(found: Mapping[str, list[int]], allowed: set[str], required: set[str], listed: str, does: str,
               rule: str, fix: str) -> list[str]:
    """`found` maps each module to the lines that do what `does` says. Every such line in a module off `allowed` is a
    hit, and so is every `required` module without one; `listed` is the name of the required set."""
    hits = [
        f"agentflow/{name}:{line}: {does}. Only {_names(allowed)} may ({rule}): {fix}."
        for name in sorted(found) if name not in allowed
        for line in found[name]
    ]
    hits += [
        f"agentflow/{name}: is on {listed}, but it no longer {does}. Take it off the list in "
        "agentflow/tests/host_seam_scan.py."
        for name in sorted(required) if not found.get(name)
    ]
    return hits


_SEAM_RULE = 'CLAUDE.md, "Seam rules"'
_SEAM_FIX = "call it through forge.for_repo or tracker.for_repo"


def _client_lines(trees: Mapping[str, ast.AST], client: set[str]) -> dict[str, list[int]]:
    """The lines that import `client`, per module that has one; the client's own modules are skipped."""
    own = {f"{module}.py" for module in client}
    return {name: lines for name, tree in trees.items() if name not in own and (lines := client_imports(tree, client))}


def gitlab_client_hits(trees: Mapping[str, ast.AST]) -> list[str]:
    return _list_hits(_client_lines(trees, GITLAB_CLIENT), GITLAB_CLIENT_IMPORTERS, GITLAB_CLIENT_IMPORTERS,
                      "GITLAB_CLIENT_IMPORTERS", "imports the GitLab client (gitlab_http or gitlab_auth)",
                      _SEAM_RULE, _SEAM_FIX)


def gitlab_repo_hits(trees: Mapping[str, ast.AST]) -> list[str]:
    found = {name: lines for name, tree in trees.items() if (lines := engine_imports(tree).get("gitlab_repo"))}
    return _list_hits(found, GITLAB_REPO_IMPORTERS, GITLAB_REPO_REQUIRED, "GITLAB_REPO_REQUIRED",
                      "imports gitlab_repo", _SEAM_RULE, _SEAM_FIX)


def azure_client_hits(trees: Mapping[str, ast.AST]) -> list[str]:
    return _list_hits(_client_lines(trees, AZURE_CLIENT), AZURE_CLIENT_IMPORTERS, AZURE_CLIENT_REQUIRED,
                      "AZURE_CLIENT_REQUIRED", "imports the Azure client (ado_http or ado_auth)", _SEAM_RULE, _SEAM_FIX)


def safe_text_hits(trees: Mapping[str, ast.AST]) -> list[str]:
    found = {name: lines for name, tree in trees.items() if (lines := makes_safe(tree))}
    return _list_hits(found, SAFE_MAKERS, SAFE_MAKERS, "SAFE_MAKERS", "makes a Safe text", _SEAM_RULE,
                      "make the text with gitlab_text.safe, title, label or labels")


def send_hits(trees: Mapping[str, ast.AST]) -> list[str]:
    found = {name: lines for name, tree in trees.items() if (lines := uses_send(tree))}
    return _list_hits(found, SENDERS, SENDERS, "SENDERS", "uses gitlab_http.send", _SEAM_RULE, _SEAM_FIX)


def keychain_hits(trees: Mapping[str, ast.AST]) -> list[str]:
    found = {
        name: lines for name, tree in trees.items()
        if (lines := sorted(n.lineno for n in ast.walk(tree) if string_value(n) == "secret-tool"))
    }
    return _list_hits(found, KEYCHAIN_MODULES, KEYCHAIN_MODULES, "KEYCHAIN_MODULES", 'names "secret-tool"',
                      "ARCHITECTURES.md §5, token_store.py", "read or save the token through token_store")
