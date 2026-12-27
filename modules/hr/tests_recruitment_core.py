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
    RecruitmentOffer,
)
from .recruitment import (
    transition_recruitment_application,
    transition_recruitment_interview,
    transition_recruitment_offer,
)


class RecruitmentCoreTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="recruiter", password="test-password-123")
        self.company = Company.objects.create(code="REC", name="Recruitment Company")
        self.department = Department.objects.create(company=self.company, code="OPS", name="Operations")
        self.position = JobPosition.objects.create(
            company=self.company,
            department=self.department,
            code="OPS-1",
            name="Operations Associate",
        )
        self.candidate = Candidate.objects.create(
            company=self.company,
            job_title=self.position.name,
            name="Candidate One",
            email="candidate@example.test",
        )
        self.application = RecruitmentApplication.objects.create(
            company=self.company,
            candidate=self.candidate,
            job_position=self.position,
            recruiter=self.user,
        )

    def test_application_stage_sequence_syncs_legacy_candidate(self):
        transition_recruitment_application(self.application, "screen", self.user)
        transition_recruitment_application(self.application, "schedule-interview", self.user)
        transition_recruitment_application(self.application, "make-offer", self.user)
        self.application.refresh_from_db()
        self.candidate.refresh_from_db()

        self.assertEqual(self.application.status, RecruitmentApplication.Status.OFFER)
        self.assertEqual(self.candidate.status, Candidate.Status.OFFER)

    def test_application_stage_cannot_skip_forward(self):
        with self.assertRaises(ValidationError):
            transition_recruitment_application(self.application, "make-offer", self.user)

    def test_interview_cancel_requires_reason_and_preserves_record(self):
        interview = RecruitmentInterview.objects.create(
            company=self.company,
            application=self.application,
            interviewer=self.user,
            scheduled_start=timezone.now() + timedelta(hours=1),
            scheduled_end=timezone.now() + timedelta(hours=2),
        )
        with self.assertRaises(ValidationError):
            transition_recruitment_interview(interview, "cancel", self.user)
        transition_recruitment_interview(interview, "cancel", self.user, _request_with_reason("Candidate unavailable"))
        interview.refresh_from_db()
        self.assertEqual(interview.status, RecruitmentInterview.Status.CANCELLED)
        self.assertEqual(interview.cancellation_reason, "Candidate unavailable")

    def test_accepting_sent_offer_hires_application(self):
        transition_recruitment_application(self.application, "screen", self.user)
        transition_recruitment_application(self.application, "schedule-interview", self.user)
        transition_recruitment_application(self.application, "make-offer", self.user)
        offer = RecruitmentOffer.objects.create(
            company=self.company,
            application=self.application,
            offered_salary="7500000",
        )
        transition_recruitment_offer(offer, "send", self.user)
        transition_recruitment_offer(offer, "accept", self.user)
        offer.refresh_from_db()
        self.application.refresh_from_db()
        self.candidate.refresh_from_db()

        self.assertEqual(offer.status, RecruitmentOffer.Status.ACCEPTED)
        self.assertEqual(self.application.status, RecruitmentApplication.Status.HIRED)
        self.assertEqual(self.candidate.status, Candidate.Status.HIRED)


def _request_with_reason(reason):
    class Request:
        POST = {"reason": reason}

    return Request()
