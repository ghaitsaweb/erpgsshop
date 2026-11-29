"""Raw-punch workflow adapter for the module-owned attendance engine."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .attendance_engine import process_raw_event
from .models import RawAttendance


def process_raw_attendance(raw, *, expected_company_id=None):
    """Process or recompute one raw event's logical workday idempotently."""
    if raw.approval_status != RawAttendance.ApprovalStatus.APPROVED:
        raise ValidationError("Only approved raw attendance can be processed.")
    try:
        attendance, proposal, raw_ids = process_raw_event(
            raw.pk,
            expected_company_id=expected_company_id,
        )
    except ValidationError as exc:
        error_message = "; ".join(exc.messages)
        transaction.on_commit(
            lambda: RawAttendance.objects.filter(pk=raw.pk).update(
                processing_error=error_message,
                updated_at=timezone.now(),
            )
        )
        raise
    raw.processed = True
    raw.processing_error = ""
    raw._workflow_audit_details = {
        "employee_id": raw.employee_id,
        "attendance_date": proposal.work_date.isoformat(),
        "attendance_id": attendance.pk,
        "raw_ids": raw_ids,
        "check_in_at": proposal.check_in_at.isoformat() if proposal.check_in_at else None,
        "check_out_at": proposal.check_out_at.isoformat() if proposal.check_out_at else None,
        "break_minutes": proposal.break_minutes,
        "worked_minutes": proposal.worked_minutes,
        "late_minutes": proposal.late_minutes,
        "overtime_minutes": proposal.overtime_minutes,
    }
    return attendance


@transaction.atomic
def transition_raw_attendance(raw, action, actor, *, reason=""):
    """Approve/reject a raw punch or calculate its logical workday."""
    raw = RawAttendance.objects.select_for_update().select_related("employee").get(pk=raw.pk)
    if action == "process":
        if raw.processed:
            raise ValidationError("This raw punch has already been processed.")
        process_raw_attendance(raw, expected_company_id=raw.employee.company_id)
        raw.refresh_from_db(fields=["processed", "processing_error", "updated_at"])
        return raw
    if action not in {"approve-punch", "reject-punch"}:
        raise ValidationError("Unsupported raw attendance action.")
    if raw.approval_status != RawAttendance.ApprovalStatus.PENDING:
        raise ValidationError("Only a pending raw punch can be reviewed.")

    normalized_reason = (reason or "").strip()
    if action == "reject-punch" and not normalized_reason:
        raise ValidationError("Enter a rejection reason.")
    raw.approval_status = (
        RawAttendance.ApprovalStatus.APPROVED
        if action == "approve-punch"
        else RawAttendance.ApprovalStatus.REJECTED
    )
    raw.approval_by = actor
    raw.approval_at = timezone.now()
    raw.rejection_reason = normalized_reason if action == "reject-punch" else ""
    raw.processing_error = ""
    raw.save(update_fields=[
        "approval_status", "approval_by", "approval_at", "rejection_reason",
        "processing_error", "updated_at",
    ])
    raw._workflow_audit_details = {
        "employee_id": raw.employee_id,
        "approval_status": raw.approval_status,
        "reason": normalized_reason,
    }
    return raw
