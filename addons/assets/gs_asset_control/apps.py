from django.apps import AppConfig


class GSAssetControlConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "addons.assets.gs_asset_control"
    label = "gs_asset_control"
    verbose_name = "GS Asset Control"

    def ready(self):
        from .workspace import register_asset_control_workspace

        register_asset_control_workspace()
