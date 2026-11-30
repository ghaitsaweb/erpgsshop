from datetime import date, timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.models import Company, Employee

from .disciplinary import (
    add_calendar_months,
    cancel_disciplinary_case,
    confirm_disciplinary_case,
    expire_disciplinary_cases,
    render_disciplinary_letter,
)
from .models import (
    DisciplinaryStage,
    EmployeeDisciplinary,
    EmployeeDisciplinaryHistory,
    HRWorkflowAudit,
)
from .tasks import send_disciplinary_notification_task


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    DEFAULT_FROM_EMAIL="hr@example.test",
)
class EmployeeDisciplinaryParityTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.actor = get_user_model().objects.create_superuser(
            username="disciplinary-manager",
            email="hr-manager@example.test",
            password="test-password-123",
        )
        self.client.force_login(self.actor)
        self.company = Company.objects.create(code="DSP", name="Disciplinary Company")
        self.other_company = Company.objects.create(code="OTH", name="Other Company")
        self.supervisor = Employee.objects.create(
            company=self.company,
            employee_id="DSP-MGR",
            name="Disciplinary Manager",
            email="manager@example.test",
        )
        self.employee = Employee.objects.create(
            company=self.company,
            employee_id="DSP-EMP",
            name="Disciplinary Employee",
            email="employee@example.test",
            supervisor=self.supervisor,
        )
        self.stage_one = self._stage("SP1", 1, 3)

    def _stage(self, code, level, months, **values):
        defaults = {
            "name": code,
            "sequence": level,
            "validity_months": months,
            "validity_days": months * 30,
        }
        defaults.update(values)
        return DisciplinaryStage.objects.create(company=self.company, code=code, **defaults)

    def _case(self, *, stage=None, employee=None, status=EmployeeDisciplinary.Status.DRAFT, **values):
        defaults = {
            "company": self.company,
            "employee": employee or self.employee,
            "stage": stage or self.stage_one,
            "incident_date": self.today,
            "violation": "Repeated attendance violation",
            "status": status,
        }
        defaults.update(values)
        return EmployeeDisciplinary.objects.create(**defaults)

    def test_workspace_create_and_edit_are_interactive_and_module_owned(self):
        response = self.client.get("/app/employee-disciplinary/new/")
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "hr/disciplinary_workspace.html")
        self.assertContains(response, "Open a new disciplinary case")
        self.assertContains(response, "Validity pulse")
        self.assertContains(response, "data-record-commandbar")
        self.assertContains(response, 'form="disciplinary-main-form"')
        self.assertNotContains(response, 'class="form-actions"')
        self.assertEqual(response.content.decode().count("Create draft case"), 1)

        response = self.client.post(
            "/app/employee-disciplinary/new/",
            {
                "employee": self.employee.pk,
                "stage": self.stage_one.pk,
                "incident_date": self.today.isoformat(),
                "violation": "Workspace parity violation",
                "action_taken": "Issue a formal warning.",
                "notes": "Internal note",
            },
        )
        self.assertEqual(response.status_code, 302)
        case = EmployeeDisciplinary.objects.get(violation="Workspace parity violation")
        self.assertIsNone(case.reference)
        self.assertEqual(case.company, self.company)
        self.assertTrue(
            HRWorkflowAudit.objects.filter(
                entity="employee-disciplinary", record_id=case.pk, action="create"
            ).exists()
        )

        response = self.client.get(f"/app/employee-disciplinary/{case.pk}/edit/?tab=letter")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Rendered letter preview")
        self.assertContains(response, "Safe template variables")

    def test_record_lifecycle_commands_are_only_in_the_top_action_bar(self):
        draft = self._case()
        draft_response = self.client.get(f"/app/employee-disciplinary/{draft.pk}/edit/")

        self.assertContains(draft_response, "data-record-commandbar")
        self.assertContains(draft_response, 'form="disciplinary-main-form"')
        self.assertEqual(draft_response.content.decode().count("Save draft changes"), 1)
        self.assertEqual(draft_response.content.decode().count("Confirm &amp; start validity"), 1)

        confirmed = confirm_disciplinary_case(draft, self.actor)
        confirmed_response = self.client.get(
            f"/app/employee-disciplinary/{confirmed.pk}/edit/"
        )
        self.assertContains(confirmed_response, "data-record-commandbar")
        self.assertEqual(confirmed_response.content.decode().count("Cancel case"), 1)
        self.assertNotContains(confirmed_response, "disciplinary-cancel-drawer")

    def test_confirm_allocates_reference_and_uses_calendar_month_validity(self):
        leap_day = date(2024, 1, 31)
        case = self._case(incident_date=leap_day, stage=self._stage("MONTH", 2, 1))

        confirmed = confirm_disciplinary_case(case, self.actor)

        self.assertEqual(confirmed.status, EmployeeDisciplinary.Status.CONFIRMED)
        self.assertRegex(confirmed.reference, r"^EMD/DSP/2024/\d{5}$")
        self.assertEqual(confirmed.expiry_date, date(2024, 2, 29))
        self.assertEqual(add_calendar_months(date(2025, 1, 31), 1), date(2025, 2, 28))
        self.assertTrue(
            EmployeeDisciplinaryHistory.objects.filter(
                disciplinary=confirmed, status=EmployeeDisciplinary.Status.CONFIRMED
            ).exists()
        )

    def test_escalation_blocks_same_level_and_supersedes_lower_level(self):
        first = confirm_disciplinary_case(self._case(), self.actor)
        duplicate_level = self._stage("SP1B", 1, 3)
        stage_two = self._stage("SP2", 2, 6)

        with self.assertRaisesMessage(ValidationError, "Stage must be higher"):
            confirm_disciplinary_case(self._case(stage=duplicate_level), self.actor)

        higher = confirm_disciplinary_case(self._case(stage=stage_two), self.actor)
        first.refresh_from_db()
        self.assertEqual(first.status, EmployeeDisciplinary.Status.SUPERSEDED)
        self.assertEqual(first.superseded_by, higher)

    def test_cancel_restores_valid_superseded_case_and_requires_reason(self):
        first = confirm_disciplinary_case(self._case(), self.actor)
        higher = confirm_disciplinary_case(
            self._case(stage=self._stage("SP2", 2, 6)), self.actor
        )

        with self.assertRaisesMessage(ValidationError, "cancellation reason"):
            cancel_disciplinary_case(higher, self.actor, "")
        cancelled = cancel_disciplinary_case(higher, self.actor, "Escalation was not supported")

        first.refresh_from_db()
        self.assertEqual(cancelled.status, EmployeeDisciplinary.Status.CANCELLED)
        self.assertEqual(cancelled.cancelled_by, self.actor)
        self.assertEqual(first.status, EmployeeDisciplinary.Status.CONFIRMED)
        self.assertIsNone(first.superseded_by)

    def test_cancel_restores_expired_prior_as_expired(self):
        first = confirm_disciplinary_case(
            self._case(incident_date=self.today - timedelta(days=400)), self.actor
        )
        higher = confirm_disciplinary_case(
            self._case(stage=self._stage("SP2", 2, 6)), self.actor
        )

        cancel_disciplinary_case(higher, self.actor, "Restore prior")

        first.refresh_from_db()
        self.assertEqual(first.status, EmployeeDisciplinary.Status.EXPIRED)

    def test_due_expiry_is_bounded_idempotent_and_fixed_query(self):
        def build_due(count, prefix):
            EmployeeDisciplinary.objects.bulk_create(
                [
                    EmployeeDisciplinary(
                        company=self.company,
                        employee=Employee.objects.create(
                            company=self.company,
                            employee_id=f"{prefix}-{number}",
                            name=f"Employee {prefix} {number}",
                        ),
                        reference=f"{prefix}-{number}",
                        stage=self.stage_one,
                        incident_date=self.today - timedelta(days=120),
                        expiry_date=self.today,
                        violation="Due case",
                        status=EmployeeDisciplinary.Status.CONFIRMED,
                    )
                    for number in range(count)
                ]
            )

        build_due(2, "SMALL")
        with CaptureQueriesContext(connection) as small_queries:
            self.assertEqual(expire_disciplinary_cases(today=self.today, batch_size=100, max_batches=1), 2)
        build_due(12, "LARGE")
        with CaptureQueriesContext(connection) as large_queries:
            self.assertEqual(expire_disciplinary_cases(today=self.today, batch_size=100, max_batches=1), 12)

        self.assertEqual(len(small_queries), len(large_queries))
        self.assertEqual(expire_disciplinary_cases(today=self.today), 0)
        self.assertEqual(
            EmployeeDisciplinary.objects.filter(status=EmployeeDisciplinary.Status.EXPIRED).count(),
            14,
        )

    def test_letter_rendering_is_allow_listed_and_notification_reaches_employee_and_manager(self):
        self.stage_one.letter_content = (
            "Warning {{case.reference}}\n---\n"
            "Dear {{employee.name}}, {{case.violation}} / {{unsafe.secret}}"
        )
        self.stage_one.save(update_fields=["letter_content", "updated_at"])
        case = confirm_disciplinary_case(
            self._case(send_email_notification=True), self.actor
        )
        subject, body = render_disciplinary_letter(case)
        self.assertIn(case.reference, subject)
        self.assertIn(self.employee.name, body)
        self.assertIn("{{unsafe.secret}}", body)

        result = send_disciplinary_notification_task.apply(args=[case.pk, "confirmed"]).get()
        self.assertEqual(result, 1)
        self.assertEqual(set(mail.outbox[0].to), {"employee@example.test", "manager@example.test"})

    def test_cross_company_relations_and_non_draft_delete_are_blocked(self):
        other_employee = Employee.objects.create(
            company=self.other_company,
            employee_id="OTH-1",
            name="Other Employee",
        )
        invalid = EmployeeDisciplinary(
            company=self.company,
            employee=other_employee,
            stage=self.stage_one,
            incident_date=self.today,
            violation="Invalid scope",
        )
        with self.assertRaises(ValidationError):
            invalid.full_clean()

        confirmed = confirm_disciplinary_case(self._case(), self.actor)
        with self.assertRaisesMessage(ValidationError, "Only a Draft"):
            confirmed.delete()

    def test_disciplinary_list_matches_hmx_visible_columns(self):
        response = self.client.get("/app/employee-disciplinary/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [column["name"] for column in response.context["columns"]],
            [
                "reference",
                "employee",
                "department",
                "stage",
                "incident_date",
                "expiry_date",
                "company",
                "status",
            ],
        )

    def test_disciplinary_list_query_count_does_not_grow_with_rows(self):
        counts = []
        for start, end in ((0, 2), (2, 12)):
            employees = Employee.objects.bulk_create(
                [
                    Employee(
                        company=self.company,
                        employee_id=f"DSP-LIST-{index}",
                        name=f"Disciplinary List Employee {index}",
                    )
                    for index in range(start, end)
                ]
            )
            EmployeeDisciplinary.objects.bulk_create(
                [
                    EmployeeDisciplinary(
                        company=self.company,
                        employee=employee,
                        stage=self.stage_one,
                        incident_date=self.today,
                        violation=f"List query fixture {employee.employee_id}",
                    )
                    for employee in employees
                ]
            )
            self.client.get("/app/employee-disciplinary/")
            with CaptureQueriesContext(connection) as queries:
                response = self.client.get("/app/employee-disciplinary/")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(response.context["rows"]), end)
            counts.append(len(queries))
        self.assertEqual(counts[0], counts[1])

    def test_hr_schedules_are_registered_only_by_the_installed_hr_app(self):
        self.assertEqual(
            settings.CELERY_BEAT_SCHEDULE["hr-expire-disciplinary-cases"]["task"],
            "hr.expire_disciplinary_cases",
        )
