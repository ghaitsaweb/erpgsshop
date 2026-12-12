"""Bounded, retryable processing queue for approved raw attendance punches."""

from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import RawAttendance
from .raw_attendance import process_raw_attendance


RAW_ATTENDANCE_BATCH_SIZE = 250
RAW_ATTENDANCE_STALE_TIMEOUT_MINUTES = 30
RAW_ATTENDANCE_CANDIDATE_FACTOR = 4


def process_raw_attendance_batch(
    *,
    batch_size=RAW_ATTENDANCE_BATCH_SIZE,
    stale_timeout_minutes=RAW_ATTENDANCE_STALE_TIMEOUT_MINUTES,
    now=None,
):
    """Recover stale claims, atomically claim a bounded batch, then process it.

    Claiming only one oldest punch per employee keeps the same workday from
    being evaluated repeatedly in one batch. The attendance engine consumes
    all approved punches in that employee's schedule window and marks them
    complete together.
    """
    if not 1 <= batch_size <= 1000:
        raise ValidationError("Raw attendance batch size must be between 1 and 1000.")
    if not 1 <= stale_timeout_minutes <= 24 * 60:
        raise ValidationError("Stale processing timeout must be between 1 minute and 24 hours.")
    now = now or timezone.now()
    processable_statuses = [
        RawAttendance.ApprovalStatus.APPROVED,
        RawAttendance.ApprovalStatus.NOT_REQUIRED,
    ]
    stale_cutoff = now - timedelta(minutes=stale_timeout_minutes)

    with transaction.atomic():
        stale_ids = list(
            RawAttendance.objects.select_for_update(skip_locked=True)
            .filter(
                state=RawAttendance.State.PROCESSING,
                processing_started_at__lt=stale_cutoff,
            )
            .order_by("pk")
            .values_list("pk", flat=True)[:batch_size]
        )
        if stale_ids:
            RawAttendance.objects.filter(pk__in=stale_ids).update(
                state=RawAttendance.State.PENDING,
                processing_started_at=None,
                last_error_code="STALE_PROCESSING_RECOVERED",
                processing_error="Recovered stale raw attendance for retry.",
                updated_at=now,
            )

        candidates = list(
            RawAttendance.objects.select_for_update(of=("self",), skip_locked=True)
            .filter(
                state=RawAttendance.State.PENDING,
                approval_status__in=processable_statuses,
            )
            .select_related("employee__company", "employee__work_location")
            .defer("face_image_content")
            .order_by("captured_at", "pk")[: batch_size * RAW_ATTENDANCE_CANDIDATE_FACTOR]
        )
        seeds = []
        seen_employee_ids = set()
        for raw in candidates:
            if raw.employee_id in seen_employee_ids:
                continue
            seen_employee_ids.add(raw.employee_id)
            seeds.append(raw)
            if len(seeds) >= batch_size:
                break
        seed_ids = [raw.pk for raw in seeds]
        if seed_ids:
            RawAttendance.objects.filter(
                pk__in=seed_ids,
                state=RawAttendance.State.PENDING,
            ).update(
                state=RawAttendance.State.PROCESSING,
                processing_started_at=now,
                last_error_code="",
                processing_error="",
                updated_at=now,
            )

    summary = {
        "released_stale": len(stale_ids),
        "claimed": len(seed_ids),
        "processed": 0,
        "failed": 0,
    }
    unexpected_failures = []
    for raw in seeds:
        try:
            process_raw_attendance(raw, expected_company_id=raw.employee.company_id)
        except ValidationError:
            summary["failed"] += 1
        except Exception as exc:  # Record unexpected failures and let the next row proceed.
            failed_at = timezone.now()
            raw.state = RawAttendance.State.FAILED
            raw.processing_started_at = None
            raw.retry_count += 1
            raw.last_error_code = type(exc).__name__[:80]
            raw.processing_error = str(exc)[:4000]
            raw.updated_at = failed_at
            unexpected_failures.append(raw)
            summary["failed"] += 1
        else:
            summary["processed"] += 1
    if unexpected_failures:
        RawAttendance.objects.bulk_update(
            unexpected_failures,
            [
                "state", "processing_started_at", "retry_count", "last_error_code",
                "processing_error", "updated_at",
            ],
            batch_size=RAW_ATTENDANCE_BATCH_SIZE,
        )
    return summary
