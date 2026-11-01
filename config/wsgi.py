"""WSGI entry point (gunicorn, waitress). Defaults to production settings."""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
os.environ.setdefault("KIPINA_ENV", "production")

application = get_wsgi_application()
