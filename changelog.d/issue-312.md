### Changed
- A date longer than 64 characters is refused, in `agentflow metrics` and `scorecard` and in the dashboard's date
  range.

### Fixed
- A config file with a value YAML can't build, such as `a: 2001-99-99`, now gives an error that names the file
  instead of a traceback, on the command line and in the Settings page.
