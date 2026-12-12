from datetime import date, time

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.db import connection
from django.urls import reverse

from core.models import Attendance, Company, Employee
from modules.apphub.models import ERPApp
from modules.organization.context import (
    OrganizationContext,
    reset_current_context,
    set_current_context,
)
from modules.organization.models import Branch, UserOrganizationAccess

from .dashboard import build_hr_analytics
from .access import HR_MANAGER, HR_USER
from .models import (
    AttendanceCalculation,
    AttendanceStatusDefinition,
    AttendanceStatusLine,
)


User = get_user_model()


class AttendanceAnalysisParityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(code="AAM", name="Attendance Analysis")
        cls.branch = Branch.objects.get(company=cls.company, is_main=True)
        cls.user = User.objects.create_superuser(
            "attendance-analysis-admin", "attendance@example.com", "test"
        )
        cls.manager = User.objects.create_user("attendance-manager", password="test")
        cls.employee_user = User.objects.create_user("attendance-user", password="test")
        manager_group, _created = Group.objects.get_or_create(name=HR_MANAGER)
        user_group, _created = Group.objects.get_or_create(name=HR_USER)
        for codename in ("view_attendance", "view_employee"):
            permission = Permission.objects.get(codename=codename)
            manager_group.permissions.add(permission)
            user_group.permissions.add(permission)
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
            employee_id="AAM-001",
            name="Attendance Employee",
        )

    def analysis(self, params=None):
        self.user._gsshop_allowed_company_ids = (self.company.pk,)
        context = OrganizationContext(
            company_id=self.company.pk,
            branch_id=self.branch.pk,
            allowed_company_ids=(self.company.pk,),
            allowed_branch_ids=(self.branch.pk,),
            selected_company_ids=(self.company.pk,),
            selected_branch_ids=(self.branch.pk,),
        )
        token = set_current_context(context)
        try:
            return build_hr_analytics("attendance-analysis", self.user, params or {})
        finally:
            reset_current_context(token)

    def test_hmx_employee_month_pivot_measures_attendance_signals_and_hours(self):
        present = Attendance.objects.create(
            employee=self.employee,
            attendance_date=date(2026, 12, 1),
            status=Attendance.Status.PRESENT,
        )
        AttendanceCalculation.objects.create(
            attendance=present,
            worked_minutes=480,
            break_minutes=60,
            late_minutes=15,
        )
        late_status, _created = AttendanceStatusDefinition.objects.get_or_create(
            company=self.company,
            code="LATE",
            defaults={
                "name": "Late",
                "category": AttendanceStatusDefinition.Category.SECONDARY,
                "analysis_category": AttendanceStatusDefinition.AnalysisCategory.WORK,
            },
        )
        AttendanceStatusLine.objects.create(
            attendance=present,
            status_definition=late_status,
            sequence=30,
        )
        Attendance.objects.create(
            employee=self.employee,
            attendance_date=date(2026, 12, 2),
            status=Attendance.Status.ABSENT,
        )

        payload = self.analysis()

        self.assertEqual(payload["record_count"], 2)
        self.assertEqual(payload["pivot"]["selection"]["rows"], ("employee",))
        self.assertEqual(payload["pivot"]["selection"]["column"], "month")
        self.assertEqual(
            payload["pivot"]["selection"]["measures"],
            ("present", "absence", "late", "worked_hours"),
        )
        totals = {
            item["key"]: item["value"]
            for item in payload["pivot"]["matrix_rows"][0]["totals"]
        }
        self.assertEqual(totals["present"], 1)
        self.assertEqual(totals["absence"], 1)
        self.assertEqual(totals["late"], 1)
        self.assertEqual(totals["worked_hours"], 9)

    def test_configured_work_status_line_counts_as_present(self):
        attendance = Attendance.objects.create(
            employee=self.employee,
            attendance_date=date(2026, 12, 4),
            status=Attendance.Status.LEAVE,
        )
        custom_work, _created = AttendanceStatusDefinition.objects.get_or_create(
            company=self.company,
            code="FIELDWORK",
            defaults={
                "name": "Field Work",
                "category": AttendanceStatusDefinition.Category.SECONDARY,
                "analysis_category": AttendanceStatusDefinition.AnalysisCategory.WORK,
            },
        )
        AttendanceStatusLine.objects.create(
            attendance=attendance,
            status_definition=custom_work,
            sequence=10,
        )

        payload = self.analysis()
        totals = {
            item["key"]: item["value"]
            for item in payload["pivot"]["matrix_rows"][0]["totals"]
        }

        self.assertEqual(totals["present"], 1)

    def test_filters_apply_before_aggregate(self):
        Attendance.objects.create(
            employee=self.employee,
            attendance_date=date(2026, 12, 1),
            status=Attendance.Status.PRESENT,
        )
        Attendance.objects.create(
            employee=self.employee,
            attendance_date=date(2026, 12, 2),
            status=Attendance.Status.ABSENT,
        )

        payload = self.analysis(
            {"date_from": "2026-12-02", "date_to": "2026-12-02", "status": "absent"}
        )

        self.assertEqual(payload["record_count"], 1)
        self.assertEqual(payload["filter_error"], "")

    def test_overnight_hours_use_the_schedule_calculation(self):
        attendance = Attendance.objects.create(
            employee=self.employee,
            attendance_date=date(2026, 12, 3),
            check_in=time(22, 0),
            check_out=time(6, 0),
            status=Attendance.Status.PRESENT,
        )
        AttendanceCalculation.objects.create(
            attendance=attendance,
            worked_minutes=420,
            break_minutes=60,
        )

        payload = self.analysis()
        totals = {
            item["key"]: item["value"]
            for item in payload["pivot"]["matrix_rows"][0]["totals"]
        }

        self.assertEqual(totals["worked_hours"], 8)

    def test_query_count_stays_constant_as_attendance_rows_grow(self):
        for day in range(1, 3):
            Attendance.objects.create(
                employee=self.employee,
                attendance_date=date(2026, 11, day),
                status=Attendance.Status.PRESENT,
            )
        self.analysis()
        with CaptureQueriesContext(connection) as small:
            self.analysis()

        for day in range(3, 13):
            Attendance.objects.create(
                employee=self.employee,
                attendance_date=date(2026, 11, day),
                status=Attendance.Status.PRESENT,
            )
        with CaptureQueriesContext(connection) as large:
            payload = self.analysis()

        self.assertEqual(len(large), len(small))
        self.assertLessEqual(len(large), 3)
        self.assertEqual(payload["record_count"], 12)

    def test_invalid_employee_filter_returns_no_unfiltered_report(self):
        Attendance.objects.create(
            employee=self.employee,
            attendance_date=date(2026, 12, 1),
            status=Attendance.Status.PRESENT,
        )

        payload = self.analysis({"employee": "not-a-record"})

        self.assertEqual(payload["record_count"], 0)
        self.assertIn("employee in your access scope", payload["filter_error"])

    def test_employee_filter_matches_name_or_employee_id(self):
        Attendance.objects.create(
            employee=self.employee,
            attendance_date=date(2026, 12, 1),
            status=Attendance.Status.PRESENT,
        )

        by_name = self.analysis({"employee": "Attendance Emp"})
        by_id = self.analysis({"employee": self.employee.employee_id})

        self.assertEqual(by_name["record_count"], 1)
        self.assertEqual(by_id["record_count"], 1)

    def test_attendance_analysis_menu_and_direct_route_are_hr_manager_only(self):
        manager_client = Client()
        manager_client.force_login(self.manager)
        response = manager_client.get(reverse("hr_feature", args=["attendance-analysis"]))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "core/pivot_report.html")
        self.assertContains(response, "Attendance Analysis")

        employee_client = Client()
        employee_client.force_login(self.employee_user)
        denied = employee_client.get(reverse("hr_feature", args=["attendance-analysis"]))
        self.assertEqual(denied.status_code, 302)
        workspace = employee_client.get(reverse("app_workspace", args=["hr"]), follow=True)
        self.assertEqual(workspace.status_code, 200)
        visible_search_items = [
            item["label"]
            for item in workspace.context["global_menu_items"]
            if item["label"] == "Attendance Analysis"
        ]
        self.assertEqual(visible_search_items, [])
        self.assertNotContains(
            workspace,
            reverse("hr_feature", args=["attendance-analysis"]),
        )
