from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.messages.storage.fallback import FallbackStorage
from django.test import RequestFactory, TestCase

from core.models import Company, Employee

from .models import (
    Competency,
    CompetencyCategory,
    PerformanceCycle,
    PerformanceCycleParticipant,
    PerformanceReview,
    PerformanceReviewCompetency,
    PerformanceReviewKPI,
    TalentKPI,
)
from .review_workspace import build_talent_performance_evaluation_workspace, save_talent_performance_evaluation_workspace


class PerformanceEvaluationWorkspaceTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(code="WORKSPACE-COMPANY", name="Workspace Company")
        self.user = get_user_model().objects.create_superuser(username="evaluation-workspace", password="test")
        self.employee = Employee.objects.create(company=self.company, employee_id="EMP-001", name="Employee")
        self.reviewer = Employee.objects.create(company=self.company, employee_id="EMP-002", name="Reviewer")
        self.cycle = PerformanceCycle.objects.create(
            company=self.company,
            code="CYCLE-001",
            name="Annual Review",
            owner=self.user,
            planned_start_date=date(2026, 1, 1),
            planned_end_date=date(2026, 12, 31),
        )
        PerformanceCycleParticipant.objects.create(cycle=self.cycle, employee=self.employee)
        self.review = PerformanceReview.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=self.employee,
            reviewer=self.reviewer,
        )
        kpi = TalentKPI.objects.create(
            company=self.company,
            code="KPI-001",
            name="Service KPI",
            lower_bound=0,
            upper_bound=100,
        )
        self.kpi_line = PerformanceReviewKPI.objects.create(
            review=self.review,
            kpi=kpi,
            adjusted_target=100,
            lower_bound=0,
            upper_bound=100,
            weight=100,
        )
        category = CompetencyCategory.objects.create(company=self.company, code="CORE", name="Core")
        competency = Competency.objects.create(company=self.company, category=category, code="COMP-001", name="Collaboration")
        self.competency_line = PerformanceReviewCompetency.objects.create(
            review=self.review, competency=competency, weight=100
        )

    def _request(self, data, user=None):
        request = RequestFactory().post("/apps/hr/feature/talent-performance-evaluation/", data)
        request.user = user or self.user
        request.session = {}
        request._messages = FallbackStorage(request)
        return request

    def test_workspace_saves_kpi_and_competency_lines_in_one_transaction(self):
        analytics = build_talent_performance_evaluation_workspace(self.user, {"review": str(self.review.pk)})
        token = analytics["selected_review"]["version_token"]
        request = self._request({
            "review_id": self.review.pk,
            "version_token": token,
            "workspace_action": "save",
            "score": "4.25",
            "strengths": "Strong service ownership",
            "development_plan": "Coach peers",
            f"kpi_{self.kpi_line.pk}_current_value": "75",
            f"kpi_{self.kpi_line.pk}_self_score": "75",
            f"kpi_{self.kpi_line.pk}_manager_score": "80",
            f"kpi_{self.kpi_line.pk}_note": "Evidence received",
            f"competency_{self.competency_line.pk}_rating": "4",
            f"competency_{self.competency_line.pk}_note": "Strong collaboration",
        })

        response = save_talent_performance_evaluation_workspace(request)

        self.assertEqual(response.status_code, 302)
        self.kpi_line.refresh_from_db()
        self.competency_line.refresh_from_db()
        self.review.refresh_from_db()
        self.assertEqual(self.kpi_line.current_value, Decimal("75"))
        self.assertEqual(self.kpi_line.status, PerformanceReviewKPI.Status.ON_TRACK)
        self.assertEqual(self.competency_line.rating, Decimal("4"))
        self.assertEqual(self.review.score, Decimal("4.25"))

    def test_workspace_rejects_stale_version_without_mutating_lines(self):
        analytics = build_talent_performance_evaluation_workspace(self.user, {"review": str(self.review.pk)})
        request = self._request({
            "review_id": self.review.pk,
            "version_token": "stale-token",
            "workspace_action": "save",
            f"kpi_{self.kpi_line.pk}_current_value": "75",
        })

        save_talent_performance_evaluation_workspace(request)

        self.kpi_line.refresh_from_db()
        self.assertIsNone(self.kpi_line.current_value)
        self.assertNotEqual(analytics["selected_review"]["version_token"], "stale-token")

    def test_employee_self_review_can_edit_self_evidence_but_not_manager_decision(self):
        self_service_user = get_user_model().objects.create_user(
            username="evaluation-self-service", password="test"
        )
        self_service_user.groups.add(Group.objects.get_or_create(name="HR User")[0])
        self.employee.user = self_service_user
        self.employee.save(update_fields=["user", "updated_at"])
        analytics = build_talent_performance_evaluation_workspace(
            self_service_user, {"review": str(self.review.pk)}
        )
        selected = analytics["selected_review"]
        self.assertEqual(selected["access_mode"], "self")
        self.assertTrue(selected["can_edit"])
        self.assertFalse(selected["can_manage"])
        self.assertFalse(selected["can_start"])
        token = selected["version_token"]
        request = self._request(
            {
                "review_id": self.review.pk,
                "version_token": token,
                "workspace_action": "save",
                "score": "1",
                "strengths": "Should not be changed by self review",
                "development_plan": "Should not be changed by self review",
                f"kpi_{self.kpi_line.pk}_current_value": "75",
                f"kpi_{self.kpi_line.pk}_self_score": "70",
                f"kpi_{self.kpi_line.pk}_manager_score": "95",
                f"kpi_{self.kpi_line.pk}_note": "Employee evidence",
                f"competency_{self.competency_line.pk}_rating": "4",
                f"competency_{self.competency_line.pk}_note": "Employee reflection",
            },
            user=self_service_user,
        )

        save_talent_performance_evaluation_workspace(request)

        self.kpi_line.refresh_from_db()
        self.competency_line.refresh_from_db()
        self.review.refresh_from_db()
        self.assertEqual(self.kpi_line.current_value, Decimal("75"))
        self.assertEqual(self.kpi_line.self_score, Decimal("70"))
        self.assertIsNone(self.kpi_line.manager_score)
        self.assertEqual(self.kpi_line.note, "Employee evidence")
        self.assertEqual(self.competency_line.rating, Decimal("4"))
        self.assertEqual(self.review.score, Decimal("0"))
        self.assertEqual(self.review.strengths, "")
        self.assertEqual(self.review.development_plan, "")
