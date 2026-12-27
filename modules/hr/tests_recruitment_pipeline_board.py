from django.test import SimpleTestCase

from .detail_config import HR_DETAIL_ENTITY_CONFIG
from .workspace import register_hr_recruitment_workspace


class RecruitmentPipelineBoardConfigTests(SimpleTestCase):
    def test_application_entity_exposes_hmx_pipeline_view_modes(self):
        config = HR_DETAIL_ENTITY_CONFIG["recruitment-applications"]

        self.assertEqual(config["view_modes"], ("kanban", "list", "form"))
        self.assertEqual(config["kanban_group_by"], "status")

    def test_recruitment_workspace_links_to_pipeline_board(self):
        register_hr_recruitment_workspace()
        from modules.apphub.workspaces import app_menu_groups

        recruitment = next(group for group in app_menu_groups("hr") if group["label"] == "Recruitment")
        pipeline = next(item for item in recruitment["items"] if item["label"] == "Pipeline Board")

        self.assertEqual(pipeline["url"], "/app/recruitment-applications/?layout=kanban")
        self.assertEqual(pipeline["permission_entity"], "recruitment-applications")
