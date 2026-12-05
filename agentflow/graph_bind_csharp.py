"""C#'s dependency injection, mediator handlers and EF Core entity sets, as `Wire`s, from tree-sitter nodes.

`read` is called by `graph_syntax_csharp.Walk.facts` in the worker, over the same tree `graph_http_csharp` and
`graph_pages_csharp` read. It never evaluates, imports or resolves anything and keeps an explicit stack. It reads at
most `SCAN` positions of every list it iterates, but for the members of a type's body (`MEMBER_SCAN`: a `DbContext`
can hold hundreds of sets, and the body is one linear list), so a hostile file costs a count and not time or a crash.
It uses the standard library, `graph_bind`, `graph_http_csharp` and `graph_model` only.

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

A type name is its qualified name when it is written so (a generic type is its head: `typeof(IRepo<>)` is `IRepo`). A
type the model would refuse (a predefined type, an alias-qualified or verbatim name, a name past the cap) drops the wire
and adds one to the `wires_skipped` count that `read` returns.
"""

from __future__ import annotations

from agentflow.graph_bind import ENTITY_CONTAINERS, ENTITY_SETS, HANDLER_BASES, REGISTER
from agentflow.graph_http_csharp import _TYPES, SCAN, _first_arguments, _method_name
from agentflow.graph_model import NAME_MAX, Wire, ident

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


def _class(walk, node, qualified: str, wires: list[Wire]) -> int:
    bases = [_generic(walk, base) for base in _base_nodes(walk, node)]
    skipped = _handles(walk, node, qualified, bases, wires)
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
    stack: list[tuple[object, str]] = [(root, "")]  # (node, the qualified prefix of the types around it)
    while stack:
        node, outer = stack.pop()
        kind = node.type
        if kind in _TYPES:
            name_node = node.child_by_field_name("name")
            outer = (outer + (walk.text(name_node) if name_node is not None else "") + ".")[: NAME_MAX + 1]
            if kind == "class_declaration":
                skipped += _class(walk, node, outer[:-1], wires)
        elif kind == "invocation_expression":
            skipped += _register(walk, node, wires)
        stack.extend((child, outer) for child in reversed(node.named_children))
    wires.sort(key=lambda w: w.line)  # stable: a class's wire comes before those inside it
    return wires, ({"wires_skipped": skipped} if skipped else {})
