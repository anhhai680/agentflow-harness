"""The linker joins one repository's offer to another's ask with no file, store or clock."""

from __future__ import annotations

from agentflow.graph_link import (
    ROWS_PER_PAIR,
    Ask,
    Module,
    Offer,
    Package,
    Proto,
    Row,
    Want,
    import_line,
    link,
    matching,
    nearest_package,
    package_index,
    package_of,
    safe_path,
)
from agentflow.graph_model import Facts, Import


def _imp(module: str, name: str = "", alias: str = "", level: int = 0, line: int = 1) -> Import:
    return Import(module=module, name=name, alias=alias, level=level, line=line)


def _summary(rows):
    return [(r.grain, r.key, r.consumer_path, r.line, r.provider_path, r.package_path, r.confidence) for r in rows]


def test_pypi_package_and_module_rows():
    offer = Offer("lib", (Package("pkg:pypi/toylib", "pyproject.toml"),),
                  (Module("py:toylib.greet", "toylib/greet.py", "pkg:pypi/toylib", False),))
    ask = Ask("app", (Want("pkg:pypi/toylib", "pyproject.toml", 1, False),),
              (Want("py:toylib.greet", "app/main.py", 3, False),))
    rows, note = link(offer, ask)
    assert [(r.grain, r.consumer_path, r.line, r.provider_path, r.confidence) for r in rows] == [
        ("module", "app/main.py", 3, "toylib/greet.py", "exact"),
        ("package", "pyproject.toml", 1, "pyproject.toml", "exact")] and note == ""
    assert {(r.provider, r.consumer) for r in rows} == {("lib", "app")}
    module_row = rows[0]
    assert (module_row.key, module_row.package_path) == ("py:toylib.greet", "pyproject.toml")


def test_npm_rows_name_the_importing_file():
    offer = Offer("lib", (Package("pkg:npm/toy-greet", "package.json"),), ())
    ask = Ask("web", (Want("pkg:npm/toy-greet", "package.json", 1, False),),
              (Want("pkg:npm/toy-greet", "web.js", 1, False),))
    rows, _ = link(offer, ask)
    assert _summary(rows) == [
        ("package", "pkg:npm/toy-greet", "package.json", 1, "package.json", "package.json", "exact"),
        ("package", "pkg:npm/toy-greet", "web.js", 1, "package.json", "package.json", "exact"),
    ]
    assert link(offer, Ask("web", (), (Want("pkg:npm/other", "web.js", 1, False),))) == ((), "")


def test_go_rows_name_the_importing_file():
    offer = Offer("lib", (Package("pkg:go/example.com/lib", "go.mod"),), ())
    ask = Ask("svc", (), (
        Want("pkg:go/example.com", "cmd/main.go", 4, False),  # a prefix the provider does not offer
        Want("pkg:go/example.com/lib", "cmd/main.go", 4, False),
        Want("pkg:go/example.com/lib/sub", "cmd/main.go", 5, False),  # not the module's key
    ))
    rows, _ = link(offer, ask)
    assert _summary(rows) == [("package", "pkg:go/example.com/lib", "cmd/main.go", 4, "go.mod", "go.mod", "exact")]


def test_maven_module_rows_need_the_dependency():
    offer = Offer("lib", (Package("pkg:maven/com.toy:lib", "pom.xml"),),
                  (Module("ns:java:com.toy", "src/com/toy/Lib.java", "pkg:maven/com.toy:lib", False),))
    wants = (Want("ns:java:com.toy", "src/App.java", 2, False),)
    needs = (Want("pkg:maven/com.toy:lib", "pom.xml", 1, False),)
    rows, _ = link(offer, Ask("app", needs, wants))
    assert sorted(_summary(rows)) == sorted([
        ("module", "ns:java:com.toy", "src/App.java", 2, "src/com/toy/Lib.java", "pom.xml", "exact"),
        ("package", "pkg:maven/com.toy:lib", "pom.xml", 1, "pom.xml", "pom.xml", "exact"),
    ])
    assert link(offer, Ask("app", (), wants)) == ((), "")


def test_nuget_module_rows_need_the_dependency():
    offer = Offer("lib", (Package("pkg:nuget/Toy.Lib", "Lib/Lib.csproj"),),
                  (Module("type:csharp:Toy.Lib.Greeter", "Lib/Greeter.cs", "pkg:nuget/Toy.Lib", False),))
    wants = (Want("type:csharp:Toy.Lib.Greeter", "App/Program.cs", 7, False),)
    rows, _ = link(offer, Ask("app", (Want("pkg:nuget/Toy.Lib", "App/App.csproj", 1, False),), wants))
    assert sorted(_summary(rows)) == sorted([
        ("module", "type:csharp:Toy.Lib.Greeter", "App/Program.cs", 7, "Lib/Greeter.cs", "Lib/Lib.csproj", "exact"),
        ("package", "pkg:nuget/Toy.Lib", "App/App.csproj", 1, "Lib/Lib.csproj", "Lib/Lib.csproj", "exact"),
    ])
    assert link(offer, Ask("app", (), wants)) == ((), "")


def test_no_module_row_without_a_package_dependency():
    offer = Offer("lib", (Package("pkg:pypi/toylib", "pyproject.toml"),),
                  (Module("py:config", "toylib/config.py", "pkg:pypi/toylib", False),))
    ask = Ask("app", (Want("pkg:pypi/other", "pyproject.toml", 1, False),),
              (Want("py:config", "app/main.py", 1, False),))
    assert link(offer, ask) == ((), "")


def test_module_rows_only_for_the_depended_package():
    offer = Offer(
        "lib",
        (Package("pkg:pypi/one", "one/pyproject.toml"), Package("pkg:pypi/two", "two/pyproject.toml")),
        (Module("py:one.a", "one/one/a.py", "pkg:pypi/one", False),
         Module("py:two.b", "two/two/b.py", "pkg:pypi/two", False)),
    )
    ask = Ask("app", (Want("pkg:pypi/one", "pyproject.toml", 1, False),),
              (Want("py:one.a", "app/x.py", 1, False), Want("py:two.b", "app/x.py", 2, False)))
    rows, _ = link(offer, ask)
    assert [(r.grain, r.key, r.package_path) for r in rows] == [
        ("module", "py:one.a", "one/pyproject.toml"),
        ("package", "pkg:pypi/one", "one/pyproject.toml"),
    ]


def test_a_module_key_of_another_ecosystems_package_gives_no_row():
    offer = Offer("lib", (Package("pkg:npm/toylib", "package.json"),),
                  (Module("py:toylib", "toylib/__init__.py", "pkg:npm/toylib", False),))
    ask = Ask("app", (Want("pkg:npm/toylib", "package.json", 1, False),), (Want("py:toylib", "a.py", 1, False),))
    assert [r.grain for r in link(offer, ask)[0]] == ["package"]


def test_a_key_two_provider_files_offer_gives_no_row():
    offer = Offer("lib", (Package("pkg:pypi/toylib", "pyproject.toml"),), (
        Module("py:toylib.util", "toylib/util.py", "pkg:pypi/toylib", False),
        Module("py:toylib.util", "toylib/util/__init__.py", "pkg:pypi/toylib", False),
    ))
    ask = Ask("app", (Want("pkg:pypi/toylib", "pyproject.toml", 1, False),), (Want("py:toylib.util", "m.py", 1, False),))
    rows, _ = link(offer, ask)
    assert [r.grain for r in rows] == ["package"]


def test_a_coarse_consumer_file_gives_heuristic():
    offer = Offer("lib", (Package("pkg:maven/a:b", "pom.xml"),),
                  (Module("ns:java:a.b", "A.java", "pkg:maven/a:b", False),))
    ask = Ask("app", (Want("pkg:maven/a:b", "pom.xml", 1, False),), (Want("ns:java:a.b", "B.java", 3, True),))
    by_grain = {r.grain: r.confidence for r in link(offer, ask)[0]}
    assert by_grain == {"module": "heuristic", "package": "exact"}


def test_a_coarse_provider_module_gives_heuristic():
    offer = Offer("lib", (Package("pkg:maven/a:b", "pom.xml"),),
                  (Module("ns:java:a.b", "A.kt", "pkg:maven/a:b", True),))
    ask = Ask("app", (Want("pkg:maven/a:b", "pom.xml", 1, False),), (Want("ns:java:a.b", "B.java", 3, False),))
    by_grain = {r.grain: r.confidence for r in link(offer, ask)[0]}
    assert by_grain == {"module": "heuristic", "package": "exact"}


def test_a_repository_is_never_linked_with_itself():
    offer = Offer("same", (Package("pkg:pypi/toylib", "pyproject.toml"),), ())
    ask = Ask("same", (Want("pkg:pypi/toylib", "pyproject.toml", 1, False),), ())
    assert link(offer, ask) == ((), "")


def test_rows_past_the_cap_are_counted():
    offer = Offer("lib", (Package("pkg:npm/p", "package.json"),), ())
    ask = Ask("web", (), tuple(Want("pkg:npm/p", f"f{i}.js", 1, False) for i in range(3)))
    rows, note = link(offer, ask, cap=2)
    assert [r.consumer_path for r in rows] == ["f0.js", "f1.js"] and note == "1 rows past the cap of 2"
    assert ROWS_PER_PAIR == 5000
    rows, note = link(offer, ask)
    assert len(rows) == 3 and note == ""


def test_rows_are_ordered():
    offer = Offer("lib", (Package("pkg:npm/p", "package.json"), Package("pkg:npm/q", "q/package.json")), ())
    ask = Ask("web", (Want("pkg:npm/q", "package.json", 1, False),), (
        Want("pkg:npm/q", "b.js", 2, False),
        Want("pkg:npm/p", "b.js", 2, False),
        Want("pkg:npm/p", "b.js", 1, False),
        Want("pkg:npm/p", "a.js", 9, False),
    ))
    rows, _ = link(offer, ask)
    assert [(r.consumer_path, r.line, r.key) for r in rows] == [
        ("a.js", 9, "pkg:npm/p"),
        ("b.js", 1, "pkg:npm/p"),
        ("b.js", 2, "pkg:npm/p"),
        ("b.js", 2, "pkg:npm/q"),
        ("package.json", 1, "pkg:npm/q"),
    ]


def _row(**over) -> Row:
    base = {"provider": "lib", "provider_path": "toylib/greet.py", "package_path": "pyproject.toml", "key": "py:toylib.greet",
            "grain": "module", "consumer": "app", "consumer_path": "app/main.py", "line": 3, "confidence": "exact"}
    return Row(**{**base, **over})


def test_matching_by_module_path_and_by_package_folder():
    module_row = _row()
    package_row = _row(grain="package", key="pkg:pypi/toylib", provider_path="sub/pyproject.toml",
                       package_path="sub/pyproject.toml")
    root_package = _row(grain="package", key="pkg:go/x", provider_path="go.mod", package_path="go.mod")
    rows = [module_row, package_row, root_package]
    assert matching(rows, {"toylib/greet.py"}) == [module_row, root_package]  # the root manifest's folder holds all
    assert matching(rows, {"sub/deep/x.py"}) == [package_row, root_package]
    assert matching(rows, {"sub/pyproject.toml"}) == [package_row, root_package]
    assert matching([module_row, package_row], {"other/x.py"}) == []
    assert matching([package_row], {"subway/x.py"}) == []  # a folder prefix is not a folder
    assert matching([module_row], {"pyproject.toml"}) == []  # a module row matches only its own file


def test_package_of_picks_the_nearest_manifest_of_the_ecosystem():
    pkgs = [Package("pkg:pypi/root", "pyproject.toml"), Package("pkg:pypi/sub", "sub/pyproject.toml"),
            Package("pkg:npm/web", "sub/web/package.json")]
    assert package_of("sub/a/b.py", pkgs, "pypi") == pkgs[1]
    assert package_of("top.py", pkgs, "pypi") == pkgs[0]
    assert package_of("sub/web/x.js", pkgs, "npm") == pkgs[2]
    assert package_of("other/x.js", pkgs, "npm") is None
    assert package_of("sub/a.cs", pkgs, "nuget") is None


def test_the_package_index_gives_what_package_of_gives():
    pkgs = [Package("pkg:pypi/root", "pyproject.toml"), Package("pkg:pypi/sub", "sub/pyproject.toml"),
            Package("pkg:pypi/sub", "sub/setup.cfg"), Package("pkg:pypi/twin", "two/pyproject.toml"),
            Package("pkg:pypi/other", "two/setup.cfg"), Package("pkg:npm/web", "sub/web/package.json"),
            Package("pkg:pypi/deep", "sub/a/b/pyproject.toml")]
    index = package_index(pkgs)
    for path in ("sub/a/b.py", "sub/a/b/c/d.py", "top.py", "sub/web/x.js", "two/x.py", "subway/x.py", "", "sub/x.py",
                 "sub/a/b/x.py", "other/x.js"):
        for ecosystem in ("pypi", "npm", "nuget"):
            assert nearest_package(path, index, ecosystem) == package_of(path, pkgs, ecosystem), (path, ecosystem)
    assert nearest_package("sub/x.py", index, "pypi") == pkgs[1]  # the same key twice: the lowest path
    assert nearest_package("two/x.py", index, "pypi") is None  # two keys at the nearest folder: none


def test_one_key_offered_by_many_files_and_wanted_by_many_joins_in_linear_time():  # Security M2
    import time

    many = 20_000
    offer = Offer("lib", (Package("pkg:pypi/lib", "pyproject.toml"),),
                  tuple(Module("py:lib.x", f"m{i}.py", "pkg:pypi/lib", False) for i in range(many)))
    ask = Ask("app", (Want("pkg:pypi/lib", "pyproject.toml", 1, False),),
              tuple(Want("py:lib.x", f"w{i}.py", 1, False) for i in range(many)))
    started = time.monotonic()
    rows, _ = link(offer, ask)
    assert time.monotonic() - started < 5
    assert [r.grain for r in rows] == ["package"]  # a key two files offer gives no module row


def test_import_line_finds_the_naming_import():
    facts = Facts(lang="python", imports=(
        _imp("a.b", alias="a", line=9),
        _imp("a", name="b", alias="b", line=4),
        _imp("c", line=2),
    ))
    assert import_line(facts, "py:a.b") == 4
    assert import_line(facts, "py:c") == 2
    assert import_line(facts, "py:zzz") == 1
    assert import_line(Facts(lang="python", imports=(_imp("a.b.c", alias="a", line=6),)), "py:a.b") == 6


def test_import_line_for_the_other_ecosystems():
    js = Facts(lang="javascript", imports=(_imp("toy-greet/sub", line=5), _imp("@s/n", line=3)))
    assert import_line(js, "pkg:npm/toy-greet") == 5 and import_line(js, "pkg:npm/@s/n") == 3
    go = Facts(lang="go", imports=(_imp("example.com/lib/sub", line=8),))
    assert import_line(go, "pkg:go/example.com/lib") == 8 and import_line(go, "pkg:go/example.com/li") == 1
    java = Facts(lang="java", imports=(_imp("com.toy", name="Lib", line=2), _imp("com.toy", name="*", line=1)))
    assert import_line(java, "type:java:com.toy.Lib") == 2 and import_line(java, "ns:java:com.toy") == 1
    cs = Facts(lang="csharp", imports=(_imp("Toy.Lib", line=3),))
    assert import_line(cs, "ns:csharp:Toy.Lib") == 3


def test_safe_path_refuses_traversal_and_text():
    for good in ("a/b.py", "pyproject.toml", "@scope/x.js", "a/b#c", "src/a+b.cs"):
        assert safe_path(good)
    for bad in ("../x", "/x", "a//b", "a\nb", "a b", "", ".", "a/./b", "a/../b", "a/", "x" * 301, "é", None, 3):
        assert not safe_path(bad), bad
    assert safe_path("x" * 300)


# --- proto rows (step 4) ---


def _offer(*protos):
    return Offer("lib", (), (), tuple(Proto(k, p) for k, p in protos))


def test_an_import_of_two_segments_gives_a_proto_row():
    offer = _offer(("protofile:toylib/greet/v1/greet.proto", "proto/toylib/greet/v1/greet.proto"))
    ask = Ask("app", (), (Want("protofile:toylib/greet/v1/greet.proto", "proto/app.proto", 3, False),))
    rows, note = link(offer, ask)
    assert [(r.grain, r.provider_path, r.package_path, r.consumer_path, r.line, r.confidence) for r in rows] == [
        ("proto", "proto/toylib/greet/v1/greet.proto", "proto/toylib/greet/v1/greet.proto", "proto/app.proto", 3,
         "exact")] and note == ""


def test_a_package_row_is_dropped_beside_an_import_row_of_the_same_files():
    file_key, package_key = "protofile:toylib/greet/v1/greet.proto", "proto:toylib.greet.v1"
    path = "proto/toylib/greet/v1/greet.proto"
    offer = _offer((file_key, path), (package_key, path))
    ask = Ask("app", (), (Want(file_key, "a.proto", 3, False), Want(package_key, "a.proto", 9, False),
                          Want(package_key, "b.proto", 4, False)))
    rows, _ = link(offer, ask)
    assert [(r.key, r.consumer_path, r.line) for r in rows] == [(file_key, "a.proto", 3), (package_key, "b.proto", 4)]


def test_one_import_two_provider_files_gives_two_rows():  # Review Focus 4
    key = "protofile:proto/v1/greet.proto"
    offer = _offer((key, "b/proto/v1/greet.proto"), (key, "a/proto/v1/greet.proto"))
    ask = Ask("app", (), (Want(key, "app.proto", 2, False),))
    rows, note = link(offer, ask)
    assert [(r.provider_path, r.consumer_path, r.line) for r in rows] == [
        ("a/proto/v1/greet.proto", "app.proto", 2), ("b/proto/v1/greet.proto", "app.proto", 2)] and note == ""


def test_a_package_of_25_files_gives_20_rows_and_a_note():
    offer = _offer(*(("proto:acme.v1", f"p/f{i:02}.proto") for i in range(25)))
    ask = Ask("app", (), (Want("proto:acme.v1", "a.proto", 5, False),))
    rows, note = link(offer, ask)
    assert [r.provider_path for r in rows] == [f"p/f{i:02}.proto" for i in range(20)]
    assert note == "5 proto provider files past the cap of 20"
    capped, note = link(offer, ask, cap=3)
    assert len(capped) == 3 and note == "17 rows past the cap of 3; 5 proto provider files past the cap of 20"


def test_http_and_grpc_wants_give_no_row():
    offer = _offer(("http:GET:/users", "api.yaml"), ("grpc:acme.v1.Greeter/SayHello", "g.proto"),
                   ("proto:acme.v1", "g.proto"))
    ask = Ask("app", (), (Want("http:GET:/users", "c.ts", 1, False), Want("grpc:acme.v1.Greeter/SayHello", "c.proto", 2, False)))
    assert link(offer, ask) == ((), "")


def test_a_want_nobody_offers_and_a_self_link_give_no_proto_row():
    ask = Ask("app", (), (Want("protofile:a/b.proto", "x.proto", 1, False),))
    assert link(_offer(("protofile:a/c.proto", "c.proto")), ask) == ((), "")
    assert link(Offer("app", (), (), (Proto("protofile:a/b.proto", "b.proto"),)), ask) == ((), "")


def test_the_proto_join_needs_no_package_dependency_and_is_deterministic():
    offer = _offer(("proto:acme.v1", "z.proto"), ("proto:acme.v1", "y.proto"), ("proto:acme.v1", "y.proto"))
    ask = Ask("app", (), (Want("proto:acme.v1", "b.proto", 2, False), Want("proto:acme.v1", "a.proto", 7, False)))
    rows, _ = link(offer, ask)
    assert [(r.consumer_path, r.provider_path) for r in rows] == [("a.proto", "y.proto"), ("a.proto", "z.proto"),
                                                                  ("b.proto", "y.proto"), ("b.proto", "z.proto")]
    assert link(Offer("lib", (), (), tuple(reversed(offer.protos))), ask)[0] == rows


def test_matching_a_proto_row_is_by_its_provider_file():
    row = _row(grain="proto", key="protofile:a/b.proto", provider_path="proto/a/b.proto", package_path="proto/a/b.proto")
    assert matching([row], {"proto/a/b.proto"}) == [row]
    assert matching([row], {"proto/a/c.proto", "proto/x.py"}) == []
    assert matching([row], {"proto"}) == []


def test_import_line_for_a_proto_import_and_a_proto_type():
    from agentflow.graph_model import Ref
    facts = Facts(lang="proto", package="app.v1",
                  imports=(_imp("a/b.proto", line=9), _imp("a/b.proto", line=4), _imp("a/c.proto", line=2)),
                  refs=(Ref("greet.v1.Hello", 12, ""), Ref("greet.v1.Bye", 7, ""), Ref("other.Thing", 3, "")))
    assert import_line(facts, "protofile:a/b.proto") == 4
    assert import_line(facts, "protofile:a/d.proto") == 1
    assert import_line(facts, "proto:greet.v1") == 7
    assert import_line(facts, "proto:app.v1.greet.v1") == 7  # the enclosing scope's candidate
    assert import_line(facts, "proto:nobody.here") == 1
    assert import_line(facts, "grpc:greet.v1.G/M") == 1


def test_a_million_proto_rows_keep_only_the_cap_in_memory():  # final review, security low
    import time
    import tracemalloc

    offer = _offer(*((f"proto:p{k}.v1", f"p{k}/f{j:02}.proto") for k in range(2500) for j in range(20)))
    ask = Ask("app", (), tuple(Want(f"proto:p{k}.v1", f"c{j:02}/x.proto", 1 + k, False) for k in range(2500) for j in range(20)))
    tracemalloc.start()
    try:
        started = time.monotonic()
        rows, note = link(offer, ask)
        took = time.monotonic() - started
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert len(rows) == ROWS_PER_PAIR and note == f"{1_000_000 - ROWS_PER_PAIR} rows past the cap of {ROWS_PER_PAIR}"
    assert peak < 64 * 2**20, peak  # once ~337 MB: the rows past the cap are counted, never built
    assert took < 30, took  # traced: a generous linearity guard
    assert (rows[0].consumer_path, rows[0].line, rows[0].provider_path) == ("c00/x.proto", 1, "p0/f00.proto")
    assert (rows[-1].consumer_path, rows[-1].line, rows[-1].provider_path) == ("c00/x.proto", 250, "p249/f19.proto")


def test_the_bounded_join_equals_the_whole_join_cut_to_the_cap():  # final review, security low
    import random

    rng = random.Random(11)
    for _ in range(300):
        keys = [f"proto:k{i}.v1" for i in range(4)] + [f"protofile:k{i}.proto" for i in range(4)]
        offer = Offer("lib", (Package("pkg:npm/x", "package.json"),),
                      (Module("py:lib.a", "lib/a.py", "pkg:pypi/lib", False),),
                      tuple(Proto(rng.choice(keys), f"p/f{rng.randint(0, 25)}.proto") for _ in range(rng.randint(0, 60))))
        wants = tuple(Want(rng.choice([*keys, "pkg:npm/x"]), f"c{rng.randint(0, 3)}.proto", rng.randint(1, 4), rng.random() < 0.2)
                      for _ in range(rng.randint(0, 30)))
        ask = Ask("app", (Want("pkg:npm/x", "package.json", 1, False),), wants)
        whole, _ = link(offer, ask, cap=10**9)
        cap = rng.randint(0, len(whole) + 2)
        rows, note = link(offer, ask, cap=cap)
        assert rows == whole[:cap]
        assert (f"{len(whole) - cap} rows past the cap of {cap}" in note) == (len(whole) > cap)
