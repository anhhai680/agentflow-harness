"""Read a Razor file (`.cshtml` view or page, `.razor` Blazor component) into `Facts`, line by line, with anchored patterns.

The file is untrusted repository text, so this module only reads it: it runs no code, opens nothing and follows no
`@using`. It never reads markup, text or an expression: a line is read only when it is, as a whole, one directive
(`@page`, `@model`, `@inject`, `@using`, `@namespace`) written as the plain form, or, in a `.cshtml`, when it holds an
`asp-action` or `asp-page` tag helper attribute with a literal value. Each pattern is compiled once and has no nested
quantifier, a line longer than `LINE_MAX` is skipped (`lines_skipped: <n>`), and every list is cut at its `graph_model`
cap with a counted note, so the facts are always accepted by `graph_model.check_facts`. A file that is not UTF-8 is exactly
`empty("razor", "UnicodeDecodeError")`.

What is read:
- `@page` in a `.cshtml` under a `Pages` directory is an `http` route, method `ANY`, for each path `page_paths` gives; in
  a `.razor` it is a `screen` route, only for a literal template that starts with `/`. A `.cshtml` `@page` outside
  `Pages`, or in a file whose name starts with `_`, adds `routes_skipped`.
- `@model T` (a plain or dotted name, never a generic) is a `type` ref; `@inject T Name` is a `field` bind owned by the
  component (a `.razor` file's stem, else "") and a `type` ref.
- `@using A.B` is `Import("A.B", "*")`, `@using X = A.B.C` is `Import("A.B", "C", "X")` and `@namespace A.B` is the package.
- `asp-action="A"` is a `call` ref to `<C>Controller.<A>`, with `C` from the line's `asp-controller` or from the
  `Views/<C>/` folder of the path; `asp-page="/X/Y"` is a `client` call. Any other value is not read.
- A `.razor` file defines a `class` named by its stem when that is an identifier; a `.cshtml` file defines nothing.
"""

from __future__ import annotations

import re

from agentflow.graph_http import PATHS_PER_DECL, call_template, code_template, signature
from agentflow.graph_model import (
    MAX_BINDS,
    MAX_CALLS,
    MAX_IMPORTS,
    MAX_REFS,
    Bind,
    Call,
    Def,
    Facts,
    Import,
    Ref,
    Route,
    empty,
    ident,
    module,
)

LINE_MAX = 2000  # longer lines are not read
PAGES_PER_FILE = PATHS_PER_DECL  # routes one file gives

_NAME = r"[A-Za-z0-9_.]+"
_PAGE = re.compile(r'@page(?:[ \t]+"([^"@]*)")?')
_MODEL = re.compile(rf"@model[ \t]+({_NAME})")
_INJECT = re.compile(rf"@inject[ \t]+({_NAME})[ \t]+([A-Za-z0-9_]+)")
_USING = re.compile(rf"@using[ \t]+({_NAME});?")
_USING_ALIAS = re.compile(rf"@using[ \t]+([A-Za-z0-9_]+)[ \t]*=[ \t]*({_NAME});?")
_NAMESPACE = re.compile(rf"@namespace[ \t]+({_NAME});?")
_ASP_ACTION = re.compile(r'\basp-action="([A-Za-z_][A-Za-z0-9_]*)"')
_ASP_CONTROLLER = re.compile(r'\basp-controller="([A-Za-z_][A-Za-z0-9_]*)"')
_ASP_PAGE = re.compile(r'\basp-page="(/[^"@]*)"')


def _segments(path: str) -> list[str]:
    return path.split("/")


def _view_stem(name: str) -> str:
    low = name.lower()
    for suffix in (".cshtml", ".razor"):
        if low.endswith(suffix):
            return name[: len(name) - len(suffix)]
    return name


def _pages_at(path: str) -> int:
    """The index of the last `Pages` directory segment of `path`, or -1."""
    parts = _segments(path)[:-1]
    return len(parts) - 1 - parts[::-1].index("Pages") if "Pages" in parts else -1


def page_paths(path: str, written: str | None) -> list[str]:
    """The paths a Razor Page at `path` answers, as written, before `code_template`; `[]` outside a `Pages` directory.

    The path is the segments after the last `Pages`, with `.cshtml` dropped, and an `Areas/<A>/` right before `Pages`
    puts `/<A>` in front. `Index` gives the folder path and the `/Index` path. A template that starts with `/` replaces
    the path and any other template is appended to it.
    """
    parts = _segments(path)
    at = _pages_at(path)
    if at < 0:
        return []
    area = f"/{parts[at - 1]}" if at >= 2 and parts[at - 2] == "Areas" else ""
    rest = [*parts[at + 1 : -1], _view_stem(parts[-1])]
    bases = [area + "/" + "/".join(rest)]
    if rest[-1] == "Index":
        bases.insert(0, area + "/" + "/".join(rest[:-1]) if len(rest) > 1 else area or "/")
    if written is not None and written.startswith("/"):
        return [written]
    tail = written.strip("/") if written else ""
    out = [f"{base.rstrip('/')}/{tail}" if tail else base for base in bases]
    return list(dict.fromkeys(out))[:PAGES_PER_FILE]


class _Reader:
    """The records of one file and the counts of what it dropped."""

    def __init__(self, path: str, lines: int) -> None:
        low = path.lower()
        name = _segments(path)[-1]
        self.path, self.lines = path, lines
        self.component = low.endswith(".razor")
        self.stem = _view_stem(name)
        self.partial = name.startswith("_")
        self.owner = self.stem if self.component and ident(self.stem) is not None and "." not in self.stem else ""
        self.controller = self._folder()
        self.imports: list[Import] = []
        self.refs: list[Ref] = []
        self.binds: list[Bind] = []
        self.calls: list[Call] = []
        self.routes: list[Route] = []
        self.package = ""
        self.skipped: dict[str, int] = {}

    def _folder(self) -> str:
        """The folder directly under the last `Views` directory, which names the controller of a view, or ""."""
        parts = _segments(self.path)[:-1]
        if "Views" not in parts:
            return ""
        at = len(parts) - 1 - parts[::-1].index("Views")
        return parts[at + 1] if at + 1 < len(parts) else ""

    def skip(self, name: str) -> None:
        self.skipped[name] = self.skipped.get(name, 0) + 1

    def _add(self, rows: list, row: object, cap: int, name: str) -> None:
        if len(rows) < cap:
            rows.append(row)
        else:
            self.skip(name)

    def line(self, number: int, raw: str) -> None:
        if len(raw) > LINE_MAX:
            self.skip("lines_skipped")
            return
        text = raw.strip()
        if text.startswith("@"):
            self._directive(number, text)
        elif "asp-" in text and not self.component:
            self._tag_helpers(number, text)

    def _directive(self, number: int, text: str) -> None:
        if text.startswith("@page"):
            if (m := _PAGE.fullmatch(text)) is not None:
                self._page(number, m.group(1))
        elif text.startswith("@model"):
            if (m := _MODEL.fullmatch(text)) is not None:
                self._type(number, m.group(1))
        elif text.startswith("@inject"):
            if (m := _INJECT.fullmatch(text)) is not None:
                if ident(m.group(2)) is None or not self._type(number, m.group(1)):
                    self.skip("binds_skipped")
                else:
                    self._add(self.binds, Bind(self.owner, m.group(2), m.group(1), (), "field", number), MAX_BINDS, "binds_skipped")
        elif text.startswith("@using"):
            self._using(number, text)
        elif text.startswith("@namespace") and (m := _NAMESPACE.fullmatch(text)) is not None:
            if not self.package and module(m.group(1)) is not None and all(m.group(1).split(".")):
                self.package = m.group(1)

    def _type(self, number: int, name: str) -> bool:
        """Add a `type` ref to `name`; whether it is a dotted name `check_facts` accepts."""
        if ident(name) is None or not all(name.split(".")):
            self.skip("refs_skipped")
            return False
        self._add(self.refs, Ref(name, number, "", "type"), MAX_REFS, "refs_skipped")
        return True

    def _using(self, number: int, text: str) -> None:
        if (m := _USING_ALIAS.fullmatch(text)) is not None:
            alias, target = m.groups()
            mod, _, name = target.rpartition(".")
            if not self._namespace_ok(mod) or ident(name) is None or ident(alias) is None:
                self.skip("imports_skipped")
                return
            self._add(self.imports, Import(mod, name, alias, 0, number), MAX_IMPORTS, "imports_skipped")
        elif (m := _USING.fullmatch(text)) is not None:
            if not self._namespace_ok(m.group(1)):
                self.skip("imports_skipped")
                return
            self._add(self.imports, Import(m.group(1), "*", "", 0, number), MAX_IMPORTS, "imports_skipped")

    @staticmethod
    def _namespace_ok(name: str) -> bool:
        return module(name) is not None and all(name.split("."))

    def _page(self, number: int, written: str | None) -> None:
        full = len(self.routes) >= PAGES_PER_FILE  # past the cap a page is only counted, never built (a hostile file has many)
        if self.component:
            if written is None or not written.startswith("/"):
                return
            if full:
                self.skip("routes_skipped")
                return
            key = code_template(written)
            self._route(Route("screen", "", key or "", "", number, "", ""), key)
            return
        if self.partial:
            self.skip("routes_skipped")
            return
        paths = page_paths(self.path, written)
        if not paths:
            self.skip("routes_skipped")
        if full:
            self.skipped["routes_skipped"] = self.skipped.get("routes_skipped", 0) + len(paths)
            return
        for p in paths:
            key = code_template(p)
            self._route(Route("http", "ANY", key or "", "", number, signature("ANY", p), ""), key)

    def _route(self, route: Route, key: str | None) -> None:
        if key is None or len(self.routes) >= PAGES_PER_FILE:
            self.skip("routes_skipped")
        else:
            self.routes.append(route)

    def _tag_helpers(self, number: int, text: str) -> None:
        actions = _ASP_ACTION.findall(text)
        if actions:
            owner = _ASP_CONTROLLER.search(text)
            controller = owner.group(1) if owner is not None else self.controller
            for action in actions if controller else ():
                name = f"{controller}Controller.{action}"
                if ident(name) is None:
                    self.skip("refs_skipped")
                else:
                    self._add(self.refs, Ref(name, number, "", "call"), MAX_REFS, "refs_skipped")
        for target in _ASP_PAGE.findall(text):
            key = call_template([target])
            if key is None:
                self.skip("calls_skipped")
            else:
                self._add(self.calls, Call("ANY", key, number, "client"), MAX_CALLS, "calls_skipped")

    def facts(self) -> Facts:
        defs = (Def(self.owner, "class", 1, self.lines, "", "", True),) if self.owner else ()
        notes = [f"{name}: {n}" for name, n in self.skipped.items()]
        return Facts(
            lang="razor", defs=defs, imports=tuple(self.imports), refs=tuple(self.refs), package=self.package,
            notes=empty("razor", *notes).notes, routes=tuple(self.routes), calls=tuple(self.calls), binds=tuple(self.binds),
        )


def extract(path: str, data: bytes) -> Facts:
    """The facts of one Razor file; it never raises."""
    try:
        source = data.decode("utf-8")
    except UnicodeDecodeError:
        return empty("razor", "UnicodeDecodeError")
    if source.startswith("﻿"):
        source = source[1:]
    rows = source.split("\n")
    reader = _Reader(path, data.count(b"\n") + 1)
    for number, raw in enumerate(rows, start=1):
        reader.line(number, raw)
    return reader.facts()
