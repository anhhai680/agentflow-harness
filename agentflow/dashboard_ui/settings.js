"use strict";

// ------------------------------------------------------------------ settings

// The form sends only the fields that changed ({key, value}); the YAML tab sends the whole text. Either way the
// server checks the result as `agentflow validate` does and refuses protected settings, and the dialog shows the diff.
// The field widgets serve two forms, each with its own scope ({edits, rows, update}): this repository's form, which
// saves to its pack, and Your settings (user_settings.js), which saves to your user file. A field's `target` says which.

// `request`: the newest load; `failed`: its error text; `update` is set by settings_page.js (counts, nav and footer).
const settings = { data: null, edits: new Map(), rows: new Map(), issues: new Map(), yamlDirty: false, request: 0, failed: null, update: () => {} };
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
  if (s === "unset") return { chip: "unset", text: "not set", action: null };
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

// An edit exists only while the value differs from what the field's own file holds (nothing, for a user field your
// file does not set).
function setEdit(field, value, scope) {
  const id = keyId(field.key);
  if (sameValue(value, baseOf(field))) scope.edits.delete(id); else scope.edits.set(id, { key: field.key, value: value });
  if (scope.issues) scope.issues.delete(id);  // a preview's complaint is about the value that was sent, not this one
  refreshRow(field, scope, false);
  scope.update(field);
}

function undoEdit(field, scope) {
  scope.edits.delete(keyId(field.key));
  if (scope.issues) scope.issues.delete(keyId(field.key));
  refreshRow(field, scope, true);
  scope.update(field);
}

// ------------------------------------------------------------------ bounds the server enforces, checked as you type

const TEXT_MAX = 500;

// Why the server would refuse `value` for this field, or null. It mirrors config_edit._check_value: a number must be a
// finite whole number (`int`) within `min` (strictly above it with `exclusive_min`) and `max`; a text holds one line of up
// to 500 characters, and is not blank unless `allow_empty`; a map's values are checked as its `value_kind` (an `enum` map's
// values must each be one of its `options`).
function problemOf(field, value) {
  if (value === null || value === undefined) {
    return field.optional || field.target === "user" || field.inherited_source ? null : "needs a value";
  }
  const kind = field.kind;
  if (kind === "int" || kind === "number") {
    if (typeof value !== "number" || !Number.isFinite(value)) return kind === "int" ? "must be a whole number" : "must be a number";
    if (kind === "int" && !Number.isInteger(value)) return "must be a whole number";
    const low = field.min;
    if (low !== undefined && low !== null && (field.exclusive_min ? value <= low : value < low)) {
      return (field.exclusive_min ? "must be more than " : "must be at least ") + low;
    }
    if (field.max !== undefined && field.max !== null && value > field.max) return "must be at most " + field.max;
    return null;
  }
  if (kind === "text") {
    if (typeof value !== "string") return "must be text";
    if (!value.trim() && !(field.allow_empty && value === "")) return "needs a value";
    return value.includes("\n") || value.length > TEXT_MAX ? "must be one line of up to " + TEXT_MAX + " characters" : null;
  }
  if (kind === "map") {
    if (typeof value !== "object" || Array.isArray(value)) return "must map names to values";
    const inner = { kind: field.value_kind || "text", min: field.min, options: field.options };
    for (const v of Object.values(value)) {
      if (field.value_kind === "enum" && !(field.options || []).includes(v)) return "each value must be one of " + (field.options || []).join(", ");
      const problem = problemOf(inner, v);
      if (problem) return "each value " + problem;
    }
  }
  if (kind === "table") {
    if (typeof value !== "object" || Array.isArray(value)) return "must map names to rows";
    const columns = field.columns || [];
    const cell = { kind: field.value_kind || "number", min: field.min };
    for (const [name, row] of Object.entries(value)) {
      const plain = row !== null && typeof row === "object" && !Array.isArray(row);
      const unknown = plain ? Object.keys(row).find((c) => !columns.includes(c)) : undefined;
      if (unknown !== undefined) return name + " has an unknown column " + unknown;
      if (!plain || columns.some((c) => !Object.prototype.hasOwnProperty.call(row, c))) return name + " must hold exactly " + columns.join(", ");
      for (const column of columns) {
        const problem = problemOf(cell, row[column]);
        if (problem) return name + " " + column + " " + problem;
      }
    }
  }
  return null;
}

// What the row of `field` says is wrong: its edit's value out of bounds, else what the last preview said of the key. An
// edited field can have both (a value within bounds that the server's validation still refused); setEdit and undoEdit drop
// the preview's entry as soon as the value changes, so a stale one never sticks.
function rowProblem(field, scope) {
  const id = keyId(field.key);
  const edit = scope.edits.get(id);
  return (edit && problemOf(field, edit.value)) || (scope.issues && scope.issues.get(id)) || null;
}

// The preview's `error` issues, each given to the field its path names: the field whose dotted key equals the path, else
// the one with the longest key the path goes below (`agents.claude.models.build` is the `models` field). A path that names
// no field is left out (the dialog still lists it). Messages for one field are joined.
function issueKeys(issues, sections) {
  const fields = (sections || []).flatMap((s) => s.fields || []).map((f) => ({ id: keyId(f.key), dotted: f.key.join(".") }));
  const out = new Map();
  for (const issue of issues || []) {
    if (!issue || issue.level !== "error" || typeof issue.path !== "string" || !issue.path) continue;
    let hit = fields.find((f) => f.dotted === issue.path);
    if (!hit) {
      for (const f of fields) {
        if (issue.path.startsWith(f.dotted + ".") && (!hit || f.dotted.length > hit.dotted.length)) hit = f;
      }
    }
    if (hit) out.set(hit.id, out.has(hit.id) ? out.get(hit.id) + "; " + issue.message : String(issue.message));
  }
  return out;
}

// The edits whose value is out of bounds, in display order (a preview of them would only be refused).
function invalidEdits(sections, edits) {
  const out = [];
  for (const s of sections || []) {
    for (const f of s.fields || []) {
      const edit = edits.get(keyId(f.key));
      if (edit && problemOf(f, edit.value)) out.push({ section: s.id, key: f.key.join(".") });
    }
  }
  return out;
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
  const isEnum = field.value_kind === "enum";
  // An `enum` map's value control: a select of the field's options, a current value outside them listed first and marked
  // invalid, and a new row starting at the first option.
  const enumSelect = (value) => {
    const current = value === null || value === undefined || value === "" ? field.options[0] : value;
    const options = field.options.includes(current) ? [...field.options] : [current, ...field.options];
    const select = el("select", { "aria-label": field.label + ": value", "aria-invalid": options.length > field.options.length ? "true" : null,
      disabled: !!field.readonly }, options.map((o) => el("option", { value: o, text: o })));
    select.value = current;
    return select;
  };
  const collect = () => {
    const out = {};
    for (const row of rows.children) {
      const [k, v] = row.querySelectorAll("input, select");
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
    const v = isEnum ? enumSelect(value) : el("input", { type: isNumeric ? "number" : "text", value: value === null || value === undefined ? "" : value,
      "aria-label": field.label + ": value", placeholder: "value", step: isInt ? "1" : (isNumeric ? "any" : null), min: field.min, disabled: !!field.readonly });
    const remove = el("button", { type: "button", text: "×", title: "Remove", "aria-label": "Remove " + (key || "row"), disabled: !!field.readonly,
      onclick: () => { row.remove(); collect(); } });
    const row = el("div", { class: "map-row" }, k, v, remove);
    k.addEventListener("input", collect);
    v.addEventListener(isEnum ? "change" : "input", collect);
    rows.append(row);
    return k;
  };
  for (const [k, v] of pairs) addRow(k, v);
  const add = el("button", { type: "button", text: "+ Add an entry", disabled: !!field.readonly, onclick: () => addRow("", "").focus() });
  const hold = placeholderOf(field, scope);
  const unset = field.target === "user" && !pairs.length && hold !== "not set" && hold !== "" ? el("div", { class: "muted", text: hold }) : null;
  return el("div", { class: "full", id: id }, unset, rows, el("div", { class: "opts" }, add));
}

// A `table` field (the claude agent's prices): one row per name, one number cell per column. A row the layers below the
// file state (`inherited`, or every row when the file states none) can't be removed here, so it shows "inherited" instead
// of a button; a blank cell sends null, which the server refuses with its name, and a row with no name is left out.
function tableInput(field, id, scope) {
  const ro = !!field.readonly;
  const columns = field.columns || [];
  const current = valueOf(field, scope) || {};
  const below = new Set(Object.keys(field.present ? (field.inherited || {}) : (field.value || {})));
  const records = [];
  const body = el("tbody", {});
  const collect = () => {
    const out = {};
    for (const rec of records) {
      const name = rec.name.value.trim();
      if (!name) continue;
      out[name] = Object.fromEntries(columns.map((c, i) => [c, numberOf(rec.cells[i], "number")]));
    }
    setEdit(field, out, scope);
  };
  const addRow = (name, row, inherited) => {
    const nameInput = el("input", { type: "text", value: name, "aria-label": field.label + ": " + (name || "new model") + " name",
      placeholder: "model", disabled: ro || inherited });
    const cells = columns.map((c) => el("input", { type: "number", step: "any", min: field.min, value: row[c] === null || row[c] === undefined ? "" : String(row[c]),
      "aria-label": field.label + ": " + (name || "new model") + " " + c, disabled: ro }));
    const rec = { name: nameInput, cells: cells };
    const last = inherited ? el("span", { class: "muted", text: "inherited" })
      : el("button", { type: "button", text: "×", title: "Remove", "aria-label": "Remove " + (name || "row"), disabled: ro,
        onclick: () => { records.splice(records.indexOf(rec), 1); tr.remove(); collect(); } });
    const tr = el("tr", {}, el("td", {}, nameInput), ...cells.map((c) => el("td", {}, c)), el("td", {}, last));
    for (const input of [nameInput, ...cells]) input.addEventListener("input", collect);
    records.push(rec);
    body.append(tr);
    return nameInput;
  };
  for (const [name, row] of Object.entries(current)) addRow(name, row && typeof row === "object" ? row : {}, below.has(name));
  const head = el("thead", {}, el("tr", {}, el("th", { text: "model" }), ...columns.map((c) => el("th", { text: c })), el("th", { text: "" })));
  const table = el("table", { class: "map-table" }, head, body);
  const add = el("button", { type: "button", text: "+ Add a model", disabled: ro, onclick: () => addRow("", {}, false).focus() });
  return el("div", { class: "full", id: id }, table, el("div", { class: "opts" }, add));
}

// `aria` names the control when no label sits beside it (a table cell).
function fieldInput(field, id, scope, aria) {
  const picker = pickerOf(field);  // folder_picker.js: the workspace's path lists and default repository
  if (picker === "default") return defaultSelect(field, id, scope);
  if (picker) return pathListInput(field, id, scope, picker);
  const ro = !!field.readonly;
  const kind = field.kind;
  const edit = (value) => setEdit(field, value, scope);
  const current = valueOf(field, scope);
  const hold = placeholderOf(field, scope);
  if (kind === "bool" && field.target === "user") {
    const select = el("select", { id: id, "aria-label": aria, disabled: ro },
      el("option", { value: "", text: hold || "not set" }), el("option", { value: "true", text: "on" }), el("option", { value: "false", text: "off" }));
    select.value = current === null || current === undefined ? "" : String(current);
    select.addEventListener("change", () => {
      edit(select.value === "" ? null : select.value === "true");
      if (keyId(field.key) === GHE_ON_KEY) { gheSwitched(select.value === "true"); renderSettingsPage(); }  // the connections panel comes or goes
    });
    return select;
  }
  if (kind === "bool") {
    const box = el("input", { type: "checkbox", id: id, "aria-label": aria, disabled: ro });
    box.checked = current === true;
    box.addEventListener("change", () => edit(box.checked || baseOf(field) !== null ? box.checked : null));  // unset stays unset
    return el("label", { class: "switch" }, box, el("span", {}));
  }
  if (kind === "int" || kind === "number") {
    const input = el("input", { type: "number", id: id, "aria-label": aria, min: field.min, max: field.max, step: kind === "int" ? "1" : "any",
      value: current === null || current === undefined ? "" : current, placeholder: hold, disabled: ro });
    input.addEventListener("input", () => edit(numberOf(input, kind)));
    return input;
  }
  if (kind === "enum") {
    const options = [...field.options];
    if (current !== null && current !== undefined && !options.includes(current)) options.unshift(current);
    const select = el("select", { id: id, "aria-label": aria, disabled: ro }, options.map((o) => el("option", { value: o, text: o })));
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
    const box = el("textarea", { id: id, "aria-label": aria, class: "lines", spellcheck: "false", placeholder: hold, disabled: ro });
    box.value = (current || []).join("\n");
    box.addEventListener("input", () => {
      const list = linesValue(box.value);
      edit(!list.length && field.optional ? null : list);
    });
    return box;
  }
  if (kind === "list") {
    const input = el("input", { type: "text", id: id, "aria-label": aria, value: (current || []).join(", "), placeholder: "comma-separated", disabled: ro });
    input.addEventListener("input", () => edit(input.value.split(",").map((v) => v.trim()).filter(Boolean)));
    return input;
  }
  if (kind === "map") return mapInput(field, id, scope);
  if (kind === "table") return tableInput(field, id, scope);
  if (kind === "records") {  // the connections: user_settings.js (Azure DevOps), ghe_settings.js (GitHub Enterprise)
    return keyId(field.key) === GHE_CONN_KEY ? gheRecordsInput(field, id, scope) : recordsInput(field, id, scope);
  }
  const input = el("input", { type: "text", id: id, "aria-label": aria, value: current === null || current === undefined ? "" : current,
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

// A section's fields as a table: columns and rows in order of first appearance, each row's cells in column order (null where
// the row has no field). Only the fields' own `row` and `column` build it, never a key or a title; one field without a text
// `row` or `column` gives null, and the section is drawn as plain rows.
function tableOf(fields) {
  const columns = [];
  const rows = [];
  for (const f of fields) {
    if (!f || typeof f.row !== "string" || typeof f.column !== "string") return null;
    if (!columns.includes(f.column)) columns.push(f.column);
    if (!rows.some((r) => r.name === f.row)) rows.push({ name: f.row, cells: [] });
  }
  for (const r of rows) {
    r.cells = columns.map((c) => fields.find((f) => f.row === r.name && f.column === c) || null);
  }
  return { columns: columns, rows: rows };
}

function refreshRow(field, scope, rebuild) {
  const entry = scope.rows.get(keyId(field.key));
  if (!entry) return;
  if (!entry.side) {  // a table cell: its row only shows whether any of its fields has an edit, and no cell is ever rebuilt
    entry.row.classList.toggle("changed", entry.group.some((f) => scope.edits.has(keyId(f.key))));
    return;
  }
  if (rebuild) { entry.row.replaceWith(fieldRow(field, scope, entry.words)); return; }
  const problem = rowProblem(field, scope);
  entry.row.classList.toggle("changed", scope.edits.has(keyId(field.key)));
  entry.row.classList.toggle("invalid", !!problem);
  entry.side.replaceChildren(...sideNodes(field, scope));
  if (entry.err) {
    entry.err.replaceChildren(...(problem ? [problem] : []));
    entry.err.hidden = !problem;
  }
}

// What `props` and `text` make as one element: with `words`, the text's pieces (a `mark` per hit, the rest plain text); without,
// the element's own `text`. The text only ever reaches the page as text, so a word that looks like markup is shown, never parsed.
function markedEl(tag, props, text, words) {
  if (!words || !words.length) return el(tag, { ...props, text: text });
  return el(tag, props, ...hitParts(text, words).map(([part, hit]) => (hit ? el("mark", { class: "hit", text: part }) : part)));
}

// `words` (the page's search, already split by `matchWords`) marks what each matches in the label and the key.
function fieldId(field) {
  return (field.target === "user" ? "ucfg-" : "cfg-") + field.key.join("-").replace(/[^A-Za-z0-9_-]/g, "_");  // one page, two forms
}

function fieldRow(field, scope, words) {
  if (field.hidden) return null;  // a field the page does not draw yet (the catalog still lists it); callers skip null
  const id = fieldId(field);
  const dotted = field.key.join(".");
  const layer = layerOf(field);
  const label = field.kind === "map" || field.kind === "table" || (field.kind === "list" && field.options)
    ? markedEl("label", {}, field.label, words) : markedEl("label", { for: id }, field.label, words);
  const copy = () => {
    const done = () => toast("Copied " + dotted);
    const fail = () => toast("Press Ctrl-C / ⌘C to copy " + dotted);
    try { navigator.clipboard.writeText(dotted).then(done, fail); } catch (e) { fail(); }
  };
  const left = el("div", { class: "left" }, el("div", { class: "lbl" }, label),
    field.help ? el("div", { class: "help", text: field.help }) : null,
    markedEl("button", { type: "button", class: "key", onclick: copy }, dotted, words));
  const note = layer.chip === "note" || (layer.chip === "user" && !field.hint) ? el("div", { class: "sub", text: field.readonly }) : null;
  const problem = rowProblem(field, scope);
  const err = el("div", { class: "err", "aria-live": "polite" }, problem);
  err.hidden = !problem;
  const ctl = el("div", { class: "ctl" }, fieldInput(field, id, scope), note, err);
  const side = el("div", { class: "side" }, ...sideNodes(field, scope));
  const over = field.hint && Object.prototype.hasOwnProperty.call(field, "pack_value")
    ? el("div", { class: "over" }, "Your user config sets ", el("b", { text: shown(field.value) }), " over this pack's ",
      el("b", { text: shown(field.pack_value) }), ". ",
      el("a", { text: "Change it in Your settings ▸", href: routeHash({ view: "settings", scope: "you",
        section: userSectionOf(userSettings.data, field.key), key: dotted }) }))
    : null;
  const state = ["frow"].concat(scope.edits.has(keyId(field.key)) ? ["changed"] : [], problem ? ["invalid"] : []);
  const row = el("div", { class: state.join(" ") }, left, ctl, side, over);
  scope.rows.set(keyId(field.key), { row, side, err, ctl, words });
  return row;
}

// The edits of a scope that still apply to the data a reload brought: a map in the order the edits were made, `{key, value}` each.
// Dropped: an edit whose field is gone or now read only, one the file already holds (it equals what the field's own file
// has), and a removal of a pack line that is no longer there.
function keptEdits(edits, data) {
  const fields = new Map();
  for (const sec of (data && data.sections) || []) {
    for (const f of sec.fields || []) fields.set(keyId(f.key), f);
  }
  const kept = new Map();
  for (const [id, edit] of edits) {
    const field = fields.get(id);
    if (!field || field.readonly) continue;
    if (sameValue(edit.value, baseOf(field))) continue;
    if (edit.value === null && field.target !== "user" && !field.present) continue;
    kept.set(id, { key: edit.key, value: edit.value });
  }
  return kept;
}

async function loadSettings() {
  const request = ++settings.request;  // an older answer (another repository's, after a switch) is dropped
  try {
    const data = await api("/api/config");
    if (request !== settings.request) return;
    settings.data = data;
    $("settings-yaml").value = data.text;
    settings.failed = null;
    settings.edits.clear();
    settings.issues.clear();
    settings.yamlDirty = false;
  } catch (err) {
    if (request !== settings.request) return;
    settings.failed = "Could not load the config: " + err.message;
  }
  renderSettingsPage();
}

// Settings opened, or the repositories changed under it: the repository's form, or none when the page has no
// repository to show (an empty workspace), so nothing asks for a config that is not there.
function showRepoSettings() {
  if (nothingToShow(ui.repos, ui.multi, ui.repo)) {
    settings.request++;  // an answer still out is dropped
    settings.data = null;
    renderSettingsPage();
    return;
  }
  loadSettings();
}

// What a preview and a save send for this repository's file: the fields that changed while any did (the text cannot be
// edited then, see guardOf), the whole text once it was edited, or nothing.
function settingsBody() {
  const d = settings.data;
  if (!d) return null;
  if (settings.edits.size) return { base_sha256: d.sha256, changes: [...settings.edits.values()] };
  if (settings.yamlDirty) return { base_sha256: d.sha256, text: $("settings-yaml").value };
  return null;
}

async function reviewSettings() {
  const body = settingsBody();
  if (!body) return;
  const sections = settings.data.sections;
  if (invalidEdits(sections, settings.edits).length) { toast("Fix the marked fields first"); return; }
  let result;
  try {
    result = await api("/api/config/preview", body);
  } catch (err) {
    if (err.status === 409) { conflictDialog("repo", err.message); return; }
    toast("Not saved: " + err.message);
    return;
  }
  if (!result.changed) { toast("Nothing in the file changes"); return; }
  settings.issues = issueKeys(result.issues || [], sections);  // the rows say what the preview refused
  renderSettingsPage();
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
      if (err.status === 409) { $("dlg").close(); conflictDialog("repo", err.message); return false; }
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
  loadSettings();  // the file is read again: its edits are dropped and the rows drawn anew
}

$("settings-yaml").addEventListener("input", () => { settings.yamlDirty = $("settings-yaml").value !== (settings.data || {}).text; settingsEdited(null); });
$("settings-yaml").addEventListener("keydown", (ev) => {
  if (ev.key !== "Tab" || ev.shiftKey) return;  // two spaces, as YAML indents; Shift+Tab still leaves the box
  ev.preventDefault();
  ev.target.setRangeText("  ", ev.target.selectionStart, ev.target.selectionEnd, "end");
  ev.target.dispatchEvent(new Event("input"));
});
