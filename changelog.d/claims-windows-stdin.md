### Fixed

- Claims made on native Windows were stored as `claim.json` with a trailing carriage return, so nobody could read them
  and the claiming run stopped with `claim_lost`. Git is now fed bytes, and a claim git did not store as written raises
  an error before anything is pushed. Claims already on `origin` are not repaired: after updating, run
  `agentflow backlog release <id>` once for each one, then approve the run's `claim_lost` stop.
- A constraint override's commit message no longer carries carriage returns on native Windows.
