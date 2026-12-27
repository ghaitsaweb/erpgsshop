from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core.models import Company

from .models import Candidate, Department, JobPosition, RecruitmentApplication, RecruitmentInterview


class RecruitmentInterviewConflictTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="interview-conflict-reviewer",
            password="test-password-123",
        )
        self.company = Company.objects.create(code="INT", name="Interview Company")
        department = Department.objects.create(company=self.company, code="OPS", name="Operations")
        position = JobPosition.objects.create(
            company=self.company,
            department=department,
            code="OPS-INT",
            name="Operations Associate",
        )
        self.candidate = Candidate.objects.create(
            company=self.company,
            job_title=position.name,
            name="Interview Candidate",
            email="interview@example.test",
        )
        self.application = RecruitmentApplication.objects.create(
            company=self.company,
            candidate=self.candidate,
            job_position=position,
            recruiter=self.user,
        )
        self.start = timezone.now() + timedelta(days=1)

    def test_overlapping_interviews_for_one_interviewer_are_rejected(self):
        RecruitmentInterview.objects.create(
            company=self.company,
            application=self.application,
            interviewer=self.user,
            scheduled_start=self.start,
            scheduled_end=self.start + timedelta(hours=1),
        )

        with self.assertRaises(ValidationError):
            RecruitmentInterview.objects.create(
                company=self.company,
                application=self.application,
                interviewer=self.user,
                scheduled_start=self.start + timedelta(minutes=30),
                scheduled_end=self.start + timedelta(hours=2),
            )

    def test_back_to_back_interviews_and_cancelled_slots_are_allowed(self):
        RecruitmentInterview.objects.create(
            company=self.company,
            application=self.application,
            interviewer=self.user,
            scheduled_start=self.start,
            scheduled_end=self.start + timedelta(hours=1),
        )
        RecruitmentInterview.objects.create(
            company=self.company,
            application=self.application,
            interviewer=self.user,
            scheduled_start=self.start + timedelta(hours=1),
            scheduled_end=self.start + timedelta(hours=2),
        )
        cancelled = RecruitmentInterview.objects.create(
            company=self.company,
            application=self.application,
            interviewer=self.user,
            scheduled_start=self.start + timedelta(hours=2),
            scheduled_end=self.start + timedelta(hours=3),
            status=RecruitmentInterview.Status.CANCELLED,
            cancellation_reason="Candidate requested a new slot",
        )
        replacement = RecruitmentInterview.objects.create(
            company=self.company,
            application=self.application,
            interviewer=self.user,
            scheduled_start=cancelled.scheduled_start,
            scheduled_end=cancelled.scheduled_end,
        )
        self.assertIsNotNone(replacement.pk)
