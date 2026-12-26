"use strict";

// ------------------------------------------------------------------ the Settings page: addresses and remembered places

// The page keeps, per scope ("you": Your settings, "repo": the repository's pack), the section the reader was on and the
// nav groups they left open. These helpers are pure: they read no storage, no route and no element.

const SETTINGS_PLACES_KEY = "agentflow-settings";
const SETTINGS_SCOPES = ["you", "repo"];
// Sections the pack scope has besides the ones the server's form lists; they belong to no nav group.
const SETTINGS_FIXED_SECTIONS = ["protected", "yaml"];

const isText = (value) => typeof value === "string";

// A Place is `{section, open}`: the last section (or null) and the open group ids (or null: never recorded).
function readPlace(raw) {
  const place = { section: null, open: null };
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return place;
  if (isText(raw.section)) place.section = raw.section;
  if (Array.isArray(raw.open)) place.open = raw.open.filter(isText).filter((id, i, all) => all.indexOf(id) === i);
  return place;
}

// What localStorage held under SETTINGS_PLACES_KEY, whatever it is: `{you: Place, repo: Place}`.
function readPlaces(text) {
  let data = null;
  try { data = JSON.parse(text); } catch (err) { data = null; }
  if (!data || typeof data !== "object" || Array.isArray(data)) data = {};
  return { you: readPlace(data.you), repo: readPlace(data.repo) };
}

// The scope a route opens on: a wanted one the page can show, else the repository's pack when there is a repository.
function pickScope(wanted, haveRepo) {
  if (wanted === "you") return "you";
  if (wanted === "repo" && haveRepo) return "repo";
  return haveRepo ? "repo" : "you";
}

// The section to show: a known `wanted` wins; no `wanted` takes a known `remembered`; anything else, the first section.
// An unknown `wanted` falls to the first section, never to the remembered one.
function pickSection(scope, sections, wanted, remembered) {
  const ids = sections.map((s) => s.id).concat(scope === "repo" ? SETTINGS_FIXED_SECTIONS : []);
  if (wanted !== null && wanted !== undefined) return ids.includes(wanted) ? wanted : (sections.length ? sections[0].id : null);
  if (remembered !== null && remembered !== undefined && ids.includes(remembered)) return remembered;
  return sections.length ? sections[0].id : null;
}

// What the page shows for `route` ({section, key}) given what it remembers: the section, its group (null for Protected
// and YAML), the open groups (in nav order) and whether the address must be rewritten to the section shown. A move
// (another section, or a key to focus) opens the section's group and keeps the rest; on a narrow screen it keeps only that.
function settle(place, scope, route, sections, groupIds, narrow) {
  const section = pickSection(scope, sections, route.section, place.section);
  const found = sections.find((s) => s.id === section);
  const group = found && groupIds.includes(found.group) ? found.group : null;
  const moved = section !== place.section || !!route.key;
  let open = place.open === null ? [] : place.open.filter((id) => groupIds.includes(id));
  if (group !== null && (place.open === null || moved) && !open.includes(group)) open = open.concat([group]);
  if (narrow && moved) open = group === null ? [] : [group];
  return { section: section, group: group, open: groupIds.filter((id) => open.includes(id)), rewrite: section !== route.section };
}

// `open` with `id` flipped (a heading click), in nav order.
function toggleOpen(open, id, groupIds) {
  const next = open.includes(id) ? open.filter((x) => x !== id) : open.concat([id]);
  return groupIds.filter((g) => next.includes(g));
}

// The one dot a nav entry or group heading shows: "bad" beats "pend" beats none.
function dotOf(marks) {
  if (marks.includes("bad")) return "bad";
  return marks.includes("pend") ? "pend" : null;
}

// ------------------------------------------------------------------ pure helpers of the page

// A section's counts and mark: how many of its fields the file sets, how many it has, "bad" when `bad` holds for any of
// them (a field with a problem), else "pend" when any holds an unsaved edit (`edits` is a scope's Map, keyed by the field's key).
function sectionMarks(section, edits, bad) {
  const fields = (section.fields || []).filter((f) => !f.hidden);  // a hidden field is never drawn, so never counted
  const dot = bad && fields.some(bad) ? "bad" : (fields.some((f) => edits.has(JSON.stringify(f.key))) ? "pend" : null);
  return { set: fields.filter((f) => f.present).length, total: fields.length, dot: dot };
}

// Every field of the model that has a problem (an edit out of bounds, or a preview's issue), in display order.
function problemFields(model) {
  return model.sections.flatMap((s) => s.fields.filter((f) => rowProblem(f, model.obj)).map((f) => ({ section: s.id, key: f.key.join(".") })));
}

// How many changes a scope holds that are not saved: the field edits, and the text when it was edited.
const pendingOf = (edits, yamlDirty) => edits.size + (yamlDirty ? 1 : 0);

// Whether showing the page must read the scope's file: on entering the page or with no data, and nothing is unsaved.
const needsLoad = (entering, scope) => (entering || !scope.data) && !scope.edits.size && !scope.yamlDirty;

// The footer's status line. `problem` (a file that cannot be written) leads it; the sha is the file's, or says it is not there.
function footLine(info) {
  const head = info.text ? "Unsaved edits in the text → " + info.file
    : info.pending > 0 ? info.pending + " unsaved change" + (info.pending === 1 ? "" : "s") + " → " + info.file
      : "No unsaved changes · " + info.file + " · " + (info.sha ? "sha256 " + String(info.sha).slice(0, 12) : "the file does not exist yet");
  return info.problem ? info.problem + " · " + head : head;
}

// The footer's link to the other scope's unsaved changes, or null when it has none. `scope` is the one being shown.
function otherLine(scope, n) {
  if (!n) return null;
  return n + " unsaved in " + (scope === "repo" ? "Your settings" : "the repository") + " ▸";
}

// A section's note; a section with a workspace list also says that a dashboard that does not rescan takes a change after a restart.
function sectionNote(section, rescans) {
  const base = isText(section.note) ? section.note : "";
  const workspace = (section.fields || []).some((f) => Array.isArray(f.key) && f.key[0] === "workspace" && f.kind === "list");
  if (!workspace || rescans !== false) return base;
  return (base ? base + " " : "") + "This dashboard serves one repository, so it takes a workspace change only after a restart.";
}

const PACK_HOW = "edit .agentflow/config.yaml, commit, push";

// The protected keys, each with the layer it comes from (as `sourceText` says it) and the one way to change it. A key the
// server names no source for comes from this pack.
function protectedRows(data) {
  const names = Array.isArray(data.protected) ? data.protected.filter(isText) : [];
  const sources = data.protected_sources && typeof data.protected_sources === "object" ? data.protected_sources : {};
  return names.map((name) => {
    const source = isText(sources[name]) ? sources[name] : "project";
    const chip = source === "user" ? "user" : (source === "engine" || source.startsWith("starter:") ? "layer" : "pack");
    return { key: name, from: sourceText(source), chip: chip, how: source === "user" ? "edit your user config by hand" : PACK_HOW };
  });
}

// What stops a section of the repository's page from changing the file: the text editor saves the whole file, so it waits
// while form edits do ("form-waits"), and a form section waits while the text holds edits ("text-waits"). Protected has no
// control, so nothing waits on it.
function guardOf(section, formEdits, yamlDirty) {
  if (section === "yaml") return formEdits > 0 ? "form-waits" : null;
  if (section === "protected") return null;
  return yamlDirty ? "text-waits" : null;
}

// Cmd-S or Ctrl-S, with no other modifier.
const isSaveKey = (ev) => !!(ev.metaKey || ev.ctrlKey) && !ev.altKey && !ev.shiftKey && String(ev.key).toLowerCase() === "s";

// Whether closing or reloading the tab would lose something: field edits, text edits, or Your settings' field edits.
const anyUnsaved = (repoEdits, yamlDirty, userEdits) => repoEdits > 0 || !!yamlDirty || userEdits > 0;

// ------------------------------------------------------------------ find and filter

// The words of a search: lowercased, split on whitespace, empty ones dropped. The text is only ever compared with
// `indexOf`: it is never a pattern, a selector or markup.
const matchWords = (q) => String(q === null || q === undefined ? "" : q).toLowerCase().split(/\s+/).filter(Boolean);

// Whether `words` all match the field: each is a part of the label, the dotted key, the help, the section's title or the
// group's title. No words match everything.
function fieldMatches(field, section, group, words) {
  if (!words.length) return true;
  const text = [field.label, Array.isArray(field.key) ? field.key.join(".") : "", field.help, section && section.title, group && group.title]
    .map((part) => (isText(part) ? part.toLowerCase() : ""));
  return words.every((word) => text.some((part) => part.indexOf(word) !== -1));
}

// `text` cut into [piece, isHit] pairs, left to right: at each place the longest word that starts there is a hit, whatever
// the case, and the piece keeps the letters the text has.
function hitParts(text, words) {
  const whole = String(text);
  const low = whole.toLowerCase();
  if (low.length !== whole.length) return [[whole, false]];  // a letter that changes length when lowercased: offsets would not line up
  const longest = words.filter(Boolean).sort((a, b) => b.length - a.length);
  const out = [];
  let plain = "";
  let at = 0;
  while (at < whole.length) {
    const word = longest.find((w) => low.startsWith(w, at));
    if (word === undefined) { plain += whole[at]; at += 1; continue; }
    if (plain) out.push([plain, false]);
    plain = "";
    out.push([whole.slice(at, at + word.length), true]);
    at += word.length;
  }
  if (plain) out.push([plain, false]);
  return out;
}

// The groups a filter shows open: those with a visible field (`counts` by group id), then the reader's own clicks
// (`temp`, [id, open] pairs, the latest last), in nav order.
function filterOpen(groupIds, counts, temp) {
  const open = new Set(groupIds.filter((id) => counts[id] > 0));
  for (const [id, on] of temp) { if (on) open.add(id); else open.delete(id); }
  return groupIds.filter((id) => open.has(id));
}

// "/" outside a place the reader types in, with no modifier.
function isFindKey(ev) {
  if (ev.key !== "/" || ev.metaKey || ev.ctrlKey || ev.altKey) return false;
  const target = ev.target || {};
  return !["INPUT", "TEXTAREA", "SELECT"].includes(String(target.tagName).toUpperCase()) && !target.isContentEditable;
}

// ------------------------------------------------------------------ the page

// `want` is the route waiting to be applied (null once settled); `section` is the one drawn; `key` is a field to focus once.
// `q` and `show` are the search text and the filter ("set" or "changed") of the address; `temp` holds the nav headings the
// reader clicked while they were on, as [group id, open] pairs: it is not remembered.
const settingsPage = { scope: null, section: null, key: null, want: null, q: null, show: null, temp: [],
  places: { you: readPlace(null), repo: readPlace(null) } };
try { settingsPage.places = readPlaces(localStorage.getItem(SETTINGS_PLACES_KEY)); } catch (err) { /* storage refused: nothing is remembered */ }

function savePlaces() {
  try { localStorage.setItem(SETTINGS_PLACES_KEY, JSON.stringify(settingsPage.places)); } catch (err) { /* storage refused */ }
}

const settingsHaveRepo = () => !nothingToShow(ui.repos, ui.multi, ui.repo);
const settingsScopeObject = (scope) => (scope === "repo" ? settings : userSettings);
// The address of a section: it carries the page's search and filter unless `extra` ({q, show, key}) says otherwise.
const settingsLink = (scope, section, extra) => routeHash({ view: "settings", scope: scope, section: section, key: null,
  q: settingsPage.q, show: settingsPage.show, ...extra });
const settingsFiltering = () => !!(settingsPage.q || settingsPage.show);

// The fields of `section` the page's filter and search leave visible: `show` "set" keeps what the file states, "changed"
// what the scope holds an unsaved edit for, and every word of the search must match (see `fieldMatches`).
function visibleFields(model, section, words) {
  const group = model.groups.find((g) => g.id === section.group);
  const show = settingsPage.show;
  return section.fields.filter((f) => !f.hidden && (show === "set" ? !!f.present : show === "changed" ? model.obj.edits.has(keyId(f.key)) : true)
    && fieldMatches(f, section, group, words));
}

// What the scope's data draws: its groups and sections, each with a usable id and a group that exists (a section whose
// group is missing goes in one added group), and its fields read-only when the file cannot be written.
function settingsModel(scope) {
  const obj = settingsScopeObject(scope);
  const data = obj.data;
  if (!data) return null;
  const groups = (Array.isArray(data.groups) ? data.groups : []).filter((g) => g && isText(g.id)).map((g) => ({ id: g.id, title: isText(g.title) ? g.title : g.id }));
  const locked = scope === "you" && data.editable === false;
  const textHolds = scope === "repo" && !obj.edits.size && obj.yamlDirty;  // the text editor holds unsaved edits: the form waits
  const sections = (Array.isArray(data.sections) ? data.sections : []).filter((s) => s && typeof s === "object").map((s, i) => ({
    id: isText(s.id) ? s.id : "section-" + i, group: groups.some((g) => g.id === s.group) ? s.group : null,
    title: isText(s.title) ? s.title : (isText(s.id) ? s.id : "Settings"), note: s.note, layout: s.layout === "table" ? "table" : null,
    fields: (Array.isArray(s.fields) ? s.fields : []).map((f) => (locked ? { ...f, readonly: f.readonly || data.error || "read only" }
      : (textHolds ? { ...f, readonly: "the text editor holds unsaved edits" } : f))),
  }));
  if (sections.some((s) => s.group === null)) {
    groups.push({ id: "ungrouped", title: groups.length ? "Other" : "Settings" });
    sections.forEach((s) => { if (s.group === null) s.group = "ungrouped"; });
  }
  return { scope: scope, obj: obj, data: data, groups: groups, groupIds: groups.map((g) => g.id), sections: sections };
}

// `focusGroup` names the heading to give the cursor back to after a click redrew the nav.
function renderSettingsNav(model, focusGroup) {
  const nav = $("set-nav");
  if (!model) { nav.replaceChildren(); return; }
  const place = settingsPage.places[model.scope];
  const filtering = settingsFiltering();
  const words = matchWords(settingsPage.q);
  const edits = model.obj.edits;
  const dot = (mark) => (mark ? el("span", { class: mark === "bad" ? "bad-dot" : "pend", title: mark === "bad" ? "Needs a fix" : "Unsaved changes" }) : null);
  const bad = (f) => !!rowProblem(f, model.obj);
  // While a search or a filter is on, a section's count is its visible fields, and the groups with one are the open ones.
  const shown = new Map(model.sections.map((s) => [s.id, filtering ? visibleFields(model, s, words).length : 0]));
  const counts = {};
  for (const group of model.groups) counts[group.id] = model.sections.filter((s) => s.group === group.id).reduce((n, s) => n + shown.get(s.id), 0);
  const open = filtering ? filterOpen(model.groupIds, counts, settingsPage.temp) : (place.open || []);
  const link = (id, title, marks, n) => el("a", { href: settingsLink(model.scope, id, id === "protected" || id === "yaml" ? { q: null, show: null } : undefined),
    class: filtering && shown.get(id) === 0 ? "dim" : null, "aria-current": id === settingsPage.section ? "page" : null },
  title, dot(marks.dot), el("span", { class: "n", text: n !== undefined ? n : filtering ? String(shown.get(id)) : marks.set + "/" + marks.total }));
  const out = [];
  const heads = new Map();
  for (const group of model.groups) {
    const marks = model.sections.filter((s) => s.group === group.id).map((s) => ({ s: s, m: sectionMarks(s, edits, bad) }));
    const isOpen = open.includes(group.id);
    const listId = "set-ng-" + model.scope + "-" + group.id;
    const head = el("button", { type: "button", class: filtering && counts[group.id] === 0 ? "gh dim" : "gh", "data-g": group.id, "aria-expanded": String(isOpen),
      "aria-controls": listId, onclick: () => {
        if (filtering) settingsPage.temp = settingsPage.temp.filter(([id]) => id !== group.id).concat([[group.id, !isOpen]]);  // not remembered
        else { place.open = toggleOpen(place.open || [], group.id, model.groupIds); savePlaces(); }
        renderSettingsNav(model, group.id);
      } }, el("span", { class: "chev", text: "▸" }), group.title, isOpen ? null : dot(dotOf(marks.map((x) => x.m.dot))),
    el("span", { class: "n", text: filtering ? String(counts[group.id]) : marks.reduce((n, x) => n + x.m.set, 0) + "/" + marks.reduce((n, x) => n + x.m.total, 0) }));
    heads.set(group.id, head);
    const list = el("div", { class: "gl", id: listId }, ...marks.map((x) => link(x.s.id, x.s.title, x.m)));
    list.hidden = !isOpen;
    out.push(head, list);
  }
  if (model.scope === "repo") {
    const keys = Array.isArray(model.data.protected) ? model.data.protected.length : 0;
    out.push(el("hr", {}), link("protected", "🔒 Protected", { dot: null }, String(keys)),
      link("yaml", "config.yaml as text", { dot: model.obj.yamlDirty ? "pend" : null }, ""));
  }
  nav.replaceChildren(...out);
  if (focusGroup !== undefined && heads.has(focusGroup)) heads.get(focusGroup).focus();
}

function protectedNode(model) {
  const rows = protectedRows(model.data);
  return el("section", { class: "panel sec", id: "set-sec-repo-protected" },
    el("div", { class: "sh" }, el("h3", { text: "Protected settings" }),
      el("p", { text: "Commands, fences and paths the runner reads or writes. The dashboard token must not be able to weaken them, so only config.yaml changes them, through git." })),
    el("table", {}, el("thead", {}, el("tr", {}, el("th", { text: "Key" }), el("th", { text: "Comes from" }), el("th", { text: "How to change it" }))),
      el("tbody", {}, ...rows.map((r) => el("tr", {}, el("td", {}, el("code", { text: r.key })),
        el("td", {}, el("span", { class: "layer " + r.chip, text: r.from })), el("td", { text: r.how }))))));
}

// The YAML entry while form edits are unsaved: the text would drop them, so it asks what to do with them first.
function formWaitsNode() {
  const n = settings.edits.size;
  const discard = () => {
    if (!confirm("Discard your unsaved form changes?")) return;
    settings.edits.clear();
    renderSettingsPage();
  };
  return el("section", { class: "panel sec", id: "set-sec-repo-yaml" },
    el("div", { class: "sh" }, el("h3", { text: "config.yaml as text" }),
      el("p", { text: n + " form change" + (n === 1 ? " is" : "s are") + " waiting. The text editor saves the whole file, so it would drop them. Save or discard them first." })),
    el("div", { class: "opts" }, el("button", { type: "button", class: "primary", text: "Review and save the form's changes", onclick: () => reviewSettings() }),
      el("button", { type: "button", text: "Discard them", onclick: discard })));
}

// A form section while the text holds edits: its controls are read only (see `settingsModel`) under this banner.
function textWaitsNode() {
  const discard = () => {
    if (!confirm("Discard your unsaved edits in the text?")) return;
    $("settings-yaml").value = (settings.data || {}).text;
    settings.yamlDirty = false;
    renderSettingsPage();
  };
  return el("div", { class: "sec banner", role: "note" },
    el("p", { text: "Unsaved edits in the text are waiting. The form can't change the file until they are saved or discarded." }),
    el("div", { class: "opts" }, el("button", { type: "button", class: "primary", text: "Review and save the text", onclick: () => reviewSettings() }),
      el("button", { type: "button", text: "Discard the text", onclick: discard })));
}

// A section is drawn as one table only when it asks for one, nothing narrows the page (a search or a filter draws plain
// rows), no field of it holds a problem (the inline message needs a row), and its fields all name a row and a column.
function useTable(section, filtering, hasProblem) {
  return section.layout === "table" && !filtering && !hasProblem && tableOf(section.fields) !== null;
}

// The section's fields as `table.matrix`: one row per `row`, one column per `column`, a control in each cell. A cell is
// registered like a row, with no side and no message: it keeps its row's `changed` mark and is never rebuilt.
function tableNode(model, section) {
  const { columns, rows } = tableOf(section.fields);
  const last = columns.length - 1;
  const head = el("thead", {}, el("tr", {}, el("th", {}),
    ...columns.map((c, i) => el("th", i < last ? { class: "c", text: c } : { text: c }))));
  const body = rows.map((r) => {
    const group = r.cells.filter((f) => f);
    const cells = r.cells.map((f, i) => {
      const props = i < last ? { class: "c" } : {};
      if (!f) return el("td", props);
      const input = fieldInput(f, fieldId(f), model.obj, f.label);
      return el("td", props, f.kind === "map" ? el("details", {}, el("summary", { text: shown(valueOf(f, model.obj)) }), input) : input);
    });
    const tr = el("tr", group.some((f) => model.obj.edits.has(keyId(f.key))) ? { class: "changed" } : {},
      el("td", {}, el("b", { text: r.name })), ...cells);
    r.cells.forEach((f, i) => { if (f) model.obj.rows.set(keyId(f.key), { row: tr, side: null, err: null, ctl: cells[i], group: group }); });
    return tr;
  });
  return el("table", { class: "matrix" }, head, el("tbody", {}, ...body));
}

// `fields` (default: all of the section's) are the rows to draw, `words` the search words to mark in them.
function sectionNode(model, section, words, fields) {
  const group = model.groups.find((g) => g.id === section.group);
  const note = model.scope === "you" ? sectionNote(section, model.data.rescans) : (isText(section.note) ? section.note : "");
  const tabled = useTable(section, settingsFiltering(), section.fields.some((f) => !!rowProblem(f, model.obj)));
  return el("section", { class: "sec", id: "set-sec-" + model.scope + "-" + section.id },
    el("div", { class: "sh" }, el("h3", { text: section.title }), group ? el("span", { class: "crumb", text: group.title }) : null, note ? el("p", { text: note }) : null),
    ...(tabled ? [tableNode(model, section)] : (fields || section.fields).map((f) => fieldRow(f, model.obj, words)).filter(Boolean)));
}

// The page's body while a search or a filter is on: the matching rows of each file, a section at a time. A search draws
// both files (Your settings first) and the protected keys it matches; a filter alone draws the scope shown. Gives back the
// scope shown's panels as [{id, node}] for `placeView`.
function resultsNode(model, words) {
  settings.rows.clear();
  userSettings.rows.clear();
  const q = settingsPage.q;
  const wanted = q ? ["you", "repo"] : [model.scope];
  const models = wanted.map((s) => (s === model.scope ? model : (s === "repo" && !settingsHaveRepo() ? null : settingsModel(s)))).filter((m) => m);
  const nodes = [];
  const panels = [];
  let n = 0;
  for (const m of models) {
    const parts = [];
    for (const s of m.sections) {
      const fields = visibleFields(m, s, words);
      if (!fields.length) continue;
      n += fields.length;
      const node = sectionNode(m, s, words, fields);
      parts.push(node);
      if (m === model) panels.push({ id: s.id, node: node });
    }
    if (!parts.length) continue;
    if (q) nodes.push(el("div", { class: "resgrp", text: m.scope === "you" ? "Your settings" : "Repository · " + settingsRepoName() }));
    nodes.push(...parts);
  }
  const repoModel = models.find((m) => m.scope === "repo");
  const hits = q && repoModel ? protectedRows(repoModel.data).filter((r) => fieldMatches({ key: [r.key], label: r.key, help: "" }, { title: "Protected" }, { title: "" }, words)) : [];
  if (hits.length) {
    n += hits.length;
    nodes.push(el("div", { class: "resgrp", text: "Protected (read-only here)" }),
      el("section", { class: "panel sec", id: "set-sec-repo-protected" },
        el("table", {}, el("thead", {}, el("tr", {}, el("th", { text: "Key" }), el("th", { text: "Comes from" }), el("th", { text: "How to change it" }))),
          el("tbody", {}, ...hits.map((r) => el("tr", {}, el("td", {}, markedEl("code", {}, r.key, words)),
            el("td", {}, el("span", { class: "layer " + r.chip, text: r.from })), el("td", { text: r.how })))))));
  }
  if (!n) {
    const none = q ? "No setting matches “" + q + "”."
      : settingsPage.show === "changed" ? "No unsaved change." : model.scope === "you" ? "Nothing is set by you." : "Nothing is set in this pack.";
    nodes.push(el("p", { class: "empty", text: none }),
      el("a", { class: "empty", href: settingsLink(model.scope, settingsPage.section, { q: null, show: null }), text: "Show all" }));
  } else {
    const what = q ? " match “" + q + "” across both files. Edits here count toward the file each one saves to."
      : settingsPage.show === "changed" ? " with an unsaved change." : model.scope === "you" ? " set by you." : " set in this pack.";
    nodes.unshift(el("p", { class: "muted", text: n + (n === 1 ? " field" : " fields") + what }));
  }
  return { nodes: nodes, panels: panels };
}

// After a drawing: a route's `key` scrolls to its field and focuses it (once: the key is spent); a route with no key
// scrolls to the section it named, or to the top of the page for the group's first section. A drawing with no route
// (a reload, an edit) leaves the scroll and the cursor alone.
function placeView(model, panels, routed) {
  const key = settingsPage.key;
  settingsPage.key = null;
  let entry = null;
  if (key) for (const [id, e] of model.obj.rows) if (JSON.parse(id).join(".") === key) { entry = e; break; }
  if (entry) {
    entry.row.scrollIntoView({ block: "center" });
    const ctl = entry.ctl;
    const control = (ctl && ctl.querySelector && ctl.querySelector("input,select,textarea,button")) || ctl;
    if (control && control.focus) control.focus();
    entry.row.classList.add("flash");
  } else if (routed) {
    const at = panels.findIndex((p) => p.id === settingsPage.section);
    if (at > 0) panels[at].node.scrollIntoView({ block: "start" });
    else window.scrollTo(0, 0);
  }
}

// Draws the section's group (one group at a time); gives back the drawn sections as [{id, node}] for `placeView`.
function renderSettingsBody(model) {
  const body = $("set-body");
  const guard = model && model.scope === "repo" ? guardOf(settingsPage.section, settings.edits.size, settings.yamlDirty) : null;
  const filtering = !!model && settingsFiltering();
  const textOn = !!model && !filtering && model.scope === "repo" && settingsPage.section === "yaml" && guard === null;
  body.hidden = textOn;
  $("settings-text").hidden = !textOn;
  if (!model) {
    const obj = settingsScopeObject(settingsPage.scope);
    const idle = settingsPage.scope === "repo" && !settingsHaveRepo() ? "No repository yet: add a folder in Your settings." : (obj.failed || "loading…");
    body.replaceChildren(el("p", { class: "muted", text: idle }));
    return [];
  }
  model.obj.rows.clear();
  let nodes = [];
  let panels = [];
  if (filtering) {
    const found = resultsNode(model, matchWords(settingsPage.q));
    nodes = found.nodes;
    panels = found.panels;
    if (model.scope === "repo" && settings.yamlDirty && !settings.edits.size) nodes.unshift(textWaitsNode());
  } else if (settingsPage.section === "protected" && model.scope === "repo") nodes = [protectedNode(model)];
  else if (guard === "form-waits") nodes = [formWaitsNode()];
  else if (!textOn) {
    const found = model.sections.find((s) => s.id === settingsPage.section);
    const group = found ? found.group : null;
    panels = model.sections.filter((s) => s.group === group).map((s) => ({ id: s.id, node: sectionNode(model, s) }));
    nodes = panels.map((p) => p.node);
    const at = model.scope === "you" ? panels.findIndex((p) => p.id === "integrations") : -1;
    const setup = at < 0 ? null : setupNode(model.data);
    if (setup) nodes.splice(at, 0, setup);  // above Integrations; a search or a filter leaves it out
    if (!nodes.length) nodes = [el("p", { class: "muted", text: "Nothing to show." })];
    if (guard === "text-waits") nodes.unshift(textWaitsNode());
  }
  body.replaceChildren(...nodes);
  return panels;
}

// The scope buttons, their counts, the path lines, the folder prompt and the sticky footer.
function renderSettingsChrome() {
  const scope = settingsPage.scope;
  const haveRepo = settingsHaveRepo();
  const you = $("set-scope-you");
  const repo = $("set-scope-repo");
  you.setAttribute("aria-pressed", String(scope === "you"));
  repo.setAttribute("aria-pressed", String(scope === "repo"));
  repo.disabled = !haveRepo;
  repo.title = haveRepo ? "" : "no repository yet";
  $("set-repo-name").textContent = haveRepo ? "Repository · " + settingsRepoName() : "Repository";
  for (const [name, obj] of [["you", userSettings], ["repo", settings]]) {
    const n = pendingOf(obj.edits, obj.yamlDirty);
    $("set-count-" + name).textContent = String(n);
    $("set-count-" + name).hidden = n === 0;
  }
  $("scope-you").hidden = scope !== "you";
  $("scope-repo").hidden = scope !== "repo";
  $("user-path").textContent = userSettings.data ? String(userSettings.data.path || "") : "";
  $("settings-path").textContent = settings.data ? String(settings.data.path || "") : "";
  $("user-prompt").hidden = !(scope === "you" && emptyStart(ui.repos));
  const obj = settingsScopeObject(scope);
  const data = obj.data;
  const pending = pendingOf(obj.edits, obj.yamlDirty);
  const canSave = !!data && (scope === "repo" || data.editable !== false);
  const other = scope === "repo" ? userSettings : settings;
  const otherName = scope === "repo" ? "you" : "repo";
  // What is wrong with the scope, leading the footer: a load that failed (shown over the data of an earlier load), and for
  // your settings the file's own error: "does not load" when it could be edited, the bare reason when it is read only.
  const problems = [];
  if (obj.failed) problems.push(String(obj.failed));
  if (data && scope === "you") {
    if (data.error) problems.push(data.editable === false ? String(data.error) : "Your user config does not load: " + data.error);
    else if (data.editable === false) problems.push("it cannot be edited");
  }
  const problem = problems.length ? problems.join(" · ") : null;
  if (data) {
    $("set-foot-status").textContent = footLine({ pending: pending, text: !obj.edits.size && !!obj.yamlDirty, file: String(data.path || ""),
      sha: data.exists === false ? null : data.sha256, problem: problem });
  } else {
    $("set-foot-status").textContent = problem || "loading…";
  }
  $("set-foot-status").classList.toggle("st-bad", !!problem);
  const line = otherLine(scope, pendingOf(other.edits, other.yamlDirty));
  $("set-foot-other").hidden = !line;
  $("set-foot-other").textContent = line || "";
  $("set-foot-other").href = settingsLink(otherName, null, { q: null, show: "changed" });  // the other file's unsaved edits (§4.4)
  const show = settingsPage.show;
  $("set-show-all").setAttribute("aria-pressed", String(!show));
  $("set-show-set").setAttribute("aria-pressed", String(show === "set"));
  $("set-show-set").textContent = scope === "you" ? "Set by you" : "Set in this pack";
  $("set-show-changed").setAttribute("aria-pressed", String(show === "changed"));
  $("set-show-changed").textContent = "Unsaved (" + obj.edits.size + ")";
  const box = $("set-q");
  if (String(box.value || "").trim() !== (settingsPage.q || "")) box.value = settingsPage.q || "";
  const model = settingsModel(scope);
  const fix = model ? problemFields(model) : [];
  const fixLink = $("set-foot-fix");
  fixLink.hidden = !fix.length;
  fixLink.textContent = fix.length ? "Fix " + fix.length + " field" + (fix.length === 1 ? "" : "s") + " first ▸" : "";
  if (fix.length) fixLink.href = routeHash({ view: "settings", scope: scope, section: fix[0].section, key: fix[0].key });
  const held = !!data && invalidEdits(data.sections, obj.edits).length > 0;  // a preview of an out-of-bounds edit would only be refused
  $("set-review").disabled = !(canSave && pending > 0) || held;
  $("set-discard").disabled = !(canSave && pending > 0);
  $("set-foot").classList.toggle("idle", pending === 0);
}

// An edit was made (a field, or the text when `field` is null): the dots, the counts and the footer follow it.
function settingsEdited(field) {
  void field;
  renderSettingsNav(settingsModel(settingsPage.scope));
  renderSettingsChrome();
}

// `routed` is true when a route opened the page (a link, the address, a scope button), false for a redraw of the same
// page (a reload, a save): only a route moves the scroll. A route that finds no data yet (a cold load) stays waiting in
// `want.routed`, and the first drawing with data spends it.
function renderSettingsPage(routed) {
  settings.update = userSettings.update = settingsEdited;
  const scope = pickScope(settingsPage.scope, settingsHaveRepo());
  settingsPage.scope = scope;
  const model = settingsModel(scope);
  routed = !!routed || !!(settingsPage.want && settingsPage.want.routed);
  if (model) {
    const place = settingsPage.places[scope];
    const want = settingsPage.want || { section: place.section, key: null };
    const narrow = typeof matchMedia === "function" && matchMedia("(max-width: 900px)").matches;
    const settled = settle(place, scope, want, model.sections, model.groupIds, narrow);
    settingsPage.section = settled.section;
    place.section = settled.section;
    place.open = settled.open;
    savePlaces();
    if (settled.rewrite && settled.section) history.replaceState(null, "", settingsLink(scope, settled.section));
    settingsPage.key = want.key || null;
    settingsPage.want = { section: settled.section, key: null };
  }
  renderSettingsNav(model);
  const panels = renderSettingsBody(model);
  renderSettingsChrome();
  if (model) requestAnimationFrame(() => placeView(model, panels, routed));
  if (scope === "you" && userSettings.focusRoots && userSettings.rows.has(JSON.stringify(["workspace", "roots"]))) {
    userSettings.focusRoots = false;
    $("ucfg-workspace-roots").focus();
  }
}

// The file changed on disk after the page read it (a 409 from a preview or a save). The server's text is shown as text. With
// `text` (the YAML tab holds the only edit) the reload cannot keep it; otherwise it keeps the form edits that still apply.
function conflictDialog(scope, message) {
  const text = scope === "repo" && !settings.edits.size && settings.yamlDirty;
  const note = "Your edits in the text can't be kept: copy them first if you need them.";
  dialog("The file changed on disk", [el("p", { text: message }), ...(text ? [el("p", { text: note })] : [])],
    async () => { await reloadKeeping(scope, text); return true; }, text ? "Reload the file" : "Reload, keeping my edits");
}

// Reads the scope's file again and puts back the edits that still apply to what it now holds; resolves to how many it kept.
// A load that failed leaves the edits where they were. The load drops the text edit, so with `text` nothing is kept.
async function reloadKeeping(scope, text) {
  const obj = settingsScopeObject(scope);
  const before = new Map(obj.edits);
  await (scope === "repo" ? loadSettings() : loadUserSettings());
  if (obj.failed || text || !obj.data) return 0;
  const kept = keptEdits(before, obj.data);
  for (const [id, edit] of kept) obj.edits.set(id, edit);
  renderSettingsPage();
  toast("the file changed on disk; " + kept.size + " of your edits still apply");
  return kept.size;
}

// The page for a route ({scope, section, key}): the scope it can show, then the section the route and the remembered place pick.
function openSettings(route) {
  const q = route.q || null;
  const show = route.show || null;
  if (q !== settingsPage.q || show !== settingsPage.show) settingsPage.temp = [];  // the headings clicked under another search are forgotten
  settingsPage.q = q;
  settingsPage.show = show;
  settingsPage.scope = pickScope(route.scope, settingsHaveRepo());
  settingsPage.want = { section: route.section === undefined ? null : route.section, key: route.key || null, routed: true };
  renderSettingsPage(true);
}

// The search box: the text goes to the address (replaced, so typing adds no history entries) and the page redraws. An empty
// text is no search: the address and the remembered groups come back.
function setSearch(text) {
  const q = String(text).trim() || null;
  if (q === settingsPage.q) return;
  settingsPage.q = q;
  settingsPage.temp = [];
  history.replaceState(null, "", settingsLink(settingsPage.scope, settingsPage.section));
  renderSettingsPage();
}

$("set-q").addEventListener("input", () => setSearch($("set-q").value));
$("set-q").addEventListener("keydown", (ev) => {
  if (ev.key !== "Escape") return;
  $("set-q").value = "";
  setSearch("");
  $("set-q").blur();
});
// "/" finds a setting, unless the reader is typing somewhere.
document.addEventListener("keydown", (ev) => {
  if (ui.view !== "settings" || !isFindKey(ev)) return;
  ev.preventDefault();
  $("set-q").focus();
  $("set-q").select();
});
for (const [id, value] of [["set-show-all", null], ["set-show-set", "set"], ["set-show-changed", "changed"]]) {
  $(id).addEventListener("click", () => { location.hash = settingsLink(settingsPage.scope, settingsPage.section, { show: value }); });
}
$("set-scope-you").addEventListener("click", () => { location.hash = settingsLink("you", null); });
$("set-scope-repo").addEventListener("click", () => { location.hash = settingsLink("repo", null); });
$("set-review").addEventListener("click", () => { if (settingsPage.scope === "repo") reviewSettings(); else reviewUserSettings(); });
$("set-discard").addEventListener("click", () => { if (settingsPage.scope === "repo") discardSettings(); else discardUserSettings(); });

// Cmd-S (Ctrl-S) on the Settings page opens Review for the scope shown, when it has something to save.
document.addEventListener("keydown", (ev) => {
  if (ui.view !== "settings" || !isSaveKey(ev)) return;
  ev.preventDefault();
  const review = $("set-review");
  if (!review.disabled) review.click();
});

// Closing or reloading the tab with unsaved edits asks first.
window.addEventListener("beforeunload", (ev) => {
  if (!anyUnsaved(settings.edits.size, settings.yamlDirty, userSettings.edits.size)) return;
  ev.preventDefault();
  ev.returnValue = "";
});
