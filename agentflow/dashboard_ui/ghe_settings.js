"use strict";

// ------------------------------------------------------------------ Integrations: the GitHub Enterprise panel

// The panel is the `github_enterprise.connections` field of the Integrations section (a `records` field that
// `settings.js` hands to `gheRecordsInput`). It follows the Azure DevOps panel of user_settings.js: its rows add and edit the
// connections through the field's own edit and the section's Save, and a saved connection also shows what is stored and
// offers Test connection, Save token and Remove. It is drawn while GitHub Enterprise is on, or while the switch is being
// turned on (an unsaved edit); with the switch off and no edit it is one note. Every label is text, and the token is
// typed into a password field that no reply ever fills and that is cleared after each request.

const GHE_PATH = "/api/user-config/ghe/";
const GHE_CONN_KEY = keyId(["github_enterprise", "connections"]);
const GHE_ON_KEY = keyId(["github_enterprise", "enabled"]);
const GHE_SOURCES = ["keychain", "file", "env"];
const GHE_GIT_AUTHS = ["token", "credential_manager"];
const GHE_OFF_NOTE = "GitHub Enterprise is off. Turn it on above to add a connection.";
const GHE_NEEDS_SAVE = "Save, then store the token here.";
const GHE_SAVED_OFF = "Saved; paste a token and press Save token.";
const GHE_ENV_OFF = "This token is read from the environment; turn GitHub Enterprise on in your user config.";
const GHE_HELD_NOTE = "Connections saved. Store a token with Save token, then save again to turn GitHub Enterprise on.";
const GHE_LAST_TEXT = "Turn GitHub Enterprise off first, or add another connection.";  // the server's refusal of the last connection

const gheOf = (data) => {
  const on = integrationsOf(data);
  return on && on.github_enterprise && typeof on.github_enterprise === "object" ? on.github_enterprise : null;
};
const gheOn = (data) => { const g = gheOf(data); return !!g && g.enabled === true; };
const gheStatuses = (data) => (gheOn(data) && Array.isArray(gheOf(data).connections) ? gheOf(data).connections : []);

const gheLower = (v) => String(v === undefined || v === null ? "" : v).toLowerCase();
const gheKey = (hostname, organization) => gheLower(hostname) + "/" + gheLower(organization);

// The status of the connection a row shows: the listed one at this position with this hostname and organization, else null.
const gheStatusFor = (data, index, hostname, organization) => gheStatuses(data).find((c) =>
  c.index === index && gheLower(c.hostname) === gheLower(hostname) && gheLower(c.organization) === gheLower(organization)) || null;

const gheEnvName = (token) => (typeof token === "string" && token.startsWith("env:") ? token.slice(4) : "");

// What is stored for a connection, in one line: "a token is stored, last checked 2026-12-09, repo scope OK".
function gheLine(c) {
  const env = c && typeof c.token === "string" && c.token.startsWith("env:");
  if (!env && (!c || c.stored !== true)) return "no token stored";
  const parts = [env ? "the token is read from the environment variable " + gheEnvName(c.token) : "a token is stored"];
  if (typeof c.checked_at === "string") parts.push("last checked " + c.checked_at.slice(0, 10));
  if (Array.isArray(c.scopes)) parts.push(c.scopes.includes("repo") ? "repo scope OK" : "missing the repo scope");
  return parts.join(", ");
}

// The record a row saves: what the record had, with the row's own fields. `git_auth` stays out while it is the default
// and the record had none.
function gheRecord(orig, hostname, organization, source, envName, gitAuth) {
  const rec = { ...orig };
  if (hostname) rec.hostname = hostname; else delete rec.hostname;
  if (organization) rec.organization = organization; else delete rec.organization;
  rec.token = source === "env" ? "env:" + envName : source;
  if (orig.git_auth !== undefined || gitAuth !== GHE_GIT_AUTHS[0]) rec.git_auth = gitAuth; else delete rec.git_auth;
  return rec;
}

// A save that turns GitHub Enterprise on together with its connections is sent in two: the connections now, the switch
// after a token is stored. `{changes, held}`, or null when the edits are anything else.
function gheSaveSplit(edits) {
  const on = edits.get(GHE_ON_KEY);
  if (!on || on.value !== true || !edits.has(GHE_CONN_KEY)) return null;
  return { changes: [...edits.values()].filter((e) => keyId(e.key) !== GHE_ON_KEY), held: on };
}

// After the connections were saved: the switch edit comes back, to be saved on its own once a token is stored.
function gheReapply(held) {
  const sections = (userSettings.data && userSettings.data.sections) || [];
  for (const sec of sections) {
    const field = (sec.fields || []).find((f) => keyId(f.key) === GHE_ON_KEY);
    if (field) { setEdit(field, held.value, userSettings); renderSettingsPage(); return; }
  }
}

// The switch was changed: turning it on opens a blank connection row the next time the panel is drawn.
function gheSwitched(on) {
  if (on && !gheOn(userSettings.data)) userSettings.openGheForm = true;
}

function showGhe(key, out, lines) {
  userSettings.gheShown.set(key, lines);
  out.replaceChildren(...lineNodes(lines));
}

// One request of the panel: `action` is "test" or "token". The pasted token is sent only in the body, and the field is
// cleared when the request is over, whatever it answered.
async function gheRequest(action, hostname, organization, input, out) {
  const pat = input ? String(input.value || "") : "";
  const key = gheKey(hostname, organization);
  if (action === "token" && !pat) { showGhe(key, out, [{ level: "muted", text: "Paste a token first." }]); return; }
  const body = { hostname: hostname, organization: organization };
  if (pat) body.pat = pat;
  showGhe(key, out, [{ level: "muted", text: "Checking…" }]);
  let answer = null;
  let failure = null;
  try {
    answer = await api(GHE_PATH + action, body, null);
  } catch (err) {
    failure = err;
  } finally {
    if (input) input.value = "";
  }
  if (failure) {
    showGhe(key, out, [{ level: "fail", text: String(failure.message) }]);
    return;
  }
  const lines = checkLines(answer.checks);
  showGhe(key, out, lines.length ? lines : [{ level: answer.ok ? "ok" : "fail", text: answer.ok ? "Passed." : "The check did not pass." }]);
  toast(action === "token" ? "Token stored" : answer.ok ? "The connection passed" : "The check failed: see the rows");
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

// The `github_enterprise.connections` field: one row per connection (hostname, organization, token source, git sign-in),
// a status line, and the token actions. An edit sends the whole list, `null` when no row is left.
function gheRecordsInput(field, id, scope) {
  const data = userSettings.data;
  const box = el("div", { class: "full conns", id: id });
  const turningOn = scope.edits.get(GHE_ON_KEY);
  const on = gheOn(data);
  if (!on && !(turningOn && turningOn.value === true)) {
    box.append(el("div", { class: "muted", text: GHE_OFF_NOTE }));
    return box;
  }
  const ro = !!field.readonly;
  const keychain = hasKeychain(data);
  const saved = (baseOf(field) || []).filter((r) => r && typeof r === "object");
  const isSaved = (rec) => saved.some((s) => gheLower(s.hostname) === gheLower(rec.hostname) && gheLower(s.organization) === gheLower(rec.organization));
  const rows = el("div", { class: "conn-rows" });
  const entries = [];
  const live = () => entries.filter((e) => !e.gone);
  const collect = () => {
    const list = [];
    for (const e of live()) {
      const hostname = e.hostname.value.trim();
      const organization = e.org.value.trim();
      if (!hostname && !organization && !Object.keys(e.orig).length) continue;  // a blank row is no connection yet
      list.push(gheRecord(e.orig, hostname, organization, e.source.value, e.env.value.trim(), e.auth.value));
    }
    setEdit(field, list.length ? list : null, scope);
  };
  const addRow = (orig, index) => {
    const kept = Object.keys(orig).length > 0 && isSaved(orig);  // a saved connection's name is read only (D12)
    const hostname = el("input", { type: "text", value: orig.hostname || "", "aria-label": "GitHub Enterprise hostname", disabled: ro || kept,
      placeholder: "github.example.com" });
    const org = el("input", { type: "text", value: orig.organization || "", "aria-label": "Organization (or user)", disabled: ro || kept,
      placeholder: "organization or user" });
    const stuck = !keychain && orig.token === "keychain";  // still shown, so the row never hides what your file says
    const sources = GHE_SOURCES.filter((o) => o !== "keychain" || keychain || stuck);
    const source = el("select", { "aria-label": "Token source", disabled: ro },
      sources.map((o) => el("option", { value: o, text: stuck && o === "keychain" ? "keychain (not supported here)" : o })));
    source.value = typeof orig.token === "string" && orig.token.startsWith("env:") ? "env" : sources.includes(orig.token) ? orig.token : sources[0];
    const env = el("input", { type: "text", value: gheEnvName(orig.token), "aria-label": "Variable name", disabled: ro, placeholder: "variable name" });
    const envBox = el("div", {}, source.value === "env" ? env : null);
    const auth = el("select", { "aria-label": "Git sign-in", disabled: ro }, GHE_GIT_AUTHS.map((o) => el("option", { value: o, text: o })));
    auth.value = orig.git_auth || GHE_GIT_AUTHS[0];
    const entry = { orig: orig, hostname: hostname, org: org, source: source, env: env, auth: auth, gone: false };
    entries.push(entry);
    hostname.addEventListener("input", collect);
    org.addEventListener("input", collect);
    env.addEventListener("input", collect);
    auth.addEventListener("change", collect);
    source.addEventListener("change", () => { envBox.replaceChildren(source.value === "env" ? env : null); collect(); });
    const status = kept ? gheStatusFor(data, index, orig.hostname, orig.organization) : null;
    const out = el("div", { class: "conn-out", "aria-live": "polite" }, lineNodes(userSettings.gheShown.get(gheKey(orig.hostname, orig.organization)) || []));
    const envRow = source.value === "env";
    const text = status ? gheLine(status) : !kept ? GHE_NEEDS_SAVE : envRow ? GHE_ENV_OFF : GHE_SAVED_OFF;
    const pat = patInput();
    const names = () => [hostname.value.trim(), org.value.trim()];
    const target = { hostname: orig.hostname, organization: orig.organization };
    const discard = kept ? null : el("button", { type: "button", text: "×", title: "Discard this row", "aria-label": "Discard this row", disabled: ro,
      onclick: () => { entry.gone = true; row.remove(); collect(); } });
    const actions = el("div", { class: "map-row" }, pat,
      el("button", { type: "button", text: "Test connection", onclick: () => gheRequest("test", ...names(), pat, out) }),
      kept && !envRow ? el("button", { type: "button", text: "Save token", onclick: () => gheRequest("token", ...names(), pat, out) }) : null,
      kept ? el("button", { type: "button", class: "danger", text: "Remove", onclick: () => removeGheConnection(status || target) }) : null);
    const row = el("div", { class: "conn-row" }, el("div", { class: "map-row" }, hostname, org, source, envBox, auth, discard),
      el("div", { class: "muted conn-line", text: text }),
      stuck ? el("div", { class: "conn-line", text: noKeychainNote("file or env") }) : null, actions, out);
    rows.append(row);
    return entry;
  };
  const listed = (valueOf(field, scope) || []).filter((r) => r && typeof r === "object");
  listed.forEach((rec, i) => addRow(rec, i));
  const open = userSettings.openGheForm;
  userSettings.openGheForm = false;
  if (open && !listed.length) addRow({}, -1);
  const add = el("button", { type: "button", text: "+ Add a connection", disabled: ro || live().length >= (field.max || 8),
    onclick: () => { addRow({}, -1).hostname.focus(); } });
  box.append(rows, el("div", { class: "opts" }, add));
  return box;
}
