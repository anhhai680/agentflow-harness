# Spec: safe parsing in one module, and no network in tests (run friction 3/3) — V1

Status: proposed

**Depends on:** issue-311 (on `main`; the proposal's order, not a code dependency)

Issue #312. Change 3 of `docs/proposals/agentflow-run-friction-proposal.md` (approved), decision D5.
Answers to this run's idea questions are marked **(q1)** to **(q5)**. Choices nobody was asked about are marked **(here)**.

## Objective

15 of the 96 blocking review findings since 2026-12-11 were about untrusted input or resource limits. Seventeen engine
modules parse YAML or dates from outside themselves (the issue names 13; `layers.py`, `detect_gitlab.py`, `ci_tools.py` and
`workspace_pins.py` do too), each with its own limits and its own list of caught exceptions. And nothing stops a test from
reaching a real host: `test_both_on_boards_tracker` calls `dev.azure.com` today and passes, because the engine
records the failed call and carries on.

After this change:

- One module, `agentflow/untrusted.py`, parses YAML and dates, and a test refuses any other way in.
- A test that tries to reach a real host from the test process fails, and names the host.

Two rules bound the change: every file that loads today still loads, and no config key is added.

## Current behaviour

The config reader already lets errors through that its callers don't catch. Measured on this branch with
`layers.parse_config`:

| Text | Raised | Caught by `config.py` |
|---|---|---|
| `a: 2001-99-99`, `a: !!int zz` | `ValueError` | no |
| `a: !!bool x` | `KeyError` | no |
| `a: !!timestamp foo` | `AttributeError` | no |
| `a: !!int ''` | `IndexError` | no |
| `a: "\UFFFFFFFF"` | `OverflowError`, already from `yaml.compose` and `yaml.parse` | no |
| 5,000 nested `[` | `RecursionError` | yes |

So a pack with one bad date ends in a traceback, although `config._read_yaml` promises never to show one.

## Contracts

### Contracts this module provides

`agentflow/untrusted.py` is a leaf: it imports the stdlib and `yaml`, and no other engine module.

```python
MAX_DEPTH = 64                # these two move here from layers.py
MAX_EXPANDED_NODES = 100_000
MAX_TIME_CHARS = 64

class Refused(ValueError): ...          # over a limit; the text ends a sentence that starts with the file's name
class Unreadable(yaml.YAMLError): ...   # what PyYAML raised that is not a YAMLError, with the same text

def parse_yaml(text: str, max_bytes: int, *, merge_limit: bool = True, value_limits: bool = True,
               tags: Mapping[str, Callable[[], object]] | None = None) -> Any: ...
def compose_yaml(text: str, max_bytes: int) -> yaml.Node | None: ...
def yaml_events(text: str, max_bytes: int) -> Iterator[yaml.Event]: ...
def iso_date(text: object, max_chars: int = MAX_TIME_CHARS) -> date: ...
def iso_datetime(text: object, max_chars: int = MAX_TIME_CHARS) -> datetime: ...

def expanded_size(node: Any) -> int: ...              # these two move here from layers.py, unchanged
def expansion_problem(node: Any) -> str | None: ...
```

**C1. The YAML functions**

- They raise only `Refused` and `yaml.YAMLError`, whatever the text holds. `yaml_events` keeps that promise while it is
  being iterated.
- `parse_yaml` and `compose_yaml` read one document. An empty text, or one with only comments, is `None`; a second
  document is a `yaml.YAMLError`. `yaml_events` gives the events of every document, and its caller judges them.
- The order is fixed: the byte limit, composing, `merge_limit`, building, `value_limits`. The first one that fails is
  the one reported.
- `max_bytes` has no default, so each caller states its limit. It counts UTF-8 bytes, a text of exactly `max_bytes` is
  read, and a lone surrogate counts as three bytes, so counting never raises (PyYAML then refuses the character).
- `merge_limit` refuses merge keys (`<<`) that would build more than `MAX_EXPANDED_NODES` entries, or that merge
  themselves, before anything is built. `value_limits` refuses a value that contains itself, nests past `MAX_DEPTH` or
  expands past `MAX_EXPANDED_NODES`. Both are on by default, and a caller turns one off by name **(q1)**.
- `compose_yaml` and `yaml_events` build no value, so they have the byte limit and the "nested too deeply" refusal and no
  expansion limit.
- `yaml_events` is a generator. Nothing is checked, the byte limit included, until the first event is asked for, so the
  caller's `try` goes around the loop. An exception the caller raises in its own loop passes unchanged.
- `tags` maps a local tag, as the file writes it (`!reference`), to a function that builds its placeholder. The tag's
  content isn't built, but the merge limit still counts it. Any other unknown tag is a `yaml.YAMLError`, as today. `tags`
  holds for that call only: nothing is registered on `yaml.SafeLoader`.

**C2. The exceptions**

`Refused` never quotes the file, so its text is safe to show. These are all of its texts. The five about
expansion are today's words, and the other two are what `config.py` says for the same cases:

| Cause | Text |
|---|---|
| over `max_bytes` | `is larger than <max_bytes> bytes` |
| `merge_limit` | `expands to more than 100000 values (merge keys)`, or `holds a YAML merge key (<<) that merges itself` |
| `value_limits` | `holds a YAML anchor that refers to itself`, `is nested more than 64 levels deep`, or `expands to more than 100000 values (nested aliases)` |
| PyYAML's `RecursionError` | `is nested too deeply to read` |

`Unreadable` replaces a `ValueError`, `LookupError`, `TypeError`, `AttributeError` or `OverflowError` from PyYAML (the types
`detect.UNPARSABLE` lists today). Its text is `str()` of the original, which is its `__cause__`. Like any `yaml.YAMLError`,
its text can quote the file, so a caller that hides PyYAML's texts today still hides them. A `Refused` is never turned
into an `Unreadable`, although it is a `ValueError`. An error that isn't about the text, such as `MemoryError`, passes.

**C3. The date functions**

- They raise only `ValueError`: for a value that isn't text, is longer than `max_chars`, isn't an ISO date or time, or is
  out of range. A value of exactly `max_chars` characters is read.
- Unlike `Refused`, their texts stand alone, because the command line and the dashboard print them after `error:` and
  `bad date range:`. They are `a date must be text`, `a date is at most <max_chars> characters` (neither quotes the
  value), and otherwise the text of `fromisoformat`, as today.
- They accept what `fromisoformat` accepts. `iso_datetime` returns a time without a zone as it is. Rules about the zone,
  the characters or the pattern stay in the caller.

### Names that stay in `layers.py`

`parse_config`, `ConfigRefused`, `expanded_size`, `expansion_problem`, `MAX_DEPTH`, `MAX_EXPANDED_NODES`,
`MAX_CONFIG_BYTES` and `read_config_text`. Their callers don't change.

- `ConfigRefused` is `untrusted.Refused` itself, not a subclass, so an `except` of either catches both. `expanded_size`,
  `expansion_problem`, `MAX_DEPTH` and `MAX_EXPANDED_NODES` are the same objects as in `untrusted.py`.
- `parse_config(text)` is `parse_yaml(text, MAX_CONFIG_BYTES)`. It now raises only `ConfigRefused` and `yaml.YAMLError`.
  An `except RecursionError` around it no longer fires: `layers._read` and `config_edit._parse_user` drop theirs, and
  the one in `config.py` stays, because that file needs no edit.
- `_measure` and `_merged_entries` move, and `test_layers_bombs.py` patches `untrusted._measure`.
- `detect.UNPARSABLE` stays in `detect.py`: the JSON and TOML readers and `doctor_ci.py` still catch it.

### The test helpers' interfaces

```python
# agentflow/tests/parse_scan.py: reads no file; `trees` is what test_invariants.engine_trees() returns
def parse_hits(trees: Mapping[str, ast.AST]) -> list[str]: ...   # one line per use that is refused; empty when none

# agentflow/tests/network_block.py
class Blocked(OSError): ...          # what a refused connection, send or lookup raises; its text names the host
def install() -> None: ...           # adds the audit hook; a second call does nothing
def take_attempts() -> list[str]: ... # the hosts refused since the last call, oldest first, and forgets them
```

### Routes and messages

No route, message, model or stored file is added, and no reply changes its shape.

- `GET /api/metrics` and `GET /api/scorecard`: a `from` or `to` over 64 characters stays a 400 with
  `{"error": "bad date range: ..."}`. Only the words after the colon change.
- `GET /api/config`: a pack with a value from "Current behaviour" is answered with `load_error`, as any pack that isn't
  valid. `POST /api/config/preview` and `/api/config/save` report such a value in the `text` they are sent as an error of
  the file (`not valid YAML: ...`).

### Contracts this module needs

- PyYAML 6: `SafeLoader`, `compose`, `parse`, `YAMLError` and the node and event classes. No engine module.
- Python 3.12: `date.fromisoformat` and `datetime.fromisoformat` raise `ValueError` for any text they refuse.

No other spec names `issue-312` or `untrusted.py` (checked 2026-12-29). `agentflow-issue-248.md` relies on
`layers.parse_config` raising `yaml.YAMLError` and `ConfigRefused`, a `ValueError`, which still holds.

## Design

### 1. The callers

YAML. "Both" means `merge_limit` and `value_limits`.

| Caller | Byte limit, as today | Expansion limits |
|---|---|---|
| `layers.parse_config` | 128 KiB (`MAX_CONFIG_BYTES`) | both, as today |
| `config_edit.py`, 3 `safe_load` | 128 KiB (`MAX_TEXT`) | both **(here)**: this text has already passed `parse_config` |
| `config_edit.py`, 2 `compose` | 128 KiB (`MAX_TEXT`) | none to apply: `compose_yaml` builds nothing |
| `hitl.py`, another repository's config for the digest | 128 KiB | none **(q1)** |
| `backlog_file.py`, 2 calls | 1,000,000 bytes (`FILE_MAX`) | none **(q1)** |
| `detect.py`, GitHub workflows and Azure pipelines | 1 MiB (`detect.MAX_BYTES`) | none **(q1)** |
| `ci_tools.py`, workflows | 1 MiB | none **(q1)** |
| `detect_gitlab.py`, `.gitlab-ci.yml` | 1 MiB | `merge_limit` only, as today; `tags` for `!reference` |
| `workspace_pins.py`, through `yaml_events` | 1 MiB (`MAX_BYTES`) | its own rules, unchanged |

Dates:

| Caller | Length limit |
|---|---|
| `claims.py` | 40, as today, with its checks for printable ASCII and a zone |
| `claims_boards.py` | cuts the text at 64, as today; passes 69, because it then writes `Z` as `+00:00` |
| `lessons.py`, `retro.py`, `doctor_gitlab.py` | 10; each keeps its own pattern |
| `events.py`, `gitlab_issues.py`, `views_cli.py`, `dashboard.py` | the default of 64 **(q3)** |

A date over the limit is handled the way that caller handles an invalid date today: `None`, `UNKNOWN`, a 400 reply or a
command-line error.

**What a person sees change:** a config file with a value like those under "Current behaviour" now gives the normal
"cannot read" message instead of a traceback, on the command line and in the Settings page's YAML tab. Text that is
nested too deeply is worded by `Refused` everywhere. An edit in `config_edit.py` whose text passes a limit part-way is an
`EditError`; `_comments` gives no comments for a refused text, as for one that isn't YAML.

`backlog_file.py` reports a refusal as `is larger than 1000000 bytes` on the file, not as "is not valid YAML". Its `parse`
had no byte limit of its own, but every reader of the file has this one, so no file that loads today is refused.

### 2. The rule in `test_invariants.py` **(q2)**

Its code goes in a helper, `agentflow/tests/parse_scan.py`, as for the other scans. It reads every `agentflow/*.py`
except `untrusted.py`:

- **YAML is an allow list (here)**, so a parsing function nobody thought of is refused too. Other modules may use only
  `YAMLError`, `dump`, `safe_dump`, `SafeDumper`, and PyYAML's classes whose names end in `Node` or `Event`. Refused: any
  other name, a loader class, `from yaml import *`, a `yaml` submodule other than `yaml.nodes`, and the module used as a
  plain value (for example `getattr(yaml, name)`). An alias (`import yaml as y`) is followed.
- **Dates:** any use of the attribute `fromisoformat`.
- **Exceptions:** one `yaml.safe_load` each in `config.py` (the shipped defaults) and `user_seed.py` (text it has just
  rendered). A second call in either file fails.
- **Limits turned off:** both `merge_limit=False` and `value_limits=False` are allowed in `hitl.py`, `backlog_file.py`,
  `detect.py` and `ci_tools.py`, and only `value_limits=False` in `detect_gitlab.py`. A value that isn't a literal, or
  arguments passed with `**`, are refused.

A failure names the file, the line and the function to use instead.

The entry points the issue asks about all move behind the module: `yaml.SafeLoader` in `layers.py`, `yaml.compose` in
`config_edit.py`, and two the issue doesn't list, `yaml.load` in `detect_gitlab.py` and `yaml.parse` in
`workspace_pins.py`.

### 3. The network block

The code is `agentflow/tests/network_block.py`, and `conftest.py` turns it on when it is imported, before any test module.

- **What it refuses:** connecting or sending to an address that isn't local, and looking up a name that isn't local. The
  lookup matters: it is the first thing `test_both_on_boards_tracker` does, and it already leaves the machine.
- **What is local:** `127.0.0.0/8`, `::1`, `localhost`, an empty host, and Unix sockets.
- **How (here):** a `sys.addaudithook` hook. A test can't undo it with `monkeypatch`, and it sees every caller in the
  process. It raises an `OSError`, so the engine takes its normal path for an unreachable host.
- **The test fails (q4):** each attempt is recorded, and the test fails in teardown, naming each host, even when the
  engine handled the error. There is no marker to opt out.
- **Attempts outside a test (here)**, such as from a thread that outlives its test, are refused too. The next test that
  finishes in that process reports them. After the last test they are only refused.
- **git:** `conftest.py` sets `GIT_ALLOW_PROTOCOL=file:http`, so git can't use HTTPS or SSH.

**Not covered (q5)**, and stated in the module's docstring:

- Child processes other than git: an `agentflow` command, `uv`, `node`.
- git over plain `http` to a real host, and a git call whose environment the engine sets itself. `doctor_azure.py` sets
  `GIT_ALLOW_PROTOCOL=https:http`.
- A proxy on loopback, if the developer's environment names one.

### 4. Tests that reach a real host

- `test_both_on_boards_tracker` uses `FakeAdo`, the stand-in its neighbour uses. It asserts that the Boards calls reached
  the fake server, so it can't pass by not calling at all.
- A trial of this block on 2026-12-29 ran four files (`test_switches.py`, `test_host_seams.py`, `test_gitlab_http.py`,
  `test_layers.py`): 344 passed, and that test was the only one caught. The proposal's trial of 37 files found the same.
- The full suite runs in CI only. Any other test the block catches there gets a local stand-in in this change. It is never
  skipped, and no host is let through.

### 5. The graph index version

`backlog_file.py` and `lessons.py` are hashed in `graph_index_version.py` and will import `untrusted.py`. It joins
`HASHED` **(here)**, because it decides how the indexed backlog and lessons are read. Each index is rebuilt once after the
update, which the edits to those two files cause anyway.

### 6. Documents

| File | Change |
|---|---|
| `ARCHITECTURES.md` | §5: a row for `untrusted.py`. §14: the network block, and `parse_scan.py` among the scans |
| `CLAUDE.md` | seam rules: YAML and dates are parsed only through `untrusted.py`. Tests: no test reaches a real host |
| `changelog.d/issue-312.md` | `### Fixed`: the traceback. `### Changed`: the length limit on dates |
| `.github/workflows/ci.yml` | the new tests in the `windows` job |

`docs/feature-map.md` doesn't change: no command, tab or operator feature is added.

## Settings page

No config key is added, renamed or removed. The limits are constants, not settings.

## Size limits

`config_edit.py`, `dashboard.py`, `hitl.py` and `retro.py` are over 1,000 lines, so each ends no longer than it started.
`config.py` is over too and needs no edit. `detect.py` has 997 lines and may not reach 1,001. `test_invariants.py` has
927, which is why the rule's code is in a helper.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_untrusted.py agentflow/tests/test_network_block.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
python3 .github/scripts/policy_checks.py --base origin/main --worktree
bin/agentflow validate   # 0 warnings
```

## Project structure

```
agentflow/untrusted.py                 new: the parsers and their limits
agentflow/layers.py                    keeps its public names, loses the parser
agentflow/tests/parse_scan.py          new: the rule's code
agentflow/tests/network_block.py       new: the block
agentflow/tests/test_untrusted.py      new
agentflow/tests/test_network_block.py  new
```

## Code style

A caller keeps its own answer to a bad value and loses its own list of exceptions:

```python
def parse_iso(text: Any) -> datetime | None:
    """An event timestamp as an aware datetime (naive ones are taken as UTC); None when it is not one."""
    try:
        parsed = untrusted.iso_datetime(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
```

## Testing strategy

**`test_untrusted.py`**

- **Malformed:** each row of "Current behaviour", an unknown tag, an undefined alias, several documents, a NUL and a lone
  surrogate raise only the two documented exceptions, from each of the three YAML functions where it applies. An
  `Unreadable` has the original's text, and a `Refused` stays one. Each text of C2 is checked word for word.
- **Oversized:** exactly at the byte limit loads and one byte over is refused, with multi-byte text. The same for dates.
- **Expansion:** an alias bomb, a merge-key chain, a merge and an anchor that refer to themselves, and 65 levels. The
  bombs count work, as `test_layers_bombs.py` does, and read no clock.
- **Out of range:** month 13, 30 February, year 0, hour 25, and a zone offset of 24 hours.
- **Still loads (q1):** for each caller with a limit off, a file past that limit gives the result it gives today.
  Ordinary anchors, aliases and merge keys load through every caller.
- **Each date caller:** a 65-character value gives the same answer as an invalid date.

**`test_invariants.py`:** the engine passes the rule. The rule fires on each refused form, on a second call in an
exception file and on a limit turned off elsewhere, and it ignores the allowed names.

**`test_network_block.py`:** runs pytest in a child process on small test files. A connection, a lookup and a datagram to
a non-local host each fail their test and name the host, also when the test swallows the error. Loopback, `localhost` and
a Unix socket (skipped on Windows) pass. git refuses an `https` remote. The files use reserved names and addresses
(`host.invalid`, `192.0.2.1`), so a broken block still reaches nobody.

**Windows job:** the two new files, and the new `test_invariants.py` tests by id.

## Security

- `layers.py` and `detect.py` are on the pack's security paths, so planning and review use `security-and-hardening` and
  the `security-auditor` agent.
- No limit is loosened or removed.
- **Known gap (q1):** four kinds of file have a byte limit but no merge-key limit: `backlog.yml`, GitHub workflows, Azure
  pipelines, and another repository's config read for the digest. PyYAML's cost grows with the square of a merge-key
  chain: 0.56 s at 70 KB and 2.1 s at 144 KB, so a hostile file near 1 MB would take minutes (extrapolated, not
  measured). This is so today. Closing it would refuse some files that load now.

## Boundaries

- **Always:** pass each caller's present byte limit; give each limit turned off a test; keep the engine on the stdlib and
  `pyyaml`.
- **Ask first:** a limit that refuses a file that loads today; a third exception to the rule; letting a test reach a host.
- **Never:** skip or delete a test because the block caught it; grow a file over 1,000 lines; change the golden `explain`
  files or the suppression baseline.

## Success criteria

1. No module in `agentflow/` except `untrusted.py` parses YAML or calls `fromisoformat`, apart from the two exceptions,
   and `test_invariants.py` fails if one is added.
2. Every text in the "Current behaviour" table gives a config error that names the file, and no traceback.
3. Every file that loads today still loads: the fixture packs validate with 0 warnings, the golden files don't change, and
   the "still loads" tests pass.
4. A test that reaches for a non-local host fails and names the host, even when the engine handles the error.
5. `test_both_on_boards_tracker` passes against the local server.
6. CI's `test` job passes with the block on, and its `windows` job passes with the new tests.
7. No file over 1,000 lines grows, and `detect.py` doesn't cross the limit.

## For a person to do

- **Security paths.** The limits move out of `layers.py`, which `overlays.security.when_paths` lists, into a file it
  doesn't list. A later change to `untrusted.py` alone would then get no security review. Add `agentflow/untrusted.py` to
  that list in `.agentflow/config.yaml`, and to the matching sentence in `CLAUDE.md`, in an interactive session: a run
  can't edit `.agentflow/**`.
- **The merge-key gap.** Open an issue for it if it should be closed.

## Out of Scope (Deferred)

- Merge-key and alias limits for the files that have none today **(q1)**: they would relax the approved constraint.
- Blocking the network in child processes **(q5)**: it changes the environment many tests check, and `uv` may need to
  download packages.
- JSON and TOML parsing, and `strptime`: its callers give a fixed format.
- `.github/scripts/release.py`, which reads a date the maintainer types. The rule covers the engine only.
- The failure-modes list (issue #310) and turning it into a check (D18).

## Open Questions

None.

**Resolved (2026-12-29, API review)**

- The contracts were checked against every caller's code and against PyYAML 6.0.5 on Python 3.12. No decision changed and
  no question is left. Made exact in place: the order of the checks, the texts of `Refused` and of the date errors, what
  `Unreadable` replaces, that `yaml_events` checks nothing before its first event, that `compose_yaml` has no expansion
  limit, the names `layers.py` shares with `untrusted.py`, the test helpers' interfaces, and the routes. One more error
  that escapes today was found: `OverflowError` for `"\UFFFFFFFF"`.
