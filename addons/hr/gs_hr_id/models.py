import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.utils import timezone

from core.models import Company, Employee, TimeStampedModel
from modules.hr.models import HRYear, PayrollPeriod, Payslip, PayslipLine, SalaryComponent


def current_tax_year():
    return timezone.localdate().year


class IndonesiaPayrollTaxSetting(TimeStampedModel):
    company = models.OneToOneField(
        Company,
        on_delete=models.PROTECT,
        related_name="indonesia_payroll_tax_setting",
    )
    name = models.CharField(max_length=255, default="Indonesia Payroll Tax Settings")
    active = models.BooleanField(default=True)
    bpjs_kesehatan_limit = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    jaminan_pensiun_limit = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    bpjs_pension_age_limit = models.PositiveSmallIntegerField(default=0)
    biaya_jabatan_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    biaya_jabatan_monthly_cap = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    biaya_jabatan_annualized_cap = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    pph26_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )

    class Meta:
        ordering = ["company__name"]

    def clean(self):
        super().clean()
        amount_fields = (
            "bpjs_kesehatan_limit",
            "jaminan_pensiun_limit",
            "biaya_jabatan_monthly_cap",
            "biaya_jabatan_annualized_cap",
        )
        errors = {
            field_name: "Amount cannot be negative."
            for field_name in amount_fields
            if getattr(self, field_name) is not None and getattr(self, field_name) < 0
        }
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.name} · {self.company}"


class IndonesiaCoretaxIdentity(TimeStampedModel):
    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="indonesia_coretax_identities",
    )
    branch = models.ForeignKey(
        "organization.Branch",
        on_delete=models.PROTECT,
        related_name="indonesia_coretax_identities",
        blank=True,
        null=True,
    )
    id_tku = models.CharField("ID TKU", max_length=64)
    npwp_no = models.CharField("Company NPWP", max_length=32, blank=True)
    country_code = models.CharField(max_length=3, default="ID")
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["company__name", "branch__name", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["branch"],
                condition=models.Q(branch__isnull=False),
                name="gs_hr_id_unique_coretax_branch_identity",
            ),
            models.UniqueConstraint(
                fields=["company"],
                condition=models.Q(branch__isnull=True),
                name="gs_hr_id_unique_coretax_company_identity",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        self.id_tku = (self.id_tku or "").strip()
        self.npwp_no = (self.npwp_no or "").strip()
        self.country_code = (self.country_code or "").strip().upper()
        if not self.id_tku:
            errors["id_tku"] = "ID TKU is required."
        if self.branch_id and self.branch.company_id != self.company_id:
            errors["branch"] = "Branch must belong to the selected company."
        if len(self.country_code) not in {2, 3} or not self.country_code.isalpha():
            errors["country_code"] = "Country Code must contain 2 or 3 letters."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        owner = self.branch if self.branch_id else self.company
        return f"{owner} · {self.id_tku}"


class PayrollBankTransferSourceAccount(TimeStampedModel):
    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="indonesia_payroll_source_accounts",
    )
    bank_key = models.CharField(
        max_length=16,
        choices=(
            ("bca", "BCA"),
            ("bni", "BNI"),
            ("bri", "BRI"),
            ("mandiri", "Mandiri"),
            ("cimb_niaga", "CIMB Niaga"),
        ),
    )
    bank_name = models.CharField(max_length=160)
    bic = models.CharField(max_length=50, blank=True)
    account_number = models.CharField(max_length=80)
    account_holder = models.CharField(max_length=255)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["company__name", "bank_name", "account_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "account_number"],
                name="gs_hr_id_unique_payroll_source_account",
            ),
        ]

    def clean(self):
        super().clean()
        if not re.sub(r"\D", "", self.account_number or ""):
            raise ValidationError({"account_number": "Account Number must contain digits."})

    def __str__(self):
        return f"{self.bank_name} · {self.account_number}"


class PayrollBankTransferExport(TimeStampedModel):
    class State(models.TextChoices):
        DONE = "done", "Done"

    reference = models.CharField(max_length=64, unique=True, editable=False)
    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="indonesia_payroll_bank_transfer_exports",
    )
    bank_key = models.CharField(max_length=16)
    serializer_key = models.CharField(max_length=64)
    output_format = models.CharField(max_length=8, default="xlsx")
    period = models.ForeignKey(
        PayrollPeriod,
        on_delete=models.PROTECT,
        related_name="indonesia_bank_transfer_exports",
    )
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(12)],
    )
    transfer_date = models.DateField(blank=True, null=True)
    source_bank_account = models.ForeignKey(
        PayrollBankTransferSourceAccount,
        on_delete=models.PROTECT,
        related_name="exports",
        blank=True,
        null=True,
    )
    source_account_number = models.CharField(max_length=128, blank=True)
    filename = models.CharField(max_length=255)
    content_type = models.CharField(max_length=120)
    file_content = models.BinaryField(editable=False)
    file_hash = models.CharField(max_length=64, editable=False)
    file_size = models.PositiveBigIntegerField(editable=False)
    total_records = models.PositiveIntegerField(default=0)
    total_amount = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    parameters_snapshot = models.JSONField(default=dict, blank=True, editable=False)
    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="indonesia_payroll_bank_transfer_exports",
        blank=True,
        null=True,
    )
    generated_at = models.DateTimeField(default=timezone.now, editable=False)
    state = models.CharField(max_length=16, choices=State.choices, default=State.DONE)

    class Meta:
        ordering = ["-generated_at", "-pk"]

    def clean(self):
        super().clean()
        errors = {}
        if self.period_id and self.company_id and self.period.company_id != self.company_id:
            errors["period"] = "Payslip Period must belong to the selected company."
        if (
            self.source_bank_account_id
            and self.company_id
            and self.source_bank_account.company_id != self.company_id
        ):
            errors["source_bank_account"] = "Source Bank Account must belong to the company."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Payroll bank transfer export history is immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Payroll bank transfer export history cannot be deleted.")

    def __str__(self):
        return self.reference


class PayrollBankTransferExportLine(TimeStampedModel):
    export = models.ForeignKey(
        PayrollBankTransferExport,
        on_delete=models.CASCADE,
        related_name="lines",
    )
    sequence = models.PositiveIntegerField(default=10)
    employee = models.ForeignKey(
        Employee,
        on_delete=models.SET_NULL,
        related_name="indonesia_bank_transfer_export_lines",
        blank=True,
        null=True,
    )
    payslip = models.ForeignKey(
        Payslip,
        on_delete=models.SET_NULL,
        related_name="indonesia_bank_transfer_export_lines",
        blank=True,
        null=True,
    )
    employee_code = models.CharField(max_length=64, blank=True)
    employee_name = models.CharField(max_length=255)
    account_number = models.CharField(max_length=128)
    account_holder = models.CharField(max_length=255)
    bank_name = models.CharField(max_length=255)
    bank_bic = models.CharField(max_length=64, blank=True)
    amount = models.DecimalField(max_digits=20, decimal_places=2)
    route = models.CharField(max_length=32)
    status = models.CharField(max_length=16, default="valid")
    message = models.TextField(blank=True)

    class Meta:
        ordering = ["export_id", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["export", "sequence"],
                name="gs_hr_id_unique_bank_transfer_export_sequence",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Payroll bank transfer export lines are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Payroll bank transfer export lines cannot be deleted.")

    def __str__(self):
        return f"{self.export.reference} · {self.sequence} · {self.employee_name}"


class TaxSPTType(TimeStampedModel):
    name = models.CharField(max_length=255, unique=True)
    code = models.CharField(max_length=50, unique=True, editable=False)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "SPT Type"
        verbose_name_plural = "SPT Types"

    @staticmethod
    def format_code(name):
        value = (name or "").upper().replace(" ", "_").replace("/", "_")
        value = re.sub(r"[^A-Z0-9_]", "", value)
        return re.sub(r"_+", "_", value).strip("_")

    def clean(self):
        super().clean()
        self.name = (self.name or "").strip()
        if not self.name:
            raise ValidationError({"name": "Name is required."})

    def save(self, *args, **kwargs):
        self.name = (self.name or "").strip()
        self.code = self.format_code(self.name)
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.name or "SPT Type"


class TaxSPTCategory(TimeStampedModel):
    spt_type = models.ForeignKey(
        TaxSPTType,
        on_delete=models.PROTECT,
        related_name="categories",
    )
    name = models.CharField(max_length=255)
    code = models.CharField(max_length=160, editable=False)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["spt_type__name", "name"]
        verbose_name = "SPT Category"
        verbose_name_plural = "SPT Categories"
        constraints = [
            models.UniqueConstraint(
                fields=["spt_type", "name"],
                name="gs_hr_id_unique_spt_category_name",
            ),
            models.UniqueConstraint(
                fields=["spt_type", "code"],
                name="gs_hr_id_unique_spt_category_code",
            ),
        ]

    @staticmethod
    def format_code(name):
        value = (name or "").upper().replace(" ", "_")
        value = re.sub(r"[^A-Z0-9_]", "", value)
        return re.sub(r"_+", "_", value).strip("_")

    def clean(self):
        super().clean()
        self.name = (self.name or "").strip()
        errors = {}
        if not self.name:
            errors["name"] = "Name is required."
        if self.spt_type_id and not self.spt_type.active and self.active:
            errors["spt_type"] = "An active SPT Category requires an active SPT Type."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.name = (self.name or "").strip()
        self.code = self.format_code(self.name)
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        if self.spt_type_id:
            return f"{self.spt_type.name} / {self.name}"
        return self.name or "SPT Category"


class TaxNaturaCategory(TimeStampedModel):
    class TaxTreatment(models.TextChoices):
        PARTIALLY_TAXABLE = "partially_taxable", "Partially Taxable"
        FULLY_TAXABLE = "fully_taxable", "Fully Taxable"
        NON_TAXABLE = "non_taxable", "Non Taxable"

    class LimitPeriod(models.TextChoices):
        MONTHLY = "monthly", "Monthly"
        YEARLY = "yearly", "Yearly"

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="indonesia_natura_categories",
        help_text="Leave empty for a global Indonesia master shared by all companies.",
    )
    code = models.CharField(max_length=64)
    name = models.CharField(max_length=255)
    tax_treatment = models.CharField(
        max_length=32,
        choices=TaxTreatment.choices,
        default=TaxTreatment.PARTIALLY_TAXABLE,
    )
    limit_period = models.CharField(
        max_length=16,
        choices=LimitPeriod.choices,
        default=LimitPeriod.MONTHLY,
    )
    maximum_non_taxable_amount = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        default=0,
    )
    effective_from = models.DateField(blank=True, null=True)
    effective_to = models.DateField(blank=True, null=True)
    regulation_reference = models.CharField(max_length=255, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["code", "name"]
        verbose_name = "Natura Tax Category"
        verbose_name_plural = "Natura Tax Categories"
        constraints = [
            models.UniqueConstraint(
                fields=["company", "code"],
                condition=models.Q(company__isnull=False),
                name="gs_hr_id_unique_company_natura_code",
            ),
            models.UniqueConstraint(
                fields=["code"],
                condition=models.Q(company__isnull=True),
                name="gs_hr_id_unique_global_natura_code",
            ),
            models.CheckConstraint(
                condition=models.Q(maximum_non_taxable_amount__gte=0),
                name="gs_hr_id_natura_limit_nonnegative",
            ),
        ]

    @staticmethod
    def normalize_code(value):
        code = (value or "").strip().upper().replace(" ", "_")
        code = re.sub(r"[^A-Z0-9_]", "", code)
        return re.sub(r"_+", "_", code).strip("_")

    def clean(self):
        super().clean()
        self.code = self.normalize_code(self.code)
        self.name = (self.name or "").strip()
        errors = {}
        if not self.code:
            errors["code"] = "Code is required."
        if not self.name:
            errors["name"] = "Name is required."
        if self.maximum_non_taxable_amount is None or self.maximum_non_taxable_amount < 0:
            errors["maximum_non_taxable_amount"] = "Maximum non-taxable amount cannot be negative."
        if self.effective_from and self.effective_to and self.effective_to < self.effective_from:
            errors["effective_to"] = "Effective To must be on or after Effective From."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.code = self.normalize_code(self.code)
        self.full_clean()
        return super().save(*args, **kwargs)

    def is_effective_on(self, value):
        return bool(
            self.active
            and (self.effective_from is None or self.effective_from <= value)
            and (self.effective_to is None or self.effective_to >= value)
        )

    def __str__(self):
        return f"{self.code} - {self.name}"


class SalaryComponentIndonesiaTaxMapping(TimeStampedModel):
    component = models.OneToOneField(
        SalaryComponent,
        on_delete=models.PROTECT,
        related_name="indonesia_tax_mapping",
    )
    spt_category = models.ForeignKey(
        TaxSPTCategory,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="salary_component_mappings",
    )
    is_natura = models.BooleanField(default=False)
    natura_category = models.ForeignKey(
        TaxNaturaCategory,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="salary_component_mappings",
    )

    class Meta:
        ordering = ["component__company__name", "component__sequence", "component__code"]
        verbose_name = "Indonesia Salary Component Tax Mapping"
        verbose_name_plural = "Indonesia Salary Component Tax Mappings"

    def clean(self):
        super().clean()
        errors = {}
        if self.spt_category_id and (
            not self.spt_category.active or not self.spt_category.spt_type.active
        ):
            errors["spt_category"] = "Select a category under an active SPT Type."
        if self.is_natura:
            if not self.natura_category_id:
                errors["natura_category"] = "Natura Category is required."
            elif not self.natura_category.active:
                errors["natura_category"] = "Select an active Natura Category."
            elif (
                self.natura_category.company_id
                and self.component_id
                and self.natura_category.company_id != self.component.company_id
            ):
                errors["natura_category"] = "Natura Category must be global or belong to the component company."
            if self.component_id:
                if self.component.computation_mode != SalaryComponent.ComputationMode.FIXED:
                    errors["component"] = "Natura Salary Components must use Fixed Amount computation."
                elif not self.component.taxable:
                    errors["component"] = "Natura Salary Components must be taxable."
                elif self.component.default_amount < 0:
                    errors["component"] = "Natura Salary Component amount cannot be negative."
        elif self.natura_category_id:
            errors["natura_category"] = "Enable Is Natura before selecting a Natura Category."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.component} · Indonesia Tax Mapping"


class PayslipNaturaSnapshot(TimeStampedModel):
    payslip_line = models.OneToOneField(
        PayslipLine,
        on_delete=models.PROTECT,
        related_name="indonesia_natura_snapshot",
    )
    employee = models.ForeignKey(
        Employee,
        on_delete=models.PROTECT,
        related_name="indonesia_natura_snapshots",
    )
    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="indonesia_natura_snapshots",
    )
    natura_category = models.ForeignKey(
        TaxNaturaCategory,
        on_delete=models.PROTECT,
        related_name="payslip_snapshots",
    )
    spt_category = models.ForeignKey(
        TaxSPTCategory,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="natura_payslip_snapshots",
    )
    component_code = models.CharField(max_length=64)
    component_name = models.CharField(max_length=120)
    natura_category_code = models.CharField(max_length=64)
    natura_category_name = models.CharField(max_length=255)
    limit_period = models.CharField(max_length=16)
    gross_amount = models.DecimalField(max_digits=18, decimal_places=2)
    exempt_amount = models.DecimalField(max_digits=18, decimal_places=2)
    taxable_amount = models.DecimalField(max_digits=18, decimal_places=2)
    limit_before = models.DecimalField(max_digits=18, decimal_places=2)
    limit_after = models.DecimalField(max_digits=18, decimal_places=2)
    calculation_snapshot = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["payslip_line__payslip_id", "payslip_line__sequence", "pk"]
        verbose_name = "Payslip Natura Snapshot"
        verbose_name_plural = "Payslip Natura Snapshots"

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Payslip Natura snapshots are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Payslip Natura snapshots are immutable.")

    def __str__(self):
        return f"{self.payslip_line} · {self.natura_category_code}"


class TaxPTKP(TimeStampedModel):
    name = models.CharField(max_length=50, unique=True)
    code = models.CharField(max_length=50, unique=True, editable=False)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    active = models.BooleanField(default=True, editable=False)

    class Meta:
        ordering = ["name"]
        verbose_name = "PTKP Configuration"
        verbose_name_plural = "PTKP Configurations"

    @staticmethod
    def format_code(name):
        value = (name or "").upper().replace("/", "_").replace(" ", "_")
        return re.sub(r"[^A-Z0-9_]", "", value)

    @classmethod
    def from_db(cls, db, field_names, values):
        instance = super().from_db(db, field_names, values)
        if "name" in field_names:
            instance._loaded_name = instance.name
        return instance

    def clean(self):
        super().clean()
        errors = {}
        if not (self.name or "").strip():
            errors["name"] = "Name is required."
        if self.amount is None:
            errors["amount"] = "Amount is required."
        elif self.amount < 0:
            errors["amount"] = "Amount cannot be less than zero."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.name = (self.name or "").strip().upper()
        name_changed = (
            not self._state.adding
            and hasattr(self, "_loaded_name")
            and self.name != self._loaded_name
        )
        if not self.code or name_changed:
            self.code = self.format_code(self.name)
        self.full_clean()
        super().save(*args, **kwargs)
        self._loaded_name = self.name

    def __str__(self):
        return self.name


class PTKPChangeStatusSequence(TimeStampedModel):
    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="indonesia_ptkp_change_sequences",
    )
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(12)]
    )
    next_number = models.PositiveBigIntegerField(default=1)

    class Meta:
        ordering = ["company__code", "year", "month"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "year", "month"],
                name="gs_hr_id_unique_ptkp_change_sequence",
            ),
        ]

    def __str__(self):
        return f"PCS/{self.company.code}/{self.year % 100:02d}/{self.month:02d} → {self.next_number}"


class PTKPChangeStatus(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        TO_APPROVE = "to_approve", "To Approve"
        WAITING_UPDATE = "waiting_update", "Waiting Update"
        UPDATED = "updated", "Updated"
        REJECTED = "rejected", "Rejected"

    reference = models.CharField(max_length=64, unique=True, editable=False, db_index=True)
    hr_year = models.ForeignKey(
        HRYear,
        on_delete=models.PROTECT,
        related_name="indonesia_ptkp_change_statuses",
    )
    employee = models.ForeignKey(
        Employee,
        on_delete=models.PROTECT,
        related_name="indonesia_ptkp_change_statuses",
    )
    current_ptkp = models.ForeignKey(
        TaxPTKP,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="previous_change_statuses",
        editable=False,
    )
    new_ptkp = models.ForeignKey(
        TaxPTKP,
        on_delete=models.PROTECT,
        related_name="requested_change_statuses",
    )
    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="indonesia_ptkp_change_statuses",
        editable=False,
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
        editable=False,
    )
    rejection_reason = models.TextField(blank=True, editable=False)

    class Meta:
        ordering = ["-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["employee", "hr_year"],
                name="gs_hr_id_unique_employee_ptkp_change_year",
            ),
        ]
        indexes = [
            models.Index(
                fields=["company", "status", "hr_year"],
                name="gs_hr_id_ptkp_due_idx",
            ),
            models.Index(
                fields=["employee", "status"],
                name="gs_hr_id_ptkp_employee_idx",
            ),
        ]

    @property
    def department(self):
        return self.employee.department_record if self.employee_id else None

    @property
    def job_position(self):
        return self.employee.job_position if self.employee_id else None

    def clean(self):
        super().clean()
        errors = {}
        if self.employee_id and self.company_id and self.employee.company_id != self.company_id:
            errors["employee"] = "Employee must belong to the selected company."
        if self.hr_year_id and self.company_id and self.hr_year.company_id != self.company_id:
            errors["hr_year"] = "HR Year must belong to the employee company."
        if self.new_ptkp_id and not self.new_ptkp.active:
            errors["new_ptkp"] = "Select an active PTKP configuration."
        if self._state.adding and self.status != self.Status.DRAFT:
            errors["status"] = "A PTKP Change Status must be created in Draft."
        if errors:
            raise ValidationError(errors)

    @transaction.atomic
    def save(self, *args, **kwargs):
        previous = None
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values(
                "reference",
                "hr_year_id",
                "employee_id",
                "current_ptkp_id",
                "new_ptkp_id",
                "company_id",
                "status",
            ).first()
        if previous:
            if self.reference != previous["reference"]:
                raise ValidationError("PTKP Change Status references are immutable.")
            if self.status != previous["status"]:
                raise ValidationError("PTKP Change Status must use its workflow actions.")
            locked_fields = ("hr_year_id", "employee_id", "current_ptkp_id", "new_ptkp_id", "company_id")
            if previous["status"] != self.Status.DRAFT and any(
                getattr(self, field_name) != previous[field_name] for field_name in locked_fields
            ):
                raise ValidationError("PTKP Change Status details can only be changed while Draft.")
        if self.employee_id:
            self.company_id = self.employee.company_id
            profile = EmployeeIndonesiaTaxProfile.objects.filter(employee_id=self.employee_id).only("ptkp_id").first()
            if profile is None:
                raise ValidationError({"employee": "Configure Indonesia Tax Information for this employee first."})
            if self._state.adding or (previous and self.employee_id != previous["employee_id"]):
                self.current_ptkp_id = profile.ptkp_id
        if self.hr_year_id and (
            self._state.adding or (previous and self.hr_year_id != previous["hr_year_id"])
        ):
            expected_year = timezone.localdate().year + 1
            if self.hr_year.date_start.year != expected_year:
                raise ValidationError({"hr_year": f"HR Year must start in {expected_year}."})
        if not self.reference:
            from .ptkp_changes import allocate_ptkp_change_reference

            self.reference = allocate_ptkp_change_reference(self.company_id)
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status != self.Status.DRAFT:
            raise ValidationError("Only Draft PTKP Change Status records can be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return self.reference or "New"


class TaxPTKPDaily(TimeStampedModel):
    daily_income_ptkp = models.BigIntegerField(
        verbose_name="Daily Income (PTKP)",
        help_text="Daily PTKP threshold used by salary rules.",
    )
    cumulative_income_start = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        default=0,
        verbose_name="Cumulative Income Start",
    )
    cumulative_income_end = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        default=0,
        verbose_name="Cumulative Income End",
    )
    tax_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name="Tax Rate (%)",
    )
    tax_penalty_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name="Tax Penalty Rate (%)",
    )
    active = models.BooleanField(default=True, editable=False)

    class Meta:
        ordering = ["cumulative_income_start"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(daily_income_ptkp__gte=0),
                name="gs_hr_id_daily_ptkp_nonnegative",
            ),
            models.CheckConstraint(
                condition=models.Q(cumulative_income_start__gte=0),
                name="gs_hr_id_daily_start_nonnegative",
            ),
            models.CheckConstraint(
                condition=models.Q(cumulative_income_end__gt=models.F("cumulative_income_start")),
                name="gs_hr_id_daily_end_after_start",
            ),
            models.CheckConstraint(
                condition=models.Q(tax_rate__gte=0, tax_rate__lte=100),
                name="gs_hr_id_daily_tax_rate_range",
            ),
            models.CheckConstraint(
                condition=models.Q(tax_penalty_rate__gte=0, tax_penalty_rate__lte=100),
                name="gs_hr_id_daily_penalty_range",
            ),
            models.CheckConstraint(
                condition=models.Q(tax_penalty_rate__gte=models.F("tax_rate")),
                name="gs_hr_id_daily_penalty_gte_rate",
            ),
        ]
        verbose_name = "PTKP Harian Lepas"
        verbose_name_plural = "PTKP Harian Lepas"

    def clean(self):
        super().clean()
        errors = {}
        if self.daily_income_ptkp is None:
            errors["daily_income_ptkp"] = "Daily Income (PTKP) is required."
        elif self.daily_income_ptkp < 0:
            errors["daily_income_ptkp"] = "Daily Income (PTKP) cannot be less than 0."
        if self.cumulative_income_start is None:
            errors["cumulative_income_start"] = "Cumulative Income Start is required."
        elif self.cumulative_income_start < 0:
            errors["cumulative_income_start"] = "Cumulative Income Start cannot be less than 0."
        if self.cumulative_income_end is None:
            errors["cumulative_income_end"] = "Cumulative Income End is required."
        elif (
            self.cumulative_income_start is not None
            and self.cumulative_income_end <= self.cumulative_income_start
        ):
            errors["cumulative_income_end"] = (
                "Cumulative Income End must be greater than Cumulative Income Start."
            )
        if self.tax_rate is None:
            errors["tax_rate"] = "Tax Rate is required."
        elif not 0 <= self.tax_rate <= 100:
            errors["tax_rate"] = "Tax Rate must be between 0 and 100."
        if self.tax_penalty_rate is None:
            errors["tax_penalty_rate"] = "Tax Penalty Rate is required."
        elif not 0 <= self.tax_penalty_rate <= 100:
            errors["tax_penalty_rate"] = "Tax Penalty Rate must be between 0 and 100."
        elif self.tax_rate is not None and self.tax_penalty_rate < self.tax_rate:
            errors["tax_penalty_rate"] = "Tax Penalty Rate cannot be lower than Tax Rate."
        if errors:
            raise ValidationError(errors)

        if self.active and type(self).objects.filter(
            active=True,
            cumulative_income_start__lte=self.cumulative_income_end,
            cumulative_income_end__gte=self.cumulative_income_start,
        ).exclude(pk=self.pk).exists():
            raise ValidationError({
                "cumulative_income_start": "Cumulative income range overlaps with existing record."
            })

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    @staticmethod
    def _format_income(value):
        return f"{value:,.0f}" if value == int(value) else f"{value:,}"

    def __str__(self):
        return (
            f"{self._format_income(self.cumulative_income_start)} - "
            f"{self._format_income(self.cumulative_income_end)}"
        )


class TaxTERCategory(TimeStampedModel):
    code = models.CharField(max_length=10, unique=True, editable=False)
    name = models.CharField(max_length=255, unique=True, editable=False)
    active = models.BooleanField(default=True, editable=False)

    class Meta:
        ordering = ["code"]
        verbose_name = "TER Category"
        verbose_name_plural = "TER Categories"

    @property
    def used_record_count(self):
        prefetched = getattr(self, "_prefetched_objects_cache", {}).get("rates")
        if prefetched is not None:
            return sum(1 for rate in prefetched if rate.active)
        return self.rates.filter(active=True).count()

    def delete(self, *args, **kwargs):
        raise ValidationError("TER Category records are governance master data and cannot be deleted.")

    def __str__(self):
        return self.name


class TaxTERRate(TimeStampedModel):
    category = models.ForeignKey(
        TaxTERCategory,
        on_delete=models.PROTECT,
        related_name="rates",
    )
    ptkps = models.ManyToManyField(TaxPTKP, related_name="ter_rates")
    bruto_income_from = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    bruto_income_to = models.DecimalField(max_digits=18, decimal_places=2, blank=True, null=True)
    ter_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["category__code", "bruto_income_from", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["category", "bruto_income_from"],
                name="gs_hr_id_unique_ter_category_start",
            ),
            models.CheckConstraint(
                condition=models.Q(bruto_income_from__gte=0),
                name="gs_hr_id_ter_start_nonnegative",
            ),
        ]
        verbose_name = "TER Rate"
        verbose_name_plural = "TER Rates"

    def clean(self):
        super().clean()
        errors = {}
        if self.bruto_income_from is not None and self.bruto_income_from < 0:
            errors["bruto_income_from"] = "Bruto Income From must be at least zero."
        if (
            self.bruto_income_to is not None
            and self.bruto_income_from is not None
            and self.bruto_income_to <= self.bruto_income_from
        ):
            errors["bruto_income_to"] = "Bruto Income To must be greater than Bruto Income From."
        if errors:
            raise ValidationError(errors)

    def delete(self, *args, **kwargs):
        raise ValidationError("TER Rate records are governance master data and cannot be deleted.")

    def __str__(self):
        upper = self.bruto_income_to if self.bruto_income_to is not None else "Unlimited"
        return f"{self.category.code}: {self.bruto_income_from} – {upper} ({self.ter_rate}%)"


class TaxFacility(TimeStampedModel):
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    active = models.BooleanField(default=True, editable=False)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["name"],
                condition=models.Q(active=True),
                name="gs_hr_id_unique_active_tax_facility",
            ),
        ]
        verbose_name = "Tax Facility"
        verbose_name_plural = "Tax Facilities"

    def clean(self):
        super().clean()
        self.name = (self.name or "").strip()
        if not self.name:
            raise ValidationError({"name": "Tax Facility Name is required."})

    def __str__(self):
        return self.name


class TaxDocument(TimeStampedModel):
    name = models.CharField(max_length=255)
    document_reference = models.CharField(max_length=255)
    active = models.BooleanField(default=True, editable=False)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["name"],
                condition=models.Q(active=True),
                name="gs_hr_id_unique_active_tax_document",
            ),
        ]
        verbose_name = "Tax Document"
        verbose_name_plural = "Tax Documents"

    def clean(self):
        super().clean()
        self.name = (self.name or "").strip()
        self.document_reference = (self.document_reference or "").strip()
        errors = {}
        if not self.name:
            errors["name"] = "Tax Document is required."
        if not self.document_reference:
            errors["document_reference"] = "Document Reference is required."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.name


class TaxObjectCode(TimeStampedModel):
    tax_object_code = models.CharField(max_length=255, unique=True)
    tax_object_name = models.CharField(max_length=255)
    deemed = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        blank=True,
        null=True,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    tarif = models.CharField(max_length=255)
    active = models.BooleanField(default=True, editable=False)

    class Meta:
        ordering = ["tax_object_code"]
        verbose_name = "Tax Object Code"
        verbose_name_plural = "Tax Object Codes"

    @property
    def display_name(self):
        if self.tax_object_code and self.tax_object_name:
            return f"{self.tax_object_code} - {self.tax_object_name}"
        return self.tax_object_code or "Tax Object Code"

    def clean(self):
        super().clean()
        self.tax_object_code = (self.tax_object_code or "").strip()
        self.tax_object_name = (self.tax_object_name or "").strip()
        self.tarif = (self.tarif or "").strip()
        errors = {}
        if not self.tax_object_code:
            errors["tax_object_code"] = "Kode Objek Pajak is required."
        if not self.tax_object_name:
            errors["tax_object_name"] = "Nama Objek Pajak is required."
        if not self.tarif:
            errors["tarif"] = "Tarif is required."
        if self.deemed is not None and not 0 <= self.deemed <= 100:
            errors["deemed"] = "Deemed must be between 0 and 100."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.display_name


class TaxKPP(TimeStampedModel):
    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="indonesia_tax_kpps",
    )
    name = models.CharField(max_length=255)
    address = models.TextField()
    phone = models.CharField(max_length=50, blank=True)
    fax = models.CharField(max_length=50, blank=True)
    active = models.BooleanField(default=True, editable=False)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "name"],
                condition=models.Q(active=True),
                name="gs_hr_id_unique_active_kpp_company_name",
            ),
        ]
        verbose_name = "KPP"
        verbose_name_plural = "KPPs"

    def clean(self):
        super().clean()
        self.name = (self.name or "").strip()
        self.address = (self.address or "").strip()
        errors = {}
        if not self.company_id:
            errors["company"] = "Company is required."
        if not self.name:
            errors["name"] = "Location Name is required."
        if not self.address:
            errors["address"] = "Address is required."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.name


class EmployeeIndonesiaTaxProfile(TimeStampedModel):
    class EmployeeTaxCategory(models.TextChoices):
        PNS = "pns", "PNS"
        NON_PNS = "non_pns", "Non PNS"

    class EmployeeTaxStatus(models.TextChoices):
        PERMANENT = "tetap", "Pegawai Tetap"
        NON_PERMANENT = "tidak_tetap", "Pegawai Tidak Tetap/Harian Lepas"

    class TaxCalculationMethod(models.TextChoices):
        GROSS = "gross", "Gross"
        GROSS_UP = "gross_up", "Gross-Up"
        NETT = "nett", "Nett"
        MIX = "mix", "Mix"

    employee = models.OneToOneField(
        Employee,
        on_delete=models.PROTECT,
        related_name="indonesia_tax_profile",
    )
    is_expatriate = models.BooleanField(default=False)
    have_npwp = models.BooleanField(default=False)
    npwp_no = models.CharField(max_length=20, blank=True)
    employee_tax_category = models.CharField(
        max_length=20,
        choices=EmployeeTaxCategory.choices,
        default=EmployeeTaxCategory.NON_PNS,
    )
    employee_tax_status = models.CharField(
        max_length=20,
        choices=EmployeeTaxStatus.choices,
        default=EmployeeTaxStatus.PERMANENT,
    )
    tax_calculation_method = models.CharField(
        max_length=20,
        choices=TaxCalculationMethod.choices,
        default=TaxCalculationMethod.GROSS,
    )
    ptkp = models.ForeignKey(
        TaxPTKP,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="employee_profiles",
    )
    tax_object_code = models.ForeignKey(
        TaxObjectCode,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="employee_profiles",
    )
    tax_facility = models.ForeignKey(
        TaxFacility,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="employee_profiles",
    )
    tax_document = models.ForeignKey(
        TaxDocument,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="employee_profiles",
    )
    kpp = models.ForeignKey(
        TaxKPP,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="employee_profiles",
    )
    has_multiple_employers = models.BooleanField(default=False)
    bpjs_tk_no = models.CharField(max_length=64, blank=True)
    bpjs_tk_date = models.DateField(blank=True, null=True)
    bpjs_kesehatan_no = models.CharField(max_length=64, blank=True)
    bpjs_kesehatan_date = models.DateField(blank=True, null=True)
    nip_pns = models.CharField("NIP PNS", max_length=64, blank=True)
    rank_group = models.CharField("Rank / Group", max_length=64, blank=True)

    class Meta:
        ordering = ["employee__name"]

    def clean(self):
        super().clean()
        errors = {}
        compact_npwp = re.sub(r"\D", "", self.npwp_no or "")
        if self.have_npwp and len(compact_npwp) not in {15, 16}:
            errors["npwp_no"] = "NPWP must contain 15 or 16 digits."
        if not self.have_npwp and self.npwp_no:
            errors["npwp_no"] = "Clear NPWP Number when Have NPWP is disabled."
        if self.ptkp_id and not self.ptkp.active:
            errors["ptkp"] = "Select an active PTKP configuration."
        for field_name in ("tax_object_code", "tax_facility", "tax_document", "kpp"):
            related_id = getattr(self, f"{field_name}_id")
            related = getattr(self, field_name, None)
            if related_id and not related.active:
                errors[field_name] = f"Select an active {field_name.replace('_', ' ')}."
        if self.kpp_id and self.employee_id and self.kpp.company_id != self.employee.company_id:
            errors["kpp"] = "KPP must belong to the employee company."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        ptkp = self.ptkp if self.ptkp_id else "PTKP not set"
        return f"{self.employee} · {ptkp} · {self.get_tax_calculation_method_display()}"


INDONESIA_TAX_SNAPSHOT_IMMUTABLE_ERROR = "Indonesia payslip tax snapshots are immutable."


class PayslipIndonesiaTaxSnapshotQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError(INDONESIA_TAX_SNAPSHOT_IMMUTABLE_ERROR)

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError(INDONESIA_TAX_SNAPSHOT_IMMUTABLE_ERROR)

    def delete(self):
        raise ValidationError(INDONESIA_TAX_SNAPSHOT_IMMUTABLE_ERROR)


class PayslipIndonesiaTaxSnapshot(TimeStampedModel):
    objects = PayslipIndonesiaTaxSnapshotQuerySet.as_manager()

    payslip = models.OneToOneField(
        Payslip,
        on_delete=models.PROTECT,
        related_name="indonesia_tax_snapshot",
    )
    tax_calculation_method = models.CharField(max_length=20)
    ptkp_status = models.CharField(max_length=50)
    ter_rate = models.DecimalField(max_digits=5, decimal_places=2)
    taxable_bruto = models.DecimalField(max_digits=18, decimal_places=2)
    tax_amount = models.DecimalField(max_digits=18, decimal_places=2)
    tax_allowance = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    employer_tax = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    gross_income = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    gross_up_income = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    base_bruto = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    initial_ter_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    employee_tax = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    previous_employer_input = models.ForeignKey(
        "PreviousEmployerTaxInput",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="payslip_snapshots",
    )
    previous_employer_name = models.CharField(max_length=255, blank=True)
    previous_employer_npwp = models.CharField(max_length=64, blank=True)
    previous_net_income = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    previous_tax_withheld = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    previous_tax_certificate_no = models.CharField(max_length=128, blank=True)
    calculation_trace = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-payslip__period_end", "payslip__employee__name"]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError(INDONESIA_TAX_SNAPSHOT_IMMUTABLE_ERROR)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(INDONESIA_TAX_SNAPSHOT_IMMUTABLE_ERROR)

    def __str__(self):
        return f"{self.payslip} · PPh21 {self.tax_amount}"


class PreviousEmployerTaxInput(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        CONFIRMED = "confirmed", "Confirmed"
        CANCELLED = "cancelled", "Cancelled"

    name = models.CharField(max_length=64, default="New", verbose_name="Document Number")
    employee = models.ForeignKey(
        Employee,
        on_delete=models.PROTECT,
        related_name="indonesia_previous_employer_tax_inputs",
    )
    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="indonesia_previous_employer_tax_inputs",
    )
    tax_year = models.PositiveSmallIntegerField(default=current_tax_year)
    previous_employer_name = models.CharField(max_length=255)
    previous_employer_npwp = models.CharField(
        max_length=64,
        blank=True,
        verbose_name="Previous Employer NPWP/NIK",
    )
    previous_net_income = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    previous_tax_withheld = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    tax_certificate_no = models.CharField(max_length=128, blank=True)
    tax_certificate_date = models.DateField(blank=True, null=True)
    attachment_name = models.CharField(max_length=255, blank=True, editable=False)
    attachment_content_type = models.CharField(max_length=120, blank=True, editable=False)
    attachment_content = models.BinaryField(blank=True, null=True, editable=False)
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="confirmed_indonesia_previous_employer_tax_inputs",
        editable=False,
    )
    confirmed_at = models.DateTimeField(blank=True, null=True, editable=False)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="cancelled_indonesia_previous_employer_tax_inputs",
        editable=False,
    )
    cancelled_at = models.DateTimeField(blank=True, null=True, editable=False)

    class Meta:
        ordering = ["-tax_year", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["employee", "company", "tax_year"],
                condition=models.Q(status="confirmed"),
                name="gs_hr_id_unique_confirmed_previous_employer_tax",
            ),
            models.CheckConstraint(
                condition=models.Q(previous_net_income__gte=0),
                name="gs_hr_id_previous_income_nonnegative",
            ),
            models.CheckConstraint(
                condition=models.Q(previous_tax_withheld__gte=0),
                name="gs_hr_id_previous_tax_nonnegative",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.employee_id and self.company_id and self.employee.company_id != self.company_id:
            errors["company"] = "Company must match the employee company."
        if self.previous_net_income is not None and self.previous_net_income < 0:
            errors["previous_net_income"] = "Previous net income cannot be negative."
        if self.previous_tax_withheld is not None and self.previous_tax_withheld < 0:
            errors["previous_tax_withheld"] = "Previous tax withheld cannot be negative."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean(exclude={"attachment_content"})
        if self.pk:
            protected = (
                "employee_id", "company_id", "tax_year", "previous_employer_name",
                "previous_employer_npwp", "previous_net_income", "previous_tax_withheld",
                "tax_certificate_no", "tax_certificate_date", "attachment_name",
                "attachment_content_type", "attachment_content", "notes",
            )
            original = type(self).objects.filter(pk=self.pk).values("status", *protected).first()
            if original and original["status"] == self.Status.CONFIRMED:
                changed = any(original[field] != getattr(self, field) for field in protected)
                if changed:
                    raise ValidationError(
                        "A confirmed Previous Employer Income record cannot be edited. "
                        "Cancel it and create a revision."
                    )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status != self.Status.DRAFT:
            raise ValidationError("Previous Employer Income can only be deleted while it is Draft.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.employee} · {self.tax_year} · {self.previous_employer_name}"


class IndonesiaTaxBracket(TimeStampedModel):
    sequence = models.PositiveSmallIntegerField(unique=True)
    income_start = models.DecimalField(max_digits=18, decimal_places=2)
    income_end = models.DecimalField(max_digits=18, decimal_places=2, blank=True, null=True)
    tax_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    tax_penalty_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    active = models.BooleanField(default=True, editable=False)

    class Meta:
        ordering = ["sequence"]

    @property
    def bracket_number(self):
        return f"Bracket {self.sequence}"

    def clean(self):
        super().clean()
        errors = {}
        if self.income_start is not None and self.income_start < 0:
            errors["income_start"] = "Income Start cannot be less than zero."
        if self.income_end is not None and self.income_end <= self.income_start:
            errors["income_end"] = "Income End must be greater than Income Start."
        if self.tax_penalty_rate is not None and self.tax_rate is not None and self.tax_penalty_rate < self.tax_rate:
            errors["tax_penalty_rate"] = "Tax Penalty Rate cannot be lower than Tax Rate."
        if errors:
            raise ValidationError(errors)

    def delete(self, *args, **kwargs):
        raise ValidationError("Indonesia progressive tax brackets are governance master data and cannot be deleted.")

    def __str__(self):
        upper = self.income_end if self.income_end is not None else "Unlimited"
        return f"{self.income_start} – {upper}: {self.tax_rate}%"


class IndonesiaAnnualTaxSummary(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        CALCULATED = "calculated", "Calculated"
        FINALIZED = "finalized", "Finalized"

    employee = models.ForeignKey(
        Employee,
        on_delete=models.PROTECT,
        related_name="indonesia_annual_tax_summaries",
    )
    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="indonesia_annual_tax_summaries",
    )
    tax_year = models.PositiveSmallIntegerField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    source_payslips = models.ManyToManyField(Payslip, related_name="indonesia_annual_tax_summaries")
    previous_employer_input = models.ForeignKey(
        PreviousEmployerTaxInput,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="annual_tax_summaries",
    )
    current_employer_income = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    current_employer_tax_withheld = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    previous_employer_net_income = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    previous_employer_tax_withheld = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    total_income = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    total_tax_withheld = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    ptkp_status_snapshot = models.CharField(max_length=64, blank=True)
    ptkp_amount_snapshot = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    months_count = models.PositiveSmallIntegerField(default=12)
    gross_total = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    fiscal_deduction_total = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    occupational_expense_total = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    deductible_contribution_total = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    net_fiscal_income = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    pkp_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    final_tax_due = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    current_tax_paid_before_final = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    final_period_tax_correction = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    tax_overpayment = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    final_tax_reason = models.CharField(max_length=32, blank=True)
    computation_snapshot = models.JSONField(default=dict, blank=True)
    finalized_at = models.DateTimeField(blank=True, null=True, editable=False)

    class Meta:
        ordering = ["-tax_year", "employee__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["employee", "company", "tax_year"],
                name="gs_hr_id_unique_annual_tax_summary",
            )
        ]
        verbose_name = "Indonesia Annual Tax Summary"
        verbose_name_plural = "Indonesia Annual Tax Summaries"

    def save(self, *args, **kwargs):
        if self.pk:
            original = type(self).objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if original == self.Status.FINALIZED:
                raise ValidationError("A finalized Indonesia Annual Tax Summary is immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status != self.Status.DRAFT:
            raise ValidationError("Only a Draft Indonesia Annual Tax Summary can be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.employee} · {self.tax_year}"


class SPTDocumentSequence(TimeStampedModel):
    tax_year = models.PositiveSmallIntegerField(unique=True)
    next_value = models.PositiveBigIntegerField(default=1)

    class Meta:
        ordering = ["tax_year"]

    def __str__(self):
        return f"SPT {self.tax_year} · next {self.next_value}"


class GeneratedSPT(TimeStampedModel):
    spt_type = models.ForeignKey(
        TaxSPTType,
        on_delete=models.PROTECT,
        related_name="generated_documents",
    )
    employee = models.ForeignKey(
        Employee,
        on_delete=models.PROTECT,
        related_name="generated_indonesia_spt_documents",
    )
    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="generated_indonesia_spt_documents",
    )
    tax_year = models.PositiveSmallIntegerField()
    period_month = models.PositiveSmallIntegerField()
    document_number = models.CharField(max_length=32, unique=True)
    payslip = models.ForeignKey(
        Payslip,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="generated_indonesia_spt_documents",
    )
    annual_summary = models.ForeignKey(
        IndonesiaAnnualTaxSummary,
        on_delete=models.PROTECT,
        related_name="generated_spt_documents",
    )
    current_version = models.ForeignKey(
        "GeneratedSPTVersion",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="current_for_documents",
        editable=False,
    )
    generated_at = models.DateTimeField(blank=True, null=True, editable=False)
    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="generated_indonesia_spt_documents",
        editable=False,
    )

    class Meta:
        ordering = ["-tax_year", "-period_month", "-pk"]
        verbose_name = "Generated SPT"
        verbose_name_plural = "Generated SPT"
        constraints = [
            models.UniqueConstraint(
                fields=["spt_type", "employee", "tax_year", "period_month", "company"],
                name="gs_hr_id_unique_generated_spt_period",
            ),
            models.CheckConstraint(
                condition=models.Q(period_month__gte=1, period_month__lte=12),
                name="gs_hr_id_generated_spt_month_range",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.employee_id and self.company_id and self.employee.company_id != self.company_id:
            errors["company"] = "Company must match the employee company."
        if self.payslip_id and (
            self.payslip.employee_id != self.employee_id
            or self.payslip.company_id != self.company_id
        ):
            errors["payslip"] = "Source Payslip must belong to the selected employee and company."
        if self.annual_summary_id and (
            self.annual_summary.employee_id != self.employee_id
            or self.annual_summary.company_id != self.company_id
            or self.annual_summary.tax_year != self.tax_year
        ):
            errors["annual_summary"] = "Annual Summary must match the employee, company, and tax year."
        if not 1 <= self.period_month <= 12:
            errors["period_month"] = "Period Month must be between 1 and 12."
        if errors:
            raise ValidationError(errors)

    @property
    def pdf_filename(self):
        return self.current_version.pdf_filename if self.current_version_id else ""

    def __str__(self):
        return f"{self.document_number} · {self.employee}"


class GeneratedSPTVersion(TimeStampedModel):
    generated_spt = models.ForeignKey(
        GeneratedSPT,
        on_delete=models.PROTECT,
        related_name="versions",
    )
    version = models.PositiveIntegerField()
    pdf_filename = models.CharField(max_length=255)
    pdf_content = models.BinaryField(editable=False)
    pdf_size = models.PositiveBigIntegerField(editable=False)
    source_snapshot = models.JSONField(default=dict, editable=False)
    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="generated_indonesia_spt_versions",
        editable=False,
    )

    class Meta:
        ordering = ["generated_spt_id", "-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["generated_spt", "version"],
                name="gs_hr_id_unique_generated_spt_version",
            )
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Generated SPT versions are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Generated SPT versions are immutable.")

    def __str__(self):
        return f"{self.generated_spt.document_number} · v{self.version}"


class PesangonUpmkSetting(TimeStampedModel):
    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="pesangon_upmk_settings",
    )
    name = models.CharField(max_length=255, default="Pesangon & UPMK Settings")
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["company__name", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company"],
                condition=models.Q(active=True),
                name="gs_hr_id_unique_active_pesangon_setting",
            )
        ]

    def clean(self):
        super().clean()
        if self.active and self.company_id and type(self).objects.filter(
            company_id=self.company_id,
            active=True,
        ).exclude(pk=self.pk).exists():
            raise ValidationError({
                "company": "Only one active Pesangon & UPMK Setting is allowed per company."
            })

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Parent Pesangon & UPMK Settings cannot be deleted.")

    def __str__(self):
        return f"{self.name} · {self.company}"


class PesangonMultiplierLineBase(TimeStampedModel):
    years_of_service = models.DecimalField(max_digits=5, decimal_places=2)
    value = models.DecimalField(max_digits=5, decimal_places=2)
    sequence = models.PositiveIntegerField(default=10)
    class Meta:
        abstract = True

    def clean(self):
        super().clean()
        errors = {}
        if self.years_of_service is None:
            errors["years_of_service"] = "Years of Service is required."
        elif self.years_of_service < 0:
            errors["years_of_service"] = "Years of Service must be greater than or equal to 0."
        if self.value is None:
            errors["value"] = "Value is required."
        elif self.value <= 0:
            errors["value"] = "Value must be greater than 0."
        if self.pk and self.setting_id and self.setting.company_id:
            foreign_component = self.salary_components.exclude(
                company_id=self.setting.company_id,
            ).order_by("pk").first()
            if foreign_component is not None:
                errors["salary_components"] = "Salary components must belong to the setting company."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean(exclude={"salary_components"})
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.years_of_service} years: {self.value}x"


class PesangonSettingLine(PesangonMultiplierLineBase):
    setting = models.ForeignKey(
        PesangonUpmkSetting,
        on_delete=models.CASCADE,
        related_name="pesangon_lines",
    )
    salary_components = models.ManyToManyField(
        SalaryComponent,
        blank=True,
        related_name="pesangon_setting_lines",
    )

    class Meta:
        ordering = ["setting_id", "sequence", "years_of_service", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["setting", "years_of_service"],
                name="gs_hr_id_unique_pesangon_service_year",
            ),
            models.CheckConstraint(
                condition=models.Q(years_of_service__gte=0),
                name="gs_hr_id_pesangon_service_nonnegative",
            ),
            models.CheckConstraint(
                condition=models.Q(value__gt=0),
                name="gs_hr_id_pesangon_value_positive",
            ),
        ]


class UpmkSettingLine(PesangonMultiplierLineBase):
    setting = models.ForeignKey(
        PesangonUpmkSetting,
        on_delete=models.CASCADE,
        related_name="upmk_lines",
    )
    salary_components = models.ManyToManyField(
        SalaryComponent,
        blank=True,
        related_name="upmk_setting_lines",
    )

    class Meta:
        ordering = ["setting_id", "sequence", "years_of_service", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["setting", "years_of_service"],
                name="gs_hr_id_unique_upmk_service_year",
            ),
            models.CheckConstraint(
                condition=models.Q(years_of_service__gte=0),
                name="gs_hr_id_upmk_service_nonnegative",
            ),
            models.CheckConstraint(
                condition=models.Q(value__gt=0),
                name="gs_hr_id_upmk_value_positive",
            ),
        ]


class PesangonTaxBracket(TimeStampedModel):
    sequence = models.PositiveSmallIntegerField(unique=True)
    income_start = models.DecimalField(max_digits=18, decimal_places=2)
    income_end = models.DecimalField(max_digits=18, decimal_places=2, blank=True, null=True)
    is_unlimited = models.BooleanField(default=False)
    tax_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sequence", "income_start", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(income_start__gte=0),
                name="gs_hr_id_pesangon_tax_start_nonnegative",
            ),
            models.CheckConstraint(
                condition=models.Q(tax_rate__gte=0, tax_rate__lte=100),
                name="gs_hr_id_pesangon_tax_rate_range",
            ),
            models.UniqueConstraint(
                fields=["income_start"],
                condition=models.Q(active=True),
                name="gs_hr_id_unique_active_pesangon_tax_start",
            ),
            models.UniqueConstraint(
                fields=["is_unlimited"],
                condition=models.Q(active=True, is_unlimited=True),
                name="gs_hr_id_one_unlimited_pesangon_tax",
            ),
        ]

    @property
    def bracket_number(self):
        return f"Bracket {self.sequence}"

    def clean(self):
        super().clean()
        errors = {}
        if self.income_start is not None and self.income_start < 0:
            errors["income_start"] = "Income Start cannot be less than 0."
        if self.is_unlimited:
            if self.income_end is not None:
                errors["income_end"] = "Income End must be empty for an unlimited bracket."
        elif self.income_end is None:
            errors["income_end"] = "Income End is required when not unlimited."
        elif self.income_start is not None and self.income_end <= self.income_start:
            errors["income_end"] = "Income End must be greater than Income Start."
        if errors:
            raise ValidationError(errors)
        if not self.active or self.income_start is None:
            return
        candidates = type(self).objects.filter(active=True).exclude(pk=self.pk).order_by("income_start", "pk")
        for bracket in candidates.iterator(chunk_size=100):
            existing_end = None if bracket.is_unlimited else bracket.income_end
            if self.is_unlimited:
                overlaps = existing_end is None or self.income_start <= existing_end
            elif existing_end is None:
                overlaps = self.income_end >= bracket.income_start
            else:
                overlaps = self.income_start <= existing_end and self.income_end >= bracket.income_start
            if overlaps:
                raise ValidationError({"income_start": "Income range overlaps with an active bracket."})

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        upper = "Unlimited" if self.is_unlimited else self.income_end
        return f"{self.bracket_number}: {self.income_start} - {upper}"


class PesangonTerminationFactor(TimeStampedModel):
    class Reason(models.TextChoices):
        PHK = "phk", "PHK"
        RESIGN = "resign", "Resign"
        RETIREMENT = "pensiun", "Pensiun"
        DEATH = "meninggal", "Meninggal"
        PERMANENT_DISABILITY = "cacat_tetap", "Cacat Tetap"

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="pesangon_termination_factors",
    )
    reason = models.CharField(max_length=32, choices=Reason.choices)
    factor = models.DecimalField(max_digits=7, decimal_places=4, default=1)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["company_id", "reason"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "reason"],
                name="gs_hr_id_unique_pesangon_factor_reason",
            ),
            models.CheckConstraint(
                condition=models.Q(factor__gt=0),
                name="gs_hr_id_pesangon_factor_positive",
            ),
        ]

    def clean(self):
        super().clean()
        if self.factor is None or self.factor <= 0:
            raise ValidationError({"factor": "Factor must be greater than 0."})

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.get_reason_display()} ({self.factor}x)"


class PesangonDocumentSequence(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="pesangon_sequences")
    year = models.PositiveSmallIntegerField()
    next_value = models.PositiveBigIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["company", "year"],
                name="gs_hr_id_unique_pesangon_sequence_year",
            )
        ]


class PesangonPayslip(TimeStampedModel):
    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        CALCULATED = "calculated", "Calculated"
        FINALIZED = "finalized", "Finalized"
        DISBURSED = "disbursed", "Disbursed"
        CANCELLED = "cancelled", "Cancelled"

    number = models.CharField(max_length=64, unique=True, blank=True, editable=False)
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="pesangon_payslips")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="pesangon_payslips")
    contract = models.ForeignKey(
        "gsshop_hr.EmploymentContract",
        on_delete=models.PROTECT,
        related_name="pesangon_payslips",
    )
    period = models.ForeignKey(
        "gsshop_hr.PayrollPeriod",
        on_delete=models.PROTECT,
        related_name="pesangon_payslips",
        blank=True,
        null=True,
    )
    termination_date = models.DateField()
    termination_reason = models.CharField(
        max_length=32,
        choices=PesangonTerminationFactor.Reason.choices,
        default=PesangonTerminationFactor.Reason.PHK,
    )
    termination_factor = models.DecimalField(max_digits=7, decimal_places=4, default=1)
    currency = models.CharField(max_length=3, default="IDR")
    join_date = models.DateField(blank=True, null=True, editable=False)
    service_years = models.PositiveSmallIntegerField(default=0, editable=False)
    service_months = models.PositiveSmallIntegerField(default=0, editable=False)
    monthly_wage_base = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    document_multiplier = models.DecimalField(max_digits=9, decimal_places=4, default=1)
    document_upmk_multiplier = models.DecimalField(max_digits=9, decimal_places=4, default=1)
    override_service_years = models.PositiveSmallIntegerField(blank=True, null=True)
    override_wage_base = models.DecimalField(max_digits=18, decimal_places=2, blank=True, null=True)
    uph_manual_component = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    override_reason = models.TextField(blank=True)
    pesangon_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    upmk_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    gross_separation = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    pph21_final = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    net_payable = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    calculation_snapshot = models.JSONField(default=dict, blank=True, editable=False)
    calculation_revision = models.PositiveIntegerField(default=0, editable=False)
    preview_valid = models.BooleanField(default=False, editable=False)
    recalculate_required = models.BooleanField(default=False, editable=False)
    state = models.CharField(max_length=16, choices=State.choices, default=State.DRAFT)
    generated_payslip = models.OneToOneField(
        Payslip,
        on_delete=models.PROTECT,
        related_name="pesangon_source",
        blank=True,
        null=True,
        editable=False,
    )
    calculated_at = models.DateTimeField(blank=True, null=True, editable=False)
    finalized_at = models.DateTimeField(blank=True, null=True, editable=False)
    disbursed_at = models.DateTimeField(blank=True, null=True, editable=False)
    payment_reference = models.CharField(max_length=160, blank=True, editable=False)
    calculated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="calculated_pesangon_payslips",
        blank=True,
        null=True,
        editable=False,
    )
    finalized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="finalized_pesangon_payslips",
        blank=True,
        null=True,
        editable=False,
    )
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["employee"],
                condition=models.Q(state__in=["calculated", "finalized", "disbursed"]),
                name="gs_hr_id_one_active_pesangon_employee",
            ),
            models.CheckConstraint(
                condition=models.Q(termination_factor__gt=0),
                name="gs_hr_id_pesangon_doc_factor_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(document_multiplier__gt=0, document_upmk_multiplier__gt=0),
                name="gs_hr_id_pesangon_doc_multipliers_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(uph_manual_component__gte=0),
                name="gs_hr_id_pesangon_uph_nonnegative",
            ),
        ]

    INPUT_FIELDS = {
        "company_id", "employee_id", "contract_id", "period_id", "termination_date",
        "termination_reason", "termination_factor", "document_multiplier",
        "document_upmk_multiplier", "override_service_years", "override_wage_base",
        "uph_manual_component", "override_reason",
    }

    def clean(self):
        super().clean()
        errors = {}
        if self.employee_id and self.company_id and self.employee.company_id != self.company_id:
            errors["company"] = "Company must match the employee company."
        if self.contract_id:
            if self.contract.employee_id != self.employee_id:
                errors["contract"] = "Contract must belong to the selected employee."
            elif self.contract.company_id != self.company_id:
                errors["contract"] = "Contract must belong to the selected company."
        if self.period_id and self.period.company_id != self.company_id:
            errors["period"] = "Payslip Period must belong to the selected company."
        if self.termination_date and self.contract_id and self.termination_date < self.contract.start_date:
            errors["termination_date"] = "Termination Date cannot be before the contract start date."
        if self.termination_factor is None or self.termination_factor <= 0:
            errors["termination_factor"] = "Termination Factor must be greater than 0."
        if self.document_multiplier is None or self.document_multiplier <= 0:
            errors["document_multiplier"] = "Multiplier must be greater than 0."
        if self.document_upmk_multiplier is None or self.document_upmk_multiplier <= 0:
            errors["document_upmk_multiplier"] = "UPMK Multiplier must be greater than 0."
        if self.override_wage_base is not None and self.override_wage_base <= 0:
            errors["override_wage_base"] = "Override Wage Base must be greater than 0."
        has_override = (
            self.override_service_years is not None
            or self.override_wage_base is not None
            or self.uph_manual_component not in (None, 0)
        )
        if has_override and not (self.override_reason or "").strip():
            errors["override_reason"] = "Override Reason is required when a manual adjustment is used."
        if errors:
            raise ValidationError(errors)

    @transaction.atomic
    def save(self, *args, **kwargs):
        if not self.number and self.company_id and self.termination_date:
            locked_company = Company.objects.select_for_update().get(pk=self.company_id)
            sequence, _created = PesangonDocumentSequence.objects.select_for_update().get_or_create(
                company=locked_company,
                year=self.termination_date.year,
                defaults={"next_value": 1},
            )
            self.number = (
                f"PES/{locked_company.code}/{self.termination_date.year}/"
                f"{sequence.next_value:06d}"
            )
            sequence.next_value += 1
            sequence.save(update_fields=["next_value", "updated_at"])
        if self.pk:
            original = type(self).objects.filter(pk=self.pk).values("state", *self.INPUT_FIELDS).first()
            if original and original["state"] in {self.State.FINALIZED, self.State.DISBURSED} and not getattr(
                self, "_allow_locked_update", False
            ):
                changed = any(original[field] != getattr(self, field) for field in self.INPUT_FIELDS)
                if changed:
                    raise ValidationError("A finalized or disbursed Pesangon Payslip cannot be edited.")
            if original and any(original[field] != getattr(self, field) for field in self.INPUT_FIELDS):
                self.preview_valid = False
                self.recalculate_required = True
                if self.state == self.State.CALCULATED:
                    self.state = self.State.DRAFT
        self.currency = self.currency or (self.company.currency if self.company_id else "IDR")
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.state != self.State.DRAFT:
            raise ValidationError("A Pesangon Payslip can only be deleted while it is Draft.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.number} · {self.employee}"


class PesangonPayslipLine(TimeStampedModel):
    payslip = models.ForeignKey(PesangonPayslip, on_delete=models.CASCADE, related_name="lines")
    salary_component = models.ForeignKey(
        SalaryComponent,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="pesangon_payslip_lines",
    )
    sequence = models.PositiveIntegerField(default=10)
    revision = models.PositiveIntegerField(default=1)
    component_code = models.CharField(max_length=64)
    component_name = models.CharField(max_length=120)
    line_group = models.CharField(max_length=20, choices=PayslipLine.LineGroup.choices)
    base = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    multiplier = models.DecimalField(max_digits=9, decimal_places=4, default=1)
    gross_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    taxable = models.BooleanField(default=True)
    tax_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    net_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    calculation_trace = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["payslip_id", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["payslip", "revision", "component_code"],
                name="gs_hr_id_unique_pesangon_component",
            )
        ]

    def save(self, *args, **kwargs):
        if self.payslip_id and self.payslip.state in {
            PesangonPayslip.State.FINALIZED,
            PesangonPayslip.State.DISBURSED,
        }:
            raise ValidationError("Finalized Pesangon Payslip lines are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.payslip.state in {PesangonPayslip.State.FINALIZED, PesangonPayslip.State.DISBURSED}:
            raise ValidationError("Finalized Pesangon Payslip lines are immutable.")
        return super().delete(*args, **kwargs)


class PesangonTaxBracketLine(TimeStampedModel):
    payslip = models.ForeignKey(PesangonPayslip, on_delete=models.CASCADE, related_name="tax_bracket_lines")
    sequence = models.PositiveIntegerField(default=10)
    revision = models.PositiveIntegerField(default=1)
    name = models.CharField(max_length=64)
    income_start = models.DecimalField(max_digits=18, decimal_places=2)
    income_end = models.DecimalField(max_digits=18, decimal_places=2, blank=True, null=True)
    tax_rate = models.DecimalField(max_digits=5, decimal_places=2)
    gross_amount = models.DecimalField(max_digits=18, decimal_places=2)
    pph21_amount = models.DecimalField(max_digits=18, decimal_places=2)

    class Meta:
        ordering = ["payslip_id", "sequence", "pk"]


class PesangonCalculationVersion(TimeStampedModel):
    payslip = models.ForeignKey(PesangonPayslip, on_delete=models.PROTECT, related_name="calculation_versions")
    revision = models.PositiveIntegerField()
    snapshot = models.JSONField(default=dict, editable=False)
    calculated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="pesangon_calculation_versions",
    )

    class Meta:
        ordering = ["payslip_id", "-revision"]
        constraints = [
            models.UniqueConstraint(
                fields=["payslip", "revision"],
                name="gs_hr_id_unique_pesangon_calc_revision",
            )
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Pesangon calculation versions are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Pesangon calculation versions are immutable.")


class PesangonOverrideLog(TimeStampedModel):
    payslip = models.ForeignKey(PesangonPayslip, on_delete=models.PROTECT, related_name="override_logs")
    field_name = models.CharField(max_length=64)
    previous_value = models.CharField(max_length=255, blank=True)
    new_value = models.CharField(max_length=255, blank=True)
    reason = models.TextField()
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="pesangon_override_logs",
    )

    class Meta:
        ordering = ["-created_at", "-pk"]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Pesangon override logs are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Pesangon override logs are immutable.")
