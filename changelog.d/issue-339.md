### Changed
- The `ci` step asks on every poll, and again before it marks a pull request ready, whether it conflicts with its
  target, and syncs a conflict at once instead of waiting for CI to end.
- A conflict the runner leaves (for example a file reserved for a person, or the sync limit) no longer goes unsaid: the
  pull request is marked ready with a flag and the reason, in the step's summary, the activity line and a
  notification.
- `ci.sync_rounds` now counts conflict syncs and moved-target syncs apart.

### Fixed
- A host's out-of-date `CONFLICTING` verdict on a head that already holds the target no longer starts a sync.
- On Azure Repos, builds that started before a conflict are read to the end.
- The stop for a pull request that still conflicts names Azure Repos, not GitHub.
