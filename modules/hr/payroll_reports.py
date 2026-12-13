from collections import defaultdict
from io import BytesIO

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Sum
from django.http import HttpResponse
from django.shortcuts import render
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

from core.models import Company, Employee
from core.pivots import rows_xlsx_response
from modules.organization.context import access_scope

from .access import FULL_HR_GROUPS, PAYROLL_ADMIN, accessible_employees
from .models import PayrollPeriod, PayrollPeriodLine, PayrollReportTemplate, Payslip, PayslipLine


MAX_REPORT_PAYSLIPS = 20_000
MAX_REPORT_LINES = 100_000
MAX_REPORT_COMPONENTS = 500


class PayrollReportForm(forms.Form):
    REPORT_TYPES = (("monthly", "Monthly"), ("yearly", "Yearly"))
    COMPONENT_SOURCES = (("all", "All Components"), ("template", "Payroll Report Template"))
    FILE_TYPES = (("xlsx", "XLSX"), ("pdf", "PDF"))
    STATE_CHOICES = (
        (Payslip.Status.GENERATED, "Generated"),
        (Payslip.Status.APPROVED, "Approved"),
        (Payslip.Status.FINALIZED, "Finalized"),
        (Payslip.Status.CANCELLED, "Cancelled"),
        (Payslip.Status.REJECTED, "Rejected"),
        (Payslip.Status.DISBURSED, "Disbursed"),
    )

    company = forms.ModelChoiceField(queryset=Company.objects.none())
    report_type = forms.ChoiceField(choices=REPORT_TYPES, widget=forms.RadioSelect)
    period = forms.ModelChoiceField(queryset=PayrollPeriod.objects.none(), label="Payslip Period Year")
    period_line = forms.ModelChoiceField(
        queryset=PayrollPeriodLine.objects.none(), required=False, label="Month"
    )
    component_source = forms.ChoiceField(choices=COMPONENT_SOURCES, widget=forms.RadioSelect)
    template = forms.ModelChoiceField(queryset=PayrollReportTemplate.objects.none(), required=False)
    states = forms.MultipleChoiceField(
        choices=STATE_CHOICES,
        initial=[Payslip.Status.GENERATED, Payslip.Status.APPROVED, Payslip.Status.FINALIZED, Payslip.Status.DISBURSED],
        widget=forms.CheckboxSelectMultiple,
    )
    employees = forms.ModelMultipleChoiceField(
        queryset=Employee.objects.none(),
        required=False,
        help_text="Optional. The selector shows the first 500 employees in your permitted scope; leave empty for all.",
    )
    file_type = forms.ChoiceField(choices=FILE_TYPES, widget=forms.RadioSelect)

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        company_ids = access_scope(user)[0]
        self.fields["company"].queryset = Company.objects.filter(pk__in=company_ids).order_by("name")
        self.fields["period"].queryset = PayrollPeriod.objects.filter(company_id__in=company_ids).order_by("-date_start")
        self.fields["period_line"].queryset = PayrollPeriodLine.objects.filter(
            period__company_id__in=company_ids
        ).select_related("period").order_by("-year", "-month")
        self.fields["template"].queryset = PayrollReportTemplate.objects.filter(
            company_id__in=company_ids, active=True
        ).order_by("name")
        employee_ids = list(
            accessible_employees(user, entity="payslips").order_by("name", "pk").values_list("pk", flat=True)[:500]
        )
        self.fields["employees"].queryset = Employee.objects.filter(pk__in=employee_ids).order_by("name", "pk")
        for field in self.fields.values():
            if not isinstance(field.widget, (forms.RadioSelect, forms.CheckboxSelectMultiple)):
                field.widget.attrs.setdefault("class", "form-control")

    def clean(self):
        data = super().clean()
        company = data.get("company")
        period = data.get("period")
        period_line = data.get("period_line")
        if company and period and period.company_id != company.pk:
            self.add_error("period", "Payslip Period must belong to the selected company.")
        if data.get("report_type") == "monthly" and not period_line:
            self.add_error("period_line", "Select a month for a Monthly report.")
        elif data.get("report_type") == "yearly":
            data["period_line"] = None
        if period_line and period and period_line.period_id != period.pk:
            self.add_error("period_line", "Month must belong to the selected Payslip Period.")
        template = data.get("template")
        if data.get("component_source") == "template" and not template:
            self.add_error("template", "Select a Payroll Report Template.")
        if template and company and template.company_id != company.pk:
            self.add_error("template", "Template must belong to the selected company.")
        if company and any(employee.company_id != company.pk for employee in data.get("employees", [])):
            self.add_error("employees", "Every employee must belong to the selected company.")
        return data


def _report_rows(data):
    period = data["period"]
    slips = Payslip.objects.filter(
        company=data["company"],
        status__in=data["states"],
        period_start__gte=period.date_start,
        period_end__lte=period.date_end,
    )
    if data["report_type"] == "monthly":
        line = data["period_line"]
        slips = slips.filter(period_start__gte=line.date_start, period_end__lte=line.date_end)
    if data["employees"]:
        slips = slips.filter(employee__in=data["employees"])
    slip_count = slips.order_by().count()
    if slip_count > MAX_REPORT_PAYSLIPS:
        raise ValidationError(f"Payroll Report is limited to {MAX_REPORT_PAYSLIPS:,} payslips per export.")
    slip_rows = list(
        slips.order_by("employee__name", "period_start", "pk").values(
            "pk", "employee__employee_id", "employee__name", "period_start", "period_end",
            "currency", "basic_salary", "allowances", "deductions", "employer_contributions", "net_salary", "status",
        )
    )
    slip_ids = [row["pk"] for row in slip_rows]
    component_ids = None
    if data["component_source"] == "template":
        component_ids = list(
            data["template"].salary_components.order_by().values_list("pk", flat=True)[:MAX_REPORT_COMPONENTS + 1]
        )
        if len(component_ids) > MAX_REPORT_COMPONENTS:
            raise ValidationError(
                f"Payroll Report Template is limited to {MAX_REPORT_COMPONENTS} salary components."
            )
    component_query = PayslipLine.objects.filter(payslip_id__in=slip_ids)
    if component_ids is not None:
        component_query = component_query.filter(salary_component_id__in=component_ids)
    line_count = component_query.order_by().count()
    if line_count > MAX_REPORT_LINES:
        raise ValidationError(f"Payroll Report is limited to {MAX_REPORT_LINES:,} component lines per export.")
    components = list(
        component_query.order_by("component_code", "name")
        .values_list("component_code", "name").distinct()[:MAX_REPORT_COMPONENTS + 1]
    )
    if len(components) > MAX_REPORT_COMPONENTS:
        raise ValidationError(f"Payroll Report is limited to {MAX_REPORT_COMPONENTS} distinct components.")
    component_codes = [code for code, _name in components]
    amounts = defaultdict(dict)
    for row in component_query.order_by().values("payslip_id", "component_code").annotate(total=Sum("amount")).iterator(2000):
        amounts[row["payslip_id"]][row["component_code"]] = row["total"]
    headers = [
        "Employee ID", "Employee", "Period Start", "Period End", "Status", "Currency",
        *[f"{code} · {name}" for code, name in components],
        "Basic Salary", "Allowances", "Deductions", "Employer Contributions", "Net Pay",
    ]
    rows = [headers]
    for slip in slip_rows:
        rows.append([
            slip["employee__employee_id"], slip["employee__name"], slip["period_start"], slip["period_end"],
            slip["status"], slip["currency"],
            *[amounts[slip["pk"]].get(code, 0) for code in component_codes],
            slip["basic_salary"], slip["allowances"], slip["deductions"],
            slip["employer_contributions"], slip["net_salary"],
        ])
    return rows


def _pdf_response(rows, title):
    if len(rows[0]) > 21:
        raise ValidationError("PDF Payroll Reports support at most 15 selected components; use XLSX for wider reports.")
    output = BytesIO()
    document = SimpleDocTemplate(output, pagesize=landscape(A4), leftMargin=8 * mm, rightMargin=8 * mm)
    styles = getSampleStyleSheet()
    table_rows = [[Paragraph(str(value), styles["BodyText"]) for value in row] for row in rows]
    width = (landscape(A4)[0] - 16 * mm) / len(rows[0])
    table = Table(table_rows, colWidths=[width] * len(rows[0]), repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#5b21b6")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), .25, colors.HexColor("#d1d5db")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("FONTSIZE", (0, 0), (-1, -1), 7),
    ]))
    document.build([Paragraph(title, styles["Title"]), table])
    response = HttpResponse(output.getvalue(), content_type="application/pdf")
    response["Content-Disposition"] = 'attachment; filename="payroll-report.pdf"'
    return response


@login_required
def payroll_report(request):
    if not (
        request.user.is_superuser
        or request.user.groups.filter(name__in=FULL_HR_GROUPS | {PAYROLL_ADMIN}).exists()
    ):
        raise PermissionDenied("Only HR or payroll managers can generate Payroll Reports.")
    form = PayrollReportForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        try:
            rows = _report_rows(form.cleaned_data)
            title = f"Payroll Report · {form.cleaned_data['period'].name}"
            if form.cleaned_data["file_type"] == "pdf":
                return _pdf_response(rows, title)
            return rows_xlsx_response(title, rows, sheet_name="Payroll Report")
        except ValidationError as exc:
            form.add_error(None, exc)
    return render(request, "hr/payroll_report.html", {"form": form})
