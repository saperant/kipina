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

### Decimal only, and deliberate fixes in the legacy profile

All arithmetic is `Decimal` (28 significant digits, the default context of
the calculating thread); no binary float is used anywhere in calculating or
showing results. Cells are rounded once, to 0.1 half up, and totals are
sums of the rounded cells. Where old Kipa crashed or was plainly wrong
because of floats or unexpected value types, the legacy profile differs on
purpose; none of these changes a golden result
(`scoring/tests/test_calculate.py` pins each one):

* **Max points are compared as Decimal.** Old Kipa compared with
  `float(max points)`, so a score equal to max points such as 2.3
  (2.2999… as a float) was flagged `x (?)` and left out of the total.
* **Literals the legacy rewrites leave alone** (`5.`) are Decimals. Old
  Kipa's `eval` made floats of them, and Decimal + float raised an error
  that it swallowed, so the term silently scored 0.
* **A formula result that is not a number** (a list from `[1,2]`, a set, NaN
  from an imported input, Infinity) is an error cell (`None`). Old Kipa let
  it through and the total or the ranking crashed. Whole numbers stay as
  they are (`max(t.mukana)` gives `1`).
* **A jury value of NaN or Infinity** is kept as text (not counted), so it
  can't break the ranking; the jury page refuses such values anyway.
* **Max points that are not a number** (possible only through an import)
  are no limit, instead of a crash.
* `-0.0` is shown as `0.0`.

### Functions Kipinä adds

Users wanted to round counts and times inside formulas, e.g. a time result
plus one minute per wrong answer, with the time first rounded up to whole
minutes (Saku, Dec 2026). The function library has these additions over old
Kipa, in every profile:

* `floor(x, step)` and `ceil(x, step)`: down or up to a whole multiple of
  `step`, e.g. `ceil(a, 60)` is a time (seconds) rounded up to whole
  minutes, `floor(x, 0.5)` to halves. One argument is old Kipa's whole-number
  version, unchanged.
* `round(x, decimals)`: half up, as cells are (`round(x)` to a whole number,
  `round(x, -1)` to tens).

They compute `x / step`, round it to an integer and multiply back, all in
Decimal, so steps such as 60, 0.5 and 0.1 stay exact. A step that is not
positive (or decimals that are not whole) fails, and as with every function
a failure gives 0 (legacy `suorita`). The additions are in the legacy
profile too, as nothing an old competition computed can change: old Kipa had
no `round` (an unknown function is `S`), and a second argument to
`floor`/`ceil` raised a TypeError, which gave 0. The golden tests confirm
this. Times are seconds in formulas, so a penalty time is written as
seconds: `a+60*b`, or `ceil(a,60)+120*b` (`competitions/tests/test_penalty_time.py`).

Old Kipa's arithmetic order is otherwise kept in the legacy profile, also
where 28-digit rounding makes a true half come out a hair low (3/4 point
computed as 0.7499…9 → 0.7); the new rules fix that (R8 below).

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
| `runtime.py` | Value types (numbers, per-patrol sets, lists) and the function library; a port of legacy `laskentatyypit.py`/`funktiot.py` that keeps its behaviour (Decimal only; see above for the deviations) |
| `parser.py` | Legacy text rewrites + hand-written parser → tree. **No `eval`.** |
| `evaluator.py` | Tree evaluation, error mapping (`S` / `None`), memoisation |
| `legacy_formula.py` | Parameter substitution, `muk`/`suor` shortcuts, relative → absolute names |
| `calculate.py` | One series: cells, post-processing, totals, ranking |
| `rules.py` | Profiles: `LEGACY` (old Kipa) and `NEW` (new rules), one switch per fix |
| `compare.py` | Difference report between the two profiles |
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
| `None` | formula error (syntax, division by zero, a result that is not a number such as a list or NaN, …) |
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
* Task names are letters, digits, `_` and spaces (`\w`, so ä, ö and å too),
  because names are used in formulas (key = name without spaces, lower
  case: `...öljyntorjunta.a.a`); uniqueness in the series is checked when a
  name changes. Old Kipa refused ä, ö and å: its formulas ran as Python 2
  code, whose names are ASCII. Kipinä's formula names (`scoring/parser.py`
  `_START`, `legacy_formula.py`) and parameter names take any letter; for
  ASCII text the patterns are exactly legacy's, so old results don't change.
* Tasks can be copied between series (definitions only, not marked checked).
* **Input order.** The ↑ button of an input row (`move-input-<i>-<j>`, no
  JavaScript) swaps it with the row above and re-renders without saving;
  the inputs keep their ids (so their values), but their names follow the
  new order, and a message reminds that formulas must follow. Used e.g. to
  put a sheet's 0-point column first.
* **Count check** (`SubTask.expected_count`, `InputDefinition.counted`;
  `competitions/count_check.py`). Kipinä-only, not part of the formula:
  the engine never sees it, so points and the golden results can't change.
  An input that no formula uses (the 0-point column) was always allowed:
  the engine only reads the inputs formulas refer to (and markers h/e of any
  input, as legacy does). The editor refuses a total without count columns
  and a time input as a count column.
* **Whole number inputs** (input kind `kokonais`, `InputDefinition.NUMBER_KINDS`).
  Result entry (`competitions.entry.parse`) accepts only whole numbers
  (and h, e, kesk); `4,0` is stored as `4`. Everything else treats it as
  `piste`: values are stored the same way, the engine never looks at the
  kind, it may be a count column, and the editor keeps it in the one input
  of *points entered directly* and *raw points → points* (`_fixed_kinds`).
  Backups carry the kind as such (`tyyppi`); old Kipa shows it as a number.
  Existing inputs keep `piste` (migration 0025 only adds the choice).

### Commas in formulas

The decimal separator in formulas is a point. A comma only separates the
arguments of a call (`max(a,b)`) or the items of a list (`[0,a]`); anywhere
else it makes a tuple, and since sub-task formulas are substituted into the
template as text, the tuple splits the surrounding call: the points formula
`a*0,2` became `max([0,a*0,2])` = 2 whatever `a` was (a real competition,
Dec 2026), and `(a*0,25)+(b*0,125)` added tuples. `scoring.parser.stray_comma`
finds such a comma: `[` is a list, `(` after a name, `)` or `]` a call, any
other `(` only groups.

Accepting the decimal comma instead was rejected: inside a call it can't be
told apart from an argument separator (`max(a,0,5)`), so it would still go
wrong silently in some places, and old Kipa's formulas (golden) must keep
their meaning. So:

* The editor refuses a stray comma in the points formula, the performance
  formula, a fixed best/zero formula and the task formula
  (`task_editor.check_commas`, `check_new_formulas`) with a Finnish message,
  and `static/js/formula.js` shows it red while typing. A formula that is
  saved already is not refused unchanged, so an imported competition can
  still be edited.
* A saved formula with a stray comma is pointed out on opening the task
  editor (the sub-task's error) and on the calculation-steps page.
* Under the new rules (R9) the task is an error cell; old Kipa's rules keep
  old Kipa's result.

### Time limit and target time

Users' wish (Jäpi, Dec 2026): a building task where overtime reduces the
points, a rogaining and a target time. They share one mechanism instead of
three new types: a **time limit** (`aikaraja`) that any sub-task except
*custom* can have, in old Kipa's formula language, so the engine, imports and
the golden results needed nothing new:

```
(<the sub-task's own formula>)*(aikaraja_nolla-min([aikaraja_nolla,max([0,aikaraja_aika-aikaraja_raja])]))/aikaraja_nolla
```

with parameters `aikaraja_aika` (the time: an input name, or
`aikavali(start,finish)`), `aikaraja_raja` (allowed seconds; 0 when the
overtime is entered directly) and `aikaraja_nolla` (overtime in seconds that
gives zero). The points stay full up to the allowed time and fall linearly
to 0. Multiplying before dividing keeps exact halves exact also in the
legacy profile (1 × 225/900 = 0.25 → 0.3).

* The time inputs are the sub-task's last inputs (one time, start and
  finish, or one `mmss` input for the overtime directly). The editor shows
  them in the time limit's own rows; their default descriptions are
  Performance time / Start time, Finish time / Overtime.
* **Target time** (`ta`, stored with old Kipa's kind `ka`) is the time limit
  alone: `(jaettavat)` + the time limit.
* Reading back (`_with_time_limit`) accepts only what saving the same
  settings would store again; anything else is *custom*, as for the other
  types. Turning the time limit off removes its parameters and inputs.
* Rogaining needs no type of its own: *raw points → points* (largest is
  best, zero at 0.5 × median) + time limit.
* Input kind `mmss` (`competitions.entry`): typed as `mm:ss` (7:20 = 440 s),
  whole minutes or `h:mm:ss`; only `:` separates, since "7,5" could mean
  7:05 or 7:30. Stored as seconds like `aika`, so the engine sees no
  difference; old Kipa shows such a value as plain seconds.
* Points curve (`competitions/time_chart.py`, `{% time_chart %}` and
  `{% time_chart_for_form %}` in `results` template tags): an SVG drawn by
  the server from the time limit's parameters (stored sub-task) or the
  editor's current values. x axis = time (or overtime) from
  max(0, allowed − zero) to allowed + 1.5 × zero; ticks at allowed, half way
  and zero; y labels from `jaettavat` when it is a plain number, else
  "full"/"half". Decimal only. In the editor it is redrawn on preview/save;
  JS greys it out while the time fields differ from it.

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

## Profiles: legacy and new rules (`scoring/rules.py`, `scoring/compare.py`)

`calculate_series(competition, series, rules=LEGACY)` takes a profile.
`LEGACY` is old Kipa exactly (the golden tests use it, and so does every
results page). `NEW` ("Uudet säännöt") fixes old Kipa's post-processing
quirks. The formula language is the same in both. R1–R7 only change what
happens after the formulas (`evaluate_cells` → post-processing); R8 changes
how exactly the formulas' arithmetic is rounded, so the report evaluates the
formulas once per R8 setting and post-processes those cells with each
profile. Single switches are compared against legacy rules ranked group by
group (`calculate_series(..., grouped=True)`), the way every other profile
ranks, so a legacy quirk of sorting both groups in one go is not blamed on
every switch.

Each fix is a separate switch of `Rules`:

| Code | Switch | Legacy | New rules |
|---|---|---|---|
| R1 | `tie_break_3_alone` | tie-break 3 is ignored unless tie-break 2 is set | used on its own |
| R2 | `tie_break_robust` | one non-number tie-break cell (S, H, E, K, error), or two patrols equal in every *set* tie-break, makes the sort fail and drops all tie-breaks of the series | a cell without points is the lowest value; unset tie-breaks are skipped |
| R3 | `shared_placement` | placements 1, 2, 3 for equal totals; every equal total marked `!`, even when a tie-break separated them | patrols equal in total and every tie-break share a placement (1, 1, 3) and only they are marked |
| R4 | `over_max_capped` | score above max points shows `x (?)` and the task counts 0 in the total | counts as the max points (rounded down to 0.1); `SeriesResult.capped` lists the cells |
| R5 | `decimal_max_points` | max points with decimals are left out of the max total | counted (Decimal) |
| R6 | `dropout_by_number` | `K` from the dropout number used as a *position* | from the first task whose number is at least the dropout number (as the reference sets already do); differs only with gaps in task numbers |
| R7 | `jury_rounded` | jury points as entered (not rounded); other text shown as is and not counted | rounded to 0.1 half up; `h`/`e`/`kesk` become `H`/`E`/`K`; other text is an error cell |
| R8 | `exact_arithmetic` | 28-digit Decimal arithmetic in legacy order: `interpoloi` divides before multiplying, `(y1-y2)/(x1-x2)*(x-x2)`, so 1/1200 × 900 = 0.7499…9 rounds to 0.7; likewise `a/12*3` with a = 13 gives 3.2499…9 → 3.2, and a mean (`kesk`) used as a zero point can land just below a half | `interpoloi` multiplies first, and every formula result is snapped to 1e-20 (half even) before rounding to 0.1, so true halves round up: 0.75 → 0.8, 3.25 → 3.3. On the fixtures this changes 3 cells of `kisa_b` |
| R9 | `stray_comma_error` | a comma outside a call's or a list's brackets in a formula parameter (`vartion_kaava`, `parhaan_kaava`, `nollan_kaava`) or the task formula, nearly always a decimal comma, is calculated as Python reads it: `a*0,2` as points is `max([0,a*0,2])` = 2 | the task is an error cell (`legacy_formula.stray_commas`); the editor refuses such commas and the task and calculation-steps pages point them out whatever the rules. On the fixtures this changes `vapaan_jako_vakiolla` (`…+c-1,22+d-52`) |

Every profile other than legacy also ranks patrols outside the competition
and dropped-out patrols in separate groups (what `results.split_out` does to
legacy results), so `split_out` returns such results unchanged.

Not changed by new rules: unchecked tasks still show `S` (checking is a
workflow feature, not a quirk); the formula language, value types and
rounding of formula results are identical (apart from R8 and R9). Tie-break settings stay task
*positions* (Kipinä stores and maintains them so; the importer warns when an
old backup's position and number differ).

`compare_series(competition, series)` returns a `SeriesComparison`: the
legacy result (through `legacy_display`, by default `scoring.calculate.split_out`, as the results pages show it),
the new result, and a `PatrolDifference` for every patrol whose group,
placement, tie mark, total or cells change, with the switches that cause it
on their own (legacy rules plus that one switch). A difference that only
switches together cause has no cause listed ("together" on the page).

The page `/c/<slug>/new-rules/` (organisers, `EDIT_SETUP`; linked from
*Result views*) shows the report for every series, cached per series like
results. On the 41 test fixtures the new rules change 23 series; most
differences are shared placements (R3).

Old Kipa's spec (legacy/kipa-spec/07, C1–C16) is not in the repository; the
switches above were derived from the legacy code paths in `calculate.py`.
### The competition's rules (`Competition.scoring_rules`)

Each competition chooses its profile: `new` (the default for a new
competition) or `legacy`. Competitions imported from old Kipa get `legacy`,
and competitions that existed before the setting got `legacy` in the
migration, so their results did not change.

* `results.scoring_model` puts the profile on the engine model
  (`scoring.model.Competition.rules`, `LEGACY` by default, so legacy XML
  backups and the golden tests are legacy). `calculate_series`,
  `evaluate_cells` and `trace` use it unless given rules explicitly, so
  results, screens, CSV, rankings, the jury view, test patrols, the task
  editor's preview and the calculation steps all follow the setting.
* Changing it in the competition's settings bumps the data version (cached
  results are recalculated) and writes an audit entry (`rules`).
* Backups store it as `<kipina-object model="kipina.asetukset">` with
  `laskentasaannot`; old Kipa ignores the element. Importing or replacing
  from a backup without it (old Kipa's) sets `legacy`. The import check
  compares the backup's legacy results with the imported data calculated
  with legacy rules, whatever the setting.
* Results pages say "Calculated with old Kipa's rules" in the legend of a
  legacy competition; with new rules `!` means equal after the tie-breaks.
* The difference page always compares legacy with new rules.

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
