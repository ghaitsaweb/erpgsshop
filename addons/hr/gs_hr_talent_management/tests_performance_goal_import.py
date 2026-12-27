from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase

from core.models import Company, Employee

from .imports import (
    PERFORMANCE_GOAL_SHEETS,
    _xlsx_workbook_bytes,
    apply_performance_goal_import,
    validate_performance_goal_import,
)
from .models import PerformanceCycle, PerformanceCycleParticipant, PerformanceGoal


class PerformanceGoalImportTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.company = Company.objects.create(code="GOAL-COMPANY", name="Goal Import Company")
        self.owner_user = user_model.objects.create_user(username="goal-owner", password="secret")
        self.owner = Employee.objects.create(
            company=self.company, employee_id="EMP-001", name="Goal Owner", user=self.owner_user
        )
        self.employee = Employee.objects.create(company=self.company, employee_id="EMP-002", name="Goal Employee")
        self.cycle = PerformanceCycle.objects.create(
            company=self.company,
            code="CYCLE-001",
            name="Quarterly Review",
            planned_start_date=date(2027, 1, 1),
            planned_end_date=date(2027, 3, 31),
            owner=self.owner_user,
        )
        PerformanceCycleParticipant.objects.create(cycle=self.cycle, employee=self.employee)

    def _workbook(self, *, progress="0"):
        rows_by_sheet = {name: [list(headers)] for name, headers in PERFORMANCE_GOAL_SHEETS.items()}
        rows_by_sheet["Performance Goals"].extend([
            [self.company.code, self.cycle.code, self.employee.employee_id, "Improve quality", "Parent goal", "team", "percentage", 100, progress, "%", 60, "2027-03-31", "", "", "", "Draft"],
            [self.company.code, self.cycle.code, self.employee.employee_id, "Reduce defects", "Child goal", "individual", "percentage", 20, progress, "%", 40, "2027-03-31", "", self.employee.employee_id, "Improve quality", "Draft"],
        ])
        rows_by_sheet["Instructions"].append(["Status", "Validate and preview before confirming."])
        return _xlsx_workbook_bytes(rows_by_sheet)

    def test_import_creates_parented_goals_and_is_idempotent(self):
        payload = validate_performance_goal_import(self.company, self._workbook())
        self.assertEqual((payload["create_count"], payload["update_count"]), (2, 0))
        self.assertEqual(apply_performance_goal_import(self.company, payload), {"created": 2, "updated": 0, "total": 2})
        child = PerformanceGoal.objects.get(cycle=self.cycle, objective="Reduce defects")
        self.assertEqual(child.parent_goal.objective, "Improve quality")

        repeated = validate_performance_goal_import(self.company, self._workbook(progress="25"))
        self.assertEqual((repeated["create_count"], repeated["update_count"]), (0, 2))
        self.assertEqual(apply_performance_goal_import(self.company, repeated), {"created": 0, "updated": 2, "total": 2})
        self.assertEqual(PerformanceGoal.objects.get(pk=child.pk).progress, 25)
