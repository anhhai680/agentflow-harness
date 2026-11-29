"""A safe, capped XML reader for the manifests that are XML (`.csproj`, `Directory.Packages.props`, `pom.xml`).

`parse` reads bytes with the standard library's `expat` and returns the root `Element`, or one line saying why it
could not. It never raises. The input is hostile, so:

- A document with a DTD gives no tree. The `<!DOCTYPE` handler stops the parse before any entity is declared, so
  nothing is ever expanded, and no external entity or DTD is named: parameter entity parsing is off and no
  external-entity handler is set, so nothing is fetched or read from disk.
- The nesting depth, the number of elements and the text kept per element are capped as the document is read.

Names and attributes are kept by local name (the part after any namespace), so a default namespace does not matter.

An element's `line` is counted from the bytes before its start tag, `\n` only, as `graph_model.check_facts` counts the
file's lines; expat's own line number also counts a lone `\r`, which would place an element past the file's last line.

The worker process imports this module, so it uses the standard library only.
"""

from __future__ import annotations

from dataclasses import dataclass
from xml.parsers import expat

MAX_DEPTH, MAX_ELEMENTS, TEXT_MAX = 64, 20_000, 1_000
_RAW_TEXT_MAX = 10 * TEXT_MAX  # characters gathered before strip and cut; the rest of a long text is ignored


@dataclass(frozen=True)
class Element:
    name: str  # the local name: the part after any namespace
    attrs: dict[str, str]  # by local name; values as written
    text: str  # the element's own text, stripped and cut to TEXT_MAX
    line: int  # where its start tag is, from 1, counting `\n` bytes only (a lone `\r` is not a line break)
    children: tuple["Element", ...]


class _Refused(Exception):
    """Raised inside a handler to stop the parse with a note."""


class _Builder:
    __slots__ = ("name", "attrs", "text", "size", "line", "children")

    def __init__(self, name: str, attrs: dict[str, str], line: int) -> None:
        self.name = name
        self.attrs = attrs
        self.text: list[str] = []
        self.size = 0
        self.line = line
        self.children: list[Element] = []

    def freeze(self) -> Element:
        return Element(self.name, self.attrs, "".join(self.text).strip()[:TEXT_MAX], self.line, tuple(self.children))


def _local(name: str) -> str:
    return name.rsplit(" ", 1)[-1]


def parse(data: bytes) -> Element | str:
    """The root element of `data`, or a one-line note (`xml declares a DTD`, `xml is not well formed (line N)`, ...)."""
    stack: list[_Builder] = []
    root: list[Element] = []
    count = 0
    last_line = data.count(b"\n") + 1
    parser = expat.ParserCreate(namespace_separator=" ")

    seen = [0, 1]  # the byte offset counted up to, and the line there: start tags come in order, so this stays linear

    def line_here() -> int:
        offset = parser.CurrentByteIndex
        if offset > seen[0]:
            seen[1] += data.count(b"\n", seen[0], offset)
            seen[0] = offset
        return min(seen[1], last_line)

    def doctype(*_args: object) -> None:
        raise _Refused("xml declares a DTD")

    def start(name: str, attrs: dict[str, str]) -> None:
        nonlocal count
        count += 1
        if count > MAX_ELEMENTS:
            raise _Refused(f"xml has more than {MAX_ELEMENTS} elements")
        if len(stack) >= MAX_DEPTH:
            raise _Refused(f"xml nests deeper than {MAX_DEPTH}")
        stack.append(_Builder(_local(name), {_local(k): v for k, v in attrs.items()}, line_here()))

    def end(_name: str) -> None:
        done = stack.pop().freeze()
        if stack:
            stack[-1].children.append(done)
        else:
            root.append(done)

    def chars(content: str) -> None:
        if stack and stack[-1].size < _RAW_TEXT_MAX:
            stack[-1].text.append(content)
            stack[-1].size += len(content)

    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    parser.StartDoctypeDeclHandler = doctype
    parser.EntityDeclHandler = doctype
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = chars
    try:
        parser.Parse(data, True)
    except _Refused as refused:
        return str(refused)
    except expat.ExpatError as err:
        return f"xml is not well formed (line {err.lineno})"
    except Exception as exc:  # the contract is "never raises": whatever a parser bug throws is one note
        return f"xml cannot be read ({type(exc).__name__})"
    return root[0] if root else "xml is not well formed (line 1)"
