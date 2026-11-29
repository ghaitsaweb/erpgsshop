from django.apps import AppConfig
from django.conf import settings


class ERPShopModuleAIAssistantConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "addons.ai.erpshop_moduleai_assistant"
    label = "erpshop_moduleai_assistant"
    verbose_name = "ERPShop Module AI — GashyAI"

    def ready(self):
        if getattr(settings, "FAST_TEST_SCHEMA", False):
            from django.contrib.postgres.indexes import GinIndex

            from .models import AIKnowledgeChunk

            AIKnowledgeChunk._meta.indexes = [
                index for index in AIKnowledgeChunk._meta.indexes
                if not isinstance(index, GinIndex)
            ]

        from modules.apphub.global_ui import register_global_ui_extension

        from .launcher import launcher_is_visible

        register_global_ui_extension(
            "erpshop-moduleai-assistant.launcher",
            "erpshop_moduleai_assistant/gashyai_launcher.html",
            predicate=launcher_is_visible,
            priority=900,
        )
