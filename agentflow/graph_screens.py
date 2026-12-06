"""TypeScript and JavaScript screens (Next.js pages, React Router, Angular and Vue route tables), from tree-sitter nodes.

`read` is called by `graph_syntax._Walk.facts` in the worker, after the definitions and the default export are known. A
screen is a `Route("screen", "", <template>, <handler>, line, "", "", <handler>)`: a page the user opens, never an HTTP
route. Nothing is evaluated, imported or resolved: a path is read only from a string literal (or a template literal with
no substitution), and a path built any other way is counted as `routes_skipped`. Every array, object and child list a
route table holds is read through `graph_http_script.SCAN`, the walk keeps an explicit stack, and tables nest at most
`SCREEN_DEPTH` levels, so a hostile file costs a count and not time or a crash. It uses the standard library,
`graph_model`, `graph_http` and `graph_http_script` only.

Next.js (`page_template`): the segments after the first `app` or `pages` directory are the path (`[x]`, `[...x]` and
`[[...x]]` are `:`; `(group)`, `@slot` and `index` are dropped; the app router's file must be `page`). A `pages` file
is a screen only when it imports `next` or exports `getServerSideProps`, `getStaticProps` or `getStaticPaths`. Its
handler is the file's default export.

The other three are read only in a file that imports their module (`SCREEN_MODULES`): React Router's `<Route path
element>` elements and `createBrowserRouter`, `createHashRouter` and `createMemoryRouter` tables; Angular's array typed
`Routes` or given to `RouterModule.forRoot`, `forChild` or `provideRouter`; Vue's `createRouter({ routes })` or an array
bound to a `const routes`. A child path joins its parent's (`graph_http.join`), and the template is
`graph_http.code_template` of the whole path. A route with no handler key (a redirect, a group) gives none; a lazy
handler (`() => import(...)`) gives a screen with no handler name.
"""

from __future__ import annotations

from collections.abc import Sequence

from agentflow.graph_http import Found, code_template, imports_any, join
from agentflow.graph_http_script import SCAN, _items, _literal, _option
from agentflow.graph_model import Import, Route, ident

SCREEN_MODULES = {"react-router": "react", "react-router-dom": "react", "@angular/router": "angular", "vue-router": "vue"}
NEXT_DATA_EXPORTS = ("getServerSideProps", "getStaticProps", "getStaticPaths")
SCREEN_DEPTH = 8  # levels of nested routes read; a deeper one is one skip
SCREENS_PER_FILE = 500  # screens kept for one file; each more is counted in `screens_cut`
_PAGE_EXTENSIONS = (".js", ".jsx", ".ts", ".tsx")
_TEST_STEMS = (".test", ".spec", ".d", ".stories")
_NOT_PAGES = frozenset(("_app", "_document", "_error", "middleware"))
_ROUTER_CALLS = frozenset(("createBrowserRouter", "createHashRouter", "createMemoryRouter"))
_ANGULAR_CALLS = frozenset(("forRoot", "forChild"))
_COMPONENT_KEYS = ("element", "Component", "lazy", "component", "loadComponent")
_JSX = frozenset(("jsx_element", "jsx_self_closing_element"))


# --- Next.js ---


def _page_raw(path: str) -> tuple[str, str] | None:
    """`("app" | "pages", written template)` of a Next.js page file's path, before the key rules; else None."""
    *dirs, name = path.split("/")
    for i, seg in enumerate(dirs):
        if seg in ("app", "pages"):
            router, rest = seg, dirs[i + 1:]
            break
    else:
        return None
    stem, dot, ext = name.rpartition(".")
    if not dot or f".{ext}" not in _PAGE_EXTENSIONS or stem.endswith(_TEST_STEMS):
        return None
    if router == "app":
        if stem != "page":
            return None
        segments = rest
    else:
        if stem in _NOT_PAGES or (rest and rest[0] == "api"):
            return None
        segments = rest if stem == "index" else [*rest, stem]
    if any(seg.startswith("_") for seg in (*rest, stem)):
        return None
    out = []
    for seg in segments:
        if (seg.startswith("(") and seg.endswith(")")) or seg.startswith("@") or not seg:
            continue
        out.append("{p}" if seg.startswith("[") and seg.endswith("]") else seg)
    return router, "/" + "/".join(out)


def page_template(path: str) -> tuple[str, str] | None:
    """`("app" | "pages", template)` for a Next.js page file's path, else None (not a page, or a name that is no key)."""
    raw = _page_raw(path)
    if raw is None:
        return None
    template = code_template(raw[1])
    return None if template is None else (raw[0], template)


def _exports_data(walk) -> bool:
    return any(d.name in NEXT_DATA_EXPORTS and (d.exported or d.name in walk.named) for d in walk.defs)


# --- the reader ---


def read(walk, root, path: str, imports: Sequence[Import]) -> Found:
    """The screens of one TypeScript or JavaScript file, and the counts of what was dropped (`routes_skipped` and
    `screens_cut`, which `graph_syntax` turns into a note). `walk` is the file's `_Walk`; `root` is the tree's root
    node. Never raises on a tree."""
    found = Found()
    raw = _page_raw(path)
    if raw is not None and (raw[0] == "app" or imports_any(imports, ("next",)) or _exports_data(walk)):
        template = code_template(raw[1])
        if template is None:
            found.skip("routes")
        else:
            _emit(found, template, walk.default_name, 1)
    frameworks = {SCREEN_MODULES[i.module] for i in imports if i.module in SCREEN_MODULES}
    if frameworks:
        _Scan(walk, imports, frameworks, found).run(root)
    return found


def _emit(found: Found, template: str, handler: str, line: int) -> None:
    if len(found.routes) >= SCREENS_PER_FILE:
        found.skipped["screens_cut"] = found.skipped.get("screens_cut", 0) + 1
        return
    handler = handler if ident(handler) is not None else ""
    found.routes.append(Route("screen", "", template, handler, line, "", "", handler))


def _unwrap(node):
    """The expression inside a JSX `{ }`, else `node` itself."""
    if node is not None and node.type == "jsx_expression":
        return node.named_children[0] if node.named_child_count else None
    return node


class _Scan:
    def __init__(self, walk, imports: Sequence[Import], frameworks: set[str], found: Found) -> None:
        self.walk, self.found, self.frameworks = walk, found, frameworks

        def local(framework: str, names) -> set[str]:
            return {i.alias for i in imports if i.alias and SCREEN_MODULES.get(i.module) == framework and i.name in names}

        self.route = local("react", ("Route",))
        self.react_calls = local("react", _ROUTER_CALLS)
        self.angular_modules = local("angular", ("RouterModule",))
        self.angular_calls = local("angular", ("provideRouter",))
        self.vue_calls = local("vue", ("createRouter",))

    def run(self, root) -> None:
        stack: list[tuple[object, str, int]] = [(root, "", 0)]
        while stack:
            node, prefix, depth = stack.pop()
            kind = node.type
            if kind in _JSX:
                opening = node.child_by_field_name("open_tag") if kind == "jsx_element" else node
                if opening is not None and self.is_route(opening):
                    kids = self.jsx_route(node, opening, prefix, depth)
                    stack.extend((c, *state) for c, state in reversed(kids))
                    continue
            elif kind == "call_expression":
                self.call(node)
            elif kind == "variable_declarator":
                self.declarator(node)
            stack.extend((c, prefix, depth) for c in reversed(node.named_children))

    # --- JSX ---

    def is_route(self, opening) -> bool:
        name = opening.child_by_field_name("name")
        return "react" in self.frameworks and name is not None and name.type == "identifier" and self.walk.text(name) in self.route

    def attributes(self, opening) -> dict[str, object]:
        """The first `SCAN` attributes of a JSX tag: name -> its value node, or None for one with no value."""
        out: dict[str, object] = {}
        for i in range(min(opening.child_count, SCAN)):
            attr = opening.child(i)
            if attr is None or attr.type != "jsx_attribute" or not attr.named_child_count:
                continue
            first = attr.named_child(0)
            out.setdefault(self.walk.text(first), attr.named_child(1) if attr.named_child_count > 1 else None)
        return out

    def jsx_route(self, node, opening, prefix: str, depth: int) -> list[tuple[object, tuple[str, int]]]:
        """Handle one `<Route>`; the children (and their prefix and depth) to walk next."""
        found = self.found
        if depth >= SCREEN_DEPTH:
            found.skip("routes")
            return []
        attrs = self.attributes(opening)
        own = self.place(prefix, attrs.get("path"), "path" in attrs, "index" in attrs)
        if own is None:
            return []
        raw, here = own
        if here:
            handler = self.component(attrs)
            if handler is not None:
                self.screen(raw, handler, node)
        if node.type != "jsx_element":
            return []
        kids = [c for c in node.named_children if c.id != opening.id and c.type != "jsx_closing_element"]
        return [(c, (raw, depth + 1)) for c in kids]

    # --- tables ---

    def call(self, node) -> None:
        func = node.child_by_field_name("function")
        args = node.child_by_field_name("arguments")
        if func is None or args is None:
            return
        walk = self.walk
        first, _ = _items(args, 1)
        if not first:
            return
        arg = first[0]
        if func.type == "identifier":
            name = walk.text(func)
            if name in self.react_calls or name in self.angular_calls:
                self.table(arg)
            elif name in self.vue_calls:
                self.table(_option(walk, arg, "routes"))
        elif func.type == "member_expression" and self.angular_modules:
            obj, prop = func.child_by_field_name("object"), func.child_by_field_name("property")
            if (obj is not None and prop is not None and walk.text(obj) in self.angular_modules
                    and walk.text(prop) in _ANGULAR_CALLS):
                self.table(arg)

    def declarator(self, node) -> None:
        walk = self.walk
        name, value = node.child_by_field_name("name"), node.child_by_field_name("value")
        if name is None or value is None or value.type != "array":
            return
        annotation = node.child_by_field_name("type")
        if "angular" in self.frameworks and annotation is not None and any(
                c.type == "type_identifier" and walk.text(c) == "Routes" for c in annotation.named_children):
            self.table(value)
        elif "vue" in self.frameworks and name.type == "identifier" and walk.text(name) == "routes":
            self.table(value)

    def table(self, array) -> None:
        """Read the route objects of `array` and, level by level, their `children`."""
        if array is None or array.type != "array":
            return
        found = self.found
        stack: list[tuple[object, str, int]] = [(array, "", 0)]
        while stack:
            arr, prefix, depth = stack.pop()
            items, more = _items(arr, SCAN)
            if more:
                found.skip("routes")
            nested = []
            for obj in items:
                if obj.type != "object":
                    continue
                if depth >= SCREEN_DEPTH:
                    found.skip("routes")
                    break
                walk = self.walk
                path = _option(walk, obj, "path")
                own = self.place(prefix, path, path is not None, _option(walk, obj, "index") is not None)
                if own is None:
                    continue
                raw, here = own
                if here and _option(walk, obj, "redirectTo") is None:
                    keys = {k: _option(walk, obj, k) for k in _COMPONENT_KEYS}
                    handler = self.component({k: v for k, v in keys.items() if v is not None})
                    if handler is not None:
                        self.screen(raw, handler, obj)
                children = _option(walk, obj, "children")
                if children is not None and children.type == "array":
                    nested.append((children, raw, depth + 1))
            stack.extend(reversed(nested))

    # --- shared ---

    def place(self, prefix: str, path, has_path: bool, index: bool) -> tuple[str, bool] | None:
        """`(joined path, whether this route is a screen)` for a route under `prefix`; None when its path is not read.

        A route with no `path` and no `index` is a layout: no screen, and its children keep the prefix."""
        if not has_path:
            return prefix, index
        literal = _literal(self.walk, _unwrap(path)) if path is not None else None
        if literal is None:
            self.found.skip("routes")
            return None
        return join(prefix, literal), True

    def component(self, attrs: dict[str, object]) -> str | None:
        """The handler name of a route's component entry: "" for a lazy form, None when it has no component entry."""
        for key in _COMPONENT_KEYS:
            if key in attrs:
                return self.handler_name(_unwrap(attrs[key]))
        return None

    def handler_name(self, node) -> str:
        if node is None:
            return ""
        walk = self.walk
        if node.type == "identifier":
            return walk.text(node)
        if node.type in _JSX:
            opening = node.child_by_field_name("open_tag") if node.type == "jsx_element" else node
            tag = None if opening is None else opening.child_by_field_name("name")
            name = "" if tag is None else walk.text(tag)
            return "" if "." not in name and name[:1].islower() else name
        return ""

    def screen(self, raw: str, handler: str, node) -> None:
        template = code_template(raw)
        if template is None:
            self.found.skip("routes")
            return
        _emit(self.found, template, handler, self.walk.line(node.start_point[0]))
