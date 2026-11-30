from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.models import Company, Employee
from modules.apphub.models import ERPApp
from modules.apphub.workspaces import APP_MENU_GROUPS
from modules.organization.context import (
    OrganizationContext,
    reset_current_context,
    set_current_context,
)
from modules.organization.models import Branch, UserOrganizationAccess

from .access import (
    HR_ADMINISTRATOR,
    HR_MANAGER,
    HR_SUPER_USER,
    HR_SUPERVISOR,
    HR_USER,
)
from .dashboard import build_hr_analytics
from .lifecycle_checklists import _update_progress
from .models import (
    Department,
    EmployeeChecklist,
    EmployeeLifecycleTask,
    EmployeeOffboarding,
    EmployeeOnboarding,
    LifecycleStatus,
)


User = get_user_model()


class OnboardingOffboardingAnalysisParityTests(TestCase):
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
        cls.people = Department.objects.create(
            company=cls.company,
            code="PEOPLE",
            name="People",
        )
        cls.other_department = Department.objects.create(
            company=cls.other_company,
            code="OTHER",
            name="Other Department",
        )
        cls.manager = User.objects.create_user(username="flow.manager", password="test")
        cls.employee_user = User.objects.create_user(username="flow.user", password="test")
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
        cls.employee = Employee.objects.create(
            company=cls.company,
            branch=cls.branch,
            department_record=cls.people,
            employee_id="EMP-FLOW",
            name="Lifecycle Employee",
        )
        cls.second_employee = Employee.objects.create(
            company=cls.company,
            branch=cls.branch,
            department_record=cls.people,
            employee_id="EMP-FLOW-2",
            name="Second Lifecycle Employee",
        )
        cls.hidden_branch_employee = Employee.objects.create(
            company=cls.company,
            branch=cls.other_branch,
            department_record=cls.people,
            employee_id="EMP-HIDDEN-BRANCH",
            name="Hidden Branch Employee",
        )
        cls.hidden_company_employee = Employee.objects.create(
            company=cls.other_company,
            branch=cls.other_company_branch,
            department_record=cls.other_department,
            employee_id="EMP-HIDDEN-COMPANY",
            name="Hidden Company Employee",
        )
        cls.owner = cls.manager
        cls.completed_onboarding = EmployeeOnboarding.objects.create(
            employee=cls.employee,
            owner=cls.owner,
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 11),
            status=LifecycleStatus.COMPLETED,
            progress=100,
        )
        cls.cancelled_onboarding = EmployeeOnboarding.objects.create(
            employee=cls.second_employee,
            owner=cls.owner,
            start_date=date(2026, 2, 1),
            end_date=date(2026, 2, 10),
            status=LifecycleStatus.CANCELLED,
            progress=10,
        )
        cls.running_offboarding = EmployeeOffboarding.objects.create(
            employee=cls.employee,
            owner=cls.owner,
            start_date=date(2026, 3, 1),
            last_working_date=date(2026, 3, 20),
            status=LifecycleStatus.CONFIRM,
            progress=40,
            checklist_weight=50,
            asset_checklist_weight=50,
        )
        cls.overdue_offboarding = EmployeeOffboarding.objects.create(
            employee=cls.second_employee,
            owner=cls.owner,
            start_date=date(2026, 4, 1),
            last_working_date=date(2026, 4, 20),
            status=LifecycleStatus.OVERDUE,
            progress=25,
            checklist_weight=100,
        )
        EmployeeOnboarding.objects.create(
            employee=cls.hidden_branch_employee,
            owner=cls.owner,
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 31),
            status=LifecycleStatus.COMPLETED,
            progress=100,
        )
        EmployeeOffboarding.objects.create(
            employee=cls.hidden_company_employee,
            owner=cls.owner,
            start_date=date(2026, 1, 1),
            last_working_date=date(2026, 1, 31),
            status=LifecycleStatus.COMPLETED,
            progress=100,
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
        self.manager._gsshop_hr_group_names = {HR_MANAGER}
        token = set_current_context(self.organization_context())
        try:
            return build_hr_analytics(
                "onboarding-offboarding-analysis",
                self.manager,
                params or {},
            )
        finally:
            reset_current_context(token)

    def test_hmx_flow_department_employee_measures_and_scope(self):
        payload = self.analysis()
        metrics = {metric["label"]: metric["value"] for metric in payload["metrics"]}
        self.assertEqual(payload["record_count"], 4)
        self.assertEqual(
            metrics,
            {
                "Completed": 1,
                "In Progress": 1,
                "Overdue": 1,
                "Cancelled": 1,
                "Progress": 155.0,
                "Duration (days)": 10,
            },
        )
        flows = {row["flow"]: row for row in payload["flow_rows"]}
        self.assertEqual(flows["onboarding"]["records"], 2)
        self.assertEqual(flows["onboarding"]["duration_days"], 10)
        self.assertEqual(flows["offboarding"]["records"], 2)
        self.assertEqual(flows["offboarding"]["progress"], 45.0)
        self.assertEqual(
            payload["pivot"]["selection"]["rows"],
            ("flow", "department"),
        )
        self.assertEqual(
            [period["value"] for period in payload["pivot"]["periods"]],
            [
                date(2026, 1, 1),
                date(2026, 2, 1),
                date(2026, 3, 1),
                date(2026, 4, 1),
            ],
        )
        self.assertEqual(
            {row["label"] for row in payload["pivot"]["matrix_rows"]},
            {"Onboarding", "Offboarding", "People"},
        )
        employee_codes = {row["employee_code"] for row in payload["page"].object_list}
        self.assertEqual(employee_codes, {"EMP-FLOW", "EMP-FLOW-2"})
        self.assertNotIn("EMP-HIDDEN-BRANCH", employee_codes)
        self.assertNotIn("EMP-HIDDEN-COMPANY", employee_codes)

    def test_hmx_flow_status_search_department_and_date_filters(self):
        payload = self.analysis(
            {
                "flow": "offboarding",
                "status": "overdue",
                "q": "Second",
                "department": str(self.people.pk),
                "start_from": "2026-04-01",
                "start_to": "2026-04-30",
                "period": "quarter",
            }
        )
        self.assertEqual(payload["record_count"], 1)
        self.assertEqual(payload["page"].object_list[0]["source_id"], self.overdue_offboarding.pk)
        self.assertEqual(payload["page"].object_list[0]["status_label"], "Overdue")
        self.assertEqual(payload["period_filter"], "quarter")
        self.assertEqual(payload["pivot"]["periods"][0]["value"], date(2026, 4, 1))

    def test_hmx_group_by_and_measure_selection_use_core_pivot(self):
        payload = self.analysis(
            {
                "row": ["company", "status"],
                "measure": ["completed", "progress"],
                "period": "year",
            }
        )

        self.assertEqual(
            payload["pivot"]["selection"],
            {
                "rows": ("company", "status"),
                "column": "year",
                "measures": ("completed", "progress"),
                "calculation": "sum",
                "sort": "desc",
                "show": 25,
                "swap": False,
                "heatmap": False,
                "trend": False,
                "chart_type": "bar",
            },
        )
        self.assertEqual(
            [measure["label"] for measure in payload["pivot"]["selected_measures"]],
            ["Completed", "Progress"],
        )
        self.assertEqual(payload["pivot"]["periods"][0]["label"], "2026")
        self.assertEqual(payload["pivot"]["matrix_rows"][0]["label"], "GS Shop")
        self.assertEqual(
            {row["label"] for row in payload["pivot"]["matrix_rows"][1:]},
            {"Cancelled", "Completed", "On Going", "Overdue"},
        )

        average = self.analysis(
            {
                "row": ["company"],
                "measure": ["completed"],
                "period": "year",
                "calculation": "avg",
                "swap": "1",
                "heatmap": "1",
                "trend": "1",
            }
        )
        self.assertEqual(average["pivot"]["matrix_rows"][0]["totals"][0]["value"], 0.25)
        self.assertTrue(average["pivot"]["selection"]["swap"])
        self.assertTrue(average["pivot"]["selection"]["heatmap"])
        self.assertTrue(average["pivot"]["selection"]["trend"])

    def test_hmx_read_only_detail_has_task_counts_and_reference_search(self):
        completed_template = EmployeeChecklist.objects.create(
            company=self.company,
            lifecycle=EmployeeChecklist.Lifecycle.ONBOARDING,
            name="Completed report task",
            sequence=10,
            responsible_user=self.manager,
        )
        overdue_template = EmployeeChecklist.objects.create(
            company=self.company,
            lifecycle=EmployeeChecklist.Lifecycle.ONBOARDING,
            name="Overdue report task",
            sequence=20,
            responsible_user=self.manager,
        )
        EmployeeLifecycleTask.objects.create(
            onboarding=self.completed_onboarding,
            template=completed_template,
            name=completed_template.name,
            responsible_user=self.manager,
            status=EmployeeLifecycleTask.Status.COMPLETED,
            deadline=date(2026, 1, 5),
        )
        EmployeeLifecycleTask.objects.create(
            onboarding=self.completed_onboarding,
            template=overdue_template,
            name=overdue_template.name,
            responsible_user=self.manager,
            status=EmployeeLifecycleTask.Status.NOT_COMPLETED,
            deadline=date(2026, 1, 6),
        )
        reference = f"ONB/GSS/2026/{self.completed_onboarding.pk:05d}"
        payload = self.analysis({"q": reference})
        self.assertEqual(payload["record_count"], 1)
        row = payload["page"].object_list[0]
        self.assertEqual(row["reference"], reference)
        self.assertEqual(
            (row["task_total"], row["task_completed"], row["task_overdue"]),
            (2, 1, 1),
        )

    def test_invalid_date_and_empty_result_are_safe_and_explicit(self):
        invalid = self.analysis({"start_from": "2026-99-99"})
        self.assertEqual(
            invalid["filter_error"],
            "Enter valid start dates in YYYY-MM-DD format.",
        )
        self.assertEqual(invalid["record_count"], 4)

        empty = self.analysis({"q": "NO-MATCHING-LIFECYCLE-REFERENCE"})
        self.assertEqual(empty["record_count"], 0)
        self.assertEqual(empty["pivot"]["periods"], [])
        self.assertEqual(empty["pivot"]["matrix_rows"], [])
        self.assertEqual(empty["page"].paginator.count, 0)

    def test_runtime_hmx_six_task_fixture_keeps_fractional_progress(self):
        process = EmployeeOffboarding.objects.create(
            employee=self.second_employee,
            owner=self.owner,
            start_date=date(2026, 8, 5),
            last_working_date=date(2026, 9, 4),
            status=LifecycleStatus.OVERDUE,
            progress=16,
            checklist_weight=100,
        )
        for index in range(6):
            template = EmployeeChecklist.objects.create(
                company=self.company,
                lifecycle=EmployeeChecklist.Lifecycle.OFFBOARDING,
                name=f"Runtime parity task {index + 1}",
                sequence=(index + 1) * 10,
                responsible_user=self.manager,
            )
            EmployeeLifecycleTask.objects.create(
                offboarding=process,
                template=template,
                name=f"Runtime parity task {index + 1}",
                responsible_user=self.manager,
                status=(
                    EmployeeLifecycleTask.Status.COMPLETED
                    if index == 0
                    else EmployeeLifecycleTask.Status.NOT_COMPLETED
                ),
                deadline=(
                    date(2026, 10, index + 1)
                    if index < 5
                    else date(2026, 12, 31)
                ),
            )

        _update_progress(process, "offboarding", self.manager, auto_complete=False)
        process.refresh_from_db()
        self.assertAlmostEqual(process.progress, 100 / 6)

        reference = f"OFF/GSS/2026/{process.pk:05d}"
        payload = self.analysis({"q": reference})
        row = payload["page"].object_list[0]

        self.assertAlmostEqual(payload["metrics"][4]["value"], 100 / 6)
        self.assertAlmostEqual(row["progress_value"], 100 / 6)
        self.assertEqual(
            (row["task_total"], row["task_completed"], row["task_overdue"]),
            (6, 1, 4),
        )
        self.assertEqual(row["duration_days"], 0)

    def test_manager_route_and_modular_menu_render_hmx_report(self):
        lifecycle_group = next(
            item
            for item in APP_MENU_GROUPS["hr"]
            if item["label"] == "Onboarding & Offboarding"
        )
        self.assertEqual(lifecycle_group["items"][4]["label"], "Reporting")
        self.assertEqual(
            lifecycle_group["items"][4]["children"][0]["label"],
            "Onboarding & Offboarding Analysis",
        )
        self.assertEqual(lifecycle_group["items"][5]["label"], "Configuration")

        client = Client()
        client.force_login(self.manager)
        response = client.get(
            reverse("hr_feature", args=["onboarding-offboarding-analysis"])
        )
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "core/pivot_report.html")
        self.assertContains(response, "Group by rows")
        self.assertContains(response, "Swap Axis")
        self.assertContains(response, "Export XLSX")
        self.assertContains(response, "Flow")
        self.assertContains(response, "Department")
        self.assertContains(response, "Lifecycle Employee")
        self.assertNotContains(response, "Hidden Branch Employee")

        export = client.get(
            reverse("hr_feature", args=["onboarding-offboarding-analysis"]),
            {"export": "xlsx"},
        )
        self.assertEqual(export.status_code, 200)
        self.assertEqual(
            export["Content-Type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        self.assertIn("onboarding-offboarding-analysis.xlsx", export["Content-Disposition"])
        self.assertTrue(export.content.startswith(b"PK"))

    def test_hr_user_cannot_open_or_see_analysis_menu(self):
        client = Client()
        client.force_login(self.employee_user)
        direct = client.get(
            reverse("hr_feature", args=["onboarding-offboarding-analysis"])
        )
        self.assertEqual(direct.status_code, 302)
        self.assertEqual(direct.url, reverse("dashboard"))
        workspace = client.get(reverse("app_workspace", args=["hr"]), follow=True)
        self.assertEqual(workspace.status_code, 200)
        self.assertNotContains(workspace, "Onboarding &amp; Offboarding Analysis")

    def test_hmx_exact_role_boundary_and_read_only_action(self):
        view_employee = Permission.objects.get(codename="view_employee")
        client = Client()
        for index, group_name in enumerate(
            (HR_SUPER_USER, HR_ADMINISTRATOR, HR_SUPERVISOR),
            start=1,
        ):
            with self.subTest(group=group_name):
                user = User.objects.create_user(
                    username=f"flow.role.{index}",
                    password="test",
                )
                group, _created = Group.objects.get_or_create(name=group_name)
                group.permissions.add(view_employee)
                user.groups.add(group)
                access = UserOrganizationAccess.objects.create(
                    user=user,
                    default_company=self.company,
                    default_branch=self.branch,
                )
                access.companies.add(self.company)
                access.branches.add(self.branch)
                client.force_login(user)
                response = client.get(
                    reverse("hr_feature", args=["onboarding-offboarding-analysis"])
                )
                expected = 302 if group_name == HR_SUPERVISOR else 200
                self.assertEqual(response.status_code, expected)

        client.force_login(self.manager)
        before = (
            EmployeeOnboarding.objects.count(),
            EmployeeOffboarding.objects.count(),
            EmployeeLifecycleTask.objects.count(),
        )
        response = client.post(
            reverse("hr_feature", args=["onboarding-offboarding-analysis"]),
            {"flow": "onboarding"},
        )
        self.assertEqual(response.status_code, 405)
        self.assertEqual(
            (
                EmployeeOnboarding.objects.count(),
                EmployeeOffboarding.objects.count(),
                EmployeeLifecycleTask.objects.count(),
            ),
            before,
        )

        system_user = User.objects.create_superuser(
            username="flow.system",
            password="test",
            email="system@example.com",
        )
        access = UserOrganizationAccess.objects.create(
            user=system_user,
            default_company=self.company,
            default_branch=self.branch,
        )
        access.companies.add(self.company)
        access.branches.add(self.branch)
        client.force_login(system_user)
        self.assertEqual(
            client.get(
                reverse("hr_feature", args=["onboarding-offboarding-analysis"])
            ).status_code,
            200,
        )

    def test_query_count_is_constant_as_lifecycle_rows_grow(self):
        self.analysis()
        with CaptureQueriesContext(connection) as small:
            self.analysis()
        for index in range(12):
            EmployeeOnboarding.objects.create(
                employee=self.employee,
                owner=self.owner,
                start_date=date(2026, 5, 1) + timedelta(days=index),
                end_date=date(2026, 5, 20) + timedelta(days=index),
                status=LifecycleStatus.DRAFT,
                progress=0,
            )
        with CaptureQueriesContext(connection) as large:
            payload = self.analysis()
        self.assertEqual(len(large), len(small))
        self.assertLessEqual(len(large), 7)
        self.assertEqual(payload["page"].paginator.count, 16)
