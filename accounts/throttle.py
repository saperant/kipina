"""Limit password guessing: failed logins per account and per address.

Failed attempts are counted in the cache in fixed windows. When an account
name or a client address has failed too often, further attempts are refused
(HTTP 429) until the window ends, without checking the password. Counting
is per cache: with the default local-memory cache every worker process
counts on its own, so set ``KIPINA_CACHE_URL=db://`` (or Redis) to share
the counts in production.

Behind a reverse proxy (``KIPINA_BEHIND_PROXY``) the client address is the
last ``X-Forwarded-For`` entry, the one the proxy added.
"""

import hashlib
from functools import wraps

from django.conf import settings
from django.core.cache import cache
from django.shortcuts import render

WINDOW = 15 * 60  # seconds
ACCOUNT_LIMIT = 10  # failures per account name in a window
ADDRESS_LIMIT = 50  # failures per client address in a window


def client_address(request):
    if getattr(settings, "SECURE_PROXY_SSL_HEADER", None):
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            return forwarded.split(",")[-1].strip()
    return request.META.get("REMOTE_ADDR", "")


def _key(kind, value):
    digest = hashlib.sha256(value.encode()).hexdigest()[:32]
    return f"throttle:{kind}:{digest}"


def _keys(request, scope, account):
    keys = [(_key(f"{scope}-ip", client_address(request)), ADDRESS_LIMIT)]
    if account:
        keys.append((_key(f"{scope}-account", account.strip().lower()), ACCOUNT_LIMIT))
    return keys


def blocked(keys):
    return any((cache.get(key) or 0) >= limit for key, limit in keys)


def failed(keys):
    for key, _limit in keys:
        if not cache.add(key, 1, WINDOW):
            try:
                cache.incr(key)
            except ValueError:  # expired just now
                cache.add(key, 1, WINDOW)


def throttled(scope, account_field=None):
    """Decorate a login-like view: a POST answered with 200 is a failure.

    Successful attempts redirect (302); the account's count is then cleared.
    """

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if request.method != "POST":
                return view(request, *args, **kwargs)
            account = request.POST.get(account_field, "") if account_field else ""
            keys = _keys(request, scope, account)
            if blocked(keys):
                return render(request, "accounts/throttled.html", status=429)
            response = view(request, *args, **kwargs)
            if response.status_code == 200:
                failed(keys)
            elif response.status_code in (301, 302, 303) and account:
                cache.delete(keys[-1][0])
            return response

        return wrapper

    return decorator
