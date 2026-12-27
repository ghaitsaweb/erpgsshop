from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase

from core.models import Company, Employee

from .imports import (
    PERFORMANCE_REVIEW_SHEETS,
    _xlsx_workbook_bytes,
    apply_performance_review_import,
    validate_performance_review_import,
)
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


class PerformanceReviewImportTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.company = Company.objects.create(code="REVIEW-COMPANY", name="Review Import Company")
        self.reviewer_user = user_model.objects.create_user(username="reviewer", password="secret")
        self.reviewer = Employee.objects.create(
            company=self.company, employee_id="EMP-001", name="Reviewer", user=self.reviewer_user
        )
        self.employee = Employee.objects.create(company=self.company, employee_id="EMP-002", name="Review Employee")
        self.cycle = PerformanceCycle.objects.create(
            company=self.company,
            code="CYCLE-001",
            name="Quarterly Review",
            planned_start_date=date(2027, 1, 1),
            planned_end_date=date(2027, 3, 31),
            owner=self.reviewer_user,
        )
        PerformanceCycleParticipant.objects.create(cycle=self.cycle, employee=self.employee)
        category = CompetencyCategory.objects.create(company=self.company, code="CORE", name="Core")
        self.competency = Competency.objects.create(
            company=self.company, category=category, code="COMP-001", name="Collaboration"
        )
        self.kpi = TalentKPI.objects.create(
            company=self.company,
            code="KPI-001",
            name="Service KPI",
            lower_bound=0,
            upper_bound=100,
        )

    def _workbook(self, score="3", include_kpi=False):
        rows_by_sheet = {name: [list(headers)] for name, headers in PERFORMANCE_REVIEW_SHEETS.items()}
        rows_by_sheet["Performance Reviews"].append([
            self.company.code, self.cycle.code, self.employee.employee_id, self.reviewer.employee_id,
            score, "Strengths", "Development plan", "Draft",
        ])
        rows_by_sheet["Competency Ratings"].append([
            self.company.code, self.cycle.code, self.employee.employee_id, self.reviewer.employee_id,
            self.competency.code, score, 100, "Good collaboration",
        ])
        if include_kpi:
            rows_by_sheet["KPI Ratings"].append([
                self.company.code, self.cycle.code, self.employee.employee_id, self.reviewer.employee_id,
                self.kpi.code, 100, 100, 75, 75, "", 100, "Good service result",
            ])
        rows_by_sheet["Instructions"].append(["Status", "Validate and preview before confirming."])
        return _xlsx_workbook_bytes(rows_by_sheet)

    def test_import_creates_review_and_competency_rating_idempotently(self):
        payload = validate_performance_review_import(self.company, self._workbook())
        self.assertEqual((payload["create_count"], payload["update_count"]), (1, 0))
        self.assertEqual(apply_performance_review_import(self.company, payload), {"created": 2, "updated": 0, "total": 2})
        review = PerformanceReview.objects.get(cycle=self.cycle, employee=self.employee, reviewer=self.reviewer)
        self.assertEqual(review.score, 3)
        self.assertEqual(PerformanceReviewCompetency.objects.get(review=review).rating, 3)

        repeated = validate_performance_review_import(self.company, self._workbook(score="4"))
        self.assertEqual((repeated["create_count"], repeated["update_count"]), (0, 1))
        self.assertEqual(apply_performance_review_import(self.company, repeated), {"created": 0, "updated": 2, "total": 2})
        self.assertEqual(PerformanceReview.objects.get(pk=review.pk).score, 4)

    def test_import_creates_kpi_rating_and_retries_idempotently(self):
        payload = validate_performance_review_import(self.company, self._workbook(include_kpi=True))
        self.assertEqual(payload["kpi_rating_count"], 1)
        self.assertEqual(apply_performance_review_import(self.company, payload), {"created": 3, "updated": 0, "total": 3})
        review = PerformanceReview.objects.get(cycle=self.cycle, employee=self.employee, reviewer=self.reviewer)
        rating = PerformanceReviewKPI.objects.get(review=review, kpi=self.kpi)
        self.assertEqual(rating.current_value, 75)
        self.assertEqual(rating.self_score, 75)
        self.assertEqual(rating.status, PerformanceReviewKPI.Status.ON_TRACK)

        repeated = validate_performance_review_import(self.company, self._workbook(score="4", include_kpi=True))
        self.assertEqual(apply_performance_review_import(self.company, repeated), {"created": 0, "updated": 3, "total": 3})
        rating.refresh_from_db()
        self.assertEqual(rating.current_value, 75)
