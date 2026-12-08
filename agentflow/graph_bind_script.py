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

- `query` (K9e): in a file importing `PRISMA_MODULE`, a call `<x>.<model>.<op>(...)` with `<op>` in `PRISMA_OPS` gives
  `Wire("query", "<enclosing def>", "prisma:<model>", line)`, each `(src, model)` once; a call outside any definition gives none.
- `table` (K9e): a class carrying a `TABLE_DECORATORS` decorator (`@Entity("t")` or `@Entity({ name: "t" })`, bound by an
  import of the library's module) gives `Wire("table", "<Class>", "<t>", line)`. A name that is not a plain literal gives none.

A name the model would refuse drops the wire and adds one to the `wires_skipped` count that `read` returns.

`states` reads the client stores of `STATE_FACTORIES` (K9e): `const X = <factory>(...)` in a file that imports the factory's
module is a `State` named `X`, whose `types` are the type arguments of the call, the annotation or `as T` of the initial state
it names (a same-file `const` included; Pinia's `state` function's return type; NgRx's `createReducer` first argument), then one
level of the field types of a same-file `interface` or type alias among them. `_BUILTIN_TYPES` are dropped, `T[]` and
`Array<T>` read as `T`, the names are deduplicated in first-seen order and cut at `STATE_TYPES_MAX`.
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
    PRISMA_MODULE,
    PRISMA_OPS,
    REGISTER_DECORATORS,
    REGISTER_FIELDS,
    STATE_FACTORIES,
    TABLE_DECORATORS,
    gated,
)
from agentflow.graph_http_script import _CLASSES, SCAN, _items
from agentflow.graph_model import PRISMA_PREFIX, STATE_TYPES_MAX, TABLE_NAME, Import, State, Wire, ident

MEMBER_SCAN = 8192  # members of a class body examined for the handler's method
ARGUMENTS_MAX = 8  # arguments read of one handler decorator
_TYPE_NAMES = frozenset(("type_identifier", "nested_type_identifier", "generic_type"))
TYPE_VISITS = 256  # nodes of one type expression examined for the names in it
STATE_DEPTH = 4  # constants followed from an initial state to the type it is annotated with
_FUNCTION_VALUES = frozenset(("arrow_function", "function_expression", "function"))
_FIELDS = frozenset(("public_field_definition", "field_definition"))
_FUNCTIONS = frozenset(("function_declaration", "generator_function_declaration"))
_BUILTIN_TYPES = frozenset(("string", "number", "boolean", "Date", "Array", "Record", "Map", "Set", "Promise", "unknown",
                            "any", "null", "undefined", "void", "never", "object", "bigint", "symbol"))


class _Names:
    """What the file's imports make of a name: the library names it binds, and the namespaces it reaches them through."""

    def __init__(self, walk, lang: str, imports: Sequence[Import], gates: dict[str, tuple[str, ...]] | None = None) -> None:
        self.walk = walk
        self.gates = IMPORT_GATES.get(lang, {}) if gates is None else gates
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


def _modules(table: dict[str, str]) -> dict[str, tuple[str, ...]]:
    """An adapter table (`name -> module`) as the gates `_Names` reads (`name -> modules`)."""
    return {name: (module,) for name, module in table.items()}


def read(walk, root, imports: Sequence[Import]) -> tuple[list[Wire], dict[str, int]]:
    """The `register`, `handles`, `entity`, `query` and `table` wires of one TypeScript or JavaScript file, in document
    order, and the counts of what was dropped (`wires_skipped`, absent for none).

    `walk` is the file's `graph_syntax._Walk`; `root` is the tree's root node; `imports` are its imports. The caller cuts
    the list to `MAX_WIRES`. A file whose imports gate no name is not walked. Never raises on a tree."""
    lang = walk.lang
    prisma = any(i.module == PRISMA_MODULE for i in imports)
    tables = _Names(walk, lang, imports, _modules(TABLE_DECORATORS.get(lang, {})))
    orm = any(i.module in TABLE_DECORATORS.get(lang, {}).values() for i in imports)
    if not prisma and not orm and not any(gated(lang, name, imports) for name in IMPORT_GATES.get(lang, {})):
        return [], {}
    names = _Names(walk, lang, imports)
    out = _Out(walk)
    queried: set[tuple[str, str]] = set()
    # (node, the `export` statement's decorators around a class, the definition the node is inside, as `Class.method`)
    stack: list[tuple[object, tuple | None, str]] = [(root, None, "")]
    while stack:
        node, export, scope = stack.pop()
        kind = node.type
        inner = scope
        if kind in _CLASSES:
            _class(walk, node, export, lang, names, tables, out)
            inner = _name(walk, node) or scope
        elif kind == "variable_declarator":
            _model(walk, node, lang, names, out)
            inner = _defined(walk, node, scope)
        elif kind == "method_definition":
            member = _name(walk, node)
            inner = (f"{scope}.{member}" if scope else member) if member else scope
        elif kind in _FIELDS:
            inner = _field_scope(walk, node, scope)
        elif kind in _FUNCTIONS and not scope:
            inner = _name(walk, node) or scope
        elif prisma and kind == "call_expression":
            _query(walk, node, scope, queried, out)
        children = node.named_children
        if kind == "export_statement":
            decorators = tuple(islice((c for c in children if c.type == "decorator"), SCAN))
            stack.extend((c, (decorators,) if c.type in _CLASSES else None, inner) for c in reversed(children))
        else:
            stack.extend((c, None, inner) for c in reversed(children))
    out.wires.sort(key=lambda w: w.line)  # stable: a class's wire comes before those inside it
    return out.wires, ({"wires_skipped": out.skipped} if out.skipped else {})


def _name(walk, node) -> str:
    """The plain name a class, function or method node declares, or ""."""
    name = node.child_by_field_name("name")
    if name is None or name.type not in ("identifier", "type_identifier", "property_identifier"):
        return ""
    return walk.text(name)


def _defined(walk, node, scope: str) -> str:
    """The definition a `variable_declarator` opens: `const f = () => ...` at the top level is `f`; any other keeps `scope`."""
    value = node.child_by_field_name("value")
    name = node.child_by_field_name("name")
    if scope or value is None or name is None or name.type != "identifier" or value.type not in _FUNCTION_VALUES:
        return scope
    return walk.text(name)


def _field_scope(walk, node, scope: str) -> str:
    """A class field holding a function is a method of its class (`create = async () => ...`); any other keeps `scope`."""
    value, name = node.child_by_field_name("value"), node.child_by_field_name("name")
    if not scope or value is None or value.type not in _FUNCTION_VALUES or name is None or name.type != "property_identifier":
        return scope
    return f"{scope}.{walk.text(name)}"


def _query(walk, node, scope: str, queried: set[tuple[str, str]], out: _Out) -> None:
    """The `query` wire of `<x>.<model>.<op>(...)`, `op` a `PRISMA_OPS` name; a call inside no definition gives none."""
    function = node.child_by_field_name("function")
    if not scope or function is None or function.type != "member_expression":
        return
    op, receiver = function.child_by_field_name("property"), function.child_by_field_name("object")
    if op is None or op.type != "property_identifier" or walk.text(op) not in PRISMA_OPS:
        return
    if receiver is None or receiver.type != "member_expression":
        return
    model = receiver.child_by_field_name("property")
    if model is None or model.type != "property_identifier":
        return
    name = walk.text(model)
    if TABLE_NAME.fullmatch(name) is None or ident(scope) is None:
        out.skipped += 1
        return
    if (scope, name) not in queried:
        queried.add((scope, name))
        out.wires.append(Wire("query", scope, PRISMA_PREFIX + name, walk.line(node.start_point[0])))


def _table(walk, deco, call, cname: str, out: _Out) -> None:
    """The `table` wire of `@Entity("t")` or `@Entity({ name: "t" })` on the class `cname`; only a plain literal is a name."""
    args = call.child_by_field_name("arguments")
    first = _items(args, 1)[0] if args is not None and args.type == "arguments" else []
    if not first:
        return
    value = first[0]
    if value.type == "object":
        value = _pairs(walk, value)[0].get("name")
    table = walk.string(value) if value is not None else None
    if table is None:
        return
    if TABLE_NAME.fullmatch(table) is None or ident(cname) is None:
        out.skipped += 1
        return
    out.wires.append(Wire("table", cname, table, walk.line(deco.start_point[0])))


def _class(walk, node, export, lang: str, names: _Names, tables: _Names, out: _Out) -> None:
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
        function = call.child_by_field_name("function")
        name = names.of(function)
        if name in REGISTER_DECORATORS[lang]:
            _providers(walk, call, lang, out)
        elif name in HANDLER_DECORATORS[lang] and cname:
            messages.extend(_decorator_messages(walk, call, HANDLER_DECORATORS[lang][name], out))
        elif tables.of(function) in TABLE_DECORATORS[lang] and cname:
            _table(walk, deco, call, cname, out)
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


# --- client state (K9e) ---


def _collect(walk, node, found: list[str]) -> None:
    """Append to `found` the type names written in the type expression `node`, in document order (at most `TYPE_VISITS`
    nodes are examined): a `T[]` or `Array<T>` reads as `T`, and a builtin, a primitive or a name the model refuses is dropped."""
    stack = [node]
    visits = 0
    while stack and visits < TYPE_VISITS:
        current = stack.pop()
        visits += 1
        name = None
        if current.type == "type_identifier":
            name = walk.text(current)
        elif current.type == "nested_type_identifier":
            got = walk.type_name(current)
            name = got[0] if got is not None else None
        else:
            stack.extend(reversed(current.named_children[:SCAN]))
            continue
        if name is not None and name not in _BUILTIN_TYPES and ident(name) is not None and name not in found:
            found.append(name)


def _declared_type(walk, value, consts: dict, found: list[str], depth: int = STATE_DEPTH) -> None:
    """The type an initial-state expression is written with: the `as T` or `satisfies T` of `value`, the annotation of the
    same-file `const` it names (or that constant's own `as T`, up to `STATE_DEPTH` constants), a function's return type."""
    if value is None or depth == 0:
        return
    kind = value.type
    if kind in ("as_expression", "satisfies_expression"):
        if value.named_child_count > 1 and value.named_child(1).type not in ("const", "predefined_type"):
            _collect(walk, value.named_child(1), found)
    elif kind == "parenthesized_expression" and value.named_child_count:
        _declared_type(walk, value.named_child(0), consts, found, depth - 1)
    elif kind in ("identifier", "shorthand_property_identifier"):
        target = consts.get(walk.text(value))
        if target is None:
            return
        annotation = target.child_by_field_name("type")
        if annotation is not None:
            _collect(walk, annotation, found)
        else:
            _declared_type(walk, target.child_by_field_name("value"), consts, found, depth - 1)
    elif kind in _FUNCTION_VALUES or kind == "method_definition":
        returned = value.child_by_field_name("return_type")
        if returned is not None:
            _collect(walk, returned, found)
        elif kind != "method_definition":
            _declared_type(walk, value.child_by_field_name("body"), consts, found, depth - 1)


def _members(walk, obj) -> dict[str, object]:
    """The `key: value` pairs and the methods of an object literal, by plain name, the first `SCAN` positions of it."""
    out: dict[str, object] = {}
    for item in _items(obj, SCAN)[0]:
        if item.type == "pair":
            key, value = item.child_by_field_name("key"), item.child_by_field_name("value")
        elif item.type == "method_definition":
            key, value = item.child_by_field_name("name"), item
        elif item.type == "shorthand_property_identifier":  # `{ initialState }`
            out.setdefault(walk.text(item), item)
            continue
        else:
            continue
        if key is not None and value is not None and key.type == "property_identifier":
            out.setdefault(walk.text(key), value)
    return out


def _factory_call(call):
    """The call that names the factory: `create<T>()(...)` is a call of `create<T>()`; None past four nested calls."""
    for _ in range(4):
        function = call.child_by_field_name("function")
        if function is None:
            return None
        if function.type != "call_expression":
            return call
        call = function
    return None


def _argument(call, index: int):
    args = call.child_by_field_name("arguments")
    given = _items(args, index + 1)[0] if args is not None and args.type == "arguments" else []
    return given[index] if len(given) > index else None


def _state_expression(walk, factory: str, call, consts: dict, found: list[str]) -> None:
    """The types of the initial state a factory call names, after its type arguments."""
    if factory == "createSlice":
        options = _argument(call, 0)
        key = "initialState"
    elif factory == "defineStore":
        options = next((a for a in (_argument(call, 1), _argument(call, 0)) if a is not None and a.type == "object"), None)
        key = "state"
    elif factory == "createFeature":
        options = _argument(call, 0)
        key = "reducer"
    else:
        return
    if options is None or options.type != "object":
        return
    value = _members(walk, options).get(key)
    if value is None:
        return
    if factory == "createFeature":  # the reducer is `createReducer(initialState, ...)`
        reducer = value if value.type == "call_expression" else None
        function = reducer.child_by_field_name("function") if reducer is not None else None
        if reducer is None or function is None or function.type != "identifier" or walk.text(function) != "createReducer":
            return
        value = _argument(reducer, 0)
    _declared_type(walk, value, consts, found)


def _fields_of(walk, declaration, found: list[str]) -> None:
    """Append the type names the same-file `interface` or type alias `declaration` writes in its body."""
    body = declaration.child_by_field_name("body" if declaration.type == "interface_declaration" else "value")
    if body is not None:
        _collect(walk, body, found)


def states(walk, root, imports: Sequence[Import]) -> tuple[list[State], dict[str, int]]:
    """The `State`s of one TypeScript or JavaScript file, in document order, and the counts of what was dropped.

    `walk` is the file's `graph_syntax._Walk`; `root` is the tree's root node; `imports` are its imports. The caller cuts the
    list to `STATES_MAX`. A file importing none of `STATE_FACTORIES`' modules is not walked. Never raises on a tree."""
    lang = walk.lang
    factories = STATE_FACTORIES.get(lang, {})
    if not any(i.module in factories.values() for i in imports):
        return [], {}
    names = _Names(walk, lang, imports, _modules(factories))
    consts: dict[str, object] = {}
    declarations: dict[str, object] = {}
    found: list[tuple[object, str, object]] = []  # (declarator, factory name, the factory's call)
    stack = [root]
    while stack:
        node = stack.pop()
        kind = node.type
        if kind == "variable_declarator":
            name, value = node.child_by_field_name("name"), node.child_by_field_name("value")
            if name is not None and name.type == "identifier":
                consts.setdefault(walk.text(name), node)
                call = _factory_call(value) if value is not None and value.type == "call_expression" else None
                factory = names.of(call.child_by_field_name("function")) if call is not None else None
                if factory in factories:
                    found.append((node, factory, call))
        elif kind in ("interface_declaration", "type_alias_declaration"):
            name = node.child_by_field_name("name")
            if name is not None:
                declarations.setdefault(walk.text(name), node)
        stack.extend(reversed(node.named_children))
    out: list[State] = []
    skipped = 0
    for declarator, factory, call in found:
        name = walk.text(declarator.child_by_field_name("name"))
        if ident(name) is None:
            skipped += 1
            continue
        types: list[str] = []
        targs = call.child_by_field_name("type_arguments")
        if targs is not None:
            _collect(walk, targs, types)
        _state_expression(walk, factory, call, consts, types)
        for first in list(types):  # one level of fields, from a same-file declaration
            declaration = declarations.get(first)
            if declaration is not None and len(types) < STATE_TYPES_MAX:
                _fields_of(walk, declaration, types)
        out.append(State(name, walk.line(declarator.start_point[0]), tuple(types[:STATE_TYPES_MAX])))
    out.sort(key=lambda state: state.line)
    return out, ({"states_skipped": skipped} if skipped else {})
