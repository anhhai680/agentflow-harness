"""The dashboard loads a repository's config again when its pack file or the user file changed (issue 190, Task 5)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from agentflow import dashboard, layers, repo_context
from test_dashboard import Dash, _serve, payload, workspace_server, ws_repo
from test_dashboard import dash as dash  # `dash` is a fixture these tests share
from test_dashboard import ws_root as ws_root  # and so is `ws_root`

LINE = "could not reload its config"


def _edit_pack(path: Path, **dashboard_keys) -> None:
    """Rewrite the pack at `path` with `dashboard_keys` under `dashboard:`, as a hand edit would."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data.setdefault("dashboard", {}).update(dashboard_keys)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _edit_user(**dashboard_keys) -> None:
    path = layers.user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"dashboard": dashboard_keys}), encoding="utf-8")


def _done_shown(dash) -> int:
    status, _, body = dash.get("/api/info")
    assert status == 200
    return payload(body)["done_shown"]


def _lines(capsys) -> list[str]:
    err = capsys.readouterr().err
    return [line for line in err.splitlines() if line.startswith("dashboard:") and LINE in line]


def _count_loads(monkeypatch) -> list[Path]:
    """Every `repo_context.load_config` call from now on, by the path it loaded."""
    calls: list[Path] = []
    real = repo_context.load_config

    def counting(path, *args, **kwargs):
        calls.append(Path(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(repo_context, "load_config", counting)
    return calls


def _recorded_rounds(monkeypatch) -> list[tuple[str, int]]:
    """Replace `dashboard._refresh` by a recorder of `(repository name, done_shown)` as the round sees them."""
    seen: list[tuple[str, int]] = []
    monkeypatch.setattr(dashboard, "_refresh", lambda snap, ctx: seen.append((ctx.name, ctx.cfg.dashboard.get("done_shown", 10))))
    return seen


# --------------------------------------------------------------------------- a single-repository server


def test_single_repo_request_keeps_cfg_while_unchanged(dash):
    assert _done_shown(dash) == 10  # the first check loads once: `single_context` sets no stamp
    kept = dash.server.cfg
    assert _done_shown(dash) == 10 and dash.get("/api/board")[0] == 200
    assert dash.server.cfg is kept


def test_single_repo_hand_edit_is_used_by_the_next_request(dash):
    assert _done_shown(dash) == 10
    _edit_pack(Path(dash.server.cfg.path), done_shown=4)
    assert _done_shown(dash) == 4
    assert dash.server.cfg.dashboard["done_shown"] == 4


def test_single_repo_hand_edit_is_used_by_the_next_round(dash, monkeypatch):
    seen = _recorded_rounds(monkeypatch)
    dashboard.refresh_once(dash.server)
    _edit_pack(Path(dash.server.cfg.path), done_shown=5)
    dashboard.refresh_once(dash.server)
    assert [shown for _, shown in seen] == [10, 5]
    assert dash.server.cfg.dashboard["done_shown"] == 5


def test_user_file_edit_is_used_by_the_next_request(dash):
    assert _done_shown(dash) == 10
    _edit_user(done_shown=6)
    assert _done_shown(dash) == 6
    _edit_user(done_shown=7)
    assert _done_shown(dash) == 7


def test_broken_edit_logs_one_line_over_requests_and_rounds(dash, capsys, monkeypatch):
    _recorded_rounds(monkeypatch)
    assert _done_shown(dash) == 10
    capsys.readouterr()
    path = Path(dash.server.cfg.path)
    good = path.read_text(encoding="utf-8")
    kept = dash.server.cfg
    path.write_text(good + "\n{unclosed\n", encoding="utf-8")
    assert [_done_shown(dash) for _ in range(3)] == [10, 10, 10]  # the usual status and the kept config
    dashboard.refresh_once(dash.server)
    dashboard.refresh_once(dash.server)
    lines = _lines(capsys)
    assert len(lines) == 1 and lines[0].startswith(f"dashboard: {dash.server.default_context().name}: {LINE}: ")
    assert dash.server.cfg is kept

    path.write_text(good + "\n[also unclosed\n", encoding="utf-8")  # a different broken edit
    assert _done_shown(dash) == 10
    assert len(_lines(capsys)) == 1

    path.write_text(good, encoding="utf-8")  # mended
    _edit_pack(path, done_shown=3)
    assert _done_shown(dash) == 3
    assert _lines(capsys) == []


def test_settings_save_sets_the_stamp_so_the_next_request_loads_nothing(dash, monkeypatch):
    data = payload(dash.get("/api/config")[2])
    change = {"base_sha256": data["sha256"], "changes": [{"key": ["dashboard", "show_done_days"], "value": 3}]}
    status, _, _ = dash.post("/api/config/save", change)
    assert status == 200
    calls = _count_loads(monkeypatch)
    assert dash.get("/api/info")[0] == 200 and dash.get("/api/board")[0] == 200
    assert calls == []
    _edit_pack(Path(dash.server.cfg.path), done_shown=2)
    assert _done_shown(dash) == 2 and len(calls) == 1  # the counter works


def test_refused_and_user_routes_load_nothing(dash, monkeypatch):
    assert _done_shown(dash) == 10
    _edit_pack(Path(dash.server.cfg.path), done_shown=4)
    calls = _count_loads(monkeypatch)
    assert dash.get("/api/repos/no-such-repo/info")[0] == 404
    assert dash.get(dashboard.USER_ROUTES[0])[0] == 200
    assert dash.get("/api/info", token=None)[0] == 403
    assert calls == []
    assert _done_shown(dash) == 4 and len(calls) == 1


# --------------------------------------------------------------------------- a workspace server


@pytest.fixture
def two(ws_root):
    """A serving workspace server over `a` and `b`, each with the sparse pack."""
    ws_repo(ws_root, "b")
    server = workspace_server()
    thread = _serve(server)
    yield Dash(server, server.server_address[1], None), ws_root
    server.close()
    thread.join(timeout=5)


def _shown(server) -> dict[str, int]:
    return {ctx.name: ctx.cfg.dashboard["done_shown"] for ctx in server.repos.values()}


def test_workspace_route_and_rounds_reload_each_repository(two, monkeypatch):
    dash, root = two
    assert dash.get("/api/inbox")[0] == 200
    for name in ("a", "b"):
        _edit_pack(root / name / ".agentflow" / "config.yaml", done_shown=4)
    assert dash.get("/api/inbox")[0] == 200  # several repositories: a workspace route
    assert _shown(dash.server) == {"a": 4, "b": 4}

    seen = _recorded_rounds(monkeypatch)
    for name in ("a", "b"):
        _edit_pack(root / name / ".agentflow" / "config.yaml", done_shown=5)
    dashboard.refresh_round(dash.server)
    assert sorted(seen) == [("a", 5), ("b", 5)]


def test_workspace_user_file_breakage_logs_once_per_repository(two, capsys):
    dash, _ = two
    assert dash.get("/api/inbox")[0] == 200
    kept = {ctx.name: ctx.cfg for ctx in dash.server.repos.values()}
    capsys.readouterr()
    user = layers.user_config_path()
    good = user.read_text(encoding="utf-8")
    user.write_text("dashboard: [broken\n", encoding="utf-8")
    assert dash.get("/api/inbox")[0] == 200 and dash.get("/api/inbox")[0] == 200
    lines = _lines(capsys)
    assert sorted(line.split(":")[1].strip() for line in lines) == ["a", "b"]
    assert all(ctx.state == "live" and ctx.cfg is kept[ctx.name] for ctx in dash.server.repos.values())

    user.write_text(good + yaml.safe_dump({"dashboard": {"done_shown": 8}}), encoding="utf-8")
    assert dash.get("/api/inbox")[0] == 200
    assert _shown(dash.server) == {"a": 8, "b": 8}
    assert _lines(capsys) == []

