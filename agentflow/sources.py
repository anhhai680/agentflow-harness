"""Read the documents the workflow reasons about: plans, the capability map, spec files and spec status.

Plans follow the `writing-plans` shape: `### Task N: Title` headings, `- [ ]` / `- [x]` step
boxes and an optional `**Depends on:**` line (plan decision D12). Lines inside code fences
never count as headings or boxes, so a plan can quote examples of its own format.
"""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Collection, Iterable
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from agentflow import platform_compat

MAX_TASK_STEPS = 8
MAX_TASK_FILES = 8

_TASK_HEADING = re.compile(r"^###\s+Task\s+(\d+)\s*:\s*(.*?)\s*$")
_TOP_HEADING = re.compile(r"^#{1,2}\s")
BOX = re.compile(r"^(\s*(?:[-*+]|\d+[.)])\s+)\[( |x|X)\]")
_DEFERRED = re.compile(r"^\s*>\s*\*\*Deferred\b")
_DEPENDS = re.compile(r"^\*\*Depends on:\*\*\s*(.*?)\s*$")
_DEPENDS_TASK = re.compile(r"\bTask\s+(\d+)\b", re.IGNORECASE)
_GROUP = re.compile(r"^\*\*Parallel group:\*\*\s*(.*?)\s*$")
GROUP_MAX = 40  # a parallel group's name is cut to this many characters
_FILE_LINE = re.compile(r"^\s*[-*+]\s+(?:Create|Modify|Test|Delete|Rename)\s*:", re.IGNORECASE)
_BACKTICKED = re.compile(r"`([^`]+)`")
_ROW_SPLIT = re.compile(r"(?<!\\)\|")

MODULE_ID = re.compile(r"^[a-z0-9][a-z0-9_-]*$")  # a module id: a lowercase slug. Use it with `fullmatch` only
NOT_MODULES = frozenset({"index", "readme", "template", "changelog"})  # not modules under the bare `{module}.md`
HEADER_MAX = 8192  # the most bytes of a spec file read for its header
LINE_MAX = 512  # a header line is cut to this many characters before it is matched
SPECS_MAX = 500  # the most entries of the specs directory examined
# A spec header's dependency line: `**Depends on:** a`, `**Depends on**: a`, `Depends on: a`, `- Depends on: a`.
# The colon is required, so prose such as "Depends on the auth module" is not one.
SPEC_DEPENDS = re.compile(r"^[-*>\s]*Depends on\**\s*:[\s*]*(.*)$", re.IGNORECASE)
NO_DEPS = re.compile(r"^none\.?(\s*\(.*\))?\.?$", re.IGNORECASE)  # the only values that mean "no dependencies"
CUT_DEP = "<Depends on line too long>"  # a dependency line cut at LINE_MAX: it blocks, since its end was not read
BAD_DEP = "<unreadable dependency>"  # a dependency that is not printable ASCII of at most 80 characters: it blocks
# A spec over HEADER_MAX bytes with no `## ` heading in the bytes read: its header may go on past them, so the
# module blocks until the header ends sooner (`work_source` adds it)
LONG_HEADER = "<spec header longer than 8 KB: put a '## ' heading in its first 8 KB>"
_NONE_MARKS = ("—", "-", "–")  # `deps_cell`'s explicit "none" for a value
_DEP_MAX = 80
_HEADER_END = "## "
_BULLET = re.compile(r"^\s*[-*+]\s(.*)$")  # a `-`, `*` or `+` bullet (its text is stripped after)


@dataclass
class PlanTask:
    n: int
    title: str
    text: str
    checked: bool
    depends_on: list[int]
    deferred: bool = False  # its body says `> **Deferred (...)**`: built later, once another module merges
    group: str | None = None  # its `**Parallel group:**` name: tasks of one group may be built together

    @property
    def open(self) -> bool:
        """Work still to do here: not every box is ticked and the plan has not deferred the task."""
        return not self.checked and not self.deferred


@dataclass
class ModuleNode:
    id: str
    deps: list[str]


def _read(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as handle:
        return handle.read()


def _fence_flags(lines: list[str]) -> list[bool]:
    """For each line, whether it is inside a fenced code block (the fence lines count as inside)."""
    flags: list[bool] = []
    inside = False
    for line in lines:
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            flags.append(True)
            inside = not inside
        else:
            flags.append(inside)
    return flags


def _task_spans(lines: list[str]) -> list[tuple[int, str, int, int]]:
    """`(n, title, first_line, end_line)` for every task; `end_line` is exclusive."""
    fenced = _fence_flags(lines)
    starts: list[tuple[int, str, int]] = []
    for i, line in enumerate(lines):
        if fenced[i]:
            continue
        match = _TASK_HEADING.match(line)
        if match:
            starts.append((int(match.group(1)), match.group(2), i))
    spans = []
    for index, (n, title, start) in enumerate(starts):
        limit = starts[index + 1][2] if index + 1 < len(starts) else len(lines)
        end = next((j for j in range(start + 1, limit) if not fenced[j] and _TOP_HEADING.match(lines[j])), limit)
        spans.append((n, title, start, end))
    return spans


def _trim_trailing(lines: list[str]) -> list[str]:
    """Drop blank lines and `---` separators at the end of a task's text."""
    out = list(lines)
    while out and out[-1].strip() in ("", "---"):
        out.pop()
    return out


def _depends_on(n: int, body: list[str]) -> list[int]:
    for line in body:
        match = _DEPENDS.match(line.strip())
        if match:
            value = match.group(1)
            if re.fullmatch(r"none\.?", value.strip(), re.IGNORECASE):
                return []
            return [int(x) for x in _DEPENDS_TASK.findall(value)]
    return [n - 1] if n > 1 else []


def _parallel_group(body: list[str], fenced: list[bool]) -> str | None:
    """The first `**Parallel group:**` line outside a code fence, cut to `GROUP_MAX`; `none` or empty is no group."""
    for line, inside in zip(body, fenced, strict=True):
        match = None if inside else _GROUP.match(line.strip())
        if match:
            value = match.group(1)[:GROUP_MAX].strip()
            return None if not value or value.lower() == "none" else value
    return None


def parse_plan(path: Path) -> list[PlanTask]:
    """Every `### Task N: Title` in the plan, in file order."""
    return parse_plan_text(_read(path))


def parse_plan_text(text: str) -> list[PlanTask]:
    """`parse_plan` for a plan's text (one read from a git ref rather than the work tree)."""
    lines = text.splitlines()
    fenced = _fence_flags(lines)
    tasks = []
    for n, title, start, end in _task_spans(lines):
        body = lines[start:end]
        boxes = [
            m.group(2) for k, line in enumerate(body) if not fenced[start + k] and (m := BOX.match(line))
        ]
        tasks.append(
            PlanTask(
                n=n,
                title=title,
                text="\n".join(_trim_trailing(body)),
                checked=bool(boxes) and all(b in "xX" for b in boxes),
                depends_on=_depends_on(n, body[1:]),
                deferred=any(not fenced[start + k] and _DEFERRED.match(line) for k, line in enumerate(body)),
                group=_parallel_group(body[1:], fenced[start + 1 : start + len(body)]),
            )
        )
    return tasks


def tick_task(path: Path, n: int) -> None:
    """Flip every unchecked box of Task `n` to checked. Nothing else in the file changes."""
    text = _read(path)
    lines = text.splitlines(keepends=True)
    bare = [line.rstrip("\r\n") for line in lines]
    fenced = _fence_flags(bare)
    for task_n, _title, start, end in _task_spans(bare):
        if task_n != n:
            continue
        for i in range(start, end):
            if fenced[i]:
                continue
            match = BOX.match(bare[i])
            if match and match.group(2) == " ":
                prefix = match.group(1)
                lines[i] = f"{prefix}[x]" + lines[i][match.end() :]
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write("".join(lines))
        return
    raise ValueError(f"no Task {n} in {path}")


def task_files(task: PlanTask) -> list[str]:
    """The paths a task's `Create:` / `Modify:` / `Test:` / `Delete:` / `Rename:` lines name, outside code fences."""
    lines = task.text.splitlines()
    fenced = _fence_flags(lines)
    files: dict[str, None] = {}
    for i, line in enumerate(lines):
        if not fenced[i] and _FILE_LINE.match(line):
            files.update((s, None) for s in _BACKTICKED.findall(line) if "/" in s or "." in s)
    return list(files)


def task_size(task: PlanTask) -> tuple[int, int]:
    """`(checkbox steps, files named)` outside code fences."""
    lines = task.text.splitlines()
    fenced = _fence_flags(lines)
    steps = sum(1 for i, line in enumerate(lines) if not fenced[i] and BOX.match(line))
    return steps, len(task_files(task))


def forbidden_task_files(task: PlanTask, is_forbidden: Callable[[str], bool]) -> list[str]:
    """The files the task names that `is_forbidden` refuses: an agent cannot write them in a run, so a human must."""
    return [path for path in task_files(task) if is_forbidden(path)]


def task_size_warnings(task: PlanTask) -> list[str]:
    """Reasons one session may be too small for this task (more than 8 steps or 8 files)."""
    steps, files = task_size(task)
    warnings = []
    if steps > MAX_TASK_STEPS:
        warnings.append(f"Task {task.n} has {steps} checkbox steps (more than {MAX_TASK_STEPS})")
    if files > MAX_TASK_FILES:
        warnings.append(f"Task {task.n} names {files} files (more than {MAX_TASK_FILES})")
    return warnings


def plan_batches(tasks: list[PlanTask], max_tasks: int, max_files: int,
                 skip: Collection[int] = ()) -> list[list[int]]:
    """Runs of neighbouring small tasks that can share one implement session and one review.

    A task is small when it is open (unticked, not deferred) and names at most `max_files` files (every task has the same
    checkbox steps, so files are the only measure). It joins the open batch when it comes next in plan
    order, the batch holds fewer than `max_tasks`, and each task it depends on is in the batch or before
    it, so running the batch in order never runs a task before its dependencies. A task in `skip` (a grouped task
    while waves are on) is never small: it joins no batch and ends the one before it. Only batches of two or
    more are returned. Pure: the same plan always gives the same batches."""
    batches: list[list[int]] = []
    current: list[int] = []
    for task in tasks:
        small = task.open and task.n not in skip and task_size(task)[1] <= max_files
        if (small and current and len(current) < max_tasks
                and all(dep in current or dep < current[0] for dep in task.depends_on)):
            current.append(task.n)
            continue
        if len(current) > 1:
            batches.append(current)
        current = [task.n] if small else []
    if len(current) > 1:
        batches.append(current)
    return batches


def find_plan(plans_dir: Path, module: str) -> Path | None:
    """The newest `YYYY-MM-DD-<module>[-suffix].md` in `plans_dir`, or None."""
    plans_dir = Path(plans_dir)
    if not module or not plans_dir.is_dir():
        return None
    matches = sorted(p for p in plans_dir.iterdir() if p.is_file() and is_plan_name(p.name, module))
    return matches[-1] if matches else None


def is_plan_name(name: str, module: str) -> bool:
    """Whether `name` is one of `module`'s plan files, `YYYY-MM-DD-<module>[-suffix].md`."""
    return bool(module) and re.fullmatch(rf"\d{{4}}-\d{{2}}-\d{{2}}-{re.escape(module)}(-.*)?\.md", name) is not None


def _cells(row: str) -> list[str]:
    inner = row.strip()
    inner = inner.removeprefix("|").removesuffix("|")
    return [c.strip() for c in _ROW_SPLIT.split(inner)]


def capability_map(path: Path) -> list[ModuleNode]:
    """The Modules table: one node per row, in row order. A dependency of `—` means none."""
    nodes: list[ModuleNode] = []
    id_col = deps_col = None
    in_table = False
    for line in _read(path).splitlines():
        if not line.lstrip().startswith("|"):
            if in_table and nodes:
                break
            continue
        cells = _cells(line)
        if id_col is None:
            lowered = [c.lower() for c in cells]
            if "module id" in lowered and "depends on" in lowered:
                id_col, deps_col = lowered.index("module id"), lowered.index("depends on")
                in_table = True
            continue
        if set("".join(cells)) <= set("-: "):
            continue
        if len(cells) <= max(id_col, deps_col):
            continue
        module_id = cells[id_col].strip("` ")
        nodes.append(ModuleNode(module_id, deps_cell(cells[deps_col])))
    return nodes


def capability_responsibilities(path: Path) -> dict[str, str]:
    """`{module id: responsibility cell}` for the Modules table `capability_map` reads; `{}` when the table has no
    `Responsibility` column. A cell is returned as written (backticks and all), cut to `LINE_MAX` characters."""
    found: dict[str, str] = {}
    id_col = deps_col = resp_col = None
    in_table = False
    for line in _read(path).splitlines():
        if not line.lstrip().startswith("|"):
            if in_table and found:
                break
            continue
        cells = _cells(line)
        if id_col is None:
            lowered = [c.lower() for c in cells]
            if "module id" in lowered and "depends on" in lowered:
                id_col, deps_col = lowered.index("module id"), lowered.index("depends on")
                resp_col = lowered.index("responsibility") if "responsibility" in lowered else None
                in_table = True
            continue
        if resp_col is None or set("".join(cells)) <= set("-: "):
            continue
        if len(cells) <= max(id_col, deps_col, resp_col):
            continue
        found.setdefault(cells[id_col].strip("` "), cells[resp_col][:LINE_MAX])
    return found


def deps_cell(raw: str) -> list[str]:
    """The module ids in one `Depends on` value: comma-separated, backticks dropped; `—`, `-`, `–` or empty is none."""
    raw = raw.strip()
    return [] if raw in ("", "—", "-", "–") else [d.strip("` ") for d in raw.split(",") if d.strip("` ")]


def _cell(text: str) -> str:
    """`text` as one table cell: one line, with `|` escaped so it cannot start a new cell."""
    return " ".join(str(text).split()).replace("|", "\\|")


def add_module_row(path: Path, template: dict[str, str], values: dict) -> None:
    """Insert one row after the last row of the table `capability_map` reads.

    `template` maps a column header to a cell template using `{module}`, `{responsibility}` and `{deps}`; a column
    with no template stays empty. Values are flattened to one line and have `|` escaped, so no text can break the
    table. Line endings and everything outside the new line stay as they are.
    """
    lines = _read(path).splitlines(keepends=True)
    start = headers = None
    for i, line in enumerate(lines):
        if line.lstrip().startswith("|"):
            cells = _cells(line.rstrip("\r\n"))
            lowered = [c.lower() for c in cells]
            if "module id" in lowered and "depends on" in lowered:
                start, headers = i, cells
                break
    if start is None or headers is None:
        raise ValueError(f"{path} has no table with `Module id` and `Depends on` columns")
    last = start
    for j in range(start + 1, len(lines)):
        if not lines[j].lstrip().startswith("|"):
            break
        last = j
    id_col = [h.lower() for h in headers].index("module id")
    module = str(values["module"])
    for row in lines[start + 2 : last + 1]:
        cells = _cells(row.rstrip("\r\n"))
        if len(cells) > id_col and cells[id_col].strip("` ") == module:
            raise ValueError(f"module {module} is already in the table in {path.name}")
    deps = ", ".join(str(d) for d in values.get("deps") or []) or "\u2014"
    fill = {"module": module, "responsibility": str(values.get("responsibility") or ""), "deps": deps}
    by_header = {str(k).strip().lower(): str(v) for k, v in template.items()}
    cells = []
    for header in headers:
        cell = by_header.get(header.lower(), "")
        for name, value in fill.items():
            cell = cell.replace("{" + name + "}", _cell(value))
        cells.append(cell)
    eol = lines[start][len(lines[start].rstrip("\r\n")):] or "\n"
    row = "| " + " | ".join(cells) + " |"
    if lines[last].endswith(("\n", "\r")):
        lines.insert(last + 1, row + eol)
    else:  # the table is the last thing in a file with no final newline: keep it that way
        lines[last] += eol
        lines.insert(last + 1, row)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write("".join(lines))


def spec_modules(specs_dir: Path, spec_file: str) -> dict[str, Path]:
    """Module id -> spec file for every file in `specs_dir` whose name fits `spec_file` (`{module}` is the
    wildcard, `{{` and `}}` are literal braces, as `str.format` reads them)."""
    specs_dir = Path(specs_dir)
    if not specs_dir.is_dir():
        return {}
    paths = {path.name: path for path in sorted(specs_dir.iterdir())}
    return {module: paths[name] for module, name in spec_ids(paths, spec_file).items() if paths[name].is_file()}


def spec_ids(names: Iterable[str], spec_file: str) -> dict[str, str]:
    """`{id: name}` for each of `names` that fits `spec_file`, in the order given. Every fitting name is here, a
    non-slug id such as `Foo Bar` too: `is_module_id` says which ids are modules."""
    parts = [re.escape(p.replace("{{", "{").replace("}}", "}")) for p in spec_file.split("{module}")]
    pattern = re.compile(parts[0] + "(?P<module>.+)" + "(?P=module)".join(parts[1:]))
    found: dict[str, str] = {}
    for name in names:
        match = pattern.fullmatch(name)
        if match:
            found[match.group("module")] = name
    return found


def is_module_id(module: str, spec_file: str) -> bool:
    """Whether a spec file's id names a module: a lowercase slug, and under the bare `{module}.md` not one of the
    files a docs folder holds anyway (`NOT_MODULES`: `index`, `readme`, `template`, `changelog`)."""
    if MODULE_ID.fullmatch(module) is None:
        return False
    return not (spec_file == "{module}.md" and module in NOT_MODULES)


def read_header(path: Path, limit: int = HEADER_MAX) -> str:
    """At most `limit` bytes of the regular file at `path`, decoded as UTF-8 with bad bytes replaced. It never
    follows a symlink or waits on a pipe: either raises `OSError`, as an unreadable file does."""
    fd = platform_compat.open_nofollow(path, os.O_RDONLY, nonblock=True)
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise OSError(f"{path} is not a regular file")
        data = handle.read(limit)
    return data.decode("utf-8", errors="replace")


def spec_header(text: str) -> list[tuple[str, bool]]:
    """`(line, was_cut)` for each line of a spec before its first `## ` heading, leaving out fenced lines. Each line
    is cut to `LINE_MAX` characters; `was_cut` says it was longer."""
    lines = text.splitlines()
    fenced = _fence_flags(lines)
    out: list[tuple[str, bool]] = []
    for line, inside in zip(lines, fenced, strict=True):
        if inside:
            continue
        if line.startswith(_HEADER_END):
            break
        out.append((line[:LINE_MAX], len(line) > LINE_MAX))
    return out


def cut_lines(text: str, limit: int = LINE_MAX) -> str:
    """`text` with every line cut to `limit` characters: text from a git ref is untrusted, so no regex sees more."""
    return "\n".join(line[:limit] for line in text.splitlines())


def says_done(text: str, pattern: str) -> bool | None:
    """Whether a line of the spec's header (`spec_header`: before its first `## `, fences left out) matches `pattern`,
    case-insensitively. A line cut at `LINE_MAX` never counts: its end was not read. None when `pattern` does not
    compile."""
    try:
        rx = re.compile(pattern, re.IGNORECASE)
    except re.error:
        return None
    return any(rx.search(line) for line, was_cut in spec_header(text) if not was_cut)


_PLAN_SPEC = re.compile(r"^\s*(?:\*\*Spec:\*\*|\*\*Spec\*\*:|Spec:)(.*)$")
_LINK_TARGET = re.compile(r"\]\(([^()\s]+)\)")  # the target of a Markdown link `[text](target)`


def plan_spec(text: str) -> str | None:
    """The basename of the first path on a `**Spec:**` (or plain `Spec:`) line of the plan's header (before its
    first `### Task`, fences left out, each line cut to `LINE_MAX`), or None. A path is backticked or a Markdown
    link's target (its `#anchor` dropped); the one that starts first on the line counts."""
    lines = cut_lines(text).splitlines()
    for line, inside in zip(lines, _fence_flags(lines), strict=True):
        if inside:
            continue
        if _TASK_HEADING.match(line):
            break
        match = _PLAN_SPEC.match(line)
        if not match:
            continue
        found = [m for m in (_BACKTICKED.search(match.group(1)), _LINK_TARGET.search(match.group(1))) if m]
        if found:
            path = min(found, key=lambda m: m.start()).group(1).split("#", 1)[0].strip()
            return path.rsplit("/", 1)[-1] or None
    return None


def header_ends(text: str) -> bool:
    """Whether `text` holds the end of a spec's header: a `## ` heading outside a code fence. A header read cut at
    `HEADER_MAX` without one may go on past the cut, so its dependencies are not all known."""
    lines = text.splitlines()
    fenced = _fence_flags(lines)
    return any(not inside and line.startswith(_HEADER_END) for line, inside in zip(lines, fenced, strict=True))


def _dep_value(header: list[tuple[str, bool]], start: int, first: str) -> tuple[list[str], bool, int]:
    """The parts of one `Depends on:` value whose captured text is `first`: when that is empty or ends with `,`,
    the header lines after `start` that are bullets or carry on the comma list. Returns the parts, whether any
    line read was cut, and the index of the first line not read."""
    parts, cut, i = [first], False, start
    if first and not first.endswith(","):
        return parts, cut, i
    blank = False  # blank lines skipped after an empty value: past them only a bullet list carries it on
    while i < len(header):
        line, was_cut = header[i]
        if not line.strip() and parts == [""]:
            blank, i = True, i + 1
            continue
        if not line.strip() or SPEC_DEPENDS.match(line) or line.lstrip().startswith("#"):
            break
        bullet = _BULLET.match(line)
        if bullet:
            parts.append(bullet.group(1).strip())
        elif not blank and (not parts[-1] or parts[-1].endswith(",")):
            parts.append(line.strip())
        else:
            break
        cut = cut or was_cut
        i += 1
    return parts, cut, i


def _dep_id(dep: str) -> str:
    """One dependency as it is kept: backticks, `*` and `.` stripped from both ends, and `BAD_DEP` in place of
    text that is not printable ASCII of at most 80 characters, so raw repository text never reaches a terminal."""
    dep = dep.strip("`*. ")
    if not dep.isascii() or not dep.isprintable() or len(dep) > _DEP_MAX:
        return BAD_DEP
    return dep


def spec_deps(text: str) -> list[str]:
    """The modules a spec depends on, from every `Depends on:` line of its header (`spec_header`) and the bullets
    or comma list that follow one ending in `,` or nothing (bullets may come after a blank line). Only `none`,
    `none.` or `none (…)` (or the map's `—`) means none; every other id is kept in order, once, so an unknown one
    blocks. A value with no id at all is `BAD_DEP`, so a bare `Depends on:` blocks too. A cut line adds `CUT_DEP`."""
    header = spec_header(text)
    found: list[str] = []
    i = 0
    while i < len(header):
        line, was_cut = header[i]
        i += 1
        match = SPEC_DEPENDS.match(line)
        if match is None:
            continue
        parts, cut, i = _dep_value(header, i, match.group(1).strip())
        value = ", ".join(p for p in parts if p)
        ids = [] if NO_DEPS.match(value) else [d for d in (_dep_id(d) for d in deps_cell(value)) if d]
        if not ids and not NO_DEPS.match(value) and value.strip() not in _NONE_MARKS:
            ids = [BAD_DEP]
        if was_cut or cut:
            ids.append(CUT_DEP)
        found += ids
    return list(dict.fromkeys(found))


def spec_status(path: Path, approved_re: str, pending_re: str) -> Literal["approved", "pending", "unknown"]:
    """`approved` or `pending` by the last match in the file; within one line the later match wins."""
    approved, pending = re.compile(approved_re), re.compile(pending_re)
    status: Literal["approved", "pending", "unknown"] = "unknown"
    for line in _read(path).splitlines():
        last_approved = max((m.start() for m in approved.finditer(line)), default=-1)
        last_pending = max((m.start() for m in pending.finditer(line)), default=-1)
        if last_approved < 0 and last_pending < 0:
            continue
        status = "approved" if last_approved > last_pending else "pending"
    return status
