"""The knowledge graph's own version: a hash of the source of the modules that build an index.

A store built under another hash has its paths judged again and its parser versions untrusted, as after an engine
upgrade before the version was assigned at release (issue-311). The engine version says nothing about it now.

`HASHED` are the modules that decide what an index holds. Every engine module one of them imports directly is in
`HASHED` or `UNRELATED`, which `test_graph_index_version.py` checks, so a new module can't be forgotten. The check
stops at `UNRELATED`: `graph_build` reaches nearly the whole engine through it.
"""
from __future__ import annotations

import functools
import hashlib
from pathlib import Path

HASHED = (
    "backlog_file.py", "graph_backlog.py", "graph_bind.py", "graph_bind_csharp.py", "graph_bind_python.py",
    "graph_bind_script.py", "graph_build.py", "graph_coarse.py", "graph_gateway.py", "graph_git.py", "graph_http.py",
    "graph_http_csharp.py", "graph_http_go.py", "graph_http_java.py", "graph_http_python.py", "graph_http_script.py",
    "graph_ignore.py", "graph_index_version.py", "graph_link.py", "graph_manifest.py", "graph_markdown.py",
    "graph_model.py", "graph_msg_csharp.py", "graph_msg_script.py", "graph_openapi.py", "graph_pages_csharp.py",
    "graph_parse.py", "graph_paths_csharp.py", "graph_paths_script.py", "graph_proto.py", "graph_python.py",
    "graph_razor.py", "graph_resolve.py", "graph_resolve_core.py", "graph_resolve_domain.py", "graph_resolve_go.py",
    "graph_resolve_jvm.py", "graph_resolve_razor.py", "graph_resolve_routes.py", "graph_resolve_script.py",
    "graph_runs.py", "graph_schema.py", "graph_screens.py", "graph_select.py", "graph_store.py", "graph_syntax.py",
    "graph_syntax_base.py", "graph_syntax_csharp.py", "graph_syntax_go.py", "graph_syntax_java.py",
    "graph_worker.py", "graph_xml.py", "graph_yaml.py", "lessons.py", "state.py", "untrusted.py",
)
# Imported by a hashed module, and no part of what is indexed: settings (their values are in the build's settings),
# files and locks, views of a built index, and the parts of the engine `lessons` and `state` use for other things.
UNRELATED = (
    "autonomy.py", "config.py", "detect.py", "events.py", "forge.py", "graph_report.py", "guards.py", "hitl.py",
    "layers.py", "metrics.py", "pack.py", "platform_compat.py", "platform_run.py", "safeio.py", "signals.py",
    "sources.py", "winpaths.py",
)


def digest(root: Path) -> str:
    """The hash of `HASHED` under `root`, line endings normalised. An `OSError` for a file that can't be read."""
    total = hashlib.sha256()
    for name in HASHED:
        data = (Path(root) / name).read_bytes().replace(b"\r\n", b"\n")
        total.update(f"{name}\0{len(data)}\0".encode())
        total.update(data)
    return total.hexdigest()[:16]


@functools.cache
def index_version() -> str:
    """The digest of the installed package, read once: it describes the code this process loaded."""
    return digest(Path(__file__).parent)
