"""`agentflow graph mcp`: the knowledge graph's eight read-only tools as an MCP server on stdio (K8, K9b).

Two layers. `serve` is newline-delimited JSON-RPC 2.0 over a binary stdin and stdout, pinned to one MCP revision.
`call_tool` checks a tool's arguments with the CLI's own validators, builds the Namespace the CLI parser would build
and runs `graph_cli.cmd_graph` with stdout captured, so a tool and `agentflow graph ...` share one code path: the same
gates, the same pinned snapshot inside a run and the same freshness. Every tool takes `format` (`outline`: the CLI's
text, cut at `REPLY_MAX_LINES`; `json`: its `--json` stdout, byte for byte) and `repo` (another indexed member of
the user's workspace, read with no pack of its own: `resolve_repo`).

Everything from stdin is untrusted. No client value (a method, a tool name, an argument key or value) is ever echoed
in an error message, a fault never stops the server, and stdout carries only protocol messages: diagnostics go to
stderr.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import stat
import sys
import traceback
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, TextIO

if TYPE_CHECKING:
    from agentflow import graph_cli

PROTOCOL_VERSION = "2025-11-25"  # the MCP revision checked on 2026-12-04; 2026-07-28 (stateless) is not implemented
SERVER_NAME = "agentflow-graph"
MESSAGE_MAX = 1_048_576  # bytes in one line, without its newline
ARG_MAX = 1_000  # characters in one string argument
REPLY_MAX_LINES = 200  # lines of an `outline` reply kept; the rest is one `cut: N more lines` line
FORMATS = ("outline", "json")
NO_REPO = "no such indexed repository in the workspace"  # every `repo` failure outside a run: one text, no value
RUN_REPO = "cannot read another repository inside an agentflow run"
_OUTLINE_TOOLS = ("graph_flow", "graph_card")  # the tools whose `format` defaults to `outline`; K8's six keep `json`

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603

READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
_VIEWS = ("repos", "module", "domain", "flow", "trace")


class UnknownTool(Exception):
    """The tool name is not one of TOOLS: a JSON-RPC -32602, never a tool result."""


class _Fault(Exception):
    """A protocol fault to answer with a JSON-RPC error."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def _kinds() -> tuple[str, ...]:
    from agentflow.graph_model import NODE_KINDS

    return tuple(NODE_KINDS)


def _paths_max() -> int:
    from agentflow.graph_impact import PATHS_MAX

    return PATHS_MAX


def _expand_max() -> int:
    from agentflow.graph_walk import EXPAND_MAX

    return EXPAND_MAX


def _directions() -> tuple[str, ...]:
    from agentflow.graph_walk import DIRECTIONS

    return tuple(DIRECTIONS)


def _tool(name: str, description: str, properties: dict, required: tuple[str, ...] = ()) -> dict:
    """A tool: its own properties, then the two every tool takes, `format` and `repo`."""
    shared = {
        "format": {"type": "string", "enum": list(FORMATS), "default": "outline" if name in _OUTLINE_TOOLS else "json",
                   "description": "outline: the CLI's text (cut after 200 lines); json: its --json output"},
        "repo": {"type": "string", "maxLength": ARG_MAX,
                 "description": "another indexed repository of the workspace: its id, or a label only it has"},
    }
    schema: dict = {"type": "object", "properties": {**properties, **shared}, "additionalProperties": False}
    if required:
        schema["required"] = list(required)
    return {"name": name, "description": description, "inputSchema": schema, "annotations": dict(READ_ONLY)}


def _build_tools() -> tuple[dict, ...]:
    text = {"type": "string", "maxLength": ARG_MAX}
    return (
        _tool("graph_status", "The indexed commit, its counts and its languages (agentflow graph status --json).", {}),
        _tool("graph_query", "Search the index for nodes by name, path and text (agentflow graph query --json).",
              {"text": {**text, "description": "the words to look for"},
               "kind": {"type": "string", "enum": list(_kinds()), "description": "only nodes of this kind"},
               "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10}}, ("text",)),
        _tool("graph_show", "One node (by id or file path) and the nodes linked to it (agentflow graph show --json).",
              {"target": {**text, "description": "a node id, or a file path"},
               "depth": {"type": "integer", "minimum": 1, "maximum": 3, "default": 1}}, ("target",)),
        _tool("graph_why", "What explains a file or a symbol: docs, runs, items, specs, decisions and PRs "
                           "(agentflow graph why --json).",
              {"target": {**text, "description": "a file path or a node id"}}, ("target",)),
        _tool("graph_impact", "The users of a change: files here, and rows in the workspace's other repositories "
                              "(agentflow graph impact --json).",
              {"base": {**text, "description": "the full id of the commit to diff against"},
               "path": {"type": "array", "items": text, "maxItems": _paths_max(),
                        "description": "changed paths, repository-relative"}}),
        _tool("graph_diagram", "A diagram of the index as JSON: repos, module, domain, flow or trace "
                               "(agentflow graph diagram VIEW --json).",
              {"view": {"type": "string", "enum": list(_VIEWS)},
               "target": {**text, "description": "required for flow and trace; optional for module and domain"},
               "depth": {"type": "integer", "minimum": 1, "maximum": 8, "description": "module 1-3 (default 1), flow 1-8 (default 4)"},
               "max_nodes": {"type": "integer", "minimum": 1, "maximum": 300, "default": 60},
               "direction": {"type": "string", "enum": list(_directions()), "default": "out"},
               "expand": {"type": "array", "items": text, "maxItems": _expand_max(),
                          "description": "module only: directories of the index to open into their children"},
               "why": {"type": "boolean", "default": False, "description": "domain only: add the pointers that explain each node"}},
              ("view",)),
        _tool("graph_flow", "What a route, symbol or file calls, stores and renders, or with direction in what "
                            "reaches it, as an outline (agentflow graph flow).",
              {"target": {**text, "description": "a node id, a path, a name or an item id"},
               "direction": {"type": "string", "enum": list(_directions()), "default": "out"},
               "depth": {"type": "integer", "minimum": 1, "maximum": 8, "default": 4},
               "max_nodes": {"type": "integer", "minimum": 1, "maximum": 300, "default": 60},
               "all_edges": {"type": "boolean", "default": False},
               "why": {"type": "boolean", "default": False},
               "include_tests": {"type": "boolean", "default": False}}, ("target",)),
        _tool("graph_card", "The repository on one page: its entry points, entities, packages and tests "
                            "(agentflow graph card).", {}),
    )


TOOLS: tuple[dict, ...] = _build_tools()
_BY_NAME = {tool["name"]: tool for tool in TOOLS}


def _integer(arguments: dict, key: str, low: int, high: int, default: int | None) -> int | None | str:
    """The value as the CLI's `_graph_number(low, high)` reads it, the default when absent, or the message."""
    from agentflow import graph_cli

    if key not in arguments:
        return default
    value = arguments[key]
    if type(value) is not int:
        return f"{key} must be a whole number"
    try:
        return graph_cli._graph_number(low, high)(str(value))
    except argparse.ArgumentTypeError as exc:
        return str(exc)


def _string(arguments: dict, key: str) -> str | None | tuple[str]:
    """The string, None when absent, or a one-item tuple holding the message."""
    if key not in arguments:
        return None
    value = arguments[key]
    if not isinstance(value, str) or len(value) > ARG_MAX or "\x00" in value:
        return (f"{key} must be a string of at most {ARG_MAX} characters with no NUL",)
    return value


def _boolean(arguments: dict, key: str) -> bool | str:
    """The flag (False when absent), or the message for a value that is not a JSON boolean."""
    value = arguments.get(key, False)
    return value if type(value) is bool else f"{key} must be true or false"


def _direction(arguments: dict) -> str:
    """The `direction` ("out" when absent), or the message for any other value (never echoed)."""
    value = arguments.get("direction", "out")
    if isinstance(value, str) and value in _directions():
        return value
    return "direction must be one of: " + ", ".join(_directions())


def check_arguments(name: str, arguments: dict) -> argparse.Namespace | str:
    """The Namespace the CLI parser would build for this tool, or the one-line message of the first bad argument.
    `format` becomes the Namespace's `json`; `format` and `repo` are never in it (`call_tool` reads `repo` itself)."""
    from agentflow import graph_cli

    tool = _BY_NAME[name]
    allowed = tuple(tool["inputSchema"]["properties"])
    if any(key not in allowed for key in arguments):
        return "unknown argument; this tool takes: " + (", ".join(allowed) or "no arguments")
    for key in tool["inputSchema"].get("required", ()):
        if key not in arguments:
            return f"missing required argument: {key}"
    strings: dict[str, str | None] = {}
    for key in ("text", "target", "base", "repo"):
        if key in allowed:
            got = _string(arguments, key)
            if isinstance(got, tuple):
                return got[0]
            strings[key] = got
    fmt = arguments.get("format", "outline" if name in _OUTLINE_TOOLS else "json")
    if not isinstance(fmt, str) or fmt not in FORMATS:
        return "format must be one of: " + ", ".join(FORMATS)
    command = name.removeprefix("graph_")
    space: dict = {"graph_command": command, "json": fmt == "json"}
    if name == "graph_status":
        space["graph_all"] = False
    elif name == "graph_query":
        kind = arguments.get("kind")
        if "kind" in arguments and (not isinstance(kind, str) or kind not in _kinds()):
            return "kind must be one of: " + ", ".join(_kinds())
        limit = _integer(arguments, "limit", 1, 50, 10)
        if isinstance(limit, str):
            return limit
        space.update(text=strings["text"], kind=kind if "kind" in arguments else None, limit=limit)
    elif name == "graph_show":
        depth = _integer(arguments, "depth", 1, 3, 1)
        if isinstance(depth, str):
            return depth
        space.update(target=strings["target"], depth=depth)
    elif name == "graph_why":
        space["target"] = strings["target"]
    elif name == "graph_impact":
        paths = arguments.get("path", [])
        if not isinstance(paths, list):
            return "path must be a list of strings"
        if len(paths) > _paths_max():
            return f"path takes at most {_paths_max()} items"
        clean = []
        for item in paths:
            if not isinstance(item, str) or len(item) > ARG_MAX:
                return f"each path must be a string of at most {ARG_MAX} characters"
            try:
                clean.append(graph_cli._graph_path(item))
            except argparse.ArgumentTypeError as exc:
                return str(exc)
        space.update(base=strings["base"], path=clean or None)
    elif name == "graph_flow":
        direction = _direction(arguments)
        if direction not in _directions():
            return direction
        depth = _integer(arguments, "depth", 1, 8, 4)
        if isinstance(depth, str):
            return depth
        max_nodes = _integer(arguments, "max_nodes", 1, 300, 60)
        if isinstance(max_nodes, str):
            return max_nodes
        flags = {key: _boolean(arguments, key) for key in ("all_edges", "why", "include_tests")}
        for flag in flags.values():
            if isinstance(flag, str):
                return flag
        space.update(target=strings["target"], direction=direction, depth=depth, max_nodes=max_nodes, **flags)
    elif name == "graph_card":
        pass  # no argument of its own
    else:  # graph_diagram
        view = arguments["view"]
        if not isinstance(view, str) or view not in _VIEWS:
            return "view must be one of: " + ", ".join(_VIEWS)
        if view == "repos" and "target" in arguments:
            return "view repos takes no target"
        if view in ("flow", "trace") and strings["target"] is None:
            return f"view {view} needs a target"
        if "depth" in arguments and view in ("repos", "trace", "domain"):
            return f"view {view} takes no depth"
        if "direction" in arguments and view != "flow":
            return f"view {view} takes no direction"
        if "expand" in arguments and view != "module":
            return f"view {view} takes no expand"
        if "why" in arguments and view != "domain":
            return f"view {view} takes no why"
        max_nodes = _integer(arguments, "max_nodes", 1, 300, 60)
        if isinstance(max_nodes, str):
            return max_nodes
        space.update(graph_command="diagram", diagram_view=view, max_nodes=max_nodes)
        if view != "repos":
            space["target"] = strings["target"] or ""
        if view == "module":
            expand = arguments.get("expand", [])
            if not isinstance(expand, list):
                return "expand must be a list of strings"
            if len(expand) > _expand_max():
                return f"expand takes at most {_expand_max()} items"
            clean = []
            for item in expand:
                if not isinstance(item, str) or len(item) > ARG_MAX:
                    return f"each expand must be a string of at most {ARG_MAX} characters"
                try:
                    clean.append(graph_cli._graph_path(item))
                except argparse.ArgumentTypeError as exc:
                    return str(exc)
            space["expand"] = clean
        if view == "domain":
            why = _boolean(arguments, "why")
            if isinstance(why, str):
                return why
            space["why"] = why
        if view in ("module", "flow"):
            depth = _integer(arguments, "depth", 1, 3 if view == "module" else 8, 1 if view == "module" else 4)
            if isinstance(depth, str):
                return depth
            space["depth"] = depth
        if view == "flow":
            direction = _direction(arguments)
            if direction not in _directions():
                return direction
            space["direction"] = direction
    return argparse.Namespace(**space)


def _text(text: str, error: bool) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": error}


def resolve_repo(served: Path, value: str | None) -> graph_cli.GraphAt | None | str:
    """What a tool's `repo` names: None for the served repository (no `repo`, or its own id or label), a `GraphAt` for
    another indexed member of the user's workspace, or the one fixed refusal text (`RUN_REPO` or `NO_REPO`), which
    never holds the value. Inside a run (`AGENTFLOW_GRAPH_SNAPSHOT` or `AGENTFLOW_RUN` present, even empty) the check
    comes first and nothing of the workspace is read. A sibling is read with no pack of its own: its store is the
    path `graph_workspace.placements()` names, which must be a regular file (not a symlink) that `refusal_at` allows."""
    from agentflow import graph_cli, graph_impact, graph_links, graph_pin, graph_workspace, pack

    if value is None:
        return None
    try:
        checkout = pack.checkout_root(served)
        served_id = graph_workspace.member_id(checkout)
        served_names = (served_id, graph_workspace._label(checkout, served_id))
    except Exception:
        served_id, served_names = None, ()
    if graph_pin.ENV in os.environ or "AGENTFLOW_RUN" in os.environ:
        return None if value in served_names else RUN_REPO
    try:
        if not graph_workspace.enabled():
            return NO_REPO
        found, _ = graph_workspace.members()
        member = next((m for m in found if m.id == value), None)
        if member is None:
            named = [m for m in found if m.label == value]
            if len(named) != 1:
                return NO_REPO
            member = named[0]
        if member.id == served_id:
            return None
        if not member.indexed or member.share == "none":
            return NO_REPO
        placed, _ = graph_workspace.placements()
        store = next((p.store for p in placed if p.member.id == member.id), None)
        if store is None or not stat.S_ISREG(os.lstat(store).st_mode):
            return NO_REPO
        if graph_workspace.refusal_at(member, store) is not None:
            return NO_REPO
        label = graph_impact.label(graph_links.RepoRow(member.id, member.label, "", "", ""))
        return graph_cli.GraphAt(member.path, store, member.id, label, "")
    except Exception:  # fails closed: nothing about the workspace is told to the client
        return NO_REPO


def call_tool(repo: Path, config: str | None, name: str, arguments: object) -> dict:
    """{"content": [{"type": "text", "text": ...}], "isError": bool}: the CLI's output for this tool, `--json` for
    `format` json (byte for byte), else its text cut at `REPLY_MAX_LINES` lines. `repo` was resolved at start;
    `cmd_graph` finds the same checkout from the working directory, or reads the member `arguments["repo"]` names."""
    from agentflow import graph_cli

    if name not in _BY_NAME:
        raise UnknownTool
    given = arguments if isinstance(arguments, dict) else {}
    checked = check_arguments(name, given)
    if isinstance(checked, str):
        return _text(checked, True)
    at = resolve_repo(repo, given.get("repo"))
    if isinstance(at, str):
        return _text(at, True)
    checked.config = config
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            code = graph_cli.cmd_graph(checked) if at is None else graph_cli.cmd_graph(checked, at)
    except (Exception, SystemExit):
        traceback.print_exc(file=sys.stderr)
        return _text(f"error: internal error in {name}", True)
    out = buf.getvalue()
    text = out[:-1] if out.endswith("\n") else out
    if not checked.json:
        lines = text.split("\n")
        if len(lines) > REPLY_MAX_LINES:
            lines = [*lines[:REPLY_MAX_LINES], f"cut: {len(lines) - REPLY_MAX_LINES} more lines"]
            text = "\n".join(lines)
    return _text(text, code != 0)


def _send(stdout: BinaryIO, message: dict) -> None:
    stdout.write(json.dumps(message, allow_nan=False, separators=(",", ":")).encode("utf-8") + b"\n")
    stdout.flush()


def _reject_constant(_: str):
    raise ValueError("not JSON")


class _Server:
    def __init__(self, repo: Path, config: str | None) -> None:
        self.repo, self.config, self.initialized = repo, config, False

    def initialize(self, params: dict) -> dict:
        self.initialized = True
        return {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": _version()}}

    def ping(self, params: dict) -> dict:
        return {}

    def tools_list(self, params: dict) -> dict:
        return {"tools": list(TOOLS)}

    def tools_call(self, params: dict) -> dict:
        name = params.get("name")
        arguments = params.get("arguments", {})
        if not isinstance(name, str) or not isinstance(arguments, dict):
            raise _Fault(INVALID_PARAMS, "tools/call needs a tool name and an object of arguments")
        try:
            return call_tool(self.repo, self.config, name, arguments)
        except UnknownTool:
            raise _Fault(INVALID_PARAMS, "unknown tool") from None

    def methods(self) -> dict:
        return {"initialize": self.initialize, "ping": self.ping, "tools/list": self.tools_list,
                "tools/call": self.tools_call}


def _version() -> str:
    from agentflow import pack

    return pack.ENGINE_VERSION


def _reply(message: object, server: _Server, stderr: TextIO) -> dict | None:
    """The reply to one decoded message, or None for a notification."""
    if not isinstance(message, dict):
        return _error(None, INVALID_REQUEST, "a request is a JSON object")
    if "id" not in message:
        return None
    ident = message["id"]
    if not (isinstance(ident, str) or (type(ident) is int)):
        return _error(None, INVALID_REQUEST, "the id is a string or a whole number")
    method = message.get("method")
    if message.get("jsonrpc") != "2.0" or not isinstance(method, str):
        return _error(ident, INVALID_REQUEST, "not a JSON-RPC 2.0 request")
    handlers = server.methods()
    if method not in handlers:
        return _error(ident, METHOD_NOT_FOUND, "method not found")
    if method not in ("initialize", "ping") and not server.initialized:
        return _error(ident, INVALID_REQUEST, "not initialized: send initialize first")
    params = message.get("params", {})
    if not isinstance(params, dict):
        return _error(ident, INVALID_PARAMS, "params must be an object")
    try:
        return {"jsonrpc": "2.0", "id": ident, "result": handlers[method](params)}
    except _Fault as fault:
        return _error(ident, fault.code, fault.message)
    except Exception:
        traceback.print_exc(file=stderr)
        return _error(ident, INTERNAL_ERROR, "internal error")


def _error(ident: object, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": message}}


def _read(stdin: BinaryIO) -> bytes | None | str:
    """The next line without its newline; None at EOF; "big" for a line over MESSAGE_MAX (the rest is dropped)."""
    line = stdin.readline(MESSAGE_MAX + 2)
    if not line:
        return None
    if not line.endswith(b"\n"):
        if len(line) > MESSAGE_MAX:
            while True:
                chunk = stdin.readline(65536)
                if not chunk or chunk.endswith(b"\n"):
                    break
            return "big"
        return line
    body = line[:-1]
    if body.endswith(b"\r"):
        body = body[:-1]
    return "big" if len(body) > MESSAGE_MAX else body


def serve(repo: Path, config: str | None, stdin: BinaryIO, stdout: BinaryIO, stderr: TextIO) -> int:
    """Answer one request per line until EOF or a closed pipe; return 0."""
    server = _Server(repo, config)
    try:
        while True:
            line = _read(stdin)
            if line is None:
                return 0
            if line == "big":
                _send(stdout, _error(None, PARSE_ERROR, "message too large"))
                continue
            if not line.strip():
                continue
            try:
                message = json.loads(line.decode("utf-8"), parse_constant=_reject_constant)
            except (ValueError, RecursionError):  # UnicodeDecodeError, JSONDecodeError and the int-digit limit
                _send(stdout, _error(None, PARSE_ERROR, "parse error"))
                continue
            reply = _reply(message, server, stderr)
            if reply is not None:
                _send(stdout, reply)
    except (BrokenPipeError, ConnectionResetError):
        return 0
