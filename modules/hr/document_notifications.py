"""Bounded, idempotent employee-document expiry notification outbox."""

from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import send_mail, send_mass_mail
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from .models import Employee, EmployeeDocument, EmployeeDocumentNotification


MAX_NOTIFICATION_BATCH = 500
MAX_SPECIFIC_RECIPIENTS = 5_000


def _recipient_rows(document, specific_recipients):
    recipients = set()
    document_type = document.document_type
    if document_type.notify_employee and document.employee.email:
        recipients.add((
            EmployeeDocumentNotification.RecipientRole.EMPLOYEE,
            document.employee.email.strip().lower(),
        ))
    supervisor = document.employee.supervisor
    if document_type.notify_manager and supervisor and supervisor.email:
        recipients.add((
            EmployeeDocumentNotification.RecipientRole.MANAGER,
            supervisor.email.strip().lower(),
        ))
    recipients.update(
        (
            EmployeeDocumentNotification.RecipientRole.DELEGATE,
            email.strip().lower(),
        )
        for email in specific_recipients.get(document.document_type_id, ())
        if email
    )
    return sorted(recipients)


@transaction.atomic
def queue_document_expiry_notifications(*, today=None, after_id=0, batch_size=200):
    if not 1 <= batch_size <= MAX_NOTIFICATION_BATCH:
        raise ValueError(f"batch_size must be between 1 and {MAX_NOTIFICATION_BATCH}")
    today = today or timezone.localdate()
    documents = list(
        EmployeeDocument.objects.select_for_update(of=("self",))
        .filter(
            pk__gt=after_id,
            active=True,
            status=EmployeeDocument.Status.ACTIVE,
            expiry_date__gte=today,
            expiry_window_start__lte=today,
            document_type__has_expiry=True,
            document_type__active=True,
        )
        .filter(Q(next_notification_date__isnull=True) | Q(next_notification_date__lte=today))
        .exclude(document_type__notify_frequency="")
        .select_related("company", "employee__supervisor", "document_type")
        .order_by("pk")[:batch_size]
    )
    if not documents:
        return {"created": 0, "next_cursor": after_id, "complete": True}
    type_ids = {document.document_type_id for document in documents}
    specific_rows = list(
        Employee.objects.filter(document_notification_types__pk__in=type_ids)
        .exclude(email="")
        .order_by("document_notification_types__pk", "pk")
        .values_list("document_notification_types__pk", "email")[: MAX_SPECIFIC_RECIPIENTS + 1]
    )
    if len(specific_rows) > MAX_SPECIFIC_RECIPIENTS:
        raise ValueError(
            f"A reminder batch may resolve at most {MAX_SPECIFIC_RECIPIENTS} specific recipients."
        )
    specific_recipients = {}
    for document_type_id, email in specific_rows:
        specific_recipients.setdefault(document_type_id, []).append(email)
    rows = [
        EmployeeDocumentNotification(
            document=document,
            recipient_role=role,
            recipient_email=email,
            scheduled_for=today,
        )
        for document in documents
        for role, email in _recipient_rows(document, specific_recipients)
    ]
    before = EmployeeDocumentNotification.objects.filter(
        scheduled_for=today,
        document_id__in=[document.pk for document in documents],
    ).count()
    EmployeeDocumentNotification.objects.bulk_create(rows, ignore_conflicts=True, batch_size=500)
    after = EmployeeDocumentNotification.objects.filter(
        scheduled_for=today,
        document_id__in=[document.pk for document in documents],
    ).count()
    return {
        "created": max(0, after - before),
        "next_cursor": documents[-1].pk,
        "complete": len(documents) < batch_size,
    }


def _message(notification):
    document = notification.document
    days = (document.expiry_date - notification.scheduled_for).days
    subject = f"Employee document expires in {days} day(s): {document.name}"
    body = (
        f"{document.employee.name}'s document {document.name} "
        f"({document.document_code}) expires on {document.expiry_date.isoformat()}."
    )
    return (subject, body, settings.DEFAULT_FROM_EMAIL, [notification.recipient_email])


def dispatch_document_expiry_notifications(*, today=None, batch_size=200):
    if not 1 <= batch_size <= MAX_NOTIFICATION_BATCH:
        raise ValueError(f"batch_size must be between 1 and {MAX_NOTIFICATION_BATCH}")
    today = today or timezone.localdate()
    with transaction.atomic():
        rows = list(
            EmployeeDocumentNotification.objects.select_for_update(skip_locked=True)
            .filter(status=EmployeeDocumentNotification.Status.QUEUED, scheduled_for__lte=today)
            .select_related("document__employee", "document__document_type")
            .order_by("scheduled_for", "pk")[:batch_size]
        )
        if not rows:
            return 0
        row_ids = [row.pk for row in rows]
        EmployeeDocumentNotification.objects.filter(pk__in=row_ids).update(
            status=EmployeeDocumentNotification.Status.PROCESSING,
            attempts=models.F("attempts") + 1,
            last_error="",
            updated_at=timezone.now(),
        )
    try:
        sent_count = send_mass_mail([_message(row) for row in rows], fail_silently=False)
        if sent_count != len(rows):
            raise RuntimeError("The email backend did not confirm every document reminder.")
    except Exception as exc:
        EmployeeDocumentNotification.objects.filter(pk__in=row_ids).update(
            status=EmployeeDocumentNotification.Status.FAILED,
            last_error=str(exc),
            updated_at=timezone.now(),
        )
        raise

    sent_at = timezone.now()
    with transaction.atomic():
        EmployeeDocumentNotification.objects.filter(pk__in=row_ids).update(
            status=EmployeeDocumentNotification.Status.SENT,
            sent_at=sent_at,
            updated_at=sent_at,
        )
        documents = {
            row.document_id: row.document
            for row in rows
        }
        for document in documents.values():
            interval = 7 if document.document_type.notify_frequency == "weekly" else 30
            document.last_notification_date = today
            document.next_notification_date = today + timedelta(days=interval)
            document.updated_at = sent_at
        EmployeeDocument.objects.bulk_update(
            documents.values(),
            ["last_notification_date", "next_notification_date", "updated_at"],
            batch_size=500,
        )
    return len(rows)


def send_manual_document_expiry_reminder(record, actor=None):
    """Send the HMX card-level reminder while retaining an idempotent audit row."""
    today = timezone.localdate()
    with transaction.atomic():
        document = (
            EmployeeDocument.objects.select_for_update()
            .select_related("employee", "document_type")
            .get(pk=record.pk)
        )
        document._sync_parity_fields(today=today)
        if document.document_status != EmployeeDocument.DocumentStatus.EXPIRING:
            raise ValidationError("Reminders can only be sent for documents that are expiring soon.")
        email = (document.employee.email or "").strip().lower()
        if not email:
            raise ValidationError("The employee does not have an email address for reminders.")
        notification, _created = EmployeeDocumentNotification.objects.get_or_create(
            document=document,
            recipient_email=email,
            scheduled_for=today,
            defaults={"recipient_role": EmployeeDocumentNotification.RecipientRole.EMPLOYEE},
        )
        notification.status = EmployeeDocumentNotification.Status.PROCESSING
        notification.attempts += 1
        notification.last_error = ""
        notification.save(update_fields=["status", "attempts", "last_error", "updated_at"])
    try:
        sent = send_mail(*_message(notification), fail_silently=False)
        if sent != 1:
            raise RuntimeError("The email backend did not confirm the document reminder.")
    except Exception as exc:
        EmployeeDocumentNotification.objects.filter(pk=notification.pk).update(
            status=EmployeeDocumentNotification.Status.FAILED,
            last_error=str(exc),
            updated_at=timezone.now(),
        )
        raise
    sent_at = timezone.now()
    interval = 7 if document.document_type.notify_frequency == "weekly" else (
        30 if document.document_type.notify_frequency == "monthly" else 0
    )
    EmployeeDocumentNotification.objects.filter(pk=notification.pk).update(
        status=EmployeeDocumentNotification.Status.SENT,
        sent_at=sent_at,
        updated_at=sent_at,
    )
    EmployeeDocument.objects.filter(pk=document.pk).update(
        last_notification_date=today,
        next_notification_date=today + timedelta(days=interval) if interval else None,
        updated_at=sent_at,
    )
    document.last_notification_date = today
    document.next_notification_date = today + timedelta(days=interval) if interval else None
    return document
