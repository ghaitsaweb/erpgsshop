"""Bounded attendance-integrity scanning and auditable case review."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, time, timedelta
from hashlib import sha256
from math import asin, cos, radians, sin, sqrt

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone

from core.models import Attendance, Employee

from .models import AttendanceIntegrityCase, EmployeeDisciplinary, LeaveRequest, RawAttendance


def _case_key(case_type, *parts):
    payload = "|".join([case_type, *(str(part) for part in parts)])
    return sha256(payload.encode()).hexdigest()


def _distance_km(first, second):
    lat1, lon1 = radians(float(first.latitude)), radians(float(first.longitude))
    lat2, lon2 = radians(float(second.latitude)), radians(float(second.longitude))
    delta_lat = lat2 - lat1
    delta_lon = lon2 - lon1
    value = sin(delta_lat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(delta_lon / 2) ** 2
    return 6371.0088 * 2 * asin(sqrt(value))


def _date_bounds(date_from, date_to):
    if date_to < date_from:
        raise ValidationError("Integrity scan end date must be on or after its start date.")
    if (date_to - date_from).days > 31:
        raise ValidationError("One integrity scan can cover at most 32 calendar days.")
    zone = timezone.get_default_timezone()
    return (
        timezone.make_aware(datetime.combine(date_from, time.min), zone),
        timezone.make_aware(datetime.combine(date_to + timedelta(days=1), time.min), zone),
    )


def _append_case(buffer, *, company_id, employee_id, case_type, severity, raw, evidence, attendance_id=None):
    buffer.append(
        AttendanceIntegrityCase(
            company_id=company_id,
            employee_id=employee_id,
            attendance_id=attendance_id,
            case_key=_case_key(case_type, raw.pk, evidence.get("related_raw_id", "")),
            case_type=case_type,
            severity=severity,
            evidence=evidence,
        )
    )


@transaction.atomic
def scan_attendance_integrity(
    company_id,
    date_from,
    date_to,
    *,
    after_employee_id=0,
    batch_size=200,
    face_threshold=80,
    impossible_speed_kmh=500,
):
    """Scan one resumable employee batch and idempotently create cases."""
    if not 1 <= batch_size <= 1000:
        raise ValidationError("Batch size must be between 1 and 1000.")
    start_at, end_at = _date_bounds(date_from, date_to)
    employee_ids = list(
        Employee.objects.filter(
            company_id=company_id,
            status=Employee.Status.ACTIVE,
            pk__gt=after_employee_id,
        )
        .order_by("pk")
        .values_list("pk", flat=True)[:batch_size]
    )
    if not employee_ids:
        return {"created": 0, "next_cursor": after_employee_id, "complete": True}

    other_employee_punch = RawAttendance.objects.filter(
        employee__company_id=company_id,
        captured_at=OuterRef("captured_at"),
        device_identifier=OuterRef("device_identifier"),
    ).exclude(employee_id=OuterRef("employee_id"))
    raw_events = list(
        RawAttendance.objects.filter(
            employee_id__in=employee_ids,
            approval_status=RawAttendance.ApprovalStatus.APPROVED,
            captured_at__gte=start_at,
            captured_at__lt=end_at,
        )
        .annotate(shared_device_time=Exists(other_employee_punch))
        .defer("face_image_content")
        .order_by("employee_id", "captured_at", "pk")
        .all()[:5001]
    )
    if len(raw_events) > 5000:
        raise ValidationError("This employee batch contains more than 5000 raw punches; retry with a smaller batch size.")
    approved_leaves = defaultdict(list)
    leave_rows = list(
        LeaveRequest.objects.filter(
            employee_id__in=employee_ids,
            status=LeaveRequest.Status.APPROVED,
            start_date__lte=date_to,
            end_date__gte=date_from,
        )
        .order_by("employee_id", "start_date", "pk")
        .values_list("employee_id", "start_date", "end_date", "pk")[:10001]
    )
    if len(leave_rows) > 10000:
        raise ValidationError("This employee batch contains too many approved leave rows; retry with a smaller batch size.")
    for employee_id, start_date, end_date, leave_id in leave_rows:
        approved_leaves[employee_id].append((start_date, end_date, leave_id))
    attendance_ids = {
        (employee_id, attendance_date): attendance_id
        for employee_id, attendance_date, attendance_id in Attendance.objects.filter(
            employee_id__in=employee_ids,
            attendance_date__range=(date_from, date_to),
        ).values_list("employee_id", "attendance_date", "pk")
    }

    cases = []
    previous_by_employee = {}
    for raw in raw_events:
        work_date = timezone.localtime(raw.captured_at).date()
        attendance_id = attendance_ids.get((raw.employee_id, work_date))
        base_evidence = {
            "raw_id": raw.pk,
            "captured_at": raw.captured_at.isoformat(),
            "event_type": raw.event_type,
            "source": raw.source,
            "device_identifier": raw.device_identifier,
        }
        if raw.face_similarity is not None and raw.face_similarity < face_threshold:
            _append_case(
                cases,
                company_id=company_id,
                employee_id=raw.employee_id,
                attendance_id=attendance_id,
                case_type=AttendanceIntegrityCase.CaseType.LOW_FACE_SIMILARITY,
                severity=AttendanceIntegrityCase.Severity.HIGH,
                raw=raw,
                evidence={**base_evidence, "face_similarity": float(raw.face_similarity), "threshold": face_threshold},
            )
        if raw.mock_location:
            _append_case(
                cases,
                company_id=company_id,
                employee_id=raw.employee_id,
                attendance_id=attendance_id,
                case_type=AttendanceIntegrityCase.CaseType.MOCK_GPS,
                severity=AttendanceIntegrityCase.Severity.HIGH,
                raw=raw,
                evidence={
                    **base_evidence,
                    "latitude": float(raw.latitude) if raw.latitude is not None else None,
                    "longitude": float(raw.longitude) if raw.longitude is not None else None,
                },
            )
        if raw.shared_device_time and raw.device_identifier:
            _append_case(
                cases,
                company_id=company_id,
                employee_id=raw.employee_id,
                attendance_id=attendance_id,
                case_type=AttendanceIntegrityCase.CaseType.SHARED_PUNCH,
                severity=AttendanceIntegrityCase.Severity.HIGH,
                raw=raw,
                evidence=base_evidence,
            )
        matching_leave = next(
            (
                (leave_start, leave_end, leave_id)
                for leave_start, leave_end, leave_id in approved_leaves.get(raw.employee_id, ())
                if leave_start <= work_date <= leave_end
            ),
            None,
        )
        if matching_leave:
            _append_case(
                cases,
                company_id=company_id,
                employee_id=raw.employee_id,
                attendance_id=attendance_id,
                case_type=AttendanceIntegrityCase.CaseType.LEAVE_CONFLICT,
                severity=AttendanceIntegrityCase.Severity.MEDIUM,
                raw=raw,
                evidence={**base_evidence, "leave_request_id": matching_leave[2]},
            )

        previous = previous_by_employee.get(raw.employee_id)
        if (
            previous
            and previous.latitude is not None
            and previous.longitude is not None
            and raw.latitude is not None
            and raw.longitude is not None
        ):
            elapsed_hours = (raw.captured_at - previous.captured_at).total_seconds() / 3600
            if elapsed_hours > 0:
                distance = _distance_km(previous, raw)
                speed = distance / elapsed_hours
                if distance >= 10 and speed > impossible_speed_kmh:
                    _append_case(
                        cases,
                        company_id=company_id,
                        employee_id=raw.employee_id,
                        attendance_id=attendance_id,
                        case_type=AttendanceIntegrityCase.CaseType.IMPOSSIBLE_TRAVEL,
                        severity=AttendanceIntegrityCase.Severity.HIGH,
                        raw=raw,
                        evidence={
                            **base_evidence,
                            "related_raw_id": previous.pk,
                            "distance_km": round(distance, 2),
                            "speed_kmh": round(speed, 2),
                        },
                    )
        previous_by_employee[raw.employee_id] = raw

    before_count = AttendanceIntegrityCase.objects.filter(
        company_id=company_id,
        case_key__in=[case.case_key for case in cases],
    ).count()
    AttendanceIntegrityCase.objects.bulk_create(cases, ignore_conflicts=True, batch_size=500)
    after_count = AttendanceIntegrityCase.objects.filter(
        company_id=company_id,
        case_key__in=[case.case_key for case in cases],
    ).count()
    return {
        "created": max(0, after_count - before_count),
        "next_cursor": employee_ids[-1],
        "complete": len(employee_ids) < batch_size,
    }


@transaction.atomic
def transition_attendance_integrity_case(case, action, actor):
    case = AttendanceIntegrityCase.objects.select_for_update().select_related("employee").get(pk=case.pk)
    if case.status not in {AttendanceIntegrityCase.Status.OPEN, AttendanceIntegrityCase.Status.ASKED}:
        raise ValidationError("This attendance integrity case has already been resolved.")
    if action not in {"confirm", "dismiss", "ask-employee"}:
        raise ValidationError("Unsupported attendance integrity action.")
    if action in {"confirm", "dismiss"} and not case.resolution_reason.strip():
        raise ValidationError("Enter a resolution reason before resolving the case.")

    if action == "confirm":
        incident_at = case.evidence.get("captured_at", "")
        try:
            incident_date = datetime.fromisoformat(incident_at).date()
        except (TypeError, ValueError):
            incident_date = timezone.localdate()
        disciplinary, _created = EmployeeDisciplinary.objects.get_or_create(
            company_id=case.company_id,
            reference=f"ATT-{case.pk}",
            defaults={
                "employee_id": case.employee_id,
                "incident_date": incident_date,
                "violation": case.get_case_type_display(),
                "notes": case.resolution_reason,
            },
        )
        case.disciplinary_case = disciplinary
        case.status = AttendanceIntegrityCase.Status.CONFIRMED
    elif action == "dismiss":
        case.status = AttendanceIntegrityCase.Status.DISMISSED
    else:
        case.status = AttendanceIntegrityCase.Status.ASKED
    case.reviewed_by = actor
    case.reviewed_at = timezone.now()
    case.save(update_fields=[
        "status", "reviewed_by", "reviewed_at", "disciplinary_case", "updated_at",
    ])
    case._workflow_audit_details = {
        "employee_id": case.employee_id,
        "case_type": case.case_type,
        "resolution_reason": case.resolution_reason,
        "disciplinary_case_id": case.disciplinary_case_id,
    }
    return case
