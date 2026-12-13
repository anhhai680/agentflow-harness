"""The dashboard's GitHub Enterprise parts, run through node against the real page scripts."""
from __future__ import annotations

from pathlib import Path

import pytest
from conftest import ENGINE, NODE, js, js_async, walk

from agentflow import integrations

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

GHE = {"forge": "github_enterprise", "tracker": "github_enterprise"}


def test_ghe_badges():
    got = js(["repos.js"], """(() => {
      const on = hostBadges(args.ghe);
      setHostSwitches({integrations: {github: true, azure_devops: false, github_enterprise: false}});
      const off = hostBadges(args.ghe);
      const offAzureBoards = hostBadges({forge: "github_enterprise", tracker: "azure_boards"});
      setHostSwitches({integrations: {github: true, azure_devops: true, github_enterprise: true}});
      return [on, off, offAzureBoards, hostBadges({forge: "github_enterprise", tracker: "azure_boards"})];
    })()""", {"ghe": GHE})
    assert got == [["GitHub Enterprise"], [], ["Azure Boards"], ["GitHub Enterprise", "Azure Boards"]]


def test_ghe_badges_show_until_the_page_reads_the_switches():
    assert js(["repos.js"], "hostBadges(args)", GHE) == ["GitHub Enterprise"]


def test_ghe_parked_badges():
    lines = [integrations.PARKED_LINE["github_enterprise"], integrations.NO_GHE_CONNECTION_LINE,
             integrations.PARKED_LINE["github"], integrations.NO_CONNECTION_LINE]
    got = js(["repos.js"], "args.map(parkedBadge)", lines)
    assert got == ["needs GitHub Enterprise (off)", "needs a GitHub Enterprise connection", "needs GitHub (off)",
                   "needs an Azure DevOps connection"]


# ---- the Integrations panel: the GitHub Enterprise connections (E4, section 6)
UI = [str(Path(__file__).parent / "fixtures" / "js" / "_ghe_dom_stub.js"), "repos.js", "folder_picker.js", "settings.js",
      "user_settings.js", "ghe_settings.js"]
EL = ("el = (tag, p, ...c) => { const n = {tag, p: p || {}, c: c.flat().filter((x) => x), on: {}, value: p && p.value !== undefined ? p.value : '',"
      " addEventListener(t, f) { n.on[t] = f; }, append(...k) { n.c.push(...k.flat().filter((x) => x)); },"
      " replaceChildren(...k) { n.c = k.flat().filter((x) => x); }, remove() {}, focus() {}, classList: {toggle() {}}};"
      " Object.defineProperty(n, 'innerHTML', {set() { throw new Error('innerHTML written'); }, enumerable: false}); return n; };"
      " globalThis.Node = Object; var toasts = []; toast = (t) => { toasts.push(t); }; renderSettingsPage = () => {};"
      " var updated = 0; var scope = userSettings;")
HOST, ORG = "github.contoso.com", "fabrikam"
CONN = {"index": 0, "hostname": HOST, "organization": ORG, "token": "keychain", "git_auth": "token", "stored": True,
        "checked_at": "2026-12-09T10:00:00+00:00", "scopes": ["repo"]}
SAVED = [{"hostname": HOST, "organization": ORG, "token": "keychain"}]
ON_FIELD = {"key": ["github_enterprise", "enabled"], "label": "GitHub Enterprise", "kind": "bool", "target": "user",
            "present": False, "value": None, "optional": True}
GHE_FIELD = {"key": ["github_enterprise", "connections"], "label": "GitHub Enterprise connections", "kind": "records",
             "fields": ["hostname", "organization", "token", "git_auth"], "max": 8, "value": SAVED, "present": True,
             "source": "user", "optional": True, "target": "user"}
EMPTY_FIELD = {**GHE_FIELD, "value": [], "present": False}


def ghe_data(enabled: bool, conns=(CONN,)) -> dict:
    return {"sha256": "a" * 64, "editable": True, "sections": [{"id": "integrations", "fields": [ON_FIELD, GHE_FIELD]}],
            "integrations": {"github": {"enabled": True}, "azure_devops": {"enabled": False, "connections": []},
                             "github_enterprise": {"enabled": enabled, "connections": list(conns) if enabled else []}}}


def tags(node, tag):
    return [n for n in walk([node]) if n["tag"] == tag]


def draw(data, field, setup=""):
    return js(UI, EL + "userSettings.data = args.data; " + setup + " gheRecordsInput(args.field, 'f', scope)",
              {"data": data, "field": field})


def labels(node):
    return [n["p"].get("aria-label") for n in walk([node]) if n["tag"] in ("input", "select")]


def texts(node):
    return [n["p"]["text"] for n in walk([node]) if "text" in n["p"]]


def test_ghe_pure_helpers():
    line = "gheLine(args)"
    assert js(UI, line, CONN) == "a token is stored, last checked 2026-12-09, repo scope OK"
    assert js(UI, line, {**CONN, "stored": False, "checked_at": None, "scopes": None}) == "no token stored"
    assert js(UI, line, {**CONN, "scopes": []}) == "a token is stored, last checked 2026-12-09, missing the repo scope"
    assert js(UI, line, {**CONN, "checked_at": None, "scopes": None}) == "a token is stored"
    assert js(UI, line, {**CONN, "token": "env:MY_PAT", "stored": False, "checked_at": None, "scopes": None}) == \
        "the token is read from the environment variable MY_PAT"
    find = "gheStatusFor(args.data, args.i, args.host, args.org)"
    data = ghe_data(True)
    assert js(UI, find, {"data": data, "i": 0, "host": "GitHub.Contoso.com", "org": "FABRIKAM"})["index"] == 0
    assert js(UI, find, {"data": data, "i": 1, "host": HOST, "org": ORG}) is None  # the same pair at another position
    assert js(UI, find, {"data": data, "i": 0, "host": HOST, "org": "other"}) is None
    assert js(UI, find, {"data": ghe_data(False), "i": 0, "host": HOST, "org": ORG}) is None
    rec = "gheRecord(args.orig, args.host, args.org, args.source, args.env, args.auth)"
    base = {"orig": {}, "host": HOST, "org": ORG, "source": "keychain", "env": "", "auth": "token"}
    assert js(UI, rec, base) == {"hostname": HOST, "organization": ORG, "token": "keychain"}
    assert js(UI, rec, {**base, "source": "env", "env": "MY_PAT"})["token"] == "env:MY_PAT"
    assert js(UI, rec, {**base, "auth": "credential_manager"})["git_auth"] == "credential_manager"
    assert js(UI, rec, {**base, "orig": {"git_auth": "token", "extra": 1}}) == \
        {"hostname": HOST, "organization": ORG, "token": "keychain", "git_auth": "token", "extra": 1}
    split = "gheSaveSplit(new Map(args.edits.map((e) => [keyId(e.key), e])))"
    conn_edit = {"key": ["github_enterprise", "connections"], "value": SAVED}
    on_edit = {"key": ["github_enterprise", "enabled"], "value": True}
    other = {"key": ["backlog", "claim_stale_h"], "value": 5}
    assert js(UI, split, {"edits": [conn_edit, other]}) is None
    assert js(UI, split, {"edits": [on_edit]}) is None
    assert js(UI, split, {"edits": [{**on_edit, "value": False}, conn_edit]}) is None
    assert js(UI, split, {"edits": [conn_edit, on_edit, other]}) == {"changes": [conn_edit, other], "held": on_edit}


def test_ghe_panel_off_note():
    node = draw(ghe_data(False), EMPTY_FIELD)
    assert not tags(node, "input") and not tags(node, "button") and not tags(node, "select")
    assert texts(node) == ["GitHub Enterprise is off. Turn it on above to add a connection."]


def test_ghe_panel_opens_on_the_switch_edit():
    got = js(UI, EL + """userSettings.data = args.data; const ghe = args.field;
      const on = fieldInput(args.on, 'on', scope, 'on');
      const before = gheRecordsInput(ghe, 'f', scope).c.length;  // the switch is still unset: the note
      on.value = 'true'; on.on.change();
      const node = gheRecordsInput(ghe, 'f', scope);
      const find = (label) => { const out = []; const go = (n) => { if (n.p && n.p['aria-label'] === label) out.push(n); (n.c || []).forEach(go); };
        go(node); return out; };
      find('GitHub Enterprise hostname')[0].value = 'github.contoso.com'; find('GitHub Enterprise hostname')[0].on.input();
      find('Organization (or user)')[0].value = 'fabrikam'; find('Organization (or user)')[0].on.input();
      const again = gheRecordsInput(ghe, 'f', scope);
      [node, [...scope.edits.values()].filter((e) => e.key[1] === 'connections'), userSettings.openGheForm, again.c.length]""",
             {"data": ghe_data(False, []), "field": EMPTY_FIELD, "on": ON_FIELD})
    node, edits, flag, again = got
    assert labels(node) == ["GitHub Enterprise hostname", "Organization (or user)", "Token source", "Git sign-in", "Personal access token"]
    assert edits == [{"key": ["github_enterprise", "connections"],
                      "value": [{"hostname": HOST, "organization": ORG, "token": "keychain"}]}]
    assert flag is False  # the blank row opens once


def test_ghe_saved_row_is_read_only_and_offers_actions():
    node = draw(ghe_data(True), GHE_FIELD)
    named = {n["p"]["aria-label"]: n for n in tags(node, "input") if "aria-label" in n["p"]}
    assert named["GitHub Enterprise hostname"]["p"]["disabled"] is True
    assert named["Organization (or user)"]["p"]["disabled"] is True
    assert [b["p"]["text"] for b in tags(node, "button")] == ["Test connection", "Save token", "Remove", "+ Add a connection"]
    assert "a token is stored, last checked 2026-12-09, repo scope OK" in texts(node)
    env = {**CONN, "token": "env:MY_PAT", "stored": False, "checked_at": None, "scopes": None}
    env_node = draw(ghe_data(True, [env]), {**GHE_FIELD, "value": [{**SAVED[0], "token": "env:MY_PAT"}]})
    assert [b["p"]["text"] for b in tags(env_node, "button")] == ["Test connection", "Remove", "+ Add a connection"]
    assert "the token is read from the environment variable MY_PAT" in texts(env_node)
    assert "Variable name" in labels(env_node)
    assert "Variable name" not in labels(node)  # shown only for the environment source


TURN_ON = "userSettings.edits.set(keyId(['github_enterprise', 'enabled']), {key: ['github_enterprise', 'enabled'], value: true});"


def test_ghe_saved_row_while_off_says_to_paste_a_token():
    node = draw(ghe_data(False), GHE_FIELD, TURN_ON)  # drawn: the edit turns the switch on
    assert "Saved; paste a token and press Save token." in texts(node)
    env = draw(ghe_data(False), {**GHE_FIELD, "value": [{**SAVED[0], "token": "env:MY_PAT"}]}, TURN_ON)
    assert "This token is read from the environment; turn GitHub Enterprise on in your user config." in texts(env)


def test_ghe_request_clears_the_pat_and_shows_rows():
    got = js_async(UI, EL + """userSettings.data = args.data; var seen = []; refreshIntegrations = async () => {};
      api = async (path, body) => { seen.push([path, body]);
        return {ok: true, checks: [{name: 'ghe token', status: 'ok', detail: '<b>x</b>'}]}; };
      (async () => {
        const node = gheRecordsInput(args.field, 'f', scope);
        const find = (fn) => { const out = []; const go = (n) => { if (fn(n)) out.push(n); (n.c || []).forEach(go); }; go(node); return out; };
        const pat = find((n) => n.p && n.p['aria-label'] === 'Personal access token')[0];
        const press = async (text) => { find((n) => n.p && n.p.text === text)[0].p.onclick(); for (let i = 0; i < 10; i++) await null; };
        await press('Save token'); const nothing = seen.length; const line = find((n) => n.p && n.p.text === 'Paste a token first.').length;
        pat.value = 'abcdefghijklmnopqrstuvwxyz12'; await press('Test connection');
        return [seen, pat.value, nothing, line, find((n) => n.p && n.p.text === 'ghe token: <b>x</b>').length,
                [...userSettings.gheShown.keys()]]; })()""",
                   {"data": ghe_data(True), "field": GHE_FIELD})
    seen, pat, nothing, line, rows, keys = got
    assert seen == [["/api/user-config/ghe/test", {"hostname": HOST, "organization": ORG, "pat": "abcdefghijklmnopqrstuvwxyz12"}]]
    assert pat == "" and nothing == 0 and line == 1 and rows == 1
    assert keys == [f"{HOST}/{ORG}"]


def test_ghe_test_without_a_pat_sends_none():
    got = js_async(UI, EL + """userSettings.data = args.data; var seen = []; refreshIntegrations = async () => {};
      api = async (path, body) => { seen.push([path, body]); return {ok: true, checks: []}; };
      (async () => {
        const node = gheRecordsInput(args.field, 'f', scope);
        const test = (function find(n) { if (n.p && n.p.text === 'Test connection') return n; for (const k of n.c || []) { const f = find(k); if (f) return f; } return null; })(node);
        test.p.onclick(); for (let i = 0; i < 10; i++) await null; return seen; })()""",
                   {"data": ghe_data(True), "field": GHE_FIELD})
    assert got == [["/api/user-config/ghe/test", {"hostname": HOST, "organization": ORG}]]


def test_ghe_remove_asks_first_and_posts_the_hash():
    got = js_async(UI, EL + """userSettings.data = args.data; var seen = []; var ok = null; var shown = null; var after = 0; var conflict = null;
      dialog = (title, body, onOk, label) => { shown = [title, label]; ok = onOk; };
      afterUserSave = async () => { after++; };
      conflictDialog = (who, message) => { conflict = [who, message]; };
      var answer = {ok: true, token_forgotten: true};
      api = async (path, body) => { seen.push([path, body]); if (answer.fail) { const e = new Error(answer.fail); e.status = 409; throw e; } return answer; };
      (async () => {
        removeGheConnection(args.conn); const asked = seen.length; const before = after; const result = await ok();
        answer = {fail: 'the file changed'}; const stale = await ok();
        answer = {fail: 'Turn GitHub Enterprise off first, or add another connection.'}; const last = await ok();
        return [shown, asked, before, result, after, seen[0], stale, conflict, last, toasts]; })()""",
                   {"data": ghe_data(True), "conn": CONN})
    shown, asked, before, result, after, first, stale, conflict, last, toasts = got
    assert shown == ["Remove this connection?", "Remove"] and asked == 0 and before == 0
    assert result is True and after == 1
    assert first == ["/api/user-config/ghe/remove", {"base_sha256": "a" * 64, "hostname": HOST, "organization": ORG, "confirm": True}]
    assert stale is False and conflict == ["you", "the file changed"]
    assert last is False and toasts[-1] == "Not removed: Turn GitHub Enterprise off first, or add another connection."


def test_ghe_labels_are_text():
    text = (ENGINE / "dashboard_ui" / "ghe_settings.js").read_text()
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "console."):
        assert banned not in text, banned
    hostile = {**CONN, "hostname": "<img src=x>", "organization": "<b>o</b>"}
    field = {**GHE_FIELD, "value": [{"hostname": "<img src=x>", "organization": "<b>o</b>", "token": "keychain"}]}
    node = draw(ghe_data(True, [hostile]), field)  # the stub's innerHTML throws, so a write would fail here
    assert "a token is stored, last checked 2026-12-09, repo scope OK" in texts(node)
    assert all(n["tag"] in ("div", "input", "select", "option", "button", "span") for n in walk([node]))
    values = [n["value"] for n in tags(node, "input") if n["p"].get("aria-label") == "GitHub Enterprise hostname"]
    assert values == ["<img src=x>"]  # a value, never markup


def test_held_turn_on():
    got = js_async(UI, EL + """userSettings.data = args.data; var seen = []; var ok = null;
      invalidEdits = () => []; issueKeys = () => new Map(); repoChanges = () => []; diffNode = () => null;
      dialog = (title, body, onOk) => { ok = onOk; }; afterUserSave = async () => { userSettings.edits.clear(); };
      api = async (path, body) => { seen.push([path, body]); return {changed: true, ok: true, issues: []}; };
      for (const e of args.edits) userSettings.edits.set(keyId(e.key), e);
      (async () => {
        await reviewUserSettings(); const held = userSettings.heldGhe; await ok();
        return [seen, held, [...userSettings.edits.values()], toasts, userSettings.heldGhe]; })()""",
                   {"data": ghe_data(False, []), "edits": [
                       {"key": ["github_enterprise", "enabled"], "value": True},
                       {"key": ["github_enterprise", "connections"], "value": SAVED}]})
    seen, held, edits, toasts, after = got
    changes = [{"key": ["github_enterprise", "connections"], "value": SAVED}]
    assert seen == [["/api/user-config/preview", {"base_sha256": "a" * 64, "changes": changes}],
                    ["/api/user-config/save", {"base_sha256": "a" * 64, "changes": changes}]]
    assert held == {"key": ["github_enterprise", "enabled"], "value": True}
    assert edits == [held] and after is None  # the switch edit is back, to be saved on its own
    assert toasts == ["Connections saved. Store a token with Save token, then save again to turn GitHub Enterprise on."]


def test_a_plain_turn_on_is_one_save():
    got = js_async(UI, EL + """userSettings.data = args.data; var seen = []; var ok = null;
      invalidEdits = () => []; issueKeys = () => new Map(); repoChanges = () => []; diffNode = () => null;
      dialog = (title, body, onOk) => { ok = onOk; }; afterUserSave = async () => { userSettings.edits.clear(); };
      api = async (path, body) => { seen.push([path, body]); return {changed: true, ok: true, issues: []}; };
      userSettings.edits.set(keyId(args.edit.key), args.edit);
      (async () => { await reviewUserSettings(); await ok(); return [seen.map((s) => s[1].changes), userSettings.edits.size, toasts]; })()""",
                   {"data": ghe_data(False, []), "edit": {"key": ["github_enterprise", "enabled"], "value": True}})
    assert got[0] == [[{"key": ["github_enterprise", "enabled"], "value": True}]] * 2
    assert got[1] == 0 and got[2] == ["Saved to your user config"]


def test_switches_include_github_enterprise():
    on, off = ghe_data(True), ghe_data(False)
    assert js(UI, "switchesOf(args)", on) == "true,false,true"
    assert js(UI, "switchesOf(args)", off) == "true,false,false"
