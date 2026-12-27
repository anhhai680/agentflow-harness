"use strict";

// ------------------------------------------------------------------ Integrations: the repositories that need a connection

// Your settings → Integrations starts with the hosts the workspace's repositories use and no connection serves yet
// (`integrations.setup` of `GET /api/user-config`, connect-hosts H1). Every name comes from a repository's `origin`, so
// each one is set as text. The pure helpers come first and touch no DOM.

const SETUP_LABELS = { github_enterprise: "GitHub Enterprise", azure_devops: "Azure DevOps", gitlab: "GitLab", gitlab_enterprise: "GitLab Enterprise" };
const SETUP_STATES = ["off", "no_connection", "unknown_host"];
const SETUP_TITLE = "Repositories that need a connection";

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

// Whether the row has a Connect button (connect_form.js): GitHub Enterprise, and a host whose kind nothing says for sure.
const connectable = (row) => row.state === "unknown_host" || row.kind === "github_enterprise";

// The dotted key of the field "Set up" opens, or null when the page has no field for it.
function setupTarget(row) {
  if (row.kind !== "azure_devops") return null;
  return row.state === "off" ? "azure_devops.enabled" : "azure_devops.connections";
}

// What a GitLab host says where there is nothing to open.
function setupHint(row) {
  return "GitLab: set " + row.kind + ".enabled and " + row.kind + ".connections in your user config";
}

function setupState(row) {
  if (row.state === "off") return SETUP_LABELS[row.kind] + " is off";
  if (row.state === "no_connection") return "No connection for this organization";
  return row.kind === null ? "agentflow doesn't know this host" : "Looks like " + SETUP_LABELS[row.kind];
}

function setupRowNode(row) {
  const name = [row.hostname, row.organization].filter(Boolean).join(" / ") || SETUP_LABELS[row.kind] || "Unknown host";
  const n = row.repos.length;
  const target = setupTarget(row);
  let action = null;
  if (connectable(row)) {
    action = el("button", { type: "button", class: "primary", "aria-label": "Connect " + name, text: "Connect", onclick: () => openConnect(row) });
  } else if (target) {
    action = el("a", { href: settingsLink("you", "integrations", { key: target }), "aria-label": "Set up " + name, text: "Set up" });
  }
  return el("div", { class: "frow setup-row" },
    el("div", {}, el("div", { class: "lbl", text: name }),
      el("div", { class: "help", text: n + (n === 1 ? " repository: " : " repositories: ") + row.repos.join(", ") })),
    el("div", { class: "ctl" }, el("div", { class: row.state === "unknown_host" ? "st-warn" : null, text: setupState(row) }),
      action ? null : el("div", { class: "help", text: setupHint(row) })),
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

// ------------------------------------------------------------------ Integrations: the saved GitHub Enterprise connections

// The `github_enterprise.connections` field is one line per connection of the user file, with the switch on or off:
// nothing is typed here (connect_form.js adds a connection and replaces its token). The lines follow the file's own list,
// so an entry agentflow refuses is still shown. While GitHub Enterprise is on, `GET /api/user-config` lists each entry it
// accepts with what is stored for it. Every value is set as text.

const GHE_PATH = "/api/user-config/ghe/";
const GHE_CONN_KEY = keyId(["github_enterprise", "connections"]);
const GHE_ON_KEY = keyId(["github_enterprise", "enabled"]);
const GHE_LAST_TEXT = "Turn GitHub Enterprise off first, or add another connection.";  // the server's refusal of the last connection
const GHE_BROKEN = "agentflow can't read this: edit your user file by hand.";
const GHE_NO_KEYCHAIN = "agentflow has no keychain on this computer; press Replace token and keep it in a file.";
const GHE_KEPT = { keychain: "in the keychain", file: "in an owner-only file" };
const GHE_KEYS = ["hostname", "organization", "token", "git_auth"];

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

function showGhe(key, out, lines) {
  userSettings.gheShown.set(key, lines);
  out.replaceChildren(...lineNodes(lines));
}

// Check again: the server tests the stored token, so nothing is sent but the connection's name.
async function gheRequest(hostname, organization, out) {
  const key = gheKey(hostname, organization);
  showGhe(key, out, [{ level: "muted", text: "Checking…" }]);
  let answer;
  try {
    answer = await api(GHE_PATH + "test", { hostname: hostname, organization: organization }, null);
  } catch (err) {
    showGhe(key, out, [{ level: "fail", text: String(err.message) }]);
    return;
  }
  const lines = checkLines(answer.checks);
  showGhe(key, out, lines.length ? lines : [{ level: answer.ok ? "ok" : "fail", text: answer.ok ? "Passed." : "The check did not pass." }]);
  toast(answer.ok ? "The connection passed" : "The check failed: see the rows");
  await refreshIntegrations();
}

// Remove: only after a confirmation, through the user file's own save (a stale page is refused with a 409), and the stored
// token is forgotten with it.
function removeGheConnection(status) {
  const pending = userSettings.edits.size > 0;
  dialog("Remove this connection?", [
    el("p", { text: status.hostname + " / " + status.organization }),
    el("p", { class: "muted", text: "Its stored token is forgotten too." + (pending ? " Your unsaved changes in Your settings are dropped." : "") }),
  ], async () => {
    let answer;
    try {
      answer = await api(GHE_PATH + "remove", { base_sha256: userSettings.data.sha256, hostname: status.hostname,
        organization: status.organization, confirm: true }, null);
    } catch (err) {
      if (err.status === 409 && err.message !== GHE_LAST_TEXT) { $("dlg").close(); conflictDialog("you", err.message); return false; }
      toast("Not removed: " + err.message);
      return false;
    }
    userSettings.gheShown.delete(gheKey(status.hostname, status.organization));
    toast(answer.token_forgotten === false && answer.error ? "Connection removed; its token could not be forgotten: " + String(answer.error) : "Connection removed");
    await afterUserSave();
    return true;
  }, "Remove", false);
}

// One connection of the file. `status` is what the server lists for it, null while the switch is off; a `broken` entry
// has no action.
function gheRow(rec, index, status, broken, readonly) {
  const named = rec && typeof rec === "object" ? [rec.hostname, rec.organization].filter((v) => typeof v === "string" && v) : [];
  const name = named.join(" / ") || "Entry " + (index + 1);
  const title = el("b", { text: name });
  if (broken) return el("div", { class: "conn-row" }, title, el("div", { class: "st-warn", text: GHE_BROKEN }));
  const conn = status || rec;
  const key = gheKey(conn.hostname, conn.organization);
  const repos = status && Array.isArray(status.repos) ? status.repos : [];
  const out = el("div", { class: "conn-out", "aria-live": "polite" }, lineNodes(userSettings.gheShown.get(key) || []));
  const action = (text, props) => el("button", { type: "button", text: text, "aria-label": text + " " + name, ...props });
  return el("div", { class: "conn-row" }, title,
    repos.length ? el("div", { class: "help", text: "Serves " + repos.join(", ") }) : null,
    el("div", { class: "help", text: status ? gheLine(status) : gheOffLine(rec.token) }),
    rec.token === "keychain" && !hasKeychain(userSettings.data) ? el("div", { class: "st-warn", text: GHE_NO_KEYCHAIN }) : null,
    el("div", { class: "opts" },
      status ? action("Check again", { onclick: () => gheRequest(conn.hostname, conn.organization, out) }) : null,  // it reads the stored token
      gheEnvName(rec.token) ? null : action("Replace token", { disabled: readonly,
        onclick: () => { userSettings.gheShown.delete(key); openConnect(conn); } }),
      action("Remove", { class: "danger", disabled: readonly, onclick: () => removeGheConnection(conn) })),
    out);
}

// The `github_enterprise.connections` field.
function gheLinesInput(field, id) {
  const data = userSettings.data;
  const ro = !!field.readonly;
  const value = valueOf(field, userSettings);
  const listed = Array.isArray(value) ? value : [];
  const seen = new Set();
  const rows = listed.map((rec, index) => {
    const status = rec && typeof rec === "object" ? gheStatusFor(data, index, rec.hostname, rec.organization) : null;
    let broken = !status;
    if (!gheOn(data)) {  // nothing is listed: a repeat of an earlier entry is refused too
      broken = !gheReadable(rec) || seen.has(gheKey(rec.hostname, rec.organization));
      if (!broken) seen.add(gheKey(rec.hostname, rec.organization));
    }
    return gheRow(rec, index, status, broken, ro);
  });
  let none = null;
  if (value && !Array.isArray(value)) none = el("div", { class: "st-warn", text: GHE_BROKEN });
  else if (!listed.length) none = el("div", { class: "muted", text: "No connection yet." });
  const add = el("button", { type: "button", text: "+ Connect another host", disabled: ro || listed.length >= (field.max || 8),
    onclick: () => openConnect(null) });
  return el("div", { class: "full conns ghe-lines", id: id }, el("div", { class: "conn-rows" }, rows), none, el("div", { class: "opts" }, add));
}
