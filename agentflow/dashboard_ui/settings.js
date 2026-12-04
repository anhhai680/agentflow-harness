"use strict";

// ------------------------------------------------------------------ settings

// The form sends only the fields that changed ({key, value}); the YAML tab sends the whole text. Either way the
// server checks the result as `agentflow validate` does and refuses protected settings, and the dialog shows the diff.
// The field widgets serve two forms, each with its own scope ({edits, rows, update}): this repository's form, which
// saves to its pack, and Your settings (user_settings.js), which saves to your user file. A field's `target` says which.

const settings = { data: null, mode: "form", edits: new Map(), rows: new Map(), yamlDirty: false, request: 0 };  // `request`: the newest load
const keyId = (key) => JSON.stringify(key);

// One value in a canonical form (object keys sorted, `undefined` read as null), so two maps compare by content.
function canon(v) {
  if (v === undefined) return null;
  if (Array.isArray(v)) return v.map(canon);
  if (v && typeof v === "object") return Object.fromEntries(Object.keys(v).sort().map((k) => [k, canon(v[k])]));
  return v;
}
const sameValue = (a, b) => JSON.stringify(canon(a)) === JSON.stringify(canon(b));

// A value as a person writes it.
function shown(v) {
  if (v === null || v === undefined) return "not set";
  if (v === true) return "on";
  if (v === false) return "off";
  if (Array.isArray(v)) return v.length ? v.join(", ") : "none";
  if (typeof v === "object") return Object.entries(v).map(([k, x]) => k + ": " + x).join(", ");
  return String(v);
}

// The layer a value comes from, as a person names it.
function sourceText(source) {
  if (source === "engine") return "engine default";
  if (typeof source === "string" && source.startsWith("starter:")) return "starter " + source.slice(8);
  if (source === "user") return "your config";
  return "this pack";
}

// What the field's own file holds: nothing for a user field the file does not set, its value otherwise.
const baseOf = (field) => (field.target === "user" && !field.present ? null : field.value);
function valueOf(field, scope) {
  const edit = scope.edits.get(keyId(field.key));
  return edit ? edit.value : baseOf(field);
}

// The chip that says which layer a field's value comes from, and the one action the row offers.
function layerOf(field) {
  if (field.target === "user") {
    if (!field.present) return { chip: "unset", text: "not set", action: null };
    return field.readonly ? { chip: "mine", text: "set by you", action: null }
      : { chip: "mine", text: "set by you", action: "clear", actionText: "Clear mine" };
  }
  if (field.readonly) return field.source === "user" ? { chip: "user", text: "your config", action: null } : { chip: "note", text: "read only", action: null };
  if (field.present && field.inherited_source) {
    return sameValue(field.value, field.inherited)
      ? { chip: "same", text: "this pack = default", action: "remove", actionText: "Remove the line" }
      : { chip: "pack", text: "this pack", action: "default", actionText: "Use default (" + shown(field.inherited) + ")" };
  }
  if (field.present) return { chip: "pack", text: "this pack", action: null };
  const s = field.source;
  if (s === "engine" || (typeof s === "string" && s.startsWith("starter:"))) return { chip: "layer", text: sourceText(s), action: null };
  return { chip: "builtin", text: "built-in default", action: null };
}

// The note beside a changed row: what its edit did.
function editNote(field, edit) {
  if (edit.value === null) {
    if (field.inherited_source) return "line removed: uses " + shown(field.inherited);
    return field.target === "user" ? "cleared: each repository's own value applies" : "line removed";
  }
  return "was " + shown(baseOf(field));
}

function placeholderOf(field, scope) {
  const edit = scope.edits.get(keyId(field.key));
  if (field.target === "user" && !field.present && !edit && field.value !== null && field.value !== undefined) return "not set · repos use " + shown(field.value);
  if (edit && edit.value === null && field.inherited_source) return "line removed · uses " + shown(field.inherited);
  return field.optional || field.target === "user" ? "not set" : "";
}

// The id of the Your settings section that holds this key, or null.
function userSectionOf(userData, key) {
  const sections = (userData && userData.sections) || [];
  const hit = sections.find((sec) => (sec.fields || []).some((f) => sameValue(f.key, key)));
  return hit ? hit.id : null;
}

// A `lines` field's text as the list it sends: one trimmed entry per line, blank lines dropped.
const linesValue = (text) => String(text || "").split("\n").map((line) => line.trim()).filter(Boolean);

// The repository the form below Your settings is: the selected one, or on a page of one the only one listed.
function settingsRepoName() {
  const only = ui.repo === null && ui.repos && Array.isArray(ui.repos.repos) && ui.repos.repos.length === 1 ? ui.repos.repos[0].id : ui.repo;
  return repoName(only);
}

// The repository form's scope: its edits, its rows and its bar.
const repoScope = () => ({ edits: settings.edits, rows: settings.rows, update: updateSettingsBar });

function pendingCount() {
  return settings.mode === "form" ? settings.edits.size : (settings.yamlDirty ? 1 : 0);
}

function updateSettingsBar() {
  const n = pendingCount();
  const d = settings.data;
  $("set-review").disabled = n === 0;
  $("set-discard").disabled = settings.edits.size === 0 && !settings.yamlDirty;
  if (!d) return;
  const pending = settings.mode === "form" ? (n ? n + " unsaved change" + (n === 1 ? "" : "s") : "no unsaved changes")
    : (n ? "unsaved edits in the YAML" : "no unsaved edits");
  $("settings-status").textContent = pending + " · sha256 " + d.sha256.slice(0, 12);
}

// An edit exists only while the value differs from what the field's own file holds (nothing, for a user field your
// file does not set).
function setEdit(field, value, scope) {
  const id = keyId(field.key);
  if (sameValue(value, baseOf(field))) scope.edits.delete(id); else scope.edits.set(id, { key: field.key, value: value });
  refreshRow(field, scope, false);
  scope.update(field);
}

function undoEdit(field, scope) {
  scope.edits.delete(keyId(field.key));
  refreshRow(field, scope, true);
  scope.update(field);
}

function numberOf(input, kind) {
  if (input.value.trim() === "") return null;
  const value = Number(input.value);
  if (kind === "number") return Number.isFinite(value) ? value : input.value;  // a non-number stays text: the server refuses it
  return kind === "int" && Number.isInteger(value) ? value : (kind === "int" ? input.value : value);
}

// One map value as the server wants it: a number for an `int` or `number` map, text otherwise. `undefined` for an
// empty `number` value: its entry is left out, so the layers below decide it.
function mapValue(input, kind) {
  if (kind === "number") {
    const value = numberOf(input, "number");
    return value === null ? undefined : value;
  }
  return kind === "int" ? numberOf(input, "int") : input.value;
}

function mapInput(field, id, scope) {
  const rows = el("div", { class: "map-rows" });
  const pairs = Object.entries(valueOf(field, scope) || {});
  const isInt = field.value_kind === "int";
  const isNumeric = isInt || field.value_kind === "number";
  const collect = () => {
    const out = {};
    for (const row of rows.children) {
      const [k, v] = row.querySelectorAll("input");
      if (!k.value.trim()) continue;
      const value = mapValue(v, field.value_kind);
      if (value !== undefined) out[k.value.trim()] = value;
    }
    // Every row removed in Your settings deletes your key (and the parents it empties): an empty map would stay in
    // your file, and one for an agent a pack lacks keeps that repository from loading.
    const empty = field.target === "user" && Object.keys(out).length === 0;
    setEdit(field, empty ? null : out, scope);
  };
  const addRow = (key, value) => {
    const k = el("input", { type: "text", value: key, "aria-label": field.label + ": name", placeholder: "name", disabled: !!field.readonly });
    const v = el("input", { type: isNumeric ? "number" : "text", value: value === null || value === undefined ? "" : value,
      "aria-label": field.label + ": value", placeholder: "value", step: isInt ? "1" : (isNumeric ? "any" : null), min: field.min, disabled: !!field.readonly });
    const remove = el("button", { type: "button", text: "×", title: "Remove", "aria-label": "Remove " + (key || "row"), disabled: !!field.readonly,
      onclick: () => { row.remove(); collect(); } });
    const row = el("div", { class: "map-row" }, k, v, remove);
    k.addEventListener("input", collect);
    v.addEventListener("input", collect);
    rows.append(row);
    return k;
  };
  for (const [k, v] of pairs) addRow(k, v);
  const add = el("button", { type: "button", text: "+ Add an entry", disabled: !!field.readonly, onclick: () => addRow("", "").focus() });
  const hold = placeholderOf(field, scope);
  const unset = field.target === "user" && !pairs.length && hold !== "not set" && hold !== "" ? el("div", { class: "muted", text: hold }) : null;
  return el("div", { class: "full", id: id }, unset, rows, el("div", { class: "opts" }, add));
}

function fieldInput(field, id, scope) {
  const ro = !!field.readonly;
  const kind = field.kind;
  const edit = (value) => setEdit(field, value, scope);
  const current = valueOf(field, scope);
  const hold = placeholderOf(field, scope);
  if (kind === "bool" && field.target === "user") {
    const select = el("select", { id: id, disabled: ro },
      el("option", { value: "", text: hold || "not set" }), el("option", { value: "true", text: "on" }), el("option", { value: "false", text: "off" }));
    select.value = current === null || current === undefined ? "" : String(current);
    select.addEventListener("change", () => edit(select.value === "" ? null : select.value === "true"));
    return select;
  }
  if (kind === "bool") {
    const box = el("input", { type: "checkbox", id: id, disabled: ro });
    box.checked = current === true;
    box.addEventListener("change", () => edit(box.checked || baseOf(field) !== null ? box.checked : null));  // unset stays unset
    return el("label", { class: "switch" }, box, el("span", {}));
  }
  if (kind === "int" || kind === "number") {
    const input = el("input", { type: "number", id: id, min: field.min, max: field.max, step: kind === "int" ? "1" : "any",
      value: current === null || current === undefined ? "" : current, placeholder: hold, disabled: ro });
    input.addEventListener("input", () => edit(numberOf(input, kind)));
    return input;
  }
  if (kind === "enum") {
    const options = [...field.options];
    if (current !== null && current !== undefined && !options.includes(current)) options.unshift(current);
    const select = el("select", { id: id, disabled: ro }, options.map((o) => el("option", { value: o, text: o })));
    select.value = current === null || current === undefined ? "" : current;
    select.addEventListener("change", () => edit(select.value));
    return select;
  }
  if (kind === "list" && field.options) {
    const chosen = new Set(current || []);
    const boxes = field.options.map((o) => {
      const box = el("input", { type: "checkbox", disabled: ro });
      box.checked = chosen.has(o);
      box.dataset.option = o;
      return el("label", {}, box, o);
    });
    const group = el("div", { class: "checks", id: id, role: "group", "aria-label": field.label }, boxes);
    group.addEventListener("change", () => edit([...group.querySelectorAll("input")].filter((b) => b.checked).map((b) => b.dataset.option)));
    return group;
  }
  if (kind === "list" && field.lines) {  // one entry per line; cleared, an optional field sends null (your value is deleted)
    const box = el("textarea", { id: id, class: "lines", spellcheck: "false", placeholder: hold, disabled: ro });
    box.value = (current || []).join("\n");
    box.addEventListener("input", () => {
      const list = linesValue(box.value);
      edit(!list.length && field.optional ? null : list);
    });
    return box;
  }
  if (kind === "list") {
    const input = el("input", { type: "text", id: id, value: (current || []).join(", "), placeholder: "comma-separated", disabled: ro });
    input.addEventListener("input", () => edit(input.value.split(",").map((v) => v.trim()).filter(Boolean)));
    return input;
  }
  if (kind === "map") return mapInput(field, id, scope);
  const input = el("input", { type: "text", id: id, value: current === null || current === undefined ? "" : current,
    placeholder: hold, disabled: ro });
  input.addEventListener("input", () => edit(field.optional && !input.value.trim() ? null : input.value));
  return input;
}

// The side column of a row: its layer chip, then what an edit did and its undo, or the one action the layer offers.
function sideNodes(field, scope) {
  const layer = layerOf(field);
  const edit = scope.edits.get(keyId(field.key));
  const out = [el("span", { class: "layer " + layer.chip, text: layer.text })];
  if (edit) {
    out.push(el("span", { class: "was", text: editNote(field, edit) }),
      el("button", { type: "button", text: "↺ Undo", onclick: () => undoEdit(field, scope) }));
  } else if (layer.action) {
    out.push(el("button", { type: "button", text: layer.actionText, onclick: () => { setEdit(field, null, scope); refreshRow(field, scope, true); } }));
  }
  return out;
}

function refreshRow(field, scope, rebuild) {
  const entry = scope.rows.get(keyId(field.key));
  if (!entry) return;
  if (rebuild) { entry.row.replaceWith(fieldRow(field, scope)); return; }
  entry.row.classList.toggle("changed", scope.edits.has(keyId(field.key)));
  entry.side.replaceChildren(...sideNodes(field, scope));
}

function fieldRow(field, scope) {
  const id = (field.target === "user" ? "ucfg-" : "cfg-") + field.key.join("-").replace(/[^A-Za-z0-9_-]/g, "_");  // one page, two forms
  const dotted = field.key.join(".");
  const layer = layerOf(field);
  const label = field.kind === "map" || (field.kind === "list" && field.options)
    ? el("label", { text: field.label }) : el("label", { for: id, text: field.label });
  const copy = () => {
    const done = () => toast("Copied " + dotted);
    const fail = () => toast("Press Ctrl-C / ⌘C to copy " + dotted);
    try { navigator.clipboard.writeText(dotted).then(done, fail); } catch (e) { fail(); }
  };
  const left = el("div", { class: "left" }, el("div", { class: "lbl" }, label),
    field.help ? el("div", { class: "help", text: field.help }) : null,
    el("button", { type: "button", class: "key", text: dotted, onclick: copy }));
  const note = layer.chip === "note" || (layer.chip === "user" && !field.hint) ? el("div", { class: "sub", text: field.readonly }) : null;
  const ctl = el("div", { class: "ctl" }, fieldInput(field, id, scope), note);
  const side = el("div", { class: "side" }, ...sideNodes(field, scope));
  const over = field.hint && Object.prototype.hasOwnProperty.call(field, "pack_value")
    ? el("div", { class: "over" }, "Your user config sets ", el("b", { text: shown(field.value) }), " over this pack's ",
      el("b", { text: shown(field.pack_value) }), ". ",
      el("a", { text: "Change it in Your settings ▸", href: routeHash({ view: "settings", scope: "you",
        section: userSectionOf(userSettings.data, field.key), key: dotted }) }))
    : null;
  const row = el("div", { class: scope.edits.has(keyId(field.key)) ? "frow changed" : "frow" }, left, ctl, side, over);
  scope.rows.set(keyId(field.key), { row, side });
  return row;
}

function renderSettings() {
  const d = settings.data;
  if (!d) return;
  settings.rows.clear();
  $("settings-path").textContent = d.path;
  const from = d.protected_sources || {};
  $("settings-protected").textContent = "Protected, so only the file can change them: "
    + d.protected.map((k) => from[k] ? k + " (from " + from[k] + ")" : k).join("; ") + ".";
  const scope = repoScope();
  $("settings-form").replaceChildren(...d.sections.map((section) => el("div", { class: "set-section" },
    el("h3", { text: section.title }), el("p", { class: "muted", text: section.note }), section.fields.map((f) => fieldRow(f, scope)))));
  $("settings-yaml").value = d.text;
  updateSettingsBar();
}

function settingsMode(mode) {
  settings.mode = mode;
  $("settings-form").hidden = mode !== "form";
  $("settings-text").hidden = mode !== "yaml";
  $("set-mode-form").setAttribute("aria-pressed", String(mode === "form"));
  $("set-mode-yaml").setAttribute("aria-pressed", String(mode === "yaml"));
  updateSettingsBar();
}

async function loadSettings() {
  const request = ++settings.request;  // an older answer (another repository's, after a switch) is dropped
  try {
    const data = await api("/api/config");
    if (request !== settings.request) return;
    settings.data = data;
    settings.edits.clear();
    settings.yamlDirty = false;
    renderSettings();
  } catch (err) {
    if (request !== settings.request) return;
    $("settings-status").textContent = "Could not load the config: " + err.message;
  }
}

// Settings opened, or the repositories changed under it: the repository's form, or none when the page has no
// repository to show (an empty workspace), so nothing asks for a config that is not there.
function showRepoSettings() {
  const none = nothingToShow(ui.repos, ui.multi, ui.repo);
  $("settings-repo").hidden = none;
  if (none) {
    settings.request++;  // an answer still out is dropped
    settings.data = null;
    return;
  }
  const name = settingsRepoName();
  $("settings-repo-title").textContent = name ? "Repository: " + name : "This repository";
  loadSettings();
}

async function reviewSettings() {
  const d = settings.data;
  if (!d) return;
  const body = settings.mode === "form"
    ? { base_sha256: d.sha256, changes: [...settings.edits.values()] }
    : { base_sha256: d.sha256, text: $("settings-yaml").value };
  let result;
  try {
    result = await api("/api/config/preview", body);
  } catch (err) {
    toast("Not saved: " + err.message);
    return;
  }
  if (!result.changed) { toast("Nothing in the file changes"); return; }
  const issues = result.issues.map((i) => el("li", { class: i.level === "error" ? "st-bad" : "muted",
    text: i.level + " " + (i.path ? i.path + ": " : "") + i.message }));
  const verdict = result.ok ? "It validates." : "It does not validate: fix the errors below first.";
  dialog("Save config.yaml?", [
    el("p", { text: verdict, class: result.ok ? "st-ok" : "st-bad" }),
    diffNode(result.diff),
    issues.length ? el("ul", {}, issues) : null,
  ], async () => {
    if (!result.ok) { toast("Fix the errors first"); return false; }
    try {
      await api("/api/config/save", body);
    } catch (err) {
      toast("Save failed: " + err.message);
      return false;
    }
    toast("Saved: a running run takes it at its next phase");
    ui.workflow = null;  // the Workflow tab is built from the config
    await loadSettings();
    refreshAfter();
    return true;
  }, result.ok ? "Save" : "Close", true);
}

function discardSettings() {
  if (!confirm("Discard your unsaved changes?")) return;
  settings.edits.clear();
  settings.yamlDirty = false;
  renderSettings();
}

$("set-mode-form").addEventListener("click", () => settingsMode("form"));
$("set-mode-yaml").addEventListener("click", () => settingsMode("yaml"));
$("set-review").addEventListener("click", reviewSettings);
$("set-discard").addEventListener("click", discardSettings);
$("set-reload").addEventListener("click", () => {
  if ((settings.edits.size || settings.yamlDirty) && !confirm("Reload from the file and drop your unsaved changes?")) return;
  loadSettings();
});
$("settings-yaml").addEventListener("input", () => { settings.yamlDirty = $("settings-yaml").value !== (settings.data || {}).text; updateSettingsBar(); });
$("settings-yaml").addEventListener("keydown", (ev) => {
  if (ev.key !== "Tab" || ev.shiftKey) return;  // two spaces, as YAML indents; Shift+Tab still leaves the box
  ev.preventDefault();
  ev.target.setRangeText("  ", ev.target.selectionStart, ev.target.selectionEnd, "end");
  ev.target.dispatchEvent(new Event("input"));
});
