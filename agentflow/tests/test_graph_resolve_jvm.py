"""graph_resolve for Java and C#: namespace and type keys, the lookup order, and edges only to the files a file uses."""

from __future__ import annotations

from agentflow.graph_model import Def, Facts, Import, Ref
from agentflow.graph_resolve import provided, resolve, wanted
from agentflow.graph_resolve_core import MAX_SAME_NAME
from agentflow.graph_resolve_jvm import namespace_targets
from agentflow.tests.test_graph_resolve import Idx, _edges


def _java(package, imports=(), defs=(), refs=()):
    return Facts(lang="java", package=package, imports=tuple(imports), defs=tuple(defs), refs=tuple(refs))


def _cs(package, imports=(), defs=(), refs=()):
    return Facts(lang="csharp", package=package, imports=tuple(imports), defs=tuple(defs), refs=tuple(refs))


def _cls(name, line=1): return Def(name, "class", line, line, "", "", True)
def _meth(name, line=2): return Def(name, "method", line, line, "", "", True)


JAVA = {
    "money/Money.java": _java("org.acme.money", defs=[_cls("Money"), _meth("Money.of")]),
    "core/Checks.java": _java("org.acme.core", defs=[_cls("Checks"), _meth("Checks.require")]),
    "core/Ledger.java": _java("org.acme.core", defs=[_cls("Ledger")]),
    "core/Unused.java": _java("org.acme.core", defs=[_cls("Unused")]),
    "billing/Tax.java": _java("org.acme.billing", defs=[_cls("Tax")]),
    "billing/Biller.java": _java("org.acme.billing",
        imports=[Import("org.acme.money", "Money", "Money", 0, 1), Import("org.acme.core", "*", "", 0, 2),
                 Import("org.acme.core.Checks", "require", "require", 1, 3), Import("java.util", "*", "", 0, 4)],
        defs=[_cls("Biller", 5), _meth("Biller.bill", 6)],
        refs=[Ref("Money.of", 6, "Biller.bill"), Ref("Ledger", 5, "Biller"), Ref("require", 7, "Biller.bill"),
              Ref("Tax", 8, "Biller.bill"), Ref("List", 9, "Biller.bill")]),
}


def test_java_imports_name_the_files_used():
    idx = Idx(JAVA)
    got = _edges("billing/Biller.java", JAVA["billing/Biller.java"], idx)
    assert {(k, s, d) for k, s, d, _ in got if k == "imports"} == {
        ("imports", "billing/Biller.java#", "money/Money.java#"), ("imports", "billing/Biller.java#", "core/Ledger.java#"),
        ("imports", "billing/Biller.java#", "core/Checks.java#")}          # never core/Unused.java, never java.util
    assert ("references", "billing/Biller.java#Biller.bill", "billing/Tax.java#Tax", "heuristic") in got
    assert ("references", "billing/Biller.java#Biller.bill", "core/Checks.java#Checks.require", "heuristic") in got
    assert not any(d.startswith("billing/Tax.java") for k, _, d, _ in got if k == "imports")


def test_java_references_and_import_confidence():
    got = _edges("billing/Biller.java", JAVA["billing/Biller.java"], Idx(JAVA))
    assert ("references", "billing/Biller.java#Biller.bill", "money/Money.java#Money.of", "heuristic") in got
    assert ("references", "billing/Biller.java#Biller", "core/Ledger.java#Ledger", "heuristic") in got
    assert {c for k, _, _, c in got if k == "imports"} == {"exact"}
    assert not [e for e in got if e[0] == "tests"]


def test_java_and_csharp_keys():
    assert provided("billing/Biller.java", JAVA["billing/Biller.java"]) == {
        "path:billing/Biller.java", "ns:java:org.acme.billing", "type:java:org.acme.billing.Biller"}
    assert wanted("billing/Biller.java", JAVA["billing/Biller.java"]) == {
        "type:java:org.acme.money.Money", "ns:java:org.acme.core", "type:java:org.acme.core.Checks", "ns:java:java.util",
        "ns:java:org.acme.billing", "type:java:org.acme.core", "type:java:java.util"}  # a `*` may name a type's nested types
    nested = _java("a.b", defs=[_cls("Outer"), _cls("Outer.Inner", 2), _meth("Outer.run", 3)])
    assert provided("a/b/Outer.java", nested) == {"path:a/b/Outer.java", "ns:java:a.b", "type:java:a.b.Outer", "type:java:a.b.Outer.Inner"}
    loose = _java("", defs=[_cls("Main")])
    assert provided("Main.java", loose) == {"path:Main.java", "ns:java:", "type:java:Main"}
    assert wanted("Main.java", loose) == {"ns:java:"}
    cs = _cs("Acme.Billing.Api", imports=[Import("Acme.Money", "*", "", 0, 1), Import("Acme.Core", "Clock", "Clk", 0, 2),
                                          Import("Acme.Core.Guard", "*", "", 1, 3)], defs=[_cls("Endpoint")])
    assert provided("Api/Endpoint.cs", cs) == {"path:Api/Endpoint.cs", "ns:csharp:Acme.Billing.Api", "type:csharp:Acme.Billing.Api.Endpoint",
                                               "entname:endpoint"}  # K9e: a C# class may be a table's model
    assert wanted("Api/Endpoint.cs", cs) == {
        "ns:csharp:Acme.Money", "type:csharp:Acme.Core.Clock", "type:csharp:Acme.Core.Guard",
        "ns:csharp:Acme.Billing.Api", "ns:csharp:Acme.Billing", "ns:csharp:Acme"}


def test_a_change_in_an_imported_namespace_reaches_the_importer():
    # the build re-resolves every path that wants a key a changed path provided before or provides now (Task 11 builds it)
    importer = wanted("billing/Biller.java", JAVA["billing/Biller.java"])
    assert "ns:java:org.acme.core" in importer
    assert importer & provided("core/Unused.java", JAVA["core/Unused.java"])
    assert importer & provided("core/New.java", _java("org.acme.core", defs=[_cls("New")]))
    assert not importer & provided("other/Thing.java", _java("org.acme.other", defs=[_cls("Thing")]))


def test_namespace_targets():
    idx = Idx(JAVA)
    assert namespace_targets("java", "org.acme.core", "Ledger", "x/X.java", idx) == ["core/Ledger.java"]
    assert namespace_targets("java", "org.acme.core", "Ledger", "core/Ledger.java", idx) == []
    assert namespace_targets("java", "org.acme.core", "Nope", "x/X.java", idx) == []
    assert namespace_targets("csharp", "org.acme.core", "Ledger", "x/X.java", idx) == []
    assert MAX_SAME_NAME == 8


CS = {
    "Money/Money.cs": _cs("Acme.Money", defs=[_cls("Money"), _meth("Money.Of")]),
    "Money/Rate.cs": _cs("Acme.Money", defs=[_cls("Rate")]),
    "Core/Clock.cs": _cs("Acme.Core", defs=[_cls("Clock"), _meth("Clock.Now")]),
    "Core/Guard.cs": _cs("Acme.Core", defs=[_cls("Guard"), _meth("Guard.NotNull")]),
    "Billing/Tax.cs": _cs("Acme.Billing", defs=[_cls("Tax")]),
    "Billing/Biller.cs": _cs("Acme.Billing", defs=[_cls("Biller"), _meth("Biller.Bill")]),
    "Billing/Biller.Load.cs": _cs("Acme.Billing", defs=[_cls("Biller"), _meth("Biller.Load")]),
    "Billing/Api/Endpoint.cs": _cs("Acme.Billing.Api",
        imports=[Import("Acme.Money", "*", "", 0, 1), Import("Acme.Core", "Clock", "Clk", 0, 2),
                 Import("Acme.Core.Guard", "*", "", 1, 3), Import("System.Linq", "*", "", 0, 4)],
        defs=[_cls("Endpoint", 5), _meth("Endpoint.Post", 6)],
        refs=[Ref("Money.Of", 7, "Endpoint.Post"), Ref("Clk.Now", 8, "Endpoint.Post"), Ref("NotNull", 9, "Endpoint.Post"),
              Ref("Tax", 10, "Endpoint.Post"), Ref("Biller.Bill", 11, "Endpoint.Post"), Ref("Enumerable", 12, "Endpoint.Post")]),
    "Web/Page.cs": _cs("Acme.Web", imports=[Import("Acme.Billing", "*", "", 0, 1)], defs=[_cls("Page")],
                       refs=[Ref("Biller", 2, "Page")]),
}


def test_csharp_usings_alias_static_and_the_enclosing_namespace():
    got = _edges("Billing/Api/Endpoint.cs", CS["Billing/Api/Endpoint.cs"], Idx(CS))
    assert {d for k, _, d, _ in got if k == "imports"} == {"Money/Money.cs#", "Core/Clock.cs#", "Core/Guard.cs#"}  # never Rate.cs
    src = "Billing/Api/Endpoint.cs#Endpoint.Post"
    assert {(d, c) for k, s, d, c in got if k == "references" and s == src} == {
        ("Money/Money.cs#Money.Of", "heuristic"), ("Core/Clock.cs#Clock.Now", "heuristic"), ("Core/Guard.cs#Guard.NotNull", "heuristic"),
        ("Billing/Tax.cs#Tax", "heuristic"), ("Billing/Biller.cs#Biller.Bill", "heuristic"), ("Billing/Biller.Load.cs#Biller", "heuristic")}


def test_a_partial_type_in_two_files_gives_both_the_edge():
    got = _edges("Web/Page.cs", CS["Web/Page.cs"], Idx(CS))
    assert {d for k, _, d, _ in got if k == "imports"} == {"Billing/Biller.cs#", "Billing/Biller.Load.cs#"}
    assert {d for k, _, d, _ in got if k == "references"} == {"Billing/Biller.cs#Biller", "Billing/Biller.Load.cs#Biller"}


def _many(count: int, lang_facts) -> dict[str, Facts]:
    return {f"lib{i}/Dup.java": lang_facts for i in range(count)}


def test_more_than_max_same_name_files_give_no_edge():
    user = _java("org.app", imports=[Import("org.lib", "*", "", 0, 1)], defs=[_cls("App")], refs=[Ref("Dup", 2, "App")])
    nine = {**_many(MAX_SAME_NAME + 1, _java("org.lib", defs=[_cls("Dup")])), "app/App.java": user}
    assert not [e for e in _edges("app/App.java", user, Idx(nine)) if e[0] in ("imports", "references")]
    eight = {**_many(MAX_SAME_NAME, _java("org.lib", defs=[_cls("Dup")])), "app/App.java": user}
    assert len([e for e in _edges("app/App.java", user, Idx(eight)) if e[0] == "imports"]) == MAX_SAME_NAME
    own = _java("org.lib", defs=[_cls("App")], refs=[Ref("Dup", 2, "App")])
    nine_own = {**_many(MAX_SAME_NAME + 1, _java("org.lib", defs=[_cls("Dup")])), "app/App.java": own}
    assert not [e for e in _edges("app/App.java", own, Idx(nine_own)) if e[0] == "references"]


def test_java_files_with_no_package_resolve_each_other():
    files = {
        "Main.java": _java("", defs=[_cls("Main"), _meth("Main.main")], refs=[Ref("Helper.help", 3, "Main.main")]),
        "Helper.java": _java("", defs=[_cls("Helper"), _meth("Helper.help")]),
        "lib/Other.java": _java("org.lib", defs=[_cls("Helper")]),
    }
    got = _edges("Main.java", files["Main.java"], Idx(files))
    assert ("references", "Main.java#Main.main", "Helper.java#Helper.help", "heuristic") in got
    assert not [e for e in got if e[0] == "imports"]


def test_the_own_namespace_comes_before_a_namespace_import():
    files = {
        "core/Ledger.java": _java("org.acme.core", defs=[_cls("Ledger")]),
        "billing/Ledger.java": _java("org.acme.billing", defs=[_cls("Ledger")]),
        "billing/Biller.java": _java("org.acme.billing", imports=[Import("org.acme.core", "*", "", 0, 1)],
                                     defs=[_cls("Biller")], refs=[Ref("Ledger", 2, "Biller")]),
    }
    got = _edges("billing/Biller.java", files["billing/Biller.java"], Idx(files))
    assert ("references", "billing/Biller.java#Biller", "billing/Ledger.java#Ledger", "heuristic") in got
    assert not [e for e in got if e[0] == "imports" or e[2].startswith("core/")]


def test_a_single_type_import_comes_before_the_own_namespace():
    files = {
        "core/Ledger.java": _java("org.acme.core", defs=[_cls("Ledger")]),
        "billing/Ledger.java": _java("org.acme.billing", defs=[_cls("Ledger")]),
        "billing/Biller.java": _java("org.acme.billing", imports=[Import("org.acme.core", "Ledger", "Ledger", 0, 1)],
                                     defs=[_cls("Biller")], refs=[Ref("Ledger", 2, "Biller")]),
    }
    got = _edges("billing/Biller.java", files["billing/Biller.java"], Idx(files))
    assert ("imports", "billing/Biller.java#", "core/Ledger.java#", "exact") in got
    assert ("references", "billing/Biller.java#Biller", "core/Ledger.java#Ledger", "heuristic") in got
    assert not [e for e in got if e[2].startswith("billing/Ledger")]


def test_an_import_of_an_unused_type_still_imports_it():
    files = {"core/Ledger.java": _java("org.acme.core", defs=[_cls("Ledger")]),
             "billing/Biller.java": _java("org.acme.billing", imports=[Import("org.acme.core", "Ledger", "Ledger", 0, 1)],
                                          defs=[_cls("Biller")])}
    assert {d for k, _, d, _ in _edges("billing/Biller.java", files["billing/Biller.java"], Idx(files)) if k == "imports"} == {
        "core/Ledger.java#"}


def test_a_nested_type_import_finds_the_outer_file():
    files = {"a/Outer.java": _java("a", defs=[_cls("Outer"), _cls("Outer.Inner", 2), _meth("Outer.Inner.go", 3)]),
             "b/User.java": _java("b", imports=[Import("a.Outer", "Inner", "Inner", 0, 1)], defs=[_cls("User")],
                                  refs=[Ref("Inner.go", 2, "User")])}
    got = _edges("b/User.java", files["b/User.java"], Idx(files))
    assert ("imports", "b/User.java#", "a/Outer.java#", "exact") in got
    assert ("references", "b/User.java#User", "a/Outer.java#Outer.Inner.go", "heuristic") in got


def test_an_on_demand_import_of_a_types_nested_types():
    outer = _java("a", defs=[_cls("Outer"), _cls("Outer.Inner", 2)])
    user = _java("b", imports=[Import("a.Outer", "*", "", 0, 1)], defs=[_cls("User")], refs=[Ref("Inner", 2, "User")])
    files = {"a/Outer.java": outer, "b/User.java": user}
    got = _edges("b/User.java", user, Idx(files))
    assert ("imports", "b/User.java#", "a/Outer.java#", "exact") in got
    assert ("references", "b/User.java#User", "a/Outer.java#Outer.Inner", "heuristic") in got
    assert wanted("b/User.java", user) & provided("a/Outer.java", outer)  # a change to Outer re-resolves User


def test_every_edge_from_coarse_jvm_facts_is_heuristic():
    files = dict(JAVA)
    nodes, edges = resolve("r", "billing/Biller.java", JAVA["billing/Biller.java"], Idx(files), coarse=True)
    assert {e.kind for e in edges} >= {"imports", "references", "contains"}
    assert {e.confidence for e in edges} == {"heuristic"}


def test_a_test_in_the_same_package_tests_its_subject_without_an_import():
    files = {**JAVA, "core/LedgerTest.java": _java("org.acme.core", defs=[_cls("LedgerTest"), _meth("LedgerTest.posts")],
                                                    refs=[Ref("Ledger", 3, "LedgerTest.posts")])}
    got = _edges("core/LedgerTest.java", files["core/LedgerTest.java"], Idx(files))
    assert ("tests", "core/LedgerTest.java#", "core/Ledger.java#", "heuristic") in got
    assert ("references", "core/LedgerTest.java#LedgerTest.posts", "core/Ledger.java#Ledger", "heuristic") in got
    assert not [e for e in got if e[0] == "imports"]


def test_a_test_imports_and_tests_through_a_namespace_import_but_does_not_test_a_test():
    files = {**JAVA,
             "core/LedgerFixtures.java": _java("org.acme.core", defs=[_cls("LedgerFixtures")]),
             "core/BaseTest.java": _java("org.acme.core", defs=[_cls("BaseTest")]),
             "it/BillingIT.java": _java("org.acme.it", imports=[Import("org.acme.core", "*", "", 0, 1)], defs=[_cls("BillingIT")],
                                        refs=[Ref("Ledger", 2, "BillingIT"), Ref("BaseTest", 3, "BillingIT")])}
    got = _edges("it/BillingIT.java", files["it/BillingIT.java"], Idx(files))
    assert {d for k, _, d, _ in got if k == "imports"} == {"core/Ledger.java#", "core/BaseTest.java#"}
    assert {d for k, _, d, _ in got if k == "tests"} == {"core/Ledger.java#"}


def test_resolution_is_deterministic_and_has_the_path_as_origin():
    first = resolve("r", "Billing/Api/Endpoint.cs", CS["Billing/Api/Endpoint.cs"], Idx(CS))
    assert first == resolve("r", "Billing/Api/Endpoint.cs", CS["Billing/Api/Endpoint.cs"], Idx(CS))
    assert all(e.origin == "Billing/Api/Endpoint.cs" for e in first[1])


def test_every_key_resolve_asks_is_wanted_or_covered_by_a_wanted_namespace():
    class Spy(Idx):
        asked: set[str] = set()

        def providers(self, key: str) -> list[str]:
            self.asked.add(key)
            return super().providers(key)

    for files, path in ((JAVA, "billing/Biller.java"), (CS, "Billing/Api/Endpoint.cs"), (CS, "Web/Page.cs")):
        spy = Spy(files)
        spy.asked = set()
        resolve("r", path, files[path], spy)
        want = wanted(path, files[path])
        for key in spy.asked:
            kind, lang, name = key.split(":", 2)
            assert key in want or f"ns:{lang}:{name.rpartition('.')[0]}" in want, key


def _parts(count: int, make) -> dict[str, Facts]:
    return {f"part{i}/Foo.{'java' if make is _java else 'cs'}": make("App", defs=[_cls("Foo")]) for i in range(count)}


def test_a_capped_own_namespace_stops_the_lookup():
    # more than MAX_SAME_NAME files of the own namespace declare the name: no edge, never a fall-through to an import
    for make, ext in ((_java, "java"), (_cs, "cs")):
        user = make("App", imports=[Import("Other", "*", "", 0, 1)], defs=[_cls("User")], refs=[Ref("Foo", 2, "User")])
        other = {f"other/Foo.{ext}": make("Other", defs=[_cls("Foo")])}
        files = {**_parts(MAX_SAME_NAME + 1, make), **other, f"app/User.{ext}": user}
        assert not [e for e in _edges(f"app/User.{ext}", user, Idx(files)) if e[0] in ("imports", "references")], ext
        files = {**_parts(MAX_SAME_NAME, make), **other, f"app/User.{ext}": user}
        got = _edges(f"app/User.{ext}", user, Idx(files))
        assert len([e for e in got if e[0] == "references"]) == MAX_SAME_NAME, ext
        assert not [e for e in got if e[0] == "imports" or e[2].startswith("other/")], ext


def test_a_capped_enclosing_csharp_namespace_stops_the_lookup():
    user = _cs("App.Web", imports=[Import("Other", "*", "", 0, 1)], defs=[_cls("Page")], refs=[Ref("Foo", 2, "Page")])
    files = {**_parts(MAX_SAME_NAME + 1, _cs), "other/Foo.cs": _cs("Other", defs=[_cls("Foo")]), "web/Page.cs": user}
    assert not [e for e in _edges("web/Page.cs", user, Idx(files)) if e[0] in ("imports", "references")]


class Counting(Idx):
    def __init__(self, facts, unparsed=()):
        super().__init__(facts, unparsed)
        self.asked = 0

    def providers(self, key: str) -> list[str]:
        self.asked += 1
        return super().providers(key)


def test_a_file_of_many_namespace_imports_and_references_stays_within_the_lookup_budget():
    import time

    from agentflow.graph_resolve_core import MAX_LOOKUPS

    declared = {f"p{i}/T.java": _java(f"p{i}", defs=[_cls(f"Q{i}")]) for i in range(1_000)}
    stars = [Import(f"p{i}", "*", "", 0, i + 1) for i in range(2_000)]  # p1000.. p1999 are declared by no file
    refs = [Ref("Q0", 3, "Big")] + [Ref(f"T{j}", 3, "Big") for j in range(20_000)] + [Ref("Q1", 3, "Big")]
    big = _java("big", imports=stars, defs=[_cls("Big")], refs=refs)
    idx = Counting({**declared, "big/Big.java": big})
    started = time.monotonic()
    got = _edges("big/Big.java", big, idx)
    assert time.monotonic() - started < 5
    assert idx.asked <= MAX_LOOKUPS + 2 * len(stars) + 1  # the imports' own lookups, then the budget for references
    assert ("references", "big/Big.java#Big", "p0/T.java#Q0", "heuristic") in got  # made before the budget ran out
    assert not [e for e in got if e[2].startswith("p1/")]  # the references after it are not resolved


def test_an_import_of_an_undeclared_namespace_costs_one_lookup():
    stars = [Import(f"n{i}", "*", "", 0, i + 1) for i in range(2_000)]
    refs = [Ref(f"T{j}", 3, "Big") for j in range(20_000)]
    for make, ext, per_import in ((_cs, "cs", 1), (_java, "java", 2)):  # Java also asks for a type whose nested types `*` takes
        big = make("big", imports=stars, defs=[_cls("Big")], refs=refs)
        idx = Counting({f"big/Big.{ext}": big})
        assert not [e for e in _edges(f"big/Big.{ext}", big, idx) if e[0] in ("imports", "references")]
        assert idx.asked <= per_import * len(stars) + 1, ext  # +1: the own namespace
