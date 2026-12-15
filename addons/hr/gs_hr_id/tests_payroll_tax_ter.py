from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.models.deletion import ProtectedError
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from core.models import Company, Employee
from modules.hr.models import (
    ApprovalStatus,
    CompensationBenefit,
    CompensationBenefitLine,
    ContractType,
    EmploymentContract,
    PayrollPeriod,
    PayrollRun,
    PayrollRunPreviewComponent,
    PayrollRunPreviewLine,
    Payslip,
    PayslipLine,
    SalaryComponent,
)
from modules.hr.payroll_runs import (
    check_payroll_run,
    process_payroll_generation_batch,
    process_payroll_preview_batch,
    start_payroll_generation,
    start_payroll_preview,
)

from .models import (
    EmployeeIndonesiaTaxProfile,
    IndonesiaPayrollTaxSetting,
    PayslipIndonesiaTaxSnapshot,
    TaxPTKP,
    TaxTERCategory,
    TaxTERRate,
)
from .services import PPH21_TER_ALLOWANCE_CODE, PPH21_TER_CODE, TAX_SOURCE_MODEL


class IndonesiaPayrollTaxRunTests(TestCase):
    """Database-backed parity coverage for the monthly gross TER payroll path."""

    def setUp(self):
        self.manager = get_user_model().objects.create_superuser(
            username="ter-payroll-manager",
            email="ter-payroll@example.test",
            password="test-password-123",
        )
        self.company = Company.objects.create(
            code="TER",
            name="Indonesia TER Payroll",
            currency="IDR",
        )
        self.other_company = Company.objects.create(
            code="TRX",
            name="Other TER Payroll",
            currency="IDR",
        )
        self.contract_type = ContractType.objects.create(
            company=self.company,
            code="permanent",
            name="Permanent",
        )
        self.period = PayrollPeriod.objects.create(
            company=self.company,
            name="January 2026 TER",
            code="TER-2026-01",
            date_start=date(2026, 1, 1),
            date_end=date(2026, 1, 31),
            cutoff_date=date(2026, 1, 31),
            status=PayrollPeriod.Status.OPEN,
        )
        IndonesiaPayrollTaxSetting.objects.create(company=self.company, active=True)
        self.ptkp = TaxPTKP.objects.create(name="TK/TER", amount=Decimal("54000000"))
        self.ter_category = TaxTERCategory.objects.create(code="T", name="TER Test")
        self.ter_rate = TaxTERRate.objects.create(
            category=self.ter_category,
            bruto_income_from=Decimal("0"),
            bruto_income_to=None,
            ter_rate=Decimal("5"),
            active=True,
        )
        self.ter_rate.ptkps.add(self.ptkp)
        self.pph21_component = self._tax_component(self.company)
        self.pph21_allowance_component = self._tax_component(
            self.company,
            code=PPH21_TER_ALLOWANCE_CODE,
        )

    @staticmethod
    def _tax_component(company, *, code=PPH21_TER_CODE):
        is_allowance = code == PPH21_TER_ALLOWANCE_CODE
        return SalaryComponent.objects.create(
            company=company,
            code=code,
            name="PPh21 TER Allowance" if is_allowance else "PPh21 TER",
            component_type=(
                SalaryComponent.ComponentType.EARNING
                if is_allowance
                else SalaryComponent.ComponentType.DEDUCTION
            ),
            category=(
                SalaryComponent.Category.ALLOWANCE
                if is_allowance
                else SalaryComponent.Category.TAX
            ),
            payslip_category=(
                SalaryComponent.PayslipCategory.INCOME
                if is_allowance
                else SalaryComponent.PayslipCategory.DEDUCTION
            ),
            source_type=SalaryComponent.SourceType.SYSTEM_CALCULATED,
            computation_mode=SalaryComponent.ComputationMode.PAYROLL_RUN,
            sequence=240 if is_allowance else 250,
            taxable=is_allowance,
            active=True,
        )

    def _employee(
        self,
        number,
        *,
        salary=Decimal("5000000"),
        method=EmployeeIndonesiaTaxProfile.TaxCalculationMethod.GROSS,
    ):
        employee = Employee.objects.create(
            company=self.company,
            employee_id=f"TER-{number:03d}",
            name=f"TER Employee {number:03d}",
            join_date=self.period.date_start,
        )
        contract = EmploymentContract.objects.create(
            employee=employee,
            number=f"TER-CONTRACT-{number:03d}",
            contract_type=self.contract_type,
            start_date=self.period.date_start,
            base_salary=salary,
            status=EmploymentContract.Status.ACTIVE,
        )
        CompensationBenefit.objects.create(
            employee=employee,
            contract=contract,
            effective_date=self.period.date_start,
            basic_salary=salary,
            status=ApprovalStatus.APPROVED,
        )
        EmployeeIndonesiaTaxProfile.objects.create(
            employee=employee,
            ptkp=self.ptkp,
            tax_calculation_method=method,
        )
        return employee

    def _salary_component(
        self,
        code,
        *,
        category,
        payslip_category,
        taxable,
        tax_method=SalaryComponent.TaxMethod.GROSS,
        contribution_category=SalaryComponent.ContributionCategory.NONE,
        sequence=10,
    ):
        return SalaryComponent.objects.create(
            company=self.company,
            code=code,
            name=code.replace("_", " ").title(),
            category=category,
            payslip_category=payslip_category,
            taxable=taxable,
            tax_method=tax_method,
            contribution_category=contribution_category,
            sequence=sequence,
        )

    @staticmethod
    def _compensation_lines(employee, rows):
        benefit = CompensationBenefit.objects.get(employee=employee)
        for sequence, (component, category, amount) in enumerate(rows, start=1):
            CompensationBenefitLine.objects.create(
                benefit=benefit,
                component=component,
                category=category,
                label=component.name,
                amount=amount,
                sequence=sequence * 10,
            )

    def _replace_rates(self, ranges):
        self.ter_rate.active = False
        self.ter_rate.save(update_fields=["active", "updated_at"])
        category = TaxTERCategory.objects.create(code="U", name="TER Updated Test")
        rates = []
        for lower, upper, rate in ranges:
            row = TaxTERRate.objects.create(
                category=category,
                bruto_income_from=Decimal(str(lower)),
                bruto_income_to=Decimal(str(upper)) if upper is not None else None,
                ter_rate=Decimal(str(rate)),
                active=True,
            )
            row.ptkps.add(self.ptkp)
            rates.append(row)
        return rates

    def _preview_and_generate(self, run):
        self._ready(run)
        start_payroll_preview(run, self.manager, schedule=False)
        self.assertFalse(
            process_payroll_preview_batch(run.pk, batch_size=200, schedule_next=False)
        )
        start_payroll_generation(run, self.manager, schedule=False)
        self.assertFalse(
            process_payroll_generation_batch(run.pk, batch_size=200, schedule_next=False)
        )
        return Payslip.objects.get(payroll_run=run)

    def _run(self, suffix, employees):
        run = PayrollRun.objects.create(
            company=self.company,
            period=self.period,
            number=f"TER-RUN-{suffix}",
            selection_mode=PayrollRun.SelectionMode.EMPLOYEE,
            final_run=True,
        )
        run.selected_employees.set(employees)
        return run

    def _ready(self, run):
        check_payroll_run(run, self.manager, mark_ready=True)
        run.refresh_from_db()
        self.assertEqual(run.status, PayrollRun.Status.READY)

    def test_gross_ter_flows_from_preview_to_payslip_and_snapshot_once(self):
        employee = self._employee(1)
        run = self._run("GROSS", [employee])
        self._ready(run)

        start_payroll_preview(run, self.manager, schedule=False)
        self.assertFalse(
            process_payroll_preview_batch(run.pk, batch_size=200, schedule_next=False)
        )

        run.refresh_from_db()
        preview = PayrollRunPreviewLine.objects.get(run=run, employee=employee)
        tax_preview = PayrollRunPreviewComponent.objects.get(
            preview_line=preview,
            component_code=PPH21_TER_CODE,
        )
        self.assertEqual(run.status, PayrollRun.Status.PREVIEWED)
        self.assertEqual(preview.gross_amount, Decimal("5000000"))
        self.assertEqual(preview.deduction_amount, Decimal("250000"))
        self.assertEqual(preview.net_amount, Decimal("4750000"))
        self.assertEqual(tax_preview.amount, Decimal("250000"))
        self.assertEqual(tax_preview.line_group, PayslipLine.LineGroup.TAX)
        self.assertEqual(
            tax_preview.calculation_trace["indonesia_tax"]["taxable_bruto"],
            "5000000.00",
        )

        start_payroll_generation(run, self.manager, schedule=False)
        self.assertFalse(
            process_payroll_generation_batch(run.pk, batch_size=200, schedule_next=False)
        )

        run.refresh_from_db()
        payslip = Payslip.objects.get(payroll_run=run, employee=employee)
        tax_line = payslip.lines.get(component_code=PPH21_TER_CODE)
        snapshot = PayslipIndonesiaTaxSnapshot.objects.get(payslip=payslip)
        self.assertEqual(run.status, PayrollRun.Status.GENERATED)
        self.assertEqual(run.generated_count, 1)
        self.assertEqual(payslip.deductions, Decimal("250000"))
        self.assertEqual(payslip.net_salary, Decimal("4750000"))
        self.assertEqual(tax_line.amount, Decimal("250000"))
        self.assertEqual(tax_line.source_model, TAX_SOURCE_MODEL)
        self.assertEqual(snapshot.tax_calculation_method, "gross")
        self.assertEqual(snapshot.ptkp_status, self.ptkp.name)
        self.assertEqual(snapshot.ter_rate, Decimal("5"))
        self.assertEqual(snapshot.taxable_bruto, Decimal("5000000"))
        self.assertEqual(snapshot.tax_amount, Decimal("250000"))

        self.assertFalse(
            process_payroll_generation_batch(run.pk, batch_size=200, schedule_next=False)
        )
        self.assertEqual(Payslip.objects.filter(payroll_run=run).count(), 1)
        self.assertEqual(PayslipIndonesiaTaxSnapshot.objects.filter(payslip=payslip).count(), 1)

    def test_tax_snapshot_queryset_update_is_rejected(self):
        """Test Case: AUTO-GS-HR-ID-SNAPSHOT-001 | bulk update cannot rewrite payroll tax evidence."""
        employee = self._employee(4)
        payslip = self._preview_and_generate(self._run("SNAPSHOT-UPDATE", [employee]))
        snapshot = payslip.indonesia_tax_snapshot

        with self.assertRaisesMessage(ValidationError, "immutable"):
            PayslipIndonesiaTaxSnapshot.objects.filter(pk=snapshot.pk).update(
                tax_amount=Decimal("1")
            )

        snapshot.refresh_from_db()
        self.assertEqual(snapshot.tax_amount, Decimal("250000"))

    def test_tax_snapshot_bulk_update_is_rejected(self):
        """Test Case: AUTO-GS-HR-ID-SNAPSHOT-004 | bulk_update cannot rewrite payroll tax evidence."""
        employee = self._employee(7)
        payslip = self._preview_and_generate(self._run("SNAPSHOT-BULK-UPDATE", [employee]))
        snapshot = payslip.indonesia_tax_snapshot
        snapshot.tax_amount = Decimal("1")

        with self.assertRaisesMessage(ValidationError, "immutable"):
            PayslipIndonesiaTaxSnapshot.objects.bulk_update(
                [snapshot],
                ["tax_amount"],
            )

        snapshot.refresh_from_db()
        self.assertEqual(snapshot.tax_amount, Decimal("250000"))

    def test_tax_snapshot_queryset_delete_is_rejected(self):
        """Test Case: AUTO-GS-HR-ID-SNAPSHOT-002 | bulk delete cannot remove payroll tax evidence."""
        employee = self._employee(5)
        payslip = self._preview_and_generate(self._run("SNAPSHOT-DELETE", [employee]))
        snapshot = payslip.indonesia_tax_snapshot

        with self.assertRaisesMessage(ValidationError, "immutable"):
            PayslipIndonesiaTaxSnapshot.objects.filter(pk=snapshot.pk).delete()

        self.assertTrue(PayslipIndonesiaTaxSnapshot.objects.filter(pk=snapshot.pk).exists())

    def test_tax_snapshot_survives_master_changes_worker_replay_and_parent_delete(self):
        """Test Case: AUTO-GS-HR-ID-SNAPSHOT-003 | generated tax evidence stays frozen through its lifecycle."""
        employee = self._employee(6)
        run = self._run("SNAPSHOT-LIFECYCLE", [employee])
        payslip = self._preview_and_generate(run)
        snapshot = payslip.indonesia_tax_snapshot
        identity = (snapshot.pk, snapshot.created_at, snapshot.updated_at)

        profile = EmployeeIndonesiaTaxProfile.objects.get(employee=employee)
        profile.tax_calculation_method = EmployeeIndonesiaTaxProfile.TaxCalculationMethod.NETT
        profile.save(update_fields=["tax_calculation_method", "updated_at"])
        self.ter_rate.ter_rate = Decimal("9")
        self.ter_rate.save(update_fields=["ter_rate", "updated_at"])

        self.assertFalse(
            process_payroll_generation_batch(run.pk, batch_size=200, schedule_next=False)
        )
        snapshot.refresh_from_db()
        self.assertEqual((snapshot.pk, snapshot.created_at, snapshot.updated_at), identity)
        self.assertEqual(snapshot.tax_calculation_method, "gross")
        self.assertEqual(snapshot.ter_rate, Decimal("5"))
        self.assertEqual(snapshot.tax_amount, Decimal("250000"))
        snapshot.tax_amount = Decimal("1")
        with self.assertRaisesMessage(ValidationError, "immutable"):
            snapshot.save(update_fields=["tax_amount", "updated_at"])
        with self.assertRaisesMessage(ValidationError, "immutable"):
            snapshot.delete()
        with self.assertRaises(ProtectedError):
            payslip.delete()

    def test_missing_active_ter_table_rolls_back_before_preview_mutation(self):
        employee = self._employee(2)
        run = self._run("NO-RATE", [employee])
        self._ready(run)
        self.ter_rate.active = False
        self.ter_rate.save(update_fields=["active", "updated_at"])

        with self.assertRaisesMessage(
            ValidationError,
            "Every employee PTKP must have an active Indonesia TER rate table.",
        ):
            start_payroll_preview(run, self.manager, schedule=False)

        run.refresh_from_db()
        self.assertEqual(run.status, PayrollRun.Status.READY)
        self.assertEqual(run.preview_count, 0)
        self.assertFalse(PayrollRunPreviewLine.objects.filter(run=run).exists())
        self.assertFalse(Payslip.objects.filter(payroll_run=run).exists())

    def test_foreign_company_component_cannot_satisfy_preflight(self):
        employee = self._employee(3)
        run = self._run("COMPANY", [employee])
        self._ready(run)
        self.pph21_component.active = False
        self.pph21_component.save(update_fields=["active", "updated_at"])
        self._tax_component(self.other_company)

        with self.assertRaisesMessage(
            ValidationError,
            "Missing active Indonesia payroll component(s): PPH21_TER",
        ):
            start_payroll_preview(run, self.manager, schedule=False)

        run.refresh_from_db()
        self.assertEqual(run.status, PayrollRun.Status.READY)
        self.assertFalse(PayrollRunPreviewLine.objects.filter(run=run).exists())

    def test_preview_and_generation_query_counts_do_not_grow_from_two_to_twelve(self):
        methods = (
            EmployeeIndonesiaTaxProfile.TaxCalculationMethod.GROSS,
            EmployeeIndonesiaTaxProfile.TaxCalculationMethod.GROSS_UP,
            EmployeeIndonesiaTaxProfile.TaxCalculationMethod.NETT,
            EmployeeIndonesiaTaxProfile.TaxCalculationMethod.MIX,
        )
        employees = [
            self._employee(number, method=methods[index % len(methods)])
            for index, number in enumerate(range(10, 24))
        ]
        run = self._run("QUERY", employees)
        self._ready(run)
        start_payroll_preview(run, self.manager, schedule=False)

        with CaptureQueriesContext(connection) as preview_two:
            self.assertTrue(
                process_payroll_preview_batch(run.pk, batch_size=2, schedule_next=False)
            )
        with CaptureQueriesContext(connection) as preview_twelve:
            self.assertFalse(
                process_payroll_preview_batch(run.pk, batch_size=200, schedule_next=False)
            )
        self.assertEqual(len(preview_two), len(preview_twelve))

        start_payroll_generation(run, self.manager, schedule=False)
        with CaptureQueriesContext(connection) as generation_two:
            self.assertTrue(
                process_payroll_generation_batch(run.pk, batch_size=2, schedule_next=False)
            )
        with CaptureQueriesContext(connection) as generation_twelve:
            self.assertFalse(
                process_payroll_generation_batch(run.pk, batch_size=200, schedule_next=False)
            )
        self.assertEqual(len(generation_two), len(generation_twelve))

        run.refresh_from_db()
        self.assertEqual(run.preview_count, 14)
        self.assertEqual(run.generated_count, 14)
        self.assertEqual(Payslip.objects.filter(payroll_run=run).count(), 14)
        self.assertEqual(
            PayslipIndonesiaTaxSnapshot.objects.filter(payslip__payroll_run=run).count(),
            14,
        )

    def test_gross_up_and_nett_materialize_different_allowance_treatments(self):
        """Test Case: AUTO-GS-HR-ID-TER-001 | gross-up earns ALW; nett contributes ALW."""
        self.ter_rate.ter_rate = Decimal("10")
        self.ter_rate.save(update_fields=["ter_rate", "updated_at"])

        gross_up_employee = self._employee(
            30,
            salary=Decimal("1000"),
            method=EmployeeIndonesiaTaxProfile.TaxCalculationMethod.GROSS_UP,
        )
        gross_up = self._preview_and_generate(
            self._run("GROSS-UP", [gross_up_employee])
        )
        gross_up_allowance = gross_up.lines.get(component_code=PPH21_TER_ALLOWANCE_CODE)
        gross_up_tax = gross_up.lines.get(component_code=PPH21_TER_CODE)
        gross_up_snapshot = gross_up.indonesia_tax_snapshot
        self.assertEqual(gross_up_allowance.line_group, PayslipLine.LineGroup.EARNING)
        self.assertFalse(gross_up_allowance.is_employer_borne)
        self.assertEqual(gross_up_allowance.amount, Decimal("111"))
        self.assertEqual(gross_up_tax.amount, Decimal("111"))
        self.assertEqual(gross_up.net_salary, Decimal("1000"))
        self.assertEqual(gross_up_snapshot.taxable_bruto, Decimal("1111"))
        self.assertEqual(gross_up_snapshot.tax_allowance, Decimal("111"))

        nett_employee = self._employee(
            31,
            salary=Decimal("1000"),
            method=EmployeeIndonesiaTaxProfile.TaxCalculationMethod.NETT,
        )
        nett = self._preview_and_generate(self._run("NETT", [nett_employee]))
        nett_allowance = nett.lines.get(component_code=PPH21_TER_ALLOWANCE_CODE)
        nett_snapshot = nett.indonesia_tax_snapshot
        self.assertFalse(nett.lines.filter(component_code=PPH21_TER_CODE).exists())
        self.assertEqual(nett_allowance.line_group, PayslipLine.LineGroup.CONTRIBUTION)
        self.assertTrue(nett_allowance.is_employer_borne)
        self.assertEqual(nett_allowance.contribution_category, SalaryComponent.ContributionCategory.TAX)
        self.assertEqual(nett_allowance.amount, Decimal("111"))
        self.assertEqual(nett.employer_contributions, Decimal("111"))
        self.assertEqual(nett.net_salary, Decimal("1000"))
        self.assertEqual(nett_snapshot.tax_allowance, Decimal("0"))
        self.assertEqual(nett_snapshot.employer_tax, Decimal("111"))

    def test_gross_up_relooks_rate_after_allowance_crosses_bracket(self):
        """Test Case: AUTO-GS-HR-ID-TER-002 | gross-up re-evaluates the final TER bracket."""
        self._replace_rates(((0, 1001, 1), (1001, None, 10)))
        employee = self._employee(
            32,
            salary=Decimal("1000"),
            method=EmployeeIndonesiaTaxProfile.TaxCalculationMethod.GROSS_UP,
        )

        payslip = self._preview_and_generate(self._run("GROSS-UP-BRACKET", [employee]))
        snapshot = payslip.indonesia_tax_snapshot

        self.assertEqual(snapshot.ter_rate, Decimal("10"))
        self.assertEqual(snapshot.taxable_bruto, Decimal("1111"))
        self.assertEqual(snapshot.tax_allowance, Decimal("111"))
        self.assertEqual(payslip.lines.get(component_code=PPH21_TER_CODE).amount, Decimal("111"))

    def test_mix_splits_employee_tax_and_company_allowance(self):
        """Test Case: AUTO-GS-HR-ID-TER-003 | mix preserves the gross employee burden."""
        self._replace_rates(((0, 20000000, 9), (20000000, 50000000, 10)))
        employee = self._employee(
            33,
            salary=Decimal("15000000"),
            method=EmployeeIndonesiaTaxProfile.TaxCalculationMethod.MIX,
        )
        gross = self._salary_component(
            "MIX_BASIC",
            category=SalaryComponent.Category.BASIC,
            payslip_category=SalaryComponent.PayslipCategory.INCOME,
            taxable=True,
        )
        gross_up = self._salary_component(
            "MIX_GROSS_UP",
            category=SalaryComponent.Category.ALLOWANCE,
            payslip_category=SalaryComponent.PayslipCategory.INCOME,
            taxable=True,
            tax_method=SalaryComponent.TaxMethod.GROSS_UP,
            sequence=20,
        )
        self._compensation_lines(
            employee,
            (
                (gross, CompensationBenefitLine.Category.BASIC, Decimal("10000000")),
                (gross_up, CompensationBenefitLine.Category.ALLOWANCE, Decimal("5000000")),
            ),
        )

        payslip = self._preview_and_generate(self._run("MIX", [employee]))
        snapshot = payslip.indonesia_tax_snapshot
        tax = payslip.lines.get(component_code=PPH21_TER_CODE)
        allowance = payslip.lines.get(component_code=PPH21_TER_ALLOWANCE_CODE)

        self.assertEqual(snapshot.gross_income, Decimal("10000000"))
        self.assertEqual(snapshot.gross_up_income, Decimal("5000000"))
        self.assertEqual(snapshot.base_bruto, Decimal("15000000"))
        self.assertEqual(snapshot.initial_ter_rate, Decimal("9"))
        self.assertEqual(snapshot.employee_tax, Decimal("900000"))
        self.assertEqual(tax.amount - allowance.amount, Decimal("900000"))
        self.assertEqual(payslip.net_salary, Decimal("14100000"))

    def test_mix_bracket_jump_keeps_employee_burden_at_initial_rate(self):
        """Test Case: AUTO-GS-HR-ID-TER-004 | mix converges after an allowance bracket jump."""
        self._replace_rates(((0, 23500000, 9), (23500000, 40000000, 10)))
        employee = self._employee(
            34,
            salary=Decimal("23000000"),
            method=EmployeeIndonesiaTaxProfile.TaxCalculationMethod.MIX,
        )
        gross = self._salary_component(
            "MIX_JUMP_BASIC",
            category=SalaryComponent.Category.BASIC,
            payslip_category=SalaryComponent.PayslipCategory.INCOME,
            taxable=True,
        )
        gross_up = self._salary_component(
            "MIX_JUMP_GROSS_UP",
            category=SalaryComponent.Category.ALLOWANCE,
            payslip_category=SalaryComponent.PayslipCategory.INCOME,
            taxable=True,
            tax_method=SalaryComponent.TaxMethod.GROSS_UP,
            sequence=20,
        )
        self._compensation_lines(
            employee,
            (
                (gross, CompensationBenefitLine.Category.BASIC, Decimal("10000000")),
                (gross_up, CompensationBenefitLine.Category.ALLOWANCE, Decimal("13000000")),
            ),
        )

        payslip = self._preview_and_generate(self._run("MIX-BRACKET", [employee]))
        snapshot = payslip.indonesia_tax_snapshot
        tax = payslip.lines.get(component_code=PPH21_TER_CODE)
        allowance = payslip.lines.get(component_code=PPH21_TER_ALLOWANCE_CODE)

        self.assertEqual(snapshot.base_bruto, Decimal("23000000"))
        self.assertEqual(snapshot.initial_ter_rate, Decimal("9"))
        self.assertEqual(snapshot.employee_tax, Decimal("900000"))
        self.assertEqual(snapshot.ter_rate, Decimal("10"))
        self.assertGreater(snapshot.taxable_bruto, Decimal("23500000"))
        self.assertEqual(tax.amount - allowance.amount, Decimal("900000"))

    def test_mix_with_only_gross_components_creates_no_allowance(self):
        """Test Case: AUTO-GS-HR-ID-TER-005 | mix without gross-up income behaves as gross."""
        self.ter_rate.ter_rate = Decimal("9")
        self.ter_rate.save(update_fields=["ter_rate", "updated_at"])
        employee = self._employee(
            35,
            salary=Decimal("12000000"),
            method=EmployeeIndonesiaTaxProfile.TaxCalculationMethod.MIX,
        )

        payslip = self._preview_and_generate(self._run("MIX-GROSS-ONLY", [employee]))
        snapshot = payslip.indonesia_tax_snapshot

        self.assertEqual(snapshot.gross_income, Decimal("12000000"))
        self.assertEqual(snapshot.gross_up_income, Decimal("0"))
        self.assertEqual(snapshot.tax_allowance, Decimal("0"))
        self.assertEqual(snapshot.tax_amount, Decimal("1080000"))
        self.assertEqual(snapshot.employee_tax, Decimal("1080000"))
        self.assertFalse(payslip.lines.filter(component_code=PPH21_TER_ALLOWANCE_CODE).exists())

    def test_nett_statutory_deduction_is_employer_borne(self):
        """Test Case: AUTO-GS-HR-ID-TER-006 | nett moves statutory deductions off employee THP."""
        self.ter_rate.ter_rate = Decimal("10")
        self.ter_rate.save(update_fields=["ter_rate", "updated_at"])
        employee = self._employee(
            36,
            salary=Decimal("1000"),
            method=EmployeeIndonesiaTaxProfile.TaxCalculationMethod.NETT,
        )
        basic = self._salary_component(
            "NETT_BASIC",
            category=SalaryComponent.Category.BASIC,
            payslip_category=SalaryComponent.PayslipCategory.INCOME,
            taxable=True,
        )
        statutory = self._salary_component(
            "NETT_BPJS_EMP",
            category=SalaryComponent.Category.DEDUCTION,
            payslip_category=SalaryComponent.PayslipCategory.DEDUCTION,
            taxable=False,
            contribution_category=SalaryComponent.ContributionCategory.HEALTH,
            sequence=20,
        )
        self._compensation_lines(
            employee,
            (
                (basic, CompensationBenefitLine.Category.BASIC, Decimal("1000")),
                (statutory, CompensationBenefitLine.Category.DEDUCTION, Decimal("100")),
            ),
        )

        payslip = self._preview_and_generate(self._run("NETT-STATUTORY", [employee]))
        statutory_line = payslip.lines.get(component_code=statutory.code)

        self.assertEqual(statutory_line.line_group, PayslipLine.LineGroup.DEDUCTION)
        self.assertTrue(statutory_line.is_employer_borne)
        self.assertEqual(payslip.deductions, Decimal("0"))
        self.assertEqual(payslip.employer_contributions, Decimal("211"))
        self.assertEqual(payslip.net_salary, Decimal("1000"))

    def test_gross_statutory_deduction_remains_employee_borne(self):
        """Test Case: AUTO-GS-HR-ID-TER-007 | gross keeps statutory deductions on employee THP."""
        employee = self._employee(37, salary=Decimal("1000"))
        basic = self._salary_component(
            "GROSS_BASIC",
            category=SalaryComponent.Category.BASIC,
            payslip_category=SalaryComponent.PayslipCategory.INCOME,
            taxable=True,
        )
        statutory = self._salary_component(
            "GROSS_BPJS_EMP",
            category=SalaryComponent.Category.DEDUCTION,
            payslip_category=SalaryComponent.PayslipCategory.DEDUCTION,
            taxable=False,
            contribution_category=SalaryComponent.ContributionCategory.HEALTH,
            sequence=20,
        )
        self._compensation_lines(
            employee,
            (
                (basic, CompensationBenefitLine.Category.BASIC, Decimal("1000")),
                (statutory, CompensationBenefitLine.Category.DEDUCTION, Decimal("100")),
            ),
        )

        payslip = self._preview_and_generate(self._run("GROSS-STATUTORY", [employee]))
        statutory_line = payslip.lines.get(component_code=statutory.code)

        self.assertFalse(statutory_line.is_employer_borne)
        self.assertEqual(payslip.deductions, Decimal("150"))
        self.assertEqual(payslip.employer_contributions, Decimal("0"))
        self.assertEqual(payslip.net_salary, Decimal("850"))

    def test_missing_allowance_component_rolls_back_employer_method_preflight(self):
        """Test Case: AUTO-GS-HR-ID-TER-008 | gross-up fails before preview without ALW."""
        employee = self._employee(
            38,
            method=EmployeeIndonesiaTaxProfile.TaxCalculationMethod.GROSS_UP,
        )
        run = self._run("NO-ALLOWANCE", [employee])
        self._ready(run)
        self.pph21_allowance_component.active = False
        self.pph21_allowance_component.save(update_fields=["active", "updated_at"])

        with self.assertRaisesMessage(
            ValidationError,
            "Missing active Indonesia payroll component(s): PPH21_TER_ALW",
        ):
            start_payroll_preview(run, self.manager, schedule=False)

        run.refresh_from_db()
        self.assertEqual(run.status, PayrollRun.Status.READY)
        self.assertFalse(PayrollRunPreviewLine.objects.filter(run=run).exists())
        self.assertFalse(Payslip.objects.filter(payroll_run=run).exists())

    def test_unmatched_rate_blocks_preview_and_never_creates_payslip(self):
        """Test Case: AUTO-GS-HR-ID-TER-009 | uncovered bruto is visibly blocked."""
        self.ter_rate.bruto_income_to = Decimal("1000")
        self.ter_rate.save(update_fields=["bruto_income_to", "updated_at"])
        employee = self._employee(39, salary=Decimal("5000000"))
        run = self._run("RATE-GAP", [employee])
        self._ready(run)

        start_payroll_preview(run, self.manager, schedule=False)
        self.assertFalse(
            process_payroll_preview_batch(run.pk, batch_size=200, schedule_next=False)
        )

        run.refresh_from_db()
        preview = PayrollRunPreviewLine.objects.get(run=run, employee=employee)
        self.assertEqual(run.status, PayrollRun.Status.PREVIEWED)
        self.assertEqual(run.preview_blocking_count, 1)
        self.assertEqual(preview.state, PayrollRunPreviewLine.State.BLOCKED)
        self.assertIn("No active TER rate matches taxable bruto", preview.issue)
        with self.assertRaisesMessage(
            ValidationError,
            "A complete preview without blocked employees is required.",
        ):
            start_payroll_generation(run, self.manager, schedule=False)
        self.assertFalse(Payslip.objects.filter(payroll_run=run).exists())
