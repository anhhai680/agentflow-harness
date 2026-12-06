"""`agentflow graph mcp`: the knowledge graph's six read-only tools as an MCP server on stdio (K8).

Two layers. `serve` is newline-delimited JSON-RPC 2.0 over a binary stdin and stdout, pinned to one MCP revision.
`call_tool` checks a tool's arguments with the CLI's own validators, builds the Namespace the CLI parser would build
and runs `flow.cmd_graph` with stdout captured, so a tool and `agentflow graph ... --json` share one code path: the same
gates, the same pinned snapshot inside a run and the same freshness.

Everything from stdin is untrusted. No client value (a method, a tool name, an argument key) is ever echoed in an
error message, a fault never stops the server, and stdout carries only protocol messages: diagnostics go to stderr.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
import traceback
from pathlib import Path
from typing import BinaryIO, TextIO

PROTOCOL_VERSION = "2025-11-25"  # the MCP revision checked on 2026-12-04; 2026-07-28 (stateless) is not implemented
SERVER_NAME = "agentflow-graph"
MESSAGE_MAX = 1_048_576  # bytes in one line, without its newline
ARG_MAX = 1_000  # characters in one string argument

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603

READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
_VIEWS = ("repos", "module", "flow", "trace")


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


def _tool(name: str, description: str, properties: dict, required: tuple[str, ...] = ()) -> dict:
    schema: dict = {"type": "object", "properties": properties, "additionalProperties": False}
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
        _tool("graph_diagram", "A diagram of the index as JSON: repos, module, flow or trace "
                               "(agentflow graph diagram VIEW --json).",
              {"view": {"type": "string", "enum": list(_VIEWS)},
               "target": {**text, "description": "required for module, flow and trace"},
               "depth": {"type": "integer", "minimum": 1, "maximum": 8, "description": "module 1-3 (default 1), flow 1-8 (default 4)"},
               "max_nodes": {"type": "integer", "minimum": 1, "maximum": 300, "default": 60}}, ("view",)),
    )


TOOLS: tuple[dict, ...] = _build_tools()
_BY_NAME = {tool["name"]: tool for tool in TOOLS}


def _integer(arguments: dict, key: str, low: int, high: int, default: int | None) -> int | None | str:
    """The value as the CLI's `_graph_number(low, high)` reads it, the default when absent, or the message."""
    from agentflow import flow

    if key not in arguments:
        return default
    value = arguments[key]
    if type(value) is not int:
        return f"{key} must be a whole number"
    try:
        return flow._graph_number(low, high)(str(value))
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


def check_arguments(name: str, arguments: dict) -> argparse.Namespace | str:
    """The Namespace the CLI parser would build for this tool, or the one-line message of the first bad argument."""
    from agentflow import flow

    tool = _BY_NAME[name]
    allowed = tuple(tool["inputSchema"]["properties"])
    if any(key not in allowed for key in arguments):
        return "unknown argument; this tool takes: " + (", ".join(allowed) or "no arguments")
    for key in tool["inputSchema"].get("required", ()):
        if key not in arguments:
            return f"missing required argument: {key}"
    strings: dict[str, str | None] = {}
    for key in ("text", "target", "base"):
        if key in allowed:
            got = _string(arguments, key)
            if isinstance(got, tuple):
                return got[0]
            strings[key] = got
    command = name.removeprefix("graph_")
    space: dict = {"graph_command": command, "json": True}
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
                clean.append(flow._graph_path(item))
            except argparse.ArgumentTypeError as exc:
                return str(exc)
        space.update(base=strings["base"], path=clean or None)
    else:  # graph_diagram
        view = arguments["view"]
        if not isinstance(view, str) or view not in _VIEWS:
            return "view must be one of: " + ", ".join(_VIEWS)
        if view == "repos" and "target" in arguments:
            return "view repos takes no target"
        if view != "repos" and strings["target"] is None:
            return f"view {view} needs a target"
        if "depth" in arguments and view in ("repos", "trace"):
            return f"view {view} takes no depth"
        max_nodes = _integer(arguments, "max_nodes", 1, 300, 60)
        if isinstance(max_nodes, str):
            return max_nodes
        space.update(graph_command="diagram", diagram_view=view, max_nodes=max_nodes)
        if view != "repos":
            space["target"] = strings["target"]
        if view in ("module", "flow"):
            depth = _integer(arguments, "depth", 1, 3 if view == "module" else 8, 1 if view == "module" else 4)
            if isinstance(depth, str):
                return depth
            space["depth"] = depth
        if view == "flow":
            space["direction"] = "out"  # the parser's default for `diagram flow`; Task 8 lets a client choose it
    return argparse.Namespace(**space)


def _text(text: str, error: bool) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": error}


def call_tool(repo: Path, config: str | None, name: str, arguments: object) -> dict:
    """{"content": [{"type": "text", "text": ...}], "isError": bool}: the CLI's --json output for this tool.
    `repo` was resolved at start; `cmd_graph` finds the same checkout from the working directory."""
    from agentflow import flow

    if name not in _BY_NAME:
        raise UnknownTool
    checked = check_arguments(name, arguments if isinstance(arguments, dict) else {})
    if isinstance(checked, str):
        return _text(checked, True)
    checked.config = config
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            code = flow.cmd_graph(checked)
    except (Exception, SystemExit):
        traceback.print_exc(file=sys.stderr)
        return _text(f"error: internal error in {name}", True)
    out = buf.getvalue()
    return _text(out[:-1] if out.endswith("\n") else out, code != 0)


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
