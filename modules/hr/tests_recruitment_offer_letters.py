from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core.models import Company

from .models import (
    Candidate,
    Department,
    EmploymentContract,
    JobPosition,
    RecruitmentApplication,
    RecruitmentOfferLetter,
    RecruitmentOfferLetterAudit,
    RecruitmentOfferLetterTemplate,
)
from .recruitment import transition_recruitment_offer_letter


class RecruitmentOfferLetterTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="offer-letter-manager",
            first_name="Offer",
            last_name="Manager",
            password="test-password-123",
        )
        group, _created = Group.objects.get_or_create(name="HR Manager")
        self.user.groups.add(group)
        self.company = Company.objects.create(code="OFR", name="Offer Company")
        department = Department.objects.create(company=self.company, code="OPS", name="Operations")
        position = JobPosition.objects.create(
            company=self.company,
            department=department,
            code="OPS-OFFER",
            name="Operations Associate",
        )
        candidate = Candidate.objects.create(
            company=self.company,
            job_title=position.name,
            name="Offer Candidate",
            email="offer@example.test",
        )
        self.application = RecruitmentApplication.objects.create(
            company=self.company,
            candidate=candidate,
            job_position=position,
            recruiter=self.user,
            status=RecruitmentApplication.Status.OFFER,
        )
        self.template = RecruitmentOfferLetterTemplate.objects.create(
            company=self.company,
            code="STANDARD",
            name="Standard Offer",
            document_content="Hello {{ applicant_name }}, join {{ company_name }} as {{ job_position }}.",
            email_subject="Offer for {{ applicant_name }}",
            email_body="Salary: {{ offered_salary }} {{ currency }}.",
        )
        self.letter = RecruitmentOfferLetter.objects.create(
            company=self.company,
            application=self.application,
            template=self.template,
            offered_salary="7500000",
            currency="IDR",
            pay_frequency="monthly",
            proposed_joining_date=timezone.localdate() + timedelta(days=14),
            contract_type=EmploymentContract.ContractType.PERMANENT,
            offer_expiration_date=timezone.localdate() + timedelta(days=7),
        )

    def test_submit_approve_finalize_renders_and_freezes_snapshot(self):
        transition_recruitment_offer_letter(self.letter, "submit", self.user)
        self.letter.refresh_from_db()
        self.assertEqual(self.letter.status, RecruitmentOfferLetter.Status.WAITING_APPROVAL)
        self.assertIn("Offer Candidate", self.letter.approval_snapshot["document_content"])
        self.assertEqual(RecruitmentOfferLetterAudit.objects.count(), 1)

        transition_recruitment_offer_letter(self.letter, "approve", self.user)
        transition_recruitment_offer_letter(self.letter, "finalize", self.user)
        self.letter.refresh_from_db()
        self.assertEqual(self.letter.status, RecruitmentOfferLetter.Status.FINALIZED)
        self.assertIn("Offer Company", self.letter.finalized_html_snapshot)
        self.assertEqual(self.letter.finalized_email_subject, "Offer for Offer Candidate")
        self.assertEqual(RecruitmentOfferLetterAudit.objects.count(), 3)

    def test_unknown_placeholder_blocks_submission_without_status_change(self):
        self.letter.document_content = "Hello {{ unsupported_token }}"
        self.letter.save(update_fields=["document_content", "updated_at"])

        with self.assertRaises(ValidationError):
            transition_recruitment_offer_letter(self.letter, "submit", self.user)

        self.letter.refresh_from_db()
        self.assertEqual(self.letter.status, RecruitmentOfferLetter.Status.DRAFT)
        self.assertEqual(RecruitmentOfferLetterAudit.objects.count(), 0)
