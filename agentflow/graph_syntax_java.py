"""Java facts from tree-sitter: the package, definitions, imports and references, as `graph_model.Facts`.

`graph_syntax.extract` parses the file and hands the tree to `Walk`; only the parser worker runs it.

The rules. `class`, `interface`, `enum`, `record` and `@interface` declarations are definitions of kind `class`, a
nested one named `Outer.Inner`; methods are `Type.method` (constructors are not definitions), and overloads share one
name, keeping the lowest line; `static final` fields, and every field of an interface or `@interface`, are `constant`
(`Type.NAME`), with no signature, so a literal's value never reaches the store. `exported` means `public` or
`protected` with every enclosing type exported; an interface's members are public unless `private`. `signature` is the
first non-empty line of the declaration up to its body, with every annotation left out (an annotation's argument can
be any literal); `doc` is the first line of a `/** ... */` comment directly above. `package` is the `package`
declaration, or "" for the default package.

Imports: `import a.b.C;` is `Import("a.b", "C", "C", 0, line)`, `import a.b.*;` is `Import("a.b", "*", "", 0, line)`,
`import static a.b.C.m;` is `Import("a.b.C", "m", "m", 1, line)` and `import static a.b.C.*;` is
`Import("a.b.C", "*", "", 1, line)`. A `Ref` is a type name used in a declaration, a parameter, a generic argument,
`extends` or `implements`, a cast or a `new` (a type parameter is not one), a call or field chain whose head starts with
an upper-case letter (`Money.of`, `Status.OPEN`), or a plain call whose name a named static import binds; once per
`(name, scope)`, scoped to the enclosing definition (a constant's to its type). Annotations are not read.

Every walk keeps an explicit stack and never asks a node for its parent, and nothing raises on a strange tree. A record
that `graph_model.check_facts` would refuse is dropped and counted in one note per kind, and each list is cut to its cap
with a note, so the facts are always accepted.

The worker process imports this module, so it uses the standard library and `graph_model` only.
"""

from __future__ import annotations

from agentflow.graph_model import MAX_DEFS, MAX_IMPORTS, MAX_REFS, NAME_MAX, Def, Facts, Import, Ref, ident, module
from agentflow.graph_syntax_base import Base, cut_rows, field

TYPES = frozenset(("class_declaration", "interface_declaration", "enum_declaration", "record_declaration",
                   "annotation_type_declaration"))
_INTERFACES = frozenset(("interface_declaration", "annotation_type_declaration"))  # whose members are public
_ANNOTATIONS = frozenset(("marker_annotation", "annotation"))
_NO_ELIDE: dict[str, str] = {}
_COMMENTS = frozenset(("line_comment", "block_comment"))


def _upper(name: str) -> bool:
    return "A" <= name[:1] <= "Z"


class Walk(Base):
    """One Java file's walk."""

    def __init__(self, body: bytes, lang: str, lines: int) -> None:
        super().__init__(body, lang, lines)
        self.drops["packages"] = 0
        self.package = ""
        self.defs: list[tuple[int, Def]] = []  # (start byte, definition): sorted into document order at the end
        self.imports: list[Import] = []
        self.statics: set[str] = set()  # the names named static imports bind
        self.roots: list[tuple[object, str]] = []  # (node, scope) where the reference walk starts
        self.chains: dict[tuple[str, str], int] = {}
        self.type_params: set[str] = set()

    # --- the whole file ---

    def facts(self, root) -> Facts:
        types: list[tuple[object, object, str, bool, bool]] = []  # (node, the named node before it, prefix, ...)
        prev = None
        seen_package = False
        for stmt in root.named_children:
            kind = stmt.type
            if kind == "package_declaration" and not seen_package:
                seen_package = True
                self.package_declaration(stmt)
            elif kind == "import_declaration":
                self.import_declaration(stmt)
            elif kind in TYPES:
                types.append((stmt, prev, "", True, False))
            elif kind not in _COMMENTS:
                self.roots.append((stmt, ""))
            prev = stmt
        self.walk_types(types)
        self.walk_references()
        defs = self.unique_defs()
        refs = [Ref(name, line, scope) for (name, scope), line in self.chains.items()
                if name.split(".", 1)[0] not in self.type_params]
        refs.sort(key=lambda r: r.line)
        imports = sorted(self.imports, key=lambda i: i.line)
        notes = self.notes(root)
        defs = cut_rows(defs, MAX_DEFS, "definitions", notes)
        imports = cut_rows(imports, MAX_IMPORTS, "imports", notes)
        refs = cut_rows(refs, MAX_REFS, "references", notes)
        return Facts(lang=self.lang, defs=tuple(defs), imports=tuple(imports), refs=tuple(refs), package=self.package,
                     notes=tuple(notes))

    def unique_defs(self) -> list[Def]:
        """The definitions in document order, an overload's later ones left out."""
        self.defs.sort(key=lambda pair: pair[0])
        seen: set[str] = set()
        out: list[Def] = []
        for _, d in self.defs:
            if d.name not in seen:
                seen.add(d.name)
                out.append(d)
        return out

    # --- the package and imports ---

    def dotted(self, node) -> list[str] | None:
        """The parts of an `identifier` or `scoped_identifier` (`a.b.c`), or None when it is anything else."""
        parts: list[str] = []
        cur = node
        while cur is not None and cur.type == "scoped_identifier":
            name = field(cur, "name")
            if name is None or name.type != "identifier":
                return None
            parts.append(self.text(name))
            cur = field(cur, "scope")
        if cur is None or cur.type != "identifier":
            return None
        parts.append(self.text(cur))
        parts.reverse()
        return parts

    def name_of(self, node) -> list[str] | None:
        for child in node.named_children:
            if child.type in ("identifier", "scoped_identifier"):
                return self.dotted(child)
        return None

    def package_declaration(self, node) -> None:
        parts = self.name_of(node)
        name = ".".join(parts) if parts else ""
        if module(name) is None:
            self.drops["packages"] += 1
            return
        self.package = name

    def import_declaration(self, node) -> None:
        parts = self.name_of(node)
        static = any(child.type == "static" for child in node.children)
        star = any(child.type == "asterisk" for child in node.named_children)
        if not parts:
            self.drops["imports"] += 1
            return
        if star:
            mod, name, alias = ".".join(parts), "*", ""
        else:
            mod, name = ".".join(parts[:-1]), parts[-1]
            alias = name
        if module(mod) is None or (name != "*" and ident(name) is None):
            self.drops["imports"] += 1
            return
        if static and alias:
            self.statics.add(alias)
        self.imports.append(Import(mod, name, alias, 1 if static else 0, self.line(node.start_point[0])))

    # --- definitions ---

    def walk_types(self, types: list) -> None:
        """Each type declaration and its members, nested types included, with an explicit stack."""
        stack = list(reversed(types))
        while stack:
            node, prev, prefix, enclosing, in_interface = stack.pop()
            name_node = field(node, "name")
            qualified = prefix + (self.text(name_node) if name_node is not None else "")
            exported = enclosing and (in_interface or bool(self.keywords(node) & {"public", "protected"}))
            body = field(node, "body")
            scope = self.add(qualified, "class", node, node, prev, exported, body)
            for child in node.named_children:
                if child != body and child.type != "modifiers" and child != name_node:
                    self.roots.append((child, scope))
            if body is None:
                continue
            nested: list[tuple[object, object, str, bool, bool]] = []
            inner = (qualified + ".")[: NAME_MAX + 1]  # a name past NAME_MAX is refused anyway: the prefix stops growing
            self.members(body, scope, exported, node.type in _INTERFACES, inner, nested)
            stack.extend(reversed(nested))

    def members(self, body, scope: str, exported: bool, interface: bool, inner: str, nested: list) -> None:
        prev = None
        for member in body.named_children:
            kind = member.type
            if kind in TYPES:
                nested.append((member, prev, inner, exported, interface))
            elif kind == "enum_body_declarations":
                self.members(member, scope, exported, interface, inner, nested)
            elif kind == "method_declaration":
                self.method(member, prev, scope, exported, interface, inner)
            elif kind in ("field_declaration", "constant_declaration"):
                self.field_declaration(member, prev, scope, exported, interface, inner)
            elif kind not in _COMMENTS:
                self.roots.append((member, scope))
            prev = member

    def keywords(self, node) -> set[str]:
        """The keyword modifiers of a declaration (`public`, `static`, ...), annotations left out."""
        for child in node.children:
            if child.type == "modifiers":
                return {c.type for c in child.children if c.type not in _ANNOTATIONS}
        return set()

    def method(self, node, prev, scope: str, exported: bool, interface: bool, inner: str) -> None:
        keys = self.keywords(node)
        public = "private" not in keys if interface else bool(keys & {"public", "protected"})
        name_node = field(node, "name")
        body = field(node, "body")
        if body is None and node.child_count and node.children[-1].type == ";":
            body = node.children[-1]
        name = inner + self.text(name_node) if name_node is not None else ""
        added = self.add(name, "method", node, node, prev, exported and public, body)
        self.roots.append((node, added or scope))

    def field_declaration(self, node, prev, scope: str, exported: bool, interface: bool, inner: str) -> None:
        keys = self.keywords(node)
        self.roots.append((node, scope))
        if not interface and not {"static", "final"} <= keys:
            return
        public = interface or bool(keys & {"public", "protected"})
        first = True
        for decl in node.named_children:
            if decl.type != "variable_declarator":
                continue
            name_node = field(decl, "name")
            if name_node is not None:
                self.add(inner + self.text(name_node), "constant", decl, node if first else decl,
                         prev if first else None, exported and public, None)
            first = False

    def add(self, name: str, kind: str, node, outer, prev, exported: bool, body) -> str:
        """Record one definition; its name as a scope, or "" when the store would refuse it."""
        if ident(name) is None:
            self.drops["definitions"] += 1
            return ""
        line = self.line(outer.start_point[0])
        end = max(self.line(node.end_point[0]), line)
        signature = "" if kind == "constant" else self.signature(outer, body, cut=_ANNOTATIONS, elide=_NO_ELIDE)
        doc = self.doc_block(outer, prev)
        self.defs.append((outer.start_byte, Def(name, kind, line, end, signature, doc, exported)))
        return name

    # --- references ---

    def chain(self, node) -> tuple[list[str] | None, object]:
        """The parts of `a.b.c` when `node` is an identifier or a field chain of plain names (else None), and its base.

        The base is the first node under the chain that is not a `field_access`, so a walk that cannot use the chain
        goes on from there and never looks at the chain's inner links again: each link is read once.
        """
        parts: list[str] | None = []
        cur = node
        while cur is not None and cur.type == "field_access":
            name = field(cur, "field")
            if parts is not None and name is not None and name.type == "identifier":
                parts.append(self.text(name))
            else:
                parts = None
            cur = field(cur, "object")
        if parts is None or cur is None or cur.type != "identifier":
            return None, cur
        parts.append(self.text(cur))
        parts.reverse()
        return parts, cur

    def type_chain(self, node) -> tuple[list[str] | None, object]:
        """The parts of a qualified type `a.B.C` (else None), and the first node under it that is not one."""
        parts: list[str] | None = []
        cur = node
        while cur is not None and cur.type == "scoped_type_identifier":
            named = [c for c in cur.named_children if c.type not in _ANNOTATIONS]
            if parts is not None and len(named) == 2 and named[1].type == "type_identifier":
                parts.append(self.text(named[1]))
            else:
                parts = None
            cur = named[0] if named else None
        if parts is None or cur is None or cur.type != "type_identifier":
            return None, cur
        parts.append(self.text(cur))
        parts.reverse()
        return parts, cur

    def note(self, parts: list[str], node, scope: str) -> None:
        name = ".".join(parts)
        if ident(name) is None:
            self.drops["references"] += 1
            return
        key = (name, scope)
        line = self.line(node.start_point[0])
        if key not in self.chains or line < self.chains[key]:
            self.chains[key] = line

    def walk_references(self) -> None:
        """Every type name, upper-case chain and statically imported call under the roots, with their scopes."""
        stack = list(reversed(self.roots))
        while stack:
            node, scope = stack.pop()
            kind = node.type
            if kind in _ANNOTATIONS or kind in _COMMENTS:
                continue
            if kind == "type_identifier":
                self.note([self.text(node)], node, scope)
                continue
            if kind == "scoped_type_identifier":
                parts, base = self.type_chain(node)
                if parts is not None:
                    self.note(parts, node, scope)
                elif base is not None:
                    stack.append((base, scope))
                continue
            if kind == "field_access":
                parts, base = self.chain(node)
                if parts is not None:
                    if _upper(parts[0]):
                        self.note(parts, node, scope)
                elif base is not None:
                    stack.append((base, scope))
                continue
            skip: tuple = ()
            if kind == "type_parameter":
                names = [c for c in node.named_children if c.type == "type_identifier"]
                if names:
                    self.type_params.add(self.text(names[0]))
                    skip = (names[0],)
            elif kind == "method_invocation":
                obj, name = field(node, "object"), field(node, "name")
                skip = (obj, name)
                if name is not None and name.type == "identifier":
                    if obj is None:
                        if self.text(name) in self.statics:
                            self.note([self.text(name)], name, scope)
                    else:
                        parts, base = self.chain(obj)
                        if parts is not None:
                            if _upper(parts[0]):
                                self.note([*parts, self.text(name)], node, scope)
                        elif base is not None:
                            stack.append((base, scope))
                elif obj is not None:
                    stack.append((obj, scope))
            stack.extend((child, scope) for child in reversed(node.named_children) if child not in skip)
