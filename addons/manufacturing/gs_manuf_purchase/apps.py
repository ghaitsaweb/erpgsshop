from django.apps import AppConfig


class GSManufacturingPurchaseConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "addons.manufacturing.gs_manuf_purchase"
    label = "gs_manuf_purchase"
    verbose_name = "GS Manufacturing Purchase"

    def ready(self):
        from .workflow_extensions import register_manufacturing_purchase_extensions

        register_manufacturing_purchase_extensions()
