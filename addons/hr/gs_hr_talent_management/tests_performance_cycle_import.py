from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import Company, Employee

from .imports import (
    PERFORMANCE_CYCLE_SHEETS,
    _xlsx_workbook_bytes,
    apply_performance_cycle_import,
    validate_performance_cycle_import,
)
from .models import PerformanceCycle, PerformanceCycleParticipant


class PerformanceCycleImportTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.company = Company.objects.create(code="CYCLE-COMPANY", name="Cycle Import Company")
        self.owner_user = user_model.objects.create_user(username="cycle-owner", password="secret")
        self.owner = Employee.objects.create(
            company=self.company, employee_id="EMP-001", name="Cycle Owner", user=self.owner_user
        )
        self.manager = Employee.objects.create(company=self.company, employee_id="EMP-002", name="Cycle Manager")
        self.employee = Employee.objects.create(
            company=self.company,
            employee_id="EMP-003",
            name="Cycle Employee",
            supervisor=self.manager,
        )

    def _workbook(self, status="Draft"):
        rows_by_sheet = {name: [list(headers)] for name, headers in PERFORMANCE_CYCLE_SHEETS.items()}
        rows_by_sheet["Evaluation Cycles"].append([
            self.company.code, "", "CYCLE-001", "Quarterly Review", "Cycle description",
            "2027-01-01", "2027-03-31", self.owner.employee_id, status,
        ])
        rows_by_sheet["Planning Employees"].append(["CYCLE-001", self.employee.employee_id, 1])
        rows_by_sheet["Instructions"].append(["Status", "Validate and preview before confirming."])
        return _xlsx_workbook_bytes(rows_by_sheet)

    def test_import_is_idempotent_and_keeps_manager_workflow_explicit(self):
        payload = validate_performance_cycle_import(self.company, self._workbook(status="Confirmed"))
        self.assertEqual((payload["create_count"], payload["update_count"]), (1, 0))
        result = apply_performance_cycle_import(self.company, payload)
        self.assertEqual(result, {"created": 2, "updated": 0, "total": 2})
        cycle = PerformanceCycle.objects.get(company=self.company, code="CYCLE-001")
        self.assertEqual(cycle.status, PerformanceCycle.Status.MANAGER_REVIEW)
        participant = PerformanceCycleParticipant.objects.get(cycle=cycle, employee=self.employee)
        self.assertEqual(participant.manager, self.manager)

        repeated = validate_performance_cycle_import(self.company, self._workbook(status="Draft"))
        self.assertEqual((repeated["create_count"], repeated["update_count"]), (0, 1))
        self.assertEqual(apply_performance_cycle_import(self.company, repeated), {"created": 0, "updated": 1, "total": 2})
        self.assertEqual(PerformanceCycleParticipant.objects.filter(cycle=cycle).count(), 1)

    def test_import_rejects_unknown_participant_cycle(self):
        rows_by_sheet = {name: [list(headers)] for name, headers in PERFORMANCE_CYCLE_SHEETS.items()}
        rows_by_sheet["Evaluation Cycles"].append([
            self.company.code, "", "CYCLE-001", "Quarterly Review", "", "2027-01-01", "2027-03-31", self.owner.employee_id, "Draft",
        ])
        rows_by_sheet["Planning Employees"].append(["MISSING", self.employee.employee_id, 1])
        rows_by_sheet["Instructions"].append(["Status", "Validate and preview before confirming."])
        with self.assertRaisesMessage(ValidationError, "unknown Cycle Code MISSING"):
            validate_performance_cycle_import(self.company, _xlsx_workbook_bytes(rows_by_sheet))
