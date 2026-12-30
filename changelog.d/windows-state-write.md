### Fixed
- On native Windows, the dashboard's board no longer answers 500, and a live run no longer stops, with
  `PermissionError: [WinError 5]` on `state.json` while another program has that file open. Reading a run that did not
  change no longer rewrites its `state.json`, on any system.
