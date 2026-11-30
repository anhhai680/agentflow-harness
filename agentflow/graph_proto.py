"""Read a `.proto` file (proto2, proto3 or editions) into `Facts`: package, imports, messages, enums, services, type refs and RPC routes.

The file is untrusted repository text, so this module only reads it: it never opens, resolves or fetches an `import`,
and it runs no code. A hand-written tokenizer (one compiled pattern matched at a position, so no copy of the rest of the
text) feeds a one-pass reader. Both are linear and neither recurses: the reader keeps a stack of open declarations, and
`DEPTH_MAX` open braces (declarations and the bodies of options together) or `TOKENS_MAX` tokens is `malformed`, as is an
unterminated comment or string, a stray or missing brace, a statement of a fixed shape (`package`, `import`, `rpc`,
a declaration's name) that is cut short, a second `package`, or bytes that are not UTF-8. A malformed file is exactly
`empty("proto", "malformed")`. Whitespace and comments are not tokens.

What is read: `package` (wherever it is written; a file with none keeps `package=""` and its routes are `Service/Method`),
each `import` (with `public`, `weak` or `option`), each `message`, `enum` and `service` (also with an editions
`export` or `local` in front) as a `class` `Def` named `Outer.Inner`, each type written with a dot (a leading dot too) in a
field, a map value, an `extend` target or an RPC argument or result as a `Ref` of scope `""`, and each `rpc` as a `Route`
of kind `rpc`. Everything else (`option`, `reserved`, `extensions`, field options, enum values) is skipped by balance.

A record `graph_model.check_facts` would refuse is dropped and counted in a `<name>: <n>` note (`imports_skipped`,
`defs_skipped`, `refs_skipped`, `routes_skipped`), which also covers a list past its cap, so the facts are always accepted.
An import path must pass `graph_model.specifier`, end in `.proto` and have no `.`, `..` or empty segment.

The worker process imports this module, so it uses the standard library and `graph_model` only.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from agentflow.graph_model import (
    MAX_DEFS,
    MAX_IMPORTS,
    MAX_REFS,
    MAX_ROUTES,
    SIGNATURE_MAX,
    Def,
    Facts,
    Import,
    Ref,
    Route,
    empty,
    ident,
    module,
    rpc_path_ok,
    specifier,
)

LANG = "proto"
TOKENS_MAX = 2_000_000
DEPTH_MAX = 64

_Token = tuple[str, str, int]  # (kind: id | num | str | p, value, line)

_ID = r"\.?[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*"  # a name, dotted, with an optional leading dot
_TOKEN = re.compile(
    rf"""[ \t\r\f\v]*+(?:
        (?P<nl>\n)
      | (?P<lc>//[^\n]*+)
      | (?P<bc>/\*)
      | (?P<id>{_ID})
      | (?P<num>[0-9][0-9A-Za-z_.]*+|\.[0-9][0-9A-Za-z_.]*+)
      | (?P<str>"[^"\\\n]*+(?:\\[^\n][^"\\\n]*+)*+"|'[^'\\\n]*+(?:\\[^\n][^'\\\n]*+)*+')
      | (?P<bad>["'])
      | (?P<p>.)
    )""",
    re.VERBOSE | re.ASCII,
)
_LABELS = frozenset(("optional", "required", "repeated"))
_IMPORT_MODIFIERS = frozenset(("public", "weak", "option"))
_VISIBILITY = frozenset(("export", "local"))
_DECLS = frozenset(("message", "enum", "service"))
_BODY_KINDS = frozenset(("message", "extend", "oneof", "other"))  # contexts whose statements are fields


class _Malformed(Exception):
    """The file cannot be read as proto."""


def extract(path: str, data: bytes) -> Facts:
    """Read one `.proto` file into its package, imports, defs, type refs and RPC routes."""
    try:
        src = data.decode("utf-8-sig")
        return _Reader(_tokens(src)).read()
    except (UnicodeDecodeError, _Malformed):
        return empty(LANG, "malformed")


def _tokens(src: str) -> Iterator[_Token]:
    """Yield the tokens of `src` with their lines, one pass; raise `_Malformed` on an open comment or string or past `TOKENS_MAX`."""
    match = _TOKEN.match
    pos, size, line, count = 0, len(src), 1, 0
    while pos < size:
        m = match(src, pos)
        if m is None:  # only trailing blanks are left
            return
        pos = m.end()
        kind = m.lastgroup
        if kind == "nl":
            line += 1
            continue
        if kind == "lc":
            continue
        if kind == "bc":
            end = src.find("*/", pos)
            if end < 0:
                raise _Malformed("comment")
            line += src.count("\n", pos, end)
            pos = end + 2
            continue
        if kind == "bad":
            raise _Malformed("string")
        count += 1
        if count > TOKENS_MAX:
            raise _Malformed("tokens")
        value = m[kind]
        yield kind, value[1:-1] if kind == "str" else value, line


class _Reader:
    """A one-pass reader over a token stream: a stack of open declarations and the facts found so far."""

    def __init__(self, tokens: Iterator[_Token]) -> None:
        self.tokens = tokens
        self.held: _Token | None = None  # one token of lookahead
        self.stack: list[list] = []  # [kind, scope, def index or None]; scope is the dotted name children take
        self.package: str | None = None
        self.imports: list[Import] = []
        self.defs: list[list] = []  # [name, line, end, signature]
        self.refs: list[Ref] = []
        self.rpcs: list[tuple[str, str, int, str]] = []  # (service, method, line, signature), pathed once the package is known
        self.skipped = {"imports": 0, "defs": 0, "refs": 0, "routes": 0}

    # --- tokens ---

    def _next(self) -> _Token | None:
        tok = self.held
        if tok is None:
            return next(self.tokens, None)
        self.held = None
        return tok

    def _peek(self) -> _Token | None:
        if self.held is None:
            self.held = next(self.tokens, None)
        return self.held

    def _need(self) -> _Token:
        tok = self._next()
        if tok is None:
            raise _Malformed("end of file")
        return tok

    def _punct(self, value: str) -> None:
        kind, got, _ = self._need()
        if kind != "p" or got != value:
            raise _Malformed(f"expected {value}")

    # --- the statements ---

    def read(self) -> Facts:
        """Read every statement, then build the facts."""
        stack = self.stack
        while (tok := self._next()) is not None:
            kind, value, line = tok
            if kind == "p":
                if value == ";":
                    continue
                if value == "}":
                    self._close(line)
                    continue
            elif kind == "id":
                self._statement(value, line, stack[-1][0] if stack else "file")
                continue
            raise _Malformed("statement")
        if stack:
            raise _Malformed("open declaration")
        return self._facts()

    def _statement(self, word: str, line: int, ctx: str) -> None:
        """Read the statement that starts with the name `word`, inside a context of kind `ctx`."""
        if ctx == "enum":
            self._skip_statement(False)
        elif ctx == "service":
            if word == "rpc":
                self._rpc(line)
            else:
                self._skip_statement(False)
        elif word == "option":
            self._skip_statement(False)
        elif ctx == "file" and word == "package":
            self._package()
        elif ctx == "file" and word == "import":
            self._import(line)
        elif ctx == "file" and word in ("syntax", "edition"):
            self._skip_statement(False)
        elif word in _VISIBILITY and (nxt := self._peek()) is not None and nxt[0] == "id" and nxt[1] in _DECLS:
            return  # an editions `export` or `local`: the keyword that follows starts the statement
        elif word in _DECLS:
            self._declare(word, line)
        elif word == "extend":
            self._extend()
        elif word == "oneof" and ctx in _BODY_KINDS:
            self._oneof()
        elif ctx in _BODY_KINDS and word in ("reserved", "extensions"):
            self._skip_statement(False)
        elif ctx in _BODY_KINDS:
            self._field(word, line)
        else:
            self._skip_statement(True)

    def _skip_statement(self, opens: bool) -> None:
        """Skip the rest of a statement by balance; with `opens`, a `{` at its top level opens an anonymous body instead."""
        braces = brackets = 0
        while True:
            kind, value, _ = self._need()
            if kind != "p":
                continue
            if value == ";":
                if braces == 0 and brackets == 0:
                    return
            elif value == "{":
                if opens and braces == 0 and brackets == 0:
                    self._push("other", self._scope(), None)
                    return
                braces += 1
                if len(self.stack) + braces > DEPTH_MAX:
                    raise _Malformed("depth")
            elif value == "}":
                if braces == 0:
                    raise _Malformed("brace")
                braces -= 1
            elif value in "[(":
                brackets += 1
            elif value in "])":
                brackets = max(brackets - 1, 0)

    # --- the open declarations ---

    def _scope(self) -> str:
        return self.stack[-1][1] if self.stack else ""

    def _push(self, kind: str, scope: str, index: int | None) -> None:
        if len(self.stack) >= DEPTH_MAX:
            raise _Malformed("depth")
        self.stack.append([kind, scope, index])

    def _close(self, line: int) -> None:
        if not self.stack:
            raise _Malformed("stray brace")
        index = self.stack.pop()[2]
        if index is not None:
            self.defs[index][2] = line

    def _declare(self, word: str, line: int) -> None:
        kind, name, _ = self._need()
        if kind != "id" or "." in name:
            raise _Malformed("name")
        self._punct("{")
        scope = self._scope()
        full = f"{scope}.{name}" if scope else name
        index = None
        if len(self.defs) < MAX_DEFS and ident(full) is not None:
            index = len(self.defs)
            self.defs.append([full, line, line, f"{word} {name}"])
        else:
            self.skipped["defs"] += 1
        self._push(word, full, index)

    def _extend(self) -> None:
        kind, name, line = self._need()
        if kind != "id":
            raise _Malformed("extend")
        self._ref(name, line)
        self._punct("{")
        self._push("extend", self._scope(), None)

    def _oneof(self) -> None:
        kind, _, _ = self._need()
        if kind != "id":
            raise _Malformed("oneof")
        self._punct("{")
        self._push("oneof", self._scope(), None)

    # --- package and imports ---

    def _package(self) -> None:
        kind, name, _ = self._need()
        if kind != "id" or name.startswith(".") or module(name) is None or self.package is not None:
            raise _Malformed("package")
        self._punct(";")
        self.package = name

    def _import(self, line: int) -> None:
        kind, value, _ = self._need()
        while kind == "id" and value in _IMPORT_MODIFIERS:
            kind, value, _ = self._need()
        if kind != "str":
            raise _Malformed("import")
        self._punct(";")
        parts = value.split("/")
        ok = (
            len(self.imports) < MAX_IMPORTS
            and value.endswith(".proto")
            and specifier(value) is not None
            and not any(part in ("", ".", "..") for part in parts)
        )
        if ok:
            self.imports.append(Import(value, "", "", 0, line))
        else:
            self.skipped["imports"] += 1

    # --- fields, refs and rpcs ---

    def _ref(self, name: str, line: int) -> None:
        """Keep a type written with a dot as a `Ref`; a bare or scalar type gives none."""
        if "." not in name:
            return
        if len(self.refs) < MAX_REFS and ident(name[1:] if name.startswith(".") else name) is not None:
            self.refs.append(Ref(name, line, ""))
        else:
            self.skipped["refs"] += 1

    def _field(self, word: str, line: int) -> None:
        """Read a field statement, whose type is `word` or the name after an `optional`, `required` or `repeated` label."""
        if word in _LABELS:
            nxt = self._peek()
            if nxt is not None and nxt[0] == "id":
                _, word, line = self._need()
        if word == "map":
            nxt = self._peek()
            if nxt is not None and nxt[0] == "p" and nxt[1] == "<":
                self._map()
                return
        self._ref(word, line)
        self._skip_statement(True)

    def _map(self) -> None:
        """Read `map<Key, Value>` (the `map` is read), keeping the value's type as a ref; the rest of the field is skipped."""
        self._punct("<")
        self._need()  # the key type is a scalar
        self._punct(",")
        kind, value, line = self._need()
        if kind == "id":
            self._ref(value, line)
        self._skip_statement(True)

    def _rpc_type(self) -> tuple[str, bool]:
        """Read one parenthesised RPC type (the `(` is read) up to its `)`, as the type and whether it streams."""
        kind, value, line = self._need()
        if kind != "id":
            raise _Malformed("rpc type")
        streams = False
        nxt = self._peek()
        if value == "stream" and nxt is not None and nxt[0] == "id":
            streams = True
            _, value, line = self._need()
        self._ref(value, line)
        self._punct(")")
        return value, streams

    def _rpc(self, line: int) -> None:
        kind, method, _ = self._need()
        if kind != "id":
            raise _Malformed("rpc")
        self._punct("(")
        arg, arg_stream = self._rpc_type()
        kind, word, _ = self._need()
        if kind != "id" or word != "returns":
            raise _Malformed("returns")
        self._punct("(")
        result, result_stream = self._rpc_type()
        kind, end, _ = self._need()
        if kind != "p" or end not in ("{", ";"):
            raise _Malformed("rpc end")
        if end == "{":
            self._skip_block()
        if len(self.rpcs) >= MAX_ROUTES:
            self.skipped["routes"] += 1  # a list past its cap, counted as it grows
            return
        service = self.stack[-1][1]
        signature = f"{method}({'stream ' if arg_stream else ''}{arg}) returns ({'stream ' if result_stream else ''}{result})"
        self.rpcs.append((service, method, line, signature[:SIGNATURE_MAX]))

    def _skip_block(self) -> None:
        """Skip a `{` body that was just opened, by balance."""
        braces = 1
        while braces:
            kind, value, _ = self._need()
            if kind == "p" and value == "{":
                braces += 1
                if len(self.stack) + braces > DEPTH_MAX:
                    raise _Malformed("depth")
            elif kind == "p" and value == "}":
                braces -= 1

    # --- the facts ---

    def _facts(self) -> Facts:
        package = self.package or ""
        routes: list[Route] = []
        for service, method, line, signature in self.rpcs:
            path = f"{package}.{service}/{method}" if package else f"{service}/{method}"
            if len(routes) < MAX_ROUTES and ident(method) is not None and "." not in method and rpc_path_ok(path):
                routes.append(Route("rpc", method, path, method, line, signature, ""))
            else:
                self.skipped["routes"] += 1
        defs = tuple(Def(name, "class", line, end, signature, "", True) for name, line, end, signature in self.defs)
        notes = tuple(f"{name}_skipped: {n}" for name, n in self.skipped.items() if n)
        return Facts(lang=LANG, defs=defs, imports=tuple(self.imports), refs=tuple(self.refs), package=package, notes=notes, routes=tuple(routes))
