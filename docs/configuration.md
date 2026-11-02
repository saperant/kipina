# Configuration

Kipinä is configured with environment variables. All of them are optional;
the defaults depend on `KIPINA_ENV`. An empty value counts as unset.

## General

| Variable | Default | Meaning |
|---|---|---|
| `KIPINA_ENV` | `development` from `manage.py`, `production` from WSGI/ASGI and the container | Selects defaults: DEBUG, email, sign-up mode, static file storage. `test` is used by the test suite. |
| `KIPINA_DEBUG` | on in development | Django DEBUG. Never on in a reachable installation. |
| `KIPINA_DATA_DIR` | `./var` (container: `/data`) | All state of the installation: SQLite database, generated secret key, backups. |
| `KIPINA_SECRET_KEY` | generated once into `DATA_DIR/secret_key` | Django secret key. Set it explicitly if several app containers share one database. |
| `KIPINA_ALLOWED_HOSTS` | `localhost,127.0.0.1,[::1]` in development, empty in production | Comma-separated host names the server answers to. `*` is acceptable on a trusted LAN. A system check warns when it is empty in production. |
| `KIPINA_CSRF_TRUSTED_ORIGINS` | empty | Comma-separated origins, e.g. `https://kipina.example.org`, if the proxy changes the Host header. |
| `KIPINA_LOG_LEVEL` | `INFO` | Root log level (logs go to stderr). |

## Database and cache

| Variable | Default | Meaning |
|---|---|---|
| `KIPINA_DATABASE_URL` | `sqlite:///DATA_DIR/kipina.sqlite3` | Any database URL understood by dj-database-url, e.g. `postgres://user:pass@host:5432/kipina` (needs the `postgres` extra: `uv sync --extra postgres`). |
| `KIPINA_DATABASE_CONN_MAX_AGE` | `60` | Persistent connection lifetime in seconds (not used with SQLite). |
| `KIPINA_CACHE_URL` | `locmem://` | `locmem://` (per process), `db://` (shared, in the database; the container entrypoint creates the table), or `redis://host:6379/0` (needs the `redis` extra). See [architecture.md](architecture.md#caching). |

SQLite runs in WAL mode with `IMMEDIATE` transactions and a 20-second busy
timeout, which handles a results office of 10+ concurrent users well.

## Accounts and email

| Variable | Default | Meaning |
|---|---|---|
| `KIPINA_SIGNUP_MODE` | `open` in development, `invite` in production | `open`: anyone can sign up (on-site). `invite`: accounts only through invitations (Internet). `scripts/start.sh` sets `open`. |
| `KIPINA_SEASON` | `auto` | Seasonal look of the header and logo. `auto`: by the server's date (winter Dec–Feb, spring Mar–May, summer Jun–Aug, autumn Sep–Nov). `off`: the plain look. `winter`, `spring`, `summer` or `autumn`: always that season. |
| `KIPINA_INVITATION_MAX_AGE_DAYS` | `14` | How long invitation links are valid. |
| `KIPINA_EMAIL_HOST` | empty | SMTP server. Without it, email is printed to the console in development and not sent in production; invitation links are then shown to the inviter. |
| `KIPINA_EMAIL_PORT` | `587` | |
| `KIPINA_EMAIL_HOST_USER`, `KIPINA_EMAIL_HOST_PASSWORD` | empty | SMTP credentials. |
| `KIPINA_EMAIL_USE_TLS` / `KIPINA_EMAIL_USE_SSL` | by port (587 → TLS, 465 → SSL) | |
| `KIPINA_DEFAULT_FROM_EMAIL` | `Kipinä <kipina@localhost>` | Sender address. |

## HTTPS and reverse proxy

| Variable | Default | Meaning |
|---|---|---|
| `KIPINA_BEHIND_PROXY` | off | Trust `X-Forwarded-Proto` from the reverse proxy. Only when the app is reachable solely through the proxy. |
| `KIPINA_USE_X_FORWARDED_HOST` | off | Trust `X-Forwarded-Host` too (only if the proxy rewrites Host). |
| `KIPINA_HTTPS` | off | Site is served over HTTPS: secure session and CSRF cookies. |
| `KIPINA_HSTS_SECONDS` | `0` | Strict-Transport-Security max-age set by Django (Caddy config sets its own). |

## Language and time

| Variable | Default | Meaning |
|---|---|---|
| `KIPINA_LANGUAGE_CODE` | `fi` | Default UI language. |
| `KIPINA_USE_BROWSER_LANGUAGE` | off | Use the browser's Accept-Language when the user hasn't chosen a language. |
| `KIPINA_TIME_ZONE` | `Europe/Helsinki` | |

## Laptop mode (`manage.py serve`) and container

| Variable | Default | Meaning |
|---|---|---|
| `KIPINA_HOST`, `KIPINA_PORT` | `0.0.0.0`, `8000` | Where `manage.py serve` listens. |
| `KIPINA_STATIC_ROOT` | `./staticfiles` (container: `/app/staticfiles`) | Where `collectstatic` puts files. |
| `KIPINA_MIGRATE` | `true` | Container entrypoint runs migrations on start. |
| `GUNICORN_WORKERS`, `GUNICORN_THREADS`, `GUNICORN_TIMEOUT`, `GUNICORN_BIND` | 3, 4, 60, `0.0.0.0:8000` | gunicorn in the container. |
