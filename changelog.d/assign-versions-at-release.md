### Added
- This repository assigns versions at release: a pull request adds a `changelog.d/` file, and
  `.github/scripts/release.py` prepares the release. CI and a `changelog` gate check for the file.

### Changed
- The knowledge graph index has its own version, a hash of the modules that build it. A new engine version alone no
  longer rebuilds an index; upgrading to this release rebuilds each index once.
