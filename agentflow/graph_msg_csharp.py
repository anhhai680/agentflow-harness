"""C#'s message consumers (`msg` routes) and publishes (`msg` calls), from the messaging libraries' own names.

`read` is called by `graph_syntax_csharp.Walk.facts` in the worker. It reads the tree only: it follows no file, include or
URL, evaluates nothing, and keeps an explicit stack. Every list it reads (a base list, an argument list, an initializer) is
bounded by `SCAN` before it is iterated, and the caller's `Found.notes()` cuts the routes at `MAX_ROUTES` and the calls at
`MAX_CALLS`. It uses the standard library, `graph_model`, `graph_http`, `graph_bind` and the C# readers beside it only.

A library's rows are read only in a file with a `using` of one of its namespaces (`graph_bind.MSG_GATES`); the rows are
`graph_bind`'s tables, so no library name is written here.

- A typed consumer is a class whose base list has `IConsumer<T>` (MassTransit) or `IHandleMessages<T>` (NServiceBus): a
  route named `type:<simple name of T>`, at the class's line, handled by the class's `Consume` or `Handle` method (the
  class itself when it has none). A typed publish is `Publish<T>(...)`, `Publish(new T(...))` or `Send(new T(...))`: a
  call of the same name.
- A named call takes its first literal argument (or the one labelled with a name's usual label). `BasicPublish(exchange,
  routingKey)` takes the exchange, or the routing key when the exchange is `""`. An AWS call takes the literal
  `QueueUrl` or `TopicArn` member of the request object it is given, or a literal first argument.
- A registered consumer (`CreateProcessor`, `BasicConsume`, `Subscribe`, `ReceiveMessageAsync`) is a route at the call's
  line. A Service Bus processor's handler is the method named by `<processor>.ProcessMessageAsync += H`, matched by the
  variable the processor is kept in (in the same type); a lambda, or anything else, gives no handler.

A name that is not wholly literal (a hole, a concatenation past `OPERANDS_MAX`, a name of a variable) gives no fact and no
note. A literal that `graph_http.message_name` refuses (a wildcard, a token, a name over 200 characters, an empty one) gives
no fact and is counted (`routes_skipped` or `calls_skipped`). Only a name `message_name` returned, or a name `ident` kept,
is ever stored: a URL keeps its last path segment and an ARN what follows its last `:`, so no host, account or credential
crosses.
"""

from __future__ import annotations

from collections.abc import Sequence

from agentflow.graph_bind import MSG_CONSUMER_BASES, MSG_GATES, MSG_PUBLISH_NAMED, MSG_PUBLISH_TYPED, MSG_REGISTER
from agentflow.graph_bind_csharp import _base_nodes, _defines, _generic
from agentflow.graph_http import Found, imports_any, message_name
from agentflow.graph_http_csharp import _TYPES, SCAN, _first_arguments, _literal, _method_name
from agentflow.graph_model import NAME_MAX, SIGNATURE_MAX, Call, Import, Route, ident, text

LANG = "csharp"
ARGS = 6  # arguments read of one call
NAME_LABELS = frozenset({"queue", "queueName", "topic", "entityName", "name"})  # a first argument written `label: "..."`
REQUEST_MEMBERS = frozenset({"QueueUrl", "TopicArn"})  # the members of an AWS request that name where it goes
PROCESSOR_EVENT = "ProcessMessageAsync"  # Azure Service Bus's processor event, `processor.ProcessMessageAsync += H`
_OBJECTS = frozenset(("object_creation_expression", "implicit_object_creation_expression"))


def read(walk, root, imports: Sequence[Import]) -> Found:
    """The message routes and calls of one C# file, and the counts of what was dropped.

    `walk` is the file's `graph_syntax_csharp.Walk`; `root` is the tree's root node. Never raises on a tree."""
    found = Found()
    on = {library for library, spaces in MSG_GATES[LANG].items() if imports_any(imports, spaces)}
    if not on:
        return found
    handled: dict[tuple[str, str], str] = {}  # (enclosing type, processor variable) -> the handler it is given
    pending: list[tuple[str, int, tuple[str, str] | None]] = []  # (name, line, handler key) of a registered consumer
    stack: list[tuple[object, str]] = [(root, "")]  # (node, the qualified prefix of the types around it)
    while stack:
        node, outer = stack.pop()
        kind = node.type
        if kind in _TYPES:
            name_node = node.child_by_field_name("name")
            outer = (outer + (walk.text(name_node) if name_node is not None else "") + ".")[: NAME_MAX + 1]
            if kind == "class_declaration":
                _consumer(walk, node, outer[:-1], on, found)
        elif kind == "invocation_expression":
            _invocation(walk, node, outer, on, found, pending)
        elif kind == "assignment_expression" and "servicebus" in on:
            _handler_event(walk, node, outer, handled)
        stack.extend((child, outer) for child in reversed(node.named_children))
    for name, line, key in pending:
        handler = handled.get(key, "") if key is not None else ""
        found.routes.append(_route(name, line, handler))
    found.routes.sort(key=lambda r: r.line)  # stable: a class's routes keep the order of its base list
    found.calls.sort(key=lambda c: c.line)
    return found


def _route(name: str, line: int, handler: str) -> Route:
    return Route("msg", "", name, "", line, text(f"consume {name}", SIGNATURE_MAX), "", handler)


def _checked(raw: str | None, found: Found, kind: str) -> str | None:
    """`raw` as a message name; None for no literal (no fact, no note) or for one `message_name` refuses (counted)."""
    if raw is None:
        return None
    name = message_name(raw)
    if name is None:
        found.skip(kind)
    return name


# --- typed consumers and publishes ---


def _consumer(walk, node, qualified: str, on: set[str], found: Found) -> None:
    """A route for each `IConsumer<T>` or `IHandleMessages<T>` in the base list of the class `node`, named `qualified`."""
    bases = MSG_CONSUMER_BASES[LANG]
    body = node.child_by_field_name("body")
    seen: set[str] = set()
    for base in _base_nodes(walk, node):
        head, args = _generic(walk, base)
        row = bases.get(head)
        if row is None or row[0] not in on or len(args) != 1:
            continue
        simple = _generic(walk, args[0])[0]
        if not simple:  # a predefined type, an array or a shape that is no name
            continue
        name = _checked(f"type:{simple}", found, "routes")
        if name is None or name in seen:
            continue
        handler = f"{qualified}.{row[1]}" if body is not None and _defines(walk, body, row[1]) else qualified
        if ident(handler) is None:
            found.skip("routes")
            continue
        seen.add(name)
        found.routes.append(_route(name, walk.line(node.start_point[0]), handler))


def _typed(walk, node, args) -> str:
    """`type:<T>` of a typed publish: `Publish<T>(...)`'s argument, or the type `new T(...)` builds; "" for neither."""
    func = node.child_by_field_name("function")
    name = func.child_by_field_name("name") if func is not None else None
    if name is not None and name.type == "generic_name":
        _, given = _generic(walk, name)
        simple = _generic(walk, given[0])[0] if len(given) == 1 else ""
    else:
        first = _first_arguments(args, 1) if args is not None else []
        built = first[0][1] if first else None
        made = built.child_by_field_name("type") if built is not None and built.type == "object_creation_expression" else None
        simple = _generic(walk, made)[0]
    return f"type:{simple}" if simple else ""


# --- named calls ---


def _positional(walk, args) -> tuple[list[object], dict[str, object]]:
    """The first `ARGS` arguments of a call: the expressions written without a label, in order, and by label."""
    plain: list[object] = []
    labelled: dict[str, object] = {}
    for label, expr in (_first_arguments(args, ARGS) if args is not None else []):
        if label is None:
            plain.append(expr)
        else:
            labelled.setdefault(walk.text(label), expr)
    return plain, labelled


def _first_name(walk, args) -> str | None:
    """The literal first argument of a call (or the one a usual label names), None for anything else."""
    given = _first_arguments(args, 1) if args is not None else []
    if not given:
        return None
    label, expr = given[0]
    if label is not None and walk.text(label) not in NAME_LABELS:
        return None
    return _literal(walk, expr)


def _member(walk, creation, names) -> str | None:
    """The literal a request object's initializer gives its first member in `names`, None for none."""
    init = None
    for i in range(min(creation.child_count, SCAN)):
        child = creation.child(i)
        if child is not None and child.type == "initializer_expression":
            init = child
            break
    if init is None:
        return None
    for i in range(min(init.child_count, SCAN)):
        item = init.child(i)
        if item is None or item.type != "assignment_expression":
            continue
        left = item.child_by_field_name("left")
        if left is not None and left.type == "identifier" and walk.text(left) in names:
            return _literal(walk, item.child_by_field_name("right"))
    return None


def _aws_name(walk, args) -> str | None:
    """The queue or topic an AWS call names: a request object's `QueueUrl` or `TopicArn`, or a literal first argument."""
    given = _first_arguments(args, 1) if args is not None else []
    if not given:
        return None
    expr = given[0][1]
    if expr.type in _OBJECTS:
        return _member(walk, expr, REQUEST_MEMBERS)
    return _literal(walk, expr)


def _rabbit_publish(walk, args) -> str | None:
    """A `BasicPublish`'s exchange, or its routing key when the exchange is `""`; None when either one that is needed is
    not a literal."""
    plain, labelled = _positional(walk, args)
    exchange = labelled.get("exchange", plain[0] if plain else None)
    if exchange is None:
        return None
    given = _literal(walk, exchange)
    if given is None or given != "":
        return given
    routing = labelled.get("routingKey")
    if routing is None:
        at = 0 if "exchange" in labelled else 1  # the exchange took the first positional slot unless it was labelled
        routing = plain[at] if 0 <= at < len(plain) else None
    return _literal(walk, routing) if routing is not None else None


def _name_of(walk, library: str, method: str, args) -> str | None:
    if library == "aws":
        return _aws_name(walk, args)
    if library == "rabbitmq" and method == "BasicPublish":
        return _rabbit_publish(walk, args)
    return _first_name(walk, args)


# --- the processor's handler ---


def _last_name(walk, node) -> str:
    """The last identifier of a variable, a field or `this.field`, "" for any other shape."""
    if node is not None and node.type == "member_access_expression":
        node = node.child_by_field_name("name")
    return walk.text(node) if node is not None and node.type == "identifier" else ""


def _kept_in(walk, node) -> str:
    """The name of the variable or field the call `node` is stored in (`var p = ...`, `p = ...`), "" for none."""
    parent = node.parent
    if parent is not None and parent.type == "equals_value_clause":  # the grammar may put the clause between the two
        parent = parent.parent
    if parent is not None and parent.type == "variable_declarator":
        return _last_name(walk, parent.child_by_field_name("name"))
    if parent is not None and parent.type == "assignment_expression" and parent.child_by_field_name("right") == node:
        return _last_name(walk, parent.child_by_field_name("left"))
    return ""


def _handler_name(walk, expr) -> str:
    """The method a `+=` is given: a method group (`H`, `this.H`) or a dotted name as written; "" for a lambda."""
    if expr is None or expr.type not in ("identifier", "member_access_expression"):
        return ""
    if expr.type == "member_access_expression":
        owner = expr.child_by_field_name("expression")
        if owner is not None and walk.text(owner) == "this":
            expr = expr.child_by_field_name("name")
            return walk.text(expr) if expr is not None and expr.type == "identifier" else ""
    return ident(walk.text(expr)) or ""


def _handler_event(walk, node, outer: str, handled: dict[tuple[str, str], str]) -> None:
    """`<processor>.ProcessMessageAsync += H` records H for the processor variable, in the type around it."""
    op = node.child_by_field_name("operator")
    left = node.child_by_field_name("left")
    if op is None or op.type != "+=" or left is None or left.type != "member_access_expression":
        return
    event = left.child_by_field_name("name")
    if event is None or walk.text(event) != PROCESSOR_EVENT:
        return
    variable = _last_name(walk, left.child_by_field_name("expression"))
    if variable:
        handled.setdefault((outer, variable), _handler_name(walk, node.child_by_field_name("right")))


# --- calls ---


def _invocation(walk, node, outer: str, on: set[str], found: Found, pending: list) -> None:
    method = _method_name(walk, node)
    if not method:
        return
    args = node.child_by_field_name("arguments")
    line = walk.line(node.start_point[0])
    libraries = MSG_PUBLISH_TYPED[LANG].get(method)
    if libraries is not None and on.intersection(libraries):
        name = _typed(walk, node, args)
        checked = _checked(name, found, "calls") if name else None
        if checked is not None:
            found.calls.append(Call("", checked, line, "client", "msg"))
        return
    library = MSG_REGISTER[LANG].get(method)
    if library is not None and library in on:
        name = _checked(_name_of(walk, library, method, args), found, "routes")
        if name is not None:
            key = (outer, _kept_in(walk, node)) if method == "CreateProcessor" else None
            pending.append((name, line, key if key is not None and key[1] else None))
        return
    library = MSG_PUBLISH_NAMED[LANG].get(method)
    if library is not None and library in on:
        name = _checked(_name_of(walk, library, method, args), found, "calls")
        if name is not None:
            found.calls.append(Call("", name, line, "client", "msg"))
