"""The schema reader (K9e): the tables and foreign keys that SQL migrations, Laravel migrations, Prisma schemas and an EF Core
model snapshot name. It reads untrusted text in the parser process and keeps nothing but names.

What crosses into the facts is a table name, a model name or a foreign key end, each only if it matches
`graph_model.TABLE_NAME`, and the line it was seen at. A column, a type, a default, a comment or a string literal is read only to
be skipped, never kept; a name that fails the rule is counted in a note, never stored.

The text is read once, by one linear scanner (`_statements`) that knows each dialect's strings, quoted names, comments and nesting
and cuts it into statements, so a `;` or a keyword inside a string, a comment or a dollar-quoted block starts nothing. A statement
over `SCHEMA_STATEMENT_MAX` bytes or nested deeper than `SCHEMA_DEPTH_MAX` is skipped and counted, and an unterminated quote or
comment ends the scan. Every pattern is anchored or bounded: repeats carry a limit, a possessive quantifier stands where it is
safe, and no quantifier sits inside another unbounded one, so a hostile file costs time in proportion to its size.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace

from agentflow.graph_model import FKS_MAX, TABLE_NAME, TABLES_MAX, Facts, ForeignKey, Table, empty

LANG = "schema"
SCHEMA_STATEMENT_MAX = 65_536  # bytes of one statement; a larger one is skipped and counted
SCHEMA_DEPTH_MAX = 16  # nested brackets in one statement; a deeper one is skipped and counted
TOKENS_MAX = 3_000_000  # tokens of one file; the scan stops there, so a file of nothing but separators costs a bounded time

_QUOTES = "'\"`"  # a lone one of these is an unterminated string or name


@dataclass(frozen=True)
class Snapshot:
    """What an EF Core model snapshot's body names: its tables and its foreign keys (ends are entity class names)."""

    tables: tuple[Table, ...]
    fks: tuple[ForeignKey, ...]
    notes: tuple[str, ...]


@dataclass
class _Counts:
    big: int = 0
    deep: int = 0
    names: int = 0
    entities: int = 0
    unterminated: bool = False
    cut: bool = False


@dataclass
class _Out:
    tables: dict[str, Table] = field(default_factory=dict)
    fks: dict[tuple[str, str], ForeignKey] = field(default_factory=dict)
    cut_tables: bool = False
    cut_fks: bool = False

    def table(self, name: str, line: int, model: str = "") -> None:
        if name in self.tables:
            return
        if len(self.tables) >= TABLES_MAX:
            self.cut_tables = True
            return
        self.tables[name] = Table(name, line, model)

    def fk(self, src: str, dst: str, line: int) -> None:
        if (src, dst) in self.fks:
            return
        if len(self.fks) >= FKS_MAX:
            self.cut_fks = True
            return
        self.fks[(src, dst)] = ForeignKey(src, dst, line)


@dataclass(frozen=True)
class _Dialect:
    regex: re.Pattern[str]
    keep_strings: bool  # a string stays in the statement (a name is written in one); SQL's become `''`
    prisma: bool  # a statement is one braced block, ended by the `}` that closes it
    semi_any_depth: bool  # a `;` ends a statement at any nesting (SQL); else only outside every bracket


def _regex(*alts: str) -> re.Pattern[str]:
    return re.compile("|".join(alts), re.S)


_SQL = _Dialect(
    _regex(
        r"(?P<run>[^'\"`\[$/;()\n-]++)", r"(?P<nl>\n)", r"(?P<lc>--[^\n]*+)", r"(?P<bc>/\*)",
        r"(?P<sq>'[^']*+(?:''[^']*+)*+')", r"(?P<dq>\"[^\"]*+(?:\"\"[^\"]*+)*+\")", r"(?P<bt>`[^`]*+`)",
        r"(?P<br>\[[^\[\]\n]{1,200}+\])", r"(?P<dl>\$(?:[A-Za-z_][A-Za-z0-9_]{0,31})?\$)",
        r"(?P<semi>;)", r"(?P<open>\()", r"(?P<close>\))", r"(?P<bad>.)",
    ),
    keep_strings=False, prisma=False, semi_any_depth=True,
)
_PRISMA = _Dialect(
    _regex(
        r"(?P<run>[^\"/{}()\[\]\n]++)", r"(?P<nl>\n)", r"(?P<lc>//[^\n]*+)",
        r"(?P<st>\"(?:[^\"\\\n]++|\\.)*+\")", r"(?P<open>[{(\[])", r"(?P<close>[})\]])", r"(?P<bad>.)",
    ),
    keep_strings=True, prisma=True, semi_any_depth=False,
)
_PHP = _Dialect(
    _regex(
        r"(?P<run>[^'\"/#;()\[\]\n]++)", r"(?P<nl>\n)", r"(?P<lc>(?://|\#(?!\[))[^\n]*+)", r"(?P<bc>/\*)",
        r"(?P<st>'(?:[^'\\]++|\\.)*+')", r"(?P<st2>\"(?:[^\"\\]++|\\.)*+\")",
        r"(?P<semi>;)", r"(?P<open>[(\[])", r"(?P<close>[)\]])", r"(?P<bad>.)",
    ),
    keep_strings=True, prisma=False, semi_any_depth=False,
)
_CSHARP = _Dialect(
    _regex(
        r"(?P<run>[^'\"@$/;()\[\]\n]++)", r"(?P<nl>\n)", r"(?P<lc>//[^\n]*+)", r"(?P<bc>/\*)",
        r"(?P<vs>@\"[^\"]*+(?:\"\"[^\"]*+)*+\")", r"(?P<st>\"(?:[^\"\\\n]++|\\.)*+\")",
        r"(?P<ch>'(?:[^'\\\n]++|\\.)*+')",
        r"(?P<semi>;)", r"(?P<open>[(\[])", r"(?P<close>[)\]])", r"(?P<bad>.)",
    ),
    keep_strings=True, prisma=False, semi_any_depth=False,
)


def _width(token: str) -> int:
    return len(token) if token.isascii() else len(token.encode("utf-8", "replace"))


def _statements(text: str, d: _Dialect, counts: _Counts) -> Iterator[tuple[int, str]]:
    """Yield `(line, statement)` for each statement of `text`: comments and (for SQL) string contents blanked, newlines kept.

    `line` is where the statement's first character is, and a line inside the statement is `line` plus the newlines before it.
    """
    match = d.regex.match
    pos, size, line = 0, len(text), 1
    buf: list[str] = []
    first = weight = depth = tokens = 0
    opened = skip = False
    while pos < size:
        tokens += 1
        if tokens > TOKENS_MAX:
            counts.cut = True
            return
        m = match(text, pos)
        kind = m.lastgroup
        end = m.end()
        piece = token = m.group()
        if kind == "bc":
            stop = text.find("*/", end)
            if stop < 0:
                counts.unterminated = True
                return
            end = stop + 2
            token = text[pos:end]
            piece = " " + "\n" * token.count("\n")
        elif kind == "lc":
            piece = " "
        elif kind == "dl":
            if pos > 0 and (text[pos - 1].isalnum() or text[pos - 1] == "_"):
                kind = "run"  # `a$b$`: part of a name, not a dollar quote
            else:
                stop = text.find(token, end)
                if stop < 0:
                    counts.unterminated = True
                    return
                end = stop + len(token)
                token = text[pos:end]
                piece = "$$" + "\n" * token.count("\n")
        elif kind == "sq" and not d.keep_strings:
            piece = "''" + "\n" * token.count("\n")
        elif kind == "bad":
            if token in _QUOTES:
                counts.unterminated = True
                return
            kind = "run"
        finishes = False
        if kind == "open":
            depth += 1
            opened = True
            if depth > SCHEMA_DEPTH_MAX and not skip:
                counts.deep += 1
                skip = True
                buf.clear()
        elif kind == "close":
            if depth > 0:
                depth -= 1
                finishes = d.prisma and opened and depth == 0
        elif kind == "semi":
            finishes = d.semi_any_depth or depth == 0
        if not skip:
            if not buf:
                piece = piece.lstrip()
            if piece:
                if not buf:
                    first = line
                buf.append(piece)
            weight += _width(token)
            if weight > SCHEMA_STATEMENT_MAX:
                counts.big += 1
                skip = True
                buf.clear()
        line += token.count("\n")
        pos = end
        if finishes:
            if not skip and buf:
                yield first, "".join(buf)
            buf, first, weight, depth, opened, skip = [], 0, 0, 0, False, False
    if not skip and buf:
        yield first, "".join(buf)


# One name of a (possibly qualified) table reference: a quoted name (`"a"`, `` `a` `` or `[a]`) or a bare run.
_IDENT = re.compile(r"\"([^\"\n]{1,200})\"|`([^`\n]{1,200})`|\[([^\]\n]{1,200})\]|([^\s.,;()\"`'\[\]]{1,200})")
_DOT = re.compile(r"\s{0,16}\.\s{0,16}")


def _qname(stmt: str, pos: int) -> tuple[str | None, int]:
    """The last segment of the (at most 5 part) qualified name at `pos`, and where it ends; None if there is no name there."""
    cur = pos
    for _ in range(5):
        m = _IDENT.match(stmt, cur)
        if m is None:
            return None, pos
        last = m.group(m.lastindex)
        cur = m.end()
        dot = _DOT.match(stmt, cur)
        if dot is None:
            return last, cur
        cur = dot.end()
    return None, pos


def _name(raw: str | None, counts: _Counts) -> str | None:
    """`raw` when it is a name the facts may hold; a shape that is a name but fails the rule is counted."""
    if raw is None:
        return None
    if TABLE_NAME.fullmatch(raw) is None:
        counts.names += 1
        return None
    return raw


def _line_at(line: int, stmt: str, offset: int) -> int:
    return line + stmt.count("\n", 0, offset)


# -- SQL --------------------------------------------------------------------------------------------------------------------

_CREATE = re.compile(
    r"CREATE\s++(?:(?:GLOBAL|LOCAL|TEMPORARY|TEMP|UNLOGGED|EXTERNAL)\s++){0,3}TABLE\s++(?:IF\s++NOT\s++EXISTS\s++)?", re.I
)
_ALTER = re.compile(r"ALTER\s++TABLE\s++(?:IF\s++EXISTS\s++)?(?:ONLY\s++)?", re.I)
_REFERENCES = re.compile(r"\bREFERENCES\s++", re.I)


def _sql(line: int, stmt: str, counts: _Counts, out: _Out) -> None:
    head = _CREATE.match(stmt)
    creates = head is not None
    if head is None:
        head = _ALTER.match(stmt)
        if head is None:
            return
    raw, end = _qname(stmt, head.end())
    src = _name(raw, counts)
    if src is None:
        return
    if creates:
        out.table(src, line)
    for ref in _REFERENCES.finditer(stmt, end):
        dst = _name(_qname(stmt, ref.end())[0], counts)
        if dst is not None:
            out.fk(src, dst, _line_at(line, stmt, ref.start()))


# -- Laravel ----------------------------------------------------------------------------------------------------------------

_STR = r"(?:'([^'\n]{0,200})'|\"([^\"\n]{0,200})\")"  # two groups: the single- or the double-quoted form
_SCHEMA_CALL = re.compile(r"Schema\s{0,8}::\s{0,8}(create|table)\s{0,8}\(\s{0,64}" + _STR)
_FOREIGN = re.compile(r"->\s{0,8}foreign\(\s{0,64}" + _STR + r"\s{0,64}\)[^;]{0,400}?->\s{0,8}on\(\s{0,64}" + _STR)
_CONSTRAINED = re.compile(
    r"->\s{0,8}[A-Za-z]{1,32}\(\s{0,64}" + _STR + r"\s{0,64}\)[^;]{0,400}?->\s{0,8}constrained\(\s{0,64}(?:table\s{0,8}:\s{0,8})?(?:"
    + _STR + r")?"
)


def _php(line: int, stmt: str, counts: _Counts, out: _Out) -> None:
    calls = list(_SCHEMA_CALL.finditer(stmt))
    for i, call in enumerate(calls):
        stop = calls[i + 1].start() if i + 1 < len(calls) else len(stmt)
        src = _name(call.group(3) if call.group(3) is not None else call.group(2), counts)
        if src is None:
            continue
        if call.group(1) == "create":
            out.table(src, _line_at(line, stmt, call.start()))
        for m in _FOREIGN.finditer(stmt, call.end(), stop):
            dst = _name(m.group(4) if m.group(4) is not None else m.group(3), counts)
            if dst is not None:
                out.fk(src, dst, _line_at(line, stmt, m.start()))
        for m in _CONSTRAINED.finditer(stmt, call.end(), stop):
            column = m.group(2) if m.group(2) is not None else m.group(1)
            named = m.group(4) if m.group(4) is not None else m.group(3)
            if named is None:  # a bare `constrained()`: the table is the column's stem (`store_id` -> `store`)
                if not column.endswith("_id") or len(column) <= 3:
                    continue
                named = column[:-3]
            dst = _name(named, counts)
            if dst is not None:
                out.fk(src, dst, _line_at(line, stmt, m.start()))


# -- Prisma -----------------------------------------------------------------------------------------------------------------

_MODEL = re.compile(r"model\s++([A-Za-z0-9_]{1,200})\s*+\{")
_MAP = re.compile(r"@@map\(\s{0,16}(?:name\s{0,8}:\s{0,8})?\"([^\"\n]{0,200})\"")
_RELATION = re.compile(r"@relation\(")
_FIELDS = re.compile(r"\bfields\s{0,8}:")
_TYPE_TAIL = re.compile(r"(?:\?|\[\])+$")


def _prisma(line: int, stmt: str, counts: _Counts, out: _Out) -> None:
    head = _MODEL.match(stmt)
    if head is None:
        return
    model = _name(head.group(1), counts)
    if model is None:
        return
    body = stmt[head.end():]
    table = model
    mapped = _MAP.search(body)
    if mapped is not None:
        table = _name(mapped.group(1), counts) or model
    out.table(table, line, model)
    for rel in _RELATION.finditer(body):
        start = body.rfind("\n", 0, rel.start()) + 1
        words = body[start:rel.start()].split()
        if len(words) < 2:
            continue
        arguments = body[rel.end(): rel.end() + 800].partition(")")[0]
        if _FIELDS.search(arguments) is None:  # the other side of a relation: it holds no key
            continue
        dst = _name(_TYPE_TAIL.sub("", words[1]), counts)
        if dst is not None:
            out.fk(model, dst, _line_at(line, stmt, head.end() + rel.start()))


# -- EF Core ----------------------------------------------------------------------------------------------------------------

_ENTITY = re.compile(r"modelBuilder\s{0,8}\.\s{0,8}Entity\s{0,8}\(\s{0,64}\"([^\"\n]{1,200})\"")
_TO_TABLE = re.compile(r"\.\s{0,8}ToTable\s{0,8}\(\s{0,64}\"([^\"\n]{0,200})\"")
_RELATE = re.compile(r"\.\s{0,8}Has(One|Many)\s{0,8}\(\s{0,64}\"([^\"\n]{1,200})\"[^;]{0,600}?\.\s{0,8}HasForeignKey\s{0,8}\(")
_CLASS_SPLIT = re.compile(r"[.+]")


def _class(raw: str, counts: _Counts) -> str | None:
    return _name(_CLASS_SPLIT.split(raw)[-1], counts)


def _entity(line: int, stmt: str, counts: _Counts, out: _Out, seen: set[str], withtable: set[str]) -> None:
    head = _ENTITY.match(stmt)
    if head is None:
        return
    model = _class(head.group(1), counts)
    if model is None:
        return
    seen.add(model)
    mapped = _TO_TABLE.search(stmt, head.end())
    if mapped is not None:
        table = _name(mapped.group(1), counts)
        if table is not None:
            withtable.add(model)
            out.table(table, _line_at(line, stmt, mapped.start()), model)
    for rel in _RELATE.finditer(stmt, head.end()):
        other = _class(rel.group(2), counts)
        if other is None:
            continue
        src, dst = (model, other) if rel.group(1) == "One" else (other, model)
        out.fk(src, dst, _line_at(line, stmt, rel.start()))


# -- results ----------------------------------------------------------------------------------------------------------------


def _notes(counts: _Counts, out: _Out) -> tuple[str, ...]:
    notes = []
    if counts.unterminated:
        notes.append("schema: unterminated quote or comment")
    if counts.cut:
        notes.append(f"schema: scan stopped after {TOKENS_MAX} tokens")
    if counts.big:
        notes.append(f"schema: {counts.big} statements over {SCHEMA_STATEMENT_MAX} bytes skipped")
    if counts.deep:
        notes.append(f"schema: {counts.deep} statements nested past {SCHEMA_DEPTH_MAX} skipped")
    if counts.names:
        notes.append(f"schema: {counts.names} names outside the name rule dropped")
    if counts.entities:
        notes.append(f"schema: {counts.entities} entities with no table skipped")
    if out.cut_tables:
        notes.append(f"schema: tables cut at {TABLES_MAX}")
    if out.cut_fks:
        notes.append(f"schema: foreign keys cut at {FKS_MAX}")
    return tuple(notes)


def _decode(data: str | bytes) -> str:
    return data if isinstance(data, str) else data.decode("utf-8-sig", errors="replace")


def _source(path: str) -> tuple[_Dialect, Callable[[int, str, _Counts, _Out], None]] | None:
    low = path.lower()
    if low.endswith(".sql"):
        return _SQL, _sql
    if low.endswith(".prisma"):
        return _PRISMA, _prisma
    if low.endswith(".php"):
        return _PHP, _php
    return None


def extract(path: str, text: str | bytes) -> Facts:
    """The tables and foreign keys one schema file names; only `tables`, `fks` and `notes` of the facts are ever filled.

    The dialect comes from the file's extension. It never raises on any text.
    """
    source = _source(path)
    if source is None:
        return empty(LANG)
    dialect, read = source
    counts, out = _Counts(), _Out()
    for line, stmt in _statements(_decode(text), dialect, counts):
        read(line, stmt, counts, out)
    return replace(empty(LANG, *_notes(counts, out)), tables=tuple(out.tables.values()), fks=tuple(out.fks.values()))


def snapshot(text: str) -> Snapshot:
    """The tables and foreign keys of an EF Core model snapshot's body (`modelBuilder.Entity("Ns.X", b => { ... })` blocks).

    A table is the entity's `ToTable` name with the entity's class as its `model`; a foreign key end is an entity's class.
    An entity that is never given a table is counted in a note.
    """
    counts, out = _Counts(), _Out()
    seen: set[str] = set()
    withtable: set[str] = set()
    for line, stmt in _statements(_decode(text), _CSHARP, counts):
        _entity(line, stmt, counts, out, seen, withtable)
    counts.entities = len(seen - withtable)
    return Snapshot(tuple(out.tables.values()), tuple(out.fks.values()), _notes(counts, out))
