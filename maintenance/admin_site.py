from django.contrib import admin, messages
from django.core.cache import cache
from django.core.mail import send_mail
from django.db import connection
from django.http import FileResponse, Http404
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_POST

from accounts.throttle import throttled

from . import backup
from .cleanup import cleanup
from .status import system_status


class KipinaAdminSite(admin.AdminSite):
    site_header = gettext_lazy("Kipinä administration")
    site_title = gettext_lazy("Kipinä administration")
    index_title = gettext_lazy("Administration")

    def login(self, request, extra_context=None):
        # the same limits as the site's own login (shared counts)
        view = throttled("login", "username")(super().login)
        return view(request, extra_context)

    def get_urls(self):
        def superuser_view(view):
            def check(request, *args, **kwargs):
                if not request.user.is_superuser:
                    raise Http404
                return view(request, *args, **kwargs)

            return self.admin_view(check)

        return [
            path("maintenance/", superuser_view(self.maintenance), name="maintenance"),
            path(
                "maintenance/backup/",
                superuser_view(require_POST(self.backup_create)),
                name="maintenance_backup",
            ),
            path(
                "maintenance/backup/<str:name>/",
                superuser_view(self.backup_download),
                name="maintenance_backup_download",
            ),
            path(
                "maintenance/backup/<str:name>/delete/",
                superuser_view(require_POST(self.backup_delete)),
                name="maintenance_backup_delete",
            ),
            path(
                "maintenance/action/<slug:action>/",
                superuser_view(require_POST(self.run_action)),
                name="maintenance_action",
            ),
            *super().get_urls(),
        ]

    def maintenance(self, request):
        context = {
            **self.each_context(request),
            "title": _("Maintenance"),
            "status": system_status(),
            "backups": [{"name": p.name, "size": p.stat().st_size} for p in backup.list_backups()],
        }
        return TemplateResponse(request, "maintenance/maintenance.html", context)

    def backup_create(self, request):
        path = backup.create_backup()
        messages.success(request, _("Backup %(name)s created.") % {"name": path.name})
        return redirect("admin:maintenance")

    def backup_download(self, request, name):
        path = backup.get_backup(name)
        if path is None:
            raise Http404
        return FileResponse(path.open("rb"), as_attachment=True, filename=path.name)

    def backup_delete(self, request, name):
        path = backup.get_backup(name)
        if path is None:
            raise Http404
        path.unlink()
        messages.success(request, _("Backup %(name)s deleted.") % {"name": name})
        return redirect("admin:maintenance")

    def run_action(self, request, action):
        if action == "cleanup":
            result = cleanup()
            messages.success(
                request,
                _("Removed %(sessions)s expired sessions and %(invitations)s old invitations.")
                % result,
            )
        elif action == "clear-cache":
            cache.clear()
            messages.success(request, _("Cache cleared."))
        elif action == "test-email":
            if not request.user.email:
                messages.error(request, _("Your account has no email address."))
            else:
                try:
                    send_mail(
                        _("Kipinä test email"),
                        _("Email sending works."),
                        None,
                        [request.user.email],
                    )
                except Exception as exc:  # noqa: BLE001 - show any SMTP error to the admin
                    messages.error(request, _("Sending failed: %(error)s") % {"error": exc})
                else:
                    messages.success(
                        request, _("Test email sent to %(email)s.") % {"email": request.user.email}
                    )
        elif action == "optimize-db":
            with connection.cursor() as cursor:
                if connection.vendor == "sqlite":
                    cursor.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    cursor.execute("PRAGMA optimize")
                elif connection.vendor == "postgresql":
                    cursor.execute("ANALYZE")
            messages.success(request, _("Database optimised."))
        else:
            raise Http404
        return redirect("admin:maintenance")
