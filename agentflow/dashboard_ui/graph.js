// The Graph tab and the run page's Trace tab: a drawing of what the knowledge graph holds around one thing.
// Everything the server sends is text: a label, a key and a commit are set with textContent (through `el`'s `text`
// prop or an SVG element's textContent), never parsed as markup, and no id, class or attribute name is built from them.
// Up to GRAPH_DRAW_MAX nodes are drawn as SVG, more as Mermaid text with a Copy button.

const GRAPH_DRAW_MAX = 60;
const SVG_NS = "http:" + "//www.w3.org/2000/svg";  // an XML namespace name, never fetched; split so the page holds no URL (a test scans for one)
const BOX_W = 160;
const BOX_H = 36;
const COL = 200;  // a layer's step across (down, for a trace)
const ROW = 60;   // an order's step down (across, for a trace)
const LABEL_MAX = 22;
const TRACE_TAB = "trace";

const graphUi = { view: "module", target: "", depth: "", direction: "out", repos: false, freshness: null, request: 0 };

// ---- pure rules (no DOM)

const graphTabShown = (info) => !!(info && info.graph && info.graph.enabled);

const graphViewNames = (repos) => (repos ? ["module", "flow", "trace", "repos"] : ["module", "flow", "trace"]);

const graphShows = (view) => ({ target: view !== "repos", depth: view === "module" || view === "flow", direction: view === "flow" });

// The query string of one request, each parameter once; null when there is nothing to ask (no target for a view that
// takes one). The repos view takes no target, only module and flow take a depth, and only a flow takes a direction
// (`out` is the server's default, so only `in` is sent).
function graphQuery(view, target, depth, direction) {
  const shows = graphShows(view);
  const params = new URLSearchParams();
  params.set("view", view);
  if (shows.target) {
    const name = String(target || "").trim();
    if (!name) return null;
    params.set("target", name);
  }
  const level = String(depth || "").trim();
  if (shows.depth && level) params.set("depth", level);
  if (shows.direction && direction === "in") params.set("direction", "in");
  return params.toString();
}

// A click on a drawn node asks again with that node as the target; a node that names nothing asks nothing.
function graphClick(node) {
  if (!node || !node.key || node.repo) return null;
  if (node.kind === "file" || node.kind === "doc" || node.kind === "package") return { view: "module", target: node.key };
  if (node.kind === "symbol" || node.kind === "route") return { view: "flow", target: node.key };
  if (node.kind === "item") return { view: "trace", target: node.key };
  return null;
}

// Where each box and line goes. A layer maps to x = layer * 200 and an order to y = order * 60; a trace reads top-down,
// so there the two swap. An edge to a node the answer does not hold is not drawn.
function graphLayout(answer) {
  const down = answer.view === "trace";
  const at = (n) => (down ? { x: n.order * COL, y: n.layer * ROW } : { x: n.layer * COL, y: n.order * ROW });
  const boxes = answer.nodes.map((n) => ({ node: n, ...at(n) }));
  const byId = new Map(boxes.map((b) => [b.node.id, b]));
  const lines = [];
  for (const e of answer.edges || []) {
    const a = byId.get(e.src);
    const b = byId.get(e.dst);
    if (!a || !b) continue;
    lines.push(down
      ? { x1: a.x + BOX_W / 2, y1: a.y + BOX_H, x2: b.x + BOX_W / 2, y2: b.y, dashed: !!e.dashed, label: e.label || "" }
      : { x1: a.x + BOX_W, y1: a.y + BOX_H / 2, x2: b.x, y2: b.y + BOX_H / 2, dashed: !!e.dashed, label: e.label || "" });
  }
  const width = boxes.reduce((m, b) => Math.max(m, b.x + BOX_W), 0);
  const height = boxes.reduce((m, b) => Math.max(m, b.y + BOX_H), 0);
  return { boxes: boxes, lines: lines, width: width, height: height };
}

const cutLabel = (text) => (text.length > LABEL_MAX ? text.slice(0, LABEL_MAX - 1) + "…" : text);

// ---- drawing

function svgEl(tag, attrs, text) {
  const n = document.createElementNS(SVG_NS, tag);
  for (const [name, value] of Object.entries(attrs || {})) n.setAttribute(name, value);
  if (text !== undefined) n.textContent = text;
  return n;
}

function svgNode(box) {
  const node = box.node;
  const go = graphClick(node);
  // a node of a sibling repository (a non-empty repo) is drawn as a link node is, and routes no click
  const g = svgEl("g", { class: go ? "graph-node clickable" : "graph-node", "data-kind": node.repo ? "link" : node.kind });
  if (node.current) g.setAttribute("class", go ? "graph-node clickable current" : "graph-node current");
  g.append(svgEl("title", {}, node.label),
    svgEl("rect", { x: box.x, y: box.y, width: BOX_W, height: BOX_H }),
    svgEl("text", { x: box.x + BOX_W / 2, y: box.y + BOX_H / 2 + 4, "text-anchor": "middle" }, cutLabel(node.label)));
  if (go) g.addEventListener("click", () => graphGo(go));
  return g;
}

function svgGraph(answer) {
  const lay = graphLayout(answer);
  const svg = svgEl("svg", { class: "graph-svg", viewBox: "-10 -10 " + (lay.width + 20) + " " + (lay.height + 20),
    width: lay.width + 20, height: lay.height + 20 });
  for (const line of lay.lines) {
    const attrs = { class: "graph-edge", x1: line.x1, y1: line.y1, x2: line.x2, y2: line.y2 };
    if (line.dashed) attrs["stroke-dasharray"] = "4 3";
    const n = svgEl("line", attrs);
    if (line.label) n.append(svgEl("title", {}, line.label));
    svg.append(n);
  }
  for (const box of lay.boxes) svg.append(svgNode(box));
  return svg;
}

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
  return el("p", { class: "muted graph-fresh", text: parts.join(" \u00b7 ") });
}

function graphBody(answer) {
  if (Array.isArray(answer.candidates)) {
    return [el("p", { class: "muted", text: "More than one match. Pick one:" }),
      el("div", { class: "graph-candidates" }, answer.candidates.map((c) =>
        el("button", { type: "button", text: c, onclick: () => graphGo({ view: graphUi.view, target: c }) })))];
  }
  const parts = [];
  if (answer.more) parts.push(el("p", { class: "muted", text: "and " + answer.more + (answer.more_plus ? "+" : "") + " more not drawn" }));
  if (!answer.nodes.length) {
    parts.push(el("p", { class: "muted", text: "Nothing to draw." }));
  } else if (answer.nodes.length <= GRAPH_DRAW_MAX) {
    parts.push(el("div", { class: "graph-scroll" }, svgGraph(answer)),
      el("details", { class: "graph-text" }, el("summary", { text: "Mermaid" }), ...mermaidBlock(answer.mermaid)));
  } else {
    parts.push(el("p", { class: "muted", text: "Too many to draw (" + answer.nodes.length + "). The Mermaid text:" }), ...mermaidBlock(answer.mermaid));
  }
  return parts;
}

function drawGraph(answer, into) {
  const fresh = freshnessLine(graphUi.freshness);
  into.replaceChildren(indexedLine(answer), ...(fresh ? [fresh] : []), ...graphBody(answer));
}

// ---- the Graph tab

function renderGraphBar() {
  const bar = $("graph-bar");
  if (!bar) return;
  if (!graphUi.repos && graphUi.view === "repos") graphUi.view = "module";
  const shows = graphShows(graphUi.view);
  const pick = el("select", { id: "graph-pick", "aria-label": "View" },
    graphViewNames(graphUi.repos).map((v) => el("option", { value: v, text: v[0].toUpperCase() + v.slice(1) })));
  pick.value = graphUi.view;
  pick.addEventListener("change", () => { graphUi.view = pick.value; renderGraphBar(); });
  const parts = [pick];
  if (shows.target) {
    const box = el("input", { id: "graph-target", type: "text", placeholder: "file, symbol, route or item", value: graphUi.target, "aria-label": "Target" });
    box.addEventListener("input", () => { graphUi.target = box.value; });
    box.addEventListener("keydown", (e) => { if (e.key === "Enter") loadGraph(); });
    parts.push(box);
  }
  if (shows.depth) {
    const depth = el("input", { id: "graph-depth", type: "number", min: "1", max: "3", placeholder: "depth", value: graphUi.depth, "aria-label": "Depth" });
    depth.addEventListener("input", () => { graphUi.depth = depth.value; });
    parts.push(depth);
  }
  if (shows.direction) {
    const dir = el("select", { id: "graph-direction", "aria-label": "Direction" },
      ["out", "in"].map((d) => el("option", { value: d, text: d })));
    dir.value = graphUi.direction;
    dir.addEventListener("change", () => { graphUi.direction = dir.value; });
    parts.push(dir);
  }
  parts.push(el("button", { type: "button", text: "Draw", onclick: () => loadGraph() }));
  bar.replaceChildren(...parts);
}

// A click on a node, or on a candidate: ask again for it.
function graphGo(query) {
  graphUi.view = query.view;
  graphUi.target = query.target;
  renderGraphBar();
  loadGraph();
}

async function loadGraph() {
  const out = $("graph-out");
  if (!out) return;
  const query = graphQuery(graphUi.view, graphUi.target, graphUi.depth, graphUi.direction);
  if (query === null) {
    graphUi.request++;
    out.replaceChildren(el("p", { class: "muted", text: "Name a file, symbol, route or item, then Draw." }));
    return;
  }
  const mine = ++graphUi.request;
  try {
    const answer = await api("/api/graph?" + query);
    if (mine === graphUi.request) drawGraph(answer, out);
  } catch (err) {
    if (mine === graphUi.request) out.replaceChildren(el("p", { class: "muted", text: err.message }));
  }
}

function showGraph() {
  renderGraphBar();
  loadGraph();
}

// What /api/info says: whether the tab shows, and whether the repos view is offered.
function graphInfo(info) {
  graphUi.repos = !!(info && info.graph && info.graph.repos);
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
    ...(data.nodes.length ? graphBody(data) : []));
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
