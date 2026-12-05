"""The Razor reader: pages, views and Blazor components read line by line (no grammar, stdlib only)."""

from __future__ import annotations

import time

from agentflow import graph_select
from agentflow.graph_model import (
    EXTRACTOR_VERSIONS,
    MAX_BINDS,
    MAX_IMPORTS,
    Bind,
    Call,
    Def,
    Import,
    Ref,
    check_facts,
    to_json,
)
from agentflow.graph_razor import LINE_MAX, PAGES_PER_FILE, extract, page_paths


def checked(facts, data: bytes):
    """`facts` after a round trip through `check_facts`, which must accept it as it is."""
    again = check_facts(to_json(facts), "razor", data.count(b"\n") + 1)
    assert again == facts
    return again


def read(path: str, source: str):
    data = source.encode()
    return checked(extract(path, data), data)


def route_rows(facts):
    return [(r.kind, r.method, r.path) for r in facts.routes]


def test_razor_page_routes():
    assert route_rows(read("Pages/Orders/Edit.cshtml", '@page "{id:int}"\n')) == [("http", "ANY", "/Orders/Edit/:")]
    assert route_rows(read("Pages/Orders/Index.cshtml", "@page\n")) == [("http", "ANY", "/Orders"), ("http", "ANY", "/Orders/Index")]
    assert route_rows(read("Areas/Ops/Pages/Jobs.cshtml", "@page\n")) == [("http", "ANY", "/Ops/Jobs")]
    assert route_rows(read("Pages/Orders/Edit.cshtml", '@page "/custom"\n')) == [("http", "ANY", "/custom")]
    assert route_rows(read("Pages/Index.cshtml", "@page\n")) == [("http", "ANY", "/"), ("http", "ANY", "/Index")]
    assert route_rows(read("Pages/Orders/Index.cshtml", '@page "{id}"\n')) == [
        ("http", "ANY", "/Orders/:"), ("http", "ANY", "/Orders/Index/:")]


def test_a_page_route_keeps_its_written_signature_and_line():
    (route,) = read("Pages/Orders/Edit.cshtml", '@model X\n@page "{id:int}"\n').routes
    assert (route.line, route.name, route.doc, route.handler) == (2, "", "", "")
    assert route.signature == "ANY /Orders/Edit/{id:int}"


def test_page_paths_before_the_token_rule():
    assert page_paths("src/Pages/Orders/Edit.cshtml", None) == ["/Orders/Edit"]
    assert page_paths("Pages/Orders/Edit.cshtml", "{id}") == ["/Orders/Edit/{id}"]
    assert page_paths("Pages/Orders/Edit.cshtml", "/x/{id}") == ["/x/{id}"]
    assert page_paths("Pages/A/Pages/B.cshtml", None) == ["/B"]  # the segments after the last Pages
    assert page_paths("Areas/Ops/Pages/Index.cshtml", None) == ["/Ops", "/Ops/Index"]
    assert page_paths("Views/Home/Index.cshtml", None) == []
    assert len(page_paths("Pages/Index.cshtml", None)) <= PAGES_PER_FILE


def test_page_outside_pages_or_a_partial_is_skipped():
    for path in ("Views/Home/Index.cshtml", "Pages/_Layout.cshtml", "Pages/Orders/_Row.cshtml"):
        facts = read(path, "@page\n")
        assert facts.routes == () and facts.notes == ("routes_skipped: 1",), path


def test_blazor_screen():
    facts = read("Components/Cart.razor", '@page "/cart"\n@inject ICartService Cart\n')
    assert [(r.kind, r.method, r.path, r.name, r.line, r.signature, r.doc) for r in facts.routes] == [
        ("screen", "", "/cart", "", 1, "", "")]
    assert facts.defs == (Def("Cart", "class", 1, 3, "", "", True),)
    assert facts.binds == (Bind("Cart", "Cart", "ICartService", (), "field", 2),)
    assert facts.refs == (Ref("ICartService", 2, "", "type"),)


def test_a_blazor_page_needs_a_rooted_literal_template():
    for source in ('@page "cart"\n', "@page\n", '@page "/c/@Id"\n'):
        facts = read("Cart.razor", source)
        assert facts.routes == () and facts.notes == (), source
    assert route_rows(read("Cart.razor", '@page "/cart/{id:int}"\n')) == [("screen", "", "/cart/:")]


def test_model_using_namespace_and_tag_helpers():
    source = (
        "@using Shop.Web.Models\n"
        "@using Lib = Shop.Core.Things\n"
        "@namespace Shop.Web.Views\n"
        "@model HomeModel\n"
        "@inject IClock Clock\n"
        '<form asp-controller="Home" asp-action="Save">\n'
        '<a asp-action="Index">x</a>\n'
        '<a asp-page="/Orders/Edit">y</a>\n'
    )
    facts = read("Views/Home/Index.cshtml", source)
    assert facts.imports == (Import("Shop.Web.Models", "*", "", 0, 1), Import("Shop.Core", "Things", "Lib", 0, 2))
    assert facts.package == "Shop.Web.Views"
    assert facts.refs == (
        Ref("HomeModel", 4, "", "type"),
        Ref("IClock", 5, "", "type"),
        Ref("HomeController.Save", 6, "", "call"),
        Ref("HomeController.Index", 7, "", "call"),
    )
    assert facts.binds == (Bind("", "Clock", "IClock", (), "field", 5),)
    assert facts.calls == (Call("ANY", "/Orders/Edit", 8, "client"),)
    assert facts.defs == () and facts.routes == ()


def test_an_action_without_a_views_folder_or_a_controller_is_not_read():
    facts = read("Pages/Orders/Edit.cshtml", '<a asp-action="Index">x</a>\n<a asp-page="Edit">y</a>\n<a asp-page="/Q/@id">z</a>\n')
    assert facts.refs == () and facts.calls == ()


def test_a_generic_model_or_inject_is_not_read():
    facts = read("Views/Home/Index.cshtml", "@model List<Item>\n@inject IOptions<Cfg> Opts\n@using static Foo.Bar\n")
    assert facts.refs == () and facts.binds == () and facts.imports == ()


def test_markup_is_never_read():
    facts = read("Views/Home/Index.cshtml", '<p>@Model.Secret @("x" + y)</p>\n@{ var token = "abc"; }\n<p>@model Hidden</p>\n')
    assert (facts.defs, facts.imports, facts.refs, facts.binds, facts.routes, facts.calls, facts.package, facts.notes) == ((), (), (), (), (), (), "", ())


def test_a_view_defines_nothing_and_a_component_defines_its_stem():
    assert read("Views/Home/Index.cshtml", "@model A\n").defs == ()
    assert read("C/Counter.razor", "x\n").defs == (Def("Counter", "class", 1, 2, "", "", True),)
    assert read("C/Bad Name.razor", "x\n").defs == ()
    assert read("C/Foo.Bar.razor", "x\n").defs == ()


def test_a_crlf_a_bom_and_indentation_read_like_the_plain_file():
    facts = read("Pages/Orders/Edit.cshtml", "﻿  @page \"{id}\"  \r\n\t@model EditModel\r\n")
    assert route_rows(facts) == [("http", "ANY", "/Orders/Edit/:")]
    assert facts.refs == (Ref("EditModel", 2, "", "type"),)


def test_a_non_utf8_file_is_a_note():
    data = b"@page\n\xff\xfe\x00"
    facts = checked(extract("Pages/A.cshtml", data), data)
    assert facts.notes == ("UnicodeDecodeError",) and facts.routes == () and facts.lang == "razor"


def test_an_unusable_template_is_dropped_and_counted():
    facts = read("Pages/Orders/Edit.cshtml", '@page "{*rest}/a b"\n')
    assert facts.routes == () and facts.notes == ("routes_skipped: 1",)


def test_hostile_razor_is_bounded():
    big = b"@page " + b"x" * (5 * 1024 * 1024) + b"\n"
    many_pages = b'@page "/a"\n' * 100_000
    many_uses = b"@using A.B\n" * 100_000
    many_injects = b"@inject IFoo Foo\n" * 100_000
    many_tags = b'<a asp-action="Go" asp-page="/A/B">\n' * 20_000
    long_line = b"@model " + b"A." * (LINE_MAX // 2 + 1) + b"B\n"
    for path, data in (("Pages/a.cshtml", big), ("Pages/a.cshtml", many_pages), ("Views/Home/a.cshtml", many_uses),
                       ("a.razor", many_injects), ("Views/Home/a.cshtml", many_tags), ("Views/Home/a.cshtml", long_line),
                       ("Pages/a.cshtml", b"\xff" * 10_000), ("Pages/a.cshtml", b"")):
        start = time.monotonic()
        facts = checked(extract(path, data), data)
        assert time.monotonic() - start < 2.0, path
        assert len(facts.routes) <= PAGES_PER_FILE and len(facts.imports) <= MAX_IMPORTS and len(facts.binds) <= MAX_BINDS
    assert len(read_many(many_pages).routes) == PAGES_PER_FILE
    assert read_many(many_pages).notes == (f"routes_skipped: {100_000 - PAGES_PER_FILE}",)
    assert read_many(big).notes == ("lines_skipped: 1",)
    assert read_many(long_line).notes == ("lines_skipped: 1",)


def read_many(data: bytes):
    return extract("Pages/a.cshtml", data)


def test_pages_past_the_cap_are_counted_without_building_routes(monkeypatch):
    from agentflow import graph_razor

    built = []
    real = graph_razor.code_template
    monkeypatch.setattr(graph_razor, "code_template", lambda p: built.append(p) or real(p))
    many_pages = b'@page "/a"\n' * 1_000
    facts = extract("Pages/a.cshtml", many_pages)
    assert len(facts.routes) == PAGES_PER_FILE and facts.notes == (f"routes_skipped: {1_000 - PAGES_PER_FILE}",)
    many_screens = b'@page "/a"\n' * 1_000
    screens = extract("A.razor", many_screens)
    assert len(screens.routes) == PAGES_PER_FILE and screens.notes == (f"routes_skipped: {1_000 - PAGES_PER_FILE}",)
    many_index = b'@page "x"\n' * 1_000
    index = extract("Pages/Index.cshtml", many_index)
    assert len(index.routes) == PAGES_PER_FILE and index.notes == (f"routes_skipped: {2 * 1_000 - PAGES_PER_FILE}",)
    assert len(built) <= 3 * PAGES_PER_FILE


def test_razor_is_a_language():
    assert graph_select.language("a/b.cshtml") == "razor"
    assert graph_select.language("a/b.razor") == "razor"
    assert graph_select.language("a/b.cs") == "csharp"
    assert EXTRACTOR_VERSIONS["razor"] == "1"
