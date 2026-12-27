from datetime import time, timedelta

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
    RecruitmentInterviewerAvailability,
    RecruitmentInterview,
)


class RecruitmentInterviewerAvailabilityTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="availability-interviewer",
            password="test-password-123",
        )
        self.company = Company.objects.create(code="AVL", name="Availability Company")
        department = Department.objects.create(company=self.company, code="OPS", name="Operations")
        position = JobPosition.objects.create(
            company=self.company,
            department=department,
            code="OPS-AVL",
            name="Operations Associate",
        )
        candidate = Candidate.objects.create(
            company=self.company,
            job_title=position.name,
            name="Availability Candidate",
            email="availability@example.test",
        )
        self.application = RecruitmentApplication.objects.create(
            company=self.company,
            candidate=candidate,
            job_position=position,
            recruiter=self.user,
        )
        self.start = timezone.localtime(timezone.now()).replace(
            hour=10, minute=0, second=0, microsecond=0
        ) + timedelta(days=1)
        self.availability = RecruitmentInterviewerAvailability.objects.create(
            company=self.company,
            interviewer=self.user,
            weekday=self.start.weekday(),
            start_time=time(9, 0),
            end_time=time(17, 0),
        )

    def test_configured_interviewer_window_allows_inside_slot(self):
        interview = RecruitmentInterview.objects.create(
            company=self.company,
            application=self.application,
            interviewer=self.user,
            scheduled_start=self.start,
            scheduled_end=self.start + timedelta(hours=1),
        )
        self.assertIsNotNone(interview.pk)

    def test_configured_interviewer_window_rejects_outside_slot(self):
        with self.assertRaises(ValidationError):
            RecruitmentInterview.objects.create(
                company=self.company,
                application=self.application,
                interviewer=self.user,
                scheduled_start=self.start.replace(hour=18),
                scheduled_end=self.start.replace(hour=19),
            )

    def test_overlapping_availability_windows_are_rejected(self):
        with self.assertRaises(ValidationError):
            RecruitmentInterviewerAvailability.objects.create(
                company=self.company,
                interviewer=self.user,
                weekday=self.availability.weekday,
                start_time=time(16, 30),
                end_time=time(18, 0),
            )

    def test_date_specific_window_overrides_weekly_window(self):
        target_date = self.start.date()
        RecruitmentInterviewerAvailability.objects.create(
            company=self.company,
            interviewer=self.user,
            availability_type=RecruitmentInterviewerAvailability.AvailabilityType.DATE_SPECIFIC,
            availability_date=target_date,
            start_time=time(13, 0),
            end_time=time(14, 0),
        )
        with self.assertRaises(ValidationError):
            RecruitmentInterview.objects.create(
                company=self.company,
                application=self.application,
                interviewer=self.user,
                scheduled_start=self.start,
                scheduled_end=self.start + timedelta(hours=1),
            )
