import re
from datetime import date, timedelta
from importlib import import_module

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.models import Company, Employee
from modules.approval_workflow.models import ApprovalAction, ApprovalInstance, ApprovalWorkflow
from modules.approval_workflow.services import execute_registered_approval_action
from modules.hr.access import can_hr_entity_action, scope_hr_queryset
from modules.hr.models import HRYear

from .models import EmployeeIndonesiaTaxProfile, PTKPChangeStatus, TaxPTKP
from .ptkp_changes import apply_due_ptkp_changes


ENTITY = "indonesia-ptkp-change-statuses"


class PTKPChangeStatusTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        # Focused fast-schema tests bypass migrations, so reuse the production
        # migration's idempotent workflow seed instead of duplicating it here.
        migration = import_module("addons.hr.gs_hr_id.migrations.0010_ptkp_change_status")
        migration.create_ptkp_change_approval_workflow(apps, schema_editor=None)
        cls.company = Company.objects.create(code="HM", name="PTKP Change Tests")
        cls.other_company = Company.objects.create(code="OTHER", name="Other PTKP Company")
        cls.old_ptkp = TaxPTKP.objects.create(name="TK/0 CHANGE TEST", amount=54_000_000)
        cls.new_ptkp = TaxPTKP.objects.create(name="K/0 CHANGE TEST", amount=58_500_000)
        cls.requester = get_user_model().objects.create_user(username="ptkp-requester")
        cls.approver = get_user_model().objects.create_user(username="ptkp-approver")
        cls.outsider = get_user_model().objects.create_user(username="ptkp-outsider")
        cls.requester.groups.add(Group.objects.get(name="HR User"))
        cls.approver.groups.add(Group.objects.get(name="HR Manager"))
        cls.outsider.groups.add(Group.objects.get(name="HR User"))
        cls.employee = cls._employee(cls.company, "PTKP-EMP", cls.requester, cls.old_ptkp)
        cls.approver_employee = cls._employee(
            cls.company,
            "PTKP-APPROVER",
            cls.approver,
            cls.old_ptkp,
        )
        cls.foreign_employee = cls._employee(
            cls.other_company,
            "PTKP-FOREIGN",
            cls.outsider,
            cls.old_ptkp,
        )
        next_year = timezone.localdate().year + 1
        cls.hr_year = HRYear.objects.create(
            company=cls.company,
            name=str(next_year),
            date_start=date(next_year, 1, 1),
            date_end=date(next_year, 12, 31),
        )
        cls.foreign_hr_year = HRYear.objects.create(
            company=cls.other_company,
            name=str(next_year),
            date_start=date(next_year, 1, 1),
            date_end=date(next_year, 12, 31),
        )

    @classmethod
    def _employee(cls, company, code, user, ptkp):
        employee = Employee.objects.create(
            company=company,
            user=user,
            employee_id=code,
            name=code.replace("-", " ").title(),
        )
        EmployeeIndonesiaTaxProfile.objects.create(employee=employee, ptkp=ptkp)
        return employee

    def _change(self, employee=None, hr_year=None, new_ptkp=None):
        return PTKPChangeStatus.objects.create(
            employee=employee or self.employee,
            hr_year=hr_year or self.hr_year,
            new_ptkp=new_ptkp or self.new_ptkp,
        )

    def _action(self, change, actor, action, reason=""):
        return execute_registered_approval_action(
            change,
            actor,
            entity=ENTITY,
            action=action,
            reason=reason,
        )

    def test_create_snapshots_current_ptkp_and_allocates_pcs_reference(self):
        first = self._change()
        second_employee = self._employee(
            self.company,
            "PTKP-SECOND",
            get_user_model().objects.create_user(username="ptkp-second"),
            self.old_ptkp,
        )
        second = self._change(employee=second_employee)

        prefix = f"PCS/{self.company.code}/{timezone.localdate():%y/%m}/"
        self.assertTrue(first.reference.startswith(prefix))
        self.assertRegex(first.reference, r"^PCS/[^/]+/\d{2}/\d{2}/\d{3,}$")
        self.assertGreater(int(second.reference.rsplit("/", 1)[1]), int(first.reference.rsplit("/", 1)[1]))
        self.assertEqual(first.current_ptkp, self.old_ptkp)
        self.assertEqual(first.company, self.company)
        self.assertEqual(first.status, PTKPChangeStatus.Status.DRAFT)
        self.assertEqual(str(first), first.reference)

    def test_employee_and_hr_year_are_unique_and_company_scoped(self):
        self._change()
        with self.assertRaises(ValidationError):
            self._change()
        with self.assertRaises(ValidationError):
            self._change(hr_year=self.foreign_hr_year)

    def test_hr_year_must_start_next_year(self):
        current_year = timezone.localdate().year
        invalid = HRYear.objects.create(
            company=self.company,
            name=f"Invalid {current_year}",
            date_start=date(current_year, 1, 1),
            date_end=date(current_year, 12, 31),
        )

        with self.assertRaisesMessage(ValidationError, "HR Year must start"):
            self._change(hr_year=invalid)

    def test_confirm_approval_and_rejection_use_shared_workflow_history(self):
        approved = self._change()
        submitted = self._action(approved, self.requester, "submit")
        approved.refresh_from_db()
        self.assertEqual(approved.status, PTKPChangeStatus.Status.TO_APPROVE)
        self.assertEqual(submitted.instance.status, ApprovalInstance.Status.PENDING)

        outcome = self._action(approved, self.approver, "approve", "PTKP evidence reviewed")
        approved.refresh_from_db()
        self.assertTrue(outcome.completed)
        self.assertEqual(approved.status, PTKPChangeStatus.Status.WAITING_UPDATE)
        self.assertEqual(outcome.instance.status, ApprovalInstance.Status.APPROVED)

        rejected = self._change(employee=self.approver_employee)
        self._action(rejected, self.approver, "submit")
        self._action(rejected, self.approver, "reject", "Incorrect dependant status")
        rejected.refresh_from_db()
        self.assertEqual(rejected.status, PTKPChangeStatus.Status.REJECTED)
        self.assertEqual(rejected.rejection_reason, "Incorrect dependant status")
        self.assertTrue(
            ApprovalAction.objects.filter(
                instance__object_id=rejected.pk,
                action=ApprovalAction.Action.REJECT,
                reason="Incorrect dependant status",
            ).exists()
        )

    def test_non_approver_cannot_decide_and_missing_workflow_keeps_draft(self):
        change = self._change()
        self._action(change, self.requester, "submit")
        with self.assertRaisesMessage(ValidationError, "not an approver"):
            self._action(change, self.outsider, "approve")
        change.refresh_from_db()
        self.assertEqual(change.status, PTKPChangeStatus.Status.TO_APPROVE)

        other = self._change(employee=self.approver_employee)
        workflow = ApprovalWorkflow.objects.get(
            content_type__app_label="gs_hr_id",
            content_type__model="ptkpchangestatus",
        )
        workflow.active = False
        workflow.save(update_fields=["active", "updated_at"])
        try:
            with self.assertRaisesMessage(ValidationError, "No active Approval Workflow"):
                self._action(other, self.approver, "submit")
        finally:
            workflow.active = True
            workflow.save(update_fields=["active", "updated_at"])
        other.refresh_from_db()
        self.assertEqual(other.status, PTKPChangeStatus.Status.DRAFT)

    def test_effective_date_job_waits_then_updates_profile(self):
        change = self._change()
        self._action(change, self.requester, "submit")
        self._action(change, self.approver, "approve")

        early = apply_due_ptkp_changes(today=self.hr_year.date_start - timedelta(days=1))
        self.employee.indonesia_tax_profile.refresh_from_db()
        change.refresh_from_db()
        self.assertEqual(early, {"updated": 0, "has_more": False})
        self.assertEqual(self.employee.indonesia_tax_profile.ptkp, self.old_ptkp)
        self.assertEqual(change.status, PTKPChangeStatus.Status.WAITING_UPDATE)

        result = apply_due_ptkp_changes(today=self.hr_year.date_start)
        self.employee.indonesia_tax_profile.refresh_from_db()
        change.refresh_from_db()
        self.assertEqual(result, {"updated": 1, "has_more": False})
        self.assertEqual(self.employee.indonesia_tax_profile.ptkp, self.new_ptkp)
        self.assertEqual(change.status, PTKPChangeStatus.Status.UPDATED)

        retry = apply_due_ptkp_changes(today=self.hr_year.date_start)
        self.employee.indonesia_tax_profile.refresh_from_db()
        change.refresh_from_db()
        self.assertEqual(retry, {"updated": 0, "has_more": False})
        self.assertEqual(self.employee.indonesia_tax_profile.ptkp, self.new_ptkp)
        self.assertEqual(change.status, PTKPChangeStatus.Status.UPDATED)

    def test_effective_date_batch_rolls_back_when_any_profile_is_missing(self):
        first = self._change()
        self._action(first, self.requester, "submit")
        self._action(first, self.approver, "approve")

        second_user = get_user_model().objects.create_user(username="ptkp-rollback-second")
        second_user.groups.add(Group.objects.get(name="HR User"))
        second_employee = self._employee(
            self.company,
            "PTKP-ROLLBACK-SECOND",
            second_user,
            self.old_ptkp,
        )
        second = self._change(employee=second_employee)
        self._action(second, second_user, "submit")
        self._action(second, self.approver, "approve")
        EmployeeIndonesiaTaxProfile.objects.filter(employee=second_employee).delete()

        with self.assertRaisesMessage(
            ValidationError,
            "Every due PTKP change must resolve to one Indonesia Tax Information profile",
        ):
            apply_due_ptkp_changes(today=self.hr_year.date_start)

        self.employee.indonesia_tax_profile.refresh_from_db()
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(self.employee.indonesia_tax_profile.ptkp, self.old_ptkp)
        self.assertEqual(first.status, PTKPChangeStatus.Status.WAITING_UPDATE)
        self.assertEqual(second.status, PTKPChangeStatus.Status.WAITING_UPDATE)

    def test_self_service_scope_only_exposes_own_employee_request(self):
        own = self._change()
        foreign = self._change(employee=self.foreign_employee, hr_year=self.foreign_hr_year)

        scoped = scope_hr_queryset(self.requester, ENTITY, PTKPChangeStatus.objects.all())

        self.assertEqual(list(scoped.values_list("pk", flat=True)), [own.pk])
        self.assertNotIn(foreign.pk, scoped.values_list("pk", flat=True))
        for action in ("view", "add", "change", "delete"):
            self.assertTrue(can_hr_entity_action(self.requester, ENTITY, action))
        for action in ("view", "add", "change", "delete"):
            self.assertTrue(self.requester.has_perm(f"gs_hr_id.{action}_ptkpchangestatus"))

    def test_supervisor_scope_remains_self_only_not_managed_employee(self):
        supervisor_user = get_user_model().objects.create_user(username="ptkp-supervisor")
        supervisor_user.groups.add(Group.objects.get(name="HR Supervisor"))
        supervisor = self._employee(
            self.company,
            "PTKP-SUPERVISOR",
            supervisor_user,
            self.old_ptkp,
        )
        report_user = get_user_model().objects.create_user(username="ptkp-direct-report")
        report = self._employee(
            self.company,
            "PTKP-DIRECT-REPORT",
            report_user,
            self.old_ptkp,
        )
        report.supervisor = supervisor
        report.save(update_fields=["supervisor", "updated_at"])
        own = self._change(employee=supervisor)
        managed = self._change(employee=report)

        scoped = scope_hr_queryset(supervisor_user, ENTITY, PTKPChangeStatus.objects.all())

        self.assertEqual(list(scoped.values_list("pk", flat=True)), [own.pk])
        self.assertNotIn(managed.pk, scoped.values_list("pk", flat=True))

    def test_due_batch_query_count_does_not_grow_with_employee_count(self):
        next_year = self.hr_year.date_start.year
        for index in range(14):
            user = get_user_model().objects.create_user(username=f"ptkp-batch-{index}")
            employee = self._employee(
                self.company,
                f"PTKP-BATCH-{index}",
                user,
                self.old_ptkp,
            )
            change = PTKPChangeStatus.objects.create(
                employee=employee,
                hr_year=HRYear.objects.create(
                    company=self.company,
                    name=f"{next_year} Batch {index}",
                    date_start=date(next_year, 1, 1),
                    date_end=date(next_year, 12, 31),
                ),
                new_ptkp=self.new_ptkp,
            )
            PTKPChangeStatus.objects.filter(pk=change.pk).update(
                status=PTKPChangeStatus.Status.WAITING_UPDATE
            )

        with CaptureQueriesContext(connection) as small_queries:
            small = apply_due_ptkp_changes(today=self.hr_year.date_start, batch_size=2)
        with CaptureQueriesContext(connection) as large_queries:
            large = apply_due_ptkp_changes(today=self.hr_year.date_start, batch_size=12)

        self.assertEqual(small["updated"], 2)
        self.assertEqual(large["updated"], 12)
        self.assertTrue(small["has_more"])
        self.assertFalse(large["has_more"])
        self.assertEqual(len(small_queries), len(large_queries))

    def test_non_draft_records_cannot_be_edited_or_deleted_directly(self):
        change = self._change()
        self._action(change, self.requester, "submit")
        change.refresh_from_db()
        change.new_ptkp = self.old_ptkp
        with self.assertRaisesMessage(ValidationError, "only be changed while Draft"):
            change.save()
        with self.assertRaisesMessage(ValidationError, "Only Draft"):
            change.delete()


class PTKPReferenceFormatTests(SimpleTestCase):
    def test_reference_pattern_is_not_overly_permissive(self):
        pattern = re.compile(r"^PCS/[^/]+/\d{2}/\d{2}/\d{3,}$")
        self.assertFalse(pattern.fullmatch("PCS/HM/2027/01/1"))

    def test_daily_effective_date_schedule_is_owned_by_hr_indonesia(self):
        definition = settings.CELERY_BEAT_SCHEDULE["gs-hr-id-apply-due-ptkp-changes"]
        self.assertEqual(definition["task"], "gs_hr_id.apply_due_ptkp_changes")
        self.assertEqual(definition["schedule"], 86400.0)
