from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import RequestFactory, TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.models import Attendance, Company, Employee
from modules.apphub.workspaces import app_menu_groups

from .attendance_changes import transition_attendance_change_request
from .attendance_engine import create_scheduled_absences, process_employee_day
from .attendance_integrity import scan_attendance_integrity, transition_attendance_integrity_case
from .attendance_views import filter_attendance_list
from .detail_config import HR_DETAIL_ENTITY_CONFIG
from .forms import RawAttendanceForm
from .models import (
    AttendanceCalculation,
    AttendanceChangeRequest,
    AttendanceChangeRequestLine,
    AttendanceFormulaRule,
    AttendanceIntegrityCase,
    AttendanceStatusDefinition,
    AttendanceStatusLine,
    EmployeeDisciplinary,
    HRSetting,
    RawAttendance,
    ScheduleAssignment,
    Shift,
    WorkSchedule,
)


class AttendanceParityTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            username="attendance-parity", password="test-password-123", email="parity@example.test"
        )
        self.company = Company.objects.create(code="PARITY", name="Attendance Parity Company")
        self.employee = Employee.objects.create(
            company=self.company,
            employee_id="PARITY-1",
            name="Attendance Parity Employee",
        )
        self.work_date = timezone.localdate()
        self.shift = Shift.objects.create(
            company=self.company,
            code="DAY",
            name="Day",
            start_time=time(8),
            end_time=time(17),
        )
        self.schedule = WorkSchedule.objects.create(
            company=self.company,
            code="ALL",
            name="Every Day",
            shift=self.shift,
            working_days="Mon,Tue,Wed,Thu,Fri,Sat,Sun",
        )
        ScheduleAssignment.objects.create(
            employee=self.employee,
            schedule=self.schedule,
            date_start=self.work_date - timedelta(days=30),
        )

    def _punch(self, hour, minute, event_type, *, day=None, employee=None, **values):
        captured_at = datetime.combine(
            day or self.work_date,
            time(hour, minute),
            tzinfo=ZoneInfo("Asia/Jakarta"),
        )
        return RawAttendance.objects.create(
            employee=employee or self.employee,
            captured_at=captured_at,
            event_type=event_type,
            **values,
        )

    def test_calculation_breaks_statuses_and_formula_are_rebuilt_idempotently(self):
        short_status = AttendanceStatusDefinition.objects.create(
            company=self.company,
            code="SHORT_DAY",
            name="Short Day",
            category=AttendanceStatusDefinition.Category.SECONDARY,
            sequence=60,
        )
        AttendanceFormulaRule.objects.create(
            company=self.company,
            name="Worked below eight hours",
            status_definition=short_status,
            conditions={"all": [{"field": "worked_minutes", "operator": "lt", "value": 480}]},
            priority=10,
        )
        self._punch(8, 15, RawAttendance.EventType.CHECK_IN)
        self._punch(12, 0, RawAttendance.EventType.BREAK_OUT)
        self._punch(13, 0, RawAttendance.EventType.BREAK_IN)
        self._punch(16, 0, RawAttendance.EventType.CHECK_OUT)

        attendance, proposal, _raw_ids = process_employee_day(self.employee.pk, self.work_date)
        self.assertEqual(proposal.worked_minutes, 405)
        self.assertEqual(proposal.break_minutes, 60)
        self.assertEqual(proposal.late_minutes, 15)
        self.assertEqual(proposal.early_leave_minutes, 60)
        calculation = AttendanceCalculation.objects.get(attendance=attendance)
        self.assertEqual((calculation.worked_minutes, calculation.break_minutes), (405, 60))
        self.assertEqual(
            set(attendance.status_lines.values_list("status_definition__code", flat=True)),
            {"PRESENT", "LATE", "SHORT_DAY"},
        )

        process_employee_day(self.employee.pk, self.work_date)
        self.assertEqual(AttendanceCalculation.objects.filter(attendance=attendance).count(), 1)
        self.assertEqual(attendance.status_lines.count(), 3)

    def test_attendance_list_aliases_match_hmx_company_break_and_primary_status_fields(self):
        attendance = Attendance.objects.create(
            employee=self.employee,
            attendance_date=self.work_date,
        )
        status, _created = AttendanceStatusDefinition.objects.get_or_create(
            company=self.company,
            code="PRESENT",
            defaults={
                "name": "Present",
                "category": AttendanceStatusDefinition.Category.PRIMARY,
                "analysis_category": AttendanceStatusDefinition.AnalysisCategory.WORK,
            },
        )
        AttendanceStatusLine.objects.create(
            attendance=attendance,
            status_definition=status,
            is_primary=True,
        )
        break_out = timezone.make_aware(datetime.combine(self.work_date, time(12)))
        break_in = timezone.make_aware(datetime.combine(self.work_date, time(13)))
        AttendanceCalculation.objects.create(
            attendance=attendance,
            break_out_at=break_out,
            break_in_at=break_in,
        )

        listed = Attendance.objects.select_related(
            "employee__company", "calculation"
        ).prefetch_related("status_lines__status_definition").get(pk=attendance.pk)

        self.assertEqual(listed.company, self.company)
        self.assertEqual(listed.primary_status, status)
        self.assertEqual(listed.break_check_in, break_out)
        self.assertEqual(listed.break_check_out, break_in)
        self.assertIn(("break_check_in", "Break Check In"), HR_DETAIL_ENTITY_CONFIG["attendance"]["columns"])

    def test_attendance_primary_status_filter_accepts_status_name(self):
        attendance = Attendance.objects.create(
            employee=self.employee,
            attendance_date=self.work_date,
        )
        status = AttendanceStatusDefinition.objects.create(
            company=self.company,
            code="FIELD",
            name="Field Work",
            category=AttendanceStatusDefinition.Category.PRIMARY,
            analysis_category=AttendanceStatusDefinition.AnalysisCategory.WORK,
        )
        AttendanceStatusLine.objects.create(
            attendance=attendance,
            status_definition=status,
            is_primary=True,
        )
        request = RequestFactory().get("/", {"primary_status": "Field Work"})

        filtered = filter_attendance_list(request, Attendance.objects.all())

        self.assertEqual(list(filtered.values_list("pk", flat=True)), [attendance.pk])

    def test_open_attendance_becomes_closed_when_checkout_arrives(self):
        self._punch(8, 0, RawAttendance.EventType.CHECK_IN)
        attendance, proposal, _raw_ids = process_employee_day(self.employee.pk, self.work_date)
        self.assertTrue(proposal.missing_check_out)
        self.assertIn(
            "MISSING_CHECKOUT",
            attendance.status_lines.values_list("status_definition__code", flat=True),
        )

        self._punch(17, 0, RawAttendance.EventType.CHECK_OUT)
        attendance, proposal, _raw_ids = process_employee_day(self.employee.pk, self.work_date)
        self.assertFalse(proposal.missing_check_out)
        self.assertEqual(proposal.worked_minutes, 540)
        self.assertNotIn(
            "MISSING_CHECKOUT",
            attendance.status_lines.values_list("status_definition__code", flat=True),
        )

    def test_scheduled_absence_is_idempotent_and_has_primary_status(self):
        result = create_scheduled_absences(self.company.pk, self.work_date)
        self.assertEqual(result["created"], 1)
        attendance = Attendance.objects.get(employee=self.employee, attendance_date=self.work_date)
        self.assertEqual(attendance.status, Attendance.Status.ABSENT)
        self.assertTrue(AttendanceCalculation.objects.filter(attendance=attendance).exists())
        self.assertEqual(
            attendance.status_lines.get(is_primary=True).status_definition.code,
            "ABSENT",
        )
        self.assertEqual(create_scheduled_absences(self.company.pk, self.work_date)["created"], 0)

    def test_range_correction_applies_every_line_and_protects_secondary_date(self):
        first_date = self.work_date - timedelta(days=2)
        second_date = self.work_date - timedelta(days=1)
        for attendance_date in (first_date, second_date):
            Attendance.objects.create(
                employee=self.employee,
                attendance_date=attendance_date,
                check_in=time(9),
                check_out=time(17),
            )
        request = AttendanceChangeRequest.objects.create(
            employee=self.employee,
            attendance_date=first_date,
            date_end=second_date,
            reason="Correct two imported days",
        )
        AttendanceChangeRequestLine.objects.bulk_create([
            AttendanceChangeRequestLine(
                request=request,
                attendance_date=first_date,
                requested_check_in=time(8, 30),
                line_reason="Correct the imported check-in.",
            ),
            AttendanceChangeRequestLine(
                request=request,
                attendance_date=second_date,
                requested_check_out=time(18),
                line_reason="Correct the imported check-out.",
            ),
        ])
        transition_attendance_change_request(request, "submit", self.user)
        transition_attendance_change_request(request, "approve", self.user)
        values = list(
            Attendance.objects.filter(employee=self.employee)
            .order_by("attendance_date")
            .values_list("check_in", "check_out")
        )
        self.assertEqual(values, [(time(8, 30), time(17)), (time(9), time(18))])
        self.assertTrue(request.correction_lines.filter(snapshot_captured=True).count(), 2)

        protected_date = self.work_date
        protected = AttendanceChangeRequest.objects.create(
            employee=self.employee,
            attendance_date=second_date,
            date_end=protected_date,
            reason="Protect a later range line",
        )
        AttendanceChangeRequestLine.objects.create(
            request=protected,
            attendance_date=protected_date,
            requested_check_in=time(8, 15),
            line_reason="Protect this date from recomputation.",
        )
        transition_attendance_change_request(protected, "submit", self.user)
        self._punch(8, 0, RawAttendance.EventType.CHECK_IN, day=protected_date)
        self._punch(17, 0, RawAttendance.EventType.CHECK_OUT, day=protected_date)
        with self.assertRaisesMessage(ValidationError, "protects this day"):
            process_employee_day(self.employee.pk, protected_date)

    def test_manual_form_creates_pending_review_punch(self):
        form = RawAttendanceForm(data={
            "employee": self.employee.pk,
            "captured_at": timezone.now().strftime("%Y-%m-%d %H:%M:%S"),
            "event_type": RawAttendance.EventType.CHECK_IN,
            "source": "manual",
            "device_identifier": "",
            "source_event_key": "",
            "work_location": "",
            "latitude": "",
            "longitude": "",
            "face_similarity": "",
            "note": "Manual correction source",
        })
        self.assertTrue(form.is_valid(), form.errors)
        raw = form.save()
        self.assertEqual(raw.approval_status, RawAttendance.ApprovalStatus.PENDING)
        self.assertFalse(raw.processed)

    def test_employee_attendance_uses_hmx_standard_list_and_form_modes(self):
        self._punch(8, 15, RawAttendance.EventType.CHECK_IN)
        self._punch(12, 0, RawAttendance.EventType.BREAK_OUT)
        self._punch(13, 0, RawAttendance.EventType.BREAK_IN)
        self._punch(17, 0, RawAttendance.EventType.CHECK_OUT)
        attendance, _proposal, _raw_ids = process_employee_day(
            self.employee.pk,
            self.work_date,
        )
        self.client.force_login(self.user)

        response = self.client.get(
            "/app/attendance/",
            {"date_from": self.work_date.isoformat(), "date_to": self.work_date.isoformat()},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "core/entity_list.html")
        self.assertEqual(response.context["view_modes"], ("list", "form"))
        self.assertNotContains(response, 'data-entity-layout="kanban"')
        self.assertNotContains(response, 'data-layout-switch="kanban"')
        self.assertNotContains(response, "+ Add Employee Attendance")
        self.assertContains(response, "Working Date")
        self.assertContains(response, "Primary Status")

        detail = self.client.get(f"/app/attendance/{attendance.pk}/edit/")
        self.assertEqual(detail.status_code, 200)
        self.assertTemplateUsed(detail, "core/entity_form.html")
        self.assertNotIn(
            "hr/attendance_workspace.html",
            [template.name for template in detail.templates if template.name],
        )
        self.assertContains(detail, 'data-record-commandbar')
        self.assertTrue(all(field.disabled for field in detail.context["form"].fields.values()))
        self.assertNotContains(detail, "Save Employee Attendance")
        self.assertContains(detail, "Schedule &amp; Status")
        self.assertContains(detail, "Break")
        self.assertContains(detail, "Biometric")
        self.assertContains(detail, "Formula Status Details")

    def test_my_attendance_scope_only_lists_the_signed_in_employee(self):
        self.employee.user = self.user
        self.employee.save(update_fields=["user", "updated_at"])
        other_employee = Employee.objects.create(
            company=self.company,
            employee_id="PARITY-OTHER",
            name="Other Attendance Employee",
        )
        Attendance.objects.bulk_create([
            Attendance(employee=self.employee, attendance_date=self.work_date),
            Attendance(employee=other_employee, attendance_date=self.work_date),
        ])
        self.client.force_login(self.user)

        response = self.client.get(
            "/app/attendance/",
            {
                "scope": "mine",
                "date_from": self.work_date.isoformat(),
                "date_to": self.work_date.isoformat(),
            },
        )
        self.assertContains(response, self.employee.name)
        self.assertNotContains(response, other_employee.name)

    def test_attendance_menu_is_module_owned_and_matches_hmx_grouping(self):
        attendance_group = next(
            group for group in app_menu_groups("hr") if group["label"] == "Attendance"
        )
        self.assertEqual(
            [item["label"] for item in attendance_group["items"]],
            ["My Attendance", "Manage Attendance", "Reporting", "Configuration"],
        )
        manage_items = attendance_group["items"][1]["children"]
        self.assertEqual(
            [item["label"] for item in manage_items[:6]],
            [
                "Work Schedule",
                "Schedule Assignment",
                "Raw Attendance",
                "Employee Attendance",
                "Employee Attendance Change",
                "Recompute Attendance",
            ],
        )

    def test_attendance_change_uses_module_owned_hmx_standard_list_and_form(self):
        change_request = AttendanceChangeRequest.objects.create(
            employee=self.employee,
            attendance_date=self.work_date,
            date_end=self.work_date,
            reason="Correct imported time",
        )
        AttendanceChangeRequestLine.objects.create(
            request=change_request,
            attendance_date=self.work_date,
            requested_check_in=time(8, 30),
            line_reason="Correct the imported check-in.",
        )
        self.client.force_login(self.user)

        response = self.client.get("/app/attendance-change-requests/")
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "core/entity_list.html")
        self.assertEqual(response.context["view_modes"], ("list", "form"))
        self.assertNotContains(response, 'data-entity-layout="kanban"')
        self.assertNotContains(response, 'data-layout-switch="kanban"')
        self.assertContains(response, "Reference")
        self.assertContains(response, "Date From")
        self.assertContains(response, "Date To")
        self.assertContains(response, "Requester")

        detail = self.client.get(
            f"/app/attendance-change-requests/{change_request.pk}/edit/"
        )
        self.assertEqual(detail.status_code, 200)
        self.assertTemplateUsed(detail, "core/entity_form.html")
        self.assertContains(detail, 'data-record-commandbar')
        self.assertContains(detail, "Save Attendance Change Request")
        self.assertContains(detail, "Add Attendance Change Line")
        self.assertContains(detail, "Attendance Change Lines")
        self.assertEqual(detail.context["detail_tables"][0]["rows"][0][4], time(8, 30))

        line_create = self.client.get(
            "/app/attendance-change-request-lines/new/",
            {"request": change_request.pk},
        )
        self.assertEqual(line_create.status_code, 200)
        self.assertEqual(line_create.context["form"].initial["request"], change_request)
        self.assertIn("line_reason", line_create.context["form"].fields)
        self.assertIn("attachment", line_create.context["form"].fields)

        config = HR_DETAIL_ENTITY_CONFIG["attendance-change-requests"]
        self.assertEqual(config["view_modes"], ("list", "form"))
        self.assertEqual(
            config["post_edit_handler"].__module__,
            "modules.hr.attendance_views",
        )
        self.assertTrue(
            all(
                definition["handler"].__module__ == "modules.hr.attendance_changes"
                for definition in config["workflow"].values()
            )
        )

    def test_attendance_change_evidence_and_decision_audit_match_hmx_contract(self):
        HRSetting.objects.create(
            company=self.company,
            attendance_change_attachment=True,
            attendance_change_past_date_limit=30,
        )
        Attendance.objects.create(
            employee=self.employee,
            attendance_date=self.work_date,
            check_in=time(9),
            check_out=time(17),
        )
        change_request = AttendanceChangeRequest.objects.create(
            employee=self.employee,
            attendance_date=self.work_date,
            date_end=self.work_date,
            reason="Correct the check-in with evidence",
        )
        line = AttendanceChangeRequestLine.objects.create(
            request=change_request,
            attendance_date=self.work_date,
            requested_check_in=time(8, 30),
            line_reason="Device synchronization was delayed.",
        )

        with self.assertRaisesMessage(ValidationError, "Attachment is required"):
            transition_attendance_change_request(change_request, "submit", self.user)

        line.attachment_name = "attendance-proof.pdf"
        line.attachment_content_type = "application/pdf"
        line.attachment_content = b"%PDF-1.4 attendance proof"
        line.save(
            update_fields=[
                "attachment_name",
                "attachment_content_type",
                "attachment_content",
                "updated_at",
            ]
        )
        transition_attendance_change_request(change_request, "submit", self.user)
        change_request.refresh_from_db()
        line.refresh_from_db()
        self.assertEqual(change_request.company, self.company)
        self.assertEqual(change_request.requester, self.user)
        self.assertIsNotNone(change_request.submitted_at)
        self.assertTrue(change_request.reference.startswith("ACR/"))
        self.assertIn(self.schedule.name, line.schedule_display)

        transition_attendance_change_request(
            change_request,
            "reject",
            self.user,
            reason="The evidence does not match the requested time.",
        )
        change_request.refresh_from_db()
        self.assertEqual(change_request.status, "rejected")
        self.assertEqual(change_request.rejected_by, self.user)
        self.assertIsNotNone(change_request.rejected_at)
        self.assertEqual(
            change_request.rejection_reason,
            "The evidence does not match the requested time.",
        )

        self.client.force_login(self.user)
        download = self.client.get(
            f"/app/attendance-change-request-lines/{line.pk}/attachment/"
        )
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download.content, b"%PDF-1.4 attendance proof")
        self.assertIn("attendance-proof.pdf", download["Content-Disposition"])

    def test_my_attendance_change_scope_is_preserved_on_standard_forms(self):
        self.employee.user = self.user
        self.employee.save(update_fields=["user", "updated_at"])
        other_employee = Employee.objects.create(
            company=self.company,
            employee_id="PARITY-ACR-OTHER",
            name="Other Attendance Change Employee",
        )
        own_request = AttendanceChangeRequest.objects.create(
            employee=self.employee,
            attendance_date=self.work_date,
            reason="Own correction request",
        )
        AttendanceChangeRequest.objects.create(
            employee=other_employee,
            attendance_date=self.work_date,
            reason="Other correction request",
        )
        self.client.force_login(self.user)

        response = self.client.get(
            "/app/attendance-change-requests/",
            {"scope": "mine"},
        )
        self.assertContains(response, own_request.reference)
        self.assertNotContains(response, other_employee.name)
        self.assertContains(
            response,
            "/app/attendance-change-requests/new/?scope=mine",
        )
        self.assertContains(
            response,
            f"/app/attendance-change-requests/{own_request.pk}/edit/?scope=mine",
        )

        detail = self.client.get(
            f"/app/attendance-change-requests/{own_request.pk}/edit/",
            {"scope": "mine"},
        )
        self.assertTrue(detail.context["form"].fields["employee"].disabled)
        create = self.client.get(
            "/app/attendance-change-requests/new/",
            {"scope": "mine"},
        )
        self.assertEqual(create.context["form"].initial["employee"], self.employee)
        self.assertTrue(create.context["form"].fields["employee"].disabled)

    def test_attendance_change_submit_query_count_does_not_grow_with_lines(self):
        def build_request(employee_number, line_count):
            employee = Employee.objects.create(
                company=self.company,
                employee_id=f"PARITY-Q-{employee_number}",
                name=f"Query Employee {employee_number}",
            )
            ScheduleAssignment.objects.create(
                employee=employee,
                schedule=self.schedule,
                date_start=self.work_date - timedelta(days=30),
            )
            dates = [
                self.work_date - timedelta(days=offset)
                for offset in reversed(range(line_count))
            ]
            Attendance.objects.bulk_create(
                [
                    Attendance(
                        employee=employee,
                        attendance_date=attendance_date,
                        check_in=time(9),
                        check_out=time(17),
                    )
                    for attendance_date in dates
                ]
            )
            change_request = AttendanceChangeRequest.objects.create(
                employee=employee,
                attendance_date=dates[0],
                date_end=dates[-1],
                reason="Bounded query-growth verification",
            )
            AttendanceChangeRequestLine.objects.bulk_create(
                [
                    AttendanceChangeRequestLine(
                        request=change_request,
                        attendance_date=attendance_date,
                        requested_check_in=time(8, 30),
                        line_reason="Correct the delayed device check-in.",
                    )
                    for attendance_date in dates
                ]
            )
            return change_request

        small_request = build_request("SMALL", 2)
        large_request = build_request("LARGE", 12)
        with CaptureQueriesContext(connection) as small_context:
            transition_attendance_change_request(small_request, "submit", self.user)
        with CaptureQueriesContext(connection) as large_context:
            transition_attendance_change_request(large_request, "submit", self.user)

        self.assertEqual(len(small_context), len(large_context))

    def test_attendance_detail_query_count_does_not_grow_with_raw_punches(self):
        self._punch(8, 0, RawAttendance.EventType.CHECK_IN)
        self._punch(17, 0, RawAttendance.EventType.CHECK_OUT)
        attendance, _proposal, _raw_ids = process_employee_day(
            self.employee.pk,
            self.work_date,
        )
        self.client.force_login(self.user)
        detail_url = f"/app/attendance/{attendance.pk}/edit/"
        self.client.get(detail_url)

        with CaptureQueriesContext(connection) as small_context:
            small_response = self.client.get(detail_url)
        RawAttendance.objects.bulk_create([
            RawAttendance(
                employee=self.employee,
                captured_at=datetime.combine(
                    self.work_date,
                    time(9, index),
                    tzinfo=ZoneInfo("Asia/Jakarta"),
                ),
                event_type=(
                    RawAttendance.EventType.BREAK_OUT
                    if index % 2 == 0
                    else RawAttendance.EventType.BREAK_IN
                ),
                source="query-growth-test",
            )
            for index in range(10)
        ])
        with CaptureQueriesContext(connection) as large_context:
            large_response = self.client.get(detail_url)

        self.assertEqual(small_response.status_code, 200)
        self.assertEqual(large_response.status_code, 200)
        self.assertEqual(len(small_context), len(large_context))

    def test_integrity_scan_is_idempotent_and_confirmation_opens_disciplinary_draft(self):
        first = self._punch(
            8,
            0,
            RawAttendance.EventType.CHECK_IN,
            latitude=Decimal("-6.2000000"),
            longitude=Decimal("106.8166667"),
            mock_location=True,
            face_similarity=Decimal("55.00"),
        )
        self._punch(
            8,
            5,
            RawAttendance.EventType.CHECK_OUT,
            latitude=Decimal("-7.7956000"),
            longitude=Decimal("110.3695000"),
        )
        result = scan_attendance_integrity(self.company.pk, self.work_date, self.work_date)
        self.assertGreaterEqual(result["created"], 3)
        self.assertEqual(
            set(AttendanceIntegrityCase.objects.values_list("case_type", flat=True)),
            {
                AttendanceIntegrityCase.CaseType.LOW_FACE_SIMILARITY,
                AttendanceIntegrityCase.CaseType.MOCK_GPS,
                AttendanceIntegrityCase.CaseType.IMPOSSIBLE_TRAVEL,
            },
        )
        self.assertEqual(
            scan_attendance_integrity(self.company.pk, self.work_date, self.work_date)["created"],
            0,
        )

        case = AttendanceIntegrityCase.objects.get(
            case_type=AttendanceIntegrityCase.CaseType.LOW_FACE_SIMILARITY
        )
        case.resolution_reason = "Face verification did not match the employee."
        case.save(update_fields=["resolution_reason", "updated_at"])
        transition_attendance_integrity_case(case, "confirm", self.user)
        case.refresh_from_db()
        self.assertEqual(case.status, AttendanceIntegrityCase.Status.CONFIRMED)
        self.assertTrue(EmployeeDisciplinary.objects.filter(pk=case.disciplinary_case_id).exists())
        self.assertEqual(case.evidence["raw_id"], first.pk)
