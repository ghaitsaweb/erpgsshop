from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import Company

from .models import (
    Candidate,
    CandidateBlacklistEntry,
    CandidateMergeAudit,
    Department,
    JobPosition,
    RecruitmentApplication,
)
from .recruitment import execute_candidate_merge, prepare_candidate_merge


class RecruitmentCandidateMergeTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="candidate-merger",
            password="test-password-123",
        )
        group, _created = Group.objects.get_or_create(name="HR Manager")
        self.user.groups.add(group)
        self.company = Company.objects.create(code="MRG", name="Merge Company")
        department = Department.objects.create(company=self.company, code="OPS", name="Operations")
        self.position = JobPosition.objects.create(
            company=self.company,
            department=department,
            code="OPS-MERGE",
            name="Operations Associate",
        )
        self.primary = Candidate.objects.create(
            company=self.company,
            job_title=self.position.name,
            name="Primary Candidate",
            email="primary@example.test",
        )
        self.secondary = Candidate.objects.create(
            company=self.company,
            job_title=self.position.name,
            name="Duplicate Candidate",
            email="duplicate@example.test",
            phone="08123456789",
            source="Referral",
            notes="Duplicate profile from referral import",
        )

    def test_merge_moves_recruitment_records_and_audits_secondary_archive(self):
        application = RecruitmentApplication.objects.create(
            company=self.company,
            candidate=self.secondary,
            job_position=self.position,
            recruiter=self.user,
        )
        blacklist = CandidateBlacklistEntry.objects.create(
            company=self.company,
            candidate=self.secondary,
            reason="Pending duplicate review",
        )

        preview = prepare_candidate_merge(self.primary, self.secondary, self.user)
        self.assertEqual(preview["application_count"], 1)
        self.assertEqual(preview["blacklist_count"], 1)
        self.assertEqual(preview["field_fills"], {"phone": "08123456789", "source": "Referral", "notes": "Duplicate profile from referral import"})

        result = execute_candidate_merge(
            self.primary,
            self.secondary,
            self.user,
            "Duplicate profile confirmed by recruitment review",
        )

        application.refresh_from_db()
        blacklist.refresh_from_db()
        self.primary.refresh_from_db()
        self.secondary.refresh_from_db()
        self.assertEqual(application.candidate_id, self.primary.pk)
        self.assertEqual(blacklist.candidate_id, self.primary.pk)
        self.assertTrue(self.primary.active)
        self.assertFalse(self.secondary.active)
        self.assertEqual(self.secondary.merged_into_id, self.primary.pk)
        self.assertEqual(self.primary.phone, "08123456789")
        self.assertEqual(self.primary.source, "Referral")
        self.assertEqual(result["audit"].moved_application_count, 1)
        self.assertEqual(result["audit"].moved_blacklist_count, 1)
        self.assertEqual(CandidateMergeAudit.objects.count(), 1)

    def test_active_application_collision_is_rejected_atomically(self):
        RecruitmentApplication.objects.create(
            company=self.company,
            candidate=self.primary,
            job_position=self.position,
            recruiter=self.user,
        )
        RecruitmentApplication.objects.create(
            company=self.company,
            candidate=self.secondary,
            job_position=self.position,
            recruiter=self.user,
        )

        with self.assertRaises(ValidationError):
            execute_candidate_merge(
                self.primary,
                self.secondary,
                self.user,
                "Duplicate profile confirmed by recruitment review",
            )

        self.secondary.refresh_from_db()
        self.assertTrue(self.secondary.active)
        self.assertEqual(CandidateMergeAudit.objects.count(), 0)
