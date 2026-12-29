"""Read the plain jobs of a GitLab repository's `.gitlab-ci.yml` into `detect`'s gates.

The file is untrusted. It is read as text through `detect`'s reader of the base branch, parsed by a `yaml.SafeLoader`
subclass and never run: nothing it includes is opened, and every walk over it has a limit. `detect` imports this
module only for a GitLab repository.
"""

from __future__ import annotations

import functools
import itertools
import re
from collections.abc import Callable
from typing import Any

import yaml

from agentflow import detect, layers

FILE = ".gitlab-ci.yml"
_KEYWORDS = frozenset({"default", "include", "stages", "variables", "workflow", "spec", "image", "services", "cache",
                       "before_script", "after_script", "types"})  # top-level keys that are no job
_NAMES_SHOWN = 10  # job names a grouped note lists
_MAX_PARALLEL = 200  # the most copies GitLab makes of one job
_CI_VALUE = re.compile(r"\$\{?(?:CI|GITLAB)_|\$\[\[")
_VARIABLE = re.compile(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)")
_STATE_WORDS = frozenset("cd pushd popd export source . unset alias set eval".split())
# one shell word: quotes, backticks and parentheses keep their spaces. Each branch starts with its own character and
# nothing gives back what it took (`++`, `*+`), so a match is linear
_WORD = re.compile(r"""(?:[^\s'"`(\\]|'[^']*+'?|"(?:[^"\\]|\\.)*+"?|`[^`]*+`?|\([^()]*+\)?|\\.?)++""", re.DOTALL)
_ASSIGNMENT = re.compile(r"[A-Za-z_]\w*+\+?=")


class _Reference:
    """What `!reference [...]` builds. It isn't followed, and it is no text, list or map."""


class _Loader(yaml.SafeLoader):
    """`SafeLoader` with `!reference`, refusing merge keys that build too much before anything is built."""

    def construct_document(self, node: yaml.Node) -> Any:
        if layers._merged_entries(node) > layers.MAX_EXPANDED_NODES:
            raise yaml.constructor.ConstructorError(None, None, "merge keys build too many entries", node.start_mark)
        return super().construct_document(node)


_Loader.add_constructor("!reference", lambda loader, node: _Reference())


def job_gates(src: detect._Source, notes: list[str], gates: detect._Gates) -> None:
    """Add a gate for each command of each job in `FILE`. A file that can't be read is one note and no gate."""
    text = src.read(FILE)
    if text is None:
        return
    try:
        _read(yaml.load(text, Loader=_Loader), notes, gates)
    except detect._Skip as skip:
        notes.append(f"{FILE}: skipped, {skip}")
    except detect.UNPARSABLE:  # raised before the first gate: the exception's text is the file's, so it isn't shown
        notes.append(f"{FILE}: skipped, it can't be read (broken YAML, several documents, an unknown tag or merge keys "
                     "that build too much)")


def _read(document: Any, notes: list[str], gates: detect._Gates) -> None:
    if not isinstance(document, dict):
        raise detect._Skip("it is empty or not a mapping")
    jobs: list[tuple[str, dict]] = []
    hidden: list[str] = []
    for key, value in document.items():
        name = str(key)
        if name.startswith("."):
            hidden.append(name)
        elif name not in _KEYWORDS and isinstance(value, dict):
            jobs.append((name, value))
    if len(jobs) > detect.MAX_JOBS:
        raise detect._Skip(f"it has more than {detect.MAX_JOBS} jobs")
    room = detect.MAX_STEPS
    scripts: list[tuple[str, dict, list[Any]]] = []
    for name, job in jobs:  # every script is counted before the first gate: a file over the limit gives none
        commands, room = _flatten(job.get("script"), room)
        scripts.append((name, job, commands))
    if "include" in document:
        notes.append(f"{FILE}: jobs from `include:` files aren't read")
    if hidden:
        notes.append(f"{FILE}: hidden jobs aren't read: {_listed(hidden)}")
    shared = _variables(document)  # before the first gate: a refusal here gives none for the whole file
    default = document.get("default")
    default = default if isinstance(default, dict) else {}
    image, services = (key in document or key in default for key in ("image", "services"))
    inherited = default.get("before_script", document.get("before_script"))
    more = functools.cache(_more_than_installs)  # aliases repeat one text under many jobs
    imaged, served, ruled, extended, prepared, copied = ([] for _ in range(6))  # the jobs of each grouped note
    left_out: dict[str, None] = {}  # variable names, in order
    at = len(notes)
    for name, job, commands in scripts:
        try:
            own = _own_variables(job, commands)
        except detect._Skip as skip:
            notes.append(f"{FILE}/{name}: skipped, {skip}")
            continue
        env = {**shared, **own}
        dropped = [key for key, value in env.items() if "$" in value]
        left_out.update(dict.fromkeys(dropped))
        env = {key: value for key, value in env.items() if "$" not in value}
        copies = job.get("parallel")
        for listed, applies in ((imaged, image or "image" in job), (served, services),
                                (ruled, any(key in job for key in ("rules", "only", "except"))),
                                (extended, "extends" in job),
                                (prepared, _does_more(job.get("before_script", inherited), more))):
            if applies:
                listed.append(name)
        if copies:
            copied.append(f"{name} 1/{copies} to {name} {copies}/{copies}")
        _add_job(name, commands, env, set(dropped), bool(copies), notes, gates)
    grouped = (
        ("these jobs run in an `image:`, so its tools must be installed on this machine", imaged),
        ("the file starts `services:`, which a gate does not; check that these jobs work without them", served),
        ("these jobs have `rules:`, `only:` or `except:`; check them before `gates_confirmed: true`", ruled),
        ("what these jobs inherit with `extends:` is not read", extended),
        ("what `before_script:` does besides installing is not part of the gates", prepared),
        ("GitLab reports each copy of a numbered `parallel:` job by its own name; add the names to `verify.ci_checks` "
         "after you see them on a merge request", copied),
        ("these variables hold a `$` and are left out of the gates", list(left_out)),
    )
    # ahead of the skip notes, so `MAX_NOTES` never cuts what a person has to check
    notes[at:at] = [f"{FILE}: {text}: {_listed(names)}" for text, names in grouped if names]


def _own_variables(job: dict, commands: list[Any]) -> dict[str, str]:
    """The job's `variables:`, or `_Skip` when the job can't run as gates."""
    if "services" in job:
        raise detect._Skip("it starts `services:`, which a gate does not")
    if "when" in job and job["when"] not in ("on_success", "always"):
        raise detect._Skip("its `when:` is not `on_success` or `always`")
    if job.get("allow_failure", False) is not False:
        raise detect._Skip("it has `allow_failure:`, so it may fail in CI, and a gate may not")
    if "environment" in job:
        raise detect._Skip("it has `environment:`, so it deploys")
    if "extends" in job and not commands:
        raise detect._Skip("it has no `script:` of its own, and what it gets with `extends:` isn't read")
    if "trigger" in job:
        raise detect._Skip("it has `trigger:`, so it starts another pipeline")
    if not commands:
        raise detect._Skip("it has no `script:`")
    copies = job.get("parallel")
    if copies is not None and not (type(copies) is int and 1 <= copies <= _MAX_PARALLEL):
        raise detect._Skip(f"its `parallel:` is not a number from 1 to {_MAX_PARALLEL}: a gate runs its commands once")
    if not all(isinstance(command, str) for command in commands):
        raise detect._Skip("its `script:` holds something that isn't text (a `!reference`, a number or a map)")
    own = _variables(job)
    if any(_changes_shell(command) for command in commands[:-1]):
        raise detect._Skip("a command changes the shell (`cd`, `export`, a variable or the like) for the commands "
                           "after it, and each gate starts its own: add its gates by hand")
    return own


def _variables(owner: dict) -> dict[str, str]:
    """The `variables:` of the file or of a job as an environment. A `{value: ..., description: ...}` entry counts as
    its value."""
    found = owner.get("variables")
    if isinstance(found, dict):
        found = {name: value.get("value") if isinstance(value, dict) else value for name, value in found.items()}
    try:
        return detect._env_of({"env": {} if found is None else found}, "variables")
    except ValueError:  # `_env_of` writes numbers out as text, and Python refuses a very long one
        raise detect._Skip("`variables` holds a number too long to write out") from None


def _changes_shell(command: str) -> bool:
    """Whether a command leaves the shell different for the next one: a folder, a variable, an option."""
    for line in command.splitlines():
        for segment in detect._segments(line):
            for part in segment.split("||"):
                words = _WORD.findall(detect._OPENERS.sub("", part.strip()))
                words = list(itertools.takewhile(lambda word: not word.startswith("#"), words))
                if words and (words[0] in _STATE_WORDS or all(map(_ASSIGNMENT.match, words))):
                    return True
    return False


def _more_than_installs(text: str) -> bool:
    return any(detect._without_installs(line) != "" for line in text.splitlines() if line.strip())


def _does_more(script: Any, more: Callable[[str], bool]) -> bool:
    """Whether a `before_script:` does more than install. The walk stops at the first item that does, and at
    `MAX_STEPS` nodes, which also counts as more: it never refuses the file."""
    if script is None:
        return False
    stack, room = [script], detect.MAX_STEPS
    while stack:
        item = stack.pop()
        if isinstance(item, list):
            room -= len(item)
            if room < 0:
                return True
            stack.extend(reversed(item))
        elif not isinstance(item, str) or more(item):
            return True
    return False


def _flatten(script: Any, room: int) -> tuple[list[Any], int]:
    """The values of a `script:` with its nested lists opened in order, and what is left of `room`. Every value and
    nested list costs one, so a list that aliases repeat, or that holds itself, ends in `_Skip`."""
    if script is None:
        return [], room
    top = script if isinstance(script, list) else [script]
    found: list[Any] = []
    stack: list[Any] = []
    room = _open(top, stack, room)
    while stack:
        item = stack.pop()
        if isinstance(item, list):
            room = _open(item, stack, room)
        else:
            found.append(item)
    return found, room


def _open(items: list, stack: list, room: int) -> int:
    if len(items) > room:  # checked first, so the stack never grows past the limit
        raise detect._Skip(f"it has more than {detect.MAX_STEPS} commands")
    stack.extend(reversed(items))
    return room - len(items)


def _add_job(job: str, commands: list[str], env: dict[str, str], dropped: set[str], numbered: bool, notes: list[str],
             gates: detect._Gates) -> None:
    """The job's gates: one check takes the job's name, several take `<job>_<word>`. The gates of a job with a numbered
    `parallel:` carry no job, as CI reports no check by its name."""
    found = []
    for number, command in enumerate(commands, 1):
        label = f"{FILE}/{job}/{number}"
        try:
            if _CI_VALUE.search(command):
                raise detect._Skip("it uses a value only GitLab CI has (`$CI_…`, `$GITLAB_…` or `$[[ … ]]`)")
            if dropped.intersection(_VARIABLE.findall(command)):
                raise detect._Skip("it uses a variable that is left out, as its value holds a `$`")
            gate = detect._step_gate(label, {"run": command}, env, "bash", None)
        except detect._Skip as skip:
            notes.append(f"{label}: skipped, {skip}")
            continue
        if gate:
            found.append(gate)
    checks = {run for name, run, _, _ in found if name and name != detect.AUDIT}
    slug = detect._slug(job)
    for name, run, cwd, step in found:
        if slug and name and name != detect.AUDIT:  # a named gate is a check, so its command holds a gate word
            name = slug if len(checks) == 1 else f"{slug}_{detect._GATE_WORDS.search(step[1])[0].lower()}"
        gates.add(name, run, cwd, step, job=None if numbered else job)


def _listed(names: list[str]) -> str:
    more = len(names) - _NAMES_SHOWN
    return ", ".join(names[:_NAMES_SHOWN]) + (f" and {more} more" if more > 0 else "")
