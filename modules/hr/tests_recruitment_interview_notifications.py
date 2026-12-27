from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import Company

from .interview_notifications import (
    prepare_interview_notifications,
    process_interview_notifications,
)
from .models import (
    Candidate,
    Department,
    JobPosition,
    RecruitmentApplication,
    RecruitmentInterview,
    RecruitmentInterviewNotification,
)
from .recruitment import reschedule_recruitment_interview


class RecruitmentInterviewNotificationTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(
            "notification-reviewer",
            email="interviewer@example.test",
            password="test-password-123",
        )
        self.company = Company.objects.create(code="RIN", name="Interview Notification Company")
        department = Department.objects.create(company=self.company, code="OPS", name="Operations")
        position = JobPosition.objects.create(
            company=self.company,
            department=department,
            code="OPS-INT-NOTIF",
            name="Operations Specialist",
        )
        candidate = Candidate.objects.create(
            company=self.company,
            job_title=position.name,
            name="Notification Candidate",
            email="candidate@example.test",
        )
        application = RecruitmentApplication.objects.create(
            company=self.company,
            candidate=candidate,
            job_position=position,
            recruiter=self.user,
        )
        self.start = timezone.now() + timedelta(days=2)
        self.interview = RecruitmentInterview.objects.create(
            company=self.company,
            application=application,
            interviewer=self.user,
            scheduled_start=self.start,
            scheduled_end=self.start + timedelta(hours=1),
        )

    def test_creation_is_idempotent_and_includes_default_reminders(self):
        scheduled = RecruitmentInterviewNotification.objects.filter(
            interview=self.interview,
            event_type=RecruitmentInterviewNotification.EventType.SCHEDULED,
        )
        reminders = RecruitmentInterviewNotification.objects.filter(
            interview=self.interview,
            event_type=RecruitmentInterviewNotification.EventType.REMINDER,
        )
        self.assertEqual(scheduled.count(), 3)
        self.assertEqual(reminders.count(), 6)

        created = prepare_interview_notifications(
            self.interview,
            RecruitmentInterviewNotification.EventType.SCHEDULED,
            include_reminders=True,
        )
        self.assertEqual(created, 0)
        self.assertEqual(RecruitmentInterviewNotification.objects.filter(interview=self.interview).count(), 9)

    def test_reschedule_skips_old_reminders_and_creates_new_version(self):
        old_reminders = RecruitmentInterviewNotification.objects.filter(
            interview=self.interview,
            event_type=RecruitmentInterviewNotification.EventType.REMINDER,
            schedule_version=1,
        )
        new_start = self.start + timedelta(days=1)
        reschedule_recruitment_interview(
            self.interview,
            new_start,
            new_start + timedelta(hours=1),
            self.user,
            "Candidate requested another slot",
        )

        self.assertFalse(old_reminders.filter(status=RecruitmentInterviewNotification.DeliveryStatus.PENDING).exists())
        self.assertEqual(
            RecruitmentInterviewNotification.objects.filter(
                interview=self.interview,
                event_type=RecruitmentInterviewNotification.EventType.RESCHEDULED,
                schedule_version=2,
            ).count(),
            3,
        )
        self.assertEqual(
            RecruitmentInterviewNotification.objects.filter(
                interview=self.interview,
                event_type=RecruitmentInterviewNotification.EventType.REMINDER,
                schedule_version=2,
            ).count(),
            6,
        )

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_due_notification_is_sent_and_stale_reminder_is_skipped(self):
        result = process_interview_notifications(now=timezone.now() + timedelta(minutes=1), limit=20)

        self.assertGreaterEqual(result["sent"], 3)
        self.assertGreaterEqual(len(mail.outbox), 3)

        stale = RecruitmentInterviewNotification.objects.create(
            company=self.company,
            interview=self.interview,
            event_type=RecruitmentInterviewNotification.EventType.REMINDER,
            recipient_type=RecruitmentInterviewNotification.RecipientType.CANDIDATE,
            recipient_email="candidate@example.test",
            subject="Old reminder",
            body="Old schedule",
            scheduled_for=timezone.now() - timedelta(minutes=1),
            schedule_version=0,
        )
        stale_result = process_interview_notifications(now=timezone.now(), limit=20)
        stale.refresh_from_db()
        self.assertEqual(stale.status, RecruitmentInterviewNotification.DeliveryStatus.SKIPPED)
        self.assertGreaterEqual(stale_result["skipped"], 1)
