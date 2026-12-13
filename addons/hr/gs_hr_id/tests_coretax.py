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
from modules.hr.models import JobPosition, PayrollPeriod, PayrollPeriodLine, Payslip
from modules.organization.models import Branch

from .coretax import REPORT_CONFIG, build_coretax_export, build_coretax_rows
from .models import (
    EmployeeIndonesiaTaxProfile,
    IndonesiaAnnualTaxSummary,
    IndonesiaCoretaxIdentity,
    PayslipIndonesiaTaxSnapshot,
    TaxDocument,
    TaxFacility,
    TaxObjectCode,
    TaxPTKP,
)


class CoretaxExportTests(TestCase):
    year = 2091
    month = 6

    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(
            code="CT-ID",
            name="Coretax Indonesia",
            currency="IDR",
        )
        cls.branch = Branch.objects.filter(company=cls.company).order_by("pk").first()
        if cls.branch is None:
            cls.branch = Branch.objects.create(
                company=cls.company,
                code="CT-JKT",
                name="Coretax Jakarta",
            )
        cls.job = JobPosition.objects.create(
            company=cls.company,
            code="CT-STAFF",
            name="Coretax Staff",
        )
        cls.period = PayrollPeriod.objects.create(
            company=cls.company,
            name="Coretax 2091",
            code="CT-2091",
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
        cls.actor = get_user_model().objects.create_superuser(
            username="coretax-admin",
            email="coretax-admin@example.test",
            password="safe-test-password",
        )
        IndonesiaCoretaxIdentity.objects.create(
            company=cls.company,
            id_tku="TKU-COMPANY-001",
            npwp_no="1234567890123456",
            country_code="ID",
        )
        IndonesiaCoretaxIdentity.objects.create(
            company=cls.company,
            branch=cls.branch,
            id_tku="TKU-BRANCH-001",
            npwp_no="1234567890123456",
            country_code="ID",
        )

    def _employee(self, suffix, *, category="non_pns", status="tetap", expatriate=False):
        employee = Employee.objects.create(
            company=self.company,
            branch=self.branch,
            job_position=self.job,
            employee_id=f"CT-{suffix}",
            name=f"Coretax Employee {suffix}",
            identification=f"3173{suffix:0>12}"[-16:],
            passport=f"P{suffix}",
            birth_date=date(1990, 1, 2),
            place_of_birth="Jakarta",
            join_date=date(2080, 1, 1),
        )
        ptkp = TaxPTKP.objects.create(name=f"CT {suffix}/0", amount=Decimal("54000000"))
        tax_object = TaxObjectCode.objects.create(
            tax_object_code=f"21-100-{suffix}",
            tax_object_name=f"Coretax Object {suffix}",
            deemed=Decimal("25") if expatriate else Decimal("0"),
            tarif="20%" if expatriate else "TER",
        )
        facility = TaxFacility.objects.create(name=f"Coretax Facility {suffix}")
        document = TaxDocument.objects.create(
            name=f"Coretax Document {suffix}",
            document_reference=f"REF-{suffix}",
        )
        EmployeeIndonesiaTaxProfile.objects.create(
            employee=employee,
            is_expatriate=expatriate,
            have_npwp=not expatriate,
            npwp_no="" if expatriate else f"{int(employee.pk):016d}",
            employee_tax_category=category,
            employee_tax_status=status,
            tax_calculation_method=EmployeeIndonesiaTaxProfile.TaxCalculationMethod.GROSS,
            ptkp=ptkp,
            tax_object_code=tax_object,
            tax_facility=facility,
            tax_document=document,
            nip_pns=f"NIP-{suffix}" if category == "pns" else "",
            rank_group="III/a" if category == "pns" else "",
        )
        return employee

    def _payslip(self, employee, *, final_run=False, bruto="10000000", tax="500000"):
        payslip = Payslip.objects.create(
            employee=employee,
            company=self.company,
            job_position=self.job,
            period=self.period,
            number=f"CT/PS/{employee.pk}/{int(final_run)}",
            period_start=date(self.year, self.month, 1),
            period_end=date(self.year, self.month, 30),
            payment_date=date(self.year, self.month, 28),
            final_run=final_run,
            basic_salary=Decimal(bruto),
            allowances=Decimal("0"),
            deductions=Decimal(tax),
            status=Payslip.Status.FINALIZED,
        )
        profile = employee.indonesia_tax_profile
        PayslipIndonesiaTaxSnapshot.objects.create(
            payslip=payslip,
            tax_calculation_method=profile.tax_calculation_method,
            ptkp_status=profile.ptkp.name,
            ter_rate=Decimal("5"),
            taxable_bruto=Decimal(bruto),
            tax_amount=Decimal(tax),
            tax_allowance=Decimal("111000") if profile.tax_calculation_method == "gross_up" else 0,
        )
        return payslip

    def _annual_summary(self, employee, payslip):
        summary = IndonesiaAnnualTaxSummary.objects.create(
            employee=employee,
            company=self.company,
            tax_year=self.year,
            status=IndonesiaAnnualTaxSummary.Status.FINALIZED,
            total_income=payslip.basic_salary,
            total_tax_withheld=payslip.deductions,
            previous_employer_net_income=Decimal("1200000"),
            previous_employer_tax_withheld=Decimal("60000"),
        )
        summary.source_payslips.add(payslip)
        return summary

    def _options(self, employee_ids, **overrides):
        values = {
            "company": self.company,
            "branch": self.branch,
            "id_tku_source": "branch",
            "period": self.period,
            "month_line": self.month_line,
            "withholding_date": date(self.year, self.month, 28),
            "employee_ids": employee_ids,
            "for_pesangon": False,
        }
        values.update(overrides)
        return values

    def test_bpmp_row_mapping_prefers_immutable_tax_snapshot(self):
        employee = self._employee("BPMP")
        self._payslip(employee, bruto="12345678", tax="123456")

        rows = build_coretax_rows(
            report_type="bpmp",
            **self._options([employee.pk]),
        )

        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["TaxPeriodMonth"], 6)
        self.assertEqual(row["TaxPeriodYear"], 2091)
        self.assertEqual(row["CounterpartName"], employee.name)
        self.assertEqual(row["CounterpartTin"], employee.indonesia_tax_profile.npwp_no)
        self.assertEqual(row["Position"], self.job.name)
        self.assertEqual(row["Gross"], Decimal("12345678.00"))
        self.assertEqual(row["IncomeTax"], Decimal("123456.00"))
        self.assertEqual(row["IDPlaceOfBusinessActivity"], "TKU-BRANCH-001")

    def test_each_report_exports_parseable_xml_with_expected_root(self):
        employees = {
            "bpmp": self._employee("XML-BPMP"),
            "bpa1": self._employee("XML-BPA1"),
            "bpa2": self._employee("XML-BPA2", category="pns"),
            "bp21": self._employee("XML-BP21", status="tidak_tetap"),
            "bp26": self._employee("XML-BP26", expatriate=True),
        }
        self._payslip(employees["bpmp"], final_run=False)
        bpa1_payslip = self._payslip(employees["bpa1"], final_run=True)
        self._annual_summary(employees["bpa1"], bpa1_payslip)
        self._payslip(employees["bpa2"], final_run=True)
        self._payslip(employees["bp21"], final_run=False)
        self._payslip(employees["bp26"], final_run=False)

        for report_type, employee in employees.items():
            export = build_coretax_export(
                report_type=report_type,
                export_format="xml",
                **self._options([employee.pk]),
            )
            root = ET.fromstring(export["data"])
            config = REPORT_CONFIG[report_type]
            self.assertEqual(root.tag, config["xml_root"])
            row = root.find(f'{config["xml_list"]}/{config["xml_row"]}')
            self.assertIsNotNone(row)
            self.assertEqual(row.findtext("TaxPeriodYear"), "2091")
            self.assertEqual(row.findtext("CounterpartName"), employee.name)

    def test_xlsx_export_contains_report_headers_and_numeric_rows(self):
        employee = self._employee("XLSX")
        payslip = self._payslip(employee, final_run=True, bruto="15000000", tax="750000")
        self._annual_summary(employee, payslip)

        export = build_coretax_export(
            report_type="bpa1",
            export_format="xlsx",
            **self._options([employee.pk]),
        )

        self.assertTrue(export["filename"].endswith(".xlsx"))
        with ZipFile(BytesIO(export["data"])) as workbook:
            self.assertIn("xl/worksheets/sheet1.xml", workbook.namelist())
            sheet = ET.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
        namespace = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        rows = sheet.findall("x:sheetData/x:row", namespace)
        headers = [
            cell.findtext("x:is/x:t", namespaces=namespace)
            for cell in rows[0].findall("x:c", namespace)
        ]
        self.assertEqual(headers[:3], ["TaxPeriodMonth", "TaxPeriodYear", "CounterpartName"])
        gross_index = headers.index("Gross")
        self.assertEqual(
            rows[1].findall("x:c", namespace)[gross_index].findtext("x:v", namespaces=namespace),
            "15000000",
        )

    def test_query_count_does_not_grow_with_explicit_employee_batch(self):
        one_employee = self._employee("QUERY-ONE")
        self._payslip(one_employee)
        batch = []
        for index in range(5):
            employee = self._employee(f"QUERY-{index}")
            self._payslip(employee)
            batch.append(employee)

        with CaptureQueriesContext(connection) as one_queries:
            build_coretax_rows(
                report_type="bpmp",
                **self._options([one_employee.pk]),
            )
        with CaptureQueriesContext(connection) as batch_queries:
            build_coretax_rows(
                report_type="bpmp",
                **self._options([employee.pk for employee in batch]),
            )

        self.assertEqual(len(batch_queries), len(one_queries))

    def test_download_view_is_scoped_and_returns_xml(self):
        employee = self._employee("VIEW")
        self._payslip(employee)
        self.client.force_login(self.actor)

        response = self.client.post(
            reverse("gs_hr_id_export_coretax", kwargs={"report_type": "bpmp"}),
            {
                "report_type": "bpmp",
                "export_format": "xml",
                "company": self.company.pk,
                "period": self.period.pk,
                "month_line": self.month_line.pk,
                "withholding_date": date(self.year, self.month, 28),
                "id_tku_source": "company",
                "branch": "",
                "employees": [employee.pk],
                "signer": "",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/xml")
        self.assertIn("attachment;", response["Content-Disposition"])
        self.assertEqual(ET.fromstring(response.content).tag, "MmPayrollBulk")

    def test_export_requires_eligible_finalized_payroll(self):
        employee = self._employee("EMPTY")

        with self.assertRaisesMessage(ValidationError, "No eligible Coretax data"):
            build_coretax_rows(
                report_type="bpmp",
                **self._options([employee.pk]),
            )
