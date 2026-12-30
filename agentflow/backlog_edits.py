"""A person's edits of `backlog.yml` in the working tree, from the command line and from the page, and freeing a claim
by hand. Nothing here commits.

It never imports `backlog`, which takes `FILE_LOCK` from here for the one page edit it keeps (`add_issue_item`).
"""

from __future__ import annotations

import re
import threading
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Literal

from agentflow import (
    backlog_file, claim_sync, claims, claims_boards, finished, intake, module_queue, sources, work_source,
)
from agentflow.backlog_cards import Invalid, Refused
from agentflow.backlog_file import BacklogItem
from agentflow.config import check_lane
from agentflow.forge import HostError
from agentflow.gitops import fetch_remote_branch
from agentflow.state import TERMINAL, list_runs

if TYPE_CHECKING:
    from agentflow.config import Config

FILE_LOCK = threading.Lock()  # one page edit of the backlog file at a time: its sha check, read and write are one step


# --------------------------------------------------------------------------- the backlog file from the command line

NEEDS_BACKLOG = "this needs work_source kind backlog (it is {noun} here)"
SET_KEYS = tuple(k for k in backlog_file.KEYS if k != "id")


def file_path(cfg: Config, repo: Path) -> Path:
    path = work_source.file(cfg, repo) if work_source.kind(cfg) == "backlog" else None
    if path is None:
        raise Invalid(NEEDS_BACKLOG.format(noun=work_source.noun(cfg)))
    return path


def _comma_list(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _positive(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise Invalid(f"issue must be a positive whole number, not {value!r}") from None
    if number < 1:
        raise Invalid(f"issue must be a positive whole number, not {value!r}")
    return number


def set_item(cfg: Config, repo: Path, item_id: str, pairs: list[str]) -> list[str]:
    """`set <id> key=value...`: edit the item in the backlog file in the working tree (not committed). All pairs are
    read before the file is touched. Raises `Invalid`, `Refused` (closing a live run's item) or `EditRefused`."""
    path = file_path(cfg, repo)
    fields: dict[str, object] = {}
    for pair in pairs:
        key, equals, value = pair.partition("=")
        if not equals:
            raise Invalid(f"{pair!r} is not key=value")
        if key not in SET_KEYS:
            raise Invalid(f"set takes the keys {', '.join(SET_KEYS)}, not {key!r}")
        if key in fields:
            raise Invalid(f"{key} is given twice")
        if key == "status" and not value:
            raise Invalid("status cannot be empty: it is one of " + ", ".join(backlog_file.STATUSES))
        if key == "depends_on":
            fields[key] = _comma_list(value)
        elif key == "issue":
            fields[key] = _positive(value) if value else None
        else:
            fields[key] = value
    if not fields:
        raise Invalid("nothing to set: give key=value pairs")
    _refuse_closing_live(cfg, repo, item_id, fields)
    was = _status_of(cfg, repo, item_id)
    backlog_file.set_fields(path, item_id, fields)
    lines = [f"{item_id}: set {', '.join(fields)} in {path.name} (not committed)"]
    if fields.get("status") in REOPENED:
        lines += release_on_reopen(cfg, repo, item_id, was)
    return lines


def set_status(cfg: Config, repo: Path, item_id: str, status: str) -> list[str]:
    """`done` and `undone` on a backlog pack: `set <id> status=<status>`. `done` is refused while the item has a
    live run, as for the other work sources; it never touches `runs/done_marks.json`."""
    repo = Path(repo)
    path = file_path(cfg, repo)
    if status == "done":
        _refuse_live(cfg, repo, item_id)
    was = _status_of(cfg, repo, item_id)
    backlog_file.set_fields(path, item_id, {"status": status})
    lines = [f"{item_id}: status set to {status} in {path.name} (not committed)"]
    if status in REOPENED:
        lines += release_on_reopen(cfg, repo, item_id, was)
    return lines


# --------------------------------------------------------------------------- claims: a person frees one

REOPENED = ("ready", "backlog")  # the statuses a `done` item is reopened to


def _status_of(cfg: Config, repo: Path, item_id: str) -> str:
    """The status of `item_id` in the backlog file in the working tree now, or "" when it is not there."""
    try:
        found = work_source.item(cfg, Path(repo), item_id)
    except Exception:  # the edit that follows says what is wrong with the file
        return ""
    return found.status if found is not None else ""


def _by(held: claims.Claim) -> str:
    """Who holds `held`, for a line a person reads: only validated fields, one line, cut short."""
    return claim_sync._cut(f"{held.by} ({held.phase}, {held.status})")


def _local_runs(repo: Path, held) -> list[str]:
    """The lines about this clone's runs whose claim row `held` accepts (unreleased, not lost): a live run's next
    change to the claim stops it with `claim_lost`, a finished run makes none."""
    lines: list[str] = []
    for run in list_runs(repo):
        try:
            row = run.refresh().get("claim")
        except Exception:  # one unreadable run is not a reason to look at no other
            continue
        if not isinstance(row, dict) or row.get("released") or row.get("lost") or not held(run, row):
            continue  # not this claim, or one the run already lost or let go
        if run.state["status"] in TERMINAL:
            lines.append(f"run {run.id} ({run.state['status']}) holds this claim here but makes no more changes "
                         "to it")
        else:
            lines.append(f"run {run.id} holds this claim here: its next change stops it with claim_lost")
    return lines


def _boards_number(cfg: Config, repo: Path, item_id: str | None, work_item: str | None) -> str | None:
    """The work item to free: `work_item` as given, or the `issue:` of backlog item `item_id` on an Azure Boards
    tracker, else None (a git claim). Refused when `work_item` is given on any other tracker."""
    boards = cfg.hosts.tracker == "azure_boards"
    if work_item is not None:
        if not boards:
            raise Refused("--work-item needs an azure_boards tracker")
        return str(work_item)
    if not boards or not item_id:
        return None
    try:
        found = work_source.item(cfg, Path(repo), item_id)
    except Exception:  # the git path says what is wrong with the file
        return None
    return str(found.issue) if found is not None and found.issue else None


def _release_work_item(cfg: Config, repo: Path, raw: str) -> list[str]:
    try:
        number = intake.issue_number(raw, boards=True)
    except ValueError as exc:
        raise Refused(f"could not free the claim on AB#{raw}: {claim_sync._cut(exc)}") from exc
    try:
        lines = claims_boards.release_item(cfg, repo, number)
    except HostError as exc:  # an `AdoError`: its `kind` is a fixed word
        raise Refused(f"could not free the claim on AB#{number}: {getattr(exc, 'kind', 'failed')}") from exc
    return lines + _local_runs(
        repo, lambda run, row: row.get("where") == "boards" and str(row.get("work_item")) == number)


def release_item(cfg: Config, repo: Path, item_id: str | None, *, work_item: str | None = None) -> list[str]:
    """`backlog release <id>` or `backlog release --work-item N`: free the claim on `item_id` on `origin`, whoever
    holds it and however old it is (an unreadable one too). The lines to print: the claimant, and, when a run of this
    clone holds that claim (its `state["claim"]` names the item, is unreleased and not lost, and is this run's or this
    sha's), that a live run's next change to the claim stops it with `claim_lost` (a finished run makes none);
    `no claim on <id>` when there was none. On an Azure Boards tracker, `work_item` (or an `item_id` whose item has an
    `issue:`) frees the work item's claim instead (`claims_boards.release_item`), in any work source. `Invalid`
    outside a `backlog` pack (git claims), `ValueError` for a bad id and `Refused` when `origin` or Azure Boards can't
    be reached or another claim took the ref meanwhile."""
    repo = Path(repo)
    number = _boards_number(cfg, repo, item_id, work_item)
    if number is not None:
        return _release_work_item(cfg, repo, number)
    file_path(cfg, repo)
    try:
        freed = claims.release_item(cfg, repo, item_id)
    except claims.ClaimError as exc:
        raise Refused(f"could not free the claim on {item_id}: {claim_sync._cut(exc)}") from exc
    if freed is None:
        return [f"no claim on {item_id}"]
    if freed.unreadable:
        lines = [f"{item_id}: released an unreadable claim ({claim_sync._cut(freed.unreadable)})"]
    else:
        by, run_id, phase, status, updated = (claim_sync._cut(getattr(freed, key))
                                              for key in ("by", "run", "phase", "status", "updated"))
        lines = [f"{item_id}: released the claim of {by} (run {run_id}, {phase}, {status}, updated {updated})"]
    return lines + _local_runs(
        repo, lambda run, row: row.get("item") == item_id and (run.id == freed.run or row.get("sha") == freed.sha))


def release_on_reopen(cfg: Config, repo: Path, item_id: str, was: str) -> list[str]:
    """After an item that was `done` (`was`) becomes `ready` or `backlog`: free its claim when the claim is a finished
    one, the claim of the pack's last phase on an item that is `done` in the file at `origin/<fork_from>`. Any other
    claim stays, and the line says whose it is (`left claim of <by> (<phase>, <status>)`). The lines to print; `[]`
    when there is no claim or the item was not `done` (origin is not asked then). Never raises: a claim that can't be
    read or freed is a line."""
    if was != "done":
        return []
    repo = Path(repo)
    try:
        if not claims.enabled(cfg, repo):
            return []
        held = claims.read(cfg, repo, item_id)
    except Exception as exc:
        return [f"{item_id}: could not read the claim on origin ({claim_sync._cut(exc)}); it was left as it is"]
    if held is None:
        return []
    try:
        if held.unreadable:
            return [f"{item_id}: left an unreadable claim ({claim_sync._cut(held.unreadable)}): "
                    f"agentflow backlog release {item_id} frees it"]
        fetch_remote_branch(repo, cfg.project.fork_from)
        if held.phase == list(cfg.phases)[-1] and item_id in claim_sync._merged_ids(cfg, repo):
            claims.release(cfg, repo, held)
            return [f"{item_id}: released the finished claim of {_by(held)}"]
        return [f"{item_id}: left claim of {_by(held)}; agentflow backlog release {item_id} frees it"]
    except Exception as exc:
        return [f"{item_id}: could not free the claim of {_by(held)} ({claim_sync._cut(exc)}); it was left"]


def _spec_file(repo: Path, spec: str) -> str:
    """`spec` (a path inside `repo`, as the command line gave it) when it is a regular file reached through no
    symlink; the heading text is read from it by the caller. `Invalid` otherwise."""
    pure = PurePosixPath(spec)
    if not spec or spec != str(pure) or ".." in pure.parts or backlog_file.bad_path(spec):
        raise Invalid(f"--spec must be a path inside the repository, not {spec!r}")
    why = backlog_file.path_problem(Path(repo), spec)
    if why is not None:
        raise Invalid(f"--spec {spec} {why}")
    at = Path(repo) / spec
    if not at.is_file():
        raise Invalid(f"--spec {spec} is not a file")
    return str(pure)


def _spec_id(cfg: Config, spec: str) -> str:
    """The module id a spec file stands for: the `{module}` of `project.docs.spec_file` when the file name fits it,
    else the file's lowercased slug stem. `Invalid` when that is not a module id."""
    name = PurePosixPath(spec).name
    pattern = re.escape(cfg.project.spec_file).replace(re.escape("{module}"), "(?P<module>.+)")
    found = re.fullmatch(pattern, name)
    if found:
        derived = found.group("module")
    else:
        derived = re.sub(r"[^a-z0-9_-]+", "-", PurePosixPath(name).stem.lower()).strip("-")
    if sources.MODULE_ID.fullmatch(derived) is None or len(derived) > backlog_file.ID_MAX:
        raise Invalid(f"cannot make an item id from {name}: give one (a lowercase slug, at most "
                      f"{backlog_file.ID_MAX} characters)")
    return derived


def _spec_title(repo: Path, spec: str) -> str:
    try:
        header = sources.read_header(Path(repo) / spec)
    except OSError as exc:
        raise Invalid(f"cannot read {spec}: {exc}") from None
    for line, _ in sources.spec_header(header):
        if line.startswith("# "):
            return line[2:].strip()[: backlog_file.TITLE_MAX].rstrip()
    return ""


def add_item(cfg: Config, repo: Path, item_id: str | None, *, spec: str | None = None, title: str | None = None,
             lane: str = "", status: str = "backlog", depends_on: str = "", issue: str | None = None,
             notes: str = "") -> list[str]:
    """`add [<id>] [--spec PATH] ...`: append an item to the backlog file in the working tree (not committed). With
    `--spec` the id and title come from the spec unless given. Raises `Invalid`, `Refused` or `EditRefused`."""
    repo = Path(repo)
    path = file_path(cfg, repo)
    if spec is not None:
        spec = _spec_file(repo, spec)
        item_id = item_id or _spec_id(cfg, spec)
        title = title if title is not None else _spec_title(repo, spec)
    if not item_id:
        raise Invalid("give an item id, or --spec")
    if not title:
        raise Invalid("give --title (the spec has no '# ' heading)" if spec else "give --title")
    item = BacklogItem(id=item_id, deps=_comma_list(depends_on), title=title, lane=lane, status=status,
                       spec=spec or "", issue=_positive(issue) if issue else None, notes=notes)
    _refuse_closing_live(cfg, repo, item_id, {"status": status})
    backlog_file.append_item(path, item)
    return [f"{item_id}: added to {path.name} as {status} (not committed)"]


def _refuse_live(cfg: Config, repo: Path, item_id: str) -> None:
    """`Refused` while the item `item_id` has a live module-lane run (the run the Board ties to its card)."""
    run = module_queue.feature_runs(cfg, repo).get(item_id)
    if run is not None and run.state["status"] in module_queue._LIVE:
        raise Refused(f"{item_id} has a live run, {run.id} ({run.state['status']}); cancel it first or let it finish")


def fix_done(cfg: Config, repo: Path, dry_run: bool) -> list[str]:
    """`validate --fix` for the backlog file: set `status: done` on each open item that `validate` warns is done by
    its runs. The lines to print: `<id>: status set to done` for each (also on a `dry_run`, which writes nothing), or
    `skipped <id>: <why>` when the file cannot take the edit. `[]` outside a `backlog` pack."""
    repo = Path(repo)
    path = work_source.file(cfg, repo) if work_source.kind(cfg) == "backlog" else None
    if path is None:
        return []
    try:
        done = finished.recorded(repo, hand_marks=False)  # as `validate` reads it: a backlog file has no marks
    except (OSError, ValueError):
        return []
    lines = []
    for item in work_source.all_items(cfg, repo):
        if item.status not in backlog_file.OPEN or item.id not in done:
            continue
        if not dry_run:
            try:
                backlog_file.set_fields(path, item.id, {"status": "done"})
            except backlog_file.EditRefused as exc:
                lines.append(f"skipped {item.id}: {exc}")
                continue
        lines.append(f"{item.id}: status set to done")
    return lines


# --------------------------------------------------------------------------- the backlog file from the page

EDIT_KEYS = ("title", "lane", "status", "depends_on", "issue", "spec", "notes")


def sha_arg(sha: Any) -> str:
    if not isinstance(sha, str):
        raise Invalid("sha256 must be the sha-256 of backlog.yml the page read")
    return sha


def _edit_value(cfg: Config, repo: Path, key: str, value: Any) -> object:
    """`value` for the item key `key` from the page, checked for its type: `Invalid` otherwise, before the file is
    touched (`backlog_file` checks the item as a whole)."""
    if key not in EDIT_KEYS:
        raise Invalid(f"{key!r} is not a key the page edits: it edits {', '.join(EDIT_KEYS)}")
    if key == "depends_on":
        if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
            raise Invalid("depends_on must be a list of item ids")
        return list(dict.fromkeys(v.strip() for v in value))
    if key == "issue":
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise Invalid("issue must be a positive whole number, or null")
        return value
    if not isinstance(value, str):
        raise Invalid(f"{key} must be text")
    if key in ("title", "status") and not value.strip():
        raise Invalid(f"{key} must not be empty")
    if key == "status" and value not in backlog_file.STATUSES:
        raise Invalid("status must be one of " + ", ".join(backlog_file.STATUSES))
    if key == "lane" and value:
        try:
            check_lane(cfg, value)
        except ValueError:
            raise Invalid(f"lane {value!r} is not a lane: it is one of {', '.join(cfg.lanes)}") from None
    if key == "spec" and value:
        if backlog_file.bad_path(value):
            raise Invalid(f"spec must be a path inside the repository, not {value[:80]!r}")
        why = backlog_file.path_problem(Path(repo), value)
        if why is not None:
            raise Invalid(f"spec {value} {why}")
    return value


def _edit_fields(cfg: Config, repo: Path, fields: Any) -> dict[str, object]:
    if not isinstance(fields, dict):
        raise Invalid("fields must be an object")
    return {str(k): _edit_value(cfg, repo, str(k), v) for k, v in fields.items()}


def _refuse_closing_live(cfg: Config, repo: Path, item_id: str, fields: dict[str, object]) -> None:
    if fields.get("status") in ("done", "dropped"):
        _refuse_live(cfg, repo, item_id)


def add_file_item(cfg: Config, repo: Path, item: dict, sha: str) -> str:
    """Append an item to the backlog file in the work tree (nothing is committed) and return the file's new sha-256.
    `item` holds `id` and `EDIT_KEYS`; an empty `id` or `title` comes from `item["spec"]` as `backlog add --spec`
    derives it. `Invalid` for a bad key or value, `Refused` for `done`/`dropped` on an id with a live run,
    `backlog_file.Stale` when the file's bytes do not hash to `sha`, `backlog_file.EditRefused` when the file
    cannot take the item."""
    repo = Path(repo)
    path = file_path(cfg, repo)
    sha = sha_arg(sha)
    if not isinstance(item, dict):
        raise Invalid("item must be an object")
    item_id = item.get("id")
    if item_id is None:
        item_id = ""
    if not isinstance(item_id, str):
        raise Invalid("id must be text")
    # an empty value is a value not given: `id` and `title` then come from the spec, `status` is `backlog`
    fields = _edit_fields(cfg, repo, {k: v for k, v in item.items() if k != "id" and v not in ("", None)})
    title = str(fields.get("title") or "")
    spec = str(fields.get("spec") or "")
    if spec and (not item_id or not title):
        spec = _spec_file(repo, spec)
        item_id = item_id or _spec_id(cfg, spec)
        title = title or _spec_title(repo, spec)
    if not item_id:
        raise Invalid("give an id, or a spec to take it from")
    if not title:
        raise Invalid("give a title (the spec has no '# ' heading)" if spec else "give a title")
    status = str(fields.get("status") or "backlog")
    deps, issue = fields.get("depends_on"), fields.get("issue")
    new = BacklogItem(id=item_id, deps=deps if isinstance(deps, list) else [], title=title,
                      lane=str(fields.get("lane") or ""), status=status, spec=spec,
                      issue=issue if isinstance(issue, int) else None, notes=str(fields.get("notes") or ""))
    with FILE_LOCK:
        _refuse_closing_live(cfg, repo, item_id, {"status": status})
        return backlog_file.append_item(path, new, expect_sha=sha)


def edit_item(cfg: Config, repo: Path, item_id: str, fields: dict, sha: str) -> tuple[str, list[str]]:
    """Set `fields` (`EDIT_KEYS` only) of the item `item_id` in the work tree's backlog file (nothing is committed)
    and return the file's new sha-256, and the lines `release_on_reopen` has when a `done` item became `ready` or
    `backlog`. The errors are those of `add_file_item`."""
    repo = Path(repo)
    path = file_path(cfg, repo)
    sha = sha_arg(sha)
    if not isinstance(item_id, str) or not item_id:
        raise Invalid("id must be an item id")
    checked = _edit_fields(cfg, repo, fields)
    if not checked:
        raise Invalid("nothing to set: send the fields to change")
    with FILE_LOCK:
        _refuse_closing_live(cfg, repo, item_id, checked)
        was = _status_of(cfg, repo, item_id)
        new_sha = backlog_file.set_fields(path, item_id, checked, expect_sha=sha)
    notes = release_on_reopen(cfg, repo, item_id, was) if checked.get("status") in REOPENED else []
    return new_sha, notes  # the claim is freed outside the lock: it waits on the network


def move(cfg: Config, repo: Path, item_id: str, direction: Literal["up", "down"], sha: str) -> str:
    """Swap the item `item_id` with the nearest open item above or below it in the work tree's backlog file (nothing
    is committed; `backlog_file.move_item`) and return the file's new sha-256. `Invalid` for a bad id or direction;
    `backlog_file.Stale` and `backlog_file.EditRefused` as `add_file_item` says."""
    repo = Path(repo)
    path = file_path(cfg, repo)
    sha = sha_arg(sha)
    if not isinstance(item_id, str) or not item_id:
        raise Invalid("id must be an item id")
    if direction not in ("up", "down"):
        raise Invalid("direction must be up or down")
    with FILE_LOCK:
        return backlog_file.move_item(path, item_id, up=direction == "up", expect_sha=sha)
