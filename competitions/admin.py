from django.contrib import admin

from .models import AccessCode, Competition, Membership


class MembershipInline(admin.TabularInline):
    model = Membership
    extra = 0
    autocomplete_fields = ["user"]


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
