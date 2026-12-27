from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import Company

from .imports import (
    COMPETENCY_TEMPLATE_SHEETS,
    _xlsx_workbook_bytes,
    apply_competency_template_import,
    validate_competency_template_import,
)
from .models import Competency, CompetencyCategory, CompetencyLevel, CompetencyTemplate, CompetencyTemplateLine


class CompetencyTemplateImportTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(code="COMPANY-CODE", name="Competency Template Company")
        category = CompetencyCategory.objects.create(company=self.company, code="CAT-001", name="Leadership")
        competency = Competency.objects.create(
            company=self.company,
            category=category,
            code="COMP-001",
            name="Collaboration",
            scoring_method=Competency.ScoringMethod.MIN_MAX,
        )
        CompetencyLevel.objects.create(
            competency=competency,
            sequence=1,
            name="Advanced",
            minimum_score=4,
            description="Consistently demonstrates the behavior.",
        )

    def _workbook(self, *, include_second_line=False, active=True):
        rows_by_sheet = {name: [list(headers)] for name, headers in COMPETENCY_TEMPLATE_SHEETS.items()}
        rows_by_sheet["Competency Template"].append([
            "COMP-TPL-001", "Leadership Matrix", self.company.code, "", "min_max", active,
        ])
        rows_by_sheet["Competency Template Lines"].append([
            "COMP-TPL-001", "COMP-001", "Advanced", 1, 100, "min_max", True,
        ])
        if include_second_line:
            rows_by_sheet["Competency Template Lines"].append([
                "COMP-TPL-001", "COMP-002", "Advanced", 2, 0, "min_max", False,
            ])
        rows_by_sheet["Instructions"].append(["Status", "Validate and preview before confirming."])
        return _xlsx_workbook_bytes(rows_by_sheet)

    def test_import_is_idempotent_and_preserves_activation_as_a_separate_step(self):
        payload = validate_competency_template_import(self.company, self._workbook())
        self.assertEqual((payload["create_count"], payload["update_count"]), (1, 0))
        result = apply_competency_template_import(self.company, payload)
        self.assertEqual(result, {"created": 1, "updated": 0, "lines_created": 1, "lines_updated": 0, "total": 1})
        template = CompetencyTemplate.objects.get(company=self.company, code="COMP-TPL-001")
        self.assertEqual(template.state, CompetencyTemplate.State.DRAFT)
        self.assertTrue(template.active)
        self.assertEqual(CompetencyTemplateLine.objects.filter(template=template, active=True).count(), 1)

        repeated = validate_competency_template_import(self.company, self._workbook(active=False))
        self.assertEqual((repeated["create_count"], repeated["update_count"]), (0, 1))
        apply_competency_template_import(self.company, repeated)
        template.refresh_from_db()
        self.assertFalse(template.active)
        self.assertEqual(CompetencyTemplate.objects.filter(company=self.company, code="COMP-TPL-001").count(), 1)

    def test_import_rejects_active_template_update(self):
        template = CompetencyTemplate.objects.create(
            company=self.company,
            code="COMP-TPL-001",
            name="Existing Active Matrix",
            scoring_method=Competency.ScoringMethod.MIN_MAX,
            state=CompetencyTemplate.State.ACTIVE,
        )
        with self.assertRaisesMessage(ValidationError, "Active competency template(s) cannot be updated"):
            validate_competency_template_import(self.company, self._workbook())
        self.assertEqual(template.state, CompetencyTemplate.State.ACTIVE)

    def test_active_line_weight_must_total_one_hundred(self):
        rows_by_sheet = {name: [list(headers)] for name, headers in COMPETENCY_TEMPLATE_SHEETS.items()}
        rows_by_sheet["Competency Template"].append([
            "COMP-TPL-001", "Leadership Matrix", self.company.code, "", "min_max", True,
        ])
        rows_by_sheet["Competency Template Lines"].append([
            "COMP-TPL-001", "COMP-001", "Advanced", 1, 50, "min_max", True,
        ])
        rows_by_sheet["Instructions"].append(["Status", "Validate and preview before confirming."])
        with self.assertRaisesMessage(ValidationError, "must total 100.00"):
            validate_competency_template_import(self.company, _xlsx_workbook_bytes(rows_by_sheet))
