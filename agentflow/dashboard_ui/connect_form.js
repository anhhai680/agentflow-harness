"use strict";

// ------------------------------------------------------------------ Integrations: the form that connects a host

// One form and one button (connect-hosts H2, `POST /api/user-config/connect`): an address, the organizations, a token or
// a variable name, and where the token is kept. The token is held by its password field only: it goes into the one request
// that checks and stores it, and the field is emptied when that succeeds, when the form closes and when the page is left.
// Nothing here writes browser storage, the address or `userSettings`. Every value a reply holds is set as text.
// The pure helpers come first and touch no DOM.

const CONNECT_PATH = "/api/user-config/connect";
const CONNECT_MAX = 8;  // organizations in one request
const CONNECT_KINDS = [["", "choose…"], ["github_enterprise", "GitHub Enterprise"], ["gitlab_enterprise", "GitLab"]];
const CONNECT_STORES = [["keychain", "This computer's keychain"], ["file", "An owner-only file"], ["env", "An environment variable"]];
const CONNECT_GIT = [["token", "The same token"], ["credential_manager", "My git credential manager"]];
const CONNECT_KEPT = {
  keychain: "The token will be kept in this computer's keychain.",
  file: "The token will be kept in an owner-only file.",
  env: "The token is read from the environment variable; nothing is stored.",
};
const CONNECT_SCOPES = "Scopes: repo, and workflow if a repository has GitHub Actions. The link opens with both chosen.";
const CONNECT_STALE = "Your user config changed on disk. Press Connect again.";
const CONNECT_LEFT = "could not be removed: ";  // in an `error` that names a stored token not taken back (`host_connect.NOT_REMOVED`)
const CONNECT_DROPPED = "Your unsaved changes to the GitHub Enterprise settings were dropped, so they can't undo this connection.";
const CONNECT_MARKS = { ok: ["✓", "st-ok"], warn: ["!", "st-warn"], fail: ["✗", "st-bad"] };
// The page holds no URL literal and requests nothing from a host: this starts the address the field shows and the token
// page the developer opens.
const CONNECT_SCHEME = "https:" + "//";

const HOST_NAME = /^[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)+$/;  // a plain DNS name with a dot
const plainHost = (name) => typeof name === "string" && name.length <= 253 && HOST_NAME.test(name);

// The kind a host name says: a built-in host is that host; `github.`, `gitlab.` and `.ghe.com` only suggest one.
function guessKind(host) {
  const under = (name) => host === name || host.endsWith("." + name);
  if (under("github.com")) return "github";
  if (under("gitlab.com")) return "gitlab";
  if (under("dev.azure.com") || under("visualstudio.com")) return "azure_devops";
  if (host.startsWith("github.") || host.endsWith(".ghe.com")) return "github_enterprise";
  return host.startsWith("gitlab.") ? "gitlab_enterprise" : null;
}

// `{kind, hostname, organization}` of a clone or browser address, or null. A user name or password in it is dropped.
function readRepoUrl(text) {
  const value = String(text || "").trim();
  let found = /^https:\/\/(?:[^/?#]*@)?([^/?#@]*)(\/\S*)?$/i.exec(value);
  if (!found) found = /^ssh:\/\/git@([^/?#@:]+)(?::\d+)?(\/\S*)$/i.exec(value) || /^git@([^/?#@:]+):(\S*)$/i.exec(value);
  if (!found) return null;
  const rest = found[2] || "";
  if (rest.includes("@") || !plainHost(found[1])) return null;  // an "@" further on: the "host" may be part of a password
  let host = found[1].toLowerCase();
  const path = rest.split(/[?#]/)[0].split("/").filter(Boolean);
  const kind = guessKind(host);
  let organization = path[0];
  if (kind === "azure_devops") {
    if (host === "ssh.dev.azure.com" || host.startsWith("vs-ssh.")) { if (path[0] === "v3") organization = path[1]; }
    else if (host.endsWith(".visualstudio.com")) organization = host.split(".")[0];
    host = "dev.azure.com";
  } else if (kind === "github") host = "github.com";
  if (!organization || !/^[A-Za-z0-9_.-]+$/.test(organization) || /^\.+$/.test(organization)) return null;
  if (path.length === 1 && organization.endsWith(".git")) return null;
  return { kind: kind, hostname: host, organization: organization };
}

// The host's page that makes a token with both scopes chosen, or null when the name isn't a plain DNS name.
const tokenPage = (hostname) => (plainHost(hostname)
  ? CONNECT_SCHEME + hostname + "/settings/tokens/new?scopes=repo,workflow&description=agentflow" : null);

const sameHost = (a, b) => String(a).toLowerCase() === String(b).toLowerCase();

// The kind a host is known to be, from a saved connection or a repository's row that isn't a guess; else null.
function knownKind(data, hostname) {
  const ghe = gheOf(data);
  if (ghe && Array.isArray(ghe.connections) && ghe.connections.some((c) => sameHost(c.hostname, hostname))) return "github_enterprise";
  const row = setupRows(data).find((r) => r.state !== "unknown_host" && sameHost(r.hostname, hostname));
  return row ? row.kind : null;
}

// The other organizations of `hostname` that a repository needs, `[{organization, count}]`.
function otherOrganizations(data, hostname, organization) {
  const found = new Map();
  for (const row of setupRows(data)) {
    const fits = row.kind === "github_enterprise" || row.state === "unknown_host";
    const name = row.organization.toLowerCase();
    if (!fits || !name || !sameHost(row.hostname, hostname) || name === organization.toLowerCase()) continue;
    const entry = found.get(name) || { organization: row.organization, repos: new Set() };
    row.repos.forEach((repo) => entry.repos.add(repo));
    found.set(name, entry);
  }
  return [...found.values()].map((e) => ({ organization: e.organization, count: e.repos.size }));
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
async function refreshAfterConnect() {
  userSettings.edits.delete(GHE_CONN_KEY);
  userSettings.edits.delete(GHE_ON_KEY);
  ui.workflow = null;
  await rereadUserSettings();
  await loadRepos();
  if (ui.view === "settings") renderSettingsPage();
  loadInfo();
  boardRefresh();
  if (ui.view === "settings" && !settings.edits.size && !settings.yamlDirty) showRepoSettings();
}

// ------------------------------------------------------------------ the dialog

// `current` is the form on screen; `wired` says the two page listeners are in place.
const connectForm = { current: null, wired: false };

// Empty the field at once and give the form up: a late answer draws nothing into it.
function leaveConnect() {
  if (connectForm.current) connectForm.current.wipe();
}

function closeConnect() {
  leaveConnect();
  $("connect").close();
}

function connectSelect(label, options, value) {
  const select = el("select", { "aria-label": label }, options.map(([v, text]) => el("option", { value: v, text: text })));
  select.value = value;
  return select;
}

function connectInput(type, label, placeholder) {
  const input = el("input", { type: type, "aria-label": label, placeholder: placeholder, spellcheck: "false" });
  input.autocomplete = "off";
  input.value = "";
  return input;
}

const tokenPageLink = (hostname) => (tokenPage(hostname)
  ? el("a", { href: tokenPage(hostname), target: "_blank", rel: "noopener noreferrer", text: "Create a token on " + hostname + " ↗" }) : null);

// `start` is a `setup` row, a saved connection (Replace token: its address and organization are fixed), or null.
function openConnect(start) {
  if (!connectForm.wired) {
    connectForm.wired = true;
    window.addEventListener("hashchange", closeConnect);
    window.addEventListener("pagehide", closeConnect);
  }
  leaveConnect();
  const replace = !!start && start.state === undefined;
  const keychain = !!integrationsOf(userSettings.data) && integrationsOf(userSettings.data).keychain === true;
  const source = replace ? (gheEnvName(start.token) ? "env" : start.token) : "keychain";
  const state = { info: null, kind: null, busy: false, left: false };

  const url = connectInput("text", "Repository URL", "Paste a repository URL, HTTPS or SSH");
  const token = connectInput("password", "Token", "Paste the token");
  const envName = connectInput("text", "Variable name", "Variable name");
  const store = connectSelect("Keep the token in", CONNECT_STORES.filter(([v]) => v !== "keychain" || keychain),
    source === "keychain" && !keychain ? "file" : source);
  const git = connectSelect("Git signs in with", CONNECT_GIT, (replace && start.git_auth) || CONNECT_GIT[0][0]);
  const read = el("div", { class: "help read" });
  const orgs = el("div", { class: "checks" });
  const sign = el("div");
  const out = el("div", { "aria-live": "polite" });
  const go = el("button", { type: "button", class: "primary", text: "Connect", onclick: () => submit() });
  let boxes = [];

  state.wipe = () => { state.left = true; token.value = ""; };

  const ready = () => !!state.info && state.kind === "github_enterprise";
  const press = () => {
    go.disabled = state.busy || !ready();
    go.textContent = state.info ? "Connect to " + state.info.hostname : "Connect";
  };

  // The sign-in parts are built once: redrawing them would shut an open Advanced under the person using it.
  const pageLink = el("div", { class: "opts" });
  const secret = el("div");  // the token, or the name of the variable that holds it
  const kept = el("p", { class: "help" });
  const signParts = [el("h4", { text: "Sign in" }), el("p", { class: "help", text: CONNECT_SCOPES }), pageLink, secret, kept,
    el("details", {}, el("summary", { text: "Advanced" }), el("label", {}, "Keep the token in ", store),
      el("label", {}, "Git signs in with ", git))];

  function drawStore() {
    secret.replaceChildren(store.value === "env" ? envName : token);
    kept.replaceChildren(CONNECT_KEPT[store.value]);
  }

  function drawSign() {
    press();
    if (!ready()) { sign.replaceChildren(); return; }
    const link = tokenPageLink(state.info.hostname);
    pageLink.replaceChildren(...(link ? [link] : []));
    drawStore();
    sign.replaceChildren(...signParts);
  }

  // Why the button stays off for a host this form can't connect.
  function otherHost() {
    if (state.kind === "github") return [el("p", { class: "muted", text: "github.com needs no connection: it uses the GitHub CLI." })];
    if (state.kind === "gitlab" || state.kind === "gitlab_enterprise") {
      return [el("p", { class: "muted", text: setupHint({ kind: state.kind }) })];
    }
    if (state.kind !== "azure_devops") return [];
    const key = azureOn(userSettings.data) ? "azure_devops.connections" : "azure_devops.enabled";
    return [el("p", { class: "muted" }, "Azure DevOps isn't connected here yet. ",
      el("a", { href: settingsLink("you", "integrations", { key: key }), text: "Set up Azure DevOps" }))];
  }

  function drawKind() {
    drawSign();
    boxes = [];
    if (ready() && !replace) {
      boxes = otherOrganizations(userSettings.data, state.info.hostname, state.info.organization).map((other, i) => {
        const box = el("input", { type: "checkbox" });
        box.checked = i < CONNECT_MAX - 1;
        return { box: box, organization: other.organization,
          label: el("label", {}, box, " Also connect " + other.organization + " (" + other.count + ")") };
      });
    }
    orgs.replaceChildren(...(ready() ? boxes.map((b) => b.label) : otherHost()));
  }

  function drawRead(info, known) {
    if (!info) {
      read.replaceChildren(url.value ? "That doesn't look like a repository URL." : "agentflow reads the host and organization from it.");
      return;
    }
    const names = "host " + info.hostname + " · organization " + info.organization;
    if (known) {
      read.replaceChildren(el("span", { class: "st-ok", text: "✓ " }), (SETUP_LABELS[known] ? SETUP_LABELS[known] + " · " : "") + names);
      return;
    }
    const pick = connectSelect("Kind of host", CONNECT_KINDS, state.kind || "");
    pick.addEventListener("change", () => { state.kind = pick.value || null; out.replaceChildren(); drawKind(); });
    read.replaceChildren(el("span", { class: "st-ok", text: "✓ " }), names + ". It is ", pick);
  }

  function readAddress() {
    state.info = replace ? { hostname: start.hostname, organization: start.organization } : readRepoUrl(url.value);
    const info = state.info;
    const builtIn = info && ["github", "gitlab", "azure_devops"].includes(info.kind) ? info.kind : null;
    const known = !info ? null : replace ? "github_enterprise" : builtIn || knownKind(userSettings.data, info.hostname);
    state.kind = known || (info ? info.kind : null);
    drawRead(info, known);
    drawKind();
  }

  function request() {
    const body = { base_sha256: userSettings.data && userSettings.data.sha256, kind: state.kind, hostname: state.info.hostname,
      organizations: [state.info.organization, ...boxes.filter((b) => b.box.checked).map((b) => b.organization)].slice(0, CONNECT_MAX),
      sign_in: store.value === "env" ? "env" : "token" };
    if (body.sign_in === "env") body.env_name = String(envName.value || "").trim();
    else Object.assign(body, { token: String(token.value || "").trim(), store: store.value });
    body.git_auth = git.value;
    return body;
  }

  const actionNode = (action) => {
    if (action === "open_token_page") return tokenPageLink(state.info.hostname);
    if (action !== "use_file") return null;
    return el("button", { type: "button", text: "Keep the token in an owner-only file",
      onclick: () => { store.value = "file"; drawStore(); } });
  };

  function checkRow(check) {
    const mark = Object.prototype.hasOwnProperty.call(CONNECT_MARKS, check.status) ? CONNECT_MARKS[check.status] : CONNECT_MARKS.warn;
    const org = check.organization ? String(check.organization) + " · " : "";
    const action = actionNode(check.action);
    return el("li", { class: mark[1] }, el("span", { text: mark[0] + " " + org + String(check.name) + ": " + String(check.detail) }),
      check.status !== "ok" && check.fix ? el("div", { class: "help", text: String(check.fix) }) : null,
      action ? el("div", { class: "opts" }, action) : null);
  }

  // A token left in its place was saved, so then only the connection was not.
  const notSaved = (left) => el("p", { class: "muted", text: left ? "The connection was not saved." : "Nothing was saved." });

  // `error` beside the checks: a stored token that could not be taken back.
  function drawFailed(checks, error) {
    const rows = (Array.isArray(checks) ? checks : []).filter((c) => c && typeof c === "object");
    out.replaceChildren(el("ul", { class: "conchecks" }, rows.map(checkRow)),
      ...(error ? [el("p", { class: "st-bad", text: String(error) })] : []), notSaved(Boolean(error)));
  }

  function drawRefused(failure) {
    const message = String(failure.message);
    const left = message.includes(CONNECT_LEFT);
    const stale = failure.status === 409;
    out.replaceChildren(...(!stale || left ? [el("p", { class: "st-bad", text: message })] : []),
      ...(stale ? [el("p", { class: "st-warn", text: CONNECT_STALE })] : []),
      ...([400, 411, 415].includes(failure.status) ? [notSaved(left)] : []));
  }

  function drawDone(answer, dropped) {
    const list = (value) => (Array.isArray(value) ? value.map(String) : []);
    const made = list(answer.connected).map((name) => name.replace("/", " / "));
    const names = list(answer.ready);
    const done = el("button", { type: "button", class: "primary", text: "Done", onclick: closeConnect });
    const parts = [
      el("p", { class: "st-ok", role: "status", text: "✓ Connected " + made.join(" and ") + "." }),
      names.length ? el("p", { text: "Ready to run: " + names.join(", ") + "." }) : null,
      dropped ? el("p", { class: "muted", text: CONNECT_DROPPED }) : null,
      typeof answer.diff === "string" && answer.diff
        ? el("details", {}, el("summary", { text: "What changed in your user file" }), diffNode(answer.diff)) : null,
      el("div", { class: "opts" }, done),
    ];
    $("connect-body").replaceChildren(...parts.filter(Boolean));
    done.focus();
  }

  async function submit() {
    if (state.busy || !ready()) return;
    const body = request();
    const env = body.sign_in === "env";
    if (!(env ? body.env_name : body.token)) {
      out.replaceChildren(el("p", { class: "st-bad", text: env ? "Enter a variable name first." : "Paste a token first." }));
      (env ? envName : token).focus();
      return;
    }
    state.busy = true;
    press();
    out.replaceChildren(el("p", { class: "muted", text: "Checking…" }));
    let answer = null;
    let failure = null;
    try {
      answer = await api(CONNECT_PATH, body, null);
    } catch (err) {
      failure = err;
    }
    state.busy = false;
    if (answer && answer.ok === true) {
      token.value = "";
      const dropped = userSettings.edits.has(GHE_CONN_KEY) || userSettings.edits.has(GHE_ON_KEY);
      if (!state.left) drawDone(answer, dropped);
      await refreshAfterConnect();
      return;
    }
    if (failure && failure.status === 409) await rereadUserSettings();
    if (state.left) return;
    press();
    if (failure) drawRefused(failure);
    else drawFailed(answer.checks, answer.error);
  }

  url.addEventListener("input", () => { out.replaceChildren(); readAddress(); });
  store.addEventListener("change", drawStore);
  if (start) {
    url.value = start.hostname && start.organization ? CONNECT_SCHEME + start.hostname + "/" + start.organization : "";
    url.disabled = replace;
  }
  if (replace) envName.value = gheEnvName(start.token);

  const dialogBox = $("connect");
  dialogBox.oncancel = () => state.wipe();
  dialogBox.onclose = () => { if (!dialogBox.open) state.wipe(); };  // a late close event must not give up the next form
  connectForm.current = state;
  $("connect-title").textContent = replace ? "Replace the token" : "Connect a host";
  $("connect-body").replaceChildren(el("h4", { text: "Repository" }), url, read, orgs, sign, out,
    el("div", { class: "opts" }, go, el("button", { type: "button", text: "Cancel", onclick: closeConnect })));
  readAddress();
  dialogBox.showModal();
  if (start && ready()) token.focus();
}

// Open the form for the repository `name`, from its "needs …" text or the Board's banner; with no row for it, Integrations.
async function connectRepo(name) {
  if (!userSettings.data) {
    try {
      userSettings.data = await api("/api/user-config", undefined, null);
    } catch (err) {
      toast("Could not load your user config: " + err.message);
    }
  }
  const rows = setupRows(userSettings.data).filter((r) => connectable(r) && r.repos.includes(name));
  const row = rows.find((r) => r.kind === "github_enterprise" && r.state !== "unknown_host") || rows[0];
  if (row) openConnect(row);
  else location.hash = settingsLink("you", "integrations", { q: null, show: null });
}
