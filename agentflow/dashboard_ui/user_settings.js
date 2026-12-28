"use strict";

// ------------------------------------------------------------------ Your settings: the personal keys of your user file

// The section above the repository's form. It edits only the fields `/api/user-config` lists (an allow-list the
// server keeps), sends field changes only (there is no YAML tab), and needs no repository: an empty dashboard shows it.
// Its edits are its own: a repository switch, a rescan or a save of the repository's form never drops them, and the
// switch's question about unsaved Settings changes is the repository form's alone (`settingsMayLeave`).
// The pure helpers come first and touch no DOM.

// `update` is set by settings_page.js (it redraws the counts, the nav and the footer); `failed` is the load's error text.
// `azureShown`: the rows of the last Check again of each Azure DevOps connection URL (connect.js), kept across the redraw
// that follows it. `gheShown`: the same for each GitHub Enterprise connection, by hostname/organization; `gitlabShown`:
// for each GitLab one, by hostname/path.
const userSettings = { data: null, edits: new Map(), rows: new Map(), issues: new Map(), request: 0, update: () => {}, focusRoots: false, failed: null,
  azureShown: new Map(), gheShown: new Map(), gitlabShown: new Map() };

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

// The three switches as one comparable text ("" when the answer has none).
function switchesOf(data) {
  const on = integrationsOf(data);
  return on ? [!!(on.github && on.github.enabled === true), azureOn(data), gheOn(data)].join(",") : "";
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

// After a connect or its 409 (connect_form.js): the user file is read again with the unsaved edits kept, without the
// "changed on disk" message. Off the Settings page only the data is read: drawing that page would rewrite the address.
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

// After a save: the form is read again, the Workflow tab rebuilt (models and budgets reach it), and the repositories
// listed again (the server rescanned inside the save). A page that had none wakes up; the repository form below is
// read again when it holds no unsaved change, since a field your file now sets turns read only there.
async function afterUserSave() {
  const before = repoCount(ui.repos);
  const hosts = switchesOf(userSettings.data);
  ui.workflow = null;
  await loadUserSettings();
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
  const body = { base_sha256: d.sha256, changes: [...userSettings.edits.values()] };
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
    toast(userSaveNote(saved));
    await afterUserSave();
    return true;
  }, result.ok ? "Save" : "Close", true);
}

function discardUserSettings() {
  if (!confirm("Discard your unsaved changes to your user config?")) return;
  loadUserSettings();  // the file is read again: its edits are dropped and the rows drawn anew
}
