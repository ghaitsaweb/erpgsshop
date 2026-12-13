from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection, models
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.models import Company, Employee
from modules.hr.models import Payslip, PayslipLine, SalaryComponent

from .forms import SPTGenerationForm
from .models import (
    GeneratedSPT,
    GeneratedSPTVersion,
    IndonesiaAnnualTaxSummary,
    IndonesiaTaxBracket,
    SPTDocumentSequence,
    TaxPTKP,
    TaxPTKPDaily,
    TaxSPTCategory,
    TaxSPTType,
    TaxTERCategory,
    TaxTERRate,
)
from .seed_data import PROGRESSIVE_BRACKETS
from .spt import LABEL_GAJI, SPT_TYPE_A1_CODE, format_document_number, generate_spt_1721_a1


class IndonesiaSPTGenerationTests(TestCase):
    tax_year = 2026
    month = 12

    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(
            code="SPT-ID",
            name="SPT Indonesia",
            currency="IDR",
            address="Jakarta",
        )
        cls.other_company = Company.objects.create(
            code="SPT-OTHER",
            name="SPT Other Company",
            currency="IDR",
        )
        cls.actor = get_user_model().objects.create_superuser(
            username="spt-admin",
            email="spt-admin@example.test",
            password="safe-test-password",
        )
        cls.regular_user = get_user_model().objects.create_user(
            username="spt-regular",
            password="safe-test-password",
        )
        cls.spt_type = TaxSPTType.objects.get(code=SPT_TYPE_A1_CODE)
        cls.spt_category = TaxSPTCategory.objects.get(
            spt_type=cls.spt_type,
            name=LABEL_GAJI,
        )
        cls.component = SalaryComponent.objects.create(
            company=cls.company,
            code="SPT_BASIC",
            name="SPT Basic Salary",
            component_type=SalaryComponent.ComponentType.EARNING,
            category=SalaryComponent.Category.BASIC,
            payslip_category=SalaryComponent.PayslipCategory.INCOME,
            taxable=True,
            sequence=10,
        )
        for sequence, (income_start, income_end, rate, penalty_rate) in enumerate(
            PROGRESSIVE_BRACKETS,
            start=1,
        ):
            IndonesiaTaxBracket.objects.get_or_create(
                sequence=sequence,
                defaults={
                    "income_start": Decimal(income_start),
                    "income_end": Decimal(income_end) if income_end is not None else None,
                    "tax_rate": Decimal(rate),
                    "tax_penalty_rate": Decimal(penalty_rate),
                },
            )

    def _source(self, suffix, *, mapped=True, status=Payslip.Status.FINALIZED):
        employee = Employee.objects.create(
            company=self.company,
            employee_id=f"SPT-{suffix}",
            name=f"SPT Employee {suffix}",
            identification=f"31730000{suffix:0>8}",
            join_date=date(self.tax_year, 1, 1),
        )
        payslip = Payslip.objects.create(
            employee=employee,
            company=self.company,
            number=f"SPT-PS-{suffix}",
            period_start=date(self.tax_year, self.month, 1),
            period_end=date(self.tax_year, self.month, 31),
            currency="IDR",
            final_run=True,
            is_final_computation=True,
            status=status,
        )
        trace = {}
        if mapped:
            trace["indonesia_spt"] = {
                "spt_type_code": SPT_TYPE_A1_CODE,
                "category_code": self.spt_category.code,
                "category_name": self.spt_category.name,
            }
        PayslipLine.objects.create(
            payslip=payslip,
            employee=employee,
            salary_component=self.component,
            sequence=10,
            component_code=self.component.code,
            name=self.component.name,
            line_group=PayslipLine.LineGroup.EARNING,
            component_category=self.component.category,
            payslip_category=self.component.payslip_category,
            source_model="tests.spt",
            source_id=employee.pk,
            amount=Decimal("120000000"),
            currency="IDR",
            calculation_trace=trace,
        )
        summary = IndonesiaAnnualTaxSummary.objects.create(
            employee=employee,
            company=self.company,
            tax_year=self.tax_year,
            status=IndonesiaAnnualTaxSummary.Status.FINALIZED,
            gross_total=Decimal("120000000"),
            fiscal_deduction_total=Decimal("6000000"),
            net_fiscal_income=Decimal("114000000"),
            ptkp_amount_snapshot=Decimal("54000000"),
            pkp_amount=Decimal("60000000"),
            final_tax_due=Decimal("0"),
            finalized_at=timezone.now(),
        )
        summary.source_payslips.add(payslip)
        return employee, payslip, summary

    def _generate(self, employees):
        return generate_spt_1721_a1(
            company=self.company,
            tax_year=self.tax_year,
            month=self.month,
            employee_ids=[employee.pk for employee in employees],
            actor=self.actor,
        )

    def test_number_format_and_pdf_generation_match_the_a1_contract(self):
        employee, payslip, summary = self._source("001")

        documents = self._generate([employee])

        self.assertEqual(len(documents), 1)
        document = GeneratedSPT.objects.select_related("current_version").get(employee=employee)
        self.assertEqual(len(document.document_number), 13)
        self.assertEqual(document.document_number[:6], "111226")
        self.assertEqual(document.document_number, format_document_number(12, 2026, 1))
        self.assertEqual(document.payslip, payslip)
        self.assertEqual(document.annual_summary, summary)
        self.assertEqual(document.current_version.version, 1)
        self.assertEqual(bytes(document.current_version.pdf_content)[:4], b"%PDF")
        self.assertEqual(
            Decimal(document.current_version.source_snapshot["rows"]["1"]),
            Decimal("120000000"),
        )

    def test_regeneration_reuses_number_and_preserves_immutable_versions(self):
        employee, _payslip, _summary = self._source("002")
        first = self._generate([employee])[0]
        first_number = first.document_number
        first_version_id = first.current_version_id

        second = self._generate([employee])[0]

        self.assertEqual(second.pk, first.pk)
        self.assertEqual(second.document_number, first_number)
        self.assertEqual(GeneratedSPT.objects.filter(employee=employee).count(), 1)
        versions = list(second.versions.order_by("version"))
        self.assertEqual([row.version for row in versions], [1, 2])
        self.assertEqual(versions[0].pk, first_version_id)
        self.assertEqual(second.current_version_id, versions[1].pk)
        versions[0].pdf_filename = "changed.pdf"
        with self.assertRaises(ValidationError):
            versions[0].save()
        with self.assertRaises(ValidationError):
            versions[0].delete()

    def test_mapping_error_rolls_back_the_entire_batch(self):
        valid_employee, _payslip, _summary = self._source("003")
        invalid_employee, _payslip, _summary = self._source("004", mapped=False)

        with self.assertRaisesMessage(ValidationError, "SPT mapping is missing"):
            self._generate([valid_employee, invalid_employee])

        self.assertFalse(
            GeneratedSPT.objects.filter(employee__in=[valid_employee, invalid_employee]).exists()
        )
        self.assertFalse(SPTDocumentSequence.objects.filter(tax_year=self.tax_year).exists())

    def test_generation_query_count_does_not_grow_with_employee_batch(self):
        one_employee = self._source("101")[0]
        batch = [self._source(f"2{index:02d}")[0] for index in range(5)]
        SPTDocumentSequence.objects.create(tax_year=self.tax_year, next_value=1)

        with CaptureQueriesContext(connection) as one_queries:
            self._generate([one_employee])
        with CaptureQueriesContext(connection) as batch_queries:
            self._generate(batch)

        self.assertEqual(
            len(batch_queries),
            len(one_queries),
            "SPT generation queries must remain constant as the employee batch grows.",
        )

    def test_form_offers_only_finalized_employees_for_the_selected_period(self):
        eligible_employee = self._source("301")[0]
        draft_employee = self._source("302", status=Payslip.Status.DRAFT)[0]

        form = SPTGenerationForm(
            user=self.actor,
            initial={
                "company": self.company.pk,
                "tax_year": self.tax_year,
                "period_month": self.month,
            },
        )

        offered = set(form.fields["employees"].queryset.values_list("pk", flat=True))
        self.assertIn(eligible_employee.pk, offered)
        self.assertNotIn(draft_employee.pk, offered)

    def test_download_is_permission_and_company_scoped(self):
        employee = self._source("401")[0]
        document = self._generate([employee])[0]
        url = reverse("gs_hr_id_generated_spt_download", args=[document.pk])

        self.client.force_login(self.regular_user)
        self.assertEqual(self.client.get(url).status_code, 403)

        self.client.force_login(self.actor)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(response.content[:4], b"%PDF")


class IndonesiaSPTModelTests(TestCase):
    def test_official_payroll_tax_masters_are_seeded(self):
        self.assertEqual(TaxPTKP.objects.filter(active=True).count(), 12)
        self.assertEqual(TaxPTKPDaily.objects.filter(active=True).count(), 2)
        self.assertEqual(IndonesiaTaxBracket.objects.filter(active=True).count(), 5)
        self.assertEqual(TaxTERCategory.objects.filter(active=True).count(), 3)
        self.assertEqual(
            dict(
                TaxTERRate.objects.filter(active=True)
                .order_by()
                .values_list("category__code")
                .annotate(total=models.Count("pk"))
            ),
            {"A": 44, "B": 40, "C": 41},
        )

    def test_generated_spt_version_is_read_only_in_the_entity_catalog(self):
        from .entity_config import ENTITY_CONFIG

        config = ENTITY_CONFIG["indonesia-generated-spt-versions"]
        self.assertIs(config["model"], GeneratedSPTVersion)
        self.assertFalse(config["creatable"])
        self.assertFalse(config["editable"])
        self.assertFalse(config["deletable"])
