from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from core.models import Company, TimeStampedModel
from modules.finance.models import Account, AccountingIntegrationEvent, AccountJournal
from modules.hr.models import PayrollAccountingEvent, PayrollDisbursement, PayrollRun, SalaryComponent


class PayrollAccountingConfiguration(TimeStampedModel):
    company = models.OneToOneField(Company, on_delete=models.PROTECT, related_name="gs_payroll_accounting")
    accrual_journal = models.ForeignKey(AccountJournal, on_delete=models.PROTECT, related_name="gs_payroll_accrual_configs")
    salary_expense_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="gs_payroll_salary_expense_configs")
    employer_contribution_expense_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name="gs_payroll_employer_expense_configs"
    )
    employee_salary_payable_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name="gs_payroll_salary_payable_configs"
    )
    tax_payable_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="gs_payroll_tax_payable_configs")
    pension_payable_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="gs_payroll_pension_payable_configs")
    health_payable_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="gs_payroll_health_payable_configs")
    employment_payable_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="gs_payroll_employment_payable_configs")
    other_payable_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="gs_payroll_other_payable_configs")
    default_disbursement_journal = models.ForeignKey(
        AccountJournal, on_delete=models.PROTECT, related_name="gs_payroll_disbursement_configs"
    )
    auto_post = models.BooleanField(default=True)

    class Meta:
        verbose_name_plural = "Payroll accounting configurations"

    def clean(self):
        super().clean()
        errors = {}
        account_types = {
            "salary_expense_account": Account.AccountType.EXPENSE,
            "employer_contribution_expense_account": Account.AccountType.EXPENSE,
            "employee_salary_payable_account": Account.AccountType.LIABILITY,
            "tax_payable_account": Account.AccountType.LIABILITY,
            "pension_payable_account": Account.AccountType.LIABILITY,
            "health_payable_account": Account.AccountType.LIABILITY,
            "employment_payable_account": Account.AccountType.LIABILITY,
            "other_payable_account": Account.AccountType.LIABILITY,
        }
        for field_name, expected_type in account_types.items():
            account = getattr(self, field_name, None)
            if account is None:
                continue
            if self.company_id and account.company_id != self.company_id:
                errors[field_name] = "Account must belong to the selected company."
            elif not account.active or account.deprecated:
                errors[field_name] = "Select an active, non-deprecated account."
            elif account.account_type != expected_type:
                errors[field_name] = f"Select an {expected_type} account."
        if self.accrual_journal_id:
            journal = self.accrual_journal
            if journal.company_id != self.company_id:
                errors["accrual_journal"] = "Journal must belong to the selected company."
            elif not journal.active or journal.journal_type != AccountJournal.JournalType.GENERAL:
                errors["accrual_journal"] = "Select an active General journal."
        if self.default_disbursement_journal_id:
            journal = self.default_disbursement_journal
            if journal.company_id != self.company_id:
                errors["default_disbursement_journal"] = "Journal must belong to the selected company."
            elif not journal.active or journal.journal_type not in {
                AccountJournal.JournalType.BANK, AccountJournal.JournalType.CASH,
            }:
                errors["default_disbursement_journal"] = "Select an active Bank or Cash journal."
            elif not journal.default_credit_account_id:
                errors["default_disbursement_journal"] = "The disbursement journal needs a default credit account."
            else:
                liquidity = journal.default_credit_account
                if (
                    liquidity.company_id != self.company_id
                    or not liquidity.active
                    or liquidity.deprecated
                    or liquidity.account_type != Account.AccountType.ASSET
                ):
                    errors["default_disbursement_journal"] = (
                        "The disbursement journal credit account must be an active company Asset account."
                    )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def payable_account_id(self, role):
        return {
            "employee_salary": self.employee_salary_payable_account_id,
            "tax": self.tax_payable_account_id,
            "pension": self.pension_payable_account_id,
            "health": self.health_payable_account_id,
            "employment": self.employment_payable_account_id,
            "other": self.other_payable_account_id,
        }.get(role, self.other_payable_account_id)

    def __str__(self):
        return f"Payroll Accounting · {self.company}"


class PayrollComponentAccounting(TimeStampedModel):
    class PayableRole(models.TextChoices):
        EMPLOYEE_SALARY = "employee_salary", "Employee Salary"
        TAX = "tax", "Tax"
        PENSION = "pension", "Pension"
        HEALTH = "health", "Health"
        EMPLOYMENT = "employment", "Employment"
        OTHER = "other", "Other"

    salary_component = models.OneToOneField(
        SalaryComponent, on_delete=models.PROTECT, related_name="gs_accounting_mapping"
    )
    debit_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, blank=True, null=True, related_name="gs_payroll_component_debits"
    )
    credit_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, blank=True, null=True, related_name="gs_payroll_component_credits"
    )
    payable_role = models.CharField(max_length=20, choices=PayableRole.choices, default=PayableRole.OTHER)
    override_reason = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["salary_component__code"]

    def clean(self):
        super().clean()
        company_id = self.salary_component.company_id if self.salary_component_id else None
        errors = {}
        for field_name, expected_type in (
            ("debit_account", Account.AccountType.EXPENSE),
            ("credit_account", Account.AccountType.LIABILITY),
        ):
            account = getattr(self, field_name, None)
            if account is None:
                continue
            if company_id and account.company_id != company_id:
                errors[field_name] = "Account must belong to the component company."
            elif not account.active or account.deprecated:
                errors[field_name] = "Select an active, non-deprecated account."
            elif account.account_type != expected_type:
                errors[field_name] = f"Select an {expected_type} account."
        if (self.debit_account_id or self.credit_account_id) and len(self.override_reason.strip()) < 12:
            errors["override_reason"] = "Explain account overrides in at least 12 characters."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.salary_component} · {self.get_payable_role_display()}"


class PayrollLiability(TimeStampedModel):
    class Status(models.TextChoices):
        OUTSTANDING = "outstanding", "Outstanding"
        PARTIAL = "partial", "Partially Paid"
        PAID = "paid", "Paid"

    payroll_run = models.ForeignKey(PayrollRun, on_delete=models.PROTECT, related_name="accounting_liabilities")
    payroll_event = models.ForeignKey(
        PayrollAccountingEvent, on_delete=models.PROTECT, related_name="liabilities"
    )
    integration_event = models.ForeignKey(
        AccountingIntegrationEvent, on_delete=models.PROTECT, related_name="payroll_liabilities"
    )
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="payroll_liabilities")
    payable_role = models.CharField(max_length=20, choices=PayrollComponentAccounting.PayableRole.choices)
    original_amount = models.DecimalField(max_digits=18, decimal_places=2)
    paid_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OUTSTANDING)

    class Meta:
        ordering = ["payroll_run_id", "account__code"]
        constraints = [
            models.UniqueConstraint(fields=["payroll_event", "account"], name="unique_payroll_event_liability")
        ]

    @property
    def remaining_amount(self):
        return self.original_amount - self.paid_amount

    def __str__(self):
        return f"{self.payroll_run} · {self.account}"


class PayrollDisbursementDetail(TimeStampedModel):
    class PaymentMethod(models.TextChoices):
        BANK = "bank", "Bank"
        CASH = "cash", "Cash"

    disbursement = models.OneToOneField(
        PayrollDisbursement, on_delete=models.PROTECT, related_name="accounting_detail"
    )
    payment_method = models.CharField(max_length=10, choices=PaymentMethod.choices, default=PaymentMethod.BANK)
    journal = models.ForeignKey(AccountJournal, on_delete=models.PROTECT, related_name="payroll_disbursements")
    proof_url = models.URLField(blank=True)
    proof_name = models.CharField(max_length=255, blank=True)
    proof_content_type = models.CharField(max_length=120, blank=True, editable=False)
    proof_size = models.PositiveIntegerField(default=0, editable=False)
    proof_content = models.BinaryField(blank=True, null=True, editable=False)
    internal_note = models.TextField(blank=True)
    proof_uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="uploaded_payroll_payment_proofs",
        editable=False,
    )
    proof_uploaded_at = models.DateTimeField(blank=True, null=True, editable=False)
    integration_event = models.OneToOneField(
        AccountingIntegrationEvent, on_delete=models.PROTECT, blank=True, null=True,
        related_name="payroll_disbursement_detail",
    )

    def clean(self):
        super().clean()
        if self.disbursement_id and self.journal_id:
            if self.journal.company_id != self.disbursement.payroll_run.company_id:
                raise ValidationError({"journal": "Journal must belong to the Payroll Run company."})
            if self.journal.journal_type != self.payment_method:
                raise ValidationError({"journal": "Journal type must match the payment method."})
            if not self.journal.default_credit_account_id:
                raise ValidationError({"journal": "Payment journal needs a default credit account."})
            liquidity = self.journal.default_credit_account
            if (
                not self.journal.active
                or not liquidity.active
                or liquidity.deprecated
                or liquidity.account_type != Account.AccountType.ASSET
            ):
                raise ValidationError({"journal": "Payment journal requires an active Asset credit account."})

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return str(self.disbursement)


class PayrollDisbursementLiabilityLine(TimeStampedModel):
    class Status(models.TextChoices):
        PREPARED = "prepared", "Prepared"
        PAID = "paid", "Paid"

    detail = models.ForeignKey(PayrollDisbursementDetail, on_delete=models.PROTECT, related_name="liability_lines")
    liability = models.ForeignKey(PayrollLiability, on_delete=models.PROTECT, related_name="disbursement_lines")
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    source_snapshot = models.JSONField(default=dict, blank=True, editable=False)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PREPARED)
    paid_at = models.DateTimeField(blank=True, null=True, editable=False)

    class Meta:
        ordering = ["liability__account__code", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["detail", "liability"], name="unique_disbursement_liability")
        ]

    def clean(self):
        super().clean()
        if self.amount is None or self.amount <= Decimal("0"):
            raise ValidationError({"amount": "Disbursement amount must be positive."})
        if self.liability_id and self.amount > self.liability.remaining_amount:
            raise ValidationError({"amount": "Disbursement cannot exceed the outstanding liability."})
        if self.detail_id and self.liability_id and (
            self.detail.disbursement.payroll_run_id != self.liability.payroll_run_id
        ):
            raise ValidationError({"liability": "Liability must belong to the disbursement Payroll Run."})

    def save(self, *args, **kwargs):
        if self.pk and self.detail.disbursement.status == PayrollDisbursement.Status.COMPLETED:
            raise ValidationError("Posted payroll disbursement lines are immutable.")
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.detail.disbursement.status == PayrollDisbursement.Status.COMPLETED:
            raise ValidationError("Posted payroll disbursement lines cannot be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.detail} · {self.liability.account}"
