### Added

- A late review: what an agent changes in `ship` (a conflict resolution, a final gate fix, a CI fix) is reviewed
  before it is pushed, also in `agentflow sync-prs`. It is on in the default phases, as a `review:` entry on the
  `finish` and `ci` steps. Findings you approve pushing in `sync-prs` are posted as a PR comment first.

### Changed

- A pack with its own `phases:` gets no late review until it adds the two `review:` entries (playbook §14). There
  `reviewed` is `missing` after a CI fix or a final gate fix, so a `ci.auto_merge` lane leaves that PR to a person,
  and under `policy.enforce: block` `finish` stops after a final gate fix.
- The conformance audit runs again after a CI fix, before the PR is marked ready. With `verify.evidence: local` and
  `gate_tier: affected` on `ci.fix`, the verify gates then show as `missing`.

### Fixed

- A merge that was committed but not pushed when a run stopped is now pushed on resume.
