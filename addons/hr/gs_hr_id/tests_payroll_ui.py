from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.db import connection
from django.test import RequestFactory, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.models import Company, Employee
from modules.hr.access import PAYROLL_ADMIN
from modules.hr.models import Payslip, PayslipLine
from modules.organization.models import UserOrganizationAccess

from .models import (
    IndonesiaAnnualTaxSummary,
    PayslipIndonesiaTaxSnapshot,
    PayslipNaturaSnapshot,
    TaxNaturaCategory,
)
from .payroll_ui import payslip_indonesia_detail_context


class IndonesiaPayslipUITests(TestCase):
    """Database-backed payslip UI parity coverage.

    ID                     | Cat.       | Actor         | Given / When / Then
    AUTO-GS-HR-ID-UI-001   | regression | Payroll Admin | Tax snapshot renders method, TER, Natura, and prior employer evidence.
    AUTO-GS-HR-ID-UI-002   | edge       | Payroll Admin | Missing snapshot keeps the Tax tab and renders an explicit empty state.
    AUTO-GS-HR-ID-UI-003   | regression | Payroll Admin | Final period renders equalization, reason, details, and progression.
    AUTO-GS-HR-ID-UI-004   | negative   | Payroll Admin | A foreign-company payslip remains outside the accessible scope.
    AUTO-GS-HR-ID-UI-005   | scale      | System        | Context query count stays fixed for 2 versus 12 history rows.
    AUTO-GS-HR-ID-UI-006   | edge       | System        | Interactive history is capped at 100 rows with an overflow notice.
    """

    @classmethod
    def setUpTestData(cls):
        cls.manager = get_user_model().objects.create_superuser(
            username="indonesia-payslip-ui-manager",
            email="indonesia-payslip-ui@example.test",
            password="safe-test-password",
        )
        cls.company = Company.objects.create(code="ID-UI", name="Indonesia Payslip UI")
        cls.foreign_company = Company.objects.create(code="ID-UI-X", name="Foreign Payslip UI")
        manager_branch = cls.company.branches.get(is_main=True)
        manager_access = UserOrganizationAccess.objects.create(
            user=cls.manager,
            default_company=cls.company,
            default_branch=manager_branch,
        )
        manager_access.companies.add(cls.company)
        manager_access.branches.add(manager_branch)
        cls.natura_category = TaxNaturaCategory.objects.create(
            company=cls.company,
            code="NATURA_UI",
            name="Natura UI",
            maximum_non_taxable_amount=Decimal("250000"),
        )

    @classmethod
    def _employee(cls, suffix, *, company=None):
        company = company or cls.company
        return Employee.objects.create(
            company=company,
            employee_id=f"ID-UI-{suffix}",
            name=f"Indonesia UI Employee {suffix}",
            join_date=date(2026, 1, 1),
        )

    @classmethod
    def _payslip(
        cls,
        suffix,
        *,
        employee=None,
        company=None,
        status=Payslip.Status.APPROVED,
        period_end=date(2026, 1, 31),
    ):
        company = company or cls.company
        employee = employee or cls._employee(suffix, company=company)
        return Payslip.objects.create(
            employee=employee,
            company=company,
            number=f"PS-ID-UI-{suffix}",
            period_start=period_end.replace(day=1),
            period_end=period_end,
            currency="IDR",
            status=status,
        )

    @staticmethod
    def _line(payslip, suffix, *, group, amount, sequence):
        return PayslipLine.objects.create(
            payslip=payslip,
            employee=payslip.employee,
            sequence=sequence,
            component_code=f"UI_{suffix}",
            name=f"UI {suffix}",
            line_group=group,
            amount=Decimal(amount),
            currency="IDR",
        )

    @staticmethod
    def _snapshot(payslip, **overrides):
        values = {
            "payslip": payslip,
            "tax_calculation_method": "gross",
            "ptkp_status": "TK/0",
            "ter_rate": Decimal("5"),
            "taxable_bruto": Decimal("5000000"),
            "tax_amount": Decimal("250000"),
            "previous_employer_name": "Previous Employer Ltd",
            "previous_employer_npwp": "1234567890123456",
            "previous_net_income": Decimal("12000000"),
            "previous_tax_withheld": Decimal("600000"),
            "previous_tax_certificate_no": "CERT-UI-001",
        }
        values.update(overrides)
        return PayslipIndonesiaTaxSnapshot.objects.create(**values)

    def _get_tab(self, payslip, tab):
        self.client.force_login(self.manager)
        return self.client.get(
            reverse("entity_edit", kwargs={"entity": "payslips", "pk": payslip.pk}),
            {"tab": tab},
        )

    def test_tax_information_renders_snapshot_natura_and_previous_employer(self):
        """Test Case: AUTO-GS-HR-ID-UI-001 | render complete immutable tax evidence."""
        payslip = self._payslip("TAX")
        self._line(
            payslip,
            "BASIC",
            group=PayslipLine.LineGroup.EARNING,
            amount="5000000",
            sequence=10,
        )
        natura_line = self._line(
            payslip,
            "NATURA",
            group=PayslipLine.LineGroup.EARNING,
            amount="1000000",
            sequence=20,
        )
        self._snapshot(payslip)
        PayslipNaturaSnapshot.objects.create(
            payslip_line=natura_line,
            employee=payslip.employee,
            company=self.company,
            natura_category=self.natura_category,
            component_code=natura_line.component_code,
            component_name=natura_line.name,
            natura_category_code=self.natura_category.code,
            natura_category_name=self.natura_category.name,
            limit_period=TaxNaturaCategory.LimitPeriod.MONTHLY,
            gross_amount=Decimal("1000000"),
            exempt_amount=Decimal("250000"),
            taxable_amount=Decimal("750000"),
            limit_before=Decimal("250000"),
            limit_after=Decimal("0"),
        )

        response = self._get_tab(payslip, "indonesia-tax")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Calculation Method")
        self.assertContains(response, "Gross")
        self.assertContains(response, "Natura Breakdown")
        self.assertEqual(
            response.context["indonesia_natura_summary"],
            {
                "gross": Decimal("1000000"),
                "exempt": Decimal("250000"),
                "taxable": Decimal("750000"),
            },
        )
        self.assertContains(response, "Previous Employer Ltd")
        self.assertContains(response, "CERT-UI-001")

    def test_tax_information_tab_has_empty_state_without_snapshot(self):
        """Test Case: AUTO-GS-HR-ID-UI-002 | keep Tax Information discoverable when empty."""
        payslip = self._payslip("EMPTY", status=Payslip.Status.DRAFT)

        response = self._get_tab(payslip, "indonesia-tax")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tax Information")
        self.assertContains(response, "No Indonesia tax information for this payslip.")
        self.assertNotContains(response, "Annual Tax Summary")

    def test_final_period_renders_equalization_reason_details_and_progression(self):
        """Test Case: AUTO-GS-HR-ID-UI-003 | render final annual tax evidence."""
        payslip = self._payslip("FINAL", status=Payslip.Status.FINALIZED)
        self._line(
            payslip,
            "BASIC",
            group=PayslipLine.LineGroup.EARNING,
            amount="120000000",
            sequence=10,
        )
        self._line(
            payslip,
            "FINAL_TAX",
            group=PayslipLine.LineGroup.TAX,
            amount="-150000",
            sequence=20,
        )
        self._snapshot(payslip, tax_amount=Decimal("-150000"))
        summary = IndonesiaAnnualTaxSummary.objects.create(
            employee=payslip.employee,
            company=self.company,
            tax_year=2026,
            status=IndonesiaAnnualTaxSummary.Status.FINALIZED,
            previous_employer_net_income=Decimal("12000000"),
            previous_employer_tax_withheld=Decimal("600000"),
            ptkp_status_snapshot="TK/0",
            ptkp_amount_snapshot=Decimal("54000000"),
            months_count=12,
            gross_total=Decimal("132000000"),
            occupational_expense_total=Decimal("6000000"),
            deductible_contribution_total=Decimal("3000000"),
            net_fiscal_income=Decimal("123000000"),
            pkp_amount=Decimal("69000000"),
            final_tax_due=Decimal("2850000"),
            current_tax_paid_before_final=Decimal("3000000"),
            final_period_tax_correction=Decimal("-150000"),
            tax_overpayment=Decimal("150000"),
            final_tax_reason="december",
        )
        summary.source_payslips.add(payslip)

        response = self._get_tab(payslip, "annual-tax")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Final Tax Period")
        self.assertContains(response, "December")
        self.assertContains(response, "Annual Equalization Statement")
        self.assertContains(response, "Annual Tax Computation Breakdown")
        self.assertContains(response, "Previous Employer Net Income")
        self.assertContains(response, "overpayment refunded")
        self.assertContains(response, "Monthly Tax Progression")
        self.assertContains(response, payslip.number)

    def test_payroll_admin_cannot_open_foreign_company_payslip(self):
        """Test Case: AUTO-GS-HR-ID-UI-004 | enforce company scope on payslip UI."""
        user = get_user_model().objects.create_user(
            username="scoped-payslip-ui-admin",
            password="safe-test-password",
        )
        user.groups.add(Group.objects.get_or_create(name=PAYROLL_ADMIN)[0])
        user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="gsshop_hr",
            codename__in=("view_payslip", "change_payslip"),
        ))
        branch = self.company.branches.get(is_main=True)
        access = UserOrganizationAccess.objects.create(
            user=user,
            default_company=self.company,
            default_branch=branch,
        )
        access.companies.add(self.company)
        access.branches.add(branch)
        own = self._payslip("OWN")
        foreign = self._payslip("FOREIGN", company=self.foreign_company)

        self.client.force_login(user)
        own_response = self.client.get(
            reverse("entity_edit", kwargs={"entity": "payslips", "pk": own.pk})
        )
        foreign_response = self.client.get(
            reverse("entity_edit", kwargs={"entity": "payslips", "pk": foreign.pk})
        )

        self.assertEqual(own_response.status_code, 200)
        self.assertEqual(foreign_response.status_code, 404)

    def _history_fixture(self, suffix, count):
        employee = self._employee(suffix)
        payslips = []
        for index in range(count):
            payslip = self._payslip(
                f"{suffix}-{index:03d}",
                employee=employee,
                status=Payslip.Status.APPROVED,
            )
            self._line(
                payslip,
                f"BASIC-{index:03d}",
                group=PayslipLine.LineGroup.EARNING,
                amount="1000",
                sequence=10,
            )
            self._line(
                payslip,
                f"TAX-{index:03d}",
                group=PayslipLine.LineGroup.TAX,
                amount="50",
                sequence=20,
            )
            payslips.append(payslip)
        self._snapshot(payslips[-1], taxable_bruto=Decimal("1000"), tax_amount=Decimal("50"))
        return payslips[-1]

    def test_context_query_count_is_fixed_for_two_and_twelve_history_rows(self):
        """Test Case: AUTO-GS-HR-ID-UI-005 | avoid per-payslip UI history queries."""
        small = self._history_fixture("QUERY-SMALL", 2)
        large = self._history_fixture("QUERY-LARGE", 12)
        request = RequestFactory().get("/?tab=annual-tax")

        with CaptureQueriesContext(connection) as small_queries:
            payslip_indonesia_detail_context(
                request,
                small,
                {"payslip_component_lines": []},
            )
        with CaptureQueriesContext(connection) as large_queries:
            payslip_indonesia_detail_context(
                request,
                large,
                {"payslip_component_lines": []},
            )

        self.assertEqual(len(small_queries), len(large_queries))

    def test_context_caps_monthly_progression_at_one_hundred_rows(self):
        """Test Case: AUTO-GS-HR-ID-UI-006 | cap interactive tax progression history."""
        payslip = self._history_fixture("BOUNDARY", 101)

        context = payslip_indonesia_detail_context(
            RequestFactory().get("/?tab=annual-tax"),
            payslip,
            {"payslip_component_lines": []},
        )

        self.assertEqual(len(context["indonesia_tax_summary"]["monthly_slips"]), 100)
        self.assertTrue(context["indonesia_tax_summary"]["monthly_slips_has_more"])
