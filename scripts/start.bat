@echo off
rem Start Kipinä on this computer for use at the competition site.
rem Other devices on the same network can connect to http://<this-computer>:8000/
rem Requires uv (https://docs.astral.sh/uv/).
cd /d "%~dp0\.."
if "%KIPINA_ENV%"=="" set KIPINA_ENV=production
if "%KIPINA_SIGNUP_MODE%"=="" set KIPINA_SIGNUP_MODE=open
if "%KIPINA_ALLOWED_HOSTS%"=="" set KIPINA_ALLOWED_HOSTS=*
uv sync --frozen --no-dev || exit /b 1
uv run --no-sync python manage.py shell -c "from django.contrib.auth import get_user_model as g; raise SystemExit(0 if g().objects.filter(is_superuser=True).exists() else 1)" 2>nul
if errorlevel 1 (
  uv run --no-sync python manage.py migrate
  echo Create the administrator account:
  uv run --no-sync python manage.py createsuperuser
)
uv run --no-sync python manage.py serve %*
