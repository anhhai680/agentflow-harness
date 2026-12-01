"""Go facts from tree-sitter: the package, definitions, imports and references, as `graph_model.Facts`.

`graph_syntax.extract` parses the file and hands the tree to `Walk`; only the parser worker runs it.

The rules. A top-level `func F` is a `function`; `func (r *T) M` is the `method` `T.M` (a generic receiver `T[K]` is
`T`; a method with no readable receiver type is dropped with a note); every `type` declaration (struct, interface,
alias or any other) is a `class`, and every top-level `const` and `var` name is a `constant` (`_` names are not
definitions). Constants have no signature, so a literal's value never reaches the store. Repeated names (`init`) keep
the lowest line. `exported` means the name starts with an upper-case letter, and for a method its receiver type's name
too. `signature` is the first non-empty line of the declaration up to its body (a type's `{`), with every comment left
out and a struct tag and every string or rune literal (one can sit in an array length) written `...`. `doc` is the first line of the `//` comment block that ends on the line directly
above the declaration (or above the spec, inside a group): a `//go:` style directive line (`//name:word`) is skipped,
a `/* */` comment and a trailing comment on the line before are not a doc, and a blank line ends the block.

`package` is the `package` clause's name. Imports: `import "p"` is `Import("p", "", "", 0, line)`, `import z "p"` is
`Import("p", "", "z", 0, line)`, `import . "p"` is `Import("p", "*", "", 0, line)` and `import _ "p"` is
`Import("p", "", "_", 0, line)`; a path the store would refuse (an escape, a non-ASCII letter) is dropped with a note.
A `Ref` is a selector chain or qualified type whose head an import binds (`m.Parse`, `m.Rate.Add`, `m.Amount`; an
import binds its alias, or the last segment of its path with a trailing `/vN` dropped, when that is a plain
identifier), and a call, composite literal or type use of a plain name (`F()`, `T{}`, `var x T`), once per
`(name, scope)`, scoped to the enclosing definition (a constant's to its own name, and the first of a group of names).
A predeclared name (`string`, `error`, `nil`, `len`, ...) is not a reference, nor is a type parameter inside the
declaration that declares it; a method's receiver and a declaration's own name are not read. The `net/http` and
`net/http/httptest` client calls a file holds are read from the same tree by `graph_http_go` (Go has no route reader).

Every walk keeps an explicit stack and never asks a node for its parent, and nothing raises on a strange tree. A record
that `graph_model.check_facts` would refuse is dropped and counted in one note per kind, and each list is cut to its cap
with a note, so the facts are always accepted.

The worker process imports this module, so it uses the standard library and `graph_model` only.
"""

from __future__ import annotations

import re

from agentflow.graph_http_go import read as read_http
from agentflow.graph_model import DOC_MAX, MAX_DEFS, MAX_IMPORTS, MAX_REFS, Def, Facts, Import, Ref, ident, module, text
from agentflow.graph_syntax_base import Base, cut_rows, field

_CUT = frozenset(("comment",))
_LITERALS = ("interpreted_string_literal", "raw_string_literal", "rune_literal")
# a struct tag is a literal, as is a string or rune in an array length (`[len("x")]int`): each is written `...`
_ELIDE = {"field_declaration": "tag", **dict.fromkeys(_LITERALS, "")}  # "" names the node itself
_SPECS = frozenset(("type_spec", "type_alias", "const_spec", "var_spec"))
_SKIPPED = frozenset(("comment", "interpreted_string_literal", "raw_string_literal", "rune_literal"))
_PREDECLARED = frozenset((
    "any", "bool", "byte", "comparable", "complex64", "complex128", "error", "float32", "float64", "int", "int8",
    "int16", "int32", "int64", "rune", "string", "uint", "uint8", "uint16", "uint32", "uint64", "uintptr",
    "true", "false", "iota", "nil",
    "append", "cap", "clear", "close", "complex", "copy", "delete", "imag", "len", "make", "max", "min", "new",
    "panic", "print", "println", "real", "recover"))
_DIRECTIVE = re.compile(r"[a-z0-9]+:[a-z0-9]")  # Go's own test: `//go:noinline`, `//nolint:x` (no space after `//`)
_PLAIN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_VERSION = re.compile(r"v[0-9]+")


def _upper(name: str) -> bool:
    return "A" <= name[:1] <= "Z"


def _binding(path: str) -> str:
    """The name an import with no alias binds: the last segment of `path` without a trailing `/vN`, if it is plain."""
    parts = path.split("/")
    if len(parts) > 1 and _VERSION.fullmatch(parts[-1]):
        parts.pop()
    return parts[-1] if _PLAIN.fullmatch(parts[-1]) else ""


class Walk(Base):
    """One Go file's walk."""

    def __init__(self, body: bytes, lang: str, lines: int) -> None:
        super().__init__(body, lang, lines)
        self.drops["packages"] = 0
        self.package = ""
        self.defs: list[tuple[int, Def]] = []  # (start byte, definition): sorted into document order at the end
        self.imports: list[Import] = []
        self.bound: set[str] = set()  # the names the imports bind
        self.roots: list[tuple[object, str, frozenset[str]]] = []  # (node, scope, type parameters) the reference walk starts at

    def elided(self, node, name: str):
        """The part of `node` a signature writes `...`: the field `name`, or the node itself when `name` is ""."""
        return node if name == "" else field(node, name)

    # --- the whole file ---

    def facts(self, root) -> Facts:
        seen_package = False
        for node, doc in self.documented(root.children):
            kind = node.type
            if kind == "package_clause" and not seen_package:
                seen_package = True
                self.package_clause(node)
            elif kind == "import_declaration":
                self.import_declaration(node)
            elif kind == "function_declaration":
                self.function(node, doc)
            elif kind == "method_declaration":
                self.method(node, doc)
            elif kind in ("type_declaration", "const_declaration", "var_declaration"):
                self.declaration(node, doc)
            elif kind != "package_clause":
                self.roots.append((node, "", frozenset()))
        self.walk_references()
        defs = self.unique_defs()
        refs = [Ref(name, line, scope) for (name, scope), line in self.chains.items()]
        refs.sort(key=lambda r: r.line)
        imports = sorted(self.imports, key=lambda i: i.line)
        notes = self.notes(root)
        defs = cut_rows(defs, MAX_DEFS, "definitions", notes)
        imports = cut_rows(imports, MAX_IMPORTS, "imports", notes)
        refs = cut_rows(refs, MAX_REFS, "references", notes)
        http = read_http(self, root, imports)
        notes.extend(http.notes())
        return Facts(lang=self.lang, defs=tuple(defs), imports=tuple(imports), refs=tuple(refs), package=self.package,
                     notes=tuple(notes), calls=tuple(http.calls))

    def unique_defs(self) -> list[Def]:
        """The definitions in document order, a repeated name's later ones left out."""
        self.defs.sort(key=lambda pair: pair[0])
        seen: set[str] = set()
        out: list[Def] = []
        for _, d in self.defs:
            if d.name not in seen:
                seen.add(d.name)
                out.append(d)
        return out

    # --- comments ---

    def documented(self, children):
        """`(node, doc)` for each child that is not a comment, in order; `doc` is "" when no doc comment ends right above.

        A `//` comment joins the block above the next node only when it is on a line of its own (it does not start on
        the line the previous node ended on) and directly follows the comment before it. A `/* */` comment, a trailing
        one or a gap ends the block.
        """
        block: list = []
        prev_end = -1
        for child in children:
            if child.type == "comment":
                row = child.start_point[0]
                if row == prev_end or self.body[child.start_byte : child.start_byte + 2] != b"//":
                    block = []
                elif block and block[-1].end_point[0] + 1 != row:
                    block = [child]
                else:
                    block.append(child)
                continue
            doc = self.first_line(block) if block and block[-1].end_point[0] + 1 == child.start_point[0] else ""
            yield child, doc
            block = []
            prev_end = child.end_point[0]

    def first_line(self, block: list) -> str:
        """The first line of `block` (`//` comments) that is not a directive and holds more than white space."""
        for comment in block:
            raw = self.text(comment)[2:]
            row = raw.strip()
            if row and not _DIRECTIVE.match(raw):
                return text(row, DOC_MAX)
        return ""

    # --- the package and imports ---

    def package_clause(self, node) -> None:
        name = next((self.text(c) for c in node.named_children if c.type == "package_identifier"), "")
        if module(name) is None:
            self.drops["packages"] += 1
            return
        self.package = name

    def import_declaration(self, node) -> None:
        stack = list(reversed(node.named_children))
        while stack:
            spec = stack.pop()
            if spec.type == "import_spec_list":
                stack.extend(reversed(spec.named_children))
            elif spec.type == "import_spec":
                self.import_spec(spec)

    def import_spec(self, spec) -> None:
        path_node, name_node = field(spec, "path"), field(spec, "name")
        path = ""
        if path_node is not None and path_node.end_byte - path_node.start_byte >= 2:
            path = self.body[path_node.start_byte + 1 : path_node.end_byte - 1].decode("utf-8", "replace")
        alias, name, bound = "", "", ""
        if name_node is not None:
            kind = name_node.type
            if kind == "dot":
                name = "*"
            elif kind == "blank_identifier":
                alias = "_"
            else:
                alias = bound = self.text(name_node)
        else:
            bound = _binding(path)
        if module(path) is None or (alias and ident(alias) is None):
            self.drops["imports"] += 1
            return
        if bound:
            self.bound.add(bound)
        self.imports.append(Import(path, name, alias, 0, self.line(spec.start_point[0])))

    # --- definitions ---

    def function(self, node, doc: str) -> None:
        name_node = field(node, "name")
        name = self.text(name_node) if name_node is not None else ""
        scope = self.add(name, "function", node, node, doc, _upper(name), field(node, "body"))
        self.roots_of(node, scope, self.parameters(field(node, "type_parameters")), skip=(name_node,))

    def method(self, node, doc: str) -> None:
        name_node = field(node, "name")
        receiver = field(node, "receiver")
        owner, params = self.receiver(receiver)
        scope = ""
        if owner:
            name = owner + "." + self.text(name_node) if name_node is not None else ""
            scope = self.add(name, "method", node, node, doc, _upper(owner) and _upper(name[len(owner) + 1 :]),
                             field(node, "body"))
        else:
            self.drops["definitions"] += 1
        self.roots_of(node, scope, params | self.parameters(field(node, "type_parameters")), skip=(name_node, receiver))

    def receiver(self, node) -> tuple[str, frozenset[str]]:
        """The receiver's type name and the type parameters it declares (`func (s *Set[K]) M`), or `("", ...)`."""
        decl = next((c for c in node.named_children if c.type == "parameter_declaration"), None) if node is not None else None
        cur = field(decl, "type") if decl is not None else None
        params: set[str] = set()
        while cur is not None:
            kind = cur.type
            if kind in ("pointer_type", "parenthesized_type"):
                cur = cur.named_children[0] if cur.named_children else None
            elif kind == "generic_type":
                args = field(cur, "type_arguments")
                if args is not None:
                    params.update(self.text(c) for elem in args.named_children for c in elem.named_children
                                  if c.type == "type_identifier")
                cur = field(cur, "type")
            elif kind == "type_identifier":
                return self.text(cur), frozenset(params)
            else:
                break
        return "", frozenset(params)

    def parameters(self, node) -> frozenset[str]:
        """The names a `type_parameters` list declares."""
        if node is None:
            return frozenset()
        return frozenset(self.text(c) for decl in node.named_children for c in decl.named_children if c.type == "identifier")

    def declaration(self, node, doc: str) -> None:
        """A `type`, `const` or `var` declaration: one spec, or a group of them with a doc each."""
        children = node.children
        group = next((c for c in children if c.type == "var_spec_list"), None)
        if group is not None:
            children = group.children
        grouped = any(c.type == "(" for c in children)
        for spec, own in self.documented(children) if grouped else ((c, doc) for c in children):
            if spec.type in _SPECS:
                self.spec(spec, own, node if not grouped else spec, grouped)

    def spec(self, spec, doc: str, outer, grouped: bool) -> None:
        if spec.type in ("type_spec", "type_alias"):
            name_node = field(spec, "name")
            name = self.text(name_node) if name_node is not None else ""
            scope = self.add(name, "class", spec, outer, doc, _upper(name), self.type_body(field(spec, "type")),
                             "type " if grouped else "")
            self.roots_of(spec, scope, self.parameters(field(spec, "type_parameters")), skip=(name_node,))
            return
        scope = ""
        for name_node in spec.children:  # the names come first, separated by `,`; then the type or the `=`
            if name_node.type != "identifier":
                if name_node.type == ",":
                    continue
                break
            name = self.text(name_node)
            if name != "_":
                added = self.add(name, "constant", spec, spec, doc, _upper(name), None)
                scope = scope or added
        self.roots_of(spec, scope, frozenset(), skip=())

    def type_body(self, node):
        """The `{` or field list that opens a struct or interface type, where a signature stops."""
        if node is None or node.type not in ("struct_type", "interface_type"):
            return None
        return next((c for c in node.children if c.type in ("field_declaration_list", "{")), None)

    def roots_of(self, node, scope: str, params: frozenset[str], skip: tuple) -> None:
        for child in node.named_children:
            if child not in skip and child.type not in _SKIPPED:
                self.roots.append((child, scope, params))

    def add(self, name: str, kind: str, node, outer, doc: str, exported: bool, body, prefix: str = "") -> str:
        """Record one definition; its name as a scope, or "" when the store would refuse it."""
        if ident(name) is None:
            self.drops["definitions"] += 1
            return ""
        line = self.line(outer.start_point[0])
        end = max(self.line(node.end_point[0]), line)
        signature = "" if kind == "constant" else text(prefix + self.signature(outer, body, cut=_CUT, elide=_ELIDE), 300)
        self.defs.append((outer.start_byte, Def(name, kind, line, end, signature, doc, exported)))
        return name

    # --- references ---

    def ref(self, parts: list[str], node, scope: str, params: frozenset[str]) -> None:
        head = parts[0]
        if head in params or (len(parts) == 1 and head in _PREDECLARED):
            return
        self.note(parts, node, scope)

    def walk_references(self) -> None:
        """Every type use, plain call, composite literal and import-bound chain under the roots, with their scopes."""
        stack = list(reversed(self.roots))
        while stack:
            node, scope, params = stack.pop()
            kind = node.type
            if kind in _SKIPPED:
                continue
            if kind == "type_identifier":
                self.ref([self.text(node)], node, scope, params)
                continue
            if kind == "qualified_type":
                pkg, name = field(node, "package"), field(node, "name")
                if pkg is not None and name is not None and self.text(pkg) in self.bound:
                    self.ref([self.text(pkg), self.text(name)], node, scope, params)
                continue
            if kind == "selector_expression":
                parts: list[str] | None = []
                cur = node
                while cur is not None and cur.type == "selector_expression":
                    name = field(cur, "field")
                    if parts is not None and name is not None and name.type == "field_identifier":
                        parts.append(self.text(name))
                    else:
                        parts = None
                    cur = field(cur, "operand")
                if parts is not None and cur is not None and cur.type == "identifier":
                    parts.append(self.text(cur))
                    parts.reverse()
                    if parts[0] in self.bound:
                        self.ref(parts, node, scope, params)
                elif cur is not None and cur.type != "identifier":
                    stack.append((cur, scope, params))
                continue
            if kind == "call_expression":
                fn = field(node, "function")
                if fn is not None and fn.type == "identifier":
                    self.ref([self.text(fn)], fn, scope, params)
            stack.extend((child, scope, params) for child in reversed(node.named_children))
