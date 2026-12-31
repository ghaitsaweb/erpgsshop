from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core.models import Company
from modules.approval_workflow.models import (
    ApprovalInstance,
    ApprovalRule,
    ApprovalWorkflow,
    ApprovalWorkflowPerimeter,
)
from modules.approval_workflow.services import execute_registered_approval_action, pending_approval_for
from modules.organization.models import UserOrganizationAccess

from .models import Department, JobPosition, ManpowerRequisition


class ManpowerRequisitionApprovalTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.requester = User.objects.create_user("manpower-requester", password="test-password-123")
        self.approver = User.objects.create_user("manpower-approver", password="test-password-123")
        self.approver.groups.add(Group.objects.get(name="HR Manager"))
        self.company = Company.objects.create(code="MPR", name="Manpower Company")
        access = UserOrganizationAccess.objects.create(user=self.approver)
        access.companies.add(self.company)
        workflow = ApprovalWorkflow.objects.create(
            content_type=ContentType.objects.get_for_model(ManpowerRequisition),
            description="Manpower requisitions require HR approval.",
            status_field="status",
            primary_perimeter=["company"],
            active=True,
        )
        perimeter = ApprovalWorkflowPerimeter.objects.create(
            workflow=workflow,
            name="Manpower Requisition",
            perimeter_type=ApprovalWorkflowPerimeter.PerimeterType.PRIMARY,
            field_names=["company"],
        )
        ApprovalRule.objects.create(
            workflow=workflow,
            perimeter=perimeter,
            name="Manpower Requisition Test Approval",
            description="Test approval rule for manpower requisitions.",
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
        department = Department.objects.create(company=self.company, code="OPS", name="Operations")
        self.position = JobPosition.objects.create(
            company=self.company,
            department=department,
            code="OPS-MPR",
            name="Operations Associate",
        )

    def _requisition(self, reason="Additional store coverage"):
        return ManpowerRequisition.objects.create(
            company=self.company,
            department=self.position.department,
            job_position=self.position,
            request_type=ManpowerRequisition.RequestType.REPLACEMENT,
            expected_join_date=timezone.localdate() + timedelta(days=30),
            reason=reason,
        )

    def _action(self, requisition, actor, action, reason=""):
        return execute_registered_approval_action(
            requisition,
            actor,
            entity="manpower-requisitions",
            action=action,
            reason=reason,
        )

    def test_submit_and_approve_use_shared_approval_workflow(self):
        requisition = self._requisition()

        submitted = self._action(requisition, self.requester, "submit")
        requisition.refresh_from_db()
        pending = pending_approval_for(requisition)
        self.assertEqual(requisition.status, "submitted")
        self.assertEqual(requisition.requested_by_id, self.requester.pk)
        self.assertIsNotNone(pending)
        self.assertEqual(submitted.instance.pk, pending.pk)
        self.assertIn(self.approver.pk, pending.active_level["resolved_user_ids"])

        outcome = self._action(requisition, self.approver, "approve", "Headcount validated")
        requisition.refresh_from_db()
        self.assertTrue(outcome.completed)
        self.assertEqual(outcome.instance.status, ApprovalInstance.Status.APPROVED)
        self.assertEqual(requisition.status, "approved")
        self.assertEqual(requisition.approver_id, self.approver.pk)

    def test_rejection_requires_reason(self):
        requisition = self._requisition()
        self._action(requisition, self.requester, "submit")

        with self.assertRaisesMessage(ValidationError, "rejection reason is required"):
            self._action(requisition, self.approver, "reject")

        outcome = self._action(requisition, self.approver, "reject", "Budget is not available")
        requisition.refresh_from_db()
        self.assertEqual(outcome.instance.status, ApprovalInstance.Status.REJECTED)
        self.assertEqual(requisition.status, "rejected")
        self.assertEqual(requisition.decision_note, "Budget is not available")
