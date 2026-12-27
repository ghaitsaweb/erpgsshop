from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import Company

from .models import Candidate, CandidateBlacklistEntry, Department, JobPosition, RecruitmentApplication
from .recruitment import transition_candidate_blacklist, transition_recruitment_application


class RecruitmentBlacklistTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="blacklist-reviewer", password="test-password-123")
        self.company = Company.objects.create(code="BLK", name="Blacklist Company")
        department = Department.objects.create(company=self.company, code="OPS", name="Operations")
        position = JobPosition.objects.create(
            company=self.company,
            department=department,
            code="OPS-1",
            name="Operations Associate",
        )
        self.candidate = Candidate.objects.create(
            company=self.company,
            job_title=position.name,
            name="Blocked Candidate",
            email="blocked@example.test",
        )
        self.application = RecruitmentApplication.objects.create(
            company=self.company,
            candidate=self.candidate,
            job_position=position,
            recruiter=self.user,
        )
        self.entry = CandidateBlacklistEntry.objects.create(
            company=self.company,
            candidate=self.candidate,
            reason="Failed background verification",
        )

    def test_active_blacklist_blocks_application_progression_until_removed(self):
        transition_candidate_blacklist(self.entry, "blacklist", self.user)
        with self.assertRaises(ValidationError):
            transition_recruitment_application(self.application, "screen", self.user)

        with self.assertRaises(ValidationError):
            transition_candidate_blacklist(self.entry, "remove", self.user)
        transition_candidate_blacklist(self.entry, "remove", self.user, _request_with_reason("Review completed"))
        transition_recruitment_application(self.application, "screen", self.user)
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, RecruitmentApplication.Status.SCREENING)

    def test_duplicate_active_blacklist_is_rejected(self):
        transition_candidate_blacklist(self.entry, "blacklist", self.user)
        duplicate = CandidateBlacklistEntry.objects.create(
            company=self.company,
            candidate=self.candidate,
            reason="Second review",
        )
        with self.assertRaises(ValidationError):
            transition_candidate_blacklist(duplicate, "blacklist", self.user)


def _request_with_reason(reason):
    class Request:
        POST = {"reason": reason}

    return Request()
