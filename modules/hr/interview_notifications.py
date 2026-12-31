"""Idempotent interview event and reminder outbox processing."""

from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from .models import RecruitmentInterview, RecruitmentInterviewNotification


REMINDER_HOURS = (24, 1)
DEFAULT_BATCH_SIZE = 200


def _load_interview(interview):
    return (
        RecruitmentInterview.objects.select_related(
            "company",
            "application__candidate",
            "application__recruiter",
            "interviewer",
        )
        .get(pk=interview.pk)
    )


def notification_recipients(interview):
    """Resolve distinct recipient types without leaking cross-company records."""
    rows = [
        (
            RecruitmentInterviewNotification.RecipientType.CANDIDATE,
            (interview.application.candidate.email or "").strip(),
        )
    ]
    interviewer_email = (getattr(interview.interviewer, "email", "") or "").strip()
    if interview.interviewer_id:
        rows.append((RecruitmentInterviewNotification.RecipientType.INTERVIEWER, interviewer_email))
    recruiter = interview.application.recruiter
    if recruiter:
        rows.append(
            (
                RecruitmentInterviewNotification.RecipientType.RECRUITER,
                (getattr(recruiter, "email", "") or "").strip(),
            )
        )
    seen = set()
    result = []
    for recipient_type, email in rows:
        key = (recipient_type, email.casefold())
        if key in seen:
            continue
        seen.add(key)
        result.append((recipient_type, email))
    return result


def notification_subject(interview, event_type):
    labels = {
        RecruitmentInterviewNotification.EventType.SCHEDULED: "Interview Scheduled",
        RecruitmentInterviewNotification.EventType.RESCHEDULED: "Interview Rescheduled",
        RecruitmentInterviewNotification.EventType.CANCELLED: "Interview Cancelled",
        RecruitmentInterviewNotification.EventType.REMINDER: "Interview Reminder",
    }
    return f"{labels[event_type]} - {interview.application.candidate.name}"


def notification_body(interview, event_type, reason=""):
    candidate = interview.application.candidate.name
    job = interview.application.job_position.name
    start = timezone.localtime(interview.scheduled_start).strftime("%Y-%m-%d %H:%M")
    end = timezone.localtime(interview.scheduled_end).strftime("%H:%M")
    if event_type == RecruitmentInterviewNotification.EventType.CANCELLED:
        return (
            f"Interview for {candidate} ({job}) scheduled at {start} has been cancelled. "
            f"Reason: {reason or 'Not specified'}."
        )
    if event_type == RecruitmentInterviewNotification.EventType.RESCHEDULED:
        return (
            f"Interview for {candidate} ({job}) was rescheduled to {start}-{end}. "
            f"Reason: {reason or 'Not specified'}."
        )
    if event_type == RecruitmentInterviewNotification.EventType.REMINDER:
        return f"Reminder: interview for {candidate} ({job}) starts at {start}-{end}."
    return f"Interview for {candidate} ({job}) is scheduled at {start}-{end}."


def enqueue_interview_event(interview, event_type, *, scheduled_for=None, reason=""):
    """Create one row per recipient and ignore repeated event preparation."""
    interview = _load_interview(interview)
    scheduled_for = scheduled_for or timezone.now()
    recipients = notification_recipients(interview)
    if not recipients:
        return 0
    subject = notification_subject(interview, event_type)
    body = notification_body(interview, event_type, reason=reason)
    existing_queryset = RecruitmentInterviewNotification.objects.filter(
        interview_id=interview.pk,
        event_type=event_type,
        schedule_version=interview.schedule_version,
        recipient_type__in=[recipient_type for recipient_type, _email in recipients],
    )
    if event_type == RecruitmentInterviewNotification.EventType.REMINDER:
        existing = set(existing_queryset.values_list("recipient_type", "recipient_email", "scheduled_for"))
    else:
        existing = set(existing_queryset.values_list("recipient_type", "recipient_email"))
    rows = []
    for recipient_type, email in recipients:
        key = (
            (recipient_type, email, scheduled_for)
            if event_type == RecruitmentInterviewNotification.EventType.REMINDER
            else (recipient_type, email)
        )
        if key in existing:
            continue
        has_email = bool(email)
        rows.append(
            RecruitmentInterviewNotification(
                company=interview.company,
                interview=interview,
                event_type=event_type,
                recipient_type=recipient_type,
                recipient_email=email,
                subject=subject,
                body=body,
                scheduled_for=scheduled_for,
                status=(
                    RecruitmentInterviewNotification.DeliveryStatus.PENDING
                    if has_email
                    else RecruitmentInterviewNotification.DeliveryStatus.SKIPPED
                ),
                last_error="Recipient has no email address." if not has_email else "",
                schedule_version=interview.schedule_version,
            )
        )
        existing.add(key)
    if rows:
        RecruitmentInterviewNotification.objects.bulk_create(rows, batch_size=100, ignore_conflicts=True)
    return len(rows)


def enqueue_interview_reminders(interview):
    interview = _load_interview(interview)
    created = 0
    for hours in REMINDER_HOURS:
        created += enqueue_interview_event(
            interview,
            RecruitmentInterviewNotification.EventType.REMINDER,
            scheduled_for=interview.scheduled_start - timedelta(hours=hours),
        )
    return created


def prepare_interview_notifications(interview, event_type, *, reason="", include_reminders=False):
    created = enqueue_interview_event(interview, event_type, reason=reason)
    if include_reminders:
        created += enqueue_interview_reminders(interview)
    return created


def skip_pending_interview_reminders(interview, message):
    return RecruitmentInterviewNotification.objects.filter(
        interview_id=interview.pk,
        event_type=RecruitmentInterviewNotification.EventType.REMINDER,
        status=RecruitmentInterviewNotification.DeliveryStatus.PENDING,
    ).update(
        status=RecruitmentInterviewNotification.DeliveryStatus.SKIPPED,
        last_error=message,
        updated_at=timezone.now(),
    )


def process_interview_notifications(*, now=None, limit=DEFAULT_BATCH_SIZE):
    """Process a bounded batch and skip stale reminders before delivery."""
    now = now or timezone.now()
    notification_ids = list(
        RecruitmentInterviewNotification.objects.filter(
            status=RecruitmentInterviewNotification.DeliveryStatus.PENDING,
            scheduled_for__lte=now,
        )
        .order_by("scheduled_for", "pk")
        .values_list("pk", flat=True)[:limit]
    )
    result = {"sent": 0, "failed": 0, "skipped": 0}
    if not notification_ids:
        return result
    with transaction.atomic():
        notifications = list(
            RecruitmentInterviewNotification.objects.select_for_update()
            .select_related("interview", "interview__application__candidate")
            .filter(pk__in=notification_ids)
            .order_by("scheduled_for", "pk")
        )
        for notification in notifications:
            if notification.status != RecruitmentInterviewNotification.DeliveryStatus.PENDING:
                continue
            if notification.event_type == RecruitmentInterviewNotification.EventType.REMINDER and (
                notification.interview.status != RecruitmentInterview.Status.SCHEDULED
                or notification.schedule_version != notification.interview.schedule_version
            ):
                notification.status = RecruitmentInterviewNotification.DeliveryStatus.SKIPPED
                notification.last_error = "Interview is no longer on this schedule."
                notification.save(update_fields=["status", "last_error", "updated_at"])
                result["skipped"] += 1
                continue
            if not notification.recipient_email.strip():
                notification.status = RecruitmentInterviewNotification.DeliveryStatus.SKIPPED
                notification.last_error = "Recipient has no email address."
                notification.save(update_fields=["status", "last_error", "updated_at"])
                result["skipped"] += 1
                continue
            notification.attempt_count += 1
            notification.save(update_fields=["attempt_count", "updated_at"])
            try:
                delivered = send_mail(
                    notification.subject,
                    notification.body,
                    settings.DEFAULT_FROM_EMAIL,
                    [notification.recipient_email],
                    fail_silently=False,
                )
            except Exception as exc:  # delivery evidence is persisted for retry/diagnosis
                notification.status = RecruitmentInterviewNotification.DeliveryStatus.FAILED
                notification.last_error = str(exc)
                notification.save(update_fields=["status", "last_error", "updated_at"])
                result["failed"] += 1
                continue
            if delivered != 1:
                notification.status = RecruitmentInterviewNotification.DeliveryStatus.FAILED
                notification.last_error = "Email backend did not confirm delivery."
                notification.save(update_fields=["status", "last_error", "updated_at"])
                result["failed"] += 1
                continue
            notification.status = RecruitmentInterviewNotification.DeliveryStatus.SENT
            notification.sent_at = timezone.now()
            notification.last_error = ""
            notification.save(update_fields=["status", "sent_at", "last_error", "updated_at"])
            result["sent"] += 1
    return result


def interview_created_notification_hook(sender, instance, created, **kwargs):
    if created and instance.status == RecruitmentInterview.Status.SCHEDULED:
        prepare_interview_notifications(
            instance,
            RecruitmentInterviewNotification.EventType.SCHEDULED,
            include_reminders=True,
        )
