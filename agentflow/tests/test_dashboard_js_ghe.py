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


# ---- the saved connections: one line each (connect-hosts H2, section 5)
UI = [str(Path(__file__).parent / "fixtures" / "js" / "_ghe_dom_stub.js"), "repos.js", "folder_picker.js", "settings.js",
      "user_settings.js", "connect.js"]
EL = ("el = (tag, p, ...c) => { const n = {tag, p: p || {}, c: c.flat().filter((x) => x), on: {}, value: p && p.value !== undefined ? p.value : '',"
      " addEventListener(t, f) { n.on[t] = f; }, append(...k) { n.c.push(...k.flat().filter((x) => x)); },"
      " replaceChildren(...k) { n.c = k.flat().filter((x) => x); }, remove() {}, focus() {}, classList: {toggle() {}}};"
      " Object.defineProperty(n, 'innerHTML', {set() { throw new Error('innerHTML written'); }, enumerable: false}); return n; };"
      " globalThis.Node = Object; var toasts = []; toast = (t) => { toasts.push(t); }; renderSettingsPage = () => {};"
      " var opened = []; openConnect = (start) => { opened.push(start); };"
      " var press = async (node, label) => { const find = (n) => (n.p && (n.p['aria-label'] === label || n.p.text === label) && n.p.onclick)"
      " ? n : (n.c || []).reduce((found, k) => found || (typeof k === 'object' ? find(k) : null), null);"
      " find(node).p.onclick(); for (let i = 0; i < 20; i++) await null; };"
      " var scope = userSettings;")
HOST, ORG = "github.contoso.com", "fabrikam"
CONN = {"index": 0, "hostname": HOST, "organization": ORG, "token": "keychain", "git_auth": "token", "stored": True,
        "checked_at": "2026-12-09T10:00:00+00:00", "scopes": ["repo"], "repos": ["billing", "portal"]}
SAVED = [{"hostname": HOST, "organization": ORG, "token": "keychain"}]
ON_FIELD = {"key": ["github_enterprise", "enabled"], "label": "GitHub Enterprise", "kind": "bool", "target": "user",
            "present": False, "value": None, "optional": True}
GHE_FIELD = {"key": ["github_enterprise", "connections"], "label": "GitHub Enterprise connections", "kind": "records",
             "fields": ["hostname", "organization", "token", "git_auth"], "max": 8, "value": SAVED, "present": True,
             "source": "user", "optional": True, "target": "user"}
EMPTY_FIELD = {**GHE_FIELD, "value": [], "present": False}
ENV_CONN = {**CONN, "token": "env:MY_PAT", "stored": False, "checked_at": None, "scopes": None, "repos": []}


def ghe_data(enabled: bool, conns=(CONN,)) -> dict:
    return {"sha256": "a" * 64, "editable": True, "sections": [{"id": "integrations", "fields": [ON_FIELD, GHE_FIELD]}],
            "integrations": {"github": {"enabled": True}, "azure_devops": {"enabled": False, "connections": []},
                             "github_enterprise": {"enabled": enabled, "connections": list(conns) if enabled else []}}}


def field_of(*records) -> dict:
    return {**GHE_FIELD, "value": list(records)}


def tags(node, tag):
    return [n for n in walk([node]) if n["tag"] == tag]


def draw(data, field, setup=""):
    return js(UI, EL + "userSettings.data = args.data; " + setup + " gheLinesInput(args.field, 'f')",
              {"data": data, "field": field})


def texts(node):
    return [n["p"]["text"] for n in walk([node]) if "text" in n["p"]]


def lines_of(node):
    return [n for n in walk([node]) if n["p"].get("class") == "conn-row"]


def buttons(node):
    return [b["p"]["text"] for b in tags(node, "button")]


def test_what_a_line_says_about_the_token():
    line = "gheLine(args)"
    assert js(UI, line, CONN) == "a token is stored in the keychain, last checked 2026-12-09, repo scope OK"
    assert js(UI, line, {**CONN, "token": "file", "checked_at": None, "scopes": None}) == "a token is stored in an owner-only file"
    assert js(UI, line, {**CONN, "stored": False, "checked_at": None, "scopes": None}) == "no token stored"
    assert js(UI, line, {**CONN, "scopes": []}).endswith("last checked 2026-12-09, missing the repo scope")
    assert js(UI, line, ENV_CONN) == "the token is read from the environment variable MY_PAT"


def test_lines_while_on_and_off():
    second = {"hostname": HOST, "organization": "tailspin", "token": "file"}
    other = {**CONN, "index": 1, "organization": "tailspin", "token": "file", "repos": []}
    field = field_of(SAVED[0], second)
    on = draw(ghe_data(True, [CONN, other]), field)
    assert not tags(on, "input") and not tags(on, "select")  # nothing is typed here any more
    first, last = lines_of(on)
    assert texts(first)[:3] == [f"{HOST} / {ORG}", "Serves billing, portal",
                                "a token is stored in the keychain, last checked 2026-12-09, repo scope OK"]
    assert not [t for t in texts(last) if t.startswith("Serves")]
    assert buttons(first) == ["Check again", "Replace token", "Remove"]
    assert buttons(on)[-1] == "+ Connect another host"

    off = draw(ghe_data(False), field)
    first, last = lines_of(off)
    assert texts(first)[:2] == [f"{HOST} / {ORG}", "the token is kept in the keychain; GitHub Enterprise is off"]
    assert "the token is kept in an owner-only file; GitHub Enterprise is off" in texts(last)
    assert buttons(first) == ["Replace token", "Remove"]  # a check reads the stored token: only while on
    assert buttons(off)[-1] == "+ Connect another host"


def test_no_connection_yet_still_offers_to_connect():
    node = draw(ghe_data(False), EMPTY_FIELD)
    assert not lines_of(node) and "No connection yet." in texts(node)
    assert buttons(node) == ["+ Connect another host"]


def test_connect_another_host_opens_an_empty_form():
    got = js_async(UI, EL + """userSettings.data = args.data; const node = gheLinesInput(args.field, 'f');
      (async () => { await press(node, '+ Connect another host'); return opened; })()""", {"data": ghe_data(True), "field": GHE_FIELD})
    assert got == [None]


def test_check_again_sends_no_token():
    got = js_async(UI, EL + """userSettings.data = args.data; var seen = []; var reread = 0; refreshIntegrations = async () => { reread++; };
      api = async (path, body) => { seen.push([path, body]); return {ok: true, checks: [{name: 'ghe token', status: 'ok', detail: '<b>x</b>'}]}; };
      const node = gheLinesInput(args.field, 'f');
      (async () => { await press(node, 'Check again');
        return [seen, reread, node, gheLinesInput(args.field, 'f'), toasts]; })()""", {"data": ghe_data(True), "field": GHE_FIELD})
    seen, reread, node, again, toasts = got
    assert seen == [["/api/user-config/ghe/test", {"hostname": HOST, "organization": ORG}]]
    assert reread == 1 and toasts == ["The connection passed"]
    assert "ghe token: <b>x</b>" in texts(node) and "ghe token: <b>x</b>" in texts(again)  # kept across a redraw


def test_a_refused_check_says_why():
    got = js_async(UI, EL + """userSettings.data = args.data; api = async () => { throw new Error('no such connection'); };
      const node = gheLinesInput(args.field, 'f');
      (async () => { await press(node, 'Check again'); return node; })()""", {"data": ghe_data(True), "field": GHE_FIELD})
    assert "no such connection" in texts(got)


@pytest.mark.parametrize("enabled", [True, False])
def test_replace_opens_the_form_for_that_connection(enabled):
    got = js_async(UI, EL + """userSettings.data = args.data; const node = gheLinesInput(args.field, 'f');
      (async () => { await press(node, 'Replace token'); return opened; })()""", {"data": ghe_data(enabled), "field": GHE_FIELD})
    (start,) = got
    assert (start["hostname"], start["organization"], start["token"]) == (HOST, ORG, "keychain")
    assert "state" not in start  # what tells the form a saved connection from a repository row


@pytest.mark.parametrize("enabled", [True, False])
def test_env_has_no_replace(enabled):
    node = draw(ghe_data(enabled, [ENV_CONN]), field_of({**SAVED[0], "token": "env:MY_PAT"}))
    assert "Replace token" not in buttons(node) and "Remove" in buttons(node)
    assert [t for t in texts(node) if "environment variable MY_PAT" in t]


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("broken", [
    {"hostname": HOST, "organization": "two words", "token": "keychain"},
    {"hostname": HOST, "organization": "tailspin", "token": "ask-me"},
    {"hostname": HOST, "organization": "tailspin"},
    {"hostname": "github.com", "organization": "tailspin", "token": "file"},
    {"hostname": HOST, "organization": "tailspin", "token": "file", "git_auth": "ssh"},
    {"hostname": HOST, "organization": "tailspin", "token": "file", "extra": 1},
    {"hostname": HOST.upper(), "organization": ORG.upper(), "token": "file"},  # repeats the first
    "not a mapping",
])
def test_a_broken_entry_is_shown(enabled, broken):
    node = draw(ghe_data(enabled), field_of(SAVED[0], broken))  # the server lists only the first
    good, bad = lines_of(node)
    assert "Replace token" in buttons(good)
    assert not tags(bad, "button")
    assert [t for t in texts(bad) if "edit your user file by hand" in t]
    name = f"{broken['hostname']} / {broken['organization']}" if isinstance(broken, dict) else "Entry 2"
    assert texts(bad)[0] == name


def test_a_value_that_is_no_list_is_shown():
    node = draw(ghe_data(True, []), {**GHE_FIELD, "value": "oops"})
    assert [t for t in texts(node) if "edit your user file by hand" in t]


def test_a_read_only_field_changes_nothing():
    node = draw(ghe_data(True), {**GHE_FIELD, "readonly": True})
    assert {b["p"]["text"]: bool(b["p"].get("disabled")) for b in tags(node, "button")} == {
        "Check again": False, "Replace token": True, "Remove": True, "+ Connect another host": True}


def test_remove_asks_first_and_posts_the_hash():
    got = js_async(UI, EL + """userSettings.data = args.data; var seen = []; var ok = null; var shown = null; var after = 0; var conflict = null;
      dialog = (title, body, onOk, label) => { shown = [title, label]; ok = onOk; };
      afterUserSave = async () => { after++; };
      conflictDialog = (who, message) => { conflict = [who, message]; };
      var answer = {ok: true, token_forgotten: true};
      api = async (path, body) => { seen.push([path, body]); if (answer.fail) { const e = new Error(answer.fail); e.status = 409; throw e; } return answer; };
      const node = gheLinesInput(args.field, 'f');
      (async () => {
        await press(node, 'Remove'); const asked = seen.length; const before = after; const result = await ok();
        answer = {fail: 'the file changed'}; const stale = await ok();
        answer = {fail: 'Turn GitHub Enterprise off first, or add another connection.'}; const last = await ok();
        return [shown, asked, before, result, after, seen[0], stale, conflict, last, toasts]; })()""",
                   {"data": ghe_data(True), "field": GHE_FIELD})
    shown, asked, before, result, after, first, stale, conflict, last, toasts = got
    assert shown == ["Remove this connection?", "Remove"] and asked == 0 and before == 0
    assert result is True and after == 1
    assert first == ["/api/user-config/ghe/remove", {"base_sha256": "a" * 64, "hostname": HOST, "organization": ORG, "confirm": True}]
    assert stale is False and conflict == ["you", "the file changed"]
    assert last is False and toasts[-1] == "Not removed: Turn GitHub Enterprise off first, or add another connection."


def test_labels_are_text():
    text = (ENGINE / "dashboard_ui" / "connect.js").read_text()
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "console."):
        assert banned not in text, banned
    hostile = {"hostname": "<img src=x>", "organization": "<b>o</b>", "token": "keychain"}
    node = draw(ghe_data(True, []), field_of(hostile))  # the stub's innerHTML throws, so a write would fail here
    assert "<img src=x> / <b>o</b>" in texts(node)
    assert all(n["tag"] in ("div", "b", "button", "span") for n in walk([node]))


def test_turning_it_off_is_one_save():
    got = js_async(UI, EL + """userSettings.data = args.data; var seen = []; var ok = null;
      invalidEdits = () => []; issueKeys = () => new Map(); repoChanges = () => []; diffNode = () => null;
      dialog = (title, body, onOk) => { ok = onOk; }; afterUserSave = async () => { userSettings.edits.clear(); };
      api = async (path, body) => { seen.push([path, body]); return {changed: true, ok: true, issues: []}; };
      const toggle = fieldInput(args.on, 'on', scope, 'on'); toggle.value = 'false'; toggle.on.change();
      const kept = lines(gheLinesInput(args.field, 'f'));
      function lines(n) { return (n.p && n.p.class === 'conn-row' ? 1 : 0) + (n.c || []).reduce((sum, k) => sum + (typeof k === 'object' ? lines(k) : 0), 0); }
      (async () => { await reviewUserSettings(); await ok(); return [seen, userSettings.edits.size, toasts, kept]; })()""",
                   {"data": ghe_data(True), "on": {**ON_FIELD, "present": True, "value": True}, "field": GHE_FIELD})
    seen, left, toasts, kept = got
    body = {"base_sha256": "a" * 64, "changes": [{"key": ["github_enterprise", "enabled"], "value": False}]}
    assert seen == [["/api/user-config/preview", body], ["/api/user-config/save", body]]
    assert left == 0 and toasts == ["Saved to your user config"] and kept == 1


def test_switches_include_github_enterprise():
    on, off = ghe_data(True), ghe_data(False)
    assert js(UI, "switchesOf(args)", on) == "true,false,true"
    assert js(UI, "switchesOf(args)", off) == "true,false,false"
