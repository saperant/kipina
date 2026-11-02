"""Django settings for Kipinä.

One settings module for every environment. Behaviour is controlled with
``KIPINA_*`` environment variables, see ``docs/configuration.md``.

``KIPINA_ENV`` selects safe defaults:

* ``development`` (default for ``manage.py``): DEBUG on, console email,
  open sign-up, SQLite under ``var/``.
* ``production`` (default for WSGI/ASGI and the container image): DEBUG off,
  invite-only sign-up, secure cookies when ``KIPINA_HTTPS`` is on.
"""

import os
import secrets
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from django.utils.translation import gettext_lazy as _

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name, default=None):
    """KIPINA_<name>, or ``default`` when it is unset or empty."""
    return os.environ.get(f"KIPINA_{name}") or default


def env_bool(name, default=False):
    value = env(name)
    if value is None:
        return default
    value = value.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off", ""}:
        return False
    raise ImproperlyConfigured(f"KIPINA_{name} must be a boolean, got {value!r}")


def env_list(name, default=""):
    return [item.strip() for item in env(name, default).split(",") if item.strip()]


ENVIRONMENT = env("ENV", "production")
if ENVIRONMENT not in {"development", "production", "test"}:
    raise ImproperlyConfigured("KIPINA_ENV must be development, production or test")
IS_DEVELOPMENT = ENVIRONMENT in {"development", "test"}

DEBUG = env_bool("DEBUG", ENVIRONMENT == "development")

# Where Kipinä keeps its own state: the SQLite database, the generated secret
# key and (later) uploaded files. One directory = easy backup.
DATA_DIR = Path(env("DATA_DIR", str(BASE_DIR / "var"))).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)


def _secret_key():
    """KIPINA_SECRET_KEY, else a key generated once into DATA_DIR."""
    key = env("SECRET_KEY")
    if key:
        return key
    key_file = DATA_DIR / "secret_key"
    if not key_file.exists():
        key_file.touch(mode=0o600)
        key_file.write_text(secrets.token_urlsafe(50))
    return key_file.read_text().strip()


SECRET_KEY = _secret_key()

ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]" if IS_DEVELOPMENT else "")
if IS_DEVELOPMENT:
    ALLOWED_HOSTS.append("testserver")
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")

# --- Applications -----------------------------------------------------------

INSTALLED_APPS = [
    "config.apps.KipinaConfig",
    "accounts",
    "competitions",
    "guide",
    "maintenance",
    "maintenance.apps.KipinaAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "whitenoise.runserver_nostatic",
    "django.contrib.staticfiles",
]

MIDDLEWARE = [
    "config.middleware.HealthCheckMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "config.middleware.KipinaLocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "accounts.context_processors.site",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# --- Database ---------------------------------------------------------------
# SQLite by default (one file in DATA_DIR). Any Django database through
# KIPINA_DATABASE_URL, e.g. postgres://kipina:secret@db:5432/kipina

DATABASES = {
    "default": dj_database_url.parse(
        env("DATABASE_URL", f"sqlite:///{DATA_DIR / 'kipina.sqlite3'}"),
        conn_max_age=int(env("DATABASE_CONN_MAX_AGE", "60")),
        conn_health_checks=True,
    )
}
if DATABASES["default"]["ENGINE"] == "django.db.backends.sqlite3":
    # Persistent connections are pointless for SQLite. WAL lets readers and a
    # writer work at the same time; IMMEDIATE avoids "database is locked"
    # errors when several judges save at once.
    DATABASES["default"]["CONN_MAX_AGE"] = 0
    DATABASES["default"]["OPTIONS"] = {
        "transaction_mode": "IMMEDIATE",
        "timeout": 20,
        "init_command": (
            "PRAGMA journal_mode=WAL;PRAGMA synchronous=NORMAL;PRAGMA foreign_keys=ON;"
        ),
    }

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Authentication ---------------------------------------------------------

AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["accounts.backends.UsernameOrEmailBackend"]
LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "competitions:list"
LOGOUT_REDIRECT_URL = "competitions:list"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# open:   anyone who reaches the server can create an account (on-site LAN use)
# invite: accounts are created only through email/link invitations (Internet)
SIGNUP_MODE = env("SIGNUP_MODE", "open" if IS_DEVELOPMENT else "invite")
if SIGNUP_MODE not in {"open", "invite"}:
    raise ImproperlyConfigured("KIPINA_SIGNUP_MODE must be 'open' or 'invite'")

# Seasonal look (header colours and logo): auto = by the date (Finnish
# seasons), off, or one of winter / spring / summer / autumn.
SEASON = env("SEASON", "auto")
if SEASON not in {"auto", "off", "winter", "spring", "summer", "autumn"}:
    raise ImproperlyConfigured("KIPINA_SEASON must be auto, off, winter, spring, summer or autumn")

INVITATION_MAX_AGE_DAYS = int(env("INVITATION_MAX_AGE_DAYS", "14"))
PASSWORD_RESET_TIMEOUT = 60 * 60 * 24  # one day

SESSION_COOKIE_AGE = 60 * 60 * 24 * 14

# --- Email ------------------------------------------------------------------
# Without KIPINA_EMAIL_HOST, mails go to the console (development) or are not
# sent at all; invitation links are then shown to the inviter to pass on.

EMAIL_HOST = env("EMAIL_HOST", "")
EMAIL_ENABLED = bool(EMAIL_HOST) or IS_DEVELOPMENT
if EMAIL_HOST:
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    EMAIL_PORT = int(env("EMAIL_PORT", "587"))
    EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
    EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
    EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", EMAIL_PORT == 587)
    EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL", EMAIL_PORT == 465)
elif IS_DEVELOPMENT:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
else:
    EMAIL_BACKEND = "django.core.mail.backends.dummy.EmailBackend"
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "Kipinä <kipina@localhost>")
SERVER_EMAIL = DEFAULT_FROM_EMAIL

# --- HTTPS and reverse proxy ------------------------------------------------

if env_bool("BEHIND_PROXY", False):
    # Trust X-Forwarded-Proto from the reverse proxy (Caddy/nginx). Only enable
    # this when the app is not reachable except through the proxy.
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    USE_X_FORWARDED_HOST = env_bool("USE_X_FORWARDED_HOST", False)

if env_bool("HTTPS", False):
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = int(env("HSTS_SECONDS", "0"))
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

# --- Internationalisation ---------------------------------------------------

LANGUAGE_CODE = env("LANGUAGE_CODE", "fi")
LANGUAGES = [("fi", _("Finnish")), ("en", _("English"))]
LOCALE_PATHS = [BASE_DIR / "locale"]
USE_BROWSER_LANGUAGE = env_bool("USE_BROWSER_LANGUAGE", False)
TIME_ZONE = env("TIME_ZONE", "Europe/Helsinki")
USE_I18N = True
USE_TZ = True

# --- Caching ----------------------------------------------------------------
# Cached values that depend on competition data are keyed by the
# competition's data version (see competitions/cache.py), so a stale entry is
# never read even when every worker process has its own local-memory cache.
# KIPINA_CACHE_URL: locmem:// (default), db:// (shared, uses the database) or
# redis://host:6379/0 (shared; needs the "redis" extra).


def _cache_config(url):
    if url.startswith("locmem://"):
        return {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "kipina"}
    if url.startswith("db://"):
        return {
            "BACKEND": "django.core.cache.backends.db.DatabaseCache",
            "LOCATION": "kipina_cache",
        }
    if url.startswith(("redis://", "rediss://")):
        return {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": url}
    raise ImproperlyConfigured("KIPINA_CACHE_URL must be locmem://, db:// or redis://...")


CACHE_URL = env("CACHE_URL", "locmem://")
CACHES = {"default": {**_cache_config(CACHE_URL), "KEY_PREFIX": "kipina", "TIMEOUT": 3600}}

# --- Static files -----------------------------------------------------------

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = Path(env("STATIC_ROOT", str(BASE_DIR / "staticfiles")))
if IS_DEVELOPMENT:
    # Serve straight from the app directories; avoids WhiteNoise warning about
    # a missing STATIC_ROOT before collectstatic has ever run.
    WHITENOISE_USE_FINDERS = True
    WHITENOISE_AUTOREFRESH = True
    STATIC_ROOT.mkdir(exist_ok=True)
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if IS_DEVELOPMENT
            else "whitenoise.storage.CompressedManifestStaticFilesStorage"
        )
    },
}

# --- Logging ----------------------------------------------------------------

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
}
