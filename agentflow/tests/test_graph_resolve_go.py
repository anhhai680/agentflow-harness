"""graph_resolve for Go: modules from go.mod, packages as directories, and edges only to the files a file uses."""

from __future__ import annotations

import pytest

from agentflow import graph_syntax_go
from agentflow.graph_model import Facts, Import, Ref
from agentflow.graph_resolve import provided, resolve, wanted
from agentflow.graph_resolve_core import MAX_SAME_NAME
from agentflow.graph_resolve_go import go_binding, go_target
from agentflow.tests.test_graph_resolve import Idx, _def, _edges
from agentflow.tests.test_graph_resolve_jvm import _cls, _meth


def _go(package, imports=(), defs=(), refs=()):
    return Facts(lang="go", package=package, imports=tuple(imports), defs=tuple(defs), refs=tuple(refs))


def _mod(module):
    return Facts(lang="manifest", package=module, ecosystem="go")


GO = {
    "go.mod": _mod("example.com/acme"),
    "money/parse.go": _go("money", defs=[_def("Parse")]),
    "money/rate.go": _go("money", defs=[_cls("Rate"), _meth("Rate.Add")]),
    "money/unused.go": _go("money", defs=[_def("Unused")]),
    "billing/helpers.go": _go("billing", defs=[_def("helper")]),
    "billing/charge.go": _go("billing",
        imports=[Import("example.com/acme/money", "", "", 0, 1), Import("fmt", "", "", 0, 2),
                 Import("github.com/other/money", "", "om", 0, 3)],
        defs=[_def("Charge", 4)],
        refs=[Ref("money.Parse", 5, "Charge"), Ref("money.Rate.Add", 6, "Charge"), Ref("helper", 7, "Charge"),
              Ref("fmt.Errorf", 8, "Charge"), Ref("om.Parse", 9, "Charge")]),
    "billing/charge_test.go": _go("billing", defs=[_def("TestCharge")], refs=[Ref("Charge", 2, "TestCharge")]),
}


def test_go_imports_inside_the_module_only():
    idx = Idx(GO)
    got = _edges("billing/charge.go", GO["billing/charge.go"], idx)
    assert {d for k, _, d, _ in got if k == "imports"} == {"money/parse.go#", "money/rate.go#"}
    assert ("references", "billing/charge.go#Charge", "money/rate.go#Rate.Add", "heuristic") in got
    assert ("references", "billing/charge.go#Charge", "billing/helpers.go#helper", "heuristic") in got
    test = _edges("billing/charge_test.go", GO["billing/charge_test.go"], idx)
    assert ("tests", "billing/charge_test.go#", "billing/charge.go#", "heuristic") in test


def test_go_edges_in_full():
    got = _edges("billing/charge.go", GO["billing/charge.go"], Idx(GO))
    assert {(k, s, d, c) for k, s, d, c in got if k != "contains"} == {
        ("imports", "billing/charge.go#", "money/parse.go#", "exact"),
        ("imports", "billing/charge.go#", "money/rate.go#", "exact"),
        ("references", "billing/charge.go#Charge", "money/parse.go#Parse", "heuristic"),
        ("references", "billing/charge.go#Charge", "money/rate.go#Rate.Add", "heuristic"),
        ("references", "billing/charge.go#Charge", "billing/helpers.go#helper", "heuristic"),
    }  # never money/unused.go, never fmt or another module, no imports edge to the own package
    test = _edges("billing/charge_test.go", GO["billing/charge_test.go"], Idx(GO))
    assert {(k, s, d) for k, s, d, _ in test if k != "contains"} == {
        ("references", "billing/charge_test.go#TestCharge", "billing/charge.go#Charge"),
        ("tests", "billing/charge_test.go#", "billing/charge.go#")}


def test_go_keys():
    assert provided("money/rate.go", GO["money/rate.go"]) == {
        "path:money/rate.go", "godir:money", "def:go:money:Rate"}  # a method (`Rate.Add`) provides no key
    nested = _go("c", defs=[_def("F")])
    assert provided("a/b/c.go", nested) == {"path:a/b/c.go", "godir:b", "godir:a/b", "def:go:a/b:F"}
    assert provided("main.go", _go("main", defs=[_def("main")])) == {"path:main.go", "godir:", "def:go::main"}
    assert provided("billing/charge_test.go", GO["billing/charge_test.go"]) == {"path:billing/charge_test.go"}
    assert provided("go.mod", GO["go.mod"]) == {"path:go.mod", "pkg:go/example.com/acme"}
    want = wanted("billing/charge.go", GO["billing/charge.go"])
    assert {"godir:money", "pkg:go/example.com/acme", "godir:billing"} <= want
    assert want == {
        "pkg:go/example.com", "pkg:go/example.com/acme", "pkg:go/example.com/acme/money",
        "godir:money", "godir:acme/money", "godir:example.com/acme/money",
        "pkg:go/fmt", "godir:fmt",
        "pkg:go/github.com", "pkg:go/github.com/other", "pkg:go/github.com/other/money",
        "godir:other/money", "godir:github.com/other/money",
        "godir:", "godir:billing"}
    assert wanted("main.go", _go("main")) == {"godir:"}


def test_a_change_in_an_imported_package_reaches_the_importer():
    importer = wanted("billing/charge.go", GO["billing/charge.go"])
    assert importer & provided("money/unused.go", GO["money/unused.go"])
    assert importer & provided("money/new.go", _go("money", defs=[_def("New")]))
    assert importer & provided("billing/new.go", _go("billing", defs=[_def("New")]))  # the own package
    assert importer & provided("go.mod", GO["go.mod"])
    assert not importer & provided("other/x.go", _go("other", defs=[_def("X")]))


def test_go_target():
    idx = Idx(GO)
    assert go_target("billing/charge.go", Import("example.com/acme/money", "", "", 0, 1), idx) == "money"
    assert go_target("billing/charge.go", Import("example.com/acme", "", "", 0, 1), idx) == ""
    assert go_target("billing/charge.go", Import("example.com/acme/a/b", "", "", 0, 1), idx) == "a/b"
    assert go_target("billing/charge.go", Import("fmt", "", "", 0, 1), idx) is None
    assert go_target("billing/charge.go", Import("github.com/other/money", "", "", 0, 1), idx) is None
    assert go_target("billing/charge.go", Import("example.com/acmex/money", "", "", 0, 1), idx) is None  # segments, not text


def test_a_nested_module_takes_the_longest_module_path():
    files = {**GO,
             "svc/go.mod": _mod("example.com/acme/svc"),
             "svc/x/x.go": _go("x", defs=[_def("Run")]),
             "svc/svc.go": _go("svc", defs=[_def("Root")]),
             "app/main.go": _go("main", imports=[Import("example.com/acme/svc/x", "", "", 0, 1),
                                                  Import("example.com/acme/svc", "", "", 0, 2)],
                                defs=[_def("main")], refs=[Ref("x.Run", 3, "main"), Ref("svc.Root", 4, "main")])}
    idx = Idx(files)
    assert go_target("app/main.go", Import("example.com/acme/svc/x", "", "", 0, 1), idx) == "svc/x"
    got = _edges("app/main.go", files["app/main.go"], idx)
    assert ("imports", "app/main.go#", "svc/x/x.go#", "exact") in got
    assert ("references", "app/main.go#main", "svc/x/x.go#Run", "heuristic") in got
    assert ("references", "app/main.go#main", "svc/svc.go#Root", "heuristic") in got


def test_two_go_mods_with_one_module_path_at_equal_distance_name_nothing():
    files = {"a/go.mod": _mod("example.com/m"), "b/go.mod": _mod("example.com/m"),
             "a/p/p.go": _go("p", defs=[_def("F")]), "b/p/p.go": _go("p", defs=[_def("F")])}
    assert go_target("c/main.go", Import("example.com/m/p", "", "", 0, 1), Idx(files)) is None
    assert go_target("a/main.go", Import("example.com/m/p", "", "", 0, 1), Idx(files)) == "a/p"


@pytest.mark.parametrize(("path", "bound"), [
    ("example.com/acme/money", "money"), ("example.com/acme/money/v2", "money"), ("gopkg.in/yaml.v3", ""),
    ("fmt", "fmt"), ("v2", "v2"), ("example.com/go-money", ""), ("example.com/v12", ""), ("a/b/v1x", "v1x"),
])
def test_the_go_binding_matches_the_walker(path, bound):
    assert go_binding(Import(path, "", "", 0, 1)) == bound == graph_syntax_go._binding(path)


def test_go_binding_of_an_alias_a_dot_and_a_blank_import():
    assert go_binding(Import("example.com/acme/money", "", "m", 0, 1)) == "m"
    assert go_binding(Import("example.com/acme/money", "*", "", 0, 1)) == ""
    assert go_binding(Import("example.com/acme/money", "", "_", 0, 1)) == ""


def test_a_major_version_import_binds_the_segment_before_it():
    files = {"go.mod": _mod("example.com/acme/v2"),
             "money/parse.go": _go("money", defs=[_def("Parse")]),
             "app/main.go": _go("main", imports=[Import("example.com/acme/v2/money", "", "", 0, 1)], defs=[_def("main")],
                                refs=[Ref("money.Parse", 2, "main")])}
    got = _edges("app/main.go", files["app/main.go"], Idx(files))
    assert ("imports", "app/main.go#", "money/parse.go#", "exact") in got
    v2 = {"go.mod": _mod("example.com/acme"),
          "money/v2/parse.go": _go("money", defs=[_def("Parse")]),
          "app/main.go": _go("main", imports=[Import("example.com/acme/money/v2", "", "", 0, 1)], defs=[_def("main")],
                             refs=[Ref("money.Parse", 2, "main")])}
    got = _edges("app/main.go", v2["app/main.go"], Idx(v2))
    assert ("imports", "app/main.go#", "money/v2/parse.go#", "exact") in got
    assert ("references", "app/main.go#main", "money/v2/parse.go#Parse", "heuristic") in got


def test_an_aliased_import_binds_its_alias_only():
    files = {**GO, "app/main.go": _go("main", imports=[Import("example.com/acme/money", "", "m", 0, 1)], defs=[_def("main")],
                                      refs=[Ref("m.Parse", 2, "main"), Ref("money.Unused", 3, "main")])}
    got = _edges("app/main.go", files["app/main.go"], Idx(files))
    assert {d for k, _, d, _ in got if k == "imports"} == {"money/parse.go#"}


def test_a_dot_import_resolves_an_unqualified_name():
    files = {**GO, "app/main.go": _go("main", imports=[Import("example.com/acme/money", "*", "", 0, 1)], defs=[_def("main")],
                                      refs=[Ref("Parse", 2, "main"), Ref("Rate.Add", 3, "main")])}
    got = _edges("app/main.go", files["app/main.go"], Idx(files))
    assert {d for k, _, d, _ in got if k == "imports"} == {"money/parse.go#", "money/rate.go#"}
    assert ("references", "app/main.go#main", "money/parse.go#Parse", "heuristic") in got
    assert ("references", "app/main.go#main", "money/rate.go#Rate.Add", "heuristic") in got


def test_a_blank_import_gives_no_edge():
    facts = _go("main", imports=[Import("example.com/acme/money", "", "_", 0, 1)], defs=[_def("main")],
                refs=[Ref("Parse", 2, "main"), Ref("money.Parse", 3, "main"), Ref("_.Parse", 4, "main")])
    files = {**GO, "app/main.go": facts}
    assert not [e for e in _edges("app/main.go", facts, Idx(files)) if e[0] != "contains"]
    assert not {k for k in wanted("app/main.go", facts) if "money" in k}


def test_the_own_package_comes_before_a_dot_import():
    files = {**GO,
             "app/parse.go": _go("main", defs=[_def("Parse")]),
             "app/main.go": _go("main", imports=[Import("example.com/acme/money", "*", "", 0, 1)], defs=[_def("main")],
                                refs=[Ref("Parse", 2, "main")])}
    got = _edges("app/main.go", files["app/main.go"], Idx(files))
    assert ("references", "app/main.go#main", "app/parse.go#Parse", "heuristic") in got
    assert not [e for e in got if e[0] == "imports" or e[2].startswith("money/")]


def test_a_capped_own_package_stops_the_lookup():
    # more than MAX_SAME_NAME files of the own package define the name: no edge, and never a fall-through to an import
    dups = {f"app/dup{i}.go": _go("main", defs=[_def("Dup")]) for i in range(MAX_SAME_NAME + 1)}
    user = _go("main", imports=[Import("example.com/acme/money", "*", "", 0, 1)], defs=[_def("main")], refs=[Ref("Dup", 2, "main")])
    files = {**GO, **dups, "money/dup.go": _go("money", defs=[_def("Dup")]), "app/main.go": user}
    got = _edges("app/main.go", user, Idx(files))
    assert not [e for e in got if e[0] in ("imports", "references")]
    eight = {f"app/dup{i}.go": _go("main", defs=[_def("Dup")]) for i in range(MAX_SAME_NAME)}
    files = {**GO, **eight, "money/dup.go": _go("money", defs=[_def("Dup")]), "app/main.go": user}
    got = _edges("app/main.go", user, Idx(files))
    assert len([e for e in got if e[0] == "references"]) == MAX_SAME_NAME
    assert not [e for e in got if e[0] == "imports"]


def test_more_than_max_same_name_files_of_an_imported_package_give_no_edge():
    nine = {f"lib/dup{i}.go": _go("lib", defs=[_def("Dup")]) for i in range(MAX_SAME_NAME + 1)}
    user = _go("main", imports=[Import("example.com/acme/lib", "", "", 0, 1)], defs=[_def("main")], refs=[Ref("lib.Dup", 2, "main")])
    files = {**GO, **nine, "app/main.go": user}
    assert not [e for e in _edges("app/main.go", user, Idx(files)) if e[0] in ("imports", "references")]


def test_a_test_file_is_never_a_target():
    files = {**GO,
             "money/fixtures_test.go": _go("money", defs=[_def("Fixture")]),
             "app/main.go": _go("main", imports=[Import("example.com/acme/money", "", "", 0, 1)], defs=[_def("main")],
                                refs=[Ref("money.Fixture", 2, "main")]),
             "money/parse_test.go": _go("money", defs=[_def("TestParse")], refs=[Ref("Fixture", 2, "TestParse"),
                                                                                    Ref("Parse", 3, "TestParse")])}
    assert not [e for e in _edges("app/main.go", files["app/main.go"], Idx(files)) if e[0] != "contains"]
    got = _edges("money/parse_test.go", files["money/parse_test.go"], Idx(files))
    assert {(k, d) for k, _, d, _ in got if k != "contains"} == {
        ("references", "money/parse.go#Parse"), ("tests", "money/parse.go#")}


def test_an_external_test_package_tests_through_its_import():
    files = {**GO, "money/parse_ext_test.go": _go("money_test", imports=[Import("example.com/acme/money", "", "", 0, 1)],
                                                  defs=[_def("TestParse")], refs=[Ref("money.Parse", 2, "TestParse")])}
    got = _edges("money/parse_ext_test.go", files["money/parse_ext_test.go"], Idx(files))
    assert ("imports", "money/parse_ext_test.go#", "money/parse.go#", "exact") in got
    assert ("tests", "money/parse_ext_test.go#", "money/parse.go#", "heuristic") in got


def test_every_key_resolve_asks_is_wanted_or_covered_by_a_wanted_directory():
    class Spy(Idx):
        asked: set[str] = set()

        def providers(self, key: str) -> list[str]:
            self.asked.add(key)
            return super().providers(key)

    for path in ("billing/charge.go", "billing/charge_test.go"):
        spy = Spy(GO)
        spy.asked = set()
        resolve("r", path, GO[path], spy)
        want = wanted(path, GO[path])
        assert spy.asked
        for key in spy.asked:
            if key.startswith("def:go:"):
                key = "godir:" + key[len("def:go:"):].rpartition(":")[0]
            assert key in want, key


def test_go_resolution_is_deterministic_and_coarse_is_heuristic():
    first = resolve("r", "billing/charge.go", GO["billing/charge.go"], Idx(GO))
    assert first == resolve("r", "billing/charge.go", GO["billing/charge.go"], Idx(GO))
    assert all(e.origin == "billing/charge.go" for e in first[1])
    _, edges = resolve("r", "billing/charge.go", GO["billing/charge.go"], Idx(GO), coarse=True)
    assert {e.kind for e in edges} >= {"imports", "references", "contains"}
    assert {e.confidence for e in edges} == {"heuristic"}


@pytest.mark.parametrize("module", ["", "/", "a//b", "./x", "../x", "a/../b", "example.com/acme/../../x", "x/", "\x00"])
def test_odd_stored_go_imports_never_raise_and_never_escape(module):
    facts = _go("main", imports=[Import(module, "", "", 0, 1), Import(module, "*", "", 0, 2)], defs=[_def("main")],
                refs=[Ref("x.F", 3, "main"), Ref("F", 4, "main")])
    files = {**GO, "app/main.go": facts}
    wanted("app/main.go", facts)
    _, edges = resolve("r", "app/main.go", facts, Idx(files))
    assert all(e.dst.startswith("r:") for e in edges)
    for idx in (Idx(files), Idx({**files, "m": _mod(module)})):
        target = go_target("app/main.go", Import(module, "", "", 0, 1), idx)
        assert target is None or not target.startswith(("/", "..")) and ".." not in target.split("/")
    assert go_target("app/main.go", Import("example.com/acme/../../x", "", "", 0, 1), Idx(files)) is None


def test_a_head_bound_by_more_than_max_same_name_imports_is_not_looked_up():
    import time

    from agentflow.tests.test_graph_resolve_jvm import Counting

    imports = [Import(f"example.com/acme/p{i}/x", "", "", 0, i + 1) for i in range(2_000)]
    big = _go("main", imports=imports, defs=[_def("main")], refs=[Ref(f"x.F{j}", 3, "main") for j in range(20_000)])
    files = {"go.mod": _mod("example.com/acme"), "p0/x/f.go": _go("x", defs=[_def("F0")]), "app/main.go": big}
    idx = Counting(files)
    started = time.monotonic()
    got = _edges("app/main.go", big, idx)
    assert time.monotonic() - started < 5
    assert not [e for e in got if e[0] in ("imports", "references")]
    assert idx.asked <= 4 * len(imports) + 2  # each import's module prefixes once, then the head once in the own directory
    few = _go("main", imports=imports[:MAX_SAME_NAME], defs=[_def("main")], refs=[Ref("x.F0", 3, "main")])
    got = _edges("app/main.go", few, Idx({**files, "app/main.go": few}))
    assert ("references", "app/main.go#main", "p0/x/f.go#F0", "heuristic") in got


def test_an_import_path_of_too_many_segments_names_nothing_and_wants_nothing():
    from agentflow.graph_resolve_go import MAX_GO_SEGMENTS

    long_path = "example.com/acme/" + "/".join(f"s{i}" for i in range(93))  # 95 segments
    user = _go("main", imports=[Import(long_path, "", "", 0, 1)], defs=[_def("main")], refs=[Ref("s92.F", 2, "main")])
    assert wanted("app/main.go", user) == {"godir:app", "godir:"}
    assert go_target("app/main.go", user.imports[0], Idx(GO)) is None
    ok_path = "example.com/acme/" + "/".join(f"s{i}" for i in range(MAX_GO_SEGMENTS - 2))
    ok = _go("main", imports=[Import(ok_path, "", "", 0, 1)], defs=[_def("main")])
    assert len([k for k in wanted("app/main.go", ok) if k.startswith("pkg:go/")]) == MAX_GO_SEGMENTS


def test_a_go_file_stops_resolving_references_at_the_lookup_budget():
    from agentflow.graph_resolve_core import MAX_LOOKUPS
    from agentflow.tests.test_graph_resolve_jvm import Counting

    dots = [Import(f"example.com/acme/p{i}", "*", "", 0, i + 1) for i in range(2_000)]
    refs = [Ref("F0", 3, "main")] + [Ref(f"G{j}", 3, "main") for j in range(100)] + [Ref("F1", 3, "main")]
    big = _go("main", imports=dots, defs=[_def("main")], refs=refs)
    files = {"go.mod": _mod("example.com/acme"), "p0/f.go": _go("p0", defs=[_def("F0")]),
             "p1/f.go": _go("p1", defs=[_def("F1")]), "app/main.go": big}
    idx = Counting(files)
    got = _edges("app/main.go", big, idx)
    assert ("references", "app/main.go#main", "p0/f.go#F0", "heuristic") in got
    assert not [e for e in got if e[2].startswith("p1/")]
    assert idx.asked <= MAX_LOOKUPS + 3 * len(dots)
