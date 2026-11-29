from django.apps import AppConfig
from django.db.models.signals import post_migrate


class GSFingerprintIntegrationConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "addons.hr.gs_fingerprint_integration"
    label = "gs_fingerprint_integration"
    verbose_name = "GS Fingerprint Integration"

    def ready(self):
        from .security import ensure_fingerprint_roles

        post_migrate.connect(
            ensure_fingerprint_roles,
            sender=self,
            dispatch_uid="gs_fingerprint_integration.ensure_roles",
        )
