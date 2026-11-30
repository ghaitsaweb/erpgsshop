"""HMX-compatible onboarding/offboarding lifecycle and checklist execution."""

from datetime import datetime

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from modules.organization.context import access_scope

from .access import FULL_HR_GROUPS
from .models import (
    EmployeeChecklist,
    EmployeeLifecycleActivity,
    EmployeeLifecycleTask,
    EmployeeOffboarding,
    EmployeeOnboarding,
    LifecycleStatus,
)


MAX_TASK_ATTACHMENT_BYTES = 10 * 1024 * 1024


def _process_spec(process):
    if isinstance(process, EmployeeOnboarding):
        return "onboarding", EmployeeChecklist.Lifecycle.ONBOARDING
    if isinstance(process, EmployeeOffboarding):
        return "offboarding", EmployeeChecklist.Lifecycle.OFFBOARDING
    raise ValidationError("The record is not an employee lifecycle process.")


def _authorize(process, actor):
    if actor.is_superuser:
        return
    if not actor.groups.filter(name__in=FULL_HR_GROUPS).exists():
        raise ValidationError("Only an HR manager can operate employee lifecycle checklists.")
    if process.employee.company_id not in access_scope(actor)[0]:
        raise ValidationError("The employee is outside your company scope.")


def _task_totals(process, relation_field):
    return EmployeeLifecycleTask.objects.filter(**{relation_field: process}).order_by().aggregate(
        total=Count("pk"), completed=Count("pk", filter=Q(status=EmployeeLifecycleTask.Status.COMPLETED))
    )


def _record_activity(process, actor, description):
    relation_field, _lifecycle = _process_spec(process)
    EmployeeLifecycleActivity.objects.create(
        **{relation_field: process},
        actor=actor,
        component="checklist",
        description=description,
    )


def _send_lifecycle_email(process, event):
    recipients = {
        email
        for email in (
            process.employee.email,
            process.employee.supervisor.email if process.employee.supervisor_id else "",
        )
        if email
    }
    if isinstance(process, EmployeeOffboarding) and event == "started":
        recipients.update(
            process.checklist_tasks.exclude(responsible_user__email="")
            .exclude(responsible_user__email__isnull=True)
            .values_list("responsible_user__email", flat=True)
        )
    if not recipients:
        return
    lifecycle_label = "Onboarding" if isinstance(process, EmployeeOnboarding) else "Offboarding"
    process_end = process.end_date if isinstance(process, EmployeeOnboarding) else process.last_working_date
    try:
        send_mail(
            f"{lifecycle_label} {event}: {process.employee.name}",
            (
                f"{lifecycle_label} for {process.employee.name} has {event}. "
                f"Period: {process.start_date} to {process_end}."
            ),
            settings.DEFAULT_FROM_EMAIL,
            sorted(recipients),
            fail_silently=False,
        )
    except Exception:
        # HMX keeps a missing/broken SMTP service from blocking the transition.
        return


def _validate_weightage(process):
    if process.total_weightage != 100:
        raise ValidationError("The total weightage for Scoring Progress must be 100.")


def _update_progress(process, relation_field, actor, *, auto_complete=True):
    totals = _task_totals(process, relation_field)
    if not totals["total"]:
        raise ValidationError("The checklist has no tasks.")
    process.progress = totals["completed"] * 100 // totals["total"]
    update_fields = ["progress", "updated_at"]
    completed = (
        auto_complete
        and process.status in {LifecycleStatus.CONFIRM, LifecycleStatus.OVERDUE}
        and totals["completed"] == totals["total"]
    )
    if completed:
        process.status = LifecycleStatus.COMPLETED
        update_fields.append("status")
    process.save(update_fields=update_fields)
    if completed:
        _record_activity(process, actor, "Completed employee lifecycle process")
        _send_lifecycle_email(process, "completed")
    return totals


@transaction.atomic
def transition_lifecycle_process(record, action, actor, *, confirm_early=None):
    relation_field, _lifecycle = _process_spec(record)
    process = (
        record.__class__.objects.select_for_update(of=("self",))
        .select_related("employee", "employee__supervisor", "checklist_template")
        .get(pk=record.pk)
    )
    _authorize(process, actor)
    previous_status = process.status
    if action == "submit":
        if process.status != LifecycleStatus.DRAFT:
            raise ValidationError("Only a draft process can be submitted.")
        _validate_weightage(process)
        if process.checklist_template_id is None:
            raise ValidationError("Select a checklist template before submitting this process.")
        process_end = process.end_date if isinstance(process, EmployeeOnboarding) else process.last_working_date
        if not process_end:
            raise ValidationError("Enter the lifecycle process end date before submitting.")
        existing = _task_totals(process, relation_field)
        if existing["total"] == 0:
            raise ValidationError("The selected checklist template has no active checklist lines.")
        if process.checklist_tasks.filter(responsible_user__isnull=True).exists():
            raise ValidationError("Every checklist task must have a responsible user.")
        active_duplicate = (
            process.__class__.objects.filter(
                employee_id=process.employee_id,
                status__in=[LifecycleStatus.SUBMITTED, LifecycleStatus.CONFIRM],
            )
            .exclude(pk=process.pk)
            .exists()
        )
        if active_duplicate:
            raise ValidationError("The employee already has an active lifecycle process.")
        process.status = LifecycleStatus.SUBMITTED
        process.progress = existing["completed"] * 100 // existing["total"]
        process.save(update_fields=["status", "progress", "updated_at"])
        _record_activity(process, actor, "Submitted employee lifecycle process")
    elif action == "run":
        if process.status != LifecycleStatus.SUBMITTED:
            raise ValidationError("Submit the process before running it.")
        _validate_weightage(process)
        if process.start_date > timezone.localdate() and str(confirm_early).lower() not in {
            "1", "true", "yes", "on",
        }:
            raise ValidationError(
                "Current date is earlier than start date. Confirm that this process should start now."
            )
        process.status = LifecycleStatus.CONFIRM
        process.save(update_fields=["status", "updated_at"])
        _record_activity(process, actor, "Started employee lifecycle process")
        _send_lifecycle_email(process, "started")
    elif action == "complete":
        allowed_statuses = (
            {LifecycleStatus.CONFIRM}
            if isinstance(process, EmployeeOnboarding)
            else {LifecycleStatus.CONFIRM, LifecycleStatus.OVERDUE}
        )
        if process.status not in allowed_statuses:
            raise ValidationError("Run the checklist before completing this process.")
        if isinstance(process, EmployeeOffboarding) and process.start_date > timezone.localdate():
            raise ValidationError("Offboarding process has not started yet.")
        process.status = LifecycleStatus.COMPLETED
        process.save(update_fields=["status", "updated_at"])
        _record_activity(process, actor, "Completed employee lifecycle process")
        _send_lifecycle_email(process, "completed")
    elif action == "cancel":
        if process.status not in {
            LifecycleStatus.SUBMITTED,
            LifecycleStatus.CONFIRM,
            LifecycleStatus.OVERDUE,
        }:
            raise ValidationError("Only a submitted or running process can be cancelled.")
        process.status = LifecycleStatus.CANCELLED
        process.save(update_fields=["status", "updated_at"])
        _record_activity(process, actor, "Cancelled employee lifecycle process")
    else:
        raise ValidationError("Unsupported lifecycle checklist action.")
    process._workflow_audit_details = {
        "task_total": _task_totals(process, relation_field)["total"],
        "previous_status": previous_status,
    }
    return process


def _locked_task_and_process(record):
    parent_ids = EmployeeLifecycleTask.objects.filter(pk=record.pk).values(
        "onboarding_id", "offboarding_id"
    ).get()
    relation_field = "onboarding" if parent_ids["onboarding_id"] else "offboarding"
    model = EmployeeOnboarding if relation_field == "onboarding" else EmployeeOffboarding
    process = (
        model.objects.select_for_update(of=("self",))
        .select_related("employee", "employee__supervisor")
        .get(pk=parent_ids[f"{relation_field}_id"])
    )
    task = (
        EmployeeLifecycleTask.objects.select_for_update(of=("self",))
        .select_related("template", "responsible_user")
        .get(pk=record.pk)
    )
    if getattr(task, f"{relation_field}_id") != process.pk:
        raise ValidationError("The checklist task changed while it was being updated.")
    return relation_field, process, task


@transaction.atomic
def confirm_lifecycle_task(record, actor, *, attachment=None):
    relation_field, process, task = _locked_task_and_process(record)
    if process.status not in {LifecycleStatus.CONFIRM, LifecycleStatus.OVERDUE}:
        raise ValidationError("The employee lifecycle process is not active.")
    if process.employee.user_id != actor.pk:
        raise ValidationError("Only the onboarding/offboarding employee can confirm this task.")
    if process.start_date > timezone.localdate():
        raise ValidationError("Cannot modify the checklist before the lifecycle process starts.")
    if task.status == EmployeeLifecycleTask.Status.COMPLETED:
        return task
    if task.status != EmployeeLifecycleTask.Status.NOT_COMPLETED:
        raise ValidationError("This task is already waiting for responsible-user review.")
    if task.template.company_id != process.employee.company_id:
        raise ValidationError("The employee company changed after the checklist was started.")
    first_open_id = (
        EmployeeLifecycleTask.objects.filter(**{relation_field: process})
        .exclude(status=EmployeeLifecycleTask.Status.COMPLETED)
        .order_by("sequence", "pk")
        .values_list("pk", flat=True)
        .first()
    )
    if first_open_id != task.pk:
        raise ValidationError("Please complete the previous checklist item first.")
    attachment_bytes = None
    if attachment:
        if attachment.size > MAX_TASK_ATTACHMENT_BYTES:
            raise ValidationError("Checklist attachments cannot exceed 10 MB.")
        attachment_bytes = attachment.read(MAX_TASK_ATTACHMENT_BYTES + 1)
        if len(attachment_bytes) > MAX_TASK_ATTACHMENT_BYTES:
            raise ValidationError("Checklist attachments cannot exceed 10 MB.")
        task.attachment_name = attachment.name[:255]
        task.attachment_content_type = (
            attachment.content_type or "application/octet-stream"
        )[:120]
        task.attachment_content = attachment_bytes
    if task.activity_type == EmployeeChecklist.ActivityType.UPLOAD_DOCUMENT and not (
        task.attachment_content or attachment_bytes
    ):
        raise ValidationError("Please upload the required document before confirming this task.")
    task.employee_confirmation = True
    task.status = EmployeeLifecycleTask.Status.WAITING_FOR_CONFIRMATION
    task.save(update_fields=[
        "attachment_name", "attachment_content_type", "attachment_content",
        "employee_confirmation", "status", "updated_at",
    ])
    _record_activity(process, actor, f"Waiting for Confirmation {task.name}")
    task._workflow_audit_details = {
        "process_id": process.pk,
        "attachment_name": task.attachment_name,
    }
    return task


@transaction.atomic
def review_lifecycle_task(record, actor, *, approve, reason=""):
    relation_field, process, task = _locked_task_and_process(record)
    if process.status not in {LifecycleStatus.CONFIRM, LifecycleStatus.OVERDUE}:
        raise ValidationError("The employee lifecycle process is not active.")
    if task.responsible_user_id != actor.pk:
        raise ValidationError("This task can only be reviewed by its responsible user.")
    if task.status != EmployeeLifecycleTask.Status.WAITING_FOR_CONFIRMATION:
        raise ValidationError("The employee must confirm this task before it can be reviewed.")
    if process.start_date > timezone.localdate():
        raise ValidationError("Cannot modify the checklist before the lifecycle process starts.")
    if approve:
        task.status = EmployeeLifecycleTask.Status.COMPLETED
        task.completed_by = actor
        task.completed_at = timezone.now()
        activity = f"Completed {task.name}"
    else:
        if isinstance(process, EmployeeOffboarding) and not str(reason).strip():
            raise ValidationError("Feedback / Notes is required when rejecting an offboarding task.")
        task.status = EmployeeLifecycleTask.Status.NOT_COMPLETED
        task.employee_confirmation = False
        task.completed_by = None
        task.completed_at = None
        activity = f"Not Completed {task.name}"
    task.feedback = str(reason or "").strip()
    task.save(update_fields=[
        "status", "employee_confirmation", "feedback", "completed_by", "completed_at", "updated_at",
    ])
    _record_activity(process, actor, activity)
    _update_progress(process, relation_field, actor, auto_complete=approve)
    task._workflow_audit_details = {
        "process_id": process.pk,
        "approved": approve,
        "progress": process.progress,
    }
    return task


@transaction.atomic
def update_lifecycle_task_deadline(record, actor, *, deadline=None):
    _relation_field, process, task = _locked_task_and_process(record)
    _authorize(process, actor)
    if task.status == EmployeeLifecycleTask.Status.COMPLETED:
        raise ValidationError("A completed checklist deadline cannot be changed.")
    try:
        parsed_deadline = datetime.strptime(str(deadline), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise ValidationError("Enter a valid checklist deadline.")
    process_end = process.end_date if isinstance(process, EmployeeOnboarding) else process.last_working_date
    if not process_end or not (process.start_date <= parsed_deadline <= process_end):
        raise ValidationError("Deadline must be between the process start and end dates.")
    task.deadline = parsed_deadline
    task.save(update_fields=["deadline", "updated_at"])
    _record_activity(process, actor, f"Updated deadline for {task.name}")
    return task


def complete_lifecycle_task(record, actor, *, evidence_document_id=None):
    """Compatibility wrapper; HMX requires employee confirmation before PIC approval."""
    return review_lifecycle_task(record, actor, approve=True)


def _mark_model_overdue(model, end_field, *, today, batch_size):
    ids = list(
        model.objects.filter(
            status=LifecycleStatus.CONFIRM,
            **{f"{end_field}__lt": today},
        )
        .order_by("pk")
        .values_list("pk", flat=True)[:batch_size]
    )
    if not ids:
        return 0
    return model.objects.filter(
        pk__in=ids,
        status=LifecycleStatus.CONFIRM,
    ).update(status=LifecycleStatus.OVERDUE, updated_at=timezone.now())


def mark_overdue_lifecycle_processes(*, today=None, batch_size=500):
    today = today or timezone.localdate()
    onboarding_count = _mark_model_overdue(
        EmployeeOnboarding,
        "end_date",
        today=today,
        batch_size=batch_size,
    )
    offboarding_count = _mark_model_overdue(
        EmployeeOffboarding,
        "last_working_date",
        today=today,
        batch_size=batch_size,
    )
    return onboarding_count + offboarding_count
