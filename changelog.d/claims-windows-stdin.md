### Fixed

- Claims made on native Windows were stored as `claim.json` with a trailing carriage return, so nobody could read them
  and the claiming run stopped with `claim_lost`. Git is now fed bytes, and a claim git did not store as written raises
  an error before anything is pushed. Claims already on `origin` are not repaired: after updating, run
  `agentflow backlog release <id>` once for each one, then approve the run's `claim_lost` stop.
- On native Windows the runner refused its own write to the backlog file ("not the text the runner wrote"), which
  stopped the run at its first spec, plan or done record. The file is now written with the line endings it has.
- A constraint override's commit message no longer carries carriage returns on native Windows.
