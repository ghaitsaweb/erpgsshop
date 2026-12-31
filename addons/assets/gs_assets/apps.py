from django.apps import AppConfig


class GSAssetsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "addons.assets.gs_assets"
    label = "gs_assets"
    verbose_name = "GS Assets"

    def ready(self):
        from .workspace import register_assets_workspace

        register_assets_workspace()
