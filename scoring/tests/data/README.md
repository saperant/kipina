# Legacy test data

* `fixtures/` – the regression fixtures of legacy Kipa (`web/fixtures/tests/`
  in the Kipa repository, GPL-3.0), gzip-compressed and **anonymised**.
  Patrols are "Vartio <number>", scout groups and districts "Lippukunta A",
  "Piiri A" and so on, contact details are empty, and each competition is
  named after its file, without a date or place. The `kisa_*` files (and
  `h_aikavali_operaattori`, a cut of `kisa_b`) come from real competitions:
  their task names are also replaced ("Tehtava_A", ...), and so are their
  abbreviations, input hints and instruction links. Formulas, inputs, series
  and results are unchanged; none of the replaced fields affects scoring.
  `scoring/tests/test_fixtures_anonymised.py` checks this.
* `golden/` – the results legacy Kipa computes for each of them, produced by
  running the legacy code (`legacy_golden_snapshot.py`, format in
  `docs/scoring.md`), with the same names replaced. These are the reference
  results the engine must match.

Never add real competitions here as they are; anonymise them first (real
backups for local testing belong in `legacy/kisat/`, outside the
repository). Regenerate the golden files only if the legacy code is found to
have been run incorrectly, never to make a failing test pass; anonymise the
result the same way.
