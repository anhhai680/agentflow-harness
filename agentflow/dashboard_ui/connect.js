"use strict";

// ------------------------------------------------------------------ Integrations: the repositories that need a connection

// Your settings → Integrations starts with the hosts the workspace's repositories use and no connection serves yet
// (`integrations.setup` of `GET /api/user-config`, connect-hosts H1). Every name comes from a repository's `origin`, so
// each one is set as text. The pure helpers come first and touch no DOM.

const SETUP_LABELS = { github_enterprise: "GitHub Enterprise", azure_devops: "Azure DevOps", gitlab: "GitLab", gitlab_enterprise: "GitLab Enterprise" };
const SETUP_STATES = ["off", "no_connection", "unknown_host"];
const SETUP_TITLE = "Repositories that need a connection";
const SETUP_NO_PROJECT = "Set azure_boards.project in this repository's settings first.";

const setupOf = (data) => (data && data.integrations && typeof data.integrations === "object" && Array.isArray(data.integrations.setup)
  ? data.integrations.setup : null);

function isSetupRow(row) {
  return !!row && typeof row === "object" && SETUP_STATES.includes(row.state)
    && (row.kind === null ? row.state === "unknown_host" : Object.prototype.hasOwnProperty.call(SETUP_LABELS, row.kind))
    && typeof row.hostname === "string" && typeof row.organization === "string"
    && Array.isArray(row.repos) && row.repos.length > 0 && row.repos.every((name) => typeof name === "string" && name !== "");
}

// The rows the page can read; `[]` for a reply without a `setup` list.
const setupRows = (data) => (setupOf(data) || []).filter(isSetupRow);

// Whether the row has a Connect button (connect_form.js). Every host can be connected: only an Azure Boards repository
// whose pack names no project (`""`) has none, and says SETUP_NO_PROJECT instead.
const connectable = (row) => row.state === "unknown_host" || row.kind !== "azure_devops" || row.project !== "";

function setupState(row) {
  if (row.state === "off") return SETUP_LABELS[row.kind] + " is off";
  if (row.state === "no_connection") return "No connection for this organization";
  return row.kind === null ? "agentflow doesn't know this host" : "Looks like " + SETUP_LABELS[row.kind];
}

function setupRowNode(row) {
  const name = [row.hostname, row.organization].filter(Boolean).join(" / ") || SETUP_LABELS[row.kind] || "Unknown host";
  const project = typeof row.project === "string" && row.project ? "Azure Boards project " + row.project : "";
  const n = row.repos.length;
  const action = connectable(row) ? el("button", { type: "button", class: "primary",
    "aria-label": "Connect " + name + (project ? ", " + project : ""), text: "Connect", onclick: () => openConnect(row) }) : null;
  return el("div", { class: "frow setup-row" },
    el("div", {}, el("div", { class: "lbl", text: name }), project ? el("div", { class: "help", text: project }) : null,
      el("div", { class: "help", text: n + (n === 1 ? " repository: " : " repositories: ") + row.repos.join(", ") })),
    el("div", { class: "ctl" }, el("div", { class: row.state === "unknown_host" ? "st-warn" : null, text: setupState(row) }),
      action ? null : el("div", { class: "help", text: SETUP_NO_PROJECT })),
    el("div", { class: "side" }, action));
}

// The section, or null when the reply has no `setup` list, one with nothing readable in it, or an empty one beside the
// user file's load `error` (nothing was looked up): the page then never claims that nothing needs a connection.
function setupNode(data) {
  const setup = setupOf(data);
  const rows = setupRows(data);
  if (!setup || (!rows.length && (setup.length || data.error))) return null;
  return el("section", { class: "sec", id: "set-sec-you-setup" },
    el("div", { class: "sh" }, el("h3", { text: SETUP_TITLE }), el("p", { text: "Found from your repositories' origin. No host is contacted." })),
    ...(rows.length ? rows.map(setupRowNode)
      : [el("div", { class: "frow" }, el("div", { class: "st-ok", text: "✓ No repository in your workspace needs a connection." }))]));
}

// ------------------------------------------------------------------ Integrations: the saved connections

// `github_enterprise.connections` and `azure_devops.connections` are one line per connection of the user file, with the
// switch on or off: nothing is typed here (connect_form.js adds a connection and replaces its token). The lines follow the
// file's own list, so an entry agentflow refuses is still shown. `GET /api/user-config` lists each entry it accepts with
// what is stored for it (GitHub Enterprise only while it is on). Every value is set as text.

const GHE_PATH = "/api/user-config/ghe/";
const AZURE_PATH = "/api/user-config/azure/";
const GHE_CONN_KEY = keyId(["github_enterprise", "connections"]);
const GHE_LAST_TEXT = "Turn GitHub Enterprise off first, or add another connection.";  // the server's refusal of the last connection
const CONN_BROKEN = "agentflow can't read this: edit your user file by hand.";
const CONN_NO_KEYCHAIN = "agentflow has no keychain on this computer; press Replace token and keep it in a file.";
const GHE_KEPT = { keychain: "in the keychain", file: "in an owner-only file" };
const GHE_KEYS = ["hostname", "organization", "token", "git_auth"];
const AZURE_SCOPES = ["Code", "Build", "Work Items"];
const AZ_CLI = "az_cli";  // the token source that signs in with the Azure CLI

const integrationsOf = (data) => (data && data.integrations && typeof data.integrations === "object" ? data.integrations : null);
// False only when the server says this machine has no keychain agentflow can use (native Windows).
const hasKeychain = (data) => { const on = integrationsOf(data); return !on || on.keychain !== false; };

const gheOf = (data) => {
  const on = integrationsOf(data);
  return on && on.github_enterprise && typeof on.github_enterprise === "object" ? on.github_enterprise : null;
};
const gheOn = (data) => { const g = gheOf(data); return !!g && g.enabled === true; };
const gheStatuses = (data) => (gheOn(data) && Array.isArray(gheOf(data).connections) ? gheOf(data).connections : []);

const gheLower = (v) => String(v === undefined || v === null ? "" : v).toLowerCase();
const gheKey = (hostname, organization) => gheLower(hostname) + "/" + gheLower(organization);

// The status of the connection a line shows: the listed one at this position with this hostname and organization, else null.
const gheStatusFor = (data, index, hostname, organization) => gheStatuses(data).find((c) =>
  c.index === index && gheLower(c.hostname) === gheLower(hostname) && gheLower(c.organization) === gheLower(organization)) || null;

const gheEnvName = (token) => (typeof token === "string" && token.startsWith("env:") ? token.slice(4) : "");

// What is stored for a listed connection: "a token is stored in the keychain, last checked 2026-12-09, repo scope OK".
function gheLine(c) {
  const env = gheEnvName(c.token);
  if (!env && c.stored !== true) return "no token stored";
  const parts = [env ? "the token is read from the environment variable " + env : "a token is stored " + GHE_KEPT[c.token]];
  if (typeof c.checked_at === "string") parts.push("last checked " + c.checked_at.slice(0, 10));
  if (Array.isArray(c.scopes)) parts.push(c.scopes.includes("repo") ? "repo scope OK" : "missing the repo scope");
  return parts.join(", ");
}

// With the switch off nothing is listed, so the line says only where the file keeps the token.
function gheOffLine(token) {
  const env = gheEnvName(token);
  const where = env ? "the token is read from the environment variable " + env : "the token is kept " + GHE_KEPT[token];
  return where + "; GitHub Enterprise is off";
}

// Whether an entry of the file reads as a connection: what the page can tell while the switch is off.
const gheReadable = (rec) => !!rec && typeof rec === "object" && Object.keys(rec).every((k) => GHE_KEYS.includes(k))
  && typeof rec.hostname === "string" && rec.hostname.includes(".") && gheLower(rec.hostname) !== "github.com"
  && /^[A-Za-z0-9][A-Za-z0-9-]{0,38}$/.test(rec.organization)
  && /^(keychain|file|env:[A-Z_][A-Z0-9_]{0,63})$/.test(rec.token)
  && (rec.git_auth === undefined || rec.git_auth === "token" || rec.git_auth === "credential_manager");

const azureOf = (data) => {
  const on = integrationsOf(data);
  return on && on.azure_devops && typeof on.azure_devops === "object" ? on.azure_devops : null;
};
const azureOn = (data) => { const a = azureOf(data); return !!a && a.enabled === true; };
// Listed with the switch on or off.
const azureStatuses = (data) => { const a = azureOf(data); return a && Array.isArray(a.connections) ? a.connections : []; };

// The status of the connection a line shows: the listed one at this position with this URL, else null.
const azureStatusFor = (data, index, url) => azureStatuses(data).find((c) => c.index === index && c.url === url) || null;

// "hostname / organization", and the project when the connection names one.
const azureName = (c) => [c.hostname, c.organization, c.project].filter(Boolean).join(" / ");

// What is stored for a connection, in one line: "a token is stored, last checked 2026-12-09, scopes OK".
function connectionLine(c) {
  if (c && c.token === AZ_CLI) {
    return "Azure CLI sign-in; nothing is stored" + (typeof c.checked_at === "string" ? ", last checked " + c.checked_at.slice(0, 10) : "");
  }
  const env = c ? gheEnvName(c.token) : "";
  if (!env && (!c || c.stored !== true)) return "no token stored";
  const parts = [env ? "the token is read from the environment variable " + env : "a token is stored"];
  if (typeof c.checked_at === "string") parts.push("last checked " + c.checked_at.slice(0, 10));
  if (Array.isArray(c.scopes)) {
    const probed = Array.isArray(c.probed) ? c.probed : AZURE_SCOPES; // a scope nothing tried is not missing
    const missing = probed.filter((s) => !c.scopes.includes(s));
    if (!missing.length) parts.push(AZURE_SCOPES.every((s) => c.scopes.includes(s)) ? "scopes OK" : "scopes OK: " + c.scopes.join(", "));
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

// After a check: only the integrations status is read again, so unsaved edits stay.
async function refreshIntegrations() {
  try {
    const data = await api("/api/user-config", undefined, null);
    if (userSettings.data && data && data.integrations) userSettings.data.integrations = data.integrations;
  } catch (err) {
    // the line keeps what it said; the next load reads it again
  }
  renderSettingsPage();
}

// Check again: the server tests the stored token, so nothing is sent but the connection's name. `shown` keeps the rows
// under `key` across the redraw that follows.
async function checkAgain(shown, key, out, path, body) {
  const show = (lines) => { shown.set(key, lines); out.replaceChildren(...lineNodes(lines)); };
  show([{ level: "muted", text: "Checking…" }]);
  let answer;
  try {
    answer = await api(path, body, null);
  } catch (err) {
    show([{ level: "fail", text: String(err.message) }]);
    return;
  }
  const lines = checkLines(answer.checks);
  show(lines.length ? lines : [{ level: answer.ok ? "ok" : "fail", text: answer.ok ? "Passed." : "The check did not pass." }]);
  toast(answer.ok ? "The connection passed" : "The check failed: see the rows");
  await refreshIntegrations();
}

// Remove: only after a confirmation, through the user file's own save (a stale page is refused with a 409), and the stored
// token is forgotten with it. `which` names the connection in the request; `forget` drops its kept check rows.
function confirmRemove(name, path, which, forget) {
  const pending = userSettings.edits.size > 0;
  dialog("Remove this connection?", [
    el("p", { text: name }),
    el("p", { class: "muted", text: "Its stored token is forgotten too." + (pending ? " Your unsaved changes in Your settings are dropped." : "") }),
  ], async () => {
    let answer;
    try {
      answer = await api(path, { base_sha256: userSettings.data.sha256, ...which, confirm: true }, null);
    } catch (err) {
      if (err.status === 409 && err.message !== GHE_LAST_TEXT) { $("dlg").close(); conflictDialog("you", err.message); return false; }
      toast("Not removed: " + err.message);
      return false;
    }
    forget();
    toast(answer.token_forgotten === false && answer.error ? "Connection removed; its token could not be forgotten: " + String(answer.error) : "Connection removed");
    await afterUserSave();
    return true;
  }, "Remove", false);
}

const connectionButton = (name) => (text, props) => el("button", { type: "button", text: text, "aria-label": text + " " + name, ...props });

// One connection of the file. `status` is what the server lists for it, null while the switch is off; a `broken` entry
// has no action.
function gheRow(rec, index, status, broken, readonly) {
  const named = rec && typeof rec === "object" ? [rec.hostname, rec.organization].filter((v) => typeof v === "string" && v) : [];
  const name = named.join(" / ") || "Entry " + (index + 1);
  const title = el("b", { text: name });
  if (broken) return el("div", { class: "conn-row" }, title, el("div", { class: "st-warn", text: CONN_BROKEN }));
  const conn = status || rec;
  const key = gheKey(conn.hostname, conn.organization);
  const which = { hostname: conn.hostname, organization: conn.organization };
  const repos = status && Array.isArray(status.repos) ? status.repos : [];
  const out = el("div", { class: "conn-out", "aria-live": "polite" }, lineNodes(userSettings.gheShown.get(key) || []));
  const action = connectionButton(name);
  return el("div", { class: "conn-row" }, title,
    repos.length ? el("div", { class: "help", text: "Serves " + repos.join(", ") }) : null,
    el("div", { class: "help", text: status ? gheLine(status) : gheOffLine(rec.token) }),
    rec.token === "keychain" && !hasKeychain(userSettings.data) ? el("div", { class: "st-warn", text: CONN_NO_KEYCHAIN }) : null,
    el("div", { class: "opts" },
      status ? action("Check again", { onclick: () => checkAgain(userSettings.gheShown, key, out, GHE_PATH + "test", which) }) : null,  // it reads the stored token
      gheEnvName(rec.token) ? null : action("Replace token", { disabled: readonly,
        onclick: () => { userSettings.gheShown.delete(key); openConnect(conn); } }),
      action("Remove", { class: "danger", disabled: readonly,
        onclick: () => confirmRemove(conn.hostname + " / " + conn.organization, GHE_PATH + "remove", which,
          () => userSettings.gheShown.delete(key)) })),
    out);
}

// One Azure DevOps connection of the file; `status` is null for an entry agentflow refuses. To change how a connection
// signs in, it is connected again: Replace token is only for a token agentflow stored.
function azureRow(rec, index, status, readonly) {
  if (!status) {
    const written = rec && typeof rec.url === "string" && rec.url;
    return el("div", { class: "conn-row" }, el("b", { text: written || "Entry " + (index + 1) }),
      el("div", { class: "st-warn", text: CONN_BROKEN }));
  }
  const name = azureName(status);
  const url = status.url;
  const repos = Array.isArray(status.repos) ? status.repos : [];
  const out = el("div", { class: "conn-out", "aria-live": "polite" }, lineNodes(userSettings.azureShown.get(url) || []));
  const action = connectionButton(name);
  return el("div", { class: "conn-row" }, el("b", { text: name }),
    repos.length ? el("div", { class: "help", text: "Serves " + repos.join(", ") }) : null,
    el("div", { class: "help", text: connectionLine(status) }),
    status.token === "keychain" && !hasKeychain(userSettings.data) ? el("div", { class: "st-warn", text: CONN_NO_KEYCHAIN }) : null,
    el("div", { class: "opts" },
      azureOn(userSettings.data)  // a check reads the stored token: only while on
        ? action("Check again", { onclick: () => checkAgain(userSettings.azureShown, url, out, AZURE_PATH + "test", { url: url }) }) : null,
      status.token === "keychain" || status.token === "file" ? action("Replace token", { disabled: readonly,
        onclick: () => { userSettings.azureShown.delete(url); openConnect(status); } }) : null,
      action("Remove", { class: "danger", disabled: readonly,
        onclick: () => confirmRemove(name, AZURE_PATH + "remove", { url: url }, () => userSettings.azureShown.delete(url)) })),
    out);
}

// A `connections` field: its lines, and the button that opens an empty form.
function connectionLines(field, id, value, rows) {
  let none = null;
  if (value && !Array.isArray(value)) none = el("div", { class: "st-warn", text: CONN_BROKEN });
  else if (!rows.length) none = el("div", { class: "muted", text: "No connection yet." });
  const add = el("button", { type: "button", text: "+ Connect another host", disabled: !!field.readonly || rows.length >= (field.max || 8),
    onclick: () => openConnect(null) });
  return el("div", { class: "full conns ghe-lines", id: id }, el("div", { class: "conn-rows" }, rows), none, el("div", { class: "opts" }, add));
}

// The `github_enterprise.connections` field.
function gheLinesInput(field, id) {
  const data = userSettings.data;
  const value = valueOf(field, userSettings);
  const seen = new Set();
  const rows = (Array.isArray(value) ? value : []).map((rec, index) => {
    const status = rec && typeof rec === "object" ? gheStatusFor(data, index, rec.hostname, rec.organization) : null;
    let broken = !status;
    if (!gheOn(data)) {  // nothing is listed: a repeat of an earlier entry is refused too
      broken = !gheReadable(rec) || seen.has(gheKey(rec.hostname, rec.organization));
      if (!broken) seen.add(gheKey(rec.hostname, rec.organization));
    }
    return gheRow(rec, index, status, broken, !!field.readonly);
  });
  return connectionLines(field, id, value, rows);
}

// The `azure_devops.connections` field.
function azureLinesInput(field, id) {
  const value = valueOf(field, userSettings);
  const rows = (Array.isArray(value) ? value : []).map((rec, index) =>
    azureRow(rec, index, rec ? azureStatusFor(userSettings.data, index, rec.url) : null, !!field.readonly));
  return connectionLines(field, id, value, rows);
}

// ------------------------------------------------------------------ the page after a connect

// The user file is read again with the unsaved edits kept, without the "changed on disk" message. Off the Settings page
// only the data is read: drawing that page would rewrite the address.
async function rereadUserSettings() {
  const before = new Map(userSettings.edits);
  if (ui.view === "settings") {
    await loadUserSettings();
    if (userSettings.failed) return;
  } else {
    try {
      userSettings.data = await api("/api/user-config", undefined, null);
    } catch (err) {
      console.warn("agentflow: user config unavailable", err);
      return;
    }
  }
  userSettings.edits.clear();
  for (const [id, edit] of keptEdits(before, userSettings.data)) userSettings.edits.set(id, edit);
  if (ui.view === "settings") renderSettingsPage();
}

// After a connect: the page and the repositories are read again. An unsaved edit of what Connect wrote is dropped first,
// because saving it would take the new connection out of the file.
async function refreshAfterConnect(kind) {
  for (const key of connectKeys(kind)) userSettings.edits.delete(key);
  ui.workflow = null;
  await rereadUserSettings();
  await loadRepos();
  if (ui.view === "settings") renderSettingsPage();
  loadInfo();
  boardRefresh();
  if (ui.view === "settings" && !settings.edits.size && !settings.yamlDirty) showRepoSettings();
}
