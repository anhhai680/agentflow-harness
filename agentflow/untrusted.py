"""Parse YAML and dates that nobody vouches for, with their limits.

The YAML functions raise only these, whatever the text holds:

- `Refused`: the text is over a limit. It never quotes the text, so it is the only one that is safe to show.
- `yaml.YAMLError`: the text is not YAML PyYAML can read. `Unreadable` is the one for an error PyYAML raised that is
  not a `YAMLError`, such as the `ValueError` of `2001-99-99`. Either can quote the text.

The date functions raise only `ValueError`. An error that isn't about the text, such as `MemoryError`, passes through
every function.

A leaf: it imports the stdlib and `yaml`, and no other engine module.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterator, Mapping
from datetime import date, datetime
from typing import Any

import yaml

MAX_DEPTH = 64  # a value nested deeper than this is refused: no config needs it, and every pass recurses
MAX_EXPANDED_NODES = 100_000  # aliases or merge keys that expand past this many values are refused
MAX_TIME_CHARS = 64  # no ISO date or time is longer
_MERGE_TAG = "tag:yaml.org,2002:merge"


class Refused(ValueError):
    """A text over a limit; its own text completes a sentence that starts with the file's name."""


class Unreadable(yaml.YAMLError):
    """What PyYAML raised that is not a `YAMLError`, with the same text; the original is its `__cause__`."""


@contextlib.contextmanager
def _reading() -> Iterator[None]:
    """Turn whatever PyYAML raises about a text into `Refused` or `yaml.YAMLError`."""
    try:
        yield
    except (Refused, yaml.YAMLError):  # first: `Refused` is a `ValueError`, and must not become `Unreadable`
        raise
    except RecursionError as exc:
        raise Refused("is nested too deeply to read") from exc
    except (ValueError, LookupError, TypeError, AttributeError, OverflowError) as exc:
        raise Unreadable(str(exc)) from exc


def _check_size(text: str, max_bytes: int) -> None:
    if len(text.encode("utf-8", "surrogatepass")) > max_bytes:  # a lone surrogate counts too; PyYAML refuses it later
        raise Refused(f"is larger than {max_bytes} bytes")


def _measure(node: Any, depth: int, memo: dict[int, tuple[int, int]], open_: set[int]) -> tuple[int, int]:
    """`(size, height)` of `node` with every alias copied out: its value count (a mapping's keys are not counted) and
    how many container levels lie below it. A shared node is walked once and its result reused at every use, and its
    height is checked again at the depth of each use, so nine anchored lists of nine references each cost 81 steps,
    and a chain of shallow anchors is measured at the depth it really reaches. The recursion never goes deeper than
    `MAX_DEPTH + 1` containers."""
    if not isinstance(node, (dict, list)):
        return 1, 0
    key = id(node)
    if key in open_:
        raise Refused("holds a YAML anchor that refers to itself")
    if key not in memo:
        if depth > MAX_DEPTH:
            raise Refused(f"is nested more than {MAX_DEPTH} levels deep")
        open_.add(key)
        size, height = 1, 0
        for child in node.values() if isinstance(node, dict) else node:
            child_size, child_height = _measure(child, depth + 1, memo, open_)
            size += child_size
            height = max(height, child_height + 1)
        open_.discard(key)
        memo[key] = (size, height)
    size, height = memo[key]
    if depth + height > MAX_DEPTH:
        raise Refused(f"is nested more than {MAX_DEPTH} levels deep")
    return size, height


def expanded_size(node: Any) -> int:
    """How many values `node` holds once every YAML alias is copied out: 1 for a scalar, 1 plus its children's sizes
    for a mapping (its values; keys are not counted) or a list. Raises `ValueError` for a value that contains itself
    or nests past `MAX_DEPTH` (`expansion_problem` says which)."""
    return _measure(node, 0, {}, set())[0]


def expansion_problem(node: Any) -> str | None:
    """Why a parsed value is refused, as the end of a sentence that starts with the file's name, or None: it holds a
    value that contains itself (an anchor used inside its own node), nests past `MAX_DEPTH` (counted through every
    alias), or expands past `MAX_EXPANDED_NODES` values. Every later pass copies aliases out and recurses, so this is
    checked right after a text is parsed."""
    try:
        size, _ = _measure(node, 0, {}, set())
    except Refused as refused:
        return str(refused)
    if size > MAX_EXPANDED_NODES:
        return f"expands to more than {MAX_EXPANDED_NODES} values (nested aliases)"
    return None


def _merged_entries(root: yaml.Node) -> int:
    """An upper bound on the mapping entries PyYAML's constructor builds for the composed document `root`: each
    mapping's own entries plus, for each `<<` merge key, the entries of every mapping it merges (after their own
    merges, counted again for each use), summed over every mapping node once. One pass over the node graph, with no
    recursion; the count stops just past `MAX_EXPANDED_NODES`. A merge that reaches its own mapping is refused."""
    cap = MAX_EXPANDED_NODES + 1
    mappings: list[yaml.MappingNode] = []
    seen: set[int] = set()
    stack: list[yaml.Node] = [root]
    while stack:
        node = stack.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        if isinstance(node, yaml.MappingNode):
            mappings.append(node)
            for key, value in node.value:
                stack.extend((key, value))
        elif isinstance(node, yaml.SequenceNode):
            stack.extend(node.value)

    def sources(node: yaml.MappingNode) -> list[yaml.MappingNode]:
        found = []
        for key, value in node.value:
            if key.tag == _MERGE_TAG:
                merged = value.value if isinstance(value, yaml.SequenceNode) else [value]
                found.extend(source for source in merged if isinstance(source, yaml.MappingNode))
        return found

    sizes: dict[int, int] = {}
    total = 0
    for start in mappings:
        work: list[tuple[yaml.MappingNode, bool]] = [(start, False)]
        open_: set[int] = set()
        while work:
            node, finished = work.pop()
            key = id(node)
            if key in sizes:
                continue
            if finished:
                own = sum(1 for k, _ in node.value if k.tag != _MERGE_TAG)
                sizes[key] = min(cap, own + sum(sizes[id(source)] for source in sources(node)))
                open_.discard(key)
                continue
            if key in open_:  # popped again before it finished: a merge it holds leads back to it
                raise Refused("holds a YAML merge key (<<) that merges itself")
            open_.add(key)
            work.append((node, True))
            work.extend((source, False) for source in sources(node) if id(source) not in sizes)
        total = min(cap, total + sizes[id(start)])
    return total


def _placeholder(build: Callable[[], object]) -> Callable[[yaml.SafeLoader, yaml.Node], object]:
    return lambda loader, node: build()


def parse_yaml(text: str, max_bytes: int, *, merge_limit: bool = True, value_limits: bool = True,
               tags: Mapping[str, Callable[[], object]] | None = None) -> Any:
    """`text` parsed as one YAML document; None when it holds none.

    The checks run in this order: more than `max_bytes` of UTF-8; composing; `merge_limit`, which refuses merge keys
    (`<<`) before anything is built when they would build more than `MAX_EXPANDED_NODES` entries (a chain of them costs
    the square of its length to build) or merge themselves; building; `value_limits`, which refuses a value with an
    `expansion_problem`. `tags` maps a local tag, as the file writes it, to what builds its placeholder, for this call
    only: the tag's content isn't built, but the merge limit counts it."""
    _check_size(text, max_bytes)
    with _reading():
        loader = yaml.SafeLoader(text)
        try:
            if tags:  # on the instance, so nothing is registered on a class
                loader.yaml_constructors = {**loader.yaml_constructors,
                                            **{tag: _placeholder(build) for tag, build in tags.items()}}
            node = loader.get_single_node()
            if node is None:
                return None
            if merge_limit and _merged_entries(node) > MAX_EXPANDED_NODES:
                raise Refused(f"expands to more than {MAX_EXPANDED_NODES} values (merge keys)")
            data = loader.construct_document(node)
        finally:
            loader.dispose()
    problem = expansion_problem(data) if value_limits else None
    if problem:
        raise Refused(problem)
    return data


def compose_yaml(text: str, max_bytes: int) -> yaml.Node | None:
    """The node graph of the one YAML document in `text`, or None when it holds none. No value is built, so there is no
    expansion limit: a walk over the graph needs its own."""
    _check_size(text, max_bytes)
    with _reading():
        return yaml.compose(text, Loader=yaml.SafeLoader)


def yaml_events(text: str, max_bytes: int) -> Iterator[yaml.Event]:
    """The parser events of every document in `text`; the caller judges them. A generator: nothing is checked, the byte
    limit included, until the first event is asked for."""
    _check_size(text, max_bytes)
    with _reading():
        events = yaml.parse(text, Loader=yaml.SafeLoader)
    while True:
        with _reading():  # not around the `yield`: the caller's own errors are not about the text
            event = next(events, None)
        if event is None:
            return
        yield event


def _date_text(text: object, max_chars: int) -> str:
    if not isinstance(text, str):
        raise ValueError("a date must be text")
    if len(text) > max_chars:
        raise ValueError(f"a date is at most {max_chars} characters")
    return text


def iso_date(text: object, max_chars: int = MAX_TIME_CHARS) -> date:
    """`date.fromisoformat` for a value of at most `max_chars` characters."""
    return date.fromisoformat(_date_text(text, max_chars))


def iso_datetime(text: object, max_chars: int = MAX_TIME_CHARS) -> datetime:
    """`datetime.fromisoformat` for a value of at most `max_chars` characters; a time without a zone stays one."""
    return datetime.fromisoformat(_date_text(text, max_chars))
