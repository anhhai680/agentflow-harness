### Fixed

- `agentflow backlog set <id> status=done|dropped` and `agentflow backlog add <id> --status done|dropped` now refuse an item that has a live run, as `backlog done` does, and leave `backlog.yml` unchanged.
