"""C#'s MVC pages: convention routes, conventional actions and `View()` calls, from tree-sitter nodes, and the pure
path rules the resolver joins them with.

`read` is called by `graph_syntax_csharp.Walk.facts` in the worker, over the same tree `graph_http_csharp` reads. It
never evaluates, imports or resolves anything, keeps an explicit stack, and reads at most `SCAN` positions of every list
it iterates (`graph_http_csharp`'s readers, imported and never copied), so a hostile file costs a count and not time or
a crash. It uses the standard library, `graph_http`, `graph_http_csharp` and `graph_model` only.

A `Convention` is `MapControllerRoute(name, pattern)` (the pattern positional or `pattern:`), `MapAreaControllerRoute(name,
areaName, pattern)` or `MapDefaultControllerRoute()` (`DEFAULT_TEMPLATE`), on any receiver. A pattern or area that is not
a literal (or that the model would refuse), more than `CONVENTIONS_MAX` conventions in one file, and a class whose base
list names `IControllerModelConvention`, `IApplicationModelConvention` or `IActionModelConvention` (a convention the
engine cannot read) each add one `conventions_skipped` and give no fact.

An `Action` is a public, non-static, non-abstract method of a `conventional` class (a `*Controller` class, or one whose
base list names `Controller`, with no class `[Route]` and no `[ApiController]`) that has no `[NonAction]` and no route
template of its own (a verb attribute with a template, an `[AcceptVerbs(..., Route = "...")]` or a `[Route]` make it
attribute routed: `graph_http_csharp` gives it a route and no action). It is one record per verb: `[HttpGet]` and its
kin, `[AcceptVerbs("PUT", ...)]`, else `GET`. Its `area` is the method's `[Area("X")]` literal, else the class's. A class
with more than `SCAN` attributes is not known to be conventional. An action the model could not hold (a controller
nested in another type, an `[Area]` that is not a literal, a verb that is not one) adds one `actions_skipped`.

A `Wire("view", <action definition>, <name>, line)` is `View()`, `View("Name")`, `View(model)` and `PartialView(...)`,
called as a plain name or on `this`, inside a method of a class named `*Controller` (a `View` call elsewhere is no view).
A first argument that is a string is the view's name, `viewName:` too; any other first argument is the model, so the
view is the action's own (`dst` is ""). A name that holds `/` or `~`, that is not a literal or that the model would
refuse adds one `views_skipped` and gives no wire.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field

from agentflow.graph_http import ROUTES_PER_HANDLER, Found
from agentflow.graph_http_csharp import (
    _ABSENT,
    _STRINGS,
    _TYPES,
    ATTRIBUTES_PER_DECL,
    CLASS_ATTRIBUTES,
    HANDLER_ATTRIBUTES,
    SCAN,
    VERB_ATTRIBUTES,
    _accept_verbs,
    _attributes,
    _first_arguments,
    _is_plus,
    _literal,
    _method_name,
    _simple_name,
    _template,
)
from agentflow.graph_model import (
    _CONVENTION,
    CONVENTIONS_MAX,
    MAX_ACTIONS,
    MAX_WIRES,
    NAME_MAX,
    Action,
    Convention,
    Wire,
    ident,
)

DEFAULT_TEMPLATE = "{controller=Home}/{action=Index}/{id?}"
CONVENTION_METHODS = ("MapControllerRoute", "MapAreaControllerRoute", "MapDefaultControllerRoute")
VIEW_METHODS = ("View", "PartialView")
VIEW_DEPTH = 4  # ancestor directories of a file that a view or a controller is looked for in
CONVENTION_INTERFACES = frozenset(("IControllerModelConvention", "IApplicationModelConvention", "IActionModelConvention"))
_SUFFIX = "Controller"
_THIS = frozenset(("this", "this_expression"))
_TOKEN = re.compile(r"\{([^{}]*)\}")
_VALUES = ("controller", "action", "area")
_METHOD_ATTRIBUTES = frozenset({*HANDLER_ATTRIBUTES, "NonAction", "Area"})
_UNKNOWN = None  # an `[Area]` that is not a literal


@dataclass
class Pages:
    """What the reader found in one file, and the counts of what it dropped."""

    conventions: list[Convention] = field(default_factory=list)
    actions: list[Action] = field(default_factory=list)
    wires: list[Wire] = field(default_factory=list)  # how="view"
    skipped: dict[str, int] = field(default_factory=dict)  # conventions_skipped, actions_skipped, views_skipped

    def skip(self, kind: str) -> None:
        """Count one record the reader dropped; `kind` is `conventions`, `actions` or `views`."""
        name = f"{kind}_skipped"
        self.skipped[name] = self.skipped.get(name, 0) + 1

    def notes(self) -> list[str]:
        """The `<name>: <n>` notes of the counts. It cuts the actions at `MAX_ACTIONS` and the wires at `MAX_WIRES`
        (`actions_cut`, `views_cut`)."""
        notes = [f"{name}: {n}" for name in ("conventions_skipped", "actions_skipped", "views_skipped")
                 if (n := self.skipped.get(name, 0))]
        if len(self.actions) > MAX_ACTIONS:
            notes.append(f"actions_cut: {len(self.actions) - MAX_ACTIONS}")
            del self.actions[MAX_ACTIONS:]
        if len(self.wires) > MAX_WIRES:
            notes.append(f"views_cut: {len(self.wires) - MAX_WIRES}")
            del self.wires[MAX_WIRES:]
        return notes


# --- pure rules ---


def _controller_name(controller: str) -> str:
    return controller[: -len(_SUFFIX)] if controller.endswith(_SUFFIX) and len(controller) > len(_SUFFIX) else controller


def _token(body: str) -> tuple[str, bool, str | None]:
    """`(name, optional, default)` of a route parameter's text: `id:int?`, `controller=Home`, `*rest`."""
    head, eq, default = body.partition("=")
    return head.rstrip("?").split(":", 1)[0].lstrip("*").strip().lower(), head.endswith("?"), default if eq else None


def expand_convention(template: str, area: str, controller: str, action: str, *, convention_area: str = "") -> list[str]:
    """The paths, as written (a parameter stays `{x}`, for `graph_http.code_template`), a conventional action answers at
    through `template`, at most `ROUTES_PER_HANDLER`, shortest first.

    `area`, `controller` (with its `Controller` suffix, or without it) and `action` are the action's; `convention_area`
    is the convention's own (`MapAreaControllerRoute`'s). `{controller}` and `{controller=D}` are the controller without
    its suffix, `{action...}` the action, and `{area}` and `{area:exists}` the area (the action must have one). Any other
    `{x}`, `{x?}`, `{x:int}` or `{*x}` is a parameter and a literal stays. The variants are every prefix of the
    segments whose dropped tail is all optional (`?`) or defaulted to the value substituted for it (without case).
    A convention of an area matches only the actions of that area, and a template with no area token never matches an
    action that has an area, unless the convention is that area's."""
    if convention_area and convention_area.lower() != area.lower():
        return []
    values = {"controller": _controller_name(controller), "action": action, "area": area}
    segments: list[str] = []
    droppable: list[bool] = []
    area_token = False
    missing = False

    def replace(match: re.Match[str]) -> str:
        nonlocal area_token, missing
        name = _token(match.group(1))[0]
        if name not in _VALUES:
            return match.group(0)
        if name == "area":
            area_token = True
            missing = missing or not area
        return values[name]

    for segment in template.split("/"):
        if not segment:
            continue
        whole = _TOKEN.fullmatch(segment)
        if whole is None:
            segments.append(_TOKEN.sub(replace, segment))
            droppable.append(False)
            continue
        name, optional, default = _token(whole.group(1))
        if name not in _VALUES:
            segments.append(segment)
            droppable.append(optional and default is None)
            continue
        text = replace(whole)
        segments.append(text)
        droppable.append(optional or (default is not None and default.lower() == text.lower()))
    if missing or (area and not area_token and not convention_area):
        return []
    keep = len(segments)
    while keep > 0 and droppable[keep - 1]:
        keep -= 1
    return ["/" + "/".join(segments[:n]) for n in range(keep, len(segments) + 1)][:ROUTES_PER_HANDLER]


def _ancestors(path: str) -> list[str]:
    """The directories above the file `path`, nearest first, at most `VIEW_DEPTH`; the repository root is ""."""
    out: list[str] = []
    here = posixpath.dirname(path)
    while len(out) < VIEW_DEPTH:
        out.append(here)
        if not here:
            break
        here = posixpath.dirname(here)
    return out


def _under(directory: str, tail: str) -> str:
    return f"{directory}/{tail}" if directory else tail


def view_paths(controller_file: str, controller: str, area: str, view: str) -> list[str]:
    """Where the view `view` of `controller` (without its suffix) may be: `<D>/Views/<C>/<V>.cshtml` then
    `<D>/Views/Shared/<V>.cshtml` for each ancestor `D` of the controller's file, nearest first (the same two in
    `<D>/Areas/<A>/Views/` first, for an action in an area)."""
    out: list[str] = []
    for directory in _ancestors(controller_file):
        if area:
            out.append(_under(directory, f"Areas/{area}/Views/{controller}/{view}.cshtml"))
            out.append(_under(directory, f"Areas/{area}/Views/Shared/{view}.cshtml"))
        out.append(_under(directory, f"Views/{controller}/{view}.cshtml"))
        out.append(_under(directory, f"Views/Shared/{view}.cshtml"))
    return out


def controller_paths(view_file: str, controller: str, area: str) -> list[str]:
    """Where the controller (without its suffix) of a view may be: `<D>/Controllers/<C>Controller.cs` for each ancestor
    `D` of the view's file, nearest first (`<D>/Areas/<A>/Controllers/` first, for a view in an area)."""
    out: list[str] = []
    for directory in _ancestors(view_file):
        if area:
            out.append(_under(directory, f"Areas/{area}/Controllers/{controller}{_SUFFIX}.cs"))
        out.append(_under(directory, f"Controllers/{controller}{_SUFFIX}.cs"))
    return out


# --- the tree ---


def _bases(walk, node) -> list[str]:
    """The simple names of the types a class's base list names (the first `SCAN` of them)."""
    out: list[str] = []
    for i in range(min(node.child_count, SCAN)):
        lst = node.child(i)
        if lst is None or lst.type != "base_list":
            continue
        for j in range(min(lst.child_count, SCAN)):
            base = lst.child(j)
            if base is not None and base.type == "primary_constructor_base_type":
                base = base.child_by_field_name("type")
            if base is not None and base.is_named:
                out.append(_simple_name(walk, base))
        break
    return out


def conventional(walk, class_node) -> bool:
    """Whether the class is routed by convention: named `*Controller` or based on `Controller`, with no class
    `[Route]` and no `[ApiController]`. A class whose attributes are not all read is not known to be."""
    name = class_node.child_by_field_name("name")
    attrs, _, over = _attributes(walk, class_node, CLASS_ATTRIBUTES, ATTRIBUTES_PER_DECL)
    if over or attrs:
        return False
    return (name is not None and walk.text(name).endswith(_SUFFIX)) or "Controller" in _bases(walk, class_node)


def _area(walk, attrs) -> str | None:
    """The `[Area("X")]` literal among `attrs` (a declaration's attributes), "" for none, `_UNKNOWN` when it is not a
    literal."""
    for name, attr in attrs:
        if name == "Area":
            template = _template(walk, attr)
            return "" if template is _ABSENT else template
    return ""


def _verbs(walk, attrs) -> tuple[list[str] | None, bool]:
    """`(verbs, routed)` of a method's attributes: the verbs of its verb attributes in order (`[]` for none, None when
    one was written that is no verb), and whether any of them has a template of its own, or it has a `[Route]`."""
    verbs: list[str] = []
    routed = False
    bad = False
    for name, attr in attrs:
        if name == "Route":
            routed = routed or _template(walk, attr) is not _ABSENT
            continue
        if name in VERB_ATTRIBUTES:
            given, template = [VERB_ATTRIBUTES[name]], _template(walk, attr)
        elif name == "AcceptVerbs":
            scratch = Found()
            given, template = _accept_verbs(walk, attr, scratch)
            bad = bad or bool(scratch.skipped) or not given
        else:
            continue
        if template is not _ABSENT:
            routed = True
        verbs.extend(v for v in given if v not in verbs)
    return (None if bad else verbs), routed


def _actions(walk, node, qualified: str, pages: Pages) -> None:
    """One `Action` per verb of each conventional method of the class `node`."""
    body = node.child_by_field_name("body")
    if body is None:
        return
    class_area = _area(walk, _attributes(walk, node, ("Area",), 1)[0])
    seen: set[tuple[str, str, str, str]] = set()
    for member in body.named_children:
        if member.type != "method_declaration":
            continue
        keys = walk.keywords(member)
        if "public" not in keys or "static" in keys or "abstract" in keys:
            continue
        name_node = member.child_by_field_name("name")
        mname = walk.text(name_node) if name_node is not None and name_node.type == "identifier" else ""
        attrs, _, over = _attributes(walk, member, _METHOD_ATTRIBUTES, ATTRIBUTES_PER_DECL)
        if any(name == "NonAction" for name, _ in attrs):
            continue
        own = _area(walk, attrs)
        area = class_area if own == "" else own
        verbs, routed = _verbs(walk, attrs)
        if routed:
            continue
        if over or verbs is None or area is _UNKNOWN or "." in qualified or not mname or ident(mname) is None \
                or ident(qualified) is None or (area and (ident(area) is None or "." in area)):
            pages.skip("actions")
            continue
        line = walk.line(member.start_point[0])
        for verb in verbs or ["GET"]:
            key = (qualified, mname, verb, area)
            if key not in seen:
                seen.add(key)
                pages.actions.append(Action(qualified, mname, verb, area, line))


def _param(walk, given, label: str, index: int):
    """The argument written `label:`, else the unlabeled argument at `index`, else None."""
    for name, expr in given:
        if name is not None and walk.text(name) == label:
            return expr
    if index < len(given) and given[index][0] is None:
        return given[index][1]
    return None


def _convention(walk, node, pages: Pages) -> None:
    """A `Convention` of `<recv>.MapControllerRoute(...)` and its kin."""
    method = _method_name(walk, node)
    if method not in CONVENTION_METHODS:
        return
    args = node.child_by_field_name("arguments")
    given = _first_arguments(args, SCAN) if args is not None else []
    area = ""
    if method == "MapDefaultControllerRoute":
        template: str | None = DEFAULT_TEMPLATE
    else:
        template = _literal(walk, _param(walk, given, "pattern", 1 if method == "MapControllerRoute" else 2))
        if method == "MapAreaControllerRoute":
            written = _literal(walk, _param(walk, given, "areaName", 1))
            area = written if written is not None else ""
            if written is None or ident(area) is None or "." in area:
                template = None
    if template is None or _CONVENTION.fullmatch(template) is None or ".." in template.split("/") \
            or len(pages.conventions) >= CONVENTIONS_MAX:
        pages.skip("conventions")
        return
    pages.conventions.append(Convention(template, area, walk.line(node.start_point[0])))


def _view(walk, node, method: str, pages: Pages) -> None:
    """A `Wire("view", method, name, line)` of `View(...)` or `PartialView(...)`, or its count."""
    func = node.child_by_field_name("function")
    if func is None:
        return
    if func.type == "member_access_expression":
        owner = func.child_by_field_name("expression")
        if owner is None or owner.type not in _THIS:
            return
        func = func.child_by_field_name("name")
    if func is None or func.type != "identifier" or walk.text(func) not in VIEW_METHODS:
        return
    args = node.child_by_field_name("arguments")
    given = _first_arguments(args, 1) if args is not None else []
    name = ""
    if given:
        label, expr = given[0]
        if (label is None or walk.text(label) == "viewName") and (expr.type in _STRINGS or _is_plus(expr)):
            literal = _literal(walk, expr)
            if literal is None or "/" in literal or "~" in literal or ident(literal) is None:
                pages.skip("views")
                return
            name = literal
    pages.wires.append(Wire("view", method, name, walk.line(node.start_point[0])))


def read(walk, root) -> Pages:
    """The conventions, conventional actions and view wires of one C# file, and the counts of what was dropped.

    `walk` is the file's `graph_syntax_csharp.Walk`; `root` is the tree's root node. Never raises on a tree."""
    pages = Pages()
    # (node, qualified prefix, whether the enclosing class is named *Controller, the enclosing controller method)
    stack: list[tuple[object, str, bool, str]] = [(root, "", False, "")]
    while stack:
        node, outer, controller, method = stack.pop()
        kind = node.type
        if kind in _TYPES:
            name_node = node.child_by_field_name("name")
            name = walk.text(name_node) if name_node is not None else ""
            outer = (outer + name + ".")[: NAME_MAX + 1]
            controller = kind == "class_declaration" and name.endswith(_SUFFIX)
            method = ""
            if kind == "class_declaration":
                if CONVENTION_INTERFACES.intersection(_bases(walk, node)):
                    pages.skip("conventions")
                if conventional(walk, node):
                    _actions(walk, node, outer[:-1], pages)
        elif kind == "method_declaration":
            name_node = node.child_by_field_name("name")
            written = walk.text(name_node) if name_node is not None and name_node.type == "identifier" else ""
            method = (ident(outer + written) or "") if controller and written else ""
        elif kind == "invocation_expression":
            _convention(walk, node, pages)
            if method:
                _view(walk, node, method, pages)
        stack.extend((c, outer, controller, method) for c in reversed(node.named_children))
    return pages
