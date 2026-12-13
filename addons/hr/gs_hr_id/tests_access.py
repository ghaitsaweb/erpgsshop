import hashlib
from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import TestCase
from django.urls import reverse

from core.models import Company, Employee
from modules.hr.access import PAYROLL_ADMIN
from modules.hr.models import PayrollPeriod
from modules.organization.models import UserOrganizationAccess

from .employee_ui import employee_indonesia_detail_context
from .forms import PayrollBankTransferForm
from .models import (
    EmployeeIndonesiaTaxProfile,
    PayrollBankTransferExport,
)


class IndonesiaPayrollAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(code="ACCESS-ID", name="Indonesia Payroll Access")
        cls.foreign_company = Company.objects.create(code="ACCESS-OTHER", name="Other Company")
        cls.period = PayrollPeriod.objects.create(
            company=cls.company,
            name="Access 2091",
            code="ACCESS-2091",
            date_start=date(2091, 1, 1),
            date_end=date(2091, 12, 31),
            cutoff_date=date(2091, 12, 31),
        )
        cls.foreign_period = PayrollPeriod.objects.create(
            company=cls.foreign_company,
            name="Foreign 2091",
            code="ACCESS-FOREIGN-2091",
            date_start=date(2091, 1, 1),
            date_end=date(2091, 12, 31),
            cutoff_date=date(2091, 12, 31),
        )
        cls.payroll_admin = get_user_model().objects.create_user(
            username="scoped-indonesia-payroll-admin",
            password="safe-test-password",
        )
        cls.payroll_admin.groups.add(Group.objects.get_or_create(name=PAYROLL_ADMIN)[0])
        cls.payroll_admin.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="gs_hr_id",
            codename__in=(
                "add_payrollbanktransferexport",
                "view_payrollbanktransferexport",
            ),
        ))
        main_branch = cls.company.branches.get(is_main=True)
        access = UserOrganizationAccess.objects.create(
            user=cls.payroll_admin,
            default_company=cls.company,
            default_branch=main_branch,
        )
        access.companies.add(cls.company)
        access.branches.add(main_branch)
        cls.ordinary = get_user_model().objects.create_user(
            username="ordinary-indonesia-payroll-user",
            password="safe-test-password",
        )
        cls.ordinary.user_permissions.add(Permission.objects.get(
            content_type__app_label="gs_hr_id",
            codename="view_payrollbanktransferexport",
        ))

    @classmethod
    def _export(cls, company, period, reference):
        content = f"bank-transfer-{reference}".encode()
        return PayrollBankTransferExport.objects.create(
            reference=reference,
            company=company,
            bank_key="bca",
            serializer_key="bca_hm3_excel_v1",
            period=period,
            year=2091,
            month=8,
            filename=f"{reference}.xlsx",
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            file_content=content,
            file_hash=hashlib.sha256(content).hexdigest(),
            file_size=len(content),
        )

    def test_payroll_admin_form_and_generate_page_are_company_scoped(self):
        form = PayrollBankTransferForm(
            user=self.payroll_admin,
            initial={"company": self.company.pk, "bank_key": "bca"},
        )
        self.assertEqual(
            list(form.fields["company"].queryset.values_list("pk", flat=True)),
            [self.company.pk],
        )
        self.assertNotIn(
            self.foreign_period.pk,
            form.fields["period"].queryset.values_list("pk", flat=True),
        )
        self.client.force_login(self.payroll_admin)
        self.assertEqual(
            self.client.get(reverse("gs_hr_id_payroll_bank_transfer")).status_code,
            200,
        )

    def test_history_download_is_permission_and_company_scoped(self):
        own = self._export(self.company, self.period, "OWN-EXPORT")
        foreign = self._export(self.foreign_company, self.foreign_period, "FOREIGN-EXPORT")
        self.client.force_login(self.ordinary)
        self.assertEqual(
            self.client.get(reverse("gs_hr_id_bank_transfer_download", args=[own.pk])).status_code,
            403,
        )
        self.client.force_login(self.payroll_admin)
        self.assertEqual(
            self.client.get(reverse("gs_hr_id_bank_transfer_download", args=[own.pk])).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(reverse("gs_hr_id_bank_transfer_download", args=[foreign.pk])).status_code,
            404,
        )

    def test_employee_detail_embeds_indonesia_tax_and_bpjs_information(self):
        employee = Employee.objects.create(
            company=self.company,
            employee_id="ACCESS-EMPLOYEE",
            name="Indonesia Profile Employee",
            join_date=date(2090, 1, 1),
        )
        EmployeeIndonesiaTaxProfile.objects.create(
            employee=employee,
            bpjs_tk_no="TK-ACCESS-001",
            bpjs_kesehatan_no="KES-ACCESS-001",
        )

        context = employee_indonesia_detail_context(None, employee, {})

        section = next(row for row in context["detail_sections"] if row["title"] == "BPJS Information")
        self.assertIn(("BPJS Ketenagakerjaan No", "TK-ACCESS-001"), section["rows"])
        self.assertIn(("BPJS Kesehatan No", "KES-ACCESS-001"), section["rows"])
        self.assertEqual(context["record_links"][0]["label"], "Edit Indonesia Tax Information")
