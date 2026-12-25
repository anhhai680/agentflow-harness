"""What a run does on the GitHub issue it started from: mark it when the run starts, link its pull request into the
issue's Development section once the PR is open, and release it when the run ends (the issue status proposal is
the module's spec).

A GitHub problem never fails, stops or blocks a run, the rule `hitl.notify` follows: a `GhError` or `OSError` is
recorded as an `issue_status_failed` event and the run goes on. Every call to the host goes through the repository's
`tracker` (`tracker_github` runs `gh` with an argv list, no shell, and holds the node-id check and the GraphQL
constant). The comment bodies are built from the run id, lane, branch, label and PR URL only, never from issue text.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from agentflow import integrations, integrations_run, layers, safeio, tracker
from agentflow.forge import HostError
from agentflow.state import TERMINAL

if TYPE_CHECKING:
    from agentflow.config import Config
    from agentflow.state import Run

COMMENT_FILE = "issue-comment.md"
LINK_FILE = "issue-link.md"
LABEL_DESCRIPTION = "agentflow is working on this issue"


def _failed(run: Run, action: str, exc: BaseException) -> None:
    run.emit("issue_status_failed", action=action, error=(str(exc) or type(exc).__name__)[:300])  # a retry per CI round


GHE_NO_CONFIG_LINE = ("This run's config could not be loaded, so its GitHub Enterprise connection is unknown; "
                      "nothing was sent.")


def _ghe_owed(run: Run, cfg: Config | None) -> bool:
    """The run's tracker is GitHub Enterprise and its writes are owed: the switch is off or no connection serves the
    repository (`integrations_run.ghe_off`, which counts a missing `cfg` as off)."""
    from agentflow import config_trust  # here: it imports config, which imports `integrations_run`

    return (config_trust.run_hosts(run).tracker == integrations.GHE
            and integrations_run.ghe_off(cfg, run.repo, run))


def _host(run: Run, cfg: Config | None) -> tracker.Tracker:
    """The run's tracker. A tracker whose switch is off raises `integrations.HostOff`, as `tracker.for_repo` does. A
    GitHub Enterprise or GitLab run with no `cfg` sends nothing: without a config its connection is unknown, so it
    raises `HostError` (`GHE_NO_CONFIG_LINE`, `integrations.GITLAB_NO_CONFIG`) and never falls back to GitHub."""
    if cfg is None:
        from agentflow import config_trust  # here: it imports config, which imports `integrations_run`

        hosts = config_trust.run_hosts(run)
        if integrations.GHE in (hosts.forge, hosts.tracker):
            raise HostError(GHE_NO_CONFIG_LINE)
        if hosts.forge in integrations.GITLAB_KINDS:  # a GitLab forge and tracker always go together
            raise HostError(integrations.GITLAB_NO_CONFIG)
        # no config could be loaded: the live switches decide, and an unreadable user file fails closed
        try:
            if not integrations_run.switches().github:
                raise integrations.HostOff("github")
        except layers.LayerError as exc:
            raise integrations.HostOff("github") from exc
    return tracker.for_repo(run.repo, cfg)


def _boards(cfg: Config | None) -> bool:
    return getattr(cfg, "hosts", integrations.GITHUB_ONLY).tracker == "azure_boards"


def _boards_claim(run: Run) -> dict | None:
    """The run's claim row when the claim lives on the work item (`where: boards`): it did the tag, the move and the
    comment, so `mark` and `release` write nothing."""
    row = run.state.get("claim")
    return row if isinstance(row, dict) and row.get("where") == "boards" else None


def _add_label(run: Run, number: str, label: str, cfg: Config | None = None) -> bool:
    """Add `label` to the issue, creating it first when GitHub does not have it. False after a failure was recorded."""
    try:
        host = _host(run, cfg)  # a host whose switch is off raises `HostOff`: a recorded failure
    except HostError as exc:
        _failed(run, "mark", exc)
        return False
    if integrations_run.tracker_unbuilt(run, host, "add_label"):
        return False
    try:
        host.add_label(run.repo, number, label)
        return True
    except (HostError, OSError) as exc:
        if "not found" not in str(exc):
            _failed(run, "mark", exc)
            return False
    try:
        host.create_label(run.repo, label, LABEL_DESCRIPTION)
    except (HostError, OSError) as exc:
        _failed(run, "label_create", exc)
        return False
    try:
        host.add_label(run.repo, number, label)
    except (HostError, OSError) as exc:
        _failed(run, "mark", exc)
        return False
    return True


def _move(run: Run, host: tracker.Tracker, number: str) -> None:
    """The state move of a Boards run that holds no claim (the claim makes it in its own patch): its own patch under the
    revision test, one re-read after a conflict. `work_item_moved`, or `work_item_not_moved` with the reason."""
    try:
        for attempt in range(2):
            item = host.read_item(number)
            move = host.move(item)
            if not move.ops:
                if move.reason:
                    run.emit("work_item_not_moved", issue=number, reason=move.reason)
                return
            try:
                host.patch_item(number, item.rev, move.ops)
            except HostError as exc:
                if getattr(exc, "kind", "") != "conflict" or attempt:
                    raise
                continue
            run.emit("work_item_moved", issue=number, to=move.to_state, **{"from": move.from_state})
            return
    except (HostError, OSError, ValueError) as exc:
        _failed(run, "move", exc)


def mark(cfg: Config, run: Run) -> None:
    """Label the run's issue and say on it that the run has begun. Nothing happens without an issue or a label."""
    number = (run.state.get("params") or {}).get("issue")
    boards = _boards(cfg)
    label = cfg.azure_boards.in_progress_tag if boards else cfg.issues.in_progress_label
    if not number:
        return
    number = str(number)
    if boards:
        run.refresh()
        claim = _boards_claim(run)
        if claim is not None:  # the claim did the tag, the move and the comment
            run.emit("issue_marked", issue=number, label=str(claim.get("tag") or label), commented=bool(claim.get("comment")))
            return
        try:
            host = _host(run, cfg)
        except HostError as exc:
            _failed(run, "mark", exc)
            return
        marked = bool(label) and _add_label(run, number, label, cfg)
        _move(run, host, number)
        if not marked:
            return
    elif not label or not _add_label(run, number, label, cfg):
        return
    commented = False
    if cfg.issues.comment:
        body = (f"agentflow run `{run.id}` ({run.state.get('pipeline')}) is working on this issue, "
                f"on branch `{run.state.get('branch')}`.\n\n"
                f"The `{label}` label comes off when the run ends.\n")
        try:
            path = run.dir / COMMENT_FILE
            safeio.write_text(path, body)
            host = tracker.for_repo(run.repo, cfg)
            if not integrations_run.tracker_unbuilt(run, host, "comment"):
                host.comment(run.repo, number, path)
                commented = True
        except (HostError, OSError, ValueError) as exc:
            _failed(run, "comment", exc)
    run.emit("issue_marked", issue=number, label=label, commented=commented)


def release(run: Run, cfg: Config | None = None) -> None:
    """Remove the label `mark` added, once the run has ended. A GitHub failure is logged, never raised. A removal on a
    host that is off is owed, GitHub Enterprise's like GitHub's (the sweep does it later); a GitHub Enterprise run with no
    config sends nothing and owes it."""
    run.refresh()
    if run.state["status"] not in TERMINAL:
        return
    events = run.events.read()
    marked = next((e for e in events if e["type"] == "issue_marked"), None)
    if marked is None or any(e["type"] == "issue_released" for e in events):
        return
    if _boards_claim(run) is not None:  # the claim's release took the tag off
        return
    number, label = str(marked["issue"]), str(marked["label"])
    if _ghe_owed(run, cfg):  # GitHub Enterprise is off or has no connection: the label stays, the sweep removes it
        integrations_run.owe(run, integrations.GHE, "issue_label_remove", number, label=label)
        return
    try:
        host = _host(run, cfg)
        if integrations_run.tracker_unbuilt(run, host, "remove_label"):
            return
        host.remove_label(run.repo, number, label)
    except integrations.HostOff as exc:
        if exc.host in ("github", integrations.GHE):  # the host is off: the label stays until the sweep is let in
            integrations_run.owe(run, exc.host, "issue_label_remove", number, label=label)
        else:
            _failed(run, "release", exc)
        return
    except (HostError, OSError) as exc:
        _failed(run, "release", exc)
        return
    run.emit("issue_released", issue=number, label=label)


# --------------------------------------------------------------------------- link


def _comment_link(run: Run, number: str, url: str, host: tracker.Tracker) -> str:
    """An epic gets a comment with the PR's URL instead of a link, which would close it on merge."""
    body = (f"agentflow run `{run.id}` opened {url} for this issue.\n\n"
            "This issue has an epic label, so the pull request is not linked as closing it: "
            "merging it won't close this issue.\n")
    path = run.dir / LINK_FILE
    safeio.write_text(path, body)
    host.comment(run.repo, number, path)
    return "comment"


def link(run: Run, cfg: Config | None = None) -> None:
    """Put the run's PR in its issue's Development section, or comment on an epic. A GitHub failure is logged,
    never raised, and no config key turns it off."""
    run.refresh()
    params = run.state.get("params") or {}
    if not params.get("issue"):
        return
    events = run.events.read()
    opened = [e for e in events if e["type"] == "pr_opened"]
    if not opened or any(e["type"] == "issue_linked" for e in events):
        return
    number, url = str(params["issue"]), str(opened[-1]["url"])
    epic = bool(params.get("issue_epic")) and not _boards(cfg)  # a relation never completes a work item
    try:
        host = _host(run, cfg)
        if integrations_run.tracker_unbuilt(run, host, "comment" if epic else "link_pr"):
            return
        how = _comment_link(run, number, url, host) if epic else host.link_pr(run.repo, number, url)
    except (HostError, OSError, ValueError, RecursionError) as exc:  # RecursionError: absurdly nested JSON
        _failed(run, "link", exc)
        return
    run.emit("issue_linked", issue=number, pr=url, how=how)
