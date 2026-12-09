// The map component (K9v): one drawing of a /api/graph answer for every view of the Graph and Trace tabs.
// Nodes are circles coloured by kind (or by repository, directory or cluster), edges are bundled to one line per pair
// with a chip for each label, and the layout is a deterministic force simulation that runs a fixed number of steps
// before the first paint: no random source and no clock. Positions never touch the server.
// Everything the server sends is text: a label, a key or a chip is set with textContent, no attribute name is built
// from it (every setAttribute call here names its attribute with a literal), and a class value is picked from a fixed
// list by index. A test scans this file for markup writes.

const MAP_NODE_LIMIT = 300;
const LAYOUT_STEPS = 200;
const SEPARATE_PASSES = 100;
const RADII = [8, 12, 16];
const REPO_R_MIN = 10;       // a repo node's radius runs from REPO_R_MIN to REPO_R_MAX with its file count
const REPO_R_MAX = 22;
const LABEL_LINE = 12;       // one label line's height
const CHIP_TRIES = 8;        // how many chip heights a chip column may move off the line's middle to clear a circle
const LABEL_CUT = 32;
const HUB_MIN = 5;
const MERGE_REFUSED = "Expanding this node would draw more than 300 nodes. Open its own view instead.";

// The force layout. Each force has its own coefficient; STEP_MAX caps one step's move and DAMPING shrinks the speed.
const REPULSION = 1800;      // two nodes push apart by REPULSION / distance^2
const REPULSION_FLOOR = 25;  // the smallest squared distance a push is computed for
const REPULSION_RANGE2 = 500 * 500;  // two nodes farther apart than 500 do not push
const SPRING = 0.015;        // an edge pulls its ends toward SPRING_LENGTH
const SPRING_LENGTH = 150;
const COLLISION = 0.6;       // the share of an overlap that a step pushes out
const CENTRE_PULL = 0.003;   // toward (0, 0)
const CLUSTER_PULL = 0.012;  // toward the mean seed of the node's cluster
const DAMPING = 0.8;
const STEP_MAX = 20;
const SEPARATE_GAP = 2;      // the margin the final passes leave between two circles
const GOLDEN_ANGLE = 2.399963;  // gives two nodes on one point a direction to part in, with no random source
const SETTLE_STEPS = 60;     // the steps the rest take to settle around a node that was dragged

const LAYER_X = 260;         // a layer's step across (down, for a trace)
const LAYER_Y = 70;          // an order's step down (across, for a trace)

// The drawing: a fixed viewport, and the zoom limits.
const MAP_W = 1000;
const MAP_H = 640;
const ZOOM_MIN = 0.1;
const ZOOM_MAX = 8;
const ZOOM_STEP = 1.2;
const FIT_PAD = 60;
const FIT_ZOOM_MAX = 1.25;   // Fit never zooms a small map in past this, so its labels stay the size of the page's text
const CHIPS_QUIET = 12;      // past this many drawn lines, a line's chips show only while one of its ends is hovered or chosen
const HULL_PAD = 26;
const CHIP_H = 14;
const CHIP_CHAR = 6.2;
const MAP_NS = "http:" + "//www.w3.org/2000/svg";  // an XML namespace name, never fetched; split so the page holds no URL

// Colours: one class per kind in this list, and a 12-class palette for the other "Colour by" modes (graph-c0 ... graph-c11).
const KIND_ORDER = ["file", "symbol", "doc", "package", "route", "item", "repo", "link", "screen", "decision", "run", "lesson"];
const MAP_CLASSES = ["graph-c0", "graph-c1", "graph-c2", "graph-c3", "graph-c4", "graph-c5", "graph-c6", "graph-c7", "graph-c8", "graph-c9",
  "graph-c10", "graph-c11"];
const MAP_NO_COLOUR = "graph-c-none";

// The workspace map's tables (K9v, issue 148). Each is a fixed list the page trusts instead of the answer's words.
const GRAIN_NAMES = ["grpc", "http", "message", "module", "package", "proto"];  // graph_links.GRAINS, in name order
const ROLE_ORDER = ["service", "web", "library", "contracts", "deploy"];         // graph_choices.ROLES, same order
const NO_ROLE = "no role";
const LANG_BADGES = { "csharp": "C#", "typescript": "TS", "tsx": "TS", "javascript": "JS", "python": "Py", "go": "Go", "java": "Jv" };

const mapOwn = (obj, name) => Object.prototype.hasOwnProperty.call(obj, name);

// ---- pure rules (no DOM)

// The text of an edge's chip: its per-grain distinct counts as "<name> ×<n>" joined by " · " (the table's order, only
// positive integers), else the server's label.
function edgeChipText(edge) {
  const e = edge || {};
  const g = e.grains;
  if (g && typeof g === "object" && !Array.isArray(g)) {
    const parts = [];
    for (const name of GRAIN_NAMES) {
      if (mapOwn(g, name) && Number.isInteger(g[name]) && g[name] > 0) parts.push(name + " ×" + String(g[name]));
    }
    if (parts.length) return parts.join(" · ");
  }
  return String(e.label || "");
}

// A repository's role: one of ROLE_ORDER, else NO_ROLE.
function roleKey(node) {
  const attrs = (node && node.attrs) || {};
  const role = mapOwn(attrs, "role") ? attrs.role : "";
  return typeof role === "string" && ROLE_ORDER.includes(role) ? role : NO_ROLE;
}

// The two characters drawn in a repository's circle: its language's entry in LANG_BADGES, else "".
function repoBadge(node) {
  if (!node || node.kind !== "repo") return "";
  const lang = node.attrs ? node.attrs.language : "";
  return typeof lang === "string" && mapOwn(LANG_BADGES, lang) ? LANG_BADGES[lang] : "";
}

// A repository of the opened workspace: a repo node that is not a sibling's (a sibling's carries a `repo` field).
const ownRepo = (nd) => nd.kind === "repo" && !nd.repo;

function radiusFor(degree) {
  const d = Number(degree) || 0;
  return d >= 7 ? RADII[2] : d >= 3 ? RADII[1] : RADII[0];
}

// A node's drawn radius: a repo node by how many files it holds (log scale, 10 to 22), a domain entity (a node with a
// `source`) by how many places use it, any other node by its degree.
function nodeRadius(node) {
  const files = node && node.kind === "repo" && node.attrs ? Number(node.attrs.files) || 0 : 0;
  if (files > 0) return Math.min(REPO_R_MAX, REPO_R_MIN + Math.round(Math.log10(files + 1) * 3));
  if (node && typeof node.source === "string" && node.source !== "") return radiusFor(node.uses);
  return radiusFor(node ? node.degree : 0);
}

// A domain entity's usage line under its label: "used in 1 place", "used in N places", "" for none or a bad value.
function usesLine(node) {
  const n = node ? node.uses : 0;
  if (n === 1) return "used in 1 place";
  return Number.isInteger(n) && n >= 2 ? "used in " + n + " places" : "";
}

// The label cut to LABEL_CUT characters, then split at most once, at the space nearest the middle; a label with no space
// is split after the "." or "/" (or "_") nearest the middle.
function wrapLabel(text) {
  let s = String(text);
  if (s.length > LABEL_CUT) s = s.slice(0, LABEL_CUT - 1) + "…";
  const middle = s.length / 2;
  let best = -1;
  for (let i = 0; i < s.length; i++) {
    if (s[i] === " " && (best < 0 || Math.abs(i - middle) < Math.abs(best - middle))) best = i;
  }
  if (best >= 0) return [s.slice(0, best), s.slice(best + 1)];
  for (let i = 0; i < s.length - 1; i++) {
    if (".:/_-".includes(s[i]) && (best < 0 || Math.abs(i - middle) < Math.abs(best - middle))) best = i;
  }
  return best < 0 ? [s] : [s.slice(0, best + 1), s.slice(best + 1)];
}

// The box a node occupies, relative to its centre: the circle and the label under it. {x, y, w, h}.
function labelBox(node) {
  const lines = wrapLabel(mapLabel(node));
  const r = nodeRadius(node);
  const uses = usesLine(node);
  const text = lines.reduce((m, l) => Math.max(m, l.length), uses.length) * CHIP_CHAR;
  const w = Math.max(2 * r, text);
  return { x: -w / 2, y: -r, w: w, h: 2 * r + 2 + (lines.length + (uses ? 1 : 0)) * LABEL_LINE };
}

const rectsMeet = (a, b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

function rectMeetsCircle(rect, cx, cy, r) {
  const nx = Math.max(rect.x, Math.min(cx, rect.x + rect.w));
  const ny = Math.max(rect.y, Math.min(cy, rect.y + rect.h));
  return (nx - cx) * (nx - cx) + (ny - cy) * (ny - cy) < r * r;
}

// Where a line's chips go. `labels` are the chip texts, stacked as one column of CHIP_H rows around the anchor; the
// anchor starts at the middle of the free stretch between the two circles and moves along the line, then across it, until
// no chip meets either circle or an `obstacles` rect (absolute). Returns {x, y, rects} with the rects absolute; no
// random source, so one input gives one answer. Returns null when no spot is clear: the caller hides that chip until hover.
function chipPlacement(labels, pa, pb, ra, rb, obstacles = []) {
  const dx = pb[0] - pa[0];
  const dy = pb[1] - pa[1];
  const d = Math.sqrt(dx * dx + dy * dy) || 1;
  const ux = dx / d;
  const uy = dy / d;
  const mid = (ra + (d - rb)) / 2;
  const widths = labels.map((t) => String(t).length * CHIP_CHAR + 8);
  const rectsAt = (ax, ay) => labels.map((t, i) => ({ x: ax - widths[i] / 2, y: ay + (i - labels.length / 2) * CHIP_H, w: widths[i], h: CHIP_H }));
  const clear = (rects) => rects.every((r) => !rectMeetsCircle(r, pa[0], pa[1], ra) && !rectMeetsCircle(r, pb[0], pb[1], rb)
    && !obstacles.some((o) => rectsMeet(r, o)));
  for (let k = 0; k <= CHIP_TRIES; k++) {
    for (const side of k === 0 ? [0] : [1, -1]) {
      for (const along of [0, 1, -1]) {
        const off = k * CHIP_H * side;
        const t = mid + along * k * CHIP_H;
        const ax = pa[0] + ux * t - uy * off;
        const ay = pa[1] + uy * t + ux * off;
        const rects = rectsAt(ax, ay);
        if (clear(rects)) return { x: ax, y: ay, rects: rects };
      }
    }
  }
  return null;
}

// The text a node is drawn with: the server's label without the kind it starts with ("repo web" is drawn "web").
function mapLabel(node) {
  const label = node && node.label !== null && node.label !== undefined ? String(node.label) : "";
  const kind = node && node.kind ? String(node.kind) : "";
  return kind && label.startsWith(kind + " ") ? label.slice(kind.length + 1) : label;
}

const mapNum = (v, fallback) => (Number.isFinite(v) ? v : fallback);
const mapPoint = (p) => (Array.isArray(p) && Number.isFinite(p[0]) && Number.isFinite(p[1]) ? [p[0], p[1]] : null);

// The direction two nodes on one point part in: a fixed function of their indexes.
function mapPairAngle(i, j) {
  return (i * 31 + j + 1) * GOLDEN_ANGLE;
}

// The force layout. A node starts at start[id], else at its seed. Pinned ids never move. The result is
// {id: [x, y]}. It reads no random source and no clock, so one answer gives one picture.
function mapLayout(answer, steps, start = {}, pinned = []) {
  // Local copies: the loops below call these millions of times, and a global lookup can be slow (a vm context).
  const { sqrt, cos, sin } = Math;
  const nodes = answer.nodes || [];
  const n = nodes.length;
  const at = new Map(nodes.map((nd, i) => [nd.id, i]));
  const fixed = nodes.map((nd) => pinned.includes(nd.id));
  const radius = Float64Array.from(nodes, (nd) => nodeRadius(nd));
  const boxes = nodes.map((nd) => labelBox(nd));
  const x = new Float64Array(n);
  const y = new Float64Array(n);
  const vx = new Float64Array(n);
  const vy = new Float64Array(n);
  const sums = new Map();
  nodes.forEach((nd, i) => {
    const from = mapPoint(start[nd.id]) || mapPoint(nd.seed) || [0, 0];
    x[i] = from[0];
    y[i] = from[1];
    const seed = mapPoint(nd.seed) || [0, 0];
    if (nd.cluster) {
      const s = sums.get(nd.cluster) || { x: 0, y: 0, n: 0 };
      s.x += seed[0];
      s.y += seed[1];
      s.n += 1;
      sums.set(nd.cluster, s);
    }
  });
  const centre = nodes.map((nd) => {
    const s = nd.cluster ? sums.get(nd.cluster) : null;
    return s ? [s.x / s.n, s.y / s.n] : null;
  });
  const links = [];
  for (const e of answer.edges || []) {
    const a = at.get(e.src);
    const b = at.get(e.dst);
    if (a !== undefined && b !== undefined && a !== b) links.push([a, b]);
  }
  const fx = new Float64Array(n);
  const fy = new Float64Array(n);
  for (let step = 0; step < steps; step++) {
    fx.fill(0);
    fy.fill(0);
    for (let i = 0; i < n; i++) {
      const xi = x[i];
      const yi = y[i];
      const ri = radius[i] + SEPARATE_GAP;
      let fxi = 0;
      let fyi = 0;
      for (let j = i + 1; j < n; j++) {
        let dx = xi - x[j];
        let dy = yi - y[j];
        let d2 = dx * dx + dy * dy;
        if (d2 > REPULSION_RANGE2) continue;  // too far to matter: skips the square root for most pairs
        if (d2 < 1e-9) {
          dx = cos(mapPairAngle(i, j));
          dy = sin(mapPairAngle(i, j));
          d2 = 1;
        }
        const d = sqrt(d2);
        let push = REPULSION / (d2 > REPULSION_FLOOR ? d2 : REPULSION_FLOOR);
        const overlap = ri + radius[j] - d;
        if (overlap > 0) push += COLLISION * overlap;
        const gx = (push * dx) / d;
        const gy = (push * dy) / d;
        fxi += gx;
        fyi += gy;
        fx[j] -= gx;
        fy[j] -= gy;
      }
      fx[i] += fxi;
      fy[i] += fyi;
    }
    for (const [a, b] of links) {
      const dx = x[b] - x[a];
      const dy = y[b] - y[a];
      const d = sqrt(dx * dx + dy * dy) || 1;
      const pull = SPRING * (d - SPRING_LENGTH);
      fx[a] += (pull * dx) / d;
      fy[a] += (pull * dy) / d;
      fx[b] -= (pull * dx) / d;
      fy[b] -= (pull * dy) / d;
    }
    for (let i = 0; i < n; i++) {
      fx[i] -= CENTRE_PULL * x[i];
      fy[i] -= CENTRE_PULL * y[i];
      if (centre[i]) {
        fx[i] += CLUSTER_PULL * (centre[i][0] - x[i]);
        fy[i] += CLUSTER_PULL * (centre[i][1] - y[i]);
      }
      if (fixed[i]) continue;
      vx[i] = (vx[i] + fx[i]) * DAMPING;
      vy[i] = (vy[i] + fy[i]) * DAMPING;
      const speed = sqrt(vx[i] * vx[i] + vy[i] * vy[i]);
      if (speed > STEP_MAX) {
        vx[i] = (vx[i] * STEP_MAX) / speed;
        vy[i] = (vy[i] * STEP_MAX) / speed;
      }
      x[i] += vx[i];
      y[i] += vy[i];
    }
  }
  for (let pass = 0; pass < SEPARATE_PASSES; pass++) {
    let moved = false;
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        if (fixed[i] && fixed[j]) continue;
        const dx = x[i] - x[j];
        const dy = y[i] - y[j];
        const d = sqrt(dx * dx + dy * dy);
        const least = radius[i] + radius[j] + SEPARATE_GAP;
        if (d >= least) continue;
        const same = d < 1e-9;  // on one point: part along a fixed direction
        const ux = same ? cos(mapPairAngle(i, j)) : dx / d;
        const uy = same ? sin(mapPairAngle(i, j)) : dy / d;
        const shift = (least - (same ? 0 : d)) / (fixed[i] || fixed[j] ? 1 : 2);
        if (!fixed[i]) {
          x[i] += ux * shift;
          y[i] += uy * shift;
        }
        if (!fixed[j]) {
          x[j] -= ux * shift;
          y[j] -= uy * shift;
        }
        moved = true;
      }
    }
    if (!moved) break;
  }
  // Then the label boxes: two nodes whose circle-and-label boxes meet part along the axis they overlap least on. The boxes
  // go into flat arrays (half width, x of the centre, top, bottom) and the comparisons are inline, for the same reason as above.
  const halfW = Float64Array.from(boxes, (b) => b.w / 2);
  const midX = Float64Array.from(boxes, (b) => b.x + b.w / 2);
  const topY = Float64Array.from(boxes, (b) => b.y);
  const bottomY = Float64Array.from(boxes, (b) => b.y + b.h);
  for (let pass = 0; pass < SEPARATE_PASSES; pass++) {
    let moved = false;
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        if (fixed[i] && fixed[j]) continue;
        const across = x[i] - x[j] + midX[i] - midX[j];
        const ox = halfW[i] + halfW[j] + SEPARATE_GAP - (across < 0 ? -across : across);
        if (ox <= 0) continue;
        const ti = y[i] + topY[i];
        const tj = y[j] + topY[j];
        const bi = y[i] + bottomY[i];
        const bj = y[j] + bottomY[j];
        const oy = (bi < bj ? bi : bj) - (ti > tj ? ti : tj) + SEPARATE_GAP;
        if (ox <= 0 || oy <= 0) continue;
        const share = fixed[i] || fixed[j] ? 1 : 0.5;
        if (ox < oy) {
          const dir = x[i] === x[j] ? (i % 2 ? 1 : -1) : x[i] > x[j] ? 1 : -1;
          if (!fixed[i]) x[i] += dir * ox * share;
          if (!fixed[j]) x[j] -= dir * ox * share;
        } else {
          const dir = y[i] === y[j] ? (i % 2 ? 1 : -1) : y[i] > y[j] ? 1 : -1;
          if (!fixed[i]) y[i] += dir * oy * share;
          if (!fixed[j]) y[j] -= dir * oy * share;
        }
        moved = true;
      }
    }
    if (!moved) break;
  }
  const out = {};
  nodes.forEach((nd, i) => { out[nd.id] = [x[i], y[i]]; });
  return out;
}

// A layer maps to x = layer * 200 and an order to y = order * 60; a trace reads top-down, so there the two swap.
function layeredPositions(answer) {
  const down = answer.view === "trace";
  const out = {};
  for (const nd of answer.nodes || []) {
    out[nd.id] = down ? [mapNum(nd.order, 0) * LAYER_X, mapNum(nd.layer, 0) * LAYER_Y]
      : [mapNum(nd.layer, 0) * LAYER_X, mapNum(nd.order, 0) * LAYER_Y];
  }
  return out;
}

const bundleWidth = (count) => (count >= 20 ? 5 : count >= 5 ? 3.5 : count >= 2 ? 2.5 : 1.5);

const mapBefore = (a, b) => (a < b ? -1 : a > b ? 1 : 0);

// One entry per unordered pair of nodes (a < b by id): every edge between them is a chip, in (kind, label) order.
function bundleEdges(edges) {
  const pairs = new Map();
  for (const e of edges || []) {
    if (e.src === e.dst) continue;
    const a = e.src < e.dst ? e.src : e.dst;
    const b = e.src < e.dst ? e.dst : e.src;
    const key = a + "\u0000" + b;
    if (!pairs.has(key)) pairs.set(key, { a: a, b: b, chips: [], count: 0, width: 0, dashed: true });
    const p = pairs.get(key);
    const count = e.count || 1;
    const chip = { src: e.src, dst: e.dst, kind: e.kind, label: edgeChipText(e), count: count, dashed: !!e.dashed };
    if (e.proposed && e.proposal) chip.edge = e; // a proposed edge's chip can be clicked: its proposal shows in the panel
    p.chips.push(chip);
    p.count += count;
    if (!e.dashed) p.dashed = false;
  }
  const out = [...pairs.values()];
  for (const p of out) {
    p.chips.sort((u, v) => mapBefore(u.kind, v.kind) || mapBefore(u.label, v.label));
    p.width = bundleWidth(p.count);
  }
  return out;
}

// The node and the far ends of its edges, in node order.
function neighbourhood(answer, id) {
  const near = new Set([id]);
  for (const e of answer.edges || []) {
    if (e.src === id) near.add(e.dst);
    if (e.dst === id) near.add(e.src);
  }
  return (answer.nodes || []).filter((nd) => near.has(nd.id)).map((nd) => nd.id);
}

// Nodes of a degree at least HUB_MIN and the 95th percentile (nearest rank).
function hubIds(answer) {
  const nodes = answer.nodes || [];
  if (!nodes.length) return [];
  const sorted = nodes.map((nd) => nd.degree || 0).sort((p, q) => p - q);
  const edge = Math.max(HUB_MIN, sorted[Math.ceil(0.95 * sorted.length) - 1]);
  return nodes.filter((nd) => (nd.degree || 0) >= edge).map((nd) => nd.id);
}

function cycleIds(answer) {
  const ends = new Set();
  for (const e of answer.edges || []) {
    if (e.cycle) {
      ends.add(e.src);
      ends.add(e.dst);
    }
  }
  return (answer.nodes || []).filter((nd) => ends.has(nd.id)).map((nd) => nd.id);
}

const orphanIds = (answer) => (answer.nodes || []).filter((nd) => !nd.degree).map((nd) => nd.id);

// What "Colour by" groups a node under: its kind, its repository (a repo node's id, a link node's provider), its
// cluster, or its source (what the domain view read it from). An empty string means the node has none. A node of a sibling repository (a non-empty `repo`, K9d) is
// coloured as a link node is, and by that repository.
function colourKey(node, mode) {
  const attrs = node.attrs || {};
  if (mode === "repository") {
    if (node.repo) return String(node.repo);
    return node.kind === "repo" ? String(attrs.id || "") : node.kind === "link" ? String(attrs.provider || "") : "";
  }
  if (mode === "directory" || mode === "cluster") return node.cluster || "";
  if (mode === "source") return node.source === null || node.source === undefined ? "" : String(node.source);  // orm, schema or state
  if (mode === "language") return node.kind === "repo" ? String(attrs.language || "") : "";
  if (mode === "pack") return node.kind === "repo" ? (attrs.has_pack ? "pack" : "no pack") : "";
  if (mode === "indexed") return node.kind === "repo" ? String(attrs.indexed_on || "") : "";
  return node.repo ? "link" : ownRepo(node) ? roleKey(node) : node.kind;
}

// The node ids of each "Colour by" group, in node order; the key "" holds the nodes the mode gives no colour.
function colourSets(nodes, mode) {
  const sets = {};
  for (const nd of nodes || []) {
    const k = colourKey(nd, mode);
    if (!Object.prototype.hasOwnProperty.call(sets, k)) sets[k] = [];
    sets[k].push(nd.id);
  }
  return sets;
}

function visibleIds(answer, hiddenKinds) {
  const hidden = new Set(hiddenKinds || []);
  return (answer.nodes || []).filter((nd) => !hidden.has(nd.kind) && !(ownRepo(nd) && hidden.has(roleKey(nd)))).map((nd) => nd.id);
}

function searchHits(answer, text) {
  const needle = String(text || "").toLowerCase();
  if (!needle) return [];
  return (answer.nodes || []).filter((nd) => String(nd.label).toLowerCase().includes(needle)).map((nd) => nd.id);
}

const mapMatchKey = (nd) => (nd.key ? "k\u0000" + nd.key : "l\u0000" + nd.kind + "\u0000" + nd.label);

// Add the nodes `extra` (an expansion's answer) brings to `old`, matching by key, or by kind and label when there is
// no key. Old ids and positions are kept (and pinned); a new node starts at the expanded node's position plus the
// offset its seed has from the expanded node's seed in `extra`. Null when the result would pass MAP_NODE_LIMIT.
function mergeAnswer(old, extra, positions, expandedId) {
  const used = new Set(old.nodes.map((nd) => nd.id));
  const byMatch = new Map(old.nodes.map((nd) => [mapMatchKey(nd), nd.id]));
  const fresh = new Set();
  for (const nd of extra.nodes) if (!byMatch.has(mapMatchKey(nd))) fresh.add(mapMatchKey(nd));
  if (old.nodes.length + fresh.size > MAP_NODE_LIMIT) return null;
  const expanded = old.nodes.find((nd) => nd.id === expandedId);
  const twin = expanded ? extra.nodes.find((nd) => mapMatchKey(nd) === mapMatchKey(expanded)) : null;
  const anchor = mapPoint(positions[expandedId]) || [0, 0];
  const anchorSeed = (twin && mapPoint(twin.seed)) || [0, 0];
  const nodes = old.nodes.slice();
  const remap = new Map();
  const start = {};
  const clusters = (old.clusters || []).slice();
  const clusterOf = new Map();
  const nextId = (prefix, taken) => {
    let i = 0;
    while (taken.has(prefix + i)) i++;
    return prefix + i;
  };
  for (const nd of extra.nodes) {
    const key = mapMatchKey(nd);
    if (byMatch.has(key)) {
      const id = byMatch.get(key);
      remap.set(nd.id, id);
      const mine = nodes.find((o) => o.id === id);
      if ((nd.degree || 0) > (mine.degree || 0)) nodes[nodes.indexOf(mine)] = { ...mine, degree: nd.degree };
      continue;
    }
    const id = nextId("m", used);
    used.add(id);
    byMatch.set(key, id);
    remap.set(nd.id, id);
    const seed = mapPoint(nd.seed) || [0, 0];
    start[id] = [anchor[0] + seed[0] - anchorSeed[0], anchor[1] + seed[1] - anchorSeed[1]];
    let cluster = "";
    if (nd.cluster) {
      if (!clusterOf.has(nd.cluster)) {
        const named = (extra.clusters || []).find((c) => c.id === nd.cluster);
        const same = named ? clusters.find((c) => c.label === named.label) : null;
        if (same) {
          clusterOf.set(nd.cluster, same.id);
        } else {
          const made = nextId("c", new Set(clusters.map((c) => c.id)));
          clusters.push({ id: made, label: named ? named.label : "", more: 0 });
          clusterOf.set(nd.cluster, made);
        }
      }
      cluster = clusterOf.get(nd.cluster);
    }
    nodes.push({ ...nd, id: id, cluster: cluster, seed: start[id].slice() });
  }
  const edges = old.edges.slice();
  const seen = new Set(edges.map((e) => e.src + "\u0000" + e.dst + "\u0000" + e.kind));
  for (const e of extra.edges || []) {
    const src = remap.get(e.src);
    const dst = remap.get(e.dst);
    if (src === undefined || dst === undefined) continue;
    const key = src + "\u0000" + dst + "\u0000" + e.kind;
    if (seen.has(key)) continue;
    seen.add(key);
    edges.push({ ...e, src: src, dst: dst });
  }
  return {
    answer: { ...old, nodes: nodes, edges: edges, clusters: clusters, more: (old.more || 0) + (extra.more || 0),
      more_plus: !!(old.more_plus || extra.more_plus) },
    start: start,
    pinned: old.nodes.map((nd) => nd.id),
  };
}

// "7 more not drawn (p0/q: 3, r: 4)": the cut's total, then the clusters that lost nodes in it (a cluster's `more`).
function capLine(answer) {
  if (!answer.more) return null;
  const per = (answer.clusters || []).filter((c) => c && c.label && c.more > 0).map((c) => c.label + ": " + c.more);
  return answer.more + (answer.more_plus ? "+" : "") + " more not drawn" + (per.length ? " (" + per.join(", ") + ")" : "");
}

// The class of a node's circle: from KIND_ORDER for a kind, else the nth key seen (mod 12), else no colour.
function mapClassFor(mode, key, keys) {
  if (!key) return MAP_NO_COLOUR;
  let i;
  if (mode === "kind") {
    i = KIND_ORDER.indexOf(key);
    if (i < 0) i = ROLE_ORDER.indexOf(key);  // a repository's role has its own fixed class, NO_ROLE none
  } else {
    i = keys.indexOf(key);
  }
  return i < 0 ? MAP_NO_COLOUR : MAP_CLASSES[i % MAP_CLASSES.length];
}

// The convex hull (monotone chain) of points, each widened to a square of HULL_PAD around it.
function mapHull(points) {
  const all = [];
  for (const [px, py] of points) {
    all.push([px - HULL_PAD, py - HULL_PAD], [px + HULL_PAD, py - HULL_PAD], [px + HULL_PAD, py + HULL_PAD], [px - HULL_PAD, py + HULL_PAD]);
  }
  all.sort((p, q) => p[0] - q[0] || p[1] - q[1]);
  const cross = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const build = (pts) => {
    const hull = [];
    for (const p of pts) {
      while (hull.length >= 2 && cross(hull[hull.length - 2], hull[hull.length - 1], p) <= 0) hull.pop();
      hull.push(p);
    }
    hull.pop();
    return hull;
  };
  return build(all).concat(build(all.slice().reverse()));
}

// ---- SVG builders: every attribute name is a literal

function svgGroup(cls) {
  const g = document.createElementNS(MAP_NS, "g");
  if (cls) g.setAttribute("class", cls);
  return g;
}

function svgCircle(cx, cy, r) {
  const c = document.createElementNS(MAP_NS, "circle");
  c.setAttribute("cx", cx);
  c.setAttribute("cy", cy);
  c.setAttribute("r", r);
  return c;
}

function svgLine(x1, y1, x2, y2) {
  const l = document.createElementNS(MAP_NS, "line");
  l.setAttribute("x1", x1);
  l.setAttribute("y1", y1);
  l.setAttribute("x2", x2);
  l.setAttribute("y2", y2);
  return l;
}

function svgPath(d) {
  const p = document.createElementNS(MAP_NS, "path");
  p.setAttribute("d", d);
  return p;
}

function svgText(x, y, text, anchor) {
  const t = document.createElementNS(MAP_NS, "text");
  t.setAttribute("x", x);
  t.setAttribute("y", y);
  t.setAttribute("text-anchor", anchor === "start" ? "start" : "middle");
  t.textContent = text;
  return t;
}

function svgRect(x, y, width, height) {
  const r = document.createElementNS(MAP_NS, "rect");
  r.setAttribute("x", x);
  r.setAttribute("y", y);
  r.setAttribute("width", width);
  r.setAttribute("height", height);
  return r;
}

function svgTitle(text) {
  const t = document.createElementNS(MAP_NS, "title");
  t.textContent = text;
  return t;
}

function svgRoot() {
  const s = document.createElementNS(MAP_NS, "svg");
  s.setAttribute("class", "graph-map-svg");
  s.setAttribute("viewBox", "0 0 " + MAP_W + " " + MAP_H);
  s.setAttribute("width", "100%");
  s.setAttribute("height", MAP_H);
  return s;
}

// One arrowhead, shared by every line (`auto-start-reverse` serves a line that points both ways).
function svgArrowDefs() {
  const defs = document.createElementNS(MAP_NS, "defs");
  const marker = document.createElementNS(MAP_NS, "marker");
  marker.setAttribute("id", "graph-arrow");
  marker.setAttribute("viewBox", "0 0 10 10");
  marker.setAttribute("refX", "9");
  marker.setAttribute("refY", "5");
  // A fixed size in the picture's own units: the default (stroke width) made a wide bundle's head bigger than a node.
  marker.setAttribute("markerUnits", "userSpaceOnUse");
  marker.setAttribute("markerWidth", "9");
  marker.setAttribute("markerHeight", "9");
  marker.setAttribute("orient", "auto-start-reverse");
  marker.append(svgPath("M 0 0 L 10 5 L 0 10 z"));
  defs.append(marker);
  return defs;
}

// ---- saving: the serialised SVG, a Blob and a temporary link. No server route is called.

// The picture's own stylesheet, for a copy opened outside the dashboard (the page's CSS does not travel with the markup).
// A fixed constant, never built from server data. The page stylesheet must use the same colours for these classes.
const MAP_PALETTE = ["#4e79a7", "#f28e2b", "#59a14f", "#b07aa1", "#e15759", "#76b7b2", "#edc948", "#9c755f", "#ff9da7", "#86bcb6",
  "#d37295", "#79706e"];
const MAP_EXPORT_CSS = [
  ".graph-map-svg{font:11px sans-serif}",
  ".graph-edge{stroke:#8a8f98;fill:none}",
  ".graph-edge.link{stroke:#c2570c}",
  ".graph-edge.cycle{stroke:#c62828}",
  "marker path{fill:#8a8f98}",
  ".graph-chip rect{fill:#ffffff;stroke:#c8ccd2}",
  ".graph-chip text,.graph-node text,.graph-legend text{fill:#1f2328}",
  ".graph-dot{stroke:#ffffff;stroke-width:1.5}",
  ".graph-node text.graph-badge{font:700 8px sans-serif;fill:#ffffff;stroke:#1f2328;stroke-width:2px;paint-order:stroke;text-anchor:middle;pointer-events:none}",
  ".graph-ring{fill:none;stroke:#1f2328;stroke-width:2}",
  ".graph-hull{fill:currentColor;fill-opacity:.12;stroke:currentColor;stroke-opacity:.4}",
  ".graph-legend-item.off{opacity:.4}",
  ".graph-c-none{fill:#b8bcc4;color:#b8bcc4}",
  ...MAP_PALETTE.map((colour, i) => ".graph-c" + i + "{fill:" + colour + ";color:" + colour + "}"),
].join("\n");

// The SVG as a string, from a copy that carries MAP_EXPORT_CSS; the drawn SVG is left as it is.
function svgMarkup(svg) {
  const copy = svg.cloneNode(true);
  const style = document.createElementNS(MAP_NS, "style");
  style.textContent = MAP_EXPORT_CSS;
  copy.append(style);
  return new XMLSerializer().serializeToString(copy);
}

function downloadSvg(svg, name) {
  const url = URL.createObjectURL(new Blob([svgMarkup(svg)], { type: "image/svg+xml" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

// ---- the drawing

// Draw `answer` into `into`: a toolbar (search, the hubs, cycles and orphans switches, zoom, Fit, saving), the cap line,
// and the SVG. `opts`: layout "map" | "layers", colour (a colourKey mode), hidden (kinds), lit (ids to ring),
// onPick(node), onExpand(node), onEdge(edge) (a click on a proposed edge's chip or line), onSearch(text). Returns the live view: {svg, positions, pinned, redraw(), fit(), expand(id)}.
function drawMap(answer, into, opts) {
  const o = opts || {};
  const st = {
    layout: o.layout === "layers" ? "layers" : "map",
    colour: o.colour || "kind",
    hidden: new Set(o.hidden || []),
    lit: new Set(o.lit || []),
    flags: { hubs: false, cycles: false, orphans: false },
    hits: [],
    hitAt: -1,
    sel: null,
    quiet: false,
    positions: {},
    pinned: new Set(),
    view: { x: 0, y: 0, k: 1 },
    drag: null,
    pan: null,
    dragged: false,
  };
  const nodes = answer.nodes || [];
  const byId = new Map(nodes.map((nd) => [nd.id, nd]));
  const near = new Map(nodes.map((nd) => [nd.id, new Set(neighbourhood(answer, nd.id))]));
  const bundles = bundleEdges(answer.edges);
  const cyclePairs = new Set((answer.edges || []).filter((e) => e.cycle).map((e) => (e.src < e.dst ? e.src + "\u0000" + e.dst : e.dst + "\u0000" + e.src)));
  Object.assign(st.positions, st.layout === "layers" ? layeredPositions(answer) : mapLayout(answer, LAYOUT_STEPS));

  const svg = svgRoot();
  const viewport = svgGroup("graph-viewport");
  const legend = svgGroup("graph-legend");
  svg.append(svgArrowDefs(), viewport, legend);
  let nodeEls = new Map();
  let lineEls = [];
  let hullEls = [];

  const visible = () => new Set(visibleIds(answer, [...st.hidden]));
  const flagged = () => {
    const ids = new Set();
    if (st.flags.hubs) hubIds(answer).forEach((id) => ids.add(id));
    if (st.flags.cycles) cycleIds(answer).forEach((id) => ids.add(id));
    if (st.flags.orphans) orphanIds(answer).forEach((id) => ids.add(id));
    return ids;
  };
  const colourKeys = () => {
    const keys = [];
    for (const nd of nodes) {
      const k = colourKey(nd, st.colour);
      if (k && !keys.includes(k)) keys.push(k);
    }
    return keys;
  };

  // The point of a mouse event in the drawing's own units, undone through the pan and zoom.
  const toWorld = (e) => {
    const box = svg.getBoundingClientRect();
    const scale = Math.min((box.width || MAP_W) / MAP_W, (box.height || MAP_H) / MAP_H);
    const sx = (e.clientX - box.left - ((box.width || MAP_W) - MAP_W * scale) / 2) / scale;
    const sy = (e.clientY - box.top - ((box.height || MAP_H) - MAP_H * scale) / 2) / scale;
    return [(sx - st.view.x) / st.view.k, (sy - st.view.y) / st.view.k];
  };
  const applyView = () => viewport.setAttribute("transform", "translate(" + st.view.x + " " + st.view.y + ") scale(" + st.view.k + ")");

  const fit = () => {
    const ids = [...visible()];
    if (!ids.length) {
      st.view = { x: MAP_W / 2, y: MAP_H / 2, k: 1 };
      applyView();
      return;
    }
    let x0 = Infinity;
    let y0 = Infinity;
    let x1 = -Infinity;
    let y1 = -Infinity;
    for (const id of ids) {
      const p = st.positions[id];
      const r = nodeRadius(byId.get(id)) + 24;
      x0 = Math.min(x0, p[0] - r);
      y0 = Math.min(y0, p[1] - r);
      x1 = Math.max(x1, p[0] + r);
      y1 = Math.max(y1, p[1] + r);
    }
    const k = Math.min(FIT_ZOOM_MAX, Math.max(ZOOM_MIN, Math.min((MAP_W - 2 * FIT_PAD) / Math.max(1, x1 - x0), (MAP_H - 2 * FIT_PAD) / Math.max(1, y1 - y0))));
    st.view = { x: MAP_W / 2 - (k * (x0 + x1)) / 2, y: MAP_H / 2 - (k * (y0 + y1)) / 2, k: k };
    applyView();
  };

  const zoomBy = (factor, px, py) => {
    const k = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, st.view.k * factor));
    st.view = { x: px - ((px - st.view.x) * k) / st.view.k, y: py - ((py - st.view.y) * k) / st.view.k, k: k };
    applyView();
  };

  // Move every element to where its node is now (a drag, a settle, a Fit of the layout).
  const place = () => {
    for (const [id, item] of nodeEls) {
      const p = st.positions[id];
      item.g.setAttribute("transform", "translate(" + p[0] + " " + p[1] + ")");
    }
    const boxOf = (nd, p) => { const b = labelBox(nd); return { x: p[0] + b.x, y: p[1] + b.y, w: b.w, h: b.h }; };
    // Every node's circle and label, then each chip already placed: a chip keeps clear of both, or is hidden until hover.
    const taken = [];
    for (const n of nodes) taken.push(boxOf(n, st.positions[n.id]));
    for (const item of lineEls) {
      const pa = st.positions[item.bundle.a];
      const pb = st.positions[item.bundle.b];
      const dx = pb[0] - pa[0];
      const dy = pb[1] - pa[1];
      const d = Math.sqrt(dx * dx + dy * dy) || 1;
      const na = byId.get(item.bundle.a);
      const nb = byId.get(item.bundle.b);
      const ra = nodeRadius(na);
      const rb = nodeRadius(nb);
      const from = item.reversed ? [pb, rb, pa, ra] : [pa, ra, pb, rb];
      const sign = item.reversed ? -1 : 1;
      item.line.setAttribute("x1", from[0][0] + (sign * dx * from[1]) / d);
      item.line.setAttribute("y1", from[0][1] + (sign * dy * from[1]) / d);
      item.line.setAttribute("x2", from[2][0] - (sign * dx * from[3]) / d);
      item.line.setAttribute("y2", from[2][1] - (sign * dy * from[3]) / d);
      const spot = chipPlacement(item.labels, pa, pb, ra, rb, taken);
      const at = spot || chipPlacement(item.labels, pa, pb, ra, rb, []);
      item.chip.setAttribute("transform", "translate(" + at.x + " " + at.y + ")");
      item.chip.classList.toggle("crowded", spot === null);
      if (spot) taken.push(...spot.rects);
    }
    for (const item of hullEls) item.path.setAttribute("d", "M " + mapHull(item.ids.map((id) => st.positions[id])).map((p) => p[0] + " " + p[1]).join(" L ") + " z");
  };

  // The classes that change with hover, search, the switches and the `lit` option.
  const marks = (hover) => {
    const flags = flagged();
    const hitSet = new Set(st.hits);
    const around = hover ? near.get(hover) : null;
    for (const [id, item] of nodeEls) {
      item.g.classList.toggle("dim", !!around && !around.has(id));
      item.g.classList.toggle("hit", hitSet.has(id));
      item.g.classList.toggle("flag", flags.has(id));
      item.g.classList.toggle("lit", st.lit.has(id));
      item.g.classList.toggle("sel", st.sel === id);
    }
    const ends = new Set([hover, st.sel].filter((id) => id));
    for (const item of lineEls) {
      item.line.classList.toggle("dim", !!around && !(item.bundle.a === hover || item.bundle.b === hover));
      item.chip.classList.toggle("dim", !!around && !(item.bundle.a === hover || item.bundle.b === hover));
      item.chip.classList.toggle("quiet", st.quiet);
      item.chip.classList.toggle("near", ends.has(item.bundle.a) || ends.has(item.bundle.b));
      item.line.classList.toggle("flag", st.flags.cycles && cyclePairs.has(item.bundle.a + "\u0000" + item.bundle.b));
    }
  };

  const pick = (nd, e) => {
    if (st.dragged) {
      st.dragged = false;
      return;
    }
    if (e && e.altKey && nd.key && !nd.repo && o.onExpand) o.onExpand(nd);
    else {
      st.sel = nd.id;
      marks(null);
      if (o.onPick) o.onPick(nd);
    }
  };

  const nodeGroup = (nd, keys) => {
    const g = svgGroup(nd.key && !nd.repo ? "graph-node clickable" : "graph-node");
    g.setAttribute("tabindex", "0");
    g.setAttribute("role", "button");
    const r = nodeRadius(nd);
    const dot = svgCircle(0, 0, r);
    dot.setAttribute("class", "graph-dot " + mapClassFor(st.colour, colourKey(nd, st.colour), keys));
    g.append(svgTitle(nd.label), dot);
    if (nd.current) {
      const ring = svgCircle(0, 0, r + 4);
      ring.setAttribute("class", "graph-ring");
      g.append(ring);
    }
    const badge = repoBadge(nd);
    if (badge) {
      const mark = svgText(0, 3, badge);
      mark.setAttribute("class", "graph-badge");
      g.append(mark);
    }
    const shown = wrapLabel(mapLabel(nd));
    shown.forEach((line, i) => g.append(svgText(0, r + 13 + i * 12, line)));
    const uses = usesLine(nd);
    if (uses) g.append(svgText(0, r + 13 + shown.length * 12, uses));
    g.addEventListener("mousedown", (e) => {
      if (e.button) return;
      e.stopPropagation();
      st.dragged = false;
      const w = toWorld(e);
      const p = st.positions[nd.id];
      st.drag = { id: nd.id, dx: p[0] - w[0], dy: p[1] - w[1] };
    });
    g.addEventListener("click", (e) => pick(nd, e));
    g.addEventListener("dblclick", () => { st.pinned.delete(nd.id); });
    g.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        st.sel = nd.id;
        marks(null);
        if (o.onPick) o.onPick(nd);
      }
    });
    g.addEventListener("mouseenter", () => marks(nd.id));
    g.addEventListener("mouseleave", () => marks(null));
    g.addEventListener("focus", () => marks(nd.id));
    g.addEventListener("blur", () => marks(null));
    return g;
  };

  const chipLabels = (bundle) => bundle.chips.map((c) => (c.dashed && !bundle.dashed ? "~ " : "") + c.label);
  const chipGroup = (bundle) => {
    const g = svgGroup("graph-chip");
    const labels = chipLabels(bundle);
    labels.forEach((text, i) => {
      const w = text.length * CHIP_CHAR + 8;
      const top = (i - labels.length / 2) * CHIP_H;
      g.append(svgRect(-w / 2, top, w, CHIP_H), svgText(0, top + CHIP_H - 3, text));
    });
    return g;
  };

  const drawLegend = (keys) => {
    legend.replaceChildren();
    let shown = keys;
    if (st.colour === "kind") {
      // the kinds of every node but the workspace's own repositories, then the roles those repositories hold
      shown = [...new Set(nodes.filter((nd) => !ownRepo(nd)).map((nd) => nd.kind))];
      const roles = new Set(nodes.filter(ownRepo).map(roleKey));
      shown.push(...[...ROLE_ORDER, NO_ROLE].filter((r) => roles.has(r)));
    }
    shown.slice(0, MAP_CLASSES.length).forEach((key, i) => {
      const item = svgGroup(st.hidden.has(key) ? "graph-legend-item off" : "graph-legend-item");
      const dot = svgCircle(14, 18 + i * 18, 6);
      dot.setAttribute("class", "graph-dot " + mapClassFor(st.colour, key, keys));
      item.append(dot, svgText(26, 22 + i * 18, key, "start"));
      item.addEventListener("click", () => {
        if (st.colour !== "kind") return;
        if (st.hidden.has(key)) st.hidden.delete(key);
        else st.hidden.add(key);
        draw();
      });
      legend.append(item);
    });
  };

  function draw() {
    const show = visible();
    const keys = colourKeys();
    viewport.replaceChildren();
    nodeEls = new Map();
    lineEls = [];
    hullEls = [];
    const hullLayer = svgGroup("graph-hulls");
    const edgeLayer = svgGroup("graph-edges");
    const chipLayer = svgGroup("graph-chips");
    const nodeLayer = svgGroup("graph-nodes");
    viewport.append(hullLayer, edgeLayer, chipLayer, nodeLayer);
    if (st.colour === "directory" || st.colour === "cluster") {
      const groups = new Map();
      for (const nd of nodes) {
        const k = colourKey(nd, st.colour);
        if (k && show.has(nd.id)) groups.set(k, (groups.get(k) || []).concat(nd.id));
      }
      for (const [k, ids] of groups) {
        if (ids.length < 2) continue;
        const path = svgPath("M 0 0");
        path.setAttribute("class", "graph-hull " + mapClassFor(st.colour, k, keys));
        hullLayer.append(path);
        hullEls.push({ ids: ids, path: path });
      }
    }
    for (const b of bundles) {
      if (!show.has(b.a) || !show.has(b.b)) continue;
      const line = svgLine(0, 0, 0, 0);
      const forward = b.chips.some((c) => c.src === b.a);
      const backward = b.chips.some((c) => c.src === b.b);
      const reversed = backward && !forward;
      const classes = ["graph-edge"];
      if (b.chips.some((c) => c.kind === "link")) classes.push("link");
      if (cyclePairs.has(b.a + "\u0000" + b.b)) classes.push("cycle");
      line.setAttribute("class", classes.join(" "));
      line.setAttribute("stroke-width", b.width);
      if (b.dashed) line.setAttribute("stroke-dasharray", "4 3");
      line.setAttribute("marker-end", "url(#graph-arrow)");
      if (forward && backward) line.setAttribute("marker-start", "url(#graph-arrow)");
      const chip = chipGroup(b);
      const proposed = b.chips.find((c) => c.edge);
      if (proposed) {
        classes.push("proposed");
        line.setAttribute("class", classes.join(" "));
        chip.setAttribute("class", "graph-chip proposed clickable");
        chip.setAttribute("tabindex", "0");
        chip.setAttribute("role", "button");
        const open = () => { if (o.onEdge) o.onEdge(proposed.edge); };
        chip.addEventListener("click", open);
        line.addEventListener("click", open);
        chip.addEventListener("keydown", (e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            open();
          }
        });
      }
      edgeLayer.append(line);
      chipLayer.append(chip);
      lineEls.push({ bundle: b, line: line, chip: chip, reversed: reversed, labels: chipLabels(b) });
    }
    for (const nd of nodes) {
      if (!show.has(nd.id)) continue;
      const g = nodeGroup(nd, keys);
      nodeLayer.append(g);
      nodeEls.set(nd.id, { g: g });
    }
    st.quiet = lineEls.length > CHIPS_QUIET;
    drawLegend(keys);
    place();
    marks(null);
  }

  svg.addEventListener("mousedown", (e) => {
    if (e.button) return;
    const box = svg.getBoundingClientRect();
    st.pan = { x: e.clientX, y: e.clientY, vx: st.view.x, vy: st.view.y, scale: Math.min((box.width || MAP_W) / MAP_W, (box.height || MAP_H) / MAP_H) };
  });
  svg.addEventListener("mousemove", (e) => {
    if (st.drag) {
      const w = toWorld(e);
      const next = [w[0] + st.drag.dx, w[1] + st.drag.dy];
      const now = st.positions[st.drag.id];
      if (next[0] !== now[0] || next[1] !== now[1]) {
        st.dragged = true;
        st.pinned.add(st.drag.id);
        st.positions[st.drag.id] = next;
        place();
      }
    } else if (st.pan) {
      st.view = { x: st.pan.vx + (e.clientX - st.pan.x) / st.pan.scale, y: st.pan.vy + (e.clientY - st.pan.y) / st.pan.scale, k: st.view.k };
      applyView();
    }
  });
  const release = () => {
    const was = st.drag;
    st.drag = null;
    st.pan = null;
    if (was && st.dragged && st.layout === "map") {
      Object.assign(st.positions, mapLayout(answer, SETTLE_STEPS, st.positions, [...st.pinned]));
      place();
    }
  };
  svg.addEventListener("mouseup", release);
  svg.addEventListener("mouseleave", release);
  svg.addEventListener("wheel", (e) => {
    e.preventDefault();
    const w = toWorld(e);
    zoomBy(e.deltaY < 0 ? ZOOM_STEP : 1 / ZOOM_STEP, w[0] * st.view.k + st.view.x, w[1] * st.view.k + st.view.y);
  });

  // ---- the toolbar
  const count = el("span", { class: "muted graph-map-hits", text: "" });
  const search = el("input", { type: "search", placeholder: "Search the map", "aria-label": "Search the map" });
  search.addEventListener("input", () => {
    const shown = visible();
    st.hits = searchHits(answer, search.value).filter((id) => shown.has(id));
    st.hitAt = -1;
    count.textContent = search.value ? st.hits.length + (st.hits.length === 1 ? " match" : " matches") : "";
    marks(null);
  });
  search.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    if (!st.hits.length) {
      if (String(search.value).trim() && o.onSearch) o.onSearch(search.value);
      return;
    }
    st.hitAt = (st.hitAt + (e.shiftKey ? -1 : 1) + st.hits.length) % st.hits.length;
    const p = st.positions[st.hits[st.hitAt]];
    st.view = { x: MAP_W / 2 - p[0] * st.view.k, y: MAP_H / 2 - p[1] * st.view.k, k: st.view.k };
    applyView();
  });
  const switchFor = (name, label) => {
    const box = el("input", { type: "checkbox", "aria-label": label });
    box.addEventListener("change", (e) => {
      st.flags[name] = !!e.target.checked;
      marks(null);
    });
    return el("label", { class: "graph-map-switch" }, box, el("span", { text: label }));
  };
  const button = (text, onclick) => el("button", { type: "button", text: text, onclick: onclick });
  const centre = () => [MAP_W / 2, MAP_H / 2];
  // One toolbar above the map (the caller's tools first: the Graph tab's Layout and Colour by), and the zoom buttons over
  // the map's corner, as the K9 prototype has them.
  const bar = el("div", { class: "graph-map-bar" }, ...(o.tools || []), search, count,
    switchFor("hubs", "Hubs"), switchFor("cycles", "Cycles"), switchFor("orphans", "Orphans"),
    el("span", { class: "graph-map-save" },
      button("Copy SVG", () => copyText(svgMarkup(svg))),
      typeof answer.mermaid === "string" && answer.mermaid ? button("Copy Mermaid", () => copyText(answer.mermaid)) : null,
      button("Download SVG", () => downloadSvg(svg, "graph.svg"))));
  const zoom = el("div", { class: "graph-map-zoom" },
    el("button", { type: "button", text: "−", "aria-label": "Zoom out", onclick: () => zoomBy(1 / ZOOM_STEP, ...centre()) }),
    el("button", { type: "button", text: "+", "aria-label": "Zoom in", onclick: () => zoomBy(ZOOM_STEP, ...centre()) }),
    button("Fit", () => fit()));
  const cap = capLine(answer);
  into.replaceChildren(bar, ...(cap ? [el("p", { class: "muted graph-map-cap", text: cap })] : []), el("div", { class: "graph-map-wrap" }, svg, zoom));

  draw();
  fit();
  return {
    svg: svg,
    positions: st.positions,
    get pinned() { return [...st.pinned]; },
    redraw: () => draw(),
    fit: fit,
    // Mark one node as chosen (null: none), as a click does, without calling onPick.
    select: (id) => {
      st.sel = id && byId.has(id) ? id : null;
      marks(null);
    },
    expand: (id) => {
      const nd = byId.get(id);
      if (nd && nd.key && o.onExpand) o.onExpand(nd);
    },
  };
}
