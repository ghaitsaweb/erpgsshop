from django.apps import AppConfig


class GSMasterSaleConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "addons.sales.gs_master_sale"
    label = "gs_master_sale"
    verbose_name = "GS Master Sale"

    def ready(self):
        from django.db.models.signals import post_save

        from core.models import Invoice
        from .workflow_extensions import register_master_sale_extensions
        from .workspace import register_master_sale_workspace
        from .ui import register_master_sale_ui
        from .services import sales_invoice_paid_observer

        register_master_sale_workspace()
        register_master_sale_extensions()
        register_master_sale_ui()
        post_save.connect(
            sales_invoice_paid_observer,
            sender=Invoice,
            dispatch_uid="gs_master_sale.invoice_paid_commission",
        )
