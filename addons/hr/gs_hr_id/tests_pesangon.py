from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.models import Company, Employee
from modules.hr.models import (
    EmploymentContract,
    PayrollPeriod,
    Payslip,
    SalaryComponent,
    SalaryPackage,
    SalaryPackageLine,
    SalaryPayslipType,
)

from .models import (
    PesangonCalculationVersion,
    PesangonDocumentSequence,
    PesangonPayslip,
    PesangonTaxBracket,
    PesangonUpmkSetting,
)
from .pesangon import (
    calculate_pesangon,
    calculate_pesangon_batch,
    compute_pesangon,
    ensure_pesangon_setting,
    finalize_pesangon,
    progressive_final_tax,
)


def _brackets(*, unlimited=True):
    return [
        {"income_start": 0, "income_end": 50_000_000, "tax_rate": 0, "is_unlimited": False},
        {"income_start": 50_000_001, "income_end": 100_000_000, "tax_rate": 5, "is_unlimited": False},
        {"income_start": 100_000_001, "income_end": 500_000_000, "tax_rate": 15, "is_unlimited": False},
        {
            "income_start": 500_000_001,
            "income_end": None if unlimited else 999_999_999_999,
            "tax_rate": 25,
            "is_unlimited": unlimited,
        },
    ]


class PesangonCalculationTests(SimpleTestCase):
    def test_hmx_base_case(self):
        result = compute_pesangon({
            "join_date": date(2020, 1, 15),
            "termination_date": date(2025, 8, 31),
            "wage_base": 12_000_000,
            "termination_factor": 1,
            "component_amounts": {"BASIC": 12_000_000},
            "pesangon_lines": [
                {"years_of_service": 0, "value": 1, "component_codes": ["BASIC"]},
                {"years_of_service": 5, "value": 6, "component_codes": ["BASIC"]},
                {"years_of_service": 6, "value": 7, "component_codes": ["BASIC"]},
            ],
            "upmk_lines": [
                {"years_of_service": 0, "value": 1, "component_codes": ["BASIC"]},
                {"years_of_service": 3, "value": 2, "component_codes": ["BASIC"]},
            ],
            "tax_brackets": _brackets(),
        })

        self.assertEqual(result["service_years"], 5)
        self.assertEqual(result["pesangon_gross"], Decimal("72000000.00"))
        self.assertEqual(result["upmk_gross"], Decimal("24000000.00"))
        self.assertEqual(result["gross_separation"], Decimal("96000000.00"))
        self.assertEqual(result["pph21_final"], Decimal("2300000"))
        self.assertEqual(result["net_payable"], Decimal("93700000.00"))

    def test_tax_boundaries_match_hmx(self):
        self.assertEqual(progressive_final_tax(50_000_000, _brackets())[0], 0)
        self.assertEqual(progressive_final_tax(100_000_000, _brackets())[0], 2_500_000)
        self.assertEqual(progressive_final_tax(500_000_000, _brackets())[0], 62_500_000)
        self.assertEqual(progressive_final_tax(600_000_000, _brackets())[0], 87_500_000)

    def test_tax_configuration_rejects_gaps_and_uncovered_gross(self):
        gap = _brackets()
        gap[1]["income_start"] = 50_000_002
        with self.assertRaisesMessage(ValidationError, "contiguous"):
            progressive_final_tax(100_000_000, gap)
        with self.assertRaisesMessage(ValidationError, "do not cover"):
            progressive_final_tax(1_000_000_000_000, _brackets(unlimited=False))


class PesangonWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(
            code="PES-ID",
            name="Pesangon Indonesia",
            currency="IDR",
        )
        for sequence, income_start, income_end, tax_rate in (
            (1, "0", "50000000", "0"),
            (2, "50000001", "100000000", "5"),
            (3, "100000001", "500000000", "15"),
            (4, "500000001", "999999999999", "25"),
        ):
            PesangonTaxBracket.objects.create(
                sequence=sequence,
                income_start=Decimal(income_start),
                income_end=Decimal(income_end),
                tax_rate=Decimal(tax_rate),
            )
        SalaryPayslipType.objects.create(
            code="PESANGON",
            name="Pesangon & UPMK",
            sequence=90,
            active=True,
            is_flexible=False,
        )
        cls.employee = Employee.objects.create(
            company=cls.company,
            employee_id="PES-001",
            name="Pesangon Employee",
            join_date=date(2020, 1, 15),
        )
        cls.actor = get_user_model().objects.create_superuser(
            username="pesangon-admin",
            email="pesangon-admin@example.test",
            password="safe-test-password",
        )
        cls.basic = SalaryComponent.objects.create(
            company=cls.company,
            code="BASIC",
            name="Basic Salary",
            component_type=SalaryComponent.ComponentType.EARNING,
            category=SalaryComponent.Category.BASIC,
            payslip_category=SalaryComponent.PayslipCategory.INCOME,
            taxable=True,
            sequence=10,
        )
        cls.package = SalaryPackage.objects.create(
            company=cls.company,
            code="PESANGON",
            name="Pesangon Package",
            base_salary=Decimal("12000000"),
        )
        SalaryPackageLine.objects.create(
            salary_package=cls.package,
            sequence=10,
            component=cls.basic,
        )
        cls.contract = EmploymentContract.objects.create(
            employee=cls.employee,
            company=cls.company,
            contract_type=EmploymentContract.ContractType.PERMANENT,
            start_date=date(2020, 1, 15),
            end_date=date(2025, 8, 31),
            base_salary=Decimal("12000000"),
            status=EmploymentContract.Status.EXPIRED,
            pesangon_package=cls.package,
        )
        cls.period = PayrollPeriod.objects.create(
            company=cls.company,
            name="August 2025",
            code="2025-08",
            date_start=date(2025, 8, 1),
            date_end=date(2025, 8, 31),
            cutoff_date=date(2025, 8, 31),
            status=PayrollPeriod.Status.OPEN,
        )

    def _document(self, **overrides):
        values = {
            "company": self.company,
            "employee": self.employee,
            "contract": self.contract,
            "period": self.period,
            "termination_date": date(2025, 8, 31),
        }
        values.update(overrides)
        return PesangonPayslip.objects.create(**values)

    def _employee_contract(self, suffix, *, with_contract=True):
        employee = Employee.objects.create(
            company=self.company,
            employee_id=f"PES-{suffix}",
            name=f"Pesangon Employee {suffix}",
            join_date=date(2020, 1, 15),
        )
        if not with_contract:
            return employee, None
        contract = EmploymentContract.objects.create(
            employee=employee,
            company=self.company,
            contract_type=EmploymentContract.ContractType.PERMANENT,
            start_date=date(2020, 1, 15),
            end_date=date(2025, 8, 31),
            base_salary=Decimal("12000000"),
            status=EmploymentContract.Status.EXPIRED,
            pesangon_package=self.package,
        )
        return employee, contract

    def test_default_setting_and_calculation_match_the_hmx_result(self):
        document = calculate_pesangon(self._document(), self.actor)

        self.assertEqual(document.state, PesangonPayslip.State.CALCULATED)
        self.assertEqual(document.service_years, 5)
        self.assertEqual(document.service_months, 7)
        self.assertEqual(document.pesangon_amount, Decimal("72000000.00"))
        self.assertEqual(document.upmk_amount, Decimal("24000000.00"))
        self.assertEqual(document.pph21_final, Decimal("2300000"))
        self.assertEqual(document.net_payable, Decimal("93700000.00"))
        self.assertEqual(document.lines.filter(revision=1).count(), 5)
        self.assertEqual(document.tax_bracket_lines.filter(revision=1).count(), 2)
        setting = PesangonUpmkSetting.objects.get(company=self.company, active=True)
        self.assertEqual(setting.pesangon_lines.count(), 9)
        self.assertEqual(setting.upmk_lines.count(), 9)

    def test_recalculation_preserves_prior_versions_and_lines(self):
        document = calculate_pesangon(self._document(), self.actor)
        first_version = document.calculation_versions.get(revision=1)

        document = calculate_pesangon(document, self.actor)

        self.assertEqual(document.calculation_revision, 2)
        self.assertEqual(document.calculation_versions.count(), 2)
        self.assertEqual(document.lines.count(), 10)
        self.assertTrue(document.lines.filter(revision=1).exists())
        first_version.snapshot = {"changed": True}
        with self.assertRaisesMessage(ValidationError, "immutable"):
            first_version.save()

    def test_manual_override_requires_a_reason_without_consuming_a_number(self):
        with self.assertRaisesMessage(ValidationError, "Override Reason"):
            self._document(override_wage_base=Decimal("13000000"))

        self.assertFalse(PesangonPayslip.objects.exists())

    def test_finalize_is_idempotent_and_disburse_receives_payment_reference(self):
        document = calculate_pesangon(self._document(), self.actor)
        document = finalize_pesangon(document, self.actor)
        payslip_id = document.generated_payslip_id

        document = finalize_pesangon(document, self.actor)
        self.assertEqual(document.generated_payslip_id, payslip_id)
        payslip = Payslip.objects.get(pk=payslip_id)
        self.assertEqual(payslip.status, Payslip.Status.FINALIZED)
        self.assertTrue(payslip.locked)
        self.assertEqual(payslip.net_salary, Decimal("93700000.00"))
        self.assertEqual(payslip.lines.count(), 5)

        self.client.force_login(self.actor)
        response = self.client.post(
            reverse(
                "document_action",
                kwargs={
                    "entity": "indonesia-pesangon-payslips",
                    "pk": document.pk,
                    "action": "disburse",
                },
            ),
            {"reason": "BANK-PES-2025-0001"},
        )

        self.assertEqual(response.status_code, 302)
        document.refresh_from_db()
        payslip.refresh_from_db()
        self.assertEqual(document.state, PesangonPayslip.State.DISBURSED)
        self.assertEqual(document.payment_reference, "BANK-PES-2025-0001")
        self.assertEqual(payslip.status, Payslip.Status.DISBURSED)

    def test_seeded_tax_brackets_and_payslip_type_are_available(self):
        self.assertEqual(PesangonTaxBracket.objects.filter(active=True).count(), 4)
        self.assertTrue(
            Payslip._meta.get_field("payslip_type").remote_field.model.objects.filter(
                code="PESANGON",
                active=True,
            ).exists()
        )

    def test_setting_creation_is_idempotent(self):
        first, first_components = ensure_pesangon_setting(self.company)
        second, second_components = ensure_pesangon_setting(self.company)

        self.assertEqual(first.pk, second.pk)
        self.assertEqual(set(first_components), set(second_components))
        self.assertEqual(PesangonUpmkSetting.objects.filter(company=self.company).count(), 1)

    def test_mass_calculation_reports_setup_errors_and_creates_valid_rows(self):
        valid_employee, _contract = self._employee_contract("MASS-VALID")
        invalid_employee, _contract = self._employee_contract("MASS-INVALID", with_contract=False)

        results = calculate_pesangon_batch(
            company=self.company,
            employee_ids=[valid_employee.pk, invalid_employee.pk],
            actor=self.actor,
        )

        result_by_employee = {row["employee"].pk: row for row in results}
        self.assertEqual(result_by_employee[valid_employee.pk]["status"], "calculated")
        self.assertEqual(result_by_employee[invalid_employee.pk]["status"], "error")
        document = result_by_employee[valid_employee.pk]["payslip"]
        self.assertEqual(document.lines.count(), 5)
        self.assertEqual(document.calculation_versions.count(), 1)
        self.assertEqual(document.net_payable, Decimal("93700000.00"))

    def test_mass_calculation_query_count_does_not_grow_with_employee_batch(self):
        one_employee = self._employee_contract("MASS-ONE")[0]
        batch_employees = [
            self._employee_contract(f"MASS-{index}")[0]
            for index in range(5)
        ]
        ensure_pesangon_setting(self.company)
        PesangonDocumentSequence.objects.create(
            company=self.company,
            year=2025,
            next_value=1,
        )

        with CaptureQueriesContext(connection) as one_queries:
            calculate_pesangon_batch(
                company=self.company,
                employee_ids=[one_employee.pk],
                actor=self.actor,
            )
        with CaptureQueriesContext(connection) as batch_queries:
            calculate_pesangon_batch(
                company=self.company,
                employee_ids=[employee.pk for employee in batch_employees],
                actor=self.actor,
            )

        self.assertEqual(
            len(batch_queries),
            len(one_queries),
            "Mass Pesangon query count must remain constant as the employee batch grows.",
        )

    def test_mass_calculation_view_is_permission_scoped(self):
        employee = self._employee_contract("MASS-UI")[0]
        self.client.force_login(self.actor)

        response = self.client.post(
            reverse("gs_hr_id_mass_calculate_pesangon"),
            {"company": self.company.pk, "employees": [employee.pk]},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Mass calculation result")
        self.assertContains(response, employee.name)


class PesangonEntityConfigTests(SimpleTestCase):
    def test_audit_entities_are_read_only(self):
        from .entity_config import ENTITY_CONFIG

        for entity in (
            "indonesia-pesangon-lines",
            "indonesia-pesangon-tax-lines",
            "indonesia-pesangon-calculation-versions",
            "indonesia-pesangon-override-logs",
        ):
            self.assertFalse(ENTITY_CONFIG[entity]["creatable"])
            self.assertFalse(ENTITY_CONFIG[entity]["editable"])
            self.assertFalse(ENTITY_CONFIG[entity]["deletable"])

        self.assertIs(
            ENTITY_CONFIG["indonesia-pesangon-calculation-versions"]["model"],
            PesangonCalculationVersion,
        )
