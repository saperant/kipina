#!/bin/sh
# Apply database migrations, then run the given command (gunicorn by default).
set -e
if [ "${KIPINA_MIGRATE:-true}" = "true" ]; then
  python manage.py migrate --noinput
  [ "${KIPINA_CACHE_URL:-}" = "db://" ] && python manage.py createcachetable
fi
exec "$@"
