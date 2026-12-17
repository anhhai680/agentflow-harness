"""The CLI's shared context: which repository a command runs in, its pack and config, who is acting, which errors
are printed as `error:` lines, and the `--all` fan-out over the workspace. Moved out of `flow.py`; `flow` imports
these names back, so `flow.<name>` is the same object."""

from __future__ import annotations

import argparse
import getpass
import os
import shlex
import subprocess
from pathlib import Path


def repo_root(start: Path) -> Path:
    """The main checkout containing `start`, even when `start` is inside a linked worktree."""
    from agentflow.pack import main_checkout

    return main_checkout(start)


def _find_repo() -> Path:
    """The main checkout holding the working directory: the one place the CLI looks for the pack."""
    from agentflow.config import ConfigError

    try:
        return repo_root(Path.cwd())
    except (subprocess.CalledProcessError, OSError):
        raise ConfigError("", "not inside a git checkout") from None


def _pack_config() -> Path:
    """The repository's pack: `<main checkout>/.agentflow/config.yaml` (`PackError` when there is none)."""
    from agentflow.pack import pack_config

    return pack_config(_find_repo())


def _load_cfg(args: argparse.Namespace):
    from agentflow.config import load_config

    return load_config(Path(args.config) if getattr(args, "config", None) else _pack_config())


def _by(args: argparse.Namespace) -> str:
    return args.by or getpass.getuser()


def _human_errors() -> tuple[type[Exception], ...]:
    from agentflow.config import ConfigError
    from agentflow.events import EventError
    from agentflow.forge import HostError
    from agentflow.gitops import GitError
    from agentflow.hitl import NotWaiting
    from agentflow.pack import PackError
    from agentflow.pipeline import RunLocked
    from agentflow.run_control import ControlError
    from agentflow.slots import SlotsFull
    from agentflow.state import RunNotFound

    return (RunNotFound, NotWaiting, EventError, ConfigError, PackError, ValueError, GitError, HostError, RunLocked,
            ControlError, SlotsFull)


def _workspace_or_error():
    """The user's `RepoSet`, or None after printing why there is none."""
    from agentflow import layers, repo_set

    try:
        return repo_set.from_user_config()
    except (repo_set.NoWorkspace, layers.LayerError) as exc:
        print(f"error: {exc}")
        return None


def _host_line(path: Path) -> str | None:
    """The `host:` line of the repository at `path` (its forge and tracker, and why it is parked); None when its pack
    cannot be read: the command's own error says so."""
    from agentflow.config import load_config
    from agentflow.pack import pack_config
    from agentflow.repo_context import host_line, parked_line

    try:
        cfg = load_config(pack_config(path))
        return host_line(cfg.hosts, parked_line(cfg, path))
    except Exception:  # a header line must never end the loop
        return None


def _run_all(args: argparse.Namespace) -> int:
    """`--all`: the command's own function, once in each live repository of the workspace. It is not a refactor of
    any command: the working directory is the repository, and a command that fails prints its own error and counts
    toward the exit code without stopping the others."""
    from agentflow.doctor import printable

    for given, why in ((args.chdir, "-C: it runs in each repository of your workspace"),
                       (getattr(args, "config", None), "--config: each repository uses its own pack"),
                       (getattr(args, "watch", False), "--watch: a live view shows one repository"),
                       (getattr(args, "run", None), "a run id: a run belongs to one repository")):
        if given:
            print(f"error: --all cannot be combined with {why}")
            return 1
    found = _workspace_or_error()
    if found is None:
        return 1
    start = Path.cwd()
    failed = False
    for n, repo in enumerate(found.repos):
        if n:
            print()
        print(f"== {printable(repo.name)} (-C {shlex.quote(printable(repo.path))}) ==")
        if repo.state != "live":
            print("not set up: no .agentflow/config.yaml here (run agentflow init in it)")
            continue
        try:
            os.chdir(repo.path)
            line = _host_line(repo.path)
            if line:
                print(printable(line))
            if args.func(argparse.Namespace(**{**vars(args), "all_repos": False})):
                failed = True
        except Exception as exc:  # one repository's failure is one line, never the end of the others
            print(f"error: {printable(repo.name)}: {type(exc).__name__}: {printable(exc)}")
            failed = True
        finally:
            os.chdir(start)
    if found.skipped:
        print()
    for skip in found.skipped:
        print(f"skipped {printable(skip.entry)}: {printable(skip.reason)}")
    return 1 if failed else 0
