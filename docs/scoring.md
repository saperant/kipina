# Scoring engine

`scoring/` calculates results. It is plain Python with **no Django
imports**, so it can be tested and reused on its own. The Django apps turn
database rows into `scoring.model` objects and call it.

## Status

The engine reproduces legacy Kipa's results **exactly**: every cell, total,
placement and tie mark of all 41 legacy regression fixtures and real
competitions (anonymised, see `scoring/tests/data/README.md`), plus the real
competitions in `legacy/kisat/` (when present), matches the results legacy Kipa itself produced. `scoring/tests/test_golden.py`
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
* limits that legacy didn't have: a formula that grows past
  `MAX_FORMULA_LENGTH` (20 000 characters) during parameter substitution
  (parameters referring to each other twice double it at every step),
  brackets nested too deeply for the parser, and results too large to round
  are formula errors (`None`), not a crash or a full memory
  (`scoring/tests/test_limits.py`).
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

## Task editor (`competitions/task_editor.py`, `task_views.py`)

Users keep the old Kipa formula language: the stored data is exactly what old
Kipa stores (sub-task type, formula template, parameters, input definitions),
so imports, the engine and the golden tests need nothing new. The editor
offers old Kipa's sub-task types as structured choices (best/zero point,
points, estimation) and generates the standard template and parameters.

* **Lossless.** A stored sub-task is shown as a type only if saving it
  unchanged would store the same values (`from_subtask` checks the round
  trip); anything else is shown as *template and parameters* text. Saving a
  standard sub-task keeps whichever of the three historical template versions
  it had, keeps parameters the editor doesn't manage, and keeps parameter
  order (substitution order matters). `test_saving_every_task_unchanged_keeps_results`
  re-saves every task of every fixture through the editor and requires
  identical results (old Kipa's own `testTehtavanUudelleenTallennus`).
* **Values follow ids.** Sub-tasks and inputs are matched by id, renamed
  a, b, c… by position, so entered values stay with their input. Saving that
  would delete entered values needs an explicit confirmation.
* **Checked before saving.** The complete task formula must parse;
  *Preview points* runs the engine on the series with the edited task (as if
  checked) and shows current vs new points per patrol.
* Task names follow old Kipa (`\w` and spaces), because names are used in
  formulas; uniqueness in the series is checked when a name changes.
* Tasks can be copied between series (definitions only, not marked checked).

## Calculation trace (`scoring/trace.py`)

`TracingEvaluation` evaluates a task's compiled formula for one patrol without
memoisation and records every function call (except number literals) with
its arguments, result or error, and nesting depth. The final cell is taken
from the normal series calculation, so the trace always agrees with the
results. The page is `/c/<slug>/tasks/<id>/steps/?patrol=p-<id>|t-<id>`
(real or test patrol).

## Test patrols (`competitions/trials.py`)

`TrialPatrol` / `TrialValue` / `TrialExpectation` are made-up patrols per
series with values per input and optional expected points per task. They are
calculated with `scoring_model(..., with_inputs=False)` plus their own values,
as if they were the only patrols of the series, with every task treated as
checked. They replace old Kipa's *testitulokset* (expected results for real
patrols), which were mainly a developer regression tool. They don't bump the
data version and aren't cached; the calculation is small. Saving a cell
re-renders every test patrol's points (out of band), since each patrol's
points can depend on the others (medians).

## Planned

* A "new rules" profile that fixes the quirks in legacy/kipa-spec/07
  (C1–C16), with a report of differences against the legacy profile.

## Regenerating golden results

Only if the legacy code was run incorrectly; never to make a failing test pass.
Needs the legacy Kipa checkout at `../kipa`:

```sh
uv run --no-project --python 3.12 --with-requirements ../kipa/requirements.txt \
  python legacy/tools/legacy_golden_snapshot.py -o /tmp/golden ../kipa/web/fixtures/tests/*.xml ../kipa/web/fixtures/tests/kisat/*.xml
```

Legacy Kipa's own fixtures carry the real names, so the snapshots must be
anonymised exactly like the committed fixtures (`scoring/tests/data/README.md`)
before they replace the files in `scoring/tests/data/golden/`;
`test_fixtures_anonymised.py` and the golden test together check that.
