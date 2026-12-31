from django.apps import AppConfig


class GSManufacturingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "addons.manufacturing.gs_manuf"
    label = "gs_manuf"
    verbose_name = "GS Manufacturing"

    def ready(self):
        from .workspace import register_manufacturing_workspace

        register_manufacturing_workspace()
