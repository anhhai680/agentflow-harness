# Knowledge graph K8: the MCP server Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `agentflow graph mcp` runs a stdlib MCP server over stdio. It offers six read-only tools (`graph_status`, `graph_query`, `graph_show`, `graph_why`, `graph_impact`, `graph_diagram`), and each one returns exactly what the matching `agentflow graph … --json` command prints.

**Architecture:** There is one new engine module, `agentflow/graph_mcp.py`, and it has two layers:
- **The protocol layer.** `serve()` reads newline-delimited JSON-RPC 2.0 from a binary stdin and writes replies to a binary stdout. It answers `initialize`, `ping`, `tools/list` and `tools/call`, ignores notifications, and turns every protocol fault into a JSON-RPC error without stopping.
- **The tool layer.** `call_tool()` checks the arguments with the CLI's own validators, builds the same `argparse.Namespace` the CLI parser would build, and calls `flow.cmd_graph` itself with stdout captured (`contextlib.redirect_stdout`). So a tool and the CLI share one code path: the same gates, the same snapshot rule inside a run, and the same freshness.

`flow.py` gains the `graph mcp` subparser (`--config` only) and `cmd_graph_mcp`, which resolves the repository once at start and calls `serve`.

**Tech Stack:** Python 3.12 stdlib only (`json`, `io`, `sys`, `contextlib`, `argparse`, `traceback`). Tests use pytest, the existing graph fixtures (`test_graph_cli.make_repo`, `test_graph_workspace.make_workspace`/`write_user`, `test_graph_impact.pin_run`) and `subprocess` with `sys.executable agentflow/flow.py graph mcp`.

**Spec:** `docs/agentflow-agentflow-knowledge-graph-k8-proposal.md`, §1 Starting, §2 Protocol, §3 Tools, §4 One code path, §5 Registration, plus its Testing Strategy and Success Criteria.

---

## Global Constraints

- **The protocol revision is pinned:** `PROTOCOL_VERSION = "2025-11-25"`. This was checked against modelcontextprotocol.io on 2026-12-04 (answer q1 = A).
  - The newest revision on that date, 2026-07-28, is stateless: it has no `initialize`, no `ping`, and adds `server/discover`. A client that speaks **only** 2026-07-28 cannot use this server. A client that speaks both revisions can.
  - Support for 2026-07-28 waits for a later slice with its own spec amendment. This plan builds the approved spec §2 unchanged.
  - Whatever `protocolVersion` the client sends, `initialize` answers with `PROTOCOL_VERSION`, and the client decides whether to go on. That is the revision's rule.
- **stdout carries only MCP messages:** one JSON object per line, written with `json.dumps(..., allow_nan=False, separators=(",", ":"))`, then `\n`, then a flush.
  - Diagnostics go only to stderr: an internal error's traceback and the start-up `error:` line.
  - Every call to `cmd_graph` runs inside `contextlib.redirect_stdout(io.StringIO())`. The server writes to the binary stream it was given and never to `sys.stdout`.
- **There is one code path.** A tool calls `flow.cmd_graph(namespace)` and nothing else.
  - Don't refactor `cmd_graph`, `_graph_read`, `_graph_diagram` or `_graph_impact`, and don't copy any of their logic into `graph_mcp.py`.
  - A tool's text is the captured stdout with **one** trailing `\n` stripped.
  - `isError` is `exit != 0`.
- **Argument checks reuse the CLI's validators:** `flow._graph_number(lo, hi)`, `flow._graph_path` and `graph_model.NODE_KINDS` (or wherever `graph query --kind` takes its choices from: use the same object, don't copy it).
  - The commit check for `base` stays in the CLI (`graph_git.is_commit`), so it isn't repeated.
  - argparse never runs inside the server, so it can never `sys.exit` or write to stderr.
- **Untrusted input:** every byte from stdin, and every argument value, comes from an unknown client.
  - No argument value, unknown key or method name is ever echoed in an error message. Messages are fixed text, or the CLI validator's own message, which the CLI already prints.
  - Limits: `MESSAGE_MAX = 1_048_576` bytes per line, `ARG_MAX = 1_000` characters per string argument, and `graph_impact.PATHS_MAX` paths.
- **Errors never stop the server.** Every fault is answered and the next request is served. The server ends with exit 0 on EOF or a closed pipe. The only non-zero exit is a start-up failure (§1).
- **No new config key.** No change to `agents.py`, `graph_store.py`, any prompt, the golden `agentflow/tests/fixtures/explain/*.txt`, or any MCP config file. `graph mcp` writes nothing: not the tree, not `.git`, not the state dir.
- **No project strings** in `graph_mcp.py` (`test_portability.py`). Engine imports stay stdlib + `pyyaml`.
- **The version bump:** this PR raises the version from 3.35 to **3.36** (`pyproject.toml` and `pack.ENGINE_VERSION`) and renames `[Unreleased]` in `CHANGELOG.md` (Task 5). If `main` moves past 3.36 first, bump past it.
- **Lint:** `uvx ruff@0.17.4 check .` must print `All checks passed!` after every task (no assigned lambdas, no `noqa`).
- **The test command for a file:** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/<file> --import-mode=prepend -q`.

## Review Focus

- **Hostile JSON:**
  - a 5,000-digit integer literal (Python raises `ValueError` past `sys.get_int_max_str_digits`);
  - nesting deep enough to raise `RecursionError`;
  - `NaN`/`Infinity` literals;
  - invalid UTF-8;
  - a line over `MESSAGE_MAX`, whose rest must be thrown away without being held in memory.
  Each must come back as `-32700` with `id: null`, and the next request must still be served.
- **Request ids:**
  - A string id is echoed back as is, and is never put into a message.
  - A `bool`, float, object, array or `null` id is `-32600` with `id: null`.
  - A message with no `id` is a notification and gets no reply, even a malformed one.
- **Echoing:** no error text may include client data: an unknown tool name, an unknown argument key, a method name or a path value. The only exception is the CLI's own `_graph_path`/`_graph_number` messages, which contain the value `repr`'d and are the same text the CLI prints.
- **stdout hygiene:** a stray `print` during a call must not reach the protocol stream. A test runs a tool whose CLI path prints several lines and checks that every stdout line parses.
- **The working directory:** `cmd_graph` calls `_find_repo()` (`Path.cwd()`) and `_graph_impact` reads `Path.cwd()`. The server resolves the repo at start, and `call_tool` must run with that repo as the cwd. Check that `cmd_graph_mcp` runs after `main()` applies `-C`, so the cwd is already the repo, and that in-process tests `monkeypatch.chdir(repo)`.
- **The diagram's per-view argument rules:**
  - `target` is required for module, flow and trace, and refused for repos;
  - `depth` is refused for repos and trace;
  - the depth ranges differ (module 1–3, default 1; flow 1–8, default 4).
- **Inside a run:** the snapshot comes from `AGENTFLOW_GRAPH_SNAPSHOT` through `cmd_graph`'s own `graph_pin.env_snapshot`, and `graph_diagram` returns the CLI's refusal as `isError: true`. The server itself is never refused.
- **An empty `path` array behaves like an absent `path`.**

## File Structure

| File | Change | Responsibility |
|---|---|---|
| `agentflow/graph_mcp.py` | New | The constants, `TOOLS`, `check_arguments`, `call_tool`, `UnknownTool` and `serve`: the whole server. |
| `agentflow/flow.py` | Modify | The `graph mcp` subparser (`--config` only, `func=cmd_graph_mcp`) and `cmd_graph_mcp(args) -> int`. |
| `agentflow/tests/test_graph_mcp.py` | New | Protocol tests (in-process, `BytesIO`), argument tests, tool-equals-CLI tests, gate, run and freshness tests, and subprocess pipe tests. |
| `docs/agentflow-playbook.md` | Modify | §18 "The MCP server" (after "Asking the index", before "Troubleshooting"), and a §10 cheat-sheet line. |
| `ARCHITECTURES.md` | Modify | A §5 module-map row for `graph_mcp.py` (after `ask_run.py`). |
| `CLAUDE.md` | Modify | A commands-list line for `agentflow graph mcp`, and a K8 paragraph after K7. |
| `docs/agentflow-agentflow-knowledge-graph-k8-proposal.md` | Modify | An "As built in K8" section: the pin, the check date, and the 2026-07-28 limit. |
| `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | Modify | An `Added` line, and the 3.36 release. |

---

## Task 1: The protocol core of `graph_mcp.py`

**Depends on:** none

**Files:**
- Create: `agentflow/graph_mcp.py`
- Create: `agentflow/tests/test_graph_mcp.py`

**Interfaces:**
```python
PROTOCOL_VERSION = "2025-11-25"
SERVER_NAME = "agentflow-graph"
MESSAGE_MAX = 1_048_576          # bytes in one line, without its newline
ARG_MAX = 1_000                  # characters in one string argument

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS = -32700, -32600, -32601, -32602

def serve(repo: Path, config: str | None, stdin: BinaryIO, stdout: BinaryIO, stderr: TextIO) -> int:
    """Answer one request per line until EOF or a closed pipe; return 0."""
```
In this task, `tools/list` and `tools/call` are still `-32601`. Task 2 and Task 3 add them through one dispatch dict (`_METHODS = {"initialize": ..., "ping": ...}`).

- [ ] **Step 1: Write the failing protocol tests** in `test_graph_mcp.py`.
  - A helper `converse(repo, *messages) -> list[dict]` turns each message into one line (`json.dumps` for a dict, raw bytes as given) in an `io.BytesIO`, runs `serve` with `io.StringIO()` as stderr, and parses every stdout line, asserting that each one is valid JSON. For this task, `repo` can be `tmp_path`.
  - The tests:
    - `test_initialize_answers_the_pinned_revision_and_tools_capability`: `protocolVersion == "2025-11-25"` even when the client asks for `"2099-01-01"`; `capabilities == {"tools": {"listChanged": False}}`; `serverInfo == {"name": "agentflow-graph", "version": pack.ENGINE_VERSION}`.
    - `test_initialized_notification_gets_no_reply` and `test_any_notification_gets_no_reply`, including a malformed one with no `id`.
    - `test_ping_answers_an_empty_result`, before and after `initialize`.
    - `test_a_request_before_initialize_is_refused`: `tools/list` is `-32600` with the fixed message "not initialized: send initialize first".
    - `test_a_second_initialize_is_answered_again`.
    - `test_unknown_method_is_method_not_found`: the message is fixed and does not contain the method name.
    - `test_parse_errors_reply_with_null_id`, parametrized: not JSON; invalid UTF-8 (`b"\xff\xfe"`); a `"1"*5000` integer literal; nesting 100,000 levels deep (`"["*100000`); `NaN`; a JSON array (a batch) is `-32600`; a non-object is `-32600`.
    - `test_bad_jsonrpc_or_id_is_invalid_request`: `jsonrpc` missing or `"1.0"`; id `True`, `1.5`, `{}`, `[]` or `None`. Each gets `-32600` with `id: null`.
    - `test_a_string_id_is_echoed`.
    - `test_an_oversized_line_is_a_parse_error_and_the_next_line_is_served`: a `MESSAGE_MAX + 10`-byte line, then a `ping`.
    - `test_blank_lines_are_skipped`.
    - `test_every_error_leaves_the_server_serving`: each bad message above is followed by a `ping`, and every `ping` is answered.
    - `test_eof_returns_zero`.
    - `test_a_closed_pipe_returns_zero`: stdout is a writer whose `write` raises `BrokenPipeError`.
- [ ] **Step 2: Run them and see them fail**, since the module is missing:
  `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_mcp.py --import-mode=prepend -q`
- [ ] **Step 3: Implement `serve`.**
  - The reader loop is `line = stdin.readline(MESSAGE_MAX + 2)`.
    - An empty read is EOF, so return 0.
    - If the line does not end in `\n` and is longer than `MESSAGE_MAX`, read and discard chunks (`readline(65536)`) up to the next `\n` or EOF, then reply `-32700`.
    - Strip the trailing `\r\n`/`\n`, and skip a line that is blank after `strip()`.
  - Decoding is `line.decode("utf-8")` and then `json.loads(text, parse_constant=_reject_constant)`.
    - `_reject_constant` raises `ValueError` for `NaN`/`Infinity`/`-Infinity`.
    - Catch `ValueError` (it covers `UnicodeDecodeError`, `JSONDecodeError` and the int-digit limit) and `RecursionError`, and reply `-32700`.
  - The shape checks, in this order:
    1. A non-dict (which includes a list) is `-32600`.
    2. With no `"id"` key it is a notification: return with no reply, whatever else is wrong.
    3. An `id` that is not a `str`, or an `int` that is not a `bool`, is `-32600` with `id: null`.
    4. `jsonrpc != "2.0"`, or a `method` that is not a `str`, is `-32600` with the request's id.
  - Dispatch:
    - If the method is not in `_METHODS`, reply `-32601` "method not found".
    - If the method is neither `initialize` nor `ping` and the server is not yet initialized, reply `-32600` "not initialized: send initialize first".
    - `params` must be absent or a dict, otherwise `-32602`.
  - Writing: one helper `_send(stdout, obj)` does `json.dumps(obj, allow_nan=False, separators=(",", ":"))`, encodes it as UTF-8, adds `b"\n"`, then writes and flushes. A `BrokenPipeError` or `ConnectionResetError` anywhere in the loop returns 0.
  - An exception that escapes a handler writes its traceback to `stderr` and replies `-32603` "internal error". The server keeps serving.
- [ ] **Step 4: Run the tests and see them pass**, with the same command as Step 2.
- [ ] **Step 5: Lint:** `uvx ruff@0.17.4 check .`, which must print `All checks passed!`.

**Security checks:**
- Memory is bounded by `MESSAGE_MAX + 2` per read.
- No input value appears in any message.
- A deeply nested document raises `RecursionError`, and the server catches it.

---

## Task 2: The tool table, `tools/list` and the argument checks

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/graph_mcp.py`
- Modify: `agentflow/tests/test_graph_mcp.py`

**Interfaces:**
```python
READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
TOOLS: tuple[dict, ...]   # six entries: {"name", "description", "inputSchema", "annotations": READ_ONLY}

def check_arguments(name: str, arguments: dict) -> argparse.Namespace | str:
    """The Namespace the CLI parser would build for this tool, or the one-line message of the first bad argument."""
```

| Tool | `inputSchema` properties | Namespace (all of them also get `graph_command`, `json=True`, `graph_all=False`; `config` is added by `call_tool`) |
|---|---|---|
| `graph_status` | none | `graph_command="status"` |
| `graph_query` | `text` string (required); `kind` enum of the CLI's kinds; `limit` integer 1–50 (default 10) | `text`, `kind` (or `None`), `limit` |
| `graph_show` | `target` string (required); `depth` integer 1–3 (default 1) | `target`, `depth` |
| `graph_why` | `target` string (required) | `target` |
| `graph_impact` | `base` string; `path` array of string (maxItems `PATHS_MAX`) | `base` (or `None`), `path` (or `None`; an empty list becomes `None`) |
| `graph_diagram` | `view` enum repos/module/flow/trace (required); `target` string; `depth` integer 1–8; `max_nodes` integer 1–300 (default 60) | `graph_command="diagram"`, `diagram_view`, `max_nodes`; `target` only for module, flow and trace; `depth` only for module (default 1) and flow (default 4) |

Every schema has `"type": "object"` and `"additionalProperties": False`. No tool takes an `all`, `config` or `json` argument. Before writing the table, read the `graph` subparsers in `flow.py` (around lines 1524–1581) so the Namespace attribute names and defaults (`dest=`) match them exactly. Read `_graph_read` and `_graph_diagram` for any attribute they read with plain `args.x` and not `getattr`.

- [ ] **Step 1: Write the failing tests:**
  - `test_tools_list_names_exactly_six_read_only_tools`: the names, every `annotations == READ_ONLY`, every `additionalProperties is False`, and no `all`/`config`/`json` property.
  - `test_each_tool_builds_the_cli_namespace`, parametrized per tool: for valid arguments, the `check_arguments` Namespace equals the `vars()` of the CLI parser's own `parse_args([...])` for the same command (build it from `flow`'s parser function), with `func`/`config` removed. This pins the shape to argparse.
  - `test_integer_messages_equal_the_cli`: `limit` 0, 51, `"7"` (a string) and `True` (a bool), and `depth` 4. A range miss gives the text of `flow._graph_number(lo, hi)` for `str(value)`. A wrong type gives "limit must be a whole number".
  - `test_kind_outside_the_list`: a fixed message that lists the kinds and does not echo the value.
  - `test_missing_required_argument` and `test_unknown_argument_key_is_not_echoed`: the key `"evil\nkey"` does not appear in the message, which lists the tool's arguments instead.
  - `test_string_limits`: a string over `ARG_MAX`; a string with `"\x00"`; a non-string `text`.
  - `test_path_checks`: a path outside the repo gives `_graph_path`'s message; a non-list `path`; a non-string item; more than `PATHS_MAX` items.
  - `test_diagram_view_rules`: repos with `target` is refused; trace with `depth` is refused; module with `depth` 4 is refused; flow with `depth` 8 is accepted; module with no `target` is refused; `max_nodes` 301 is refused.
- [ ] **Step 2: Run them and see them fail:**
  `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_mcp.py --import-mode=prepend -q`
- [ ] **Step 3: Implement `TOOLS`, `check_arguments` and the `tools/list` handler**, which returns `{"tools": list(TOOLS)}`.
  - Integers: accept only `type(v) is int`. Then call `flow._graph_number(lo, hi)(str(v))` and turn its `argparse.ArgumentTypeError` into `str(err)`.
  - Paths: call `flow._graph_path(item)` and catch `ArgumentTypeError` the same way.
  - Import `flow` lazily inside the function, the way the other CLI-facing modules do, so importing `graph_mcp` does not load the CLI.
- [ ] **Step 4: Run the tests and see them pass**, with the Step 2 command.
- [ ] **Step 5: Lint:** `uvx ruff@0.17.4 check .`.

**Security checks:**
- No argument reaches `cmd_graph` without passing the same validator the CLI parser applies.
- `base` is passed through unchanged, and the CLI's `graph_git.is_commit` (`_is_id` first) refuses an option-like value such as `--output=x`. A test for this goes in Task 3.

---

## Task 3: `call_tool` and `tools/call` over `cmd_graph`

**Depends on:** Task 2

**Files:**
- Modify: `agentflow/graph_mcp.py`
- Modify: `agentflow/tests/test_graph_mcp.py`

**Interfaces:**
```python
class UnknownTool(Exception):
    """The tool name is not one of TOOLS: a JSON-RPC -32602, never a tool result."""

def call_tool(repo: Path, config: str | None, name: str, arguments: object) -> dict:
    """{"content": [{"type": "text", "text": ...}], "isError": bool}: the CLI's --json output for this tool."""
```
- `call_tool` raises `UnknownTool` for a name that is not in `TOOLS`, and nothing else.
- Bad arguments give `{"content": [text(message)], "isError": True}`.
- Otherwise it sets `namespace.config = config` and runs `exit = flow.cmd_graph(namespace)` inside `redirect_stdout(buf)`. It returns the text `buf.getvalue()` with one trailing `\n` removed, and `isError` is `exit != 0`.
- Any exception (including `SystemExit`) writes its traceback to `sys.stderr` and returns the fixed text `error: internal error in <tool>`, where `<tool>` is the name from `TOOLS` and not the client's string, with `isError: True`.
- The `tools/call` handler:
  - `name` must be a `str`, otherwise `-32602`.
  - `arguments` may be absent (`{}`) or a dict, otherwise `-32602`.
  - `UnknownTool` is `-32602` "unknown tool", with the name not echoed.
  - It calls `call_tool(repo, config, name, arguments)`.

- [ ] **Step 1: Write the failing tests.** They reuse the `test_graph_cli` fixtures: import `make_repo`, the module-scoped `built` repo, the `outside_a_run` and `offline` autouse fixtures (re-declare them, or import them into this module), and `monkeypatch.chdir(repo)`.
  - `test_each_tool_equals_the_cli_json`, parametrized over the six tools with arguments that hit the built toy repo (a query text, a show/why target from `GREET`-like toy paths, impact with `path`, and each diagram view the toy repo supports). Expected text = `capsys` output of `flow.main` run with the same argv plus `--json`, with one trailing newline stripped. Expected `isError` = its exit != 0.
  - `test_failures_take_the_same_path`:
    - no index (`make_repo`, not built) gives `graph_report.NO_INDEX` and the CLI's exit;
    - an unknown show target gives the CLI's text with `isError: True`;
    - a `base` that is not a commit, such as `"--output=x"` or `"HEAD"`, gives the CLI's refusal.
  - `test_unknown_tool_is_invalid_params_and_not_echoed`.
  - `test_bad_arguments_are_a_tool_error_not_a_protocol_error`.
  - `test_an_internal_exception_is_a_fixed_line`: monkeypatch `flow.cmd_graph` to raise. The text is `error: internal error in graph_show`, the traceback is on stderr, and the next request is answered.
  - `test_stray_output_stays_out_of_stdout`: monkeypatch `flow.cmd_graph` to `print` three lines and return 0, then run it through `serve`. Exactly one stdout line comes back, it is a valid JSON-RPC reply, and its text holds the three lines.
  - `test_inside_a_run_the_pinned_snapshot_is_read`:
    - Use the `test_graph_cli` pinned-snapshot pattern (`pinned(repo)`, `monkeypatch.setenv(graph_pin.ENV, …)`, `AGENTFLOW_RUN`), then change the live store with `commit_file` and a rebuild. `graph_show`/`graph_query` return the snapshot's answer, equal to the CLI's under the same env.
    - `graph_diagram` returns the CLI's "cannot run inside an agentflow run" line with `isError: True`.
    - `initialize` and `tools/list` still work.
  - `test_each_call_reads_the_store_fresh`: one `serve` conversation calls `graph_query`, then (between messages, through a stdin object that runs a callback) commits a new file and runs `graph build`, then queries again. The second answer sees the new node.
  - `test_gates_match_the_cli`: use `test_graph_workspace.make_workspace` and `write_user` with `workspace.graph` off and then on, and a sibling with `graph.share: none` (`set_pack`). `graph_impact` equals `agentflow graph impact --json` in each case, so a gated sibling's rows never appear.
  - `test_graph_disabled_returns_what_the_cli_says`: `make_repo(enabled=False)`. Each tool equals the CLI's output and exit.
- [ ] **Step 2: Run them and see them fail:**
  `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_mcp.py --import-mode=prepend -q`
- [ ] **Step 3: Implement `UnknownTool`, `call_tool` and the `tools/call` handler** as the Interfaces block describes.
  - Keep `redirect_stdout` as narrow as the single `cmd_graph` call.
  - Don't catch `KeyboardInterrupt`.
- [ ] **Step 4: Run the tests and see them pass**, with the Step 2 command, and run `test_graph_cli.py`, which must be unchanged and still pass:
  `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_cli.py --import-mode=prepend -q`
- [ ] **Step 5: Lint:** `uvx ruff@0.17.4 check .`.

**Security checks:**
- The gates, `graph.share`, `workspace.graph`, `workspace.calls` and the snapshot rule are all enforced by `cmd_graph`, never re-implemented. The equality tests prove it.
- An internal error never sends the exception text or a traceback to stdout.

---

## Task 4: `agentflow graph mcp` in `flow.py`, and the pipe tests

**Depends on:** Task 3

**Files:**
- Modify: `agentflow/flow.py`
- Modify: `agentflow/tests/test_graph_mcp.py`

**Interfaces:**
```python
def cmd_graph_mcp(args: argparse.Namespace) -> int:
    """Resolve the repository once, then serve MCP on stdio until EOF; 1 with one `error:` line on stderr if there is no repository."""
```
- The subparser: `graph_sub.add_parser("mcp", help="serve the graph's read-only tools over MCP on stdio")`. It takes `--config` only (no `--json`, no `--all`), and `set_defaults(func=cmd_graph_mcp)`. Don't use `_graph_arg`, because that would set `func=cmd_graph` and add `--json`.
- `cmd_graph_mcp`:
  - Call `repo = _find_repo()`. On a `ConfigError` (or the error `_find_repo` raises outside a repository), print one `error: …` line to **stderr** and return 1, before reading any stdin.
  - Then call `graph_mcp.serve(repo, args.config, sys.stdin.buffer, sys.stdout.buffer, sys.stderr)`.
  - If a `BrokenPipeError` or a closed stdout reaches here, `dup2` `os.devnull` over `sys.stdout.fileno()`, as the Python docs advise, so the interpreter's exit flush is quiet. Return 0.
  - Not refused inside a run: `cmd_graph`'s run refusals don't apply to `mcp`. Leave the `cmd_graph` refusal list as it is.

- [ ] **Step 1: Write the failing pipe tests.** Each runs `subprocess.run([sys.executable, str(FLOW), "graph", "mcp"], cwd=repo, input=..., capture_output=True, timeout=120)`, where `FLOW = ENGINE / "flow.py"` as in `test_plug_and_play.py`.
  - `test_a_pipe_conversation`: send `initialize`, `notifications/initialized`, `tools/list`, one `tools/call` (`graph_status`) and `ping`.
    - The exit is 0, every stdout line parses as JSON-RPC 2.0, and exactly four replies come back, with the ids in order.
    - `tools/list` names exactly six tools.
    - stderr is empty.
  - `test_dash_c_form`: `[…, "-C", str(repo), "graph", "mcp"]` run from `tmp_path` gives the same `graph_status` text.
  - `test_no_repository_is_one_error_line_and_exit_1`, run from a non-git `tmp_path`: the exit is 1, stdout is empty, and stderr is one line starting with `error:`.
  - `test_nothing_is_written`: take a hash snapshot of the repo tree, `.git` (minus `index` mtime noise: hash the contents of the files) and the state dir before and after a conversation that calls every tool. All three are byte-identical.
  - `test_a_closed_stdout_ends_quietly`: start it with `Popen`, close the read end of stdout, write a `ping`, close stdin. The exit is 0 and stderr has no traceback.
  - `test_eof_with_no_input_exits_zero`.
  - `test_inside_a_run_the_server_starts`: with `AGENTFLOW_RUN` set in the env, `initialize` is answered, so the server itself is not refused.
- [ ] **Step 2: Run them and see them fail:**
  `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_mcp.py --import-mode=prepend -q`
- [ ] **Step 3: Add the subparser and `cmd_graph_mcp`.** Import `graph_mcp` lazily inside `cmd_graph_mcp`.
- [ ] **Step 4: Run the tests and see them pass**, with the Step 2 command. Then re-run the unchanged "runs unchanged" tests and the golden explain test:
  `uv run --no-project --with pyyaml --with pytest pytest "agentflow/tests/test_agents.py::test_a_read_only_claude_call_allows_only_read_tools_and_no_mcp" "agentflow/tests/test_agents.py::test_a_read_only_claude_call_drops_the_packs_mcp_config" agentflow/tests/test_explain_golden.py --import-mode=prepend -q`
- [ ] **Step 5: Lint:** `uvx ruff@0.17.4 check .`.

**Security checks:**
- The repository is fixed at start and cannot be changed by any request: there is no `-C`, `config` or path-to-repo argument in any tool.
- The start-up error goes to stderr only, so a client never sees a non-protocol line on stdout.
- The nothing-written test covers the tree, `.git` and the state dir.

---

## Task 5: Docs, the changelog and the 3.36 release

**Depends on:** Task 4

**Files:**
- Modify: `docs/agentflow-playbook.md`
- Modify: `ARCHITECTURES.md`
- Modify: `CLAUDE.md`
- Modify: `docs/agentflow-agentflow-knowledge-graph-k8-proposal.md`
- Modify: `CHANGELOG.md`
- Modify: `pyproject.toml`
- Modify: `agentflow/pack.py`

- [ ] **Step 1: Playbook §18 "The MCP server".** Add it as a new subsection after "Asking the index" and before "Troubleshooting" (find them with `grep -n '^##' docs/agentflow-playbook.md`). It covers:
  - what the six tools return (the `--json` output of the same command) and their arguments;
  - the pinned revision 2025-11-25, and that a client speaking only 2026-07-28 cannot connect;
  - registration with `claude mcp add agentflow-graph -- agentflow graph mcp` and the `-C <path>` form, and the Codex `[mcp_servers.agentflow-graph]` entry (`command = "agentflow"`, `args = ["-C", "/path/to/repo", "graph", "mcp"]`);
  - that agentflow writes no MCP config, and that a pack that wants it in runs adds `--mcp-config` to `agents.claude.base_args` itself, while read-only roles still drop it;
  - the cross-repository caution from spec §5;
  - that inside a run the pinned snapshot is read and `graph_diagram` is refused.
  Add one line to the §10 cheat sheet: `agentflow graph mcp [--config F]`.
- [ ] **Step 2: ARCHITECTURES.md §5.** Add a module-map row for `graph_mcp.py` after the `ask_run.py` row: the stdio MCP server, its six read-only tools over `cmd_graph`, and its stdlib JSON-RPC.
- [ ] **Step 3: CLAUDE.md.** Add a commands-list line, `bin/agentflow graph mcp # the graph's six read-only tools over MCP on stdio (revision 2025-11-25); not refused inside a run, where it reads the pinned snapshot`. Add a K8 paragraph after the K7 paragraph that names `graph_mcp.py`, `serve`/`call_tool`/`check_arguments`, the one code path (`cmd_graph` with stdout captured), the protocol faults versus `isError` results, `MESSAGE_MAX`/`ARG_MAX`, and that it adds no config key and writes no MCP config.
- [ ] **Step 4: The spec's "As built in K8" section.** Record:
  - `PROTOCOL_VERSION = "2025-11-25"`, checked on 2026-12-04;
  - the 2026-07-28 limitation, and that support waits for a later slice with its own amendment;
  - the capture choice (`redirect_stdout` around `cmd_graph`, with no refactor);
  - the `-32603` reply for a handler fault.
  Don't change the spec's approved sections.
- [ ] **Step 5: The changelog and the version.**
  - Add the line `Added: agentflow graph mcp, an MCP server on stdio with six read-only knowledge-graph tools that return the CLI's --json output (K8)` under `## [Unreleased]`.
  - Raise `pyproject.toml` `version` and `agentflow/pack.py` `ENGINE_VERSION` from `"3.35"` to `"3.36"`.
  - Rename `## [Unreleased]` to `## [3.36] - 2026-12-04`, and add a fresh, empty `## [Unreleased]` above it.
- [ ] **Step 6: Run the checks:**
  - `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_portability.py agentflow/tests/test_graph_mcp.py --import-mode=prepend -q`, which must pass.
  - `bin/agentflow validate`, which must print `0 warnings`.
  - `uvx ruff@0.17.4 check .`, which must print `All checks passed!`.

**Security checks:**
- The docs tell a user that registering the server exposes only the read-only tools of one repository.
- The docs repeat the caution against registering it for a repository the user doesn't trust the index of.
- No doc suggests `--mcp-config` for read-only roles.

---

## Deferred

- **Support for MCP revision 2026-07-28** (stateless; `server/discover`; `_meta.protocolVersion`): this needs its own spec amendment and a later slice.
- **Any HTTP/SSE transport, write tools, `--all`/workspace-wide serving, or written MCP config:** these are out of scope by spec §Boundaries.
