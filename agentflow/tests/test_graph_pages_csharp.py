"""graph_pages_csharp: MVC conventions, conventional actions and `View()` calls of C# (pure rules, then the exact worker)."""

from __future__ import annotations

import os

import pytest

from agentflow import graph_model as gm
from agentflow import graph_pages_csharp as pages
from agentflow.graph_http import ROUTES_PER_HANDLER
from agentflow.graph_parse import Parser

DEFAULT = pages.DEFAULT_TEMPLATE
AREA_TEMPLATE = "{area:exists}/{controller=Home}/{action=Index}/{id?}"


# --- the pure rules ---


def test_expand_the_default_template():
    assert pages.expand_convention(DEFAULT, "", "HomeController", "Index") == [
        "/", "/Home", "/Home/Index", "/Home/Index/{id?}"]
    assert pages.expand_convention(DEFAULT, "", "OrdersController", "Edit") == ["/Orders/Edit", "/Orders/Edit/{id?}"]
    assert pages.expand_convention(DEFAULT, "", "OrdersController", "Index") == [
        "/Orders", "/Orders/Index", "/Orders/Index/{id?}"]


def test_a_default_equal_to_the_value_is_compared_without_case():
    assert pages.expand_convention("{controller=home}/{action=INDEX}", "", "HomeController", "Index") == [
        "/", "/Home", "/Home/Index"]


def test_a_controller_with_no_suffix_is_used_as_it_is():
    assert pages.expand_convention("{controller}/{action}", "", "Orders", "Edit") == ["/Orders/Edit"]


def test_literals_and_other_parameters_are_kept_and_only_optional_ones_are_dropped():
    assert pages.expand_convention("api/{version:int}/{controller}/{action}/{*rest}", "", "AController", "B") == [
        "/api/{version:int}/A/B/{*rest}"]
    assert pages.expand_convention("v1/{controller}/{id?}", "", "AController", "B") == ["/v1/A", "/v1/A/{id?}"]
    assert pages.expand_convention("{controller}.{action}", "", "AController", "B") == ["/A.B"]


def test_expand_areas():
    assert "/Ops/Admin" in pages.expand_convention(AREA_TEMPLATE, "Ops", "AdminController", "Index")
    assert pages.expand_convention(AREA_TEMPLATE, "", "AdminController", "Index") == []
    assert pages.expand_convention(AREA_TEMPLATE, "Ops", "AdminController", "Index", convention_area="Sales") == []
    # a convention of an area matches only the actions of that area, whatever its template says
    assert pages.expand_convention("Ops/{controller}/{action}", "Ops", "AController", "B", convention_area="Ops") == [
        "/Ops/A/B"]
    assert pages.expand_convention("Ops/{controller}/{action}", "Sales", "AController", "B", convention_area="Ops") == []
    assert pages.expand_convention("Ops/{controller}/{action}", "", "AController", "B", convention_area="Ops") == []
    # a template with no area token never matches an action that has an area
    assert pages.expand_convention(DEFAULT, "Ops", "HomeController", "Index") == []


def test_expand_is_capped():
    template = "/".join(f"{{p{i}?}}" for i in range(30))
    got = pages.expand_convention(template, "", "HomeController", "Index")
    assert len(got) == ROUTES_PER_HANDLER and len(set(got)) == len(got)


def test_view_and_controller_paths():
    got = pages.view_paths("src/Web/Controllers/HomeController.cs", "Home", "", "Index")
    assert got[:4] == ["src/Web/Controllers/Views/Home/Index.cshtml", "src/Web/Controllers/Views/Shared/Index.cshtml",
                       "src/Web/Views/Home/Index.cshtml", "src/Web/Views/Shared/Index.cshtml"]
    assert len(got) == 2 * pages.VIEW_DEPTH and got[-2:] == ["Views/Home/Index.cshtml", "Views/Shared/Index.cshtml"]
    areas = pages.view_paths("src/Web/Areas/Ops/Controllers/AdminController.cs", "Admin", "Ops", "Edit")
    assert areas[:4] == ["src/Web/Areas/Ops/Controllers/Areas/Ops/Views/Admin/Edit.cshtml",
                         "src/Web/Areas/Ops/Controllers/Areas/Ops/Views/Shared/Edit.cshtml",
                         "src/Web/Areas/Ops/Controllers/Views/Admin/Edit.cshtml",
                         "src/Web/Areas/Ops/Controllers/Views/Shared/Edit.cshtml"]
    assert "src/Web/Areas/Ops/Views/Admin/Edit.cshtml" in areas

    owners = pages.controller_paths("src/Web/Views/Home/Index.cshtml", "Home", "")
    assert owners[:3] == ["src/Web/Views/Home/Controllers/HomeController.cs", "src/Web/Views/Controllers/HomeController.cs",
                          "src/Web/Controllers/HomeController.cs"]
    assert owners[-1] == "src/Controllers/HomeController.cs" and len(owners) == pages.VIEW_DEPTH
    assert pages.controller_paths("Views/Home/Index.cshtml", "Home", "Ops")[:2] == [
        "Views/Home/Areas/Ops/Controllers/HomeController.cs", "Views/Home/Controllers/HomeController.cs"]


# --- the exact worker ---


@pytest.fixture(scope="module")
def exact():
    p = Parser(download=bool(os.environ.get("CI")))  # CI may download; a developer machine uses its cache
    if gm.is_coarse(p.languages.get("typescript", gm.COARSE_VERSION)):
        p.close()
        if os.environ.get("CI"):
            pytest.fail("the locked grammars did not start in CI")
        pytest.skip("the tree-sitter grammars are not in uv's cache: run `agentflow graph build` once with network access")
    yield p
    p.close()


def _facts(exact, src: str, name: str = "U.cs") -> gm.Facts:
    f = exact.parse(name, "csharp", src.encode())
    assert f.lang == "csharp" and "syntax_error" not in f.notes and not any(n.startswith(("parser_", "worker_")) for n in f.notes), f.notes
    return f


PROGRAM = '''var app = builder.Build();
app.MapControllerRoute("default", "{controller=Home}/{action=Index}/{id?}");
app.MapAreaControllerRoute("ops", "Ops", "Ops/{controller}/{action}");
app.MapDefaultControllerRoute();
app.MapControllerRoute("x", pattern);
'''


def test_conventions_and_actions(exact):
    f = _facts(exact, PROGRAM, "Program.cs")
    assert f.conventions == (gm.Convention(DEFAULT, "", 2), gm.Convention("Ops/{controller}/{action}", "Ops", 3),
                             gm.Convention(DEFAULT, "", 4))
    assert f.notes == ("conventions_skipped: 1",)
    assert f.actions == () and f.wires == ()


def test_named_arguments_and_an_endpoints_receiver(exact):
    src = ('endpoints.MapControllerRoute(pattern: "{controller}/{action}", name: "a");\n'
           'endpoints.MapAreaControllerRoute(areaName: "Ops", pattern: "{controller}", name: "b");\n'
           'endpoints.MapControllerRoute(name: "c", "{controller=Home}");\n'
           'app.MapAreaControllerRoute("d", $"{area}", "x");\n'
           'app.MapControllerRoute("e", "{id:regex(^a$)}");\n')
    f = _facts(exact, src, "Program.cs")
    assert [(c.template, c.area, c.line) for c in f.conventions] == [
        ("{controller}/{action}", "", 1), ("{controller}", "Ops", 2), ("{controller=Home}", "", 3)]
    assert f.notes == ("conventions_skipped: 2",)  # an interpolated area; a template the model would refuse


def test_conventions_are_capped_per_file(exact):
    f = _facts(exact, "app.MapDefaultControllerRoute();\n" * (gm.CONVENTIONS_MAX + 3), "Program.cs")
    assert len(f.conventions) == gm.CONVENTIONS_MAX and f.notes == ("conventions_skipped: 3",)


def test_a_custom_convention_class_is_counted_and_gives_no_fact(exact):
    src = ('class A : IControllerModelConvention { }\nclass B : Base, IApplicationModelConvention { }\n'
           'class C : IActionModelConvention { }\nclass D : IOtherConvention { }\n')
    f = _facts(exact, src)
    assert f.conventions == () and f.notes == ("conventions_skipped: 3",)


CONTROLLERS = '''using Microsoft.AspNetCore.Mvc;
namespace Shop;
public class HomeController : Controller {
    public IActionResult Index() => View();
    [HttpPost] public IActionResult Save() => View();
    [NonAction] public void Helper() { }
    private IActionResult Hidden() => View();
    public static IActionResult Stat() => null;
    [HttpGet("x")] public IActionResult Templated() => View();
    [HttpGet] [HttpPost] public IActionResult Both() => View();
    [Route("r")] public IActionResult Routed() => View();
    [AcceptVerbs("PUT", "PATCH")] public IActionResult Verbs() => View();
    [AcceptVerbs("GET", Route = "v")] public IActionResult VerbsTemplated() => View();
    public abstract IActionResult Abstract();
}
[ApiController]
public class OrdersController : ControllerBase {
    [HttpGet("{id}")] public IActionResult One(int id) => Ok();
    public IActionResult Plain() => Ok();
}
[Route("t/[controller]")]
public class TaggedController : Controller { public IActionResult Index() => View(); }
public class Helper { public IActionResult Index() => null; }
'''


def test_conventional_actions(exact):
    f = _facts(exact, CONTROLLERS, "Shop/HomeController.cs")
    assert [(a.controller, a.action, a.method, a.area, a.line) for a in f.actions] == [
        ("HomeController", "Index", "GET", "", 4), ("HomeController", "Save", "POST", "", 5),
        ("HomeController", "Both", "GET", "", 10), ("HomeController", "Both", "POST", "", 10),
        ("HomeController", "Verbs", "PUT", "", 12), ("HomeController", "Verbs", "PATCH", "", 12)]
    # a method with a template of its own is attribute routed: K3c's route, and no action
    assert [(r.method, r.path, r.name) for r in f.routes] == [
        ("GET", "/x", "HomeController.Templated"), ("ANY", "/r", "HomeController.Routed"),
        ("GET", "/v", "HomeController.VerbsTemplated"), ("GET", "/:", "OrdersController.One")]


def test_a_conventional_method_makes_no_route_and_an_api_controller_makes_no_action(exact):
    f = _facts(exact, CONTROLLERS, "Shop/HomeController.cs")
    assert [r.name for r in f.routes] == [
        "HomeController.Templated", "HomeController.Routed", "HomeController.VerbsTemplated", "OrdersController.One"]
    assert not any(a.controller in ("OrdersController", "TaggedController", "Helper") for a in f.actions)


def test_a_controller_by_its_base_class_and_an_area_attribute(exact):
    src = ('[Area("Ops")]\npublic class Admin : Controller {\n'
           '    public IActionResult Index() => View();\n'
           '    [Area("Sales")] [HttpDelete] public IActionResult Drop() => View();\n'
           '    [Area(name)] public IActionResult Dyn() => View();\n}\n')
    f = _facts(exact, src)
    assert [(a.controller, a.action, a.method, a.area) for a in f.actions] == [
        ("Admin", "Index", "GET", "Ops"), ("Admin", "Drop", "DELETE", "Sales")]
    assert f.routes == () and f.notes == ("actions_skipped: 1",)  # `[Area(name)]`: an area that is not known


@pytest.mark.parametrize("area", ["a-b", "My Area", "a.b", ""])
def test_an_area_the_model_would_refuse_skips_the_action_and_keeps_the_file(exact, area):
    on_class = (f'[Area("{area}")]\npublic class AdminController : Controller {{\n'
                '    public IActionResult Index() => View();\n    public IActionResult Other() => View();\n}\n'
                'public class OkController : Controller { public IActionResult Home() => View(); }\n')
    f = _facts(exact, on_class)
    on_method = (f'public class AdminController : Controller {{\n    [Area("{area}")] public IActionResult Index() => View();\n'
                 '    public IActionResult Other() => View();\n}\n')
    g = _facts(exact, on_method)
    if area:
        assert [(a.controller, a.action) for a in f.actions] == [("OkController", "Home")]
        assert f.notes == ("actions_skipped: 2",)
        assert [(a.action, a.area) for a in g.actions] == [("Other", "")] and g.notes == ("actions_skipped: 1",)
    else:  # an empty area is none
        assert [a.action for a in f.actions] == ["Index", "Other", "Home"] and f.notes == ()
    assert len(f.wires) == 3  # the file's other facts survive
    assert {w.src for w in g.wires} == {"AdminController.Index", "AdminController.Other"}


def test_a_nested_controller_gives_no_action_and_is_counted(exact):
    src = 'class Outer { public class HomeController : Controller { public IActionResult Index() => View(); } }\n'
    f = _facts(exact, src)
    assert f.actions == () and f.notes == ("actions_skipped: 1",)
    assert [(w.src, w.dst) for w in f.wires] == [("Outer.HomeController.Index", "")]


def test_view_wires(exact):
    src = ('public class HomeController : Controller {\n'
           '    public IActionResult Index() { return View(); }\n'
           '    public IActionResult Saved() { return View("Saved"); }\n'
           '    public IActionResult Part() { return PartialView("_Card", model); }\n'
           '    public IActionResult Raw() { return View("~/Views/X.cshtml"); }\n'
           '    public IActionResult Shared() { return View("Shared/Card"); }\n'
           '    public IActionResult Model() { return View(model); }\n'
           '    public IActionResult Dyn() { return View($"A{b}"); }\n'
           '    public IActionResult Named() { return this.View(viewName: "Named"); }\n'
           '    public IActionResult Local() { IActionResult Inner() => View("Inner"); return Inner(); }\n'
           '    public IActionResult Other() { return Json(View); }\n'
           '}\n'
           'public class Helper { IActionResult M() => View(); }\n')
    f = _facts(exact, src)
    assert [(w.how, w.src, w.dst, w.line) for w in f.wires] == [
        ("view", "HomeController.Index", "", 2), ("view", "HomeController.Saved", "Saved", 3),
        ("view", "HomeController.Part", "_Card", 4), ("view", "HomeController.Model", "", 7),
        ("view", "HomeController.Named", "Named", 9), ("view", "HomeController.Local", "Inner", 10)]
    assert f.notes == ("views_skipped: 3",)  # a path with `~` or `/`, and a name that is not a literal


def test_a_view_name_the_model_would_refuse_is_counted(exact):
    f = _facts(exact, 'class AController : Controller { IActionResult M() { return View("a-b"); } }\n')
    assert f.wires == () and f.notes == ("views_skipped: 1",)


def test_views_and_actions_are_cut_to_their_caps(exact):
    many = "".join(f"public IActionResult A{i}() => View(); " for i in range(gm.MAX_ACTIONS + 5))
    f = _facts(exact, f"class AController : Controller {{ {many} }}\n")
    assert len(f.actions) == gm.MAX_ACTIONS and "actions_cut: 5" in f.notes
    assert len(f.wires) == min(gm.MAX_ACTIONS + 5, gm.MAX_WIRES) and f"views_cut: {gm.MAX_ACTIONS + 5 - gm.MAX_WIRES}" in f.notes


def test_a_hostile_attribute_list_costs_a_count_not_time(exact):
    attrs = "[A]" * 5000
    f = _facts(exact, f"{attrs} class HomeController : Controller {{ {attrs} public IActionResult Index() => View(); }}\n")
    assert f.actions == ()  # attributes it could not read: it is not known to be conventional
