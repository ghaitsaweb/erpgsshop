from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import OuterRef, Subquery
from django.utils import timezone

from core.models import Company

from .models import (
    EmployeeIndonesiaTaxProfile,
    PTKPChangeStatus,
    PTKPChangeStatusSequence,
)


PTKP_CHANGE_BATCH_SIZE = 500


@transaction.atomic
def allocate_ptkp_change_reference(company_id, reference_date=None):
    if not company_id:
        raise ValidationError("A company is required before allocating a PTKP Change Status reference.")
    reference_date = reference_date or timezone.localdate()
    sequence, _created = PTKPChangeStatusSequence.objects.select_for_update().get_or_create(
        company_id=company_id,
        year=reference_date.year,
        month=reference_date.month,
        defaults={"next_number": 1},
    )
    number = sequence.next_number
    sequence.next_number = number + 1
    sequence.save(update_fields=["next_number", "updated_at"])
    company_code = Company.objects.only("code").get(pk=company_id).code
    return f"PCS/{company_code}/{reference_date:%y/%m}/{number:03d}"


def _set_status(change, *, expected, target, rejection_reason=""):
    now = timezone.now()
    updated = PTKPChangeStatus.objects.filter(pk=change.pk, status=expected).update(
        status=target,
        rejection_reason=rejection_reason,
        updated_at=now,
    )
    if not updated:
        raise ValidationError("PTKP Change Status changed while this action was running.")
    change.status = target
    change.rejection_reason = rejection_reason
    change.updated_at = now
    return change


def submit_ptkp_change(change, actor):
    del actor
    if change.status != PTKPChangeStatus.Status.DRAFT:
        raise ValidationError("Confirm is only allowed while PTKP Change Status is Draft.")
    return _set_status(
        change,
        expected=PTKPChangeStatus.Status.DRAFT,
        target=PTKPChangeStatus.Status.TO_APPROVE,
    )


def apply_ptkp_change_lifecycle(change, action, actor, reason=""):
    del change, action, actor, reason
    raise ValidationError("This PTKP Change Status lifecycle action is not supported.")


def apply_ptkp_change_result(change, action, actor, reason=""):
    del actor
    if change.status != PTKPChangeStatus.Status.TO_APPROVE:
        raise ValidationError("Approve or Reject is only allowed in To Approve status.")
    if action == "approve":
        return _set_status(
            change,
            expected=PTKPChangeStatus.Status.TO_APPROVE,
            target=PTKPChangeStatus.Status.WAITING_UPDATE,
        )
    if action == "reject":
        return _set_status(
            change,
            expected=PTKPChangeStatus.Status.TO_APPROVE,
            target=PTKPChangeStatus.Status.REJECTED,
            rejection_reason=(reason or "").strip(),
        )
    raise ValidationError("Unsupported PTKP Change Status approval result.")


@transaction.atomic
def apply_due_ptkp_changes(*, today=None, batch_size=PTKP_CHANGE_BATCH_SIZE):
    today = today or timezone.localdate()
    if not 1 <= batch_size <= PTKP_CHANGE_BATCH_SIZE:
        raise ValueError(f"batch_size must be between 1 and {PTKP_CHANGE_BATCH_SIZE}.")

    due = list(
        PTKPChangeStatus.objects.select_for_update(skip_locked=True)
        .filter(
            status=PTKPChangeStatus.Status.WAITING_UPDATE,
            hr_year__date_start__lte=today,
        )
        .order_by("pk")[:batch_size]
    )
    if not due:
        return {"updated": 0, "has_more": False}

    change_ids = [change.pk for change in due]
    employee_ids = {change.employee_id for change in due}
    latest_ptkp = (
        PTKPChangeStatus.objects.filter(
            employee_id=OuterRef("employee_id"),
            status__in=(
                PTKPChangeStatus.Status.WAITING_UPDATE,
                PTKPChangeStatus.Status.UPDATED,
            ),
            hr_year__date_start__lte=today,
        )
        .order_by("-hr_year__date_start", "-pk")
        .values("new_ptkp_id")[:1]
    )
    updated_profiles = EmployeeIndonesiaTaxProfile.objects.filter(
        employee_id__in=employee_ids
    ).update(
        ptkp_id=Subquery(latest_ptkp),
        updated_at=timezone.now(),
    )
    if updated_profiles != len(employee_ids):
        raise ValidationError("Every due PTKP change must resolve to one Indonesia Tax Information profile.")

    now = timezone.now()
    updated = PTKPChangeStatus.objects.filter(
        pk__in=change_ids,
        status=PTKPChangeStatus.Status.WAITING_UPDATE,
    ).update(status=PTKPChangeStatus.Status.UPDATED, updated_at=now)
    if updated != len(change_ids):
        raise ValidationError("A due PTKP Change Status changed while the batch was running.")
    has_more = PTKPChangeStatus.objects.filter(
        status=PTKPChangeStatus.Status.WAITING_UPDATE,
        hr_year__date_start__lte=today,
    ).exists()
    return {"updated": updated, "has_more": has_more}
