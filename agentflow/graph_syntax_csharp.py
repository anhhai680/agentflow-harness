"""C# facts from tree-sitter: the namespace, definitions, usings and references, as `graph_model.Facts`.

`graph_syntax.extract` parses the file and hands the tree to `Walk`; only the parser worker runs it.

The rules. `class`, `struct`, `interface`, `record` (and `record struct`), `enum` and `delegate` declarations are
definitions of kind `class`, a nested one named `Outer.Inner` (generic parameters are not part of a name: `Repo<T>` is
`Repo`); methods are `Type.Method`, and operators `Type.op_Addition` (the names the compiler gives them). Constructors,
destructors, properties, events and indexers are not definitions. `const` and `static readonly` fields are `constant`
(`Type.NAME`), with no signature, so a literal's value never reaches the store. Overloads share one name and keep the
lowest line, and a `partial` type is simply defined in each file that declares it. `exported` means `public` or
`protected` (but not `private protected`) with every enclosing type exported; a member of an interface is public unless
`private`. `signature` is the first non-empty line of the declaration up to its body with every attribute, comment and
argument list left out (an attribute's or a primary constructor's base call's argument can be any literal) and each
parameter's default written `...`; `doc` is the first line
of the text inside `<summary>` of the `///` lines directly above, tags removed.

`package` is the namespace of the file's first type (block namespaces nest and join with `.`, a file-scoped one covers
the rest of the file), else the first namespace the file declares, and "" for none. A type in another namespace is still
a definition, and the file says so in a note: only the first namespace provides them.

Imports: `using A.B;` and `global using A.B;` are `Import("A.B", "*", "", 0, line)`, `using X = A.B.C;` is
`Import("A.B", "C", "X", 0, line)` and `using static A.B.C;` is `Import("A.B.C", "*", "", 1, line)`, in a namespace
block as well. A `Ref` is a type name in a declaration, a parameter, a generic argument, a base list (a primary
constructor's base call too), a constraint, a cast, `as`, a declaration pattern (`o is Bar b`; a plain `o is Bar` is not
read), `new`, `typeof` or `default` (a type parameter and `var` are not one), an attribute's name, a call or member
chain whose head starts with an upper-case letter (`Money.Of`, `Status.Open`), a call or conditional-access call whose
head is a lower-case identifier, `this` or `base` (`_orders.Place`, `this.Save`, `x?.Save()` read as `x.Save`) and a
plain call (`Save()`, `nameof` excepted); once per `(name, scope)`, scoped to the enclosing definition (a constant's to
its type). An attribute's arguments are never read.

`Ref.how` says why a name is referenced, and a name used in several ways keeps the strongest (`graph_bind.merge_how`):
`inherit` (a base list entry, a primary constructor's base call; its generic arguments are `type`), `construct`
(`new T(...)`), `call` (the function of an invocation), `decorate` (an attribute's name) and `type` (any other type
position); an upper-case chain that is not invoked says nothing (`""`).

`Bind`s say what a name was declared as: a field or property with a written type is `field` (owner the type), a method's
or operator's parameter is `param` (owner the method), a constructor's or primary constructor's parameter is `param`
(owner the type), and a local with a written type, or `var x = new T(...)`, is `local` (owner the enclosing
definition). `type` is the head of a `generic_name` or `qualified_name` with a nullable `?` removed, and `args` its
generic arguments that are plain or qualified names, at most `BIND_ARGS_MAX`. `var` from anything but `new`, and array,
tuple, pointer, `dynamic`, `object` and predefined types, give none; C# has no `return` binds.

A lambda passed as the second argument of a minimal API's `MapGet`, `MapPost`, `MapPut`, `MapDelete` or `MapPatch`, or
as the third of `MapMethods`, is a definition of kind `function` named `graph_http.inline_handler(scope, line)`; its
body's references and its parameters' binds are scoped to it.

Every walk keeps an explicit stack and never asks a node for its parent, and nothing raises on a strange tree. A record
that `graph_model.check_facts` would refuse is dropped and counted in one note per kind, and each list is cut to its cap
with a note, so the facts are always accepted.

It also reads ASP.NET Core routes, `HttpClient` and `HttpRequestMessage` calls and Refit interfaces
(`graph_http_csharp`, over the same tree, which the attribute rules above do not touch), and MVC's convention routes,
conventional actions and `View()` calls (`graph_pages_csharp`, the same way), and dependency injection registrations,
mediator handlers and EF Core entity sets as `Wire`s (`graph_bind_csharp`, the same way; its names come from the
tables of `graph_bind`). The view wires come first, and the file's wires are cut to `MAX_WIRES` with a note.

The worker process imports this module, so it uses the standard library and `graph_model` only.
"""

from __future__ import annotations

from agentflow.graph_bind_csharp import is_snapshot
from agentflow.graph_bind_csharp import read as read_bind
from agentflow.graph_http import inline_handler
from agentflow.graph_http_csharp import read as read_http
from agentflow.graph_msg_csharp import read as read_messages
from agentflow.graph_pages_csharp import conventional
from agentflow.graph_pages_csharp import read as read_pages
from agentflow.graph_model import (
    BIND_ARGS_MAX,
    DOC_MAX,
    MAX_BINDS,
    MAX_DEFS,
    MAX_IMPORTS,
    MAX_NOTES,
    MAX_REFS,
    MAX_WIRES,
    NAME_MAX,
    Bind,
    Def,
    Facts,
    Import,
    Ref,
    ident,
    module,
    text,
)
from agentflow.graph_schema import snapshot
from agentflow.graph_syntax_base import Base, cut_rows, field

TYPES = frozenset(("class_declaration", "struct_declaration", "interface_declaration", "record_declaration",
                   "record_struct_declaration", "enum_declaration", "delegate_declaration"))
_COMMENTS = frozenset(("comment",))
_HEADS = frozenset(("identifier", "this", "base", "this_expression", "base_expression"))  # what a call chain may start at
_LOCALS = frozenset(("local_declaration_statement", "for_statement", "using_statement"))  # they hold a declaration
_HANDLER_ARG = {"MapGet": 1, "MapPost": 1, "MapPut": 1, "MapDelete": 1, "MapPatch": 1, "MapMethods": 2}
_NOT_CALLS = frozenset(("nameof",))
_CUT = frozenset(("attribute_list", "comment", "argument_list"))  # before a body, an argument list is a base call's
_ELIDE = {"parameter": "="}  # a parameter's default value follows its `=`
_NAMES = frozenset(("identifier", "qualified_name", "alias_qualified_name"))
_NOT_TYPES = frozenset(("var", "dynamic", "nint", "nuint"))
_DOC_LINES = 100
_DOC_SCAN = 4000

# node type -> the fields that hold a type
_TYPE_FIELDS = {
    "parameter": ("type",), "variable_declaration": ("type",), "cast_expression": ("type",),
    "typeof_expression": ("type",), "sizeof_expression": ("type",), "default_expression": ("type",),
    "object_creation_expression": ("type",), "array_creation_expression": ("type",), "method_declaration": ("returns",),
    "local_function_statement": ("type",), "property_declaration": ("type",), "indexer_declaration": ("type",),
    "event_declaration": ("type",), "operator_declaration": ("type",), "conversion_operator_declaration": ("type",),
    "delegate_declaration": ("type",), "type_parameter_constraint": ("type",), "foreach_statement": ("type",),
    "catch_declaration": ("type",), "declaration_pattern": ("type",), "as_expression": ("right",),
    "array_type": ("type",), "tuple_element": ("type",), "primary_constructor_base_type": ("type",),
}
# node types whose every named child is a type, but for an argument list (a base class's constructor arguments)
_TYPED_ALL = frozenset(("base_list", "type_argument_list", "tuple_type", "nullable_type", "pointer_type", "ref_type"))
# the glitch the grammar has for `params T[] name`: the type sits straight under the parameter list
_UNDER_PARAMETERS = frozenset(("array_type", "generic_name", "qualified_name", "nullable_type"))

_BINARY = {
    "+": "op_Addition", "-": "op_Subtraction", "*": "op_Multiply", "/": "op_Division", "%": "op_Modulus",
    "&": "op_BitwiseAnd", "|": "op_BitwiseOr", "^": "op_ExclusiveOr", "<<": "op_LeftShift", ">>": "op_RightShift",
    ">>>": "op_UnsignedRightShift", "==": "op_Equality", "!=": "op_Inequality", "<": "op_LessThan",
    ">": "op_GreaterThan", "<=": "op_LessThanOrEqual", ">=": "op_GreaterThanOrEqual"}
_UNARY = {
    "+": "op_UnaryPlus", "-": "op_UnaryNegation", "!": "op_LogicalNot", "~": "op_OnesComplement",
    "++": "op_Increment", "--": "op_Decrement", "true": "op_True", "false": "op_False"}


def _upper(name: str) -> bool:
    return "A" <= name[:1] <= "Z"


def _public(keys: set[str]) -> bool:
    return "public" in keys or ("protected" in keys and "private" not in keys)


def _summary(raw: str) -> str:
    """The first line of the text inside `<summary>` in the doc comment text `raw`, tags removed; "" when there is none."""
    raw = raw[:_DOC_SCAN]
    start = raw.find("<summary>")
    if start < 0:
        return ""
    start += len("<summary>")
    end = raw.find("</summary>", start)
    body = raw[start : end if end >= 0 else len(raw)]
    parts: list[str] = []
    at = 0
    while True:  # each `<` is looked at once and each `>` is searched for once: linear in the text
        lt = body.find("<", at)
        if lt < 0:
            parts.append(body[at:])
            break
        parts.append(body[at:lt])
        gt = body.find(">", lt)
        if gt < 0:
            break
        at = gt + 1
    for row in "".join(parts).split("\n"):
        row = row.strip()
        if row:
            return text(row, DOC_MAX)
    return ""


class Walk(Base):
    """One C# file's walk."""

    def __init__(self, body: bytes, lang: str, lines: int) -> None:
        super().__init__(body, lang, lines)
        self.drops["packages"] = 0
        self.drops["binds"] = 0
        self.binds: list[Bind] = []
        self.handlers: dict[int, str] = {}  # start byte of an inline handler's lambda -> the definition it is
        self.defs: list[tuple[int, Def]] = []  # (start byte, definition): sorted into document order at the end
        self.imports: list[Import] = []
        self.roots: list[tuple[object, str]] = []  # (node, scope) where the reference walk starts
        self.types: list[tuple[object, str, str, bool, bool]] = []  # (node, doc, prefix, enclosing exported, in interface)
        self.type_ns: list[tuple[int, str]] = []  # (start byte, namespace) of each type that is not nested
        self.first_ns: list[tuple[int, str]] = []  # (start byte, namespace) of each namespace declaration
        self.params: dict[str, set[str]] = {}  # scope -> the type parameters it declares

    # --- the whole file ---

    def facts(self, root, path: str = "") -> Facts:
        self.scan(root)
        self.walk_types()
        self.walk_references()
        defs = self.unique_defs()
        refs = [Ref(name, line, scope, self.hows.get((name, scope), ""))
                for (name, scope), line in self.chains.items() if not self.is_param(name, scope)]
        refs.sort(key=lambda r: r.line)
        imports = sorted(self.imports, key=lambda i: i.line)
        binds = sorted(self.binds, key=lambda b: b.line)  # a stable sort: document order, members before locals
        package, extra = self.package()
        notes = self.notes(root) + extra
        defs = cut_rows(defs, MAX_DEFS, "definitions", notes)
        imports = cut_rows(imports, MAX_IMPORTS, "imports", notes)
        refs = cut_rows(refs, MAX_REFS, "references", notes)
        binds = cut_rows(binds, MAX_BINDS, "binds", notes)
        http = read_http(self, root, imports, conventional)
        messages = read_messages(self, root, imports)  # merged before `notes`, which cuts the routes and calls once
        http.routes.extend(messages.routes)
        http.calls.extend(messages.calls)
        for name, count in messages.skipped.items():
            http.skipped[name] = http.skipped.get(name, 0) + count
        notes.extend(http.notes())
        mvc = read_pages(self, root)
        notes.extend(mvc.notes())
        bound, dropped = read_bind(self, root)
        notes.extend(f"{name}: {n}" for name, n in dropped.items())
        wires = cut_rows(mvc.wires + bound, MAX_WIRES, "wires", notes)  # the views first, then the bindings
        tables: tuple = ()
        fks: tuple = ()
        if is_snapshot(self, root, path):  # only an EF Core model snapshot is read for tables, and by the schema reader
            snap = snapshot(self.body.decode("utf-8", "replace"))
            tables, fks = snap.tables, snap.fks
            notes = (notes + list(snap.notes))[:MAX_NOTES]
        return Facts(lang=self.lang, defs=tuple(defs), imports=tuple(imports), refs=tuple(refs), package=package,
                     notes=tuple(notes), routes=tuple(http.routes), calls=tuple(http.calls), binds=tuple(binds),
                     wires=tuple(wires), conventions=tuple(mvc.conventions), actions=tuple(mvc.actions), tables=tables, fks=fks,
                     consts=tuple(http.consts), wrappers=tuple(http.wrappers), sites=tuple(http.sites))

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

    def package(self) -> tuple[str, list[str]]:
        """The file's namespace for the store, and the note when its types are not all in it."""
        extra: list[str] = []
        if self.type_ns:
            name = min(self.type_ns)[1]
            if any(ns != name for _, ns in self.type_ns):
                extra.append(f"types in more than one namespace: only {name or 'the global namespace'} provides them")
        elif self.first_ns:
            name = min(self.first_ns)[1]
        else:
            return "", extra
        if name and ident(name) is None:
            self.drops["packages"] += 1
            name = ""
        return name, extra

    def is_param(self, name: str, scope: str) -> bool:
        """Whether `name` is a type parameter that `scope` or a scope around it declares."""
        if not self.params:
            return False
        head = name.split(".", 1)[0]
        while scope:
            if head in self.params.get(scope, ()):
                return True
            scope = scope.rpartition(".")[0]
        return False

    # --- namespaces and usings ---

    def dotted(self, node) -> list[str] | None:
        """The parts of an `identifier` or `qualified_name` (`a.b.c`), or None when it is anything else."""
        parts: list[str] = []
        cur = node
        while cur is not None and cur.type == "qualified_name":
            name = field(cur, "name")
            if name is None or name.type != "identifier":
                return None
            parts.append(self.text(name))
            cur = field(cur, "qualifier")
        if cur is None or cur.type != "identifier":
            return None
        parts.append(self.text(cur))
        parts.reverse()
        return parts

    def namespace(self, outer: str, node) -> str:
        """`outer` and the name of the namespace declaration `node`, joined with a dot (stopped past `NAME_MAX`)."""
        name = field(node, "name")
        parts = self.dotted(name) if name is not None else None
        inner = ".".join(parts) if parts else (self.text(name) if name is not None else "")
        return ((outer + "." + inner) if outer else inner)[: NAME_MAX + 1]

    def scan(self, root) -> None:
        """The usings, namespaces and top-level types of the file, with an explicit stack of containers."""
        stack = [(root, "")]
        while stack:
            node, ns = stack.pop()
            pending: list = []
            for stmt in node.named_children:
                kind = stmt.type
                if kind in _COMMENTS:
                    pending.append(stmt)
                    continue
                if kind == "using_directive":
                    self.using(stmt)
                elif kind == "namespace_declaration":
                    inner = self.namespace(ns, stmt)
                    self.first_ns.append((stmt.start_byte, inner))
                    body = field(stmt, "body")
                    if body is not None:
                        stack.append((body, inner))
                elif kind == "file_scoped_namespace_declaration":
                    ns = self.namespace(ns, stmt)
                    self.first_ns.append((stmt.start_byte, ns))
                    stack.append((stmt, ns))  # in case a grammar nests the types under it
                elif kind in TYPES:
                    self.types.append((stmt, self.doc(stmt, pending), "", True, False))
                    self.type_ns.append((stmt.start_byte, ns))
                elif kind not in _NAMES:
                    self.roots.append((stmt, ""))
                pending = []

    def using(self, node) -> None:
        static = any(child.type == "static" for child in node.children)
        alias = field(node, "name")
        target = next((c for c in node.named_children if c != alias and c.type not in _COMMENTS), None)
        parts = self.dotted(target) if target is not None else None
        if not parts:
            self.drops["imports"] += 1
            return
        if alias is not None:
            if len(parts) < 2:
                self.drops["imports"] += 1
                return
            mod, name, bound = ".".join(parts[:-1]), parts[-1], self.text(alias)
        else:
            mod, name, bound = ".".join(parts), "*", ""
        if module(mod) is None or ident(mod) is None or (name != "*" and ident(name) is None) \
                or (bound and ident(bound) is None):
            self.drops["imports"] += 1
            return
        self.imports.append(Import(mod, name, bound, 1 if static and alias is None else 0, self.line(node.start_point[0])))

    # --- definitions ---

    def doc(self, outer, pending: list) -> str:
        """The summary of the `///` comments (the nodes in `pending`, in order) that end right above `outer`."""
        expect = outer.start_point[0]
        rows: list[str] = []
        for comment in reversed(pending):
            if comment.end_point[0] < expect - 1 or len(rows) >= _DOC_LINES:
                break
            raw = self.text(comment)
            if not raw.startswith("///") or raw.startswith("////"):
                break
            rows.append(raw[3:])
            expect = comment.start_point[0]
        rows.reverse()
        return _summary("\n".join(rows)) if rows else ""

    def keywords(self, node) -> set[str]:
        """The modifiers of a declaration (`public`, `static`, ...), attributes left out."""
        return {self.text(child).strip() for child in node.children if child.type == "modifier"}

    def stop(self, node):
        """The node a signature stops before: the body, or the `;` that ends a declaration with none."""
        body = field(node, "body")
        if body is None and node.child_count and node.children[-1].type == ";":
            body = node.children[-1]
        return body

    def walk_types(self) -> None:
        """Each type declaration and its members, nested types included, with an explicit stack."""
        stack = list(reversed(self.types))
        while stack:
            node, doc, prefix, enclosing, in_interface = stack.pop()
            name_node = field(node, "name")
            qualified = prefix + (self.text(name_node) if name_node is not None else "")
            exported = enclosing and (in_interface or _public(self.keywords(node)))
            body = field(node, "body")
            scope = self.add(qualified, "class", node, node, doc, exported, self.stop(node))
            self.declare(scope, node)
            if node.type == "delegate_declaration":  # no body, and its return type is a field of its own: walk it whole
                self.roots.append((node, scope))
            else:
                for child in node.named_children:
                    if child != body and child.type != "modifier" and child != name_node:
                        self.roots.append((child, scope))
                        if scope and child.type == "parameter_list":  # a primary constructor's parameters
                            self.param_binds(child, scope)
            if body is None:
                continue
            nested: list[tuple[object, str, str, bool, bool]] = []
            inner = (qualified + ".")[: NAME_MAX + 1]  # a name past NAME_MAX is refused anyway: the prefix stops growing
            self.members(body, scope, exported, node.type == "interface_declaration", inner, nested)
            stack.extend(reversed(nested))

    def members(self, body, scope: str, exported: bool, interface: bool, inner: str, nested: list) -> None:
        pending: list = []
        for member in body.named_children:
            kind = member.type
            if kind in _COMMENTS:
                pending.append(member)
                continue
            if kind in TYPES:
                nested.append((member, self.doc(member, pending), inner, exported, interface))
            elif kind == "method_declaration":
                self.method(member, self.doc(member, pending), scope, exported, interface, inner)
            elif kind in ("operator_declaration", "conversion_operator_declaration"):
                self.operator(member, self.doc(member, pending), scope, exported, interface, inner)
            elif kind == "field_declaration":
                self.field_declaration(member, self.doc(member, pending), scope, exported, interface, inner)
            else:
                if scope and kind == "property_declaration":
                    self.add_bind(scope, field(member, "name"), field(member, "type"), "field")
                elif scope and kind == "constructor_declaration":
                    self.param_binds(field(member, "parameters"), scope)
                self.roots.append((member, scope))
            pending = []

    def visible(self, keys: set[str], interface: bool) -> bool:
        return "private" not in keys if interface else _public(keys)

    def method(self, node, doc: str, scope: str, exported: bool, interface: bool, inner: str) -> None:
        name_node = field(node, "name")
        name = inner + self.text(name_node) if name_node is not None else ""
        added = self.add(name, "method", node, node, doc, exported and self.visible(self.keywords(node), interface),
                         self.stop(node))
        self.declare(added, node)
        if added:
            self.param_binds(field(node, "parameters"), added)
        self.roots.append((node, added or scope))

    def operator(self, node, doc: str, scope: str, exported: bool, interface: bool, inner: str) -> None:
        if node.type == "conversion_operator_declaration":
            name = "op_Implicit" if any(child.type == "implicit" for child in node.children) else "op_Explicit"
        else:
            symbol = field(node, "operator")
            params = field(node, "parameters")
            unary = params is not None and sum(1 for p in params.named_children if p.type == "parameter") == 1
            name = (_UNARY if unary else _BINARY).get(self.text(symbol) if symbol is not None else "", "")
        added = ""
        if name:
            added = self.add(inner + name, "method", node, node, doc, exported and self.visible(self.keywords(node), interface),
                             self.stop(node))
        else:
            self.drops["definitions"] += 1
        if added:
            self.param_binds(field(node, "parameters"), added)
        self.roots.append((node, added or scope))

    def field_declaration(self, node, doc: str, scope: str, exported: bool, interface: bool, inner: str) -> None:
        keys = self.keywords(node)
        self.roots.append((node, scope))
        if scope:
            for var in node.named_children:
                if var.type == "variable_declaration":
                    self.declarators(var, scope, "field")
        if "const" not in keys and not {"static", "readonly"} <= keys:
            return
        visible = exported and self.visible(keys, interface)
        first = True
        for var in node.named_children:
            if var.type != "variable_declaration":
                continue
            for decl in var.named_children:
                if decl.type != "variable_declarator":
                    continue
                name_node = field(decl, "name")
                if name_node is not None:
                    self.add(inner + self.text(name_node), "constant", decl, node if first else decl,
                             doc if first else "", visible, None)
                first = False

    def declare(self, scope: str, node) -> None:
        """Remember the type parameters `node` declares, so a reference to one names no type."""
        if not scope:
            return
        for params in node.named_children:
            if params.type != "type_parameter_list":  # a field on a method, a plain child on a type
                continue
            for param in params.named_children:
                name = field(param, "name") if param.type == "type_parameter" else None
                if name is not None:
                    self.params.setdefault(scope, set()).add(self.text(name))

    def add(self, name: str, kind: str, node, outer, doc: str, exported: bool, body) -> str:
        """Record one definition; its name as a scope, or "" when the store would refuse it."""
        if ident(name) is None:
            self.drops["definitions"] += 1
            return ""
        line = self.line(outer.start_point[0])
        end = max(self.line(node.end_point[0]), line)
        signature = "" if kind == "constant" else self.signature(outer, body, cut=_CUT, elide=_ELIDE)
        self.defs.append((outer.start_byte, Def(name, kind, line, end, signature, doc, exported)))
        return name

    def elided(self, node, name: str):
        """A parameter's default value: the named child after its `=`."""
        after = False
        for child in node.children:
            if after and child.is_named:
                return child
            after = child.type == "="
        return None

    # --- binds ---

    def generic_head(self, node):
        """The identifier of a `generic_name`, or None."""
        return next((child for child in node.named_children if child.type == "identifier"), None)

    def type_args(self, node) -> tuple[str, ...]:
        """The generic arguments of the `generic_name` `node` that are plain or qualified names, at most `BIND_ARGS_MAX`."""
        out: list[str] = []
        for lst in node.named_children:
            if lst.type != "type_argument_list":
                continue
            for arg in lst.named_children:
                if len(out) >= BIND_ARGS_MAX:
                    return tuple(out)
                parts = self.dotted(arg) if arg.type in ("identifier", "qualified_name") else None
                name = ".".join(parts) if parts else ""
                if ident(name) is not None:
                    out.append(name)
        return tuple(out)

    def type_of(self, node) -> tuple[str, tuple[str, ...]] | None:
        """The declared type written at `node` and its generic arguments, or None for a shape that gives no `Bind`: a
        predefined, array, tuple or pointer type, `dynamic`, or anything that is not a plain, generic or qualified name.
        A nullable `?` is removed."""
        while node is not None and node.type == "nullable_type":
            inner = field(node, "type")
            node = inner if inner is not None else next(iter(node.named_children), None)
        if node is None:
            return None
        if node.type == "identifier":
            name = self.text(node)
            return None if name in _NOT_TYPES else (name, ())
        if node.type == "generic_name":
            head = self.generic_head(node)
            return (self.text(head), self.type_args(node)) if head is not None else None
        if node.type != "qualified_name":
            return None
        parts: list[str] = []
        args: tuple[str, ...] = ()
        cur = node
        while cur is not None and cur.type == "qualified_name":
            name = field(cur, "name")
            if name is not None and name.type == "generic_name" and not parts:  # only the last link may be generic
                head = self.generic_head(name)
                name, args = head, self.type_args(name)
            if name is None or name.type != "identifier":
                return None
            parts.append(self.text(name))
            cur = field(cur, "qualifier")
        if cur is None or cur.type != "identifier":
            return None
        parts.append(self.text(cur))
        parts.reverse()
        return ".".join(parts), args

    def name_text(self, node) -> str:
        """A name's text without the `@` of a verbatim identifier: `@event` is the name `event`."""
        name = self.text(node)
        return name[1:] if name.startswith("@") else name

    def add_bind(self, owner: str, name_node, type_node, how: str) -> None:
        """Record that `name_node` is declared with the type written at `type_node`, when that type gives a `Bind`."""
        if name_node is None or type_node is None:
            return
        got = self.type_of(type_node)
        if got is None:
            return
        name = self.name_text(name_node)
        if ident(got[0]) is None or ident(name) is None or "." in name:
            self.drops["binds"] += 1
            return
        self.binds.append(Bind(owner, name, got[0], got[1], how, self.line(name_node.start_point[0])))

    def param_binds(self, params, owner: str) -> None:
        """A bind for each typed parameter of the `parameter_list` `params`."""
        if params is None or params.type != "parameter_list":
            return
        for param in params.named_children:
            if param.type == "parameter":
                self.add_bind(owner, field(param, "name"), field(param, "type"), "param")

    def declarators(self, decl, owner: str, how: str) -> None:
        """A bind for each name the `variable_declaration` `decl` declares: with the type it writes, or, for `var`, the
        type of the `new T(...)` it is set to (and nothing for `var` set to anything else)."""
        typ = field(decl, "type")
        implicit = typ is None or typ.type == "implicit_type"
        for item in decl.named_children:
            if item.type != "variable_declarator":
                continue
            name = field(item, "name")
            if not implicit:
                self.add_bind(owner, name, typ, how)
                continue
            made = next((c for c in item.named_children if c != name and c.type == "object_creation_expression"), None)
            if made is not None:
                self.add_bind(owner, name, field(made, "type"), how)

    def handler_def(self, call, fn, scope: str) -> None:
        """Make a definition of a lambda written inline as a minimal API route's handler: the second argument of
        `app.MapGet(...)` and its kin, the third of `MapMethods`. Its parameters bind to it, and the walk reaches its
        body with its name as the scope (`self.handlers`)."""
        name = field(fn, "name") if fn is not None and fn.type == "member_access_expression" else None
        index = _HANDLER_ARG.get(self.text(name)) if name is not None and name.type == "identifier" else None
        args = field(call, "arguments")
        if index is None or args is None:
            return
        given = [arg for arg in args.named_children if arg.type == "argument"]
        if len(given) <= index or not given[index].named_children:
            return
        lam = given[index].named_children[-1]
        if lam.type != "lambda_expression":
            return
        named = inline_handler(scope, self.line(lam.start_point[0]))
        if not named or self.add(named, "function", lam, lam, "", False, field(lam, "body")) != named:
            return
        self.handlers[lam.start_byte] = named
        self.param_binds(field(lam, "parameters"), named)

    # --- references ---

    def type_head(self, node, stack: list, scope: str) -> object:
        """The identifier of a `generic_name`; its type arguments go on the stack."""
        head = None
        for child in node.named_children:
            if head is None and child.type == "identifier":
                head = child
            elif child.type == "type_argument_list":
                stack.append((child, scope, False, ""))
        return head

    def qualified(self, node, scope: str, stack: list, how: str) -> None:
        """A qualified type `a.B.C`: one reference, or the node it hangs from when its links are not plain names."""
        parts: list[str] | None = []
        cur = node
        while cur is not None and cur.type == "qualified_name":
            name = field(cur, "name")
            if name is not None and name.type == "generic_name":
                name = self.type_head(name, stack, scope)
            if parts is not None and name is not None and name.type == "identifier":
                parts.append(self.text(name))
            else:
                parts = None
            cur = field(cur, "qualifier")
        if parts is not None and cur is not None and cur.type == "identifier":
            parts.append(self.text(cur))
            parts.reverse()
            self.note(parts, node, scope, how)
        elif cur is not None:
            stack.append((cur, scope, True, "type"))

    def member_chain(self, node, scope: str, stack: list, call: bool) -> None:
        """`a.B.c` when `node` is a chain of plain names: a call's (`call`: its head is any identifier, `this` or `base`,
        and `x?.y()` reads as `x.y()`), or else one with an upper-case head. What the chain hangs from, when it is not
        a plain name, is walked."""
        parts: list[str] | None = []
        cur = node
        while cur is not None:
            if cur.type == "member_access_expression":
                name, nxt = field(cur, "name"), field(cur, "expression")
            elif call and cur.type == "conditional_access_expression":
                nxt = field(cur, "condition")
                binding = next((c for c in cur.named_children if c.type == "member_binding_expression"), None)
                name = field(binding, "name") if binding is not None else None
                if binding is None:  # `a?[i]`: what it indexes with is walked on its own
                    parts = None
                    stack.extend((c, scope, False, "") for c in cur.named_children if c != nxt)
            else:
                break
            if name is not None and name.type == "generic_name":
                name = self.type_head(name, stack, scope)
            if parts is not None and name is not None and name.type == "identifier":
                parts.append(self.name_text(name))
            else:
                parts = None
            cur = nxt
        if parts is not None and cur is not None and cur.type in _HEADS:
            parts.append(self.name_text(cur))
            parts.reverse()
            if call or _upper(parts[0]):
                self.note(parts, node, scope, "call" if call else "")
        elif cur is not None:
            stack.append((cur, scope, False, ""))

    def walk_references(self) -> None:
        """Every type name, attribute name, call, upper-case chain and typed declaration under the roots, with their scopes.

        A stack item is `(node, scope, typed, how)`: `typed` when the node is a type position, and `how` the label of the
        name it holds (`""` when the walk below it decides, as it does for a type).
        """
        stack = [(node, scope, False, "") for node, scope in reversed(self.roots)]
        while stack:
            node, scope, typed, how = stack.pop()
            kind = node.type
            if kind == "comment":
                continue
            if kind == "attribute_list":  # an attribute's name is read, its arguments never
                for attr in reversed(node.named_children):
                    name = field(attr, "name") if attr.type == "attribute" else None
                    if name is not None:
                        stack.append((name, scope, True, "decorate"))
                continue
            label = how or ("type" if typed else "")
            if kind == "identifier":
                name = self.text(node)
                if how == "call":
                    if name not in _NOT_CALLS:
                        self.note([name], node, scope, "call")
                elif typed and name not in _NOT_TYPES:
                    self.note([name], node, scope, label)
                continue
            if kind == "generic_name":
                head = self.type_head(node, stack, scope)
                if head is not None and (typed or how == "call" or _upper(self.text(head))):
                    self.note([self.text(head)], head, scope, label)
                continue
            if kind == "qualified_name" and typed:
                self.qualified(node, scope, stack, label)
                continue
            if kind == "alias_qualified_name":
                name = field(node, "name")
                if name is not None:
                    stack.append((name, scope, typed, how))
                continue
            if kind == "member_access_expression" or (kind == "conditional_access_expression" and how == "call"):
                self.member_chain(node, scope, stack, how == "call")
                continue
            if kind == "lambda_expression":
                scope = self.handlers.pop(node.start_byte, scope)
            fn = None
            if kind == "invocation_expression":
                fn = field(node, "function")
                self.handler_def(node, fn, scope)
            elif kind in _LOCALS:
                for decl in node.named_children:
                    if decl.type == "variable_declaration":
                        self.declarators(decl, scope, "local")
            fields = _TYPE_FIELDS.get(kind)
            marked = tuple(n for n in (field(node, f) for f in fields) if n is not None) if fields else ()
            every = kind in _TYPED_ALL
            marked_how = "construct" if kind == "object_creation_expression" else \
                "inherit" if kind == "primary_constructor_base_type" else "type"
            every_how = "inherit" if kind == "base_list" else "type"
            for child in reversed(node.named_children):
                if fn is not None and child == fn:
                    stack.append((child, scope, False, "call"))
                elif child in marked:
                    stack.append((child, scope, True, marked_how))
                elif every and child.type != "argument_list":
                    stack.append((child, scope, True, every_how))
                elif kind == "parameter_list" and child.type in _UNDER_PARAMETERS:
                    stack.append((child, scope, True, "type"))
                else:
                    stack.append((child, scope, False, ""))
