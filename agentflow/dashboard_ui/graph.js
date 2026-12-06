// The Graph tab and the run page's Trace tab: the pickers, the URL, and a drawing of what the knowledge graph holds.
// Everything the server sends is text: a label, a key and a commit are set with textContent (through `el`'s `text`
// prop or an SVG element's textContent), never parsed as markup, and no id, class or attribute name is built from them.
// The drawing is graph_map.js's `drawMap` (up to MAP_NODE_LIMIT nodes); this file chooses what to ask for and when.

const GRAPH_VIEWS = ["repos", "module", "flow-out", "flow-in", "card", "trace"];
const GRAPH_LISTS = { module: "dirs", "flow-out": "entries", "flow-in": "targets" };  // the /api/graph/choices list each view picks from
const GRAPH_VIEW_LABEL = { repos: "Workspace", module: "Module", "flow-out": "Flow out", "flow-in": "Flow in", card: "Card", trace: "Trace" };
const GRAPH_PICKER_LABEL = { module: "Directory", "flow-out": "Entry point", "flow-in": "Target" };
const GRAPH_COLOURS = ["kind", "repository", "directory", "cluster"];
const GRAPH_LAYOUTS = ["map", "layers"];
const TRACE_TAB = "trace";

// `layout` is "auto" (the view's own: the map for repos and module, layers for a flow and a trace), "map" or "layers".
// `repos` is the Workspace's Repositories selection, `repo` the repository the other views share, `search` the text of
// a "Search the whole index" row (never kept in the URL: it is not a value a list holds).
const graphUi = {
  view: "module", repo: null, repos: [], target: "", cluster: "", layout: "auto", colour: "kind", lists: {}, served: [], answer: null,
  request: 0, search: "", neighbours: false, repoText: "", repoFacets: { language: "", cluster: "", pack: "" }, entryFacets: { family: "", untested: false },
  workspace: false, freshness: null, live: [],
};

// ---- pure rules (no DOM)

const graphTabShown = (info) => !!(info && info.graph && info.graph.enabled);

const graphViewNames = (workspace) => (workspace ? GRAPH_VIEWS.slice() : GRAPH_VIEWS.filter((v) => v !== "repos"));

// The id the server's lists know a repository by (`graph_workspace.member_id`): the id `/api/repos` gives when it has only
// the characters a link id may hold, else `repo-` and its last eight hex digits.
function graphMemberId(id) {
  const text = String(id || "");
  if (/^[A-Za-z0-9_.@+-]{1,100}$/.test(text)) return text;
  const tail = text.slice(text.lastIndexOf("-") + 1);
  return /^[0-9a-f]{8}$/.test(tail) ? "repo-" + tail : "";
}

// One /api/graph/choices path: `repos` takes no `repo`, every other list takes exactly one.
function graphChoicesPath(name, repo) {
  const q = new URLSearchParams({ list: name });
  if (name !== "repos") q.set("repo", graphMemberId(repo));
  return "/api/graph/choices?" + q.toString();
}

// The query string of one /api/graph request, each parameter once; null when there is nothing to ask (no target for a view
// that takes one, or the card, which is its own route). Only `links` is sent as a cluster: `dir` is the server's default.
function graphApiQuery(choice) {
  const c = choice || {};
  const params = new URLSearchParams();
  if (c.view === "repos") {
    params.set("view", "repos");
    if (c.cluster === "links") params.set("cluster", "links");
    return params.toString();
  }
  const target = String(c.target || "").trim();
  if (!target) return null;
  if (c.view === "module") {
    params.set("view", "module");
    params.set("target", target);
    if (c.cluster === "links") params.set("cluster", "links");
  } else if (c.view === "flow-out" || c.view === "flow-in") {
    params.set("view", "flow");
    params.set("target", target);
    if (c.view === "flow-in") params.set("direction", "in");
  } else if (c.view === "trace") {
    params.set("view", "trace");
    params.set("target", target);
  } else {
    return null;
  }
  return params.toString();
}

const graphRowIds = (lists, name) => new Set((((lists || {})[name] || {}).groups || []).flatMap((g) => (g.rows || []).map((r) => r.id)));

// A choice (from the URL or the page) that holds only what the lists and the served repositories hold. A repositories
// value missing from the repos list is dropped, the shared repository unless it is served, a target unless the view's
// list holds it (a trace target never: no list holds one), and a cluster other than `links` becomes "".
function graphKeep(choice, lists, served) {
  const known = graphRowIds(lists, "repos");
  const list = GRAPH_LISTS[choice.view];
  const rows = list ? graphRowIds(lists, list) : new Set();
  return {
    ...choice,
    repos: (choice.repos || []).filter((id) => known.has(id)),
    repo: (served || []).some((s) => s.id === choice.repo) ? choice.repo : "",
    target: list && rows.has(choice.target) ? choice.target : "",
    cluster: choice.cluster === "links" ? "links" : "",
  };
}

const graphFamily = (row) => String(row.key || "").split(":")[0];

// The rows of `groups` that pass the filter box and the facets (`{language, cluster, pack, family, untested}`); a group
// left with no row is dropped. `family` is the key's prefix before its first `:`. `untested` drops the routes that a
// test reaches; a row that is no route is no entry point to test and stays. `pack` is "pack", "git" or "".
function filterRows(groups, text, facets) {
  const f = facets || {};
  const needle = String(text || "").trim().toLowerCase();
  const keep = (r) => {
    if (needle && !String(r.label || "").toLowerCase().includes(needle)) return false;
    if (f.language && r.language !== f.language) return false;
    if (f.cluster && r.cluster !== f.cluster) return false;
    if (f.pack === "pack" && !r.has_pack) return false;
    if (f.pack === "git" && r.has_pack) return false;
    if (f.family && graphFamily(r) !== f.family) return false;
    if (f.untested && r.kind === "route" && (r.counts || {}).tests !== 0) return false;
    return true;
  };
  return (groups || []).map((g) => ({ ...g, rows: (g.rows || []).filter(keep) })).filter((g) => g.rows.length);
}

// The values a picker's facet selects offer: the languages of a repos list, the key families of an entries list.
function pickerFacets(name, groups) {
  const rows = (groups || []).flatMap((g) => g.rows || []);
  const distinct = (values) => [...new Set(values.filter((v) => v))].sort();
  return {
    languages: name === "repos" ? distinct(rows.map((r) => r.language)) : [],
    families: name === "entries" ? distinct(rows.map(graphFamily)) : [],
  };
}

// The repositories the page may ask: the live rows of /api/repos whose own /api/repos/<id>/info says the graph is on.
// `infos` maps an id to that info (null for one that could not be read).
function graphServed(reposBody, infos) {
  const rows = reposBody && Array.isArray(reposBody.repos) ? reposBody.repos : [];
  return rows
    .filter((r) => r && r.state === "live" && infos && infos[r.id] && graphTabShown(infos[r.id]))
    .map((r) => ({ id: r.id, name: r.name || r.id }));
}

// The repository the page asks: the current one when it is served, else the first served, else none (the unscoped routes).
const graphRepoOf = (repo, served) => ((served || []).some((s) => s.id === repo) ? repo : served && served.length ? served[0].id : null);

// The Workspace's Repositories selection applied to a drawn `repos` answer, in the browser: the nodes whose repository is
// chosen (all of them when none is), the edges between kept nodes, and with `near` the nodes one edge away too, which
// come back as `faint`. A repository node holds its id in `attrs.id`.
function workspaceSlice(answer, chosen, near) {
  const want = new Set(chosen || []);
  if (!want.size) return { answer: answer, faint: [] };
  const nodes = answer.nodes || [];
  const edges = answer.edges || [];
  const keep = new Set(nodes.filter((nd) => nd.attrs && want.has(nd.attrs.id)).map((nd) => nd.id));
  const faint = new Set();
  if (near) {
    for (const e of edges) {
      if (keep.has(e.src) && !keep.has(e.dst)) faint.add(e.dst);
      if (keep.has(e.dst) && !keep.has(e.src)) faint.add(e.src);
    }
  }
  const shown = new Set([...keep, ...faint]);
  return {
    answer: { ...answer, nodes: nodes.filter((nd) => shown.has(nd.id)), edges: edges.filter((e) => shown.has(e.src) && shown.has(e.dst)) },
    faint: nodes.filter((nd) => faint.has(nd.id)).map((nd) => nd.id),
  };
}

// A click on a drawn node asks again with that node as the target; a node that names nothing asks nothing.
function graphClick(node) {
  if (!node || !node.key || node.repo) return null;
  if (node.kind === "file" || node.kind === "doc" || node.kind === "package") return { view: "module", target: node.key };
  if (node.kind === "symbol" || node.kind === "route") return { view: "flow", target: node.key };
  if (node.kind === "item") return { view: "trace", target: node.key };
  return null;
}

const graphLayoutFor = (answer) => (GRAPH_LAYOUTS.includes(graphUi.layout) ? graphUi.layout : answer.view === "flow" || answer.view === "trace" ? "layers" : "map");

// What a picker row says beside its label: counts where it has any, and "no test" on a route no test reaches.
function rowHint(row) {
  const c = row.counts || {};
  const parts = [];
  if (c.files > 1) parts.push(c.files + " files");
  if (c.routes) parts.push(c.routes + (c.routes === 1 ? " route" : " routes"));
  if (row.kind === "route" && c.tests === 0) parts.push("no test");
  return parts.join(" · ");
}

// How deep a directory-tree row sits: a directory by its path, a file by the path in its store id.
function rowDepth(row) {
  if (row.kind === "dir") return Math.max(0, String(row.id).split("/").length - 2);
  if (row.kind === "file" && String(row.id).includes(":file:")) return Math.max(0, String(row.id).split(":file:")[1].split("#")[0].split("/").length - 1);
  return 0;
}

// The picker's highlighted row after a key: ArrowDown moves down and stops at the last, ArrowUp up and stops at the first.
const pickerStep = (at, key, count) => (key === "ArrowDown" ? Math.min(count - 1, at + 1) : Math.max(0, at - 1));

// The lines of the Card view: what the repository serves, stores, depends on and tests, from `GET /api/graph/card`.
function cardLines(card) {
  const lines = [String(card.repo || "") + " @ " + String(card.commit || "") + (card.indexed_on ? " (indexed " + card.indexed_on + ")" : "")];
  const counts = Object.entries(card.counts || {}).sort((a, b) => (a[0] < b[0] ? -1 : 1)).map(([k, v]) => k + ": " + v);
  if (counts.length) lines.push(counts.join(" · "));
  const owners = card.entry_points || [];
  lines.push("", "Entry points" + (owners.length ? "" : ": none"));
  for (const o of owners) {
    lines.push("  " + o.kind + " " + o.owner + " (" + o.path + ")");
    for (const r of o.rows || []) lines.push("    " + r.key + "  " + r.path + ":" + r.line + (r.tests ? "  " + r.tests + (r.tests === 1 ? " test" : " tests") : "  no test"));
    if (o.more) lines.push("    and " + o.more + " more");
  }
  if (card.owners_more) lines.push("  and " + card.owners_more + " more owners");
  if ((card.entities || []).length) {
    lines.push("", "Entities");
    for (const e of card.entities) lines.push("  " + e.label + "  " + e.path + ":" + e.line);
    if (card.entities_more) lines.push("  and " + card.entities_more + " more");
  }
  if ((card.packages || []).length) {
    lines.push("", "Packages", "  " + card.packages.join(", ") + (card.packages_more ? " and " + card.packages_more + " more" : ""));
  }
  lines.push("", "Tests: " + (card.tests || 0));
  return lines;
}

// ---- drawing

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast("Copied");
  } catch (err) {
    toast("Could not copy: " + err.message);
  }
}

const mermaidBlock = (text) => [el("pre", { class: "graph-mermaid", text: text }),
  el("button", { type: "button", text: "Copy", onclick: () => copyText(text) })];

function indexedLine(answer) {
  const rows = (answer.indexed || []).map((r) => r.repo + " @ " + r.commit + " on " + r.indexed_on);
  return el("p", { class: "muted graph-indexed", text: rows.length ? "Indexed: " + rows.join("; ") : "No index of this repository yet." });
}

// The last refresh pass, from /api/info's graph.freshness: how many indexes are current, each one that is not, whether a
// pass is running and how many names the extractors dropped. Every value is set as text; null when there is no status.
function freshnessLine(f) {
  if (!f) return null;
  const parts = ["Indexes: " + f.current + " of " + f.total + " current"];
  for (const r of f.repos || []) parts.push(r.label + " " + (r.behind ? r.behind + (r.behind === 1 ? " commit" : " commits") + " behind" : r.state));
  if (f.running) parts.push("a refresh pass is running");
  if (f.dropped) parts.push(f.dropped + (f.dropped === 1 ? " name" : " names") + " dropped");
  return el("p", { class: "muted graph-fresh", text: parts.join(" · ") });
}

const kidsOf = (n) => Array.from(n.children || n.c || []);
const classOf = (n) => (n.getAttribute ? n.getAttribute("class") : n.attrs && n.attrs["class"]) || "";

// Marks the drawn circles of the `faint` nodes (the Workspace's direct neighbours), which `drawMap` draws in the answer's
// node order. A redraw by the legend rebuilds the circles and drops the mark.
function fadeNodes(svg, nodes, faint) {
  if (!faint.length) return;
  const viewport = kidsOf(svg).find((k) => classOf(k) === "graph-viewport");
  const layer = viewport && kidsOf(viewport).find((k) => classOf(k) === "graph-nodes");
  if (!layer) return;
  const drawn = kidsOf(layer);
  nodes.forEach((nd, i) => { if (faint.includes(nd.id) && drawn[i]) drawn[i].classList.add("faint"); });
}

// ---- the details panel and Expand

const NOT_SERVED = { not_set_up: "not set up here", graph_off: "graph.enabled is off" };
const REPO_ATTRS = ["id", "files", "routes", "language", "has_pack", "commit", "indexed_on", "links_package", "links_module", "links_proto", "links_http", "links_grpc", "links_message"];
const LINK_ATTRS = ["provider", "provider_path", "package_path", "key", "grain", "consumer_path", "line", "confidence", "rows"];
const PANEL_ATTRS = { repo: REPO_ATTRS, link: LINK_ATTRS };

const panelText = (v) => (v === null || v === undefined ? "" : String(v));

// The rows of one `GET /api/graph/node` answer, each `[label, value]` with both as strings.
function panelRows(body) {
  const b = body || {};
  const rows = [["Kind", panelText(b.kind)]];
  if (b.path) rows.push(["Location", panelText(b.path) + (b.line > 0 ? ":" + b.line : "")]);
  if (b.signature) rows.push(["Signature", panelText(b.signature)]);
  rows.push(["Repository", b.repo ? panelText(b.repo) : "this repository"]);
  const at = b.indexed || {};
  if (at.commit) rows.push(["Indexed", panelText(at.commit) + (at.indexed_on ? " on " + panelText(at.indexed_on) : "")]);
  for (const side of ["in", "out"]) {
    const kinds = (b.degree || {})[side] || {};
    for (const kind of Object.keys(kinds).sort()) rows.push(["Edges", side + " " + kind + " " + panelText(kinds[kind])]);
  }
  const how = b.confidence || {};
  const sure = ["exact", "heuristic"].filter((k) => how[k] > 0).map((k) => k + " " + how[k]);
  if (sure.length) rows.push(["Confidence", sure.join(", ")]);
  if (b.route) rows.push(["Method", panelText(b.route.method)], ["Template", panelText(b.route.template)]);
  return rows;
}

// A `repo` or `link` node's `attrs` as `[name, value]` rows, in the server's order; any other kind has none.
function attrRows(node) {
  const names = PANEL_ATTRS[(node || {}).kind];
  const attrs = (node && node.attrs) || {};
  return names ? names.filter((n) => n in attrs).map((n) => [n, panelText(attrs[n])]) : [];
}

const servedIds = (list) => new Set((list || []).map((s) => graphMemberId(typeof s === "string" ? s : s && s.id)));

// The buttons of a node's panel. A view button's `go` is a choice `graphApiQuery` takes (with the node's key as target);
// `copy` and `expand` act on the node; a repository's buttons name the repository and are disabled, with the reason, unless
// this page serves its graph.
function panelActions(node, served, live) {
  if (!node) return [];
  if (node.kind === "repo") {
    const id = panelText((node.attrs || {}).id);
    const on = id !== "" && servedIds(served).has(id);
    const why = servedIds(live).has(id) ? NOT_SERVED.graph_off : NOT_SERVED.not_set_up;
    const make = (label, go) => (on ? { label: label, go: go } : { label: label, disabled: why });
    return [make("Open", { open: id }), make("Card", { view: "card", repo: id }), make("Module map", { view: "module", repo: id }),
      make("Flows", { view: "flow-out", repo: id })];
  }
  if (!node.key || node.repo) return [];  // a sibling repository's node (K9d): its key means nothing here
  const k = node.key;
  const out = [];
  if (node.kind === "file" || node.kind === "doc" || node.kind === "package") out.push({ label: "Module map", go: { view: "module", target: k } });
  if (node.kind === "symbol") out.push({ label: "Flow out", go: { view: "flow-out", target: k } }, { label: "Flow in", go: { view: "flow-in", target: k } });
  if (node.kind === "route") out.push({ label: "Flow out", go: { view: "flow-out", target: k } });
  if (node.kind === "item") out.push({ label: "Trace", go: { view: "trace", target: k } });
  if (node.kind === "more" || node.kind === "call") return [];
  out.push({ label: "Copy key", go: { copy: k } }, { label: "Expand", go: { expand: k } });
  return out;
}

const graphPageId = (member) => ((graphUi.served.find((s) => graphMemberId(s.id) === member) || {}).id || null);

function graphAct(go, node) {
  if (go.copy) return copyText(go.copy);
  if (go.expand) return graphExpand(node);
  if (go.open !== undefined) {
    const id = graphPageId(go.open);
    if (id) location.hash = routeHash({ view: "graph", repo: id, graph: { view: "module", repos: [], repo: "", target: "", cluster: "" } });
    return;
  }
  if (go.repo !== undefined) {
    const id = graphPageId(go.repo);
    if (!id) return;
    graphUi.repo = id;
    graphUi.view = go.view;
    graphUi.target = "";
    graphUi.search = "";
    graphUi.lists = {};
    graphUi.layout = "auto";
    renderGraphBar();
    return loadGraph();
  }
  return graphGo(go);
}

// The panel under the map. `live` holds the drawing the buttons act on.
let graphLive = null;
let panelRequest = 0;

const panelTable = (rows) => el("div", { class: "graph-panel-rows" }, rows.map(([label, value]) =>
  el("div", { class: "graph-panel-row" }, el("span", { class: "muted", text: label }), el("span", { text: value }))));

// Fill `host` with what is known of `node` at once, then, for a node that has a key, what the node route says. Every value
// is text. A later click wins: an answer for an earlier one is dropped.
async function showPanel(node, host) {
  const mine = ++panelRequest;
  const actions = panelActions(node, graphUi.served, graphUi.live);
  const buttons = actions.map((a) => el("button", { type: "button", text: a.label, disabled: a.disabled ? "disabled" : null, title: a.disabled || null,
    onclick: a.disabled ? null : () => graphAct(a.go, node) }));
  const paint = (rows, note) => host.replaceChildren(
    el("div", { class: "graph-panel-head" }, el("strong", { text: panelText(node.label) }),
      el("button", { type: "button", text: "Close", "aria-label": "Close details", onclick: () => host.replaceChildren() })),
    panelTable(rows), ...(note ? [el("p", { class: "muted", text: note })] : []),
    ...(buttons.length ? [el("div", { class: "graph-panel-actions" }, buttons)] : []));
  paint(attrRows(node).length ? attrRows(node) : [["Kind", panelText(node.kind)]]);
  if (!node.key || node.repo) return;
  try {
    const body = await api("/api/graph/node?" + new URLSearchParams({ id: node.key }).toString(), undefined, graphUi.repo);
    if (mine === panelRequest) paint(panelRows(body));
  } catch (err) {
    if (mine === panelRequest) paint([["Kind", panelText(node.kind)]], err.message);
  }
}

function graphPick(node) {
  if (graphLive && node) showPanel(node, graphLive.panel);
}

// What a flow's tests say: how many reach it and up to the first few `path:line`; nothing for any other view.
function flowTestLines(answer) {
  if (!answer || answer.view !== "flow") return [];
  const total = answer.tests_total || 0;
  if (!total) return ["No test reaches this flow"];
  return [total + (total === 1 ? " test reaches this flow" : " tests reach this flow"), ...(answer.tests || []).map(panelText)];
}

const liveOpts = (layout) => ({ layout: layout, colour: graphUi.colour, onPick: graphPick, onExpand: (nd) => graphExpand(nd), onSearch: (text) => graphSearch(text) });

// The layers layout reads each node's own `layer` and `order`, which for a node an expansion brought are relative to the
// neighbours answer. Put each new node (one `old` does not hold) in the layer after the expanded node's, below every
// order already used in that layer, so it never lands on an old node.
function relayerNew(merged, old, expandedId) {
  const was = new Set(old.nodes.map((nd) => nd.id));
  const from = old.nodes.find((nd) => nd.id === expandedId);
  const layer = (from ? Number(from.layer) || 0 : 0) + 1;
  let order = Math.max(-1, ...merged.nodes.filter((nd) => was.has(nd.id) && nd.layer === layer).map((nd) => Number(nd.order) || 0));
  return { ...merged, nodes: merged.nodes.map((nd) => (was.has(nd.id) ? nd : { ...nd, layer: layer, order: ++order })) };
}

// Ask the neighbours of one node and merge them into the drawn map. Past the cap the map stays as it is and the panel says
// so; otherwise the old nodes keep their places (pinned) and only the new ones settle.
async function graphExpand(node) {
  const live = graphLive;
  if (!live || !node || !node.key) return;
  const say = (text) => live.panel.append(el("p", { class: "muted", text: text }));
  let extra;
  try {
    extra = await api("/api/graph?" + new URLSearchParams({ view: "neighbours", target: node.key }).toString(), undefined, graphUi.repo);
  } catch (err) {
    say(err.message);
    return;
  }
  if (graphLive !== live) return;
  if (!extra || !Array.isArray(extra.nodes)) {
    say("Nothing to add.");
    return;
  }
  const before = { ...live.view.positions };
  const merged = mergeAnswer(live.answer, extra, before, node.id);
  if (!merged) {
    say(MERGE_REFUSED);
    return;
  }
  if (live.layout === "layers") merged.answer = relayerNew(merged.answer, live.answer, node.id);
  const next = drawMap(merged.answer, live.host, liveOpts(live.layout));
  if (live.layout === "map") {
    Object.assign(next.positions, mapLayout(merged.answer, SETTLE_STEPS, { ...before, ...merged.start }, merged.pinned));
    next.redraw();
    next.fit();
  }
  if (graphUi.answer === live.answer) graphUi.answer = merged.answer;
  live.answer = merged.answer;
  live.view = next;
}

// The map, its Mermaid text under a `<details>`; `layout` is the one the caller wants (the Trace tab's is always layers).
function mapParts(answer, layout) {
  const slice = answer.view === "repos" ? workspaceSlice(answer, graphUi.repos, graphUi.neighbours) : { answer: answer, faint: [] };
  const host = el("div", { class: "graph-map-host" });
  const panel = el("div", { class: "graph-panel", role: "region", "aria-label": "Node details" });
  const view = drawMap(slice.answer, host, liveOpts(layout));
  graphLive = { answer: slice.answer, view: view, host: host, panel: panel, layout: layout };
  fadeNodes(view.svg, slice.answer.nodes || [], slice.faint);
  const parts = [host, panel];
  const tests = flowTestLines(answer);
  if (tests.length) parts.push(el("div", { class: "graph-tests" }, tests.map((t) => el("p", { class: "muted", text: t }))));
  if (typeof answer.mermaid === "string" && answer.mermaid) {
    parts.push(el("details", { class: "graph-text" }, el("summary", { text: "Mermaid" }), ...mermaidBlock(answer.mermaid)));
  }
  return parts;
}

function graphBody(answer, layout) {
  if (Array.isArray(answer.candidates)) {
    return [el("p", { class: "muted", text: "More than one match. Pick one:" }),
      el("div", { class: "graph-candidates" }, answer.candidates.map((c) =>
        el("button", { type: "button", text: c, onclick: () => graphGo({ view: graphUi.view, target: c }) })))];
  }
  const nodes = answer.nodes || [];
  if (!nodes.length) {
    const cap = capLine(answer);
    return [el("p", { class: "muted", text: "Nothing to draw." }), ...(cap ? [el("p", { class: "muted", text: cap })] : [])];
  }
  if (nodes.length > MAP_NODE_LIMIT) {
    return [el("p", { class: "muted", text: "Too many to draw (" + nodes.length + "). The Mermaid text:" }), ...mermaidBlock(answer.mermaid || "")];
  }
  return mapParts(answer, layout || graphLayoutFor(answer));
}

function drawGraph(answer, into) {
  const fresh = freshnessLine(graphUi.freshness);
  into.replaceChildren(indexedLine(answer), ...(fresh ? [fresh] : []), ...graphBody(answer));
}

function drawCard(card, into) {
  const fresh = freshnessLine(graphUi.freshness);
  into.replaceChildren(...(fresh ? [fresh] : []), el("pre", { class: "graph-card", text: cardLines(card).join("\n") }));
}

// ---- the pickers

// A filter box over a list (the WAI-ARIA combobox with a listbox): ArrowUp and ArrowDown move, Enter chooses the
// highlighted row, Escape empties the box. With text typed, the last row is "Search the whole index for …", the only place
// free text reaches the server. spec: {label, groups, selected (the chosen row's label), facets, onPick(row), onSearch(text)}.
function pickerNode(spec) {
  const st = { text: "", at: -1 };
  let options = [];
  let optionEls = [];
  const input = el("input", { type: "text", role: "combobox", "aria-label": spec.label, "aria-autocomplete": "list", "aria-expanded": "true",
    placeholder: spec.selected || "Filter…", autocomplete: "off" });
  const list = el("ul", { class: "graph-pick-list", role: "listbox", "aria-label": spec.label + " choices" });
  const choose = (o) => {
    st.text = "";
    input.value = "";
    if (o.search !== undefined) spec.onSearch(o.search);
    else spec.onPick(o.row);
  };
  const mark = () => {
    optionEls.forEach((k, i) => {
      k.setAttribute("aria-selected", String(i === st.at));
      k.classList.toggle("active", i === st.at);
    });
  };
  const fill = () => {
    options = [];
    optionEls = [];
    const items = [];
    for (const g of filterRows(spec.groups, st.text, spec.facets)) {
      items.push(el("li", { class: "graph-pick-group", role: "presentation", text: g.label }));
      for (const row of g.rows) {
        const o = { row: row };
        const hint = rowHint(row);
        const item = el("li", { class: "graph-pick-option", role: "option", "aria-selected": "false", "data-depth": String(Math.min(8, rowDepth(row))),
          text: row.label, title: hint ? row.label + " · " + hint : row.label, onclick: () => choose(o) });
        options.push(o);
        optionEls.push(item);
        items.push(item);
      }
    }
    const typed = st.text.trim();
    if (typed) {
      const o = { search: typed };
      options.push(o);
      items.push(el("li", { class: "graph-pick-option graph-pick-search", role: "option", "aria-selected": "false",
        text: "Search the whole index for “" + typed + "”", onclick: () => choose(o) }));
    }
    list.replaceChildren(...items);
    st.at = Math.min(st.at, options.length - 1);
    mark();
  };
  input.addEventListener("input", () => { st.text = input.value; st.at = -1; fill(); });
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      st.at = pickerStep(st.at, e.key, options.length);
      mark();
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (options[st.at]) choose(options[st.at]);
    } else if (e.key === "Escape") {
      st.text = "";
      input.value = "";
      st.at = -1;
      fill();
    }
  });
  fill();
  return el("div", { class: "graph-pick" }, el("span", { class: "graph-pick-label", text: spec.label }), input, list);
}

const choiceSelect = (label, values, current, names, onchange) => {
  const select = el("select", { "aria-label": label }, values.map((v) => el("option", { value: v, text: names ? names[v] || v : v })));
  select.value = current;
  select.addEventListener("change", () => onchange(select.value));
  return el("label", { class: "graph-field" }, el("span", { class: "graph-pick-label", text: label }), select);
};

// The Workspace's Repositories multi-select: a filter box, three facets, one checkbox per shown repository, "Choose shown",
// "Clear shown" and "+ their direct neighbours". A change redraws the answer already held; it asks the server nothing.
function repoPickerNode() {
  const body = graphUi.lists.repos || { groups: [] };
  const clusters = new Map(((graphUi.answer && graphUi.answer.nodes) || []).filter((nd) => nd.attrs && nd.attrs.id).map((nd) => [nd.attrs.id, nd.cluster || ""]));
  const groups = (body.groups || []).map((g) => ({ ...g, rows: (g.rows || []).map((r) => ({ ...r, cluster: clusters.get(r.id) || r.cluster || "" })) }));
  const facets = graphUi.repoFacets;
  const shown = () => filterRows(groups, graphUi.repoText, facets).flatMap((g) => g.rows);
  const found = pickerFacets("repos", groups);
  const cluster = [...new Set([...clusters.values()].filter((c) => c))].sort();
  const names = { "": "Any", pack: "Has a pack", git: "Git only" };
  const list = el("div", { class: "graph-repo-list", role: "group", "aria-label": "Repositories" });
  const fillRows = () => list.replaceChildren(...shown().map((r) => {
    const box = el("input", { type: "checkbox", "aria-label": r.label, checked: graphUi.repos.includes(r.id) });
    box.addEventListener("change", () => {
      graphUi.repos = box.checked ? [...graphUi.repos, r.id] : graphUi.repos.filter((id) => id !== r.id);
      redrawWorkspace();
    });
    return el("label", { class: "graph-repo-row" }, box, el("span", { text: r.label }));
  }));
  const text = el("input", { type: "text", "aria-label": "Filter repositories", placeholder: "Filter\u2026", value: graphUi.repoText });
  text.addEventListener("input", () => { graphUi.repoText = text.value; fillRows(); });
  const near = el("input", { type: "checkbox", "aria-label": "+ their direct neighbours", checked: graphUi.neighbours });
  near.addEventListener("change", () => { graphUi.neighbours = near.checked; redrawWorkspace(); });
  const change = () => { renderGraphBar(); redrawWorkspace(); };
  const choose = (on) => {
    const ids = new Set(shown().map((r) => r.id));
    graphUi.repos = on ? [...new Set([...graphUi.repos, ...ids])] : graphUi.repos.filter((id) => !ids.has(id));
    change();
  };
  fillRows();
  return el("div", { class: "graph-pick graph-repos" }, el("span", { class: "graph-pick-label", text: "Repositories" }), text,
    el("div", { class: "graph-facets" },
      choiceSelect("Language", ["", ...found.languages], facets.language, { "": "Any" }, (v) => { facets.language = v; change(); }),
      choiceSelect("Cluster", ["", ...cluster], facets.cluster, { "": "Any" }, (v) => { facets.cluster = v; change(); }),
      choiceSelect("Pack", ["", "pack", "git"], facets.pack, names, (v) => { facets.pack = v; change(); })),
    list,
    el("div", { class: "graph-facets" },
      el("button", { type: "button", text: "Choose shown", onclick: () => choose(true) }),
      el("button", { type: "button", text: "Clear shown", onclick: () => choose(false) }),
      el("label", { class: "graph-field" }, near, el("span", { text: "+ their direct neighbours" }))));
}

function redrawWorkspace() {
  const out = $("graph-out");
  writeGraphUrl();
  if (out && graphUi.answer && graphUi.answer.view === "repos") drawGraph(graphUi.answer, out);
}

// ---- the Graph tab

// The one list the picker of the open view shows (an empty body until it is read).
const graphListBody = () => graphUi.lists[GRAPH_LISTS[graphUi.view]] || { groups: [] };

function targetPicker() {
  const view = graphUi.view;
  const body = graphListBody();
  const rows = (body.groups || []).flatMap((g) => g.rows || []);
  const chosen = rows.find((r) => r.id === graphUi.target);
  const parts = [pickerNode({ label: GRAPH_PICKER_LABEL[view], groups: body.groups || [], selected: chosen ? chosen.label : "",
    facets: view === "flow-out" ? graphUi.entryFacets : {}, onPick: (row) => graphSetTarget(row.id), onSearch: (text) => graphSearch(text) })];
  if (view === "flow-out") {
    const f = pickerFacets("entries", body.groups || []);
    const box = el("input", { type: "checkbox", "aria-label": "No test reaches it", checked: graphUi.entryFacets.untested });
    box.addEventListener("change", () => { graphUi.entryFacets.untested = box.checked; renderGraphBar(); });
    parts.push(choiceSelect("Kind", ["", ...f.families], graphUi.entryFacets.family, { "": "Any" }, (v) => { graphUi.entryFacets.family = v; renderGraphBar(); }),
      el("label", { class: "graph-field" }, box, el("span", { text: "No test reaches it" })));
  }
  return parts;
}

function renderGraphBar() {
  const bar = $("graph-bar");
  if (!bar) return;
  if (!graphUi.workspace && graphUi.view === "repos") graphUi.view = "module";
  const view = graphUi.view;
  const views = el("div", { class: "graph-views", role: "group", "aria-label": "View" }, graphViewNames(graphUi.workspace).map((v) =>
    el("button", { type: "button", text: GRAPH_VIEW_LABEL[v], "aria-pressed": String(v === view), onclick: () => graphSwitch(v) })));
  const parts = [views];
  if (view === "repos") {
    parts.push(repoPickerNode());
  } else {
    if (graphUi.served.length > 1) {
      parts.push(pickerNode({ label: "Repository", groups: [{ label: "Repositories", rows: graphUi.served.map((s) => ({ id: s.id, label: s.name })) }],
        selected: (graphUi.served.find((s) => s.id === graphUi.repo) || {}).name || "", onPick: (row) => graphSetRepo(row.id), onSearch: () => {} }));
    }
    if (GRAPH_LISTS[view]) parts.push(...targetPicker());
    if (view === "trace") parts.push(pickerNode({ label: "Trace", groups: [], selected: "", onPick: () => {}, onSearch: (text) => graphSearch(text) }));
  }
  if (view !== "card") {
    parts.push(choiceSelect("Layout", GRAPH_LAYOUTS, GRAPH_LAYOUTS.includes(graphUi.layout) ? graphUi.layout : view === "flow-out" || view === "flow-in" || view === "trace" ? "layers" : "map",
      { map: "Map", layers: "Layers" }, (v) => { graphUi.layout = v; redrawAnswer(); }),
      choiceSelect("Colour by", GRAPH_COLOURS, graphUi.colour, null, (v) => chooseColour(v)));
  }
  bar.replaceChildren(...parts);
}

function redrawAnswer() {
  const out = $("graph-out");
  if (out && graphUi.answer) drawGraph(graphUi.answer, out);
}

// Directory and cluster change what the server groups by (`links` for a cluster, the default for a directory); kind and
// repository only recolour what is drawn.
function chooseColour(mode) {
  if (!GRAPH_COLOURS.includes(mode)) return;
  graphUi.colour = mode;
  const cluster = mode === "cluster" ? "links" : mode === "directory" ? "" : graphUi.cluster;
  const asks = cluster !== graphUi.cluster && (graphUi.view === "repos" || graphUi.view === "module");
  graphUi.cluster = cluster;
  if (asks) loadGraph();
  else redrawAnswer();
}

function graphSwitch(view) {
  graphUi.view = view;
  graphUi.target = "";
  graphUi.search = "";
  graphUi.layout = "auto";
  renderGraphBar();
  loadGraph();
}

function graphSetTarget(id) {
  graphUi.target = id;
  graphUi.search = "";
  renderGraphBar();
  return loadGraph();
}

function graphSetRepo(id) {
  graphUi.repo = id;
  graphUi.target = "";
  graphUi.search = "";
  graphUi.lists = {};
  renderGraphBar();
  return loadGraph();
}

// "Search the whole index for …": the text goes to /api/graph as the target, as it always did. It is not a value a list
// holds, so it skips the lists and the URL.
function graphSearch(text) {
  graphUi.search = String(text || "").trim();
  graphUi.target = "";
  return loadGraph();
}

// A click on a node, or on a candidate: ask again for it, as a search (a node's key is not a list row's id).
function graphGo(query) {
  const view = query.view === "flow" ? "flow-out" : query.view;
  if (!GRAPH_VIEWS.includes(view)) return;
  if (view !== graphUi.view) {
    graphUi.view = view;
    graphUi.layout = "auto";
  }
  renderGraphBar();
  return graphSearch(query.target);
}

function writeGraphUrl() {
  const graph = { view: graphUi.view, repos: graphUi.repos, repo: graphUi.repo || "", target: graphUi.target, cluster: graphUi.cluster };
  history.replaceState(null, "", routeHash({ view: "graph", graph: graph }));
}

// What each view says before it has something to draw.
const GRAPH_PROMPT = {
  module: "Choose a directory to draw.", "flow-out": "Choose an entry point to follow.", "flow-in": "Choose a target to find what reaches it.",
  trace: "A trace opens from an item node, the run page's Trace tab, or a search.", repos: "Nothing to draw.",
};

function emptyPrompt(view) {
  const body = graphListBody();
  const none = !(body.groups || []).some((g) => (g.rows || []).length);
  const notes = [el("p", { class: "muted", text: GRAPH_PROMPT[view] || "Nothing to draw." })];
  if (GRAPH_LISTS[view] && none && body.looked_for) notes.push(el("p", { class: "muted", text: body.looked_for }));
  if (body.more) notes.push(el("p", { class: "muted", text: body.more + " more rows are not listed: type to filter, or search the whole index." }));
  return notes;
}

async function loadGraph() {
  const out = $("graph-out");
  if (!out) return;
  const mine = ++graphUi.request;
  const live = () => mine === graphUi.request;
  try {
    if (!graphUi.workspace && graphUi.view === "repos") graphUi.view = "module";
    graphUi.repo = graphRepoOf(graphUi.repo, graphUi.served);
    const view = graphUi.view;
    const ask = (path) => api(path, undefined, graphUi.repo);
    if (view === "card") {
      const card = await ask("/api/graph/card");
      if (!live()) return;
      graphUi.answer = null;
      writeGraphUrl();
      renderGraphBar();
      drawCard(card, out);
      return;
    }
    let query;
    if (graphUi.search) {
      query = graphApiQuery({ view: view, target: graphUi.search, cluster: graphUi.cluster });
    } else {
      const name = view === "repos" ? "repos" : GRAPH_LISTS[view];
      if (name && name !== "repos" && !graphUi.repo) {  // a list of one repository, and none is served: ask nothing
        graphUi.answer = null;
        writeGraphUrl();
        renderGraphBar();
        out.replaceChildren(...emptyPrompt(view));
        return;
      }
      if (name) {
        const body = await ask(graphChoicesPath(name, graphUi.repo));
        if (!live()) return;
        graphUi.lists[name] = body;
        if (name === "entries" && !pickerFacets("entries", body.groups || []).families.includes(graphUi.entryFacets.family)) graphUi.entryFacets.family = "";
      }
      const kept = graphKeep({ view: view, repos: graphUi.repos, repo: graphUi.repo, target: graphUi.target, cluster: graphUi.cluster }, graphUi.lists, graphUi.served);
      graphUi.repos = kept.repos;
      graphUi.target = kept.target;
      graphUi.cluster = kept.cluster;
      query = graphApiQuery(kept);
    }
    writeGraphUrl();
    renderGraphBar();
    if (query === null) {
      graphUi.answer = null;
      out.replaceChildren(...emptyPrompt(view));
      return;
    }
    const answer = await ask("/api/graph?" + query);
    if (!live()) return;
    graphUi.answer = answer;
    if (view === "repos") renderGraphBar();  // the Cluster facet and each row's cluster come from this answer
    drawGraph(answer, out);
  } catch (err) {
    if (live()) out.replaceChildren(el("p", { class: "muted", text: err.message }));
  }
}

// The route's choice, when the address names a view: `#/graph/<view>?repo=…&target=…&cluster=…`.
function applyGraphRoute(graph) {
  graphUi.view = graph.view;
  graphUi.repos = graph.repos;
  graphUi.repo = graph.repo || graphUi.repo;
  graphUi.target = graph.target;
  graphUi.cluster = graph.cluster;
  graphUi.search = "";
  graphUi.layout = "auto";
}

// The repositories the page may ask about: the live ones whose graph is on, each read through its own scoped info.
async function loadServed() {
  try {
    const body = await api("/api/repos", undefined, null);
    const live = (body.repos || []).filter((r) => r && r.state === "live");
    graphUi.live = live.map((r) => r.id);
    const infos = {};
    await Promise.all(live.map(async (r) => {
      try { infos[r.id] = await api("/api/info", undefined, r.id); } catch (err) { infos[r.id] = null; }
    }));
    graphUi.served = graphServed(body, infos);
  } catch (err) {
    graphUi.served = [];
  }
}

async function showGraph() {
  if (/^#\/(repo\/[^/]+\/)?graph\/./.test(location.hash)) {
    const where = parseRoute(location.hash);
    if (where.view === "graph" && where.graph) applyGraphRoute(where.graph);
  }
  renderGraphBar();
  await loadServed();
  loadGraph();
}

// What /api/info says: whether the tab shows, and whether the workspace map is offered.
function graphInfo(info) {
  graphUi.workspace = !!(info && info.graph && info.graph.repos);
  graphUi.freshness = (info && info.graph && info.graph.freshness) || null;
  const tab = $("tab-graph");
  if (tab) tab.hidden = !graphTabShown(info);
  renderGraphBar();
}

// ---- the run page's Trace tab

function traceNode(data) {
  return el("div", { class: "graph-trace" },
    data.note ? el("p", { class: "muted art-note", text: data.note }) : null,
    indexedLine(data),
    ...(data.nodes.length ? graphBody(data, "layers") : []));
}

async function loadRunTrace(runId) {
  let st = ui.trace;
  if (!st || st.runId !== runId) st = ui.trace = { runId: runId, data: null, error: null, inflight: false };
  if (st.inflight) return;
  st.inflight = true;
  try {
    const data = await api(runPath(runId) + "/trace");
    if (ui.trace !== st) return;
    st.data = data;
    st.error = null;
  } catch (err) {
    if (ui.trace !== st) return;
    st.error = err.message;
  } finally {
    st.inflight = false;
  }
  const run = ui.run;
  if (run && run.id === runId && run.detail && run.tab === TRACE_TAB) renderRun(run.detail);
}

const traceText = (key, text) => entry(key, text, (t) => el("p", { class: "muted art-note", text: t }));

function traceEntries(detail) {
  const st = ui.trace && ui.trace.runId === detail.run_id ? ui.trace : null;
  if (!st || (!st.data && !st.error && !st.inflight)) {
    loadRunTrace(detail.run_id);
    return [traceText("trace:wait", "Loading the trace…")];
  }
  if (st.data) return [entry("trace:body", st.data, traceNode)];
  return [traceText(st.error ? "trace:error" : "trace:wait", st.error || "Loading the trace…")];
}
