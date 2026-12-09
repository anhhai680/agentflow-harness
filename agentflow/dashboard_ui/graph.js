// The Graph tab and the run page's Trace tab: the pickers, the URL, and a drawing of what the knowledge graph holds.
// Everything the server sends is text: a label, a key and a commit are set with textContent (through `el`'s `text`
// prop or an SVG element's textContent), never parsed as markup, and no id, class or attribute name is built from them.
// The drawing is graph_map.js's `drawMap` (up to MAP_NODE_LIMIT nodes); this file chooses what to ask for and when.

const GRAPH_VIEWS = ["repos", "module", "flow-out", "flow-in", "domain", "card", "trace"];
const GRAPH_LISTS = { module: "dirs", "flow-out": "entries", "flow-in": "targets", domain: "entities" };  // the /api/graph/choices list each view picks from
const GRAPH_VIEW_LABEL = { repos: "Workspace", module: "Module", "flow-out": "Flow out", "flow-in": "Flow in", domain: "Domain", card: "Card", trace: "Trace" };
const GRAPH_PICKER_LABEL = { module: "Directory", "flow-out": "Entry point", "flow-in": "Target", domain: "Entity" };
const GRAPH_COLOURS = ["kind", "repository", "directory", "cluster", "source", "language", "pack", "indexed"];
const EXPAND_MAX = 8;  // the directories one module answer may hold open (the server's own limit)
const EXPAND_FULL = "At most 8 directories can be open.";
const WHOLE_REPOSITORY = "(whole repository)";
const ALL_ENTITIES = "(all entities)";
const GRAPH_LAYOUTS = ["map", "layers"];
const TRACE_TAB = "trace";

// `layout` is "auto" (the view's own: the map for repos and module, layers for a flow and a trace), "map" or "layers".
// `repos` is the Workspace's Repositories selection, `repo` the repository the other views share, `search` the text of
// a "Search the whole index" row (never kept in the URL: it is not a value a list holds).
// `domainRepos` is the Domain view's Repositories selection (empty: the current repository), `expand` the directories the
// Module view holds open, `why` the Domain view's Why toggle.
const graphUi = {
  view: "module", repo: null, repos: [], target: "", cluster: "", layout: "auto", colour: "kind", lists: {}, served: [], answer: null,
  domainRepos: [], expand: [], why: false,
  request: 0, search: "", neighbours: false, repoText: "", repoFacets: { language: "", cluster: "", pack: "" }, entryFacets: { family: "", untested: false },
  workspace: false, freshness: null, live: [], pop: "",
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

// One /api/graph/choices path: `repos` takes no `repo`, `entities` is read through the repository's own scoped route (so it
// takes none either), every other list takes exactly one.
function graphChoicesPath(name, repo) {
  const q = new URLSearchParams({ list: name });
  if (name !== "repos" && name !== "entities") q.set("repo", graphMemberId(repo));
  return "/api/graph/choices?" + q.toString();
}

// The directories one Module answer holds open: the picked `dir` first when it is a directory (a directory row's id ends in
// "/", a file row's never does), then `expand` in order, each once, at most EXPAND_MAX.
function moduleOpen(dir, expand) {
  const open = [];
  const d = String(dir || "").trim();
  if (d.endsWith("/")) open.push(d);
  for (const p of expand || []) if (typeof p === "string" && p && !open.includes(p)) open.push(p);
  return open.slice(0, EXPAND_MAX);
}

// The Module query. `dir` is a row the Directory list holds ("" is the whole repository, which sends no target; a directory
// row is also opened); `target` is typed search text or a node's key, which is never opened. `expand` lists the directories
// already open. Only `links` is sent as a cluster: `dir` is the server's default.
function moduleQuery(choice) {
  const c = choice || {};
  const params = new URLSearchParams({ view: "module" });
  const dir = String(c.dir || "").trim();
  const target = dir || String(c.target || "").trim();
  if (target) params.set("target", target);
  if (c.cluster === "links") params.set("cluster", "links");
  for (const p of moduleOpen(dir, c.expand)) params.append("expand", p);
  return params.toString();
}

// "Expand" on a directory node: the open directories with this node's `attrs.path` added, or the fixed line once EXPAND_MAX
// are open. A node with no path of its own (and any node that is no directory) opens nothing.
function dirExpand(state, node) {
  const open = ((state || {}).expand || []).slice();
  const path = node && node.kind === "dir" && node.attrs && typeof node.attrs.path === "string" ? node.attrs.path : "";
  if (!path || open.includes(path)) return { expand: open };
  return open.length >= EXPAND_MAX ? { disabled: EXPAND_FULL } : { expand: [...open, path] };
}

const entityRowsOf = (groups) => (groups || []).flatMap((g) => g.rows || []);

// The Entity list's rows of the repository this page draws (a row of another repository, or one with no id, is not offered).
const domainRows = () => entityRowsOf(((graphUi.lists || {}).entities || {}).groups).filter((r) => r.id && (!r.repo || r.repo === graphUi.repo));

// The Domain query: the whole domain of the repository, or one entity's when `target` is a row the list holds (any other
// target is dropped, never sent); `why` adds the documents that specify them.
function domainQuery(choice, groups) {
  const c = choice || {};
  const params = new URLSearchParams({ view: "domain" });
  if (c.target && entityRowsOf(groups).some((r) => r.id === c.target)) params.set("target", c.target);
  if (c.why === true) params.set("why", "1");
  return params.toString();
}

// Each chosen repository's `list=entities` answer (`{repo, body}`, body null when it could not be read) as one list: the
// groups by label in first-seen order, each row tagged with the repository it came from, `more` summed.
function entityMerge(answers) {
  const groups = [];
  let more = 0;
  for (const a of answers || []) {
    if (!a || !a.body) continue;
    more += Number(a.body.more) || 0;
    for (const g of a.body.groups || []) {
      let mine = groups.find((x) => x.label === g.label);
      if (!mine) groups.push((mine = { label: g.label, rows: [] }));
      for (const r of g.rows || []) mine.rows.push({ ...r, repo: a.repo });
    }
  }
  return { groups: groups, more: more };
}

// The Entity picker's groups: "(all entities)" leads only when exactly one repository is chosen.
const entityOptions = (chosen, groups) => ((chosen || []).length === 1
  ? [{ label: "All", rows: [{ id: "", label: ALL_ENTITIES, repo: chosen[0] }] }, ...(groups || [])] : groups || []);

// The repositories the Domain view reads: the selection in served order, else the current repository, else the first
// served, else none.
function domainRepoIds(selected, served, current) {
  const ids = (served || []).map((s) => s.id);
  const kept = ids.filter((id) => (selected || []).includes(id));
  if (kept.length) return kept;
  return ids.includes(current) ? [current] : ids.slice(0, 1);
}

// The query string of one /api/graph request, each parameter once; null when there is nothing to ask (no target for a view
// that takes one, or the card, which is its own route; the Domain view builds its own with `domainQuery`).
function graphApiQuery(choice) {
  const c = choice || {};
  const params = new URLSearchParams();
  if (c.view === "repos") {
    params.set("view", "repos");
    if (c.cluster === "links") params.set("cluster", "links");
    return params.toString();
  }
  if (c.view === "module") return moduleQuery(c);
  const target = String(c.target || "").trim();
  if (!target) return null;
  if (c.view === "flow-out" || c.view === "flow-in") {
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

// The Card view as panels (what the repository serves, stores, depends on and tests, from `GET /api/graph/card`).
// A controller lists only its first CARD_ROWS_SHOWN routes; the rest are counted, not drawn.
const CARD_ROWS_SHOWN = 4;

function cardPanel(title, ...children) {
  return el("section", { class: "cardpanel" }, el("h4", { text: title }), ...children);
}

function cardOwner(o) {
  const rows = o.rows || [];
  const total = rows.length + (o.more || 0);
  const shown = rows.slice(0, CARD_ROWS_SHOWN);
  const left = total - shown.length;
  return el("div", { class: "cardowner" },
    el("div", { class: "cardowner-head" }, el("strong", { text: String(o.owner || "") }), el("span", { class: "muted", text: " " + (o.kind || "") + " · " + total + (total === 1 ? " route" : " routes") })),
    el("div", { class: "muted", text: String(o.path || "") }),
    ...shown.map((r) => el("div", { class: "cardrow" }, el("span", { text: String(r.key) }),
      el("span", { class: "muted", text: "  " + r.path + ":" + r.line + (r.tests ? "  " + r.tests + (r.tests === 1 ? " test" : " tests") : "  no test") }))),
    ...(left > 0 ? [el("div", { class: "muted", text: "and " + left + " more" })] : []));
}

function cardPanels(card) {
  const owners = card.entry_points || [];
  const entities = card.entities || [];
  const packages = card.packages || [];
  const more = (n, what) => (n ? [el("div", { class: "muted", text: "and " + n + " more" + (what ? " " + what : "") })] : []);
  return [
    cardPanel("Entry points", ...(owners.length ? owners.map(cardOwner) : [el("div", { class: "muted", text: "none" })]), ...more(card.owners_more, "owners")),
    cardPanel("Entities", ...(entities.length ? entities.map((e) => el("div", { class: "cardrow" }, el("strong", { text: String(e.label || "") }),
      el("span", { class: "muted", text: "  " + e.path + ":" + e.line }), ...(Array.isArray(e.docs) && e.docs.length ? [el("div", { class: "muted", text: "docs: " + e.docs.map(String).join(", ") })] : []))) : [el("div", { class: "muted", text: "none" })]), ...more(card.entities_more)),
    cardPanel("Packages", ...(packages.length ? [el("div", { text: packages.join(", ") })] : [el("div", { class: "muted", text: "none" })]), ...more(card.packages_more)),
    cardPanel("Tests", el("div", { text: String(card.tests || 0) })),
  ];
}

function cardHead(card) {
  const counts = Object.entries(card.counts || {}).sort((a, b) => (a[0] < b[0] ? -1 : 1));
  return el("div", { class: "cardhead" },
    el("h2", { text: String(card.repo || "") }),
    el("div", { class: "chips" },
      ...(card.commit ? [el("span", { class: "chip", text: String(card.commit) })] : []),
      ...(card.indexed_on ? [el("span", { class: "chip", text: "indexed " + card.indexed_on })] : []),
      ...counts.map(([k, v]) => el("span", { class: "chip", text: k + ": " + v }))));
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

// One repository's index is one line; several are one summary line whose full list opens under a `<details>`.
function indexedLine(answer) {
  const indexed = answer.indexed || [];
  const rows = indexed.map((r) => r.repo + " @ " + r.commit + " on " + r.indexed_on);
  if (rows.length < 2) return el("p", { class: "muted graph-indexed", text: rows.length ? "Indexed: " + rows[0] : "No index of this repository yet." });
  const newest = indexed.map((r) => panelText(r.indexed_on)).sort().pop();
  return el("details", { class: "muted graph-indexed" },
    el("summary", { text: "Indexed: " + rows.length + " repositories" + (newest ? ", newest on " + newest : "") }),
    el("p", { text: rows.join("; ") }));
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
const LINK_GRAINS = ["module", "package", "proto", "http", "grpc", "message"];
const LINK_ATTRS = [["provider", "Provider"], ["provider_path", "Provider path"], ["package_path", "Package path"], ["key", "Key"],
  ["grain", "Grain"], ["consumer_path", "Consumer path"], ["confidence", "Confidence"], ["rows", "Rows"]];

const panelText = (v) => (v === null || v === undefined ? "" : String(v));

// "calls 3 · imports 1": the non-zero counts of `counts`, in key order; "" when none is.
const graphCountsText = (counts, order) => (order || Object.keys(counts || {}).sort())
  .filter((k) => Number((counts || {})[k]) > 0).map((k) => k + " " + panelText(counts[k])).join(" · ");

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
    const text = graphCountsText((b.degree || {})[side]);
    if (text) rows.push(["Edges " + side, text]);
  }
  const how = b.confidence || {};
  const sure = ["exact", "heuristic"].filter((k) => how[k] > 0).map((k) => k + " " + how[k]);
  if (sure.length) rows.push(["Confidence", sure.join(", ")]);
  if (b.route) rows.push(["Method", panelText(b.route.method)], ["Template", panelText(b.route.template)]);
  rows.push(...relationRows(b.relations));
  return rows;
}

// A `table`, `state` or entity node's `relations` (`{out: {kind: {rows, more}}, in: {...}}`, `null` for any other node) as
// `[label, text]` rows, out first, one per edge kind that has far ends: "Out · has" and "symbol Order; table orders; and 3 more".
function relationRows(relations) {
  const out = [];
  for (const [side, name] of [["out", "Out"], ["in", "In"]]) {
    const kinds = relations && typeof relations === "object" && relations[side] && typeof relations[side] === "object" ? relations[side] : {};
    for (const kind of Object.keys(kinds)) {
      const rows = Array.isArray(kinds[kind].rows) ? kinds[kind].rows : [];
      const more = Number(kinds[kind].more) || 0;
      const parts = rows.map((r) => panelText(r.kind) + " " + panelText(r.label));
      if (more > 0) parts.push("and " + more + " more");
      if (parts.length) out.push([name + " · " + kind, parts.join("; ")]);
    }
  }
  return out;
}

// A `repo` or `link` node's `attrs` as readable `[label, value]` rows; any other kind has none. A repository's links are
// one row of the grains it has, and an empty value is no row.
function attrRows(node) {
  const kind = (node || {}).kind;
  const a = (node && node.attrs) || {};
  const has = (name) => name in a && panelText(a[name]) !== "";
  if (kind === "repo") {
    const rows = [["Role", roleKey(node)]];
    if (has("language")) rows.push(["Language", panelText(a.language)]);
    if (has("files")) rows.push(["Files", panelText(a.files)]);
    if (has("routes")) rows.push(["Routes", panelText(a.routes)]);
    if ("has_pack" in a) rows.push(["Pack", a.has_pack ? "yes" : "no, read from git"]);
    if (has("commit")) rows.push(["Indexed", panelText(a.commit) + (has("indexed_on") ? " on " + panelText(a.indexed_on) : "")]);
    const grains = {};
    for (const g of LINK_GRAINS) if (has("links_" + g)) grains[g] = a["links_" + g];
    if (Object.keys(grains).length) rows.push(["Links", graphCountsText(grains, LINK_GRAINS) || "none"]);
    return rows;
  }
  if (kind === "link") {
    return LINK_ATTRS.filter(([name]) => has(name)).map(([name, label]) =>
      [label, panelText(a[name]) + (name === "consumer_path" && Number(a.line) > 0 ? ":" + a.line : "")]);
  }
  return [];
}

// The key line under a panel's title: a node's key, or a repository's id.
const panelKey = (node) => panelText(node.key || (node.kind === "repo" ? (node.attrs || {}).id : ""));

// The drawn edges at `node`, each `{dir, label, other}` (`dir` "out" or "in"), out first, from the answer on the map.
function nodeRelations(answer, node) {
  const byId = new Map(((answer || {}).nodes || []).map((nd) => [nd.id, nd]));
  const out = [];
  for (const dir of ["out", "in"]) {
    for (const e of (answer || {}).edges || []) {
      const other = dir === "out" ? (e.src === node.id ? e.dst : null) : (e.dst === node.id ? e.src : null);
      if (other !== null && byId.has(other)) out.push({ dir: dir, label: panelText(e.label || e.kind), other: byId.get(other) });
    }
  }
  return out;
}

const servedIds = (list) => new Set((list || []).map((s) => graphMemberId(typeof s === "string" ? s : s && s.id)));

// The buttons of a node's panel. A view button's `go` is a choice `graphApiQuery` takes (with the node's key as target);
// `copy` and `expand` act on the node; a repository's buttons name the repository and are disabled, with the reason, unless
// this page serves its graph. A directory node (it has no key) offers "Expand" while fewer than EXPAND_MAX directories are
// open (`expand`), else the button is disabled with EXPAND_FULL. In the Domain view (`domain` is `{target, rows}`), a listed
// entity other than the target that is used in at least one place also offers "Show the N places", which draws its own domain.
function panelActions(node, served, live, expand, domain) {
  if (!node) return [];
  if (node.kind === "dir") {
    const r = dirExpand({ expand: expand }, node);
    return r.disabled ? [{ label: "Expand", disabled: r.disabled }] : r.expand.length === (expand || []).length ? [] : [{ label: "Expand", go: { expandDir: true } }];
  }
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
  if (domain && typeof node.source === "string" && node.source !== "" && Number.isInteger(node.uses) && node.uses > 0 &&
      k !== domain.target && (domain.rows || []).some((r) => r.id === k)) {
    out.push({ label: node.uses === 1 ? "Show the 1 place" : "Show the " + node.uses + " places", go: { entity: k } });
  }
  out.push({ label: "Copy key", go: { copy: k } }, { label: "Expand", go: { expand: k } });
  return out;
}

const graphPageId = (member) => ((graphUi.served.find((s) => graphMemberId(s.id) === member) || {}).id || null);

function graphAct(go, node) {
  if (go.entity !== undefined) {
    const row = domainRows().find((r) => r.id === go.entity);
    if (row) return graphSetEntity(row);
    return;
  }
  if (go.copy) return copyText(go.copy);
  if (go.expandDir) return graphExpandDir(node);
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
    graphUi.expand = [];
    graphUi.domainRepos = [];
    renderGraphBar();
    return loadGraph();
  }
  return graphGo(go);
}

// The panel beside the map. `live` holds the drawing the buttons act on.
let graphLive = null;
let panelRequest = 0;

const PANEL_HINT = "Click a node to see its details. Alt-click expands it.";
const RELATIONS_MAX = 30;

const panelTable = (rows) => el("div", { class: "graph-panel-rows" }, rows.map(([label, value]) =>
  el("div", { class: "graph-panel-row" }, el("span", { class: "muted", text: label }), el("span", { text: value }))));

// The panel with nothing chosen, and the map with no node marked.
function clearPanel(host) {
  panelRequest++;
  host.replaceChildren(el("p", { class: "muted graph-panel-hint", text: PANEL_HINT }));
  if (graphLive && graphLive.panel === host && graphLive.view.select) graphLive.view.select(null);
}

// "Relationships out" and "in": the drawn edges at the node, each with a button that selects the node at its other end.
function relationNodes(node) {
  const rels = graphLive && graphLive.panel ? nodeRelations(graphLive.answer, node) : [];
  const parts = [];
  for (const dir of ["out", "in"]) {
    const mine = rels.filter((r) => r.dir === dir);
    if (!mine.length) continue;
    parts.push(el("h4", { class: "graph-panel-sub", text: dir === "out" ? "Relationships out" : "Relationships in" }));
    for (const r of mine.slice(0, RELATIONS_MAX)) {
      parts.push(el("div", { class: "graph-rel" }, el("span", { class: "muted graph-rel-dir", text: dir === "out" ? "→" : "←" }),
        el("span", { class: "muted", text: r.label }),
        el("button", { type: "button", class: "graph-rel-node", text: mapLabel(r.other), title: panelText(r.other.label),
          onclick: () => graphPick(r.other) })));
    }
    if (mine.length > RELATIONS_MAX) parts.push(el("p", { class: "muted", text: "and " + (mine.length - RELATIONS_MAX) + " more" }));
  }
  return parts;
}

// Fill `host` with what is known of `node` at once, then, for a node that has a key, what the node route says. Every value
// is text. A later click wins: an answer for an earlier one is dropped.
async function showPanel(node, host) {
  const mine = ++panelRequest;
  const actions = panelActions(node, graphUi.served, graphUi.live, graphUi.expand,
    graphUi.view === "domain" ? { target: graphUi.target, rows: domainRows() } : undefined);
  const buttons = actions.map((a) => el("button", { type: "button", text: a.label, disabled: a.disabled ? "disabled" : null, title: a.disabled || null,
    onclick: a.disabled ? null : () => graphAct(a.go, node) }));
  const key = panelKey(node);
  const relations = relationNodes(node);
  const used = usesLine(node);
  const paint = (rows, note) => host.replaceChildren(
    el("div", { class: "graph-panel-head" }, el("span", { class: "chip", text: panelText(node.kind) }),
      el("button", { type: "button", text: "Close", "aria-label": "Close details", onclick: () => clearPanel(host) })),
    el("h3", { class: "graph-panel-title", text: mapLabel(node) }),
    ...(key ? [el("div", { class: "muted graph-panel-key", text: key })] : []),
    ...(used ? [el("p", { class: "muted", text: used.charAt(0).toUpperCase() + used.slice(1) })] : []),
    panelTable(rows), ...(note ? [el("p", { class: "muted", text: note })] : []),
    ...relations,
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

// A proposed edge's panel (K9d-topology): the `workspace.calls` line the index proposes, the evidence it rests on and the
// command that adds it. Nothing is asked of the server and the page never writes the line: the command is the person's.
// Every value is text.
function showProposal(edge, host) {
  const proposal = edge && edge.proposal;
  if (!proposal || !host) return;
  panelRequest++;
  const rows = (proposal.evidence || []).map((e) => el("div", { class: "graph-panel-row",
    text: [e.kind, e.ref, e.repo, panelText(e.path) + ":" + panelText(e.line)].map(panelText).join("  ") }));
  const more = proposal.evidence_more || 0;
  host.replaceChildren(
    el("div", { class: "graph-panel-head" }, el("span", { class: "chip", text: "proposed" }),
      el("button", { type: "button", text: "Close", "aria-label": "Close details", onclick: () => clearPanel(host) })),
    el("h3", { class: "graph-panel-title", text: "proposed " + panelText(proposal.line) }),
    el("div", { class: "graph-panel-rows" }, rows),
    ...(more ? [el("p", { class: "muted", text: "and " + more + " more" })] : []),
    el("p", { class: "muted", text: "To declare this call, run:" }),
    el("code", { class: "graph-panel-command", text: panelText(proposal.command) }));
}

function graphEdge(edge) {
  if (!graphLive || !edge) return;
  if (graphLive.view.select) graphLive.view.select(null);
  showProposal(edge, graphLive.panel);
}

function graphPick(node) {
  if (!graphLive || !node) return;
  if (graphLive.view.select) graphLive.view.select(node.id);
  showPanel(node, graphLive.panel);
}

// What a flow's tests say: how many reach it and up to the first few `path:line`; nothing for any other view.
function flowTestLines(answer) {
  if (!answer || answer.view !== "flow") return [];
  const total = answer.tests_total || 0;
  if (!total) return ["No test reaches this flow"];
  return [total + (total === 1 ? " test reaches this flow" : " tests reach this flow"), ...(answer.tests || []).map(panelText)];
}

// The Graph tab's own controls in the map's toolbar: the layout and what the circles are coloured by. The run page's
// Trace tab has none (its layout is always layers, and these act on the Graph tab's answer).
const graphTools = (answer) => [
  choiceSelect("Layout", GRAPH_LAYOUTS, graphLayoutFor(answer), { map: "Map", layers: "Layers" }, (v) => { graphUi.layout = v; redrawAnswer(); }),
  choiceSelect("Colour by", GRAPH_COLOURS, graphUi.colour, null, (v) => chooseColour(v))];

const liveOpts = (layout, tools) => ({ layout: layout, colour: graphUi.colour, onPick: graphPick, onExpand: (nd) => graphExpand(nd),
  onEdge: graphEdge, onSearch: (text) => graphSearch(text), tools: tools || [] });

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

// "Expand" on a directory node of the Module view: ask the same query again with one more directory open and replace the
// drawn map with the answer (it is not a merge). Past EXPAND_MAX the panel says so and nothing is asked.
function graphExpandDir(node) {
  if (graphUi.view !== "module") return undefined;
  const r = dirExpand({ expand: graphUi.expand }, node);
  if (r.disabled) {
    if (graphLive && graphLive.panel) graphLive.panel.append(el("p", { class: "muted", text: r.disabled }));
    return undefined;
  }
  graphUi.expand = r.expand;
  return loadGraph();
}

// Ask the neighbours of one node and merge them into the drawn map. Past the cap the map stays as it is and the panel says
// so; otherwise the old nodes keep their places (pinned) and only the new ones settle. A directory node opens its directory.
async function graphExpand(node) {
  if (node && node.kind === "dir") return graphExpandDir(node);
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
  const next = drawMap(merged.answer, live.host, liveOpts(live.layout, live.tools ? graphTools(merged.answer) : []));
  if (live.layout === "map") {
    Object.assign(next.positions, mapLayout(merged.answer, SETTLE_STEPS, { ...before, ...merged.start }, merged.pinned));
    next.redraw();
    next.fit();
  }
  if (graphUi.answer === live.answer) graphUi.answer = merged.answer;
  live.answer = merged.answer;
  live.view = next;
}

// Two columns, as the K9 prototype has them: the map with its tests and Mermaid text on the left, the details panel on
// the right (under the map on a narrow window). `layout` is the one the caller wants (the Trace tab's is always layers);
// `tools` puts the Graph tab's Layout and Colour by in the map's toolbar.
function mapParts(answer, layout, tools) {
  const slice = answer.view === "repos" ? workspaceSlice(answer, graphUi.repos, graphUi.neighbours) : { answer: answer, faint: [] };
  const host = el("div", { class: "graph-map-host" });
  const panel = el("div", { class: "graph-panel", role: "region", "aria-label": "Node details" },
    el("p", { class: "muted graph-panel-hint", text: PANEL_HINT }));
  const view = drawMap(slice.answer, host, liveOpts(layout, tools ? graphTools(answer) : []));
  graphLive = { answer: slice.answer, view: view, host: host, panel: panel, layout: layout, tools: !!tools };
  fadeNodes(view.svg, slice.answer.nodes || [], slice.faint);
  const main = [host];
  const tests = flowTestLines(answer);
  if (tests.length) main.push(el("div", { class: "graph-tests" }, tests.map((t) => el("p", { class: "muted", text: t }))));
  if (typeof answer.mermaid === "string" && answer.mermaid) {
    main.push(el("details", { class: "graph-text" }, el("summary", { text: "Mermaid" }), ...mermaidBlock(answer.mermaid)));
  }
  return [el("div", { class: "graph-two" }, el("div", { class: "graph-main" }, main), el("div", { class: "graph-side" }, panel))];
}

function graphBody(answer, layout, tools) {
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
  return mapParts(answer, layout || graphLayoutFor(answer), tools);
}

// The head line (what is indexed, how fresh), then the map and its panel.
function graphHead(answer) {
  const fresh = freshnessLine(graphUi.freshness);
  const note = typeof answer.note === "string" && answer.note ? [el("p", { class: "muted graph-note", text: answer.note })] : [];
  return el("div", { class: "graph-head" }, indexedLine(answer), ...(fresh ? [fresh] : []), ...note);
}

function drawGraph(answer, into) {
  into.replaceChildren(graphHead(answer), ...graphBody(answer, undefined, true));
}

function drawCard(card, into) {
  const fresh = freshnessLine(graphUi.freshness);
  into.replaceChildren(...(fresh ? [fresh] : []), cardHead(card), el("div", { class: "cardgrid" }, ...cardPanels(card)));
}

// ---- the pickers

// A picker is a button ("Directory  pkg/  ▾") that opens its list in a popover under it, as the K9 prototype's pickers do.
// One popover is open at a time. It stays open across a redraw of the bar (`graphUi.pop` names it), so a facet change keeps
// it in view; choosing a row, Escape, or a click outside it closes it.
let graphPopItem = null;
let graphPopWatching = false;

function graphPopShow(item, on) {
  item.pop.hidden = !on;
  item.btn.setAttribute("aria-expanded", String(on));
}

function graphPopClose() {
  graphUi.pop = "";
  if (graphPopItem) graphPopShow(graphPopItem, false);
  graphPopItem = null;
}

function graphPopOpen(item, focus) {
  if (graphPopItem && graphPopItem !== item) graphPopShow(graphPopItem, false);
  graphPopItem = item;
  graphUi.pop = item.name;
  graphPopShow(item, true);
  graphPopWatch();
  if (focus && item.focus) item.focus.focus();
}

// The page-wide listeners, added once, on the first open (the files load with no document).
function graphPopWatch() {
  if (graphPopWatching || typeof document === "undefined" || !document.addEventListener) return;
  graphPopWatching = true;
  document.addEventListener("pointerdown", (e) => {
    if (graphPopItem && graphPopItem.wrap.contains && !graphPopItem.wrap.contains(e.target)) graphPopClose();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || !graphPopItem) return;
    const btn = graphPopItem.btn;
    graphPopClose();
    btn.focus();
  });
}

// spec: {name, value, body (nodes), wide, focus (the node to focus on open)}. The value is a span the caller may rewrite.
function graphPop(spec) {
  const value = el("span", { class: "graph-pick-value", text: spec.value });
  const btn = el("button", { type: "button", class: "graph-pick-btn", "aria-haspopup": "dialog", "aria-expanded": "false" },
    el("span", { class: "graph-pick-label", text: spec.name }), value, el("span", { class: "graph-pick-caret", "aria-hidden": "true", text: "▾" }));
  const pop = el("div", { class: spec.wide ? "graph-pop wide" : "graph-pop", role: "dialog", "aria-label": spec.name }, spec.body);
  const wrap = el("div", { class: "graph-pickw" }, btn, pop);
  const item = { name: spec.name, btn: btn, pop: pop, wrap: wrap, focus: spec.focus };
  graphPopShow(item, false);
  btn.addEventListener("click", () => (graphPopItem === item ? graphPopClose() : graphPopOpen(item, true)));
  if (graphUi.pop === spec.name) graphPopOpen(item, false);
  return { node: wrap, value: value };
}

// A filter box over a list (the WAI-ARIA combobox with a listbox), in a popover: ArrowUp and ArrowDown move, Enter chooses
// the highlighted row, Escape empties the box (and closes the popover). With text typed, the last row is "Search the whole
// index for …", the only place free text reaches the server. spec: {label, groups, selected (the chosen row's label),
// facets, extra (facet controls above the list), onPick(row), onSearch(text)}.
function pickerNode(spec) {
  const st = { text: "", at: -1 };
  let options = [];
  let optionEls = [];
  const input = el("input", { type: "text", role: "combobox", "aria-label": spec.label, "aria-autocomplete": "list", "aria-expanded": "true",
    placeholder: "Filter…", autocomplete: "off" });
  const list = el("ul", { class: "graph-pick-list", role: "listbox", "aria-label": spec.label + " choices" });
  const choose = (o) => {
    st.text = "";
    input.value = "";
    graphPopClose();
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
          text: row.label, title: hint ? row.label + " · " + hint : row.label, onclick: () => choose(o) },
        hint ? el("span", { class: "graph-pick-hint", text: hint }) : null);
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
    if (!items.length) items.push(el("li", { class: "graph-pick-none muted", role: "presentation", text: "Nothing here. Type to search the whole index." }));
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
  const extra = spec.extra && spec.extra.length ? [el("div", { class: "graph-facets" }, spec.extra)] : [];
  return graphPop({ name: spec.label, value: spec.selected || "(choose)", body: [input, ...extra, list], wide: true, focus: input }).node;
}

const choiceSelect = (label, values, current, names, onchange) => {
  const select = el("select", { "aria-label": label }, values.map((v) => el("option", { value: v, text: names ? names[v] || v : v })));
  select.value = current;
  select.addEventListener("change", () => onchange(select.value));
  return el("label", { class: "graph-field" }, el("span", { class: "graph-pick-label", text: label }), select);
};

// The Repositories button's value: "All 17", or "3 of 17", and "+ neighbours" when they are drawn too.
function reposValue(total) {
  const n = graphUi.repos.length;
  return (n && n < total ? n + " of " + total : "All " + total) + (graphUi.neighbours && n ? " + neighbours" : "");
}

// The Workspace's Repositories multi-select: a filter box, three facets, one checkbox per shown repository, "Choose shown",
// "Clear shown" and "+ their direct neighbours", in a popover. A change redraws the answer already held; it asks the server
// nothing.
function repoPickerNode() {
  const body = graphUi.lists.repos || { groups: [] };
  const clusters = new Map(((graphUi.answer && graphUi.answer.nodes) || []).filter((nd) => nd.attrs && nd.attrs.id).map((nd) => [nd.attrs.id, nd.cluster || ""]));
  const groups = (body.groups || []).map((g) => ({ ...g, rows: (g.rows || []).map((r) => ({ ...r, cluster: clusters.get(r.id) || r.cluster || "" })) }));
  const total = groups.reduce((n, g) => n + g.rows.length, 0);
  const facets = graphUi.repoFacets;
  const shown = () => filterRows(groups, graphUi.repoText, facets).flatMap((g) => g.rows);
  const found = pickerFacets("repos", groups);
  const cluster = [...new Set([...clusters.values()].filter((c) => c))].sort();
  const names = { "": "Any", pack: "Has a pack", git: "Git only" };
  const list = el("div", { class: "graph-repo-list", role: "group", "aria-label": "Repositories" });
  const count = el("span", { class: "muted graph-repo-count", text: "" });
  let pop = null;
  const said = () => {
    count.textContent = graphUi.repos.length + " of " + total + " chosen";
    if (pop) pop.value.textContent = reposValue(total);
  };
  const fillRows = () => list.replaceChildren(...shown().map((r) => {
    const box = el("input", { type: "checkbox", "aria-label": r.label, checked: graphUi.repos.includes(r.id) });
    box.addEventListener("change", () => {
      graphUi.repos = box.checked ? [...graphUi.repos, r.id] : graphUi.repos.filter((id) => id !== r.id);
      said();
      redrawWorkspace();
    });
    return el("label", { class: "graph-repo-row" }, box, el("span", { text: r.label }), r.language ? el("span", { class: "muted graph-pick-hint", text: r.language }) : null);
  }));
  const text = el("input", { type: "text", "aria-label": "Filter repositories", placeholder: "Filter by name…", value: graphUi.repoText });
  text.addEventListener("input", () => { graphUi.repoText = text.value; fillRows(); });
  const near = el("input", { type: "checkbox", "aria-label": "+ their direct neighbours", checked: graphUi.neighbours });
  near.addEventListener("change", () => { graphUi.neighbours = near.checked; said(); redrawWorkspace(); });
  const change = () => { renderGraphBar(); redrawWorkspace(); };
  const choose = (on) => {
    const ids = new Set(shown().map((r) => r.id));
    graphUi.repos = on ? [...new Set([...graphUi.repos, ...ids])] : graphUi.repos.filter((id) => !ids.has(id));
    change();
  };
  fillRows();
  pop = graphPop({ name: "Repositories", value: reposValue(total), wide: true, focus: text, body: [text,
    el("div", { class: "graph-facets" },
      choiceSelect("Language", ["", ...found.languages], facets.language, { "": "Any" }, (v) => { facets.language = v; change(); }),
      choiceSelect("Cluster", ["", ...cluster], facets.cluster, { "": "Any" }, (v) => { facets.cluster = v; change(); }),
      choiceSelect("Pack", ["", "pack", "git"], facets.pack, names, (v) => { facets.pack = v; change(); })),
    list,
    el("div", { class: "graph-facets graph-pop-foot" }, count,
      el("button", { type: "button", text: "Choose shown", onclick: () => choose(true) }),
      el("button", { type: "button", text: "Clear shown", onclick: () => choose(false) }),
      el("label", { class: "graph-field" }, near, el("span", { text: "+ their direct neighbours" })))] });
  said();
  return pop.node;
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
  const extra = [];
  if (view === "flow-out") {
    const f = pickerFacets("entries", body.groups || []);
    const box = el("input", { type: "checkbox", "aria-label": "No test reaches it", checked: graphUi.entryFacets.untested });
    box.addEventListener("change", () => { graphUi.entryFacets.untested = box.checked; renderGraphBar(); });
    extra.push(choiceSelect("Kind", ["", ...f.families], graphUi.entryFacets.family, { "": "Any" }, (v) => { graphUi.entryFacets.family = v; renderGraphBar(); }),
      el("label", { class: "graph-field" }, box, el("span", { text: "No test reaches it" })));
  }
  if (view === "module") {  // the first row draws the whole repository: it sends no target
    return [pickerNode({ label: GRAPH_PICKER_LABEL[view], groups: [{ label: "Scope", rows: [{ id: "", label: WHOLE_REPOSITORY, kind: "dir" }] }, ...(body.groups || [])],
      selected: chosen ? chosen.label : graphUi.search ? "" : WHOLE_REPOSITORY, facets: {}, extra: extra,
      onPick: (row) => graphSetTarget(row.id), onSearch: (text) => graphSearch(text) })];
  }
  return [pickerNode({ label: GRAPH_PICKER_LABEL[view], groups: body.groups || [], selected: chosen ? chosen.label : "",
    facets: view === "flow-out" ? graphUi.entryFacets : {}, extra: extra, onPick: (row) => graphSetTarget(row.id), onSearch: (text) => graphSearch(text) })];
}

// The Domain view's repositories (the selection, else the current one) and its Repositories multi-select: a popover of one
// checkbox per served repository. A change asks the entity lists again.
const domainChosen = () => domainRepoIds(graphUi.domainRepos, graphUi.served, graphUi.repo);

function domainRepoPicker() {
  const chosen = domainChosen();
  const total = graphUi.served.length;
  const value = chosen.length === total ? "All " + total : chosen.length + " of " + total;
  const boxes = graphUi.served.map((s) => ({ id: s.id, box: el("input", { type: "checkbox", "aria-label": s.name, checked: chosen.includes(s.id) }), name: s.name }));
  const change = () => {
    graphUi.domainRepos = boxes.filter((b) => b.box.checked).map((b) => b.id);
    const now = domainChosen();
    graphUi.target = "";
    if (now.length === 1) graphUi.repo = now[0];
    renderGraphBar();
    return loadGraph();
  };
  for (const b of boxes) b.box.addEventListener("change", change);
  const list = el("div", { class: "graph-repo-list", role: "group", "aria-label": "Repositories" },
    boxes.map((b) => el("label", { class: "graph-repo-row" }, b.box, el("span", { text: b.name }))));
  return graphPop({ name: "Repositories", value: value, body: [list] }).node;
}

// The Entity picker: the merged entity rows of the chosen repositories, "(all entities)" first with one repository chosen.
function entityPicker() {
  const chosen = domainChosen();
  const body = graphUi.lists.entities || { groups: [] };
  const row = entityRowsOf(body.groups).find((r) => r.id && r.id === graphUi.target);
  return pickerNode({ label: GRAPH_PICKER_LABEL.domain, groups: entityOptions(chosen, body.groups), facets: {}, extra: [],
    selected: row ? row.label : !graphUi.target && chosen.length === 1 ? ALL_ENTITIES : "", onPick: (r) => graphSetEntity(r), onSearch: () => {} });
}

// The Why toggle: the Domain view asks again with `why=1` (the documents that specify the drawn entities).
function whyToggle() {
  const box = el("input", { type: "checkbox", "aria-label": "Why", checked: graphUi.why });
  box.addEventListener("change", () => {
    graphUi.why = !!box.checked;
    return loadGraph();
  });
  return el("label", { class: "graph-field" }, box, el("span", { text: "Why" }));
}

// The bar: the view tabs, then the scope row of pickers, read left to right as a path (Repository › Directory). The map's
// own toolbar (Layout, Colour by, the switches, search, zoom and saving) sits on the map.
function renderGraphBar() {
  const bar = $("graph-bar");
  if (!bar) return;
  if (!graphUi.workspace && graphUi.view === "repos") graphUi.view = "module";
  graphPopItem = null;
  const view = graphUi.view;
  const views = el("div", { class: "graph-views", role: "group", "aria-label": "View" }, graphViewNames(graphUi.workspace).map((v) =>
    el("button", { type: "button", text: GRAPH_VIEW_LABEL[v], "aria-pressed": String(v === view), onclick: () => { graphPopClose(); graphSwitch(v); } })));
  const scope = [];
  const crumb = () => el("span", { class: "graph-crumb", "aria-hidden": "true", text: "›" });
  if (view === "repos") {
    scope.push(repoPickerNode());
  } else if (view === "domain") {
    if (graphUi.served.length > 1) scope.push(domainRepoPicker(), crumb());
    scope.push(entityPicker(), whyToggle());
  } else {
    if (graphUi.served.length > 1) {
      scope.push(pickerNode({ label: "Repository", groups: [{ label: "Repositories", rows: graphUi.served.map((s) => ({ id: s.id, label: s.name })) }],
        selected: (graphUi.served.find((s) => s.id === graphUi.repo) || {}).name || "", onPick: (row) => graphSetRepo(row.id), onSearch: () => {} }));
    }
    if (GRAPH_LISTS[view]) {
      if (scope.length) scope.push(crumb());
      scope.push(...targetPicker());
    }
    if (view === "trace") {
      if (scope.length) scope.push(crumb());
      scope.push(pickerNode({ label: "Trace", groups: [], selected: graphUi.search, onPick: () => {}, onSearch: (text) => graphSearch(text) }));
    }
  }
  bar.replaceChildren(views, ...(scope.length ? [el("div", { class: "graph-scope" }, scope)] : []));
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
  graphUi.expand = [];
  renderGraphBar();
  loadGraph();
}

// A Directory row: the directories held open start over, with the picked one (a directory row) the first.
function graphSetTarget(id) {
  graphUi.target = id;
  graphUi.search = "";
  graphUi.expand = [];
  renderGraphBar();
  return loadGraph();
}

// An Entity row draws its own repository's domain, through that repository's scoped route.
function graphSetEntity(row) {
  graphUi.target = row.id;
  if (row.repo) graphUi.repo = row.repo;
  graphUi.search = "";
  renderGraphBar();
  return loadGraph();
}

function graphSetRepo(id) {
  graphUi.repo = id;
  graphUi.target = "";
  graphUi.search = "";
  graphUi.lists = {};
  graphUi.expand = [];
  graphUi.domainRepos = [];
  renderGraphBar();
  return loadGraph();
}

// "Search the whole index for …": the text goes to /api/graph as the target, as it always did. It is not a value a list
// holds, so it skips the lists and the URL.
function graphSearch(text) {
  graphUi.search = String(text || "").trim();
  graphUi.target = "";
  graphUi.expand = [];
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
  const graph = { view: graphUi.view, repos: graphUi.repos, repo: graphUi.repo || "", target: graphUi.target, cluster: graphUi.cluster, why: graphUi.why };
  history.replaceState(null, "", routeHash({ view: "graph", graph: graph }));
}

// What each view says before it has something to draw.
const GRAPH_PROMPT = {
  module: "Choose a directory to draw.", "flow-out": "Choose an entry point to follow.", "flow-in": "Choose a target to find what reaches it.",
  domain: "Choose an entity to draw, or one repository for all of its entities.",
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

// The Domain view's entity list: each chosen repository's `list=entities` answer through its own scoped route, merged. One
// that cannot be read is left out.
async function loadEntities() {
  const answers = await Promise.all(domainChosen().map(async (id) => {
    try {
      return { repo: id, body: await api(graphChoicesPath("entities"), undefined, id) };
    } catch (err) {
      return { repo: id, body: null };
    }
  }));
  return entityMerge(answers);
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
      query = graphApiQuery({ view: view, target: graphUi.search, cluster: graphUi.cluster, expand: graphUi.expand });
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
        const body = view === "domain" ? await loadEntities() : await ask(graphChoicesPath(name, graphUi.repo));
        if (!live()) return;
        graphUi.lists[name] = body;
        if (name === "entries" && !pickerFacets("entries", body.groups || []).families.includes(graphUi.entryFacets.family)) graphUi.entryFacets.family = "";
      }
      const kept = graphKeep({ view: view, repos: graphUi.repos, repo: graphUi.repo, target: graphUi.target, cluster: graphUi.cluster }, graphUi.lists, graphUi.served);
      graphUi.repos = kept.repos;
      graphUi.target = kept.target;
      graphUi.cluster = kept.cluster;
      if (view === "domain") {
        const groups = (graphUi.lists.entities || {}).groups || [];
        const owner = entityRowsOf(groups).find((r) => r.id === kept.target);
        if (owner && owner.repo) graphUi.repo = owner.repo;  // an entity is drawn through its own repository
        query = !kept.target && domainChosen().length !== 1 ? null : domainQuery({ target: kept.target, why: graphUi.why }, groups);
      } else if (view === "module") {
        graphUi.expand = moduleOpen(kept.target, graphUi.expand);
        query = moduleQuery({ dir: kept.target, expand: graphUi.expand, cluster: kept.cluster });
      } else {
        query = graphApiQuery(kept);
      }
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
  graphUi.why = graph.why === true;
  graphUi.domainRepos = [];
  graphUi.expand = [];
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
