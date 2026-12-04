"use strict";

// ------------------------------------------------------------------ the workspace's path lists
//
// `workspace.roots`, `workspace.repos` and `workspace.exclude` are lists of paths, and `workspace.default` names one
// repository of them. Your settings draws them here instead of as a lines box: one row per entry with what the
// machine says about it, a typed input, and a button for the folder browser. Every path is checked by the server
// (`/api/user-config/folders`, which stays under your home folder and reads nothing in a repository); a path outside
// `~` is shown as typed and is not checked. The pure helpers come first and touch no DOM and no other script, so a
// test loads this file with the settings stub alone. `fieldInput` (settings.js) hands the four keys over: this file
// loads before it.

const DEFAULT_DEPTH = 3;  // the server's `workspace.depth` default, for the status text of a list that edits no depth

const PICKERS = { roots: "roots", repos: "repos", exclude: "exclude", default: "default" };

// Which picker draws a field, if any: only your own `workspace` fields.
function pickerOf(field) {
  const key = field && Array.isArray(field.key) ? field.key : [];
  if (!field || field.target !== "user" || key.length !== 2 || key[0] !== "workspace") return null;
  return Object.prototype.hasOwnProperty.call(PICKERS, key[1]) ? PICKERS[key[1]] : null;
}

// A path starting at your home folder, an absolute one, or a bare name (only `exclude` takes one).
function entryKind(entry) {
  const text = String(entry === null || entry === undefined ? "" : entry);
  if (text === "~" || text.startsWith("~/")) return "home";
  if (text.startsWith("/") || /^[A-Za-z]:[\\/]/.test(text)) return "absolute";
  return "name";
}

// The path without its trailing slashes: `~/code/` and `~/code` are one entry. `/` and `~` stay whole.
function trimPath(entry) {
  const text = String(entry === null || entry === undefined ? "" : entry).trim();
  if (entryKind(text) === "name") return text;
  const trimmed = text.replace(/\/+$/, "");
  if (trimmed === "") return "/";
  return trimmed;
}

// The folders route's URL for a path: `stat` asks what the folder holds, `depth` is the pending `workspace.depth`.
function folderQuery(path, stat, depth) {
  let url = "/api/user-config/folders?path=" + encodeURIComponent(trimPath(path));
  if (stat) url += "&stat=1";
  if (depth !== null && depth !== undefined) url += "&depth=" + depth;
  return url;
}

// The `workspace.depth` the form has edited and not saved, or null: a count is made at that depth, not the saved one.
function pickerDepth(scope) {
  if (!scope || !scope.edits) return null;
  for (const edit of scope.edits.values()) {
    const key = edit && Array.isArray(edit.key) ? edit.key : [];
    if (key.length === 2 && key[0] === "workspace" && key[1] === "depth") return Number.isInteger(edit.value) ? edit.value : null;
  }
  return null;
}

const plural = (n, word) => n + " " + word + (n === 1 ? "" : "s");

// What one entry's row says. `answer` is undefined (null) while unasked, "missing" for a 404, "failed" for any other
// error, or the server's `{found, repo, pack}`. `bad` marks what a save would refuse or what is surely a mistake.
function entryStatus(picker, entry, answer, depth) {
  const kind = entryKind(entry);
  if (picker === "exclude" && kind === "name") return { text: "a folder name: left out wherever it appears", bad: false };
  if (kind !== "home") return { text: "an absolute path: not checked", bad: false };
  if (answer === undefined || answer === null) return { text: "checking…", bad: false };
  if (answer === "missing") return { text: "not a folder on this machine", bad: picker !== "exclude" };
  if (answer === "failed") return { text: "could not be checked", bad: false };
  if (picker === "repos") {
    if (!answer.repo) return { text: "not a repository (no .git)", bad: true };
    return { text: answer.pack ? "repository · agentflow pack" : "repository", bad: false };
  }
  if (picker === "exclude") return { text: "a folder: left out", bad: false };
  if (answer.repo) return { text: "a repository, not a folder of them: add it under Single repositories", bad: true };
  if (answer.found === null || answer.found === undefined) return { text: "not counted: too many folders", bad: false };
  const levels = Number.isInteger(depth) ? " (" + plural(depth, "level") + ")" : "";
  return { text: "finds " + plural(answer.found, "repository").replace(/repositorys/, "repositories") + levels, bad: false };
}

// What the typed input turns into: the entry to add, or why it cannot be added. `listed` is what the list holds now.
function typedEntry(picker, text, listed) {
  const typed = String(text === null || text === undefined ? "" : text).trim();
  if (!typed) return { value: null, error: "type a path" };
  if (picker !== "exclude" && entryKind(typed) === "name") return { value: null, error: "an absolute path, or one that starts with ~/" };
  const value = trimPath(typed);
  if ((listed || []).some((entry) => trimPath(entry) === value)) return { value: null, error: "already in the list" };
  return { value: value, error: null };
}

// The default repository's choices: the one you start it in, then each repository of the workspace. The saved default's
// option carries the value as your file writes it (leaving it selected is no edit); another carries its `~` path. A
// value the workspace no longer holds is kept, so a save does not drop it silently.
function defaultOptions(repos, saved, current) {
  const options = [{ value: "", text: "the one you start it in" }];
  for (const repo of repos || []) {
    const value = repo.saved && saved ? saved : repo.path;
    options.push({ value: value, text: repo.name + " · " + repo.path });
  }
  if (current && !options.some((option) => option.value === current)) {
    options.push({ value: current, text: current + " (not in the workspace)" });
  }
  return options;
}

// The Review's repository lines: what the file would list after this save that it does not list now, and the reverse.
function repoChanges(result) {
  const out = [];
  const added = result && Array.isArray(result.repos_added) ? result.repos_added : [];
  const dropped = result && Array.isArray(result.repos_dropped) ? result.repos_dropped : [];
  if (added.length) out.push({ title: "Repositories this adds", paths: added.map(String) });
  if (dropped.length) out.push({ title: "Repositories this drops", paths: dropped.map(String) });
  return out;
}

// ------------------------------------------------------------------ the DOM: the list, its answers, the select

// What the server said about a path, asked once per path and depth: a map from the query's key to its promise, and
// the settled answers by path. Your settings clears both when it loads the file, so a later change shows.
const folderStats = new Map();
const folderAnswers = new Map();

function folderStat(entry, depth) {
  const path = trimPath(entry);
  const key = path + "\n" + depth;
  if (!folderStats.has(key)) {
    folderStats.set(key, api(folderQuery(path, true, depth), undefined, null)
      .then((answer) => answer, (err) => (err && err.status === 404 ? "missing" : "failed"))
      .then((answer) => { folderAnswers.set(path, answer); return answer; }));
  }
  return folderStats.get(key);
}

// The depth the status text names: the one being edited, else the one your file or the engine sets.
function shownDepth(scope) {
  const edited = pickerDepth(scope);
  if (edited !== null) return edited;
  const data = typeof userSettings !== "undefined" ? userSettings.data : null;
  for (const section of (data && data.sections) || []) {
    for (const field of section.fields || []) {
      if (Array.isArray(field.key) && field.key.join(".") === "workspace.depth" && Number.isInteger(field.value)) return field.value;
    }
  }
  return DEFAULT_DEPTH;
}

function setStatus(node, status) {
  node.textContent = status.text;
  node.classList.toggle("st-bad", status.bad);
}

// ------------------------------------------------------------------ the folder browser (a dialog)
//
// The browser lists one folder at a time (`/api/user-config/folders?path=…`), starting at the parent of the last entry
// your list holds that exists. A folder opens on a click; a repository is selected instead (a second click lets go).
// The primary button adds what is selected, else the folder you are in, according to the list the browser serves.

// The folder above `path`, or null at `~`.
function parentOf(path) {
  if (path === "~" || path === "/") return null;
  const at = path.lastIndexOf("/");
  if (at < 0) return null;
  return at === 0 ? "/" : path.slice(0, at);
}

function childOf(path, name) {
  return path === "/" ? "/" + name : path + "/" + name;
}

// One crumb for `~` and one for each folder below it.
function crumbsOf(path) {
  const crumbs = [];
  let at = "";
  path.split("/").forEach((part, i) => {
    if (i === 0 && part === "") { crumbs.push({ name: "/", path: "/" }); return; }
    at += (i === 0 ? "" : "/") + part;
    crumbs.push({ name: part, path: at });
  });
  return crumbs;
}

// Where the browser opens: the parent of the last `~` entry whose answer says it exists, else `~`.
function startOf(entries, answers) {
  let start = "~";
  for (const entry of entries) {
    const answer = answers.get(entry);
    if (entryKind(entry) === "home" && answer && typeof answer === "object") start = parentOf(entry) || "~";
  }
  return start;
}

// The primary button: its text, the path it adds (null while it cannot), whether it is disabled, and a note.
// `here` is the folder you are in, `selected` the repository you clicked, `listed` what the list holds now.
function primaryOf(picker, here, selected, listed) {
  const has = (path) => (listed || []).some((entry) => trimPath(entry) === trimPath(path));
  const counted = here.found === null || here.found === undefined ? "not counted" : "finds " + plural(here.found, "repository").replace(/repositorys/, "repositories");
  if (picker === "repos") {
    if (!selected || !selected.repo) return { text: "Add a repository", value: null, disabled: true, note: "select a repository" };
    return { text: "Add " + selected.path, value: selected.path, disabled: has(selected.path), note: has(selected.path) ? "already added" : "a repository" };
  }
  if (picker === "exclude") {
    const path = selected ? selected.path : here.path;
    return { text: "Leave out " + path, value: path, disabled: path === "~" || has(path), note: path === "~" ? "not your whole home folder" : (has(path) ? "already left out" : "left out of the walk") };
  }
  if ((selected && selected.repo) || here.repo) {
    return { text: "Add " + (selected ? selected.path : here.path), value: null, disabled: true, note: "a repository: add it under Single repositories" };
  }
  const path = selected ? selected.path : here.path;
  return { text: "Add " + path, value: path, disabled: has(path), note: has(path) ? "already added" : counted };
}

// The marks of one row of the listing.
function rowMarks(entry, added) {
  const marks = [];
  if (entry.repo) {
    marks.push("repository");
    if (entry.pack) marks.push("agentflow pack");
  } else if (entry.inside === null || entry.inside === undefined) {
    marks.push("not counted");
  } else {
    marks.push(plural(entry.inside, "repository").replace(/repositorys/, "repositories") + " inside");
  }
  if (added) marks.push("added");
  return marks;
}

// The entries whose name holds `text`, in any case. An entry is an object with a `name`, or a bare name.
function filterEntries(entries, text) {
  const want = String(text || "").toLowerCase();
  return entries.filter((entry) => (typeof entry === "string" ? entry : entry.name).toLowerCase().includes(want));
}

const BROWSER_TITLES = { roots: "Choose a folder of repositories", repos: "Choose a repository", exclude: "Choose a folder to leave out",
  default: "Choose a repository" };
const BROWSER_NOTES = {
  roots: "A root holds repositories, a few folders deep. Click a folder to open it.",
  repos: "Click a folder to open it, a repository to select it.",
  exclude: "Click a folder to open it. A folder you leave out is skipped wherever the walk meets it.",
  default: "Click a folder to open it, a repository to select it.",
};

// The browser's one state: the field it edits, the folder it shows, what is selected, and the newest request's number.
const browser = { field: null, scope: null, picker: null, here: { path: "~", found: null, repo: false }, entries: [], selected: null, loaded: false, seq: 0 };

function browserListed() {
  return browser.field ? valueOf(browser.field, browser.scope) || [] : [];
}

function renderBrowser() {
  const listed = browserListed();
  const crumbs = [];
  crumbsOf(browser.here.path).forEach((crumb, i) => {
    if (i > 0) crumbs.push(el("span", { text: "/" }));
    crumbs.push(el("button", { type: "button", class: "crumb", text: crumb.name, onclick: () => browseTo(crumb.path) }));
  });
  $("folder-crumbs").replaceChildren(...crumbs);
  const primary = primaryOf(browser.picker, browser.here, browser.selected, listed);
  const rows = filterEntries(browser.entries, $("folder-filter").value || "").map((entry) => {
    const path = childOf(browser.here.path, entry.name);
    const picked = !!browser.selected && browser.selected.path === path;
    const added = listed.some((item) => trimPath(item) === path);
    const marks = rowMarks(entry, added).map((mark) => el("span", { class: "bmark", text: mark }));
    const open = () => {
      if (entry.repo) browser.selected = picked ? null : { path: path, repo: true };
      else { browseTo(path); return; }
      renderBrowser();
    };
    return el("button", { type: "button", class: "brow" + (picked ? " sel" : ""), "aria-pressed": entry.repo ? String(picked) : null, onclick: open },
      el("span", { class: "bicon", text: entry.repo ? "⎇" : "📁" }), el("span", { class: "bname", text: entry.name }), marks,
      entry.repo ? null : el("span", { class: "bgo", text: "›" }));
  });
  $("folder-rows").replaceChildren(...rows);
  $("folder-note").textContent = browser.loaded ? primary.note : "loading…";
  const add = $("folder-add");
  add.textContent = primary.text;
  add.disabled = primary.disabled || !browser.loaded;  // no folder is offered until its listing has arrived
}

async function browseTo(path) {
  const mine = ++browser.seq;
  let answer;
  try {
    answer = await api(folderQuery(path, false, pickerDepth(browser.scope)), undefined, null);
  } catch (err) {
    if (mine !== browser.seq) return;  // a later folder was asked for: its answer decides what shows
    if (!browser.loaded && path !== "~") { browseTo("~"); return; }  // the start folder is gone: begin at home
    $("folder-note").textContent = err && err.status === 404 ? "no such folder" : (err && err.message) || "could not list the folder";
    return;
  }
  if (mine !== browser.seq) return;
  browser.here = { path: answer.path, found: answer.found, repo: false };
  browser.entries = Array.isArray(answer.entries) ? answer.entries : [];
  browser.selected = null;
  browser.loaded = true;
  $("folder-filter").value = "";
  renderBrowser();
}

function openFolderBrowser(field, scope, picker) {
  browser.field = field;
  browser.scope = scope;
  browser.picker = picker;
  const start = startOf(browserListed().map(trimPath), folderAnswers);
  browser.here = { path: start, found: null, repo: false };  // nothing of the last opening stays live
  browser.entries = [];
  browser.selected = null;
  browser.loaded = false;
  $("folder-title").textContent = BROWSER_TITLES[picker] || "Choose a folder";
  $("folder-note-top").textContent = BROWSER_NOTES[picker] || "";
  $("folder-filter").value = "";
  $("folder-filter").oninput = () => renderBrowser();
  $("folder-cancel").onclick = () => $("folder-dlg").close();
  $("folder-add").onclick = () => {
    const primary = primaryOf(browser.picker, browser.here, browser.selected, browserListed());
    if (!browser.loaded || primary.disabled || primary.value === null) return;
    setEdit(field, browserListed().concat([primary.value]), scope);
    refreshRow(field, scope, true);
    $("folder-dlg").close();
  };
  renderBrowser();  // empty rows, Add disabled, until the listing arrives
  $("folder-dlg").showModal();
  browseTo(start);
}

function pathListInput(field, id, scope, picker) {
  const ro = !!field.readonly;
  const current = () => valueOf(field, scope) || [];
  const change = (list) => {
    setEdit(field, list.length || !field.optional ? list : null, scope);
    refreshRow(field, scope, true);  // the rows are drawn again from the edit
  };
  const depth = shownDepth(scope);
  const rows = current().map((entry) => {
    const stat = el("span", { class: "pstat" });
    setStatus(stat, entryStatus(picker, entry, folderAnswers.get(trimPath(entry)), depth));
    if (entryKind(entry) === "home") {
      folderStat(entry, pickerDepth(scope)).then((answer) => {
        if (stat.isConnected !== false) setStatus(stat, entryStatus(picker, entry, answer, depth));  // a redraw replaced it
      });
    }
    const remove = el("button", { type: "button", text: "×", title: "Remove", "aria-label": "Remove " + entry, disabled: ro,
      onclick: () => change(current().filter((e) => e !== entry)) });
    return el("div", { class: "prow" }, el("span", { class: "ppath", text: entry }), stat, remove);
  });
  const choose = el("button", { type: "button", id: id, text: "Choose a folder…", disabled: ro,
    onclick: () => openFolderBrowser(field, scope, picker) });
  const failure = el("span", { class: "perr" });
  const typed = el("input", { type: "text", id: id + "-typed", disabled: ro, "aria-label": field.label + ": type a path",
    placeholder: picker === "exclude" ? "a folder name or a path" : "~/code" });
  const add = () => {
    const got = typedEntry(picker, typed.value, current());
    if (got.error) {
      failure.replaceChildren(el("span", { class: "pstat st-bad", text: got.error }));
      return;
    }
    change(current().concat([got.value]));
  };
  typed.addEventListener("input", () => failure.replaceChildren());
  typed.addEventListener("keydown", (event) => {
    if (event.key === "Enter") { event.preventDefault(); add(); }
  });
  const addButton = el("button", { type: "button", class: "padd", text: "Add", disabled: ro, onclick: add });
  return el("div", { class: "plist" }, rows, el("div", { class: "pctl" }, choose), el("div", { class: "pctl" }, typed, addButton), failure);
}

function defaultSelect(field, id, scope) {
  const ro = !!field.readonly;
  const data = typeof userSettings !== "undefined" ? userSettings.data : null;
  const current = valueOf(field, scope);
  const saved = field.present && typeof field.value === "string" && field.value ? field.value : null;
  const options = defaultOptions(data && data.repos, saved, current);
  const select = el("select", { id: id, disabled: ro }, options.map((o) => el("option", { value: o.value, text: o.text })));
  select.value = current === null || current === undefined ? "" : current;
  select.addEventListener("change", () => setEdit(field, select.value === "" ? null : select.value, scope));
  return select;
}
