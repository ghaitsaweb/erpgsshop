"""Apply one attendance correction only after an approved, unchanged snapshot."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.models import Attendance, Employee

from .models import AttendanceChangeRequest, AttendanceChangeRequestLine, ScheduleAssignment
from .attendance_engine import recalculate_attendance


ATTENDANCE_CHANGE_TRANSITIONS = {
    "submit": ("draft", "submitted"),
    "approve": ("submitted", "approved"),
    "reject": ("submitted", "rejected"),
    "cancel": ("submitted", "cancelled"),
}


def _attendance_values(attendance):
    if attendance is None:
        return {
            "check_in": None, "check_out": None, "check_in_at": None,
            "check_out_at": None, "from_raw_attendance": False, "status": None,
        }
    return {
        "check_in": attendance.check_in,
        "check_out": attendance.check_out,
        "check_in_at": attendance.check_in_at,
        "check_out_at": attendance.check_out_at,
        "from_raw_attendance": attendance.from_raw_attendance,
        "status": attendance.status,
    }


def _audit_values(values):
    return {
        key: value.isoformat() if hasattr(value, "isoformat") else value
        for key, value in values.items()
    }


def _proposed_values(change_request, current, employee):
    proposed = {
        "check_in": change_request.requested_check_in if change_request.requested_check_in is not None else current["check_in"],
        "check_out": change_request.requested_check_out if change_request.requested_check_out is not None else current["check_out"],
        "check_in_at": current["check_in_at"],
        "check_out_at": current["check_out_at"],
        "from_raw_attendance": current["from_raw_attendance"],
        "status": Attendance.Status.PRESENT,
    }
    if current["from_raw_attendance"]:
        if proposed["check_in"] is None or proposed["check_out"] is None:
            raise ValidationError("Raw attendance requires both check-in and check-out times.")
        timezone_name = getattr(getattr(employee, "work_location", None), "timezone", "") or settings.TIME_ZONE
        local_tz = ZoneInfo(timezone_name)
        check_in_date = (
            timezone.localtime(current["check_in_at"], local_tz).date()
            if current["check_in_at"]
            else change_request.attendance_date
        )
        check_out_date = (
            timezone.localtime(current["check_out_at"], local_tz).date()
            if current["check_out_at"]
            else check_in_date + timedelta(
                days=1 if proposed["check_out"] <= proposed["check_in"] else 0
            )
        )
        proposed["check_in_at"] = timezone.make_aware(
            datetime.combine(check_in_date, proposed["check_in"]), local_tz
        )
        proposed["check_out_at"] = timezone.make_aware(
            datetime.combine(check_out_date, proposed["check_out"]), local_tz
        )
        duration = proposed["check_out_at"] - proposed["check_in_at"]
        if duration <= timedelta(0) or duration > timedelta(days=1):
            raise ValidationError("Corrected raw attendance must have a positive duration of at most 24 hours.")
    return proposed


@transaction.atomic
def transition_attendance_change_request(change_request, action, actor):
    """Transition a bounded single-day or range correction atomically."""
    transition = ATTENDANCE_CHANGE_TRANSITIONS.get(action)
    if transition is None or change_request.status != transition[0]:
        raise ValidationError("That attendance change action is not available for the current status.")

    if action in {"submit", "approve"}:
        # One employee lock serializes every date in this bounded request.
        employee = (
            Employee.objects.select_for_update(of=("self",))
            .select_related("work_location")
            .get(pk=change_request.employee_id)
        )
        lines = list(
            AttendanceChangeRequestLine.objects.select_for_update()
            .filter(request=change_request)
            .order_by("attendance_date", "pk")
            [:33]
        )
        if len(lines) > 32:
            raise ValidationError("Attendance correction requests can contain at most 32 lines.")

        if action == "submit":
            if not lines:
                if change_request.requested_check_in is None and change_request.requested_check_out is None:
                    raise ValidationError("Add at least one attendance correction line.")
                lines = [
                    AttendanceChangeRequestLine.objects.create(
                        request=change_request,
                        attendance_date=change_request.attendance_date,
                        requested_check_in=change_request.requested_check_in,
                        requested_check_out=change_request.requested_check_out,
                    )
                ]
            end_date = change_request.date_end or change_request.attendance_date
            if end_date < change_request.attendance_date or (end_date - change_request.attendance_date).days > 31:
                raise ValidationError("Attendance correction range must contain at most 32 valid calendar days.")
            dates = [line.attendance_date for line in lines]
            if len(dates) > 32 or len(dates) != len(set(dates)):
                raise ValidationError("Attendance correction lines must contain at most 32 unique dates.")
            if any(day < change_request.attendance_date or day > end_date for day in dates):
                raise ValidationError("An attendance correction line is outside the request range.")
            duplicate = AttendanceChangeRequest.objects.filter(
                employee_id=change_request.employee_id,
                status__in=["draft", "submitted", "approved"],
            ).exclude(pk=change_request.pk).filter(
                Q(correction_lines__attendance_date__in=dates)
                | Q(correction_lines__isnull=True, attendance_date__in=dates)
            ).exists()
            if duplicate:
                raise ValidationError("An active attendance correction already covers one of these dates.")
            attendances = {
                attendance.attendance_date: attendance
                for attendance in Attendance.objects.select_for_update().filter(
                    employee_id=change_request.employee_id,
                    attendance_date__in=dates,
                )
            }
            audit_lines = []
            update_fields = [
                "snapshot_captured", "had_attendance", "original_check_in", "original_check_out",
                "original_check_in_at", "original_check_out_at", "original_from_raw_attendance",
                "original_status", "updated_at",
            ]
            snapshot_at = timezone.now()
            for line in lines:
                attendance = attendances.get(line.attendance_date)
                current = _attendance_values(attendance)
                if attendance and attendance.status not in {Attendance.Status.PRESENT, Attendance.Status.ABSENT}:
                    raise ValidationError(
                        f"{line.attendance_date}: approved leave or sickness cannot be changed here."
                    )
                proposed = _proposed_values(line, current, employee)
                if proposed["check_in"] is None:
                    raise ValidationError(f"{line.attendance_date}: a new attendance row needs a check-in time.")
                if proposed == current:
                    raise ValidationError(f"{line.attendance_date}: requested values already match attendance.")
                line.snapshot_captured = True
                line.had_attendance = attendance is not None
                line.original_check_in = current["check_in"]
                line.original_check_out = current["check_out"]
                line.original_check_in_at = current["check_in_at"]
                line.original_check_out_at = current["check_out_at"]
                line.original_from_raw_attendance = current["from_raw_attendance"]
                line.original_status = current["status"] or ""
                line.updated_at = snapshot_at
                audit_lines.append({
                    "attendance_date": line.attendance_date.isoformat(),
                    "before": _audit_values(current),
                    "requested": _audit_values(proposed),
                })
            AttendanceChangeRequestLine.objects.bulk_update(lines, update_fields, batch_size=100)
            primary = next(
                (line for line in lines if line.attendance_date == change_request.attendance_date),
                lines[0],
            )
            change_request.snapshot_captured = True
            change_request.had_attendance = primary.had_attendance
            change_request.original_check_in = primary.original_check_in
            change_request.original_check_out = primary.original_check_out
            change_request.original_check_in_at = primary.original_check_in_at
            change_request.original_check_out_at = primary.original_check_out_at
            change_request.original_from_raw_attendance = primary.original_from_raw_attendance
            change_request.original_status = primary.original_status
            change_request._workflow_audit_details = {
                "employee_id": change_request.employee_id,
                "date_start": change_request.attendance_date.isoformat(),
                "date_end": end_date.isoformat(),
                "line_count": len(lines),
                "lines": audit_lines,
                **(
                    {"before": audit_lines[0]["before"], "requested": audit_lines[0]["requested"]}
                    if len(audit_lines) == 1 else {}
                ),
            }
        else:
            if not lines or any(not line.snapshot_captured for line in lines):
                raise ValidationError("This request has no complete attendance snapshots. Create a new request.")
            dates = [line.attendance_date for line in lines]
            attendances = {
                attendance.attendance_date: attendance
                for attendance in Attendance.objects.select_for_update().filter(
                    employee_id=change_request.employee_id,
                    attendance_date__in=dates,
                )
            }
            existing_updates = []
            new_rows = []
            audit_lines = []
            applied_at = timezone.now()
            for line in lines:
                attendance = attendances.get(line.attendance_date)
                current = _attendance_values(attendance)
                expected = {
                    "check_in": line.original_check_in,
                    "check_out": line.original_check_out,
                    "check_in_at": line.original_check_in_at,
                    "check_out_at": line.original_check_out_at,
                    "from_raw_attendance": line.original_from_raw_attendance,
                    "status": line.original_status or None,
                }
                if (attendance is not None) != line.had_attendance or current != expected:
                    raise ValidationError(
                        f"{line.attendance_date}: attendance changed after submission. Create a new request."
                    )
                proposed = _proposed_values(line, current, employee)
                if attendance is None:
                    new_rows.append(Attendance(
                        employee_id=change_request.employee_id,
                        attendance_date=line.attendance_date,
                        check_in=proposed["check_in"],
                        check_out=proposed["check_out"],
                        status=proposed["status"],
                        note=f"Approved correction #{change_request.pk}",
                    ))
                else:
                    attendance.check_in = proposed["check_in"]
                    attendance.check_out = proposed["check_out"]
                    attendance.check_in_at = proposed["check_in_at"]
                    attendance.check_out_at = proposed["check_out_at"]
                    attendance.status = proposed["status"]
                    attendance.updated_at = applied_at
                    existing_updates.append(attendance)
                audit_lines.append({
                    "attendance_date": line.attendance_date.isoformat(),
                    "before": _audit_values(current),
                    "after": _audit_values(proposed),
                })
            if new_rows:
                Attendance.objects.bulk_create(new_rows, batch_size=100)
            if existing_updates:
                Attendance.objects.bulk_update(
                    existing_updates,
                    ["check_in", "check_out", "check_in_at", "check_out_at", "status", "updated_at"],
                    batch_size=100,
                )
            applied = {
                attendance.attendance_date: attendance
                for attendance in Attendance.objects.filter(
                    employee_id=change_request.employee_id,
                    attendance_date__in=dates,
                )
            }
            assignments = list(
                ScheduleAssignment.objects.filter(
                    employee_id=change_request.employee_id,
                    active=True,
                    date_start__lte=max(dates),
                )
                .filter(Q(date_end__isnull=True) | Q(date_end__gte=min(dates)))
                .order_by("date_start", "pk")[:65]
            )
            if len(assignments) > 64:
                raise ValidationError("Too many legacy schedule assignments overlap this correction range.")
            for attendance_date, attendance in applied.items():
                if any(
                    assignment.date_start <= attendance_date
                    and (assignment.date_end is None or assignment.date_end >= attendance_date)
                    for assignment in assignments
                ):
                    recalculate_attendance(attendance.pk)
            change_request._workflow_audit_details = {
                "employee_id": change_request.employee_id,
                "date_start": min(dates).isoformat(),
                "date_end": max(dates).isoformat(),
                "line_count": len(lines),
                "lines": audit_lines,
                **(
                    {"before": audit_lines[0]["before"], "after": audit_lines[0]["after"]}
                    if len(audit_lines) == 1 else {}
                ),
            }

    change_request.status = transition[1]
    update_fields = ["status", "updated_at"]
    if action == "submit":
        update_fields.extend([
            "snapshot_captured", "had_attendance", "original_check_in", "original_check_out",
            "original_check_in_at", "original_check_out_at", "original_from_raw_attendance", "original_status",
        ])
    if action in {"approve", "reject"}:
        change_request.approver = actor
        update_fields.append("approver")
    change_request.save(update_fields=update_fields)
    return change_request
