from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import Company

from .imports import (
    KPI_LIBRARY_SHEETS,
    _xlsx_workbook_bytes,
    apply_kpi_library_import,
    validate_kpi_library_import,
)
from .models import TalentKPI, TalentKPIScoringClass


class KPILibraryImportTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(code="COMPANY-CODE", name="KPI Library Company")

    def _workbook(self, *, include_third_class=False):
        rows_by_sheet = {name: [list(headers)] for name, headers in KPI_LIBRARY_SHEETS.items()}
        rows_by_sheet["KPI Library"].append([
            self.company.code, "", "Service Quality", "KPI-001", "Customer service quality",
            "individual", "", "", "manual", "", "", "", "", "higher", "", True, "likert",
        ])
        rows_by_sheet["Likert Scale"].extend([
            ["KPI-001", "Service Quality", 1, "Needs Improvement", "Needs close support.", True],
            ["KPI-001", "Service Quality", 2, "Meets Expectations", "Consistently meets expectations.", True],
        ])
        if include_third_class:
            rows_by_sheet["Likert Scale"].append(
                ["KPI-001", "Service Quality", 3, "Exceeds Expectations", "Regularly exceeds expectations.", True]
            )
        rows_by_sheet["Instructions"].append(["Status", "Validate and preview before confirming."])
        return _xlsx_workbook_bytes(rows_by_sheet)

    def test_likert_import_is_idempotent_and_archives_omitted_classes(self):
        payload = validate_kpi_library_import(self.company, self._workbook(include_third_class=True))
        self.assertEqual((payload["create_count"], payload["update_count"]), (1, 0))
        result = apply_kpi_library_import(self.company, payload)
        self.assertEqual(result, {"created": 1, "updated": 0, "classes_created": 3, "classes_updated": 0, "total": 1})
        kpi = TalentKPI.objects.get(company=self.company, code="KPI-001")
        self.assertEqual(kpi.scoring_method, TalentKPI.ScoringMethod.LIKERT)
        self.assertEqual(TalentKPIScoringClass.objects.filter(kpi=kpi, active=True).count(), 3)

        repeated = validate_kpi_library_import(self.company, self._workbook())
        self.assertEqual((repeated["create_count"], repeated["update_count"]), (0, 1))
        apply_kpi_library_import(self.company, repeated)
        self.assertEqual(TalentKPIScoringClass.objects.filter(kpi=kpi, active=True).count(), 2)
        self.assertEqual(TalentKPIScoringClass.objects.filter(kpi=kpi, active=False).count(), 1)

    def test_numeric_kpi_requires_bounds_and_unit(self):
        rows_by_sheet = {name: [list(headers)] for name, headers in KPI_LIBRARY_SHEETS.items()}
        rows_by_sheet["KPI Library"].append([
            self.company.code, "", "Orders", "KPI-002", "Orders processed", "team",
            "", "0", "manual", "", "", "", "", "higher", "Count", True, "numeric",
        ])
        rows_by_sheet["Instructions"].append(["Status", "Validate and preview before confirming."])
        with self.assertRaisesMessage(ValidationError, "Upper Bound is required"):
            validate_kpi_library_import(self.company, _xlsx_workbook_bytes(rows_by_sheet))

    def test_likert_scale_points_must_be_consecutive(self):
        rows_by_sheet = {name: [list(headers)] for name, headers in KPI_LIBRARY_SHEETS.items()}
        rows_by_sheet["KPI Library"].append([
            self.company.code, "", "Service Quality", "KPI-003", "Customer service quality",
            "individual", "", "", "manual", "", "", "", "", "higher", "", True, "likert",
        ])
        rows_by_sheet["Likert Scale"].extend([
            ["KPI-003", "Service Quality", 1, "Needs Improvement", "Needs close support.", True],
            ["KPI-003", "Service Quality", 3, "Exceeds Expectations", "Regularly exceeds expectations.", True],
        ])
        rows_by_sheet["Instructions"].append(["Status", "Validate and preview before confirming."])
        with self.assertRaisesMessage(ValidationError, "consecutive beginning at 1"):
            validate_kpi_library_import(self.company, _xlsx_workbook_bytes(rows_by_sheet))
