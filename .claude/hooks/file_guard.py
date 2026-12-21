#!/usr/bin/env python3
"""PreToolUse hook for Write, Edit and NotebookEdit: never write a private name into the repository.

The terms come from a file outside the repository (hooklib.private_terms); with no such file the
hook does nothing. Only the text being written is checked, and only for files inside the project.
"""
import os

import hooklib


def new_text(tool_input):
    return "\n".join(str(tool_input.get(k) or "") for k in ("content", "new_string", "new_source"))


def main():
    payload = hooklib.read_payload()
    if not payload:
        return
    tool_input = payload.get("tool_input") or {}
    path = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
    root = os.path.realpath(hooklib.project_dir(payload))
    full = os.path.realpath(os.path.join(root, path))
    if not path or os.path.commonpath([root, full]) != root:
        return
    terms = hooklib.private_terms()
    if terms and hooklib.find_private_term(new_text(tool_input), terms):
        hooklib.block(f"This edit writes a term from your private-names file into {os.path.relpath(full, root)}. "
                      "Use a fictitious placeholder instead (contoso, Fabrikam, a generic person).")


if __name__ == "__main__":
    main()
