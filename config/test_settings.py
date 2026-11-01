"""Settings for the test suite (selected in pyproject.toml)."""

import os

os.environ.setdefault("KIPINA_ENV", "test")

from config.settings import *  # noqa: E402,F403

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
