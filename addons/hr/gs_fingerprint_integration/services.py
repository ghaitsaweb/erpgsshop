from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from modules.hr.models import RawAttendance

from .models import FingerprintDevice, FingerprintEnrollment, FingerprintSyncRun


EVENT_TYPES = {
    "check_in": RawAttendance.EventType.CHECK_IN,
    "check_out": RawAttendance.EventType.CHECK_OUT,
    "break_out": RawAttendance.EventType.BREAK_OUT,
    "break_in": RawAttendance.EventType.BREAK_IN,
}


def _captured_at(value, zone):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime):
        raise ValidationError("Fingerprint captured_at must be an ISO datetime.")
    return timezone.make_aware(value, zone) if timezone.is_naive(value) else value


def ingest_fingerprint_events(device_id, events):
    """Ingest one idempotent, bounded device page into module-owned raw punches."""
    if not isinstance(events, (list, tuple)) or not 1 <= len(events) <= 1000:
        raise ValidationError("Fingerprint sync requires between 1 and 1000 events per batch.")
    device = FingerprintDevice.objects.get(pk=device_id, active=True)
    try:
        zone = ZoneInfo(device.timezone)
    except ZoneInfoNotFoundError as exc:
        raise ValidationError("Fingerprint device timezone is invalid.") from exc
    sync_run = FingerprintSyncRun.objects.create(device=device, received_count=len(events))
    user_ids = {str(item.get("device_user_id", "")).strip() for item in events}
    enrollments = {
        row.device_user_id: row
        for row in FingerprintEnrollment.objects.filter(
            device=device,
            device_user_id__in=user_ids,
            active=True,
        ).select_related("employee")
    }
    rows = []
    last_event_key = device.last_event_key
    try:
        with transaction.atomic():
            device = FingerprintDevice.objects.select_for_update().get(pk=device_id, active=True)
            seen_event_keys = set()
            for item in events:
                device_user_id = str(item.get("device_user_id", "")).strip()
                enrollment = enrollments.get(device_user_id)
                if enrollment is None:
                    raise ValidationError(f"No active enrollment exists for device user {device_user_id or '<blank>'}.")
                if enrollment.employee.company_id != device.company_id:
                    raise ValidationError(
                        f"Device user {device_user_id} belongs to an employee outside the device company."
                    )
                event_key = str(item.get("event_key", "")).strip()
                if not event_key:
                    raise ValidationError("Every fingerprint event needs a stable event_key.")
                if event_key in seen_event_keys:
                    continue
                seen_event_keys.add(event_key)
                event_type = EVENT_TYPES.get(str(item.get("event_type", "")).strip())
                if event_type is None:
                    raise ValidationError("Fingerprint event_type is not supported.")
                rows.append(
                    RawAttendance(
                        employee=enrollment.employee,
                        captured_at=_captured_at(item.get("captured_at"), zone),
                        event_type=event_type,
                        source="fingerprint",
                        device_identifier=device.code,
                        source_event_key=event_key,
                        approval_status=(
                            RawAttendance.ApprovalStatus.PENDING
                            if device.require_approval
                            else RawAttendance.ApprovalStatus.APPROVED
                        ),
                        note=f"Fingerprint device {device.name}",
                    )
                )
                last_event_key = event_key
            event_keys = [row.source_event_key for row in rows]
            existing = RawAttendance.objects.filter(
                source="fingerprint",
                device_identifier=device.code,
                source_event_key__in=event_keys,
            ).count()
            RawAttendance.objects.bulk_create(rows, ignore_conflicts=True, batch_size=500)
            after = RawAttendance.objects.filter(
                source="fingerprint",
                device_identifier=device.code,
                source_event_key__in=event_keys,
            ).count()
            created = after - existing
            sync_run.status = FingerprintSyncRun.Status.SUCCEEDED
            sync_run.created_count = created
            sync_run.duplicate_count = len(events) - created
            sync_run.completed_at = timezone.now()
            sync_run.save(update_fields=[
                "status", "created_count", "duplicate_count", "completed_at", "updated_at",
            ])
            device.last_event_key = last_event_key
            device.last_synced_at = sync_run.completed_at
            device.last_error = ""
            device.save(update_fields=["last_event_key", "last_synced_at", "last_error", "updated_at"])
    except Exception as exc:
        completed_at = timezone.now()
        FingerprintSyncRun.objects.filter(pk=sync_run.pk).update(
            status=FingerprintSyncRun.Status.FAILED,
            error_message=str(exc),
            completed_at=completed_at,
            updated_at=completed_at,
        )
        FingerprintDevice.objects.filter(pk=device_id).update(last_error=str(exc), updated_at=completed_at)
        raise
    return sync_run
