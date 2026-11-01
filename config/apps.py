from django.apps import AppConfig


class KipinaConfig(AppConfig):
    name = "config"
    verbose_name = "Kipinä"

    def ready(self):
        from . import checks  # noqa: F401  (registers system checks)
