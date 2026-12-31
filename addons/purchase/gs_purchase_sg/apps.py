from django.apps import AppConfig


class GSPurchaseSingaporeConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "addons.purchase.gs_purchase_sg"
    label = "gs_purchase_sg"
    verbose_name = "GS Purchase Singapore"

    def ready(self):
        from .workflow_extensions import register_purchase_sg_extensions

        register_purchase_sg_extensions()
