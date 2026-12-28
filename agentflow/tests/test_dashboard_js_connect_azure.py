"""The form and the connection lines of Azure DevOps (connect-hosts H3), run through node against the real page
scripts."""
from __future__ import annotations

import pytest
from conftest import ENGINE, NODE, js, js_async, walk
from test_dashboard_js_connect_form import PAGE, PRELUDE
from test_dashboard_js_ghe import EL, UI

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

HOST, ORG, TOKEN = "dev.azure.com", "contoso", "a" * 52
URL = f"https://{HOST}/{ORG}/Fabrikam/_git/orders"
AZ, PAT = "Azure CLI sign-in (no token to create)", "Personal access token"
CLI_TEXT = "Uses the account you signed in with az login. Nothing is stored."
ADVICE = ("One token can connect every organization it has access to. If yours covers only one, connect the others with "
          "their own.")


def row(organization=ORG, project=None, hostname=HOST, state="off", repos=("orders",)):
    return {"kind": "azure_devops", "hostname": hostname, "organization": organization, "project": project,
            "repos": list(repos), "state": state}


ROWS = (row(repos=("orders", "web")), row("fabrikam", repos=("tools",)))
BOARDS = row("", "Fabrikam", repos=("api",))


def field(key, label, kind, value, **extra):
    return {"key": key, "label": label, "kind": kind, "target": "user", "value": value, "present": value is not None,
            "optional": True, "help": "", **extra}


def data(*rows, connections=(), enabled=False, keychain=True, value=None) -> dict:
    switch = field(["azure_devops", "enabled"], "Azure DevOps", "bool", None)
    listed = field(["azure_devops", "connections"], "Azure DevOps connections", "records", value,
                   fields=["url", "token", "git_auth"], max=8)
    roots = field(["workspace", "roots"], "Roots", "paths", None)
    return {"sha256": "a" * 64, "editable": True, "sections": [{"id": "integrations", "fields": [roots, switch, listed]}],
            "integrations": {"github": {"enabled": True},
                             "azure_devops": {"enabled": enabled, "connections": list(connections)},
                             "github_enterprise": {"enabled": False, "connections": []},
                             "keychain": keychain, "setup": list(rows)}}


OK = {"ok": True, "connected": [f"{HOST}/{ORG}"], "ready": ["orders"], "diff": "+azure_devops:\n"}


def failed(*checks):
    return {"ok": False, "checks": list(checks)}


def check(action, organization=ORG, name="ado token valid"):
    return {"organization": organization, "name": name, "status": "fail", "detail": "refused", "fix": "Do this.",
            "action": action}


# A choice of sign-in, and what is ticked, as a person sees and does them.
HELPERS = """
var choose = (label) => field(label).on.change();
var boxes = () => all().filter((n) => n.p.type === 'checkbox');
var ticks = () => boxes().map((b) => b.checked);
var shown = () => [field(args.az).checked, field(args.pat).checked, field('Token') !== undefined];
"""


def run(script: str, **args):
    args.setdefault("data", data(*ROWS))
    args.setdefault("url", URL)
    args.setdefault("token", TOKEN)
    args.setdefault("az", AZ)
    args.setdefault("pat", PAT)
    return js_async(PAGE, PRELUDE + HELPERS + "(async () => {" + script + "})()", args)


# ---- the pure helpers


def test_addresses():
    def azure(organization=ORG, hostname=HOST):
        return {"kind": "azure_devops", "hostname": hostname, "organization": organization}

    old = azure(hostname="contoso.visualstudio.com")
    cases = {
        f"https://{HOST}/contoso": azure(),
        f"https://{HOST}/Contoso/Fabrikam": azure(),
        URL: azure(),
        f"https://contoso@{HOST}/contoso/Fabrikam/_git/orders": azure(),
        "https://contoso.visualstudio.com": old,
        "https://Contoso.VisualStudio.com/Fabrikam/_git/orders": old,
        "git@ssh.dev.azure.com:v3/Contoso/Fabrikam/orders": azure(),
        "ssh://git@ssh.dev.azure.com/v3/contoso/Fabrikam/orders": azure(),
        "contoso@vs-ssh.visualstudio.com:v3/contoso/Fabrikam/orders": azure(),
    }
    got = js(["connect_form.js"], "args.map(readRepoUrl)", list(cases))
    assert dict(zip(cases, got, strict=True)) == cases
    junk = [f"https://{HOST}", f"https://{HOST}/..", "git@ssh.dev.azure.com:contoso/Fabrikam/orders",
            "contoso@vs-ssh.visualstudio.com:contoso/Fabrikam/orders", "contoso@ssh.example.org:v3/contoso/p/r",
            "https://a.b.visualstudio.com/p", "https://other.dev.azure.com/contoso"]
    assert js(["connect_form.js"], "args.map(readRepoUrl)", junk) == [None] * len(junk)


def test_the_token_page():
    got = js(["connect_form.js"], "args.map(([h, o]) => tokenPage(h, o))", [
        [HOST, ORG], ["contoso.visualstudio.com", ORG], [HOST, ""], [HOST, ".."], [HOST, "a/b"], [HOST, None],
        ["github.contoso.com", "fabrikam"]])
    assert got == [f"https://{HOST}/contoso/_usersSettings/tokens",
                   "https://contoso.visualstudio.com/_usersSettings/tokens", None, None, None, None,
                   "https://github.contoso.com/settings/tokens/new?scopes=repo,workflow&description=agentflow"]


# ---- the form


def test_azure_cli_is_first_and_sends_no_token():
    got = run("""
      openConnect(args.data.integrations.setup[0]);
      const git = walkAll(field('Git signs in with')).filter((n) => n.tag === 'option').map((n) => [n.p.value, n.p.text]);
      const before = [shown(), said(), field('Keep the token in') !== undefined, go().textContent, go().disabled,
        field('Git signs in with').value, go().focused];
      const storeHidden = all().find((n) => n.c.some((k) => k.c && k.c.includes(field('Keep the token in')))).hidden;
      await press();
      return [before, storeHidden, git, connects()[0]];""", answers=[OK])
    (choices, said, _, button, off, git_value, focused), store_hidden, git, body = got
    assert choices == [True, False, False]
    assert CLI_TEXT in said
    assert (button, off, git_value, focused, store_hidden) == (f"Connect to {HOST}", False, "pat", True, True)
    assert git == [["pat", "The same sign-in"], ["credential_manager", "My git credential manager"]]
    assert body == {"base_sha256": "a" * 64, "kind": "azure_devops", "hostname": HOST,
                    "organizations": ["contoso", "fabrikam"], "sign_in": "az_cli", "git_auth": "pat"}


def test_a_token_sends_every_ticked_organization():
    got = run("""
      openConnect(args.data.integrations.setup[0]);
      choose(args.pat);
      const said0 = said();
      const link = links().map((l) => [l.href, l.rel]);
      boxes()[0].checked = true;
      field('Token').value = args.token;
      await press();
      return [said0, link, connects()[0]];""", answers=[OK])
    said, link, body = got
    assert "The token needs Code (Read & write), Work Items (Read & write), Build (Read & execute)." in said
    assert ADVICE in said
    assert link == [[f"https://{HOST}/contoso/_usersSettings/tokens", "noopener noreferrer"]]
    assert body == {"base_sha256": "a" * 64, "kind": "azure_devops", "hostname": HOST,
                    "organizations": ["contoso", "fabrikam"], "sign_in": "token", "token": TOKEN, "store": "keychain",
                    "git_auth": "pat"}


def test_ticks_start_by_sign_in():
    got = run("""
      openConnect(args.data.integrations.setup[0]);
      const cli = [ticks(), said().filter((t) => t.includes('Also connect'))];
      choose(args.pat);
      const token = ticks();
      type('Keep the token in', 'env');
      const variable = ticks();
      choose(args.az);
      const again = ticks();
      type('Repository URL', 'https://contoso.visualstudio.com/Fabrikam/_git/orders');
      const old = boxes().length;
      openConnect(args.data.integrations.setup[2]);
      return [cli, token, variable, again, old, boxes().length];""", data=data(*ROWS, BOARDS))
    cli, token, variable, again, old, boards = got
    assert cli == [[True], [" Also connect fabrikam (1)"]]
    assert (token, variable, again, old, boards) == ([False], [False], [True], 0, 0)


def test_leave_out_unticks_and_keeps_the_token():
    got = run("""
      openConnect(args.data.integrations.setup[0]);
      choose(args.pat);
      boxes()[0].checked = true;
      field('Token').value = args.token;
      await press();
      button('Leave out fabrikam').on.click();
      const after = [ticks(), field('Token').value, connects().length];
      await press();
      return [after, connects()[1].organizations];""",
              answers=[failed(check("drop_organization", "fabrikam")), OK])
    assert got == [[[False], TOKEN, 1], ["contoso"]]


def test_leaving_out_the_forms_own_organization_puts_a_ticked_one_in_its_place():
    got = run("""
      openConnect(args.data.integrations.setup[0]);
      choose(args.pat);
      boxes()[0].checked = true;
      field('Token').value = args.token;
      await press();
      button('Leave out contoso').on.click();
      const after = [field('Repository URL').value, ticks(), said().filter((t) => t.includes('Also connect')),
        said().filter((t) => t.includes('organization ')), field('Token').value, connects().length];
      await press();
      return [after, connects()[1].organizations];""", answers=[failed(check("drop_organization")), OK])
    (url, ticked, labels, read, token, count), sent = got
    assert url == f"https://{HOST}/fabrikam" and ticked == [False] and token == TOKEN and count == 1
    assert labels == [" Also connect contoso (2)"]
    assert any("organization fabrikam" in t for t in read)
    assert sent == ["fabrikam"]


def test_leave_out_needs_another_ticked_organization():
    got = run("""
      openConnect(args.data.integrations.setup[0]);
      choose(args.pat);
      field('Token').value = args.token;
      await press();
      button('Leave out contoso').on.click();
      return [field('Repository URL').value, said()];""", answers=[failed(check("drop_organization"))])
    assert got[0] == f"https://{HOST}/contoso"
    assert "Tick another organization first." in got[1]


def test_changing_the_sign_in_empties_the_field():
    got = run("""
      openConnect(args.data.integrations.setup[0]);
      choose(args.pat);
      field('Token').value = args.token;
      const input = field('Token');
      choose(args.az);
      const emptied = input.value;
      await press();
      choose(args.pat);
      return [emptied, field('Token').value, connects()[0]];""", answers=[failed(check("use_az_cli"))])
    emptied, shown_again, body = got
    assert (emptied, shown_again) == ("", "")
    assert body["sign_in"] == "az_cli" and "token" not in body and "store" not in body


def test_the_policy_button_switches_to_azure_cli():
    got = run("""
      openConnect(args.data.integrations.setup[0]);
      choose(args.pat);
      field('Token').value = args.token;
      const input = field('Token');
      await press();
      button('Use the Azure CLI sign-in').on.click();
      return [shown(), input.value, ticks(), connects().length, said().includes('Do this.')];""",
              answers=[failed(check("use_az_cli"))])
    assert got == [[True, False, False], "", [True], 1, True]


def test_a_failed_check_keeps_the_token():
    got = run("""
      openConnect(args.data.integrations.setup[0]);
      choose(args.pat);
      boxes()[0].checked = true;
      field('Token').value = args.token;
      await press();
      const link = walkAll(all().find((n) => n.tag === 'ul')).filter((n) => n.tag === 'a').map((n) => n.p.href);
      return [field('Token').value, ticks(), said(), link, go().disabled];""",
              answers=[failed(check("open_token_page", "fabrikam"))])
    token, ticked, said, link, off = got
    assert (token, ticked, off) == (TOKEN, [True], False)
    assert "✗ fabrikam · ado token valid: refused" in said and "Nothing was saved." in said
    assert link == [f"https://{HOST}/fabrikam/_usersSettings/tokens"]  # the token page of the organization that failed


def test_a_boards_row_sends_its_project():
    got = run("""
      openConnect(args.data.integrations.setup[0]);
      const opened = [field('Repository URL').value, field('Repository URL').disabled, said(), go().disabled];
      type('Repository URL', 'https://github.contoso.com/fabrikam/api');
      const other = go().disabled;
      type('Repository URL', 'https://dev.azure.com/contoso');
      const ready = [go().disabled, boxes().length];
      await press();
      return [opened, other, ready, connects()[0]];""", data=data(BOARDS, *ROWS), answers=[OK])
    (url, fixed, said, off), other, ready, body = got
    assert url == "" and not fixed and off
    assert "Azure Boards project Fabrikam" in said
    assert "Paste the address of the Azure DevOps organization that holds this project." in said
    assert other is True and ready == [False, 0]
    assert body == {"base_sha256": "a" * 64, "kind": "azure_devops", "hostname": HOST, "organizations": ["contoso"],
                    "project": "Fabrikam", "sign_in": "az_cli", "git_auth": "pat"}


def test_a_boards_row_without_a_project_has_no_button():
    nameless = row("", "", repos=("api",))
    got = run("""
      ui.repos = null;
      const node = setupNode(args.data);
      const found = walkAll(node);
      await connectRepo('api');
      return [found.filter((n) => n.tag === 'button' || n.tag === 'a').length, texts(node), nodes.connect.open,
        location.hash];""", data=data(nameless))
    buttons, said, opened, where = got
    assert buttons == 0
    assert "Set azure_boards.project in this repository's settings first." in said
    assert opened is False and where == "#/settings/you/integrations"


def test_a_boards_row_says_its_project():
    node = js(PAGE, "setupNode(args)", data(BOARDS))
    nodes = list(walk([node]))
    assert "1 repository: api" in [n["p"].get("text") for n in nodes]
    assert "Azure Boards project Fabrikam" in [n["p"].get("text") for n in nodes]
    assert [n["p"]["aria-label"] for n in nodes if n["tag"] == "button"] == [f"Connect {HOST}, Azure Boards project Fabrikam"]


def test_unsaved_azure_edits_are_dropped():
    got = run("""
      userSettings.edits.set(keyId(['azure_devops', 'enabled']), {key: ['azure_devops', 'enabled'], value: false});
      userSettings.edits.set(keyId(['workspace', 'roots']), {key: ['workspace', 'roots'], value: ['~/code']});
      openConnect(args.data.integrations.setup[0]);
      await press();
      return [[...userSettings.edits.values()].map((e) => e.key[0]), said()];""", answers=[OK])
    assert got[0] == ["workspace"]
    assert "Your unsaved changes to the Azure DevOps settings were dropped, so they can't undo this connection." in got[1]


# ---- the lines


def status(index=0, organization=ORG, token="keychain", project=None, hostname=HOST, **extra):
    url = f"https://{hostname}/{organization}" + (f"/{project}" if project else "")
    return {"index": index, "url": url, "token": token, "git_auth": "pat", "stored": token in ("keychain", "file"),
            "checked_at": "2026-12-09T10:00:00+00:00", "scopes": ["Code", "Build", "Work Items"],
            "organization": organization, "project": project, "hostname": hostname, "repos": [], **extra}


def lines(connections, enabled=True, records=None, keychain=True, readonly=False, script="azureLinesInput(args.field, 'f')"):
    records = [{"url": c["url"], "token": c["token"]} for c in connections] if records is None else records
    listed = field(["azure_devops", "connections"], "Azure DevOps connections", "records", records,
                   fields=["url", "token", "git_auth"], max=8, readonly=readonly)
    held = data(connections=connections, enabled=enabled, keychain=keychain, value=records)
    return js(UI, EL + "userSettings.data = args.data; " + script, {"data": held, "field": listed})


def rows_of(node):
    return [n for n in walk([node]) if n["p"].get("class") == "conn-row"]


def texts(node):
    return [n["p"]["text"] for n in walk([node]) if "text" in n["p"]]


def buttons(node):
    return [n["p"]["text"] for n in walk([node]) if n["tag"] == "button"]


def test_lines_while_on_and_off():
    first = status(repos=["orders", "web"])
    second = status(1, "fabrikam", "az_cli", "Tools", checked_at=None, scopes=None)
    on = lines([first, second])
    assert not [n for n in walk([on]) if n["tag"] in ("input", "select")]  # nothing is typed here any more
    a, b = rows_of(on)
    assert texts(a)[:3] == [f"{HOST} / contoso", "Serves orders, web",
                            "a token is stored, last checked 2026-12-09, scopes OK"]
    assert texts(b)[:2] == [f"{HOST} / fabrikam / Tools", "Azure CLI sign-in; nothing is stored"]
    assert buttons(a) == ["Check again", "Replace token", "Remove"]
    assert buttons(b) == ["Check again", "Remove"]
    assert buttons(on)[-1] == "+ Connect another host"

    off = lines([first, second], enabled=False)
    a, b = rows_of(off)
    assert texts(a)[:3] == [f"{HOST} / contoso", "Serves orders, web",
                            "a token is stored, last checked 2026-12-09, scopes OK"]
    assert buttons(a) == ["Replace token", "Remove"] and buttons(b) == ["Remove"]  # a check needs the switch on


def test_a_broken_entry_is_shown_and_no_connection_still_offers_to_connect():
    good = status()
    node = lines([good], records=[{"url": good["url"]}, {"url": "not a url"}])
    a, b = rows_of(node)
    assert "Remove" in buttons(a) and not buttons(b)
    assert "agentflow can't read this: edit your user file by hand." in texts(b)
    empty = lines([])
    assert "No connection yet." in texts(empty) and buttons(empty) == ["+ Connect another host"]


def test_replace_is_only_for_a_stored_token():
    conns = [status(0, "a", "keychain"), status(1, "b", "file"), status(2, "c", "az_cli"), status(3, "d", "env:MY_PAT")]
    got = lines(conns)
    assert ["Replace token" in buttons(r) for r in rows_of(got)] == [True, True, False, False]
    assert not [t for t in texts(got) if "no keychain" in t]
    (note,) = [t for t in texts(lines(conns, keychain=False)) if "no keychain" in t]
    assert "press Replace token" in note
    held = lines(conns, readonly=True)
    assert {b["p"]["text"]: bool(b["p"].get("disabled")) for b in walk([held]) if b["tag"] == "button"} == {
        "Check again": False, "Replace token": True, "Remove": True, "+ Connect another host": True}


def test_replace_token_keeps_the_project_and_starts_on_the_token():
    conn = status(0, ORG, "file", "Tools", git_auth="credential_manager")
    got = run("""
      openConnect(args.data.integrations.azure_devops.connections[0]);
      const opened = [shown(), field('Repository URL').disabled, field('Repository URL').value,
        nodes['connect-title'].textContent, boxes().length, said().includes('Azure Boards project Tools')];
      field('Token').value = args.token;
      await press();
      return [opened, connects()[0]];""", data=data(*ROWS, connections=[conn]), answers=[OK])
    opened, body = got
    assert opened == [[False, True, True], True, f"https://{HOST}/contoso", "Replace the token", 0, True]
    assert body == {"base_sha256": "a" * 64, "kind": "azure_devops", "hostname": HOST, "organizations": ["contoso"],
                    "project": "Tools", "sign_in": "token", "token": TOKEN, "store": "file",
                    "git_auth": "credential_manager"}


def test_check_again_sends_the_url_only():
    conn = status()
    got = js_async(UI, EL + """userSettings.data = args.data; var seen = []; refreshIntegrations = async () => {};
      api = async (path, body) => { seen.push([path, body]); return {ok: false,
        checks: [{name: 'ado token valid', status: 'fail', detail: 'refused', fix: 'Do this.'}]}; };
      const node = azureLinesInput(args.field, 'f');
      (async () => { await press(node, args.label); return [seen, node, toasts]; })()""",
                   {"data": data(connections=[conn], enabled=True), "field": field(["azure_devops", "connections"], "c",
                    "records", [{"url": conn["url"]}], max=8), "label": f"Check again {HOST} / {ORG}"})
    seen, node, toasts = got
    assert seen == [["/api/user-config/azure/test", {"url": conn["url"]}]]
    assert "ado token valid: refused" in texts(node) and "Fix: Do this." in texts(node)
    assert toasts == ["The check failed: see the rows"]


@pytest.mark.parametrize("answer, toast", [
    ({"ok": True, "token_forgotten": False}, "Connection removed"),
    ({"ok": True, "token_forgotten": False, "error": "the keychain tool failed"},
     "Connection removed; its token could not be forgotten: the keychain tool failed")])
def test_remove_asks_first_and_posts_the_hash_and_url(answer, toast):
    conn = status()
    got = js_async(UI, EL + """userSettings.data = args.data; var seen = []; var ok = null; var shownDialog = null; var after = 0;
      dialog = (title, body, onOk, label) => { shownDialog = [title, label]; ok = onOk; };
      afterUserSave = async () => { after++; };
      api = async (path, body) => { seen.push([path, body]); return args.answer; };
      const node = azureLinesInput(args.field, 'f');
      (async () => { await press(node, args.label); const asked = seen.length; const done = await ok();
        return [shownDialog, asked, done, seen, after, toasts]; })()""",
                   {"data": data(connections=[conn]), "answer": answer, "label": f"Remove {HOST} / {ORG}",
                    "field": field(["azure_devops", "connections"], "c", "records", [{"url": conn["url"]}], max=8)})
    assert got == [["Remove this connection?", "Remove"], 0, True,
                   [["/api/user-config/azure/remove", {"base_sha256": "a" * 64, "url": conn["url"], "confirm": True}]], 1,
                   [toast]]


def test_every_reply_value_is_text():
    mark = "<img src=x onerror=alert(1)>"
    hostile = status(0, mark, "keychain", mark, hostname=mark, repos=[mark])
    node = lines([hostile])  # the stub's innerHTML throws, so a write would fail here
    assert f"{mark} / {mark} / {mark}" in texts(node) and f"Serves {mark}" in texts(node)
    assert all(n["tag"] in ("div", "b", "button") for n in walk([node]))
    clean = "walkAll(nodes['connect-body']).slice(1).every((n) => !('innerHTML' in n) && !('innerHTML' in n.p) && n.tag !== 'img')"
    reply = {"organization": mark, "name": mark, "status": mark, "detail": mark, "fix": mark, "action": "drop_organization"}
    got = run(f"""openConnect(args.data.integrations.setup[0]); await press(); return [said(), {clean}];""",
              data=data(row(), row("", mark)), answers=[failed(reply)])
    said, ok = got
    assert ok and f"Leave out {mark}" in said
    for name in ("connect.js", "connect_form.js", "connect_gitlab.js"):
        text = (ENGINE / "dashboard_ui" / name).read_text()
        for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
            assert banned not in text, (name, banned)
