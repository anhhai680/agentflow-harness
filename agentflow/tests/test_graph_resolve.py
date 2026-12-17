"""graph_resolve: stored facts into nodes and edges, and the keys a file provides and wants."""

from __future__ import annotations

import pytest

from agentflow import graph_markdown, graph_openapi, graph_proto, graph_python
from agentflow.graph_manifest import extract as extract_manifest
from agentflow.graph_http import HTTP_CANDIDATES, ROUTES_PER_CALL
from agentflow.graph_model import Call, Def, Facts, Import, Link, Ref, Route, Section
from agentflow.graph_resolve import file_node, provided, resolve, wanted
from agentflow.graph_resolve_script import npm_package

FILES = {
    "pkg/__init__.py": b"",
    "pkg/cap.py": b'"""Run cap."""\nfrom .slots import lease\nfrom pkg import util\ndef hold():\n    return lease() and util.now()\n',
    "pkg/slots.py": b"def lease(): ...\n",
    "pkg/util.py": b"def now(): ...\n",
    "tests/test_cap.py": b"from pkg.cap import hold\ndef test_hold(): assert hold()\n",
    "other/util.py": b"def now(): ...\n",
    "docs/a.md": b"# A\nSee [cap](../pkg/cap.py) and [gone](missing.md).\n",
}


def _extract(path: str, data: bytes) -> Facts:
    if path.endswith(".py"):
        return graph_python.extract(path, data)
    return graph_markdown.extract(path, data)


class Idx:
    def __init__(self, facts: dict[str, Facts], unparsed: tuple[str, ...] = ()) -> None:
        self._facts = facts
        self._keys: dict[str, set[str]] = {}
        for path, f in facts.items():
            for key in provided(path, f):
                self._keys.setdefault(key, set()).add(path)
        for path in unparsed:
            self._keys.setdefault(f"path:{path}", set()).add(path)

    def providers(self, key: str) -> list[str]:
        return sorted(self._keys.get(key, ()))

    def facts(self, path: str) -> Facts | None:
        return self._facts.get(path)


F = {p: _extract(p, b) for p, b in FILES.items()}
IDX = Idx(F)


def _tail(node_id: str) -> str:
    return node_id.split(":", 2)[2]


def _edges(path: str, facts: Facts, index: Idx = IDX) -> set[tuple[str, str, str, str]]:
    _, edges = resolve("r", path, facts, index)
    return {(e.kind, _tail(e.src), _tail(e.dst), e.confidence) for e in edges}


def _py(imports=(), defs=(), refs=()) -> Facts:
    return Facts(lang="python", imports=tuple(imports), defs=tuple(defs), refs=tuple(refs))


def _ts(imports=(), defs=(), refs=()) -> Facts:
    return Facts(lang="typescript", imports=tuple(imports), defs=tuple(defs), refs=tuple(refs))


def _def(name: str, line: int = 1) -> Def:
    return Def(name, "function", line, line, f"def {name}()", "", True)


def test_keys():
    assert provided("pkg/cap.py", F["pkg/cap.py"]) == {"path:pkg/cap.py", "py:cap", "py:pkg.cap"}
    assert {"path:pkg/slots.py", "path:pkg/slots/__init__.py", "py:pkg.util", "py:pkg"} <= wanted("pkg/cap.py", F["pkg/cap.py"])


def test_a_package_init_provides_the_package_names():
    assert provided("a/b/__init__.py", F["pkg/__init__.py"]) == {"path:a/b/__init__.py", "py:b", "py:a.b"}
    assert provided("__init__.py", F["pkg/__init__.py"]) == {"path:__init__.py"}


def test_a_directory_that_is_not_an_identifier_ends_the_module_names():
    assert provided("my-dir/pkg/mod.py", _py()) == {"path:my-dir/pkg/mod.py", "py:mod", "py:pkg.mod"}


def test_a_manifest_provides_its_package():
    facts = extract_manifest("pyproject.toml", b'[project]\nname = "demo"\ndependencies = ["requests>=2"]\n')
    assert provided("pyproject.toml", facts) == {"path:pyproject.toml", "pkg:pypi/demo"}


def test_a_listed_unparsed_file_provides_its_path():
    assert provided("x.bin", None) == {"path:x.bin"}


def test_edges():
    nodes, edges = resolve("r", "pkg/cap.py", F["pkg/cap.py"], IDX)
    e = {(x.kind, _tail(x.src), _tail(x.dst), x.confidence) for x in edges}
    assert ("imports", "pkg/cap.py#", "pkg/slots.py#", "exact") in e
    assert ("imports", "pkg/cap.py#", "pkg/util.py#", "exact") in e
    assert ("imports", "pkg/cap.py#", "pkg/__init__.py#", "exact") not in e
    assert ("references", "pkg/cap.py#hold", "pkg/slots.py#lease", "heuristic") in e
    assert ("references", "pkg/cap.py#hold", "pkg/util.py#now", "heuristic") in e
    assert ("contains", "pkg/cap.py#", "pkg/cap.py#hold", "exact") in e
    assert next(n for n in nodes if n.kind == "file").text == "Run cap."
    assert {n.kind for n in nodes} == {"file", "symbol"}


def test_tests_and_mentions():
    _, edges = resolve("r", "tests/test_cap.py", F["tests/test_cap.py"], IDX)
    assert ("tests", "heuristic") in {(x.kind, x.confidence) for x in edges if x.dst.endswith("pkg/cap.py#")}
    _, edges = resolve("r", "docs/a.md", F["docs/a.md"], IDX)
    assert [_tail(x.dst) for x in edges if x.kind == "mentions"] == ["pkg/cap.py#"]


def test_a_test_does_not_test_a_test():
    files = {"tests/test_a.py": _py([Import("helpers", "", "helpers", 0, 1)]), "tests/helpers.py": _py()}
    assert not {k for k, *_ in _edges("tests/test_a.py", files["tests/test_a.py"], Idx(files))} & {"tests"}


def test_two_providers_at_equal_distance_give_no_edge():
    files = {"a/util.py": _py(), "b/util.py": _py(), "c/x.py": _py([Import("util", "", "util", 0, 1)])}
    assert not [e for e in _edges("c/x.py", files["c/x.py"], Idx(files)) if e[0] == "imports"]


def test_the_nearer_provider_wins():
    files = {"a/b/util.py": _py(), "a/c/util.py": _py(), "z/util.py": _py(), "a/b/x.py": _py([Import("util", "", "util", 0, 1)])}
    imports = [e for e in _edges("a/b/x.py", files["a/b/x.py"], Idx(files)) if e[0] == "imports"]
    assert imports == [("imports", "a/b/x.py#", "a/b/util.py#", "exact")]


def test_a_file_does_not_import_itself():
    files = {"a/util.py": _py([Import("util", "", "util", 0, 1)]), "b/util.py": _py()}
    assert [e for e in _edges("a/util.py", files["a/util.py"], Idx(files)) if e[0] == "imports"] == [
        ("imports", "a/util.py#", "b/util.py#", "exact")
    ]


def test_from_import_of_a_name_goes_to_the_package_when_there_is_no_submodule():
    files = {"pkg/__init__.py": _py(defs=[_def("thing")]), "x.py": _py([Import("pkg", "thing", "thing", 0, 1)], refs=[Ref("thing", 2, "")])}
    e = _edges("x.py", files["x.py"], Idx(files))
    assert ("imports", "x.py#", "pkg/__init__.py#", "exact") in e
    assert ("references", "x.py#", "pkg/__init__.py#thing", "heuristic") in e
    assert len([x for x in e if x[0] == "imports"]) == 1


def test_from_import_of_a_submodule_goes_to_the_submodule_only():
    files = {"pkg/__init__.py": _py(), "pkg/sub.py": _py(defs=[_def("go")]), "x.py": _py([Import("pkg", "sub", "sub", 0, 1)], refs=[Ref("sub.go", 2, "")])}
    e = _edges("x.py", files["x.py"], Idx(files))
    assert {x[2] for x in e if x[0] == "imports"} == {"pkg/sub.py#"}
    assert ("references", "x.py#", "pkg/sub.py#go", "heuristic") in e


def test_import_a_dotted_module_takes_the_most_specific_provider():
    files = {"os/__init__.py": _py(), "os/path.py": _py(defs=[_def("join")]), "x.py": _py([Import("os.path", "", "os", 0, 1)], refs=[Ref("os.path.join", 2, "")])}
    facts = files["x.py"]
    assert {"py:os.path", "py:os"} <= wanted("x.py", facts)
    e = _edges("x.py", facts, Idx(files))
    assert {x[2] for x in e if x[0] == "imports"} == {"os/path.py#"}
    assert ("references", "x.py#", "os/path.py#join", "heuristic") in e
    only_top = {"os/__init__.py": _py(), "x.py": facts}
    assert {x[2] for x in _edges("x.py", facts, Idx(only_top)) if x[0] == "imports"} == {"os/__init__.py#"}


def test_longest_definition_name_first():
    files = {
        "m.py": _py(defs=[_def("Cap"), _def("Cap.hold", 2)]),
        "x.py": _py([Import("m", "Cap", "Cap", 0, 1)], defs=[_def("run")], refs=[Ref("Cap.hold", 3, "run"), Ref("Cap", 4, "run")]),
    }
    e = _edges("x.py", files["x.py"], Idx(files))
    assert ("references", "x.py#run", "m.py#Cap.hold", "heuristic") in e
    assert ("references", "x.py#run", "m.py#Cap", "heuristic") in e


def test_a_ref_to_a_definition_of_the_same_file():
    facts = _py(defs=[_def("a"), _def("b", 5)], refs=[Ref("a", 6, "b")])
    assert ("references", "m.py#b", "m.py#a", "heuristic") in _edges("m.py", facts, Idx({"m.py": facts}))


def test_a_recursive_ref_is_no_edge():
    facts = _py(defs=[_def("a")], refs=[Ref("a", 2, "a")])
    assert not [e for e in _edges("m.py", facts, Idx({"m.py": facts})) if e[0] == "references"]


def test_relative_imports_climb_the_directories():
    files = {"a/b/c.py": _py([Import("x", "", "x", 2, 1)]), "a/x.py": _py()}
    facts = files["a/b/c.py"]
    assert "path:a/x.py" in wanted("a/b/c.py", facts)
    assert ("imports", "a/b/c.py#", "a/x.py#", "exact") in _edges("a/b/c.py", facts, Idx(files))


def test_a_relative_import_from_the_package_itself():
    files = {"a/__init__.py": _py(), "a/c.py": _py([Import("", "", "", 1, 1)]), "a/d.py": _py([Import("", "d", "d", 1, 1)])}
    assert wanted("a/c.py", files["a/c.py"]) == {"path:a/__init__.py"}
    assert ("imports", "a/c.py#", "a/__init__.py#", "exact") in _edges("a/c.py", files["a/c.py"], Idx(files))
    assert "path:a/d.py" in wanted("a/d.py", files["a/d.py"])


@pytest.mark.parametrize("level", [3, 4, 10**30])
def test_a_level_past_the_root_wants_nothing(level):
    facts = _py([Import("x", "y", "y", level, 1)])
    assert wanted("a/c.py", facts) == frozenset()
    nodes, edges = resolve("r", "a/c.py", facts, Idx({"a/c.py": facts}))
    assert [e for e in edges if e.kind == "imports"] == []
    assert len(nodes) == 1


def test_a_relative_module_that_is_not_names_wants_nothing():
    assert wanted("a/c.py", _py([Import("x..y", "", "", 1, 1)])) == frozenset()
    assert wanted("a/c.py", _py([Import("x/y", "", "", 1, 1)])) == frozenset()


@pytest.mark.parametrize("module", ["/x", "a//b", "a/./b", "-", ".", "a..b"])
def test_odd_module_names_are_opaque_strings(module):
    facts = _py([Import(module, "n", "n", 0, 1), Import(module, "", "m", 0, 2)])
    assert all(key.startswith("py:") for key in wanted("a/c.py", facts))
    resolve("r", "a/c.py", facts, Idx({"a/c.py": facts}))


def test_script_imports():
    files = {
        "api/client.ts": _ts(defs=[_def("get")]),
        "helper.ts": _ts(defs=[_def("help")]),
        "lib/index.ts": _ts(defs=[_def("lib")]),
        "src/main.ts": _ts(
            [Import("../api/client", "get", "fetch", 0, 1), Import("../helper.js", "", "", 0, 2), Import("../lib", "*", "lib", 0, 3), Import("react", "x", "x", 0, 4)],
            refs=[Ref("fetch", 5, ""), Ref("lib.lib", 6, "")],
        ),
    }
    facts = files["src/main.ts"]
    w = wanted("src/main.ts", facts)
    assert {"path:api/client.ts", "path:helper.ts", "path:helper.tsx", "path:lib/index.js"} <= w
    assert not [k for k in w if "react" in k and k.startswith("path:")]
    assert "pkg:npm/react" in w
    e = _edges("src/main.ts", facts, Idx(files))
    assert {x[2] for x in e if x[0] == "imports"} == {"api/client.ts#", "helper.ts#", "lib/index.ts#"}
    assert ("references", "src/main.ts#", "api/client.ts#get", "heuristic") in e
    assert ("references", "src/main.ts#", "lib/index.ts#lib", "heuristic") in e


def test_the_spec_example_paths():
    files = {"api/client.ts": _ts(), "helper.ts": _ts(), "x.ts": _ts([Import("./api/client", "", "", 0, 1), Import("./helper.js", "", "", 0, 2)])}
    e = _edges("x.ts", files["x.ts"], Idx(files))
    assert {x[2] for x in e if x[0] == "imports"} == {"api/client.ts#", "helper.ts#"}


def test_binding_less_and_default_imports_still_import_and_bind_nothing():
    files = {"side.ts": _ts(defs=[_def("x")]), "m.ts": _ts(defs=[_def("x")]), "a.ts": _ts([Import("./side", "", "", 0, 1), Import("./m", "default", "x", 0, 2)], refs=[Ref("x", 3, "")])}
    e = _edges("a.ts", files["a.ts"], Idx(files))
    assert {x[2] for x in e if x[0] == "imports"} == {"side.ts#", "m.ts#"}
    assert not [x for x in e if x[0] == "references"]


def test_a_specifier_climbing_past_the_root_wants_nothing():
    assert wanted("a.ts", _ts([Import("../x", "", "", 0, 1)])) == frozenset()
    assert wanted("a/b.ts", _ts([Import("../../x", "", "", 0, 1)])) == frozenset()
    assert wanted("a/b.ts", _ts([Import("./..", "", "", 0, 1)])) == {"path:index.ts", "path:index.tsx", "path:index.js"}


def test_a_root_specifier_dot_wants_the_index_files():
    assert wanted("a.ts", _ts([Import(".", "", "", 0, 1)])) == {"path:index.ts", "path:index.tsx", "path:index.js"}


def test_a_link_out_of_the_repository_wants_nothing():
    facts = Facts(lang="markdown", links=(Link("../../outside.md", 1),))
    assert wanted("docs/a.md", facts) == frozenset()
    assert wanted("docs/a.md", Facts(lang="markdown", links=(Link("../b.md", 1),))) == {"path:b.md"}


def test_markdown_nodes_and_edges():
    facts = Facts(
        lang="markdown",
        doc="A",
        sections=(
            Section("A", 1, 1, 5, "section", "intro"),
            Section("Use x", 2, 2, 3, "decision", "because"),
            Section("A", 2, 4, 5, "section", "again"),
        ),
        links=(Link("b.md", 2),),
    )
    other = Facts(lang="markdown", doc="B")
    nodes, edges = resolve("r", "docs/a.md", facts, Idx({"docs/a.md": facts, "docs/b.md": other}))
    by_id = {n.id: n for n in nodes}
    assert by_id["r:doc:docs/a.md#"].trust == "human" and by_id["r:doc:docs/a.md#"].text == "A"
    assert by_id["r:decision:docs/a.md#Use x"].trust == "human"
    assert by_id["r:section:docs/a.md#A"].text == "intro"
    assert by_id["r:section:docs/a.md#A:4"].text == "again"
    assert {(e.kind, e.dst) for e in edges if e.kind == "mentions"} == {("mentions", "r:doc:docs/b.md#")}
    assert len([e for e in edges if e.kind == "contains"]) == 3


def test_a_link_to_an_unparsed_file_is_a_file_node():
    facts = Facts(lang="markdown", links=(Link("x.bin", 1),))
    _, edges = resolve("r", "a.md", facts, Idx({"a.md": facts}, unparsed=("x.bin",)))
    assert [e.dst for e in edges] == ["r:file:x.bin#"]


def test_manifest_nodes_and_edges():
    facts = extract_manifest("pyproject.toml", b'[project]\nname = "demo"\ndependencies = ["requests>=2", "rich"]\n')
    nodes, edges = resolve("r", "pyproject.toml", facts, Idx({"pyproject.toml": facts}))
    assert {(n.kind, n.name) for n in nodes} == {
        ("file", "pyproject.toml"), ("package", "demo"), ("provides", "pkg:pypi/demo"), ("needs", "pkg:pypi/requests"), ("needs", "pkg:pypi/rich"),
    }
    assert {(e.kind, e.src, e.confidence) for e in edges} == {("depends_on", "r:package:pyproject.toml#demo", "exact")}
    assert len(edges) == 2


def test_an_unnamed_manifest_depends_from_its_file():
    facts = extract_manifest("requirements.txt", b"requests\n")
    _, edges = resolve("r", "requirements.txt", facts, Idx({"requirements.txt": facts}))
    assert [(e.src, e.dst) for e in edges] == [("r:file:requirements.txt#", "r:needs:requirements.txt#pkg:pypi/requests")]


def test_duplicate_definitions_give_one_node_the_first():
    facts = _py(defs=[Def("f", "function", 9, 9, "def f(b)", "", True), Def("f", "function", 3, 3, "def f(a)", "", True)])
    nodes, edges = resolve("r", "m.py", facts, Idx({"m.py": facts}))
    symbols = [n for n in nodes if n.kind == "symbol"]
    assert [(n.line, n.signature) for n in symbols] == [(3, "def f(a)")]
    assert len([e for e in edges if e.kind == "contains"]) == 1


def test_edges_are_unique_per_src_dst_kind():
    files = {"m.py": _py(defs=[_def("f")]), "x.py": _py([Import("m", "f", "f", 0, 1), Import("m", "f", "g", 0, 2)], refs=[Ref("f", 3, ""), Ref("g", 4, "")])}
    _, edges = resolve("r", "x.py", files["x.py"], Idx(files))
    keys = [(e.src, e.dst, e.kind) for e in edges]
    assert len(keys) == len(set(keys))
    assert len([e for e in edges if e.kind == "imports"]) == 1


def test_every_edge_has_the_path_as_origin_and_the_result_is_deterministic():
    for path in ("pkg/cap.py", "tests/test_cap.py", "docs/a.md"):
        first = resolve("r", path, F[path], IDX)
        assert all(e.origin == path for e in first[1])
        assert first == resolve("r", path, F[path], IDX)
        assert first[0] == sorted(first[0], key=lambda n: n.id)


def test_a_binding_less_ref_scope_that_is_unknown_hangs_from_the_file():
    files = {"m.py": _py(defs=[_def("f")]), "x.py": _py([Import("m", "f", "f", 0, 1)], refs=[Ref("f", 2, "ghost")])}
    assert ("references", "x.py#", "m.py#f", "heuristic") in _edges("x.py", files["x.py"], Idx(files))


def test_file_node():
    node = file_node("r", "src/a.bin", None)
    assert (node.id, node.kind, node.name, node.path, node.line, node.end, node.trust, node.text) == ("r:file:src/a.bin#", "file", "a.bin", "src/a.bin", 1, 1, "code", "")
    doc = file_node("r", "a.md", "markdown")
    assert (doc.id, doc.kind, doc.trust) == ("r:doc:a.md#", "doc", "human")


def test_a_documents_status_line_is_its_doc_nodes_signature():
    facts = graph_markdown.extract("docs/p.md", b"# Proposal\n\nStatus: approved\n\nThe text.\n")
    doc = next(n for n in resolve("r", "docs/p.md", facts, IDX)[0] if n.kind == "doc")
    assert (doc.signature, doc.text) == ("Status: approved", facts.doc)
    plain = graph_markdown.extract("docs/q.md", b"# Notes\n\nNo status here.\n")
    assert next(n for n in resolve("r", "docs/q.md", plain, IDX)[0] if n.kind == "doc").signature == ""


def test_a_parsed_file_node_matches_file_node_but_for_its_text():
    nodes, _ = resolve("r", "pkg/slots.py", F["pkg/slots.py"], IDX)
    assert next(n for n in nodes if n.kind == "file") == file_node("r", "pkg/slots.py", "python")


def test_resolve_only_asks_for_keys_it_wants():
    class Spy(Idx):
        asked: set[str] = set()

        def providers(self, key: str) -> list[str]:
            self.asked.add(key)
            return super().providers(key)

    spy = Spy(F)
    for path in ("pkg/cap.py", "tests/test_cap.py", "docs/a.md"):
        spy.asked = set()
        resolve("r", path, F[path], spy)
        assert spy.asked <= wanted(path, F[path])


# --- K1b: facts from the coarse extractor ---


def test_every_edge_from_coarse_facts_is_heuristic():
    facts = _ts(imports=[Import("./b", "f", "f", 0, 1)], defs=[_def("g")], refs=[Ref("f", 1, "g")])
    _, edges = resolve("r", "web/a.ts", facts, Idx({"web/b.ts": _ts(defs=[_def("f")])}), coarse=True)
    assert edges and {e.confidence for e in edges} == {"heuristic"}
    _, exact = resolve("r", "web/a.ts", facts, Idx({"web/b.ts": _ts(defs=[_def("f")])}))
    assert {(e.src, e.dst, e.kind) for e in exact} == {(e.src, e.dst, e.kind) for e in edges}
    assert "exact" in {e.confidence for e in exact}  # the same edges, only the confidence differs


# --- K1b: project references in manifests ---

CSPROJ_API = (b'<Project Sdk="Microsoft.NET.Sdk"><ItemGroup>'
              b'<ProjectReference Include="..\\Acme.Core\\Acme.Core.csproj" />'
              b'<ProjectReference Include="..\\Gone\\Gone.csproj" />'
              b'</ItemGroup></Project>')
GRADLE_WEB = b'dependencies {\n    implementation project(":libs:money")\n    implementation project(":libs:gone")\n}\n'


def test_a_project_reference_is_an_exact_depends_on_edge_from_the_package():
    files = {"src/Acme.Api/Acme.Api.csproj": extract_manifest("src/Acme.Api/Acme.Api.csproj", CSPROJ_API),
             "src/Acme.Core/Acme.Core.csproj": extract_manifest("src/Acme.Core/Acme.Core.csproj", b"<Project />")}
    path = "src/Acme.Api/Acme.Api.csproj"
    assert {"path:src/Acme.Core/Acme.Core.csproj", "path:src/Gone/Gone.csproj"} <= wanted(path, files[path])
    _, edges = resolve("r", path, files[path], Idx(files))
    assert [(e.kind, e.src, e.dst, e.confidence) for e in edges] == [
        ("depends_on", "r:package:src/Acme.Api/Acme.Api.csproj#Acme.Api", "r:file:src/Acme.Core/Acme.Core.csproj#", "exact")]


def test_a_gradle_project_reference_is_a_heuristic_edge_to_the_build_file_that_exists():
    path = "apps/web/build.gradle"
    web = extract_manifest(path, GRADLE_WEB)
    assert {"path:libs/money/build.gradle", "path:libs/money/build.gradle.kts", "path:libs/gone/build.gradle"} <= wanted(path, web)
    for build_file in ("build.gradle", "build.gradle.kts"):
        files = {path: web, f"libs/money/{build_file}": extract_manifest(f"libs/money/{build_file}", b"")}
        _, edges = resolve("r", path, files[path], Idx(files))
        assert [(e.kind, e.src, e.dst, e.confidence) for e in edges] == [
            ("depends_on", "r:file:apps/web/build.gradle#", f"r:file:libs/money/{build_file}#", "heuristic")]
    kts = extract_manifest("apps/web/build.gradle.kts", GRADLE_WEB)
    files = {"apps/web/build.gradle.kts": kts, "libs/money/build.gradle": extract_manifest("libs/money/build.gradle", b"")}
    _, edges = resolve("r", "apps/web/build.gradle.kts", kts, Idx(files))
    assert {e.confidence for e in edges} == {"heuristic"} and len(edges) == 1


def test_every_edge_from_a_gradle_file_is_heuristic_its_dependencies_too():
    # spec section 5: "Every edge from a Gradle file is `heuristic`"; a matched line is a guess at what Gradle runs
    deps = b"dependencies {\n    implementation 'org.acme:core:1.2.0'\n    testImplementation 'junit:junit:4.13.2'\n}\n"
    for path in ("build.gradle", "apps/web/build.gradle.kts"):
        facts = extract_manifest(path, deps)
        _, edges = resolve("r", path, facts, Idx({path: facts}))
        assert sorted((e.kind, e.dst, e.confidence) for e in edges) == [
            ("depends_on", f"r:needs:{path}#pkg:maven/junit:junit", "heuristic"),
            ("depends_on", f"r:needs:{path}#pkg:maven/org.acme:core", "heuristic")]
    pom = b"<project><groupId>g</groupId><artifactId>a</artifactId><dependencies><dependency><groupId>junit</groupId>" \
          b"<artifactId>junit</artifactId></dependency></dependencies></project>"
    facts = extract_manifest("pom.xml", pom)
    _, edges = resolve("r", "pom.xml", facts, Idx({"pom.xml": facts}))
    assert {e.confidence for e in edges} == {"exact"} and len(edges) == 1


def test_a_project_reference_out_of_the_repository_wants_nothing_and_gives_no_edge():
    facts = Facts(lang="manifest", links=(Link("../../../outside/x.csproj", 1), Link("../Core/Core.csproj", 2)),
                  package="Api", ecosystem="nuget")
    assert wanted("a/Api/Api.csproj", facts) == {"path:a/Core/Core.csproj"}
    files = {"a/Api/Api.csproj": facts, "a/Core/Core.csproj": Facts(lang="manifest", package="Core", ecosystem="nuget")}
    _, edges = resolve("r", "a/Api/Api.csproj", facts, Idx(files))
    assert [(e.kind, e.dst) for e in edges] == [("depends_on", "r:file:a/Core/Core.csproj#")]


def test_resolve_asks_only_the_project_reference_keys_it_wants():
    class Spy(Idx):
        asked: set[str] = set()

        def providers(self, key: str) -> list[str]:
            self.asked.add(key)
            return super().providers(key)

    path = "src/Acme.Api/Acme.Api.csproj"
    facts = extract_manifest(path, CSPROJ_API)
    spy = Spy({path: facts})
    resolve("r", path, facts, spy)
    assert spy.asked and spy.asked <= wanted(path, facts)


@pytest.mark.parametrize("spec, want", [
    ("toy-greet", "toy-greet"), ("toy-greet/sub/x", "toy-greet"), ("@scope/name/x", "@scope/name"),
    ("./x", None), ("../x", None), ("node:fs", None), ("/abs", None), ("@scope", None), ("bad name", None), ("", None),
    (".", None), ("..", None), ("@scope/..", None), ("@/x", None), ("a" * 201, None),
])
def test_npm_package(spec, want):
    assert npm_package(spec) == want


def test_bare_specifier_wants_its_npm_package():
    facts = Facts(lang="typescript", imports=(Import(module="@scope/name/x", name="y", alias="y", level=0, line=2),))
    assert "pkg:npm/@scope/name" in wanted("src/a.ts", facts)


def test_a_relative_specifier_wants_no_npm_package():
    facts = _ts([Import("./x", "", "", 0, 1), Import("node:fs", "", "", 0, 2)])
    assert not [k for k in wanted("src/a.ts", facts) if k.startswith("pkg:")]


def test_bare_specifier_makes_no_edge():  # a package.json of the same repository provides pkg:npm/toy-greet
    facts = _ts([Import("toy-greet", "", "", 0, 1)])
    files = {"web.ts": facts, "package.json": Facts(lang="manifest")}
    index = Idx(files)
    index._keys["pkg:npm/toy-greet"] = {"package.json"}
    _, edges = resolve("r", "web.ts", facts, index)
    assert not [e for e in edges if e.kind == "imports"]


# --- contract files: OpenAPI routes and proto keys ---

GREET = (
    b'syntax = "proto3";\npackage toylib.greet.v1;\nmessage HelloRequest {}\nmessage HelloReply {}\n'
    b"service Greeter {\n  rpc SayHello(HelloRequest) returns (HelloReply);\n}\n"
)
GREET_PATH = "proto/toylib/greet/v1/greet.proto"
APP_PATH = "proto/app/v1/app.proto"
APP = (
    b'syntax = "proto3";\nimport "toylib/greet/v1/greet.proto";\npackage app.v1;\n'
    b"message Wrap { toylib.greet.v1.HelloRequest req = 1; }\n"
)
OPENAPI = (
    b"openapi: 3.0.0\npaths:\n  /v1/users/{id}:\n    get:\n      operationId: getUser\n      summary: Get one\n"
    b"    delete: {}\n  /v1/users:\n    get: {}\n"
)


def _contract(path: str, data: bytes) -> Facts:
    return graph_proto.extract(path, data) if path.endswith(".proto") else graph_openapi.extract(path, data)


def test_proto_keys_nodes_and_import_edges():
    facts = {GREET_PATH: _contract(GREET_PATH, GREET), APP_PATH: _contract(APP_PATH, APP)}
    index = Idx(facts)
    greet, app = facts[GREET_PATH], facts[APP_PATH]
    assert provided(GREET_PATH, greet) >= {
        "proto:toylib.greet.v1", "grpc:toylib.greet.v1.Greeter/SayHello", "protofile:greet.proto",
        "protofile:v1/greet.proto", "protofile:proto/toylib/greet/v1/greet.proto",
    }
    assert wanted(APP_PATH, app) >= {"protofile:toylib/greet/v1/greet.proto", "proto:toylib.greet.v1"}
    assert {(k, d, c) for k, _, d, c in _edges(APP_PATH, app, index)} == {
        ("imports", f"{GREET_PATH}#", "exact"), ("contains", f"{APP_PATH}#Wrap", "exact"),
    }
    nodes, edges = resolve("r", GREET_PATH, greet, index)
    route = f"r:route:{GREET_PATH}#grpc:toylib.greet.v1.Greeter/SayHello"
    [node] = [n for n in nodes if n.kind == "route"]
    assert (node.id, node.name, node.line, node.end, node.trust) == (route, "grpc:toylib.greet.v1.Greeter/SayHello", 6, 6, "code")
    assert node.signature == "SayHello(HelloRequest) returns (HelloReply)"
    assert ("contains", f"r:file:{GREET_PATH}#", route) in {(e.kind, e.src, e.dst) for e in edges}
    assert {n.name for n in nodes if n.kind == "symbol"} == {"HelloRequest", "HelloReply", "Greeter"}
    assert not [e for e in resolve("r", APP_PATH, app, index)[1] if e.kind == "references"]


def test_a_package_less_proto_has_route_nodes_and_import_edges_but_no_proto_or_grpc_keys():
    path = "proto/loose/v1/loose.proto"
    data = b'syntax = "proto3";\nimport "toylib/greet/v1/greet.proto";\nservice S {\n  rpc Ping(Req) returns (Req);\n}\nmessage Req {}\n'
    loose = _contract(path, data)
    index = Idx({GREET_PATH: _contract(GREET_PATH, GREET), path: loose})
    keys = provided(path, loose)
    assert "protofile:loose.proto" in keys and not [k for k in keys if k.startswith(("proto:", "grpc:"))]
    nodes, edges = resolve("r", path, loose, index)
    [node] = [n for n in nodes if n.kind == "route"]
    assert node.name == "grpc:S/Ping" and node.id == f"r:route:{path}#grpc:S/Ping"
    assert {(e.kind, e.dst) for e in edges} >= {("imports", f"r:file:{GREET_PATH}#"), ("contains", node.id)}


def test_openapi_routes_are_nodes_and_http_keys():
    path = "api/openapi.yaml"
    facts = _contract(path, OPENAPI)
    assert provided(path, facts) >= {"http:GET:/v1/users/:", "http:DELETE:/v1/users/:", "http:GET:/v1/users"}
    assert wanted(path, facts) == frozenset()
    nodes, edges = resolve("r", path, facts, Idx({path: facts}))
    routes = {n.name: n for n in nodes if n.kind == "route"}
    assert set(routes) == {"http:GET:/v1/users/:", "http:DELETE:/v1/users/:", "http:GET:/v1/users"}
    get = routes["http:GET:/v1/users/:"]
    assert (get.id, get.line, get.end, get.trust, get.signature, get.text) == (
        f"r:route:{path}#http:GET:/v1/users/:", 4, 4, "code", "getUser: GET /v1/users/{id}", "Get one")
    assert routes["http:DELETE:/v1/users/:"].signature == "DELETE /v1/users/{id}"  # no operationId, nothing in front
    assert {e.dst for e in edges if e.kind == "contains"} == {n.id for n in routes.values()}


def test_an_import_two_files_match_gives_no_edge():
    twin = b'syntax = "proto3";\npackage x.v1;\n'
    importer = b'syntax = "proto3";\nimport "v1/greet.proto";\npackage c.v1;\n'
    facts = {p: _contract(p, twin) for p in ("a/v1/greet.proto", "b/v1/greet.proto")}
    facts["c/other/c.proto"] = _contract("c/other/c.proto", importer)
    assert not [e for e in resolve("r", "c/other/c.proto", facts["c/other/c.proto"], Idx(facts))[1] if e.kind == "imports"]


def test_a_proto_import_goes_to_the_provider_sharing_the_longest_directory():
    twin = b'syntax = "proto3";\npackage x.v1;\n'
    importer = b'syntax = "proto3";\nimport "v1/greet.proto";\npackage c.v1;\n'
    facts = {p: _contract(p, twin) for p in ("a/v1/greet.proto", "b/v1/greet.proto")}
    facts["a/svc/c.proto"] = _contract("a/svc/c.proto", importer)
    edges = resolve("r", "a/svc/c.proto", facts["a/svc/c.proto"], Idx(facts))[1]
    assert [(e.kind, e.dst) for e in edges if e.kind == "imports"] == [("imports", "r:file:a/v1/greet.proto#")]


def test_wanted_asks_once_per_proto_type_name_and_stays_fast(monkeypatch):  # final review C2
    import time

    from agentflow import graph_resolve

    package = ".".join(["a"] * 100)
    names = [".".join(["x"] * 98 + [chr(97 + i // 26), chr(97 + i % 26)]) for i in range(60)]
    refs = tuple(Ref(name, 2 + i, "") for i, name in enumerate(names * 20))
    facts = Facts(lang="proto", package=package, refs=refs)
    started = time.monotonic()
    keys = wanted("p.proto", facts)
    assert time.monotonic() - started < 1.0  # once 0.18 s a name, 1200 times: a linearity guard
    real = graph_resolve.proto_candidates
    assert keys == frozenset(f"proto:{c}" for name in names for c in real(name, package))
    calls = []
    monkeypatch.setattr(graph_resolve, "proto_candidates", lambda *a: calls.append(a) or real(*a))
    assert wanted("p.proto", facts) == keys and len(calls) == 60


# --- K3c: HTTP routes in code and the calls that reach them ---


def _route(path: str, method: str = "GET", name: str = "h", line: int = 1) -> Route:
    return Route("http", method, path, name, line, "", "")


def _routes(lang: str, *routes: Route) -> Facts:
    return Facts(lang=lang, routes=tuple(routes))


def _calls(lang: str, *calls: tuple[str, str]) -> Facts:
    return Facts(lang=lang, calls=tuple(Call(m, p, i + 1, "client") for i, (m, p) in enumerate(calls)))


def _call_edges(path: str, facts: Facts, index: Idx) -> set[tuple[str, str, str, str]]:
    _, edges = resolve("r", path, facts, index)
    return {(e.src, e.dst, e.kind, e.confidence) for e in edges if e.dst.startswith("r:route:") and e.kind != "contains"}


def test_code_routes_provide_http_and_segment_keys():
    facts = Facts(lang="python", routes=(Route("http", "GET", "/v1/Greetings/:", "h", 1, "", ""),))
    assert {"http:GET:/v1/Greetings/:", "httpseg:v1", "httpseg:greetings"} <= provided("a.py", facts)
    assert not [k for k in provided("a.py", facts) if k.startswith("httpseg:") and k not in ("httpseg:v1", "httpseg:greetings")]
    any_route = provided("A.cs", _routes("csharp", _route("/api/Orders", "ANY")))
    assert {"http:ANY:/api/Orders", "httpseg:api", "httpseg:orders"} <= any_route


def test_openapi_routes_provide_segment_keys_too():
    facts = _contract("api/openapi.yaml", OPENAPI)
    assert {"httpseg:v1", "httpseg:users"} <= provided("api/openapi.yaml", facts)


def test_calls_want_call_and_their_last_eight_segments():
    facts = Facts(lang="python", calls=(Call("GET", "/a/b/c/d/e/f/g/h/i/:", 1, "client"),))
    keys = wanted("c.py", facts)
    assert "call:GET:/a/b/c/d/e/f/g/h/i/:" in keys and "httpseg:b" in keys and "httpseg:a" not in keys
    assert {k for k in keys if k.startswith("httpseg:")} == {f"httpseg:{s}" for s in "bcdefghi"}
    assert not [k for k in keys if k.startswith(("http:", "httpseg::"))]  # a call provides nothing and wants no route key


def test_a_call_gets_a_heuristic_edge_to_the_route_it_matches():
    route = Facts(lang="python", routes=(Route("http", "GET", "/v1/greetings/:", "read_greeting", 3, "", ""),))
    call = Facts(lang="python", calls=(Call("GET", "/v1/greetings/ann", 4, "client"),))
    index = Idx({"toylib/api.py": route, "tests/test_api.py": call})
    _, edges = resolve("r", "tests/test_api.py", call, index)
    assert ("r:file:tests/test_api.py#", "r:route:toylib/api.py#http:GET:/v1/greetings/:", "references", "heuristic") in {
        (e.src, e.dst, e.kind, e.confidence) for e in edges}
    assert [e for e in edges if e.dst.startswith("r:route:")] == [e for e in edges if e.kind == "references"]
    assert {e.origin for e in edges} == {"tests/test_api.py"}


def test_no_edge_for_a_call_that_matches_nothing_or_only_itself():
    both = Facts(lang="python", routes=(_route("/v1/greetings/:"),), calls=(Call("GET", "/v1/greetings/ann", 4, "client"),))
    other_method = _routes("python", _route("/v1/greetings/:", "POST"))
    stray = _calls("python", ("GET", "/v1/farewells/ann"), ("GET", "/greetings"))  # another word; one segment
    index = Idx({"toylib/api.py": both, "other.py": other_method, "stray.py": stray})
    assert _call_edges("toylib/api.py", both, index) == set()  # its own route, and a POST
    assert _call_edges("stray.py", stray, index) == set()


def test_java_and_go_files_get_call_edges_too():  # the early return is after the call edges
    routes = _routes("python", _route("/v1/greetings/:"))
    java = _calls("java", ("ANY", "/v1/greetings/ann"))
    go = _calls("go", ("GET", "/api/v1/greetings/:"))
    csharp = _calls("csharp", ("GET", "/V1/GREETINGS/x"))
    index = Idx({"toylib/api.py": routes, "a/A.java": java, "b/b.go": go, "c/C.cs": csharp})
    dst = "r:route:toylib/api.py#http:GET:/v1/greetings/:"
    assert _call_edges("a/A.java", java, index) == {("r:file:a/A.java#", dst, "references", "heuristic")}
    assert _call_edges("b/b.go", go, index) == {("r:file:b/b.go#", dst, "references", "heuristic")}
    assert _call_edges("c/C.cs", csharp, index) == {("r:file:c/C.cs#", dst, "references", "heuristic")}


def test_a_call_keeps_the_ten_best_routes_by_segments_then_path_then_key():
    files = {f"f{i:02d}.py": _routes("python", _route("/a/:"), _route("/a/:", "ANY")) for i in range(8)}
    files["z.py"] = _routes("python", _route("/v1/a/:"))  # three segments compared: first, whatever its path
    files["c.py"] = _calls("python", ("GET", "/v1/a/b"))
    got = sorted(dst for _, dst, _, _ in _call_edges("c.py", files["c.py"], Idx(files)))
    kept = ["r:route:z.py#http:GET:/v1/a/:"] + [f"r:route:f{i:02d}.py#http:{m}:/a/:" for i in range(5) for m in ("ANY", "GET")]
    assert len(kept) == 1 + 10 and ROUTES_PER_CALL == 10
    assert got == sorted(kept[:ROUTES_PER_CALL])


def test_a_route_or_a_call_off_the_grammar_gives_no_edge():
    index = Idx({"bad.py": _routes("python", _route("v1/greetings/:"), _route("/v1/greetings/:", "FETCH")),
                 "c.py": _calls("python", ("GET", "/v1/greetings/ann"))})
    assert _call_edges("c.py", index.facts("c.py"), index) == set()
    planted = Facts(lang="python", calls=(Call("GET", "v1/greetings", 1, "client"), Call("BREW", "/v1/greetings", 2, "client")))
    index = Idx({"api.py": _routes("python", _route("/v1/greetings"), _route("/v1/greetings", "ANY")), "c.py": planted})
    assert _call_edges("c.py", planted, index) == set()


def test_resolve_asks_only_the_segment_keys_a_call_wants():
    class Spy(Idx):
        asked: set[str] = set()

        def providers(self, key: str) -> list[str]:
            self.asked.add(key)
            return super().providers(key)

    call = _calls("go", ("GET", "/a/b/c/d/e/f/g/h/i/j/:"), ("POST", "/v1/x"))
    spy = Spy({"api.py": _routes("python", _route("/v1/x", "POST")), "c.go": call})
    resolve("r", "c.go", call, spy)
    assert {k for k in spy.asked if k.startswith("httpseg:")} == {k for k in wanted("c.go", call) if k.startswith("httpseg:")}
    assert spy.asked <= wanted("c.go", call)


def test_the_candidate_files_of_a_call_are_cut_to_those_sharing_most_segments():
    files = {f"m/{i:03d}.py": _routes("python", _route(f"/api/x{i}")) for i in range(HTTP_CANDIDATES + 50)}
    files["z/users.py"] = _routes("python", _route("/api/users/:"))  # sorts last, but shares two segments with the call
    files["c.py"] = _calls("python", ("GET", "/api/users/7"))

    class Spy(Idx):
        opened: list[str] = []

        def facts(self, path: str) -> Facts | None:
            self.opened.append(path)
            return super().facts(path)

    spy = Spy(files)
    assert _call_edges("c.py", files["c.py"], spy) == {("r:file:c.py#", "r:route:z/users.py#http:GET:/api/users/:", "references", "heuristic")}
    scored = [p for p in spy.opened if p != "c.py"]
    assert len(scored) == HTTP_CANDIDATES and scored[0] == "z/users.py" and scored[1:] == sorted(scored[1:])


def test_a_crowded_repository_stays_bounded(monkeypatch):
    import time

    from agentflow import graph_http, graph_resolve_routes

    routes = tuple(_route(f"/api/:/r{j}") for j in range(200)) + (_route("/api/:"),)
    files = {f"svc/{i:03d}.py": Facts(lang="python", routes=routes) for i in range(HTTP_CANDIDATES + 20)}
    calls = Facts(lang="python", calls=tuple(Call("GET", f"/api/c{i}", i + 1, "client") for i in range(1000)))
    files["c.py"] = calls
    scored = []
    real = graph_http.match
    monkeypatch.setattr(graph_resolve_routes, "match", lambda *a: scored.append(a) or real(*a))
    started = time.monotonic()
    _, edges = resolve("r", "c.py", calls, Idx(files))
    assert time.monotonic() - started < 10
    # each call scores only the routes its last segment can equal (`r<j>` never equals `c<i>`; `:` does): one a file,
    # in the HTTP_CANDIDATES files of the 220 that provide `httpseg:api`; 1,000 calls spend 620 units each, and the
    # candidates' tables 201 routes each, once
    assert len(scored) == 1000 * HTTP_CANDIDATES
    assert 1000 * (220 + 2 * HTTP_CANDIDATES) + HTTP_CANDIDATES * 201 <= graph_resolve_routes.MAX_HTTP_WORK
    assert {e.dst for e in edges if e.kind == "references"} == {f"r:route:svc/{i:03d}.py#http:GET:/api/:" for i in range(ROUTES_PER_CALL)}


def test_the_work_budget_cuts_a_files_later_calls(monkeypatch):
    from agentflow import graph_resolve_routes

    files = {"api.py": _routes("python", _route("/v1/a"), _route("/v1/b"))}
    files["c.py"] = _calls("python", ("GET", "/v1/a"), ("GET", "/v1/b"))
    assert len(_call_edges("c.py", files["c.py"], Idx(files))) == 2
    # the first call's two lookups, its file, the file's two routes tabled and its one route scored
    monkeypatch.setattr(graph_resolve_routes, "MAX_HTTP_WORK", 6)
    assert {dst for _, dst, _, _ in _call_edges("c.py", files["c.py"], Idx(files))} == {"r:route:api.py#http:GET:/v1/a"}


def test_a_large_candidate_that_matches_nothing_is_charged_for_its_table(monkeypatch):
    from agentflow import graph_resolve_routes

    files = {"api.py": _routes("python", _route("/v1/a"), _route("/v1/c")),
             "big.py": _routes("python", *(_route(f"/v1/x{j}") for j in range(50)))}  # shares `v1`, matches nothing
    files["c.py"] = _calls("python", ("GET", "/v1/a"), ("GET", "/v1/c"))
    both = {"r:route:api.py#http:GET:/v1/a", "r:route:api.py#http:GET:/v1/c"}
    assert {dst for _, dst, _, _ in _call_edges("c.py", files["c.py"], Idx(files))} == both
    # the first call: 3 provider paths, 2 files, 2 + 50 routes tabled, 1 scored = 58; the second: 3 + 2 + 1 more
    monkeypatch.setattr(graph_resolve_routes, "MAX_HTTP_WORK", 63)
    assert {dst for _, dst, _, _ in _call_edges("c.py", files["c.py"], Idx(files))} == {"r:route:api.py#http:GET:/v1/a"}
    monkeypatch.setattr(graph_resolve_routes, "MAX_HTTP_WORK", 57)  # big.py's table alone takes the first call past the bound
    assert _call_edges("c.py", files["c.py"], Idx(files)) == set()


def test_coarse_facts_make_no_call_edge():
    index = Idx({"api.py": _routes("python", _route("/v1/a")), "c.kt": _calls("kotlin", ("GET", "/v1/a"))})
    _, edges = resolve("r", "c.kt", index.facts("c.kt"), index, coarse=True)
    assert not [e for e in edges if e.dst.startswith("r:route:")]
