from django.contrib import admin

from .models import AccessCode, AuditEntry, Competition, Membership


class MembershipInline(admin.TabularInline):
    model = Membership
    extra = 0
    autocomplete_fields = ["user"]
    # Task limits are edited on the competition's Members page.
    fields = ["user", "role", "tasks_limited"]
    readonly_fields = ["tasks_limited"]


@admin.register(Competition)
class CompetitionAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "results_public", "created_at", "created_by"]
    search_fields = ["name", "slug"]
    prepopulated_fields = {"slug": ["name"]}
    inlines = [MembershipInline]


@admin.register(AccessCode)
class AccessCodeAdmin(admin.ModelAdmin):
    list_display = ["label", "competition", "role", "expires_at", "revoked_at", "last_used_at"]
    list_filter = ["role", "competition"]
    readonly_fields = ["code_hash", "created_by", "created_at", "last_used_at"]

    def has_add_permission(self, request):
        # Codes are created in the app so that the plain code can be shown once.
        return False


@admin.register(AuditEntry)
class AuditEntryAdmin(admin.ModelAdmin):
    """The audit trail of score changes: read-only."""

    list_display = ["at", "competition", "kind", "who", "target", "old", "new"]
    list_filter = ["kind", "competition"]
    search_fields = ["who", "target", "old", "new"]
    date_hierarchy = "at"
    list_select_related = ["competition"]
    fields = ["at", "competition", "kind", "who", "user", "access_code", "target", "old", "new"]
    readonly_fields = fields
    show_full_result_count = False

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        # Entries go only together with their competition.
        return request.resolver_match is not None and request.resolver_match.url_name.startswith(
            "competitions_competition_"
        )
