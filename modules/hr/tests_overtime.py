from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.models import Attendance, Company, Employee

from .models import (
    ContractOvertimeComponent,
    EmploymentContract,
    HRSetting,
    HRWorkflowAudit,
    OvertimeExtraLeaveTier,
    OvertimeLeaveEntitlement,
    OvertimeRequest,
    OvertimeRule,
    OvertimeRuleTier,
    ScheduleAssignment,
    Shift,
    WorkSchedule,
    LeaveType,
)
from .access import HR_SUPERVISOR, HR_USER, accessible_employees, can_hr_workflow_action
from .overtime import (
    approve_overtime,
    confirm_overtime,
    finish_overtime,
    recompute_overtime,
    sync_draft_lines,
)
from .overtime_views import overtime_list_metrics
from .payroll_runs import _payable_overtime


User = get_user_model()


class ManagedOvertimeTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser("ot-admin", "ot@example.com", "test-pass")
        self.company = Company.objects.create(code="OTM", name="Managed Overtime")
        self.employee = Employee.objects.create(
            company=self.company,
            user=self.user,
            employee_id="OT-001",
            name="Overtime Employee",
        )
        self.rule = OvertimeRule.objects.create(company=self.company, name="Standard OT", code="STD")
        OvertimeRuleTier.objects.create(
            overtime_rule=self.rule,
            sequence=10,
            name="All workday hours",
            day_type="workday",
            hour_from=0,
            hour_to=24,
            multiplier=Decimal("2"),
        )
        self.shift = Shift.objects.create(
            company=self.company,
            code="DAY",
            name="Day",
            start_time="08:00",
            end_time="17:00",
        )
        self.schedule = WorkSchedule.objects.create(
            company=self.company,
            code="ALL",
            name="All Days",
            shift=self.shift,
            overtime_rule=self.rule,
            working_days="Mon,Tue,Wed,Thu,Fri,Sat,Sun",
        )
        self.work_date = date(2026, 12, 1)
        ScheduleAssignment.objects.create(
            employee=self.employee,
            schedule=self.schedule,
            date_start=self.work_date - timedelta(days=30),
        )
        self.setting = HRSetting.objects.create(company=self.company, overtime_approval_required=True)
        contract = EmploymentContract.objects.create(
            employee=self.employee,
            company=self.company,
            number="OT-C-001",
            contract_type=EmploymentContract.ContractType.PERMANENT,
            start_date=self.work_date - timedelta(days=30),
            base_salary=173,
            status=EmploymentContract.Status.ACTIVE,
        )
        ContractOvertimeComponent.objects.create(
            contract=contract,
            source_type=ContractOvertimeComponent.SourceType.CONTRACT_FIELD,
            component_key="base_salary",
            name="Base Salary",
            source_amount=173,
            status=ContractOvertimeComponent.Status.INCLUDED,
            effective_date=contract.start_date,
        )

    def request(self, **changes):
        values = {
            "company": self.company,
            "employee": self.employee,
            "request_by": self.user,
            "date_from": self.work_date,
            "date_to": self.work_date,
            "planned_start": Decimal("18"),
            "planned_end": Decimal("20"),
            "reason": "Month end",
        }
        values.update(changes)
        request = OvertimeRequest.objects.create(**values)
        request.employees.add(self.employee)
        sync_draft_lines(request)
        return request

    def test_full_planned_workflow_calculates_fee_and_audit(self):
        request = self.request()
        confirmed = confirm_overtime(request.pk, self.user)
        self.assertEqual(confirmed.status, OvertimeRequest.Status.WAITING_APPROVAL)
        approved = approve_overtime(request.pk, self.user)
        self.assertEqual(approved.status, OvertimeRequest.Status.APPROVED)

        line = approved.lines.get()
        line.actual_start = Decimal("18")
        line.actual_end = Decimal("20")
        line.save()
        computed = recompute_overtime(request.pk, self.user)
        self.assertEqual(computed.status, OvertimeRequest.Status.ACTUAL_RECORDED)
        self.assertEqual(computed.actual_hours, Decimal("2"))
        self.assertEqual(computed.total_coefficient_hours, Decimal("4"))
        self.assertEqual(computed.total_overtime_fee, Decimal("4.00"))

        finished = finish_overtime(request.pk, self.user)
        self.assertEqual(finished.status, OvertimeRequest.Status.DONE)
        self.assertEqual(
            list(HRWorkflowAudit.objects.filter(record_id=request.pk).values_list("action", flat=True)),
            ["done", "recompute", "approve", "confirm"],
        )

    def test_direct_without_approval_recomputes_on_confirm(self):
        self.setting.overtime_approval_required = False
        self.setting.save(update_fields=["overtime_approval_required"])
        request = self.request(
            overtime_type=OvertimeRequest.OvertimeType.DIRECT,
            planned_start=None,
            planned_end=None,
        )
        line = request.lines.get()
        line.actual_start = Decimal("18")
        line.actual_end = Decimal("19")
        line.save()
        request = confirm_overtime(request.pk, self.user)
        self.assertEqual(request.status, OvertimeRequest.Status.ACTUAL_RECORDED)
        self.assertTrue(request.reference.startswith("OT/2026/12/"))

    def test_rule_snapshot_is_immutable_after_confirmation(self):
        request = confirm_overtime(self.request().pk, self.user)
        self.rule.rate_tiers.update(multiplier=Decimal("9"))
        approve_overtime(request.pk, self.user)
        line = request.lines.get()
        line.actual_start = Decimal("18")
        line.actual_end = Decimal("20")
        line.save()
        request = recompute_overtime(request.pk, self.user)
        self.assertEqual(request.total_overtime_fee, Decimal("4.00"))

    def test_daily_limit_blocks_confirmation_atomically(self):
        self.rule.use_ot_limitation = True
        self.rule.ot_max_daily = Decimal("1")
        self.rule.save(update_fields=["use_ot_limitation", "ot_max_daily"])
        request = self.request()
        with self.assertRaisesMessage(ValidationError, "daily limit"):
            confirm_overtime(request.pk, self.user)
        request.refresh_from_db()
        self.assertEqual(request.status, OvertimeRequest.Status.DRAFT)
        self.assertEqual(request.reference, "New")

    def test_extra_leave_posts_once_when_done(self):
        leave_type = LeaveType.objects.create(company=self.company, code="OTL", name="Overtime Leave")
        OvertimeExtraLeaveTier.objects.create(
            leave_type=leave_type,
            min_ot_hours=Decimal("2"),
            leave_days_earned=Decimal("1"),
        )
        self.setting.overtime_applied_to = HRSetting.OvertimeAppliedTo.EXTRA_LEAVE
        self.setting.overtime_extra_leave_type = leave_type
        self.setting.save(update_fields=["overtime_applied_to", "overtime_extra_leave_type"])
        request = confirm_overtime(self.request().pk, self.user)
        approve_overtime(request.pk, self.user)
        line = request.lines.get()
        line.actual_start = Decimal("18")
        line.actual_end = Decimal("20")
        line.save()
        recompute_overtime(request.pk, self.user)
        finish_overtime(request.pk, self.user)
        entitlement = OvertimeLeaveEntitlement.objects.get(request_id=request.pk)
        self.assertEqual(entitlement.days, Decimal("1"))
        self.assertEqual(entitlement.allocation.allocated_days, Decimal("1"))

    def test_non_draft_delete_is_rejected(self):
        request = confirm_overtime(self.request().pk, self.user)
        with self.assertRaisesMessage(ValidationError, "not in Draft"):
            request.delete()

    def test_attendance_correction_flags_actual_recorded_but_not_done(self):
        request = confirm_overtime(self.request().pk, self.user)
        approve_overtime(request.pk, self.user)
        line = request.lines.get()
        line.actual_start = Decimal("18")
        line.actual_end = Decimal("20")
        line.save()
        request = recompute_overtime(request.pk, self.user)
        attendance = Attendance.objects.create(
            employee=self.employee,
            attendance_date=self.work_date,
            check_in="08:00",
            check_out="20:00",
        )
        request.refresh_from_db()
        self.assertTrue(request.actual_recompute_needed)
        request = recompute_overtime(request.pk, self.user)
        self.assertFalse(request.actual_recompute_needed)
        finish_overtime(request.pk, self.user)
        attendance.note = "Corrected after payroll close"
        attendance.save(update_fields=["note", "updated_at"])
        request.refresh_from_db()
        self.assertFalse(request.actual_recompute_needed)

    def test_done_payslip_overtime_aggregates_by_line_employee(self):
        request = self.request()
        request.status = OvertimeRequest.Status.DONE
        request.applied_to = OvertimeRequest.AppliedTo.PAYSLIP
        request.save(update_fields=["status", "applied_to", "updated_at"])
        request.lines.update(overtime_fee=Decimal("125000"))
        totals = _payable_overtime([self.employee.pk], type("Period", (), {
            "date_start": self.work_date,
            "date_end": self.work_date,
        })())
        self.assertEqual(totals[self.employee.pk], Decimal("125000"))

    def test_recursive_supervisor_can_approve_team_but_hr_user_cannot(self):
        supervisor_user = User.objects.create_user("ot-supervisor", password="test-pass")
        supervisor_user.groups.add(Group.objects.get_or_create(name=HR_SUPERVISOR)[0])
        supervisor = Employee.objects.create(
            company=self.company, user=supervisor_user, employee_id="OT-SUP", name="Supervisor"
        )
        manager = Employee.objects.create(
            company=self.company, employee_id="OT-MGR", name="Manager", supervisor=supervisor
        )
        worker = Employee.objects.create(
            company=self.company, employee_id="OT-WRK", name="Worker", supervisor=manager
        )
        request = OvertimeRequest.objects.create(
            company=self.company,
            employee=worker,
            date_from=self.work_date,
            date_to=self.work_date,
            status=OvertimeRequest.Status.WAITING_APPROVAL,
        )
        request.employees.add(worker)
        self.assertTrue(accessible_employees(supervisor_user, "overtime").filter(pk=worker.pk).exists())
        self.assertTrue(can_hr_workflow_action(supervisor_user, "overtime", "approve", request))

        worker_user = User.objects.create_user("ot-worker", password="test-pass")
        worker.user = worker_user
        worker.save(update_fields=["user", "updated_at"])
        worker_user.groups.add(Group.objects.get_or_create(name=HR_USER)[0])
        self.assertFalse(can_hr_workflow_action(worker_user, "overtime", "approve", request))

    def test_list_metrics_queries_do_not_grow_with_rows(self):
        queryset = OvertimeRequest.objects.filter(company=self.company)
        with CaptureQueriesContext(connection) as small:
            overtime_list_metrics(queryset)
        for index in range(20):
            request = OvertimeRequest.objects.create(
                company=self.company,
                employee=self.employee,
                reference=f"OT/METRIC/{index}",
                date_from=self.work_date,
                date_to=self.work_date,
                planned_hours=1,
            )
            request.employees.add(self.employee)
        with CaptureQueriesContext(connection) as large:
            overtime_list_metrics(queryset)
        self.assertEqual(len(small), len(large))

    def test_manage_overtime_list_and_form_render(self):
        request = self.request()
        self.client.force_login(self.user)
        listing = self.client.get(reverse("entity_list", args=["overtime"]))
        self.assertEqual(listing.status_code, 200)
        self.assertContains(listing, "Manage Overtimes")
        detail = self.client.get(reverse("entity_edit", args=["overtime", request.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "Overtime Lines")
        self.assertContains(detail, "Confirm")
