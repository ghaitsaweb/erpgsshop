from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from core.models import Attendance, Company, Employee

from .attendance_raw_queue import process_raw_attendance_batch
from .models import RawAttendance, ScheduleAssignment, Shift, WorkSchedule
from .raw_attendance import reset_raw_attendance_to_pending
from .schedules import HR_CELERY_BEAT_SCHEDULE


class RawAttendanceQueueTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="raw-queue-test")
        self.company = Company.objects.create(code="RAWQ", name="Raw Queue Company")
        self.employee = Employee.objects.create(company=self.company, employee_id="RAWQ-1", name="Queue Employee")
        self.work_date = timezone.localdate()
        self.shift = Shift.objects.create(
            company=self.company, code="RAWQ-DAY", name="Day", start_time=time(8), end_time=time(17)
        )
        self.schedule = WorkSchedule.objects.create(
            company=self.company, code="RAWQ-EVERY", name="Every Day", shift=self.shift,
            working_days="Mon,Tue,Wed,Thu,Fri,Sat,Sun",
        )
        ScheduleAssignment.objects.create(
            employee=self.employee, schedule=self.schedule, date_start=self.work_date - timedelta(days=30)
        )

    def _punch(self, hour, event_type, **fields):
        captured_at = datetime.combine(self.work_date, time(hour), tzinfo=ZoneInfo("Asia/Jakarta"))
        return RawAttendance.objects.create(
            employee=self.employee, captured_at=captured_at, event_type=event_type, **fields
        )

    def test_scheduled_batch_processes_approved_group_and_leaves_unapproved_rows(self):
        check_in = self._punch(8, RawAttendance.EventType.CHECK_IN)
        check_out = self._punch(17, RawAttendance.EventType.CHECK_OUT)
        pending = self._punch(9, RawAttendance.EventType.CHECK_IN, approval_status=RawAttendance.ApprovalStatus.PENDING)
        rejected = self._punch(10, RawAttendance.EventType.CHECK_IN, approval_status=RawAttendance.ApprovalStatus.REJECTED)

        result = process_raw_attendance_batch()

        self.assertEqual(result["claimed"], 1)
        self.assertEqual(result["processed"], 1)
        check_in.refresh_from_db()
        check_out.refresh_from_db()
        pending.refresh_from_db()
        rejected.refresh_from_db()
        self.assertEqual(check_in.state, RawAttendance.State.PROCESSED)
        self.assertEqual(check_out.state, RawAttendance.State.PROCESSED)
        self.assertEqual(pending.state, RawAttendance.State.PENDING)
        self.assertEqual(rejected.state, RawAttendance.State.PENDING)
        self.assertTrue(Attendance.objects.filter(employee=self.employee, attendance_date=self.work_date).exists())

    def test_stale_processing_claim_is_recovered_and_reprocessed(self):
        check_in = self._punch(8, RawAttendance.EventType.CHECK_IN)
        check_out = self._punch(17, RawAttendance.EventType.CHECK_OUT)
        stale_at = timezone.now() - timedelta(minutes=45)
        check_in.state = RawAttendance.State.PROCESSING
        check_in.processing_started_at = stale_at
        check_in.save(update_fields=["state", "processing_started_at"])

        result = process_raw_attendance_batch()

        self.assertEqual(result["released_stale"], 1)
        self.assertEqual(result["claimed"], 1)
        check_in.refresh_from_db()
        check_out.refresh_from_db()
        self.assertEqual(check_in.state, RawAttendance.State.PROCESSED)
        self.assertEqual(check_out.state, RawAttendance.State.PROCESSED)

    def test_failed_rows_are_not_auto_retried_and_manual_reset_preserves_approval(self):
        failed = self._punch(12, RawAttendance.EventType.BREAK_OUT)
        result = process_raw_attendance_batch()
        self.assertEqual(result["failed"], 1)
        failed.refresh_from_db()
        self.assertEqual(failed.state, RawAttendance.State.FAILED)
        self.assertEqual(process_raw_attendance_batch()["claimed"], 0)

        reset_raw_attendance_to_pending(failed, self.user)
        failed.refresh_from_db()
        self.assertEqual(failed.state, RawAttendance.State.PENDING)
        self.assertEqual(failed.approval_status, RawAttendance.ApprovalStatus.APPROVED)
        self.assertEqual(failed.retry_count, 1)
        self.assertEqual(failed.last_error_code, "")

    def test_beat_schedule_runs_raw_attendance_every_three_minutes(self):
        self.assertEqual(HR_CELERY_BEAT_SCHEDULE["hr-process-raw-attendance"]["task"], "hr.process_raw_attendance")
        self.assertEqual(HR_CELERY_BEAT_SCHEDULE["hr-process-raw-attendance"]["schedule"], 180.0)
