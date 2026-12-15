from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.http import Http404
from django.test import RequestFactory, TestCase
from django.urls import reverse

from core.models import Company, Employee
from modules.organization.models import UserOrganizationAccess

from .models import PreviousEmployerTaxInput
from .security import ensure_hr_indonesia_roles
from .services import transition_previous_employer_tax
from .views import previous_employer_attachment


ENTITY = "indonesia-previous-employer-tax-inputs"


class PreviousEmployerTaxInputParityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        ensure_hr_indonesia_roles()
        cls.company = Company.objects.create(code="PEI", name="Previous Employer Tests")
        cls.other_company = Company.objects.create(code="PEI-OTHER", name="Other Previous Employer")
        user_model = get_user_model()
        cls.manager = user_model.objects.create_user(username="pei-manager")
        cls.payroll_admin = user_model.objects.create_user(username="pei-payroll-admin")
        cls.hr_user = user_model.objects.create_user(username="pei-hr-user")
        cls.manager.groups.add(Group.objects.get(name="HR Manager"))
        cls.payroll_admin.groups.add(Group.objects.get(name="Payroll Admin"))
        cls.hr_user.groups.add(Group.objects.get(name="HR User"))
        cls.manager_employee = cls._employee(cls.company, "PEI-MANAGER", "Manager", cls.manager)
        cls.payroll_employee = cls._employee(
            cls.company,
            "PEI-PAYROLL",
            "Payroll Admin",
            cls.payroll_admin,
        )
        cls.hr_user_employee = cls._employee(
            cls.company,
            "PEI-SELF",
            "Self Service",
            cls.hr_user,
        )
        cls.employee = cls._employee(cls.company, "PEI-EMP", "Alpha Employee")
        cls.foreign_employee = cls._employee(
            cls.other_company,
            "PEI-FOREIGN",
            "Foreign Employee",
        )
        for user in (cls.manager, cls.payroll_admin):
            access = UserOrganizationAccess.objects.create(user=user, all_branches=True)
            access.companies.add(cls.company)

    @classmethod
    def _employee(cls, company, code, name, user=None):
        return Employee.objects.create(
            company=company,
            user=user,
            employee_id=code,
            name=name,
        )

    def _record(self, *, employee=None, company=None, year=2096, suffix="A", attachment=False):
        values = {
            "name": f"PEI-{year}-{suffix}",
            "employee": employee or self.employee,
            "company": company or self.company,
            "tax_year": year,
            "previous_employer_name": f"Previous Employer {suffix}",
            "previous_employer_npwp": "01.234.567.8-901.000",
            "previous_net_income": Decimal("40000000.00"),
            "previous_tax_withheld": Decimal("2000000.00"),
            "tax_certificate_no": f"CERT-{suffix}",
            "notes": "Reviewed source document.",
        }
        if attachment:
            values.update(
                attachment_name=f"certificate-{suffix}.pdf",
                attachment_content_type="application/pdf",
                attachment_content=b"%PDF-1.4 previous-employer-test",
            )
        return PreviousEmployerTaxInput.objects.create(**values)

    def test_lifecycle_preserves_audit_and_allows_draft_revision(self):
        """Test Case: AUTO-GS-HR-ID-PEI-001 | Full HMX lifecycle keeps audit evidence."""
        record = self._record()

        transition_previous_employer_tax(record, "confirm", self.manager)
        record.refresh_from_db()
        confirmed_at = record.confirmed_at
        self.assertEqual(record.status, PreviousEmployerTaxInput.Status.CONFIRMED)
        self.assertEqual(record.confirmed_by, self.manager)
        self.assertIsNotNone(confirmed_at)

        transition_previous_employer_tax(record, "cancel", self.payroll_admin)
        record.refresh_from_db()
        cancelled_at = record.cancelled_at
        self.assertEqual(record.status, PreviousEmployerTaxInput.Status.CANCELLED)
        self.assertEqual(record.cancelled_by, self.payroll_admin)
        self.assertIsNotNone(cancelled_at)

        transition_previous_employer_tax(record, "reset", self.manager)
        record.refresh_from_db()
        self.assertEqual(record.status, PreviousEmployerTaxInput.Status.DRAFT)
        self.assertEqual(record.confirmed_at, confirmed_at)
        self.assertEqual(record.cancelled_at, cancelled_at)
        self.assertEqual(record.confirmed_by, self.manager)
        self.assertEqual(record.cancelled_by, self.payroll_admin)

        record.previous_net_income = Decimal("55000000.00")
        record.save()
        transition_previous_employer_tax(record, "confirm", self.manager)
        record.refresh_from_db()
        self.assertEqual(record.status, PreviousEmployerTaxInput.Status.CONFIRMED)
        self.assertEqual(record.previous_net_income, Decimal("55000000.00"))

    def test_duplicate_confirmation_rolls_back_without_partial_audit(self):
        """Test Case: AUTO-GS-HR-ID-PEI-002 | Duplicate confirmation is atomic."""
        first = self._record(suffix="FIRST")
        second = self._record(suffix="SECOND")
        transition_previous_employer_tax(first, "confirm", self.manager)

        with self.assertRaises(ValidationError):
            transition_previous_employer_tax(second, "confirm", self.manager)

        second.refresh_from_db()
        self.assertEqual(second.status, PreviousEmployerTaxInput.Status.DRAFT)
        self.assertIsNone(second.confirmed_by)
        self.assertIsNone(second.confirmed_at)

    def test_workflow_service_rejects_self_service_actor_without_mutation(self):
        """Test Case: AUTO-GS-HR-ID-PEI-009 | Non-UI callers cannot bypass HMX role policy."""
        record = self._record(employee=self.hr_user_employee, suffix="DENIED")

        with self.assertRaisesMessage(ValidationError, "not authorized"):
            transition_previous_employer_tax(record, "confirm", self.hr_user)

        record.refresh_from_db()
        self.assertEqual(record.status, PreviousEmployerTaxInput.Status.DRAFT)
        self.assertIsNone(record.confirmed_by)
        self.assertIsNone(record.confirmed_at)

    def test_confirmed_business_data_and_attachment_are_immutable(self):
        """Test Case: AUTO-GS-HR-ID-PEI-003 | Confirmed evidence cannot be edited or deleted."""
        record = self._record(attachment=True)
        transition_previous_employer_tax(record, "confirm", self.manager)
        record.refresh_from_db()
        original_content = bytes(record.attachment_content)

        record.previous_net_income = Decimal("1.00")
        record.attachment_content = b"replacement"
        with self.assertRaisesMessage(ValidationError, "cannot be edited"):
            record.save()
        with self.assertRaisesMessage(ValidationError, "only be deleted while it is Draft"):
            record.delete()

        record.refresh_from_db()
        self.assertEqual(record.previous_net_income, Decimal("40000000.00"))
        self.assertEqual(bytes(record.attachment_content), original_content)

    def test_role_permissions_match_hmx_and_exclude_self_service_roles(self):
        """Test Case: AUTO-GS-HR-ID-PEI-004 | Only HMX payroll authorities receive CRUD access."""
        permissions = {
            f"gs_hr_id.{action}_previousemployertaxinput"
            for action in ("add", "change", "delete", "view")
        }
        user_model = get_user_model()
        for index, group_name in enumerate(
            ("HR Super User", "HR Manager", "HR Administrator", "Payroll Admin")
        ):
            user = user_model.objects.create_user(username=f"pei-authority-{index}")
            user.groups.add(Group.objects.get(name=group_name))
            for permission in permissions:
                self.assertTrue(user.has_perm(permission), f"{group_name} lacks {permission}")

        for index, group_name in enumerate(("HR Supervisor", "HR User")):
            user = user_model.objects.create_user(username=f"pei-restricted-{index}")
            user.groups.add(Group.objects.get(name=group_name))
            for permission in permissions:
                self.assertFalse(user.has_perm(permission), f"{group_name} unexpectedly has {permission}")

    def test_attachment_requires_role_policy_and_company_scope(self):
        """Test Case: AUTO-GS-HR-ID-PEI-005 | Attachment download enforces role and company boundaries."""
        own = self._record(attachment=True)
        self_record = self._record(
            employee=self.hr_user_employee,
            attachment=True,
            suffix="SELF",
        )
        foreign = self._record(
            employee=self.foreign_employee,
            company=self.other_company,
            attachment=True,
            suffix="FOREIGN",
        )
        self.hr_user.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="gs_hr_id",
                codename="view_previousemployertaxinput",
            )
        )

        denied_request = RequestFactory().get(
            reverse("gs_hr_id_previous_employer_attachment", args=[self_record.pk])
        )
        denied_request.user = self.hr_user
        denied = previous_employer_attachment(denied_request, self_record.pk)
        self.assertEqual(denied.status_code, 403)

        allowed_request = RequestFactory().get(
            reverse("gs_hr_id_previous_employer_attachment", args=[own.pk])
        )
        allowed_request.user = self.manager
        allowed = previous_employer_attachment(allowed_request, own.pk)
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(allowed.content, b"%PDF-1.4 previous-employer-test")
        self.assertEqual(allowed["X-Content-Type-Options"], "nosniff")
        foreign_request = RequestFactory().get(
            reverse("gs_hr_id_previous_employer_attachment", args=[foreign.pk])
        )
        foreign_request.user = self.manager
        with self.assertRaises(Http404):
            previous_employer_attachment(foreign_request, foreign.pk)

    def test_draft_can_be_deleted_but_confirmed_record_is_retained(self):
        """Test Case: AUTO-GS-HR-ID-PEI-006 | Delete follows the HMX draft-only rule."""
        draft = self._record(suffix="DRAFT")
        confirmed = self._record(year=2097, suffix="CONFIRMED")
        transition_previous_employer_tax(confirmed, "confirm", self.manager)
        self.client.force_login(self.manager)

        response = self.client.post(reverse("entity_delete", args=[ENTITY, draft.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(PreviousEmployerTaxInput.objects.filter(pk=draft.pk).exists())

        response = self.client.post(reverse("entity_delete", args=[ENTITY, confirmed.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(PreviousEmployerTaxInput.objects.filter(pk=confirmed.pk).exists())

    def test_workflow_actions_render_in_standard_command_bar(self):
        """Test Case: AUTO-GS-HR-ID-PEI-007 | State-specific actions use the standard top command bar."""
        record = self._record(attachment=True)
        self.client.force_login(self.manager)
        edit_url = reverse("entity_edit", args=[ENTITY, record.pk])

        draft_response = self.client.get(edit_url)
        self.assertEqual(draft_response.status_code, 200)
        self.assertContains(draft_response, "data-record-commandbar")
        self.assertContains(
            draft_response,
            reverse("document_action", args=[ENTITY, record.pk, "confirm"]),
        )
        self.assertNotContains(
            draft_response,
            reverse("document_action", args=[ENTITY, record.pk, "cancel"]),
        )

        self.client.post(reverse("document_action", args=[ENTITY, record.pk, "confirm"]))
        record.refresh_from_db()
        self.assertEqual(record.status, PreviousEmployerTaxInput.Status.CONFIRMED)
        confirmed_response = self.client.get(edit_url)
        self.assertContains(confirmed_response, "Locked · Confirmed")
        self.assertContains(
            confirmed_response,
            reverse("document_action", args=[ENTITY, record.pk, "cancel"]),
        )
        self.assertContains(
            confirmed_response,
            reverse("gs_hr_id_previous_employer_attachment", args=[record.pk]),
        )

    def test_npwp_capacity_and_default_order_match_hmx(self):
        """Test Case: AUTO-GS-HR-ID-PEI-008 | NPWP/NIK capacity and newest-first order match HMX."""
        long_identity = "NPWP-NIK-" + ("9" * 55)
        first = self._record(suffix="ORDER-FIRST")
        newest_employee = self._employee(
            self.company,
            "PEI-ORDER",
            "Zulu Employee",
        )
        newest = self._record(
            employee=newest_employee,
            suffix="ORDER-NEWEST",
        )
        newest.previous_employer_npwp = long_identity
        newest.save()

        ordered_ids = list(
            PreviousEmployerTaxInput.objects.filter(pk__in=[first.pk, newest.pk]).values_list(
                "pk", flat=True
            )
        )
        self.assertEqual(len(long_identity), 64)
        self.assertEqual(ordered_ids, [newest.pk, first.pk])
