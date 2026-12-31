import ast
from decimal import Decimal, ROUND_HALF_UP
from datetime import timedelta
import re
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.utils import timezone
from django.utils.text import slugify

from core.models import Company, Employee, TimeStampedModel


_SALARY_COMPONENT_REFERENCES = (
    ("gsshop_hr", "CompensationBenefitLine", "component_id"),
    ("gsshop_hr", "PayslipLine", "salary_component_id"),
    ("gs_hr_id", "PesangonPayslipLine", "salary_component_id"),
)

_SALARY_PACKAGE_REFERENCES = (
    ("gsshop_hr", "EmploymentContract", "salary_package_id"),
    ("gsshop_hr", "EmploymentContract", "pesangon_package_id"),
    ("gsshop_hr", "Payslip", "salary_package_id"),
)


def _reference_model_if_used(references, record_id):
    """Return the first transaction model that references one exact master row."""
    for app_label, model_name, field_name in references:
        try:
            model = apps.get_model(app_label, model_name)
        except LookupError:
            continue
        try:
            model._meta.get_field(field_name)
        except LookupError:
            if not field_name.endswith("_id"):
                continue
            try:
                model._meta.get_field(field_name[:-3])
            except LookupError:
                continue
        # scale-guard: allow SG001 — fixed references use one bounded exists query each.
        if model._base_manager.filter(**{field_name: record_id}).exists():
            return model
    return None


def current_year():
    return timezone.localdate().year


class ApprovalStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    SUBMITTED = "submitted", "Submitted"
    APPROVED = "approved", "Approved"
    REJECTED = "rejected", "Rejected"
    CANCELLED = "cancelled", "Cancelled"


class PayrollPaymentMethod(models.TextChoices):
    BANK = "bank", "Bank / Cash"
    PAYROLL = "payroll", "Payroll"


class PayrollSourceState(models.TextChoices):
    NONE = "none", "Not Scheduled"
    RESERVED = "reserved", "Reserved for Payroll"
    GENERATED = "generated", "Payslip Generated"
    SETTLED = "settled", "Settled through Payroll"
    CANCELLED = "cancelled", "Payroll Reservation Cancelled"


class LifecycleStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    SUBMITTED = "submitted", "Submitted"
    CONFIRM = "confirm", "On Going"
    OVERDUE = "overdue", "Overdue"
    COMPLETED = "completed", "Completed"
    CANCELLED = "cancel", "Cancelled"


class Department(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="departments")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    manager = models.ForeignKey(Employee, on_delete=models.SET_NULL, blank=True, null=True, related_name="managed_departments")
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_department_code_per_company")]

    def __str__(self):
        return f"{self.code} - {self.name}"


class EmploymentContract(TimeStampedModel):
    class ContractType(models.TextChoices):
        PERMANENT = "permanent", "Permanent"
        FIXED_TERM = "fixed_term", "Fixed Term"
        CONTRACTOR = "contractor", "Contractor"
        INTERN = "intern", "Intern"

    class Status(models.TextChoices):
        DRAFT = "draft", "New"
        SUBMITTED = "submitted", "Submitted for Approval"
        ACTIVE = "active", "Running"
        REJECTED = "rejected", "Rejected"
        CANCELLED = "cancelled", "Cancelled"
        EXPIRED = "expired", "Expired"
        TERMINATED = "terminated", "Terminated"

    class SchedulePay(models.TextChoices):
        MONTHLY = "monthly", "Monthly"
        QUARTERLY = "quarterly", "Quarterly"
        SEMI_ANNUALLY = "semi_annually", "Semi-Annually"
        ANNUALLY = "annually", "Annually"
        WEEKLY = "weekly", "Weekly"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="contracts")
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="employment_contracts")
    department = models.ForeignKey(
        "Department", on_delete=models.SET_NULL, blank=True, null=True, related_name="employment_contracts"
    )
    job_position = models.ForeignKey(
        "JobPosition", on_delete=models.SET_NULL, blank=True, null=True, related_name="employment_contracts"
    )
    branch = models.ForeignKey(
        "organization.Branch", on_delete=models.SET_NULL, blank=True, null=True, related_name="employment_contracts"
    )
    manager = models.ForeignKey(
        Employee, on_delete=models.SET_NULL, blank=True, null=True, related_name="managed_employment_contracts"
    )
    work_location = models.ForeignKey(
        "WorkLocation", on_delete=models.SET_NULL, blank=True, null=True, related_name="employment_contracts"
    )
    salary_package = models.ForeignKey(
        "SalaryPackage",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="contracts",
    )
    pesangon_package = models.ForeignKey(
        "SalaryPackage",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="pesangon_contracts",
    )
    letter_template = models.ForeignKey(
        "ContractLetterTemplate",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="contracts",
    )
    number = models.CharField(max_length=40, unique=True, blank=True)
    contract_type = models.CharField(max_length=20, choices=ContractType.choices)
    contract_type_record = models.ForeignKey(
        "ContractType", on_delete=models.PROTECT, blank=True, null=True, related_name="contracts"
    )
    start_date = models.DateField()
    end_date = models.DateField(blank=True, null=True)
    first_contract_date = models.DateField(blank=True, null=True, editable=False)
    currency = models.CharField(max_length=3, default="IDR")
    base_salary = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    daily_wage = models.DecimalField(max_digits=18, decimal_places=2, blank=True, null=True)
    hourly_wage = models.DecimalField(max_digits=18, decimal_places=2, blank=True, null=True)
    arrears_date = models.DateField("Rapel date", blank=True, null=True)
    promotion_date = models.DateField(blank=True, null=True)
    schedule_pay = models.CharField(max_length=20, choices=SchedulePay.choices, blank=True)
    previous_contract = models.ForeignKey(
        "self", on_delete=models.SET_NULL, blank=True, null=True, related_name="replacement_contracts"
    )
    career_transition_request = models.OneToOneField(
        "CareerTransitionRequest",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="replacement_contract",
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-start_date", "number"]
        indexes = [
            models.Index(fields=["company", "status", "end_date"], name="hr_contract_company_exp_idx"),
            models.Index(fields=["employee", "status", "start_date"], name="hr_contract_employee_idx"),
            models.Index(fields=["branch", "status", "start_date"], name="hr_contract_branch_idx"),
        ]

    def apply_employee_defaults(self):
        if not self.employee_id:
            return
        employee = self.employee
        self.company_id = employee.company_id
        self.department_id = self.department_id or employee.department_record_id
        self.job_position_id = self.job_position_id or employee.job_position_id
        self.branch_id = self.branch_id or employee.branch_id
        self.manager_id = self.manager_id or employee.supervisor_id
        self.work_location_id = self.work_location_id or employee.work_location_id
        self.currency = self.currency or employee.company.currency
        if not self.base_salary and employee.grade_id and employee.grade.maximum_salary is not None:
            self.base_salary = employee.grade.maximum_salary
        self.first_contract_date = self.start_date

    def clean(self):
        super().clean()
        errors = {}
        if self.end_date and self.start_date and self.end_date < self.start_date:
            errors["end_date"] = "End date must be on or after start date."
        if self.contract_type == self.ContractType.FIXED_TERM and not self.end_date:
            errors["end_date"] = "A fixed-term contract requires an end date."
        if self.base_salary is not None and self.base_salary < 0:
            errors["base_salary"] = "Base salary cannot be negative."
        if self.daily_wage is not None and self.daily_wage < 0:
            errors["daily_wage"] = "Daily wage cannot be negative."
        if self.hourly_wage is not None and self.hourly_wage < 0:
            errors["hourly_wage"] = "Hourly wage cannot be negative."
        if self.employee_id:
            employee_company_id = self.employee.company_id
            if self.company_id and self.company_id != employee_company_id:
                errors["company"] = "The contract company must match the employee company."
            for field_name, label in (
                ("department", "Department"),
                ("job_position", "Job position"),
                ("branch", "Branch"),
                ("manager", "Manager"),
                ("work_location", "Work location"),
            ):
                related_id = getattr(self, f"{field_name}_id")
                if related_id and getattr(self, field_name).company_id != employee_company_id:
                    errors[field_name] = f"{label} must belong to the employee company."
            if self.manager_id and self.manager_id == self.employee_id:
                errors["manager"] = "An employee cannot be their own contract manager."
            if self.job_position_id and self.department_id:
                position_department_id = self.job_position.department_id
                if position_department_id and position_department_id != self.department_id:
                    errors["job_position"] = "Job position must belong to the selected department."
            grade = self.employee.grade
            if grade:
                if grade.minimum_salary is not None and self.base_salary < grade.minimum_salary:
                    errors["base_salary"] = (
                        f"Wage cannot be lower than the Minimum Salary for employee grade "
                        f"{grade.name} ({grade.minimum_salary:,.2f})."
                    )
                if grade.maximum_salary is not None and self.base_salary > grade.maximum_salary:
                    errors["base_salary"] = (
                        f"Wage cannot exceed the Maximum Salary for employee grade "
                        f"{grade.name} ({grade.maximum_salary:,.2f})."
                    )
            if self.status != self.Status.EXPIRED:
                current_contracts = EmploymentContract.objects.filter(
                    employee_id=self.employee_id,
                    status__in=[self.Status.DRAFT, self.Status.SUBMITTED, self.Status.ACTIVE],
                ).exclude(pk=self.pk)
                if self.previous_contract_id:
                    current_contracts = current_contracts.exclude(pk=self.previous_contract_id)
                if current_contracts.exists():
                    errors["employee"] = "This employee already has an active contract."
        if self.salary_package_id and self.employee_id:
            if self.salary_package.company_id != self.employee.company_id:
                errors["salary_package"] = "The salary package must belong to the employee company."
            if not self.salary_package.active:
                errors["salary_package"] = "Select an active salary package."
        if self.pesangon_package_id and self.employee_id:
            if self.pesangon_package.company_id != self.employee.company_id:
                errors["pesangon_package"] = "The pesangon package must belong to the employee company."
            if not self.pesangon_package.active:
                errors["pesangon_package"] = "Select an active pesangon package."
        if self.contract_type_record_id and self.employee_id:
            if self.contract_type_record.company_id != self.employee.company_id:
                errors["contract_type_record"] = "The contract type must belong to the employee company."
            elif not self.contract_type_record.active:
                errors["contract_type_record"] = "Select an active contract type."
        if self.letter_template_id and self.employee_id:
            if self.letter_template.company_id != self.employee.company_id:
                errors["letter_template"] = "The letter template must belong to the employee company."
            if not self.letter_template.active:
                errors["letter_template"] = "Select an active contract letter template."
        if errors:
            raise ValidationError(errors)

    @property
    def reference(self):
        return f"Contract - {self.employee.name}" if self.employee_id else "Contract"

    @property
    def total_allowance(self):
        return self.allowance_lines.filter(active=True).aggregate(total=models.Sum("amount"))["total"] or Decimal("0.00")

    @property
    def overtime_hourly_rate(self):
        included = self.overtime_components.filter(
            active=True,
            status="included",
        ).aggregate(total=models.Sum("source_amount"))["total"] or Decimal("0.00")
        return (included / Decimal("173")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    @transaction.atomic
    def save(self, *args, **kwargs):
        # Backward-compatible constructor support: older payroll fixtures and
        # integrations passed the ContractType master into the legacy choice
        # field. Preserve the master relation and store its stable code.
        if hasattr(self.contract_type, "code"):
            contract_type_record = self.contract_type
            self.contract_type_record = contract_type_record
            valid_codes = {code for code, _label in self.ContractType.choices}
            self.contract_type = (
                contract_type_record.code
                if contract_type_record.code in valid_codes
                else self.ContractType.CONTRACTOR
            )
        self.apply_employee_defaults()
        if not self.number:
            from .contracts import allocate_contract_number

            self.number = allocate_contract_number(self.company_id)
        super().save(*args, **kwargs)
        if self.branch_id and self.employee_id:
            Employee.objects.filter(pk=self.employee_id).exclude(branch_id=self.branch_id).update(branch_id=self.branch_id)

    def delete(self, *args, **kwargs):
        if self.status != self.Status.DRAFT:
            raise ValidationError("Only a New contract can be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return self.number


class EmploymentContractSequence(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="employment_contract_sequences")
    year = models.PositiveIntegerField()
    next_number = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["company__code", "year"]
        constraints = [
            models.UniqueConstraint(fields=["company", "year"], name="unique_employment_contract_sequence")
        ]

    def __str__(self):
        return f"{self.company.code}/{self.year} → {self.next_number}"


class LeaveRequest(TimeStampedModel):
    class Portion(models.TextChoices):
        FULL = "full", "Full day"
        HALF = "half", "Half day"
        HOURS = "hours", "Hourly"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        SUBMITTED = "submitted", "Submitted"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        CANCELLED = "cancelled", "Cancelled"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="leave_requests")
    leave_type = models.CharField(max_length=60, default="Annual Leave")
    leave_type_record = models.ForeignKey(
        "LeaveType", on_delete=models.PROTECT, blank=True, null=True, related_name="requests"
    )
    start_date = models.DateField()
    end_date = models.DateField()
    portion = models.CharField(max_length=8, choices=Portion.choices, default=Portion.FULL)
    urgent_leave = models.BooleanField(default=False)
    hour_from = models.DecimalField(max_digits=4, decimal_places=2, blank=True, null=True)
    hour_to = models.DecimalField(max_digits=4, decimal_places=2, blank=True, null=True)
    reservation_cycle = models.PositiveIntegerField(default=0, editable=False)
    days = models.DecimalField(max_digits=6, decimal_places=2, default=0, editable=False)
    reason = models.TextField(blank=True)
    attachment_name = models.CharField(max_length=255, blank=True)
    attachment_content_type = models.CharField(max_length=120, blank=True)
    attachment_content = models.BinaryField(blank=True, null=True, editable=False)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    approver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="leave_approvals")

    class Meta:
        ordering = ["-start_date", "employee__name"]
        indexes = [models.Index(fields=["employee", "status", "start_date", "end_date"], name="hr_leave_overlap_idx")]

    def clean(self):
        super().clean()
        errors = {}
        if self.start_date and self.end_date and self.end_date < self.start_date:
            errors["end_date"] = "End date must be on or after start date."
        if self.portion == self.Portion.HALF and self.start_date and self.end_date != self.start_date:
            errors["portion"] = "A half-day request must cover one date."
        if self.portion == self.Portion.HOURS:
            if self.start_date and self.end_date != self.start_date:
                errors["portion"] = "An hourly leave request must cover one date."
            if self.hour_from is None or self.hour_to is None:
                errors["hour_from"] = "Start and end times are required for hourly leave."
            elif self.hour_from < 0 or self.hour_from >= 24 or self.hour_to <= 0 or self.hour_to > 24 or self.hour_to <= self.hour_from:
                errors["hour_to"] = "Enter a valid hourly leave range within one day."
            if (
                self.leave_type_record_id
                and not self.urgent_leave
                and not self.leave_type_record.allow_hourly_leave
            ):
                errors["portion"] = "Hourly leave is not enabled for this leave type."
        if self.employee_id and self.leave_type_record_id:
            if self.employee.company_id != self.leave_type_record.company_id:
                errors["leave_type_record"] = "Leave type must belong to the employee company."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.employee} · {self.leave_type}"


class OvertimeRequest(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        WAITING_APPROVAL = "waiting_approval", "Waiting Approval"
        APPROVED = "approved", "Approved"
        ACTUAL_RECORDED = "actual_recorded", "Recompute Overtime"
        DONE = "done", "Done"
        REJECTED = "rejected", "Rejected"
        CANCELLED = "cancelled", "Cancelled"

    class OvertimeType(models.TextChoices):
        PLANNED = "planned", "Planned (With Request)"
        DIRECT = "direct", "Direct (Without Planned)"

    class AppliedTo(models.TextChoices):
        PAYSLIP = "payslip", "Payslip"
        EXTRA_LEAVE = "extra_leave", "Extra Leave"

    reference = models.CharField(max_length=64, default="New", db_index=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT, db_index=True)
    overtime_type = models.CharField(
        max_length=20,
        choices=OvertimeType.choices,
        default=OvertimeType.PLANNED,
        db_index=True,
    )
    applied_to = models.CharField(max_length=20, choices=AppliedTo.choices, default=AppliedTo.PAYSLIP)
    extra_leave_type = models.ForeignKey(
        "LeaveType",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="overtime_conversion_requests",
    )
    extra_leave_tier_snapshot = models.JSONField(default=list, blank=True)
    combine_split_overtime_periods = models.BooleanField(default=False)
    actual_recompute_needed = models.BooleanField(default=False, db_index=True)

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="overtime_requests",
        blank=True,
        null=True,
    )
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="overtime_requests")
    employees = models.ManyToManyField(Employee, related_name="managed_overtime_requests", blank=True)
    request_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="overtime_requests_made",
    )
    approver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="overtime_approvals",
    )

    date_from = models.DateField(blank=True, null=True, db_index=True)
    date_to = models.DateField(blank=True, null=True)
    planned_start = models.DecimalField(max_digits=6, decimal_places=2, blank=True, null=True)
    planned_end = models.DecimalField(max_digits=6, decimal_places=2, blank=True, null=True)
    planned_hours = models.DecimalField(max_digits=8, decimal_places=2, default=0, editable=False)
    reason = models.TextField(blank=True)

    actual_date_from = models.DateField(blank=True, null=True)
    actual_date_to = models.DateField(blank=True, null=True)
    actual_start = models.DecimalField(max_digits=6, decimal_places=2, blank=True, null=True)
    actual_end = models.DecimalField(max_digits=6, decimal_places=2, blank=True, null=True)
    actual_hours = models.DecimalField(max_digits=8, decimal_places=2, default=0, editable=False)
    actual_reason = models.TextField(blank=True)

    overtime_rule = models.ForeignKey(
        "OvertimeRule",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="overtime_requests",
    )
    overtime_rule_policy_snapshot = models.JSONField(default=dict, blank=True)
    total_coefficient_hours = models.DecimalField(max_digits=12, decimal_places=4, default=0)
    total_overtime_fee = models.DecimalField(max_digits=18, decimal_places=2, default=0)

    # Retained as hidden migration aliases for pre-parity records and integrations.
    overtime_date = models.DateField(default=timezone.localdate, editable=False)
    hours = models.DecimalField(max_digits=8, decimal_places=2, default=0, editable=False)

    class Meta:
        ordering = ["-pk"]
        indexes = [
            models.Index(fields=["company", "status", "-id"], name="hr_ot_company_status_idx"),
            models.Index(fields=["employee", "date_from", "status"], name="hr_ot_employee_date_idx"),
        ]

    @staticmethod
    def _duration(start, end):
        if start is None or end is None or end <= start:
            return Decimal("0")
        return Decimal(end) - Decimal(start)

    def clean(self):
        super().clean()
        errors = {}
        if self.employee_id:
            employee_company_id = self.employee.company_id
            if self.company_id and self.company_id != employee_company_id:
                errors["employee"] = "Every overtime employee must belong to the request company."
            elif not self.company_id:
                self.company_id = employee_company_id
        if self.overtime_rule_id and self.company_id and self.overtime_rule.company_id != self.company_id:
            errors["overtime_rule"] = "The schedule Overtime Rule must belong to the same company as the request."
        for start_name, end_name, message in (
            ("date_from", "date_to", "Date To must be on or after Date From."),
            ("actual_date_from", "actual_date_to", "Actual Date To must be on or after Actual Date From."),
        ):
            start, end = getattr(self, start_name), getattr(self, end_name)
            if start and end and end < start:
                errors[end_name] = message
        for field_name in ("planned_start", "actual_start"):
            value = getattr(self, field_name)
            if value is not None and not Decimal("0") <= value < Decimal("24"):
                errors[field_name] = "Start time must be between 0:00 and 23:59."
        for field_name in ("planned_end", "actual_end"):
            value = getattr(self, field_name)
            if value is not None and not Decimal("0") <= value <= Decimal("24"):
                errors[field_name] = "End time must be between 0:00 and 24:00."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.date_from and not self.date_to:
            self.date_to = self.date_from
        if self.actual_date_from and not self.actual_date_to:
            self.actual_date_to = self.actual_date_from
        if not self.company_id and self.employee_id:
            self.company_id = self.employee.company_id
        # Header totals are aggregates of all employees/periods after creation.
        # Do not overwrite service-computed totals when a workflow update saves.
        if self._state.adding:
            self.planned_hours = self._duration(self.planned_start, self.planned_end)
            self.actual_hours = self._duration(self.actual_start, self.actual_end)
        self.overtime_date = self.actual_date_from or self.date_from or self.overtime_date
        if self._state.adding:
            self.hours = self.actual_hours or self.planned_hours
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status != self.Status.DRAFT:
            raise ValidationError("Cannot delete an Overtime that is not in Draft status.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return self.reference or "New Overtime"

    @property
    def department(self):
        return self.employee.department if self.employee_id else ""


class OvertimeRequestSequence(TimeStampedModel):
    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name="overtime_request_sequence")
    next_number = models.PositiveBigIntegerField(default=1)

    def __str__(self):
        return f"{self.company.code} OT → {self.next_number}"


class OvertimeRequestLine(TimeStampedModel):
    class DayType(models.TextChoices):
        WORKDAY = "workday", "Workday"
        REST_DAY = "rest_day", "Rest Day"
        REST_DAY_5 = "rest_day_5_working", "Rest Day (5 Days working)"
        REST_DAY_6 = "rest_day_6_working", "Rest Day (6 Days working)"
        PUBLIC_HOLIDAY = "public_holiday", "Public Holiday"

    request = models.ForeignKey(OvertimeRequest, on_delete=models.CASCADE, related_name="lines")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="overtime_request_lines")
    date = models.DateField(db_index=True)
    day_type = models.CharField(
        max_length=24,
        choices=DayType.choices,
        default=DayType.WORKDAY,
    )
    planned_start = models.DecimalField(max_digits=6, decimal_places=2, blank=True, null=True)
    planned_end = models.DecimalField(max_digits=6, decimal_places=2, blank=True, null=True)
    planned_hours = models.DecimalField(max_digits=8, decimal_places=2, default=0, editable=False)
    overtime_reason = models.TextField(blank=True)
    actual_start = models.DecimalField(max_digits=6, decimal_places=2, blank=True, null=True)
    actual_end = models.DecimalField(max_digits=6, decimal_places=2, blank=True, null=True)
    break_time = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    actual_hours = models.DecimalField(max_digits=8, decimal_places=2, default=0, editable=False)
    coefficient_hours = models.DecimalField(max_digits=12, decimal_places=4, default=0)
    overtime_fee = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    meal_allowance = models.DecimalField(max_digits=18, decimal_places=2, default=0)

    class Meta:
        ordering = ["employee_id", "date", "actual_start", "pk"]
        indexes = [
            models.Index(fields=["employee", "date"], name="hr_ot_line_employee_date_idx"),
            models.Index(fields=["request", "employee", "date"], name="hr_ot_line_scope_idx"),
        ]

    @staticmethod
    def _duration(start, end, break_time=0):
        if start is None or end is None or end <= start:
            return Decimal("0")
        return max(Decimal(end) - Decimal(start) - Decimal(break_time or 0), Decimal("0"))

    def clean(self):
        super().clean()
        errors = {}
        if self.request_id and self.employee_id:
            if self.request.company_id and self.employee.company_id != self.request.company_id:
                errors["employee"] = "Overtime period employee must belong to the request company."
            if self.request.pk and not self.request.employees.filter(pk=self.employee_id).exists():
                errors["employee"] = "Overtime period employee must belong to the request selection."
        if self.break_time is not None and self.break_time < 0:
            errors["break_time"] = "Recorded Break must be greater than or equal to 0."
        gross = self._duration(self.actual_start, self.actual_end)
        if self.break_time and self.break_time > gross:
            errors["break_time"] = "Recorded Break cannot exceed the gross actual overtime duration."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.planned_hours = self._duration(self.planned_start, self.planned_end)
        self.actual_hours = self._duration(self.actual_start, self.actual_end, self.break_time)
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.request.status != OvertimeRequest.Status.DRAFT:
            raise ValidationError("Confirmed Overtime lines cannot be deleted.")
        if self.request.lines.exclude(pk=self.pk).count() == 0:
            raise ValidationError("At least one overtime period is required.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.request} · {self.employee} · {self.date}"


class OvertimeAttendanceSnapshot(TimeStampedModel):
    request = models.ForeignKey(OvertimeRequest, on_delete=models.CASCADE, related_name="attendance_snapshots")
    line = models.ForeignKey(OvertimeRequestLine, on_delete=models.CASCADE, related_name="attendance_snapshots")
    employee = models.ForeignKey(Employee, on_delete=models.SET_NULL, blank=True, null=True)
    check_in = models.DateTimeField(blank=True, null=True)
    check_out = models.DateTimeField(blank=True, null=True)
    worked_hours = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    attendance_status = models.CharField(max_length=20, blank=True)

    class Meta:
        ordering = ["check_in", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["request", "line"], name="hr_ot_unique_attendance_snapshot"),
        ]

    def clean(self):
        super().clean()
        if self.line_id and self.request_id and self.line.request_id != self.request_id:
            raise ValidationError({"line": "Overtime attendance snapshots must use a line from the same request."})
        if self.line_id and self.employee_id and self.line.employee_id != self.employee_id:
            raise ValidationError({"employee": "Overtime attendance snapshots must use the Overtime Line employee."})


class OvertimeExtraLeaveTier(TimeStampedModel):
    leave_type = models.ForeignKey("LeaveType", on_delete=models.CASCADE, related_name="overtime_extra_leave_tiers")
    min_ot_hours = models.DecimalField(max_digits=8, decimal_places=2)
    leave_days_earned = models.DecimalField(max_digits=8, decimal_places=2)

    class Meta:
        ordering = ["min_ot_hours", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["leave_type", "min_ot_hours"], name="hr_ot_leave_unique_threshold"),
            models.CheckConstraint(condition=models.Q(min_ot_hours__gt=0), name="hr_ot_leave_threshold_positive"),
            models.CheckConstraint(condition=models.Q(leave_days_earned__gt=0), name="hr_ot_leave_days_positive"),
        ]


class OvertimeLeaveEntitlement(TimeStampedModel):
    request = models.ForeignKey(OvertimeRequest, on_delete=models.PROTECT, related_name="leave_entitlements")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="overtime_leave_entitlements")
    leave_type = models.ForeignKey("LeaveType", on_delete=models.PROTECT, related_name="overtime_entitlements")
    allocation = models.ForeignKey(
        "LeaveAllocation",
        on_delete=models.PROTECT,
        related_name="overtime_entitlements",
    )
    days = models.DecimalField(max_digits=8, decimal_places=2)
    posted_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["request", "employee"], name="hr_ot_unique_leave_entitlement"),
        ]


class Payslip(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        GENERATED = "generated", "Generated"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        FINALIZED = "finalized", "Finalized"
        DISBURSED = "disbursed", "Disbursed"
        CONFIRMED = "confirmed", "Confirmed"
        PAID = "paid", "Paid"
        CANCELLED = "cancelled", "Cancelled"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="payslips")
    contract = models.ForeignKey(
        EmploymentContract,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="payslips",
        help_text="The effective employment contract used for this payslip.",
    )
    payroll_run = models.ForeignKey(
        "PayrollRun", on_delete=models.PROTECT, blank=True, null=True, related_name="generated_payslips"
    )
    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="employee_payslips",
        editable=False,
    )
    department = models.ForeignKey(
        "Department",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="employee_payslips",
        editable=False,
    )
    job_position = models.ForeignKey(
        "JobPosition",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="employee_payslips",
        editable=False,
    )
    payslip_type = models.ForeignKey(
        "SalaryPayslipType",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="payslips",
    )
    period = models.ForeignKey(
        "PayrollPeriod",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="payslips",
    )
    compensation = models.ForeignKey(
        "CompensationBenefit",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="payslips",
    )
    salary_package = models.ForeignKey(
        "SalaryPackage",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="payslips",
    )
    number = models.CharField(max_length=40, unique=True)
    period_start = models.DateField()
    period_end = models.DateField()
    payment_date = models.DateField(blank=True, null=True)
    currency = models.CharField(max_length=3, default="IDR")
    currency_snapshot = models.JSONField(default=dict, blank=True, editable=False)
    final_run = models.BooleanField(default=False)
    is_flexible = models.BooleanField(default=False)
    is_final_computation = models.BooleanField(default=False)
    flexible_gross_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    payslip_references = models.ManyToManyField(
        "self",
        symmetrical=False,
        blank=True,
        related_name="referenced_by_payslips",
    )
    basic_salary = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    allowances = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    deductions = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    employer_contributions = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    net_salary = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    locked = models.BooleanField(default=False, editable=False)
    generated_at = models.DateTimeField(blank=True, null=True, editable=False)
    approved_at = models.DateTimeField(blank=True, null=True, editable=False)
    finalized_at = models.DateTimeField(blank=True, null=True, editable=False)
    disbursed_at = models.DateTimeField(blank=True, null=True, editable=False)
    calculation_trace = models.JSONField(default=dict, blank=True, editable=False)
    email_sent = models.BooleanField(default=False, editable=False)
    email_sent_at = models.DateTimeField(blank=True, null=True, editable=False)
    email_sent_to = models.EmailField(blank=True, editable=False)
    email_delivery_status = models.CharField(
        max_length=12,
        choices=[
            ("not_sent", "Not Sent"),
            ("sending", "Sending"),
            ("sent", "Sent"),
            ("failed", "Failed"),
        ],
        default="not_sent",
        editable=False,
    )
    email_delivery_error = models.TextField(blank=True, editable=False)
    email_pdf_password = models.CharField(max_length=80, blank=True, editable=False)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)

    class Meta:
        ordering = ["-period_end", "employee__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["payroll_run", "employee"],
                condition=models.Q(payroll_run__isnull=False),
                name="unique_generated_payslip_employee_run",
            )
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.period_start and self.period_end and self.period_end < self.period_start:
            errors["period_end"] = "Period end must be on or after period start."
        if self.contract_id and self.employee_id:
            if self.contract.employee_id != self.employee_id:
                errors["contract"] = "The selected contract must belong to the selected employee."
            elif self.period_start and self.period_end and (
                self.contract.start_date > self.period_end
                or (self.contract.end_date and self.contract.end_date < self.period_start)
            ):
                errors["contract"] = "The payslip period must overlap the selected contract period."
        if self.payroll_run_id and self.employee_id:
            period = self.payroll_run.period
            if self.payroll_run.company_id != self.employee.company_id:
                errors["payroll_run"] = "The payroll run must belong to the employee company."
            elif self.period_start and self.period_end and (
                self.period_start < period.date_start or self.period_end > period.date_end
            ):
                errors["payroll_run"] = "The payslip period must be inside the payroll run period."
        if self.contract_id and self.payroll_run_id and self.contract.employee.company_id != self.payroll_run.company_id:
            errors["payroll_run"] = "The payroll run must belong to the contract company."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.net_salary = self.basic_salary + self.allowances - self.deductions
        if self.employee_id:
            self.company_id = self.employee.company_id
            self.department_id = self.department_id or self.employee.department_record_id
            self.job_position_id = self.job_position_id or self.employee.job_position_id
            self.currency = self.currency or self.employee.company.currency
        if self.payroll_run_id:
            self.period_id = self.period_id or self.payroll_run.period_id
            self.payslip_type_id = self.payslip_type_id or self.payroll_run.payslip_type_id
            self.payment_date = self.payment_date or self.payroll_run.payment_date
        if not self.currency_snapshot:
            self.currency_snapshot = {"code": self.currency, "decimal_places": 2}
        super().save(*args, **kwargs)

    def __str__(self):
        return self.number


class PayslipLine(TimeStampedModel):
    class LineGroup(models.TextChoices):
        EARNING = "earning", "Earning"
        DEDUCTION = "deduction", "Deduction"
        CONTRIBUTION = "contribution", "Employer Contribution"
        TAX = "tax", "Tax"
        TAKE_HOME_PAY = "take_home_pay", "Take Home Pay"

    payslip = models.ForeignKey(Payslip, on_delete=models.PROTECT, related_name="lines")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="payslip_lines")
    salary_component = models.ForeignKey(
        "SalaryComponent",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="payslip_lines",
    )
    sequence = models.PositiveIntegerField(default=10)
    component_code = models.CharField(max_length=64)
    name = models.CharField(max_length=120)
    line_group = models.CharField(max_length=20, choices=LineGroup.choices)
    component_category = models.CharField(max_length=20, blank=True)
    payslip_category = models.CharField(max_length=20, blank=True)
    contribution_category = models.CharField(max_length=20, blank=True)
    show_on_printout = models.BooleanField(default=True)
    is_employer_borne = models.BooleanField(default=False)
    source_model = models.CharField(max_length=80, blank=True)
    source_id = models.PositiveBigIntegerField(blank=True, null=True)
    quantity = models.DecimalField(max_digits=18, decimal_places=4, default=1)
    rate = models.DecimalField(max_digits=18, decimal_places=6, default=1)
    amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    currency = models.CharField(max_length=3, default="IDR")
    warning_message = models.TextField(blank=True)
    calculation_trace = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["payslip_id", "sequence", "pk"]
        indexes = [
            models.Index(fields=["payslip", "sequence", "id"], name="hr_payslip_line_order_idx"),
            models.Index(fields=["employee", "component_code"], name="hr_payslip_line_emp_code_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["payslip", "component_code", "source_model", "source_id"],
                name="unique_payslip_component_source",
            )
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.payslip_id and self.employee_id != self.payslip.employee_id:
            errors["employee"] = "Payslip line employee must match its payslip."
        if self.salary_component_id and self.salary_component.company_id != self.payslip.company_id:
            errors["salary_component"] = "Salary component must belong to the payslip company."
        if self.payslip_id and self.currency != self.payslip.currency:
            errors["currency"] = "Payslip line currency must match its payslip."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.payslip_id:
            if self.payslip.locked:
                raise ValidationError("Finalized payslip lines are immutable.")
            self.employee_id = self.payslip.employee_id
            self.currency = self.payslip.currency
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.payslip.locked:
            raise ValidationError("Finalized payslip lines are immutable.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.payslip} · {self.component_code}"


class PayslipVariableLine(TimeStampedModel):
    payslip = models.ForeignKey(Payslip, on_delete=models.PROTECT, related_name="variable_lines")
    variable = models.ForeignKey(
        "PayrollVariable",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="payslip_lines",
    )
    sequence = models.PositiveIntegerField(default=10)
    code = models.CharField(max_length=64)
    name = models.CharField(max_length=120)
    variable_kind = models.CharField(max_length=20, blank=True)
    source_type = models.CharField(max_length=20, blank=True)
    unit = models.CharField(max_length=20, blank=True)
    value = models.DecimalField(max_digits=18, decimal_places=6, default=0)
    hours = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    visible_in_payslip = models.BooleanField(default=True)
    status = models.CharField(max_length=20, default="snapshotted")
    calculation_trace = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["payslip_id", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["payslip", "code"], name="unique_payslip_variable_code")
        ]

    def save(self, *args, **kwargs):
        if self.payslip_id and self.payslip.locked:
            raise ValidationError("Finalized payslip variable snapshots are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.payslip.locked:
            raise ValidationError("Finalized payslip variable snapshots are immutable.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.payslip} · {self.code}"


class PayslipLocationSummary(TimeStampedModel):
    class CalculationMode(models.TextChoices):
        DISTINCT_DATE = "distinct_date", "Distinct Working Date"
        ATTENDANCE_RECORD = "attendance_record", "Attendance Record"

    class ExceptionType(models.TextChoices):
        NONE = "", "None"
        NO_LOCATION = "no_location", "No Location"
        INVALID_LOCATION = "invalid_location", "Invalid Location"

    payslip = models.ForeignKey(Payslip, on_delete=models.PROTECT, related_name="location_summaries")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="payslip_location_summaries")
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="payslip_location_summaries")
    work_location = models.ForeignKey(
        "WorkLocation",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="payslip_summaries",
    )
    sequence = models.PositiveIntegerField(default=10)
    location_code = models.CharField(max_length=64)
    location_name = models.CharField(max_length=255)
    number_of_days = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    calculation_mode = models.CharField(
        max_length=24,
        choices=CalculationMode.choices,
        default=CalculationMode.DISTINCT_DATE,
    )
    source_attendances = models.ManyToManyField(
        "core.Attendance",
        blank=True,
        related_name="payslip_location_summaries",
    )
    exception_count = models.PositiveIntegerField(default=0)
    exception_type = models.CharField(max_length=24, choices=ExceptionType.choices, blank=True)

    class Meta:
        ordering = ["payslip_id", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["payslip", "location_code"],
                name="unique_payslip_location_code",
            )
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.payslip_id:
            if self.employee_id != self.payslip.employee_id:
                errors["employee"] = "Location summary employee must match the payslip employee."
            if self.company_id != self.payslip.company_id:
                errors["company"] = "Location summary company must match the payslip company."
        if self.work_location_id and self.work_location.company_id != self.company_id:
            errors["work_location"] = "Work Location must belong to the summary company."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.payslip_id and self.payslip.locked:
            raise ValidationError("Finalized payslip location summaries are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.payslip.locked:
            raise ValidationError("Finalized payslip location summaries are immutable.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.payslip} · {self.location_name}"


class BonusPayslip(TimeStampedModel):
    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        COMPUTED = "computed", "Computed"

    class Mode(models.TextChoices):
        BASIC = "basic", "Basic"
        ADVANCE = "advance", "Advance"

    class WageBasis(models.TextChoices):
        AVERAGE = "average", "Average Basic Salary"
        CURRENT = "current", "Current Basic Salary"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="bonus_payslips")
    reference = models.CharField(max_length=64)
    name = models.CharField(max_length=256)
    currency = models.CharField(max_length=3, default="IDR")
    cycle_start = models.DateField()
    cycle_end = models.DateField()
    payment_date = models.DateField()
    mode = models.CharField(max_length=20, choices=Mode.choices, default=Mode.BASIC)
    minimum_service_months = models.PositiveIntegerField(default=0)
    eligibility_cutoff = models.DateField(default=timezone.localdate)
    wage_basis = models.CharField(max_length=20, choices=WageBasis.choices, default=WageBasis.AVERAGE)
    reference_months = models.PositiveSmallIntegerField(
        default=6,
        validators=[MinValueValidator(1), MaxValueValidator(24)],
    )
    multiplier = models.DecimalField(max_digits=9, decimal_places=4, default=1)
    state = models.CharField(max_length=20, choices=State.choices, default=State.DRAFT)
    revision = models.PositiveIntegerField(default=0)
    employees = models.ManyToManyField(Employee, blank=True, related_name="bonus_payslips")
    computed_on = models.DateTimeField(blank=True, null=True, editable=False)
    computed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        editable=False,
        related_name="computed_bonus_payslips",
    )
    computed_total = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)

    class Meta:
        ordering = ["-cycle_start", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["company", "reference"], name="unique_bonus_payslip_reference"),
            models.CheckConstraint(
                condition=models.Q(cycle_end__gte=models.F("cycle_start")),
                name="bonus_payslip_cycle_dates_valid",
            ),
            models.CheckConstraint(condition=models.Q(multiplier__gte=0), name="bonus_payslip_multiplier_nonnegative"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.cycle_start and self.cycle_end and self.cycle_end < self.cycle_start:
            errors["cycle_end"] = "Cycle end must be on or after cycle start."
        if self.multiplier is not None and self.multiplier < 0:
            errors["multiplier"] = "Multiplier cannot be negative."
        if self.wage_basis == self.WageBasis.AVERAGE and self.reference_months not in range(1, 25):
            errors["reference_months"] = "Reference months must be between 1 and 24."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.reference = (self.reference or "").strip().upper()
        if not self.name:
            self.name = self.reference
        if self.company_id:
            self.currency = self.currency or self.company.currency
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.reference} - {self.name}"


class BonusPayslipLine(TimeStampedModel):
    class Eligibility(models.TextChoices):
        ELIGIBLE = "eligible", "Eligible"
        INELIGIBLE = "ineligible", "Ineligible"
        ZERO_AMOUNT = "zero_amount", "Zero Amount"

    class SendStatus(models.TextChoices):
        NOT_SENT = "not_sent", "Not Sent"
        QUEUED = "queued", "Queued"
        SENDING = "sending", "Sending"
        SENT = "sent", "Sent"
        SKIPPED = "skipped", "Skipped"
        FAILED = "failed", "Failed"

    bonus_payslip = models.ForeignKey(BonusPayslip, on_delete=models.PROTECT, related_name="lines")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="bonus_payslip_lines")
    employee_name_snapshot = models.CharField(max_length=256)
    employee_id_snapshot = models.CharField(max_length=64)
    department = models.ForeignKey(
        "Department", on_delete=models.SET_NULL, blank=True, null=True, related_name="bonus_payslip_lines"
    )
    job_position = models.ForeignKey(
        "JobPosition", on_delete=models.SET_NULL, blank=True, null=True, related_name="bonus_payslip_lines"
    )
    joining_date_snapshot = models.DateField(blank=True, null=True)
    eligibility_result = models.CharField(
        max_length=20,
        choices=Eligibility.choices,
        default=Eligibility.ELIGIBLE,
    )
    eligibility_reason = models.TextField(blank=True)
    wage_basis = models.CharField(max_length=20, choices=BonusPayslip.WageBasis.choices)
    basis_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    basis_contract = models.ForeignKey(
        EmploymentContract,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="bonus_payslip_basis_lines",
    )
    basis_months_counted = models.PositiveSmallIntegerField(default=0)
    basis_sample_months = models.CharField(max_length=128, blank=True)
    multiplier = models.DecimalField(max_digits=9, decimal_places=4, default=1)
    bonus_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    currency = models.CharField(max_length=3, default="IDR")
    recipient_email = models.EmailField(blank=True)
    send_status = models.CharField(max_length=12, choices=SendStatus.choices, default=SendStatus.NOT_SENT)
    sent_at = models.DateTimeField(blank=True, null=True, editable=False)
    send_error = models.TextField(blank=True, editable=False)
    active = models.BooleanField(default=True)
    revision = models.PositiveIntegerField(default=0)
    payroll_run = models.ForeignKey(
        "PayrollRun",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="bonus_payslip_lines",
        editable=False,
    )
    generated_payslip_line = models.OneToOneField(
        PayslipLine,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="bonus_source_line",
        editable=False,
    )

    class Meta:
        ordering = ["bonus_payslip_id", "employee__name", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["bonus_payslip", "employee"],
                name="unique_bonus_payslip_employee",
            ),
            models.CheckConstraint(condition=models.Q(bonus_amount__gte=0), name="bonus_payslip_amount_nonnegative"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.bonus_payslip_id and self.employee_id and (
            self.bonus_payslip.company_id != self.employee.company_id
        ):
            errors["employee"] = "Bonus employee must belong to the selected company."
        if self.bonus_amount is not None and self.bonus_amount < 0:
            errors["bonus_amount"] = "Bonus amount cannot be negative."
        if self.payroll_run_id and self.payroll_run.company_id != self.bonus_payslip.company_id:
            errors["payroll_run"] = "Payroll Run must belong to the bonus company."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.employee_id:
            self.employee_name_snapshot = self.employee.name
            self.employee_id_snapshot = self.employee.employee_id
            self.department_id = self.department_id or self.employee.department_record_id
            self.job_position_id = self.job_position_id or self.employee.job_position_id
            self.joining_date_snapshot = self.joining_date_snapshot or self.employee.join_date
            self.recipient_email = self.recipient_email or self.employee.email
        if self.bonus_payslip_id:
            self.wage_basis = self.wage_basis or self.bonus_payslip.wage_basis
            self.multiplier = self.multiplier if self.multiplier is not None else self.bonus_payslip.multiplier
            self.currency = self.currency or self.bonus_payslip.currency
            self.revision = self.bonus_payslip.revision
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.bonus_payslip} · {self.employee_name_snapshot}"


class Candidate(TimeStampedModel):
    class Status(models.TextChoices):
        APPLIED = "applied", "Applied"
        SCREENING = "screening", "Screening"
        INTERVIEW = "interview", "Interview"
        OFFER = "offer", "Offer"
        HIRED = "hired", "Hired"
        REJECTED = "rejected", "Rejected"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="candidates")
    job_title = models.CharField(max_length=140)
    name = models.CharField(max_length=160)
    email = models.EmailField()
    phone = models.CharField(max_length=40, blank=True)
    source = models.CharField(max_length=80, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.APPLIED)
    notes = models.TextField(blank=True)
    active = models.BooleanField(default=True, editable=False)
    merged_into = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        editable=False,
        related_name="merged_candidates",
    )
    merged_at = models.DateTimeField(blank=True, null=True, editable=False)
    merged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        editable=False,
        related_name="merged_candidate_profiles",
    )
    merge_reason = models.TextField(blank=True, editable=False)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["company", "active"], name="hr_candidate_active_idx"),
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values(
                "status", "active", "merged_into_id", "merged_at", "merged_by_id", "merge_reason"
            ).first()
            if previous:
                errors = {}
                if not previous["active"] and not getattr(self, "_candidate_merge_transition", False):
                    errors["active"] = "Archived merged candidates cannot be edited."
                if (
                    previous["status"] != self.status
                    and not getattr(self, "_candidate_status_transition", False)
                ):
                    errors["status"] = "Use a recruitment stage action to move a candidate through the pipeline."
                merge_fields_changed = any(
                    previous[field] != value
                    for field, value in {
                        "active": self.active,
                        "merged_into_id": self.merged_into_id,
                        "merged_at": self.merged_at,
                        "merged_by_id": self.merged_by_id,
                        "merge_reason": self.merge_reason,
                    }.items()
                )
                if merge_fields_changed and not getattr(self, "_candidate_merge_transition", False):
                    errors["active"] = "Use the candidate merge action to archive a merged candidate."
                if errors:
                    raise ValidationError(errors)
        return super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        errors = {}
        if self.merged_into_id == self.pk and self.pk:
            errors["merged_into"] = "A candidate cannot be merged into itself."
        if self.merged_into_id and self.company_id and self.merged_into.company_id != self.company_id:
            errors["merged_into"] = "Merged candidates must belong to the same company."
        if not self.active and not self.merged_into_id:
            errors["active"] = "An inactive candidate must point to its surviving candidate."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.name} · {self.job_title}"


class CandidateMergeAudit(TimeStampedModel):
    """Immutable record of a primary-wins candidate merge."""

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="candidate_merge_audits")
    primary_candidate = models.ForeignKey(
        Candidate, on_delete=models.PROTECT, related_name="primary_candidate_merges"
    )
    secondary_candidate = models.ForeignKey(
        Candidate, on_delete=models.PROTECT, related_name="secondary_candidate_merges"
    )
    merged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="candidate_merge_audits",
    )
    merged_at = models.DateTimeField(default=timezone.now)
    reason = models.TextField()
    moved_application_count = models.PositiveIntegerField(default=0)
    moved_blacklist_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-merged_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["secondary_candidate"],
                name="unique_candidate_merge_secondary",
            ),
        ]
        indexes = [
            models.Index(fields=["company", "merged_at"], name="hr_candidate_merge_idx"),
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Candidate merge audit records are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Candidate merge audit records cannot be deleted.")

    def __str__(self):
        return f"{self.secondary_candidate} → {self.primary_candidate}"


class CandidateBlacklistEntry(TimeStampedModel):
    """A company-scoped block that prevents a candidate from progressing."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"
        REMOVED = "removed", "Removed"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="candidate_blacklist_entries")
    candidate = models.ForeignKey(Candidate, on_delete=models.PROTECT, related_name="blacklist_entries")
    reason = models.TextField()
    blacklisted_until = models.DateField(blank=True, null=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="created_candidate_blacklist_entries",
    )
    removed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="removed_candidate_blacklist_entries",
    )
    removed_at = models.DateTimeField(blank=True, null=True, editable=False)
    removal_reason = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "candidate"],
                condition=models.Q(status="active"),
                name="unique_active_candidate_blacklist",
            )
        ]
        indexes = [
            models.Index(fields=["company", "status", "blacklisted_until"], name="hr_candidate_blacklist_idx"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.candidate_id and self.company_id and self.candidate.company_id != self.company_id:
            errors["candidate"] = "Candidate must belong to the blacklist company."
        if not self.reason.strip():
            errors["reason"] = "A blacklist reason is required."
        if self.blacklisted_until and self.blacklisted_until < timezone.localdate():
            errors["blacklisted_until"] = "Blacklist expiry cannot be in the past."
        if self.status == self.Status.REMOVED and not self.removal_reason.strip():
            errors["removal_reason"] = "A removal reason is required."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk:
            previous_status = type(self).objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if (
                previous_status is not None
                and previous_status != self.status
                and not getattr(self, "_blacklist_status_transition", False)
            ):
                raise ValidationError({"status": "Use a blacklist workflow action to change the status."})
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.candidate.name} · {self.status}"


class RecruitmentPipeline(TimeStampedModel):
    """Company-scoped recruitment pipeline blueprint.

    HMX keeps the pipeline definition separate from an applicant's current
    stage.  The legacy Candidate status remains available for compatibility,
    while new applications can use this configurable stage model.
    """

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="recruitment_pipelines")
    code = models.CharField(max_length=64)
    name = models.CharField(max_length=160)
    description = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name", "code", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_hr_recruitment_pipeline_code"),
        ]
        indexes = [
            models.Index(fields=["company", "active", "name"], name="hr_recruit_pipeline_idx"),
        ]

    def clean(self):
        super().clean()
        self.code = (self.code or "").strip().upper()
        self.name = (self.name or "").strip()
        if not self.code:
            raise ValidationError({"code": "Pipeline code is required."})
        if not self.name:
            raise ValidationError({"name": "Pipeline name is required."})

    def __str__(self):
        return f"[{self.code}] {self.name}"


class RecruitmentStage(TimeStampedModel):
    """Ordered, company-safe recruitment stage owned by one pipeline."""

    class Category(models.TextChoices):
        INITIAL = "initial", "Initial"
        SCREENING = "screening", "Screening"
        ASSESSMENT = "assessment", "Assessment"
        INTERVIEW = "interview", "Interview"
        OFFERING = "offering", "Offering"
        HIRED = "hired", "Hired"
        REJECTED = "rejected", "Rejected"
        WITHDRAWN = "withdrawn", "Withdrawn"

    class AssessmentType(models.TextChoices):
        TECHNICAL = "technical", "Technical"
        BEHAVIORAL = "behavioral", "Behavioral"
        LANGUAGE = "language", "Language"
        COGNITIVE = "cognitive", "Cognitive"
        OTHER = "other", "Other"

    pipeline = models.ForeignKey(RecruitmentPipeline, on_delete=models.CASCADE, related_name="stages")
    code = models.CharField(max_length=64)
    name = models.CharField(max_length=160)
    sequence = models.PositiveIntegerField(default=10)
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.SCREENING)
    is_initial = models.BooleanField(default=False)
    assessment_required = models.BooleanField(default=False)
    assessment_type = models.CharField(max_length=20, choices=AssessmentType.choices, blank=True)
    passing_score = models.PositiveSmallIntegerField(blank=True, null=True)
    sla_days = models.PositiveIntegerField(blank=True, null=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["pipeline_id", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["pipeline", "code"], name="unique_hr_recruitment_stage_code"),
            models.UniqueConstraint(fields=["pipeline", "sequence"], name="unique_hr_recruitment_stage_sequence"),
            models.UniqueConstraint(
                fields=["pipeline"],
                condition=models.Q(is_initial=True, active=True),
                name="unique_active_hr_recruitment_initial_stage",
            ),
        ]
        indexes = [
            models.Index(fields=["pipeline", "active", "sequence"], name="hr_recruit_stage_order_idx"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        self.code = (self.code or "").strip().upper()
        self.name = (self.name or "").strip()
        if not self.code:
            errors["code"] = "Stage code is required."
        if not self.name:
            errors["name"] = "Stage name is required."
        if self.pipeline_id and self.pipeline and not self.pipeline.active:
            errors["pipeline"] = "Stages cannot be added to an inactive pipeline."
        if self.category in {self.Category.HIRED, self.Category.REJECTED, self.Category.WITHDRAWN}:
            if self.category == self.Category.HIRED and self.assessment_required and self.passing_score is None:
                errors["passing_score"] = "A hired assessment stage requires a passing score."
        if self.assessment_required and not self.assessment_type:
            errors["assessment_type"] = "Assessment type is required when assessment is enabled."
        if self.passing_score is not None and not 0 <= self.passing_score <= 100:
            errors["passing_score"] = "Passing score must be between 0 and 100."
        if errors:
            raise ValidationError(errors)

    @property
    def is_terminal(self):
        return self.category in {
            self.Category.HIRED,
            self.Category.REJECTED,
            self.Category.WITHDRAWN,
        }

    def __str__(self):
        return f"{self.pipeline.code} · {self.name}"


class RecruitmentStageAssessment(TimeStampedModel):
    """Reusable assessment configuration attached to a recruitment stage."""

    stage = models.ForeignKey(RecruitmentStage, on_delete=models.CASCADE, related_name="assessment_configs")
    code = models.CharField(max_length=64)
    name = models.CharField(max_length=160)
    provider = models.CharField(max_length=80, default="internal")
    assessment_type = models.CharField(max_length=20, choices=RecruitmentStage.AssessmentType.choices)
    sequence = models.PositiveIntegerField(default=10)
    required = models.BooleanField(default=True)
    active = models.BooleanField(default=True)
    configuration = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["stage_id", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["stage", "code"], name="unique_hr_recruitment_stage_assessment"),
        ]
        indexes = [
            models.Index(fields=["stage", "active", "sequence"], name="hr_recruit_stage_assess_idx"),
        ]

    def clean(self):
        super().clean()
        if not (self.code or "").strip():
            raise ValidationError({"code": "Assessment code is required."})
        if not (self.name or "").strip():
            raise ValidationError({"name": "Assessment name is required."})

    def __str__(self):
        return f"{self.stage} · {self.name}"


class RecruitmentApplication(TimeStampedModel):
    """One candidate applying to one company job position."""

    class Status(models.TextChoices):
        APPLIED = "applied", "Applied"
        SCREENING = "screening", "Screening"
        INTERVIEW = "interview", "Interview"
        OFFER = "offer", "Offer"
        HIRED = "hired", "Hired"
        REJECTED = "rejected", "Rejected"
        WITHDRAWN = "withdrawn", "Withdrawn"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="recruitment_applications")
    candidate = models.ForeignKey(Candidate, on_delete=models.PROTECT, related_name="applications")
    job_position = models.ForeignKey("JobPosition", on_delete=models.PROTECT, related_name="recruitment_applications")
    pipeline = models.ForeignKey(
        RecruitmentPipeline,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="applications",
    )
    current_stage = models.ForeignKey(
        RecruitmentStage,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="applications",
    )
    reference = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    applied_date = models.DateField(default=timezone.localdate)
    source = models.CharField(max_length=20, default="other", blank=True)
    recruiter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="recruitment_applications",
    )
    score = models.PositiveSmallIntegerField(blank=True, null=True)
    screening_notes = models.TextField(blank=True)
    assessment_type = models.CharField(max_length=100, blank=True)
    expected_salary = models.DecimalField(max_digits=18, decimal_places=2, blank=True, null=True)
    proposed_salary = models.DecimalField(max_digits=18, decimal_places=2, blank=True, null=True)
    offer_date = models.DateField(blank=True, null=True)
    offer_accepted = models.BooleanField(default=False)
    start_date = models.DateField(blank=True, null=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.APPLIED)
    stage_entered_at = models.DateTimeField(default=timezone.now, editable=False)
    stage_sla_deadline = models.DateTimeField(blank=True, null=True, editable=False)
    outcome = models.CharField(
        max_length=16,
        choices=[("active", "Active"), ("withdrawn", "Withdrawn"), ("rejected", "Rejected"), ("hired", "Hired")],
        default="active",
    )
    closed_at = models.DateTimeField(blank=True, null=True, editable=False)
    disposition_reason = models.TextField(blank=True, editable=False)
    disposition_at = models.DateTimeField(blank=True, null=True, editable=False)
    disposition_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        editable=False,
        related_name="recruitment_application_dispositions",
    )
    employee = models.ForeignKey(
        Employee,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        editable=False,
        related_name="recruitment_application_handoffs",
    )
    employee_handoff = models.BooleanField(default=False, editable=False)
    employee_handoff_at = models.DateTimeField(blank=True, null=True, editable=False)
    employee_handoff_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        editable=False,
        related_name="recruitment_application_handoff_actions",
    )
    employee_handoff_note = models.TextField(blank=True, editable=False)

    class Meta:
        ordering = ["-applied_date", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["candidate", "job_position"],
                condition=models.Q(status__in=["applied", "screening", "interview", "offer"]),
                name="unique_active_recruitment_application",
            ),
            models.UniqueConstraint(
                fields=["employee"],
                condition=models.Q(employee__isnull=False),
                name="unique_recruitment_handoff_employee",
            ),
        ]
        indexes = [
            models.Index(fields=["company", "status", "applied_date"], name="hr_recruit_app_status_idx"),
            models.Index(fields=["job_position", "status"], name="hr_recruit_app_job_idx"),
            models.Index(fields=["pipeline", "current_stage", "stage_entered_at"], name="hr_recruit_app_stage_idx"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.candidate_id and self.company_id and self.candidate.company_id != self.company_id:
            errors["candidate"] = "Candidate must belong to the application company."
        if self.job_position_id and self.company_id and self.job_position.company_id != self.company_id:
            errors["job_position"] = "Job position must belong to the application company."
        if self.pipeline_id and self.company_id and self.pipeline.company_id != self.company_id:
            errors["pipeline"] = "Pipeline must belong to the application company."
        if self.current_stage_id and self.pipeline_id and self.current_stage.pipeline_id != self.pipeline_id:
            errors["current_stage"] = "Current stage must belong to the selected pipeline."
        if self.current_stage_id and self.company_id and self.current_stage.pipeline.company_id != self.company_id:
            errors["current_stage"] = "Current stage must belong to the application company."
        if self.employee_id and self.company_id and self.employee.company_id != self.company_id:
            errors["employee"] = "Employee must belong to the application company."
        if self.employee_handoff and not self.employee_id:
            errors["employee"] = "An Employee is required when the handoff is completed."
        if self.score is not None and not 0 <= self.score <= 100:
            errors["score"] = "Score must be between 0 and 100."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk:
            previous_status = type(self).objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if (
                previous_status is not None
                and previous_status != self.status
                and not getattr(self, "_application_status_transition", False)
            ):
                raise ValidationError({"status": "Use a recruitment stage action to move the application."})
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.candidate.name} · {self.job_position.name}"


class RecruitmentStageHistory(TimeStampedModel):
    """Append-only stage movement record used for SLA and pipeline audit."""

    application = models.ForeignKey(RecruitmentApplication, on_delete=models.PROTECT, related_name="stage_history")
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="recruitment_stage_history")
    from_stage = models.ForeignKey(
        RecruitmentStage,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="outgoing_history",
    )
    to_stage = models.ForeignKey(RecruitmentStage, on_delete=models.PROTECT, related_name="incoming_history")
    movement_type = models.CharField(max_length=16, default="next")
    source = models.CharField(max_length=16, default="manual")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="recruitment_stage_movements",
    )
    reason = models.TextField(blank=True)
    entered_at = models.DateTimeField(default=timezone.now)
    sla_deadline = models.DateTimeField(blank=True, null=True)
    snapshot = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-entered_at", "-pk"]
        indexes = [
            models.Index(fields=["company", "application", "entered_at"], name="hr_recruit_stage_hist_idx"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.application_id and self.company_id and self.application.company_id != self.company_id:
            errors["application"] = "Application must belong to the history company."
        if self.to_stage_id and self.company_id and self.to_stage.pipeline.company_id != self.company_id:
            errors["to_stage"] = "Destination stage must belong to the history company."
        if self.from_stage_id and self.to_stage_id and self.from_stage.pipeline_id != self.to_stage.pipeline_id:
            errors["from_stage"] = "Stages must belong to the same pipeline."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Recruitment stage history is immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Recruitment stage history cannot be deleted.")


class RecruitmentApplicationAssessment(TimeStampedModel):
    """Idempotent per-application assessment assignment and result snapshot."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        PROCESSING = "processing", "Processing"
        ASSIGNED = "assigned", "Assigned"
        IN_PROGRESS = "in_progress", "In Progress"
        SUBMITTED = "submitted", "Submitted"
        PASSED = "passed", "Passed"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"

    application = models.ForeignKey(RecruitmentApplication, on_delete=models.PROTECT, related_name="assessments")
    stage = models.ForeignKey(RecruitmentStage, on_delete=models.PROTECT, related_name="application_assessments")
    configuration = models.ForeignKey(
        RecruitmentStageAssessment,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="assignments",
    )
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="recruitment_assessments")
    assessment_key = models.CharField(max_length=128)
    name = models.CharField(max_length=160)
    provider = models.CharField(max_length=80, default="internal")
    assessment_type = models.CharField(max_length=20, choices=RecruitmentStage.AssessmentType.choices)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    passing_score = models.PositiveSmallIntegerField(blank=True, null=True)
    score = models.DecimalField(max_digits=6, decimal_places=2, blank=True, null=True)
    assessment_url = models.URLField(max_length=2048, blank=True)
    external_reference = models.CharField(max_length=255, blank=True)
    queued_at = models.DateTimeField(default=timezone.now, editable=False)
    assigned_at = models.DateTimeField(blank=True, null=True, editable=False)
    submitted_at = models.DateTimeField(blank=True, null=True, editable=False)
    attempt_count = models.PositiveIntegerField(default=0, editable=False)
    last_error = models.TextField(blank=True, editable=False)
    result_payload = models.JSONField(default=dict, blank=True, editable=False)

    class Meta:
        ordering = ["application_id", "stage_id", "assessment_key", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["application", "stage", "assessment_key"],
                name="unique_hr_recruit_application_assessment",
            ),
        ]
        indexes = [
            models.Index(fields=["company", "status", "queued_at"], name="hr_recruit_assess_queue_idx"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.application_id and self.company_id and self.application.company_id != self.company_id:
            errors["application"] = "Application must belong to the assessment company."
        if self.stage_id and self.application_id and self.stage.pipeline_id != self.application.pipeline_id:
            errors["stage"] = "Assessment stage must belong to the application pipeline."
        if self.configuration_id and self.configuration.stage_id != self.stage_id:
            errors["configuration"] = "Assessment configuration must belong to the selected stage."
        if self.score is not None and not 0 <= self.score <= 100:
            errors["score"] = "Assessment score must be between 0 and 100."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values("status", "score", "result_payload").first()
            if previous and previous["status"] != self.status and not getattr(self, "_assessment_transition", False):
                raise ValidationError("Use the recruitment assessment service to change assessment status.")
            if previous and previous["status"] in {self.Status.SUBMITTED, self.Status.PASSED, self.Status.FAILED}:
                immutable = {"application", "stage", "configuration", "assessment_key", "provider", "assessment_type"}
                if any(field in kwargs.get("update_fields", immutable) for field in immutable):
                    raise ValidationError("Submitted assessment identity is immutable.")
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.application} · {self.name} · {self.status}"


class ManpowerRequisition(TimeStampedModel):
    """Approval-controlled demand request that can open a recruitment need."""

    class RequestType(models.TextChoices):
        PLAN = "plan", "Planned Hiring"
        REPLACEMENT = "replacement", "Replacement"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="manpower_requisitions")
    reference = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    request_type = models.CharField(max_length=16, choices=RequestType.choices, default=RequestType.PLAN)
    department = models.ForeignKey(
        "Department", on_delete=models.SET_NULL, blank=True, null=True, related_name="manpower_requisitions"
    )
    job_position = models.ForeignKey("JobPosition", on_delete=models.PROTECT, related_name="manpower_requisitions")
    requested_headcount = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    expected_join_date = models.DateField()
    reason = models.TextField()
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        editable=False,
        related_name="manpower_requisitions",
    )
    source_application = models.ForeignKey(
        RecruitmentApplication,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="source_manpower_requisitions",
    )
    plan = models.ForeignKey(
        "ManpowerPlan",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="requisitions",
    )
    plan_line = models.ForeignKey(
        "ManpowerPlanLine",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="requisitions",
    )
    status = models.CharField(max_length=16, choices=ApprovalStatus.choices, default=ApprovalStatus.DRAFT)
    fulfilled_headcount = models.PositiveIntegerField(default=0, editable=False)
    fulfilled_at = models.DateTimeField(blank=True, null=True, editable=False)
    fulfilled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        editable=False,
        related_name="fulfilled_manpower_requisitions",
    )
    submitted_at = models.DateTimeField(blank=True, null=True, editable=False)
    decided_at = models.DateTimeField(blank=True, null=True, editable=False)
    approver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        editable=False,
        related_name="approved_manpower_requisitions",
    )
    decision_note = models.TextField(blank=True, editable=False)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(fields=["company", "status", "expected_join_date"], name="hr_manpower_req_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["plan_line"],
                condition=models.Q(status__in=["draft", "submitted", "approved"]),
                name="unique_active_manpower_plan_line",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.department_id and self.department.company_id != self.company_id:
            errors["department"] = "Department must belong to the requisition company."
        if self.job_position_id and self.job_position.company_id != self.company_id:
            errors["job_position"] = "Job position must belong to the requisition company."
        if self.department_id and self.job_position_id and self.job_position.department_id != self.department_id:
            errors["job_position"] = "Job position must belong to the selected department."
        if self.source_application_id and self.source_application.company_id != self.company_id:
            errors["source_application"] = "Source application must belong to the requisition company."
        if self.request_type == self.RequestType.PLAN:
            if not self.plan_id:
                errors["plan"] = "Planned requisitions require an approved manpower plan."
            if not self.plan_line_id:
                errors["plan_line"] = "Planned requisitions require a manpower plan line."
            if self.plan_id and self.plan.company_id != self.company_id:
                errors["plan"] = "Plan must belong to the requisition company."
            if self.plan_line_id and self.plan_line.plan_id != self.plan_id:
                errors["plan_line"] = "Plan line must belong to the selected manpower plan."
            if self.plan_id and self.plan.status != ApprovalStatus.APPROVED:
                errors["plan"] = "A requisition may only source an approved manpower plan."
            if self.plan_line_id and self.plan_line.job_position_id != self.job_position_id:
                errors["job_position"] = "Job position must match the selected manpower plan line."
            if self.plan_line_id and self.requested_headcount > self.plan_line.expected_new:
                errors["requested_headcount"] = "Requested headcount exceeds the available plan-line demand."
        elif self.plan_id or self.plan_line_id:
            errors["plan"] = "Replacement requisitions cannot use a manpower plan line."
        if not (self.reason or "").strip():
            errors["reason"] = "A requisition reason is required."
        if self.requested_headcount < 1:
            errors["requested_headcount"] = "Requested headcount must be at least one."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk:
            previous_status = type(self).objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if (
                previous_status is not None
                and previous_status != self.status
                and not getattr(self, "_manpower_requisition_status_transition", False)
            ):
                raise ValidationError({"status": "Use the manpower requisition approval workflow to change status."})
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.job_position.name} · {self.reference}"


class ManpowerRequisitionFulfillment(TimeStampedModel):
    """Immutable employee fulfillment entry for an approved requisition."""

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="manpower_requisition_fulfillments")
    requisition = models.ForeignKey(
        ManpowerRequisition, on_delete=models.PROTECT, related_name="fulfillments"
    )
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="manpower_requisition_fulfillments")
    fulfilled_at = models.DateTimeField(default=timezone.now, editable=False)
    fulfilled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        editable=False,
        related_name="manpower_requisition_fulfillment_actions",
    )
    note = models.TextField(blank=True)

    class Meta:
        ordering = ["-fulfilled_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["requisition", "employee"],
                name="unique_manpower_requisition_employee",
            ),
        ]
        indexes = [
            models.Index(fields=["company", "requisition", "fulfilled_at"], name="hr_manpower_fulfillment_idx"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.requisition_id and self.requisition.company_id != self.company_id:
            errors["requisition"] = "Requisition must belong to the fulfillment company."
        if self.employee_id and self.employee.company_id != self.company_id:
            errors["employee"] = "Employee must belong to the fulfillment company."
        if self.employee_id and self.employee.status != Employee.Status.ACTIVE:
            errors["employee"] = "Only active employees can fulfill a manpower requisition."
        if (
            self.requisition_id
            and self.employee_id
            and self.requisition.job_position_id
            and self.requisition.job_position_id != self.employee.job_position_id
        ):
            errors["employee"] = "Employee job position must match the requisition job position."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Manpower requisition fulfillment records are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Manpower requisition fulfillment records cannot be deleted.")

    def __str__(self):
        return f"{self.requisition} · {self.employee.name}"


class ManpowerPlanPeriod(TimeStampedModel):
    """A bounded planning window inside one HR year."""

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="manpower_plan_periods")
    planning_year = models.ForeignKey("HRYear", on_delete=models.PROTECT, related_name="manpower_plan_periods")
    name = models.CharField(max_length=128)
    start_date = models.DateField()
    end_date = models.DateField()
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-start_date", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "planning_year", "start_date", "end_date"],
                name="unique_manpower_plan_period",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.planning_year_id and self.planning_year.company_id != self.company_id:
            errors["planning_year"] = "Planning year must belong to the period company."
        if self.end_date < self.start_date:
            errors["end_date"] = "Period end date cannot be before the start date."
        if self.planning_year_id:
            if self.start_date < self.planning_year.date_start or self.end_date > self.planning_year.date_end:
                errors["start_date"] = "Planning period must stay inside the selected HR year."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.name


class ManpowerPlan(TimeStampedModel):
    """Approval-controlled headcount plan for a bounded HR planning period."""

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="manpower_plans")
    name = models.CharField(max_length=128)
    planning_year = models.ForeignKey("HRYear", on_delete=models.PROTECT, related_name="manpower_plans")
    planning_period = models.ForeignKey(ManpowerPlanPeriod, on_delete=models.PROTECT, related_name="manpower_plans")
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=16, choices=ApprovalStatus.choices, default=ApprovalStatus.DRAFT)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        editable=False,
        related_name="manpower_plans",
    )
    submitted_at = models.DateTimeField(blank=True, null=True, editable=False)
    decided_at = models.DateTimeField(blank=True, null=True, editable=False)
    approver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        editable=False,
        related_name="approved_manpower_plans",
    )
    decision_note = models.TextField(blank=True, editable=False)

    class Meta:
        ordering = ["-planning_year", "-created_at", "-pk"]
        indexes = [
            models.Index(fields=["company", "planning_year", "status"], name="hr_manpower_plan_idx"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.planning_year_id and self.planning_year.company_id != self.company_id:
            errors["planning_year"] = "Planning year must belong to the plan company."
        if self.planning_period_id:
            if self.planning_period.company_id != self.company_id:
                errors["planning_period"] = "Planning period must belong to the plan company."
            if self.planning_period.planning_year_id != self.planning_year_id:
                errors["planning_period"] = "Planning period must belong to the selected planning year."
        if not (self.name or "").strip():
            errors["name"] = "A plan name is required."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk:
            previous_status = type(self).objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if (
                previous_status is not None
                and previous_status != self.status
                and not getattr(self, "_manpower_plan_status_transition", False)
            ):
                raise ValidationError({"status": "Use the manpower plan approval workflow to change status."})
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class ManpowerPlanLine(TimeStampedModel):
    """One department/job demand line inside a draft manpower plan."""

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="manpower_plan_lines")
    plan = models.ForeignKey(ManpowerPlan, on_delete=models.CASCADE, related_name="lines")
    department = models.ForeignKey(
        Department, on_delete=models.SET_NULL, blank=True, null=True, related_name="manpower_plan_lines"
    )
    job_position = models.ForeignKey(
        "JobPosition", on_delete=models.SET_NULL, blank=True, null=True, related_name="manpower_plan_lines"
    )
    planned_add = models.PositiveIntegerField(default=0)
    planned_replace = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["plan_id", "department_id", "job_position_id", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["plan", "department", "job_position"],
                name="unique_manpower_plan_line_scope",
            ),
        ]
        indexes = [
            models.Index(fields=["company", "plan"], name="hr_manpower_plan_line_idx"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if not self.department_id and not self.job_position_id:
            errors["job_position"] = "Select a department or job position for each plan line."
        if self.department_id and self.department.company_id != self.company_id:
            errors["department"] = "Department must belong to the line company."
        if self.job_position_id and self.job_position.company_id != self.company_id:
            errors["job_position"] = "Job position must belong to the line company."
        if self.department_id and self.job_position_id and self.job_position.department_id != self.department_id:
            errors["job_position"] = "Job position must belong to the selected department."
        if self.plan_id and self.plan.company_id != self.company_id:
            errors["plan"] = "Plan must belong to the line company."
        if self.planned_add + self.planned_replace < 1:
            errors["planned_add"] = "Plan line demand must be at least one."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.plan_id and self.plan.status != ApprovalStatus.DRAFT:
            raise ValidationError("Only draft manpower plans can be edited.")
        return super().save(*args, **kwargs)

    @property
    def expected_new(self):
        return self.planned_add + self.planned_replace

    def __str__(self):
        scope = self.job_position or self.department or "General"
        return f"{self.plan} · {scope}"


class RecruitmentInterviewerAvailability(TimeStampedModel):
    """Opt-in weekly working windows for recruitment interviewers."""

    class AvailabilityType(models.TextChoices):
        WEEKLY = "weekly", "Weekly"
        DATE_SPECIFIC = "date_specific", "Date Specific"

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        INACTIVE = "inactive", "Inactive"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="recruitment_interviewer_availability")
    interviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="recruitment_interviewer_availability",
    )
    availability_type = models.CharField(max_length=16, choices=AvailabilityType.choices, default=AvailabilityType.WEEKLY)
    weekday = models.PositiveSmallIntegerField(blank=True, null=True, help_text="Monday=0 through Sunday=6")
    availability_date = models.DateField(blank=True, null=True)
    start_time = models.TimeField()
    end_time = models.TimeField()
    timezone_name = models.CharField(max_length=64, default="Asia/Jakarta")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE)

    class Meta:
        ordering = ["interviewer", "weekday", "start_time", "pk"]
        indexes = [
            models.Index(
                fields=["company", "interviewer", "status", "weekday"],
                name="hr_interviewer_avail_idx",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.availability_type == self.AvailabilityType.WEEKLY and self.weekday not in range(7):
            errors["weekday"] = "Select a weekday from Monday through Sunday for weekly availability."
        if self.availability_type == self.AvailabilityType.DATE_SPECIFIC and not self.availability_date:
            errors["availability_date"] = "Select a date for date-specific availability."
        if self.end_time and self.start_time and self.end_time <= self.start_time:
            errors["end_time"] = "Availability end time must be later than start time."
        try:
            ZoneInfo(self.timezone_name)
        except (ZoneInfoNotFoundError, TypeError):
            errors["timezone_name"] = "Enter a valid IANA timezone name."
        if (
            self.company_id
            and self.interviewer_id
            and self.status == self.Status.ACTIVE
            and self.start_time
            and self.end_time
        ):
            overlaps = type(self).objects.filter(
                company_id=self.company_id,
                interviewer_id=self.interviewer_id,
                status=self.Status.ACTIVE,
                availability_type=self.availability_type,
                start_time__lt=self.end_time,
                end_time__gt=self.start_time,
            ).filter(
                weekday=self.weekday if self.availability_type == self.AvailabilityType.WEEKLY else None,
                availability_date=self.availability_date if self.availability_type == self.AvailabilityType.DATE_SPECIFIC else None,
            ).exclude(pk=self.pk)
            if overlaps.exists():
                errors["start_time"] = "This interviewer already has an overlapping availability window."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.status == self.Status.ACTIVE and self.company_id and self.interviewer_id:
            if self.end_time and self.start_time and self.end_time <= self.start_time:
                raise ValidationError({"end_time": "Availability end time must be later than start time."})
            if type(self).objects.filter(
                company_id=self.company_id,
                interviewer_id=self.interviewer_id,
                status=self.Status.ACTIVE,
                availability_type=self.availability_type,
                start_time__lt=self.end_time,
                end_time__gt=self.start_time,
            ).filter(
                weekday=self.weekday if self.availability_type == self.AvailabilityType.WEEKLY else None,
                availability_date=self.availability_date if self.availability_type == self.AvailabilityType.DATE_SPECIFIC else None,
            ).exclude(pk=self.pk).exists():
                raise ValidationError({"start_time": "This interviewer already has an overlapping availability window."})
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.interviewer} · {self.weekday} {self.start_time}-{self.end_time}"


def interviewer_slot_is_available(interview):
    """Return whether a scheduled interview fits an active weekly window.

    Availability is deliberately opt-in: an interviewer with no active windows
    retains the existing scheduling behavior until HR configures their planner.
    """
    if not (
        interview.company_id
        and interview.interviewer_id
        and interview.scheduled_start
        and interview.scheduled_end
        and interview.status in {RecruitmentInterview.Status.SCHEDULED, RecruitmentInterview.Status.COMPLETED}
    ):
        return True
    rows = RecruitmentInterviewerAvailability.objects.filter(
        company_id=interview.company_id,
        interviewer_id=interview.interviewer_id,
        status=RecruitmentInterviewerAvailability.Status.ACTIVE,
    ).iterator(chunk_size=100)
    has_windows = False
    date_specific_matches = []
    weekly_matches = []
    for row in rows:
        has_windows = True
        try:
            zone = ZoneInfo(row.timezone_name)
        except (ZoneInfoNotFoundError, TypeError):
            continue
        local_start = timezone.localtime(interview.scheduled_start, zone)
        local_end = timezone.localtime(interview.scheduled_end, zone)
        if local_start.date() != local_end.date():
            continue
        if (
            row.availability_type == RecruitmentInterviewerAvailability.AvailabilityType.DATE_SPECIFIC
            and row.availability_date == local_start.date()
        ):
            date_specific_matches.append((row, zone, local_start, local_end))
        elif (
            row.availability_type == RecruitmentInterviewerAvailability.AvailabilityType.WEEKLY
            and row.weekday == local_start.weekday()
        ):
            weekly_matches.append((row, zone, local_start, local_end))
    selected = date_specific_matches or weekly_matches
    if not selected:
        return not has_windows
    return any(
        local_start.time() >= row.start_time and local_end.time() <= row.end_time
        for row, _zone, local_start, local_end in selected
    )


class RecruitmentInterview(TimeStampedModel):
    """Scheduled interview attached to an application."""

    class InterviewType(models.TextChoices):
        SCREENING = "screening", "Screening"
        TECHNICAL = "technical", "Technical"
        PANEL = "panel", "Panel"
        HR = "hr", "HR"
        FINAL = "final", "Final"
        OTHER = "other", "Other"

    class MeetingMethod(models.TextChoices):
        ONLINE = "online", "Online"
        IN_PERSON = "in_person", "In Person"
        PHONE = "phone", "Phone"

    class Status(models.TextChoices):
        SCHEDULED = "scheduled", "Scheduled"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="recruitment_interviews")
    application = models.ForeignKey(RecruitmentApplication, on_delete=models.PROTECT, related_name="interviews")
    interviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="recruitment_interviews",
    )
    interview_type = models.CharField(max_length=20, choices=InterviewType.choices, default=InterviewType.SCREENING)
    meeting_method = models.CharField(max_length=20, choices=MeetingMethod.choices, default=MeetingMethod.ONLINE)
    scheduled_start = models.DateTimeField()
    scheduled_end = models.DateTimeField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.SCHEDULED)
    score = models.PositiveSmallIntegerField(blank=True, null=True)
    feedback = models.TextField(blank=True)
    cancellation_reason = models.TextField(blank=True)
    schedule_version = models.PositiveIntegerField(default=1, editable=False)

    class Meta:
        ordering = ["-scheduled_start", "-pk"]
        indexes = [
            models.Index(fields=["company", "status", "scheduled_start"], name="hr_recruit_int_status_idx"),
            models.Index(fields=["interviewer", "status", "scheduled_start"], name="hr_recruit_int_owner_idx"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.application_id and self.company_id and self.application.company_id != self.company_id:
            errors["application"] = "Application must belong to the interview company."
        if self.scheduled_start and self.scheduled_end and self.scheduled_end <= self.scheduled_start:
            errors["scheduled_end"] = "Interview end time must be later than start time."
        if (
            self.company_id
            and self.interviewer_id
            and self.scheduled_start
            and self.scheduled_end
            and self.status in {self.Status.SCHEDULED, self.Status.COMPLETED}
            and type(self)
            .objects.filter(
                company_id=self.company_id,
                interviewer_id=self.interviewer_id,
                status__in=[self.Status.SCHEDULED, self.Status.COMPLETED],
                scheduled_start__lt=self.scheduled_end,
                scheduled_end__gt=self.scheduled_start,
            )
            .exclude(pk=self.pk)
            .exists()
        ):
            errors["interviewer"] = "The interviewer is already booked during this time."
        if not interviewer_slot_is_available(self):
            errors["interviewer"] = "The interview is outside the interviewer's configured availability."
        if self.score is not None and not 0 <= self.score <= 100:
            errors["score"] = "Score must be between 0 and 100."
        if self.status == self.Status.CANCELLED and not (self.cancellation_reason or "").strip():
            errors["cancellation_reason"] = "Cancellation reason is required."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk and not getattr(self, "_interview_schedule_transition", False):
            previous = type(self).objects.filter(pk=self.pk).values(
                "scheduled_start", "scheduled_end", "schedule_version"
            ).first()
            if previous and (
                previous["scheduled_start"] != self.scheduled_start
                or previous["scheduled_end"] != self.scheduled_end
                or previous["schedule_version"] != self.schedule_version
            ):
                raise ValidationError("Use the Reschedule action to change an interview schedule.")
        if (
            self.company_id
            and self.interviewer_id
            and self.scheduled_start
            and self.scheduled_end
            and self.status in {self.Status.SCHEDULED, self.Status.COMPLETED}
            and type(self)
            .objects.filter(
                company_id=self.company_id,
                interviewer_id=self.interviewer_id,
                status__in=[self.Status.SCHEDULED, self.Status.COMPLETED],
                scheduled_start__lt=self.scheduled_end,
                scheduled_end__gt=self.scheduled_start,
            )
            .exclude(pk=self.pk)
            .exists()
        ):
            raise ValidationError({"interviewer": "The interviewer is already booked during this time."})
        if not interviewer_slot_is_available(self):
            raise ValidationError({"interviewer": "The interview is outside the interviewer's configured availability."})
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.application} · {self.get_interview_type_display()}"


class RecruitmentInterviewHistory(TimeStampedModel):
    """Append-only audit history for interview schedule lifecycle events."""

    class EventType(models.TextChoices):
        RESCHEDULED = "rescheduled", "Rescheduled"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="recruitment_interview_histories")
    interview = models.ForeignKey(
        RecruitmentInterview,
        on_delete=models.PROTECT,
        related_name="schedule_history",
    )
    event_type = models.CharField(max_length=16, choices=EventType.choices)
    old_start = models.DateTimeField(blank=True, null=True)
    old_end = models.DateTimeField(blank=True, null=True)
    new_start = models.DateTimeField(blank=True, null=True)
    new_end = models.DateTimeField(blank=True, null=True)
    reason = models.TextField(blank=True)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="recruitment_interview_history_actions",
    )
    changed_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        ordering = ["-changed_at", "-pk"]
        indexes = [
            models.Index(fields=["company", "interview", "changed_at"], name="hr_recruit_int_hist_idx"),
        ]

    def clean(self):
        super().clean()
        if self.interview_id and self.company_id and self.interview.company_id != self.company_id:
            raise ValidationError({"interview": "Interview history must belong to the same company."})
        if self.event_type == self.EventType.RESCHEDULED and (
            not self.old_start or not self.old_end or not self.new_start or not self.new_end
        ):
            raise ValidationError("Reschedule history must contain both old and new schedule times.")

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Interview schedule history is immutable.")
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Interview schedule history cannot be deleted.")

    def __str__(self):
        return f"{self.interview} · {self.get_event_type_display()}"


class RecruitmentInterviewNotification(TimeStampedModel):
    """Idempotent interview event/reminder outbox row."""

    class EventType(models.TextChoices):
        SCHEDULED = "scheduled", "Scheduled"
        RESCHEDULED = "rescheduled", "Rescheduled"
        CANCELLED = "cancelled", "Cancelled"
        REMINDER = "reminder", "Reminder"

    class RecipientType(models.TextChoices):
        CANDIDATE = "candidate", "Candidate"
        INTERVIEWER = "interviewer", "Interviewer"
        RECRUITER = "recruiter", "Recruiter / Owner"

    class DeliveryStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="recruitment_interview_notifications")
    interview = models.ForeignKey(
        RecruitmentInterview,
        on_delete=models.PROTECT,
        related_name="notifications",
    )
    event_type = models.CharField(max_length=16, choices=EventType.choices)
    recipient_type = models.CharField(max_length=16, choices=RecipientType.choices)
    recipient_email = models.EmailField(blank=True)
    subject = models.CharField(max_length=255)
    body = models.TextField()
    scheduled_for = models.DateTimeField(default=timezone.now)
    sent_at = models.DateTimeField(blank=True, null=True, editable=False)
    status = models.CharField(max_length=16, choices=DeliveryStatus.choices, default=DeliveryStatus.PENDING)
    attempt_count = models.PositiveIntegerField(default=0, editable=False)
    last_error = models.TextField(blank=True, editable=False)
    schedule_version = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["scheduled_for", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "interview",
                    "event_type",
                    "recipient_type",
                    "recipient_email",
                    "schedule_version",
                    "scheduled_for",
                ],
                name="unique_recruitment_interview_notification",
            ),
        ]
        indexes = [
            models.Index(fields=["company", "status", "scheduled_for"], name="hr_recruit_int_notif_idx"),
            models.Index(fields=["interview", "event_type", "schedule_version"], name="hr_recruit_int_notif_key_idx"),
        ]

    def clean(self):
        super().clean()
        if self.interview_id and self.company_id and self.interview.company_id != self.company_id:
            raise ValidationError({"interview": "Interview notification must belong to the same company."})
        if self.status == self.DeliveryStatus.PENDING and not self.recipient_email.strip():
            raise ValidationError("A pending notification requires a recipient email address.")

    def __str__(self):
        return f"{self.interview} · {self.get_event_type_display()} · {self.get_status_display()}"


class RecruitmentOffer(TimeStampedModel):
    """Offer record kept separate from application stage transitions."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        SENT = "sent", "Sent"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="recruitment_offers")
    application = models.OneToOneField(RecruitmentApplication, on_delete=models.PROTECT, related_name="offer")
    offer_number = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    offered_salary = models.DecimalField(max_digits=18, decimal_places=2)
    currency = models.CharField(max_length=3, default="IDR")
    pay_frequency = models.CharField(max_length=12, default="monthly")
    offer_date = models.DateField(default=timezone.localdate)
    expires_on = models.DateField(blank=True, null=True)
    proposed_start_date = models.DateField(blank=True, null=True)
    terms = models.TextField(blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    sent_at = models.DateTimeField(blank=True, null=True, editable=False)
    accepted_at = models.DateTimeField(blank=True, null=True, editable=False)
    rejection_reason = models.TextField(blank=True)

    class Meta:
        ordering = ["-offer_date", "-pk"]
        indexes = [
            models.Index(fields=["company", "status", "offer_date"], name="hr_recruit_offer_status_idx"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.application_id and self.company_id and self.application.company_id != self.company_id:
            errors["application"] = "Application must belong to the offer company."
        if self.application_id and self.application.status not in {
            RecruitmentApplication.Status.OFFER,
            RecruitmentApplication.Status.HIRED,
        }:
            errors["application"] = "An offer can only be created for an application in Offer or Hired stage."
        if self.expires_on and self.offer_date and self.expires_on < self.offer_date:
            errors["expires_on"] = "Offer expiry cannot be before the offer date."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk:
            previous_status = type(self).objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if (
                previous_status is not None
                and previous_status != self.status
                and not getattr(self, "_offer_status_transition", False)
            ):
                raise ValidationError({"status": "Use an offer workflow action to change the offer status."})
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.application.candidate.name} · {self.offer_number}"


class RecruitmentOfferLetterTemplate(TimeStampedModel):
    """Company-scoped reusable content for recruitment offering letters."""

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="recruitment_offer_letter_templates")
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=160)
    description = models.TextField(blank=True)
    document_content = models.TextField(blank=True)
    email_subject = models.CharField(max_length=255, blank=True)
    email_body = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_recruit_offer_letter_template_code"),
        ]
        indexes = [
            models.Index(fields=["company", "active", "name"], name="hr_offer_letter_tpl_idx"),
        ]

    def __str__(self):
        return f"{self.name} · {self.code}"


class RecruitmentOfferLetter(TimeStampedModel):
    """Approval-controlled offering letter with frozen final content."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        WAITING_APPROVAL = "waiting_approval", "Waiting for Approval"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        FINALIZED = "finalized", "Finalized"
        SENT = "sent", "Sent"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="recruitment_offer_letters")
    application = models.ForeignKey(
        RecruitmentApplication,
        on_delete=models.PROTECT,
        related_name="offer_letters",
    )
    template = models.ForeignKey(
        RecruitmentOfferLetterTemplate,
        on_delete=models.PROTECT,
        related_name="offer_letters",
    )
    number = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    offered_salary = models.DecimalField(max_digits=18, decimal_places=2, blank=True, null=True)
    currency = models.CharField(max_length=3, blank=True, default="IDR")
    pay_frequency = models.CharField(max_length=12, blank=True)
    proposed_joining_date = models.DateField(blank=True, null=True)
    contract_type = models.CharField(max_length=20, choices=EmploymentContract.ContractType.choices, blank=True)
    benefits = models.TextField(blank=True)
    other_compensation = models.TextField(blank=True)
    offer_expiration_date = models.DateField(blank=True, null=True)
    document_content = models.TextField(blank=True)
    email_subject = models.CharField(max_length=255, blank=True)
    email_body = models.TextField(blank=True)
    approval_snapshot = models.JSONField(blank=True, default=dict, editable=False)
    rejection_reason = models.TextField(blank=True, editable=False)
    finalized_html_snapshot = models.TextField(blank=True, editable=False)
    finalized_email_subject = models.CharField(max_length=255, blank=True, editable=False)
    finalized_email_body = models.TextField(blank=True, editable=False)
    finalized_at = models.DateTimeField(blank=True, null=True, editable=False)
    sent_at = models.DateTimeField(blank=True, null=True, editable=False)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["application"],
                condition=models.Q(
                    status__in=["draft", "waiting_approval", "approved", "finalized", "sent"]
                ),
                name="unique_active_recruit_offer_letter_application",
            ),
        ]
        indexes = [
            models.Index(fields=["company", "status", "created_at"], name="hr_offer_letter_status_idx"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.application_id and self.company_id and self.application.company_id != self.company_id:
            errors["application"] = "Application must belong to the offering letter company."
        if self.template_id and self.company_id and self.template.company_id != self.company_id:
            errors["template"] = "Template must belong to the offering letter company."
        if self.application_id and self.application.status not in {
            RecruitmentApplication.Status.OFFER,
            RecruitmentApplication.Status.HIRED,
        }:
            errors["application"] = "An offering letter requires an application in Offer or Hired stage."
        if self.offered_salary is not None and self.offered_salary < 0:
            errors["offered_salary"] = "Offered salary cannot be negative."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk:
            previous_status = type(self).objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if (
                previous_status is not None
                and previous_status != self.status
                and not getattr(self, "_offer_letter_status_transition", False)
            ):
                raise ValidationError({"status": "Use an offering letter workflow action to change status."})
            if previous_status in {
                self.Status.WAITING_APPROVAL,
                self.Status.APPROVED,
                self.Status.FINALIZED,
                self.Status.SENT,
                self.Status.CANCELLED,
            } and not getattr(self, "_offer_letter_status_transition", False):
                editable_fields = {
                    "application",
                    "template",
                    "offered_salary",
                    "currency",
                    "pay_frequency",
                    "proposed_joining_date",
                    "contract_type",
                    "benefits",
                    "other_compensation",
                    "offer_expiration_date",
                    "document_content",
                    "email_subject",
                    "email_body",
                }
                if any(field in kwargs.get("update_fields", editable_fields) for field in editable_fields):
                    raise ValidationError("Only draft offering letters can be edited.")
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.application.candidate.name} · {self.number}"


class RecruitmentOfferLetterAudit(TimeStampedModel):
    """Immutable lifecycle history for an offering letter."""

    letter = models.ForeignKey(RecruitmentOfferLetter, on_delete=models.PROTECT, related_name="audits")
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="recruitment_offer_letter_audits")
    event = models.CharField(max_length=40)
    status_before = models.CharField(max_length=20, blank=True)
    status_after = models.CharField(max_length=20)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="recruitment_offer_letter_audits",
    )
    reason = models.TextField(blank=True)
    snapshot = models.JSONField(blank=True, default=dict)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(fields=["company", "letter", "created_at"], name="hr_offer_letter_audit_idx"),
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Offering letter audit records are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Offering letter audit records cannot be deleted.")


class RecruitmentScorecardTemplate(TimeStampedModel):
    """Reusable, versioned interview rubric owned by one company."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"
        ARCHIVED = "archived", "Archived"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="recruitment_scorecard_templates")
    code = models.CharField(max_length=64)
    name = models.CharField(max_length=160)
    description = models.TextField(blank=True)
    version = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    superseded_by = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="supersedes",
    )

    class Meta:
        ordering = ["name", "version", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "code", "version"],
                name="unique_recruit_scorecard_version",
            ),
        ]
        indexes = [
            models.Index(fields=["company", "status", "code"], name="hr_recruit_scorecard_idx"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.version < 1:
            errors["version"] = "Scorecard version must be at least 1."
        if self.superseded_by_id:
            successor = self.superseded_by
            if successor and successor.company_id != self.company_id:
                errors["superseded_by"] = "The successor scorecard must belong to the same company."
            if successor and successor.code != self.code:
                errors["superseded_by"] = "The successor scorecard must keep the same code."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk:
            previous_status = type(self).objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if (
                previous_status in {self.Status.ACTIVE, self.Status.ARCHIVED}
                and not getattr(self, "_scorecard_status_transition", False)
            ):
                raise ValidationError("Published or archived scorecards are frozen. Create a new version instead.")
            if (
                previous_status is not None
                and previous_status != self.status
                and not getattr(self, "_scorecard_status_transition", False)
            ):
                raise ValidationError({"status": "Use a scorecard workflow action to change the status."})
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} v{self.version}"


class RecruitmentScorecardCriterion(TimeStampedModel):
    """One weighted rubric line; published templates are immutable."""

    template = models.ForeignKey(
        RecruitmentScorecardTemplate,
        on_delete=models.CASCADE,
        related_name="criteria",
    )
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="recruitment_scorecard_criteria")
    sequence = models.PositiveIntegerField(default=10)
    label = models.CharField(max_length=160)
    weight = models.PositiveSmallIntegerField(default=0, validators=[MaxValueValidator(100)])
    minimum_score = models.PositiveSmallIntegerField(blank=True, null=True, validators=[MinValueValidator(1), MaxValueValidator(5)])
    is_required = models.BooleanField(default=True)
    rubric = models.TextField(blank=True)

    class Meta:
        ordering = ["template", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["template", "label"], name="unique_recruit_scorecard_criterion"),
        ]
        indexes = [
            models.Index(fields=["company", "template", "sequence"], name="hr_recruit_scorecrit_idx"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.template_id and self.company_id and self.template.company_id != self.company_id:
            errors["company"] = "The criterion company must match the scorecard company."
        if self.template_id and self.template.status != RecruitmentScorecardTemplate.Status.DRAFT:
            errors["template"] = "Published or archived scorecards cannot be edited. Create a new version instead."
        if self.is_required and not self.rubric.strip():
            errors["rubric"] = "Required criteria need rubric guidance."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.template_id:
            template_status = RecruitmentScorecardTemplate.objects.filter(pk=self.template_id).values_list(
                "status", flat=True
            ).first()
            if template_status and template_status != RecruitmentScorecardTemplate.Status.DRAFT:
                raise ValidationError("Published or archived scorecards cannot be edited.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.template_id and self.template.status != RecruitmentScorecardTemplate.Status.DRAFT:
            raise ValidationError("Published or archived scorecards cannot be edited.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.template} · {self.label}"


class RecruitmentInterviewPanel(TimeStampedModel):
    """One interview review round with a frozen scorecard rubric."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        WAITING_INPUTS = "waiting_inputs", "Waiting for Interviewer Inputs"
        READY_FOR_REVIEW = "ready_for_review", "Ready for Review"
        FINALIZED = "finalized", "Finalized"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="recruitment_interview_panels")
    application = models.ForeignKey(
        RecruitmentApplication,
        on_delete=models.PROTECT,
        related_name="scorecard_panels",
    )
    interview = models.ForeignKey(
        RecruitmentInterview,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="scorecard_panels",
    )
    template = models.ForeignKey(
        RecruitmentScorecardTemplate,
        on_delete=models.PROTECT,
        related_name="interview_panels",
    )
    name = models.CharField(max_length=160)
    panel_chair = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="recruitment_scorecard_chairs",
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    shared_note = models.TextField(blank=True)
    finalized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="recruitment_scorecard_finalized_panels",
    )
    finalized_at = models.DateTimeField(blank=True, null=True, editable=False)
    cancel_reason = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["application", "template"],
                condition=models.Q(status__in=["draft", "waiting_inputs", "ready_for_review"]),
                name="unique_active_recruit_interview_panel",
            ),
        ]
        indexes = [
            models.Index(fields=["company", "status", "created_at"], name="hr_recruit_panel_status_idx"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.application_id and self.company_id and self.application.company_id != self.company_id:
            errors["application"] = "Application must belong to the panel company."
        if self.interview_id and self.application_id and self.interview.application_id != self.application_id:
            errors["interview"] = "Interview must belong to the panel application."
        if self.template_id and self.company_id and self.template.company_id != self.company_id:
            errors["template"] = "Scorecard template must belong to the panel company."
        if self.template_id and self.template.status != RecruitmentScorecardTemplate.Status.ACTIVE:
            errors["template"] = "Only an active scorecard template can be used for an interview panel."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        is_new = self.pk is None
        if is_new and self.template.status != RecruitmentScorecardTemplate.Status.ACTIVE:
            raise ValidationError("Only an active scorecard template can be used for an interview panel.")
        if self.pk:
            previous_status = type(self).objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if (
                previous_status is not None
                and previous_status != self.status
                and not getattr(self, "_panel_status_transition", False)
            ):
                raise ValidationError({"status": "Use a scorecard panel workflow action to change the status."})
            if previous_status in {self.Status.FINALIZED, self.Status.CANCELLED}:
                raise ValidationError("Finalized or cancelled scorecard panels are immutable.")
        super().save(*args, **kwargs)
        if is_new and not self.criteria.exists():
            source_rows = list(
                self.template.criteria.order_by("sequence", "pk").values(
                    "sequence", "label", "weight", "minimum_score", "is_required", "rubric", "id"
                )
            )
            RecruitmentInterviewPanelCriterion.objects.bulk_create([
                RecruitmentInterviewPanelCriterion(
                    panel=self,
                    source_criterion_id=row["id"],
                    sequence=row["sequence"],
                    label=row["label"],
                    weight=row["weight"],
                    minimum_score=row["minimum_score"],
                    is_required=row["is_required"],
                    rubric=row["rubric"],
                    company_id=self.company_id,
                )
                for row in source_rows
            ])

    def __str__(self):
        return f"{self.name} · {self.application}"


class RecruitmentInterviewPanelCriterion(TimeStampedModel):
    """Frozen copy of one template criterion used by a panel."""

    panel = models.ForeignKey(RecruitmentInterviewPanel, on_delete=models.CASCADE, related_name="criteria")
    source_criterion = models.ForeignKey(
        RecruitmentScorecardCriterion,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="panel_snapshots",
    )
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="recruitment_panel_criteria")
    sequence = models.PositiveIntegerField(default=10)
    label = models.CharField(max_length=160)
    weight = models.PositiveSmallIntegerField(default=0, validators=[MaxValueValidator(100)])
    minimum_score = models.PositiveSmallIntegerField(blank=True, null=True, validators=[MinValueValidator(1), MaxValueValidator(5)])
    is_required = models.BooleanField(default=True)
    rubric = models.TextField(blank=True)

    class Meta:
        ordering = ["panel", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["panel", "label"], name="unique_recruit_panel_criterion"),
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            panel_status = RecruitmentInterviewPanel.objects.filter(pk=self.panel_id).values_list(
                "status", flat=True
            ).first()
            if panel_status in {
                RecruitmentInterviewPanel.Status.WAITING_INPUTS,
                RecruitmentInterviewPanel.Status.READY_FOR_REVIEW,
                RecruitmentInterviewPanel.Status.FINALIZED,
                RecruitmentInterviewPanel.Status.CANCELLED,
            }:
                raise ValidationError("A panel rubric cannot be edited after interviewer inputs start.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        panel_status = RecruitmentInterviewPanel.objects.filter(pk=self.panel_id).values_list(
            "status", flat=True
        ).first()
        if panel_status != RecruitmentInterviewPanel.Status.DRAFT:
            raise ValidationError("A panel rubric cannot be deleted after interviewer inputs start.")
        return super().delete(*args, **kwargs)


class RecruitmentInterviewPanelMember(TimeStampedModel):
    """One interviewer slot on a scorecard panel."""

    class ParticipationStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        SUBMITTED = "submitted", "Submitted"
        SKIPPED = "skipped", "Skipped"
        NOT_ATTENDED = "not_attended", "Not Attended"
        EXCUSED = "excused", "Excused"

    panel = models.ForeignKey(RecruitmentInterviewPanel, on_delete=models.CASCADE, related_name="members")
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="recruitment_panel_members")
    interviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="recruitment_scorecard_memberships",
    )
    is_required = models.BooleanField(default=True)
    participation_status = models.CharField(max_length=20, choices=ParticipationStatus.choices, default=ParticipationStatus.PENDING)
    participation_reason = models.TextField(blank=True)

    class Meta:
        ordering = ["panel", "interviewer_id", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["panel", "interviewer"], name="unique_recruit_panel_member"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.panel_id and self.company_id and self.panel.company_id != self.company_id:
            errors["company"] = "Panel member company must match the panel company."
        if self.participation_status in {
            self.ParticipationStatus.SKIPPED,
            self.ParticipationStatus.NOT_ATTENDED,
            self.ParticipationStatus.EXCUSED,
        } and not self.participation_reason.strip():
            errors["participation_reason"] = "A reason is required for this participation status."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.panel_id:
            panel_status = RecruitmentInterviewPanel.objects.filter(pk=self.panel_id).values_list(
                "status", flat=True
            ).first()
            if panel_status in {RecruitmentInterviewPanel.Status.FINALIZED, RecruitmentInterviewPanel.Status.CANCELLED}:
                raise ValidationError("Finalized or cancelled panels cannot change interviewer membership.")
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.panel} · {self.interviewer}"


class RecruitmentInterviewEvaluation(TimeStampedModel):
    """One interviewer evaluation, submitted independently from other members."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        SUBMITTED = "submitted", "Submitted"

    class Recommendation(models.TextChoices):
        STRONG_HIRE = "strong_hire", "Strong Hire"
        HIRE = "hire", "Hire"
        LEAN_HIRE = "lean_hire", "Lean Hire"
        LEAN_NO_HIRE = "lean_no_hire", "Lean No Hire"
        NO_HIRE = "no_hire", "No Hire"

    panel = models.ForeignKey(RecruitmentInterviewPanel, on_delete=models.CASCADE, related_name="evaluations")
    member = models.OneToOneField(RecruitmentInterviewPanelMember, on_delete=models.PROTECT, related_name="evaluation")
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="recruitment_interview_evaluations")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    recommendation = models.CharField(max_length=20, choices=Recommendation.choices, blank=True)
    overall_note = models.TextField(blank=True)
    submitted_at = models.DateTimeField(blank=True, null=True, editable=False)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(fields=["company", "status", "created_at"], name="hr_recruit_eval_status_idx"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.panel_id and self.member_id and self.member.panel_id != self.panel_id:
            errors["member"] = "Evaluation member must belong to the selected panel."
        if self.panel_id and self.company_id and self.panel.company_id != self.company_id:
            errors["company"] = "Evaluation company must match the panel company."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk:
            previous_status = type(self).objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if previous_status == self.Status.SUBMITTED and not getattr(self, "_evaluation_status_transition", False):
                raise ValidationError("Submitted evaluations are immutable until a reopen workflow exists.")
            if self.panel.status in {
                RecruitmentInterviewPanel.Status.FINALIZED,
                RecruitmentInterviewPanel.Status.CANCELLED,
            }:
                raise ValidationError("Finalized or cancelled panels cannot change evaluations.")
        return super().save(*args, **kwargs)

    def weighted_score(self):
        lines = list(self.lines.select_related("criterion"))
        scored = [line for line in lines if line.score is not None]
        denominator = sum(line.criterion.weight for line in scored)
        if not denominator:
            return None
        numerator = sum(Decimal(line.score) * Decimal(line.criterion.weight) for line in scored)
        return (numerator / Decimal(denominator)).quantize(Decimal("0.01"))

    def __str__(self):
        return f"{self.panel} · {self.member.interviewer}"


class RecruitmentInterviewEvaluationLine(TimeStampedModel):
    """One criterion result inside one interviewer evaluation."""

    class ScoreState(models.TextChoices):
        NOT_OBSERVED = "not_observed", "Not Observed"
        NOT_APPLICABLE = "not_applicable", "Not Applicable"
        RECUSED = "recused", "Recused"

    evaluation = models.ForeignKey(RecruitmentInterviewEvaluation, on_delete=models.CASCADE, related_name="lines")
    criterion = models.ForeignKey(RecruitmentInterviewPanelCriterion, on_delete=models.PROTECT, related_name="evaluation_lines")
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="recruitment_evaluation_lines")
    score = models.PositiveSmallIntegerField(blank=True, null=True, validators=[MinValueValidator(1), MaxValueValidator(5)])
    score_state = models.CharField(max_length=20, choices=ScoreState.choices, blank=True)
    note = models.TextField(blank=True)

    class Meta:
        ordering = ["criterion__sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["evaluation", "criterion"], name="unique_recruit_evaluation_line"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.evaluation_id and self.criterion_id and self.criterion.panel_id != self.evaluation.panel_id:
            errors["criterion"] = "Evaluation criterion must belong to the evaluation panel."
        if self.evaluation_id and self.company_id and self.evaluation.company_id != self.company_id:
            errors["company"] = "Evaluation line company must match the evaluation company."
        if self.score is not None and self.score_state:
            errors["score_state"] = "Choose a numeric score or a score state, not both."
        if self.score is None and not self.score_state:
            errors["score"] = "Enter a score or choose a score state."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.evaluation.status == RecruitmentInterviewEvaluation.Status.SUBMITTED:
            raise ValidationError("Submitted evaluations are immutable.")
        if self.evaluation.panel.status in {
            RecruitmentInterviewPanel.Status.FINALIZED,
            RecruitmentInterviewPanel.Status.CANCELLED,
        }:
            raise ValidationError("Finalized or cancelled panels cannot change evaluation lines.")
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.evaluation} · {self.criterion.label}"


class Appraisal(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        IN_REVIEW = "in_review", "In Review"
        COMPLETED = "completed", "Completed"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="appraisals")
    review_date = models.DateField(default=timezone.localdate)
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="employee_appraisals")
    score = models.DecimalField(max_digits=4, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(5)])
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    strengths = models.TextField(blank=True)
    development_plan = models.TextField(blank=True)

    class Meta:
        ordering = ["-review_date", "employee__name"]

    def __str__(self):
        return f"{self.employee} · {self.review_date}"


class BusinessUnit(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="business_units")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    manager = models.ForeignKey(Employee, on_delete=models.SET_NULL, blank=True, null=True, related_name="managed_business_units")
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_business_unit_code_per_company")]

    def __str__(self):
        return f"{self.code} - {self.name}"


class WorkLocation(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="work_locations")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    address = models.TextField(blank=True)
    latitude = models.DecimalField(max_digits=10, decimal_places=7, blank=True, null=True)
    longitude = models.DecimalField(max_digits=10, decimal_places=7, blank=True, null=True)
    radius_meters = models.PositiveIntegerField(
        default=0,
        help_text="Attendance geofence radius in meters; zero records GPS without restricting distance.",
    )
    timezone = models.CharField(max_length=60, default="Asia/Jakarta")
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_work_location_code_per_company")]

    def __str__(self):
        return f"{self.code} - {self.name}"

    def clean(self):
        super().clean()
        errors = {}
        if (self.latitude is None) != (self.longitude is None):
            errors["latitude"] = "Latitude and longitude must be supplied together."
        if self.latitude is not None and not -90 <= self.latitude <= 90:
            errors["latitude"] = "Latitude must be between -90 and 90."
        if self.longitude is not None and not -180 <= self.longitude <= 180:
            errors["longitude"] = "Longitude must be between -180 and 180."
        if self.radius_meters and (self.latitude is None or self.longitude is None):
            errors["radius_meters"] = "Coordinates are required when a geofence radius is configured."
        if errors:
            raise ValidationError(errors)


class JobPosition(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="job_positions")
    department = models.ForeignKey(Department, on_delete=models.SET_NULL, blank=True, null=True, related_name="job_positions")
    recruitment_pipeline = models.ForeignKey(
        RecruitmentPipeline,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="job_positions",
    )
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    planned_headcount = models.PositiveIntegerField(default=1)
    description = models.TextField(blank=True)
    active = models.BooleanField(default=True)
    recruitment_enabled = models.BooleanField(default=False)
    portal_slug = models.SlugField(max_length=140, blank=True, default="")
    portal_published_at = models.DateTimeField(blank=True, null=True)
    portal_deadline = models.DateField(blank=True, null=True)
    portal_featured = models.BooleanField(default=False)
    portal_description = models.TextField(blank=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_job_position_code_per_company"),
            models.UniqueConstraint(
                fields=["company", "portal_slug"],
                condition=~models.Q(portal_slug=""),
                name="unique_job_position_portal_slug_per_company",
            ),
        ]
        indexes = [
            models.Index(
                fields=["company", "active", "recruitment_enabled", "portal_published_at"],
                name="hr_job_portal_publish_idx",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.portal_published_at and not self.recruitment_enabled:
            errors["recruitment_enabled"] = "Enable recruitment before publishing a portal vacancy."
        if self.portal_published_at and not self.portal_slug:
            errors["portal_slug"] = "A portal slug is required for a published vacancy."
        if self.recruitment_pipeline_id and self.recruitment_pipeline.company_id != self.company_id:
            errors["recruitment_pipeline"] = "Recruitment pipeline must belong to the job position company."
        if self.portal_deadline and self.portal_published_at and self.portal_deadline < self.portal_published_at.date():
            errors["portal_deadline"] = "Portal deadline cannot be before the publish date."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.portal_slug or self.recruitment_enabled or self.portal_published_at:
            self.portal_slug = slugify(self.portal_slug or self.code)[:140]
        return super().save(*args, **kwargs)

    @property
    def is_portal_published(self):
        now = timezone.now()
        return bool(
            self.active
            and self.recruitment_enabled
            and self.portal_slug
            and self.portal_published_at
            and self.portal_published_at <= now
            and (not self.portal_deadline or self.portal_deadline >= timezone.localdate())
        )

    @property
    def public_description(self):
        return self.portal_description or self.description

    def __str__(self):
        return f"{self.code} - {self.name}"


class EmployeeGrade(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="employee_grades")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=100)
    rank = models.PositiveIntegerField(default=1)
    minimum_salary = models.DecimalField(max_digits=18, decimal_places=2, blank=True, null=True)
    maximum_salary = models.DecimalField(max_digits=18, decimal_places=2, blank=True, null=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["rank", "name"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_employee_grade_code_per_company")]

    def __str__(self):
        return f"{self.code} - {self.name}"

    def clean(self):
        super().clean()
        if (
            self.minimum_salary is not None
            and self.maximum_salary is not None
            and self.maximum_salary < self.minimum_salary
        ):
            raise ValidationError({"maximum_salary": "Maximum salary must be greater than or equal to minimum salary."})


class Skill(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="hr_skills")
    name = models.CharField(max_length=120)
    category = models.CharField(max_length=80, blank=True)
    description = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["category", "name"]
        constraints = [models.UniqueConstraint(fields=["company", "name"], name="unique_hr_skill_name_per_company")]

    def __str__(self):
        return self.name


class DocumentType(TimeStampedModel):
    class Category(models.TextChoices):
        IDENTITY = "identity", "Identity Document"
        LEGAL = "legal", "Legal Document"
        TAX = "tax", "Tax Document"
        EMPLOYMENT = "employment", "Employment Document"
        MEDICAL = "medical", "Medical Document"

    class NotifyFrequency(models.TextChoices):
        WEEKLY = "weekly", "Weekly"
        MONTHLY = "monthly", "Monthly"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="employee_document_types")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=100)
    category = models.CharField(max_length=20, choices=Category.choices, blank=True)
    mandatory = models.BooleanField(default=False)
    has_expiry = models.BooleanField(default=False)
    expiry_notification_days = models.PositiveIntegerField(blank=True, null=True)
    notify_frequency = models.CharField(max_length=12, choices=NotifyFrequency.choices, blank=True)
    notify_employee = models.BooleanField(default=False)
    notify_manager = models.BooleanField(default=False)
    notified_employees = models.ManyToManyField(
        Employee,
        blank=True,
        related_name="document_notification_types",
    )
    allow_multiple_versions = models.BooleanField(default=False)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_document_type_code_per_company"),
            models.UniqueConstraint(fields=["company", "name"], name="unique_document_type_name_per_company"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.has_expiry:
            if not self.expiry_notification_days:
                errors["expiry_notification_days"] = "Notify Before (Days) is required and must be greater than 0."
            if not self.notify_frequency:
                errors["notify_frequency"] = "Notify Frequency is required."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.code} - {self.name}"


class EmployeeDocumentSequence(TimeStampedModel):
    """Company-scoped HMX DOC sequence, locked during exact-record creation."""

    company = models.OneToOneField(
        Company,
        on_delete=models.CASCADE,
        related_name="employee_document_sequence",
    )
    next_number = models.PositiveBigIntegerField(default=1)

    def __str__(self):
        return f"{self.company} - {self.next_number}"


class HRYear(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="hr_years")
    name = models.CharField(max_length=80)
    date_start = models.DateField()
    date_end = models.DateField()
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-date_start"]
        constraints = [models.UniqueConstraint(fields=["company", "name"], name="unique_hr_year_name_per_company")]

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.date_end < self.date_start:
            raise ValidationError({"date_end": "End date must be on or after start date."})

    def __str__(self):
        return self.name


class CompanyHoliday(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="company_holidays")
    name = models.CharField(max_length=120)
    holiday_date = models.DateField()
    recurring = models.BooleanField(default=False)
    paid = models.BooleanField(default=True)

    class Meta:
        ordering = ["-holiday_date", "name"]
        constraints = [models.UniqueConstraint(fields=["company", "holiday_date", "name"], name="unique_company_holiday")]

    def __str__(self):
        return f"{self.holiday_date} - {self.name}"


class EmployeeChangeRequest(TimeStampedModel):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="change_requests")
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="requested_employee_changes",
        editable=False,
    )
    field_name = models.CharField(max_length=80, blank=True)
    current_value = models.TextField(blank=True)
    requested_value = models.TextField(blank=True)
    effective_date = models.DateField(default=timezone.localdate)
    reason = models.TextField(blank=True)
    attachment_name = models.CharField(max_length=255, blank=True, editable=False)
    attachment_content_type = models.CharField(max_length=120, blank=True, editable=False)
    attachment_content = models.BinaryField(blank=True, null=True, editable=False)
    status = models.CharField(max_length=16, choices=ApprovalStatus.choices, default=ApprovalStatus.DRAFT)
    approver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="employee_change_approvals")
    submitted_at = models.DateTimeField(blank=True, null=True, editable=False)
    approved_at = models.DateTimeField(blank=True, null=True, editable=False)
    cancelled_at = models.DateTimeField(blank=True, null=True, editable=False)
    rejection_reason = models.TextField(blank=True, editable=False)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["employee", "status", "effective_date"], name="hr_emp_change_status_idx")]

    def delete(self, *args, **kwargs):
        if self.status != ApprovalStatus.DRAFT:
            raise ValidationError("Only a draft employee change request can be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.employee} - {self.field_name or 'relationship details'}"


class EmployeeChangeRequestLine(TimeStampedModel):
    request = models.ForeignKey(EmployeeChangeRequest, on_delete=models.CASCADE, related_name="change_lines")
    field_name = models.CharField(max_length=80)
    current_value = models.TextField(blank=True)
    requested_value = models.TextField(blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["request", "field_name"],
                name="unique_employee_change_request_field",
            )
        ]

    def clean(self):
        super().clean()
        if self.request_id and self.request.status != ApprovalStatus.DRAFT:
            raise ValidationError("Employee change details can only be changed while the request is a draft.")

    def delete(self, *args, **kwargs):
        if self.request.status != ApprovalStatus.DRAFT:
            raise ValidationError("Employee change details can only be deleted while the request is a draft.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.request} - {self.field_name}"


class EmployeeChangeRequestDetailBase(TimeStampedModel):
    """Shared draft lock for typed one-to-many employee change details."""

    source_field_name = None

    class Meta:
        abstract = True

    def clean(self):
        super().clean()
        if self.request_id and self.request.status != ApprovalStatus.DRAFT:
            raise ValidationError("Employee change details can only be changed while the request is a draft.")
        source = getattr(self, self.source_field_name, None) if self.source_field_name else None
        if source and self.request_id and source.employee_id != self.request.employee_id:
            raise ValidationError("The source relationship must belong to the request employee.")

    def delete(self, *args, **kwargs):
        if self.request.status != ApprovalStatus.DRAFT:
            raise ValidationError("Employee change details can only be deleted while the request is a draft.")
        return super().delete(*args, **kwargs)


class EmployeeAddressChange(EmployeeChangeRequestDetailBase):
    source_field_name = "source_address"
    request = models.ForeignKey(EmployeeChangeRequest, on_delete=models.CASCADE, related_name="address_changes")
    source_address = models.ForeignKey(
        "EmployeeAddress",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        editable=False,
        related_name="change_drafts",
    )
    address_type = models.CharField(
        max_length=16,
        choices=(
            ("current", "Current Address"),
            ("identity", "Identity Address"),
            ("home", "Home"),
            ("domicile", "Domicile"),
            ("emergency", "Emergency"),
        ),
        default="current",
    )
    address = models.TextField(blank=True)
    city = models.CharField(max_length=100, blank=True)
    province = models.CharField(max_length=100, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    phone = models.CharField(max_length=50, blank=True)
    primary = models.BooleanField(default=False)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["request", "source_address"],
                condition=models.Q(source_address__isnull=False),
                name="unique_employee_address_change_source",
            )
        ]

    def __str__(self):
        return f"{self.request} - {self.get_address_type_display()}"


class EmployeeEmergencyContactChange(EmployeeChangeRequestDetailBase):
    source_field_name = "source_contact"
    request = models.ForeignKey(EmployeeChangeRequest, on_delete=models.CASCADE, related_name="emergency_contact_changes")
    source_contact = models.ForeignKey(
        "EmployeeEmergencyContact",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        editable=False,
        related_name="change_drafts",
    )
    name = models.CharField(max_length=255)
    phone = models.CharField(max_length=50, blank=True)
    relationship = models.CharField(max_length=80, blank=True)
    address = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["request", "source_contact"],
                condition=models.Q(source_contact__isnull=False),
                name="unique_employee_emergency_change_source",
            )
        ]

    def __str__(self):
        return f"{self.request} - {self.name}"


class EmployeeBankAccountChange(EmployeeChangeRequestDetailBase):
    source_field_name = "source_account"
    request = models.ForeignKey(EmployeeChangeRequest, on_delete=models.CASCADE, related_name="bank_account_changes")
    source_account = models.ForeignKey(
        "EmployeeBankAccount",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        editable=False,
        related_name="change_drafts",
    )
    bank_name = models.CharField(max_length=160)
    bic = models.CharField(max_length=50, blank=True)
    bank_unit = models.CharField(max_length=255, blank=True)
    account_number = models.CharField(max_length=50, blank=True)
    account_holder = models.CharField(max_length=255, blank=True)
    primary = models.BooleanField(default=False)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["request", "source_account"],
                condition=models.Q(source_account__isnull=False),
                name="unique_employee_bank_change_source",
            )
        ]

    def __str__(self):
        return f"{self.request} - {self.bank_name}"


class EmployeeDependentChange(EmployeeChangeRequestDetailBase):
    source_field_name = "source_dependent"
    request = models.ForeignKey(EmployeeChangeRequest, on_delete=models.CASCADE, related_name="dependent_changes")
    source_dependent = models.ForeignKey(
        "EmployeeDependent",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        editable=False,
        related_name="change_drafts",
    )
    name = models.CharField(max_length=255)
    relationship = models.CharField(max_length=80, blank=True)
    gender = models.CharField(max_length=16, choices=Employee.Gender.choices)
    contact = models.CharField(max_length=50, blank=True)
    birth_date = models.DateField(blank=True, null=True)
    age = models.PositiveSmallIntegerField(blank=True, null=True)
    education = models.CharField(max_length=255, blank=True)
    occupation = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["request", "source_dependent"],
                condition=models.Q(source_dependent__isnull=False),
                name="unique_employee_dependent_change_source",
            )
        ]

    def __str__(self):
        return f"{self.request} - {self.name}"


class EmployeeEducationChange(EmployeeChangeRequestDetailBase):
    source_field_name = "source_education"
    class Certificate(models.TextChoices):
        GRADUATE = "graduate", "Graduate"
        BACHELOR = "bachelor", "Bachelor"
        MASTER = "master", "Master"
        DOCTOR = "doctor", "Doctor"
        OTHER = "other", "Other"

    request = models.ForeignKey(EmployeeChangeRequest, on_delete=models.CASCADE, related_name="education_changes")
    source_education = models.ForeignKey(
        "EmployeeEducation",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        editable=False,
        related_name="change_drafts",
    )
    certificate = models.CharField(max_length=50, choices=Certificate.choices)
    study_field = models.CharField(max_length=255, blank=True)
    school = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=255, blank=True)
    graduation_year = models.CharField(max_length=4, blank=True)
    gpa = models.DecimalField(max_digits=5, decimal_places=2, blank=True, null=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["request", "source_education"],
                condition=models.Q(source_education__isnull=False),
                name="unique_employee_education_change_source",
            )
        ]

    def __str__(self):
        return f"{self.request} - {self.get_certificate_display()}"


class EmployeeChangeRequestHistory(TimeStampedModel):
    request = models.ForeignKey(EmployeeChangeRequest, on_delete=models.PROTECT, related_name="change_history")
    field_name = models.CharField(max_length=80)
    field_label = models.CharField(max_length=120)
    value_before = models.TextField(blank=True)
    value_after = models.TextField(blank=True)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="submitted_employee_change_history",
    )
    applied_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["request", "field_name"],
                name="unique_employee_change_history_field",
            )
        ]

    def __str__(self):
        return f"{self.request} - {self.field_label}"

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Submitted employee change history is immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Submitted employee change history cannot be deleted.")


class EmployeeChangeRelationHistory(TimeStampedModel):
    class RelationType(models.TextChoices):
        ADDRESS = "address", "Addresses"
        EMERGENCY_CONTACT = "emergency_contact", "Emergency Contacts"
        BANK_ACCOUNT = "bank_account", "Bank Accounts"
        DEPENDENT = "dependent", "Dependents"
        EDUCATION = "education", "Education"

    request = models.ForeignKey(EmployeeChangeRequest, on_delete=models.PROTECT, related_name="relation_history")
    relation_type = models.CharField(max_length=32, choices=RelationType.choices)
    value_before = models.JSONField(default=list)
    value_after = models.JSONField(default=list)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="submitted_employee_relation_change_history",
    )
    applied_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["request", "relation_type"],
                name="unique_employee_relation_change_history",
            )
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Submitted employee relation history is immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Submitted employee relation history cannot be deleted.")

    def __str__(self):
        return f"{self.request} - {self.get_relation_type_display()}"


class EmployeeDocument(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"
        EXPIRED = "expired", "Expired"
        REPLACED = "replaced", "Replaced"
        ARCHIVED = "archived", "Archived"

    class DocumentStatus(models.TextChoices):
        VALID = "valid", "Active & Valid"
        EXPIRING = "expiring", "Expiring Soon"
        EXPIRED = "expired", "Expired"
        ARCHIVED = "archived", "Archived"

    class ComplianceStatus(models.TextChoices):
        COMPLIANT = "compliant", "Compliant"
        NON_COMPLIANT = "non_compliant", "Non-Compliant"
        NOT_REQUIRED = "not_required", "Not Required"

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="employee_documents",
        editable=False,
    )
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="documents")
    document_type = models.ForeignKey(DocumentType, on_delete=models.PROTECT, related_name="employee_documents")
    name = models.CharField(max_length=255, blank=True)
    document_code = models.CharField(max_length=50, blank=True, editable=False)
    document_number = models.CharField(max_length=80, blank=True)
    category = models.CharField(max_length=20, blank=True, editable=False)
    department = models.ForeignKey(
        Department,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="employee_documents",
        editable=False,
    )
    job_position = models.ForeignKey(
        "JobPosition",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="employee_documents",
        editable=False,
    )
    version = models.PositiveIntegerField(default=1, editable=False)
    parent_document = models.ForeignKey(
        "self", on_delete=models.PROTECT, blank=True, null=True,
        related_name="subsequent_versions", editable=False,
    )
    issued_date = models.DateField(blank=True, null=True)
    expiry_date = models.DateField(blank=True, null=True)
    attachment_url = models.URLField(blank=True)
    attachment_name = models.CharField(max_length=255, blank=True, editable=False)
    attachment_content_type = models.CharField(max_length=120, blank=True, editable=False)
    attachment_content = models.BinaryField(blank=True, null=True, editable=False)
    attachment_checksum = models.CharField(max_length=64, blank=True, editable=False)
    verified = models.BooleanField(default=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE)
    document_status = models.CharField(
        max_length=16,
        choices=DocumentStatus.choices,
        default=DocumentStatus.VALID,
        editable=False,
    )
    compliance_status = models.CharField(
        max_length=20,
        choices=ComplianceStatus.choices,
        default=ComplianceStatus.NOT_REQUIRED,
        editable=False,
    )
    is_compliant = models.BooleanField(default=True, editable=False)
    expiry_window_start = models.DateField(blank=True, null=True, editable=False)
    next_notification_date = models.DateField(blank=True, null=True, editable=False)
    last_notification_date = models.DateField(blank=True, null=True, editable=False)
    is_latest_version = models.BooleanField(default=True, editable=False)
    active = models.BooleanField(default=True)
    replaced_by = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="replaces",
    )
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["employee__name", "document_type__name"]
        indexes = [
            models.Index(fields=["status", "expiry_date", "id"], name="hr_document_expiry_idx"),
            models.Index(
                fields=["company", "active", "document_status", "expiry_date", "id"],
                name="hr_document_compliance_idx",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "document_code"],
                condition=~models.Q(document_code=""),
                name="unique_employee_document_code_company",
            ),
            models.UniqueConstraint(
                fields=["employee", "document_type", "attachment_checksum"],
                condition=~models.Q(attachment_checksum=""),
                name="unique_employee_document_content",
            ),
        ]

    @property
    def days_to_expiry(self):
        if not self.expiry_date:
            return None
        return (self.expiry_date - timezone.localdate()).days

    def _sync_parity_fields(self, *, today=None):
        today = today or timezone.localdate()
        if self.employee_id:
            self.company_id = self.employee.company_id
            self.department_id = self.employee.department_record_id
            self.job_position_id = self.employee.job_position_id
        if self.document_type_id:
            self.category = self.document_type.category
            if not self.name and self.employee_id:
                self.name = f"{self.employee.name} - {self.document_type.name}"
            if self.expiry_date and self.document_type.expiry_notification_days:
                self.expiry_window_start = self.expiry_date - timedelta(
                    days=self.document_type.expiry_notification_days
                )
                if self.last_notification_date is None:
                    self.next_notification_date = self.expiry_window_start
            else:
                self.expiry_window_start = None
                self.next_notification_date = None

        if self.status == self.Status.ARCHIVED or not self.active:
            self.document_status = self.DocumentStatus.ARCHIVED
        elif self.status == self.Status.EXPIRED or (self.expiry_date and self.expiry_date < today):
            self.document_status = self.DocumentStatus.EXPIRED
        elif (
            self.status == self.Status.ACTIVE
            and self.expiry_date
            and self.document_type_id
            and (self.expiry_date - today).days <= (self.document_type.expiry_notification_days or 0)
        ):
            self.document_status = self.DocumentStatus.EXPIRING
        else:
            self.document_status = self.DocumentStatus.VALID

        if self.document_type_id and not self.document_type.mandatory:
            self.is_compliant = True
            self.compliance_status = self.ComplianceStatus.NOT_REQUIRED
        elif self.status == self.Status.ACTIVE and self.document_status in {
            self.DocumentStatus.VALID,
            self.DocumentStatus.EXPIRING,
        }:
            self.is_compliant = True
            self.compliance_status = self.ComplianceStatus.COMPLIANT
        else:
            self.is_compliant = False
            self.compliance_status = self.ComplianceStatus.NON_COMPLIANT

    def clean(self):
        super().clean()
        self._sync_parity_fields()
        if self.employee_id and self.document_type_id and self.employee.company_id != self.document_type.company_id:
            raise ValidationError({"document_type": "The document type must belong to the employee company."})
        if self.issued_date and self.issued_date > timezone.localdate():
            raise ValidationError({"issued_date": "The issue date cannot be in the future."})
        if self.issued_date and self.expiry_date and self.expiry_date <= self.issued_date:
            raise ValidationError({"expiry_date": "Expiry must be after the issue date."})
        if self.document_type_id and self.document_type.has_expiry and not self.expiry_date:
            raise ValidationError({"expiry_date": "This document type requires an expiry date."})

    def save(self, *args, **kwargs):
        self._sync_parity_fields()
        update_fields = kwargs.get("update_fields")
        parity_fields = {
            "company", "name", "category", "department", "job_position",
            "document_status", "compliance_status", "is_compliant",
            "expiry_window_start", "next_notification_date", "active",
        }
        if update_fields:
            kwargs["update_fields"] = set(update_fields) | parity_fields
        if self._state.adding:
            with transaction.atomic():
                Employee.objects.select_for_update().get(pk=self.employee_id)
                Company.objects.select_for_update().get(pk=self.company_id)
                if not self.document_code:
                    sequence, _created = EmployeeDocumentSequence.objects.get_or_create(company_id=self.company_id)
                    number = sequence.next_number
                    sequence.next_number += 1
                    sequence.save(update_fields=["next_number", "updated_at"])
                    now = timezone.localdate()
                    self.document_code = f"DOC/EMP/{now.year:04d}/{now.month:02d}/{number:03d}"
                previous = None
                if not self.document_type.allow_multiple_versions:
                    previous = (
                        EmployeeDocument.objects.select_for_update(of=("self",))
                        .filter(
                            employee_id=self.employee_id,
                            document_type_id=self.document_type_id,
                            active=True,
                            is_latest_version=True,
                        )
                        .order_by("-version", "-pk")
                        .first()
                    )
                replaces_previous = bool(previous and (self.attachment_name or self.attachment_url))
                if previous:
                    self.parent_document = previous
                    self.version = previous.version + 1
                    self.name = f"{previous.employee.name} - {previous.document_type.name} v.{self.version}"
                    self.is_latest_version = replaces_previous
                saved = super().save(*args, **kwargs)
                if replaces_previous:
                    EmployeeDocument.objects.filter(pk=previous.pk).update(
                        status=self.Status.REPLACED,
                        document_status=self.DocumentStatus.VALID,
                        is_compliant=not previous.document_type.mandatory,
                        compliance_status=(
                            self.ComplianceStatus.NOT_REQUIRED
                            if not previous.document_type.mandatory
                            else self.ComplianceStatus.NON_COMPLIANT
                        ),
                        is_latest_version=False,
                        replaced_by_id=self.pk,
                        updated_at=timezone.now(),
                    )
                    EmployeeDocumentHistory.objects.create(
                        document=previous,
                        action="replace",
                        previous_status=self.Status.ACTIVE,
                        new_status=self.Status.REPLACED,
                        actor=None,
                        note=f"Replaced by document {self.pk}",
                    )
                return saved
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status == self.Status.ACTIVE:
            raise ValidationError("Active employee documents cannot be deleted. Archive the document first.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.employee} - {self.document_type}"


class EmployeeDocumentNotification(TimeStampedModel):
    class RecipientRole(models.TextChoices):
        EMPLOYEE = "employee", "Employee"
        MANAGER = "manager", "Manager"
        DELEGATE = "delegate", "Specific Employee"

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        PROCESSING = "processing", "Processing"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"

    document = models.ForeignKey(
        EmployeeDocument,
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    recipient_email = models.EmailField()
    recipient_role = models.CharField(max_length=12, choices=RecipientRole.choices)
    scheduled_for = models.DateField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.QUEUED)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.TextField(blank=True)
    sent_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        ordering = ["scheduled_for", "pk"]
        indexes = [
            models.Index(
                fields=["status", "scheduled_for", "id"],
                name="hr_doc_notify_queue_idx",
            )
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["document", "recipient_email", "scheduled_for"],
                name="unique_employee_document_notification",
            )
        ]

    def __str__(self):
        return f"{self.document} - {self.recipient_email}"


class EmployeeDisciplinary(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        CONFIRMED = "confirmed", "On Going"
        EXPIRED = "expired", "Expired"
        CANCELLED = "cancelled", "Cancelled"
        SUPERSEDED = "superseded", "Superseded"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="disciplinary_cases")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="disciplinary_cases")
    reference = models.CharField(max_length=64, blank=True, null=True)
    incident_date = models.DateField()
    violation = models.CharField(max_length=160)
    stage = models.ForeignKey(
        "DisciplinaryStage",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="cases",
    )
    expiry_date = models.DateField(blank=True, null=True)
    action_taken = models.TextField(blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    notes = models.TextField(blank=True)
    send_email_notification = models.BooleanField(
        default=False,
        help_text="Notify the employee and their supervisor when the case changes state.",
    )
    cancel_reason = models.TextField(blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="cancelled_disciplinary_cases",
    )
    cancelled_at = models.DateTimeField(blank=True, null=True)
    expiry_notified = models.BooleanField(default=False)
    superseded_by = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="superseded_cases",
    )

    class Meta:
        ordering = ["-incident_date", "-pk"]
        indexes = [
            models.Index(
                fields=["company", "status", "expiry_date", "id"],
                name="hr_disc_expiry_idx",
            ),
            models.Index(
                fields=["company", "employee", "status", "id"],
                name="hr_disc_employee_idx",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "reference"],
                name="unique_disciplinary_reference_per_company",
            )
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.employee_id and self.company_id and self.employee.company_id != self.company_id:
            errors["employee"] = "Employee must belong to the disciplinary case company."
        if self.stage_id and self.company_id and self.stage.company_id != self.company_id:
            errors["stage"] = "Disciplinary stage must belong to the disciplinary case company."
        if self.status != self.Status.DRAFT and not self.stage_id:
            errors["stage"] = "Select a disciplinary stage before confirming the case."
        if errors:
            raise ValidationError(errors)

    @property
    def department(self):
        """Expose the HMX list-view department without duplicating employee data."""
        if not self.employee_id:
            return None
        return self.employee.department_record or self.employee.department

    def delete(self, *args, **kwargs):
        if self.status != self.Status.DRAFT:
            raise ValidationError("Only a Draft disciplinary case can be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return self.reference or f"Draft disciplinary #{self.pk or 'new'}"


class EmployeeDisciplinarySequence(TimeStampedModel):
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name="employee_disciplinary_sequences",
    )
    year = models.PositiveIntegerField()
    next_number = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["company__code", "year"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "year"],
                name="unique_employee_disciplinary_sequence",
            )
        ]

    def __str__(self):
        return f"{self.company.code}/{self.year} → {self.next_number}"


class EmployeeDisciplinaryHistory(TimeStampedModel):
    disciplinary = models.ForeignKey(
        EmployeeDisciplinary,
        on_delete=models.CASCADE,
        related_name="history_entries",
    )
    employee = models.ForeignKey(
        Employee,
        on_delete=models.PROTECT,
        related_name="disciplinary_history_entries",
    )
    stage = models.ForeignKey(
        "DisciplinaryStage",
        on_delete=models.PROTECT,
        related_name="history_entries",
    )
    incident_date = models.DateField()
    expiry_date = models.DateField(blank=True, null=True)
    violation = models.CharField(max_length=160)
    status = models.CharField(max_length=16, choices=EmployeeDisciplinary.Status.choices)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="employee_disciplinary_history_entries",
    )

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(
                fields=["employee", "-created_at", "-id"],
                name="hr_disc_history_employee_idx",
            )
        ]

    def __str__(self):
        return f"{self.disciplinary} - {self.get_status_display()}"


class EmployeeChecklist(TimeStampedModel):
    class Lifecycle(models.TextChoices):
        ONBOARDING = "onboarding", "Onboarding"
        OFFBOARDING = "offboarding", "Offboarding"

    class ActivityType(models.TextChoices):
        TO_DO = "to_do", "To Do"
        UPLOAD_DOCUMENT = "upload_document", "Upload Document"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="employee_checklists")
    name = models.CharField(max_length=120)
    lifecycle = models.CharField(max_length=16, choices=Lifecycle.choices)
    description = models.TextField(blank=True)
    responsible_role = models.CharField(max_length=100, blank=True)
    activity_type = models.CharField(
        max_length=20,
        choices=ActivityType.choices,
        default=ActivityType.TO_DO,
    )
    responsible_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="responsible_employee_checklists",
    )
    sequence = models.PositiveIntegerField(default=10)
    requires_evidence = models.BooleanField(default=False)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["lifecycle", "sequence", "name"]
        indexes = [
            models.Index(fields=["company", "lifecycle", "active", "sequence"], name="hr_checklist_active_idx"),
        ]

    def __str__(self):
        return f"{self.get_lifecycle_display()} - {self.name}"

    def delete(self, *args, **kwargs):
        if self.execution_tasks.exists():
            raise ValidationError(
                "This employee checklist is already used in a transaction and cannot be deleted."
            )
        return super().delete(*args, **kwargs)


class EmployeeChecklistTemplate(TimeStampedModel):
    """Reusable HMX-style checklist grouping for either lifecycle."""

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="employee_checklist_templates",
    )
    name = models.CharField(max_length=160)
    lifecycle = models.CharField(max_length=16, choices=EmployeeChecklist.Lifecycle.choices)
    departments = models.ManyToManyField(
        "Department",
        related_name="employee_checklist_templates",
    )
    checklist_lines = models.ManyToManyField(
        EmployeeChecklist,
        related_name="checklist_templates",
    )

    class Meta:
        ordering = ["lifecycle", "name", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "lifecycle", "name"],
                name="unique_lifecycle_checklist_template",
            ),
        ]
        indexes = [
            models.Index(
                fields=["company", "lifecycle", "name"],
                name="hr_lifecycle_template_idx",
            ),
        ]

    def __str__(self):
        return self.name

    @property
    def departments_display(self):
        return ", ".join(department.name for department in self.departments.all()) or "—"

    def clean(self):
        super().clean()
        errors = {}
        if self.pk:
            invalid_departments = self.departments.exclude(company_id=self.company_id)
            if invalid_departments.exists():
                errors["departments"] = "Every department must belong to the template company."
            invalid_lines = self.checklist_lines.exclude(
                company_id=self.company_id,
                lifecycle=self.lifecycle,
            )
            if invalid_lines.exists():
                errors["checklist_lines"] = (
                    "Every checklist line must belong to the template company and lifecycle."
                )
        if errors:
            raise ValidationError(errors)

    def delete(self, *args, **kwargs):
        if self.onboarding_processes.exists() or self.offboarding_processes.exists():
            raise ValidationError(
                "This checklist template is already used in a transaction and cannot be deleted."
            )
        return super().delete(*args, **kwargs)


def _sync_draft_lifecycle_tasks(process, *, lifecycle, relation_field):
    """Regenerate bounded draft snapshots when employee/template changes."""
    task_filter = {relation_field: process}
    EmployeeLifecycleTask.objects.filter(**task_filter).delete()
    if not process.checklist_template_id:
        return
    lines = (
        process.checklist_template.checklist_lines.filter(
            company_id=process.employee.company_id,
            lifecycle=lifecycle,
            active=True,
        )
        .select_related("responsible_user")
        .order_by("sequence", "pk")
    )
    batch = []
    for sequence, line in enumerate(lines.iterator(chunk_size=200), start=1):
        batch.append(
            EmployeeLifecycleTask(
                **task_filter,
                template=line,
                name=line.name,
                activity_type=line.activity_type,
                responsible_user=line.responsible_user,
                sequence=sequence,
                requires_evidence=(
                    line.requires_evidence
                    or line.activity_type == EmployeeChecklist.ActivityType.UPLOAD_DOCUMENT
                ),
            )
        )
        if len(batch) == 200:
            EmployeeLifecycleTask.objects.bulk_create(batch, batch_size=200)
            batch = []
    if batch:
        EmployeeLifecycleTask.objects.bulk_create(batch, batch_size=200)


class EmployeeOnboarding(TimeStampedModel):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="onboarding_processes")
    start_date = models.DateField(default=timezone.localdate)
    end_date = models.DateField(blank=True, null=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="owned_onboarding_processes")
    checklist_template = models.ForeignKey(
        EmployeeChecklistTemplate,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="onboarding_processes",
    )
    checklist_weight = models.PositiveSmallIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    asset_checklist_weight = models.PositiveSmallIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    elearning_weight = models.PositiveSmallIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    training_weight = models.PositiveSmallIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    progress = models.FloatField(
        default=0.0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    status = models.CharField(max_length=16, choices=LifecycleStatus.choices, default=LifecycleStatus.DRAFT)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-start_date", "employee__name"]
        indexes = [
            models.Index(fields=["status", "-start_date"], name="hr_onboarding_status_date_idx"),
        ]

    @property
    def code(self):
        year = self.start_date.year if self.start_date else timezone.localdate().year
        return f"ONB/{self.employee.company.code}/{year}/{self.pk:05d}" if self.pk else "Draft"

    @property
    def department(self):
        return self.employee.department_record or self.employee.department

    @property
    def responsible_user(self):
        return self.owner

    @property
    def template_checklist(self):
        return self.checklist_template

    @property
    def overall_progress(self):
        return self.progress

    @property
    def total_weightage(self):
        return (
            self.checklist_weight
            + self.asset_checklist_weight
            + self.elearning_weight
            + self.training_weight
        )

    @property
    def weighted_score(self):
        return round((self.progress * self.checklist_weight) / 100, 2)

    def clean(self):
        super().clean()
        errors = {}
        if self.end_date and self.start_date and self.end_date < self.start_date:
            errors["end_date"] = "End date cannot be earlier than start date."
        if self.total_weightage > 100:
            errors["checklist_weight"] = "Maximum Total Weightage is 100."
        if self.checklist_template_id:
            if self.checklist_template.lifecycle != EmployeeChecklist.Lifecycle.ONBOARDING:
                errors["checklist_template"] = "Select an onboarding checklist template."
            elif self.checklist_template.company_id != self.employee.company_id:
                errors["checklist_template"] = "Checklist template must belong to the employee company."
            elif not self.employee.department_record_id:
                errors["checklist_template"] = "The employee must have a department before selecting a checklist."
            elif not self.checklist_template.departments.filter(pk=self.employee.department_record_id).exists():
                errors["checklist_template"] = "Checklist template is not available for the employee department."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        sync_tasks = not self.pk
        if self.pk and self.status == LifecycleStatus.DRAFT:
            previous = type(self).objects.filter(pk=self.pk).values(
                "employee_id", "checklist_template_id"
            ).first()
            sync_tasks = previous is None or (
                previous["employee_id"] != self.employee_id
                or previous["checklist_template_id"] != self.checklist_template_id
            )
        super().save(*args, **kwargs)
        if self.status == LifecycleStatus.DRAFT and sync_tasks:
            _sync_draft_lifecycle_tasks(
                self,
                lifecycle=EmployeeChecklist.Lifecycle.ONBOARDING,
                relation_field="onboarding",
            )

    def __str__(self):
        return f"Onboarding - {self.employee}"


class EmployeeOffboarding(TimeStampedModel):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="offboarding_processes")
    start_date = models.DateField(default=timezone.localdate)
    last_working_date = models.DateField()
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="owned_offboarding_processes")
    checklist_template = models.ForeignKey(
        EmployeeChecklistTemplate,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="offboarding_processes",
    )
    checklist_weight = models.PositiveSmallIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    asset_checklist_weight = models.PositiveSmallIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    exit_interview_weight = models.PositiveSmallIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    reason = models.TextField(blank=True)
    progress = models.FloatField(
        default=0.0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    status = models.CharField(max_length=16, choices=LifecycleStatus.choices, default=LifecycleStatus.DRAFT)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-last_working_date", "employee__name"]
        indexes = [
            models.Index(fields=["status", "-last_working_date"], name="hr_offboarding_status_date_idx"),
        ]

    @property
    def code(self):
        year = self.start_date.year if self.start_date else timezone.localdate().year
        return f"OFF/{self.employee.company.code}/{year}/{self.pk:05d}" if self.pk else "Draft"

    @property
    def department(self):
        return self.employee.department_record or self.employee.department

    @property
    def responsible_user(self):
        return self.owner

    @property
    def template_checklist(self):
        return self.checklist_template

    @property
    def overall_progress(self):
        return self.weighted_score

    @property
    def total_weightage(self):
        return self.checklist_weight + self.asset_checklist_weight + self.exit_interview_weight

    @property
    def weighted_score(self):
        return round((self.progress * self.checklist_weight) / 100, 2)

    def clean(self):
        super().clean()
        errors = {}
        if self.last_working_date and self.start_date and self.last_working_date < self.start_date:
            errors["last_working_date"] = "End date cannot be earlier than start date."
        if self.total_weightage > 100:
            errors["checklist_weight"] = "Maximum Total Weightage is 100."
        if self.checklist_template_id:
            if self.checklist_template.lifecycle != EmployeeChecklist.Lifecycle.OFFBOARDING:
                errors["checklist_template"] = "Select an offboarding checklist template."
            elif self.checklist_template.company_id != self.employee.company_id:
                errors["checklist_template"] = "Checklist template must belong to the employee company."
            elif not self.employee.department_record_id:
                errors["checklist_template"] = "The employee must have a department before selecting a checklist."
            elif not self.checklist_template.departments.filter(pk=self.employee.department_record_id).exists():
                errors["checklist_template"] = "Checklist template is not available for the employee department."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        sync_tasks = not self.pk
        if self.pk and self.status == LifecycleStatus.DRAFT:
            previous = type(self).objects.filter(pk=self.pk).values(
                "employee_id", "checklist_template_id"
            ).first()
            sync_tasks = previous is None or (
                previous["employee_id"] != self.employee_id
                or previous["checklist_template_id"] != self.checklist_template_id
            )
        super().save(*args, **kwargs)
        if self.status == LifecycleStatus.DRAFT and sync_tasks:
            _sync_draft_lifecycle_tasks(
                self,
                lifecycle=EmployeeChecklist.Lifecycle.OFFBOARDING,
                relation_field="offboarding",
            )

    def __str__(self):
        return f"Offboarding - {self.employee}"


class EmployeeLifecycleTask(TimeStampedModel):
    class Status(models.TextChoices):
        NOT_COMPLETED = "not_completed", "Not Completed"
        WAITING_FOR_CONFIRMATION = "waiting_for_confirmation", "Waiting for Confirmation"
        COMPLETED = "completed", "Completed"

    onboarding = models.ForeignKey(
        EmployeeOnboarding, on_delete=models.CASCADE, blank=True, null=True,
        related_name="checklist_tasks",
    )
    offboarding = models.ForeignKey(
        EmployeeOffboarding, on_delete=models.CASCADE, blank=True, null=True,
        related_name="checklist_tasks",
    )
    template = models.ForeignKey(
        EmployeeChecklist, on_delete=models.PROTECT, related_name="execution_tasks",
    )
    name = models.CharField(max_length=120)
    activity_type = models.CharField(
        max_length=20,
        choices=EmployeeChecklist.ActivityType.choices,
        default=EmployeeChecklist.ActivityType.TO_DO,
    )
    responsible_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="responsible_employee_lifecycle_tasks",
    )
    sequence = models.PositiveIntegerField(default=10)
    deadline = models.DateField(blank=True, null=True)
    requires_evidence = models.BooleanField(default=False)
    attachment_name = models.CharField(max_length=255, blank=True, editable=False)
    attachment_content_type = models.CharField(max_length=120, blank=True, editable=False)
    attachment_content = models.BinaryField(blank=True, null=True, editable=False)
    employee_confirmation = models.BooleanField(default=False)
    feedback = models.TextField(blank=True)
    evidence_document = models.ForeignKey(
        EmployeeDocument, on_delete=models.PROTECT, blank=True, null=True,
        related_name="lifecycle_tasks",
    )
    evidence_document_number = models.CharField(max_length=80, blank=True, editable=False)
    evidence_attachment_url = models.URLField(blank=True, editable=False)
    status = models.CharField(
        max_length=30,
        choices=Status.choices,
        default=Status.NOT_COMPLETED,
    )
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, blank=True, null=True,
        related_name="completed_lifecycle_tasks",
    )
    completed_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        ordering = ["sequence", "id"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(onboarding__isnull=False, offboarding__isnull=True)
                    | models.Q(onboarding__isnull=True, offboarding__isnull=False)
                ),
                name="one_employee_lifecycle_parent",
            ),
            models.UniqueConstraint(
                fields=["onboarding", "template"],
                condition=models.Q(onboarding__isnull=False),
                name="unique_onboarding_template_task",
            ),
            models.UniqueConstraint(
                fields=["offboarding", "template"],
                condition=models.Q(offboarding__isnull=False),
                name="unique_offboarding_template_task",
            ),
        ]
        indexes = [
            models.Index(fields=["onboarding", "status"], name="hr_onboard_task_status_idx"),
            models.Index(fields=["offboarding", "status"], name="hr_offboard_task_status_idx"),
        ]

    def clean(self):
        super().clean()
        if bool(self.onboarding_id) == bool(self.offboarding_id):
            raise ValidationError("Select exactly one onboarding or offboarding process.")
        process = self.onboarding if self.onboarding_id else self.offboarding
        lifecycle = EmployeeChecklist.Lifecycle.ONBOARDING if self.onboarding_id else EmployeeChecklist.Lifecycle.OFFBOARDING
        if self.template_id and (
            self.template.company_id != process.employee.company_id
            or self.template.lifecycle != lifecycle
        ):
            raise ValidationError("The checklist template is outside the process company or lifecycle.")
        if self.evidence_document_id and self.evidence_document.employee_id != process.employee_id:
            raise ValidationError("The evidence document belongs to another employee.")
        if self.deadline:
            process_end = process.end_date if self.onboarding_id else process.last_working_date
            if not process_end or not (process.start_date <= self.deadline <= process_end):
                raise ValidationError(
                    {"deadline": "Deadline must be between the process start and end dates."}
                )

    def __str__(self):
        return self.name


class EmployeeLifecycleActivity(TimeStampedModel):
    onboarding = models.ForeignKey(
        EmployeeOnboarding,
        on_delete=models.CASCADE,
        blank=True,
        null=True,
        related_name="activity_logs",
    )
    offboarding = models.ForeignKey(
        EmployeeOffboarding,
        on_delete=models.CASCADE,
        blank=True,
        null=True,
        related_name="activity_logs",
    )
    component = models.CharField(max_length=40, default="checklist")
    description = models.TextField()
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="employee_lifecycle_activities",
    )

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(onboarding__isnull=False, offboarding__isnull=True)
                    | models.Q(onboarding__isnull=True, offboarding__isnull=False)
                ),
                name="one_employee_lifecycle_activity_parent",
            ),
        ]
        indexes = [
            models.Index(fields=["onboarding", "-created_at"], name="hr_onboard_activity_idx"),
            models.Index(fields=["offboarding", "-created_at"], name="hr_offboard_activity_idx"),
        ]

    def __str__(self):
        return self.description


class RawAttendance(TimeStampedModel):
    class EventType(models.TextChoices):
        CHECK_IN = "check_in", "Check In"
        CHECK_OUT = "check_out", "Check Out"
        BREAK_OUT = "break_out", "Break Out"
        BREAK_IN = "break_in", "Break In"

    class ApprovalStatus(models.TextChoices):
        NOT_REQUIRED = "not_required", "Not Required"
        APPROVED = "approved", "Approved"
        PENDING = "pending", "Pending Approval"
        REJECTED = "rejected", "Rejected"

    class State(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        PROCESSED = "processed", "Processed"
        FAILED = "failed", "Failed"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="raw_attendance_events")
    captured_at = models.DateTimeField(default=timezone.now)
    event_type = models.CharField(max_length=16, choices=EventType.choices)
    source = models.CharField(max_length=40, default="manual")
    device_identifier = models.CharField(max_length=100, blank=True)
    source_event_key = models.CharField(max_length=160, blank=True)
    work_location = models.ForeignKey(
        "WorkLocation",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="raw_attendance_events",
    )
    latitude = models.DecimalField(max_digits=10, decimal_places=7, blank=True, null=True)
    longitude = models.DecimalField(max_digits=10, decimal_places=7, blank=True, null=True)
    mock_location = models.BooleanField(default=False)
    gps_accuracy = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    distance_to_location_meters = models.PositiveIntegerField(blank=True, null=True)
    inside_geofence = models.BooleanField(blank=True, null=True)
    face_similarity = models.DecimalField(max_digits=5, decimal_places=2, blank=True, null=True)
    face_image_content_type = models.CharField(max_length=40, blank=True, editable=False)
    face_image_content = models.BinaryField(blank=True, null=True, editable=False)
    approval_status = models.CharField(
        max_length=16,
        choices=ApprovalStatus.choices,
        default=ApprovalStatus.APPROVED,
    )
    approval_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="reviewed_raw_attendance_events",
        editable=False,
    )
    approval_at = models.DateTimeField(blank=True, null=True, editable=False)
    rejection_reason = models.TextField(blank=True, editable=False)
    state = models.CharField(max_length=16, choices=State.choices, default=State.PENDING, db_index=True)
    processing_started_at = models.DateTimeField(blank=True, null=True)
    retry_count = models.PositiveIntegerField(default=0)
    last_processed_at = models.DateTimeField(blank=True, null=True)
    last_error_code = models.CharField(max_length=80, blank=True)
    processed = models.BooleanField(default=False)
    processing_error = models.TextField(blank=True)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-captured_at"]
        indexes = [
            models.Index(fields=["employee", "captured_at"], name="hr_raw_emp_captured_idx"),
            models.Index(
                fields=["approval_status", "processed", "captured_at"],
                name="hr_raw_process_queue_idx",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["source", "device_identifier", "source_event_key"],
                condition=~models.Q(source_event_key=""),
                name="unique_raw_attendance_source_event",
            )
        ]

    def __str__(self):
        return f"{self.employee} - {self.captured_at}"

    @property
    def company(self):
        return self.employee.company

    @property
    def attendance_time(self):
        return self.captured_at

    @property
    def attendance_source(self):
        return self.source

    @property
    def attendance_break(self):
        return self.event_type in {self.EventType.BREAK_OUT, self.EventType.BREAK_IN}

    @property
    def active_location(self):
        return self.work_location.name if self.work_location_id else ""

    @property
    def attendance_address(self):
        return self.work_location.address if self.work_location_id else ""

    @property
    def attendance_latitude(self):
        return self.latitude

    @property
    def attendance_longitude(self):
        return self.longitude

    @property
    def attendance_reason(self):
        return self.note

    @property
    def attendance_notes(self):
        return self.note

    @property
    def raw_record_notes(self):
        return self.note

    @property
    def last_error_message(self):
        return self.processing_error

    def clean(self):
        super().clean()
        errors = {}
        if self.employee_id and self.work_location_id:
            if self.work_location.company_id != self.employee.company_id:
                errors["work_location"] = "Work location must belong to the employee company."
        if (self.latitude is None) != (self.longitude is None):
            errors["latitude"] = "Latitude and longitude must be supplied together."
        if self.latitude is not None and not -90 <= self.latitude <= 90:
            errors["latitude"] = "Latitude must be between -90 and 90."
        if self.longitude is not None and not -180 <= self.longitude <= 180:
            errors["longitude"] = "Longitude must be between -180 and 180."
        if self.face_similarity is not None and not 0 <= self.face_similarity <= 100:
            errors["face_similarity"] = "Face similarity must be between 0 and 100."
        if errors:
            raise ValidationError(errors)


class Shift(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="hr_shifts")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=100)
    start_time = models.TimeField()
    end_time = models.TimeField()
    break_minutes = models.PositiveIntegerField(default=60)
    minimum_working_hours = models.DecimalField(max_digits=4, decimal_places=2, default=8)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_shift_code_per_company")]

    def clean(self):
        super().clean()
        if self.minimum_working_hours is not None and self.minimum_working_hours <= 0:
            raise ValidationError({"minimum_working_hours": "Minimum working hours must be greater than zero."})

    def __str__(self):
        return f"{self.code} - {self.name}"


class WorkSchedule(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="work_schedules")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=100)
    shift = models.ForeignKey(Shift, on_delete=models.PROTECT, related_name="work_schedules")
    overtime_rule = models.ForeignKey(
        "OvertimeRule",
        on_delete=models.PROTECT,
        related_name="work_schedules",
        blank=True,
        null=True,
        help_text="Overtime policy resolved for effective employee schedule assignments.",
    )
    working_days = models.CharField(max_length=80, default="Mon,Tue,Wed,Thu,Fri")
    hours_per_day = models.DecimalField(max_digits=4, decimal_places=2, default=8)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_work_schedule_code_per_company")]

    def __str__(self):
        return f"{self.code} - {self.name}"


class ScheduleAssignment(TimeStampedModel):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="schedule_assignments")
    schedule = models.ForeignKey(WorkSchedule, on_delete=models.PROTECT, related_name="assignments")
    date_start = models.DateField()
    date_end = models.DateField(blank=True, null=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-date_start", "employee__name"]
        indexes = [models.Index(fields=["employee", "-date_start"], name="hr_assignment_emp_start_idx")]

    def clean(self):
        errors = {}
        if self.date_start and self.date_end and self.date_end < self.date_start:
            errors["date_end"] = "End date must be on or after start date."
        if self.employee_id and self.schedule_id:
            employee_company_id = Employee.objects.filter(pk=self.employee_id).values_list("company_id", flat=True).first()
            schedule_companies = WorkSchedule.objects.filter(pk=self.schedule_id).values_list(
                "company_id", "shift__company_id"
            ).first()
            if employee_company_id and schedule_companies and (
                schedule_companies[0] != employee_company_id or schedule_companies[1] != employee_company_id
            ):
                errors["schedule"] = "Schedule and shift must belong to the employee company."
        if self.active and self.employee_id and self.date_start and "date_end" not in errors:
            overlapping = ScheduleAssignment.objects.filter(employee_id=self.employee_id, active=True)
            if self.date_end:
                overlapping = overlapping.filter(date_start__lte=self.date_end)
            overlapping = overlapping.filter(models.Q(date_end__isnull=True) | models.Q(date_end__gte=self.date_start))
            if self.pk:
                overlapping = overlapping.exclude(pk=self.pk)
            if overlapping.exists():
                errors["date_start"] = "An active schedule assignment already covers part of this period."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.employee} - {self.schedule}"


class AttendanceStatusDefinition(TimeStampedModel):
    class Category(models.TextChoices):
        PRIMARY = "primary", "Primary"
        SECONDARY = "secondary", "Secondary"

    class AnalysisCategory(models.TextChoices):
        WORK = "work", "Work"
        LEAVE = "leave", "Leave"
        ABSENCE = "absence", "Absence"
        DAY_OFF = "day_off", "Day Off"
        TRAVEL = "travel", "Travel"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="attendance_status_definitions")
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=120)
    category = models.CharField(max_length=16, choices=Category.choices)
    analysis_category = models.CharField(max_length=16, choices=AnalysisCategory.choices, blank=True)
    sequence = models.PositiveSmallIntegerField(default=10)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sequence", "code"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "code"],
                name="unique_attendance_status_code_company",
            )
        ]

    def __str__(self):
        return f"{self.code} - {self.name}"


class AttendanceFormulaRule(TimeStampedModel):
    class Scope(models.TextChoices):
        ALL = "all", "All Employees"
        EMPLOYEE = "employee", "Employee"
        DEPARTMENT = "department", "Department"
        JOB_POSITION = "job_position", "Job Position"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="attendance_formula_rules")
    name = models.CharField(max_length=120)
    status_definition = models.ForeignKey(
        AttendanceStatusDefinition,
        on_delete=models.PROTECT,
        related_name="formula_rules",
    )
    scope = models.CharField(max_length=20, choices=Scope.choices, default=Scope.ALL)
    employee = models.ForeignKey(
        Employee,
        on_delete=models.CASCADE,
        blank=True,
        null=True,
        related_name="attendance_formula_rules",
    )
    department = models.ForeignKey(
        "Department",
        on_delete=models.CASCADE,
        blank=True,
        null=True,
        related_name="attendance_formula_rules",
    )
    job_position = models.ForeignKey(
        "JobPosition",
        on_delete=models.CASCADE,
        blank=True,
        null=True,
        related_name="attendance_formula_rules",
    )
    conditions = models.JSONField(default=dict)
    priority = models.PositiveSmallIntegerField(default=100)
    effective_from = models.DateField(blank=True, null=True)
    effective_to = models.DateField(blank=True, null=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["priority", "pk"]
        indexes = [
            models.Index(
                fields=["company", "active", "effective_from", "effective_to", "priority"],
                name="hr_att_formula_active_idx",
            )
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.status_definition_id and self.company_id:
            if self.status_definition.company_id != self.company_id:
                errors["status_definition"] = "Attendance status must belong to the formula company."
        for field_name in ("employee", "department", "job_position"):
            related_id = getattr(self, f"{field_name}_id")
            if related_id and self.company_id and getattr(self, field_name).company_id != self.company_id:
                errors[field_name] = "Formula scope records must belong to the formula company."
        selected = {
            self.Scope.EMPLOYEE: self.employee_id,
            self.Scope.DEPARTMENT: self.department_id,
            self.Scope.JOB_POSITION: self.job_position_id,
        }
        if self.scope == self.Scope.ALL and any(selected.values()):
            errors["scope"] = "An all-employee rule cannot select a narrower scope."
        elif self.scope != self.Scope.ALL and not selected.get(self.scope):
            errors["scope"] = "Select the record required by the formula scope."
        if self.effective_from and self.effective_to and self.effective_to < self.effective_from:
            errors["effective_to"] = "Effective end must be on or after effective start."
        if not isinstance(self.conditions, dict) or set(self.conditions) - {"all", "any"}:
            errors["conditions"] = "Conditions must be an object containing only all/any groups."
        else:
            allowed_fields = {
                "has_check_in", "has_check_out", "worked_minutes", "break_minutes",
                "late_minutes", "early_leave_minutes", "overtime_minutes", "missing_check_out",
            }
            allowed_operators = {"eq", "ne", "gt", "gte", "lt", "lte"}
            for group_name in ("all", "any"):
                group = self.conditions.get(group_name, [])
                if not isinstance(group, list):
                    errors["conditions"] = "Each all/any condition group must be a list."
                    break
                for condition in group:
                    if (
                        not isinstance(condition, dict)
                        or set(condition) != {"field", "operator", "value"}
                        or condition.get("field") not in allowed_fields
                        or condition.get("operator") not in allowed_operators
                    ):
                        errors["conditions"] = "Each condition needs a supported field, operator, and value."
                        break
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.name


class AttendanceCalculation(TimeStampedModel):
    attendance = models.OneToOneField(
        "core.Attendance",
        on_delete=models.CASCADE,
        related_name="calculation",
    )
    schedule = models.ForeignKey(
        WorkSchedule,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="attendance_calculations",
    )
    shift = models.ForeignKey(
        Shift,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="attendance_calculations",
    )
    check_in_work_location = models.ForeignKey(
        "WorkLocation",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="attendance_check_ins",
    )
    check_out_work_location = models.ForeignKey(
        "WorkLocation",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="attendance_check_outs",
    )
    scheduled_start_at = models.DateTimeField(blank=True, null=True)
    scheduled_end_at = models.DateTimeField(blank=True, null=True)
    break_out_at = models.DateTimeField(blank=True, null=True)
    break_in_at = models.DateTimeField(blank=True, null=True)
    worked_minutes = models.PositiveIntegerField(default=0)
    break_minutes = models.PositiveIntegerField(default=0)
    late_minutes = models.PositiveIntegerField(default=0)
    early_leave_minutes = models.PositiveIntegerField(default=0)
    overtime_minutes = models.PositiveIntegerField(default=0)
    missing_check_out = models.BooleanField(default=False)
    source_fingerprint = models.CharField(max_length=64, blank=True)
    calculated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-attendance__attendance_date", "attendance__employee__name"]

    def __str__(self):
        return f"{self.attendance} calculation"


class AttendanceStatusLine(TimeStampedModel):
    attendance = models.ForeignKey(
        "core.Attendance",
        on_delete=models.CASCADE,
        related_name="status_lines",
    )
    status_definition = models.ForeignKey(
        AttendanceStatusDefinition,
        on_delete=models.PROTECT,
        related_name="attendance_lines",
    )
    formula_rule = models.ForeignKey(
        AttendanceFormulaRule,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="attendance_lines",
    )
    is_primary = models.BooleanField(default=False)
    sequence = models.PositiveSmallIntegerField(default=10)

    class Meta:
        ordering = ["sequence", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["attendance", "status_definition"],
                name="unique_attendance_status_line",
            ),
            models.UniqueConstraint(
                fields=["attendance"],
                condition=models.Q(is_primary=True),
                name="one_primary_status_per_attendance",
            ),
        ]

    def __str__(self):
        return f"{self.attendance} - {self.status_definition}"


class AttendanceIntegrityCase(TimeStampedModel):
    class CaseType(models.TextChoices):
        SHARED_PUNCH = "shared_punch", "Shared Punch"
        LOW_FACE_SIMILARITY = "low_face_similarity", "Low Face Similarity"
        MOCK_GPS = "mock_gps", "Mock GPS"
        IMPOSSIBLE_TRAVEL = "impossible_travel", "Impossible Travel"
        LEAVE_CONFLICT = "leave_conflict", "Punch on Approved Leave"

    class Severity(models.TextChoices):
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        CONFIRMED = "confirmed", "Confirmed"
        DISMISSED = "dismissed", "Dismissed"
        ASKED = "asked", "Asked Employee"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="attendance_integrity_cases")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="attendance_integrity_cases")
    case_key = models.CharField(max_length=64)
    attendance = models.ForeignKey(
        "core.Attendance",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="integrity_cases",
    )
    case_type = models.CharField(max_length=32, choices=CaseType.choices)
    severity = models.CharField(max_length=12, choices=Severity.choices, default=Severity.MEDIUM)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OPEN)
    evidence = models.JSONField(default=dict)
    resolution_reason = models.TextField(blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="reviewed_attendance_integrity_cases",
    )
    reviewed_at = models.DateTimeField(blank=True, null=True)
    disciplinary_case = models.OneToOneField(
        "EmployeeDisciplinary",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="attendance_integrity_case",
    )

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["company", "status", "severity", "-created_at"],
                name="hr_att_integrity_queue_idx",
            )
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "case_key"],
                name="unique_attendance_integrity_case_key",
            )
        ]

    def __str__(self):
        return f"{self.employee} - {self.get_case_type_display()}"


class LeaveType(TimeStampedModel):
    class DayCountBy(models.TextChoices):
        WORK_DAY = "work_day", "Work days"
        CALENDAR_DAY = "calendar_day", "Calendar days"

    class EligibleGender(models.TextChoices):
        ALL = "all", "All genders"
        FEMALE = "female", "Female only"
        MALE = "male", "Male only"

    class TenureUnit(models.TextChoices):
        DAYS = "days", "Days"
        MONTHS = "months", "Months"
        YEARS = "years", "Years"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="leave_types")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=100)
    annual_entitlement = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    day_count_by = models.CharField(max_length=16, choices=DayCountBy.choices, default=DayCountBy.WORK_DAY)
    allow_hourly_leave = models.BooleanField(default=False)
    allow_urgent_leave = models.BooleanField(default=False)
    allow_additional_request_from_employee = models.BooleanField(default=False)
    eligible_gender = models.CharField(max_length=8, choices=EligibleGender.choices, default=EligibleGender.ALL)
    min_tenure_value = models.PositiveIntegerField(default=0)
    min_tenure_unit = models.CharField(max_length=8, choices=TenureUnit.choices, default=TenureUnit.DAYS)
    max_days_per_request = models.PositiveIntegerField(default=0)
    max_consecutive_days = models.PositiveIntegerField(default=0)
    cooling_period_days = models.PositiveIntegerField(default=0)
    notice_flat_days = models.PositiveIntegerField(default=0)
    allow_past_date = models.BooleanField(default=False)
    max_past_days = models.PositiveIntegerField(default=0)
    allow_leave_encashment = models.BooleanField(default=False)
    max_encashment_days = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    min_retained_balance = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    allow_partial_encashment = models.BooleanField(default=False)
    encashment_calculation_method = models.CharField(
        max_length=24,
        choices=[
            ("flat_amount", "Flat amount"),
            ("employee_daily_wage", "Employee daily wage"),
            ("employee_wage", "Employee wage / 22"),
        ],
        blank=True,
    )
    flat_cash_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    paid = models.BooleanField(default=True)
    requires_attachment = models.BooleanField(default=False)
    attachment_trigger = models.CharField(
        max_length=20,
        choices=[("always", "Always"), ("exceed_n_days", "Exceeds configured days")],
        default="always",
    )
    attachment_exceed_n_days = models.PositiveIntegerField(default=0)
    max_file_size_mb = models.PositiveSmallIntegerField(default=5, validators=[MinValueValidator(1), MaxValueValidator(50)])
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_leave_type_code_per_company")]

    def __str__(self):
        return f"{self.code} - {self.name}"


class LeaveBlackoutPeriod(TimeStampedModel):
    leave_type = models.ForeignKey(LeaveType, on_delete=models.PROTECT, related_name="blackout_periods")
    date_start = models.DateField()
    date_end = models.DateField()
    reason = models.CharField(max_length=255, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["date_start", "pk"]
        indexes = [models.Index(fields=["leave_type", "active", "date_start", "date_end"], name="hr_leave_blackout_idx")]

    def clean(self):
        super().clean()
        if self.date_start and self.date_end and self.date_end < self.date_start:
            raise ValidationError({"date_end": "End date must be on or after start date."})

    def __str__(self):
        return f"{self.leave_type} - {self.date_start} to {self.date_end}"


class LeaveAllocation(TimeStampedModel):
    class RequestType(models.TextChoices):
        BY_DATE = "by_date", "By Date"
        BY_OVERTIME = "by_overtime", "By Overtime"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="leave_allocations")
    leave_type = models.ForeignKey(LeaveType, on_delete=models.PROTECT, related_name="allocations")
    reference = models.CharField(max_length=80, blank=True, db_index=True)
    request_type = models.CharField(max_length=20, choices=RequestType.choices, blank=True, default="")
    overtime_request = models.ForeignKey(
        "OvertimeRequest", on_delete=models.PROTECT, blank=True, null=True, related_name="leave_allocations"
    )
    reason = models.TextField(blank=True)
    start_date = models.DateField(blank=True, null=True)
    end_date = models.DateField(blank=True, null=True)
    half_day = models.BooleanField(default=False)
    attachment_name = models.CharField(max_length=255, blank=True)
    attachment_content_type = models.CharField(max_length=120, blank=True)
    attachment_content = models.BinaryField(blank=True, null=True, editable=False)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, blank=True, null=True, related_name="leave_allocations_requested"
    )
    approver = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="leave_allocation_approvals"
    )
    year = models.PositiveIntegerField(default=current_year)
    allocated_days = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    used_days = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    valid_from = models.DateField(blank=True, null=True)
    expires_on = models.DateField(blank=True, null=True)
    opening_balance = models.OneToOneField(
        "LeaveOpeningBalance", on_delete=models.PROTECT, blank=True, null=True, related_name="allocation"
    )
    status = models.CharField(max_length=16, choices=ApprovalStatus.choices, default=ApprovalStatus.DRAFT)
    submitted_at = models.DateTimeField(blank=True, null=True, editable=False)
    decided_at = models.DateTimeField(blank=True, null=True, editable=False)
    decision_note = models.TextField(blank=True)

    class Meta:
        ordering = ["-year", "employee__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["employee", "leave_type", "year"],
                condition=models.Q(request_type=""),
                name="unique_leave_allocation_per_year",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.request_type and not self.reference:
            self.reference = f"ALLOCREQ-{uuid.uuid4().hex[:12].upper()}"
        return super().save(*args, **kwargs)

    @property
    def balance_days(self):
        return self.allocated_days - self.used_days

    def clean(self):
        super().clean()
        errors = {}
        if self.employee_id and self.leave_type_id and self.employee.company_id != self.leave_type.company_id:
            errors["leave_type"] = "Leave type must belong to the employee company."
        if self.allocated_days is not None and self.allocated_days <= 0 and not self.request_type:
            errors["allocated_days"] = "Allocated days must be greater than zero."
        if self.used_days is not None and self.used_days < 0:
            errors["used_days"] = "Used days cannot be negative."
        if self.allocated_days is not None and self.used_days is not None and self.used_days > self.allocated_days:
            errors["used_days"] = "Used days cannot exceed allocated days."
        if self.valid_from and self.expires_on and self.expires_on < self.valid_from:
            errors["expires_on"] = "Expiry date must be on or after the first valid date."
        if self.start_date and self.end_date and self.end_date < self.start_date:
            errors["end_date"] = "End date cannot be before the start date."
        if self.half_day and self.start_date and self.end_date and self.end_date != self.start_date:
            errors["end_date"] = "Half-day requests must use one request date."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.employee} - {self.leave_type} ({self.year})"


class LeaveAllocationRequest(TimeStampedModel):
    class RequestType(models.TextChoices):
        BY_DATE = "by_date", "By Date"
        BY_OVERTIME = "by_overtime", "By Overtime"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        SUBMITTED = "submitted", "To Approve"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Refused"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="leave_allocation_requests")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="leave_allocation_requests")
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="leave_allocation_requests"
    )
    leave_type = models.ForeignKey(
        LeaveType, on_delete=models.PROTECT, blank=True, null=True, related_name="additional_allocation_requests"
    )
    overtime_request = models.ForeignKey(
        "OvertimeRequest", on_delete=models.PROTECT, blank=True, null=True, related_name="leave_allocation_requests"
    )
    reference = models.CharField(max_length=80, blank=True, unique=True)
    request_type = models.CharField(max_length=20, choices=RequestType.choices, default=RequestType.BY_DATE)
    reason = models.TextField(blank=True)
    start_date = models.DateField(blank=True, null=True)
    end_date = models.DateField(blank=True, null=True)
    half_day = models.BooleanField(default=False)
    days = models.DecimalField(max_digits=7, decimal_places=2, default=0, editable=False)
    attachment_name = models.CharField(max_length=255, blank=True)
    attachment_content_type = models.CharField(max_length=120, blank=True)
    attachment_content = models.BinaryField(blank=True, null=True, editable=False)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    submitted_at = models.DateTimeField(blank=True, null=True, editable=False)
    decided_at = models.DateTimeField(blank=True, null=True, editable=False)
    approver = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True,
        related_name="leave_allocation_request_approvals",
    )
    decision_note = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [models.Index(fields=["employee", "status", "created_at"], name="hr_leave_alloc_req_idx")]

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = f"ALLOCREQ-{uuid.uuid4().hex[:12].upper()}"
        return super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        errors = {}
        if self.employee_id and self.company_id and self.employee.company_id != self.company_id:
            errors["company"] = "Request company must match the employee company."
        if self.leave_type_id and self.company_id and self.leave_type.company_id != self.company_id:
            errors["leave_type"] = "Leave type must belong to the request company."
        if self.start_date and self.end_date and self.end_date < self.start_date:
            errors["end_date"] = "Request end date cannot be before the start date."
        if self.half_day and self.start_date and self.end_date and self.end_date != self.start_date:
            errors["end_date"] = "Half-day requests must use one request date."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.reference or f"{self.employee} - Additional leave allocation"


class LeaveBucket(TimeStampedModel):
    """One dated grant that leave requests consume in expiry order."""

    class Source(models.TextChoices):
        ALLOCATION = "allocation", "Allocation"
        ADDITIONAL_REQUEST = "additional_request", "Additional Allocation Request"
        OPENING = "opening", "Opening Balance"
        CARRY_OVER = "carry_over", "Carry Over"
        OVERTIME = "overtime", "Overtime Conversion"

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        EXHAUSTED = "exhausted", "Exhausted"
        EXPIRED = "expired", "Expired"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="leave_buckets")
    leave_type = models.ForeignKey(LeaveType, on_delete=models.PROTECT, related_name="buckets")
    allocation = models.ForeignKey(
        LeaveAllocation, on_delete=models.PROTECT, related_name="buckets", blank=True, null=True
    )
    allocation_request = models.OneToOneField(
        LeaveAllocationRequest,
        on_delete=models.PROTECT,
        related_name="bucket",
        blank=True,
        null=True,
    )
    year = models.PositiveIntegerField(default=current_year)
    source = models.CharField(max_length=20, choices=Source.choices, default=Source.ALLOCATION)
    cycle_key = models.CharField(max_length=120, default="base")
    original_days = models.DecimalField(max_digits=7, decimal_places=2)
    consumed_days = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    forfeited_days = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    start_valid_date = models.DateField()
    expiry_date = models.DateField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE)

    class Meta:
        ordering = ["expiry_date", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["allocation", "cycle_key"],
                condition=models.Q(allocation__isnull=False),
                name="unique_leave_bucket_allocation_cycle",
            ),
        ]
        indexes = [
            models.Index(fields=["employee", "leave_type", "expiry_date"], name="hr_leave_bucket_expiry_idx"),
            models.Index(fields=["status", "expiry_date", "id"], name="hr_leave_bucket_due_idx"),
        ]

    @property
    def remaining_days(self):
        return self.original_days - self.consumed_days - self.forfeited_days

    def clean(self):
        super().clean()
        errors = {}
        if self.employee_id and self.leave_type_id and self.employee.company_id != self.leave_type.company_id:
            errors["leave_type"] = "Leave type must belong to the employee company."
        if self.allocation_id and (
            self.allocation.employee_id != self.employee_id or self.allocation.leave_type_id != self.leave_type_id
        ):
            errors["allocation"] = "Bucket allocation must match its employee and leave type."
        if self.allocation_request_id and (
            self.allocation_request.employee_id != self.employee_id
            or self.allocation_request.leave_type_id != self.leave_type_id
        ):
            errors["allocation_request"] = "Bucket request must match its employee and leave type."
        if self.expiry_date and self.start_valid_date and self.expiry_date < self.start_valid_date:
            errors["expiry_date"] = "Expiry date must follow the first valid date."
        if self.original_days is not None and self.original_days <= 0:
            errors["original_days"] = "Granted days must be greater than zero."
        if self.consumed_days is not None and self.consumed_days < 0:
            errors["consumed_days"] = "Consumed days cannot be negative."
        if self.forfeited_days is not None and self.forfeited_days < 0:
            errors["forfeited_days"] = "Forfeited days cannot be negative."
        if None not in (self.original_days, self.consumed_days, self.forfeited_days) and self.remaining_days < 0:
            errors["consumed_days"] = "Consumption and forfeiture cannot exceed the grant."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.employee} - {self.leave_type} - {self.expiry_date}"


class LeaveBucketConsumption(TimeStampedModel):
    """Exact bucket debit for a request, retained after reversal."""

    leave_request = models.ForeignKey(LeaveRequest, on_delete=models.PROTECT, related_name="bucket_consumptions")
    bucket = models.ForeignKey(LeaveBucket, on_delete=models.PROTECT, related_name="consumptions")
    reservation_cycle = models.PositiveIntegerField(default=0)
    days = models.DecimalField(max_digits=7, decimal_places=2)
    reversed_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        ordering = ["bucket__expiry_date", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["leave_request", "bucket", "reservation_cycle"],
                name="unique_leave_request_bucket_cycle",
            )
        ]

    def __str__(self):
        return f"{self.leave_request} - {self.bucket} - {self.days}"


class OvertimeDayType(models.TextChoices):
    WORKDAY = "workday", "Workday"
    REST_DAY = "rest_day", "Rest Day"
    REST_DAY_5_WORKING = "rest_day_5_working", "Rest Day (5 Days working)"
    REST_DAY_6_WORKING = "rest_day_6_working", "Rest Day (6 Days working)"
    PUBLIC_HOLIDAY = "public_holiday", "Public Holiday"


class OvertimeRule(TimeStampedModel):
    class FilterDayType(models.TextChoices):
        ALL = "all", "All"
        WORKDAY = OvertimeDayType.WORKDAY, OvertimeDayType.WORKDAY.label
        REST_DAY = OvertimeDayType.REST_DAY, OvertimeDayType.REST_DAY.label
        REST_DAY_5_WORKING = (
            OvertimeDayType.REST_DAY_5_WORKING,
            OvertimeDayType.REST_DAY_5_WORKING.label,
        )
        REST_DAY_6_WORKING = (
            OvertimeDayType.REST_DAY_6_WORKING,
            OvertimeDayType.REST_DAY_6_WORKING.label,
        )
        PUBLIC_HOLIDAY = OvertimeDayType.PUBLIC_HOLIDAY, OvertimeDayType.PUBLIC_HOLIDAY.label

    class CompensationMethod(models.TextChoices):
        RATE_BASED = "rate_based", "Rate Based"
        FIXED_COMPENSATION = "fixed_compensation", "Fixed Compensation"
        FLAT_RATE = "flat_rate", "Flat Rate"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="overtime_rules")
    name = models.CharField(max_length=120, verbose_name="Rule Name")
    code = models.CharField(max_length=30, blank=True)
    active = models.BooleanField(default=True)
    minimum_time = models.PositiveIntegerField(
        default=0,
        blank=True,
        null=True,
        verbose_name="Minimum Time (Minutes)",
        help_text="Minimum overtime minutes before counting.",
    )
    use_localization_preset = models.BooleanField(default=False, editable=False)
    allow_auto_ot_from_request = models.BooleanField(default=False, editable=False)
    filter_day_type = models.CharField(
        max_length=20,
        choices=FilterDayType.choices,
        default=FilterDayType.ALL,
        editable=False,
    )
    compensation_method = models.CharField(
        max_length=24,
        choices=CompensationMethod.choices,
        default=CompensationMethod.RATE_BASED,
        help_text=(
            "Rate Based uses multiplier tiers; Fixed Compensation pays an amount per interval; "
            "Flat Rate pays once per configured day type."
        ),
    )
    compensation_interval = models.PositiveIntegerField(
        default=10,
        blank=True,
        null=True,
        verbose_name="Compensation Interval (Minutes)",
        help_text="Duration to which one fixed-compensation amount applies.",
    )
    use_overtime_rounding = models.BooleanField(default=False)
    use_overtime_break = models.BooleanField(default=False)
    deduct_break_from_ot = models.BooleanField(default=True, verbose_name="Deduct Break from OT Hours")
    use_overtime_meal = models.BooleanField(default=False, verbose_name="Use Overtime Meal Allowance")
    use_ot_limitation = models.BooleanField(default=False, verbose_name="Use Overtime Limitation")
    ot_max_daily = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        default=0,
        blank=True,
        null=True,
        validators=[MinValueValidator(Decimal("0"))],
        verbose_name="Max OT per Day (hrs)",
    )
    ot_max_weekly = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        default=0,
        blank=True,
        null=True,
        validators=[MinValueValidator(Decimal("0"))],
        verbose_name="Max OT per Week (hrs)",
    )
    ot_max_monthly = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        default=0,
        blank=True,
        null=True,
        validators=[MinValueValidator(Decimal("0"))],
        verbose_name="Max OT per Month (hrs)",
    )

    class Meta:
        ordering = ["name", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "name"],
                name="unique_overtime_rule_name_per_company",
            ),
            models.CheckConstraint(
                condition=models.Q(ot_max_daily__gte=0),
                name="hr_ot_rule_daily_limit_nonnegative",
            ),
            models.CheckConstraint(
                condition=models.Q(ot_max_weekly__gte=0),
                name="hr_ot_rule_weekly_limit_nonnegative",
            ),
            models.CheckConstraint(
                condition=models.Q(ot_max_monthly__gte=0),
                name="hr_ot_rule_monthly_limit_nonnegative",
            ),
        ]
        indexes = [models.Index(fields=["company", "active", "name"], name="hr_ot_rule_company_idx")]

    def clean(self):
        super().clean()
        self.name = (self.name or "").strip()
        self.code = (self.code or "").strip()
        errors = {}
        if not self.name:
            errors["name"] = "Rule Name is required."
        if self.compensation_method == self.CompensationMethod.FIXED_COMPENSATION:
            if not self.compensation_interval or self.compensation_interval <= 0:
                errors["compensation_interval"] = (
                    "Compensation Interval must be greater than 0 when Fixed Compensation is selected."
                )
        for field_name, label in (
            ("ot_max_daily", "Max OT per Day"),
            ("ot_max_weekly", "Max OT per Week"),
            ("ot_max_monthly", "Max OT per Month"),
        ):
            value = getattr(self, field_name)
            if value is None or value < 0:
                errors[field_name] = f"{label} must be greater than or equal to 0."
        if self.use_ot_limitation and not any(
            limit and limit > 0
            for limit in (self.ot_max_daily, self.ot_max_weekly, self.ot_max_monthly)
        ):
            errors["ot_max_daily"] = (
                "At least one overtime limit (daily, weekly, or monthly) must be greater than 0 "
                "when Overtime Limitation is enabled."
            )
        if errors:
            raise ValidationError(errors)

    def delete(self, *args, **kwargs):
        if self.work_patterns.exists():
            raise ValidationError(
                "This Overtime Rule cannot be deleted while it is linked to a Work Pattern."
            )
        return super().delete(*args, **kwargs)

    def __str__(self):
        return self.name


class OvertimeRuleTier(TimeStampedModel):
    overtime_rule = models.ForeignKey(
        OvertimeRule,
        on_delete=models.CASCADE,
        related_name="rate_tiers",
    )
    sequence = models.PositiveIntegerField(default=10)
    name = models.CharField(max_length=120, verbose_name="Tier Name")
    day_type = models.CharField(max_length=20, choices=OvertimeDayType.choices)
    hour_from = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    hour_to = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        help_text="Cumulative upper hour for this tier.",
    )
    multiplier = models.DecimalField(max_digits=7, decimal_places=3)

    class Meta:
        ordering = ["sequence", "pk"]
        constraints = [
            models.CheckConstraint(condition=models.Q(hour_from__gte=0), name="hr_ot_tier_from_nonnegative"),
            models.CheckConstraint(condition=models.Q(hour_to__gt=0), name="hr_ot_tier_to_positive"),
            models.CheckConstraint(condition=models.Q(multiplier__gt=0), name="hr_ot_tier_multiplier_positive"),
        ]

    def clean(self):
        super().clean()
        self.name = (self.name or "").strip()
        errors = {}
        if not self.name:
            errors["name"] = "Tier Name is required."
        if self.hour_from is not None and self.hour_from < 0:
            errors["hour_from"] = "From Hour must be at least 0."
        if self.hour_to is None or self.hour_to <= 0:
            errors["hour_to"] = "Hours must be greater than 0."
        if self.multiplier is None or self.multiplier <= 0:
            errors["multiplier"] = "Multiplier must be greater than 0."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.overtime_rule} · {self.name}"


class OvertimeBreakTier(TimeStampedModel):
    overtime_rule = models.ForeignKey(
        OvertimeRule,
        on_delete=models.CASCADE,
        related_name="break_tiers",
    )
    min_hours = models.DecimalField(max_digits=7, decimal_places=2, default=0, blank=True, null=True)
    break_duration = models.PositiveIntegerField(default=0, verbose_name="Break Duration (min)")

    class Meta:
        ordering = ["min_hours", "pk"]
        constraints = [
            models.CheckConstraint(condition=models.Q(min_hours__gte=0), name="hr_ot_break_min_nonnegative"),
        ]

    def clean(self):
        super().clean()
        if self.min_hours is None or self.min_hours < 0:
            raise ValidationError({"min_hours": "Minimum OT Hours must be greater than or equal to 0."})

    def __str__(self):
        return f"{self.overtime_rule} · {self.min_hours}h"


class OvertimeMealTier(TimeStampedModel):
    overtime_rule = models.ForeignKey(
        OvertimeRule,
        on_delete=models.CASCADE,
        related_name="meal_tiers",
    )
    min_hours = models.DecimalField(max_digits=7, decimal_places=2, default=0, blank=True, null=True)
    allowance_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)

    class Meta:
        ordering = ["min_hours", "pk"]
        constraints = [
            models.CheckConstraint(condition=models.Q(min_hours__gte=0), name="hr_ot_meal_min_nonnegative"),
            models.CheckConstraint(condition=models.Q(allowance_amount__gte=0), name="hr_ot_meal_amount_nonnegative"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.min_hours is None or self.min_hours < 0:
            errors["min_hours"] = "Minimum OT Hours must be greater than or equal to 0."
        if self.allowance_amount is not None and self.allowance_amount < 0:
            errors["allowance_amount"] = "Meal Allowance must be at least 0."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.overtime_rule} · {self.min_hours}h"


class OvertimeRoundingTier(TimeStampedModel):
    overtime_rule = models.ForeignKey(
        OvertimeRule,
        on_delete=models.CASCADE,
        related_name="rounding_tiers",
    )
    sequence = models.PositiveIntegerField(default=10)
    minute_from = models.PositiveSmallIntegerField(verbose_name="From (Minutes)")
    minute_to = models.PositiveSmallIntegerField(verbose_name="To (Minutes)")
    rounded_to = models.DecimalField(
        max_digits=4,
        decimal_places=3,
        default=0,
        help_text="Rounded hour value between 0 and 1.",
    )

    class Meta:
        ordering = ["sequence", "pk"]
        constraints = [
            models.CheckConstraint(condition=models.Q(minute_from__lte=59), name="hr_ot_round_from_lte_59"),
            models.CheckConstraint(condition=models.Q(minute_to__lte=59), name="hr_ot_round_to_lte_59"),
            models.CheckConstraint(condition=models.Q(minute_to__gte=models.F("minute_from")), name="hr_ot_round_order"),
            models.CheckConstraint(condition=models.Q(rounded_to__gte=0), name="hr_ot_round_value_nonnegative"),
            models.CheckConstraint(condition=models.Q(rounded_to__lte=1), name="hr_ot_round_value_lte_1"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.minute_from is not None and not 0 <= self.minute_from <= 59:
            errors["minute_from"] = "From (Minutes) must be between 0 and 59."
        if self.minute_to is not None and not 0 <= self.minute_to <= 59:
            errors["minute_to"] = "To (Minutes) must be between 0 and 59."
        if self.minute_from is not None and self.minute_to is not None and self.minute_to < self.minute_from:
            errors["minute_to"] = "To (Minutes) must be greater than or equal to From (Minutes)."
        if self.rounded_to is not None and not Decimal("0") <= self.rounded_to <= Decimal("1"):
            errors["rounded_to"] = "Rounded To must be between 0 and 1."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.overtime_rule} · {self.minute_from}-{self.minute_to}"


class OvertimeFixedLine(TimeStampedModel):
    overtime_rule = models.ForeignKey(
        OvertimeRule,
        on_delete=models.CASCADE,
        related_name="fixed_lines",
    )
    day_type = models.CharField(max_length=20, choices=OvertimeDayType.choices)
    amount = models.DecimalField(max_digits=18, decimal_places=2, default=0, blank=True, null=True)

    class Meta:
        ordering = ["day_type", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["overtime_rule", "day_type"], name="hr_ot_fixed_unique_day_type"),
            models.CheckConstraint(condition=models.Q(amount__gte=0), name="hr_ot_fixed_amount_nonnegative"),
        ]

    def clean(self):
        super().clean()
        if self.amount is not None and self.amount < 0:
            raise ValidationError({"amount": "Amount per Interval must be at least 0."})

    def __str__(self):
        return f"{self.overtime_rule} · {self.get_day_type_display()}"


class OvertimeFlatLine(TimeStampedModel):
    overtime_rule = models.ForeignKey(
        OvertimeRule,
        on_delete=models.CASCADE,
        related_name="flat_lines",
    )
    day_type = models.CharField(max_length=20, choices=OvertimeDayType.choices)
    amount = models.DecimalField(max_digits=18, decimal_places=2, default=0, blank=True, null=True)

    class Meta:
        ordering = ["day_type", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["overtime_rule", "day_type"], name="hr_ot_flat_unique_day_type"),
            models.CheckConstraint(condition=models.Q(amount__gte=0), name="hr_ot_flat_amount_nonnegative"),
        ]

    def clean(self):
        super().clean()
        if self.amount is not None and self.amount < 0:
            raise ValidationError({"amount": "Flat Rate Amount must be at least 0."})

    def __str__(self):
        return f"{self.overtime_rule} · {self.get_day_type_display()}"


class PayrollPeriod(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        OPEN = "open", "Open"
        PROCESSING = "processing", "Processing"
        CLOSED = "closed", "Closed"

    class BasedOn(models.TextChoices):
        START_DATE = "date_start", "Start Date"
        END_DATE = "date_end", "End Date"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="payroll_periods")
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=20, blank=True)
    date_start = models.DateField()
    date_end = models.DateField()
    cutoff_date = models.DateField()
    period_based_on = models.CharField(max_length=20, choices=BasedOn.choices, default=BasedOn.START_DATE)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)

    class Meta:
        ordering = ["-date_start"]
        constraints = [
            models.UniqueConstraint(fields=["company", "name"], name="unique_payroll_period_name_per_company"),
            models.UniqueConstraint(
                fields=["company", "code"],
                condition=~models.Q(code=""),
                name="unique_payroll_period_code_per_company",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.date_start and self.date_end and self.date_end < self.date_start:
            errors["date_end"] = "End date must be on or after start date."
        if self.cutoff_date and self.date_start and self.date_end and not self.date_start <= self.cutoff_date <= self.date_end:
            errors["cutoff_date"] = "Cut-off date must be inside the payroll period."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.name


class PayrollPeriodLine(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        OPEN = "open", "Open"
        CLOSED = "closed", "Closed"

    period = models.ForeignKey(PayrollPeriod, on_delete=models.PROTECT, related_name="lines")
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(12)])
    date_start = models.DateField()
    date_end = models.DateField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)

    class Meta:
        ordering = ["date_start", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["period", "year", "month"], name="unique_payroll_period_month"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.date_start and self.date_end and self.date_end < self.date_start:
            errors["date_end"] = "End date must be on or after start date."
        if self.period_id and self.date_start and self.date_end and (
            self.date_start < self.period.date_start or self.date_end > self.period.date_end
        ):
            errors["date_start"] = "Monthly period must be inside its payroll period."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.year:04d}-{self.month:02d}"


class PayrollWorkDataCutoff(TimeStampedModel):
    class ComponentType(models.TextChoices):
        ATTENDANCE = "attendance", "Attendance"
        OVERTIME = "overtime", "Overtime"

    period = models.ForeignKey(PayrollPeriod, on_delete=models.PROTECT, related_name="work_data_cutoffs")
    component_type = models.CharField(max_length=20, choices=ComponentType.choices)
    date_from = models.DateField()
    date_to = models.DateField()
    cutoff_period_based_on = models.CharField(
        max_length=20,
        choices=PayrollPeriod.BasedOn.choices,
        default=PayrollPeriod.BasedOn.END_DATE,
    )

    class Meta:
        ordering = ["period_id", "component_type"]
        constraints = [
            models.UniqueConstraint(fields=["period", "component_type"], name="unique_payroll_work_cutoff_type")
        ]

    def clean(self):
        super().clean()
        if self.date_from and self.date_to and self.date_to < self.date_from:
            raise ValidationError({"date_to": "Cut-off end date must be on or after its start date."})

    def __str__(self):
        return f"{self.period} · {self.get_component_type_display()}"


class SalaryPayslipType(TimeStampedModel):
    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=120)
    sequence = models.PositiveIntegerField(default=10)
    active = models.BooleanField(default=True)
    is_flexible = models.BooleanField(default=False)

    class Meta:
        ordering = ["sequence", "name"]

    def save(self, *args, **kwargs):
        self.code = (self.code or "").strip().upper().replace(" ", "_")
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class SalaryCategory(TimeStampedModel):
    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=120)
    sequence = models.PositiveIntegerField(default=10)
    active = models.BooleanField(default=True)
    is_system_managed = models.BooleanField(default=False, editable=False)
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["sequence", "code"]

    def clean(self):
        super().clean()
        code = (self.code or "").strip().upper()
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*", code):
            raise ValidationError({
                "code": "Category Code must start with a letter and contain only uppercase letters, digits, and underscores."
            })

    def save(self, *args, **kwargs):
        self.code = (self.code or "").strip().upper()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.code} - {self.name}"


class SalaryComponent(TimeStampedModel):
    class ComponentType(models.TextChoices):
        EARNING = "earning", "Earning"
        DEDUCTION = "deduction", "Deduction"
        CONTRIBUTION = "contribution", "Employer Contribution"

    class Category(models.TextChoices):
        BASIC = "basic", "Basic"
        ALLOWANCE = "allowance", "Allowance"
        OTHER = "other", "Other Earning"
        DEDUCTION = "deduction", "Deduction"
        TAX = "tax", "Tax"
        CONTRIBUTION = "contribution", "Contribution"
        OTHERS = "others", "Others"

    class PayslipCategory(models.TextChoices):
        INCOME = "income", "Income"
        DEDUCTION = "deduction", "Deduction"
        TAKE_HOME_PAY = "take_home_pay", "Take Home Pay"

    class SourceType(models.TextChoices):
        CNB = "CNB", "Compensation & Benefits"
        TRANSACTION = "TRANSACTION", "Transaction"
        SYSTEM_CALCULATED = "SYSTEM_CALCULATED", "System Calculated"

    class ComputationMode(models.TextChoices):
        FIXED = "fixed", "Fixed Amount"
        PERCENTAGE = "percentage", "Percentage of Component"
        FORMULA = "formula", "Formula Builder"
        ADVANCED_SCRIPT = "advanced_script", "Advanced Script"
        PAYROLL_RUN = "payroll_run", "Payroll Run Calculation"

    class ApplyOn(models.TextChoices):
        ALL = "all", "All Employees"
        TAGS = "tags", "Employee Tags"
        DEPARTMENTS = "departments", "Departments"
        JOBS = "jobs", "Job Positions"
        CONTRACTS = "contracts", "Contracts"
        CONDITION = "condition", "Custom Condition"

    class TaxMethod(models.TextChoices):
        GROSS = "gross", "Gross"
        GROSS_UP = "gross_up", "Gross Up"
        NETT = "nett", "Nett"

    class ContributionCategory(models.TextChoices):
        NONE = "none", "None"
        PENSION = "pension", "Pension"
        HEALTH = "health", "Health"
        EMPLOYMENT = "employment", "Employment"
        OTHER = "other", "Other"
        TAX = "tax", "Tax"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="salary_components")
    code = models.CharField(max_length=64)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    localization_country = models.CharField(max_length=100, blank=True)
    localization_code = models.CharField(max_length=8, blank=True)
    component_type = models.CharField(
        max_length=16,
        choices=ComponentType.choices,
        default=ComponentType.EARNING,
    )
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.ALLOWANCE)
    payslip_category = models.CharField(
        max_length=20,
        choices=PayslipCategory.choices,
        default=PayslipCategory.INCOME,
    )
    source_type = models.CharField(max_length=20, choices=SourceType.choices, default=SourceType.CNB)
    salary_category = models.ForeignKey(
        SalaryCategory,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="salary_components",
    )
    computation_mode = models.CharField(
        max_length=20,
        choices=ComputationMode.choices,
        default=ComputationMode.FIXED,
    )
    apply_on = models.CharField(max_length=20, choices=ApplyOn.choices, default=ApplyOn.ALL)
    payslip_types = models.ManyToManyField(
        SalaryPayslipType,
        blank=True,
        related_name="salary_components",
    )
    employee_categories = models.ManyToManyField(
        "EmployeeCategory",
        blank=True,
        related_name="salary_components",
    )
    departments = models.ManyToManyField(
        Department,
        blank=True,
        related_name="salary_components",
    )
    job_positions = models.ManyToManyField(
        JobPosition,
        blank=True,
        related_name="salary_components",
    )
    contracts = models.ManyToManyField(
        EmploymentContract,
        blank=True,
        related_name="salary_components",
    )
    sequence = models.PositiveIntegerField(default=10)
    default_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    percentage = models.DecimalField(max_digits=9, decimal_places=4, default=0)
    percentage_base_component = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="percentage_dependants",
    )
    payroll_variable = models.ForeignKey(
        "PayrollVariable",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="salary_components",
    )
    formula = models.TextField(blank=True)
    advanced_script = models.TextField(blank=True)
    condition_expression = models.TextField(blank=True)
    show_on_payslip_printout = models.BooleanField(default=True)
    computed_component = models.BooleanField(default=False)
    exclude_from_thp = models.BooleanField(default=False)
    taxable = models.BooleanField(default=False)
    include_in_contribution_base = models.BooleanField(default=False)
    tax_method = models.CharField(max_length=16, choices=TaxMethod.choices, default=TaxMethod.GROSS)
    contribution_category = models.CharField(
        max_length=20,
        choices=ContributionCategory.choices,
        default=ContributionCategory.NONE,
    )
    is_employer_borne = models.BooleanField(default=False)
    is_system_managed = models.BooleanField(default=False, editable=False)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sequence", "code"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_salary_component_code_per_company")]

    CATEGORY_MATRIX = {
        Category.BASIC: ((PayslipCategory.INCOME, PayslipCategory.TAKE_HOME_PAY), None, False, ContributionCategory.NONE, True),
        Category.ALLOWANCE: ((PayslipCategory.INCOME, PayslipCategory.TAKE_HOME_PAY), None, False, ContributionCategory.NONE, True),
        Category.OTHER: ((PayslipCategory.INCOME, PayslipCategory.TAKE_HOME_PAY), None, False, ContributionCategory.NONE, True),
        Category.DEDUCTION: ((PayslipCategory.DEDUCTION,), PayslipCategory.DEDUCTION, False, ContributionCategory.NONE, False),
        Category.TAX: (tuple(PayslipCategory.values), None, False, ContributionCategory.NONE, False),
        Category.CONTRIBUTION: (tuple(PayslipCategory.values), PayslipCategory.DEDUCTION, True, ContributionCategory.OTHER, False),
        Category.OTHERS: (tuple(PayslipCategory.values), PayslipCategory.INCOME, False, ContributionCategory.NONE, False),
    }

    def clean(self):
        super().clean()
        errors = {}
        matrix = self.CATEGORY_MATRIX.get(self.category)
        if matrix and self.payslip_category not in matrix[0]:
            errors["payslip_category"] = (
                f"Category '{self.category}' can only use: {', '.join(matrix[0])}."
            )
        if self.default_amount is not None and self.default_amount < 0:
            errors["default_amount"] = "Default amount cannot be negative."
        if self.computation_mode == self.ComputationMode.PERCENTAGE:
            if not self.percentage_base_component_id:
                errors["percentage_base_component"] = "Percentage components require a base component."
            elif self.percentage_base_component_id == self.pk:
                errors["percentage_base_component"] = "A component cannot use itself as its base."
            else:
                seen = {self.pk} if self.pk else set()
                chain = [self.code or "this component"]
                cursor = self.percentage_base_component
                while cursor:
                    chain.append(cursor.code or str(cursor.pk))
                    if cursor.pk in seen:
                        errors["percentage_base_component"] = (
                            "Circular component dependency detected: " + " -> ".join(chain)
                        )
                        break
                    seen.add(cursor.pk)
                    cursor = cursor.percentage_base_component
        if self.computation_mode == self.ComputationMode.FORMULA and not self.formula.strip():
            errors["formula"] = "Formula computation requires an expression."
        if self.computation_mode == self.ComputationMode.ADVANCED_SCRIPT and not self.advanced_script.strip():
            errors["advanced_script"] = "Advanced Script computation requires a script."
        if self.apply_on == self.ApplyOn.CONDITION and not self.condition_expression.strip():
            errors["condition_expression"] = "Custom Condition applicability requires an expression."
        category_tokens_by_field = {}
        for field_name in ("formula", "condition_expression", "advanced_script"):
            expression = getattr(self, field_name) or ""
            if len(expression) > 10000:
                errors[field_name] = "Expression cannot exceed 10,000 characters."
            if re.search(
                r"\b(import|exec|eval|compile|open|globals|locals|builtins|self|env|cr|sudo|getattr|setattr|delattr|subprocess|lambda)\b|__|os\.|sys\.",
                expression,
                re.I,
            ):
                errors[field_name] = "Expression contains a blocked identifier."
            if "**" in expression:
                errors[field_name] = "Expression contains a blocked operator: **"
            field_tokens = set()
            for token in re.findall(r"\bCATEGORIES\.([A-Za-z][A-Za-z0-9_]*)\b", expression, re.I):
                if token != token.upper():
                    errors[field_name] = "Salary Category formula tokens must use uppercase codes."
                field_tokens.add(token.upper())
            field_tokens.update(
                token.upper()
                for token in re.findall(
                    r"\bTOTAL_BY_CATEGORY\s*\(\s*['\"]?([A-Za-z][A-Za-z0-9_]*)['\"]?\s*\)",
                    expression,
                    re.I,
                )
            )
            if field_tokens:
                category_tokens_by_field[field_name] = field_tokens
        for relation_name in ("percentage_base_component", "payroll_variable"):
            relation = getattr(self, relation_name, None)
            if relation is not None and relation.company_id != self.company_id:
                errors[relation_name] = "Related payroll configuration must belong to the same company."
        if self.salary_category_id and not self.salary_category.active:
            errors["salary_category"] = "Select an active Salary Category."
        category_tokens = set().union(*category_tokens_by_field.values()) if category_tokens_by_field else set()
        if category_tokens:
            active_codes = set(
                SalaryCategory.objects.filter(code__in=category_tokens, active=True)
                .order_by().values_list("code", flat=True)
            )
            unknown_codes = sorted(category_tokens - active_codes)
            if unknown_codes:
                for field_name, field_tokens in category_tokens_by_field.items():
                    unknown_for_field = sorted(field_tokens - active_codes)
                    if unknown_for_field:
                        errors[field_name] = (
                            "Unknown or inactive Salary Category token(s): " + ", ".join(unknown_for_field)
                        )
        if errors:
            raise ValidationError(errors)

    def _check_company_change_guard(self):
        reference_model = _reference_model_if_used(_SALARY_COMPONENT_REFERENCES, self.pk)
        if reference_model is not None:
            raise ValidationError({
                "company": (
                    "Salary component company cannot be changed because it is already used in "
                    f"{reference_model._meta.verbose_name}. Duplicate the component instead."
                )
            })

    @transaction.atomic
    def save(self, *args, **kwargs):
        normalized = (self.code or "").strip().upper().replace(" ", "_")
        if not normalized or not normalized.replace("_", "").isalnum():
            raise ValidationError({"code": "Component code may only contain letters, digits, and underscores."})
        if self.pk:
            original = type(self).objects.filter(pk=self.pk).values(
                "is_system_managed",
                "name",
                "code",
                "category",
                "payslip_category",
                "computation_mode",
                "active",
                "company_id",
                "default_amount",
                "formula",
                "advanced_script",
            ).first()
            protected_fields = {
                "name",
                "code",
                "category",
                "payslip_category",
                "computation_mode",
                "active",
                "company_id",
                "default_amount",
                "formula",
                "advanced_script",
            }
            if original and original["company_id"] != self.company_id:
                self._check_company_change_guard()
            if original and original["is_system_managed"] and any(
                original[field_name] != getattr(self, field_name)
                for field_name in protected_fields
            ):
                raise ValidationError(
                    "The identity and earning classification of a system-managed component are fixed."
                )
        self.code = normalized
        self.localization_code = (self.localization_code or "").strip().upper()
        if self.category == self.Category.CONTRIBUTION:
            self.component_type = self.ComponentType.CONTRIBUTION
        elif self.payslip_category == self.PayslipCategory.DEDUCTION:
            self.component_type = self.ComponentType.DEDUCTION
        else:
            self.component_type = self.ComponentType.EARNING
        self.full_clean()
        super().save(*args, **kwargs)
        validate_salary_package_dependencies(component_id=self.pk)

    def delete(self, *args, **kwargs):
        if self.is_system_managed:
            raise ValidationError("System-managed salary components cannot be deleted.")
        return super().delete(*args, **kwargs)

    def dependency_codes(self):
        dependencies = set()
        if self.computation_mode == self.ComputationMode.PERCENTAGE and self.percentage_base_component_id:
            dependencies.add(self.percentage_base_component.code)
        for expression in (self.formula, self.advanced_script, self.condition_expression):
            dependencies.update(re.findall(
                r"\bCOMPONENT\.([A-Z][A-Z0-9_]*)\b",
                expression or "",
            ))
        dependencies.discard(self.code)
        return dependencies

    def __str__(self):
        return f"{self.code} - {self.name}"


class TravelRequest(TimeStampedModel):
    class WorkflowState(models.TextChoices):
        DRAFT = "draft", "Draft"
        WAITING_APPROVAL = "waiting_approval", "Waiting for Approval"
        CONFIRMED = "confirmed", "Confirmed"
        ON_TRAVEL = "on_travel", "On Travel"
        RETURNED = "returned", "Returned"
        EXPENSE_CREATED = "expense_created", "Expense Created"
        REJECTED = "rejected", "Rejected"
        CANCELLED = "cancelled", "Cancelled"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="travel_requests")
    number = models.CharField(max_length=40, unique=True)
    destination = models.CharField(max_length=160)
    date_start = models.DateField()
    date_end = models.DateField()
    purpose = models.TextField()
    estimated_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    status = models.CharField(max_length=16, choices=ApprovalStatus.choices, default=ApprovalStatus.DRAFT)
    workflow_state = models.CharField(
        max_length=20,
        choices=WorkflowState.choices,
        default=WorkflowState.DRAFT,
        editable=False,
        db_index=True,
    )
    expected_use_date = models.DateField(blank=True, null=True)
    expected_settlement_date = models.DateField(blank=True, null=True)
    travel_package = models.ForeignKey(
        "TravelPackage",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="travel_requests",
    )
    need_cash_advance = models.BooleanField(default=True)
    need_expense = models.BooleanField(default=True)
    cash_advance = models.ForeignKey(
        "CashAdvance",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="travel_request_links",
    )
    expense_claim = models.ForeignKey(
        "gsshop_finance.ExpenseClaim",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="travel_request_links",
    )
    approved_at = models.DateTimeField(blank=True, null=True, editable=False)
    returned_at = models.DateTimeField(blank=True, null=True, editable=False)
    return_date = models.DateField(blank=True, null=True)
    cancel_reason = models.TextField(blank=True)
    cancelled_at = models.DateTimeField(blank=True, null=True, editable=False)
    approver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="travel_approvals")

    class Meta:
        ordering = ["-date_start"]

    def clean(self):
        super().clean()
        errors = {}
        if self.date_end and self.date_start and self.date_end < self.date_start:
            errors["date_end"] = "Travel return date must be on or after the departure date."
        if self.expected_settlement_date and self.expected_use_date and self.expected_settlement_date < self.expected_use_date:
            errors["expected_settlement_date"] = "Settlement date must be on or after the expected use date."
        if self.travel_package_id and self.employee_id and self.travel_package.company_id != self.employee.company_id:
            errors["travel_package"] = "Travel Package must belong to the employee company."
        if self.cash_advance_id and self.cash_advance.employee_id != self.employee_id:
            errors["cash_advance"] = "Cash Advance must belong to the travelling employee."
        if self.expense_claim_id and self.expense_claim.employee_id != self.employee_id:
            errors["expense_claim"] = "Expense Claim must belong to the travelling employee."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.number


class TrainingProgram(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        SCHEDULED = "scheduled", "Scheduled"
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="training_programs")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=140)
    trainer = models.CharField(max_length=140, blank=True)
    date_start = models.DateField()
    date_end = models.DateField()
    capacity = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["-date_start"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_training_program_code_per_company")]

    def __str__(self):
        return f"{self.code} - {self.name}"


class CashAdvance(TimeStampedModel):
    class WorkflowState(models.TextChoices):
        DRAFT = "draft", "Draft"
        WAITING_APPROVAL = "waiting_approval", "Waiting for Approval"
        CONFIRMED = "confirmed", "Confirmed"
        PARTIALLY_DISBURSED = "partially_disbursed", "Partially Disbursed"
        DISBURSED = "disbursed", "Disbursed"
        SETTLEMENT = "settlement", "Settlement"
        RETURNED = "returned", "Returned"
        SETTLED = "settled", "Settled"
        REJECTED = "rejected", "Rejected"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="cash_advances")
    number = models.CharField(max_length=40, unique=True)
    request_date = models.DateField(default=timezone.localdate)
    amount = models.DecimalField(max_digits=18, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    purpose = models.TextField()
    settlement_due_date = models.DateField(blank=True, null=True)
    disbursement_method = models.CharField(
        max_length=12,
        choices=PayrollPaymentMethod.choices,
        default=PayrollPaymentMethod.BANK,
    )
    payroll_period = models.ForeignKey(
        "PayrollPeriod",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="cash_advance_disbursements",
    )
    payroll_period_line = models.ForeignKey(
        "PayrollPeriodLine",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="cash_advance_disbursements",
    )
    payroll_state = models.CharField(
        max_length=12,
        choices=PayrollSourceState.choices,
        default=PayrollSourceState.NONE,
        editable=False,
    )
    payroll_run = models.ForeignKey(
        "PayrollRun",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="cash_advance_sources",
        editable=False,
    )
    payroll_payslip_line = models.ForeignKey(
        "PayslipLine",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="cash_advance_sources",
        editable=False,
    )
    payroll_reserved_at = models.DateTimeField(blank=True, null=True, editable=False)
    payroll_reserved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="cash_advance_payroll_reservations",
        editable=False,
    )
    payroll_settled_at = models.DateTimeField(blank=True, null=True, editable=False)
    status = models.CharField(max_length=16, choices=ApprovalStatus.choices, default=ApprovalStatus.DRAFT)
    expected_use_date = models.DateField(blank=True, null=True)
    workflow_state = models.CharField(
        max_length=20,
        choices=WorkflowState.choices,
        default=WorkflowState.DRAFT,
        editable=False,
        db_index=True,
    )
    disbursed_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    disbursement_reference = models.CharField(max_length=100, blank=True, editable=False)
    disbursement_date = models.DateTimeField(blank=True, null=True, editable=False)
    returned_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    return_date = models.DateField(blank=True, null=True, editable=False)
    closed_at = models.DateTimeField(blank=True, null=True, editable=False)
    closed_reason = models.CharField(max_length=24, blank=True, editable=False)
    approver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="cash_advance_approvals")

    class Meta:
        ordering = ["-request_date"]

    def clean(self):
        super().clean()
        errors = {}
        if self.disbursement_method == PayrollPaymentMethod.PAYROLL and not self.payroll_period_id:
            errors["payroll_period"] = "Select the Payroll Period for a payroll disbursement."
        if self.payroll_period_id and self.employee_id and self.payroll_period.company_id != self.employee.company_id:
            errors["payroll_period"] = "Payroll Period and employee must belong to the same company."
        if self.payroll_period_line_id and self.payroll_period_line.period_id != self.payroll_period_id:
            errors["payroll_period_line"] = "Payroll Period Line must belong to the selected Payroll Period."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.number


class CashAdvanceLine(TimeStampedModel):
    advance = models.ForeignKey(CashAdvance, on_delete=models.CASCADE, related_name="lines")
    sequence = models.PositiveIntegerField(default=10)
    product = models.ForeignKey("ExpenseProduct", on_delete=models.PROTECT, related_name="advance_lines")
    quantity = models.DecimalField(max_digits=12, decimal_places=2, default=1, validators=[MinValueValidator(Decimal("0.01"))])
    request_amount = models.DecimalField(max_digits=18, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    subtotal = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)

    class Meta:
        ordering = ["sequence", "pk"]
        indexes = [models.Index(fields=["advance", "sequence", "id"], name="hr_advance_line_order_idx")]
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="hr_advance_line_positive_qty"),
            models.CheckConstraint(condition=models.Q(request_amount__gt=0), name="hr_advance_line_positive_rate"),
            models.UniqueConstraint(fields=["advance", "product"], name="hr_advance_line_unique_product"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.product_id:
            if not self.product.active or self.product.activity_type != ExpenseProduct.ActivityType.ADVANCE:
                errors["product"] = "Select an active advance product."
            advance = getattr(self, "advance", None)
            if advance and advance.employee_id and self.product.company_id != advance.employee.company_id:
                errors["product"] = "Advance product must belong to the employee company."
        if self.quantity is not None and self.quantity <= 0:
            errors["quantity"] = "Quantity must be greater than zero."
        if self.request_amount is not None and self.request_amount <= 0:
            errors["request_amount"] = "Request amount must be greater than zero."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.subtotal = (self.quantity * self.request_amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.advance} · {self.product}"


class CashAdvanceDisbursement(TimeStampedModel):
    class Method(models.TextChoices):
        BANK = "bank", "Bank Transfer"
        CASH = "cash", "Cash"
        PAYROLL = "payroll", "Payroll"
        CHEQUE = "cheque", "Cheque"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        POSTED = "posted", "Posted"
        CANCELLED = "cancelled", "Cancelled"

    advance = models.ForeignKey(CashAdvance, on_delete=models.PROTECT, related_name="disbursements")
    amount = models.DecimalField(max_digits=18, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    method = models.CharField(max_length=12, choices=Method.choices, default=Method.BANK)
    disbursement_date = models.DateTimeField(default=timezone.now)
    reference = models.CharField(max_length=100)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="cash_advance_disbursements",
    )
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-disbursement_date", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["advance", "reference"], name="unique_cash_advance_disbursement_reference"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.advance_id and self.advance.status != ApprovalStatus.APPROVED:
            errors["advance"] = "Only an approved Cash Advance can be disbursed."
        if self.amount is not None and self.amount <= 0:
            errors["amount"] = "Disbursement amount must be greater than zero."
        if self.advance_id and self.amount and self.status != self.Status.CANCELLED:
            posted = self.advance.disbursements.filter(status=self.Status.POSTED).exclude(pk=self.pk).aggregate(
                total=models.Sum("amount")
            )["total"] or Decimal("0.00")
            if posted + self.amount > self.advance.amount:
                errors["amount"] = "Total disbursements cannot exceed the approved advance amount."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.advance} · {self.reference}"


class CashAdvanceReturn(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        POSTED = "posted", "Posted"
        CANCELLED = "cancelled", "Cancelled"

    advance = models.ForeignKey(CashAdvance, on_delete=models.PROTECT, related_name="returns")
    amount = models.DecimalField(max_digits=18, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    return_date = models.DateField(default=timezone.localdate)
    reference = models.CharField(max_length=100)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="cash_advance_returns",
    )
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-return_date", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["advance", "reference"], name="unique_cash_advance_return_reference"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.advance_id:
            disbursed = self.advance.disbursements.filter(status=CashAdvanceDisbursement.Status.POSTED).aggregate(
                total=models.Sum("amount")
            )["total"] or Decimal("0.00")
            returned = self.advance.returns.filter(status=self.Status.POSTED).exclude(pk=self.pk).aggregate(
                total=models.Sum("amount")
            )["total"] or Decimal("0.00")
            if self.amount and self.amount > disbursed - returned:
                errors["amount"] = "Return amount cannot exceed the outstanding disbursed advance."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.advance} · {self.reference}"


class TravelRequestLine(TimeStampedModel):
    request = models.ForeignKey(TravelRequest, on_delete=models.CASCADE, related_name="lines")
    category = models.CharField(max_length=40)
    description = models.CharField(max_length=240)
    quantity = models.DecimalField(max_digits=12, decimal_places=2, default=1, validators=[MinValueValidator(Decimal("0.01"))])
    unit_amount = models.DecimalField(max_digits=18, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    subtotal = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    receipt_required = models.BooleanField(default=False)

    class Meta:
        ordering = ["category", "pk"]

    def clean(self):
        super().clean()
        errors = {}
        if self.request_id and self.request.employee_id and self.request.employee.company_id:
            if self.quantity <= 0:
                errors["quantity"] = "Quantity must be greater than zero."
            if self.unit_amount <= 0:
                errors["unit_amount"] = "Unit amount must be greater than zero."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.subtotal = (self.quantity * self.unit_amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.request} · {self.category}"


class HRExpenseClaimAttachment(TimeStampedModel):
    expense = models.ForeignKey(
        "gsshop_finance.ExpenseClaim",
        on_delete=models.CASCADE,
        related_name="hr_attachments",
    )
    line = models.ForeignKey(
        "gsshop_finance.ExpenseClaimLine",
        on_delete=models.CASCADE,
        blank=True,
        null=True,
        related_name="hr_attachments",
    )
    name = models.CharField(max_length=180)
    content_type = models.CharField(max_length=120, blank=True)
    file_content = models.BinaryField()
    file_hash = models.CharField(max_length=64, editable=False)
    file_size = models.PositiveBigIntegerField(default=0, editable=False)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="hr_expense_attachments")
    uploaded_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        ordering = ["-uploaded_at", "-pk"]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Expense attachments are immutable; upload a replacement attachment.")
        if self.line_id and self.line.expense_id != self.expense_id:
            raise ValidationError("Expense attachment line must belong to the expense claim.")
        if self.file_content:
            import hashlib

            self.file_hash = hashlib.sha256(bytes(self.file_content)).hexdigest()
            self.file_size = len(self.file_content)
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Expense attachments cannot be deleted from an approved claim.")

    def __str__(self):
        return f"{self.expense} · {self.name}"


class HRExpenseClaimTaxLine(TimeStampedModel):
    expense = models.ForeignKey("gsshop_finance.ExpenseClaim", on_delete=models.CASCADE, related_name="hr_tax_lines")
    code = models.CharField(max_length=40)
    rate = models.DecimalField(max_digits=7, decimal_places=4, default=0, validators=[MinValueValidator(Decimal("0"))])
    base_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0, validators=[MinValueValidator(Decimal("0"))])
    tax_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    jurisdiction = models.CharField(max_length=3, default="ID")

    class Meta:
        ordering = ["code", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["expense", "code"], name="unique_hr_expense_tax_code"),
        ]

    def clean(self):
        super().clean()
        self.jurisdiction = (self.jurisdiction or "").strip().upper()
        if self.jurisdiction and len(self.jurisdiction) not in {2, 3}:
            raise ValidationError({"jurisdiction": "Use a two or three-letter country code."})

    def save(self, *args, **kwargs):
        self.tax_amount = (self.base_amount * self.rate / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.expense} · {self.code}"


class HRExpenseReimbursement(TimeStampedModel):
    class Method(models.TextChoices):
        BANK = "bank", "Bank / Cash"
        PAYROLL = "payroll", "Payroll"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        RESERVED = "reserved", "Reserved"
        POSTED = "posted", "Posted"
        CANCELLED = "cancelled", "Cancelled"

    expense = models.ForeignKey("gsshop_finance.ExpenseClaim", on_delete=models.PROTECT, related_name="hr_reimbursements")
    amount = models.DecimalField(max_digits=18, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    method = models.CharField(max_length=12, choices=Method.choices, default=Method.BANK)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    reference = models.CharField(max_length=100)
    payment_date = models.DateTimeField(blank=True, null=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="hr_expense_reimbursements")
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["expense", "reference"], name="unique_hr_expense_reimbursement_reference"),
        ]

    def clean(self):
        super().clean()
        if self.expense_id and self.expense.status not in {"approved", "waiting_payroll", "paid", "closed"}:
            raise ValidationError({"expense": "Only an approved Expense Claim can be reimbursed."})
        if self.amount and self.expense_id:
            existing = self.expense.hr_reimbursements.filter(status__in={self.Status.RESERVED, self.Status.POSTED}).exclude(pk=self.pk).aggregate(total=models.Sum("amount"))["total"] or Decimal("0.00")
            if existing + self.amount > self.expense.amount:
                raise ValidationError({"amount": "Total reimbursements cannot exceed the Expense Claim amount."})

    def __str__(self):
        return f"{self.expense} · {self.reference}"


class EmployeeLoanRequestHistory(TimeStampedModel):
    request = models.ForeignKey("EmployeeLoanRequest", on_delete=models.PROTECT, related_name="history")
    from_status = models.CharField(max_length=16, blank=True)
    to_status = models.CharField(max_length=16)
    action = models.CharField(max_length=40)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="employee_loan_request_history")
    reason = models.TextField(blank=True)
    snapshot = models.JSONField(default=dict, blank=True)
    occurred_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-occurred_at", "-pk"]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Loan request history is immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Loan request history is immutable.")

    def __str__(self):
        return f"{self.request} · {self.action}"


class EmployeeLoanScheduleSnapshot(TimeStampedModel):
    request = models.ForeignKey("EmployeeLoanRequest", on_delete=models.PROTECT, related_name="schedule_snapshots")
    version = models.PositiveIntegerField(default=1)
    calculation_method = models.CharField(max_length=16)
    principal = models.DecimalField(max_digits=18, decimal_places=2)
    total_interest = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    total_repayment = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    generated_at = models.DateTimeField(default=timezone.now)
    generated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="employee_loan_schedule_snapshots")
    schedule = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-version", "-generated_at"]
        constraints = [
            models.UniqueConstraint(fields=["request", "version"], name="unique_employee_loan_schedule_version"),
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Loan schedule snapshots are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Loan schedule snapshots are immutable.")

    def __str__(self):
        return f"{self.request} · v{self.version}"


class HRSetting(TimeStampedModel):
    class OvertimeAppliedTo(models.TextChoices):
        PAYSLIP = "payslip", "Payslip"
        EXTRA_LEAVE = "extra_leave", "Extra Leave"

    company = models.OneToOneField(Company, on_delete=models.PROTECT, related_name="hr_setting")
    standard_hours_per_day = models.DecimalField(max_digits=4, decimal_places=2, default=8)
    attendance_tolerance_minutes = models.PositiveIntegerField(default=15)
    leave_approval_levels = models.PositiveSmallIntegerField(default=1, validators=[MinValueValidator(1), MaxValueValidator(5)])
    overtime_approval_required = models.BooleanField(default=True)
    overtime_applied_to = models.CharField(
        max_length=20,
        choices=OvertimeAppliedTo.choices,
        default=OvertimeAppliedTo.PAYSLIP,
        verbose_name="Overtime Compensation Method",
    )
    overtime_extra_leave_type = models.ForeignKey(
        "LeaveType",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="overtime_hr_settings",
        verbose_name="Overtime Target Leave Type",
    )
    combine_split_overtime_periods = models.BooleanField(default=False)
    actual_overtime_from_attendance = models.BooleanField(default=False)
    actual_overtime_allow_exceed_planned = models.BooleanField(default=False)
    employee_change_request_attachment = models.BooleanField(
        default=False,
        help_text="Require one supporting attachment before an employee change request can be submitted.",
    )
    attendance_change_past_date_limit = models.PositiveIntegerField(
        default=0,
        help_text="Maximum age in days for an Attendance Change Request; zero disables the limit.",
    )
    attendance_change_attachment = models.BooleanField(
        default=False,
        help_text="Require evidence on every corrected Attendance Change Request line.",
    )
    use_face_recognition = models.BooleanField(
        default=False,
        help_text="Require an enrolled face and live camera verification for self-service attendance.",
    )
    face_similarity_threshold = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        default=Decimal("0.8000"),
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("1"))],
        help_text="Minimum face similarity from 0.0 to 1.0.",
    )
    allow_out_of_radius_attendance = models.BooleanField(
        default=False,
        help_text="Allow GPS punches outside the configured radius when the employee enters a reason.",
    )
    payroll_currency = models.CharField(max_length=3, default="IDR")

    class Meta:
        ordering = ["company__name"]

    def __str__(self):
        return f"HR Settings - {self.company}"


class HRCountryPolicyProfile(TimeStampedModel):
    class Country(models.TextChoices):
        INDONESIA = "ID", "Indonesia"
        SINGAPORE = "SG", "Singapore"
        MALAYSIA = "MY", "Malaysia"
        PHILIPPINES = "PH", "Philippines"
        THAILAND = "TH", "Thailand"
        AUSTRALIA = "AU", "Australia"
        GENERIC = "GEN", "Generic"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="hr_country_policies")
    country_code = models.CharField(max_length=3, choices=Country.choices, default=Country.INDONESIA)
    effective_date = models.DateField(default=timezone.localdate)
    active = models.BooleanField(default=True)
    policy_settings = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["company__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "effective_date"],
                name="unique_hr_country_policy_effective_date",
            ),
        ]

    def clean(self):
        super().clean()
        self.country_code = (self.country_code or "GEN").strip().upper()
        if self.country_code not in {value for value, _label in self.Country.choices}:
            raise ValidationError({"country_code": "Select a supported HR country policy."})

    def __str__(self):
        return f"{self.company} · {self.country_code}"


class ExpenseAdvancePayrollConfiguration(TimeStampedModel):
    company = models.OneToOneField(
        Company,
        on_delete=models.PROTECT,
        related_name="expense_advance_payroll_configuration",
    )
    enable_payroll_disbursement = models.BooleanField(default=False)
    cash_advance_component = models.ForeignKey(
        "SalaryComponent",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="cash_advance_payroll_configurations",
    )
    enable_payroll_reimbursement = models.BooleanField(default=False)
    expense_reimbursement_component = models.ForeignKey(
        "SalaryComponent",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="expense_reimbursement_payroll_configurations",
    )

    class Meta:
        ordering = ["company__name"]

    def clean(self):
        super().clean()
        errors = {}
        for enabled_field, component_field, label in (
            ("enable_payroll_disbursement", "cash_advance_component", "Cash Advance"),
            ("enable_payroll_reimbursement", "expense_reimbursement_component", "Expense Reimbursement"),
        ):
            component = getattr(self, component_field)
            if getattr(self, enabled_field) and component is None:
                errors[component_field] = f"{label} payroll integration requires a Salary Component."
            if component is not None:
                if component.company_id != self.company_id:
                    errors[component_field] = "Salary Component must belong to the configuration company."
                elif component.component_type != SalaryComponent.ComponentType.EARNING:
                    errors[component_field] = "Select an earning Salary Component."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"Expense & Advance Payroll - {self.company}"


class LoanType(TimeStampedModel):
    class InterestMethod(models.TextChoices):
        FLAT = "flat", "Flat"
        DECLINING = "declining", "Declining Balance"
        NONE = "none", "No Interest"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="employee_loan_types")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    interest_method = models.CharField(max_length=16, choices=InterestMethod.choices, default=InterestMethod.FLAT)
    default_interest_rate = models.DecimalField(max_digits=6, decimal_places=3, default=0)
    maximum_term_months = models.PositiveIntegerField(default=12)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_loan_type_code_per_company")]

    def __str__(self):
        return f"{self.code} - {self.name}"


class LoanPolicy(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="employee_loan_policies")
    loan_type = models.ForeignKey(LoanType, on_delete=models.PROTECT, related_name="policies")
    name = models.CharField(max_length=120)
    minimum_service_months = models.PositiveIntegerField(default=0)
    maximum_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    maximum_installment_ratio = models.DecimalField(max_digits=5, decimal_places=2, default=30, help_text="Maximum percentage of salary.")
    allow_payroll_disbursement = models.BooleanField(default=False)
    payroll_disbursement_component = models.ForeignKey(
        "SalaryComponent",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="loan_disbursement_policies",
    )
    allow_payroll_repayment = models.BooleanField(default=False)
    payroll_repayment_component = models.ForeignKey(
        "SalaryComponent",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="loan_repayment_policies",
    )
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "name"], name="unique_loan_policy_name_per_company")]

    def clean(self):
        super().clean()
        errors = {}
        if self.loan_type_id and self.company_id and self.loan_type.company_id != self.company_id:
            errors["loan_type"] = "Loan Type must belong to the policy company."
        for enabled_field, component_field, component_type in (
            ("allow_payroll_disbursement", "payroll_disbursement_component", SalaryComponent.ComponentType.EARNING),
            ("allow_payroll_repayment", "payroll_repayment_component", SalaryComponent.ComponentType.DEDUCTION),
        ):
            component = getattr(self, component_field)
            if getattr(self, enabled_field) and component is None:
                errors[component_field] = "Select the Salary Component used by this payroll option."
            if component is not None:
                if component.company_id != self.company_id:
                    errors[component_field] = "Salary Component must belong to the policy company."
                elif component.component_type != component_type:
                    errors[component_field] = (
                        "Payroll disbursement requires an earning component."
                        if component_type == SalaryComponent.ComponentType.EARNING
                        else "Payroll repayment requires a deduction component."
                    )
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.name


class CareerTransitionType(TimeStampedModel):
    class Category(models.TextChoices):
        PROMOTION = "promotion", "Promotion"
        TRANSFER = "transfer", "Transfer"
        DEMOTION = "demotion", "Demotion"
        RESIGNATION = "resignation", "Resignation"
        TERMINATION = "termination", "Termination"
        RETIREMENT = "retirement", "Retirement"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="career_transition_types")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    category = models.CharField(max_length=20, choices=Category.choices)
    requires_clearance = models.BooleanField(default=False)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_transition_type_code_per_company")]

    def __str__(self):
        return f"{self.code} - {self.name}"


class CareerTransitionLetter(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="career_transition_letters")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    subject = models.CharField(max_length=180)
    template_body = models.TextField(help_text="Use plain text placeholders such as employee_name and effective_date.")
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_transition_letter_code_per_company")]

    def __str__(self):
        return f"{self.code} - {self.name}"


class CareerTransitionRequest(TimeStampedModel):
    organization_branch_lookup = "employee__branch"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="career_transition_requests")
    number = models.CharField(max_length=40, unique=True)
    transition_type = models.ForeignKey(CareerTransitionType, on_delete=models.PROTECT, related_name="requests")
    effective_date = models.DateField()
    current_position = models.CharField(max_length=120, blank=True)
    new_position = models.CharField(max_length=120, blank=True)
    target_branch = models.ForeignKey(
        "organization.Branch",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="career_transition_requests",
    )
    target_department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="career_transition_requests",
    )
    target_job_position = models.ForeignKey(
        JobPosition,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="career_transition_requests",
    )
    target_supervisor = models.ForeignKey(
        Employee,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="incoming_career_transition_requests",
    )
    reason = models.TextField(blank=True)
    status = models.CharField(max_length=16, choices=ApprovalStatus.choices, default=ApprovalStatus.DRAFT)
    approver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="career_transition_approvals")
    applied_at = models.DateTimeField(blank=True, null=True, editable=False)
    applied_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        editable=False,
        related_name="applied_career_transitions",
    )

    class Meta:
        ordering = ["-effective_date", "number"]

    def clean(self):
        super().clean()
        errors = {}
        if self.employee_id and self.transition_type_id:
            company_id = self.employee.company_id
            if self.transition_type.company_id != company_id:
                errors["transition_type"] = "Transition type must belong to the employee company."
            elif not self.transition_type.active:
                errors["transition_type"] = "Select an active transition type."
            for field_name, label in (
                ("target_branch", "Branch"),
                ("target_department", "Department"),
                ("target_job_position", "Job position"),
                ("target_supervisor", "Supervisor"),
            ):
                related_id = getattr(self, f"{field_name}_id")
                if related_id and getattr(self, field_name).company_id != company_id:
                    errors[field_name] = f"{label} must belong to the employee company."
            if self.target_supervisor_id and self.target_supervisor_id == self.employee_id:
                errors["target_supervisor"] = "An employee cannot supervise themselves."
            internal_categories = {
                CareerTransitionType.Category.PROMOTION,
                CareerTransitionType.Category.TRANSFER,
                CareerTransitionType.Category.DEMOTION,
            }
            if self.transition_type.category in internal_categories and not any(
                (self.target_branch_id, self.target_department_id, self.target_job_position_id, self.target_supervisor_id)
            ):
                errors["target_job_position"] = "Choose at least one target organization value."
            if self.transition_type.category not in internal_categories and any(
                (self.target_branch_id, self.target_department_id, self.target_job_position_id, self.target_supervisor_id)
            ):
                errors["target_branch"] = "Exit transitions cannot contain target organization values."
            if self.target_job_position_id and self.target_department_id:
                position_department_id = self.target_job_position.department_id
                if position_department_id and position_department_id != self.target_department_id:
                    errors["target_job_position"] = "Job position must belong to the target department."
            if self.effective_date and self.effective_date < self.employee.join_date:
                errors["effective_date"] = "Effective date cannot be before the employee join date."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.number


class TravelPackage(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="travel_packages")
    name = models.CharField(max_length=120)
    destination_group = models.CharField(max_length=120)
    daily_allowance = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    lodging_limit = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    transport_limit = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "name"], name="unique_travel_package_name_per_company")]

    def __str__(self):
        return self.name


class TrainingCourse(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="hr_training_courses")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=140)
    category = models.CharField(max_length=100, blank=True)
    duration_hours = models.DecimalField(max_digits=7, decimal_places=2, default=1)
    description = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_training_course_code_per_company")]

    def __str__(self):
        return f"{self.code} - {self.name}"


class TrainingTrainer(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="hr_training_trainers")
    name = models.CharField(max_length=140)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=40, blank=True)
    specialties = models.TextField(blank=True)
    external = models.BooleanField(default=False)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class TrainingConduct(TimeStampedModel):
    class TrainingType(models.TextChoices):
        INTERNAL = "internal", "Internal Training"
        PUBLIC = "public", "Public Training"

    class TrainingSource(models.TextChoices):
        COURSE = "course", "Course"
        PROGRAM = "program", "Program"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        OPEN = "open", "Open"
        UPCOMING = "upcoming", "Upcoming"
        ON_GOING = "on_going", "On Going"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="training_conducts", blank=True, null=True)
    name = models.CharField(max_length=255, blank=True)
    training_type = models.CharField(max_length=20, choices=TrainingType.choices, default=TrainingType.INTERNAL)
    training_source = models.CharField(max_length=20, choices=TrainingSource.choices, default=TrainingSource.COURSE)
    course = models.ForeignKey(TrainingCourse, on_delete=models.PROTECT, related_name="conducts", blank=True, null=True)
    program = models.ForeignKey(TrainingProgram, on_delete=models.PROTECT, related_name="conducts", blank=True, null=True)
    pic = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="managed_training_conducts", blank=True, null=True)
    trainer = models.ForeignKey(TrainingTrainer, on_delete=models.SET_NULL, blank=True, null=True, related_name="conducts")
    reference = models.CharField(max_length=40, unique=True, blank=True)
    date_start = models.DateField(blank=True, null=True)
    date_end = models.DateField(blank=True, null=True)
    location = models.CharField(max_length=160, blank=True)
    participant_count = models.PositiveIntegerField(default=0)
    request_count = models.PositiveIntegerField(default=0)
    use_minimum_participant = models.BooleanField(default=False)
    minimum_participants = models.PositiveIntegerField(blank=True, null=True)
    use_maximum_participant = models.BooleanField(default=False)
    maximum_participants = models.PositiveIntegerField(blank=True, null=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-date_start", "name"]

    def clean(self):
        super().clean()
        if self.training_source == self.TrainingSource.COURSE and not self.course_id:
            raise ValidationError({"course": "Training Course is required for Course source."})
        if self.training_source == self.TrainingSource.PROGRAM and not self.program_id:
            raise ValidationError({"program": "Training Program is required for Program source."})
        if self.training_type != self.TrainingType.PUBLIC:
            self.use_minimum_participant = False
            self.minimum_participants = None
            self.use_maximum_participant = False
            self.maximum_participants = None
        if self.use_minimum_participant and not self.minimum_participants:
            raise ValidationError({"minimum_participants": "Minimum Participants must be greater than zero."})
        if self.use_maximum_participant and not self.maximum_participants:
            raise ValidationError({"maximum_participants": "Maximum Participants must be greater than zero."})
        if (
            self.use_minimum_participant
            and self.use_maximum_participant
            and self.maximum_participants < self.minimum_participants
        ):
            raise ValidationError({"maximum_participants": "Maximum Participants cannot be lower than Minimum Participants."})

    def save(self, *args, **kwargs):
        if self.training_source == self.TrainingSource.COURSE:
            self.program = None
        else:
            self.course = None
        if not self.reference:
            prefix = "PUB" if self.training_type == self.TrainingType.PUBLIC else "INT"
            self.reference = f"TRN/{prefix}/{uuid.uuid4().hex[:8].upper()}"
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name or self.reference


class TrainingConductSchedule(TimeStampedModel):
    conduct = models.ForeignKey(TrainingConduct, on_delete=models.CASCADE, related_name="schedule_lines")
    sequence = models.PositiveIntegerField(default=1)
    course = models.ForeignKey(TrainingCourse, on_delete=models.PROTECT, related_name="conduct_schedule_lines")
    trainer = models.ForeignKey(TrainingTrainer, on_delete=models.SET_NULL, blank=True, null=True, related_name="conduct_schedule_lines")
    notes = models.CharField(max_length=240, blank=True)
    start_date = models.DateField()
    end_date = models.DateField()
    start_time = models.TimeField()
    end_time = models.TimeField()

    class Meta:
        ordering = ["sequence", "start_date", "start_time"]

    def clean(self):
        super().clean()
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "End Date cannot be earlier than Start Date."})
        if self.start_date and self.end_date and self.start_time and self.end_time and self.start_date == self.end_date and self.end_time <= self.start_time:
            raise ValidationError({"end_time": "End Time must be later than Start Time."})

    def __str__(self):
        return f"{self.conduct} · {self.course}"


class TrainingConductParticipant(TimeStampedModel):
    class Status(models.TextChoices):
        ENROLLED = "enrolled", "Enrolled"
        ATTENDED = "attended", "Attended"
        ABSENT = "absent", "Absent"
        CANCELLED = "cancelled", "Cancelled"

    conduct = models.ForeignKey(TrainingConduct, on_delete=models.CASCADE, related_name="participant_lines")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="training_participations")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ENROLLED)
    notes = models.CharField(max_length=240, blank=True)

    class Meta:
        ordering = ["employee__name"]
        constraints = [
            models.UniqueConstraint(fields=["conduct", "employee"], name="unique_training_conduct_participant")
        ]

    def __str__(self):
        return f"{self.conduct} · {self.employee}"


class ExpenseProduct(TimeStampedModel):
    class ActivityType(models.TextChoices):
        ADVANCE = "advance", "Advance"
        EXPENSE = "expense", "Expense"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="employee_expense_products")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    category = models.CharField(max_length=100, blank=True)
    standard_price = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    maximum_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    receipt_required = models.BooleanField(default=True)
    activity_type = models.CharField(max_length=10, choices=ActivityType.choices, default=ActivityType.EXPENSE)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_expense_product_code_per_company")]

    def __str__(self):
        return f"{self.code} - {self.name}"


class PayrollRun(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        CALCULATING = "calculating", "Calculating"
        READY = "ready", "Ready"
        CHECKED = "checked", "Checked"
        PREVIEWING = "previewing", "Building Preview"
        PREVIEWED = "previewed", "Previewed"
        GENERATING = "generating", "Generating Payslips"
        GENERATED = "generated", "Payslips Generated"
        SUBMITTED = "submitted", "Waiting for Approval"
        APPROVED = "approved", "Approved"
        FINALIZED = "finalized", "Finalized"
        DISBURSED = "disbursed", "Disbursed"
        REJECTED = "rejected", "Rejected"
        FAILED = "failed", "Processing Failed"
        POSTED = "posted", "Posted"
        CANCELLED = "cancelled", "Cancelled"

    class SelectionMode(models.TextChoices):
        EMPLOYEE = "employee", "By Employee"
        DEPARTMENT = "department", "By Department"
        JOB_POSITION = "job_position", "By Job Position"
        EMPLOYEE_TAG = "employee_tag", "By Employee Tag"
        ALL = "all", "All Eligible Employees"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="payroll_runs")
    period = models.ForeignKey(PayrollPeriod, on_delete=models.PROTECT, related_name="payroll_runs")
    period_line = models.ForeignKey(
        PayrollPeriodLine,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="payroll_runs",
    )
    payslip_type = models.ForeignKey(
        SalaryPayslipType,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="payroll_runs",
    )
    salary_package = models.ForeignKey(
        "SalaryPackage",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="flexible_payroll_runs",
    )
    number = models.CharField(max_length=40, unique=True)
    currency = models.CharField(max_length=3, default="IDR")
    payment_date = models.DateField(blank=True, null=True)
    selection_mode = models.CharField(max_length=20, choices=SelectionMode.choices, default=SelectionMode.ALL)
    selected_employees = models.ManyToManyField(Employee, blank=True, related_name="selected_payroll_runs")
    selected_departments = models.ManyToManyField(Department, blank=True, related_name="selected_payroll_runs")
    selected_job_positions = models.ManyToManyField("JobPosition", blank=True, related_name="selected_payroll_runs")
    selected_employee_categories = models.ManyToManyField(
        "EmployeeCategory",
        blank=True,
        related_name="selected_payroll_runs",
    )
    final_run = models.BooleanField(default=False)
    is_final_computation = models.BooleanField(default=False)
    pending_transaction_bypass = models.BooleanField(default=False)
    pending_transaction_bypass_reason = models.TextField(blank=True)
    pending_transaction_bypassed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="bypassed_payroll_runs",
        editable=False,
    )
    pending_transaction_bypassed_at = models.DateTimeField(blank=True, null=True, editable=False)
    pending_transaction_bypass_snapshot = models.JSONField(default=dict, blank=True, editable=False)
    approval_status = models.CharField(
        max_length=20,
        choices=[
            ("not_required", "Approval Not Required"),
            ("pending", "Pending"),
            ("approved", "Approved"),
            ("rejected", "Rejected"),
        ],
        default="not_required",
    )
    approval_rejection_reason = models.TextField(blank=True, editable=False)
    approved_at = models.DateTimeField(blank=True, null=True, editable=False)
    employee_count = models.PositiveIntegerField(default=0)
    gross_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    deduction_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    contribution_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    net_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    checklist_checked_at = models.DateTimeField(blank=True, null=True, editable=False)
    checklist_blocking_count = models.PositiveIntegerField(default=0, editable=False)
    preview_cursor = models.PositiveBigIntegerField(default=0, editable=False)
    preview_count = models.PositiveIntegerField(default=0, editable=False)
    preview_blocking_count = models.PositiveIntegerField(default=0, editable=False)
    preview_period_start = models.DateField(blank=True, null=True, editable=False)
    preview_period_end = models.DateField(blank=True, null=True, editable=False)
    previewed_at = models.DateTimeField(blank=True, null=True, editable=False)
    generation_cursor = models.PositiveBigIntegerField(default=0, editable=False)
    generated_count = models.PositiveIntegerField(default=0, editable=False)
    generated_at = models.DateTimeField(blank=True, null=True, editable=False)
    processing_error = models.CharField(max_length=255, blank=True, editable=False)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def clean(self):
        super().clean()
        errors = {}
        if self.period_id and self.period.company_id != self.company_id:
            errors["period"] = "Payroll period must belong to the selected company."
        if self.period_line_id and self.period_line.period_id != self.period_id:
            errors["period_line"] = "Payroll period line must belong to the selected period."
        if self.payslip_type_id and not self.payslip_type.active:
            errors["payslip_type"] = "Select an active payslip type."
        if self.salary_package_id and self.salary_package.company_id != self.company_id:
            errors["salary_package"] = "Salary package must belong to the payroll company."
        is_flexible = bool(self.payslip_type_id and self.payslip_type.is_flexible)
        if is_flexible and self.final_run:
            errors["final_run"] = "Flexible Payroll uses Final Computation instead of Final Run."
        if not is_flexible and self.is_final_computation:
            errors["is_final_computation"] = "Final Computation is only available for Flexible Payroll."
        if not is_flexible and self.salary_package_id:
            errors["salary_package"] = "Salary Package is only available for Flexible Payroll."
        if self.pending_transaction_bypass and len(self.pending_transaction_bypass_reason.strip()) < 12:
            errors["pending_transaction_bypass_reason"] = "Enter a specific bypass reason of at least 12 characters."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.company_id:
            self.currency = self.currency or self.company.currency
        if self.period_line_id:
            self.payment_date = self.payment_date or self.period_line.date_end
        elif self.period_id:
            self.payment_date = self.payment_date or self.period.date_end
        super().save(*args, **kwargs)

    def __str__(self):
        return self.number


class PayrollRunFlexibleLine(TimeStampedModel):
    payroll_run = models.ForeignKey(
        PayrollRun,
        on_delete=models.PROTECT,
        related_name="flexible_lines",
    )
    sequence = models.PositiveIntegerField(default=10)
    component = models.ForeignKey(
        SalaryComponent,
        on_delete=models.PROTECT,
        related_name="flexible_payroll_lines",
    )
    component_code = models.CharField(max_length=64, editable=False)
    component_name = models.CharField(max_length=120, editable=False)
    component_category = models.CharField(max_length=20, editable=False)
    component_payslip_category = models.CharField(max_length=20, blank=True, editable=False)
    compensation_line = models.ForeignKey(
        "CompensationBenefitLine",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="flexible_payroll_lines",
        editable=False,
    )
    amount = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        default=0,
        editable=False,
        help_text="Frozen representative amount; employee-specific C&B values are resolved at calculation time.",
    )

    class Meta:
        ordering = ["payroll_run_id", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["payroll_run", "component"],
                name="unique_flexible_payroll_component",
            ),
            models.UniqueConstraint(
                fields=["payroll_run", "sequence"],
                name="unique_flexible_payroll_sequence",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.payroll_run_id and self.component_id:
            if self.component.company_id != self.payroll_run.company_id:
                errors["component"] = "Flexible component must belong to the Payroll Run company."
            if not self.component.active:
                errors["component"] = "Select an active salary component."
            if self.payroll_run.payslip_type_id and not self.payroll_run.payslip_type.is_flexible:
                errors["payroll_run"] = "Flexible lines require a Flexible Payslip Type."
            dependencies = self.component.dependency_codes()
            if dependencies:
                available = set(
                    self.payroll_run.flexible_lines.filter(
                        sequence__lt=self.sequence,
                        component__code__in=dependencies,
                    ).exclude(pk=self.pk).order_by().values_list("component__code", flat=True)
                )
                missing = sorted(dependencies - available)
                if missing:
                    errors["sequence"] = (
                        "Place required component(s) earlier in this Flexible Payroll: "
                        + ", ".join(missing)
                    )
        if self.compensation_line_id and self.component_id:
            if self.compensation_line.component_id != self.component_id:
                errors["compensation_line"] = "C&B line and selected salary component must match."
            elif self.compensation_line.benefit.employee.company_id != self.payroll_run.company_id:
                errors["compensation_line"] = "C&B line must belong to the Payroll Run company."
        if self.amount < 0:
            errors["amount"] = "Snapshot amount cannot be negative."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.component_id:
            self.component_code = self.component.code
            self.component_name = self.component.name
            self.component_category = self.component.category
            self.component_payslip_category = self.component.payslip_category
        if self.compensation_line_id and self._state.adding:
            self.amount = self.compensation_line.amount
        elif self.component_id and self._state.adding:
            self.amount = self.component.default_amount
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.payroll_run} · {self.component_code}"


class PayrollRunChecklistItem(TimeStampedModel):
    class State(models.TextChoices):
        PASSED = "passed", "Passed"
        WARNING = "warning", "Warning"
        FAILED = "failed", "Failed"
        NOT_APPLICABLE = "not_applicable", "Not Applicable"

    run = models.ForeignKey(PayrollRun, on_delete=models.PROTECT, related_name="checklist_items")
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=120)
    severity = models.CharField(
        max_length=12,
        choices=[("blocking", "Blocking"), ("warning", "Warning"), ("info", "Info")],
    )
    state = models.CharField(max_length=16, choices=State.choices)
    affected_count = models.PositiveIntegerField(default=0)
    message = models.TextField(blank=True)
    checked_at = models.DateTimeField()

    class Meta:
        ordering = ["run_id", "code"]
        constraints = [models.UniqueConstraint(fields=["run", "code"], name="unique_payroll_run_check_code")]

    def __str__(self):
        return f"{self.run} - {self.name}"


class PayrollRunPreviewLine(TimeStampedModel):
    class State(models.TextChoices):
        READY = "ready", "Ready"
        BLOCKED = "blocked", "Blocked"

    run = models.ForeignKey(PayrollRun, on_delete=models.PROTECT, related_name="preview_lines")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="payroll_previews")
    compensation = models.ForeignKey(
        "CompensationBenefit", on_delete=models.PROTECT, blank=True, null=True,
        related_name="payroll_previews",
    )
    basic_salary = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    allowance_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    encashment_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    overtime_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    deduction_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    gross_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    net_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    state = models.CharField(max_length=8, choices=State.choices)
    issue = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["employee_id"]
        constraints = [models.UniqueConstraint(fields=["run", "employee"], name="unique_payroll_preview_employee_run")]
        indexes = [models.Index(fields=["run", "id"], name="hr_payroll_preview_cursor_idx")]

    def __str__(self):
        return f"{self.run} - {self.employee}"


class PayrollRunPreviewComponent(TimeStampedModel):
    preview_line = models.ForeignKey(
        PayrollRunPreviewLine,
        on_delete=models.PROTECT,
        related_name="component_lines",
    )
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="payroll_preview_components")
    component = models.ForeignKey(
        SalaryComponent,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="payroll_preview_lines",
    )
    sequence = models.PositiveIntegerField(default=10)
    component_code = models.CharField(max_length=64)
    name = models.CharField(max_length=120)
    line_group = models.CharField(max_length=20, choices=PayslipLine.LineGroup.choices)
    component_category = models.CharField(max_length=20, blank=True)
    payslip_category = models.CharField(max_length=20, blank=True)
    contribution_category = models.CharField(max_length=20, blank=True)
    show_on_printout = models.BooleanField(default=True)
    is_employer_borne = models.BooleanField(default=False)
    source_model = models.CharField(max_length=80, blank=True)
    source_id = models.PositiveBigIntegerField(blank=True, null=True)
    quantity = models.DecimalField(max_digits=18, decimal_places=4, default=1)
    rate = models.DecimalField(max_digits=18, decimal_places=6, default=1)
    amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    calculation_trace = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["preview_line_id", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["preview_line", "component_code", "source_model", "source_id"],
                name="unique_preview_component_source",
            )
        ]


class PayrollRunPreviewVariable(TimeStampedModel):
    preview_line = models.ForeignKey(
        PayrollRunPreviewLine,
        on_delete=models.PROTECT,
        related_name="variable_lines",
    )
    variable = models.ForeignKey(
        "PayrollVariable",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="payroll_preview_lines",
    )
    sequence = models.PositiveIntegerField(default=10)
    code = models.CharField(max_length=64)
    name = models.CharField(max_length=120)
    variable_kind = models.CharField(max_length=20, blank=True)
    source_type = models.CharField(max_length=20, blank=True)
    unit = models.CharField(max_length=20, blank=True)
    value = models.DecimalField(max_digits=18, decimal_places=6, default=0)
    hours = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    visible_in_payslip = models.BooleanField(default=True)
    calculation_trace = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["preview_line_id", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["preview_line", "code"], name="unique_preview_variable_code")
        ]


class CompensationBenefit(TimeStampedModel):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="compensation_benefits")
    contract = models.ForeignKey(
        EmploymentContract,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="compensation_snapshots",
    )
    effective_date = models.DateField(default=timezone.localdate)
    basic_salary = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    allowance_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    deduction_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    status = models.CharField(max_length=16, choices=ApprovalStatus.choices, default=ApprovalStatus.DRAFT)
    approver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="compensation_approvals")
    payroll_locked_at = models.DateTimeField(blank=True, null=True, editable=False)
    payroll_locked_by_run = models.ForeignKey(
        PayrollRun,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="locked_compensation_snapshots",
        editable=False,
    )
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-effective_date", "employee__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["contract", "effective_date"],
                name="unique_contract_compensation_effective_date",
            )
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.contract_id and self.employee_id and self.contract.employee_id != self.employee_id:
            errors["contract"] = "The compensation contract must belong to the selected employee."
        for field_name in ("basic_salary", "allowance_amount", "deduction_amount"):
            value = getattr(self, field_name)
            if value is not None and value < 0:
                errors[field_name] = "Compensation amounts cannot be negative."
        if errors:
            raise ValidationError(errors)

    @property
    def total_compensation(self):
        return self.basic_salary + self.allowance_amount - self.deduction_amount

    @property
    def payroll_locked(self):
        return self.payroll_locked_at is not None

    def save(self, *args, **kwargs):
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values(
                "employee_id",
                "contract_id",
                "effective_date",
                "basic_salary",
                "allowance_amount",
                "deduction_amount",
                "status",
                "payroll_locked_at",
            ).first()
            immutable_fields = (
                "employee_id",
                "contract_id",
                "effective_date",
                "basic_salary",
                "allowance_amount",
                "deduction_amount",
                "status",
            )
            if previous and previous["payroll_locked_at"] and any(
                getattr(self, field_name) != previous[field_name]
                for field_name in immutable_fields
            ):
                raise ValidationError("A compensation snapshot locked by approved payroll is immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.payroll_locked_at:
            raise ValidationError("A compensation snapshot locked by approved payroll cannot be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.employee} - {self.effective_date}"


class CompensationBenefitLine(TimeStampedModel):
    """A frozen, inspectable component breakdown for one compensation snapshot."""

    class Category(models.TextChoices):
        BASIC = "basic", "Basic Salary"
        ALLOWANCE = "allowance", "Allowance"
        DEDUCTION = "deduction", "Deduction"
        OVERTIME = "overtime", "Overtime Component"

    benefit = models.ForeignKey(CompensationBenefit, on_delete=models.CASCADE, related_name="component_lines")
    component = models.ForeignKey(
        "SalaryComponent",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="compensation_benefit_lines",
    )
    category = models.CharField(max_length=16, choices=Category.choices)
    label = models.CharField(max_length=120)
    amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    sequence = models.PositiveSmallIntegerField(default=10)

    class Meta:
        ordering = ["sequence", "pk"]
        indexes = [models.Index(fields=["benefit", "sequence"], name="hr_comp_benefit_line_idx")]

    def _assert_payroll_unlocked(self):
        if self.benefit_id and CompensationBenefit.objects.filter(
            pk=self.benefit_id,
            payroll_locked_at__isnull=False,
        ).exists():
            raise ValidationError("Compensation lines locked by approved payroll are immutable.")

    def save(self, *args, **kwargs):
        self._assert_payroll_unlocked()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self._assert_payroll_unlocked()
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.benefit} · {self.label}"


# Extended HR foundation and operational surfaces audited from the HMX HR PRD.
# These models are intentionally additive so existing GS Shop demo data and URLs
# remain compatible while the missing domains become usable through generic CRUD.


class JobClassification(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="job_classifications")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_job_classification_code_per_company")
        ]

    def __str__(self):
        return f"{self.code} - {self.name}"


class JobExperienceLevel(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="job_experience_levels")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    minimum_years = models.PositiveSmallIntegerField(default=0)
    maximum_years = models.PositiveSmallIntegerField(blank=True, null=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["minimum_years", "name"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_job_experience_code_per_company")
        ]

    def clean(self):
        if self.maximum_years is not None and self.maximum_years < self.minimum_years:
            raise ValidationError({"maximum_years": "Maximum years cannot be lower than minimum years."})

    def __str__(self):
        return f"{self.code} - {self.name}"


class EmployeeCategory(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="employee_categories")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_employee_category_code_per_company")
        ]

    def __str__(self):
        return f"{self.code} - {self.name}"


class EmployeeAddress(TimeStampedModel):
    class AddressType(models.TextChoices):
        CURRENT = "current", "Current Address"
        IDENTITY = "identity", "Identity Address"
        HOME = "home", "Home"
        DOMICILE = "domicile", "Domicile"
        EMERGENCY = "emergency", "Emergency"

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="hr_addresses")
    address_type = models.CharField(max_length=16, choices=AddressType.choices, default=AddressType.HOME)
    address = models.TextField()
    city = models.CharField(max_length=100, blank=True)
    province = models.CharField(max_length=100, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    phone = models.CharField(max_length=50, blank=True)
    primary = models.BooleanField(default=False)

    class Meta:
        ordering = ["employee__name", "address_type"]

    def __str__(self):
        return f"{self.employee} - {self.get_address_type_display()}"


class EmployeeRelation(TimeStampedModel):
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="hr_relations")
    name = models.CharField(max_length=140)
    relationship = models.CharField(max_length=80)
    phone = models.CharField(max_length=40, blank=True)
    email = models.EmailField(blank=True)
    emergency_contact = models.BooleanField(default=False)

    class Meta:
        ordering = ["employee__name", "name"]

    def __str__(self):
        return f"{self.employee} - {self.name}"


class EmployeeEmergencyContact(TimeStampedModel):
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="emergency_contacts")
    name = models.CharField(max_length=255)
    phone = models.CharField(max_length=50, blank=True)
    relationship = models.CharField(max_length=80, blank=True)
    address = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["employee__name", "name"]

    def __str__(self):
        return f"{self.employee} - {self.name}"


class EmployeeBankAccount(TimeStampedModel):
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="bank_accounts")
    bank_name = models.CharField(max_length=160)
    bic = models.CharField(max_length=50, blank=True)
    bank_unit = models.CharField(max_length=255, blank=True)
    account_number = models.CharField(max_length=50, blank=True)
    account_holder = models.CharField(max_length=255, blank=True)
    primary = models.BooleanField(default=False)

    class Meta:
        ordering = ["employee__name", "bank_name", "account_number"]

    def __str__(self):
        return f"{self.employee} - {self.bank_name}"


class EmployeeDependent(TimeStampedModel):
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="dependents")
    name = models.CharField(max_length=255)
    relationship = models.CharField(max_length=80, blank=True)
    gender = models.CharField(max_length=16, choices=Employee.Gender.choices)
    contact = models.CharField(max_length=50, blank=True)
    birth_date = models.DateField(blank=True, null=True)
    age = models.PositiveSmallIntegerField(blank=True, null=True)
    education = models.CharField(max_length=255, blank=True)
    occupation = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["employee__name", "name"]

    def __str__(self):
        return f"{self.employee} - {self.name}"


class EmployeeEducation(TimeStampedModel):
    class Certificate(models.TextChoices):
        GRADUATE = "graduate", "Graduate"
        BACHELOR = "bachelor", "Bachelor"
        MASTER = "master", "Master"
        DOCTOR = "doctor", "Doctor"
        OTHER = "other", "Other"

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="educations")
    certificate = models.CharField(max_length=50, choices=Certificate.choices)
    study_field = models.CharField(max_length=255, blank=True)
    school = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=255, blank=True)
    graduation_year = models.CharField(max_length=4, blank=True)
    gpa = models.DecimalField(max_digits=5, decimal_places=2, blank=True, null=True)

    class Meta:
        ordering = ["employee__name", "-graduation_year"]

    def __str__(self):
        return f"{self.employee} - {self.get_certificate_display()}"


class WorkingCalendar(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="working_calendars")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    timezone = models.CharField(max_length=60, default="Asia/Jakarta")
    hours_per_week = models.DecimalField(max_digits=5, decimal_places=2, default=40)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_working_calendar_code_per_company")
        ]

    def __str__(self):
        return f"{self.code} - {self.name}"


class WorkPattern(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="work_patterns")
    calendar = models.ForeignKey(WorkingCalendar, on_delete=models.PROTECT, related_name="patterns")
    overtime_rule = models.ForeignKey(
        OvertimeRule,
        on_delete=models.PROTECT,
        related_name="work_patterns",
        blank=True,
        null=True,
        help_text="Overtime policy applied to employees using this pattern.",
    )
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    pattern = models.CharField(max_length=160, help_text="Comma-separated shift or rest-day pattern.")
    cycle_days = models.PositiveSmallIntegerField(default=7, validators=[MinValueValidator(1)])
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_work_pattern_code_per_company")]

    def __str__(self):
        return f"{self.code} - {self.name}"

    def clean(self):
        super().clean()
        errors = {}
        if self.calendar_id and self.calendar.company_id != self.company_id:
            errors["calendar"] = "Working Calendar must belong to the Work Pattern company."
        if self.overtime_rule_id and self.overtime_rule.company_id != self.company_id:
            errors["overtime_rule"] = "Overtime Rule must belong to the Work Pattern company."
        if errors:
            raise ValidationError(errors)


class ScheduleExchange(TimeStampedModel):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="schedule_exchange_requests")
    exchange_with = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="schedule_exchange_offers")
    original_date = models.DateField()
    requested_date = models.DateField()
    reason = models.TextField(blank=True)
    status = models.CharField(max_length=16, choices=ApprovalStatus.choices, default=ApprovalStatus.DRAFT)
    approver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="schedule_exchange_approvals",
    )

    class Meta:
        ordering = ["-original_date"]

    def clean(self):
        if self.employee_id and self.employee_id == self.exchange_with_id:
            raise ValidationError({"exchange_with": "Choose a different employee for the exchange."})

    def __str__(self):
        return f"{self.employee} - {self.original_date}"


class ContractType(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="contract_types")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    default_duration_months = models.PositiveIntegerField(blank=True, null=True)
    renewable = models.BooleanField(default=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_contract_type_code_per_company")]

    def __str__(self):
        return f"{self.code} - {self.name}"

    def clean(self):
        super().clean()
        code = (self.code or "").strip()
        if not code:
            raise ValidationError({"code": "Code is required."})
        if " " in code:
            raise ValidationError({"code": "Code cannot contain spaces."})
        if not code.replace("_", "").isalnum():
            raise ValidationError({"code": "Code must contain only alphanumeric characters and underscores."})

    def delete(self, *args, **kwargs):
        if self.contracts.exists():
            raise ValidationError("This Contract Type cannot be deleted while it is already used in a transaction.")
        return super().delete(*args, **kwargs)


CONTRACT_LETTER_VARIABLES = {
    "company_name",
    "contract_number",
    "employee_id",
    "employee_name",
    "start_date",
    "end_date",
    "base_salary",
}


class ContractLetterTemplate(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="contract_letter_templates")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    letter_type = models.CharField(max_length=80, default="Employment Contract")
    content = models.TextField(
        help_text=(
            "Supported variables: {{ company_name }}, {{ contract_number }}, {{ employee_id }}, "
            "{{ employee_name }}, {{ start_date }}, {{ end_date }}, and {{ base_salary }}."
        )
    )
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "code"],
                name="unique_contract_letter_template_code",
            )
        ]

    def clean(self):
        super().clean()
        variables = set(re.findall(r"{{\s*([a-z_][a-z0-9_]*)\s*}}", self.content or ""))
        unsupported = sorted(variables - CONTRACT_LETTER_VARIABLES)
        if unsupported:
            raise ValidationError(
                {"content": f"Unsupported contract letter variables: {', '.join(unsupported)}."}
            )

    def delete(self, *args, **kwargs):
        if self.contracts.exists():
            raise ValidationError("This Contract Letter cannot be deleted while it is already used in a transaction.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.code} - {self.name}"


class ContractAllowance(TimeStampedModel):
    contract = models.ForeignKey(EmploymentContract, on_delete=models.CASCADE, related_name="allowance_lines")
    component = models.ForeignKey(SalaryComponent, on_delete=models.PROTECT, related_name="contract_allowances")
    amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    effective_date = models.DateField(default=timezone.localdate)
    end_date = models.DateField(blank=True, null=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-effective_date", "component__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["contract", "component", "effective_date"],
                name="unique_contract_allowance_effective_date",
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gte=0),
                name="contract_allowance_amount_nonnegative",
            ),
        ]
        indexes = [
            models.Index(
                fields=["contract", "active", "effective_date"],
                name="hr_contract_allow_active_idx",
            )
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.end_date and self.end_date < self.effective_date:
            errors["end_date"] = "End date must be on or after effective date."
        if self.amount is not None and self.amount < 0:
            errors["amount"] = "Allowance amount cannot be negative."
        if self.contract_id and self.component_id:
            employee_company_id = self.contract.employee.company_id
            if self.component.company_id != employee_company_id:
                errors["component"] = "The salary component must belong to the contract company."
            if self.component.component_type != SalaryComponent.ComponentType.EARNING:
                errors["component"] = "Contract allowances require an earning salary component."
            if self.effective_date < self.contract.start_date:
                errors["effective_date"] = "Allowance cannot start before the contract."
            if self.contract.end_date and self.effective_date > self.contract.end_date:
                errors["effective_date"] = "Allowance cannot start after the contract ends."
            if self.end_date and self.contract.end_date and self.end_date > self.contract.end_date:
                errors["end_date"] = "Allowance cannot end after the contract."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.contract} - {self.component}"


class ContractOvertimeComponent(TimeStampedModel):
    """Effective-dated overtime component settings for one employment contract."""

    class SourceType(models.TextChoices):
        CONTRACT_FIELD = "contract_field", "Contract Field"
        ALLOWANCE = "allowance", "Allowance"
        MANUAL = "manual", "Manual"

    class RateBasis(models.TextChoices):
        MONTHLY = "monthly", "Monthly"
        DAILY = "daily", "Daily"
        HOURLY = "hourly", "Hourly"

    class Status(models.TextChoices):
        INCLUDED = "included", "Included"
        NOT_INCLUDED = "not_included", "Not Included"

    contract = models.ForeignKey(EmploymentContract, on_delete=models.CASCADE, related_name="overtime_components")
    component = models.ForeignKey(
        SalaryComponent,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="contract_overtime_components",
    )
    sequence = models.PositiveIntegerField(default=10)
    source_type = models.CharField(max_length=32, choices=SourceType.choices, default=SourceType.MANUAL)
    component_key = models.CharField(max_length=128, blank=True)
    code = models.CharField(max_length=64, blank=True)
    name = models.CharField(max_length=120, blank=True)
    rate_basis = models.CharField(max_length=16, choices=RateBasis.choices, default=RateBasis.MONTHLY)
    source_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.NOT_INCLUDED)
    rate_multiplier = models.DecimalField(max_digits=7, decimal_places=3, default=1)
    effective_date = models.DateField(default=timezone.localdate)
    end_date = models.DateField(blank=True, null=True)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["sequence", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["contract", "component", "effective_date"],
                name="unique_contract_overtime_effective_date",
            ),
            models.UniqueConstraint(
                fields=["contract", "component_key"],
                condition=~models.Q(component_key=""),
                name="unique_contract_overtime_component_key",
            ),
            models.CheckConstraint(
                condition=models.Q(rate_multiplier__gt=0),
                name="contract_overtime_multiplier_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(source_amount__gte=0),
                name="contract_overtime_source_nonnegative",
            ),
        ]
        indexes = [models.Index(fields=["contract", "status", "sequence"], name="hr_contract_ot_status_idx")]

    def clean(self):
        super().clean()
        errors = {}
        if self.end_date and self.end_date < self.effective_date:
            errors["end_date"] = "End date must be on or after effective date."
        if self.source_amount is not None and self.source_amount < 0:
            errors["source_amount"] = "Overtime source amount cannot be negative."
        if self.contract_id and self.contract.status in {
            EmploymentContract.Status.SUBMITTED,
            EmploymentContract.Status.EXPIRED,
        }:
            errors["contract"] = "You cannot edit overtime components on a submitted or expired contract."
        if self.contract_id and self.component_id:
            if self.component.company_id != self.contract.employee.company_id:
                errors["component"] = "The overtime component must belong to the contract company."
            if self.effective_date < self.contract.start_date:
                errors["effective_date"] = "An overtime component cannot start before the contract."
            if self.contract.end_date and self.effective_date > self.contract.end_date:
                errors["effective_date"] = "An overtime component cannot start after the contract ends."
        if self.source_type == self.SourceType.MANUAL and not self.component_id:
            errors["component"] = "Choose a salary component for a manual overtime row."
        if self.source_type != self.SourceType.MANUAL and not self.component_key:
            errors["component_key"] = "A synchronized overtime row requires a component key."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.contract} - {self.name or self.component or self.code}"


class ContractLetter(TimeStampedModel):
    contract = models.ForeignKey(EmploymentContract, on_delete=models.CASCADE, related_name="letters")
    template = models.ForeignKey(
        ContractLetterTemplate,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="generated_letters",
    )
    letter_number = models.CharField(max_length=50, unique=True)
    letter_type = models.CharField(max_length=80, default="Employment Contract")
    issued_date = models.DateField(default=timezone.localdate)
    content = models.TextField(blank=True)
    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="generated_contract_letters",
    )
    attachment_url = models.URLField(blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-issued_date"]

    def clean(self):
        super().clean()
        if self.contract_id and self.template_id:
            if self.contract.employee.company_id != self.template.company_id:
                raise ValidationError({"template": "The template must belong to the contract company."})

    def __str__(self):
        return self.letter_number


class ContractAttachment(TimeStampedModel):
    """Compliance and amendment evidence retained against one employment contract."""

    class Category(models.TextChoices):
        OFFER = "offer", "Offer"
        AMENDMENT = "amendment", "Amendment"
        COMPLIANCE = "compliance", "Compliance"
        IDENTITY = "identity", "Identity"
        OTHER = "other", "Other"

    contract = models.ForeignKey(EmploymentContract, on_delete=models.CASCADE, related_name="attachments")
    title = models.CharField(max_length=160)
    category = models.CharField(max_length=16, choices=Category.choices, default=Category.OTHER)
    file_url = models.URLField(blank=True)
    attachment_name = models.CharField(max_length=255, blank=True, editable=False)
    attachment_content_type = models.CharField(max_length=120, blank=True, editable=False)
    attachment_content = models.BinaryField(blank=True, null=True, editable=False)
    issued_date = models.DateField(blank=True, null=True)
    expiry_date = models.DateField(blank=True, null=True)
    verified = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="contract_attachments_uploaded",
    )

    class Meta:
        ordering = ["-expiry_date", "title"]

    def clean(self):
        super().clean()
        errors = {}
        if self.issued_date and self.expiry_date and self.expiry_date < self.issued_date:
            errors["expiry_date"] = "Expiry must be on or after the issued date."
        if not self.file_url and not (self.attachment_name and self.attachment_content):
            errors["file_url"] = "Upload a file or provide an external document URL."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.contract} · {self.title}"


class DisciplinaryStage(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="disciplinary_stages")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    sequence = models.PositiveIntegerField(default=10)
    validity_days = models.PositiveIntegerField(default=0)
    validity_months = models.PositiveIntegerField(default=3)
    send_email = models.BooleanField(default=False)
    letter_content = models.TextField(
        blank=True,
        help_text=(
            "Optional subject and body separated by ---. Supported variables include "
            "{{employee.name}}, {{case.reference}}, {{case.incident_date}}, "
            "{{case.expiry_date}}, {{case.violation}}, {{stage.name}}, and {{company.name}}."
        ),
    )
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sequence", "name"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_disciplinary_stage_code_per_company"),
            models.CheckConstraint(
                condition=models.Q(sequence__gt=0),
                name="disciplinary_stage_level_gt_zero",
            ),
            models.CheckConstraint(
                condition=models.Q(validity_months__gt=0),
                name="disciplinary_stage_validity_months_gt_zero",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.sequence <= 0:
            errors["sequence"] = "Disciplinary stage must be greater than 0."
        if self.validity_months <= 0:
            errors["validity_months"] = "Valid for months must be greater than 0."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.code} - {self.name}"


class AttendanceChangeRequest(TimeStampedModel):
    reference = models.CharField(
        max_length=64,
        blank=True,
        null=True,
        unique=True,
        editable=False,
    )
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="attendance_change_requests")
    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="attendance_change_requests",
        blank=True,
        null=True,
        editable=False,
    )
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="requested_attendance_changes",
        blank=True,
        null=True,
        editable=False,
    )
    attendance_date = models.DateField()
    date_end = models.DateField(blank=True, null=True)
    requested_check_in = models.TimeField(blank=True, null=True)
    requested_check_out = models.TimeField(blank=True, null=True)
    snapshot_captured = models.BooleanField(default=False)
    had_attendance = models.BooleanField(default=False)
    original_check_in = models.TimeField(blank=True, null=True)
    original_check_out = models.TimeField(blank=True, null=True)
    original_check_in_at = models.DateTimeField(blank=True, null=True)
    original_check_out_at = models.DateTimeField(blank=True, null=True)
    original_from_raw_attendance = models.BooleanField(default=False)
    original_status = models.CharField(max_length=16, blank=True)
    reason = models.TextField()
    status = models.CharField(max_length=16, choices=ApprovalStatus.choices, default=ApprovalStatus.DRAFT)
    approver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="attendance_change_approvals",
    )
    submitted_at = models.DateTimeField(blank=True, null=True, editable=False)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="approved_attendance_changes",
        blank=True,
        null=True,
        editable=False,
    )
    approved_at = models.DateTimeField(blank=True, null=True, editable=False)
    rejected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="rejected_attendance_changes",
        blank=True,
        null=True,
        editable=False,
    )
    rejected_at = models.DateTimeField(blank=True, null=True, editable=False)
    rejection_reason = models.TextField(blank=True, editable=False)

    class Meta:
        ordering = ["-attendance_date", "employee__name"]
        indexes = [
            models.Index(
                fields=["employee", "attendance_date"],
                condition=models.Q(status__in=[ApprovalStatus.DRAFT, ApprovalStatus.SUBMITTED, ApprovalStatus.APPROVED]),
                name="hr_acr_active_day_idx",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        end_date = self.date_end or self.attendance_date
        if self.attendance_date and end_date and end_date < self.attendance_date:
            errors["date_end"] = "End date must be on or after the start date."
        if self.attendance_date and end_date and (end_date - self.attendance_date).days > 31:
            errors["date_end"] = "One correction request can cover at most 32 calendar days."
        if self.employee_id and self.company_id and self.employee.company_id != self.company_id:
            errors["company"] = "Company must match the selected employee."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        needs_reference = not self.reference
        super().save(*args, **kwargs)
        if needs_reference and self.pk:
            reference = f"ACR/{self.pk:05d}"
            type(self).objects.filter(pk=self.pk, reference__isnull=True).update(
                reference=reference
            )
            self.reference = reference

    def __str__(self):
        return self.reference or f"Attendance Change Request #{self.pk or 'New'}"


class AttendanceChangeRequestLine(TimeStampedModel):
    request = models.ForeignKey(
        AttendanceChangeRequest,
        on_delete=models.CASCADE,
        related_name="correction_lines",
    )
    attendance_date = models.DateField()
    requested_check_in = models.TimeField(blank=True, null=True)
    requested_check_out = models.TimeField(blank=True, null=True)
    snapshot_captured = models.BooleanField(default=False, editable=False)
    had_attendance = models.BooleanField(default=False, editable=False)
    original_check_in = models.TimeField(blank=True, null=True, editable=False)
    original_check_out = models.TimeField(blank=True, null=True, editable=False)
    original_check_in_at = models.DateTimeField(blank=True, null=True, editable=False)
    original_check_out_at = models.DateTimeField(blank=True, null=True, editable=False)
    original_from_raw_attendance = models.BooleanField(default=False, editable=False)
    original_status = models.CharField(max_length=16, blank=True, editable=False)
    schedule_display = models.CharField(max_length=255, blank=True, editable=False)
    line_reason = models.TextField(blank=True)
    attachment_name = models.CharField(max_length=255, blank=True, editable=False)
    attachment_content_type = models.CharField(max_length=120, blank=True, editable=False)
    attachment_content = models.BinaryField(blank=True, null=True, editable=False)

    class Meta:
        ordering = ["attendance_date", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["request", "attendance_date"],
                name="unique_attendance_change_request_date",
            )
        ]

    def clean(self):
        super().clean()
        if self.request_id and self.request.status != ApprovalStatus.DRAFT:
            raise ValidationError("Attendance correction lines can only be changed while the request is a draft.")
        if self.request_id:
            end_date = self.request.date_end or self.request.attendance_date
            if not self.request.attendance_date <= self.attendance_date <= end_date:
                raise ValidationError({"attendance_date": "Correction date is outside the request range."})

    def delete(self, *args, **kwargs):
        if self.request.status != ApprovalStatus.DRAFT:
            raise ValidationError("Attendance correction lines can only be deleted while the request is a draft.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.request.employee} - {self.attendance_date}"


class LiveTrackingSession(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        RUNNING = "running", "Running"
        STOPPED = "stopped", "Stopped"
        CANCELLED = "cancelled", "Cancelled"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="live_tracking_sessions")
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="live_tracking_sessions")
    policy = models.ForeignKey(
        "LiveTrackingPolicy",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="sessions",
    )
    attendance = models.ForeignKey(
        "core.Attendance",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="live_tracking_sessions",
    )
    attendance_raw = models.ForeignKey(
        "RawAttendance",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="live_tracking_sessions",
    )
    started_at = models.DateTimeField(blank=True, null=True)
    stopped_at = models.DateTimeField(blank=True, null=True)
    start_trigger = models.CharField(max_length=20, default="manual")
    stop_reason = models.CharField(max_length=30, blank=True)
    purpose = models.TextField(blank=True)
    mobile_session_ref = models.CharField(max_length=120, blank=True)
    device_uuid = models.CharField(max_length=120, blank=True)
    start_latitude = models.DecimalField(max_digits=10, decimal_places=7, blank=True, null=True)
    start_longitude = models.DecimalField(max_digits=10, decimal_places=7, blank=True, null=True)
    last_latitude = models.DecimalField(max_digits=10, decimal_places=7, blank=True, null=True)
    last_longitude = models.DecimalField(max_digits=10, decimal_places=7, blank=True, null=True)
    last_accuracy_meters = models.DecimalField(max_digits=8, decimal_places=2, blank=True, null=True)
    last_address = models.CharField(max_length=255, blank=True)
    last_ping_at = models.DateTimeField(blank=True, null=True)
    location_count = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["employee"],
                condition=models.Q(status="running"),
                name="unique_running_live_tracking_employee",
            )
        ]

    def clean(self):
        super().clean()
        if self.employee_id and self.company_id and self.employee.company_id != self.company_id:
            raise ValidationError("Live tracking employee must belong to the session company.")
        if self.policy_id and self.company_id and self.policy.company_id != self.company_id:
            raise ValidationError("Live tracking policy must belong to the session company.")

    def __str__(self):
        return f"{self.employee} - {self.get_status_display()}"


class LiveTrackingPolicy(TimeStampedModel):
    """Company-level policy used by the mobile Live Duty vertical slice."""

    class AccuracyMode(models.TextChoices):
        WARN_ONLY = "warn_only", "Warn Only"
        REJECT_PING = "reject_ping", "Reject Ping"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="live_tracking_policies")
    name = models.CharField(max_length=120)
    active = models.BooleanField(default=True)
    require_active_attendance = models.BooleanField(default=True)
    require_purpose = models.BooleanField(default=True)
    auto_stop_on_checkout = models.BooleanField(default=True)
    foreground_interval_seconds = models.PositiveIntegerField(default=60)
    background_interval_seconds = models.PositiveIntegerField(default=180)
    stale_after_seconds = models.PositiveIntegerField(default=420)
    min_accuracy_meters = models.PositiveIntegerField(default=100)
    accuracy_mode = models.CharField(
        max_length=20,
        choices=AccuracyMode.choices,
        default=AccuracyMode.WARN_ONLY,
    )

    class Meta:
        ordering = ["company_id", "name", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["company", "name"], name="unique_live_tracking_policy_name")
        ]

    def clean(self):
        super().clean()
        if self.stale_after_seconds <= self.background_interval_seconds:
            raise ValidationError({"stale_after_seconds": "Stale threshold must exceed background interval."})

    def __str__(self):
        return f"{self.company} - {self.name}"


class LiveTrackingLocation(TimeStampedModel):
    """Immutable GPS ping captured during one Live Tracking session."""

    session = models.ForeignKey(LiveTrackingSession, on_delete=models.CASCADE, related_name="locations")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="live_tracking_locations")
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="live_tracking_locations")
    policy = models.ForeignKey(
        LiveTrackingPolicy,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="locations",
    )
    client_event_id = models.CharField(max_length=120, blank=True)
    ping_time = models.DateTimeField(default=timezone.now)
    received_at = models.DateTimeField(default=timezone.now, editable=False)
    latitude = models.DecimalField(max_digits=10, decimal_places=7)
    longitude = models.DecimalField(max_digits=10, decimal_places=7)
    accuracy_meters = models.DecimalField(max_digits=8, decimal_places=2, blank=True, null=True)
    altitude_meters = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    speed_mps = models.DecimalField(max_digits=10, decimal_places=3, blank=True, null=True)
    heading_degrees = models.DecimalField(max_digits=7, decimal_places=2, blank=True, null=True)
    battery_level = models.DecimalField(max_digits=5, decimal_places=2, blank=True, null=True)
    is_mock_location = models.BooleanField(default=False)
    is_low_accuracy = models.BooleanField(default=False)
    app_state = models.CharField(max_length=20, default="foreground")
    source = models.CharField(max_length=20, default="mobile_gps")
    address = models.CharField(max_length=255, blank=True)
    raw_payload = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["ping_time", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["session", "client_event_id"],
                condition=~models.Q(client_event_id=""),
                name="unique_live_tracking_client_event",
            )
        ]
        indexes = [
            models.Index(fields=["employee", "ping_time"], name="hr_live_loc_employee_time_idx"),
            models.Index(fields=["session", "ping_time"], name="hr_live_loc_session_time_idx"),
        ]

    def clean(self):
        super().clean()
        if self.session_id:
            if self.employee_id != self.session.employee_id:
                raise ValidationError("Location employee must match the session employee.")
            if self.company_id != self.session.company_id:
                raise ValidationError("Location company must match the session company.")
        if self.policy_id and self.company_id and self.policy.company_id != self.company_id:
            raise ValidationError("Location policy must belong to the session company.")

    def __str__(self):
        return f"{self.session_id} @ {self.ping_time:%Y-%m-%d %H:%M:%S}"


class AttendanceRecompute(TimeStampedModel):
    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        QUEUED = "queued", "Queued"
        PROCESSING = "processing", "Processing"
        READY_FOR_REVIEW = "ready_for_review", "Ready for Review"
        FAILED = "failed", "Failed"
        APPLIED = "applied", "Applied"
        REJECTED = "rejected", "Rejected"

    class TriggerType(models.TextChoices):
        MANUAL = "manual", "Manual"
        SCHEDULE_CHANGE = "schedule_change", "Schedule Change"
        PAYROLL_COMPLIANCE = "payroll_compliance", "Payroll Compliance"
        OVERTIME = "overtime", "Overtime"
        LEAVE_REQUEST = "leave_request", "Leave Request"

    class ScopeType(models.TextChoices):
        EMPLOYEE = "employee", "Employee"
        DEPARTMENT = "department", "Department"
        JOB_POSITION = "job_position", "Job Position"
        WORK_LOCATION = "work_location", "Work Location"

    class RecomputeMode(models.TextChoices):
        SAFE = "safe", "Safe"
        RETROACTIVE = "retroactive", "Retroactive"
        FULL_REBUILD = "full_rebuild", "Full Rebuild"

    reference = models.CharField("Name", max_length=50, blank=True)
    state = models.CharField(max_length=20, choices=State.choices, default=State.DRAFT)
    trigger_type = models.CharField(
        max_length=20,
        choices=TriggerType.choices,
        default=TriggerType.MANUAL,
    )
    active = models.BooleanField(default=True)
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="attendance_recomputes")
    branch = models.ForeignKey(
        "organization.Branch",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="attendance_recomputes",
    )
    date_from = models.DateField()
    date_to = models.DateField()
    scope_type = models.CharField(max_length=20, choices=ScopeType.choices, default=ScopeType.EMPLOYEE)
    employees = models.ManyToManyField(Employee, blank=True, related_name="attendance_recompute_logs")
    departments = models.ManyToManyField(Department, blank=True, related_name="attendance_recompute_logs")
    job_positions = models.ManyToManyField("JobPosition", blank=True, related_name="attendance_recompute_logs")
    work_locations = models.ManyToManyField("WorkLocation", blank=True, related_name="attendance_recompute_logs")
    recompute_mode = models.CharField(
        max_length=20,
        choices=RecomputeMode.choices,
        default=RecomputeMode.SAFE,
    )
    force_rebuild = models.BooleanField(default=False)
    reason = models.TextField(blank=True)

    total_record = models.PositiveIntegerField(default=0, editable=False)
    success_count = models.PositiveIntegerField(default=0, editable=False)
    failed_count = models.PositiveIntegerField(default=0, editable=False)
    skipped_count = models.PositiveIntegerField(default=0, editable=False)
    proposed_created_count = models.PositiveIntegerField(default=0, editable=False)
    proposed_updated_count = models.PositiveIntegerField(default=0, editable=False)
    unchanged_count = models.PositiveIntegerField(default=0, editable=False)
    applied_count = models.PositiveIntegerField(default=0, editable=False)
    archived_count = models.PositiveIntegerField(default=0, editable=False)
    progress_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=0, editable=False)
    processing_duration = models.DecimalField(max_digits=12, decimal_places=3, default=0, editable=False)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="attendance_recomputes",
    )
    created_by_name = models.CharField(max_length=255, blank=True, editable=False)
    applied_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="applied_attendance_recomputes",
        editable=False,
    )
    applied_by_name = models.CharField(max_length=255, blank=True, editable=False)
    requested_at = models.DateTimeField(default=timezone.now, editable=False)
    started_at = models.DateTimeField(blank=True, null=True, editable=False)
    finished_at = models.DateTimeField(blank=True, null=True, editable=False)
    applied_at = models.DateTimeField(blank=True, null=True, editable=False)
    engine_version = models.CharField(max_length=50, blank=True, editable=False)
    estimated_employee_count = models.PositiveIntegerField(default=0, editable=False)
    estimated_workday_count = models.PositiveIntegerField(default=0, editable=False)
    estimated_raw_count = models.PositiveIntegerField(default=0, editable=False)
    estimated_duration_label = models.CharField(max_length=50, blank=True, editable=False)
    has_error = models.BooleanField(default=False, editable=False)
    warning_message = models.TextField(blank=True, editable=False)
    error_message = models.TextField(blank=True, editable=False)

    class Meta:
        ordering = ["-requested_at", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["company", "reference"], name="unique_attendance_recompute_reference"),
        ]
        indexes = [
            models.Index(fields=["company", "state", "-requested_at"], name="hr_recompute_state_idx"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.date_from and self.date_to and self.date_to < self.date_from:
            errors["date_to"] = "End date must be on or after start date."
        if self.branch_id and self.company_id and self.branch.company_id != self.company_id:
            errors["branch"] = "Branch must belong to the recompute company."
        if errors:
            raise ValidationError(errors)

    @property
    def name(self):
        return self.reference

    # Compatibility aliases for the pre-parity schema. New code uses the HMX
    # field names above; these keep existing integrations readable while they
    # migrate without duplicating persisted state.
    @property
    def date_start(self):
        return self.date_from

    @date_start.setter
    def date_start(self, value):
        self.date_from = value

    @property
    def date_end(self):
        return self.date_to

    @date_end.setter
    def date_end(self, value):
        self.date_to = value

    @property
    def employee_count(self):
        return self.estimated_employee_count

    @employee_count.setter
    def employee_count(self, value):
        self.estimated_employee_count = value

    @property
    def status(self):
        return self.state

    @status.setter
    def status(self, value):
        self.state = value

    @property
    def requested_by(self):
        return self.created_by

    @requested_by.setter
    def requested_by(self, value):
        self.created_by = value

    @property
    def notes(self):
        return self.reason

    @notes.setter
    def notes(self, value):
        self.reason = value

    def __str__(self):
        return self.reference or f"{self.company} - {self.date_from} to {self.date_to}"


class LeaveStructure(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="leave_structures")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_leave_structure_code_per_company")]

    def __str__(self):
        return self.name


class LeaveStructureLine(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="leave_structure_lines")
    leave_structure = models.ForeignKey(LeaveStructure, on_delete=models.CASCADE, related_name="lines")
    leave_type = models.ForeignKey(LeaveType, on_delete=models.PROTECT, related_name="structure_lines")
    entitlement_days = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    carry_forward_days = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    minimum_service_months = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["leave_structure_id", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["leave_structure", "leave_type"],
                name="unique_leave_type_per_structure",
            ),
        ]

    def clean(self):
        super().clean()
        if self.leave_structure_id and self.company_id and self.leave_structure.company_id != self.company_id:
            raise ValidationError({"company": "Company must match the Leave Structure company."})
        if self.leave_structure_id and self.leave_type_id:
            if self.leave_structure.company_id != self.leave_type.company_id:
                raise ValidationError({"leave_type": "Leave type and structure must belong to the same company."})
        if self.entitlement_days is not None and self.entitlement_days < 0:
            raise ValidationError({"entitlement_days": "Entitlement cannot be negative."})
        if self.carry_forward_days is not None and self.carry_forward_days < 0:
            raise ValidationError({"carry_forward_days": "Carry-forward days cannot be negative."})

    def save(self, *args, **kwargs):
        if self.leave_structure_id:
            structure_company_id = self.leave_structure.company_id
            if self.company_id and self.company_id != structure_company_id:
                raise ValidationError("Company must match the Leave Structure company.")
            if self.leave_type_id and self.leave_type.company_id != structure_company_id:
                raise ValidationError("Leave type and structure must belong to the same company.")
            self.company_id = structure_company_id
        return super().save(*args, **kwargs)


class EmployeeLeaveStructureAssignment(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="employee_leave_structure_assignments")
    employee = models.OneToOneField(
        Employee,
        on_delete=models.PROTECT,
        related_name="leave_structure_assignment",
    )
    leave_structure = models.ForeignKey(
        LeaveStructure,
        on_delete=models.PROTECT,
        related_name="employee_assignments",
    )
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["employee__name", "pk"]

    def clean(self):
        super().clean()
        errors = {}
        if self.employee_id and self.company_id and self.employee.company_id != self.company_id:
            errors["company"] = "Company must match the employee company."
        if self.leave_structure_id and self.company_id and self.leave_structure.company_id != self.company_id:
            errors["leave_structure"] = "Leave Structure must belong to the employee company."
        if self.leave_structure_id and not self.leave_structure.active:
            errors["leave_structure"] = "Select an active Leave Structure."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.employee_id:
            employee_company_id = self.employee.company_id
            if self.company_id and self.company_id != employee_company_id:
                raise ValidationError("Company must match the employee company.")
            if self.leave_structure_id and self.leave_structure.company_id != employee_company_id:
                raise ValidationError("Leave Structure must belong to the employee company.")
            self.company_id = employee_company_id
        return super().save(*args, **kwargs)


class LeaveOpeningBalance(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        FINALIZED = "finalized", "Finalized"
        LOCKED = "locked", "Locked"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="leave_opening_balances")
    leave_type = models.ForeignKey(LeaveType, on_delete=models.PROTECT, related_name="opening_balances")
    year = models.PositiveIntegerField(default=current_year)
    balance_days = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    opening_used = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    cutoff_date = models.DateField(blank=True, null=True)
    expiry_date = models.DateField(blank=True, null=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    finalized_at = models.DateTimeField(blank=True, null=True, editable=False)
    finalized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True,
        related_name="finalized_leave_opening_balances", editable=False,
    )
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-year", "employee__name"]
        constraints = [
            models.UniqueConstraint(fields=["employee", "leave_type", "year"], name="unique_leave_opening_balance")
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.employee_id and self.leave_type_id and self.employee.company_id != self.leave_type.company_id:
            errors["leave_type"] = "Leave type must belong to the employee company."
        if self.balance_days is not None and self.balance_days < 0:
            errors["balance_days"] = "Opening balance cannot be negative."
        if self.opening_used is not None and self.opening_used < 0:
            errors["opening_used"] = "Opening used days cannot be negative."
        if self.year and self.cutoff_date and self.cutoff_date.year != self.year:
            errors["cutoff_date"] = "Cut-off date must be in the opening balance year."
        if self.year and self.expiry_date and self.expiry_date.year != self.year:
            errors["expiry_date"] = "Expiry date must be in the opening balance year."
        if self.cutoff_date and self.expiry_date and self.expiry_date < self.cutoff_date:
            errors["expiry_date"] = "Expiry date must follow the cut-off date."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.employee} - {self.leave_type} ({self.year})"


class LeaveMovement(TimeStampedModel):
    class MovementType(models.TextChoices):
        OPENING = "opening", "Opening Balance"
        OPENING_DEDUCTION = "opening_deduction", "Opening Used"
        ALLOCATION = "allocation", "Allocation"
        USAGE = "usage", "Usage"
        REVERSAL = "reversal", "Usage Reversal"
        ADJUSTMENT = "adjustment", "Adjustment"
        ENCASHMENT = "encashment", "Encashment"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="leave_movements")
    leave_type = models.ForeignKey(LeaveType, on_delete=models.PROTECT, related_name="movements")
    leave_request = models.ForeignKey(
        LeaveRequest, on_delete=models.PROTECT, blank=True, null=True, related_name="movements"
    )
    leave_encashment = models.ForeignKey(
        "LeaveEncashment", on_delete=models.PROTECT, blank=True, null=True, related_name="movements"
    )
    opening_balance = models.ForeignKey(
        LeaveOpeningBalance, on_delete=models.PROTECT, blank=True, null=True, related_name="movements"
    )
    allocation = models.ForeignKey(
        LeaveAllocation, on_delete=models.PROTECT, blank=True, null=True, related_name="movements"
    )
    allocation_request = models.ForeignKey(
        LeaveAllocationRequest,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="movements",
    )
    reservation_cycle = models.PositiveIntegerField(default=0)
    movement_date = models.DateField(default=timezone.localdate)
    movement_type = models.CharField(max_length=20, choices=MovementType.choices)
    days = models.DecimalField(max_digits=7, decimal_places=2)
    reference = models.CharField(max_length=80, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-movement_date", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["leave_request", "allocation", "movement_type", "reservation_cycle"],
                condition=models.Q(leave_request__isnull=False, allocation__isnull=False),
                name="unique_leave_request_allocation_cycle_movement",
            ),
            models.UniqueConstraint(
                fields=["allocation", "movement_type"],
                condition=models.Q(allocation__isnull=False, movement_type="allocation"),
                name="unique_leave_allocation_credit_movement",
            ),
            models.UniqueConstraint(
                fields=["allocation_request"],
                condition=models.Q(allocation_request__isnull=False),
                name="unique_leave_allocation_request_movement",
            ),
            models.UniqueConstraint(
                fields=["leave_encashment", "allocation", "movement_type"],
                condition=models.Q(leave_encashment__isnull=False, allocation__isnull=False),
                name="unique_leave_encashment_allocation_movement",
            ),
            models.UniqueConstraint(
                fields=["opening_balance", "movement_type"],
                condition=models.Q(opening_balance__isnull=False),
                name="unique_leave_opening_movement_type",
            ),
        ]

    def __str__(self):
        return f"{self.employee} - {self.days} days"


class LeaveEncashment(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        SUBMITTED = "submitted", "To Approve"
        APPROVED = "approved", "Approved"
        WAITING_FOR_PAYROLL = "waiting_for_payroll", "Waiting for Payroll"
        PAYROLL_GENERATED = "payroll_generated", "Payroll Generated"
        DISBURSED = "disbursed", "Disbursed"
        REJECTED = "rejected", "Refused"
        CANCELLED = "cancelled", "Cancelled"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="leave_encashments")
    payslip = models.ForeignKey(
        Payslip, on_delete=models.PROTECT, blank=True, null=True, related_name="leave_encashments"
    )
    leave_type = models.ForeignKey(LeaveType, on_delete=models.PROTECT, related_name="encashments")
    reference = models.CharField(max_length=100, blank=True, null=True, unique=True, editable=False)
    reason = models.TextField(blank=True)
    request_date = models.DateField(default=timezone.localdate)
    days = models.DecimalField(max_digits=6, decimal_places=2, validators=[MinValueValidator(Decimal("0.25"))])
    amount = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    rate_per_day = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    valuation_method = models.CharField(max_length=24, blank=True, editable=False)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.DRAFT)
    submitted_at = models.DateTimeField(blank=True, null=True, editable=False)
    approved_at = models.DateTimeField(blank=True, null=True, editable=False)
    approver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="leave_encashment_approvals",
    )

    class Meta:
        ordering = ["-request_date"]
        indexes = [
            models.Index(fields=["employee", "leave_type", "request_date"], name="hr_encashment_quota_idx")
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.employee_id and self.leave_type_id and self.employee.company_id != self.leave_type.company_id:
            errors["leave_type"] = "Leave type must belong to the employee company."
        if self.days is not None and self.days <= 0:
            errors["days"] = "Requested days must be greater than zero."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.employee} - {self.days} days"


class LeaveEncashmentBucket(TimeStampedModel):
    class Status(models.TextChoices):
        RESERVED = "reserved", "Reserved"
        POSTED = "posted", "Posted"
        RELEASED = "released", "Released"
        REVERSED = "reversed", "Reversed"

    encashment = models.ForeignKey(LeaveEncashment, on_delete=models.PROTECT, related_name="bucket_details")
    bucket = models.ForeignKey(LeaveBucket, on_delete=models.PROTECT, related_name="encashment_details")
    days = models.DecimalField(max_digits=7, decimal_places=2)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.RESERVED)
    posted_at = models.DateTimeField(blank=True, null=True)
    reversed_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        ordering = ["bucket__expiry_date", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["encashment", "bucket"], name="unique_encashment_bucket")
        ]

    def __str__(self):
        return f"{self.encashment} - {self.bucket} - {self.days}"


class PayrollVariable(TimeStampedModel):
    class CalendarMetric(models.TextChoices):
        CALENDAR_DAYS = "calendar_days", "Total calendar days in period"
        WORKING_DAYS = "working_days", "Total working days by schedule"
        SATURDAYS = "saturdays", "Total Saturdays"
        SUNDAYS = "sundays", "Total Sundays"
        SCHEDULED_HOURS = "scheduled_hours", "Total scheduled working hours"
        PUBLIC_HOLIDAYS = "public_holidays", "Total public holidays"

    class PeriodReference(models.TextChoices):
        PAYSLIP_RANGE = "payslip_range", "Payslip date range"
        FULL_MONTH = "full_month", "Full calendar month"

    class PeriodCutoff(models.TextChoices):
        NONE = "none", "No cutoff"
        CONTRACT_END = "contract_end", "Cap at contract end date"

    class AttendanceMetric(models.TextChoices):
        STATUS_ROWS = "status_rows", "Attendance rows matching status/category"
        PAID_SCHEDULED_DAYS = "paid_scheduled_days", "Paid scheduled workdays"
        SUM_NUMERIC_FIELD = "sum_numeric_field", "Sum numeric attendance field"
        LATE_DEDUCTION_AMOUNT = "late_deduction_amount", "Late deduction amount by policy brackets"

    class AttendanceCountLogic(models.TextChoices):
        NO_RECORD = "no_record", "Count days with no attendance record"
        HAS_RECORD = "has_record", "Count days with attendance record"
        MEETS_MINIMUM = "meets_minimum", "Count days meeting minimum hours"
        BELOW_MINIMUM = "below_minimum", "Count days below minimum hours"

    class CompareAgainst(models.TextChoices):
        WORKING_SCHEDULE = "working_schedule", "Working schedule"
        CALENDAR_DAYS = "calendar_days", "Calendar days"
        CONTRACT_DAYS = "contract_days", "Contract working days"

    class LeaveMetric(models.TextChoices):
        VALIDATED_DAYS = "validated_leave_days", "Validated leave days"
        REMAINING_BALANCE = "remaining_balance", "Remaining leave balance"

    class OvertimeMetric(models.TextChoices):
        APPROVED_HOURS = "approved_hours", "Approved overtime hours"

    class ExpectedResult(models.TextChoices):
        SINGLE_VALUE = "single_value", "Single Value"
        SINGLE_ROW = "single_row", "Single Row"
        AGGREGATED = "aggregated", "Aggregated Value"

    class Unit(models.TextChoices):
        DAYS = "days", "Days"
        HOURS = "hours", "Hours"
        COUNT = "count", "Count"
        MINUTES = "minutes", "Minutes"

    class VariableKind(models.TextChoices):
        WORKED_DAY = "worked_day", "Worked Day"
        CUSTOM = "custom", "Custom"

    class SourceType(models.TextChoices):
        CALENDAR = "calendar", "Calendar"
        ATTENDANCE = "attendance", "Attendance"
        LEAVE = "leave", "Leave"
        OVERTIME = "overtime", "Overtime"
        FORMULA = "formula", "Custom Formula"
        SQL = "sql", "Read-only SQL"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="payroll_variables")
    code = models.CharField(max_length=64)
    name = models.CharField(max_length=120)
    variable_kind = models.CharField(max_length=20, choices=VariableKind.choices, default=VariableKind.WORKED_DAY)
    source_type = models.CharField(max_length=20, choices=SourceType.choices, default=SourceType.CALENDAR)
    unit = models.CharField(max_length=20, choices=Unit.choices, default=Unit.DAYS)
    value = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    description = models.TextField(blank=True)
    calendar_metric = models.CharField(max_length=30, choices=CalendarMetric.choices, blank=True)
    period_reference = models.CharField(
        max_length=30, choices=PeriodReference.choices, default=PeriodReference.PAYSLIP_RANGE
    )
    period_cutoff = models.CharField(max_length=30, choices=PeriodCutoff.choices, default=PeriodCutoff.NONE)
    attendance_metric = models.CharField(
        max_length=30, choices=AttendanceMetric.choices, default=AttendanceMetric.STATUS_ROWS
    )
    attendance_numeric_field = models.CharField(
        max_length=64,
        choices=[
            ("break_late_minutes", "Break Late Minutes"),
            ("check_in_late_minutes", "Check-in Late Minutes"),
        ],
        blank=True,
    )
    attendance_status = models.ForeignKey(
        "AttendanceStatusDefinition",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="payroll_variables",
    )
    attendance_count_logic = models.CharField(
        max_length=30, choices=AttendanceCountLogic.choices, blank=True
    )
    attendance_status_category = models.CharField(
        max_length=20, choices=AttendanceStatusDefinition.AnalysisCategory.choices, blank=True
    )
    compare_against = models.CharField(
        max_length=30, choices=CompareAgainst.choices, default=CompareAgainst.WORKING_SCHEDULE
    )
    exclude_weekends = models.BooleanField(default=False)
    exclude_public_holidays = models.BooleanField(default=False)
    leave_metric = models.CharField(max_length=30, choices=LeaveMetric.choices, default=LeaveMetric.VALIDATED_DAYS)
    leave_type = models.ForeignKey(
        "LeaveType", on_delete=models.SET_NULL, blank=True, null=True, related_name="payroll_variables"
    )
    auto_generate_from_leave_type_code = models.BooleanField(default=False)
    overtime_metric = models.CharField(
        max_length=30, choices=OvertimeMetric.choices, default=OvertimeMetric.APPROVED_HOURS
    )
    formula = models.TextField(blank=True)
    query_label = models.CharField(max_length=120, blank=True)
    expected_result = models.CharField(max_length=20, choices=ExpectedResult.choices, blank=True)
    sql_query = models.TextField(blank=True)
    output_column = models.CharField(max_length=64, blank=True)
    fallback_value = models.CharField(max_length=64, blank=True)
    source_config = models.JSONField(default=dict, blank=True)
    visible_in_payslip = models.BooleanField(default=True)
    is_system_default = models.BooleanField(default=False, editable=False)
    default_behavior_key = models.CharField(max_length=80, blank=True, editable=False)
    sequence = models.PositiveIntegerField(default=10)
    effective_date = models.DateField(default=timezone.localdate)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sequence", "code", "-effective_date"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_payroll_variable_code_per_company")
        ]

    @property
    def configuration_summary(self):
        if self.source_type == self.SourceType.CALENDAR:
            summary = f"Calendar: {self.get_calendar_metric_display() or 'Not configured'}; period {self.get_period_reference_display()}"
            if self.period_cutoff != self.PeriodCutoff.NONE:
                summary += f"; cutoff {self.get_period_cutoff_display()}"
            return summary
        if self.source_type == self.SourceType.ATTENDANCE:
            parts = [f"Attendance: {self.get_attendance_metric_display()}"]
            if self.attendance_status_id:
                parts.append(f"status {self.attendance_status}")
            elif self.attendance_status_category:
                parts.append(f"category {self.attendance_status_category}")
            if self.attendance_numeric_field:
                parts.append(f"field {self.attendance_numeric_field}")
            elif self.attendance_count_logic:
                parts.append(self.get_attendance_count_logic_display())
            if self.compare_against:
                parts.append(f"against {self.get_compare_against_display()}")
            return "; ".join(parts)
        if self.source_type == self.SourceType.LEAVE:
            suffix = f"; type {self.leave_type}" if self.leave_type_id else ""
            return f"Leave: {self.get_leave_metric_display()}{suffix}"
        if self.source_type == self.SourceType.OVERTIME:
            return f"Overtime: {self.get_overtime_metric_display()}"
        if self.source_type == self.SourceType.FORMULA:
            return "Formula: safe expression" if self.formula else "Formula: not configured"
        if self.source_type == self.SourceType.SQL:
            return "SQL: read-only query" if self.sql_query else "SQL: not configured"
        return self.source_type

    def clean(self):
        super().clean()
        errors = {}
        if self.source_type == self.SourceType.FORMULA and not self.formula.strip():
            errors["formula"] = "Formula source requires an expression."
        elif self.source_type == self.SourceType.FORMULA:
            try:
                ast.parse(self.formula, mode="eval")
            except SyntaxError as exc:
                errors["formula"] = f"Formula syntax is invalid: {exc.msg}."
        if self.source_type == self.SourceType.CALENDAR and not self.calendar_metric:
            errors["calendar_metric"] = "Calendar source requires a calendar metric."
        if self.source_type == self.SourceType.CALENDAR and not self.period_reference:
            errors["period_reference"] = "Calendar source requires a period reference."
        if self.source_type == self.SourceType.ATTENDANCE:
            if not self.attendance_metric:
                errors["attendance_metric"] = "Attendance source requires an attendance metric."
            if self.attendance_metric == self.AttendanceMetric.SUM_NUMERIC_FIELD and not self.attendance_numeric_field:
                errors["attendance_numeric_field"] = "Select an allowed numeric attendance field."
            if self.attendance_metric == self.AttendanceMetric.PAID_SCHEDULED_DAYS and (
                self.attendance_status_id or self.attendance_status_category or self.attendance_count_logic
            ):
                errors["attendance_metric"] = "Paid scheduled days cannot use attendance status filters."
            if self.attendance_metric == self.AttendanceMetric.LATE_DEDUCTION_AMOUNT and self.attendance_numeric_field:
                errors["attendance_numeric_field"] = "Numeric Attendance Field is not used for Late Deduction Amount."
            if self.attendance_metric == self.AttendanceMetric.SUM_NUMERIC_FIELD and self.attendance_count_logic:
                errors["attendance_count_logic"] = "Count Logic is not used for Sum Numeric Field."
            if self.attendance_metric != self.AttendanceMetric.SUM_NUMERIC_FIELD and self.attendance_numeric_field:
                errors["attendance_numeric_field"] = "Numeric Attendance Field is only valid for Sum Numeric Field."
        if self.source_type == self.SourceType.LEAVE and not self.leave_metric:
            errors["leave_metric"] = "Leave source requires a leave metric."
        if self.source_type == self.SourceType.OVERTIME and not self.overtime_metric:
            errors["overtime_metric"] = "Overtime source requires an overtime metric."
        if self.attendance_status_id and self.attendance_status.company_id != self.company_id:
            errors["attendance_status"] = "Attendance status must belong to the variable company."
        if self.leave_type_id and self.leave_type.company_id != self.company_id:
            errors["leave_type"] = "Leave type must belong to the variable company."
        if self.source_type == self.SourceType.SQL:
            normalized = self.sql_query.strip().rstrip(";").strip()
            head = normalized.lower()
            if not normalized:
                errors["sql_query"] = "SQL variables require a read-only SELECT statement."
            if not (head.startswith("select") or head.startswith("with")) or ";" in normalized:
                errors["sql_query"] = "SQL variables must contain one read-only SELECT statement."
            if re.search(
                r"\b(insert|update|delete|drop|alter|truncate|create|grant|revoke|merge|into|copy|vacuum)\b",
                normalized,
                re.I,
            ):
                errors["sql_query"] = "SQL variables may not mutate data."
            if not self.output_column.strip():
                errors["output_column"] = "SQL variables require an output column."
            if not self.expected_result:
                errors["expected_result"] = "SQL variables require an expected result."
        lowered_formula = (self.formula or "").lower()
        blocked_formula_tokens = (
            "import", "exec", "eval", "compile", "open", "globals", "locals", "builtins", "__",
            "self", "env", "cr", "sudo", "getattr", "setattr", "delattr", "subprocess", "os.", "sys.",
            "lambda",
        )
        blocked_token = ""
        for token in blocked_formula_tokens:
            if token == "__" and token in lowered_formula:
                blocked_token = token
                break
            if token.endswith("."):
                pattern = rf"(?<![A-Za-z0-9_]){re.escape(token[:-1])}\s*\."
            else:
                pattern = rf"(?<![A-Za-z0-9_]){re.escape(token)}(?![A-Za-z0-9_])"
            if re.search(pattern, lowered_formula):
                blocked_token = token
                break
        if blocked_token:
            errors["formula"] = f"Formula contains a blocked identifier: {blocked_token}"
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if (
            self.source_type == self.SourceType.LEAVE
            and self.auto_generate_from_leave_type_code
            and not (self.code or "").strip()
            and self.leave_type_id
        ):
            self.code = f"LEAVE_{self.leave_type.code}"
        normalized = (self.code or "").strip().upper().replace(" ", "_")
        if not normalized or not normalized.replace("_", "").isalnum():
            raise ValidationError({"code": "Variable code may only contain letters, digits, and underscores."})
        self.code = normalized
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.code} - {self.name}"


class AttendanceLateDeductionPolicy(TimeStampedModel):
    class PolicyType(models.TextChoices):
        BRACKET = "bracket", "Bracket"
        INTERVAL = "interval", "Interval"

    class ApplyTo(models.TextChoices):
        ALL = "all", "All Employees"
        DEPARTMENT = "department", "Department"
        JOB = "job", "Job Position"
        EMPLOYEE = "employee", "Employee"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="late_deduction_policies")
    name = models.CharField(max_length=128)
    effective_from = models.DateField(default=timezone.localdate)
    effective_to = models.DateField(blank=True, null=True)
    policy_type = models.CharField(max_length=16, choices=PolicyType.choices, default=PolicyType.BRACKET)
    apply_to = models.CharField(max_length=16, choices=ApplyTo.choices, default=ApplyTo.ALL)
    departments = models.ManyToManyField(Department, blank=True, related_name="late_deduction_policies")
    job_positions = models.ManyToManyField("JobPosition", blank=True, related_name="late_deduction_policies")
    employees = models.ManyToManyField(Employee, blank=True, related_name="late_deduction_policies")
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-effective_from", "pk"]
        indexes = [
            models.Index(
                fields=["company", "active", "effective_from", "effective_to"],
                name="hr_late_policy_effective_idx",
            )
        ]

    def clean(self):
        super().clean()
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValidationError({"effective_to": "Effective end must be on or after effective start."})

    def applies_to(self, employee):
        if self.apply_to == self.ApplyTo.ALL:
            return True
        if self.apply_to == self.ApplyTo.DEPARTMENT:
            return employee.department_record_id in {row.pk for row in self.departments.all()}
        if self.apply_to == self.ApplyTo.JOB:
            return employee.job_position_id in {row.pk for row in self.job_positions.all()}
        if self.apply_to == self.ApplyTo.EMPLOYEE:
            return employee.pk in {row.pk for row in self.employees.all()}
        return False

    def validate_lines(self):
        if self.policy_type == self.PolicyType.BRACKET:
            rows = list(self.brackets.order_by("min_minutes", "pk"))
            if not rows or rows[0].min_minutes != 0:
                raise ValidationError("Late-deduction brackets must start at 0 minutes.")
            previous_max = -1
            for index, row in enumerate(rows):
                if row.min_minutes != previous_max + 1:
                    raise ValidationError("Late-deduction brackets must be contiguous.")
                if row.max_minutes is None:
                    if index != len(rows) - 1:
                        raise ValidationError("An unlimited bracket must be the final bracket.")
                    previous_max = 10**9
                else:
                    previous_max = row.max_minutes
            return
        if not self.intervals.exists():
            raise ValidationError("Add at least one late-deduction interval.")

    def amount_for_minutes(self, minutes):
        self.validate_lines()
        minutes = max(int(minutes or 0), 0)
        if self.policy_type == self.PolicyType.INTERVAL:
            for row in self.intervals.all():
                if minutes < row.minutes or (row.maximum_minutes is not None and minutes > row.maximum_minutes):
                    continue
                units = minutes // row.minutes if row.multiply else 1
                return row.amount * units, row.pk
            return Decimal("0"), None
        for row in self.brackets.all():
            if minutes >= row.min_minutes and (row.max_minutes is None or minutes <= row.max_minutes):
                return row.amount, row.pk
        return Decimal("0"), None

    def __str__(self):
        return self.name


class AttendanceLateDeductionBracket(TimeStampedModel):
    policy = models.ForeignKey(
        AttendanceLateDeductionPolicy, on_delete=models.PROTECT, related_name="brackets"
    )
    min_minutes = models.PositiveIntegerField()
    max_minutes = models.PositiveIntegerField(blank=True, null=True)
    amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)

    class Meta:
        ordering = ["min_minutes", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["policy", "min_minutes"], name="unique_late_bracket_start"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.max_minutes is not None and self.max_minutes < self.min_minutes:
            errors["max_minutes"] = "Maximum minutes cannot be below minimum minutes."
        if self.amount < 0:
            errors["amount"] = "Deduction amount cannot be negative."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.policy} · {self.min_minutes}-{self.max_minutes or '∞'}"


class AttendanceLateDeductionInterval(TimeStampedModel):
    policy = models.ForeignKey(
        AttendanceLateDeductionPolicy, on_delete=models.PROTECT, related_name="intervals"
    )
    minutes = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    multiply = models.BooleanField(default=False)
    maximum_minutes = models.PositiveIntegerField(blank=True, null=True)

    class Meta:
        ordering = ["minutes", "pk"]

    def clean(self):
        super().clean()
        errors = {}
        if self.amount < 0:
            errors["amount"] = "Deduction amount cannot be negative."
        if self.maximum_minutes is not None and self.maximum_minutes < self.minutes:
            errors["maximum_minutes"] = "Maximum minutes must be at least the interval size."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.policy} · every {self.minutes} minutes"


class SalaryPackage(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="salary_packages")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    grade = models.ForeignKey(EmployeeGrade, on_delete=models.SET_NULL, blank=True, null=True, related_name="salary_packages")
    base_salary = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    description = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_salary_package_code_per_company")]

    @property
    def component_count(self):
        prefetched = getattr(self, "_prefetched_objects_cache", {}).get("lines")
        return len(prefetched) if prefetched is not None else self.lines.count()

    def save(self, *args, **kwargs):
        normalized = (self.code or "").strip().upper().replace(" ", "_")
        if not normalized or not normalized.replace("_", "").isalnum():
            raise ValidationError({"code": "Package code may only contain letters, digits, and underscores."})
        if self.pk:
            original_company_id = type(self).objects.filter(pk=self.pk).values_list("company_id", flat=True).first()
            if original_company_id is not None and original_company_id != self.company_id:
                reference_model = _reference_model_if_used(_SALARY_PACKAGE_REFERENCES, self.pk)
                if reference_model is not None:
                    raise ValidationError({
                        "company": (
                            "Salary package company cannot be changed because it is already used in "
                            f"{reference_model._meta.verbose_name}. Duplicate the package instead."
                        )
                    })
        self.code = normalized
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.code} - {self.name}"


class SalaryPackageLine(TimeStampedModel):
    salary_package = models.ForeignKey(SalaryPackage, on_delete=models.PROTECT, related_name="lines")
    sequence = models.PositiveIntegerField(default=10)
    component = models.ForeignKey(SalaryComponent, on_delete=models.PROTECT, related_name="package_lines")

    class Meta:
        ordering = ["salary_package_id", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["salary_package", "component"], name="unique_salary_package_component"),
            models.UniqueConstraint(fields=["salary_package", "sequence"], name="unique_salary_package_sequence"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.salary_package_id and self.component_id:
            if self.salary_package.company_id != self.component.company_id:
                errors["component"] = "Salary package components must belong to the same company."
            elif not self.component.active:
                errors["component"] = "Select an active salary component."
            dependencies = self.component.dependency_codes()
            if dependencies:
                available = set(
                    self.salary_package.lines.filter(
                        sequence__lt=self.sequence,
                        component__code__in=dependencies,
                    ).exclude(pk=self.pk).order_by().values_list("component__code", flat=True)
                )
                missing = sorted(dependencies - available)
                if missing:
                    errors["sequence"] = (
                        "Place required component(s) earlier in this package: " + ", ".join(missing)
                    )
        if errors:
            raise ValidationError(errors)

    @transaction.atomic
    def save(self, *args, **kwargs):
        previous_package_id = None
        if self.pk:
            previous_package_id = (
                type(self).objects.filter(pk=self.pk)
                .order_by()
                .values_list("salary_package_id", flat=True)
                .first()
            )
        self.full_clean()
        result = super().save(*args, **kwargs)
        validate_salary_package_dependencies({previous_package_id, self.salary_package_id})
        return result

    @transaction.atomic
    def delete(self, *args, **kwargs):
        package_id = self.salary_package_id
        result = super().delete(*args, **kwargs)
        validate_salary_package_dependencies({package_id})
        return result

    def __str__(self):
        return f"{self.salary_package} · {self.component}"


def validate_salary_package_dependencies(package_ids=(), *, component_id=None):
    """Validate package component ordering with one bounded query for all packages."""
    package_ids = {package_id for package_id in package_ids if package_id is not None}
    if not package_ids and component_id is None:
        return
    lines = SalaryPackageLine.objects.all()
    if component_id is not None:
        lines = lines.filter(salary_package__lines__component_id=component_id)
    else:
        lines = lines.filter(salary_package_id__in=package_ids)
    lines = lines.select_related(
        "component__percentage_base_component",
    ).order_by("salary_package_id", "sequence", "pk")
    current_package_id = None
    sequence_by_code = {}
    for line in lines.iterator(chunk_size=500):
        if line.salary_package_id != current_package_id:
            current_package_id = line.salary_package_id
            sequence_by_code = {}
        if not line.component.active:
            raise ValidationError({
                "component": f"Salary package contains inactive component: {line.component.code}"
            })
        missing = sorted(
            dependency
            for dependency in line.component.dependency_codes()
            if dependency not in sequence_by_code or sequence_by_code[dependency] >= line.sequence
        )
        if missing:
            raise ValidationError({
                "sequence": "Place required component(s) earlier in this package: " + ", ".join(missing)
            })
        sequence_by_code[line.component.code] = line.sequence


class PayrollReportTemplate(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="payroll_report_templates")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    salary_components = models.ManyToManyField(
        SalaryComponent,
        blank=True,
        related_name="payroll_report_templates",
        help_text="Leave empty only when the report should include every salary component.",
    )
    columns = models.TextField(blank=True, help_text="Legacy comma-separated columns; component selection takes priority.")
    file_format = models.CharField(max_length=12, default="xlsx", editable=False)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_payroll_report_template_code_per_company")
        ]

    def __str__(self):
        return f"{self.code} - {self.name}"

    def clean(self):
        super().clean()
        self.code = (self.code or "").strip().upper()

    def save(self, *args, **kwargs):
        self.code = (self.code or "").strip().upper()
        return super().save(*args, **kwargs)


class EmployeeLoanRequest(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        WAITING = "waiting", "Waiting for Approval"
        CONFIRMED = "confirmed", "Confirmed"
        DISBURSED = "disbursed", "Disbursed"
        ACTIVE = "active", "Active"
        SETTLED = "settled", "Settled"
        REFUSED = "refused", "Refused"
        CANCELLED = "cancelled", "Cancelled"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="employee_loan_requests")
    loan_type = models.ForeignKey(LoanType, on_delete=models.PROTECT, related_name="requests")
    loan_policy = models.ForeignKey(
        LoanPolicy,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="requests",
    )
    number = models.CharField(max_length=40, unique=True)
    request_date = models.DateField(default=timezone.localdate)
    amount = models.DecimalField(max_digits=18, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    term_months = models.PositiveIntegerField(default=12, validators=[MinValueValidator(1)])
    interest_rate = models.DecimalField(max_digits=6, decimal_places=3, default=0)
    disbursement_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    disbursed_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    disbursement_reference = models.CharField(max_length=100, blank=True, editable=False)
    disbursement_date = models.DateTimeField(blank=True, null=True, editable=False)
    approved_at = models.DateTimeField(blank=True, null=True, editable=False)
    settled_at = models.DateTimeField(blank=True, null=True, editable=False)
    purpose = models.TextField(blank=True)
    disbursement_method = models.CharField(
        max_length=12,
        choices=PayrollPaymentMethod.choices,
        default=PayrollPaymentMethod.BANK,
    )
    payroll_disbursement_period = models.ForeignKey(
        "PayrollPeriod",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="loan_disbursements",
    )
    payroll_disbursement_period_line = models.ForeignKey(
        "PayrollPeriodLine",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="loan_disbursements",
    )
    payroll_disbursement_state = models.CharField(
        max_length=12,
        choices=PayrollSourceState.choices,
        default=PayrollSourceState.NONE,
        editable=False,
    )
    payroll_disbursement_run = models.ForeignKey(
        "PayrollRun",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="loan_disbursement_sources",
        editable=False,
    )
    payroll_disbursement_payslip_line = models.ForeignKey(
        "PayslipLine",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="loan_disbursement_sources",
        editable=False,
    )
    payroll_disbursement_reserved_at = models.DateTimeField(blank=True, null=True, editable=False)
    payroll_disbursement_reserved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="loan_payroll_disbursement_reservations",
        editable=False,
    )
    payroll_disbursement_settled_at = models.DateTimeField(blank=True, null=True, editable=False)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    approver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="employee_loan_approvals",
    )

    class Meta:
        ordering = ["-request_date"]

    def clean(self):
        super().clean()
        errors = {}
        company_id = self.employee.company_id if self.employee_id else None
        if self.loan_type_id and company_id and self.loan_type.company_id != company_id:
            errors["loan_type"] = "Loan Type must belong to the employee company."
        if self.loan_policy_id:
            if self.loan_policy.company_id != company_id or self.loan_policy.loan_type_id != self.loan_type_id:
                errors["loan_policy"] = "Loan Policy must match the employee company and Loan Type."
        if self.disbursement_method == PayrollPaymentMethod.PAYROLL:
            if not self.loan_policy_id or not self.loan_policy.allow_payroll_disbursement:
                errors["loan_policy"] = "Select a Loan Policy that allows payroll disbursement."
            if not self.payroll_disbursement_period_id:
                errors["payroll_disbursement_period"] = "Select a Payroll Period for payroll disbursement."
        if self.payroll_disbursement_period_id and company_id:
            if self.payroll_disbursement_period.company_id != company_id:
                errors["payroll_disbursement_period"] = "Payroll Period must belong to the employee company."
        if self.payroll_disbursement_period_line_id and (
            self.payroll_disbursement_period_line.period_id != self.payroll_disbursement_period_id
        ):
            errors["payroll_disbursement_period_line"] = "Payroll Period Line must belong to the selected period."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.number


class LoanInstallment(TimeStampedModel):
    class Status(models.TextChoices):
        SCHEDULED = "scheduled", "Scheduled"
        DUE = "due", "Due"
        PAID = "paid", "Paid"
        OVERDUE = "overdue", "Overdue"
        CANCELLED = "cancelled", "Cancelled"

    loan = models.ForeignKey(EmployeeLoanRequest, on_delete=models.CASCADE, related_name="installments")
    sequence = models.PositiveIntegerField()
    due_date = models.DateField()
    principal = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    interest = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    paid_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    collect_via_payroll = models.BooleanField(default=False)
    payroll_state = models.CharField(
        max_length=12,
        choices=PayrollSourceState.choices,
        default=PayrollSourceState.NONE,
        editable=False,
    )
    payroll_run = models.ForeignKey(
        "PayrollRun",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="loan_installment_sources",
        editable=False,
    )
    payroll_payslip_line = models.ForeignKey(
        "PayslipLine",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="loan_installment_sources",
        editable=False,
    )
    payroll_reserved_at = models.DateTimeField(blank=True, null=True, editable=False)
    payroll_settled_at = models.DateTimeField(blank=True, null=True, editable=False)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.SCHEDULED)

    class Meta:
        ordering = ["loan", "sequence"]
        constraints = [models.UniqueConstraint(fields=["loan", "sequence"], name="unique_loan_installment_sequence")]

    @property
    def amount(self):
        return self.principal + self.interest

    @property
    def outstanding_amount(self):
        return max(self.amount - self.paid_amount, Decimal("0.00"))

    def clean(self):
        super().clean()
        errors = {}
        if self.paid_amount < 0 or self.paid_amount > self.amount:
            errors["paid_amount"] = "Paid amount must be between zero and the installment amount."
        if self.collect_via_payroll:
            policy = self.loan.loan_policy if self.loan_id else None
            if policy is None or not policy.allow_payroll_repayment:
                errors["collect_via_payroll"] = "The Loan Policy does not allow payroll repayment."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.loan} - {self.sequence}"


class LoanRepayment(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        POSTED = "posted", "Posted"
        SETTLED = "settled", "Settled"
        CANCELLED = "cancelled", "Cancelled"

    loan = models.ForeignKey(EmployeeLoanRequest, on_delete=models.PROTECT, related_name="repayments")
    installment = models.ForeignKey(
        LoanInstallment,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="repayments",
    )
    payment_date = models.DateField(default=timezone.localdate)
    amount = models.DecimalField(max_digits=18, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    reference = models.CharField(max_length=80, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-payment_date", "-created_at"]

    def __str__(self):
        return f"{self.loan} - {self.payment_date}"


class LoanEligibilityAssignment(TimeStampedModel):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="loan_eligibility_assignments")
    policy = models.ForeignKey(LoanPolicy, on_delete=models.PROTECT, related_name="eligibility_assignments")
    date_start = models.DateField(default=timezone.localdate)
    date_end = models.DateField(blank=True, null=True)
    maximum_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-date_start"]
        constraints = [
            models.UniqueConstraint(fields=["employee", "policy", "date_start"], name="unique_loan_eligibility_start")
        ]

    def clean(self):
        if self.date_end and self.date_end < self.date_start:
            raise ValidationError({"date_end": "End date must be on or after start date."})

    def __str__(self):
        return f"{self.employee} - {self.policy}"


class TrainingRequest(TimeStampedModel):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="training_requests")
    course = models.ForeignKey(TrainingCourse, on_delete=models.PROTECT, related_name="requests")
    requested_date = models.DateField(default=timezone.localdate)
    preferred_start_date = models.DateField(blank=True, null=True)
    business_reason = models.TextField()
    estimated_cost = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    status = models.CharField(max_length=16, choices=ApprovalStatus.choices, default=ApprovalStatus.DRAFT)
    approver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="training_request_approvals",
    )

    class Meta:
        ordering = ["-requested_date"]

    def __str__(self):
        return f"{self.employee} - {self.course}"


class TrainingProgress(TimeStampedModel):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="training_progress")
    conduct = models.ForeignKey(TrainingConduct, on_delete=models.PROTECT, related_name="progress_records")
    completion_percent = models.PositiveSmallIntegerField(default=0, validators=[MinValueValidator(0), MaxValueValidator(100)])
    score = models.DecimalField(max_digits=5, decimal_places=2, blank=True, null=True)
    completed_date = models.DateField(blank=True, null=True)
    certificate_url = models.URLField(blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-updated_at"]
        constraints = [models.UniqueConstraint(fields=["employee", "conduct"], name="unique_training_progress")]

    def __str__(self):
        return f"{self.employee} - {self.conduct}"


class AdvanceCycle(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="advance_cycles")
    name = models.CharField(max_length=120)
    date_start = models.DateField()
    date_end = models.DateField()
    limit_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-date_start"]
        constraints = [models.UniqueConstraint(fields=["company", "name"], name="unique_advance_cycle_per_company")]

    def clean(self):
        if self.date_end < self.date_start:
            raise ValidationError({"date_end": "End date must be on or after start date."})

    def __str__(self):
        return self.name


class ExpenseCycle(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="expense_cycles")
    name = models.CharField(max_length=120)
    date_start = models.DateField()
    date_end = models.DateField()
    limit_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-date_start"]
        constraints = [models.UniqueConstraint(fields=["company", "name"], name="unique_expense_cycle_per_company")]

    def clean(self):
        if self.date_end < self.date_start:
            raise ValidationError({"date_end": "End date must be on or after start date."})

    def __str__(self):
        return self.name


class AdvanceLimitConsumption(TimeStampedModel):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="advance_limit_consumptions")
    cycle = models.ForeignKey(AdvanceCycle, on_delete=models.PROTECT, related_name="consumptions")
    transaction_reference = models.CharField(max_length=80)
    transaction_date = models.DateField(default=timezone.localdate)
    amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-transaction_date"]
        constraints = [
            models.UniqueConstraint(fields=["cycle", "transaction_reference"], name="unique_advance_consumption_reference")
        ]

    def __str__(self):
        return self.transaction_reference


class ExpenseLimitConsumption(TimeStampedModel):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="expense_limit_consumptions")
    cycle = models.ForeignKey(ExpenseCycle, on_delete=models.PROTECT, related_name="consumptions")
    transaction_reference = models.CharField(max_length=80)
    transaction_date = models.DateField(default=timezone.localdate)
    amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-transaction_date"]
        constraints = [
            models.UniqueConstraint(fields=["cycle", "transaction_reference"], name="unique_expense_consumption_reference")
        ]

    def __str__(self):
        return self.transaction_reference


# Detailed HR records required by the audited HMX menus, wizards, and history
# surfaces. They stay additive so existing GS Shop records remain compatible.


class EmployeeIDCardTemplate(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="employee_id_card_templates")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    validity_months = models.PositiveIntegerField(default=12)
    front_template_url = models.URLField(blank=True)
    back_template_url = models.URLField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_employee_id_card_template")]

    def __str__(self):
        return f"{self.code} - {self.name}"


class EmployeeIDCard(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"
        EXPIRED = "expired", "Expired"
        REVOKED = "revoked", "Revoked"
        REPLACED = "replaced", "Replaced"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="id_cards")
    template = models.ForeignKey(EmployeeIDCardTemplate, on_delete=models.PROTECT, related_name="cards")
    card_number = models.CharField(max_length=60, unique=True)
    issued_date = models.DateField(default=timezone.localdate)
    expiry_date = models.DateField(blank=True, null=True)
    rendered_card_url = models.URLField(blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)

    class Meta:
        ordering = ["employee__name", "-issued_date"]

    def clean(self):
        if self.expiry_date and self.expiry_date < self.issued_date:
            raise ValidationError({"expiry_date": "Expiry date must be on or after issued date."})
        if self.template_id and self.employee_id and self.template.company_id != self.employee.company_id:
            raise ValidationError({"template": "The ID card template must belong to the employee company."})

    def __str__(self):
        return f"{self.card_number} - {self.employee}"


class MultipleJobAssignment(TimeStampedModel):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="multiple_job_assignments")
    job_position = models.ForeignKey(JobPosition, on_delete=models.PROTECT, related_name="employee_assignments")
    date_start = models.DateField(default=timezone.localdate)
    date_end = models.DateField(blank=True, null=True)
    allocation_percent = models.DecimalField(max_digits=5, decimal_places=2, default=100, validators=[MaxValueValidator(100)])
    primary = models.BooleanField(default=False)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["employee__name", "-primary", "job_position__name"]
        constraints = [models.UniqueConstraint(fields=["employee", "job_position", "date_start"], name="unique_multiple_job_period")]

    def clean(self):
        if self.date_end and self.date_end < self.date_start:
            raise ValidationError({"date_end": "End date must be on or after start date."})
        if self.employee_id and self.job_position_id and self.employee.company_id != self.job_position.company_id:
            raise ValidationError({"job_position": "The job position must belong to the employee company."})

    def __str__(self):
        return f"{self.employee} - {self.job_position}"


class OrganizationConfiguration(TimeStampedModel):
    company = models.OneToOneField(Company, on_delete=models.PROTECT, related_name="hr_organization_configuration")
    organization_chart_enabled = models.BooleanField(default=True)
    allow_multiple_jobs = models.BooleanField(default=False)
    require_branch_scope = models.BooleanField(default=False)
    default_working_calendar = models.ForeignKey(
        WorkingCalendar,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="default_for_companies",
    )
    announcement_notifications = models.BooleanField(default=True)

    class Meta:
        ordering = ["company__name"]

    def clean(self):
        if (
            self.default_working_calendar_id
            and self.default_working_calendar.company_id != self.company_id
        ):
            raise ValidationError(
                {"default_working_calendar": "The working calendar must belong to the selected company."}
            )

    def __str__(self):
        return f"Organization Configuration - {self.company}"


class HRAnnouncement(TimeStampedModel):
    class Audience(models.TextChoices):
        ALL = "all", "All Employees"
        MANAGERS = "managers", "Managers"
        DEPARTMENT = "department", "Department"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="hr_announcements")
    title = models.CharField(max_length=180)
    body = models.TextField()
    audience = models.CharField(max_length=16, choices=Audience.choices, default=Audience.ALL)
    department = models.ForeignKey(Department, on_delete=models.SET_NULL, blank=True, null=True, related_name="announcements")
    publish_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField(blank=True, null=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-publish_at"]

    def clean(self):
        if self.expires_at and self.expires_at < self.publish_at:
            raise ValidationError({"expires_at": "Expiry must be on or after publication."})
        if self.audience == self.Audience.DEPARTMENT and not self.department_id:
            raise ValidationError({"department": "A department is required for department announcements."})
        if self.department_id and self.department.company_id != self.company_id:
            raise ValidationError({"department": "The department must belong to the selected company."})

    def __str__(self):
        return self.title


class ContractAllowanceHistory(TimeStampedModel):
    contract = models.ForeignKey(EmploymentContract, on_delete=models.PROTECT, related_name="allowance_history")
    allowance = models.ForeignKey(ContractAllowance, on_delete=models.PROTECT, related_name="history")
    previous_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    new_amount = models.DecimalField(max_digits=18, decimal_places=2)
    effective_date = models.DateField(default=timezone.localdate)
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="contract_allowance_changes")
    reason = models.TextField()

    class Meta:
        ordering = ["-effective_date", "-id"]

    def __str__(self):
        return f"{self.contract} - {self.allowance}"


class EmployeeDocumentBulkUpload(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PROCESSED = "processed", "Processed"
        DONE = "done", "Done"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="employee_document_bulk_uploads")
    name = models.CharField(max_length=100, blank=True)
    notes = models.TextField(blank=True)
    employee = models.ForeignKey(
        Employee,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="document_bulk_uploads",
    )
    document_type = models.ForeignKey(
        DocumentType,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="bulk_uploads",
    )
    issue_date = models.DateField(blank=True, null=True)
    expiry_date = models.DateField(blank=True, null=True)
    source_file_url = models.URLField(blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    total_files = models.PositiveIntegerField(default=0, editable=False)
    ready_count = models.PositiveIntegerField(default=0, editable=False)
    missing_count = models.PositiveIntegerField(default=0, editable=False)
    duplicate_count = models.PositiveIntegerField(default=0, editable=False)
    invalid_count = models.PositiveIntegerField(default=0, editable=False)
    imported_count = models.PositiveIntegerField(default=0, editable=False)
    completed_at = models.DateTimeField(blank=True, null=True, editable=False)
    active = models.BooleanField(default=True)
    # Legacy counters remain for compatibility with batches created before HMX parity.
    total_rows = models.PositiveIntegerField(default=0)
    successful_rows = models.PositiveIntegerField(default=0)
    failed_rows = models.PositiveIntegerField(default=0)
    processed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="employee_document_bulk_uploads",
    )
    error_log = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.name or f"Bulk Documents {self.created_at:%Y-%m-%d}"

    def clean(self):
        super().clean()
        if self.employee_id and self.employee.company_id != self.company_id:
            raise ValidationError({"employee": "The employee must belong to the selected company."})
        if self.document_type_id and self.document_type.company_id != self.company_id:
            raise ValidationError({"document_type": "The document type must belong to the selected company."})
        if self.issue_date and self.expiry_date and self.expiry_date <= self.issue_date:
            raise ValidationError({"expiry_date": "Expiry must be after the issue date."})

    def delete(self, *args, **kwargs):
        if self.status != self.Status.DRAFT:
            raise ValidationError("Bulk Upload Document can only be deleted while it is in Draft status.")
        return super().delete(*args, **kwargs)


class EmployeeDocumentBulkUploadLine(TimeStampedModel):
    class Status(models.TextChoices):
        READY = "ready", "Ready"
        MISSING = "missing", "Missing Info"
        DUPLICATE = "duplicate", "Duplicate"
        INVALID = "invalid", "Invalid"

    batch = models.ForeignKey(
        EmployeeDocumentBulkUpload,
        on_delete=models.CASCADE,
        related_name="lines",
    )
    sequence = models.PositiveIntegerField(default=1)
    file_data = models.BinaryField()
    file_name = models.CharField(max_length=255)
    content_type = models.CharField(max_length=120, blank=True)
    file_size = models.PositiveIntegerField(default=0)
    file_checksum = models.CharField(max_length=64, blank=True)
    employee = models.ForeignKey(
        Employee,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="document_bulk_upload_lines",
    )
    document_type = models.ForeignKey(
        DocumentType,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="bulk_upload_lines",
    )
    issue_date = models.DateField(blank=True, null=True)
    expiry_date = models.DateField(blank=True, null=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.MISSING)
    status_message = models.CharField(max_length=255, blank=True)
    existing_document = models.ForeignKey(
        EmployeeDocument,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="duplicate_bulk_upload_lines",
    )
    imported_document = models.ForeignKey(
        EmployeeDocument,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="bulk_imported_lines",
    )
    import_error = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["batch_id", "sequence", "pk"]
        indexes = [
            models.Index(fields=["batch", "status", "id"], name="hr_doc_bulk_line_idx"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["batch", "sequence"], name="unique_document_bulk_line_sequence"),
        ]

    def clean(self):
        super().clean()
        if self.batch_id and self.batch.status not in {
            EmployeeDocumentBulkUpload.Status.DRAFT,
            EmployeeDocumentBulkUpload.Status.PROCESSED,
        }:
            raise ValidationError("Completed bulk upload lines cannot be edited.")
        if self.employee_id and self.employee.company_id != self.batch.company_id:
            raise ValidationError({"employee": "The employee must belong to the batch company."})
        if self.document_type_id and self.document_type.company_id != self.batch.company_id:
            raise ValidationError({"document_type": "The document type must belong to the batch company."})

    def delete(self, *args, **kwargs):
        if self.batch.status == EmployeeDocumentBulkUpload.Status.DONE:
            raise ValidationError("Completed bulk upload lines cannot be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.batch} - {self.file_name}"


class EmployeeDocumentHistory(TimeStampedModel):
    document = models.ForeignKey(EmployeeDocument, on_delete=models.CASCADE, related_name="history")
    action = models.CharField(max_length=40)
    previous_status = models.CharField(max_length=16, blank=True)
    new_status = models.CharField(max_length=16)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, blank=True, null=True,
        related_name="employee_document_history",
    )
    note = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.document} - {self.action}"


class AttendanceRecomputeTransaction(TimeStampedModel):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPLIED = "applied", "Applied"
        REJECTED = "rejected", "Rejected"
        FAILED = "failed", "Failed"

    class Outcome(models.TextChoices):
        CREATED = "created", "Created"
        UPDATED = "updated", "Updated"
        UNCHANGED = "unchanged", "Unchanged"
        SKIPPED = "skipped", "Skipped"
        FAILED = "failed", "Failed"

    class ProcessingState(models.TextChoices):
        SUCCESS = "success", "Success"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped"

    recompute = models.ForeignKey(AttendanceRecompute, on_delete=models.CASCADE, related_name="transactions")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="attendance_recompute_transactions")
    attendance_date = models.DateField()
    raw_attendance = models.ManyToManyField(RawAttendance, blank=True, related_name="recompute_transactions")
    raw_count = models.PositiveIntegerField(default=0)
    previous_attendance = models.ForeignKey(
        "core.Attendance",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="previous_recompute_transactions",
    )
    previous_status = models.CharField(max_length=20, blank=True)
    previous_values = models.JSONField(default=dict, blank=True)
    proposed_values = models.JSONField(default=dict, blank=True)
    proposed_check_in = models.DateTimeField(blank=True, null=True)
    proposed_check_out = models.DateTimeField(blank=True, null=True)
    proposed_worked_hours = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    proposed_attendance_status = models.CharField(max_length=20, blank=True)
    outcome = models.CharField(max_length=16, choices=Outcome.choices, default=Outcome.SKIPPED)
    processing_state = models.CharField(
        max_length=16,
        choices=ProcessingState.choices,
        default=ProcessingState.SKIPPED,
    )
    excluded = models.BooleanField(default=False)
    payroll_locked = models.BooleanField(default=False)
    changed_fields = models.JSONField(default=list, blank=True)
    processing_note = models.TextField(blank=True)
    duration_ms = models.PositiveIntegerField(default=0)
    is_applied = models.BooleanField(default=False)
    applied_attendance = models.ForeignKey(
        "core.Attendance",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="applied_recompute_transactions",
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    error_message = models.TextField(blank=True)

    class Meta:
        ordering = ["attendance_date", "employee__name"]
        constraints = [models.UniqueConstraint(fields=["recompute", "employee", "attendance_date"], name="unique_recompute_employee_date")]
        indexes = [
            models.Index(fields=["recompute", "processing_state", "outcome"], name="hr_recompute_line_idx"),
        ]

    def __str__(self):
        return f"{self.employee} - {self.attendance_date}"


class LeaveBulkOperation(TimeStampedModel):
    class Operation(models.TextChoices):
        ALLOCATE = "allocate", "Generate Allocation"
        IMPORT = "import", "Bulk Import"
        ADJUST = "adjust", "Balance Adjustment"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="leave_bulk_operations")
    operation = models.CharField(max_length=16, choices=Operation.choices)
    leave_type = models.ForeignKey(LeaveType, on_delete=models.PROTECT, blank=True, null=True, related_name="bulk_operations")
    period_start = models.DateField()
    period_end = models.DateField()
    employee_count = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=16, choices=ApprovalStatus.choices, default=ApprovalStatus.DRAFT)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="leave_bulk_operations")
    source_file_url = models.URLField(blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def clean(self):
        if self.period_end < self.period_start:
            raise ValidationError({"period_end": "Period end must be on or after period start."})

    def __str__(self):
        return f"{self.get_operation_display()} - {self.period_start}"


class PayrollDisbursement(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PREPARING = "preparing", "Preparing Payslips"
        GENERATED = "generated", "Payment Prepared"
        SUBMITTED = "submitted", "Submitted"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"

    payroll_run = models.ForeignKey(PayrollRun, on_delete=models.PROTECT, related_name="disbursements")
    branch = models.ForeignKey(
        "organization.Branch",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="payroll_disbursements",
    )
    reference = models.CharField(max_length=80, unique=True)
    idempotency_key = models.CharField(
        max_length=160,
        unique=True,
        editable=False,
        default=uuid.uuid4,
    )
    disbursement_date = models.DateField(default=timezone.localdate)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    bank_file_url = models.URLField(blank=True)
    preparation_cursor = models.PositiveBigIntegerField(default=0, editable=False)
    prepared_count = models.PositiveIntegerField(default=0, editable=False)
    prepared_at = models.DateTimeField(blank=True, null=True, editable=False)
    payment_reference = models.CharField(max_length=255, blank=True, editable=False)
    payment_event = models.OneToOneField(
        "PayrollAccountingEvent", on_delete=models.PROTECT, blank=True, null=True,
        related_name="disbursement", editable=False,
    )
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        editable=False,
        related_name="confirmed_payroll_disbursements",
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    response_message = models.TextField(blank=True)
    account_snapshot = models.JSONField(default=dict, blank=True, editable=False)
    posted_at = models.DateTimeField(blank=True, null=True, editable=False)
    settlement_sync_error = models.TextField(blank=True, editable=False)

    class Meta:
        ordering = ["-disbursement_date"]

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(
            pk=self.pk,
            status=self.Status.COMPLETED,
        ).exists():
            raise ValidationError("Posted payroll disbursements are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status == self.Status.COMPLETED:
            raise ValidationError("Posted payroll disbursements cannot be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return self.reference


class PayrollDisbursementLine(TimeStampedModel):
    class Status(models.TextChoices):
        PREPARED = "prepared", "Prepared"
        PAID = "paid", "Paid"

    disbursement = models.ForeignKey(
        PayrollDisbursement, on_delete=models.PROTECT, related_name="lines"
    )
    payslip = models.ForeignKey(Payslip, on_delete=models.PROTECT, related_name="disbursement_lines")
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PREPARED)
    paid_at = models.DateTimeField(blank=True, null=True, editable=False)

    class Meta:
        ordering = ["payslip_id"]
        constraints = [
            models.UniqueConstraint(fields=["disbursement", "payslip"], name="unique_payroll_disbursement_payslip")
        ]
        indexes = [models.Index(fields=["disbursement", "id"], name="hr_disbursement_cursor_idx")]

    def __str__(self):
        return f"{self.disbursement} - {self.payslip}"


class PayrollAccountingEvent(TimeStampedModel):
    class EventType(models.TextChoices):
        ACCRUAL = "accrual", "Payroll Accrual"
        PAYMENT = "payment", "Payroll Payment"
        REVERSAL = "reversal", "Reversal"

    payroll_run = models.ForeignKey(PayrollRun, on_delete=models.PROTECT, related_name="accounting_events")
    event_type = models.CharField(max_length=16, choices=EventType.choices)
    reference = models.CharField(max_length=80)
    event_date = models.DateField(default=timezone.localdate)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    journal_reference = models.CharField(max_length=80, blank=True)
    status = models.CharField(max_length=16, default="pending")
    payload = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-event_date", "-id"]
        constraints = [models.UniqueConstraint(fields=["payroll_run", "event_type", "reference"], name="unique_payroll_accounting_event")]

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk, status="posted").exists():
            raise ValidationError("Posted payroll accounting events are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status == "posted":
            raise ValidationError("Posted payroll accounting events cannot be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return self.reference


class EmployeeLoanOffer(TimeStampedModel):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="loan_offers")
    loan_type = models.ForeignKey(LoanType, on_delete=models.PROTECT, related_name="offers")
    offered_amount = models.DecimalField(max_digits=18, decimal_places=2)
    interest_rate = models.DecimalField(max_digits=6, decimal_places=3, default=0)
    term_months = models.PositiveIntegerField(default=12)
    offered_date = models.DateField(default=timezone.localdate)
    expiry_date = models.DateField()
    accepted = models.BooleanField(default=False)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-offered_date"]

    def clean(self):
        if self.expiry_date < self.offered_date:
            raise ValidationError({"expiry_date": "Expiry date must be on or after offered date."})

    def __str__(self):
        return f"{self.employee} - {self.loan_type}"


class CareerTransitionChangeHistory(TimeStampedModel):
    request = models.ForeignKey(CareerTransitionRequest, on_delete=models.CASCADE, related_name="change_history")
    field_name = models.CharField(max_length=80)
    previous_value = models.TextField(blank=True)
    new_value = models.TextField(blank=True)
    effective_date = models.DateField(default=timezone.localdate)
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="career_transition_changes")
    note = models.TextField(blank=True)

    class Meta:
        ordering = ["-effective_date", "-id"]

    def __str__(self):
        return f"{self.request} - {self.field_name}"


class TrainingCategory(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="training_categories")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_training_category_code")]

    def __str__(self):
        return f"{self.code} - {self.name}"


class FaceRecognitionProfile(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        ENROLLED = "enrolled", "Enrolled"
        SUSPENDED = "suspended", "Suspended"
        REVOKED = "revoked", "Revoked"

    employee = models.OneToOneField(Employee, on_delete=models.PROTECT, related_name="face_recognition_profile")
    provider = models.CharField(max_length=80, blank=True)
    external_reference = models.CharField(max_length=120, blank=True)
    consent_at = models.DateTimeField(blank=True, null=True)
    enrolled_at = models.DateTimeField(blank=True, null=True)
    last_verified_at = models.DateTimeField(blank=True, null=True)
    face_image_content_type = models.CharField(max_length=40, blank=True, editable=False)
    face_image_content = models.BinaryField(blank=True, null=True, editable=False)
    face_descriptor = models.JSONField(default=list, blank=True, editable=False)
    image_digest = models.CharField(max_length=64, blank=True, editable=False)
    enrolled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="enrolled_face_profiles",
        editable=False,
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["employee__name"]

    def __str__(self):
        return str(self.employee)


class ExpenseProductCategory(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="expense_product_categories")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    default_limit = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    receipt_required = models.BooleanField(default=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_expense_product_category")]

    def __str__(self):
        return f"{self.code} - {self.name}"


class HRWorkflowAudit(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="hr_workflow_audits")
    entity = models.CharField(max_length=80)
    record_id = models.PositiveBigIntegerField()
    action = models.CharField(max_length=60)
    previous_status = models.CharField(max_length=40, blank=True)
    new_status = models.CharField(max_length=40, blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="hr_workflow_audits")
    occurred_at = models.DateTimeField(default=timezone.now)
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-occurred_at"]
        indexes = [models.Index(fields=["company", "entity", "record_id"], name="hr_audit_record_idx")]

    def __str__(self):
        return f"{self.entity}#{self.record_id} - {self.action}"
