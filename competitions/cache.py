"""Caching of values derived from a competition's data.

Each competition has a ``data_version`` that is incremented whenever data
affecting computed results changes (call :func:`bump_data_version`). Cache
keys include the version, so after a change old entries are simply never
read again and expire on their own. No explicit invalidation is needed, and
it is correct even with one local-memory cache per worker process.

Typical use (once results exist)::

    results = cached(competition, "results", series.pk, compute=lambda: calculate(series))
"""

from django.core.cache import cache
from django.db.models import F

from .models import Competition


def cache_key(competition, *parts):
    suffix = ":".join(str(p) for p in parts)
    return f"competition:{competition.pk}:v{competition.data_version}:{suffix}"


def cached(competition, *parts, compute, timeout=None):
    """Return the cached value for ``parts`` or compute and store it."""
    return cache.get_or_set(cache_key(competition, *parts), compute, timeout)


def bump_data_version(competition):
    """Mark the competition's derived data stale. Call inside the write transaction."""
    Competition.objects.filter(pk=competition.pk).update(data_version=F("data_version") + 1)
    competition.refresh_from_db(fields=["data_version"])
