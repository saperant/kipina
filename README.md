# Kipinä (kipina)

Kipinä is a results service for Finnish scout skill competitions
(*partiotaitokilpailut*). It is the successor of Kipa (TuPa → KiPa → Kipinä).
Organisers define series, patrols and tasks; the results office and
checkpoint judges enter results; Kipinä calculates points and rankings.

It runs either on **one laptop at the competition site** (no Internet needed)
or as a **hosted service** in a container behind a reverse proxy.

> Status: ready for running competitions. In place: accounts, roles and
> access codes (judges and codes can be limited to tasks); built-in help in
> Finnish and English; the scoring engine (reproduces old Kipa's results, with
> a few deliberate fixes of outright errors, see
> [docs/scoring.md](docs/scoring.md)) with exact Decimal arithmetic and a "new
> rules" difference report; importing and exporting old Kipa backups;
> keyboard-first result entry with double entry, jury decisions and an audit
> trail; editing series, patrols (also pasted or imported from registration
> lists) and tasks, with a points preview and test patrols; checkpoints and a
> drag and drop route planner; rankings and selections; results pages, CSV,
> projector screens and a static export; a progress page; maintenance tools
> and laptop or container deployment.

## Quick start (development)

Requires [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run manage.py migrate
uv run manage.py createsuperuser
uv run manage.py runserver
```

Open http://localhost:8000/. Development uses SQLite in `var/`, prints emails
to the console, and allows open sign-up.

Run the checks before every commit:

```sh
uv run ruff check . && uv run ruff format --check . && uv run pytest
```

Browser tests need Chromium once: `uv run playwright install chromium`.

## Running it for real

* **At the competition site:** `scripts/start.sh` (Linux/macOS) or
  `scripts\start.bat` (Windows). Other devices on the same network connect to
  `http://<laptop-address>:8000/`.
* **On a server:** the container image `ghcr.io/saperant/kipina` with
  PostgreSQL, behind your reverse proxy or the bundled Caddy (automatic
  HTTPS). See [docs/deployment.md](docs/deployment.md).

## Documentation

| Document | Contents |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Architectural decisions and the reasons for them |
| [docs/access-control.md](docs/access-control.md) | Accounts, sign-up modes, invitations, roles and access codes |
| [docs/ui.md](docs/ui.md) | Theme, built-in help, keyboard navigation, translations |
| [docs/configuration.md](docs/configuration.md) | All `KIPINA_*` settings |
| [docs/deployment.md](docs/deployment.md) | Laptop mode, containers, reverse proxy, backups |
| [docs/development.md](docs/development.md) | Project layout, tests, conventions |
| [docs/scoring.md](docs/scoring.md) | The scoring engine and its compatibility with legacy Kipa |
| [docs/glossary.md](docs/glossary.md) | Finnish domain terms and their names in code |

User documentation is built into the app: every page has a **? Help** button.

## License

GPL-3.0-or-later, like Kipa. See [LICENSE](LICENSE).
