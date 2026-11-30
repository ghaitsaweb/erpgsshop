"""Transactional lifecycle for HMX-compatible employee disciplinary cases."""

from calendar import monthrange
from datetime import date
import re

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import (
    EmployeeDisciplinary,
    EmployeeDisciplinaryHistory,
    EmployeeDisciplinarySequence,
    HRWorkflowAudit,
)


DISCIPLINARY_BATCH_SIZE = 500
DISCIPLINARY_MAX_BATCHES = 20


def add_calendar_months(value, months):
    """Return the same day after ``months``, clamped to the target month."""
    month_index = value.month - 1 + int(months)
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    return date(year, month, min(value.day, monthrange(year, month)[1]))


@transaction.atomic
def allocate_disciplinary_reference(company_id, incident_date=None):
    if not company_id:
        raise ValidationError("A company is required before allocating a disciplinary number.")
    incident_date = incident_date or timezone.localdate()
    sequence, _created = EmployeeDisciplinarySequence.objects.select_for_update().get_or_create(
        company_id=company_id,
        year=incident_date.year,
        defaults={"next_number": 1},
    )
    value = sequence.next_number
    sequence.next_number = value + 1
    sequence.save(update_fields=["next_number", "updated_at"])
    return f"EMD/{sequence.company.code.upper()}/{incident_date.year}/{value:05d}"


def _audit(case, actor, action, previous_status, details=None):
    HRWorkflowAudit.objects.create(
        company_id=case.company_id,
        entity="employee-disciplinary",
        record_id=case.pk,
        action=action,
        previous_status=previous_status,
        new_status=case.status,
        actor=actor,
        details=details or {},
    )


def _history(case, actor=None):
    if not case.stage_id:
        return None
    return EmployeeDisciplinaryHistory.objects.create(
        disciplinary=case,
        employee_id=case.employee_id,
        stage_id=case.stage_id,
        incident_date=case.incident_date,
        expiry_date=case.expiry_date,
        violation=case.violation,
        status=case.status,
        actor=actor,
    )


def _notification_requested(case):
    return bool(case.send_email_notification or (case.stage_id and case.stage.send_email))


def _queue_notification(case, event):
    if not _notification_requested(case):
        return
    case_id = case.pk

    def enqueue():
        from .tasks import send_disciplinary_notification_task

        send_disciplinary_notification_task.delay(case_id, event)

    transaction.on_commit(enqueue)


@transaction.atomic
def confirm_disciplinary_case(case, actor):
    """Confirm one draft, enforce escalation, and supersede lower active stages."""
    locked = (
        EmployeeDisciplinary.objects.select_for_update(of=("self",))
        .select_related("company", "employee", "stage")
        .get(pk=case.pk)
    )
    if locked.status != EmployeeDisciplinary.Status.DRAFT:
        raise ValidationError("Only a Draft disciplinary case can be confirmed.")
    if not locked.stage_id:
        raise ValidationError("Select a disciplinary stage before confirming the case.")
    if not locked.stage.active:
        raise ValidationError("Select an active disciplinary stage.")
    locked.full_clean(exclude={"reference"})

    ongoing = list(
        EmployeeDisciplinary.objects.select_for_update(of=("self",))
        .filter(
            company_id=locked.company_id,
            employee_id=locked.employee_id,
            status=EmployeeDisciplinary.Status.CONFIRMED,
        )
        .exclude(pk=locked.pk)
        .select_related("stage")
        .order_by("-stage__sequence", "-pk")
        .iterator(chunk_size=200)
    )
    highest = next((item for item in ongoing if item.stage_id), None)
    if highest and locked.stage.sequence <= highest.stage.sequence:
        raise ValidationError(
            f"Stage must be higher than the current On Going stage (Level {highest.stage.sequence})."
        )

    if not locked.reference:
        locked.reference = allocate_disciplinary_reference(locked.company_id, locked.incident_date)
    locked.expiry_date = add_calendar_months(locked.incident_date, locked.stage.validity_months)
    previous_status = locked.status
    locked.status = EmployeeDisciplinary.Status.CONFIRMED
    locked.expiry_notified = False
    locked.full_clean()
    locked.save(
        update_fields=["reference", "expiry_date", "status", "expiry_notified", "updated_at"]
    )

    superseded = []
    for prior in ongoing:
        if not prior.stage_id or prior.stage.sequence >= locked.stage.sequence:
            continue
        prior_status = prior.status
        prior.status = EmployeeDisciplinary.Status.SUPERSEDED
        prior.superseded_by = locked
        prior.save(update_fields=["status", "superseded_by", "updated_at"])
        _history(prior, actor)
        _audit(
            prior,
            actor,
            "supersede",
            prior_status,
            {"superseded_by_id": locked.pk},
        )
        superseded.append(prior.pk)

    _history(locked, actor)
    _audit(
        locked,
        actor,
        "confirm",
        previous_status,
        {"stage_level": locked.stage.sequence, "superseded_case_ids": superseded},
    )
    _queue_notification(locked, "confirmed")
    return locked


@transaction.atomic
def cancel_disciplinary_case(case, actor, reason):
    """Cancel an ongoing case and restore the cases directly superseded by it."""
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError("Enter a cancellation reason.")
    locked = (
        EmployeeDisciplinary.objects.select_for_update(of=("self",))
        .select_related("company", "employee", "stage")
        .get(pk=case.pk)
    )
    if locked.status != EmployeeDisciplinary.Status.CONFIRMED:
        raise ValidationError("Only an On Going disciplinary case can be cancelled.")

    previous_status = locked.status
    locked.status = EmployeeDisciplinary.Status.CANCELLED
    locked.cancel_reason = reason
    locked.cancelled_by = actor
    locked.cancelled_at = timezone.now()
    locked.save(
        update_fields=["status", "cancel_reason", "cancelled_by", "cancelled_at", "updated_at"]
    )

    restored = list(
        EmployeeDisciplinary.objects.select_for_update(of=("self",))
        .filter(
            company_id=locked.company_id,
            employee_id=locked.employee_id,
            superseded_by=locked,
            status=EmployeeDisciplinary.Status.SUPERSEDED,
        )
        .select_related("stage")
        .order_by("-stage__sequence", "-pk")
        .iterator(chunk_size=200)
    )
    today = timezone.localdate()
    restored_ids = []
    for prior in restored:
        prior_status = prior.status
        prior.status = (
            EmployeeDisciplinary.Status.CONFIRMED
            if prior.expiry_date and prior.expiry_date >= today
            else EmployeeDisciplinary.Status.EXPIRED
        )
        prior.superseded_by = None
        prior.expiry_notified = prior.status == EmployeeDisciplinary.Status.EXPIRED
        prior.save(
            update_fields=["status", "superseded_by", "expiry_notified", "updated_at"]
        )
        _history(prior, actor)
        _audit(
            prior,
            actor,
            "restore-after-cancel",
            prior_status,
            {"cancelled_case_id": locked.pk},
        )
        restored_ids.append(prior.pk)

    _history(locked, actor)
    _audit(
        locked,
        actor,
        "cancel",
        previous_status,
        {"reason": reason, "restored_case_ids": restored_ids},
    )
    _queue_notification(locked, "cancelled")
    return locked


def expire_disciplinary_cases(*, today=None, batch_size=DISCIPLINARY_BATCH_SIZE, max_batches=DISCIPLINARY_MAX_BATCHES):
    """Expire due cases in bounded batches and retain immutable history."""
    today = today or timezone.localdate()
    touched = 0
    for _batch in range(max_batches):
        with transaction.atomic():
            # scale-guard: allow SG001 — bounded by max_batches and the explicit batch_size slice.
            due = list(
                EmployeeDisciplinary.objects.select_for_update(of=("self",))
                .filter(
                    status=EmployeeDisciplinary.Status.CONFIRMED,
                    expiry_date__isnull=False,
                    expiry_date__lte=today,
                )
                .select_related("stage")
                .order_by("pk")[:batch_size]
            )
            if not due:
                break
            case_ids = [case.pk for case in due]
            # scale-guard: allow SG003 — one bulk update per bounded expiry batch; query-growth tested at 2 vs 12 cases.
            EmployeeDisciplinary.objects.filter(pk__in=case_ids).update(
                status=EmployeeDisciplinary.Status.EXPIRED,
                expiry_notified=True,
                updated_at=timezone.now(),
            )
            EmployeeDisciplinaryHistory.objects.bulk_create(
                [
                    EmployeeDisciplinaryHistory(
                        disciplinary_id=case.pk,
                        employee_id=case.employee_id,
                        stage_id=case.stage_id,
                        incident_date=case.incident_date,
                        expiry_date=case.expiry_date,
                        violation=case.violation,
                        status=EmployeeDisciplinary.Status.EXPIRED,
                    )
                    for case in due
                    if case.stage_id
                ],
                batch_size=batch_size,
            )
            for case in due:
                case.status = EmployeeDisciplinary.Status.EXPIRED
                case.expiry_notified = True
                _queue_notification(case, "expired")
            touched += len(due)
        if len(due) < batch_size:
            break
    return touched


_PLACEHOLDER = re.compile(r"\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}")


def disciplinary_letter_context(case):
    employee = case.employee
    return {
        "case.reference": case.reference or "",
        "case.incident_date": case.incident_date,
        "case.expiry_date": case.expiry_date or "",
        "case.violation": case.violation,
        "case.status": case.get_status_display(),
        "employee.employee_id": employee.employee_id,
        "employee.name": employee.name,
        "employee.email": employee.email,
        "employee.department": employee.department_record or employee.department,
        "employee.position": employee.job_position or employee.position,
        "stage.code": case.stage.code if case.stage_id else "",
        "stage.name": case.stage.name if case.stage_id else "",
        "stage.level": case.stage.sequence if case.stage_id else "",
        "company.code": case.company.code,
        "company.name": case.company.name,
    }


def render_disciplinary_letter(case):
    """Render only the documented allow-list; unknown placeholders stay visible."""
    content = case.stage.letter_content if case.stage_id else ""
    if not content:
        content = (
            "[Disciplinary] {{case.reference}}\n---\n"
            "Dear {{employee.name}},\n\n"
            "This notice records {{case.violation}} at disciplinary stage {{stage.name}}. "
            "It remains valid until {{case.expiry_date}}."
        )
    values = disciplinary_letter_context(case)

    def replace(match):
        key = match.group(1)
        return str(values[key]) if key in values else match.group(0)

    rendered = _PLACEHOLDER.sub(replace, content)
    if "---" in rendered:
        subject, body = rendered.split("---", 1)
        return subject.strip(), body.strip()
    return f"[Disciplinary] {case.reference or ''}".strip(), rendered.strip()
