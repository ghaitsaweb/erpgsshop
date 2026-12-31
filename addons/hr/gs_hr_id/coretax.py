from datetime import date
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree as ET

from django.core.exceptions import ValidationError
from django.db import connection

from modules.hr.models import Payslip

from .models import IndonesiaAnnualTaxSummary, IndonesiaCoretaxIdentity
from .xlsx import build_xlsx_package, column_name


MAX_CORETAX_EMPLOYEES = 500
CORETAX_FINAL_STATUSES = (
    Payslip.Status.FINALIZED,
    Payslip.Status.DISBURSED,
    Payslip.Status.CONFIRMED,
    Payslip.Status.PAID,
)
COMMON_COLUMNS = (
    "TaxPeriodMonth",
    "TaxPeriodYear",
    "CounterpartName",
    "CounterpartTin",
    "StatusTaxExemption",
    "Position",
    "CounterpartOpt",
    "TaxObjectCode",
    "TaxCertificate",
    "DocumentReference",
    "Gross",
    "Rate",
    "IncomeTax",
    "TaxAllowance",
    "IDPlaceOfBusinessActivity",
    "WithholdingDate",
    "TaxCalculationMethod",
)
REPORT_CONFIG = {
    "bpmp": {
        "label": "BPMP",
        "sheet": "BPMP",
        "xml_root": "MmPayrollBulk",
        "xml_list": "ListOfMmPayroll",
        "xml_row": "MmPayroll",
        "file_prefix": "coretax_bpmp",
        "columns": COMMON_COLUMNS,
    },
    "bpa1": {
        "label": "BPA1",
        "sheet": "BPA1",
        "xml_root": "A1Bulk",
        "xml_list": "ListOfA1",
        "xml_row": "A1",
        "file_prefix": "coretax_bpa1",
        "columns": COMMON_COLUMNS + (
            "PreviousEmployerNetIncome",
            "PreviousEmployerTaxWithheld",
        ),
    },
    "bpa2": {
        "label": "BPA2",
        "sheet": "BPA2",
        "xml_root": "A2Bulk",
        "xml_list": "ListOfA2",
        "xml_row": "A2",
        "file_prefix": "coretax_bpa2",
        "columns": COMMON_COLUMNS + ("NipPns", "RankGroup"),
    },
    "bp21": {
        "label": "BP21",
        "sheet": "BP21",
        "xml_root": "Bp21Bulk",
        "xml_list": "ListOfBp21",
        "xml_row": "Bp21",
        "file_prefix": "coretax_bp21",
        "columns": COMMON_COLUMNS + ("ForPesangon",),
    },
    "bp26": {
        "label": "BP26",
        "sheet": "BP26",
        "xml_root": "BP26Bulk",
        "xml_list": "ListOfBp26",
        "xml_row": "Bp26",
        "file_prefix": "coretax_bp26",
        "columns": COMMON_COLUMNS + (
            "Passport",
            "BirthDate",
            "BirthPlace",
            "Deemed",
            "CountryCode",
        ),
    },
}


def _amount(value):
    try:
        return Decimal(str(value or 0)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0.00")


def _employee_matches_report(employee, report_type, for_pesangon):
    profile = getattr(employee, "indonesia_tax_profile", None)
    tax_status = profile.employee_tax_status if profile else ""
    tax_category = profile.employee_tax_category if profile else ""
    expatriate = bool(profile and profile.is_expatriate)
    if report_type == "bpmp":
        return tax_status in ("", "tetap") and not expatriate
    if report_type == "bpa1":
        return tax_status in ("", "tetap") and tax_category in ("", "non_pns") and not expatriate
    if report_type == "bpa2":
        return tax_status in ("", "tetap") and tax_category == "pns" and not expatriate
    if report_type == "bp21":
        return bool(for_pesangon) or tax_status == "tidak_tetap"
    if report_type == "bp26":
        return expatriate
    return False


def _candidate_employees(*, company, employee_ids):
    employee_model = Payslip._meta.get_field("employee").remote_field.model
    queryset = employee_model.objects.filter(company=company).select_related(
        "company",
        "branch",
        "job_position",
        "indonesia_tax_profile__ptkp",
        "indonesia_tax_profile__tax_object_code",
        "indonesia_tax_profile__tax_facility",
        "indonesia_tax_profile__tax_document",
    ).order_by("name", "pk")
    selected_ids = sorted({int(employee_id) for employee_id in employee_ids})
    if selected_ids:
        if len(selected_ids) > MAX_CORETAX_EMPLOYEES:
            raise ValidationError(f"Select at most {MAX_CORETAX_EMPLOYEES} employees per export.")
        employees = list(queryset.filter(pk__in=selected_ids))
        if len(employees) != len(selected_ids):
            raise ValidationError("Every selected employee must belong to the selected company.")
        return employees
    employees = list(queryset[:MAX_CORETAX_EMPLOYEES + 1])
    if len(employees) > MAX_CORETAX_EMPLOYEES:
        raise ValidationError(
            "This company has more than 500 employees; select an explicit employee subset."
        )
    return employees


def _identity_for_scope(*, company, branch, id_tku_source):
    queryset = IndonesiaCoretaxIdentity.objects.filter(company=company, active=True)
    if id_tku_source == "branch":
        if branch is None:
            raise ValidationError("Select a Branch when ID TKU Source is Branch.")
        identity = queryset.filter(branch=branch).select_related("branch", "company").first()
    else:
        identity = queryset.filter(branch__isnull=True).select_related("company").first()
    if identity is None:
        owner = "Branch" if id_tku_source == "branch" else "Company"
        raise ValidationError(f"Configure an active Indonesia Coretax Identity for the {owner}.")
    return identity


def _payslips_by_employee(*, employees, company, period, month_line, report_type):
    employee_ids = [employee.pk for employee in employees]
    queryset = Payslip.objects.filter(
        company=company,
        employee_id__in=employee_ids,
        period=period,
        period_end__year=month_line.year,
        period_end__month=month_line.month,
        status__in=CORETAX_FINAL_STATUSES,
    )
    if report_type == "bpmp":
        queryset = queryset.filter(final_run=False)
    elif report_type in {"bpa1", "bpa2"}:
        queryset = queryset.filter(final_run=True)
    rows = queryset.select_related(
        "employee",
        "job_position",
        "indonesia_tax_snapshot",
    ).order_by("employee_id", "-period_end", "-pk")
    if connection.vendor == "postgresql":
        rows = rows.distinct("employee_id")
        return {row.employee_id: row for row in rows[:MAX_CORETAX_EMPLOYEES]}

    latest_by_employee = {}
    for row in rows.iterator():
        if row.employee_id in latest_by_employee:
            continue
        if len(latest_by_employee) >= MAX_CORETAX_EMPLOYEES:
            break
        latest_by_employee[row.employee_id] = row
    return latest_by_employee


def _bpa1_sources(*, employees, company, year):
    employee_ids = [employee.pk for employee in employees]
    summaries = list(
        IndonesiaAnnualTaxSummary.objects.filter(
            company=company,
            employee_id__in=employee_ids,
            tax_year=year,
            status=IndonesiaAnnualTaxSummary.Status.FINALIZED,
        ).select_related("employee").order_by("employee_id")[:MAX_CORETAX_EMPLOYEES]
    )
    summary_by_employee = {row.employee_id: row for row in summaries}
    source_payslips = Payslip.objects.filter(
        indonesia_annual_tax_summaries__in=summaries,
        status__in=CORETAX_FINAL_STATUSES,
    ).select_related(
        "employee",
        "job_position",
        "indonesia_tax_snapshot",
    ).order_by("employee_id", "-period_end", "-pk")
    if connection.vendor == "postgresql":
        source_payslips = source_payslips.distinct("employee_id")
        payslips_by_employee = {
            row.employee_id: row
            for row in source_payslips[:MAX_CORETAX_EMPLOYEES]
        }
    else:
        payslips_by_employee = {}
        for row in source_payslips.iterator():
            if row.employee_id in payslips_by_employee:
                continue
            if len(payslips_by_employee) >= MAX_CORETAX_EMPLOYEES:
                break
            payslips_by_employee[row.employee_id] = row
    return summary_by_employee, payslips_by_employee


def _position(employee, payslip):
    if payslip.job_position_id:
        return payslip.job_position.name or ""
    if employee.job_position_id:
        return employee.job_position.name or ""
    return employee.position or ""


def _build_row(*, employee, payslip, summary, report_type, identity, withholding_date, month, year, for_pesangon):
    profile = getattr(employee, "indonesia_tax_profile", None)
    snapshot = getattr(payslip, "indonesia_tax_snapshot", None)
    gross = (
        summary.total_income
        if summary is not None
        else snapshot.taxable_bruto
        if snapshot is not None
        else payslip.basic_salary + payslip.allowances
    )
    income_tax = (
        summary.total_tax_withheld
        if summary is not None
        else snapshot.tax_amount
        if snapshot is not None
        else payslip.deductions
    )
    tax_object = profile.tax_object_code if profile and profile.tax_object_code_id else None
    row = {
        "TaxPeriodMonth": month,
        "TaxPeriodYear": year,
        "CounterpartName": employee.name or "",
        "CounterpartTin": (
            profile.npwp_no if profile and profile.npwp_no else employee.passport or ""
        ),
        "StatusTaxExemption": (
            snapshot.ptkp_status
            if snapshot is not None
            else profile.ptkp.name
            if profile and profile.ptkp_id
            else ""
        ),
        "Position": _position(employee, payslip),
        "CounterpartOpt": "Foreign" if profile and profile.is_expatriate else "Resident",
        "TaxObjectCode": tax_object.tax_object_code if tax_object else "",
        "TaxCertificate": (
            profile.tax_facility.name if profile and profile.tax_facility_id else ""
        ),
        "DocumentReference": (
            profile.tax_document.document_reference
            if profile and profile.tax_document_id
            else ""
        ),
        "Gross": _amount(gross),
        "Rate": Decimal("20.00") if report_type == "bp26" else _amount(
            snapshot.ter_rate if snapshot is not None else 0
        ),
        "IncomeTax": _amount(income_tax),
        "TaxAllowance": _amount(snapshot.tax_allowance if snapshot is not None else 0),
        "IDPlaceOfBusinessActivity": identity.id_tku,
        "WithholdingDate": withholding_date or payslip.payment_date or "",
        "TaxCalculationMethod": (
            snapshot.tax_calculation_method
            if snapshot is not None
            else profile.tax_calculation_method
            if profile
            else ""
        ),
        "PreviousEmployerNetIncome": _amount(
            summary.previous_employer_net_income
            if summary is not None
            else snapshot.previous_net_income
            if snapshot is not None
            else 0
        ),
        "PreviousEmployerTaxWithheld": _amount(
            summary.previous_employer_tax_withheld
            if summary is not None
            else snapshot.previous_tax_withheld
            if snapshot is not None
            else 0
        ),
    }
    if report_type == "bpa2":
        row.update({
            "NipPns": profile.nip_pns if profile else "",
            "RankGroup": profile.rank_group if profile else "",
        })
    elif report_type == "bp21":
        row["ForPesangon"] = bool(for_pesangon)
    elif report_type == "bp26":
        row.update({
            "Passport": employee.passport or "",
            "BirthDate": employee.birth_date or "",
            "BirthPlace": employee.place_of_birth or "",
            "Deemed": _amount(tax_object.deemed if tax_object else 0),
            "CountryCode": identity.country_code,
        })
    return row


def build_coretax_rows(*, report_type, company, branch, id_tku_source, period, month_line, withholding_date, employee_ids, for_pesangon=False):
    if report_type not in REPORT_CONFIG:
        raise ValidationError("Unsupported Coretax report type.")
    if period.company_id != company.pk or month_line.period_id != period.pk:
        raise ValidationError("The selected Tax Month must belong to the company Payslip Period.")
    if branch is not None and branch.company_id != company.pk:
        raise ValidationError("Branch must belong to the selected company.")
    employees = _candidate_employees(company=company, employee_ids=employee_ids)
    identity = _identity_for_scope(
        company=company,
        branch=branch,
        id_tku_source=id_tku_source,
    )
    eligible = [
        employee
        for employee in employees
        if _employee_matches_report(employee, report_type, for_pesangon)
    ]
    if report_type == "bpa1":
        summaries, payslips = _bpa1_sources(
            employees=eligible,
            company=company,
            year=month_line.year,
        )
    else:
        summaries = {}
        payslips = _payslips_by_employee(
            employees=eligible,
            company=company,
            period=period,
            month_line=month_line,
            report_type=report_type,
        )
    rows = []
    for employee in eligible:
        payslip = payslips.get(employee.pk)
        summary = summaries.get(employee.pk)
        if payslip is None or (report_type == "bpa1" and summary is None):
            continue
        rows.append(_build_row(
            employee=employee,
            payslip=payslip,
            summary=summary,
            report_type=report_type,
            identity=identity,
            withholding_date=withholding_date,
            month=month_line.month,
            year=month_line.year,
            for_pesangon=for_pesangon,
        ))
    if not rows:
        raise ValidationError(
            "No eligible Coretax data found for the selected report, period, and employees."
        )
    return rows


def _xml_value(value):
    if value is None:
        return ""
    if isinstance(value, (date,)):
        return value.isoformat()
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Decimal):
        return format(value, "f").rstrip("0").rstrip(".") or "0"
    return str(value)


def build_coretax_xml(report_type, rows):
    config = REPORT_CONFIG[report_type]
    root = ET.Element(config["xml_root"])
    list_element = ET.SubElement(root, config["xml_list"])
    for row in rows:
        row_element = ET.SubElement(list_element, config["xml_row"])
        for column in config["columns"]:
            child = ET.SubElement(row_element, column)
            child.text = _xml_value(row.get(column))
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _xlsx_sheet(columns, rows):
    namespace = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    ET.register_namespace("", namespace)
    worksheet = ET.Element(f"{{{namespace}}}worksheet")
    sheet_data = ET.SubElement(worksheet, f"{{{namespace}}}sheetData")
    values = [columns] + [[row.get(column, "") for column in columns] for row in rows]
    for row_index, row_values in enumerate(values, start=1):
        row_element = ET.SubElement(sheet_data, f"{{{namespace}}}row", {"r": str(row_index)})
        for column_index, value in enumerate(row_values, start=1):
            attributes = {"r": f"{column_name(column_index)}{row_index}"}
            if row_index == 1:
                attributes["s"] = "1"
            if isinstance(value, bool):
                attributes["t"] = "b"
                cell = ET.SubElement(row_element, f"{{{namespace}}}c", attributes)
                ET.SubElement(cell, f"{{{namespace}}}v").text = "1" if value else "0"
            elif isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
                cell = ET.SubElement(row_element, f"{{{namespace}}}c", attributes)
                ET.SubElement(cell, f"{{{namespace}}}v").text = _xml_value(value)
            else:
                attributes["t"] = "inlineStr"
                cell = ET.SubElement(row_element, f"{{{namespace}}}c", attributes)
                inline = ET.SubElement(cell, f"{{{namespace}}}is")
                ET.SubElement(inline, f"{{{namespace}}}t").text = _xml_value(value)
    return ET.tostring(worksheet, encoding="utf-8", xml_declaration=True)


def build_coretax_xlsx(report_type, rows):
    config = REPORT_CONFIG[report_type]
    sheet = _xlsx_sheet(config["columns"], rows)
    return build_xlsx_package(sheet_name=config["sheet"], sheet_xml=sheet)


def build_coretax_export(*, report_type, export_format, **row_options):
    rows = build_coretax_rows(report_type=report_type, **row_options)
    config = REPORT_CONFIG[report_type]
    month_line = row_options["month_line"]
    if export_format == "xml":
        data = build_coretax_xml(report_type, rows)
        content_type = "application/xml"
        extension = "xml"
    elif export_format == "xlsx":
        data = build_coretax_xlsx(report_type, rows)
        content_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        extension = "xlsx"
    else:
        raise ValidationError("Unsupported Coretax export format.")
    filename = f'{config["file_prefix"]}_{month_line.year}_{month_line.month}.{extension}'
    return {
        "data": data,
        "filename": filename,
        "content_type": content_type,
        "rows": rows,
    }
