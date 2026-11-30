"""A one-pass reader for the block style of YAML, for the few keys of a document a caller wants.

`scan(text, wanted, max_items)` walks the lines once with a stack of open blocks and keeps no tree. It asks
`wanted(path)` of each mapping key and each sequence entry it meets (a path element is a key, or an entry's int
index), reports an `Item` for each one wanted and reads below it, and skips every line indented deeper than one not
wanted without looking at it. An unwanted key with no inline value also skips the `- ` entries at its own column (a
sequence may sit at its key's column, as PyYAML and go-yaml write it), up to the first line at or left of that column
that is not one. So a part of the document no one asked for costs one indent count a line.

What it knows: block mappings and sequences (an entry's `- key: value` opens a mapping at the column of `key`, and a
sequence may sit at its key's own column), plain, single-quoted and double-quoted scalars (a quoted key reads as its
plain form; a key's scalar may also start on the next, deeper line), comments (a `#` at the start of a line or after
white space, outside quotes), and a leading `---`. A scalar's value is always the text of its first line: a plain
scalar with continuation lines, or a quoted scalar closed on a later line, is reported with `folded=True`, so a
caller that needs a whole value (an identifier) can refuse it. Only the first document is read: a later `---` or
`...` at column 0 ends the walk, as does a `---` that carries a node.

What it refuses, on a path it reads: an anchor, an alias, a tag, a flow collection and a complex key. Each is counted
in a note (`yaml_anchor: <n>`, `yaml_alias: <n>`, `yaml_tag: <n>`, `yaml_flow: <n>`, `yaml_complex_key: <n>`; the
first construct a value starts with names its note), the key's own `Item` is still reported with the value `None`,
and the value or block it starts is skipped. A block scalar (`|`, `>`, with any indicators) is counted too
(`yaml_block: <n>`), but its `Item` keeps its first non-empty content line as its value, with `folded=True`, and its
lines are never read as keys: the caller decides by key whether a first line will do (a `summary`) or not. No alias
is ever followed, so no input makes the walk longer than its lines. Past `max_items` reported items the walk stops
with the note `yaml_cut: 1`. A path longer than `MAX_DEPTH` is never asked about and is skipped as an unwanted one,
which bounds the work a line of nested `- - -` can make.

A tab in an indent, a line at a column no open block has (or that its block cannot hold, such as a key in a
sequence), an unterminated quoted scalar or text after a closed one, all on a path it reads, make the scan
`malformed` (a deeper line under a key with no inline value is a block when it is a key or an entry, and that key's
scalar otherwise): then it carries no items and no notes, and the caller names the file malformed.

Lines are split on `\\n` only (a `\\r` before it is dropped), as `graph_model.check_facts` counts them, and a leading
BOM is dropped. The parser worker imports this module, so it uses the standard library only and never `yaml`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

Path = tuple[str | int, ...]
MAX_DEPTH = 64
_NOTE_ORDER = ("yaml_anchor", "yaml_alias", "yaml_tag", "yaml_flow", "yaml_complex_key", "yaml_block", "yaml_cut")
_REFUSED = {"&": "yaml_anchor", "*": "yaml_alias", "!": "yaml_tag", "{": "yaml_flow", "[": "yaml_flow"}
_ESCAPES = {'"': '"', "\\": "\\", "/": "/", "n": "\n", "t": "\t", "r": "\r", "0": "\0", " ": " ", "\t": "\t"}


@dataclass(frozen=True)
class Item:
    path: Path
    value: str | None  # a scalar, or None for a key or entry that opens a block (or whose value was refused)
    line: int
    folded: bool = False  # the value came from a block scalar or a scalar over several lines: it is the first line only


@dataclass(frozen=True)
class Scan:
    items: tuple[Item, ...]
    notes: tuple[str, ...]
    malformed: bool


class _Malformed(Exception):
    """The document leaves the subset on a path being read."""


class _Stop(Exception):
    """The walk is over: the cap is reached or the first document has ended."""


class _Block:
    """One open mapping or sequence: the column of its entries, its path, and a sequence's next index."""

    __slots__ = ("indent", "path", "seq", "next")

    def __init__(self, indent: int, path: Path, seq: bool) -> None:
        self.indent, self.path, self.seq, self.next = indent, path, seq, 0


def scan(text: str, wanted: Callable[[Path], bool], max_items: int) -> Scan:
    """Read the wanted items of the first document of `text` in one pass."""
    walk = _Walk(wanted, max_items)
    try:
        walk.run(text)
    except _Malformed:
        return Scan((), (), True)
    except _Stop:
        pass
    counts = walk.counts
    return Scan(tuple(walk.items), tuple(f"{n}: {counts[n]}" for n in _NOTE_ORDER if n in counts), False)


def _is_entry(s: str) -> bool:
    """Say whether a line's content is a block sequence entry."""
    return s == "-" or s[:2] in ("- ", "-\t")


def _quote_end(s: str, start: int, quote: str) -> int:
    """Return the index just past the closing quote of a scalar whose text starts at `start`, or -1."""
    i, n = start, len(s)
    while i < n:
        c = s[i]
        if quote == '"' and c == "\\":
            i += 2
        elif c == quote:
            if quote == "'" and s[i + 1 : i + 2] == "'":
                i += 2
            else:
                return i + 1
        else:
            i += 1
    return -1


def _unquote(body: str, quote: str) -> str:
    """Decode a quoted scalar's text: `''` in single quotes, a small set of backslash escapes in double ones."""
    if quote == "'":
        return body.replace("''", "'")
    out, i, n = [], 0, len(body)
    while i < n:
        c = body[i]
        if c == "\\" and i + 1 < n:
            nxt = body[i + 1]
            out.append(_ESCAPES.get(nxt, "\\" + nxt))  # an escape outside the set is kept as written
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _plain_key(s: str) -> tuple[str, str] | None:
    """Split `key: rest` written with a plain key, or return None when the line holds no key."""
    n = len(s)
    for i, c in enumerate(s):
        if c == ":" and (i + 1 == n or s[i + 1] in " \t"):
            key = s[:i].rstrip(" \t")
            return (key, s[i + 1 :]) if key else None
        if c == "#" and i and s[i - 1] in " \t":
            return None
    return None


def _quoted_key(s: str) -> tuple[str, str] | None:
    """Split `"key": rest` written with a quoted key, or return None when the quoted scalar is not a key."""
    end = _quote_end(s, 1, s[0])
    if end < 0:
        return None
    after = s[end:].lstrip(" \t")
    if after[:1] == ":" and after[1:2] in ("", " ", "\t"):
        return _unquote(s[1 : end - 1], s[0]), after[1:]
    return None


def _entry_key(s: str) -> tuple[str, str] | None:
    """Split the `key: rest` of a compact `- key: rest` entry, or return None when the entry holds a value."""
    head = s[:1]
    if head in ("'", '"'):
        return _quoted_key(s)
    if head in ("", "#", "?", "|", ">") or head in _REFUSED:
        return None
    return _plain_key(s)


def _holds_scalar(s: str) -> bool:
    """Say whether a line under a key with no inline value is that key's scalar rather than a block's first line."""
    head = s[0]
    if _is_entry(s) or head in _REFUSED or (head == "?" and s[1:2] in ("", " ", "\t")):
        return False
    return _entry_key(s) is None


def _plain_value(s: str) -> str:
    """Return a plain scalar's text, without a trailing comment."""
    for i, c in enumerate(s):
        if c == "#" and i and s[i - 1] in " \t":
            return s[:i].rstrip(" \t")
    return s.rstrip(" \t")


def _only_comment(s: str) -> bool:
    """Say whether the text after a closed quoted scalar is only white space and a comment."""
    return s.lstrip(" \t")[:1] in ("", "#")


class _Walk:
    """The state of one pass: open blocks, what the next lines continue, and what has been reported."""

    def __init__(self, wanted: Callable[[Path], bool], max_items: int) -> None:
        self.wanted, self.max_items = wanted, max_items
        self.items: list[Item] = []
        self.counts: dict[str, int] = {}
        self.blocks: list[_Block] = []
        self.pending: tuple[int, Path] | None = None  # a wanted key or entry with no inline value: its column, its path
        self.skip_col: int | None = None  # skip every non-blank line indented deeper than this column
        self.skip_seq = False  # also skip `- ` entries at exactly skip_col: the same-column block of an unwanted key
        self.fill: int | None = None  # the item of a block scalar that still waits for its first content line
        self.plain: int | None = None  # the item of a plain scalar that a deeper line would continue (fold)
        self.quote: tuple[str, int] | None = None  # an open multi-line quoted scalar: its quote, its owner's column
        self.started = False  # a `---` or the first content line has been seen

    def run(self, text: str) -> None:
        """Walk every line of the first document."""
        if text.startswith("\ufeff"):
            text = text[1:]
        for lineno, raw in enumerate(text.split("\n"), 1):
            self.line(raw[:-1] if raw.endswith("\r") else raw, lineno)
        if self.quote is not None:
            raise _Malformed

    def line(self, line: str, lineno: int) -> None:
        """Read one line."""
        s = line.lstrip(" ")
        indent = len(line) - len(s)
        if self.quote is not None:
            self.continue_quote(s, indent, *self.quote)
            return
        bare = s.lstrip(" \t")
        if not bare:
            return
        if self.skip_col is not None and (indent > self.skip_col or (self.skip_seq and indent == self.skip_col and _is_entry(s))):
            if self.fill is not None:
                self.items[self.fill] = replace(self.items[self.fill], value=bare.rstrip(" \t"))
                self.fill = None
            elif self.plain is not None and bare[0] != "#":
                self.items[self.plain] = replace(self.items[self.plain], folded=True)
                self.plain = None
            return
        if bare[0] == "#":
            return
        self.skip_col = self.fill = self.plain = None
        self.skip_seq = False
        if indent == 0 and self.document_line(s):
            return
        if s[0] == "\t":
            raise _Malformed
        self.started = True
        if self.pending is not None and indent > self.pending[0] and _holds_scalar(s):
            col, path = self.pending
            self.pending = None
            key_line = self.items.pop().line  # the pending key's own item, reported last with no value
            self.value(s, path, col, key_line)
            return
        self.place(s, indent)
        self.read(s, indent, lineno)

    def document_line(self, s: str) -> bool:
        """Handle a column-0 directive or document marker, and say whether the line was one."""
        if not self.started and not self.blocks and s[0] == "%":
            return True
        if s[:3] in ("---", "...") and s[3:4] in ("", " ", "\t"):
            if s[:3] == "---" and not self.started and _only_comment(s[3:]):
                self.started = True
                return True
            raise _Stop  # the end of the first document, or a `---` that carries a node
        return False

    def place(self, s: str, indent: int) -> None:
        """Open or close blocks so that the top one holds a line at column `indent`."""
        entry = _is_entry(s)
        if not self.blocks:
            self.blocks.append(_Block(indent, (), entry))
            return
        if self.pending is not None:
            col, path = self.pending
            self.pending = None
            parent = self.blocks[-1]
            if indent > col or (indent == col and entry and not parent.seq):
                self.blocks.append(_Block(indent, path, entry))
                return
        blocks = self.blocks
        while blocks and (
            blocks[-1].indent > indent
            or (blocks[-1].seq and blocks[-1].indent == indent and not entry and len(blocks) > 1 and blocks[-2].indent == indent)
        ):
            blocks.pop()
        if not blocks or blocks[-1].indent != indent:
            raise _Malformed

    def read(self, s: str, col: int, lineno: int) -> None:
        """Read a line's content at column `col` in the top block, going into compact `- ` entries on the same line."""
        while True:
            block = self.blocks[-1]
            if block.seq:
                if not _is_entry(s):
                    raise _Malformed
                path = (*block.path, block.next)
                block.next += 1
                if not self.ask(path, col):
                    return
                rest = s[1:].lstrip(" ")
                if rest[:1] == "\t":
                    raise _Malformed
                inner = len(s) - len(rest)
                if _is_entry(rest):
                    self.report(path, None, lineno)
                    self.blocks.append(_Block(col + inner, path, True))
                    s, col = rest, col + inner
                    continue
                pair = _entry_key(rest)
                if pair is not None:
                    self.report(path, None, lineno)
                    self.blocks.append(_Block(col + inner, path, False))
                    s, col = rest, col + inner
                    continue
                self.value(rest, path, col, lineno)
                return
            self.read_key(s, block, col, lineno)
            return

    def read_key(self, s: str, block: _Block, col: int, lineno: int) -> None:
        """Read a `key: value` line in a mapping."""
        head = s[0]
        if head == "?" and s[1:2] in ("", " ", "\t"):
            self.note("yaml_complex_key")
            self.skip_col = col
            return
        if head == ":" and s[1:2] in ("", " ", "\t"):
            self.skip_col = col  # the value of a complex key, already counted
            return
        if head in _REFUSED:
            self.note(_REFUSED[head])  # an anchored, aliased, tagged or flow key
            self.skip_col = col
            return
        pair = _quoted_key(s) if head in ("'", '"') else _plain_key(s)
        if pair is None:
            raise _Malformed
        key, rest = pair
        path = (*block.path, key)
        if self.ask(path, col):
            self.value(rest, path, col, lineno)
        elif rest.lstrip(" \t")[:1] in ("", "#"):
            self.skip_seq = True  # its value may be a sequence written at the key's own column

    def ask(self, path: Path, col: int) -> bool:
        """Ask whether a path is wanted; skip the lines below it when it is not."""
        if len(path) <= MAX_DEPTH and self.wanted(path):
            return True
        self.skip_col = col
        return False

    def value(self, rest: str, path: Path, col: int, lineno: int) -> None:
        """Report a wanted key or entry with the value written after it, its owner being at column `col`."""
        r = rest.lstrip(" \t")
        head = r[:1]
        if head in ("", "#"):
            self.report(path, None, lineno)
            self.pending = (col, path)
            return
        self.skip_col = col  # lines deeper than the owner continue its value
        if head in _REFUSED:
            self.note(_REFUSED[head])
            self.report(path, None, lineno)
        elif head == "?" and r[1:2] in ("", " ", "\t"):
            self.note("yaml_complex_key")  # a `- ? key` entry
            self.report(path, None, lineno)
        elif head in ("|", ">"):
            self.note("yaml_block")
            self.report(path, "", lineno, folded=True)
            self.fill = len(self.items) - 1
        elif head in ("'", '"'):
            end = _quote_end(r, 1, head)
            if end < 0:
                self.report(path, _unquote(r[1:], head).rstrip(" \t"), lineno, folded=True)
                self.quote, self.skip_col = (head, col), None
            elif not _only_comment(r[end:]):
                raise _Malformed
            else:
                self.report(path, _unquote(r[1 : end - 1], head), lineno)
        else:
            self.report(path, _plain_value(r), lineno)
            self.plain = len(self.items) - 1

    def continue_quote(self, s: str, indent: int, quote: str, col: int) -> None:
        """Read a line inside an open multi-line quoted scalar owned by a key or entry at column `col`."""
        if not s.lstrip(" \t"):
            return
        if indent <= col:
            raise _Malformed
        end = _quote_end(s, 0, quote)
        if end < 0:
            return
        if not _only_comment(s[end:]):
            raise _Malformed
        self.quote, self.skip_col = None, col

    def report(self, path: Path, value: str | None, lineno: int, folded: bool = False) -> None:
        """Add an item, or stop the walk when the cap is reached."""
        if len(self.items) >= self.max_items:
            self.counts["yaml_cut"] = 1
            raise _Stop
        self.items.append(Item(path, value, lineno, folded))

    def note(self, name: str) -> None:
        """Count one refused construct or block scalar."""
        self.counts[name] = self.counts.get(name, 0) + 1
