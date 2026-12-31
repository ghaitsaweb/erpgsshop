from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase

from core.models import Company

from .models import Department, HRWorkflowAudit, JobPosition, RecruitmentApplication
from .recruitment import transition_recruitment_application


class RecruitmentApplicationDispositionTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="disposition-manager",
            password="test-password-123",
        )
        group, _created = Group.objects.get_or_create(name="HR Manager")
        self.user.groups.add(group)
        self.company = Company.objects.create(code="DSP", name="Disposition Company")
        department = Department.objects.create(company=self.company, code="OPS", name="Operations")
        position = JobPosition.objects.create(
            company=self.company,
            department=department,
            code="OPS-DISPOSITION",
            name="Operations Associate",
        )
        candidate = self._candidate(position, "Disposition Candidate")
        self.application = RecruitmentApplication.objects.create(
            company=self.company,
            candidate=candidate,
            job_position=position,
            recruiter=self.user,
        )

    def _candidate(self, position, name):
        from .models import Candidate

        return Candidate.objects.create(
            company=self.company,
            job_title=position.name,
            name=name,
            email=f"{name.lower().replace(' ', '.')}@example.test",
        )

    def test_reject_stores_terminal_disposition_snapshot_and_audit(self):
        request = type("Request", (), {"POST": {"reason": "Skills do not match the role."}})()

        transition_recruitment_application(self.application, "reject", self.user, request)

        self.application.refresh_from_db()
        self.assertEqual(self.application.status, RecruitmentApplication.Status.REJECTED)
        self.assertEqual(self.application.disposition_reason, "Skills do not match the role.")
        self.assertEqual(self.application.disposition_by_id, self.user.pk)
        self.assertIsNotNone(self.application.disposition_at)
        audit = HRWorkflowAudit.objects.get(entity="recruitment-applications", record_id=self.application.pk)
        self.assertEqual(audit.action, "disposition")
        self.assertEqual(audit.new_status, RecruitmentApplication.Status.REJECTED)
        self.assertEqual(audit.details["reason"], "Skills do not match the role.")

    def test_terminal_disposition_requires_reason(self):
        request = type("Request", (), {"POST": {"reason": "   "}})()

        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            transition_recruitment_application(self.application, "withdraw", self.user, request)

        self.application.refresh_from_db()
        self.assertEqual(self.application.status, RecruitmentApplication.Status.APPLIED)
        self.assertEqual(HRWorkflowAudit.objects.count(), 0)
