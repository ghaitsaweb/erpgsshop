import hashlib
import re
import uuid
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone

from modules.hr.models import EmployeeBankAccount, Payslip, PayslipLine

from .models import PayrollBankTransferExport, PayrollBankTransferExportLine
from .xlsx import Worksheet, build_xlsx_workbook, column_name


MAX_BANK_TRANSFER_EMPLOYEES = 500
BANK_CHOICES = (
    ("bca", "BCA"),
    ("bni", "BNI"),
    ("bri", "BRI"),
    ("mandiri", "Mandiri"),
    ("cimb_niaga", "CIMB Niaga"),
)
BANK_LABELS = dict(BANK_CHOICES)
BANK_MATCHERS = {
    "bca": ("BCA", "BANK CENTRAL ASIA", "CENTRAL ASIA", "CENA"),
    "bni": ("BNI", "BANK NEGARA INDONESIA", "NEGARA INDONESIA", "BNIN"),
    "bri": ("BRI", "BANK RAKYAT INDONESIA", "RAKYAT INDONESIA", "BRIN"),
    "mandiri": ("MANDIRI", "BANK MANDIRI", "BMRI"),
    "cimb_niaga": ("CIMB NIAGA", "BANK CIMB NIAGA", "BNIAIDJA"),
}
SERIALIZER_KEYS = {
    "bca": "bca_hm3_excel_v1",
    "bni": "bni_hm3_excel_v1",
    "bri": "bri_hm3_excel_v1",
    "mandiri": "mandiri_hm3_excel_v1",
    "cimb_niaga": "cimb_niaga_hm3_excel_v1",
}
XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def clean_text(value):
    if value is None or value is False:
        return ""
    return str(value).strip()


def compact_account(value):
    return re.sub(r"\s+", "", clean_text(value))


def masked_account_number(value):
    account = compact_account(value)
    if len(account) <= 4:
        return account
    return f'{"*" * (len(account) - 4)}{account[-4:]}'


def _normalize_bank_text(value):
    return re.sub(r"[^A-Z0-9]", "", clean_text(value).upper())


def bank_matches_key(bank_name, bic, bank_key):
    values = [value for value in (bank_name, bic) if clean_text(value)]
    raw_values = [clean_text(value).upper() for value in values]
    normalized_values = [_normalize_bank_text(value) for value in values]
    for matcher in BANK_MATCHERS.get(bank_key, (bank_key,)):
        needle = _normalize_bank_text(matcher)
        if len(needle) <= 3:
            for raw, normalized in zip(raw_values, normalized_values, strict=True):
                tokens = [token for token in re.split(r"[^A-Z0-9]+", raw) if token]
                if normalized == needle or needle in tokens:
                    return True
        elif needle and any(needle in value for value in normalized_values):
            return True
    return False


def _amount(value):
    try:
        return Decimal(str(value or 0)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0.00")


def _employee_bank_account(payslip, bank_key):
    accounts = [
        account
        for account in payslip.employee.bank_accounts.all()
        if compact_account(account.account_number)
    ]
    if bank_key == "cimb_niaga":
        accounts = [
            account
            for account in accounts
            if bank_matches_key(account.bank_name, account.bic, bank_key)
        ]
    elif bank_key == "bri":
        bri_accounts = [
            account
            for account in accounts
            if bank_matches_key(account.bank_name, account.bic, bank_key)
        ]
        if bri_accounts:
            accounts = bri_accounts
    primary = [account for account in accounts if account.primary]
    return primary[0] if primary else accounts[0] if accounts else None


def _transfer_amount(payslip):
    thp = Decimal("0.00")
    net = Decimal("0.00")
    for line in payslip.lines.all():
        code = clean_text(line.component_code).upper()
        if code == "THP":
            thp += _amount(line.amount)
            continue
        payslip_category = clean_text(line.payslip_category).lower()
        if (
            line.line_group == PayslipLine.LineGroup.TAKE_HOME_PAY
            or payslip_category == "take_home_pay"
        ):
            net += _amount(line.amount)
    return thp or net or _amount(payslip.net_salary)


def _route(bank_key, bank_name, bic):
    if bank_key == "bca":
        return "BCA" if bank_matches_key(bank_name, bic, "bca") else "LLG"
    if bank_key == "bni":
        return "Inhouse" if bank_matches_key(bank_name, bic, "bni") else "Kliring"
    if bank_key == "mandiri":
        return "IBU" if bank_matches_key(bank_name, bic, "mandiri") else "SKN"
    return BANK_LABELS[bank_key]


def build_bank_transfer_rows(*, bank_key, company, period, month_line, employee_ids):
    if bank_key not in BANK_LABELS:
        raise ValidationError("Select a supported payroll bank.")
    if period.company_id != company.pk or month_line.period_id != period.pk:
        raise ValidationError("The selected Transfer Month must belong to the company Payslip Period.")
    selected_ids = sorted({int(employee_id) for employee_id in employee_ids})
    if not selected_ids:
        raise ValidationError("Select at least one employee before generating bank transfer.")
    if len(selected_ids) > MAX_BANK_TRANSFER_EMPLOYEES:
        raise ValidationError(
            f"Select at most {MAX_BANK_TRANSFER_EMPLOYEES} employees per bank transfer export."
        )
    line_queryset = PayslipLine.objects.only(
        "id", "payslip_id", "component_code", "line_group", "payslip_category", "amount"
    ).order_by("sequence", "pk")
    account_queryset = EmployeeBankAccount.objects.only(
        "id", "employee_id", "bank_name", "bic", "account_number", "account_holder", "primary"
    ).order_by("-primary", "pk")
    payslips = list(
        Payslip.objects.filter(
            company=company,
            period=period,
            employee_id__in=selected_ids,
            period_end__year=month_line.year,
            period_end__month=month_line.month,
            status=Payslip.Status.FINALIZED,
        )
        .select_related("employee")
        .prefetch_related(
            Prefetch("lines", queryset=line_queryset),
            Prefetch("employee__bank_accounts", queryset=account_queryset),
        )
        .order_by("employee__name", "employee_id", "pk")[:MAX_BANK_TRANSFER_EMPLOYEES]
    )
    found_ids = {payslip.employee_id for payslip in payslips}
    if found_ids != set(selected_ids):
        employee_model = Payslip._meta.get_field("employee").remote_field.model
        missing = list(
            employee_model.objects.filter(
                company=company,
                pk__in=set(selected_ids) - found_ids,
            ).order_by("name", "pk").values_list("name", flat=True)[:MAX_BANK_TRANSFER_EMPLOYEES]
        )
        raise ValidationError(
            "No finalized Employee Payslip data found for: "
            + ", ".join(missing or ["one or more selected employees"])
            + "."
        )
    rows = []
    for sequence, payslip in enumerate(payslips, start=1):
        account = _employee_bank_account(payslip, bank_key)
        employee_code = f"EMP-{payslip.employee_id:04d}"
        if account is None:
            raise ValidationError(
                f"No eligible employee bank account found for {payslip.employee.name or employee_code}."
            )
        account_number = compact_account(account.account_number)
        amount = _transfer_amount(payslip)
        if amount <= 0:
            raise ValidationError(
                f"Transfer amount must be greater than zero for {payslip.employee.name or employee_code}."
            )
        rows.append({
            "sequence": sequence,
            "employee_id": payslip.employee_id,
            "payslip_id": payslip.pk,
            "employee_code": employee_code,
            "employee_name": payslip.employee.name or "",
            "employee_email": payslip.employee.email or "",
            "account_number": account_number,
            "account_holder": clean_text(account.account_holder) or payslip.employee.name or "",
            "bank_name": clean_text(account.bank_name),
            "bank_bic": clean_text(account.bic),
            "amount": amount,
            "route": _route(bank_key, account.bank_name, account.bic),
        })
    return rows


def _sheet(widths, cells):
    sheet = Worksheet(widths=widths)
    for reference, value, style in cells:
        sheet.cell(reference, value, style)
    return sheet


def _bca_workbook(rows, remark):
    headers = (
        "Trx ID", "Transfer Type", "Credited Account", "Receiver Name", "Amount",
        "NIP", "Remark", "Swift Code", "Cust Type", "Cust Residence",
    )
    data = _sheet([20, 16, 24, 28, 18, 16, 22, 18, 14, 18], [
        (f"{column_name(index)}1", header, 1)
        for index, header in enumerate(headers, start=1)
    ])
    day_month = timezone.localdate().strftime("%d%b").upper()
    for index, row in enumerate(rows, start=2):
        values = (
            f"{day_month}-{index - 1:03d}", row["route"], row["account_number"],
            row["account_holder"], row["amount"], row["employee_code"], remark,
            row["bank_bic"], "1", "" if row["route"] == "BCA" else "1",
        )
        for column, value in enumerate(values, start=1):
            data.cell(f"{column_name(column)}{index}", value)
    bank_codes = _sheet([28, 18], [("A1", "Bank", 1), ("B1", "Swift Code", 1)])
    for index, row in enumerate(rows, start=2):
        bank_codes.cell(f"A{index}", row["bank_name"])
        bank_codes.cell(f"B{index}", row["bank_bic"])
    legend = _sheet([18, 36], [("A1", "Transfer Type", 1), ("B1", "Description", 1)])
    for index, values in enumerate((
        ("BCA", "BCA account"),
        ("LLG", "Interbank LLG"),
        ("RTG", "RTGS; not generated in phase 1"),
    ), start=2):
        legend.cell(f"A{index}", values[0])
        legend.cell(f"B{index}", values[1])
    return "BCA Transfer.xlsx", (("Data", data.to_xml()), ("Kode Bank", bank_codes.to_xml()), ("Legend", legend.to_xml()))


def _bni_sheet(*, rows, source_account, transfer_date, file_stem, include_bank_name):
    sheet = Worksheet(widths=[18] * 8)
    values = {
        "A5": "File Creation(auto)", "B5": "Total Baris(auto)", "C5": "Nama File",
        "A6": timezone.localtime(timezone.now()).strftime("%Y/%m/%d_%H.%M.%S"),
        "B6": len(rows), "C6": file_stem,
        "A7": "P(auto)", "B7": "Tgl Transaksi", "C7": "Rek. Debet(16)",
        "D7": "Total Record(auto)", "E7": "Total Amount(auto)", "A8": "P",
        "B8": transfer_date.strftime("%Y%m%d"), "C8": source_account,
        "D8": len(rows), "E8": sum((row["amount"] for row in rows), Decimal("0.00")),
        "A9": "Rek. Kredit", "B9": "Nama", "C9": "Nominal",
    }
    if include_bank_name:
        values["H9"] = "Nama Bank"
    for reference, value in values.items():
        sheet.cell(reference, value, 1 if reference.endswith(("5", "7", "9")) else 0)
    for index, row in enumerate(rows, start=10):
        sheet.cell(f"A{index}", row["account_number"])
        sheet.cell(f"B{index}", row["account_holder"])
        sheet.cell(f"C{index}", row["amount"])
        if include_bank_name:
            sheet.cell(f"H{index}", row["bank_name"])
    return sheet.to_xml()


def _bni_workbook(rows, source_account, transfer_date, file_stem):
    inhouse = [row for row in rows if row["route"] == "Inhouse"]
    clearing = [row for row in rows if row["route"] == "Kliring"]
    placeholders = []
    for title, value in (
        ("RTGS", "Not generated in phase 1"),
        ("IFT", "Not generated in phase 1"),
        ("Autodebet", "Not generated in phase 1"),
        ("Restricted Characters", "Restricted Characters"),
    ):
        placeholder = Worksheet(widths=[28])
        placeholder.cell("A1", value)
        placeholders.append((title, placeholder.to_xml()))
    sheets = (
        ("Inhouse", _bni_sheet(rows=inhouse, source_account=source_account, transfer_date=transfer_date, file_stem=file_stem, include_bank_name=False)),
        ("Kliring", _bni_sheet(rows=clearing, source_account=source_account, transfer_date=transfer_date, file_stem=file_stem, include_bank_name=True)),
        *placeholders,
    )
    return f"{file_stem}.xlsx", sheets


def _bri_workbook(rows):
    sheet = Worksheet(widths=[22] * 4)
    for column, header in enumerate(("NAMA", "NAMA REKENING", "NO REKENING", "PEMBULATAN"), start=1):
        sheet.cell(f"{column_name(column)}1", header, 1)
    for index, row in enumerate(rows, start=2):
        for column, value in enumerate((
            row["employee_name"], row["account_holder"], row["account_number"], row["amount"],
        ), start=1):
            sheet.cell(f"{column_name(column)}{index}", value)
    sheet.cell(f"D{len(rows) + 2}", sum((row["amount"] for row in rows), Decimal("0.00")))
    return "BRI Bank Transfer.xlsx", (("Sheet1", sheet.to_xml()),)


MANDIRI_HEADERS = (
    "To Acc No.", "To Acc Name", "Proxy Type", "Proxy Value", "Transfer Currency",
    "Transfer Currency", "Transfer Amount", "Transaction Remark", "Customer Ref No.",
    "FT Service", "Receiver Bank Code", "Receiver Bank Name", "Receiver Bank Branch",
    "Receiver Bank City", "Receiver Bank Address", "Beneficiary Category",
    "Beneficiary Notification Flag", "Beneficiary Email", "Beneficiary SMS",
    *(f"Reserved {index}" for index in range(1, 21)), "Charge Instruction",
    *(f"Reserved {index}" for index in range(22, 35)),
)


def _mandiri_workbook(rows, source_account, transfer_date, remark):
    sheet = Worksheet(widths=[16] * 53)
    sheet.cell("A1", "HEADER")
    for column, label in enumerate(("P", "Transaction Date", "Debit Account No.", "Total Records", "Total Amount"), start=1):
        sheet.cell(f"{column_name(column)}2", label, 1)
    for reference, value in (
        ("A3", "P"), ("B3", transfer_date.strftime("%Y%m%d")), ("C3", source_account),
        ("D3", len(rows)), ("E3", sum((row["amount"] for row in rows), Decimal("0.00"))),
        ("A5", "CONTENT"),
    ):
        sheet.cell(reference, value)
    for column, label in enumerate(MANDIRI_HEADERS, start=1):
        sheet.cell(f"{column_name(column)}6", label, 1)
    for index, row in enumerate(rows, start=7):
        values = {
            1: row["account_number"], 2: row["account_holder"], 6: "IDR",
            7: row["amount"], 8: remark, 10: row["route"], 17: "N",
            18: row["employee_email"], 40: "none",
        }
        for column, value in values.items():
            sheet.cell(f"{column_name(column)}{index}", value)
    return "Mandiri Bank Transfer.xlsx", (("Sheet1", sheet.to_xml()),)


def _cimb_workbook(rows, transfer_date, remark, company_email):
    sheet = Worksheet(widths=[20, 28, 10, 18, 22, 10, 16, 30])
    for index, row in enumerate(rows, start=1):
        values = (
            row["account_number"], row["employee_name"], "IDR", row["amount"],
            remark or "PAYROLL", "1", transfer_date.strftime("%Y%m%d"),
            company_email or row["employee_email"],
        )
        for column, value in enumerate(values, start=1):
            sheet.cell(f"{column_name(column)}{index}", value)
    return "CIMB Niaga Bank Transfer.xlsx", (("Sheet1", sheet.to_xml()),)


def render_bank_transfer(*, bank_key, rows, source_account, transfer_date, remark, bni_file_name, company_email):
    source_number = compact_account(source_account.account_number) if source_account else ""
    if bank_key == "bca":
        filename, sheets = _bca_workbook(rows, clean_text(remark))
    elif bank_key == "bni":
        file_stem = clean_text(bni_file_name) or f"BNIDIRECT_{transfer_date:%Y%m%d}"
        filename, sheets = _bni_workbook(rows, source_number, transfer_date, file_stem)
    elif bank_key == "bri":
        filename, sheets = _bri_workbook(rows)
    elif bank_key == "mandiri":
        payroll_remark = clean_text(remark) or f"Gaji {month_label(transfer_date.month)[:3].upper()}{str(transfer_date.year)[-2:]}"
        filename, sheets = _mandiri_workbook(rows, source_number, transfer_date, payroll_remark)
    elif bank_key == "cimb_niaga":
        filename, sheets = _cimb_workbook(
            rows,
            transfer_date,
            clean_text(remark),
            clean_text(company_email),
        )
    else:
        raise ValidationError("Select a supported payroll bank.")
    return filename, build_xlsx_workbook(sheets=sheets)


def month_label(month):
    return (
        "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December",
    )[int(month) - 1]


@transaction.atomic
def generate_bank_transfer_export(
    *, bank_key, company, period, month_line, employee_ids, source_bank_account,
    transfer_date, remark, bni_file_name, actor,
):
    if bank_key in {"bni", "mandiri"} and transfer_date is None:
        raise ValidationError(f"Select Transaction Date before generating {BANK_LABELS.get(bank_key, bank_key)} bank transfer.")
    transfer_date = transfer_date or timezone.localdate()
    if bank_key in {"bni", "mandiri"} and source_bank_account is None:
        raise ValidationError(f"Select Debit Account Number before generating {BANK_LABELS[bank_key]} bank transfer.")
    if source_bank_account is not None:
        if source_bank_account.company_id != company.pk or not source_bank_account.active:
            raise ValidationError("Debit Account Number must be an active account for the selected company.")
        if source_bank_account.bank_key != bank_key:
            raise ValidationError("Debit Account Number must match the selected bank.")
    rows = build_bank_transfer_rows(
        bank_key=bank_key,
        company=company,
        period=period,
        month_line=month_line,
        employee_ids=employee_ids,
    )
    filename, file_content = render_bank_transfer(
        bank_key=bank_key,
        rows=rows,
        source_account=source_bank_account,
        transfer_date=transfer_date,
        remark=remark,
        bni_file_name=bni_file_name,
        company_email=getattr(company, "email", ""),
    )
    file_hash = hashlib.sha256(file_content).hexdigest()
    source_number = compact_account(source_bank_account.account_number) if source_bank_account else ""
    export = PayrollBankTransferExport.objects.create(
        reference=f"PBT-{month_line.year}{month_line.month:02d}-{uuid.uuid4().hex[:12].upper()}",
        company=company,
        bank_key=bank_key,
        serializer_key=SERIALIZER_KEYS[bank_key],
        period=period,
        year=month_line.year,
        month=month_line.month,
        transfer_date=transfer_date,
        source_bank_account=source_bank_account,
        source_account_number=masked_account_number(source_number),
        filename=filename,
        content_type=XLSX_CONTENT_TYPE,
        file_content=file_content,
        file_hash=file_hash,
        file_size=len(file_content),
        total_records=len(rows),
        total_amount=sum((row["amount"] for row in rows), Decimal("0.00")),
        parameters_snapshot={
            "bank_key": bank_key,
            "serializer_key": SERIALIZER_KEYS[bank_key],
            "company_id": company.pk,
            "period_id": period.pk,
            "year": month_line.year,
            "month": month_line.month,
            "transfer_date": transfer_date.isoformat(),
            "source_account_number": masked_account_number(source_number),
            "employee_ids": [row["employee_id"] for row in rows],
            "bni_file_name": clean_text(bni_file_name),
            "remark": clean_text(remark),
        },
        generated_by=actor,
    )
    PayrollBankTransferExportLine.objects.bulk_create([
        PayrollBankTransferExportLine(
            export=export,
            sequence=row["sequence"],
            employee_id=row["employee_id"],
            payslip_id=row["payslip_id"],
            employee_code=row["employee_code"],
            employee_name=row["employee_name"],
            account_number=masked_account_number(row["account_number"]),
            account_holder=row["account_holder"],
            bank_name=row["bank_name"],
            bank_bic=row["bank_bic"],
            amount=row["amount"],
            route=row["route"],
        )
        for row in rows
    ])
    return export


def verified_export_content(export):
    content = bytes(export.file_content or b"")
    if not content or hashlib.sha256(content).hexdigest() != export.file_hash:
        raise ValidationError("Payroll bank transfer export integrity verification failed.")
    return content
