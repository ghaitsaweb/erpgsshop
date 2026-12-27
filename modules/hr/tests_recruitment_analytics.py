from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from core.models import Company

from .dashboard import build_hr_analytics
from .models import Candidate, Department, JobPosition, RecruitmentApplication


class RecruitmentAnalyticsTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(username="recruitment-analytics", password="test")
        self.company = Company.objects.create(code="RAN", name="Recruitment Analytics")
        self.department = Department.objects.create(company=self.company, code="OPS", name="Operations")
        self.position = JobPosition.objects.create(
            company=self.company,
            department=self.department,
            code="OPS-ANALYTICS",
            name="Operations Analyst",
        )

    def _application(self, index, status=RecruitmentApplication.Status.APPLIED):
        candidate = Candidate.objects.create(
            company=self.company,
            job_title=self.position.name,
            name=f"Analytics Candidate {index}",
            email=f"analytics-{index}@example.test",
        )
        return RecruitmentApplication.objects.create(
            company=self.company,
            candidate=candidate,
            job_position=self.position,
            recruiter=self.user,
            score=80,
            status=status,
        )

    def test_dashboard_reports_funnel_and_period_kpis(self):
        self._application(1)
        self._application(2, RecruitmentApplication.Status.HIRED)

        payload = build_hr_analytics("recruitment-analytics", self.user, {"period": "month"})

        self.assertEqual(payload["record_count"], 2)
        self.assertEqual(next(row["count"] for row in payload["funnel"] if row["key"] == "hired"), 1)
        self.assertEqual(payload["metrics"][3]["value"], "50.00%")

    def test_dashboard_query_count_does_not_grow_with_application_count(self):
        self._application(1)
        with CaptureQueriesContext(connection) as small:
            build_hr_analytics("recruitment-analytics", self.user, {"period": "month"})
        for index in range(2, 12):
            self._application(index)
        with CaptureQueriesContext(connection) as large:
            build_hr_analytics("recruitment-analytics", self.user, {"period": "month"})

        self.assertLessEqual(len(large), len(small) + 1)
