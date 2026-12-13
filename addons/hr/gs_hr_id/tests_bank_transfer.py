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
from modules.hr.models import (
    EmployeeBankAccount,
    PayrollPeriod,
    PayrollPeriodLine,
    Payslip,
    PayslipLine,
)

from .bank_transfer import (
    build_bank_transfer_rows,
    generate_bank_transfer_export,
    verified_export_content,
)
from .models import PayrollBankTransferExport, PayrollBankTransferSourceAccount


class PayrollBankTransferTests(TestCase):
    year = 2091
    month = 8
    namespace = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}

    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(
            code="BT-ID",
            name="Bank Transfer Indonesia",
            currency="IDR",
            email="payroll@example.test",
        )
        cls.period = PayrollPeriod.objects.create(
            company=cls.company,
            name="Bank Transfer 2091",
            code="BT-2091",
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
            date_end=date(cls.year, cls.month, 31),
            status=PayrollPeriodLine.Status.OPEN,
        )
        cls.source_bni = PayrollBankTransferSourceAccount.objects.create(
            company=cls.company,
            bank_key="bni",
            bank_name="Bank Negara Indonesia",
            bic="BNINIDJA",
            account_number="8888000011112222",
            account_holder=cls.company.name,
        )
        cls.source_mandiri = PayrollBankTransferSourceAccount.objects.create(
            company=cls.company,
            bank_key="mandiri",
            bank_name="Bank Mandiri",
            bic="BMRIIDJA",
            account_number="9999000011112222",
            account_holder=cls.company.name,
        )
        cls.actor = get_user_model().objects.create_superuser(
            username="bank-transfer-admin",
            email="bank-transfer-admin@example.test",
            password="safe-test-password",
        )

    def _employee(self, suffix, name=None):
        return Employee.objects.create(
            company=self.company,
            employee_id=f"BT-{suffix}",
            name=name or f"Bank Employee {suffix}",
            email=f"{suffix.lower()}@example.test",
            join_date=date(2080, 1, 1),
        )

    def _account(self, employee, bank_name, number, *, bic="", holder="", primary=True):
        return EmployeeBankAccount.objects.create(
            employee=employee,
            bank_name=bank_name,
            bic=bic,
            account_number=number,
            account_holder=holder or employee.name,
            primary=primary,
        )

    def _payslip(self, employee, suffix, amount="8080000"):
        payslip = Payslip.objects.create(
            employee=employee,
            company=self.company,
            period=self.period,
            number=f"BT/PS/{suffix}",
            period_start=date(self.year, self.month, 1),
            period_end=date(self.year, self.month, 31),
            status=Payslip.Status.FINALIZED,
        )
        PayslipLine.objects.create(
            payslip=payslip,
            employee=employee,
            component_code="THP",
            name="Take Home Pay",
            line_group=PayslipLine.LineGroup.TAKE_HOME_PAY,
            payslip_category="take_home_pay",
            amount=Decimal(amount),
        )
        return payslip

    def _generate(self, bank_key, employees, **overrides):
        values = {
            "bank_key": bank_key,
            "company": self.company,
            "period": self.period,
            "month_line": self.month_line,
            "employee_ids": [employee.pk for employee in employees],
            "source_bank_account": None,
            "transfer_date": date(2026, 8, 4),
            "remark": "",
            "bni_file_name": "",
            "actor": self.actor,
        }
        values.update(overrides)
        return generate_bank_transfer_export(**values)

    def _xlsx(self, export):
        archive = ZipFile(BytesIO(verified_export_content(export)))
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        names = [node.attrib["name"] for node in workbook.findall(".//x:sheet", self.namespace)]
        sheets = [
            ET.fromstring(archive.read(f"xl/worksheets/sheet{index}.xml"))
            for index in range(1, len(names) + 1)
        ]
        archive.close()
        return names, sheets

    def _values(self, sheet):
        values = {}
        for cell in sheet.findall(".//x:c", self.namespace):
            reference = cell.attrib["r"]
            if cell.attrib.get("t") == "inlineStr":
                values[reference] = "".join(
                    node.text or "" for node in cell.findall(".//x:t", self.namespace)
                )
            else:
                node = cell.find("x:v", self.namespace)
                values[reference] = node.text if node is not None else ""
        return values

    def test_bca_export_matches_hmx_layout_and_creates_immutable_audit(self):
        employee = self._employee("BCA", "Abdul Rojak")
        self._account(employee, "Bank CIMB Niaga", "2817362817", bic="BNIAIDJA")
        self._payslip(employee, "BCA")

        export = self._generate("bca", [employee])

        self.assertEqual(export.filename, "BCA Transfer.xlsx")
        self.assertEqual(export.serializer_key, "bca_hm3_excel_v1")
        self.assertEqual(export.total_records, 1)
        self.assertEqual(export.total_amount, Decimal("8080000.00"))
        self.assertEqual(export.file_size, len(bytes(export.file_content)))
        line = export.lines.get()
        self.assertTrue(line.account_number.endswith("2817"))
        self.assertNotEqual(line.account_number, "2817362817")
        names, sheets = self._xlsx(export)
        self.assertEqual(names, ["Data", "Kode Bank", "Legend"])
        values = self._values(sheets[0])
        self.assertEqual(
            [values[f"{column}1"] for column in "ABCDEFGHIJ"],
            [
                "Trx ID", "Transfer Type", "Credited Account", "Receiver Name", "Amount",
                "NIP", "Remark", "Swift Code", "Cust Type", "Cust Residence",
            ],
        )
        self.assertEqual(values["B2"], "LLG")
        self.assertEqual(values["C2"], "2817362817")
        self.assertEqual(values["E2"], "8080000.00")
        self.assertEqual(values["F2"], f"EMP-{employee.pk:04d}")
        export.filename = "changed.xlsx"
        with self.assertRaisesRegex(ValidationError, "immutable"):
            export.save()

    def test_bni_routes_inhouse_and_kliring_sheets(self):
        inhouse = self._employee("BNI")
        clearing = self._employee("BNI-CLEAR")
        self._account(inhouse, "Bank Negara Indonesia", "111122223333", bic="BNINIDJA")
        self._account(clearing, "Bank CIMB Niaga", "444455556666", bic="BNIAIDJA")
        self._payslip(inhouse, "BNI", "1000000")
        self._payslip(clearing, "BNI-CLEAR", "2000000")

        export = self._generate(
            "bni",
            [inhouse, clearing],
            source_bank_account=self.source_bni,
            bni_file_name="TESTTT",
        )

        self.assertEqual(export.filename, "TESTTT.xlsx")
        self.assertTrue(export.source_account_number.endswith("2222"))
        names, sheets = self._xlsx(export)
        self.assertEqual(
            names,
            ["Inhouse", "Kliring", "RTGS", "IFT", "Autodebet", "Restricted Characters"],
        )
        inhouse_values = self._values(sheets[0])
        clearing_values = self._values(sheets[1])
        self.assertEqual(inhouse_values["C6"], "TESTTT")
        self.assertEqual(inhouse_values["B8"], "20260804")
        self.assertEqual(inhouse_values["C8"], self.source_bni.account_number)
        self.assertEqual(inhouse_values["A10"], "111122223333")
        self.assertEqual(clearing_values["A10"], "444455556666")
        self.assertEqual(clearing_values["H10"], "Bank CIMB Niaga")

    def test_bri_prefers_bri_account_and_adds_total(self):
        employee = self._employee("BRI", "Abdul Rojak")
        self._account(employee, "Bank CIMB Niaga", "99990000", primary=True)
        self._account(employee, "Bank Rakyat Indonesia", "2817362817", bic="BRINIDJA", primary=False)
        self._payslip(employee, "BRI")

        export = self._generate("bri", [employee])

        names, sheets = self._xlsx(export)
        self.assertEqual(names, ["Sheet1"])
        values = self._values(sheets[0])
        self.assertEqual([values[f"{column}1"] for column in "ABCD"], [
            "NAMA", "NAMA REKENING", "NO REKENING", "PEMBULATAN",
        ])
        self.assertEqual(values["C2"], "2817362817")
        self.assertEqual(values["D2"], "8080000.00")
        self.assertEqual(values["D3"], "8080000.00")

    def test_mandiri_and_cimb_formats_match_hmx_cells(self):
        mandiri_employee = self._employee("MANDIRI", "Mandiri Employee")
        self._account(mandiri_employee, "Bank Mandiri", "2817362817", bic="BMRIIDJA")
        self._payslip(mandiri_employee, "MANDIRI")
        mandiri = self._generate(
            "mandiri",
            [mandiri_employee],
            source_bank_account=self.source_mandiri,
        )
        mandiri_values = self._values(self._xlsx(mandiri)[1][0])
        self.assertEqual(mandiri_values["A1"], "HEADER")
        self.assertEqual(mandiri_values["B3"], "20260804")
        self.assertEqual(mandiri_values["C3"], self.source_mandiri.account_number)
        self.assertEqual(mandiri_values["A6"], "To Acc No.")
        self.assertEqual(mandiri_values["A7"], "2817362817")
        self.assertEqual(mandiri_values["F7"], "IDR")
        self.assertEqual(mandiri_values["J7"], "IBU")
        self.assertEqual(mandiri_values["AN7"], "none")

        cimb_employee = self._employee("CIMB", "CIMB Employee")
        self._account(cimb_employee, "Bank CIMB Niaga", "83918390183", bic="BNIAIDJA")
        self._payslip(cimb_employee, "CIMB", "20699381.49")
        cimb = self._generate("cimb_niaga", [cimb_employee])
        cimb_values = self._values(self._xlsx(cimb)[1][0])
        self.assertEqual(
            [cimb_values[f"{column}1"] for column in "ABCDEFGH"],
            [
                "83918390183", "CIMB Employee", "IDR", "20699381.49",
                "PAYROLL", "1", "20260804", self.company.email,
            ],
        )

    def test_validation_rolls_back_missing_account_and_requires_source(self):
        employee = self._employee("INVALID")
        self._payslip(employee, "INVALID")
        count_before = PayrollBankTransferExport.objects.count()
        with self.assertRaisesRegex(ValidationError, "No eligible employee bank account"):
            self._generate("bca", [employee])
        self.assertEqual(PayrollBankTransferExport.objects.count(), count_before)
        with self.assertRaisesRegex(ValidationError, "Debit Account Number"):
            self._generate("bni", [employee], source_bank_account=None)

    def test_query_count_does_not_grow_with_employee_count(self):
        employees = []
        for index in range(5):
            employee = self._employee(f"QUERY-{index}")
            self._account(employee, "Bank Central Asia", f"10000000{index}", bic="CENAIDJA")
            self._payslip(employee, f"QUERY-{index}", "1000000")
            employees.append(employee)

        def query_count(selected):
            with CaptureQueriesContext(connection) as queries:
                build_bank_transfer_rows(
                    bank_key="bca",
                    company=self.company,
                    period=self.period,
                    month_line=self.month_line,
                    employee_ids=[employee.pk for employee in selected],
                )
            return len(queries)

        self.assertEqual(query_count(employees[:1]), query_count(employees))

    def test_generate_view_and_history_download_verify_file_integrity(self):
        employee = self._employee("VIEW")
        self._account(employee, "Bank Central Asia", "1234567890", bic="CENAIDJA")
        self._payslip(employee, "VIEW")
        self.client.force_login(self.actor)

        response = self.client.post(
            reverse("gs_hr_id_payroll_bank_transfer"),
            {
                "bank_key": "bca",
                "company": self.company.pk,
                "period": self.period.pk,
                "month_line": self.month_line.pk,
                "transfer_date": "2026-08-04",
                "employees": [employee.pk],
                "remark": "PAYROLL",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        export = PayrollBankTransferExport.objects.get(generated_by=self.actor)
        download = self.client.get(reverse("gs_hr_id_bank_transfer_download", args=[export.pk]))
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download.content, response.content)
        export.file_content = b"not-the-export"
        with self.assertRaisesRegex(ValidationError, "integrity"):
            verified_export_content(export)
