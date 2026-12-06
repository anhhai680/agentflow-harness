"""TypeScript and JavaScript's NestJS providers, CQRS handlers and ORM entities, as `Wire`s, from tree-sitter nodes.

`read` is called by `graph_syntax._Walk.facts` in the worker, over the same tree `graph_http_script` and `graph_screens`
read. It never evaluates, imports or resolves anything and keeps an explicit stack. It reads at most `SCAN` positions of
every list it iterates (a decorator's arguments, a providers array, an options object), but for the members of a class
body (`MEMBER_SCAN`, one linear list), so a hostile file costs a count and not time or a crash. It uses the standard
library, `graph_bind`, `graph_http_script` and `graph_model` only.

The gate of every rule is the library, never the shape of code: `Model`, `Repository` and `model` are ordinary names, so a
wire is read only when an import binds the name from one of the library's modules (an alias included), or reaches it as
`<default or namespace import>.<name>` (`mongoose.model`). This is `graph_bind.IMPORT_GATES` (the plan's Decision 4): a
project's own `Model` imported from `./base` gives no wire, and a file with none of the libraries imported is not walked.

- `register`: in a `REGISTER_DECORATORS` decorator (`@Module({ providers: [...] })`), a provider object
  `{ provide: X, useClass: Y }` (or `useExisting`) with identifiers `X` and `Y` gives `Wire("register", X, Y, line)`. A
  string or `Symbol` token, or a class that is not a plain name, is counted in `wires_skipped`. A bare class in
  `providers` and any other option's list give none.
- `handles`: a class with a `HANDLER_DECORATORS` decorator, or an `implements` naming a `HANDLER_BASES` row with one
  generic argument, gives `Wire("handles", <each decorator argument, or the generic argument>, "<Class>.<method>", line)`
  when the class defines the row's method itself, else `"<Class>"`. A decorator with several arguments gives one wire per
  argument, at most `ARGUMENTS_MAX`. The decorator and the `implements` together give each `(src, dst)` once.
- `entity`: `class X extends <ENTITY_BASES row>` gives `Wire("entity", "X", "X", line)`, and `const X = model<T>("Name",
  schema)` (a call of an `ENTITY_FACTORIES` name) gives `Wire("entity", "X", "T", line)`, or `"X"` with no type argument.
  A JavaScript entity wire's `src` never holds a dot: the C# `"<Class>.<Member>"` form is C#'s only.

A name the model would refuse drops the wire and adds one to the `wires_skipped` count that `read` returns.
"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import islice

from agentflow.graph_bind import (
    ENTITY_BASES,
    ENTITY_FACTORIES,
    HANDLER_BASES,
    HANDLER_DECORATORS,
    IMPORT_GATES,
    REGISTER_DECORATORS,
    REGISTER_FIELDS,
    gated,
)
from agentflow.graph_http_script import _CLASSES, SCAN, _items
from agentflow.graph_model import Import, Wire, ident

MEMBER_SCAN = 8192  # members of a class body examined for the handler's method
ARGUMENTS_MAX = 8  # arguments read of one handler decorator
_TYPE_NAMES = frozenset(("type_identifier", "nested_type_identifier", "generic_type"))


class _Names:
    """What the file's imports make of a name: the library names it binds, and the namespaces it reaches them through."""

    def __init__(self, walk, lang: str, imports: Sequence[Import]) -> None:
        self.walk = walk
        self.gates = IMPORT_GATES.get(lang, {})
        self.local: dict[str, str] = {}  # a local alias -> the library name it was imported as
        self.spaces: dict[str, set[str]] = {}  # a default or namespace import's alias -> the modules it is of
        for i in imports:
            if not i.alias:
                continue
            if i.name in ("default", "*"):
                self.spaces.setdefault(i.alias, set()).add(i.module)
            elif i.module in self.gates.get(i.name, ()):
                self.local[i.alias] = i.name

    def of(self, node) -> str | None:
        """The library name written at `node`: a bound identifier, or `<namespace>.<name>`; None for anything else."""
        if node is None:
            return None
        if node.type == "identifier":
            return self.local.get(self.walk.text(node))
        if node.type != "member_expression":
            return None
        obj, prop = node.child_by_field_name("object"), node.child_by_field_name("property")
        if obj is None or prop is None or obj.type != "identifier" or prop.type != "property_identifier":
            return None
        name = self.walk.text(prop)
        modules = self.spaces.get(self.walk.text(obj), set())
        return name if modules & set(self.gates.get(name, ())) else None


class _Out:
    """The wires read of one file, and how many names the model refused."""

    def __init__(self, walk) -> None:
        self.walk = walk
        self.wires: list[Wire] = []
        self.skipped = 0

    def put(self, how: str, src: str, dst: str, node) -> None:
        if ident(src) is None or ident(dst) is None:
            self.skipped += 1
            return
        self.wires.append(Wire(how, src, dst, self.walk.line(node.start_point[0])))


def read(walk, root, imports: Sequence[Import]) -> tuple[list[Wire], dict[str, int]]:
    """The `register`, `handles` and `entity` wires of one TypeScript or JavaScript file, in document order, and the
    counts of what was dropped (`wires_skipped`, absent for none).

    `walk` is the file's `graph_syntax._Walk`; `root` is the tree's root node; `imports` are its imports. The caller cuts
    the list to `MAX_WIRES`. A file whose imports gate no name is not walked. Never raises on a tree."""
    lang = walk.lang
    if not any(gated(lang, name, imports) for name in IMPORT_GATES.get(lang, {})):
        return [], {}
    names = _Names(walk, lang, imports)
    out = _Out(walk)
    stack: list[tuple[object, tuple | None]] = [(root, None)]  # (node, the `export` statement's decorators around a class)
    while stack:
        node, export = stack.pop()
        kind = node.type
        if kind in _CLASSES:
            _class(walk, node, export, lang, names, out)
        elif kind == "variable_declarator":
            _model(walk, node, lang, names, out)
        children = node.named_children
        if kind == "export_statement":
            decorators = tuple(islice((c for c in children if c.type == "decorator"), SCAN))
            stack.extend((c, (decorators,) if c.type in _CLASSES else None) for c in reversed(children))
        else:
            stack.extend((c, None) for c in reversed(children))
    out.wires.sort(key=lambda w: w.line)  # stable: a class's wire comes before those inside it
    return out.wires, ({"wires_skipped": out.skipped} if out.skipped else {})


def _class(walk, node, export, lang: str, names: _Names, out: _Out) -> None:
    """The wires of one class: its decorators (`export` holds those before an `export`), its `implements` and its base."""
    name_node = node.child_by_field_name("name")
    cname = walk.text(name_node) if name_node is not None else ""
    decorators = list(islice((c for c in node.children if c.type == "decorator"), SCAN))
    if export:
        decorators += export[0]
    messages: list[tuple[str, str]] = []  # (message, method) before the class's own method is looked up
    for deco in decorators:
        call = deco.named_child(0) if deco.named_child_count else None
        if call is None or call.type != "call_expression":
            continue
        name = names.of(call.child_by_field_name("function"))
        if name in REGISTER_DECORATORS[lang]:
            _providers(walk, call, lang, out)
        elif name in HANDLER_DECORATORS[lang] and cname:
            messages.extend(_decorator_messages(walk, call, HANDLER_DECORATORS[lang][name], out))
    heritage = next((c for c in node.children if c.type == "class_heritage"), None)
    if heritage is not None and cname:
        messages.extend(_implemented(walk, heritage, lang, names, out))
        if any(names.of(base) in ENTITY_BASES[lang] for base in _bases(heritage)):
            out.put("entity", cname, cname, node)
    if messages:
        _handles(walk, node, cname, messages, out)


def _bases(heritage) -> list:
    """The expressions a class extends: TypeScript's `extends_clause` value, or JavaScript's bare expression."""
    out: list = []
    for child in heritage.named_children[:SCAN]:
        if child.type == "extends_clause":
            value = child.child_by_field_name("value")
            if value is not None:
                out.append(value)
        elif child.type not in ("implements_clause", "comment"):
            out.append(child)
    return out


def _decorator_messages(walk, call, method: str, out: _Out) -> list[tuple[str, str]]:
    """`(message, method)` for each identifier argument of the handler decorator `call` (at most `ARGUMENTS_MAX`)."""
    args = call.child_by_field_name("arguments")
    if args is None or args.type != "arguments":
        return []
    given, more = _items(args, ARGUMENTS_MAX)
    out.skipped += more
    found: list[tuple[str, str]] = []
    for arg in given:
        if arg.type != "identifier":
            out.skipped += 1
            continue
        found.append((walk.text(arg), method))
    return found


def _implemented(walk, heritage, lang: str, names: _Names, out: _Out) -> list[tuple[str, str]]:
    """`(message, method)` for each `implements <HANDLER_BASES row><one generic argument>` of a class's heritage."""
    found: list[tuple[str, str]] = []
    for clause in heritage.named_children[:SCAN]:
        if clause.type != "implements_clause":
            continue
        for typ in clause.named_children[:SCAN]:
            if typ.type != "generic_type":
                continue
            head = typ.child_by_field_name("name")
            method = HANDLER_BASES[lang].get(names.local.get(walk.text(head), "")) if head is not None and head.type == "type_identifier" else None
            targs = typ.child_by_field_name("type_arguments")
            given = _items(targs, 2)[0] if targs is not None else []
            if method is None or len(given) != 1:
                continue
            got = walk.type_name(given[0]) if given[0].type in _TYPE_NAMES else None
            if got is None:
                out.skipped += 1
                continue
            found.append((got[0], method))
    return found


def _handles(walk, node, cname: str, messages: list[tuple[str, str]], out: _Out) -> None:
    """The `handles` wires of the class `node` for each `(message, method)`, each `(src, dst)` once."""
    body = node.child_by_field_name("body")
    defined = _methods(walk, body, {method for _, method in messages}) if body is not None else set()
    seen: set[tuple[str, str]] = set()
    for message, method in messages:
        dst = f"{cname}.{method}" if method in defined else cname
        if (message, dst) not in seen:
            seen.add((message, dst))
            out.put("handles", message, dst, node)


def _methods(walk, body, wanted: set[str]) -> set[str]:
    """Which of the method names `wanted` the class body defines itself."""
    found: set[str] = set()
    for member in islice(body.named_children, MEMBER_SCAN):
        if member.type != "method_definition":
            continue
        name = member.child_by_field_name("name")
        if name is not None and name.type == "property_identifier" and walk.text(name) in wanted:
            found.add(walk.text(name))
    return found


def _pairs(walk, obj) -> tuple[dict[str, object], bool]:
    """The `key: value` pairs of an object literal whose key is a plain name, the first `SCAN` positions of it."""
    out: dict[str, object] = {}
    items, more = _items(obj, SCAN)
    for pair in items:
        key = pair.child_by_field_name("key") if pair.type == "pair" else None
        value = pair.child_by_field_name("value") if key is not None else None
        if key is not None and key.type == "property_identifier" and value is not None:
            out.setdefault(walk.text(key), value)
    return out, more


def _providers(walk, call, lang: str, out: _Out) -> None:
    """The `register` wires of the `providers` list in a module decorator's options object."""
    args = call.child_by_field_name("arguments")
    first = _items(args, 1)[0] if args is not None and args.type == "arguments" else []
    if not first or first[0].type != "object":
        return
    options, more = _pairs(walk, first[0])
    out.skipped += more
    array = options.get("providers")
    if array is None or array.type != "array":
        return
    providers, more = _items(array, SCAN)
    out.skipped += more
    for provider in providers:
        if provider.type != "object":
            continue
        fields, more = _pairs(walk, provider)
        out.skipped += more
        token = fields.get("provide")
        used = next((fields[key] for key in fields if key in REGISTER_FIELDS[lang]), None)
        if token is None or used is None:
            continue
        if token.type != "identifier" or used.type != "identifier":  # a string or `Symbol` token, `forwardRef(...)`
            out.skipped += 1
            continue
        out.put("register", walk.text(token), walk.text(used), provider)


def _model(walk, node, lang: str, names: _Names, out: _Out) -> None:
    """The `entity` wire of `const X = model<T>(...)`, a call of an `ENTITY_FACTORIES` name."""
    name_node, value = node.child_by_field_name("name"), node.child_by_field_name("value")
    if name_node is None or name_node.type != "identifier" or value is None or value.type != "call_expression":
        return
    if names.of(value.child_by_field_name("function")) not in ENTITY_FACTORIES[lang]:
        return
    src = walk.text(name_node)
    targs = value.child_by_field_name("type_arguments")
    given = _items(targs, 1)[0] if targs is not None else []
    got = walk.type_name(given[0]) if given and given[0].type in _TYPE_NAMES else None
    out.put("entity", src, got[0] if got is not None else src, node)
