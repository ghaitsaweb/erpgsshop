from datetime import datetime

from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import Company, Employee
from modules.hr.models import RawAttendance

from .models import FingerprintDevice, FingerprintEnrollment, FingerprintSyncRun
from .services import ingest_fingerprint_events


class FingerprintIngestTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(code="FP", name="Fingerprint Company")
        self.employee = Employee.objects.create(
            company=self.company,
            employee_id="FP-1",
            name="Fingerprint Employee",
        )
        self.device = FingerprintDevice.objects.create(
            company=self.company,
            code="DEV-1",
            name="Main Door",
            timezone="Asia/Jakarta",
        )
        FingerprintEnrollment.objects.create(
            device=self.device,
            employee=self.employee,
            device_user_id="1001",
        )
        self.events = [
            {
                "device_user_id": "1001",
                "event_key": "event-1",
                "event_type": "check_in",
                "captured_at": datetime(2026, 11, 25, 8, 0).isoformat(),
            },
            {
                "device_user_id": "1001",
                "event_key": "event-2",
                "event_type": "check_out",
                "captured_at": datetime(2026, 11, 25, 17, 0).isoformat(),
            },
        ]

    def test_ingest_is_idempotent_and_tracks_sync_counts(self):
        first = ingest_fingerprint_events(self.device.pk, self.events)
        self.assertEqual(first.status, FingerprintSyncRun.Status.SUCCEEDED)
        self.assertEqual((first.created_count, first.duplicate_count), (2, 0))
        self.assertEqual(RawAttendance.objects.filter(source="fingerprint").count(), 2)
        self.assertFalse(
            RawAttendance.objects.filter(
                source="fingerprint",
            ).exclude(approval_status=RawAttendance.ApprovalStatus.APPROVED).exists()
        )

        second = ingest_fingerprint_events(self.device.pk, self.events)
        self.assertEqual((second.created_count, second.duplicate_count), (0, 2))
        self.assertEqual(RawAttendance.objects.filter(source="fingerprint").count(), 2)
        self.device.refresh_from_db()
        self.assertEqual(self.device.last_event_key, "event-2")

    def test_required_approval_and_failed_sync_are_persisted(self):
        self.device.require_approval = True
        self.device.save(update_fields=["require_approval", "updated_at"])
        ingest_fingerprint_events(self.device.pk, self.events[:1])
        self.assertEqual(
            RawAttendance.objects.get(source_event_key="event-1").approval_status,
            RawAttendance.ApprovalStatus.PENDING,
        )

        invalid = [{**self.events[1], "device_user_id": "missing", "event_key": "bad-event"}]
        with self.assertRaisesMessage(ValidationError, "No active enrollment"):
            ingest_fingerprint_events(self.device.pk, invalid)
        failed = FingerprintSyncRun.objects.order_by("-pk").first()
        self.assertEqual(failed.status, FingerprintSyncRun.Status.FAILED)
        self.device.refresh_from_db()
        self.assertIn("No active enrollment", self.device.last_error)
