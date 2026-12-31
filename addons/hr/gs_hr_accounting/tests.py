from decimal import Decimal
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core.models import Company, Employee
from modules.finance.models import Account, AccountJournal, AccountingIntegrationEvent
from modules.finance.services import reverse_journal_entry
from modules.hr.models import (
    ApprovalStatus,
    CompensationBenefit,
    CompensationBenefitLine,
    ContractType,
    EmploymentContract,
    PayrollAccountingEvent,
    PayrollDisbursement,
    PayrollPeriod,
    PayrollRun,
    Payslip,
    PayslipLine,
    SalaryComponent,
    SalaryPackage,
    SalaryPackageLine,
)
from modules.hr.payroll_runs import (
    process_payroll_generation_batch,
    process_payroll_preview_batch,
    start_payroll_generation,
    start_payroll_preview,
)
from modules.hr.payroll_workflow import transition_payroll_run

from .models import (
    PayrollAccountingConfiguration,
    PayrollDisbursementLiabilityLine,
    PayrollLiability,
)
from .services import (
    approve_payroll_accrual,
    confirm_disbursement,
    prepare_disbursement,
    retry_disbursement,
    retry_payroll_accrual,
)


class PayrollParityFlowTests(TestCase):
    def setUp(self):
        self.actor = get_user_model().objects.create_superuser(
            username="payroll-parity-manager",
            email="payroll-parity@example.test",
            password="test-password-123",
        )
        self.client.force_login(self.actor)
        self.company = Company.objects.create(code="HMX", name="HMX Payroll Parity", currency="IDR")
        contract_type = ContractType.objects.create(company=self.company, code="permanent", name="Permanent")
        self.employee = Employee.objects.create(
            company=self.company,
            employee_id="HMX-001",
            name="Payroll Parity Employee",
            join_date=timezone.localdate(),
        )
        self.package = SalaryPackage.objects.create(company=self.company, code="MONTHLY", name="Monthly Salary")
        self.contract = EmploymentContract.objects.create(
            employee=self.employee,
            contract_type=contract_type,
            contract_type_record=contract_type,
            start_date=timezone.localdate(),
            base_salary=Decimal("1000"),
            salary_package=self.package,
            status=EmploymentContract.Status.ACTIVE,
        )
        self.basic = SalaryComponent.objects.create(
            company=self.company,
            code="BASIC",
            name="Basic Salary",
            component_type=SalaryComponent.ComponentType.EARNING,
            category=SalaryComponent.Category.BASIC,
            sequence=10,
        )
        self.deduction = SalaryComponent.objects.create(
            company=self.company,
            code="DEDUCTION",
            name="Employee Deduction",
            component_type=SalaryComponent.ComponentType.DEDUCTION,
            category=SalaryComponent.Category.DEDUCTION,
            payslip_category=SalaryComponent.PayslipCategory.DEDUCTION,
            default_amount=Decimal("100"),
            sequence=20,
        )
        self.contribution = SalaryComponent.objects.create(
            company=self.company,
            code="EMPLOYER_CONTRIBUTION",
            name="Employer Contribution",
            component_type=SalaryComponent.ComponentType.CONTRIBUTION,
            category=SalaryComponent.Category.CONTRIBUTION,
            contribution_category=SalaryComponent.ContributionCategory.OTHER,
            is_employer_borne=True,
            default_amount=Decimal("50"),
            sequence=30,
        )
        SalaryPackageLine.objects.bulk_create([
            SalaryPackageLine(salary_package=self.package, component=self.basic, sequence=10),
            SalaryPackageLine(salary_package=self.package, component=self.deduction, sequence=20),
            SalaryPackageLine(salary_package=self.package, component=self.contribution, sequence=30),
        ])
        self.compensation = CompensationBenefit.objects.create(
            employee=self.employee,
            contract=self.contract,
            effective_date=timezone.localdate(),
            basic_salary=Decimal("1000"),
            status=ApprovalStatus.APPROVED,
        )
        CompensationBenefitLine.objects.create(
            benefit=self.compensation,
            component=self.basic,
            category=CompensationBenefitLine.Category.BASIC,
            label="Basic Salary",
            amount=Decimal("1000"),
            sequence=10,
        )
        start = timezone.localdate()
        self.period = PayrollPeriod.objects.create(
            company=self.company,
            name="Parity Period",
            code="PARITY",
            date_start=start,
            date_end=start + timedelta(days=30),
            cutoff_date=start + timedelta(days=30),
            status=PayrollPeriod.Status.OPEN,
        )
        self.run = PayrollRun.objects.create(
            company=self.company,
            period=self.period,
            salary_package=self.package,
            number="HMX-PAYROLL-001",
        )

        self.salary_expense = self._account("5100", "Salary Expense", Account.AccountType.EXPENSE)
        self.employer_expense = self._account("5110", "Employer Contribution", Account.AccountType.EXPENSE)
        self.salary_payable = self._account("2100", "Salary Payable", Account.AccountType.LIABILITY)
        self.tax_payable = self._account("2110", "Tax Payable", Account.AccountType.LIABILITY)
        self.pension_payable = self._account("2120", "Pension Payable", Account.AccountType.LIABILITY)
        self.health_payable = self._account("2130", "Health Payable", Account.AccountType.LIABILITY)
        self.employment_payable = self._account("2140", "Employment Payable", Account.AccountType.LIABILITY)
        self.other_payable = self._account("2190", "Other Payroll Payable", Account.AccountType.LIABILITY)
        self.bank = self._account("1100", "Payroll Bank", Account.AccountType.ASSET)
        self.accrual_journal = AccountJournal.objects.create(
            company=self.company,
            code="PAY",
            name="Payroll Accrual",
            journal_type=AccountJournal.JournalType.GENERAL,
            default_debit_account=self.salary_expense,
            default_credit_account=self.salary_payable,
        )
        self.bank_journal = AccountJournal.objects.create(
            company=self.company,
            code="PAYBANK",
            name="Payroll Bank",
            journal_type=AccountJournal.JournalType.BANK,
            default_debit_account=self.salary_payable,
            default_credit_account=self.bank,
        )
        PayrollAccountingConfiguration.objects.create(
            company=self.company,
            accrual_journal=self.accrual_journal,
            salary_expense_account=self.salary_expense,
            employer_contribution_expense_account=self.employer_expense,
            employee_salary_payable_account=self.salary_payable,
            tax_payable_account=self.tax_payable,
            pension_payable_account=self.pension_payable,
            health_payable_account=self.health_payable,
            employment_payable_account=self.employment_payable,
            other_payable_account=self.other_payable,
            default_disbursement_journal=self.bank_journal,
        )

    def _account(self, code, name, account_type):
        return Account.objects.create(company=self.company, code=code, name=name, account_type=account_type)

    def _generate(self):
        response = self.client.post(f"/app/payroll-runs/{self.run.pk}/action/check/")
        self.assertEqual(response.status_code, 302)
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, PayrollRun.Status.CHECKED)
        start_payroll_preview(self.run, self.actor, schedule=False)
        process_payroll_preview_batch(self.run.pk, schedule_next=False)
        self.run.refresh_from_db()
        start_payroll_generation(self.run, self.actor, schedule=False)
        process_payroll_generation_batch(self.run.pk, schedule_next=False)
        self.run.refresh_from_db()
        return Payslip.objects.get(payroll_run=self.run)

    def test_full_hmx_workflow_posts_accrual_and_partial_multi_liability_payments(self):
        payslip = self._generate()
        self.assertEqual(payslip.status, Payslip.Status.GENERATED)
        self.assertEqual(payslip.net_salary, Decimal("900.00"))
        self.assertEqual(payslip.employer_contributions, Decimal("50.00"))
        self.assertEqual(payslip.basic_salary + payslip.allowances + payslip.employer_contributions, Decimal("1050.00"))
        self.assertEqual(
            self.run.gross_amount,
            Decimal("1050.00"),
            f"gross={self.run.gross_amount} contribution_total={self.run.contribution_amount}",
        )
        self.assertEqual(
            set(payslip.lines.values_list("component_code", flat=True)),
            {"BASIC", "DEDUCTION", "EMPLOYER_CONTRIBUTION"},
        )

        transition_payroll_run(self.run, "submit", self.actor)
        self.run.refresh_from_db()
        transition_payroll_run(self.run, "approve", self.actor)
        self.run.refresh_from_db()
        payslip.refresh_from_db()
        self.assertEqual(self.run.status, PayrollRun.Status.APPROVED)
        self.assertEqual(payslip.status, Payslip.Status.FINALIZED)
        event = PayrollAccountingEvent.objects.get(
            payroll_run=self.run,
            event_type=PayrollAccountingEvent.EventType.ACCRUAL,
        )
        self.assertEqual(event.status, AccountingIntegrationEvent.Status.POSTED)
        self.assertEqual(event.amount, Decimal("1050.00"))
        liabilities = {row.account_id: row for row in PayrollLiability.objects.filter(payroll_run=self.run)}
        self.assertEqual(liabilities[self.salary_payable.pk].original_amount, Decimal("900.00"))
        self.assertEqual(liabilities[self.other_payable.pk].original_amount, Decimal("150.00"))

        transition_payroll_run(self.run, "finalize", self.actor)
        self.run.refresh_from_db()
        first = prepare_disbursement(self.run, self.actor)
        detail = first.accounting_detail
        detail.proof_name = "payment-proof-1.pdf"
        detail.save(update_fields=["proof_name", "updated_at"])
        salary_line = PayrollDisbursementLiabilityLine.objects.get(
            detail=detail,
            liability__account=self.salary_payable,
        )
        salary_line.amount = Decimal("450.00")
        salary_line.save(update_fields=["amount", "updated_at"])
        confirm_disbursement(first, self.actor, payment_reference="BANK-001")
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, PayrollRun.Status.FINALIZED)
        salary_liability = PayrollLiability.objects.get(payroll_run=self.run, account=self.salary_payable)
        self.assertEqual(salary_liability.status, PayrollLiability.Status.PARTIAL)
        self.assertEqual(salary_liability.remaining_amount, Decimal("450.00"))

        second = prepare_disbursement(self.run, self.actor)
        second.accounting_detail.proof_name = "payment-proof-2.pdf"
        second.accounting_detail.save(update_fields=["proof_name", "updated_at"])
        confirm_disbursement(second, self.actor, payment_reference="BANK-002")
        self.run.refresh_from_db()
        payslip.refresh_from_db()
        self.assertEqual(self.run.status, PayrollRun.Status.DISBURSED)
        self.assertEqual(payslip.status, Payslip.Status.DISBURSED)

    def test_payroll_run_and_payslip_forms_render_hmx_detail_surfaces(self):
        payslip = self._generate()
        run_response = self.client.get(f"/app/payroll-runs/{self.run.pk}/edit/?tab=overview")
        self.assertEqual(run_response.status_code, 200)
        self.assertTemplateUsed(run_response, "hr/payroll_form.html")
        self.assertContains(run_response, "Payroll Preview")
        self.assertContains(run_response, "Period &amp; Mode")
        self.assertContains(run_response, "Choose Employees")
        preview_response = self.client.get(f"/app/payroll-runs/{self.run.pk}/edit/?tab=preview")
        self.assertEqual(preview_response.status_code, 200)
        self.assertContains(preview_response, self.employee.name)

        payslip_response = self.client.get(f"/app/payslips/{payslip.pk}/edit/?tab=components")
        self.assertEqual(payslip_response.status_code, 200)
        self.assertTemplateUsed(payslip_response, "hr/payroll_form.html")
        self.assertContains(payslip_response, "Net Pay")
        self.assertContains(payslip_response, "Salary Components")
        self.assertContains(payslip_response, "EMPLOYER_CONTRIBUTION")

    def test_disbursement_selects_cash_journal_and_allows_optional_proof(self):
        self._generate()
        transition_payroll_run(self.run, "submit", self.actor)
        transition_payroll_run(self.run, "approve", self.actor)
        transition_payroll_run(self.run, "finalize", self.actor)
        disbursement = prepare_disbursement(self.run, self.actor)
        cash = self._account("1101", "Payroll Cash", Account.AccountType.ASSET)
        cash_journal = AccountJournal.objects.create(
            company=self.company,
            code="PAYCASH",
            name="Payroll Cash",
            journal_type=AccountJournal.JournalType.CASH,
            default_debit_account=self.salary_payable,
            default_credit_account=cash,
        )
        line = disbursement.accounting_detail.liability_lines.order_by("pk").first()
        response = self.client.post(
            f"/app/payroll-disbursements/{disbursement.pk}/payment/",
            {
                "payment_method": "cash",
                "journal_id": cash_journal.pk,
                f"select_{line.pk}": "on",
                f"line_{line.pk}": str(line.amount),
            },
        )
        self.assertEqual(response.status_code, 302)
        detail = disbursement.accounting_detail
        detail.refresh_from_db()
        self.assertEqual(detail.payment_method, "cash")
        self.assertEqual(detail.journal_id, cash_journal.pk)
        self.assertEqual(detail.proof_name, "")

        completed = confirm_disbursement(
            disbursement,
            self.actor,
            payment_reference="CASH-001",
        )
        self.assertEqual(completed.status, PayrollDisbursement.Status.COMPLETED)
        payment_bridge = AccountingIntegrationEvent.objects.get(
            source_model=completed.payment_event._meta.label_lower,
            source_id=completed.payment_event.pk,
            event_type=completed.payment_event.event_type,
        )
        self.assertEqual(payment_bridge.journal_entry.lines.get(account=cash).credit, line.amount)

    def test_reversed_accrual_journal_blocks_payroll_disbursement(self):
        self._generate()
        transition_payroll_run(self.run, "submit", self.actor)
        transition_payroll_run(self.run, "approve", self.actor)
        event = PayrollAccountingEvent.objects.get(
            payroll_run=self.run,
            event_type=PayrollAccountingEvent.EventType.ACCRUAL,
        )
        bridge = AccountingIntegrationEvent.objects.get(
            source_model=event._meta.label_lower,
            source_id=event.pk,
            event_type=event.event_type,
        )
        reverse_journal_entry(bridge.journal_entry, self.actor)
        transition_payroll_run(self.run, "finalize", self.actor)

        with self.assertRaisesMessage(ValidationError, "reversed or cancelled"):
            prepare_disbursement(self.run, self.actor)

    def test_configuration_rejects_wrong_account_and_journal_roles(self):
        config = PayrollAccountingConfiguration.objects.get(company=self.company)
        config.salary_expense_account = self.salary_payable
        with self.assertRaises(ValidationError):
            config.full_clean()

        config.refresh_from_db()
        config.accrual_journal = self.bank_journal
        with self.assertRaises(ValidationError):
            config.full_clean()

    def test_approval_revalidates_archived_accounts_before_posting(self):
        self._generate()
        transition_payroll_run(self.run, "submit", self.actor)
        Account.objects.filter(pk=self.salary_expense.pk).update(active=False)

        with self.assertRaises(ValidationError):
            transition_payroll_run(self.run, "approve", self.actor)

        self.run.refresh_from_db()
        self.assertEqual(self.run.status, PayrollRun.Status.SUBMITTED)
        self.assertFalse(PayrollAccountingEvent.objects.filter(payroll_run=self.run).exists())

    def test_direct_accounting_service_rejects_unauthorized_actor(self):
        self._generate()
        transition_payroll_run(self.run, "submit", self.actor)
        outsider = get_user_model().objects.create_user(
            username="payroll-accounting-outsider",
            password="test-password-123",
        )

        with self.assertRaises(ValidationError):
            approve_payroll_accrual(self.run, outsider)

        self.assertFalse(PayrollAccountingEvent.objects.filter(payroll_run=self.run).exists())

    def test_failed_accrual_retains_snapshot_and_retries_without_recalculating(self):
        self._generate()
        transition_payroll_run(self.run, "submit", self.actor)
        with patch(
            "addons.hr.gs_hr_accounting.services.post_integration_event",
            side_effect=ValidationError("Posting period is closed"),
        ):
            transition_payroll_run(self.run, "approve", self.actor)

        self.run.refresh_from_db()
        self.assertEqual(self.run.status, PayrollRun.Status.APPROVED)
        event = PayrollAccountingEvent.objects.get(
            payroll_run=self.run,
            event_type=PayrollAccountingEvent.EventType.ACCRUAL,
        )
        bridge = AccountingIntegrationEvent.objects.get(
            source_model=event._meta.label_lower,
            source_id=event.pk,
            event_type=event.event_type,
        )
        retained_lines = event.payload["lines"]
        self.assertEqual(event.status, AccountingIntegrationEvent.Status.FAILED)
        self.assertEqual(bridge.status, AccountingIntegrationEvent.Status.FAILED)
        self.assertIn("Posting period is closed", bridge.error_message)
        self.assertFalse(PayrollLiability.objects.filter(payroll_run=self.run).exists())

        detail_response = self.client.get(f"/app/payroll-runs/{self.run.pk}/edit/")
        self.assertContains(detail_response, "Retry Accrual Posting")
        self.assertContains(detail_response, "Posting period is closed")

        result = retry_payroll_accrual(self.run, self.actor)
        event.refresh_from_db()
        bridge.refresh_from_db()
        self.assertEqual(result["status"], AccountingIntegrationEvent.Status.POSTED)
        self.assertEqual(event.status, AccountingIntegrationEvent.Status.POSTED)
        self.assertEqual(bridge.status, AccountingIntegrationEvent.Status.POSTED)
        self.assertEqual(event.payload["lines"], retained_lines)
        self.assertEqual(
            PayrollLiability.objects.filter(payroll_run=self.run).count(),
            2,
        )

    def test_failed_payment_retains_liabilities_and_retries_same_snapshot(self):
        self._generate()
        transition_payroll_run(self.run, "submit", self.actor)
        transition_payroll_run(self.run, "approve", self.actor)
        transition_payroll_run(self.run, "finalize", self.actor)
        disbursement = prepare_disbursement(self.run, self.actor)
        detail = disbursement.accounting_detail
        detail.proof_name = "retained-payment-proof.pdf"
        detail.save(update_fields=["proof_name", "updated_at"])

        with patch(
            "addons.hr.gs_hr_accounting.services.post_integration_event",
            side_effect=ValidationError("Payment period is closed"),
        ):
            failed = confirm_disbursement(
                disbursement,
                self.actor,
                payment_reference="BANK-RETRY-001",
            )

        failed.refresh_from_db()
        event = failed.payment_event
        bridge = failed.accounting_detail.integration_event
        retained_lines = event.payload["lines"]
        self.assertEqual(failed.status, PayrollDisbursement.Status.FAILED)
        self.assertEqual(event.status, AccountingIntegrationEvent.Status.FAILED)
        self.assertEqual(bridge.status, AccountingIntegrationEvent.Status.FAILED)
        self.assertTrue(
            PayrollDisbursementLiabilityLine.objects.filter(
                detail=detail,
                status=PayrollDisbursementLiabilityLine.Status.PREPARED,
            ).exists()
        )
        self.assertFalse(
            PayrollLiability.objects.filter(
                payroll_run=self.run,
                status=PayrollLiability.Status.PAID,
            ).exists()
        )

        detail_response = self.client.get(
            f"/app/payroll-disbursements/{failed.pk}/edit/"
        )
        self.assertContains(detail_response, "Retry Payment Posting")
        self.assertContains(detail_response, "Payment period is closed")

        completed = retry_disbursement(failed, self.actor)
        completed.refresh_from_db()
        event.refresh_from_db()
        bridge.refresh_from_db()
        self.run.refresh_from_db()
        self.assertEqual(completed.status, PayrollDisbursement.Status.COMPLETED)
        self.assertEqual(event.status, AccountingIntegrationEvent.Status.POSTED)
        self.assertEqual(bridge.status, AccountingIntegrationEvent.Status.POSTED)
        self.assertEqual(event.payload["lines"], retained_lines)
        self.assertEqual(self.run.status, PayrollRun.Status.DISBURSED)

    def test_signed_tax_refund_reverses_tax_payable_and_balances_accrual(self):
        """Test Case: AUTO-GS-HR-ACCOUNTING-001 | signed tax refund remains balanced."""
        payslip = self._generate()
        refund_component = SalaryComponent.objects.create(
            company=self.company,
            code="PPH21_FINAL_CORRECTION",
            name="PPh21 Final Correction",
            component_type=SalaryComponent.ComponentType.DEDUCTION,
            category=SalaryComponent.Category.TAX,
            payslip_category=SalaryComponent.PayslipCategory.DEDUCTION,
            source_type=SalaryComponent.SourceType.SYSTEM_CALCULATED,
            computation_mode=SalaryComponent.ComputationMode.PAYROLL_RUN,
        )
        PayslipLine.objects.create(
            payslip=payslip,
            employee=self.employee,
            salary_component=refund_component,
            sequence=9020,
            component_code=refund_component.code,
            name=refund_component.name,
            line_group=PayslipLine.LineGroup.TAX,
            component_category=SalaryComponent.Category.TAX,
            payslip_category=SalaryComponent.PayslipCategory.DEDUCTION,
            source_model="tests.annual_tax_summary",
            source_id=payslip.pk,
            amount=Decimal("-50"),
        )
        payslip.deductions = Decimal("50")
        payslip.save(update_fields=["deductions", "net_salary", "updated_at"])
        self.run.deduction_amount = Decimal("50")
        self.run.net_amount = Decimal("950")
        self.run.save(update_fields=["deduction_amount", "net_amount", "updated_at"])

        transition_payroll_run(self.run, "submit", self.actor)
        transition_payroll_run(self.run, "approve", self.actor)

        event = PayrollAccountingEvent.objects.get(
            payroll_run=self.run,
            event_type=PayrollAccountingEvent.EventType.ACCRUAL,
        )
        lines = {row["account_id"]: row for row in event.payload["lines"]}
        self.assertEqual(lines[self.tax_payable.pk]["debit"], "50.00")
        self.assertEqual(lines[self.tax_payable.pk]["credit"], "0.00")
        self.assertEqual(
            PayrollLiability.objects.get(
                payroll_run=self.run,
                account=self.salary_payable,
            ).original_amount,
            Decimal("950"),
        )
