from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import Company
from modules.approval_workflow.models import (
    ApprovalInstance,
    ApprovalRule,
    ApprovalWorkflow,
    ApprovalWorkflowPerimeter,
)
from modules.approval_workflow.services import execute_registered_approval_action, pending_approval_for
from modules.organization.models import UserOrganizationAccess

from .models import Department, HRYear, JobPosition, ManpowerPlan, ManpowerPlanLine, ManpowerPlanPeriod


class ManpowerPlanApprovalTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.requester = User.objects.create_user("plan-requester", password="test-password-123")
        self.approver = User.objects.create_user("plan-approver", password="test-password-123")
        self.approver.groups.add(Group.objects.get(name="HR Manager"))
        self.company = Company.objects.create(code="MPP", name="Manpower Plan Company")
        access = UserOrganizationAccess.objects.create(user=self.approver)
        access.companies.add(self.company)
        workflow = ApprovalWorkflow.objects.create(
            content_type=ContentType.objects.get_for_model(ManpowerPlan),
            description="Manpower plans require HR approval.",
            status_field="status",
            primary_perimeter=["company"],
            active=True,
        )
        perimeter = ApprovalWorkflowPerimeter.objects.create(
            workflow=workflow,
            name="Manpower Plan",
            perimeter_type=ApprovalWorkflowPerimeter.PerimeterType.PRIMARY,
            field_names=["company"],
        )
        ApprovalRule.objects.create(
            workflow=workflow,
            perimeter=perimeter,
            name="Manpower Plan Test Approval",
            description="Test approval rule for manpower plans.",
            state=ApprovalRule.State.ASSOCIATED,
            approval_levels=[
                {
                    "name": "HR review",
                    "group_names": ["HR Manager"],
                    "minimum_approvals": 1,
                }
            ],
            use_relational_conditions=False,
            use_relational_levels=False,
        )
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
            code="OPS-PLAN",
            name="Operations Associate",
        )

    def _plan(self):
        plan = ManpowerPlan.objects.create(
            company=self.company,
            name="Operations Q1 Hiring Plan",
            planning_year=self.year,
            planning_period=self.period,
        )
        ManpowerPlanLine.objects.create(
            company=self.company,
            plan=plan,
            department=self.position.department,
            job_position=self.position,
            planned_add=2,
        )
        return plan

    def _action(self, plan, actor, action, reason=""):
        return execute_registered_approval_action(
            plan,
            actor,
            entity="manpower-plans",
            action=action,
            reason=reason,
        )

    def test_plan_requires_lines_and_uses_shared_approval_workflow(self):
        empty = ManpowerPlan.objects.create(
            company=self.company,
            name="Empty Plan",
            planning_year=self.year,
            planning_period=self.period,
        )
        with self.assertRaisesMessage(ValidationError, "at least one planning line"):
            self._action(empty, self.requester, "submit")

        plan = self._plan()
        submitted = self._action(plan, self.requester, "submit")
        plan.refresh_from_db()
        pending = pending_approval_for(plan)
        self.assertEqual(plan.status, "submitted")
        self.assertIsNotNone(pending)
        self.assertEqual(submitted.instance.pk, pending.pk)
        self.assertIn(self.approver.pk, pending.active_level["resolved_user_ids"])

        outcome = self._action(plan, self.approver, "approve", "Annual demand approved")
        plan.refresh_from_db()
        self.assertTrue(outcome.completed)
        self.assertEqual(outcome.instance.status, ApprovalInstance.Status.APPROVED)
        self.assertEqual(plan.status, "approved")

    def test_rejected_plan_requires_reason(self):
        plan = self._plan()
        self._action(plan, self.requester, "submit")

        with self.assertRaisesMessage(ValidationError, "rejection reason is required"):
            self._action(plan, self.approver, "reject")

        self._action(plan, self.approver, "reject", "Reforecast required")
        plan.refresh_from_db()
        self.assertEqual(plan.status, "rejected")
