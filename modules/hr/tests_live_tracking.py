from datetime import time
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core.models import Attendance, Company, Employee

from .live_tracking import (
    add_live_tracking_location,
    auto_stop_live_tracking_on_checkout,
    start_live_tracking_session,
    stop_live_tracking_session,
)
from .models import LiveTrackingLocation, LiveTrackingPolicy, LiveTrackingSession, RawAttendance


class LiveTrackingDomainTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="live-duty-user",
            password="test-password-123",
        )
        self.other_user = get_user_model().objects.create_user(
            username="live-duty-other",
            password="test-password-123",
        )
        self.company = Company.objects.create(code="LDT", name="Live Duty Company")
        self.employee = Employee.objects.create(
            company=self.company,
            user=self.user,
            employee_id="LDT-001",
            name="Live Duty Employee",
        )
        self.other_employee = Employee.objects.create(
            company=self.company,
            user=self.other_user,
            employee_id="LDT-002",
            name="Other Live Duty Employee",
        )
        self.policy = LiveTrackingPolicy.objects.create(
            company=self.company,
            name="Field Duty",
        )
        self.attendance = Attendance.objects.create(
            employee=self.employee,
            attendance_date=timezone.localdate(),
            check_in=time(8),
            check_in_at=timezone.now(),
        )

    def test_start_records_initial_location_and_is_idempotent_for_client_event(self):
        payload = {
            "purpose": "Customer visit",
            "mobileSessionRef": "mobile-001",
            "clientEventId": "ping-001",
            "latitude": "-6.2000000",
            "longitude": "106.8000000",
            "accuracyMeters": 12,
        }
        session = start_live_tracking_session(self.employee, payload)
        session.refresh_from_db()

        self.assertEqual(session.status, LiveTrackingSession.Status.RUNNING)
        self.assertEqual(session.location_count, 1)
        self.assertEqual(session.last_latitude, Decimal("-6.2000000"))
        self.assertEqual(LiveTrackingLocation.objects.filter(session=session).count(), 1)

        duplicate = add_live_tracking_location(session.pk, self.employee, payload)
        self.assertEqual(duplicate.pk, LiveTrackingLocation.objects.get(session=session).pk)
        self.assertEqual(LiveTrackingLocation.objects.filter(session=session).count(), 1)

    def test_second_running_session_is_rejected(self):
        start_live_tracking_session(self.employee, {"purpose": "First duty"})
        with self.assertRaises(ValidationError):
            start_live_tracking_session(self.employee, {"purpose": "Second duty"})

    def test_location_and_stop_are_limited_to_the_session_employee(self):
        session = start_live_tracking_session(self.employee, {"purpose": "Field duty"})
        with self.assertRaises(ValidationError):
            add_live_tracking_location(session.pk, self.other_employee, {
                "latitude": "-6.2",
                "longitude": "106.8",
            })
        with self.assertRaises(ValidationError):
            stop_live_tracking_session(session.pk, self.other_employee)

    def test_checkout_auto_stops_running_session(self):
        session = start_live_tracking_session(self.employee, {"purpose": "Field duty"})
        raw = RawAttendance.objects.create(
            employee=self.employee,
            captured_at=timezone.now(),
            event_type=RawAttendance.EventType.CHECK_OUT,
            source="test",
        )
        stopped = auto_stop_live_tracking_on_checkout(
            self.employee,
            attendance=self.attendance,
            attendance_raw=raw,
        )
        session.refresh_from_db()
        self.assertEqual([row.pk for row in stopped], [session.pk])
        self.assertEqual(session.status, LiveTrackingSession.Status.STOPPED)
        self.assertEqual(session.stop_reason, "checkout")
        self.assertEqual(session.attendance_id, self.attendance.pk)
        self.assertEqual(session.attendance_raw_id, raw.pk)
