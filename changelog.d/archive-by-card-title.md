### Added
- The Board has an **Archive** button on a cancelled card that is not in Done yet. It asks first.

### Fixed
- `agentflow archive` finds a run by its card title, also when a rerun shares the title or the title is not in the
  run id. It never archives a different run whose id only contains a title, and it refuses an empty text.
