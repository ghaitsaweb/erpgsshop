from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import Company
from modules.hr.models import JobPosition

from .imports import _xlsx_workbook_bytes
from .job_position_template_assignment_import import (
    JOB_POSITION_ASSIGNMENT_SHEETS,
    apply_job_position_template_assignment_import,
    validate_job_position_template_assignment_import,
)
from .models import (
    CompetencyTemplate,
    TalentCompetencyJobTemplateAssignment,
    TalentKPIJobTemplateAssignment,
    TalentKPITemplate,
)


class JobPositionTemplateAssignmentImportTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(code="COMPANY-CODE", name="Assignment Company")
        self.position = JobPosition.objects.create(company=self.company, code="POS-001", name="Service Associate")
        self.kpi_template = TalentKPITemplate.objects.create(
            company=self.company, code="KPI-TPL-001", name="Service KPI", active=True
        )
        self.competency_template = CompetencyTemplate.objects.create(
            company=self.company,
            code="COMP-TPL-001",
            name="Service Competencies",
            state=CompetencyTemplate.State.ACTIVE,
            active=True,
        )

    def _workbook(self, *, kpi="KPI-TPL-001", competency="COMP-TPL-001"):
        rows = {name: [list(headers)] for name, headers in JOB_POSITION_ASSIGNMENT_SHEETS.items()}
        rows["Instructions"].append(["Status", "Validate and preview before confirming."])
        rows["Job Position Templates"].append([
            self.company.code, "", self.position.code, self.position.name, kpi, competency,
        ])
        return _xlsx_workbook_bytes(rows)

    def test_import_creates_both_supported_assignments_and_archives_clear(self):
        payload = validate_job_position_template_assignment_import(self.company, self._workbook())
        self.assertEqual((payload["create_count"], payload["update_count"]), (2, 0))
        self.assertEqual(apply_job_position_template_assignment_import(self.company, payload), {"created": 2, "updated": 0, "total": 1})
        self.assertTrue(TalentKPIJobTemplateAssignment.objects.get(job_position=self.position).active)
        self.assertTrue(TalentCompetencyJobTemplateAssignment.objects.get(job_position=self.position).active)

        repeated = validate_job_position_template_assignment_import(self.company, self._workbook(kpi="CLEAR"))
        self.assertEqual(repeated["update_count"], 1)
        apply_job_position_template_assignment_import(self.company, repeated)
        self.assertFalse(TalentKPIJobTemplateAssignment.objects.get(job_position=self.position).active)
        self.assertTrue(TalentCompetencyJobTemplateAssignment.objects.get(job_position=self.position).active)

    def test_import_rejects_unknown_job_position(self):
        rows = {name: [list(headers)] for name, headers in JOB_POSITION_ASSIGNMENT_SHEETS.items()}
        rows["Job Position Templates"].append([
            self.company.code, "", "UNKNOWN", "", "KPI-TPL-001", "",
        ])
        with self.assertRaisesMessage(ValidationError, "Job Position Code UNKNOWN"):
            validate_job_position_template_assignment_import(self.company, _xlsx_workbook_bytes(rows))
