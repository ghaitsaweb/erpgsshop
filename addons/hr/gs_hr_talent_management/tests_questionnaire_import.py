from django.core.exceptions import ValidationError
from django.test import TestCase
from core.models import Company

from .imports import (
    QUESTIONNAIRE_SHEETS,
    QUESTIONNAIRE_TEMPLATE_SHEETS,
    _xlsx_workbook_bytes,
    apply_questionnaire_import,
    apply_questionnaire_template_import,
    validate_questionnaire_import,
    validate_questionnaire_template_import,
)
from .models import FeedbackQuestion, FeedbackTemplate, FeedbackTemplateLine, FeedbackTemplateSection


class QuestionnaireImportTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(code="COMPANY-CODE", name="Questionnaire Import Company")

    def _workbook(self, *, question_type="likert", scale_points=3, include_options=True):
        rows_by_sheet = {name: [list(headers)] for name, headers in QUESTIONNAIRE_SHEETS.items()}
        rows_by_sheet["Questionnaire Library"].append([
            self.company.code, "", "Q-001", "Collaboration", question_type,
            "How effectively does this employee collaborate?", scale_points, "higher",
        ])
        if include_options:
            for point in range(1, (scale_points or 1) + 1):
                rows_by_sheet["Answer Options"].append([self.company.code, "", "Q-001", point, f"Option {point}"])
        rows_by_sheet["Instructions"].append(["Status", "Validate and preview before confirming."])
        return _xlsx_workbook_bytes(rows_by_sheet)

    def test_questionnaire_import_is_batched_and_idempotent(self):
        payload = validate_questionnaire_import(self.company, self._workbook())

        self.assertEqual((payload["create_count"], payload["update_count"]), (1, 0))
        self.assertEqual(apply_questionnaire_import(self.company, payload), {"created": 1, "updated": 0, "total": 1})
        question = FeedbackQuestion.objects.get(company=self.company, code="Q-001")
        self.assertEqual(question.option_labels["1"], "Option 1")

        repeated = validate_questionnaire_import(self.company, self._workbook())
        self.assertEqual((repeated["create_count"], repeated["update_count"]), (0, 1))
        self.assertEqual(apply_questionnaire_import(self.company, repeated), {"created": 0, "updated": 1, "total": 1})
        self.assertEqual(FeedbackQuestion.objects.filter(company=self.company, code="Q-001").count(), 1)

    def test_likert_question_requires_complete_options(self):
        with self.assertRaisesMessage(ValidationError, "answer options 1 through 3"):
            validate_questionnaire_import(self.company, self._workbook(include_options=False))

    def test_descriptive_question_does_not_accept_options(self):
        with self.assertRaisesMessage(ValidationError, "Descriptive question Q-001 cannot have answer options"):
            validate_questionnaire_import(
                self.company,
                self._workbook(question_type="descriptive", scale_points=None),
            )

    def _template_workbook(self, *, comment_allowed="Yes"):
        rows_by_sheet = {name: [list(headers)] for name, headers in QUESTIONNAIRE_TEMPLATE_SHEETS.items()}
        rows_by_sheet["Questionnaire Templates"].append([
            self.company.code, "", "TPL-001", "Collaboration Review", "feedback_360", "Description", "",
        ])
        rows_by_sheet["Sections"].append([
            self.company.code, "", "TPL-001", "SEC-001", "Core Behaviors", 1, 100,
        ])
        rows_by_sheet["Section Questions"].append([
            self.company.code, "", "TPL-001", "SEC-001", "Q-001", 1, comment_allowed,
        ])
        rows_by_sheet["Instructions"].append(["Status", "Validate and preview before confirming."])
        return _xlsx_workbook_bytes(rows_by_sheet)

    def test_questionnaire_template_import_archives_omitted_structure(self):
        validate_questionnaire_import(self.company, self._workbook())
        apply_questionnaire_import(self.company, validate_questionnaire_import(self.company, self._workbook()))
        payload = validate_questionnaire_template_import(self.company, self._template_workbook())
        self.assertEqual(apply_questionnaire_template_import(self.company, payload), {"created": 1, "updated": 0, "total": 1})
        template = FeedbackTemplate.objects.get(company=self.company, code="TPL-001")
        self.assertEqual(FeedbackTemplateSection.objects.filter(template=template, active=True).count(), 1)
        self.assertEqual(FeedbackTemplateLine.objects.filter(template=template, active=True).count(), 1)

        changed = self._template_workbook(comment_allowed="No")
        changed_payload = validate_questionnaire_template_import(self.company, changed)
        self.assertEqual(apply_questionnaire_template_import(self.company, changed_payload), {"created": 0, "updated": 1, "total": 1})
        self.assertFalse(FeedbackTemplateLine.objects.get(template=template).comment_allowed)

    def test_questionnaire_template_accepts_employee_self_assessment_purpose(self):
        rows_by_sheet = {name: [list(headers)] for name, headers in QUESTIONNAIRE_TEMPLATE_SHEETS.items()}
        rows_by_sheet["Questionnaire Templates"].append([
            self.company.code, "", "TPL-SELF", "Self Assessment", "employee_self_assessment", "", "",
        ])
        rows_by_sheet["Sections"].append([
            self.company.code, "", "TPL-SELF", "SEC-001", "Self Review", 1, 100,
        ])
        rows_by_sheet["Section Questions"].append([
            self.company.code, "", "TPL-SELF", "SEC-001", "Q-001", 1, "No",
        ])
        rows_by_sheet["Instructions"].append(["Status", "Validate and preview before confirming."])
        # Keep the setup dependency explicit: validation must resolve an active question.
        apply_questionnaire_import(self.company, validate_questionnaire_import(self.company, self._workbook()))
        payload = validate_questionnaire_template_import(self.company, _xlsx_workbook_bytes(rows_by_sheet))
        self.assertEqual(payload["templates"][0]["purpose"], "employee_self_assessment")
