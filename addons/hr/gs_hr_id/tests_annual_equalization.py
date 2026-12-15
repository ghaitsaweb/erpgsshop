from calendar import monthrange
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from core.models import Company, Employee
from modules.hr.models import (
    ContractType,
    EmploymentContract,
    PayrollPeriod,
    PayrollRun,
    Payslip,
    PayslipLine,
    SalaryComponent,
)
from modules.hr.payroll_workflow import transition_payroll_run

from .models import (
    EmployeeIndonesiaTaxProfile,
    IndonesiaAnnualTaxSummary,
    IndonesiaPayrollTaxSetting,
    IndonesiaTaxBracket,
    PayslipIndonesiaTaxSnapshot,
    PreviousEmployerTaxInput,
    TaxPTKP,
)
from .seed_data import PROGRESSIVE_BRACKETS
from .services import (
    PPH21_FINAL_CORRECTION_CODE,
    PPH21_TER_CODE,
    TAX_ALLOWANCE_FINAL_ADJUSTMENT_CODE,
    settle_indonesia_annual_tax,
)


class IndonesiaAnnualEqualizationTests(TestCase):
    """HMX final-period parity matrix.

    ID                         | Category   | Given / When / Then
    AUTO-GS-HR-ID-ANNUAL-001  | regression | December settlement includes confirmed previous-employer tax.
    AUTO-GS-HR-ID-ANNUAL-002  | regression | Another run's unapproved slip is excluded from YTD.
    AUTO-GS-HR-ID-ANNUAL-003  | edge       | Overpayment remains a signed tax refund, not income.
    AUTO-GS-HR-ID-ANNUAL-004  | regression | Retrying the same settlement does not duplicate artifacts.
    AUTO-GS-HR-ID-ANNUAL-005  | negative   | Invalid brackets roll the whole settlement back.
    AUTO-GS-HR-ID-ANNUAL-006  | regression | Settlement precedes accounting and payslip finalization.
    AUTO-GS-HR-ID-ANNUAL-007  | negative   | A later approval failure rolls settlement back.
    AUTO-GS-HR-ID-ANNUAL-008  | scale      | Query count is constant for 2 versus 12 employees.
    AUTO-GS-HR-ID-ANNUAL-009  | edge       | Contract-end prorates PTKP and occupational cap.
    AUTO-GS-HR-ID-ANNUAL-010  | regression | Gross-up receives its final allowance adjustment.
    """

    def setUp(self):
        self.manager = get_user_model().objects.create_superuser(
            username="annual-tax-manager",
            email="annual-tax@example.test",
            password="test-password-123",
        )
        self.company = Company.objects.create(
            code="ATE",
            name="Indonesia Annual Equalization",
            currency="IDR",
        )
        self.contract_type = ContractType.objects.create(
            company=self.company,
            code="permanent",
            name="Permanent",
        )
        self.prior_period = self._period(11)
        self.final_period = self._period(12)
        IndonesiaPayrollTaxSetting.objects.create(company=self.company, active=True)
        self.ptkp = TaxPTKP.objects.create(name="TK/0 ANNUAL", amount=Decimal("54000000"))
        IndonesiaTaxBracket.objects.bulk_create(
            [
                IndonesiaTaxBracket(
                    sequence=sequence,
                    income_start=Decimal(income_start),
                    income_end=Decimal(income_end) if income_end is not None else None,
                    tax_rate=Decimal(tax_rate),
                    tax_penalty_rate=Decimal(tax_penalty_rate),
                )
                for sequence, (
                    income_start,
                    income_end,
                    tax_rate,
                    tax_penalty_rate,
                ) in enumerate(PROGRESSIVE_BRACKETS, start=1)
            ]
        )
        self.basic_component = self._component(
            "BASIC_ANNUAL",
            component_type=SalaryComponent.ComponentType.EARNING,
            category=SalaryComponent.Category.BASIC,
            payslip_category=SalaryComponent.PayslipCategory.INCOME,
        )
        self.ter_component = self._component(
            PPH21_TER_CODE,
            component_type=SalaryComponent.ComponentType.DEDUCTION,
            category=SalaryComponent.Category.TAX,
            payslip_category=SalaryComponent.PayslipCategory.DEDUCTION,
        )
        self.final_component = self._component(
            PPH21_FINAL_CORRECTION_CODE,
            component_type=SalaryComponent.ComponentType.DEDUCTION,
            category=SalaryComponent.Category.TAX,
            payslip_category=SalaryComponent.PayslipCategory.DEDUCTION,
        )
        self.final_allowance_component = self._component(
            TAX_ALLOWANCE_FINAL_ADJUSTMENT_CODE,
            component_type=SalaryComponent.ComponentType.EARNING,
            category=SalaryComponent.Category.TAX,
            payslip_category=SalaryComponent.PayslipCategory.INCOME,
        )

    def _period(self, month):
        last_day = monthrange(2026, month)[1]
        return PayrollPeriod.objects.create(
            company=self.company,
            name=f"Annual Tax 2026-{month:02d}",
            code=f"ATE-2026-{month:02d}",
            date_start=date(2026, month, 1),
            date_end=date(2026, month, last_day),
            cutoff_date=date(2026, month, last_day),
            status=PayrollPeriod.Status.OPEN,
        )

    def _component(self, code, *, component_type, category, payslip_category):
        return SalaryComponent.objects.create(
            company=self.company,
            code=code,
            name=code.replace("_", " ").title(),
            component_type=component_type,
            category=category,
            payslip_category=payslip_category,
            source_type=SalaryComponent.SourceType.SYSTEM_CALCULATED,
            computation_mode=SalaryComponent.ComputationMode.PAYROLL_RUN,
            taxable=component_type == SalaryComponent.ComponentType.EARNING,
            active=True,
        )

    def _employee(
        self,
        number,
        *,
        method=EmployeeIndonesiaTaxProfile.TaxCalculationMethod.GROSS,
    ):
        employee = Employee.objects.create(
            company=self.company,
            employee_id=f"ATE-{number:03d}",
            name=f"Annual Employee {number:03d}",
            join_date=date(2026, 1, 1),
        )
        contract = EmploymentContract.objects.create(
            employee=employee,
            number=f"ATE-CONTRACT-{number:03d}",
            contract_type=self.contract_type,
            start_date=date(2026, 1, 1),
            base_salary=Decimal("10000000"),
            status=EmploymentContract.Status.ACTIVE,
        )
        EmployeeIndonesiaTaxProfile.objects.create(
            employee=employee,
            ptkp=self.ptkp,
            tax_calculation_method=method,
        )
        return employee, contract

    def _run(self, suffix, *, period=None, status=PayrollRun.Status.SUBMITTED):
        return PayrollRun.objects.create(
            company=self.company,
            period=period or self.final_period,
            number=f"ATE-RUN-{suffix}",
            final_run=True,
            status=status,
        )

    def _payslip(
        self,
        run,
        employee,
        contract,
        *,
        suffix,
        taxable_bruto,
        tax_amount,
        status,
        method=EmployeeIndonesiaTaxProfile.TaxCalculationMethod.GROSS,
        tax_allowance=Decimal("0"),
    ):
        payslip = Payslip.objects.create(
            employee=employee,
            contract=contract,
            payroll_run=run,
            number=f"ATE-SLIP-{suffix}",
            period_start=run.period.date_start,
            period_end=run.period.date_end,
            final_run=run.final_run,
            basic_salary=taxable_bruto,
            deductions=tax_amount,
            status=status,
        )
        PayslipLine.objects.create(
            payslip=payslip,
            employee=employee,
            salary_component=self.basic_component,
            sequence=10,
            component_code=self.basic_component.code,
            name=self.basic_component.name,
            line_group=PayslipLine.LineGroup.EARNING,
            component_category=self.basic_component.category,
            payslip_category=self.basic_component.payslip_category,
            source_model="tests.annual_basic",
            source_id=payslip.pk,
            amount=taxable_bruto,
        )
        if tax_amount:
            PayslipLine.objects.create(
                payslip=payslip,
                employee=employee,
                salary_component=self.ter_component,
                sequence=250,
                component_code=self.ter_component.code,
                name=self.ter_component.name,
                line_group=PayslipLine.LineGroup.TAX,
                component_category=self.ter_component.category,
                payslip_category=self.ter_component.payslip_category,
                source_model="tests.annual_ter",
                source_id=payslip.pk,
                amount=tax_amount,
            )
        PayslipIndonesiaTaxSnapshot.objects.create(
            payslip=payslip,
            tax_calculation_method=method,
            ptkp_status=self.ptkp.name,
            ter_rate=Decimal("5"),
            taxable_bruto=taxable_bruto,
            tax_amount=tax_amount,
            tax_allowance=tax_allowance,
        )
        return payslip

    def _annual_pair(self, number, *, prior_tax="5000000", current_tax="500000"):
        employee, contract = self._employee(number)
        prior_run = self._run(
            f"PRIOR-{number}",
            period=self.prior_period,
            status=PayrollRun.Status.FINALIZED,
        )
        prior = self._payslip(
            prior_run,
            employee,
            contract,
            suffix=f"PRIOR-{number}",
            taxable_bruto=Decimal("110000000"),
            tax_amount=Decimal(prior_tax),
            status=Payslip.Status.FINALIZED,
        )
        final_run = self._run(f"FINAL-{number}")
        current = self._payslip(
            final_run,
            employee,
            contract,
            suffix=f"FINAL-{number}",
            taxable_bruto=Decimal("10000000"),
            tax_amount=Decimal(current_tax),
            status=Payslip.Status.GENERATED,
        )
        final_run.employee_count = 1
        final_run.generated_count = 1
        final_run.gross_amount = current.basic_salary
        final_run.deduction_amount = current.deductions
        final_run.net_amount = current.net_salary
        final_run.save(
            update_fields=[
                "employee_count",
                "generated_count",
                "gross_amount",
                "deduction_amount",
                "net_amount",
                "updated_at",
            ]
        )
        return employee, contract, prior, final_run, current

    def test_december_settlement_includes_confirmed_previous_employer_tax(self):
        """Test Case: AUTO-GS-HR-ID-ANNUAL-001 | settle confirmed previous-employer tax."""
        employee, _contract, prior, run, current = self._annual_pair(1)
        previous = PreviousEmployerTaxInput.objects.create(
            employee=employee,
            company=self.company,
            tax_year=2026,
            previous_employer_name="PT Previous Employer",
            previous_net_income=Decimal("30000000"),
            previous_tax_withheld=Decimal("1000000"),
            status=PreviousEmployerTaxInput.Status.CONFIRMED,
        )

        settle_indonesia_annual_tax(run)

        summary = IndonesiaAnnualTaxSummary.objects.get(employee=employee, tax_year=2026)
        current.refresh_from_db()
        self.assertEqual(summary.status, IndonesiaAnnualTaxSummary.Status.FINALIZED)
        self.assertEqual(summary.previous_employer_input, previous)
        self.assertEqual(summary.current_employer_income, Decimal("120000000"))
        self.assertEqual(summary.previous_employer_net_income, Decimal("30000000"))
        self.assertEqual(summary.final_tax_due, Decimal("7500000"))
        self.assertEqual(summary.current_tax_paid_before_final, Decimal("5000000"))
        self.assertEqual(summary.final_period_tax_correction, Decimal("1500000"))
        self.assertEqual(summary.total_tax_withheld, Decimal("7500000"))
        self.assertEqual(set(summary.source_payslips.values_list("pk", flat=True)), {prior.pk, current.pk})
        correction = current.lines.get(component_code=PPH21_FINAL_CORRECTION_CODE)
        self.assertEqual(correction.line_group, PayslipLine.LineGroup.TAX)
        self.assertEqual(correction.amount, Decimal("1500000"))
        self.assertFalse(current.lines.filter(component_code=PPH21_TER_CODE).exists())
        self.assertEqual(current.deductions, Decimal("1500000"))
        self.assertEqual(current.net_salary, Decimal("8500000"))

    def test_unapproved_generated_other_run_is_excluded_from_ytd(self):
        """Test Case: AUTO-GS-HR-ID-ANNUAL-002 | ignore another run's generated slip."""
        employee, contract, prior, run, current = self._annual_pair(2)
        stray_run = self._run(
            "STRAY-2",
            period=self.prior_period,
            status=PayrollRun.Status.GENERATED,
        )
        stray = self._payslip(
            stray_run,
            employee,
            contract,
            suffix="STRAY-2",
            taxable_bruto=Decimal("80000000"),
            tax_amount=Decimal("0"),
            status=Payslip.Status.GENERATED,
        )

        settle_indonesia_annual_tax(run)

        summary = IndonesiaAnnualTaxSummary.objects.get(employee=employee, tax_year=2026)
        self.assertEqual(summary.current_employer_income, Decimal("120000000"))
        self.assertEqual(set(summary.source_payslips.values_list("pk", flat=True)), {prior.pk, current.pk})
        self.assertNotIn(stray.pk, summary.source_payslips.values_list("pk", flat=True))

    def test_overpayment_is_a_signed_tax_refund(self):
        """Test Case: AUTO-GS-HR-ID-ANNUAL-003 | refund reduces tax without inflating bruto."""
        employee, _contract, _prior, run, current = self._annual_pair(3, prior_tax="10000000")

        settle_indonesia_annual_tax(run)

        summary = IndonesiaAnnualTaxSummary.objects.get(employee=employee, tax_year=2026)
        current.refresh_from_db()
        correction = current.lines.get(component_code=PPH21_FINAL_CORRECTION_CODE)
        self.assertEqual(summary.final_tax_due, Decimal("3000000"))
        self.assertEqual(summary.final_period_tax_correction, Decimal("-7000000"))
        self.assertEqual(summary.tax_overpayment, Decimal("7000000"))
        self.assertEqual(correction.line_group, PayslipLine.LineGroup.TAX)
        self.assertEqual(correction.amount, Decimal("-7000000"))
        self.assertEqual(current.basic_salary + current.allowances, Decimal("10000000"))
        self.assertEqual(current.net_salary, Decimal("17000000"))

    def test_retry_replaces_the_same_summary_and_lines(self):
        """Test Case: AUTO-GS-HR-ID-ANNUAL-004 | retry is idempotent."""
        employee, _contract, _prior, run, current = self._annual_pair(4)

        settle_indonesia_annual_tax(run)
        settle_indonesia_annual_tax(run)

        self.assertEqual(
            IndonesiaAnnualTaxSummary.objects.filter(employee=employee, tax_year=2026).count(),
            1,
        )
        self.assertEqual(
            current.lines.filter(component_code=PPH21_FINAL_CORRECTION_CODE).count(),
            1,
        )
        self.assertFalse(current.lines.filter(component_code=PPH21_TER_CODE).exists())

    def test_invalid_brackets_roll_back_without_mutating_the_payslip(self):
        """Test Case: AUTO-GS-HR-ID-ANNUAL-005 | invalid config leaves settlement untouched."""
        employee, _contract, _prior, run, current = self._annual_pair(5)
        IndonesiaTaxBracket.objects.filter(sequence=5).update(active=False)

        with self.assertRaisesMessage(
            ValidationError,
            "Indonesia progressive tax brackets must contain five contiguous active bands.",
        ):
            settle_indonesia_annual_tax(run)

        self.assertFalse(IndonesiaAnnualTaxSummary.objects.filter(employee=employee).exists())
        self.assertTrue(current.lines.filter(component_code=PPH21_TER_CODE).exists())
        current.refresh_from_db()
        self.assertEqual(current.deductions, Decimal("500000"))
        self.assertEqual(current.net_salary, Decimal("9500000"))

    def test_settlement_runs_before_accounting_and_payslip_finalization(self):
        """Test Case: AUTO-GS-HR-ID-ANNUAL-006 | accounting sees annual settlement first."""
        employee, _contract, _prior, run, current = self._annual_pair(6)
        observed = {}

        def accounting_hook(event, payroll_run, actor):
            self.assertEqual(event, "approve")
            self.assertEqual(payroll_run.pk, run.pk)
            self.assertEqual(actor.pk, self.manager.pk)
            observed["summary_status"] = IndonesiaAnnualTaxSummary.objects.get(
                employee=employee,
                tax_year=2026,
            ).status
            observed["correction"] = current.lines.get(
                component_code=PPH21_FINAL_CORRECTION_CODE
            ).amount
            current.refresh_from_db()
            observed["payslip_status"] = current.status
            return {}

        with patch("modules.hr.payroll_workflow.run_payroll_hook", side_effect=accounting_hook):
            transition_payroll_run(run, "approve", self.manager)

        run.refresh_from_db()
        current.refresh_from_db()
        self.assertEqual(observed["summary_status"], IndonesiaAnnualTaxSummary.Status.FINALIZED)
        self.assertEqual(observed["correction"], Decimal("-2000000"))
        self.assertEqual(observed["payslip_status"], Payslip.Status.GENERATED)
        self.assertEqual(run.status, PayrollRun.Status.APPROVED)
        self.assertEqual(current.status, Payslip.Status.FINALIZED)
        with self.assertRaisesMessage(
            ValidationError,
            "Annual tax settlement requires a submitted Payroll Run.",
        ):
            settle_indonesia_annual_tax(run)
        self.assertEqual(
            current.lines.filter(component_code=PPH21_FINAL_CORRECTION_CODE).count(),
            1,
        )

    def test_approval_failure_rolls_the_settlement_back(self):
        """Test Case: AUTO-GS-HR-ID-ANNUAL-007 | later approval failure is atomic."""
        employee, _contract, _prior, run, current = self._annual_pair(7)

        with patch(
            "modules.hr.payroll_workflow.run_payroll_hook",
            side_effect=ValidationError("Accounting setup is incomplete."),
        ):
            with self.assertRaisesMessage(ValidationError, "Accounting setup is incomplete."):
                transition_payroll_run(run, "approve", self.manager)

        run.refresh_from_db()
        current.refresh_from_db()
        self.assertEqual(run.status, PayrollRun.Status.SUBMITTED)
        self.assertEqual(current.status, Payslip.Status.GENERATED)
        self.assertFalse(IndonesiaAnnualTaxSummary.objects.filter(employee=employee).exists())
        self.assertTrue(current.lines.filter(component_code=PPH21_TER_CODE).exists())
        self.assertFalse(current.lines.filter(component_code=PPH21_FINAL_CORRECTION_CODE).exists())

    def test_query_count_does_not_grow_from_two_to_twelve_employees(self):
        """Test Case: AUTO-GS-HR-ID-ANNUAL-008 | settlement queries stay batch-constant."""
        two_run = self._current_only_run("QUERY-2", range(20, 22))
        twelve_run = self._current_only_run("QUERY-12", range(30, 42))

        with CaptureQueriesContext(connection) as two_queries:
            settle_indonesia_annual_tax(two_run)
        with CaptureQueriesContext(connection) as twelve_queries:
            settle_indonesia_annual_tax(twelve_run)

        self.assertEqual(len(two_queries), len(twelve_queries))
        self.assertFalse(
            PayslipLine.objects.filter(
                payslip__payroll_run__in=[two_run, twelve_run],
                component_code=PPH21_TER_CODE,
            ).exists()
        )

    def test_contract_end_prorates_ptkp_and_occupational_cap(self):
        """Test Case: AUTO-GS-HR-ID-ANNUAL-009 | contract-end uses seven tax months."""
        june_period = self._period(6)
        july_period = self._period(7)
        employee, contract = self._employee(50)
        contract.end_date = date(2026, 7, 20)
        contract.save(update_fields=["end_date", "updated_at"])
        prior_run = self._run(
            "CONTRACT-END-PRIOR",
            period=june_period,
            status=PayrollRun.Status.FINALIZED,
        )
        prior = self._payslip(
            prior_run,
            employee,
            contract,
            suffix="CONTRACT-END-PRIOR",
            taxable_bruto=Decimal("60000000"),
            tax_amount=Decimal("1200000"),
            status=Payslip.Status.FINALIZED,
        )
        final_run = self._run("CONTRACT-END-FINAL", period=july_period)
        current = self._payslip(
            final_run,
            employee,
            contract,
            suffix="CONTRACT-END-FINAL",
            taxable_bruto=Decimal("10000000"),
            tax_amount=Decimal("200000"),
            status=Payslip.Status.GENERATED,
        )

        settle_indonesia_annual_tax(final_run)

        summary = IndonesiaAnnualTaxSummary.objects.get(employee=employee, tax_year=2026)
        self.assertEqual(summary.months_count, 7)
        self.assertEqual(summary.final_tax_reason, "contract_end")
        self.assertEqual(summary.ptkp_amount_snapshot, Decimal("31500000"))
        self.assertEqual(summary.occupational_expense_total, Decimal("3500000"))
        self.assertEqual(summary.pkp_amount, Decimal("35000000"))
        self.assertEqual(summary.final_tax_due, Decimal("1750000"))
        self.assertEqual(summary.final_period_tax_correction, Decimal("550000"))
        self.assertEqual(set(summary.source_payslips.values_list("pk", flat=True)), {prior.pk, current.pk})

    def test_gross_up_receives_final_allowance_adjustment(self):
        """Test Case: AUTO-GS-HR-ID-ANNUAL-010 | gross-up allowance follows annual due."""
        method = EmployeeIndonesiaTaxProfile.TaxCalculationMethod.GROSS_UP
        employee, contract = self._employee(51, method=method)
        prior_run = self._run(
            "GROSS-UP-PRIOR",
            period=self.prior_period,
            status=PayrollRun.Status.FINALIZED,
        )
        self._payslip(
            prior_run,
            employee,
            contract,
            suffix="GROSS-UP-PRIOR",
            taxable_bruto=Decimal("110000000"),
            tax_amount=Decimal("5000000"),
            status=Payslip.Status.FINALIZED,
            method=method,
            tax_allowance=Decimal("1000000"),
        )
        final_run = self._run("GROSS-UP-FINAL")
        current = self._payslip(
            final_run,
            employee,
            contract,
            suffix="GROSS-UP-FINAL",
            taxable_bruto=Decimal("10000000"),
            tax_amount=Decimal("500000"),
            status=Payslip.Status.GENERATED,
            method=method,
            tax_allowance=Decimal("500000"),
        )

        settle_indonesia_annual_tax(final_run)

        summary = IndonesiaAnnualTaxSummary.objects.get(employee=employee, tax_year=2026)
        allowance = current.lines.get(component_code=TAX_ALLOWANCE_FINAL_ADJUSTMENT_CODE)
        correction = current.lines.get(component_code=PPH21_FINAL_CORRECTION_CODE)
        self.assertEqual(summary.final_tax_due, Decimal("3000000"))
        self.assertEqual(allowance.line_group, PayslipLine.LineGroup.EARNING)
        self.assertEqual(allowance.amount, Decimal("2000000"))
        self.assertEqual(correction.line_group, PayslipLine.LineGroup.TAX)
        self.assertEqual(correction.amount, Decimal("-2000000"))

    def _current_only_run(self, suffix, employee_numbers):
        run = self._run(suffix)
        for number in employee_numbers:
            employee, contract = self._employee(number)
            self._payslip(
                run,
                employee,
                contract,
                suffix=f"{suffix}-{number}",
                taxable_bruto=Decimal("10000000"),
                tax_amount=Decimal("500000"),
                status=Payslip.Status.GENERATED,
            )
        count = Payslip.objects.filter(payroll_run=run).count()
        run.employee_count = count
        run.generated_count = count
        run.save(update_fields=["employee_count", "generated_count", "updated_at"])
        return run
