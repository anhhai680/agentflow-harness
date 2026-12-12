#!/usr/bin/env python3
"""PreToolUse hook: stop source files from crossing MAX_LINES.

- Blocks (exit 2, stderr goes to Claude) a Write/Edit whose result is over
  MAX_LINES when the file was not over it before: a new file, or one that
  would cross the limit.
- Only warns (exit 0, JSON output) when a file that is already over the limit
  grows, so existing large files stay editable while they wait for a split.
- Shrinking or same-size edits are silent. Any other problem fails open.
"""
import json
import os
import sys

MAX_LINES = 1000
CODE_EXT = {".py", ".js", ".mjs", ".ts", ".tsx", ".html", ".css", ".sh"}


def count_lines(text):
    """Same count as `wc -l`, plus a final line with no trailing newline."""
    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") else 1)


try:
    payload = json.load(sys.stdin)
except json.JSONDecodeError:
    sys.exit(0)

tool_name = payload.get("tool_name", "")
tool_input = payload.get("tool_input", {})
file_path = tool_input.get("file_path", "")

if not file_path or os.path.splitext(file_path)[1] not in CODE_EXT:
    sys.exit(0)

current = ""
if os.path.exists(file_path):
    try:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            current = f.read()
    except OSError:
        sys.exit(0)

if tool_name == "Write":
    updated = tool_input.get("content", "")
elif tool_name == "Edit":
    if not current:
        sys.exit(0)
    count = -1 if tool_input.get("replace_all") else 1
    updated = current.replace(
        tool_input.get("old_string", ""), tool_input.get("new_string", ""), count
    )
else:
    sys.exit(0)

new_n = count_lines(updated)
old_n = count_lines(current)

if new_n > MAX_LINES:
    if old_n <= MAX_LINES:
        print(
            f"BLOCKED: '{file_path}' would have {new_n} lines, exceeding the "
            f"{MAX_LINES}-line limit. Refactor and split this logic into smaller, modular files.",
            file=sys.stderr,
        )
        sys.exit(2)
    if new_n > old_n:
        msg = (
            f"WARNING: '{file_path}' is already over the {MAX_LINES}-line limit "
            f"({old_n} -> {new_n} lines). Prefer putting new logic in a separate module."
        )
        print(json.dumps({
            "systemMessage": msg,
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "additionalContext": msg,
            },
        }))
