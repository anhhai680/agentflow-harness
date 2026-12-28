"use strict";

// ------------------------------------------------------------------ the workspace: which repository the page shows

// `/api/repos` lists every repository the server holds. On a page of several, the header draws a dropdown of every
// repository (with a filter, and a star that saves one as the workspace's default) and the page shows one of them (`ui.repo`): its id prefixes every per-repository request (`repoPath`) and
// every route (`#/repo/<id>/…`). On a page of one, `ui.repo` stays null and the page works as it always has. The page
// only ever selects an id `/api/repos` lists as live; any other id (a stale bookmark, a typed one) is never sent.
// The pure helpers come first and touch no DOM, so a node test loads this file alone.

const NO_REPO_TEXT = "No repository to show yet: add a folder under Settings → Your settings → Workspace, or start agentflow dashboard inside a repository.";
const REPO_KEY = "agentflow-repo";  // the tab's selection, in sessionStorage: a reload keeps it, another tab has its own
const REPO_NOTE = { not_set_up: "not set up: run agentflow init in it", missing: "missing: no longer in the workspace, its runs still show" };

// What `ui.multi` is set from: the server holds more than one repository, whatever their states.
const isMulti = (view) => !!view && Array.isArray(view.repos) && view.repos.length > 1;
const selectable = (row) => !!row && row.state === "live";
const repoRow = (view, id) => (view && Array.isArray(view.repos) && typeof id === "string" ? view.repos.find((r) => r.id === id) || null : null);

// The repository to show: the first live one of the hash's, the stored one, the user's saved default (`preferred`), the
// server's default, then the first live row.
function pickRepo(view, hashRepo, stored) {
  for (const id of [hashRepo, stored, view && view.preferred, view && view.default]) if (selectable(repoRow(view, id))) return id;
  const live = ((view && view.repos) || []).find(selectable);
  return live ? live.id : null;
}

// The repository a route lands in: the hash's when it is live; else the selection, which never moves by itself (a
// selected repository whose pack broke stays selected, and says so); with none, `pickRepo` from the stored one.
function routeRepo(view, hashRepo, current, stored) {
  if (selectable(repoRow(view, hashRepo))) return hashRepo;
  if (current !== null && current !== undefined) return current;
  return pickRepo(view, null, stored);
}

// The hosts the user file switches on, as `/api/info` last said (`integrations`). Until it answers both are on, so a page
// that cannot read it hides nothing. A host that is off hides its parts: a GitHub link becomes text, and so on.
const hostSwitches = { github: true, azure_devops: true, github_enterprise: true, gitlab: true, gitlab_enterprise: true };

function setHostSwitches(info) {
  const on = info && info.integrations;
  if (!on || typeof on !== "object") return;
  for (const name of Object.keys(hostSwitches)) if (typeof on[name] === "boolean") hostSwitches[name] = on[name];
}

// The badge a parked repository wears, from the one fixed line the server gives (`parked`), or null when it is usable.
// The line is only matched here, never shown as markup; an unknown line still marks the row.
function parkedBadge(line) {
  if (typeof line !== "string" || !line) return null;
  if (line.includes("Azure DevOps (off)")) return "needs Azure DevOps (off)";
  if (line.includes("GitHub Enterprise (off)")) return "needs GitHub Enterprise (off)";
  if (line.startsWith("GitHub Enterprise is on")) return "needs a GitHub Enterprise connection";
  if (line.includes("GitHub (off)")) return "needs GitHub (off)";
  if (line.startsWith("Azure DevOps is on")) return "needs an Azure DevOps connection";
  if (line.includes("GitLab (off)")) return "needs GitLab (off)";
  if (line.includes("GitLab Enterprise (off)")) return "needs GitLab Enterprise (off)";
  if (line.startsWith("GitLab is on")) return "needs a GitLab connection";
  if (line.startsWith("GitLab Enterprise is on")) return "needs a GitLab Enterprise connection";
  return "parked";
}

// The GitHub Enterprise, Azure DevOps or GitLab repository a parked line is about is connected with the form
// (connect_form.js).
const connectsByForm = (line) => typeof connectRepo === "function" && typeof line === "string"
  && ["GitHub Enterprise", "Azure DevOps", "GitLab", "GitLab Enterprise"].some((host) => line.includes(host + " (off)") || line.startsWith(host + " is on"));

// Where a parked line that names Your settings → Integrations is fixed: that page, with no search or filter carried
// over. null for any other line, and in a node test that loads no Settings page.
function integrationsHref(line) {
  if (typeof line !== "string" || !line.includes("Your settings → Integrations") || typeof settingsLink !== "function") return null;
  return settingsLink("you", "integrations", { q: null, show: null });
}

// The names the badges show for the hosts a repository uses (`{forge, tracker}`, as `/api/repos` rows and `/api/info`
// give them). It equals `repo_context.HOST_LABELS`; a host with no label here draws no badge.
const HOST_LABELS = { github: "GitHub", github_enterprise: "GitHub Enterprise", azure_repos: "Azure Repos", azure_boards: "Azure Boards", gitlab: "GitLab", gitlab_enterprise: "GitLab Enterprise" };

// The badge texts of one repository's hosts: its forge, then its tracker when that is another host. `[]` for anything
// that is not an object with a known host, so a page that cannot read the hosts draws nothing. While GitHub Enterprise
// is switched off its label is left out.
function hostBadges(hosts) {
  if (!hosts || typeof hosts !== "object" || Array.isArray(hosts)) return [];
  const forge = Object.prototype.hasOwnProperty.call(HOST_LABELS, hosts.forge) ? HOST_LABELS[hosts.forge] : null;
  const tracker = Object.prototype.hasOwnProperty.call(HOST_LABELS, hosts.tracker) ? HOST_LABELS[hosts.tracker] : null;
  return [forge, tracker && tracker !== forge ? tracker : null]
    .filter((text) => text && !(text === HOST_LABELS.github_enterprise && hostSwitches.github_enterprise === false));
}

const hostBadgeNodes = (hosts) => hostBadges(hosts).map((text) => el("span", { class: "badge host", text }));

// The words for a repository's forge: both GitLab kinds call a pull request a merge request.
const prWords = (forge) => (forge === "gitlab" || forge === "gitlab_enterprise"
  ? { short: "MR", long: "merge request" } : { short: "PR", long: "pull request" });

// Those of the repository the page shows, from the hosts `/api/info` last gave (`ui.hosts`).
const pageWords = () => prWords(typeof ui !== "undefined" && ui && ui.hosts ? ui.hosts.forge : null);

// What Mark done calls the draft it opens: "PR", or "merge request" written out.
const draftWord = () => { const words = pageWords(); return words.short === "MR" ? words.long : words.short; };

// The dropdown's rows, as data: the live, broken and missing repositories in the server's order, then the ones not set
// up. `preferred` marks the user's saved default; `parked` is the badge text of a repository that needs a host that is off;
// `hosts` are its host badge texts.
function chipModel(view, selected) {
  const rows = (view && Array.isArray(view.repos)) ? view.repos : [];
  const ordered = [...rows.filter((r) => r.state !== "not_set_up"), ...rows.filter((r) => r.state === "not_set_up")];
  return ordered.map((r) => ({ id: r.id, name: r.name || r.id, waiting: typeof r.waiting === "number" ? r.waiting : 0, state: r.state,
    selected: r.id === selected, disabled: !selectable(r), note: r.error || null, preferred: !!view.preferred && r.id === view.preferred,
    hosts: hostBadges(r.hosts), parked: parkedBadge(r.parked), parked_line: typeof r.parked === "string" ? r.parked : null }));
}

// The rows whose name holds every word of `query`, in any case and any order ("pgb client" finds "Tiva.PGB.Client").
function filterRepos(rows, query) {
  const words = String(query || "").toLowerCase().split(/\s+/).filter(Boolean);
  return (rows || []).filter((r) => words.every((w) => String(r.name).toLowerCase().includes(w)));
}

// The row an arrow key moves to from `active` (`step` 1 or -1), skipping the ones that can't be selected and wrapping
// around; with no `active` in `rows`, the first (or, going up, the last) that can. Null when none can.
function moveActive(rows, active, step) {
  const open = (rows || []).filter((r) => !r.disabled);
  if (!open.length) return null;
  const at = open.findIndex((r) => r.id === active);
  if (at === -1) return (step < 0 ? open[open.length - 1] : open[0]).id;
  return open[(at + step + open.length) % open.length].id;
}

// The row Enter picks: the active one when it is shown and can be selected, else the only one that can.
function enterPick(rows, active) {
  const open = (rows || []).filter((r) => !r.disabled);
  if (open.some((r) => r.id === active)) return active;
  return open.length === 1 ? open[0].id : null;
}

function tabTitle(view) {
  const rows = (view && Array.isArray(view.repos)) ? view.repos : [];
  if (rows.length === 1) return "agentflow · " + (rows[0].name || rows[0].id);
  return rows.length ? "agentflow · " + rows.length + " repositories" : "agentflow";
}

const waitingTotal = (view) => ((view && view.repos) || []).reduce((sum, r) => sum + (typeof r.waiting === "number" ? r.waiting : 0), 0);

// A stream message is the page's own when the page shows one repository, or when it is the selected repository's.
const streamOwn = (msg, multi, repo) => !multi || (!!msg && msg.repo === repo);

// Nothing to fetch: a page of several with no repository selected, or a page with no repository at all. A page of one
// whose repository is not live still asks the legacy routes, so it shows their reason, as it always has; so does a
// page of several whose selected repository stopped being live.
const nothingToShow = (view, multi, repo) => !!view && (multi ? repo === null : !(Array.isArray(view.repos) && view.repos.length));

const repoName = (id) => { const row = repoRow(ui.repos, id); return row && row.name ? row.name : String(id === null || id === undefined ? "" : id); };

// A merged view's `errors` (`[{repo, error}]`: a repository whose read failed) as lines of text, `<repo name>: <error>`.
const viewErrorLines = (errors) => (Array.isArray(errors) ? errors : []).map((e) => repoName(e && e.repo) + ": " + String((e && e.error) || ""));

// Which repository the Inbox and Agents ask for: on a page of several with the All chip on, every one (a workspace
// route, null); otherwise the selected one (undefined), which is tagged when the server holds several.
const viewRepo = () => (ui.multi && ui.allRepos ? null : undefined);

// ---- one refresh round: each fetch settles on its own

// `jobs` is `{board, agents, workflow, inbox}`, each a promise or null (not asked). Every asked one is awaited on its own, so
// one that fails (a broken selected repository's Board) never hides what the others brought: `{name: {v} | {e}}`.
async function settleRound(jobs) {
  const got = {};
  await Promise.all(Object.keys(jobs).map(async (name) => {
    if (!jobs[name]) return;
    try { got[name] = { v: await jobs[name] }; } catch (err) { got[name] = { e: err }; }
  }));
  return got;
}

// Draw what a round brought. `draw` has one function per part (`board`, `agents`, `workflow`, `inbox`) and `fail(name, err)`.
// With `partial` (a page of several, whose Inbox and Agents are other repositories' views) each part that succeeded is
// drawn and only the ones that failed are marked dirty again. Without it (a page of one) a failure is the whole round's,
// as it always was: nothing is drawn, everything that was asked is marked dirty and the Board's error is the one shown.
// The Workflow is fetched again by its own absence, so it is never marked dirty.
function drawRound(got, dirty, draw, partial) {
  const names = ["board", "agents", "workflow", "inbox"].filter((n) => got[n]);
  const bad = names.filter((n) => got[n].e !== undefined);
  if (!partial && bad.length) {
    for (const n of names) if (n !== "workflow") dirty[n] = true;
    draw.fail("board", got[bad[0]].e);
    return;
  }
  for (const n of names) {
    try {
      if (got[n].e !== undefined) throw got[n].e;
      draw[n](got[n].v);
    } catch (err) {
      if (n !== "workflow") dirty[n] = true;
      draw.fail(n, err);
    }
  }
}

// ---- the selection, kept for the tab

function storedRepo() {
  try { return sessionStorage.getItem(REPO_KEY); } catch (err) { return null; }
}

function storeRepo(id) {
  try { if (typeof id === "string") sessionStorage.setItem(REPO_KEY, id); } catch (err) { console.warn("agentflow: session storage unavailable", err); }
}

// ---- the page: the list, the dropdown and a switch

let reposTried = false;  // the first /api/repos answer (or failure) came: until then route() waits

// Fetch `/api/repos` (a workspace route), then settle the selection, the tab title, the dropdown and, on a page of several,
// the header's Inbox count. When the set changes under an open page the view stays: a second repository appearing
// selects the default (the one the page already showed), and a selected repository that stops being live stays selected.
async function loadRepos() {
  let view = null;
  try { view = await api("/api/repos", undefined, null); } catch (err) { console.warn("agentflow: repositories unavailable", err); }
  const first = !reposTried;
  reposTried = true;
  if (!view || !Array.isArray(view.repos)) return;
  const before = ui.repo;
  const wasMulti = ui.multi;
  ui.repos = view;
  ui.multi = isMulti(view);
  let reset = false;
  if (!ui.multi) {
    if (ui.repo !== null) {  // down to one repository: the legacy routes serve it
      if (view.repos.length === 1 && view.repos[0].id === ui.repo) ui.repo = null;
      else { applyRepo(null); reset = true; }
    }
  } else if (ui.repo === null) {
    // a page that just became one of several takes the default, which is what the legacy routes were showing
    const pick = pickRepo(view, parseRoute(location.hash).repo, first || wasMulti ? storedRepo() : null);
    if (pick !== null && (first || (!wasMulti && pick === view.default))) {
      ui.repo = pick;  // what is shown already is its
      storeRepo(pick);
      if (!first) { dirty.inbox = true; dirty.agents = true; boardRefresh(); }  // the Inbox and Agents drawn untagged are fetched again, tagged
    }
    else if (pick !== null) { applyRepo(pick); reset = true; }
  }
  document.title = tabTitle(view);
  if (ui.multi) setInboxBadge(waitingTotal(view));
  renderRepos();
  renderAllChips();
  if (first || ui.repo === before) return;
  if (reset) route();
  else history.replaceState(null, "", routeHash(Object.assign(parseRoute(location.hash), { repo: ui.repo })));  // the prefix alone
}

// The "All repositories" chips of the Inbox and Agents: shown on a page of several, one choice for both.
function renderAllChips() {
  for (const id of ["inbox-all", "agents-all"]) {
    const chip = $(id);
    if (!chip) continue;
    chip.hidden = !ui.multi;
    chip.setAttribute("aria-pressed", String(ui.allRepos));
  }
}

// A click on either chip: the other views of the same rows change with it, so what was drawn from the old choice is
// dropped (an item missing from the new view is not "decided elsewhere") and the next round fetches the new one.
function setAllRepos(on) {
  if (!!on === ui.allRepos) return;
  ui.allRepos = !!on;
  disarmInbox();
  ui.inbox.view = null;
  ui.inbox.failed = "";
  ui.inbox.gone.clear();
  ui.inbox.sent.clear();
  ui.agents = null;
  dirty.inbox = true;
  dirty.agents = true;
  renderAllChips();
  boardRefresh();
}

// ---- the dropdown

const picker = { open: false, active: null, wired: false };

const rowTitle = (row) => (row.disabled ? row.note || REPO_NOTE[row.state] || row.state
  : row.parked_line || (row.waiting ? row.waiting + " waiting on you" : null));

function repoOptionNode(row) {
  return el("li", { role: "option", id: "repo-opt-" + row.id.replace(/[^A-Za-z0-9_-]/g, "_"), class: "repo-opt" + (row.state === "not_set_up" ? " greyed" : ""),
    "aria-selected": String(row.selected), "aria-disabled": row.disabled ? "true" : null, "data-state": row.state,
    "data-active": String(row.id === picker.active), "data-id": row.id, title: rowTitle(row),
    onclick: () => { if (!row.disabled) pickFromList(row.id); } },
  el("span", { class: "repo-name", text: row.name }),
  row.hosts.map((text) => el("span", { class: "badge host", text })),
  row.preferred ? el("span", { class: "repo-tag", text: "default" }) : null,
  row.disabled ? el("span", { class: "repo-note", text: row.state === "not_set_up" ? "not set up" : row.state }) : null,
  !row.disabled && row.parked ? parkedTextNode(row) : null,
  row.waiting > 0 ? el("span", { class: "repo-badge", text: String(row.waiting) }) : null);
}

// The picker's "needs …" text. When the line names Integrations, a click on it opens that page (for GitHub Enterprise,
// the form that connects the repository) and does not pick the repository. It is a mouse shortcut: the keyboard's link is
// in the Board's banner.
function parkedTextNode(row) {
  const href = integrationsHref(row.parked_line);
  const open = () => { if (connectsByForm(row.parked_line)) connectRepo(row.name); else location.hash = href; };
  return el("span", { class: "repo-note", text: row.parked, "data-link": href ? "integrations" : null,
    onclick: href ? (ev) => { ev.stopPropagation(); closePicker(true); open(); } : null });
}

// The list as the filter shows it, with the active row kept in view and named to assistive technology.
function renderRepoList() {
  const list = $("repo-list");
  if (!list) return;
  const shown = filterRepos(chipModel(ui.repos, ui.repo), $("repo-filter").value);
  if (!shown.some((r) => r.id === picker.active && !r.disabled)) picker.active = enterPick(shown, ui.repo) || moveActive(shown, null, 1);
  list.replaceChildren(...shown.map(repoOptionNode));
  $("repo-none").hidden = shown.length > 0;
  const active = list.querySelector('[data-active="true"]');
  if (active) { $("repo-filter").setAttribute("aria-activedescendant", active.id); active.scrollIntoView({ block: "nearest" }); }
  else $("repo-filter").removeAttribute("aria-activedescendant");
}

function openPicker() {
  if (picker.open) return;
  picker.open = true;
  picker.active = ui.repo;
  $("repo-filter").value = "";
  $("repo-pop").hidden = false;
  $("repo-button").setAttribute("aria-expanded", "true");
  renderRepoList();
  $("repo-filter").focus();
}

function closePicker(refocus) {
  if (!picker.open) return;
  picker.open = false;
  $("repo-pop").hidden = true;
  $("repo-button").setAttribute("aria-expanded", "false");
  if (refocus) $("repo-button").focus();
}

function pickFromList(id) {
  closePicker(true);
  selectRepo(id);
}

function pickerKey(ev) {
  const shown = filterRepos(chipModel(ui.repos, ui.repo), $("repo-filter").value);
  if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
    ev.preventDefault();
    picker.active = moveActive(shown, picker.active, ev.key === "ArrowUp" ? -1 : 1);
    renderRepoList();
  } else if (ev.key === "Enter") {
    ev.preventDefault();
    const id = enterPick(shown, picker.active);
    if (id !== null) pickFromList(id);
  } else if (ev.key === "Escape") {
    ev.preventDefault();
    ev.stopPropagation();  // the page's Escape closes a peek: this one only closes the list
    closePicker(true);
  } else if (ev.key === "Tab") closePicker(false);
}

// The star: saves the selected repository as `workspace.default` in the user file (pressed: clears it). The server
// writes the repository's own path; the page only names its id.
async function toggleDefault() {
  const view = ui.repos;
  if (!view || !selectable(repoRow(view, ui.repo))) return;
  const clear = view.preferred === ui.repo;
  try {
    await api("/api/user-config/default", { repo: clear ? null : ui.repo }, null);
    toast(clear ? "No default repository: the dashboard opens on the one you start it in" : repoName(ui.repo) + " is your default repository");
  } catch (err) {
    toast("Could not save the default: " + err.message);
    return;
  }
  await loadRepos();
  if (typeof userSettings !== "undefined" && userSettings.data && !userSettings.edits.size) loadUserSettings();  // the file's hash moved
}

function wirePicker() {
  if (picker.wired || !$("repo-button")) return;
  picker.wired = true;
  $("repo-button").addEventListener("click", () => (picker.open ? closePicker(true) : openPicker()));
  $("repo-button").addEventListener("keydown", (ev) => { if (ev.key === "ArrowDown") { ev.preventDefault(); openPicker(); } });
  $("repo-filter").addEventListener("input", () => { picker.active = null; renderRepoList(); });
  $("repo-filter").addEventListener("keydown", pickerKey);
  $("repo-default").addEventListener("click", toggleDefault);
  document.addEventListener("mousedown", (ev) => { if (picker.open && !$("repos").contains(ev.target)) closePicker(false); });
}

function renderRepos() {
  const nav = $("repos");
  if (!nav) return;
  wirePicker();
  nav.hidden = !ui.multi;
  if (!ui.multi) { closePicker(false); return; }
  const row = chipModel(ui.repos, ui.repo).find((r) => r.selected) || null;
  const button = $("repo-button");
  button.querySelector(".repo-current").textContent = row ? row.name : "Choose a repository";
  button.querySelector(".repo-count").replaceChildren(...(row && row.waiting > 0 ? [el("span", { class: "repo-badge", text: String(row.waiting) })] : []));
  button.classList.toggle("broken", !!row && row.disabled);
  button.title = row ? (row.disabled ? rowTitle(row) : "Switch repository (" + ui.repos.repos.length + " in the workspace)") : "";
  const star = $("repo-default");
  const isDefault = !!row && row.preferred;
  star.textContent = isDefault ? "★" : "☆";
  star.setAttribute("aria-pressed", String(isDefault));
  star.disabled = !row || row.disabled;
  const label = !row ? "Choose a repository first" : isDefault ? row.name + " is your default repository: click to clear it" : "Make " + row.name + " your default repository";
  star.title = label;
  star.setAttribute("aria-label", label);
  if (picker.open) renderRepoList();
}

// Whether the page may leave the selected repository: Settings holds no unsaved edit, or the reader lets them go (then
// they are dropped here, so the route that follows does not ask again). A pick from the list and a route both ask.
function settingsMayLeave() {
  if (!settings.edits.size && !settings.yamlDirty) return true;
  if (!confirm("Discard the unsaved Settings changes in " + repoName(ui.repo) + "?")) return false;
  settings.edits.clear();
  settings.yamlDirty = false;
  return true;
}

// A pick from the list: the same view under the new prefix (a Run page goes to the Board). Nothing on the server changes.
function selectRepo(id) {
  if (id === ui.repo || !selectable(repoRow(ui.repos, id))) return;
  if (!settingsMayLeave()) return;
  storeRepo(id);
  const where = parseRoute(location.hash);
  location.hash = routeHash(where.view === "run" ? { view: "board", query: ui.boardQuery, repo: id } : Object.assign(where, { repo: id }));
}

// Show `id` (null: the legacy routes): what the page holds is the old repository's, so it is dropped, and nothing of it
// is drawn or acted on under the new one. route() calls it when the hash's repository differs from the selection.
function applyRepo(id) {
  if (id === ui.repo) return;
  ui.repo = id;
  storeRepo(id);
  ui.hosts = null;  // the old repository's hosts: `loadInfo` below brings the new one's
  showHostBadges(null);
  ui.board = null;
  ui.workflow = null;
  ui.agents = null;
  ui.run = null;
  ui.artifact = null;
  ui.files = null;
  ui.sessions = null;
  ui.plan = null;
  ui.activity = null;
  ui.comments.clear();  // keyed by run id, path and sha: another repository's run of the same id is another run
  lastActivity.clear();
  ui.inbox.view = null;
  ui.inbox.failed = "";
  ui.inbox.gone.clear();
  ui.inbox.armed = null;
  disarmBacklog();  // an idea armed in the old repository never starts the new one's idea of the same key
  closePeek();
  // a dialog opened in the old repository acts on `ui.repo` when its OK is pressed: it is closed, and its pending answer
  // (dialog() checks `dlg.open`) closes nothing and only floats its message
  const dlg = $("dlg");
  if (dlg && dlg.open) dlg.close();
  settings.request++;  // a /api/config answer still out is the old repository's: it is dropped
  settings.data = null;
  settings.edits.clear();
  settings.yamlDirty = false;
  $("columns").replaceChildren();
  $("needs").replaceChildren();
  setSummary(id === null ? "loading…" : "loading " + repoName(id) + "…");
  dirty.board = true;
  dirty.agents = true;
  dirty.inbox = true;
  dirty.runs.clear();
  renderRepos();
  loadInfo();
  boardRefresh();
}
