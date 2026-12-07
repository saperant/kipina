from functools import wraps
from urllib.parse import urlsplit

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import get_object_or_404

from .access import Perm, get_access
from .models import Competition


def competition_view(perm: Perm):
    """Load the competition from the ``slug`` URL argument and require ``perm``.

    The view is called as ``view(request, competition, access, **kwargs)``.
    Anonymous visitors without access are sent to the login page; logged-in
    users without access get 403.
    """

    def decorator(view):
        @wraps(view)
        def wrapper(request, slug, *args, **kwargs):
            competition = get_object_or_404(Competition, slug=slug)
            access = get_access(request, competition)
            if not access.can(perm):
                if not request.user.is_authenticated:
                    if request.headers.get("HX-Request"):
                        # htmx would swap the login page into a cell: send the
                        # whole page there, returning to the page in use
                        page = request.headers.get("HX-Current-URL", "")
                        nxt = urlsplit(page)._replace(scheme="", netloc="").geturl() or "/"
                        response = HttpResponse(status=204)
                        response["HX-Redirect"] = redirect_to_login(nxt).url
                        return response
                    return redirect_to_login(request.get_full_path())
                raise PermissionDenied
            return view(request, competition, access, *args, **kwargs)

        return wrapper

    return decorator
