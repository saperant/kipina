# Deployment

Kipinä runs in two ways. Pick by where the competition is.

## 1. On-site: one laptop in the results office

Recommended for competitions: no dependency on the Internet. Other devices
(phones, laptops) connect over the local network.

1. Install [uv](https://docs.astral.sh/uv/) and get the Kipinä source (git
   clone or a release zip).
2. Run `scripts/start.sh` (Linux/macOS) or `scripts\start.bat` (Windows).
   The first run installs dependencies (needs the Internet once), creates the
   database and asks for an administrator account.
3. Others open `http://<laptop-ip>:8000/`. Allow port 8000 in the laptop's
   firewall.

The script runs `manage.py serve`: migrations, `collectstatic`, then the
waitress server. Defaults: production settings, SQLite in `var/`, open
sign-up, `ALLOWED_HOSTS=*`. Override any of them with `KIPINA_*` variables.

Prepare before the event: run it once with Internet access so that everything
is installed; create the competition; create access codes for checkpoints and
print them.

**Backups:** *Administration → Maintenance → Make a backup now*, then download
the file to another device. Or `uv run manage.py backup --keep 20` from a
scheduled task. A backup of SQLite is a complete database file: to restore,
stop Kipinä and copy it over `var/kipina.sqlite3`.

## 2. Hosted: container behind a reverse proxy

Two compose files, both with PostgreSQL. Both work with Docker Compose and
`podman compose`.

* `compose.yaml` expects an existing reverse proxy on an external Docker
  network called `proxy`; the proxy forwards your domain to
  `kipina-app:8000`.
* `deploy/compose.standalone.yaml` brings its own Caddy on ports 80/443,
  which gets HTTPS certificates automatically (`KIPINA_DOMAIN` in `.env`).
  It accepts request bodies up to 55 MB (backups up to 50 MB can be
  imported); another proxy needs the same limit.

```sh
cp deploy/env.example .env      # set domain, passwords, SMTP
docker network create proxy     # compose.yaml only, once
docker compose up -d            # or: docker compose -f deploy/compose.standalone.yaml --env-file .env up -d
docker compose exec app python manage.py createsuperuser
```

**Published image:** CI builds the image and pushes it to GitHub Container
Registry after lint and tests pass: `ghcr.io/saperant/kipina:latest` (and
`sha-<commit>`) from `main`, `1.2.3` and `1.2` from a `v1.2.3` tag. To run
it instead of building from the source, replace `build:` and `image:` of
the `app` service with `image: ghcr.io/saperant/kipina:latest`, then
`docker compose pull && docker compose up -d`.

The image (`Dockerfile`):

* Python 3.12 slim, dependencies installed with uv from `uv.lock`;
* gunicorn serving `config.wsgi`, static files served by WhiteNoise
  (compressed, cache-busting names);
* runs as non-root user `kipina`, keeps all state in the `/data` volume;
* entrypoint applies migrations on start (`KIPINA_MIGRATE=false` to skip);
* health check on `/healthz`, which answers before host validation.

**SQLite in a container:** leave out `KIPINA_DATABASE_URL` and the `db`
service; the database is then `/data/kipina.sqlite3` in the `app-data` volume.
Use one app container with SQLite.

**PostgreSQL backups:** use `pg_dump` (e.g.
`docker compose exec db pg_dump -U kipina kipina > kipina.sql`). The
maintenance page's backup writes a JSON dump for PostgreSQL, restorable with
`manage.py loaddata`.

### nginx instead of Caddy

```nginx
server {
    listen 443 ssl;
    server_name kipina.example.org;
    # ssl_certificate ...;
    client_max_body_size 55m;  # backups up to 50 MB can be imported
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

With `KIPINA_BEHIND_PROXY=true`, `KIPINA_HTTPS=true` and
`KIPINA_ALLOWED_HOSTS=kipina.example.org`.

### Checklist for an Internet installation

* `KIPINA_SIGNUP_MODE=invite` (default in production).
* `KIPINA_ALLOWED_HOSTS` and `KIPINA_CSRF_TRUSTED_ORIGINS` set to the domain.
* `KIPINA_HTTPS=true`, `KIPINA_BEHIND_PROXY=true`.
* SMTP configured, then *Maintenance → Send test email*.
* `python manage.py check --deploy` shows no serious warnings.
* Scheduled `manage.py cleanup` (daily) and database backups.
* `KIPINA_CACHE_URL=db://` (or Redis), so that the limits on failed logins
  are shared by all workers (see below).

### Limits on password and code guessing (`accounts/throttle.py`)

Failed attempts are counted per client address (50 in 15 minutes) for the
login page, the admin login and access codes (`/code/`), and for the two
login pages also per account name (10 in 15 minutes). Over the limit, attempts are refused with HTTP 429
for the rest of the 15 minutes, without checking the password. Behind the
proxy, the client address is the last `X-Forwarded-For` entry (the one
Caddy or nginx adds). The counts live in the cache: with the default
`locmem://` every worker counts on its own.

This trusts every client that can reach the app's port directly to send a
true `X-Forwarded-For`. With `compose.yaml`, every container on the
external `proxy` network can reach `kipina-app:8000`, so keep only your
reverse proxy (and containers you trust) on that network.

## Maintenance commands

| Command | Purpose |
|---|---|
| `manage.py backup [--keep N]` | Backup into `DATA_DIR/backups` (SQLite online backup or JSON dump) |
| `manage.py cleanup` | Delete expired sessions and invitations older than 90 days |
| `manage.py serve` | On-site server (see above) |
| `manage.py changepassword <user>` | Set a user's password (when there is no email) |

The same tools are on the admin's **Maintenance** page (superusers only),
which also shows versions (Kipinä's from `pyproject.toml`), database size, unapplied migrations and the
effective configuration.
