"""The `gates:` block of `config.yaml`: a gate as the pack wrote it, and how it is read.

`config.py` imports these names, so `from agentflow.config import Gate` still works. It imports this module, so what
this one needs from it (`ConfigError` and the readers) is imported where it is used."""
from __future__ import annotations

import re
import string
from dataclasses import dataclass, field
from typing import Any

GATE_LABEL = re.compile(r"[A-Za-z0-9_.-]{1,40}")  # a gate's `group` or `resource`
BASELINES = ("red", "green")  # what a gate's `baseline` may say about it on the base branch when the pack was set up
GATE_TIERS = ("full", "affected")  # a step's `gate_tier`: the gates' whole commands, or their `affected` ones
AFFECTED_KEYS = ("run", "paths")


_WORD_END = frozenset(" \t\n;&|")  # what may follow `{paths}`: the end of a shell word
_WORD_CHARS = frozenset(string.ascii_letters + string.digits + "_-./=:+,@%")  # a `#` after one never starts a comment


def unquoted_paths_word(run: str) -> bool:
    """True when every `{paths}` in the `affected.run` template `run` is its own unquoted shell word, so each
    shell-quoted file name stays one inert argument: never inside `'...'`, `"..."`, `$(...)` or `${...}`, never after
    an unquoted here-document `<<`, and with only the start, whitespace before it and the end, whitespace, `;`, `&`
    or `|` after it. `{{` and `}}` are literal braces.

    A small, conservative scan of POSIX shell quoting: a template it cannot read as safe is refused. It fails
    closed on everything it cannot track rather than mimic the shell's grammar: an escaped `{` (the renderer still
    replaces `{paths}` after a backslash), a line continuation anywhere but after a blank (the shell deletes it before
    it reads tokens), a lone `${` (the renderer leaves it as it is), any backtick (the
    shell ignores quotes when it looks for the closing one), `$'...'`, `$[` and `((` (arithmetic reads its words as
    if double-quoted), `$(` or `${` opened inside `"..."`, an unquoted `#` anywhere but right after a word character
    (a comment, after a blank, an operator or a line continuation, hides quotes from the scan), a `#` or an unquoted
    `(` inside `$(...)` or `${...}` (a comment, a subshell or a case pattern would desync the quote state), and a
    scan that ends inside a quote or a substitution."""
    single = double = heredoc = False
    depth = 0  # open `$(` and `${`
    prev = ""  # the last character read outside a quote, "" at the start
    i, n = 0, len(run)
    while i < n:
        if single:
            if run[i] == "'":
                single = False
            elif run.startswith("{paths}", i):
                return False
            i += 1
            continue
        if run.startswith("{{", i):
            if prev == "$":
                if double:
                    return False
                depth += 1  # `${{` renders `${`
            prev, i = "{", i + 2
            continue
        if run.startswith("}}", i):
            if depth:
                depth -= 1
            prev, i = "}", i + 2
            continue
        if run.startswith("{paths}", i):
            after = run[i + 7:i + 8]
            if (double or depth or heredoc or prev not in ("", " ", "\t", "\n")
                    or (after and after not in _WORD_END)):
                return False
            prev, i = "}", i + 7
            continue
        c = run[i]
        if c == "`" or (c == "{" and prev == "$"):
            return False  # a backtick ends whatever quotes say; the renderer leaves a lone `${`, which is not tracked
        if c == "\\":
            if run.startswith("\n", i + 1):
                if prev not in ("", " ", "\t", "\n"):
                    return False  # the shell deletes a line continuation, so it could glue `$(`, `$'`, `${` or `<<`
                i += 2  # removed text: what follows starts a word, as after the blank before it
                continue
            if run.startswith("{", i + 1):
                return False  # the renderer still replaces a `{paths}` after a backslash: never read as escaped
            prev, i = "\\", i + 2  # the escaped character is literal
            continue
        if c == "'" and not double:
            single = True
        elif c == '"':
            double = not double
        elif c == "$" and run.startswith(("$'", "$["), i):
            return False  # ANSI-C quoting escapes `'` differently; `$[` arithmetic reads `'` as a literal
        elif c == "$" and run.startswith("$(", i):
            if double:
                return False
            depth, i, prev = depth + 1, i + 2, "("
            continue
        elif c == "(" and not double and (depth or run.startswith("((", i)):
            return False  # a subshell or a case pattern closes `$(` early; `((` is arithmetic in bash
        elif c == "#" and not double and (depth or prev not in _WORD_CHARS):
            return False  # a comment (after a blank, an operator or a line continuation) hides quotes from this scan
        elif c == ")" and depth:
            depth -= 1
        elif c == "<" and not double and run.startswith("<<", i) and not run.startswith("<<<", i):
            heredoc = True
        elif c == "<" and run.startswith("<<<", i):
            prev, i = "<", i + 3
            continue
        prev = c
        i += 1
    return not (single or double or depth)


@dataclass(frozen=True)
class Affected:
    """A gate's `affected` command: `run` takes the changed files its `paths` globs match, as `{paths}`."""

    run: str
    paths: list[str]


@dataclass
class Gate:
    name: str
    run: str
    cwd: str | None = None
    when_exists: str | None = None
    baseline: str | None = None  # `red`: it failed on the base branch when the pack was set up (a human fixes or deletes it)
    agent_check: bool = False  # the build prompt lists it as a check the implementer runs itself (`{self_checks}`)
    group: str | None = None  # gates of different groups run at the same time; one group runs in order (`gates.run_gates`)
    resource: str | None = None  # gates that share a resource never run at the same time, in a run or across runs
    inputs: list[str] = field(default_factory=list)  # globs of the files the gate reads: its pass holds while none of them changes
    affected: Affected | None = None  # the command a `gate_tier: affected` step runs instead, on the files it changed
    ok_exit: tuple[int, ...] = (0,)  # a probe gate: the exit codes of a clean scan that found nothing
    found_exit: tuple[int, ...] = (1,)  # a probe gate: the exit codes of a clean scan that found something
    timeout_min: float | None = None  # this gate's timeout in minutes; None = `defaults.gate_timeout_min`
    report: str | None = None  # a JUnit XML file the gate writes (relative to its cwd): fix rounds start from its failed tests
    needs: tuple[str, ...] = ()  # the gates whose output this one reads: they run before it (`gate_select.order`)


def _gate_inputs(value: Any, path: str) -> list[str]:
    """A gate's `inputs` as written (`validate` says what is wrong with it); absent or null is none."""
    from agentflow.config import ConfigError, _join

    if value is None:
        return []
    if not isinstance(value, list):
        raise ConfigError(_join(path, "inputs"), "expected a list of globs")
    return list(value)


def _gate_affected(value: Any, path: str, inputs: list[str]) -> Affected | None:
    """A gate's `affected: {run, paths}`; `paths` defaults to the gate's `inputs`, else `["**"]` (`validate` checks
    the template and the globs)."""
    from agentflow.config import ConfigError, _join, _require

    if value is None:
        return None
    here = _join(path, "affected")
    if not isinstance(value, dict):
        raise ConfigError(here, "expected a mapping with `run` and `paths`")
    for key in value:
        if key not in AFFECTED_KEYS:
            raise ConfigError(_join(here, str(key)), "unknown key: affected has `run` and `paths`")
    paths = value.get("paths")
    if paths is not None and not isinstance(paths, list):
        raise ConfigError(_join(here, "paths"), "expected a list of globs")
    return Affected(run=_require(value, "run", here, str), paths=list(paths) if paths is not None else list(inputs or ["**"]))


def _gate_needs(value: Any, path: str) -> tuple[str, ...]:
    """A gate's `needs`: a list of gate names (`validate` says which names are wrong); absent or null is none."""
    from agentflow.config import ConfigError, _join

    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(_join(path, "needs"), "expected a list of gate names")
    return tuple(value)


def _exit_codes(raw: dict, key: str, path: str, default: tuple[int, ...]) -> tuple[int, ...]:
    """A probe gate's `ok_exit` or `found_exit`: a list of ints. Which ints are allowed is for `validate` to say."""
    from agentflow.config import ConfigError, _join

    value = raw.get(key)
    if value is None:
        return default
    if not isinstance(value, list) or not all(isinstance(v, int) and not isinstance(v, bool) for v in value):
        raise ConfigError(_join(path, key), "expected a list of whole numbers")
    return tuple(value)


def build_gates(data: dict) -> dict[str, Gate]:
    from agentflow.config import ConfigError, _optional, _require

    out: dict[str, Gate] = {}
    for name, raw in data.items():
        path = f"gates.{name}"
        if not isinstance(raw, dict):
            raise ConfigError(path, "expected a mapping")
        inputs = _gate_inputs(raw.get("inputs"), path)
        out[name] = Gate(
            name=name,
            run=_require(raw, "run", path, str),
            cwd=_optional(raw, "cwd", path, str, None),
            when_exists=_optional(raw, "when_exists", path, str, None),
            baseline=raw.get("baseline"),  # kept as written: `validate` refuses anything but red or green
            agent_check=_optional(raw, "agent_check", path, bool, False),
            group=_optional(raw, "group", path, str, None),
            resource=_optional(raw, "resource", path, str, None),
            inputs=inputs,
            affected=_gate_affected(raw.get("affected"), path, inputs),
            ok_exit=_exit_codes(raw, "ok_exit", path, (0,)),
            found_exit=_exit_codes(raw, "found_exit", path, (1,)),
            timeout_min=_optional(raw, "timeout_min", path, (int, float), None),  # `validate` refuses a bool or <= 0
            report=_optional(raw, "report", path, str, None),
            needs=_gate_needs(raw.get("needs"), path),
        )
    return out
