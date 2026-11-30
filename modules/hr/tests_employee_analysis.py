from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.models import Company, Employee
from modules.apphub.models import ERPApp
from modules.organization.context import OrganizationContext, reset_current_context, set_current_context
from modules.organization.models import Branch, UserOrganizationAccess

from .access import HR_MANAGER, HR_USER
from .dashboard import build_hr_analytics
from .models import ContractType, Department, EmploymentContract


User = get_user_model()


class EmployeeAnalysisParityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(code="GSS", name="GS Shop")
        cls.branch = Branch.objects.get(company=cls.company, is_main=True)
        cls.other_branch = Branch.objects.create(
            company=cls.company,
            code="GSS-02",
            name="Second Branch",
        )
        cls.other_company = Company.objects.create(code="OTH", name="Other Company")
        cls.other_company_branch = Branch.objects.get(company=cls.other_company, is_main=True)
        cls.operations = Department.objects.create(
            company=cls.company,
            code="OPS",
            name="Operations",
        )
        cls.manager = User.objects.create_user(username="analysis.manager", password="test")
        cls.employee_user = User.objects.create_user(username="analysis.user", password="test")
        manager_group, _created = Group.objects.get_or_create(name=HR_MANAGER)
        user_group, _created = Group.objects.get_or_create(name=HR_USER)
        view_employee = Permission.objects.get(codename="view_employee")
        manager_group.permissions.add(view_employee)
        user_group.permissions.add(view_employee)
        cls.manager.groups.add(manager_group)
        cls.employee_user.groups.add(user_group)

        for user in (cls.manager, cls.employee_user):
            access = UserOrganizationAccess.objects.create(
                user=user,
                default_company=cls.company,
                default_branch=cls.branch,
            )
            access.companies.add(cls.company)
            access.branches.add(cls.branch)

        ERPApp.objects.update_or_create(
            slug="hr",
            defaults={
                "name": "Human Resources",
                "category": "People",
                "summary": "Human Resources",
                "enabled": True,
                "status": ERPApp.Status.STABLE,
            },
        )
        cls.male = Employee.objects.create(
            company=cls.company,
            branch=cls.branch,
            department_record=cls.operations,
            employee_id="EMP-M",
            name="Male Employee",
            gender=Employee.Gender.MALE,
        )
        cls.female = Employee.objects.create(
            company=cls.company,
            branch=cls.branch,
            department_record=cls.operations,
            employee_id="EMP-F",
            name="Female Employee",
            gender=Employee.Gender.FEMALE,
        )
        cls.hidden_branch_employee = Employee.objects.create(
            company=cls.company,
            branch=cls.other_branch,
            department_record=cls.operations,
            employee_id="EMP-HIDDEN-BRANCH",
            name="Hidden Branch Employee",
            gender=Employee.Gender.MALE,
        )
        cls.hidden_company_employee = Employee.objects.create(
            company=cls.other_company,
            branch=cls.other_company_branch,
            employee_id="EMP-HIDDEN-COMPANY",
            name="Hidden Company Employee",
            gender=Employee.Gender.FEMALE,
        )
        cls.contract_type = ContractType.objects.create(
            company=cls.company,
            code="permanent",
            name="Permanent",
        )
        cls.other_contract_type = ContractType.objects.create(
            company=cls.other_company,
            code="permanent",
            name="Permanent",
        )
        EmploymentContract.objects.create(
            employee=cls.male,
            number="CTR-OLD",
            contract_type=EmploymentContract.ContractType.PERMANENT,
            contract_type_record=cls.contract_type,
            start_date=date(2024, 1, 1),
            end_date=date(2024, 12, 31),
            base_salary=Decimal("100.00"),
            status=EmploymentContract.Status.EXPIRED,
        )
        EmploymentContract.objects.create(
            employee=cls.male,
            number="CTR-ACTIVE",
            contract_type=EmploymentContract.ContractType.PERMANENT,
            contract_type_record=cls.contract_type,
            start_date=date(2025, 1, 1),
            base_salary=Decimal("200.00"),
            status=EmploymentContract.Status.ACTIVE,
        )
        EmploymentContract.objects.create(
            employee=cls.hidden_branch_employee,
            number="CTR-HIDDEN-BRANCH",
            contract_type=EmploymentContract.ContractType.PERMANENT,
            contract_type_record=cls.contract_type,
            start_date=date(2025, 1, 1),
            base_salary=Decimal("999.00"),
            status=EmploymentContract.Status.ACTIVE,
        )
        EmploymentContract.objects.create(
            employee=cls.hidden_company_employee,
            number="CTR-HIDDEN-COMPANY",
            contract_type=EmploymentContract.ContractType.PERMANENT,
            contract_type_record=cls.other_contract_type,
            start_date=date(2025, 1, 1),
            base_salary=Decimal("888.00"),
            status=EmploymentContract.Status.ACTIVE,
        )

    def organization_context(self):
        return OrganizationContext(
            company_id=self.company.pk,
            branch_id=self.branch.pk,
            allowed_company_ids=(self.company.pk,),
            allowed_branch_ids=(self.branch.pk,),
            selected_company_ids=(self.company.pk,),
            selected_branch_ids=(self.branch.pk,),
        )

    def analysis(self, params=None):
        self.manager._gsshop_allowed_company_ids = (self.company.pk,)
        token = set_current_context(self.organization_context())
        try:
            return build_hr_analytics("employee-analysis", self.manager, params or {})
        finally:
            reset_current_context(token)

    def test_hmx_department_employee_measures_use_latest_active_contract(self):
        payload = self.analysis()
        operations = next(
            row for row in payload["departments"]
            if row["department_record_id"] == self.operations.pk
        )
        self.assertEqual(operations["employee_count"], 2)
        self.assertEqual(operations["male_count"], 1)
        self.assertEqual(operations["female_count"], 1)
        self.assertEqual(operations["contract_wage"], Decimal("200"))
        self.assertEqual(payload["metrics"][3]["value"], Decimal("200"))
        employee_rows = {row.employee_id: row for row in payload["page"].object_list}
        self.assertEqual(employee_rows["EMP-M"].analysis_salary, Decimal("200"))
        self.assertEqual(employee_rows["EMP-F"].analysis_salary, Decimal("0"))
        self.assertNotIn("EMP-HIDDEN-BRANCH", employee_rows)
        self.assertNotIn("EMP-HIDDEN-COMPANY", employee_rows)

    def test_department_and_search_filters_apply_before_all_measures(self):
        payload = self.analysis({"department": str(self.operations.pk), "q": "Female"})
        self.assertEqual(payload["metrics"][0]["value"], 1)
        self.assertEqual(payload["metrics"][1]["value"], 0)
        self.assertEqual(payload["metrics"][2]["value"], 1)
        self.assertEqual(payload["metrics"][3]["value"], Decimal("0"))

    def test_manager_route_renders_dedicated_hmx_pivot(self):
        client = Client()
        client.force_login(self.manager)
        response = client.get(reverse("hr_feature", args=["employee-analysis"]))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "hr/employee_analysis.html")
        self.assertContains(response, "Pivot level 1")
        self.assertContains(response, "Male Employee")
        self.assertNotContains(response, "Hidden Branch Employee")

    def test_hr_user_cannot_open_or_see_employee_analysis_menu(self):
        client = Client()
        client.force_login(self.employee_user)
        direct = client.get(reverse("hr_feature", args=["employee-analysis"]))
        self.assertEqual(direct.status_code, 302)
        self.assertEqual(direct.url, reverse("dashboard"))
        workspace = client.get(reverse("app_workspace", args=["hr"]), follow=True)
        self.assertEqual(workspace.status_code, 200)
        self.assertNotContains(workspace, "Employee Analysis")

    def test_query_count_is_constant_as_employee_rows_grow(self):
        self.analysis()
        with CaptureQueriesContext(connection) as small:
            self.analysis()
        for index in range(12):
            Employee.objects.create(
                company=self.company,
                branch=self.branch,
                department_record=self.operations,
                employee_id=f"EMP-SCALE-{index:02d}",
                name=f"Scale Employee {index:02d}",
                gender=Employee.Gender.OTHER,
            )
        with CaptureQueriesContext(connection) as large:
            payload = self.analysis()
        self.assertEqual(len(large), len(small))
        self.assertLessEqual(len(large), 6)
        self.assertEqual(payload["page"].paginator.count, 14)
