#!/bin/sh
# Start Kipinä on this computer for use at the competition site.
# Other devices on the same network can connect to http://<this-computer>:8000/
#
# Requires uv (https://docs.astral.sh/uv/). Everything else is installed on
# the first run; after that no Internet connection is needed.
set -e
cd "$(dirname "$0")/.."

export KIPINA_ENV="${KIPINA_ENV:-production}"
export KIPINA_SIGNUP_MODE="${KIPINA_SIGNUP_MODE:-open}"
export KIPINA_ALLOWED_HOSTS="${KIPINA_ALLOWED_HOSTS:-*}"

uv sync --frozen --no-dev
if ! uv run --no-sync python manage.py shell -c "from django.contrib.auth import get_user_model as g; raise SystemExit(0 if g().objects.filter(is_superuser=True).exists() else 1)" 2>/dev/null; then
  uv run --no-sync python manage.py migrate
  echo "Create the administrator account:"
  uv run --no-sync python manage.py createsuperuser
fi
exec uv run --no-sync python manage.py serve "$@"
