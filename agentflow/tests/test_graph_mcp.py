"""K8: `agentflow graph mcp`, the knowledge graph's read-only tools over MCP on stdio."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
import test_graph_cli as base
import test_graph_workspace as wks

from agentflow import flow, graph_build, graph_mcp, graph_pin, graph_report, pack
from agentflow.config import load_config
from agentflow.graph_impact import PATHS_MAX
from agentflow.graph_model import NODE_KINDS

FLOW = Path(__file__).resolve().parents[1] / "flow.py"
PING = {"jsonrpc": "2.0", "id": 99, "method": "ping"}
INIT = {"jsonrpc": "2.0", "id": 0, "method": "initialize",
        "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}


@pytest.fixture(autouse=True)
def outside_a_run(monkeypatch):
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)
    monkeypatch.delenv(graph_pin.ENV, raising=False)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    real = graph_build.build
    monkeypatch.setattr(graph_build, "build", lambda repo, cfg, **kw: real(repo, cfg, **{**kw, "download": False}))


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch):
    """`graph status` prints the index's age, so two calls differ unless the clock stands still."""
    monkeypatch.setattr(time, "time", lambda: 1.9e9)


@pytest.fixture
def repo(tmp_path, monkeypatch) -> Path:
    root = base.make_repo(tmp_path / "repo")
    monkeypatch.chdir(root)
    return root


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    root = base.make_repo(tmp_path_factory.mktemp("built") / "repo")
    graph_build.build(root, load_config(root / ".agentflow" / "config.yaml"), download=False)
    return root


@pytest.fixture
def indexed(built, monkeypatch) -> Path:
    monkeypatch.chdir(built)
    return built


def line_of(message: dict | bytes) -> bytes:
    return (message if isinstance(message, bytes) else json.dumps(message).encode()) + b"\n"


def converse(repo: Path, *messages, stdin=None) -> tuple[list[dict], str]:
    """Every reply `serve` writes (each stdout line must be JSON) and what it wrote to stderr."""
    out, err = io.BytesIO(), io.StringIO()
    stdin = stdin or io.BytesIO(b"".join(line_of(m) for m in messages))
    assert graph_mcp.serve(repo, None, stdin, out, err) == 0
    lines = out.getvalue().splitlines()
    return [json.loads(item) for item in lines], err.getvalue()


def call(name: str, arguments: dict | None = None, ident: int = 1) -> dict:
    return {"jsonrpc": "2.0", "id": ident, "method": "tools/call", "params": {"name": name, "arguments": arguments or {}}}


def tool_reply(root: Path, name: str, arguments: dict | None = None) -> dict:
    replies, _ = converse(root, INIT, call(name, arguments))
    assert replies[1]["id"] == 1
    return replies[1]["result"]


# --- the protocol ---


def test_initialize_answers_the_pinned_revision_and_tools_capability(tmp_path):
    msg = {**INIT, "params": {**INIT["params"], "protocolVersion": "2099-01-01"}}
    (reply,), _ = converse(tmp_path, msg)
    assert reply["result"] == {"protocolVersion": "2025-11-25", "capabilities": {"tools": {"listChanged": False}},
                               "serverInfo": {"name": "agentflow-graph", "version": pack.ENGINE_VERSION}}


def test_notifications_get_no_reply(tmp_path):
    replies, _ = converse(tmp_path, INIT, {"jsonrpc": "2.0", "method": "notifications/initialized"},
                          {"method": 5}, {"jsonrpc": "1.0", "params": 3}, PING)
    assert [r["id"] for r in replies] == [0, 99]


def test_ping_answers_an_empty_result_before_and_after_initialize(tmp_path):
    replies, _ = converse(tmp_path, PING, INIT, PING)
    assert [r["result"] for r in replies][0] == {} and replies[2]["result"] == {}


def test_a_request_before_initialize_is_refused(tmp_path):
    (reply,), _ = converse(tmp_path, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert reply["error"] == {"code": -32600, "message": "not initialized: send initialize first"}


def test_a_second_initialize_is_answered_again(tmp_path):
    replies, _ = converse(tmp_path, INIT, INIT)
    assert all("result" in r for r in replies) and len(replies) == 2


def test_unknown_method_is_method_not_found_and_not_echoed(tmp_path):
    (reply,), _ = converse(tmp_path, {"jsonrpc": "2.0", "id": 1, "method": "evil/method-x"})
    assert reply["error"]["code"] == -32601 and "evil" not in reply["error"]["message"]


BAD_LINES = [
    b"not json", b"\xff\xfe", ("1" * 5000).encode(), b"[" * 100000, b'{"id": NaN}', b"Infinity",
    b"[]", b"[1,2]", b"123", b'"text"', b"null",
    json.dumps({"id": 1, "method": "ping"}).encode(),
    json.dumps({"jsonrpc": "1.0", "id": 1, "method": "ping"}).encode(),
    json.dumps({"jsonrpc": "2.0", "id": 1, "method": 5}).encode(),
    json.dumps({"jsonrpc": "2.0", "id": True, "method": "ping"}).encode(),
    json.dumps({"jsonrpc": "2.0", "id": 1.5, "method": "ping"}).encode(),
    json.dumps({"jsonrpc": "2.0", "id": {}, "method": "ping"}).encode(),
    json.dumps({"jsonrpc": "2.0", "id": [], "method": "ping"}).encode(),
    json.dumps({"jsonrpc": "2.0", "id": None, "method": "ping"}).encode(),
    json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": [1]}).encode(),
]


@pytest.mark.parametrize("bad", BAD_LINES)
def test_every_error_leaves_the_server_serving(tmp_path, bad):
    replies, _ = converse(tmp_path, bad, PING)
    assert replies[-1] == {"jsonrpc": "2.0", "id": 99, "result": {}}
    first = replies[0]
    assert first["error"]["code"] in (-32700, -32600, -32602)
    if first["error"]["code"] != -32602:
        assert first["id"] is None or first["id"] == 1


@pytest.mark.parametrize("bad", [b"not json", b"\xff\xfe", ("1" * 5000).encode(), b"[" * 100000, b"NaN"])
def test_parse_errors_reply_with_null_id(tmp_path, bad):
    (reply, _) = converse(tmp_path, bad, PING)[0]
    assert reply["error"]["code"] == -32700 and reply["id"] is None


@pytest.mark.parametrize("bad", [b"[]", b"123", b'"x"'])
def test_a_batch_or_a_non_object_is_an_invalid_request(tmp_path, bad):
    (reply, _) = converse(tmp_path, bad, PING)[0]
    assert reply["error"]["code"] == -32600 and reply["id"] is None


@pytest.mark.parametrize("ident", [True, 1.5, {}, [], None])
def test_a_bad_id_is_an_invalid_request_with_null_id(tmp_path, ident):
    (reply, _) = converse(tmp_path, {"jsonrpc": "2.0", "id": ident, "method": "ping"}, PING)[0]
    assert reply["error"]["code"] == -32600 and reply["id"] is None


def test_a_string_id_is_echoed(tmp_path):
    (reply,), _ = converse(tmp_path, {"jsonrpc": "2.0", "id": "a-b", "method": "ping"})
    assert reply == {"jsonrpc": "2.0", "id": "a-b", "result": {}}


def test_an_oversized_line_is_a_parse_error_and_the_next_line_is_served(tmp_path):
    replies, _ = converse(tmp_path, b"x" * (graph_mcp.MESSAGE_MAX + 10), PING)
    assert replies[0]["error"]["code"] == -32700 and replies[1]["id"] == 99 and len(replies) == 2


def test_blank_lines_are_skipped(tmp_path):
    replies, _ = converse(tmp_path, b"", b"   ", PING)
    assert [r["id"] for r in replies] == [99]


def test_eof_returns_zero(tmp_path):
    assert converse(tmp_path) == ([], "")


def test_a_last_line_without_a_newline_is_served(tmp_path):
    out = io.BytesIO()
    graph_mcp.serve(tmp_path, None, io.BytesIO(json.dumps(PING).encode()), out, io.StringIO())
    assert json.loads(out.getvalue())["id"] == 99


def test_a_closed_pipe_returns_zero(tmp_path):
    class Broken(io.BytesIO):
        def write(self, data):
            raise BrokenPipeError

    assert graph_mcp.serve(tmp_path, None, io.BytesIO(line_of(PING)), Broken(), io.StringIO()) == 0


def test_a_handler_fault_is_an_internal_error_and_the_server_goes_on(tmp_path, monkeypatch):
    def boom(self, params):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(graph_mcp._Server, "tools_list", boom)
    replies, err = converse(tmp_path, INIT, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, PING)
    assert replies[1]["error"] == {"code": -32603, "message": "internal error"} and replies[2]["id"] == 99
    assert "secret detail" in err and "secret detail" not in json.dumps(replies)


# --- the tools and their arguments ---

CASES = [  # tool, arguments, the CLI's argv (without --json)
    ("graph_status", {}, ["graph", "status"]),
    ("graph_query", {"text": "RunCapHold"}, ["graph", "query", "RunCapHold"]),
    ("graph_query", {"text": "lease", "kind": "file", "limit": 5}, ["graph", "query", "lease", "--kind", "file", "--limit", "5"]),
    ("graph_show", {"target": "pkg/cap.py"}, ["graph", "show", "pkg/cap.py"]),
    ("graph_show", {"target": "pkg/cap.py", "depth": 2}, ["graph", "show", "pkg/cap.py", "--depth", "2"]),
    ("graph_why", {"target": "pkg/cap.py"}, ["graph", "why", "pkg/cap.py"]),
    ("graph_impact", {"path": ["pkg/slots.py", "pkg/./cap.py"]}, ["graph", "impact", "--path", "pkg/slots.py", "--path", "pkg/./cap.py"]),
    ("graph_impact", {}, ["graph", "impact"]),
    ("graph_impact", {"path": []}, ["graph", "impact"]),
    ("graph_diagram", {"view": "repos"}, ["graph", "diagram", "repos"]),
    ("graph_diagram", {"view": "module", "target": "pkg/cap.py"}, ["graph", "diagram", "module", "pkg/cap.py"]),
    ("graph_diagram", {"view": "module", "target": "pkg/cap.py", "depth": 3, "max_nodes": 5},
     ["graph", "diagram", "module", "pkg/cap.py", "--depth", "3", "--max-nodes", "5"]),
    ("graph_diagram", {"view": "flow", "target": "pkg/cap.py"}, ["graph", "diagram", "flow", "pkg/cap.py"]),
    ("graph_diagram", {"view": "flow", "target": "pkg/cap.py", "depth": 8}, ["graph", "diagram", "flow", "pkg/cap.py", "--depth", "8"]),
    ("graph_diagram", {"view": "trace", "target": "pkg/cap.py"}, ["graph", "diagram", "trace", "pkg/cap.py"]),
]


def cli(capsys, *argv: str) -> tuple[str, bool]:
    code = flow.main([*argv, "--json"])
    out = capsys.readouterr().out
    return (out[:-1] if out.endswith("\n") else out), code != 0


@pytest.mark.parametrize("name, arguments, argv", CASES)
def test_each_tool_builds_the_cli_namespace(name, arguments, argv):
    expected = vars(flow.build_parser().parse_args([*argv, "--json"]))
    for key in ("func", "config", "chdir", "command"):
        expected.pop(key)
    assert vars(graph_mcp.check_arguments(name, arguments)) == expected


@pytest.mark.parametrize("name, arguments, argv", CASES)
def test_each_tool_equals_the_cli_json(indexed, capsys, name, arguments, argv):
    result = graph_mcp.call_tool(indexed, None, name, arguments)
    text, failed = cli(capsys, *argv)
    assert result == {"content": [{"type": "text", "text": text}], "isError": failed}
    assert text


def test_a_tool_result_travels_through_serve(indexed, capsys):
    result = tool_reply(indexed, "graph_status")
    text, failed = cli(capsys, "graph", "status")
    assert result["content"][0]["text"] == text and result["isError"] is failed is False
    assert json.loads(text)


def test_tools_list_names_exactly_six_read_only_tools(tmp_path):
    replies, _ = converse(tmp_path, INIT, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    tools = replies[1]["result"]["tools"]
    assert [t["name"] for t in tools] == ["graph_status", "graph_query", "graph_show", "graph_why", "graph_impact",
                                          "graph_diagram"]
    for tool in tools:
        assert tool["annotations"] == graph_mcp.READ_ONLY
        assert tool["inputSchema"]["additionalProperties"] is False and tool["inputSchema"]["type"] == "object"
        assert not {"all", "config", "json"} & set(tool["inputSchema"]["properties"])
    assert tools[1]["inputSchema"]["properties"]["kind"]["enum"] == list(NODE_KINDS)


@pytest.mark.parametrize("arguments, message", [
    ({"text": "x", "limit": 0}, flow._graph_number(1, 50)),
    ({"text": "x", "limit": 51}, flow._graph_number(1, 50)),
])
def test_integer_range_messages_equal_the_cli(arguments, message):
    value = arguments["limit"]
    with pytest.raises(argparse.ArgumentTypeError) as exc:
        message(str(value))
    assert graph_mcp.check_arguments("graph_query", arguments) == str(exc.value)


@pytest.mark.parametrize("value", ["7", True, 1.0, None])
def test_an_integer_of_the_wrong_type(value):
    assert graph_mcp.check_arguments("graph_query", {"text": "x", "limit": value}) == "limit must be a whole number"


def test_show_depth_range():
    assert "not from 1 to 3" in graph_mcp.check_arguments("graph_show", {"target": "a", "depth": 4})


def test_kind_outside_the_list_is_not_echoed():
    message = graph_mcp.check_arguments("graph_query", {"text": "x", "kind": "evil\nkind"})
    assert message.startswith("kind must be one of") and "evil" not in message


def test_missing_and_unknown_arguments():
    assert graph_mcp.check_arguments("graph_show", {}) == "missing required argument: target"
    message = graph_mcp.check_arguments("graph_show", {"target": "a", "evil\nkey": 1})
    assert "evil" not in message and "target, depth" in message
    assert "no arguments" in graph_mcp.check_arguments("graph_status", {"all": True})


@pytest.mark.parametrize("arguments", [{"text": "x" * (graph_mcp.ARG_MAX + 1)}, {"text": "a\x00b"}, {"text": 5}, {"text": None}])
def test_string_limits(arguments):
    assert "string of at most" in graph_mcp.check_arguments("graph_query", arguments)


def test_path_checks():
    assert "not a path inside the repository" in graph_mcp.check_arguments("graph_impact", {"path": ["../x"]})
    assert "not a path inside the repository" in graph_mcp.check_arguments("graph_impact", {"path": ["/etc/passwd"]})
    assert graph_mcp.check_arguments("graph_impact", {"path": "pkg/a.py"}) == "path must be a list of strings"
    assert "each path must be a string" in graph_mcp.check_arguments("graph_impact", {"path": [1]})
    assert "at most" in graph_mcp.check_arguments("graph_impact", {"path": ["a.py"] * (PATHS_MAX + 1)})


@pytest.mark.parametrize("arguments, fragment", [
    ({"view": "repos", "target": "x"}, "no target"),
    ({"view": "trace", "target": "x", "depth": 1}, "no depth"),
    ({"view": "repos", "depth": 1}, "no depth"),
    ({"view": "module", "target": "x", "depth": 4}, "not from 1 to 3"),
    ({"view": "module"}, "needs a target"),
    ({"view": "flow", "target": "x", "max_nodes": 301}, "not from 1 to 300"),
    ({"view": "nope"}, "view must be one of"),
    ({"view": 5}, "view must be one of"),
])
def test_diagram_view_rules(arguments, fragment):
    assert fragment in graph_mcp.check_arguments("graph_diagram", arguments)


def test_flow_depth_8_is_accepted():
    assert vars(graph_mcp.check_arguments("graph_diagram", {"view": "flow", "target": "x", "depth": 8}))["depth"] == 8


def test_base_is_passed_unchanged_and_the_cli_refuses_a_bad_one(indexed, capsys):
    for bad in ("--output=x", "HEAD"):
        result = graph_mcp.call_tool(indexed, None, "graph_impact", {"base": bad})
        text, failed = cli(capsys, "graph", "impact", f"--base={bad}")
        assert result["isError"] is True and failed and result["content"][0]["text"] == text


# --- one code path ---


def test_failures_take_the_same_path(repo, indexed, capsys, monkeypatch):
    monkeypatch.chdir(repo)  # not built: no index
    result = graph_mcp.call_tool(repo, None, "graph_status", {})
    assert result == {"content": [{"type": "text", "text": graph_report.NO_INDEX}], "isError": True}
    monkeypatch.chdir(indexed)
    result = graph_mcp.call_tool(indexed, None, "graph_show", {"target": "nope/missing.py"})
    text, failed = cli(capsys, "graph", "show", "nope/missing.py")
    assert result["isError"] is True and failed and result["content"][0]["text"] == text


def test_an_unknown_tool_is_invalid_params_and_not_echoed(tmp_path):
    replies, _ = converse(tmp_path, INIT, call("evil_tool"), {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                                               "params": {"name": 5}},
                          {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "graph_status", "arguments": []}})
    assert [r["error"]["code"] for r in replies[1:]] == [-32602] * 3
    assert "evil" not in json.dumps(replies[1])
    with pytest.raises(graph_mcp.UnknownTool):
        graph_mcp.call_tool(tmp_path, None, "evil_tool", {})


def test_bad_arguments_are_a_tool_error_not_a_protocol_error(tmp_path):
    result = tool_reply(tmp_path, "graph_show", {})
    assert result["isError"] is True and result["content"][0]["text"] == "missing required argument: target"


def test_an_internal_exception_is_a_fixed_line(indexed, monkeypatch, capsys):
    def boom(args):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(flow, "cmd_graph", boom)
    replies, _ = converse(indexed, INIT, call("graph_show", {"target": "x"}), PING)
    result = replies[1]["result"]
    assert result == {"content": [{"type": "text", "text": "error: internal error in graph_show"}], "isError": True}
    assert "secret detail" in capsys.readouterr().err and replies[2]["id"] == 99


def test_a_system_exit_in_a_call_is_an_internal_error(indexed, monkeypatch):
    def leave(args):
        raise SystemExit(2)

    monkeypatch.setattr(flow, "cmd_graph", leave)
    assert tool_reply(indexed, "graph_status")["content"][0]["text"] == "error: internal error in graph_status"


def test_stray_output_stays_out_of_stdout(indexed, monkeypatch):
    def chatty(args):
        print("one")
        print("two")
        print("three")
        return 0

    monkeypatch.setattr(flow, "cmd_graph", chatty)
    out = io.BytesIO()
    graph_mcp.serve(indexed, None, io.BytesIO(line_of(INIT) + line_of(call("graph_status"))), out, io.StringIO())
    lines = out.getvalue().splitlines()
    assert len(lines) == 2 and json.loads(lines[1])["result"]["content"][0]["text"] == "one\ntwo\nthree"


def test_inside_a_run_the_pinned_snapshot_is_read(repo, monkeypatch, capsys):
    cfg = load_config(repo / ".agentflow" / "config.yaml")
    first = graph_build.build(repo, cfg, download=False).commit
    snapshot = base.pinned(repo)
    base.commit_file(repo, "later.py", b"def later():\n    return 1\n")
    graph_build.build(repo, cfg, download=False)
    monkeypatch.setenv(graph_pin.ENV, str(snapshot))
    monkeypatch.setenv("AGENTFLOW_RUN", base.RUN_ID)
    for name, arguments, argv in (("graph_status", {}, ["graph", "status"]),
                                  ("graph_query", {"text": "later"}, ["graph", "query", "later"]),
                                  ("graph_show", {"target": "pkg/cap.py"}, ["graph", "show", "pkg/cap.py"])):
        result = graph_mcp.call_tool(repo, None, name, arguments)
        text, failed = cli(capsys, *argv)
        assert result == {"content": [{"type": "text", "text": text}], "isError": failed}
    assert first[:12] in graph_mcp.call_tool(repo, None, "graph_status", {})["content"][0]["text"]
    diagram = graph_mcp.call_tool(repo, None, "graph_diagram", {"view": "repos"})
    assert diagram["isError"] is True and "cannot run inside an agentflow run" in diagram["content"][0]["text"]
    replies, _ = converse(repo, INIT, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert len(replies[1]["result"]["tools"]) == 6


class Feed:
    """A stdin that runs a callback between two lines."""

    def __init__(self, *items) -> None:
        self.items = list(items)

    def readline(self, limit=-1) -> bytes:
        while self.items:
            item = self.items.pop(0)
            if callable(item):
                item()
            else:
                return line_of(item)
        return b""


def test_each_call_reads_the_store_fresh(repo):
    cfg = load_config(repo / ".agentflow" / "config.yaml")
    graph_build.build(repo, cfg, download=False)

    def advance():
        base.commit_file(repo, "later.py", b"def later_thing():\n    return 1\n")
        graph_build.build(repo, cfg, download=False)

    replies, _ = converse(repo, stdin=Feed(INIT, call("graph_query", {"text": "later_thing"}, 1), advance,
                                           call("graph_query", {"text": "later_thing"}, 2)))
    before, after = (json.loads(r["result"]["content"][0]["text"]) for r in replies[1:])
    assert "later.py" not in json.dumps(before) and "later.py" in json.dumps(after)


def test_gates_match_the_cli(tmp_path, monkeypatch, capsys):
    ws = wks.make_workspace(tmp_path / "ws")
    monkeypatch.chdir(ws.lib)
    for graph_on in (True, False):
        wks.write_user([ws.lib, ws.app, ws.stray], graph=graph_on)
        result = graph_mcp.call_tool(ws.lib, None, "graph_impact", {})
        text, failed = cli(capsys, "graph", "impact")
        assert result == {"content": [{"type": "text", "text": text}], "isError": failed}
    wks.write_user([ws.lib, ws.app, ws.stray], graph=True)
    wks.set_pack(ws.lib, wks.pack_text({"enabled": True, "share": "none"}))
    result = graph_mcp.call_tool(ws.lib, None, "graph_impact", {})
    text, failed = cli(capsys, "graph", "impact")
    assert result == {"content": [{"type": "text", "text": text}], "isError": failed}


def test_graph_disabled_returns_what_the_cli_says(tmp_path, monkeypatch, capsys):
    root = base.make_repo(tmp_path / "off", enabled=False)
    monkeypatch.chdir(root)
    for name, arguments, argv in CASES[:6]:
        result = graph_mcp.call_tool(root, None, name, arguments)
        text, failed = cli(capsys, *argv)
        assert result == {"content": [{"type": "text", "text": text}], "isError": failed}


# --- the command, over a pipe ---


def env_of(extra: dict | None = None) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in ("AGENTFLOW_RUN", graph_pin.ENV)}
    return {**env, **(extra or {})}


def pipe(cwd: Path, messages: list, *argv: str, env: dict | None = None) -> subprocess.CompletedProcess:
    data = b"".join(line_of(m) for m in messages)
    return subprocess.run([sys.executable, str(FLOW), *argv, "graph", "mcp"], cwd=cwd, input=data, capture_output=True,
                          timeout=120, env=env or env_of())


def test_a_pipe_conversation(built):
    done = pipe(built, [INIT, {"jsonrpc": "2.0", "method": "notifications/initialized"},
                        {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, call("graph_status", None, 2), PING])
    replies = [json.loads(item) for item in done.stdout.splitlines()]
    assert done.returncode == 0 and done.stderr == b""
    assert [r["id"] for r in replies] == [0, 1, 2, 99] and all(r["jsonrpc"] == "2.0" for r in replies)
    assert len(replies[1]["result"]["tools"]) == 6
    assert json.loads(replies[2]["result"]["content"][0]["text"])["commit"]


def test_dash_c_form(built, tmp_path):
    inside = pipe(built, [INIT, call("graph_query", {"text": "RunCapHold"})])
    outside = pipe(tmp_path, [INIT, call("graph_query", {"text": "RunCapHold"})], "-C", str(built))
    assert outside.returncode == 0 and outside.stdout == inside.stdout and b"RunCapHold" in outside.stdout


def test_no_repository_is_one_error_line_and_exit_1(tmp_path):
    done = pipe(tmp_path, [INIT])
    assert done.returncode == 1 and done.stdout == b""
    assert done.stderr.startswith(b"error:") and len(done.stderr.splitlines()) == 1


def tree_hash(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        digest.update(str(path.relative_to(root)).encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def test_nothing_is_written(built):
    calls = [call(name, args, i + 1) for i, (name, args, _) in enumerate(CASES)]
    before = tree_hash(built.parent)  # the repository, its .git and the state dir beside it
    done = pipe(built, [INIT, *calls])
    assert done.returncode == 0 and len(done.stdout.splitlines()) == len(CASES) + 1
    assert tree_hash(built.parent) == before


def test_a_closed_stdout_ends_quietly(built):
    proc = subprocess.Popen([sys.executable, str(FLOW), "graph", "mcp"], cwd=built, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env_of())
    proc.stdout.close()
    proc.stdin.write(line_of(PING) + line_of(PING))
    proc.stdin.close()
    err = proc.stderr.read()
    proc.stderr.close()
    assert proc.wait(timeout=60) == 0 and b"Traceback" not in err


def test_eof_with_no_input_exits_zero(built):
    done = pipe(built, [])
    assert done.returncode == 0 and done.stdout == b"" and done.stderr == b""


def test_inside_a_run_the_server_starts(built):
    done = pipe(built, [INIT, call("graph_diagram", {"view": "repos"}, 1)], env=env_of({"AGENTFLOW_RUN": "20261204-0900-x"}))
    replies = [json.loads(item) for item in done.stdout.splitlines()]
    assert done.returncode == 0 and "result" in replies[0]
    assert replies[1]["result"]["isError"] is True
