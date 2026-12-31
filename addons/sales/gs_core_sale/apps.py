from django.apps import AppConfig


class GSCoreSaleConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "addons.sales.gs_core_sale"
    label = "gs_core_sale"
    verbose_name = "GS Core Sale"

    def ready(self):
        from .workflow_extensions import register_sale_extensions
        from .workspace import register_sale_workspace

        register_sale_workspace()
        register_sale_extensions()
