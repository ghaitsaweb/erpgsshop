from decimal import Decimal, ROUND_HALF_UP
from datetime import timedelta
import re
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.utils import timezone

from core.models import Company, Employee, TimeStampedModel


def current_year():
    return timezone.localdate().year


class ApprovalStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    SUBMITTED = "submitted", "Submitted"
    APPROVED = "approved", "Approved"
    REJECTED = "rejected", "Rejected"
    CANCELLED = "cancelled", "Cancelled"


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

    def save(self, *args, **kwargs):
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
    number = models.CharField(max_length=40, unique=True)
    period_start = models.DateField()
    period_end = models.DateField()
    basic_salary = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    allowances = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    deductions = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    net_salary = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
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
        super().save(*args, **kwargs)

    def __str__(self):
        return self.number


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

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.name} · {self.job_title}"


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
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    planned_headcount = models.PositiveIntegerField(default=1)
    description = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_job_position_code_per_company")]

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
        OPEN = "open", "Open"
        PROCESSING = "processing", "Processing"
        CLOSED = "closed", "Closed"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="payroll_periods")
    name = models.CharField(max_length=100)
    date_start = models.DateField()
    date_end = models.DateField()
    cutoff_date = models.DateField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OPEN)

    class Meta:
        ordering = ["-date_start"]
        constraints = [models.UniqueConstraint(fields=["company", "name"], name="unique_payroll_period_name_per_company")]

    def __str__(self):
        return self.name


class SalaryComponent(TimeStampedModel):
    class ComponentType(models.TextChoices):
        EARNING = "earning", "Earning"
        DEDUCTION = "deduction", "Deduction"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="salary_components")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=100)
    component_type = models.CharField(max_length=16, choices=ComponentType.choices)
    default_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    taxable = models.BooleanField(default=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["component_type", "name"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_salary_component_code_per_company")]

    def __str__(self):
        return f"{self.code} - {self.name}"


class TravelRequest(TimeStampedModel):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="travel_requests")
    number = models.CharField(max_length=40, unique=True)
    destination = models.CharField(max_length=160)
    date_start = models.DateField()
    date_end = models.DateField()
    purpose = models.TextField()
    estimated_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    status = models.CharField(max_length=16, choices=ApprovalStatus.choices, default=ApprovalStatus.DRAFT)
    approver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="travel_approvals")

    class Meta:
        ordering = ["-date_start"]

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
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="cash_advances")
    number = models.CharField(max_length=40, unique=True)
    request_date = models.DateField(default=timezone.localdate)
    amount = models.DecimalField(max_digits=18, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    purpose = models.TextField()
    settlement_due_date = models.DateField(blank=True, null=True)
    status = models.CharField(max_length=16, choices=ApprovalStatus.choices, default=ApprovalStatus.DRAFT)
    approver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="cash_advance_approvals")

    class Meta:
        ordering = ["-request_date"]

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
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "name"], name="unique_loan_policy_name_per_company")]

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
        PREVIEWING = "previewing", "Building Preview"
        PREVIEWED = "previewed", "Previewed"
        GENERATING = "generating", "Generating Payslips"
        GENERATED = "generated", "Payslips Generated"
        FAILED = "failed", "Processing Failed"
        POSTED = "posted", "Posted"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="payroll_runs")
    period = models.ForeignKey(PayrollPeriod, on_delete=models.PROTECT, related_name="payroll_runs")
    number = models.CharField(max_length=40, unique=True)
    employee_count = models.PositiveIntegerField(default=0)
    gross_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    deduction_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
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

    def __str__(self):
        return self.number


class PayrollRunChecklistItem(TimeStampedModel):
    class State(models.TextChoices):
        PASSED = "passed", "Passed"
        FAILED = "failed", "Failed"

    run = models.ForeignKey(PayrollRun, on_delete=models.PROTECT, related_name="checklist_items")
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=120)
    severity = models.CharField(max_length=12, choices=[("blocking", "Blocking"), ("info", "Info")])
    state = models.CharField(max_length=8, choices=State.choices)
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
    started_at = models.DateTimeField(blank=True, null=True)
    stopped_at = models.DateTimeField(blank=True, null=True)
    last_latitude = models.DecimalField(max_digits=10, decimal_places=7, blank=True, null=True)
    last_longitude = models.DecimalField(max_digits=10, decimal_places=7, blank=True, null=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.employee} - {self.get_status_display()}"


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
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="payroll_variables")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    value = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    effective_date = models.DateField(default=timezone.localdate)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["code", "-effective_date"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code", "effective_date"], name="unique_payroll_variable_effective_date")
        ]

    def __str__(self):
        return f"{self.code} - {self.name}"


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

    def __str__(self):
        return f"{self.code} - {self.name}"


class PayrollReportTemplate(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="payroll_report_templates")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    columns = models.TextField(help_text="Comma-separated payroll report columns.")
    file_format = models.CharField(max_length=12, default="xlsx")
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_payroll_report_template_code_per_company")
        ]

    def __str__(self):
        return f"{self.code} - {self.name}"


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
    number = models.CharField(max_length=40, unique=True)
    request_date = models.DateField(default=timezone.localdate)
    amount = models.DecimalField(max_digits=18, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    term_months = models.PositiveIntegerField(default=12, validators=[MinValueValidator(1)])
    interest_rate = models.DecimalField(max_digits=6, decimal_places=3, default=0)
    purpose = models.TextField(blank=True)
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
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.SCHEDULED)

    class Meta:
        ordering = ["loan", "sequence"]
        constraints = [models.UniqueConstraint(fields=["loan", "sequence"], name="unique_loan_installment_sequence")]

    @property
    def amount(self):
        return self.principal + self.interest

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
    reference = models.CharField(max_length=80, unique=True)
    disbursement_date = models.DateField(default=timezone.localdate)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    bank_file_url = models.URLField(blank=True)
    preparation_cursor = models.PositiveBigIntegerField(default=0, editable=False)
    prepared_count = models.PositiveIntegerField(default=0, editable=False)
    prepared_at = models.DateTimeField(blank=True, null=True, editable=False)
    payment_reference = models.CharField(max_length=160, blank=True, editable=False)
    payment_event = models.OneToOneField(
        "PayrollAccountingEvent", on_delete=models.PROTECT, blank=True, null=True,
        related_name="disbursement", editable=False,
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    response_message = models.TextField(blank=True)

    class Meta:
        ordering = ["-disbursement_date"]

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
