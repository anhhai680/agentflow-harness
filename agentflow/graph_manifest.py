"""Dependency facts from a manifest: `pyproject.toml`, `requirements*.txt`, `package.json`, `*.csproj`,
`Directory.Packages.props`, `pom.xml`, `go.mod` or `build.gradle(.kts)`, as `graph_model.Facts`.

`extract` picks the parser by the file's name. `tomllib`, `json` and `graph_xml` (a capped `expat` reader that refuses a
DTD) read the data, and nothing in it is run, resolved, evaluated or fetched. It never raises: a file that does not
decode, parse or have the expected shape gives `empty("manifest", <reason>)`. A dependency whose name
`graph_model.module` (`graph_model.package_name` for NuGet and Maven, whose names may hold `:`) would refuse is dropped
and counted in a note, and the list is cut to `MAX_DEPS` with a note, so the facts are always accepted.

A Python name is normalised as PEP 503 does (lower case, each run of `-`, `_` and `.` as one `-`). Its `spec` is the version
part of the requirement: the extras and the environment marker are left out.

A URL in a `spec` loses its userinfo (`https://user:token@host/x` is kept as `https://host/x`), and a dependency
whose name holds `://` is dropped and counted (a Gradle coordinate with a `/` in its group or name is not read), so a
credential written in a manifest never reaches the store.

`extract` checks its own facts with `graph_model.check_facts` before it returns them, and gives
`empty("manifest", "manifest facts failed the check")` instead of facts the parent would refuse.

The worker process imports this module, so it uses the standard library and `graph_model` only.
"""

from __future__ import annotations

import json
import re
import tomllib

from agentflow import graph_xml
from agentflow.graph_model import (
    MAX_DEPS,
    MAX_LINKS,
    NAME_MAX,
    Dep,
    Facts,
    Link,
    check_facts,
    empty,
    module,
    package_name,
    specifier,
    text,
    to_json,
)

_REQUIREMENT = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*(.*)", re.DOTALL)
_USERINFO = re.compile(r"://[^/?#\s]*@")  # a URL's credentials: after `://`, up to the LAST `@` before any path, query or fragment
_LINE_CAP = 20_000  # characters kept of one continued requirements line; the rest is read and ignored
_SEPARATORS = re.compile(r"[-_.]+")
_SPEC_STARTS = ("<", ">", "=", "!", "~", "(", "@")
_LINE_MAX = 1_000  # characters of a `go.mod` or Gradle line that are read; the rest is ignored
# Each pattern is anchored at the line start, and each segment is a negated class that excludes its own delimiter,
# so no two quantifiers can claim the same character and a failed match costs time linear in the line.
_GO_MODULE = re.compile(r"module[ \t]+([^\s]+)")
_GO_BLOCK = re.compile(r"(require|replace|exclude|retract)[ \t]*\([ \t]*(?://.*)?$")
_GO_REQUIRE = re.compile(r"require[ \t]+([^\s]+)[ \t]+([^\s]+)")
_GO_ENTRY = re.compile(r"[ \t]*([^\s]+)[ \t]+([^\s]+)")
_GRADLE_CONFIGS = {
    "implementation": "runtime", "api": "runtime", "compileOnly": "optional", "runtimeOnly": "runtime", "annotationProcessor": "runtime",
    "kapt": "runtime", "testImplementation": "dev", "testCompileOnly": "dev", "testRuntimeOnly": "dev",
}
_GRADLE_CONFIG = re.compile(r"(" + "|".join(_GRADLE_CONFIGS) + r")(?![A-Za-z0-9_])")
_GRADLE_COORDINATE = re.compile(r"(?:[ \t]*\([ \t]*|[ \t]+)[\"']([^\"'\s:]+):([^\"'\s:]+)(?::([^\"'\s:]+))?")
_GRADLE_PROJECT = re.compile(r"(?:[ \t]*\([ \t]*|[ \t]+)project[ \t]*\([ \t]*(?:path[ \t]*[:=][ \t]*)?[\"'](:[^\"'\s]*)[\"']")
_GRADLE_PROJECT_SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
_NPM_GROUPS = (("dependencies", "runtime"), ("devDependencies", "dev"), ("optionalDependencies", "optional"), ("peerDependencies", "optional"))


def extract(path: str, data: bytes) -> Facts:
    """The dependencies a manifest declares. Pure; never raises.

    `path` picks the parser by its last segment (`pyproject.toml`, `package.json` or `requirements*.txt`) and is not read.
    """
    try:
        facts = _read(path, data)
        if check_facts(to_json(facts), "manifest", data.count(b"\n") + 1) is None:
            return empty("manifest", "manifest facts failed the check")
        return facts
    except Exception as exc:  # the contract is "never raises": whatever a parser bug throws is one note
        return empty("manifest", type(exc).__name__)


class _Deps:
    """The dependencies found so far, with the ones left out counted for one note."""

    def __init__(self, names=module) -> None:
        self.names = names  # `module` for PyPI and npm; `package_name` for NuGet and Maven
        self.rows: list[Dep] = []
        self.dropped = 0
        self.cut = False

    def add(self, name: str, spec: str, group: str) -> None:
        clean = self.names(name)
        if clean is None or "://" in clean:  # a URL is not a package name, and its userinfo may be a credential
            self.dropped += 1
        elif len(self.rows) >= MAX_DEPS:
            self.cut = True
        else:
            self.rows.append(Dep(clean, text(_USERINFO.sub("://", spec), NAME_MAX), group))

    def add_requirement(self, line: str, group: str) -> None:
        parsed = _requirement(line)
        if parsed is None:
            self.dropped += 1
        else:
            self.add(parsed[0], parsed[1], group)

    def notes(self) -> list[str]:
        out = []
        if self.dropped:
            chars = "[A-Za-z0-9_@./-]" if self.names is module else "[A-Za-z0-9_@./:-]"
            out.append(f"dropped {self.dropped} dependencies with names outside {chars} or that are not requirements")
        if self.cut:
            out.append(f"cut dependencies to {MAX_DEPS}")
        return out


def _package_name(raw: object, notes: list[str], names=module) -> str:
    if raw is None:
        return ""
    clean = names(raw)
    if clean is None:
        notes.append("dropped a package name outside " + ("[A-Za-z0-9_@./-]" if names is module else "[A-Za-z0-9_@./:-]"))
        return ""
    return clean


def _read(path: str, data: bytes) -> Facts:
    name = path.rsplit("/", 1)[-1]
    if name == "pyproject.toml":
        return _pyproject(data)
    if name == "package.json":
        return _package_json(data)
    if name.startswith("requirements") and name.endswith(".txt"):
        return _requirements(name, data)
    if name.endswith(".csproj"):
        return _csproj(name, data)
    if name == "Directory.Packages.props":
        return _packages_props(data)
    if name == "pom.xml":
        return _pom(data)
    if name == "go.mod":
        return _go_mod(data)
    if name in ("build.gradle", "build.gradle.kts"):
        return _gradle(path, data)
    return empty("manifest", "not a supported manifest file name")


# --- pyproject.toml ---


def _pyproject(data: bytes) -> Facts:
    try:
        doc = tomllib.loads(data.decode("utf-8-sig"))
    except (ValueError, RecursionError) as exc:  # a TOML error and a bad UTF-8 byte are both ValueErrors
        return empty("manifest", f"pyproject.toml cannot be read ({type(exc).__name__})")
    if "project" not in doc:
        return Facts(lang="manifest", ecosystem="pypi", notes=("pyproject.toml has no [project] table",))
    project = doc["project"]
    if not isinstance(project, dict):
        return empty("manifest", "[project] is not a table")
    runtime = project.get("dependencies", [])
    optional = project.get("optional-dependencies", {})
    if not isinstance(runtime, list):
        return empty("manifest", "[project] dependencies is not a list")
    if not isinstance(optional, dict) or not all(isinstance(group, list) for group in optional.values()):
        return empty("manifest", "[project.optional-dependencies] is not a table of lists")
    deps = _Deps()
    for group, entries in (("runtime", runtime), *(("optional", entries) for entries in optional.values())):
        for entry in entries:
            if isinstance(entry, str):
                deps.add_requirement(entry, group)
            else:
                deps.dropped += 1
    notes: list[str] = []
    raw_name = project.get("name")
    package = _package_name(_normalise(raw_name) if isinstance(raw_name, str) else None, notes)
    return Facts(lang="manifest", deps=tuple(deps.rows), package=package, ecosystem="pypi", notes=tuple(notes + deps.notes()))


def _normalise(name: str) -> str:
    return _SEPARATORS.sub("-", name.strip()).lower()


def _requirement(line: str) -> tuple[str, str] | None:
    """The normalised name and the version part of one PEP 508 requirement, or None when it is not one."""
    found = _REQUIREMENT.match(line.strip())
    if found is None:
        return None
    spec = " ".join(found.group(2).split(";", 1)[0].split()).split(" --", 1)[0].strip()
    if spec and not spec.startswith(_SPEC_STARTS):
        return None
    if spec.startswith("(") and spec.endswith(")"):
        spec = spec[1:-1].strip()
    return _normalise(found.group(1)), spec


# --- requirements*.txt ---


def _requirements(file_name: str, data: bytes) -> Facts:
    group = "dev" if "dev" in file_name or "test" in file_name else "runtime"
    deps = _Deps()
    for logical in _logical_lines(data.decode("utf-8-sig")):
        line = logical.split(" #", 1)[0].strip()
        if line and not line.startswith(("#", "-")):
            deps.add_requirement(line, group)
        if deps.cut:
            break
    return Facts(lang="manifest", deps=tuple(deps.rows), ecosystem="pypi", notes=tuple(deps.notes()))


def _logical_lines(content: str):
    """The lines of a requirements file with each `\\` continuation joined, as pip reads them.

    The pieces of one line are gathered in a list and kept only up to `_LINE_CAP` characters, so a file of
    continuation lines costs linear time. A continuation still open at the end of the file ends the line.
    """
    pieces: list[str] = []
    size = 0
    for raw in content.splitlines():
        piece = raw.replace("\t", " ")
        continued = piece.endswith("\\")
        if continued:
            piece = piece[:-1] + " "
        if size < _LINE_CAP:
            pieces.append(piece)
            size += len(piece)
        if not continued:
            yield "".join(pieces)
            pieces, size = [], 0
    if pieces:
        yield "".join(pieces)


# --- package.json ---


def _package_json(data: bytes) -> Facts:
    try:
        doc = json.loads(data.decode("utf-8-sig"))
    except (ValueError, RecursionError) as exc:
        return empty("manifest", f"package.json cannot be read ({type(exc).__name__})")
    if not isinstance(doc, dict):
        return empty("manifest", "package.json is not a JSON object")
    sections = [(doc.get(key), group, key) for key, group in _NPM_GROUPS if key in doc]
    for table, _group, key in sections:
        if not isinstance(table, dict):
            return empty("manifest", f"package.json {key} is not an object")
    deps = _Deps()
    for table, group, _key in sections:
        for name, spec in table.items():
            if isinstance(spec, str):
                deps.add(name, spec, group)
            else:
                deps.dropped += 1
    notes: list[str] = []
    raw_name = doc.get("name")
    package = _package_name(raw_name if isinstance(raw_name, str) else None, notes)
    return Facts(lang="manifest", deps=tuple(deps.rows), package=package, ecosystem="npm", notes=tuple(notes + deps.notes()))


# --- XML manifests: *.csproj, Directory.Packages.props, pom.xml ---


def _child(element: graph_xml.Element, name: str) -> graph_xml.Element | None:
    return next((c for c in element.children if c.name == name), None)


def _child_text(element: graph_xml.Element, name: str) -> str:
    found = _child(element, name)
    return found.text if found is not None else ""


def _descendants(root: graph_xml.Element):
    """Every element under `root`, in document order, walked with an explicit stack."""
    stack = list(reversed(root.children))
    while stack:
        element = stack.pop()
        yield element
        stack.extend(reversed(element.children))


def _attr_or_child(element: graph_xml.Element, name: str) -> str:
    """An MSBuild item's metadata: the attribute, else the child element of the same name, else empty."""
    return element.attrs[name].strip() if name in element.attrs else _child_text(element, name)


def _nuget_items(root: graph_xml.Element, kinds: dict[str, str], deps: _Deps) -> None:
    """Each `kinds` element (by name) with an `Include`, as a dependency in the group `kinds` maps it to.

    The `Version` is the attribute or the child element, as written (`$(Version)` stays); a `PrivateAssets` of
    `all` makes a `runtime` item `dev`. An item with no `Include` (an `Update`, say) is not a dependency.
    """
    for element in _descendants(root):
        group = kinds.get(element.name)
        if group is None or "Include" not in element.attrs:
            continue
        if group == "runtime" and _attr_or_child(element, "PrivateAssets").lower() == "all":
            group = "dev"
        deps.add(element.attrs["Include"].strip(), _attr_or_child(element, "Version"), group)


def _csproj(file_name: str, data: bytes) -> Facts:
    root = graph_xml.parse(data)
    if isinstance(root, str):
        return empty("manifest", root)
    notes: list[str] = []
    deps = _Deps(package_name)
    _nuget_items(root, {"PackageReference": "runtime"}, deps)
    links: list[Link] = []
    dropped_links = 0
    for element in _descendants(root):
        if element.name != "ProjectReference" or "Include" not in element.attrs:
            continue
        target = specifier(element.attrs["Include"].strip().replace("\\", "/"))
        if target is None:
            dropped_links += 1
        elif len(links) < MAX_LINKS:
            links.append(Link(target, element.line))
        else:
            dropped_links += 1
    if dropped_links:
        notes.append(f"dropped {dropped_links} project references that are not relative paths")
    stem = file_name[: -len(".csproj")]
    package = ""
    bad = False
    for candidate in (_first_text(root, "PackageId"), _first_text(root, "AssemblyName"), stem):
        if candidate:
            package = package_name(candidate) or ""
            if package:
                break
            bad = True
    if bad:
        notes.append("dropped a package name outside [A-Za-z0-9_@./:-]")
    return Facts(lang="manifest", deps=tuple(deps.rows), links=tuple(links), package=package, ecosystem="nuget", notes=tuple(notes + deps.notes()))


def _first_text(root: graph_xml.Element, name: str) -> str:
    return next((e.text for e in _descendants(root) if e.name == name and e.text), "")


def _packages_props(data: bytes) -> Facts:
    root = graph_xml.parse(data)
    if isinstance(root, str):
        return empty("manifest", root)
    deps = _Deps(package_name)
    for element in _descendants(root):
        group = {"PackageVersion": "runtime", "GlobalPackageReference": "dev"}.get(element.name)
        if group is not None and "Include" in element.attrs:
            deps.add(element.attrs["Include"].strip(), _attr_or_child(element, "Version"), group)
    return Facts(lang="manifest", deps=tuple(deps.rows), ecosystem="nuget", notes=tuple(deps.notes()))


def _pom(data: bytes) -> Facts:
    root = graph_xml.parse(data)
    if isinstance(root, str):
        return empty("manifest", root)
    if root.name != "project":
        return empty("manifest", "pom.xml has no project element")
    notes: list[str] = []
    parent = _child(root, "parent")
    group_id = _child_text(root, "groupId") or (_child_text(parent, "groupId") if parent is not None else "")
    artifact_id = _child_text(root, "artifactId")
    package = ""
    if group_id and artifact_id:
        package = _package_name(f"{group_id}:{artifact_id}", notes, package_name)
    else:
        notes.append("pom.xml has no groupId and artifactId to name the package")
    deps = _Deps(package_name)
    listed = _child(root, "dependencies")  # never <dependencyManagement> or <build><plugins>
    for dep in listed.children if listed is not None else ():
        if dep.name != "dependency":
            continue
        scope = _child_text(dep, "scope").lower()
        if scope == "test":
            group = "dev"
        elif scope == "provided" or _child_text(dep, "optional").lower() == "true":
            group = "optional"
        else:
            group = "runtime"
        group_part, artifact_part = _child_text(dep, "groupId"), _child_text(dep, "artifactId")
        if group_part and artifact_part:
            deps.add(f"{group_part}:{artifact_part}", _child_text(dep, "version"), group)
        else:
            deps.dropped += 1
    return Facts(lang="manifest", deps=tuple(deps.rows), package=package, ecosystem="maven", notes=tuple(notes + deps.notes()))


# --- go.mod ---


def _go_mod(data: bytes) -> Facts:
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return empty("manifest", "go.mod is not UTF-8")
    notes: list[str] = []
    package = ""
    deps = _Deps()
    block = ""  # the directive of the `( ... )` block the line is in
    for raw in content.split("\n"):  # `check_facts` counts `\n` only, so a line number never passes it
        line = raw[:_LINE_MAX].strip()
        if not line or line.startswith("//"):
            continue
        if block:
            if line.startswith(")"):
                block = ""
            elif block == "require" and (found := _GO_ENTRY.match(line)):
                deps.add(_go_unquote(found.group(1)), found.group(2), _go_group(line[found.end() :]))
            continue
        if opened := _GO_BLOCK.match(line):
            block = opened.group(1)
        elif found := _GO_REQUIRE.match(line):
            deps.add(_go_unquote(found.group(1)), found.group(2), _go_group(line[found.end() :]))
        elif (found := _GO_MODULE.match(line)) and not package:
            package = _package_name(_go_unquote(found.group(1)), notes)
        if deps.cut:
            break
    return Facts(lang="manifest", deps=tuple(deps.rows), package=package, ecosystem="go", notes=tuple(notes + deps.notes()))


def _go_unquote(path: str) -> str:
    return path[1:-1] if len(path) >= 2 and path[0] == path[-1] and path[0] in "\"`" else path


def _go_group(rest: str) -> str:
    comment = rest.partition("//")[2].strip()
    return "optional" if comment == "indirect" or comment.startswith("indirect;") else "runtime"


# --- build.gradle and build.gradle.kts ---


def _gradle(path: str, data: bytes) -> Facts:
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return empty("manifest", "gradle file is not UTF-8")
    up = "../" * path.count("/")  # from this file's folder to the repository root
    deps = _Deps(package_name)
    links: list[Link] = []
    unread = 0
    for number, raw in enumerate(content.split("\n"), 1):
        line = raw[:_LINE_MAX].lstrip()
        config = _GRADLE_CONFIG.match(line)
        if config is None:
            continue
        rest = line[config.end() :]
        coordinate = _GRADLE_COORDINATE.match(rest)
        if coordinate is not None and "/" not in coordinate.group(1) + coordinate.group(2):  # never a URL
            deps.add(f"{coordinate.group(1)}:{coordinate.group(2)}", coordinate.group(3) or "", _GRADLE_CONFIGS[config.group(1)])
            continue
        project = _GRADLE_PROJECT.match(rest)
        segments = project.group(1)[1:].split(":") if project is not None else []
        if segments and all(_GRADLE_PROJECT_SEGMENT.fullmatch(part) and ".." not in part for part in segments):
            folder = "/".join(segments)
            for build_file in ("build.gradle", "build.gradle.kts"):
                target = specifier(f"{up}{folder}/{build_file}")
                if target is not None and len(links) < MAX_LINKS:
                    links.append(Link(target, number))
            continue
        unread += 1
    notes = deps.notes()
    if unread:
        notes.append(f"{unread} dependency lines not read (variables, catalogs or plugins)")
    return Facts(lang="manifest", deps=tuple(deps.rows), links=tuple(links), ecosystem="maven", notes=tuple(notes))
