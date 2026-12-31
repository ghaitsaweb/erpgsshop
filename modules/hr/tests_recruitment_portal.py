from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Company

from .models import Department, JobPosition, RecruitmentApplication


class RecruitmentPortalTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(code="PORTAL", name="Portal Company")
        self.department = Department.objects.create(company=self.company, code="OPS", name="Operations")
        self.position = JobPosition.objects.create(
            company=self.company,
            department=self.department,
            code="OPS-PORTAL",
            name="Portal Operations Associate",
            description="Internal description",
            recruitment_enabled=True,
            portal_slug="operations-associate",
            portal_published_at=timezone.now() - timedelta(hours=1),
            portal_description="Public vacancy description",
        )

    def test_public_portal_lists_only_published_vacancies(self):
        response = self.client.get(reverse("public_job_portal", args=[self.company.code]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Portal Operations Associate")
        self.assertNotContains(response, "Public vacancy description")

        self.position.portal_published_at = None
        self.position.save(update_fields=["portal_published_at", "updated_at"])
        response = self.client.get(reverse("public_job_portal", args=[self.company.code]))
        self.assertNotContains(response, "Portal Operations Associate")

    def test_anonymous_application_creates_recruitment_application(self):
        response = self.client.post(
            reverse("public_job_apply", args=[self.company.code, self.position.portal_slug]),
            {"name": "Portal Applicant", "email": "portal@example.test", "phone": "08123"},
        )
        self.assertRedirects(
            response,
            reverse("public_job_application_success", args=[self.company.code, self.position.portal_slug]),
        )
        application = RecruitmentApplication.objects.get(company=self.company)
        self.assertEqual(application.source, "job_portal")
        self.assertEqual(application.candidate.email, "portal@example.test")

    def test_duplicate_active_application_is_rejected(self):
        payload = {"name": "Portal Applicant", "email": "duplicate@example.test", "phone": "08123"}
        apply_url = reverse("public_job_apply", args=[self.company.code, self.position.portal_slug])
        self.client.post(apply_url, payload)
        response = self.client.post(apply_url, payload)

        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "already has an active application", status_code=400)
        self.assertEqual(RecruitmentApplication.objects.count(), 1)
