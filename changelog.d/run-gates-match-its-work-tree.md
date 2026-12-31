### Changed
- A run on the repository's pack takes `gates` and `gate_sets` from the pack committed at the last `main` commit it
  took in (its fork commit, then each merge of `main`), not from the main checkout's file. A gate changed in the main
  checkout no longer reaches a run that is already cut. Every other setting still reaches a live run at its next phase.
  On a resume or a merge, a gate name that commit lacks is replaced by the step's committed gates or left out, and no
  other setting is taken from the old pack. A `vuln.probe` naming a gate that commit lacks becomes that commit's probe,
  or none (then `vuln.sync` is off for the run). A later merge of `main` brings back what was left out, and takes up a reload that was skipped only because of its gates.

### Fixed
- A live or resumed run no longer runs `main`'s new gate commands against a work tree that doesn't support them.
