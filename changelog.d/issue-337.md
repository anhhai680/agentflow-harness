### Fixed
- On GitHub, a CI fix now starts while other checks still run when the failed job's log has terminal colour codes.
  `gh` refused to print such a log, so the runner waited for every check.
- A fix session no longer reads terminal escape sequences or other control characters in a CI log, on any host.

### Added
- A run records `ci_early_blocked` when a failed check's log can't be read at two polls in a row while others run.
