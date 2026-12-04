# Spec: knowledge graph slice K8 — the MCP server

Status: proposed

**Depends on:** agentflow-knowledge-graph-k2, agentflow-knowledge-graph-k3a, agentflow-knowledge-graph-k6

Slice K8 of the knowledge graph proposal (`docs/agentflow-knowledge-graph-proposal.md`, §13 "An MCP server", the
rollout table, decision 28), from GitHub issue #78. K2 has shipped the graph CLI's read commands and the run's
pinned snapshot, K3a `graph impact`, and K6 `graph diagram`. K8 adds one command, `agentflow graph mcp`, which serves
those read-only queries as MCP tools over standard input and output, so an interactive Claude Code or Codex session
can call the graph as a tool instead of a shell command. It is a thin layer over the CLI's own functions and adds no
capability the CLI lacks. It is optional: built when asked for, and nothing else depends on it.

## Objective

A developer who works in a repository with an index registers the server once in their own agent's configuration,
and their interactive sessions then get six typed tools whose answers are exactly what the CLI's `--json` prints.
Nothing about runs changes: runs keep using the CLI, and read-only sessions still start with no MCP server.

What K8 delivers:

- `agentflow [-C <path>] graph mcp [--config <path>]`, a stdio JSON-RPC server written with the stdlib, in
  `agentflow/graph_mcp.py`.
- Six tools: `graph_status`, `graph_query`, `graph_show`, `graph_why`, `graph_impact` and `graph_diagram`, each with
  its CLI subcommand's arguments as a JSON schema, less the ones the server fixes (q1, q3).
- One code path: a tool call runs the function its subcommand runs, with `--json` on, and returns what it prints.
- The playbook's registration lines for Claude Code and Codex (q7).

Not in K8:

- A tool for `build` (it writes, and may download) or for `ask` (it costs a session).
- A `graph_status` argument for `--all` (q1), or a per-call `config` or `json` argument (q3).
- Any change to `agents.py`, to `agents.graph_allow`, or to which sessions get an MCP server.
- Any MCP configuration written by agentflow, in a repository or in the user's settings.
- A config key. `graph mcp` has no setting of its own; its tools follow the CLI's existing read rules and the
  `workspace.graph` and `graph.share` gates.
- A port, an HTTP transport, resources, prompts, sampling or any MCP capability other than tools.

## Assumptions

1. `cmd_graph` (`agentflow/flow.py`) and the helpers it calls (`_graph_read`, `_graph_impact`, `_graph_diagram`)
   are the one implementation of the six read subcommands. Some of them print directly (`_graph_diagram`, the
   refusals, `NO_INDEX`), so the server must capture what they print: standard output is the protocol channel.
2. The CLI's argument validators (`_graph_number`, `_graph_path`, the `NODE_KINDS` choices) can be called on their
   own, outside argparse, and raise `argparse.ArgumentTypeError` with the CLI's message.
3. `graph_store.open_read` opens the store read-only, as every read subcommand does today, so the server writes no
   file by reusing them.
4. `-C` is applied by `flow.py`'s `main` (`os.chdir`) before the command runs, so the server lives in the
   repository's directory; `graph impact` reads `Path.cwd()` and stays correct.
5. The MCP specification's stdio transport frames each message as one line of UTF-8 JSON, and the server may write
   only valid MCP messages to standard output. The plan confirms this, and every other protocol detail below,
   against the revision it pins.

## Design

### 1. Starting the server

- `agentflow graph mcp` takes `--config <path>` (the same meaning as on the other graph subcommands) and no other
  argument. The repository is resolved once at start, from the working directory after `-C`, as `_find_repo()`
  resolves it (q3, q5).
- It starts in any repository with a main checkout, whatever `graph.enabled` says and whether an index exists; a
  tool then returns what the CLI returns there (`no index`, a pack error) (q6).
- If no repository is found, it writes one `error:` line to standard error and exits 1 before reading anything.
- It is not refused inside a run. A tool call inside a run (`AGENTFLOW_GRAPH_SNAPSHOT` set) reads the pinned
  snapshot exactly as the CLI does, through `graph_pin.env_snapshot`, and is refused exactly where the CLI refuses
  (q2).
- It reads requests until end of input, then exits 0. A closed output pipe ends it quietly.

### 2. The protocol

The server speaks one pinned revision of the Model Context Protocol: `2025-11-25`, confirmed against the
specification on 2026-12-04 (Open Questions, q8). The plan records the revision and the date it checked, and the
code a `PROTOCOL_VERSION` constant. The newer `2026-07-28` revision is stateless and is not implemented here.

- **Framing.** One JSON-RPC 2.0 message per line on standard input; one per line on standard output, written with
  `json.dumps` (which escapes every newline and control character) and flushed. A line longer than `MESSAGE_MAX`
  (1 MiB, an engine constant) is discarded and answered with a parse error.
- **Methods.** `initialize` (answers with `PROTOCOL_VERSION`, whatever version the client asked for, the
  capability `tools` with `listChanged: false`, and `serverInfo` named `agentflow-graph` with `pack.ENGINE_VERSION`),
  `ping` (an empty result), `tools/list` and `tools/call`. Notifications (`notifications/initialized`,
  `notifications/cancelled` and any other) get no reply. Before `initialize`, every request other than `initialize`
  and `ping` gets an error.
- **Protocol errors** are JSON-RPC error replies, and the server keeps serving after each: a line that is not JSON,
  or nests too deeply to decode (`-32700`, id `null`); a message that is not a single request object, a batch
  included (`-32600`); an unknown method (`-32601`); an unknown tool name, or `params` of the wrong shape
  (`-32602`). An error's message is fixed engine text, plus at most the tool name passed through the same
  printable filter the CLI uses.
- **One request at a time.** Calls run in order, on one thread; nothing is cached between calls.
- **Nothing else on standard output.** During a call, standard output is redirected to a capture buffer, so a print
  in any helper becomes part of the call's result and never a stray protocol line.

### 3. The tools

Tool names, descriptions and schemas are fixed engine text: nothing from a repository or a store can appear in them.
Every schema has `"additionalProperties": false`. Each tool carries the read-only annotations of the pinned revision
(`readOnlyHint: true`, `destructiveHint: false`, `idempotentHint: true`, `openWorldHint: false`) (q4).

| Tool | CLI equivalent | Arguments |
|---|---|---|
| `graph_status` | `graph status --json` | none; no `all` (q1) |
| `graph_query` | `graph query TEXT [--kind K] [--limit N] --json` | `text` (string, required), `kind` (one of `NODE_KINDS`), `limit` (integer 1 to 50, default 10) |
| `graph_show` | `graph show TARGET [--depth N] --json` | `target` (string, required), `depth` (integer 1 to 3, default 1) |
| `graph_why` | `graph why TARGET --json` | `target` (string, required) |
| `graph_impact` | `graph impact [--base C] [--path P ...] --json` | `base` (string, a full commit id), `path` (array of strings, each checked by `_graph_path`) |
| `graph_diagram` | `graph diagram VIEW [TARGET] [--depth N] [--max-nodes N] --json` | `view` (`repos`, `module`, `flow` or `trace`, required), `target` (string; required for `module`, `flow` and `trace`, refused for `repos`), `depth` (`module` 1 to 3, default 1; `flow` 1 to 8, default 4; refused for `repos` and `trace`), `max_nodes` (integer 1 to 300, default 60) |

No tool takes `config` or `json`: `--config` is the one given to `graph mcp`, and `--json` is always on (q3). The
schema states each argument's widest bounds; where the bounds depend on `view`, the server applies the view's own
check, as the CLI's parser does.

**Argument checks** run before any store is opened, and each failure is a tool error result (`isError: true`) whose
text is the CLI's validator message, never an argparse exit:

- a missing required argument, an argument the tool does not take, or a value of the wrong JSON type (a boolean is
  never an integer);
- an integer outside its range (`_graph_number`), a `kind` outside `NODE_KINDS`, a `path` that `_graph_path` refuses;
- a string longer than `ARG_MAX` (1,000 characters, an engine constant), a `path` list longer than
  `graph_impact.PATHS_MAX` (500), or a string holding a NUL (no command line can carry one, so the CLI never sees
  it).

### 4. One code path, and the result

A valid call builds the `argparse.Namespace` the CLI's parser would build for the same arguments (with `json=True`,
the server's `config`, and `graph_all=False`) and runs the same function the subcommand runs. The plan chooses
whether that is `cmd_graph` itself with standard output captured, or a function both `cmd_graph` and the server
call that returns the printed lines and the exit code; either way there is one implementation of each subcommand,
and the server adds no query, cap, filter or gate of its own.

- Each call reads the config, the user's `workspace.graph`, `graph.share` and the store afresh, as a new CLI process
  would, so a result always equals the CLI's at that moment; a rebuild or a config edit needs no restart (q5).
- The result is one `text` content block holding exactly what the CLI prints for the same arguments with `--json`,
  newline-joined, with no trailing newline (q4).
- A non-zero exit code makes it `isError: true`, with the CLI's printed lines as the text: `no index`, a pack
  error, `graph impact`'s refused `--base`, `graph diagram`'s `Missing` or `Ambiguous` target, and, inside a run,
  `graph diagram`'s refusal (`cannot run inside an agentflow run`) (q2, q4).
- No `structuredContent` and no `outputSchema` (q4).
- An exception the CLI would not have caught is a tool error result with one fixed line (`error: internal error in
  <tool>`), and the server keeps serving; its traceback goes to standard error, never to standard output.

### 5. Registration (playbook §18)

agentflow writes no MCP configuration. A new part of playbook §18, "The MCP server", gives (q7):

- Claude Code: `claude mcp add agentflow-graph -- agentflow graph mcp` (and the `-C <path>` form for a server
  pinned to one repository).
- Codex: the `config.toml` entry

  ```toml
  [mcp_servers.agentflow-graph]
  command = "agentflow"
  args = ["-C", "/path/to/repo", "graph", "mcp"]
  ```

- A pack that wants the tools in its build sessions names the server with `--mcp-config` in
  `agents.claude.base_args`; `agents.py` already drops it from every read-only session, so review, sizer and
  precedent sessions keep using the CLI.
- The cross-repository caution of §17/§18 applies unchanged: with `workspace.graph` on, `graph_impact` and
  `graph_diagram repos` show rows from other repositories under the same gates as the CLI.

## Commands

```bash
agentflow graph mcp
agentflow -C ../other-repo graph mcp --config ../other-repo/.agentflow/config.yaml
claude mcp add agentflow-graph -- agentflow graph mcp

# Development
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_mcp.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate
```

## Project structure

New:

- `agentflow/graph_mcp.py`: the protocol loop (framing, `initialize`, `ping`, `tools/list`, `tools/call`, the error
  replies), the fixed tool table (names, descriptions, schemas, annotations), the argument checks and the call into
  the CLI's function with standard output captured. `serve(repo, config, stdin, stdout, stderr) -> int` takes its
  streams as parameters so tests drive it in-process as well as over pipes.
- `agentflow/tests/test_graph_mcp.py`.

Changed:

- `agentflow/flow.py`: the `graph mcp` subparser (`--config` only) and its dispatch; possibly `cmd_graph` split so
  that its lines and exit code can be returned rather than printed (§4).
- Docs: playbook §18 ("The MCP server") and §10 cheat sheet, `ARCHITECTURES.md` §5, `CLAUDE.md`'s commands list and
  knowledge-graph paragraphs (a K8 paragraph), `CHANGELOG.md`, and an "As built in K8" section in the proposal.

Unchanged: `agents.py`, `graph_store.py`, the golden `explain` files, every prompt, every config key.

## Code style

```python
def call_tool(repo: Path, config: str | None, name: str, arguments: object) -> dict:
    """A `tools/call` result: the CLI's `--json` output for the same arguments, `isError` on a non-zero exit or a
    refused argument. Raises `UnknownTool` (a JSON-RPC `-32602`) and nothing else."""
```

Stdlib only (`json`, `sys`, `io`, `contextlib`, `argparse`), as `doctor.py` and `graph_report.py` are. Fixed engine
text for every name, description and message. No project string in any engine file (`test_portability.py`).

## Testing strategy

All in `test_graph_mcp.py`, on the `python` fixture pack with a store built in a temp repository; no real model, no
real MCP client.

- **The conversation over pipes:** `agentflow graph mcp` started as a subprocess, a scripted `initialize`,
  `notifications/initialized`, `ping` and `tools/list` list exactly the six tools, each with the read-only
  annotation and `additionalProperties: false` (issue acceptance 2).
- **One code path:** for each tool, a call's text equals the standard output of the matching
  `agentflow graph <subcommand> --json` for the same arguments, including `graph_query` (success criterion 10), and
  including a failing case (`no index`, an unknown target) with `isError: true`.
- **Errors keep the server serving:** a line that is not JSON, a too-deep nesting, a line over `MESSAGE_MAX`, a
  batch, an unknown method, an unknown tool, a request before `initialize`, a missing argument, an extra argument,
  an oversized argument, a boolean for an integer and an out-of-range integer each give the error of §2 or §3, and a
  following `ping` still answers.
- **Nothing written:** the repository's tree, its `.git` directory and the state dir are byte-identical after a
  conversation that calls every tool.
- **Gates match the CLI:** with `workspace.graph` off and on, and with a sibling whose `graph.share` is `none`,
  `graph_impact` and `graph_diagram repos` return what the CLI returns.
- **Inside a run:** with `AGENTFLOW_GRAPH_SNAPSHOT` naming a pinned snapshot, `graph_query` reads the pin, not the
  live store; `graph_diagram` returns the CLI's refusal with `isError: true` and the server keeps serving (q2).
- **Freshness:** a rebuild between two calls changes the second call's answer with no restart (q5).
- **No stray output:** every line the server writes to standard output parses as a JSON-RPC message.
- **Runs unchanged:** a read-only run session's argv still carries no MCP server (an existing `agents.py` test,
  named in the plan).
- **Off means unchanged:** the full suite, the golden `explain` files, `ruff`, `validate` (0 warnings) and
  `test_portability.py` pass (issue acceptance 3).

## Boundaries

- **Always:** reach a query only through the CLI's own function; check and cap every argument before it reaches
  one; capture standard output during a call; keep serving after any malformed message; read the config and the
  store afresh per call; keep tool names and descriptions fixed engine text.
- **Ask first:** a seventh tool, or any argument the CLI lacks; a change to `agents.py` or to which sessions get an
  MCP server; a transport other than stdio; any MCP capability beyond tools; a config key.
- **Never:** a tool that writes, builds, downloads or starts a session; listening on a port; writing an MCP
  configuration for the user; letting `graph_diagram` or any tool read the live store inside a run where the CLI
  would not; returning data the CLI would not return for the same arguments; importing an MCP SDK or any
  third-party package; changing the golden `explain` files.

## Success criteria

1. A scripted JSON-RPC conversation over pipes lists exactly the six tools (issue acceptance 2).
2. `graph_query` returns what `agentflow graph query --json` returns for the same arguments, and so does every other
   tool for its subcommand; the server offers no tool that writes (proposal success criterion 10, issue
   acceptance 1).
3. Every malformed message, unknown tool and refused argument of the testing list gets an error reply, and the
   server answers the next request.
4. A conversation that calls every tool leaves the repository, its `.git` and the state dir unchanged.
5. Inside a run, the tools read the pinned snapshot, and `graph_diagram` is refused as the CLI refuses it.
6. With the defaults, the suite, the golden `explain` files, `ruff`, `validate` (0 warnings) and
   `test_portability.py` pass unchanged (issue acceptance 3).

## Amendments to the proposal

- §13 "Tools": `graph_status` has no `all` argument, and no tool takes `config` or `json`; `--config` is given once
  to `graph mcp` (q1, q3).
- §13 "Scope": inside a run, `graph_diagram` stays listed and returns the CLI's in-run refusal as a tool error (q2).
- §13 "Who starts it": the playbook gives the Codex `config.toml` entry as well as the Claude Code line (q7).
- §13: a tool result is one text block holding the `--json` output, `isError` on a non-zero exit, with no
  `structuredContent` (q4); each call reads the config and the store afresh (q5); the server starts whatever
  `graph.enabled` says (q6).

## Decisions

Settled by a human (`questions.md`, all option A):

- q1: `graph_status` covers the server's own repository only; no `all` argument.
- q2: six tools always listed; inside a run, `graph_diagram` returns the CLI's refusal as an `isError` result and the
  server keeps serving.
- q3: no per-call `config` or `json` argument; `-C` and `--config` are given once on `graph mcp`'s command line.
- q4: one text content block holding exactly the `--json` output; a non-zero exit is `isError: true` with the CLI's
  printed lines; read-only annotations; no `structuredContent` or `outputSchema`.
- q5: the config and the store are read per call; the repository's checkout is resolved once at start.
- q6: the server starts in any repository with a main checkout, whatever `graph.enabled` says and whether an index
  exists.
- q7: the playbook gives the Claude Code line, the Codex `config.toml` entry and the `--mcp-config` note.

Decided in this spec, from the proposal's Security and Testing lines (a human may change them at approval):

- Protocol faults (not JSON, not a single request, unknown method, unknown tool) are JSON-RPC error replies;
  argument failures are tool error results carrying the CLI validator's message, like every other CLI failure
  (q4's rule).
- `MESSAGE_MAX` (1 MiB) and `ARG_MAX` (1,000 characters) are engine constants the plan may tune, with its reason.
- `graph mcp` is not refused inside a run; its tools follow the CLI's in-run rules.

## Open Questions

None.

**Resolved (2026-12-04, each as recommended)**

- **q1 — `graph_status` and `--all`.** Left out (Design §3, Amendments; proposal decision 29).
- **q2 — `graph_diagram` inside a run.** Always listed; the CLI's refusal returns as `isError` (Design §1, §4).
- **q3 — `config` and `json` arguments.** None; given once on `graph mcp` (Design §1, §3).
- **q4 — The result shape.** One text block, `isError` on a non-zero exit, no `structuredContent` (Design §4).
- **q5 — Freshness.** Per call (Design §4).
- **q6 — `graph.enabled` and a missing index.** The server starts regardless (Design §1).
- **q7 — Registration.** Claude Code line, Codex entry and the `--mcp-config` note (Design §5).

- **q8 — The MCP revision.** Pin `2025-11-25` (checked 2026-12-04; Design §2). The specification's current revision
  is `2026-07-28`, which is stateless (no `initialize`, no `ping`, `server/discover`, per-request `_meta` and
  `resultType`), but `2025-11-25` is the shape §2 describes and confirms its framing, `-32602` for an unknown tool
  and the read-only annotation names. A dual-era client falls back to `initialize` when `server/discover` fails,
  so it works with this server; a client that speaks only `2026-07-28` does not, and moving to it is a later
  slice. The plan sets `PROTOCOL_VERSION = "2025-11-25"` and records the check date.

The protocol revision is not a product question: the proposal (§13) gives it to the plan, which checks §2's
framing, methods, error codes and tool annotations against the pinned revision above.

## As built in K8

- **Pin.** `graph_mcp.PROTOCOL_VERSION` is `2025-11-25`, checked on 2026-12-04. `initialize` answers it whatever the client offers. A client that speaks only `2026-07-28` (stateless, no `initialize`) cannot connect; support is deferred.
- **One code path.** `call_tool` builds the `argparse.Namespace` the CLI parser would build and calls `flow.cmd_graph`, capturing stdout with `contextlib.redirect_stdout` because some graph helpers print directly. A tool's text equals the CLI's `--json` output without its trailing newline; `isError` is a non-zero exit. A tool sets `graph_all` only for `graph_status`, the one parser besides `build` that has `--all`.
- **Faults.** A fault in a non-tool handler is answered with `-32603` and the fixed message `internal error`; the spec's §2 did not list this code. An exception or `SystemExit` inside a tool call becomes the fixed `error: internal error in <tool>` result, with the traceback on stderr only.
- **Working directory.** The server relies on the process's cwd, which `main()` sets from `-C` before `cmd_graph_mcp` runs, so `graph impact`'s git diff behaves as in the CLI.
- **Closed stdout.** `cmd_graph_mcp` ends with exit 0 on EOF or a closed pipe, and redirects stdout to the null device so interpreter shutdown prints nothing.

## Next step

A human approves this spec by editing its status line. Then `writing-plans` writes
`docs/plans/YYYY-MM-DD-agentflow-harness-k8.md`. K8 touches no security-overlay path, but the server parses
messages from another program, so the plan should still apply the `security-and-hardening` skill to §2 and §3.
