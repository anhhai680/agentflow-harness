"""Read the plain jobs of a GitLab repository's `.gitlab-ci.yml` into `detect`'s gates.

The file is untrusted. It is read as text through `detect`'s reader of the base branch, parsed by a `yaml.SafeLoader`
subclass and never run: nothing it includes is opened, and every walk over it has a limit. `detect` imports this
module only for a GitLab repository.
"""

from __future__ import annotations

from typing import Any

import yaml

from agentflow import detect, layers

FILE = ".gitlab-ci.yml"
_KEYWORDS = frozenset({"default", "include", "stages", "variables", "workflow", "spec", "image", "services", "cache",
                       "before_script", "after_script", "types"})  # top-level keys that are no job
_NAMES_SHOWN = 10  # job names a grouped note lists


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
    scripts: list[tuple[str, list[Any]]] = []
    for name, job in jobs:  # every script is counted before the first gate: a file over the limit gives none
        commands, room = _flatten(job.get("script"), room)
        scripts.append((name, commands))
    if "include" in document:
        notes.append(f"{FILE}: jobs from `include:` files aren't read")
    if hidden:
        notes.append(f"{FILE}: hidden jobs aren't read: {_listed(hidden)}")
    for name, commands in scripts:
        if not commands:
            notes.append(f"{FILE}/{name}: skipped, it has no `script:`")
        elif not all(isinstance(command, str) for command in commands):
            notes.append(f"{FILE}/{name}: skipped, its `script:` holds something that isn't text (a `!reference`, a "
                         "number or a map)")
        else:
            _add_job(name, commands, notes, gates)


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


def _add_job(job: str, commands: list[str], notes: list[str], gates: detect._Gates) -> None:
    """The job's gates: one check takes the job's name, several take `<job>_<word>`."""
    found = []
    for number, command in enumerate(commands, 1):
        label = f"{FILE}/{job}/{number}"
        try:
            gate = detect._step_gate(label, {"run": command}, {}, "bash", None)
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
        gates.add(name, run, cwd, step, job=job)


def _listed(names: list[str]) -> str:
    more = len(names) - _NAMES_SHOWN
    return ", ".join(names[:_NAMES_SHOWN]) + (f" and {more} more" if more > 0 else "")
