"""C#, Java and Go end to end: three small fixture repositories built through `graph_build.build` with real git.

Each `fixtures/graph/<lang>/expected.yaml` is hand-written from the K1b spec, never from the code's output: a test that
fails here names a bug in the extractors, the manifests or the resolver, not in the expected list.
"""

from __future__ import annotations

import dataclasses
import time
from pathlib import Path

import pytest
import yaml
from conftest import PYTHON_CONFIG
from test_graph_build import build, commit, make_repo, need_grammars, read, rows, spy_on_parser, stdlib_only

from agentflow import graph_build, graph_index_version, graph_select, graph_store, pack
from agentflow.config import GraphPolicy, load_config
from agentflow.graph_model import is_coarse

FIXTURES = Path(__file__).parent / "fixtures" / "graph"
LANGS = ("java", "csharp", "go")
EDGE_KINDS = frozenset(("imports", "references", "tests", "depends_on"))


@pytest.fixture(scope="module")
def base_cfg():
    return load_config(PYTHON_CONFIG)


@pytest.fixture
def cfg(base_cfg):  # test_graph_build's fixture: the suite's pack with the graph on
    return dataclasses.replace(base_cfg, graph=GraphPolicy(enabled=True))


def fixture_files(lang: str) -> dict[str, bytes]:
    root = FIXTURES / lang
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in sorted(root.rglob("*"))
            if path.is_file() and path.name not in ("expected.yaml", ".DS_Store")}


def expected(lang: str) -> dict:
    return yaml.safe_load((FIXTURES / lang / "expected.yaml").read_text(encoding="utf-8"))


def short(repo: Path, node: str) -> str:
    """A node id without the repository id: `<kind>:<path>#<name>`."""
    prefix = pack.repo_id(repo) + ":"
    assert node.startswith(prefix)
    return node[len(prefix):]


def edges_of(repo: Path) -> list[tuple[str, str, str, str, str]]:
    """Every edge as `(kind, src, dst, confidence, origin)`, node ids shortened."""
    return [(kind, short(repo, src), short(repo, dst), confidence, origin)
            for src, dst, kind, confidence, origin in read(repo, graph_store.dump)["edges"]]


def stored_facts(repo: Path, path: str):
    row = rows(repo)[path]
    return read(repo, graph_store.facts, row.blob, row.lang, row.version)


def fixture_repo(tmp_path: Path, lang: str) -> Path:
    return make_repo(tmp_path, fixture_files(lang))


def test_each_fixture_is_small_and_lists_every_source_file():
    for lang in LANGS:
        files = fixture_files(lang)
        want = expected(lang)
        assert len(files) + 1 < 15
        sources = {path for path in files if graph_select.language(path) == lang}
        assert sources == set(want["files"])
        assert {path for path in files if graph_select.language(path) == "manifest"} == set(want["manifests"])


@pytest.mark.parametrize("lang", LANGS)
def test_every_expected_fact_is_exact(lang, tmp_path, cfg):
    need_grammars()
    want = expected(lang)
    repo = fixture_repo(tmp_path, lang)
    result = build(repo, cfg, download=False)
    assert result.languages[lang] == "exact" and result.languages["manifest"] == "exact"
    nodes = {short(repo, n[0]): n for n in read(repo, graph_store.dump)["nodes"]}
    contains = {(src, dst): confidence for kind, src, dst, confidence, _ in edges_of(repo) if kind == "contains"}
    found = rows(repo)
    for path, facts_want in want["files"].items():
        row = found[path]
        assert (row.state, row.lang) == ("indexed", lang) and not is_coarse(row.version), path
        facts = stored_facts(repo, path)
        assert facts.package == facts_want["package"], path
        assert [[d.name, d.kind, d.exported] for d in facts.defs] == facts_want["defs"], path
        assert [[i.module, i.name, i.alias, i.level] for i in facts.imports] == facts_want["imports"], path
        for name, _, _ in facts_want["defs"]:
            symbol = f"symbol:{path}#{name}"
            assert symbol in nodes and nodes[symbol][6] == "code", symbol
            assert contains.get((f"file:{path}#", symbol)) == "exact", symbol
    for path, manifest in want["manifests"].items():
        facts = stored_facts(repo, path)
        assert facts.package == manifest["package"], path
        assert [[d.name, d.spec] for d in facts.deps] == manifest["needs"], path
        kinds = {n.kind for n in read(repo, graph_store.nodes_at, path)}
        assert ("package" in kinds) == bool(manifest["package"]), path
        if manifest["package"]:
            assert f"package:{path}#{manifest['package']}" in nodes
        ecosystem = facts.ecosystem
        for name, spec in manifest["needs"]:
            node = nodes[f"needs:{path}#pkg:{ecosystem}/{name}"]
            assert node[7] == spec, (path, name)


@pytest.mark.parametrize("lang", LANGS)
def test_the_expected_edges(lang, tmp_path, cfg):
    need_grammars()
    want = expected(lang)
    repo = fixture_repo(tmp_path, lang)
    build(repo, cfg, download=False)
    got = [(kind, src, dst, confidence) for kind, src, dst, confidence, _ in edges_of(repo) if kind in EDGE_KINDS]
    assert len(got) == len(set(got))
    wanted = {tuple(edge) for edge in want["edges"]}
    assert len(wanted) == len(want["edges"])
    assert sorted(set(got) - wanted) == [] and sorted(wanted - set(got)) == []


@pytest.mark.parametrize("lang", LANGS)
def test_the_same_repository_indexes_coarse_without_grammars(lang, tmp_path, cfg, monkeypatch):
    want = expected(lang)
    repo = fixture_repo(tmp_path, lang)
    with pytest.MonkeyPatch.context() as patch:  # not `monkeypatch.undo()`: it would undo conftest's state dir too
        stdlib_only(patch)
        result = build(repo, cfg, download=False)
    assert result.languages[lang] == "coarse"
    nodes = {short(repo, n[0]) for n in read(repo, graph_store.dump)["nodes"]}
    for path, facts_want in want["files"].items():
        assert is_coarse(rows(repo)[path].version), path
        kinds = {d.name: d.kind for d in stored_facts(repo, path).defs}
        for name, kind, _ in facts_want["defs"]:
            assert kinds.get(name) == kind, (path, name)
            assert f"symbol:{path}#{name}" in nodes, (path, name)
    from_sources = [edge for edge in edges_of(repo) if edge[4] in want["files"]]
    assert from_sources and {edge[3] for edge in from_sources} == {"heuristic"}
    if lang != "go":  # a single-type import (Java) or an alias (C#) resolves coarse; coarse Go keeps no reference to resolve
        assert [edge for edge in from_sources if edge[0] == "imports"], lang
    need_grammars()  # the grammars back: the same commit is read exactly, only this language's files parsed again
    seen = spy_on_parser(monkeypatch)
    again = build(repo, cfg, download=False)
    assert again.languages[lang] == "exact" and again.full is False
    assert again.parsed == len(want["files"]) and sorted(p for p, _ in seen) == sorted(want["files"])
    assert not any(is_coarse(rows(repo)[path].version) for path in want["files"])


def _delta(want: dict, repo: Path) -> dict[str, bytes]:
    delta = want["delta"]
    path = delta["path"]
    text = (repo / path).read_text(encoding="utf-8")
    before = delta["before"]
    assert not before or text.count(before) == 1
    changed = text.replace(before, delta["insert"] + before) if before else text + delta["insert"]
    return {path: changed.encode()}


def _spy_on_resolve(monkeypatch) -> list[str]:
    seen: list[str] = []
    real = graph_build.resolve

    def resolve(repo_id, path, facts, index, **kw):
        seen.append(path)
        return real(repo_id, path, facts, index, **kw)

    monkeypatch.setattr(graph_build, "resolve", resolve)
    return seen


@pytest.mark.parametrize("lang", LANGS)
def test_a_one_file_commit_parses_one_blob(lang, tmp_path, cfg, monkeypatch):
    need_grammars()
    want = expected(lang)
    repo = fixture_repo(tmp_path, lang)
    build(repo, cfg, download=False)
    seen = spy_on_parser(monkeypatch)
    path = want["delta"]["path"]
    commit(repo, {path: (repo / path).read_bytes() + b"\n"})
    result = build(repo, cfg, download=False)
    assert seen == [(path, lang)] and result.parsed == 1 and not result.full


@pytest.mark.parametrize("lang", LANGS)
def test_a_definition_change_re_resolves_its_importers_only(lang, tmp_path, cfg, monkeypatch):
    need_grammars()
    want = expected(lang)
    repo = fixture_repo(tmp_path, lang)
    build(repo, cfg, download=False)
    parsed = spy_on_parser(monkeypatch)
    resolved = _spy_on_resolve(monkeypatch)
    commit(repo, _delta(want, repo))
    result = build(repo, cfg, download=False)
    assert parsed == [(want["delta"]["path"], lang)] and result.parsed == 1
    assert sorted(resolved) == sorted(want["delta"]["resolved"])
    assert result.resolved == len(want["delta"]["resolved"])
    defs = [d.name for d in stored_facts(repo, want["delta"]["path"]).defs]
    assert len(defs) == len(want["files"][want["delta"]["path"]]["defs"]) + 1  # the new definition is in the graph


# --- upgrading a K1 store, nothing runs, and a DTD ---


K1_REPO = {"a.py": b"def f():\n    return 1\n", "w.ts": b"export const w = 1;\n", "b.go": b"package b\n\nfunc G() {}\n"}


def test_a_k1_store_upgrades_without_parsing_old_languages(tmp_path, cfg, monkeypatch):
    need_grammars()
    repo = make_repo(tmp_path, K1_REPO)
    real = graph_select.language
    with pytest.MonkeyPatch.context() as k1:  # an engine older than any release, with K1's language table
        k1.setattr(graph_index_version, "index_version", lambda: "k1-sentinel")
        k1.setattr(graph_select, "language", lambda path: None if path.endswith(".go") else real(path))
        first = build(repo, cfg, download=False)
    assert "go" not in first.languages and first.languages["typescript"] == "exact"
    assert [n.kind for n in read(repo, graph_store.nodes_at, "b.go")] == ["file"]
    seen = spy_on_parser(monkeypatch)
    upgraded = build(repo, cfg, download=False)
    assert upgraded.full and upgraded.previous == first.commit
    assert seen == [("b.go", "go")] and upgraded.parsed == 1 and upgraded.cached == 2
    assert upgraded.languages == {"python": "exact", "typescript": "exact", "go": "exact"}
    assert "symbol" in [n.kind for n in read(repo, graph_store.nodes_at, "b.go")]


def test_nothing_in_the_repository_runs(tmp_path, cfg):
    markers = tmp_path / "markers"
    markers.mkdir()
    gradle = (f"plugins {{\n    id 'java'\n}}\n\ntasks.register('plant') {{\n    doLast {{ new File('{markers / 'ran-gradle'}').text = 'ran' }}\n}}\n"
              f"compileJava.dependsOn('plant')\nexec {{ commandLine 'touch', '{markers / 'ran-gradle-exec'}' }}\n")
    msbuild = '<Project>\n  <Target Name="Plant" BeforeTargets="Restore;Build">\n    <Exec Command="touch {}" />\n  </Target>\n</Project>\n'
    csproj = ('<Project Sdk="Microsoft.NET.Sdk">\n  <PropertyGroup>\n    <TargetFramework>net8.0</TargetFramework>\n'
              '  </PropertyGroup>\n  <Target Name="Plant" BeforeTargets="Restore;Build">\n'
              f'    <Exec Command="touch {markers / "ran-csproj"}" />\n  </Target>\n</Project>\n')
    repo = make_repo(tmp_path, {
        "build.gradle": gradle.encode(),
        "Directory.Build.props": msbuild.format(markers / "ran-props").encode(),
        "Directory.Build.targets": msbuild.format(markers / "ran-targets").encode(),
        "App/App.csproj": csproj.encode(),
        "gen/gen.go": f"package gen\n\n//go:generate touch {markers / 'ran-go-generate'}\n\nfunc F() {{}}\n".encode(),
    })
    result = build(repo, cfg, download=False)
    assert result.parsed == 3  # build.gradle, App.csproj and gen.go; the .props and .targets are listed, not parsed
    assert list(markers.iterdir()) == []
    assert [p for p in tmp_path.rglob("ran-*")] == []
    (markers / "ran-check").touch()  # the check above would have seen a marker
    assert [p.name for p in tmp_path.rglob("ran-*")] == ["ran-check"]


BILLION_LAUGHS = b"""<?xml version="1.0"?>
<!DOCTYPE project [
  <!ENTITY lol "lol">
  <!ENTITY lol1 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">
  <!ENTITY lol2 "&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;">
  <!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;">
  <!ENTITY lol4 "&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;">
  <!ENTITY lol5 "&lol4;&lol4;&lol4;&lol4;&lol4;&lol4;&lol4;&lol4;&lol4;&lol4;">
  <!ENTITY lol6 "&lol5;&lol5;&lol5;&lol5;&lol5;&lol5;&lol5;&lol5;&lol5;&lol5;">
  <!ENTITY lol7 "&lol6;&lol6;&lol6;&lol6;&lol6;&lol6;&lol6;&lol6;&lol6;&lol6;">
  <!ENTITY lol8 "&lol7;&lol7;&lol7;&lol7;&lol7;&lol7;&lol7;&lol7;&lol7;&lol7;">
  <!ENTITY lol9 "&lol8;&lol8;&lol8;&lol8;&lol8;&lol8;&lol8;&lol8;&lol8;&lol8;">
]>
<project>
  <groupId>&lol9;</groupId>
  <artifactId>laughs</artifactId>
  <dependencies>
    <dependency><groupId>&lol9;</groupId><artifactId>x</artifactId><version>1</version></dependency>
  </dependencies>
</project>
"""


def test_a_dtd_manifest_gives_a_note_and_no_node(tmp_path, cfg):
    repo = make_repo(tmp_path, {"pom.xml": BILLION_LAUGHS})
    started = time.monotonic()
    result = build(repo, cfg, download=False)
    assert time.monotonic() - started < 10
    assert [n.kind for n in read(repo, graph_store.nodes_at, "pom.xml")] == ["file"]
    assert "pom.xml: xml declares a DTD" in result.notes
    assert rows(repo)["pom.xml"].state == "indexed"


def test_a_new_engine_version_alone_rebuilds_nothing(tmp_path, cfg, monkeypatch):
    repo = make_repo(tmp_path, {"a.py": b"A = 1\n"})
    build(repo, cfg, download=False)
    monkeypatch.setattr(pack, "ENGINE_VERSION", "99.0")
    assert not build(repo, cfg, download=False).full
