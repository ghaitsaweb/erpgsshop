import base64
import json
from datetime import datetime, time, timedelta
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.models import Attendance, Company, Employee

from .attendance_recompute import process_attendance_recompute
from .detail_config import HR_DETAIL_ENTITY_CONFIG
from .models import (
    AttendanceRecompute,
    AttendanceRecomputeTransaction,
    FaceRecognitionProfile,
    HRSetting,
    RawAttendance,
    ScheduleAssignment,
    Shift,
    WorkSchedule,
    WorkLocation,
)


class AttendanceSelfServiceTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            username="attendance-self-service",
            password="test-password-123",
            email="attendance-self-service@example.test",
        )
        self.company = Company.objects.create(code="ATT-SELF", name="Attendance Self Service")
        self.location = WorkLocation.objects.create(
            company=self.company,
            code="ATT-OFFICE",
            name="Attendance Office",
            latitude="-6.2000000",
            longitude="106.8000000",
            radius_meters=100,
        )
        self.employee = Employee.objects.create(
            company=self.company,
            user=self.user,
            employee_id="ATT-SELF-1",
            name="Attendance Self Service Employee",
            work_location=self.location,
        )
        self.work_date = timezone.localdate()
        self.shift = Shift.objects.create(
            company=self.company,
            code="SELF-DAY",
            name="Self Service Day",
            start_time=time(8),
            end_time=time(17),
        )
        self.schedule = WorkSchedule.objects.create(
            company=self.company,
            code="SELF-ALL",
            name="Self Service Every Day",
            shift=self.shift,
            working_days="Mon,Tue,Wed,Thu,Fri,Sat,Sun",
        )
        ScheduleAssignment.objects.create(
            employee=self.employee,
            schedule=self.schedule,
            date_start=self.work_date - timedelta(days=30),
        )
        self.setting = HRSetting.objects.create(
            company=self.company,
            use_face_recognition=True,
            face_similarity_threshold="0.8000",
        )
        self.descriptor = [0.01] * 128
        image = Image.new("RGB", (8, 8), color=(120, 80, 60))
        buffer = BytesIO()
        image.save(buffer, format="JPEG")
        self.face_bytes = buffer.getvalue()
        self.face_image = "data:image/jpeg;base64," + base64.b64encode(self.face_bytes).decode()
        self.profile = FaceRecognitionProfile.objects.create(
            employee=self.employee,
            provider="face-api.js",
            consent_at=timezone.now(),
            enrolled_at=timezone.now(),
            face_image_content_type="image/jpeg",
            face_image_content=self.face_bytes,
            face_descriptor=self.descriptor,
            status=FaceRecognitionProfile.Status.ENROLLED,
            active=True,
        )
        self.client.force_login(self.user)

    def _biometric_payload(
        self,
        event_type,
        *,
        descriptor=None,
        latitude="-6.2000000",
        longitude="106.8000000",
        gps_accuracy="8.5",
    ):
        return {
            "event_type": event_type,
            "face_image": self.face_image,
            "face_descriptor": json.dumps(descriptor if descriptor is not None else self.descriptor),
            "latitude": latitude,
            "longitude": longitude,
            "gps_accuracy": gps_accuracy,
            "device_identifier": "django-test-browser",
        }

    def _punch(self, employee, hour, event_type, *, day=None):
        captured_at = datetime.combine(
            day or self.work_date,
            time(hour),
            tzinfo=ZoneInfo("Asia/Jakarta"),
        )
        return RawAttendance.objects.create(
            employee=employee,
            captured_at=captured_at,
            event_type=event_type,
            source="test",
            source_event_key=f"test:{employee.pk}:{captured_at.isoformat()}:{event_type}",
            approval_status=RawAttendance.ApprovalStatus.APPROVED,
        )

    def _recompute(self, reference, employees):
        log = AttendanceRecompute.objects.create(
            reference=reference,
            state=AttendanceRecompute.State.QUEUED,
            company=self.company,
            date_from=self.work_date,
            date_to=self.work_date,
            scope_type=AttendanceRecompute.ScopeType.EMPLOYEE,
            reason="Attendance integration verification",
            created_by=self.user,
            created_by_name=self.user.get_username(),
        )
        log.employees.set(employees)
        return process_attendance_recompute(log.pk)

    def test_my_raw_attendance_uses_standard_top_check_in_and_check_out_actions(self):
        response = self.client.get(reverse("entity_list", args=["raw-attendance"]), {"scope": "mine"})

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "core/entity_list.html")
        self.assertEqual(response.context["view_modes"], ("list", "form"))
        self.assertContains(response, "/hr/attendance/face-enroll/")
        self.assertContains(response, "/hr/attendance/punch/?event_type=check_in")
        self.assertContains(response, "/hr/attendance/punch/?event_type=check_out")
        self.assertContains(response, "Re-enroll Face")
        self.assertContains(response, ">Check In<")
        self.assertContains(response, ">Check Out<")
        self.assertNotIn("approval_status", [column["name"] for column in response.context["columns"]])
        self.assertNotContains(response, 'data-layout-switch="kanban"')
        self.assertNotContains(response, "data-select-all")
        self.assertNotContains(response, "data-bulk-delete-form")

    def test_hr_raw_attendance_list_exposes_standard_delete_action(self):
        response = self.client.get(reverse("entity_list", args=["raw-attendance"]))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["can_delete"])
        self.assertTrue(response.context["can_select"])
        self.assertContains(response, "data-select-all")
        self.assertContains(response, "data-open-delete-wizard")
        self.assertContains(response, "> Delete</button>")

    def test_check_in_capture_uses_top_commandbar_with_camera_gps_and_local_face_assets(self):
        response = self.client.get(
            reverse("hr_attendance_punch"),
            {"event_type": RawAttendance.EventType.CHECK_IN},
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "hr/attendance_biometric_capture.html")
        self.assertContains(response, 'data-mode="punch"')
        self.assertContains(response, "data-record-commandbar")
        self.assertContains(response, "Verify &amp; Record Check In")
        self.assertContains(response, "data-face-video")
        self.assertContains(response, "data-gps-status")
        self.assertContains(response, "/static/vendor/face-api.min.js")
        self.assertContains(response, "/static/js/attendance-biometric.js")
        self.assertContains(response, "HMX match distance ≤ 0.55")
        self.assertContains(response, "integrity review below 80%")
        html = response.content.decode()
        commandbar = html.split("data-record-commandbar", 1)[1].split("</div>", 1)[0]
        self.assertIn("Verify &amp; Record Check In", commandbar)
        self.assertNotIn("Verify &amp; Record Check In", html.split('<form id="attendance-biometric-form"', 1)[1])

    def test_biometric_capture_retries_distinct_frames_and_rejects_multiple_faces(self):
        script_path = Path(__file__).resolve().parents[2] / "static/js/attendance-biometric.js"
        script = script_path.read_text(encoding="utf-8")

        self.assertIn("const DETECTION_ATTEMPTS = 5", script)
        self.assertIn("await waitForNextFrame()", script)
        self.assertIn(".detectAllFaces(frame, options)", script)
        self.assertIn(".withFaceDescriptors()", script)
        self.assertIn("if (detections.length > 1)", script)
        self.assertIn("image: frame.toDataURL", script)
        self.assertNotIn(".detectSingleFace(video, options)", script)

    def test_check_in_then_check_out_updates_one_daily_attendance(self):
        punch_url = reverse("hr_attendance_punch")

        check_in = self.client.post(
            punch_url,
            self._biometric_payload(RawAttendance.EventType.CHECK_IN),
            follow=True,
        )
        self.assertEqual(check_in.status_code, 200)
        self.assertContains(check_in, "Check In recorded with face and GPS verification")
        attendance = Attendance.objects.get(employee=self.employee, attendance_date=self.work_date)
        self.assertIsNotNone(attendance.check_in_at)
        self.assertIsNone(attendance.check_out_at)

        check_out = self.client.post(
            punch_url,
            self._biometric_payload(RawAttendance.EventType.CHECK_OUT),
            follow=True,
        )
        self.assertEqual(check_out.status_code, 200)
        self.assertContains(check_out, "Check Out recorded with face and GPS verification")
        attendance.refresh_from_db()
        self.assertIsNotNone(attendance.check_out_at)
        self.assertEqual(
            Attendance.objects.filter(employee=self.employee, attendance_date=self.work_date).count(),
            1,
        )
        self.assertEqual(
            RawAttendance.objects.filter(employee=self.employee, processed=True).count(),
            2,
        )

    def test_hmx_face_distance_accepts_same_person_variation_below_point_five_five(self):
        live_descriptor = list(self.descriptor)
        live_descriptor[0] += 0.327

        response = self.client.post(
            reverse("hr_attendance_punch"),
            self._biometric_payload(
                RawAttendance.EventType.CHECK_IN,
                descriptor=live_descriptor,
            ),
            follow=True,
        )

        self.assertContains(response, "Check In recorded with face and GPS verification")
        raw = RawAttendance.objects.get(employee=self.employee)
        self.assertEqual(raw.face_similarity, Decimal("67.30"))

    def test_coarse_browser_gps_accuracy_is_recorded_without_rejecting_valid_coordinates(self):
        response = self.client.post(
            reverse("hr_attendance_punch"),
            self._biometric_payload(
                RawAttendance.EventType.CHECK_IN,
                gps_accuracy="250000.25",
            ),
            follow=True,
        )

        self.assertContains(response, "Check In recorded with face and GPS verification")
        raw = RawAttendance.objects.get(employee=self.employee)
        self.assertEqual(raw.gps_accuracy, Decimal("250000.25"))

    def test_check_out_before_check_in_and_unlinked_account_do_not_create_punches(self):
        punch_url = reverse("hr_attendance_punch")

        response = self.client.post(
            punch_url,
            self._biometric_payload(RawAttendance.EventType.CHECK_OUT),
            follow=True,
        )
        self.assertContains(response, "No open check-in was found")
        self.assertFalse(RawAttendance.objects.exists())

        self.employee.user = None
        self.employee.save(update_fields=["user", "updated_at"])
        response = self.client.post(
            punch_url,
            self._biometric_payload(RawAttendance.EventType.CHECK_IN),
            follow=True,
        )
        self.assertContains(response, "not linked to an active employee")
        self.assertFalse(RawAttendance.objects.exists())

    def test_face_enrollment_replaces_reference_with_explicit_consent(self):
        response = self.client.get(reverse("hr_attendance_face_enroll"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "hr/attendance_biometric_capture.html")
        self.assertContains(response, "Capture &amp; Register Face")
        self.assertContains(response, "data-face-video")

        new_descriptor = [0.02] * 128
        response = self.client.post(
            reverse("hr_attendance_face_enroll"),
            {
                "consent": "yes",
                "face_image": self.face_image,
                "face_descriptor": json.dumps(new_descriptor),
            },
            follow=True,
        )
        self.assertContains(response, "Face registered successfully")
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.face_descriptor, new_descriptor)
        self.assertEqual(bytes(self.profile.face_image_content), self.face_bytes)
        self.assertEqual(self.profile.enrolled_by, self.user)

    def test_face_mismatch_and_outside_geofence_are_rejected_without_raw_event(self):
        mismatch = self.client.post(
            reverse("hr_attendance_punch"),
            self._biometric_payload(RawAttendance.EventType.CHECK_IN, descriptor=[1.0] * 128),
            follow=True,
        )
        self.assertContains(mismatch, "Face does not match")
        self.assertFalse(RawAttendance.objects.exists())

        outside = self.client.post(
            reverse("hr_attendance_punch"),
            self._biometric_payload(
                RawAttendance.EventType.CHECK_IN,
                latitude="-7.2000000",
                longitude="107.8000000",
            ),
            follow=True,
        )
        self.assertContains(outside, "outside Attendance Office&#x27;s attendance radius")
        self.assertFalse(RawAttendance.objects.exists())

    def test_recompute_wizard_standard_views_and_apply_all_end_to_end(self):
        self._punch(self.employee, 8, RawAttendance.EventType.CHECK_IN)
        self._punch(self.employee, 17, RawAttendance.EventType.CHECK_OUT)

        create_response = self.client.post(
            reverse("entity_create", args=["attendance-recomputes"]),
            {
                "company": self.company.pk,
                "date_from": self.work_date.isoformat(),
                "date_to": self.work_date.isoformat(),
                "scope_type": AttendanceRecompute.ScopeType.EMPLOYEE,
                "employees": [self.employee.pk],
                "recompute_mode": AttendanceRecompute.RecomputeMode.SAFE,
                "reason": "Rebuild attendance after imported punches",
            },
        )
        log = AttendanceRecompute.objects.get()
        self.assertRedirects(
            create_response,
            reverse("entity_edit", args=["attendance-recomputes", log.pk]),
            fetch_redirect_response=False,
        )
        self.assertEqual(log.state, AttendanceRecompute.State.READY_FOR_REVIEW)
        line = log.transactions.get()
        self.assertEqual(line.outcome, AttendanceRecomputeTransaction.Outcome.CREATED)
        self.assertEqual(line.raw_count, 2)

        list_response = self.client.get(reverse("entity_list", args=["attendance-recomputes"]))
        self.assertEqual(list_response.context["view_modes"], ("list", "form"))
        self.assertNotContains(list_response, 'data-layout-switch="kanban"')
        self.assertContains(list_response, "Trigger Type")
        self.assertContains(list_response, "Total Records")

        detail = self.client.get(reverse("entity_edit", args=["attendance-recomputes", log.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertTemplateUsed(detail, "core/entity_form.html")
        self.assertContains(detail, "Apply All")
        self.assertContains(detail, "Reject All")
        self.assertContains(detail, "Transactions")
        self.assertContains(detail, 'data-record-commandbar')

        apply_response = self.client.post(
            reverse("document_action", args=["attendance-recomputes", log.pk, "apply-all"]),
        )
        self.assertRedirects(
            apply_response,
            reverse("entity_edit", args=["attendance-recomputes", log.pk]),
            fetch_redirect_response=False,
        )
        log.refresh_from_db()
        line.refresh_from_db()
        self.assertEqual(log.state, AttendanceRecompute.State.APPLIED)
        self.assertTrue(line.is_applied)
        attendance = Attendance.objects.get(employee=self.employee, attendance_date=self.work_date)
        self.assertEqual((attendance.check_in, attendance.check_out), (time(8), time(17)))
        self.assertTrue(attendance.from_raw_attendance)

        config = HR_DETAIL_ENTITY_CONFIG["attendance-recomputes"]
        self.assertEqual(config["view_modes"], ("list", "form"))
        self.assertEqual(
            [label for _field, label in config["columns"]],
            [
                "Name",
                "State",
                "Trigger Type",
                "Company",
                "Date From",
                "Date To",
                "Scope Type",
                "Total Records",
                "Created By",
                "Requested At",
            ],
        )

    def test_recompute_query_count_does_not_grow_per_employee(self):
        def build_employee(number):
            employee = Employee.objects.create(
                company=self.company,
                employee_id=f"ATT-Q-{number}",
                name=f"Attendance Query Employee {number}",
            )
            ScheduleAssignment.objects.create(
                employee=employee,
                schedule=self.schedule,
                date_start=self.work_date - timedelta(days=30),
            )
            self._punch(employee, 8, RawAttendance.EventType.CHECK_IN)
            self._punch(employee, 17, RawAttendance.EventType.CHECK_OUT)
            return employee

        small_employees = [build_employee(number) for number in range(2)]
        large_employees = [build_employee(number) for number in range(2, 14)]
        small_log = AttendanceRecompute.objects.create(
            reference="RCA/QUERY/SMALL",
            state=AttendanceRecompute.State.QUEUED,
            company=self.company,
            date_from=self.work_date,
            date_to=self.work_date,
            scope_type=AttendanceRecompute.ScopeType.EMPLOYEE,
            reason="Small query-growth sample",
            created_by=self.user,
        )
        small_log.employees.set(small_employees)
        large_log = AttendanceRecompute.objects.create(
            reference="RCA/QUERY/LARGE",
            state=AttendanceRecompute.State.QUEUED,
            company=self.company,
            date_from=self.work_date,
            date_to=self.work_date,
            scope_type=AttendanceRecompute.ScopeType.EMPLOYEE,
            reason="Large query-growth sample",
            created_by=self.user,
        )
        large_log.employees.set(large_employees)

        with CaptureQueriesContext(connection) as small_queries:
            processed_small = process_attendance_recompute(small_log.pk)
        with CaptureQueriesContext(connection) as large_queries:
            processed_large = process_attendance_recompute(large_log.pk)

        self.assertEqual(processed_small.state, AttendanceRecompute.State.READY_FOR_REVIEW)
        self.assertEqual(processed_large.state, AttendanceRecompute.State.READY_FOR_REVIEW)
        self.assertLessEqual(len(large_queries), len(small_queries) + 4)
