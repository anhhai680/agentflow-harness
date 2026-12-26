"""The local dashboard: a stdlib HTTP server for `dashboard.html`, a JSON API over the runs, Server-Sent
Events for live updates, and the human actions.

Routes:
- `GET /` (exactly `/`) is the page shell: it holds no run data, so it needs no token. `agentflow dashboard`
  prints `http://127.0.0.1:<port>/#token=<token>`; the fragment never reaches the server or its log, and
  the page keeps the token in `sessionStorage`, so a reload works. Every other route needs the token.
- `GET /ui/<name>.js`, the page's scripts, from a fixed list; they hold no run data, so they need no token.
- `GET /api/info` (the harness name, the engine version the page shows in its header, the `graph` flags and
  `integrations`, `{github, azure_devops}`: the user file's switches read for that request),
  `GET /api/graph` (a diagram of the knowledge graph: `?view=repos|module|flow|trace|neighbours`, `&target=`, `&depth=`,
  `&max=`; `graph_view.py`), `GET /api/graph/node?id=` (the details panel's model of one store node),
  `GET /api/graph/card` (the repository's card), `GET /api/graph/choices?list=repos|dirs|entries|targets[&repo=]` (what the
  Graph tab's pickers offer) and `GET /api/runs/<id>/trace` (the trace of the run's backlog item, no parameters),
  `GET /api/board` (every lane, or `?lane=<name>`; `parked` is the repository's parked line or null, and with GitHub
  off no issue or Dependabot card and no note about them), `GET /api/workflow`, `GET /api/agents`,
  `GET /api/runs/<id>` (the run's facts, steps, actions, stage rail, time and cost; `?raw=1` adds its whole `state.json`), `GET /api/scorecard` (the Metrics tab's scorecard), `GET /api/metrics` (time and cost over
  the runs started in `?from=YYYY-MM-DD&to=YYYY-MM-DD`, this month by default, or `?all=1`; `&lane=<name>`
  narrows it; a bad date is a 400); `GET /api/lessons` (every lesson with its evidence and its target signal before
  and after the runs that carried it); `GET /api/events` (SSE: every run's new events, runs created
  later included; with `?quiet=1` each `agent_turn` becomes an `agent_activity` message, at most one every
  `QUIET_EVERY_S` per run session, and a newer one replaces a waiting one, so the last turn is never lost). It
  carries the default repository's runs alone, untagged; `/api/repos/<id>/events` carries that repository's, and
  `/api/events?all=1` (exactly one `all`, valued `1`, on this path only) every live and missing repository's, each
  message with its `repo` id; a repository that joins an open stream starts at its logs' current end.
- `GET /api/inbox` (each decision waiting on a person, titled, with its context, blast radius and allowed actions; the
  held and stalled runs to watch; the decisions of the last 30 minutes). A query parameter is ignored. On a server
  that holds several repositories (`several`), `/api/inbox` and `/api/agents` are workspace routes: they merge every
  usable repository's view (`workspace_view`: each row has its `repo`, a repository that fails is a line of `errors`,
  and the others still answer) and need no default repository; `/api/repos/<id>/inbox` and `/agents` then tag their
  rows with `repo` too. With one repository both stay as they were, untagged.
- `GET /api/runs/<id>/artifacts`, `/artifact?path=&sha=` (`sha` a revision of `path` or `head`),
  `/artifact/diff?path=&from=&to=` and `/findings`: the run's spec, plan and other committed files, read from git
  and capped at `dashboard.artifact_max_kb`; a path outside the run's artifact list is a 404.
- `GET /api/runs/<id>/plan` (the plan's tasks with status, attempts, review, cost and blast radius),
  `/files[?name=]` (the run's documents, from a fixed list of names) and `/changes[?path=]` (the branch's own
  changes since it left the base, and one file's diff); a name or path outside what the server listed is a 404.
- `GET /api/runs/<id>/events?before=&kinds=&limit=&turns=` (the run's whole log as sentences, newest first, by kind, in
  pages by `seq`; `limit` is 1 to 500, 200 by default; a bad or doubled parameter is a 400 naming it).
- `POST /api/runs/<id>/{approve,reject,answer,pause,resume,done,cancel,retry}` with a JSON body. Each action
  calls the same function as the CLI with `by="dashboard"`; reject, a complete answer, resume, done, retry and
  an approval inside a phase then start `flow.py resume <id>` detached (D13), unless a runner already holds
  the run's lock. A phase approval starts nothing: the phase rests as ready until a human continues it
  (`resume`) or marks it done (`done`, which ends in the draft pull request) (D16).
  An approve body may carry `viewed: [{path, sha}]`, the revisions the page showed, recorded on `phase_approved` with `produced`, the newest revision of each artifact the phase made.
  An approve body may carry `constraint: true` (a boolean, else 400): the person lifts a constraint gate (`hitl.approve(constraint=True)`), judged against the run's own trusted config, not the dashboard's.
  An action the run is not in a state for (a second approve, a live runner; all but pause and cancel on unaccepted commits, `accept.py`) answers 409 with the reason.
- `GET /api/runs/<id>/sessions` (every agent session of the run) and `/sessions/<s…>/transcript?after=<byte>` (its
  transcript as turns, in whole-line pages of at most `dashboard.artifact_max_kb`).
- `POST /api/backlog` (add a card: `lane`, `fields`, `after`, `to_phase`), `POST /api/backlog/start` (`module` or
  `item`: `card:<id>`, `module:<id>`, a synced `issue:<number>` or a Dependabot `alert:<number>`; `confirm: true`
  starts a backlog-file item whose status is `backlog`, which is refused with 409 without it; a parked repository, or
  a pair this release does not run yet, is 409 `{error: <the line>}` first: `pipeline.start_refusal`) and
  `POST /api/backlog/remove` (`item`, a card only: a synced issue leaves Backlog when it is closed or loses its label,
  an alert group when Dependabot closes it). A start re-checks that the card is not blocked and has no
  duplicate (409 with the reason otherwise), answers 202 at once and runs the slow part (`flow.py run --detach`)
  on a worker thread, one start at a time. Nothing starts by itself: only these calls start work.
- `POST /api/backlog/file` (a `backlog` pack: `op` `add` with `item`, `edit` with `id` and `fields`, `move` with
  `id` and `direction`, or `add_issue` with `number`, a synced module-lane issue's number: the server appends the
  item `issue-<number>` from its cache, and the page sends nothing else, and is 404 with GitHub off; and always
  `sha256`, the board's
  `backlog_sha256`) edits `backlog.yml` in the working tree and
  never commits. It answers 200 `{ok, sha256, notes}` (the file's new sha, and the lines about the claim of a `done`
  item an edit reopened), 409 when the file changed since the page read it or a `done`/`dropped` status meets a
  live run, and 400 for a bad key, value or edit.
- `GET /api/config` (the Settings page: the config's text, hash and form fields), `POST /api/config/preview` and
  `POST /api/config/save` with `base_sha256` and either `changes` (the form) or `text` (the YAML tab); see
  `config_edit`. A save is refused unless the new config validates, leaves the protected settings as they are and
  starts from the file's current hash (409 otherwise). After a save the dashboard serves the new config at once,
  and a live runner on the pack config picks it up when its next phase starts.
- `GET /api/user-config` (Your settings: the user file's path, hash and allow-listed fields, `config_edit.
  user_form_fields`, plus `rescans`, whether a workspace change takes effect at once, and `repos`, each workspace
  repository's `{id, name, path, saved}` with `path` written as the user file writes it, and `integrations`, the
  switches, the `gh` sign-in state (only with GitHub on) and each Azure DevOps connection's facts from
  `integrations.log`: `integrations_view.user_status`), `POST /api/user-config/preview`
  (which also answers `repos_added` and `repos_dropped`, the repositories a `workspace` scan key adds and drops)
  and `POST /api/user-config/save` with `base_sha256` and `changes` (form changes only: a body with `text` is a 400),
  and `GET /api/user-config/folders?path=~/...[&stat=1][&depth=N]` (the folder picker: the folders of one folder
  under the home directory, or with `stat=1` that folder's marks and repository count; see `folders`).
  They need no repository and are 404 under `/api/repos/<id>/`. The file written is always
  `layers.user_config_path()`, never a request value, and the check runs against every live repository's pack
  (`config_edit.propose_user`: it must load there, and pass `validate` wherever it passed), so an edit that breaks
  one is a 400 naming it; 409 when the file changed since the page read it. A save answers
  `{ok, sha256, restart, rescanned}`: every live repository's config is loaded again
  (`DashboardServer.user_saved`), a workspace dashboard rescans at once on a `workspace.roots`, `repos`, `exclude`
  or `depth` change, or when the user file did not load or a repository was in `error` before the save (the save may have
  mended either), and `restart`
  lists what needs a restart (`dashboard.port`, and those four `workspace` keys on a server that does not rescan;
  `workspace.max_active_runs`, `workspace.digest`, `workspace.graph`, `workspace.graph_refresh` and
  `workspace.default` are read per use and need neither).
- `POST /api/user-config/default` with `{repo}`: the repository dropdown's "Set as default". `repo` is an id the
  server's map holds as a usable repository (else 404 or 409), or null to clear; the server writes that context's
  own checkout path (`~/` when under the home directory) as `workspace.default` through the same check and save as
  `/api/user-config/save`, from the file's current hash (409 when it changes meanwhile), and answers the same.
- `POST /api/user-config/azure/test|token|remove` (Azure DevOps connections, issue-156 C7; `integrations_view`): POST
  only, 404 `not found` with Azure DevOps off (the switch is read per request, before the body), a body of at most
  4096 bytes (a fixed 400 text that echoes no value). `test` probes `connectionData` and the scopes with a pasted PAT
  or the stored token, `token` stores a pasted PAT only after the probes pass, and `remove` takes the connection out of
  the user file through the same save as above (409 on a stale hash, nothing forgotten) and then forgets its token.
  No answer or log line holds a token, its length or a prefix, and a request body is never logged.
- `POST /api/user-config/ghe/test|token|remove` (GitHub Enterprise connections, github-enterprise-e4 C11;
  `integrations_view`): the same shape with a `hostname` and `organization` for the connection, but they answer with the
  switch on or off (it is read per request and passed on). `test` with the switch off needs a pasted token and reads no
  stored source; `remove` with the switch on keeps the last connection (409).
- `GET /api/repos`: every repository the server holds (`repo_context.repos_view`, from one snapshot: its id, name,
  state, counts and load error, `parked` (the line that says why a run cannot start, or null) and `hosts` (its forge
  and tracker, null unless live), the skipped settings entries, the default's id, and `preferred`: the id the user's
  `workspace.default` names, or null), with no checkout path in it.
  The counts are cached for `repo_context.COUNTS_TTL_S` seconds per context object (`DashboardServer.counts`).
- `/api/repos/<id>/<rest>` (GET and POST) is the legacy `/api/<rest>` served for the repository `<id>`: the id is
  percent-decoded and looked up in the server's own map, never joined to a path; one the map does not hold (or an
  empty one, or one of over `REPO_ID_MAX` characters) is 404 `no such repository` and reads no file, and a `<rest>`
  of `repos` or `repos/…` is 404.
- Every other route but `/api/info` reads one repository, the server's default (`DashboardServer.default_context`):
  with none it answers 404 `no repository`. A repository that is not live, or whose pack names another runs directory
  than it was loaded with, answers 409 with the reason, on the legacy routes and under its prefix alike.
  `/api/events?all=1` needs no default either (and neither do `/api/inbox` and `/api/agents` with several
  repositories): they answer while the default is not live, or gone, and with no repository at all for the stream.
  `/api/info` (and `/api/repos/<id>/info`) answers from the user settings when there is no config.

In the background, `serve` (one repository) and `serve_workspace` (the user's workspace) send due reminders, recheck
environment stops and refresh Backlog in each usable repository in turn, one at a time, every minute; a failure in one
is logged with its name (when there are several) and never stops another's. A workspace dashboard also rescans every
`RESCAN_EVERY_S` (`DashboardServer.rescan`): it reads the user file again and publishes the next snapshot in one
assignment. Interrupted card starts are settled once, at start-up, in the repositories usable then.

It can approve checkpoints and start agents, so it is locked down:
- it binds `127.0.0.1` only, and every request but the data-free shell needs the random token printed at
  start (the `X-Agentflow-Token` header, or `?token=`, which the event stream uses because `EventSource`
  cannot set headers; compared in constant time);
  anything else gets an empty 403;
- the `Host` header must be `127.0.0.1:<port>` or `localhost:<port>` (DNS rebinding), and an `Origin`,
  when sent, must be the dashboard's own;
- POST bodies are `application/json` objects of at most 64 KB (the config routes: the config's size limit plus
  64 KB); run ids must have the run-id shape and name
  an existing run directory, and files are read only through the run's own paths, size-capped;
- every response is `no-store`, `nosniff`, `no-referrer`, not frameable, with a strict CSP (the page's
  scripts and style carry a fresh nonce); JSON escapes `<`, `>` and `&`, and the page renders all run text
  with `textContent`;
- the terminal log names each refused request's status and, when it has one, its `error` text on one line,
  cut to `LOG_REASON_MAX` characters; the token never appears in it.
"""

from __future__ import annotations

import getpass
import hmac
import json
import math
import re
import secrets
import sys
import threading
import time
import traceback
from collections.abc import Callable, Collection
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from agentflow import (
    accept, activity,
    backlog,
    backlog_file,
    config_edit,
    dashboard_power, dashboard_profile, doctor,
    folders,
    graph_view,
    hitl,
    integrations,
    integrations_run,
    integrations_view,
    layers,
    module_queue,
    pack,
    pipeline,
    preflight,
    repo_context,
    repo_set,
    reverts_run, token_store,
    worktree_cleanup_run,
)
from agentflow.artifacts import (
    SHA,
    NotFound,
    artifact_diff,
    artifact_max_bytes,
    change_diff,
    read_artifact,
    run_artifacts,
    run_changes,
    run_findings,
)
from agentflow.config import Config, ConfigError, _finite, for_lane
from agentflow.events import EventError, lock_state
from agentflow.inbox_view import inbox_view
from agentflow.plan_view import run_plan
from agentflow.repo_context import CountCache, RepoContext, usable
from agentflow.repo_set import Skipped
from agentflow.run_control import ControlError, cancel, mark_done, pause, resume, retry, spawn_resume
from agentflow.run_files import list_files, read_file
from agentflow.scorecard import scorecard_view
from agentflow.sessions import run_sessions
from agentflow.state import TERMINAL, Run, runs_root, speculating
from agentflow.transcripts import transcript_page
from agentflow.views import agents_view, board, lessons_view, metrics_view, run_detail, workflow_view
from agentflow.workspace_view import merged_agents, merged_inbox, tagged_agents, tagged_inbox

PAGE = Path(__file__).resolve().with_name("dashboard.html")
UI_DIR = Path(__file__).resolve().with_name("dashboard_ui")
# in load order: core.js first (the token, `$`, `el`, `api`), main.js last (the boot)
UI_SCRIPTS = ("core.js", "repos.js", "dialogs.js", "markdown.js", "board.js", "drawer.js", "run.js", "artifact.js", "plan.js", "files.js",
              "sessions.js", "inbox.js", "activity.js", "workflow.js", "agents.js", "tokens.js", "metrics.js", "lessons.js", "graph_map.js", "graph.js", "folder_picker.js", "settings.js",
              "user_settings.js", "ghe_settings.js", "settings_rows.js", "settings_page.js", "main.js")
UI_ROUTE = re.compile(r"^/ui/([a-z_]+\.js)$")
MAX_BODY = 64 * 1024
DEFAULT_DONE_SHOWN = 10  # how many Done cards the Board draws before "Show all"
DEFAULT_BOARD_REFRESH_S = 2.0  # the most often the page refetches the Board while events arrive
LOG_REASON_MAX = 200  # the characters of a refused request's `error` its log line keeps
MIN_TOKEN_CHARS = 22  # 128 bits of token_urlsafe
RUN_ID = re.compile(r"^[0-9]{8}-[0-9]{4}-[a-z0-9]+(?:-[a-z0-9]+)*$")
RUN_ID_MAX = 120
RUN_ROUTE = re.compile(r"^/api/runs/([^/]+)$")
ARTIFACT_ROUTE = re.compile(r"^/api/runs/([^/]+)/(artifacts|artifact|artifact/diff|findings|plan|files|changes|sessions|events|trace)$")
TRANSCRIPT_ROUTE = re.compile(r"^/api/runs/([^/]+)/sessions/([^/]+)/transcript$")
CURSOR = re.compile(r"[0-9]{1,15}")
EVENTS_LIMIT_DEFAULT = 200
EVENTS_LIMIT_MAX = 500
ACTION_ROUTE = re.compile(r"^/api/runs/([^/]+)/([a-z]+)$")
REPOS_ROUTE = re.compile(r"^/api/repos/([^/]*)/(.+)$")  # one repository's copy of a legacy route: `/api/<rest>`
REPO_ID_MAX = 512  # a decoded repository id: a 255-byte folder name, `-` and 8 hex digits, with room to spare
TEXT_MAX = backlog.TEXT_MAX
GRAPH_ROUTES = {"/api/graph/node": graph_view.node, "/api/graph/card": graph_view.card,
                "/api/graph/choices": graph_view.choices}  # each answers `(repo, cfg, query) -> (status, body)`
BACKLOG_ROUTES = ("/api/backlog","/api/backlog/start", "/api/backlog/remove", "/api/backlog/file")
FILE_OPS = {"add": ("item",), "edit": ("id", "fields"), "move": ("id", "direction"), "add_issue": ("number",)}  # each op's keys, with sha256
CONFIG_ROUTES = ("/api/config/preview", "/api/config/save")
CONFIG_MAX_BODY = config_edit.MAX_TEXT + 64 * 1024  # the YAML tab sends the whole file
USER_ROUTES = ("/api/user-config", "/api/user-config/preview", "/api/user-config/save",  # Your settings: no repository
               "/api/user-config/default", "/api/user-config/folders",
               "/api/user-config/azure/test", "/api/user-config/azure/token", "/api/user-config/azure/remove",
               "/api/user-config/ghe/test", "/api/user-config/ghe/token", "/api/user-config/ghe/remove")
USER_FOLDERS = "/api/user-config/folders"  # GET only: the folder picker's listing of the home folder
AZURE_ROUTES = ("/api/user-config/azure/test", "/api/user-config/azure/token",
                "/api/user-config/azure/remove")  # POST only, and 404 with Azure DevOps off (the switch is read per request)
GHE_ROUTES = USER_ROUTES[-3:]  # POST only, and they answer with GitHub Enterprise on or off (the switch is read per request)
RESTART_KEYS = ("dashboard.port",)  # a user-file key the running server reads only at start-up
# the user-file keys that change which repositories the workspace holds: a save of one rescans, or needs a restart
WORKSPACE_LIST_KEYS = frozenset(f"workspace.{k}" for k in layers.WORKSPACE_SCAN)
BACKLOG_LOG = "backlog"  # the `run_id` the live stream gives backlog events
REFRESH_EVERY_S = 60.0
SSE_POLL_S = 0.25
SSE_PING_S = 15.0
QUIET_EVERY_S = 2.0  # the least gap between two `agent_activity` messages of one session on a quiet stream
QUIET_FORGET_S = 300.0  # a session's last send is forgotten after this long, so a long stream keeps no history
REMIND_EVERY_S = 60.0
RESCAN_EVERY_S = 60.0  # how often a workspace dashboard reads the user file again and rescans its repositories
BY = "dashboard"
API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
PAGE_CSP = ("default-src 'none'; script-src 'nonce-{n}'; style-src 'nonce-{n}'; connect-src 'self'; img-src data:; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")

__all__ = ["DashboardServer", "Snapshot", "choose_default", "dashboard_url", "info_numbers", "make_server",
           "make_workspace_server", "port_of", "prepare", "refresh_once", "serve", "serve_workspace"]


def dashboard_url(port: int, token: str) -> str:
    """The URL `agentflow dashboard` prints: the token rides in the fragment, which browsers never send."""
    return f"http://127.0.0.1:{port}/#token={token}"


class BadRequest(Exception):
    """A request body that does not have the shape the action needs."""


def _json_bytes(data: Any) -> bytes:
    text = json.dumps(data, ensure_ascii=False, default=str)
    # a lone surrogate (a file name that was not UTF-8) becomes `?` rather than failing the whole answer
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026").encode("utf-8", errors="replace")


def _text(body: dict, name: str, required: bool = False) -> str | None:
    value = body.get(name)
    if value is None and not required:
        return None
    if not isinstance(value, str) or len(value) > TEXT_MAX:
        raise BadRequest(f"{name} must be text of at most {TEXT_MAX} characters")
    return value


def _file_edit(cfg: Config, repo: Path, body: dict) -> tuple[str, list[str]]:
    """`POST /api/backlog/file`: one page edit of the backlog file in the working tree; the file's new sha-256 and the
    lines to show (`notes`: what happened to the claim of a `done` item that was reopened).
    `BadRequest` for a body that is not one op with exactly its keys; the rest is `backlog`'s to check."""
    op = body.get("op")
    if not isinstance(op, str) or op not in FILE_OPS:
        raise BadRequest(f"op must be one of {', '.join(FILE_OPS)}")
    wanted = {"op", "sha256", *FILE_OPS[op]}
    stray = sorted(str(k) for k in body if k not in wanted)
    missing = sorted(k for k in wanted if k not in body)
    if stray or missing:
        raise BadRequest(f"{op} takes {', '.join(sorted(wanted))}" + (f", not {', '.join(stray)}" if stray else ""))
    sha = body["sha256"]
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise BadRequest("sha256 must be the backlog_sha256 the board sent")
    if op == "add":
        return backlog.add_file_item(cfg, repo, body["item"], sha), []
    if op == "add_issue":
        return backlog.add_issue_item(cfg, repo, _text(body, "number", required=True) or "", sha), []
    item_id = _text(body, "id", required=True) or ""
    if op == "edit":
        return backlog.edit_item(cfg, repo, item_id, body["fields"], sha)
    direction = body["direction"]
    if direction not in ("up", "down"):
        raise BadRequest("direction must be up or down")
    return backlog.move(cfg, repo, item_id, direction, sha), []


# --------------------------------------------------------------------------- actions


def _default_target(run: Run) -> str:
    waiting = run.state["waiting"]
    if waiting is None:
        raise hitl.NotWaiting(f"{run.id} is not awaiting approval of anything")
    return waiting["phase"] if waiting["kind"] == "phase_approval" else waiting["key"]


def _rests(run: Run, cfg: Config) -> bool:
    """Whether an approval rests the card on the board: only when a human decides on the next phase with work
    for this lane anyway, or none is left. Otherwise the run simply goes on, because nothing there waits for you."""
    waiting = run.state["waiting"] or {}
    if waiting.get("kind") != "phase_approval":
        return True  # `hold` means nothing for an inner stop
    names = list(cfg.phases)
    lane = run.state.get("pipeline")
    following = [cfg.phases[name] for name in names[names.index(waiting["phase"]) + 1 :]
                 if for_lane(cfg.phases[name].steps, lane)]
    record = speculating(run.state)
    if following and record is not None and record["phase"] == following[0].name:
        return False  # the runner is already walking that phase behind this approval: it goes on with it
    return not following or following[0].needs_approval


VIEWED_MAX = 100
VIEWED_PATH_MAX = 1024


def _viewed(body: dict) -> list[dict] | None:
    """The optional `viewed: [{path, sha}]` of an approval: informational, so only its shape is checked."""
    viewed = body.get("viewed")
    if viewed is None:
        return None
    if (not isinstance(viewed, list) or len(viewed) > VIEWED_MAX
            or not all(isinstance(v, dict) and set(v) == {"path", "sha"} and isinstance(v["path"], str)
                       and 1 <= len(v["path"]) <= VIEWED_PATH_MAX and isinstance(v["sha"], str)
                       and SHA.match(v["sha"]) for v in viewed)):
        raise BadRequest("viewed must be a list of {path, sha}")
    return viewed


def _produced(run: Run, repo: Path, target: str) -> list[dict] | None:
    """What the phase `target` names produced, as `[{path, sha}]` of each artifact's newest revision, when the run
    waits on that phase's approval. None for any other approval, or when the artifacts cannot be listed."""
    waiting = run.state["waiting"] or {}
    if waiting.get("kind") != "phase_approval" or target not in (waiting.get("phase"), waiting.get("key")):
        return None
    try:
        listing = run_artifacts(run, repo)
    except NotFound:
        return None
    return [{"path": a["path"], "sha": a["revisions"][-1]["sha"]}
            for a in listing if a["phase"] == waiting["phase"] and a.get("revisions")]


def _approve(run: Run, body: dict, cfg: Config, repo: Path | None = None) -> tuple[dict, bool]:
    viewed = _viewed(body)
    budget = body.get("budget")
    if budget is not None and (isinstance(budget, bool) or not isinstance(budget, (int, float))
                               or not math.isfinite(budget)):
        raise BadRequest("budget must be a finite number")
    constraint = body.get("constraint", False)
    if not isinstance(constraint, bool):
        raise BadRequest("constraint must be true or false")
    target = _text(body, "target") or _default_target(run)
    # `cfg=None`: a constraint approval reads the gates from the config the run continues with (its trusted one, as the
    # CLI's does), not the dashboard's, so it cannot be accepted here and never written by a runner on another config.
    try:
        # A constraint approval is written into the override commit's trailer, which names the human (spec §4.1.6): the
        # same default identity as the CLI's (`getpass.getuser()`; the dashboard is a token-guarded localhost tool run
        # by that user). Every other dashboard action is recorded as the dashboard's.
        by = getpass.getuser() if constraint else BY
        rested = hitl.approve(run, target, by, budget=budget, hold=_rests(run, cfg), note=_text(body, "note"),
                              budget_step=cfg.defaults.run_budget_usd, viewed=viewed,
                              produced=_produced(run, repo, target) if repo is not None else None,
                              constraint=constraint)
    except ConfigError as exc:  # the run's own config could not be loaded or is not trusted (constraint only)
        raise hitl.NotWaiting(str(exc)) from exc
    return {}, not rested


def _reject(run: Run, body: dict) -> tuple[dict, bool]:
    note = _text(body, "note", required=True) or ""
    hitl.reject(run, _text(body, "target") or _default_target(run), BY, note)
    return {}, run.refresh()["status"] not in TERMINAL  # a rejected pr_sync record ended: nothing to go on with


def _answer(run: Run, body: dict) -> tuple[dict, bool]:
    answers = body.get("answers")
    if not isinstance(answers, dict) or not all(isinstance(k, str) and isinstance(v, str) and len(v) <= TEXT_MAX
                                                for k, v in answers.items()):
        raise BadRequest("answers must be an object of question id to answer text")
    record = body.get("record", False)
    if not isinstance(record, bool):
        raise BadRequest("record must be true or false")
    key = _text(body, "key")
    if key is None:
        item = hitl.pending_item(run)
        if item is None:
            raise hitl.NotWaiting(f"{run.id} is not waiting for answers")
        key = item["key"]
    complete = hitl.answer(run, key, answers, BY, record=record)
    pending = [] if complete else [q for q, text in hitl.parse_answers(run.inbox_path(key)).items() if not text]
    return {"complete": complete, "pending": pending}, complete


def _pause(run: Run, body: dict) -> tuple[dict, bool]:
    pause(run, BY)
    return {}, False


def _resume(run: Run, body: dict) -> tuple[dict, bool]:
    resume(run, BY)
    return {}, True


def _done(run: Run, body: dict) -> tuple[dict, bool]:
    mark_done(run, BY)
    return {}, True


def _cancel(run: Run, body: dict) -> tuple[dict, bool]:
    return {"killed": cancel(run, BY)}, False


def _retry(run: Run, body: dict) -> tuple[dict, bool]:
    return {"key": retry(run, _text(body, "key"), BY)}, True


ACTIONS: dict[str, Callable[[Run, dict], tuple[dict, bool]]] = {
    "reject": _reject, "answer": _answer, "pause": _pause,
    "resume": _resume, "done": _done, "cancel": _cancel, "retry": _retry,
}
CONFLICTS = (hitl.NotWaiting, ControlError, EventError)


# --------------------------------------------------------------------------- server


@dataclass(frozen=True)
class Snapshot:
    """What the server serves, replaced whole in one assignment: a request reads `server.snap` once and uses only
    that, so it never sees half of a rescan."""

    repos: dict[str, RepoContext]  # never mutated after the snapshot is published
    default: str | None
    skipped: tuple[Skipped, ...]
    user: layers.UserSettings
    user_error: str | None


def choose_default(repos: dict[str, RepoContext], prefer: str | None, current: str | None) -> str | None:
    """The default repository's id. Sticky: `current`, once there is one, whatever its state or whether `repos`
    still holds it (the page names no repository, so a silent switch would send an action meant for one repository
    to another). Else `prefer` when it is usable, else the first usable context, else None."""
    if current is not None:
        return current
    if prefer is not None and prefer in repos and usable(repos[prefer]):
        return prefer
    return next((key for key, ctx in repos.items() if usable(ctx)), None)


def info_numbers(dashboard: dict) -> tuple[float, int]:
    """`/api/info`'s `(board_refresh_s, done_shown)` from a `dashboard` block; a value that is absent or out of
    range (a hand-edited file) becomes its default, so it never reaches the page. Never raises."""
    settings = dashboard if isinstance(dashboard, dict) else {}
    refresh = settings.get("board_refresh_s", DEFAULT_BOARD_REFRESH_S)
    if not _finite(refresh) or not 0.5 <= refresh <= 60:
        refresh = DEFAULT_BOARD_REFRESH_S
    shown = settings.get("done_shown", DEFAULT_DONE_SHOWN)
    if not isinstance(shown, int) or isinstance(shown, bool) or not 1 <= shown <= 1000:
        shown = DEFAULT_DONE_SHOWN
    return float(refresh), shown


def port_of(dashboard: dict) -> int:
    """The port a `dashboard` block (the user settings') names, for the CLI to bind: a whole number from 0 (a free
    one) to 65535. Anything else, an absent port included, is a `ValueError` naming `dashboard.port`."""
    port = dashboard.get("port") if isinstance(dashboard, dict) else None
    if not isinstance(port, int) or isinstance(port, bool) or not 0 <= port <= 65535:
        raise ValueError(f"dashboard.port must be a whole number from 0 to 65535 (0 picks a free one), not {port!r}")
    return port


NOT_LIVE = {"not_set_up": "it is not set up (it has no .agentflow/config.yaml)", "missing": "it has left the workspace",
            "error": "its pack could not be loaded"}


def refusal(ctx: RepoContext | None) -> tuple[int, str] | None:
    """Why a route that needs a repository can't use `ctx`, as `(status, error)`, or None when it can: 404 with no
    repository, 409 when it is not live, and 409 when its pack names another runs directory than it was built
    with (a rescan rebuilds it)."""
    if ctx is None:
        return 404, "no repository"
    name = doctor.printable(ctx.name)
    if ctx.state != "live":
        return 409, f"{name} is not live: {doctor.printable(ctx.error or NOT_LIVE.get(ctx.state, ctx.state))}"
    if not usable(ctx):
        return 409, f"{name}: its state directory changed; waiting for the next rescan"
    return None


def several(snap: Snapshot) -> bool:
    """Whether `snap` holds more than one repository, whatever their states: then the legacy Inbox, Agents and
    stream views are merged and tagged. The page tests the same thing on `/api/repos`'s list."""
    return len(snap.repos) > 1


def workspace_route(path: str, query: dict, snap: Snapshot) -> bool:
    """Whether the unprefixed `path` answers for every repository, so it needs no default: the merged stream
    (`/api/events?all=1`, exactly one `all`, valued `1`), and the legacy Inbox and Agents while `snap` holds several."""
    if path == "/api/events":
        return query.get("all") == ["1"]
    return path in ("/api/inbox", "/api/agents") and several(snap)


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], contexts: list[RepoContext], token: str,
                 spawn: Callable[[Run], object], spawn_run: Callable[..., str] | None = None, *,
                 user: layers.UserSettings, prefer: str | None = None, user_error: str | None = None,
                 skipped: tuple[Skipped, ...] = (), workspace: bool = False) -> None:
        super().__init__(address, _Handler)
        repos = {ctx.id: ctx for ctx in contexts}
        self.prefer = prefer
        self.workspace = workspace  # serving the user's workspace, not the one repository it was started in
        self.snap = Snapshot(repos, choose_default(repos, prefer, None), tuple(skipped), user, user_error)
        # held by `rescan` from reading `snap` to publishing the next one, and by a Settings save's reload-and-store,
        # so neither is lost to the other; never taken by a request for anything else
        self._scan_lock = threading.Lock()
        self.counts = CountCache()  # what `/api/repos` reads, so a page that polls it does not recount every run
        self.token = token
        self.spawn = spawn
        self.spawn_run = spawn_run or module_queue.spawn_run
        self.starts: list[threading.Thread] = []
        self.stopping, self.battery = threading.Event(), dashboard_power.BatteryFlag()  # the flag reads nothing until `_bring_up`
        port = self.server_address[1]
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.origins = {f"http://{host}" for host in self.hosts}

    # -- the current snapshot, read-only
    @property
    def repos(self) -> dict[str, RepoContext]:
        return self.snap.repos

    @property
    def default(self) -> str | None:
        return self.snap.default

    @property
    def skipped(self) -> tuple[Skipped, ...]:
        return self.snap.skipped

    @property
    def user(self) -> layers.UserSettings:
        return self.snap.user

    @property
    def user_error(self) -> str | None:
        return self.snap.user_error

    def default_context(self, snap: Snapshot | None = None) -> RepoContext | None:
        """The default repository's context in `snap` (the current snapshot by default), whatever its state; None
        when there is no default or it has left the map."""
        snap = snap or self.snap
        return snap.repos.get(snap.default) if snap.default is not None else None

    def live_contexts(self, snap: Snapshot | None = None) -> list[RepoContext]:
        """The contexts a request or a background pass may use (`repo_context.usable`), in map order."""
        return [ctx for ctx in (snap or self.snap).repos.values() if usable(ctx)]

    def fresh(self, ctx: RepoContext) -> None:
        """Load `ctx`'s config again when its pack file or the user file changed since it was loaded
        (`repo_context.reload_changed`), under `_scan_lock`; the new config lands on the snapshot's own context for
        the repository too. A load that fails keeps the old config and logs one line per changed file. Never
        raises."""
        try:
            reason = repo_context.reload_changed(ctx, self._scan_lock, lambda: self.snap.repos.get(ctx.id))
            if reason is not None:
                sys.stderr.write(f"dashboard: {doctor.printable(ctx.name)}: could not reload its config: "
                                 f"{doctor.printable(reason)}\n")
        except Exception:  # a request or the background round must never fail on this
            pass

    # -- the default context's checkout, config and `--config` file, for callers outside the handler
    @property
    def repo(self) -> Path | None:
        ctx = self.default_context()
        return ctx.repo if ctx is not None else None

    @property
    def cfg(self) -> Config | None:
        ctx = self.default_context()
        return ctx.cfg if ctx is not None else None

    @cfg.setter
    def cfg(self, value: Config) -> None:
        ctx = self.default_context()
        if ctx is None:
            raise AttributeError("the dashboard has no default repository")
        ctx.cfg = value

    @property
    def config(self) -> Path | None:
        """The config.yaml this dashboard was started with, passed on to the runs it starts."""
        ctx = self.default_context()
        return ctx.config if ctx is not None else None

    def rescan(self) -> None:
        """Read the user file again, resolve its workspace and publish the next snapshot in one assignment: a live
        context that is still usable is kept by identity, the others are loaded again, and the default stays put
        (`choose_default`). An unusable user file keeps the map and reports the file (`user_error`); anything else
        that goes wrong keeps the old snapshot and is logged. A single-repository server never rescans. Never
        raises."""
        if not self.workspace:
            return
        with self._scan_lock:
            try:
                snap = self.snap
                try:
                    settings = layers.load_user_settings()
                except layers.LayerError as exc:
                    self.snap = replace(snap, user_error=" ".join(str(exc).split())[:repo_context.ERROR_MAX])
                    return
                found = repo_set.resolve(settings.workspace)
                repos = repo_context.reconcile(snap.repos, found)
                self.snap = Snapshot(repos, choose_default(repos, self.prefer, snap.default), found.skipped,
                                     settings, None)
            except Exception as exc:
                sys.stderr.write(f"dashboard: rescan failed: {doctor.printable(exc)}\n")

    def user_saved(self, keys: Collection[str]) -> bool:
        """After Your settings saved the user file: load every live context's config again (stored on the context
        the current snapshot holds, as a pack save stores it) and the snapshot's `user`, under `_scan_lock`, so a
        rescan publishes either before (and this lands on what it published) or after (and it read the new file).
        Then a workspace server rescans at once when `keys` holds a `workspace.roots`, `repos`, `exclude` or `depth`
        key, or
        when the snapshot before the save had a user file that did not load (`user_error`) or a repository in
        `error`: the save may have mended either, and the page lists the repositories again right after it. True when
        it rescanned. A context whose reload fails is logged with its name and keeps its config. Never raises."""
        mend = False
        with self._scan_lock:
            try:
                snap = self.snap
                mend = snap.user_error is not None or any(ctx.state == "error" for ctx in snap.repos.values())
                for ctx in self.live_contexts(snap):
                    try:
                        ctx.cfg, ctx.stamp = repo_context.load_stamped(Path(ctx.cfg.path))
                        ctx.failed_stamp = None
                    except Exception as exc:  # validated a moment ago; a concurrent editor gets here
                        sys.stderr.write(f"dashboard: {doctor.printable(ctx.name)}: could not reload its config "
                                         f"after a user config save: {doctor.printable(exc)}\n")
                try:
                    settings = layers.load_user_settings()
                except layers.LayerError as exc:
                    sys.stderr.write(f"dashboard: could not reload the user config: {doctor.printable(exc)}\n")
                else:
                    self.snap = replace(snap, user=settings, user_error=None)
            except Exception as exc:
                sys.stderr.write(f"dashboard: reload after a user config save failed: {doctor.printable(exc)}\n")
        if not (self.workspace and (mend or any(key in WORKSPACE_LIST_KEYS for key in keys))):
            return False
        self.rescan()
        return True

    def close(self) -> None:
        """Stop serving (from another thread than `serve_forever`) and end open event streams."""
        self.stopping.set()
        self.shutdown()
        self.server_close()


home_path = repo_set.home_path


def user_repos(snap: Snapshot) -> list[dict]:
    """One row per repository of the workspace for Your settings: its id and name, its `~` path (a user-file value) and
    whether it is the saved default. Only this route gives a path: `/api/repos` never does."""
    saved = repo_context.saved_default(snap.repos.values(), snap.user.workspace.default)
    return [{"id": ctx.id, "name": ctx.name, "path": home_path(ctx.repo), "saved": ctx.id == saved}
            for ctx in snap.repos.values()]


def _checked_bind(host: str, token: str) -> None:
    """Refuse a host other than 127.0.0.1 and a token of under 128 bits."""
    if host != "127.0.0.1":
        raise ValueError(f"the dashboard binds 127.0.0.1 only, not {host!r}")
    if len(token) < MIN_TOKEN_CHARS:
        raise ValueError("the dashboard token must carry at least 128 bits")


def make_server(repo: Path, cfg: Config, host: str, port: int, token: str,
                spawn: Callable[[Run], object] | None = None, spawn_run: Callable[..., str] | None = None,
                config: Path | None = None) -> DashboardServer:
    """A dashboard server for the one repository `repo`, bound to `host:port` (port 0 picks a free one); not yet
    serving."""
    _checked_bind(host, token)
    ctx = repo_context.single_context(Path(repo).resolve(), cfg, config)
    return DashboardServer((host, port), [ctx], token, spawn or spawn_resume, spawn_run,
                           user=repo_context.engine_user_settings())


def make_workspace_server(contexts: list[RepoContext], user: layers.UserSettings, host: str, port: int, token: str,
                          *, prefer: str | None = None, user_error: str | None = None,
                          skipped: tuple[Skipped, ...] = (), spawn: Callable[[Run], object] | None = None,
                          spawn_run: Callable[..., str] | None = None) -> DashboardServer:
    """A dashboard server for every repository of the workspace, `contexts` in order, bound to `host:port`; its
    default is `prefer` when that is usable, else the first usable context. Not yet serving."""
    _checked_bind(host, token)
    return DashboardServer((host, port), list(contexts), token, spawn or spawn_resume, spawn_run, user=user,
                           prefer=prefer, user_error=user_error, skipped=tuple(skipped), workspace=True)


def _label(snap: Snapshot, ctx: RepoContext) -> str:
    """What starts a background line about `ctx`: its name, printable, when `snap` holds several repositories, and
    nothing when it holds one, so a single-repository terminal reads as before."""
    return f"{doctor.printable(ctx.name)}: " if len(snap.repos) > 1 else ""


def _say(snap: Snapshot, ctx: RepoContext, text: str) -> None:
    sys.stderr.write(f"dashboard: {_label(snap, ctx)}{text}\n")


def _remind(server: DashboardServer, snap: Snapshot, ctx: RepoContext) -> None:
    """Due reminders and environment rechecks in `ctx`; a failure is logged with the repository's name."""
    try:
        hitl.remind_due(ctx.cfg, ctx.repo)
    except Exception as exc:  # its files are untrusted input: one repository never stops the others
        _say(snap, ctx, f"reminders failed: {doctor.printable(exc)}")
    try:
        preflight.recheck_waiting(ctx.cfg, ctx.repo, spawn=server.spawn,
                                  log=lambda line: _say(snap, ctx, doctor.printable(line)))
    except Exception as exc:
        _say(snap, ctx, f"rechecks failed: {doctor.printable(exc)}")


def remind_once(server: DashboardServer) -> None:
    """One pass of the reminder loop over one snapshot: `_remind` in each usable repository in turn (checked just
    before its turn), stopping between repositories once the server is stopping."""
    snap = server.snap
    for ctx in snap.repos.values():
        if server.stopping.is_set():
            return
        if usable(ctx):
            _remind(server, snap, ctx)


def _remind_loop(server: DashboardServer) -> None:
    while not server.stopping.is_set():
        remind_once(server)
        server.stopping.wait(REMIND_EVERY_S)


def prepare(server: DashboardServer, ctx: RepoContext | None = None) -> list[str]:
    """What runs once when the dashboard comes up, for `ctx` (the default repository when None) while it is usable:
    a start that was interrupted (the last dashboard died between recording it and its outcome) becomes a failure for
    a person to check. It is never repeated, and never run for a repository that joins later. May raise."""
    snap = server.snap
    ctx = ctx if ctx is not None else server.default_context(snap)
    if ctx is None or not usable(ctx):
        return []
    settled = backlog.settle_interrupted(ctx.repo)
    for item_id in settled:
        _say(snap, ctx, f"card {doctor.printable(item_id)} was starting when the last dashboard stopped; "
                        "it is marked failed (check before pressing Start again)")
    return settled


def live_switches() -> integrations.Switches:
    """The user file's host switches now; the engine defaults when the user file cannot be read (the page says so
    through `user_config_error`)."""
    try:
        return integrations_run.switches()
    except layers.LayerError:
        return integrations.DEFAULT_SWITCHES


def _github_synced_off(cfg: Config) -> Config:
    """`cfg` with the issue and Dependabot syncs turned off, for a repository whose host's user switch is off:
    the refresh then makes no `gh` call and clears what those syncs cached."""
    return replace(cfg, issues=replace(cfg.issues, sync_label=""), vuln=replace(cfg.vuln, sync=False))


def _board_hosts(data: dict, ctx: RepoContext) -> dict:
    """The board answer with the repository's `parked` line (None when usable) and, with its host off (`hub_on`), no
    issue or Dependabot card and no note about either: what `backlog.sync_issues` and `sync_alerts` cached is not shown.
    A repository whose tracker is Azure Boards keeps its issue cards and note: they are work items, not GitHub's."""
    data["parked"] = repo_context.parked_line(ctx.cfg, ctx.repo)
    if not integrations.hub_on(ctx.cfg.hosts, live_switches()):
        boards = ctx.cfg.hosts.tracker == "azure_boards"
        data["backlog"] = [card for card in data["backlog"] if card.get("kind") != "alert"
                           and (boards or card.get("kind") != "issue")]
        data["alerts_note"] = ""
        if not boards:
            data["issues_note"] = ""
    return data


def _user_integrations() -> dict:
    """`GET /api/user-config`'s `integrations` object: the switches and connections now, the newest facts of
    `integrations.log` and, with GitHub on, one bounded `gh auth status` (nothing from `gh` with it off)."""
    on = live_switches()
    try:
        settings = layers.load_user_settings()
        connections = settings.azure_devops.get("connections")
        ghe_connections = settings.github_enterprise.get("connections")
    except layers.LayerError:
        connections = ghe_connections = None
    gh = doctor.gh_sign_in(Path.home()) if on.github else None
    log = integrations_view.read_log() if on.azure_devops or on.github_enterprise else []
    return integrations_view.user_status(on, connections, log, gh, ghe_connections, token_store.keychain_tool() is not None)


def _refresh(snap: Snapshot, ctx: RepoContext) -> None:
    try:
        cfg = ctx.cfg if integrations.hub_on(ctx.cfg.hosts, live_switches()) else _github_synced_off(ctx.cfg)
        if module_queue.backlog_settings(cfg):
            backlog.refresh(cfg, ctx.repo)
        else:
            if backlog.sync_on(cfg):
                backlog.sync_issues(cfg, ctx.repo)
            if backlog._alerts_on(cfg):
                backlog.sync_alerts(cfg, ctx.repo)
    except Exception as exc:  # a failed round must not end the loop or stop another repository; the next one tries again
        _say(snap, ctx, f"backlog refresh failed: {doctor.printable(exc)}")
    try:  # its own try: a failed backlog round must not skip it, and it must not stop the loop
        worktree_cleanup_run.sweep(ctx.cfg, ctx.repo)
    except Exception as exc:
        _say(snap, ctx, f"worktree cleanup failed: {doctor.printable(exc)}")
    try:  # its own try too: the writes a host that was off still owes
        integrations_run.settle_pending(ctx.cfg, ctx.repo)
    except Exception as exc:
        _say(snap, ctx, f"owed host writes failed: {doctor.printable(exc)}")


def refresh_once(server: DashboardServer, ctx: RepoContext | None = None) -> None:
    """One round of keeping Backlog current in `ctx` (the default repository when None) while it is usable: base
    branch, map assessment, merge state, synced issues. It starts nothing. A pack with no `dashboard.backlog` block
    only syncs its issues (when `issues.sync_label` is set) and its Dependabot alerts (when `vuln.sync` is on).
    Never raises: a failure is logged."""
    snap = server.snap
    ctx = ctx if ctx is not None else server.default_context(snap)
    if ctx is not None and usable(ctx):
        server.fresh(ctx)
        _refresh(snap, ctx)


def refresh_round(server: DashboardServer) -> None:
    """One pass of the refresh loop over one snapshot: each usable repository in turn, one at a time (checked just
    before its turn), stopping between repositories once the server is stopping."""
    snap = server.snap
    for ctx in snap.repos.values():
        if server.stopping.is_set():
            return
        if usable(ctx):
            server.fresh(ctx)
            _refresh(snap, ctx)


def _refresh_loop(server: DashboardServer) -> None:
    while not server.stopping.is_set():
        refresh_round(server)
        server.stopping.wait(server.battery.scaled(REFRESH_EVERY_S))


def graph_refresh_round(server: DashboardServer) -> bool:
    """One graph refresh pass over one snapshot: `graph_refresh_run.start` once, with each usable repository whose
    `graph.enabled` is on. It starts a detached pass and never waits for it; False when none started. Never raises."""
    from agentflow import graph_refresh_run

    try:
        repos = [ctx.repo for ctx in server.live_contexts(server.snap) if ctx.cfg.graph.enabled]
        return graph_refresh_run.start(repos)
    except Exception as exc:  # `start` never raises; this keeps the thread alive if it ever does
        sys.stderr.write(f"dashboard: graph refresh failed: {doctor.printable(exc)}\n")
        return False


def _graph_refresh_loop(server: DashboardServer) -> None:
    """A pass at once, then one every `RESCAN_EVERY_S`; a pass already running is left alone (`start` says no)."""
    while not server.stopping.is_set():
        graph_refresh_round(server)
        server.stopping.wait(RESCAN_EVERY_S)


def _rescan_loop(server: DashboardServer) -> None:
    """A workspace dashboard's rescan, every `RESCAN_EVERY_S`; a pass that raises costs that pass only."""
    while not server.stopping.wait(RESCAN_EVERY_S):
        try:
            server.rescan()
        except Exception as exc:  # `rescan` never raises; this keeps the thread alive if it ever does
            sys.stderr.write(f"dashboard: rescan failed: {doctor.printable(exc)}\n")


def _bring_up(server: DashboardServer, announce: Callable[[str], object], covers: str = "") -> None:
    """Bring `server` up and serve until Ctrl-C: `prepare` each usable repository, print the URL (then `covers`),
    start the background loops, serve; the whole of it under `dashboard_profile.profiling`."""
    for ctx in server.live_contexts(server.snap):
        try:
            prepare(server, ctx)
        except Exception as exc:  # its files are untrusted input: the dashboard still comes up
            _say(server.snap, ctx, f"prepare failed: {doctor.printable(exc)}")
    announce(f"agentflow dashboard: {dashboard_url(server.server_address[1], server.token)}\n{covers}"
             "Keep this URL private: the token lets anyone with it approve checkpoints. Ctrl-C stops the server.")
    with dashboard_profile.profiling(dashboard_profile.profile_path()):  # AGENTFLOW_DASHBOARD_PROFILE, when set
        for loop in (_remind_loop, _refresh_loop, _graph_refresh_loop, dashboard_power.run, *((_rescan_loop,) if server.workspace else ())):
            threading.Thread(target=loop, args=(server,), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            announce("dashboard stopped")
        finally:
            server.stopping.set()
            server.server_close()


def serve(repo: Path, cfg: Config, host: str, port: int, token: str,
          announce: Callable[[str], object] = print, config: Path | None = None) -> None:
    """Serve the one repository `repo` until Ctrl-C, sending due reminders and refreshing Backlog every minute."""
    _bring_up(make_server(repo, cfg, host, port, token, config=config), announce)


def serve_workspace(contexts: list[RepoContext], user: layers.UserSettings, host: str, port: int, token: str, *,
                    prefer: str | None = None, user_error: str | None = None, skipped: tuple[Skipped, ...] = (),
                    announce: Callable[[str], object] = print) -> None:
    """Serve every repository of the workspace until Ctrl-C: reminders and Backlog refreshes in each usable one, and
    a rescan every `RESCAN_EVERY_S`."""
    server = make_workspace_server(contexts, user, host, port, token, prefer=prefer, user_error=user_error,
                                   skipped=skipped)
    snap = server.snap
    count = len(snap.repos)
    shown = server.default_context(snap)
    page = (f"the page shows {doctor.printable(shown.name)}" if shown is not None
            else "the page shows none of them until one is set up")
    covers = (f"It covers {count} {'repository' if count == 1 else 'repositories'} of your workspace; {page}. "
              "The token reaches all of them.\n")
    _bring_up(server, announce, covers)


class _Handler(BaseHTTPRequestHandler):
    server: DashboardServer
    # set by `_handle` for each request, from one snapshot: every handler reads its repository through `_ctx` alone
    # (None on `/api/info` when there is no default, and on a workspace route, which reads every repository);
    # `_scoped` says it came from `/api/repos/<id>/…`
    _snap: Snapshot
    _ctx: RepoContext | None
    _scoped: bool
    server_version = "agentflow"
    sys_version = ""

    # -- logging: never the token
    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        reason = self.__dict__.pop("_log_reason", None)  # always taken: a keep-alive connection reuses this handler
        if isinstance(code, int) and code >= 400:
            said = ""
            if reason:
                line = " ".join(reason.split())
                said = ": " + (line if len(line) <= LOG_REASON_MAX else line[: LOG_REASON_MAX - 1] + "…")
            self.log_message("%s %s -> %s%s", self.command, urlsplit(getattr(self, "path", "")).path, code, said)

    def log_message(self, format: str, *args: Any) -> None:
        sys.stderr.write("dashboard: " + (format % args).replace(self.server.token, "<token>") + "\n")

    # -- responses
    def _send(self, status: int, body: bytes, ctype: str, csp: str = API_CSP) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self._security_headers(csp)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _security_headers(self, csp: str) -> None:
        self.send_header("Content-Security-Policy", csp)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        self.close_connection = True
        self._send(code, b"", "text/plain; charset=utf-8")

    def _json(self, status: int, data: Any) -> None:
        if status >= 400 and isinstance(data, dict) and isinstance(data.get("error"), str):
            self._log_reason = data["error"]  # `send_response` logs the line; `log_request` takes it from there
        self._send(status, _json_bytes(data), "application/json; charset=utf-8")

    def _error(self, status: int, message: str) -> None:
        self._json(status, {"error": message})

    # -- checks
    def _same_site(self) -> bool:
        """The Host is this server's (no DNS rebinding) and an Origin, when sent, is the dashboard's own."""
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1 or hosts[0] not in self.server.hosts:
            return False
        origin = self.headers.get("Origin")
        return origin is None or origin in self.server.origins

    def _allowed(self) -> bool:
        if not self._same_site():
            return False
        given = self.headers.get("X-Agentflow-Token")
        if given is None:
            values = parse_qs(urlsplit(self.path).query).get("token") or []
            given = values[0] if len(values) == 1 else None
        if not given:
            return False
        return hmac.compare_digest(given.encode("utf-8"), self.server.token.encode("utf-8"))

    def _run(self, text: str) -> Run | None:
        """The run named exactly `text`, or None (no partial matches, nothing outside the runs root)."""
        if len(text) > RUN_ID_MAX or not RUN_ID.fullmatch(text):
            return None
        root = runs_root(self._ctx.repo).resolve()
        folder = root / text
        if folder.is_symlink() or not (folder / "events.jsonl").is_file() or folder.resolve().parent != root:
            return None
        return Run.load(self._ctx.repo, text)

    # -- dispatch
    def do_GET(self) -> None:
        if urlsplit(self.path).path == "/":  # the shell carries no run data; it reads the token from #token=
            if self._same_site():
                self._page()
            else:
                self._send(403, b"", "text/plain; charset=utf-8")
            return
        match = UI_ROUTE.fullmatch(urlsplit(self.path).path)
        if match:  # the page's scripts carry no run data, so they need no token, but the same-site check stays
            if not self._same_site():
                self._send(403, b"", "text/plain; charset=utf-8")
            elif match.group(1) not in UI_SCRIPTS:
                self._error(404, "not found")
            else:
                self._send(200, (UI_DIR / match.group(1)).read_bytes(), "text/javascript; charset=utf-8")
            return
        self._handle(self._get)

    def do_POST(self) -> None:
        self._handle(self._post)

    def _handle(self, route: Callable[[str, dict], None]) -> None:
        try:
            if not self._allowed():
                self._send(403, b"", "text/plain; charset=utf-8")
                return
            parts = urlsplit(self.path)
            path = parts.path
            snap = self._snap = self.server.snap
            self._scoped = False
            if path == "/api/repos":
                if self.command == "GET":
                    preferred = repo_context.saved_default(snap.repos.values(), snap.user.workspace.default)
                    self._json(200, repo_context.repos_view(snap.repos.values(), snap.skipped, snap.default,
                                                            snap.user_error, count=self.server.counts.get,
                                                            preferred=preferred))
                else:
                    self.close_connection = True  # a POST's body is left unread
                    self._error(404, "not found")
                return
            if path in USER_ROUTES:  # Your settings: the user file, whatever repositories the server holds
                self._ctx = None
                if self.command == "GET" and path == USER_ROUTES[0]:
                    self._json(200, {**config_edit.user_form_fields(), "rescans": self.server.workspace,
                                     "repos": user_repos(snap), "integrations": _user_integrations()})
                elif self.command == "GET" and path == USER_FOLDERS:
                    self._user_folders(parse_qs(parts.query, keep_blank_values=True, errors="surrogateescape"))
                elif self.command == "POST" and path not in (USER_ROUTES[0], USER_FOLDERS):
                    self._user_config_post(path)
                else:
                    self.close_connection = True  # a POST's body is left unread
                    self._error(404, "not found")
                return
            match = REPOS_ROUTE.match(path)
            if match:
                ctx, refused = self._scope(snap, match.group(1), match.group(2))
                path, self._scoped = "/api/" + match.group(2), True
            elif self.command == "GET" and workspace_route(path, parse_qs(parts.query), snap):
                ctx, refused = None, None  # every usable repository answers, so the default's state is no matter
            else:
                ctx = self.server.default_context(snap)
                refused = refusal(ctx) if path != "/api/info" else None
            if refused is not None:
                self.close_connection = True  # a POST's body is left unread
                self._error(*refused)
                return
            for held in [ctx] if ctx is not None else self.server.live_contexts(snap):
                self.server.fresh(held)  # a hand edit of the pack or the user file is used from this request on
            self._ctx = ctx
            route(path, parse_qs(parts.query))
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception:
            sys.stderr.write("dashboard: " + traceback.format_exc().replace(self.server.token, "<token>"))
            self._error(500, "internal error; see the dashboard's terminal")

    @staticmethod
    def _scope(snap: Snapshot, raw_id: str, rest: str) -> tuple[RepoContext | None, tuple[int, str] | None]:
        """The context `/api/repos/<raw_id>/<rest>` names in `snap`, and why it can't serve, as `(status, error)`.
        The id is percent-decoded and only ever looked up in the map, never joined to a path: an empty or overlong
        one is 404 before the lookup, and one the map does not hold is 404, so an unknown id touches no file. A
        `rest` that is `repos` or `user-config` (no repository's route) is 404. Every route but `info` answers
        `refusal`'s 409s."""
        repo_id = unquote(raw_id)
        if not repo_id or len(repo_id) > REPO_ID_MAX:
            return None, (404, "no such repository")
        ctx = snap.repos.get(repo_id)
        if ctx is None:
            return None, (404, "no such repository")
        if any(rest == name or rest.startswith(name + "/") for name in ("repos", "user-config")):
            return None, (404, "not found")
        return ctx, (None if rest == "info" else refusal(ctx))

    def _inbox(self) -> dict:
        """The Inbox: every usable repository's, merged, on the legacy path of a server that holds several
        (`_ctx` is None then); one repository's, tagged with its id, under a prefix of such a server; else the
        legacy view as it always was."""
        now = datetime.now(UTC)
        if self._ctx is None:
            return merged_inbox(self.server.live_contexts(self._snap), now)
        view = inbox_view(self._ctx.repo, self._ctx.cfg, now)
        return tagged_inbox(view, self._ctx.id) if self._scoped and several(self._snap) else view

    def _agents(self) -> dict:
        """The agents, served as `_inbox` serves the Inbox."""
        if self._ctx is None:
            return merged_agents(self.server.live_contexts(self._snap), datetime.now(UTC))
        view = agents_view(self._ctx.repo, self._ctx.cfg)
        return tagged_agents(view, self._ctx.id) if self._scoped and several(self._snap) else view

    def _get(self, path: str, query: dict) -> None:
        if path == "/api/board":
            lane = (query.get("lane") or [None])[0]
            if lane is not None and lane not in self._ctx.cfg.lanes:
                self._error(404, f"unknown lane {lane!r}")
                return
            self._json(200, _board_hosts(board(self._ctx.repo, self._ctx.cfg, lane), self._ctx))
        elif path == "/api/info":  # needs no repository: the user settings answer when there is no config
            ctx = self._ctx
            settings = ctx.cfg.dashboard if ctx is not None and ctx.cfg is not None else self._snap.user.dashboard
            refresh, shown = info_numbers(settings)
            graph = (graph_view.info(ctx.repo, ctx.cfg) if ctx is not None and ctx.cfg is not None
                     else {"enabled": False, "repos": False})
            on = live_switches()
            self._json(200, {"name": "agentflow-harness", "version": pack.ENGINE_VERSION,
                             "board_refresh_s": self.server.battery.scaled(refresh), "done_shown": shown,
                             "inbox_legacy": isinstance(settings, dict) and settings.get("inbox_legacy") is True,
                             "graph": graph,
                             "hosts": ({"forge": ctx.cfg.hosts.forge, "tracker": ctx.cfg.hosts.tracker}
                                       if ctx is not None and ctx.cfg is not None else None),
                             "integrations": {"github": on.github, "azure_devops": on.azure_devops,
                                              "github_enterprise": on.github_enterprise}})
        elif path == "/api/graph":  # a blank value counts, so the shared parse is not used
            status, body = graph_view.diagram(self._ctx.repo, self._ctx.cfg,
                                              parse_qs(urlsplit(self.path).query, keep_blank_values=True))
            self._json(status, body)
        elif path in GRAPH_ROUTES:  # a blank value counts here too
            self._json(*GRAPH_ROUTES[path](self._ctx.repo, self._ctx.cfg,
                                           parse_qs(urlsplit(self.path).query, keep_blank_values=True)))
        elif path == "/api/workflow":
            self._json(200, workflow_view(self._ctx.cfg))
        elif path == "/api/agents":
            self._json(200, self._agents())
        elif path == "/api/events":  # `all=1` merges every repository, on the legacy path only
            self._events(quiet=query.get("quiet") == ["1"], merged=not self._scoped and query.get("all") == ["1"])
        elif path == "/api/config":
            self._json(200, config_edit.form_fields((c := self._ctx.cfg).path, boards=config_edit.boards_section_on(c), hosts=c.hosts))
        elif path == "/api/metrics":
            self._metrics(query)
        elif path == "/api/scorecard":
            self._scorecard(query)
        elif path == "/api/lessons":
            self._json(200, lessons_view(self._ctx.repo, self._ctx.cfg))
        elif path == "/api/inbox":
            self._json(200, self._inbox())
        elif match := TRANSCRIPT_ROUTE.match(path):
            self._transcript_get(match.group(1), match.group(2), query)
        elif match := ARTIFACT_ROUTE.match(path):
            self._artifact_get(match.group(1), match.group(2), query)
        elif match := RUN_ROUTE.match(path):
            run = self._run(match.group(1))
            if run is None:
                self._error(404, "no such run")
                return
            self._json(200, run_detail(run, self._ctx.cfg, raw=(query.get("raw") or [""])[0] == "1"))
        else:
            self._error(404, "not found")

    def _transcript_get(self, run_id: str, session: str, query: dict) -> None:
        """One session's transcript as a page of turns. `after` is checked before the session is looked up, and
        the session id only ever reaches `transcript_page`, which resolves it against the run's own events."""
        run = self._run(run_id)
        if run is None:
            self._error(404, "no such run")
            return
        values = query.get("after") or ["0"]
        if len(values) != 1 or not CURSOR.fullmatch(values[0]) or not values[0].isascii():
            self._error(400, "after must be a non-negative whole number, sent once")
            return
        try:
            result = transcript_page(run, session, int(values[0]), artifact_max_bytes(self._ctx.cfg))
        except NotFound as exc:
            self._error(404, str(exc))
            return
        except ValueError as exc:
            self._error(400, str(exc))
            return
        self._json(200, result)

    def _artifact_get(self, run_id: str, what: str, query: dict) -> None:
        """The artifact routes (see the module docstring): everything a browser names is checked against git's own
        record of the run, never the filesystem."""
        run = self._run(run_id)
        if run is None:
            self._error(404, "no such run")
            return
        if what == "events":
            self._events_get(run, query)
            return
        if what == "trace":
            if query:
                self._error(400, f"unknown parameter {sorted(query)[0]}")
                return
            self._json(*graph_view.run_trace(run, self._ctx.repo, self._ctx.cfg))
            return
        wanted = {"artifact": ("path", "sha"), "artifact/diff": ("path", "from", "to"),
                  "files": ("name",) if "name" in query else (),
                  "changes": ("path",) if "path" in query else ()}.get(what, ())
        args = []
        for name in wanted:
            values = query.get(name) or []
            if len(values) != 1:
                self._error(400, f"send exactly one {name}")
                return
            args.append(values[0])
        repo, cfg = self._ctx.repo, self._ctx.cfg
        try:
            if what == "artifacts":
                result: Any = run_artifacts(run, repo)
            elif what == "findings":
                result = run_findings(run)
            elif what == "plan":
                result = run_plan(run, repo, cfg)
            elif what == "files":
                result = read_file(run, *args, artifact_max_bytes(cfg)) if args else list_files(run)
            elif what == "changes":
                result = (change_diff(run, repo, cfg, *args, artifact_max_bytes(cfg)) if args
                          else run_changes(run, repo, cfg))
            elif what == "sessions":
                result = run_sessions(run)
            elif what == "artifact":
                result = read_artifact(run, repo, *args, artifact_max_bytes(cfg))
            else:
                result = artifact_diff(run, repo, *args, artifact_max_bytes(cfg))
        except NotFound as exc:
            self._error(404, str(exc))
            return
        self._json(200, result)

    def _events_get(self, run: Run, query: dict) -> None:
        """One page of the run's own log as sentences. Every parameter is sent at most once and checked first."""
        values: dict[str, str | None] = {}
        for name in ("before", "kinds", "limit", "turns"):
            sent = query.get(name) or []
            if len(sent) > 1:
                self._error(400, f"{name} must be sent once")
                return
            values[name] = sent[0] if sent else None
        before = None
        if values["before"] is not None:
            if not CURSOR.fullmatch(values["before"]) or not values["before"].isascii() or int(values["before"]) < 1:
                self._error(400, "before must be a positive whole number")
                return
            before = int(values["before"])
        limit = EVENTS_LIMIT_DEFAULT
        if values["limit"] is not None:
            text = values["limit"]
            if not CURSOR.fullmatch(text) or not text.isascii() or not 1 <= int(text) <= EVENTS_LIMIT_MAX:
                self._error(400, f"limit must be a whole number from 1 to {EVENTS_LIMIT_MAX}")
                return
            limit = int(text)
        kinds = tuple(k for k in (values["kinds"] or "").split(",") if k)
        if any(k not in activity.KINDS for k in kinds):
            self._error(400, f"kinds must be a comma list of {', '.join(activity.KINDS)}")
            return
        if values["turns"] not in (None, "0", "1"):
            self._error(400, "turns must be 0 or 1")
            return
        self._json(200, activity.activity_page(run.events.read(), before, kinds, limit, values["turns"] == "1"))

    def _metrics(self, query: dict) -> None:
        lane = (query.get("lane") or [None])[0] or None
        if lane is not None and lane not in self._ctx.cfg.lanes:
            self._error(404, f"unknown lane {lane!r}")
            return
        try:
            days = {name: date.fromisoformat(v) if (v := (query.get(name) or [""])[0]) else None
                    for name in ("from", "to")}
            view = metrics_view(self._ctx.repo, self._ctx.cfg, lane, days["from"], days["to"],
                                all_time=(query.get("all") or [""])[0] in ("1", "true"))
        except ValueError as exc:
            self._error(400, f"bad date range: {exc}")
            return
        self._json(200, view)

    def _scorecard(self, query: dict) -> None:
        lane = (query.get("lane") or [None])[0] or None
        if lane is not None and lane not in self._ctx.cfg.lanes:
            self._error(404, f"unknown lane {lane!r}")
            return
        try:
            days = {name: date.fromisoformat(v) if (v := (query.get(name) or [""])[0]) else None
                    for name in ("from", "to")}
            if days["from"] and days["to"] and days["from"] > days["to"]:
                raise ValueError("from is after to")
        except ValueError as exc:
            self._error(400, f"bad date range: {exc}")
            return
        full_suite = tuple(self._ctx.cfg.gate_sets.get("verify") or ())
        now = datetime.now(UTC)
        rates = reverts_run.rates(self._ctx.repo, self._ctx.cfg, now, [lane] if lane else None)
        self._json(200, scorecard_view(self._ctx.repo, lane, days["from"], days["to"], now,
                                       full_suite=full_suite, revert_rate=rates))

    def _page(self) -> None:
        nonce = secrets.token_urlsafe(18)
        tags = "\n".join('<script nonce="{{NONCE}}" src="/ui/%s"></script>' % name for name in UI_SCRIPTS)
        html = PAGE.read_text(encoding="utf-8").replace("{{SCRIPTS}}", tags).replace("{{NONCE}}", nonce)
        self._send(200, html.encode("utf-8"), "text/html; charset=utf-8", PAGE_CSP.format(n=nonce))

    def _post(self, path: str, query: dict) -> None:
        if path in BACKLOG_ROUTES:
            self._backlog_post(path)
            return
        if path in CONFIG_ROUTES:
            self._config_post(path)
            return
        match = ACTION_ROUTE.match(path)
        run = self._run(match.group(1)) if match else None
        if match is None or run is None or match.group(2) not in (*ACTIONS, "approve"):
            self._error(404, "no such run or action")
            return
        body = self._body()
        if body is None:
            return
        try:
            action = match.group(2)
            accept.refuse_unaccepted(run, self._ctx.cfg, action)
            result, go_on = (_approve(run, body, self._ctx.cfg, self._ctx.repo) if action == "approve" else
                             ACTIONS[action](run, body))
        except CONFLICTS as exc:
            self._error(409, str(exc))
            return
        except (BadRequest, ValueError) as exc:
            self._error(400, str(exc))
            return
        resumed = False
        if go_on and lock_state(run.dir) != "live":  # a live runner picks the action up itself
            self.server.spawn(run)
            resumed = True
        self._json(200, {"ok": True, **result, "resumed": resumed})

    def _backlog_post(self, path: str) -> None:
        body = self._body()
        if body is None:
            return
        ctx = self._ctx
        try:
            if path == "/api/backlog":
                item = backlog.add(ctx.cfg, ctx.repo, _text(body, "lane", required=True) or "",
                                   body.get("fields") if "fields" in body else {}, body.get("after") or [],
                                   _text(body, "to_phase"))
                self._json(200, {"ok": True, "key": f"card:{item.id}", "id": item.id})
            elif path == "/api/backlog/file":
                if body.get("op") == "add_issue" and not integrations.hub_on(ctx.cfg.hosts, live_switches()):  # hidden too
                    self._error(404, "not found")
                    return
                new_sha, notes = _file_edit(ctx.cfg, ctx.repo, body)
                self._json(200, {"ok": True, "sha256": new_sha, "notes": notes})
            elif path == "/api/backlog/start":
                key = self._start_key(body)
                confirm = body.get("confirm", False)
                if not isinstance(confirm, bool):
                    raise BadRequest("confirm must be true or false")
                number = key.partition(":")[2] if key.startswith("issue:") else ""
                refusal_line = pipeline.start_refusal(ctx.cfg, ctx.repo, {"issue": number} if number else {})
                if refusal_line is not None:  # a parked repository, or a pair this release does not run yet
                    raise backlog.Refused(refusal_line)
                job = backlog.begin_start(ctx.cfg, ctx.repo, key, confirm=confirm)
                thread = threading.Thread(target=self._start_worker, args=(job, ctx), daemon=True)
                self.server.starts.append(thread)
                thread.start()
                self._json(202, {"ok": True, "starting": True, "key": key})
            else:
                kind, name = backlog.parse_key(_text(body, "item", required=True))
                if kind == "issue":
                    raise backlog.Refused(backlog.leaves_text(ctx.cfg, name))
                if kind == "alert":
                    raise backlog.Refused("the alert card leaves Backlog when Dependabot closes the alerts, or when "
                                          "vuln.sync is turned off")
                if kind != "card":
                    raise backlog.Refused(backlog.unremovable(ctx.cfg))
                backlog.remove(ctx.cfg, ctx.repo, name)
                self._json(200, {"ok": True})
        except (backlog.Refused, backlog_file.Stale) as exc:
            self._error(409, str(exc))
        except (BadRequest, backlog.Invalid, backlog_file.EditRefused) as exc:
            self._error(400, str(exc))

    def _config_post(self, path: str) -> None:
        body = self._body(CONFIG_MAX_BODY)
        if body is None:
            return
        ctx = self._ctx
        base, changes, text = body.get("base_sha256"), body.get("changes"), body.get("text")
        if not isinstance(base, str) or (changes is None) == (text is None):
            self._error(400, "send base_sha256 and either changes or text")
            return
        config_path = Path(ctx.cfg.path)
        try:
            proposal = config_edit.propose(config_path, base, changes=changes, text=text, repo=ctx.repo,
                                           boards=config_edit.boards_section_on(ctx.cfg))
            if path == "/api/config/preview":
                self._json(200, proposal.as_dict())
                return
            if proposal.errors:
                self._json(400, {**proposal.as_dict(), "error": "the change does not validate"})
                return
            digest = config_edit.save(config_path, proposal) if proposal.changed else proposal.base_sha256
        except config_edit.Conflict as exc:
            self._error(409, str(exc))
            return
        except config_edit.EditError as exc:
            self._error(400, str(exc))
            return
        # The reload and the store hold the rescan's lock, so a rescan publishes either before the store (which then
        # lands on the context it published) or after it (and was built from contexts that already hold it).
        with self.server._scan_lock:
            try:
                reloaded, stamp = repo_context.load_stamped(config_path)
            except ConfigError as exc:  # validated a moment ago; only a concurrent editor gets here
                reloaded, failure = None, exc
            else:
                # on the context the server holds for this repository now, when it is still live: a rescan may have
                # replaced the request's one
                ctx.cfg, ctx.stamp, ctx.failed_stamp = reloaded, stamp, None
                current = self.server.snap.repos.get(ctx.id)
                if current is not None and current is not ctx and current.state == "live":
                    current.cfg, current.stamp, current.failed_stamp = reloaded, stamp, None
        if reloaded is None:
            self._error(500, f"saved, but the dashboard could not reload it: {failure}")
            return
        self.log_message("config.yaml saved from the Settings page (sha256 %s)", digest[:12])
        self._json(200, {**proposal.as_dict(), "ok": True, "saved": proposal.changed, "sha256": digest})

    def _user_config_post(self, path: str) -> None:
        """Preview or save a Your settings change. The file is always the default user file (no request value is a
        path), the check runs against every live repository's pack, and a save is proposed and written in this one
        request, so only text the server checked is ever written."""
        if path in AZURE_ROUTES:
            self._azure_post(path)
            return
        if path in GHE_ROUTES:
            self._ghe_post(path)
            return
        body = self._body()
        if body is None:
            return
        if path == "/api/user-config/default":
            self._user_default(body)
            return
        base, changes = body.get("base_sha256"), body.get("changes")
        if "text" in body or not isinstance(base, str) or not isinstance(changes, list):
            self._error(400, "send base_sha256 and changes (your user config takes form changes only)")
            return
        self._user_save(path, base, changes)

    def _azure_post(self, path: str) -> None:
        """One of the three Azure DevOps routes of Your settings. With Azure DevOps off (read now) it is 404 before the
        body is read; the body is at most `integrations_view.BODY_MAX` bytes and is never logged or echoed. The pasted
        PAT stays in `integrations_view`'s locals: the answer holds check rows only."""
        if not live_switches().azure_devops:
            self.close_connection = True  # the body is left unread
            self._error(404, "not found")
            return
        raw = self._raw_body(integrations_view.BODY_MAX)
        if raw is None:
            return
        route = path.rsplit("/", 1)[-1]
        keys, required = {
            "test": ({"url": str, "pat": str}, {"url"}),
            "token": ({"url": str, "pat": str}, {"url", "pat"}),
            "remove": ({"base_sha256": str, "url": str, "confirm": bool}, {"base_sha256", "url"}),
        }[route]
        try:
            body = integrations_view.parse_body(raw, keys, required)
        except integrations_view.BadRequest as exc:
            self._error(400, str(exc))
            return
        if route == "test":
            answer = integrations_view.azure_test(body)
        elif route == "token":
            answer = integrations_view.azure_token(
                body, [(ctx.repo, ctx.cfg) for ctx in self.server.live_contexts(self._snap)])
        else:
            answer = integrations_view.azure_remove(
                body, lambda base, changes: self._user_save_answer("/api/user-config/save", base, changes))
        self._json(*answer)

    def _ghe_post(self, path: str) -> None:
        """One of the three GitHub Enterprise routes of Your settings. It answers whatever the switch says (the page
        tests a connection before turning the switch on); the switch is read now and passed as `enabled`. The body is
        at most `integrations_view.BODY_MAX` bytes and is never logged or echoed: the pasted token stays in
        `integrations_view`'s locals, and the answer holds check rows only."""
        raw = self._raw_body(integrations_view.BODY_MAX)
        if raw is None:
            return
        route = path.rsplit("/", 1)[-1]
        pair = {"hostname": str, "organization": str}
        keys, required = {
            "test": ({**pair, "pat": str}, {"hostname", "organization"}),
            "token": ({**pair, "pat": str}, {"hostname", "organization", "pat"}),
            "remove": ({"base_sha256": str, **pair, "confirm": bool}, {"base_sha256", "hostname", "organization"}),
        }[route]
        try:
            body = integrations_view.parse_body(raw, keys, required)
        except integrations_view.BadRequest as exc:
            self._error(400, str(exc))
            return
        enabled = live_switches().github_enterprise
        if route == "test":
            answer = integrations_view.ghe_test(body, enabled)
        elif route == "token":
            answer = integrations_view.ghe_token(body)
        else:
            answer = integrations_view.ghe_remove(
                body, lambda base, changes: self._user_save_answer("/api/user-config/save", base, changes), enabled)
        self._json(*answer)

    def _raw_body(self, limit: int) -> bytes | None:
        """The request's body bytes (JSON, at most `limit`), or None after answering the error. A body past `limit` is
        read no further than a small drain and answered 400, so the reply reaches the client."""
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self.close_connection = True
            self._error(415, "send application/json")
            return None
        try:
            length = int(self.headers.get("Content-Length") or "")
        except ValueError:
            length = -1
        if length < 0:
            self.close_connection = True
            self._error(411, "Content-Length is required")
            return None
        data = self.rfile.read(min(length, MAX_BODY))
        if length > limit:
            self.close_connection = True
            self._error(400, f"the body must be at most {limit} bytes")
            return None
        return data

    def _user_folders(self, query: dict) -> None:
        """The folder picker's answer: `path` (`~` or `~/...`) listed one level, or with `stat=1` only that folder's
        marks and count. The count's depth and exclude are the saved workspace settings. The answer holds `~` paths
        only, never the home folder's own path."""
        if len(query.get("path", [])) != 1:
            self._error(400, "send path once")
            return
        if query.get("stat", ["1"]) != ["1"]:
            self._error(400, "stat must be 1")
            return
        depth = query.get("depth")
        if depth is not None and not (len(depth) == 1 and depth[0].isascii() and depth[0].isdigit()
                                      and 1 <= int(depth[0]) <= layers.MAX_WORKSPACE_DEPTH):
            self._error(400, f"depth must be a whole number from 1 to {layers.MAX_WORKSPACE_DEPTH}")
            return
        try:
            saved = layers.load_user_settings().workspace
            default_depth, exclude = saved.depth, tuple(saved.exclude)
        except layers.LayerError:
            default_depth, exclude = layers.DEFAULT_WORKSPACE_DEPTH, ()
        use = int(depth[0]) if depth else default_depth
        try:
            home = Path.home()
            names = folders.parse(query["path"][0])
            answer = (folders.stat if "stat" in query else folders.listing)(home, names, use, exclude)
        except folders.BadPath as exc:
            self._error(400, str(exc))
        except (folders.NotFound, RuntimeError):
            self._error(404, "no such folder")
        else:
            self._json(200, answer)

    def _user_default(self, body: dict) -> None:
        """"Set as default": `workspace.default` becomes the checkout path of the repository `repo` names in the
        request's snapshot (null clears it). The path is the server's own, never a request value, and the save is
        Your settings' save from the file's current hash."""
        repo = body.get("repo")
        if set(body) != {"repo"} or not (repo is None or isinstance(repo, str)):
            self._error(400, "send repo: a repository id, or null to clear the default")
            return
        value = None
        if repo is not None:
            ctx = self._snap.repos.get(repo) if 0 < len(repo) <= REPO_ID_MAX else None
            if ctx is None:
                self._error(404, "no such repository")
                return
            if not usable(ctx):
                self._error(409, f"{ctx.name} is not set up; only a live repository can be the default")
                return
            value = home_path(ctx.repo)
        try:
            base = config_edit.user_sha256()
        except config_edit.EditError as exc:
            self._error(400, str(exc))
            return
        self._user_save("/api/user-config/save", base, [{"key": ["workspace", "default"], "value": value}])

    def _user_save(self, path: str, base: str, changes: list) -> None:
        """Propose `changes` from `base`, and on the save route write them; answers the request either way."""
        self._json(*self._user_save_answer(path, base, changes))

    def _user_save_answer(self, path: str, base: str, changes: list) -> tuple[int, dict]:
        """`_user_save`'s answer as `(status, body)`, without sending it (the Azure remove route adds to it)."""
        packs = [(ctx.name, Path(ctx.cfg.path), ctx.repo) for ctx in self.server.live_contexts(self._snap)]
        try:
            proposal = config_edit.propose_user(base, changes, packs)
            if path == "/api/user-config/preview":
                return 200, proposal.as_dict()
            if proposal.errors:
                return 400, {**proposal.as_dict(), "error": "the change does not validate"}
            digest = config_edit.save_user(proposal) if proposal.changed else proposal.base_sha256
        except config_edit.Conflict as exc:
            return 409, {"error": str(exc)}
        except config_edit.EditError as exc:
            return 400, {"error": str(exc)}
        keys = [".".join(change["key"]) for change in changes]
        restart: list[str] = []
        rescanned = False
        if proposal.changed:
            for key in keys:
                if key not in restart and (key in RESTART_KEYS or (key in WORKSPACE_LIST_KEYS
                                                                   and not self.server.workspace)):
                    restart.append(key)
            rescanned = self.server.user_saved(keys)
            self.log_message("user config saved from the Settings page (sha256 %s)", digest[:12])
        return 200, {"ok": True, "sha256": digest, "restart": restart, "rescanned": rescanned}

    @staticmethod
    def _start_key(body: dict) -> str:
        module, item = _text(body, "module"), _text(body, "item")
        if (module is None) == (item is None):
            raise BadRequest("name exactly one of module and item")
        return f"module:{module}" if module is not None else str(item)

    def _start_worker(self, job: backlog.StartJob, ctx: RepoContext) -> None:
        """The slow part of a start, on its own thread, in the repository `ctx` the request named (the handler's
        `_ctx` belongs to the next request on a kept-alive connection by then)."""
        try:
            backlog.run_start(ctx.cfg, ctx.repo, job, spawn=self.server.spawn_run, config=ctx.config)
        except Exception:  # run_start has recorded the failure; the page shows it on the card
            sys.stderr.write("dashboard: " + traceback.format_exc().replace(self.server.token, "<token>"))

    def _body(self, max_body: int = MAX_BODY) -> dict | None:
        """The request's JSON object, or None after answering the error."""
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self.close_connection = True
            self._error(415, "send application/json")
            return None
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            self.close_connection = True
            self._error(411, "Content-Length is required")
            return None
        try:
            length = int(raw_length)
        except ValueError:
            length = -1
        if length < 0 or length > max_body:
            self.close_connection = True
            self._error(413 if length > max_body else 400, f"the body must be at most {max_body} bytes")
            return None
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except (ValueError, UnicodeDecodeError):
            body = None
        if not isinstance(body, dict):
            self._error(400, "the body must be a JSON object")
            return None
        return body

    # -- server-sent events
    def _events(self, quiet: bool = False, merged: bool = False) -> None:
        """Stream new events: the legacy path's are the default repository's alone, untagged; a prefixed path's are
        that repository's, and `merged`'s every live and missing repository's, each message tagged with `repo`.
        Each pass reads `server.snap` once; a repository that joins starts at its logs' current end, and one whose
        runs can't be read is skipped for that pass."""
        tagged = self._scoped or merged
        # per repository id: the resolved runs directory its offsets were taken in, and the offsets
        streams: dict[str, tuple[Path, dict[str, int]]] = {}
        # The starting point is fixed before the 200 goes out: a client that acts as soon as it sees the
        # response must get the events it causes, so nothing written after this line counts as old.
        for ctx in self._streamed(self._snap, merged):
            try:
                streams[ctx.id] = self._seed(ctx)
            except Exception:  # tried again on the next pass
                pass
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self._security_headers(API_CSP)
        self.end_headers()
        self.close_connection = True
        self.wfile.write(b": connected\n\n")
        self.wfile.flush()
        pinged = time.monotonic()
        last_sent: dict[tuple[str, str, str], float] = {}  # quiet only: when each session's activity last went out
        pending: dict[tuple[str, str, str], bytes] = {}  # quiet only: the newest activity message still waiting
        while not self.server.stopping.is_set():
            sent = False
            contexts = self._streamed(self.server.snap, merged)
            for gone in streams.keys() - {ctx.id for ctx in contexts}:
                del streams[gone]  # if it comes back, it starts again at its logs' end
            for ctx in contexts:
                repo = ctx.id if tagged else None
                for name, event in self._read(ctx, streams):  # reads only: a write error still ends the stream
                    if quiet and name != BACKLOG_LOG and event.get("type") == "agent_turn":
                        sent |= self._coalesce(ctx.id, repo, name, event, last_sent, pending)
                        continue
                    self.wfile.write(self._message(repo, name, event))
                    sent = True
            if pending:
                now = time.monotonic()
                for key in [k for k in pending if now - last_sent[k] >= QUIET_EVERY_S]:
                    self.wfile.write(pending.pop(key))
                    last_sent[key] = now
                    sent = True
            if last_sent:
                now = time.monotonic()
                for key in [k for k, at in last_sent.items() if k not in pending and now - at > QUIET_FORGET_S]:
                    del last_sent[key]
            if not sent and time.monotonic() - pinged > SSE_PING_S:
                self.wfile.write(b": ping\n\n")
                sent = True
            if sent:
                self.wfile.flush()
                pinged = time.monotonic()
            self.server.stopping.wait(self.server.battery.scaled(SSE_POLL_S))

    def _streamed(self, snap: Snapshot, merged: bool) -> list[RepoContext]:
        """The contexts a pass over `snap` streams, in map order: `merged`, every usable and every `missing` one;
        else this request's context, while it is either (the legacy default is sticky, so its id never moves)."""
        if merged:
            candidates = list(snap.repos.values())
        else:
            ctx = snap.repos.get(self._ctx.id)
            candidates = [ctx] if ctx is not None else []
        return [ctx for ctx in candidates if ctx.state == "missing" or usable(ctx)]

    @staticmethod
    def _root(ctx: RepoContext) -> Path:
        """The runs directory to stream for `ctx`: a missing one's is the directory it was built with; a usable
        one's is what its pack names, which `usable` has just checked is that same directory. May raise."""
        if ctx.state == "missing" and ctx.runs is not None:
            return ctx.runs
        return runs_root(ctx.repo)

    def _seed(self, ctx: RepoContext) -> tuple[Path, dict[str, int]]:
        """The runs directory to stream for `ctx`, resolved, and its offsets at its logs' current end. May raise."""
        root = self._root(ctx).resolve()
        offsets = {path.parent.name: self._size(path) for path in self._logs(root)}
        offsets[BACKLOG_LOG] = self._size(root / "backlog.jsonl")
        return root, offsets

    def _read(self, ctx: RepoContext, streams: dict[str, tuple[Path, dict[str, int]]]) -> list[tuple[str, dict]]:
        """`ctx`'s events since the last pass, as `(run id or BACKLOG_LOG, event)`. A repository not seen before
        in this stream, or whose runs directory is now another one, is first seeded at its logs' current end, so
        nothing older is replayed. Its files are untrusted input: anything raised costs it this pass only."""
        try:
            root = self._root(ctx).resolve()
            known = streams.get(ctx.id)
            if known is None or known[0] != root:
                streams.pop(ctx.id, None)
                known = streams[ctx.id] = self._seed(ctx)
                root = known[0]
            offsets = known[1]
            out = [(path.parent.name, event) for path in self._logs(root)
                   for event in self._new_events(path, offsets, path.parent.name)]
            out += [(BACKLOG_LOG, event) for event in self._new_events(root / "backlog.jsonl", offsets, BACKLOG_LOG)]
            return out
        except Exception:
            return []

    @staticmethod
    def _message(repo: str | None, run_id: str, event: dict) -> bytes:
        """One SSE message; tagged with `repo` unless it is None (the legacy stream's, byte for byte as before)."""
        body = {"run_id": run_id, "event": event} if repo is None else {"repo": repo, "run_id": run_id, "event": event}
        return b"data: " + _json_bytes(body) + b"\n\n"

    def _coalesce(self, ctx_id: str, repo: str | None, run_id: str, event: dict, last_sent: dict,
                  pending: dict) -> bool:
        """Turn one `agent_turn` into an `agent_activity` message (tagged with `repo` unless it is None): send it
        now when its session has been quiet for `QUIET_EVERY_S`, or keep it (replacing an older waiting one) for
        the stream loop to send. A session is keyed by its repository too, so one run id in two repositories never
        shares a slot. Returns whether it wrote anything."""
        key = (ctx_id, run_id, str(event.get("session_id")))
        message = self._message(repo, run_id, {
            "type": "agent_activity", "session_id": event.get("session_id"), "key": event.get("key"),
            "last_tool": event.get("last_tool"), "context_pct": event.get("context_pct"),
            "ts": event.get("ts")})
        now = time.monotonic()
        if key not in pending and (key not in last_sent or now - last_sent[key] >= QUIET_EVERY_S):
            self.wfile.write(message)
            last_sent[key] = now
            return True
        pending[key] = message
        return False

    @staticmethod
    def _size(path: Path) -> int:
        try:
            return path.stat().st_size
        except OSError:
            return 0

    @staticmethod
    def _logs(root: Path) -> list[Path]:
        if not root.is_dir():
            return []
        return [p for p in sorted(root.glob("*/events.jsonl"))
                if RUN_ID.fullmatch(p.parent.name) and not p.parent.is_symlink() and not p.is_symlink()]

    @staticmethod
    def _new_events(path: Path, offsets: dict[str, int], name: str) -> list[dict]:
        start = offsets.get(name, 0)
        try:
            size = path.stat().st_size
            if size < start:
                start = 0  # the log was replaced
            if size == start:
                return []
            with path.open("rb") as handle:
                handle.seek(start)
                chunk = handle.read(min(size - start, 1024 * 1024))
        except OSError:
            return []
        complete = chunk.rfind(b"\n") + 1
        offsets[name] = start + complete
        events = []
        for raw in chunk[:complete].split(b"\n"):
            try:
                event = json.loads(raw) if raw.strip() else None
            except ValueError:
                event = None
            if isinstance(event, dict):
                events.append(event)
        return events
