# Legacy test data

* `fixtures/` – the regression fixtures and real competitions of legacy Kipa
  (`web/fixtures/tests/` in the Kipa repository, GPL-3.0), gzip-compressed.
* `golden/` – the results legacy Kipa computes for each of them, produced by
  running the legacy code (`legacy_golden_snapshot.py`, format in
  `docs/scoring.md`). These are the reference results the engine must match.

Regenerate the golden files only if the legacy code is found to have been run
incorrectly, never to make a failing test pass.
