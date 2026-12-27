from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import Company
from modules.hr.models import JobPosition

from .imports import KPI_TEMPLATE_SHEETS, _xlsx_workbook_bytes
from .kpi_template_import import apply_kpi_template_import, validate_kpi_template_import
from .models import (
    CompetencyTemplate,
    TalentKPI,
    TalentCompetencyJobTemplateAssignment,
    TalentKPIJobTemplateAssignment,
    TalentKPIScoringClass,
    TalentKPITemplate,
    TalentKPITemplateLine,
)


class KPITemplateImportTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(code="COMPANY-CODE", name="KPI Template Company")
        self.kpi = TalentKPI.objects.create(
            company=self.company,
            code="KPI-001",
            name="Service Quality",
            level=TalentKPI.Level.INDIVIDUAL,
            scoring_method=TalentKPI.ScoringMethod.LIKERT,
        )
        self.other_kpi = TalentKPI.objects.create(
            company=self.company,
            code="KPI-002",
            name="Communication",
            level=TalentKPI.Level.INDIVIDUAL,
            scoring_method=TalentKPI.ScoringMethod.LIKERT,
        )
        for kpi in (self.kpi, self.other_kpi):
            TalentKPIScoringClass.objects.create(kpi=kpi, sequence=1, name="Meets", description="Meets expectations.")

    def _workbook(self, *, include_second_line=True):
        rows_by_sheet = {name: [list(headers)] for name, headers in KPI_TEMPLATE_SHEETS.items()}
        rows_by_sheet["KPI Template"].append([
            "KPI-TPL-001", "Service Template", "Service KPI template", self.company.code, "", "likert", True,
        ])
        rows_by_sheet["KPI Template Lines"].append([
            "KPI-TPL-001", "KPI-001", 1, 60, "Meets", "likert", True,
        ])
        if include_second_line:
            rows_by_sheet["KPI Template Lines"].append([
                "KPI-TPL-001", "KPI-002", 2, 40, "Meets", "likert", True,
            ])
        rows_by_sheet["Instructions"].append(["Status", "Validate and preview before confirming."])
        return _xlsx_workbook_bytes(rows_by_sheet)

    def test_import_is_idempotent_and_archives_omitted_lines(self):
        payload = validate_kpi_template_import(self.company, self._workbook())
        self.assertEqual((payload["create_count"], payload["update_count"]), (1, 0))
        result = apply_kpi_template_import(self.company, payload)
        self.assertEqual(result, {"created": 1, "updated": 0, "lines_created": 2, "lines_updated": 0, "total": 1})
        template = TalentKPITemplate.objects.get(company=self.company, code="KPI-TPL-001")
        self.assertEqual(template.level, TalentKPI.Level.INDIVIDUAL)
        self.assertEqual(template.weighted_total, 100)

        repeated = validate_kpi_template_import(self.company, self._workbook(include_second_line=False))
        self.assertEqual((repeated["create_count"], repeated["update_count"]), (0, 1))
        apply_kpi_template_import(self.company, repeated)
        self.assertEqual(TalentKPITemplateLine.objects.filter(template=template, active=True).count(), 1)
        self.assertEqual(TalentKPITemplateLine.objects.filter(template=template, active=False).count(), 1)

    def test_import_rejects_mixed_kpi_levels(self):
        self.other_kpi.level = TalentKPI.Level.TEAM
        self.other_kpi.save(update_fields=["level"])
        with self.assertRaisesMessage(ValidationError, "same KPI level"):
            validate_kpi_template_import(self.company, self._workbook())

    def test_job_position_assignment_is_company_scoped(self):
        template = TalentKPITemplate.objects.create(
            company=self.company,
            code="KPI-TPL-001",
            name="Service Template",
            level=TalentKPI.Level.INDIVIDUAL,
            scoring_method=TalentKPI.ScoringMethod.LIKERT,
        )
        position = JobPosition.objects.create(company=self.company, code="POS-001", name="Service Associate")
        assignment = TalentKPIJobTemplateAssignment(
            company=self.company,
            job_position=position,
            template=template,
        )
        assignment.full_clean()
        assignment.save()
        self.assertEqual(position.talent_kpi_template_assignments.get(), assignment)

    def test_competency_template_job_position_assignment_requires_active_same_company_template(self):
        template = CompetencyTemplate.objects.create(
            company=self.company,
            code="COMP-TPL-001",
            name="Service Competencies",
            state=CompetencyTemplate.State.ACTIVE,
        )
        position = JobPosition.objects.create(company=self.company, code="POS-002", name="Service Lead")
        assignment = TalentCompetencyJobTemplateAssignment(
            company=self.company,
            job_position=position,
            template=template,
        )
        assignment.full_clean()
        assignment.save()
        self.assertEqual(position.talent_competency_template_assignments.get(), assignment)

        template.state = CompetencyTemplate.State.DRAFT
        template.save(update_fields=["state"])
        with self.assertRaisesMessage(ValidationError, "Only an active competency template"):
            assignment.full_clean()
