"""C#'s dependency injection, mediator handlers and EF Core entity sets, as `Wire`s, from tree-sitter nodes.

`read` is called by `graph_syntax_csharp.Walk.facts` in the worker, over the same tree `graph_http_csharp` and
`graph_pages_csharp` read. It never evaluates, imports or resolves anything and keeps an explicit stack. It reads at
most `SCAN` positions of every list it iterates, but for the members of a type's body (`MEMBER_SCAN`: a `DbContext`
can hold hundreds of sets, and the body is one linear list), so a hostile file costs a count and not time or a crash.
It uses the standard library, `graph_bind`, `graph_http`, `graph_http_csharp` and `graph_model` only.

The gate of every rule is the library's own names, the tables of `graph_bind` (`REGISTER`, `HANDLER_BASES`,
`ENTITY_CONTAINERS`, `ENTITY_SETS`), never the shape of a call or a class: the same text in a method, or a class, that
the tables do not name gives no wire.

- `register`: `<x>.AddScoped<I, T>()` and `<x>.AddScoped(typeof(I), typeof(T))`, for a method name of `REGISTER`, give
  `Wire("register", I, T, line)`. A form with one type (`AddScoped<T>()`, `AddScoped(typeof(I), sp => ...)`) gives none.
  A self-registration (`I` is `T`) is kept: the resolver drops it.
- `handles`: a class whose base list names a key of `HANDLER_BASES` with one or two generic arguments gives
  `Wire("handles", <first argument>, "<Class>.Handle", line)` when the class defines that method itself, else
  `"<Class>"` (a nested class is named through its outer types, as a definition is).
- `entity`: in a class whose base list names a row of `ENTITY_CONTAINERS`, bare or generic, a property or field typed
  with a generic type of `ENTITY_SETS` and one argument (`DbSet<Order>`) gives `Wire("entity", "<Class>.<Member>",
  <argument>, line)`.
- `table` (K9e): a class carrying `[Table("name")]` (`TABLE_ATTRIBUTES`, in a file with a `using` of `TABLE_GATES`) gives
  `Wire("table", "<Namespace>.<Class>", "name", line)` for its first positional string-literal argument when the name
  matches `graph_model.TABLE_NAME`; a name that fails it, or a qualified name the model would refuse, drops the wire and is
  counted. Only that argument is read: `Schema = "..."` and every other value never leave the file.

`is_snapshot` says whether a file is an EF Core model snapshot (its name ends `SNAPSHOT_SUFFIX` and a class has a
`SNAPSHOT_BASE` base); `graph_syntax_csharp` then gives its text to `graph_schema.snapshot`, and no other file.

A type name is its qualified name when it is written so (a generic type is its head: `typeof(IRepo<>)` is `IRepo`). A
type the model would refuse (a predefined type, an alias-qualified or verbatim name, a name past the cap) drops the wire
and adds one to the `wires_skipped` count that `read` returns.
"""

from __future__ import annotations

from bisect import bisect_right

from agentflow.graph_bind import (
    ENTITY_CONTAINERS,
    ENTITY_SETS,
    HANDLER_BASES,
    REGISTER,
    SNAPSHOT_BASE,
    SNAPSHOT_SUFFIX,
    TABLE_ATTRIBUTES,
    TABLE_GATES,
)
from agentflow.graph_http import imports_any
from agentflow.graph_http_csharp import _TYPES, SCAN, _arguments, _attributes, _first_arguments, _literal, _method_name
from agentflow.graph_model import NAME_MAX, TABLE_NAME, Wire, ident

LANG = "csharp"
MEMBER_SCAN = 8192  # members of a type's body examined for a `Handle` method or an entity set
_ARGS = 3  # generic arguments read of one type: more than two is a shape no rule takes


def _generic(walk, node) -> tuple[str, list]:
    """`(simple name, generic argument nodes)` of a written type: a plain, generic or qualified name (its last link), a
    nullable `?` removed. The arguments are the first `_ARGS` named positions of its argument list. `("", [])` for any
    other shape."""
    while node is not None and node.type == "nullable_type":
        node = node.child_by_field_name("type") or next(iter(node.named_children), None)
    if node is not None and node.type == "qualified_name":
        node = node.child_by_field_name("name")
    if node is None:
        return "", []
    if node.type == "identifier":
        return walk.text(node), []
    if node.type != "generic_name":
        return "", []
    head = None
    args: list = []
    for i in range(min(node.child_count, SCAN)):
        child = node.child(i)
        if child is None:
            continue
        if child.type == "identifier" and head is None:
            head = child
        elif child.type == "type_argument_list":
            for j in range(min(child.child_count, SCAN)):
                arg = child.child(j)
                if arg is not None and arg.is_named and arg.type != "comment":
                    args.append(arg)
                    if len(args) >= _ARGS:
                        break
            break
    return (walk.text(head) if head is not None else ""), args


def _name(walk, node) -> str | None:
    """The model's name of the type written at `node`, or None when it is none (see the module docstring)."""
    got = walk.type_of(node)
    return ident(got[0]) if got is not None else None


def _base_nodes(walk, node) -> list:
    """The types of a class's base list (the first `SCAN` of them), a primary constructor's base call unwrapped."""
    out: list = []
    for i in range(min(node.child_count, SCAN)):
        lst = node.child(i)
        if lst is None or lst.type != "base_list":
            continue
        for j in range(min(lst.child_count, SCAN)):
            base = lst.child(j)
            if base is not None and base.type == "primary_constructor_base_type":
                base = base.child_by_field_name("type")
            if base is not None and base.is_named and base.type != "comment":
                out.append(base)
        break
    return out


def _register(walk, node, wires: list[Wire]) -> int:
    """The `register` wire of the invocation `node`, if it has one; 1 when it names a type the model refuses."""
    if _method_name(walk, node) not in REGISTER[LANG]:
        return 0
    func = node.child_by_field_name("function")
    name = func.child_by_field_name("name") if func is not None else None
    types: list = []
    if name is not None and name.type == "generic_name":
        types = _generic(walk, name)[1]
    else:
        args = node.child_by_field_name("arguments")
        given = _first_arguments(args, 2) if args is not None else []
        if len(given) == 2 and all(expr.type == "typeof_expression" for _, expr in given):
            types = [expr.child_by_field_name("type") for _, expr in given]
    if len(types) != 2 or None in types:
        return 0
    src, dst = _name(walk, types[0]), _name(walk, types[1])
    if src is None or dst is None:
        return 1
    wires.append(Wire("register", src, dst, walk.line(node.start_point[0])))
    return 0


def _defines(walk, body, method: str) -> bool:
    """Whether the class body `body` has a method named `method` of its own."""
    for member in body.named_children[:MEMBER_SCAN]:
        if member.type == "method_declaration":
            name = member.child_by_field_name("name")
            if name is not None and walk.text(name) == method:
                return True
    return False


def _handles(walk, node, qualified: str, bases: list[tuple[str, list]], wires: list[Wire]) -> int:
    """The `handles` wires of the class `node`, named `qualified`; the number of wires the model would refuse."""
    skipped = 0
    body = node.child_by_field_name("body")
    for base, args in bases:
        method = HANDLER_BASES[LANG].get(base)
        if method is None or not 1 <= len(args) <= 2:
            continue
        message = _name(walk, args[0])
        dst = f"{qualified}.{method}" if body is not None and _defines(walk, body, method) else qualified
        if message is None or ident(dst) is None:
            skipped += 1
            continue
        wires.append(Wire("handles", message, dst, walk.line(node.start_point[0])))
    return skipped


def _entities(walk, node, qualified: str, wires: list[Wire]) -> int:
    """The `entity` wires of the members of the class `node`, named `qualified`; the number the model would refuse."""
    body = node.child_by_field_name("body")
    if body is None:
        return 0
    skipped = 0
    for member in body.named_children[:MEMBER_SCAN]:
        if member.type == "property_declaration":
            members = [(member.child_by_field_name("name"), member.child_by_field_name("type"), member)]
        elif member.type == "field_declaration":
            members = []
            for decl in member.named_children[:SCAN]:
                if decl.type != "variable_declaration":
                    continue
                typ = decl.child_by_field_name("type")
                members.extend((d.child_by_field_name("name"), typ, d) for d in decl.named_children[:SCAN]
                               if d.type == "variable_declarator")
        else:
            continue
        for name_node, typ, at in members:
            if name_node is None or typ is None:
                continue
            head, args = _generic(walk, typ)
            if head not in ENTITY_SETS[LANG] or len(args) != 1:
                continue
            entity = _name(walk, args[0])
            src = f"{qualified}.{walk.text(name_node)}"
            if entity is None or ident(src) is None:
                skipped += 1
                continue
            wires.append(Wire("entity", src, entity, walk.line(at.start_point[0])))
    return skipped


def _table(walk, node, qualified: str, spaces: list[tuple[int, str]], wires: list[Wire]) -> int:
    """The `table` wire of the class `node`, named `qualified` inside its namespace; 1 when it names what the model refuses."""
    found, _, _ = _attributes(walk, node, TABLE_ATTRIBUTES[LANG], 1)
    if not found or not imports_any(walk.imports, TABLE_GATES[LANG]):
        return 0
    attr = found[0][1]
    args, _ = _arguments(walk, attr)
    if not args or args[0][0] is not None:  # the first argument is positional, or there is no name to read
        return 0
    table = _literal(walk, args[0][1])
    if table is None:
        return 0
    at = bisect_right(spaces, (node.start_byte, "\uffff")) - 1
    space = spaces[at][1] if at >= 0 else ""
    src = f"{space}.{qualified}" if space else qualified
    if TABLE_NAME.fullmatch(table) is None or ident(src) is None:
        return 1
    wires.append(Wire("table", src, table, walk.line(attr.start_point[0])))
    return 0


def _class(walk, node, qualified: str, spaces: list[tuple[int, str]], wires: list[Wire]) -> int:
    bases = [_generic(walk, base) for base in _base_nodes(walk, node)]
    skipped = _handles(walk, node, qualified, bases, wires)
    skipped += _table(walk, node, qualified, spaces, wires)
    if any(name in ENTITY_CONTAINERS[LANG] for name, _ in bases):
        skipped += _entities(walk, node, qualified, wires)
    return skipped


def read(walk, root) -> tuple[list[Wire], dict[str, int]]:
    """The `register`, `handles` and `entity` wires of one C# file, in document order, and the counts of what was dropped
    (`wires_skipped`, absent for none).

    `walk` is the file's `graph_syntax_csharp.Walk`; `root` is the tree's root node. The caller cuts the list to
    `MAX_WIRES`. Never raises on a tree."""
    wires: list[Wire] = []
    skipped = 0
    spaces = sorted(walk.type_ns)  # (start byte, namespace) of each top-level type: a class is in the last one before it
    stack: list[tuple[object, str]] = [(root, "")]  # (node, the qualified prefix of the types around it)
    while stack:
        node, outer = stack.pop()
        kind = node.type
        if kind in _TYPES:
            name_node = node.child_by_field_name("name")
            outer = (outer + (walk.text(name_node) if name_node is not None else "") + ".")[: NAME_MAX + 1]
            if kind == "class_declaration":
                skipped += _class(walk, node, outer[:-1], spaces, wires)
        elif kind == "invocation_expression":
            skipped += _register(walk, node, wires)
        stack.extend((child, outer) for child in reversed(node.named_children))
    wires.sort(key=lambda w: w.line)  # stable: a class's wire comes before those inside it
    return wires, ({"wires_skipped": skipped} if skipped else {})


def is_snapshot(walk, root, path: str) -> bool:
    """Whether the file at `path` is an EF Core model snapshot: a name ending `SNAPSHOT_SUFFIX` and a class whose base
    list names `SNAPSHOT_BASE`. Never raises on a tree."""
    if not path.rsplit("/", 1)[-1].endswith(SNAPSHOT_SUFFIX):
        return False
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == "class_declaration" and any(_generic(walk, base)[0] == SNAPSHOT_BASE[LANG]
                                                      for base in _base_nodes(walk, node)):
            return True
        stack.extend(reversed(node.named_children))
    return False
