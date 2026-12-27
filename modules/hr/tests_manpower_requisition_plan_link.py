from datetime import date

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import Company

from .models import (
    Department,
    HRYear,
    JobPosition,
    ManpowerPlan,
    ManpowerPlanLine,
    ManpowerPlanPeriod,
    ManpowerRequisition,
)
from .recruitment import transition_manpower_plan


class ManpowerRequisitionPlanLinkTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user("plan-link-user", password="test-password-123")
        self.company = Company.objects.create(code="MPL", name="Plan Link Company")
        self.year = HRYear.objects.create(
            company=self.company,
            name="2027",
            date_start=date(2027, 1, 1),
            date_end=date(2027, 12, 31),
        )
        self.period = ManpowerPlanPeriod.objects.create(
            company=self.company,
            planning_year=self.year,
            name="Q1 2027",
            start_date=date(2027, 1, 1),
            end_date=date(2027, 3, 31),
        )
        department = Department.objects.create(company=self.company, code="OPS", name="Operations")
        self.position = JobPosition.objects.create(
            company=self.company,
            department=department,
            code="OPS-LINK",
            name="Operations Associate",
        )

    def test_planned_requisition_requires_approved_plan_and_matches_line(self):
        plan = ManpowerPlan.objects.create(
            company=self.company,
            name="Approved Operations Plan",
            planning_year=self.year,
            planning_period=self.period,
        )
        line = ManpowerPlanLine.objects.create(
            company=self.company,
            plan=plan,
            department=self.position.department,
            job_position=self.position,
            planned_add=2,
        )
        transition_manpower_plan(plan, "submit", self.user)
        transition_manpower_plan(plan, "approve", self.user)

        requisition = ManpowerRequisition(
            company=self.company,
            request_type=ManpowerRequisition.RequestType.PLAN,
            plan=plan,
            plan_line=line,
            department=self.position.department,
            job_position=self.position,
            requested_headcount=2,
            expected_join_date=date(2027, 2, 1),
            reason="Open approved plan demand",
        )
        requisition.full_clean()

    def test_only_one_active_requisition_can_use_a_plan_line(self):
        plan = ManpowerPlan.objects.create(
            company=self.company,
            name="Approved Operations Plan",
            planning_year=self.year,
            planning_period=self.period,
        )
        line = ManpowerPlanLine.objects.create(
            company=self.company,
            plan=plan,
            department=self.position.department,
            job_position=self.position,
            planned_add=1,
        )
        transition_manpower_plan(plan, "submit", self.user)
        transition_manpower_plan(plan, "approve", self.user)

        fields = {
            "company": self.company,
            "request_type": ManpowerRequisition.RequestType.PLAN,
            "plan": plan,
            "plan_line": line,
            "department": self.position.department,
            "job_position": self.position,
            "expected_join_date": date(2027, 2, 1),
            "reason": "Approved plan demand",
        }
        first = ManpowerRequisition.objects.create(**fields)
        first.full_clean()
        duplicate = ManpowerRequisition(**fields)
        with self.assertRaises(ValidationError):
            duplicate.full_clean()
