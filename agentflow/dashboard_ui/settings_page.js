"use strict";

// ------------------------------------------------------------------ the Settings page: addresses and remembered places

// The page keeps, per scope ("you": Your settings, "repo": the repository's pack), the section the reader was on and the
// nav groups they left open. These helpers are pure: they read no storage, no route and no element.

const SETTINGS_PLACES_KEY = "agentflow-settings";
const SETTINGS_SCOPES = ["you", "repo"];
// Sections the pack scope has besides the ones the server's form lists; they belong to no nav group.
const SETTINGS_FIXED_SECTIONS = ["protected", "yaml"];

const isText = (value) => typeof value === "string";

// A Place is `{section, open}`: the last section (or null) and the open group ids (or null: never recorded).
function readPlace(raw) {
  const place = { section: null, open: null };
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return place;
  if (isText(raw.section)) place.section = raw.section;
  if (Array.isArray(raw.open)) place.open = raw.open.filter(isText).filter((id, i, all) => all.indexOf(id) === i);
  return place;
}

// What localStorage held under SETTINGS_PLACES_KEY, whatever it is: `{you: Place, repo: Place}`.
function readPlaces(text) {
  let data = null;
  try { data = JSON.parse(text); } catch (err) { data = null; }
  if (!data || typeof data !== "object" || Array.isArray(data)) data = {};
  return { you: readPlace(data.you), repo: readPlace(data.repo) };
}

// The scope a route opens on: a wanted one the page can show, else the repository's pack when there is a repository.
function pickScope(wanted, haveRepo) {
  if (wanted === "you") return "you";
  if (wanted === "repo" && haveRepo) return "repo";
  return haveRepo ? "repo" : "you";
}

// The section to show: a known `wanted` wins; no `wanted` takes a known `remembered`; anything else, the first section.
// An unknown `wanted` falls to the first section, never to the remembered one.
function pickSection(scope, sections, wanted, remembered) {
  const ids = sections.map((s) => s.id).concat(scope === "repo" ? SETTINGS_FIXED_SECTIONS : []);
  if (wanted !== null && wanted !== undefined) return ids.includes(wanted) ? wanted : (sections.length ? sections[0].id : null);
  if (remembered !== null && remembered !== undefined && ids.includes(remembered)) return remembered;
  return sections.length ? sections[0].id : null;
}

// What the page shows for `route` ({section, key}) given what it remembers: the section, its group (null for Protected
// and YAML), the open groups (in nav order) and whether the address must be rewritten to the section shown. A move
// (another section, or a key to focus) opens the section's group and keeps the rest; on a narrow screen it keeps only that.
function settle(place, scope, route, sections, groupIds, narrow) {
  const section = pickSection(scope, sections, route.section, place.section);
  const found = sections.find((s) => s.id === section);
  const group = found && groupIds.includes(found.group) ? found.group : null;
  const moved = section !== place.section || !!route.key;
  let open = place.open === null ? [] : place.open.filter((id) => groupIds.includes(id));
  if (group !== null && (place.open === null || moved) && !open.includes(group)) open = open.concat([group]);
  if (narrow && moved) open = group === null ? [] : [group];
  return { section: section, group: group, open: groupIds.filter((id) => open.includes(id)), rewrite: section !== route.section };
}

// `open` with `id` flipped (a heading click), in nav order.
function toggleOpen(open, id, groupIds) {
  const next = open.includes(id) ? open.filter((x) => x !== id) : open.concat([id]);
  return groupIds.filter((g) => next.includes(g));
}

// The one dot a nav entry or group heading shows: "bad" beats "pend" beats none.
function dotOf(marks) {
  if (marks.includes("bad")) return "bad";
  return marks.includes("pend") ? "pend" : null;
}
