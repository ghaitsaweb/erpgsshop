from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import Company, Employee

from .models import Candidate, Department, JobPosition, RecruitmentApplication
from .recruitment import handoff_recruitment_application_to_employee


class RecruitmentEmployeeHandoffTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_superuser(
            "handoff-admin",
            "handoff@example.com",
            "test-password-123",
        )
        self.company = Company.objects.create(code="REH", name="Recruitment Handoff")
        department = Department.objects.create(company=self.company, code="OPS", name="Operations")
        self.position = JobPosition.objects.create(
            company=self.company,
            department=department,
            code="OPS-HANDOFF",
            name="Operations Specialist",
        )
        self.candidate = Candidate.objects.create(
            company=self.company,
            job_title=self.position.name,
            name="Handoff Candidate",
            email="candidate@example.com",
        )
        self.application = RecruitmentApplication.objects.create(
            company=self.company,
            candidate=self.candidate,
            job_position=self.position,
            status=RecruitmentApplication.Status.HIRED,
        )
        self.employee = Employee.objects.create(
            company=self.company,
            employee_id="REH-001",
            name=self.candidate.name,
            email=self.candidate.email,
            department_record=department,
            job_position=self.position,
        )

    def test_hired_application_handoff_links_employee_and_keeps_source_audit_data(self):
        handed_off = handoff_recruitment_application_to_employee(
            self.application,
            self.employee.employee_id,
            self.user,
            note="Employee profile verified",
        )

        self.application.refresh_from_db()
        self.assertEqual(handed_off.employee_id, self.employee.pk)
        self.assertTrue(self.application.employee_handoff)
        self.assertEqual(self.application.employee_handoff_by_id, self.user.pk)
        self.assertEqual(self.application.employee_handoff_note, "Employee profile verified")

    def test_handoff_rejects_second_link_and_wrong_position(self):
        handoff_recruitment_application_to_employee(self.application, self.employee.pk, self.user)
        with self.assertRaisesMessage(ValidationError, "already has an Employee handoff"):
            handoff_recruitment_application_to_employee(self.application, self.employee.pk, self.user)

        other_position = JobPosition.objects.create(
            company=self.company,
            department=self.employee.department_record,
            code="OPS-OTHER",
            name="Other Position",
        )
        other_employee = Employee.objects.create(
            company=self.company,
            employee_id="REH-002",
            name="Other Employee",
            job_position=other_position,
        )
        other_application = RecruitmentApplication.objects.create(
            company=self.company,
            candidate=Candidate.objects.create(
                company=self.company,
                job_title=self.position.name,
                name="Second Candidate",
                email="second@example.com",
            ),
            job_position=self.position,
            status=RecruitmentApplication.Status.HIRED,
        )
        with self.assertRaisesMessage(ValidationError, "job position must match"):
            handoff_recruitment_application_to_employee(other_application, other_employee.pk, self.user)
