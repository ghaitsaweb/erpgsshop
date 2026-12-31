from django.apps import AppConfig


class GSIntercompanySalePurchaseConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "addons.intercompany.gs_intercomp_sale_purchase"
    label = "gs_intercomp_sale_purchase"
    verbose_name = "GS Intercompany Sale Purchase"

    def ready(self):
        from .workflow_extensions import register_intercompany_purchase_extensions

        register_intercompany_purchase_extensions()
