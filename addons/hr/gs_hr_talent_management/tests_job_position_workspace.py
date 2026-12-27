from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage
from django.test import RequestFactory, TestCase

from core.models import Company
from modules.hr.models import JobPosition

from .dashboard import build_talent_job_position_workspace_dashboard
from .job_position_workspace import save_job_position_workspace
from .models import TalentKPIJobTemplateAssignment, TalentKPITemplate


class JobPositionWorkspaceTests(TestCase):
    def test_workspace_batches_assignment_visibility_and_employee_counts(self):
        company = Company.objects.create(code="COMPANY-CODE", name="Workspace Company")
        position = JobPosition.objects.create(company=company, code="POS-001", name="Service Associate")
        template = TalentKPITemplate.objects.create(company=company, code="KPI-TPL-001", name="Service KPI")
        TalentKPIJobTemplateAssignment.objects.create(company=company, job_position=position, template=template)
        user = get_user_model().objects.create_superuser(username="job-position-workspace", password="test")

        analytics = build_talent_job_position_workspace_dashboard(user, {})

        self.assertEqual(analytics["selected_job"]["code"], "POS-001")
        self.assertEqual(analytics["selected_job"]["coverage"], "1/2")
        self.assertEqual(analytics["selected_job"]["readiness"], "ready")

    def test_workspace_save_archives_cleared_assignment_and_rejects_stale_token(self):
        company = Company.objects.create(code="COMPANY-CODE", name="Workspace Company")
        position = JobPosition.objects.create(company=company, code="POS-001", name="Service Associate")
        template = TalentKPITemplate.objects.create(company=company, code="KPI-TPL-001", name="Service KPI")
        assignment = TalentKPIJobTemplateAssignment.objects.create(
            company=company, job_position=position, template=template
        )
        user = get_user_model().objects.create_superuser(username="job-position-writer", password="test")
        analytics = build_talent_job_position_workspace_dashboard(user, {})
        request_factory = RequestFactory()
        request = request_factory.post(
            "/apps/hr/feature/talent-job-position-workspace/",
            {
                "job_position_id": position.pk,
                "version_token": analytics["selected_job"]["version_token"],
                "kpi_template_id": "",
                "competency_template_id": "",
            },
        )
        request.user = user
        request.session = {}
        request._messages = FallbackStorage(request)

        response = save_job_position_workspace(request)

        self.assertEqual(response.status_code, 302)
        assignment.refresh_from_db()
        self.assertFalse(assignment.active)

        stale_request = request_factory.post(
            "/apps/hr/feature/talent-job-position-workspace/",
            {
                "job_position_id": position.pk,
                "version_token": analytics["selected_job"]["version_token"],
                "kpi_template_id": template.pk,
                "competency_template_id": "",
            },
        )
        stale_request.user = user
        stale_request.session = {}
        stale_request._messages = FallbackStorage(stale_request)
        save_job_position_workspace(stale_request)
        assignment.refresh_from_db()
        self.assertFalse(assignment.active)
