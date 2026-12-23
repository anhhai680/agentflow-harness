"use strict";

// ------------------------------------------------------------------ Your settings: the personal keys of your user file

// The section above the repository's form. It edits only the fields `/api/user-config` lists (an allow-list the
// server keeps), sends field changes only (there is no YAML tab), and needs no repository: an empty dashboard shows it.
// Its edits are its own: a repository switch, a rescan or a save of the repository's form never drops them, and the
// switch's question about unsaved Settings changes is the repository form's alone (`settingsMayLeave`).
// The pure helpers come first and touch no DOM.

// `update` is set by settings_page.js (it redraws the counts, the nav and the footer); `failed` is the load's error text.
// `openAzureForm`: the next drawing opens a blank connection row (Azure DevOps was just turned on); `azureShown`: the check
// rows of the last Test or Save token of each connection URL, kept across the redraw that follows it. The GitHub
// Enterprise panel (ghe_settings.js) keeps the same three: `openGheForm`, `gheShown` (by hostname/organization) and
// `heldGhe`, the switch edit that a save sent apart from the connections and that comes back after it.
const userSettings = { data: null, edits: new Map(), rows: new Map(), issues: new Map(), request: 0, update: () => {}, focusRoots: false, failed: null,
  openAzureForm: false, azureShown: new Map(), openGheForm: false, gheShown: new Map(), heldGhe: null };

// The page opens on Settings: `/api/repos` answered and lists no repository at all.
const emptyStart = (view) => !!view && Array.isArray(view.repos) && view.repos.length === 0;

const repoCount = (view) => (view && Array.isArray(view.repos) ? view.repos.length : 0);

// The toast after a save: what took effect at once, and what waits for a dashboard restart.
function userSaveNote(result) {
  const r = result || {};
  const restart = Array.isArray(r.restart) ? r.restart.map(String) : [];
  let note = "Saved to your user config";
  if (r.rescanned) note += "; the workspace was scanned again";
  if (restart.length) note += "; restart agentflow dashboard for " + restart.join(", ") + " to take effect";
  return note;
}

async function loadUserSettings() {
  const request = ++userSettings.request;  // an older answer is dropped
  try {
    const data = await api("/api/user-config", undefined, null);  // no repository's route
    if (request !== userSettings.request) return;
    userSettings.data = data;
    userSettings.failed = null;
    userSettings.edits.clear();
    folderStats.clear();  // what the folders said is asked again: the file and the disk may have changed
    folderAnswers.clear();
    userSettings.issues.clear();
  } catch (err) {
    if (request !== userSettings.request) return;
    userSettings.failed = "Could not load your user config: " + err.message;
  }
  renderSettingsPage();
}

// After a save: the form is read again, the Workflow tab rebuilt (models and budgets reach it), and the repositories
// listed again (the server rescanned inside the save). A page that had none wakes up; the repository form below is
// read again when it holds no unsaved change, since a field your file now sets turns read only there.
async function afterUserSave() {
  const before = repoCount(ui.repos);
  const hosts = switchesOf(userSettings.data);
  const azureWasOn = azureOn(userSettings.data);
  ui.workflow = null;
  await loadUserSettings();
  if (azureFirstOn(azureWasOn, userSettings.data)) userSettings.openAzureForm = true;  // drawn by the render just below
  await loadRepos();
  renderSettingsPage();  // the form was drawn from the list before the save: the folder may be in now
  if (before === 0 && repoCount(ui.repos) > 0) {
    loadInfo();
    boardRefresh();
  } else if (hosts !== switchesOf(userSettings.data)) {  // a host went on or off: its links and cards come or go
    loadInfo();
    boardRefresh();
  }
  if (ui.view === "settings" && !settings.edits.size && !settings.yamlDirty) showRepoSettings();
}

async function reviewUserSettings() {
  const d = userSettings.data;
  if (!d || !d.editable || !userSettings.edits.size) return;
  if (invalidEdits(d.sections, userSettings.edits).length) { toast("Fix the marked fields first"); return; }
  const split = gheSaveSplit(userSettings.edits);  // turning GitHub Enterprise on with its connections: the connections go first
  userSettings.heldGhe = split ? split.held : null;
  const body = { base_sha256: d.sha256, changes: split ? split.changes : [...userSettings.edits.values()] };
  let result;
  try {
    result = await api("/api/user-config/preview", body, null);
  } catch (err) {
    if (err.status === 409) { conflictDialog("you", err.message); return; }
    toast("Not saved: " + err.message);
    return;
  }
  if (!result.changed) { toast("Nothing in the file changes"); return; }
  userSettings.issues = issueKeys(result.issues || [], d.sections);  // the rows say what the preview refused
  renderSettingsPage();
  const issues = (result.issues || []).map((i) => el("li", { class: i.level === "error" ? "st-bad" : "muted",
    text: i.level + " " + (i.path ? i.path + ": " : "") + i.message }));
  const verdict = result.ok ? "It loads, with every repository." : "It does not load: fix the errors below first.";
  dialog("Save your user config?", [
    el("p", { text: verdict, class: result.ok ? "st-ok" : "st-bad" }),
    ...repoChanges(result).flatMap((c) => [el("p", {}, el("b", { text: c.title })),
      el("ul", {}, c.paths.map((p) => el("li", { text: p })))]),
    diffNode(result.diff),
    issues.length ? el("ul", {}, issues) : null,
  ], async () => {
    if (!result.ok) { toast("Fix the errors first"); return false; }
    let saved;
    try {
      saved = await api("/api/user-config/save", body, null);
    } catch (err) {
      if (err.status === 409) { $("dlg").close(); conflictDialog("you", err.message); return false; }
      toast("Save failed: " + err.message);
      return false;
    }
    const held = userSettings.heldGhe;
    userSettings.heldGhe = null;
    toast(held ? GHE_HELD_NOTE : userSaveNote(saved));
    await afterUserSave();
    if (held) gheReapply(held);  // the switch edit is back, to be saved once a token is stored
    return true;
  }, result.ok ? "Save" : "Close", true);
}

function discardUserSettings() {
  if (!confirm("Discard your unsaved changes to your user config?")) return;
  loadUserSettings();  // the file is read again: its edits are dropped and the rows drawn anew
}

// ------------------------------------------------------------------ Integrations: the Azure DevOps panel

// The panel is the `azure_devops.connections` field of the Integrations section (a `records` field, drawn by
// `recordsInput`). It is drawn only while Azure DevOps is on (the status `GET /api/user-config` carries in
// `integrations`): its rows add and edit the connections through the field's own edit and the section's Save; a saved
// connection also shows what is stored and offers Test, Save token and Remove. Every label is text. The token is
// typed into a password field that no reply ever fills and that is cleared after each request.

const AZURE_PATH = "/api/user-config/azure/";
const AZURE_SCOPES = ["Code", "Build", "Work Items"];
const GIT_AUTHS = ["credential_manager", "pat"];
const AZURE_OFF_NOTE = "Azure DevOps is off. Turn it on above and save to add connections.";
const NEEDS_SAVE_NOTE = "Save your changes, then store a token here.";

// False only when the server says this machine has no keychain agentflow can use (native Windows).
const hasKeychain = (data) => { const on = integrationsOf(data); return !on || on.keychain !== false; };
const noKeychainNote = (sources) => "agentflow has no keychain on this computer; set the token source to " + sources + ", then save.";
const integrationsOf = (data) => (data && data.integrations && typeof data.integrations === "object" ? data.integrations : null);
const azureOf = (data) => {
  const on = integrationsOf(data);
  return on && on.azure_devops && typeof on.azure_devops === "object" ? on.azure_devops : null;
};
const azureOn = (data) => { const a = azureOf(data); return !!a && a.enabled === true; };
const azureStatuses = (data) => (azureOn(data) && Array.isArray(azureOf(data).connections) ? azureOf(data).connections : []);

// The three switches as one comparable text ("" when the answer has none).
function switchesOf(data) {
  const on = integrationsOf(data);
  return on ? [!!(on.github && on.github.enabled === true), azureOn(data), gheOn(data)].join(",") : "";
}

// Azure DevOps went from off to on and no connection is listed yet: the next drawing opens the connection form.
const azureFirstOn = (wasOn, data) => !wasOn && azureOn(data) && azureStatuses(data).length === 0;

// The status of the connection a row shows: the listed one with this position and URL, else null.
const statusFor = (data, index, url) => azureStatuses(data).find((c) => c.index === index && c.url === url) || null;

const AZ_CLI = "az_cli";  // the token source that signs in with the Azure CLI
const TOKEN_SOURCES_ID = "conn-token-sources";

// What is stored for a connection, in one line: "a token is stored, last checked 2026-12-09, scopes OK".
function connectionLine(c) {
  if (c && c.token === AZ_CLI) {
    return "Azure CLI sign-in; nothing is stored" + (typeof c.checked_at === "string" ? ", last checked " + c.checked_at.slice(0, 10) : "");
  }
  if (!c || c.stored !== true) return "no token stored";
  const parts = ["a token is stored"];
  if (typeof c.checked_at === "string") parts.push("last checked " + c.checked_at.slice(0, 10));
  if (Array.isArray(c.scopes)) {
    const missing = AZURE_SCOPES.filter((s) => !c.scopes.includes(s));
    if (!missing.length) parts.push("scopes OK");
    else parts.push(c.scopes.length ? "scopes OK: " + c.scopes.join(", ") + " (missing " + missing.join(", ") + ")" : "no scope passed");
  }
  return parts.join(", ");
}

// A check answer as lines of text: each row's name and detail, and what to do about a failed one.
function checkLines(checks) {
  const lines = [];
  for (const row of Array.isArray(checks) ? checks : []) {
    if (!row || typeof row !== "object") continue;
    lines.push({ level: String(row.status), text: String(row.name) + ": " + String(row.detail) });
    if (row.status === "fail" && row.fix) lines.push({ level: "muted", text: "Fix: " + String(row.fix) });
  }
  return lines;
}

const LINE_CLASS = { ok: "st-ok", fail: "st-bad" };
const lineNodes = (lines) => lines.map((l) => el("div", { class: LINE_CLASS[l.level] || "muted", text: l.text }));

function showAzure(url, out, lines) {
  userSettings.azureShown.set(url, lines);
  out.replaceChildren(...lineNodes(lines));
}

// The token field. Its value is typed by a person and read when a button is pressed; nothing a reply holds is ever put in it.
function patInput() {
  const input = el("input", { type: "password", "aria-label": "Personal access token", placeholder: "Paste a token", spellcheck: "false" });
  input.autocomplete = "off";
  return input;
}

// After a Test or a stored token: only the integrations status is read again, so unsaved edits stay.
async function refreshIntegrations() {
  try {
    const data = await api("/api/user-config", undefined, null);
    if (userSettings.data && data && data.integrations) userSettings.data.integrations = data.integrations;
  } catch (err) {
    // the line keeps what it said; the next load reads it again
  }
  renderSettingsPage();
}

// One request of the panel: `action` is "test" or "token". The pasted token is sent only in the body, and the field is
// cleared when the request is over, whatever it answered.
async function azureRequest(action, conn, input, out) {
  const pat = input ? String(input.value || "") : "";
  if (action === "token" && !pat) { showAzure(conn.url, out, [{ level: "muted", text: "Paste a token first." }]); return; }
  const body = { url: conn.url };
  if (pat) body.pat = pat;
  showAzure(conn.url, out, [{ level: "muted", text: "Checking…" }]);
  let answer = null;
  let failure = null;
  try {
    answer = await api(AZURE_PATH + action, body, null);
  } catch (err) {
    failure = err;
  } finally {
    if (input) input.value = "";
  }
  if (failure) {
    const hint = action === "token" && failure.status === 400 ? " Use Test to see which check failed." : "";
    showAzure(conn.url, out, [{ level: "fail", text: String(failure.message) + hint }]);
    return;
  }
  const lines = checkLines(answer.checks);
  showAzure(conn.url, out, lines.length ? lines : [{ level: answer.ok ? "ok" : "fail", text: answer.ok ? "Passed." : "The check did not pass." }]);
  toast(action === "token" ? "Token stored" : answer.ok ? "The connection passed" : "The check failed: see the rows");
  await refreshIntegrations();
}

const sendToken = (conn, input, out) => azureRequest("token", conn, input, out);
const sendTest = (conn, input, out) => azureRequest("test", conn, input, out);

// Remove: only after a confirmation, through the user file's own save (a stale page is refused with a 409), and the stored
// token is forgotten with it.
function removeConnection(conn) {
  const pending = userSettings.edits.size > 0;
  dialog("Remove this connection?", [
    el("p", { text: conn.url }),
    el("p", { class: "muted", text: "Its stored token is forgotten too." + (pending ? " Your unsaved changes in Your settings are dropped." : "") }),
  ], async () => {
    let answer;
    try {
      answer = await api(AZURE_PATH + "remove", { base_sha256: userSettings.data.sha256, url: conn.url, confirm: true }, null);
    } catch (err) {
      if (err.status === 409) { $("dlg").close(); conflictDialog("you", err.message); return false; }
      toast("Not removed: " + err.message);
      return false;
    }
    userSettings.azureShown.delete(conn.url);
    toast(answer.token_forgotten === false && answer.error ? "Connection removed; its token could not be forgotten: " + String(answer.error) : "Connection removed");
    await afterUserSave();
    return true;
  }, "Remove", false);
}

// The `azure_devops.connections` field: one row per connection (URL, token source, git sign-in), a status line and the
// token actions for a saved one. An edit sends the whole list, `null` when no row is left.
function recordsInput(field, id, scope) {
  const data = userSettings.data;
  const box = el("div", { class: "full conns", id: id });
  if (!azureOn(data)) {
    box.append(el("div", { class: "muted", text: AZURE_OFF_NOTE }));
    return box;
  }
  const ro = !!field.readonly;
  const keychain = hasKeychain(data);
  const sourcesText = (keychain ? "keychain, " : "") + "file, az_cli or env:NAME";
  const rows = el("div", { class: "conn-rows" });
  const entries = [];
  const live = () => entries.filter((e) => !e.gone);
  const collect = () => {
    const list = [];
    for (const e of live()) {
      const rec = { ...e.orig };
      const url = e.url.value.trim();
      const token = e.token.value.trim();
      if (e.preset && !url && token === e.preset) continue;  // nothing typed yet: no connection
      if (url) rec.url = url; else delete rec.url;
      if (token) rec.token = token; else delete rec.token;
      if (e.orig.git_auth !== undefined || e.auth.value !== GIT_AUTHS[0]) rec.git_auth = e.auth.value; else delete rec.git_auth;
      if (Object.keys(rec).length) list.push(rec);
    }
    setEdit(field, list.length ? list : null, scope);
  };
  const addRow = (orig, status) => {
    const preset = !keychain && !Object.keys(orig).length ? "file" : "";  // an empty source means the keychain
    const url = el("input", { type: "text", value: orig.url || "", "aria-label": "Azure DevOps URL", disabled: ro,
      placeholder: "https URL of the organization or project, on dev.azure.com or <organization>.visualstudio.com" });
    const token = el("input", { type: "text", value: orig.token || preset, "aria-label": "Token source", disabled: ro, placeholder: sourcesText, list: TOKEN_SOURCES_ID });
    const auth = el("select", { "aria-label": "Git sign-in", disabled: ro }, GIT_AUTHS.map((o) => el("option", { value: o, text: o })));
    auth.value = orig.git_auth || GIT_AUTHS[0];
    const entry = { orig: orig, url: url, token: token, auth: auth, preset: preset, gone: false };
    entries.push(entry);
    url.addEventListener("input", collect);
    token.addEventListener("input", collect);
    auth.addEventListener("change", collect);
    const out = el("div", { class: "conn-out", "aria-live": "polite" }, lineNodes(status ? userSettings.azureShown.get(status.url) || [] : []));
    const discard = status ? null : el("button", { type: "button", text: "×", title: "Discard this row", "aria-label": "Discard this row", disabled: ro,
      onclick: () => { entry.gone = true; row.remove(); collect(); } });
    let actions = null;
    if (status) {
      const signIn = status.token === AZ_CLI;  // the Azure CLI gives the token: there is nothing to paste or save
      const pat = signIn ? null : patInput();
      actions = el("div", { class: "map-row" }, pat,
        el("button", { type: "button", text: "Test", onclick: () => sendTest(status, pat, out) }),
        signIn ? null : el("button", { type: "button", text: "Save token", onclick: () => sendToken(status, pat, out) }),
        el("button", { type: "button", class: "danger", text: "Remove", onclick: () => removeConnection(status) }));
    }
    const row = el("div", { class: "conn-row" }, el("div", { class: "map-row" }, url, token, auth, discard),
      el("div", { class: "muted conn-line", text: status ? connectionLine(status) : NEEDS_SAVE_NOTE }),
      !keychain && !preset && (orig.token || "keychain") === "keychain" ? el("div", { class: "conn-line", text: noKeychainNote(sourcesText) }) : null, actions, out);
    rows.append(row);
    return entry;
  };
  const listed = (valueOf(field, scope) || []).filter((r) => r && typeof r === "object");
  listed.forEach((rec, i) => addRow(rec, statusFor(data, i, rec.url)));
  if (userSettings.openAzureForm && !listed.length) {
    userSettings.openAzureForm = false;
    addRow({}, null);
  }
  const add = el("button", { type: "button", text: "+ Add a connection", disabled: ro || live().length >= (field.max || 8),
    onclick: () => { addRow({}, null).url.focus(); } });
  const sources = el("datalist", { id: TOKEN_SOURCES_ID }, keychain ? el("option", { value: "keychain" }) : null, el("option", { value: "file" }),
    el("option", { value: AZ_CLI, label: "Azure CLI sign-in" }));
  box.append(rows, sources, el("div", { class: "opts" }, add));
  return box;
}
