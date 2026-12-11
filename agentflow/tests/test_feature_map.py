"""The feature map (docs/feature-map.md) stays true to the code: checks F1 to F4.

The helpers take the texts, the parser and the tab lists as arguments, so each rule is
tested here on a synthetic map and a toy parser. The real-tree tests use the same helpers.
Imports only agentflow.flow (for build_parser) besides the stdlib and pytest; runs no command.
"""

import argparse
import re
from dataclasses import dataclass
from pathlib import Path

from agentflow.flow import build_parser

ROOT =Path(__file__).resolve().parents[2]

MAP = ROOT / "docs" / "feature-map.md"
ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,39}$")
SURFACES = ("Commands", "Dashboard", "Files", "GitHub")

MAP_NAME = "docs/feature-map.md"
HEADING_RE = re.compile(r"^### `([^`]+)`: (.+)$")
BULLET_RE = re.compile(r"^- \*\*(Commands|Dashboard|Files|GitHub|See it work|Code):\*\* ?(.*)$")
SPAN_RE = re.compile(r"`([^`\n]+(?:\n[^`\n]+)?)`")
LINK_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
TAB_TOKEN_RE = re.compile(r"^(tab|run-tab):[a-z0-9-]+$")
COMMAND_PREFIXES = ("agentflow ", "bin/agentflow ")
INVARIANT = 'Every operator-facing command has exactly one owner (CLAUDE.md, "Invariants")'


@dataclass(frozen=True)
class Feature:
    id: str  # the text in the heading's backticks, unchecked
    title: str
    line: int  # 1-based line of the ### heading
    bullets: dict[str, tuple[int, str]]  # "Commands" -> (line, text with its continuation lines joined by one space)


def _features(text: str) -> list[Feature]:
    """The features: only headings of the form ### `<id>`: <title>. A ##/### line ends one."""
    features: list[Feature] = []
    current: dict | None = None
    last: str | None = None  # the bullet kind that continuation lines extend

    def close() -> None:
        if current is not None:
            features.append(Feature(current["id"], current["title"], current["line"], current["bullets"]))

    for number, line in enumerate(text.splitlines(), 1):
        if re.match(r"^#{1,3} ", line):
            close()
            current, last = None, None
            heading = HEADING_RE.match(line)
            if heading:
                current = {"id": heading.group(1), "title": heading.group(2), "line": number, "bullets": {}}
            continue
        if current is None:
            continue
        bullet = BULLET_RE.match(line)
        if bullet:
            kind, body = bullet.group(1), bullet.group(2).strip()
            first_line, earlier = current["bullets"].get(kind, (number, ""))
            current["bullets"][kind] = (first_line, f"{earlier} {body}".strip())
            last = kind
        elif line.startswith("  ") and last is not None:
            first_line, earlier = current["bullets"][last]
            current["bullets"][last] = (first_line, f"{earlier} {line.strip()}".strip())
        else:
            last = None
    close()
    return features


def _bad_headings(text: str) -> list[str]:
    """F4 misses: ### lines that are not a feature heading."""
    return [
        f"{MAP_NAME} line {number} is a ### heading that isn't a feature: write it as ### `<id>`: <title>."
        for number, line in enumerate(text.splitlines(), 1)
        if line.startswith("### ") and not HEADING_RE.match(line)
    ]


def _spans(text: str) -> list[tuple[int, str]]:
    """Every backtick span (it may cross one newline), whitespace collapsed, with its start line."""
    return [
        (text.count("\n", 0, match.start()) + 1, " ".join(match.group(1).split()))
        for match in SPAN_RE.finditer(text)
    ]


def _subparsers(parser: argparse.ArgumentParser) -> argparse._SubParsersAction | None:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action
    return None


def _leaf_commands(parser: argparse.ArgumentParser) -> list[str]:
    """The command paths with no subcommand, depth first in parser order (aliases skipped)."""
    leaves: list[str] = []
    seen: set[int] = set()

    def walk(node: argparse.ArgumentParser, path: list[str]) -> None:
        sub = _subparsers(node)
        if sub is None:
            if path:
                leaves.append(" ".join(path))
            return
        for name, child in sub.choices.items():
            if id(child) in seen:
                continue
            seen.add(id(child))
            walk(child, [*path, name])

    walk(parser, [])
    return leaves


def _parse_command(span: str, parser: argparse.ArgumentParser) -> tuple[str, str | None]:
    """(command path, why it fails or None) for a span that starts with agentflow or bin/agentflow."""
    words = span.split()[1:]
    if words[:1] == ["-C"]:
        words = words[1:]
        if not words or words[0].startswith("-"):
            return "", "-C needs a path"
        words = words[1:]
    path: list[str] = []
    node = parser
    while True:
        sub = _subparsers(node)
        if sub is None:
            return " ".join(path), None
        prefix = "".join(f" {word}" for word in path)
        choices = ", ".join(sorted(sub.choices))
        if not words or words[0].startswith(("-", "<", "[")):
            return " ".join(path), f"`agentflow{prefix}` needs a subcommand (it has: {choices})"
        word = words.pop(0)
        if word not in sub.choices:
            return " ".join(path), f"`{word}` is not a command of `agentflow{prefix}` (it has: {choices})"
        node = sub.choices[word]
        path.append(word)


def _command_owners(features: list[Feature], parser: argparse.ArgumentParser) -> dict[str, list[str]]:
    """Leaf command path -> the ids of the features whose Commands line names it."""
    owners: dict[str, list[str]] = {}
    for feature in features:
        _, body = feature.bullets.get("Commands", (0, ""))
        for _, span in _spans(body):
            if not span.startswith(COMMAND_PREFIXES):
                continue
            path, why = _parse_command(span, parser)
            if why is None and path and feature.id not in owners.setdefault(path, []):
                owners[path].append(feature.id)
    return owners


def _unowned(path: str, owners: dict[str, list[str]]) -> str:
    """The F1 message for a command with no owner or with several."""
    found = sorted(set(owners.get(path, [])))
    if len(found) >= 2:
        names = ", ".join(f"`{name}`" for name in found)
        return (
            f"`agentflow {path}` is owned by {len(found)} features in {MAP_NAME}: {names}.\n"
            f"{INVARIANT}: keep it on one feature's **Commands:** line, "
            "and name it in the others' **See it work:** line if they need it."
        )
    hint = ""
    words = path.split()
    for size in range(len(words) - 1, 0, -1):
        prefix = " ".join(words[:size])
        siblings = sorted(other for other in owners if other != path and other.startswith(prefix + " "))
        if siblings:
            hint = f" (`{owners[siblings[0]][0]}` owns the other `{prefix}` commands)"
            break
    return (
        f"`agentflow {path}` is a command (flow.py's build_parser) that no feature in {MAP_NAME} owns.\n"
        f"{INVARIANT}: add it to the **Commands:** line of the feature it belongs to{hint}, or add a feature."
    )


def _owner_misses(features: list[Feature], parser: argparse.ArgumentParser) -> list[str]:
    """F1: every leaf command has exactly one owner."""
    owners = _command_owners(features, parser)
    return [_unowned(path, owners) for path in _leaf_commands(parser) if len(owners.get(path, [])) != 1]


def _command_misses(text: str, parser: argparse.ArgumentParser) -> list[str]:
    """F2: every agentflow span in the file parses."""
    misses = []
    for line, span in _spans(text):
        if not span.startswith(COMMAND_PREFIXES):
            continue
        _, why = _parse_command(span, parser)
        if why is not None:
            misses.append(
                f"`{span}` in {MAP_NAME} (line {line}) names no command: {why}.\n"
                "Every `agentflow ...` span must parse with flow.py's build_parser: "
                "write an existing command path, or remove the span."
            )
    return misses


def _header_tabs(html: str) -> list[str]:
    return re.findall(r'id="tab-([a-z0-9-]+)"', html)


def _run_tabs(js: str) -> list[str]:
    body = re.search(r"const RUN_TAB_LABEL\s*=\s*\{(.*?)\}", js, re.S)
    return re.findall(r"([A-Za-z_][\w-]*)\s*:", body.group(1)) if body else []


def _tab_misses(features: list[Feature], text: str, header: list[str], run: list[str]) -> list[str]:
    """F3: every tab has one owner on a Dashboard line, and every token names a tab."""
    lost = []
    if not header:
        lost.append(
            'Found no header tabs (id="tab-<id>" in dashboard.html): '
            "the reader in test_feature_map.py no longer matches the code. Update _header_tabs/_run_tabs."
        )
    if not run:
        lost.append(
            "Found no run-page tabs (const RUN_TAB_LABEL in run.js): "
            "the reader in test_feature_map.py no longer matches the code. Update _header_tabs/_run_tabs."
        )
    if lost:
        return lost
    owners: dict[str, list[str]] = {}
    for feature in features:
        _, body = feature.bullets.get("Dashboard", (0, ""))
        for _, span in _spans(body):
            if TAB_TOKEN_RE.match(span) and feature.id not in owners.setdefault(span, []):
                owners[span].append(feature.id)
    misses = []
    tabs = [("header", f"tab:{tab}", f'dashboard.html\'s id="tab-{tab}"') for tab in header]
    tabs += [("run-page", f"run-tab:{tab}", "run.js's RUN_TAB_LABEL") for tab in run]
    for kind, token, where in tabs:
        found = sorted(owners.get(token, []))
        if len(found) == 1:
            continue
        who = "no feature" if not found else f"{len(found)} features: " + ", ".join(f"`{name}`" for name in found)
        misses.append(
            f"The {kind} tab `{token}` ({where}) is owned by {who} in {MAP_NAME}.\n"
            'Every dashboard tab has exactly one owner (CLAUDE.md, "Invariants"): write its token after its '
            'visible label on one feature\'s **Dashboard:** line, for example "the Gates tab (`run-tab:gates`)".'
        )
    known = {token for _, token, _ in tabs}
    for line, span in _spans(text):
        if TAB_TOKEN_RE.match(span) and span not in known:
            misses.append(
                f"`{span}` in {MAP_NAME} (line {line}) names no tab: "
                f"the header tabs are {', '.join(header)} (dashboard.html) "
                f"and the run-page tabs are {', '.join(run)} (run.js's RUN_TAB_LABEL).\n"
                "Rename the token to an existing tab, or remove it."
            )
    return misses


def _link_problem(target: str, root: Path) -> tuple[str | None, bool]:
    """(what is wrong with a Code link or None, whether it points under agentflow/)."""
    outside = "which is not a relative path inside the repository"
    if "://" in target or target.startswith("/"):
        return outside, False
    try:
        resolved = (root / "docs" / target.split("#")[0]).resolve()
        base = root.resolve()
        if not resolved.is_relative_to(base):
            return outside, False
        under = resolved.is_relative_to(base / "agentflow")
        return (None if resolved.is_file() else "which is not a file in the repository"), under
    except (OSError, ValueError, RuntimeError):
        return outside, False


def _feature_misses(text: str, root: Path) -> list[str]:
    """F4: every feature is whole, and every Code link resolves inside the repository."""
    misses = _bad_headings(text)
    seen: dict[str, int] = {}
    for feature in _features(text):
        where = f"Feature `{feature.id}` ({MAP_NAME} line {feature.line})"

        def miss(problem: str, fix: str, where: str = where) -> None:
            misses.append(f"{where} {problem}.\n{fix}.")

        if not ID_RE.match(feature.id):
            miss(
                "has an id that doesn't match ^[a-z][a-z0-9-]{1,39}$",
                "An id is lowercase words joined by hyphens, and it never changes: rename the heading",
            )
        if feature.id in seen:
            miss(f"repeats the id of line {seen[feature.id]}", "Ids are unique: rename one of the two headings")
        seen.setdefault(feature.id, feature.line)
        if "See it work" not in feature.bullets:
            miss("has no **See it work:** line", "Every feature says how to see it work: add the line")
        if "Code" not in feature.bullets:
            miss("has no **Code:** line", "Every feature links the code that implements it: add the line")
        if not any(kind in feature.bullets for kind in SURFACES):
            miss(
                "has no surface line (Commands, Dashboard, Files or GitHub)",
                "Every feature has at least one surface line: add one",
            )
        if "Code" not in feature.bullets:
            continue
        under_agentflow = False
        for target in LINK_RE.findall(feature.bullets["Code"][1]):
            problem, under = _link_problem(target, root)
            under_agentflow = under_agentflow or under
            if problem:
                miss(
                    f"links {target}, {problem}",
                    "Code links are relative to docs/ and name a file that exists: fix the path or remove the link",
                )
        if not under_agentflow:
            miss(
                "has no Code link under agentflow/",
                "At least one Code link points to a file under agentflow/: add the file that implements it",
            )
    return misses


# ---- synthetic fixtures -----------------------------------------------------------------


def _toy_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agentflow")
    parser.add_argument("-C", metavar="PATH")
    top = parser.add_subparsers(dest="cmd", required=True)
    run = top.add_parser("run")
    run.add_argument("--dry-run", action="store_true")
    run.add_argument("lane")
    top.add_parser("status")
    graph = top.add_parser("graph")
    gsub = graph.add_subparsers(dest="graph_cmd", required=True)
    gsub.add_parser("build")
    gsub.add_parser("flow")
    diagram = gsub.add_parser("diagram")
    dsub = diagram.add_subparsers(dest="diagram_cmd", required=True)
    dsub.add_parser("trace")
    dsub.add_parser("flow")
    links = gsub.add_parser("links")
    lsub = links.add_subparsers(dest="links_cmd", required=True)
    lsub.add_parser("propose")
    lsub.add_parser("confirm")
    return parser


RUN_START_COMMANDS = "- **Commands:** `agentflow run`, `agentflow status`\n"
RUN_START_DASHBOARD = "- **Dashboard:** a Backlog card's Start (`tab:board`)\n"
RUN_START_SEE = "- **See it work:** `bin/agentflow -C <path> run feature --dry-run` prints each phase's commands.\n"
TOOLS_COMMANDS = (
    "- **Commands:** `agentflow graph build`, `agentflow graph flow`, "
    "`agentflow graph links propose`, `agentflow graph links confirm`\n"
)
TOOLS_DASHBOARD = "- **Dashboard:** the Gates tab (`run-tab:gates`)\n"
TOOLS_SEE = "- **See it work:** `bin/agentflow -C <path> graph build --json` lists the files it indexed.\n"
MAP_COMMANDS = "- **Commands:** `agentflow graph diagram trace`, `agentflow graph diagram flow`\n"
MAP_SEE = "- **See it work:** `bin/agentflow -C <path> graph diagram trace --json` prints the nodes.\n"
CODE = "- **Code:** [x.py](../agentflow/x.py)\n"


def _toy_map() -> str:
    return (
        "# Feature map\n\n"
        "A toy map.\n\n"
        "## Runs\n\n"
        "### `run-start`: Start a run\n"
        "Start a run.\n" + RUN_START_COMMANDS + RUN_START_DASHBOARD + RUN_START_SEE + CODE + "\n"
        "## Graph\n\n"
        "### `graph-tools`: Graph tools\n"
        "Index and follow.\n" + TOOLS_COMMANDS + TOOLS_DASHBOARD + TOOLS_SEE + CODE + "\n"
        "### `graph-map`: Graph map\n"
        "Draw it.\n" + MAP_COMMANDS + MAP_SEE + CODE
    )


def _toy_root(tmp_path: Path) -> Path:
    (tmp_path / "docs").mkdir()
    (tmp_path / "agentflow").mkdir()
    (tmp_path / "agentflow" / "x.py").write_text("x = 1\n")
    return tmp_path


def _line_of(text: str, needle: str) -> int:
    return text[: text.index(needle)].count("\n") + 1


def _all_misses(text: str, root: Path, header=("board",), run=("gates",)) -> list[str]:
    parser = _toy_parser()
    features = _features(text)
    return (
        _owner_misses(features, parser)
        + _command_misses(text, parser)
        + _tab_misses(features, text, list(header), list(run))
        + _feature_misses(text, root)
    )


# ---- the toy map -------------------------------------------------------------------------


def test_toy_map_passes(tmp_path):
    root = _toy_root(tmp_path)
    assert _all_misses(_toy_map(), root) == []


def test_leaf_commands_walks_nested_subparsers():
    assert _leaf_commands(_toy_parser()) == [
        "run",
        "status",
        "graph build",
        "graph flow",
        "graph diagram trace",
        "graph diagram flow",
        "graph links propose",
        "graph links confirm",
    ]


# ---- F1 ----------------------------------------------------------------------------------


def test_unowned_command_names_nearest_sibling_owner():
    text = _toy_map().replace(", `agentflow graph links confirm`", "")
    misses = _owner_misses(_features(text), _toy_parser())
    assert len(misses) == 1
    assert "`agentflow graph links confirm` is a command (flow.py's build_parser)" in misses[0]
    assert "no feature in docs/feature-map.md owns" in misses[0]
    assert "(`graph-tools` owns the other `graph links` commands)" in misses[0]


def test_unowned_command_hint_uses_the_longest_shared_prefix():
    text = _toy_map().replace(", `agentflow graph diagram flow`", "")
    misses = _owner_misses(_features(text), _toy_parser())
    assert len(misses) == 1
    assert "(`graph-map` owns the other `graph diagram` commands)" in misses[0]


def test_unowned_top_level_command_has_no_hint():
    text = _toy_map().replace(", `agentflow status`", "")
    misses = _owner_misses(_features(text), _toy_parser())
    assert len(misses) == 1
    assert "`agentflow status` is a command" in misses[0]
    assert "owns the other" not in misses[0]


def test_command_owned_twice_fails():
    text = _toy_map().replace(MAP_COMMANDS, MAP_COMMANDS.rstrip("\n") + ", `agentflow graph flow`\n")
    misses = _owner_misses(_features(text), _toy_parser())
    assert len(misses) == 1
    assert "`agentflow graph flow` is owned by 2 features in docs/feature-map.md: `graph-map`, `graph-tools`." in misses[0]


def test_same_feature_naming_a_command_twice_is_one_owner():
    text = _toy_map().replace(RUN_START_COMMANDS, RUN_START_COMMANDS.rstrip("\n") + ", `agentflow run`\n")
    assert _owner_misses(_features(text), _toy_parser()) == []


# ---- F2 ----------------------------------------------------------------------------------


def test_stale_command_fails():
    text = _toy_map().replace("commands.\n", "commands. Then `agentflow graph frobnicate`, `agentflow sync`.\n", 1)
    misses = _command_misses(text, _toy_parser())
    assert len(misses) == 2
    assert "`frobnicate` is not a command of `agentflow graph` (it has: build, diagram, flow, links)" in misses[0]
    assert f"(line {_line_of(text, 'frobnicate')})" in misses[0]
    assert "`agentflow graph frobnicate` in docs/feature-map.md" in misses[0]
    assert "`sync` is not a command of `agentflow` (it has: graph, run, status)" in misses[1]


def test_nested_subcommand_without_parent_fails():
    text = _toy_map().replace("commands.\n", "commands. See `agentflow diagram trace`.\n", 1)
    misses = _command_misses(text, _toy_parser())
    assert len(misses) == 1
    assert "`diagram` is not a command of `agentflow`" in misses[0]


def test_chdir_prefix_is_accepted():
    parser = _toy_parser()
    ok = _toy_map().replace("commands.\n", "commands. `bin/agentflow -C /tmp/x graph build --json`\n", 1)
    assert _command_misses(ok, parser) == []
    bare = _toy_map().replace("commands.\n", "commands. `agentflow -C`\n", 1)
    misses = _command_misses(bare, parser)
    assert len(misses) == 1
    assert "-C needs a path" in misses[0]
    flag = _toy_map().replace("commands.\n", "commands. `agentflow -C --json run`\n", 1)
    assert "-C needs a path" in _command_misses(flag, parser)[0]


def test_group_without_subcommand_fails():
    parser = _toy_parser()
    spans = "`agentflow graph`, `agentflow graph --json build`, `agentflow graph <x>`"
    text = _toy_map().replace("commands.\n", f"commands. {spans}\n", 1)
    misses = _command_misses(text, parser)
    assert len(misses) == 3
    for miss in misses:
        assert "`agentflow graph` needs a subcommand (it has: build, diagram, flow, links)" in miss
    # on a Commands line none of them owns `graph build`
    owned = _toy_map().replace("`agentflow graph build`", "`agentflow graph`, `agentflow graph --json build`")
    owners = _command_owners(_features(owned), parser)
    assert "graph build" not in owners
    assert "graph" not in owners
    assert any("`agentflow graph build` is a command" in m for m in _owner_misses(_features(owned), parser))


def test_span_across_line_break_is_checked():
    parser = _toy_parser()
    wrapped = _toy_map().replace(
        "`agentflow graph links confirm`\n", "`agentflow graph\n  links confirm`\n"
    )
    assert "graph\n  links" in wrapped
    assert _owner_misses(_features(wrapped), parser) == []
    assert _command_misses(wrapped, parser) == []
    stale = _toy_map().replace("prints each phase's commands.\n", "prints `agentflow graph\n  frobnicate`.\n")
    misses = _command_misses(stale, parser)
    assert len(misses) == 1
    assert "`agentflow graph frobnicate` in docs/feature-map.md" in misses[0]
    assert "`frobnicate` is not a command of `agentflow graph`" in misses[0]


# ---- F3 ----------------------------------------------------------------------------------


def test_stale_tab_token_fails():
    text = _toy_map().replace(TOOLS_DASHBOARD, TOOLS_DASHBOARD.rstrip("\n") + ", `run-tab:nope`\n")
    misses = _tab_misses(_features(text), text, ["board"], ["gates"])
    assert len(misses) == 1
    assert f"`run-tab:nope` in docs/feature-map.md (line {_line_of(text, 'run-tab:nope')}) names no tab" in misses[0]
    assert "the header tabs are board (dashboard.html)" in misses[0]
    assert "the run-page tabs are gates (run.js's RUN_TAB_LABEL)" in misses[0]


def test_tab_owned_twice_fails():
    text = _toy_map().replace(TOOLS_DASHBOARD, TOOLS_DASHBOARD.rstrip("\n") + ", the Board (`tab:board`)\n")
    misses = _tab_misses(_features(text), text, ["board"], ["gates"])
    assert len(misses) == 1
    assert "The header tab `tab:board`" in misses[0]
    assert "is owned by 2 features: `graph-tools`, `run-start` in docs/feature-map.md." in misses[0]


def test_unowned_tab_fails():
    text = _toy_map()
    misses = _tab_misses(_features(text), text, ["board", "graph"], ["gates"])
    assert len(misses) == 1
    assert "The header tab `tab:graph` (dashboard.html's id=\"tab-graph\") is owned by no feature" in misses[0]
    unowned_run = _tab_misses(_features(text), text, ["board"], ["gates", "files"])
    assert len(unowned_run) == 1
    assert "The run-page tab `run-tab:files` (run.js's RUN_TAB_LABEL) is owned by no feature" in unowned_run[0]


def test_token_outside_a_dashboard_line_does_not_own():
    text = _toy_map().replace(RUN_START_DASHBOARD, "")
    text = text.replace("commands.\n", "commands. Opens `tab:board`.\n", 1)
    misses = _tab_misses(_features(text), text, ["board"], ["gates"])
    assert len(misses) == 1
    assert "`tab:board`" in misses[0]
    assert "is owned by no feature" in misses[0]


def test_run_tabs_read_multiline_literal():
    js = 'const RUN_TAB_LABEL = {\n  overview: "Overview",\n  gates: "Gates",\n};\nconst other = {x: 1};'
    assert _run_tabs(js) == ["overview", "gates"]
    assert _run_tabs("const nothing = {};") == []


def test_header_tabs_read_ids():
    html = '<button id="tab-board" class="a">Board</button><button id="tab-graph-x">G</button><b id="other">'
    assert _header_tabs(html) == ["board", "graph-x"]
    assert _header_tabs("<p>none</p>") == []


def test_no_tabs_found_fails_loudly():
    text = _toy_map()
    features = _features(text)
    no_header = _tab_misses(features, text, [], ["gates"])
    assert len(no_header) == 1
    assert no_header[0].startswith("Found no header tabs")
    no_run = _tab_misses(features, text, ["board"], [])
    assert len(no_run) == 1
    assert no_run[0].startswith("Found no run-page tabs")


# ---- F4 ----------------------------------------------------------------------------------


def test_duplicate_id_fails(tmp_path):
    root = _toy_root(tmp_path)
    text = _toy_map().replace("### `graph-map`: Graph map", "### `run-start`: Again")
    first = _line_of(text, "### `run-start`")
    misses = _feature_misses(text, root)
    assert len(misses) == 1
    assert f"Feature `run-start` (docs/feature-map.md line {_line_of(text, 'Again')}) repeats the id of line {first}." in misses[0]


def test_bad_id_fails(tmp_path):
    root = _toy_root(tmp_path)
    text = _toy_map().replace("### `run-start`: Start a run", "### `Run_Start`: Start a run")
    misses = _feature_misses(text, root)
    assert len(misses) == 1
    assert "Feature `Run_Start`" in misses[0]
    assert "has an id that doesn't match ^[a-z][a-z0-9-]{1,39}$" in misses[0]


def test_heading_not_in_id_form_fails(tmp_path):
    root = _toy_root(tmp_path)
    text = _toy_map().replace("### `run-start`: Start a run", "### Run start")
    line = _line_of(text, "### Run start")
    misses = _feature_misses(text, root)
    assert len(misses) == 1
    assert f"docs/feature-map.md line {line} is a ### heading that isn't a feature: write it as ### `<id>`: <title>." in misses[0]
    # its bullets belong to nobody
    owners = _command_owners(_features(text), _toy_parser())
    assert "run" not in owners
    assert "status" not in owners
    unowned = _owner_misses(_features(text), _toy_parser())
    assert any("`agentflow run` is a command" in m for m in unowned)
    # a heading with a missing title or unquoted id is not a feature either
    for bad in ("### run-start: Start a run", "### `run-start` Start a run"):
        again = _toy_map().replace("### `run-start`: Start a run", bad)
        assert any("is a ### heading that isn't a feature" in m for m in _feature_misses(again, root))


def test_feature_without_see_it_work_fails(tmp_path):
    root = _toy_root(tmp_path)
    text = _toy_map().replace(RUN_START_SEE, "")
    misses = _feature_misses(text, root)
    assert len(misses) == 1
    assert "Feature `run-start`" in misses[0]
    assert "has no **See it work:** line" in misses[0]


def test_feature_without_code_line_fails(tmp_path):
    root = _toy_root(tmp_path)
    text = _toy_map().replace(MAP_SEE + CODE, MAP_SEE)
    misses = _feature_misses(text, root)
    assert len(misses) == 1
    assert "Feature `graph-map`" in misses[0]
    assert "has no **Code:** line" in misses[0]


def test_feature_without_surface_fails(tmp_path):
    root = _toy_root(tmp_path)
    text = _toy_map().replace(RUN_START_COMMANDS, "").replace(RUN_START_DASHBOARD, "")
    misses = _feature_misses(text, root)
    assert len(misses) == 1
    assert "Feature `run-start`" in misses[0]
    assert "has no surface line (Commands, Dashboard, Files or GitHub)" in misses[0]


def test_files_or_github_line_is_a_surface(tmp_path):
    root = _toy_root(tmp_path)
    for kind in ("Files", "GitHub"):
        text = _toy_map().replace(RUN_START_COMMANDS, "").replace(RUN_START_DASHBOARD, f"- **{kind}:** `backlog.yml`\n")
        assert _feature_misses(text, root) == []


def test_continuation_lines_join_into_the_bullet():
    text = _toy_map().replace(CODE, "- **Code:** [x.py](../agentflow/x.py),\n  [y.py](../agentflow/y.py)\n", 1)
    first = _features(text)[0]
    line, body = first.bullets["Code"]
    assert line == _line_of(text, "- **Code:**")
    assert body == "[x.py](../agentflow/x.py), [y.py](../agentflow/y.py)"
    assert first.id == "run-start"
    assert first.title == "Start a run"


def test_dead_code_link_fails(tmp_path):
    root = _toy_root(tmp_path)
    text = _toy_map().replace(
        "- **Code:** [x.py](../agentflow/x.py)\n\n### `graph-map`",
        "- **Code:** [x.py](../agentflow/x.py), [y.py](../agentflow/y.py)\n\n### `graph-map`",
    )
    misses = _feature_misses(text, root)
    assert len(misses) == 1
    assert "Feature `graph-tools`" in misses[0]
    assert "links ../agentflow/y.py, which is not a file in the repository" in misses[0]


def test_code_links_outside_agentflow_fail(tmp_path):
    root = _toy_root(tmp_path)
    (root / "README.md").write_text("hi\n")
    text = _toy_map().replace(MAP_SEE + CODE, MAP_SEE + "- **Code:** [r](../README.md)\n")
    misses = _feature_misses(text, root)
    assert len(misses) == 1
    assert "Feature `graph-map`" in misses[0]
    assert "has no Code link under agentflow/" in misses[0]


def test_code_link_outside_repo_or_directory_fails(tmp_path):
    root = _toy_root(tmp_path)
    links = "[a](../../etc/hosts), [b](../agentflow/), [c](http://example.com/x.py), [d](/etc/hosts)"
    text = _toy_map().replace(
        "- **Code:** [x.py](../agentflow/x.py)\n\n### `graph-map`",
        f"- **Code:** [x.py](../agentflow/x.py), {links}\n\n### `graph-map`",
    )
    misses = _feature_misses(text, root)
    assert len(misses) == 4
    assert "links ../../etc/hosts, which is not a relative path inside the repository" in misses[0]
    assert "links ../agentflow/, which is not a file in the repository" in misses[1]
    assert "links http://example.com/x.py, which is not a relative path inside the repository" in misses[2]
    assert "links /etc/hosts, which is not a relative path inside the repository" in misses[3]


def test_code_link_with_odd_bytes_is_a_miss_not_a_crash(tmp_path):
    root = _toy_root(tmp_path)
    text = _toy_map().replace(
        "- **Code:** [x.py](../agentflow/x.py)\n\n### `graph-map`",
        "- **Code:** [x.py](../agentflow/x.py), [n](../agentflow/a\x00b.py)\n\n### `graph-map`",
    )
    misses = _feature_misses(text, root)
    assert len(misses) == 1
    assert "Feature `graph-tools`" in misses[0]


def test_code_link_fragment_is_ignored(tmp_path):
    root = _toy_root(tmp_path)
    text = _toy_map().replace("[x.py](../agentflow/x.py)", "[x](../agentflow/x.py#L3)")
    assert _feature_misses(text, root) == []


def test_misses_are_collected_not_first_only(tmp_path):
    root = _toy_root(tmp_path)
    text = _toy_map().replace(
        "- **Code:** [x.py](../agentflow/x.py)\n\n### `graph-map`",
        "- **Code:** [x.py](../agentflow/x.py), [y.py](../agentflow/y.py), [z.py](../agentflow/z.py)\n\n### `graph-map`",
    )
    text = text.replace("commands.\n", "commands. Then `agentflow graph frobnicate`.\n", 1)
    assert len(_feature_misses(text, root)) == 2
    assert len(_command_misses(text, _toy_parser())) == 1


# ---- the real tree -----------------------------------------------------------------------


def _map_text() -> str:
    return MAP.read_text(encoding="utf-8")


def test_every_command_has_exactly_one_owner():
    parser = build_parser()
    assert len(_leaf_commands(parser)) >= 51  # the walk still sees flow.py's commands
    misses = _owner_misses(_features(_map_text()), parser)
    assert not misses, "\n\n".join(misses)


def test_every_command_the_map_names_exists():
    misses = _command_misses(_map_text(), build_parser())
    assert not misses, "\n\n".join(misses)


def test_every_tab_has_exactly_one_owner():
    text = _map_text()
    html = (ROOT / "agentflow" / "dashboard.html").read_text(encoding="utf-8")
    js = (ROOT / "agentflow" / "dashboard_ui" / "run.js").read_text(encoding="utf-8")
    misses = _tab_misses(_features(text), text, _header_tabs(html), _run_tabs(js))
    assert not misses, "\n\n".join(misses)


def test_every_feature_is_whole():
    misses = _feature_misses(_map_text(), ROOT)
    assert not misses, "\n\n".join(misses)
