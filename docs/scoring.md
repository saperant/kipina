# Scoring engine

`scoring/` calculates results. It is plain Python with **no Django
imports**, so it can be tested and reused on its own. The Django apps turn
database rows into `scoring.model` objects and call it.

## Status

The engine reproduces legacy Kipa's results **exactly**: every cell, total,
placement and tie mark of all 41 legacy regression fixtures and real
competitions, plus the real competitions in `legacy/kisat/` (when present),
matches the results legacy Kipa itself produced. `scoring/tests/test_golden.py`
checks this on every test run.

It is also much faster: the largest test competition (`kisa_b`, 88
patrols, 90 tasks, 18 500 inputs) takes about 0.5 s instead of 17 s.

## Pipeline

```
model (Series, Patrol, Task, SubTask, InputDef, InputValue, JuryResult)
  │
  ├─ legacy_formula.task_formula(task)   stored template + parameters → one absolute formula,
  │                                      with a patrol-number placeholder (once per task)
  ├─ evaluator.compile_formula(text)     legacy text rewrites → safe parser → tree (cached by text)
  ├─ calculate.variable_tree(series)     tree[task][subtask][input][patrol] = value, + participation
  ├─ Evaluation.evaluate(tree, patrol)   per patrol; patrol-independent parts once per series
  └─ calculate.calculate_series()        rounding, H/E/S/K markers, jury overrides,
                                         max-points warning, totals, ranking, tie marks
```

| Module | Responsibility |
|---|---|
| `model.py` | Dataclasses the engine works on, in legacy ordering |
| `runtime.py` | Value types (numbers, per-patrol sets, lists) and the function library; a behaviour-preserving port of legacy `laskentatyypit.py`/`funktiot.py` |
| `parser.py` | Legacy text rewrites + hand-written parser → tree. **No `eval`.** |
| `evaluator.py` | Tree evaluation, error mapping (`S` / `None`), memoisation |
| `legacy_formula.py` | Parameter substitution, `muk`/`suor` shortcuts, relative → absolute names |
| `calculate.py` | One series: cells, post-processing, totals, ranking |
| `legacy_xml.py` | Reads legacy XML backups (safely, with defusedxml) into the model |
| `golden.py` | Snapshot format and comparison with legacy results |

## Why the legacy semantics are ported, not reinvented

Old competitions store formulas as text, and their results depend on many
small behaviours (legacy/kipa-spec/02 and 07): a patrol's `h` counts as 0 in
arithmetic but drops the patrol from medians, a number path segment only
works at the end of a path, an unchecked task shows `S`, the third tie-break
is ignored without the second, and so on. Instead of re-deriving each rule,
the engine keeps the legacy *value types* (whose interactions define those
behaviours) and the legacy *text rewrites* (which decide what is a number, a
path or a function), but replaces the dangerous and slow parts:

* `eval` → a parser for the small expression grammar that the rewrites can
  produce. Anything else is a syntax error (`None`), never executed.
* per-patrol string building → one compiled formula per task with a patrol
  placeholder.
* recomputing aggregates for every patrol → memoised per series.

## Caching

* `compile_formula` is an `lru_cache` keyed by formula text: parsing depends
  only on the text, so it never needs invalidating.
* Within one series calculation, sub-expressions that don't depend on the
  patrol (medians, minimums of all patrols, …) are computed once.
* Whole series results can be cached by the Django side with
  `competitions.cache` (keys include the competition's data version).

## Result values

| Value | Meaning |
|---|---|
| Decimal (rounded to 0.1, half up) | points |
| `S` | not entered: an input the formula needs is missing, or the task is not marked as checked |
| `H` | disqualified (all inputs of the task are `h`) |
| `E` | not done (some input is `e`) |
| `K` | dropped out (from this task on) |
| `None` | formula error (syntax, division by zero, …) |
| `"x (?)"` | score above the task's max points; legacy leaves it out of the total |

## Planned

* A structured scoring model for new competitions (direct points, sum,
  interpolation, free expression) that compiles to the same evaluator; the
  legacy templates map onto it (legacy/kipa-spec/09 §9.3).
* A "new rules" profile that fixes the quirks in legacy/kipa-spec/07
  (C1–C16), with a report of differences against the legacy profile.
* A structured calculation trace for the task editor.

## Regenerating golden results

Only if the legacy code was run incorrectly; never to make a failing test pass.
Needs the legacy Kipa checkout at `../kipa`:

```sh
uv run --no-project --python 3.12 --with-requirements ../kipa/requirements.txt \
  python legacy/tools/legacy_golden_snapshot.py -o /tmp/golden ../kipa/web/fixtures/tests/*.xml ../kipa/web/fixtures/tests/kisat/*.xml
gzip -9 /tmp/golden/*.json && mv /tmp/golden/*.json.gz scoring/tests/data/golden/
```
