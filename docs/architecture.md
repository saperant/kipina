# Architecture

This document records the main decisions and why they were made. When a
decision changes, update it here in the same commit.

## Goals that drive the decisions

1. **Runs on-site without the Internet.** Most competitions run Kipinä on a
   laptop in the results office, so a network outage cannot stop them. 5–10+
   browsers on the LAN enter data at the same time.
2. **Can also be hosted** for many competitions on the public Internet, with
   real authentication.
3. **Cheap to maintain:** boring, long-lived dependencies, no JavaScript build
   chain, plain Django conventions.
4. **Keyboard-first data entry**, because judges type hundreds of results.

## Stack

| Layer | Choice | Why |
|---|---|---|
| Language | Python 3.12+ | |
| Framework | Django 5.2 LTS | Supported until April 2028. Upgrade between LTS releases only. |
| Templates | Server-rendered Django templates | No SPA, works without JS for viewing. |
| Interactivity | htmx 2 + a few small vanilla JS files, SortableJS for drag and drop; vendored in `static/` | No npm and no build step. Works offline. |
| CSS | Pico.css 2 (vendored) + `static/css/kipina.css` | Good defaults with little CSS of our own. |
| Database | SQLite (WAL) by default, PostgreSQL in hosted installs | One file is easy to back up and move. Any Django database works through `KIPINA_DATABASE_URL`. CI runs the tests on both. |
| App server | waitress (laptop mode, works on Windows), gunicorn (container) | |
| Static files | WhiteNoise | No separate static file server needed, also in laptop mode. |
| Dependencies | uv, `pyproject.toml` + `uv.lock` | |
| Tests | pytest + pytest-django, Playwright for browser behaviour | |
| Lint/format | ruff | |

**Adding a dependency needs a reason in the commit message.** Current runtime
dependencies: Django, dj-database-url (database URL parsing), whitenoise,
gunicorn, waitress, defusedxml (safe parsing of uploaded legacy XML backups);
optional psycopg (PostgreSQL) and redis.

## Settings: one module, configured by environment

`config/settings.py` is the only settings module. Everything that differs
between installations comes from `KIPINA_*` environment variables (see
[configuration.md](configuration.md)). `KIPINA_ENV` selects safe defaults:

* `manage.py` defaults to `development` (DEBUG, console email, open sign-up).
* `config/wsgi.py`, `config/asgi.py` and the container default to `production`.

So the same code runs in development, on a laptop and in a container, with no
separate `local.py` / `production.py` files to keep in sync.

The secret key comes from `KIPINA_SECRET_KEY`, or is generated once into
`KIPINA_DATA_DIR/secret_key`. The data directory holds all state of an
installation (SQLite database, secret key, backups), which makes backing up
and moving an on-site installation trivial.

## Django apps

| App | Responsibility |
|---|---|
| `accounts` | Custom user model, login by username or email, sign-up, invitations, password reset, profile |
| `competitions` | Competitions, memberships and roles, access codes, permission checks (`access.py`), quick-jump targets, per-competition caching |
| `guide` | Built-in help: topics, help panel, help pages |
| `maintenance` | Admin site with maintenance tools, `backup`, `cleanup` and `serve` commands |
| `config` | Settings, URLs, WSGI/ASGI, middleware |

`scoring/` is a **pure Python package without Django imports**: legacy XML
reader, formula assembly, parser, evaluator and result calculation. It
reproduces legacy Kipa's results (golden tests), with a few deliberate fixes
of outright errors and Decimal-only arithmetic; see [scoring.md](scoring.md).

## Authentication and authorisation

Old Kipa had no access control at all and no CSRF protection. Kipinä has:

* a **custom user model** from day one (cheap now, painful to add later);
* two **sign-up modes**: `open` for on-site use (anyone on the LAN can make an
  account, no email needed) and `invite` for the Internet (accounts only
  through invitation links, sent by email or passed on by hand);
* **per-competition roles** (owner, organiser, judge, viewer) instead of
  global permissions;
* **access codes**: revocable, expiring codes that give judge or viewer
  access to one competition without an account, for checkpoint judges.

All of this is resolved in one function, `competitions.access.get_access()`,
and views check **permissions**, never roles. Details in
[access-control.md](access-control.md).

SSO (OIDC, PartioID) and two-factor authentication are not built yet. The
custom user model and the single authentication backend leave room for them:
django-allauth can be added later without changing the user model.

## Caching

Two kinds of things are expensive in Kipinä, and they are cached differently:

1. **Compiled formulas.** Parsing a formula into a tree depends only on the
   formula text, so `scoring.evaluator.compile_formula` is memoised in the
   process by formula text (`functools.lru_cache`). No invalidation is needed.
   Formulas are compiled once per task, not per patrol, and parts that don't
   depend on the patrol (e.g. a median over all patrols) are evaluated once
   per series. Old Kipa rebuilt and `eval`ed a formula string for every
   patrol and task on every request.
2. **Computed results** per series. Cached in Django's cache under keys that
   include the competition's `data_version` (`competitions/cache.py`). Every
   change to data that affects results increments the version in the same
   transaction. Old entries are then never read again and simply expire.

Because the version comes from the database, this is correct with any cache
backend, even one local-memory cache per worker process. The backend is
chosen with `KIPINA_CACHE_URL`: `locmem://` (default), `db://` (shared through
the database) or `redis://…`.

## Front end

* Server-rendered pages. htmx for partial updates (help panel, autosaving
  entry and jury cells, live sync between entry grids, points preview in the
  task editor). A failed htmx change shows an error banner; an anonymous
  htmx request gets `HX-Redirect` to the login page.
* `static/js/grid.js`: spreadsheet-style keyboard navigation for any
  `<table data-grid>`. `static/js/jump.js`: Ctrl+K quick jump.
* Built-in help instead of a separate manual: per-page help topics written as
  templates, in each language.
* Finnish is the default language. English is the source language of the code
  and the UI strings.

See [ui.md](ui.md).

## Deployment

* **Laptop / on-site:** `manage.py serve` (migrate, collectstatic, waitress),
  wrapped by `scripts/start.sh` / `start.bat`. SQLite, open sign-up.
* **Hosted:** Docker/Podman image (gunicorn + WhiteNoise, non-root, data in
  `/data`) behind Caddy (automatic HTTPS) or nginx, with PostgreSQL.

See [deployment.md](deployment.md).

## Decisions still open

* Formula language: keep the legacy syntax as the user-facing language, or a
  cleaner syntax with automatic translation of imported formulas.
* Organisations (multi-tenancy) above competitions, if a hosted instance
  serves many scout groups or districts.

## Security notes

* Every competition view checks permissions through `competitions.access`
  and looks objects up within the competition (no id guessing).
* Uploaded XML is parsed with defusedxml; formulas are parsed, never
  `eval`ed, and have size limits (scoring.md).
* Task instruction links are shown only if they are http(s)
  (`entry.web_link`): checked in the editor, on import (old Kipa didn't) and
  when shown, so a `javascript:` link from a backup can never run.
* Failed logins (site and admin) are limited per account name and client
  address, access code attempts per client address (`accounts/throttle.py`,
  access-control.md).
* Invitation tokens and access codes are stored only as hashes.

## Backups (`competitions/backup.py`)

Competition backups use old Kipa's XML format (Django serializer, `tupa.*`
models), so a backup opens in Kipinä and in old Kipa; restoring a Kipinä
export in old Kipa was checked to give identical results. Kipinä-only data
(test patrols, checkpoints, hidden tasks, count checks, patrols that did
not arrive) is written as `<kipina-object>` elements: Django's
deserializer, which old Kipa uses, reads only `<object>` elements and rejects
unknown model names, so those must not be `<object>`s. *Replace from a
backup* imports into the existing competition in one transaction and keeps
its members and access codes. Task limits of codes and judge memberships
(hidden tasks included) are relinked by series and task name: a code with a
missing task is revoked, a judge stays limited to the tasks found.

## Task templates and task order (`competitions/checkpoints.py`)

Old Kipa has only series tasks: each series defines its own copy of every
task, and the order number (`jarjestysnro`) is the only numbering. In a real
competition the tasks are the same for all series, and series do them in
different orders (to avoid queues), not all series doing every task.

* `Checkpoint` (competition, `number`), shown to users as a **task
  template** (*tehtäväpohja*). The code name is historical: one
  `Checkpoint` holds exactly one task, so calling it *rasti* in the UI read
  as a new name for a task and confused users of old Kipa. Its optional
  `number` is the place (*rasti*) where the task is done; several templates
  can share it (no unique constraint since migration 0023). Kipa imports
  and *Make task templates of the tasks* leave it empty.
* Its definition is a **template task**: a `Task` with `series = NULL` and
  `checkpoint` set (one per checkpoint, a partial unique constraint),
  edited with the normal task editor (`TemplateForm`).
* Series tasks stay as they were, so the scoring engine, result entry,
  backups and the old Kipa format are unchanged. A series task linked to a
  checkpoint (`Task.checkpoint`) is kept as a **copy** of the template by
  `checkpoints.sync`: `SubTask.source` and `InputDefinition.source` point to
  the template's rows, so editing the template updates the copies in place
  and entered values stay with their inputs. Removing a template input that
  has values in some series asks for confirmation first (`values_lost`).
* `Task.own_scoring`: the series keeps its own scoring (formula, max
  points, sub-tasks, inputs, edited in the series' task editor); name and
  short name still follow the checkpoint.
* Task instructions (`competitions/instructions.py`): a link
  (`Task.instructions_url`) or an uploaded PDF (`InstructionFile`, bytes in
  the database so that backups include them and the server needs no file
  storage; PDF magic checked, at most 20 MB). They are *not* copied to
  series tasks: a series task's own link or PDF overrides, and empty means
  the checkpoint's (`instructions.links`, used by results and entry). The
  PDF is served (`task_instructions_pdf`) with the results' permission,
  `application/pdf`, `nosniff`. Turning it off
  syncs again (with the same lost-values confirmation).
* `Task.hidden`: a task with results is never deleted from a series, only
  hidden. `Task.objects` (and so `series.tasks`) leaves out hidden tasks and
  templates, so results, entry, screens, progress, jump and CSV need no
  changes; `Task.all_objects` sees everything (planner, editor, backups).
* `Patrol.absent` ("did not arrive", ticked in the definition page's patrol
  list) works the same way: `Patrol.objects`, `series.patrols` and the
  ranking/selection M2M managers leave such patrols out, so entry, results,
  screens, progress, double-entry checks and rankings treat them as if they
  didn't exist (no effect on medians or other relative scoring), while
  their values are kept and the mark can be removed. `Patrol.all_objects`
  (base manager) is used where every patrol matters: the definition page's
  formset (its id field too), the Patrols tab and patrol page/edit/delete,
  number clashes and next numbers, patrol import, backups and task
  renumbering. Raw `InputValue`/through-table queries filter
  `patrol__absent=False` themselves (progress, `competition_views`).
  Backups write `kipina.eisaapunut` (one per absent patrol) after the
  patrols, so old Kipa shows them as normal patrols; the import's results
  check leaves them out.
* `checkpoints.arrange(series, items)` (also used when a task is deleted in
  the editor) sets a series' tasks in order: adds
  checkpoints, deletes removed tasks or hides those with results, and
  numbers all tasks 1..n by their place. A hidden task keeps its place and
  number (5, 6, 7 with 6 hidden shows 5, 7); `set_hidden` hides or shows
  one in place. Patrols' `dropped_out_from` / `outside_from` and the
  series' tie-break positions (among the tasks in use) follow their tasks,
  so the order can change during the competition. Templates have no
  number (`NULL`).
* The engine (like old Kipa) treats dropout numbers both as task numbers
  and as positions, which agree only without gaps. So for a series with
  hidden tasks, `results.close_gaps` renumbers the engine's tasks 1..n and
  turns "dropped out from task N" into the first task in use numbered N or
  more. Series without hidden tasks are given to the engine as stored
  (legacy behaviour, also with gaps from old Kipa).
* `from_existing_tasks` turns existing series tasks into checkpoints: the
  same name key = one checkpoint, defined as most series define it;
  differing series get `own_scoring`. Results are unchanged (tested on old
  Kipa fixtures and real competitions, also after saving every checkpoint).
  The importer runs it for every backup without `kipina.rasti` objects
  (old Kipa has no checkpoints), before the results check.
* Backups: `kipina.tehtavakasky` (a PDF in base64, of a series task or a
  checkpoint); a series task's `rastikasky` is its effective link so old
  Kipa shows it, and the import clears it when it equals the checkpoint's.
* Backups: `kipina.asetukset` (competition settings old Kipa lacks: the
  scoring rules `laskentasaannot`, see scoring.md, and the data entry mode
  `syottotapa`; a backup without the mode imports as single entry, and
  *Replace* keeps the competition's own mode).
* Backups: `kipina.rasti` (number and the template as JSON) and
  `kipina.tehtavatiedot` (per series task: checkpoint, own scoring, hidden,
  and which template sub-task/input each copy follows). Hidden tasks are
  written as normal tasks, so old Kipa shows them; the import's results
  check leaves them out.

## Moving a patrol to another series (`competitions/patrols.py`)

Editing a patrol can change its series (same competition); the number is
kept, so it must be free there. Values and jury decisions belong to the old
series' tasks and are re-pointed: `plan_move` matches each task to the new
series' task following the same checkpoint (else the same name key, when
either side has no checkpoint), and each input by `source` (the same
template input), else by sub-task and input name. `dropped_out_from` and
`outside_from` follow their task to its new number. Unmatched values and
decisions are deleted, so the view asks for confirmation when
`MovePlan.lost` > 0. `move` does it in one transaction, records an
`AuditEntry` (`MOVE`) and bumps the data version.

## Result groups: outside the competition, dropped out (`scoring.calculate.split_out`)

The engine reproduces old Kipa: patrols outside the competition and patrols
that dropped out are ranked together in one group (`ulkona`) after the
competing ones, and the golden tests check exactly that. Kipinä shows them
apart, so `series_results` post-processes the engine's result before caching
it: a patrol with `dropped_out_from` moves to its own group `keskeyttanyt`
(after `ulkona`; dropping out wins when a patrol has both). Each group keeps
the engine's order by points, placements are renumbered to continue after
the competing patrols, and tie marks are only between rows of the same group.
Everything that reads `series_results` (pages, screens, CSV, patrol details,
picked views) therefore agrees; `grouped()` gives templates the rows per group.

## Rankings and selections (`Ranking`, `Selection`, `results.competition_views`)

The competition's own results (all patrols) always exist and are not a row
in the database. On top of them a competition has any number of rankings
(laskenta, e.g. "LSP championship") and under each ranking — or under the
competition's results — any number of selections (poiminta, e.g. "Rovers").
Patrols are linked to them with many-to-many relations, edited on one matrix
page (`ranking_views.py`). Names are unique: rankings in the competition,
selections within their ranking (two partial unique constraints, because the
competition's own selections have `ranking = NULL`).

* Ranking = recalculated: the scoring model has only the ranking's patrols
  (`scoring_model(..., ranking=)`). The engine never sees the others, so
  relative scoring (best, middle result) is over the ranking's patrols only —
  the same as deleting the others. Cached separately per ranking.
* Selection = picked: its patrols' rows are taken from its ranking's results
  (`pick`) as they are: the same points, placements and tie marks. Nothing is
  recalculated or cached apart.
* A patrol is in a selection only if it is in the selection's ranking.
  `ranking_views.save_memberships` enforces it on every save (and the matrix
  disables the boxes in the browser). The matrix posts the patrols it showed,
  and only their memberships change, so a patrol added meanwhile keeps its own.
* `?view=r<pk>` / `?view=s<pk>` selects a view on the results pages, CSV and
  screens; `competition_views` lists them (cached by data version) with the
  series that have patrols in them — a view is offered only for those series.
  Membership changes bump the data version (`m2m_changed` in `signals.py`).
* Backups carry them as `kipina.laskenta` / `kipina.poiminta` with the
  patrols as a JSON list of patrol pks.

This replaced two patrol flags (`rover`, `outside_district`) that allowed one
district championship and one rover view. The flags were dropped without a
data migration: the model is general and every competition sets up its own.

## Importing patrols from a registration list (`patrol_import.py`)

Patrols come from Kuksa's registration export. Its final column layout isn't
known, so nothing is hard-wired: the page works like a spreadsheet program's
text import. The organiser chooses how the file is read (`FormatForm`:
encoding, separator, text delimiter, rows to skip) and which column has which
field (`MappingForm`); both are guessed first (`spreadsheet.detect_csv`,
`header_row`, and `HEADERS`, which maps header texts to patrol fields). The
plan (`plan_import`) is recalculated on every post and shown before anything
is saved.

* A CSV file is kept in the session as uploaded (base64, at most 2 MB) and
  read again with the chosen settings on every request; an `.xlsx` is read
  once into text rows. `.xlsx` is read with `zipfile` + defusedxml (first
  sheet, shared and inline strings, numbers as text) instead of adding a
  spreadsheet library. Old binary `.xls` is refused with advice.
* Rows can also be pasted from a spreadsheet (`UploadForm.text`): copied
  cells are tab-separated text, so they go the same way as a CSV file,
  without the encoding choice.
* Empty rows are kept in the table, so the rows to skip and the row numbers
  shown match the file.
* Two hidden fields guard against importing something that wasn't seen:
  `read_as` (the settings the page was read with; if they differ, the
  columns are guessed again) and `previewed` (the choices of the preview;
  *Import* with other choices shows the new preview instead).
* Patrols are imported in batches. A patrol is matched by number in its
  series, or by name when the file has no numbers. The same information is
  skipped; differing information is **replaced by the file's** and reported
  (`Row.changes`, `Row.notes`) in the preview and in the messages after the
  import. Repeats inside a file follow the same rule (the later row wins).
  Empty cells never erase, and the import never deletes patrols or moves
  them between series: a number used in another series is only noted.

## Double entry: automatic checking (`competitions/checking.py`)

With `Competition.entry_mode = double` a task is checked exactly when every
needed value (every input × every patrol not dropped out before the task,
the progress page's notion) has a first and a second entry that agree as
decimals (`entry.differs`). A task that needs nothing is checked.

**Stored, not derived.** `Task.verified` stays the one flag that the engine
(`results.scoring_model`), screens, progress, CSV and backups read, so none
of them needs to know the mode. It is kept in step by `checking.resync`,
called from `cache.bump_data_version`: every change that affects results
already bumps the data version inside its transaction, after the change
(model signals on saves and deletes of patrols, tasks, sub-tasks, inputs and
values; explicit calls after bulk updates and queryset deletes). So the flag
changes in the same transaction as the data and cannot miss a change point
that the result cache would not miss too. Signals pass the changed object's
series, so an entry save rescans only its series (one query of its values);
explicit calls rescan the competition. Writes use `update()`, so they fire
no signals. Deriving the flag on read instead would have needed every reader
to compute it (and backups to export the derived value) and would leave a
stale stored flag in the database for single mode to inherit.

* Bulk changes (import, replace from a backup, the mode switch) run inside
  `checking.paused`, which resyncs once at the end. Imports first verify the
  results against the backup's own flags, then recompute.
* Switching to double recomputes all tasks; switching back to single keeps
  the flags, which are then set by hand again.
* The manual toggle is not shown and its endpoint refuses (403) in double
  mode.
* Each automatic change is one `AuditEntry` (`CHECKED`, who = "automatic:
  double entry"), only when the flag actually flips; the mode switch and
  imports are not recorded task by task.

## Count check of scoring sheets (`competitions/count_check.py`)

Judges' sheets often have a column per point value (0, 0.5, 1 p…) with the
number of items that got it. A sub-task's inputs for those columns are
marked `InputDefinition.counted` and the sub-task gets `expected_count`
(the number of items). For each patrol not dropped out, a row whose count
columns all have a number (no marker, none empty) must add up to it as a
`Decimal`, and every count must be whole; otherwise it is a mismatch.
Empty and partly entered rows are not checked (not entered yet).

* **Never scoring.** The check is outside the formula language and the
  engine; only entry, progress and double-entry checking read it. The
  0-point column is an ordinary input no formula refers to.
* **Where it shows.** The entry grid (per mode: first or second entry), the
  checked badge, the progress page (patrols with a mismatch in either entry)
  and `checking.CheckCounts.count_mismatches`: in double-entry mode a task
  with a mismatch is not checked. The task form preview and test patrols
  don't show it.
* **Copies.** The settings are part of a task's definition: checkpoint
  sync, `checkpoints.signature`, making checkpoints of existing tasks and
  task copy carry them. Backups write `kipina.lukumaarat` per series
  sub-task (`odotettu`, `sarakkeet` = JSON list of input pks) and
  `expected_count`/`counted` (input indexes) in a checkpoint's
  `maaritys`; old Kipa ignores them, and files without them import with no
  check.

## Audit trail (`competitions/audit.py`, `AuditEntry`)

Every change to scores is appended to `AuditEntry`: first and second entry
values (`entry_views._apply`), jury decisions, toggling a task checked (by
hand, or automatically in double-entry mode),
replacing the competition from a backup, and moving a patrol to another
series (old and new series name; how many results moved or were deleted). Each row has the time, the user or
access code (plus a `who` text snapshot), the patrol/task (nullable FKs) and
a `target` text snapshot, and the old and new stored value. Snapshots keep
rows readable after patrols, tasks, users or codes are deleted.

* Recorded in the views, not with model signals, because only the view knows
  who made the change. Recording happens inside the same transaction as the
  change; unchanged, invalid or conflicting saves record nothing.
* Imports, setup edits (task formulas, patrols) and test patrols are not
  logged: they are not score entries.
* Shown only in the Django admin, read-only: no add, change or delete.
  Deletion is allowed only as a cascade when a competition is deleted.
