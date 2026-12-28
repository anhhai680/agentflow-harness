"use strict";

// ------------------------------------------------------------------ Integrations: what only GitLab has

// connect_form.js calls these for the two GitLab kinds (issue-284, section 1). A GitLab connection is a host and the path
// of a group, subgroup or project, so the form offers the paths of an address in one select. The helpers up to the picker
// are pure and touch no DOM. The lines of the saved connections come last (section 5); they use connect.js.

const GITLAB_COM = "gitlab.com";
const GITLAB_SCOPES = "The token needs the api scope and the Developer role. A token made for the group or project "
  + "reaches less than your personal one, so prefer it where your plan offers it.";

const isGitlab = (kind) => kind === "gitlab" || kind === "gitlab_enterprise";

// gitlab.com itself or a plain DNS name outside it: another name under it serves no API.
const gitlabHost = (name) => plainHost(name) && !name.toLowerCase().endsWith("." + GITLAB_COM);

// The names of a group, subgroup or project path by the connection parser's rule, or null.
function gitlabNames(path) {
  const names = typeof path === "string" && path.length <= 512 ? path.split("/") : [];
  const fits = (n) => /^[A-Za-z0-9_.-]+$/.test(n) && n !== "." && n !== ".." && !n.startsWith("-") && !/\.(git|atom)$/i.test(n);
  return names.length && names.length <= 20 && names.every(fits) ? names : null;
}

// The path and every group above it, the longest first.
const gitlabUpward = (names) => names.map((_, i) => names.slice(0, names.length - i).join("/"));

// `{hostname, paths, chosen, project}` of an address or a setup row, or null. `paths` runs from the longest to the
// shortest, `chosen` is the group the form starts with, and `project` is the full path an address named when that may be
// one project.
function gitlabPaths(source) {
  if (typeof source !== "string") {
    const group = gitlabNames(source.organization);
    if (!group || !gitlabHost(source.hostname)) return null;
    const projects = (Array.isArray(source.projects) ? source.projects : []).filter(gitlabNames);
    return { hostname: source.hostname.toLowerCase(), paths: [...projects, ...gitlabUpward(group)],
      chosen: source.organization, project: null };
  }
  const info = readRepoUrl(source);
  const value = source.trim();
  const authority = /^[a-z]+:\/\/([^/?#]*)/i.exec(value);
  if (!info || !gitlabHost(info.hostname) || (authority && authority[1].split("@").length > 2)) return null;
  const rest = value.replace(authority ? authority[0] : /^[^:]*:/, "");
  let names = rest.split(/[?#]/)[0].split("/").filter(Boolean);
  const page = names.indexOf("-");  // GitLab's own pages follow "/-/"
  if (page >= 0) names = names.slice(0, page);
  const group = page >= 0 && names[0] === "groups";
  if (group) names = names.slice(1);
  if (names.length) names[names.length - 1] = names[names.length - 1].replace(/\.git$/i, "");
  names = gitlabNames(names.join("/"));
  if (!names) return null;
  const paths = gitlabUpward(names);
  const whole = group || names.length === 1;
  return { hostname: info.hostname, paths: paths, chosen: paths[whole ? 0 : 1], project: whole ? null : paths[0] };
}

// Whether `path` is offered as itself only: it is neither the group the form starts with nor one above it.
const gitlabOnly = (found, path) => !!found && !(found.chosen + "/").startsWith(path + "/");

// The two pages that make a token, or `[]` for a name a URL can't safely hold. `project` is the chosen path when it may
// be one project; any other path gets the group's page.
function gitlabTokenPages(hostname, path, project) {
  const names = gitlabNames(path);
  if (!names || !gitlabHost(hostname)) return [];
  const base = CONNECT_SCHEME + hostname;
  const own = project === path && names.length > 1 ? "/" : "/groups/";
  return [
    { text: "Create a personal token on " + hostname + " ↗",
      href: base + "/-/user_settings/personal_access_tokens?name=agentflow&scopes=api" },
    { text: "Create a token for " + path + " only ↗", href: base + own + path + "/-/settings/access_tokens" },
  ];
}

// The other paths of `hostname` that a repository needs and `path` doesn't cover, `[{organization, count}]`.
function gitlabOtherPaths(data, kind, hostname, path) {
  const found = new Map();
  for (const row of setupRows(data)) {
    const name = row.organization.toLowerCase();
    if ((row.kind !== kind && row.state !== "unknown_host") || !sameHost(row.hostname, hostname)
      || !gitlabNames(row.organization) || (name + "/").startsWith(path.toLowerCase() + "/")) continue;
    const entry = found.get(name) || { organization: row.organization, repos: new Set() };
    row.repos.forEach((repo) => entry.repos.add(repo));
    found.set(name, entry);
  }
  return [...found.values()].map((e) => ({ organization: e.organization, count: e.repos.size }));
}

// ------------------------------------------------------------------ the parts of the dialog

// The select "This token covers". `offer(found)` lists what `gitlabPaths` read, or nothing for null, and keeps the choice
// while that stays the same; `path()` is the chosen one, or null.
function gitlabPicker(onchange) {
  const node = el("div");
  let select = null;
  let shown = "";
  return {
    node: node,
    offer(found) {
      const key = found ? [found.hostname, found.chosen, ...found.paths].join(" ") : "";
      if (key === shown) return;
      shown = key;
      const text = (p) => (gitlabOnly(found, p) ? "Only " + p : p + " and everything under it");
      select = found ? connectSelect("This token covers", found.paths.map((p) => [p, text(p)]), found.chosen) : null;
      if (select) select.addEventListener("change", onchange);
      node.replaceChildren(...(select ? [el("label", {}, "This token covers ", select)] : []));
    },
    path: () => (select ? select.value : null),
  };
}

// The two token pages of the chosen path, as links.
const gitlabLinks = (hostname, path, found) => gitlabTokenPages(hostname, path, gitlabOnly(found, path) ? path : null)
  .map((page) => el("a", { href: page.href, target: "_blank", rel: "noopener noreferrer", text: page.text }));

// Replace token: a saved connection names a `path` where the form reads an `organization`.
const gitlabReplace = (conn) => ({ ...conn, organization: conn.path });

// ------------------------------------------------------------------ the saved connections: one line each

// `gitlab.connections` and `gitlab_enterprise.connections`, drawn as the other hosts' lines are (connect.js).
// `GET /api/user-config` lists each entry agentflow accepts, with the switch on or off. Every value is set as text.

const GITLAB_PATH = "/api/user-config/gitlab/";
const gitlabNotes = new Map();  // "hostname/path" -> the warnings of its connect, until the page is reloaded

const gitlabKey = (hostname, path) => (String(hostname) + "/" + String(path)).toLowerCase();

const gitlabStateOf = (data, kind) => {
  const on = integrationsOf(data);
  return on && on[kind] && typeof on[kind] === "object" ? on[kind] : null;
};

// The status of the connection a line shows: the listed one at this position with this host and path, else null.
function gitlabStatusFor(data, kind, index, rec) {
  const state = gitlabStateOf(data, kind);
  if (!state || !Array.isArray(state.connections) || !rec || typeof rec.path !== "string") return null;
  const written = gitlabKey(kind === "gitlab" ? GITLAB_COM : rec.hostname, rec.path);
  return state.connections.find((c) => c.index === index && gitlabKey(c.hostname, c.path) === written) || null;
}

// What is stored for a connection: "a token is stored in the keychain, last checked 2026-12-09, api scope OK".
function gitlabLine(c) {
  const env = gheEnvName(c.token);
  if (!env && c.stored !== true) return "no token stored";
  const parts = [env ? "the token is read from the environment variable " + env : "a token is stored " + GHE_KEPT[c.token]];
  if (typeof c.checked_at === "string") parts.push("last checked " + c.checked_at.slice(0, 10));
  if (Array.isArray(c.scopes)) parts.push(c.scopes.includes("api") ? "api scope OK" : "missing the api scope");
  return parts.join(", ");
}

// The warnings of a connect (`notes`), for each connection of `connected` ("hostname/path"): the rows about its path and
// about the host itself (no `organization`). A later connect of the same connection replaces them.
function keepGitlabNotes(connected, notes) {
  const rows = (Array.isArray(notes) ? notes : []).filter((n) => n && typeof n === "object");
  for (const name of Array.isArray(connected) ? connected : []) {
    const key = String(name).toLowerCase();
    const path = key.slice(key.indexOf("/") + 1);
    const own = rows.filter((n) => !n.organization || String(n.organization).toLowerCase() === path);
    if (own.length) gitlabNotes.set(key, own);
    else gitlabNotes.delete(key);
  }
}

const gitlabNoteNodes = (key) => (gitlabNotes.get(key) || []).flatMap((n) => [
  el("div", { class: "st-warn", text: String(n.name) + ": " + String(n.detail) }),
  n.fix ? el("div", { class: "muted", text: "Fix: " + String(n.fix) }) : null,
]);

// One connection of the file. `status` is what the server lists for it; a `broken` entry has no action.
function gitlabRow(rec, index, status, broken, readonly, kind) {
  const written = rec && typeof rec.path === "string" && rec.path
    ? [kind === "gitlab" ? GITLAB_COM : rec.hostname, rec.path] : [];
  const named = status ? [status.hostname, status.path] : written;
  const name = named.filter((v) => typeof v === "string" && v).join(" / ") || "Entry " + (index + 1);
  const title = el("b", { text: name });
  if (broken) return el("div", { class: "conn-row" }, title, el("div", { class: "st-warn", text: CONN_BROKEN }));
  const key = gitlabKey(status.hostname, status.path);
  const which = { kind: kind, hostname: status.hostname, path: status.path };
  const repos = Array.isArray(status.repos) ? status.repos : [];
  const state = gitlabStateOf(userSettings.data, kind);
  const out = el("div", { class: "conn-out", "aria-live": "polite" }, lineNodes(userSettings.gitlabShown.get(key) || []));
  const action = connectionButton(name);
  const forget = () => { userSettings.gitlabShown.delete(key); gitlabNotes.delete(key); };
  return el("div", { class: "conn-row" }, title,
    repos.length ? el("div", { class: "help", text: "Serves " + repos.join(", ") }) : null,
    el("div", { class: "help", text: gitlabLine(status) }),
    status.token === "keychain" && !hasKeychain(userSettings.data) ? el("div", { class: "st-warn", text: CONN_NO_KEYCHAIN }) : null,
    gitlabNoteNodes(key),
    el("div", { class: "opts" },
      state && state.enabled === true  // a check reads the stored token: only while on
        ? action("Check again", { onclick: () => checkAgain(userSettings.gitlabShown, key, out, GITLAB_PATH + "test", which) }) : null,
      gheEnvName(status.token) ? null : action("Replace token", { disabled: readonly,
        onclick: () => { userSettings.gitlabShown.delete(key); openConnect(status); } }),
      action("Remove", { class: "danger", disabled: readonly,
        onclick: () => confirmRemove(name, GITLAB_PATH + "remove", which, forget) })),
    out);
}

// The `gitlab.connections` and `gitlab_enterprise.connections` fields.
function gitlabLinesInput(field, id) {
  const kind = field.key[0];
  const value = valueOf(field, userSettings);
  const rows = (Array.isArray(value) ? value : []).map((rec, index) => {
    const status = gitlabStatusFor(userSettings.data, kind, index, rec);
    return gitlabRow(rec, index, status, !status, !!field.readonly, kind);
  });
  return connectionLines(field, id, value, rows);
}
