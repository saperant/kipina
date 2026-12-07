# Development

## Setup

```sh
uv sync                              # Python deps incl. dev tools
uv run playwright install chromium   # once, for browser tests
uv run manage.py migrate
uv run manage.py createsuperuser
uv run manage.py runserver
```

`manage.py` uses development settings: DEBUG, SQLite in `var/`, emails printed
to the console, open sign-up. The UI is in Finnish; switch to English from
the header.

To work against PostgreSQL: `uv sync --extra postgres` and
`export KIPINA_DATABASE_URL=postgres://…`. The test suite runs on it too.

## Workflow

* Trunk-based: small commits directly to `main`.
* Before **every** commit:
  ```sh
  uv run ruff check . && uv run ruff format --check . && uv run pytest
  ```
  CI runs the same, on SQLite and PostgreSQL, builds the container image and,
  from `main` and `v*` tags, pushes it to GitHub Container Registry.
* Every change comes with tests. Changes to the scoring engine need tests
  that show the expected results.
* Update the built-in help (`templates/guide/`) and `docs/` together with the
  feature.
* New UI strings must be translated (`docs/ui.md#translations`); a test
  enforces it.
* Adding a dependency needs a reason in the commit message.
* Releases: set `version` in `pyproject.toml`, commit, then tag the commit
  `v<version>` (e.g. `v0.1.0`) and push the tag. CI publishes the image as
  `0.1.0` and `0.1`. The maintenance page shows the version from
  `pyproject.toml`, since Kipinä runs from a checkout, not an installed
  package. Before a release, rehearse a competition on the laptop setup
  (`docs/deployment.md`).

## Layout

```
config/          settings (env-driven), urls, wsgi/asgi, middleware, system checks
scoring/         scoring engine (pure Python): legacy XML reader, formulas, evaluator, results,
                 rule profiles (rules.py) and the difference report (compare.py)
accounts/        user model, login backend, sign-up, invitations, profile
competitions/    Competition, Membership, AccessCode, access.py (permissions),
                 cache.py (versioned cache keys), jump.py (quick-jump targets)
guide/           built-in help: topics.py, views, {% help_button %} tag
maintenance/     admin site with maintenance page, backup/cleanup/serve commands
templates/       base layout, per-app templates, guide/<lang>/<topic>.html help
static/          css/kipina.css, js/*.js, img/, vendor/ (htmx, Pico, SortableJS)
locale/          translations (fi)
e2e/             Playwright browser tests (marker: e2e)
deploy/          entrypoint, gunicorn config, Caddyfile, env example
scripts/         start.sh / start.bat for on-site use
docs/            developer and operator documentation
```

`legacy/` (reverse-engineered spec of old Kipa, real competition backups and
golden results) is kept outside the repository.

## Tests

* `uv run pytest` runs everything (about 950 tests, 2.5 min; without the
  browser tests about 1.5–2 min). `-m "not e2e"` skips browser tests.
* Fixtures in `conftest.py`: `make_user`, `user`, `competition` (with an
  owner), `member(role)`.
* Browser tests use pytest-playwright with Django's `live_server`
  (`e2e/`); they need `transaction=True`. `e2e/test_backup.py` goes through
  a backup the way an organiser does (download, import as a new competition,
  replace a competition) and compares every result view shown on the pages
  before and after, rankings and selections included.
* Tests that need committed data in SQLite (backups) use
  `@pytest.mark.django_db(transaction=True)`.

## Conventions

* English identifiers; Finnish domain terms are mapped in
  [glossary.md](glossary.md).
* Views that touch a competition use `@competition_view(Perm.…)` and receive
  `(request, competition, access)`.
* Plain function views and Django forms. No class-based-view hierarchies
  unless Django provides the view (auth views).
* JavaScript: small, dependency-free files in `static/js/` that enhance
  server-rendered HTML; everything must work without them.
* Store only hashes of secrets (invitation tokens, access codes).
