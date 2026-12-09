"""TypeScript, TSX, JavaScript, Java, C# and Go facts from tree-sitter: definitions, imports and references, as
`graph_model.Facts`.

Only the parser worker imports this module, and `tree_sitter` is imported lazily, the first time `available` or
`extract` asks for a grammar: the engine never loads it. Under `uv run --locked --script` the worker has the exact
`PINS` its header names and its hash lock holds; under `python -I -S` (the stdlib mode) the import fails, `available`
is `{}` and `extract` gives the note `no_grammar`. A grammar is offered only when the installed distribution is the
pinned version, its language loads and a walker for it exists (`_WALKERS`): a grammar pinned before its walker is
written is not offered, so the worker reads that language coarsely.

`extract` decodes the bytes as strict UTF-8 (a byte order mark is allowed) and hands them to tree-sitter. It never
compiles, executes or evaluates anything, and it never raises: a file that does not decode gives
`empty(lang, <the error's class name>)`, and a tree with errors still gives what was found, with the note
`syntax_error`. Every walk keeps an explicit stack and reads each node a constant number of times (it never asks
the tree for a parent, which costs the node's depth), so a deep or long tree costs linear time and not a crash.

The JavaScript rules (`_Walk`; Java's and C#'s are `graph_syntax_java`'s and `graph_syntax_csharp`'s, and the helpers all use `graph_syntax_base`'s).
Top-level `function`, `class`, `interface`, `type` and `enum` declarations are definitions (`function`, or
`class` for the other four), as is a `const` or `let` bound to an arrow function or function expression (`function`)
and any other top-level `const NAME` but a `require` (`constant`, with no signature, so a literal's value never reaches the store). A
class's methods are `Class.method`. `exported` means declared under `export` (`export default` included, named
`default` when anonymous), named in a local `export { ... }`, or named by `module.exports` / `exports.x`; a method is
exported with its class unless it is `private` or `#private`. `signature` is the first line of the declaration up to
its body, with each parameter's `= initialiser` written `= ...` (a default can hold a secret); `doc` is the first line of a `/** ... */` comment directly above. Imports are one `Import` per binding of
`import`, `export ... from`, `import x = require(...)`, `require(...)` and `import(...)`, with `module` the specifier
as written and `level` 0; a binding-less import has name and alias "". A `Ref` is a call or member chain whose first
part is an import binding or a top-level definition, once per `(name, scope)`, scoped to the enclosing definition, and
its `how` says why the name is there: `call` (a call's function), `construct` (`new X`), `decorate`, `inherit` (each name
in `extends` and `implements`) or `render` (a JSX tag that is an upper-case name or a member chain); anything else is "".
A name that is constructed, inherited, decorated or rendered is kept whatever its first part is. So is a receiver call, an
invoked chain whose first part is `this` or `super`, or a typed parameter or local in sight, or (in `javascript` only,
the fallback's input) any lower-case name that is not one of `GLOBAL_RECEIVERS`; `?.`, a trailing `!` and `await` are
read through. A class field that holds an arrow function or a function expression is a method (`Class.name`).
A `Bind` says what type a name was declared with: a TypeScript class field with an annotation or a constructor parameter
with a modifier (`how` `field`, owned by the class), `this.x = new T(...)` in a method (`field`, either language), a
parameter with an annotation (`param`, owned by the function) and `const x: T = ...` or `const x = new T(...)` (`local`,
owned by the enclosing definition, or "" at the top level). `T | null`, `T | undefined` give `T`; any other union, an array,
tuple, function, object, `any`, `unknown` or primitive type gives none, and there are no `return` binds. `_Walk.default_name`
is what an `export default` names (a declaration's own name, a local identifier's definition, "default", or "").

A record that `graph_model.check_facts` would refuse is dropped and counted in one note per kind, and each list is cut
to its cap with a note, so the facts are always accepted.

It also reads NestJS, Express, Fastify and Koa routes and `fetch`, axios, ky, Angular and supertest calls
(`graph_http_script`, over the same tree). A function a route call registers inline (`app.post("/", (req, res) => {})`) is
a definition `<scope>.$handler_<line>` (`graph_http.inline_handler`), and its references and binds are scoped to it.
It reads screens too (`graph_screens`): Next.js pages from the file's path, and React Router, Angular and Vue route
tables, each a `screen` route whose handler is the component's name.
It reads NestJS providers, `@nestjs/cqrs` handlers and TypeORM, Mongoose and Sequelize entities as `Wire`s
(`graph_bind_script`, gated by the file's imports, and cut to `MAX_WIRES` with a note).

The worker process imports this module, so it uses the standard library and `graph_model` only.
"""

from __future__ import annotations

import codecs
import dataclasses

from agentflow.graph_model import (
    BIND_ARGS_MAX,
    EXTRACTOR_VERSIONS,
    MAX_BINDS,
    MAX_DEFS,
    MAX_IMPORTS,
    MAX_REFS,
    MAX_WIRES,
    STATES_MAX,
    Bind,
    Def,
    Facts,
    Import,
    Ref,
    empty,
    ident,
    specifier,
)
from agentflow import graph_syntax_csharp, graph_syntax_go, graph_syntax_java
from agentflow.graph_bind_script import read as read_wires
from agentflow.graph_bind_script import states as read_states
from agentflow.graph_http import inline_handler
from agentflow.graph_http_script import RouterMap, handler_argument, routers
from agentflow.graph_http_script import read as read_http
from agentflow.graph_msg_script import read as read_messages
from agentflow.graph_screens import read as read_screens
from agentflow.graph_syntax_base import Base, cut_rows
from agentflow.graph_syntax_base import field as _field

PINS = {"tree-sitter": "0.27.0", "tree-sitter-c-sharp": "0.24.0", "tree-sitter-go": "0.25.0", "tree-sitter-java": "0.23.5",
        "tree-sitter-javascript": "0.25.0", "tree-sitter-typescript": "0.23.2"}
# language -> (distribution, module, the function that returns its grammar)
_GRAMMARS = {
    "javascript": ("tree-sitter-javascript", "tree_sitter_javascript", "language"),
    "typescript": ("tree-sitter-typescript", "tree_sitter_typescript", "language_typescript"),
    "tsx": ("tree-sitter-typescript", "tree_sitter_typescript", "language_tsx"),
    "csharp": ("tree-sitter-c-sharp", "tree_sitter_c_sharp", "language"),
    "java": ("tree-sitter-java", "tree_sitter_java", "language"),
    "go": ("tree-sitter-go", "tree_sitter_go", "language"),
}
_FUNCTION_VALUES = frozenset(("arrow_function", "function_expression", "function", "generator_function"))
_FUNCTIONS = frozenset(("function_declaration", "generator_function_declaration"))
_CLASSES = frozenset(("class_declaration", "abstract_class_declaration"))
# a class member that is a method: one with a body, and an abstract one, which a call through its type lands on
_METHODS = frozenset(("method_definition", "abstract_method_signature"))
_TYPES = frozenset(("interface_declaration", "type_alias_declaration", "enum_declaration"))
_ASSIGNMENTS = frozenset(("assignment_expression", "augmented_assignment_expression"))
# the parameter forms that carry a default, and the field holding it: TypeScript's, then JavaScript's (and both's
# destructuring defaults)
_INITIALISERS = {"required_parameter": "value", "optional_parameter": "value", "assignment_pattern": "right",
                 "object_assignment_pattern": "right"}
_NO_CUT: frozenset[str] = frozenset()
# JavaScript's built-in objects: the head of a receiver call that says nothing about this repository (`console.log`)
GLOBAL_RECEIVERS = frozenset({"console", "JSON", "Math", "Object", "Array", "Promise", "Number", "String", "Date",
                              "Reflect", "Symbol", "process", "window", "document", "globalThis"})
# the labels of a reference that is kept even when its first part is neither an import nor a definition of the file
_ALWAYS_HOWS = frozenset(("construct", "inherit", "decorate", "render"))
_FIELDS = frozenset(("public_field_definition", "field_definition"))  # TypeScript's class field, then JavaScript's
_PARAMETERS = frozenset(("required_parameter", "optional_parameter"))
_PARAMETER_MODIFIERS = frozenset(("accessibility_modifier", "readonly", "override"))  # make a constructor parameter a field
_CALLEES = frozenset(("identifier", "member_expression"))  # the nodes the walk labels with how they are used
_TYPE_NAMES = frozenset(("type_identifier", "nested_type_identifier", "generic_type"))
_NULLISH = frozenset(("null", "undefined"))

_parsers: dict[str, object] | None = None


def _load() -> dict[str, object]:
    """One tree-sitter parser per language with a walker whose pinned grammar loads; `{}` without tree-sitter.

    Never raises.
    """
    global _parsers
    if _parsers is not None:
        return _parsers
    _parsers = {}
    try:
        import importlib
        import importlib.metadata

        import tree_sitter

        if importlib.metadata.version("tree-sitter") != PINS["tree-sitter"]:
            return _parsers
    except Exception:  # not installed (the stdlib worker), or not loadable: no grammar at all
        return _parsers
    for lang, (dist, mod, func) in _GRAMMARS.items():
        if lang not in _WALKERS:  # pinned ahead of its walker: read coarsely until the walker exists
            continue
        try:
            if importlib.metadata.version(dist) != PINS[dist]:
                continue
            grammar = getattr(importlib.import_module(mod), func)()
            _parsers[lang] = tree_sitter.Parser(tree_sitter.Language(grammar))
        except Exception:  # a missing package or an ABI the core refuses: that language is not offered
            continue
    return _parsers


def available() -> dict[str, str]:
    """`{lang: "<extractor version>+<grammar version>"}` for each grammar that loads, or `{}` without tree-sitter."""
    return {lang: f"{EXTRACTOR_VERSIONS[lang]}+{PINS[_GRAMMARS[lang][0]]}" for lang in _load()}


def extract(path: str, data: bytes, lang: str) -> Facts:
    """The definitions, imports and references in the `lang` source `data`. Pure; never raises.

    `path` is the file's name: the parser never sees it, and only the TypeScript and JavaScript walker (a page's route follows
    from where its file is) and the C# walker (an EF Core model snapshot is found by its name) read it.
    """
    try:
        parser = _load().get(lang) if lang in _GRAMMARS else None
        if parser is None:
            return empty(lang, "no_grammar")
        data.decode("utf-8-sig")  # strict: a file that is not UTF-8 is one note, as in the other extractors
        body = data[len(codecs.BOM_UTF8):] if data.startswith(codecs.BOM_UTF8) else data
        root = parser.parse(body).root_node
        walker = _WALKERS[lang](body, lang, data.count(b"\n") + 1)
        return walker.facts(root, path) if isinstance(walker, (_Walk, graph_syntax_csharp.Walk)) else walker.facts(root)
    except Exception as exc:  # the contract is "never raises": whatever a parser bug throws is one note
        return empty(lang, type(exc).__name__)


class _Walk(Base):
    """One TypeScript, TSX or JavaScript file's walk."""

    def __init__(self, body: bytes, lang: str, lines: int) -> None:
        super().__init__(body, lang, lines)
        self.defs: list[Def] = []
        self.private: set[str] = set()  # methods that stay unexported with their class
        self.named: set[str] = set()  # local names an `export { }`, `export default x` or `module.exports` exports
        self.imports: list[Import] = []
        self.required_at: set[int] = set()  # start byte of each `require(...)` the statements already made an import of
        self.roots: list[tuple[object, str]] = []  # (node, scope) where the reference walk starts
        self.drops["binds"] = 0
        self.binds: list[Bind] = []
        self.heads: set[tuple[str, str]] = set()  # (owner, name) of each parameter and local a bare name can mean
        self.receivers: dict[tuple[str, str], str] = {}  # (reference name, scope) of an invoked chain -> its first part
        self.routers: RouterMap = RouterMap()  # receiver name -> prefixes, read once before the reference walk
        self.inline_defs: set[str] = set()
        self.inline_names: dict[tuple[int, int], str] = {}  # (start, end) of an inline route handler -> its definition
        self.default_name = ""  # what `export default` names: a definition's name, "default", or "" (not one of ours)
        self.path = ""

    # --- small helpers ---

    def string(self, node) -> str | None:
        """The text between a string literal's quotes, as written (an escape stays an escape), or None."""
        if node is None or node.type != "string":
            return None
        raw = self.text(node)
        return raw[1:-1] if len(raw) >= 2 else None

    # --- the whole file ---

    def facts(self, root, path: str) -> Facts:
        self.path = path
        for stmt in root.named_children:
            self.statement(stmt)
        self.routers = routers(self, root, self.imports)
        self.walk_references()
        imports = sorted(self.imports, key=lambda i: i.line)
        known = {d.name.split(".", 1)[0] for d in self.defs} | {i.alias for i in imports if i.alias}
        refs = []
        for (name, scope), line in self.chains.items():
            how = self.hows.get((name, scope), "")
            if self.kept(name, scope, how, known):
                refs.append(Ref(name, line, scope, how))
        refs.sort(key=lambda r: r.line)
        binds = sorted(self.binds, key=lambda b: b.line)  # a stable sort: document order, members before locals
        defs = [dataclasses.replace(d, exported=True) if self._named(d) else d for d in self.defs]
        if self.default_name not in {d.name for d in defs}:
            self.default_name = ""
        notes = self.notes(root)
        defs = cut_rows(defs, MAX_DEFS, "definitions", notes)
        imports = cut_rows(imports, MAX_IMPORTS, "imports", notes)
        refs = cut_rows(refs, MAX_REFS, "references", notes)
        binds = cut_rows(binds, MAX_BINDS, "binds", notes)
        http = read_http(self, root, imports, self.routers)
        screens = read_screens(self, root, path, imports)
        http.routes.extend(screens.routes)
        for kind, count in screens.skipped.items():
            http.skipped[kind] = http.skipped.get(kind, 0) + count
        messages = read_messages(self, root, imports)  # merged before `notes`, which cuts the routes and calls once
        http.routes.extend(messages.routes)
        http.calls.extend(messages.calls)
        for name, count in messages.skipped.items():
            http.skipped[name] = http.skipped.get(name, 0) + count
        cut = http.skipped.pop("screens_cut", 0)  # a count `Found.notes` does not print
        notes.extend(http.notes())
        if cut:
            notes.append(f"screens_cut: {cut}")
        bound, dropped = read_wires(self, root, imports)
        notes.extend(f"{name}: {n}" for name, n in dropped.items())
        wires = cut_rows(bound, MAX_WIRES, "wires", notes)
        found, dropped = read_states(self, root, imports)
        notes.extend(f"{name}: {n}" for name, n in dropped.items())
        client_states = cut_rows(found, STATES_MAX, "states", notes)
        return Facts(lang=self.lang, defs=tuple(defs), imports=tuple(imports), refs=tuple(refs), notes=tuple(notes),
                     routes=tuple(http.routes), calls=tuple(http.calls), binds=tuple(binds), wires=tuple(wires),
                     states=tuple(client_states), consts=tuple(http.consts), wrappers=tuple(http.wrappers),
                     sites=tuple(http.sites))

    def kept(self, name: str, scope: str, how: str, known: set[str]) -> bool:
        """Whether a noted reference is a fact: its first part is an import or a definition of this file; or it is built,
        inherited, decorated or rendered; or it is a receiver call whose first part says something (`this`, `super`, a
        typed parameter or local in sight, and, in JavaScript only, any lower-case name that is not a built-in)."""
        if how in _ALWAYS_HOWS or name.split(".", 1)[0] in known:
            return True
        head = self.receivers.get((name, scope))
        if head is None:
            return False
        if head in ("this", "super") or self.visible(head, scope):
            return True
        return self.lang == "javascript" and head[:1].islower() and head not in GLOBAL_RECEIVERS

    def visible(self, head: str, scope: str) -> bool:
        """Whether `head` is a typed parameter or local of `scope`, of a scope around it, or of the top level."""
        if ("", head) in self.heads:
            return True
        while scope:
            if (scope, head) in self.heads:
                return True
            scope = scope.rpartition(".")[0]
        return False

    def _named(self, d: Def) -> bool:
        return not d.exported and d.name.split(".", 1)[0] in self.named and d.name not in self.private

    def statement(self, stmt) -> None:
        kind = stmt.type
        if kind == "import_statement":
            self.import_statement(stmt)
        elif kind == "export_statement":
            self.export_statement(stmt)
        elif kind == "expression_statement":
            self.module_exports(stmt)
            self.roots.append((stmt, ""))
        else:
            self.declaration(stmt, stmt, exported=False)

    # --- definitions ---

    def declaration(self, node, outer, *, exported: bool) -> None:
        """The definitions `node` makes, `outer` being the statement it stands in (an `export` around it, say)."""
        kind = node.type
        if kind in _FUNCTIONS:
            scope = self.add(_field(node, "name"), "function", node, outer, exported, _field(node, "body"))
            self.param_binds(_field(node, "parameters"), scope)
            self.roots.append((node, scope))
        elif kind in _CLASSES:
            self.klass(node, outer, exported, self.text(_field(node, "name")) if _field(node, "name") else None)
        elif kind in _TYPES:
            body = _field(node, "value") if kind == "type_alias_declaration" else _field(node, "body")
            self.add(_field(node, "name"), "class", node, outer, exported, body)
        elif kind == "lexical_declaration":
            self.lexical(node, outer, exported)
        else:
            self.roots.append((node, ""))

    def add(self, name_node, kind: str, node, outer, exported: bool, body, *, name: str | None = None,
            doc: bool = True) -> str:
        """Record one definition; its name as a scope, or "" when it has none or was dropped."""
        if name is None:
            if name_node is None:
                return ""
            name = self.text(name_node)
        if ident(name) is None:
            self.drops["definitions"] += 1
            return ""
        line = self.line(outer.start_point[0])
        end = max(self.line(node.end_point[0]), line)
        signature = "" if kind == "constant" else self.signature(outer, body, cut=_NO_CUT, elide=_INITIALISERS)
        self.defs.append(Def(name, kind, line, end, signature, self.doc_block(outer) if doc else "", exported))
        return name

    def klass(self, node, outer, exported: bool, name: str | None) -> None:
        body = _field(node, "body")
        scope = self.add(None, "class", node, outer, exported, body, name=name if name is not None else "")
        for child in node.named_children:
            if child is not None and child != body:
                self.roots.append((child, scope))
        if outer != node:  # the decorators written before an `export`
            self.roots.extend((child, scope) for child in outer.named_children if child.type == "decorator")
        if body is None:
            return
        for member in body.named_children:
            if scope and member.type in _METHODS:
                self.method(member, scope, exported)
            elif scope and member.type in _FIELDS:
                self.class_field(member, scope, exported)
            else:
                self.roots.append((member, scope))

    def is_private(self, member, name_node) -> bool:
        if name_node is not None and name_node.type == "private_property_identifier":
            return True
        return any(c.type == "accessibility_modifier" and self.text(c) == "private" for c in member.children)

    def method(self, member, scope: str, exported: bool) -> None:
        """One method of the class `scope`: a definition, its parameters' binds and, for a constructor, its fields."""
        name_node = _field(member, "name")
        called = self.text(name_node) if name_node is not None else ""
        method = f"{scope}.{called}" if name_node is not None else ""
        private = self.is_private(member, name_node)
        qualified = self.add(None, "method", member, member, exported and not private, _field(member, "body"), name=method)
        if qualified and private:
            self.private.add(qualified)
        if qualified:
            constructor = scope if called == "constructor" else None
            self.param_binds(_field(member, "parameters"), qualified, constructor)
        self.roots.append((member, qualified or scope))

    def class_field(self, member, scope: str, exported: bool) -> None:
        """A class field: a method when it holds an arrow function or a function expression, and a typed field's bind."""
        name_node = _field(member, "name") if _field(member, "name") is not None else _field(member, "property")
        value = _field(member, "value")
        qualified = ""
        if name_node is not None and value is not None and value.type in _FUNCTION_VALUES:
            private = self.is_private(member, name_node)
            qualified = self.add(None, "method", member, member, exported and not private, _field(value, "body"),
                                 name=f"{scope}.{self.text(name_node)}")
            if qualified and private:
                self.private.add(qualified)
            if qualified:
                self.param_binds(_field(value, "parameters"), qualified)
        self.add_bind(scope, name_node, _field(member, "type"), "field")
        self.roots.append((member, qualified or scope))

    def lexical(self, node, outer, exported: bool) -> None:
        const = any(c.type == "const" for c in node.children)
        first = True
        for decl in node.named_children:
            if decl.type != "variable_declarator":
                continue
            name, value = _field(decl, "name"), _field(decl, "value")
            start = outer if first else decl
            scope = ""
            if name is not None and name.type == "identifier":
                if value is not None and value.type in _FUNCTION_VALUES:
                    scope = self.add(name, "function", decl, start, exported, _field(value, "body"), doc=first)
                    self.param_binds(_field(value, "parameters"), scope)
                elif self.required(value):
                    self.require(value, name)  # read now, not in the reference walk, so it gates the routers read before it
                    self.required_at.add(value.start_byte)
                elif const:
                    self.add(name, "constant", decl, start, exported, None, doc=first)
            self.roots.append((decl, scope))
            first = False

    def required(self, value) -> bool:
        """Whether `value` is a `require(...)` call: what it binds is an import, not a constant."""
        fn = _field(value, "function") if value is not None and value.type == "call_expression" else None
        return fn is not None and fn.type == "identifier" and self.text(fn) == "require"

    # --- exports ---

    def export_statement(self, stmt) -> None:
        source = _field(stmt, "source")
        if source is not None:
            self.reexport(stmt, source)
            return
        decl, value = _field(stmt, "declaration"), _field(stmt, "value")
        if decl is not None:
            self.declaration(decl, stmt, exported=True)
            name = _field(decl, "name")
            if name is not None and decl.type in _FUNCTIONS | _CLASSES and any(c.type == "default" for c in stmt.children):
                self.default_name = self.text(name)
            return
        if value is not None:
            self.default(stmt, value)
            return
        for clause in stmt.named_children:
            if clause.type == "export_clause":
                for spec in clause.named_children:
                    name = _field(spec, "name")
                    if spec.type == "export_specifier" and name is not None:
                        self.named.add(self.text(name))

    def default(self, stmt, value) -> None:
        kind = value.type
        self.default_name = ""
        if kind in _FUNCTION_VALUES:
            scope = self.add(None, "function", value, stmt, True, _field(value, "body"), name="default")
            self.param_binds(_field(value, "parameters"), scope)
            self.default_name = "default"
            self.roots.append((value, scope))
        elif kind == "class":
            self.klass(value, stmt, True, "default")
            self.default_name = "default"
        else:
            if kind == "identifier":
                self.named.add(self.text(value))
                self.default_name = self.text(value)
            self.roots.append((value, ""))

    def module_exports(self, stmt) -> None:
        """Local names `module.exports = {a, b: c}`, `module.exports = a` or `exports.x = a` export."""
        assign = stmt.named_children[0] if stmt.named_child_count else None
        if assign is None or assign.type != "assignment_expression":
            return
        left, right = _field(assign, "left"), _field(assign, "right")
        if left is None or right is None or left.type != "member_expression":
            return
        target = self.text(left)
        if target != "module.exports" and not target.startswith(("module.exports.", "exports.")):
            return
        if right.type == "identifier":
            self.named.add(self.text(right))
        elif right.type == "object" and target == "module.exports":
            for prop in right.named_children:
                if prop.type == "shorthand_property_identifier":
                    self.named.add(self.text(prop))
                elif prop.type == "pair" and _field(prop, "value") is not None and _field(prop, "value").type == "identifier":
                    self.named.add(self.text(_field(prop, "value")))

    # --- imports ---

    def bind(self, mod: str | None, name: str, alias: str, node) -> None:
        if mod is None or specifier(mod) is None or (name not in ("", "*") and ident(name) is None):
            self.drops["imports"] += 1
            return
        if alias != "" and ident(alias) is None:
            self.drops["imports"] += 1
            return
        self.imports.append(Import(mod, name, alias, 0, self.line(node.start_point[0])))

    def import_statement(self, stmt) -> None:
        mod = self.string(_field(stmt, "source"))
        clauses = [c for c in stmt.named_children if c.type in ("import_clause", "import_require_clause")]
        if not clauses:
            self.bind(mod, "", "", stmt)
            return
        for clause in clauses:
            if clause.type == "import_require_clause":
                names = [c for c in clause.named_children if c.type == "identifier"]
                self.bind(self.string(_field(clause, "source")), "default", self.text(names[0]) if names else "", stmt)
                continue
            for part in clause.named_children:
                if part.type == "identifier":
                    self.bind(mod, "default", self.text(part), stmt)
                elif part.type == "namespace_import":
                    names = [c for c in part.named_children if c.type == "identifier"]
                    self.bind(mod, "*", self.text(names[0]) if names else "", stmt)
                elif part.type == "named_imports":
                    for spec in part.named_children:
                        if spec.type == "import_specifier":
                            self.specifiers(mod, spec, stmt)

    def specifiers(self, mod: str | None, spec, stmt) -> None:
        name, alias = _field(spec, "name"), _field(spec, "alias")
        if name is None:
            return
        bound = self.text(name)
        self.bind(mod, bound, self.text(alias) if alias is not None else bound, stmt)

    def reexport(self, stmt, source) -> None:
        mod = self.string(source)
        found = False
        for part in stmt.named_children:
            if part.type == "export_clause":
                found = True
                for spec in part.named_children:
                    if spec.type == "export_specifier":
                        self.specifiers(mod, spec, stmt)
            elif part.type == "namespace_export":
                found = True
                names = [c for c in part.named_children if c.type == "identifier"]
                self.bind(mod, "*", self.text(names[0]) if names else "", stmt)
        if not found:  # `export * from "m"`
            self.bind(mod, "*", "", stmt)

    def require(self, call, target) -> None:
        """`require("m")` or `import("m")` with one string argument; `target` is the declarator name it binds, if any.

        The caller names the declarator: asking the tree for a node's parent costs its depth, which a file of nested
        parentheses makes quadratic.
        """
        args = _field(call, "arguments")
        strings = [] if args is None else list(args.named_children)
        if len(strings) != 1 or strings[0].type != "string":
            return
        mod = self.string(strings[0])
        if target is None:
            self.bind(mod, "", "", call)
        elif target.type == "identifier":
            self.bind(mod, "default", self.text(target), call)
        elif target.type == "object_pattern":
            for prop in target.named_children:
                if prop.type == "shorthand_property_identifier_pattern":
                    self.bind(mod, self.text(prop), self.text(prop), call)
                elif prop.type == "pair_pattern" and _field(prop, "key") is not None and _field(prop, "value") is not None:
                    self.bind(mod, self.text(_field(prop, "key")), self.text(_field(prop, "value")), call)
        else:
            self.bind(mod, "", "", call)

    # --- references ---

    def chain(self, node, receiver: bool = False) -> tuple[list[str] | None, object]:
        """The parts of `a.b.c` when `node` is a member chain of plain names (else None), and the chain's base.

        A `!` after a link is read through. The base is the first node under the chain that is not a
        `member_expression` (or a `!`), so a walk that cannot use the chain goes on from there and never looks at the
        chain's inner links again: each link is read once. With `receiver`, the chain may also start at `this` or `super`.
        """
        parts: list[str] | None = []
        cur = node
        while cur is not None and cur.type in ("member_expression", "non_null_expression"):
            if cur.type == "non_null_expression":
                cur = cur.named_children[0] if cur.named_child_count else None
                continue
            prop = _field(cur, "property")
            if parts is not None and prop is not None and prop.type == "property_identifier":
                parts.append(self.text(prop))
            else:
                parts = None
            cur = _field(cur, "object")
        if parts is None or cur is None or not (cur.type == "identifier" or receiver and cur.type in ("this", "super")):
            return None, cur
        parts.append(self.text(cur))
        parts.reverse()
        return parts, cur

    def note_chain(self, parts: list[str], node, scope: str, how: str) -> None:
        """Note the chain `parts`; an invoked one of two parts or more is also a candidate receiver call (`kept`)."""
        self.note(parts, node, scope, how)
        if how == "call" and len(parts) > 1 and (".".join(parts), scope) in self.chains:
            self.receivers[(".".join(parts), scope)] = parts[0]

    # --- binds ---

    def type_args(self, node) -> tuple[str, ...]:
        """The generic arguments of `node` (a `type_arguments`, or None) that are plain or dotted names, at most
        `BIND_ARGS_MAX`."""
        out: list[str] = []
        for arg in node.named_children if node is not None else ():
            if len(out) >= BIND_ARGS_MAX:
                break
            got = self.type_name(arg) if arg.type in ("type_identifier", "nested_type_identifier") else None
            if got is not None and ident(got[0]) is not None:
                out.append(got[0])
        return tuple(out)

    def type_name(self, node) -> tuple[str, tuple[str, ...]] | None:
        """The name written by a `type_identifier`, a dotted `nested_type_identifier` or a `generic_type` over either,
        and the generic's plain-name arguments; None for any other node."""
        args: tuple[str, ...] = ()
        if node.type == "generic_type":
            args = self.type_args(_field(node, "type_arguments"))
            node = _field(node, "name")
            if node is None:
                return None
        if node.type == "type_identifier":
            return self.text(node), args
        if node.type != "nested_type_identifier":
            return None
        name, module = _field(node, "name"), _field(node, "module")
        if name is None or name.type != "type_identifier":
            return None
        parts = [self.text(name)]
        while module is not None and module.type == "nested_identifier":
            prop = _field(module, "property")
            if prop is None or prop.type != "property_identifier":
                return None
            parts.append(self.text(prop))
            module = _field(module, "object")
        if module is None or module.type != "identifier":
            return None
        parts.append(self.text(module))
        parts.reverse()
        return ".".join(parts), args

    def type_of(self, node) -> tuple[str, tuple[str, ...]] | None:
        """The declared type written at `node` (a `type_annotation` or the type itself) and its generic arguments, or None
        for a shape that gives no `Bind`: a union of more than one type besides `null` and `undefined`, and an array,
        tuple, function, object, predefined (`any`, `unknown`, `string`...) or any other type."""
        if node is not None and node.type == "type_annotation":
            node = node.named_children[0] if node.named_child_count else None
        while node is not None and node.type == "union_type":
            members = [c for c in node.named_children
                       if not (c.type in ("literal_type", "predefined_type") and self.text(c) in _NULLISH)]
            node = members[0] if len(members) == 1 else None
        return self.type_name(node) if node is not None and node.type in _TYPE_NAMES else None

    def put_bind(self, owner: str, name_node, got: tuple[str, tuple[str, ...]], how: str) -> bool:
        name = self.text(name_node)
        if ident(got[0]) is None or ident(name) is None:
            self.drops["binds"] += 1
            return False
        self.binds.append(Bind(owner, name, got[0], got[1], how, self.line(name_node.start_point[0])))
        if how in ("param", "local"):
            self.heads.add((owner, name))
        return True

    def add_bind(self, owner: str, name_node, type_node, how: str) -> bool:
        """Record that `name_node` is declared with the type written at `type_node`, when that type gives a `Bind`."""
        if name_node is None or type_node is None:
            return False
        got = self.type_of(type_node)
        return got is not None and self.put_bind(owner, name_node, got, how)

    def new_bind(self, owner: str, name_node, new, how: str) -> None:
        """Record that `name_node` holds a `new T(...)`: the type is `T`, and its type arguments are the bind's `args`."""
        ctor = _field(new, "constructor")
        if ctor is None or name_node is None:
            return
        parts = [self.text(ctor)] if ctor.type == "identifier" else self.chain(ctor)[0] if ctor.type == "member_expression" else None
        if parts is not None:
            self.put_bind(owner, name_node, (".".join(parts), self.type_args(_field(new, "type_arguments"))), how)

    def param_binds(self, params, owner: str, constructor: str | None = None) -> None:
        """A bind for each typed parameter of the `formal_parameters` `params`, owned by the function `owner`. In the
        constructor of the class `constructor`, a parameter with a modifier (`private`, `readonly`) is a field of the class."""
        if not owner or params is None or params.type != "formal_parameters":
            return
        for param in params.named_children:
            pattern = _field(param, "pattern") if param.type in _PARAMETERS else None
            if pattern is None or pattern.type != "identifier":
                continue
            if constructor is not None and any(c.type in _PARAMETER_MODIFIERS for c in param.children):
                if self.add_bind(constructor, pattern, _field(param, "type"), "field"):
                    self.heads.add((owner, self.text(pattern)))
            else:
                self.add_bind(owner, pattern, _field(param, "type"), "param")

    def local_bind(self, decl, value, scope: str) -> None:
        """The bind of `const x: T = ...` or `const x = new T(...)`: the annotation is the type when there is one."""
        name = _field(decl, "name")
        if name is None or name.type != "identifier" or (value is not None and value.type in _FUNCTION_VALUES):
            return
        if _field(decl, "type") is not None:
            self.add_bind(scope, name, _field(decl, "type"), "local")
        elif value is not None and value.type == "new_expression":
            self.new_bind(scope, name, value, "local")

    def field_bind(self, assign, left, scope: str) -> None:
        """The bind of `this.x = new T(...)` in a method of the class that heads `scope`."""
        obj, prop, right = _field(left, "object"), _field(left, "property"), _field(assign, "right")
        if scope and assign.type == "assignment_expression" and obj is not None and obj.type == "this" \
                and prop is not None and prop.type == "property_identifier" and right is not None \
                and right.type == "new_expression":
            self.new_bind(scope.split(".", 1)[0], prop, right, "field")

    def inline_route_handler(self, fn, scope: str) -> None:
        """A definition for the function a route call registers inline, named by `graph_http.inline_handler`; its parameters'
        binds and everything its body refers to belong to it."""
        name = inline_handler(scope, self.line(fn.start_point[0]))
        if name and name not in self.inline_defs:  # two handlers on one line of one scope share a definition
            name = self.add(None, "function", fn, fn, False, _field(fn, "body"), name=name, doc=False)
            self.inline_defs.add(name)
        self.inline_names[(fn.start_byte, fn.end_byte)] = name
        self.param_binds(_field(fn, "parameters"), name)

    def walk_references(self) -> None:
        """Every call, member chain, `new`, decorator, heritage name and JSX tag under the roots, with their scopes;
        requires and `import()` on the way, and the binds of locals and `this.x = new T()`.

        A stack item is `(node, scope, how)`: `how` is the label of the name the node is (`""` for a node the walk reads
        as it finds it), set by the parent that knows why the name is there.
        """
        stack = [(node, scope, "") for node, scope in reversed(self.roots)]
        while stack:
            node, scope, how = stack.pop()
            kind = node.type
            if kind in _FUNCTION_VALUES and self.inline_names:  # a route's inline handler is its own scope
                scope = self.inline_names.get((node.start_byte, node.end_byte)) or scope
            if how and kind in ("identifier", "type_identifier"):
                self.note([self.text(node)], node, scope, how)
                continue
            if how and kind in ("nested_type_identifier", "generic_type"):
                got = self.type_name(node)
                if got is not None:
                    self.note([got[0]], node, scope, how)
                continue
            if kind == "member_expression":  # its links hold only names: the chain, or else its base, is all there is
                parts, base = self.chain(node, receiver=how == "call")
                if parts is not None:
                    self.note_chain(parts, node, scope, how)
                elif base is not None:
                    stack.append((base, scope, ""))
                continue
            if kind == "decorator":  # the name is read, and the arguments as always
                inner = node.named_children[0] if node.named_child_count else None
                fn = _field(inner, "function") if inner is not None and inner.type == "call_expression" else None
                if fn is not None and fn.type in _CALLEES:
                    stack.extend((child, scope, "") for child in reversed(inner.named_children) if child != fn)
                    stack.append((fn, scope, "decorate"))
                elif inner is not None:
                    stack.append((inner, scope, "decorate" if inner.type in _CALLEES else ""))
                continue
            skip = None
            marks: tuple[tuple[object, str], ...] = ()
            if kind == "variable_declarator":
                value = _field(node, "value")
                self.local_bind(node, value, scope)
                if self.required(value):
                    if value.start_byte not in self.required_at:  # a top-level one was read with the statements
                        self.require(value, _field(node, "name"))
                    skip = value
            elif kind == "call_expression":
                fn = _field(node, "function")
                if fn is not None and fn.type == "identifier" and self.text(fn) == "require":
                    self.require(node, None)
                    skip = fn
                elif fn is not None and fn.type in _CALLEES:
                    marks = ((fn, "call"),)
                elif fn is not None and fn.type == "import":
                    self.require(node, None)
                    skip = fn
                if self.routers:
                    handler = handler_argument(self, node, self.routers)
                    if handler is not None:
                        self.inline_route_handler(handler, scope)
            elif kind == "new_expression":
                ctor = _field(node, "constructor")
                if ctor is not None and ctor.type in _CALLEES:
                    marks = ((ctor, "construct"),)
            elif kind in _ASSIGNMENTS:
                left = _field(node, "left")
                if left is not None and left.type == "member_expression":  # a store: only what it hangs from is read
                    skip = left
                    self.field_bind(node, left, scope)
                    base = _field(left, "object")
                    if base is not None:
                        stack.append((base, scope, ""))
            elif kind == "class_heritage":  # JavaScript's `extends X`; TypeScript's has the two clauses below
                marks = tuple((c, "inherit") for c in node.named_children if c.type in _CALLEES)
            elif kind == "extends_clause":
                value = _field(node, "value")
                marks = ((value, "inherit"),) if value is not None and value.type in _CALLEES else ()
            elif kind == "implements_clause":
                marks = tuple((c, "inherit") for c in node.named_children if c.type in _TYPE_NAMES)
            elif kind in ("jsx_opening_element", "jsx_self_closing_element"):  # `<Cart/>` and `<Ui.Card>`, never `<div>`
                tag = _field(node, "name")
                if tag is not None and (tag.type == "member_expression" or self.text(tag)[:1].isupper()
                                        and tag.type == "identifier"):
                    marks = ((tag, "render"),)
            labels = {(n.start_byte, n.end_byte): h for n, h in marks}  # one pass: a clause may name thousands of types
            for child in reversed(node.named_children):
                if child != skip:
                    stack.append((child, scope, labels.get((child.start_byte, child.end_byte), "")))


# language -> the walker that reads its tree; a language with a grammar and no walker yet is not offered
_WALKERS = {"typescript": _Walk, "tsx": _Walk, "javascript": _Walk, "java": graph_syntax_java.Walk,
             "csharp": graph_syntax_csharp.Walk, "go": graph_syntax_go.Walk}
