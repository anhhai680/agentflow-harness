"""The map component (`dashboard_ui/graph_map.js`, K9v): layout, bundling, merge, filters, drawing and saving.
The file runs under node in a bare context; a test that draws gets `MAP_DOM`, a page with no DOM that records what is built."""
from __future__ import annotations

import math
import re

import pytest
from conftest import ENGINE, NODE, js

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not on PATH")

UI_DIR = ENGINE / "dashboard_ui"
MAP = ["graph_map.js"]


def answer(n, edges_per=2, view="module", kind="file"):
    """A generated answer: ids n0.., four clusters, and seeds of the server rule's shape (a ring of cluster centres)."""
    bucket = next((b for b in (17, 60, 150, 300) if b >= n), 300)
    spread = 12 * math.sqrt(bucket)
    nodes, edges, seen = [], [], set()
    for i in range(n):
        for j in range(edges_per):
            dst = (i * 7 + j * 13 + 1) % n
            if dst != i and (i, dst) not in seen:
                seen.add((i, dst))
                edges.append({"src": f"n{i}", "dst": f"n{dst}", "label": "imports", "kind": "imports", "count": 1,
                              "dashed": False, "cycle": False})
    degree = [0] * n
    for e in edges:
        degree[int(e["src"][1:])] += 1
        degree[int(e["dst"][1:])] += 1
    for i in range(n):
        turn = (i % 4) * math.pi / 2
        angle = i * 2.399963
        radius = spread * math.sqrt((i + 1) / n)
        nodes.append({"id": f"n{i}", "key": f"k{i}", "kind": kind, "label": f"f{i}", "layer": i % 3, "order": i // 3,
                      "group": "", "current": i == 0, "degree": degree[i], "cluster": f"c{i % 4}",
                      "seed": [round(3 * spread * math.cos(turn) + radius * math.cos(angle)),
                               round(3 * spread * math.sin(turn) + radius * math.sin(angle))], "attrs": {}})
    return {"view": view, "direction": "out", "nodes": nodes, "edges": edges, "more": 0, "more_plus": False,
            "mermaid": "flowchart LR\n", "groups": [], "indexed": [],
            "clusters": [{"id": f"c{k}", "label": f"dir{k}", "more": 0} for k in range(4)]}


def node(i, key=None, kind="file", label=None, seed=(0, 0), degree=0, cluster=""):
    return {"id": f"n{i}", "key": f"k{i}" if key is None else key, "kind": kind, "label": label or f"f{i}", "layer": 0,
            "order": i, "group": "", "current": False, "degree": degree, "cluster": cluster, "seed": list(seed), "attrs": {}}


def edge(src, dst, kind="imports", label=None, count=1, dashed=False, cycle=False):
    return {"src": src, "dst": dst, "kind": kind, "label": label or kind, "count": count, "dashed": dashed, "cycle": cycle}


def small(nodes, edges=(), **extra):
    return {"view": "module", "nodes": nodes, "edges": list(edges), "more": 0, "more_plus": False, "clusters": [], **extra}


# ---- the layout

def test_layout_is_deterministic():
    got = js(MAP, """const a = mapLayout(args, LAYOUT_STEPS), b = mapLayout(args, LAYOUT_STEPS);
      [JSON.stringify(a) === JSON.stringify(b), Object.keys(a).length, Object.values(a).every((p) => p.every(Number.isFinite)),
       args.nodes.some((n) => a[n.id][0] !== n.seed[0] || a[n.id][1] !== n.seed[1])]""", answer(60))
    assert got == [True, 60, True, True]


@pytest.mark.parametrize("n", [17, 60, 150, 300])
def test_layout_has_no_overlap(n):
    got = js(MAP, """const p = mapLayout(args, LAYOUT_STEPS); const bad = [];
      for (const a of args.nodes) for (const b of args.nodes) if (a.id < b.id) {
        const d = Math.hypot(p[a.id][0] - p[b.id][0], p[a.id][1] - p[b.id][1]);
        if (d < radiusFor(a.degree) + radiusFor(b.degree)) bad.push([a.id, b.id]); }
      bad""", answer(n))
    assert got == []


def test_layout_of_nodes_on_one_point_separates():
    nodes = [node(i, seed=(0, 0)) for i in range(12)]
    got = js(MAP, """const p = mapLayout(args, 0); const ids = args.nodes.map((n) => n.id); let least = Infinity;
      for (const a of ids) for (const b of ids) if (a < b) least = Math.min(least, Math.hypot(p[a][0] - p[b][0], p[a][1] - p[b][1]));
      least""", small(nodes))
    assert got >= 17.9  # two radii of 8 and the 2 of margin


def test_layout_of_300_nodes_is_under_a_second():
    ms = js(MAP, "const t = Date.now(); mapLayout(args, LAYOUT_STEPS); Date.now() - t", answer(300))
    assert ms < 1000


def test_pinned_nodes_do_not_move():
    got = js(MAP, """const a = args.answer;
      const p = mapLayout(a, LAYOUT_STEPS, {n0: [900, -700], n1: [5, 5]}, ["n0"]);
      [p.n0, p.n1[0] === 5 && p.n1[1] === 5]""", {"answer": answer(30)})
    assert got == [[900, -700], False]  # a pinned node stays; an unpinned one that starts elsewhere is free to move


def test_layout_starts_from_start_before_seed():
    nodes = [node(0, seed=(0, 0)), node(1, seed=(0, 0))]
    got = js(MAP, "mapLayout(args, 0, {n0: [-300, 40], n1: [300, 40]})", small(nodes))
    assert got == {"n0": [-300, 40], "n1": [300, 40]}  # no step runs and nothing overlaps, so nothing moves


def test_layered_positions_swap_for_a_trace():
    nodes = [{**node(0), "layer": 2, "order": 3}]
    got = js(MAP, "[layeredPositions(args.a), layeredPositions(args.b)]",
             {"a": small(nodes, view="flow"), "b": small(nodes, view="trace")})
    assert got == [{"n0": [520, 210]}, {"n0": [780, 140]}]  # LAYER_X 260, LAYER_Y 70


def test_radius_steps():
    assert js(MAP, "args.map(radiusFor)", [0, 2, 3, 6, 7, 99]) == [8, 8, 12, 12, 16, 16]


# ---- bundling

def test_bundle_one_line_per_pair_with_every_label():
    edges = [edge("n1", "n0", "imports"), edge("n0", "n1", "calls", dashed=True), edge("n1", "n0", "references", label="x2", count=2),
             edge("n0", "n2")]
    got = js(MAP, "bundleEdges(args)", edges)
    assert len(got) == 2
    pair = got[0]
    assert (pair["a"], pair["b"]) == ("n0", "n1")
    assert [c["kind"] for c in pair["chips"]] == ["calls", "imports", "references"]
    assert pair["chips"][0] == {"src": "n0", "dst": "n1", "kind": "calls", "label": "calls", "count": 1, "dashed": True}
    assert (pair["count"], pair["width"], pair["dashed"]) == (4, 2.5, False)


def test_bundle_is_dashed_only_when_every_chip_is():
    edges = [edge("n0", "n1", "calls", dashed=True), edge("n1", "n0", "imports", dashed=True)]
    assert js(MAP, "bundleEdges(args).map((b) => b.dashed)", edges) == [True]


def test_bundle_orders_chips_by_label_inside_a_kind():
    edges = [edge("n0", "n1", "references", label="b"), edge("n0", "n1", "references", label="a")]
    assert js(MAP, "bundleEdges(args)[0].chips.map((c) => c.label)", edges) == ["a", "b"]


def test_bundle_width_steps():
    assert js(MAP, "args.map(bundleWidth)", [1, 2, 4, 5, 19, 20, 500]) == [1.5, 2.5, 2.5, 3.5, 3.5, 5, 5]


# ---- neighbourhood, filters, colour

def test_neighbourhood_is_the_far_ends():
    nodes = [node(i) for i in range(5)]
    edges = [edge("n0", "n1"), edge("n2", "n0"), edge("n3", "n4")]
    got = js(MAP, "[neighbourhood(args, 'n0'), neighbourhood(args, 'n4'), neighbourhood(args, 'n9')]", small(nodes, edges))
    assert got == [["n0", "n1", "n2"], ["n3", "n4"], []]


def test_legend_toggles_and_colour_by():
    nodes = [node(0, kind="file", cluster="c0"), node(1, kind="symbol", cluster="c1"), node(2, kind="file")]
    got = js(MAP, "[visibleIds(args, ['file']), visibleIds(args, []), visibleIds(args, ['file', 'symbol'])]", small(nodes))
    assert got == [["n1"], ["n0", "n1", "n2"], []]
    repo = {**node(0, kind="repo", key=""), "attrs": {"id": "web"}}
    link = {**node(1, kind="link", key=""), "attrs": {"provider": "api"}}
    plain = node(2, kind="file", cluster="c3")
    got = js(MAP, "args.map((n) => ['kind', 'repository', 'directory', 'cluster'].map((m) => colourKey(n, m)))", [repo, link, plain])
    assert got == [["no role", "web", "", ""], ["link", "api", "", ""], ["file", "", "c3", "c3"]]  # a repository is coloured by its role


def test_hubs_cycles_orphans():
    degrees = [0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 40]
    nodes = [node(i, degree=d) for i, d in enumerate(degrees)]
    edges = [edge("n1", "n2", cycle=True), edge("n2", "n1", cycle=True), edge("n3", "n4"), edge("n5", "n6", "references", cycle=False)]
    got = js(MAP, "[hubIds(args), cycleIds(args), orphanIds(args)]", small(nodes, edges))
    assert got == [["n17", "n18", "n19"], ["n1", "n2"], ["n0"]]  # the 95th percentile of these 20 degrees is 9
    flat = [node(i, degree=d) for i, d in enumerate([1, 2, 3, 4, 4])]
    assert js(MAP, "hubIds(args)", small(flat)) == []  # HUB_MIN is the floor: no node of 4 is a hub
    low = [node(i, degree=d) for i, d in enumerate([1] * 19 + [6])]
    assert js(MAP, "hubIds(args)", small(low)) == ["n19"]  # the percentile is 1, so HUB_MIN (5) decides


def test_search_hits_are_case_insensitive_substrings_in_node_order():
    nodes = [node(0, label="Alpha.py"), node(1, label="beta"), node(2, label="ALPHABET")]
    assert js(MAP, "[searchHits(args, 'alpha'), searchHits(args, 'ET'), searchHits(args, ''), searchHits(args, 'zz')]",
              small(nodes)) == [["n0", "n2"], ["n1", "n2"], [], []]


# ---- merge

def test_merge_by_key_keeps_old_positions():
    old = small([node(0, key="A", seed=(1, 1)), node(1, key="B", seed=(2, 2))], [edge("n0", "n1")])
    extra = small([node(0, key="B", seed=(5, 5)), node(1, key="C", seed=(15, -5))], [edge("n0", "n1", "calls")], more=3, more_plus=True)
    got = js(MAP, "const r = mergeAnswer(args.old, args.extra, args.pos, 'n1'); [r.answer.nodes.map((n) => [n.id, n.key]), r.answer.edges, r.start, r.pinned, r.answer.more, r.answer.more_plus]",
             {"old": old, "extra": extra, "pos": {"n0": [10, 20], "n1": [100, 200]}})
    assert got[0] == [["n0", "A"], ["n1", "B"], ["m0", "C"]]
    assert [(e["src"], e["dst"], e["kind"]) for e in got[1]] == [("n0", "n1", "imports"), ("n1", "m0", "calls")]
    assert got[2] == {"m0": [110, 190]}  # the expanded node's position + (seed C - seed B)
    assert got[3] == ["n0", "n1"]
    assert got[4:] == [3, True]


def test_merge_matches_a_keyless_node_by_kind_and_label_and_drops_duplicate_edges():
    old = small([node(0, key="", kind="repo", label="web"), node(1, key="B")], [edge("n0", "n1")])
    extra = small([node(0, key="", kind="repo", label="web"), node(1, key="B"), node(2, key="", kind="link", label="web")],
                  [edge("n0", "n1"), edge("n0", "n2", "references")])
    got = js(MAP, "const r = mergeAnswer(args.old, args.extra, {n0: [0, 0], n1: [9, 9]}, 'n0'); [r.answer.nodes.map((n) => n.id), r.answer.edges.map((e) => [e.src, e.dst, e.kind])]",
             {"old": old, "extra": extra})
    assert got == [["n0", "n1", "m0"], [["n0", "n1", "imports"], ["n0", "m0", "references"]]]


def test_merge_new_ids_skip_ids_in_use():
    old = small([node(0, key="A"), {**node(1, key="B"), "id": "m0"}])
    extra = small([node(0, key="A"), node(1, key="C")])
    got = js(MAP, "mergeAnswer(args.old, args.extra, {n0: [0, 0], m0: [5, 5]}, 'n0').answer.nodes.map((n) => n.id)", {"old": old, "extra": extra})
    assert got == ["n0", "m0", "m1"]


def test_merge_refused_past_300():
    old = answer(299)
    extra = small([node(0, key="k0"), node(1, key="new1"), node(2, key="new2")])
    got = js(MAP, "[mergeAnswer(args.old, args.extra, {}, 'n0'), mergeAnswer(args.old, args.fit, {}, 'n0') !== null, MERGE_REFUSED, MAP_NODE_LIMIT]",
             {"old": old, "extra": extra, "fit": small([node(0, key="k0"), node(1, key="new1")])})
    assert got == [None, True, "Expanding this node would draw more than 300 nodes. Open its own view instead.", 300]


# ---- labels and the cap line

def test_wrap_label_cuts_at_32_and_two_lines():
    got = js(MAP, "args.map(wrapLabel)", ["short", "alpha beta", "x" * 40, "aaaa bbbbbbbbbbbbbbbbbbbbbbbbbbbb cccccc dddd eeee",
                                         "one two three four five six seven eight"])
    assert got == [["short"], ["alpha", "beta"], ["x" * 31 + "…"],
                   ["aaaa", "b" * 26 + "…"],  # the only space is the split, whatever its distance from the middle
                   ["one two three four", "five six sev…"]]  # cut to 31 characters + …, then split at the space nearest the middle


def test_cap_line():
    got = js(MAP, "args.map(capLine)", [{"more": 7, "more_plus": False}, {"more": 7, "more_plus": True}, {"more": 0, "more_plus": True}, {}])
    assert got == ["7 more not drawn", "7+ more not drawn", None, None]


def test_cap_line_reads_cluster_more():
    got = js(MAP, "args.map(capLine)", [
        {"more": 7, "clusters": [{"label": "p0/q", "more": 3}]},
        {"more": 7, "more_plus": True, "clusters": [{"label": "p0/q", "more": 3}, {"label": "p1", "more": 0}, {"label": "", "more": 2}, {"label": "r", "more": 4}]},
        {"more": 7, "clusters": [{"label": "p0", "more": 0}]},
        {"more": 0, "clusters": [{"label": "p0", "more": 5}]}])
    assert got == ["7 more not drawn (p0/q: 3)", "7+ more not drawn (p0/q: 3, r: 4)", "7 more not drawn", None]


def test_colour_by_source_sets():
    nodes = [{**node(0, kind="symbol"), "source": "orm"}, {**node(1, kind="table"), "source": "schema"},
             {**node(2, kind="state"), "source": "state"}, node(3, kind="doc"), {**node(4, kind="symbol"), "source": "orm"}]
    got = js(MAP, "colourSets(args, 'source')", nodes)
    assert got == {"orm": ["n0", "n4"], "schema": ["n1"], "state": ["n2"], "": ["n3"]}
    assert js(MAP, "colourSets(args, 'kind')", nodes) == {"symbol": ["n0", "n4"], "table": ["n1"], "state": ["n2"], "doc": ["n3"]}
    # a source is text: a made-up one is a set of its own, and it never picks a class outside the fixed list
    weird = [{**node(0), "source": "<b>x</b>"}]
    assert js(MAP, "colourSets(args, 'source')", weird) == {"<b>x</b>": ["n0"]}
    assert js(MAP, "colourKey(args, 'source')", {"kind": "symbol", "source": 7}) == "7"


# ---- the page: drawing and saving

MAP_DOM = r"""
globalThis.Node = Object;
var made = (tag, ns) => {
  const n = {tag, ns, attrs: {}, c: [], on: {}, textContent: "", p: {}, style: {}, value: "", classes: new Set(),
    setAttribute(k, v) { n.attrs[k] = String(v); }, append(...k) { n.c.push(...k.flat()); }, appendChild(k) { n.c.push(k); return k; },
    replaceChildren(...k) { n.c = k.flat(); }, addEventListener(t, f) { n.on[t] = f; }, remove() {}, focus() { n.focused = true; },
    click() { n.clicked = (n.clicked || 0) + 1; },
    cloneNode() { const k = made(tag, ns); k.attrs = {...n.attrs}; k.c = n.c.map((x) => (x && x.cloneNode ? x.cloneNode(true) : x)); return k; }, getBoundingClientRect: () => ({left: 0, top: 0, width: 1000, height: 600}),
    classList: {toggle(c, on) { if (on === undefined) on = !n.classes.has(c); if (on) n.classes.add(c); else n.classes.delete(c); },
                add(c) { n.classes.add(c); }, remove(c) { n.classes.delete(c); }}};
  Object.defineProperty(n, "innerHTML", {set() { throw new Error("innerHTML written"); }, enumerable: false});
  return n;
};
document = {createElementNS: (ns, tag) => made(tag, ns), createElement: (tag) => made(tag, null), createTextNode: (t) => t, body: made("body")};
el = (tag, p, ...c) => { const n = made(tag, null); n.p = p || {}; n.value = n.p.value || ""; n.c = c.flat().filter((x) => x);
  if (n.p.text !== undefined) n.textContent = n.p.text; if (n.p.onclick) n.on.click = n.p.onclick; return n; };
toast = () => {}; copyText = () => {};
var walkAll = (n) => (typeof n === "object" && n ? [n, ...(n.c || []).flatMap(walkAll)] : []);
var groups = (root, cls) => walkAll(root).filter((x) => x.tag === "g" && (x.attrs["class"] || "").split(" ").includes(cls));
var ev = (o) => ({clientX: 0, clientY: 0, button: 0, altKey: false, shiftKey: false, preventDefault() {}, stopPropagation() {}, ...o});
"""


def test_download_svg_builds_a_blob_and_calls_no_api():
    got = js(MAP, MAP_DOM + """
      var blobs = [], revoked = [], created = [], link = made("a");
      XMLSerializer = class { serializeToString(n) { return "<svg>" + n.tag + "</svg>"; } };
      Blob = class { constructor(parts, opts) { blobs.push([parts, opts.type]); } };
      URL = {createObjectURL: (b) => { created.push(b); return "blob:x"; }, revokeObjectURL: (u) => revoked.push(u)};
      document.createElement = (tag) => (tag === "a" ? link : made(tag, null));
      api = () => { throw new Error("api called"); };
      downloadSvg(made("svg"), "map.svg");
      [blobs, revoked, link.clicked, link.download, link.href, created.length, svgMarkup(made("svg"))]""", None)
    assert got == [[[["<svg>svg</svg>"], "image/svg+xml"]], ["blob:x"], 1, "map.svg", "blob:x", 1, "<svg>svg</svg>"]


def test_saved_markup_carries_a_fixed_stylesheet_and_leaves_the_live_svg_alone():
    got = js(MAP, draw() + """
      var sent = [];
      XMLSerializer = class { serializeToString(n) { sent.push(n); return "x"; } };
      const before = view.svg.c.length; svgMarkup(view.svg);
      const styles = sent[0].c.filter((k) => k.tag === "style");
      [sent[0] !== view.svg, view.svg.c.length === before, view.svg.c.some((k) => k.tag === "style"), styles.length, styles[0].ns === view.svg.ns,
       styles[0].textContent, sent[0].c.length === before + 1]""", small([node(0, label="<b>x</b>"), node(1)], [edge("n0", "n1")]))
    assert got[:5] == [True, True, False, 1, True] and got[6] is True  # a copy is serialised; the drawn SVG gains nothing
    css = got[5]
    # every rule the picture needs to be seen outside the page: lines stroked, circles and hulls filled, chips light, text dark
    for rule in (".graph-edge{stroke:", "marker path{fill:", ".graph-chip rect{fill:", ".graph-dot{", ".graph-hull{", ".graph-c-none{fill:"):
        assert rule in css, rule
    assert all(f".graph-c{i}{{fill:" in css for i in range(12))
    assert "<" not in css and "b>x" not in css  # a fixed constant: nothing from the answer is in it


def draw(opts="{}", setup=""):
    return MAP_DOM + setup + f"""const into = made("div"); const view = drawMap(args, into, Object.assign({{layout: "map"}}, {opts}));"""


def test_draw_map_sets_labels_as_text():
    label = "<img src=x onerror=alert(1)>"
    nodes = [{**node(0, label=label), "current": True}, node(1, label="<b>y</b>")]
    got = js(MAP, draw() + """
      const all = walkAll(into);
      [all.filter((x) => x.tag === "title").map((x) => x.textContent),
       groups(into, "graph-node")[0] && walkAll(groups(into, "graph-node")[0]).filter((x) => x.tag === "text").map((x) => x.textContent),
       all.every((x) => Object.values(x.attrs).every((v) => !v.includes("<"))),
       all.every((x) => Object.entries(x.p).every(([k, v]) => k === "text" || typeof v === "function" || !String(v).includes("<")))]""",
             small(nodes, [edge("n0", "n1")], mermaid="flowchart LR\n"))
    titles, words, no_markup_attrs, no_markup_props = got
    assert label in titles and "<b>y</b>" in titles  # the full label is the hover title, whole and as text
    assert " ".join(words) == label  # the two lines of the label, each a text node's content
    assert no_markup_attrs and no_markup_props  # and the label is no attribute value, id or class


def test_draw_map_attribute_names_are_literals_of_a_short_list():
    got = js(MAP, draw() + "[...new Set(walkAll(into).flatMap((x) => Object.keys(x.attrs)))].sort()",
             {**small([node(0), node(1)], [edge("n0", "n1")]), "mermaid": ""})
    allowed = {"viewBox", "width", "height", "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "d", "class", "transform", "tabindex",
               "role", "text-anchor", "stroke-width", "stroke-dasharray", "marker-start", "marker-end", "id", "orient",
               "markerWidth", "markerHeight", "markerUnits", "refX", "refY"}
    assert set(got) <= allowed, set(got) - allowed


def test_draw_map_draws_a_circle_per_node_with_degree_radius_and_a_ring_on_current():
    nodes = [{**node(0, degree=1), "current": True}, node(1, degree=4), node(2, degree=9)]
    got = js(MAP, draw() + """
      const gs = groups(into, "graph-node");
      [gs.length, gs.map((g) => walkAll(g).find((x) => x.tag === "circle" && !(x.attrs["class"] || "").includes("ring")).attrs.r),
       walkAll(into).filter((x) => x.tag === "circle" && (x.attrs["class"] || "").includes("ring")).length, Object.keys(view.positions)]""",
             small(nodes, [edge("n0", "n1"), edge("n1", "n2")]))
    assert got == [3, ["8", "12", "16"], 1, ["n0", "n1", "n2"]]


def test_hidden_kinds_hide_nodes_and_the_legend_toggles_them():
    nodes = [node(0, kind="file"), node(1, kind="symbol"), node(2, kind="file")]
    got = js(MAP, draw('{hidden: ["file"]}') + """
      const before = groups(into, "graph-node").length;
      const items = groups(into, "graph-legend-item");
      items.find((g) => walkAll(g).some((x) => x.textContent === "file")).on.click(ev({}));
      [before, groups(into, "graph-node").length, items.length]""", small(nodes, [edge("n0", "n1")]))
    assert got[:2] == [1, 3] and got[2] >= 2


def test_layers_layout_uses_the_layered_positions():
    nodes = [{**node(0), "layer": 1, "order": 2}, {**node(1), "layer": 0, "order": 0}]
    got = js(MAP, draw('{layout: "layers"}') + "view.positions", small(nodes, [edge("n0", "n1")], view="flow"))
    assert got == {"n0": [260, 140], "n1": [0, 0]}


def test_cap_line_is_drawn_and_edges_have_arrowheads_and_chips():
    got = js(MAP, draw() + """
      const texts = walkAll(into).filter((x) => x.textContent).map((x) => x.textContent).concat(walkAll(into).map((x) => x.p.text).filter((t) => t));
      [texts.includes("7+ more not drawn"), texts.includes("imports"), walkAll(into).some((x) => x.tag === "marker")]""",
             small([node(0), node(1)], [edge("n0", "n1")], more=7, more_plus=True))
    assert got == [True, True, True]


def test_pick_expand_and_keyboard():
    nodes = [node(0), node(1, key="")]
    got = js(MAP, draw("{onPick: (n) => calls.push(['pick', n.id]), onExpand: (n) => calls.push(['expand', n.id])}", "var calls = [];") + """
      const [a, b] = groups(into, "graph-node");
      a.on.click(ev({})); a.on.click(ev({altKey: true})); b.on.click(ev({altKey: true})); a.on.keydown(ev({key: "Enter"})); a.on.keydown(ev({key: "x"}));
      [calls, a.attrs.tabindex, b.attrs.tabindex]""", small(nodes, [edge("n0", "n1")]))
    # Alt-click expands only a node with a key; Enter picks; both nodes are reachable by Tab
    assert got == [[["pick", "n0"], ["expand", "n0"], ["pick", "n1"], ["pick", "n0"]], "0", "0"]


def test_dragging_pins_a_node_and_double_click_unpins_it():
    nodes = [node(0, seed=(0, 0)), node(1, seed=(300, 0))]
    got = js(MAP, draw("{onPick: (n) => calls.push(n.id)}", "var calls = [];") + """
      const [a] = groups(into, "graph-node"); const before = view.positions.n0.slice();
      a.on.mousedown(ev({clientX: 100, clientY: 100})); view.svg.on.mousemove(ev({clientX: 160, clientY: 130}));
      const mid = view.positions.n0.slice(); view.svg.on.mouseup(ev({}));  // the rest settle around the pinned node
      a.on.click(ev({}));  // the click that ends a drag is no pick
      const pinned = view.pinned; a.on.dblclick(ev({}));
      [mid.join() !== before.join(), view.positions.n0.join() === mid.join(), pinned, view.pinned, calls]""", small(nodes, [edge("n0", "n1")]))
    assert got == [True, True, ["n0"], [], []]


def test_search_lights_the_drawn_matches_and_enter_asks_for_the_rest():
    nodes = [node(0, label="alpha"), node(1, label="beta")]
    got = js(MAP, draw("{onSearch: (t) => calls.push(t)}", "var calls = [];") + """
      const box = walkAll(into).find((x) => x.tag === "input" && x.p.type === "search");
      const [a, b] = groups(into, "graph-node");
      box.value = "ALP"; box.on.input(ev({}));
      const lit = [a.classes.has("hit"), b.classes.has("hit")];
      box.on.keydown(ev({key: "Enter"}));
      box.value = "zzz"; box.on.input(ev({})); box.on.keydown(ev({key: "Enter"}));
      [lit, calls]""", small(nodes, [edge("n0", "n1")]))
    assert got == [[True, False], ["zzz"]]  # Enter on a drawn match only lights it; with none drawn, the page is asked


def test_hover_lights_the_neighbourhood_and_dims_the_rest():
    nodes = [node(0), node(1), node(2)]
    got = js(MAP, draw() + """
      const [a, b, c] = groups(into, "graph-node"); a.on.mouseenter(ev({}));
      const during = [a, b, c].map((g) => g.classes.has("dim")); a.on.mouseleave(ev({}));
      [during, [a, b, c].map((g) => g.classes.has("dim"))]""", small(nodes, [edge("n0", "n1")]))
    assert got == [[False, False, True], [False, False, False]]


def test_switches_light_hubs_cycles_and_orphans():
    nodes = [node(0, degree=9), node(1), node(2), node(3)] + [node(i, degree=1) for i in range(4, 8)]
    edges = [edge("n1", "n2", cycle=True), edge("n2", "n1", cycle=True)]
    got = js(MAP, draw() + """
      const gs = groups(into, "graph-node");
      const flip = (label, on) => walkAll(into).find((x) => x.tag === "input" && x.p.type === "checkbox" && x.p["aria-label"] === label).on.change(ev({target: {checked: on}}));
      flip("Hubs", true); const hubs = gs.map((g) => g.classes.has("flag"));
      flip("Hubs", false); flip("Cycles", true); const cycles = gs.map((g) => g.classes.has("flag"));
      [hubs.indexOf(true), hubs.filter(Boolean).length, cycles.map((f, i) => f && i).filter((i) => i !== false)]""", small(nodes, edges))
    assert got[0] == 0 and got[1] == 1 and got[2] == [1, 2]


def test_fit_never_zooms_a_small_map_past_its_cap():
    got = js(MAP, draw() + "[view.fit(), walkAll(into).find((x) => (x.attrs['class'] || '') === 'graph-viewport').attrs.transform]",
             small([node(0, seed=(0, 0)), node(1, seed=(20, 0))], [edge("n0", "n1")]))
    assert got[1].endswith("scale(1.25)")


def test_labels_drop_the_kind_and_the_title_keeps_it():
    got = js(MAP, draw() + """const g = groups(into, "graph-node")[0];
      [walkAll(g).filter((x) => x.tag === "text").map((x) => x.textContent), walkAll(g).find((x) => x.tag === "title").textContent]""",
             small([node(0, kind="repo", label="repo Tiva.Core"), node(1)], [edge("n0", "n1")]))
    assert got == [["Tiva.", "Core"], "repo Tiva.Core"]  # a label with no space wraps after its dot


def test_chips_go_quiet_on_a_busy_map_except_at_the_hovered_or_chosen_node():
    nodes = [node(i) for i in range(15)]
    busy = [edge("n0", f"n{i}") for i in range(1, 14)]
    got = js(MAP, draw() + """const chips = groups(into, "graph-chip"); const quiet = chips.every((c) => c.classes.has("quiet"));
      const a = groups(into, "graph-node")[1]; a.on.mouseenter(ev({}));
      const near = chips.filter((c) => c.classes.has("near")).length; a.on.mouseleave(ev({}));
      view.select("n2"); const chosen = chips.filter((c) => c.classes.has("near")).length;
      view.select(null); [quiet, near, chosen, chips.filter((c) => c.classes.has("near")).length,
       groups(into, "graph-node").filter((g) => g.classes.has("sel")).length]""", small(nodes, busy))
    assert got == [True, 1, 1, 0, 0]
    calm = js(MAP, draw() + 'groups(into, "graph-chip").some((c) => c.classes.has("quiet"))', small([node(0), node(1)], [edge("n0", "n1")]))
    assert calm is False


def test_arrow_marker_has_a_fixed_size_whatever_the_bundle_width():
    got = js(MAP, draw() + """const m = walkAll(into).filter((x) => x.tag === "marker" && x.attrs.id === "graph-arrow");
      [m.length, m[0].attrs.markerUnits, m[0].attrs.markerWidth, m[0].attrs.markerHeight]""",
             small([node(0), node(1)], [edge("n0", "n1", count=40)]))
    assert got == [1, "userSpaceOnUse", "9", "9"]


def test_draw_map_chips_on_a_star_clear_every_node_and_each_other():
    nodes = [node(i) for i in range(11)]
    spokes = [edge("n0", f"n{i}", label=f"kind{i}") for i in range(1, 11)]
    got = js(MAP, draw() + """
      const boxes = groups(into, "graph-chip").map((g) => {
        const t = /translate\\(([-\\d.e]+) ([-\\d.e]+)\\)/.exec(g.attrs.transform);
        const r = walkAll(g).find((x) => x.tag === "rect");
        return { crowded: g.classes.has("crowded"), x: +t[1] + +r.attrs.x, y: +t[2] + +r.attrs.y, w: +r.attrs.width, h: +r.attrs.height * 1 };
      });
      const hit = (a, b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
      const seen = boxes.filter((b) => !b.crowded);
      const nodeBoxes = args.nodes.map((n) => { const b = labelBox(n), p = view.positions[n.id]; return { x: p[0] + b.x, y: p[1] + b.y, w: b.w, h: b.h }; });
      let chipChip = 0, chipNode = 0;
      seen.forEach((a, i) => { seen.slice(i + 1).forEach((b) => { if (hit(a, b)) chipChip++; }); nodeBoxes.forEach((b) => { if (hit(a, b)) chipNode++; }); });
      [boxes.length, chipChip, chipNode]""", small(nodes, spokes))
    assert got == [10, 0, 0]


def test_colour_classes_come_from_a_fixed_list():
    nodes = [node(0, kind="file", cluster="c0"), node(1, kind="made-up-kind<script>", cluster="c1"), node(2, kind="symbol")]
    got = js(MAP, draw('{colour: "cluster"}') + """
      groups(into, "graph-node").map((g) => walkAll(g).find((x) => x.tag === "circle").attrs["class"])""", small(nodes))
    assert all(re.fullmatch(r"graph-c(\d|1[01])|graph-c-none", c.split()[-1]) for c in got), got


def test_map_source_scan():
    text = (UI_DIR / "graph_map.js").read_text()
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function",
                "Math.random", "Date", "performance", "api("):
        assert bad not in text, bad
    assert not re.search(r"setAttribute\(\s*[^\"'\s]", text)
    assert not re.search(r"https?://", text)  # no URL: the SVG namespace name is built in two parts, as graph.js does
