"""What every tree-sitter walker shares: the source text of a node, line numbers, notes, caps, doc comments and
signatures.

One `Base` is one file's walk. It holds the source bytes and the file's line count (`data.count(b"\\n") + 1`, what
`graph_model.check_facts` counts), and it counts the records a walker drops and the line numbers it clamps, so that
`notes` can say so. Nothing here raises on a strange tree, asks a node for its parent (which costs the node's depth)
or recurses: `signature` walks with an explicit stack.

The worker process imports this module, so it uses the standard library and `graph_model` only.
"""

from __future__ import annotations

from collections.abc import Mapping

from agentflow.graph_bind import merge_how
from agentflow.graph_model import DOC_MAX, SIGNATURE_MAX, ident, text

NAME_SET = "[A-Za-z0-9_$.]"
SIGNATURE_TAILS = ("=>", "=", "{")
COMMENTS = frozenset(("comment", "block_comment"))  # JavaScript's and TypeScript's comment, Java's `/* */`
_SPACE = b" \t\r\n"
_ASK = object()  # `doc_block`'s "find the comment above yourself"


def field(node, name: str):
    return node.child_by_field_name(name)


def cut_rows(rows: list, cap: int, kind: str, notes: list[str]) -> list:
    """`rows` cut to `cap`, with a note in `notes` when anything was cut."""
    if len(rows) <= cap:
        return rows
    notes.append(f"cut {kind} from {len(rows)} to {cap}")
    return rows[:cap]


class Base:
    """One file's walk: the source bytes, the line count, and the records dropped on the way."""

    def __init__(self, body: bytes, lang: str, lines: int) -> None:
        self.body = body
        self.lang = lang
        self.lines = lines
        self.drops = {"definitions": 0, "imports": 0, "references": 0}
        self.clamped = 0
        self.chains: dict[tuple[str, str], int] = {}  # (reference name, scope) -> its first line
        self.hows: dict[tuple[str, str], str] = {}  # (reference name, scope) -> how it is used, when any walk said

    def text(self, node) -> str:
        return self.body[node.start_byte : node.end_byte].decode("utf-8", "replace")

    def line(self, row: int) -> int:
        """A tree-sitter row as a line inside the file, clamped as `graph_python` does."""
        line = row + 1
        if line > self.lines:
            self.clamped += 1
            return self.lines
        return max(line, 1)

    def note(self, parts: list[str], node, scope: str, how: str = "") -> None:
        """Record the reference `parts` joined with dots, once per `(name, scope)`, at its lowest line. Its `how` is the
        strongest of the labels it was noted with (`graph_bind.merge_how`); a walker that passes none leaves it unsaid."""
        name = ".".join(parts)
        if ident(name) is None:
            self.drops["references"] += 1
            return
        key = (name, scope)
        if how:
            self.hows[key] = merge_how(self.hows.get(key, ""), how)
        line = self.line(node.start_point[0])
        if key not in self.chains or line < self.chains[key]:
            self.chains[key] = line

    def notes(self, root) -> list[str]:
        out = ["syntax_error"] if root.has_error else []
        out += [f"dropped {n} {kind} with names outside {NAME_SET}" for kind, n in self.drops.items() if n]
        if self.clamped:
            out.append(f"clamped {self.clamped} line numbers to the file's {self.lines} lines")
        return out

    def doc_block(self, outer, prev=_ASK) -> str:
        """The first line of a `/** ... */` comment that ends on the line above `outer` (or on its own line).

        `prev` is the named node before `outer` when the caller has it (a walker iterating a body has), so the tree is
        not asked; without it, `outer` is asked for its previous named sibling.
        """
        comment = outer.prev_named_sibling if prev is _ASK else prev
        if comment is None or comment.type not in COMMENTS or comment.end_point[0] < outer.start_point[0] - 1:
            return ""
        raw = self.text(comment)
        if not raw.startswith("/**") or not raw.endswith("*/") or len(raw) < 5:
            return ""
        for row in raw[3:-2].split("\n"):
            row = row.strip().lstrip("*").strip()
            if row:
                return text(row, DOC_MAX)
        return ""

    def signature(self, outer, body, *, cut: frozenset[str], elide: Mapping[str, str]) -> str:
        """The first non-empty line of `outer` up to `body`, without the `=>`, `=` or `{` before it.

        Each node whose type is in `cut` (an annotation, say) is left out together with the white space after it, and
        the field `elide[type]` of each node whose type is in `elide` (a parameter's default) is written `...`: a
        literal can hold a secret, as a constant's value can.
        """
        stop = body.start_byte if body is not None and body.start_byte > outer.start_byte else outer.end_byte
        raw, at = b"", outer.start_byte
        for start, end, put in self.spans(outer, stop, cut, elide):
            if start < at:
                continue
            raw += self.body[at:start] + put
            at = end
        raw += self.body[at:stop]
        head = _first_line(raw.decode("utf-8", "replace"))
        for tail in SIGNATURE_TAILS:
            if head.endswith(tail):
                head = head[: -len(tail)].rstrip()
        return text(head, SIGNATURE_MAX)

    def elided(self, node, name: str):
        """The part of `node` that `elide` names, or None: a field by default (a walker may name it another way)."""
        return field(node, name)

    def spans(self, outer, stop: int, cut: frozenset[str], elide: Mapping[str, str]) -> list[tuple[int, int, bytes]]:
        """The byte spans in `outer` before `stop` to write over, outermost only, in order, with what replaces each.

        The walk keeps an explicit stack and never enters a node that starts at `stop` or later (the body), a cut
        node, nor an elided field.
        """
        spans: list[tuple[int, int, bytes]] = []
        stack = [outer]
        while stack:
            node = stack.pop()
            if node.type in cut and node != outer:
                if node.end_byte <= stop:
                    end = node.end_byte
                    while end < stop and self.body[end] in _SPACE:
                        end += 1
                    spans.append((node.start_byte, end, b""))
                continue
            name = elide.get(node.type)
            value = self.elided(node, name) if name is not None else None
            if value is not None and value.end_byte <= stop:
                spans.append((value.start_byte, value.end_byte, b"..."))
            stack.extend(child for child in reversed(node.children)
                         if child.start_byte < stop and (value is None or child != value))
        return sorted(spans)


def _first_line(raw: str) -> str:
    """The first line of `raw` that holds more than white space, right-stripped; "" when there is none."""
    at = 0
    while at <= len(raw):
        end = raw.find("\n", at)
        end = len(raw) if end < 0 else end
        row = raw[at:end].rstrip()
        if row.strip():
            return row
        at = end + 1
    return ""
