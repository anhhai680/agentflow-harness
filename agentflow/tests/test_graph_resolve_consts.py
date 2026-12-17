"""Issue 145: a call site's constants and wrappers resolved across files (`graph_resolve.resolved_calls`)."""

from __future__ import annotations

import pytest
from test_graph_resolve import Idx

import agentflow.graph_resolve_routes as gr
from agentflow.graph_http import SEGMENT_LOOKUPS, seg_keys
from agentflow.graph_model import Arg, Call, CallSite, Const, Facts, Part, Route, Wrapper
from agentflow.graph_resolve import derived_wants, provided, resolve, wanted
from agentflow.graph_resolve_core import MAX_SAME_NAME
from agentflow.graph_resolve_routes import Resolved, resolved_calls

H = Part("hole", "")


def ref(n):
    return Part("ref", n)


def site(name, client, *args, line=10):
    return CallSite(name, client, tuple(Arg(i, a) for i, a in enumerate(args)), line)


URLS = Facts(lang="csharp", consts=(Const("ActionUrl.List", "/v1/x/listbyids", "path", 3), Const("ActionUrl.Api", "/api", "url", 4)))
WRAP = Facts(lang="csharp", wrappers=(Wrapper("CallAPIGetAsync", 0, 1, 1, "GET", 5),))
GET_LIST = Call("GET", "/v1/x/listbyids", 10, "client")


def world(caller: Facts, **more: Facts) -> tuple[Idx, Facts]:
    return Idx({"Urls.cs": URLS, "Api.cs": WRAP, "Svc.cs": caller, **more}), caller


def test_keys_stay_inside_the_family():
    assert {"const:csharp:ActionUrl.List", "const:csharp:ActionUrl.Api"} <= provided("Urls.cs", URLS)
    assert "wrap:csharp:CallAPIGetAsync/1" in provided("Api.cs", WRAP)
    caller = Facts(lang="typescript", sites=(site("get", "", (ref("Api.Urls.List"),)),))
    assert {"const:js:Api.Urls.List", "wrap:js:get/1"} <= wanted("a.ts", caller)
    assert not {k for k in wanted("a.ts", caller) if k.startswith(("const:csharp", "wrap:csharp"))}


def test_a_wrapper_is_provided_for_every_arity_it_takes():
    two = Facts(lang="csharp", wrappers=(Wrapper("Go", 0, 1, 3, "GET", 5),))
    assert {f"wrap:csharp:Go/{n}" for n in (1, 2, 3)} <= provided("A.cs", two)
    assert "wrap:csharp:Go/4" not in provided("A.cs", two) and "wrap:csharp:Go/0" not in provided("A.cs", two)


def test_a_client_site_and_a_wrapper_site_resolve():
    idx, caller = world(Facts(lang="csharp", sites=(site("", "GET", (ref("ActionUrl.List"),)),
                                                    site("CallAPIGetAsync", "", (ref("ActionUrl.List"),), line=11))))
    got = resolved_calls("Svc.cs", caller, idx)
    assert got == Resolved((GET_LIST, Call("GET", "/v1/x/listbyids", 11, "client")), 0, 0)
    assert derived_wants("Svc.cs", caller, idx) == frozenset(
        {"call:GET:/v1/x/listbyids", *seg_keys("/v1/x/listbyids", last=SEGMENT_LOOKUPS)})


@pytest.mark.parametrize("names, want", [
    ("ActionUrl.Api,ActionUrl.List", Resolved((GET_LIST,), 0, 0)),
    ("ActionUrl.Api", Resolved((), 1, 0)),
    ("ActionUrl.List,ActionUrl.Two", Resolved((), 1, 0)),
])
def test_one_helper_needs_exactly_one_path_constant(names, want):
    two = Facts(lang="csharp", consts=(Const("ActionUrl.Two", "/v1/two/x", "path", 1),))
    idx, caller = world(Facts(lang="csharp", sites=(site("", "GET", (Part("helper", names),)),)), **{"Two.cs": two})
    assert resolved_calls("Svc.cs", caller, idx) == want


@pytest.mark.parametrize("value, want", [("/v1/x/listbyids", Resolved((GET_LIST,), 0, 0)), ("/v1/x/other", Resolved((), 1, 0))])
def test_a_constant_in_two_files_resolves_only_when_the_values_agree(value, want):  # Q1 = A
    copy = Facts(lang="csharp", consts=(Const("ActionUrl.List", value, "path", 1),))
    idx, caller = world(Facts(lang="csharp", sites=(site("", "GET", (ref("ActionUrl.List"),)),)), **{"Copy.cs": copy})
    assert resolved_calls("Svc.cs", caller, idx) == want


def test_more_than_max_same_name_providers_is_unresolved():
    copies = {f"C{i}.cs": URLS for i in range(MAX_SAME_NAME)}
    idx, caller = world(Facts(lang="csharp", sites=(site("", "GET", (ref("ActionUrl.List"),)),)), **copies)
    assert resolved_calls("Svc.cs", caller, idx) == Resolved((), 1, 0)


def test_wrappers_that_disagree_give_no_call_and_one_count():
    post = Facts(lang="csharp", wrappers=(Wrapper("CallAPIGetAsync", 0, 1, 1, "POST", 2),))
    idx, caller = world(Facts(lang="csharp", sites=(site("CallAPIGetAsync", "", (ref("ActionUrl.List"),)),)), **{"Post.cs": post})
    assert resolved_calls("Svc.cs", caller, idx) == Resolved((), 1, 0)


def test_a_wrapper_takes_its_path_from_its_own_argument_position():
    second = Facts(lang="csharp", wrappers=(Wrapper("Send", 1, 2, 2, "PUT", 2),))
    caller = Facts(lang="csharp", sites=(site("Send", "", (Part("text", "x"),), (ref("ActionUrl.List"),)),))
    idx, _ = world(caller, **{"Send.cs": second})
    assert resolved_calls("Svc.cs", caller, idx).calls == (Call("PUT", "/v1/x/listbyids", 10, "client"),)


def test_an_any_wrapper_is_a_call_in_js_only():
    any_js = Facts(lang="typescript", wrappers=(Wrapper("send", 0, 1, 1, "ANY", 2),),
                   consts=(Const("U.List", "/v1/x/listbyids", "path", 1),))
    caller = Facts(lang="typescript", sites=(site("send", "", (ref("U.List"),)),))
    idx = Idx({"w.ts": any_js, "c.ts": caller})
    assert resolved_calls("c.ts", caller, idx).calls == (Call("ANY", "/v1/x/listbyids", 10, "client"),)
    any_cs = Facts(lang="csharp", wrappers=(Wrapper("send", 0, 1, 1, "ANY", 2),),
                   consts=(Const("U.List", "/v1/x/listbyids", "path", 1),))
    caller_cs = Facts(lang="csharp", sites=(site("send", "", (ref("U.List"),)),))
    assert resolved_calls("c.cs", caller_cs, Idx({"w.cs": any_cs, "c.cs": caller_cs})) == Resolved((), 1, 0)


def test_a_js_site_never_reads_a_csharp_constant():
    caller = Facts(lang="typescript", sites=(site("", "GET", (ref("ActionUrl.List"),)),))
    idx, _ = world(caller)
    assert resolved_calls("Svc.cs", caller, idx) == Resolved((), 1, 0)


def test_no_wrapper_counts_no_client_only_for_a_path_constant():  # Q2 = A
    caller = Facts(lang="csharp", sites=(site("LibGet", "", (ref("ActionUrl.List"),)),
                                         site("LibGet", "", (Part("text", "/v1/x/listbyids"),), line=11)))
    idx, _ = world(caller)
    assert resolved_calls("Svc.cs", caller, idx) == Resolved((), 0, 1)


def test_an_unresolved_ref_is_a_hole():
    caller = Facts(lang="csharp", sites=(site("", "GET", (ref("Nope.Base"), Part("text", "/v1/x/items"))),
                                         site("", "GET", (ref("Nope.Alone"),), line=11)))
    idx, _ = world(caller)
    assert resolved_calls("Svc.cs", caller, idx) == Resolved((Call("GET", "/v1/x/items", 10, "client"),), 1, 0)


def test_a_url_constant_in_an_interpolation_keeps_its_path():
    caller = Facts(lang="csharp", sites=(site("", "GET", (ref("ActionUrl.Api"), Part("text", "/items/"), H)),))
    idx, _ = world(caller)
    assert resolved_calls("Svc.cs", caller, idx).calls == (Call("GET", "/api/items/:", 10, "client"),)


def test_the_lookup_budget_counts_the_rest(monkeypatch):
    monkeypatch.setattr(gr, "CONST_LOOKUPS", 2)
    consts = tuple(Const(f"K.C{i}", f"/v1/k/c{i}", "path", 1) for i in range(3))
    caller = Facts(lang="csharp", sites=tuple(site("", "GET", (ref(f"K.C{i}"),), line=10 + i) for i in range(3)))
    idx = Idx({"K.cs": Facts(lang="csharp", consts=consts), "Svc.cs": caller})
    got = resolved_calls("Svc.cs", caller, idx)
    assert len(got.calls) == 2 and got.unresolved == 1


def test_the_calls_are_cut_at_max_calls(monkeypatch):
    monkeypatch.setattr(gr, "MAX_CALLS", 1)
    caller = Facts(lang="csharp", sites=(site("", "GET", (Part("text", "/v1/a/b"),)), site("", "GET", (Part("text", "/v1/c/d"),))))
    assert len(resolved_calls("Svc.cs", caller, Idx({"Svc.cs": caller})).calls) == 1


def test_a_constant_of_the_same_file_resolves():
    me = Facts(lang="csharp", consts=URLS.consts, sites=(site("", "GET", (ref("ActionUrl.List"),)),))
    assert resolved_calls("Svc.cs", me, Idx({"Svc.cs": me})).calls == (GET_LIST,)


def test_a_file_with_no_sites_or_of_another_language_resolves_nothing():
    assert resolved_calls("a.py", Facts(lang="python", sites=(site("", "GET", (ref("A.B"),)),)), Idx({})) == Resolved((), 0, 0)
    assert resolved_calls("a.cs", Facts(lang="csharp"), Idx({})) == Resolved((), 0, 0)


def test_a_resolved_call_gets_the_references_edge_to_the_route():
    route = Facts(lang="csharp", routes=(Route("http", "GET", "/v1/x/listbyids", "XController.ListByIds", 7, "", "", ""),))
    idx, caller = world(Facts(lang="csharp", sites=(site("", "GET", (ref("ActionUrl.List"),)),)), **{"XController.cs": route})
    _, edges = resolve("r", "Svc.cs", caller, idx)
    assert any(e.kind == "references" and e.dst.endswith("http:GET:/v1/x/listbyids") for e in edges)


def test_coarse_facts_resolve_no_site():
    route = Facts(lang="csharp", routes=(Route("http", "GET", "/v1/x/listbyids", "XController.ListByIds", 7, "", "", ""),))
    idx, caller = world(Facts(lang="csharp", sites=(site("", "GET", (ref("ActionUrl.List"),)),)), **{"XController.cs": route})
    _, edges = resolve("r", "Svc.cs", caller, idx, coarse=True)
    assert not any(e.kind == "references" for e in edges)
