from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from core.forms import StyledModelForm
from core.models import Company, Employee
from modules.hr.access import scope_hr_queryset
from modules.hr.models import (
    EmploymentContract,
    HRYear,
    PayrollPeriod,
    PayrollPeriodLine,
    Payslip,
    SalaryComponent,
)
from modules.organization.context import access_scope
from modules.organization.models import Branch

from .bank_transfer import BANK_CHOICES
from .models import (
    EmployeeIndonesiaTaxProfile,
    PTKPChangeStatus,
    PayrollBankTransferSourceAccount,
    PesangonPayslip,
    PesangonSettingLine,
    PesangonTerminationFactor,
    PesangonUpmkSetting,
    PreviousEmployerTaxInput,
    TaxDocument,
    TaxFacility,
    TaxKPP,
    TaxObjectCode,
    TaxPTKP,
    TaxTERRate,
    TaxSPTType,
    UpmkSettingLine,
)
from .spt import SPT_TYPE_A1_CODE


MAX_TAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
ALLOWED_TAX_ATTACHMENT_TYPES = {"application/pdf", "image/png", "image/jpeg"}
MONTH_CHOICES = tuple((month, month) for month in range(1, 13))
CORETAX_REPORT_CHOICES = (
    ("bpmp", "BPMP"),
    ("bpa1", "BPA1"),
    ("bpa2", "BPA2"),
    ("bp21", "BP21"),
    ("bp26", "BP26"),
)
CORETAX_FORMAT_CHOICES = (("xlsx", "Excel"), ("xml", "XML"))
BPJS_REPORT_CHOICES = (
    ("ketenagakerjaan", "BPJS Ketenagakerjaan"),
    ("kesehatan", "BPJS Kesehatan"),
)


class SPTGenerationForm(forms.Form):
    spt_type = forms.ModelChoiceField(queryset=TaxSPTType.objects.none())
    company = forms.ModelChoiceField(queryset=Company.objects.none())
    tax_year = forms.IntegerField(min_value=2000, max_value=2200)
    period_month = forms.TypedChoiceField(choices=MONTH_CHOICES, coerce=int)
    employees = forms.ModelMultipleChoiceField(
        queryset=Employee.objects.none(),
        help_text="Select at most 500 employees with finalized payroll and annual tax.",
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["spt_type"].queryset = TaxSPTType.objects.filter(
            code=SPT_TYPE_A1_CODE,
            active=True,
        )
        company_ids = access_scope(user)[0]
        self.fields["company"].queryset = Company.objects.filter(
            pk__in=company_ids,
            active=True,
        ).order_by("name", "pk")
        company_id = self.data.get("company") if self.is_bound else self.initial.get("company")
        tax_year = self.data.get("tax_year") if self.is_bound else self.initial.get("tax_year")
        period_month = self.data.get("period_month") if self.is_bound else self.initial.get("period_month")
        employee_queryset = scope_hr_queryset(
            user,
            "indonesia-generated-spt",
            Employee.objects.select_related("company"),
        )
        valid_period = all(
            value and str(value).isdecimal()
            for value in (company_id, tax_year, period_month)
        )
        if valid_period:
            eligible_employee_ids = Payslip.objects.filter(
                company_id=int(company_id),
                employee_id__isnull=False,
                period_end__year=int(tax_year),
                period_end__month=int(period_month),
                status__in=(
                    Payslip.Status.FINALIZED,
                    Payslip.Status.DISBURSED,
                    Payslip.Status.CONFIRMED,
                    Payslip.Status.PAID,
                ),
            ).values("employee_id")
            employee_queryset = employee_queryset.filter(
                company_id=int(company_id),
                pk__in=eligible_employee_ids,
            )
        else:
            employee_queryset = employee_queryset.none()
        self.fields["employees"].queryset = employee_queryset.order_by("name", "pk")

    def clean_employees(self):
        employees = self.cleaned_data["employees"]
        if employees.count() > 500:
            raise ValidationError("Select at most 500 employees per SPT generation batch.")
        return employees

    def clean(self):
        cleaned = super().clean()
        company = cleaned.get("company")
        employees = cleaned.get("employees")
        if company and employees and employees.exclude(company=company).exists():
            raise ValidationError("Every selected employee must belong to the selected company.")
        return cleaned


class PesangonMassCalculationForm(forms.Form):
    company = forms.ModelChoiceField(queryset=Company.objects.none())
    employees = forms.ModelMultipleChoiceField(
        queryset=Employee.objects.none(),
        help_text="Select at most 500 employees. Each employee needs an ended contract and Pesangon package.",
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        company_ids = access_scope(user)[0]
        self.fields["company"].queryset = Company.objects.filter(
            pk__in=company_ids,
            active=True,
        ).order_by("name", "pk")
        company_id = self.data.get("company") if self.is_bound else self.initial.get("company")
        employee_queryset = scope_hr_queryset(
            user,
            "indonesia-pesangon-payslips",
            Employee.objects.select_related("company"),
        )
        if company_id and str(company_id).isdecimal():
            employee_queryset = employee_queryset.filter(company_id=int(company_id))
        else:
            employee_queryset = employee_queryset.none()
        self.fields["employees"].queryset = employee_queryset.order_by("name", "pk")

    def clean_employees(self):
        employees = self.cleaned_data["employees"]
        if employees.count() > 500:
            raise ValidationError("Select at most 500 employees per mass calculation.")
        return employees

    def clean(self):
        cleaned = super().clean()
        company = cleaned.get("company")
        employees = cleaned.get("employees")
        if company and employees and employees.exclude(company=company).exists():
            raise ValidationError("Every selected employee must belong to the selected company.")
        return cleaned


class CoretaxExportForm(forms.Form):
    report_type = forms.ChoiceField(choices=CORETAX_REPORT_CHOICES, disabled=True)
    export_format = forms.ChoiceField(choices=CORETAX_FORMAT_CHOICES, initial="xlsx")
    company = forms.ModelChoiceField(queryset=Company.objects.none())
    period = forms.ModelChoiceField(
        label="Tax Year (Payslip Period)",
        queryset=PayrollPeriod.objects.none(),
    )
    month_line = forms.ModelChoiceField(
        label="Tax Month (Payslip Period)",
        queryset=PayrollPeriodLine.objects.none(),
    )
    withholding_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    id_tku_source = forms.ChoiceField(
        label="Use ID TKU From",
        choices=(("company", "Company"), ("branch", "Branch")),
        initial="company",
    )
    branch = forms.ModelChoiceField(queryset=Branch.objects.none(), required=False)
    employees = forms.ModelMultipleChoiceField(
        queryset=Employee.objects.none(),
        required=False,
        help_text="Optional. Leave empty only when the company has at most 500 employees.",
    )
    signer = forms.ModelChoiceField(queryset=Employee.objects.none(), required=False)
    for_pesangon = forms.BooleanField(label="BP21 Pesangon", required=False)

    def __init__(self, *args, user, report_type, **kwargs):
        initial = kwargs.setdefault("initial", {})
        initial["report_type"] = report_type
        super().__init__(*args, **kwargs)
        self.user = user
        self.report_type = report_type
        company_ids, branch_ids = access_scope(user)[:2]
        self.fields["company"].queryset = Company.objects.filter(
            pk__in=company_ids,
            active=True,
        ).order_by("name", "pk")
        company_id = self.data.get("company") if self.is_bound else initial.get("company")
        period_id = self.data.get("period") if self.is_bound else initial.get("period")
        self.fields["branch"].queryset = Branch.objects.filter(
            pk__in=branch_ids,
            active=True,
        ).order_by("company__name", "sequence", "name", "pk")
        employee_queryset = scope_hr_queryset(
            user,
            "indonesia-payslip-tax-snapshots",
            Employee.objects.select_related("company"),
        )
        if company_id and str(company_id).isdecimal():
            company_id = int(company_id)
            self.fields["period"].queryset = PayrollPeriod.objects.filter(
                company_id=company_id,
            ).order_by("-date_start", "-pk")
            self.fields["branch"].queryset = self.fields["branch"].queryset.filter(
                company_id=company_id,
            )
            employee_queryset = employee_queryset.filter(company_id=company_id)
        else:
            self.fields["period"].queryset = PayrollPeriod.objects.none()
            self.fields["branch"].queryset = Branch.objects.none()
            employee_queryset = employee_queryset.none()
        self.fields["employees"].queryset = employee_queryset.order_by("name", "pk")
        self.fields["signer"].queryset = employee_queryset.order_by("name", "pk")
        if period_id and str(period_id).isdecimal():
            self.fields["month_line"].queryset = PayrollPeriodLine.objects.filter(
                period_id=int(period_id),
            ).order_by("year", "month", "pk")
        else:
            self.fields["month_line"].queryset = PayrollPeriodLine.objects.none()
        if report_type != "bp21":
            self.fields["for_pesangon"].widget = forms.HiddenInput()

    def clean_employees(self):
        employees = self.cleaned_data["employees"]
        if employees.count() > 500:
            raise ValidationError("Select at most 500 employees per Coretax export.")
        return employees

    def clean(self):
        cleaned = super().clean()
        company = cleaned.get("company")
        period = cleaned.get("period")
        month_line = cleaned.get("month_line")
        branch = cleaned.get("branch")
        employees = cleaned.get("employees")
        signer = cleaned.get("signer")
        if company and period and period.company_id != company.pk:
            self.add_error("period", "Payslip Period must belong to the selected company.")
        if period and month_line and month_line.period_id != period.pk:
            self.add_error("month_line", "Tax Month must belong to the selected Payslip Period.")
        if company and branch and branch.company_id != company.pk:
            self.add_error("branch", "Branch must belong to the selected company.")
        if cleaned.get("id_tku_source") == "branch" and branch is None:
            self.add_error("branch", "Select a Branch when ID TKU Source is Branch.")
        if company and employees and employees.exclude(company=company).exists():
            self.add_error("employees", "Every selected employee must belong to the company.")
        if company and signer and signer.company_id != company.pk:
            self.add_error("signer", "Signer must belong to the selected company.")
        return cleaned


class BpjsReportForm(forms.Form):
    report_type = forms.ChoiceField(choices=BPJS_REPORT_CHOICES, disabled=True)
    company = forms.ModelChoiceField(queryset=Company.objects.none())
    period = forms.ModelChoiceField(
        label="Tahun Payslip Period",
        queryset=PayrollPeriod.objects.none(),
    )
    month_line = forms.ModelChoiceField(
        label="Bulan Payslip Period",
        queryset=PayrollPeriodLine.objects.none(),
    )
    employees = forms.ModelMultipleChoiceField(
        queryset=Employee.objects.none(),
        help_text="Select at most 500 employees with generated payslips in this period.",
    )

    def __init__(self, *args, user, report_type, **kwargs):
        initial = kwargs.setdefault("initial", {})
        initial["report_type"] = report_type
        super().__init__(*args, **kwargs)
        self.report_type = report_type
        company_ids = access_scope(user)[0]
        self.fields["company"].queryset = Company.objects.filter(
            pk__in=company_ids,
            active=True,
        ).order_by("name", "pk")
        company_id = self.data.get("company") if self.is_bound else initial.get("company")
        period_id = self.data.get("period") if self.is_bound else initial.get("period")
        month_line_id = self.data.get("month_line") if self.is_bound else initial.get("month_line")
        employee_queryset = scope_hr_queryset(
            user,
            "payslips",
            Employee.objects.select_related("company"),
        )
        if company_id and str(company_id).isdecimal():
            company_id = int(company_id)
            self.fields["period"].queryset = PayrollPeriod.objects.filter(
                company_id=company_id,
            ).order_by("-date_start", "-pk")
            employee_queryset = employee_queryset.filter(company_id=company_id)
        else:
            self.fields["period"].queryset = PayrollPeriod.objects.none()
            employee_queryset = employee_queryset.none()
        if period_id and str(period_id).isdecimal():
            period_id = int(period_id)
            self.fields["month_line"].queryset = PayrollPeriodLine.objects.filter(
                period_id=period_id,
            ).order_by("year", "month", "pk")
        else:
            self.fields["month_line"].queryset = PayrollPeriodLine.objects.none()
        if month_line_id and str(month_line_id).isdecimal():
            month_values = PayrollPeriodLine.objects.filter(
                pk=int(month_line_id),
                period_id=period_id,
            ).values("year", "month").first()
            if month_values:
                eligible_ids = Payslip.objects.filter(
                    company_id=company_id,
                    period_id=period_id,
                    period_end__year=month_values["year"],
                    period_end__month=month_values["month"],
                ).exclude(status=Payslip.Status.CANCELLED).values("employee_id")
                employee_queryset = employee_queryset.filter(pk__in=eligible_ids)
            else:
                employee_queryset = employee_queryset.none()
        else:
            employee_queryset = employee_queryset.none()
        self.fields["employees"].queryset = employee_queryset.order_by("name", "pk").distinct()

    def clean_employees(self):
        employees = self.cleaned_data["employees"]
        if employees.count() > 500:
            raise ValidationError("Select at most 500 employees per BPJS report.")
        return employees

    def clean(self):
        cleaned = super().clean()
        company = cleaned.get("company")
        period = cleaned.get("period")
        month_line = cleaned.get("month_line")
        employees = cleaned.get("employees")
        if company and period and period.company_id != company.pk:
            self.add_error("period", "Payslip Period must belong to the selected company.")
        if period and month_line and month_line.period_id != period.pk:
            self.add_error("month_line", "Report Month must belong to the Payslip Period.")
        if company and employees and employees.exclude(company=company).exists():
            self.add_error("employees", "Every selected employee must belong to the company.")
        return cleaned


class PayrollBankTransferForm(forms.Form):
    bank_key = forms.ChoiceField(label="Bank", choices=BANK_CHOICES)
    company = forms.ModelChoiceField(queryset=Company.objects.none())
    period = forms.ModelChoiceField(
        label="Tahun Payslip Period",
        queryset=PayrollPeriod.objects.none(),
    )
    month_line = forms.ModelChoiceField(
        label="Bulan Payslip Period",
        queryset=PayrollPeriodLine.objects.none(),
    )
    transfer_date = forms.DateField(
        label="Transaction Date",
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    source_bank_account = forms.ModelChoiceField(
        label="Debit Account Number",
        queryset=PayrollBankTransferSourceAccount.objects.none(),
        required=False,
    )
    employees = forms.ModelMultipleChoiceField(
        queryset=Employee.objects.none(),
        help_text="Select at most 500 employees with finalized payslips in this period.",
    )
    bni_file_name = forms.CharField(max_length=120, required=False)
    remark = forms.CharField(max_length=255, required=False)

    def __init__(self, *args, user, **kwargs):
        initial = kwargs.setdefault("initial", {})
        super().__init__(*args, **kwargs)
        company_ids = access_scope(user)[0]
        self.fields["company"].queryset = Company.objects.filter(
            pk__in=company_ids,
            active=True,
        ).order_by("name", "pk")
        company_id = self.data.get("company") if self.is_bound else initial.get("company")
        period_id = self.data.get("period") if self.is_bound else initial.get("period")
        month_line_id = self.data.get("month_line") if self.is_bound else initial.get("month_line")
        bank_key = self.data.get("bank_key") if self.is_bound else initial.get("bank_key")
        employee_queryset = scope_hr_queryset(
            user,
            "payslips",
            Employee.objects.select_related("company"),
        )
        if company_id and str(company_id).isdecimal():
            company_id = int(company_id)
            self.fields["period"].queryset = PayrollPeriod.objects.filter(
                company_id=company_id,
            ).order_by("-date_start", "-pk")
            employee_queryset = employee_queryset.filter(company_id=company_id)
            source_accounts = PayrollBankTransferSourceAccount.objects.filter(
                company_id=company_id,
                active=True,
            )
            if bank_key in dict(BANK_CHOICES):
                source_accounts = source_accounts.filter(bank_key=bank_key)
            self.fields["source_bank_account"].queryset = source_accounts.order_by(
                "bank_name", "account_number", "pk"
            )
        else:
            self.fields["period"].queryset = PayrollPeriod.objects.none()
            employee_queryset = employee_queryset.none()
        if period_id and str(period_id).isdecimal():
            period_id = int(period_id)
            self.fields["month_line"].queryset = PayrollPeriodLine.objects.filter(
                period_id=period_id,
            ).order_by("year", "month", "pk")
        else:
            self.fields["month_line"].queryset = PayrollPeriodLine.objects.none()
        if month_line_id and str(month_line_id).isdecimal():
            month_values = PayrollPeriodLine.objects.filter(
                pk=int(month_line_id),
                period_id=period_id,
            ).values("year", "month").first()
            if month_values:
                eligible_ids = Payslip.objects.filter(
                    company_id=company_id,
                    period_id=period_id,
                    period_end__year=month_values["year"],
                    period_end__month=month_values["month"],
                    status=Payslip.Status.FINALIZED,
                ).values("employee_id")
                employee_queryset = employee_queryset.filter(pk__in=eligible_ids)
                if bank_key == "cimb_niaga":
                    employee_queryset = employee_queryset.filter(
                        Q(bank_accounts__bank_name__icontains="CIMB")
                        | Q(bank_accounts__bic__icontains="BNIAIDJA")
                    )
            else:
                employee_queryset = employee_queryset.none()
        else:
            employee_queryset = employee_queryset.none()
        self.fields["employees"].queryset = employee_queryset.order_by("name", "pk").distinct()

    def clean_employees(self):
        employees = self.cleaned_data["employees"]
        if employees.count() > 500:
            raise ValidationError("Select at most 500 employees per bank transfer export.")
        return employees

    def clean(self):
        cleaned = super().clean()
        bank_key = cleaned.get("bank_key")
        company = cleaned.get("company")
        period = cleaned.get("period")
        month_line = cleaned.get("month_line")
        source = cleaned.get("source_bank_account")
        employees = cleaned.get("employees")
        if company and period and period.company_id != company.pk:
            self.add_error("period", "Payslip Period must belong to the selected company.")
        if period and month_line and month_line.period_id != period.pk:
            self.add_error("month_line", "Transfer Month must belong to the Payslip Period.")
        if company and source and source.company_id != company.pk:
            self.add_error("source_bank_account", "Debit Account Number must belong to the company.")
        if source and bank_key and source.bank_key != bank_key:
            self.add_error("source_bank_account", "Debit Account Number must match the selected bank.")
        if bank_key in {"bni", "mandiri"}:
            if cleaned.get("transfer_date") is None:
                self.add_error("transfer_date", "Transaction Date is required for this bank.")
            if source is None:
                self.add_error("source_bank_account", "Debit Account Number is required for this bank.")
        if company and employees and employees.exclude(company=company).exists():
            self.add_error("employees", "Every selected employee must belong to the company.")
        return cleaned


class EmployeeIndonesiaTaxProfileForm(StyledModelForm):
    class Meta:
        model = EmployeeIndonesiaTaxProfile
        fields = [
            "employee",
            "is_expatriate",
            "have_npwp",
            "npwp_no",
            "employee_tax_category",
            "employee_tax_status",
            "tax_calculation_method",
            "ptkp",
            "tax_object_code",
            "tax_facility",
            "tax_document",
            "kpp",
            "has_multiple_employers",
            "bpjs_tk_no",
            "bpjs_tk_date",
            "bpjs_kesehatan_no",
            "bpjs_kesehatan_date",
            "nip_pns",
            "rank_group",
        ]
        widgets = {
            "bpjs_tk_date": forms.DateInput(attrs={"type": "date"}),
            "bpjs_kesehatan_date": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["ptkp"].queryset = TaxPTKP.objects.filter(active=True).order_by("name")
        self.fields["tax_object_code"].queryset = TaxObjectCode.objects.filter(active=True).order_by(
            "tax_object_code"
        )
        self.fields["tax_facility"].queryset = TaxFacility.objects.filter(active=True).order_by("name")
        self.fields["tax_document"].queryset = TaxDocument.objects.filter(active=True).order_by("name")
        employee = self.instance.employee if self.instance.pk else None
        company_id = employee.company_id if employee is not None else None
        if not company_id:
            raw_employee_id = self.data.get(self.add_prefix("employee")) if self.is_bound else None
            if raw_employee_id and str(raw_employee_id).isdecimal():
                company_id = Employee.objects.filter(pk=int(raw_employee_id)).values_list(
                    "company_id", flat=True
                ).first()
        kpp_queryset = TaxKPP.objects.filter(active=True)
        if company_id:
            kpp_queryset = kpp_queryset.filter(company_id=company_id)
        else:
            kpp_queryset = kpp_queryset.none()
        self.fields["kpp"].queryset = kpp_queryset.order_by("name")


class PTKPChangeStatusForm(StyledModelForm):
    current_ptkp = forms.ModelChoiceField(
        queryset=TaxPTKP.objects.none(),
        required=False,
        disabled=True,
        label="PTKP Status",
    )

    class Meta:
        model = PTKPChangeStatus
        fields = ["hr_year", "employee", "new_ptkp"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        next_year = timezone.localdate().year + 1
        self.fields["hr_year"].queryset = HRYear.objects.filter(
            active=True,
            date_start__year=next_year,
        ).order_by("company__name", "date_start", "pk")
        self.fields["employee"].queryset = Employee.objects.filter(
            status=Employee.Status.ACTIVE,
            indonesia_tax_profile__isnull=False,
        ).order_by("name", "pk")
        self.fields["current_ptkp"].queryset = TaxPTKP.objects.order_by("name")
        self.fields["new_ptkp"].queryset = TaxPTKP.objects.filter(active=True).order_by("name")
        self.order_fields(["hr_year", "employee", "current_ptkp", "new_ptkp"])

        employee_id = self.instance.employee_id if self.instance.pk else None
        if self.instance.pk:
            self.fields["current_ptkp"].initial = self.instance.current_ptkp_id
            self.fields["hr_year"].queryset = self.fields["hr_year"].queryset.filter(
                company_id=self.instance.employee.company_id
            )
        elif self.is_bound:
            raw_employee_id = self.data.get(self.add_prefix("employee"))
            employee_id = int(raw_employee_id) if raw_employee_id and str(raw_employee_id).isdecimal() else None
        else:
            initial_employee = self.initial.get("employee")
            employee_id = getattr(initial_employee, "pk", initial_employee)
        if employee_id and not self.instance.pk:
            profile = EmployeeIndonesiaTaxProfile.objects.select_related("employee").filter(
                employee_id=employee_id
            ).only(
                "ptkp_id",
                "employee__company_id",
            ).first()
            if profile:
                self.fields["current_ptkp"].initial = profile.ptkp_id
                self.fields["hr_year"].queryset = self.fields["hr_year"].queryset.filter(
                    company_id=profile.employee.company_id
                )

    def clean(self):
        cleaned = super().clean()
        employee = cleaned.get("employee")
        hr_year = cleaned.get("hr_year")
        if employee and hr_year and employee.company_id != hr_year.company_id:
            self.add_error("hr_year", "HR Year must belong to the employee company.")
        if hr_year and hr_year.date_start.year != timezone.localdate().year + 1:
            self.add_error("hr_year", f"HR Year must start in {timezone.localdate().year + 1}.")
        if employee and not EmployeeIndonesiaTaxProfile.objects.filter(employee=employee).exists():
            self.add_error("employee", "Configure Indonesia Tax Information for this employee first.")
        return cleaned


class TaxTERRateForm(StyledModelForm):
    class Meta:
        model = TaxTERRate
        fields = [
            "category",
            "ptkps",
            "bruto_income_from",
            "bruto_income_to",
            "ter_rate",
            "active",
        ]

    def clean(self):
        cleaned = super().clean()
        category = cleaned.get("category")
        ptkps = cleaned.get("ptkps")
        lower = cleaned.get("bruto_income_from")
        upper = cleaned.get("bruto_income_to")
        if not ptkps:
            self.add_error("ptkps", "Select at least one PTKP.")
            return cleaned
        if category is None or lower is None:
            return cleaned
        overlap = TaxTERRate.objects.filter(
            category=category,
            active=True,
            ptkps__in=ptkps,
        ).exclude(pk=self.instance.pk)
        if upper is None:
            overlap = overlap.filter(Q(bruto_income_to__isnull=True) | Q(bruto_income_to__gt=lower))
        else:
            overlap = overlap.filter(
                Q(bruto_income_to__isnull=True) | Q(bruto_income_to__gt=lower),
                bruto_income_from__lt=upper,
            )
        if overlap.exists():
            raise ValidationError("TER range overlaps an active range for the same Category and PTKP.")
        return cleaned


class PreviousEmployerTaxInputForm(StyledModelForm):
    attachment = forms.FileField(
        required=False,
        help_text="PDF, PNG, or JPEG; maximum 10 MB.",
    )

    class Meta:
        model = PreviousEmployerTaxInput
        fields = [
            "employee", "company", "tax_year", "previous_employer_name",
            "previous_employer_npwp", "tax_certificate_no", "tax_certificate_date",
            "previous_net_income", "previous_tax_withheld", "notes",
        ]
        widgets = {"tax_certificate_date": forms.DateInput(attrs={"type": "date"})}

    def clean_attachment(self):
        attachment = self.cleaned_data.get("attachment")
        if not attachment:
            return attachment
        if attachment.size > MAX_TAX_ATTACHMENT_BYTES:
            raise ValidationError("Attachment cannot exceed 10 MB.")
        if (attachment.content_type or "").lower() not in ALLOWED_TAX_ATTACHMENT_TYPES:
            raise ValidationError("Attachment must be a PDF, PNG, or JPEG file.")
        return attachment

    def save(self, commit=True):
        instance = super().save(commit=False)
        attachment = self.cleaned_data.get("attachment")
        if attachment:
            content = attachment.read(MAX_TAX_ATTACHMENT_BYTES + 1)
            if len(content) > MAX_TAX_ATTACHMENT_BYTES:
                raise ValidationError("Attachment cannot exceed 10 MB.")
            instance.attachment_name = attachment.name[:255]
            instance.attachment_content_type = attachment.content_type or "application/octet-stream"
            instance.attachment_content = content
        if commit:
            instance.save()
            self.save_m2m()
        return instance


class PesangonMultiplierLineFormBase(StyledModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        setting_id = self.instance.setting_id if self.instance.pk else None
        raw_setting_id = self.data.get(self.add_prefix("setting")) if self.is_bound else None
        if raw_setting_id and str(raw_setting_id).isdecimal():
            setting_id = int(raw_setting_id)
        company_id = None
        if setting_id:
            company_id = PesangonUpmkSetting.objects.filter(pk=setting_id).values_list(
                "company_id", flat=True
            ).first()
        components = SalaryComponent.objects.filter(active=True)
        self.fields["salary_components"].queryset = (
            components.filter(company_id=company_id).order_by("sequence", "code", "pk")
            if company_id else components.none()
        )

    def clean(self):
        cleaned = super().clean()
        setting = cleaned.get("setting")
        components = cleaned.get("salary_components")
        if setting and components and components.exclude(company_id=setting.company_id).exists():
            self.add_error(
                "salary_components",
                "Every salary component must belong to the setting company.",
            )
        return cleaned


class PesangonSettingLineForm(PesangonMultiplierLineFormBase):
    class Meta:
        model = PesangonSettingLine
        fields = ["setting", "years_of_service", "value", "sequence", "salary_components"]


class UpmkSettingLineForm(PesangonMultiplierLineFormBase):
    class Meta:
        model = UpmkSettingLine
        fields = ["setting", "years_of_service", "value", "sequence", "salary_components"]


class PesangonPayslipForm(StyledModelForm):
    class Meta:
        model = PesangonPayslip
        fields = [
            "company", "employee", "contract", "period", "termination_date",
            "termination_reason", "document_multiplier", "document_upmk_multiplier",
            "override_service_years", "override_wage_base", "uph_manual_component",
            "override_reason", "notes",
        ]
        widgets = {"termination_date": forms.DateInput(attrs={"type": "date"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        company_id = self.instance.company_id if self.instance.pk else None
        employee_id = self.instance.employee_id if self.instance.pk else None
        if self.is_bound:
            raw_company_id = self.data.get(self.add_prefix("company"))
            raw_employee_id = self.data.get(self.add_prefix("employee"))
            company_id = int(raw_company_id) if raw_company_id and str(raw_company_id).isdecimal() else None
            employee_id = int(raw_employee_id) if raw_employee_id and str(raw_employee_id).isdecimal() else None
        contracts = EmploymentContract.objects.filter(pesangon_package__active=True)
        if company_id:
            contracts = contracts.filter(company_id=company_id)
        else:
            contracts = contracts.none()
        if employee_id:
            contracts = contracts.filter(employee_id=employee_id)
        else:
            contracts = contracts.none()
        self.fields["contract"].queryset = contracts.select_related(
            "employee", "pesangon_package"
        ).order_by("-start_date", "-pk")
        self.fields["period"].queryset = (
            PayrollPeriod.objects.filter(company_id=company_id).order_by("-date_start", "-pk")
            if company_id else PayrollPeriod.objects.none()
        )

    def clean(self):
        cleaned = super().clean()
        company = cleaned.get("company")
        employee = cleaned.get("employee")
        contract = cleaned.get("contract")
        period = cleaned.get("period")
        if company and employee and employee.company_id != company.pk:
            self.add_error("employee", "Employee must belong to the selected company.")
        if contract and employee and contract.employee_id != employee.pk:
            self.add_error("contract", "Contract must belong to the selected employee.")
        if contract and company and contract.company_id != company.pk:
            self.add_error("contract", "Contract must belong to the selected company.")
        if period and company and period.company_id != company.pk:
            self.add_error("period", "Payslip Period must belong to the selected company.")
        reason = cleaned.get("termination_reason")
        if company and reason:
            factor = PesangonTerminationFactor.objects.filter(
                company=company,
                reason=reason,
                active=True,
            ).values_list("factor", flat=True).first()
            self.instance.termination_factor = factor or 1
        return cleaned
