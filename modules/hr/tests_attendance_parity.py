from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core.models import Attendance, Company, Employee

from .attendance_changes import transition_attendance_change_request
from .attendance_engine import create_scheduled_absences, process_employee_day
from .attendance_integrity import scan_attendance_integrity, transition_attendance_integrity_case
from .forms import RawAttendanceForm
from .models import (
    AttendanceCalculation,
    AttendanceChangeRequest,
    AttendanceChangeRequestLine,
    AttendanceFormulaRule,
    AttendanceIntegrityCase,
    AttendanceStatusDefinition,
    EmployeeDisciplinary,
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
        second_date = self.work_date + timedelta(days=1)
        for attendance_date in (self.work_date, second_date):
            Attendance.objects.create(
                employee=self.employee,
                attendance_date=attendance_date,
                check_in=time(9),
                check_out=time(17),
            )
        request = AttendanceChangeRequest.objects.create(
            employee=self.employee,
            attendance_date=self.work_date,
            date_end=second_date,
            reason="Correct two imported days",
        )
        AttendanceChangeRequestLine.objects.bulk_create([
            AttendanceChangeRequestLine(
                request=request,
                attendance_date=self.work_date,
                requested_check_in=time(8, 30),
            ),
            AttendanceChangeRequestLine(
                request=request,
                attendance_date=second_date,
                requested_check_out=time(18),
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

        protected_date = second_date + timedelta(days=1)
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
