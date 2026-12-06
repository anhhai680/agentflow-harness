"""TypeScript and JavaScript's message consumers (`msg` routes) and publishes (`msg` calls), from the messaging libraries'
own names.

`read` is called by `graph_syntax._Walk.facts` in the worker. It reads the tree only: it follows no file, include or URL,
evaluates nothing, and keeps an explicit stack. Every list it reads (an argument list, an options object, a class body's
decorators) is bounded by `SCAN` before it is iterated, and the caller's `Found.notes()` cuts the routes at `MAX_ROUTES` and
the calls at `MAX_CALLS`. It uses the standard library, `graph_model`, `graph_http`, `graph_bind` and `graph_http_script`
only.

A library's rows are `graph_bind`'s tables, so no library name is written as a method here; they are read only in a file that
imports one of the library's modules (`graph_bind.gated`), and a decorator or a command class only under the name the
module exports (`@EventPattern` from `@nestjs/microservices`, `SendMessageCommand` from `@aws-sdk/client-sqs`):

- A decorated consumer is a method with `@EventPattern("n")` or `@MessagePattern("n")`: a route named by its first literal
  argument, at the first decorator's line, handled by `<Class>.<method>`. A `ClientProxy` publish is `.emit("n", ...)`, or
  `.send("n", ...)` with a literal first argument, on a receiver the file declares with that type (a field, a parameter or
  a local); an `emit` on any other receiver (an event emitter, say) is no fact.
- `channel.consume("q", h)` is a route at the call's line, handled by `h` (a name or member chain as written; a function
  written inline gives none). `sendToQueue("q")` and `publish(exchange, key)` are calls; `publish` takes the exchange, or
  the key when the exchange is `""`.
- Kafka's `consumer.subscribe({topic: "t"})` is a route (no handler: `run` gives it) and `producer.send({topic: "t"})` a call.
- Service Bus's `client.createReceiver("q")` is a route and `createSender("q")` a call. A receiver kept in a variable gets
  the handler `<receiver>.subscribe({processMessage: h})` names, matched by the variable in the same class; an inline
  function, or anything else, gives none.
- AWS's `new ReceiveMessageCommand({QueueUrl: "..."})` is a route and `new SendMessageCommand({QueueUrl: "..."})` and
  `new PublishCommand({TopicArn: "..."})` are calls.

A name that is not wholly literal (a hole, a concatenation, a name of a variable) gives no fact and no note. A literal that
`graph_http.message_name` refuses (a wildcard, a token, a name over 200 characters, an empty one) gives no fact and is
counted (`routes_skipped` or `calls_skipped`). Only a name `message_name` returned, or a name `ident` kept, is ever stored:
a URL keeps its last path segment and an ARN what follows its last `:`, so no host, account or credential crosses.
"""

from __future__ import annotations

from collections.abc import Sequence

from agentflow.graph_bind import (
    MSG_CONSUME_CALLS,
    MSG_DECORATORS,
    MSG_MODULES,
    MSG_PROXY_TYPES,
    MSG_PUBLISH_CALLS,
    gated,
)
from agentflow.graph_http import Found, message_name
from agentflow.graph_http_script import _CLASSES, _COMMENTS, SCAN, _handler_name, _items, _literal, _option
from agentflow.graph_model import SIGNATURE_MAX, Call, Import, Route, ident, text

ARGS = 3  # arguments read of one call
REQUEST_MEMBERS = ("QueueUrl", "TopicArn")  # the members of an AWS request that name where it goes
_AWAIT = "await_expression"


def read(walk, root, imports: Sequence[Import]) -> Found:
    """The message routes and calls of one TypeScript or JavaScript file, and the counts of what was dropped.

    `walk` is the file's `graph_syntax._Walk`; `root` is the tree's root node. Never raises on a tree."""
    found = Found()
    lang = walk.lang
    libraries = MSG_MODULES.get(lang, {})
    on = {library for library in libraries if gated(lang, library, imports)}
    if not on:
        return found
    reader = _Reader(walk, lang, imports, on, found)
    stack: list[tuple[object, str]] = [(root, "")]  # (node, the class around it)
    while stack:
        node, outer = stack.pop()
        kind = node.type
        if kind in _CLASSES:
            name_node = node.child_by_field_name("name")
            outer = walk.text(name_node) if name_node is not None else ""
            reader.decorated(node, outer)
        elif kind == "call_expression":
            reader.call(node, outer)
        elif kind == "new_expression":
            reader.command(node)
        stack.extend((child, outer) for child in reversed(node.named_children))
    for name, line, key in reader.pending:
        handler = reader.handled.get(key, "") if key is not None else ""
        found.routes.append(_route(name, line, handler))
    found.routes.sort(key=lambda r: r.line)  # stable: a class's routes keep their order
    found.calls.sort(key=lambda c: c.line)
    return found


def _route(name: str, line: int, handler: str) -> Route:
    return Route("msg", "", name, "", line, text(f"consume {name}", SIGNATURE_MAX), "", handler)


def _last_name(walk, node) -> str:
    """The last identifier of a variable, a field or `this.field`, "" for any other shape."""
    if node is not None and node.type == "member_expression":
        obj, prop = node.child_by_field_name("object"), node.child_by_field_name("property")
        node = prop if obj is not None and obj.type == "this" else None
    return walk.text(node) if node is not None and node.type in ("identifier", "property_identifier") else ""


def _kept_in(walk, node) -> str:
    """The name of the variable or field the call `node` is stored in (`const r = ...`, `this.r = ...`), "" for none."""
    parent = node.parent
    if parent is not None and parent.type == _AWAIT:
        node, parent = parent, parent.parent
    if parent is not None and parent.type == "variable_declarator" and parent.child_by_field_name("value") == node:
        return _last_name(walk, parent.child_by_field_name("name"))
    if parent is not None and parent.type == "assignment_expression" and parent.child_by_field_name("right") == node:
        return _last_name(walk, parent.child_by_field_name("left"))
    return ""


class _Reader:
    """The facts of one file, and what a later pass needs (the consumers waiting for their handler)."""

    def __init__(self, walk, lang: str, imports: Sequence[Import], on: set[str], found: Found) -> None:
        self.walk, self.on, self.found = walk, on, found
        self.lang = lang
        self.consume = MSG_CONSUME_CALLS[lang]
        self.publish = MSG_PUBLISH_CALLS[lang]
        modules = MSG_MODULES[lang]
        rows = {**MSG_DECORATORS[lang], **self.consume, **self.publish}
        # a local name -> the exported name it was imported as, for a name the library's own module exports
        self.bound = {i.alias: i.name for i in imports
                      if i.alias and i.name in rows and i.module in modules.get(rows[i.name], ())}
        proxies = MSG_PROXY_TYPES[lang]
        self.proxies = {i.alias for i in imports
                        if i.alias and i.name in proxies and i.module in modules.get("nest", ())}
        self.binds = getattr(walk, "binds", ())
        self.handled: dict[tuple[str, str], str] = {}  # (class, receiver variable) -> the handler it is given
        self.pending: list[tuple[str, int, tuple[str, str] | None]] = []  # (name, line, handler key) of a Service Bus receiver

    # --- names ---

    def checked(self, raw: str | None, kind: str) -> str | None:
        """`raw` as a message name; None for no literal (no fact, no note) or for one `message_name` refuses (counted)."""
        if raw is None:
            return None
        name = message_name(raw)
        if name is None:
            self.found.skip(kind)
        return name

    def first(self, items: list) -> str | None:
        return _literal(self.walk, items[0]) if items else None

    def topic(self, items: list) -> str | None:
        """The literal `topic` of the options object that is the first argument."""
        return _literal(self.walk, _option(self.walk, items[0], "topic")) if items else None

    def request(self, items: list) -> str | None:
        """The literal `QueueUrl` or `TopicArn` of the request object that is the first argument."""
        for key in REQUEST_MEMBERS if items else ():
            value = _option(self.walk, items[0], key)
            if value is not None:
                return _literal(self.walk, value)
        return None

    def handler(self, node, outer: str) -> str:
        """The handler a call is given: a name or member chain as written, `this.h` as `<Class>.h`; "" for an inline function."""
        if node.type == "member_expression" and node.child_by_field_name("object").type == "this":
            member = _last_name(self.walk, node)
            return (ident(f"{outer}.{member}" if outer else member) or "") if member else ""
        return _handler_name(self.walk, node)

    def exchange_or_key(self, items: list) -> str | None:
        """A `publish`'s exchange, or its routing key when the exchange is `""`; None when a literal is missing."""
        given = _literal(self.walk, items[0]) if items else None
        if given is None or given != "":
            return given
        return _literal(self.walk, items[1]) if len(items) > 1 else None

    def proxy(self, func, outer: str) -> bool:
        """Whether the receiver of the member call `func` is a field, parameter or local the file declares as a `ClientProxy`."""
        name = _last_name(self.walk, func.child_by_field_name("object"))
        if not name or not self.proxies:
            return False
        for bind in self.binds:
            if bind.name == name and bind.type.rpartition(".")[2] in self.proxies \
                    and (not outer or bind.owner == outer or bind.owner.startswith(outer + ".")):
                return True
        return False

    # --- decorators ---

    def decorated(self, node, cname: str) -> None:
        """A route for each `@EventPattern("n")` and `@MessagePattern("n")` on a method of the class `node`."""
        decorators = {alias: name for alias, name in self.bound.items() if name in MSG_DECORATORS[self.lang]}
        body = node.child_by_field_name("body")
        if not decorators or body is None:
            return
        pending: list = []
        for member in body.named_children:
            # TypeScript's grammar puts a method's decorators before it in the body; JavaScript's puts them inside it
            if member.type == "decorator":
                pending.append(member)
                continue
            if member.type in _COMMENTS:
                continue
            if member.type == "method_definition":
                own = [c for c in member.children if c.type == "decorator"]
                self.method(member, (pending + own)[:SCAN], cname, decorators)
            pending = []

    def method(self, member, decorators: list, cname: str, aliases: dict[str, str]) -> None:
        name_node = member.child_by_field_name("name")
        mname = self.walk.text(name_node) if name_node is not None and name_node.type == "property_identifier" else ""
        handler = ident(f"{cname}.{mname}" if cname else mname) or ""
        seen: set[str] = set()
        for deco in decorators:
            call = deco.named_child(0) if deco.named_child_count else None
            func = call.child_by_field_name("function") if call is not None and call.type == "call_expression" else None
            if func is None or func.type != "identifier" or self.walk.text(func) not in aliases:
                continue
            args = call.child_by_field_name("arguments")
            items = _items(args, 1)[0] if args is not None and args.type == "arguments" else []
            name = self.checked(self.first(items), "routes")
            if name is None or name in seen:
                continue
            if not handler:
                self.found.skip("routes")
                continue
            seen.add(name)
            self.found.routes.append(_route(name, self.walk.line(deco.start_point[0]), handler))

    # --- calls ---

    def call(self, node, outer: str) -> None:
        func = node.child_by_field_name("function")
        if func is None or func.type != "member_expression":
            return
        prop = func.child_by_field_name("property")
        args = node.child_by_field_name("arguments")
        if prop is None or prop.type != "property_identifier" or args is None or args.type != "arguments":
            return
        method = self.walk.text(prop)
        if method not in self.consume and method not in self.publish and method != "subscribe":
            return
        items, _ = _items(args, ARGS)
        line = self.walk.line(node.start_point[0])
        if method == "subscribe":
            self.subscription(func, items, line, outer)
        elif self.consume.get(method) in self.on:
            self.consumer(node, func, method, items, line, outer)
        elif self.publish.get(method) in self.on or method == "send":
            self.publishing(func, method, items, line, outer)

    def subscription(self, func, items: list, line: int, outer: str) -> None:
        """Service Bus's `<receiver>.subscribe({processMessage: h})` gives the receiver its handler; Kafka's
        `<consumer>.subscribe({topic})` is a consumer."""
        options = items[0] if items and items[0].type == "object" else None
        if options is None:
            return
        handler = _option(self.walk, options, "processMessage")
        if "servicebus" in self.on and handler is not None:
            variable = _last_name(self.walk, func.child_by_field_name("object"))
            if variable:
                self.handled.setdefault((outer, variable), self.handler(handler, outer))
            return
        if self.consume["subscribe"] in self.on:
            name = self.checked(self.topic(items), "routes")
            if name is not None:
                self.found.routes.append(_route(name, line, ""))

    def consumer(self, node, func, method: str, items: list, line: int, outer: str) -> None:
        library = self.consume[method]
        name = self.checked(self.first(items), "routes")
        if name is None:
            return
        if library == "servicebus":  # the handler comes from the receiver's `subscribe`, matched by the variable it is kept in
            variable = _kept_in(self.walk, node)
            self.pending.append((name, line, (outer, variable) if variable else None))
            return
        handler = self.handler(items[1], outer) if len(items) > 1 else ""
        self.found.routes.append(_route(name, line, handler))

    def publishing(self, func, method: str, items: list, line: int, outer: str) -> None:
        library = self.publish.get(method)
        raw: str | None = None
        if method == "send" and items and items[0].type != "object":  # a ClientProxy's `send("pattern", data)`
            raw = self.first(items) if "nest" in self.on and self.proxy(func, outer) else None
        elif library == "rabbitmq":
            raw = self.exchange_or_key(items) if method == "publish" else self.first(items)
        elif library == "kafka":
            raw = self.topic(items) if library in self.on else None
        elif library == "nest":
            raw = self.first(items) if self.proxy(func, outer) else None
        elif library == "servicebus":
            raw = self.first(items)
        name = self.checked(raw, "calls")
        if name is not None:
            self.found.calls.append(Call("", name, line, "client", "msg"))

    def command(self, node) -> None:
        """`new ReceiveMessageCommand({QueueUrl})` is a consumer; `new SendMessageCommand(...)` and `new PublishCommand(...)`
        are publishes."""
        ctor = node.child_by_field_name("constructor")
        args = node.child_by_field_name("arguments")
        if ctor is None or ctor.type != "identifier" or args is None or args.type != "arguments":
            return
        exported = self.bound.get(self.walk.text(ctor))
        if exported is None:
            return
        reads = self.consume.get(exported)
        writes = self.publish.get(exported)
        if reads not in self.on and writes not in self.on:
            return
        items, _ = _items(args, 1)
        line = self.walk.line(node.start_point[0])
        if exported in self.consume:
            name = self.checked(self.request(items), "routes")
            if name is not None:
                self.found.routes.append(_route(name, line, ""))
        elif exported in self.publish:
            name = self.checked(self.request(items), "calls")
            if name is not None:
                self.found.calls.append(Call("", name, line, "client", "msg"))
