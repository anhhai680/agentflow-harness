"""The cut of a PR description to a host's length limit (pure).

Azure Repos accepts at most 4000 UTF-16 code units in a pull request description.
`fit` keeps the whole preamble and as many whole `## ` sections as fit, then a
pointer to the full text. It reads no file, clock, process or network.
"""

DESCRIPTION_MAX = 4000
POINTER = "Full description in the first comment."

_SEPARATOR = "\n\n"
_HEADING = "## "


def units(text: str) -> int:
    """The length of `text` in UTF-16 code units (what the host counts)."""
    return len(text.encode("utf-16-le", errors="surrogatepass")) // 2


def _fits(text: str, room: int) -> bool:
    return units(text.rstrip("\n")) <= room


def _split(body: str) -> tuple[list[str], list[str]]:
    """The preamble's lines and the sections (each a string of whole lines)."""
    preamble: list[str] = []
    sections: list[list[str]] = []
    for line in body.splitlines(keepends=True):
        if line.startswith(_HEADING):
            sections.append([line])
        elif sections:
            sections[-1].append(line)
        else:
            preamble.append(line)
    return preamble, ["".join(s) for s in sections]


def _cut_line(line: str, room: int) -> str:
    """The longest start of `line` that fits `room`, never inside a surrogate pair."""
    out: list[str] = []
    used = 0
    for ch in line.rstrip("\n"):
        width = 2 if ord(ch) > 0xFFFF else 1
        if used + width > room:
            break
        out.append(ch)
        used += width
    return "".join(out)


def fit(body: str, limit: int = DESCRIPTION_MAX) -> tuple[str, bool]:
    """Return `(text, cut)`: `body` if it fits, else its head and the pointer."""
    tail = _SEPARATOR + POINTER
    if limit < units(tail):
        raise ValueError(f"limit {limit} leaves no room for the pointer")
    if units(body) <= limit:
        return body, False
    room = limit - units(tail)
    preamble, sections = _split(body)
    head = "".join(preamble)
    if _fits(head, room):
        kept = head
        for section in sections:
            if not _fits(kept + section, room):
                break
            kept += section
    else:
        kept = ""
        for i, line in enumerate(preamble):
            if not _fits(kept + line, room):
                if i == 0:
                    kept = _cut_line(line, room)
                break
            kept += line
    return kept.rstrip("\n") + tail, True
