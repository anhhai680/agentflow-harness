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
