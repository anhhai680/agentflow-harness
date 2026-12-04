// A page for the Settings page to render in: recorder elements (`el`), a hash that `history.replaceState` rewrites, a
// storage that keeps what it is given, and the helpers core.js would give (`toast`, `confirm`, `api`, `loadRepos`).
var nodes = {};
var $ = (id) => nodes[id] || (nodes[id] = { id, hidden: false, disabled: false, textContent: "", c: [], title: "", href: "",
  classList: { toggle(c, on) { this[c] = on; }, add(c) { this[c] = true; } },
  replaceChildren(...k) { this.c = k.flat().filter((x) => x); },
  append(...k) { this.c = this.c.concat(k.flat().filter((x) => x)); }, focus() { this.focused = true; }, scrollIntoView() { this.scrolled = true; },
  setAttribute(k, v) { this[k] = v; }, getAttribute(k) { return this[k]; }, addEventListener() {}, close() {}, blur() {}, select() {} });

// An element of the tree a render builds: its props on `p`, its children on `c`, its listeners on `on`.
var el = (tag, p, ...c) => {
  const n = { tag, p: p || {}, c: c.flat().filter((x) => x), on: {}, focused: false, scrolled: false,
    classList: { add(cls) { n.p.class = (n.p.class ? n.p.class + " " : "") + cls; },
      toggle(cls, on) {
        const words = (n.p.class || "").split(" ").filter(Boolean);
        const has = words.includes(cls);
        const want = on === undefined ? !has : !!on;
        if (want && !has) words.push(cls);
        if (!want && has) words.splice(words.indexOf(cls), 1);
        n.p.class = words.join(" ");
      } },
    addEventListener(t, f) { n.on[t] = f; }, replaceChildren(...k) { n.c = k.flat().filter((x) => x); }, replaceWith() {},
    append(...k) { n.c = n.c.concat(k.flat().filter((x) => x)); },
    focus() { n.focused = true; }, scrollIntoView() { n.scrolled = true; },
    querySelector(tags) {
      const want = tags.split(",").map((t) => t.trim());
      return walkAll(n).slice(1).find((k) => want.includes(k.tag)) || null;
    } };
  if (n.p.onclick) n.on.click = n.p.onclick;
  return n;
};
globalThis.Node = Object;

// A node and every element below it, in document order.
var walkAll = (node) => [node].concat(((node && node.c) || []).flatMap((k) => (typeof k === "string" ? [] : walkAll(k))));
// The text of a node and of everything below it.
var texts = (node) => walkAll(node).flatMap((n) => [n.p && n.p.text].concat((n.c || []).filter((k) => typeof k === "string"))).filter((t) => t);

var document = { addEventListener() {} };
var window = { addEventListener() {}, scrollTo() {} };
var location = { hash: "" };
var replaced = [];
var history = { replaceState(_, __, h) { replaced.push(h); location.hash = h; } };
var store = new Map();
var localStorage = { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => { store.set(k, String(v)); } };
var requestAnimationFrame = (f) => f();
var matchMedia = () => ({ matches: false });
var toasts = [];
var toast = (t) => { toasts.push(t); };
var confirm = () => true;
var asked = [];
var api = async (path) => { asked.push(path); return {}; };
var loadRepos = async () => {};
var dialogs = [];
var dialog = (title, body, onOk, okText) => { dialogs.push({ title, body, onOk, okText }); };
var diffNode = () => null;
var ui = { repos: { repos: [{ id: "a", name: "a", state: "live" }] }, repo: null, multi: false, view: "settings" };
