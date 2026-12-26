"""`gitlab_text`: the text that may be sent to GitLab (issue-280, C1 and Design §2)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from agentflow import gitlab_text
from agentflow.gitlab_text import Safe, label, labels

ENGINE = Path(__file__).resolve().parent.parent
SENDERS = {"forge_gitlab.py", "tracker_gitlab.py"}


@pytest.mark.parametrize("text, wanted", [
    ("/merge", "\\/merge"), ("  \t/merge", "  \t\\/merge"), ("a\r\n/merge", "a\r\n\\/merge"), ("a\r/merge", "a\r\\/merge"),
    ("a\u2028/merge", "a\u2028\\/merge"), ("\u200b\ufeff/merge", "\u200b\ufeff\\/merge"),
    ("```\n/merge\n```", "```\n\\/merge\n```"), ("/usr/bin", "\\/usr/bin"),
    ("/\x00merge", "\\/merge"), ("\x0b/merge", "\\/merge"),  # controls go first, then the lines are looked at
    ("a /merge", "a /merge"), ("/ merge", "/ merge"), ("//merge", "//merge"), ("/1", "/1"), ("", ""),
])
def test_safe(text, wanted):
    assert gitlab_text.safe(text) == wanted
    assert gitlab_text.safe(gitlab_text.safe(text)) == wanted and type(gitlab_text.safe(text)) is gitlab_text.Safe


@pytest.mark.parametrize("text, draft, wanted", [
    ("Add x", True, "Draft: Add x"), ("Add x", False, "Add x"), ("draft: [Draft] (DRAFT)  Add x", True, "Draft: Add x"),
    ("Draft: Add x", False, "Add x"), ("Add\r\n/merge\u2028y", False, "Add /merge y"), ("/merge", True, "Draft: \\/merge"),
    ("Draft: /merge", False, "\\/merge"), ("a\x00b\x85c", False, "ab c"), ("Draft:", False, ""),
])
def test_title(text, draft, wanted):
    made = gitlab_text.title(text, draft=draft)
    assert made == wanted and type(made) is gitlab_text.Safe


def test_a_title_is_cut_with_its_prefix():
    assert gitlab_text.title("x" * 300, draft=True) == "Draft: " + "x" * 248
    assert gitlab_text.title("x" * 300, draft=False) == "x" * 255


@pytest.mark.parametrize("text, wanted", [
    ("Draft: Add x", "Add x"), (" \t[draft](Draft) DRAFT: Add x ", "Add x "), ("Add Draft: x", "Add Draft: x"),
    ("  Add x", "  Add x"), ("Draft Add x", "Draft Add x"), ("(draft)", ""),
])
def test_strip_draft(text, wanted):
    made = gitlab_text.strip_draft(text)
    assert made == wanted and type(made) is str


@pytest.mark.parametrize("sep", ["\n", "\r", "\r\n", "\u2028", "\u2029"])
def test_every_separator_starts_a_line(sep):
    assert gitlab_text.safe(f"a{sep}/merge") == f"a{sep}\\/merge"


def test_nothing_raises():
    for text in ("\ud800", "\udfff/merge", "\x00", "/a\n" * 350_000):
        gitlab_text.safe(text)
        gitlab_text.title(text, draft=True)
        gitlab_text.strip_draft(text)


def test_a_slice_or_join_is_a_plain_str():
    text = gitlab_text.safe("ab")
    for made in (text[:1], text[:], "".join([text]), text + "", "" + text, f"{text}"):
        assert type(made) is str


@pytest.mark.parametrize("name", ["bug", "/close", "status::in progress", "Đang làm", "agentflow:in-progress"])
def test_a_label_is_sent_as_it_is(name):
    assert label(name) == name and type(label(name)) is Safe


@pytest.mark.parametrize("name", [
    "", "a,SECRET", "a\nSECRET", "a\rSECRET", "a\x00SECRET", "a\x7fSECRET", "a\u2028SECRET", "a\u2029SECRET", None, 7,
])
def test_a_label_gitlab_would_split_is_refused(name):
    for call in (lambda: label(name), lambda: labels(["ok", name])):
        with pytest.raises(ValueError) as err:
            call()
        assert "SECRET" not in str(err.value)


def test_labels_are_joined():
    assert labels(["/a", "b c"]) == "/a,b c" and type(labels(["/a"])) is Safe


def test_no_labels_are_refused():
    with pytest.raises(ValueError):
        labels([])


# -- only this module makes safe text, and only the forge and the tracker send it -------------------------------------


def _name(node: ast.expr) -> str:
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""


def _imports_from(tree: ast.AST, module: str, names: set[str]) -> bool:
    return any(
        isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[-1] == module
        and any(alias.name in names for alias in node.names)
        for node in ast.walk(tree)
    )


def _makes_safe(tree: ast.AST) -> bool:
    """True when the source calls or subclasses `Safe`, or imports the name, under which it could do either unseen."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _name(node.func) == "Safe":
            return True
        if isinstance(node, ast.ClassDef) and any(_name(base) == "Safe" for base in node.bases):
            return True
    return _imports_from(tree, "gitlab_text", {"Safe", "*"})


def _uses_send(tree: ast.AST) -> bool:
    """True when the source imports `send` from the client, or reads `send` from a name the client is bound to."""
    bound = {"gitlab_http"}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            bound.update(a.asname for a in node.names if a.asname and a.name.split(".")[-1] == "gitlab_http")
    return _imports_from(tree, "gitlab_http", {"send", "*"}) or any(
        isinstance(node, ast.Attribute) and node.attr == "send" and _name(node.value) in bound for node in ast.walk(tree)
    )


def _engine_trees() -> dict[str, ast.AST]:
    return {
        path.relative_to(ENGINE).as_posix(): ast.parse(path.read_text(encoding="utf-8"))
        for path in ENGINE.rglob("*.py")
        if path.relative_to(ENGINE).parts[0] != "tests"
    }


def test_only_the_text_module_creates_safe_text():
    trees = _engine_trees()
    assert {name for name, tree in trees.items() if _makes_safe(tree)} == {"gitlab_text.py"}
    assert {name for name, tree in trees.items() if _uses_send(tree)} == SENDERS


@pytest.mark.parametrize("source", [
    "from agentflow.gitlab_text import Safe", "from .gitlab_text import Safe as S", "gitlab_text.Safe('x')",
    "class Loose(gitlab_text.Safe): pass",
])
def test_the_scan_sees_safe_text_being_made(source):
    assert _makes_safe(ast.parse(source))


@pytest.mark.parametrize("source", [
    "from agentflow.gitlab_http import send", "def f():\n    gitlab_http.send(c, t, 'PUT', p, b)",
    "from agentflow import gitlab_http as client\nclient.send(c, t, 'PUT', p, b)",
    "import agentflow.gitlab_http\nagentflow.gitlab_http.send(c, t, 'PUT', p, b)",
])
def test_the_scan_sees_a_use_of_send(source):
    assert _uses_send(ast.parse(source))
