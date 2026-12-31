"""Additional allocation request transitions for the shared Leave Allocation model."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from core.models import Employee

from .leave_requests import _duration_by_year
from .models import (
    HRYear,
    ApprovalStatus,
    LeaveBucket,
    LeaveAllocationRequest,
    LeaveMovement,
    LeaveRequest,
)


def _requested_days(record):
    if record.request_type == LeaveAllocationRequest.RequestType.BY_OVERTIME:
        return Decimal("0")
    proxy = SimpleNamespace(
        employee_id=record.employee_id,
        employee=record.employee,
        leave_type_record=record.leave_type,
        start_date=record.start_date,
        end_date=record.end_date,
        portion=(LeaveRequest.Portion.HALF if record.half_day else LeaveRequest.Portion.FULL),
        urgent_leave=False,
        hour_from=None,
        hour_to=None,
    )
    return sum(_duration_by_year(proxy).values(), Decimal("0"))


def _validate_request(record):
    if not (record.reason or "").strip():
        raise ValidationError({"reason": "Reason is required before submitting."})
    if record.request_type == LeaveAllocationRequest.RequestType.BY_OVERTIME:
        return Decimal("0")
    if not record.leave_type_id:
        raise ValidationError({"leave_type": "Leave Type is required for a By Date request."})
    leave_type = record.leave_type
    if leave_type.company_id != record.employee.company_id or not leave_type.active:
        raise ValidationError({"leave_type": "Select an active Leave Type from the employee company."})
    if not leave_type.allow_additional_request_from_employee:
        raise ValidationError({"leave_type": "This Leave Type does not allow additional allocation requests."})
    if not LeaveBucket.objects.filter(
        employee_id=record.employee_id,
        leave_type_id=leave_type.pk,
        status__in=(LeaveBucket.Status.ACTIVE, LeaveBucket.Status.EXHAUSTED),
    ).exists():
        raise ValidationError({"leave_type": "This Leave Type is not eligible for this employee."})
    if not record.start_date or not record.end_date:
        raise ValidationError("Request start and end dates are required.")
    if record.end_date < record.start_date:
        raise ValidationError({"end_date": "Request end date cannot be before the start date."})
    days = _requested_days(record)
    if days <= 0:
        raise ValidationError({"start_date": "Requested duration must be greater than zero."})
    required_attachment = leave_type.requires_attachment and (
        leave_type.attachment_trigger != "exceed_n_days"
        or days > Decimal(leave_type.attachment_exceed_n_days)
    )
    if required_attachment and not record.attachment_content:
        raise ValidationError({"attachment": "Evidence is required for this Leave Type and duration."})
    if record.attachment_content and len(record.attachment_content) > leave_type.max_file_size_mb * 1024 * 1024:
        raise ValidationError({"attachment": "Evidence exceeds the Leave Type file-size limit."})
    return days


@transaction.atomic
def transition_leave_allocation_request(record, action, actor, *, decision_note=""):
    """Run a single allocation-request transition with exactly-once ledger credit."""
    Employee.objects.select_for_update().get(pk=record.employee_id)
    request = (
        LeaveAllocationRequest.objects.select_for_update()
        .select_related("employee", "leave_type")
        .get(pk=record.pk)
    )
    allowed = {
        "submit": {ApprovalStatus.DRAFT},
        "approve": {ApprovalStatus.SUBMITTED},
        "reject": {ApprovalStatus.SUBMITTED},
        "cancel": {ApprovalStatus.DRAFT, ApprovalStatus.SUBMITTED},
    }
    if action not in allowed or request.status not in allowed[action]:
        raise ValidationError("That allocation-request action is unavailable in the current status.")

    if action == "submit":
        if actor.pk != request.requested_by_id:
            raise ValidationError("Only the requester can submit this allocation request.")
        if not request.requested_by_id or actor.pk != request.requested_by_id:
            raise ValidationError("Only the requester can submit this allocation request.")
        if request.employee.status != Employee.Status.ACTIVE:
            raise ValidationError("Only active employees can request additional leave allocation.")
        request.days = _validate_request(request)
        request.status = ApprovalStatus.SUBMITTED
        request.submitted_at = timezone.now()
        request.save(update_fields=["days", "status", "submitted_at", "updated_at"])
        return request

    if action == "cancel":
        if actor.pk != request.requested_by_id:
            raise ValidationError("Only the user who created this allocation request can cancel it.")
        request.status = ApprovalStatus.CANCELLED
        request.decision_note = (decision_note or "").strip()
        request.save(update_fields=["status", "decision_note", "updated_at"])
        return request

    if action == "reject":
        request.status = ApprovalStatus.REJECTED
        request.approver = actor
        request.decided_at = timezone.now()
        request.decision_note = (decision_note or "").strip()
        request.save(update_fields=["status", "approver", "decided_at", "decision_note", "updated_at"])
        return request

    days = _validate_request(request)
    request.days = days
    if days > 0:
        today = timezone.localdate()
        period_end = HRYear.objects.filter(
            company_id=request.employee.company_id,
            date_start__lte=request.end_date,
            date_end__gte=request.end_date,
        ).values_list("date_end", flat=True).first()
        expiry_date = request.end_date or period_end or date(today.year, 12, 31)
        bucket = LeaveBucket.objects.create(
            employee_id=request.employee_id,
            leave_type_id=request.leave_type_id,
            allocation_request=request,
            year=(request.start_date or today).year,
            source=LeaveBucket.Source.ADDITIONAL_REQUEST,
            cycle_key=f"allocation-request-{request.pk}",
            original_days=days,
            consumed_days=Decimal("0"),
            forfeited_days=Decimal("0"),
            start_valid_date=request.start_date or today,
            expiry_date=expiry_date,
            status=LeaveBucket.Status.ACTIVE,
        )
        LeaveMovement.objects.create(
            employee_id=request.employee_id,
            leave_type_id=request.leave_type_id,
            allocation_request=request,
            movement_date=today,
            movement_type=LeaveMovement.MovementType.ALLOCATION,
            days=days,
            reference=request.reference,
            notes=(request.reason or "").strip(),
        )
    request.status = ApprovalStatus.APPROVED
    request.approver = actor
    request.decided_at = timezone.now()
    request.decision_note = (decision_note or "").strip()
    request.save(update_fields=["days", "status", "approver", "decided_at", "decision_note", "updated_at"])
    return request
