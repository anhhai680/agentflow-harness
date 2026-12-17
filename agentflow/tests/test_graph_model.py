"""graph_model: the kinds, the facts, and the check that distrusts facts from a parser child process."""

from __future__ import annotations

import copy
import dataclasses
import json

import pytest

from agentflow import graph_model as gm
from agentflow.graph_model import Arg, CallSite, Const, Part, Wrapper


def _full() -> gm.Facts:
    return gm.Facts(
        lang="python",
        doc="A module.",
        defs=(
            gm.Def("hold", "function", 3, 9, "def hold(x)", "Hold it.", True),
            gm.Def("Cap.hold", "method", 5, 8, "def hold(self)", "", False),
        ),
        imports=(
            gm.Import("os.path", "join", "j", 0, 1),
            gm.Import("", "x", "", 1, 2),
            gm.Import("a.b", "", "a", 0, 2),
            gm.Import("m", "*", "", 0, 2),
        ),
        refs=(gm.Ref("os.path.join", 4, "hold"), gm.Ref("print", 5, "")),
        sections=(gm.Section("Intro", 1, 1, 10, "section", "Some text."),),
        links=(gm.Link("../plans/p.md", 6),),
        deps=(gm.Dep("pyyaml", ">=6", "runtime"),),
        package="agentflow",
        ecosystem="pypi",
        status="approved",
        notes=("one note",),
    )


def _raw(**over) -> dict:
    raw = gm.to_json(_full())
    raw.update(over)
    return raw


def test_round_trip_through_json():
    facts = _full()
    wire = json.loads(json.dumps(gm.to_json(facts)))
    assert gm.check_facts(wire, "python", 10) == facts


def test_empty_round_trips_and_keeps_notes():
    facts = gm.empty("markdown", "a note", "b\nnote")
    assert facts.notes == ("a note", "b note")
    assert gm.check_facts(gm.to_json(facts), "markdown", 0) == facts


def test_empty_caps_notes():
    assert len(gm.empty("python", *[str(i) for i in range(50)]).notes) == gm.MAX_NOTES


def test_to_json_is_plain_json_data():
    wire = gm.to_json(_full())
    assert json.loads(json.dumps(wire)) == wire
    assert isinstance(wire["defs"], list) and isinstance(wire["defs"][0], dict)


@pytest.mark.parametrize(
    "raw",
    [
        None,
        [],
        "x",
        {},
        _raw(defs="not a list"),
        {**_raw(), "extra": 1},
        _raw(defs=[gm.to_json(_full())["defs"][0]] * (gm.MAX_DEFS + 1)),
        _raw(imports=[{"module": "a", "name": "", "alias": "", "level": 0, "line": 1}] * (gm.MAX_IMPORTS + 1)),
        _raw(refs=[{"name": "a", "line": 1, "scope": ""}] * (gm.MAX_REFS + 1)),
        _raw(sections=[{"title": "t", "level": 1, "line": 1, "end": 1, "kind": "section", "text": ""}] * (gm.MAX_SECTIONS + 1)),
        _raw(links=[{"target": "a.md", "line": 1}] * (gm.MAX_LINKS + 1)),
        _raw(deps=[{"name": "a", "spec": "", "group": "dev"}] * (gm.MAX_DEPS + 1)),
        _raw(lang="markdown"),
        _raw(ecosystem="cargo"),
        _raw(package="a b"),
        _raw(package="../x"),
        _raw(notes="a note"),
    ],
)
def test_refuses_a_malformed_whole(raw):
    assert gm.check_facts(raw, "python", 10) is None


def test_refuses_a_missing_top_level_key():
    raw = _raw()
    del raw["notes"]
    assert gm.check_facts(raw, "python", 10) is None


def test_lang_asked_for_must_be_known_and_equal():
    assert gm.check_facts(_raw(), "markdown", 10) is None
    assert gm.check_facts(_raw(lang="cobol"), "cobol", 10) is None


def _with_def(**over) -> dict:
    d = {"name": "f", "kind": "function", "line": 1, "end": 2, "signature": "", "doc": "", "exported": True}
    d.update(over)
    return _raw(defs=[d])


@pytest.mark.parametrize("name", ["a b", "a\nb", "é", "a" * (gm.NAME_MAX + 1), "", "1a", "a-b", 5, None])
def test_refuses_a_def_name(name):
    assert gm.check_facts(_with_def(name=name), "python", 10) is None


def test_accepts_a_def_name_of_the_limit_and_dotted_and_dollar():
    for name in ("a" * gm.NAME_MAX, "Cap.hold", "$el", "_x1"):
        assert gm.check_facts(_with_def(name=name), "python", 10) is not None


@pytest.mark.parametrize(
    "over",
    [
        {"line": 0},
        {"line": 11, "end": 11},
        {"end": 11},
        {"line": 3, "end": 2},
        {"line": True},
        {"end": True},
        {"line": 1.0},
        {"line": "1"},
        {"exported": 1},
        {"exported": "yes"},
        {"kind": "module"},
        {"kind": ["function"]},
        {"extra": 1},
    ],
)
def test_refuses_a_bad_def_field(over):
    assert gm.check_facts(_with_def(**over), "python", 10) is None


def test_def_may_end_on_the_last_line():
    assert gm.check_facts(_with_def(line=10, end=10), "python", 10) is not None


def test_a_missing_record_key_refuses():
    d = {"name": "f", "kind": "function", "line": 1, "end": 2, "signature": "", "doc": ""}
    assert gm.check_facts(_raw(defs=[d]), "python", 10) is None


def test_def_free_text_is_cleaned_and_cut_not_refused():
    facts = gm.check_facts(_with_def(signature="def f(\x1b[0m\n)" + "x" * 500, doc="d\r\ne" + "y" * 500), "python", 10)
    assert facts is not None
    d = facts.defs[0]
    assert d.signature.startswith("def f( [0m )") and len(d.signature) == gm.SIGNATURE_MAX
    assert d.doc.startswith("d  e") and len(d.doc) == gm.DOC_MAX
    assert not any(ord(c) < 32 for c in d.signature + d.doc)


def test_non_text_free_text_becomes_empty():
    facts = gm.check_facts(_with_def(signature=7, doc=None), "python", 10)
    assert facts is not None and facts.defs[0].signature == "" and facts.defs[0].doc == ""


def _with_import(**over) -> dict:
    i = {"module": "a.b", "name": "c", "alias": "", "level": 0, "line": 1}
    i.update(over)
    return {"imports": [i]}


def test_python_import_module_with_dotdot_segment_is_refused():
    assert gm.check_facts(_raw(**_with_import(module="../x")), "python", 10) is None
    assert gm.check_facts(_raw(**_with_import(module="a/../b")), "python", 10) is None


def test_python_relative_import_may_have_an_empty_module_only_with_level():
    assert gm.check_facts(_raw(**_with_import(module="", level=1)), "python", 10) is not None
    assert gm.check_facts(_raw(**_with_import(module="", level=0)), "python", 10) is None


def _js(lang: str, **over) -> gm.Facts | None:
    raw = gm.to_json(gm.empty(lang))
    raw.update(_with_import(**over))
    return gm.check_facts(raw, lang, 10)


@pytest.mark.parametrize("lang", ["typescript", "tsx", "javascript"])
@pytest.mark.parametrize("spec", ["../x", "../types", "./api/client", "react", "@acme/web", "../../a/b", ".", ".."])
def test_js_specifier_is_accepted(lang, spec):
    assert _js(lang, module=spec) is not None


@pytest.mark.parametrize("spec", ["a/../b", "./a/../b", "", "/etc/passwd", "a b", "é", "../" * 100, "a/./b", "x" * 201, "a\nb"])
def test_js_specifier_is_refused(spec):
    assert _js("typescript", module=spec) is None


def test_markdown_import_uses_module_rule():
    raw = gm.to_json(gm.empty("markdown"))
    raw.update(_with_import(module="../x"))
    assert gm.check_facts(raw, "markdown", 10) is None


@pytest.mark.parametrize(
    "over",
    [
        {"name": "a b"},
        {"name": "é"},
        {"alias": "a b"},
        {"level": -1},
        {"level": True},
        {"level": 1.5},
        {"level": "1"},
        {"line": 0},
        {"line": 11},
        {"line": False},
    ],
)
def test_refuses_a_bad_import_field(over):
    assert gm.check_facts(_raw(**_with_import(**over)), "python", 10) is None


def test_import_name_may_be_empty_or_star():
    assert gm.check_facts(_raw(**_with_import(name="")), "python", 10) is not None
    assert gm.check_facts(_raw(**_with_import(name="*")), "python", 10) is not None
    assert gm.check_facts(_raw(**_with_import(name="**")), "python", 10) is None


@pytest.mark.parametrize(
    "ref",
    [
        {"name": "a b", "line": 1, "scope": ""},
        {"name": "a", "line": 0, "scope": ""},
        {"name": "a", "line": 11, "scope": ""},
        {"name": "a", "line": 1, "scope": "a b"},
        {"name": "a", "line": 1, "scope": None},
        {"name": "", "line": 1, "scope": ""},
        {"name": "a", "line": True, "scope": ""},
    ],
)
def test_refuses_a_bad_ref(ref):
    assert gm.check_facts(_raw(refs=[ref]), "python", 10) is None


@pytest.mark.parametrize(
    "over",
    [
        {"kind": "chapter"},
        {"level": 7},
        {"level": -1},
        {"level": True},
        {"line": 0},
        {"end": 11},
        {"line": 5, "end": 4},
    ],
)
def test_refuses_a_bad_section(over):
    s = {"title": "t", "level": 1, "line": 1, "end": 2, "kind": "section", "text": ""}
    s.update(over)
    assert gm.check_facts(_raw(sections=[s]), "python", 10) is None


def test_section_text_is_cleaned_and_cut_not_refused():
    s = {"title": "T\n" + "t" * 500, "level": 0, "line": 1, "end": 2, "kind": "decision", "text": "a\nb" * 5000}
    facts = gm.check_facts(_raw(sections=[s]), "python", 10)
    assert facts is not None
    got = facts.sections[0]
    assert len(got.title) == gm.NAME_MAX and "\n" not in got.title
    assert len(got.text) == gm.SECTION_TEXT_MAX and "\n" not in got.text


@pytest.mark.parametrize("target", ["../plans/p.md", "./a.md", "docs/a.md", "a.md"])
def test_link_target_relative_paths_pass(target):
    assert gm.check_facts(_raw(links=[{"target": target, "line": 1}]), "python", 10) is not None


@pytest.mark.parametrize("target", ["a/../b.md", "/abs.md", "a b.md", "", "é.md", None, 3])
def test_link_target_bad_values_fail(target):
    assert gm.check_facts(_raw(links=[{"target": target, "line": 1}]), "python", 10) is None


@pytest.mark.parametrize(
    "dep",
    [
        {"name": "a b", "spec": "", "group": "dev"},
        {"name": "../x", "spec": "", "group": "dev"},
        {"name": "a", "spec": "", "group": "test"},
        {"name": "", "spec": "", "group": "dev"},
    ],
)
def test_refuses_a_bad_dep(dep):
    assert gm.check_facts(_raw(deps=[dep]), "python", 10) is None


def test_dep_spec_is_free_text():
    facts = gm.check_facts(_raw(deps=[{"name": "@acme/web", "spec": ">=1\n<2", "group": "optional"}]), "python", 10)
    assert facts is not None and facts.deps[0].spec == ">=1 <2"


def test_notes_are_cut_not_refused_and_cleaned():
    notes = ["n\n%d" % i for i in range(gm.MAX_NOTES + 10)] + ["", 5]
    facts = gm.check_facts(_raw(notes=notes), "python", 10)
    assert facts is not None and len(facts.notes) == gm.MAX_NOTES and facts.notes[0] == "n 0"


def test_status_and_doc_are_cleaned():
    facts = gm.check_facts(_raw(status="ap\x00proved", doc="d\x85" + "x" * 300), "python", 10)
    assert facts is not None and facts.status == "ap proved" and len(facts.doc) == gm.DOC_MAX


def test_lines_must_be_an_int():
    assert gm.check_facts(_raw(), "python", True) is None
    assert gm.check_facts(_raw(), "python", "10") is None


def test_check_does_not_mutate_its_input():
    raw = _raw()
    before = copy.deepcopy(raw)
    gm.check_facts(raw, "python", 10)
    assert raw == before


def test_text_replaces_controls_and_breaks_and_cuts():
    assert gm.text("a\x1b[31mb\nc", 10) == "a [31mb c"
    assert gm.text("abcdef", 3) == "abc"
    assert gm.text("a\x7fb\x85c d\re", 20) == "a b c d e"
    assert gm.text(None, 5) == "" and gm.text(5, 5) == ""
    assert gm.text("é", 5) == "é"


def test_ident():
    assert gm.ident("a.b_c$") == "a.b_c$"
    assert gm.ident("$x") == "$x"
    for bad in ("", "1a", "a b", "a\n", "é", "a" * 201, None, 3, ".a", "a-b"):
        assert gm.ident(bad) is None
    assert gm.ident("a" * 200) is not None


def test_module():
    for good in ("os.path", "@acme/web", "a-b/c_d", "./x", "x" * 200, "...", "a..b"):
        assert gm.module(good) == good
    for bad in ("", "../x", "a/../b", "..", "a b", "é", "x" * 201, "a\n", None, 4):
        assert gm.module(bad) is None


def test_specifier():
    for good in ("../types", "./api/client", "react", "@acme/web", "..", ".", "../../a"):
        assert gm.specifier(good) == good
    for bad in ("a/../b", "/etc/x", "", "a b", "x" * 201, None, "./a/./b", "a/.."):
        assert gm.specifier(bad) is None


def test_node_id():
    assert gm.node_id("r", "file", "pkg/cap.py") == "r:file:pkg/cap.py#"
    assert gm.node_id("r", "symbol", "pkg/cap.py", "hold") == "r:symbol:pkg/cap.py#hold"


def test_node_and_edge_are_frozen_records():
    node = gm.Node("r:file:a#", "file", "a", "a", 1, 1, "extracted", "", "")
    edge = gm.Edge("a", "b", "imports", "high", "a.py")
    with pytest.raises(AttributeError):
        node.id = "x"  # type: ignore[misc]
    assert edge.origin == "a.py"


def test_constants():
    assert gm.SCHEMA_VERSION == 2
    assert set(gm.EXTRACTOR_VERSIONS) == set(gm.LANGUAGES) - set(gm.COARSE_ONLY)
    assert "file" in gm.NODE_KINDS and "imports" in gm.EDGE_KINDS
    assert {"item", "lesson", "run", "answer", "pr"} <= set(gm.NODE_KINDS)
    assert {"specifies", "implements", "touches"} <= set(gm.EDGE_KINDS)


def test_coarse_version_and_language_sets():
    assert gm.COARSE_VERSION == "c1"
    assert gm.is_coarse("c1") and not gm.is_coarse("1+0.23.5") and not gm.is_coarse("1")
    assert set(gm.SYNTAX_LANGS) | set(gm.COARSE_ONLY) <= set(gm.LANGUAGES)
    assert gm.EXTRACTOR_VERSIONS["java"] == gm.EXTRACTOR_VERSIONS["go"] == "2"
    assert gm.EXTRACTOR_VERSIONS["csharp"] == "6"  # 3: how a name is used, typed members, inline handlers; 4: messages, gRPC calls; 5: tables; 6: constants, wrappers, call sites
    assert not set(gm.COARSE_ONLY) & set(gm.EXTRACTOR_VERSIONS)
    assert gm.EXTRACTOR_VERSIONS["python"] == "6"  # how a name is used, receiver calls, typed members, route handlers
    assert all(gm.EXTRACTOR_VERSIONS[lang] == "7" for lang in ("typescript", "tsx", "javascript"))  # 5: messages, gRPC calls; 6: tables; 7: constants, wrappers, call sites
    assert gm.ECOSYSTEMS == ("", "pypi", "npm", "nuget", "maven", "go")


def test_manifest_names_may_hold_a_colon_and_imports_may_not():
    assert gm.package_name("org.acme:billing") == "org.acme:billing" and gm.package_name("a/../b") is None
    assert gm.package_name("") is None and gm.package_name("a" * 201) is None and gm.package_name(3) is None
    assert gm.module("org.acme:billing") is None
    raw = gm.to_json(
        gm.Facts(lang="manifest", package="org.acme:billing", ecosystem="maven", deps=(gm.Dep("junit:junit", "4.13", "dev"),))
    )
    assert gm.check_facts(raw, "manifest", 1).package == "org.acme:billing"
    assert gm.check_facts({**raw, "ecosystem": "cargo"}, "manifest", 1) is None
    assert gm.check_facts({**raw, "package": "a/../b"}, "manifest", 1) is None
    assert gm.check_facts({**raw, "deps": [{"name": "a b", "spec": "", "group": "dev"}]}, "manifest", 1) is None


def test_a_colon_package_is_refused_outside_a_manifest():
    raw = gm.to_json(gm.Facts(lang="java", package="a:b"))
    assert gm.check_facts(raw, "java", 1) is None


def test_the_new_languages_check_imports_as_modules():
    raw = gm.to_json(gm.Facts(lang="java", imports=(gm.Import("a.b", "C", "", 0, 1),)))
    assert gm.check_facts(raw, "java", 1) is not None
    raw["imports"][0]["module"] = "a:b"
    assert gm.check_facts(raw, "java", 1) is None


def test_a_k1_manifest_still_passes():
    raw = gm.to_json(gm.Facts(lang="manifest", package="agentflow", ecosystem="pypi", deps=(gm.Dep("pyyaml", ">=6", "runtime"),)))
    assert gm.check_facts(raw, "manifest", 1) is not None


# --- routes, proto and openapi (K3b) ---


def test_route_template_writes_parameters_as_colons():
    assert gm.route_template("/users/{id}/orders/") == "/users/:/orders"
    assert gm.route_template("/files/{name}.json") == "/files/:.json"
    assert gm.route_template("/") == "/"
    for bad in ("users", "/a b", "/x/{", "/things:batch", "/" + "a/" * 33, "/" + "a" * 201, "/é"):
        assert gm.route_template(bad) is None


def test_route_path_ok_takes_only_written_key_templates():
    for good in ("/", "/users/:/orders", "/files/:.json", "/a/b@c+d-e_f"):
        assert gm.route_path_ok(good), good
    for bad in ("users", "/users/", "/a b", "/a/{id}", "/é", "/" + "a" * 200, "/" + "a/" * 33, 5, None, ""):
        assert not gm.route_path_ok(bad), bad


def test_rpc_path_ok_takes_an_optional_package_service_and_method():
    for good in ("acme.v1.Greeter/SayHello", "Greeter/SayHello", "a.B/C"):
        assert gm.rpc_path_ok(good), good
    for bad in ("acme.v1.Greeter/Say.Hello", "acme.v1.Greeter", "/SayHello", "Greeter/", "a b/C", "a/b/c", 5, None):
        assert not gm.rpc_path_ok(bad), bad


def test_proto_candidates_follow_the_scope_chain():
    assert gm.proto_candidates("greet.v1.HelloRequest", "acme.app.v1") == (
        "acme.app.v1.greet.v1", "acme.app.v1.greet", "acme.app.greet.v1", "acme.app.greet",
        "acme.greet.v1", "acme.greet", "greet.v1")
    assert gm.proto_candidates(".acme.greet.v1.HelloRequest", "acme.app.v1") == ("acme.greet.v1", "acme.greet")
    assert gm.proto_candidates("Hello", "acme.v1") == ()
    assert len(gm.proto_candidates("a.b.c.d.e.f.T", "p.q.r.s.t")) == 16
    assert gm.proto_candidates("a b.T", "acme") == ()


def test_check_facts_routes():
    route = gm.Route("http", "GET", "/users/:", "listUsers", 3, "GET /users/{id}", "List")
    ok = gm.to_json(gm.Facts(lang="openapi", routes=(route,)))
    assert gm.check_facts(ok, "openapi", 5).routes[0].path == "/users/:"
    assert gm.check_facts(json.loads(json.dumps(ok)), "openapi", 5).routes == (route,)
    for field, bad in (("kind", "ws"), ("method", "FETCH"), ("path", "/a b"), ("name", "a b"), ("line", 9), ("line", 0), ("line", True)):
        raw = json.loads(json.dumps(ok))
        raw["routes"][0][field] = bad
        assert gm.check_facts(raw, "openapi", 5) is None, field
    extra = json.loads(json.dumps(ok))
    extra["routes"][0]["extra"] = 1
    assert gm.check_facts(extra, "openapi", 5) is None
    rpc = gm.to_json(gm.Facts(lang="proto", routes=(gm.Route("rpc", "SayHello", "acme.v1.Greeter/SayHello", "SayHello", 2, "", ""),)))
    assert gm.check_facts(rpc, "proto", 5) is not None
    rpc["routes"][0]["path"] = "acme.v1.Greeter/Say.Hello"
    assert gm.check_facts(rpc, "proto", 5) is None
    bare = gm.to_json(gm.Facts(lang="proto", routes=(gm.Route("rpc", "SayHello", "Greeter/SayHello", "", 2, "", ""),)))
    assert gm.check_facts(bare, "proto", 5) is not None  # a package-less proto's RPC is Service/Method


def test_route_free_text_is_cleaned_and_cut_not_refused():
    wire = gm.to_json(gm.Facts(lang="openapi", routes=(gm.Route("http", "GET", "/a", "", 1, "x" * 400, "a\nb" + "y" * 400),)))
    route = gm.check_facts(wire, "openapi", 1).routes[0]
    assert len(route.signature) == gm.SIGNATURE_MAX
    assert route.doc.startswith("a b") and len(route.doc) == gm.DOC_MAX


def test_routes_are_capped_and_a_method_is_checked_for_its_kind():
    one = gm.to_json(gm.Facts(lang="openapi", routes=(gm.Route("http", "GET", "/a", "", 1, "", ""),)))["routes"][0]
    assert gm.check_facts({**gm.to_json(gm.Facts(lang="openapi")), "routes": [one] * gm.MAX_ROUTES}, "openapi", 1) is not None
    assert gm.check_facts({**gm.to_json(gm.Facts(lang="openapi")), "routes": [one] * (gm.MAX_ROUTES + 1)}, "openapi", 1) is None
    mixed = {**one, "kind": "http", "method": "SayHello"}
    assert gm.check_facts({**gm.to_json(gm.Facts(lang="openapi")), "routes": [mixed]}, "openapi", 1) is None
    rpc_dot = {**one, "kind": "rpc", "method": "A.B", "path": "p.S/B"}
    assert gm.check_facts({**gm.to_json(gm.Facts(lang="proto")), "routes": [rpc_dot]}, "proto", 1) is None


def test_a_cached_row_without_routes_reads_as_none():
    raw = gm.to_json(gm.Facts(lang="python"))
    del raw["routes"]
    assert gm.check_facts(raw, "python", 1) is None
    assert gm.check_facts(raw, "python", 1, cached=True).routes == ()
    assert gm.check_facts(gm.to_json(gm.Facts(lang="python")), "python", 1, cached=True) is not None


def test_proto_imports_and_dotted_refs():
    raw = gm.to_json(gm.Facts(lang="proto", imports=(gm.Import("acme/v1/a.proto", "", "", 0, 1),), refs=(gm.Ref(".acme.v1.A", 1, ""),)))
    assert gm.check_facts(raw, "proto", 1) is not None
    for module in ("/abs/a.proto", "a/../b.proto", "a/b.txt"):
        bad = json.loads(json.dumps(raw))
        bad["imports"][0]["module"] = module
        assert gm.check_facts(bad, "proto", 1) is None, module
    python = json.loads(json.dumps(raw))
    python["lang"] = "python"
    python["imports"] = []
    assert gm.check_facts(python, "python", 1) is None  # a leading dot is proto's only


def test_the_new_languages_and_kind_are_known():
    assert gm.EXTRACTOR_VERSIONS["proto"] == "1" and gm.EXTRACTOR_VERSIONS["openapi"] == "1"
    assert "proto" in gm.LANGUAGES and "openapi" in gm.LANGUAGES and "route" in gm.NODE_KINDS
    assert gm.is_coarse("c1") and "proto" not in gm.COARSE_ONLY and "openapi" not in gm.COARSE_ONLY


# --- the final review's fixes ---


def _full_scope_chain(type_name, package, cap=gm.PROTO_CANDIDATES_MAX):
    """proto_candidates as first written (every scope and prefix, then the cut): the reference the early cut must equal."""
    if not isinstance(type_name, str) or not isinstance(package, str):
        return ()
    absolute = type_name.startswith(".")
    bare = type_name[1:] if absolute else type_name
    if gm.ident(bare) is None or not all(bare.split(".")) or (package != "" and (gm.ident(package) is None or not all(package.split(".")))):
        return ()
    parts = bare.split(".")
    prefixes = [".".join(parts[:k]) for k in range(len(parts) - 1, 0, -1)]
    pkg = package.split(".") if package and not absolute else []
    scopes = [".".join(pkg[:k]) for k in range(len(pkg), 0, -1)] + [""]
    out = []
    for scope in scopes:
        for prefix in prefixes:
            name = f"{scope}.{prefix}" if scope else prefix
            if "." in name and name not in out:
                out.append(name)
    return tuple(out[: max(cap, 0)])


def test_proto_candidates_equal_the_full_scope_chain_cut_to_the_cap():  # final review C2
    import random

    rng = random.Random(7)
    for _ in range(4000):
        name = ".".join(rng.choice("ab") for _ in range(rng.randint(1, 7)))
        package = ".".join(rng.choice("ab") for _ in range(rng.randint(0, 6)))
        name = "." + name if rng.random() < 0.2 else name
        cap = rng.choice((0, 1, 2, 5, gm.PROTO_CANDIDATES_MAX, 40))
        assert gm.proto_candidates(name, package, cap) == _full_scope_chain(name, package, cap), (name, package, cap)


def test_proto_candidates_of_100_segment_names_stop_at_the_cap():  # final review C2
    import time

    package = ".".join(["a"] * 100)
    names = [".".join(["x"] * 98 + [chr(97 + i // 26), chr(97 + i % 26)]) for i in range(50)]
    started = time.monotonic()
    got = [gm.proto_candidates(name, package) for name in names]
    assert time.monotonic() - started < 1.0  # once 0.18 s a call: a linearity guard, not a benchmark
    assert all(len(g) == gm.PROTO_CANDIDATES_MAX for g in got)
    assert got[0] == _full_scope_chain(names[0], package)


def test_a_proto_import_with_a_dot_or_empty_segment_is_refused():  # final review, security info
    raw = gm.to_json(gm.Facts(lang="proto", imports=(gm.Import("acme/v1/a.proto", "", "", 0, 1),)))
    assert gm.check_facts(raw, "proto", 1) is not None
    for module in ("./a/b.proto", "../a.proto", "a/./b.proto", "a//b.proto", "a/b/../c.proto"):
        bad = json.loads(json.dumps(raw))
        bad["imports"][0]["module"] = module
        assert gm.check_facts(bad, "proto", 1) is None, module
    ts = gm.to_json(gm.Facts(lang="typescript", imports=(gm.Import("../a", "", "", 0, 1),)))
    assert gm.check_facts(ts, "typescript", 1) is not None  # other languages keep their rule


def test_text_replaces_a_lone_surrogate():  # final review, security low
    assert gm.text("a\ud800b\udfffc", 20) == "a b c"
    assert gm.text("a\U0001f600b", 20) == "a\U0001f600b"  # a real astral character stays
    raw = gm.to_json(gm.Facts(lang="openapi", routes=(gm.Route("http", "GET", "/x", "", 1, "GET /x", "s\ud800"),)))
    checked = gm.check_facts(json.loads(json.dumps(raw)), "openapi", 1)
    assert checked.routes[0].doc == "s " and checked.routes[0].doc.encode("utf-8")


def test_check_facts_calls():
    Call, Facts, to_json, check_facts = gm.Call, gm.Facts, gm.to_json, gm.check_facts
    ok = to_json(Facts(lang="python", calls=(Call("GET", "/users/:", 2, "client"),)))
    assert check_facts(ok, "python", 3).calls == (Call("GET", "/users/:", 2, "client"),)
    for field, bad in (("method", "FETCH"), ("path", "users"), ("path", "/a b"), ("line", 9), ("how", "maybe")):
        raw = json.loads(json.dumps(ok))
        raw["calls"][0][field] = bad
        assert check_facts(raw, "python", 3) is None, field
    any_call = json.loads(json.dumps(ok))
    any_call["calls"][0]["method"] = "ANY"
    assert check_facts(any_call, "python", 3) is not None


def test_a_cached_call_without_kind_reads_as_http():
    raw = gm.to_json(gm.Facts(lang="python"))
    raw["calls"] = [{"method": "GET", "path": "/a", "line": 1, "how": "client"}]
    assert gm.check_facts(raw, "python", 1, cached=True).calls == (gm.Call("GET", "/a", 1, "client", "http"),)
    assert gm.check_facts(raw, "python", 1).calls == (gm.Call("GET", "/a", 1, "client", "http"),)


_MSG_ROUTE = gm.Route("msg", "", "orders.placed", "", 3, "", "", "Consumer.Consume")
_GRPC_CALL = gm.Call("Reserve", "shop.Orders/Reserve", 4, "client", "grpc")


@pytest.mark.parametrize(
    "item",
    [
        gm.Route("msg", "GET", "orders.placed", "", 3, "", ""),
        gm.Route("msg", "", "a*", "", 3, "", ""),
        gm.Route("msg", "", "orders.placed", "", 3, "", "", "not a name"),
        gm.Call("", "a*", 1, "client", "msg"),
        gm.Call("", "x" * 201, 1, "client", "msg"),
        gm.Call("", "orders", 1, "declared", "msg"),
        gm.Call("Orders", "Orders", 1, "client", "grpc"),
        gm.Call("Other", "shop.Orders/Reserve", 1, "client", "grpc"),
        gm.Call("Reserve", "shop.Orders/Reserve", 1, "declared", "grpc"),
        gm.Call("GET", "/a", 1, "client", "sms"),
        gm.Call("GET", "/a", 1, "client", 1),
    ],
)
def test_msg_route_and_calls_are_refused(item):
    field = "routes" if isinstance(item, gm.Route) else "calls"
    raw = gm.to_json(gm.Facts(lang="python", **{field: (item,)}))
    assert gm.check_facts(json.loads(json.dumps(raw)), "python", 5) is None


def test_msg_route_and_calls_are_accepted():
    facts = gm.Facts(lang="python", routes=(_MSG_ROUTE,), calls=(_GRPC_CALL, gm.Call("", "orders.placed", 5, "client", "msg")))
    raw = json.loads(json.dumps(gm.to_json(facts)))
    assert raw["calls"][0]["kind"] == "grpc"
    assert gm.check_facts(raw, "python", 5) == facts


def test_call_want_per_kind():
    assert gm.call_want(gm.Call("GET", "/users/:", 1, "client")) == "call:GET:/users/:"
    assert gm.call_want(_GRPC_CALL) == "grpcsvc:shop.Orders/Reserve"
    assert gm.call_want(gm.Call("", "orders.placed", 1, "client", "msg")) == "msgcall:orders.placed"
    assert gm.ROUTE_KINDS == ("http", "rpc", "screen", "msg") and gm.CALL_KINDS == ("http", "grpc", "msg")


def test_extractor_versions_bumped():
    assert gm.EXTRACTOR_VERSIONS["csharp"] == "6"
    assert all(gm.EXTRACTOR_VERSIONS[lang] == "7" for lang in ("typescript", "tsx", "javascript"))


def test_any_is_a_code_route_method_only():
    code = gm.to_json(gm.Facts(lang="java", routes=(gm.Route("http", "ANY", "/users", "list", 1, "", ""),)))
    assert gm.check_facts(code, "java", 1) is not None
    doc = json.loads(json.dumps(code))
    doc["lang"] = "openapi"
    assert gm.check_facts(doc, "openapi", 1) is None


def test_a_cached_row_may_lack_routes_and_calls():
    raw = gm.to_json(gm.Facts(lang="python"))
    for missing in (("calls",), ("routes", "calls")):
        row = {k: v for k, v in raw.items() if k not in missing}
        assert gm.check_facts(row, "python", 1) is None
        assert gm.check_facts(row, "python", 1, cached=True).calls == ()
    row = {k: v for k, v in raw.items() if k not in ("calls", "doc")}
    assert gm.check_facts(row, "python", 1, cached=True) is None  # nothing else may be missing


def test_calls_are_capped():
    raw = gm.to_json(gm.Facts(lang="python"))
    raw["calls"] = [{"method": "GET", "path": "/a", "line": 1, "how": "client"}] * (gm.MAX_CALLS + 1)
    assert gm.check_facts(raw, "python", 1) is None
    assert gm.CALL_HOWS == ("client", "declared") and gm.ROUTE_METHODS == (*gm.HTTP_METHODS, "ANY")


# --- K9: the records of a flow ---

K9_LINES = 50


def _k9() -> gm.Facts:
    return gm.Facts(
        lang="csharp",
        refs=(gm.Ref("Orders.Place", 4, "Shop.Cart", "call"),),
        routes=(
            gm.Route("http", "GET", "/y", "y", 6, "GET /y", "", "Program.$handler_12"),
            gm.Route("screen", "", "/cart", "", 7, "", "", "Cart.Index"),
        ),
        binds=(gm.Bind("Cart", "orders", "IOrders", ("a", "b"), "field", 8), gm.Bind("", "x", "T", (), "local", 9)),
        wires=(gm.Wire("register", "IOrders", "Orders", 9), gm.Wire("view", "Cart.Index", "", 10)),
        conventions=(gm.Convention("{controller=Home}/{action=Index}/{id?}", "", 11),),
        actions=(gm.Action("Home", "Index", "GET", "", 12),),
    )


def _k9_json() -> dict:
    return json.loads(json.dumps(gm.to_json(_k9())))


def _k9_with(table: str, **over) -> dict:
    raw = _k9_json()
    raw[table][0].update(over)
    return raw


def _k9_check(raw: dict) -> gm.Facts | None:
    return gm.check_facts(raw, "csharp", K9_LINES)


def test_new_records_round_trip():
    f = _k9()
    assert gm.check_facts(gm.to_json(f), "csharp", K9_LINES) == f
    assert _k9_check(_k9_json()) == f
    assert gm.to_json(f)["binds"][0]["args"] == ["a", "b"]  # a list, so the JSON is plain data
    assert f.refs[0].how == "call" and f.routes[0].handler == "Program.$handler_12"


def test_ref_how_must_be_known():
    for how in gm.REF_HOWS:
        assert _k9_check(_k9_with("refs", how=how)) is not None, how
    assert _k9_check(_k9_with("refs", how="invoke")) is None


def test_bind_checks():
    assert _k9_check(_k9_with("binds", owner="")) is not None  # a top-level statement
    for field, bad in (
        ("name", "a.b"), ("type", "a b"), ("args", ["a"] * 5), ("how", "global"), ("line", K9_LINES + 1), ("owner", "1x"),
        ("args", ["a b"]), ("args", "ab"), ("type", ""), ("name", ""),
    ):
        assert _k9_check(_k9_with("binds", **{field: bad})) is None, (field, bad)
    assert _k9_check(_k9_with("binds", args=["a"] * gm.BIND_ARGS_MAX)) is not None


def test_wire_checks():
    assert _k9_check(_k9_with("wires", how="register", dst="")) is None
    assert _k9_check(_k9_with("wires", how="view", dst="")) is not None
    assert _k9_check(_k9_with("wires", src="a b")) is None
    assert _k9_check(_k9_with("wires", src="")) is None
    assert _k9_check(_k9_with("wires", how="resolve")) is None
    for how in ("register", "handles", "entity", "view"):
        assert _k9_check(_k9_with("wires", how=how)) is not None, how
    assert _k9_check(_k9_with("wires", dst="a b")) is None
    assert _k9_check(_k9_with("wires", line=K9_LINES + 1)) is None


def test_query_wire_checks():
    assert _k9_check(_k9_with("wires", how="query", src="OrderRepo.list", dst="Order")) is not None
    for over in ({"dst": "Ördér"}, {"src": "a b"}, {"dst": ""}):
        good = {"how": "query", "src": "OrderRepo.list", "dst": "Order"}
        assert _k9_check(_k9_with("wires", **{**good, **over})) is None, over


def test_a_cached_row_without_wires_still_loads():  # a python row cached before K9c has no `wires` key
    raw = gm.to_json(gm.Facts(lang="python"))
    del raw["wires"]
    assert gm.check_facts(raw, "python", 1, cached=True) is not None


def test_convention_checks():
    assert _k9_check(_k9_with("conventions", template="{area:exists}/{controller}/{action}")) is not None
    for bad in ("a<b", "a b", "a" * 201, "a/../b", "../a"):
        assert _k9_check(_k9_with("conventions", template=bad)) is None, bad
    assert _k9_check(_k9_with("conventions", template="a" * 200)) is not None
    assert _k9_check(_k9_with("conventions", area="Admin")) is not None
    assert _k9_check(_k9_with("conventions", area="a.b")) is None
    assert _k9_check(_k9_with("conventions", line=K9_LINES + 1)) is None


def test_action_checks():
    assert _k9_check(_k9_with("actions", method="ANY")) is None  # an action's verb is a real verb
    assert _k9_check(_k9_with("actions", method="POST")) is not None
    assert _k9_check(_k9_with("actions", action="a.b")) is None
    assert _k9_check(_k9_with("actions", controller="a.b")) is None
    assert _k9_check(_k9_with("actions", area="")) is not None
    assert _k9_check(_k9_with("actions", area="a.b")) is None


def test_screen_routes():
    screen = gm.Route("screen", "", "/cart", "", 3, "", "")
    raw = gm.to_json(gm.Facts(lang="csharp", routes=(screen,)))
    assert gm.check_facts(raw, "csharp", 3).routes == (screen,)
    raw["routes"][0]["method"] = "GET"
    assert gm.check_facts(raw, "csharp", 3) is None
    raw["routes"][0]["method"] = ""
    raw["routes"][0]["path"] = "/a b"
    assert gm.check_facts(raw, "csharp", 3) is None
    assert gm.ROUTE_KINDS == ("http", "rpc", "screen", "msg")
    from agentflow import graph_resolve_core

    assert graph_resolve_core.route_key(screen) == "screen:/cart"
    assert graph_resolve_core.route_key(gm.Route("http", "GET", "/u", "", 1, "", "")) == "http:GET:/u"  # unchanged
    assert graph_resolve_core.route_key(gm.Route("rpc", "M", "S/M", "", 1, "", "")) == "grpc:S/M"  # unchanged


def test_a_route_handler_is_a_dotted_name_or_empty():
    assert _k9_check(_k9_with("routes", handler="")) is not None
    for bad in ("a b", "1x", "a<b"):
        assert _k9_check(_k9_with("routes", handler=bad)) is None, bad


def test_caps():
    raw = _k9_json()
    raw["binds"] = [raw["binds"][0]] * (gm.MAX_BINDS + 1)
    assert _k9_check(raw) is None
    raw = _k9_json()
    raw["conventions"] = [raw["conventions"][0]] * (gm.CONVENTIONS_MAX + 1)
    assert _k9_check(raw) is None
    raw = _k9_json()
    raw["conventions"] = [raw["conventions"][0]] * gm.CONVENTIONS_MAX
    assert _k9_check(raw) is not None
    raw = _k9_json()
    raw["wires"] = [raw["wires"][0]] * (gm.MAX_WIRES + 1)
    assert _k9_check(raw) is None
    raw = _k9_json()
    raw["actions"] = [raw["actions"][0]] * (gm.MAX_ACTIONS + 1)
    assert _k9_check(raw) is None
    assert (gm.MAX_BINDS, gm.MAX_WIRES, gm.MAX_ACTIONS, gm.CONVENTIONS_MAX, gm.BIND_ARGS_MAX) == (5000, 2000, 5000, 16, 4)


def test_a_cached_row_from_before_k9_loads():
    raw = gm.to_json(gm.Facts(
        lang="csharp",
        refs=(gm.Ref("A.b", 1, ""),),
        routes=(gm.Route("http", "GET", "/x", "", 2, "", ""),),
    ))
    for key in gm.LATE_FIELDS[2:9]:
        del raw[key]
    del raw["refs"][0]["how"]
    del raw["routes"][0]["handler"]
    assert gm.check_facts(raw, "csharp", 3) is None
    old = gm.check_facts(raw, "csharp", 3, cached=True)
    assert old is not None
    assert (old.binds, old.wires, old.conventions, old.actions) == ((), (), (), ())
    assert old.refs[0].how == "" and old.routes[0].handler == ""
    assert gm.LATE_FIELDS[:6] == ("routes", "calls", "binds", "wires", "conventions", "actions")
    # a row that has the new tables but not the new record keys is not a row from before K9
    half = gm.to_json(_k9())
    del half["refs"][0]["how"]
    assert gm.check_facts(half, "csharp", K9_LINES) is None


def test_a_cached_row_may_not_lack_anything_else():
    raw = gm.to_json(gm.Facts(lang="csharp"))
    del raw["binds"]
    del raw["doc"]
    assert gm.check_facts(raw, "csharp", 1, cached=True) is None


def test_edge_kinds_are_additive():
    k8 = ("contains", "imports", "references", "tests", "depends_on", "mentions", "specifies", "implements", "touches")
    assert gm.EDGE_KINDS[:9] == k8
    assert gm.EDGE_KINDS[9:] == ("handled_by", "calls", "inherits", "binds", "stores", "renders", "has", "maps")
    assert gm.REF_HOWS == ("", "call", "construct", "inherit", "type", "decorate", "render")
    assert gm.BIND_HOWS == ("field", "param", "local", "return")
    assert gm.WIRE_HOWS == ("register", "handles", "entity", "view", "query", "table")


# --- K9e: tables, foreign keys and states ---


def _k9e(**over) -> dict:
    raw = gm.to_json(gm.Facts(lang="schema"))
    raw.update(over)
    return raw


def test_k9e_kinds_and_versions():
    assert {"table", "state"} <= set(gm.NODE_KINDS) and {"has", "maps"} <= set(gm.EDGE_KINDS)
    assert "table" in gm.WIRE_HOWS and "schema" in gm.LANGUAGES and gm.SCHEMA_VERSION == 2
    assert gm.EXTRACTOR_VERSIONS["schema"] == "1" and gm.EXTRACTOR_VERSIONS["csharp"] == "6"
    assert gm.EXTRACTOR_VERSIONS["python"] == "6"
    assert all(gm.EXTRACTOR_VERSIONS[k] == "7" for k in ("typescript", "tsx", "javascript"))


def test_tables_fks_states_round_trip():
    raw = _k9e(tables=[{"name": "orders", "line": 3, "model": ""}],
               fks=[{"src": "order_items", "dst": "orders", "line": 9}],
               states=[{"name": "cartSlice", "line": 4, "types": ["CartState"]}])
    f = gm.check_facts(raw, "schema", 20)
    assert f.tables == (gm.Table("orders", 3, ""),) and f.fks == (gm.ForeignKey("order_items", "orders", 9),)
    assert f.states == (gm.State("cartSlice", 4, ("CartState",)),)
    assert gm.check_facts(json.loads(json.dumps(gm.to_json(f))), "schema", 20) == f


def _t(name="t", line=1, model=""):
    return {"name": name, "line": line, "model": model}


@pytest.mark.parametrize("field,value", [
    ("tables", [_t("x" * 65)]), ("tables", [_t("dbo.Orders")]), ("tables", [_t("órders")]),
    ("tables", [_t(line="1")]), ("tables", [_t(line=99)]), ("tables", [_t(model="a b")]),
    ("fks", [{"src": "a", "dst": "b; drop", "line": 1}]), ("fks", [{"src": "a", "dst": "b", "line": 0}]),
    ("states", [{"name": "bad name", "line": 1, "types": []}]),
    ("states", [{"name": "s", "line": 1, "types": ["bad type"]}]),
    ("states", [{"name": "s", "line": 1, "types": ["T", "T"]}]),
    ("states", [{"name": "s", "line": 1, "types": [f"T{i}" for i in range(21)]}]),
    ("tables", [_t()] * 1001), ("fks", [{"src": "a", "dst": "b", "line": 1}] * 4001),
    ("states", [{"name": "s", "line": 1, "types": []}] * 201)])
def test_a_bad_new_field_refuses_the_reply(field, value):
    assert gm.check_facts(_k9e(**{field: value}), "schema", 5000 if len(value) > 1 else 5) is None


def test_a_table_may_have_a_model_name():
    f = gm.check_facts(_k9e(tables=[_t("orders", 2, "Order")]), "schema", 5)
    assert f.tables[0].model == "Order"


def test_a_cached_row_without_the_new_fields_loads():
    raw = _raw()
    for key in ("tables", "fks", "states"):
        del raw[key]
    f = gm.check_facts(raw, "python", 10, cached=True)
    assert f is not None and f.tables == () and f.fks == () and f.states == ()
    assert gm.check_facts(raw, "python", 10) is None  # a fresh reply may not omit them


def test_a_table_wire_is_accepted():
    raw = _k9_json()
    raw["wires"].append({"how": "table", "src": "Order", "dst": "orders", "line": 3})
    f = _k9_check(raw)
    assert f.wires[-1].how == "table"


# K9d-topology: the Endpoint facts of an Envoy file

def _endpoint(**over) -> dict:
    row = {"match": "prefix", "prefix": "/v1/b-x", "rewrite": "/v1/bff-x", "cluster": "bff-service", "line": 3}
    row.update(over)
    return row


def _envoy_raw(*endpoints: dict) -> dict:
    raw = gm.to_json(gm.Facts(lang="envoy"))
    raw["endpoints"] = list(endpoints)
    return raw


def test_gw_key_and_endpoint_grammar():
    assert gm.gw_key("prefix", "/v1/b-x") == "gw:prefix:/v1/b-x"
    assert "envoy" in gm.LANGUAGES and gm.EXTRACTOR_VERSIONS["envoy"] == "1"
    assert "endpoints" in gm.LATE_FIELDS


@pytest.mark.parametrize(
    "over, ok",
    [
        ({}, True),
        ({"match": "sep", "prefix": "/v1/:/x", "rewrite": "", "cluster": "svc_a"}, True),
        ({"match": "path", "rewrite": "/"}, True),  # "/" as a rewrite is the root
        ({"match": "regex"}, False),
        ({"prefix": "/", "rewrite": ""}, False),  # never "/" alone as a prefix
        ({"prefix": "/v1/"}, False),  # never a trailing "/"
        ({"prefix": "/v1/{id}"}, False),
        ({"prefix": "/v1//x"}, False),
        ({"rewrite": "/v1/"}, False),
        ({"rewrite": "v1"}, False),
        ({"cluster": "bff.svc.local"}, False),  # a dot: never a cluster
        ({"cluster": "a" * 101}, False),
        ({"cluster": ""}, False),
        ({"cluster": "0123456789abcdef0123456789abcdef01234567"}, False),  # token-shaped
        ({"line": 0}, False),
        ({"line": 101}, False),
        ({"line": True}, False),
    ],
)
def test_check_facts_refuses_a_reply_with_a_bad_endpoint(over, ok):
    assert (gm.check_facts(_envoy_raw(_endpoint(**over)), "envoy", 100) is not None) is ok


def test_an_endpoint_record_must_have_exactly_its_keys():
    row = _endpoint()
    del row["cluster"]
    assert gm.check_facts(_envoy_raw(row), "envoy", 100) is None
    assert gm.check_facts(_envoy_raw({**_endpoint(), "extra": 1}), "envoy", 100) is None


def test_endpoints_are_capped():
    assert gm.check_facts(_envoy_raw(*[_endpoint()] * gm.MAX_ROUTES), "envoy", 100) is not None
    assert gm.check_facts(_envoy_raw(*[_endpoint()] * (gm.MAX_ROUTES + 1)), "envoy", 100) is None


def test_an_accepted_endpoint_round_trips():
    facts = gm.check_facts(_envoy_raw(_endpoint()), "envoy", 100)
    assert facts.endpoints == (gm.Endpoint("prefix", "/v1/b-x", "/v1/bff-x", "bff-service", 3),)
    assert gm.check_facts(gm.to_json(facts), "envoy", 100) == facts


def test_a_cached_row_without_endpoints_reads_as_none():
    raw = gm.to_json(gm.Facts(lang="envoy"))
    del raw["endpoints"]
    facts = gm.check_facts(raw, "envoy", 10, cached=True)
    assert facts is not None and facts.endpoints == ()
    assert gm.check_facts(raw, "envoy", 10) is None  # a fresh reply may not omit it


@pytest.mark.parametrize("value, root, ok", [
    ("/v1", False, True), ("/", False, False), ("/", True, True), ("", True, False), ("/v1/", True, False),
    ("/a/:/b", False, True), ("/a:b", False, False), (None, False, False), ("/a b", False, False),
])
def test_endpoint_prefix_ok(value, root, ok):
    assert gm.endpoint_prefix_ok(value, root=root) is ok


@pytest.mark.parametrize("cluster", ["abcdefghijklmnop", "bff-service", "a1b2c3d4e5f6g7h8", "0123456789abcdef", "x" * 41])
def test_the_private_token_rule_agrees_with_graph_http(cluster):
    from agentflow import graph_http

    assert gm._token_shaped(cluster) is graph_http.token_shaped(cluster)


# --- issue-145: constants, wrappers and call sites ---


def test_issue145_versions_caps_and_late_fields():
    assert gm.EXTRACTOR_VERSIONS["csharp"] == "6"
    assert [gm.EXTRACTOR_VERSIONS[x] for x in ("typescript", "tsx", "javascript")] == ["7", "7", "7"]
    assert {"consts", "wrappers", "sites"} <= set(gm.LATE_FIELDS)
    assert (gm.MAX_CONSTS, gm.CONST_MEMBERS, gm.MAX_WRAPPERS, gm.MAX_CALL_SITES) == (2000, 2000, 256, 5000)
    assert (gm.SITE_ARGS_MAX, gm.ARG_PARTS_MAX) == (8, 33)


def _check145(**rows):
    raw = {"lang": "csharp", **{k: [dataclasses.asdict(r) for r in v] for k, v in rows.items()}}
    return gm.check_facts({**gm.to_json(gm.Facts(lang="csharp")), **raw}, "csharp", 100)


TOKEN = "0123456789abcdef0123456789abcdef01234567"


@pytest.mark.parametrize("const, ok", [
    (Const("ActionUrl.List", "/v1/x/listbyids", "path", 3), True),
    (Const("ActionUrl.Item", "/v1/x/:", "path", 3), True),
    (Const("A.B.C.D", "/v1/x", "url", 3), True),
    (Const("A.B.C.D.E", "/v1/x", "path", 3), False),
    (Const("A-B", "/v1/x", "path", 3), False),
    (Const("A.X", "/v1/x", "key", 3), False),
    (Const("A.X", "Product", "path", 3), False),
    (Const("A.X", "/:", "path", 3), False),
    (Const("A.X", f"/v1/{TOKEN}", "path", 3), False),
    (Const("A.X", "/v1/x", "path", 0), False),
    (Const("A.X", "/v1/x", "path", 101), False),
])
def test_check_facts_consts(const, ok):
    assert (_check145(consts=[const]) is not None) is ok


@pytest.mark.parametrize("w, ok", [
    (Wrapper("CallAPIGetAsync", 0, 1, 1, "GET", 3), True),
    (Wrapper("Post", 0, 1, 2, "POST", 3), True),
    (Wrapper("get", 0, 1, 1, "ANY", 3), True),
    (Wrapper("a.b", 0, 1, 1, "GET", 3), False),
    (Wrapper("w", 1, 1, 1, "GET", 3), False),
    (Wrapper("w", 0, 2, 1, "GET", 3), False),
    (Wrapper("w", 0, 1, 9, "GET", 3), False),
    (Wrapper("w", 0, 1, 1, "FETCH", 3), False),
    (Wrapper("w", 0, -1, 1, "GET", 3), False),
    (Wrapper("w", 0, 1, 1, "GET", 0), False),
])
def test_check_facts_wrappers(w, ok):
    assert (_check145(wrappers=[w]) is not None) is ok


REF, HOLE = Part("ref", "ActionUrl.List"), Part("hole", "")


@pytest.mark.parametrize("site, ok", [
    (CallSite("", "GET", (Arg(0, (REF,)),), 3), True),
    (CallSite("CallAPIGetAsync", "", (Arg(0, (REF,)), Arg(1, (HOLE,))), 3), True),
    (CallSite("", "GET", (Arg(0, (Part("helper", "ActionUrl.Api,ActionUrl.List"),)),), 3), True),
    (CallSite("", "GET", (Arg(0, (Part("text", "/v1/x/"), HOLE)),), 3), True),
    (CallSite("x", "GET", (Arg(0, (REF,)),), 3), False),
    (CallSite("", "", (Arg(0, (REF,)),), 3), False),
    (CallSite("w", "", (Arg(1, (REF,)),), 3), False),
    (CallSite("w", "", tuple(Arg(i, (HOLE,)) for i in range(9)), 3), False),
    (CallSite("w", "", (), 3), False),
    (CallSite("a.b", "", (Arg(0, (REF,)),), 3), False),
    (CallSite("", "FETCH", (Arg(0, (REF,)),), 3), False),
    (CallSite("", "GET", (Arg(0, (REF,)), Arg(1, (REF,))), 3), False),
    (CallSite("", "GET", (Arg(0, ()),), 3), False),
    (CallSite("", "GET", (Arg(0, (Part("text", "/v1/x?key=1"),)),), 3), False),
    (CallSite("", "GET", (Arg(0, (Part("text", f"/v1/{TOKEN}"),)),), 3), False),
    (CallSite("", "GET", (Arg(0, (Part("hole", "x"),)),), 3), False),
    (CallSite("", "GET", (Arg(0, (Part("ref", "a b"),)),), 3), False),
    (CallSite("", "GET", (Arg(0, (Part("what", "x"),)),), 3), False),
    (CallSite("", "GET", (Arg(0, (Part("helper", ",".join(["A.B"] * 9)),)),), 3), False),
    (CallSite("", "GET", (Arg(0, (Part("helper", ""),)),), 3), False),
    (CallSite("", "GET", (Arg(0, (HOLE,) * 34),), 3), False),
    (CallSite("", "GET", (Arg(0, (HOLE,) * 33),), 3), True),
    (CallSite("", "GET", (Arg(0, (REF,)),), 101), False),
])
def test_check_facts_sites(site, ok):
    assert (_check145(sites=[site]) is not None) is ok


def test_issue145_row_caps():
    assert _check145(consts=[Const("A.X", "/v1/x", "path", 3)] * gm.MAX_CONSTS) is not None
    assert _check145(consts=[Const("A.X", "/v1/x", "path", 3)] * (gm.MAX_CONSTS + 1)) is None
    assert _check145(wrappers=[Wrapper("w", 0, 1, 1, "GET", 3)] * (gm.MAX_WRAPPERS + 1)) is None
    assert _check145(sites=[CallSite("", "GET", (Arg(0, (REF,)),), 3)] * (gm.MAX_CALL_SITES + 1)) is None


def test_issue145_facts_round_trip_through_to_json():
    facts = _check145(
        consts=[Const("A.X", "/v1/x", "path", 3)],
        wrappers=[Wrapper("w", 0, 1, 2, "POST", 4)],
        sites=[CallSite("w", "", (Arg(0, (Part("text", "/v1/"), REF)), Arg(1, (HOLE,))), 5)],
    )
    assert gm.check_facts(gm.to_json(facts), "csharp", 100) == facts
    assert gm.to_json(facts)["sites"] == [{
        "name": "w", "client": "", "line": 5,
        "args": [{"index": 0, "parts": [{"kind": "text", "text": "/v1/"}, {"kind": "ref", "text": "ActionUrl.List"}]},
                 {"index": 1, "parts": [{"kind": "hole", "text": ""}]}],
    }]


def test_a_cached_row_without_the_new_fields_reads_as_none():
    old = {k: v for k, v in gm.to_json(gm.Facts(lang="csharp")).items() if k not in ("consts", "wrappers", "sites")}
    f = gm.check_facts(old, "csharp", 10, cached=True)
    assert (f.consts, f.wrappers, f.sites) == ((), (), ())
    assert gm.check_facts(old, "csharp", 10) is None


def test_only_languages_that_read_constants_may_carry_them():
    raw = {**gm.to_json(gm.Facts(lang="python")), "consts": [dataclasses.asdict(Const("A.X", "/v1/x", "path", 3))]}
    assert gm.check_facts(raw, "python", 100) is None
    assert gm.check_facts({**raw, "lang": "typescript"}, "typescript", 100) is not None
