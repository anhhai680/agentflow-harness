#!/usr/bin/env python3
"""PostToolUse hook for Write, Edit and NotebookEdit.

- An edit under `.agentflow/` runs `bin/agentflow validate`; anything but "0 warnings" is shown to
  Claude (exit 2: the edit already happened, so this reports rather than blocks).
- The first edit in a session to a file of the pack's security overlay (`overlays.security.when_paths`)
  reminds Claude to plan and review the change with `security-and-hardening` and `security-auditor`.

Inside an agentflow run `.agentflow/**` is forbidden and the overlay applies by itself, so the hook
does nothing there.
"""
import json
import os
import re
import subprocess
import tempfile

import hooklib


def overlay_paths(config_text):
    m = re.search(r"security:\s*\n\s*when_paths:\s*\[([^\]]*)\]", config_text)
    return {p.strip().strip("'\"") for p in m.group(1).split(",") if p.strip()} if m else set()


def validate(root):
    try:
        out = subprocess.run([os.path.join(root, "bin", "agentflow"), "validate"], cwd=root,
                             capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    text = (out.stdout + out.stderr).strip()
    if out.returncode == 0 and "(0 warnings)" in text:
        return None
    return "`agentflow validate` must print \"0 warnings\" after a config edit; it printed:\n" + text[-3000:]


def remind_once(session, rel):
    marker_dir = os.path.join(tempfile.gettempdir(), "claude-security-overlay", re.sub(r"[^A-Za-z0-9_-]", "_", session))
    marker = os.path.join(marker_dir, rel.replace(os.sep, "__"))
    if os.path.exists(marker):
        return False
    try:
        os.makedirs(marker_dir, exist_ok=True)
        open(marker, "w").close()
    except OSError:
        pass
    return True


def main():
    payload = hooklib.read_payload()
    if not payload or hooklib.in_agentflow_run():
        return
    tool_input = payload.get("tool_input") or {}
    path = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
    root = os.path.realpath(hooklib.project_dir(payload))
    full = os.path.realpath(os.path.join(root, path))
    if not path or os.path.commonpath([root, full]) != root:
        return
    rel = os.path.relpath(full, root).replace(os.sep, "/")
    if rel.startswith(".agentflow/"):
        problem = validate(root)
        if problem:
            hooklib.block(problem)
        return
    try:
        with open(os.path.join(root, ".agentflow", "config.yaml"), encoding="utf-8") as f:
            paths = overlay_paths(f.read())
    except OSError:
        return
    if rel in paths and remind_once(payload.get("session_id") or "none", rel):
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": (
            f"{rel} is in the pack's security overlay (CLAUDE.md, Invariants). Plan and review this change "
            "with the security-and-hardening skill and the security-auditor agent.")}}))


if __name__ == "__main__":
    main()
