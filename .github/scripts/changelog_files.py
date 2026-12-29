"""The rules of `changelog.d/`, of a release and of a major bump (issue-311).

Pure: every function takes text, bytes or sets of paths. `policy_checks.py` and `release.py` do the git and file I/O.
Stdlib only.
"""
import ast
import re
import tomllib

DIR = "changelog.d/"
README = DIR + "README.md"
HEADINGS = ("Added", "Changed", "Fixed", "Removed")
MAX_BYTES = 64 * 1024
CHANGELOG, PYPROJECT, PACK = "CHANGELOG.md", "pyproject.toml", "agentflow/pack.py"
_NAME = re.compile(re.escape(DIR) + r"[a-z0-9-]{1,80}\.md")
_PYPROJECT_VERSION = re.compile(r'^(version\s*=\s*")([0-9.]+)(")', re.M)
_PACK_VERSION = re.compile(r'^(ENGINE_VERSION\s*=\s*")([0-9.]+)(")', re.M)
_VERSION_LINES = {PYPROJECT: _PYPROJECT_VERSION, PACK: _PACK_VERSION}
_SECTION = re.compile(r"^## \[([^\]\n]+)\]", re.M)


def entry_name_ok(path):
    return _NAME.fullmatch(path) is not None


def parse(data):
    """{heading: [bullet, ...]} of one changelog file's bytes; `ValueError` says what is wrong."""
    if len(data) > MAX_BYTES:
        raise ValueError(f"over {MAX_BYTES // 1024} KB")
    text = data.decode("utf-8")  # a UnicodeDecodeError is a ValueError
    if text.startswith("\ufeff"):
        raise ValueError("starts with a byte order mark: save it as UTF-8 without one")
    found, heading = {}, None
    for number, line in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        line = line.rstrip()
        if not line:
            continue
        if line.startswith("### ") and line[4:] in HEADINGS and line[4:] not in found:
            heading = line[4:]
            found[heading] = []
        elif heading and line.startswith("- ") and line[2:].strip():
            found[heading].append(line)
        elif heading and found[heading] and line[0] in " \t":
            found[heading][-1] += "\n" + line
        else:
            raise ValueError(f"line {number}: expected `- ` bullets under one of "
                             + ", ".join(f"`### {h}`" for h in HEADINGS) + ", each heading once")
    if not found or not all(found.values()):
        raise ValueError("needs at least one heading, and a bullet under each")
    return found


def render(version, date, entries):
    """The `CHANGELOG.md` section of a release, from parsed files in name order."""
    blocks = [f"## [{version}] - {date}\n"]
    for heading in HEADINGS:
        bullets = [b for entry in entries for b in entry.get(heading, [])]
        if bullets:
            blocks.append("\n".join([f"### {heading}", *bullets]) + "\n")
    return "\n".join(blocks)


def insert(changelog, section):
    """`changelog` with `section` below `## [Unreleased]`."""
    head, marker, rest = changelog.partition("## [Unreleased]\n")
    if not marker:
        raise ValueError("CHANGELOG.md has no `## [Unreleased]` line")
    return f"{head}{marker}\n{section}\n{rest.lstrip(chr(10))}"


def sections(changelog):
    """{name: its text} for each `## [name]` section; the text before the first one is under ""."""
    marks = list(_SECTION.finditer(changelog))
    found = {"": changelog[:marks[0].start() if marks else len(changelog)].rstrip()}
    for i, mark in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(changelog)
        name = mark.group(1)
        found[name] = found.get(name, "") + changelog[mark.start():end].rstrip()
    return found


def pyproject_version(text):
    """`[project] version` as a TOML reader sees it, or None: a `version =` line elsewhere doesn't count."""
    try:
        version = tomllib.loads(text or "").get("project", {}).get("version")
    except (tomllib.TOMLDecodeError, AttributeError, RecursionError):
        return None
    return version if isinstance(version, str) else None


def pack_version(text):
    """`ENGINE_VERSION` of `pack.py`, or None unless exactly one statement binds it, at the top level, to a string.
    The text is parsed, never run."""
    try:
        tree = ast.parse(text or "")
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    bound = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            bound += node.id == "ENGINE_VERSION" and not isinstance(node.ctx, ast.Load)
        elif isinstance(node, ast.alias):
            bound += (node.asname or node.name) == "ENGINE_VERSION"
    values = [n.value.value for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
              and [getattr(t, "id", None) for t in n.targets] == ["ENGINE_VERSION"]]
    return values[0] if bound == 1 and len(values) == 1 and isinstance(values[0], str) else None


def set_version(path, text, version):
    """`text` of one of the two version files with its version line set to `version`."""
    return _VERSION_LINES[path].sub(lambda m: m.group(1) + version + m.group(3), text, count=1)


def _parts(version):
    m = re.fullmatch(r"(\d{1,9})\.(\d{1,9})", version or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def next_minor(version):
    parts = _parts(version)
    return f"{parts[0]}.{parts[1] + 1}" if parts else None


def release_problems(changed, base_entries, head_entries, base, head):
    """Why a diff is not a release; [] when it is one. `base` and `head` map the three files to their text, and
    `base_entries` and `head_entries` each changelog file to its blob id. A file may survive, unchanged: one merged
    to `main` after the release branch was cut."""
    problems = []
    other = sorted(p for p in changed if p not in (CHANGELOG, PYPROJECT, PACK) and not p.startswith(DIR))
    if other:
        problems.append(f"it also changes {', '.join(other[:5])}")
    if not set(base_entries) - set(head_entries) or any(base_entries.get(p) != o for p, o in head_entries.items()):
        problems.append("it must delete changelog files, and add or edit none")
    version = pyproject_version(base.get(PYPROJECT))
    before, after = sections(base.get(CHANGELOG, "")), sections(head.get(CHANGELOG, ""))
    added = set(after) - set(before)
    dated = version in added and re.match(rf"## \[{re.escape(version)}\] - \d{{4}}-\d{{2}}-\d{{2}}\n", after[version])
    if added != {version} or not dated or any(after.get(name) != text for name, text in before.items()):
        problems.append(f"CHANGELOG.md must gain one dated section for {version} and change nothing else")
    target = next_minor(version)
    for path in (PYPROJECT, PACK):
        if target is None or head.get(path) != set_version(path, base.get(path, ""), target):
            problems.append(f"{path} must change its version to {target} and nothing else")
    return problems


def is_major_bump(base, head):
    """Both version files of `head` are the base's next major, `.0`."""
    parts = _parts(pyproject_version(base.get(PYPROJECT)))
    if parts is None:
        return False
    target = f"{parts[0] + 1}.0"
    return pyproject_version(head.get(PYPROJECT)) == target == pack_version(head.get(PACK))
