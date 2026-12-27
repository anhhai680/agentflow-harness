"use strict";

// ------------------------------------------------------------------ Integrations: what only GitLab has in the Connect form

// connect_form.js calls these for the two GitLab kinds (issue-284, section 1). A GitLab connection is a host and the path
// of a group, subgroup or project, so the form offers the paths of an address in one select. The helpers up to the picker
// are pure and touch no DOM.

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
