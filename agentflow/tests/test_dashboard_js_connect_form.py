"""The form that connects GitHub Enterprise (connect-hosts H2), run through node against the real page scripts."""
from __future__ import annotations

from pathlib import Path

import pytest
from conftest import ENGINE, NODE, js, js_async

from agentflow import config_edit, host_connect, integrations

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

STUB = str(Path(__file__).parent / "fixtures" / "js" / "_settings_stub.js")
VIEWS_STUB = str(Path(__file__).parent / "fixtures" / "js" / "_views_stub.js")
PAGE = [VIEWS_STUB, STUB, "repos.js", "run.js", "folder_picker.js", "settings.js", "user_settings.js",
        "connect_form.js", "connect.js", "settings_rows.js", "settings_page.js", "board.js"]
HOST, TOKEN = "github.contoso.com", "ghp_example"
URL = f"https://{HOST}/fabrikam/api.git"


def row(organization="fabrikam", kind="github_enterprise", state="off", hostname=HOST, repos=("api",)):
    return {"kind": kind, "hostname": hostname, "organization": organization, "repos": list(repos), "state": state}


def data(*rows, keychain=True, sha="a" * 64, connections=()) -> dict:
    field = {"key": ["workspace", "roots"], "label": "Roots", "kind": "paths", "target": "user", "present": False,
             "value": None, "optional": True, "help": ""}
    switch = {"key": ["github_enterprise", "enabled"], "label": "GitHub Enterprise", "kind": "bool", "target": "user",
              "present": False, "value": None, "optional": True, "help": ""}
    listed = {"key": ["github_enterprise", "connections"], "label": "Connections", "kind": "records", "target": "user",
              "fields": ["hostname", "organization", "token", "git_auth"], "present": False, "value": [],
              "optional": True, "help": ""}
    return {"sha256": sha, "editable": True, "sections": [{"id": "integrations", "fields": [field, switch, listed]}],
            "integrations": {"github": {"enabled": True}, "azure_devops": {"enabled": False, "connections": []},
                             "github_enterprise": {"enabled": False, "connections": list(connections)},
                             "keychain": keychain, "setup": list(rows)}}


ROWS = (row(repos=("api", "web")), row("platform", repos=("tools",)))
OK = {"ok": True, "connected": [f"{HOST}/fabrikam"], "ready": ["api", "web"], "diff": "+github_enterprise:\n"}
FAILED = {"ok": False, "checks": [
    {"organization": "", "name": "ghe token valid", "status": "ok", "detail": "the host accepted the token", "fix": ""},
    {"organization": "fabrikam", "name": "ghe scopes", "status": "fail", "detail": "the token is missing repo",
     "fix": "Add what is missing on the token page.", "action": "open_token_page"}]}

# The page: a dialog that opens and closes, the window's listeners, and an `api` that answers from `args.answers` (one
# for each connect) and from `args.reads` (the last one stays) for `GET /api/user-config`.
PRELUDE = """
nodes.connect = {open: false, showModal() { this.open = true; },
  close() { const was = this.open; this.open = false; if (was && this.onclose) this.onclose(); }};
var listeners = {};
window.addEventListener = (t, f) => { (listeners[t] = listeners[t] || []).push(f); };
var sent = [];
var answers = args.answers || [];
var reads = args.reads || [args.data];
var pending = null;
api = async (path, body) => {
  sent.push([path, body === undefined ? null : body]);
  if (path !== '/api/user-config/connect') return JSON.parse(JSON.stringify(reads.length > 1 ? reads.shift() : reads[0]));
  const answer = answers.length ? answers.shift() : await new Promise((done) => { pending = done; });
  if (answer.error && answer.ok === undefined) { const err = new Error(answer.error); err.status = answer.status; throw err; }
  return answer;
};
var redraws = 0; renderSettingsPage = () => { redraws++; };
showRepoSettings = () => {}; loadInfo = () => {}; boardRefresh = () => {};
var reloaded = 0; loadRepos = async () => { reloaded++; };
diffNode = (t) => el('pre', {class: 'diff', text: t});
userSettings.data = args.data === undefined ? null : JSON.parse(JSON.stringify(args.data));
var all = () => walkAll(nodes['connect-body']).slice(1);
var field = (label) => all().find((n) => n.p && n.p['aria-label'] === label);
var go = () => all().find((n) => n.tag === 'button' && String(n.p.class || '').includes('primary'));
var button = (text) => all().find((n) => n.tag === 'button' && n.p.text === text);
var links = () => all().filter((n) => n.tag === 'a').map((n) => n.p);
var said = () => texts(nodes['connect-body']);
var type = (label, value) => { const n = field(label); n.value = value; const f = n.on.input || n.on.change; if (f) f(); };
var press = () => go().on.click();
var connects = () => sent.filter((s) => s[0] === '/api/user-config/connect').map((s) => s[1]);
var fill = (url) => { openConnect(null); type('Repository URL', url === undefined ? args.url : url); field('Token').value = args.token; };
var tick = async () => { for (let i = 0; i < 20; i++) await null; };
"""


def run(script: str, **args):
    """The value the async body `script` returns, on a page holding `args`."""
    args.setdefault("data", data(*ROWS))
    args.setdefault("url", URL)
    args.setdefault("token", TOKEN)
    return js_async(PAGE, PRELUDE + "(async () => {" + script + "})()", args)


# ---- the pure helpers


def test_addresses():
    ghe = {"kind": "github_enterprise", "hostname": HOST, "organization": "fabrikam"}
    cases = {
        URL: ghe,
        f"https://{HOST}/fabrikam/api": ghe,
        f"https://{HOST}/fabrikam/api/pull/7?tab=files#diff": ghe,
        f"https://{HOST}/fabrikam": ghe,
        "  HTTPS://GitHub.Contoso.com/fabrikam/api/  ": ghe,
        f"git@{HOST}:fabrikam/api.git": ghe,
        f"ssh://git@{HOST}/fabrikam/api.git": ghe,
        f"ssh://git@{HOST}:22/fabrikam/api.git": ghe,
        f"https://bob:s3cret@{HOST}/fabrikam/api.git": ghe,
        f"https://bob@{HOST}/fabrikam/api.git": ghe,
        "https://github.com/acme/app": {"kind": "github", "hostname": "github.com", "organization": "acme"},
        "git@acme.ghe.com:team/app.git": {"kind": "github_enterprise", "hostname": "acme.ghe.com", "organization": "team"},
        "https://gitlab.com/team/app": {"kind": "gitlab", "hostname": "gitlab.com", "organization": "team"},
        "https://gitlab.example.org/team/app": {"kind": "gitlab_enterprise", "hostname": "gitlab.example.org",
                                                "organization": "team"},
        "git@git.northwind.example:tools/scripts.git": {"kind": None, "hostname": "git.northwind.example",
                                                        "organization": "tools"},
        "https://contoso@dev.azure.com/contoso/Fabrikam/_git/orders":
            {"kind": "azure_devops", "hostname": "dev.azure.com", "organization": "contoso"},
        "git@ssh.dev.azure.com:v3/contoso/Fabrikam/orders":
            {"kind": "azure_devops", "hostname": "dev.azure.com", "organization": "contoso"},
        "https://contoso.visualstudio.com/Fabrikam/_git/orders":
            {"kind": "azure_devops", "hostname": "contoso.visualstudio.com", "organization": "contoso"},
    }
    got = js(["connect_form.js"], "args.map(readRepoUrl)", list(cases))
    assert dict(zip(cases, got, strict=True)) == cases
    junk = ["", "   ", "nonsense", "github.contoso.com/fabrikam/api", f"http://{HOST}/fabrikam/api",
            f"https://{HOST}:8443/fabrikam/api", f"https://{HOST}", f"https://{HOST}/", "https://localhost/a/b",
            f"ssh://root@{HOST}/fabrikam/api", f"bob@{HOST}:fabrikam/api", f"https://bob:pa/ss@{HOST}/fabrikam/api",
            f"https://bob:pa?ss@{HOST}/fabrikam/api", "https://git\u212a.example.org/a/b", f"https://{HOST}/repo.git",
            f"https://{HOST}/../x", f"https://{HOST}/fab rikam/api", "file:///srv/git/api"]
    assert js(["connect_form.js"], "args.map(readRepoUrl)", junk) == [None] * len(junk)


def test_the_token_page_needs_a_plain_name():
    got = js(["connect_form.js"], "args.map(tokenPage)", [
        HOST, "evil.example/x?", "a@b.example", "host:80", "localhost", "", "a b.example", "javascript:alert(1)"])
    assert got == [f"https://{HOST}/settings/tokens/new?scopes=repo,workflow&description=agentflow"] + [None] * 7


def test_the_page_has_the_dialog():
    page = (ENGINE / "dashboard.html").read_text(encoding="utf-8")
    for node in ('<dialog id="connect" aria-labelledby="connect-title">', 'id="connect-title"', 'id="connect-body"'):
        assert node in page, node


# ---- the form


def test_the_button_names_the_host_it_sends_to():
    got = run("""
      openConnect(null);
      const empty = [go().textContent, go().disabled];
      type('Repository URL', 'https://GitHub.Contoso.com/fabrikam/api');
      field('Token').value = args.token;
      const named = [go().textContent, go().disabled];
      await press();
      return [empty, named, connects(), nodes['connect-title'].textContent];""", answers=[OK])
    assert got[0] == ["Connect", True]
    assert got[1] == [f"Connect to {HOST}", False]
    assert got[2] == [{"base_sha256": "a" * 64, "kind": "github_enterprise", "hostname": HOST,
                       "organizations": ["fabrikam", "platform"], "sign_in": "token", "token": TOKEN,
                       "store": "keychain", "git_auth": "token"}]
    assert got[3] == "Connect a host"


def test_the_organizations_ticked_are_the_ones_sent():
    got = run("""
      fill();
      const boxes = all().filter((n) => n.p.type === 'checkbox');
      const before = [boxes.map((b) => b.checked), said().filter((t) => t.includes('Also connect'))];
      boxes[0].checked = false;
      await press();
      return [before, connects()[0].organizations];""", answers=[OK])
    assert got == [[[True], [" Also connect platform (1)"]], ["fabrikam"]]


def test_a_row_fills_in_the_form():
    got = run("""
      openConnect(args.data.integrations.setup[1]);
      return [field('Repository URL').value, go().textContent, go().disabled, field('Kind of host') === undefined,
        nodes.connect.open, said().filter((t) => t.includes('Also connect'))];""")
    assert got == [f"https://{HOST}/platform", f"Connect to {HOST}", False, True, True, [" Also connect fabrikam (2)"]]


def test_an_unknown_host_waits_for_a_kind():
    got = run("""
      openConnect(null);
      type('Repository URL', 'git@git.northwind.example:tools/scripts.git');
      const unknown = [field('Kind of host').value, go().disabled];
      type('Kind of host', 'github_enterprise');
      const ghe = [go().disabled, go().textContent, field('Token') !== undefined];
      type('Kind of host', 'gitlab_enterprise');
      const gitlab = [go().disabled, said(), field('Token') !== undefined];
      await press();
      type('Repository URL', 'https://github.com/acme/app');
      const dotcom = [go().disabled, said()];
      type('Repository URL', 'https://dev.azure.com/contoso/p/_git/r');
      const azure = [go().disabled, links().map((l) => l.href)];
      type('Repository URL', 'junk');
      return {unknown, ghe, gitlab, dotcom, azure, junk: [go().disabled, go().textContent, said()], sent: connects()};""")
    assert got["unknown"] == ["", True]
    assert got["ghe"] == [False, "Connect to git.northwind.example", True]
    disabled, said, has_token = got["gitlab"]
    assert disabled and not has_token
    assert "GitLab: set gitlab_enterprise.enabled and gitlab_enterprise.connections in your user config" in said
    assert got["dotcom"][0] and "github.com needs no connection: it uses the GitHub CLI." in got["dotcom"][1]
    assert got["azure"] == [False, []]  # the Azure CLI sign-in needs no token, so no token page either
    assert got["junk"][:2] == [True, "Connect"]
    assert "That doesn't look like a repository URL." in got["junk"][2]
    assert got["sent"] == []


def test_a_guessed_name_preselects_the_kind():
    got = run("""
      openConnect(null);
      return args.urls.map((u) => { type('Repository URL', u); return [field('Kind of host').value, go().disabled]; });""",
              data=data(), urls=["https://github.example.org/a/b", "https://gitlab.example.org/a/b"])
    assert got == [["github_enterprise", False], ["gitlab_enterprise", True]]


def test_a_failed_check_keeps_the_token():
    got = run("""
      fill();
      await press();
      return [field('Token').value, said(), go().disabled, nodes.connect.open, reloaded];""", answers=[FAILED])
    token, said, disabled, is_open, reloaded = got
    assert token == TOKEN and not disabled and is_open and reloaded == 0
    assert "✓ ghe token valid: the host accepted the token" in said
    assert "✗ fabrikam · ghe scopes: the token is missing repo" in said
    assert "Add what is missing on the token page." in said
    assert said.index("Nothing was saved.") > said.index("Add what is missing on the token page.")


def test_success_empties_the_field():
    got = run("""
      fill();
      const token = field('Token');
      await press();
      const shown = said();
      const summaries = all().filter((n) => n.tag === 'summary').map((n) => n.p.text);
      const diff = all().filter((n) => n.tag === 'pre').map((n) => n.p.text);
      const open = all().find((n) => n.tag === 'details').p.open;
      button('Done').on.click();
      return [token.value, shown, summaries, diff, open, reloaded, sent.map((s) => s[0]), nodes.connect.open,
        toasts];""", answers=[OK])
    token, said, summaries, diff, unfolded, reloaded, paths, is_open, toasts = got
    assert token == ""
    assert f"✓ Connected {HOST} / fabrikam." in said and "Ready to run: api, web." in said
    assert summaries == ["What changed in your user file"] and diff == ["+github_enterprise:\n"] and not unfolded
    assert reloaded == 1 and paths == ["/api/user-config/connect", "/api/user-config"]
    assert is_open is False and toasts == []


@pytest.mark.parametrize("leave", ["nodes.connect.close()", "button('Cancel').on.click()", "nodes.connect.oncancel()",
                                   "listeners.hashchange.forEach((f) => f())",
                                   "listeners.pagehide.forEach((f) => f())"])
@pytest.mark.parametrize("answer", [OK, FAILED], ids=["success", "failure"])
def test_closing_while_it_runs(leave, answer):
    got = run(f"""
      fill();
      const token = field('Token');
      const running = press();
      {leave};
      const atOnce = token.value;
      nodes.connect.close();
      const before = said();
      pending(args.answer);
      await running;
      return [atOnce, token.value, JSON.stringify(said()) === JSON.stringify(before), nodes.connect.open, reloaded];""",
              answer=answer)
    assert got == ["", "", True, False, 1 if answer["ok"] else 0]


def test_a_late_answer_leaves_a_newer_form_alone():
    got = run("""
      fill();
      const running = press();
      nodes.connect.close();
      fill();
      pending(args.answer);
      await running;
      return [field('Token').value, go().disabled, nodes.connect.open];""", answer=OK)
    assert got == [TOKEN, False, True]


def test_unsaved_edits_survive():
    got = run("""
      userSettings.edits.set(keyId(['workspace', 'roots']), {key: ['workspace', 'roots'], value: ['~/code']});
      userSettings.edits.set(keyId(['github_enterprise', 'connections']),
        {key: ['github_enterprise', 'connections'], value: [{hostname: 'old.example.org', organization: 'x'}]});
      fill();
      await press();
      return [[...userSettings.edits.values()], said(), toasts, redraws > 0];""", answers=[OK])
    edits, said, toasts, redrawn = got
    assert edits == [{"key": ["workspace", "roots"], "value": ["~/code"]}]
    assert "Your unsaved changes to the GitHub Enterprise settings were dropped, so they can't undo this connection." in said
    assert toasts == [] and redrawn


def test_a_stale_file_is_read_again():
    stale = {"error": "config.yaml changed on disk", "status": 409}
    got = run("""
      userSettings.edits.set(keyId(['workspace', 'roots']), {key: ['workspace', 'roots'], value: ['~/code']});
      fill();
      await press();
      const after = [said(), field('Token').value, field('Repository URL').value, go().disabled, nodes.connect.open,
        userSettings.edits.size];
      await press();
      return [after, connects().map((b) => b.base_sha256), toasts];""",
              answers=[stale, FAILED], reads=[data(*ROWS, sha="b" * 64)])
    (said, token, url, disabled, is_open, edits), shas, toasts = got
    assert "Your user config changed on disk. Press Connect again." in said
    assert (token, url, disabled, is_open, edits) == (TOKEN, URL, False, True, 1)
    assert shas == ["a" * 64, "b" * 64] and toasts == []


def test_a_refused_request_is_shown():
    got = run("fill(); await press(); return [said(), field('Token').value];",
              answers=[{"error": "that connection is refused", "status": 400}])
    assert "that connection is refused" in got[0] and "Nothing was saved." in got[0] and got[1] == TOKEN


LEFT = host_connect.NOT_REMOVED.format(account=f"{HOST}/fabrikam", fix="Remove <b>it</b> by hand.")


def test_a_refused_store_that_was_not_undone_says_so():
    got = run("fill(); await press(); return [said(), field('Token').value, go().disabled];",
              answers=[{**FAILED, "error": LEFT}])
    said, token, disabled = got
    assert "✗ fabrikam · ghe scopes: the token is missing repo" in said
    assert LEFT in said and "The connection was not saved." in said
    assert "Nothing was saved." not in said
    assert token == TOKEN and not disabled


@pytest.mark.parametrize("status", [409, 400])
def test_a_failed_save_that_was_not_undone_says_so(status):
    error = f"{config_edit._USER_CONFLICT}; {LEFT}"
    got = run("fill(); await press(); return [said(), field('Token').value];",
              answers=[{"error": error, "status": status}])
    assert error in got[0] and "Nothing was saved." not in got[0] and got[1] == TOKEN
    assert ("Your user config changed on disk. Press Connect again." in got[0]) is (status == 409)
    assert ("The connection was not saved." in got[0]) is (status == 400)


def test_a_stale_file_alone_shows_the_forms_own_text():
    got = run("fill(); await press(); return said();", answers=[{"error": config_edit._USER_CONFLICT, "status": 409}])
    assert "Your user config changed on disk. Press Connect again." in got and config_edit._USER_CONFLICT not in got


def test_each_action_button():
    checks = [{"organization": "", "name": "a", "status": "fail", "detail": "d", "fix": "f", "action": "open_token_page"},
              {"organization": "fabrikam", "name": "b", "status": "fail", "detail": "d", "fix": "f", "action": "use_file"},
              {"organization": "fabrikam", "name": "c", "status": "fail", "detail": "d", "fix": "f", "action": "use_az_cli"},
              {"organization": "fabrikam", "name": "e", "status": "fail", "detail": "d", "fix": "f", "action": "other"}]
    got = run("""
      fill();
      await press();
      const list = all().find((n) => n.tag === 'ul');
      const actions = list.c.map((li) => walkAll(li).filter((n) => n.tag === 'a' || n.tag === 'button')
        .map((n) => [n.tag, n.p.text]));
      const link = walkAll(list).find((n) => n.tag === 'a').p;
      const before = field('Keep the token in').value;
      button('Keep the token in an owner-only file').on.click();
      return [actions, [link.href, link.rel, link.target], before, field('Keep the token in').value, said(),
        connects().length, field('Token').value];""", answers=[{"ok": False, "checks": checks}])
    actions, link, before, after, said, count, token = got
    assert actions == [[["a", f"Create a token on {HOST} ↗"]], [["button", "Keep the token in an owner-only file"]], [], []]
    assert link == [f"https://{HOST}/settings/tokens/new?scopes=repo,workflow&description=agentflow",
                    "noopener noreferrer", "_blank"]
    assert (before, after, count, token) == ("keychain", "file", 1, TOKEN)
    assert "The token will be kept in an owner-only file." in said


def test_the_token_page_link_is_beside_the_field():
    got = run("fill(); return [links().map((l) => [l.href, l.rel]), said()];")
    assert got[0] == [[f"https://{HOST}/settings/tokens/new?scopes=repo,workflow&description=agentflow",
                       "noopener noreferrer"]]
    assert "Scopes: repo, and workflow if a repository has GitHub Actions. The link opens with both chosen." in got[1]
    assert "The token will be kept in this computer's keychain." in got[1]


def test_no_keychain_means_the_file():
    got = run("""
      fill();
      const store = field('Keep the token in');
      const options = walkAll(store).filter((n) => n.tag === 'option').map((n) => n.p.value);
      const where = said();
      const advanced = all().find((n) => n.tag === 'details').p.open;
      await press();
      return [options, store.value, where, advanced, connects()[0].store];""",
              data=data(*ROWS, keychain=False), answers=[FAILED])
    options, value, said, unfolded, sent = got
    assert options == ["file", "env"] and value == "file" and sent == "file" and not unfolded
    assert "The token will be kept in an owner-only file." in said
    silent = data(*ROWS)
    del silent["integrations"]["keychain"]
    assert run("fill(); return field('Keep the token in').value;", data=silent) == "file"


def test_an_environment_variable_replaces_the_token():
    got = run("""
      fill();
      const advanced = all().find((n) => n.tag === 'details');
      type('Keep the token in', 'env');
      const fields = [field('Token') === undefined, field('Variable name') !== undefined,
        all().find((n) => n.tag === 'details') === advanced];  // drawn once, so an open Advanced stays open
      await press();
      const nothing = [connects().length, said().includes('Enter a variable name first.')];
      field('Variable name').value = 'GHE_TOKEN';
      type('Git signs in with', 'credential_manager');
      await press();
      return [fields, nothing, connects()[0]];""", answers=[FAILED])
    assert got[0] == [True, True, True] and got[1] == [0, True]
    assert got[2] == {"base_sha256": "a" * 64, "kind": "github_enterprise", "hostname": HOST,
                      "organizations": ["fabrikam", "platform"], "sign_in": "env", "env_name": "GHE_TOKEN",
                      "git_auth": "credential_manager"}


def test_a_press_without_a_token_sends_nothing():
    got = run("fill(); field('Token').value = ''; await press(); return [connects(), said(), field('Token').focused];")
    assert got[0] == [] and "Paste a token first." in got[1] and got[2] is True


def test_replacing_a_token_fixes_the_address():
    conn = {"index": 0, "hostname": HOST, "organization": "fabrikam", "token": "file", "git_auth": "credential_manager",
            "repos": ["api"]}
    got = run("""
      openConnect(args.data.integrations.github_enterprise.connections[0]);
      const fixed = [field('Repository URL').disabled, field('Repository URL').value, nodes['connect-title'].textContent,
        all().filter((n) => n.p.type === 'checkbox').length, field('Kind of host') === undefined];
      field('Token').value = args.token;
      await press();
      return [fixed, connects()[0]];""", data=data(*ROWS, connections=[conn]), answers=[OK])
    assert got[0] == [True, f"https://{HOST}/fabrikam", "Replace the token", 0, True]
    assert got[1] == {"base_sha256": "a" * 64, "kind": "github_enterprise", "hostname": HOST,
                      "organizations": ["fabrikam"], "sign_in": "token", "token": TOKEN, "store": "file",
                      "git_auth": "credential_manager"}


def test_two_presses_send_one_request():
    got = run("""
      fill();
      const first = press();
      const off = go().disabled;
      const second = press();
      type('Repository URL', args.url);
      const stillOff = go().disabled;
      pending(args.answer);
      await Promise.all([first, second]);
      return [off, stillOff, connects().length];""", answer=FAILED)
    assert got == [True, True, 1]


def test_every_reply_value_is_text():
    mark = "<img src=x onerror=alert(1)>"
    check = {"organization": mark, "name": mark, "status": mark, "detail": mark, "fix": mark, "action": mark}
    clean = "walkAll(nodes['connect-body']).slice(1).every((n) => !('innerHTML' in n) && !('innerHTML' in n.p) && n.tag !== 'img')"
    got = run(f"fill(); await press(); const failed = [said(), {clean}]; await press(); return [failed, said(), {clean}];",
              answers=[{"ok": False, "checks": [check, None, 7]}, {"ok": True, "connected": [mark], "ready": [mark],
                                                                  "diff": mark}])
    (failed, failed_clean), done, done_clean = got
    assert failed_clean and done_clean
    assert f"! {mark} · {mark}: {mark}" in failed and mark in failed
    assert f"✓ Connected {mark}." in done and f"Ready to run: {mark}." in done and mark in done


def test_the_badge_and_banner_open_the_form():
    off = integrations.PARKED_LINE["github_enterprise"]
    view = {"repos": [{"id": "a", "name": "api", "state": "live", "parked": off}]}
    got = run("""
      userSettings.data = null;
      ui.repos = args.view;
      var picked = []; pickFromList = (id) => picked.push(id);
      var closed = 0; closePicker = () => { closed++; }; picker.active = null;
      const item = repoOptionNode(chipModel(args.view, null)[0]);
      let stopped = false;
      item.c.find((n) => n.p.class === 'repo-note').p.onclick({stopPropagation() { stopped = true; }});
      await tick();
      const badge = [stopped, picked, closed, nodes.connect.open, field('Repository URL').value, sent.map((s) => s[0])];
      nodes.connect.close();
      const link = walkAll(parkedNote(args.line)).find((n) => n.tag === 'a');
      let prevented = false;
      link.on.click({preventDefault() { prevented = true; }});
      await tick();
      const banner = [link.p.text, link.p.href, prevented, nodes.connect.open, sent.length];
      nodes.connect.close();
      await connectRepo('elsewhere');
      return [badge, banner, nodes.connect.open, location.hash];""", view=view, line=off)
    badge, banner, still_open, where = got
    assert badge == [True, [], 1, True, f"https://{HOST}/fabrikam", ["/api/user-config"]]
    assert banner == ["Connect", "#/settings/you/integrations", True, True, 1]
    assert still_open is False and where == "#/settings/you/integrations"


def test_the_badge_opens_the_form_only_for_a_host_it_connects():
    lines = [integrations.NO_GHE_CONNECTION_LINE, integrations.PARKED_LINE["azure_devops"],
             integrations.NO_CONNECTION_LINE, integrations.PARKED_LINE["github"]]
    got = run("return args.lines.map((l) => walkAll(parkedNote(l)).find((n) => n.tag === 'a').p.text);", lines=lines)
    assert got == ["Connect", "Connect", "Connect", "Open Integrations"]
