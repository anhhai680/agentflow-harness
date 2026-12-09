"""A stand-in for `graph_worker.py` whose handshake offers TypeScript at an exact version, as a worker with the
grammars would; it answers every request with empty facts for the language asked. It reads no argument, so a stand-in
`uv` can start it the way it starts the real worker."""

from __future__ import annotations

import json
import os
import sys

FACT_KEYS = ("doc", "defs", "imports", "refs", "sections", "links", "deps", "package", "ecosystem", "status", "notes", "routes", "calls", "binds", "wires",
             "conventions", "actions", "tables", "fks", "states", "endpoints", "consts", "wrappers", "sites")


def main() -> int:
    out, inp = sys.stdout.buffer, sys.stdin.buffer
    hello = {"ready": 1, "pid": os.getpid(), "languages": {"python": "3", "typescript": "3+0.23.2"}}
    out.write(json.dumps(hello).encode() + b"\n")
    out.flush()
    while True:
        line = inp.readline()
        if not line:
            return 0
        req = json.loads(line)
        inp.read(req["size"])
        facts: dict = {key: [] for key in FACT_KEYS}
        facts.update(doc="", package="", ecosystem="", status="", lang=req["lang"])
        out.write(json.dumps({"id": req["id"], "facts": facts}).encode() + b"\n")
        out.flush()


if __name__ == "__main__":
    sys.exit(main())
