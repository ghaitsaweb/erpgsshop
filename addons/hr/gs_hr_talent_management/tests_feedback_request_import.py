from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase

from core.models import Company, Employee

from .imports import (
    FEEDBACK_REQUEST_SHEETS,
    _xlsx_workbook_bytes,
    apply_feedback_request_import,
    validate_feedback_request_import,
)
from .models import (
    FeedbackQuestion,
    FeedbackTemplate,
    FeedbackTemplateLine,
    PerformanceCycle,
    PerformanceCycleParticipant,
    PerformanceFeedbackRequest,
    PerformanceReview,
)


class FeedbackRequestImportTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.company = Company.objects.create(code="FEEDBACK-COMPANY", name="Feedback Import Company")
        reviewer_user = user_model.objects.create_user(username="feedback-reviewer", password="secret")
        self.reviewer = Employee.objects.create(
            company=self.company, employee_id="EMP-001", name="Reviewer", user=reviewer_user
        )
        self.employee = Employee.objects.create(company=self.company, employee_id="EMP-002", name="Subject")
        self.cycle = PerformanceCycle.objects.create(
            company=self.company,
            code="CYCLE-001",
            name="Quarterly Review",
            planned_start_date=date(2027, 1, 1),
            planned_end_date=date(2027, 3, 31),
            owner=reviewer_user,
        )
        PerformanceCycleParticipant.objects.create(cycle=self.cycle, employee=self.employee)
        self.template = FeedbackTemplate.objects.create(
            company=self.company,
            code="TPL-001",
            name="360 Feedback",
            state=FeedbackTemplate.State.ACTIVE,
        )
        question = FeedbackQuestion.objects.create(
            company=self.company,
            code="Q-001",
            name="Collaboration",
            prompt="How well does the employee collaborate?",
        )
        FeedbackTemplateLine.objects.create(template=self.template, question=question)
        self.cycle.feedback_template = self.template
        self.cycle.save(update_fields=["feedback_template", "updated_at"])
        self.review = PerformanceReview.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=self.employee,
            reviewer=self.reviewer,
        )

    def _workbook(self, status="requested"):
        rows_by_sheet = {name: [list(headers)] for name, headers in FEEDBACK_REQUEST_SHEETS.items()}
        rows_by_sheet["Feedback Requests"].append([
            self.company.code, self.cycle.code, self.employee.employee_id, self.reviewer.employee_id, "peer", status,
        ])
        rows_by_sheet["Instructions"].append(["Status", "Validate and preview before confirming."])
        return _xlsx_workbook_bytes(rows_by_sheet)

    def test_import_creates_and_updates_request_idempotently(self):
        payload = validate_feedback_request_import(self.company, self._workbook())
        self.assertEqual((payload["create_count"], payload["update_count"]), (1, 0))
        self.assertEqual(apply_feedback_request_import(self.company, payload), {"created": 1, "updated": 0, "total": 1})
        request = PerformanceFeedbackRequest.objects.get(review=self.review, reviewer=self.reviewer)
        self.assertEqual(request.status, PerformanceFeedbackRequest.Status.REQUESTED)

        repeated = validate_feedback_request_import(self.company, self._workbook(status="in_progress"))
        self.assertEqual((repeated["create_count"], repeated["update_count"]), (0, 1))
        self.assertEqual(apply_feedback_request_import(self.company, repeated), {"created": 0, "updated": 1, "total": 1})
        self.assertEqual(PerformanceFeedbackRequest.objects.get(pk=request.pk).status, PerformanceFeedbackRequest.Status.IN_PROGRESS)
