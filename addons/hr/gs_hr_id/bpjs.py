from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db.models import Prefetch
from django.utils import timezone

from modules.hr.models import Payslip, PayslipLine

from .models import IndonesiaPayrollTaxSetting
from .xlsx import Worksheet as _Sheet
from .xlsx import build_xlsx_package, column_name


MAX_BPJS_EMPLOYEES = 500
BPJS_REPORT_TYPES = {
    "ketenagakerjaan": "BPJS Ketenagakerjaan",
    "kesehatan": "BPJS Kesehatan",
}
REPORTABLE_STATUSES = tuple(
    status
    for status, _label in Payslip.Status.choices
    if status != Payslip.Status.CANCELLED
)
TK_COMPONENT_CODES = {
    "upah": ("BASIC",),
    "rapel": ("RAPEL", "RAPEL_ALW1"),
    "jkk": ("JKK",),
    "jkm": ("JKM",),
    "jht_co": ("JHT_CO",),
    "jht_emp": ("JHT_EMP",),
    "jp_co": ("JP_CO",),
    "jp_emp": ("JP_EMP",),
}
TK_LOGICAL_COLUMNS = (
    ("no", "A", "B"),
    ("bpjs_tk_no", "C", "H"),
    ("identity_no", "I", "Q"),
    ("employee_name", "R", "AF"),
    ("birthday", "AG", "AL"),
    ("upah", "AM", "AR"),
    ("rapel", "AS", "AX"),
    ("total_upah_rapel", "AY", "BD"),
    ("jkk", "BE", "BJ"),
    ("jkm", "BK", "BP"),
    ("jht_co", "BQ", "BV"),
    ("jht_emp", "BW", "CB"),
    ("jp_co", "CC", "CH"),
    ("jp_emp", "CI", "CN"),
    ("jumlah_iuran", "CO", "CT"),
)
TK_HEADER_RANGES = (
    ("A12:B13", "No"),
    ("C12:H13", "Nomor Peserta"),
    ("I12:Q13", "Nomor Induk Kependudukan\n(NIK)/Paspor (bagi TK Asing)"),
    ("R12:AF13", "Nama Pekerja"),
    ("AG12:AL13", "Tanggal Lahir"),
    ("AM12:AR13", "Upah\n(Rp)"),
    ("AS12:AX13", "Rapel\n(Rp)"),
    ("AY12:BD13", "Total\n(Upah + Rapel)\n(Rp)"),
    ("BE12:BJ13", "Iuran JKK (Rp)\n(.....%)**"),
    ("BK12:BP13", "Iuran JKM (Rp)\n(0.3%)"),
    ("BQ12:CB12", "Iuran JHT (Rp)"),
    ("BQ13:BV13", "Pemberi Kerja (3.7%)"),
    ("BW13:CB13", "Pekerja (2%)"),
    ("CC12:CN12", "Iuran JP (Rp)"),
    ("CC13:CH13", "Pemberi Kerja (2%)"),
    ("CI13:CN13", "Pekerja (1%)"),
    ("CO12:CT13", "Jumlah Iuran (Rp)"),
)
TK_HEADER_CODES = (
    ("A14:B14", "a"), ("C14:H14", "b"), ("I14:Q14", "c"),
    ("R14:AF14", "d"), ("AG14:AL14", "e"), ("AM14:AR14", "f"),
    ("AS14:AX14", "g"), ("AY14:BD14", "h = f + g"),
    ("BE14:BJ14", "i"), ("BK14:BP14", "j"), ("BQ14:BV14", "k"),
    ("BW14:CB14", "l"), ("CC14:CH14", "m"), ("CI14:CN14", "n"),
    ("CO14:CT14", "o=i+j+k+l+m+n"),
)
TK_AMOUNT_KEYS = frozenset({
    "upah", "rapel", "total_upah_rapel", "jkk", "jkm", "jht_co",
    "jht_emp", "jp_co", "jp_emp", "jumlah_iuran",
})
HEALTH_COLUMNS = (
    ("no", "NO", 8.43),
    ("employee_name", "Nama Lengkap", 22.46),
    ("gapok_pensiunan", "Gapok/ Pensiunan", 19.53),
    ("tunjangan_tetap", "Tunjangan Tetap", 19.53),
    ("total_gaji", "Total Gaji", 22.46),
    ("dasar_iuran", "Dasar Perhitungan Iuran", 22.46),
    ("iuran_perusahaan", "Perusahaan (4%)", 19.53),
    ("iuran_pegawai", "Pegawai [1%]", 19.53),
    ("total_iuran", "Total Iuran", 19.53),
    ("kelas_rawat", "Kelas Rawat", 19.53),
)
HEALTH_HEADER_CODES = ("1", "2", "3", "4", "5 = 3+4", "6", "7 = 6*4%", "8 = 6*1%", "9 = 7+8", "10")
HEALTH_AMOUNT_KEYS = frozenset({
    "gapok_pensiunan", "tunjangan_tetap", "total_gaji", "dasar_iuran",
    "iuran_perusahaan", "iuran_pegawai", "total_iuran",
})


BPJS_STYLES = b'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<fonts count="7"><font><sz val="11"/><name val="Calibri"/></font><font><sz val="10"/><name val="Arial"/></font><font><b/><color rgb="FFFFFFFF"/><sz val="9"/><name val="Arial"/></font><font><b/><color rgb="FF000000"/><sz val="15"/><name val="Arial"/></font><font><b/><sz val="12.5"/><name val="Arial"/></font><font><b/><sz val="10"/><name val="Arial"/></font><font><sz val="7.5"/><name val="Arial"/></font></fonts>
<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="00008000"/><bgColor indexed="64"/></patternFill></fill></fills>
<borders count="4"><border><left/><right/><top/><bottom/><diagonal/></border><border><left style="thin"><color auto="1"/></left><right style="thin"><color auto="1"/></right><top style="thin"><color auto="1"/></top><bottom style="thin"><color auto="1"/></bottom><diagonal/></border><border><left style="thin"><color auto="1"/></left><right style="thin"><color auto="1"/></right><top/><bottom style="thin"><color auto="1"/></bottom><diagonal/></border><border><left/><right/><top/><bottom style="thin"><color auto="1"/></bottom><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="14"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="3" fillId="0" borderId="0" xfId="0" applyFont="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf><xf numFmtId="0" fontId="2" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf><xf numFmtId="0" fontId="1" fillId="0" borderId="1" xfId="0" applyFont="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="bottom"/></xf><xf numFmtId="0" fontId="1" fillId="0" borderId="1" xfId="0" applyFont="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="bottom"/></xf><xf numFmtId="0" fontId="1" fillId="0" borderId="1" xfId="0" applyFont="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="bottom"/></xf><xf numFmtId="14" fontId="1" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="bottom"/></xf><xf numFmtId="0" fontId="2" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="bottom"/></xf><xf numFmtId="0" fontId="5" fillId="0" borderId="1" xfId="0" applyFont="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="bottom"/></xf><xf numFmtId="0" fontId="5" fillId="0" borderId="1" xfId="0" applyFont="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="bottom"/></xf><xf numFmtId="0" fontId="4" fillId="0" borderId="1" xfId="0" applyFont="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf><xf numFmtId="0" fontId="6" fillId="0" borderId="0" xfId="0" applyFont="1" applyAlignment="1"><alignment horizontal="left" vertical="bottom"/></xf><xf numFmtId="0" fontId="1" fillId="0" borderId="2" xfId="0" applyFont="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="bottom"/></xf><xf numFmtId="14" fontId="1" fillId="0" borderId="3" xfId="0" applyNumberFormat="1" applyFont="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="bottom"/></xf></cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'''


def _amount(value):
    try:
        return Decimal(str(value or 0)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0.00")


def _format_amount(value):
    return f"{_amount(value):,.2f}"


def _selected_employees(*, company, employee_ids):
    employee_model = Payslip._meta.get_field("employee").remote_field.model
    selected_ids = sorted({int(employee_id) for employee_id in employee_ids})
    if not selected_ids:
        raise ValidationError("Select at least one employee for the BPJS report.")
    if len(selected_ids) > MAX_BPJS_EMPLOYEES:
        raise ValidationError(f"Select at most {MAX_BPJS_EMPLOYEES} employees per BPJS report.")
    employees = list(
        employee_model.objects.filter(company=company, pk__in=selected_ids)
        .select_related("indonesia_tax_profile")
        .order_by("name", "pk")
    )
    if len(employees) != len(selected_ids):
        raise ValidationError("Every selected employee must belong to the selected company.")
    return employees


def _matching_payslips(*, company, period, month_line, employees):
    lines = PayslipLine.objects.only(
        "id", "payslip_id", "component_code", "component_category", "amount"
    ).order_by("sequence", "pk")
    return list(
        Payslip.objects.filter(
            company=company,
            period=period,
            employee_id__in=[employee.pk for employee in employees],
            period_end__year=month_line.year,
            period_end__month=month_line.month,
            status__in=REPORTABLE_STATUSES,
        )
        .select_related("employee__indonesia_tax_profile")
        .prefetch_related(Prefetch("lines", queryset=lines))
        .order_by("employee__name", "employee_id", "pk")[:MAX_BPJS_EMPLOYEES]
    )


def _validated_sources(*, company, period, month_line, employee_ids):
    if period.company_id != company.pk or month_line.period_id != period.pk:
        raise ValidationError("The selected Report Month must belong to the company Payslip Period.")
    employees = _selected_employees(company=company, employee_ids=employee_ids)
    payslips = _matching_payslips(
        company=company,
        period=period,
        month_line=month_line,
        employees=employees,
    )
    found = {payslip.employee_id for payslip in payslips}
    missing = sorted(employee.name for employee in employees if employee.pk not in found)
    if missing:
        raise ValidationError(
            "No generated Employee Payslip data found for: " + ", ".join(missing) + "."
        )
    return payslips


def _tk_row(payslip):
    totals = dict.fromkeys(TK_COMPONENT_CODES, Decimal("0.00"))
    for line in payslip.lines.all():
        code = (line.component_code or "").strip().upper()
        for key, codes in TK_COMPONENT_CODES.items():
            if code in codes:
                totals[key] += _amount(line.amount)
    employee = payslip.employee
    profile = getattr(employee, "indonesia_tax_profile", None)
    total_contribution = sum(
        (totals[key] for key in ("jkk", "jkm", "jht_co", "jht_emp", "jp_co", "jp_emp")),
        Decimal("0.00"),
    )
    return {
        "bpjs_tk_no": profile.bpjs_tk_no if profile else "",
        "identity_no": employee.identification or employee.passport or "",
        "employee_name": employee.name or "",
        "birthday": employee.birth_date or "",
        **totals,
        "total_upah_rapel": totals["upah"] + totals["rapel"],
        "jumlah_iuran": total_contribution,
    }


def _health_class(total_contribution):
    value = _amount(total_contribution)
    if value >= Decimal("150000"):
        return 1
    if value >= Decimal("100000"):
        return 2
    return 3


def _health_row(payslip, contribution_limit):
    values = {
        "gapok_pensiunan": Decimal("0.00"),
        "tunjangan_tetap": Decimal("0.00"),
        "iuran_perusahaan": Decimal("0.00"),
        "iuran_pegawai": Decimal("0.00"),
    }
    for line in payslip.lines.all():
        code = (line.component_code or "").strip().upper()
        category = (line.component_category or "").strip().lower()
        amount = _amount(line.amount)
        if code == "BASIC":
            values["gapok_pensiunan"] += amount
        if category == "allowance":
            values["tunjangan_tetap"] += amount
        if code == "BPJS_KES_CO":
            values["iuran_perusahaan"] += amount
        if code == "BPJS_KES_EMP":
            values["iuran_pegawai"] += amount
    total_salary = values["gapok_pensiunan"] + values["tunjangan_tetap"]
    total_contribution = values["iuran_perusahaan"] + values["iuran_pegawai"]
    return {
        "employee_name": payslip.employee.name or "",
        **values,
        "total_gaji": total_salary,
        "dasar_iuran": min(total_salary, contribution_limit),
        "total_iuran": total_contribution,
        "kelas_rawat": _health_class(total_contribution),
    }


def build_bpjs_rows(*, report_type, company, period, month_line, employee_ids):
    if report_type not in BPJS_REPORT_TYPES:
        raise ValidationError("Unsupported BPJS report type.")
    payslips = _validated_sources(
        company=company,
        period=period,
        month_line=month_line,
        employee_ids=employee_ids,
    )
    if report_type == "ketenagakerjaan":
        return [_tk_row(payslip) for payslip in payslips]
    try:
        contribution_limit = _amount(
            IndonesiaPayrollTaxSetting.objects.only("bpjs_kesehatan_limit").get(
                company=company,
                active=True,
            ).bpjs_kesehatan_limit
        )
    except IndonesiaPayrollTaxSetting.DoesNotExist as error:
        raise ValidationError(
            "Configure an active Indonesia Payroll Tax Setting for the selected company."
        ) from error
    if contribution_limit <= 0:
        raise ValidationError("Configure a positive BPJS Kesehatan Limit for the selected company.")
    return [_health_row(payslip, contribution_limit) for payslip in payslips]


def _tk_sheet(*, company_name, year, month, rows):
    heights = {row: 12.75 for row in (2, 3, 4, 5, 8, 9, 10, 12, 13, 14)}
    sheet = _Sheet(widths=[2.99] * 98, heights=heights)
    sheet.merge("Y2:BY5", "LAPORAN RINCIAN IURAN PEKERJA", 1)
    sheet.merge("CJ2:CR5", "Formulir 2\nBPJS Ketenagakerjaaan", 10)
    sheet.merge("B8:I8", "NPP", 11)
    sheet.merge("B9:I9", "", 12)
    sheet.merge("M8:BI8", "Nama Pemberi Kerja/Wadah/Mitra", 11)
    sheet.merge("BK8:CE8", "Nama Unit Kerja / Kesatuan", 11)
    sheet.merge("CK8:CQ8", "Periode Laporan", 11)
    sheet.merge("M9:BI9", company_name, 12)
    sheet.merge("BK9:CE9", "=FALSE()", 12, "formula")
    sheet.merge("CK9:CL9", month, 3)
    sheet.merge("CN9:CQ9", str(year), 3)
    sheet.merge("CK10:CL10", "bulan", 11)
    sheet.merge("CN10:CQ10", "tahun", 11)
    for reference, value in TK_HEADER_RANGES:
        sheet.merge(reference, value, 2)
    for reference, value in TK_HEADER_CODES:
        sheet.merge(reference, value, 3)
    totals = dict.fromkeys(TK_AMOUNT_KEYS, Decimal("0.00"))
    for offset, row in enumerate(rows):
        row_number = 15 + offset
        sheet.heights[row_number] = 12.75
        row_values = {**row, "no": offset + 1}
        for key in totals:
            totals[key] += _amount(row.get(key))
        for key, start, end in TK_LOGICAL_COLUMNS:
            value = row_values.get(key, "")
            style = 4
            if key == "no":
                style = 3
            elif key == "birthday":
                style = 6
            elif key in TK_AMOUNT_KEYS:
                value = _format_amount(value)
                style = 5
            sheet.merge(f"{start}{row_number}:{end}{row_number}", value, style)
    total_row = 15 + len(rows)
    sheet.heights[total_row] = 12.75
    sheet.merge(f"A{total_row}:AL{total_row}", "Total Seluruhnya", 2)
    for key, start, end in TK_LOGICAL_COLUMNS:
        if key in TK_AMOUNT_KEYS:
            sheet.merge(f"{start}{total_row}:{end}{total_row}", _format_amount(totals[key]), 5)
    for offset, label in enumerate((
        "Kompensasi Kekurangan atau Kelebihan Iuran untuk Bulan atau Tahun sebelumnya",
        "Denda",
    ), start=1):
        row_number = total_row + offset
        sheet.heights[row_number] = 12.75
        sheet.merge(f"AG{row_number}:CN{row_number}", label, 7)
        sheet.merge(f"CO{row_number}:CT{row_number}", "", 5)
    note_row = max(26, total_row + 9)
    for row_number in (note_row, note_row + 1, note_row + 2, note_row + 3, note_row + 4, note_row + 8, note_row + 9):
        sheet.heights[row_number] = 12.75
    sheet.merge(f"B{note_row}:F{note_row}", "Keterangan", 11)
    sheet.merge(f"B{note_row + 1}:C{note_row + 1}", "*)", 11)
    sheet.merge(
        f"D{note_row + 1}:BX{note_row + 1}",
        "Isian formulir ini dapat disampaikan kepada BPJS Ketenagakerjaaan dalam bentuk media elektronik (softcopy) ataupun hasil cetakan dari sistem penggajian perusahaan peserta yang bersangkutan, dengan aturan / format yang sesuai dengan ketentuan BPJS Ketenagakerjaaan.",
        11,
    )
    sheet.merge(f"D{note_row + 2}:BX{note_row + 2}", "Apabila jumlah pekerja melebihi kolom diatas, maka dapat dijadikan lampiran berikutnya.", 11)
    sheet.merge(f"CI{note_row + 2}:CM{note_row + 2}", timezone.localdate(), 13)
    sheet.merge(f"BY{note_row + 2}:CG{note_row + 2}", "", 13)
    sheet.merge(f"B{note_row + 3}:C{note_row + 3}", "**)", 11)
    sheet.merge(f"D{note_row + 3}:BX{note_row + 3}", "Diisi sesuai dengan tingkat resiko lingkungan kerja.", 11)
    sheet.merge(f"B{note_row + 4}:BX{note_row + 4}", "Tanda tangan tidak diwajibkan untuk pendaftaran secara elektronik/digital.", 11)
    sheet.merge(f"BY{note_row + 8}:CT{note_row + 8}", "(Nama dan Tanda Tangan Pimpinan/Penanggungjawab Badan Usaha/Instansi/Asosiasi/Mitra)", 11)
    sheet.merge(f"BY{note_row + 9}:CT{note_row + 9}", "Jabatan: ", 11)
    return sheet.to_xml()


def _health_sheet(rows):
    heights = {row: 14.4 for row in range(1, 8)}
    heights[1] = 22
    sheet = _Sheet(
        widths=[width for _key, _label, width in HEALTH_COLUMNS],
        heights=heights,
        freeze_pane="A6",
        orientation="landscape",
    )
    sheet.merge("A1:J1", "Perhitungan Iuran BPJS", 1)
    sheet.merge("A2:A4", "NO", 2)
    sheet.merge("B2:F2", "Identitas Peserta", 2)
    sheet.merge("G2:I3", "Iuran BPJS Pegawai BUMN/BUMD/Swasta/Badan Lain", 2)
    sheet.merge("J2:J4", "Kelas Rawat", 2)
    sheet.merge("B3:B4", "Nama Lengkap", 2)
    sheet.merge("C3:F3", "Pegawai BUMN/BUMD/Swasta/Badan Lain", 2)
    for column, (_key, label, _width) in enumerate(HEALTH_COLUMNS[2:6], start=3):
        sheet.cell(f"{column_name(column)}4", label, 2)
    for column, (_key, label, _width) in enumerate(HEALTH_COLUMNS[6:9], start=7):
        sheet.cell(f"{column_name(column)}4", label, 2)
    for column, code in enumerate(HEALTH_HEADER_CODES, start=1):
        sheet.cell(f"{column_name(column)}5", code, 2)
    for offset, row in enumerate(rows):
        row_number = 6 + offset
        sheet.heights[row_number] = 14.4
        values = {**row, "no": offset + 1}
        for column, (key, _label, _width) in enumerate(HEALTH_COLUMNS, start=1):
            value = values.get(key, "")
            style = 4
            if key in HEALTH_AMOUNT_KEYS:
                value = _format_amount(value)
                style = 5
            elif key in {"no", "kelas_rawat"}:
                style = 3
            sheet.cell(f"{column_name(column)}{row_number}", value, style)
    total_row = 6 + len(rows)
    sheet.heights[total_row] = 14.4
    sheet.merge(f"A{total_row}:F{total_row}", "Jumlah Seluruhnya", 8)
    for column, key in ((7, "iuran_perusahaan"), (8, "iuran_pegawai"), (9, "total_iuran")):
        total = sum((_amount(row.get(key)) for row in rows), Decimal("0.00"))
        sheet.cell(f"{column_name(column)}{total_row}", _format_amount(total), 9)
    sheet.cell(f"J{total_row}", "", 8)
    return sheet.to_xml()


def build_bpjs_export(*, report_type, company, period, month_line, employee_ids):
    rows = build_bpjs_rows(
        report_type=report_type,
        company=company,
        period=period,
        month_line=month_line,
        employee_ids=employee_ids,
    )
    if report_type == "ketenagakerjaan":
        data = build_xlsx_package(
            sheet_name="BPJS Ketenagakerjaan Report",
            sheet_xml=_tk_sheet(
                company_name=company.name,
                year=month_line.year,
                month=month_line.month,
                rows=rows,
            ),
            styles_xml=BPJS_STYLES,
        )
        filename = f"BPJS_Ketenagakerjaan_Report_{month_line.year}_{month_line.month:02d}.xlsx"
    else:
        data = build_xlsx_package(
            sheet_name="Report BPJS Kesehatan",
            sheet_xml=_health_sheet(rows),
            styles_xml=BPJS_STYLES,
        )
        filename = f"BPJS_Kesehatan_Report_{month_line.year}_{month_line.month:02d}.xlsx"
    return {
        "data": data,
        "filename": filename,
        "content_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "rows": rows,
    }
