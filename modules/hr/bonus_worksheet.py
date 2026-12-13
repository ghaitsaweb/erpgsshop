import hashlib
import re
from collections import Counter
from decimal import Decimal, InvalidOperation
from io import BytesIO
from zipfile import BadZipFile, ZipFile
from xml.etree import ElementTree

from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render

from core.models import Employee
from core.pivots import rows_xlsx_response
from modules.organization.context import access_scope

from .access import FULL_HR_GROUPS, PAYROLL_ADMIN
from .models import BonusPayslip, BonusPayslipLine


WORKSHEET_HEADERS = ("Employee ID", "Employee", "Department", "Job Position", "Bonus Amount")
XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_COMPRESSED_BYTES = 10 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 30 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 100
MAX_ROWS = 5000


def _is_operator(user):
    return user.is_superuser or user.groups.filter(name__in=FULL_HR_GROUPS | {PAYROLL_ADMIN}).exists()


def _header(user, pk, *, lock=False):
    if not _is_operator(user):
        raise PermissionDenied("Only HR or payroll managers can manage Bonus Payslip worksheets.")
    queryset = BonusPayslip.objects.filter(company_id__in=access_scope(user)[0])
    if lock:
        queryset = queryset.select_for_update(of=("self",))
    return get_object_or_404(queryset, pk=pk)


def _column_index(reference):
    label = re.match(r"[A-Z]+", reference or "")
    if not label:
        return -1
    value = 0
    for char in label.group(0):
        value = value * 26 + ord(char) - 64
    return value - 1


def _xlsx_rows(content):
    if len(content) > MAX_COMPRESSED_BYTES:
        raise ValidationError("The workbook exceeds the 10 MB compressed size limit.")
    try:
        archive = ZipFile(BytesIO(content))
    except BadZipFile as exc:
        raise ValidationError("The uploaded file is not a valid XLSX workbook.") from exc
    with archive:
        members = archive.infolist()
        if len(members) > MAX_ARCHIVE_MEMBERS or sum(item.file_size for item in members) > MAX_UNCOMPRESSED_BYTES:
            raise ValidationError("The workbook exceeds safe archive resource limits.")
        names = {item.filename for item in members}
        if "xl/worksheets/sheet1.xml" not in names or "xl/workbook.xml" not in names:
            raise ValidationError("The workbook must contain one Bonus Worksheet sheet.")
        workbook_root = ElementTree.fromstring(archive.read("xl/workbook.xml"))
        workbook_namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
        sheets = list(workbook_root.iter(f"{workbook_namespace}sheet"))
        if len(sheets) != 1 or sheets[0].attrib.get("name") != "Bonus Worksheet":
            raise ValidationError("The workbook must contain exactly one sheet named Bonus Worksheet.")
        shared = []
        if "xl/sharedStrings.xml" in names:
            root = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
            namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
            for item in root.findall(f"{namespace}si"):
                shared.append("".join(node.text or "" for node in item.iter(f"{namespace}t")))
        root = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    rows = []
    for row_node in root.iter(f"{namespace}row"):
        values = [""] * len(WORKSHEET_HEADERS)
        for cell in row_node.findall(f"{namespace}c"):
            index = _column_index(cell.attrib.get("r", ""))
            if index < 0:
                continue
            if index >= len(WORKSHEET_HEADERS):
                raise ValidationError("The workbook contains unsupported extra columns.")
            kind = cell.attrib.get("t")
            if kind == "inlineStr":
                value = "".join(node.text or "" for node in cell.iter(f"{namespace}t"))
            else:
                value_node = cell.find(f"{namespace}v")
                raw = value_node.text if value_node is not None else ""
                if kind == "s" and raw:
                    value = shared[int(raw)]
                else:
                    value = raw
            values[index] = value
        rows.append(values)
        if len(rows) > MAX_ROWS:
            raise ValidationError(f"The workbook is limited to {MAX_ROWS:,} rows.")
    return rows


def _validate_payload(header, content):
    rows = _xlsx_rows(content)
    if not rows or tuple(str(value).strip().upper() for value in rows[0]) != tuple(
        value.upper() for value in WORKSHEET_HEADERS
    ):
        raise ValidationError("Workbook headers are invalid or out of order; download a new template.")
    raw = [(index, row) for index, row in enumerate(rows[1:], start=2) if any(str(value).strip() for value in row)]
    if not raw:
        raise ValidationError("The workbook contains no employee rows.")
    employee_codes = [str(row[0]).strip() for _index, row in raw]
    duplicates = {code for code, count in Counter(employee_codes).items() if count > 1}
    employees = {
        row.employee_id: row
        for row in Employee.objects.filter(company_id=header.company_id, employee_id__in=set(employee_codes))
        .select_related("department_record", "job_position")
    }
    payload, errors = [], []
    for row_number, row in raw:
        code = str(row[0]).strip()
        employee = employees.get(code)
        if not code:
            errors.append(f"Row {row_number}: Employee ID is required.")
            continue
        if code in duplicates:
            errors.append(f"Row {row_number}: duplicate Employee ID {code}.")
            continue
        if employee is None:
            errors.append(f"Row {row_number}: Employee ID {code} was not found in {header.company}.")
            continue
        try:
            amount = Decimal(str(row[4]).strip()).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError):
            errors.append(f"Row {row_number}: Bonus Amount must be numeric.")
            continue
        if amount <= 0:
            errors.append(f"Row {row_number}: Bonus Amount must be greater than zero.")
            continue
        payload.append({"employee_id": employee.pk, "employee_code": code, "name": employee.name, "amount": str(amount)})
    if errors:
        raise ValidationError(errors[:100])
    return payload


@login_required
def bonus_worksheet_template(request, pk):
    header = _header(request.user, pk)
    rows = [list(WORKSHEET_HEADERS)]
    response = rows_xlsx_response(
        f"bonus-worksheet-{header.reference}", rows, sheet_name="Bonus Worksheet"
    )
    response["Content-Type"] = XLSX_CONTENT_TYPE
    return response


@login_required
def bonus_worksheet_import(request, pk):
    header = _header(request.user, pk)
    if header.state != BonusPayslip.State.DRAFT or header.mode != BonusPayslip.Mode.BASIC:
        raise ValidationError("Only a Draft Basic Bonus Payslip can import a worksheet.")
    preview = None
    errors = []
    if request.method == "POST" and request.POST.get("confirm") == "1":
        digest = request.POST.get("digest", "")
        payload = cache.get(f"bonus-worksheet:{request.user.pk}:{header.pk}:{digest}")
        if not payload:
            errors = ["The validated worksheet expired; upload and validate it again."]
            return render(
                request,
                "hr/bonus_worksheet_import.html",
                {"object": header, "preview": None, "errors": errors},
                status=400,
            )
        with transaction.atomic():
            locked = _header(request.user, pk, lock=True)
            if locked.state != BonusPayslip.State.DRAFT:
                raise ValidationError("The Bonus Payslip changed after validation.")
            locked.lines.all().delete()
            employee_map = Employee.objects.filter(
                company_id=locked.company_id,
                pk__in=[row["employee_id"] for row in payload],
            ).select_related("department_record", "job_position").in_bulk()
            lines = []
            for row in payload:
                employee = employee_map[row["employee_id"]]
                lines.append(BonusPayslipLine(
                    bonus_payslip=locked,
                    employee=employee,
                    employee_name_snapshot=employee.name,
                    employee_id_snapshot=employee.employee_id,
                    department_id=employee.department_record_id,
                    job_position_id=employee.job_position_id,
                    joining_date_snapshot=employee.join_date,
                    eligibility_result=BonusPayslipLine.Eligibility.ELIGIBLE,
                    wage_basis=locked.wage_basis,
                    basis_amount=Decimal(row["amount"]),
                    multiplier=locked.multiplier,
                    bonus_amount=Decimal(row["amount"]),
                    currency=locked.currency,
                    recipient_email=employee.email,
                    revision=locked.revision,
                ))
            BonusPayslipLine.objects.bulk_create(lines)
            locked.employees.set(list(employee_map))
        cache.delete(f"bonus-worksheet:{request.user.pk}:{header.pk}:{digest}")
        return redirect("entity_edit", entity="bonus-payslips", pk=header.pk)
    if request.method == "POST":
        upload = request.FILES.get("worksheet")
        if upload is None or not upload.name.lower().endswith(".xlsx"):
            errors = ["Select an XLSX Bonus Worksheet to validate."]
        else:
            content = upload.read(MAX_COMPRESSED_BYTES + 1)
            try:
                payload = _validate_payload(header, content)
            except ValidationError as exc:
                errors = exc.messages
            else:
                digest = hashlib.sha256(content).hexdigest()
                cache.set(f"bonus-worksheet:{request.user.pk}:{header.pk}:{digest}", payload, timeout=900)
                preview = {"digest": digest, "rows": payload[:100], "count": len(payload), "has_more": len(payload) > 100}
    return render(
        request,
        "hr/bonus_worksheet_import.html",
        {"object": header, "preview": preview, "errors": errors},
        status=400 if errors else 200,
    )
