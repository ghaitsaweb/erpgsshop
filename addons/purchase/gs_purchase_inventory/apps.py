from django.apps import AppConfig


class GSPurchaseInventoryConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "addons.purchase.gs_purchase_inventory"
    label = "gs_purchase_inventory"
    verbose_name = "GS Purchase Inventory"

    def ready(self):
        from .workspace import register_purchase_inventory_workspace
        from .workflow_extensions import register_purchase_inventory_extensions

        register_purchase_inventory_workspace()
        register_purchase_inventory_extensions()
