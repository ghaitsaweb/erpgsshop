import re
from collections import defaultdict
from decimal import Decimal
from io import BytesIO

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from core.models import Employee
from modules.hr.models import Payslip, PayslipLine

from .models import (
    EmployeeIndonesiaTaxProfile,
    GeneratedSPT,
    GeneratedSPTVersion,
    IndonesiaAnnualTaxSummary,
    SPTDocumentSequence,
    TaxSPTType,
)
from .services import _active_progressive_brackets, _progressive_tax


SPT_TYPE_A1_CODE = "1721_A1"
MAX_SPT_EMPLOYEES = 500
FINAL_PAYSLIP_STATUSES = {
    Payslip.Status.FINALIZED,
    Payslip.Status.DISBURSED,
    Payslip.Status.CONFIRMED,
    Payslip.Status.PAID,
}
LABEL_GAJI = "GAJI/PENSIUN ATAU THT/JHT"
LABEL_TUNJANGAN_PPH = "TUNJANGAN PPh"
LABEL_TUNJANGAN_LAINNYA = "TUNJANGAN LAINNYA, UANG LEMBUR DAN SEBAGAINYA"
LABEL_HONORARIUM = "HONORARIUM DAN IMBALAN LAIN SEJENISNYA"
LABEL_PREMI_ASURANSI = "PREMI ASURANSI YANG DIBAYAR PEMBERI KERJA"
LABEL_NATURA = (
    "PENERIMAAN DALAM BENTUK NATURA DAN KENIKMATAN LAINNYA "
    "YANG DIKENAKAN PEMOTONGAN PPh PASAL 21"
)
LABEL_TANTIEM = "TANTIEM, BONUS, GRATIFIKASI, JASA PRODUKSI DAN THR"
LABEL_IURAN = "IURAN PENSIUN ATAU IURAN THT/JHT"
LABEL_ZAKAT = "ZAKAT"
COMPUTED_ROWS = (
    (8, "sum", (1, 2, 3, 4, 5, 6, 7)),
    (12, "sum", (9, 10, 11)),
    (13, "diff", (8, 12)),
    (15, "sum", (13, 14)),
)


def category_code(label):
    return re.sub(r"[^A-Za-z0-9]+", "_", str(label or "")).strip("_").upper()


def format_document_number(month, tax_year, sequence_value):
    return f"11{int(month):02d}{int(tax_year) % 100:02d}{int(sequence_value):07d}"


def _format_amount(value):
    number = Decimal(value or 0).quantize(Decimal("0.01"))
    if number == number.to_integral_value():
        return f"{int(number):,}"
    return f"{number:,.2f}"


def _render_a1_pdf(employee, company, tax_year, month, document_number, rows):
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=14 * mm,
        leftMargin=14 * mm,
        topMargin=12 * mm,
        bottomMargin=12 * mm,
        title=f"SPT 1721-A1 {document_number}",
    )
    styles = getSampleStyleSheet()
    story = [
        Paragraph("BUKTI PEMOTONGAN PPh PASAL 21 — FORMULIR 1721-A1", styles["Title"]),
        Spacer(1, 4 * mm),
        Table(
            [
                ["Nomor", document_number, "Periode", f"01-{month:02d}/{tax_year}"],
                ["Pemberi Kerja", company.name, "Pegawai", employee.name],
                ["ID Pegawai", employee.employee_id, "NIK", employee.identification or "—"],
            ],
            colWidths=[28 * mm, 62 * mm, 24 * mm, 62 * mm],
        ),
        Spacer(1, 4 * mm),
    ]
    table_rows = [["Baris", "Uraian", "Jumlah (IDR)"]]
    row_labels = {
        1: LABEL_GAJI,
        2: LABEL_TUNJANGAN_PPH,
        3: LABEL_TUNJANGAN_LAINNYA,
        4: LABEL_HONORARIUM,
        5: LABEL_PREMI_ASURANSI,
        6: LABEL_NATURA,
        7: LABEL_TANTIEM,
        8: "JUMLAH PENGHASILAN BRUTO",
        9: "BIAYA JABATAN",
        10: LABEL_IURAN,
        11: LABEL_ZAKAT,
        12: "JUMLAH PENGURANG",
        13: "PENGHASILAN NETO",
        14: "PENGHASILAN NETO MASA SEBELUMNYA",
        15: "JUMLAH PENGHASILAN NETO",
        16: "PTKP",
        17: "PENGHASILAN KENA PAJAK",
        18: "PPh PASAL 21 TERUTANG",
        19: "PPh PASAL 21 MASA SEBELUMNYA",
        20: "PPh PASAL 21 DITANGGUNG PEMERINTAH",
        21: "PPh PASAL 21 YANG HARUS DIPOTONG",
        23: "KURANG / LEBIH BAYAR MASA TERAKHIR",
    }
    for key in list(range(1, 22)) + ["22a", "22b", "23a", "23b", 23]:
        label = row_labels.get(key, f"PPh 21 {key}")
        table_rows.append([str(key), label, _format_amount(rows.get(key, 0))])
    table = Table(table_rows, colWidths=[15 * mm, 125 * mm, 38 * mm], repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#17365d")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.grey),
        ("ALIGN", (-1, 1), (-1, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("FONTSIZE", (0, 0), (-1, -1), 7.5),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f5f7fa")]),
    ]))
    story.append(table)
    document.build(story)
    return buffer.getvalue()


def _line_spt_snapshot(line):
    snapshot = (line.calculation_trace or {}).get("indonesia_spt")
    return snapshot if isinstance(snapshot, dict) else None


def _row_values(summary, final_payslip, lines, brackets):
    sums = defaultdict(lambda: Decimal("0"))
    prior_withheld = Decimal("0")
    final_withheld = Decimal("0")
    final_payslip_id = final_payslip.pk if final_payslip else None
    for line in lines:
        snapshot = _line_spt_snapshot(line)
        if snapshot and snapshot.get("spt_type_code") == SPT_TYPE_A1_CODE:
            sums[category_code(snapshot.get("category_name"))] += line.amount
        if line.line_group == PayslipLine.LineGroup.TAX and not line.is_employer_borne:
            if line.payslip_id == final_payslip_id:
                final_withheld += line.amount
            else:
                prior_withheld += line.amount
    rows = {
        1: sums[category_code(LABEL_GAJI)],
        2: sums[category_code(LABEL_TUNJANGAN_PPH)],
        3: sums[category_code(LABEL_TUNJANGAN_LAINNYA)],
        4: sums[category_code(LABEL_HONORARIUM)],
        5: sums[category_code(LABEL_PREMI_ASURANSI)],
        6: sums[category_code(LABEL_NATURA)],
        7: sums[category_code(LABEL_TANTIEM)],
        9: summary.fiscal_deduction_total,
        10: sums[category_code(LABEL_IURAN)],
        11: sums[category_code(LABEL_ZAKAT)],
        14: summary.previous_employer_net_income,
        16: summary.ptkp_amount_snapshot,
        19: summary.previous_employer_tax_withheld,
        20: Decimal("0"),
        "22b": Decimal("0"),
        "23b": Decimal("0"),
    }
    for result, mode, operands in COMPUTED_ROWS:
        if mode == "sum":
            rows[result] = sum((rows[key] for key in operands), Decimal("0"))
        else:
            rows[result] = rows[operands[0]] - sum(
                (rows[key] for key in operands[1:]), Decimal("0")
            )
    rows[17] = rows[15] - rows[16]
    rows[18] = _progressive_tax(rows[17], brackets)
    rows[21] = rows[18] - rows[19] - rows[20]
    rows["22a"] = prior_withheld
    rows["23a"] = final_withheld
    rows[23] = rows[21] - rows["22a"] - rows["22b"] - rows["23a"] - rows["23b"]
    return rows


def _collect_generation_plans(company, tax_year, month, employee_ids):
    ids = list(dict.fromkeys(int(value) for value in employee_ids))
    if not ids or len(ids) > MAX_SPT_EMPLOYEES:
        raise ValidationError(f"Select between 1 and {MAX_SPT_EMPLOYEES} employees.")
    employees = {
        employee.pk: employee
        for employee in Employee.objects.filter(pk__in=ids, company=company)
        .select_related("company")
        .iterator(chunk_size=500)
    }
    if set(employees) != set(ids):
        raise ValidationError("One or more selected employees do not belong to the selected company.")
    profiles = EmployeeIndonesiaTaxProfile.objects.filter(
        employee_id__in=ids
    ).select_related("ptkp").in_bulk(field_name="employee_id")
    final_payslips = {}
    for payslip in Payslip.objects.filter(
        employee_id__in=ids,
        company=company,
        period_end__year=tax_year,
        period_end__month=month,
        status__in=FINAL_PAYSLIP_STATUSES,
    ).select_related("employee").order_by("employee_id", "-period_end", "-pk").iterator(chunk_size=500):
        final_payslips.setdefault(payslip.employee_id, payslip)
    summaries = {
        summary.employee_id: summary
        for summary in IndonesiaAnnualTaxSummary.objects.filter(
            employee_id__in=ids,
            company=company,
            tax_year=tax_year,
            status=IndonesiaAnnualTaxSummary.Status.FINALIZED,
        ).select_related("previous_employer_input").iterator(chunk_size=500)
    }
    linked_payslips = defaultdict(list)
    for payslip in Payslip.objects.filter(
        indonesia_annual_tax_summaries__in=summaries.values(),
        employee_id__in=ids,
        company=company,
        period_end__year=tax_year,
        status__in=FINAL_PAYSLIP_STATUSES,
    ).order_by("employee_id", "period_end", "pk").distinct().iterator(chunk_size=500):
        linked_payslips[payslip.employee_id].append(payslip)
    annual_payslips = defaultdict(list)
    for payslip in Payslip.objects.filter(
        employee_id__in=ids,
        company=company,
        period_end__year=tax_year,
        status__in=FINAL_PAYSLIP_STATUSES,
    ).order_by("employee_id", "period_end", "pk").iterator(chunk_size=500):
        annual_payslips[payslip.employee_id].append(payslip)
    source_payslips = {
        employee_id: linked_payslips[employee_id] or annual_payslips[employee_id]
        for employee_id in ids
    }
    for employee_id, final_payslip in final_payslips.items():
        if all(item.pk != final_payslip.pk for item in source_payslips[employee_id]):
            source_payslips[employee_id].append(final_payslip)
    slip_ids = {
        payslip.pk
        for rows in source_payslips.values()
        for payslip in rows
    }
    lines_by_employee = defaultdict(list)
    for line in PayslipLine.objects.filter(payslip_id__in=slip_ids).select_related(
        "salary_component"
    ).order_by("employee_id", "payslip_id", "sequence", "pk").iterator(chunk_size=500):
        lines_by_employee[line.employee_id].append(line)

    errors = []
    plans = []
    for employee_id in ids:
        employee = employees[employee_id]
        summary = summaries.get(employee_id)
        final_payslip = final_payslips.get(employee_id)
        if summary is None or final_payslip is None:
            continue
        profile = profiles.get(employee_id)
        if not employee.identification and not (profile and profile.npwp_no):
            errors.append(f"{employee.name}: enter an NPWP or NIK before generating SPT.")
        previous = summary.previous_employer_input
        if previous and previous.status != previous.Status.CONFIRMED:
            errors.append(f"{employee.name}: Previous Employer Income must be Confirmed.")
        missing_mappings = sorted({
            line.component_code
            for line in lines_by_employee[employee_id]
            if line.salary_component_id and _line_spt_snapshot(line) is None
        })
        if missing_mappings:
            errors.append(
                f"{employee.name}: Salary Component SPT mapping is missing for "
                + ", ".join(missing_mappings)
                + "."
            )
        plans.append({
            "employee": employee,
            "profile": profile,
            "payslip": final_payslip,
            "summary": summary,
            "source_payslips": source_payslips[employee_id],
            "lines": lines_by_employee[employee_id],
        })
    if errors:
        raise ValidationError(errors)
    if not plans:
        raise ValidationError(
            "No selected employee has both a finalized payslip and a finalized annual tax summary."
        )
    return plans


@transaction.atomic
def generate_spt_1721_a1(*, company, tax_year, month, employee_ids, actor):
    if not 1 <= int(month) <= 12:
        raise ValidationError("Month must be between 1 and 12.")
    spt_type = TaxSPTType.objects.get(code=SPT_TYPE_A1_CODE, active=True)
    plans = _collect_generation_plans(company, int(tax_year), int(month), employee_ids)
    brackets = _active_progressive_brackets()
    employee_ids = [plan["employee"].pk for plan in plans]
    sequence, _created = SPTDocumentSequence.objects.select_for_update().get_or_create(
        tax_year=tax_year,
        defaults={"next_value": 1},
    )
    existing = {
        document.employee_id: document
        for document in GeneratedSPT.objects.select_for_update(of=("self",)).filter(
            spt_type=spt_type,
            employee_id__in=employee_ids,
            company=company,
            tax_year=tax_year,
            period_month=month,
        ).iterator(chunk_size=500)
    }
    now = timezone.now()
    new_documents = []
    prepared = []
    for plan in plans:
        employee = plan["employee"]
        document = existing.get(employee.pk)
        if document is None:
            document = GeneratedSPT(
                spt_type=spt_type,
                employee=employee,
                company=company,
                tax_year=tax_year,
                period_month=month,
                document_number=format_document_number(month, tax_year, sequence.next_value),
                payslip=plan["payslip"],
                annual_summary=plan["summary"],
                generated_at=now,
                generated_by=actor,
            )
            sequence.next_value += 1
            new_documents.append(document)
        rows = _row_values(
            plan["summary"],
            plan["payslip"],
            plan["lines"],
            brackets,
        )
        pdf = _render_a1_pdf(
            employee,
            company,
            tax_year,
            month,
            document.document_number,
            rows,
        )
        prepared.append((document, plan, rows, pdf))
    if new_documents:
        GeneratedSPT.objects.bulk_create(new_documents)
        sequence.save(update_fields=["next_value", "updated_at"])
    version_by_document = {
        row["generated_spt_id"]: row["latest"] or 0
        for row in GeneratedSPTVersion.objects.filter(
            generated_spt_id__in=[document.pk for document, _plan, _rows, _pdf in prepared]
        ).order_by().values("generated_spt_id").annotate(latest=Max("version")).iterator(chunk_size=500)
    }
    versions = []
    for document, plan, rows, pdf in prepared:
        document.payslip = plan["payslip"]
        document.annual_summary = plan["summary"]
        document.generated_at = now
        document.generated_by = actor
        document.updated_at = now
        snapshot = {
            "spt_type": SPT_TYPE_A1_CODE,
            "company_id": company.pk,
            "employee_id": document.employee_id,
            "tax_year": int(tax_year),
            "period_month": int(month),
            "document_number": document.document_number,
            "payslip_id": plan["payslip"].pk,
            "annual_summary_id": plan["summary"].pk,
            "source_payslip_ids": [item.pk for item in plan["source_payslips"]],
            "rows": {str(key): str(value) for key, value in rows.items()},
        }
        versions.append(GeneratedSPTVersion(
            generated_spt=document,
            version=version_by_document.get(document.pk, 0) + 1,
            pdf_filename=(
                f"SPT_{SPT_TYPE_A1_CODE}_{tax_year}_{plan['employee'].employee_id}_"
                f"{document.document_number}.pdf"
            ),
            pdf_content=pdf,
            pdf_size=len(pdf),
            source_snapshot=snapshot,
            generated_by=actor,
        ))
    GeneratedSPTVersion.objects.bulk_create(versions)
    for (document, _plan, _rows, _pdf), version in zip(prepared, versions):
        document.current_version = version
    GeneratedSPT.objects.bulk_update(
        [document for document, _plan, _rows, _pdf in prepared],
        ["payslip", "annual_summary", "current_version", "generated_at", "generated_by", "updated_at"],
    )
    return [document for document, _plan, _rows, _pdf in prepared]
