"""The connection panels where agentflow has no keychain (native Windows): it is not offered for a new connection of
Azure DevOps or GitHub Enterprise, and a saved connection that still names it says so."""
from __future__ import annotations

import pytest
from conftest import NODE, js
from test_dashboard_js import AZ_CONN, AZ_EL, AZ_URL, CONN_FIELD, USER_UI, _user_data
from test_dashboard_js_ghe import EL, EMPTY_FIELD, GHE_FIELD, UI, ghe_data, tags, texts

from agentflow import integrations, integrations_view, token_store

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

ALL = ["keychain", "file", "az_cli"]


def on(data: dict, keychain: bool | None) -> dict:
    """`data` as a server with (`True`), without (`False`) or not reporting (`None`) a keychain sends it."""
    if keychain is not None:
        data["integrations"]["keychain"] = keychain
    return data


def azure(keychain, field=CONN_FIELD, conns=(AZ_CONN,), after="node"):
    return js(USER_UI, AZ_EL + "userSettings.data = args.data; const node = recordsInput(args.field, 'f', scope); " + after,
              {"data": on(_user_data(True, conns), keychain), "field": field})


def ghe(keychain, field=GHE_FIELD, setup=""):
    return js(UI, EL + "userSettings.data = args.data; " + setup + " gheRecordsInput(args.field, 'f', scope)",
              {"data": on(ghe_data(True), keychain), "field": field})


def by_label(node, tag, label):
    (found,) = [n for n in tags(node, tag) if n["p"].get("aria-label") == label]
    return found


@pytest.mark.parametrize(("platform", "tool"), [("darwin", "security"), ("linux", "secret-tool"), ("win32", None)])
def test_the_server_says_whether_there_is_a_keychain(platform, tool):
    assert token_store.keychain_tool(platform) == tool
    switches = integrations.Switches(github=True, azure_devops=False)
    assert integrations_view.user_status(switches, None, [], None, keychain=tool is not None)["keychain"] is (tool is not None)


@pytest.mark.parametrize(("keychain", "offered"), [(None, ALL), (True, ALL), (False, ALL[1:])])
def test_azure_offers_only_the_sources_that_work(keychain, offered):
    node = azure(keychain)
    assert [o["p"]["value"] for o in tags(tags(node, "datalist")[0], "option")] == offered
    placeholder = by_label(node, "input", "Token source")["p"]["placeholder"]
    assert placeholder.startswith("keychain") is (keychain is not False)


@pytest.mark.parametrize("record", [{"url": AZ_URL, "token": "keychain"}, {"url": AZ_URL}])
def test_a_saved_azure_connection_on_the_keychain_says_it_does_not_work(record):
    """No `token` at all means `keychain`, so it gets the same line."""
    field = {**CONN_FIELD, "value": [record]}
    assert not [t for t in texts(azure(True, field)) if "no keychain" in t]
    (line,) = [t for t in texts(azure(False, field)) if "no keychain" in t]
    assert "file, az_cli or env:NAME" in line
    assert not [t for t in texts(azure(False, {**CONN_FIELD, "value": [{"url": AZ_URL, "token": "file"}]})) if "no keychain" in t]


@pytest.mark.parametrize(("keychain", "saved"), [(True, {"url": AZ_URL}), (False, {"url": AZ_URL, "token": "file"})])
def test_a_new_azure_row_never_falls_back_to_a_missing_keychain(keychain, saved):
    edits = azure(keychain, {**CONN_FIELD, "value": [], "present": False}, (), """
      node.c[node.c.length - 1].c[0].p.onclick();
      const inputs = []; const go = (n) => { if (n.tag === 'input') inputs.push(n); (n.c || []).forEach(go); }; go(node);
      const url = inputs.find((n) => n.p['aria-label'] === 'Azure DevOps URL');
      url.on.input(); const blank = [...scope.edits.values()].map((e) => e.value);
      url.value = args.data.url; url.on.input(); [blank, [...scope.edits.values()].map((e) => e.value)]"""
                  .replace("args.data.url", repr(AZ_URL)))
    blank, filled = edits
    assert not [v for v in blank if v]  # a row with nothing typed is no connection yet
    assert filled == [[saved]]


def test_ghe_offers_only_the_sources_that_work():
    new = "userSettings.openGheForm = true;"
    select = by_label(ghe(False, EMPTY_FIELD, new), "select", "Token source")
    assert [o["p"]["value"] for o in tags(select, "option")] == ["file", "env"] and select["value"] == "file"
    for keychain in (None, True):
        select = by_label(ghe(keychain, EMPTY_FIELD, new), "select", "Token source")
        assert [o["p"]["value"] for o in tags(select, "option")] == ["keychain", "file", "env"] and select["value"] == "keychain"


def test_a_saved_ghe_connection_on_the_keychain_is_shown_as_it_is():
    node = ghe(False)
    select = by_label(node, "select", "Token source")
    assert select["value"] == "keychain"  # never shown as `file`, which would hide what the user file says
    assert [o["p"]["text"] for o in tags(select, "option")] == ["keychain (not supported here)", "file", "env"]
    assert [t for t in texts(node) if "no keychain" in t and "file or env" in t]
    assert not [t for t in texts(ghe(True)) if "no keychain" in t]
