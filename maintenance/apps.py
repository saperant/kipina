from django.apps import AppConfig
from django.contrib.admin import apps as admin_apps


class MaintenanceConfig(AppConfig):
    default = True
    name = "maintenance"


class KipinaAdminConfig(admin_apps.AdminConfig):
    """Django admin using Kipinä's admin site (with maintenance pages)."""

    default = False
    default_site = "maintenance.admin_site.KipinaAdminSite"
