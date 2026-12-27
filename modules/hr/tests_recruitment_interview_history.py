from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core.models import Company

from .models import (
    Candidate,
    Department,
    JobPosition,
    RecruitmentApplication,
    RecruitmentInterview,
    RecruitmentInterviewHistory,
)
from .recruitment import reschedule_recruitment_interview


class RecruitmentInterviewHistoryTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user("schedule-reviewer", password="test-password-123")
        self.company = Company.objects.create(code="RIH", name="Interview History Company")
        department = Department.objects.create(company=self.company, code="OPS", name="Operations")
        position = JobPosition.objects.create(
            company=self.company,
            department=department,
            code="OPS-INT-HIST",
            name="Operations Specialist",
        )
        candidate = Candidate.objects.create(
            company=self.company,
            job_title=position.name,
            name="Interview Candidate",
            email="interview-history@example.com",
        )
        application = RecruitmentApplication.objects.create(
            company=self.company,
            candidate=candidate,
            job_position=position,
        )
        self.start = timezone.now() + timedelta(days=1)
        self.interview = RecruitmentInterview.objects.create(
            company=self.company,
            application=application,
            interviewer=self.user,
            scheduled_start=self.start,
            scheduled_end=self.start + timedelta(hours=1),
        )

    def test_reschedule_increments_version_and_keeps_immutable_history(self):
        new_start = self.start + timedelta(days=2)
        new_end = new_start + timedelta(hours=1)

        result = reschedule_recruitment_interview(
            self.interview,
            new_start,
            new_end,
            self.user,
            "Interviewer requested a new slot",
        )

        self.interview.refresh_from_db()
        history = RecruitmentInterviewHistory.objects.get(interview=self.interview)
        self.assertEqual(result.schedule_version, 2)
        self.assertEqual(self.interview.schedule_version, 2)
        self.assertEqual(history.event_type, RecruitmentInterviewHistory.EventType.RESCHEDULED)
        self.assertEqual(history.old_start, self.start)
        self.assertEqual(history.new_start, new_start)
        self.assertEqual(history.changed_by_id, self.user.pk)

        with self.assertRaisesMessage(ValidationError, "immutable"):
            history.save()
        with self.assertRaisesMessage(ValidationError, "cannot be deleted"):
            history.delete()

    def test_direct_schedule_edit_is_rejected(self):
        self.interview.scheduled_start = self.start + timedelta(hours=3)
        with self.assertRaisesMessage(ValidationError, "Use the Reschedule action"):
            self.interview.save(update_fields=["scheduled_start", "updated_at"])
