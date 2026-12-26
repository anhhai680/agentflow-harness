"use strict";

// The Settings page's read-only rows (one per key that has no form field), the line a host section starts with and the
// banner for a pack that does not load. Everything from the server is drawn as text, never as markup.

const ROW_HOW = { git: "edit config.yaml in git", yaml: "change it in the YAML tab", user: "edit your user file by hand" };
const ROW_STATES = ["set", "unset", "hidden"];

// A section's rows the page can draw, `[]` for anything else.
function sectionRows(section) {
  const rows = section && Array.isArray(section.rows) ? section.rows : [];
  return rows.filter((r) => r && typeof r === "object" && Array.isArray(r.key) && r.key.length > 0
    && r.key.every((part) => typeof part === "string") && typeof r.label === "string" && ROW_STATES.includes(r.state));
}

// What a search looks in for a row. A hidden one is found by its label and key only: the page holds no value of it.
function rowText(row, section, group) {
  const name = [row.label, row.key.join(".")];
  if (row.state === "hidden") return name;
  const value = row.state !== "set" ? "" : (typeof row.block === "string" ? row.block : shown(row.value));
  return name.concat([value, row.help, row.why, section && section.title, group && group.title]);
}

function rowValue(row) {
  if (row.state === "hidden") return el("div", { class: "roval none", text: "set in your file; value not shown here" });
  if (row.state === "unset") return el("div", { class: "roval none", text: "not set" });
  if (typeof row.block !== "string") return el("div", { class: "roval", text: row.value === "" ? "(empty)" : shown(row.value) });
  const count = typeof row.entries === "number" ? row.entries + (row.entries === 1 ? " entry" : " entries") : "show";
  return el("details", { class: "roval" }, el("summary", { text: count }), el("pre", { text: row.block }));
}

// One read-only row: what the key is and why the page can't change it, its value, its layer and how to change it.
// `words` (the page's search) marks what each matches in the label and the key.
function lockedRow(row, words) {
  const dotted = row.key.join(".");
  const undecided = row.decided === false;
  const copy = () => {
    const done = () => toast("Copied " + dotted);
    const fail = () => toast("Press Ctrl-C / ⌘C to copy " + dotted);
    try { navigator.clipboard.writeText(dotted).then(done, fail); } catch (e) { fail(); }
  };
  const chip = undecided ? ["same", "no form field yet"]
    : [row.source === "project" ? "pack" : row.source === "user" ? "user" : "layer", row.source === "unset" ? "not set" : sourceText(row.source)];
  const how = ROW_HOW[row.change];
  return el("div", { class: undecided ? "frow locked undecided" : "frow locked" },
    el("div", { class: "left" }, el("div", { class: "lbl" }, undecided ? "⚠ " : "🔒 ", markedEl("span", {}, row.label, words)),
      el("div", { class: "help", text: row.why }), markedEl("button", { type: "button", class: "key", onclick: copy }, dotted, words)),
    el("div", { class: "ctl" }, rowValue(row)),
    el("div", { class: "side" }, el("span", { class: "layer " + chip[0], text: chip[1] }), how ? el("span", { class: "was", text: how }) : null));
}

// The first line of a host's section: whether this repository uses the host, and where its sign-in is. `hosts` are the
// titles of the hosts in use.
function hostLine(group, hosts) {
  const link = el("a", { href: settingsLink("you", "integrations", { q: null, show: null }), text: "Your settings → Integrations" });
  if (group.used) return el("p", {}, "This repository uses " + group.title + ". Its sign-in is in ", link, ".");
  const why = group.id === "gitlab" ? " GitLab has no settings of its own: on a GitLab repository, Issues is listed here."
    : " These settings have no effect here.";
  return el("p", {}, "Not used: this repository is on " + hosts.join(" and ") + "." + why + " To connect " + group.title + ", open ", link, ".");
}

// The banner for a repository whose pack does not load, or null.
function loadBanner(data) {
  const error = data && data.load_error;
  if (typeof error !== "string" || !error) return null;
  return el("p", { class: "set-prompt bad", role: "alert", text: "This pack does not load: " + error.replace(/\.$/, "")
    + ". Only what the file itself states is listed; the engine's defaults come back once it loads. Fix it in config.yaml as text." });
}
