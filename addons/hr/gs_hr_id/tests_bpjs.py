from datetime import date
from decimal import Decimal
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.models import Company, Employee
from modules.hr.models import PayrollPeriod, PayrollPeriodLine, Payslip, PayslipLine

from .bpjs import build_bpjs_export, build_bpjs_rows
from .models import EmployeeIndonesiaTaxProfile, IndonesiaPayrollTaxSetting


class BpjsReportTests(TestCase):
    year = 2091
    month = 6
    xlsx_namespace = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}

    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(
            code="BPJS-ID",
            name="BPJS Indonesia",
            currency="IDR",
        )
        cls.period = PayrollPeriod.objects.create(
            company=cls.company,
            name="BPJS 2091",
            code="BPJS-2091",
            date_start=date(cls.year, 1, 1),
            date_end=date(cls.year, 12, 31),
            cutoff_date=date(cls.year, 12, 31),
            status=PayrollPeriod.Status.OPEN,
        )
        cls.month_line = PayrollPeriodLine.objects.create(
            period=cls.period,
            year=cls.year,
            month=cls.month,
            date_start=date(cls.year, cls.month, 1),
            date_end=date(cls.year, cls.month, 30),
            status=PayrollPeriodLine.Status.OPEN,
        )
        cls.setting = IndonesiaPayrollTaxSetting.objects.create(
            company=cls.company,
            bpjs_kesehatan_limit=Decimal("12000000"),
        )
        cls.actor = get_user_model().objects.create_superuser(
            username="bpjs-admin",
            email="bpjs-admin@example.test",
            password="safe-test-password",
        )

    def _employee(self, suffix):
        employee = Employee.objects.create(
            company=self.company,
            employee_id=f"BPJS-{suffix}",
            name=f"BPJS Employee {suffix}",
            identification=f"NIK-{suffix}",
            passport=f"PASS-{suffix}",
            birth_date=date(1990, 2, 3),
            join_date=date(2080, 1, 1),
        )
        EmployeeIndonesiaTaxProfile.objects.create(
            employee=employee,
            bpjs_tk_no=f"TK-{suffix}",
            bpjs_kesehatan_no=f"KES-{suffix}",
        )
        return employee

    def _payslip(self, employee, suffix):
        return Payslip.objects.create(
            employee=employee,
            company=self.company,
            period=self.period,
            number=f"BPJS/PS/{suffix}",
            period_start=date(self.year, self.month, 1),
            period_end=date(self.year, self.month, 30),
            status=Payslip.Status.FINALIZED,
        )

    def _line(self, payslip, code, amount, category=""):
        return PayslipLine.objects.create(
            payslip=payslip,
            employee=payslip.employee,
            component_code=code,
            name=code,
            line_group=PayslipLine.LineGroup.EARNING,
            component_category=category,
            amount=Decimal(str(amount)),
        )

    def _xlsx_parts(self, data):
        with ZipFile(BytesIO(data)) as archive:
            workbook = ET.fromstring(archive.read("xl/workbook.xml"))
            sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
            styles = ET.fromstring(archive.read("xl/styles.xml"))
        return workbook, sheet, styles

    def _cell_values(self, sheet):
        values = {}
        for cell in sheet.findall(".//x:c", self.xlsx_namespace):
            reference = cell.attrib["r"]
            formula = cell.find("x:f", self.xlsx_namespace)
            if formula is not None:
                values[reference] = f"={formula.text}"
                continue
            if cell.attrib.get("t") == "inlineStr":
                values[reference] = "".join(
                    node.text or ""
                    for node in cell.findall(".//x:t", self.xlsx_namespace)
                )
                continue
            value = cell.find("x:v", self.xlsx_namespace)
            values[reference] = value.text if value is not None else ""
        return values

    def test_ketenagakerjaan_rows_and_workbook_match_hmx_contract(self):
        employee = self._employee("TK")
        payslip = self._payslip(employee, "TK")
        for code, amount in (
            ("BASIC", "1000000"), ("RAPEL", "100000"), ("RAPEL_ALW1", "50000"),
            ("JKK", "20000"), ("JKM", "3000"), ("JHT_CO", "37000"),
            ("JHT_EMP", "20000"), ("JP_CO", "20000"), ("JP_EMP", "10000"),
        ):
            self._line(payslip, code, amount)

        export = build_bpjs_export(
            report_type="ketenagakerjaan",
            company=self.company,
            period=self.period,
            month_line=self.month_line,
            employee_ids=[employee.pk],
        )

        self.assertEqual(export["filename"], "BPJS_Ketenagakerjaan_Report_2091_06.xlsx")
        row = export["rows"][0]
        self.assertEqual(row["bpjs_tk_no"], "TK-TK")
        self.assertEqual(row["identity_no"], "NIK-TK")
        self.assertEqual(row["total_upah_rapel"], Decimal("1150000.00"))
        self.assertEqual(row["jumlah_iuran"], Decimal("110000.00"))
        workbook, sheet, _styles = self._xlsx_parts(export["data"])
        sheet_name = workbook.find(".//x:sheet", self.xlsx_namespace).attrib["name"]
        self.assertEqual(sheet_name, "BPJS Ketenagakerjaan Report")
        values = self._cell_values(sheet)
        self.assertEqual(values["Y2"], "LAPORAN RINCIAN IURAN PEKERJA")
        self.assertEqual(values["CJ2"], "Formulir 2\nBPJS Ketenagakerjaaan")
        self.assertEqual(values["M9"], self.company.name)
        self.assertEqual(values["BK9"], "=FALSE()")
        self.assertEqual(values["CK9"], "6")
        self.assertEqual(values["CN9"], "2091")
        self.assertEqual(values["C15"], "TK-TK")
        self.assertEqual(values["I15"], "NIK-TK")
        self.assertEqual(values["AM15"], "1,000,000.00")
        self.assertEqual(values["AS15"], "150,000.00")
        self.assertEqual(values["AY15"], "1,150,000.00")
        self.assertEqual(values["CO15"], "110,000.00")
        merges = {node.attrib["ref"] for node in sheet.findall(".//x:mergeCell", self.xlsx_namespace)}
        self.assertIn("A15:B15", merges)
        self.assertIn("CJ2:CR5", merges)

    def test_kesehatan_rows_and_workbook_exclude_private_identifiers(self):
        employee = self._employee("KES")
        payslip = self._payslip(employee, "KES")
        self._line(payslip, " basic ", "10000000", "basic")
        self._line(payslip, "ALW_FIX", "2000000", "allowance")
        self._line(payslip, "ALW_CASE", "300000", "Allowance")
        self._line(payslip, "BPJS_KES_CO", "480000", "contribution")
        self._line(payslip, "BPJS_KES_EMP", "120000", "deduction")

        export = build_bpjs_export(
            report_type="kesehatan",
            company=self.company,
            period=self.period,
            month_line=self.month_line,
            employee_ids=[employee.pk],
        )

        self.assertEqual(export["filename"], "BPJS_Kesehatan_Report_2091_06.xlsx")
        row = export["rows"][0]
        self.assertEqual(row["total_gaji"], Decimal("12300000.00"))
        self.assertEqual(row["dasar_iuran"], Decimal("12000000.00"))
        self.assertEqual(row["total_iuran"], Decimal("600000.00"))
        self.assertEqual(row["kelas_rawat"], 1)
        workbook, sheet, styles = self._xlsx_parts(export["data"])
        sheet_name = workbook.find(".//x:sheet", self.xlsx_namespace).attrib["name"]
        self.assertEqual(sheet_name, "Report BPJS Kesehatan")
        values = self._cell_values(sheet)
        self.assertEqual(values["A1"], "Perhitungan Iuran BPJS")
        self.assertEqual(values["G2"], "Iuran BPJS Pegawai BUMN/BUMD/Swasta/Badan Lain")
        self.assertEqual(values["F4"], "Dasar Perhitungan Iuran")
        self.assertEqual(values["B6"], employee.name)
        self.assertEqual(values["C6"], "10,000,000.00")
        self.assertEqual(values["D6"], "2,300,000.00")
        self.assertEqual(values["F6"], "12,000,000.00")
        self.assertEqual(values["I6"], "600,000.00")
        self.assertEqual(values["J6"], "1")
        all_values = " ".join(values.values())
        self.assertNotIn(employee.identification, all_values)
        self.assertNotIn("KES-KES", all_values)
        green_fill = styles.find(".//x:fills/x:fill[3]/x:patternFill/x:fgColor", self.xlsx_namespace)
        self.assertEqual(green_fill.attrib["rgb"], "00008000")

    def test_validation_reports_missing_payslips_setting_and_limit(self):
        missing = self._employee("MISSING")
        with self.assertRaisesRegex(ValidationError, "No generated Employee Payslip data found"):
            build_bpjs_rows(
                report_type="ketenagakerjaan",
                company=self.company,
                period=self.period,
                month_line=self.month_line,
                employee_ids=[missing.pk],
            )
        payslip = self._payslip(missing, "MISSING")
        self._line(payslip, "BASIC", "5000000")
        self.setting.active = False
        self.setting.save(update_fields=["active", "updated_at"])
        with self.assertRaisesRegex(ValidationError, "Indonesia Payroll Tax Setting"):
            build_bpjs_rows(
                report_type="kesehatan",
                company=self.company,
                period=self.period,
                month_line=self.month_line,
                employee_ids=[missing.pk],
            )
        self.setting.active = True
        self.setting.bpjs_kesehatan_limit = 0
        self.setting.save(update_fields=["active", "bpjs_kesehatan_limit", "updated_at"])
        with self.assertRaisesRegex(ValidationError, "positive BPJS Kesehatan Limit"):
            build_bpjs_rows(
                report_type="kesehatan",
                company=self.company,
                period=self.period,
                month_line=self.month_line,
                employee_ids=[missing.pk],
            )

    def test_kelas_rawat_thresholds(self):
        expected = (("150000", 1), ("100000", 2), ("99999.99", 3))
        for index, (total, health_class) in enumerate(expected):
            employee = self._employee(f"CLASS-{index}")
            payslip = self._payslip(employee, f"CLASS-{index}")
            self._line(payslip, "BASIC", "5000000", "basic")
            self._line(payslip, "BPJS_KES_CO", total, "contribution")
            rows = build_bpjs_rows(
                report_type="kesehatan",
                company=self.company,
                period=self.period,
                month_line=self.month_line,
                employee_ids=[employee.pk],
            )
            self.assertEqual(rows[0]["kelas_rawat"], health_class)

    def test_query_count_does_not_grow_with_employee_count(self):
        employees = []
        for index in range(5):
            employee = self._employee(f"QUERY-{index}")
            payslip = self._payslip(employee, f"QUERY-{index}")
            self._line(payslip, "BASIC", "5000000", "basic")
            self._line(payslip, "BPJS_KES_CO", "200000", "contribution")
            employees.append(employee)

        def query_count(selected):
            with CaptureQueriesContext(connection) as queries:
                build_bpjs_rows(
                    report_type="kesehatan",
                    company=self.company,
                    period=self.period,
                    month_line=self.month_line,
                    employee_ids=[employee.pk for employee in selected],
                )
            return len(queries)

        self.assertEqual(query_count(employees[:1]), query_count(employees))

    def test_scoped_view_downloads_xlsx(self):
        employee = self._employee("VIEW")
        payslip = self._payslip(employee, "VIEW")
        self._line(payslip, "BASIC", "5000000")
        self.client.force_login(self.actor)

        response = self.client.post(
            reverse("gs_hr_id_export_bpjs", args=["ketenagakerjaan"]),
            {
                "report_type": "ketenagakerjaan",
                "company": self.company.pk,
                "period": self.period.pk,
                "month_line": self.month_line.pk,
                "employees": [employee.pk],
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        self.assertIn("BPJS_Ketenagakerjaan_Report_2091_06.xlsx", response["Content-Disposition"])
        with ZipFile(BytesIO(response.content)) as archive:
            self.assertIn("xl/worksheets/sheet1.xml", archive.namelist())
