# User interface

## Look and feel

A warm campfire / scout theme on top of Pico.css: forest-green header with an
ember-orange edge, canvas-coloured background, rounded cards, a treeline in
the footer and a campfire logo (`static/img/kipina.svg`). Dark mode ("campfire
at night") follows the operating system. Colours are CSS variables at the top
of `static/css/kipina.css`; the admin uses the same colours
(`templates/admin/base_site.html`).

Print styles hide navigation, forms and help, so result lists print cleanly.

* **Header icons**: each header link has a small line icon from the sprite
  `static/img/icons.svg` (`{% icon "name" %}` in `guide` template tags,
  `currentColor`, `aria-hidden`). Below 60rem only the icons show; the
  labels stay for screen readers and as `title` tooltips.
* **Theme switch** (sun/moon toggle in the header, `role="switch"`,
  `aria-checked` = dark): the knob sits on the mode in use, positioned by
  CSS from `data-theme` or the system setting, so it is right before
  JavaScript runs. Toggles light/dark and remembers the
  choice in `localStorage` (`kipina-theme`); an inline script in `<head>`
  sets `data-theme` before drawing, so there is no flash. Without a choice
  the operating system's setting is used. Dark colours are defined both for
  `prefers-color-scheme: dark` and for `[data-theme="dark"]`.
* **Text size** is fixed at the browser default (Pico would grow it to 131 %
  on wide screens, too big for laptops in the results office).

### Seasons

The header and logo follow the Finnish seasons (`accounts/seasons.py`,
`KIPINA_SEASON`, see configuration.md): winter (Dec–Feb, blue with snow,
snow on the logs and a snowflake), spring (Mar–May, fresh green with
petals, a sprout), summer (Jun–Aug, green with the midnight sun glow, sun
and grass), autumn (Sep–Nov, ruska red-brown, falling leaves). The context
processor sets `SEASON` and `LOGO`; `<html data-season>` selects the CSS at
the end of `kipina.css`, which uses `light-dark()` so one rule covers both
themes. Only the header, footer and logo change: content colours stay the
same, so contrast and status colours are never affected. Projector screens
and printouts are not seasonal.

Error pages: `templates/403.html` and `404.html` are ordinary Kipinä pages
(the 403 page reminds that an access code may cover only some tasks);
`500.html` is standalone and needs no context, since it is rendered when
something has already failed. Django uses them only when `DEBUG` is off.

On narrow screens (under 40rem) the header shows the logo without the
word Kipinä, and the breadcrumbs wrap instead of widening the page: a wide
header made phones zoom out on the entry grid.

## Built-in help

There is no separate user manual. Help lives in the app:

* Every page shows a **? Help** button in the header, and the <kbd>?</kbd> key
  opens it. With JavaScript, the topic opens in a side panel (htmx); without,
  it is a normal link to `/help/<topic>/`.
* A page chooses its topic in its template:
  `{% block help %}{% help_button "members" %}{% endblock %}`.
* Topics are registered in `guide/topics.py`. The text is a template per
  language: `templates/guide/<language>/<topic>.html`. A missing language
  falls back to English, then Finnish. A test checks that every topic exists
  in every configured language.
* Form fields still use `help_text` for field-level hints.

**When you add or change a feature, update its help topic in the same
commit.**

## Keyboard

Fast keyboard data entry is the most important UI feature.

### Entry grids — `static/js/grid.js`

Any `<table data-grid>` gets spreadsheet-style navigation for the inputs and
selects in its body cells:

| Key | Action |
|---|---|
| Arrow keys | Move to the next cell (Left/Right only in navigate mode) |
| Enter / Shift+Enter | Down / up (Enter never submits the form) |
| Tab / Shift+Tab | Right / left, wrapping to the next/previous row |
| Ctrl+arrow | To the edge of the row or column |
| Home / End | First / last cell of the row |
| Ctrl+Home / Ctrl+End | First / last cell of the table |
| PageUp / PageDown | 10 rows up / down |
| F2 | Toggle edit mode |
| Esc | Undo changes to the current cell |

Like in a spreadsheet, arriving in a cell (by keyboard or otherwise) selects
its value (*navigate mode*): typing replaces it. After typing, a click or F2, the cell is in *edit
mode*, where Left/Right move the caret. The active row and column are
highlighted. The normal `change` event fires when leaving a changed cell, so
htmx autosave with `hx-trigger="change"` works unchanged.

Use `<input inputmode="decimal">` (not `type=number`, whose arrow keys change
the value) and give each input an `aria-label` such as "Patrol 12, a".

### Result entry — `competitions/entry_views.py`

One grid per task (`/c/<slug>/enter/<task>/`): patrols × the task's inputs,
with the patrol's current points at the end of the row.

* **Points as if checked.** The *Points* column is the results' calculation
  (same rules, other patrols' values for best result and median, H/E/K,
  jury points) with this task treated as checked (`_score_cells`, cached by
  data version). The results show an unchecked task as S, which is what the
  column used to show during entry. Each save sends every patrol's points,
  since one value can move the best result or the median; a save of another
  row finishing out of order is corrected by the next poll. The second
  entry has no Points column: it would show the first entry.

* **Per-cell autosave.** Each input posts itself with htmx on `change`
  (i.e. when leaving the cell; Enter on the last row, where there is no
  cell to move to, fires `change` itself in `grid.js`). The response
  replaces the cell (green flash
  when saved, red with a message when invalid) and, out of band, every
  patrol's points and the status line.
* **Saves of one row run in order.** Cells use `hx-sync="closest tr:queue all"`:
  each save's response also replaces the row's points and count-check cells
  out of band, so two saves of the same row running at once could finish in
  the wrong order and leave those cells showing the state before the later
  save (seen as a flaky count-check e2e test in CI).
* **No lost updates.** Each cell sends the value it was showing; if the
  stored value changed meanwhile, the save is refused and the current value
  is shown (`cell-conflict`).
* **Double entry.** `?mode=verification` stores the second entry in
  `InputValue.verification`; each entry keeps its own author
  (`entered_by`/`entered_with_code` and `verified_by`/`verified_with_code`),
  shown on the task's *Who entered* page (`entry_views.task_authors`); cells whose entries disagree (compared as
  decimals) are yellow in both modes. Scores always use the first entry.
* **Data entry mode** (`Competition.entry_mode`, on the competition
  definition page). *Single* (default): an organiser marks a task checked
  with the button under the grid (`toggle_verified`). *Double*: the button
  is not shown and its POST is refused (403); the task is checked
  automatically when every needed value has two agreeing entries
  (`competitions/checking.py`, see architecture.md). The checked badge
  (`_entry_check.html`) shows what is missing ("second entries missing: 3 ·
  entries differ: 1") and is updated out of band after each save and by
  the live sync; the progress page shows the same counts.
* **Count check** (`competitions/count_check.py`, see architecture.md).
  A task with one gets a *Count check* column at the end of the grid
  (`_entry_counts.html`): a patrol whose count columns are all entered but
  don't add up to the sub-task's expected total gets "Counts total 11,
  expected 12" there, and the row turns yellow (CSS `tr:has(td.counts-mismatch)`,
  no JS). The cell is swapped out of band after each save and by the live
  sync, like the points; the checked badge counts the patrols ("counts don't
  add up: 2 patrols"). Each mode checks its own entry.
* **Formats** (`competitions/entry.py`): numbers with comma or dot (spaces
  and non-breaking spaces allowed as thousands separators), times as
  `h:mm:ss`/`h:mm`/`h.mm.ss`, also with commas (`1,5` = 1:05:00 like `1.5`;
  stored as seconds), markers `h`, `e`, `kesk`, in number and time fields
  alike. Numbers with 15 or more digits before the point, more than 10
  decimals or more than 40 characters are refused (`entry.MAX_*`): a typo
  like `1e999999` must not become a million-digit value. Entering `kesk` in
  the first entry (not the second) also sets the
  patrol's `dropped_out_from` to the task's number unless it is already
  that or earlier (`entry_views._mark_dropped_out`; old Kipa only stored
  the marker, and imports keep that so their results match). Time inputs use
  `inputmode="text"`: a numeric keypad has neither `:` nor letters.
  Clearing both entries deletes the row. A save locks the competition row and
  then the value's row (PostgreSQL), so concurrent saves of the same cell
  give a conflict, never a silent overwrite or a deadlock.
* **Jury page** (`jury_views`): numbers are normalised like entered values;
  text that looks like a number but entry refuses (NaN, inf, 1e40) is
  refused with a red cell; other text (e.g. `hyl.`) is stored as typed.
* **Failed saves.** A failed htmx change (POST) shows the `#request-error`
  banner of `base.html` (`static/js/kipina.js`; another text when there is no
  connection) until the next change succeeds; failed background refreshes
  (GET) are ignored.
* **Save status** on the pages that save each change on its own (result
  entry, jury, test patrols on the task page and the series' Test patrols
  tab, route planner): `competitions/_autosave_status.html` near the top of
  the grid, sticky, `role="status"` `aria-live="polite"`, hidden without
  JavaScript. `static/js/kipina.js` keeps it up to date from htmx events,
  for every page at once: *Saving…* while a change (non-GET request) is on
  its way (`htmx:beforeSend` to `readyState` 4), *Saving failed* while the
  `#request-error` banner is shown (the banner stays the one place for the
  details), *Not saved* while an `td.cell-invalid` holds a value the server
  refused, *Unsaved change* while an input inside an `hx-post` element has
  been typed into and still differs from its `defaultValue` (it is sent on
  `change`, when the cell is left), otherwise *All changes saved*. The texts
  come translated in `data-*` attributes; `data-state` names the state.
* **CSV** (`series_views.series_csv`): semicolon-separated, decimal comma
  (also max points and over-max cells); text that starts with `= + - @`, tab
  or CR gets a leading apostrophe so that spreadsheets don't run it.
* **Several people at once.** `#entry-sync` polls `entry_changes` every 5 s
  while the tab is visible (htmx `every 5s [document.visibilityState …]`).
  The response is 204 while `competition.data_version` equals `since`;
  otherwise every cell and score of the grid as out-of-band swaps (wrapped in
  `<template>`, which table elements need) and a new `#entry-sync` with the
  current version. `static/js/entry_sync.js` cancels the swap
  (`htmx:oobBeforeSwap`) for the focused cell and for one with unsaved typing
  (`value != defaultValue`).
* **Without JavaScript** the grid is a form with a Save button that saves
  all cells (same conflict checks).
* Who saved a value is recorded (`entered_by` user or `entered_with_code`).
* Alt+PageUp/PageDown move between tasks, with Shift between series.

### Quick jump — `static/js/jump.js`

<kbd>Ctrl</kbd>+<kbd>K</kbd> (or <kbd>/</kbd> when not typing) opens a
switcher: type a few letters and press Enter. The targets come from
`/jump/?competition=<slug>` (`competitions/jump.py`) and respect permissions.
When series and tasks exist, add their pages to `competition_targets()` so
judges can jump straight to "Task 5 – Series A".

Pages can also define previous/next links for
<kbd>Alt</kbd>+<kbd>PageUp</kbd>/<kbd>PageDown</kbd> (next task) and with
<kbd>Shift</kbd> (next series):

```html
<a href="…" data-shortcut="next">Next task</a>
<a href="…" data-shortcut="prev-group">Previous series</a>
```

Browser tests for all of this are in `e2e/test_keyboard.py`.

### Number fields and the mouse wheel — `static/js/kipina.js`

Browsers change a focused `<input type="number">` when the mouse wheel turns
over it, so scrolling a form could silently alter e.g. a sub-task's expected
total count, tie-break tasks or a patrol's number. `kipina.js` blurs a focused
number field on `wheel` (passive listener), so the wheel scrolls the page and
the value stays. Applies to every number field on every page. Entry grids use
text inputs with `inputmode` and were never affected.

## Results, patrols, screens and progress

* The series results table links each patrol to its page
  (`/c/<slug>/patrols/<id>/`: points per task, and the entered values for
  those who may enter results) and each task heading to its entry grid when
  the visitor may enter that task.
* **Projector screens** (`competitions/screen_views.py`) are standalone pages
  without menus, inline CSS and only relative links:
  `/c/<slug>/screen/` (series list), `screen/<series>/` (reloads itself every
  `?refresh=` seconds, default 60, 0 = off) and `screen/rotate/` (all series
  in turn, `?every=` seconds, default 15 as in old Kipa; long lists scroll
  slowly and get one interval per screenful; a `<noscript>` meta refresh
  keeps rotation working without JavaScript). `?theme=light|dark` forces
  colours.
* Screens print as black on white, A4 landscape. All columns fit the page
  width (font steps down at 13/19/27 tasks, headings wrap at spaces); rows
  page naturally and never split. The series header is a print-only first
  row of `<thead>`, so browsers repeat it on every page along with the
  column headings; `@page` margin boxes add the competition name and
  "page n / N". The other margin boxes are claimed with empty content:
  Chromium then leaves out its own header/footer (date, title, URL - an IP
  address on-premise). Verified with `chrome --headless --print-to-pdf`,
  which prints the browser header/footer by default. Firefox ignores margin
  boxes; there, turn headers and footers off in the print dialog. `screen/all/` prints every series, each from a new page; so does the
  "All series" page (`results/`) printed with Ctrl+P.
  Tested with the 28-patrol, 24-task series of `kisa_b` (e2e/test_print.py).
* `manage.py export_screens <slug> <dir> [--every N] [--after CMD]` writes
  the same pages as static files (`index.html`, `<series-slug>/index.html`,
  and `<view-slug>/<series-slug>/index.html` for each ranking and selection
  in the series that have patrols in it; directory names never collide, so a
  ranking named like a series gets a `-r<pk>` suffix; written atomically)
  for a public web server; `--after` runs e.g. rsync
  after each export. This replaces mirroring old Kipa with wget.
* **Progress** (`/c/<slug>/progress/`, `enter_results`): task number × series
  matrix coloured by status (not started, partial, entered, checked, formula
  error), counts from `competitions/progress.py` (dropped-out patrols are not
  expected to have values from the task they dropped out at), refreshed by
  htmx every 30 s. The entry index uses the same counts.

## Competition home menu (`detail.html`)

The main menu is in the order a competition is built and run: Enter results,
New series, New task (the checkpoints page), Task order (the route planner),
Import patrols, Progress, Result views, Competition definition. The two
pages are titled with the menu names (users' feedback: no old names in
brackets). Each link keeps its
permission (`enter_results`, `edit_setup`; result views and the planner
only when there are series). Rankings and selections, backup download,
members and access codes follow in a smaller secondary bar.

## Competition definition (`/c/<slug>/settings/`)

One page (`views.competition_settings`, `definition.html`) with the
competition's definition in sections; each section is its own form with its
own Save button, posting `section` (and `series`) to the same address:

* *Basic information* (`CompetitionForm`: name, short name, date, place,
  public results), backups and the delete link; `manage_competition`.
* *Data entry* (`EntryModeForm`: single or double entry, see "Result
  entry" above); `manage_competition`. Switching to double recomputes every
  task's checked flag (not audited task by task); switching back keeps the
  flags.
* *Tie-break tasks by series*: `TieBreakForm` (the tie-break fields of
  `SeriesForm`, tasks chosen by name, stored as legacy positions), one form
  per series; `edit_setup`.
* *Patrol lists by series*: a compact table per series (a model formset of
  `PatrolStatusForm`, i.e. `PatrolForm` with only "did not arrive" (a
  checkbox), "outside the competition from" and "dropped out from", the
  last two chosen among the series' task numbers) with one Save button per
  series; names link to the patrol's own page. Absent patrols are listed
  too (greyed), so the tick can be removed.

Only the sections the visitor may save are shown. A failed save re-renders
the page with the errors in that section; a successful one redirects to the
section's anchor.

## Route planner — `static/js/plan.js`

`/c/<slug>/plan/` (`checkpoint_views.plan`, `edit_setup`): the checkpoints are
a palette column, each series a column of its tasks in order.

* Drag and drop with SortableJS (`static/vendor/Sortable.min.js`, MIT,
  vendored: native HTML5 drag and drop has no touch support and can't clone
  from a palette). The palette clones into series columns; a series column
  accepts only palette cards of checkpoints not yet in the series (hidden
  ones included: those are taken into use with ↺); dropping a task on
  the palette removes it. Touch: a short press starts dragging, a swipe
  scrolls.
* Every change posts the whole order of the changed series (`series`,
  `item` = `t<task pk>` / `c<checkpoint pk>`) through the column's hidden
  form with htmx; the server (`checkpoints.arrange`) saves and the board is
  redrawn, with any message (hidden tasks, name conflicts). While the save
  is on its way the board is dimmed and takes no clicks (`plan-saving`); a
  save that fails (server error, no connection, ended session) releases the
  board and draws it again from the server, with the "Saving failed" banner.
  Before 2026-12 a failed save left the board dimmed and every link on it
  dead until the page was reloaded.
* Without JavaScript, and for keyboard users, each card has ↑ ↓ ✕ buttons
  (shown on hover/focus with a mouse, always on touch screens) and each
  column a menu to add a checkpoint. Hidden tasks stay in the column in
  their place, struck through, with ↺. These are normal
  forms posting `move` / `add`.
* ● marks a task with results (removing hides it), * own scoring, a dashed
  card a series task that is not a checkpoint's. The palette shows in how
  many series each checkpoint is.
* The board takes the full window width on wide screens and scrolls
  sideways; the palette stays in view (sticky). The sideways scrollbar is
  above the series (`[data-plan-scrollbar]`, an empty element as wide as
  the board, synced both ways; the board's own one is hidden when it is in
  use, shown without JavaScript). A redrawn board keeps its scroll position. While dragging, the series
  scroll sideways when the pointer is within 60 px of the board's right
  edge (or beyond it, in the window margin) or just right of the palette.
  `plan.js` does this itself: Sortable's autoscroll only reacts inside the
  scrolling area, whose left edge is under the palette.

Wording (users' feedback, 2026-12): the UI calls a `Checkpoint` a **task
template** (*tehtäväpohja*). *Rasti* (checkpoint) means only the place: the
optional number on the template form (field *Rasti*, shared numbers allowed)
and checkpoint judges. A competition that leaves the numbers empty never sees
the word on its building pages (`test_competition_without_checkpoint_numbers_never_says_rasti`).
Verb *rastita* (tick a box) is a different word.

Checkpoints are listed at `/c/<slug>/checkpoints/` and edited with the task
editor. A linked series task shows its definition read-only
(`task_linked.html`) with links to the checkpoint and to own scoring; the
task number in the series is shown, not edited (it comes from the order).
Browser tests: `e2e/test_plan.py`.

## Task short name

`Task.short_name` (max 50) is the results column heading (`Task.label`, the
name if empty). The task form (also for checkpoints) recommends at most
`models.SHORT_NAME_RECOMMENDED` (10) characters in its help text; it is a
recommendation, longer ones are saved. The field carries
`data-recommended-length` and `data-length-warning`, and `kipina.js` adds a
counter under any such field ("7/10", warning colour and text above).

## Formula highlighting — `static/js/formula.js`

* Spreadsheet-style: bracket pairs (`()` and `[]`) and the function name
  before `(` are coloured by nesting depth (6 colours, `--f-d0…5`, defined
  with `light-dark()` so both themes work); the pair at the caret gets
  `.f-match`; unmatched brackets `.f-bad` (red, wavy). Names that are not
  functions are variables (bold) unless they are parameter names (italic),
  taken from the sub-task's parameters textarea or `data-parameters`.
* Editable `textarea.formula` / `input.formula`: a highlighted `<pre>`
  mirror sits behind the field, whose text is transparent (caret visible).
  The field keeps all editing, undo, a11y and posting; the mirror copies
  its font, padding and border metrics and follows its scroll and size.
  The parameters textarea is matched line by line.
* Read-only `pre.formula` / `code.formula` (complete formula, calculation
  steps, the series Tasks tab) are highlighted in place.
* Expanded formula (avattu laskentakaava, `scoring.legacy_formula.readable_task_formula`,
  `{% expanded_formula task %}`): the task's complete formula (`task_formula`)
  with names written relative to the task (`b.a` per patrol, `.b.a` all
  patrols; the sub-task name left out when there is only one), `x-0` dropped
  and top-level sum terms on lines of their own. Shown in the task definition
  (series Tasks tab, task templates) and in the editor after a preview; the
  calculation steps page keeps the engine's absolute form. Without JavaScript formulas are plain.

## Translations

* UI strings are written in English in code and templates (`{% translate %}`,
  `gettext_lazy`) and translated in `locale/<lang>/LC_MESSAGES/django.po`.
* Finnish (`fi`) is the default language. The site default wins over the
  browser's language, because many Finnish users have English browsers; set
  `KIPINA_USE_BROWSER_LANGUAGE=true` to use the browser's language instead.
  A language chosen with the switcher in the header is remembered in a cookie.
* The compiled `.mo` files are committed, so a checkout runs without gettext.
  A test fails if a string is untranslated or the `.mo` is out of date.

Workflow (needs GNU gettext installed):

```sh
uv run manage.py makemessages -l fi --ignore=legacy --ignore=.venv --ignore=e2e --no-obsolete --no-location
# edit locale/fi/LC_MESSAGES/django.po
uv run manage.py compilemessages -l fi --ignore=.venv
```

To add a language (e.g. Swedish): add it to `LANGUAGES` in settings, run
`makemessages -l sv`, translate, compile, and add `templates/guide/sv/`
help topics.
