"use strict";

// ------------------------------------------------------------------ Integrations: the form that connects a host

// One form and one button (connect-hosts H2 and H3, `POST /api/user-config/connect`): an address, the organizations, a
// sign-in (a token, a variable name or, for Azure DevOps, the Azure CLI) and where the token is kept. The token is held by
// its password field only: it goes into the one request
// that checks and stores it, and the field is emptied when that succeeds, when the form closes and when the page is left.
// What only GitLab has is in connect_gitlab.js; what the page reads again after a connect is in connect.js.
// Nothing here writes browser storage, the address or `userSettings`. Every value a reply holds is set as text.
// The pure helpers come first and touch no DOM.

const CONNECT_PATH = "/api/user-config/connect";
const CONNECT_MAX = 8;  // organizations in one request
const CONNECT_KINDS = [["", "choose…"], ["github_enterprise", "GitHub Enterprise"], ["gitlab_enterprise", "GitLab"]];
const CONNECT_STORES = [["keychain", "This computer's keychain"], ["file", "An owner-only file"], ["env", "An environment variable"]];
const CONNECT_GIT = [["token", "The same token"], ["credential_manager", "My git credential manager"]];
const AZURE_GIT = [["pat", "The same sign-in"], ["credential_manager", "My git credential manager"]];
const CONNECT_SIGNS = [["az_cli", "Azure CLI sign-in (no token to create)"], ["token", "Personal access token"]];  // Azure DevOps
const CONNECT_KEPT = {
  keychain: "The token will be kept in this computer's keychain.",
  file: "The token will be kept in an owner-only file.",
  env: "The token is read from the environment variable; nothing is stored.",
};
const CONNECT_SCOPES = "Scopes: repo, and workflow if a repository has GitHub Actions. The link opens with both chosen.";
const CONNECT_AZ_CLI = "Uses the account you signed in with az login. Nothing is stored.";
const AZURE_NEEDS = "The token needs Code (Read & write), Work Items (Read & write), Build (Read & execute).";
const AZURE_ONE_TOKEN = "One token can connect every organization it has access to. If yours covers only one, connect the others with their own.";
const AZURE_ADDRESS = "Paste the address of the Azure DevOps organization that holds this project.";
const CONNECT_STALE = "Your user config changed on disk. Press Connect again.";
const CONNECT_LEFT = "could not be removed: ";  // in an `error` that names a stored token not taken back (`host_connect.NOT_REMOVED`)
const connectDropped = (kind) => "Your unsaved changes to the " + SETUP_LABELS[kind] + " settings were dropped, so they can't undo this connection.";
// The two user-file keys Connect writes for a kind: an unsaved edit of either would undo it.
const connectKeys = (kind) => [keyId([kind, "connections"]), keyId([kind, "enabled"])];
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

const organizationName = (name) => typeof name === "string" && /^[A-Za-z0-9_.-]+$/.test(name) && !/^\.+$/.test(name);

// `{kind, hostname, organization}` of a clone or browser address, or null. A user name or password in it is dropped.
function readRepoUrl(text) {
  const value = String(text || "").trim();
  let found = /^https:\/\/(?:[^/?#]*@)?([^/?#@]*)(\/\S*)?$/i.exec(value);
  if (!found) found = /^ssh:\/\/git@([^/?#@:]+)(?::\d+)?(\/\S*)$/i.exec(value) || /^git@([^/?#@:]+):(\S*)$/i.exec(value)
    || /^[A-Za-z0-9_.-]+@(vs-ssh\.visualstudio\.com):(\S*)$/i.exec(value);  // `<organization>@`, as Azure DevOps writes it
  if (!found) return null;
  const rest = found[2] || "";
  if (rest.includes("@") || !plainHost(found[1])) return null;  // an "@" further on: the "host" may be part of a password
  let host = found[1].toLowerCase();
  const path = rest.split(/[?#]/)[0].split("/").filter(Boolean);
  const kind = guessKind(host);
  let organization = path[0];
  if (kind === "azure_devops") {  // the host `origin` uses, because git sends its token header only there
    const old = /^([a-z0-9-]+)\.visualstudio\.com$/.exec(host);
    if (host === "ssh.dev.azure.com" || host === "vs-ssh.visualstudio.com") {
      organization = path[0] === "v3" ? path[1] : undefined;
      host = "dev.azure.com";
    } else if (old) organization = old[1];
    else if (host !== "dev.azure.com") return null;
  } else if (kind === "github") host = "github.com";
  if (!organizationName(organization)) return null;
  if (path.length === 1 && organization.endsWith(".git")) return null;
  return { kind: kind, hostname: host, organization: kind === "azure_devops" ? organization.toLowerCase() : organization };
}

// The host's page that makes a token (GitHub Enterprise: with both scopes chosen; Azure DevOps: the organization's), or
// null when a name isn't one a URL can safely hold.
function tokenPage(hostname, organization) {
  if (!plainHost(hostname)) return null;
  const host = hostname.toLowerCase();
  if (host.endsWith(".visualstudio.com")) return CONNECT_SCHEME + hostname + "/_usersSettings/tokens";
  if (host !== "dev.azure.com") return CONNECT_SCHEME + hostname + "/settings/tokens/new?scopes=repo,workflow&description=agentflow";
  return organizationName(organization) ? CONNECT_SCHEME + hostname + "/" + organization + "/_usersSettings/tokens" : null;
}

const sameHost = (a, b) => String(a).toLowerCase() === String(b).toLowerCase();

// The kind a host is known to be, from a saved connection or a repository's row that isn't a guess; else null.
function knownKind(data, hostname) {
  const ghe = gheOf(data);
  if (ghe && Array.isArray(ghe.connections) && ghe.connections.some((c) => sameHost(c.hostname, hostname))) return "github_enterprise";
  const row = setupRows(data).find((r) => r.state !== "unknown_host" && sameHost(r.hostname, hostname));
  return row ? row.kind : null;
}

// The other organizations of `hostname` that a repository needs, `[{organization, count}]`. A row that only a connection
// naming its project can serve is none of them.
function otherOrganizations(data, hostname, organization, kind) {
  const found = new Map();
  for (const row of setupRows(data)) {
    const fits = kind === "azure_devops" ? row.kind === kind && !row.project
      : row.kind === "github_enterprise" || row.state === "unknown_host";
    const name = row.organization.toLowerCase();
    if (!fits || !name || !sameHost(row.hostname, hostname) || name === organization.toLowerCase()) continue;
    const entry = found.get(name) || { organization: row.organization, repos: new Set() };
    row.repos.forEach((repo) => entry.repos.add(repo));
    found.set(name, entry);
  }
  return [...found.values()].map((e) => ({ organization: e.organization, count: e.repos.size }));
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

function tokenPageLink(hostname, organization) {
  const href = tokenPage(hostname, organization);
  return href ? el("a", { href: href, target: "_blank", rel: "noopener noreferrer", text: "Create a token on " + hostname + " ↗" }) : null;
}

// The address a row or a saved connection puts in the form; "" when it doesn't name both.
function connectAddress(start) {
  if (!start.hostname || !start.organization) return "";
  return CONNECT_SCHEME + start.hostname + (start.hostname.endsWith(".visualstudio.com") ? "" : "/" + start.organization);
}

// `start` is a `setup` row, a saved connection (Replace token: its address and organization are fixed), or null.
function openConnect(start) {
  if (!connectForm.wired) {
    connectForm.wired = true;
    window.addEventListener("hashchange", closeConnect);
    window.addEventListener("pagehide", closeConnect);
  }
  leaveConnect();
  const replace = !!start && start.state === undefined;
  if (replace && isGitlab(start.kind)) start = gitlabReplace(start);
  const azureStart = !!start && (start.kind === "azure_devops" || (replace && typeof start.url === "string"));
  const project = start && typeof start.project === "string" && start.project ? start.project : null;  // Azure DevOps only
  const keychain = !!integrationsOf(userSettings.data) && integrationsOf(userSettings.data).keychain === true;
  const source = replace ? (gheEnvName(start.token) ? "env" : start.token) : "keychain";
  const state = { info: null, kind: null, busy: false, left: false, sign: replace ? "token" : "az_cli", gitKind: undefined };

  const url = connectInput("text", "Repository URL", "Paste a repository URL, HTTPS or SSH");
  const token = connectInput("password", "Token", "Paste the token");
  const envName = connectInput("text", "Variable name", "Variable name");
  const store = connectSelect("Keep the token in", CONNECT_STORES.filter(([v]) => v !== "keychain" || keychain),
    source === "keychain" && !keychain ? "file" : source);
  const git = connectSelect("Git signs in with", [], "");
  const read = el("div", { class: "help read" });
  const orgs = el("div", { class: "checks" });
  const sign = el("div");
  const out = el("div", { "aria-live": "polite" });
  const go = el("button", { type: "button", class: "primary", text: "Connect", onclick: () => submit() });
  let boxes = [];
  const cover = gitlabPicker(() => { out.replaceChildren(); drawKind(); });  // GitLab only: the path the token covers

  state.wipe = () => { state.left = true; token.value = ""; };

  const azure = () => state.kind === "azure_devops";
  const ready = () => !!state.info && (project ? azure() : azure() || state.kind === "github_enterprise" || isGitlab(state.kind));
  const signIn = () => (azure() && state.sign === "az_cli" ? "az_cli" : store.value === "env" ? "env" : "token");
  const press = () => {
    go.disabled = state.busy || !ready();
    go.textContent = state.info ? "Connect to " + state.info.hostname : "Connect";
  };

  // The sign-in parts are built once: redrawing them would shut an open Advanced under the person using it.
  const radios = CONNECT_SIGNS.map(([value, text]) => {
    const input = el("input", { type: "radio", name: "connect-sign", value: value, "aria-label": text });
    input.addEventListener("change", () => setSign(value));
    return { value: value, input: input, row: el("div", {}, el("label", {}, input, " " + text)) };
  });
  const choices = el("div", { role: "radiogroup", "aria-label": "Sign in" }, radios.map((r) => r.row));
  const cliNote = el("p", { class: "help", text: CONNECT_AZ_CLI });
  const scopes = el("div");
  const pageLink = el("div", { class: "opts" });
  const secret = el("div");  // the token, or the name of the variable that holds it
  const kept = el("p", { class: "help" });
  const tokenParts = el("div", {}, scopes, pageLink, secret, kept);
  const storeRow = el("div", {}, el("label", {}, "Keep the token in ", store));
  const heading = el("h4", { text: "Sign in" });
  const advanced = el("details", {}, el("summary", { text: "Advanced" }), storeRow, el("label", {}, "Git signs in with ", git));

  function drawStore() {
    secret.replaceChildren(store.value === "env" ? envName : token);
    kept.replaceChildren(CONNECT_KEPT[store.value]);
  }

  // Each kind has its own values; filled again only when the kind changes, so a choice stays.
  function drawGit() {
    if (state.gitKind === state.kind) return;
    state.gitKind = state.kind;
    const options = azure() ? AZURE_GIT : CONNECT_GIT;
    git.replaceChildren(...options.map(([v, text]) => el("option", { value: v, text: text })));
    git.value = (replace && start.git_auth) || options[0][0];
  }

  function drawSign() {
    press();
    if (!ready()) { sign.replaceChildren(); return; }
    drawGit();
    const cli = azure() && state.sign === "az_cli";
    for (const radio of radios) radio.input.checked = radio.value === state.sign;
    scopes.replaceChildren(...(azure() ? [AZURE_NEEDS, AZURE_ONE_TOKEN] : [isGitlab(state.kind) ? GITLAB_SCOPES : CONNECT_SCOPES]).map((t) => el("p", { class: "help", text: t })));
    pageLink.replaceChildren(...pageLinks());
    drawStore();
    storeRow.hidden = cli;
    sign.replaceChildren(heading, ...(azure() ? [choices] : []), cli ? cliNote : tokenParts, advanced);
  }

  // Another sign-in starts over: a pasted token never goes with it, and the ticks are its own.
  function setSign(value) {
    state.sign = value;
    token.value = "";
    drawSign();
    drawBoxes();
  }

  // The links to the pages that make a token, GitLab's personal page first.
  function pageLinks(organization) {
    if (isGitlab(state.kind)) return gitlabLinks(state.info.hostname, state.info.organization, state.found);
    const link = tokenPageLink(state.info.hostname, organization || state.info.organization);
    return link ? [link] : [];
  }

  // Why the button stays off for a host this form can't connect.
  const otherHost = () => (state.kind === "github"
    ? [el("p", { class: "muted", text: "github.com needs no connection: it uses the GitHub CLI." })] : []);

  // The other organizations one request can connect too. A token starts with none: most new Azure DevOps tokens cover one.
  function drawBoxes() {
    const info = state.info;
    boxes = [];
    if (ready() && !replace && !project && !info.hostname.endsWith(".visualstudio.com")) {
      const gitlab = isGitlab(state.kind);  // a GitLab token mostly covers one group, so its boxes start unticked
      const ticked = !gitlab && (!azure() || state.sign === "az_cli");
      const others = gitlab ? gitlabOtherPaths(userSettings.data, state.kind, info.hostname, info.organization)
        : otherOrganizations(userSettings.data, info.hostname, info.organization, state.kind);
      boxes = others.map((other, i) => {
        const box = el("input", { type: "checkbox" });
        box.checked = ticked && i < CONNECT_MAX - 1;
        return { box: box, organization: other.organization,
          label: el("label", {}, box, " Also connect " + other.organization + " (" + other.count + ")") };
      });
    }
    orgs.replaceChildren(...(ready() ? boxes.map((b) => b.label) : otherHost()));
  }

  // GitLab reads the address, or the row that filled it, by its own rule: the chosen path is the organization.
  function readPath() {
    const gitlab = !replace && isGitlab(state.kind);
    const row = !!start && url.value === connectAddress(start);
    state.found = gitlab && state.read ? gitlabPaths(row ? start : url.value) : null;
    cover.offer(state.found);
    state.info = !gitlab ? state.read : state.found && { ...state.read, organization: cover.path() };
  }

  function drawKind() {
    readPath();
    drawSign();
    drawBoxes();
  }

  // Untick `name`. For the form's own organization a ticked one takes its place; false when none is ticked.
  function leaveOut(name) {
    const lower = name.toLowerCase();
    const named = (b) => b.organization.toLowerCase() === lower;
    if (state.info.organization.toLowerCase() !== lower) {
      boxes.filter(named).forEach((b) => { b.box.checked = false; });
      return true;
    }
    const ticked = boxes.filter((b) => b.box.checked).map((b) => b.organization.toLowerCase());
    if (!ticked.length) return false;
    url.value = CONNECT_SCHEME + state.info.hostname + "/" + ticked[0];
    readAddress();
    boxes.forEach((b) => { b.box.checked = ticked.includes(b.organization.toLowerCase()); });
    return true;
  }

  function drawRead(info, known) {
    if (!info) {
      read.replaceChildren(url.value ? "That doesn't look like a repository URL." : "agentflow reads the host and organization from it.");
      return;
    }
    const names = "host " + info.hostname + (isGitlab(state.kind) ? "" : " · organization " + info.organization);
    if (known) {
      read.replaceChildren(el("span", { class: "st-ok", text: "✓ " }), (SETUP_LABELS[known] ? SETUP_LABELS[known] + " · " : "") + names);
      return;
    }
    const pick = connectSelect("Kind of host", CONNECT_KINDS, state.kind || "");
    pick.addEventListener("change", () => { state.kind = pick.value || null; out.replaceChildren(); drawKind(); });
    read.replaceChildren(el("span", { class: "st-ok", text: "✓ " }), names + ". It is ", pick);
  }

  function readAddress() {
    state.read = replace ? { hostname: start.hostname, organization: start.organization } : readRepoUrl(url.value);
    const info = state.read;
    const builtIn = info && ["github", "gitlab", "azure_devops"].includes(info.kind) ? info.kind : null;
    const known = !info ? null : replace ? (azureStart ? "azure_devops" : isGitlab(start.kind) ? start.kind : "github_enterprise")
      : builtIn || knownKind(userSettings.data, info.hostname);
    state.kind = known || (info ? info.kind : null);
    drawKind();
    drawRead(known ? state.info : info, known);  // a known kind that reads nothing in the address says so
  }

  function request() {
    const body = { base_sha256: userSettings.data && userSettings.data.sha256, kind: state.kind, hostname: state.info.hostname,
      organizations: [state.info.organization, ...boxes.filter((b) => b.box.checked).map((b) => b.organization)].slice(0, CONNECT_MAX),
      sign_in: signIn() };
    if (project) body.project = project;
    if (state.found && state.found.project) body.check_project = state.found.project;
    if (body.sign_in === "env") body.env_name = String(envName.value || "").trim();
    else if (body.sign_in === "token") Object.assign(body, { token: String(token.value || "").trim(), store: store.value });
    body.git_auth = git.value;
    return body;
  }

  // The button of a failed check: it changes the form and leaves pressing Connect to the developer.
  function actionNode(action, organization) {
    if (action === "open_token_page") return pageLinks(organization)[0] || null;
    if (action === "use_file") {
      return el("button", { type: "button", text: "Keep the token in an owner-only file",
        onclick: () => { store.value = "file"; drawStore(); } });
    }
    if (!azure()) return null;
    if (action === "use_az_cli") {
      return el("button", { type: "button", text: "Use the Azure CLI sign-in", onclick: () => setSign("az_cli") });
    }
    if (action !== "drop_organization" || !organization) return null;
    const note = el("div", { class: "help" });
    const button = el("button", { type: "button", text: "Leave out " + organization, onclick: () => {
      const left = leaveOut(organization);
      button.disabled = left;
      note.replaceChildren(...(left ? [] : ["Tick another organization first."]));
    } });
    return el("div", {}, button, note);
  }

  function checkRow(check) {
    const mark = Object.prototype.hasOwnProperty.call(CONNECT_MARKS, check.status) ? CONNECT_MARKS[check.status] : CONNECT_MARKS.warn;
    const org = check.organization ? String(check.organization) + " · " : "";
    const action = actionNode(check.action, check.organization ? String(check.organization) : "");
    return el("li", { class: mark[1] }, el("span", { text: mark[0] + " " + org + String(check.name) + ": " + String(check.detail) }),
      check.status !== "ok" && check.fix ? el("div", { class: "help", text: String(check.fix) }) : null,
      action ? el("div", { class: "opts" }, action) : null);
  }

  const checkList = (checks) => (Array.isArray(checks) ? checks : []).filter((c) => c && typeof c === "object");

  // A token left in its place was saved, so then only the connection was not.
  const notSaved = (left) => el("p", { class: "muted", text: left ? "The connection was not saved." : "Nothing was saved." });

  // `error` beside the checks: a stored token that could not be taken back.
  function drawFailed(checks, error) {
    out.replaceChildren(el("ul", { class: "conchecks" }, checkList(checks).map(checkRow)),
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
    const notes = checkList(answer.notes);  // the warnings of a GitLab connect
    const done = el("button", { type: "button", class: "primary", text: "Done", onclick: closeConnect });
    const parts = [
      el("p", { class: "st-ok", role: "status", text: "✓ Connected " + made.join(" and ") + "." }),
      names.length ? el("p", { text: "Ready to run: " + names.join(", ") + "." }) : null,
      notes.length ? el("ul", { class: "conchecks" }, notes.map(checkRow)) : null,
      dropped ? el("p", { class: "muted", text: connectDropped(state.kind) }) : null,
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
    if (body.sign_in !== "az_cli" && !(env ? body.env_name : body.token)) {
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
      const dropped = connectKeys(body.kind).some((key) => userSettings.edits.has(key));
      if (isGitlab(body.kind)) keepGitlabNotes(answer.connected, answer.notes);  // the connection's line shows them
      if (!state.left) drawDone(answer, dropped);
      await refreshAfterConnect(body.kind);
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
    url.value = connectAddress(start);
    url.disabled = replace;
  }
  if (replace) envName.value = gheEnvName(start.token);

  const dialogBox = $("connect");
  dialogBox.oncancel = () => state.wipe();
  dialogBox.onclose = () => { if (!dialogBox.open) state.wipe(); };  // a late close event must not give up the next form
  connectForm.current = state;
  $("connect-title").textContent = replace ? "Replace the token" : "Connect a host";
  const about = !project ? [] : [el("p", { text: "Azure Boards project " + project }),
    ...(replace ? [] : [el("p", { class: "help", text: AZURE_ADDRESS })])];
  $("connect-body").replaceChildren(el("h4", { text: "Repository" }), ...about, url, read, cover.node, orgs, sign, out,
    el("div", { class: "opts" }, go, el("button", { type: "button", text: "Cancel", onclick: closeConnect })));
  readAddress();
  dialogBox.showModal();
  if (start && ready()) (signIn() === "az_cli" ? go : token).focus();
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
  const row = rows.find((r) => r.state !== "unknown_host") || rows[0];  // the host it is parked on first
  if (row) openConnect(row);
  else location.hash = settingsLink("you", "integrations", { q: null, show: null });
}
